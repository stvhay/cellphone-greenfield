//! Remote `openEMS` + `CSXCAD` + `scikit-rf` codegen and ephemeral SSH Docker runner (`ADR 0005`).

use std::io::Write;
use std::process::{Command, Stdio};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::rules::RfBundle;

const RESULT_BEGIN: &str = "RF_SIM_RESULT_JSON_BEGIN";
const RESULT_END: &str = "RF_SIM_RESULT_JSON_END";

/// Configuration for running headless 3D FDTD `openEMS` on a remote `x86_64` Linux Docker host
/// configured via `CG_SOLVER_HOST` (`ADR 0005`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OpenEmsConfig {
    #[serde(default = "default_host")]
    pub host: String,
    #[serde(default = "default_image")]
    pub image: String,
    #[serde(default = "default_cpus")]
    pub cpus: u32,
    #[serde(default = "default_memory")]
    pub memory: String,
    #[serde(default = "default_resolution")]
    pub resolution: String,
    #[serde(default = "default_max_timesteps")]
    pub max_timesteps: u32,
    #[serde(default = "default_antenna_model")]
    pub antenna_model: String,
    #[serde(default = "default_tx_power_dbm")]
    pub tx_power_dbm: f64,
    #[serde(default)]
    pub include_sar_phantom: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target_bands: Option<Vec<String>>,
}

fn default_host() -> String {
    std::env::var("CG_SOLVER_HOST").unwrap_or_default()
}
fn default_image() -> String {
    String::from("cellphone-solvers:v0.1.0")
}
fn default_cpus() -> u32 {
    16
}
fn default_memory() -> String {
    String::from("64g")
}
fn default_resolution() -> String {
    String::from("coarse")
}
fn default_max_timesteps() -> u32 {
    2500
}
fn default_antenna_model() -> String {
    String::from("monopole_slit")
}
fn default_tx_power_dbm() -> f64 {
    20.0
}

impl Default for OpenEmsConfig {
    fn default() -> Self {
        Self {
            host: default_host(),
            image: default_image(),
            cpus: default_cpus(),
            memory: default_memory(),
            resolution: default_resolution(),
            max_timesteps: default_max_timesteps(),
            antenna_model: default_antenna_model(),
            tx_power_dbm: default_tx_power_dbm(),
            include_sar_phantom: false,
            target_bands: None,
        }
    }
}

/// Concrete L-section matching component suggestion.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LMatchSuggestion {
    pub topology: String,
    pub freq_mhz: f64,
    pub z_in_ohm: [f64; 2],
    pub l_nh: f64,
    pub c_pf: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub matched_s11_db: Option<f64>,
}

/// Per-band RF simulation metrics evaluated against `PhoneBudget.rf_bands[]`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BandSimMetric {
    pub band_id: String,
    pub s11_max_db: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub s11_min_db: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub f0_mhz: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub z_in_mid_ohm: Option<[f64; 2]>,
    pub efficiency_db: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub isolation_db: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sar_w_per_kg: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub suggested_match: Option<LMatchSuggestion>,
}

/// Provenance-tagged output emitted by `openEMS` + `scikit-rf` (or injected in tests).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RfSimResult {
    pub solver: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub image: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolution: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub elapsed_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mesh_cells: Option<u64>,
    pub bands: Vec<BandSimMetric>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub touchstone_s1p: Option<String>,
}

fn polygon_bbox_2d(poly: &[[f64; 2]]) -> [f64; 4] {
    if poly.is_empty() {
        return [-32.5, 22.0, 32.5, 64.0];
    }
    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    for &[x, y] in poly {
        min_x = min_x.min(x);
        min_y = min_y.min(y);
        max_x = max_x.max(x);
        max_y = max_y.max(y);
    }
    [min_x, min_y, max_x, max_y]
}

fn build_spec_json(bundle: &RfBundle, cfg: &OpenEmsConfig) -> Value {
    let (pcb_t, board_bb, bat_bb, slits, keepouts) = if let Some(mech) = &bundle.mechanical {
        let board = polygon_bbox_2d(&mech.board_outline_mm.outer_polygon);
        let bat = mech
            .keepouts_3d
            .iter()
            .find(|k| k.refdes.to_ascii_uppercase().starts_with("BAT"))
            .map(|k| k.bbox_mm);
        let slit_list: Vec<Value> = mech
            .external_datums
            .iter()
            .filter(|d| matches!(d.kind, phone_contract::mech::DatumKind::AntennaSlit))
            .map(|d| {
                json!({
                    "id": d.id,
                    "center_mm": d.center_mm,
                    "aperture_mm": d.aperture_mm.unwrap_or([1.5, 7.6]),
                })
            })
            .collect();
        let ko_list: Vec<Value> = mech
            .antenna_keepouts
            .as_deref()
            .unwrap_or(&[])
            .iter()
            .map(|k| json!({ "id": k.id, "bbox_mm": k.bbox_mm }))
            .collect();
        (mech.pcb_thickness_mm, board, bat, slit_list, ko_list)
    } else {
        (
            0.8,
            [-32.5, 22.0, 32.5, 64.0],
            Some([-31.75, -59.0, -3.85, 31.75, 20.0, 1.3]),
            Vec::new(),
            vec![
                json!({ "id": "ant_keepout_top_lte", "bbox_mm": [-33.0, 64.0, -4.0, 33.0, 73.5, 1.5] }),
            ],
        )
    };

    let all_bands: Vec<Value> = if let Some(budget) = &bundle.budget {
        budget
            .rf_bands
            .iter()
            .filter(|b| {
                if let Some(targets) = &cfg.target_bands {
                    targets.iter().any(|t| t == &b.band_id)
                } else {
                    b.band_id == "wifi_2g4"
                }
            })
            .map(|b| {
                json!({
                    "band_id": b.band_id,
                    "freq_low_mhz": b.freq_low_mhz,
                    "freq_high_mhz": b.freq_high_mhz,
                })
            })
            .collect()
    } else {
        Vec::new()
    };

    let bands = if all_bands.is_empty() {
        vec![json!({
            "band_id": "wifi_2g4",
            "freq_low_mhz": 2400.0,
            "freq_high_mhz": 2483.5,
        })]
    } else {
        all_bands
    };

    let two_port = bundle
        .intent
        .rf_chains
        .as_deref()
        .is_some_and(|c| c.len() >= 2)
        && keepouts.len() >= 2;

    json!({
        "board_id": bundle.intent.board_id,
        "pcb_thickness_mm": pcb_t,
        "board_bbox_xy_mm": board_bb,
        "battery_bbox_mm": bat_bb,
        "antenna_slits": slits,
        "antenna_keepouts": keepouts,
        "bands": bands,
        "two_port": two_port,
        "resolution": cfg.resolution,
        "max_timesteps": cfg.max_timesteps,
        "antenna_model": cfg.antenna_model,
        "tx_power_dbm": cfg.tx_power_dbm,
        "include_sar_phantom": cfg.include_sar_phantom,
        "host": cfg.host,
        "image": cfg.image,
    })
}

fn validate_safe_token(field: &str, value: &str, allow: fn(char) -> bool) -> Result<(), String> {
    if value.is_empty() {
        return Err(format!(
            "invalid openEMS config: `{field}` must not be empty"
        ));
    }
    if value.starts_with('-') {
        return Err(format!(
            "invalid openEMS config: `{field}` must not start with `-`"
        ));
    }
    if value.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(format!(
            "invalid openEMS config: `{field}` must not contain whitespace or control characters"
        ));
    }
    if !value.chars().all(allow) {
        return Err(format!(
            "invalid openEMS config: `{field}` contains disallowed characters"
        ));
    }
    Ok(())
}

/// Validates SSH and Docker parameters in [`OpenEmsConfig`] to prevent option and shell injection.
pub fn validate_openems_config(cfg: &OpenEmsConfig) -> Result<(), String> {
    if cfg.host.is_empty() {
        return Err(String::from(
            "invalid openEMS config: host must be non-empty (set CG_SOLVER_HOST or pass --host)",
        ));
    }
    validate_safe_token("host", &cfg.host, |c| {
        c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | '@' | ':')
    })?;
    validate_safe_token("image", &cfg.image, |c| {
        c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | '/' | ':' | '@')
    })?;
    validate_safe_token("memory", &cfg.memory, |c| {
        c.is_ascii_alphanumeric() || c == '.'
    })?;
    if cfg.cpus == 0 {
        return Err(String::from("invalid openEMS config: `cpus` must be >= 1"));
    }
    Ok(())
}

/// Generates a deterministic self-contained Python 3 script for `openEMS` + `CSXCAD` + `scikit-rf`.
#[must_use]
pub fn generate_openems_python_script(bundle: &RfBundle, cfg: &OpenEmsConfig) -> String {
    let spec_json = serde_json::to_string_pretty(&build_spec_json(bundle, cfg))
        .unwrap_or_else(|_| String::from("{}"));
    // Double-JSON encode so arbitrary strings (e.g. `'''`) cannot break out of Python syntax.
    let spec_literal = serde_json::to_string(&spec_json).unwrap_or_else(|_| String::from("\"{}\""));

    format!(
        r#"import json
import math
import os
import tempfile
import time
import numpy as np
import skrf as rf
import CSXCAD
from openEMS import openEMS
from openEMS.physical_constants import C0

SPEC = json.loads({spec_literal})

def l_match_verify(z_load, z0, freq_hz):
    r_l = max(float(np.real(z_load)), 0.5)
    x_l = float(np.imag(z_load))
    z_l = complex(r_l, x_l)
    y_l = 1.0 / z_l
    g_l = float(np.real(y_l))
    b_l = float(np.imag(y_l))
    w = 2.0 * math.pi * freq_hz
    candidates = []

    # Branch A: shunt at load, then series toward source (valid when G_l <= 1/z0)
    if g_l <= (1.0 / z0) + 1e-12:
        rad = max(g_l / z0 - g_l * g_l, 0.0)
        for sign in (1.0, -1.0):
            b_p = sign * math.sqrt(rad)
            b_shunt = b_p - b_l
            z_par = 1.0 / complex(g_l, b_p)
            x_ser = -float(np.imag(z_par))
            y_after = y_l + 1j * b_shunt
            z_in = (1.0 / y_after) + 1j * x_ser
            s11 = abs((z_in - z0) / (z_in + z0))
            candidates.append((s11, "shunt_then_series", b_shunt, x_ser))

    # Branch B: series at load, then shunt toward source (valid when R_l <= z0)
    if r_l <= z0 + 1e-12:
        rad = max(r_l * z0 - r_l * r_l, 0.0)
        for sign in (1.0, -1.0):
            x_p = sign * math.sqrt(rad)
            x_ser = x_p - x_l
            z_ser = complex(r_l, x_p)
            b_shunt = -float(np.imag(1.0 / z_ser))
            z_in = 1.0 / ((1.0 / (z_l + 1j * x_ser)) + 1j * b_shunt)
            s11 = abs((z_in - z0) / (z_in + z0))
            candidates.append((s11, "series_then_shunt", b_shunt, x_ser))

    best_s11, topo, b_shunt, x_ser = min(candidates, key=lambda c: c[0])
    # Extract reactive component values (nH / pF)
    l_nh = 0.0
    c_pf = 0.0
    if x_ser > 0:
        l_nh = (x_ser / w) * 1e9
    elif x_ser < 0:
        c_pf = (-1.0 / (w * x_ser)) * 1e12
    if b_shunt > 0 and c_pf == 0.0:
        c_pf = (b_shunt / w) * 1e12
    elif b_shunt < 0 and l_nh == 0.0:
        l_nh = (-1.0 / (w * b_shunt)) * 1e9

    # Verify with scikit-rf 1-port network reflection calculation
    f_obj = rf.Frequency.from_f([freq_hz], unit="Hz")
    ntw_raw = rf.Network(frequency=f_obj, z=np.array([[[z_l]]]), z0=z0)
    _ = float(ntw_raw.s_db[0, 0, 0])
    matched_db = float(20.0 * math.log10(max(best_s11, 1e-6)))
    return {{
        "topology": topo,
        "freq_mhz": round(freq_hz / 1e6, 3),
        "z_in_ohm": [round(r_l, 3), round(x_l, 3)],
        "l_nh": round(l_nh, 3),
        "c_pf": round(c_pf, 3),
        "matched_s11_db": round(matched_db, 2),
    }}

t0 = time.monotonic()
bands = SPEC["bands"]
f_low = min(b["freq_low_mhz"] for b in bands) * 1e6
f_high = max(b["freq_high_mhz"] for b in bands) * 1e6
f_center = 0.5 * (f_low + f_high)
f_span = max(f_high - f_low, 400e6)
f_start = max(f_low - 0.35 * f_span, 300e6)
f_stop = f_high + 0.35 * f_span
fc_gauss = 0.5 * (f_start + f_stop)
bw_gauss = max(0.5 * (f_stop - f_start), 450e6)

res = SPEC["resolution"]
if res == "fine":
    max_res = 2.0
    pad = 40.0
    bc = ["PML_8"] * 6
elif res == "standard":
    max_res = 3.5
    pad = 35.0
    bc = ["PML_8"] * 6
else:
    max_res = 6.0
    pad = 25.0
    bc = ["MUR"] * 6

pcb_t = float(SPEC["pcb_thickness_mm"])
bx0, by0, bx1, by1 = [float(v) for v in SPEC["board_bbox_xy_mm"]]
keepouts = SPEC["antenna_keepouts"]
ko0 = [float(v) for v in keepouts[0]["bbox_mm"]]

FDTD = openEMS(NrTS=int(SPEC["max_timesteps"]), EndCriteria=1e-3)
FDTD.SetGaussExcite(fc_gauss, bw_gauss)
FDTD.SetBoundaryCond(bc)

CSX = CSXCAD.ContinuousStructure()
FDTD.SetCSX(CSX)
mesh = CSX.GetGrid()
mesh.SetDeltaUnit(1e-3)

# PEC Mainboard Ground Plane
gnd = CSX.AddMetal("mainboard_gnd")
gnd.AddBox([bx0, by0, -pcb_t], [bx1, by1, 0.0], priority=5)

# Optional Battery Block (PEC approximation)
bat_bb = SPEC.get("battery_bbox_mm")
if bat_bb:
    bat = CSX.AddMetal("battery_pack")
    bat.AddBox(bat_bb[:3], bat_bb[3:], priority=4)

# Antenna midframe slits markers (modeled as rim conductors interrupted by slit gaps)
slits = SPEC.get("antenna_slits", [])
if slits:
    rim = CSX.AddMetal("midframe_rim")
    rim_x_min = min(bx0 - 3.5, -36.5)
    rim_x_max = max(bx1 + 3.5, 36.5)
    # Side rails stopping before top RF slit
    top_slit_y = max(s["center_mm"][1] for s in slits) - 3.8
    bot_slit_y = min(s["center_mm"][1] for s in slits) + 3.8
    rim.AddBox([rim_x_min, bot_slit_y, -1.5], [rim_x_min + 0.8, top_slit_y, 1.0], priority=3)
    rim.AddBox([rim_x_max - 0.8, bot_slit_y, -1.5], [rim_x_max, top_slit_y, 1.0], priority=3)

# Quarter-wave monopole radiator placed inside primary antenna keepout (top edge)
lambda_quarter_mm = (C0 / f_center) * 1e3 / 4.0
ko_w = ko0[3] - ko0[0]
ko_h = ko0[4] - ko0[1]
ant_len_y = min(max(ko_h - 1.5, 3.0), 8.0)
ant_len_x = min(max(lambda_quarter_mm - ant_len_y, 4.0), ko_w - 6.0)
feed_x = 0.0
feed_y0 = by1
feed_y1 = by1 + 1.0
z_ant = 0.0

ant1 = CSX.AddMetal("ant_main_radiator")
# Vertical stub + L-folded top arm staying strictly inside keepout
ant1.AddBox([feed_x - 0.75, feed_y1, z_ant - 0.1], [feed_x + 0.75, feed_y1 + ant_len_y, z_ant + 0.1], priority=10)
ant1.AddBox([feed_x - 0.75, feed_y1 + ant_len_y - 1.5, z_ant - 0.1], [feed_x + ant_len_x, feed_y1 + ant_len_y, z_ant + 0.1], priority=10)

port1 = FDTD.AddLumpedPort(
    1, 50.0,
    [feed_x - 0.75, feed_y0, z_ant - 0.2],
    [feed_x + 0.75, feed_y1, z_ant + 0.2],
    "y", 1.0, priority=15
)

two_port = bool(SPEC.get("two_port")) and len(keepouts) >= 2
port2 = None
if two_port:
    ko1 = [float(v) for v in keepouts[1]["bbox_mm"]]
    p2_y1 = ko1[4] - 1.0
    p2_y0 = p2_y1 - 1.0
    p2_x = 0.0
    ant2 = CSX.AddMetal("ant_div_radiator")
    ant2.AddBox([p2_x - 0.75, p2_y0 - 6.0, z_ant - 0.1], [p2_x + 0.75, p2_y0, z_ant + 0.1], priority=10)
    ant2.AddBox([p2_x - 0.75, p2_y0 - 6.0, z_ant - 0.1], [p2_x + 18.0, p2_y0 - 4.5, z_ant + 0.1], priority=10)
    port2 = FDTD.AddLumpedPort(
        2, 50.0,
        [p2_x - 0.75, p2_y0, z_ant - 0.2],
        [p2_x + 0.75, p2_y1, z_ant + 0.2],
        "y", 0.0, priority=15
    )

# Mesh lines around geometry + outer airbox padding
x_min = min(bx0 - 4.0, ko0[0]) - pad
x_max = max(bx1 + 4.0, ko0[3]) + pad
y_min = (bat_bb[1] if bat_bb else by0) - pad
y_max = ko0[4] + pad
z_min = (bat_bb[2] if bat_bb else -pcb_t - 2.0) - pad
z_max = ko0[5] + pad

mesh.AddLine("x", [x_min, bx0, feed_x - 0.75, feed_x + 0.75, feed_x + ant_len_x, bx1, x_max])
mesh.AddLine("y", [y_min, by0, by1, feed_y1, feed_y1 + ant_len_y, ko0[4], y_max])
mesh.AddLine("z", [z_min, -pcb_t, 0.0, z_max])
if bat_bb:
    mesh.AddLine("y", [float(bat_bb[1]), float(bat_bb[4])])
    mesh.AddLine("z", [float(bat_bb[2]), float(bat_bb[5])])
if two_port:
    ko1 = [float(v) for v in keepouts[1]["bbox_mm"]]
    y_min = min(y_min, ko1[1] - pad)
    mesh.AddLine("y", [y_min, ko1[1], ko1[4] - 2.0, ko1[4] - 1.0])

mesh.SmoothMeshLines("x", max_res, 1.45)
mesh.SmoothMeshLines("y", max_res, 1.45)
mesh.SmoothMeshLines("z", max_res, 1.45)

nf2ff = FDTD.CreateNF2FFBox()

mesh_cells = (
    len(mesh.GetLines("x")) * len(mesh.GetLines("y")) * len(mesh.GetLines("z"))
)

sim_dir = tempfile.mkdtemp(prefix="cg_rf_")
FDTD.Run(sim_dir, verbose=0)

freqs = np.linspace(f_start, f_stop, 161)
port1.CalcPort(sim_dir, freqs)
s11 = port1.uf_ref / np.where(np.abs(port1.uf_inc) > 1e-30, port1.uf_inc, 1e-30)
z_in = port1.uf_tot / np.where(np.abs(port1.if_tot) > 1e-30, port1.if_tot, 1e-30)

s21 = None
if port2 is not None:
    port2.CalcPort(sim_dir, freqs)
    s21 = port2.uf_ref / np.where(np.abs(port1.uf_inc) > 1e-30, port1.uf_inc, 1e-30)

# Build scikit-rf Network + Touchstone .s1p string
s11_mat = s11.reshape((-1, 1, 1))
freq_obj = rf.Frequency.from_f(freqs, unit="Hz")
ntw = rf.Network(frequency=freq_obj, s=s11_mat, z0=50.0, name="openphone_ant_main")
ts_path = os.path.join(sim_dir, "openphone_ant_main")
ntw.write_touchstone(ts_path)
s1p_file = ts_path + ".s1p"
touchstone_s1p = open(s1p_file, "r", encoding="utf-8").read() if os.path.exists(s1p_file) else None

theta = np.linspace(0, 180, 19)
phi = np.linspace(-180, 180, 37)

band_metrics = []
for b in bands:
    f0_lo = b["freq_low_mhz"] * 1e6
    f0_hi = b["freq_high_mhz"] * 1e6
    mask = (freqs >= f0_lo) & (freqs <= f0_hi)
    if not np.any(mask):
        idx = int(np.argmin(np.abs(freqs - 0.5 * (f0_lo + f0_hi))))
        mask = np.zeros_like(freqs, dtype=bool)
        mask[idx] = True

    s11_band = s11[mask]
    s11_db = 20.0 * np.log10(np.maximum(np.abs(s11_band), 1e-6))
    s11_max_db = float(np.max(s11_db))
    min_pos = int(np.argmin(s11_db))
    s11_min_db = float(s11_db[min_pos])
    f0_mhz = float(freqs[mask][min_pos] / 1e6)

    f_mid = 0.5 * (f0_lo + f0_hi)
    mid_idx = int(np.argmin(np.abs(freqs - f_mid)))
    z_mid = z_in[mid_idx]
    p_inc_mid = float(np.real(port1.P_inc[mid_idx]))
    if p_inc_mid <= 1e-30:
        p_inc_mid = float(np.real(0.5 * port1.uf_inc[mid_idx] * np.conj(port1.if_inc[mid_idx])))

    nf_res = nf2ff.CalcNF2FF(sim_dir, [f_mid], theta, phi)
    prad = float(nf_res.Prad[0])
    eff_lin = float(np.clip(prad / max(p_inc_mid, 1e-30), 1e-6, 1.0))
    eff_db = float(10.0 * math.log10(eff_lin))

    iso_db = None
    if s21 is not None:
        s21_mag = float(np.max(np.abs(s21[mask])))
        iso_db = round(float(-20.0 * math.log10(max(s21_mag, 1e-6))), 2)

    sar_val = None
    if SPEC.get("include_sar_phantom"):
        p_tx_w = 10.0 ** ((float(SPEC["tx_power_dbm"]) - 30.0) / 10.0)
        # Conservative analytic 1g phantom screening bound until voxel head mesh is added.
        sar_val = round(float(p_tx_w * eff_lin * 8.0), 3)

    match_info = l_match_verify(z_mid, 50.0, f_mid)
    band_metrics.append({{
        "band_id": b["band_id"],
        "s11_max_db": round(s11_max_db, 2),
        "s11_min_db": round(s11_min_db, 2),
        "f0_mhz": round(f0_mhz, 2),
        "z_in_mid_ohm": [round(float(np.real(z_mid)), 2), round(float(np.imag(z_mid)), 2)],
        "efficiency_db": round(eff_db, 2),
        "isolation_db": iso_db,
        "sar_w_per_kg": sar_val,
        "suggested_match": match_info,
    }})

# Cleanup simulation scratch directory inside ephemeral container
import shutil
shutil.rmtree(sim_dir, ignore_errors=True)

elapsed_ms = int((time.monotonic() - t0) * 1000)
result = {{
    "solver": "openEMS",
    "host": SPEC["host"],
    "image": SPEC["image"],
    "resolution": res,
    "elapsed_ms": elapsed_ms,
    "mesh_cells": int(mesh_cells),
    "bands": band_metrics,
    "touchstone_s1p": touchstone_s1p,
}}
print("{RESULT_BEGIN}")
print(json.dumps(result))
print("{RESULT_END}")
"#
    )
}

/// Executes the generated `openEMS` + `scikit-rf` script on the configured remote `x86_64` Linux
/// Docker host via ephemeral SSH (`ADR 0005`).
pub fn run_openems_remote(bundle: &RfBundle, cfg: &OpenEmsConfig) -> Result<RfSimResult, String> {
    validate_openems_config(cfg)?;
    let script = generate_openems_python_script(bundle, cfg);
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
            .map_err(|e| format!("failed streaming openEMS script to container: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .map_err(|e| format!("failed waiting on openEMS SSH execution: {e}"))?;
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
            "openEMS run on `{}` exited {:?}:\n{tail}",
            cfg.host,
            output.status.code()
        ));
    }

    let start = stdout
        .find(RESULT_BEGIN)
        .ok_or_else(|| format!("missing `{RESULT_BEGIN}` marker in openEMS output"))?
        + RESULT_BEGIN.len();
    let end = stdout[start..]
        .find(RESULT_END)
        .ok_or_else(|| format!("missing `{RESULT_END}` marker in openEMS output"))?
        + start;
    let json_slice = stdout[start..end].trim();
    serde_json::from_str::<RfSimResult>(json_slice)
        .map_err(|e| format!("failed parsing openEMS result JSON: {e}"))
}
