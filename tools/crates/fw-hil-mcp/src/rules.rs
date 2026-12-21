//! Deterministic firmware, pinmux, IO bank voltage, bus address, DTS drift,
//! and pre-silicon HIL boot lint rules.
//!
//! Covers all 5 registered Firmware & Pinmux subcodes in `CONTRACT.md` §4.7:
//!   - `PINMUX_CONFLICT`          (`COLLISION`, L1)
//!   - `IO_BANK_VOLTAGE_CONFLICT` (`ERC_ERROR`, L1)
//!   - `BUS_ADDR_COLLISION`       (`COLLISION`, L1)
//!   - `DTS_NETLIST_DRIFT`        (`REPRODUCIBILITY`, L1)
//!   - `PRE_SILICON_BOOT_FAIL`    (`TIMING`, L1)

use std::collections::{BTreeMap, BTreeSet};
use std::time::Instant;

use phone_contract::intent::PinmuxAssignment;
use phone_contract::truth::PinEntry;
use phone_contract::{
    ComponentTruth, Diagnostic, DiagnosticCode, ElectricalIntent, Severity, VerifierReport,
    sha256_hex,
};
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::codegen::{generate_artifacts, normalize_i2c_addr};
use crate::hil::{FwHilSimResult, HilConfig};

/// Tool identifier emitted in `VerifierReport::tool` and MCP `serverInfo`.
pub const TOOL_NAME: &str = "fw-hil-mcp";

const EPS: f64 = 1e-6;

/// Combined input bundle accepted by `fw-hil-mcp eval` / `inspect` / `export`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FwHilBundle {
    pub intent: ElectricalIntent,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub truths: Vec<ComponentTruth>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub existing_dts: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_dts_sha256: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sim_results: Option<FwHilSimResult>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hil: Option<HilConfig>,
}

/// Parses either a full [`FwHilBundle`] JSON payload or a bare [`ElectricalIntent`].
pub fn parse_input_json(raw: &str) -> Result<FwHilBundle, String> {
    let val: serde_json::Value =
        serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    if val.get("intent").is_some() {
        serde_json::from_value::<FwHilBundle>(val).map_err(|e| format!("invalid FwHilBundle: {e}"))
    } else {
        let intent: ElectricalIntent =
            serde_json::from_value(val).map_err(|e| format!("invalid ElectricalIntent: {e}"))?;
        Ok(FwHilBundle {
            intent,
            truths: Vec::new(),
            existing_dts: None,
            expected_dts_sha256: None,
            sim_results: None,
            hil: None,
        })
    }
}

/// Compact proof summary for `fw-hil-mcp inspect`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FwHilProofGraph {
    pub board_id: String,
    pub source_sha256: String,
    pub pinmux_checked: usize,
    pub pad_conflicts: usize,
    pub voltage_conflicts: usize,
    pub bus_collisions: usize,
    pub generated_dts_sha256: String,
    pub dts_in_sync: bool,
    pub solver_backend: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sim_results: Option<FwHilSimResult>,
}

fn make_error(
    code: DiagnosticCode,
    subcode: &str,
    target: impl Into<String>,
    message: impl Into<String>,
    hint: impl Into<String>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: Some(String::from(subcode)),
        severity: Severity::Error,
        target: Some(target.into()),
        location: None,
        message: message.into(),
        measured: None,
        limit: None,
        hint: Some(hint.into()),
        suggested_fix: None,
    }
}

fn with_bounds(mut diag: Diagnostic, measured: Option<f64>, limit: Option<f64>) -> Diagnostic {
    diag.measured = measured;
    diag.limit = limit;
    diag
}

fn find_matching_pin<'a>(
    assignment: &PinmuxAssignment,
    intent: &ElectricalIntent,
    truths: &'a [ComponentTruth],
) -> Option<&'a PinEntry> {
    let inst = intent
        .instances
        .iter()
        .find(|i| i.hierarchical_id == assignment.peripheral)?;
    let truth = truths.iter().find(|t| t.mpn == inst.mpn)?;
    truth.pins.iter().find(|p| p.name == assignment.signal)
}

fn is_spi_cs_signal(signal: &str) -> bool {
    let up = signal.to_ascii_uppercase();
    up.contains("CS") || up.contains("SS") || up.contains("NSS")
}

/// Evaluates all 5 deterministic `CONTRACT.md` §4.7 rules and produces generated DTS/EC artifacts.
#[must_use]
pub fn evaluate_fw_hil(
    bundle: &FwHilBundle,
    strict: bool,
) -> (
    VerifierReport,
    FwHilProofGraph,
    crate::codegen::GeneratedArtifacts,
) {
    let start = Instant::now();
    let intent = &bundle.intent;
    let artifacts = generate_artifacts(intent);
    let mut diags = Vec::new();
    let mut pad_conflicts = 0usize;
    let mut voltage_conflicts = 0usize;
    let mut bus_collisions = 0usize;
    let mut dts_in_sync = true;

    // 1. PINMUX_CONFLICT (COLLISION, L1)
    let mut by_pad: BTreeMap<&str, Vec<&PinmuxAssignment>> = BTreeMap::new();
    for p in &intent.pinmux_assignments {
        by_pad.entry(p.pad_id.as_str()).or_default().push(p);
    }
    for (pad_id, assigns) in by_pad {
        if assigns.len() > 1 {
            pad_conflicts += 1;
            let claims = assigns
                .iter()
                .map(|a| format!("{}:{}", a.peripheral, a.signal))
                .collect::<Vec<_>>()
                .join(", ");
            diags.push(make_error(
                DiagnosticCode::Collision,
                "PINMUX_CONFLICT",
                pad_id,
                format!("Pad `{pad_id}` assigned multiple times: [{claims}]."),
                "Move one peripheral signal to an unused SoC pad or resolve mux sharing.",
            ));
        }
    }

    // Check ComponentTruth pin mux_functions against assignment.signal / assignment.mux_mode
    // (NEVER compare SoC pad_id against peripheral mux_functions).
    for p in &intent.pinmux_assignments {
        if let Some(pin) = find_matching_pin(p, intent, &bundle.truths)
            && let Some(funcs) = &pin.mux_functions
        {
            let matched = funcs.iter().any(|f| f == &p.signal || f == &p.mux_mode);
            if !matched {
                pad_conflicts += 1;
                diags.push(make_error(
                    DiagnosticCode::Collision,
                    "PINMUX_CONFLICT",
                    format!("{}:{}", p.peripheral, p.signal),
                    format!(
                        "ComponentTruth pin `{}` on `{}` mux_functions {:?} does not include signal `{}` or mux_mode `{}`.",
                        pin.name, p.peripheral, funcs, p.signal, p.mux_mode
                    ),
                    "Select a mux function supported by the peripheral's ComponentTruth pin entry.",
                ));
            }
        }
    }

    // 2. IO_BANK_VOLTAGE_CONFLICT (ERC_ERROR, L1)
    for p in &intent.pinmux_assignments {
        let Some(rail) = intent.power_rails.iter().find(|r| r.rail_id == p.bank_rail) else {
            voltage_conflicts += 1;
            diags.push(make_error(
                DiagnosticCode::ErcError,
                "IO_BANK_VOLTAGE_CONFLICT",
                format!("{}:{}", p.pad_id, p.bank_rail),
                format!(
                    "Pad `{}` references bank_rail `{}` which is missing from power_rails[].",
                    p.pad_id, p.bank_rail
                ),
                "Declare the missing rail in power_rails[] or assign an existing I/O bank rail.",
            ));
            continue;
        };

        let tol_pct = rail.v_tol_pct.unwrap_or(5.0);
        let max_delta = rail.v_nom_v * (tol_pct / 100.0).max(0.05) + EPS;
        let delta = (p.peer_io_v - rail.v_nom_v).abs();
        if delta > max_delta {
            voltage_conflicts += 1;
            diags.push(with_bounds(
                make_error(
                    DiagnosticCode::ErcError,
                    "IO_BANK_VOLTAGE_CONFLICT",
                    format!("{}:{}", p.pad_id, p.bank_rail),
                    format!(
                        "Pad `{}` peer_io_v ({:.3} V) disagrees with bank_rail `{}` nominal ({:.3} V, allowed ±{:.3} V).",
                        p.pad_id, p.peer_io_v, rail.rail_id, rail.v_nom_v, max_delta
                    ),
                    "Add a bidirectional level shifter or move the signal to a matching I/O bank.",
                ),
                Some(p.peer_io_v),
                Some(rail.v_nom_v),
            ));
        }

        let rail_v_max = rail.v_nom_v * (1.0 + tol_pct / 100.0);
        if let Some(pin) = find_matching_pin(p, intent, &bundle.truths)
            && rail_v_max > pin.abs_max_v + EPS
        {
            voltage_conflicts += 1;
            diags.push(with_bounds(
                make_error(
                    DiagnosticCode::ErcError,
                    "IO_BANK_VOLTAGE_CONFLICT",
                    format!("{}:{}", p.peripheral, p.signal),
                    format!(
                        "Bank rail `{}` worst-case voltage ({:.3} V) exceeds ComponentTruth pin `{}` abs_max_v ({:.3} V).",
                        rail.rail_id, rail_v_max, pin.name, pin.abs_max_v
                    ),
                    "Lower bank_rail voltage or insert a level translator / voltage clamp.",
                ),
                Some(rail_v_max),
                Some(pin.abs_max_v),
            ));
        }
    }

    // 3. BUS_ADDR_COLLISION (COLLISION, L1)
    let mut i2c_map: BTreeMap<(String, String), BTreeSet<String>> = BTreeMap::new();
    let mut spi_cs_map: BTreeMap<(String, String), BTreeSet<String>> = BTreeMap::new();
    for p in &intent.pinmux_assignments {
        let Some(bus_id) = p.bus_id.as_deref().filter(|s| !s.trim().is_empty()) else {
            continue;
        };
        if let Some(raw_addr) = p.i2c_addr_7bit.as_deref() {
            let norm = normalize_i2c_addr(raw_addr)
                .map(|(_, s)| s)
                .unwrap_or_else(|| raw_addr.trim().to_ascii_lowercase());
            i2c_map
                .entry((bus_id.to_string(), norm))
                .or_default()
                .insert(p.peripheral.clone());
        }
        if is_spi_cs_signal(&p.signal) {
            spi_cs_map
                .entry((bus_id.to_string(), p.signal.to_ascii_uppercase()))
                .or_default()
                .insert(p.peripheral.clone());
        }
    }
    for ((bus_id, addr), peripherals) in i2c_map {
        if peripherals.len() >= 2 {
            bus_collisions += 1;
            let list = peripherals.into_iter().collect::<Vec<_>>().join(", ");
            diags.push(make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                format!("{bus_id}:{addr}"),
                format!(
                    "I2C address `{addr}` on bus `{bus_id}` is shared by multiple distinct peripherals: [{list}]."
                ),
                "Change an address strap pin, move one device to another I2C bus, or insert an I2C mux.",
            ));
        }
    }
    for ((bus_id, sig), peripherals) in spi_cs_map {
        if peripherals.len() >= 2 {
            bus_collisions += 1;
            let list = peripherals.into_iter().collect::<Vec<_>>().join(", ");
            diags.push(make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                format!("{bus_id}:{sig}"),
                format!(
                    "SPI chip-select `{sig}` on bus `{bus_id}` is shared by multiple distinct peripherals: [{list}]."
                ),
                "Assign a dedicated chip-select line to each SPI peripheral.",
            ));
        }
    }

    // 4. DTS_NETLIST_DRIFT (REPRODUCIBILITY, L1)
    if let Some(existing) = &bundle.existing_dts {
        let existing_sha = sha256_hex(existing.as_bytes());
        let missing_src = !existing.contains(&intent.source_sha256);
        let hash_mismatch = existing_sha != artifacts.dts_sha256;
        if missing_src || hash_mismatch {
            dts_in_sync = false;
            let reason = if missing_src && hash_mismatch {
                format!(
                    "missing source_sha256 `{}` and SHA-256 mismatch (existing `{existing_sha}` != generated `{}`)",
                    intent.source_sha256, artifacts.dts_sha256
                )
            } else if missing_src {
                format!("missing source_sha256 `{}`", intent.source_sha256)
            } else {
                format!(
                    "SHA-256 mismatch (existing `{existing_sha}` != generated `{}`)",
                    artifacts.dts_sha256
                )
            };
            diags.push(make_error(
                DiagnosticCode::Reproducibility,
                "DTS_NETLIST_DRIFT",
                format!("{}.dts", intent.board_id),
                format!("Existing DTS drifted from electrical-intent: {reason}."),
                "Regenerate board DTS via `fw-hil-mcp export` from the current electrical-intent.",
            ));
        }
    }
    if let Some(expected_sha) = &bundle.expected_dts_sha256
        && expected_sha != &artifacts.dts_sha256
    {
        dts_in_sync = false;
        diags.push(make_error(
            DiagnosticCode::Reproducibility,
            "DTS_NETLIST_DRIFT",
            format!("{}.dts", intent.board_id),
            format!(
                "Expected DTS SHA-256 `{expected_sha}` differs from generated `{}`.",
                artifacts.dts_sha256
            ),
            "Update expected_dts_sha256 after reviewing the deterministic DTS diff.",
        ));
    }

    // 5. PRE_SILICON_BOOT_FAIL (TIMING, L1)
    if let Some(sim) = &bundle.sim_results {
        let mut failed_stages = Vec::new();
        if !sim.dtc_ok {
            failed_stages.push("dtc");
        }
        if !sim.qemu_boot_ok {
            failed_stages.push("qemu");
        }
        if !sim.renode_ok {
            failed_stages.push("renode");
        }
        if !failed_stages.is_empty() {
            diags.push(make_error(
                DiagnosticCode::Timing,
                "PRE_SILICON_BOOT_FAIL",
                intent.board_id.clone(),
                format!(
                    "Pre-silicon HIL verification failed stage(s): {}.",
                    failed_stages.join(", ")
                ),
                "Inspect dtc_stderr / qemu_output / renode_output and fix DTS or boot/EC config.",
            ));
        }
    }

    let solver_backend = match bundle.sim_results.as_ref().map(|s| s.solver.as_str()) {
        Some("dtc+qemu+renode") => String::from("dtc+qemu+renode"),
        _ => String::from("analytic"),
    };

    let elapsed_ms = u64::try_from(start.elapsed().as_millis()).unwrap_or(u64::MAX);
    let mut report = VerifierReport::from_diagnostics(TOOL_NAME, strict, Some(elapsed_ms), diags);
    report.metrics.insert(
        String::from("pinmux_checked"),
        json!(intent.pinmux_assignments.len()),
    );
    report
        .metrics
        .insert(String::from("pad_conflicts"), json!(pad_conflicts));
    report
        .metrics
        .insert(String::from("voltage_conflicts"), json!(voltage_conflicts));
    report
        .metrics
        .insert(String::from("bus_collisions"), json!(bus_collisions));
    if let Some(sim) = &bundle.sim_results
        && let Some(ms) = sim.elapsed_ms
    {
        report
            .metrics
            .insert(String::from("hil_elapsed_ms"), json!(ms));
    }
    report.facts.insert(
        String::from("generated_dts_sha256"),
        json!(artifacts.dts_sha256),
    );
    report
        .facts
        .insert(String::from("solver_backend"), json!(solver_backend));

    let proof = FwHilProofGraph {
        board_id: intent.board_id.clone(),
        source_sha256: intent.source_sha256.clone(),
        pinmux_checked: intent.pinmux_assignments.len(),
        pad_conflicts,
        voltage_conflicts,
        bus_collisions,
        generated_dts_sha256: artifacts.dts_sha256.clone(),
        dts_in_sync,
        solver_backend,
        sim_results: bundle.sim_results.clone(),
    };

    (report, proof, artifacts)
}
