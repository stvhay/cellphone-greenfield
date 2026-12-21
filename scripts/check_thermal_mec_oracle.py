#!/usr/bin/env python3
"""Cross-language oracle check: validate live thermal-mec-mcp JSON outputs against
schemas/verifier-report.schema.json and CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "thermal-mec-mcp"
EXAMPLES = REPO_ROOT / "examples"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402

EXPECTED_ERRORS = {
    "Z_STACKUP_OVERFLOW",
    "FPC_BEND_RADIUS_VIOLATION",
    "ASSEMBLY_UNREACHABLE",
    "THERMAL_SKIN_LIMIT",
    "THERMAL_JUNCTION_LIMIT",
    "THERMAL_BATT_CHARGE_LIMIT",
}
EXPECTED_WARNINGS = {"ACOUSTIC_FEEDBACK_LEAK"}


def main() -> int:
    if not BIN_PATH.is_file():
        print(f"ERROR: missing binary {BIN_PATH}; run cargo test/build first", file=sys.stderr)
        return 1

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    if sub_errs:
        for e in sub_errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    # 1. Clean baseline payload -> exit 0 + silent-clean + schema valid
    clean_proc = subprocess.run(
        [
            str(BIN_PATH),
            "eval",
            str(EXAMPLES / "sample-mechanical-contract.json"),
            "--budget",
            str(EXAMPLES / "phone-v1.budget.json"),
            "--intent",
            str(EXAMPLES / "sample-electrical-intent.json"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if clean_proc.returncode != 0:
        print(
            f"ERROR: clean baseline exited {clean_proc.returncode}: {clean_proc.stderr}",
            file=sys.stderr,
        )
        return 1
    clean_report = json.loads(clean_proc.stdout)
    if clean_report.get("ok") is not True or clean_report.get("strict_failed") is not False:
        print(f"ERROR: unexpected clean envelope: {clean_report}", file=sys.stderr)
        return 1
    for omitted in ("tool", "errors", "warnings"):
        if omitted in clean_report:
            print(f"ERROR: silent-when-clean violated (found `{omitted}`)", file=sys.stderr)
            return 1
    errs = validate_schemas.validate_instance(clean_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if errs:
        print(f"ERROR: clean report failed oracle: {errs}", file=sys.stderr)
        return 1

    # 2. Mutated bundle triggering ALL 7 subcodes (6 errors + 1 warning) -> exit 3
    mech = json.loads((EXAMPLES / "sample-mechanical-contract.json").read_text(encoding="utf-8"))
    budget = json.loads((EXAMPLES / "phone-v1.budget.json").read_text(encoding="utf-8"))
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))

    # Z_STACKUP_OVERFLOW
    budget["envelope"]["z_max_mm"] = 9.0
    # FPC_BEND_RADIUS_VIOLATION
    mech["fpc_routes"][0]["actual_min_radius_mm"] = 0.25
    # ASSEMBLY_UNREACHABLE
    mech["assembly_sequence"][3]["tool"] = "permanent_adhesive"
    # ACOUSTIC_FEEDBACK_LEAK (warning)
    for d in mech["external_datums"]:
        if d["id"] == "mic_primary":
            d["center_mm"] = [5.0, -76.0, -1.6]
    # THERMAL_SKIN_LIMIT, THERMAL_JUNCTION_LIMIT, THERMAL_BATT_CHARGE_LIMIT
    sim_results = {
        "solver": "ElmerSolver",
        "skin_avg_degc": 41.0,
        "skin_max_degc": 48.0,
        "junction_sustained_degc": 96.0,
        "junction_burst_degc": 112.0,
        "batt_charge_degc": 49.0,
    }
    bundle = {
        "mechanical": mech,
        "budget": budget,
        "intent": intent,
        "sim_results": sim_results,
    }

    fail_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if fail_proc.returncode != 3:
        print(
            f"ERROR: failing payload exited {fail_proc.returncode} (expected 3): {fail_proc.stderr}",
            file=sys.stderr,
        )
        return 1
    fail_report = json.loads(fail_proc.stdout)
    errs = validate_schemas.validate_instance(fail_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(fail_report, subcodes))
    if errs:
        print(f"ERROR: failing report failed oracle: {errs}", file=sys.stderr)
        return 1

    emitted_errors = {d["subcode"] for d in fail_report.get("errors", []) if "subcode" in d}
    emitted_warnings = {d["subcode"] for d in fail_report.get("warnings", []) if "subcode" in d}
    missing_err = EXPECTED_ERRORS - emitted_errors
    missing_warn = EXPECTED_WARNINGS - emitted_warnings
    if missing_err or missing_warn:
        print(
            f"ERROR: missing subcodes: errors={sorted(missing_err)} warnings={sorted(missing_warn)}",
            file=sys.stderr,
        )
        return 1

    print(
        f"[PASS] thermal-mec-mcp Python schema oracle: clean=exit 0 (silent), "
        f"fail=exit 3 (errors={','.join(sorted(emitted_errors))}; "
        f"warnings={','.join(sorted(emitted_warnings))})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
