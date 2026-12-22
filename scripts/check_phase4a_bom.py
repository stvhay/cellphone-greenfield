#!/usr/bin/env python3
"""CI-safe pure-stdlib validator for Phase 4a Rev A.1 BOM, lockfile, rev-a-release truths, and FU-009 guard.

Zero external packages and zero `epf` runtime dependency in CI.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
BOM_YAML = CARRIER_DIR / "bom.yaml"
CONSTRAINTS_YAML = CARRIER_DIR / "constraints.yaml"
BOM_LOCK = CARRIER_DIR / "bom.lock.json"
RK3588S_PART = CARRIER_DIR / "parts" / "rk3588s.part-record.json"
REV_A_RELEASE_DIR = CARRIER_DIR / "rev-a-release"
REV_A_MANIFEST = REV_A_RELEASE_DIR / "datasheet-manifest.json"
REV_A_PARTS_DIR = REV_A_RELEASE_DIR / "parts"
REV_A_TRUTHS_DIR = REV_A_RELEASE_DIR / "truths"

FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\")
FORBIDDEN_BUS_FLAGS = frozenset({"I2C_ADDRESS_COLLISION", "IO_VOLTAGE_DOMAIN_MISMATCH"})
EXPECTED_MIN_LINES = 80
EXPECTED_MIN_PLACEMENTS = 213
FORBIDDEN_LINE_IDS = frozenset({"J5,J6,J7"})
EXPECTED_CORE_LINE_IDS = frozenset(
    {
        "U1",
        "U2",
        "U3",
        "U4",
        "U5",
        "U6",
        "U7",
        "U8",
        "U9",
        "U29",
        "U36",
        "U37",
        "U38,U39",
        "U40",
        "U10",
        "U11,U20",
        "U12,U19",
        "U13,U14,U15,U17,U41",
        "U16",
        "U32,U35",
        "U33,U34",
        "U18,U42",
        "D1,D2,D3,D4",
        "U21,U22",
        "U23",
        "U24",
        "U25",
        "U26",
        "U27",
        "U28",
        "U30",
        "U31",
        "RS1,RS2,RS3,RS4",
        "L1",
        "L2",
        "L3",
        "L4",
        "Y1",
        "Y2",
        "J1",
        "J2",
        "J3",
        "J4",
        "J10,J11,J9",
        "SW1,SW2,SW3,SW4,SW5",
        "SW6,SW7",
        "J8",
        "J12",
    }
)
EXPECTED_KEY_PASSIVE_LINES: dict[str, tuple[str, str]] = {
    "R1": ("RE0402BRE07301KL", "C2936623"),
    "R2": ("RT0402BRD0747KL", "C728561"),
    "R3": ("RC0402FR-0749K9L", "C137969"),
    "R6,R9": ("0402WGF2002TCE", "C25765"),
    "R7": ("RT0402BRD07130KL", "C852515"),
    "R8": ("RT0402BRD0718KL", "C852579"),
    "R31": ("0402WGF4643TCE", "C25789"),
    "R32,R34": ("0402WGF1003TCE", "C25741"),
    "R33": ("RC0402FR-07140KL", "C114151"),
    "R35": ("FRC0402F5231TS", "C2933105"),
    "R36": ("FRC0402F3012TS", "C2998131"),
    "R37": ("0402WGF1200TCE", "C25079"),
    "R38,R39,R40,R41": ("RC0402FR-07240RL", "C114755"),
    "R42,R43,R44,R45,R46,R47": ("0402WGF2201TCE", "C25879"),
    "R48,R49": ("0402WGF4701TCE", "C25900"),
    "R50": ("RC0402FR-0745K3L", "C137977"),
    "C1": ("CL10B474KA8NNNC", "C1623"),
    "C2,C3": ("CL21A226MAQNNNE", "C45783"),
    "C5,C6": ("GRM1555C1H102JA01D", "C76947"),
    "C7": ("CL10A225KO8NNNC", "C23630"),
    "C70": ("CL10A475KO8NNNC", "C19666"),
    "C71": ("CC0402KRX7R9BB473", "C272875"),
    "C72": ("CL10A106MA8NRNC", "C96446"),
    "L3": ("DFE201612E-2R2M=P2", "C337893"),
    "L4": ("FXL0420-1R0-M", "C167203"),
    "C10,C8,C9": ("CL21A476MQYNNNE", "C16780"),
    "C11": ("RVT1A471M0607", "C335982"),
    "C12,C13": ("0402CG180J500NT", "C1549"),
    "C14,C15": ("0402CG220J500NT", "C1555"),
    "C64,C65,C66,C67": ("CL05A105KA5NQNC", "C52923"),
}
EXPECTED_REV_A_RELEASE_SLUGS = frozenset(
    {
        "tps22975dsgr",
        "h9hcnnncpmmlxr-nee",
        "femdnn064g-c9a61",
        "w25q256jweiq",
        "lbee5hy1mw-230",
        "max-m10s-00b",
        "ina232biddfr",
        "tps63802dlar",
        "txu0204pwr",
        "tmux1574pwr",
        "tps3808g01dbvr",
        "tps3808g18dbvr",
        "sn74aup2g14dckr",
        "ts3dv642a0ruar",
    }
)


def check_no_private_paths(path: Path, errors: list[str]) -> str | None:
    if not path.is_file():
        errors.append(f"missing required file: {path.relative_to(REPO_ROOT)}")
        return None
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        errors.append(f"empty file: {path.relative_to(REPO_ROOT)}")
        return None
    for tok in FORBIDDEN_PATH_TOKENS:
        if tok in text:
            errors.append(f"private path token {tok!r} leaked into {path.relative_to(REPO_ROOT)}")
    return text


def check_rev_a_release(errors: list[str]) -> None:
    manifest_raw = check_no_private_paths(REV_A_MANIFEST, errors)
    if manifest_raw is None:
        return
    manifest: dict[str, Any] = json.loads(manifest_raw)
    manifest_shas = {
        str(doc.get("mpn")): str(doc.get("sha256"))
        for doc in manifest.get("documents", [])
        if isinstance(doc, dict)
    }

    for slug in sorted(EXPECTED_REV_A_RELEASE_SLUGS):
        part_path = REV_A_PARTS_DIR / f"{slug}.part-record.json"
        truth_path = REV_A_TRUTHS_DIR / f"{slug}.component-truth.json"
        part_raw = check_no_private_paths(part_path, errors)
        truth_raw = check_no_private_paths(truth_path, errors)
        if part_raw is None or truth_raw is None:
            continue
        part_sha = hashlib.sha256(part_path.read_bytes()).hexdigest()
        part_obj = json.loads(part_raw)
        truth_obj = json.loads(truth_raw)
        if truth_obj.get("mpn") != part_obj.get("mpn"):
            errors.append(f"rev-a-release MPN mismatch for {slug}: {truth_obj.get('mpn')!r} vs {part_obj.get('mpn')!r}")
        if truth_obj.get("part_record_sha256") != part_sha:
            errors.append(
                f"rev-a-release/{slug}: part_record_sha256 {truth_obj.get('part_record_sha256')!r} "
                f"!= actual file sha256 {part_sha!r}"
            )
        mpn = str(truth_obj.get("mpn"))
        expected_pdf_sha = manifest_shas.get(mpn)
        if not expected_pdf_sha:
            errors.append(f"rev-a-release datasheet-manifest.json missing document for {mpn}")
        else:
            prov_sha = truth_obj.get("provenance", {}).get("datasheet_sha256")
            if prov_sha != expected_pdf_sha:
                errors.append(f"rev-a-release/{slug}: provenance.datasheet_sha256 != manifest sha256")
            for pin in truth_obj.get("pins", []):
                if pin.get("provenance", {}).get("source_sha256") != expected_pdf_sha:
                    errors.append(
                        f"rev-a-release/{slug} pin {pin.get('pin_id')}: source_sha256 != manifest sha256"
                    )
        if slug == "lbee5hy1mw-230":
            blobs = truth_obj.get("openness", {}).get("blobs", [])
            if not any(b.get("name") == "brcmfmac43455-sdio.bin" and b.get("severity") == "B2" for b in blobs):
                errors.append("rev-a-release/lbee5hy1mw-230 missing explicit B2 blob entry for brcmfmac43455-sdio.bin")


def main() -> int:
    errors: list[str] = []

    check_no_private_paths(BOM_YAML, errors)
    check_no_private_paths(CONSTRAINTS_YAML, errors)
    lock_raw = check_no_private_paths(BOM_LOCK, errors)

    if lock_raw is not None:
        lock: dict[str, Any] = json.loads(lock_raw)
        if lock.get("schema_version") != "epf.bom.lock.v1":
            errors.append(f"bom.lock.json unexpected schema_version: {lock.get('schema_version')!r}")
        if lock.get("revision") != "rev-a.2":
            errors.append(f"bom.lock.json expected revision 'rev-a.2', got {lock.get('revision')!r}")
        qtys = lock.get("build_quantities")
        if qtys != [5, 100]:
            errors.append(f"bom.lock.json expected build_quantities [5, 100], got {qtys!r}")
        lines = lock.get("lines")
        if not isinstance(lines, list) or len(lines) < EXPECTED_MIN_LINES:
            errors.append(
                f"bom.lock.json expected >= {EXPECTED_MIN_LINES} lines, got {len(lines) if isinstance(lines, list) else type(lines).__name__}"
            )
        else:
            by_id = {ln.get("line_id"): ln for ln in lines if isinstance(ln, dict)}
            line_ids = set(by_id)
            total_parts = sum(int(ln.get("qty_per_board", 0)) for ln in lines if isinstance(ln, dict))
            if total_parts < EXPECTED_MIN_PLACEMENTS:
                errors.append(
                    f"bom.lock.json expected >= {EXPECTED_MIN_PLACEMENTS} placements, got {total_parts}"
                )
            missing_ids = sorted(EXPECTED_CORE_LINE_IDS - line_ids)
            if missing_ids:
                errors.append(f"bom.lock.json missing expected BOM lines: {missing_ids}")
            forbidden_ids = sorted(FORBIDDEN_LINE_IDS & line_ids)
            if forbidden_ids:
                errors.append(f"bom.lock.json contains colliding/forbidden line IDs: {forbidden_ids}")

            # Verify key Rev A.1 passive lines & SKUs
            for lid, (exp_mpn, exp_sku) in sorted(EXPECTED_KEY_PASSIVE_LINES.items()):
                ln = by_id.get(lid)
                if ln is None:
                    errors.append(f"bom.lock.json missing required Rev A.1 passive line {lid!r}")
                    continue
                if ln.get("mpn") != exp_mpn:
                    errors.append(f"bom.lock.json line {lid!r} expected MPN {exp_mpn!r}, got {ln.get('mpn')!r}")
                alloc5 = (ln.get("tier_allocations") or {}).get("5") or {}
                if alloc5.get("distributor_sku") != exp_sku:
                    errors.append(
                        f"bom.lock.json line {lid!r} expected SKU {exp_sku!r}, got {alloc5.get('distributor_sku')!r}"
                    )

            # Verify unique RefDes across entire BOM and full R1..R49, C1..C69, U39/U40/U41/J12 presence
            all_refdes: list[str] = []
            for ln in lines:
                if isinstance(ln, dict):
                    all_refdes.extend(str(r) for r in (ln.get("refdes") or []))
            if len(all_refdes) != len(set(all_refdes)):
                dups = sorted({r for r in all_refdes if all_refdes.count(r) > 1})
                errors.append(f"bom.lock.json duplicate RefDes found: {dups}")
            ref_set = set(all_refdes)
            for req_ref in ("U39", "U40", "U41", "U42", "D3", "D4", "SW6", "SW7", "J12", "L3", "L4", "C70", "C71", "C72"):
                if req_ref not in ref_set:
                    errors.append(f"bom.lock.json missing Rev A.2 RefDes {req_ref!r}")
            missing_r = [f"R{i}" for i in range(1, 54) if f"R{i}" not in ref_set]
            missing_c = [f"C{i}" for i in range(1, 73) if f"C{i}" not in ref_set]
            if missing_r:
                errors.append(f"bom.lock.json missing resistor RefDes: {missing_r}")
            if missing_c:
                errors.append(f"bom.lock.json missing capacitor RefDes: {missing_c}")

            unpriced_5 = [
                ln.get("line_id")
                for ln in lines
                if isinstance(ln, dict) and "5" in (ln.get("unpriced_tiers") or [])
            ]
            if unpriced_5:
                errors.append(f"bom.lock.json has unpriced qty=5 lines: {unpriced_5}")
            bus_issues = [
                (ln.get("line_id"), flag)
                for ln in lines
                if isinstance(ln, dict)
                for flag in (ln.get("risk_flags") or [])
                if flag in FORBIDDEN_BUS_FLAGS
            ]
            if bus_issues:
                errors.append(f"bom.lock.json has forbidden bus risk flags: {bus_issues}")

    # FU-009 hardware safety guard: RK3588S2 is NOT drop-in pin-compatible with RK3588S
    if not RK3588S_PART.is_file():
        errors.append("missing designs/phase4a-carrier/parts/rk3588s.part-record.json")
    else:
        rk_rec = json.loads(RK3588S_PART.read_text(encoding="utf-8"))
        for alt in rk_rec.get("pin_compatible_alternates", []):
            if str(alt.get("mpn", "")).upper().startswith("RK3588S2"):
                errors.append(
                    "FU-009 violation: RK3588S2 must NOT appear in RK3588S pin_compatible_alternates "
                    "(AN37/AN38 VSS vs MIPI_CSI0_CLK1P/N short hazard)"
                )

    check_rev_a_release(errors)

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    lock = json.loads(lock_raw or "{}")
    n_lines = len(lock.get("lines", []))
    n_parts = sum(int(ln.get("qty_per_board", 0)) for ln in lock.get("lines", []))
    amort_5 = lock.get("tier_totals_amortized", {}).get("5")
    amort_100 = lock.get("tier_totals_amortized", {}).get("100")
    print(
        f"[PASS] Phase 4a Rev A.2 BOM, lockfile & 14 rev-a-release truths valid "
        f"(epf.bom.lock.v1, {n_lines} lines / {n_parts} placements, 0 unpriced @qty=5, "
        f"0 bus collisions, FU-009 RK3588S2 guard clean, amort @5=${amort_5}, @100(partial)=${amort_100})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
