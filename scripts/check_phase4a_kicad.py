#!/usr/bin/env python3
"""Hardened offline, self-test, and live remote validator for Phase 4a Rev A.2 KiCad 9 8L HDI carrier.

Default mode (CI-safe offline):
  1. Verifies pinned KiCad 9.0.9 container digest in solvers/KICAD_IMAGE_LOCK.json & scripts/run_remote_kicad.sh
  2. Verifies zero private path leaks (/Users/, /home/, file://, \\\\) and .gitignore ignoring out/
  3. Verifies full KiCad 9 ERC/DRC default severity baseline in .kicad_pro
     (power_pin_not_driven==error, track_dangling==warning, empty exclusions, unmodified 12x12 pin_map, 8L HDI rules)
  4. Verifies committed erc-report.json (0 errors, 0 unexpected warnings) and drc-report.json
     (0 errors, 0 unexpected warnings, 0 unconnected, 0 schematic parity)
  5. Verifies justified-only PWR_FLAG allowlist in .kicad_sch (zero PWR_FLAGs on directly-driven power_out rails)
  6. Verifies 213/213 BOM refdes parity in .kicad_sch & .kicad_pcb + 4 M3 holes + 8 Cu layers + 150x100 Edge.Cuts
  7. Verifies 100% pin-to-truth parity across all 28 ComponentTruth JSONs directly on embedded .kicad_pcb pads
     (zero power/GND swaps, SW1 2-state inverter polarity chain, PRELIMINARY_PINOUT_PENDING_FULL_BSDL disclosure)
  8. [R2-1] Verifies exact 1,253-ball U1 set equality vs rk3588s-ballmap-rev1.1.json (0 missing, 0 nonexistent),
     zero signal nets on documented ground/power balls, AN37/AN38=GND (FU-009), M25/M28/M29/M30=VDD_CPU_BIG_0V85,
     and >0 non-GND signal laser VIPPO microvias
  9. [R2-2] Enumerates EVERY U25 input pin for killed-state isolation (U42 gating EC_LSCO_32K + WIFI_UART_OE -> WIFI_LPO_32K -> U25.30;
     zero always-on ties) AND computes total VDD_WIFI_VIO_1V8 capacitance + 60 Ohm discharge time from bom.yaml + .kicad_pcb
     (C_nom <= 4.7 uF, t_discharge <= 1.02 ms)
 10. [R2-3] Verifies U9 TPS62A06 feedback divider (R50/R51 -> VOUT = 0.600*(1+R50/R51) in [3.20, 3.40] V),
     ALL mandatory U6 BQ25890 power/control terminals (1,9,13,14,15,16,17,18,19,20,21,23,25 + L4/C71/C72),
     and strict no-silent-NC check across all mandatory IC pads (zero mandatory power/ground/SW/BAT/SYS/PGND/FB/CE/BTST/PMID unwired)
 11. Verifies zero duplicate or reversed copper segments and continuous L2 (In1.Cu) / L7 (In6.Cu) GND poured zones
 12. [R2-6] Verifies AP_GNSS_UART_RX copper segments lie 100% strictly on In3.Cu/In4.Cu (zero F.Cu/B.Cu/In1/In2/In5/In6)
 13. [R2-5] Independently transforms EVERY embedded F.CrtYd from .kicad_pcb and asserts 100% containment across
     ALL 67/67 Keepout3D boxes (incl. J9-J11 y_max=57.50 mm, zero truncation exemptions) + antenna keepouts y in [58, 66] mm
 14. [R2-4] Runs Kirchhoff connected-conductor G*V=I DC IR directly on .kicad_pcb (series necks NEVER bypassed by zones,
     vias grouped strictly by exact layer pair; RS3/RS4 <= 4.50 mOhm, all 4 <= 3.0%) + symmetric same-layer F.Cu Kelvin pairs
 15. [R2-7] Verifies real physical TVS copper pads on ALL 9/9 exposed ESD ports (D1-D4) + SW6/SW7/R52/R53
 16. Verifies local official_kicad9.pretty (42) & Custom_Phase4a.pretty (5) SHA-256s vs footprint-provenance.json,
     fab-export-manifest.json source hashes, 213/213 CPL (<= 0.01 mm), and 64-hex artifact hashes

--self-test mode:
  Runs 20 self-tests (18 negative mutations + 2 positive R3-3 mesh accuracy/convergence checks) covering R2-1..R2-7 & R3-1..R3-3:
    (1)  power_pin_not_driven=ignore
    (2)  track_dangling warning in DRC report
    (3)  unjustified PWR_FLAG on directly-driven 1V8_AON
    (4)  [R2-4] narrow 0.075 mm series neck on VDD_CPU_BIG_0V85_PRE WHILE KEEPING POURED B.Cu ZONE INTACT
    (5)  [R2-6] AP_GNSS_UART_RX segment injected on In1.Cu
    (6)  [R2-6] AP_GNSS_UART_RX segment injected on B.Cu
    (7)  power/GND swap on U1.H27 (VDD_LOGIC_1 -> GND)
    (8)  SW1 polarity inversion (U10.6 -> KILL_SW_CELL bypassing U39A)
    (9)  [R2-1] U1 signal net assigned onto documented Rev 1.1 ground ball
    (10) [R2-2] U25.30 LPO_IN tied directly to always-on XTAL_32K_OUT
    (11) [R2-2] C7 capacitance inflated to 4.7 uF on VDD_WIFI_VIO_1V8 (> 4.7 uF total / > 1.02 ms discharge)
    (12) [R2-3] U6.14 BAT power terminal disconnected from VBAT_PACK
    (13) [R2-7] KILL_SW_CELL disconnected from TVS D3
    (14) [R3-1] stale/missing endpoint in netlist["nets"], mismatched nc_pin_count, and NC_* entry in nets[]
    (15) [R3-2] omit U35.14 (VCCB) in build_resolved_components & validator
    (16) [R3-2] mark U35.8 (OE) no_connect=true while retaining net WIFI_UART_OE (generator + stage-a + kicad)
    (17) [R3-2] mark U33.15 (EN_N) no_connect=true with active net AND disconnect U33.15/U34.15 on physical PCB
    (18) [R3-3] analytical uniform-rectangle 2D FD mesh accuracy (3.0x0.20mm & 10.0x2.0mm within < 1%)
    (19) [R3-3] 2D FD mesh convergence check (1.0x vs 0.5x on RS3 & RS4 agree within < 10% and both <= 4.50 mOhm)
    (20) [R3-3] Codex 3.0x0.20mm carved-corridor pour mutation on RS3 B.Cu (segments intact -> R_pcb > 4.50 mOhm)

--remote mode (opt-in live remote execution via scripts/run_remote_kicad.sh):
  Runs all offline checks, then verifies on the configured remote KiCad host:
    - kicad-cli --version == 9.0.9
    - All 42 official footprint SHA-256s match /usr/share/kicad/footprints verbatim
    - Live ERC, DRC (--severity-all --all-track-errors --schematic-parity), Gerbers, Drills, IPC-2581, CPL
    - Live 0 ERC/DRC errors/warnings/unconnected/parity
    - Live CPL byte-for-byte raw SHA-256 identical + canonical_sha256 identical across all 28 fab artifacts
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import generate_phase4a_kicad as gen  # noqa: E402
import check_phase4a_stage_a as stage_a  # noqa: E402

CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
REL_DIR = CARRIER_DIR / "rev-a-release"
BOM_YAML = CARRIER_DIR / "bom.yaml"
BALLMAP_JSON = REL_DIR / "rk3588s-ballmap-rev1.1.json"
KICAD_DIR = CARRIER_DIR / "kicad"
IMAGE_LOCK = REPO_ROOT / "solvers" / "KICAD_IMAGE_LOCK.json"
RUNNER_SH = REPO_ROOT / "scripts" / "run_remote_kicad.sh"

PROJECT_NAME = "openphone-v1-phase4a"
EXPECTED_DIGEST = "kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729"
EXPECTED_VERSION = "9.0.9"
EXPECTED_RK3588S_PDF_SHA256 = "349512664de053b23d5fd1c6c30e5bd2643107f2f4f7b8dfe29ae5ef32021e44"
EXPECTED_OFFICIAL_FP_COUNT = 42
EXPECTED_CUSTOM_FP_COUNT = 5
EXPECTED_KEEPOUT_COUNT = 67
U1_DISCLOSURE = "PRELIMINARY_PINOUT_PENDING_FULL_BSDL"
FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:?\d{2}|Z)?\b")
REQUIRED_COPPER_LAYERS = ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu")

# Unmodified KiCad 9 default 12x12 ERC pin conflict matrix
DEFAULT_KICAD9_PIN_MAP = [
    [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2],
    [0, 2, 0, 1, 0, 0, 1, 0, 2, 2, 2, 2],
    [0, 0, 0, 0, 0, 0, 1, 0, 1, 0, 1, 2],
    [0, 1, 0, 0, 0, 0, 1, 1, 2, 1, 1, 2],
    [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2],
    [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2],
    [1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 2],
    [0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 2],
    [0, 2, 1, 2, 0, 0, 1, 0, 2, 2, 2, 2],
    [0, 2, 0, 1, 0, 0, 1, 0, 2, 0, 0, 2],
    [0, 2, 1, 1, 0, 0, 1, 0, 2, 0, 0, 2],
    [2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2],
]

ALLOWED_PWR_FLAG_NETS = set(gen.JUSTIFIED_PWR_FLAGS.keys())

# Always-on rails/clocks that MUST NEVER connect directly to any U25 (Wi-Fi/BT) pin when SW2 is KILLED
ALWAYS_ON_FORBIDDEN_ON_U25 = {
    "1V8_AON", "3V3_AON", "VSYS_NVDC", "VSYS_NVDC_PRE", "VBAT_PACK",
    "VBUS_USB_C", "XTAL_32K_IN", "XTAL_32K_OUT", "EC_LSCO_32K",
    "XTAL_24M_IN", "XTAL_24M_OUT",
}

# R2-7: Required physical TVS pad connections covering ALL 9/9 exposed ESD ports
REQUIRED_TVS_NETS_BY_REF: dict[str, set[str]] = {
    "D1": {"USBC_TX_P", "USBC_TX_N", "USBC_RX_P", "USBC_RX_N"},
    "D2": {"USB_CC1", "USB_CC2", "VBUS_USB_C", "USIM_DATA"},
    "D3": {"KILL_SW_CELL", "KILL_SW_WIFI", "KILL_SW_MIC_3V3", "KILL_SW_CAM"},
    "D4": {"KILL_SW_GNSS", "BTN_POWER_N", "BTN_VOLUME_N"},
}

# R2-3: Mandatory U6 BQ25890RTWR pad-to-net bindings per TI SLUSC86D
REQUIRED_U6_PADS: dict[str, str] = {
    "1": "VBUS_USB_C",
    "9": "GND",
    "13": "VBAT_PACK",
    "14": "VBAT_PACK",
    "15": "VSYS_NVDC_PRE",
    "16": "VSYS_NVDC_PRE",
    "17": "GND",
    "18": "GND",
    "19": "U6_SW",
    "20": "U6_SW",
    "21": "U6_BTST",
    "23": "U6_PMID",
    "25": "GND",
}


def raw_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_sha256(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    norm = TS_RE.sub("<TIMESTAMP>", raw)
    norm = re.sub(r"CreationDate,[^*\n]+", "CreationDate,<TIMESTAMP>", norm)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def poly_area_mm2(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    return abs(sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))) * 0.5


def parse_cap_uf(val_str: str) -> float | None:
    """Parse capacitance in uF from BOM value/description (e.g. '2.2uF', '100nF', '47pF', '4.7 uF')."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(u|µ|n|p)f\b", val_str, re.I)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit in ("u", "µ"):
        return val
    if unit == "n":
        return val * 1e-3
    if unit == "p":
        return val * 1e-6
    return None


def parse_res_ohm(val_str: str) -> float | None:
    """Parse resistance in Ohms from BOM value/description (e.g. '45.3kOhm', '10kOhm', '2mOhm', '240Ohm')."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(m|k|meg|M)?\s*(?:ohm|Ω)\b", val_str, re.I)
    if not m:
        return None
    val = float(m.group(1))
    pref = (m.group(2) or "")
    if pref == "m":
        return val * 1e-3
    if pref.lower() == "k":
        return val * 1e3
    if pref.lower() in ("meg", "m") and pref != "m":
        return val * 1e6
    return val


def check_sexpr_balanced(text: str, label: str, errors: list[str]) -> None:
    depth = 0
    in_str = False
    escaped = False
    has_root = False
    for ch in text:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
            has_root = True
        elif ch == ")":
            depth -= 1
            if depth < 0:
                errors.append(f"{label}: unbalanced S-expression (extra closing paren)")
                return
    if in_str or not has_root or depth != 0:
        errors.append(f"{label}: unbalanced S-expression (depth={depth}, in_str={in_str})")


def check_pro_baseline(pro_obj: dict[str, Any], errors: list[str]) -> None:
    erc = pro_obj.get("erc", {})
    if erc.get("erc_exclusions") != []:
        errors.append(f".kicad_pro: erc_exclusions must be empty, got {erc.get('erc_exclusions')}")
    erc_sev = erc.get("rule_severities", {})
    if erc_sev.get("power_pin_not_driven") != "error":
        errors.append(f".kicad_pro: power_pin_not_driven must be 'error', got {erc_sev.get('power_pin_not_driven')!r}")
    for req_err in ("pin_not_connected", "pin_not_driven", "missing_power_pin", "duplicate_reference", "unannotated"):
        if erc_sev.get(req_err) != "error":
            errors.append(f".kicad_pro: ERC {req_err} must be 'error', got {erc_sev.get(req_err)!r}")
    if erc.get("pin_map") != DEFAULT_KICAD9_PIN_MAP:
        errors.append(".kicad_pro: ERC pin_map deviates from KiCad 9 default 12x12 matrix")

    ds = pro_obj.get("board", {}).get("design_settings", {})
    if ds.get("drc_exclusions") != []:
        errors.append(f".kicad_pro: drc_exclusions must be empty, got {ds.get('drc_exclusions')}")
    drc_sev = ds.get("rule_severities", {})
    if drc_sev.get("track_dangling") != "warning":
        errors.append(f".kicad_pro: track_dangling must be 'warning', got {drc_sev.get('track_dangling')!r}")
    for req_err in ("clearance", "shorting_items", "courtyards_overlap", "copper_edge_clearance",
                    "annular_width", "microvia_drill_out_of_range", "unconnected_items", "zones_intersect"):
        if drc_sev.get(req_err) != "error":
            errors.append(f".kicad_pro: DRC {req_err} must be 'error', got {drc_sev.get(req_err)!r}")
    rules = ds.get("rules", {})
    if not rules.get("allow_microvias") or not rules.get("allow_blind_buried_vias"):
        errors.append(".kicad_pro: allow_microvias and allow_blind_buried_vias must be true for 8L 1+N+1 HDI")
    if float(rules.get("min_microvia_drill", 0)) != 0.1 or float(rules.get("min_microvia_diameter", 0)) != 0.2:
        errors.append(".kicad_pro: microvia dimensions must be 0.10/0.20 mm")
    if float(rules.get("min_copper_edge_clearance", 0)) < 0.3:
        errors.append(f".kicad_pro: min_copper_edge_clearance={rules.get('min_copper_edge_clearance')} < 0.3 mm")


def check_reports(erc_obj: dict[str, Any], drc_obj: dict[str, Any], errors: list[str], label_prefix: str = "") -> None:
    erc_viols = [v for s in erc_obj.get("sheets", []) for v in s.get("violations", [])]
    erc_errs = [v for v in erc_viols if v.get("severity") == "error"]
    erc_warns = [v for v in erc_viols if v.get("severity") == "warning"]
    if erc_errs:
        errors.append(f"{label_prefix}ERC has {len(erc_errs)} error(s): {[v.get('type') for v in erc_errs[:5]]}")
    if erc_warns:
        errors.append(f"{label_prefix}ERC has {len(erc_warns)} unexpected warning(s): {dict(Counter(v.get('type') for v in erc_warns))}")

    drc_viols = drc_obj.get("violations", [])
    drc_errs = [v for v in drc_viols if v.get("severity") == "error"]
    drc_warns = [v for v in drc_viols if v.get("severity") == "warning"]
    drc_unconn = drc_obj.get("unconnected_items", [])
    drc_parity = drc_obj.get("schematic_parity", [])
    if drc_errs:
        errors.append(f"{label_prefix}DRC has {len(drc_errs)} error(s): {dict(Counter(v.get('type') for v in drc_errs))}")
    if drc_warns:
        errors.append(f"{label_prefix}DRC has {len(drc_warns)} unexpected warning(s): {dict(Counter(v.get('type') for v in drc_warns))}")
    if drc_unconn:
        errors.append(f"{label_prefix}DRC has {len(drc_unconn)} unconnected item(s)")
    if drc_parity:
        errors.append(f"{label_prefix}DRC has {len(drc_parity)} schematic parity issue(s)")


def check_schematic(sch_text: str, bom_refs: set[str], errors: list[str]) -> dict[str, Any]:
    check_sexpr_balanced(sch_text, ".kicad_sch", errors)
    if U1_DISCLOSURE not in sch_text:
        errors.append(f".kicad_sch missing required {U1_DISCLOSURE} disclosure")

    tree = gen.parse_sexpr(sch_text)
    bom_sym_refs: set[str] = set()
    mh_sym_refs: set[str] = set()
    pwr_flag_pos: list[tuple[float, float, str]] = []
    wires: list[tuple[tuple[float, float], tuple[float, float]]] = []
    glabels: dict[tuple[float, float], list[str]] = defaultdict(list)

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = gen.s_val(node[0])
        if tag == "symbol":
            lib_id = ""
            ref = ""
            in_bom = True
            sx = sy = 0.0
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = gen.s_val(ch[0])
                    if ct == "lib_id":
                        lib_id = gen.s_val(ch[1])
                    elif ct == "in_bom":
                        in_bom = gen.s_val(ch[1]) == "yes"
                    elif ct == "at":
                        sx, sy = round(float(gen.s_val(ch[1])), 2), round(float(gen.s_val(ch[2])), 2)
                    elif ct == "property" and gen.s_val(ch[1]) == "Reference":
                        ref = gen.s_val(ch[2])
            if "PWR_FLAG" in lib_id:
                pwr_flag_pos.append((sx, sy, ref))
            elif in_bom and not ref.startswith("#"):
                bom_sym_refs.add(ref)
            elif ref.startswith("MH"):
                mh_sym_refs.add(ref)
        elif tag == "wire":
            for ch in node[1:]:
                if isinstance(ch, list) and ch and gen.s_val(ch[0]) == "pts":
                    pts = [(round(float(gen.s_val(p[1])), 2), round(float(gen.s_val(p[2])), 2))
                           for p in ch[1:] if isinstance(p, list) and gen.s_val(p[0]) == "xy"]
                    if len(pts) >= 2:
                        wires.append((pts[0], pts[1]))
        elif tag == "global_label":
            lname = gen.s_val(node[1])
            for ch in node[2:]:
                if isinstance(ch, list) and ch and gen.s_val(ch[0]) == "at":
                    lx, ly = round(float(gen.s_val(ch[1])), 2), round(float(gen.s_val(ch[2])), 2)
                    glabels[(lx, ly)].append(lname)

    if bom_sym_refs != bom_refs:
        errors.append(f".kicad_sch BOM refdes mismatch: missing={sorted(bom_refs - bom_sym_refs)[:10]}, extra={sorted(bom_sym_refs - bom_refs)[:10]}")
    if len(mh_sym_refs) != 4:
        errors.append(f".kicad_sch expected 4 MH symbols, found {len(mh_sym_refs)}")

    # Trace every PWR_FLAG's connected net via wire -> global_label and enforce justified-only allowlist!
    adj: dict[tuple[float, float], list[tuple[float, float]]] = defaultdict(list)
    for p1, p2 in wires:
        adj[p1].append(p2)
        adj[p2].append(p1)

    pwr_flag_nets: set[str] = set()
    for px, py, pref in pwr_flag_pos:
        found_nets: set[str] = set()
        for nl in glabels.get((px, py), []):
            found_nets.add(nl)
        for nb in adj.get((px, py), []):
            for nl in glabels.get(nb, []):
                found_nets.add(nl)
        if not found_nets:
            errors.append(f".kicad_sch PWR_FLAG {pref} at ({px},{py}) not attached to any labeled net")
        for fn in found_nets:
            pwr_flag_nets.add(fn)
            if fn not in ALLOWED_PWR_FLAG_NETS:
                errors.append(f".kicad_sch UNJUSTIFIED PWR_FLAG on net {fn!r} (not in external/passive-isolated allowlist)")

    return {"bom_symbols": len(bom_sym_refs), "pwr_flags": sorted(pwr_flag_nets)}


def _extract_fp_courtyard_board_bbox(fp_node: list[Any], fx: float, fy: float, frot: float) -> list[float] | None:
    """Independently transform EVERY embedded F.CrtYd primitive inside a .kicad_pcb footprint into board Z-up mm."""
    pts_board: list[tuple[float, float]] = []

    def add_local_pt(lx: float, ly: float) -> None:
        kx, ky = gen.xform_kicad(fx, fy, frot, lx, ly)
        bx, by = gen.k2b(kx, ky)
        pts_board.append((bx, by))

    for ch in fp_node[2:]:
        if not isinstance(ch, list) or not ch:
            continue
        tag = gen.s_val(ch[0])
        if tag not in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
            continue
        lay = ""
        for sub in ch[1:]:
            if isinstance(sub, list) and sub and gen.s_val(sub[0]) == "layer":
                lay = gen.s_val(sub[1])
                break
        if lay != "F.CrtYd":
            continue
        if tag in ("fp_line", "fp_rect"):
            s = e = None
            for sub in ch[1:]:
                if isinstance(sub, list) and len(sub) >= 3:
                    st = gen.s_val(sub[0])
                    if st == "start":
                        s = (float(gen.s_val(sub[1])), float(gen.s_val(sub[2])))
                    elif st == "end":
                        e = (float(gen.s_val(sub[1])), float(gen.s_val(sub[2])))
            if s and e:
                if tag == "fp_rect":
                    for lx, ly in ((s[0], s[1]), (e[0], s[1]), (e[0], e[1]), (s[0], e[1])):
                        add_local_pt(lx, ly)
                else:
                    add_local_pt(*s)
                    add_local_pt(*e)
        elif tag == "fp_poly":
            for sub in ch[1:]:
                if isinstance(sub, list) and sub and gen.s_val(sub[0]) == "pts":
                    for pt in sub[1:]:
                        if isinstance(pt, list) and len(pt) >= 3 and gen.s_val(pt[0]) == "xy":
                            add_local_pt(float(gen.s_val(pt[1])), float(gen.s_val(pt[2])))
        elif tag == "fp_circle":
            c = e = None
            for sub in ch[1:]:
                if isinstance(sub, list) and len(sub) >= 3:
                    st = gen.s_val(sub[0])
                    if st == "center":
                        c = (float(gen.s_val(sub[1])), float(gen.s_val(sub[2])))
                    elif st == "end":
                        e = (float(gen.s_val(sub[1])), float(gen.s_val(sub[2])))
            if c and e:
                r = math.hypot(e[0] - c[0], e[1] - c[1])
                for ox, oy in ((-r, 0.0), (r, 0.0), (0.0, -r), (0.0, r)):
                    add_local_pt(c[0] + ox, c[1] + oy)
        elif tag == "fp_arc":
            for sub in ch[1:]:
                if isinstance(sub, list) and len(sub) >= 3 and gen.s_val(sub[0]) in ("start", "mid", "end"):
                    add_local_pt(float(gen.s_val(sub[1])), float(gen.s_val(sub[2])))

    if not pts_board:
        return None
    xs = [p[0] for p in pts_board]
    ys = [p[1] for p in pts_board]
    return [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]


def check_netlist_integrity(netlist: dict[str, Any], errors: list[str]) -> None:
    """[R3-1 & R3-2] Enforce exact bidirectional components[].pins[] <-> nets[] equality, NC-contradiction rejection,
    and universal mandatory IC pad presence across all 33 modeled active ICs."""
    pad_map_lookup = {
        (m["refdes"], str(m["pin_id"])): str(m["footprint_pad"])
        for m in netlist.get("footprint_pad_mappings", [])
    }
    expected_nets: dict[str, list[str]] = defaultdict(list)
    actual_nc_count = 0
    seen_pads_by_ref: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)

    for comp in netlist.get("components", []):
        ref = comp["refdes"]
        for p in comp.get("pins", []):
            pid = str(p["pin_id"])
            fpad = pad_map_lookup.get((ref, pid), pid)
            pnet = str(p.get("net") or "")
            is_nc = bool(p.get("no_connect"))
            pname = str(p.get("name") or "")
            pdir = str(p.get("direction") or "")
            seen_pads_by_ref[ref][fpad] = p

            # [R3-2] Hard fail contradictory no_connect:true + non-empty active (non-NC_) net
            if is_nc and pnet and not pnet.startswith("NC_"):
                errors.append(
                    f"netlist-spec.json [R3-2] contradictory no_connect=true with active net {pnet!r} on {ref}.{fpad} ({pname})"
                )

            if is_nc or not pnet or pnet.startswith("NC_"):
                actual_nc_count += 1
                # [R3-2] Hard fail power/ground/control pins marked NC outside explicit allowlist
                if (ref, fpad) not in gen.OPTIONAL_POWER_NC_ALLOWLIST:
                    if pdir in ("power_in", "power_out", "ground") or gen.MANDATORY_PIN_NAME_RE.match(pname):
                        errors.append(
                            f"netlist-spec.json [R3-2] mandatory power/ground/control pin {ref}.{fpad} ({pname}, dir={pdir}) marked no_connect/NC"
                        )
            else:
                expected_nets[pnet].append(f"{ref}.{pid}")

    # [R3-2] Universal mandatory IC pad guard across all 33 modeled active ICs in netlist-spec.json
    for mref, req_pads in sorted(gen.MANDATORY_PADS_BY_REF.items()):
        mpads = seen_pads_by_ref.get(mref, {})
        for rp in sorted(req_pads):
            if rp not in mpads:
                errors.append(f"netlist-spec.json [R3-2] mandatory pad {mref}.{rp} omitted from netlist-spec.json")
            else:
                p = mpads[rp]
                pnet = str(p.get("net") or "")
                if bool(p.get("no_connect")) or not pnet or pnet.startswith("NC_"):
                    errors.append(
                        f"netlist-spec.json [R3-2] mandatory pad {mref}.{rp} ({p.get('name')}) marked NC/unwired ({pnet!r})"
                    )

    # [R3-1] Bidirectional nets[] index, net_count, nc_pin_count, and zero NC_* in nets[]
    expected_sorted = {k: sorted(v) for k, v in sorted(expected_nets.items())}
    nets_list = netlist.get("nets", [])
    if netlist.get("net_count") != len(nets_list) or len(nets_list) != len(expected_sorted):
        errors.append(
            f"netlist-spec.json [R3-1] net_count mismatch: net_count={netlist.get('net_count')}, "
            f"len(nets)={len(nets_list)}, expected_active_nets={len(expected_sorted)}"
        )
    if netlist.get("nc_pin_count") != actual_nc_count:
        errors.append(
            f"netlist-spec.json [R3-1] nc_pin_count mismatch: declared={netlist.get('nc_pin_count')}, actual={actual_nc_count}"
        )
    names_in_list = [str(n.get("name", "")) for n in nets_list]
    if names_in_list != sorted(names_in_list):
        errors.append("netlist-spec.json [R3-1] nets[] is not sorted by name")
    declared_map: dict[str, list[str]] = {}
    for entry in nets_list:
        nname = str(entry.get("name", ""))
        if not nname or nname.startswith("NC_") or nname.startswith("unconnected-("):
            errors.append(f"netlist-spec.json [R3-1] forbidden NC/unconnected entry inside nets[]: {nname!r}")
        if nname in declared_map:
            errors.append(f"netlist-spec.json [R3-1] duplicate net entry in nets[]: {nname!r}")
        declared_map[nname] = list(entry.get("pins", []))
    missing_nets = sorted(set(expected_sorted) - set(declared_map))
    extra_nets = sorted(set(declared_map) - set(expected_sorted))
    if missing_nets:
        errors.append(f"netlist-spec.json [R3-1] active nets missing from nets[]: {missing_nets[:10]}")
    if extra_nets:
        errors.append(f"netlist-spec.json [R3-1] stale/extra nets in nets[]: {extra_nets[:10]}")
    for nname in sorted(set(expected_sorted) & set(declared_map)):
        if declared_map[nname] != expected_sorted[nname]:
            errors.append(
                f"netlist-spec.json [R3-1] endpoint mismatch on net {nname!r}: "
                f"declared={declared_map[nname][:6]} vs components={expected_sorted[nname][:6]}"
            )


def parse_and_check_pcb(
    pcb_text: str,
    bom_meta: dict[str, dict[str, Any]],
    ballmap: dict[str, Any],
    plan: dict[str, Any],
    mech: dict[str, Any],
    netlist: dict[str, Any],
    truths: dict[str, dict[str, Any]],
    errors: list[str],
) -> dict[str, Any]:
    check_sexpr_balanced(pcb_text, ".kicad_pcb", errors)
    if U1_DISCLOSURE not in pcb_text:
        errors.append(f".kicad_pcb missing required {U1_DISCLOSURE} disclosure")

    bom_refs = set(bom_meta.keys())
    tree = gen.parse_sexpr(pcb_text)
    copper_layers: set[str] = set()
    net_id_to_name: dict[int, str] = {}
    fp_by_ref: dict[str, dict[str, Any]] = {}
    pad_net_by_ref: dict[str, dict[str, str]] = defaultdict(dict)
    segs_by_net: dict[str, list[tuple[str, float, tuple[float, float], tuple[float, float]]]] = defaultdict(list)
    vias_by_net: dict[str, list[tuple[str, float, float, float, float, tuple[str, ...]]]] = defaultdict(list)
    zones_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    edge_rects: list[tuple[float, float, float, float]] = []
    seen_undirected_segs: set[tuple[str, int, tuple[float, float], tuple[float, float]]] = set()
    dup_seg_count = 0

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = gen.s_val(node[0])
        if tag == "layers":
            for lch in node[1:]:
                if isinstance(lch, list) and len(lch) >= 2:
                    lname = gen.s_val(lch[1])
                    if lname in REQUIRED_COPPER_LAYERS:
                        copper_layers.add(lname)
        elif tag == "net":
            net_id_to_name[int(gen.s_val(node[1]))] = gen.s_val(node[2])
        elif tag == "gr_rect":
            lay = ""
            s = e = None
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = gen.s_val(ch[0])
                    if ct == "layer":
                        lay = gen.s_val(ch[1])
                    elif ct == "start":
                        s = (float(gen.s_val(ch[1])), float(gen.s_val(ch[2])))
                    elif ct == "end":
                        e = (float(gen.s_val(ch[1])), float(gen.s_val(ch[2])))
            if lay == "Edge.Cuts" and s and e:
                edge_rects.append((s[0], s[1], e[0], e[1]))
        elif tag == "footprint":
            fp_id = gen.s_val(node[1])
            ref = ""
            fx = fy = frot = 0.0
            pads_local: list[dict[str, Any]] = []
            for ch in node[2:]:
                if isinstance(ch, list) and ch:
                    ct = gen.s_val(ch[0])
                    if ct == "at":
                        fx, fy = float(gen.s_val(ch[1])), float(gen.s_val(ch[2]))
                        frot = float(gen.s_val(ch[3])) if len(ch) > 3 else 0.0
                    elif ct == "property" and gen.s_val(ch[1]) == "Reference":
                        ref = gen.s_val(ch[2])
                    elif ct == "pad":
                        pnum = gen.s_val(ch[1])
                        ptype = gen.s_val(ch[2])
                        pshape = gen.s_val(ch[3])
                        lx = ly = sx = sy = 0.0
                        pnet = ""
                        for pch in ch[4:]:
                            if isinstance(pch, list) and pch:
                                pct = gen.s_val(pch[0])
                                if pct == "at":
                                    lx, ly = float(gen.s_val(pch[1])), float(gen.s_val(pch[2]))
                                elif pct == "size":
                                    sx, sy = float(gen.s_val(pch[1])), float(gen.s_val(pch[2]))
                                elif pct == "net":
                                    pnet = gen.s_val(pch[2])
                        pads_local.append({"num": pnum, "type": ptype, "shape": pshape, "lx": lx, "ly": ly, "sx": sx, "sy": sy, "net": pnet})
            if ref:
                crtyd_bbox = _extract_fp_courtyard_board_bbox(node, fx, fy, frot)
                fp_by_ref[ref] = {"fp_id": fp_id, "kx": fx, "ky": fy, "rot": frot, "pads": pads_local, "crtyd_bbox_mm": crtyd_bbox}
                for pd in pads_local:
                    if pd["num"]:
                        pad_net_by_ref[ref][pd["num"]] = pd["net"]
        elif tag == "segment":
            lay = ""
            nid = 0
            w = 0.0
            p1 = p2 = (0.0, 0.0)
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = gen.s_val(ch[0])
                    if ct == "layer":
                        lay = gen.s_val(ch[1])
                    elif ct == "net":
                        nid = int(gen.s_val(ch[1]))
                    elif ct == "width":
                        w = float(gen.s_val(ch[1]))
                    elif ct == "start":
                        p1 = (round(float(gen.s_val(ch[1])), 4), round(float(gen.s_val(ch[2])), 4))
                    elif ct == "end":
                        p2 = (round(float(gen.s_val(ch[1])), 4), round(float(gen.s_val(ch[2])), 4))
            ep_a, ep_b = (p1, p2) if p1 <= p2 else (p2, p1)
            seg_key = (lay, nid, ep_a, ep_b)
            if seg_key in seen_undirected_segs:
                dup_seg_count += 1
            else:
                seen_undirected_segs.add(seg_key)
            segs_by_net[net_id_to_name.get(nid, "")].append((lay, w, p1, p2))
        elif tag == "via":
            kind = gen.s_val(node[1]) if len(node) > 1 and not isinstance(node[1], list) else "through"
            nid = 0
            vx = vy = sz = drl = 0.0
            lays: list[str] = []
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = gen.s_val(ch[0])
                    if ct == "at":
                        vx, vy = float(gen.s_val(ch[1])), float(gen.s_val(ch[2]))
                    elif ct == "size":
                        sz = float(gen.s_val(ch[1]))
                    elif ct == "drill":
                        drl = float(gen.s_val(ch[1]))
                    elif ct == "net":
                        nid = int(gen.s_val(ch[1]))
                    elif ct == "layers":
                        lays = [gen.s_val(a) for a in ch[1:]]
            vias_by_net[net_id_to_name.get(nid, "")].append((kind, vx, vy, sz, drl, tuple(lays)))
        elif tag == "zone":
            zn = zl = ""
            fps: list[dict[str, Any]] = []
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = gen.s_val(ch[0])
                    if ct == "net_name":
                        zn = gen.s_val(ch[1])
                    elif ct == "layer":
                        zl = gen.s_val(ch[1])
                    elif ct == "filled_polygon":
                        pts = [
                            (float(gen.s_val(pt[1])), float(gen.s_val(pt[2])))
                            for sub in ch[1:] if isinstance(sub, list) and gen.s_val(sub[0]) == "pts"
                            for pt in sub[1:] if isinstance(pt, list) and gen.s_val(pt[0]) == "xy"
                        ]
                        if pts:
                            xs = [p[0] for p in pts]
                            ys = [p[1] for p in pts]
                            fps.append({"area_mm2": poly_area_mm2(pts), "bbox": [min(xs), min(ys), max(xs), max(ys)]})
            zones_by_net[zn].append({"layer": zl, "filled_polygons": fps})

    # 1. Copper layers & board outline
    if copper_layers != set(REQUIRED_COPPER_LAYERS):
        errors.append(f".kicad_pcb missing copper layers: {sorted(set(REQUIRED_COPPER_LAYERS) - copper_layers)}")
    if not any(abs((r[2] - r[0]) - 150.0) < 0.01 and abs((r[3] - r[1]) - 100.0) < 0.01 for r in edge_rects):
        errors.append(".kicad_pcb missing 150 x 100 mm Edge.Cuts rectangle")

    # 2. 213/213 BOM refdes + 4 M3 mounting holes
    pcb_bom_refs = {r for r in fp_by_ref if not r.startswith("MH")}
    pcb_mh_refs = {r for r in fp_by_ref if r.startswith("MH")}
    if pcb_bom_refs != bom_refs:
        errors.append(f".kicad_pcb BOM refdes mismatch: missing={sorted(bom_refs - pcb_bom_refs)[:10]}, extra={sorted(pcb_bom_refs - bom_refs)[:10]}")
    if len(pcb_mh_refs) != 4:
        errors.append(f".kicad_pcb expected 4 MH footprints, found {len(pcb_mh_refs)}")

    # 3. Zero duplicate or reversed segments
    if dup_seg_count > 0:
        errors.append(f".kicad_pcb contains {dup_seg_count} duplicate or reversed copper segments")

    # 4. [R2-1] Exact 1,253-ball RK3588S Rev 1.1 set equality + zero routed nonexistent balls + zero signals on ground/power balls
    if ballmap.get("datasheet_sha256") != EXPECTED_RK3588S_PDF_SHA256:
        errors.append("rk3588s-ballmap-rev1.1.json datasheet_sha256 mismatch")
    bm_balls = {b["ball_id"]: b for b in ballmap.get("balls", [])}
    if len(bm_balls) != 1253:
        errors.append(f"rk3588s-ballmap-rev1.1.json expected 1253 balls, got {len(bm_balls)}")

    u1_fp = fp_by_ref.get("U1")
    u1_sig_uv = 0
    if not u1_fp:
        errors.append(".kicad_pcb missing U1 footprint")
    else:
        u1_pads = [p for p in u1_fp["pads"] if p["num"]]
        u1_pad_ids = {p["num"] for p in u1_pads}
        if len(u1_pads) != 1253 or u1_pad_ids != set(bm_balls.keys()):
            missing_b = sorted(set(bm_balls.keys()) - u1_pad_ids)[:10]
            extra_b = sorted(u1_pad_ids - set(bm_balls.keys()))[:10]
            errors.append(f".kicad_pcb U1 1,253-ball set mismatch vs Rev 1.1 PDF: count={len(u1_pads)}, missing={missing_b}, extra={extra_b}")
        if any(abs(p["sx"] - 0.22) > 0.01 or abs(p["sy"] - 0.22) > 0.01 for p in u1_pads):
            errors.append(".kicad_pcb U1 pads must be 0.22 mm NSMD circular BGA lands")

        # Verify zero routed nonexistent balls & zero signal assignments on documented ground/power balls
        power_net_prefixes = ("VDD_", "VCC_", "1V8_", "3V3_", "VSYS_", "VBAT_", "VBUS_")
        for p in u1_pads:
            bid = p["num"]
            pnet = p["net"]
            if not pnet or pnet.startswith("unconnected-("):
                continue
            binfo = bm_balls.get(bid)
            if binfo is None:
                errors.append(f".kicad_pcb U1 routed nonexistent Rev 1.1 ball {bid} -> {pnet!r}")
                continue
            bcls = binfo["classification"]
            if bcls == "ground" and pnet != "GND":
                errors.append(f".kicad_pcb [R2-1] U1 signal/power net {pnet!r} routed onto Rev 1.1 GROUND ball {bid} ({binfo['pin_name']})")
            elif bcls == "power" and (pnet == "GND" or not pnet.startswith(power_net_prefixes)):
                errors.append(f".kicad_pcb [R2-1] U1 non-power net {pnet!r} routed onto Rev 1.1 POWER ball {bid} ({binfo['pin_name']})")
            elif bcls == "nc":
                errors.append(f".kicad_pcb [R2-1] U1 net {pnet!r} routed onto Rev 1.1 NC ball {bid}")

        # Explicit FU-009 guard & CPU big supply balls
        for g_ball in ("AN37", "AN38"):
            if pad_net_by_ref["U1"].get(g_ball) != "GND":
                errors.append(f".kicad_pcb [FU-009] U1.{g_ball} must be GND, got {pad_net_by_ref['U1'].get(g_ball)!r}")
        for cpu_ball in ("M24", "M25", "M28", "M29", "M30"):
            if pad_net_by_ref["U1"].get(cpu_ball) != "VDD_CPU_BIG_0V85":
                errors.append(f".kicad_pcb [R2-1] U1.{cpu_ball} must be VDD_CPU_BIG_0V85, got {pad_net_by_ref['U1'].get(cpu_ball)!r}")

        u1_x0, u1_y0 = u1_fp["kx"] - 8.5, u1_fp["ky"] - 8.5
        u1_x1, u1_y1 = u1_fp["kx"] + 8.5, u1_fp["ky"] + 8.5
        u1_sig_uv = sum(
            1
            for n, vlst in vias_by_net.items()
            if n and n != "GND"
            for k, vx, vy, sz, drl, lays in vlst
            if k == "micro" and abs(drl - 0.1) < 0.01 and abs(sz - 0.2) < 0.01
            and set(lays) == {"F.Cu", "In1.Cu"} and u1_x0 <= vx <= u1_x1 and u1_y0 <= vy <= u1_y1
        )
        if u1_sig_uv <= 0:
            errors.append(".kicad_pcb U1 has 0 non-GND signal/power laser VIPPO microvias")

    # 5. [R2-2] Enumerate EVERY U25 input pin for killed-state isolation + VDD_WIFI_VIO_1V8 capacitance & 60 Ohm discharge
    u25_pads = pad_net_by_ref.get("U25", {})
    for pnum, pnet in sorted(u25_pads.items()):
        if pnet in ALWAYS_ON_FORBIDDEN_ON_U25:
            errors.append(f".kicad_pcb [R2-2] U25.{pnum} wired directly to always-on net {pnet!r} (back-power hazard in SW2 KILLED state)")
    if not (
        pad_net_by_ref.get("U3", {}).get("16") == "EC_LSCO_32K"
        and pad_net_by_ref.get("U42", {}).get("1") == "EC_LSCO_32K"
        and pad_net_by_ref.get("U42", {}).get("2") == "WIFI_UART_OE"
        and pad_net_by_ref.get("U42", {}).get("4") == "WIFI_LPO_32K"
        and pad_net_by_ref.get("U42", {}).get("5") == "1V8_AON"
        and pad_net_by_ref.get("U42", {}).get("3") == "GND"
        and u25_pads.get("30") == "WIFI_LPO_32K"
    ):
        errors.append(".kicad_pcb [R2-2] U42 32 kHz LPO isolation chain violated (U3.16 EC_LSCO_32K & U38B WIFI_UART_OE -> U42 -> WIFI_LPO_32K -> U25.30)")

    # Compute total VDD_WIFI_VIO_1V8 capacitance directly from bom.yaml + .kicad_pcb pads
    vio_caps_uf: list[tuple[str, float]] = []
    for ref, pm in pad_net_by_ref.items():
        if not ref.startswith("C"):
            continue
        if "VDD_WIFI_VIO_1V8" in pm.values():
            bm = bom_meta.get(ref, {})
            c_uf = parse_cap_uf(bm.get("value", "") + " " + bm.get("description", "") + " " + bm.get("notes", ""))
            if c_uf is None:
                errors.append(f"[R2-2] could not parse capacitance of {ref} on VDD_WIFI_VIO_1V8")
            else:
                vio_caps_uf.append((ref, c_uf))
    c_vio_nom_uf = round(sum(c for _, c in vio_caps_uf), 4)
    c_vio_wc_uf = round(c_vio_nom_uf * 1.20, 4)  # conservative +20% worst-case tolerance
    t_vio_discharge_ms = round(60.0 * (c_vio_wc_uf * 1e-6) * math.log(1.8 / 0.05) * 1e3, 4)
    if c_vio_nom_uf <= 0.0 or c_vio_nom_uf > 4.7:
        errors.append(f".kicad_pcb [R2-2] VDD_WIFI_VIO_1V8 total nominal capacitance {c_vio_nom_uf:.3f} uF exceeds 4.7 uF spec ({vio_caps_uf})")
    if t_vio_discharge_ms > 1.02:
        errors.append(f".kicad_pcb [R2-2] VDD_WIFI_VIO_1V8 60 Ohm discharge time {t_vio_discharge_ms:.3f} ms exceeds 1.02 ms ({c_vio_wc_uf:.3f} uF worst-case)")

    # 6. [R2-3] U9 TPS62A06 feedback divider (VOUT in [3.20, 3.40] V), U6 BQ25890 mandatory terminals, & strict no-silent-NC check
    u9_fb = pad_net_by_ref.get("U9", {}).get("5")
    r50_nets = set(pad_net_by_ref.get("R50", {}).values())
    r51_nets = set(pad_net_by_ref.get("R51", {}).values())
    u9_vout_v = 0.0
    if u9_fb != "U9_FB" or r50_nets != {"VCC_3V3_BB_PRE", "U9_FB"} or r51_nets != {"U9_FB", "GND"}:
        errors.append(f".kicad_pcb [R2-3] U9 feedback divider wiring invalid: U9.5={u9_fb!r}, R50={sorted(r50_nets)}, R51={sorted(r51_nets)}")
    else:
        r50_ohm = parse_res_ohm(bom_meta["R50"].get("value", "") + " " + bom_meta["R50"].get("notes", ""))
        r51_ohm = parse_res_ohm(bom_meta["R51"].get("value", "") + " " + bom_meta["R51"].get("notes", ""))
        if not r50_ohm or not r51_ohm:
            errors.append("[R2-3] could not parse R50/R51 resistances from bom.yaml")
        else:
            u9_vout_v = round(0.600 * (1.0 + r50_ohm / r51_ohm), 4)
            if not (3.20 <= u9_vout_v <= 3.40):
                errors.append(f".kicad_pcb [R2-3] U9 feedback divider VOUT={u9_vout_v:.4f} V outside [3.20, 3.40] V (R50={r50_ohm}, R51={r51_ohm})")

    u6_pads = pad_net_by_ref.get("U6", {})
    for pnum, exp_net in REQUIRED_U6_PADS.items():
        if u6_pads.get(pnum) != exp_net:
            errors.append(f".kicad_pcb [R2-3] U6.{pnum} mandatory terminal expected {exp_net!r}, got {u6_pads.get(pnum)!r}")
    if set(pad_net_by_ref.get("L4", {}).values()) != {"U6_SW", "VSYS_NVDC_PRE"}:
        errors.append(f".kicad_pcb [R2-3] L4 buck inductor must bridge U6_SW <-> VSYS_NVDC_PRE, got {sorted(pad_net_by_ref.get('L4', {}).values())}")
    if set(pad_net_by_ref.get("C71", {}).values()) != {"U6_BTST", "U6_SW"}:
        errors.append(f".kicad_pcb [R2-3] C71 bootstrap cap must bridge U6_BTST <-> U6_SW, got {sorted(pad_net_by_ref.get('C71', {}).values())}")
    if set(pad_net_by_ref.get("C72", {}).values()) != {"U6_PMID", "GND"}:
        errors.append(f".kicad_pcb [R2-3] C72 PMID cap must bridge U6_PMID <-> GND, got {sorted(pad_net_by_ref.get('C72', {}).values())}")

    # Strict no-silent-NC check across ALL 33 MANDATORY_PADS_BY_REF ICs + power/ground/control pins on physical PCB
    for mref, req_pads in sorted(gen.MANDATORY_PADS_BY_REF.items()):
        mpads = pad_net_by_ref.get(mref, {})
        for rp in sorted(req_pads):
            net_v = mpads.get(rp, "")
            if not net_v or net_v.startswith("unconnected-(") or net_v.startswith("NC_"):
                errors.append(f".kicad_pcb [R2-3/R3-2] mandatory pad {mref}.{rp} silently unwired/NC ({net_v!r})")
    pad_map_lu = {(m["refdes"], str(m["pin_id"])): str(m["footprint_pad"]) for m in netlist.get("footprint_pad_mappings", [])}
    for comp in netlist.get("components", []):
        cref = comp["refdes"]
        cpads = pad_net_by_ref.get(cref, {})
        for p in comp.get("pins", []):
            fpad = pad_map_lu.get((cref, str(p["pin_id"])), str(p["pin_id"]))
            if (cref, fpad) in gen.OPTIONAL_POWER_NC_ALLOWLIST:
                continue
            pdir = str(p.get("direction") or "")
            pname = str(p.get("name") or "")
            if pdir in ("power_in", "power_out", "ground") or gen.MANDATORY_PIN_NAME_RE.match(pname):
                net_v = cpads.get(fpad, "")
                if not net_v or net_v.startswith("unconnected-(") or net_v.startswith("NC_"):
                    errors.append(
                        f".kicad_pcb [R3-2] mandatory power/ground/control pad {cref}.{fpad} ({pname}) unwired/NC on PCB ({net_v!r})"
                    )

    # 7. Continuous L2 (In1.Cu) and L7 (In6.Cu) GND poured zones with real (filled_polygon ...)
    gnd_areas: dict[str, float] = {}
    for z in zones_by_net.get("GND", []):
        gnd_areas[z["layer"]] = gnd_areas.get(z["layer"], 0.0) + sum(fp["area_mm2"] for fp in z["filled_polygons"])
    for req_lay in ("In1.Cu", "In6.Cu"):
        if gnd_areas.get(req_lay, 0.0) < 10000.0:
            errors.append(f".kicad_pcb {req_lay} GND poured filled_polygon area={gnd_areas.get(req_lay, 0.0):.1f} mm2 (< 10000 mm2)")

    # 8. [R2-6] AP_GNSS_UART_RX strictly on In3.Cu / In4.Cu ONLY (ZERO segments on F.Cu, B.Cu, In1.Cu, In2.Cu, In5.Cu, In6.Cu!)
    rx_segs = segs_by_net.get("AP_GNSS_UART_RX", [])
    rx_layers = {lay for lay, _, _, _ in rx_segs}
    if not rx_layers or not rx_layers.issubset({"In3.Cu", "In4.Cu"}):
        errors.append(f".kicad_pcb [R2-6] AP_GNSS_UART_RX must route 100% strictly on In3.Cu/In4.Cu, found {sorted(rx_layers)}")

    # 9. [R2-7] Real physical TVS copper pads on ALL 9/9 exposed ESD ports (D1..D4) + SW6/SW7/R52/R53
    for tvs_ref, req_nets in REQUIRED_TVS_NETS_BY_REF.items():
        tvs_nets = set(pad_net_by_ref.get(tvs_ref, {}).values())
        if "GND" not in tvs_nets:
            errors.append(f".kicad_pcb [R2-7] TVS {tvs_ref} missing GND return pad")
        missing_tvs = sorted(req_nets - tvs_nets)
        if missing_tvs:
            errors.append(f".kicad_pcb [R2-7] TVS {tvs_ref} missing ESD port net(s): {missing_tvs}")
    if set(pad_net_by_ref.get("SW6", {}).values()) != {"BTN_POWER_N", "GND"} or set(pad_net_by_ref.get("R52", {}).values()) != {"1V8_AON", "BTN_POWER_N"}:
        errors.append(".kicad_pcb [R2-7] SW6/R52 power button wiring mismatch")
    if set(pad_net_by_ref.get("SW7", {}).values()) != {"BTN_VOLUME_N", "GND"} or set(pad_net_by_ref.get("R53", {}).values()) != {"1V8_AON", "BTN_VOLUME_N"}:
        errors.append(".kicad_pcb [R2-7] SW7/R53 volume button wiring mismatch")

    # 10. 100% Pin-to-truth parity across all 28 ComponentTruth JSONs directly on embedded .kicad_pcb pads + SW1 polarity
    nl_by_ref = {c["refdes"]: c for c in netlist["components"]}
    pad_map_lookup = {(m["refdes"], str(m["pin_id"])): str(m["footprint_pad"]) for m in netlist.get("footprint_pad_mappings", [])}
    truths_checked: set[str] = set()
    for ref, nl_c in nl_by_ref.items():
        mpn = nl_c["mpn"]
        if mpn not in truths:
            continue
        truths_checked.add(mpn)
        pcb_pads = pad_net_by_ref.get(ref, {})
        for tp in truths[mpn]["pins"]:
            pid = str(tp["pin_id"])
            fpad = pad_map_lookup.get((ref, pid), pid)
            if fpad not in pcb_pads:
                errors.append(f".kicad_pcb {ref} ({mpn}) missing truth-verified pad {fpad} (pin {pid}:{tp['name']})")
                continue
            pnet = pcb_pads[fpad]
            tdir = str(tp["direction"])
            if tdir == "ground" and pnet != "GND":
                errors.append(f".kicad_pcb POWER/GND SWAP: {ref}.{fpad} ({tp['name']}) ground pin wired to {pnet!r}")
            if tdir in ("power_in", "power_out") and pnet == "GND":
                errors.append(f".kicad_pcb POWER/GND SWAP: {ref}.{fpad} ({tp['name']}) power pin shorted to GND")
    if truths_checked != set(truths.keys()):
        errors.append(f".kicad_pcb missed ComponentTruth MPNs: {sorted(set(truths) - truths_checked)}")

    # Verify SW1 2-state polarity chain directly on .kicad_pcb pads (SW1.2 -> U9.4 & U39.1 -> U39.6=CELL_USB_nOE -> U10.6)
    if not (
        pad_net_by_ref["SW1"].get("2") == "KILL_SW_CELL"
        and pad_net_by_ref["U9"].get("4") == "KILL_SW_CELL"
        and pad_net_by_ref["U39"].get("1") == "KILL_SW_CELL"
        and pad_net_by_ref["U39"].get("6") == "CELL_USB_nOE"
        and pad_net_by_ref["U10"].get("6") == "CELL_USB_nOE"
    ):
        errors.append(".kicad_pcb SW1 cellular kill-switch 2-state polarity chain violated (U39A inverter -> U10.OE_N)")

    # 11. [R2-4] Connected-conductor Kirchhoff G*V=I DC IR + symmetric same-layer F.Cu Kelvin sense check!
    ir_live = gen.compute_connected_dc_ir(pcb_text)
    dc_ir_results: dict[str, float | None] = {}
    kelvin_deltas: dict[str, float] = {}
    for p in ir_live["paths"]:
        sh = p["shunt"]
        dc_ir_results[sh] = p["r_pcb_total_mohm"]
        if not p["pass"]:
            errors.append(
                f".kicad_pcb [R2-4] DC IR failure on {sh} ({p['rail']}): "
                f"R_pcb={p['r_pcb_total_mohm']} mOhm (limit={p['r_pcb_limit_mohm']}), drop={p['v_drop_pct']}%"
            )
    for k in ir_live["kelvin_pairs"]:
        kelvin_deltas[k["shunt"]] = k["length_delta_mm"]
        if not k["pass"]:
            errors.append(
                f".kicad_pcb [R2-4] Kelvin sense failure on {k['shunt']}->{k['ina']}: "
                f"pre={k['pre']} post={k['post']} delta={k['length_delta_mm']} mm"
            )

    # 12. [R2-5] Independently transform EVERY embedded F.CrtYd from .kicad_pcb and assert 100% containment in 67/67 Keepout3D!
    keepouts = {k["refdes"]: k for k in mech.get("keepouts_3d", [])}
    if len(keepouts) != EXPECTED_KEEPOUT_COUNT:
        errors.append(f"mechanical-contract.json expected {EXPECTED_KEEPOUT_COUNT} Keepout3D boxes, got {len(keepouts)}")
    for k in mech.get("keepouts_3d", []):
        if set(k.keys()) != {"refdes", "bbox_mm", "layer"}:
            errors.append(f"mechanical-contract.json Keepout3D {k.get('refdes')} violates exact 3-field sculta_meta v1.0 shape")
    for ref, k in keepouts.items():
        kb = k["bbox_mm"]
        fp_info = fp_by_ref.get(ref)
        if not fp_info or not fp_info["crtyd_bbox_mm"]:
            errors.append(f"[R2-5] missing embedded F.CrtYd geometry in .kicad_pcb for Keepout3D {ref}")
            continue
        cb = fp_info["crtyd_bbox_mm"]
        if kb[0] > cb[0] + 0.02 or kb[1] > cb[1] + 0.02 or kb[3] < cb[2] - 0.02 or kb[4] < cb[3] - 0.02:
            errors.append(f"[R2-5] Keepout3D {ref} {kb} does not contain real embedded .kicad_pcb F.CrtYd {cb}")
    # Verify antenna keepouts clear J9-J11 overhang (y >= 58.0 mm)
    for ak in mech.get("antenna_keepouts", []):
        ab = ak.get("bbox_mm", [])
        if len(ab) != 6 or ab[1] < 58.0 - 1e-6 or ab[4] < 66.0 - 1e-6:
            errors.append(f"[R2-5] antenna_keepout {ak.get('id')} bbox {ab} must span y in [58.0, 66.0] mm to clear J9-J11 y_max=57.50")

    return {
        "u1_signal_microvias": u1_sig_uv,
        "total_microvias": sum(1 for vlst in vias_by_net.values() for v in vlst if v[0] == "micro"),
        "total_core_vias": sum(1 for vlst in vias_by_net.values() for v in vlst if v[0] == "blind"),
        "total_through_vias": sum(1 for vlst in vias_by_net.values() for v in vlst if v[0] == "through"),
        "segment_count": sum(len(v) for v in segs_by_net.values()),
        "zone_count": sum(len(v) for v in zones_by_net.values()),
        "gnd_areas_mm2": {k: round(v, 1) for k, v in gnd_areas.items()},
        "dc_ir_mohm": dc_ir_results,
        "kelvin_deltas_mm": kelvin_deltas,
        "c_vio_nom_uf": c_vio_nom_uf,
        "t_vio_discharge_ms": t_vio_discharge_ms,
        "u9_vout_v": u9_vout_v,
        "rx_layers": sorted(rx_layers),
        "keepouts_verified": len(keepouts),
    }


def load_all_truths() -> dict[str, dict[str, Any]]:
    truths: dict[str, dict[str, Any]] = {}
    for folder in (CARRIER_DIR / "truths", REL_DIR / "truths"):
        for p in sorted(folder.glob("*.component-truth.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            truths[d["mpn"]] = d
    return truths


def run_offline_checks(
    kicad_dir: Path,
    errors: list[str],
    check_manifest: bool = True,
    bom_override: dict[str, dict[str, Any]] | None = None,
    netlist_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # 1. Pinned image lock & runner
    lock = json.loads(IMAGE_LOCK.read_text(encoding="utf-8"))
    if lock.get("repo_digest") != EXPECTED_DIGEST or lock.get("kicad_cli_version") != EXPECTED_VERSION:
        errors.append("solvers/KICAD_IMAGE_LOCK.json digest or version mismatch")
    runner_txt = RUNNER_SH.read_text(encoding="utf-8")
    if EXPECTED_DIGEST not in runner_txt:
        errors.append("scripts/run_remote_kicad.sh missing pinned KiCad 9.0.9 digest")

    # 2. Private path leak check + .gitignore check
    gi_path = kicad_dir / ".gitignore"
    if not gi_path.is_file() or "out/" not in gi_path.read_text(encoding="utf-8"):
        errors.append("designs/phase4a-carrier/kicad/.gitignore missing out/")
    committed_files = [
        kicad_dir / f"{PROJECT_NAME}.kicad_pro",
        kicad_dir / f"{PROJECT_NAME}.kicad_sch",
        kicad_dir / f"{PROJECT_NAME}.kicad_pcb",
        kicad_dir / "openphone_phase4a.kicad_sym",
        kicad_dir / "fp-lib-table",
        kicad_dir / "sym-lib-table",
        kicad_dir / "footprint-provenance.json",
        kicad_dir / "erc-report.json",
        kicad_dir / "drc-report.json",
        kicad_dir / "fab-export-manifest.json",
        kicad_dir / "pcb-dc-ir-report.json",
        kicad_dir / "README.md",
    ]
    for p in committed_files:
        if not p.is_file():
            errors.append(f"missing required KiCad artifact: {p.name}")
            continue
        txt = p.read_text(encoding="utf-8")
        for tok in FORBIDDEN_PATH_TOKENS:
            if tok in txt:
                errors.append(f"private path token {tok!r} leaked into {p.name}")
    if errors:
        return {}

    bom_meta = bom_override if bom_override is not None else gen.parse_bom_yaml(BOM_YAML)
    bom_refs = set(bom_meta.keys())
    ballmap = json.loads(BALLMAP_JSON.read_text(encoding="utf-8"))
    plan = json.loads((REL_DIR / "placement-plan.json").read_text(encoding="utf-8"))
    mech = json.loads((REL_DIR / "mechanical-contract.json").read_text(encoding="utf-8"))
    netlist = netlist_override if netlist_override is not None else json.loads((REL_DIR / "netlist-spec.json").read_text(encoding="utf-8"))
    truths = load_all_truths()

    check_netlist_integrity(netlist, errors)

    pro_obj = json.loads((kicad_dir / f"{PROJECT_NAME}.kicad_pro").read_text(encoding="utf-8"))
    check_pro_baseline(pro_obj, errors)

    erc_obj = json.loads((kicad_dir / "erc-report.json").read_text(encoding="utf-8"))
    drc_obj = json.loads((kicad_dir / "drc-report.json").read_text(encoding="utf-8"))
    check_reports(erc_obj, drc_obj, errors)

    sch_stats = check_schematic((kicad_dir / f"{PROJECT_NAME}.kicad_sch").read_text(encoding="utf-8"), bom_refs, errors)
    pcb_stats = parse_and_check_pcb(
        (kicad_dir / f"{PROJECT_NAME}.kicad_pcb").read_text(encoding="utf-8"),
        bom_meta, ballmap, plan, mech, netlist, truths, errors,
    )

    if check_manifest:
        # Footprint provenance SHA-256 verification
        prov = json.loads((kicad_dir / "footprint-provenance.json").read_text(encoding="utf-8"))
        if prov.get("official_count") != EXPECTED_OFFICIAL_FP_COUNT or prov.get("custom_count") != EXPECTED_CUSTOM_FP_COUNT:
            errors.append(
                f"footprint-provenance.json expected {EXPECTED_OFFICIAL_FP_COUNT} official + {EXPECTED_CUSTOM_FP_COUNT} custom, "
                f"got {prov.get('official_count')}+{prov.get('custom_count')}"
            )
        for item in prov.get("official_footprints", []) + prov.get("custom_footprints", []):
            fp_p = kicad_dir / item["local_path"]
            if not fp_p.is_file():
                errors.append(f"missing footprint file: {item['local_path']}")
            elif raw_sha256(fp_p) != item["sha256"]:
                errors.append(f"footprint SHA-256 mismatch: {item['local_path']}")

        # fab-export-manifest.json & 213/213 CPL check (<= 0.01 mm vs placement-plan.json)
        man = json.loads((kicad_dir / "fab-export-manifest.json").read_text(encoding="utf-8"))
        for fn, meta in man.get("source_files", {}).items():
            sp = kicad_dir / fn
            if not sp.is_file() or raw_sha256(sp) != meta.get("sha256"):
                errors.append(f"fab-export-manifest.json source SHA-256 mismatch for {fn}")
        pl_by_ref = {p["refdes"]: p for p in plan["placements"]}
        cpl_rows = man.get("cpl_rows", [])
        cpl_refs = {r["refdes"] for r in cpl_rows}
        if cpl_refs != bom_refs:
            errors.append(f"fab-export-manifest.json CPL refdes mismatch ({len(cpl_refs)} vs {len(bom_refs)})")
        for r in cpl_rows:
            p = pl_by_ref.get(r["refdes"])
            if p:
                err = max(abs(float(r["pos_x_mm"]) - float(p["x_mm"])), abs(float(r["pos_y_mm"]) - float(p["y_mm"])))
                if err > 0.01:
                    errors.append(f"CPL position drift on {r['refdes']}: {err:.4f} mm > 0.01 mm")
        for a in man.get("artifacts", []):
            if not HEX64_RE.match(str(a.get("sha256", ""))) or not HEX64_RE.match(str(a.get("canonical_sha256", ""))):
                errors.append(f"invalid SHA-256 in fab-export-manifest.json for {a.get('path')}")

        # pcb-dc-ir-report.json parity check (R3-3 2D FD mesh method + mesh_validation)
        ir_doc = json.loads((kicad_dir / "pcb-dc-ir-report.json").read_text(encoding="utf-8"))
        if ir_doc.get("method") != "connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I":
            errors.append(
                f"pcb-dc-ir-report.json [R3-3] expected method 'connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I', got {ir_doc.get('method')!r}"
            )
        if ir_doc.get("source_pcb_sha256") != raw_sha256(kicad_dir / f"{PROJECT_NAME}.kicad_pcb"):
            errors.append("pcb-dc-ir-report.json source_pcb_sha256 mismatch")
        mv = ir_doc.get("mesh_validation", {})
        if not mv.get("all_pass") or len(mv.get("analytical_rectangles", [])) < 2 or len(mv.get("mesh_convergence", [])) < 2:
            errors.append("pcb-dc-ir-report.json [R3-3] missing or failing mesh_validation summary")
        if not ir_doc.get("all_pass") or len(ir_doc.get("paths", [])) != 4 or len(ir_doc.get("kelvin_pairs", [])) != 4:
            errors.append("pcb-dc-ir-report.json must pass all 4 monitored shunt paths and 4 Kelvin pairs")

    return {"sch": sch_stats, "pcb": pcb_stats}


def run_self_test() -> int:
    """Run 20 self-tests (18 negative mutations + 2 positive R3-3 mesh accuracy/convergence checks) covering R2-1..R2-7 & R3-1..R3-3."""
    with tempfile.TemporaryDirectory(prefix="phase4a_selftest_") as td:
        base = Path(td) / "base"
        shutil.copytree(KICAD_DIR, base, ignore=shutil.ignore_patterns("out"))

        # Baseline must pass
        base_errs: list[str] = []
        run_offline_checks(base, base_errs, check_manifest=False)
        if base_errs:
            print(f"[FAIL] self-test baseline unexpectedly failed: {base_errs}", file=sys.stderr)
            return 1

        def copy_case(name: str) -> Path:
            dst = Path(td) / name
            shutil.copytree(base, dst)
            return dst

        cases: list[tuple[str, str]] = []

        # 1. power_pin_not_driven = ignore
        c1 = copy_case("m1_ppnd")
        pro = json.loads((c1 / f"{PROJECT_NAME}.kicad_pro").read_text())
        pro["erc"]["rule_severities"]["power_pin_not_driven"] = "ignore"
        (c1 / f"{PROJECT_NAME}.kicad_pro").write_text(json.dumps(pro))
        e1: list[str] = []
        run_offline_checks(c1, e1, check_manifest=False)
        assert any("power_pin_not_driven" in x for x in e1), f"M1 missed: {e1}"
        cases.append(("power_pin_not_driven=ignore", e1[0]))

        # 2. track_dangling warning in DRC report
        c2 = copy_case("m2_dangling")
        drc = json.loads((c2 / "drc-report.json").read_text())
        drc["violations"].append({"type": "track_dangling", "severity": "warning", "description": "Track has unconnected end", "items": []})
        (c2 / "drc-report.json").write_text(json.dumps(drc))
        e2: list[str] = []
        run_offline_checks(c2, e2, check_manifest=False)
        assert any("track_dangling" in x for x in e2), f"M2 missed: {e2}"
        cases.append(("track_dangling_warning", e2[0]))

        # 3. Unjustified PWR_FLAG on directly-driven 1V8_AON
        c3 = copy_case("m3_pwrflag")
        sch = (c3 / f"{PROJECT_NAME}.kicad_sch").read_text()
        inject = (
            '\t(symbol (lib_id "openphone_phase4a:PWR_FLAG") (at 990.6 990.6 0) (unit 1)\n'
            '\t\t(property "Reference" "#FLG9999" (at 990.6 988.06 0) (effects (font (size 1.27 1.27))))\n'
            '\t)\n'
            '\t(global_label "1V8_AON" (shape passive) (at 990.6 990.6 0) (effects (font (size 1.016 1.016))))\n'
        )
        (c3 / f"{PROJECT_NAME}.kicad_sch").write_text(sch[:-2] + "\n" + inject + ")\n")
        e3: list[str] = []
        run_offline_checks(c3, e3, check_manifest=False)
        assert any("UNJUSTIFIED PWR_FLAG" in x and "1V8_AON" in x for x in e3), f"M3 missed: {e3}"
        cases.append(("unjustified_PWR_FLAG_1V8_AON", e3[0]))

        # 4. [R2-4] Narrow 0.075 mm series neck injected on VDD_CPU_BIG_0V85_PRE WHILE KEEPING POURED B.Cu ZONE INTACT!
        c4 = copy_case("m4_dcir_series_neck_with_zone_intact")
        pcb = (c4 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_nid = re.search(r'\(net (\d+) "VDD_CPU_BIG_0V85_PRE"\)', pcb)
        assert m_nid
        pre_nid = m_nid.group(1)
        # Keep the poured B.Cu zone 100% intact, but narrow BOTH U5.50/51 entry bridges (F.Cu 0.60mm + In1.Cu 0.70mm) to 0.075 mm!
        pcb_mut, n_sub1 = re.subn(
            rf'(\(segment \(start 101\.3 84\.375\) \(end 102\.05 84\.375\) )\(width 0\.6\)( \(layer "F\.Cu"\) \(net {pre_nid}\))',
            r'\1(width 0.075)\2',
            pcb,
        )
        pcb_mut, n_sub2 = re.subn(
            rf'(\(segment \(start 101\.42 84\.45\) \(end 102\.05 84\.45\) )\(width 0\.7\)( \(layer "In1\.Cu"\) \(net {pre_nid}\))',
            r'\1(width 0.075)\2',
            pcb_mut,
        )
        assert n_sub1 == 1 and n_sub2 == 1, f"M4 failed to locate U5.50/51 F.Cu/In1.Cu bridge segments (n_sub1={n_sub1}, n_sub2={n_sub2})"
        assert f'(zone (net {pre_nid}) (net_name "VDD_CPU_BIG_0V85_PRE")' in pcb_mut, "M4 must keep B.Cu poured zone intact!"
        (c4 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e4: list[str] = []
        run_offline_checks(c4, e4, check_manifest=False)
        assert any("DC IR failure on RS3" in x for x in e4), f"M4 missed: {e4}"
        cases.append(("R2-4_narrow_0.075mm_series_neck_with_zone_intact", e4[0]))

        # 5. [R2-6] AP_GNSS_UART_RX segment injected on In1.Cu
        c5 = copy_case("m5_gnss_in1cu")
        pcb = (c5 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_rx = re.search(r'\(net (\d+) "AP_GNSS_UART_RX"\)', pcb)
        assert m_rx
        rx_nid = m_rx.group(1)
        pcb_mut = pcb[:-2] + f'\n\t(segment (start 50.0 50.0) (end 60.0 50.0) (width 0.075) (layer "In1.Cu") (net {rx_nid}) (uuid "00000000-0000-0000-0000-000000000002"))\n)\n'
        (c5 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e5: list[str] = []
        run_offline_checks(c5, e5, check_manifest=False)
        assert any("AP_GNSS_UART_RX" in x and "In1.Cu" in x for x in e5), f"M5 missed: {e5}"
        cases.append(("R2-6_AP_GNSS_UART_RX_on_In1.Cu", e5[0]))

        # 6. [R2-6] AP_GNSS_UART_RX segment injected on B.Cu
        c6 = copy_case("m6_gnss_bcu")
        pcb = (c6 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        pcb_mut = pcb[:-2] + f'\n\t(segment (start 50.0 50.0) (end 60.0 50.0) (width 0.1) (layer "B.Cu") (net {rx_nid}) (uuid "00000000-0000-0000-0000-000000000003"))\n)\n'
        (c6 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e6: list[str] = []
        run_offline_checks(c6, e6, check_manifest=False)
        assert any("AP_GNSS_UART_RX" in x and "B.Cu" in x for x in e6), f"M6 missed: {e6}"
        cases.append(("R2-6_AP_GNSS_UART_RX_on_B.Cu", e6[0]))

        # 7. Power/GND swap on U1.H27 (VDD_LOGIC_1 -> GND)
        c7 = copy_case("m7_pwr_gnd_swap")
        pcb = (c7 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_gnd = re.search(r'\(net (\d+) "GND"\)', pcb)
        assert m_gnd
        gnd_nid = m_gnd.group(1)
        pcb_mut = re.sub(
            r'(\(pad "H27" (?:(?!\(pad ).)*?)\(net \d+ "VDD_LOGIC_0V75"\)',
            rf'\1(net {gnd_nid} "GND")',
            pcb,
            count=1,
            flags=re.S,
        )
        assert pcb_mut != pcb
        (c7 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e7: list[str] = []
        run_offline_checks(c7, e7, check_manifest=False)
        assert any("POWER/GND SWAP" in x and "U1.H27" in x for x in e7), f"M7 missed: {e7}"
        cases.append(("power_gnd_swap_U1.H27", e7[0]))

        # 8. SW1 polarity inversion (U10.6 -> KILL_SW_CELL bypassing U39A)
        c8 = copy_case("m8_sw1_polarity")
        pcb = (c8 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_ksc = re.search(r'\(net (\d+) "KILL_SW_CELL"\)', pcb)
        assert m_ksc
        ksc_nid = m_ksc.group(1)
        u10_pos = pcb.find('Reference" "U10"')
        assert u10_pos != -1
        tail = pcb[u10_pos:]
        tail_mut = re.sub(r'\(net \d+ "CELL_USB_nOE"\)', f'(net {ksc_nid} "KILL_SW_CELL")', tail, count=1)
        assert tail_mut != tail
        (c8 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb[:u10_pos] + tail_mut)
        e8: list[str] = []
        run_offline_checks(c8, e8, check_manifest=False)
        assert any("SW1 cellular kill-switch" in x for x in e8), f"M8 missed: {e8}"
        cases.append(("SW1_polarity_inversion", e8[0]))

        # 9. [R2-1] Signal net routed onto documented RK3588S Rev 1.1 ground ball (U1.AN37 -> KILL_SW_CELL)
        c9 = copy_case("m9_u1_sig_on_gnd_ball")
        pcb = (c9 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        pcb_mut = re.sub(
            r'(\(pad "AN37" (?:(?!\(pad ).)*?)\(net \d+ "GND"\)',
            rf'\1(net {ksc_nid} "KILL_SW_CELL")',
            pcb,
            count=1,
            flags=re.S,
        )
        assert pcb_mut != pcb
        (c9 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e9: list[str] = []
        run_offline_checks(c9, e9, check_manifest=False)
        assert any("[R2-1]" in x and "AN37" in x for x in e9), f"M9 missed: {e9}"
        cases.append(("R2-1_signal_on_U1_Rev1.1_ground_ball", e9[0]))

        # 10. [R2-2] U25.30 LPO_IN tied straight to always-on XTAL_32K_OUT (bypassing U42!)
        c10 = copy_case("m10_u25_always_on_lpo")
        pcb = (c10 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_x32 = re.search(r'\(net (\d+) "XTAL_32K_OUT"\)', pcb)
        assert m_x32
        x32_nid = m_x32.group(1)
        u25_pos = pcb.find('Reference" "U25"')
        assert u25_pos != -1
        tail = pcb[u25_pos:]
        tail_mut = re.sub(r'\(net \d+ "WIFI_LPO_32K"\)', f'(net {x32_nid} "XTAL_32K_OUT")', tail, count=1)
        assert tail_mut != tail
        (c10 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb[:u25_pos] + tail_mut)
        e10: list[str] = []
        run_offline_checks(c10, e10, check_manifest=False)
        assert any("[R2-2]" in x and "U25.30" in x for x in e10), f"M10 missed: {e10}"
        cases.append(("R2-2_U25_LPO_IN_direct_XTAL_32K_OUT", e10[0]))

        # 11. [R2-2] C7 capacitance inflated to 4.7 uF on VDD_WIFI_VIO_1V8 (> 4.7 uF total & > 1.02 ms discharge)
        c11 = copy_case("m11_c_vio_over_4.7uf")
        bom_mut = gen.parse_bom_yaml(BOM_YAML)
        bom_mut["C7"] = dict(bom_mut["C7"], value="4.7uF", description="4.7uF 0603 X5R")
        e11: list[str] = []
        run_offline_checks(c11, e11, check_manifest=False, bom_override=bom_mut)
        assert any("[R2-2]" in x and "VDD_WIFI_VIO_1V8" in x for x in e11), f"M11 missed: {e11}"
        cases.append(("R2-2_VDD_WIFI_VIO_1V8_over_4.7uF", e11[0]))

        # 12. [R2-3] U6.14 mandatory BAT terminal disconnected from VBAT_PACK
        c12 = copy_case("m12_u6_bat_unwired")
        pcb = (c12 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        u6_pos = pcb.find('Reference" "U6"')
        assert u6_pos != -1
        tail = pcb[u6_pos:]
        tail_mut = re.sub(
            r'(\(pad "14" (?:(?!\(pad ).)*?)\(net \d+ "VBAT_PACK"\)',
            r'\1(net 0 "")',
            tail,
            count=1,
            flags=re.S,
        )
        assert tail_mut != tail
        (c12 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb[:u6_pos] + tail_mut)
        e12: list[str] = []
        run_offline_checks(c12, e12, check_manifest=False)
        assert any("[R2-3]" in x and "U6.14" in x for x in e12), f"M12 missed: {e12}"
        cases.append(("R2-3_U6.14_BAT_disconnected", e12[0]))

        # 13. [R2-7] KILL_SW_CELL disconnected from physical TVS D3 (clear both pass-through pads on D3)
        c13 = copy_case("m13_d3_esd_disconnected")
        pcb = (c13 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        d3_pos = pcb.find('Reference" "D3"')
        assert d3_pos != -1
        d3_end = pcb.find("\n\t(footprint ", d3_pos)
        assert d3_end != -1
        d3_blk = pcb[d3_pos:d3_end]
        d3_mut = re.sub(r'\(net \d+ "KILL_SW_CELL"\)', '(net 0 "")', d3_blk)
        assert d3_mut != d3_blk
        (c13 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb[:d3_pos] + d3_mut + pcb[d3_end:])
        e13: list[str] = []
        run_offline_checks(c13, e13, check_manifest=False)
        assert any("[R2-7]" in x and "D3" in x and "KILL_SW_CELL" in x for x in e13), f"M13 missed: {e13}"
        cases.append(("R2-7_KILL_SW_CELL_disconnected_from_D3", e13[0]))

        # Shared canonical inputs for R3-1..R3-3 tests
        nl_orig = json.loads((REL_DIR / "netlist-spec.json").read_text(encoding="utf-8"))
        plan_orig = json.loads((REL_DIR / "placement-plan.json").read_text(encoding="utf-8"))
        intent_orig = json.loads((REL_DIR / "electrical-intent.json").read_text(encoding="utf-8"))
        bom_orig = gen.parse_bom_yaml(BOM_YAML)
        bom_refs_orig = set(bom_orig.keys())

        # 14. [R3-1] Stale/missing endpoint in netlist["nets"], mismatched nc_pin_count, and NC_* entry inside nets[]
        nl_stale = copy.deepcopy(nl_orig)
        nl_stale["nets"][0]["pins"].append("U1.ZZ99_STALE")
        nl_stale["nc_pin_count"] = int(nl_stale["nc_pin_count"]) + 1
        nl_stale["nets"].append({"name": "NC_BOGUS_NET", "pins": ["U26.14"]})
        e14_k: list[str] = []
        check_netlist_integrity(nl_stale, e14_k)
        assert any("[R3-1]" in x and "endpoint mismatch" in x for x in e14_k), f"M14a kicad missed stale endpoint: {e14_k}"
        assert any("[R3-1]" in x and "nc_pin_count" in x for x in e14_k), f"M14b kicad missed nc_pin_count: {e14_k}"
        assert any("[R3-1]" in x and "NC_BOGUS_NET" in x for x in e14_k), f"M14c kicad missed NC_* in nets[]: {e14_k}"
        e14_s: list[str] = []
        stage_a.check_netlist_and_truths(bom_refs_orig, intent_orig, nl_stale, e14_s)
        assert any("[R3-1]" in x for x in e14_s), f"M14 stage_a missed: {e14_s}"
        cases.append(("R3-1_netlist_stale_endpoint_nc_count_and_NC_entry", e14_k[0]))

        # 15. [R3-2] Omit U35.14 (VCCB) in build_resolved_components & validators
        nl_omit_u35 = copy.deepcopy(nl_orig)
        for comp in nl_omit_u35["components"]:
            if comp["refdes"] == "U35":
                comp["pins"] = [p for p in comp["pins"] if str(p["pin_id"]) != "14"]
        m15_gen_msg = ""
        try:
            gen.build_resolved_components(plan_orig, nl_omit_u35, bom_orig, KICAD_DIR)
            raise AssertionError("M15: build_resolved_components unexpectedly accepted omitted U35.14 (VCCB)")
        except (ValueError, RuntimeError) as exc:
            m15_gen_msg = str(exc)
            assert "U35" in m15_gen_msg and "14" in m15_gen_msg, f"M15 wrong generator error: {m15_gen_msg}"
        e15_k: list[str] = []
        check_netlist_integrity(nl_omit_u35, e15_k)
        assert any("[R3-2]" in x and "U35.14" in x for x in e15_k), f"M15 kicad check missed U35.14: {e15_k}"
        e15_s: list[str] = []
        stage_a.check_netlist_and_truths(bom_refs_orig, intent_orig, nl_omit_u35, e15_s)
        assert any("[R3-2]" in x and "U35.14" in x for x in e15_s), f"M15 stage_a missed U35.14: {e15_s}"
        cases.append(("R3-2_omit_U35.14_VCCB_rejected", m15_gen_msg))

        # 16. [R3-2] Mark U35.8 (OE) no_connect=true while keeping net="WIFI_UART_OE"
        nl_u35_oe = copy.deepcopy(nl_orig)
        for comp in nl_u35_oe["components"]:
            if comp["refdes"] == "U35":
                for p in comp["pins"]:
                    if str(p["pin_id"]) == "8":
                        p["no_connect"] = True
                        assert p.get("net") == "WIFI_UART_OE"
        m16_gen_msg = ""
        try:
            gen.build_resolved_components(plan_orig, nl_u35_oe, bom_orig, KICAD_DIR)
            raise AssertionError("M16: build_resolved_components unexpectedly accepted contradictory U35.8 no_connect=true")
        except (ValueError, RuntimeError) as exc:
            m16_gen_msg = str(exc)
            assert "U35" in m16_gen_msg and "WIFI_UART_OE" in m16_gen_msg, f"M16 wrong generator error: {m16_gen_msg}"
        e16_k: list[str] = []
        check_netlist_integrity(nl_u35_oe, e16_k)
        assert any("[R3-2]" in x and "U35.8" in x and "contradictory" in x for x in e16_k), f"M16 kicad missed: {e16_k}"
        e16_s: list[str] = []
        stage_a.check_netlist_and_truths(bom_refs_orig, intent_orig, nl_u35_oe, e16_s)
        assert any("[R3-2]" in x and "U35.8" in x and "contradictory" in x for x in e16_s), f"M16 stage_a missed: {e16_s}"
        cases.append(("R3-2_U35.8_OE_no_connect_with_WIFI_UART_OE_rejected", m16_gen_msg))

        # 17. [R3-2] Mark U33.15 (EN_N) no_connect=true with active net AND disconnect U33.15 & U34.15 on physical PCB
        nl_u33_en = copy.deepcopy(nl_orig)
        for comp in nl_u33_en["components"]:
            if comp["refdes"] == "U33":
                for p in comp["pins"]:
                    if str(p["pin_id"]) == "15":
                        p["no_connect"] = True
        try:
            gen.build_resolved_components(plan_orig, nl_u33_en, bom_orig, KICAD_DIR)
            raise AssertionError("M17a: build_resolved_components unexpectedly accepted U33.15 no_connect=true")
        except (ValueError, RuntimeError) as exc:
            assert "U33" in str(exc), f"M17a wrong generator error: {exc}"
        e17_nl: list[str] = []
        check_netlist_integrity(nl_u33_en, e17_nl)
        assert any("[R3-2]" in x and "U33.15" in x for x in e17_nl), f"M17a kicad netlist missed U33.15: {e17_nl}"

        c17 = copy_case("m17_u33_u34_en_disconnected")
        pcb = (c17 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        for uref in ("U33", "U34"):
            pos = pcb.find(f'Reference" "{uref}"')
            assert pos != -1
            end = pcb.find("\n\t(footprint ", pos)
            assert end != -1
            blk = pcb[pos:end]
            blk_mut, nsub = re.subn(
                r'(\(pad "15" (?:(?!\(pad ).)*?)\(net \d+ "[^"]+"\)',
                r'\1(net 0 "")',
                blk,
                count=1,
                flags=re.S,
            )
            assert nsub == 1, f"M17b failed to disconnect {uref}.15 on PCB"
            pcb = pcb[:pos] + blk_mut + pcb[end:]
        (c17 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb)
        e17_pcb: list[str] = []
        run_offline_checks(c17, e17_pcb, check_manifest=False)
        assert any("U33.15" in x for x in e17_pcb) and any("U34.15" in x for x in e17_pcb), f"M17b PCB check missed U33.15/U34.15: {e17_pcb}"
        cases.append(("R3-2_U33.15_U34.15_EN_N_nc_and_pcb_disconnect_rejected", e17_pcb[0]))

        # 18. [R3-3] Analytical uniform-rectangle accuracy (3.0x0.20mm and 10.0x2.0mm match R_sq * L / W within < 1%)
        r_sq = (1.7e-8 / 35e-6) * 1e3
        rect_msgs: list[str] = []
        for r_label, L_mm, W_mm in [("3.0x0.20mm", 3.0, 0.20), ("10.0x2.0mm", 10.0, 2.0)]:
            poly = [(0.0, 0.0), (L_mm, 0.0), (L_mm, W_mm), (0.0, W_mm)]
            cells, m_edges, gx, gy, cid = gen.build_zone_fd_mesh(poly, [(0.0, W_mm / 2.0), (L_mm, W_mm / 2.0)], mesh_h_max_scale=1.0)
            src_n, dst_n = len(cells), len(cells) + 1
            edges = list(m_edges)
            nx_g = len(gx) - 1
            for ix, iy, _px, _py, cdx, cdy in cells:
                c_idx = cid[(ix, iy)]
                if ix == 0:
                    edges.append((src_n, c_idx, r_sq * (0.5 * cdx) / cdy))
                if ix == nx_g - 1:
                    edges.append((c_idx, dst_n, r_sq * (0.5 * cdx) / cdy))
            r_num = gen._solve_nodal_r_mohm(edges, [src_n], [dst_n])
            r_ana = r_sq * (L_mm / W_mm)
            err_pct = abs(r_num - r_ana) / r_ana * 100.0
            assert err_pct < 1.0, f"M18 analytical error too large on {r_label}: num={r_num:.4f} vs ana={r_ana:.4f} ({err_pct:.3f}%)"
            rect_msgs.append(f"{r_label}:{r_num:.4f}mOhm(err={err_pct:.4f}%)")
        cases.append(("R3-3_analytical_uniform_rectangles_under_1pct", ", ".join(rect_msgs)))

        # 19. [R3-3] Mesh convergence check (mesh_h_max_scale=1.0 vs 0.5 on RS3 and RS4 agree within < 10% and both <= 4.50 mOhm)
        pcb_base_txt = (base / f"{PROJECT_NAME}.kicad_pcb").read_text(encoding="utf-8")
        ir_1x = gen.compute_connected_dc_ir(pcb_base_txt, mesh_h_max_scale=1.0, target_shunts={"RS3", "RS4"})
        ir_05x = gen.compute_connected_dc_ir(pcb_base_txt, mesh_h_max_scale=0.5, target_shunts={"RS3", "RS4"})
        p1m = {p["shunt"]: p["r_pcb_total_mohm"] for p in ir_1x["paths"]}
        p05m = {p["shunt"]: p["r_pcb_total_mohm"] for p in ir_05x["paths"]}
        conv_msgs: list[str] = []
        for sh in ("RS3", "RS4"):
            r1, r05 = p1m[sh], p05m[sh]
            assert r1 is not None and r05 is not None and r1 <= 4.50 and r05 <= 4.50, f"M19 {sh} exceeded 4.50 mOhm: 1x={r1}, 0.5x={r05}"
            delta_pct = abs(r1 - r05) / max(r05, 1e-9) * 100.0
            assert delta_pct < 10.0, f"M19 {sh} mesh convergence delta {delta_pct:.2f}% >= 10%"
            conv_msgs.append(f"{sh}:{r1:.3f}/{r05:.3f}mOhm({delta_pct:.2f}%)")
        cases.append(("R3-3_mesh_convergence_1.0x_vs_0.5x_RS3_RS4", ", ".join(conv_msgs)))

        # 20. [R3-3] Codex 3.0x0.20mm carved-corridor pour mutation on RS3 B.Cu (segments intact -> R_pcb > 4.50 mOhm!)
        c20 = copy_case("m20_codex_carved_corridor_rs3_bcu")
        pcb = (c20 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_z = re.search(
            r'\(zone \(net \d+\) \(net_name "VDD_CPU_BIG_0V85_PRE"\) \(layer "B\.Cu"\).*?\(filled_polygon.*?\n\t\t\)\n\t\)',
            pcb,
            re.S,
        )
        assert m_z is not None, "M20 failed to locate VDD_CPU_BIG_0V85_PRE B.Cu zone"
        # Two copper islands covering RS3.1 and U5.50/51 joined strictly by a 3.0 mm long x 0.20 mm wide carved corridor!
        dumbbell_pts = [
            (87.5, 82.5), (91.0, 82.5), (91.0, 84.4), (94.0, 84.4),
            (94.0, 82.5), (103.5, 82.5), (103.5, 86.5), (94.0, 86.5),
            (94.0, 84.6), (91.0, 84.6), (91.0, 86.0), (87.5, 86.0),
        ]
        pts_str = " ".join(f"(xy {x} {y})" for x, y in dumbbell_pts)
        mut_zone = re.sub(
            r'\(filled_polygon.*?\n\t\t\)',
            f'(filled_polygon (layer "B.Cu") (pts {pts_str})\n\t\t)',
            m_z.group(0),
            flags=re.S,
        )
        pcb_mut = pcb[:m_z.start()] + mut_zone + pcb[m_z.end():]
        (c20 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e20: list[str] = []
        run_offline_checks(c20, e20, check_manifest=False)
        assert any("DC IR failure on RS3" in x for x in e20), f"M20 carved corridor missed: {e20}"
        cases.append(("R3-3_codex_3.0x0.20mm_carved_corridor_RS3_B.Cu", e20[0]))

        for name, msg in cases:
            tag = "[PASS positive]" if name in ("R3-3_analytical_uniform_rectangles_under_1pct", "R3-3_mesh_convergence_1.0x_vs_0.5x_RS3_RS4") else "[PASS negative]"
            print(f"  {tag} {name}: {msg}")
        print(f"[PASS] check_phase4a_kicad.py --self-test ({len(cases)}/20 tests passed: 18 negative mutations rejected + 2 R3-3 mesh proofs)")
        return 0


def run_remote_checks(errors: list[str], remote_host: str | None = None) -> dict[str, Any]:
    host_args = ["--host", remote_host] if remote_host else []
    # 1. Verify pinned kicad-cli version on remote host
    v_res = subprocess.run([str(RUNNER_SH), *host_args, "--version"], cwd=REPO_ROOT, capture_output=True, text=True)
    if v_res.returncode != 0 or v_res.stdout.strip() != EXPECTED_VERSION:
        err_msg = v_res.stderr.strip()
        errors.append(
            f"remote kicad-cli --version failed or mismatch: rc={v_res.returncode} "
            f"out={v_res.stdout.strip()!r} err={err_msg!r}"
        )
        return {}

    # 2. Verify all 42 official footprints SHA-256 directly against /usr/share/kicad/footprints inside pinned container!
    out_dir = KICAD_DIR / "out"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    remote_sh = """
set -euo pipefail
mkdir -p /work/out/gerbers /work/out/drill /work/out/ipc2581 /work/out/cpl
python3 - <<'PY'
import copy
import hashlib, json
from pathlib import Path
prov = json.loads(Path("/work/footprint-provenance.json").read_text())
mismatches = []
for f in prov["official_footprints"]:
    cp = Path(f["container_path"])
    if not cp.is_file():
        mismatches.append(f"missing:{cp}")
        continue
    h = hashlib.sha256(cp.read_bytes()).hexdigest()
    if h != f["sha256"]:
        mismatches.append(f"sha_mismatch:{cp}")
Path("/work/out/fp-sha-check.json").write_text(json.dumps({"checked": len(prov["official_footprints"]), "mismatches": mismatches}))
PY
kicad-cli sch erc --format json --severity-all --output /work/out/erc-report.json /work/openphone-v1-phase4a.kicad_sch
kicad-cli pcb drc --format json --severity-all --all-track-errors --schematic-parity --output /work/out/drc-report.json /work/openphone-v1-phase4a.kicad_pcb
kicad-cli pcb export gerbers \
  --layers "F.Cu,In1.Cu,In2.Cu,In3.Cu,In4.Cu,In5.Cu,In6.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.SilkS,B.SilkS,Edge.Cuts" \
  --output /work/out/gerbers/ /work/openphone-v1-phase4a.kicad_pcb
kicad-cli pcb export drill \
  --format excellon --drill-origin absolute --excellon-units mm \
  --excellon-separate-th --generate-map --map-format gerberx2 \
  --output /work/out/drill/ /work/openphone-v1-phase4a.kicad_pcb
kicad-cli pcb export ipc2581 \
  --output /work/out/ipc2581/openphone-v1-phase4a.xml /work/openphone-v1-phase4a.kicad_pcb
kicad-cli pcb export pos \
  --format csv --units mm --side front --use-drill-file-origin \
  --output /work/out/cpl/openphone-v1-phase4a-cpl.csv /work/openphone-v1-phase4a.kicad_pcb
"""
    res = subprocess.run(
        [str(RUNNER_SH), *host_args, "--workdir", str(KICAD_DIR), "--pull-dir", str(out_dir), "--pull-subpath", "out", "--", "bash", "-c", remote_sh],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    if res.returncode != 0:
        errors.append(f"remote live verification failed (rc={res.returncode}): {res.stderr[:400]}")
        return {}

    fp_chk = json.loads((out_dir / "fp-sha-check.json").read_text(encoding="utf-8"))
    if fp_chk["checked"] != EXPECTED_OFFICIAL_FP_COUNT or fp_chk["mismatches"]:
        errors.append(f"remote official footprint SHA-256 check failed: {fp_chk}")

    live_erc = json.loads((out_dir / "erc-report.json").read_text(encoding="utf-8"))
    live_drc = json.loads((out_dir / "drc-report.json").read_text(encoding="utf-8"))
    check_reports(live_erc, live_drc, errors, label_prefix="[remote live] ")

    # Compare all live exported fab artifacts against fab-export-manifest.json
    man = json.loads((KICAD_DIR / "fab-export-manifest.json").read_text(encoding="utf-8"))
    expected_arts = {a["path"]: a for a in man["artifacts"]}
    live_arts = {}
    for p in sorted(out_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(out_dir).as_posix()
        if rel in ("erc-report.json", "drc-report.json", "fp-sha-check.json"):
            continue
        live_arts[rel] = {"sha256": raw_sha256(p), "canonical_sha256": canonical_sha256(p)}

    if set(live_arts.keys()) != set(expected_arts.keys()):
        errors.append(f"remote live artifact set mismatch: missing={sorted(set(expected_arts)-set(live_arts))}, extra={sorted(set(live_arts)-set(expected_arts))}")
    else:
        for rel, exp in expected_arts.items():
            got = live_arts[rel]
            if exp["kind"] == "cpl" and got["sha256"] != exp["sha256"]:
                errors.append(f"remote live CPL raw SHA-256 mismatch: {got['sha256']} != {exp['sha256']}")
            if got["canonical_sha256"] != exp["canonical_sha256"]:
                errors.append(f"remote live canonical SHA-256 mismatch on {rel}: {got['canonical_sha256']} != {exp['canonical_sha256']}")

    # Clean temporary out/ directory so working tree stays clean
    shutil.rmtree(out_dir, ignore_errors=True)
    return {"official_fps_verified": fp_chk["checked"], "live_artifacts_verified": len(live_arts)}


def main() -> int:
    ap = argparse.ArgumentParser(description="Hardened validator for Phase 4a Rev A.2 KiCad 9 8L HDI release")
    ap.add_argument("--self-test", action="store_true", help="Run 20 self-tests (18 negative mutations + 2 R3-3 mesh proofs)")
    ap.add_argument("--remote", action="store_true", help="Also run live ERC/DRC/fab/CPL/footprint-SHA checks on remote KiCad container host")
    ap.add_argument("--host", default=None, help="Remote SSH host forwarded to scripts/run_remote_kicad.sh (default: $CG_KICAD_HOST / $CG_SOLVER_HOST)")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    errors: list[str] = []
    stats = run_offline_checks(KICAD_DIR, errors, check_manifest=True)
    remote_stats: dict[str, Any] = {}
    if args.remote and not errors:
        remote_stats = run_remote_checks(errors, remote_host=args.host)

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    pcb_s = stats["pcb"]
    sch_s = stats["sch"]
    ir = pcb_s["dc_ir_mohm"]
    kd = pcb_s["kelvin_deltas_mm"]
    extra = (
        f", remote live: {remote_stats['official_fps_verified']}/{EXPECTED_OFFICIAL_FP_COUNT} official FP SHAs + "
        f"{remote_stats['live_artifacts_verified']} fab artifacts canonical-SHA & CPL raw-SHA verified"
        if args.remote else ""
    )
    print(
        f"[PASS] Phase 4a Rev A.2 KiCad 9 8L HDI valid "
        f"(213/213 BOM + 4 MH, 1253/1253 Rev 1.1 U1 balls, 0 ERC err/warn, 0 DRC err/warn/unconn/parity, "
        f"PWR_FLAGs={len(sch_s['pwr_flags'])}, U42+C_VIO={pcb_s['c_vio_nom_uf']}uF/{pcb_s['t_vio_discharge_ms']}ms, "
        f"U9={pcb_s['u9_vout_v']}V, U6=13/13+L4/C71/C72, ESD=9/9(D1-D4), Keepout3D={pcb_s['keepouts_verified']}/{EXPECTED_KEEPOUT_COUNT}, "
        f"GNSS_RX={pcb_s['rx_layers']}, U1 VIPPO={pcb_s['u1_signal_microvias']} sig uV, "
        f"uV={pcb_s['total_microvias']}, coreV={pcb_s['total_core_vias']}, thruV={pcb_s['total_through_vias']}, "
        f"segs={pcb_s['segment_count']}, zones={pcb_s['zone_count']} [L2/L7 GND={pcb_s['gnd_areas_mm2']}], "
        f"G*V=I DC IR mOhm: RS1={ir['RS1']} RS2={ir['RS2']} RS3={ir['RS3']} RS4={ir['RS4']}, "
        f"Kelvin delta mm: RS1={kd['RS1']} RS2={kd['RS2']} RS3={kd['RS3']} RS4={kd['RS4']}{extra})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
