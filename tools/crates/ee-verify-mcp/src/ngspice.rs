//! Remote `ngspice` codegen, config validation, and ephemeral SSH Docker runner (`ADR 0005`).

use std::io::Write;
use std::process::{Command, Stdio};

use phone_contract::intent::PowerRail;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::rules::EeBundle;

/// Start marker emitted before JSON payload in remote `ngspice` stdout.
pub const RESULT_BEGIN: &str = "EE_SIM_RESULT_JSON_BEGIN";
/// End marker emitted after JSON payload in remote `ngspice` stdout.
pub const RESULT_END: &str = "EE_SIM_RESULT_JSON_END";

/// Configuration for running headless batch `ngspice` on a remote `x86_64` Linux Docker host
/// configured via `CG_SOLVER_HOST` (`ADR 0005`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NgspiceConfig {
    #[serde(default = "default_host")]
    pub host: String,
    #[serde(default = "default_image")]
    pub image: String,
    #[serde(default = "default_cpus")]
    pub cpus: u32,
    #[serde(default = "default_memory")]
    pub memory: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target_rails: Option<Vec<String>>,
}

fn default_host() -> String {
    std::env::var("CG_SOLVER_HOST").unwrap_or_default()
}

fn default_image() -> String {
    String::from("cellphone-solvers:v0.1.0")
}

fn default_cpus() -> u32 {
    4
}

fn default_memory() -> String {
    String::from("4g")
}

impl Default for NgspiceConfig {
    fn default() -> Self {
        Self {
            host: default_host(),
            image: default_image(),
            cpus: default_cpus(),
            memory: default_memory(),
            target_rails: None,
        }
    }
}

/// Optional per-rail PDN & regulator physical model overriding deterministic defaults.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PdnModel {
    pub rail_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub r_path_mohm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub l_ind_uh: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub dcr_mohm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub c_bulk_uf: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub esr_bulk_mohm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub esl_bulk_nh: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub c_mlcc_uf: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub esr_mlcc_mohm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub esl_mlcc_nh: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub v_in_v: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub phase_margin_deg: Option<f64>,
}

/// Resolved physical parameters for a single power rail.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ResolvedRailModel {
    pub rail_id: String,
    pub v_nom_v: f64,
    pub v_in_v: f64,
    pub i_steady_a: f64,
    pub i_burst_a: f64,
    pub switching_freq_mhz: Option<f64>,
    pub r_path_mohm: f64,
    pub l_ind_uh: f64,
    pub dcr_mohm: f64,
    pub c_bulk_uf: f64,
    pub esr_bulk_mohm: f64,
    pub esl_bulk_nh: f64,
    pub c_mlcc_uf: f64,
    pub esr_mlcc_mohm: f64,
    pub esl_mlcc_nh: f64,
}

/// Returns deterministic default DC path resistance (`mOhm`) by regulator rating.
#[must_use]
pub fn default_r_path_mohm(i_rated_ma: f64) -> f64 {
    if i_rated_ma >= 4000.0 {
        6.0
    } else if i_rated_ma >= 1500.0 {
        15.0
    } else {
        30.0
    }
}

/// Resolves rail PDN parameters using optional explicit `PdnModel` overrides.
#[must_use]
pub fn resolve_rail_model(rail: &PowerRail, model: Option<&PdnModel>) -> ResolvedRailModel {
    let default_r = default_r_path_mohm(rail.i_rated_ma);
    let (def_l, def_dcr, def_cb, def_esrb, def_eslb, def_cm, def_esrm, def_eslm) =
        if rail.i_rated_ma >= 4000.0 {
            (0.47, 25.0, 220.0, 3.0, 0.5, 44.0, 2.0, 0.1)
        } else if rail.i_rated_ma >= 1500.0 {
            (0.47, 30.0, 100.0, 4.0, 0.6, 22.0, 2.5, 0.25)
        } else {
            (1.0, 45.0, 47.0, 5.0, 0.6, 10.0, 3.0, 0.3)
        };
    let v_in_default = (rail.v_nom_v + 1.5).max(3.85);
    ResolvedRailModel {
        rail_id: rail.rail_id.clone(),
        v_nom_v: rail.v_nom_v,
        v_in_v: model
            .and_then(|m| m.v_in_v)
            .unwrap_or(v_in_default)
            .max(rail.v_nom_v + 0.1),
        i_steady_a: (rail.load_ma_steady / 1000.0).max(1e-6),
        i_burst_a: (rail.load_ma_burst / 1000.0).max(1e-6),
        switching_freq_mhz: rail.switching_freq_mhz,
        r_path_mohm: model.and_then(|m| m.r_path_mohm).unwrap_or(default_r),
        l_ind_uh: model.and_then(|m| m.l_ind_uh).unwrap_or(def_l),
        dcr_mohm: model.and_then(|m| m.dcr_mohm).unwrap_or(def_dcr),
        c_bulk_uf: model.and_then(|m| m.c_bulk_uf).unwrap_or(def_cb),
        esr_bulk_mohm: model.and_then(|m| m.esr_bulk_mohm).unwrap_or(def_esrb),
        esl_bulk_nh: model.and_then(|m| m.esl_bulk_nh).unwrap_or(def_eslb),
        c_mlcc_uf: model.and_then(|m| m.c_mlcc_uf).unwrap_or(def_cm),
        esr_mlcc_mohm: model.and_then(|m| m.esr_mlcc_mohm).unwrap_or(def_esrm),
        esl_mlcc_nh: model.and_then(|m| m.esl_mlcc_nh).unwrap_or(def_eslm),
    }
}

/// Per-rail electrical/SPICE simulation metrics emitted by `ngspice` (or injected in tests).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RailSimMetric {
    pub rail_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub v_avg_v: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ripple_mvpp: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub phase_margin_deg: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub crossover_khz: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub z_peak_mohm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub z_peak_khz: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ir_drop_pct: Option<f64>,
}

/// Provenance-tagged output emitted by `ngspice` (or injected in tests).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EeSimResult {
    pub solver: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub image: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub elapsed_ms: Option<u64>,
    pub rails: Vec<RailSimMetric>,
}

fn check_safe_cli_token(
    field: &str,
    value: &str,
    allow: impl Fn(char) -> bool,
) -> Result<(), String> {
    if value.is_empty() {
        return Err(format!(
            "invalid ngspice config: `{field}` must not be empty"
        ));
    }
    if value.starts_with('-') {
        return Err(format!(
            "invalid ngspice config: `{field}` must not start with `-`"
        ));
    }
    if value.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(format!(
            "invalid ngspice config: `{field}` must not contain whitespace or control characters"
        ));
    }
    if !value.chars().all(allow) {
        return Err(format!(
            "invalid ngspice config: `{field}` contains disallowed characters"
        ));
    }
    Ok(())
}

/// Validates SSH and Docker parameters to prevent option and shell injection.
pub fn validate_ngspice_config(cfg: &NgspiceConfig) -> Result<(), String> {
    if cfg.host.is_empty() {
        return Err(String::from(
            "invalid ngspice config: host must be non-empty (set CG_SOLVER_HOST or pass --host)",
        ));
    }
    check_safe_cli_token("host", &cfg.host, |c| {
        c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | '@' | ':')
    })?;
    check_safe_cli_token("image", &cfg.image, |c| {
        c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | '/' | ':' | '@')
    })?;
    check_safe_cli_token("memory", &cfg.memory, |c| {
        c.is_ascii_alphanumeric() || c == '.'
    })?;
    if cfg.cpus == 0 {
        return Err(String::from("invalid ngspice config: `cpus` must be >= 1"));
    }
    Ok(())
}

fn build_spec_json(bundle: &EeBundle, cfg: &NgspiceConfig) -> Value {
    let rails: Vec<Value> = bundle
        .intent
        .power_rails
        .iter()
        .filter(|r| {
            if let Some(targets) = &cfg.target_rails {
                targets.iter().any(|t| t == &r.rail_id)
            } else {
                true
            }
        })
        .map(|r| {
            let model = bundle
                .pdn_models
                .as_deref()
                .and_then(|ms| ms.iter().find(|m| m.rail_id == r.rail_id));
            let resolved = resolve_rail_model(r, model);
            serde_json::to_value(resolved).unwrap_or_else(|_| json!({}))
        })
        .collect();

    json!({
        "board_id": bundle.intent.board_id,
        "host": cfg.host,
        "image": cfg.image,
        "rails": rails,
    })
}

/// Generates a deterministic self-contained Python 3 script driving batch `ngspice -b`.
#[must_use]
pub fn generate_ngspice_python_script(bundle: &EeBundle, cfg: &NgspiceConfig) -> String {
    let spec_json = serde_json::to_string_pretty(&build_spec_json(bundle, cfg))
        .unwrap_or_else(|_| String::from("{}"));
    // Double-JSON encode so arbitrary rail_id/board_id strings (e.g. `'''`) cannot break out of Python.
    let spec_literal = serde_json::to_string(&spec_json).unwrap_or_else(|_| String::from("\"{}\""));

    format!(
        r#"import json
import math
import os
import re
import subprocess
import tempfile
import time

SPEC = json.loads({spec_literal})

def run_ngspice_deck(work_dir, name, deck_text):
    deck_path = os.path.join(work_dir, name + ".cir")
    with open(deck_path, "w", encoding="utf-8") as f:
        f.write(deck_text)
    proc = subprocess.run(
        ["ngspice", "-b", deck_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.splitlines()[-15:])
        raise RuntimeError(f"ngspice failed for {{name}} (rc={{proc.returncode}}):\n{{tail}}")
    return proc.stdout

def parse_meas(stdout, key):
    pat = re.compile(rf"^\s*{{re.escape(key)}}\s*=\s*([+-]?[0-9.eE+-]+)", re.MULTILINE | re.IGNORECASE)
    m = pat.search(stdout)
    return float(m.group(1)) if m else None

def read_wrdata_cols(path):
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            parts = s.split()
            try:
                nums = [float(p) for p in parts]
            except ValueError:
                continue
            rows.append(nums)
    return rows

def simulate_transient(work_dir, r, safe_id):
    f_sw_mhz = r.get("switching_freq_mhz")
    if f_sw_mhz is None or f_sw_mhz <= 0.0:
        return None, None
    f_sw = float(f_sw_mhz) * 1e6
    v_nom = max(float(r["v_nom_v"]), 0.1)
    v_in = max(float(r["v_in_v"]), v_nom + 0.1)
    i_load = max(float(r["i_steady_a"]), 1e-4)
    l_ind = max(float(r["l_ind_uh"]) * 1e-6, 1e-9)
    dcr = max(float(r["dcr_mohm"]) * 1e-3, 1e-4)
    c_bulk = max(float(r["c_bulk_uf"]) * 1e-6, 1e-9)
    esr_bulk = max(float(r["esr_bulk_mohm"]) * 1e-3, 1e-5)
    c_mlcc = max(float(r["c_mlcc_uf"]) * 1e-6, 1e-9)
    esr_mlcc = max(float(r["esr_mlcc_mohm"]) * 1e-3, 1e-5)
    r_load = v_nom / i_load
    duty = min(0.95, max(0.05, (v_nom + i_load * dcr) / v_in))
    t_per = 1.0 / f_sw
    t_on = duty * t_per
    t_rise = max(t_per * 0.005, 1e-9)
    t_step = t_per / 80.0
    t_stop = 30.0 * t_per
    t_meas_start = 26.0 * t_per
    deck = f"""* Synchronous buck transient for {{safe_id}}
Vin in 0 PULSE(0 {{v_in:.6g}} 0 {{t_rise:.6e}} {{t_rise:.6e}} {{t_on:.6e}} {{t_per:.6e}})
L1 in sw {{l_ind:.6e}} IC={{i_load:.6e}}
Rdcr sw out {{dcr:.6e}}
Cbulk out n_cb {{c_bulk:.6e}} IC={{v_nom:.6e}}
Resrb n_cb 0 {{esr_bulk:.6e}}
Cmlcc out n_cm {{c_mlcc:.6e}} IC={{v_nom:.6e}}
Resrm n_cm 0 {{esr_mlcc:.6e}}
Rload out 0 {{r_load:.6e}}
.ic v(out)={{v_nom:.6e}} v(n_cb)=0 v(n_cm)=0
.tran {{t_step:.6e}} {{t_stop:.6e}} 0 {{t_step:.6e}} uic
.meas tran vpp PP v(out) from={{t_meas_start:.6e}} to={{t_stop:.6e}}
.meas tran vavg AVG v(out) from={{t_meas_start:.6e}} to={{t_stop:.6e}}
.end
"""
    stdout = run_ngspice_deck(work_dir, f"{{safe_id}}_tran", deck)
    vpp = parse_meas(stdout, "vpp")
    vavg = parse_meas(stdout, "vavg")
    ripple_mvpp = round(vpp * 1000.0, 4) if vpp is not None else None
    v_avg_v = round(vavg, 5) if vavg is not None else None
    return v_avg_v, ripple_mvpp

def simulate_pdn_ac(work_dir, r, safe_id):
    r_path = max(float(r["r_path_mohm"]) * 1e-3, 1e-6)
    c_bulk = max(float(r["c_bulk_uf"]) * 1e-6, 1e-9)
    esr_bulk = max(float(r["esr_bulk_mohm"]) * 1e-3, 1e-5)
    esl_bulk = max(float(r["esl_bulk_nh"]) * 1e-9, 1e-12)
    c_mlcc = max(float(r["c_mlcc_uf"]) * 1e-6, 1e-9)
    esr_mlcc = max(float(r["esr_mlcc_mohm"]) * 1e-3, 1e-5)
    esl_mlcc = max(float(r["esl_mlcc_nh"]) * 1e-9, 1e-12)
    wr_path = os.path.join(work_dir, f"{{safe_id}}_pdn.dat")
    deck = f"""* AC PDN impedance sweep for {{safe_id}}
Iac 0 out AC 1
Rvrm out 0 {{r_path:.6e}}
Cbulk out n_cb {{c_bulk:.6e}}
Resrb n_cb n_lb {{esr_bulk:.6e}}
Leslb n_lb 0 {{esl_bulk:.6e}}
Cmlcc out n_cm {{c_mlcc:.6e}}
Resrm n_cm n_lm {{esr_mlcc:.6e}}
Leslm n_lm 0 {{esl_mlcc:.6e}}
.ac dec 40 10k 10Meg
.control
set wr_singlescale
set wr_vecnames
run
wrdata {{wr_path}} vm(out)
quit
.endc
.end
"""
    run_ngspice_deck(work_dir, f"{{safe_id}}_pdn", deck)
    rows = read_wrdata_cols(wr_path)
    z_peak_mohm = None
    z_peak_khz = None
    if rows:
        best = max(rows, key=lambda row: row[1] if len(row) >= 2 else -1.0)
        if len(best) >= 2:
            z_peak_mohm = round(best[1] * 1000.0, 4)
            z_peak_khz = round(best[0] / 1000.0, 3)
    v_nom = max(float(r["v_nom_v"]), 1e-6)
    ir_drop_pct = round((float(r["i_burst_a"]) * r_path / v_nom) * 100.0, 4)
    return z_peak_mohm, z_peak_khz, ir_drop_pct

def simulate_loop_ac(work_dir, r, safe_id):
    f_sw_mhz = r.get("switching_freq_mhz")
    if f_sw_mhz is None or f_sw_mhz <= 0.0:
        return None, None
    f_sw = float(f_sw_mhz) * 1e6
    v_nom = max(float(r["v_nom_v"]), 0.1)
    v_in = max(float(r["v_in_v"]), v_nom + 0.1)
    i_load = max(float(r["i_steady_a"]), 1e-4)
    l_ind = max(float(r["l_ind_uh"]) * 1e-6, 1e-9)
    dcr = max(float(r["dcr_mohm"]) * 1e-3, 1e-4)
    c_bulk = max(float(r["c_bulk_uf"]) * 1e-6, 1e-9)
    esr_bulk = max(float(r["esr_bulk_mohm"]) * 1e-3, 1e-5)
    c_mlcc = max(float(r["c_mlcc_uf"]) * 1e-6, 1e-9)
    esr_mlcc = max(float(r["esr_mlcc_mohm"]) * 1e-3, 1e-5)
    r_load = v_nom / i_load
    c_tot = c_bulk + c_mlcc
    esr_eff = (esr_bulk * esr_mlcc) / max(esr_bulk + esr_mlcc, 1e-9)
    f_lc = 1.0 / (2.0 * math.pi * math.sqrt(l_ind * c_tot))
    f_cross = max(f_sw / 10.0, 4.0 * f_lc)
    # Type-III compensator: two zeros near f_LC (+180 deg boost) and two HF poles near f_sw/2
    w_z1 = 2.0 * math.pi * (0.75 * f_lc)
    w_z2 = 2.0 * math.pi * (0.95 * f_lc)
    w_p1 = 2.0 * math.pi * (0.5 * f_sw)
    w_p2 = 2.0 * math.pi * (0.6 * f_sw)
    r_1 = 1e4
    r_2 = 1e4
    c_1 = 1.0 / (w_z1 * r_2)
    c_2 = 1.0 / (w_p1 * r_2)
    c_3 = 1.0 / (w_z2 * r_1)
    r_3 = 1.0 / (w_p2 * c_3)
    k_mod = v_in
    # Approximate plant + Type-III gain at crossover to place 0 dB crossing cleanly near f_cross
    plant_at_fc = k_mod * (f_lc / f_cross) ** 2
    comp_at_fc = (r_2 / r_1) * math.hypot(1.0, (2.0 * math.pi * f_cross) / w_z2)
    comp_gain = 1.0 / max(plant_at_fc * comp_at_fc, 1e-6)
    wr_path = os.path.join(work_dir, f"{{safe_id}}_loop.dat")
    deck = f"""* Small-signal Type-III compensated buck loop-gain sweep for {{safe_id}}
Vin in 0 AC 1
Emod mod 0 in 0 {{k_mod:.6e}}
L1 mod sw {{l_ind:.6e}}
Rdcr sw plant {{dcr:.6e}}
Cout plant nc {{c_tot:.6e}}
Resr nc 0 {{esr_eff:.6e}}
Rload plant 0 {{r_load:.6e}}
* Scaled plant input + Type-III op-amp compensator (zeros at 0.75/0.95*f_LC, HF poles at 0.5/0.6*f_sw)
Ebuf b1 0 plant 0 {{comp_gain:.6e}}
R1 b1 n_inv {{r_1:.6e}}
C3 b1 n_c3 {{c_3:.6e}}
R3 n_c3 n_inv {{r_3:.6e}}
R2 n_inv n_z {{r_2:.6e}}
C1 n_z z_drv {{c_1:.6e}}
C2 n_inv z_drv {{c_2:.6e}}
Eea z_drv 0 0 n_inv 1e6
* Invert back so low-frequency phase of T(s) starts near 0 deg for positive loop polarity
Epol out_loop 0 0 z_drv 1.0
.ac dec 60 100 10Meg
.control
set wr_singlescale
set wr_vecnames
run
wrdata {{wr_path}} vr(out_loop) vi(out_loop)
quit
.endc
.end
"""
    run_ngspice_deck(work_dir, f"{{safe_id}}_loop", deck)
    rows = read_wrdata_cols(wr_path)
    if len(rows) < 2:
        return None, None
    freqs = []
    mags_db = []
    phases = []
    prev_ph = None
    for row in rows:
        if len(row) < 3:
            continue
        f, vr, vi = row[0], row[1], row[2]
        mag = math.hypot(vr, vi)
        ph = math.degrees(math.atan2(vi, vr))
        if prev_ph is not None:
            while ph - prev_ph > 180.0:
                ph -= 360.0
            while ph - prev_ph < -180.0:
                ph += 360.0
        prev_ph = ph
        freqs.append(f)
        mags_db.append(20.0 * math.log10(max(mag, 1e-12)))
        phases.append(ph)
    for i in range(len(mags_db) - 1):
        if mags_db[i] >= 0.0 and mags_db[i + 1] < 0.0:
            frac = mags_db[i] / max(mags_db[i] - mags_db[i + 1], 1e-12)
            fc = freqs[i] + frac * (freqs[i + 1] - freqs[i])
            ph_c = phases[i] + frac * (phases[i + 1] - phases[i])
            pm = 180.0 + ph_c
            return round(pm, 2), round(fc / 1000.0, 3)
    return None, None

t0 = time.monotonic()
rail_metrics = []
with tempfile.TemporaryDirectory(prefix="cg_ee_") as work_dir:
    for idx, r in enumerate(SPEC["rails"]):
        safe_id = re.sub(r"[^A-Za-z0-9_]", "_", r["rail_id"]) + f"_{{idx}}"
        v_avg_v, ripple_mvpp = simulate_transient(work_dir, r, safe_id)
        z_peak_mohm, z_peak_khz, ir_drop_pct = simulate_pdn_ac(work_dir, r, safe_id)
        pm_deg, fc_khz = simulate_loop_ac(work_dir, r, safe_id)
        rail_metrics.append({{
            "rail_id": r["rail_id"],
            "v_avg_v": v_avg_v,
            "ripple_mvpp": ripple_mvpp,
            "phase_margin_deg": pm_deg,
            "crossover_khz": fc_khz,
            "z_peak_mohm": z_peak_mohm,
            "z_peak_khz": z_peak_khz,
            "ir_drop_pct": ir_drop_pct,
        }})

elapsed_ms = int((time.monotonic() - t0) * 1000)
result = {{
    "solver": "ngspice",
    "host": SPEC["host"],
    "image": SPEC["image"],
    "elapsed_ms": elapsed_ms,
    "rails": rail_metrics,
}}
print("{RESULT_BEGIN}")
print(json.dumps(result))
print("{RESULT_END}")
"#
    )
}

/// Parses sentinel-delimited `EeSimResult` JSON from remote stdout.
pub fn parse_ngspice_result_output(stdout: &str) -> Result<EeSimResult, String> {
    let start = stdout
        .find(RESULT_BEGIN)
        .ok_or_else(|| format!("missing `{RESULT_BEGIN}` marker in ngspice output"))?
        + RESULT_BEGIN.len();
    let end = stdout[start..]
        .find(RESULT_END)
        .ok_or_else(|| format!("missing `{RESULT_END}` marker in ngspice output"))?
        + start;
    let json_slice = stdout[start..end].trim();
    serde_json::from_str::<EeSimResult>(json_slice)
        .map_err(|e| format!("failed parsing ngspice result JSON: {e}"))
}

/// Executes the generated `ngspice` Python 3 script on the configured remote `x86_64` Linux
/// Docker host via ephemeral SSH (`ADR 0005`).
pub fn run_ngspice_remote(bundle: &EeBundle, cfg: &NgspiceConfig) -> Result<EeSimResult, String> {
    validate_ngspice_config(cfg)?;
    let script = generate_ngspice_python_script(bundle, cfg);
    let cpus = cfg.cpus.to_string();
    let mut child = Command::new("ssh")
        .args([
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            &cfg.host,
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--cpus",
            &cpus,
            "--memory",
            &cfg.memory,
            &cfg.image,
            "python3",
            "-",
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("failed spawning ssh to `{}`: {e}", cfg.host))?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(script.as_bytes())
            .map_err(|e| format!("failed streaming ngspice script to container: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .map_err(|e| format!("failed waiting on ngspice SSH execution: {e}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    let stderr = String::from_utf8_lossy(&output.stderr);

    if !output.status.success() {
        let tail: String = stderr
            .lines()
            .rev()
            .take(20)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect::<Vec<_>>()
            .join("\n");
        return Err(format!(
            "ngspice run on `{}` exited {:?}:\n{tail}",
            cfg.host,
            output.status.code()
        ));
    }

    parse_ngspice_result_output(&stdout)
}
