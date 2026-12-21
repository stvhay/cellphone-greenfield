//! Deterministic power, sequencing, battery safety, IR/PDN, and SPICE lint rules.
//!
//! Covers all 10 registered §4.2 subcodes in `CONTRACT.md`:
//!   1. `RAIL_OVERCURRENT`         (`ERC_ERROR`, L1)
//!   2. `RAIL_SEQ_CYCLE`           (`OVERCONSTRAINED`, L1)
//!   3. `RAIL_SEQ_ORDER_VIOLATION` (`TIMING`, L1)
//!   4. `RAIL_VOLTAGE_MISMATCH`    (`ERC_ERROR`, L1)
//!   5. `BATT_SAFETY_MISSING`      (`ERC_ERROR`, L1)
//!   6. `PD_SINK_UNPROTECTED`      (`ERC_ERROR`, L1)
//!   7. `IR_DROP_EXCEEDED`         (`DRC_ERROR`, L1)
//!   8. `PDN_IMPEDANCE_EXCEEDED`   (`DRC_ERROR`, L1)
//!   9. `SPICE_INSTABILITY`        (`PHASE`, L1)
//!  10. `SPICE_RIPPLE_EXCEEDED`    (`CLIPPING`, L1)

use std::collections::{BTreeMap, BTreeSet};
use std::time::Instant;

use phone_contract::truth::SequencingDirection;
use phone_contract::{
    ComponentTruth, Diagnostic, DiagnosticCode, ElectricalIntent, PhoneBudget, Severity,
    SuggestedFix, VerifierReport,
};
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::ngspice::{
    EeSimResult, NgspiceConfig, PdnModel, RailSimMetric, ResolvedRailModel, resolve_rail_model,
};

/// Tool identifier emitted in `VerifierReport::tool` and MCP `serverInfo`.
pub const TOOL_NAME: &str = "ee-verify-mcp";

const EPS: f64 = 1e-6;
const DERATE_FACTOR: f64 = 0.85;
const MIN_PHASE_MARGIN_DEG: f64 = 45.0;
const DEFAULT_V_TOL_PCT: f64 = 3.0;
const DEFAULT_MAX_IR_DROP_PCT: f64 = 3.0;
const DEFAULT_RIPPLE_FRACTION: f64 = 0.02;

/// Combined input bundle accepted by `ee-verify-mcp eval` / `inspect` / `export`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EeBundle {
    pub intent: ElectricalIntent,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub truths: Option<Vec<ComponentTruth>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub budget: Option<PhoneBudget>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pdn_models: Option<Vec<PdnModel>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sim_results: Option<EeSimResult>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ngspice: Option<NgspiceConfig>,
}

/// Parses either a full [`EeBundle`] JSON payload or a bare [`ElectricalIntent`].
pub fn parse_input_json(raw: &str) -> Result<EeBundle, String> {
    let val: serde_json::Value =
        serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    if val.get("intent").is_some() {
        serde_json::from_value::<EeBundle>(val).map_err(|e| format!("invalid EeBundle: {e}"))
    } else {
        let intent: ElectricalIntent =
            serde_json::from_value(val).map_err(|e| format!("invalid ElectricalIntent: {e}"))?;
        Ok(EeBundle {
            intent,
            truths: None,
            budget: None,
            pdn_models: None,
            sim_results: None,
            ngspice: None,
        })
    }
}

/// Per-rail computed metrics exposed in the proof graph and `inspect(target=...)`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RailProof {
    pub rail_id: String,
    pub v_nom_v: f64,
    pub derated_cap_ma: f64,
    pub load_ma_steady: f64,
    pub load_ma_burst: f64,
    pub ir_drop_pct: f64,
    pub max_ir_drop_pct: f64,
    pub z_target_mohm: f64,
    pub z_peak_mohm: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub z_peak_khz: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ripple_mvpp: Option<f64>,
    pub max_ripple_mvpp: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub phase_margin_deg: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub v_avg_v: Option<f64>,
}

/// Summary proof graph returned by `ee-verify-mcp inspect` and `export`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EeProofGraph {
    pub board_id: String,
    pub rails_checked: usize,
    pub sequencing_edges_checked: usize,
    pub truths_matched: usize,
    pub cycle_detected: bool,
    pub battery_safe: bool,
    pub pd_sink_protected: bool,
    pub solver_backend: String,
    pub rails: Vec<RailProof>,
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

fn c_inv_add(a: (f64, f64), b: (f64, f64)) -> (f64, f64) {
    (a.0 + b.0, a.1 + b.1)
}

fn c_inv(z: (f64, f64)) -> (f64, f64) {
    let denom = z.0 * z.0 + z.1 * z.1;
    if denom <= 1e-30 {
        (0.0, 0.0)
    } else {
        (z.0 / denom, -z.1 / denom)
    }
}

fn cap_impedance(freq_hz: f64, c_uf: f64, esr_mohm: f64, esl_nh: f64) -> (f64, f64) {
    let w = 2.0 * std::f64::consts::PI * freq_hz;
    let c_f = (c_uf * 1e-6).max(1e-12);
    let r = (esr_mohm * 1e-3).max(1e-6);
    let l = (esl_nh * 1e-9).max(0.0);
    (r, w * l - 1.0 / (w * c_f))
}

/// Computes analytic peak `|Z(f)|` (`mOhm`) and frequency (`kHz`) across `10 kHz .. 10 MHz`.
fn analytic_pdn_peak(m: &ResolvedRailModel) -> (f64, f64) {
    let r_vrm = (m.r_path_mohm * 1e-3).max(1e-6);
    let y_vrm = c_inv((r_vrm, 0.0));
    let mut best_mohm = 0.0_f64;
    let mut best_khz = 10.0_f64;
    for i in 0..=240_u32 {
        let f_hz = 10.0_f64.powf(4.0 + 3.0 * (f64::from(i) / 240.0));
        let z_b = cap_impedance(f_hz, m.c_bulk_uf, m.esr_bulk_mohm, m.esl_bulk_nh);
        let z_m = cap_impedance(f_hz, m.c_mlcc_uf, m.esr_mlcc_mohm, m.esl_mlcc_nh);
        let y_tot = c_inv_add(y_vrm, c_inv_add(c_inv(z_b), c_inv(z_m)));
        let z_tot = c_inv(y_tot);
        let z_mohm = z_tot.0.hypot(z_tot.1) * 1000.0;
        if z_mohm > best_mohm {
            best_mohm = z_mohm;
            best_khz = f_hz / 1000.0;
        }
    }
    (best_mohm, best_khz)
}

/// Computes analytic switching buck peak-to-peak output ripple (`mVpp`).
fn analytic_buck_ripple_mvpp(m: &ResolvedRailModel, f_sw_mhz: f64) -> f64 {
    let f_sw = (f_sw_mhz * 1e6).max(1e3);
    let v_nom = m.v_nom_v.max(0.05);
    let v_in = m.v_in_v.max(v_nom + 0.1);
    let duty = (v_nom / v_in).clamp(0.05, 0.95);
    let l_h = (m.l_ind_uh * 1e-6).max(1e-9);
    let delta_i = v_nom * (1.0 - duty) / (l_h * f_sw);
    let c_out_f = ((m.c_bulk_uf + m.c_mlcc_uf) * 1e-6).max(1e-9);
    let esr_b = (m.esr_bulk_mohm * 1e-3).max(1e-6);
    let esr_m = (m.esr_mlcc_mohm * 1e-3).max(1e-6);
    let esr_eff = (esr_b * esr_m) / (esr_b + esr_m);
    delta_i * (esr_eff + 1.0 / (8.0 * f_sw * c_out_f)) * 1000.0
}

/// Computes analytic phase-margin estimate (`deg`) from explicit RLC damping ratio if supplied.
fn analytic_phase_margin_deg(m: &ResolvedRailModel) -> f64 {
    let l_h = (m.l_ind_uh * 1e-6).max(1e-9);
    let c_f = ((m.c_bulk_uf + m.c_mlcc_uf) * 1e-6).max(1e-9);
    let esr_b = (m.esr_bulk_mohm * 1e-3).max(1e-6);
    let esr_m = (m.esr_mlcc_mohm * 1e-3).max(1e-6);
    let esr_eff = (esr_b * esr_m) / (esr_b + esr_m);
    let r_series = (m.dcr_mohm * 1e-3).max(0.0) + esr_eff;
    let z0 = (l_h / c_f).sqrt();
    let zeta = (0.5 * r_series / z0).max(0.01);
    let disc = ((1.0 + 4.0 * zeta.powi(4)).sqrt() - 2.0 * zeta * zeta).max(1e-12);
    (2.0 * zeta / disc.sqrt()).atan().to_degrees()
}

fn find_cycles_dfs(
    node: &str,
    adj: &BTreeMap<String, Vec<(String, f64)>>,
    color: &mut BTreeMap<String, u8>,
    cycle_edges: &mut Vec<(String, String)>,
) {
    color.insert(node.to_string(), 1);
    if let Some(neighbors) = adj.get(node) {
        for (next, _) in neighbors {
            let state = *color.get(next.as_str()).unwrap_or(&0);
            if state == 1 {
                cycle_edges.push((node.to_string(), next.clone()));
            } else if state == 0 {
                find_cycles_dfs(next, adj, color, cycle_edges);
            }
        }
    }
    color.insert(node.to_string(), 2);
}

fn find_path_delay_bounds(
    start: &str,
    goal: &str,
    adj: &BTreeMap<String, Vec<(String, f64)>>,
    visiting: &mut BTreeSet<String>,
    acc_delay: f64,
    bounds: &mut Option<(f64, f64)>,
) {
    if start == goal {
        match bounds {
            Some((mn, mx)) => {
                *mn = mn.min(acc_delay);
                *mx = mx.max(acc_delay);
            }
            None => *bounds = Some((acc_delay, acc_delay)),
        }
        return;
    }
    if !visiting.insert(start.to_string()) {
        return;
    }
    if let Some(neighbors) = adj.get(start) {
        for (next, delay) in neighbors {
            if *delay >= 0.0 && delay.is_finite() {
                find_path_delay_bounds(next, goal, adj, visiting, acc_delay + delay, bounds);
            }
        }
    }
    visiting.remove(start);
}

/// Evaluates all 10 deterministic §4.2 power, sequencing, battery, IR/PDN, and SPICE checks.
#[must_use]
pub fn evaluate_ee(bundle: &EeBundle, strict: bool) -> (VerifierReport, EeProofGraph) {
    let start = Instant::now();
    let mut diags = Vec::new();
    let mut rail_proofs = Vec::new();
    let intent = &bundle.intent;
    let truths = bundle.truths.as_deref().unwrap_or(&[]);
    let pdn_models = bundle.pdn_models.as_deref().unwrap_or(&[]);
    let sim_rails: BTreeMap<&str, &RailSimMetric> = bundle
        .sim_results
        .as_ref()
        .map(|s| s.rails.iter().map(|r| (r.rail_id.as_str(), r)).collect())
        .unwrap_or_default();

    let solver_backend = bundle
        .sim_results
        .as_ref()
        .filter(|s| s.solver == "ngspice")
        .map_or_else(|| String::from("analytic"), |s| s.solver.clone());

    let instances_by_id: BTreeMap<&str, &phone_contract::Instance> = intent
        .instances
        .iter()
        .map(|i| (i.hierarchical_id.as_str(), i))
        .collect();

    let rail_set: BTreeSet<&str> = intent
        .power_rails
        .iter()
        .map(|r| r.rail_id.as_str())
        .collect();

    let matched_truths: Vec<&ComponentTruth> = truths
        .iter()
        .filter(|t| intent.instances.iter().any(|i| i.mpn == t.mpn))
        .collect();

    // 2. RAIL_SEQ_CYCLE (OVERCONSTRAINED, L1) & build sequencing adjacency map
    let mut adj: BTreeMap<String, Vec<(String, f64)>> = BTreeMap::new();
    let mut nodes: BTreeSet<String> = rail_set.iter().map(|s| (*s).to_string()).collect();
    for edge in &intent.sequencing_edges {
        nodes.insert(edge.from_rail.clone());
        nodes.insert(edge.to_rail.clone());
        adj.entry(edge.from_rail.clone())
            .or_default()
            .push((edge.to_rail.clone(), edge.delay_ms));
    }
    for neighbors in adj.values_mut() {
        neighbors.sort_by(|a, b| a.0.cmp(&b.0));
    }

    let mut color: BTreeMap<String, u8> = BTreeMap::new();
    let mut cycle_edges: Vec<(String, String)> = Vec::new();
    for node in &nodes {
        if *color.get(node.as_str()).unwrap_or(&0) == 0 {
            find_cycles_dfs(node, &adj, &mut color, &mut cycle_edges);
        }
    }
    let cycle_detected = !cycle_edges.is_empty();
    for (from, to) in &cycle_edges {
        diags.push(make_error(
            DiagnosticCode::Overconstrained,
            "RAIL_SEQ_CYCLE",
            format!("{from}->{to}"),
            format!("Power-rail sequencing cycle detected on edge `{from}` -> `{to}`."),
            "Break the enable/PGOOD feedback loop so power-rail sequencing forms a DAG.",
        ));
    }

    // 3. RAIL_SEQ_ORDER_VIOLATION (TIMING, L1)
    for edge in &intent.sequencing_edges {
        if !rail_set.contains(edge.from_rail.as_str()) {
            diags.push(make_error(
                DiagnosticCode::Timing,
                "RAIL_SEQ_ORDER_VIOLATION",
                format!("{}->{}", edge.from_rail, edge.to_rail),
                format!(
                    "Sequencing edge references undefined source rail `{}`.",
                    edge.from_rail
                ),
                "Define the source rail in `power_rails[]` or fix `from_rail`.",
            ));
        }
        if !rail_set.contains(edge.to_rail.as_str()) {
            diags.push(make_error(
                DiagnosticCode::Timing,
                "RAIL_SEQ_ORDER_VIOLATION",
                format!("{}->{}", edge.from_rail, edge.to_rail),
                format!(
                    "Sequencing edge references undefined destination rail `{}`.",
                    edge.to_rail
                ),
                "Define the destination rail in `power_rails[]` or fix `to_rail`.",
            ));
        }
        if !edge.delay_ms.is_finite() || edge.delay_ms < 0.0 {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::Timing,
                    "RAIL_SEQ_ORDER_VIOLATION",
                    format!("{}->{}", edge.from_rail, edge.to_rail),
                    format!(
                        "Sequencing edge `{}` -> `{}` has invalid negative delay ({:.3} ms).",
                        edge.from_rail, edge.to_rail, edge.delay_ms
                    ),
                    "Set `delay_ms` to a finite non-negative value.",
                ),
                Some(edge.delay_ms),
                Some(0.0),
                None,
            ));
        }
    }

    for truth in &matched_truths {
        for req_edge in truth.sequencing_edges.as_deref().unwrap_or(&[]) {
            if matches!(req_edge.direction, Some(SequencingDirection::PowerDown)) {
                continue;
            }
            if !rail_set.contains(req_edge.before_rail.as_str())
                && !rail_set.contains(req_edge.after_rail.as_str())
            {
                continue;
            }
            let mut visiting = BTreeSet::new();
            let mut bounds = None;
            find_path_delay_bounds(
                &req_edge.before_rail,
                &req_edge.after_rail,
                &adj,
                &mut visiting,
                0.0,
                &mut bounds,
            );
            let target = format!(
                "{}:{}->{}",
                truth.mpn, req_edge.before_rail, req_edge.after_rail
            );
            match bounds {
                None => {
                    diags.push(make_error(
                        DiagnosticCode::Timing,
                        "RAIL_SEQ_ORDER_VIOLATION",
                        target,
                        format!(
                            "Component `{}` requires `{}` before `{}`, but no sequencing path exists.",
                            truth.mpn, req_edge.before_rail, req_edge.after_rail
                        ),
                        "Add a directed sequencing edge (or chain) from `before_rail` to `after_rail`.",
                    ));
                }
                Some((min_delay, max_delay)) => {
                    if max_delay < req_edge.min_delay_ms - EPS {
                        diags.push(with_metrics(
                            make_error(
                                DiagnosticCode::Timing,
                                "RAIL_SEQ_ORDER_VIOLATION",
                                target,
                                format!(
                                    "Component `{}` sequencing delay `{}` -> `{}` ({max_delay:.3} ms) is below minimum ({:.3} ms).",
                                    truth.mpn,
                                    req_edge.before_rail,
                                    req_edge.after_rail,
                                    req_edge.min_delay_ms
                                ),
                                "Increase edge `delay_ms` to satisfy the IC power-up window.",
                            ),
                            Some(max_delay),
                            Some(req_edge.min_delay_ms),
                            None,
                        ));
                    } else if let Some(req_max) = req_edge.max_delay_ms
                        && min_delay > req_max + EPS
                    {
                        diags.push(with_metrics(
                            make_error(
                                DiagnosticCode::Timing,
                                "RAIL_SEQ_ORDER_VIOLATION",
                                target,
                                format!(
                                    "Component `{}` sequencing delay `{}` -> `{}` ({min_delay:.3} ms) exceeds maximum ({req_max:.3} ms).",
                                    truth.mpn, req_edge.before_rail, req_edge.after_rail
                                ),
                                "Reduce edge `delay_ms` to satisfy the IC power-up window.",
                            ),
                            Some(min_delay),
                            Some(req_max),
                            None,
                        ));
                    }
                }
            }
        }
    }

    // 5. BATT_SAFETY_MISSING (ERC_ERROR, L1)
    let bp = &intent.battery_protection;
    let batt_checks = [
        ("ovp", bp.ovp),
        ("uvp", bp.uvp),
        ("ocp", bp.ocp),
        ("ntc_jeita", bp.ntc_jeita),
        ("secondary_protector", bp.secondary_protector),
    ];
    let mut battery_safe = true;
    for (field, ok) in batt_checks {
        if !ok {
            battery_safe = false;
            diags.push(make_error(
                DiagnosticCode::ErcError,
                "BATT_SAFETY_MISSING",
                format!("battery_protection.{field}"),
                format!("Battery safety protection `{field}` is missing/disabled."),
                "Enable all required Li-Ion pack protections (OVP, UVP, OCP, NTC/JEITA, secondary protector).",
            ));
        }
    }

    // 6. PD_SINK_UNPROTECTED (ERC_ERROR, L1)
    let pd_sink_protected = bp.usb_pd_ovp_clamp;
    if !pd_sink_protected {
        diags.push(make_error(
            DiagnosticCode::ErcError,
            "PD_SINK_UNPROTECTED",
            "battery_protection.usb_pd_ovp_clamp",
            "USB-C/PD sink input lacks OVP clamp protection.",
            "Add USB-C VBUS OVP/surge clamp and CC ESD protection.",
        ));
    }

    // Per-rail checks: 1, 4, 7, 8, 9, 10
    for rail in &intent.power_rails {
        let model_opt = pdn_models.iter().find(|m| m.rail_id == rail.rail_id);
        let resolved = resolve_rail_model(rail, model_opt);
        let sim_opt = sim_rails.get(rail.rail_id.as_str()).copied();

        // 1. RAIL_OVERCURRENT (ERC_ERROR, L1)
        let derated_cap = DERATE_FACTOR * rail.i_rated_ma;
        if rail.load_ma_steady > derated_cap + EPS {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::ErcError,
                    "RAIL_OVERCURRENT",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` steady load ({:.1} mA) exceeds 85% derated limit ({derated_cap:.1} mA).",
                        rail.rail_id, rail.load_ma_steady
                    ),
                    "Upsize regulator `i_rated_ma` or shed steady load.",
                ),
                Some(rail.load_ma_steady),
                Some(derated_cap),
                Some(SuggestedFix {
                    action: String::from("upsize_regulator"),
                    params: json!({
                        "rail_id": rail.rail_id,
                        "min_i_rated_ma": (rail.load_ma_steady / DERATE_FACTOR).ceil()
                    }),
                    target_file: None,
                }),
            ));
        }
        if rail.load_ma_burst > derated_cap + EPS {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::ErcError,
                    "RAIL_OVERCURRENT",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` burst load ({:.1} mA) exceeds 85% derated limit ({derated_cap:.1} mA).",
                        rail.rail_id, rail.load_ma_burst
                    ),
                    "Upsize regulator `i_rated_ma` or limit peak burst current.",
                ),
                Some(rail.load_ma_burst),
                Some(derated_cap),
                Some(SuggestedFix {
                    action: String::from("upsize_regulator"),
                    params: json!({
                        "rail_id": rail.rail_id,
                        "min_i_rated_ma": (rail.load_ma_burst / DERATE_FACTOR).ceil()
                    }),
                    target_file: None,
                }),
            ));
        }
        if rail.load_ma_steady > rail.load_ma_burst + EPS {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::ErcError,
                    "RAIL_OVERCURRENT",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` steady load ({:.1} mA) exceeds burst load ({:.1} mA).",
                        rail.rail_id, rail.load_ma_steady, rail.load_ma_burst
                    ),
                    "Correct rail current budget so `load_ma_steady <= load_ma_burst`.",
                ),
                Some(rail.load_ma_steady),
                Some(rail.load_ma_burst),
                None,
            ));
        }

        // 4. RAIL_VOLTAGE_MISMATCH (ERC_ERROR, L1) & collect sink ripple limits
        let v_tol_pct = rail.v_tol_pct.unwrap_or(DEFAULT_V_TOL_PCT);
        let v_min_src = rail.v_nom_v * (1.0 - v_tol_pct / 100.0);
        let v_max_src = rail.v_nom_v * (1.0 + v_tol_pct / 100.0);
        let mut max_ripple_mvpp = DEFAULT_RIPPLE_FRACTION * rail.v_nom_v * 1000.0;

        if rail.v_nom_v <= EPS {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::ErcError,
                    "RAIL_VOLTAGE_MISMATCH",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` has non-positive nominal voltage ({:.4} V).",
                        rail.rail_id, rail.v_nom_v
                    ),
                    "Set `v_nom_v` to a positive supply voltage.",
                ),
                Some(rail.v_nom_v),
                Some(0.0),
                None,
            ));
        }

        for sink_id in rail.sinks.as_deref().unwrap_or(&[]) {
            let Some(inst) = instances_by_id.get(sink_id.as_str()) else {
                continue;
            };
            for truth in truths.iter().filter(|t| t.mpn == inst.mpn) {
                for req in truth
                    .power_rails
                    .iter()
                    .filter(|pr| pr.name == rail.rail_id)
                {
                    if let Some(lim) = req.max_ripple_mvpp {
                        max_ripple_mvpp = max_ripple_mvpp.min(lim);
                    }
                    if v_min_src < req.v_min_v - EPS {
                        diags.push(with_metrics(
                            make_error(
                                DiagnosticCode::ErcError,
                                "RAIL_VOLTAGE_MISMATCH",
                                format!("{}:{}", rail.rail_id, sink_id),
                                format!(
                                    "Rail `{}` minimum ({v_min_src:.4} V) is below `{}` sink minimum ({:.4} V).",
                                    rail.rail_id, truth.mpn, req.v_min_v
                                ),
                                "Raise `v_nom_v` or tighten `v_tol_pct` to stay inside sink window.",
                            ),
                            Some(v_min_src),
                            Some(req.v_min_v),
                            None,
                        ));
                    }
                    if v_max_src > req.v_max_v + EPS {
                        diags.push(with_metrics(
                            make_error(
                                DiagnosticCode::ErcError,
                                "RAIL_VOLTAGE_MISMATCH",
                                format!("{}:{}", rail.rail_id, sink_id),
                                format!(
                                    "Rail `{}` maximum ({v_max_src:.4} V) exceeds `{}` sink maximum ({:.4} V).",
                                    rail.rail_id, truth.mpn, req.v_max_v
                                ),
                                "Lower `v_nom_v` or tighten `v_tol_pct` to stay inside sink window.",
                            ),
                            Some(v_max_src),
                            Some(req.v_max_v),
                            None,
                        ));
                    }
                }
                for pin in truth.pins.iter().filter(|p| p.power_domain == rail.rail_id) {
                    if v_max_src > pin.abs_max_v + EPS {
                        diags.push(with_metrics(
                            make_error(
                                DiagnosticCode::ErcError,
                                "RAIL_VOLTAGE_MISMATCH",
                                format!("{}:{}:{}", rail.rail_id, sink_id, pin.name),
                                format!(
                                    "Rail `{}` maximum ({v_max_src:.4} V) exceeds pin `{}` abs_max_v ({:.4} V) on `{}`.",
                                    rail.rail_id, pin.name, pin.abs_max_v, truth.mpn
                                ),
                                "Reduce rail voltage or add level shifting to protect the pin.",
                            ),
                            Some(v_max_src),
                            Some(pin.abs_max_v),
                            None,
                        ));
                    }
                }
            }
        }

        // 7. IR_DROP_EXCEEDED (DRC_ERROR, L1)
        let max_ir_drop_pct = rail.max_ir_drop_pct.unwrap_or(DEFAULT_MAX_IR_DROP_PCT);
        let ir_drop_pct = sim_opt.and_then(|s| s.ir_drop_pct).unwrap_or_else(|| {
            if rail.v_nom_v <= EPS {
                0.0
            } else {
                ((rail.load_ma_burst / 1000.0) * (resolved.r_path_mohm / 1000.0) / rail.v_nom_v)
                    * 100.0
            }
        });
        if ir_drop_pct > max_ir_drop_pct + EPS {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::DrcError,
                    "IR_DROP_EXCEEDED",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` DC IR drop ({ir_drop_pct:.3}%) exceeds limit ({max_ir_drop_pct:.3}%).",
                        rail.rail_id
                    ),
                    "Widen power pours, add parallel stitching vias, or shorten trunk routing.",
                ),
                Some(ir_drop_pct),
                Some(max_ir_drop_pct),
                None,
            ));
        }

        // 8. PDN_IMPEDANCE_EXCEEDED (DRC_ERROR, L1)
        let z_target_mohm = if rail.load_ma_burst > EPS && rail.v_nom_v > EPS {
            (rail.v_nom_v * (v_tol_pct / 100.0)) / (rail.load_ma_burst / 1000.0) * 1000.0
        } else {
            f64::INFINITY
        };
        let (z_peak_mohm, z_peak_khz) = match sim_opt.and_then(|s| s.z_peak_mohm) {
            Some(v) => (v, sim_opt.and_then(|s| s.z_peak_khz)),
            None => {
                let (pk, fk) = analytic_pdn_peak(&resolved);
                (pk, Some(fk))
            }
        };
        if z_target_mohm.is_finite() && z_peak_mohm > z_target_mohm + EPS {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::DrcError,
                    "PDN_IMPEDANCE_EXCEEDED",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` peak PDN |Z(f)| ({z_peak_mohm:.3} mOhm) exceeds target ({z_target_mohm:.3} mOhm).",
                        rail.rail_id
                    ),
                    "Add parallel low-ESR bulk/MLCC decoupling or reduce loop inductance/path resistance.",
                ),
                Some(z_peak_mohm),
                Some(z_target_mohm),
                None,
            ));
        }

        // 9. SPICE_INSTABILITY (PHASE, L1)
        let phase_margin_deg = sim_opt
            .and_then(|s| s.phase_margin_deg)
            .or_else(|| model_opt.and_then(|m| m.phase_margin_deg))
            .or_else(|| {
                if rail.switching_freq_mhz.is_some() && model_opt.is_some() {
                    Some(analytic_phase_margin_deg(&resolved))
                } else {
                    None
                }
            });
        if let Some(pm_deg) = phase_margin_deg
            && pm_deg < MIN_PHASE_MARGIN_DEG - EPS
        {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::Phase,
                    "SPICE_INSTABILITY",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` regulator loop phase margin ({pm_deg:.2} deg) is below {MIN_PHASE_MARGIN_DEG:.1} deg.",
                        rail.rail_id
                    ),
                    "Adjust Type-II/III compensation zero/pole placement or add output ESR damping.",
                ),
                Some(pm_deg),
                Some(MIN_PHASE_MARGIN_DEG),
                None,
            ));
        }

        // 10. SPICE_RIPPLE_EXCEEDED (CLIPPING, L1)
        let ripple_mvpp = sim_opt.and_then(|s| s.ripple_mvpp).or_else(|| {
            rail.switching_freq_mhz
                .map(|f_sw| analytic_buck_ripple_mvpp(&resolved, f_sw))
        });
        if let Some(vpp) = ripple_mvpp
            && vpp > max_ripple_mvpp + EPS
        {
            diags.push(with_metrics(
                make_error(
                    DiagnosticCode::Clipping,
                    "SPICE_RIPPLE_EXCEEDED",
                    &rail.rail_id,
                    format!(
                        "Rail `{}` output ripple ({vpp:.3} mVpp) exceeds limit ({max_ripple_mvpp:.3} mVpp).",
                        rail.rail_id
                    ),
                    "Increase output capacitance, lower ESR, or increase inductance / switching frequency.",
                ),
                Some(vpp),
                Some(max_ripple_mvpp),
                None,
            ));
        }

        rail_proofs.push(RailProof {
            rail_id: rail.rail_id.clone(),
            v_nom_v: rail.v_nom_v,
            derated_cap_ma: (derated_cap * 100.0).round() / 100.0,
            load_ma_steady: rail.load_ma_steady,
            load_ma_burst: rail.load_ma_burst,
            ir_drop_pct: (ir_drop_pct * 10000.0).round() / 10000.0,
            max_ir_drop_pct,
            z_target_mohm: if z_target_mohm.is_finite() {
                (z_target_mohm * 1000.0).round() / 1000.0
            } else {
                0.0
            },
            z_peak_mohm: (z_peak_mohm * 1000.0).round() / 1000.0,
            z_peak_khz,
            ripple_mvpp: ripple_mvpp.map(|v| (v * 1000.0).round() / 1000.0),
            max_ripple_mvpp: (max_ripple_mvpp * 1000.0).round() / 1000.0,
            phase_margin_deg,
            v_avg_v: sim_opt.and_then(|s| s.v_avg_v),
        });
    }

    let elapsed_ms = u64::try_from(start.elapsed().as_millis()).unwrap_or(u64::MAX);
    let mut report = VerifierReport::from_diagnostics(TOOL_NAME, strict, Some(elapsed_ms), diags);
    report.metrics.insert(
        String::from("rails_checked"),
        json!(intent.power_rails.len()),
    );
    report.metrics.insert(
        String::from("sequencing_edges_checked"),
        json!(intent.sequencing_edges.len()),
    );
    report
        .metrics
        .insert(String::from("truths_matched"), json!(matched_truths.len()));
    if let Some(sim) = &bundle.sim_results
        && let Some(ms) = sim.elapsed_ms
    {
        report
            .metrics
            .insert(String::from("ngspice_elapsed_ms"), json!(ms));
    }
    report
        .facts
        .insert(String::from("solver_backend"), json!(solver_backend));
    report
        .facts
        .insert(String::from("cycle_detected"), json!(cycle_detected));
    report
        .facts
        .insert(String::from("battery_safe"), json!(battery_safe));
    report
        .facts
        .insert(String::from("pd_sink_protected"), json!(pd_sink_protected));

    let proof = EeProofGraph {
        board_id: intent.board_id.clone(),
        rails_checked: intent.power_rails.len(),
        sequencing_edges_checked: intent.sequencing_edges.len(),
        truths_matched: matched_truths.len(),
        cycle_detected,
        battery_safe,
        pd_sink_protected,
        solver_backend,
        rails: rail_proofs,
    };

    (report, proof)
}
