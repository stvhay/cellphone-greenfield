#!/usr/bin/env python3
"""Cross-language oracle check: validate live fw-hil-mcp JSON outputs against
schemas/verifier-report.schema.json and CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "fw-hil-mcp"
EXAMPLES = REPO_ROOT / "examples"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"
EXPECTED_SUBCODES = {
    "PINMUX_CONFLICT",
    "IO_BANK_VOLTAGE_CONFLICT",
    "BUS_ADDR_COLLISION",
    "DTS_NETLIST_DRIFT",
    "PRE_SILICON_BOOT_FAIL",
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
        print(f"ERROR: clean report violated silent-when-clean invariant: {clean_report}", file=sys.stderr)
        return 1

    # 2. Mutated bundle triggering ALL 5 §4.7 subcodes -> exit 3 + schema valid
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    truth = json.loads((EXAMPLES / "sample-component-truth.json").read_text(encoding="utf-8"))

    # PINMUX_CONFLICT (duplicate PAD_SPI0_SCK) + IO_BANK_VOLTAGE_CONFLICT (3.3 V on 1V8_AON)
    # + BUS_ADDR_COLLISION (distinct peripheral ec.ctrl.U3 sharing i2c1 0x25)
    intent["pinmux_assignments"].append(
        {
            "pad_id": "PAD_SPI0_SCK",
            "peripheral": "ec.ctrl.U3",
            "signal": "EC_I2C_SDA",
            "bank_rail": "1V8_AON",
            "peer_io_v": 3.3,
            "mux_mode": "ALT1_I2C1",
            "bus_id": "i2c1",
            "i2c_addr_7bit": "0x25",
        }
    )

    bundle = {
        "intent": intent,
        "truths": [truth],
        "existing_dts": "/dts-v1/; / { model = \"drifted\"; };\n",
        "sim_results": {
            "solver": "dtc+qemu+renode",
            "host": "solver-host",
            "image": "cellphone-solvers:v0.1.0",
            "dtc_ok": True,
            "dtc_roundtrip_sha_ok": True,
            "qemu_boot_ok": False,
            "renode_ok": True,
        },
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
    missing = EXPECTED_SUBCODES - emitted_subs
    if missing:
        print(f"ERROR: missing expected subcodes: {sorted(missing)}", file=sys.stderr)
        return 1

    print(
        f"[PASS] fw-hil-mcp Python schema oracle: clean=exit 0 (silent), "
        f"fail=exit 3 ({', '.join(sorted(emitted_subs))})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
