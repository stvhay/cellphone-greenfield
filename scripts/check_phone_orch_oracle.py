#!/usr/bin/env python3
"""Cross-language oracle check: validate live phone-orch JSON outputs and MCP
tools/list token budget against schemas/verifier-report.schema.json and
CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "phone-orch"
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

    # 1. Clean baseline payload via CLI flags -> exit 0, silent-clean, all 6 native verifiers run
    clean_proc = subprocess.run(
        [
            str(BIN_PATH),
            "eval",
            str(EXAMPLES / "phone-v1.budget.json"),
            "--intent",
            str(EXAMPLES / "sample-electrical-intent.json"),
            "--mech",
            str(EXAMPLES / "sample-mechanical-contract.json"),
            "--truth",
            str(EXAMPLES / "sample-component-truth.json"),
            "--part",
            str(EXAMPLES / "sample-part-record.json"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if clean_proc.returncode != 0:
        print(
            f"ERROR: clean baseline exited {clean_proc.returncode}: "
            f"stdout={clean_proc.stdout} stderr={clean_proc.stderr}",
            file=sys.stderr,
        )
        return 1
    clean_report = json.loads(clean_proc.stdout)
    errs = validate_schemas.validate_instance(clean_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if errs:
        print(f"ERROR: clean report failed oracle: {errs}", file=sys.stderr)
        return 1
    if "tool" in clean_report or "errors" in clean_report or "warnings" in clean_report:
        print(f"ERROR: clean report violated silent-when-clean rule: {clean_report}", file=sys.stderr)
        return 1
    verifiers_run = sorted(clean_report.get("facts", {}).get("verifiers_run", []))
    expected_verifiers = sorted(
        [
            "dfm-compliance-mcp",
            "ee-verify-mcp",
            "fw-hil-mcp",
            "rf-mcp",
            "sec-arch-mcp",
            "thermal-mec-mcp",
        ]
    )
    if verifiers_run != expected_verifiers:
        print(f"ERROR: expected all 6 native verifiers {expected_verifiers}, got {verifiers_run}", file=sys.stderr)
        return 1

    # 2. Export lockfile, then construct a multi-domain failing bundle -> exit 3
    with tempfile.TemporaryDirectory(prefix="phone-orch-oracle-") as tmpdir:
        out_path = Path(tmpdir) / "baseline-report.json"
        exp_proc = subprocess.run(
            [
                str(BIN_PATH),
                "export",
                str(EXAMPLES / "phone-v1.budget.json"),
                "--intent",
                str(EXAMPLES / "sample-electrical-intent.json"),
                "--mech",
                str(EXAMPLES / "sample-mechanical-contract.json"),
                "--truth",
                str(EXAMPLES / "sample-component-truth.json"),
                "--part",
                str(EXAMPLES / "sample-part-record.json"),
                "--lock-status",
                "final",
                "--lock-date",
                "2026-12-20",
                "--out",
                str(out_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if exp_proc.returncode != 0:
            print(f"ERROR: export failed ({exp_proc.returncode}): {exp_proc.stderr}", file=sys.stderr)
            return 1
        lockfile = json.loads(Path(f"{out_path}.sculta-lock.json").read_text(encoding="utf-8"))

    budget = json.loads((EXAMPLES / "phone-v1.budget.json").read_text(encoding="utf-8"))
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    mech = json.loads((EXAMPLES / "sample-mechanical-contract.json").read_text(encoding="utf-8"))
    truth = json.loads((EXAMPLES / "sample-component-truth.json").read_text(encoding="utf-8"))

    # Inject master budget overflow + sec-arch + ee-verify + dfm-compliance + lockfile drift
    budget["envelope"]["z_max_mm"] = 8.0
    budget["mass_budget"]["max_g"] = 100.0
    budget["fab_profile"]["vendor_class"] = "unknown_fab_rulepack"
    intent["rot_boot_chain"]["debug_fuse_locked"] = False
    intent["battery_protection"]["usb_pd_ovp_clamp"] = False

    failing_bundle = {
        "budget": budget,
        "intent": intent,
        "mechanical": mech,
        "truths": [truth],
        "lockfile": lockfile,
        "lock_date": "2026-12-20",
    }
    fail_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(failing_bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if fail_proc.returncode != 3:
        print(
            f"ERROR: failing bundle exited {fail_proc.returncode} (expected 3): "
            f"stdout={fail_proc.stdout} stderr={fail_proc.stderr}",
            file=sys.stderr,
        )
        return 1
    fail_report = json.loads(fail_proc.stdout)
    errs = validate_schemas.validate_instance(fail_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(fail_report, subcodes))
    if errs:
        print(f"ERROR: failing report failed oracle: {errs}", file=sys.stderr)
        return 1

    emitted_subs = sorted({d["subcode"] for d in fail_report.get("errors", []) if "subcode" in d})
    required_subs = {
        "Z_STACKUP_OVERFLOW",
        "LOCKFILE_DRIFT",
        "DEBUG_PORT_UNFUSED",
        "HDI_FAB_CAPABILITY",
    }
    missing = required_subs - set(emitted_subs)
    if missing:
        print(f"ERROR: failing report missing expected subcodes {sorted(missing)}; got {emitted_subs}", file=sys.stderr)
        return 1

    # 3. Check MCP tools/list char/token count
    mcp_reqs = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]
    ) + "\n"
    mcp_proc = subprocess.run(
        [str(BIN_PATH), "mcp", "--stdio"],
        input=mcp_reqs,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if mcp_proc.returncode != 0:
        print(f"ERROR: mcp stdio exited {mcp_proc.returncode}: {mcp_proc.stderr}", file=sys.stderr)
        return 1
    lines = [ln for ln in mcp_proc.stdout.splitlines() if ln.strip()]
    tools_payload = json.loads(lines[1])["result"]["tools"]
    tools_serialized = json.dumps(tools_payload, separators=(",", ":"))
    est_tokens = (len(tools_serialized) + 2) // 3
    if est_tokens > 1000:
        print(f"ERROR: MCP tools/list est tokens {est_tokens} > 1000", file=sys.stderr)
        return 1

    print(
        f"[PASS] phone-orch Python schema oracle: clean=exit 0 (silent, 6/6 native verifiers), "
        f"fail=exit 3 ({', '.join(emitted_subs)}), "
        f"mcp_tools_chars={len(tools_serialized)} (~{est_tokens} tokens)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
