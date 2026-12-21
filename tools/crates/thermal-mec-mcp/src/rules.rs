//! Deterministic mechanical stackup, FPC bend, assembly, acoustic, and thermal lint rules.
//!
//! Covers all 7 registered mechanical/thermal subcodes in `CONTRACT.md` §4.5:
//!   - `Z_STACKUP_OVERFLOW`        (`OVERFLOW`, L1 error)
//!   - `FPC_BEND_RADIUS_VIOLATION` (`CLEARANCE`, L1 error)
//!   - `ASSEMBLY_UNREACHABLE`      (`OCCLUSION`, L1 error)
//!   - `ACOUSTIC_FEEDBACK_LEAK`    (`CLEARANCE`, L2 warning)
//!   - `THERMAL_SKIN_LIMIT`        (`OVERFLOW`, L1 error)
//!   - `THERMAL_JUNCTION_LIMIT`    (`OVERFLOW`, L1 error)
//!   - `THERMAL_BATT_CHARGE_LIMIT` (`OVERFLOW`, L1 error)

use std::time::Instant;

use phone_contract::mech::DatumKind;
use phone_contract::{
    ComponentTruth, Diagnostic, DiagnosticCode, ElectricalIntent, MechanicalContract, PhoneBudget,
    Severity, SuggestedFix, VerifierReport,
};
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::elmer::{ElmerConfig, ThermalSimResult};

/// Tool identifier emitted in `VerifierReport::tool` and MCP `serverInfo`.
pub const TOOL_NAME: &str = "thermal-mec-mcp";

const EPS: f64 = 1e-9;
const SAME_AXIS_MIN_MM: f64 = 20.0;
const EUCLIDEAN_MIN_MM: f64 = 12.0;
const GASKET_MIN_PCT: f64 = 20.0;
const GASKET_MAX_PCT: f64 = 40.0;
const H_EFF_W_M2K: f64 = 11.0;
const HOTSPOT_FACTOR: f64 = 1.5;
const R_JC_CS_SUST_K_W: f64 = 10.0;
const R_JC_CS_BURST_K_W: f64 = 12.0;

/// Optional gasket compression specification evaluated by `ACOUSTIC_FEEDBACK_LEAK`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AcousticSeal {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gasket_compression_pct: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

/// Combined input bundle accepted by `thermal-mec-mcp eval` / `inspect` / `export`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ThermalMecBundle {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mechanical: Option<MechanicalContract>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub budget: Option<PhoneBudget>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub intent: Option<ElectricalIntent>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub truths: Option<Vec<ComponentTruth>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sim_results: Option<ThermalSimResult>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub elmer: Option<ElmerConfig>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub acoustic_seal: Option<AcousticSeal>,
}

/// Parses a full [`ThermalMecBundle`], a bare [`MechanicalContract`], or a bare [`PhoneBudget`].
pub fn parse_input_json(raw: &str) -> Result<ThermalMecBundle, String> {
    let val: serde_json::Value =
        serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    let Some(obj) = val.as_object() else {
        return Err(String::from("expected JSON object input"));
    };

    const BUNDLE_KEYS: [&str; 7] = [
        "mechanical",
        "budget",
        "intent",
        "truths",
        "sim_results",
        "elmer",
        "acoustic_seal",
    ];
    if BUNDLE_KEYS.iter().any(|k| obj.contains_key(*k)) {
        return serde_json::from_value::<ThermalMecBundle>(val)
            .map_err(|e| format!("invalid ThermalMecBundle: {e}"));
    }
    if obj.contains_key("board_outline_mm") || obj.contains_key("contract_id") {
        let mechanical: MechanicalContract =
            serde_json::from_value(val).map_err(|e| format!("invalid MechanicalContract: {e}"))?;
        return Ok(ThermalMecBundle {
            mechanical: Some(mechanical),
            ..ThermalMecBundle::default()
        });
    }
    if obj.contains_key("z_stackup") || obj.contains_key("device_id") {
        let budget: PhoneBudget =
            serde_json::from_value(val).map_err(|e| format!("invalid PhoneBudget: {e}"))?;
        return Ok(ThermalMecBundle {
            budget: Some(budget),
            ..ThermalMecBundle::default()
        });
    }

    Err(String::from(
        "unrecognized JSON input: expected ThermalMecBundle, MechanicalContract, or PhoneBudget",
    ))
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StackupSummary {
    pub layer_count: usize,
    pub nominal_sum_mm: f64,
    pub worst_case_max_mm: f64,
    pub rss_max_mm: f64,
    pub z_limit_mm: f64,
    pub clean: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FpcCheckSummary {
    pub routes_checked: usize,
    pub clean: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AssemblyCheckSummary {
    pub steps_checked: usize,
    pub battery_replaceable_required: bool,
    pub clean: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ThermalSummary {
    pub solver_backend: String,
    pub power_sustained_w: f64,
    pub skin_avg_degc: f64,
    pub skin_max_degc: f64,
    pub junction_sustained_degc: f64,
    pub junction_burst_degc: f64,
    pub batt_charge_degc: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ccx_max_deflection_mm: Option<f64>,
    pub clean: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ThermalMecProofGraph {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub contract_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub device_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stackup: Option<StackupSummary>,
    pub fpc: FpcCheckSummary,
    pub assembly: AssemblyCheckSummary,
    pub acoustic_pairs_checked: usize,
    pub acoustic_clean: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub thermal: Option<ThermalSummary>,
}

fn make_diag(
    code: DiagnosticCode,
    subcode: &str,
    severity: Severity,
    target: impl Into<String>,
    message: impl Into<String>,
    hint: impl Into<String>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: Some(String::from(subcode)),
        severity,
        target: Some(target.into()),
        location: None,
        message: message.into(),
        measured: None,
        limit: None,
        hint: Some(hint.into()),
        suggested_fix: None,
    }
}

fn with_metrics(
    mut diag: Diagnostic,
    measured: Option<f64>,
    limit: Option<f64>,
    suggested_fix: Option<SuggestedFix>,
) -> Diagnostic {
    diag.measured = measured;
    diag.limit = limit;
    diag.suggested_fix = suggested_fix;
    diag
}

fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}

fn is_battery_part(part_id: &str) -> bool {
    let low = part_id.to_ascii_lowercase();
    low.contains("battery") || low.contains("batt")
}

fn is_negator(tok: &str) -> bool {
    matches!(tok, "no" | "non" | "without")
}

fn forbidden_tool(tool: &str) -> Option<&'static str> {
    let low = tool.to_ascii_lowercase();
    let tokens: Vec<&str> = low
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|t| !t.is_empty())
        .collect();
    for (i, tok) in tokens.iter().enumerate() {
        let prev_neg = i > 0 && is_negator(tokens[i - 1]);
        if !prev_neg && tok.starts_with("epox") {
            return Some("epoxy");
        }
        if !prev_neg && (tok.starts_with("weld") || tok.ends_with("weld")) {
            return Some("weld");
        }
        if !prev_neg && *tok == "permanent" && tokens.get(i + 1) == Some(&"adhesive") {
            return Some("permanent_adhesive");
        }
    }
    None
}

fn dist3(a: [f64; 3], b: [f64; 3]) -> f64 {
    let dx = a[0] - b[0];
    let dy = a[1] - b[1];
    let dz = a[2] - b[2];
    (dx * dx + dy * dy + dz * dz).sqrt()
}

/// Evaluates all 7 deterministic mechanical, acoustic, and thermal invariants.
#[must_use]
pub fn evaluate_thermal_mec(
    bundle: &ThermalMecBundle,
    strict: bool,
) -> (VerifierReport, ThermalMecProofGraph) {
    let start = Instant::now();
    let mut diags = Vec::new();

    let mut stackup_clean = true;
    let mut fpc_clean = true;
    let mut assembly_clean = true;
    let mut acoustic_clean = true;
    let mut thermal_clean = true;

    let mut stackup_summary: Option<StackupSummary> = None;
    let mut fpc_routes_checked = 0usize;
    let mut assembly_steps_checked = 0usize;
    let mut acoustic_pairs_checked = 0usize;
    let mut thermal_summary: Option<ThermalSummary> = None;

    // 1. Z_STACKUP_OVERFLOW (OVERFLOW, L1 error)
    if let Some(budget) = &bundle.budget {
        let mut nominal_sum = 0.0_f64;
        let mut tol_plus_sum = 0.0_f64;
        let mut tol_plus_sq_sum = 0.0_f64;
        let mut layer_invalid = false;

        for layer in &budget.z_stackup {
            if !layer.nominal_mm.is_finite() || layer.nominal_mm <= 0.0 {
                layer_invalid = true;
                stackup_clean = false;
                diags.push(with_metrics(
                    make_diag(
                        DiagnosticCode::Overflow,
                        "Z_STACKUP_OVERFLOW",
                        Severity::Error,
                        format!("z_stackup.{}", layer.layer_id),
                        format!(
                            "Stackup layer `{}` has non-positive or invalid nominal thickness ({:.4} mm).",
                            layer.layer_id, layer.nominal_mm
                        ),
                        "Set nominal_mm to a positive finite thickness.",
                    ),
                    Some(layer.nominal_mm),
                    Some(0.0),
                    None,
                ));
            }
            if !layer.tol_plus_mm.is_finite()
                || layer.tol_plus_mm < 0.0
                || !layer.tol_minus_mm.is_finite()
                || layer.tol_minus_mm < 0.0
            {
                layer_invalid = true;
                stackup_clean = false;
                let bad = if layer.tol_plus_mm < 0.0 || !layer.tol_plus_mm.is_finite() {
                    layer.tol_plus_mm
                } else {
                    layer.tol_minus_mm
                };
                diags.push(with_metrics(
                    make_diag(
                        DiagnosticCode::Overflow,
                        "Z_STACKUP_OVERFLOW",
                        Severity::Error,
                        format!("z_stackup.{}", layer.layer_id),
                        format!(
                            "Stackup layer `{}` has negative or invalid tolerance ({:.4} mm).",
                            layer.layer_id, bad
                        ),
                        "Specify non-negative tol_plus_mm and tol_minus_mm.",
                    ),
                    Some(bad),
                    Some(0.0),
                    None,
                ));
            }
            nominal_sum += layer.nominal_mm;
            tol_plus_sum += layer.tol_plus_mm.max(0.0);
            tol_plus_sq_sum += layer.tol_plus_mm.max(0.0).powi(2);
        }

        let worst_case_max = nominal_sum + tol_plus_sum;
        let rss_max = nominal_sum + tol_plus_sq_sum.sqrt();
        let z_limit = budget.envelope.z_max_mm;
        if worst_case_max > z_limit + EPS {
            stackup_clean = false;
            diags.push(with_metrics(
                make_diag(
                    DiagnosticCode::Overflow,
                    "Z_STACKUP_OVERFLOW",
                    Severity::Error,
                    "envelope.z_max_mm",
                    format!(
                        "Worst-case Z-stackup ({worst_case_max:.3} mm; nominal {nominal_sum:.3} mm, RSS {rss_max:.3} mm) exceeds envelope z_max_mm ({z_limit:.3} mm)."
                    ),
                    "Thin internal layers, tighten tolerances, or increase envelope.z_max_mm.",
                ),
                Some(round3(worst_case_max)),
                Some(z_limit),
                Some(SuggestedFix {
                    action: String::from("reduce_z_stackup"),
                    params: json!({
                        "excess_mm": round3(worst_case_max - z_limit),
                        "nominal_sum_mm": round3(nominal_sum),
                        "rss_max_mm": round3(rss_max),
                    }),
                    target_file: None,
                }),
            ));
        }

        stackup_summary = Some(StackupSummary {
            layer_count: budget.z_stackup.len(),
            nominal_sum_mm: round3(nominal_sum),
            worst_case_max_mm: round3(worst_case_max),
            rss_max_mm: round3(rss_max),
            z_limit_mm: z_limit,
            clean: stackup_clean && !layer_invalid,
        });
    }

    // 2. FPC_BEND_RADIUS_VIOLATION (CLEARANCE, L1 error)
    if let Some(mech) = &bundle.mechanical {
        for route in mech.fpc_routes.as_deref().unwrap_or(&[]) {
            fpc_routes_checked += 1;
            let actual = route.actual_min_radius_mm;
            let min_req = route.min_bend_radius_mm;
            if !actual.is_finite()
                || actual <= 0.0
                || !min_req.is_finite()
                || actual < min_req - EPS
            {
                fpc_clean = false;
                diags.push(with_metrics(
                    make_diag(
                        DiagnosticCode::Clearance,
                        "FPC_BEND_RADIUS_VIOLATION",
                        Severity::Error,
                        format!("fpc.{}", route.id),
                        format!(
                            "FPC route `{}` ({} -> {}) bend radius ({actual:.3} mm) violates minimum ({min_req:.3} mm).",
                            route.id, route.from_ref, route.to_ref
                        ),
                        "Increase flex service loop radius or select a thinner polyimide flex stackup.",
                    ),
                    Some(actual),
                    Some(min_req),
                    Some(SuggestedFix {
                        action: String::from("increase_fpc_bend_radius"),
                        params: json!({
                            "route_id": route.id,
                            "min_required_mm": min_req,
                        }),
                        target_file: None,
                    }),
                ));
            }
        }

        // 3. ASSEMBLY_UNREACHABLE (OCCLUSION, L1 error)
        if let Some(seq) = &mech.assembly_sequence {
            let mut prev_step: Option<u32> = None;
            let mut battery_idx: Option<usize> = None;
            let battery_replaceable = bundle
                .budget
                .as_ref()
                .is_some_and(|b| b.battery.replaceable);

            for (idx, step) in seq.iter().enumerate() {
                assembly_steps_checked += 1;

                if step.step == 0 || prev_step.is_some_and(|p| step.step <= p) {
                    assembly_clean = false;
                    diags.push(with_metrics(
                        make_diag(
                            DiagnosticCode::Occlusion,
                            "ASSEMBLY_UNREACHABLE",
                            Severity::Error,
                            format!("assembly.step.{}", step.part_id),
                            format!(
                                "Assembly step `{}` for `{}` is non-positive or not strictly increasing (previous: {:?}).",
                                step.step, step.part_id, prev_step
                            ),
                            "Assign strictly increasing positive step numbers starting at 1.",
                        ),
                        Some(f64::from(step.step)),
                        prev_step.map(|p| f64::from(p + 1)),
                        None,
                    ));
                }
                prev_step = Some(step.step);

                if let Some(tool) = &step.tool
                    && let Some(bad_tok) = forbidden_tool(tool)
                {
                    assembly_clean = false;
                    diags.push(make_diag(
                        DiagnosticCode::Occlusion,
                        "ASSEMBLY_UNREACHABLE",
                        Severity::Error,
                        format!("assembly.{}.tool", step.part_id),
                        format!(
                            "Assembly step {} (`{}`) uses non-serviceable tool `{tool}` matching `{bad_tok}`.",
                            step.step, step.part_id
                        ),
                        "Replace permanent adhesive, epoxy, or weld with fasteners or pull-tabs.",
                    ));
                }

                // In assembly order, later steps sit on top and are removed first.
                // A non-serviceable step therefore blocks earlier serviceable parts installed
                // underneath it along the same insertion axis (not later steps placed after it).
                if !step.serviceable {
                    let blocks_earlier = seq[..idx].iter().any(|earlier| {
                        earlier.serviceable && earlier.insertion_axis == step.insertion_axis
                    });
                    if blocks_earlier {
                        assembly_clean = false;
                        diags.push(make_diag(
                            DiagnosticCode::Occlusion,
                            "ASSEMBLY_UNREACHABLE",
                            Severity::Error,
                            format!("assembly.{}", step.part_id),
                            format!(
                                "Non-serviceable assembly step {} (`{}`) blocks earlier serviceable parts along the same insertion axis.",
                                step.step, step.part_id
                            ),
                            "Make outer assembly steps serviceable or reorder earlier non-serviceable parts underneath.",
                        ));
                    }
                }

                if battery_idx.is_none() && is_battery_part(&step.part_id) {
                    battery_idx = Some(idx);
                }
            }

            if battery_replaceable {
                match battery_idx {
                    None => {
                        assembly_clean = false;
                        diags.push(make_diag(
                            DiagnosticCode::Occlusion,
                            "ASSEMBLY_UNREACHABLE",
                            Severity::Error,
                            "assembly.battery",
                            "Budget requires replaceable battery, but assembly_sequence has no battery step.",
                            "Add a serviceable battery step (e.g. battery_pack with pull_tab_no_glue).",
                        ));
                    }
                    Some(b_idx) => {
                        let b_step = &seq[b_idx];
                        if !b_step.serviceable {
                            assembly_clean = false;
                            diags.push(make_diag(
                                DiagnosticCode::Occlusion,
                                "ASSEMBLY_UNREACHABLE",
                                Severity::Error,
                                format!("assembly.{}", b_step.part_id),
                                format!(
                                    "Battery step {} (`{}`) is marked serviceable=false despite replaceable battery budget.",
                                    b_step.step, b_step.part_id
                                ),
                                "Mark the battery assembly step serviceable=true with a reversible fastener or pull-tab.",
                            ));
                        }
                        for later in &seq[b_idx + 1..] {
                            if !later.serviceable {
                                assembly_clean = false;
                                diags.push(make_diag(
                                    DiagnosticCode::Occlusion,
                                    "ASSEMBLY_UNREACHABLE",
                                    Severity::Error,
                                    format!("assembly.{}", later.part_id),
                                    format!(
                                        "Step {} (`{}`) after replaceable battery (`{}`) is not serviceable and blocks battery access.",
                                        later.step, later.part_id, b_step.part_id
                                    ),
                                    "Ensure every component removed before accessing the battery is serviceable.",
                                ));
                            }
                        }
                    }
                }
            }
        } else if bundle
            .budget
            .as_ref()
            .is_some_and(|b| b.battery.replaceable)
        {
            assembly_clean = false;
            diags.push(make_diag(
                DiagnosticCode::Occlusion,
                "ASSEMBLY_UNREACHABLE",
                Severity::Error,
                "assembly.battery",
                "Budget requires replaceable battery, but assembly_sequence is missing.",
                "Declare assembly_sequence with a serviceable battery step.",
            ));
        }

        // 4. ACOUSTIC_FEEDBACK_LEAK (CLEARANCE, L2 warning)
        let speakers: Vec<_> = mech
            .external_datums
            .iter()
            .filter(|d| matches!(d.kind, DatumKind::Speaker | DatumKind::Earpiece))
            .collect();
        let mics: Vec<_> = mech
            .external_datums
            .iter()
            .filter(|d| matches!(d.kind, DatumKind::Microphone))
            .collect();

        for spk in &speakers {
            for mic in &mics {
                acoustic_pairs_checked += 1;
                let d = dist3(spk.center_mm, mic.center_mm);
                if spk.axis == mic.axis && d < SAME_AXIS_MIN_MM - EPS {
                    acoustic_clean = false;
                    diags.push(with_metrics(
                        make_diag(
                            DiagnosticCode::Clearance,
                            "ACOUSTIC_FEEDBACK_LEAK",
                            Severity::Warning,
                            format!("acoustic.{}:{}", spk.id, mic.id),
                            format!(
                                "Same-axis speaker `{}` and microphone `{}` are only {d:.2} mm apart (recommended >= {SAME_AXIS_MIN_MM:.1} mm).",
                                spk.id, mic.id
                            ),
                            "Increase acoustic port separation or add an internal gasket barrier.",
                        ),
                        Some(round3(d)),
                        Some(SAME_AXIS_MIN_MM),
                        None,
                    ));
                } else if d < EUCLIDEAN_MIN_MM - EPS {
                    acoustic_clean = false;
                    diags.push(with_metrics(
                        make_diag(
                            DiagnosticCode::Clearance,
                            "ACOUSTIC_FEEDBACK_LEAK",
                            Severity::Warning,
                            format!("acoustic.{}:{}", spk.id, mic.id),
                            format!(
                                "Speaker `{}` and microphone `{}` are only {d:.2} mm apart in 3D (recommended >= {EUCLIDEAN_MIN_MM:.1} mm).",
                                spk.id, mic.id
                            ),
                            "Increase 3D separation between speaker cavity and microphone port.",
                        ),
                        Some(round3(d)),
                        Some(EUCLIDEAN_MIN_MM),
                        None,
                    ));
                }
            }
        }
    }

    if let Some(seal) = &bundle.acoustic_seal
        && let Some(pct) = seal.gasket_compression_pct
        && (!pct.is_finite() || pct < GASKET_MIN_PCT - EPS || pct > GASKET_MAX_PCT + EPS)
    {
        acoustic_clean = false;
        let limit = if pct < GASKET_MIN_PCT {
            GASKET_MIN_PCT
        } else {
            GASKET_MAX_PCT
        };
        diags.push(with_metrics(
            make_diag(
                DiagnosticCode::Clearance,
                "ACOUSTIC_FEEDBACK_LEAK",
                Severity::Warning,
                "acoustic.gasket_compression_pct",
                format!(
                    "Acoustic gasket compression ({pct:.1}%) is outside recommended [{GASKET_MIN_PCT:.0}%, {GASKET_MAX_PCT:.0}%] band."
                ),
                "Adjust gasket thickness or boss standoff height for 20-40% compression.",
            ),
            Some(pct),
            Some(limit),
            None,
        ));
    }

    // 5–7. Thermal limits (sim_results or offline analytic model)
    let solver_backend = if bundle
        .sim_results
        .as_ref()
        .is_some_and(|s| s.solver == "ElmerSolver")
    {
        String::from("ElmerSolver")
    } else {
        String::from("analytic")
    };

    if let Some(budget) = &bundle.budget {
        let lim = &budget.thermal_limits;
        let t_amb = lim.ambient_ref_degc;
        let p_sustained_w = bundle.intent.as_ref().map_or(0.0, |it| {
            it.instances
                .iter()
                .filter_map(|i| i.power_mw_sustained)
                .sum::<f64>()
                / 1000.0
        });
        let p_max_inst_sust_w = bundle.intent.as_ref().map_or(0.0, |it| {
            it.instances
                .iter()
                .filter_map(|i| i.power_mw_sustained)
                .fold(0.0_f64, f64::max)
                / 1000.0
        });
        let p_max_inst_burst_w = bundle.intent.as_ref().map_or(0.0, |it| {
            it.instances
                .iter()
                .filter_map(|i| i.power_mw_burst)
                .fold(0.0_f64, f64::max)
                / 1000.0
        });

        let (skin_avg, skin_max, j_sust, j_burst, batt_chg, ccx_defl) =
            if let Some(sim) = &bundle.sim_results {
                (
                    sim.skin_avg_degc.unwrap_or(sim.skin_max_degc),
                    sim.skin_max_degc,
                    sim.junction_sustained_degc,
                    sim.junction_burst_degc,
                    sim.batt_charge_degc,
                    sim.ccx_max_deflection_mm,
                )
            } else {
                let x_m = budget.envelope.x_max_mm / 1000.0;
                let y_m = budget.envelope.y_max_mm / 1000.0;
                let z_m = budget.envelope.z_max_mm / 1000.0;
                let area_m2 = (2.0 * (x_m * y_m + x_m * z_m + y_m * z_m)).max(1e-6);
                let dt_avg = p_sustained_w / (H_EFF_W_M2K * area_m2);
                let t_skin_avg = t_amb + dt_avg;
                let t_skin_max = t_amb + dt_avg * HOTSPOT_FACTOR;
                let t_j_sust = t_skin_max + p_max_inst_sust_w * R_JC_CS_SUST_K_W;
                let t_j_burst = t_skin_max + p_max_inst_burst_w * R_JC_CS_BURST_K_W;
                let i_chg = budget.battery.max_charge_a.unwrap_or(0.0);
                let t_batt = t_amb + (i_chg * i_chg) * 0.06 * 8.0 + 0.65 * (t_skin_avg - t_amb);
                (t_skin_avg, t_skin_max, t_j_sust, t_j_burst, t_batt, None)
            };

        // 5. THERMAL_SKIN_LIMIT (OVERFLOW, L1 error)
        if skin_max > lim.skin_max_degc + EPS {
            thermal_clean = false;
            diags.push(with_metrics(
                make_diag(
                    DiagnosticCode::Overflow,
                    "THERMAL_SKIN_LIMIT",
                    Severity::Error,
                    "thermal.skin_max_degc",
                    format!(
                        "Peak skin temperature ({skin_max:.2} C) exceeds limit ({:.2} C).",
                        lim.skin_max_degc
                    ),
                    "Reduce sustained power draw or enlarge graphite/vapor-chamber spreading area.",
                ),
                Some(round3(skin_max)),
                Some(lim.skin_max_degc),
                Some(SuggestedFix {
                    action: String::from("throttle_or_spread_heat"),
                    params: json!({
                        "excess_degc": round3(skin_max - lim.skin_max_degc),
                    }),
                    target_file: None,
                }),
            ));
        }

        // 6. THERMAL_JUNCTION_LIMIT (OVERFLOW, L1 error)
        if j_sust > lim.junction_sustained_max_degc + EPS {
            thermal_clean = false;
            diags.push(with_metrics(
                make_diag(
                    DiagnosticCode::Overflow,
                    "THERMAL_JUNCTION_LIMIT",
                    Severity::Error,
                    "thermal.junction_sustained_degc",
                    format!(
                        "Sustained junction temperature ({j_sust:.2} C) exceeds limit ({:.2} C).",
                        lim.junction_sustained_max_degc
                    ),
                    "Lower R_jc/R_cs interface resistance or throttle sustained SoC load.",
                ),
                Some(round3(j_sust)),
                Some(lim.junction_sustained_max_degc),
                None,
            ));
        }
        if j_burst > lim.junction_burst_max_degc + EPS {
            thermal_clean = false;
            diags.push(with_metrics(
                make_diag(
                    DiagnosticCode::Overflow,
                    "THERMAL_JUNCTION_LIMIT",
                    Severity::Error,
                    "thermal.junction_burst_degc",
                    format!(
                        "Burst junction temperature ({j_burst:.2} C) exceeds limit ({:.2} C).",
                        lim.junction_burst_max_degc
                    ),
                    "Reduce burst power limit or shorten DVFS boost duration.",
                ),
                Some(round3(j_burst)),
                Some(lim.junction_burst_max_degc),
                None,
            ));
        }

        // Optional per-component Tj_max checks when ComponentTruth[] are supplied.
        if let (Some(intent), Some(truths)) = (&bundle.intent, &bundle.truths) {
            for inst in &intent.instances {
                let Some(tj_max) = truths
                    .iter()
                    .find(|t| t.mpn == inst.mpn)
                    .and_then(|t| t.body_bounds_mm.tj_max_degc)
                else {
                    continue;
                };
                let p_sust_i = inst.power_mw_sustained.unwrap_or(0.0) / 1000.0;
                let p_burst_i = inst.power_mw_burst.unwrap_or(0.0) / 1000.0;
                let tj_i_sust = skin_max + p_sust_i * R_JC_CS_SUST_K_W;
                let tj_i_burst = skin_max + p_burst_i * R_JC_CS_BURST_K_W;
                if tj_i_sust > tj_max + EPS {
                    thermal_clean = false;
                    diags.push(with_metrics(
                        make_diag(
                            DiagnosticCode::Overflow,
                            "THERMAL_JUNCTION_LIMIT",
                            Severity::Error,
                            format!("thermal.{}.sustained", inst.refdes),
                            format!(
                                "Component `{}` ({}) sustained Tj ({tj_i_sust:.2} C) exceeds truth tj_max_degc ({tj_max:.2} C).",
                                inst.refdes, inst.mpn
                            ),
                            "Improve heatsinking for this component or reduce its sustained power.",
                        ),
                        Some(round3(tj_i_sust)),
                        Some(tj_max),
                        None,
                    ));
                }
                if tj_i_burst > tj_max + EPS {
                    thermal_clean = false;
                    diags.push(with_metrics(
                        make_diag(
                            DiagnosticCode::Overflow,
                            "THERMAL_JUNCTION_LIMIT",
                            Severity::Error,
                            format!("thermal.{}.burst", inst.refdes),
                            format!(
                                "Component `{}` ({}) burst Tj ({tj_i_burst:.2} C) exceeds truth tj_max_degc ({tj_max:.2} C).",
                                inst.refdes, inst.mpn
                            ),
                            "Cap burst power for this component or shorten peak duration.",
                        ),
                        Some(round3(tj_i_burst)),
                        Some(tj_max),
                        None,
                    ));
                }
            }
        }

        // 7. THERMAL_BATT_CHARGE_LIMIT (OVERFLOW, L1 error)
        if batt_chg > lim.batt_charge_max_degc + EPS {
            thermal_clean = false;
            diags.push(with_metrics(
                make_diag(
                    DiagnosticCode::Overflow,
                    "THERMAL_BATT_CHARGE_LIMIT",
                    Severity::Error,
                    "thermal.batt_charge_degc",
                    format!(
                        "Battery charging temperature ({batt_chg:.2} C) exceeds JEITA limit ({:.2} C).",
                        lim.batt_charge_max_degc
                    ),
                    "Reduce max_charge_a or isolate battery bay from high-power SoC zone.",
                ),
                Some(round3(batt_chg)),
                Some(lim.batt_charge_max_degc),
                None,
            ));
        }

        thermal_summary = Some(ThermalSummary {
            solver_backend: solver_backend.clone(),
            power_sustained_w: round3(p_sustained_w),
            skin_avg_degc: round3(skin_avg),
            skin_max_degc: round3(skin_max),
            junction_sustained_degc: round3(j_sust),
            junction_burst_degc: round3(j_burst),
            batt_charge_degc: round3(batt_chg),
            ccx_max_deflection_mm: ccx_defl,
            clean: thermal_clean,
        });
    } else if let Some(sim) = &bundle.sim_results {
        thermal_summary = Some(ThermalSummary {
            solver_backend: solver_backend.clone(),
            power_sustained_w: 0.0,
            skin_avg_degc: round3(sim.skin_avg_degc.unwrap_or(sim.skin_max_degc)),
            skin_max_degc: round3(sim.skin_max_degc),
            junction_sustained_degc: round3(sim.junction_sustained_degc),
            junction_burst_degc: round3(sim.junction_burst_degc),
            batt_charge_degc: round3(sim.batt_charge_degc),
            ccx_max_deflection_mm: sim.ccx_max_deflection_mm,
            clean: true,
        });
    }

    let elapsed_ms = u64::try_from(start.elapsed().as_millis()).unwrap_or(u64::MAX);
    let mut report = VerifierReport::from_diagnostics(TOOL_NAME, strict, Some(elapsed_ms), diags);

    if let Some(st) = &stackup_summary {
        report
            .metrics
            .insert(String::from("z_nominal_sum_mm"), json!(st.nominal_sum_mm));
        report.metrics.insert(
            String::from("z_worst_case_max_mm"),
            json!(st.worst_case_max_mm),
        );
        report
            .metrics
            .insert(String::from("z_rss_max_mm"), json!(st.rss_max_mm));
        report
            .metrics
            .insert(String::from("z_limit_mm"), json!(st.z_limit_mm));
    }
    report.metrics.insert(
        String::from("fpc_routes_checked"),
        json!(fpc_routes_checked),
    );
    report.metrics.insert(
        String::from("assembly_steps_checked"),
        json!(assembly_steps_checked),
    );
    report.metrics.insert(
        String::from("acoustic_pairs_checked"),
        json!(acoustic_pairs_checked),
    );
    if let Some(th) = &thermal_summary {
        report.metrics.insert(
            String::from("power_sustained_w"),
            json!(th.power_sustained_w),
        );
        report
            .metrics
            .insert(String::from("skin_avg_degc"), json!(th.skin_avg_degc));
        report
            .metrics
            .insert(String::from("skin_max_degc"), json!(th.skin_max_degc));
        report.metrics.insert(
            String::from("junction_sustained_degc"),
            json!(th.junction_sustained_degc),
        );
        report.metrics.insert(
            String::from("junction_burst_degc"),
            json!(th.junction_burst_degc),
        );
        report
            .metrics
            .insert(String::from("batt_charge_degc"), json!(th.batt_charge_degc));
        if let Some(defl) = th.ccx_max_deflection_mm {
            report
                .metrics
                .insert(String::from("ccx_max_deflection_mm"), json!(defl));
        }
    }
    if let Some(sim) = &bundle.sim_results {
        if let Some(ms) = sim.elapsed_ms {
            report
                .metrics
                .insert(String::from("elmer_elapsed_ms"), json!(ms));
        }
        if let Some(nodes) = sim.mesh_nodes {
            report
                .metrics
                .insert(String::from("elmer_mesh_nodes"), json!(nodes));
        }
    }

    report
        .facts
        .insert(String::from("stackup_clean"), json!(stackup_clean));
    report
        .facts
        .insert(String::from("fpc_clean"), json!(fpc_clean));
    report
        .facts
        .insert(String::from("assembly_clean"), json!(assembly_clean));
    report
        .facts
        .insert(String::from("acoustic_clean"), json!(acoustic_clean));
    report
        .facts
        .insert(String::from("thermal_clean"), json!(thermal_clean));
    report
        .facts
        .insert(String::from("solver_backend"), json!(solver_backend));

    let proof = ThermalMecProofGraph {
        contract_id: bundle.mechanical.as_ref().map(|m| m.contract_id.clone()),
        device_id: bundle.budget.as_ref().map(|b| b.device_id.clone()),
        stackup: stackup_summary,
        fpc: FpcCheckSummary {
            routes_checked: fpc_routes_checked,
            clean: fpc_clean,
        },
        assembly: AssemblyCheckSummary {
            steps_checked: assembly_steps_checked,
            battery_replaceable_required: bundle
                .budget
                .as_ref()
                .is_some_and(|b| b.battery.replaceable),
            clean: assembly_clean,
        },
        acoustic_pairs_checked,
        acoustic_clean,
        thermal: thermal_summary,
    };

    (report, proof)
}
