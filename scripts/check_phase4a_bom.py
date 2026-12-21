#!/usr/bin/env python3
"""CI-safe pure-stdlib validator for Phase 4a Slice 4a-2 BOM, lockfile, and FU-009 guard.

Zero external packages and zero `epf` runtime dependency in CI.
"""

from __future__ import annotations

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

FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\")
FORBIDDEN_BUS_FLAGS = frozenset({"I2C_ADDRESS_COLLISION", "IO_VOLTAGE_DOMAIN_MISMATCH"})
EXPECTED_MIN_LINES = 44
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
        "U38",
        "U10",
        "U11,U20",
        "U12,U19",
        "U13,U14,U15,U17",
        "U16",
        "U32,U35",
        "U33,U34",
        "U18",
        "D1,D2",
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
        "Y1",
        "Y2",
        "J1",
        "J2",
        "J3",
        "J4",
        "J10,J11,J9",
        "SW1,SW2,SW3,SW4,SW5",
        "J8",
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


def main() -> int:
    errors: list[str] = []

    check_no_private_paths(BOM_YAML, errors)
    check_no_private_paths(CONSTRAINTS_YAML, errors)
    lock_raw = check_no_private_paths(BOM_LOCK, errors)

    if lock_raw is not None:
        lock: dict[str, Any] = json.loads(lock_raw)
        if lock.get("schema_version") != "epf.bom.lock.v1":
            errors.append(f"bom.lock.json unexpected schema_version: {lock.get('schema_version')!r}")
        qtys = lock.get("build_quantities")
        if qtys != [5, 100]:
            errors.append(f"bom.lock.json expected build_quantities [5, 100], got {qtys!r}")
        lines = lock.get("lines")
        if not isinstance(lines, list) or len(lines) < EXPECTED_MIN_LINES:
            errors.append(
                f"bom.lock.json expected >= {EXPECTED_MIN_LINES} lines, got {len(lines) if isinstance(lines, list) else type(lines).__name__}"
            )
        else:
            line_ids = {ln.get("line_id") for ln in lines if isinstance(ln, dict)}
            missing_ids = sorted(EXPECTED_CORE_LINE_IDS - line_ids)
            if missing_ids:
                errors.append(f"bom.lock.json missing expected BOM lines: {missing_ids}")
            forbidden_ids = sorted(FORBIDDEN_LINE_IDS & line_ids)
            if forbidden_ids:
                errors.append(f"bom.lock.json contains colliding/forbidden line IDs: {forbidden_ids}")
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
        f"[PASS] Phase 4a Slice 4a-2 BOM & lockfile valid "
        f"(epf.bom.lock.v1, {n_lines} lines / {n_parts} placements, 0 unpriced @qty=5, "
        f"0 bus collisions, FU-009 RK3588S2 guard clean, amort @5=${amort_5}, @100(partial)=${amort_100})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
