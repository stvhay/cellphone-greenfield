#!/usr/bin/env python3
"""Cross-language oracle check: validate live ee-verify-mcp JSON outputs against
schemas/verifier-report.schema.json and CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "ee-verify-mcp"
EXAMPLES = REPO_ROOT / "examples"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

EXPECTED_SUBCODES = {
    "RAIL_OVERCURRENT",
    "RAIL_SEQ_CYCLE",
    "RAIL_SEQ_ORDER_VIOLATION",
    "RAIL_VOLTAGE_MISMATCH",
    "BATT_SAFETY_MISSING",
    "PD_SINK_UNPROTECTED",
    "IR_DROP_EXCEEDED",
    "PDN_IMPEDANCE_EXCEEDED",
    "SPICE_INSTABILITY",
    "SPICE_RIPPLE_EXCEEDED",
}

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

    # 1. Clean baseline payload -> exit 0 + silent-clean + schema valid
    clean_proc = subprocess.run(
        [
            str(BIN_PATH),
            "eval",
            str(EXAMPLES / "sample-electrical-intent.json"),
            "--truth",
            str(EXAMPLES / "sample-component-truth.json"),
            "--budget",
            str(EXAMPLES / "phone-v1.budget.json"),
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
    errs = validate_schemas.validate_instance(clean_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if errs:
        print(f"ERROR: clean report failed oracle: {errs}", file=sys.stderr)
        return 1
    if "errors" in clean_report or "warnings" in clean_report or "tool" in clean_report:
        print(f"ERROR: clean report violated silent-when-clean rule: {clean_report}", file=sys.stderr)
        return 1

    # 2. Mutated bundle triggering ALL 10 §4.2 subcodes -> exit 3 + schema valid
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    truth = json.loads((EXAMPLES / "sample-component-truth.json").read_text(encoding="utf-8"))
    budget = json.loads((EXAMPLES / "phone-v1.budget.json").read_text(encoding="utf-8"))

    # RAIL_OVERCURRENT + RAIL_VOLTAGE_MISMATCH on 1V8_AON
    intent["power_rails"][0]["load_ma_burst"] = 580.0
    intent["power_rails"][0]["v_nom_v"] = 2.05

    # RAIL_SEQ_CYCLE + RAIL_SEQ_ORDER_VIOLATION
    intent["sequencing_edges"][0]["delay_ms"] = 0.5
    intent["sequencing_edges"].append(
        {
            "from_rail": "VBAT_BB",
            "to_rail": "1V8_AON",
            "mechanism": "ec_gpio",
            "delay_ms": 1.0,
        }
    )

    # BATT_SAFETY_MISSING + PD_SINK_UNPROTECTED
    intent["battery_protection"]["ntc_jeita"] = False
    intent["battery_protection"]["usb_pd_ovp_clamp"] = False

    # IR_DROP_EXCEEDED + PDN_IMPEDANCE_EXCEEDED + SPICE_INSTABILITY + SPICE_RIPPLE_EXCEEDED
    sim_results = {
        "solver": "ngspice",
        "host": "solver-host",
        "image": "cellphone-solvers:v0.1.0",
        "elapsed_ms": 250,
        "rails": [
            {
                "rail_id": "VDD_SOC",
                "v_avg_v": 0.946,
                "ripple_mvpp": 28.5,
                "phase_margin_deg": 28.0,
                "crossover_khz": 210.0,
                "z_peak_mohm": 15.4,
                "z_peak_khz": 420.0,
                "ir_drop_pct": 5.1,
            }
        ],
    }

    bundle = {
        "intent": intent,
        "truths": [truth],
        "budget": budget,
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
        print(f"ERROR: failing payload exited {fail_proc.returncode} (expected 3)", file=sys.stderr)
        return 1
    fail_report = json.loads(fail_proc.stdout)
    errs = validate_schemas.validate_instance(fail_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(fail_report, subcodes))
    if errs:
        print(f"ERROR: failing report failed oracle: {errs}", file=sys.stderr)
        return 1

    emitted_subs = {d["subcode"] for d in fail_report.get("errors", []) if "subcode" in d}
    missing = sorted(EXPECTED_SUBCODES - emitted_subs)
    if missing:
        print(f"ERROR: missing expected §4.2 subcodes: {missing}", file=sys.stderr)
        return 1

    print(
        f"[PASS] ee-verify-mcp Python schema oracle: clean=exit 0 (silent), "
        f"fail=exit 3 ({len(emitted_subs)}/10: {', '.join(sorted(emitted_subs))})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
