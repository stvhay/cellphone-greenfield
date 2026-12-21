#!/usr/bin/env python3
"""Cross-language oracle check: validate live rf-mcp JSON outputs against
schemas/verifier-report.schema.json and CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "rf-mcp"
EXAMPLES = REPO_ROOT / "examples"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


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

    # 1. Clean baseline payload -> exit 0 + schema valid
    clean_proc = subprocess.run(
        [
            str(BIN_PATH),
            "eval",
            str(EXAMPLES / "sample-electrical-intent.json"),
            "--mech",
            str(EXAMPLES / "sample-mechanical-contract.json"),
            "--budget",
            str(EXAMPLES / "phone-v1.budget.json"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if clean_proc.returncode != 0:
        print(f"ERROR: clean baseline exited {clean_proc.returncode}: {clean_proc.stderr}", file=sys.stderr)
        return 1
    clean_report = json.loads(clean_proc.stdout)
    errs = validate_schemas.validate_instance(clean_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if errs:
        print(f"ERROR: clean report failed oracle: {errs}", file=sys.stderr)
        return 1

    # 2. Injected keepout + harmonic violations -> exit 3 + schema valid + registered subcodes
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    mech = json.loads((EXAMPLES / "sample-mechanical-contract.json").read_text(encoding="utf-8"))
    budget = json.loads((EXAMPLES / "phone-v1.budget.json").read_text(encoding="utf-8"))
    intent["clock_harmonics_mhz"].append(
        {"source_id": "clk_gnss_bad", "fundamental_mhz": 525.14, "max_order": 4}
    )
    mech["emi_shield_cans"][0]["bbox_mm"][4] = 66.0
    bundle = {"intent": intent, "mechanical": mech, "budget": budget}

    fail_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if fail_proc.returncode != 3:
        print(f"ERROR: failing payload exited {fail_proc.returncode} (expected 3)", file=sys.stderr)
        return 1
    fail_report = json.loads(fail_proc.stdout)
    errs = validate_schemas.validate_instance(fail_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(fail_report, subcodes))
    if errs:
        print(f"ERROR: failing report failed oracle: {errs}", file=sys.stderr)
        return 1

    emitted_subs = sorted({d["subcode"] for d in fail_report.get("errors", []) if "subcode" in d})
    print(
        f"[PASS] rf-mcp Python schema oracle: clean=exit 0 (silent), "
        f"fail=exit 3 ({', '.join(emitted_subs)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
