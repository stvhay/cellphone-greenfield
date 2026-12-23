#!/usr/bin/env python3
"""Validate Stage A solver inputs or run the pinned remote solver image."""
import argparse
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from check_phase4a_revb_stage_a import DECKS, require, static_deck, validate
from generate_phase4a_revb_stage_a import B, BASE, INTENT, PINMUX, ROOT, encode, read, sha

IMAGE = "cellphone-solvers:v0.1.0"
AUDIT = B / "stage-a-revb-audit.json"
MODEL = B / "rf/openems_gcpw_sma_launch.py"
PCB = BASE / "kicad-revb/openphone-v1-phase4a-revb.kicad_pcb"
PROOF = B / "revb-solver-proofs.json"
RECORD_MARKER = "REVB_SOLVER_RECORD="
RF_FIELDS = {"trace_width_mm", "gap_mm", "s11_db", "z0_ohm", "insertion_loss_db", "cutout_clearance_mm"}
NG_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
NG_ROW = re.compile(r"^\s*([a-z][a-z0-9_]*)\s*=\s*([^\s]+)(?:\s|$)", re.I)

# Bounds apply to screens in the authored decks. A None interval records
# sensitivity data without imposing a pass criterion (e.g. direct hard short).
SPICE = {
    "d6_u51_powerdown_clamp": {
        "en_before_v": (1.74, 1.76), "en_disabled_v": (0., .001),
        "orderly_out_v": (0., .18), "controlled_max": (-1.854, .30),
        "bounded_delta_max": (-1.854, .30), "bounded_clamp_peak": (0., .10),
        "hard_short_delta_max": None, "hard_short_clamp_peak": None,
    },
    "u51_cnr_ss_dnp_startup": {
        "uvlo": (0., .0004), "late_uvlo": (0., .0004), "settle": (0., .00065),
        "slow_settle": None, "budget_left": (0., .00065),
        "h34_lead": (.001, .00192), "io_lead": (.001, .002),
        "min_lead_margin": (0., .00092),
    },
    "u9_low_vin_and_vcc_decay": {
        "inductor_pulse_a": (.25, .30), "biased_inductor_pulse_a": (.34, .39),
        "comp_step_v": (.09, .13), "pg_10mv": (17., 18.),
        "pg_margin": (.30, 5.75), "bleed_100mv": (.18, .19),
        "ilim_margin": None, "sys_cap_margin": None, "ocv_at_inhibit": None,
    },
}

REMOTE_PROGRAM = """
import json
import re
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

logs = {}
for deck in sys.argv[1:]:
    result = subprocess.run(["ngspice", "-b", deck], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit("ngspice stage failed: " + Path(deck).name)
    logs[Path(deck).stem] = result.stdout + result.stderr
subprocess.run([sys.executable, "openems_gcpw_sma_launch.py", "--pcb", "stackup.kicad_pcb"],
               check=True, stdout=sys.stderr)
version_output = subprocess.check_output(["ngspice", "--version"], text=True)
ngspice_version = re.search(r"ngspice-([0-9]+(?:\\.[0-9]+)*)", version_output)
if not ngspice_version:
    raise SystemExit("ngspice version unavailable")
print("REVB_SOLVER_RECORD=" + json.dumps({
    "spice": logs,
    "versions": {"ngspice": ngspice_version[1], "openems": version("openEMS"),
                 "csxcad": version("CSXCAD"), "scikit_rf": version("scikit-rf")},
    "launch": Path("rf-gcpw-openems.json").read_text(),
    "details": Path("rf-gcpw-openems-details.json").read_text(),
}))
"""


def file_hash(path):
    return sha(path.read_bytes())


def check_inputs():
    audit = read(AUDIT)
    require(audit["intent_sha256"] == file_hash(INTENT) and audit["pinmux_sha256"] == file_hash(PINMUX),
            "Stage A intent or pinmux digest mismatch")
    require(audit["po_count"] == audit["live_api_calls"] == 0, "Stage A offline manifest")
    paths = {path.relative_to(B).as_posix(): path for path in (
        *sorted((B / "parts").glob("*.part-record.json")),
        *sorted((B / "truths").glob("*.component-truth.json")),
        *sorted((B / "spice").glob("*.sp")), B / "spice/README.md", MODEL,
        B / "bom-revb.yaml", B / "bom-revb.lock.json", B / "u4-pinout.json", B / "d6-qualification.json",
        B / "silicon-closure-addendum.md", B / "silicon-closure-addendum.json", B / "security-policy-revb.json",
    )}
    require(audit["artifacts"].keys() == paths.keys(), "Stage A manifest artifact inventory mismatch")
    for name, path in paths.items():
        require(audit["artifacts"][name] == file_hash(path), "Stage A artifact digest mismatch: " + name)
    for link in audit["truths"].values():
        path = BASE / link["path"]
        require(path.resolve().is_relative_to(BASE) and link["sha256"] == file_hash(path), "Stage A truth digest")
    decks = {path.stem: path for path in paths.values() if path.suffix == ".sp"}
    require(decks.keys() == DECKS.keys() == SPICE.keys(), "SPICE deck inventory mismatch")
    for name, path in decks.items():
        deck = path.read_text()
        static_deck(name, deck)
        measures = re.findall(r"^\.meas tran ([a-z0-9_]+) ", deck, re.M | re.I)
        require(len(measures) == len(set(measures)) and set(measures) == SPICE[name].keys(), name + ": measurement inventory")
    subprocess.run([sys.executable, MODEL, "--dry-run", "--pcb", PCB], check=True, timeout=20)
    return decks


def parse_measures(raw, expected):
    result = {}
    for line in raw.splitlines():
        match = NG_ROW.match(line)
        if match and match[1].lower() in expected:
            name, value = match[1].lower(), match[2]
            require(name not in result and re.fullmatch(NG_NUMBER, value), "Invalid or duplicate ngspice measurement: " + name)
            number = float(value)
            require(math.isfinite(number), "Nonfinite ngspice measurement: " + name)
            result[name] = number
    require(result.keys() == expected, "Missing ngspice measurements: " + ", ".join(sorted(expected - result.keys())))
    return result


def check_measure_bounds(name, values):
    for key, bounds in SPICE[name].items():
        if bounds is not None:
            require(bounds[0] <= values[key] <= bounds[1],
                    f"{name}.{key} = {values[key]:g} outside {bounds}")


def finite_numbers(data, fields):
    for key in fields:
        require(type(data[key]) in (int, float) and math.isfinite(data[key]), "Invalid RF field: " + key)


def parse_rf(launch_text, detail_text, model_sha, pcb_sha):
    launch, details = json.loads(launch_text), json.loads(detail_text)
    require(isinstance(launch, dict) and launch.keys() == RF_FIELDS, "Unexpected SmaLaunch shape")
    finite_numbers(launch, RF_FIELDS)
    require(launch["trace_width_mm"] > 0 and launch["gap_mm"] > 0 and launch["cutout_clearance_mm"] >= 0,
            "Invalid RF launch geometry")
    keys = {"freq_min_hz", "freq_max_hz", "frequency_samples", "s_ref_ohm", "z0_min_ohm", "z0_max_ohm", "z0_nom_ohm"}
    require(isinstance(details, dict) and details.keys() == keys | {"provenance"}, "Unexpected RF details shape")
    finite_numbers(details, keys)
    require((details["freq_min_hz"], details["freq_max_hz"], details["frequency_samples"], details["s_ref_ohm"]) ==
            (700_000_000, 6_000_000_000, 531, 50), "RF sweep grid or reference impedance mismatch")
    require(0 < details["z0_min_ohm"] <= details["z0_nom_ohm"] == launch["z0_ohm"] <= details["z0_max_ohm"],
            "Invalid RF impedance statistics")
    provenance = details["provenance"]
    require(isinstance(provenance, dict) and set(provenance) ==
            {"model", "model_sha256", "stackup_pcb_sha256", "sma_launch_sha256"} and
            provenance["model_sha256"] == model_sha and provenance["stackup_pcb_sha256"] == pcb_sha and
            provenance["sma_launch_sha256"] == sha(launch_text.encode()), "RF provenance mismatch")
    # Only carry validated digests and numerical fields across the trust boundary.
    del provenance["model"]
    return launch, details


def check_rf_bounds(launch, details):
    require(launch["s11_db"] <= -15, "S11 exceeds -15 dB")
    require(45 <= details["z0_min_ohm"] <= details["z0_max_ohm"] <= 55, "Z0 leaves the 45–55 ohm band")


def rf_binary():
    explicit = os.environ.get("REVB_BIN_DIR")
    common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, text=True).strip()
    paths = [ROOT / "tools/target/debug", (ROOT / common).resolve().parent / "tools/target/debug"]
    if explicit:
        paths.insert(0, Path(explicit))
    for directory in paths:
        exe = directory / "rf-mcp"
        if exe.is_file() and os.access(exe, os.X_OK):
            return exe
    raise ValueError("Build rf-mcp locally or set REVB_BIN_DIR")


def rf_mcp(launch, folder, expected_exit=0):
    path = folder / "sma-launch-input.json"
    path.write_bytes(encode(launch))
    proc = subprocess.run([rf_binary(), "eval", INTENT, "--sma-launch", path],
                          text=True, capture_output=True, timeout=60)
    require(proc.returncode == expected_exit, f"rf-mcp exit {proc.returncode}, expected {expected_exit}")
    report = json.loads(proc.stdout)
    validate("verifier-report", report)
    require(report["facts"]["sma_launch"] == launch, "rf-mcp did not return the supplied launch evidence")
    if expected_exit == 0:
        require(report["ok"] and report["summary"]["errors"] == 0, "rf-mcp rejected the launch")
    return report


def self_test():
    # In-memory parser fixtures only, never written as solver evidence.
    names = {"sample", "other"}
    require(parse_measures("sample = 1.20e-01 at= 4e-06\n OTHER = -2.5E+00", names) ==
            {"sample": .12, "other": -2.5}, "ngspice parser positive")
    rejected = (
        ("missing", lambda: parse_measures("sample = 1.2", names)),
        ("duplicate", lambda: parse_measures("sample = 1\nsample = 2\nother = 0", names)),
        ("Invalid", lambda: parse_measures("sample = nan\nother = 0", names)),
        ("Nonfinite", lambda: parse_measures("sample = 1e999\nother = 0", names)),
    )
    launch = dict(trace_width_mm=.12, gap_mm=.15, s11_db=-15., z0_ohm=50.,
                  insertion_loss_db=.4, cutout_clearance_mm=.25)
    raw = json.dumps(launch)
    model_sha, pcb_sha = file_hash(MODEL), file_hash(PCB)
    details = dict(freq_min_hz=700_000_000, freq_max_hz=6_000_000_000, frequency_samples=531,
                   s_ref_ohm=50, z0_min_ohm=45, z0_max_ohm=55, z0_nom_ohm=50,
                   provenance=dict(model="in-memory parser test", model_sha256=model_sha, stackup_pcb_sha256=pcb_sha,
                                   sma_launch_sha256=sha(raw.encode())))
    parsed, stats = parse_rf(raw, json.dumps(details), model_sha, pcb_sha)
    check_rf_bounds(parsed, stats)
    rejected += (
        ("S11", lambda: check_rf_bounds(dict(parsed, s11_db=-14.99), stats)),
        ("Z0", lambda: check_rf_bounds(parsed, dict(stats, z0_min_ohm=44.99))),
        ("Z0", lambda: check_rf_bounds(parsed, dict(stats, z0_max_ohm=55.01))),
        ("provenance", lambda: parse_rf(raw, json.dumps(details), "0" * 64, pcb_sha)),
        ("field", lambda: parse_rf(raw.replace("-15.0", "NaN"), json.dumps(details), model_sha, pcb_sha)),
    )
    for expected, action in rejected:
        try:
            action()
        except ValueError as exc:
            require(expected.lower() in str(exc).lower(), f"Wrong negative result: {exc}")
        else:
            raise ValueError(f"Expected negative result: {expected}")
    with TemporaryDirectory(prefix="revb-solver-test-") as temp:
        rf_mcp(launch, Path(temp))
        report = rf_mcp(dict(launch, s11_db=-14., z0_ohm=55.1), Path(temp), expected_exit=3)
        require({(d["target"], d.get("subcode")) for d in report["errors"]} ==
                {("sma_launch.s11_db", "RF_S11_OUT_OF_BAND"), ("sma_launch.z0_ohm", None)},
                "rf-mcp omitted S11 or impedance rejection")
    print(f"PASS solver self-test: ngspice and RF parsers, {len(rejected)} negative cases, rf-mcp exits 0 and 3")


def run_remote(decks):
    require(bool(os.environ.get("CG_SOLVER_HOST")), "Set CG_SOLVER_HOST for --remote")
    rf_binary()
    audit = read(AUDIT)
    with TemporaryDirectory(prefix="revb-solvers-") as temp:
        folder = Path(temp)
        inputs = {MODEL.name: MODEL, "stackup.kicad_pcb": PCB, **{p.name: p for p in decks.values()}}
        hashes = {}
        for name, src in inputs.items():
            content = src.read_bytes()
            hashes[name] = sha(content)
            if src != PCB:
                require(hashes[name] == audit["artifacts"][src.relative_to(B).as_posix()],
                        "Solver input changed before staging: " + name)
            (folder / name).write_bytes(content)
        cmd = ["bash", ROOT / "scripts/run_remote_solver.sh", "--workdir", folder, "--",
               "python3", "-c", REMOTE_PROGRAM, *(p.name for p in decks.values())]
        proc = subprocess.run(cmd, env=dict(os.environ, CG_SOLVER_IMAGE=IMAGE),
                              text=True, capture_output=True, timeout=7200)
        require(proc.returncode == 0, f"Remote solver exited {proc.returncode}; proof was not written")
        records = [line.removeprefix(RECORD_MARKER) for line in proc.stdout.splitlines() if line.startswith(RECORD_MARKER)]
        require(len(records) == 1, "Expected one remote solver record")
        record = json.loads(records[0])
        require(record["spice"].keys() == decks.keys(), "Remote SPICE result inventory mismatch")
        measurements = {}
        for name, log in record["spice"].items():
            values = parse_measures(log, SPICE[name].keys())
            check_measure_bounds(name, values)
            measurements[name] = values
        launch, details = parse_rf(record["launch"], record["details"], hashes[MODEL.name], hashes["stackup.kicad_pcb"])
        rf_mcp(launch, folder)
        check_rf_bounds(launch, details)
        versions = record["versions"]
        require(versions.keys() == {"ngspice", "openems", "csxcad", "scikit_rf"} and
                all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)*(?:[a-z]+[0-9]+)?", v) for v in versions.values()),
                "Unexpected solver version string")
        require(versions["openems"] == "0.37.0", "Wrong openEMS version")
        manifest_sha = file_hash(AUDIT)
        require(read(AUDIT) == audit and file_hash(INTENT) == audit["intent_sha256"],
                "Stage A manifest or intent changed during solver run")
        proof = dict(schema_version="revb.solver-proofs.v1", scope="STAGE_A_SIMULATION_SCREEN",
                     simulated_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     solver_image=IMAGE, versions=versions, stage_a_manifest_sha256=manifest_sha,
                     inputs_sha256=hashes, rf_mcp_sha256=file_hash(rf_binary()),
                     spice=measurements, sma_launch=launch, rf_details=details,
                     phase5_fault_status="DIRECT_1V8_AON_SHORT_BENCH_CHARACTERIZATION_PENDING")
        # A failed run leaves prior proof intact. Publish atomically on the release filesystem.
        with TemporaryDirectory(prefix=".solver-proof-", dir=B) as output:
            path = Path(output) / PROOF.name
            path.write_bytes(encode(proof))
            path.replace(PROOF)
    print(f"PASS remote Stage A simulation screen: 3 ngspice decks, openEMS and rf-mcp. Wrote {PROOF.name}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--remote", action="store_true")
    args = parser.parse_args()
    try:
        if args.self_test:
            self_test()
        else:
            decks = check_inputs()
            if args.remote:
                run_remote(decks)
            else:
                print("PASS Rev B solver dry run: 3 SPICE decks, GCPW geometry and Stage A manifest")
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")


if __name__ == "__main__":
    main()
