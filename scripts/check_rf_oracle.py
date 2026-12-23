#!/usr/bin/env python3
"""Exercise optional GCPW SMA launch evidence against the verifier report schema."""

import json
import subprocess
import tempfile
from pathlib import Path

import validate_schemas

REPO_ROOT = Path(__file__).resolve().parent.parent
BINARY = REPO_ROOT / "tools" / "target" / "debug" / "rf-mcp"


def main() -> None:
    intent = REPO_ROOT / "examples" / "sample-electrical-intent.json"
    schema_path = REPO_ROOT / "schemas" / "verifier-report.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    subcodes, errors = validate_schemas.load_contract_subcodes()
    if errors:
        raise SystemExit(f"ERROR: {errors}")
    launch = {
        "trace_width_mm": 0.25,
        "gap_mm": 0.15,
        "s11_db": -15.0,
        "z0_ohm": 45.0,
        "insertion_loss_db": 0.4,
        "cutout_clearance_mm": 0.25,
    }
    with tempfile.TemporaryDirectory(prefix="rf-oracle-") as directory:
        launch_file = Path(directory) / "sma-launch.json"
        for name, data, expected_exit in (
            ("absent", None, 0),
            ("passing", launch, 0),
            ("failing", dict(launch, s11_db=-14.0, z0_ohm=44.9), 3),
        ):
            cmd = [str(BINARY), "eval", str(intent)]
            if data is not None:
                launch_file.write_text(json.dumps(data), encoding="utf-8")
                cmd.extend(["--sma-launch", str(launch_file)])
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != expected_exit:
                raise SystemExit(f"ERROR: {name} launch exited {proc.returncode}: {proc.stdout} {proc.stderr}")
            report = json.loads(proc.stdout)
            errors = validate_schemas.validate_instance(report, schema, schema)
            errors.extend(validate_schemas.check_report_subcodes(report, subcodes))
            if errors:
                raise SystemExit(f"ERROR: {name} launch report: {errors}")
            if report.get("facts", {}).get("sma_launch") != data:
                raise SystemExit(f"ERROR: {name} launch report carried unexpected launch evidence")
            if expected_exit == 0 and {"tool", "errors", "warnings"} & report.keys():
                raise SystemExit(f"ERROR: {name} launch report is not silent")
            if expected_exit == 3:
                findings = {(d["code"], d.get("subcode"), d["target"]) for d in report["errors"]}
                expected = {
                    ("SCALE_INTEGRITY", "RF_S11_OUT_OF_BAND", "sma_launch.s11_db"),
                    ("SCALE_INTEGRITY", None, "sma_launch.z0_ohm"),
                }
                if findings != expected:
                    raise SystemExit(f"ERROR: unexpected launch findings: {findings}")
    print("[PASS] GCPW SMA launch oracle: absent=0, passing=0, failing=3 (S11 and Z0)")


if __name__ == "__main__":
    main()
