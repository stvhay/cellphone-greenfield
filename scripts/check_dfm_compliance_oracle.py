#!/usr/bin/env python3
"""Cross-language oracle check: validate live dfm-compliance-mcp JSON outputs against
schemas/verifier-report.schema.json and CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "dfm-compliance-mcp"
EXAMPLES = REPO_ROOT / "examples"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402

EXPECTED_ERRORS = {
    "HDI_FAB_CAPABILITY",
    "PD_SINK_UNPROTECTED",
    "BATT_SAFETY_MISSING",
    "LOCKFILE_DRIFT",
}
EXPECTED_WARNINGS = {
    "PART_EOL_NRND",
    "SINGLE_SOURCE_CRITICAL",
}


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

    budget = json.loads((EXAMPLES / "phone-v1.budget.json").read_text(encoding="utf-8"))
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    mech = json.loads((EXAMPLES / "sample-mechanical-contract.json").read_text(encoding="utf-8"))
    part = json.loads((EXAMPLES / "sample-part-record.json").read_text(encoding="utf-8"))

    # 1. Clean baseline bundle -> exit 0 + silent-when-clean + schema valid
    clean_bundle = {
        "budget": budget,
        "intent": intent,
        "mechanical": mech,
        "part_records": [part],
    }
    clean_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(clean_bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if clean_proc.returncode != 0:
        print(
            f"ERROR: clean baseline exited {clean_proc.returncode}: {clean_proc.stdout} {clean_proc.stderr}",
            file=sys.stderr,
        )
        return 1
    clean_report = json.loads(clean_proc.stdout)
    errs = validate_schemas.validate_instance(clean_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if errs:
        print(f"ERROR: clean report failed oracle: {errs}", file=sys.stderr)
        return 1
    for omitted in ("tool", "errors", "warnings"):
        if omitted in clean_report:
            print(f"ERROR: clean report must omit `{omitted}` per silent-when-clean", file=sys.stderr)
            return 1

    # 2. Separate laser microvia vs mechanical annular-ring limit -> exit 0
    hdi_microvia_bundle = {
        "budget": budget,
        "intent": intent,
        "mechanical": mech,
        "part_records": [part],
        "pcb_metrics": {
            "min_annular_ring_mm": 0.10,
            "min_microvia_annular_ring_mm": 0.050,
        },
    }
    mv_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(hdi_microvia_bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if mv_proc.returncode != 0:
        print(
            f"ERROR: HDI microvia bundle exited {mv_proc.returncode}: {mv_proc.stdout} {mv_proc.stderr}",
            file=sys.stderr,
        )
        return 1
    mv_report = json.loads(mv_proc.stdout)
    mv_errs = validate_schemas.validate_instance(mv_report, schema, schema)
    mv_errs.extend(validate_schemas.check_report_subcodes(mv_report, subcodes))
    if mv_errs:
        print(f"ERROR: HDI microvia report failed oracle: {mv_errs}", file=sys.stderr)
        return 1

    # 3. Mutated failing bundle emitting all 6 subcodes (4 errors + 2 warnings) -> exit 3
    fail_budget = json.loads(json.dumps(budget))
    fail_budget["fab_profile"]["vendor_class"] = "standard_4l_6l"
    fail_budget["fab_profile"]["vippo_allowed"] = True

    fail_intent = json.loads(json.dumps(intent))
    fail_intent["battery_protection"]["usb_pd_ovp_clamp"] = False
    fail_intent["battery_protection"]["ovp"] = False

    fail_part = json.loads(json.dumps(part))
    fail_part["lifecycle"] = "eol"
    fail_part["offers"] = fail_part["offers"][:1]

    fail_bundle = {
        "budget": fail_budget,
        "intent": fail_intent,
        "mechanical": mech,
        "part_records": [fail_part],
        "lock_version": "0.1.0",
        "lock_status": "final",
        "lock_date": "2026-12-20",
        "lockfile": {
            "schema_version": "1.0",
            "tool": "dfm-compliance-mcp",
            "versions": {
                "0.1.0": {
                    "date": "2026-12-20",
                    "source_sha256": "0" * 64,
                    "assets_sha256": "1" * 64,
                }
            },
        },
    }

    fail_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(fail_bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if fail_proc.returncode != 3:
        print(
            f"ERROR: failing payload exited {fail_proc.returncode} (expected 3): {fail_proc.stdout}",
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
    if not EXPECTED_ERRORS.issubset(emitted_errors):
        print(
            f"ERROR: missing expected error subcodes: {sorted(EXPECTED_ERRORS - emitted_errors)}",
            file=sys.stderr,
        )
        return 1
    if not EXPECTED_WARNINGS.issubset(emitted_warnings):
        print(
            f"ERROR: missing expected warning subcodes: {sorted(EXPECTED_WARNINGS - emitted_warnings)}",
            file=sys.stderr,
        )
        return 1

    # 4. Manufacturing-bound export via CLI flags (--bom-rows, --cpl-rows, --fab-artifacts)
    with tempfile.TemporaryDirectory(prefix="dfm-oracle-bound-") as td:
        td_path = Path(td)
        bom_path = td_path / "bom-rows.json"
        cpl_path = td_path / "cpl-rows.json"
        art_path = td_path / "fab-artifacts.json"
        out_path = td_path / "dfm-bound.json"
        bom_path.write_text(
            json.dumps(
                [
                    {
                        "mpn": part["mpn"],
                        "manufacturer": part["manufacturer"],
                        "refdes_list": ["U3"],
                        "qty": 1,
                        "package": part["package"]["name"],
                        "lifecycle": part["lifecycle"],
                        "snapshot_sha256": part["provenance"]["snapshot_sha256"],
                    }
                ]
            ),
            encoding="utf-8",
        )
        cpl_path.write_text(
            json.dumps(
                [
                    {
                        "refdes": "U3",
                        "mpn": part["mpn"],
                        "mid_x_mm": 12.5,
                        "mid_y_mm": -6.25,
                        "rotation_deg": 90.0,
                        "side": "top",
                        "status": "generated_from_kicad_pcb",
                    }
                ]
            ),
            encoding="utf-8",
        )
        art_path.write_text(
            json.dumps(
                [
                    {
                        "kind": "gerber",
                        "filename": "gerbers/board-F_Cu.gtl",
                        "format": "RS-274X",
                        "status": "generated",
                        "sha256": "a" * 64,
                    },
                    {
                        "kind": "odbpp",
                        "filename": "board.odb.tgz",
                        "format": "ODB++",
                        "status": "unavailable",
                        "sha256": "",
                    },
                ]
            ),
            encoding="utf-8",
        )
        exp_proc = subprocess.run(
            [
                str(BIN_PATH),
                "export",
                str(EXAMPLES / "phone-v1.budget.json"),
                "--intent",
                str(EXAMPLES / "sample-electrical-intent.json"),
                "--mech",
                str(EXAMPLES / "sample-mechanical-contract.json"),
                "--part",
                str(EXAMPLES / "sample-part-record.json"),
                "--bom-rows",
                str(bom_path),
                "--cpl-rows",
                str(cpl_path),
                "--fab-artifacts",
                str(art_path),
                "--lock-version",
                "0.2.0",
                "--lock-status",
                "final",
                "--lock-date",
                "2026-12-21",
                "--out",
                str(out_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if exp_proc.returncode != 0:
            print(
                f"ERROR: bound export failed ({exp_proc.returncode}): {exp_proc.stdout} {exp_proc.stderr}",
                file=sys.stderr,
            )
            return 1
        manifest_text = (td_path / "fab-bundle-manifest.json").read_text(encoding="utf-8")
        if "manifest_stub" in manifest_text or "stub_awaiting_kicad_pcb" in manifest_text:
            print("ERROR: bound fab-bundle-manifest.json contains stub markers", file=sys.stderr)
            return 1
        manifest = json.loads(manifest_text)
        odbpp = [a for a in manifest["artifacts"] if a["kind"] == "odbpp"]
        if len(odbpp) != 1 or odbpp[0]["status"] != "unavailable":
            print(f"ERROR: bound manifest missing odbpp unavailable entry: {odbpp}", file=sys.stderr)
            return 1
        if len(manifest["cpl"]) != 1 or manifest["cpl"][0]["mid_x_mm"] != 12.5:
            print(f"ERROR: bound manifest CPL mismatch: {manifest['cpl']}", file=sys.stderr)
            return 1

        # Verify tampering with CPL triggers LOCKFILE_DRIFT against finalized lockfile
        cpl_tampered = td_path / "cpl-tampered.json"
        cpl_tampered.write_text(
            json.dumps(
                [
                    {
                        "refdes": "U3",
                        "mpn": "TAMPERED-MPN",
                        "mid_x_mm": 12.5,
                        "mid_y_mm": -6.25,
                        "rotation_deg": 90.0,
                        "side": "top",
                        "status": "generated_from_kicad_pcb",
                    }
                ]
            ),
            encoding="utf-8",
        )
        drift_proc = subprocess.run(
            [
                str(BIN_PATH),
                "eval",
                str(EXAMPLES / "phone-v1.budget.json"),
                "--intent",
                str(EXAMPLES / "sample-electrical-intent.json"),
                "--mech",
                str(EXAMPLES / "sample-mechanical-contract.json"),
                "--part",
                str(EXAMPLES / "sample-part-record.json"),
                "--bom-rows",
                str(bom_path),
                "--cpl-rows",
                str(cpl_tampered),
                "--fab-artifacts",
                str(art_path),
                "--lockfile",
                str(td_path / "dfm-bound.json.sculta-lock.json"),
                "--lock-version",
                "0.2.0",
                "--lock-status",
                "final",
                "--lock-date",
                "2026-12-21",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if drift_proc.returncode != 3:
            print(
                f"ERROR: tampered CPL exited {drift_proc.returncode} (expected 3): {drift_proc.stdout}",
                file=sys.stderr,
            )
            return 1
        drift_rep = json.loads(drift_proc.stdout)
        if not any(d.get("subcode") == "LOCKFILE_DRIFT" for d in drift_rep.get("errors", [])):
            print(f"ERROR: tampered CPL did not emit LOCKFILE_DRIFT: {drift_rep}", file=sys.stderr)
            return 1

    print(
        f"[PASS] dfm-compliance-mcp Python schema oracle: clean=exit 0 (silent), "
        f"bound_export=ok (0 stubs, odbpp=unavailable, cpl_drift=LOCKFILE_DRIFT), "
        f"fail=exit 3 (errors={', '.join(sorted(emitted_errors))}; "
        f"warnings={', '.join(sorted(emitted_warnings))})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
