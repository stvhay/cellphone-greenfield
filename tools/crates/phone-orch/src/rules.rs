//! Master system-level budget, energy, BOM, lockfile, and canonical-hash rules for `phone-orch`.
//!
//! Uses only registered `CONTRACT.md` §4 subcodes (`Z_STACKUP_OVERFLOW`, `LOCKFILE_DRIFT`)
//! and generic `DiagnosticCode::Overflow` (`subcode: None`) for mass/BOM/battery checks.

use std::collections::BTreeMap;
use std::fmt::Write as _;

use phone_contract::{
    ComponentTruth, Diagnostic, DiagnosticCode, ElectricalIntent, MechanicalContract, PartRecord,
    PhoneBudget, Severity, VerifierReport, VersionLockFile, sha256_hex,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

/// Tool identifier emitted in `VerifierReport::tool` and MCP `serverInfo`.
pub const TOOL_NAME: &str = "phone-orch";

const EPS: f64 = 1e-9;

/// Combined input bundle accepted by `phone-orch eval` / `inspect` / `export`.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OrchBundle {
    pub budget: PhoneBudget,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub intent: Option<ElectricalIntent>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mechanical: Option<MechanicalContract>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub truths: Vec<ComponentTruth>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub part_records: Vec<PartRecord>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub external_reports: Vec<VerifierReport>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lockfile: Option<VersionLockFile>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock_status: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock_date: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub only_verifiers: Option<Vec<String>>,
    #[serde(default)]
    pub force_all: bool,
}

impl OrchBundle {
    /// Wraps a bare [`PhoneBudget`] into a default [`OrchBundle`].
    #[must_use]
    pub fn from_budget(budget: PhoneBudget) -> Self {
        Self {
            budget,
            intent: None,
            mechanical: None,
            truths: Vec::new(),
            part_records: Vec::new(),
            external_reports: Vec::new(),
            lockfile: None,
            lock_version: None,
            lock_status: None,
            lock_date: None,
            assets_sha256: None,
            only_verifiers: None,
            force_all: false,
        }
    }
}

/// Parses either a full [`OrchBundle`] JSON payload or a bare [`PhoneBudget`].
pub fn parse_input_json(raw: &str) -> Result<OrchBundle, String> {
    let val: Value = serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    if val.get("budget").is_some() {
        serde_json::from_value::<OrchBundle>(val).map_err(|e| format!("invalid OrchBundle: {e}"))
    } else {
        let budget: PhoneBudget =
            serde_json::from_value(val).map_err(|e| format!("invalid PhoneBudget: {e}"))?;
        Ok(OrchBundle::from_budget(budget))
    }
}

/// Summary of deterministic master budget & lockfile checks.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MasterCheckOutput {
    pub z_nominal_sum_mm: f64,
    pub z_worst_case_max_mm: f64,
    pub z_rss_max_mm: f64,
    pub mass_total_g: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bom_est_usd: Option<f64>,
    pub battery_energy_mwh: f64,
    pub source_sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
    pub lockfile_status: String,
    pub lock_version_checked: String,
    pub diagnostics: Vec<Diagnostic>,
}

/// Rounds floating-point summary metrics to 4 decimal places for clean JSON output.
#[must_use]
pub fn round4(val: f64) -> f64 {
    (val * 10_000.0).round() / 10_000.0
}

fn write_canonical_json(value: &Value, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => {
            let _ = write!(out, "{n}");
        }
        Value::String(s) => {
            if let Ok(encoded) = serde_json::to_string(s) {
                out.push_str(&encoded);
            }
        }
        Value::Array(items) => {
            out.push('[');
            for (idx, item) in items.iter().enumerate() {
                if idx > 0 {
                    out.push(',');
                }
                write_canonical_json(item, out);
            }
            out.push(']');
        }
        Value::Object(map) => {
            // Sort keys explicitly so output is invariant even if `preserve_order` is enabled.
            let mut sorted: BTreeMap<&str, &Value> = BTreeMap::new();
            for (k, v) in map {
                sorted.insert(k.as_str(), v);
            }
            out.push('{');
            for (idx, (k, v)) in sorted.into_iter().enumerate() {
                if idx > 0 {
                    out.push(',');
                }
                if let Ok(encoded) = serde_json::to_string(k) {
                    out.push_str(&encoded);
                }
                out.push(':');
                write_canonical_json(v, out);
            }
            out.push('}');
        }
    }
}

/// Computes SHA-256 over canonicalized JSON bytes of any serializable value.
#[must_use]
pub fn canonical_sha256<T: Serialize>(value: &T) -> String {
    let json_val = serde_json::to_value(value).unwrap_or(Value::Null);
    let mut buf = String::new();
    write_canonical_json(&json_val, &mut buf);
    sha256_hex(buf.as_bytes())
}

/// Computes canonical `source_sha256` from `(budget, intent, mechanical, truths, part_records)`,
/// excluding lockfile metadata, external reports, cache, `only_verifiers`, and `force_all`.
#[must_use]
pub fn compute_source_sha256(bundle: &OrchBundle) -> String {
    let mut truths: Vec<_> = bundle.truths.iter().collect();
    let mut part_records: Vec<_> = bundle.part_records.iter().collect();
    truths.sort_by_cached_key(canonical_sha256);
    part_records.sort_by_cached_key(canonical_sha256);
    hash_source_payload(bundle, &truths, &part_records)
}

fn hash_source_payload(
    bundle: &OrchBundle,
    truths: impl Serialize,
    part_records: impl Serialize,
) -> String {
    canonical_sha256(&json!({
        "budget": &bundle.budget,
        "intent": &bundle.intent,
        "mechanical": &bundle.mechanical,
        "truths": truths,
        "part_records": part_records,
    }))
}

/// Computes optional `assets_sha256`: explicit override if present, otherwise SHA-256 over
/// sorted hashes of `truths`, `part_records`, and `external_reports`.
#[must_use]
pub fn compute_assets_sha256(bundle: &OrchBundle) -> Option<String> {
    if let Some(explicit) = bundle.assets_sha256.as_deref()
        && !explicit.trim().is_empty()
    {
        return Some(explicit.to_owned());
    }
    let mut entries = Vec::new();
    for truth in &bundle.truths {
        entries.push(format!(
            "truth:{}:{}",
            truth.mpn, truth.provenance.datasheet_sha256
        ));
    }
    for part in &bundle.part_records {
        entries.push(format!(
            "part:{}:{}",
            part.mpn, part.provenance.snapshot_sha256
        ));
    }
    for report in &bundle.external_reports {
        let tool = report.tool.as_deref().unwrap_or("unknown");
        entries.push(format!("report:{tool}:{}", canonical_sha256(report)));
    }
    if entries.is_empty() {
        return None;
    }
    entries.sort();
    Some(sha256_hex(entries.join("\n").as_bytes()))
}

fn best_offer_unit_price(part: &PartRecord, volume_tier: u64) -> Option<f64> {
    let stocked: Vec<_> = part.offers.iter().filter(|o| o.in_stock_qty > 0).collect();
    let pool: Vec<_> = if stocked.is_empty() {
        part.offers.iter().collect()
    } else {
        stocked
    };

    pool.into_iter()
        .filter_map(|offer| {
            if offer.price_breaks.is_empty() {
                return None;
            }
            let eligible = offer
                .price_breaks
                .iter()
                .filter(|b| b.qty <= volume_tier)
                .max_by_key(|b| b.qty);
            let chosen = match eligible {
                Some(b) => Some(b),
                None => offer.price_breaks.iter().min_by_key(|b| b.qty),
            }?;
            chosen
                .unit_price_usd
                .is_finite()
                .then_some(chosen.unit_price_usd)
        })
        .reduce(f64::min)
}

fn make_diag(
    code: DiagnosticCode,
    subcode: Option<&str>,
    severity: Severity,
    target: impl Into<String>,
    message: impl Into<String>,
    hint: Option<&str>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: subcode.map(String::from),
        severity,
        target: Some(target.into()),
        location: None,
        message: message.into(),
        measured: None,
        limit: None,
        hint: hint.map(String::from),
        suggested_fix: None,
    }
}

fn with_bounds(mut diag: Diagnostic, measured: f64, limit: f64) -> Diagnostic {
    diag.measured = Some(measured);
    diag.limit = Some(limit);
    diag
}

/// Evaluates all 5 master system-level rules over `bundle`.
#[must_use]
pub fn evaluate_master_rules(bundle: &OrchBundle) -> MasterCheckOutput {
    let budget = &bundle.budget;
    let mut diagnostics = Vec::new();

    // 1. Z_STACKUP_OVERFLOW (OVERFLOW, L1)
    let mut z_nominal_sum_mm = 0.0_f64;
    let mut tol_plus_sum = 0.0_f64;
    let mut tol_plus_sq_sum = 0.0_f64;
    for layer in &budget.z_stackup {
        z_nominal_sum_mm += layer.nominal_mm;
        tol_plus_sum += layer.tol_plus_mm;
        tol_plus_sq_sum += layer.tol_plus_mm * layer.tol_plus_mm;
    }
    let z_worst_case_max_mm = z_nominal_sum_mm + tol_plus_sum;
    let z_rss_max_mm = z_nominal_sum_mm + tol_plus_sq_sum.sqrt();
    if z_worst_case_max_mm > budget.envelope.z_max_mm + EPS {
        diagnostics.push(with_bounds(
            make_diag(
                DiagnosticCode::Overflow,
                Some("Z_STACKUP_OVERFLOW"),
                Severity::Error,
                "envelope.z_max_mm",
                format!(
                    "Worst-case Z-stackup ({z_worst_case_max_mm:.3} mm; nominal {z_nominal_sum_mm:.3} mm, RSS {z_rss_max_mm:.3} mm) exceeds envelope z_max_mm ({:.3} mm).",
                    budget.envelope.z_max_mm
                ),
                Some("Thin stackup layers, tighten tolerances, or raise envelope.z_max_mm."),
            ),
            round4(z_worst_case_max_mm),
            budget.envelope.z_max_mm,
        ));
    }

    // 2. Mass overflow (OVERFLOW, subcode: None, L1)
    let mass_total_g: f64 = budget.mass_budget.subsystems.iter().map(|s| s.mass_g).sum();
    if mass_total_g > budget.mass_budget.max_g + EPS {
        diagnostics.push(with_bounds(
            make_diag(
                DiagnosticCode::Overflow,
                None,
                Severity::Error,
                "mass_budget.max_g",
                format!(
                    "Total subsystem mass ({mass_total_g:.2} g) exceeds mass_budget.max_g ({:.2} g).",
                    budget.mass_budget.max_g
                ),
                Some("Reduce subsystem mass or raise mass_budget.max_g."),
            ),
            round4(mass_total_g),
            budget.mass_budget.max_g,
        ));
    }

    // 3. BOM budget (OVERFLOW, subcode: None)
    if budget.bom_budget.target_unit_usd > budget.bom_budget.max_unit_usd + EPS {
        diagnostics.push(with_bounds(
            make_diag(
                DiagnosticCode::Overflow,
                None,
                Severity::Error,
                "bom_budget.target_unit_usd",
                format!(
                    "BOM target_unit_usd (${:.2}) exceeds max_unit_usd (${:.2}).",
                    budget.bom_budget.target_unit_usd, budget.bom_budget.max_unit_usd
                ),
                Some("Lower bom_budget.target_unit_usd or raise bom_budget.max_unit_usd."),
            ),
            round4(budget.bom_budget.target_unit_usd),
            budget.bom_budget.max_unit_usd,
        ));
    }

    let bom_est_usd = if bundle.part_records.is_empty() {
        None
    } else {
        let mut instance_qty_by_mpn: BTreeMap<&str, usize> = BTreeMap::new();
        if let Some(intent) = &bundle.intent {
            for inst in &intent.instances {
                *instance_qty_by_mpn.entry(inst.mpn.as_str()).or_insert(0) += 1;
            }
        }
        let mut unit_price_by_mpn: BTreeMap<&str, f64> = BTreeMap::new();
        for part in &bundle.part_records {
            if let Some(price) = best_offer_unit_price(part, budget.bom_budget.volume_tier) {
                unit_price_by_mpn
                    .entry(part.mpn.as_str())
                    .and_modify(|existing| *existing = existing.min(price))
                    .or_insert(price);
            }
        }
        if unit_price_by_mpn.is_empty() {
            None
        } else {
            let total: f64 = unit_price_by_mpn
                .into_iter()
                .map(|(mpn, price)| {
                    let qty = instance_qty_by_mpn.get(mpn).copied().unwrap_or(1);
                    price * qty as f64
                })
                .sum();
            Some(total)
        }
    };
    if let Some(est) = bom_est_usd {
        if est > budget.bom_budget.max_unit_usd + EPS {
            diagnostics.push(with_bounds(
                make_diag(
                    DiagnosticCode::Overflow,
                    None,
                    Severity::Error,
                    "bom_budget.max_unit_usd",
                    format!(
                        "Estimated BOM unit cost (${est:.2} at volume tier {}) exceeds max_unit_usd (${:.2}).",
                        budget.bom_budget.volume_tier, budget.bom_budget.max_unit_usd
                    ),
                    Some("Select lower-cost alternates or increase bom_budget.max_unit_usd."),
                ),
                round4(est),
                budget.bom_budget.max_unit_usd,
            ));
        } else if est > budget.bom_budget.target_unit_usd + EPS {
            diagnostics.push(with_bounds(
                make_diag(
                    DiagnosticCode::Overflow,
                    None,
                    Severity::Warning,
                    "bom_budget.target_unit_usd",
                    format!(
                        "Estimated BOM unit cost (${est:.2} at volume tier {}) exceeds target_unit_usd (${:.2}) but remains within max_unit_usd (${:.2}).",
                        budget.bom_budget.volume_tier,
                        budget.bom_budget.target_unit_usd,
                        budget.bom_budget.max_unit_usd
                    ),
                    Some("Optimize distributor breaks or negotiate volume pricing to meet target."),
                ),
                round4(est),
                budget.bom_budget.target_unit_usd,
            ));
        }
    }

    // 4. Battery energy vs runtime profiles (OVERFLOW, subcode: None, L1)
    let battery_energy_mwh = budget.battery.min_capacity_mah * budget.battery.nominal_v;
    for profile in &budget.power_profiles {
        let required_mwh = profile.avg_power_mw * profile.min_runtime_hours;
        if required_mwh > battery_energy_mwh + EPS {
            diagnostics.push(with_bounds(
                make_diag(
                    DiagnosticCode::Overflow,
                    None,
                    Severity::Error,
                    format!("power_profiles.{}", profile.state),
                    format!(
                        "Power profile `{}` requires {required_mwh:.1} mWh ({:.1} mW * {:.2} h), exceeding battery energy ({battery_energy_mwh:.1} mWh).",
                        profile.state, profile.avg_power_mw, profile.min_runtime_hours
                    ),
                    Some("Reduce profile avg_power_mw, lower min_runtime_hours, or increase battery capacity."),
                ),
                round4(required_mwh),
                round4(battery_energy_mwh),
            ));
        }
    }

    // 5. LOCKFILE_DRIFT (REPRODUCIBILITY, L1)
    let source_sha256 = compute_source_sha256(bundle);
    let assets_sha256 = compute_assets_sha256(bundle);
    let lock_version_checked = bundle
        .lock_version
        .as_deref()
        .unwrap_or(&budget.revision)
        .to_owned();
    let lock_status = bundle.lock_status.as_deref().unwrap_or("final");
    let lockfile_status = match &bundle.lockfile {
        None => String::from("none"),
        Some(lock) => {
            if let Err(err) = lock.validate() {
                diagnostics.push(make_diag(
                    DiagnosticCode::Reproducibility,
                    Some("LOCKFILE_DRIFT"),
                    Severity::Error,
                    "lockfile",
                    format!("VersionLockFile validation failed: {err}"),
                    Some("Regenerate a valid v1.0 .sculta-lock.json via `phone-orch export`."),
                ));
                String::from("invalid")
            } else if lock.tool == dfm_compliance_mcp::TOOL_NAME {
                format!("delegated:{}", lock.tool)
            } else if lock.tool != TOOL_NAME {
                diagnostics.push(make_diag(
                    DiagnosticCode::Reproducibility,
                    Some("LOCKFILE_DRIFT"),
                    Severity::Error,
                    "lockfile.tool",
                    format!(
                        "lockfile is owned by `{}` which is not supported by `{TOOL_NAME}`",
                        lock.tool
                    ),
                    Some("Pass a lockfile owned by `phone-orch` or `dfm-compliance-mcp`, or omit --lockfile."),
                ));
                String::from("foreign_tool")
            } else {
                // Older finalized entries hashed the caller's original input order.
                // Accept that digest only when the supplied inputs reproduce it exactly.
                let expected_sha256 = lock
                    .versions
                    .get(&lock_version_checked)
                    .filter(|entry| {
                        entry.source_sha256 != source_sha256
                            && entry.source_sha256
                                == hash_source_payload(bundle, &bundle.truths, &bundle.part_records)
                    })
                    .map_or(source_sha256.as_str(), |entry| entry.source_sha256.as_str());
                match lock.verify_against(
                    &lock_version_checked,
                    lock_status,
                    bundle.lock_date.as_deref(),
                    expected_sha256,
                    assets_sha256.as_deref(),
                ) {
                    Ok(Some(_)) => String::from("verified"),
                    Ok(None) => String::from("unlocked_version"),
                    Err(err) => {
                        diagnostics.push(make_diag(
                            DiagnosticCode::Reproducibility,
                            Some("LOCKFILE_DRIFT"),
                            Severity::Error,
                            format!("lockfile.versions.{lock_version_checked}"),
                            err,
                            Some("Bump budget.revision / lock_version for edits or restore locked inputs."),
                        ));
                        String::from("drift")
                    }
                }
            }
        }
    };

    MasterCheckOutput {
        z_nominal_sum_mm: round4(z_nominal_sum_mm),
        z_worst_case_max_mm: round4(z_worst_case_max_mm),
        z_rss_max_mm: round4(z_rss_max_mm),
        mass_total_g: round4(mass_total_g),
        bom_est_usd: bom_est_usd.map(round4),
        battery_energy_mwh: round4(battery_energy_mwh),
        source_sha256,
        assets_sha256,
        lockfile_status,
        lock_version_checked,
        diagnostics,
    }
}
