#!/usr/bin/env python3
"""Validate designs/phase4a-carrier/ contracts, SHA links, and phone-orch 6/6 gate."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
SCHEMAS_DIR = REPO_ROOT / "schemas"
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "phone-orch"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_schema(name: str) -> dict:
    return json.loads((SCHEMAS_DIR / name).read_text(encoding="utf-8"))


def main() -> int:
    errors: list[str] = []

    budget_path = BUNDLE_DIR / "phone-budget.json"
    mech_path = BUNDLE_DIR / "mechanical-contract.json"
    intent_path = BUNDLE_DIR / "electrical-intent.json"
    part_paths = sorted((BUNDLE_DIR / "parts").glob("*.part-record.json"))
    truth_paths = sorted((BUNDLE_DIR / "truths").glob("*.component-truth.json"))

    if not part_paths or not truth_paths:
        print("ERROR: missing Phase 4a parts/ or truths/ JSON files", file=sys.stderr)
        return 1

    budget_schema = load_schema("phone-budget.schema.json")
    mech_schema = load_schema("mechanical-contract.schema.json")
    intent_schema = load_schema("electrical-intent.schema.json")
    part_schema = load_schema("part-record.schema.json")
    truth_schema = load_schema("component-truth.schema.json")
    report_schema = load_schema("verifier-report.schema.json")

    budget = json.loads(budget_path.read_text(encoding="utf-8"))
    mech = json.loads(mech_path.read_text(encoding="utf-8"))
    intent = json.loads(intent_path.read_text(encoding="utf-8"))

    for label, obj, schema in (
        ("phone-budget.json", budget, budget_schema),
        ("mechanical-contract.json", mech, mech_schema),
        ("electrical-intent.json", intent, intent_schema),
    ):
        for err in validate_schemas.validate_instance(obj, schema, schema):
            errors.append(f"{label}: {err}")

    part_sha_by_mpn: dict[str, str] = {}
    for p in part_paths:
        rec = json.loads(p.read_text(encoding="utf-8"))
        for err in validate_schemas.validate_instance(rec, part_schema, part_schema):
            errors.append(f"parts/{p.name}: {err}")
        part_sha_by_mpn[rec["mpn"]] = file_sha256(p)

    truth_sha_by_mpn: dict[str, str] = {}
    for t in truth_paths:
        rec = json.loads(t.read_text(encoding="utf-8"))
        for err in validate_schemas.validate_instance(rec, truth_schema, truth_schema):
            errors.append(f"truths/{t.name}: {err}")
        for err in validate_schemas.check_component_truth_invariants(rec):
            errors.append(f"truths/{t.name}: {err}")
        mpn = rec["mpn"]
        truth_sha_by_mpn[mpn] = file_sha256(t)
        linked = rec.get("part_record_sha256")
        if linked is not None:
            expected = part_sha_by_mpn.get(mpn)
            if expected is None:
                errors.append(f"truths/{t.name}: no PartRecord found for MPN {mpn}")
            elif linked != expected:
                errors.append(
                    f"truths/{t.name}: part_record_sha256 {linked} != actual {expected}"
                )

    for inst in intent.get("instances", []):
        linked_t = inst.get("truth_sha256")
        if linked_t is not None:
            expected_t = truth_sha_by_mpn.get(inst["mpn"])
            if expected_t is None:
                errors.append(
                    f"electrical-intent.json: instance {inst['refdes']} ({inst['mpn']}) has truth_sha256 but no ComponentTruth file"
                )
            elif linked_t != expected_t:
                errors.append(
                    f"electrical-intent.json: instance {inst['refdes']} ({inst['mpn']}) truth_sha256 {linked_t} != actual {expected_t}"
                )

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Phase 4a contracts & SHA links valid "
        f"(budget+mech+intent, {len(part_paths)} PartRecords, {len(truth_paths)} ComponentTruths)"
    )

    if not BIN_PATH.is_file():
        print(f"ERROR: missing binary {BIN_PATH}; run make test-tools first", file=sys.stderr)
        return 1

    cmd = [
        str(BIN_PATH),
        "eval",
        str(budget_path),
        "--intent",
        str(intent_path),
        "--mech",
        str(mech_path),
        "--json",
    ]
    for t in truth_paths:
        cmd.extend(["--truth", str(t)])
    for p in part_paths:
        cmd.extend(["--part", str(p)])

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        print(
            f"ERROR: phone-orch exited {proc.returncode} on Phase 4a bundle:\n"
            f"stdout={proc.stdout}\nstderr={proc.stderr}",
            file=sys.stderr,
        )
        return 1

    report = json.loads(proc.stdout)
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    rep_errs = sub_errs + validate_schemas.validate_instance(report, report_schema, report_schema)
    rep_errs.extend(validate_schemas.check_report_subcodes(report, subcodes))
    if rep_errs:
        for e in rep_errs:
            print(f"ERROR: phone-orch report invalid: {e}", file=sys.stderr)
        return 1

    if report.get("ok") is not True or report.get("summary", {}).get("errors") != 0:
        print(f"ERROR: expected ok=true and 0 errors, got {report}", file=sys.stderr)
        return 1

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
    got_verifiers = sorted(report.get("facts", {}).get("verifiers_run", []))
    if got_verifiers != expected_verifiers:
        print(
            f"ERROR: expected all 6 native verifiers {expected_verifiers}, got {got_verifiers}",
            file=sys.stderr,
        )
        return 1

    warnings = report.get("warnings", [])
    warn_targets = {w.get("target") for w in warnings}
    warn_subs = {w.get("subcode") for w in warnings}
    required_disclosures = {
        "RK3588S:rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin",
        "RK3588S:mali_csffw.bin",
        "EG25GGB-MINIPCIE:eg25g_mdm9207_modem_fw",
    }
    missing_disc = required_disclosures - warn_targets
    if missing_disc:
        print(
            f"ERROR: missing expected honest ADR blob disclosure warnings: {sorted(missing_disc)}; "
            f"got targets={sorted(str(t) for t in warn_targets)}",
            file=sys.stderr,
        )
        return 1
    if "SINGLE_SOURCE_CRITICAL" not in warn_subs:
        print(
            f"ERROR: expected honest SINGLE_SOURCE_CRITICAL L2 warnings, got subcodes={sorted(str(s) for s in warn_subs)}",
            file=sys.stderr,
        )
        return 1

    bom_est = report.get("metrics", {}).get("bom_est_usd")
    print(
        f"[PASS] Phase 4a phone-orch gate: exit 0, 0 errors, {len(warnings)} honest L2 warnings "
        f"(6/6 native verifiers, core BOM est=${bom_est})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
