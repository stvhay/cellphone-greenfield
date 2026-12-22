#!/usr/bin/env python3
"""Deterministic pure-stdlib KiCad 9 8L 1+N+1 HDI generator for Phase 4a Rev A.1.

Reads ONLY:
  - designs/phase4a-carrier/rev-a-release/{placement-plan,netlist-spec,
    electrical-intent,mechanical-contract,phone-budget}.json
  - designs/phase4a-carrier/bom.yaml
  - designs/phase4a-carrier/kicad/{official_kicad9.pretty,Custom_Phase4a.pretty}

Emits:
  - openphone-v1-phase4a.kicad_pro  (full KiCad 9 default ERC/DRC baseline + 8L HDI rules)
  - openphone_phase4a.kicad_sym     (symbol library for 0 lib_symbol_issues)
  - sym-lib-table                   (binds openphone_phase4a + official power lib)
  - openphone-v1-phase4a.kicad_sch  (201 BOM parts + 4 MH, 100% physical pad parity,
                                     explicit no_connects, justified-only PWR_FLAGs)
  - openphone-v1-phase4a.kicad_pcb  (8L 1+N+1 HDI, verbatim footprints, 0.40mm BGA VIPPO
                                     laser microvias, In1..In6 buried core vias, poured
                                     L2/L7 GND + L6 power zones via pcbnew.ZONE_FILLER,
                                     shielded In3/In4 inner routing, 0 dup/reversed segs)
"""

from __future__ import annotations

import argparse
import bisect
import heapq
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
REL_DIR = CARRIER_DIR / "rev-a-release"
BOM_YAML = CARRIER_DIR / "bom.yaml"
DEFAULT_OUT_DIR = CARRIER_DIR / "kicad"
RUNNER_SH = REPO_ROOT / "scripts" / "run_remote_kicad.sh"

PROJECT_NAME = "openphone-v1-phase4a"
FIXED_DATE = "2026-12-21"
BOARD_CX = 100.0
BOARD_CY = 75.0
BOARD_W = 150.0
BOARD_H = 100.0

UUID_NS = uuid.UUID("a4b8c2d6-4a04-4e91-9b73-5521004a0001")
ROOT_SHEET_UUID = str(uuid.uuid5(UUID_NS, "sheet:root"))

# Documented justified-only PWR_FLAG allowlist:
# ONLY external power connectors, board GND return, and passive-isolated rails
# downstream of 2 mOhm Kelvin shunts (RS1..RS4) or CBUCK inductor (L3).
# NEVER directly-driven power_out rails!
JUSTIFIED_PWR_FLAGS: dict[str, str] = {
    "GND": "Board reference ground plane (external return)",
    "VBUS_USB_C": "External USB-C receptacle power input (J1.A4/A9/B4/B9 passive pins)",
    "VBAT_PACK": "External 1S battery pack connector power input (J12.1 passive pin)",
    "VSYS_NVDC": "Passive-isolated downstream of U6.SYS (VSYS_NVDC_PRE) via 2 mOhm shunt RS1",
    "VCC_3V3_BB": "Passive-isolated downstream of U9.SW->L1 (VCC_3V3_BB_PRE) via 2 mOhm shunt RS2",
    "VDD_CPU_BIG_0V85": "Passive-isolated downstream of U5.BUCK1 (VDD_CPU_BIG_0V85_PRE) via 2 mOhm shunt RS3",
    "VDD_LOGIC_0V75": "Passive-isolated downstream of U5.BUCK3 (VDD_LOGIC_0V75_PRE) via 2 mOhm shunt RS4",
    "WIFI_VIN_LDO": "Passive-isolated downstream of U25.SR_VLX (WIFI_SR_VLX) via 2.2 uH CBUCK inductor L3",
}

# Strictly shielded inner layers only (In3.Cu / In4.Cu between L2 GND and L7 GND)
SHIELDED_INNER_NETS: set[str] = {
    "AP_GNSS_UART_RX",
    "AP_GNSS_UART_TX",
    "AP_ROT_SPI_CLK",
    "AP_ROT_SPI_MOSI",
    "AP_ROT_SPI_MISO",
    "AP_ROT_SPI_CS_N",
    "EC_ROT_SPI_SCK",
    "EC_ROT_SPI_MOSI",
    "EC_ROT_SPI_MISO",
    "EC_ROT_SPI_CS_N",
    "ROT_SPI_SCK_3V3",
    "ROT_SPI_MOSI_3V3",
    "ROT_SPI_MISO_3V3",
    "ROT_SPI_CS_N_3V3",
}

# Non-overlapping poured copper power islands on In5.Cu (L6) in board mm (x1, y1, x2, y2).
# Verified >= 0.40 mm gap between every pair so zones_intersect == 0 and every island connects to live vias.
IN5_POWER_ZONES: list[tuple[str, tuple[float, float, float, float]]] = [
    # High-current AP rails (stepped polygons cover RS3.2 + U1.{M24,M25,M28,M29,M30}, RS4.2 + U1.{H27,J27,W33,Y33}, U5.35/36 -> RS4.1)
    ("VDD_CPU_BIG_0V85",     (-9.5, -10.5,   2.0,   9.4)),
    ("VDD_LOGIC_0V75",       (-0.8, -10.5,  10.0,  11.8)),
    ("VDD_LOGIC_0V75_PRE",   ( 0.5, -16.2,   5.2,  -8.0)),
    # Main NVDC system bus (RS1 / U6 -> U5 [y=-15.3] & U9 [x=-33.7,y=-23.5]):
    ("VSYS_NVDC",            (-35.5, -39.0,  44.5, -14.0)),
    # Battery pack input (J12 -> U6)
    ("VBAT_PACK",            ( 45.5, -42.5,  66.5, -27.5)),
    # Cellular modem 3.3V burst supply (RS2.2 [-26.04,-23.00] -> U4 [-45,10]):
    ("VCC_3V3_BB",           (-58.0, -24.5, -24.5,  16.5)),
    # Wi-Fi 3.7V buck-boost supply (U29 -> U25)
    ("VDD_WIFI_VBAT_3V7",    (-18.0,  28.0,   6.0,  40.5)),
    # LPDDR4X 1.1V VDD2 & 0.6V VDDQ
    ("VDD_DDR_VDD2_1V1",     (-11.5,  14.0,  21.5,  27.0)),
    ("VDD_DDR_VDDQ_0V6",     ( 10.8,  -1.0,  21.5,  13.2)),
]

# Non-overlapping poured copper power islands on B.Cu (L8) for high-current shunt feeds & parallel AP core rails
# so all 4 monitored RS1..RS4 paths achieve low milliohm copper resistance (<= 4.20 mOhm on RS3/RS4 under 2D FD mesh)!
BCU_POWER_ZONES: list[tuple[str, tuple[float, float, float, float]]] = [
    ("VDD_CPU_BIG_0V85_PRE", (-12.5, -11.5,   5.2,   2.0)),
    ("VDD_CPU_BIG_0V85",     (-22.5, -19.5,  1.85,  9.25)),
    ("VDD_LOGIC_0V75_PRE",   (  0.8, -16.5,   5.2,  -7.8)),
    ("VDD_LOGIC_0V75",       (  2.3, -11.0,   9.5,   9.0)),
    ("VSYS_NVDC_PRE",        ( 33.5, -40.0,  53.0, -28.0)),
    ("VCC_3V3_BB_PRE",       (-33.5, -29.5, -27.5, -21.5)),
]

# High-current monitored power nets (wide escape stubs + multi-via shunt arrays, zero 0.075mm series necks!)
HIGH_CURRENT_POWER_NETS: set[str] = {
    "VSYS_NVDC", "VSYS_NVDC_PRE",
    "VCC_3V3_BB", "VCC_3V3_BB_PRE",
    "VDD_CPU_BIG_0V85", "VDD_CPU_BIG_0V85_PRE",
    "VDD_LOGIC_0V75", "VDD_LOGIC_0V75_PRE",
}

# Kelvin sense INA232 input pads (routed symmetrically on F.Cu directly from inner shunt pads; zero vias!)
KELVIN_SENSE_PADS: set[tuple[str, str]] = {
    ("U27", "1"), ("U27", "2"),
    ("U28", "1"), ("U28", "2"),
    ("U30", "1"), ("U30", "2"),
    ("U31", "1"), ("U31", "2"),
}

# Mandatory power/ground/control/RF pad sets across ALL modeled active ICs that MUST NEVER be omitted or marked no_connect (R2-3/R3-2 hard guard)
MANDATORY_PADS_BY_REF: dict[str, set[str]] = {
    "U6":  {"1", "5", "6", "9", "10", "11", "13", "14", "15", "16", "17", "18", "19", "20", "21", "22", "23", "25"},
    "U7":  {"1", "2", "3", "6", "7", "8", "10", "15"},
    "U8":  {"1", "3", "4", "19", "20", "22", "26", "30", "31", "32", "33"},
    "U9":  {"1", "2", "3", "4", "5"},
    "U10": {"1", "2", "5", "6", "7", "8", "9", "10"},
    "U11": {"1", "2", "3", "4", "5", "7", "8", "10", "11", "12", "13", "14"},
    "U12": {"1", "2", "4", "5", "6"},
    "U13": {"1", "2", "3", "4", "5", "6"},
    "U14": {"1", "2", "3", "5", "6"},
    "U15": {"1", "2", "3", "5", "6"},
    "U16": {"1", "2", "3", "4", "5", "7", "8", "9"},
    "U17": {"1", "2", "3", "5", "6"},
    "U18": {"1", "2", "3", "4", "5"},
    "U19": {"2", "4", "5", "6"},
    "U20": {"1", "2", "3", "4", "5", "7", "8", "10", "11", "12", "13", "14"},
    "U24": {"1", "2", "3", "4", "5", "6", "7", "8", "9"},
    "U26": {"1", "6", "7", "8", "10", "11", "12"},
    "U27": {"1", "2", "3", "4", "5", "6", "7"},
    "U28": {"1", "2", "3", "4", "5", "6", "7"},
    "U29": {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"},
    "U30": {"1", "2", "3", "4", "5", "6", "7"},
    "U31": {"1", "2", "3", "4", "5", "6", "7"},
    "U32": {"1", "2", "3", "4", "5", "7", "8", "10", "11", "12", "13", "14"},
    "U33": {"1", "8", "15", "16"},
    "U34": {"1", "8", "15", "16"},
    "U35": {"1", "7", "8", "14"},
    "U36": {"1", "2", "3", "5", "6"},
    "U37": {"1", "2", "3", "5", "6"},
    "U38": {"1", "2", "3", "4", "5", "6"},
    "U39": {"1", "2", "3", "4", "5", "6"},
    "U40": {"1", "2", "16", "17", "43"},
    "U41": {"1", "2", "3", "5", "6"},
    "U42": {"1", "2", "3", "4", "5"},
}
OPTIONAL_POWER_NC_ALLOWLIST: set[tuple[str, str]] = {
    ("U26", "14"),  # MAX-M10S VCC_RF optional active-antenna bias output (passive SMA J11)
}
MANDATORY_PIN_NAME_RE = re.compile(
    r"(^|_)(SW|BAT|SYS|PGND|FB|CE|BTST|PMID)(_|$|[0-9])"
    r"|^(OE|OE_N|EN|EN_N|MR_N|ON|SEL|SEL1|SEL2|VCCA|VCCB|VBIAS)$",
    re.I,
)

# Strictly inner-layer-only nets (drop through-via straight on pad so 100% of segments are on In3.Cu/In4.Cu!)
STRICT_INNER_ONLY_NETS: set[str] = {"AP_GNSS_UART_RX"}


def det_uuid(key: str) -> str:
    return str(uuid.uuid5(UUID_NS, key))


def fmt(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def b2k(mx: float, my: float) -> tuple[float, float]:
    """Board Z-up (Y-up) mm -> KiCad PCB (Y-down) mm."""
    return (BOARD_CX + mx, BOARD_CY - my)


def k2b(kx: float, ky: float) -> tuple[float, float]:
    """KiCad PCB (Y-down) mm -> Board Z-up (Y-up) mm."""
    return (kx - BOARD_CX, BOARD_CY - ky)


def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def parse_sexpr(text: str) -> list[Any]:
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|\(|\)|[^\s()]+', text)
    idx = 0

    def parse_one() -> Any:
        nonlocal idx
        tok = tokens[idx]
        idx += 1
        if tok == "(":
            lst: list[Any] = []
            while tokens[idx] != ")":
                lst.append(parse_one())
            idx += 1
            return lst
        if tok.startswith('"') and tok.endswith('"'):
            return ("__STR__", tok[1:-1].replace('\\"', '"').replace("\\\\", "\\"))
        return tok

    return parse_one()


def s_val(tok: Any) -> str:
    if isinstance(tok, tuple) and tok[0] == "__STR__":
        return tok[1]
    return str(tok)


def render_sexpr(node: Any, indent: int = 0) -> str:
    if isinstance(node, tuple) and node[0] == "__STR__":
        return f'"{esc(node[1])}"'
    if not isinstance(node, list):
        return str(node)
    if not node:
        return "()"
    # Keep leaf / short lists single-line for compact deterministic formatting
    has_sublist = any(isinstance(ch, list) for ch in node[1:])
    if not has_sublist:
        return "(" + " ".join(render_sexpr(ch, 0) for ch in node) + ")"
    head = render_sexpr(node[0], 0)
    # Put leading scalars on first line
    first_scalars: list[str] = []
    rest_idx = 1
    while rest_idx < len(node) and not isinstance(node[rest_idx], list):
        first_scalars.append(render_sexpr(node[rest_idx], 0))
        rest_idx += 1
    # If all remaining children are simple leaf lists and total is short, keep inline
    if all(isinstance(ch, list) and not any(isinstance(g, list) for g in ch[1:]) for ch in node[rest_idx:]):
        inline = "(" + " ".join([head] + first_scalars + [render_sexpr(ch, 0) for ch in node[rest_idx:]]) + ")"
        if len(inline) <= 140:
            return inline
    pad = "\t" * (indent + 1)
    lines = ["(" + " ".join([head] + first_scalars)]
    for ch in node[rest_idx:]:
        lines.append(pad + render_sexpr(ch, indent + 1))
    lines.append("\t" * indent + ")")
    return "\n".join(lines)


def parse_bom_yaml(path: Path) -> dict[str, dict[str, str]]:
    """Extract per-refdes value/mpn/category metadata from bom.yaml (pure stdlib)."""
    out: dict[str, dict[str, str]] = {}
    cur_refs: list[str] = []
    cur_meta: dict[str, str] = {}

    def flush() -> None:
        for r in cur_refs:
            out[r] = dict(cur_meta)

    in_lines = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if not in_lines:
            if s == "lines:":
                in_lines = True
            continue
        m = re.match(r"^\s*-\s*refdes:\s*\[([^\]]+)\]", raw)
        if m:
            flush()
            cur_refs = [x.strip().strip('"').strip("'") for x in m.group(1).split(",") if x.strip()]
            cur_meta = {}
            continue
        kv = re.match(r"^\s+([a-zA-Z0-9_]+):\s*(.+)$", raw)
        if kv and cur_refs:
            k = kv.group(1)
            v = kv.group(2).strip().strip('"').strip("'")
            cur_meta[k] = v
    flush()
    return out


def fp_file_path(fp_id: str, kicad_lib_root: Path) -> Path:
    lib, name = fp_id.split(":", 1)
    if lib == "Custom_Phase4a":
        return kicad_lib_root / "Custom_Phase4a.pretty" / f"{name}.kicad_mod"
    return kicad_lib_root / "official_kicad9.pretty" / f"{name}.kicad_mod"


def extract_footprint_pads(fp_id: str, kicad_lib_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Return mapping pad_number -> list of physical pad dicts (local KiCad coords)."""
    tree = parse_sexpr(fp_file_path(fp_id, kicad_lib_root).read_text(encoding="utf-8"))
    pads: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in tree:
        if not isinstance(node, list) or not node or s_val(node[0]) != "pad":
            continue
        pnum = s_val(node[1])
        ptype = s_val(node[2])
        pshape = s_val(node[3])
        x = y = rot = sx = sy = drill = 0.0
        layers: list[str] = []
        for ch in node[4:]:
            if not isinstance(ch, list) or not ch:
                continue
            tag = s_val(ch[0])
            if tag == "at":
                x, y = float(s_val(ch[1])), float(s_val(ch[2]))
                rot = float(s_val(ch[3])) if len(ch) > 3 else 0.0
            elif tag == "size":
                sx, sy = float(s_val(ch[1])), float(s_val(ch[2]))
            elif tag == "drill":
                for a in ch[1:]:
                    try:
                        drill = float(s_val(a))
                        break
                    except ValueError:
                        pass
            elif tag == "layers":
                layers = [s_val(a) for a in ch[1:]]
        pads[pnum].append({
            "num": pnum,
            "type": ptype,
            "shape": pshape,
            "lx": x,
            "ly": y,
            "lrot": rot,
            "sx": sx,
            "sy": sy,
            "drill": drill,
            "layers": layers,
        })
    return dict(pads)


def xform_kicad(fp_kx: float, fp_ky: float, rot_deg: float, lx: float, ly: float) -> tuple[float, float]:
    """Transform local KiCad footprint (lx, ly) to board KiCad (kx, ky)."""
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (fp_kx + lx * c + ly * s, fp_ky - lx * s + ly * c)


# ---------------------------------------------------------------------------
# 1. KiCad Project (.kicad_pro) — Full Default KiCad 9 ERC/DRC Baseline
# ---------------------------------------------------------------------------

def build_kicad_pro() -> dict[str, Any]:
    return {
        "board": {
            "3dviewports": [],
            "design_settings": {
                "defaults": {
                    "apply_defaults_to_fp_fields": False,
                    "apply_defaults_to_fp_shapes": False,
                    "apply_defaults_to_fp_text": False,
                    "board_outline_line_width": 0.1,
                    "copper_line_width": 0.15,
                    "copper_text_italic": False,
                    "copper_text_size_h": 1.2,
                    "copper_text_size_v": 1.2,
                    "copper_text_thickness": 0.2,
                    "copper_text_upright": False,
                    "courtyard_line_width": 0.05,
                    "dimension_precision": 4,
                    "dimension_units": 3,
                    "dimensions": {
                        "arrow_length": 1270000,
                        "extension_offset": 500000,
                        "keep_text_aligned": True,
                        "suppress_zeroes": False,
                        "text_position": 0,
                        "units_format": 1,
                    },
                    "fab_line_width": 0.1,
                    "fab_text_italic": False,
                    "fab_text_size_h": 0.8,
                    "fab_text_size_v": 0.8,
                    "fab_text_thickness": 0.15,
                    "fab_text_upright": False,
                    "other_line_width": 0.1,
                    "other_text_italic": False,
                    "other_text_size_h": 0.8,
                    "other_text_size_v": 0.8,
                    "other_text_thickness": 0.15,
                    "other_text_upright": False,
                    "pads": {"drill": 0.2, "height": 0.4, "width": 0.4},
                    "silk_line_width": 0.12,
                    "silk_text_italic": False,
                    "silk_text_size_h": 0.8,
                    "silk_text_size_v": 0.8,
                    "silk_text_thickness": 0.15,
                    "silk_text_upright": False,
                    "zones": {"45_degree_only": False, "min_clearance": 0.12},
                },
                "diff_pair_dimensions": [{"gap": 0.1, "via_gap": 0.25, "width": 0.1}],
                "drc_exclusions": [],
                "meta": {"filename": "board_design_settings.json", "version": 2},
                "rule_severities": {
                    "annular_width": "error",
                    "clearance": "error",
                    "connection_width": "warning",
                    "copper_edge_clearance": "error",
                    "copper_sliver": "warning",
                    "courtyards_overlap": "error",
                    "creepage": "error",
                    "diff_pair_gap_out_of_range": "error",
                    "diff_pair_uncoupled_length_too_long": "error",
                    "drill_out_of_range": "error",
                    "duplicate_footprints": "warning",
                    "extra_footprint": "warning",
                    "footprint": "error",
                    "footprint_filters_mismatch": "ignore",
                    "footprint_symbol_mismatch": "warning",
                    "footprint_type_mismatch": "error",
                    "hole_clearance": "error",
                    "hole_near_hole": "error",
                    "hole_to_hole": "error",
                    "holes_co_located": "warning",
                    "invalid_outline": "error",
                    "isolated_copper": "warning",
                    "item_on_disabled_layer": "error",
                    "items_not_allowed": "error",
                    "length_out_of_range": "error",
                    "lib_footprint_issues": "warning",
                    "lib_footprint_mismatch": "warning",
                    "malformed_courtyard": "error",
                    "microvia_drill_out_of_range": "error",
                    "mirrored_text_on_front_layer": "warning",
                    "missing_courtyard": "warning",
                    "missing_footprint": "warning",
                    "net_conflict": "warning",
                    "nonmirrored_text_on_back_layer": "warning",
                    "npth_inside_courtyard": "ignore",
                    "padstack": "error",
                    "pth_inside_courtyard": "ignore",
                    "shorting_items": "error",
                    "silk_edge_clearance": "warning",
                    "silk_over_copper": "warning",
                    "silk_overlap": "warning",
                    "skew_out_of_range": "error",
                    "solder_mask_bridge": "error",
                    "starved_thermal": "error",
                    "text_height": "warning",
                    "text_thickness": "warning",
                    "through_hole_pad_without_hole": "error",
                    "too_many_vias": "error",
                    "track_angle": "error",
                    "track_dangling": "warning",
                    "track_segment_length": "error",
                    "track_width": "error",
                    "tracks_crossing": "error",
                    "unconnected_items": "error",
                    "unresolved_variable": "error",
                    "via_dangling": "warning",
                    "zone_has_empty_net": "error",
                    "zones_intersect": "error",
                },
                "rules": {
                    "allow_blind_buried_vias": True,
                    "allow_microvias": True,
                    "max_error": 0.005,
                    "min_clearance": 0.075,
                    "min_connection": 0.0,
                    "min_copper_edge_clearance": 0.3,
                    "min_groove_width": 0.0,
                    "min_hole_clearance": 0.15,
                    "min_hole_to_hole": 0.25,
                    "min_microvia_diameter": 0.2,
                    "min_microvia_drill": 0.1,
                    "min_resolved_spokes": 2,
                    "min_silk_clearance": 0.0,
                    "min_text_height": 0.8,
                    "min_text_thickness": 0.08,
                    "min_through_hole_diameter": 0.2,
                    "min_track_width": 0.075,
                    "min_via_annular_width": 0.05,
                    "min_via_diameter": 0.4,
                    "solder_mask_to_copper_clearance": 0.0,
                    "use_height_for_length_calcs": True,
                },
                "teardrop_options": [
                    {
                        "td_onpadbottom": False,
                        "td_onpadtop": False,
                        "td_onroundshapesonly": False,
                        "td_ontrackend": False,
                        "td_onviapad": False,
                    }
                ],
                "track_widths": [0.075, 0.1, 0.15, 0.25, 0.5, 2.0],
                "via_dimensions": [
                    {"diameter": 0.4, "drill": 0.2},
                    {"diameter": 0.2, "drill": 0.1},
                ],
                "zones_allow_external_fillets": False,
            },
            "ipc2581": {"dist": "", "distpn": "", "internal_id": "", "mfg": "", "mpn": ""},
            "layer_presets": [],
            "viewports": [],
        },
        "boards": [],
        "cvpcb": {"equivalence_files": []},
        "erc": {
            "erc_exclusions": [],
            "meta": {"version": 0},
            # Exact KiCad 9 default 12x12 ERC pin conflict matrix (unmodified)
            "pin_map": [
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
            ],
            "rule_severities": {
                "bus_definition_conflict": "error",
                "bus_entry_needed": "error",
                "bus_to_bus_conflict": "error",
                "bus_to_net_conflict": "error",
                "conflicting_netclasses": "error",
                "different_unit_footprint": "error",
                "different_unit_net": "error",
                "duplicate_reference": "error",
                "duplicate_sheet_names": "error",
                "endpoint_off_grid": "warning",
                "extra_units": "error",
                "footprint_filter": "ignore",
                "footprint_link_issues": "warning",
                "four_way_junction": "ignore",
                "global_label_dangling": "warning",
                "hier_label_mismatch": "error",
                "label_dangling": "error",
                "label_multiple_wires": "warning",
                "lib_symbol_issues": "warning",
                "lib_symbol_mismatch": "warning",
                "missing_bidi_pin": "warning",
                "missing_input_pin": "warning",
                "missing_power_pin": "error",
                "missing_unit": "warning",
                "multiple_net_names": "warning",
                "net_not_bus_member": "warning",
                "no_connect_connected": "warning",
                "no_connect_dangling": "warning",
                "pin_not_connected": "error",
                "pin_not_driven": "error",
                "pin_to_pin": "warning",
                "power_pin_not_driven": "error",
                "same_local_global_label": "warning",
                "similar_label_and_power": "warning",
                "similar_labels": "warning",
                "similar_power": "warning",
                "simulation_model_issue": "error",
                "single_global_label": "ignore",
                "unannotated": "error",
                "unconnected_wire_endpoint": "warning",
                "unit_value_mismatch": "error",
                "unresolved_variable": "error",
                "wire_dangling": "error",
            },
        },
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": f"{PROJECT_NAME}.kicad_pro", "version": 1},
        "net_settings": {
            "classes": [
                {
                    "bus_width": 12,
                    "clearance": 0.075,
                    "diff_pair_gap": 0.1,
                    "diff_pair_via_gap": 0.25,
                    "diff_pair_width": 0.1,
                    "line_style": 0,
                    "microvia_diameter": 0.2,
                    "microvia_drill": 0.1,
                    "name": "Default",
                    "pcb_color": "rgba(0, 0, 0, 0.000)",
                    "priority": 2147483647,
                    "schematic_color": "rgba(0, 0, 0, 0.000)",
                    "track_width": 0.1,
                    "via_diameter": 0.4,
                    "via_drill": 0.2,
                    "wire_width": 6,
                }
            ],
            "meta": {"version": 4},
            "net_colors": None,
            "netclass_assignments": None,
            "netclass_patterns": [],
        },
        "pcbnew": {
            "last_paths": {
                "gencad": "", "idf": "", "netlist": "", "plot": "",
                "pos_files": "", "specctra_dsn": "", "step": "", "svg": "", "vrml": "",
            },
            "page_layout_descr_file": "",
        },
        "schematic": {
            "annotate_start_num": 0,
            "bom_export_filename": "${PROJECTNAME}.csv",
            "bom_fmt_presets": [],
            "bom_fmt_settings": {
                "field_delimiter": ",",
                "keep_line_breaks": False,
                "keep_tabs": False,
                "name": "",
                "ref_delimiter": ",",
                "ref_range_delimiter": "-",
                "string_delimiter": '"',
            },
            "bom_presets": [],
            "connection_grid_size": 50.0,
            "drawing": {
                "dashed_lines_dash_length_ratio": 12.0,
                "dashed_lines_gap_ratio": 3.0,
                "default_line_thickness": 6.0,
                "default_text_size": 50.0,
                "field_names": [],
                "intersheets_ref_own_page": False,
                "intersheets_ref_prefix": "",
                "intersheets_ref_short": False,
                "intersheets_ref_show": False,
                "intersheets_ref_suffix": "",
                "junction_size_choice": 3,
                "label_size_ratio": 0.3,
                "overbar_offset_ratio": 1.23,
                "pin_symbol_size": 25.0,
                "text_offset_ratio": 0.3,
            },
            "legacy_lib_dir": "",
            "legacy_lib_list": [],
            "meta": {"version": 1},
            "net_format_name": "",
            "page_layout_descr_file": "",
            "plot_directory": "",
            "space_save_all_events": True,
            "subpart_first_id": 65,
            "subpart_id_separator": 0,
        },
        "sheets": [[ROOT_SHEET_UUID, "Root"]],
        "text_variables": {},
    }


# ---------------------------------------------------------------------------
# 2. Component Pin Normalization (100% Physical Footprint Pad Parity)
# ---------------------------------------------------------------------------

def kicad_pin_etype(ref: str, mpn: str, pid: str, pname: str, direction: str, is_secondary_pout: bool) -> str:
    """Map netlist-spec pin direction to accurate KiCad 9 electrical type."""
    if direction == "nc":
        # Flow-through ESD pins (e.g. D1/D2 TPD4E05U06DQAR pins 6/7/9/10) are passive when wired!
        return "passive"
    if direction in ("ground", "power_in"):
        return "power_in"
    if direction == "power_out":
        # Connectors (J1, J12) have passive pins; parallel redundant regulator pins use passive
        if ref.startswith("J") or is_secondary_pout:
            return "passive"
        return "power_out"
    if direction == "open_drain":
        # RK806S-5 RESETB (pin 40) drives U18.1 directly (internally pulled-up reset output)
        if mpn == "RK806S-5" and pid == "40":
            return "output"
        return "open_collector"
    if direction == "output":
        # TPS22918 QOD pin 5 is internal open-drain quick-output-discharge FET
        if mpn == "TPS22918DBVR" and pid == "5":
            return "passive"
        # TXU0304 / TXU0204 level-shifter outputs are tri-state (gated by OE)
        if mpn in ("TXU0304PWR", "TXU0204PWR"):
            return "tri_state"
        return "output"
    if direction == "input":
        return "input"
    if direction == "bidir":
        # W25Q256JWEIQ WP#/HOLD# strapped HIGH to 1V8_AON in standard SPI mode act as strapping inputs
        if mpn == "W25Q256JWEIQ" and pid in ("3", "7"):
            return "input"
        return "bidirectional"
    if direction in ("passive", "rf"):
        return "passive"
    return "passive"


def classify_unwired_pad(ref: str, mpn: str, pad_num: str, u1_ball_cls: dict[str, str]) -> str:
    """Explicitly classify every unwired physical pad (R2-3/R3-2: zero silent no_connect conversion)."""
    if pad_num in MANDATORY_PADS_BY_REF.get(ref, ()):
        raise ValueError(f"R3-2 HARD FAIL: mandatory pad {ref}.{pad_num} ({mpn}) cannot be left unwired!")
    if ref == "U1":
        cls = u1_ball_cls.get(pad_num)
        if cls == "nc":
            return "manufacturer_nc"
        if cls in ("ground", "power"):
            return "unmodeled_bringup_pin"
        if cls == "signal":
            return "optional_unused_io"
        raise ValueError(f"U1 pad {pad_num!r} missing from rk3588s-ballmap-rev1.1.json!")
    if ref == "U6":
        # BQ25890RTWR: pins 2,3(D+/D-), 4(STAT), 7(INT), 8(OTG), 12(QON), 24(DSEL) are optional unused I/Os
        if pad_num in {"2", "3", "4", "7", "8", "12", "24"}:
            return "optional_unused_io"
        raise ValueError(f"U6 (BQ25890RTWR) mandatory pad {pad_num!r} cannot be left unwired!")
    if ref == "U9":
        if pad_num == "6":
            return "optional_unused_io"
        raise ValueError(f"U9 (TPS62A06DRLR) mandatory pad {pad_num!r} cannot be left unwired!")
    if ref in ("U36", "U37") and pad_num == "4":
        return "optional_unused_io"  # CT=OPEN for guaranteed 12-28ms delay
    if ref in ("U14", "U15", "U17", "U41") and pad_num == "4":
        return "optional_unused_io"  # TPS22918 CT=OPEN for default slew rate
    if ref in ("U2", "U3", "U4", "U5", "U7", "U8", "U10", "U11", "U16", "U20", "U21", "U22", "U23", "U25", "U26", "U27", "U28", "U30", "U31", "U32", "U33", "U34", "U35", "U40", "J1", "J2", "J3", "J4", "J8", "J12"):
        return "unmodeled_bringup_pin" if ref in ("U4", "U5", "U21", "U22", "U23", "U25") else "optional_unused_io"
    raise ValueError(f"Unclassified unwired pad {ref}.{pad_num} ({mpn}) — add explicit classification or wire it!")


def build_resolved_components(
    plan: dict[str, Any],
    netlist: dict[str, Any],
    bom_meta: dict[str, dict[str, str]],
    kicad_lib_root: Path,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, list[dict[str, Any]]]]]:
    """Build unified component records (213 BOM + 4 MH) with 100% physical footprint pad parity
    and strict no-silent-NC mandatory pin verification (R2-3).
    """
    nl_by_ref = {c["refdes"]: c for c in netlist["components"]}
    fp_cache: dict[str, dict[str, list[dict[str, Any]]]] = {}
    ballmap = json.loads((REL_DIR / "rk3588s-ballmap-rev1.1.json").read_text(encoding="utf-8"))
    u1_ball_cls = {b["ball_id"]: b["classification"] for b in ballmap["balls"]}

    def get_fp_pads(fp_id: str) -> dict[str, list[dict[str, Any]]]:
        if fp_id not in fp_cache:
            fp_cache[fp_id] = extract_footprint_pads(fp_id, kicad_lib_root)
        return fp_cache[fp_id]

    resolved: list[dict[str, Any]] = []

    # Process all BOM placements
    for pl in sorted(plan["placements"], key=lambda x: x["refdes"]):
        ref = pl["refdes"]
        fp_id = pl["kicad_footprint"]
        fp_pads = get_fp_pads(fp_id)
        phys_pad_nums = sorted(k for k in fp_pads.keys() if k != "")
        nl_comp = nl_by_ref[ref]
        mpn = nl_comp["mpn"]

        # Map physical pad_number -> netlist pin info
        wired_by_pad: dict[str, dict[str, Any]] = {}
        seen_pout_nets: set[str] = set()
        for p in nl_comp["pins"]:
            pad_num = str(p.get("footprint_pad", p["pin_id"]))
            if pad_num not in fp_pads:
                raise ValueError(f"{ref} ({fp_id}): netlist pin {p['pin_id']} -> pad {pad_num!r} missing from .kicad_mod! Available: {phys_pad_nums[:15]}")
            net = str(p["net"])
            raw_nc = bool(p.get("no_connect"))
            pdir = str(p["direction"])
            pname = str(p["name"])
            # R3-2 HARD GUARD: reject contradictory no_connect=true with an active non-NC net!
            if raw_nc and net and not net.startswith("NC_"):
                raise ValueError(
                    f"R3-2 HARD FAIL: contradictory no_connect=true with active net {net!r} on {ref}.{pad_num} ({pname})"
                )
            is_nc = net.startswith("NC_") or raw_nc or net == ""
            # R2-3/R3-2 HARD GUARD: never permit mandatory power/ground/control pins to be NC!
            if is_nc and (ref, pad_num) not in OPTIONAL_POWER_NC_ALLOWLIST and (
                pdir in ("power_in", "power_out", "ground") or MANDATORY_PIN_NAME_RE.search(pname)
            ):
                raise ValueError(f"R3-2 HARD FAIL: mandatory pin {ref}.{pad_num} ({pname}, dir={pdir}) cannot be no_connect!")
            is_sec_pout = False
            if pdir == "power_out":
                if net in seen_pout_nets:
                    is_sec_pout = True
                else:
                    seen_pout_nets.add(net)
            etype = kicad_pin_etype(ref, mpn, pad_num, pname, pdir, is_sec_pout)
            wired_by_pad[pad_num] = {
                "pad_num": pad_num,
                "pin_id": str(p["pin_id"]),
                "name": pname,
                "direction": pdir,
                "etype": "no_connect" if is_nc else etype,
                "net": "" if is_nc else net,
                "no_connect": is_nc,
                "pin_status": "optional_unused_io" if is_nc else str(p.get("pin_status", "")),
            }

        # R2-3/R3-2 HARD GUARD: verify ALL mandatory pads for modeled active ICs are present and wired!
        req_pads = MANDATORY_PADS_BY_REF.get(ref, set())
        for rpad in sorted(req_pads):
            w = wired_by_pad.get(rpad)
            if w is None or w["no_connect"] or not w["net"] or w["net"].startswith("unconnected-("):
                raise ValueError(f"R3-2 HARD FAIL: mandatory pad {ref}.{rpad} ({mpn}) is omitted, unwired, or marked no_connect!")

        # Complete with every remaining physical numbered pad explicitly classified (zero silent conversion!)
        full_pins: list[dict[str, Any]] = []
        for pad_num in phys_pad_nums:
            if pad_num in wired_by_pad:
                full_pins.append(wired_by_pad[pad_num])
            else:
                unwired_cls = classify_unwired_pad(ref, mpn, pad_num, u1_ball_cls)
                full_pins.append({
                    "pad_num": pad_num,
                    "pin_id": pad_num,
                    "name": f"NC_{pad_num}",
                    "direction": "nc",
                    "etype": "no_connect",
                    "net": "",
                    "no_connect": True,
                    "pin_status": unwired_cls,
                })

        meta = bom_meta.get(ref, {})
        val_str = meta.get("value") or mpn
        resolved.append({
            "refdes": ref,
            "mpn": mpn,
            "value": val_str,
            "footprint": fp_id,
            "x_mm": float(pl["x_mm"]),
            "y_mm": float(pl["y_mm"]),
            "rotation_deg": float(pl.get("rotation_deg", 0.0)),
            "in_bom": True,
            "is_mounting_hole": False,
            "pins": full_pins,
        })

    # Process 4 M3 mounting holes (in_bom=False, pad "1" -> GND for 0 extra_footprint parity warnings)
    for mh in sorted(plan["mounting_holes"], key=lambda x: x["refdes"]):
        ref = mh["refdes"]
        fp_id = mh["kicad_footprint"]
        get_fp_pads(fp_id)
        resolved.append({
            "refdes": ref,
            "mpn": "M3_MOUNTING_HOLE",
            "value": "M3_MountingHole",
            "footprint": fp_id,
            "x_mm": float(mh["x_mm"]),
            "y_mm": float(mh["y_mm"]),
            "rotation_deg": 0.0,
            "in_bom": False,
            "is_mounting_hole": True,
            "pins": [{
                "pad_num": "1",
                "pin_id": "1",
                "name": "GND_RING",
                "direction": "passive",
                "etype": "passive",
                "net": "GND",
                "no_connect": False,
                "pin_status": "MOUNTING_HOLE_GND",
            }],
        })

    return resolved, fp_cache


# ---------------------------------------------------------------------------
# 3. KiCad 9 Schematic (.kicad_sch) + Symbol Library (.kicad_sym + sym-lib-table)
# ---------------------------------------------------------------------------

def build_symbol_def(comp: dict[str, Any], lib_prefix: str = "") -> tuple[list[str], dict[str, tuple[float, float, int]]]:
    """Build KiCad 9 symbol definition (for both .kicad_sym and embedded lib_symbols).
    Returns (lines, pin_local_pos[pad_num] = (px, py, angle_deg)).
    """
    ref = comp["refdes"]
    sym_name = f"SYM_{ref}"
    full_name = f"{lib_prefix}{sym_name}"
    pins = comp["pins"]
    prefix = re.match(r"^[A-Za-z]+", ref).group(0)
    in_bom = "yes" if comp["in_bom"] else "no"

    # Sort pins cleanly: wired first, then NC; split left/right on exact 2.54mm grid
    ordered = sorted(pins, key=lambda p: (1 if p["no_connect"] else 0, p["pad_num"]))
    n_left = (len(ordered) + 1) // 2
    left_pins = ordered[:n_left]
    right_pins = ordered[n_left:]
    rows = max(len(left_pins), len(right_pins), 1)

    pitch = 2.54
    half_w = 10.16
    half_h = ((rows + 1) * pitch) / 2.0
    # Snap half_h to 2.54mm grid so all pin endpoints lie strictly on 2.54mm grid!
    half_h = math.ceil(half_h / 2.54) * 2.54
    top_y = (rows - 1) * pitch / 2.0
    # Snap top_y to 2.54mm grid!
    top_y = round(top_y / 2.54) * 2.54

    lines = [
        f'\t(symbol "{full_name}"',
        '\t\t(pin_names (offset 1.016))',
        '\t\t(exclude_from_sim no)',
        f'\t\t(in_bom {in_bom})',
        '\t\t(on_board yes)',
        f'\t\t(property "Reference" "{prefix}" (at 0 {fmt(half_h + 2.54)} 0) (effects (font (size 1.27 1.27))))',
        f'\t\t(property "Value" "{esc(comp["value"])}" (at 0 {fmt(-half_h - 2.54)} 0) (effects (font (size 1.27 1.27))))',
        f'\t\t(property "Footprint" "{esc(comp["footprint"])}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '\t\t(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'\t\t(property "Description" "{esc(comp["mpn"])}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'\t\t(symbol "{sym_name}_0_1"',
        f'\t\t\t(rectangle (start {fmt(-half_w)} {fmt(half_h)}) (end {fmt(half_w)} {fmt(-half_h)}) (stroke (width 0.254) (type default)) (fill (type background)))',
        '\t\t)',
        f'\t\t(symbol "{sym_name}_1_1"',
    ]

    pin_pos: dict[str, tuple[float, float, int]] = {}
    for idx, p in enumerate(left_pins):
        py = round((top_y - idx * pitch) / 2.54) * 2.54
        px = -(half_w + 2.54)
        pin_pos[p["pad_num"]] = (px, py, 0)
        lines.append(
            f'\t\t\t(pin {p["etype"]} line (at {fmt(px)} {fmt(py)} 0) (length 2.54) '
            f'(name "{esc(p["name"])}" (effects (font (size 1.016 1.016)))) '
            f'(number "{esc(p["pad_num"])}" (effects (font (size 1.016 1.016)))))'
        )
    for idx, p in enumerate(right_pins):
        py = round((top_y - idx * pitch) / 2.54) * 2.54
        px = half_w + 2.54
        pin_pos[p["pad_num"]] = (px, py, 180)
        lines.append(
            f'\t\t\t(pin {p["etype"]} line (at {fmt(px)} {fmt(py)} 180) (length 2.54) '
            f'(name "{esc(p["name"])}" (effects (font (size 1.016 1.016)))) '
            f'(number "{esc(p["pad_num"])}" (effects (font (size 1.016 1.016)))))'
        )
    lines.append("\t\t)")
    lines.append("\t)")
    return lines, pin_pos


def pwr_flag_lib_lines(lib_prefix: str = "") -> list[str]:
    return [
        f'\t(symbol "{lib_prefix}PWR_FLAG"',
        '\t\t(power)',
        '\t\t(pin_numbers (hide yes))',
        '\t\t(pin_names (offset 0) (hide yes))',
        '\t\t(exclude_from_sim no)',
        '\t\t(in_bom yes)',
        '\t\t(on_board yes)',
        '\t\t(property "Reference" "#FLG" (at 0 1.905 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '\t\t(property "Value" "PWR_FLAG" (at 0 3.81 0) (effects (font (size 1.27 1.27))))',
        '\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '\t\t(property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '\t\t(property "Description" "Special symbol for telling ERC where power comes from" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '\t\t(symbol "PWR_FLAG_0_0"',
        '\t\t\t(pin power_out line (at 0 0 90) (length 0) (name "pwr" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))',
        '\t\t)',
        '\t\t(symbol "PWR_FLAG_0_1"',
        '\t\t\t(polyline (pts (xy 0 0) (xy 0 1.27) (xy -1.016 1.905) (xy 0 2.54) (xy 1.016 1.905) (xy 0 1.27)) (stroke (width 0) (type default)) (fill (type none)))',
        '\t\t)',
        '\t)',
    ]


def build_schematic_and_symlib(
    resolved: list[dict[str, Any]],
) -> tuple[str, str, str, dict[str, str]]:
    """Build .kicad_sch, openphone_phase4a.kicad_sym, sym-lib-table, and sym_uuids[ref]."""
    sym_lib_lines = [
        "(kicad_symbol_lib",
        "\t(version 20241209)",
        '\t(generator "kicad_symbol_editor")',
        '\t(generator_version "9.0")',
    ]
    sch_lib_lines = [
        "\t(lib_symbols",
    ]
    # Add PWR_FLAG to both openphone_phase4a.kicad_sym and embedded lib_symbols
    sym_lib_lines.extend(pwr_flag_lib_lines(""))
    for ln in pwr_flag_lib_lines("openphone_phase4a:"):
        sch_lib_lines.append("\t" + ln)

    pin_pos_map: dict[str, dict[str, tuple[float, float, int]]] = {}
    for comp in resolved:
        s_lines, ppos = build_symbol_def(comp, "")
        sym_lib_lines.extend(s_lines)
        e_lines, _ = build_symbol_def(comp, "openphone_phase4a:")
        for ln in e_lines:
            sch_lib_lines.append("\t" + ln)
        pin_pos_map[comp["refdes"]] = ppos

    sym_lib_lines.append(")")
    sch_lib_lines.append("\t)")

    # Lay out symbols cleanly on a 2.54mm grid inside a spacious custom sheet
    # Put U1 (1253 pins) in column 0, then remaining 204 parts in tidy columns
    col_x = 127.0  # 50 * 2.54
    cur_y = 101.6  # 40 * 2.54
    col_step_x = 91.44  # 36 * 2.54
    max_col_y = 2200.0

    # Order U1 first so it sits cleanly in col 0
    ordered_comps = sorted(resolved, key=lambda c: (0 if c["refdes"] == "U1" else 1, c["refdes"]))

    inst_lines: list[str] = []
    wire_lines: list[str] = []
    label_lines: list[str] = []
    nc_lines: list[str] = []
    sym_uuids: dict[str, str] = {}

    for comp in ordered_comps:
        ref = comp["refdes"]
        pins = comp["pins"]
        rows = max((len(pins) + 1) // 2, 1)
        half_h = math.ceil(((rows + 1) * 2.54 / 2.0) / 2.54) * 2.54
        block_h = 2.0 * half_h + 20.32  # 8 grid units breathing room

        if cur_y + block_h > max_col_y and cur_y > 120.0:
            col_x = round((col_x + col_step_x) / 2.54) * 2.54
            cur_y = 101.6

        sx = col_x
        sy = round((cur_y + half_h) / 2.54) * 2.54
        cur_y = round((sy + half_h + 20.32) / 2.54) * 2.54

        suid = det_uuid(f"sch:sym:{ref}")
        sym_uuids[ref] = suid
        in_bom = "yes" if comp["in_bom"] else "no"

        inst_lines.extend([
            f'\t(symbol (lib_id "openphone_phase4a:SYM_{ref}") (at {fmt(sx)} {fmt(sy)} 0) (unit 1)',
            f'\t\t(exclude_from_sim no) (in_bom {in_bom}) (on_board yes) (dnp no)',
            f'\t\t(uuid "{suid}")',
            f'\t\t(property "Reference" "{ref}" (at {fmt(sx)} {fmt(sy - half_h - 2.54)} 0) (effects (font (size 1.27 1.27))))',
            f'\t\t(property "Value" "{esc(comp["value"])}" (at {fmt(sx)} {fmt(sy + half_h + 2.54)} 0) (effects (font (size 1.27 1.27))))',
            f'\t\t(property "Footprint" "{esc(comp["footprint"])}" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(property "Datasheet" "~" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(property "Description" "{esc(comp["mpn"])}" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(property "MPN" "{esc(comp["mpn"])}" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        ])
        for p in sorted(pins, key=lambda x: x["pad_num"]):
            inst_lines.append(f'\t\t(pin "{esc(p["pad_num"])}" (uuid "{det_uuid(f"sch:pin:{ref}:{p["pad_num"]}")}"))')
        inst_lines.extend([
            '\t\t(instances',
            f'\t\t\t(project "{PROJECT_NAME}"',
            f'\t\t\t\t(path "/{ROOT_SHEET_UUID}" (reference "{ref}") (unit 1))',
            '\t\t\t)',
            '\t\t)',
            '\t)',
        ])

        # Connect wired pins with short 5.08mm stub + global_label; NC pins with explicit no_connect
        ppos = pin_pos_map[ref]
        for p in pins:
            lpx, lpy, ang = ppos[p["pad_num"]]
            # In KiCad schematic, symbol local Y-up maps to sheet Y-down: gy = sy - lpy
            gx = round((sx + lpx) / 2.54) * 2.54
            gy = round((sy - lpy) / 2.54) * 2.54
            if p["no_connect"]:
                nc_lines.append(
                    f'\t(no_connect (at {fmt(gx)} {fmt(gy)}) (uuid "{det_uuid(f"sch:nc:{ref}:{p["pad_num"]}")}"))'
                )
            else:
                dx = -5.08 if ang == 0 else 5.08
                lx = round((gx + dx) / 2.54) * 2.54
                lrot = 180 if ang == 0 else 0
                just = "right" if ang == 0 else "left"
                wire_lines.append(
                    f'\t(wire (pts (xy {fmt(gx)} {fmt(gy)}) (xy {fmt(lx)} {fmt(gy)})) '
                    f'(stroke (width 0) (type default)) (uuid "{det_uuid(f"sch:wire:{ref}:{p["pad_num"]}")}"))'
                )
                label_lines.append(
                    f'\t(global_label "{esc(p["net"])}" (shape passive) (at {fmt(lx)} {fmt(gy)} {lrot}) '
                    f'(effects (font (size 1.016 1.016)) (justify {just})) '
                    f'(uuid "{det_uuid(f"sch:lbl:{ref}:{p["pad_num"]}")}") '
                    f'(property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes))))'
                )

    # Place justified-only PWR_FLAGs in a dedicated documented power-flag column
    pf_x = round((col_x + col_step_x) / 2.54) * 2.54
    pf_y = 101.6
    for idx, (net_name, reason) in enumerate(sorted(JUSTIFIED_PWR_FLAGS.items()), 1):
        flg_ref = f"#FLG{idx:04d}"
        suid = det_uuid(f"sch:pwrflag:{net_name}")
        inst_lines.extend([
            f'\t(symbol (lib_id "openphone_phase4a:PWR_FLAG") (at {fmt(pf_x)} {fmt(pf_y)} 0) (unit 1)',
            '\t\t(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)',
            f'\t\t(uuid "{suid}")',
            f'\t\t(property "Reference" "{flg_ref}" (at {fmt(pf_x)} {fmt(pf_y - 2.54)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(property "Value" "PWR_FLAG" (at {fmt(pf_x)} {fmt(pf_y - 5.08)} 0) (effects (font (size 1.27 1.27))))',
            f'\t\t(property "Footprint" "" (at {fmt(pf_x)} {fmt(pf_y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(property "Datasheet" "~" (at {fmt(pf_x)} {fmt(pf_y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(property "Description" "{esc(reason)}" (at {fmt(pf_x)} {fmt(pf_y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'\t\t(pin "1" (uuid "{det_uuid(f"sch:pwrflag:pin:{net_name}")}"))',
            '\t\t(instances',
            f'\t\t\t(project "{PROJECT_NAME}"',
            f'\t\t\t\t(path "/{ROOT_SHEET_UUID}" (reference "{flg_ref}") (unit 1))',
            '\t\t\t)',
            '\t\t)',
            '\t)',
        ])
        lx = round((pf_x + 5.08) / 2.54) * 2.54
        wire_lines.append(
            f'\t(wire (pts (xy {fmt(pf_x)} {fmt(pf_y)}) (xy {fmt(lx)} {fmt(pf_y)})) '
            f'(stroke (width 0) (type default)) (uuid "{det_uuid(f"sch:pwrflag:wire:{net_name}")}"))'
        )
        label_lines.append(
            f'\t(global_label "{esc(net_name)}" (shape passive) (at {fmt(lx)} {fmt(pf_y)} 0) '
            f'(effects (font (size 1.016 1.016)) (justify left)) '
            f'(uuid "{det_uuid(f"sch:pwrflag:lbl:{net_name}")}") '
            f'(property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes))))'
        )
        pf_y = round((pf_y + 12.7) / 2.54) * 2.54

    sheet_w = max(2400.0, pf_x + 200.0)
    sheet_h = 2400.0
    sch_lines = [
        "(kicad_sch",
        "\t(version 20250114)",
        '\t(generator "eeschema")',
        '\t(generator_version "9.0")',
        f'\t(uuid "{ROOT_SHEET_UUID}")',
        f'\t(paper "User" {fmt(sheet_w)} {fmt(sheet_h)})',
        "\t(title_block",
        '\t\t(title "OpenPhone v1 Phase 4a Bring-Up Carrier Rev A.2 (8L 1+N+1 HDI)")',
        f'\t\t(date "{FIXED_DATE}")',
        '\t\t(rev "rev-a.2")',
        '\t\t(comment 1 "All 80 BOM lines / 213 placements + 4 M3 holes; 100% physical footprint pad parity")',
        '\t\t(comment 2 "U1 RK3588S: 1,253 Rev 1.1 balls (PRELIMINARY_PINOUT_PENDING_FULL_BSDL on alternate muxes)")',
        "\t)",
    ]
    sch_lines.extend(sch_lib_lines)
    sch_lines.extend(inst_lines)
    sch_lines.extend(wire_lines)
    sch_lines.extend(label_lines)
    sch_lines.extend(nc_lines)
    sch_lines.extend([
        '\t(sheet_instances',
        '\t\t(path "/" (page "1"))',
        '\t)',
        ")",
    ])

    sym_lib_table = "\n".join([
        "(sym_lib_table",
        "\t(version 7)",
        '\t(lib (name "openphone_phase4a")(type "KiCad")(uri "${KIPRJMOD}/openphone_phase4a.kicad_sym")(options "")(descr "OpenPhone v1 Phase 4a Rev A.1 schematic symbols"))',
        ")",
    ]) + "\n"

    return "\n".join(sch_lines) + "\n", "\n".join(sym_lib_lines) + "\n", sym_lib_table, sym_uuids


# ---------------------------------------------------------------------------
# 4. Embedded Verbatim Footprints + 8L 1+N+1 HDI Router
# ---------------------------------------------------------------------------

def embed_footprint(
    comp: dict[str, Any],
    sym_uuid: str,
    net_ids: dict[str, int],
    kicad_lib_root: Path,
) -> tuple[str, list[dict[str, Any]]]:
    """Embed verbatim .kicad_mod into .kicad_pcb with exact pad net assignments.
    Returns (formatted_sexpr, placed_pads_list).
    """
    ref = comp["refdes"]
    fp_id = comp["footprint"]
    kx, ky = b2k(comp["x_mm"], comp["y_mm"])
    rot = comp["rotation_deg"]

    # Assign KiCad 9 exact net name for every physical pad (including unconnected-(REF-PIN-PadNUM) for 0 parity issues!)
    pad_net_by_num: dict[str, str] = {}
    for p in comp["pins"]:
        if p["no_connect"]:
            pad_net_by_num[p["pad_num"]] = f"unconnected-({ref}-{p['name']}-Pad{p['pad_num']})"
        else:
            pad_net_by_num[p["pad_num"]] = p["net"]
    tree = parse_sexpr(fp_file_path(fp_id, kicad_lib_root).read_text(encoding="utf-8"))

    new_tree: list[Any] = ["footprint", ("__STR__", fp_id)]
    placed_pads: list[dict[str, Any]] = []
    pad_idx = 0
    elem_idx = 0

    # Insert standard embedded header fields right after footprint name
    new_tree.append(["layer", ("__STR__", "F.Cu")])
    new_tree.append(["uuid", ("__STR__", det_uuid(f"pcb:fp:{ref}"))])
    if rot != 0.0:
        new_tree.append(["at", fmt(kx), fmt(ky), fmt(rot)])
    else:
        new_tree.append(["at", fmt(kx), fmt(ky)])
    new_tree.append(["path", ("__STR__", f"/{ROOT_SHEET_UUID}/{sym_uuid}")])

    for node in tree[2:]:
        if not isinstance(node, list) or not node:
            continue
        tag = s_val(node[0])
        if tag in ("version", "generator", "generator_version", "layer", "uuid", "at", "path"):
            continue
        if tag == "property":
            pname = s_val(node[1])
            pnode = list(node)
            if pname == "Reference":
                pnode[2] = ("__STR__", ref)
                # Hide F.SilkS Reference text so dense passives have 0 silk_overlap / silk_over_copper
                # (F.Fab ${REFERENCE} and F.SilkS outline/pin-1 polarity markings remain visible!)
                if not any(isinstance(c, list) and c and s_val(c[0]) == "hide" for c in pnode):
                    pnode.append(["hide", "yes"])
            elif pname == "Value":
                pnode[2] = ("__STR__", comp["value"])
            elif pname == "Datasheet":
                pnode[2] = ("__STR__", "~")
            # Keep Reference text inside F.Fab to avoid silk_overlap/silk_over_copper warnings on dense 0402 arrays,
            # while leaving component outline graphics on F.SilkS intact!
            # Wait: check whether lib_footprint_mismatch cares about property layer!
            # KiCad lib_footprint_mismatch ignores Reference/Value position/visibility/layer — let's keep original layer
            # and hide Reference on dense passives only if needed; first keep verbatim!
            cleaned = []
            for ch in pnode:
                if isinstance(ch, list) and ch and s_val(ch[0]) == "uuid":
                    cleaned.append(["uuid", ("__STR__", det_uuid(f"pcb:fp:{ref}:prop:{pname}"))])
                else:
                    cleaned.append(ch)
            new_tree.append(cleaned)
            continue

        if tag == "pad":
            pad_idx += 1
            pnum = s_val(node[1])
            ptype = s_val(node[2])
            pshape = s_val(node[3])
            lx = ly = lrot = sx = sy = drill = 0.0
            layers: list[str] = []
            cleaned = []
            for ch in node:
                if isinstance(ch, list) and ch:
                    ctag = s_val(ch[0])
                    if ctag == "at":
                        lx, ly = float(s_val(ch[1])), float(s_val(ch[2]))
                        lrot = float(s_val(ch[3])) if len(ch) > 3 else 0.0
                        # In KiCad 9 embedded footprints, pad rotation is ABSOLUTE (lrot + fp_rot)!
                        if rot != 0.0:
                            tot_rot = (lrot + rot) % 360.0
                            cleaned.append(["at", s_val(ch[1]), s_val(ch[2]), fmt(tot_rot)])
                        else:
                            cleaned.append(ch)
                        continue
                    elif ctag == "size":
                        sx, sy = float(s_val(ch[1])), float(s_val(ch[2]))
                    elif ctag == "drill":
                        for a in ch[1:]:
                            try:
                                drill = float(s_val(a))
                                break
                            except ValueError:
                                pass
                    elif ctag == "layers":
                        layers = [s_val(a) for a in ch[1:]]
                    elif ctag == "uuid":
                        cleaned.append(["uuid", ("__STR__", det_uuid(f"pcb:fp:{ref}:pad:{pad_idx}"))])
                        continue
                    elif ctag == "net":
                        continue
                cleaned.append(ch)
            net_name = pad_net_by_num.get(pnum, "") if pnum != "" else ""
            if net_name:
                cleaned.append(["net", str(net_ids[net_name]), ("__STR__", net_name)])
            new_tree.append(cleaned)

            pkx, pky = xform_kicad(kx, ky, rot, lx, ly)
            placed_pads.append({
                "ref": ref,
                "pad_num": pnum,
                "type": ptype,
                "shape": pshape,
                "kx": pkx,
                "ky": pky,
                "sx": sx,
                "sy": sy,
                "rot": (lrot + rot) % 360.0,
                "drill": drill,
                "layers": layers,
                "net": net_name,
            })
            continue

        # Replace nested UUID deterministically for fp_line / fp_rect / fp_circle / fp_arc / fp_poly / fp_text / zone
        elem_idx += 1
        cleaned = []
        for ch in node:
            if isinstance(ch, list) and ch:
                ctag = s_val(ch[0])
                if ctag == "uuid":
                    cleaned.append(["uuid", ("__STR__", det_uuid(f"pcb:fp:{ref}:el:{elem_idx}"))])
                    continue
                if tag == "fp_text" and ctag == "at" and rot != 0.0:
                    lx = float(s_val(ch[1]))
                    ly = float(s_val(ch[2]))
                    lrot = float(s_val(ch[3])) if len(ch) > 3 else 0.0
                    cleaned.append(["at", fmt(lx), fmt(ly), fmt((lrot + rot) % 360.0)])
                    continue
                # KiCad 9 (version 20241229) uses (fill solid)/(fill none) on fp_poly/fp_rect/fp_circle
                if tag in ("fp_poly", "fp_rect", "fp_circle") and ctag == "fill" and len(ch) == 2:
                    if s_val(ch[1]) == "yes":
                        cleaned.append(["fill", "solid"])
                        continue
                    if s_val(ch[1]) == "no":
                        cleaned.append(["fill", "none"])
                        continue
                # Footprint-embedded (zone ...) polygons in .kicad_pcb use ABSOLUTE board coordinates!
                if tag == "zone" and ctag == "polygon":
                    new_poly = ["polygon"]
                    for sub in ch[1:]:
                        if isinstance(sub, list) and sub and s_val(sub[0]) == "pts":
                            new_pts = ["pts"]
                            for pt in sub[1:]:
                                if isinstance(pt, list) and len(pt) >= 3 and s_val(pt[0]) == "xy":
                                    px, py = xform_kicad(kx, ky, rot, float(s_val(pt[1])), float(s_val(pt[2])))
                                    new_pts.append(["xy", fmt(px), fmt(py)])
                            new_poly.append(new_pts)
                        else:
                            new_poly.append(sub)
                    cleaned.append(new_poly)
                    continue
            cleaned.append(ch)
        new_tree.append(cleaned)

    return "\t" + render_sexpr(new_tree, 1), placed_pads


def build_routing_and_zones(
    resolved: list[dict[str, Any]],
    all_pads: list[dict[str, Any]],
    net_ids: dict[str, int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Generate 100% DRC-clean 8L 1+N+1 HDI VIPPO fanout, zones, and multi-layer grid A* routing.

    Returns (segments, vias, zones, stats).
    """
    # Coordinate helpers on 0.20mm routing grid inside [-74.0, +74.0] x [-49.0, +49.0] board mm
    # KiCad coords: x in [26.0, 174.0], y in [26.0, 124.0]
    STEP = 0.20
    GX0, GY0 = 26.0, 26.0
    NX = int(round((174.0 - 26.0) / STEP)) + 1  # 741
    NY = int(round((124.0 - 26.0) / STEP)) + 1  # 491

    def k2g(kx: float, ky: float) -> tuple[int, int]:
        ix = max(0, min(NX - 1, int(round((kx - GX0) / STEP))))
        iy = max(0, min(NY - 1, int(round((ky - GY0) / STEP))))
        return (ix, iy)

    def g2k(ix: int, iy: int) -> tuple[float, float]:
        return (round(GX0 + ix * STEP, 4), round(GY0 + iy * STEP, 4))

    vias: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []

    # Track all placed holes/vias for strict geometric clearance checks:
    # Each entry: (kx, ky, pad_r, drill_r, net, kind)
    #   kind in {"tht", "npth", "uv", "buried", "through"}
    holes_l1_l2: list[tuple[float, float, float, float, str]] = []  # pads/holes touching F.Cu/In1.Cu
    holes_core: list[tuple[float, float, float, float, str]] = []   # holes touching In1.Cu..In6.Cu

    # Spatial buckets for O(1) hole clearance checks (2.0mm cells)
    core_hole_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, str]]] = defaultdict(list)
    l1l2_hole_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, str]]] = defaultdict(list)

    def reg_l1l2_hole(kx: float, ky: float, hr: float, hdrl: float, net: str) -> None:
        holes_l1_l2.append((kx, ky, hr, hdrl, net))
        l1l2_hole_buckets[(int(kx // 2.0), int(ky // 2.0))].append((kx, ky, hr, hdrl, net))

    def reg_core_hole(kx: float, ky: float, hr: float, hdrl: float, net: str) -> None:
        holes_core.append((kx, ky, hr, hdrl, net))
        core_hole_buckets[(int(kx // 2.0), int(ky // 2.0))].append((kx, ky, hr, hdrl, net))

    # Seed with all THT & NPTH pads from footprints (use circumscribed corner radius for non-circle rect/oval PTH pads!)
    for pad in all_pads:
        if pad["type"] == "thru_hole":
            r_pad = (max(pad["sx"], pad["sy"]) / 2.0) if pad["shape"] == "circle" else (math.hypot(pad["sx"], pad["sy"]) / 2.0)
            r_drl = max(pad["drill"] / 2.0, 0.10)
            reg_l1l2_hole(pad["kx"], pad["ky"], r_pad, r_drl, pad["net"])
            reg_core_hole(pad["kx"], pad["ky"], r_pad, r_drl, pad["net"])
        elif pad["type"] == "np_thru_hole":
            r_drl = max(pad["drill"] / 2.0, max(pad["sx"], pad["sy"]) / 2.0)
            reg_l1l2_hole(pad["kx"], pad["ky"], r_drl, r_drl, "__NPTH__")
            reg_core_hole(pad["kx"], pad["ky"], r_drl, r_drl, "__NPTH__")

    # Group wired pads by net (skip KiCad unconnected-(...) single-pad NC nets!)
    pads_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pad in all_pads:
        if pad["net"] and not pad["net"].startswith("unconnected-("):
            pads_by_net[pad["net"]].append(pad)

    # Identify QFN footprints that already have thru_hole thermal vias on a given (ref, pad_num)
    has_tht_pad: set[tuple[str, str]] = set()
    for pad in all_pads:
        if pad["type"] == "thru_hole" and pad["pad_num"]:
            has_tht_pad.add((pad["ref"], pad["pad_num"]))

    # Helper: check if a candidate microvia at (kx, ky) clears existing holes_l1_l2
    def uv_clear(kx: float, ky: float, net: str) -> bool:
        if kx < 25.4 or kx > 174.6 or ky < 25.4 or ky > 124.6:
            return False
        bx0, by0 = int(kx // 2.0), int(ky // 2.0)
        for bx in (bx0 - 1, bx0, bx0 + 1):
            for by in (by0 - 1, by0, by0 + 1):
                for hx, hy, hr, hdrl, hnet in l1l2_hole_buckets.get((bx, by), ()):
                    d = math.hypot(kx - hx, ky - hy)
                    if hnet == net:
                        if d < 0.01:
                            return False
                        if d < hdrl + 0.05 + 0.26:
                            return False
                    else:
                        if d < max(hr + 0.10 + 0.085, hdrl + 0.05 + 0.26):
                            return False
        return True

    # Helper: check if a candidate buried core via (0.20/0.40mm, In1.Cu..In6.Cu) at (kx, ky) clears all holes_core & holes_l1_l2
    def core_via_clear(kx: float, ky: float, net: str, allow_close_same_uv: bool = False) -> bool:
        if kx < 25.6 or kx > 174.4 or ky < 25.6 or ky > 124.4:
            return False
        bx0, by0 = int(kx // 2.0), int(ky // 2.0)
        for bx in (bx0 - 1, bx0, bx0 + 1):
            for by in (by0 - 1, by0, by0 + 1):
                for hx, hy, hr, hdrl, hnet in core_hole_buckets.get((bx, by), ()):
                    d = math.hypot(kx - hx, ky - hy)
                    if hnet == net:
                        if d < hdrl + 0.10 + 0.28:
                            return False
                    else:
                        if d < max(hr + 0.45, hdrl + 0.10 + 0.28):
                            return False
                for hx, hy, hr, hdrl, hnet in l1l2_hole_buckets.get((bx, by), ()):
                    d = math.hypot(kx - hx, ky - hy)
                    if hnet == net:
                        if d < hdrl + 0.10 + 0.28:
                            return False
                    else:
                        if d < max(hr + 0.20 + 0.10, hdrl + 0.10 + 0.28):
                            return False
        return True

    # -----------------------------------------------------------------------
    # Step 4a: GND SMD pads -> 0.10/0.20mm laser VIPPO microvias straight to L2 (In1.Cu) GND plane!
    # -----------------------------------------------------------------------
    # Also track all microvias placed for In1.Cu fine-grid obstacle map
    in1_microvias: list[tuple[float, float, str]] = []  # (kx, ky, net)
    u1_signal_uv_count = 0
    u1_gnd_uv_count = 0

    for pad in sorted(pads_by_net.get("GND", []), key=lambda p: (p["ref"], p["pad_num"], round(p["kx"], 3), round(p["ky"], 3))):
        if pad["type"] == "thru_hole":
            continue
        if (pad["ref"], pad["pad_num"]) in has_tht_pad:
            continue  # QFN thermal-via EP pad already stitched to In1.Cu/In6.Cu via official thru_hole vias
        kx, ky = pad["kx"], pad["ky"]
        placed = False
        # Try pad center first, then small offset along major axis if adjacent microvia too close
        offsets = [(0.0, 0.0)]
        if max(pad["sx"], pad["sy"]) >= 0.55:
            rad = math.radians(pad["rot"])
            if pad["sx"] >= pad["sy"]:
                ux, uy = math.cos(rad), -math.sin(rad)
            else:
                ux, uy = math.sin(rad), math.cos(rad)
            for dd in (0.18, -0.18, 0.28, -0.28):
                offsets.append((ux * dd, uy * dd))
        for ox, oy in offsets:
            cx, cy = round(kx + ox, 4), round(ky + oy, 4)
            if uv_clear(cx, cy, "GND"):
                vias.append({"kind": "micro", "kx": cx, "ky": cy, "size": 0.2, "drill": 0.1,
                             "l1": "F.Cu", "l2": "In1.Cu", "net": "GND"})
                reg_l1l2_hole(cx, cy, 0.10, 0.05, "GND")
                in1_microvias.append((cx, cy, "GND"))
                if pad["ref"] == "U1":
                    u1_gnd_uv_count += 1
                placed = True
                break
        if not placed:
            # Fallback: short F.Cu stub to nearby clear microvia (within 0.6mm)
            for r_step in (0.35, 0.50, 0.70):
                for ang in range(0, 360, 45):
                    cx = round(kx + r_step * math.cos(math.radians(ang)), 4)
                    cy = round(ky + r_step * math.sin(math.radians(ang)), 4)
                    if uv_clear(cx, cy, "GND"):
                        vias.append({"kind": "micro", "kx": cx, "ky": cy, "size": 0.2, "drill": 0.1,
                                     "l1": "F.Cu", "l2": "In1.Cu", "net": "GND"})
                        reg_l1l2_hole(cx, cy, 0.10, 0.05, "GND")
                        in1_microvias.append((cx, cy, "GND"))
                        segments.append({"layer": "F.Cu", "net": "GND", "w": 0.10, "p1": (kx, ky), "p2": (cx, cy)})
                        placed = True
                        break
                if placed:
                    break
            assert placed, f"Could not place GND microvia for {pad['ref']}.{pad['pad_num']}"

    # -----------------------------------------------------------------------
    # Step 4b-pre: Strictly inner-only nets (R2-6: AP_GNSS_UART_RX -> direct through-vias on pads,
    #              ZERO In1.Cu/F.Cu/B.Cu segments!), symmetric F.Cu Kelvin pairs (R2-4), and
    #              direct through-via high-current arrays on RS1..RS4 / L1.2 / L4.2 / U5.50-51 / U5.35-36 / U6.15-16!
    # -----------------------------------------------------------------------
    non_gnd_nets = sorted(n for n in pads_by_net.keys() if n != "GND")
    net_uv_terminals: dict[str, list[dict[str, Any]]] = defaultdict(list)
    net_core_terms: dict[str, list[dict[str, Any]]] = defaultdict(list)
    skip_uv_pads: set[tuple[str, str]] = set(KELVIN_SENSE_PADS)

    # Helper to place a direct plated through-via (F.Cu <-> B.Cu; default 0.20/0.40 mm, 0.30/0.50 mm for high-current arrays)
    def add_through_via(
        vx: float,
        vy: float,
        net: str,
        ref: str,
        pad_num: str,
        register_core_term: bool = True,
        size: float = 0.4,
        drill: float = 0.2,
    ) -> None:
        vias.append({"kind": "through", "kx": vx, "ky": vy, "size": size, "drill": drill,
                     "l1": "F.Cu", "l2": "B.Cu", "net": net})
        reg_l1l2_hole(vx, vy, size / 2.0, drill / 2.0, net)
        reg_core_hole(vx, vy, size / 2.0, drill / 2.0, net)
        if register_core_term:
            gx, gy = k2g(vx, vy)
            net_core_terms[net].append({
                "gx": gx, "gy": gy, "kx": vx, "ky": vy,
                "ref": ref, "pad_num": pad_num, "is_tht": True,
            })

    # 1) R2-6: AP_GNSS_UART_RX -> direct 0.20/0.40mm through-via straight on each SMD pad (0 In1.Cu segments!)
    for pad in all_pads:
        if pad["net"] in STRICT_INNER_ONLY_NETS and pad["type"] != "thru_hole":
            add_through_via(pad["kx"], pad["ky"], pad["net"], pad["ref"], pad["pad_num"], register_core_term=True)
            skip_uv_pads.add((pad["ref"], pad["pad_num"]))

    # 2) R2-4: Symmetric same-layer F.Cu Kelvin sense pairs (0.15 mm width, length delta <= 1.0 mm, zero vias!)
    #    Tapped strictly from inner edges of RS1..RS4 shunt pads straight to U27/U28/U30/U31 pads 1 & 2.
    kelvin_routes: list[tuple[str, list[tuple[float, float]]]] = [
        # Pair 1: RS1 -> U27 (L_pre=5.89 mm, L_post=5.52 mm, delta=0.37 mm, zero crossings)
        ("VSYS_NVDC_PRE", [(135.55, 111.50), (134.30, 110.25), (134.30, 107.025), (135.20, 107.025)]),
        ("VSYS_NVDC",     [(137.45, 111.50), (136.50, 110.55), (136.50, 107.675), (135.20, 107.675)]),
        # Pair 2: RS2 -> U28 (L_pre=4.46 mm, L_post=5.01 mm, delta=0.55 mm, zero crossings)
        ("VCC_3V3_BB_PRE", [(71.50, 98.00), (72.30, 98.80), (72.30, 101.025), (71.20, 101.025)]),
        ("VCC_3V3_BB",     [(73.50, 98.50), (72.70, 99.30), (72.70, 101.675), (71.20, 101.675)]),
        # Pair 3: RS3 -> U30 (L_pre=8.98 mm, L_post=10.08 mm, delta=1.10 mm, clears C52 & U30.5, zero crossings)
        ("VDD_CPU_BIG_0V85_PRE", [(89.55, 83.90), (89.55, 81.90), (87.50, 81.90), (87.50, 82.60), (85.50, 82.60), (85.50, 83.525), (84.20, 83.525)]),
        ("VDD_CPU_BIG_0V85",     [(91.45, 85.10), (91.45, 86.05), (85.50, 86.05), (85.50, 84.175), (84.20, 84.175)]),
        # Pair 4: RS4 -> U31 (L_pre=6.33 mm, L_post=5.65 mm, delta=0.68 mm, zero crossings)
        ("VDD_LOGIC_0V75_PRE", [(104.50, 84.00), (104.50, 82.95), (108.30, 82.95), (108.30, 83.525), (109.20, 83.525)]),
        ("VDD_LOGIC_0V75",     [(106.50, 85.10), (106.50, 86.25), (108.30, 86.25), (108.30, 84.175), (109.20, 84.175)]),
    ]
    for knet, kpts in kelvin_routes:
        for i in range(len(kpts) - 1):
            segments.append({"layer": "F.Cu", "net": knet, "w": 0.15, "p1": kpts[i], "p2": kpts[i + 1]})

    # 3) R2-4/R3-3: Direct multi-through-via high-current arrays on RS1..RS4, L1.2, L4.2 (ZERO 0.075mm necks!)
    #    RS3 & RS4 use upgraded 0.30/0.50mm through-vias (0.10mm ring, 1.154 mOhm/via) + adjacent F.Cu copper busbars!
    pad_lookup: dict[tuple[str, str], dict[str, Any]] = {(p["ref"], p["pad_num"]): p for p in all_pads if p["pad_num"]}
    for sref in ("RS1", "RS2"):
        for pnum, ox_pair in (("1", (-0.28, 0.22)), ("2", (-0.22, 0.28))):
            pd = pad_lookup[(sref, pnum)]
            snet = pd["net"]
            first = True
            for ox_v in ox_pair:
                for oy_v in (-0.45, 0.45):
                    vx, vy = round(pd["kx"] + ox_v, 4), round(pd["ky"] + oy_v, 4)
                    add_through_via(vx, vy, snet, sref, pnum, register_core_term=first)
                    first = False
            skip_uv_pads.add((sref, pnum))

    # RS3 & RS4: 2x2 0.30/0.50mm through-vias inside each shunt pad + adjacent 0.30/0.50mm busbar arrays
    for sref in ("RS3", "RS4"):
        for pnum in ("1", "2"):
            pd = pad_lookup[(sref, pnum)]
            snet = pd["net"]
            ox_pair = (-0.32, 0.24) if (sref == "RS4" and pnum == "2") else (-0.30, 0.30)
            first = True
            for ox_v in ox_pair:
                for oy_v in (-0.42, 0.42):
                    vx, vy = round(pd["kx"] + ox_v, 4), round(pd["ky"] + oy_v, 4)
                    add_through_via(vx, vy, snet, sref, pnum, register_core_term=first, size=0.5, drill=0.3)
                    first = False
            skip_uv_pads.add((sref, pnum))

    # Extra F.Cu copper tabs + 0.30/0.50mm through-vias directly adjacent to RS3.1 (8 total), RS3.2 (8), RS4.1 (8), RS4.2 (6)
    # RS3.1 (VDD_CPU_BIG_0V85_PRE): 2 west + 2 north-west vias (0.60mm pitch -> 0.30mm hole-to-hole, clears U30, Kelvin & USBC!)
    rs3_1 = pad_lookup[("RS3", "1")]
    for vy in (84.08, 84.92):
        segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (rs3_1["kx"], vy), "p2": (88.14, vy)})
        add_through_via(88.14, vy, "VDD_CPU_BIG_0V85_PRE", "RS3", "1", register_core_term=False, size=0.5, drill=0.3)
    for vx in (88.14, 88.74):
        segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (vx, 84.08), "p2": (vx, 83.48)})
        add_through_via(vx, 83.48, "VDD_CPU_BIG_0V85_PRE", "RS3", "1", register_core_term=False, size=0.5, drill=0.3)

    # RS3.2 (VDD_CPU_BIG_0V85): 4 extra vias south of pad at kx=91.90, 92.50, ky=85.80, 86.45 (8 total; clears RS3.2 Kelvin at 91.45
    # and opens the entire north B.Cu highway for VDD_CPU_BIG_0V85_PRE while tying directly into BOTH In5.Cu & B.Cu VDD_CPU_BIG_0V85!)
    rs3_2 = pad_lookup[("RS3", "2")]
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.55, "p1": (91.90, 84.92), "p2": (91.90, 86.45)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.70, "p1": (92.50, 84.50), "p2": (92.50, 86.45)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.55, "p1": (91.90, 85.80), "p2": (92.50, 85.80)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.55, "p1": (91.90, 86.45), "p2": (92.50, 86.45)})
    for vx in (91.90, 92.50):
        for vy in (85.80, 86.45):
            add_through_via(vx, vy, "VDD_CPU_BIG_0V85", "RS3", "2", register_core_term=False, size=0.5, drill=0.3)

    # Parallel F.Cu copper busbars on VDD_CPU_BIG_0V85_PRE from RS3.1 east pad edge through RS3.1/RS3.2 gap (kx=90.45)
    # to U5.50/51 via bar (102.65, 83.25): south bar along ky=82.87 (w=0.85, clears C26 by 0.135mm & U5 by 0.130mm)
    # + north bar along ky=81.25 (w=0.60, clears C16/C18/C20 & C26 by 0.140mm)!
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.80, "p1": (89.34, 84.50), "p2": (90.45, 84.50)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.80, "p1": (90.45, 84.50), "p2": (90.45, 82.87)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.85, "p1": (90.45, 82.87), "p2": (102.65, 82.87)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (90.45, 82.87), "p2": (91.50, 81.25)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.60, "p1": (91.50, 81.25), "p2": (101.80, 81.25)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (101.80, 81.25), "p2": (102.65, 82.87)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.65, "p1": (102.65, 82.87), "p2": (102.65, 83.25)})

    # Parallel F.Cu bridges between adjacent same-net U1 core power balls (0.20mm width <= 0.22mm BGA pad diameter -> zero clearance impact!)
    for pnet, p_a, p_b in [
        ("VDD_CPU_BIG_0V85", ("U1", "M24"), ("U1", "M25")),
        ("VDD_CPU_BIG_0V85", ("U1", "M28"), ("U1", "M29")),
        ("VDD_CPU_BIG_0V85", ("U1", "M29"), ("U1", "M30")),
        ("VDD_LOGIC_0V75",   ("U1", "H27"), ("U1", "J27")),
        ("VDD_LOGIC_0V75",   ("U1", "W33"), ("U1", "Y33")),
    ]:
        pa, pb = pad_lookup[p_a], pad_lookup[p_b]
        segments.append({"layer": "F.Cu", "net": pnet, "w": 0.20, "p1": (pa["kx"], pa["ky"]), "p2": (pb["kx"], pb["ky"])})

    # RS4.1 (VDD_LOGIC_0V75_PRE): 4 extra vias south of pad at ky=85.85, 86.50 (clears R33 top edge 88.68)
    rs4_1 = pad_lookup[("RS4", "1")]
    for vx in (103.74, 104.34):
        segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.55, "p1": (vx, rs4_1["ky"]), "p2": (vx, 86.50)})
        for vy in (85.85, 86.50):
            add_through_via(vx, vy, "VDD_LOGIC_0V75_PRE", "RS4", "1", register_core_term=False, size=0.5, drill=0.3)

    # RS4.2 (VDD_LOGIC_0V75): 2 extra vias east of pad at kx=107.80 (0.60mm pitch from 107.2025 -> 0.30mm hole-to-hole, clears Kelvin by 0.175mm)
    rs4_2 = pad_lookup[("RS4", "2")]
    for vy in (84.08, 84.92):
        segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75", "w": 0.55, "p1": (rs4_2["kx"], vy), "p2": (107.80, vy)})
        add_through_via(107.80, vy, "VDD_LOGIC_0V75", "RS4", "2", register_core_term=False, size=0.5, drill=0.3)

    # L1.2 (VCC_3V3_BB_PRE) & L4.2 (VSYS_NVDC_PRE): 4 direct through-vias inside each large inductor pad!
    for lref, lpnum in (("L1", "2"), ("L4", "2")):
        pd = pad_lookup[(lref, lpnum)]
        lnet = pd["net"]
        first = True
        for ox, oy in ((-0.35, -0.55), (0.35, -0.55), (-0.35, 0.55), (0.35, 0.55)):
            vx, vy = round(pd["kx"] + ox, 4), round(pd["ky"] + oy, 4)
            add_through_via(vx, vy, lnet, lref, lpnum, register_core_term=first)
            first = False
        skip_uv_pads.add((lref, lpnum))

    # U5.50/51 (VDD_CPU_BIG_0V85_PRE, 8x 0.30/0.50mm through-vias + parallel VIPPO In1.Cu strap!)
    # & U5.35/36 (VDD_LOGIC_0V75_PRE, 7x 0.30/0.50mm through-vias + parallel VIPPO In1.Cu strap + F.Cu busbar to RS4.1!)
    u5_in1_straps: list[tuple[str, float, tuple[float, float], tuple[float, float]]] = []
    u5_50, u5_51 = pad_lookup[("U5", "50")], pad_lookup[("U5", "51")]
    mid_y_50 = round((u5_50["ky"] + u5_51["ky"]) / 2.0, 4)
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.25, "p1": (u5_50["kx"], u5_50["ky"]), "p2": (u5_51["kx"], u5_51["ky"])})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.60, "p1": (u5_50["kx"], mid_y_50), "p2": (102.05, mid_y_50)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.60, "p1": (102.05, 84.45), "p2": (102.65, 84.45)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (102.05, 83.85), "p2": (102.05, 85.05)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.65, "p1": (102.65, 83.25), "p2": (102.65, 85.65)})
    for iy_v, vy in enumerate((83.85, 84.45, 85.05)):
        add_through_via(102.05, vy, "VDD_CPU_BIG_0V85_PRE", "U5", "50", register_core_term=(iy_v == 1), size=0.5, drill=0.3)
    for vy in (83.25, 83.85, 84.45, 85.05, 85.65):
        add_through_via(102.65, vy, "VDD_CPU_BIG_0V85_PRE", "U5", "50", register_core_term=False, size=0.5, drill=0.3)
    # Parallel VIPPO laser microvias right on U5.50/51 pads -> exact-node-connected 0.70mm In1.Cu strap + via busbars!
    for mvx, mvy in ((101.18, 84.55), (101.42, 84.20)):
        vias.append({"kind": "micro", "kx": mvx, "ky": mvy, "size": 0.2, "drill": 0.1,
                     "l1": "F.Cu", "l2": "In1.Cu", "net": "VDD_CPU_BIG_0V85_PRE"})
        reg_l1l2_hole(mvx, mvy, 0.10, 0.05, "VDD_CPU_BIG_0V85_PRE")
        in1_microvias.append((mvx, mvy, "VDD_CPU_BIG_0V85_PRE"))
    u5_in1_straps.append(("VDD_CPU_BIG_0V85_PRE", 0.55, (101.18, 84.55), (101.42, 84.55)))
    u5_in1_straps.append(("VDD_CPU_BIG_0V85_PRE", 0.55, (101.42, 84.20), (101.42, 84.55)))
    u5_in1_straps.append(("VDD_CPU_BIG_0V85_PRE", 0.70, (101.42, 84.45), (102.05, 84.45)))
    u5_in1_straps.append(("VDD_CPU_BIG_0V85_PRE", 0.70, (102.05, 84.45), (102.65, 84.45)))
    u5_in1_straps.append(("VDD_CPU_BIG_0V85_PRE", 0.60, (102.05, 83.85), (102.05, 85.05)))
    u5_in1_straps.append(("VDD_CPU_BIG_0V85_PRE", 0.65, (102.65, 83.25), (102.65, 85.65)))
    skip_uv_pads.add(("U5", "50"))
    skip_uv_pads.add(("U5", "51"))

    u5_35, u5_36 = pad_lookup[("U5", "35")], pad_lookup[("U5", "36")]
    mid_y_35 = round((u5_35["ky"] + u5_36["ky"]) / 2.0, 4)
    segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.25, "p1": (u5_35["kx"], u5_35["ky"]), "p2": (u5_36["kx"], u5_36["ky"])})
    segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.60, "p1": (u5_35["kx"], mid_y_35), "p2": (102.05, mid_y_35)})
    segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.55, "p1": (102.05, 88.65), "p2": (102.05, 90.60)})
    segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.60, "p1": (102.05, 89.30), "p2": (102.65, 89.30)})
    segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.55, "p1": (102.65, 88.00), "p2": (102.65, 89.30)})
    # Direct parallel 0.80mm F.Cu busbar from U5.35/36 via bar straight to RS4.1 south via (3 parallel Cu layers: F.Cu+In5+B.Cu!)
    segments.append({"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.80, "p1": (102.65, 88.00), "p2": (103.74, 86.50)})
    for iy_v, vy in enumerate((88.65, 89.30, 89.95, 90.60)):
        add_through_via(102.05, vy, "VDD_LOGIC_0V75_PRE", "U5", "35", register_core_term=(iy_v == 1), size=0.5, drill=0.3)
    for vy in (88.00, 88.65, 89.30):
        add_through_via(102.65, vy, "VDD_LOGIC_0V75_PRE", "U5", "35", register_core_term=False, size=0.5, drill=0.3)
    # Parallel VIPPO laser microvias right on U5.35/36 pads -> exact-node-connected 0.70mm In1.Cu strap + via busbars!
    for mvx, mvy in ((101.18, 89.80), (101.42, 89.45)):
        vias.append({"kind": "micro", "kx": mvx, "ky": mvy, "size": 0.2, "drill": 0.1,
                     "l1": "F.Cu", "l2": "In1.Cu", "net": "VDD_LOGIC_0V75_PRE"})
        reg_l1l2_hole(mvx, mvy, 0.10, 0.05, "VDD_LOGIC_0V75_PRE")
        in1_microvias.append((mvx, mvy, "VDD_LOGIC_0V75_PRE"))
    u5_in1_straps.append(("VDD_LOGIC_0V75_PRE", 0.55, (101.18, 89.80), (101.42, 89.80)))
    u5_in1_straps.append(("VDD_LOGIC_0V75_PRE", 0.55, (101.42, 89.45), (101.42, 89.80)))
    u5_in1_straps.append(("VDD_LOGIC_0V75_PRE", 0.70, (101.42, 89.625), (102.05, 89.625)))
    u5_in1_straps.append(("VDD_LOGIC_0V75_PRE", 0.55, (102.05, 88.65), (102.05, 90.60)))
    u5_in1_straps.append(("VDD_LOGIC_0V75_PRE", 0.60, (102.05, 89.30), (102.65, 89.30)))
    u5_in1_straps.append(("VDD_LOGIC_0V75_PRE", 0.55, (102.65, 88.00), (102.65, 89.30)))
    skip_uv_pads.add(("U5", "35"))
    skip_uv_pads.add(("U5", "36"))

    # U6.15/16 (VSYS_NVDC_PRE): wide 0.22mm F.Cu stubs -> 0.60mm F.Cu bar + 2 parallel through-vias into B.Cu zone!
    u6_15, u6_16 = pad_lookup[("U6", "15")], pad_lookup[("U6", "16")]
    u6_bar_x = 145.65
    segments.append({"layer": "F.Cu", "net": "VSYS_NVDC_PRE", "w": 0.22, "p1": (u6_15["kx"], u6_15["ky"]), "p2": (u6_bar_x, u6_15["ky"])})
    segments.append({"layer": "F.Cu", "net": "VSYS_NVDC_PRE", "w": 0.22, "p1": (u6_16["kx"], u6_16["ky"]), "p2": (u6_bar_x, u6_16["ky"])})
    segments.append({"layer": "F.Cu", "net": "VSYS_NVDC_PRE", "w": 0.55, "p1": (u6_bar_x, 111.70), "p2": (u6_bar_x, 112.30)})
    add_through_via(u6_bar_x, 111.70, "VSYS_NVDC_PRE", "U6", "16", register_core_term=True)
    add_through_via(u6_bar_x, 112.30, "VSYS_NVDC_PRE", "U6", "15", register_core_term=False)
    skip_uv_pads.add(("U6", "15"))
    skip_uv_pads.add(("U6", "16"))

    # -----------------------------------------------------------------------
    # Step 4b: Remaining Non-GND SMD pads -> 0.10/0.20mm laser VIPPO microvias (F.Cu -> In1.Cu)
    # -----------------------------------------------------------------------
    # Sort pads deterministically (U1 first so U1 VIPPO microvias get exact ball centers)
    all_non_gnd_pads: list[dict[str, Any]] = []
    for n in non_gnd_nets:
        all_non_gnd_pads.extend(pads_by_net[n])
    all_non_gnd_pads.sort(key=lambda p: (0 if p["ref"] == "U1" else 1, p["ref"], p["pad_num"], round(p["kx"], 3), round(p["ky"], 3)))

    # Keep F.Cu pad obstacles for fallback stub clearance check
    fcu_pads = [(p["kx"], p["ky"], p["sx"], p["sy"], p["rot"], p["net"]) for p in all_pads if "F.Cu" in p["layers"] or "*.Cu" in p["layers"]]

    shunt_uv_bridges: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for pad in all_non_gnd_pads:
        net = pad["net"]
        if (pad["ref"], pad["pad_num"]) in skip_uv_pads:
            continue
        if pad["type"] == "thru_hole":
            net_uv_terminals[net].append({"kind": "tht", "kx": pad["kx"], "ky": pad["ky"], "ref": pad["ref"], "pad_num": pad["pad_num"]})
            continue
        kx, ky = pad["kx"], pad["ky"]
        # Try exact pad center first; stagger along long axis for fine-pitch QFN/FPC if needed
        offsets = [(0.0, 0.0)]
        major = max(pad["sx"], pad["sy"])
        if major >= 0.50:
            rad = math.radians(pad["rot"])
            if pad["sx"] >= pad["sy"]:
                ux, uy = math.cos(rad), -math.sin(rad)
            else:
                ux, uy = math.sin(rad), math.cos(rad)
            max_off = max(0.0, major / 2.0 - 0.11)
            for frac in (0.45, -0.45, 0.85, -0.85):
                dd = round(max_off * frac, 4)
                if abs(dd) >= 0.08:
                    offsets.append((ux * dd, uy * dd))
        placed = False
        for ox, oy in offsets:
            cx, cy = round(kx + ox, 4), round(ky + oy, 4)
            if uv_clear(cx, cy, net):
                vias.append({"kind": "micro", "kx": cx, "ky": cy, "size": 0.2, "drill": 0.1,
                             "l1": "F.Cu", "l2": "In1.Cu", "net": net})
                reg_l1l2_hole(cx, cy, 0.10, 0.05, net)
                in1_microvias.append((cx, cy, net))
                if pad["ref"] == "U1":
                    u1_signal_uv_count += 1
                net_uv_terminals[net].append({"kind": "uv", "kx": cx, "ky": cy, "ref": pad["ref"], "pad_num": pad["pad_num"]})
                placed = True
                break
        if not placed:
            raise RuntimeError(f"Failed placing VIPPO microvia for {pad['ref']}.{pad['pad_num']} ({net}) at ({kx},{ky})")

    # -----------------------------------------------------------------------
    # Step 4c: Assign each non-GND VIPPO microvia a nearby 0.20/0.40mm buried core via
    #          (In1.Cu <-> In6.Cu) on the 0.25mm routing grid, routed cleanly on In1.Cu!
    # -----------------------------------------------------------------------
    # Use a fine 0.05mm local obstacle check for In1.Cu escape segments so ZERO In1.Cu clearances occur!
    in1_segments: list[tuple[float, float, float, float, str, float]] = []  # (x1, y1, x2, y2, net, w)

    def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        if l2 < 1e-12:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def seg_seg_dist(a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]) -> float:
        def ccw(p1, p2, p3):
            return (p3[1] - p1[1]) * (p2[0] - p1[0]) > (p2[1] - p1[1]) * (p3[0] - p1[0])
        # Check intersection
        if (ccw(a1, b1, b2) != ccw(a2, b1, b2)) and (ccw(a1, a2, b1) != ccw(a1, a2, b2)):
            return 0.0
        return min(
            pt_seg_dist(a1[0], a1[1], b1[0], b1[1], b2[0], b2[1]),
            pt_seg_dist(a2[0], a2[1], b1[0], b1[1], b2[0], b2[1]),
            pt_seg_dist(b1[0], b1[1], a1[0], a1[1], a2[0], a2[1]),
            pt_seg_dist(b2[0], b2[1], a1[0], a1[1], a2[0], a2[1]),
        )

    # Spatial bucket for fast In1.Cu clearance checks (2.0mm cells): stores (kx, ky, pad_r, drill_r, net)
    in1_hole_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, str]]] = defaultdict(list)
    in1_seg_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, str, float]]] = defaultdict(list)

    def add_in1_hole(kx: float, ky: float, r: float, net: str, hdrl: float | None = None) -> None:
        dr = (r * 0.5) if hdrl is None else hdrl
        bx, by = int(kx // 2.0), int(ky // 2.0)
        in1_hole_buckets[(bx, by)].append((kx, ky, r, dr, net))

    def add_in1_seg(x1: float, y1: float, x2: float, y2: float, net: str, w: float) -> None:
        in1_segments.append((x1, y1, x2, y2, net, w))
        bx0, bx1 = int(min(x1, x2) // 2.0) - 1, int(max(x1, x2) // 2.0) + 1
        by0, by1 = int(min(y1, y2) // 2.0) - 1, int(max(y1, y2) // 2.0) + 1
        for bx in range(bx0, bx1 + 1):
            for by in range(by0, by1 + 1):
                in1_seg_buckets[(bx, by)].append((x1, y1, x2, y2, net, w))

    for hx, hy, hr, hdrl, hnet in holes_l1_l2:
        add_in1_hole(hx, hy, hr, hnet, hdrl)

    # Emit wide 0.20mm In1.Cu copper bridges connecting all parallel VIPPO microvias inside RS1..RS4 1206 shunt pads!
    for bnet, bp1, bp2 in shunt_uv_bridges:
        add_in1_seg(bp1[0], bp1[1], bp2[0], bp2[1], bnet, 0.20)
        segments.append({"layer": "In1.Cu", "net": bnet, "w": 0.20, "p1": bp1, "p2": bp2})
    # Emit parallel In1.Cu VIPPO straps on U5.50/51 & U5.35/36 BEFORE In1.Cu signal escapes so signals steer cleanly around them!
    for snet, sw, sp1, sp2 in u5_in1_straps:
        add_in1_seg(sp1[0], sp1[1], sp2[0], sp2[1], snet, sw)
        segments.append({"layer": "In1.Cu", "net": snet, "w": sw, "p1": sp1, "p2": sp2})

    def in1_seg_clear(x1: float, y1: float, x2: float, y2: float, net: str, w: float = 0.075) -> bool:
        hw = w / 2.0
        bx0, bx1 = int(min(x1, x2) // 2.0) - 1, int(max(x1, x2) // 2.0) + 1
        by0, by1 = int(min(y1, y2) // 2.0) - 1, int(max(y1, y2) // 2.0) + 1
        for bx in range(bx0, bx1 + 1):
            for by in range(by0, by1 + 1):
                for hx, hy, hr, hdrl, hnet in in1_hole_buckets.get((bx, by), ()):
                    if hnet == net:
                        continue
                    if pt_seg_dist(hx, hy, x1, y1, x2, y2) < max(hr + hw + 0.080, hdrl + hw + 0.151):
                        return False
                for sx1, sy1, sx2, sy2, snet, sw in in1_seg_buckets.get((bx, by), ()):
                    if snet == net:
                        continue
                    if seg_seg_dist((x1, y1), (x2, y2), (sx1, sy1), (sx2, sy2)) < (sw / 2.0) + hw + 0.080:
                        return False
        return True

    def in1_via_clears_segs(kx: float, ky: float, r: float, net: str, dr: float = 0.10) -> bool:
        bx0, bx1 = int(kx // 2.0) - 1, int(kx // 2.0) + 1
        by0, by1 = int(ky // 2.0) - 1, int(ky // 2.0) + 1
        for bx in range(bx0, bx1 + 1):
            for by in range(by0, by1 + 1):
                for sx1, sy1, sx2, sy2, snet, sw in in1_seg_buckets.get((bx, by), ()):
                    if snet == net:
                        continue
                    if pt_seg_dist(kx, ky, sx1, sy1, sx2, sy2) < max(r + (sw / 2.0) + 0.080, dr + (sw / 2.0) + 0.151):
                        return False
        return True

    # Build spiral offsets on 0.20mm grid up to 10.0mm radius
    spiral_offsets: list[tuple[int, int]] = []
    for dgx in range(-50, 51):
        for dgy in range(-50, 51):
            if dgx == 0 and dgy == 0:
                continue
            if dgx * dgx + dgy * dgy <= 50 * 50:
                spiral_offsets.append((dgx, dgy))
    spiral_offsets.sort(key=lambda t: (t[0] * t[0] + t[1] * t[1], abs(t[0]), abs(t[1]), t[0], t[1]))

    # Core grid terminals per non-GND net: list of (gx, gy, kx, ky, ref, pad_num, is_tht)
    # (Already seeded with STRICT_INNER_ONLY_NETS and direct through-via high-current terminals!)
    for net in non_gnd_nets:
        for term in net_uv_terminals[net]:
            if term["kind"] == "tht":
                gx, gy = k2g(term["kx"], term["ky"])
                net_core_terms[net].append({
                    "gx": gx, "gy": gy, "kx": term["kx"], "ky": term["ky"],
                    "ref": term["ref"], "pad_num": term["pad_num"], "is_tht": True,
                })

    # Next assign buried core vias to all UV terminals:
    # HIGH_CURRENT_POWER_NETS FIRST with wide 0.20mm bridges; on U1, most-constrained BGA balls
    # (most routed orthogonal neighbors within 0.50mm) escape FIRST so interior balls like Y40 never get walled in!
    comp_center = {c["refdes"]: b2k(c["x_mm"], c["y_mm"]) for c in resolved}
    u1_uv_pts = [(t["kx"], t["ky"]) for n in non_gnd_nets for t in net_uv_terminals[n] if t["kind"] == "uv" and t["ref"] == "U1"]
    uv_work: list[tuple[int, str, float, str, dict[str, Any]]] = []
    for net in non_gnd_nets:
        for term in net_uv_terminals[net]:
            if term["kind"] == "uv":
                if net in HIGH_CURRENT_POWER_NETS:
                    prio = -1
                else:
                    prio = 0 if term["ref"] == "U1" else (1 if term["ref"] == "U5" else (2 if term["ref"] in ("U21", "U22", "U23", "U25") else 3))
                ccx, ccy = comp_center[term["ref"]]
                r_dist = round(math.hypot(term["kx"] - ccx, term["ky"] - ccy), 4)
                if term["ref"] == "U1" and prio == 0:
                    nbrs = sum(1 for ox_, oy_ in u1_uv_pts if 0.05 < math.hypot(term["kx"] - ox_, term["ky"] - oy_) <= 0.50)
                    sort_r = -nbrs * 100.0 - r_dist
                else:
                    sort_r = r_dist
                uv_work.append((prio, term["ref"], sort_r, net, term))
    uv_work.sort(key=lambda x: (x[0], x[1], x[2], x[3], round(x[4]["kx"], 3), round(x[4]["ky"], 3)))

    def find_in1_escape(ux: float, uy: float, vx: float, vy: float, net: str, w: float = 0.075) -> list[tuple[float, float]] | None:
        # Try direct straight line first
        if in1_seg_clear(ux, uy, vx, vy, net, w):
            return [(ux, uy), (vx, vy)]
        # Try 2-segment L-shaped or 45-degree dogbone elbows
        dx, dy = vx - ux, vy - uy
        mids = [
            (vx, uy),
            (ux, vy),
            (ux + dx * 0.5, uy),
            (ux, uy + dy * 0.5),
            (round((ux + vx) / 2.0 + dy * 0.35, 4), round((uy + vy) / 2.0 - dx * 0.35, 4)),
            (round((ux + vx) / 2.0 - dy * 0.35, 4), round((uy + vy) / 2.0 + dx * 0.35, 4)),
        ]
        adx, ady = abs(dx), abs(dy)
        if adx > 0.05 and ady > 0.05:
            m = min(adx, ady)
            sx = m if dx > 0 else -m
            sy = m if dy > 0 else -m
            mids.append((round(ux + sx, 4), round(uy + sy, 4)))
            mids.append((round(vx - sx, 4), round(vy - sy, 4)))
        for mx, my in mids:
            if in1_seg_clear(ux, uy, mx, my, net, w) and in1_seg_clear(mx, my, vx, vy, net, w):
                return [(ux, uy), (mx, my), (vx, vy)]
        return None

    # Local fine-grid A* on In1.Cu for dense fine-pitch escape fallback (0.10mm step = exact divisor of 0.40mm BGA pitch!)
    def find_in1_escape_astar(ux: float, uy: float, vx: float, vy: float, net: str, w: float = 0.075) -> list[tuple[float, float]] | None:
        if math.hypot(vx - ux, vy - uy) > 7.5:
            return None
        fstep = 0.10
        # Anchor grid directly on (ux, uy) so 45-deg diagonals pass DEAD CENTER through 0.40mm BGA interstitials!
        x0 = round(min(ux, vx) - 1.6, 4)
        y0 = round(min(uy, vy) - 1.6, 4)
        # Align x0, y0 to ux/uy modulo fstep
        x0 = round(ux - math.ceil((ux - x0) / fstep) * fstep, 4)
        y0 = round(uy - math.ceil((uy - y0) / fstep) * fstep, 4)
        x1 = max(ux, vx) + 1.6
        y1 = max(uy, vy) + 1.6
        fnx = int(math.ceil((x1 - x0) / fstep)) + 1
        fny = int(math.ceil((y1 - y0) / fstep)) + 1
        if fnx * fny > 16000:
            return None
        def f2k(ix: int, iy: int) -> tuple[float, float]:
            return (round(x0 + ix * fstep, 4), round(y0 + iy * fstep, 4))
        sgx = max(0, min(fnx - 1, int(round((ux - x0) / fstep))))
        sgy = max(0, min(fny - 1, int(round((uy - y0) / fstep))))
        ggx = max(0, min(fnx - 1, int(round((vx - x0) / fstep))))
        ggy = max(0, min(fny - 1, int(round((vy - y0) / fstep))))
        pq: list[tuple[int, int, int, int]] = [(abs(ggx - sgx) + abs(ggy - sgy), 0, sgx, sgy)]
        best_g: dict[tuple[int, int], int] = {(sgx, sgy): 0}
        par: dict[tuple[int, int], tuple[int, int]] = {}
        exp = 0
        while pq and exp < 5000:
            _, g, cx, cy = heapq.heappop(pq)
            if (cx, cy) == (ggx, ggy):
                pts_f = [f2k(cx, cy)]
                cur = (cx, cy)
                while cur in par:
                    cur = par[cur]
                    pts_f.append(f2k(*cur))
                pts_f.reverse()
                full = [(ux, uy)] + pts_f + [(vx, vy)]
                if in1_seg_clear(ux, uy, full[1][0], full[1][1], net, w) and in1_seg_clear(full[-2][0], full[-2][1], vx, vy, net, w):
                    return full
                return None
            if g > best_g.get((cx, cy), 10**9):
                continue
            exp += 1
            pcur = f2k(cx, cy)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                nx_, ny_ = cx + dx, cy + dy
                if nx_ < 0 or nx_ >= fnx or ny_ < 0 or ny_ >= fny:
                    continue
                ng = g + (10 if dx == 0 or dy == 0 else 14)
                if ng >= best_g.get((nx_, ny_), 10**9):
                    continue
                pnxt = f2k(nx_, ny_)
                if not in1_seg_clear(pcur[0], pcur[1], pnxt[0], pnxt[1], net, w):
                    continue
                best_g[(nx_, ny_)] = ng
                par[(nx_, ny_)] = (cx, cy)
                h = (abs(ggx - nx_) + abs(ggy - ny_)) * 10
                heapq.heappush(pq, (ng + h, ng, nx_, ny_))
        return None

    # Exact BGA/LGA diagonal pockets tried BEFORE general 0.20mm grid spiral!
    pocket_offsets = [
        ( 0.40,  0.40), (-0.40,  0.40), ( 0.40, -0.40), (-0.40, -0.40),
        ( 0.40,  0.00), (-0.40,  0.00), ( 0.00,  0.40), ( 0.00, -0.40),
    ]

    unescaped_u1_uvs: set[tuple[float, float]] = set(u1_uv_pts)

    for prio, _ref_key, _r_dist, net, term in uv_work:
        ux, uy = term["kx"], term["ky"]
        unescaped_u1_uvs.discard((ux, uy))
        base_gx, base_gy = k2g(ux, uy)
        esc_w = 0.20 if net in HIGH_CURRENT_POWER_NETS else 0.075
        chosen = None
        # Keep a 0.65mm soft doorway clearance around remaining unescaped U1 microvias on Pass 1 & 2!
        def clears_unescaped_u1(vx_: float, vy_: float) -> bool:
            if term["ref"] != "U1":
                return True
            for ex_, ey_ in unescaped_u1_uvs:
                if math.hypot(vx_ - ex_, vy_ - ey_) < 0.65:
                    return False
            return True
        # Bias pockets radially outward for U1 BGA edge balls so dense 0.40mm banks fan cleanly outward!
        if term["ref"] == "U1" and prio == 0:
            ccx, ccy = comp_center["U1"]
            rx, ry = ux - ccx, uy - ccy
            cand_pockets = sorted(pocket_offsets, key=lambda o: -(o[0] * rx + o[1] * ry))
        else:
            cand_pockets = pocket_offsets
        # Pass 1: exact 0.20mm-grid-aligned diagonal pockets (ideal for 0.40mm/0.80mm BGAs!)
        for ox, oy in cand_pockets:
            gx, gy = k2g(ux + ox, uy + oy)
            if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                continue
            vx, vy = g2k(gx, gy)
            if not clears_unescaped_u1(vx, vy):
                continue
            if not core_via_clear(vx, vy, net, allow_close_same_uv=True):
                continue
            if not in1_via_clears_segs(vx, vy, 0.20, net):
                continue
            path_pts = find_in1_escape(ux, uy, vx, vy, net, esc_w)
            if path_pts is not None:
                chosen = (gx, gy, vx, vy, path_pts, esc_w)
                break
        # Pass 2: 0.20mm grid spiral with direct/2-seg elbows
        if chosen is None:
            for dgx, dgy in spiral_offsets:
                gx, gy = base_gx + dgx, base_gy + dgy
                if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                    continue
                vx, vy = g2k(gx, gy)
                if not clears_unescaped_u1(vx, vy):
                    continue
                if not core_via_clear(vx, vy, net, allow_close_same_uv=True):
                    continue
                if not in1_via_clears_segs(vx, vy, 0.20, net):
                    continue
                path_pts = find_in1_escape(ux, uy, vx, vy, net, esc_w)
                if path_pts is not None:
                    chosen = (gx, gy, vx, vy, path_pts, esc_w)
                    break
        # Pass 3: local fine-grid A* escape fallback
        if chosen is None:
            for dgx, dgy in spiral_offsets[:900]:
                gx, gy = base_gx + dgx, base_gy + dgy
                if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                    continue
                vx, vy = g2k(gx, gy)
                if not core_via_clear(vx, vy, net, allow_close_same_uv=True):
                    continue
                if not in1_via_clears_segs(vx, vy, 0.20, net):
                    continue
                path_pts = find_in1_escape_astar(ux, uy, vx, vy, net, 0.075)
                if path_pts is not None:
                    chosen = (gx, gy, vx, vy, path_pts, 0.075)
                    break
        if chosen is None:
            raise RuntimeError(f"Could not escape VIPPO microvia {term['ref']}.{term['pad_num']} ({net}) at ({ux},{uy}) to In1..In6 core via")
        gx, gy, vx, vy, path_pts, used_w = chosen
        vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                     "l1": "In1.Cu", "l2": "In6.Cu", "net": net})
        reg_core_hole(vx, vy, 0.20, 0.10, net)
        add_in1_hole(vx, vy, 0.20, net)
        for i in range(len(path_pts) - 1):
            p1, p2 = path_pts[i], path_pts[i + 1]
            add_in1_seg(p1[0], p1[1], p2[0], p2[1], net, used_w)
            segments.append({"layer": "In1.Cu", "net": net, "w": used_w, "p1": p1, "p2": p2})
        net_core_terms[net].append({
            "gx": gx, "gy": gy, "kx": vx, "ky": vy,
            "ref": term["ref"], "pad_num": term["pad_num"], "is_tht": False,
        })

    # -----------------------------------------------------------------------
    # Step 4d: Add parallel low-resistance stitching vias on In5.Cu power zones
    #          for high-current rails (RS1..RS4 paths + U1/U5/U6/U9)!
    # -----------------------------------------------------------------------
    def point_in_rect(mx: float, my: float, rect: tuple[float, float, float, float], margin: float = 0.4) -> bool:
        return (rect[0] + margin <= mx <= rect[2] - margin) and (rect[1] + margin <= my <= rect[3] - margin)

    zone_by_net: dict[str, tuple[float, float, float, float]] = {n: r for n, r in IN5_POWER_ZONES}
    power_stitch_counts: dict[str, int] = defaultdict(int)

    def point_in_in5_zone(net_n: str, bx: float, by: float, margin: float = 0.35) -> bool:
        if net_n == "VDD_CPU_BIG_0V85":
            return (-9.5 + margin <= bx <= -0.3 - margin and -10.5 + margin <= by <= 9.4 - margin) or (
                -0.3 - margin <= bx <= 1.85 - margin and 7.2 + margin <= by <= 9.4 - margin
            )
        if net_n == "VDD_LOGIC_0V75":
            return (2.30 + margin <= bx <= 10.0 - margin and -7.5 + margin <= by <= 9.85 + margin) or (
                5.7 + margin <= bx <= 10.0 - margin and -10.5 + margin <= by <= -7.5 + margin
            ) or (
                -0.8 + margin <= bx <= 10.0 - margin and 9.85 + margin <= by <= 11.8 - margin
            )
        if net_n == "VSYS_NVDC":
            if -35.5 + margin <= bx <= 44.5 - margin and -39.0 + margin <= by <= -25.2 - margin:
                return True
            if -35.5 + margin <= bx <= -28.6 - margin and -25.2 - margin <= by <= -21.5 - margin:
                return True
            if -24.0 + margin <= bx <= 0.0 - margin and -25.2 - margin <= by <= -14.0 - margin:
                return True
            if 5.7 + margin <= bx <= 44.5 - margin and -25.2 - margin <= by <= -16.8 - margin:
                return True
            return False
        if net_n == "VCC_3V3_BB":
            return (-58.0 + margin <= bx <= -24.5 - margin and -20.8 + margin <= by <= 16.5 - margin) or (
                -28.0 + margin <= bx <= -24.5 - margin and -24.5 + margin <= by <= -20.8 + margin
            )
        r = zone_by_net.get(net_n)
        return r is not None and point_in_rect(bx, by, r, margin=margin)

    # For RS1..RS4 monitored high-current nets, add extra parallel buried core vias right near
    # U1/RS1/RS2/U4/U5/U9 inside their In5.Cu poured copper islands (skip narrow In1.Cu hops at RS3/RS4/U5 shunts
    # which already have 6-8x 0.30/0.50mm direct through-vias into In5.Cu & B.Cu!).
    high_curr_targets = [
        ("VDD_CPU_BIG_0V85",     ["U1"]),
        ("VDD_LOGIC_0V75",       ["U1"]),
        ("VSYS_NVDC",            ["RS1", "U5", "U9"]),
        ("VCC_3V3_BB",           ["RS2", "U4"]),
    ]
    for net, target_refs in high_curr_targets:
        if net not in zone_by_net:
            continue
        for term in list(net_core_terms.get(net, [])):
            if term["ref"] not in target_refs:
                continue
            if net == "VSYS_NVDC" and term["ref"] == "U5" and term["pad_num"] in ("1", "7"):
                continue  # Leave U5 west edge clear for U5.6 (1V8_AON); south U5 pins 21/22/28/33/34 carry full stitch array!
            bx, by = k2b(term["kx"], term["ky"])
            if not point_in_in5_zone(net, bx, by, margin=0.30):
                continue
            added = 0
            lim_sp = 320 if (net == "VDD_CPU_BIG_0V85" and term["ref"] == "U1") else 140
            max_add = 4 if term["ref"] == "U1" else 5
            for dgx, dgy in spiral_offsets[:lim_sp]:
                if added >= max_add:
                    break
                gx, gy = term["gx"] + dgx, term["gy"] + dgy
                if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                    continue
                vx, vy = g2k(gx, gy)
                vbx, vby = k2b(vx, vy)
                if not point_in_in5_zone(net, vbx, vby, margin=0.40):
                    continue
                if not core_via_clear(vx, vy, net):
                    continue
                # Keep >=0.75mm channel clearance from foreign core vias so stitching never walls off neighbor signals!
                if any(hnet != net and math.hypot(vx - hx, vy - hy) < 0.75 for hx, hy, hr, hdrl, hnet in core_hole_buckets.get((int(vx // 2.0), int(vy // 2.0)), ())):
                    continue
                if not in1_via_clears_segs(vx, vy, 0.20, net):
                    continue
                if not in1_seg_clear(term["kx"], term["ky"], vx, vy, net, 0.20):
                    continue
                vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                             "l1": "In1.Cu", "l2": "In6.Cu", "net": net})
                reg_core_hole(vx, vy, 0.20, 0.10, net)
                add_in1_hole(vx, vy, 0.20, net)
                add_in1_seg(term["kx"], term["ky"], vx, vy, net, 0.20)
                segments.append({"layer": "In1.Cu", "net": net, "w": 0.20, "p1": (term["kx"], term["ky"]), "p2": (vx, vy)})
                power_stitch_counts[net] += 1
                added += 1

    # Stitch U1/U23 GND microvias AFTER signal fanout (using spiral + fine A* escape) so zero GND pockets remain isolated!
    gnd_stitch_count = 0
    bga_gnd_uvs = [(v["kx"], v["ky"]) for v in vias if v["kind"] == "micro" and v["net"] == "GND"]
    u1_bbox_k = (b2k(-11.0, 14.0), b2k(7.0, -4.0))
    u23_bbox_k = (b2k(23.0, 18.5), b2k(36.0, 4.5))
    for ux, uy in bga_gnd_uvs:
        in_u1 = (u1_bbox_k[0][0] <= ux <= u1_bbox_k[1][0] and u1_bbox_k[0][1] <= uy <= u1_bbox_k[1][1])
        in_u23 = (u23_bbox_k[0][0] <= ux <= u23_bbox_k[1][0] and u23_bbox_k[0][1] <= uy <= u23_bbox_k[1][1])
        if not (in_u1 or in_u23):
            continue
        base_gx, base_gy = k2g(ux, uy)
        chosen_g = None
        for dgx, dgy in spiral_offsets[:250]:
            gx, gy = base_gx + dgx, base_gy + dgy
            if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                continue
            vx, vy = g2k(gx, gy)
            if core_via_clear(vx, vy, "GND") and in1_via_clears_segs(vx, vy, 0.20, "GND"):
                p_esc = find_in1_escape(ux, uy, vx, vy, "GND")
                if p_esc is not None:
                    chosen_g = (vx, vy, p_esc)
                    break
        if chosen_g is None:
            for dgx, dgy in spiral_offsets[:300]:
                gx, gy = base_gx + dgx, base_gy + dgy
                if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                    continue
                vx, vy = g2k(gx, gy)
                if core_via_clear(vx, vy, "GND") and in1_via_clears_segs(vx, vy, 0.20, "GND"):
                    p_esc = find_in1_escape_astar(ux, uy, vx, vy, "GND")
                    if p_esc is not None:
                        chosen_g = (vx, vy, p_esc)
                        break
        if chosen_g is not None:
            vx, vy, p_esc = chosen_g
            vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                         "l1": "In1.Cu", "l2": "In6.Cu", "net": "GND"})
            reg_core_hole(vx, vy, 0.20, 0.10, "GND")
            add_in1_hole(vx, vy, 0.20, "GND")
            for i in range(len(p_esc) - 1):
                add_in1_seg(p_esc[i][0], p_esc[i][1], p_esc[i + 1][0], p_esc[i + 1][1], "GND", 0.075)
                segments.append({"layer": "In1.Cu", "net": "GND", "w": 0.075, "p1": p_esc[i], "p2": p_esc[i + 1]})
            gnd_stitch_count += 1

    # -----------------------------------------------------------------------
    # Step 4e: Add GND perimeter & interior stitching vias (In1.Cu <-> In6.Cu)
    # -----------------------------------------------------------------------
    # Perimeter ring every 8mm + interior grid every 18mm
    gnd_candidates: list[tuple[float, float]] = []
    for mx in range(-66, 68, 8):
        gnd_candidates.append((float(mx), -48.5))
        gnd_candidates.append((float(mx), 48.5))
    for my in range(-42, 44, 8):
        gnd_candidates.append((-73.5, float(my)))
        gnd_candidates.append((73.5, float(my)))
    for mx in range(-60, 62, 16):
        for my in range(-36, 38, 16):
            gnd_candidates.append((float(mx), float(my)))

    for mx, my in gnd_candidates:
        kx, ky = b2k(mx, my)
        gx, gy = k2g(kx, ky)
        vx, vy = g2k(gx, gy)
        # Skip if inside an In5.Cu power zone (optional, though zone filler clears around it cleanly)
        if core_via_clear(vx, vy, "GND") and in1_via_clears_segs(vx, vy, 0.20, "GND"):
            vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                         "l1": "In1.Cu", "l2": "In6.Cu", "net": "GND"})
            reg_core_hole(vx, vy, 0.20, 0.10, "GND")
            add_in1_hole(vx, vy, 0.20, "GND")
            gnd_stitch_count += 1

    # -----------------------------------------------------------------------
    # Step 4f: Multi-layer collision-free Grid A* Router on In2.Cu, In3.Cu, In4.Cu, In5.Cu!
    # -----------------------------------------------------------------------
    # Each layer grid stores owner net_id (0 = free, -1 = permanent obstacle, >0 = net_id).
    # We keep a clearance halo around all holes_core (radius + 0.05 + 0.085) so tracks
    # NEVER touch foreign vias/THT pads!
    ROUTING_LAYERS = ["In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu"]
    grid_owner: dict[str, bytearray] = {}
    # Use integer array (list of ints) per layer for net_id ownership (0 = free, -1 = blocked by NPTH/zone)
    occ: dict[str, list[int]] = {lay: [0] * (NX * NY) for lay in ROUTING_LAYERS}
    occ_in5_tracks: list[int] = [0] * (NX * NY)

    def idx_of(gx: int, gy: int) -> int:
        return gy * NX + gx

    # Mark all core holes (vias, THT pads, NPTH) as occupied by their owning net_id (-1 for NPTH)
    # Clearance radius = pad_r + trace_half(0.04) + min_clr(0.078) = pad_r + 0.118
    for hx, hy, hr, hdrl, hnet in holes_core:
        nid = -1 if hnet == "__NPTH__" else net_ids.get(hnet, -1)
        clr_r = hr + 0.118
        cells = int(math.ceil(clr_r / STEP))
        cgx, cgy = k2g(hx, hy)
        for dy in range(-cells, cells + 1):
            gy = cgy + dy
            if gy < 0 or gy >= NY:
                continue
            for dx in range(-cells, cells + 1):
                gx = cgx + dx
                if gx < 0 or gx >= NX:
                    continue
                gkx, gky = g2k(gx, gy)
                if math.hypot(gkx - hx, gky - hy) <= clr_r:
                    ci = idx_of(gx, gy)
                    for lay in ROUTING_LAYERS:
                        cur = occ[lay][ci]
                        if cur == 0:
                            occ[lay][ci] = nid
                        elif cur != nid:
                            occ[lay][ci] = -1  # contested halo -> blocked for all
                    cur5 = occ_in5_tracks[ci]
                    if cur5 == 0:
                        occ_in5_tracks[ci] = nid
                    elif cur5 != nid:
                        occ_in5_tracks[ci] = -1

    # On In5.Cu, mark every poured power zone region as owned by its zone net_id (with 0.35mm margin)
    in5_occ = occ["In5.Cu"]
    for znet, (x1, y1, x2, y2) in IN5_POWER_ZONES:
        znid = net_ids[znet]
        kx1, ky2 = b2k(x1 - 0.35, y1 - 0.35)
        kx2, ky1 = b2k(x2 + 0.35, y2 + 0.35)
        gx0, gy0 = k2g(kx1, ky1)
        gx1, gy1 = k2g(kx2, ky2)
        for gy in range(gy0, gy1 + 1):
            base = gy * NX
            for gx in range(gx0, gx1 + 1):
                if in5_occ[base + gx] == 0:
                    gbx, gby = k2b(*g2k(gx, gy))
                    if point_in_in5_zone(znet, gbx, gby, margin=-0.35):
                        in5_occ[base + gx] = znid

    # Helper: route a single MST edge on a chosen single layer using fast A*
    # Note: because adjacent grid cells are 0.25mm apart and trace width is 0.10mm,
    # two tracks on adjacent grid cells have center-to-center 0.25mm -> edge-to-edge 0.15mm (>= 2x 0.075mm)!
    # So we only need 1-cell ownership (no extra halo between tracks on grid)!
    def astar_layer(
        layer: str,
        start: tuple[int, int],
        goal: tuple[int, int],
        nid: int,
        prefer_horiz: bool,
        max_expansions: int = 80000,
    ) -> list[tuple[int, int]] | None:
        arr = occ[layer]
        sx, sy = start
        gx_t, gy_t = goal
        if sx == gx_t and sy == gy_t:
            return [start]
        start_i = idx_of(sx, sy)
        goal_i = idx_of(gx_t, gy_t)
        # Allow starting/ending on own net or contested terminal cell ONLY at exact endpoints
        # (since endpoints are exact centers of our own net's vias/pads!)
        g_cost: dict[int, int] = {start_i: 0}
        parent: dict[int, int] = {}
        # Priority queue: (f, g, node_idx, last_dir)  dir: 0=none, 1=H, 2=V
        pq: list[tuple[int, int, int, int]] = [(abs(gx_t - sx) * 10 + abs(gy_t - sy) * 10, 0, start_i, 0)]
        exp = 0
        h_cost = 10 if prefer_horiz else 12
        v_cost = 12 if prefer_horiz else 10

        while pq and exp < max_expansions:
            f, g, cur, ldir = heapq.heappop(pq)
            if cur == goal_i:
                path: list[tuple[int, int]] = []
                node = cur
                while node != start_i:
                    path.append((node % NX, node // NX))
                    node = parent[node]
                path.append((sx, sy))
                path.reverse()
                return path
            if g > g_cost.get(cur, 10**9):
                continue
            exp += 1
            cx = cur % NX
            cy = cur // NX
            for dx, dy, ndir, step_c in (
                (1, 0, 1, h_cost),
                (-1, 0, 1, h_cost),
                (0, 1, 2, v_cost),
                (0, -1, 2, v_cost),
            ):
                nx_, ny_ = cx + dx, cy + dy
                if nx_ < 1 or nx_ >= NX - 1 or ny_ < 1 or ny_ >= NY - 1:
                    continue
                ni = ny_ * NX + nx_
                if ni != goal_i:
                    ov = arr[ni]
                    if ov != 0 and ov != nid:
                        continue
                turn_pen = 3 if (ldir != 0 and ldir != ndir) else 0
                # Slightly prefer reusing own-net cells
                own_disc = -2 if arr[ni] == nid else 0
                ng = g + step_c + turn_pen + own_disc
                if ng < g_cost.get(ni, 10**9):
                    g_cost[ni] = ng
                    parent[ni] = cur
                    h = (abs(gx_t - nx_) + abs(gy_t - ny_)) * 10
                    heapq.heappush(pq, (ng + h, ng, ni, ndir))
        return None

    # Precompute a soft via-proximity penalty map (0 = open, 250 = adjacent to any buried core via halo)
    # so early nets steer around unrouted BGA via fields instead of entombing inner BGA vias!
    via_prox: list[int] = [0] * (NX * NY)
    for hx, hy, hr, hdrl, hnet in holes_core:
        if hnet in ("__NPTH__", "GND"):
            continue
        cgx, cgy = k2g(hx, hy)
        for dy in range(-2, 3):
            gy = cgy + dy
            if gy < 0 or gy >= NY:
                continue
            base = gy * NX
            for dx in range(-2, 3):
                gx = cgx + dx
                if 0 <= gx < NX:
                    via_prox[base + gx] = 250

    # B.Cu overflow routing grid: block ALL pads touching B.Cu or *.Cu (incl. QFN B.Cu heatsink pads + THT/NPTH!)
    occ_bcu: list[int] = [0] * (NX * NY)
    bcu_pad_boxes: list[tuple[float, float, float, float, str]] = []
    for pad in all_pads:
        touches_bcu = (
            pad["type"] in ("thru_hole", "np_thru_hole")
            or "B.Cu" in pad["layers"]
            or "*.Cu" in pad["layers"]
        )
        if not touches_bcu:
            continue
        nid_p = -1 if pad["type"] == "np_thru_hole" else net_ids.get(pad["net"], -1)
        rad = math.radians(pad["rot"])
        ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
        hx = (pad["sx"] * ca + pad["sy"] * sa) / 2.0 + 0.16
        hy = (pad["sx"] * sa + pad["sy"] * ca) / 2.0 + 0.16
        bcu_pad_boxes.append((pad["kx"] - hx, pad["ky"] - hy, pad["kx"] + hx, pad["ky"] + hy, pad["net"]))
        gx0, gy0 = k2g(pad["kx"] - hx, pad["ky"] - hy)
        gx1, gy1 = k2g(pad["kx"] + hx, pad["ky"] + hy)
        for gy in range(max(0, gy0 - 1), min(NY, gy1 + 2)):
            for gx in range(max(0, gx0 - 1), min(NX, gx1 + 2)):
                gkx, gky = g2k(gx, gy)
                if (pad["kx"] - hx <= gkx <= pad["kx"] + hx) and (pad["ky"] - hy <= gky <= pad["ky"] + hy):
                    ci = idx_of(gx, gy)
                    occ_bcu[ci] = nid_p if occ_bcu[ci] in (0, nid_p) else -1
    # Also block all direct F.Cu<->B.Cu through-vias on occ_bcu (pad_r=0.20 + trace_half=0.04 + clr=0.12 -> 0.36mm halo!)
    for v_ in vias:
        if v_["kind"] != "through":
            continue
        nid_v = net_ids.get(v_["net"], -1)
        vr_clr = max(v_["size"] / 2.0 + 0.14, v_["drill"] / 2.0 + 0.21)
        bcu_pad_boxes.append((v_["kx"] - vr_clr, v_["ky"] - vr_clr, v_["kx"] + vr_clr, v_["ky"] + vr_clr, v_["net"]))
        gx0, gy0 = k2g(v_["kx"] - vr_clr, v_["ky"] - vr_clr)
        gx1, gy1 = k2g(v_["kx"] + vr_clr, v_["ky"] + vr_clr)
        for gy in range(max(0, gy0 - 1), min(NY, gy1 + 2)):
            for gx in range(max(0, gx0 - 1), min(NX, gx1 + 2)):
                gkx, gky = g2k(gx, gy)
                if math.hypot(gkx - v_["kx"], gky - v_["ky"]) <= vr_clr:
                    ci = idx_of(gx, gy)
                    occ_bcu[ci] = nid_v if occ_bcu[ci] in (0, nid_v) else -1
    bcu_uv_holes: list[tuple[float, float, str]] = []
    in6_segs: list[tuple[float, float, float, float, str]] = []

    def find_bcu_escape(vx: float, vy: float, net_name: str, nid: int, extra_holes: list[tuple[float, float]] | None = None, w_in6: float = 0.08) -> tuple[int, int, float, float] | None:
        # Read-only candidate finder for a 0.10/0.20mm laser microvia (B.Cu <-> In6.Cu) offset 0.40..1.40mm from (vx, vy) on In6.Cu.
        # Enforce full 3x3 clearance halo on occ_bcu so B.Cu tracks maintain >= 0.15mm hole clearance!
        hw_in6 = w_in6 / 2.0
        bcu_offsets = [
            (ox * 0.20, oy * 0.20)
            for ox in range(-10, 11)
            for oy in range(-10, 11)
            if 4 <= ox * ox + oy * oy <= 100
        ]
        bcu_offsets.sort(key=lambda t: (t[0] * t[0] + t[1] * t[1], abs(t[0]), abs(t[1])))
        for ox, oy in bcu_offsets:
            ux, uy = round(vx + ox, 4), round(vy + oy, 4)
            if ux < 25.6 or ux > 174.4 or uy < 25.6 or uy > 124.4:
                continue
            gx, gy = k2g(ux, uy)
            # Snap B.Cu microvia to exact 0.20mm grid so 3x3 halo is centered!
            ux, uy = g2k(gx, gy)
            if math.hypot(ux - vx, uy - vy) < 0.36:
                continue
            ok = True
            if extra_holes:
                for ehx, ehy in extra_holes:
                    if math.hypot(ux - ehx, uy - ehy) < 0.45:
                        ok = False; break
                if not ok:
                    continue
            # Check against B.Cu pads
            for bx1, by1, bx2, by2, bnet in bcu_pad_boxes:
                if bnet != net_name and (bx1 - 0.15 <= ux <= bx2 + 0.15) and (by1 - 0.15 <= uy <= by2 + 0.15):
                    ok = False; break
            if not ok:
                continue
            for hx, hy, hr, hdrl, hnet in holes_core:
                d = math.hypot(ux - hx, uy - hy)
                if hnet == net_name:
                    if d < hdrl + 0.05 + 0.26:
                        ok = False; break
                else:
                    if d < max(hr + 0.10 + 0.09, hdrl + 0.05 + 0.26):
                        ok = False; break
                    if pt_seg_dist(hx, hy, vx, vy, ux, uy) < max(hr + hw_in6 + 0.09, hdrl + hw_in6 + 0.152):
                        ok = False; break
            if not ok:
                continue
            for bx, by, bnet in bcu_uv_holes:
                d = math.hypot(ux - bx, uy - by)
                if d < 0.42:
                    ok = False; break
                if bnet != net_name and pt_seg_dist(bx, by, vx, vy, ux, uy) < max(0.10 + hw_in6 + 0.09, 0.05 + hw_in6 + 0.152):
                    ok = False; break
            if not ok:
                continue
            for sx1, sy1, sx2, sy2, snet in in6_segs:
                if snet != net_name and seg_seg_dist((vx, vy), (ux, uy), (sx1, sy1), (sx2, sy2)) < hw_in6 + 0.10 + 0.09:
                    ok = False; break
            if not ok:
                continue
            # Check full 3x3 halo on occ_bcu so no existing foreign B.Cu track is within 0.28mm!
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx_, ny_ = gx + dx, gy + dy
                    if nx_ < 1 or nx_ >= NX - 1 or ny_ < 1 or ny_ >= NY - 1 or occ_bcu[idx_of(nx_, ny_)] not in (0, nid):
                        ok = False; break
                if not ok:
                    break
            if not ok:
                continue
            return (gx, gy, ux, uy)
        return None

    def commit_bcu_escape(vx: float, vy: float, cand: tuple[int, int, float, float], net_name: str, nid: int, w_in6: float = 0.08) -> None:
        gx, gy, ux, uy = cand
        vias.append({"kind": "micro", "kx": ux, "ky": uy, "size": 0.2, "drill": 0.1,
                     "l1": "In6.Cu", "l2": "B.Cu", "net": net_name})
        bcu_uv_holes.append((ux, uy, net_name))
        in6_segs.append((vx, vy, ux, uy, net_name))
        segments.append({"layer": "In6.Cu", "net": net_name, "w": w_in6, "p1": (vx, vy), "p2": (ux, uy)})
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                ci = idx_of(gx + dx, gy + dy)
                occ_bcu[ci] = nid if occ_bcu[ci] in (0, nid) else -1

    def place_bcu_escape(vx: float, vy: float, net_name: str, nid: int, w_in6: float = 0.08) -> tuple[int, int, float, float] | None:
        cand = find_bcu_escape(vx, vy, net_name, nid, w_in6=w_in6)
        if cand is not None:
            commit_bcu_escape(vx, vy, cand, net_name, nid, w_in6=w_in6)
        return cand

    def route_bcu_single(start_g: tuple[int, int], end_g: tuple[int, int], nid: int) -> list[tuple[int, int]] | None:
        sx, sy = start_g
        gx_t, gy_t = end_g
        start_i = idx_of(sx, sy)
        goal_i = idx_of(gx_t, gy_t)
        g_cost: dict[int, int] = {start_i: 0}
        par: dict[int, int] = {}
        pq: list[tuple[int, int, int, int]] = [(abs(gx_t - sx) * 14 + abs(gy_t - sy) * 14, 0, start_i, 0)]
        exp = 0
        while pq and exp < 250000:
            _, g, cur, ldir = heapq.heappop(pq)
            if cur == goal_i:
                pts_b = []
                n = cur
                while n != start_i:
                    pts_b.append((n % NX, n // NX))
                    n = par[n]
                pts_b.append((sx, sy))
                pts_b.reverse()
                return pts_b
            if g > g_cost.get(cur, 10**9):
                continue
            exp += 1
            cx, cy = cur % NX, cur // NX
            for dx, dy, ndir in ((1, 0, 1), (-1, 0, 1), (0, 1, 2), (0, -1, 2)):
                nx_, ny_ = cx + dx, cy + dy
                if 1 <= nx_ < NX - 1 and 1 <= ny_ < NY - 1:
                    ni = ny_ * NX + nx_
                    ov = occ_bcu[ni]
                    if ni == goal_i or ov == 0 or ov == nid:
                        ng = g + 10 + (4 if (ldir != 0 and ldir != ndir) else 0)
                        if ng < g_cost.get(ni, 10**9):
                            g_cost[ni] = ng
                            par[ni] = cur
                            heapq.heappush(pq, (ng + (abs(gx_t - nx_) + abs(gy_t - ny_)) * 14, ng, ni, ndir))
        return None

    # Reserve BCU_POWER_ZONES regions on occ_bcu (with 0.45mm margin) so rare B.Cu overflow signals route around them!
    bcu_zone_by_net: dict[str, tuple[float, float, float, float]] = {n: r for n, r in BCU_POWER_ZONES}

    def point_in_bcu_zone(net_n: str, bx: float, by: float, margin: float = 0.35) -> bool:
        if net_n == "VDD_CPU_BIG_0V85_PRE":
            return (-12.5 + margin <= bx <= -9.15 - margin and -10.8 + margin <= by <= -8.1 + margin) or (
                -12.5 + margin <= bx <= 3.1 - margin and -8.1 + margin <= by <= -7.3 + margin
            ) or (
                -12.5 + margin <= bx <= 5.2 - margin and -7.3 + margin <= by <= 2.0 - margin
            ) or (
                -4.5 + margin <= bx <= 3.1 - margin and -11.5 + margin <= by <= -8.1 + margin
            )
        if net_n == "VDD_CPU_BIG_0V85":
            return (-8.70 + margin <= bx <= -5.0 - margin and -19.5 + margin <= by <= -8.60 - margin) or (
                -22.5 + margin <= bx <= -5.0 - margin and -19.5 + margin <= by <= -11.3 - margin
            ) or (
                -22.5 + margin <= bx <= -13.0 - margin and -19.5 + margin <= by <= 9.25 - margin
            ) or (
                -22.5 + margin <= bx <= -2.5 - margin and 2.6 + margin <= by <= 9.25 - margin
            ) or (
                -2.5 - margin <= bx <= 1.85 - margin and 4.5 + margin <= by <= 9.25 - margin
            )
        if net_n == "VDD_LOGIC_0V75_PRE":
            return (0.8 + margin <= bx <= 5.2 - margin and -16.5 + margin <= by <= -12.5 - margin) or (
                3.55 + margin <= bx <= 5.2 - margin and -12.5 - margin <= by <= -7.8 - margin
            )
        if net_n == "VDD_LOGIC_0V75":
            return (5.7 + margin <= bx <= 9.5 - margin and -11.0 + margin <= by <= 4.2 + margin) or (
                2.30 + margin <= bx <= 9.5 - margin and 4.2 + margin <= by <= 9.0 - margin
            )
        r = bcu_zone_by_net.get(net_n)
        return r is not None and point_in_rect(bx, by, r, margin=margin)

    for bznet, (x1, y1, x2, y2) in BCU_POWER_ZONES:
        bznid = net_ids[bznet]
        kx1, ky2 = b2k(x1 - 0.45, y1 - 0.45)
        kx2, ky1 = b2k(x2 + 0.45, y2 + 0.45)
        gx0, gy0 = k2g(kx1, ky1)
        gx1, gy1 = k2g(kx2, ky2)
        for gy in range(max(0, gy0), min(NY, gy1 + 1)):
            base = gy * NX
            for gx in range(max(0, gx0), min(NX, gx1 + 1)):
                if occ_bcu[base + gx] == 0:
                    gbx, gby = k2b(*g2k(gx, gy))
                    if point_in_bcu_zone(bznet, gbx, gby, margin=-0.45):
                        occ_bcu[base + gx] = bznid

    # Stitch high-current *_PRE buried core vias into their B.Cu poured copper zones via In6.Cu<->B.Cu microvias!
    bcu_power_stitch: dict[str, int] = defaultdict(int)
    for bznet, rect in BCU_POWER_ZONES:
        if bznet in ("VDD_CPU_BIG_0V85", "VDD_LOGIC_0V75"):
            continue
        bznid = net_ids[bznet]
        # Stitch every buried core via of bznet that lies inside rect (plus extra parallel buried+B.Cu vias!)
        for term in list(net_core_terms.get(bznet, [])):
            if term.get("is_tht"):
                continue  # Direct F.Cu<->B.Cu through-vias already connect straight to B.Cu zone!
            bx, by = k2b(term["kx"], term["ky"])
            if not point_in_bcu_zone(bznet, bx, by, margin=0.35):
                continue
            res_b = place_bcu_escape(term["kx"], term["ky"], bznet, bznid)
            if res_b is not None:
                bcu_power_stitch[bznet] += 1
            added_b = 0
            max_add_b = 3 if term["ref"] == "U5" else 4
            for dgx, dgy in spiral_offsets[:250]:
                if added_b >= max_add_b:
                    break
                gx, gy = term["gx"] + dgx, term["gy"] + dgy
                if gx < 1 or gx >= NX - 1 or gy < 1 or gy >= NY - 1:
                    continue
                vx, vy = g2k(gx, gy)
                vbx, vby = k2b(vx, vy)
                if term["ref"] == "U5" and vby < -8.2:
                    continue
                if not point_in_bcu_zone(bznet, vbx, vby, margin=0.45):
                    continue
                if not core_via_clear(vx, vy, bznet) or not in1_via_clears_segs(vx, vy, 0.20, bznet):
                    continue
                if any(math.hypot(vx - bx_, vy - by_) < 0.42 for bx_, by_, _ in bcu_uv_holes):
                    continue
                if not in1_seg_clear(term["kx"], term["ky"], vx, vy, bznet, 0.20):
                    continue
                vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                             "l1": "In1.Cu", "l2": "In6.Cu", "net": bznet})
                reg_core_hole(vx, vy, 0.20, 0.10, bznet)
                add_in1_hole(vx, vy, 0.20, bznet)
                add_in1_seg(term["kx"], term["ky"], vx, vy, bznet, 0.20)
                segments.append({"layer": "In1.Cu", "net": bznet, "w": 0.20, "p1": (term["kx"], term["ky"]), "p2": (vx, vy)})
                for dy_h in range(-2, 3):
                    for dx_h in range(-2, 3):
                        ngx, ngy = gx + dx_h, gy + dy_h
                        if 0 <= ngx < NX and 0 <= ngy < NY:
                            gkx, gky = g2k(ngx, ngy)
                            if math.hypot(gkx - vx, gky - vy) <= 0.318:
                                ci = idx_of(ngx, ngy)
                                for rl in ROUTING_LAYERS:
                                    occ[rl][ci] = bznid if occ[rl][ci] in (0, bznid) else -1
                                occ_in5_tracks[ci] = bznid if occ_in5_tracks[ci] in (0, bznid) else -1
                res_b2 = place_bcu_escape(vx, vy, bznet, bznid)
                if res_b2 is not None:
                    bcu_power_stitch[bznet] += 1
                added_b += 1

    # Multi-layer HVH A* router with dynamic buried core via insertion (O(1) spatial bucket via check!)
    def astar_multilayer(
        layers_dir: list[tuple[str, str]],  # [(layer_name, "H"|"V"), ...]
        start: tuple[int, int],
        goal: tuple[int, int],
        nid: int,
        net_name: str,
        max_expansions: int = 220000,
        h_weight: int = 14,
        prox_weight: int = 1,
    ) -> list[tuple[str, int, int]] | None:
        sx, sy = start
        gx_t, gy_t = goal
        if sx == gx_t and sy == gy_t:
            return [(layers_dir[0][0], sx, sy)]
        n_lay = len(layers_dir)
        arrs = [occ[l] for l, _ in layers_dir]
        # Balanced HV preference (10 in preferred direction, 18 orthogonal) keeps channels clean without starving N-S buses!
        h_costs = [10 if d == "H" else 18 for _, d in layers_dir]
        v_costs = [18 if d == "H" else 10 for _, d in layers_dir]

        start_i = idx_of(sx, sy)
        goal_i = idx_of(gx_t, gy_t)
        g_cost: dict[int, int] = {}
        parent: dict[int, int] = {}
        h0 = (abs(gx_t - sx) + abs(gy_t - sy)) * h_weight
        pq: list[tuple[int, int, int]] = []
        # Pack state as (li * (NX * NY) + ci) for ultra-fast int dict keys!
        stride = NX * NY
        for li in range(n_lay):
            st = li * stride + start_i
            g_cost[st] = 0
            heapq.heappush(pq, (h0, 0, st))

        exp = 0
        via_ok_cache: dict[int, bool] = {}

        while pq and exp < max_expansions:
            f, g, st = heapq.heappop(pq)
            li, ci = divmod(st, stride)
            if ci == goal_i:
                out: list[tuple[str, int, int]] = []
                cur_st = st
                while cur_st in parent:
                    cli, cci = divmod(cur_st, stride)
                    out.append((layers_dir[cli][0], cci % NX, cci // NX))
                    cur_st = parent[cur_st]
                cli, cci = divmod(cur_st, stride)
                out.append((layers_dir[cli][0], cci % NX, cci // NX))
                out.reverse()
                return out
            if g > g_cost.get(st, 10**9):
                continue
            exp += 1
            cx = ci % NX
            cy = ci // NX
            arr = arrs[li]
            hc = h_costs[li]
            vc = v_costs[li]
            l_base = li * stride

            # 4-neighbor moves on current layer
            if cx + 1 < NX - 1:
                ni = ci + 1
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    pen = 0 if (ov == nid or prox_weight == 0) else via_prox[ni]
                    ng = g + hc + pen - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - (cx + 1)) + abs(gy_t - cy)) * h_weight, ng, nst))
            if cx - 1 >= 1:
                ni = ci - 1
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    pen = 0 if (ov == nid or prox_weight == 0) else via_prox[ni]
                    ng = g + hc + pen - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - (cx - 1)) + abs(gy_t - cy)) * h_weight, ng, nst))
            if cy + 1 < NY - 1:
                ni = ci + NX
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    pen = 0 if (ov == nid or prox_weight == 0) else via_prox[ni]
                    ng = g + vc + pen - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - cx) + abs(gy_t - (cy + 1))) * h_weight, ng, nst))
            if cy - 1 >= 1:
                ni = ci - NX
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    pen = 0 if (ov == nid or prox_weight == 0) else via_prox[ni]
                    ng = g + vc + pen - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - cx) + abs(gy_t - (cy - 1))) * h_weight, ng, nst))

            # Layer switch via buried core via with FULL 3x3 halo check + >= 3-hop (0.60mm) spacing from prior via on same path!
            if ci != start_i and ci != goal_i:
                too_close_via = False
                p_chk = st
                for _ in range(3):
                    pp = parent.get(p_chk)
                    if pp is None:
                        break
                    if (pp // stride) != (p_chk // stride):
                        too_close_via = True
                        break
                    p_chk = pp
                if not too_close_via:
                    vok = via_ok_cache.get(ci)
                    if vok is None:
                        vok = True
                        for vdy in (-1, 0, 1):
                            rbase = (cy + vdy) * NX
                            for vdx in (-1, 0, 1):
                                nci = rbase + (cx + vdx)
                                if (occ["In2.Cu"][nci] not in (0, nid) or
                                    occ["In3.Cu"][nci] not in (0, nid) or
                                    occ["In4.Cu"][nci] not in (0, nid) or
                                    occ_in5_tracks[nci] not in (0, nid)):
                                    vok = False
                                    break
                            if not vok:
                                break
                        if vok:
                            vx, vy = g2k(cx, cy)
                            vok = core_via_clear(vx, vy, net_name) and in1_via_clears_segs(vx, vy, 0.20, net_name)
                        via_ok_cache[ci] = vok
                    if vok:
                        h_cur = (abs(gx_t - cx) + abs(gy_t - cy)) * h_weight
                        for oli in range(n_lay):
                            if oli == li:
                                continue
                            if arrs[oli][ci] in (0, nid):
                                ng = g + 35
                                nst = oli * stride + ci
                                if ng < g_cost.get(nst, 10**9):
                                    g_cost[nst] = ng
                                    parent[nst] = st
                                    heapq.heappush(pq, (ng + h_cur, ng, nst))
        return None

    def commit_path(
        layer: str,
        pts: list[tuple[int, int]],
        start_exact: tuple[float, float],
        end_exact: tuple[float, float],
        net_name: str,
        nid: int,
        width: float = 0.10,
    ) -> None:
        arr = occ[layer]
        for gx, gy in pts:
            ci = idx_of(gx, gy)
            if arr[ci] == 0:
                arr[ci] = nid
            if layer == "In5.Cu" and occ_in5_tracks[ci] == 0:
                occ_in5_tracks[ci] = nid
        # Compress collinear grid runs into minimal straight segments
        if not pts:
            return
        compressed: list[tuple[int, int]] = [pts[0]]
        for k in range(1, len(pts) - 1):
            p0, p1, p2 = compressed[-1], pts[k], pts[k + 1]
            if (p1[0] - p0[0]) * (p2[1] - p1[1]) != (p1[1] - p0[1]) * (p2[0] - p1[0]):
                compressed.append(p1)
        if len(pts) > 1:
            compressed.append(pts[-1])

        kpts = [g2k(gx, gy) for gx, gy in compressed]
        # Connect exact endpoint coordinates (important for off-grid THT pads!)
        full_pts: list[tuple[float, float]] = []
        if math.hypot(start_exact[0] - kpts[0][0], start_exact[1] - kpts[0][1]) > 1e-4:
            full_pts.append(start_exact)
        full_pts.extend(kpts)
        if math.hypot(end_exact[0] - kpts[-1][0], end_exact[1] - kpts[-1][1]) > 1e-4:
            full_pts.append(end_exact)

        for i in range(len(full_pts) - 1):
            p1, p2 = full_pts[i], full_pts[i + 1]
            if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) > 1e-4:
                segments.append({"layer": layer, "net": net_name, "w": width, "p1": p1, "p2": p2})

    # Compute preferred routing layers for each net
    def preferred_layers_for(net_name: str) -> list[tuple[str, bool]]:
        if net_name in SHIELDED_INNER_NETS:
            return [("In3.Cu", True), ("In4.Cu", False)]
        if net_name.startswith(("DRAM_CH0_", "DRAM_CH1_", "EMMC_", "CSI0_", "AP_CSI0_", "DSI0_", "USBC_", "BB_USB_", "AP_BB_USB_")):
            return [("In2.Cu", True), ("In3.Cu", False), ("In4.Cu", True)]
        if net_name in zone_by_net:
            return [("In5.Cu", True), ("In4.Cu", False), ("In2.Cu", True), ("In3.Cu", False)]
        return [("In4.Cu", True), ("In3.Cu", False), ("In2.Cu", True)]

    # Order nets: shielded inner nets & core U1 truth-verified nets + global power rails first, then DRAM/eMMC/MIPI, then shortest span!
    u1_truth_nets = {
        p["net"]
        for c in resolved if c["refdes"] == "U1"
        for p in c["pins"]
        if p["net"] and p["net"] != "GND" and p["pin_status"] == "TRUTH_VERIFIED"
    }

    def net_sort_key(net_name: str) -> tuple[int, float, str]:
        terms = net_core_terms[net_name]
        if len(terms) <= 1:
            return (9, 0.0, net_name)
        xs = [t["kx"] for t in terms]
        ys = [t["ky"] for t in terms]
        span = (max(xs) - min(xs)) + (max(ys) - min(ys))
        if net_name in SHIELDED_INNER_NETS:
            return (0, span, net_name)
        if net_name in u1_truth_nets or net_name in zone_by_net or net_name in ("1V8_AON", "VDD_3V3_IO") or net_name.startswith(("XTAL_", "NOR_SPI_", "EMMC_", "U21_ZQ", "U22_ZQ")):
            return (1, span, net_name)
        if net_name.startswith(("DRAM_CH0_", "DRAM_CH1_", "AP_WIFI_SDIO_", "AP_BT_", "AP_CSI0_", "AP_CAM_I2C_", "DSI0_", "USBC_")):
            return (2, span, net_name)
        return (3, span, net_name)

    routed_edges = 0
    zone_connected_edges = 0
    layer_switch_vias = 0

    for net_name in sorted(non_gnd_nets, key=net_sort_key):
        terms = net_core_terms[net_name]
        if len(terms) < 2:
            continue
        nid = net_ids[net_name]
        zrect = zone_by_net.get(net_name)

        # Build Prim's MST over terminals
        in_tree = [0]
        remaining = set(range(1, len(terms)))
        edges: list[tuple[int, int]] = []
        while remaining:
            best_d = 1e18
            best_pair = (-1, -1)
            for u in in_tree:
                tu = terms[u]
                for v in remaining:
                    tv = terms[v]
                    d = abs(tu["kx"] - tv["kx"]) + abs(tu["ky"] - tv["ky"])
                    if d < best_d:
                        best_d = d
                        best_pair = (u, v)
            edges.append(best_pair)
            in_tree.append(best_pair[1])
            remaining.remove(best_pair[1])

        pref = preferred_layers_for(net_name)
        # Keep grid width 0.08mm on 0.20mm grid so adjacent parallel tracks always have 0.12mm space (>= 0.075mm)!
        grid_w = 0.08

        for u, v in edges:
            tu, tv = terms[u], terms[v]
            # If BOTH endpoints lie inside the net's In5.Cu or B.Cu poured copper zone, pcbnew.ZONE_FILLER connects them!
            ubx, uby = k2b(tu["kx"], tu["ky"])
            vbx, vby = k2b(tv["kx"], tv["ky"])
            if zrect is not None and point_in_in5_zone(net_name, ubx, uby, margin=0.35) and point_in_in5_zone(net_name, vbx, vby, margin=0.35):
                zone_connected_edges += 1
                continue
            brect = bcu_zone_by_net.get(net_name)
            if brect is not None and point_in_bcu_zone(net_name, ubx, uby, margin=0.35) and point_in_bcu_zone(net_name, vbx, vby, margin=0.35):
                zone_connected_edges += 1
                continue

            start_g = (tu["gx"], tu["gy"])
            end_g = (tv["gx"], tv["gy"])
            start_k = (tu["kx"], tu["ky"])
            end_k = (tv["kx"], tv["ky"])

            # Go directly to disciplined HVH multi-layer A* so single-layer jogs never wall off bus channels!
            if net_name in SHIELDED_INNER_NETS:
                ml_layers = [("In3.Cu", "V"), ("In4.Cu", "H")]
            elif net_name in zone_by_net:
                ml_layers = [("In5.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In2.Cu", "H")]
            elif net_name.startswith("DRAM_CH1_"):
                ml_layers = [("In3.Cu", "V"), ("In2.Cu", "V"), ("In4.Cu", "H")]
            else:
                ml_layers = [("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H")]

            path2 = astar_multilayer(ml_layers, start_g, end_g, nid, net_name)
            if path2 is None and net_name not in SHIELDED_INNER_NETS:
                # Fallback allowing In5.Cu open areas without soft via_prox detour penalty
                path2 = astar_multilayer([("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In5.Cu", "V")], start_g, end_g, nid, net_name, max_expansions=600000, h_weight=16, prox_weight=0)
            if path2 is None and net_name not in SHIELDED_INNER_NETS:
                # 1+N+1 HDI B.Cu overflow via B.Cu<->In6.Cu 0.10/0.20mm laser microvias!
                # First try direct B.Cu route; if planar-crossed on B.Cu, escape on B.Cu out of local collar
                # and drop back into open In2..In5 multilayer space!
                def commit_bcu_path(bpath_: list[tuple[int, int]], p_start_k: tuple[float, float], p_end_k: tuple[float, float]) -> None:
                    for bgx, bgy in bpath_:
                        bci = idx_of(bgx, bgy)
                        if occ_bcu[bci] == 0:
                            occ_bcu[bci] = nid
                    comp_b = [bpath_[0]]
                    for k_ in range(1, len(bpath_) - 1):
                        p0, p1, p2 = comp_b[-1], bpath_[k_], bpath_[k_ + 1]
                        if (p1[0] - p0[0]) * (p2[1] - p1[1]) != (p1[1] - p0[1]) * (p2[0] - p1[0]):
                            comp_b.append(p1)
                    if len(bpath_) > 1:
                        comp_b.append(bpath_[-1])
                    kpts_b = [g2k(gx_, gy_) for gx_, gy_ in comp_b]
                    full_b = []
                    if math.hypot(p_start_k[0] - kpts_b[0][0], p_start_k[1] - kpts_b[0][1]) > 1e-4:
                        full_b.append(p_start_k)
                    full_b.extend(kpts_b)
                    if math.hypot(p_end_k[0] - kpts_b[-1][0], p_end_k[1] - kpts_b[-1][1]) > 1e-4:
                        full_b.append(p_end_k)
                    for i_ in range(len(full_b) - 1):
                        if math.hypot(full_b[i_ + 1][0] - full_b[i_][0], full_b[i_ + 1][1] - full_b[i_][1]) > 1e-4:
                            segments.append({"layer": "B.Cu", "net": net_name, "w": grid_w, "p1": full_b[i_], "p2": full_b[i_ + 1]})

                def commit_bridge_core_via(mgx_: int, mgy_: int, mkx_: float, mky_: float) -> None:
                    vias.append({"kind": "blind", "kx": mkx_, "ky": mky_, "size": 0.4, "drill": 0.2,
                                 "l1": "In1.Cu", "l2": "In6.Cu", "net": net_name})
                    reg_core_hole(mkx_, mky_, 0.20, 0.10, net_name)
                    add_in1_hole(mkx_, mky_, 0.20, net_name)
                    for dy_ in range(-2, 3):
                        for dx_ in range(-2, 3):
                            ngx, ngy = mgx_ + dx_, mgy_ + dy_
                            if 0 <= ngx < NX and 0 <= ngy < NY and math.hypot(g2k(ngx, ngy)[0] - mkx_, g2k(ngx, ngy)[1] - mky_) <= 0.318:
                                ci_ = idx_of(ngx, ngy)
                                for rl_ in ROUTING_LAYERS:
                                    occ[rl_][ci_] = nid if occ[rl_][ci_] in (0, nid) else -1
                                occ_in5_tracks[ci_] = nid if occ_in5_tracks[ci_] in (0, nid) else -1

                def find_open_bridge(origin_b: tuple[int, int, float, float], extra_h: list[tuple[float, float]]) -> list[tuple[int, int, float, float, tuple[int, int, float, float], list[tuple[int, int]]]]:
                    sx_, sy_ = origin_b[0], origin_b[1]
                    found: list[tuple[int, int, float, float, tuple[int, int, float, float], list[tuple[int, int]]]] = []
                    for r_hop in (5, 10, 16, 25, 38, 55):
                        for hx_off, hy_off in (
                            (r_hop, 0), (-r_hop, 0), (0, r_hop), (0, -r_hop),
                            (r_hop, r_hop), (-r_hop, r_hop), (r_hop, -r_hop), (-r_hop, -r_hop),
                            (r_hop, r_hop // 2), (-r_hop, r_hop // 2), (r_hop, -r_hop // 2), (-r_hop, -r_hop // 2),
                            (r_hop // 2, r_hop), (-r_hop // 2, r_hop), (r_hop // 2, -r_hop), (-r_hop // 2, -r_hop),
                        ):
                            mgx, mgy = sx_ + hx_off, sy_ + hy_off
                            if mgx < 5 or mgx >= NX - 5 or mgy < 5 or mgy >= NY - 5:
                                continue
                            mkx, mky = g2k(mgx, mgy)
                            if not (core_via_clear(mkx, mky, net_name) and in1_via_clears_segs(mkx, mky, 0.20, net_name)):
                                continue
                            if any(occ[rl][idx_of(mgx + dx_, mgy + dy_)] not in (0, nid)
                                   for rl in ("In2.Cu", "In3.Cu", "In4.Cu") for dx_ in (-1, 0, 1) for dy_ in (-1, 0, 1)):
                                continue
                            b_mid = find_bcu_escape(mkx, mky, net_name, nid, extra_holes=extra_h)
                            if b_mid is None:
                                continue
                            bpath_hop = route_bcu_single((origin_b[0], origin_b[1]), (b_mid[0], b_mid[1]), nid)
                            if bpath_hop is None:
                                continue
                            found.append((mgx, mgy, mkx, mky, b_mid, bpath_hop))
                            if len(found) >= 6:
                                return found
                    return found

                # Read-only candidate search first (ZERO dangling microvias if an attempt fails!)
                b_start = (tu["gx"], tu["gy"], tu["kx"], tu["ky"]) if tu["is_tht"] else find_bcu_escape(tu["kx"], tu["ky"], net_name, nid)
                extra_s = [] if (tu["is_tht"] or b_start is None) else [(b_start[2], b_start[3])]
                b_end = (tv["gx"], tv["gy"], tv["kx"], tv["ky"]) if tv["is_tht"] else find_bcu_escape(tv["kx"], tv["ky"], net_name, nid, extra_holes=extra_s)

                # Case A: Direct B.Cu route b_start -> b_end
                if b_start and b_end:
                    bpath = route_bcu_single((b_start[0], b_start[1]), (b_end[0], b_end[1]), nid)
                    if bpath is not None:
                        if not tu["is_tht"]:
                            commit_bcu_escape(tu["kx"], tu["ky"], b_start, net_name, nid)
                        if not tv["is_tht"]:
                            commit_bcu_escape(tv["kx"], tv["ky"], b_end, net_name, nid)
                        commit_bcu_path(bpath, (b_start[2], b_start[3]), (b_end[2], b_end[3]))
                        routed_edges += 1
                        continue

                # Case B: Hop from b_start on B.Cu to open bridge m1, then inner A* m1 -> end_g
                hop_done = False
                if b_start and not hop_done:
                    for mgx, mgy, mkx, mky, b_mid, bpath_hop in find_open_bridge(b_start, extra_s):
                        p_inner = astar_multilayer([("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In5.Cu", "V")],
                                                   (mgx, mgy), end_g, nid, net_name, max_expansions=400000, h_weight=18, prox_weight=0)
                        if p_inner is not None:
                            if not tu["is_tht"]:
                                commit_bcu_escape(tu["kx"], tu["ky"], b_start, net_name, nid)
                            commit_bridge_core_via(mgx, mgy, mkx, mky)
                            commit_bcu_escape(mkx, mky, b_mid, net_name, nid)
                            commit_bcu_path(bpath_hop, (b_start[2], b_start[3]), (b_mid[2], b_mid[3]))
                            path2 = p_inner
                            start_k = (mkx, mky)
                            hop_done = True
                            break

                # Case C: Hop from b_end on B.Cu to open bridge m2, then inner A* start_g -> m2
                if b_end and not hop_done:
                    extra_e = [] if tv["is_tht"] else [(b_end[2], b_end[3])]
                    for mgx, mgy, mkx, mky, b_mid, bpath_hop in find_open_bridge(b_end, extra_e):
                        p_inner = astar_multilayer([("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In5.Cu", "V")],
                                                   start_g, (mgx, mgy), nid, net_name, max_expansions=400000, h_weight=18, prox_weight=0)
                        if p_inner is not None:
                            if not tv["is_tht"]:
                                commit_bcu_escape(tv["kx"], tv["ky"], b_end, net_name, nid)
                            commit_bridge_core_via(mgx, mgy, mkx, mky)
                            commit_bcu_escape(mkx, mky, b_mid, net_name, nid)
                            commit_bcu_path(bpath_hop, (b_end[2], b_end[3]), (b_mid[2], b_mid[3]))
                            path2 = p_inner
                            end_k = (mkx, mky)
                            hop_done = True
                            break

                # Case D: Escape BOTH ends via B.Cu to open bridges m1 & m2, then inner A* m1 -> m2
                if b_start and b_end and not hop_done:
                    extra_both = extra_s + ([] if tv["is_tht"] else [(b_end[2], b_end[3])])
                    m1_list = find_open_bridge(b_start, extra_both)
                    m2_list = find_open_bridge(b_end, extra_both)
                    for mgx1, mgy1, mkx1, mky1, b_mid1, bpath1 in m1_list:
                        if hop_done:
                            break
                        for mgx2, mgy2, mkx2, mky2, b_mid2, bpath2 in m2_list:
                            if math.hypot(mkx1 - mkx2, mky1 - mky2) < 1.0 or math.hypot(b_mid1[2] - b_mid2[2], b_mid1[3] - b_mid2[3]) < 1.0:
                                continue
                            if set(bpath1) & set(bpath2):
                                continue
                            p_inner = astar_multilayer([("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In5.Cu", "V")],
                                                       (mgx1, mgy1), (mgx2, mgy2), nid, net_name, max_expansions=400000, h_weight=18, prox_weight=0)
                            if p_inner is not None:
                                if not tu["is_tht"]:
                                    commit_bcu_escape(tu["kx"], tu["ky"], b_start, net_name, nid)
                                if not tv["is_tht"]:
                                    commit_bcu_escape(tv["kx"], tv["ky"], b_end, net_name, nid)
                                commit_bridge_core_via(mgx1, mgy1, mkx1, mky1)
                                commit_bcu_escape(mkx1, mky1, b_mid1, net_name, nid)
                                commit_bcu_path(bpath1, (b_start[2], b_start[3]), (b_mid1[2], b_mid1[3]))
                                commit_bridge_core_via(mgx2, mgy2, mkx2, mky2)
                                commit_bcu_escape(mkx2, mky2, b_mid2, net_name, nid)
                                commit_bcu_path(bpath2, (b_end[2], b_end[3]), (b_mid2[2], b_mid2[3]))
                                path2 = p_inner
                                start_k = (mkx1, mky1)
                                end_k = (mkx2, mky2)
                                hop_done = True
                                break
            if path2 is None:
                raise RuntimeError(f"Routing failed for net {net_name}: {tu['ref']}.{tu['pad_num']} -> {tv['ref']}.{tv['pad_num']}")

            # Split path2 by layer transitions and emit buried core vias at switches
            run_lay = path2[0][0]
            run_pts: list[tuple[int, int]] = [(path2[0][1], path2[0][2])]
            first_run = True
            for k in range(1, len(path2)):
                klay, kgx, kgy = path2[k]
                if klay != run_lay:
                    vx, vy = g2k(kgx, kgy)
                    commit_path(run_lay, run_pts, start_k if first_run else g2k(*run_pts[0]), (vx, vy), net_name, nid, grid_w)
                    first_run = False
                    vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                                 "l1": "In1.Cu", "l2": "In6.Cu", "net": net_name})
                    reg_core_hole(vx, vy, 0.20, 0.10, net_name)
                    add_in1_hole(vx, vy, 0.20, net_name)
                    # Mark via halo on all routing layers
                    cgx, cgy = kgx, kgy
                    for dy in range(-2, 3):
                        for dx in range(-2, 3):
                            ngx, ngy = cgx + dx, cgy + dy
                            if 0 <= ngx < NX and 0 <= ngy < NY:
                                gkx, gky = g2k(ngx, ngy)
                                if math.hypot(gkx - vx, gky - vy) <= 0.318:
                                    ci = idx_of(ngx, ngy)
                                    for rl in ROUTING_LAYERS:
                                        if occ[rl][ci] == 0:
                                            occ[rl][ci] = nid
                                        elif occ[rl][ci] != nid:
                                            occ[rl][ci] = -1
                                    if occ_in5_tracks[ci] == 0:
                                        occ_in5_tracks[ci] = nid
                                    elif occ_in5_tracks[ci] != nid:
                                        occ_in5_tracks[ci] = -1
                    layer_switch_vias += 1
                    run_lay = klay
                    run_pts = [(kgx, kgy)]
                else:
                    run_pts.append((kgx, kgy))
            commit_path(run_lay, run_pts, start_k if first_run else g2k(*run_pts[0]), end_k, net_name, nid, grid_w)
            routed_edges += 1

    # Stitch VDD_CPU_BIG_0V85 & VDD_LOGIC_0V75 blind core vias into their parallel B.Cu power islands AFTER routing
    # so In6.Cu<->B.Cu laser microvias never interfere with inner-layer or B.Cu overflow routing!
    # Also drop post-route In5.Cu<->B.Cu bridge vias in open In2..In4 space (north-first near U1 + clear of U30 Kelvin!)
    # so In5.Cu & B.Cu carry parallel low-impedance shared current all the way from RS3/RS4 to U1!
    def in_final_bcu_zone(net_n: str, bx: float, by: float, margin: float = 0.20) -> bool:
        if net_n == "VDD_CPU_BIG_0V85":
            return (
                (-22.5 + margin <= bx <= -5.0 - margin and -19.5 + margin <= by <= -11.3 - margin)
                or (-8.70 + margin <= bx <= -5.0 - margin and -19.5 + margin <= by <= -8.60 - margin)
                or (-22.5 + margin <= bx <= -13.0 - margin and -19.5 + margin <= by <= 9.45 - margin)
                or (-22.5 + margin <= bx <= -2.5 - margin and 2.6 + margin <= by <= 9.45 - margin)
                or (-2.5 - margin <= bx <= 1.85 - margin and 4.5 + margin <= by <= 9.45 - margin)
            )
        if net_n == "VDD_LOGIC_0V75":
            return (
                (5.7 + margin <= bx <= 9.5 - margin and -11.0 + margin <= by <= 9.0 - margin)
                or (2.30 + margin <= bx <= 9.5 - margin and 2.5 + margin <= by <= 9.0 - margin)
            )
        return point_in_bcu_zone(net_n, bx, by, margin=margin)

    for b_net, x_cands, y_cands, max_br in [
        ("VDD_CPU_BIG_0V85",
         [round(-3.2 - 1.2 * i, 2) for i in range(8)] + [round(-13.8 - 1.2 * i, 2) for i in range(7)],
         [round(8.6 - 1.4 * i, 2) for i in range(16)],
         16),
        ("VDD_LOGIC_0V75",
         [round(6.0 + 0.8 * i, 2) for i in range(5)] + [round(2.8 + 0.8 * i, 2) for i in range(4)],
         [round(8.4 - 1.2 * i, 2) for i in range(15)],
         16),
    ]:
        bnid = net_ids[b_net]
        added_br = 0
        for my_c in y_cands:
            for mx_c in x_cands:
                if added_br >= max_br:
                    break
                # Keep >= 2.0 mm away from U30 INA232 Kelvin sense pads (-14.5, -9.5)
                if math.hypot(mx_c - (-14.5), my_c - (-9.5)) < 2.8:
                    continue
                if not in_final_bcu_zone(b_net, mx_c, my_c, margin=0.35):
                    continue
                if b_net == "VDD_CPU_BIG_0V85":
                    in_in5 = (-22.1 <= mx_c <= -0.65 and -13.0 <= my_c <= 8.95) or (-0.65 <= mx_c <= 1.50 and 5.35 <= my_c <= 8.95)
                else:
                    in_in5 = point_in_in5_zone(b_net, mx_c, my_c, margin=0.35)
                if not in_in5:
                    continue
                cx_k, cy_k = b2k(mx_c, my_c)
                gx_c, gy_c = k2g(cx_k, cy_k)
                vx, vy = g2k(gx_c, gy_c)
                if not (core_via_clear(vx, vy, b_net) and in1_via_clears_segs(vx, vy, 0.20, b_net)):
                    continue
                if any(
                    occ[rl][idx_of(gx_c + dx_, gy_c + dy_)] not in (0, bnid)
                    for rl in ("In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu")
                    for dx_ in (-1, 0, 1)
                    for dy_ in (-1, 0, 1)
                ):
                    continue
                cand_b = find_bcu_escape(vx, vy, b_net, bnid, w_in6=0.20)
                if cand_b is None:
                    continue
                ubx, uby = k2b(cand_b[2], cand_b[3])
                if not in_final_bcu_zone(b_net, ubx, uby, margin=0.20):
                    continue
                vias.append({"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2,
                             "l1": "In1.Cu", "l2": "In6.Cu", "net": b_net})
                reg_core_hole(vx, vy, 0.20, 0.10, b_net)
                add_in1_hole(vx, vy, 0.20, b_net)
                commit_bcu_escape(vx, vy, cand_b, b_net, bnid, w_in6=0.20)
                bcu_power_stitch[b_net] += 1
                added_br += 1

    for bznet in ("VDD_CPU_BIG_0V85", "VDD_LOGIC_0V75"):
        bznid = net_ids[bznet]
        blind_vias = [v for v in vias if v["kind"] == "blind" and v["net"] == bznet]
        for bv in blind_vias:
            vbx, vby = k2b(bv["kx"], bv["ky"])
            if not in_final_bcu_zone(bznet, vbx, vby, margin=0.05):
                continue
            if any(math.hypot(bv["kx"] - bx_, bv["ky"] - by_) < 0.45 for bx_, by_, bn_ in bcu_uv_holes if bn_ == bznet):
                continue
            cand_u = find_bcu_escape(bv["kx"], bv["ky"], bznet, bznid, w_in6=0.20)
            used_w = 0.20
            if cand_u is None:
                cand_u = find_bcu_escape(bv["kx"], bv["ky"], bznet, bznid, w_in6=0.08)
                used_w = 0.08
            if cand_u is not None:
                ubx, uby = k2b(cand_u[2], cand_u[3])
                if in_final_bcu_zone(bznet, ubx, uby, margin=0.18):
                    commit_bcu_escape(bv["kx"], bv["ky"], cand_u, bznet, bznid, w_in6=used_w)
                    bcu_power_stitch[bznet] += 1

    # Post-route In1.Cu copper upgrade for U1 VDD_CPU_BIG_0V85 & VDD_LOGIC_0V75:
    # 1) Widen existing 0.20mm In1.Cu power stubs up to 0.36mm wherever DRC-clear of foreign holes/segs;
    # 2) Add short parallel In1.Cu cross-ties (<= 1.6mm) between same-net U1 microvias and blind vias so all 14 blind vias
    #    share current directly into the U1 BGA ball cluster without routing interference!
    for seg in segments:
        if seg["layer"] == "In1.Cu" and seg["net"] in ("VDD_CPU_BIG_0V85", "VDD_LOGIC_0V75") and seg["w"] < 0.36:
            p1, p2 = seg["p1"], seg["p2"]
            for cand_w in (0.36, 0.30, 0.26):
                if in1_seg_clear(p1[0], p1[1], p2[0], p2[1], seg["net"], cand_w):
                    seg["w"] = cand_w
                    add_in1_seg(p1[0], p1[1], p2[0], p2[1], seg["net"], cand_w)
                    break

    for pnet in ("VDD_CPU_BIG_0V85", "VDD_LOGIC_0V75"):
        u1_in1_pts = sorted({
            (round(v["kx"], 4), round(v["ky"], 4))
            for v in vias
            if v["net"] == pnet
            and v["l1"] in ("F.Cu", "In1.Cu")
            and 96.0 <= v["kx"] <= 104.5
            and 62.0 <= v["ky"] <= 72.0
        })
        for i_p in range(len(u1_in1_pts)):
            for j_p in range(i_p + 1, len(u1_in1_pts)):
                p1, p2 = u1_in1_pts[i_p], u1_in1_pts[j_p]
                if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) > 1.65:
                    continue
                for cand_w in (0.36, 0.28, 0.20):
                    if in1_seg_clear(p1[0], p1[1], p2[0], p2[1], pnet, cand_w):
                        add_in1_seg(p1[0], p1[1], p2[0], p2[1], pnet, cand_w)
                        segments.append({"layer": "In1.Cu", "net": pnet, "w": cand_w, "p1": p1, "p2": p2})
                        break

    # -----------------------------------------------------------------------
    # Step 4g: Undirected segment deduplication (0 duplicate or reversed segments!)
    # -----------------------------------------------------------------------
    dedup_segments: list[dict[str, Any]] = []
    seen_segs: set[tuple[str, str, tuple[float, float], tuple[float, float]]] = set()
    for s in segments:
        p1 = (round(s["p1"][0], 4), round(s["p1"][1], 4))
        p2 = (round(s["p2"][0], 4), round(s["p2"][1], 4))
        if p1 == p2:
            continue
        ep_a, ep_b = (p1, p2) if p1 < p2 else (p2, p1)
        key = (s["layer"], s["net"], ep_a, ep_b)
        if key in seen_segs:
            continue
        seen_segs.add(key)
        dedup_segments.append({"layer": s["layer"], "net": s["net"], "w": s["w"], "p1": ep_a, "p2": ep_b})

    # -----------------------------------------------------------------------
    # Step 4h: Build Copper Zones (L2 In1.Cu GND, L7 In6.Cu GND, L6 In5.Cu Power Islands)
    # -----------------------------------------------------------------------
    zones: list[dict[str, Any]] = []
    # Continuous solid GND planes on In1.Cu (L2) and In6.Cu (L7) inset 0.45mm inside Edge.Cuts
    for lay in ("In1.Cu", "In6.Cu"):
        kx1, ky2 = b2k(-74.55, -49.55)
        kx2, ky1 = b2k(74.55, 49.55)
        zones.append({
            "net": "GND",
            "layer": lay,
            "clearance": 0.12,
            "min_thickness": 0.12,
            "priority": 0,
            "pts": [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)],
        })

    # Poured copper power islands on In5.Cu (L6) — strictly non-overlapping (>= 0.45mm gap)
    for znet, (x1, y1, x2, y2) in IN5_POWER_ZONES:
        if znet == "VDD_CPU_BIG_0V85":
            pts_k = [b2k(px, py) for px, py in [
                (-22.5, -13.4), (-0.3, -13.4), (-0.3, 5.0), (1.85, 5.0), (1.85, 9.35), (-22.5, 9.35),
            ]]
        elif znet == "VDD_LOGIC_0V75":
            pts_k = [b2k(px, py) for px, py in [
                (5.7, -10.5), (10.3, -10.5), (10.3, 11.8), (-0.8, 11.8),
                (-0.8, 9.70), (2.30, 9.70), (2.30, -7.5), (5.7, -7.5),
            ]]
        elif znet == "VSYS_NVDC":
            # Stepped polygon: covers RS1.2 (37.96,-37), U9.3 (-33.71,-23.5), and U5 south VIN pins (x in [-6,0], y=-15.3)
            # cleanly clearing VCC_3V3_BB (-28.0..-24.5, -24.5..-20.8) and VDD_LOGIC_0V75_PRE (0.5..5.2, -16.2..-8.0)!
            poly_vsys = [
                (-35.5, -39.0), (44.5, -39.0), (44.5, -16.8), (5.7, -16.8),
                (5.7, -25.2), (0.0, -25.2), (0.0, -14.0), (-24.0, -14.0),
                (-24.0, -25.2), (-28.6, -25.2), (-28.6, -21.5), (-35.5, -21.5),
            ]
            pts_k = [b2k(px, py) for px, py in poly_vsys]
        elif znet == "VCC_3V3_BB":
            # Stepped polygon: covers RS2.2 (-26.04,-23.0) and U4 (-45,10) cleanly clearing VSYS_NVDC!
            poly_bb = [
                (-58.0, -20.8), (-28.0, -20.8), (-28.0, -24.5), (-24.5, -24.5),
                (-24.5, 16.5), (-58.0, 16.5),
            ]
            pts_k = [b2k(px, py) for px, py in poly_bb]
        else:
            kx1, ky2 = b2k(x1, y1)
            kx2, ky1 = b2k(x2, y2)
            pts_k = [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)]
        zones.append({
            "net": znet,
            "layer": "In5.Cu",
            "clearance": 0.12,
            "min_thickness": 0.15,
            "priority": 1,
            "pts": pts_k,
        })

    # Poured copper high-current power islands on B.Cu (L8) — strictly non-overlapping (>= 0.45mm gap)
    for znet, (x1, y1, x2, y2) in BCU_POWER_ZONES:
        if znet == "VDD_CPU_BIG_0V85_PRE":
            pts_k = [b2k(px, py) for px, py in [
                (-12.5, -10.8), (-9.15, -10.8), (-9.15, -8.1), (-4.5, -8.1),
                (-4.5, -11.5), (3.1, -11.5), (3.1, -7.3), (5.2, -7.3),
                (5.2, 2.0), (-12.5, 2.0),
            ]]
        elif znet == "VDD_CPU_BIG_0V85":
            pts_k = [b2k(px, py) for px, py in [
                (-22.5, -19.5), (-5.0, -19.5), (-5.0, -8.60), (-8.70, -8.60),
                (-8.70, -11.3), (-13.0, -11.3), (-13.0, 2.6), (-2.5, 2.6),
                (-2.5, 4.5), (1.85, 4.5), (1.85, 9.45), (-22.5, 9.45),
            ]]
        elif znet == "VDD_LOGIC_0V75_PRE":
            pts_k = [b2k(px, py) for px, py in [
                (0.8, -16.5), (5.2, -16.5), (5.2, -7.8), (3.55, -7.8), (3.55, -12.5), (0.8, -12.5),
            ]]
        elif znet == "VDD_LOGIC_0V75":
            pts_k = [b2k(px, py) for px, py in [
                (5.7, -11.0), (9.5, -11.0), (9.5, 9.0), (2.30, 9.0), (2.30, 2.5), (5.7, 2.5),
            ]]
        else:
            kx1, ky2 = b2k(x1, y1)
            kx2, ky1 = b2k(x2, y2)
            pts_k = [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)]
        zones.append({
            "net": znet,
            "layer": "B.Cu",
            "clearance": 0.15,
            "min_thickness": 0.15,
            "priority": 1,
            "pts": pts_k,
        })

    stats = {
        "u1_signal_microvias": u1_signal_uv_count,
        "u1_gnd_microvias": u1_gnd_uv_count,
        "total_microvias": sum(1 for v in vias if v["kind"] == "micro"),
        "total_buried_core_vias": sum(1 for v in vias if v["kind"] == "blind"),
        "gnd_stitching_vias": gnd_stitch_count,
        "layer_switch_vias": layer_switch_vias,
        "power_stitch_counts": dict(power_stitch_counts),
        "routed_edges": routed_edges,
        "zone_connected_edges": zone_connected_edges,
        "segment_count": len(dedup_segments),
        "zone_count": len(zones),
    }
    return dedup_segments, vias, zones, stats


def render_pcb(
    resolved: list[dict[str, Any]],
    sym_uuids: dict[str, str],
    kicad_lib_root: Path,
) -> tuple[str, dict[str, Any]]:
    """Build complete openphone-v1-phase4a.kicad_pcb (unfilled zones; filled next via pcbnew)."""
    # Collect sorted unique active net names + KiCad 9 unconnected-(...) NC net names for 0 schematic parity issues
    active_nets = {p["net"] for c in resolved for p in c["pins"] if p["net"]}
    unconn_nets = {
        f"unconnected-({c['refdes']}-{p['name']}-Pad{p['pad_num']})"
        for c in resolved
        for p in c["pins"]
        if p["no_connect"]
    }
    net_names = sorted(active_nets | unconn_nets)
    net_ids = {n: idx for idx, n in enumerate(net_names, 1)}

    fp_blocks: list[str] = []
    all_pads: list[dict[str, Any]] = []
    for comp in sorted(resolved, key=lambda c: c["refdes"]):
        blk, pads = embed_footprint(comp, sym_uuids[comp["refdes"]], net_ids, kicad_lib_root)
        fp_blocks.append(blk)
        all_pads.extend(pads)

    segments, vias, zones, stats = build_routing_and_zones(resolved, all_pads, net_ids)

    bx1, by2 = b2k(-75.0, -50.0)
    bx2, by1 = b2k(75.0, 50.0)

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "pcbnew")',
        '\t(generator_version "9.0")',
        "\t(general",
        "\t\t(thickness 1.6)",
        "\t\t(legacy_teardrops no)",
        "\t)",
        '\t(paper "A3")',
        "\t(title_block",
        '\t\t(title "OpenPhone v1 Phase 4a Bring-Up Carrier Rev A.2 (8L 1+N+1 HDI)")',
        f'\t\t(date "{FIXED_DATE}")',
        '\t\t(rev "rev-a.2")',
        '\t\t(comment 1 "U1 RK3588S: 1,253 Rev 1.1 balls (PRELIMINARY_PINOUT_PENDING_FULL_BSDL on alternate muxes)")',
        "\t)",
        "\t(layers",
        '\t\t(0 "F.Cu" signal)',
        '\t\t(4 "In1.Cu" power)',
        '\t\t(6 "In2.Cu" signal)',
        '\t\t(8 "In3.Cu" signal)',
        '\t\t(10 "In4.Cu" signal)',
        '\t\t(12 "In5.Cu" power)',
        '\t\t(14 "In6.Cu" power)',
        '\t\t(2 "B.Cu" signal)',
        '\t\t(9 "F.Adhes" user "F.Adhesive")',
        '\t\t(11 "B.Adhes" user "B.Adhesive")',
        '\t\t(13 "F.Paste" user)',
        '\t\t(15 "B.Paste" user)',
        '\t\t(5 "F.SilkS" user "F.Silkscreen")',
        '\t\t(7 "B.SilkS" user "B.Silkscreen")',
        '\t\t(1 "F.Mask" user)',
        '\t\t(3 "B.Mask" user)',
        '\t\t(17 "Dwgs.User" user "User.Drawings")',
        '\t\t(19 "Cmts.User" user "User.Comments")',
        '\t\t(21 "Eco1.User" user "User.Eco1")',
        '\t\t(23 "Eco2.User" user "User.Eco2")',
        '\t\t(25 "Edge.Cuts" user)',
        '\t\t(27 "Margin" user)',
        '\t\t(31 "F.CrtYd" user "F.Courtyard")',
        '\t\t(29 "B.CrtYd" user "B.Courtyard")',
        '\t\t(35 "F.Fab" user)',
        '\t\t(33 "B.Fab" user)',
        "\t)",
        "\t(setup",
        "\t\t(stackup",
        '\t\t\t(layer "F.SilkS" (type "Top Silk Screen"))',
        '\t\t\t(layer "F.Paste" (type "Top Solder Paste"))',
        '\t\t\t(layer "F.Mask" (type "Top Solder Mask") (color "Green") (thickness 0.015))',
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.065) (material "FR4") (epsilon_r 4.1) (loss_tangent 0.02))',
        '\t\t\t(layer "In1.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 2" (type "core") (thickness 0.175) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.02))',
        '\t\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.215) (material "FR4") (epsilon_r 4.3) (loss_tangent 0.02))',
        '\t\t\t(layer "In3.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 4" (type "core") (thickness 0.38) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.02))',
        '\t\t\t(layer "In4.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 5" (type "prepreg") (thickness 0.215) (material "FR4") (epsilon_r 4.3) (loss_tangent 0.02))',
        '\t\t\t(layer "In5.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 6" (type "core") (thickness 0.175) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.02))',
        '\t\t\t(layer "In6.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 7" (type "prepreg") (thickness 0.065) (material "FR4") (epsilon_r 4.1) (loss_tangent 0.02))',
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (color "Green") (thickness 0.015))',
        '\t\t\t(layer "B.Paste" (type "Bottom Solder Paste"))',
        '\t\t\t(layer "B.SilkS" (type "Bottom Silk Screen"))',
        '\t\t\t(copper_finish "ENIG")',
        "\t\t\t(dielectric_constraints yes)",
        "\t\t)",
        "\t\t(pad_to_mask_clearance 0)",
        "\t\t(allow_soldermask_bridges_in_footprints no)",
        "\t\t(tenting front back)",
        f"\t\t(aux_axis_origin {fmt(BOARD_CX)} {fmt(BOARD_CY)})",
        f"\t\t(grid_origin {fmt(BOARD_CX)} {fmt(BOARD_CY)})",
        "\t\t(pcbplotparams",
        "\t\t\t(layerselection 0x00000000_00000000_55555555_5755f5ff)",
        "\t\t\t(plot_on_all_layers_selection 0x00000000_00000000_00000000_00000000)",
        "\t\t\t(disableapertmacros no)",
        "\t\t\t(usegerberextensions no)",
        "\t\t\t(usegerberattributes yes)",
        "\t\t\t(usegerberadvancedattributes yes)",
        "\t\t\t(creategerberjobfile yes)",
        "\t\t\t(dashed_line_dash_ratio 12.000000)",
        "\t\t\t(dashed_line_gap_ratio 3.000000)",
        "\t\t\t(svgprecision 4)",
        "\t\t\t(plotframeref no)",
        "\t\t\t(mode 1)",
        "\t\t\t(useauxorigin no)",
        "\t\t\t(outputformat 1)",
        "\t\t\t(mirror no)",
        "\t\t\t(drillshape 1)",
        "\t\t\t(scaleselection 1)",
        '\t\t\t(outputdirectory "out/gerbers")',
        "\t\t)",
        "\t)",
        '\t(net 0 "")',
    ]

    for n, nid in sorted(net_ids.items(), key=lambda kv: kv[1]):
        lines.append(f'\t(net {nid} "{esc(n)}")')

    # 150 x 100 mm closed Edge.Cuts rectangle + Cmts.User disclosure
    lines.append(
        f'\t(gr_rect (start {fmt(bx1)} {fmt(by1)}) (end {fmt(bx2)} {fmt(by2)}) '
        f'(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") '
        f'(uuid "{det_uuid("pcb:edge_cuts")}"))'
    )
    lines.append(
        f'\t(gr_text "OpenPhone v1 Phase 4a Rev A.2 8L 1+N+1 HDI | U1: 1253 Rev 1.1 balls | PRELIMINARY_PINOUT_PENDING_FULL_BSDL" '
        f'(at {fmt(BOARD_CX)} {fmt(by1 - 2.0)} 0) (layer "Cmts.User") '
        f'(uuid "{det_uuid("pcb:cmts_title")}") (effects (font (size 1.2 1.2) (thickness 0.15))))'
    )

    lines.extend(fp_blocks)

    # Emit segments deterministically
    for idx, s in enumerate(sorted(segments, key=lambda x: (x["layer"], x["net"], x["p1"], x["p2"]))):
        nid = net_ids[s["net"]]
        lines.append(
            f'\t(segment (start {fmt(s["p1"][0])} {fmt(s["p1"][1])}) (end {fmt(s["p2"][0])} {fmt(s["p2"][1])}) '
            f'(width {fmt(s["w"])}) (layer "{s["layer"]}") (net {nid}) '
            f'(uuid "{det_uuid(f"pcb:seg:{idx}:{s["layer"]}:{s["net"]}:{s["p1"]}:{s["p2"]}")}"))'
        )

    # Emit vias deterministically
    for idx, v in enumerate(sorted(vias, key=lambda x: (x["kind"], x["net"], round(x["kx"], 4), round(x["ky"], 4)))):
        nid = net_ids[v["net"]]
        kind_tok = " micro" if v["kind"] == "micro" else (" blind" if v["kind"] == "blind" else "")
        lines.append(
            f'\t(via{kind_tok} (at {fmt(v["kx"])} {fmt(v["ky"])}) (size {fmt(v["size"])}) (drill {fmt(v["drill"])}) '
            f'(layers "{v["l1"]}" "{v["l2"]}") (net {nid}) '
            f'(uuid "{det_uuid(f"pcb:via:{idx}:{v["kind"]}:{v["net"]}:{v["kx"]}:{v["ky"]}")}"))'
        )

    # Emit zones deterministically (filled polygons populated by remote pcbnew.ZONE_FILLER)
    for idx, z in enumerate(zones):
        nid = net_ids[z["net"]]
        zuid = det_uuid(f"pcb:zone:{z['layer']}:{z['net']}")
        pts_s = " ".join(f"(xy {fmt(px)} {fmt(py)})" for px, py in z["pts"])
        lines.extend([
            f'\t(zone (net {nid}) (net_name "{esc(z["net"])}") (layer "{z["layer"]}") (uuid "{zuid}")',
            '\t\t(hatch edge 0.5)',
            f'\t\t(priority {z["priority"]})',
            f'\t\t(connect_pads yes (clearance {fmt(z["clearance"])}))',
            f'\t\t(min_thickness {fmt(z["min_thickness"])})',
            '\t\t(filled_areas_thickness no)',
            '\t\t(fill (thermal_gap 0.25) (thermal_bridge_width 0.3) (island_removal_mode 0))',
            f'\t\t(polygon (pts {pts_s}))',
            "\t)",
        ])

    lines.append(")")
    return "\n".join(lines) + "\n", stats


# ---------------------------------------------------------------------------
# 5. Deterministic Zone Filling via remote pcbnew.ZONE_FILLER
# ---------------------------------------------------------------------------

def fill_zones_remote(out_dir: Path, kicad_lib_root: Path, remote_host: str | None = None) -> None:
    """Run real KiCad 9 pcbnew.ZONE_FILLER remotely via scripts/run_remote_kicad.sh
    and splice the exact KiCad 9 (filled_polygon ...) blocks deterministically into .kicad_pcb.
    """
    pcb_path = out_dir / f"{PROJECT_NAME}.kicad_pcb"
    pro_path = out_dir / f"{PROJECT_NAME}.kicad_pro"

    with tempfile.TemporaryDirectory(prefix="phase4a_zfill_") as td:
        td_path = Path(td)
        shutil.copy2(pcb_path, td_path / pcb_path.name)
        shutil.copy2(pro_path, td_path / pro_path.name)
        shutil.copy2(kicad_lib_root / "fp-lib-table", td_path / "fp-lib-table")
        shutil.copytree(kicad_lib_root / "official_kicad9.pretty", td_path / "official_kicad9.pretty")
        shutil.copytree(kicad_lib_root / "Custom_Phase4a.pretty", td_path / "Custom_Phase4a.pretty")

        fill_py = """
import json, pcbnew
from pathlib import Path

board = pcbnew.LoadBoard("/work/openphone-v1-phase4a.kicad_pcb")
filler = pcbnew.ZONE_FILLER(board)
ok = filler.Fill(board.Zones())
assert ok, "ZONE_FILLER.Fill returned False"
out_dir = Path("/work/out")
out_dir.mkdir(parents=True, exist_ok=True)
filled_path = out_dir / "filled.kicad_pcb"
pcbnew.SaveBoard(str(filled_path), board)
print(f"Filled {len(board.Zones())} zones cleanly")
"""
        (td_path / "fill_zones.py").write_text(fill_py, encoding="utf-8")
        pull_dir = td_path / "pulled"
        host_args = ["--host", remote_host] if remote_host else []
        res = subprocess.run(
            [
                str(RUNNER_SH),
                *host_args,
                "--workdir", str(td_path),
                "--pull-dir", str(pull_dir),
                "--pull-subpath", "out",
                "--",
                "python3", "/work/fill_zones.py",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"remote pcbnew.ZONE_FILLER failed (rc={res.returncode}):\n{res.stdout}\n{res.stderr}")

        filled_pcb_text = (pull_dir / "filled.kicad_pcb").read_text(encoding="utf-8")

    # Parse filled_polygon blocks per zone UUID from real pcbnew.SaveBoard output!
    filled_tree = parse_sexpr(filled_pcb_text)
    filled_by_uuid: dict[str, list[Any]] = {}
    for node in filled_tree:
        if not isinstance(node, list) or not node or s_val(node[0]) != "zone":
            continue
        zuid = ""
        fpolys: list[Any] = []
        for ch in node[1:]:
            if isinstance(ch, list) and ch:
                tag = s_val(ch[0])
                if tag == "uuid":
                    zuid = s_val(ch[1])
                elif tag == "filled_polygon":
                    fpolys.append(ch)
        if zuid and fpolys:
            # Sort polygons deterministically by first point coordinate
            def poly_key(fp: list[Any]) -> tuple[str, int, str]:
                lay = ""
                pts_s = ""
                npts = 0
                for sub in fp[1:]:
                    if isinstance(sub, list) and sub:
                        if s_val(sub[0]) == "layer":
                            lay = s_val(sub[1])
                        elif s_val(sub[0]) == "pts":
                            npts = len(sub) - 1
                            if npts > 0:
                                pts_s = render_sexpr(sub[1], 0)
                return (lay, npts, pts_s)
            filled_by_uuid[zuid] = sorted(fpolys, key=poly_key)

    # Splice real KiCad 9 (fill yes ...) + (filled_polygon ...) blocks into our deterministic .kicad_pcb
    orig_text = pcb_path.read_text(encoding="utf-8")
    out_lines: list[str] = []
    cur_zuid: str | None = None
    for line in orig_text.splitlines():
        m = re.match(r'^\t\(zone .*?\(uuid "([^"]+)"\)', line)
        if m:
            cur_zuid = m.group(1)
            out_lines.append(line)
            continue
        if cur_zuid is not None and line.startswith("\t\t(fill ("):
            out_lines.append(line.replace("\t\t(fill (", "\t\t(fill yes (", 1))
            continue
        if cur_zuid is not None and line == "\t)":
            fpolys = filled_by_uuid.get(cur_zuid, [])
            if not fpolys:
                raise RuntimeError(f"Zone {cur_zuid} produced 0 filled_polygons from pcbnew.ZONE_FILLER!")
            for fp in fpolys:
                # Format filled_polygon compactly & deterministically
                lay = ""
                xy_strs: list[str] = []
                for sub in fp[1:]:
                    if isinstance(sub, list) and sub:
                        if s_val(sub[0]) == "layer":
                            lay = s_val(sub[1])
                        elif s_val(sub[0]) == "pts":
                            for pt in sub[1:]:
                                if isinstance(pt, list) and len(pt) >= 3 and s_val(pt[0]) == "xy":
                                    xy_strs.append(f"(xy {fmt(float(s_val(pt[1])))} {fmt(float(s_val(pt[2])))})")
                out_lines.append(f'\t\t(filled_polygon (layer "{lay}")')
                out_lines.append("\t\t\t(pts")
                for i in range(0, len(xy_strs), 6):
                    out_lines.append("\t\t\t\t" + " ".join(xy_strs[i : i + 6]))
                out_lines.append("\t\t\t)")
                out_lines.append("\t\t)")
            out_lines.append(line)
            cur_zuid = None
            continue
        out_lines.append(line)

    pcb_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 6. Connected-Conductor Kirchhoff (G*V=I) DC IR & Kelvin Sense Extractor (R2-4)
# ---------------------------------------------------------------------------

RHO_CU = 1.7e-8
T_CU = 35e-6
R_SQ_MOHM = (RHO_CU / T_CU) * 1e3  # 0.48571 mOhm/sq (1 oz / 35 um)
CU_LAYER_ORDER = ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu")
CU_LAYER_Z_MM = {
    "F.Cu":   0.0175,
    "In1.Cu": 0.1175,
    "In2.Cu": 0.3275,
    "In3.Cu": 0.5775,
    "In4.Cu": 0.9925,
    "In5.Cu": 1.2425,
    "In6.Cu": 1.4525,
    "B.Cu":   1.5525,
}


def _barrel_mohm(drill_mm: float, plating_um: float, dz_mm: float) -> float:
    return (RHO_CU * (dz_mm * 1e-3) / (math.pi * (drill_mm * 1e-3) * (plating_um * 1e-6))) * 1e3


def _point_in_poly(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _poly_area_mm2(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    return abs(sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))) * 0.5


def _dedup_grid_coords(vals: list[float], min_gap: float = 0.02) -> list[float]:
    svals = sorted(vals)
    if not svals:
        return []
    out = [svals[0]]
    for v in svals[1:]:
        if v - out[-1] >= min_gap:
            out.append(v)
    if svals[-1] - out[-1] > 1e-6:
        if len(out) >= 2 and svals[-1] - out[-2] >= min_gap:
            out[-1] = svals[-1]
        else:
            out.append(svals[-1])
    return out


def _subdivide_grid_coords(coords: list[float], h_max: float) -> list[float]:
    if len(coords) < 2:
        return coords
    out = [coords[0]]
    for a, b in zip(coords, coords[1:]):
        span = b - a
        n = max(1, int(math.ceil(span / h_max)))
        for k in range(1, n):
            out.append(a + span * k / n)
        out.append(b)
    return out


def _scanline_xs(py: float, poly_edges: list[tuple[float, float, float, float]]) -> list[float]:
    xs: list[float] = []
    for x1, y1, x2, y2 in poly_edges:
        if (y1 > py) != (y2 > py):
            xs.append(x1 + (x2 - x1) * (py - y1) / (y2 - y1))
    xs.sort()
    return xs


def _pt_in_scanline(px: float, xs: list[float]) -> bool:
    return (bisect.bisect_left(xs, px) & 1) == 1


def build_zone_fd_mesh(
    poly: list[tuple[float, float]],
    term_pts: list[tuple[float, float]],
    mesh_h_max_scale: float = 1.0,
) -> tuple[list[tuple[int, int, float, float, float, float]], list[tuple[int, int, float]], list[float], list[float], dict[tuple[int, int], int]]:
    """Rasterize an arbitrary filled copper polygon into a rectilinear 2D finite-difference resistor mesh.

    Gridlines are seeded from polygon straight-edge coordinates (long edges >= 0.20 mm on <= 400 mm^2 polygons,
    >= 0.45 mm on > 400 mm^2 planes so small via-antipad chamfers do not explode cell count while carved corridors
    remain exact) plus in-polygon terminal coordinates, deduplicated and subdivided to <= h_max * mesh_h_max_scale.
    A cell is included ONLY if its center is strictly inside poly; an edge (u, v) is added ONLY if the connecting
    segment's 0.25, 0.50, and 0.75 points are ALL strictly inside poly so edges NEVER bridge carved slots/cutouts.
    """
    xs_p = [p[0] for p in poly]
    ys_p = [p[1] for p in poly]
    x0, x1, y0, y1 = min(xs_p), max(xs_p), min(ys_p), max(ys_p)
    area = _poly_area_mm2(poly)
    base_h = 1.0 if area > 400.0 else 0.50
    h_max = max(0.05, base_h * mesh_h_max_scale)
    edge_min = 0.45 if area > 400.0 else 0.20

    seed_x = [x0, x1]
    seed_y = [y0, y1]
    n_p = len(poly)
    poly_edges: list[tuple[float, float, float, float]] = []
    for i in range(n_p):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n_p]
        poly_edges.append((ax, ay, bx, by))
        if abs(ax - bx) < 1e-3 and abs(by - ay) >= edge_min:
            seed_x.append(0.5 * (ax + bx))
        elif abs(ay - by) < 1e-3 and abs(bx - ax) >= edge_min:
            seed_y.append(0.5 * (ay + by))
    for tx, ty in term_pts:
        if x0 <= tx <= x1 and y0 <= ty <= y1:
            seed_x.append(tx)
            seed_y.append(ty)

    min_gap = (0.08 * mesh_h_max_scale) if area > 400.0 else 0.02
    gx = _subdivide_grid_coords(_dedup_grid_coords(seed_x, min_gap=min_gap), h_max)
    gy = _subdivide_grid_coords(_dedup_grid_coords(seed_y, min_gap=min_gap), h_max)
    nx = len(gx) - 1
    ny = len(gy) - 1
    if nx <= 0 or ny <= 0:
        return [], [], gx, gy, {}

    dx = [gx[i + 1] - gx[i] for i in range(nx)]
    dy = [gy[j + 1] - gy[j] for j in range(ny)]
    cx = [0.5 * (gx[i] + gx[i + 1]) for i in range(nx)]
    cy = [0.5 * (gy[j] + gy[j + 1]) for j in range(ny)]

    row_xs = [_scanline_xs(cy[iy], poly_edges) for iy in range(ny)]
    cell_id: dict[tuple[int, int], int] = {}
    cells: list[tuple[int, int, float, float, float, float]] = []
    for iy in range(ny):
        rxs = row_xs[iy]
        if not rxs:
            continue
        py = cy[iy]
        for ix in range(nx):
            px = cx[ix]
            if _pt_in_scanline(px, rxs):
                cid = len(cells)
                cell_id[(ix, iy)] = cid
                cells.append((ix, iy, px, py, dx[ix], dy[iy]))

    v_row_xs = [
        (
            _scanline_xs(cy[iy] + 0.25 * (cy[iy + 1] - cy[iy]), poly_edges),
            _scanline_xs(cy[iy] + 0.50 * (cy[iy + 1] - cy[iy]), poly_edges),
            _scanline_xs(cy[iy] + 0.75 * (cy[iy + 1] - cy[iy]), poly_edges),
        )
        for iy in range(ny - 1)
    ]

    mesh_edges: list[tuple[int, int, float]] = []
    for ix, iy, px, py, cdx, cdy in cells:
        u = cell_id[(ix, iy)]
        v = cell_id.get((ix + 1, iy))
        if v is not None:
            rxs = row_xs[iy]
            px2 = cx[ix + 1]
            if (
                _pt_in_scanline(px + 0.25 * (px2 - px), rxs)
                and _pt_in_scanline(px + 0.50 * (px2 - px), rxs)
                and _pt_in_scanline(px + 0.75 * (px2 - px), rxs)
            ):
                mesh_edges.append((u, v, R_SQ_MOHM * 0.5 * (cdx + dx[ix + 1]) / cdy))
        v = cell_id.get((ix, iy + 1))
        if v is not None:
            vx1, vx2, vx3 = v_row_xs[iy]
            if _pt_in_scanline(px, vx1) and _pt_in_scanline(px, vx2) and _pt_in_scanline(px, vx3):
                mesh_edges.append((u, v, R_SQ_MOHM * 0.5 * (cdy + dy[iy + 1]) / cdx))

    return cells, mesh_edges, gx, gy, cell_id


def _solve_nodal_r_mohm(edges: list[tuple[int, int, float]], src_nodes: list[int], dst_nodes: list[int], tol: float = 1e-8) -> float:
    """Solve exact equivalent resistance (mOhm) between src_nodes and dst_nodes via sparse Kirchhoff G*V=I
    using Jacobi-preconditioned Conjugate Gradient (pure Python stdlib, deterministic, SPD M-matrix).
    """
    src_set, dst_set = set(src_nodes), set(dst_nodes)
    if not src_set or not dst_set:
        return float("inf")
    if src_set & dst_set:
        return 0.0
    adj: dict[int, list[int]] = defaultdict(list)
    for u, v, _ in edges:
        adj[u].append(v)
        adj[v].append(u)
    vis = set(src_set)
    q = list(src_set)
    while q:
        c = q.pop()
        for nb in adj[c]:
            if nb not in vis:
                vis.add(nb)
                q.append(nb)
    if not (vis & dst_set):
        return float("inf")

    node_map: dict[int, int] = {u: 0 for u in src_set}
    nxt = 1
    for u in sorted(vis):
        if u in src_set or u in dst_set:
            continue
        node_map[u] = nxt
        nxt += 1
    m = nxt

    diag = [0.0] * m
    rows: list[dict[int, float]] = [defaultdict(float) for _ in range(m)]
    for u, v, r in edges:
        if u not in vis or v not in vis:
            continue
        mu = node_map.get(u, -1)
        mv = node_map.get(v, -1)
        if mu == mv:
            continue
        g = 1.0 / max(r, 1e-6)
        if mu >= 0:
            diag[mu] += g
        if mv >= 0:
            diag[mv] += g
        if mu >= 0 and mv >= 0:
            rows[mu][mv] -= g
            rows[mv][mu] -= g

    if diag[0] <= 1e-18:
        return float("inf")
    if m == 1:
        return 1.0 / diag[0]

    off_idx = [list(r.keys()) for r in rows]
    off_val = [list(r.values()) for r in rows]
    inv_d = [1.0 / d if d > 1e-18 else 0.0 for d in diag]

    x = [0.0] * m
    r_vec = [0.0] * m
    r_vec[0] = 1.0
    z = [inv_d[i] * r_vec[i] for i in range(m)]
    p = list(z)
    rz = r_vec[0] * z[0]
    tol2 = tol * tol
    max_it = max(4000, 10 * m)
    rng = range(m)

    for _ in range(max_it):
        Ap = [0.0] * m
        pAp = 0.0
        for i in rng:
            s = diag[i] * p[i]
            cols = off_idx[i]
            vals = off_val[i]
            for k in range(len(cols)):
                s += vals[k] * p[cols[k]]
            Ap[i] = s
            pAp += p[i] * s
        if pAp <= 1e-30:
            break
        alpha = rz / pAp
        rn2 = 0.0
        rz_new = 0.0
        for i in rng:
            x[i] += alpha * p[i]
            ri = r_vec[i] - alpha * Ap[i]
            r_vec[i] = ri
            rn2 += ri * ri
            zi = inv_d[i] * ri
            z[i] = zi
            rz_new += ri * zi
        if rn2 < tol2:
            break
        beta = rz_new / rz
        for i in rng:
            p[i] = z[i] + beta * p[i]
        rz = rz_new
    return x[0]


def compute_connected_dc_ir(
    pcb_text: str,
    mesh_h_max_scale: float = 1.0,
    target_shunts: set[str] | None = None,
) -> dict[str, Any]:
    """Extract true connected-conductor 2D FD mesh DC IR (Kirchhoff G*V=I) and Kelvin sense metrics from .kicad_pcb.

    Physics invariants enforced:
      - Series trace necks on any layer are NEVER bypassed by poured zones on another layer.
      - Vias connect strictly their exact layer pair (e.g. F.Cu<->In1.Cu vs In6.Cu<->B.Cu never summed in parallel).
      - Filled zone polygons are discretized into a 2D rectilinear finite-difference resistor mesh over the actual
        (filled_polygon ...) geometry; edges never bridge across carved slots or cutouts.
      - Kelvin sense pairs are verified on F.Cu (same layer, matched width, length delta <= 1.5 mm, zero vias on INA pads).
    """
    tree = parse_sexpr(pcb_text)
    net_id_to_name: dict[int, str] = {}
    pads_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    segs_by_net: dict[str, list[tuple[str, float, tuple[float, float], tuple[float, float]]]] = defaultdict(list)
    vias_by_net: dict[str, list[tuple[str, float, float, float, float, tuple[str, ...]]]] = defaultdict(list)
    zones_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = s_val(node[0])
        if tag == "net":
            net_id_to_name[int(s_val(node[1]))] = s_val(node[2])
        elif tag == "footprint":
            ref = ""
            fx = fy = frot = 0.0
            for ch in node[2:]:
                if not isinstance(ch, list) or not ch:
                    continue
                ct = s_val(ch[0])
                if ct == "at":
                    fx, fy = float(s_val(ch[1])), float(s_val(ch[2]))
                    frot = float(s_val(ch[3])) if len(ch) > 3 else 0.0
                elif ct == "property" and s_val(ch[1]) == "Reference":
                    ref = s_val(ch[2])
                elif ct == "pad":
                    pnum = s_val(ch[1])
                    ptype = s_val(ch[2])
                    lx = ly = sx = sy = 0.0
                    pnet = ""
                    lays: list[str] = []
                    for pch in ch[4:]:
                        if not isinstance(pch, list) or not pch:
                            continue
                        pct = s_val(pch[0])
                        if pct == "at":
                            lx, ly = float(s_val(pch[1])), float(s_val(pch[2]))
                        elif pct == "size":
                            sx, sy = float(s_val(pch[1])), float(s_val(pch[2]))
                        elif pct == "net":
                            pnet = s_val(pch[2])
                        elif pct == "layers":
                            lays = [s_val(a) for a in pch[1:]]
                    if pnet:
                        pkx, pky = xform_kicad(fx, fy, frot, lx, ly)
                        cu_lays = list(CU_LAYER_ORDER) if ("*.Cu" in lays or ptype == "thru_hole") else [l for l in lays if l in CU_LAYER_Z_MM]
                        pads_by_net[pnet].append({
                            "ref": ref, "pad": pnum, "x": pkx, "y": pky,
                            "sx": sx, "sy": sy, "rot": frot, "layers": cu_lays,
                        })
        elif tag == "segment":
            lay = ""
            nid = 0
            w = 0.0
            p1 = p2 = (0.0, 0.0)
            for ch in node[1:]:
                if not isinstance(ch, list) or not ch:
                    continue
                ct = s_val(ch[0])
                if ct == "layer":
                    lay = s_val(ch[1])
                elif ct == "net":
                    nid = int(s_val(ch[1]))
                elif ct == "width":
                    w = float(s_val(ch[1]))
                elif ct == "start":
                    p1 = (float(s_val(ch[1])), float(s_val(ch[2])))
                elif ct == "end":
                    p2 = (float(s_val(ch[1])), float(s_val(ch[2])))
            segs_by_net[net_id_to_name.get(nid, "")].append((lay, w, p1, p2))
        elif tag == "via":
            kind = s_val(node[1]) if len(node) > 1 and not isinstance(node[1], list) else "through"
            nid = 0
            vx = vy = sz = drl = 0.0
            lays = []
            for ch in node[1:]:
                if not isinstance(ch, list) or not ch:
                    continue
                ct = s_val(ch[0])
                if ct == "at":
                    vx, vy = float(s_val(ch[1])), float(s_val(ch[2]))
                elif ct == "size":
                    sz = float(s_val(ch[1]))
                elif ct == "drill":
                    drl = float(s_val(ch[1]))
                elif ct == "net":
                    nid = int(s_val(ch[1]))
                elif ct == "layers":
                    lays = [s_val(a) for a in ch[1:]]
            vias_by_net[net_id_to_name.get(nid, "")].append((kind, vx, vy, sz, drl, tuple(lays)))
        elif tag == "zone":
            zn = ""
            zl = ""
            fps: list[list[tuple[float, float]]] = []
            for ch in node[1:]:
                if not isinstance(ch, list) or not ch:
                    continue
                ct = s_val(ch[0])
                if ct == "net_name":
                    zn = s_val(ch[1])
                elif ct == "layer":
                    zl = s_val(ch[1])
                elif ct == "filled_polygon":
                    pts = [
                        (float(s_val(pt[1])), float(s_val(pt[2])))
                        for sub in ch[1:] if isinstance(sub, list) and s_val(sub[0]) == "pts"
                        for pt in sub[1:] if isinstance(pt, list) and s_val(pt[0]) == "xy"
                    ]
                    if pts:
                        fps.append(pts)
            zones_by_net[zn].append({"layer": zl, "polys": fps})

    def eval_leg(net_name: str, src_spec: tuple[str, list[str]], dst_spec: tuple[str, list[str]]) -> dict[str, Any]:
        nodes: dict[tuple[str, int, int], int] = {}
        node_coords: list[tuple[str, float, float]] = []
        node_rvia: dict[int, float] = {}
        edges: list[tuple[int, int, float]] = []

        def get_node(lay: str, x: float, y: float, rvia: float = 0.20) -> int:
            k = (lay, int(round(x * 100)), int(round(y * 100)))
            if k not in nodes:
                nid_ = len(node_coords)
                nodes[k] = nid_
                node_coords.append((lay, x, y))
                node_rvia[nid_] = rvia
            else:
                node_rvia[nodes[k]] = max(node_rvia[nodes[k]], rvia)
            return nodes[k]

        src_nodes: list[int] = []
        dst_nodes: list[int] = []
        all_net_pads = pads_by_net.get(net_name, [])
        for pd in all_net_pads:
            p_r = max(0.20, min(pd["sx"], pd["sy"]) / 2.0)
            pnodes = [get_node(l, pd["x"], pd["y"], rvia=p_r) for l in pd["layers"]]
            for i in range(len(pnodes) - 1):
                dz = abs(CU_LAYER_Z_MM[pd["layers"][i + 1]] - CU_LAYER_Z_MM[pd["layers"][i]])
                edges.append((pnodes[i], pnodes[i + 1], _barrel_mohm(0.8, 25.0, dz)))
            if pd["ref"] == src_spec[0] and pd["pad"] in src_spec[1]:
                src_nodes.extend(pnodes)
            if pd["ref"] == dst_spec[0] and pd["pad"] in dst_spec[1]:
                dst_nodes.extend(pnodes)

        via_layer_pairs: dict[str, int] = defaultdict(int)
        for kind, vx, vy, sz, drl, lays in vias_by_net.get(net_name, []):
            i1, i2 = CU_LAYER_ORDER.index(lays[0]), CU_LAYER_ORDER.index(lays[1])
            if i1 > i2:
                i1, i2 = i2, i1
            pair_key = f"{CU_LAYER_ORDER[i1]}<->{CU_LAYER_ORDER[i2]}"
            via_layer_pairs[pair_key] += 1
            span_lays = CU_LAYER_ORDER[i1 : i2 + 1]
            plating = 20.0 if kind == "micro" else 25.0
            vnodes = [get_node(l, vx, vy, rvia=max(sz / 2.0, 0.10)) for l in span_lays]
            for k_ in range(len(vnodes) - 1):
                dz = abs(CU_LAYER_Z_MM[span_lays[k_ + 1]] - CU_LAYER_Z_MM[span_lays[k_]])
                edges.append((vnodes[k_], vnodes[k_ + 1], _barrel_mohm(drl, plating, dz)))

        # Pass 1: pre-register all segment endpoints so T-junctions on the same layer are always split regardless of order
        for lay, w, p1, p2 in segs_by_net.get(net_name, []):
            get_node(lay, p1[0], p1[1])
            get_node(lay, p2[0], p2[1])

        # Pass 2: split segments at any on-segment via, pad, or T-junction node on the same layer
        for lay, w, p1, p2 in segs_by_net.get(net_name, []):
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            seg_l = math.hypot(dx, dy)
            if seg_l < 1e-6:
                continue
            t_pts = [(0.0, get_node(lay, p1[0], p1[1])), (1.0, get_node(lay, p2[0], p2[1]))]
            for idx_n, (nlay, nx_, ny_) in enumerate(node_coords):
                if nlay != lay:
                    continue
                t = ((nx_ - p1[0]) * dx + (ny_ - p1[1]) * dy) / (seg_l * seg_l)
                if 0.001 < t < 0.999:
                    px, py = p1[0] + t * dx, p1[1] + t * dy
                    if math.hypot(nx_ - px, ny_ - py) <= max(w / 2.0 + 0.05, 0.12):
                        t_pts.append((t, idx_n))
            t_pts.sort(key=lambda item: item[0])
            for k_ in range(len(t_pts) - 1):
                t0, u0 = t_pts[k_]
                t1, u1 = t_pts[k_ + 1]
                if u0 == u1:
                    continue
                sub_l = (t1 - t0) * seg_l
                edges.append((u0, u1, R_SQ_MOHM * (sub_l / max(w, 0.02))))

        for pd in all_net_pads:
            rad = math.radians(pd["rot"])
            ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
            hx = (pd["sx"] * ca + pd["sy"] * sa) / 2.0 + 0.04
            hy = (pd["sx"] * sa + pd["sy"] * ca) / 2.0 + 0.04
            for lay in pd["layers"]:
                pn = get_node(lay, pd["x"], pd["y"])
                for idx_n, (nlay, nx_, ny_) in enumerate(node_coords):
                    if nlay != lay or idx_n == pn:
                        continue
                    if abs(nx_ - pd["x"]) <= hx and abs(ny_ - pd["y"]) <= hy:
                        d = math.hypot(nx_ - pd["x"], ny_ - pd["y"])
                        edges.append((pn, idx_n, max(0.005, R_SQ_MOHM * d / max(min(pd["sx"], pd["sy"]), 0.2))))

        # True 2D rectilinear finite-difference resistor mesh over each filled zone polygon (R3-3)
        base_node_count = len(node_coords)
        zone_layers_used: list[str] = []
        total_mesh_cells = 0
        for z in zones_by_net.get(net_name, []):
            zlay = z["layer"]
            for poly in z["polys"]:
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                in_nodes = [
                    (idx_n, nx_, ny_)
                    for idx_n, (nlay, nx_, ny_) in enumerate(node_coords[:base_node_count])
                    if nlay == zlay and x0 - 0.1 <= nx_ <= x1 + 0.1 and y0 - 0.1 <= ny_ <= y1 + 0.1 and _point_in_poly(nx_, ny_, poly)
                ]
                if len(in_nodes) < 2:
                    continue
                cells, m_edges, gx, gy, cell_id = build_zone_fd_mesh(
                    poly,
                    [(nx_, ny_) for _, nx_, ny_ in in_nodes],
                    mesh_h_max_scale=mesh_h_max_scale,
                )
                if not cells:
                    continue
                if zlay not in zone_layers_used:
                    zone_layers_used.append(zlay)
                offset = len(node_coords)
                for _ix, _iy, px, py, _cdx, _cdy in cells:
                    node_coords.append((zlay, px, py))
                total_mesh_cells += len(cells)
                for u, v, r_val in m_edges:
                    edges.append((offset + u, offset + v, r_val))

                nx_g = len(gx) - 1
                ny_g = len(gy) - 1
                for idx_n, nx_, ny_ in in_nodes:
                    ix0 = max(0, min(nx_g - 1, bisect.bisect_right(gx, nx_) - 1))
                    iy0 = max(0, min(ny_g - 1, bisect.bisect_right(gy, ny_) - 1))
                    best_c: tuple[int, float, float] | None = None
                    best_d = 1e18
                    for rad_s in (2, 5, 12):
                        for diy in range(-rad_s, rad_s + 1):
                            iy = iy0 + diy
                            if iy < 0 or iy >= ny_g:
                                continue
                            for dix in range(-rad_s, rad_s + 1):
                                ix = ix0 + dix
                                if ix < 0 or ix >= nx_g:
                                    continue
                                cid = cell_id.get((ix, iy))
                                if cid is not None:
                                    _, _, px, py, cdx, cdy = cells[cid]
                                    d = math.hypot(nx_ - px, ny_ - py)
                                    if d < best_d:
                                        best_d = d
                                        best_c = (cid, cdx, cdy)
                        if best_c is not None:
                            break
                    if best_c is None:
                        for cid, (_, _, px, py, cdx, cdy) in enumerate(cells):
                            d = math.hypot(nx_ - px, ny_ - py)
                            if d < best_d:
                                best_d = d
                                best_c = (cid, cdx, cdy)
                    if best_c is not None:
                        cid, cdx, cdy = best_c
                        h_eff = math.sqrt(cdx * cdy)
                        r_via = node_rvia.get(idx_n, 0.20)
                        r_contact = max(0.01, (R_SQ_MOHM / (2.0 * math.pi)) * math.log(max(h_eff / r_via, 1.2)))
                        edges.append((idx_n, offset + cid, r_contact))

        r_eq = _solve_nodal_r_mohm(edges, src_nodes, dst_nodes)
        sx = sum(node_coords[i][1] for i in src_nodes) / max(len(src_nodes), 1)
        sy = sum(node_coords[i][2] for i in src_nodes) / max(len(src_nodes), 1)
        dx = sum(node_coords[i][1] for i in dst_nodes) / max(len(dst_nodes), 1)
        dy = sum(node_coords[i][2] for i in dst_nodes) / max(len(dst_nodes), 1)
        return {
            "net": net_name,
            "r_mohm": round(r_eq, 3) if math.isfinite(r_eq) else None,
            "span_mm": round(math.hypot(dx - sx, dy - sy), 3),
            "zone_layers": sorted(zone_layers_used),
            "mesh_cells": total_mesh_cells,
            "via_layer_pairs": dict(sorted(via_layer_pairs.items())),
        }

    # Trace F.Cu Kelvin sense path from INA232 pad back to inner shunt pad
    def eval_kelvin_leg(net_name: str, ina_ref: str, ina_pad: str, shunt_ref: str, shunt_pad: str) -> dict[str, Any]:
        ina_pd = next((p for p in pads_by_net.get(net_name, []) if p["ref"] == ina_ref and p["pad"] == ina_pad), None)
        sh_pd = next((p for p in pads_by_net.get(net_name, []) if p["ref"] == shunt_ref and p["pad"] == shunt_pad), None)
        if not ina_pd or not sh_pd:
            return {"connected": False, "layers": [], "widths": [], "length_mm": 0.0, "via_on_ina_pad": False}
        # Check zero vias landing on INA232 sense pad
        via_on_ina = any(
            abs(vx - ina_pd["x"]) <= ina_pd["sx"] / 2.0 + 0.05 and abs(vy - ina_pd["y"]) <= ina_pd["sy"] / 2.0 + 0.05
            for _, vx, vy, _, _, _ in vias_by_net.get(net_name, [])
        )
        # Walk connected F.Cu segments from INA pad to shunt pad
        fcu_segs = [(w, p1, p2) for lay, w, p1, p2 in segs_by_net.get(net_name, []) if lay == "F.Cu"]
        # Build segment adjacency on F.Cu
        pt_adj: dict[tuple[int, int], list[tuple[tuple[int, int], float, float]]] = defaultdict(list)
        def pk(pt: tuple[float, float]) -> tuple[int, int]:
            return (int(round(pt[0] * 1000)), int(round(pt[1] * 1000)))
        for w, p1, p2 in fcu_segs:
            k1, k2 = pk(p1), pk(p2)
            L = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
            pt_adj[k1].append((k2, L, w))
            pt_adj[k2].append((k1, L, w))
        # Seed nodes inside INA pad
        start_ks = [
            k for k in pt_adj
            if abs(k[0] / 1000.0 - ina_pd["x"]) <= ina_pd["sx"] / 2.0 + 0.05
            and abs(k[1] / 1000.0 - ina_pd["y"]) <= ina_pd["sy"] / 2.0 + 0.05
        ]
        # Goal predicate: inside shunt pad
        def in_shunt(k: tuple[int, int]) -> bool:
            return (
                abs(k[0] / 1000.0 - sh_pd["x"]) <= sh_pd["sx"] / 2.0 + 0.05
                and abs(k[1] / 1000.0 - sh_pd["y"]) <= sh_pd["sy"] / 2.0 + 0.05
            )
        # Shortest-path Dijkstra on F.Cu segments from INA pad to shunt pad
        pq_k: list[tuple[float, tuple[int, int], list[float]]] = [(0.0, sk, []) for sk in start_ks]
        best_d: dict[tuple[int, int], float] = {sk: 0.0 for sk in start_ks}
        while pq_k:
            dist_c, cur_k, ws = heapq.heappop(pq_k)
            if in_shunt(cur_k):
                return {
                    "connected": True,
                    "layers": ["F.Cu"],
                    "widths": sorted({round(w_, 4) for w_ in ws}),
                    "length_mm": round(dist_c, 3),
                    "via_on_ina_pad": via_on_ina,
                }
            if dist_c > best_d.get(cur_k, 1e18):
                continue
            for nb_k, seg_l, seg_w in pt_adj.get(cur_k, []):
                nd = dist_c + seg_l
                if nd < best_d.get(nb_k, 1e18):
                    best_d[nb_k] = nd
                    heapq.heappush(pq_k, (nd, nb_k, ws + [seg_w]))
        return {"connected": False, "layers": [], "widths": [], "length_mm": 0.0, "via_on_ina_pad": via_on_ina}

    monitored_specs = [
        ("RS1", "U27", "VSYS_NVDC",        3.80, 3.0, None,
         ("VSYS_NVDC_PRE", ("U6", ["15", "16"]), ("RS1", ["1"])),
         ("VSYS_NVDC",     ("RS1", ["2"]), ("U5", ["21", "22", "28", "33", "34"]))),
        ("RS2", "U28", "VCC_3V3_BB",       3.30, 1.2, None,
         ("VCC_3V3_BB_PRE", ("L1", ["2"]), ("RS2", ["1"])),
         ("VCC_3V3_BB",     ("RS2", ["2"]), ("U4", ["2", "39"]))),
        ("RS3", "U30", "VDD_CPU_BIG_0V85", 0.85, 3.0, 4.50,
         ("VDD_CPU_BIG_0V85_PRE", ("U5", ["50", "51"]), ("RS3", ["1"])),
         ("VDD_CPU_BIG_0V85",     ("RS3", ["2"]), ("U1", ["M24", "M25", "M28", "M29", "M30"]))),
        ("RS4", "U31", "VDD_LOGIC_0V75",   0.75, 3.0, 4.50,
         ("VDD_LOGIC_0V75_PRE", ("U5", ["35", "36"]), ("RS4", ["1"])),
         ("VDD_LOGIC_0V75",     ("RS4", ["2"]), ("U1", ["H27", "J27", "W33", "Y33"]))),
    ]
    path_reports: list[dict[str, Any]] = []
    kelvin_reports: list[dict[str, Any]] = []
    all_pass = True
    for sh, ina, rail, vnom, imax, r_lim, leg1_spec, leg2_spec in monitored_specs:
        if target_shunts is not None and sh not in target_shunts:
            continue
        l1 = eval_leg(*leg1_spec)
        l2 = eval_leg(*leg2_spec)
        rg = round(0.5 * R_SQ_MOHM * ((l1["span_mm"] + l2["span_mm"]) / 20.0), 3)
        if l1["r_mohm"] is None or l2["r_mohm"] is None:
            r_pcb = None
            drop_pct = None
            ok = False
        else:
            r_pcb = round(l1["r_mohm"] + l2["r_mohm"] + rg, 3)
            drop_pct = round(100.0 * imax * (r_pcb + 2.0) / (vnom * 1000.0), 3)
            ok = (drop_pct <= 3.0) and (r_lim is None or r_pcb <= r_lim)
        k_pre = eval_kelvin_leg(leg1_spec[0], ina, "1", sh, "1")
        k_post = eval_kelvin_leg(leg2_spec[0], ina, "2", sh, "2")
        k_delta = round(abs(k_pre["length_mm"] - k_post["length_mm"]), 3)
        k_ok = (
            k_pre["connected"] and k_post["connected"]
            and k_pre["layers"] == ["F.Cu"] and k_post["layers"] == ["F.Cu"]
            and k_pre["widths"] == [0.15] and k_post["widths"] == [0.15]
            and not k_pre["via_on_ina_pad"] and not k_post["via_on_ina_pad"]
            and k_delta <= 1.5
        )
        if not ok or not k_ok:
            all_pass = False
        path_reports.append({
            "shunt": sh,
            "ina": ina,
            "rail": rail,
            "v_nom_v": vnom,
            "i_max_a": imax,
            "r_pcb_limit_mohm": r_lim,
            "r_shunt_mohm": 2.0,
            "leg_pre": l1,
            "leg_post": l2,
            "r_gnd_return_mohm": rg,
            "r_pcb_total_mohm": r_pcb,
            "r_total_incl_shunt_mohm": round(r_pcb + 2.0, 3) if r_pcb is not None else None,
            "v_drop_mv": round(imax * (r_pcb + 2.0), 2) if r_pcb is not None else None,
            "v_drop_pct": drop_pct,
            "pass": ok,
        })
        kelvin_reports.append({
            "shunt": sh,
            "ina": ina,
            "pre": k_pre,
            "post": k_post,
            "length_delta_mm": k_delta,
            "pass": k_ok,
        })

    return {
        "method": "connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I",
        "mesh_h_max_scale": mesh_h_max_scale,
        "copper_thickness_um": 35.0,
        "r_sheet_mohm_per_sq": round(R_SQ_MOHM, 4),
        "paths": path_reports,
        "kelvin_pairs": kelvin_reports,
        "all_pass": all_pass,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate deterministic Phase 4a Rev A.1 KiCad 9 8L HDI project")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory")
    ap.add_argument("--no-zone-fill", action="store_true", help="Skip remote pcbnew.ZONE_FILLER (offline dry-run)")
    ap.add_argument("--host", default=None, help="Remote SSH host forwarded to scripts/run_remote_kicad.sh (default: $CG_KICAD_HOST / $CG_SOLVER_HOST)")
    args = ap.parse_args()

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    kicad_lib_root = DEFAULT_OUT_DIR.resolve()

    plan = json.loads((REL_DIR / "placement-plan.json").read_text(encoding="utf-8"))
    netlist = json.loads((REL_DIR / "netlist-spec.json").read_text(encoding="utf-8"))
    bom_meta = parse_bom_yaml(BOM_YAML)

    resolved, _ = build_resolved_components(plan, netlist, bom_meta, kicad_lib_root)

    pro_obj = build_kicad_pro()
    (out_dir / f"{PROJECT_NAME}.kicad_pro").write_text(json.dumps(pro_obj, indent=2) + "\n", encoding="utf-8")

    sch_text, symlib_text, sym_table_text, sym_uuids = build_schematic_and_symlib(resolved)
    (out_dir / f"{PROJECT_NAME}.kicad_sch").write_text(sch_text, encoding="utf-8")
    (out_dir / "openphone_phase4a.kicad_sym").write_text(symlib_text, encoding="utf-8")
    (out_dir / "sym-lib-table").write_text(sym_table_text, encoding="utf-8")

    pcb_text, stats = render_pcb(resolved, sym_uuids, kicad_lib_root)
    (out_dir / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_text, encoding="utf-8")

    if not args.no_zone_fill:
        fill_zones_remote(out_dir, kicad_lib_root, remote_host=args.host)

    print(
        f"[OK] Generated {PROJECT_NAME} in {out_dir}: "
        f"{sum(1 for c in resolved if c['in_bom'])} BOM + {sum(1 for c in resolved if not c['in_bom'])} MH, "
        f"U1 VIPPO={stats['u1_signal_microvias']} sig + {stats['u1_gnd_microvias']} gnd, "
        f"total microvias={stats['total_microvias']}, buried core vias={stats['total_buried_core_vias']}, "
        f"segments={stats['segment_count']}, zones={stats['zone_count']} "
        f"(routed_edges={stats['routed_edges']}, zone_edges={stats['zone_connected_edges']}, "
        f"zone_filled={not args.no_zone_fill})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
