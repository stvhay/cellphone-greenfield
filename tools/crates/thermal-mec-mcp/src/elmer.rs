//! Remote `Gmsh` + `ElmerSolver` (+ optional `CalculiX`) codegen and ephemeral SSH Docker runner
//! (`ADR 0005`).

use std::io::Write;
use std::process::{Command, Stdio};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::rules::ThermalMecBundle;

const RESULT_BEGIN: &str = "THERMAL_SIM_RESULT_JSON_BEGIN";
const RESULT_END: &str = "THERMAL_SIM_RESULT_JSON_END";

/// Configuration for running headless 3D FEM thermal analysis on a remote `x86_64` Linux Docker
/// host configured via `CG_SOLVER_HOST` (`ADR 0005`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ElmerConfig {
    #[serde(default = "default_host")]
    pub host: String,
    #[serde(default = "default_image")]
    pub image: String,
    #[serde(default = "default_cpus")]
    pub cpus: u32,
    #[serde(default = "default_memory")]
    pub memory: String,
    #[serde(default = "default_mesh_size_mm")]
    pub mesh_size_mm: f64,
    #[serde(default = "default_h_eff")]
    pub h_eff_w_m2k: f64,
    #[serde(default = "default_k_eff")]
    pub k_eff_w_mk: f64,
    #[serde(default = "default_hotspot_factor")]
    pub hotspot_factor: f64,
    #[serde(default = "default_r_jc_cs_sust")]
    pub r_jc_cs_sust_k_w: f64,
    #[serde(default = "default_r_jc_cs_burst")]
    pub r_jc_cs_burst_k_w: f64,
    #[serde(default)]
    pub run_ccx: bool,
}

fn default_host() -> String {
    std::env::var("CG_SOLVER_HOST").unwrap_or_default()
}
fn default_image() -> String {
    String::from("cellphone-solvers:v0.1.0")
}
fn default_cpus() -> u32 {
    8
}
fn default_memory() -> String {
    String::from("16g")
}
fn default_mesh_size_mm() -> f64 {
    6.0
}
fn default_h_eff() -> f64 {
    11.0
}
fn default_k_eff() -> f64 {
    15.0
}
fn default_hotspot_factor() -> f64 {
    1.5
}
fn default_r_jc_cs_sust() -> f64 {
    10.0
}
fn default_r_jc_cs_burst() -> f64 {
    12.0
}

impl Default for ElmerConfig {
    fn default() -> Self {
        Self {
            host: default_host(),
            image: default_image(),
            cpus: default_cpus(),
            memory: default_memory(),
            mesh_size_mm: default_mesh_size_mm(),
            h_eff_w_m2k: default_h_eff(),
            k_eff_w_mk: default_k_eff(),
            hotspot_factor: default_hotspot_factor(),
            r_jc_cs_sust_k_w: default_r_jc_cs_sust(),
            r_jc_cs_burst_k_w: default_r_jc_cs_burst(),
            run_ccx: false,
        }
    }
}

/// Provenance-tagged thermal (and optional structural `ccx`) simulation output.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ThermalSimResult {
    pub solver: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub image: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub elapsed_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mesh_nodes: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub skin_avg_degc: Option<f64>,
    pub skin_max_degc: f64,
    pub junction_sustained_degc: f64,
    pub junction_burst_degc: f64,
    pub batt_charge_degc: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ccx_max_deflection_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

fn validate_safe_token(field: &str, value: &str, allow: fn(char) -> bool) -> Result<(), String> {
    if value.is_empty() {
        return Err(format!("invalid ElmerConfig.{field}: must not be empty"));
    }
    if value.starts_with('-') {
        return Err(format!(
            "invalid ElmerConfig.{field}: must not start with '-'"
        ));
    }
    if value.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(format!(
            "invalid ElmerConfig.{field}: must not contain whitespace or control characters"
        ));
    }
    if !value.chars().all(allow) {
        return Err(format!(
            "invalid ElmerConfig.{field}: contains disallowed characters"
        ));
    }
    Ok(())
}

/// Validates SSH/Docker arguments and thermal parameters in [`ElmerConfig`].
pub fn validate_elmer_config(cfg: &ElmerConfig) -> Result<(), String> {
    if cfg.host.is_empty() {
        return Err(String::from(
            "invalid ElmerConfig: host must be non-empty (set CG_SOLVER_HOST or pass --host)",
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
        return Err(String::from("invalid ElmerConfig.cpus: must be >= 1"));
    }
    if !cfg.mesh_size_mm.is_finite() || cfg.mesh_size_mm <= 0.0 {
        return Err(String::from(
            "invalid ElmerConfig.mesh_size_mm: must be finite and > 0",
        ));
    }
    if !cfg.h_eff_w_m2k.is_finite() || cfg.h_eff_w_m2k <= 0.0 {
        return Err(String::from(
            "invalid ElmerConfig.h_eff_w_m2k: must be finite and > 0",
        ));
    }
    if !cfg.k_eff_w_mk.is_finite() || cfg.k_eff_w_mk <= 0.0 {
        return Err(String::from(
            "invalid ElmerConfig.k_eff_w_mk: must be finite and > 0",
        ));
    }
    if !cfg.hotspot_factor.is_finite() || cfg.hotspot_factor < 1.0 {
        return Err(String::from(
            "invalid ElmerConfig.hotspot_factor: must be finite and >= 1.0",
        ));
    }
    if !cfg.r_jc_cs_sust_k_w.is_finite() || cfg.r_jc_cs_sust_k_w <= 0.0 {
        return Err(String::from(
            "invalid ElmerConfig.r_jc_cs_sust_k_w: must be finite and > 0",
        ));
    }
    if !cfg.r_jc_cs_burst_k_w.is_finite() || cfg.r_jc_cs_burst_k_w <= 0.0 {
        return Err(String::from(
            "invalid ElmerConfig.r_jc_cs_burst_k_w: must be finite and > 0",
        ));
    }
    Ok(())
}

fn build_spec_json(bundle: &ThermalMecBundle, cfg: &ElmerConfig) -> Value {
    let (x_mm, y_mm, z_mm, t_amb, i_chg_a) = if let Some(b) = &bundle.budget {
        let z_nom: f64 = b.z_stackup.iter().map(|l| l.nominal_mm).sum();
        let z_eff = if z_nom > 0.0 {
            z_nom
        } else {
            b.envelope.z_max_mm
        };
        (
            b.envelope.x_max_mm,
            b.envelope.y_max_mm,
            z_eff,
            b.thermal_limits.ambient_ref_degc,
            b.battery.max_charge_a.unwrap_or(2.0),
        )
    } else {
        (73.0, 152.0, 9.05, 25.0, 3.0)
    };

    let (p_sustained_w, p_max_inst_sust_w, p_max_inst_burst_w) =
        if let Some(intent) = &bundle.intent {
            let total_mw: f64 = intent
                .instances
                .iter()
                .filter_map(|i| i.power_mw_sustained)
                .sum();
            let max_sust_mw = intent
                .instances
                .iter()
                .filter_map(|i| i.power_mw_sustained)
                .fold(0.0_f64, f64::max);
            let max_burst_mw = intent
                .instances
                .iter()
                .filter_map(|i| i.power_mw_burst)
                .fold(0.0_f64, f64::max);
            (
                total_mw / 1000.0,
                max_sust_mw / 1000.0,
                max_burst_mw / 1000.0,
            )
        } else {
            (2.31, 1.8, 4.2)
        };

    json!({
        "host": cfg.host,
        "image": cfg.image,
        "lx_m": x_mm / 1000.0,
        "ly_m": y_mm / 1000.0,
        "lz_m": z_mm / 1000.0,
        "mesh_size_m": cfg.mesh_size_mm / 1000.0,
        "ambient_ref_degc": t_amb,
        "h_eff_w_m2k": cfg.h_eff_w_m2k,
        "k_eff_w_mk": cfg.k_eff_w_mk,
        "p_sustained_w": p_sustained_w,
        "p_max_inst_sust_w": p_max_inst_sust_w,
        "p_max_inst_burst_w": p_max_inst_burst_w,
        "hotspot_factor": cfg.hotspot_factor,
        "r_jc_cs_sust_k_w": cfg.r_jc_cs_sust_k_w,
        "r_jc_cs_burst_k_w": cfg.r_jc_cs_burst_k_w,
        "i_charge_a": i_chg_a,
        "run_ccx": cfg.run_ccx,
    })
}

/// Generates a deterministic self-contained Python 3 script driving `gmsh` -> `ElmerGrid` ->
/// `ElmerSolver` (and optional CalculiX `ccx` chassis deflection check).
#[must_use]
pub fn generate_elmer_python_script(bundle: &ThermalMecBundle, cfg: &ElmerConfig) -> String {
    let spec_json = serde_json::to_string_pretty(&build_spec_json(bundle, cfg))
        .unwrap_or_else(|_| String::from("{}"));
    // Double-JSON encode so arbitrary strings (e.g. `'''`) cannot break out of Python syntax.
    let spec_literal = serde_json::to_string(&spec_json).unwrap_or_else(|_| String::from("\"{}\""));

    format!(
        r##"import json
import math
import os
import shutil
import subprocess
import tempfile
import time

SPEC = json.loads({spec_literal})

def parse_mesh_nodes(case_dir):
    header = os.path.join(case_dir, "mesh.header")
    if os.path.isfile(header):
        with open(header, "r", encoding="utf-8") as fh:
            parts = fh.readline().strip().split()
            if parts:
                return int(parts[0])
    nodes_file = os.path.join(case_dir, "mesh.nodes")
    if os.path.isfile(nodes_file):
        with open(nodes_file, "r", encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    return None

def parse_boundary_ids(case_dir):
    bfile = os.path.join(case_dir, "mesh.boundary")
    ids = set()
    if os.path.isfile(bfile):
        with open(bfile, "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split()
                if len(parts) >= 2:
                    try:
                        ids.add(int(parts[1]))
                    except ValueError:
                        pass
    return sorted(ids) if ids else [1]

def parse_scalars(tmpdir):
    candidates = [
        os.path.join(tmpdir, "scalars.dat"),
        os.path.join(tmpdir, "case", "scalars.dat"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            rows = []
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    vals = [float(tok) for tok in s.split()]
                    if len(vals) >= 3:
                        rows.append(vals)
            if rows:
                last = rows[-1]
                return last[0], last[1], last[2]
    raise RuntimeError("ElmerSolver did not produce readable scalars.dat with max/min/mean")

def run_ccx_deflection(tmpdir, lx_m, ly_m, lz_m):
    lx_mm = lx_m * 1000.0
    ly_mm = ly_m * 1000.0
    t_mm = max(lz_m * 1000.0 * 0.2, 0.8)
    inp = """*NODE
1, 0.0, 0.0, 0.0
2, %.4f, 0.0, 0.0
3, %.4f, %.4f, 0.0
4, 0.0, %.4f, 0.0
5, 0.0, 0.0, %.4f
6, %.4f, 0.0, %.4f
7, %.4f, %.4f, %.4f
8, 0.0, %.4f, %.4f
*ELEMENT, TYPE=C3D8, ELSET=EALL
1, 1, 2, 3, 4, 5, 6, 7, 8
*NSET, NSET=NALL
1, 2, 3, 4, 5, 6, 7, 8
*MATERIAL, NAME=AL6061
*ELASTIC
69000.0, 0.33
*SOLID SECTION, ELSET=EALL, MATERIAL=AL6061
*BOUNDARY
1, 1, 3
4, 1, 3
5, 1, 3
8, 1, 3
*STEP
*STATIC
*CLOAD
6, 3, -5.0
7, 3, -5.0
*NODE PRINT, NSET=NALL
U
*END STEP
""" % (
        lx_mm,
        lx_mm, ly_mm,
        ly_mm,
        t_mm,
        lx_mm, t_mm,
        lx_mm, ly_mm, t_mm,
        ly_mm, t_mm,
    )
    job = os.path.join(tmpdir, "chassis")
    with open(job + ".inp", "w", encoding="utf-8") as fh:
        fh.write(inp)
    proc = subprocess.run(
        ["ccx", "chassis"],
        cwd=tmpdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ccx exited {{proc.returncode}}: {{proc.stderr[-500:]}}")
    dat = job + ".dat"
    max_disp = 0.0
    if os.path.isfile(dat):
        with open(dat, "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split()
                if len(parts) == 4:
                    try:
                        _nid = int(parts[0])
                        ux, uy, uz = float(parts[1]), float(parts[2]), float(parts[3])
                        mag = math.sqrt(ux * ux + uy * uy + uz * uz)
                        if mag > max_disp:
                            max_disp = mag
                    except ValueError:
                        continue
    return round(max_disp, 5)

t0 = time.monotonic()
lx = float(SPEC["lx_m"])
ly = float(SPEC["ly_m"])
lz = float(SPEC["lz_m"])
vol = max(lx * ly * lz, 1e-12)
p_sust = float(SPEC["p_sustained_w"])
q_vol = p_sust / vol
h_eff = float(SPEC["h_eff_w_m2k"])
k_eff = float(SPEC["k_eff_w_mk"])
t_amb = float(SPEC["ambient_ref_degc"])
mesh_sz = float(SPEC["mesh_size_m"])

tmpdir = tempfile.mkdtemp(prefix="cg_thermal_")
try:
    geo_path = os.path.join(tmpdir, "case.geo")
    geo_text = (
        'SetFactory("OpenCASCADE");\n'
        "Box(1) = {{0, 0, 0, %.8f, %.8f, %.8f}};\n"
        "Physical Volume(1) = {{1}};\n"
        "Physical Surface(1) = {{1, 2, 3, 4, 5, 6}};\n"
        "Mesh.CharacteristicLengthMin = %.8f;\n"
        "Mesh.CharacteristicLengthMax = %.8f;\n"
    ) % (lx, ly, lz, mesh_sz * 0.5, mesh_sz)
    with open(geo_path, "w", encoding="utf-8") as fh:
        fh.write(geo_text)

    p_gmsh = subprocess.run(
        ["gmsh", "-3", "-format", "msh2", "case.geo", "-o", "case.msh"],
        cwd=tmpdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if p_gmsh.returncode != 0:
        raise RuntimeError(f"gmsh failed ({{p_gmsh.returncode}}): {{p_gmsh.stderr[-500:]}}")

    p_grid = subprocess.run(
        ["ElmerGrid", "14", "2", "case.msh", "-autoclean"],
        cwd=tmpdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if p_grid.returncode != 0:
        raise RuntimeError(f"ElmerGrid failed ({{p_grid.returncode}}): {{p_grid.stderr[-500:]}}")

    case_dir = os.path.join(tmpdir, "case")
    mesh_nodes = parse_mesh_nodes(case_dir)
    bc_ids = parse_boundary_ids(case_dir)
    bc_str = " ".join(str(i) for i in bc_ids)

    sif_text = f"""Header
  CHECK KEYWORDS Warn
  Mesh DB "." "case"
  Include Path ""
  Results Directory ""
End

Simulation
  Max Output Level = 3
  Coordinate System = Cartesian 3D
  Simulation Type = Steady State
  Steady State Max Iterations = 1
  Output Intervals = 1
End

Constants
  Gravity(4) = 0 -1 0 9.82
  Stefan Boltzmann = 5.67e-08
End

Body 1
  Name = "PhoneChassis"
  Target Bodies(1) = 1
  Equation = 1
  Material = 1
  Body Force = 1
End

Solver 1
  Equation = Heat Equation
  Procedure = "HeatSolve" "HeatSolver"
  Variable = Temperature
  Exec Solver = Always
  Linear System Solver = Iterative
  Linear System Iterative Method = BiCGStab
  Linear System Max Iterations = 500
  Linear System Convergence Tolerance = 1.0e-8
  Linear System Preconditioning = ILU0
  Steady State Convergence Tolerance = 1.0e-6
End

Solver 2
  Exec Solver = After Simulation
  Equation = SaveScalars
  Procedure = "SaveData" "SaveScalars"
  Filename = "scalars.dat"
  Variable 1 = Temperature
  Operator 1 = max
  Operator 2 = min
  Operator 3 = mean
End

Equation 1
  Name = "Heat"
  Active Solvers(2) = 1 2
End

Material 1
  Name = "EffectivePhoneStack"
  Density = Real 1.0
  Heat Conductivity = Real {{k_eff:.6f}}
End

Body Force 1
  Name = "VolumetricPower"
  Heat Source = Real {{q_vol:.6f}}
End

Boundary Condition 1
  Name = "ConvectionOuter"
  Target Boundaries({{len(bc_ids)}}) = {{bc_str}}
  Heat Transfer Coefficient = Real {{h_eff:.6f}}
  External Temperature = Real {{t_amb:.6f}}
End
"""
    with open(os.path.join(tmpdir, "case.sif"), "w", encoding="utf-8") as fh:
        fh.write(sif_text)

    p_elmer = subprocess.run(
        ["ElmerSolver", "case.sif"],
        cwd=tmpdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if p_elmer.returncode != 0:
        raise RuntimeError(f"ElmerSolver failed ({{p_elmer.returncode}}): {{p_elmer.stderr[-500:]}}")

    t_max, t_min, t_mean = parse_scalars(tmpdir)
    hotspot_factor = float(SPEC["hotspot_factor"])
    dt_peak = max(t_max - t_amb, t_mean - t_amb)
    skin_max = t_amb + dt_peak * hotspot_factor
    j_sust = skin_max + float(SPEC["p_max_inst_sust_w"]) * float(SPEC["r_jc_cs_sust_k_w"])
    j_burst = skin_max + float(SPEC["p_max_inst_burst_w"]) * float(SPEC["r_jc_cs_burst_k_w"])
    i_chg = float(SPEC["i_charge_a"])
    batt_chg = t_amb + (i_chg * i_chg) * 0.06 * 8.0 + 0.65 * (t_mean - t_amb)

    ccx_defl = None
    if SPEC.get("run_ccx"):
        ccx_defl = run_ccx_deflection(tmpdir, lx, ly, lz)

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    result = {{
        "solver": "ElmerSolver",
        "host": SPEC["host"],
        "image": SPEC["image"],
        "elapsed_ms": elapsed_ms,
        "mesh_nodes": mesh_nodes,
        "skin_avg_degc": round(t_mean, 3),
        "skin_max_degc": round(skin_max, 3),
        "junction_sustained_degc": round(j_sust, 3),
        "junction_burst_degc": round(j_burst, 3),
        "batt_charge_degc": round(batt_chg, 3),
        "ccx_max_deflection_mm": ccx_defl,
        "notes": f"t_raw_min={{t_min:.3f}}C t_raw_max={{t_max:.3f}}C t_raw_mean={{t_mean:.3f}}C",
    }}
    print("{RESULT_BEGIN}")
    print(json.dumps(result))
    print("{RESULT_END}")
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)
"##
    )
}

/// Parses the sentinel-delimited JSON block emitted by the remote `ElmerSolver` runner.
pub fn parse_elmer_stdout(stdout: &str) -> Result<ThermalSimResult, String> {
    let start = stdout
        .find(RESULT_BEGIN)
        .ok_or_else(|| format!("missing `{RESULT_BEGIN}` marker in ElmerSolver output"))?
        + RESULT_BEGIN.len();
    let end = stdout[start..]
        .find(RESULT_END)
        .ok_or_else(|| format!("missing `{RESULT_END}` marker in ElmerSolver output"))?
        + start;
    let json_slice = stdout[start..end].trim();
    serde_json::from_str::<ThermalSimResult>(json_slice)
        .map_err(|e| format!("failed parsing ElmerSolver result JSON: {e}"))
}

/// Executes the generated `gmsh` + `ElmerGrid` + `ElmerSolver` script on the configured remote
/// `x86_64` Linux Docker host via ephemeral SSH (`ADR 0005`).
pub fn run_elmer_remote(
    bundle: &ThermalMecBundle,
    cfg: &ElmerConfig,
) -> Result<ThermalSimResult, String> {
    validate_elmer_config(cfg)?;
    let script = generate_elmer_python_script(bundle, cfg);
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
            .map_err(|e| format!("failed streaming ElmerSolver script to container: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .map_err(|e| format!("failed waiting on ElmerSolver SSH execution: {e}"))?;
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
            "ElmerSolver run on `{}` exited {:?}:\n{tail}",
            cfg.host,
            output.status.code()
        ));
    }

    parse_elmer_stdout(&stdout)
}
