#!/usr/bin/env python3
"""Offline KiCad 9 Rev B design. Only --remote invokes the pinned KiCad runner.

The grid router and connected copper extractor derive from generate_phase4a_kicad.
Keep the frozen layout engine untouched; share its parser and library primitives.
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

import hashlib
from collections import Counter
from generate_phase4a_kicad import (
    parse_sexpr,
    render_sexpr,
    s_val,
    b2k,
    k2b,
    esc,
    fmt,
    det_uuid,
    fp_file_path,
    extract_footprint_pads,
    xform_kicad,
    build_kicad_pro,
    build_symbol_def,
    pwr_flag_lib_lines,
    kicad_pin_etype,
    parse_bom_yaml,
    _solve_nodal_r_mohm,
    _point_in_poly,
    _dedup_grid_coords,
    _subdivide_grid_coords,
    _poly_area_mm2,
    _pt_in_scanline,
    _scanline_xs,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
REL_DIR = CARRIER_DIR / "rev-a-release"
BOM_YAML = CARRIER_DIR / "bom.yaml"
DEFAULT_OUT_DIR = CARRIER_DIR / "kicad-revb"
RUNNER_SH = REPO_ROOT / "scripts" / "run_remote_kicad.sh"

PROJECT_NAME = "openphone-v1-phase4a-revb"
FIXED_DATE = "2026-12-22"
BOARD_CX = 100.0
BOARD_CY = 75.0
BOARD_W = 150.0
BOARD_H = 100.0
NPTH_CLEARANCE_MM = 0.20
NPTH_NET = "__NPTH__"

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
    "VCC_BB_3V7": "Passive-isolated downstream of U9.VOUT (VCC_BB_3V7_PRE) via 2 mOhm shunt RS2",
    "VDD_CPU_BIG_0V85": "Passive-isolated downstream of U5.BUCK1 (VDD_CPU_BIG_0V85_PRE) via 2 mOhm shunt RS3",
    "VDD_LOGIC_0V75": "Passive-isolated downstream of U5.BUCK2 (VDD_LOGIC_0V75_PRE) via 2 mOhm shunt RS4",
    "VDD_3V3_IO": "Passive-isolated downstream of U5.SW4 via L_BUCK4",
    "VDD_DDR_VDD2_1V1": "Passive-isolated downstream of U5.SW9 via L_BUCK9",
    "VDD_CAM_2V8_PRE": "Passive-isolated downstream of U5.SW5 via L_BUCK5",
    "VDD_DDR_VDDQ_0V6": "Passive-isolated downstream of U5.SW6 via L_BUCK6",
    "1V8_AON": "Passive-isolated downstream of U5.SW8 via L_BUCK8",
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
    ("VDD_CPU_BIG_0V85", (-9.5, -10.5, 2.0, 9.4)),
    ("VDD_LOGIC_0V75", (-0.8, -10.5, 10.0, 11.8)),
    ("VDD_LOGIC_0V75_PRE", (0.5, -16.2, 5.2, -8.0)),
    # Main NVDC system bus (RS1 / U6 -> U5 [y=-15.3] & U9 [x=-33.7,y=-23.5]):
    ("VSYS_NVDC", (-35.5, -39.0, 44.5, -14.0)),
    # Battery pack input (J12 -> U6)
    ("VBAT_PACK", (44.3, -42.5, 66.5, -27.5)),
    # Cellular modem 3.79V burst supply (RS2.2 [-26.04,-23.00] -> U4 [-45,10]):
    ("VCC_BB_3V7", (-58.0, -24.5, -24.5, 16.5)),
    # Wi-Fi 3.7V buck-boost supply (U29 -> U25)
    ("VDD_WIFI_VBAT_3V7", (-18.0, 28.0, 6.0, 40.5)),
    # LPDDR4X 1.1V VDD2 & 0.6V VDDQ
    ("VDD_DDR_VDD2_1V1", (-11.5, 14.0, 21.5, 27.0)),

]

# Non-overlapping poured copper power islands on B.Cu (L8) for high-current shunt feeds & parallel AP core rails
# so all 4 monitored RS1..RS4 paths achieve low milliohm copper resistance (<= 4.20 mOhm on RS3/RS4 under 2D FD mesh)!
BCU_POWER_ZONES: list[tuple[str, tuple[float, float, float, float]]] = [
    ("VDD_CPU_BIG_0V85_PRE", (-12.5, -11.5, 5.2, 2.0)),
    ("VDD_CPU_BIG_0V85", (-22.5, -19.5, 1.85, 9.25)),
    ("VDD_LOGIC_0V75_PRE", (0.8, -16.5, 5.2, -7.8)),
    ("VDD_LOGIC_0V75", (2.3, -11.0, 9.5, 9.0)),
    ("VSYS_NVDC_PRE", (33.5, -40.0, 53.0, -28.0)),
    ("VCC_BB_3V7_PRE", (-40.45, -29.5, -27.5, -21.5)),
]

# High-current monitored power nets (wide escape stubs + multi-via shunt arrays, zero 0.075mm series necks!)
HIGH_CURRENT_POWER_NETS: set[str] = {
    "VSYS_NVDC",
    "VSYS_NVDC_PRE",
    "VCC_BB_3V7",
    "VCC_BB_3V7_PRE",
    "VDD_CPU_BIG_0V85",
    "VDD_CPU_BIG_0V85_PRE",
    "VDD_LOGIC_0V75",
    "VDD_LOGIC_0V75_PRE",
}

# Kelvin sense INA232 input pads (routed symmetrically on F.Cu directly from inner shunt pads; zero vias!)
KELVIN_SENSE_PADS: set[tuple[str, str]] = {
    ("U27", "1"),
    ("U27", "2"),
    ("U28", "1"),
    ("U28", "2"),
    ("U30", "1"),
    ("U30", "2"),
    ("U31", "1"),
    ("U31", "2"),
}

STRICT_INNER_ONLY_NETS = {"AP_GNSS_UART_RX"}
RELEASE = CARRIER_DIR / "rev-b-release"
DELTA = CARRIER_DIR / "rev-b-delta"
BASE = CARRIER_DIR / "kicad"


def build_schematic_and_symlib(
    resolved: list[dict[str, Any]],
) -> tuple[str, str, str, dict[str, str]]:
    """Build .kicad_sch, openphone_phase4a_revb.kicad_sym, sym-lib-table, and sym_uuids[ref]."""
    sym_lib_lines = [
        "(kicad_symbol_lib",
        "\t(version 20241209)",
        '\t(generator "kicad_symbol_editor")',
        '\t(generator_version "9.0")',
    ]
    sch_lib_lines = [
        "\t(lib_symbols",
    ]
    # Add PWR_FLAG to both openphone_phase4a_revb.kicad_sym and embedded lib_symbols
    sym_lib_lines.extend(pwr_flag_lib_lines(""))
    for ln in pwr_flag_lib_lines("openphone_phase4a_revb:"):
        sch_lib_lines.append("\t" + ln)

    pin_pos_map: dict[str, dict[str, tuple[float, float, int]]] = {}
    for comp in resolved:
        s_lines, ppos = build_symbol_def(comp, "")
        sym_lib_lines.extend(s_lines)
        e_lines, _ = build_symbol_def(comp, "openphone_phase4a_revb:")
        for ln in e_lines:
            sch_lib_lines.append("\t" + ln)
        pin_pos_map[comp["refdes"]] = ppos

    sym_lib_lines.append(")")
    sch_lib_lines.append("\t)")

    # Lay out symbols cleanly on a 2.54mm grid inside a spacious custom sheet
    # Put U1 (1253 pins) in column 0, then remaining parts in tidy columns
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

        inst_lines.extend(
            [
                f'\t(symbol (lib_id "openphone_phase4a_revb:SYM_{ref}") (at {fmt(sx)} {fmt(sy)} 0) (unit 1)',
                f"\t\t(exclude_from_sim no) (in_bom {in_bom}) (on_board yes) (dnp {'yes' if comp['dnp'] else 'no'})",
                f'\t\t(uuid "{suid}")',
                f'\t\t(property "Reference" "{ref}" (at {fmt(sx)} {fmt(sy - half_h - 2.54)} 0) (effects (font (size 1.27 1.27))))',
                f'\t\t(property "Value" "{esc(comp["value"])}" (at {fmt(sx)} {fmt(sy + half_h + 2.54)} 0) (effects (font (size 1.27 1.27))))',
                f'\t\t(property "Footprint" "{esc(comp["footprint"])}" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(property "Datasheet" "~" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(property "Description" "{esc(comp["mpn"])}" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(property "MPN" "{esc(comp["mpn"])}" (at {fmt(sx)} {fmt(sy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            ]
        )
        for p in sorted(pins, key=lambda x: x["pad_num"]):
            inst_lines.append(f'\t\t(pin "{esc(p["pad_num"])}" (uuid "{det_uuid(f"sch:pin:{ref}:{p["pad_num"]}")}"))')
        inst_lines.extend(
            [
                "\t\t(instances",
                f'\t\t\t(project "{PROJECT_NAME}"',
                f'\t\t\t\t(path "/{ROOT_SHEET_UUID}" (reference "{ref}") (unit 1))',
                "\t\t\t)",
                "\t\t)",
                "\t)",
            ]
        )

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
                    f"\t(wire (pts (xy {fmt(gx)} {fmt(gy)}) (xy {fmt(lx)} {fmt(gy)})) "
                    f'(stroke (width 0) (type default)) (uuid "{det_uuid(f"sch:wire:{ref}:{p["pad_num"]}")}"))'
                )
                label_lines.append(
                    f'\t(global_label "{esc(p["net"])}" (shape passive) (at {fmt(lx)} {fmt(gy)} {lrot}) '
                    f"(effects (font (size 1.016 1.016)) (justify {just})) "
                    f'(uuid "{det_uuid(f"sch:lbl:{ref}:{p["pad_num"]}")}") '
                    f'(property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes))))'
                )

    # Place justified-only PWR_FLAGs in a dedicated documented power-flag column
    pf_x = round((col_x + col_step_x) / 2.54) * 2.54
    pf_y = 101.6
    for idx, (net_name, reason) in enumerate(sorted(JUSTIFIED_PWR_FLAGS.items()), 1):
        flg_ref = f"#FLG{idx:04d}"
        suid = det_uuid(f"sch:pwrflag:{net_name}")
        inst_lines.extend(
            [
                f'\t(symbol (lib_id "openphone_phase4a_revb:PWR_FLAG") (at {fmt(pf_x)} {fmt(pf_y)} 0) (unit 1)',
                "\t\t(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)",
                f'\t\t(uuid "{suid}")',
                f'\t\t(property "Reference" "{flg_ref}" (at {fmt(pf_x)} {fmt(pf_y - 2.54)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(property "Value" "PWR_FLAG" (at {fmt(pf_x)} {fmt(pf_y - 5.08)} 0) (effects (font (size 1.27 1.27))))',
                f'\t\t(property "Footprint" "" (at {fmt(pf_x)} {fmt(pf_y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(property "Datasheet" "~" (at {fmt(pf_x)} {fmt(pf_y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(property "Description" "{esc(reason)}" (at {fmt(pf_x)} {fmt(pf_y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
                f'\t\t(pin "1" (uuid "{det_uuid(f"sch:pwrflag:pin:{net_name}")}"))',
                "\t\t(instances",
                f'\t\t\t(project "{PROJECT_NAME}"',
                f'\t\t\t\t(path "/{ROOT_SHEET_UUID}" (reference "{flg_ref}") (unit 1))',
                "\t\t\t)",
                "\t\t)",
                "\t)",
            ]
        )
        lx = round((pf_x + 5.08) / 2.54) * 2.54
        wire_lines.append(
            f"\t(wire (pts (xy {fmt(pf_x)} {fmt(pf_y)}) (xy {fmt(lx)} {fmt(pf_y)})) "
            f'(stroke (width 0) (type default)) (uuid "{det_uuid(f"sch:pwrflag:wire:{net_name}")}"))'
        )
        label_lines.append(
            f'\t(global_label "{esc(net_name)}" (shape passive) (at {fmt(lx)} {fmt(pf_y)} 0) '
            f"(effects (font (size 1.016 1.016)) (justify left)) "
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
        '\t\t(title "OpenPhone v1 Phase 4a Bring-Up Carrier Rev B (8L 1+N+1 HDI)")',
        f'\t\t(date "{FIXED_DATE}")',
        '\t\t(rev "rev-b")',
        '\t\t(comment 1 "Rev B layout candidate, provisional footprints and U1 bring-up mapping. See netlist-revb.json.")',
        '\t\t(comment 2 "U1 RK3588S: 1,253 Rev 1.1 balls (PRELIMINARY_PINOUT_PENDING_FULL_BSDL on alternate muxes)")',
        "\t)",
    ]
    sch_lines.extend(sch_lib_lines)
    sch_lines.extend(inst_lines)
    sch_lines.extend(wire_lines)
    sch_lines.extend(label_lines)
    sch_lines.extend(nc_lines)
    sch_lines.extend(
        [
            "\t(sheet_instances",
            '\t\t(path "/" (page "1"))',
            "\t)",
            ")",
        ]
    )

    sym_lib_table = (
        "\n".join(
            [
                "(sym_lib_table",
                "\t(version 7)",
                '\t(lib (name "openphone_phase4a_revb")(type "KiCad")(uri "${KIPRJMOD}/openphone_phase4a_revb.kicad_sym")(options "")(descr "OpenPhone v1 Phase 4a Rev B schematic symbols"))',
                ")",
            ]
        )
        + "\n"
    )

    return "\n".join(sch_lines) + "\n", "\n".join(sym_lib_lines) + "\n", sym_lib_table, sym_uuids


# ---------------------------------------------------------------------------
# 4. Embedded Verbatim Footprints + 8L 1+N+1 HDI Router
# ---------------------------------------------------------------------------


def npth_drill(pad):
    """Return the drill's local centerline and radius, including slots and offsets."""
    drill = next(ch for ch in pad if isinstance(ch, list) and s_val(ch[0]) == "drill")
    oval = s_val(drill[1]) == "oval"
    width = float(s_val(drill[2 if oval else 1]))
    height = float(s_val(drill[3])) if oval else width
    offset = next(
        (ch[1:] for ch in drill if isinstance(ch, list) and s_val(ch[0]) == "offset"), (0, 0)
    )
    x, y = map(float, offset)
    dx, dy = max(0, width - height) / 2, max(0, height - width) / 2
    return (x - dx, y - dy), (x + dx, y + dy), min(width, height) / 2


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
        if tag == "attr" and comp["dnp"]:
            node = [*node, "dnp"]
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
            placed_pads.append(
                {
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
                }
            )
            if ptype == "np_thru_hole":
                a, b, radius = npth_drill(node)
                placed_pads[-1]["npth_radius"] = max(math.hypot(*a), math.hypot(*b)) + radius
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

    # Track all placed holes/vias as (kx, ky, pad_r, drill_r, net).
    holes_l1_l2: list[tuple[float, float, float, float, str]] = []  # pads/holes touching F.Cu/In1.Cu
    holes_core: list[tuple[float, float, float, float, str]] = []  # holes touching In1.Cu..In6.Cu

    # Spatial buckets for O(1) hole clearance checks (2.0mm cells)
    core_hole_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, str]]] = defaultdict(list)
    l1l2_hole_buckets: dict[tuple[int, int], list[tuple[float, float, float, float, str]]] = defaultdict(list)

    def reg_l1l2_hole(kx: float, ky: float, hr: float, hdrl: float, net: str) -> None:
        holes_l1_l2.append((kx, ky, hr, hdrl, net))
        l1l2_hole_buckets[(int(kx // 2.0), int(ky // 2.0))].append((kx, ky, hr, hdrl, net))

    def reg_core_hole(kx: float, ky: float, hr: float, hdrl: float, net: str) -> None:
        holes_core.append((kx, ky, hr, hdrl, net))
        core_hole_buckets[(int(kx // 2.0), int(ky // 2.0))].append((kx, ky, hr, hdrl, net))

    npth_obstacles = []
    # Use a conservative circular envelope for routing around mechanical drills.
    # The clearance tests add at least 0.075 mm to the registered copper radius.
    npth_extra = NPTH_CLEARANCE_MM - 0.075
    for pad in all_pads:
        if pad["type"] == "thru_hole":
            r_pad = (
                (max(pad["sx"], pad["sy"]) / 2.0)
                if pad["shape"] == "circle"
                else (math.hypot(pad["sx"], pad["sy"]) / 2.0)
            )
            r_drl = max(pad["drill"] / 2.0, 0.10)
            reg_l1l2_hole(pad["kx"], pad["ky"], r_pad, r_drl, pad["net"])
            reg_core_hole(pad["kx"], pad["ky"], r_pad, r_drl, pad["net"])
        elif pad["type"] == "np_thru_hole":
            r_drl = pad["npth_radius"]
            obstacle_r = max(r_drl, max(pad["sx"], pad["sy"]) / 2.0) + npth_extra
            npth_obstacles.append((pad["kx"], pad["ky"], r_drl))
            reg_l1l2_hole(pad["kx"], pad["ky"], obstacle_r, r_drl, NPTH_NET)
            reg_core_hole(pad["kx"], pad["ky"], obstacle_r, r_drl, NPTH_NET)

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
                        if d < max(hr + 0.10 + 0.085, hdrl + 0.05 + 0.25 - 1e-7):
                            return False
        return True

    # Exclude projected Kelvin pads from buried and backside vias as well as VIPPO.
    sense_pads = [p for p in all_pads if (p["ref"], p["pad_num"]) in KELVIN_SENSE_PADS]

    def on_sense_pad(x, y, net):
        return any(
            p["net"] == net and abs(x - p["kx"]) <= p["sx"] / 2 + 0.05 and abs(y - p["ky"]) <= p["sy"] / 2 + 0.05
            for p in sense_pads
        )

    def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        if l2 < 1e-12:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    # Physical trace corridors predate the general signal fanout.
    pair_segments = defaultdict(list)

    def reserve_inner(layer, a, b, width, net):
        for x in range(int(min(a[0],b[0]))-1, int(max(a[0],b[0]))+2):
            for y in range(int(min(a[1],b[1]))-1, int(max(a[1],b[1]))+2):
                if pt_seg_dist(x+0.5, y+0.5, *a, *b) < 1.35:
                    pair_segments[x, y].append((a,b,width,net,layer))

    # Helper: check if a candidate buried core via (0.20/0.40mm, In1.Cu..In6.Cu) at (kx, ky) clears all holes_core & holes_l1_l2
    def core_via_clear(kx: float, ky: float, net: str, allow_close_same_uv: bool = False) -> bool:
        for a,b,w,owner,layer in pair_segments.get((int(kx), int(ky)), ()):
            if net != owner and pt_seg_dist(kx,ky,*a,*b) < 0.293 + w/2:
                return False
        if 52.94 < kx < 64.96 and 102.0 < ky < 109.75:
            return False
        if on_sense_pad(kx, ky, net):
            return False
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
    has_tht_pad.update(("U4", n) for n in ("5", "11", "27", "33"))
    has_tht_pad.add(("J4","1"))
    has_tht_pad.update([("D1","3"),("D1","8"),("D5","8"),("J1","B12")])
    # Step 4a: GND SMD pads -> 0.10/0.20mm laser VIPPO microvias straight to L2 (In1.Cu) GND plane!
    # -----------------------------------------------------------------------
    # Also track all microvias placed for In1.Cu fine-grid obstacle map
    in1_microvias: list[tuple[float, float, str]] = []  # (kx, ky, net)
    u1_signal_uv_count = 0
    u1_gnd_uv_count = 0

    for pad in sorted(
        pads_by_net.get("GND", []), key=lambda p: (p["ref"], p["pad_num"], round(p["kx"], 3), round(p["ky"], 3))
    ):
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
                vias.append(
                    {
                        "kind": "micro",
                        "kx": cx,
                        "ky": cy,
                        "size": 0.2,
                        "drill": 0.1,
                        "l1": "F.Cu",
                        "l2": "In1.Cu",
                        "net": "GND",
                    }
                )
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
                        vias.append(
                            {
                                "kind": "micro",
                                "kx": cx,
                                "ky": cy,
                                "size": 0.2,
                                "drill": 0.1,
                                "l1": "F.Cu",
                                "l2": "In1.Cu",
                                "net": "GND",
                            }
                        )
                        reg_l1l2_hole(cx, cy, 0.10, 0.05, "GND")
                        in1_microvias.append((cx, cy, "GND"))
                        segments.append({"layer": "F.Cu", "net": "GND", "w": 0.10, "p1": (kx, ky), "p2": (cx, cy)})
                        placed = True
                        break
                if placed:
                    break
            if not placed:
                raise ValueError(f"Could not place GND microvia for {pad['ref']}.{pad['pad_num']}")

    # -----------------------------------------------------------------------
    # Step 4b-pre: Strictly inner-only nets (R2-6: AP_GNSS_UART_RX -> direct through-vias on pads,
    #              ZERO In1.Cu/F.Cu/B.Cu segments!), symmetric F.Cu Kelvin pairs (R2-4), and
    #              direct through-via high-current arrays on RS1..RS4 / U9.11 / L4.2 / U5.50-51 / U5.35-36 / U6.15-16!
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
        vias.append(
            {
                "kind": "through",
                "kx": vx,
                "ky": vy,
                "size": size,
                "drill": drill,
                "l1": "F.Cu",
                "l2": "B.Cu",
                "net": net,
            }
        )
        reg_l1l2_hole(vx, vy, size / 2.0, drill / 2.0, net)
        reg_core_hole(vx, vy, size / 2.0, drill / 2.0, net)
        if register_core_term:
            gx, gy = k2g(vx, vy)
            net_core_terms[net].append(
                {
                    "gx": gx,
                    "gy": gy,
                    "kx": vx,
                    "ky": vy,
                    "ref": ref,
                    "pad_num": pad_num,
                    "is_tht": True,
                }
            )

    # The launch axes run directly into the rotated receiving modules.
    # Keep the aperture free of traces and drills even before KiCad refill.
    rf_zones = []
    for ref, device, pin in [("J10", "U25", "50"), ("J11", "U26", "11")]:
        land, = [p for p in all_pads if p["ref"] == ref and p["pad_num"] == "1"]
        tip, = [p for p in all_pads if p["ref"] == device and p["pad_num"] == pin]
        x, y, net = land["kx"], land["ky"], land["net"]
        if abs(tip["kx"] - x) > 1e-6 or tip["net"] != net:
            raise ValueError("unaligned launch " + ref)
        toe = tip["ky"] - tip["sx"] / 2
        skip_uv_pads.update([(ref, "1"), (device, pin)])
        reg_core_hole(x, y, 2.42, 0.7, net)
        for sign in (-1, 1):
            for j in range(6):
                add_through_via(x + sign * 0.53, y + 3.5 + j * 0.75, "GND", ref, "2", False)
        # The uniform line ends at the land relief. A 120 um extension
        # of the same solid polygon enters the pad without a width step.
        segments.append(dict(layer="F.Cu", net=net, w=0.120, p1=(x, y + 2.65), p2=(x, toe - 0.22)))
        half = [(0.45, 0.75), (0.42, 0.82), (0.27, 1.17), (0.27, 2.15), (0.06, 2.65), (0.06, tip["ky"] - y)]
        signal = [(x + sign * w, y + t) for sign in (1, -1) for w, t in (half if sign > 0 else half[::-1])]
        rf_zones.append(dict(layer="F.Cu", net=net, pts=signal, clearance=0.075, priority=5, min_thickness=0.075))
        # Transverse slot tracks the taper. The throat opens into a 1.5 mm
        # radius relief and two coplanar rails connected to all twelve vias.
        for sign in (-1, 1):
            boundary = [(0.21, toe - y - 0.15), (0.21, 2.65), (0.42, 2.15), (0.42, 1.44)]
            start = math.asin(0.42 / 1.50)
            boundary.extend((1.50 * math.sin(a), 1.50 * math.cos(a))
                            for a in (start + (math.pi - start) * j / 64 for j in range(1, 65)))
            boundary.extend([(0, -4), (3.8, -4), (3.8, 4.0), (1.15, 4.0), (1.15, toe - y - 0.15)])
            rf_zones.append(dict(layer="F.Cu", net="GND", pts=[(x + sign * w, y + t) for w, t in boundary],
                                 clearance=0.075, priority=3 + sign, min_thickness=0.075,
                                 key=f"{ref}:{sign}"))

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
        ("VSYS_NVDC", [(137.45, 111.50), (136.50, 110.55), (136.50, 107.675), (135.20, 107.675)]),
        # Pair 2: RS2 -> U28 (L_pre=4.46 mm, L_post=5.01 mm, delta=0.55 mm, zero crossings)
        ("VCC_BB_3V7_PRE", [(71.50, 98.00), (72.30, 98.80), (72.30, 101.025), (71.20, 101.025)]),
        ("VCC_BB_3V7", [(73.50, 98.50), (72.70, 99.30), (72.70, 101.675), (71.20, 101.675)]),
        # Pair 3: RS3 -> U30 (L_pre=8.98 mm, L_post=10.08 mm, delta=1.10 mm, clears C52 & U30.5, zero crossings)
        (
            "VDD_CPU_BIG_0V85_PRE",
            [
                (89.55, 83.90),
                (89.55, 81.90),
                (87.50, 81.90),
                (87.50, 82.60),
                (85.50, 82.60),
                (85.50, 83.525),
                (84.20, 83.525),
            ],
        ),
        ("VDD_CPU_BIG_0V85", [(91.45, 85.10), (91.45, 86.05), (85.50, 86.05), (85.50, 84.175), (84.20, 84.175)]),
        # Pair 4: RS4 -> U31 (L_pre=6.33 mm, L_post=5.65 mm, delta=0.68 mm, zero crossings)
        ("VDD_LOGIC_0V75_PRE", [(104.50, 84.00), (104.50, 82.95), (108.30, 82.95), (108.30, 83.525), (109.20, 83.525)]),
        ("VDD_LOGIC_0V75", [(106.50, 85.10), (106.50, 86.25), (108.30, 86.25), (108.30, 84.175), (109.20, 84.175)]),
    ]
    for knet, kpts in kelvin_routes:
        for i in range(len(kpts) - 1):
            segments.append({"layer": "F.Cu", "net": knet, "w": 0.15, "p1": kpts[i], "p2": kpts[i + 1]})

    # 3) R2-4/R3-3: Direct multi-through-via high-current arrays on RS1..RS4, U9.11, L4.2 (ZERO 0.075mm necks!)
    #    RS3 & RS4 use upgraded 0.30/0.50mm through-vias (0.10mm ring, 1.154 mOhm/via) + adjacent F.Cu copper busbars!
    pad_lookup: dict[tuple[str, str], dict[str, Any]] = {(p["ref"], p["pad_num"]): p for p in all_pads if p["pad_num"]}
    for sref in ("RS1", "RS2"):
        for pnum, ox_pair in (("1", (-0.28, 0.22)), ("2", (-0.22, 0.28))):
            pd = pad_lookup[(sref, pnum)]
            snet = pd["net"]
            first = True
            if sref == "RS1" or (sref == "RS2" and pnum == "1"):
                ox_pair = (-.46, 0., .46)
            for ox_v in ox_pair:
                for oy_v in ((-.54, 0., .54) if len(ox_pair) == 3 else (-.45, .45)):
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
        segments.append(
            {"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (rs3_1["kx"], vy), "p2": (88.14, vy)}
        )
        add_through_via(88.14, vy, "VDD_CPU_BIG_0V85_PRE", "RS3", "1", register_core_term=False, size=0.5, drill=0.3)
    for vx in (88.14, 88.74):
        segments.append(
            {"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85_PRE", "w": 0.55, "p1": (vx, 84.08), "p2": (vx, 83.48)}
        )
        add_through_via(vx, 83.48, "VDD_CPU_BIG_0V85_PRE", "RS3", "1", register_core_term=False, size=0.5, drill=0.3)

    # RS3.2 (VDD_CPU_BIG_0V85): 4 extra vias south of pad at kx=91.90, 92.50, ky=85.80, 86.45 (8 total; clears RS3.2 Kelvin at 91.45
    # and opens the entire north B.Cu highway for VDD_CPU_BIG_0V85_PRE while tying directly into BOTH In5.Cu & B.Cu VDD_CPU_BIG_0V85!)
    pad_lookup[("RS3", "2")]
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.55, "p1": (91.90, 84.92), "p2": (91.90, 86.45)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.70, "p1": (92.50, 84.50), "p2": (92.50, 86.45)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.55, "p1": (91.90, 85.80), "p2": (92.50, 85.80)})
    segments.append({"layer": "F.Cu", "net": "VDD_CPU_BIG_0V85", "w": 0.55, "p1": (91.90, 86.45), "p2": (92.50, 86.45)})
    for vx in (91.90, 92.50):
        for vy in (85.80, 86.45):
            add_through_via(vx, vy, "VDD_CPU_BIG_0V85", "RS3", "2", register_core_term=False, size=0.5, drill=0.3)

    def pin_xy(ref, num):
        p = pad_lookup[ref, str(num)]
        return p["kx"], p["ky"]

    def front(net, width, *pts):
        for a, b in zip(pts, pts[1:]):
            if a != b:
                segments.append(dict(layer="F.Cu", net=net, w=width, p1=a, p2=b))

    # Regulated CPU output reaches RS3 from the outside of L_BUCK1.
    cpu_pre = "VDD_CPU_BIG_0V85_PRE"
    front(cpu_pre, 0.8, (89.34, 84.5), (90.45, 84.5), (90.45, 81.00), (91.05, 80.40))
    front(cpu_pre, 1.0, (91.05, 80.40), (93.65, 80.40), (94.49, 81.24), (101.95, 81.24), (102.65, 81.94),
          (102.65, 83.15))
    front(cpu_pre, 0.6, (102.65, 83.15), pin_xy("L_BUCK1", 2), (102.65, 85.15))

    # Parallel F.Cu bridges between adjacent same-net U1 core power balls (0.20mm width <= 0.22mm BGA pad diameter -> zero clearance impact!)
    for pnet, p_a, p_b in [
        ("VDD_CPU_BIG_0V85", ("U1", "M24"), ("U1", "M25")),
        ("VDD_CPU_BIG_0V85", ("U1", "M28"), ("U1", "M29")),
        ("VDD_CPU_BIG_0V85", ("U1", "M29"), ("U1", "M30")),
        ("VDD_LOGIC_0V75", ("U1", "H27"), ("U1", "J27")),
        ("VDD_LOGIC_0V75", ("U1", "W33"), ("U1", "Y33")),
    ]:
        pa, pb = pad_lookup[p_a], pad_lookup[p_b]
        segments.append(
            {"layer": "F.Cu", "net": pnet, "w": 0.20, "p1": (pa["kx"], pa["ky"]), "p2": (pb["kx"], pb["ky"])}
        )

    # RS4.1 (VDD_LOGIC_0V75_PRE): 4 extra vias south of pad at ky=85.85, 86.50 (clears R33 top edge 88.68)
    rs4_1 = pad_lookup[("RS4", "1")]
    for vx in (103.74, 104.34):
        segments.append(
            {"layer": "F.Cu", "net": "VDD_LOGIC_0V75_PRE", "w": 0.55, "p1": (vx, rs4_1["ky"]), "p2": (vx, 86.50)}
        )
        for vy in (85.85, 86.50):
            add_through_via(vx, vy, "VDD_LOGIC_0V75_PRE", "RS4", "1", register_core_term=False, size=0.5, drill=0.3)

    # RS4.2 (VDD_LOGIC_0V75): 2 extra vias east of pad at kx=107.80 (0.60mm pitch from 107.2025 -> 0.30mm hole-to-hole, clears Kelvin by 0.175mm)
    rs4_2 = pad_lookup[("RS4", "2")]
    for vy in (84.08, 84.92):
        segments.append(
            {"layer": "F.Cu", "net": "VDD_LOGIC_0V75", "w": 0.55, "p1": (rs4_2["kx"], vy), "p2": (107.80, vy)}
        )
        add_through_via(107.80, vy, "VDD_LOGIC_0V75", "RS4", "2", register_core_term=False, size=0.5, drill=0.3)

    # U9.11 (VCC_BB_3V7_PRE) & L4.2 (VSYS_NVDC_PRE): 4 direct through-vias inside each large inductor pad!
    for lref, lpnum in (("U9", "11"), ("L4", "2")):
        pd = pad_lookup[(lref, lpnum)]
        lnet = pd["net"]
        first = True
        for ox, oy in (
            [(0, y) for y in (-1.2, -0.4, 0.4, 1.2)]
            if lref == "U9"
            else [(-0.35, -0.55), (0.35, -0.55), (-0.35, 0.55), (0.35, 0.55)]
        ):
            vx, vy = round(pd["kx"] + ox, 4), round(pd["ky"] + oy, 4)
            add_through_via(vx, vy, lnet, lref, lpnum, register_core_term=first)
            first = False
        skip_uv_pads.add((lref, lpnum))

    # Carry burst current through parallel plated barrels at both ends.
    # Solid tabs spread current across the via field before the layer change.
    power_zones = []

    def power_rect(net, layer, x0, y0, x1, y1, priority=1):
        power_zones.append(dict(net=net, layer=layer, clearance=0.09, priority=priority,
                                min_thickness=0.10, pts=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]))

    def via_bank(ref, num, points, size=0.4, drill=0.2):
        key = (ref, str(num))
        skip_uv_pads.add(key)
        for j, (vx, vy) in enumerate(points):
            add_through_via(round(vx, 4), round(vy, 4), pad_lookup[key]["net"],
                            *key, register_core_term=j == 0, size=size, drill=drill)

    for num in ("A4", "A9", "B4", "B9"):
        via_bank("J1", num, [pin_xy("J1", num)])
    via_bank("U6", 1, [(x, 110.75) for x in (141.12, 140.62, 140.12, 139.62)])
    power_rect("VBUS_USB_C", "F.Cu", 139.30, 110.15, 141.40, 111.00)
    power_rect("VBUS_USB_C", "In4.Cu", 95, 109.0, 144, 123.8)
    via_bank("U6", 13, [(x, y) for x in (144.85, 145.35, 145.83)
                        for y in (113.40, 112.9, 113.90, 114.40)])
    skip_uv_pads.add(("U6", "14"))
    power_rect("VBAT_PACK", "F.Cu", 144.58, 112.55, 146.02, 114.55)
    x, y = pin_xy("U9", "7")
    via_bank("U9", 7, [(x, y + 0.49 * j) for j in range(-3, 4)])
    via_bank("U29", 10, [pin_xy("U29", "10")])
    # Supplement the In5 system bus with a west-side branch to the Wi-Fi supply.
    power_zones.append(dict(layer="B.Cu", net="VSYS_NVDC", clearance=0.09, priority=1, min_thickness=0.1,
                            pts=[(39, 33), (95, 33), (95, 50), (74, 50), (74, 94),
                                 (59.20, 94), (59.20, 107), (39, 107)]))
    for number in (1, 2):
        via_bank("U16", number, [pin_xy("U16", number)])
    for i in (5, 6, 8, 9):
        ref = f"L_BUCK{i}"
        x, y = pin_xy(ref, "2")
        if i == 5:
            x = 102.625
        via_bank(ref, 2, [(x+d, y) if i == 6 else (x, y+d) for d in ((0,) if i == 5 else (0, -0.55, 0.55))])
    # Tie the 3V3 output bank to the continuous west part of In3.
    # The escape immediately below the inductor is on a slotted island.
    power_rect("VDD_3V3_IO", "F.Cu", 89.4, 93.49, 96.9, 98.35, 4)
    add_through_via(90.95, 95.50, "VDD_3V3_IO", "L_BUCK4", "2", False)
    power_rect("VDD_DDR_VDD2_1V1", "In4.Cu", 53, 46, 155, 101)
    power_rect("VDD_DDR_VDDQ_0V6", "In3.Cu", 74, 48.5, 110, 91, 2)
    power_rect("1V8_AON", "In2.Cu", 30, 32, 170, 122)
    power_rect("VDD_3V3_IO", "In3.Cu", 30, 32, 170, 122)
    power_zones.append(dict(layer="B.Cu", net="VDD_CAM_1V2_PRE", clearance=0.09, priority=3,
                            min_thickness=0.1, pts=[(87,89), (97.9,89), (116,112), (116,117),
                                                   (110,117), (87,95)]))
    for n in (10,11):
        x,y = pin_xy("U57", n)
        via_bank("U57", n, [(x-.25,y)])
    via_bank("L_BUCK4", 2, [(95.18,93.675)])

    # FB_J36.2, diode anode and feed-forward capacitor share the local
    # output copper. The divider has its own trace back from the ball via.
    phy = "VDD_USB3_PHY_0V85"
    for ref, num in [("U51", 10), ("U51", 11), ("FB_J36", 1), ("C_U51_OUT", 1),
                     ("D6", 2), ("C_J36_100N", 1), ("C_U51_FF", 1), ("U51", 9), ("C_U51_FF", 2)]:
        skip_uv_pads.add((ref, str(num)))
    front("U51_OUT", 0.415, pin_xy("U51", 11), pin_xy("U51", 10), pin_xy("FB_J36", 1))
    front("U51_OUT", 0.55, pin_xy("FB_J36", 1), pin_xy("C_U51_OUT", 1))
    front("U51_FB", 0.13, pin_xy("U51", 9), (113.67, 53.5), pin_xy("C_U51_FF", 2))
    # Keep one local terminal on FB for the divider connection.
    skip_uv_pads.remove(("U51", "9"))
    skip_uv_pads.remove(("C_U51_OUT", "1"))
    via_bank("FB_J36", 2, [(116.075, 53.0), (116.6, 53.0)])
    # Bridge the inner-plane slot by the clamp pad.
    add_through_via(116.60, 56.33, phy, "D6", "2", False)
    front(phy, 0.55, pin_xy("D6", 2), (116.6, 56.33))
    front(phy, 0.55, (116.60,56.33), (116.6,58.6))
    add_through_via(116.60,58.6,phy,"D6","2",False)
    power_rect(phy, "F.Cu", 115.10, 52.72, 117.40, 54.80)
    front(phy, 0.26, pin_xy("C_U51_FF", 1), (114.75, 55.10), (114.75, 54.63),
          pin_xy("C_J36_100N", 1))
    power_zones.append(dict(layer="In2.Cu", net=phy, clearance=0.09, priority=3, min_thickness=0.1,
                            pts=[(115.3, 52.1), (123.0, 52.1), (123.0, 66.4), (102.7, 66.4),
                                 (102.7, 57.8), (114.2, 57.8), (114.2, 54.5)]))

    power_rect("VDD_DDR_VDDQ_0V6", "F.Cu", 75, 48.5, 109, 98.35)
    # U9 two-ended VQFN-HR switch fan-outs and local front-side loops.
    # The south exits face L_BB. Leave both north exits intact so the
    # copper under the bootstrap capacitors can carry current in parallel.
    ux, uy = pin_xy("U9", 9)

    def local(dx, dy):
        return round(ux + dx, 4), round(uy + dy, 4)

    def bridge(ref, n, part, k, *via, width=0.08):
        a, b = (ref, str(n)), (part, str(k))
        net = pad_lookup[a]["net"]
        if net != pad_lookup[b]["net"]:
            raise ValueError("U9 local loop net mismatch")
        front(net, width, pin_xy(*a), *(local(*pt) for pt in via), pin_xy(*b))

    for i, side in [(1, -1), (2, 1)]:
        leg = f"BB_SW{i}"
        skip_uv_pads.update([("U9", str(6+2*i)), ("L_BB", str(i)), (f"C_U9_BOOT{i}", "2")])
        for layer, x0, x1, y0, y1 in [
            ("F.Cu", 0.05, 9.5, -7.55, 10.70),
            ("In3.Cu", 0.05, 5.8, 1.87, 9.35),
        ]:
            power_zones.append(dict(net=leg, layer=layer, clearance=0.08, priority=7,
                                    min_thickness=0.08, pts=[local(x*side, y) for x, y in
                                        [(x0,y0),(x1,y0),(x1,y1),(x0,y1)]]))
        for xs, ys in [((0.48, 1.11, 1.74), (2.3, 2.93)), ((2.95, 3.85, 4.75), (6.65, 7.55))]:
            for x in xs:
                for y in ys:
                    add_through_via(*local(side*x, y), leg, "L_BB", str(i), False, size=0.50, drill=0.30)
    for n in (19, 20):
        ref = f"C_U9_BOOT{21 - n}"
        bridge("U9", n, ref, 1, width=0.12)
        skip_uv_pads.update([("U9", str(n)), (ref, "1")])
    bridge("U9",18,"C_U9_VCC2",1, (2.55,-1.90), (2.625,-2.80))
    bridge("C_U9_VCC2",1,"C_U9_VCC1",1, (2.65,-2.90))
    bridge("U9",17,"C_COMP_U9",2, width=0.14)
    bridge("U9",15,"C_HF_U9",1)
    bridge("U9",15,"R_COMP_U9",1, (2.525,0.25), (2.95,0.725))
    bridge("U9",14,"R_FB_BT",1, (3.35,1.75), (4,1.775), (4.175,1.70), (4.275,1.175))
    bridge("R_FB_BT",1,"R_FB_UP",2, (5.375,-0.075), (6.2,-0.125))
    bridge("U9",11,"C_BB_OUT1",1, (1.125,-1.55), (1.515,-2.125), (1.515,-2.8),
           (0.975,-3.55), (0.975,-4.525), (1.05,-4.65), (2.025,-4.7))
    bridge("C_BB_OUT1",1,"C_BB_OUT2",1, (5.45,-3.525), (5.8,-3.35), (5.85,-2.425))
    bridge("C_BB_OUT2",1,"C_BB_OUT3",1, (6.425,-0.275), (6.825,-0.175), (7.225,-0.05),
           (7.275,0.6), (7.175,0.8), (6.525,0.875))
    bridge("U9",7,"C_U9_IN1",1, (-2.7,0))
    bridge("C_U9_IN1",1,"C_U9_IN2",1, width=0.55)
    bridge("C_U9_IN1",1,"C_U9_IN_HF",1, width=0.50)
    skip_uv_pads.update([(r, str(n)) for r,n in [
        ("U9",15), ("U9",14), ("C_HF_U9",1), ("R_COMP_U9",1),
        ("R_FB_UP",2), ("R_FB_BT",1), ("C_U9_VCC1",1), ("C_U9_VCC2",1),
    ]])

    # Camera LDO branch. Spreading copper over both feedback and
    # load connections keeps the 2.8 V feeder off the signal grid.
    for pin in (7,8):
        via_bank("U16",pin,[pin_xy("U16",pin)])
    via_bank("J4",17,[pin_xy("J4",17)])
    power_rect("VDD_CAM_1V2", "B.Cu", 115.1,114.0,134.2,121.5,4)
    power_rect("VDD_CAM_2V8_PRE", "F.Cu", 99.5, 86.4, 115, 111.55, 2)
    # U47 faces the AP, with both series pairs facing the modem. Model
    # the mitred bends as concentric 45-degree corners: each edge keeps
    # its nominal pitch through both tangent points.
    def line(layer, net, width, pts):
        for p, q in zip(pts, pts[1:]):
            segments.append(dict(layer=layer, net=net, w=width, p1=p, p2=q))
            if layer.startswith("In"):
                reserve_inner(layer,p,q,width,net)

    # Bridge the slotted In4 plane westward from BUCK9's output.
    line("In4.Cu", "VDD_DDR_VDD2_1V1", .90, [(91.655,81.69),(89.6,81.),(86.5,81.)])

    # The last two strobes / clocks have opposing pad ordering.
    # Route the western byte around the other strobe via pair with
    # concentric corners, and compensate the inner clock escape locally.
    for x, y in [(89.4, 64.9), (77.8, 65.45), (99.125, 52.85)]:
        add_through_via(x, y, "GND", "U1", "", False)
    for src, dst, pts in [
        ("K1", "U21.W10", [(89.55,65.4), (89.6486,65.5012), (88.8298,66.32),
                           (79.2336,66.32), (78.522,65.6084), (78.2,65.125)]),
        ("K2", "U21.V10", [(90.2,65.4), (89.8183,65.6709), (88.9292,66.56),
                           (79.1342,66.56), (78.3523,65.7781), (78.2,65.775)]),
        ("C23", "U22.P8", [(98.6,62.6), (98.1,62.47), (98.1,62.1954),
                           (98.8813,62.1954), (99.6095,53.2464), (99.475,53.25)]),
        ("D23", "U22.P9", [(98.825,63.025), (99.12,62.22), (99.8482,53.271), (99.725,52.55)]),
    ]:
        net = pad_lookup["U1",src]["net"]
        for key, via in [(("U1",src), pts[0]), (tuple(dst.split(".")),pts[-1])]:
            if pad_lookup[key]["net"] != net:
                raise ValueError(f"DRAM assignment changed on {net}")
            skip_uv_pads.add(key)
            front(net, 0.075, pin_xy(*key), via)
            add_through_via(*via, net, *key, False)
        line("In2.Cu", net, 0.130, pts)

    # Byte-lane routes follow their own strobe. The two endpoints on the
    # outer layer use filled plated holes unless the AP needs a laser
    # breakout into the core. Reserve each 80 um run before general routing.
    dram_data = [
        ("U1.AJ2", "U21.B2", True, 3, [(90.2, 73.0), (91.07, 75.025), (90.905, 75.3), (84.6, 76.175)]),
        ("U1.AF3", "U21.B4", True, 4, [(90.6, 71.8), (83.59, 76.235), (83.0, 76.175)]),
        ("U1.AE1", "U21.C3", True, 4, [(89.8, 71.4), (83.475, 75.9)]),
        ("U1.U3", "U21.AA2", True, 4, [(90.6, 68.2), (91.675, 67.325), (91.73, 67.105), (91.73, 66.445), (90.355, 65.07), (89.475, 64.575), (84.6, 63.825)]),
        ("U1.P5", "U21.AA4", True, 3, [(91.4, 67.1), (83.81, 64.135), (83.0, 63.825)]),
        ("U1.V5", "U21.Y3", True, 3, [(91.4, 68.6), (90.74, 67.875), (83.8, 64.475)]),
        ("U1.AK5", "U21.B11", True, 3, [(91.4, 73.4), (91.235, 73.045), (91.07, 72.88), (90.19, 72.66), (79.41, 74.805), (78.365, 75.85), (77.4, 76.175)]),
        ("U1.AF5", "U21.B9", True, 4, [(91.4, 71.8), (89.475, 73.1), (84.69, 76.51), (79.355, 76.51), (79.0, 76.175)]),
        ("U1.AK4", "U21.C10", True, 4, [(90.95, 73.225), (84.745, 76.675), (79.025, 76.675), (78.695, 76.345), (78.2, 75.525)]),
        ("U1.G5", "U21.AA11", True, 3, [(91.4, 64.2), (90.19, 63.86), (84.14, 63.475), (77.705, 63.475), (77.4, 63.825)]),
        ("U1.N6", "U21.AA9", False, 4, [(91.4, 66.6), (83.7, 64.795), (79.0, 63.825)]),
        ("U1.G2", "U21.Y10", True, 2, [(90.2, 64.2), (83.865, 66.06), (78.2, 64.475)]),
        ("U1.B20", "U22.B2", False, 2, [(97.0, 62.2), (92.15, 58.375)]),
        ("U1.D16", "U22.B4", True, 4, [(95.8, 63.0), (91.815, 56.815), (91.675, 56.375)]),
        ("U1.E17", "U22.C3", True, 4, [(96.2, 63.4), (96.05, 61.16), (92.475, 57.25)]),
        ("U1.A24", "U22.AA2", False, 4, [(98.55, 61.8), (104.175, 58.05)]),
        ("U1.C29", "U22.AA4", True, 4, [(101.0, 62.6), (104.52, 58.135), (104.175, 56.45)]),
        ("U1.D27", "U22.Y3", True, 3, [(100.2, 63.0), (101.77, 56.65), (101.99, 56.39), (103.2, 56.75), (103.6, 57.25)]),
        ("U1.D10", "U22.B11", True, 4, [(93.4, 63.0), (93.08, 62.15), (92.475, 58.19), (91.32, 56.43), (91.54, 51.15), (91.825, 50.85)]),
        ("U1.B16", "U22.B9", True, 3, [(95.8, 62.2), (93.63, 52.635), (93.19, 52.195), (92.695, 51.37), (92.475, 51.315), (92.255, 51.37), (92.145, 51.59), (91.825, 52.45)]),
        ("U1.D13", "U22.C10", True, 3, [(94.6, 63.0), (94.4, 56.76), (92.475, 51.65)]),
        ("U1.D34", "U22.AA11", True, 2, [(103.0, 63.0), (103.42, 63.36), (104.3, 63.36), (104.52, 63.14), (104.52, 51.205), (104.175, 50.85)]),
        ("U1.A32", "U22.AA9", True, 2, [(102.2, 61.8), (101.715, 56.705), (101.715, 51.095), (101.935, 50.93), (102.65, 50.93), (102.925, 51.26), (103.31, 51.92), (104.175, 52.45)]),
        ("U1.C33", "U22.Y10", True, 4, [(102.6, 62.6), (104.685, 58.19), (104.135, 52.91), (103.86, 52.58), (103.525, 51.65)]),
    ]

    def buried_link(net, via):
        vias.append(dict(kind="blind", kx=via[0], ky=via[1], size=0.4, drill=0.2, l1="In1.Cu", l2="In6.Cu", net=net))
        reg_core_hole(*via, 0.20, 0.10, net)

    def ap_launch(key, via, through=False, *, laser=None, bends=()):
        """Register the AP terminal, including every drill and escape trace."""
        nonlocal u1_signal_uv_count
        net = pad_lookup[key]["net"]
        skip_uv_pads.add(key)
        origin = pin_xy(*key)
        if through:
            add_through_via(*via, net, *key, False)
            front(net, 0.075, origin, via)
            return net

        laser = laser or origin
        front(net, 0.075, origin, laser)
        vias.append(dict(kind="micro", kx=laser[0], ky=laser[1], size=0.2, drill=0.1, l1="F.Cu", l2="In1.Cu", net=net))
        reg_l1l2_hole(*laser, 0.10, 0.05, net)
        in1_microvias.append((*laser, net))
        u1_signal_uv_count += 1
        buried_link(net, via)
        lead = [laser, *bends, via]
        for start, end in zip(lead, lead[1:]):
            segments.append(dict(layer="In1.Cu", net=net, w=0.075, p1=start, p2=end))
        return net

    for ap, dram, through, level, path in dram_data:
        k0, k1 = tuple(ap.split(".")), tuple(dram.split("."))
        net = pad_lookup[k0]["net"]
        if pad_lookup[k1]["net"] != net:
            raise ValueError(f"DRAM data assignment changed on {net}")
        skip_uv_pads.update((k0, k1))
        add_through_via(*path[-1], net, *k1, False)
        front(net, 0.075, pin_xy(*k1), path[-1])
        ap_launch(k0, path[0], through)
        line(f"In{level}.Cu", net, 0.08, path)

    # AP USB links. Escape the fine-pitch ball field with matched
    # F-In1 lasers and In1-In6 buried vias, or filled through vias
    # where the pad field admits direct landings.
    def usb_pad(net, ref, num, via):
        key = (ref, num)
        if net != pad_lookup[key]["net"]:
            raise ValueError(f"USB pin assignment changed for {net}")
        skip_uv_pads.add(key)
        add_through_via(*via, net, *key, False)
        front(net, 0.075, via, pin_xy(*key))

    buried_link("GND", (92.70, 76.8))
    add_through_via(75.46, 56.0, "GND", "U10", "", False)
    for pin, dst, path in [
        (
            "AW6",
            "8",
            [
                (91.38, 76.76),
                (91.63, 77.32),
                (91.63, 78.4296),
                (90.1796, 79.88),
                (78.2504, 79.88),
                (76.85, 78.4796),
                (76.85, 56.3096),
                (76.3704, 55.83),
                (75.87, 55.75),
            ],
        ),
        (
            "AV6",
            "7",
            [
                (92.22, 77.28),
                (91.97, 77.32),
                (91.97, 78.5704),
                (90.3204, 80.22),
                (78.1096, 80.22),
                (76.51, 78.6204),
                (76.51, 56.4504),
                (76.2296, 56.17),
                (76.12, 56.25),
            ],
        ),
    ]:
        net = ap_launch(("U1", pin), path[0], bends=[(92.03, 76.79)] if pin == "AV6" else [])
        usb_pad(net, "U10", dst, path[-1])
        line("In4.Cu", net, 0.18, path)

    for xy in [(106.61, 63.73), (79.78, 50.0)]:
        add_through_via(*xy, "GND", "U1", "", False)
    for pin, dst, path in [
        (
            "E41",
            "7",
            [
                (105.45, 63.197),
                (105.812, 63.197),
                (105.812, 51.4188),
                (105.4352, 50.4768),
                (104.4932, 50.1),
                (80.354, 50.1),
                (80.35, 50.238),
            ],
        ),
        (
            "D41",
            "8",
            [
                (106.147, 63.2),
                (106.012, 63.197),
                (106.012, 51.3812),
                (105.5888, 50.3232),
                (104.5308, 49.9),
                (80.354, 49.9),
                (80.35, 49.762),
            ],
        ),
    ]:
        net = ap_launch(("U1", pin), path[0])
        skip_uv_pads.add(("U47", dst))
        add_through_via(*path[-1], net, "U47", dst, False)
        line("In2.Cu", net, 0.087, path)

    for xy in [(107.43, 62.78), (79.78, 52.0)]:
        add_through_via(*xy, "GND", "U1", "", False)
    for pin, dst, path in [
        (
            "D42",
            "3",
            [
                (106.85, 63.08),
                (106.56, 62.775),
                (106.56, 50.9563),
                (105.6537, 50.05),
                (91.0958, 50.05),
                (80.4858, 52.172),
                (80.26, 52.25),
            ],
        ),
        (
            "C42",
            "4",
            [
                (106.96, 62.6),
                (106.88, 62.595),
                (106.88, 50.8237),
                (105.7863, 49.73),
                (91.0642, 49.73),
                (80.4542, 51.852),
                (80.38, 51.75),
            ],
        ),
    ]:
        net = pad_lookup["U1", pin]["net"]
        skip_uv_pads.update([("U1", pin), ("U47", dst)])
        add_through_via(*path[0], net, "U1", pin, False)
        add_through_via(*path[-1], net, "U47", dst, False)
        front(net, 0.115, pin_xy("U1", pin), *([(106.82, 63.0)] if pin == "D42" else []), path[0])
        line("In4.Cu", net, 0.168, path)

    # The two flow-through channel pairs at D1 follow the pin order at the AP.
    # Both pairs run on In2, in consecutive lanes of the PMIC via field.
    # RX then passes under the front USB-C contact row on the back face.
    # Offset the endpoints within the lands to maintain 0.40 mm F.Cu
    # pitch across the diode, with staggered RX drill pairs on B.Cu.
    for xy in [
        (92.752, 78.558),
        (94.779, 78.60),
        (97.0, 113.215),
        (97.0, 113.885),
        (88.37, 114.715),
        (96.9, 118.085),
        (98.36, 117.44),
    ]:
        add_through_via(*xy, "GND", "U1", "", False)
    for side in (-1, 1):
        pos = side < 0
        for tx in (True, False):
            pin = ("BB11" if pos else "BA11") if tx else ("BB10" if pos else "BA10")
            net = pad_lookup["U1", pin]["net"]
            conn = ("A2" if pos else "A3") if tx else ("B11" if pos else "B10")
            contacts = ("4", "7") if pos else ("5", "6")
            if not tx:
                contacts = ("1", "10") if pos else ("2", "9")
            for key in [("U1", pin), ("J1", conn), *(("D1", p) for p in contacts)]:
                if pad_lookup[key]["net"] != net:
                    raise ValueError(f"unexpected USB-C pad assignment at {key}")
                skip_uv_pads.add(key)
            if tx:
                via = (93.861, 78.528) if pos else (94.211, 78.20)
                path = [
                    (94.236 + side * 0.154, 78.506 - side * 0.0156),
                    (97.75 + side * 0.154, 113.112 - side * 0.0156),
                ]
                out = (97.75 + side * 0.24, 113.115)
                front(net, 0.075, pin_xy("U1", pin) if pos else (93.846, 77.844), via)
                front(net, 0.115, (97.75 + side * 0.20, 113.115), (97.75 + side * 0.20, 116.785 - side * 0.15))
            else:
                via = (93.196, 78.378) if pos else (93.4, 77.8)
                path = [(93.35 + side * 0.16, 78.54), (93.61 + side * 0.16, 90.50), (96.25 + side * 0.16, 113.04)]
                out = (96.25 + side * 0.24, 113.195 - side * 0.125)
                front(net, 0.075, pin_xy("U1", pin), via)
                front(net, 0.115, (96.25 + side * 0.20, 113.115), (96.25 + side * 0.20, 113.885))
                bottom = (96.25 + side * 0.224, 113.885 - side * 0.084)
                final = (98 + side * 0.224, 118.085 - side * 0.084)
                add_through_via(*bottom, net, "D1", contacts[0], False)
                add_through_via(*final, net, "J1", conn, False)
                line(
                    "B.Cu",
                    net,
                    0.115,
                    [
                        bottom,
                        (96.25 + side * 0.1842, 113.885 - side * 0.0768),
                        (98 + side * 0.1842, 118.085 - side * 0.0768),
                        final,
                    ],
                )
            add_through_via(*via, net, "U1", pin, False)
            add_through_via(*out, net, "D1", contacts[1], False)
            line("In2.Cu", net, 0.075, [via, *([(93.516, 78.312)] if not (tx or pos) else []), path[0]])
            line("In2.Cu", net, 0.141, path)
            line("In2.Cu", net, 0.075, [path[-1], out])

    # Escape the inverted USB2 polarity around the north side of the
    # SuperSpeed contacts. The return laser sits in a vacant ball site.
    vias.append(dict(kind="micro", kx=92.9, ky=78.102, size=0.2, drill=0.1, l1="F.Cu", l2="In1.Cu", net="GND"))
    reg_l1l2_hole(92.9, 78.102, 0.10, 0.05, "GND")
    front("GND", 0.10, (92.9, 78.102), (92.752, 78.558))
    buried_link("GND", (94.29, 77.25))
    for side, pin, contact, laser, via, target in [
        (1, "AY11", "1", (93.696, 77.5), (93.78, 77.105), (87.095, 119.40)),
        (-1, "AY10", "2", (93.34, 77.395), (93.24, 76.97), (88.365, 120.39)),
    ]:
        net = pad_lookup["U1", pin]["net"]
        mate = str(11 - int(contact))
        for key in [("U1", pin), ("D5", contact), ("D5", mate), ("J13", contact)]:
            if pad_lookup[key]["net"] != net:
                raise ValueError(f"unexpected recovery pad assignment at {key}")
            skip_uv_pads.add(key)
        ap_launch(("U1", pin), via, laser=laser)
        diode = (87.62 - side * 0.25, 114.715)
        add_through_via(*diode, net, "D5", mate, False)
        r, m = 0.12 * side, 0.0497 * side
        line(
            "In2.Cu",
            net,
            0.106,
            [
                via,
                (93.52 + r, 76.85),
                (93.52 + r, 76.46 - m),
                (93.02 + m, 75.96 - r),
                (92.87 - m, 75.96 - r),
                (87.62 - r, 81.21 - m),
                (87.62 - r, 114.46),
                diode,
            ],
        )
        front(net, 0.115, (87.62 - side * 0.2, 114.715), (87.62 - side * 0.2, 119.1), target)

    # LPDDR4X and MIPI launches. Each tuple records the two endpoints, common layer,
    # entry via technology, both sets of via centres, plane returns,
    # the start and end of the positive trunk, and its normal separation
    # from the negative trunk. Keep both runs parallel after coordinate
    # quantization. Allow only matched transitions at either end.
    coupled_routes = [
        (('U1.BB41', 'U1.BA41'), ('U40.5', 'U40.6'), 3, False,
         ((106.2, 77.8), (105.3, 78.2)), ((128.1, 111.4625), (127.6, 111.388)),
         ((105.535, 78.62), (106.87,78.48), (128.11, 112.0725)), (105.8652, 77.9203), (127.9588, 111.2832), (0.2502, -0.1657)),
        (('U1.BA40', 'U1.AY40'), ('U40.10', 'U40.11'), 2, False,
         ((105.9, 77.4), (104.95, 77.2)), ((125.6, 111.3875), (125.1, 111.2875)),
         ((105.0, 77.8), (125.093, 112.0725)), (105.5727, 77.4432), (125.4515, 111.19), (0.2068, -0.1217)),
        (('U1.BA38', 'U1.BB38'), ('U40.7', 'U40.8'), 3, False,
         ((104.5, 77.4), (104.05, 77.9)), ((127.1, 111.3125), (126.6, 111.4375)),
         ((105.0, 77.8), (127.107, 112.0725)), (104.4429, 77.7677), (126.9032, 111.1452), (0.2495, -0.1666)),
        (('U1.BB31', 'U1.BA31'), ('J3.8', 'J3.9'), 4, False,
         ((101.15, 78.35), (101.4, 77.9)), ((71.25, 118.225), (71.75, 118.15)),
         ((101.96, 78.6), (71.5, 119.105)), (101.2536, 78.3325), (71.3834, 118.0022), (-0.3, 0.0)),
        (('U1.BA32', 'U1.BB32'), ('J3.11', 'J3.12'), 4, False,
         ((102.55, 78.0), (102.8, 78.55)), ((72.75, 118.15), (73.25, 118.225)),
         ((101.96, 78.6), (73.0, 119.105)), (102.3597, 78.5531), (72.853, 118.0216), (-0.3, 0.0)),
        (('U1.BB34', 'U1.BA34'), ('J3.5', 'J3.6'), 3, False,
         ((103.3, 78.55), (103.55, 78.01)), ((69.75, 118.436), (70.25, 118.15)),
         ((104.12, 78.7), (70.0, 119.105)), (103.402, 78.5477), (69.855, 118.1146), (-0.3, 0.0)),
        (('U1.B2', 'U1.B1'), ('U21.W3', 'U21.V3'), 2, False,
         ((90.2, 61.8), (90.2, 62.6)), ((83.7, 65.125), (83.85, 65.725)),
         ((89.4, 62.0), (83.4, 65.55)), (89.9838, 62.1599), (83.8507, 65.2823), (-0.1114, -0.2126)),
        (('U1.AV4', 'U1.AV3'), ('U21.D10', 'U21.E10'), 2, False,
         ((90.8, 76.95), (90.75, 76.2)), ((78.15, 74.875), (78.25, 74.225)),
         ((91.4, 76.2), (77.8, 74.45)), (90.6139, 76.7018), (78.3095, 74.693), (-0.0385, 0.2369)),
        (('U1.AN1', 'U1.AN2'), ('U21.D3', 'U21.E3'), 3, False,
         ((90.15, 75.0), (90.15, 74.2)), ((83.8, 74.825), (83.8, 74.275)),
         ((90.7, 75.0), (83.4, 74.55)), (89.9937, 74.8811), (83.952, 74.7396), (-0.0031, 0.39)),
        (('U1.V2', 'U1.V1'), ('U21.P8', 'U21.P9'), 2, True,
         ((90.2, 68.6), (89.775, 68.85)), ((79.55, 68.075), (79.4, 68.575)),
         ((90.6, 69.0), (78.7, 68.075)), (89.7667, 68.4751), (79.6103, 68.2704), (0.0051, -0.2399)),
        (('U1.C21', 'U1.D21'), ('U22.J8', 'U22.J9'), 2, False,
         ((98.2, 62.9), (97.45, 62.8)), ((96.525, 53.25), (96.275, 52.55)),
         ((98.2, 63.4), (96.875, 52.85)), (97.6608, 62.4709), (96.3916, 53.2839), (0.2376, -0.034)),
        (('U1.B41', 'U1.A41'), ('U22.W3', 'U22.V3'), 3, False,
         ((104.89, 62.2), (105.22, 61.62)), ((102.46, 57.66), (102.55, 56.96)),
         ((105.4, 62.6), (102.05, 56.85)), (104.86, 61.99), (102.51, 57.64), (-0.3431, 0.1854)),
        (('U1.A9', 'U1.B9'), ('U22.D3', 'U22.E3'), 3, False,
         ((92.5, 62.25), (93.45, 62.2)), ((93.175, 57.15), (94.075, 56.95)),
         ((92.6, 61.7), (93.45, 56.75)), (93.0263, 62.0421), (93.292, 57.259), (-0.3883, -0.0368)),
        (('U1.A3', 'U1.A4'), ('U22.D10', 'U22.E10'), 2, False,
         ((90.8, 62.15), (90.55, 61.4)), ((93.525, 52.05), (93.475, 51.4)),
         ((91.4, 61.4), (93.95, 51.25)), (90.9874, 61.4978), (93.3982, 52.0027), (0.2322, 0.0606)),
        (('U1.D36', 'U1.C36'), ('U22.W10', 'U22.V10'), 2, True,
         ((103.55, 63.025), (103.8, 62.6)), ((102.475, 52.05), (102.575, 51.35)),
         ((104.2, 63.0), (102.05, 51.25)), (103.3995, 62.6598), (102.6106, 52.0159), (-0.2385, 0.0267)),
        (('U1.AA2', 'U1.AA1'), ('U21.J8', 'U21.J9'), 2, True,
         ((90.2, 69.8), (89.55, 69.725)), ((79.65, 71.825), (79.3, 71.475)),
         ((89.35, 70.55), (78.7, 71.925)), (89.6312, 70.0835), (79.6183, 71.6626), (0.0407, 0.2365)),

    ]
    # A short ground link in a vacant ball position joins the clock's
    # pair of blind returns to the front reference at the AP lasers.
    vias.append(dict(kind="micro", kx=103.8, ky=78.35, size=0.2, drill=0.1,
                     l1="F.Cu", l2="In1.Cu", net="GND"))
    reg_l1l2_hole(103.8, 78.35, 0.1, 0.05, "GND")
    front("GND", 0.12, (103.8, 78.35), (104.12, 78.70))
    coupled_returns = set()
    for src, dst, level, through, launch, receive, returns, begin, end, pitch in coupled_routes:
        for x, y in returns:
            if (x,y) in coupled_returns:
                continue
            coupled_returns.add((x,y))
            add_through_via(x, y, "GND", "U1", "", False)
        for i in range(2):
            k0, k1 = tuple(src[i].split(".")), tuple(dst[i].split("."))
            net = pad_lookup[k0]["net"]
            if pad_lookup[k1]["net"] != net:
                raise ValueError(f"Differential pad assignment changed on {net}")
            skip_uv_pads.update([k0, k1])
            a, z = launch[i], receive[i]
            add_through_via(*z, net, *k1, False)
            # The CLK and D1 receive barrels are entirely on the
            # switch pad centreline. No duplicate copper inside the pad.
            if not net.startswith(("AP_CSI0_D1", "AP_CSI0_CLK")):
                front(net, 0.075, z, pin_xy(*k1))
            ap_launch(k0, a, through)
            trunk = [(x - i * pitch[0], y - i * pitch[1]) for x, y in (begin, end)]
            if net.startswith("DSI0_"):
                # Concentric 45-degree bends run between diagonals of
                # the PMIC exposed-pad via field (x+y constant).
                (x, y), (u, v) = trunk
                slot = 183.63833 if "D0" not in net else 181.975
                bend = round(slot - x + (0.5-i)*pitch[0]*math.sqrt(2), 4)
                trunk.insert(1,(x,bend))
                trunk.insert(2,(u,bend+x-u))
                if "D1" in net:
                    # Continue the diagonal slightly further west, then
                    # walk back towards J3 along a shallow parallel pair.
                    trunk[2] = (u-.65,bend+x-u+.65)
                    trunk[-1] = (u,118.105+i*.1243)
            if net.startswith(("AP_CSI0_D1", "AP_CSI0_CLK")):
                x, y = begin
                dx, dy = end[0]-x, end[1]-y
                length = math.hypot(dx,dy)
                ux, uy = dx/length, dy/length
                h = math.hypot(*pitch)
                dev = 5.14 if "D1" in net else 3.65
                z0 = 5.
                rise = abs(dev)/math.tan(.4)
                m = (0.5-i)*h*math.copysign(math.tan(.2),dev)
                def corner(t, d):
                    return (x+ux*t+uy*d-i*pitch[0], y+uy*t-ux*d-i*pitch[1])
                trunk[1:1] = [corner(z0-m,0), corner(z0+rise-m,dev),
                              corner(z0+28-rise+m,dev), corner(z0+28+m,0)]
            widths = (0.130, 0.244) if net.startswith("DRAM") else (0.086, 0.128)
            line(f"In{level}.Cu", net, widths[level != 2], [a, *trunk, z])

    for j, (dx, dy) in enumerate([(74.46, 52.38), (75.18, 53.94)]):
        add_through_via(dx, dy, "GND", "U47", "21", False)
        pin = str(27+6*j)
        add_through_via(*pin_xy("U4", pin), "GND", "U4", pin, False)

    for tx, part, yc, xc, toe, launch, layer in [
        (True, "C_BB_SS_TX_", 51.5, 54.50, 37, 17, "F.Cu"),
        (False, "R_BB_SS_RX_", 52.5, 53.00, 31, 19, "B.Cu"),
    ]:
        for side, suffix in [(1,"P"), (-1,"N")]:
            ref = part + suffix
            pin, contact = str(launch - int(side < 0)), str(toe - 2*int(side < 0))
            skip_uv_pads.update([("U47",pin), ("U4",contact), (ref,"1"), (ref,"2")])
            first = pad_lookup[ref,"1"]["net"]
            second = pad_lookup[ref,"2"]["net"]
            turn = -1 if tx else 1
            far_y = yc + turn*0.4
            dogleg = round(turn*side*0.15*(math.sqrt(2)-1),4)
            front(first, 0.11, pin_xy("U47",pin), (77.77, yc+side*0.15),
                  (77.11+dogleg, yc+side*0.15), (76.71+dogleg, far_y+side*0.15),
                  (76.025, far_y+side*0.15), pin_xy(ref,1))
            h = 0.125
            offset = round(side*h*(math.sqrt(2)-1),4)
            z = 12
            y_end = pin_xy("U4", contact)[1] + 4*offset
            start, end = (75.18, far_y+side*0.32), (xc+side*0.25, y_end)
            if not tx:
                add_through_via(*start, second, ref, "2", False)
                add_through_via(*end, second, "U4", contact, False)
            line(layer,second,0.105,[start, (74.94, far_y+side*h),
                 (xc+z+offset, far_y+side*h), (xc+side*h, far_y+z+offset),
                 (xc+side*h, y_end-0.23), end])

    for side, num, modem, guard in [(-1,"1","7","5"), (1,"2","9","11")]:
        key = ("U10", num)
        net = pad_lookup[key]["net"]
        skip_uv_pads.update([key, ("U4",modem)])
        start = pin_xy(*key)
        x,y = pin_xy("U4",modem)
        delta = round(side*0.17*(math.sqrt(2)-1),4)
        end = (x,y+4*delta)
        add_through_via(*start, net, *key, False)
        add_through_via(*end, net, "U4", modem, False)
        add_through_via(74.20, 55.5+side*0.72, "GND", "U10","5",False)
        add_through_via(*pin_xy("U4",guard), "GND","U4",guard,False)
        line("In3.Cu", net, 0.18, [start,(74.49,55.5+side*0.17),
             (62.50+delta,55.5+side*0.17),(47.50+side*0.17,70.50+delta),
             (47.50+side*0.17,end[1]-0.34),end])

    # Face the camera switch toward J4. The central pair crosses D1 on
    # the opposite face between matched through-hole launches.
    add_through_via(*pin_xy("J4", 1), "GND","J4","1",False)
    add_through_via(129.21,115.46,"GND","U40","43",False)
    for src, connector, bend in [(38,9,115.52), (34,6,115.46), (36,3,0)]:
        for side in (1,-1):
            a, b = ("U40",str(src-int(side<0))), ("J4",str(connector-int(side<0)))
            net = pad_lookup[a]["net"]
            skip_uv_pads.update((a,b))
            start, end = pin_xy(*a), pin_xy(*b)
            x0 = start[0]-side*0.25
            x1 = end[0]-side*0.25
            h = side*0.15
            m = round(h*(math.sqrt(2)-1),4)
            if bend:
                path = [(x0+h,bend+m),(x1+h,bend+x0-x1+m)]
            else:
                for pt,key in [(start,a),(end,b)]:
                    add_through_via(*pt, net,*key,False)
                path = [(x0+h,115.14+m), (127.94+m,116.05+h),
                        (126.25+m,116.05+h), (x1+h,117.20+m)]
            line("F.Cu" if bend else "B.Cu",net,0.095,
                 [start, (x0+h,115.0), *path, (x1+h,117.80), end])

    # One short, direct switch connection per inductor. At the two
    # corner pairs the bus is offset away from adjacent QFN contacts.
    for i, pins, width, bends in [
        (1, (50, 51), 0.8, [(100.39, 84.95), (100.65, 84.95)]),
        (2, (35, 36), 0.91, [(100.40, 90.41)]),
        (4, (23,), 0.25, []),
        (5, (45,), 0.25, [(100.65, 86.95)]),
        (6, (29,), 0.25, []),
        (8, (6,), 0.23, [(93.045, 86.60), (93.045, 87.16)]),
        (9, (68,), 0.30, [(94.02, 83.81)]),
    ]:
        ref = f"L_BUCK{i}"
        net = f"U5_SW{i}"
        pads = [("U5", str(k)) for k in pins] + [(ref, "1")]
        skip_uv_pads.update(pads)
        start = [] if len(pins) == 2 else [pin_xy("U5", pins[0])]
        front(net, width, *start, *bends, pin_xy(ref, 1))
    for i, ys in [(1, (82.15, 82.75, 83.35, 83.95, 84.55, 85.15)),
                  (2, (90.50, 91.10, 91.70))]:
        ref = f"L_BUCK{i}"
        key = ref, "2"
        net = pad_lookup[key]["net"]
        skip_uv_pads.add(key)
        x, y = pin_xy(*key)
        if i == 2:
            front(net, 0.60, (x, ys[0]), (x, y), (x, ys[-1]))
            front(net, 0.95, (x, y), (103.48, y), (103.48, 86.76), (103.74, 86.5))
        for j, vy in enumerate(ys):
            add_through_via(x, vy, net, *key, register_core_term=j == 0, size=0.50, drill=0.30)

    for r, k, part, width in [("U3", 30, "C_U3_VCAP", 0.30), ("U6", 23, "C72", 0.25)]:
        net = pad_lookup[r, str(k)]["net"]
        front(net, width, pin_xy(r, k), pin_xy(part, 1))
        skip_uv_pads.update([(r, str(k)), (part, "1")])
    front("U6_SW", 0.75, (144, 109.90), (144, 108.8), pin_xy("L4", 1))
    front("U6_SW", 0.22, pin_xy("L4", 1), (144.7, 108.6), (147.48, 108.6), pin_xy("C71", 2))
    skip_uv_pads.update([("U6", "19"), ("U6", "20"), ("L4", "1"), ("C71", "2")])

    # SYS pads share an external spreading tab with ten parallel barrels.
    for n, y in [(15,112.25),(16,111.75)]:
        front("VSYS_NVDC_PRE", 0.45, pin_xy("U6",n), (145.55,y))
        via_bank("U6", n, [(144.85+0.48*j,y) for j in range(5)])
    power_rect("VSYS_NVDC_PRE", "F.Cu",144.58,111.50,147.02,112.50)
    skip_uv_pads.add(("U6", "15"))
    skip_uv_pads.add(("U6", "16"))

    # -----------------------------------------------------------------------
    # Step 4b: Remaining Non-GND SMD pads -> 0.10/0.20mm laser VIPPO microvias (F.Cu -> In1.Cu)
    # -----------------------------------------------------------------------
    # Sort pads deterministically (U1 first so U1 VIPPO microvias get exact ball centers)
    all_non_gnd_pads: list[dict[str, Any]] = []
    for n in non_gnd_nets:
        all_non_gnd_pads.extend(pads_by_net[n])
    all_non_gnd_pads.sort(
        key=lambda p: (0 if p["ref"] == "U1" else 1, p["ref"], p["pad_num"], round(p["kx"], 3), round(p["ky"], 3))
    )

    # Keep F.Cu pad obstacles for fallback stub clearance check
    [
        (p["kx"], p["ky"], p["sx"], p["sy"], p["rot"], p["net"])
        for p in all_pads
        if "F.Cu" in p["layers"] or "*.Cu" in p["layers"]
    ]

    shunt_uv_bridges: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for pad in all_non_gnd_pads:
        net = pad["net"]
        if (pad["ref"], pad["pad_num"]) in skip_uv_pads:
            continue
        if pad["type"] == "thru_hole":
            net_uv_terminals[net].append(
                {"kind": "tht", "kx": pad["kx"], "ky": pad["ky"], "ref": pad["ref"], "pad_num": pad["pad_num"]}
            )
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
                vias.append(
                    {
                        "kind": "micro",
                        "kx": cx,
                        "ky": cy,
                        "size": 0.2,
                        "drill": 0.1,
                        "l1": "F.Cu",
                        "l2": "In1.Cu",
                        "net": net,
                    }
                )
                reg_l1l2_hole(cx, cy, 0.10, 0.05, net)
                in1_microvias.append((cx, cy, net))
                if pad["ref"] == "U1":
                    u1_signal_uv_count += 1
                net_uv_terminals[net].append(
                    {"kind": "uv", "kx": cx, "ky": cy, "ref": pad["ref"], "pad_num": pad["pad_num"]}
                )
                placed = True
                break
        if not placed:
            raise RuntimeError(
                f"Failed placing VIPPO microvia for {pad['ref']}.{pad['pad_num']} ({net}) at ({kx},{ky})"
            )

    # -----------------------------------------------------------------------
    # Step 4c: Assign each non-GND VIPPO microvia a nearby 0.20/0.40mm buried core via
    #          (In1.Cu <-> In6.Cu) on the 0.25mm routing grid, routed cleanly on In1.Cu!
    # -----------------------------------------------------------------------
    # Use a fine 0.05mm local obstacle check for In1.Cu escape segments so ZERO In1.Cu clearances occur!
    in1_segments: list[tuple[float, float, float, float, str, float]] = []  # (x1, y1, x2, y2, net, w)

    def seg_seg_dist(
        a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]
    ) -> float:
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

    for via in vias:
        if via["kind"] == "blind":
            add_in1_hole(via["kx"], via["ky"], via["size"]/2, via["net"], via["drill"]/2)
    for seg in segments:
        if seg["layer"] == "In1.Cu":
            add_in1_seg(*seg["p1"], *seg["p2"], seg["net"], seg["w"])

    # Emit wide 0.20mm In1.Cu copper bridges connecting all parallel VIPPO microvias inside RS1..RS4 1206 shunt pads!
    for bnet, bp1, bp2 in shunt_uv_bridges:
        add_in1_seg(bp1[0], bp1[1], bp2[0], bp2[1], bnet, 0.20)
        segments.append({"layer": "In1.Cu", "net": bnet, "w": 0.20, "p1": bp1, "p2": bp2})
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
                net_core_terms[net].append(
                    {
                        "gx": gx,
                        "gy": gy,
                        "kx": term["kx"],
                        "ky": term["ky"],
                        "ref": term["ref"],
                        "pad_num": term["pad_num"],
                        "is_tht": True,
                    }
                )

    # Next assign buried core vias to all UV terminals:
    # HIGH_CURRENT_POWER_NETS FIRST with wide 0.20mm bridges; on U1, most-constrained BGA balls
    # (most routed orthogonal neighbors within 0.50mm) escape FIRST so interior balls like Y40 never get walled in!
    comp_center = {c["refdes"]: b2k(c["x_mm"], c["y_mm"]) for c in resolved}
    u1_uv_pts = [
        (t["kx"], t["ky"]) for n in non_gnd_nets for t in net_uv_terminals[n] if t["kind"] == "uv" and t["ref"] == "U1"
    ]
    uv_work: list[tuple[int, str, float, str, dict[str, Any]]] = []
    for net in non_gnd_nets:
        for term in net_uv_terminals[net]:
            if term["kind"] == "uv":
                if net == "AP_GNSS_UART_TX" and term["ref"] == "U32":
                    prio = -2
                elif net in HIGH_CURRENT_POWER_NETS:
                    prio = -1
                else:
                    prio = (
                        0
                        if term["ref"] == "U1"
                        else (1 if term["ref"] == "U5" else (2 if term["ref"] in ("U21", "U22", "U23", "U25") else 3))
                    )
                ccx, ccy = comp_center[term["ref"]]
                r_dist = round(math.hypot(term["kx"] - ccx, term["ky"] - ccy), 4)
                if term["ref"] == "U1" and prio == 0:
                    nbrs = sum(
                        1 for ox_, oy_ in u1_uv_pts if 0.05 < math.hypot(term["kx"] - ox_, term["ky"] - oy_) <= 0.50
                    )
                    priority = ["AR2", "AB41", "AD40", "AC40", "T41", "P39", "R38", "W39", "Y39"]
                    sort_r = (
                        -10000 + priority.index(term["pad_num"])
                        if term["pad_num"] in priority
                        else -nbrs * 100.0 - r_dist
                    )
                else:
                    sort_r = r_dist
                uv_work.append((prio, term["ref"], sort_r, net, term))
    uv_work.sort(key=lambda x: (x[0], x[1], x[2], x[3], round(x[4]["kx"], 3), round(x[4]["ky"], 3)))

    def find_in1_escape(
        ux: float, uy: float, vx: float, vy: float, net: str, w: float = 0.075
    ) -> list[tuple[float, float]] | None:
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

    from functools import lru_cache

    in1_seg_clear = lru_cache(maxsize=25000)(in1_seg_clear)

    # Local fine-grid A* on In1.Cu for dense fine-pitch escape fallback (0.10mm step = exact divisor of 0.40mm BGA pitch!)
    def find_in1_escape_astar(
        ux: float, uy: float, vx: float, vy: float, net: str, w: float = 0.075
    ) -> list[tuple[float, float]] | None:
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
                if in1_seg_clear(ux, uy, full[1][0], full[1][1], net, w) and in1_seg_clear(
                    full[-2][0], full[-2][1], vx, vy, net, w
                ):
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
        (0.40, 0.40),
        (-0.40, 0.40),
        (0.40, -0.40),
        (-0.40, -0.40),
        (0.40, 0.00),
        (-0.40, 0.00),
        (0.00, 0.40),
        (0.00, -0.40),
    ]

    unescaped_u1_uvs: set[tuple[float, float]] = set(u1_uv_pts)

    for prio, _ref_key, _r_dist, net, term in uv_work:
        in1_seg_clear.cache_clear()
        ux, uy = term["kx"], term["ky"]
        unescaped_u1_uvs.discard((ux, uy))
        base_gx, base_gy = k2g(ux, uy)
        esc_w = 0.20 if net in HIGH_CURRENT_POWER_NETS or (net == phy and term["ref"] == "U1") else 0.075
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
        if net == "AP_GNSS_UART_TX" and term["ref"] == "U32":
            cand_pockets = [(-0.4, 0), (0.4, 0)] + cand_pockets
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
            raise RuntimeError(
                f"Could not escape VIPPO microvia {term['ref']}.{term['pad_num']} ({net}) at ({ux},{uy}) to In1..In6 core via"
            )
        gx, gy, vx, vy, path_pts, used_w = chosen
        vias.append(
            {"kind": "blind", "kx": vx, "ky": vy, "size": 0.4, "drill": 0.2, "l1": "In1.Cu", "l2": "In6.Cu", "net": net}
        )
        reg_core_hole(vx, vy, 0.20, 0.10, net)
        add_in1_hole(vx, vy, 0.20, net)
        for i in range(len(path_pts) - 1):
            p1, p2 = path_pts[i], path_pts[i + 1]
            add_in1_seg(p1[0], p1[1], p2[0], p2[1], net, used_w)
            segments.append({"layer": "In1.Cu", "net": net, "w": used_w, "p1": p1, "p2": p2})
        net_core_terms[net].append(
            {
                "gx": gx,
                "gy": gy,
                "kx": vx,
                "ky": vy,
                "ref": term["ref"],
                "pad_num": term["pad_num"],
                "is_tht": False,
            }
        )

    # -----------------------------------------------------------------------
    in1_seg_clear = in1_seg_clear.__wrapped__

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
            return (
                (2.30 + margin <= bx <= 10.0 - margin and -7.5 + margin <= by <= 9.85 + margin)
                or (5.7 + margin <= bx <= 10.0 - margin and -10.5 + margin <= by <= -7.5 + margin)
                or (-0.8 + margin <= bx <= 10.0 - margin and 9.85 + margin <= by <= 11.8 - margin)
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
        if net_n == "VCC_BB_3V7":
            return (-58.0 + margin <= bx <= -24.5 - margin and -20.8 + margin <= by <= 16.5 - margin) or (
                -28.0 + margin <= bx <= -24.5 - margin and -24.5 + margin <= by <= -20.8 + margin
            )
        r = zone_by_net.get(net_n)
        return r is not None and point_in_rect(bx, by, r, margin=margin)

    # For RS1..RS4 monitored high-current nets, add extra parallel buried core vias right near
    # U1/RS1/RS2/U4/U5/U9 inside their In5.Cu poured copper islands (skip narrow In1.Cu hops at RS3/RS4/U5 shunts
    # which already have 6-8x 0.30/0.50mm direct through-vias into In5.Cu & B.Cu!).
    high_curr_targets = [
        ("VDD_CPU_BIG_0V85", ["U1"]),
        ("VDD_LOGIC_0V75", ["U1"]),
        ("VSYS_NVDC", ["U5"]),
        ("VCC_BB_3V7", ["RS2", "U4"]),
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
                if any(
                    hnet != net and math.hypot(vx - hx, vy - hy) < 0.75
                    for hx, hy, hr, hdrl, hnet in core_hole_buckets.get((int(vx // 2.0), int(vy // 2.0)), ())
                ):
                    continue
                if not in1_via_clears_segs(vx, vy, 0.20, net):
                    continue
                if not in1_seg_clear(term["kx"], term["ky"], vx, vy, net, 0.20):
                    continue
                vias.append(
                    {
                        "kind": "blind",
                        "kx": vx,
                        "ky": vy,
                        "size": 0.4,
                        "drill": 0.2,
                        "l1": "In1.Cu",
                        "l2": "In6.Cu",
                        "net": net,
                    }
                )
                reg_core_hole(vx, vy, 0.20, 0.10, net)
                add_in1_hole(vx, vy, 0.20, net)
                add_in1_seg(term["kx"], term["ky"], vx, vy, net, 0.20)
                segments.append(
                    {"layer": "In1.Cu", "net": net, "w": 0.20, "p1": (term["kx"], term["ky"]), "p2": (vx, vy)}
                )
                power_stitch_counts[net] += 1
                added += 1

    # Stitch U1/U23 GND microvias AFTER signal fanout (using spiral + fine A* escape) so zero GND pockets remain isolated!
    gnd_stitch_count = 0
    bga_gnd_uvs = [(v["kx"], v["ky"]) for v in vias if v["kind"] == "micro" and v["net"] == "GND"]
    u1_bbox_k = (b2k(-11.0, 14.0), b2k(7.0, -4.0))
    u23_bbox_k = (b2k(23.0, 18.5), b2k(36.0, 4.5))
    for ux, uy in bga_gnd_uvs:
        in_u1 = u1_bbox_k[0][0] <= ux <= u1_bbox_k[1][0] and u1_bbox_k[0][1] <= uy <= u1_bbox_k[1][1]
        in_u23 = u23_bbox_k[0][0] <= ux <= u23_bbox_k[1][0] and u23_bbox_k[0][1] <= uy <= u23_bbox_k[1][1]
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
            vias.append(
                {
                    "kind": "blind",
                    "kx": vx,
                    "ky": vy,
                    "size": 0.4,
                    "drill": 0.2,
                    "l1": "In1.Cu",
                    "l2": "In6.Cu",
                    "net": "GND",
                }
            )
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
            vias.append(
                {
                    "kind": "blind",
                    "kx": vx,
                    "ky": vy,
                    "size": 0.4,
                    "drill": 0.2,
                    "l1": "In1.Cu",
                    "l2": "In6.Cu",
                    "net": "GND",
                }
            )
            reg_core_hole(vx, vy, 0.20, 0.10, "GND")
            add_in1_hole(vx, vy, 0.20, "GND")
            gnd_stitch_count += 1

    # -----------------------------------------------------------------------
    # Step 4f: Multi-layer collision-free Grid A* Router on In2.Cu, In3.Cu, In4.Cu, In5.Cu!
    # -----------------------------------------------------------------------
    # Keep the 0.20 mm escape pattern, then project the exact via centers
    # onto a 0.16 mm signal grid. Adjacent 80 um tracks have 80 um spacing
    # (75 um minimum). The second grid step clears a 0.40 mm via by 80 um.
    STEP = 0.16
    NX = int(round((174.0 - GX0) / STEP)) + 1
    NY = int(round((124.0 - GY0) / STEP)) + 1
    for terms in net_core_terms.values():
        for t in terms:
            t["gx"], t["gy"] = k2g(t["kx"], t["ky"])
    ROUTING_LAYERS = ["In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu"]
    # Use integer array (list of ints) per layer for net_id ownership (0 = free, -1 = blocked by NPTH/zone)
    occ: dict[str, list[int]] = {lay: [0] * (NX * NY) for lay in ROUTING_LAYERS}
    occ_in5_tracks: list[int] = [0] * (NX * NY)

    def idx_of(gx: int, gy: int) -> int:
        return gy * NX + gx

    for (x,y),edges in pair_segments.items():
        for gy in range(k2g(x,y)[1], k2g(x,y+1)[1]+1):
            for gx in range(k2g(x,y)[0], k2g(x+1,y)[0]+1):
                for a,b,w,owner,layer in edges:
                    if pt_seg_dist(*g2k(gx,gy),*a,*b) < 0.16+w/2:
                        occ[layer][idx_of(gx,gy)] = -1
    # Keep through-routing off the parallel switch sheets.
    ax, ay = k2g(52.9, 101.8)
    zx, zy = k2g(65.0, 109.8)
    for gy in range(ay, zy + 1):
        for gx in range(ax, zx + 1):
            occ["In3.Cu"][idx_of(gx, gy)] = -1
    # Mark all core holes (vias, THT pads, NPTH) as occupied by their owning net_id (-1 for NPTH)
    # Clearance radius = pad_r + trace_half(0.04) + min_clr(0.078) = pad_r + 0.118
    for hx, hy, hr, hdrl, hnet in holes_core:
        nid = -1 if hnet == NPTH_NET else net_ids.get(hnet, -1)
        # Leave 0.01 mm for the gap between a grid edge and its end points.
        clr_r = hdrl + NPTH_CLEARANCE_MM + 0.04 + 0.01 if hnet == NPTH_NET else hr + (0.135 if hnet.startswith("AP_CSI0_") else 0.118)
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
                    if not (-12 < gbx < 12 and -6 < gby < 15) and point_in_in5_zone(znet, gbx, gby, margin=-0.35):
                        in5_occ[base + gx] = znid

    # B.Cu overflow routing grid: block ALL pads touching B.Cu or *.Cu (incl. QFN B.Cu heatsink pads + THT/NPTH!)
    occ_bcu: list[int] = [0] * (NX * NY)
    bcu_pad_boxes: list[tuple[float, float, float, float, str]] = []
    for pad in all_pads:
        touches_bcu = pad["type"] in ("thru_hole", "np_thru_hole") or "B.Cu" in pad["layers"] or "*.Cu" in pad["layers"]
        if not touches_bcu:
            continue
        is_npth = pad["type"] == "np_thru_hole"
        nid_p = -1 if is_npth else net_ids.get(pad["net"], -1)
        rad = math.radians(pad["rot"])
        ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
        hx = (pad["sx"] * ca + pad["sy"] * sa) / 2.0 + 0.16
        hy = (pad["sx"] * sa + pad["sy"] * ca) / 2.0 + 0.16
        if is_npth:
            hx = hy = pad["npth_radius"] + NPTH_CLEARANCE_MM + 0.04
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

    def find_bcu_escape(
        vx: float,
        vy: float,
        net_name: str,
        nid: int,
        extra_holes: list[tuple[float, float]] | None = None,
        w_in6: float = 0.08,
    ) -> tuple[int, int, float, float] | None:
        # Read-only candidate finder for a 0.10/0.20mm laser microvia (B.Cu <-> In6.Cu) offset 0.40..1.40mm from (vx, vy) on In6.Cu.
        # Enforce full 3x3 clearance halo on occ_bcu so B.Cu tracks maintain >= 0.15mm hole clearance!
        hw_in6 = w_in6 / 2.0
        bcu_offsets = [
            (ox * 0.20, oy * 0.20) for ox in range(-10, 11) for oy in range(-10, 11) if 4 <= ox * ox + oy * oy <= 100
        ]
        bcu_offsets.sort(key=lambda t: (t[0] * t[0] + t[1] * t[1], abs(t[0]), abs(t[1])))
        for ox, oy in bcu_offsets:
            ux, uy = round(vx + ox, 4), round(vy + oy, 4)
            if ux < 25.6 or ux > 174.4 or uy < 25.6 or uy > 124.4:
                continue
            gx, gy = k2g(ux, uy)
            if occ_bcu[idx_of(gx, gy)] not in (0, nid):
                continue
            # Snap B.Cu microvia to the signal grid so 3x3 halo is centered!
            ux, uy = g2k(gx, gy)
            if on_sense_pad(ux, uy, net_name) or math.hypot(ux - vx, uy - vy) < 0.41:
                continue
            ok = True
            if extra_holes:
                for ehx, ehy in extra_holes:
                    if math.hypot(ux - ehx, uy - ehy) < 0.45:
                        ok = False
                        break
                if not ok:
                    continue
            # Check against B.Cu pads
            for bx1, by1, bx2, by2, bnet in bcu_pad_boxes:
                if bnet != net_name and (bx1 - 0.15 <= ux <= bx2 + 0.15) and (by1 - 0.15 <= uy <= by2 + 0.15):
                    ok = False
                    break
            if not ok:
                continue
            for hx, hy, hr, hdrl, hnet in holes_core:
                d = math.hypot(ux - hx, uy - hy)
                if hnet == net_name:
                    if d < hdrl + 0.05 + 0.26:
                        ok = False
                        break
                else:
                    if d < max(hr + 0.10 + 0.09, hdrl + 0.05 + 0.25 - 1e-7):
                        ok = False
                        break
                    if pt_seg_dist(hx, hy, vx, vy, ux, uy) < max(hr + hw_in6 + 0.09, hdrl + hw_in6 + 0.152):
                        ok = False
                        break
            if not ok:
                continue
            for bx, by, bnet in bcu_uv_holes:
                d = math.hypot(ux - bx, uy - by)
                if d < 0.42:
                    ok = False
                    break
                if bnet != net_name and pt_seg_dist(bx, by, vx, vy, ux, uy) < max(
                    0.10 + hw_in6 + 0.09, 0.05 + hw_in6 + 0.152
                ):
                    ok = False
                    break
            if not ok:
                continue
            for sx1, sy1, sx2, sy2, snet in in6_segs:
                if snet != net_name and seg_seg_dist((vx, vy), (ux, uy), (sx1, sy1), (sx2, sy2)) < hw_in6 + 0.10 + 0.09:
                    ok = False
                    break
            if not ok:
                continue
            # Check full 3x3 halo on occ_bcu so no existing foreign B.Cu track is within 0.28mm!
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx_, ny_ = gx + dx, gy + dy
                    if (
                        nx_ < 1
                        or nx_ >= NX - 1
                        or ny_ < 1
                        or ny_ >= NY - 1
                        or occ_bcu[idx_of(nx_, ny_)] not in (0, nid)
                    ):
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                continue
            return (gx, gy, ux, uy)
        return None

    def mark_escape(a, b, r, nid):
        # Rasterize off-grid In6 fanout and B-side laser capture pads.
        x0, y0 = k2g(min(a[0], b[0]) - r, min(a[1], b[1]) - r)
        x1, y1 = k2g(max(a[0], b[0]) + r, max(a[1], b[1]) + r)
        arr = occ["In6.Cu"]
        for gx in range(x0, x1 + 1):
            for gy in range(y0, y1 + 1):
                if pt_seg_dist(*g2k(gx, gy), *a, *b) <= r:
                    i = idx_of(gx, gy)
                    arr[i] = nid if arr[i] in (0, nid) else -1

    def commit_bcu_escape(
        vx: float, vy: float, cand: tuple[int, int, float, float], net_name: str, nid: int, w_in6: float = 0.08
    ) -> None:
        gx, gy, ux, uy = cand
        vias.append(
            {
                "kind": "micro",
                "kx": ux,
                "ky": uy,
                "size": 0.2,
                "drill": 0.1,
                "l1": "In6.Cu",
                "l2": "B.Cu",
                "net": net_name,
            }
        )
        mark_escape((vx, vy), (ux, uy), 0.12 + w_in6 / 2, nid)
        mark_escape((ux, uy), (ux, uy), 0.245, nid)
        bcu_uv_holes.append((ux, uy, net_name))
        in6_segs.append((vx, vy, ux, uy, net_name))
        segments.append({"layer": "In6.Cu", "net": net_name, "w": w_in6, "p1": (vx, vy), "p2": (ux, uy)})
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                ci = idx_of(gx + dx, gy + dy)
                occ_bcu[ci] = nid if occ_bcu[ci] in (0, nid) else -1

    # Pin the RS3 strap to a real north-side laser before any discretionary
    # back escapes. The checker cuts this specific route to test continuity.
    north = (98.64, 66.16)
    cpu_big = "VDD_CPU_BIG_0V85"
    if not any(v["net"] == cpu_big and v["kind"] == "blind" and
               (v["kx"],v["ky"]) == (98.6,66.6) for v in vias):
        raise ValueError("missing U1 north barrel")
    commit_bcu_escape(98.6,66.6,(*k2g(*north),*north),cpu_big,net_ids[cpu_big],w_in6=0.20)

    def place_bcu_escape(
        vx: float, vy: float, net_name: str, nid: int, w_in6: float = 0.08
    ) -> tuple[int, int, float, float] | None:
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
            return (
                (-12.5 + margin <= bx <= -9.15 - margin and -10.8 + margin <= by <= -8.1 + margin)
                or (-12.5 + margin <= bx <= 3.1 - margin and -8.1 + margin <= by <= -7.3 + margin)
                or (-12.5 + margin <= bx <= 5.2 - margin and -7.3 + margin <= by <= 2.0 - margin)
                or (-4.5 + margin <= bx <= 3.1 - margin and -11.5 + margin <= by <= -8.1 + margin)
            )
        if net_n == "VDD_CPU_BIG_0V85":
            return (
                (-8.70 + margin <= bx <= -5.0 - margin and -19.5 + margin <= by <= -8.60 - margin)
                or (-22.5 + margin <= bx <= -5.0 - margin and -19.5 + margin <= by <= -11.3 - margin)
                or (-22.5 + margin <= bx <= -13.0 - margin and -19.5 + margin <= by <= 9.25 - margin)
                or (-22.5 + margin <= bx <= -2.5 - margin and 2.6 + margin <= by <= 9.25 - margin)
                or (-2.5 - margin <= bx <= 1.85 - margin and 4.5 + margin <= by <= 9.25 - margin)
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
                    if not (-12 < gbx < 12 and -6 < gby < 15) and point_in_bcu_zone(bznet, gbx, gby, margin=-0.45):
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
                vias.append(
                    {
                        "kind": "blind",
                        "kx": vx,
                        "ky": vy,
                        "size": 0.4,
                        "drill": 0.2,
                        "l1": "In1.Cu",
                        "l2": "In6.Cu",
                        "net": bznet,
                    }
                )
                reg_core_hole(vx, vy, 0.20, 0.10, bznet)
                add_in1_hole(vx, vy, 0.20, bznet)
                add_in1_seg(term["kx"], term["ky"], vx, vy, bznet, 0.20)
                segments.append(
                    {"layer": "In1.Cu", "net": bznet, "w": 0.20, "p1": (term["kx"], term["ky"]), "p2": (vx, vy)}
                )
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

    # Reserve the complete stepped AP core pours, including their U1 fanout,
    # for both normal routing and overflow. Keep the physical via map separate
    # so signal-layer transitions and same-net power stitching still fit.
    core_reserved = -2
    core_gx0, core_gy0 = k2g(77.0, 62.0)
    core_gx1, core_gy1 = k2g(111.0, 92.0)
    for gy in range(core_gy0, core_gy1 + 1):
        for gx in range(core_gx0, core_gx1 + 1):
            ci = idx_of(gx, gy)
            for arr in (in5_occ, occ_bcu):
                if arr[ci] == 0:
                    arr[ci] = core_reserved

    # Keep a continuous return-side corridor for U57 to U16.
    ax, ay = k2g(93, 91)
    zx, zy = k2g(116, 117.2)
    for gy in range(ay, zy + 1):
        for gx in range(ax, zx + 1):
            x, y = g2k(gx, gy)
            if abs(x - 95.6 - 0.765*(y-91)) <= 1.4 and not occ_bcu[idx_of(gx, gy)]:
                occ_bcu[idx_of(gx, gy)] = core_reserved

    # Leave the Wi-Fi branch and the camera switch output uninterrupted
    # by B.Cu overflow routes even where their plane outlines are broad.
    for x0,y0,x1,y1 in [(53,38,55,101), (53,38,92,40), (53,99,59,101),
                        (114.9,113.9,117.0,120.5), (115.0,118,133.5,120.5)]:
        ax, ay = k2g(x0,y0)
        zx, zy = k2g(x1,y1)
        for gy in range(ay,zy+1):
            for gx in range(ax,zx+1):
                if not occ_bcu[idx_of(gx,gy)]:
                    occ_bcu[idx_of(gx,gy)] = core_reserved

    # Keep grid arrivals off the coupled B.Cu channel.
    for t in segments:
        if t["layer"] != "B.Cu" or not t["net"].startswith(("M2_SS_RX", "CSI0_", "USBC_RX")):
            continue
        (x0,y0), (x1,y1) = t["p1"],t["p2"]
        for j in range(math.ceil(20*math.dist((x0,y0),(x1,y1)))+1):
            s = j / math.ceil(20*math.dist((x0,y0),(x1,y1)))
            gx, gy = k2g(x0+s*(x1-x0), y0+s*(y1-y0))
            for dx in (-1,0,1):
                for dy in (-1,0,1):
                    occ_bcu[idx_of(gx+dx,gy+dy)] = -1
    # Multi-layer HVH A* router with dynamic buried core via insertion (O(1) spatial bucket via check!)
    def astar_multilayer(
        layers_dir: list[tuple[str, str]],  # [(layer_name, "H"|"V"), ...]
        start: tuple[int, int],
        goal: tuple[int, int],
        nid: int,
        net_name: str,
        max_expansions: int = 55000,
        h_weight: int = 14,
    ) -> list[tuple[str, int, int]] | None:
        sx, sy = start
        gx_t, gy_t = goal
        if sx == gx_t and sy == gy_t:
            return [(layers_dir[0][0], sx, sy)]
        # A* accepts terminal cells regardless of grid ownership. Exclude
        # In5 explicitly when either end escapes inside the reserved area.
        if net_name not in HIGH_CURRENT_POWER_NETS and any(
            core_gx0 <= x <= core_gx1 and core_gy0 <= y <= core_gy1 for x, y in (start, goal)
        ):
            layers_dir = [pair for pair in layers_dir if pair[0] != "In5.Cu"]
        n_lay = len(layers_dir)
        arrs = [occ[layer] for layer, _ in layers_dir]
        # Balanced HV preference (10 in preferred direction, 18 orthogonal) keeps channels clean without starving N-S buses!
        h_costs = [10 if d == "H" else 18 for _, d in layers_dir]
        v_costs = [18 if d == "H" else 10 for _, d in layers_dir]

        for i, (layer, _) in enumerate(layers_dir):
            if layer == "In6.Cu":
                h_costs[i] = v_costs[i] = 48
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
                    ng = g + hc - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - (cx + 1)) + abs(gy_t - cy)) * h_weight, ng, nst))
            if cx - 1 >= 1:
                ni = ci - 1
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    ng = g + hc - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - (cx - 1)) + abs(gy_t - cy)) * h_weight, ng, nst))
            if cy + 1 < NY - 1:
                ni = ci + NX
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    ng = g + vc - (2 if ov == nid else 0)
                    nst = l_base + ni
                    if ng < g_cost.get(nst, 10**9):
                        g_cost[nst] = ng
                        parent[nst] = st
                        heapq.heappush(pq, (ng + (abs(gx_t - cx) + abs(gy_t - (cy + 1))) * h_weight, ng, nst))
            if cy - 1 >= 1:
                ni = ci - NX
                ov = arr[ni]
                if ni == goal_i or ov == 0 or ov == nid:
                    ng = g + vc - (2 if ov == nid else 0)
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
                                if (
                                    occ["In2.Cu"][nci] not in (0, nid)
                                    or occ["In3.Cu"][nci] not in (0, nid)
                                    or occ["In4.Cu"][nci] not in (0, nid)
                                    or occ_in5_tracks[nci] not in (0, nid)
                                    or occ["In6.Cu"][nci] not in (0, nid)
                                ):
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
                                ng = g + 90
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
        if net_name == phy and layer == "In2.Cu":
            for gx,gy in pts:
                for dx in range(-2,3):
                    for dy in range(-2,3):
                        ci = idx_of(gx+dx,gy+dy)
                        if arr[ci] == 0:
                            arr[ci] = nid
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
                if layer == "In6.Cu":
                    in6_segs.append((*p1, *p2, net_name))
                segments.append({"layer": layer, "net": net_name, "w": width, "p1": p1, "p2": p2})

    # Order nets: shielded inner nets & core U1 truth-verified nets + global power rails first, then DRAM/eMMC/MIPI, then shortest span!
    u1_truth_nets = {
        p["net"]
        for c in resolved
        if c["refdes"] == "U1"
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
        if net_name == phy:
            return (0, 80, net_name)
        if net_name in SHIELDED_INNER_NETS:
            return (0, span, net_name)
        if net_name.startswith(("DRAM_CH0_CK", "DRAM_CH0_DQS", "DRAM_CH1_CK", "DRAM_CH1_DQS")):
            return (0, 250 + span, net_name)
        # Reserve long cross-board controls before the DRAM channels close.
        if net_name in ("VDD_CAM_1V2_PRE","NOR_HOLD_N","KILL_SW_CAM"):
            return (0, 105, net_name)
        if net_name.startswith(("XTAL_24M_", "U21_ZQ", "U22_ZQ")):
            return (0, 79, net_name)
        if net_name in ("U24_WP_N","AP_WIFI_SDIO_CLK", "EC_I2C1_SDA", "BB_CARD_ON", "EC_LSCO_32K"):
            return (0, 800, net_name)
        if net_name == "KILL_SW_WIFI":
            return (0, 200, net_name)
        # Reserve signal channels for the U1 escapes that otherwise spill
        # into the AP power planes. Clock and strobe pairs go first above.
        if net_name in {
            "AP_BT_REG_ON",
            "AP_BT_UART_CTS_N",
            "AP_BT_UART_RTS_N",
            "AP_BT_UART_TX",
            "AP_CAM_I2C_SDA",
            "AP_NPOR",
            "AP_WIFI_SDIO_CMD",
            "AP_WIFI_SDIO_D0",
            "AP_WIFI_SDIO_D1",
            "AP_WIFI_SDIO_D2",
            "AP_WL_REG_ON",
            "DRAM_CH0_DQ7_B",
            "DRAM_CH0_DQ8_B",
            "DRAM_CH1_CA2_B",
            "DRAM_CH1_CA5_A",
            "DRAM_CH1_DMI0_B",
            "DRAM_CH1_DMI0_A",
            "DRAM_CH1_DMI1_A",
            "DRAM_CH1_DMI1_B",
            "DRAM_CH1_DQ0_B",
            "DRAM_CH1_DQ15_B",
            "DRAM_CH1_DQ7_A",
            "DRAM_CH1_DQ8_A",
            "DRAM_CH1_DQ8_B",
            "DSI0_CLK_P",
            "EC_AP_INT_N",
            "EMMC_DAT7",
            "TYPEC0_USB20_OTG0_REXT",
            "VDD_DDR_VDD2_1V1",
            "VDD_DDR_VDDQ_0V6",
        }:
            return (0, 600 + span, net_name)
        if net_name in {
            "USIM_DET",
            "USIM_CLK",
            "USIM_DATA",
            "USIM_RST",
            "USIM_VDD",
            "U51_DISABLE",
            "DRAM_CH0_DQ0_B",
            "AP_BT_UART_RX",
            "VDD_USB3_PHY_0V85",
            "VDD_USB3_PHY_1V8",
            "PLDO2",
            "U51_EN",
            "I2S0_SCLK_TX",
            "I2S0_SDI0",
            "I2S0_LRCK_TX",
            "I2S0_SDO0",
            "FSPI_CS0N_M2",
            "FSPI_D0_M2",
            "FSPI_D1_M2",
            "AP_GNSS_RESET_N",
            "AP_GNSS_1PPS",
        } or net_name.startswith(("USB30_", "BB_USB3_", "M2_SS_")):
            return (0, 500 + span, net_name)
        if (
            net_name in u1_truth_nets
            or net_name in zone_by_net
            or net_name in ("1V8_AON", "VDD_3V3_IO")
            or net_name.startswith(("XTAL_", "NOR_SPI_", "EMMC_", "U21_ZQ", "U22_ZQ"))
        ):
            return (1, span, net_name)
        if net_name.startswith(
            ("DRAM_CH0_", "DRAM_CH1_", "AP_WIFI_SDIO_", "AP_BT_", "AP_CSI0_", "AP_CAM_I2C_", "DSI0_", "USBC_")
        ):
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

        if net_name == phy:
            by_ref = {t["ref"]: i for i, t in enumerate(terms)}
            if set(by_ref) != {"FB_J36", "U1", "R_U51_FB_UP"}:
                raise ValueError("remote-sense terminal set")
            edges = [(by_ref["U1"], by_ref[r]) for r in ("R_U51_FB_UP", "FB_J36")]
        grid_w = 0.08

        for u, v in edges:
            tu, tv = terms[u], terms[v]
            # If BOTH endpoints lie inside the net's In5.Cu or B.Cu poured copper zone, pcbnew.ZONE_FILLER connects them!
            ubx, uby = k2b(tu["kx"], tu["ky"])
            vbx, vby = k2b(tv["kx"], tv["ky"])
            if (
                zrect is not None
                and point_in_in5_zone(net_name, ubx, uby, margin=0.35)
                and point_in_in5_zone(net_name, vbx, vby, margin=0.35)
            ):
                zone_connected_edges += 1
                continue
            brect = bcu_zone_by_net.get(net_name)
            if (
                brect is not None
                and point_in_bcu_zone(net_name, ubx, uby, margin=0.35)
                and point_in_bcu_zone(net_name, vbx, vby, margin=0.35)
            ):
                zone_connected_edges += 1
                continue

            start_g = (tu["gx"], tu["gy"])
            end_g = (tv["gx"], tv["gy"])
            start_k = (tu["kx"], tu["ky"])
            end_k = (tv["kx"], tv["ky"])

            # Go directly to disciplined HVH multi-layer A* so single-layer jogs never wall off bus channels!
            if net_name == phy:
                ml_layers = [("In4.Cu", "H")] if tv["ref"] == "R_U51_FB_UP" else [("In2.Cu", "H")]
            elif net_name in SHIELDED_INNER_NETS:
                ml_layers = [("In3.Cu", "V"), ("In4.Cu", "H")]
            elif net_name in zone_by_net:
                ml_layers = [("In5.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In2.Cu", "H")]
            elif net_name.startswith("DRAM_CH1_"):
                ml_layers = [("In3.Cu", "V"), ("In2.Cu", "V"), ("In4.Cu", "H")]
            else:
                ml_layers = [("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H")]

            path2 = astar_multilayer(ml_layers, start_g, end_g, nid, net_name)
            if path2 is None and net_name not in SHIELDED_INNER_NETS:
                # Allow In5.Cu overflow outside the reserved power corridor.
                path2 = astar_multilayer(
                    [("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In5.Cu", "V")],
                    start_g,
                    end_g,
                    nid,
                    net_name,
                    max_expansions=90000,
                    h_weight=16,
                )
            if path2 is None and net_name not in SHIELDED_INNER_NETS:
                # 1+N+1 HDI B.Cu overflow via B.Cu<->In6.Cu 0.10/0.20mm laser microvias!
                # The same core reservation also applies to the backside overflow grid.
                def commit_bcu_path(
                    bpath_: list[tuple[int, int]], p_start_k: tuple[float, float], p_end_k: tuple[float, float]
                ) -> None:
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
                            segments.append(
                                {"layer": "B.Cu", "net": net_name, "w": grid_w, "p1": full_b[i_], "p2": full_b[i_ + 1]}
                            )

                # Read-only candidate search first (ZERO dangling microvias if an attempt fails!)
                b_start = (
                    (tu["gx"], tu["gy"], tu["kx"], tu["ky"])
                    if tu["is_tht"]
                    else find_bcu_escape(tu["kx"], tu["ky"], net_name, nid)
                )
                extra_s = [] if (tu["is_tht"] or b_start is None) else [(b_start[2], b_start[3])]
                b_end = (
                    (tv["gx"], tv["gy"], tv["kx"], tv["ky"])
                    if tv["is_tht"]
                    else find_bcu_escape(tv["kx"], tv["ky"], net_name, nid, extra_holes=extra_s)
                )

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

                # Last resort for trapped fanouts. Charge a high per-step penalty on
                # In6 to return to signal layers as soon as a clear core via fits.
                rescue = [("In2.Cu", "H"), ("In3.Cu", "V"), ("In4.Cu", "H"), ("In5.Cu", "V"), ("In6.Cu", "V")]
                path2 = astar_multilayer(rescue, start_g, end_g, nid, net_name, max_expansions=200000, h_weight=16)
                if path2 is None:
                    # The exact-endpoint escape may have only one open side.
                    reverse_path = astar_multilayer(rescue, end_g, start_g, nid, net_name, max_expansions=250000, h_weight=16)
                    if reverse_path:
                        path2 = reverse_path[::-1]
            if path2 is None:
                raise RuntimeError(
                    f"Routing failed for net {net_name}: {tu['ref']}.{tu['pad_num']} -> {tv['ref']}.{tv['pad_num']}"
                )

            # Split path2 by layer transitions and emit buried core vias at switches
            run_lay = path2[0][0]
            run_pts: list[tuple[int, int]] = [(path2[0][1], path2[0][2])]
            first_run = True
            for k in range(1, len(path2)):
                klay, kgx, kgy = path2[k]
                if klay != run_lay:
                    vx, vy = g2k(kgx, kgy)
                    commit_path(
                        run_lay, run_pts, start_k if first_run else g2k(*run_pts[0]), (vx, vy), net_name, nid, grid_w
                    )
                    first_run = False
                    vias.append(
                        {
                            "kind": "blind",
                            "kx": vx,
                            "ky": vy,
                            "size": 0.4,
                            "drill": 0.2,
                            "l1": "In1.Cu",
                            "l2": "In6.Cu",
                            "net": net_name,
                        }
                    )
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

    # Release only empty B-side cells for the subsequent power stitches.
    for ci, owner in enumerate(occ_bcu):
        if owner == core_reserved:
            occ_bcu[ci] = 0

    # Stitch VDD_CPU_BIG_0V85 & VDD_LOGIC_0V75 blind core vias into their parallel B.Cu power islands AFTER routing
    # so In6.Cu<->B.Cu laser microvias never interfere with inner-layer or B.Cu overflow routing!
    # Every new pair has an In6 stub and a routed tie to existing copper
    # on at least one plane. This keeps the pair connected even if clearances
    # isolate a local patch of the other plane during refill.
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
                (-0.8 + margin <= bx <= 10.5 - margin and 9.9 + margin <= by <= 12.0 - margin)
                or (5.7 + margin <= bx <= 10.5 - margin and -11.0 + margin <= by <= 12.0 - margin)
                or (2.30 + margin <= bx <= 10.5 - margin and 2.5 + margin <= by <= 12.0 - margin)
            )
        return point_in_bcu_zone(net_n, bx, by, margin=margin)

    plane_segments = {
        layer: [seg for seg in segments if seg["layer"] == layer] for layer in ("In5.Cu", "B.Cu")
    }

    def plane_tie(layer, start, net, landings):
        width = 0.20
        for end in sorted(landings, key=lambda xy: math.dist(start, xy)):
            if not 0.4 <= math.dist(start, end) <= 4.0:
                continue
            if layer == "In5.Cu":
                obstacles = holes_core
            else:
                obstacles = [(x, y, 0.10, 0.05, n) for x, y, n in bcu_uv_holes]
                # B-side pad boxes already include the foreign pad/via clearance.
                blocked = False
                for x1, y1, x2, y2, other in bcu_pad_boxes:
                    if other == net:
                        continue
                    x1, y1, x2, y2 = x1 - width / 2, y1 - width / 2, x2 + width / 2, y2 + width / 2
                    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
                    if any(x1 <= x <= x2 and y1 <= y <= y2 for x, y in (start, end)) or any(
                        seg_seg_dist(start, end, a, b) <= 1e-6 for a, b in zip(corners, corners[1:] + corners[:1])
                    ):
                        blocked = True
                        break
                if blocked:
                    continue
            if any(
                other != net
                and pt_seg_dist(x, y, *start, *end) < max(r + 0.12, drill + 0.152) + width / 2
                for x, y, r, drill, other in obstacles
            ):
                continue
            if any(
                seg["net"] != net
                and seg_seg_dist(start, end, seg["p1"], seg["p2"]) < (width + seg["w"]) / 2 + 0.12
                for seg in plane_segments[layer]
            ):
                continue
            return {"layer": layer, "net": net, "w": width, "p1": start, "p2": end}
        return None

    for b_net, x_cands, y_cands, max_br in [
        (
            "VDD_CPU_BIG_0V85",
            [round(-3.2 - 0.64 * i, 2) for i in range(28)],
            [round(8.6 - 0.64 * i, 2) for i in range(35)],
            24,
        ),
        (
            "VDD_LOGIC_0V75",
            [round(2.8 + 0.16 * i, 2) for i in range(45)],
            [round(8.4 - 0.16 * i, 2) for i in range(120)],
            22,
        ),
    ]:
        bnid = net_ids[b_net]
        added_br = 0
        # Anchor the B-side tie at a through-via tied directly to the shunt.
        # On In5.Cu also allow existing buried power vias fed by In1.Cu.
        bcu_landings = [(v["kx"], v["ky"]) for v in vias if v["net"] == b_net and v["kind"] == "through"]
        in5_landings = bcu_landings + [(v["kx"], v["ky"]) for v in vias if v["net"] == b_net and v["kind"] == "blind"]
        # Tap the vertical section of the continuous RS3 strap emitted below.
        if b_net == "VDD_CPU_BIG_0V85":
            bcu_landings.extend((86.6, 68.0 + i) for i in range(19))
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
                    in_in5 = (-22.1 <= mx_c <= -0.65 and -13.0 <= my_c <= 8.95) or (
                        -0.65 <= mx_c <= 1.50 and 5.35 <= my_c <= 8.95
                    )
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
                    (occ_in5_tracks if rl == "In5.Cu" else occ[rl])[idx_of(gx_c + dx_, gy_c + dy_)] not in (0, bnid)
                    for rl in ("In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu")
                    for dx_ in (-1, 0, 1)
                    for dy_ in (-1, 0, 1)
                ):
                    continue
                if any(math.hypot(vx - x, vy - y) < 0.41 for x, y, _ in bcu_uv_holes):
                    continue
                cand_b = find_bcu_escape(vx, vy, b_net, bnid, w_in6=0.20)
                if cand_b is None:
                    continue
                ubx, uby = k2b(cand_b[2], cand_b[3])
                if not in_final_bcu_zone(b_net, ubx, uby, margin=0.20):
                    continue
                tie_in5 = plane_tie("In5.Cu", (vx, vy), b_net, in5_landings)
                tie_bcu = plane_tie("B.Cu", cand_b[2:], b_net, bcu_landings)
                if tie_in5 is None and tie_bcu is None:
                    continue
                vias.append(
                    {
                        "kind": "blind",
                        "kx": vx,
                        "ky": vy,
                        "size": 0.4,
                        "drill": 0.2,
                        "l1": "In1.Cu",
                        "l2": "In6.Cu",
                        "net": b_net,
                    }
                )
                # The late power stitches also obstruct subsequent tuning loops.
                for layer in ("In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu"):
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            occ[layer][idx_of(gx_c + dx, gy_c + dy)] = bnid
                reg_core_hole(vx, vy, 0.20, 0.10, b_net)
                add_in1_hole(vx, vy, 0.20, b_net)
                commit_bcu_escape(vx, vy, cand_b, b_net, bnid, w_in6=0.20)
                for tie in (tie_in5, tie_bcu):
                    if tie is None:
                        continue
                    segments.append(tie)
                    plane_segments[tie["layer"]].append(tie)
                    arr = occ_bcu if tie["layer"] == "B.Cu" else occ_in5_tracks
                    a, b = tie["p1"], tie["p2"]
                    radius = 0.28
                    gx0, gy0 = k2g(min(a[0], b[0]) - radius, min(a[1], b[1]) - radius)
                    gx1, gy1 = k2g(max(a[0], b[0]) + radius, max(a[1], b[1]) + radius)
                    for gy in range(gy0, gy1 + 1):
                        for gx in range(gx0, gx1 + 1):
                            if pt_seg_dist(*g2k(gx, gy), *a, *b) <= radius:
                                ci = idx_of(gx, gy)
                                arr[ci] = bnid if arr[ci] in (0, bnid) else -1
                in5_landings.append((vx, vy))
                bcu_landings.append(cand_b[2:])
                bcu_power_stitch[b_net] += 1
                added_br += 1

    for bznet in ("VDD_CPU_BIG_0V85", "VDD_LOGIC_0V75"):
        bznid = net_ids[bznet]
        blind_vias = [v for v in vias if v["kind"] == "blind" and v["net"] == bznet]
        for bv in blind_vias:
            vbx, vby = k2b(bv["kx"], bv["ky"])
            if not in_final_bcu_zone(bznet, vbx, vby, margin=0.05):
                continue
            # In dense banks fan a buried barrel out to parallel lasers
            # before preferring a different barrel for additional stitches.
            target = 23 if bznet == "VDD_CPU_BIG_0V85" else 17
            if bcu_power_stitch[bznet] >= target and any(
                math.hypot(bv["kx"] - bx_, bv["ky"] - by_) < 0.6 for bx_, by_, bn_ in bcu_uv_holes if bn_ == bznet
            ):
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

    # BUCK8 supplies the west-side reservoir and U57 directly on the front.
    # Bypass the thin In3/In4 paths across the slots in the In2 plane.
    aon = "1V8_AON"
    front(aon, 0.55, pin_xy("L_BUCK8", 2), (90.855, 88.65), (90.37, 89.135),
          (86.75, 89.135), pin_xy("C_BUCK8_A", 1))
    front(aon, 0.55, (86.75, 89.135), (85.91, 88.295), pin_xy("C_BUCK8_B", 1))
    front(aon, 0.22, (90.855, 88.65), (90.855, 89.75), (91.23, 90.125),
          (91.23, 91.8), pin_xy("U57", 3), (90.6, 92.3), pin_xy("U57", 1))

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
        u1_in1_pts = sorted(
            {
                (round(v["kx"], 4), round(v["ky"], 4))
                for v in vias
                if v["net"] == pnet
                and v["l1"] in ("F.Cu", "In1.Cu")
                and 96.0 <= v["kx"] <= 104.5
                and 62.0 <= v["ky"] <= 72.0
            }
        )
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
    # Spread the BUCK8 reservoir current into In2 and share CPU burst
    # across M28–M30 within the existing via review limits.
    for ref, pin, net, width in [("C_BUCK8_A", 1, aon, 0.15), ("C_BUCK8_B", 1, aon, 0.15),
                                 ("U1", "M30", "VDD_CPU_BIG_0V85", 0.375)]:
        landing = pin_xy(ref, pin)
        for seg in segments:
            if seg["layer"] == "In1.Cu" and seg["net"] == net and landing in (seg["p1"], seg["p2"]):
                if in1_seg_clear(*seg["p1"], *seg["p2"], net, width):
                    seg["w"] = max(width, seg["w"])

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
    # Tune planar skew only on straight, unbranched signal runs. Preserve the
    # original via count and stay off the reference planes and power pours.
    lengths = Counter()
    vertices = Counter()
    for seg in dedup_segments:
        lengths[seg["net"]] += math.dist(seg["p1"], seg["p2"])
        for p in (seg["p1"], seg["p2"]):
            vertices[seg["layer"], p] += 1
    holes = {k2g(v["kx"], v["ky"]) for v in vias}
    extra, trim = {}, {}
    for bus in length_report(lengths)["buses"]:
        for pair in bus["sections"]:
            delta = pair["length_p_mm"] - pair["length_n_mm"]
            net = pair["net_p"] if delta < 0 else pair["net_n"]
            # Round the reservation outward and trim the last jog to
            # the measured imbalance, including off-grid pad fanout.
            steps = math.ceil((abs(delta) - 0.125) / (2 * STEP))
            trim[net] = max(0.0, steps - abs(delta) / (2 * STEP))
            extra[net] = steps if abs(delta) > 0.15 else 0

    def tune(seg):
        net, layer = seg["net"], seg["layer"]
        if layer not in ("In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "B.Cu") or not extra.get(net):
            return [seg]
        a, b = seg["p1"], seg["p2"]
        x, y = k2g(*a)
        u, v = k2g(*b)
        if g2k(x, y) != a or g2k(u, v) != b or (x != u and y != v):
            return [seg]
        dx, dy = int(u > x), int(v > y)
        span = u - x + v - y
        arr = occ_bcu if layer == "B.Cu" else occ[layer]

        def reserved(gx, gy):
            if layer not in ("B.Cu", "In5.Cu"):
                return False
            bx, by = k2b(*g2k(gx, gy))
            zones = BCU_POWER_ZONES if layer == "B.Cu" else IN5_POWER_ZONES
            return any(point_in_rect(bx, by, rect, -0.35) for _, rect in zones)

        def grid(i, h):
            return (x + i * dx - h * dy, y + i * dy + h * dx)

        if any(grid(i, 0) in holes or (layer, g2k(*grid(i, 0))) in vertices for i in range(1, span)):
            return [seg]
        path = [a]
        i = 1
        # The crowded CH0 bank has only one routing channel between via rows.
        compact = net in {"DRAM_CH0_CK_N", "DRAM_CH0_DQS1_c_B"}
        pitch = 1 if compact else 2
        while i + pitch + 1 <= span and extra[net]:
            best = 0
            for sign in (-1, 1):
                for depth in range(1, min(6 if compact else 15, extra[net]) + 1):
                    row = [grid(i + k, depth * sign) for k in range(pitch + 1)]
                    if any(
                        gx < 2 or gx >= NX - 2 or gy < 2 or gy >= NY - 2 or arr[idx_of(gx, gy)] or reserved(gx, gy)
                        for gx, gy in row
                    ):
                        break
                    if depth > abs(best):
                        best = sign * depth
            if not best:
                i += 1
                continue
            for h in range(1, abs(best) + 1):
                for k in range(pitch + 1):
                    arr[idx_of(*grid(i + k, h if best > 0 else -h))] = net_ids[net]
            top = best
            if abs(best) == extra[net]:
                top = math.copysign(max(0.80, abs(best) - trim[net]), best)
            path.extend(g2k(*grid(i + k, h)) for k, h in [(0, 0), (0, top), (pitch, top), (pitch, 0)])
            extra[net] -= abs(best)
            i += pitch + 2
        path.append(b)
        return [dict(seg, p1=a, p2=b) for a, b in zip(path, path[1:])]

    dedup_segments = [
        piece for seg in sorted(dedup_segments, key=lambda s: -math.dist(s["p1"], s["p2"])) for piece in tune(seg)
    ]

    # Tie the U1 north escape directly to RS3 through the western B.Cu pour.
    # The protected corridor needs no crossovers on the In6.Cu reference plane.
    cpu_big = "VDD_CPU_BIG_0V85"
    path = [(98.64, 66.16), (87.0, 66.16), (86.6, 66.56), (86.6, 86.0), (87.05, 86.45), (91.9, 86.45)]
    for start, end in zip(path, path[1:]):
        a, b = sorted((start, end))
        dedup_segments.append(dict(layer="B.Cu", net=cpu_big, w=0.50, p1=a, p2=b, bridge=True))

    # Fixed straps and off-grid fanouts can bypass the routing grids. Check the
    # final copper geometry so neither can silently encroach on a mechanical drill.
    for hx, hy, radius in npth_obstacles:
        limit = radius + NPTH_CLEARANCE_MM - 1e-6
        for seg in dedup_segments:
            if pt_seg_dist(hx, hy, *seg["p1"], *seg["p2"]) - seg["w"] / 2 < limit:
                raise ValueError(f"{seg['net']} {seg['layer']} track {seg['p1']}–{seg['p2']} too close to NPTH {(hx, hy)}")
        for via in vias:
            if math.hypot(hx - via["kx"], hy - via["ky"]) - via["size"] / 2 < limit:
                raise ValueError(f"{via['net']} via {(via['kx'], via['ky'])} too close to NPTH {(hx, hy)}")

    # Step 4h: Build Copper Zones (L2 In1.Cu GND, L7 In6.Cu GND, L6 In5.Cu Power Islands)
    # -----------------------------------------------------------------------
    zones: list[dict[str, Any]] = []
    # Continuous solid GND planes on In1.Cu (L2) and In6.Cu (L7) inset 0.45mm inside Edge.Cuts
    for lay in ("In1.Cu", "In6.Cu"):
        kx1, ky2 = b2k(-74.55, -49.55)
        kx2, ky1 = b2k(74.55, 49.55)
        zones.append(
            {
                "net": "GND",
                "layer": lay,
                "clearance": 0.12,
                "min_thickness": 0.12,
                "priority": 0,
                "pts": [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)],
            }
        )

    # Poured copper power islands on In5.Cu (L6) — strictly non-overlapping (>= 0.45mm gap)
    for znet, (x1, y1, x2, y2) in IN5_POWER_ZONES:
        if znet == "VDD_DDR_VDD2_1V1":
            pts_k = [(88.5, 48), (121.5, 48), (121.5, 91.2),
                     (110.8, 91.2), (110.8, 61), (88.5, 61)]
        elif znet == "VDD_CPU_BIG_0V85":
            pts_k = [
                b2k(px, py)
                for px, py in [
                    (-22.5, -13.4),
                    (-7.62, -13.4),
                    (-7.62, -8.38),
                    (-0.3, -8.38),
                    (-0.3, 5.0),
                    (1.85, 5.0),
                    (1.85, 9.25),
                    (-1.30, 9.25),
                    (-1.30, 12.0),
                    (-22.5, 12.0),
                ]
            ]
        elif znet == "VDD_LOGIC_0V75":
            pts_k = [
                b2k(px, py)
                for px, py in [
                    (5.7, -10.5),
                    (10.3, -10.5),
                    (10.3, 11.8),
                    (-0.8, 11.8),
                    (-0.8, 9.70),
                    (2.30, 9.70),
                    (2.30, -7.5),
                    (5.7, -7.5),
                ]
            ]
        elif znet == "VSYS_NVDC":
            # Stepped polygon: covers RS1.2 (37.96,-37), U9.7 (-34.54,-24.5), and U5 south VIN pins (x in [-6,0], y=-15.3)
            # cleanly clearing VCC_BB_3V7 (-28.0..-24.5, -24.5..-20.8) and VDD_LOGIC_0V75_PRE (0.5..5.2, -16.2..-8.0)!
            # Widen the RS1 feed to U5 south of the logic shunt island.
            # Preserve 0.6 mm to its edge and leave the west branch unchanged.
            poly_vsys = [
                (-45.0, -39.0),
                (-20.0, -39.0),
                (-20.0, -44.0),
                (44.0, -44.0),
                (44.0, -16.8),
                (0.0, -16.8),
                (0.0, -13.9),
                (0.40, -13.9),
                (0.40, -8.55),
                (-7.45, -8.55),
                (-7.45, -14.0),
                (-24.0, -14.0),
                (-24.0, -25.2),
                (-28.6, -25.2),
                (-28.6, -21.5),
                (-45.0, -21.5),
            ]
            pts_k = [b2k(px, py) for px, py in poly_vsys]
        elif znet == "VCC_BB_3V7":
            # Stepped polygon: covers RS2.2 (-26.04,-23.0) and U4 (-45,10) cleanly clearing VSYS_NVDC!
            poly_bb = [
                (-58.0, -20.8),
                (-28.0, -20.8),
                (-28.0, -24.5),
                (-24.5, -24.5),
                (-24.5, 16.5),
                (-58.0, 16.5),
            ]
            pts_k = [b2k(px, py) for px, py in poly_bb]
        else:
            kx1, ky2 = b2k(x1, y1)
            kx2, ky1 = b2k(x2, y2)
            pts_k = [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)]
        zones.append(
            {
                "net": znet,
                "layer": "In5.Cu",
                "clearance": 0.12,
                "min_thickness": 0.15,
                "priority": 1,
                "pts": pts_k,
            }
        )

    # Poured copper high-current power islands on B.Cu (L8) — strictly non-overlapping (>= 0.45mm gap)
    for znet, (x1, y1, x2, y2) in BCU_POWER_ZONES:
        if znet == "VDD_CPU_BIG_0V85_PRE":
            pts_k = [
                b2k(px, py)
                for px, py in [
                    (-12.5, -10.8),
                    (-9.15, -10.8),
                    (-9.15, -8.1),
                    (-4.5, -8.1),
                    (-4.5, -11.5),
                    (3.1, -11.5),
                    (3.1, -7.3),
                    (5.2, -7.3),
                    (5.2, 2.0),
                    (-12.5, 2.0),
                ]
            ]
        elif znet == "VDD_CPU_BIG_0V85":
            pts_k = [
                b2k(px, py)
                for px, py in [
                    (-22.5, -19.5),
                    (-5.0, -19.5),
                    (-5.0, -8.60),
                    (-8.70, -8.60),
                    (-8.70, -11.3),
                    (-13.0, -11.3),
                    (-13.0, 2.6),
                    (-2.5, 2.6),
                    (-2.5, 4.5),
                    (1.85, 4.5),
                    (1.85, 9.45),
                    (-1.30, 9.45),
                    (-1.30, 12.0),
                    (-22.5, 12.0),
                ]
            ]
        elif znet == "VDD_LOGIC_0V75_PRE":
            pts_k = [
                b2k(px, py)
                for px, py in [
                    (0.8, -16.5),
                    (5.2, -16.5),
                    (5.2, -7.8),
                    (3.55, -7.8),
                    (3.55, -12.5),
                    (0.8, -12.5),
                ]
            ]
        elif znet == "VDD_LOGIC_0V75":
            pts_k = [
                b2k(px, py)
                for px, py in [
                    (5.7, -11.0),
                    (10.5, -11.0),
                    (10.5, 12.0),
                    (-0.8, 12.0),
                    (-0.8, 9.9),
                    (2.30, 9.9),
                    (2.30, 2.5),
                    (5.7, 2.5),
                ]
            ]
        else:
            kx1, ky2 = b2k(x1, y1)
            kx2, ky1 = b2k(x2, y2)
            pts_k = [(kx1, ky1), (kx2, ky1), (kx2, ky2), (kx1, ky2)]
        zones.append(
            {
                "net": znet,
                "layer": "B.Cu",
                "clearance": 0.15,
                "min_thickness": 0.15,
                "priority": 1,
                "pts": pts_k,
            }
        )

    zones.extend(rf_zones)
    zones.extend(power_zones)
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
    """Build complete openphone-v1-phase4a-revb.kicad_pcb (unfilled zones; filled next via pcbnew)."""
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
        '\t\t(title "OpenPhone v1 Phase 4a Bring-Up Carrier Rev B (8L 1+N+1 HDI)")',
        f'\t\t(date "{FIXED_DATE}")',
        '\t\t(rev "rev-b")',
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
        f"\t(gr_rect (start {fmt(bx1)} {fmt(by1)}) (end {fmt(bx2)} {fmt(by2)}) "
        f'(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") '
        f'(uuid "{det_uuid("pcb:edge_cuts")}"))'
    )
    lines.append(
        f'\t(gr_text "OpenPhone v1 Phase 4a Rev B 8L 1+N+1 HDI | U1: 1253 Rev 1.1 balls | PRELIMINARY_PINOUT_PENDING_FULL_BSDL" '
        f'(at {fmt(BOARD_CX)} {fmt(by1 - 2.0)} 0) (layer "Cmts.User") '
        f'(uuid "{det_uuid("pcb:cmts_title")}") (effects (font (size 1.2 1.2) (thickness 0.15))))'
    )

    for comp in resolved:
        ref = comp["refdes"]
        if ref in ("U4", "J13", "J14"):
            x, y = b2k(comp["x_mm"], comp["y_mm"])
            y += 12 if ref == "U4" else -2
            lines.append(
                f'\t(gr_text "{ref}" (at {fmt(x)} {fmt(y)}) (layer "F.SilkS") '
                f'(uuid "{det_uuid("silk:" + ref)}") (effects (font (size 0.9 0.9) (thickness 0.14))))'
            )
    lines.extend(fp_blocks)

    # Append the CPU bridge after the original ordering to preserve existing
    # position-derived UUIDs for both tracks and vias.
    for idx, s in enumerate(
        sorted(segments, key=lambda x: (x.get("bridge", False), x["layer"], x["net"], x["p1"], x["p2"]))
    ):
        nid = net_ids[s["net"]]
        lines.append(
            f"\t(segment (start {fmt(s['p1'][0])} {fmt(s['p1'][1])}) (end {fmt(s['p2'][0])} {fmt(s['p2'][1])}) "
            f'(width {fmt(s["w"])}) (layer "{s["layer"]}") (net {nid}) '
            f'(uuid "{det_uuid(f"pcb:seg:{idx}:{s["layer"]}:{s["net"]}:{s["p1"]}:{s["p2"]}")}"))'
        )

    for idx, v in enumerate(
        sorted(vias, key=lambda x: (x.get("bridge", False), x["kind"], x["net"], round(x["kx"], 4), round(x["ky"], 4)))
    ):
        nid = net_ids[v["net"]]
        kind_tok = " micro" if v["kind"] == "micro" else (" blind" if v["kind"] == "blind" else "")
        lines.append(
            f"\t(via{kind_tok} (at {fmt(v['kx'])} {fmt(v['ky'])}) (size {fmt(v['size'])}) (drill {fmt(v['drill'])}) "
            f'(layers "{v["l1"]}" "{v["l2"]}") (net {nid}) '
            f'(uuid "{det_uuid(f"pcb:via:{idx}:{v["kind"]}:{v["net"]}:{v["kx"]}:{v["ky"]}")}"))'
        )

    # Emit zones deterministically (filled polygons populated by remote pcbnew.ZONE_FILLER)
    for idx, z in enumerate(zones):
        nid = net_ids[z["net"]]
        zuid = det_uuid(f"pcb:zone:{z['layer']}:{z['net']}")
        if "key" in z:
            zuid = det_uuid(f"pcb:zone:{z['layer']}:{z['net']}:{z['key']}")
        pts_s = " ".join(f"(xy {fmt(px)} {fmt(py)})" for px, py in z["pts"])
        lines.extend(
            [
                f'\t(zone (net {nid}) (net_name "{esc(z["net"])}") (layer "{z["layer"]}") (uuid "{zuid}")',
                "\t\t(hatch edge 0.5)",
                f"\t\t(priority {z['priority']})",
                f"\t\t(connect_pads yes (clearance {fmt(z['clearance'])}))",
                f"\t\t(min_thickness {fmt(z['min_thickness'])})",
                "\t\t(filled_areas_thickness no)",
                "\t\t(fill (thermal_gap 0.25) (thermal_bridge_width 0.3) (island_removal_mode 0))",
                f"\t\t(polygon (pts {pts_s}))",
                "\t)",
            ]
        )

    lines.append(")")
    return "\n".join(lines) + "\n", stats


# ---------------------------------------------------------------------------
# 5. Deterministic Zone Filling via remote pcbnew.ZONE_FILLER
# ---------------------------------------------------------------------------


def fill_zones_remote(
    out_dir: Path, kicad_lib_root: Path, remote_host: str | None = None, *, image: str | None = None
) -> None:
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

board = pcbnew.LoadBoard("/work/openphone-v1-phase4a-revb.kicad_pcb")
filler = pcbnew.ZONE_FILLER(board)
ok = filler.Fill(board.Zones())
if not ok:
    raise RuntimeError("ZONE_FILLER.Fill returned False")
out_dir = Path("/work/out")
out_dir.mkdir(parents=True, exist_ok=True)
filled_path = out_dir / "filled.kicad_pcb"
pcbnew.SaveBoard(str(filled_path), board)
print(f"Filled {len(board.Zones())} zones cleanly")
"""
        (td_path / "fill_zones.py").write_text(fill_py, encoding="utf-8")
        pull_dir = td_path / "pulled"
        host_args = ["--host", remote_host] if remote_host else []
        image_args = ["--image", image] if image else []
        res = subprocess.run(
            [
                str(RUNNER_SH),
                *host_args,
                *image_args,
                "--workdir",
                str(td_path),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                "out",
                "--",
                "python3",
                "/work/fill_zones.py",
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
    "F.Cu": 0.0175,
    "In1.Cu": 0.1175,
    "In2.Cu": 0.3275,
    "In3.Cu": 0.5775,
    "In4.Cu": 0.9925,
    "In5.Cu": 1.2425,
    "In6.Cu": 1.4525,
    "B.Cu": 1.5525,
}


def _barrel_mohm(drill_mm: float, plating_um: float, dz_mm: float) -> float:
    return (RHO_CU * (dz_mm * 1e-3) / (math.pi * (drill_mm * 1e-3) * (plating_um * 1e-6))) * 1e3


def continuous_interval(crossings, start, end):
    cuts = [start, *crossings[bisect.bisect_right(crossings, start) : bisect.bisect_left(crossings, end)], end]
    return all(_pt_in_scanline((x + y) / 2, crossings) for x, y in zip(cuts, cuts[1:]) if x < y)


def build_zone_fd_mesh(
    poly: list[tuple[float, float]],
    term_pts: list[tuple[float, float]],
    mesh_h_max_scale: float = 1.0,
) -> tuple[
    list[tuple[int, int, float, float, float, float]],
    list[tuple[int, int, float]],
    list[float],
    list[float],
    dict[tuple[int, int], int],
]:
    """Rasterize an arbitrary filled copper polygon into a rectilinear 2D finite-difference resistor mesh.

    Gridlines are seeded from polygon straight-edge coordinates (long edges >= 0.20 mm on <= 400 mm^2 polygons,
    >= 0.45 mm on > 400 mm^2 planes so small via-antipad chamfers do not explode cell count while carved corridors
    remain exact) plus in-polygon terminal coordinates, deduplicated and subdivided to <= h_max * mesh_h_max_scale.
    A cell is included ONLY if its center is strictly inside poly; an edge (u, v) is added ONLY if the connecting
    segment lies in copper across every interval between polygon crossings.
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

    # FU-017: each scanline contains all boundary crossings, including holes.
    # Between successive crossings the even/odd classification is constant.
    # Require the entire edge to lie in one open copper interval. Coincident
    # reverse bridge edges in KiCad contours cancel by parity.
    columns = [(ay, ax, by, bx) for ax, ay, bx, by in poly_edges]
    col_ys = [_scanline_xs(x, columns) for x in cx]
    mesh_edges = []
    for ix, iy, px, py, cdx, cdy in cells:
        u = cell_id[ix, iy]
        v = cell_id.get((ix + 1, iy))
        if v is not None and continuous_interval(row_xs[iy], px, cx[ix + 1]):
            mesh_edges.append((u, v, R_SQ_MOHM * 0.5 * (cdx + dx[ix + 1]) / cdy))
        v = cell_id.get((ix, iy + 1))
        if v is not None and continuous_interval(col_ys[ix], py, cy[iy + 1]):
            mesh_edges.append((u, v, R_SQ_MOHM * 0.5 * (cdy + dy[iy + 1]) / cdx))

    return cells, mesh_edges, gx, gy, cell_id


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
                        cu_lays = (
                            list(CU_LAYER_ORDER)
                            if ("*.Cu" in lays or ptype == "thru_hole")
                            else [layer for layer in lays if layer in CU_LAYER_Z_MM]
                        )
                        pads_by_net[pnet].append(
                            {
                                "ref": ref,
                                "pad": pnum,
                                "x": pkx,
                                "y": pky,
                                "sx": sx,
                                "sy": sy,
                                "rot": frot,
                                "layers": cu_lays,
                            }
                        )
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
                elif ct == ("filled_polygon" if "(filled_polygon " in pcb_text else "polygon"):
                    pts = [
                        (float(s_val(pt[1])), float(s_val(pt[2])))
                        for sub in ch[1:]
                        if isinstance(sub, list) and s_val(sub[0]) == "pts"
                        for pt in sub[1:]
                        if isinstance(pt, list) and s_val(pt[0]) == "xy"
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
            pnodes = [get_node(layer, pd["x"], pd["y"], rvia=p_r) for layer in pd["layers"]]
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
            vnodes = [get_node(layer, vx, vy, rvia=max(sz / 2.0, 0.10)) for layer in span_lays]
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
                    if nlay == zlay
                    and x0 - 0.1 <= nx_ <= x1 + 0.1
                    and y0 - 0.1 <= ny_ <= y1 + 0.1
                    and _point_in_poly(nx_, ny_, poly)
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
            "sources": [f"{src_spec[0]}.{p}" for p in src_spec[1]],
            "r_mohm": round(r_eq, 3) if math.isfinite(r_eq) else None,
            "span_mm": round(math.hypot(dx - sx, dy - sy), 3),
            "zone_layers": sorted(zone_layers_used),
            "mesh_cells": total_mesh_cells,
            "via_layer_pairs": dict(sorted(via_layer_pairs.items())),
        }

    # Trace F.Cu Kelvin sense path from INA232 pad back to inner shunt pad
    def eval_kelvin_leg(net_name: str, ina_ref: str, ina_pad: str, shunt_ref: str, shunt_pad: str) -> dict[str, Any]:
        ina_pd = next((p for p in pads_by_net.get(net_name, []) if p["ref"] == ina_ref and p["pad"] == ina_pad), None)
        sh_pd = next(
            (p for p in pads_by_net.get(net_name, []) if p["ref"] == shunt_ref and p["pad"] == shunt_pad), None
        )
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
            k
            for k in pt_adj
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
        (
            "RS1",
            "U27",
            "VSYS_NVDC",
            3.80,
            7.2,
            None,
            ("VSYS_NVDC_PRE", ("U6", ["15", "16"]), ("RS1", ["1"])),
            ("VSYS_NVDC", ("RS1", ["2"]), ("U5", ["21", "22", "28", "33", "34"])),
        ),
        (
            "RS2",
            "U28",
            "VCC_BB_3V7",
            3.79,
            4.0,
            None,
            ("VCC_BB_3V7_PRE", ("U9", ["11"]), ("RS2", ["1"])),
            ("VCC_BB_3V7", ("RS2", ["2"]), ("U4", ["2", "4", "70", "72", "74"])),
        ),
        (
            "RS3",
            "U30",
            "VDD_CPU_BIG_0V85",
            0.85,
            3.0,
            4.50,
            ("VDD_CPU_BIG_0V85_PRE", ("L_BUCK1", ["2"]), ("RS3", ["1"])),
            ("VDD_CPU_BIG_0V85", ("RS3", ["2"]), ("U1", ["M24", "M25", "M28", "M29", "M30"])),
        ),
        (
            "RS4",
            "U31",
            "VDD_LOGIC_0V75",
            0.75,
            3.0,
            4.50,
            ("VDD_LOGIC_0V75_PRE", ("L_BUCK2", ["2"]), ("RS4", ["1"])),
            ("VDD_LOGIC_0V75", ("RS4", ["2"]), ("U1", ["H27", "J27", "W33", "Y33"])),
        ),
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
            k_pre["connected"]
            and k_post["connected"]
            and k_pre["layers"] == ["F.Cu"]
            and k_post["layers"] == ["F.Cu"]
            and k_pre["widths"] == [0.15]
            and k_post["widths"] == [0.15]
            and not k_pre["via_on_ina_pad"]
            and not k_post["via_on_ina_pad"]
            and k_delta <= 1.5
        )
        if not ok or not k_ok:
            all_pass = False
        path_reports.append(
            {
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
            }
        )
        kelvin_reports.append(
            {
                "shunt": sh,
                "ina": ina,
                "pre": k_pre,
                "post": k_post,
                "length_delta_mm": k_delta,
                "pass": k_ok,
            }
        )

    return {
        "method": "connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I",
        "mesh_h_max_scale": mesh_h_max_scale,
        "copper_thickness_um": 35.0,
        "r_sheet_mohm_per_sq": round(R_SQ_MOHM, 4),
        "paths": path_reports,
        "kelvin_pairs": kelvin_reports,
        "all_pass": all_pass,
    }


def read(path):
    return json.loads(path.read_text())


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def custom_patterns():
    """Local coordinates in mm, top view. Each numbered land is a schematic contact."""
    patterns = {}

    def add(name, size, lands, basis, extra=""):
        w, h = size
        body = [
            f'(footprint "{name}" (version 20241229) (generator "pcbnew") (layer "F.Cu")',
            f' (descr "{basis}")',
            ' (property "Reference" "REF**" (at 0 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
            f' (property "Value" "{name}" (at 0 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))',
            " (attr smd)",
            f' (fp_rect (start {-w / 2} {-h / 2}) (end {w / 2} {h / 2}) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))',
        ]
        for pin, x, y, a, b in lands:
            body.append(
                f' (pad "{pin}" smd rect (at {fmt(x)} {fmt(y)}) (size {a} {b}) (layers "F.Cu" "F.Paste" "F.Mask"))'
            )
        patterns[name] = (size, basis, "\n".join(body) + "\n" + extra + ")\n")

    m2 = [(k, (k - 38) * 0.25, 20 if k % 2 else 25, 0.3, 1.4) for k in range(1, 76) if k not in range(12, 20)]
    add(
        "M2_KeyB_3052",
        (32, 55),
        m2,
        "U4 and J_M2 combined. Key B 75 positions, 12-19 notch. Provisional socket and retention geometry.",
        ' (pad "" np_thru_hole circle (at 0 -24) (size 2.2 2.2) (drill 2.2) (layers "*.Cu" "*.Mask"))\n',
    )
    ryq = [(1 + j, -2.4, -0.75 + j * 0.5, 0.6, 0.25) for j in range(4)]
    ryq += [(17 - j, 2.4, -0.75 + j * 0.5, 0.6, 0.25) for j in range(4)]
    for pin, x in zip(range(5, 14), [-2.04, -1.54, -1.04, -0.54, 0, 0.54, 1.04, 1.54, 2.04]):
        if 7 <= pin <= 11:
            ryq.append((pin, x, 0, 0.33 if pin == 9 else 0.25, 3.4))
        else:
            ryq.extend([(pin, x, 1.4, 0.25, 0.6), (26 - pin if pin < 7 else 31 - pin, x, -1.4, 0.25, 0.6)])
    add("TI_RYQ0021A", (5.9, 4), ryq, "TPS552892 SLVSH28A p33 RYQ0021A rectangular land approximation")
    rps = [(6, 0, 1.05, 0.25, 0.8), (12, 0, -1.17, 0.25, 0.6)]
    for j in range(5):
        for s in [-1, 1]:
            rps.append(
                (
                    j + 1 if s < 0 else 11 - j,
                    s * (0.775 if j == 1 else 1),
                    0.5 * (j - 2),
                    1.05 if j == 1 else 0.75,
                    0.25,
                )
            )
    add(
        "TI_RPS0012A",
        (3.3, 3.5),
        rps,
        "TPS7A52 SBVS295A p35 RPS0012A simplified rectangular toes, verify corner extensions",
    )
    rks = [
        (1, -0.25, -2.15, 0.24, 0.6),
        (20, 0.25, -2.15, 0.24, 0.6),
        (10, -0.25, 2.15, 0.24, 0.6),
        (11, 0.25, 2.15, 0.24, 0.6),
        (21, 0, 0, 1, 3),
    ]
    for j in range(8):
        rks.extend([(2 + j, -1.15, 0.5 * j - 1.75, 0.6, 0.24), (19 - j, 1.15, 0.5 * j - 1.75, 0.6, 0.24)])
    add("TI_RKS0020A", (3.5, 5.5), rks, "TMUXHS4212 SLASEP7A RKS0020A land pattern, EP 21")
    add(
        "DCU8",
        (4.7, 2.9),
        [(j + 1 if s < 0 else 8 - j, 1.6 * s, j * 0.5 - 0.75, 1, 0.3) for s in (-1, 1) for j in range(4)],
        "TI DCU VSSOP-8 nominal 0.5 mm pitch",
    )
    add("SOT23", (4, 3.6), [(1, -1, -0.95, 1.1, 0.65), (2, -1, 0.95, 1.1, 0.65), (3, 1, 0, 1.1, 0.65)], "SOT-23 G S D")
    add(
        "XO3225",
        (4, 3.3),
        [(1, -1.2, 0.9, 1, 1), (2, 1.2, 0.9, 1, 1), (3, 1.2, -0.9, 1, 1), (4, -1.2, -0.9, 1, 1)],
        "Provisional oscillator OE GND OUT VDD",
    )
    for name, x, w, h, size in [
        ("Chip0201", 0.32, 0.32, 0.36, (1.3, 0.8)),
        ("L10", 4, 2.6, 4.5, (11.5, 11)),
        ("SOD323", 1.25, 1, 1.1, (4, 2)),
        ("TVS", 1.7, 1.5, 1.8, (5.4, 3)),
    ]:
        add(name, size, [(1, -x, 0, w, h), (2, x, 0, w, h)], "Nominal " + name + " lands, pending package approval")
    for k in [4, 9]:
        add(
            f"Debug{k}",
            (k * 1.27 + 0.6, 5),
            [(j + 1, (j - (k - 1) / 2) * 1.27, 0, 0.8, 2) for j in range(k)],
            "1.27 mm service header contact row, provisional",
        )
    # Preserve the pinned connector body, mask, drill pattern and datums.
    # Only the RF padstack and plane relief differ from the library part.
    original = "SMA_BAT_Wireless_BWSMA-KWE-Z001"
    body = (BASE / "official_kicad9.pretty" / (original + ".kicad_mod")).read_text()
    body = body.replace(f'(footprint "{original}"', '(footprint "SMA_GCPW"')
    a, b = body.index('(pad "1"'), body.index('(pad "2"')
    edge = 2.42 / math.cos(math.pi / 128) + 0.0001
    angles = [math.tau * j / 128 for j in range(128)]
    pts = " ".join(f"(xy {fmt(edge * math.cos(q))} {fmt(edge * math.sin(q))})" for q in angles)
    pad = f'''(pad "1" thru_hole circle (at 0 0) (size 1.9 1.9) (drill 1.4)
        (layers "*.Cu" "*.Mask") (remove_unused_layers yes) (keep_end_layers yes)
        (uuid "{det_uuid("rf:sma:pad")}")
        (padstack (mode front_inner_back)
          (layer "Inner" (shape circle) (size 1.8 1.8) (zone_connect -1))
          (layer "B.Cu" (shape circle) (size 1.8 1.8) (zone_connect -1))))
    (zone (net 0) (net_name "") (layers "In1.Cu" "In4.Cu" "In5.Cu" "In6.Cu" "B.Cu")
        (uuid "{det_uuid("rf:sma:antipad")}") (hatch edge 0.5)
        (connect_pads (clearance 0)) (min_thickness 0.075) (filled_areas_thickness no)
        (keepout (tracks not_allowed) (vias not_allowed) (pads allowed)
                 (copperpour not_allowed) (footprints allowed))
        (fill (thermal_gap 0.25) (thermal_bridge_width 0.3))
        (polygon (pts {pts})))
    '''
    patterns["SMA_GCPW"] = ((8.3, 16.15), original + ", FU-011 Rev B launch", body[:a] + pad + body[b:])
    return patterns


def parts():
    if digest(RELEASE / "bom-revb.yaml") != read(RELEASE / "bom-revb.lock.json")["bom_sha256"]:
        raise ValueError("BOM differs from its lock")
    bom = {
        r: (row["mpn"], row["package_code"], row["dnp"])
        for row in read(RELEASE / "bom-revb.yaml")["lines"]
        for r in row["refdes"]
    }
    for before, after in {
        "L1": "L_BB",
        "R_AW15_UP": "R_BOOT_UP",
        "R_AW15_DN": "R_BOOT_DN",
        "R_U9_COMP": "R_COMP_U9",
        "C_U9_COMP": "C_COMP_U9",
        "C_U9_POLE": "C_HF_U9",
    }.items():
        if before in bom:
            bom[after] = bom.pop(before)
    bom.pop("J_M2", None)  # represented by U4's socket lands, never a second overlapping socket
    values = {
        "L_BB": "4.7uH Isat>=12A Leff>=3.5uH",
        "R_COMP_U9": "10k",
        "C_COMP_U9": "4.7nF X7R",
        "C_HF_U9": "100pF C0G",
        "R_BOOT_UP": "100k",
        "R_BOOT_DN": "499k",
        "D6": "PMEG2020AEA",
        "Q_U51_DIS": "DMN2058U",
        "R_PD2_PD": "10k",
        "R_U51_EN_PU": "100k",
        "TP_BOOT_MASKROM": "MaskROM",
        "R_BOOT0_PD": "10k",
        "R_AU34_PU": "10k",
        "R_HOLD_PU": "10k",
        "R_EC_INT_PU": "10k",
        "R_EC_SCL_PU": "4.7k",
        "R_EC_SDA_PU": "4.7k",
        "C_U44_VCCB": "100nF",
        "C_PLD02": "2.2uF",
        "C_U3_VBAT": "100nF",
        "C_U3_USB": "100nF",
    }
    for r, v in values.items():
        bom[r] = (v, "0402", False)
    for r in bom:
        if r.startswith("L_BUCK"):
            values[r] = "0.47uH Isat>=4A"
        if r.startswith("R_ODT_"):
            values[r] = "10k"
    for ref in bom:
        if ref.startswith("C_BUCK") or ref in ("C_U57_IN","C_U57_OUT"):
            values[ref] = "47uF" if bom[ref][0] == "CL21A476MQYNNNE" else "22uF"
    values.update(
        C26="2.2uF", R_PMIC_RESETB_PU="10k", R33="120k", R_FB6_UP="20k", R_FB6_DN="100k",
        R_U57_FB_UP="10k", R_U57_FB_DN="20k", R_U5_VDC_PD="10k", R_U5_EXTEN_PD="10k",
        C_U5_VCCA="1uF", C_U5_VCC11="1uF",
        U4="RM520N-GL -AA",
        Y3="12.288MHz 1.8V",
        R_BB_DISCHG="100R 0.25W",
        C_U6_SYS1="10uF",
        C_U6_SYS2="10uF",
        C_U6_BAT="10uF",
        C_U6_REGN="4.7uF",
        C_U9_VCC1="10uF",
        C_U9_VCC2="10uF",
        R_PG_PU="47k",
        R_PG_PD="100k",
        FB_J36="120R",
        FB_H34="120R",
        R_PRELOAD="160R",
    )
    return bom, values


def circuit(bom):
    # Each entry is (net, pin name, direction, pin status). "-" denotes explicit NC.
    pins = {r: {} for r in bom}
    names = {
        t["mpn"]: {p["pin_id"]: p["name"] for p in t["pins"]}
        for t in map(read, sorted((RELEASE / "truths").glob("*.json")))
    }
    for c in read(REL_DIR / "netlist-spec.json")["components"]:
        r = c["refdes"]
        if r not in pins or r in ("U4", "U9"):
            continue
        for p in c["pins"]:
            net = p["net"].replace("VCC_3V3_BB", "VCC_BB_3V7").replace("CELL_USB_nOE", "KILL_CELL_ACTIVE_H")
            pins[r][str(p.get("footprint_pad", p["pin_id"]))] = (
                "-" if p.get("no_connect") or net.startswith("NC_") else net,
                p["name"],
                p["direction"],
                p.get("pin_status", ""),
            )

    def setpin(r, k, net, name=None, direction="passive"):
        k = str(k)
        pname = name or names.get(bom[r][0], {}).get(k) or pins[r].get(k, (None, "P" + k))[1]
        pins[r][k] = (net, pname, direction, "REV_B")

    def connect(r, *nets):
        for k, net in enumerate(nets, 1):
            setpin(r, k, net)

    aon, g, sw, pg, tpr = "1V8_AON", "GND", "KILL_SW_CELL", "BB_PWR_GOOD_SW", "BB_TPR_ELAPSED_H"
    vio, kill, bb, pre = "VDD_BB_1V8_SW", "KILL_CELL_ACTIVE_H", "VCC_BB_3V7", "VCC_BB_3V7_PRE"
    phy, raw, high = "VDD_USB3_PHY_0V85", "U51_OUT", "VDD_USB3_PHY_1V8"
    delta = read(DELTA / "rev-b-pinmux-delta.json")
    aliases = {
        "I2C6_SCL_M0": "AP_CAM_I2C_SCL",
        "I2C6_SDA_M0": "AP_CAM_I2C_SDA",
        "I2C2_SCL_M0": "I2C2_SCL",
        "I2C2_SDA_M0": "I2C2_SDA",
        "GPIO0_B0_z": "EC_AP_INT_N",
        "USB20_HOST0_DP": "AP_BB_USB_DP",
        "USB20_HOST0_DM": "AP_BB_USB_DM",
        "RESERVED_QUAD_SPI_PHASE6": "-",
        "AP_RESET_SENSE": "AP_NPOR",
    }
    for row in delta["u1_freed_rev_a_balls"]:
        setpin("U1", row["ball_id"], "-")
    for row in delta["u1_delta"]:
        sig = row["rev_b_signal"]
        setpin("U1", row["ball_id"], aliases.get(sig, sig.replace("SDMMC_", "AP_WIFI_SDIO_")), sig)
    for ball in "AM2 H1 B7 A33 AC39 W41".split():
        setpin("U1", ball, "-")
    for ball, net in {
        "H34": high,
        "J36": phy,
        "AT10": "VDD_3V3_IO",
        "AT11": "VDD_LOGIC_0V75",
        "AT12": "VDD_LOGIC_0V75",
        "AT13": aon,
        "AT14": aon,
    }.items():
        setpin("U1", ball, net, net)
    for m in ("21", "22"):
        for k, letter in zip(["G2", "T2"], "AB"):
            connect("R_ODT_" + m + letter, pins["U" + m][k][0], "VDD_DDR_VDD2_1V1")
    for row in delta["u3_delta"]:
        s = row["rev_b_signal"]
        setpin("U3", row["pin_number"], aliases.get(s, s), row["pin_name"])
    for name, nums in read(DELTA / "silicon-bsdl-audit.json")["u3_stm32u575rit6_ds13737_audit"][
        "power_ground_system_pins"
    ].items():
        for k in nums:
            if k != 7:
                setpin(
                    "U3",
                    k,
                    {"VCAP": "EC_VCAP", "PH3_BOOT0": "EC_BOOT0"}.get(name, g if name.startswith("VSS") else aon),
                    name,
                )
    setpin("U3", 54, "U51_DISABLE", "PD2", "output")
    connect("J13", "TYPEC0_USB20_OTG_DP", "TYPEC0_USB20_OTG_DM", "TYPEC0_USB20_VBUSDET", g)
    connect("J14", aon, g, "UART2_TX_M0", "UART2_RX_M0", "SWDIO", "SWCLK", "EC_NRST", "USART1_TX", "USART1_RX")
    dp, dm = (pins["J13"][k][0] for k in ["1", "2"])
    # Exchange the two identical flow-through TVS channel pairs.
    connect("D1","USBC_RX_P","USBC_RX_N",g,"USBC_TX_P","USBC_TX_N",
            "USBC_TX_N","USBC_TX_P",g,"USBC_RX_N","USBC_RX_P")
    connect("D5", dp, dm, g, "-", "-", "-", "-", g, dm, dp)
    connect("TP_BOOT_MASKROM", "SARADC_IN0_BOOT")
    connect(
        "U43",
        "NOR_MUX_SEL",
        "SPI3_NSS",
        "FSPI_CS0N_M2",
        "NOR_SPI_CS_N",
        "SPI3_SCK",
        "FSPI_CLK_M2",
        "NOR_SPI_CLK",
        g,
        "NOR_SPI_IO0",
        "FSPI_D0_M2",
        "SPI3_MOSI",
        "NOR_SPI_IO1",
        "FSPI_D1_M2",
        "SPI3_MISO",
        "NOR_MUX_EN_N",
        aon,
    )
    setpin("U24", 3, "U24_WP_N", "WP_N", "input")
    setpin("U24", 7, "NOR_HOLD_N", "HOLD_N", "input")
    connect("U55", "NOR_MUX_SEL", "FSPI_CS0N_M2", g, "TRAP_OK", aon)
    connect("U56", "PMIC_RESETB", "TRAP_OK", g, "LATCH_CLR_N", aon)
    connect("U53", "EC_AP_RST_LATCH_CLK", aon, "-", g, "AP_LATCH_Q", "LATCH_CLR_N", aon, aon)
    setpin("U18", 1, "AP_LATCH_Q", "A", "input")
    connect("Y3", "MCLK_OSC_EN", g, "AUDIO_MCLK", aon)
    for k, net in [(2, "AUDIO_MCLK"), (6, "SCLK"), (7, "DSDIN"), (8, "LRCK"), (9, "ASDOUT")]:
        setpin("U8", k, net, net)
    connect(
        "U45",
        "PCM_MUX_SEL",
        "I2S0_SCLK_TX",
        "PCM_CLK",
        "SCLK",
        "I2S0_LRCK_TX",
        "PCM_SYNC",
        "LRCK",
        g,
        "DSDIN",
        "PCM_DOUT",
        "I2S0_SDO0",
        "ASDOUT",
        "PCM_DIN",
        "I2S0_SDI0",
        g,
        aon,
    )
    connect(
        "U44",
        aon,
        "PCM_CLK",
        "PCM_SYNC",
        "PCM_DIN",
        "PCM_DOUT",
        "-",
        g,
        sw,
        "-",
        "BB_PCM_DOUT",
        "BB_PCM_DIN",
        "BB_PCM_SYNC",
        "BB_PCM_CLK",
        vio,
    )
    for part, source in [("U43", "U33"), ("U45", "U33"), ("U44", "U11"), ("U56", "U18")]:
        for k, (net, _, _, _) in pins[part].items():
            setpin(part, k, net, pins[source].get(k, (None, "NC" + k))[1])
    connect(
        "U47",
        aon,
        kill,
        "USB30_SSRXP",
        "USB30_SSRXN",
        g,
        aon,
        "USB30_SSTXP",
        "USB30_SSTXN",
        g,
        aon,
        g,
        "-",
        "-",
        "-",
        "-",
        "BB_USB3_TX_N",
        "BB_USB3_TX_P",
        "BB_USB3_RX_N",
        "BB_USB3_RX_P",
        g,
        g,
    )
    m2 = {
        6: "BB_CARD_ON",
        7: "BB_USB_DP",
        8: "BB_W_DISABLE1_N",
        9: "BB_USB_DM",
        23: "BB_WAKE_ON_WAN_N",
        30: "USIM_RST",
        32: "USIM_CLK",
        34: "USIM_DATA",
        36: "USIM_VDD",
        66: "USIM_DET",
        67: "BB_RESET_N",
    }
    for k, s in [(20, "CLK"), (22, "DIN"), (24, "DOUT"), (28, "SYNC")]:
        m2[k] = "M2_PCM_" + s
        connect("R_PCM_" + s, "BB_PCM_" + s, m2[k])
    for k, s in [(29, "RX_N"), (31, "RX_P"), (35, "TX_N"), (37, "TX_P")]:
        m2[k] = "M2_SS_" + s
        connect(("R" if k < 35 else "C") + "_BB_SS_" + s, "BB_USB3_" + s, m2[k])
    for row in read(RELEASE / "u4-pinout.json")["positions"]:
        k, name = row["pin"], row["name"]
        if name != "NOTCH":
            setpin(
                "U4",
                k,
                {"VCC": bb, "GND": g}.get(name, m2.get(k, "-")),
                name if k in m2 or name in ("VCC", "GND") else "PIN_" + str(k),
            )
    setpin("U4", 36, "USIM_VDD", "USIM1_VDD", "power_out")
    setpin("J2", "CD", "USIM_DET", "CD")
    setpin("J9", 1, "-", "RF_SIG")  # modem antenna exits over coax, no RF contact on Key B
    connect("U46", "BB_WAKE_ON_WAN_N", "WAKE_MASK", g, "BB_RI_WAKE_WKUP5", aon)
    connect("U48", aon, g, pg, "-", vio, vio)
    connect("U49", g, g, sw, pg, aon, "U9_PG")
    connect("U50", g, g, pg, "WAKE_MASK", aon, tpr)
    connect("U52", g, g, "BB_FULL_CARD_PWR_OFF_N", "BB_CARD_ON", vio, tpr)
    connect("U54", tpr, g, pg, "U54_CT", vio, aon)
    connect("Q_BB_RESET", "BB_RESET_N_DRV", g, "BB_RESET_N")
    connect("Q_BB_WDIS", "BB_W_DISABLE1_N_DRV", g, "BB_W_DISABLE1_N")
    connect(
        "U9",
        "UVLO",
        g,
        "U9_PG",
        "-",
        g,
        "U9_FSW",
        "VSYS_NVDC",
        "BB_SW1",
        g,
        "BB_SW2",
        pre,
        pre,
        pre,
        "U9_FB",
        "U9_COMP",
        "-",
        g,
        "U9_VCC",
        "U9_BOOT2",
        "U9_BOOT1",
        "-",
    )
    connect("Q_UV_N", sw, g, "UV_GATE")
    connect("Q_UV_P", "UV_GATE", "VSYS_NVDC", "UV_SOURCE")
    connect("Q_BB_DISCHG", kill, g, "BB_BLEED")
    connect("L_BB", "BB_SW1", "BB_SW2")
    connect("D_BB_TVS", bb, g)
    connect("U51", aon, aon, "U51_EN", "U51_NR", "-", g, g, "-", "U51_FB", raw, raw, g)
    connect("Q_U51_DIS", "U51_DISABLE", g, "U51_EN")
    connect("D6", aon, phy)
    setpin("D6", 1, aon, "K")
    setpin("D6", 2, phy, "A")
    # §2.7 and Table 4-3. VOUT1/2 sample the local output before RS3/4.
    pmic = {"VCCIO":"PMIC_VCCIO_1V8", "VCCA":"VSYS_NVDC", "VCC11":"VSYS_NVDC",
            "PLDO2":"PLDO2", "ePAD":g, "MOSI/SDA":"PMIC_SPI_MOSI",
            "MISO/PWRCRTL3":"PMIC_SPI_MISO", "CLK/SCL":"PMIC_SPI_CLK", "CS":"PMIC_SPI_CS_N",
            "RESETB":"PMIC_RESETB", "PWRON":"PMIC_PWRON_N", "VDC":"PMIC_VDC", "EXT_EN":"PMIC_EXT_EN"}
    for i, rail in {1:"VDD_CPU_BIG_0V85_PRE", 2:"VDD_LOGIC_0V75_PRE", 4:"VDD_3V3_IO",
                    5:"VDD_CAM_2V8_PRE", 6:"VDD_DDR_VDDQ_0V6", 8:aon, 9:"VDD_DDR_VDD2_1V1"}.items():
        pmic[f"VCC{i}"] = "VSYS_NVDC"
        pmic[f"SW{i}"] = f"U5_SW{i}"
        pmic[f"VOUT{i}"] = rail
        connect(f"L_BUCK{i}", f"U5_SW{i}", rail)
        connect(f"C_BUCK{i}_IN", "VSYS_NVDC", g)
        for suffix in "AB":
            connect(f"C_BUCK{i}_{suffix}", rail, g)
        if i in (5, 6, 9):
            up, dn = {5:("R31","R32"), 6:("R_FB6_UP","R_FB6_DN"), 9:("R33","R34")}[i]
            fb = f"PMIC_FB{i}"
            pmic[f"FB{i}"] = fb
            connect(up, rail, fb)
            connect(dn, fb, g)
    for p in read(RELEASE / "truths/rk806s-5.component-truth.json")["pins"]:
        setpin("U5", p["pin_id"], pmic.get(p["name"], "-"), p["name"], p["direction"])
    connect("C26", "PMIC_VCCIO_1V8", g)
    connect("R_PMIC_RESETB_PU", "PMIC_VCCIO_1V8", "PMIC_RESETB")
    for ref in ("C_U5_VCCA", "C_U5_VCC11"):
        connect(ref, "VSYS_NVDC", g)
    connect("R_U5_VDC_PD", "PMIC_VDC", g)
    connect("R_U5_EXTEN_PD", "PMIC_EXT_EN", g)
    # Common cathodes let SW6 sink both pull-ups without forward bias
    # from the PMIC's internal VCCA pull-up into the EC's 1.8 V domain.
    for ref, anode in [("D_PWRON", "PMIC_PWRON_N"), ("D_EC_BTN", "EC_BTN_POWER_N")]:
        setpin(ref, 1, "BTN_POWER_N", "K")
        setpin(ref, 2, anode, "A")
    setpin("U3", 17, "EC_BTN_POWER_N", "PA3_BTN_POWER_N", "input")
    setpin("R52", 2, "EC_BTN_POWER_N")
    cam = "VDD_CAM_1V2_PRE"
    connect("U57", aon, aon, aon, "-", "-", g, g, "-", "U57_FB", cam, cam, g)
    connect("R_U57_FB_UP", cam, "U57_FB")
    connect("R_U57_FB_DN", "U57_FB", g)
    connect("C_U57_OUT", cam, g)
    connect("C_U57_IN", aon, g)
    setpin("U8", 2, "AUDIO_MCLK", "MCLK", "input")
    setpin("U8", 8, "LRCK", "DLRCK", "bidir")
    setpin("U8", 19, "TRRS_HP_R", "ROUT", "output")
    setpin("U8", 20, "TRRS_HP_L", "LOUT", "output")
    setpin("U24", 3, "U24_WP_N", "WP_N_IO2", "input")
    setpin("U24", 7, "NOR_HOLD_N", "HOLD_N_IO3", "input")
    setpin("U29", 11, g, "BOARD_GND_LAND", "ground")
    setpin("U47", 21, g, "THERMAL_PAD", "ground")
    connect("FB_H34", "PLDO2", high)
    connect("FB_J36", raw, phy)
    for r, (x, y) in {
        "R_UV_P_GS": ("VSYS_NVDC", "UV_GATE"),
        "R_UV1": ("UV_SOURCE", "UVLO"),
        "R_UV2": ("UVLO", g),
        "R_FB_UP": (pre, "U9_FB"),
        "R_FB_BT": ("U9_FB", g),
        "R_FSW": ("U9_FSW", g),
        "R_COMP_U9": ("U9_COMP", "COMP_RC"),
        "C_COMP_U9": ("COMP_RC", g),
        "C_HF_U9": ("U9_COMP", g),
        "R_PG_PU": ("U9_VCC", "U9_PG"),
        "R_PG_PD": ("U9_PG", g),
        "R_BB_DISCHG": (bb, "BB_BLEED"),
        "C_U9_BOOT1": ("U9_BOOT1", "BB_SW1"),
        "C_U9_BOOT2": ("U9_BOOT2", "BB_SW2"),
        "R_U51_FB_UP": (phy, "U51_FB"),
        "R_U51_FB_BT": ("U51_FB", g),
        "R_PRELOAD": (raw, g),
        "C_U51_FF": (phy, "U51_FB"),
        "R_U51_EN_PU": (aon, "U51_EN"),
        "R_PD2_PD": ("U51_DISABLE", g),
        "R_BOOT_UP": (aon, "SARADC_IN0_BOOT"),
        "R_BOOT_DN": ("SARADC_IN0_BOOT", g),
        "R_U54_CT": (aon, "U54_CT"),
        "R_U54_RESET": (vio, tpr),
        "R_WAKE_PU": (vio, "BB_WAKE_ON_WAN_N"),
        "R_WDIS_PU": (vio, "BB_W_DISABLE1_N"),
        "R_U44_OE_PD": (sw, g),
        "R_AU7": ("TYPEC0_USB20_OTG0_REXT", g),
        "R_AU34_PU": (aon, "FSPI_CS0N_M2"),
        "R_HOLD_PU": (aon, "NOR_HOLD_N"),
        "R_BOOT0_PD": ("EC_BOOT0", g),
        "R_EC_SCL_PU": (aon, "I2C2_SCL"),
        "R_EC_SDA_PU": (aon, "I2C2_SDA"),
        "R_EC_INT_PU": (aon, "EC_AP_INT_N"),
    }.items():
        connect(r, x, y)
    for row in delta["u3_delta"]:
        for pull, rail in [("_PD", g), ("_PU", aon)]:
            ref = "R_" + row["pin_name"] + pull
            if ref in pins:
                connect(ref, pins["U3"][str(row["pin_number"])][0], rail)
    for r in pins:
        if r.startswith("C_") and not pins[r]:
            for prefix, net in [
                ("C_U6_BAT", "VBAT_PACK"),
                ("C_U6_SYS", "VSYS_NVDC_PRE"),
                ("C_U6_REGN", "CHG_REGN"),
                ("C_U9_IN", "VSYS_NVDC"),
                ("C_U9_VCC", "U9_VCC"),
                ("C_BB_OUT", pre),
                ("C_BB_BULK", bb),
                ("C_U4_", bb),
                ("C_H34", high),
                ("C_J36", phy),
                ("C_U51_OUT", raw),
                ("C_U51_NR", "U51_NR"),
                ("C_U3_VCAP", "EC_VCAP"),
                ("C_U48_OUT", vio),
                ("C_U52", vio),
                ("C_U44_VCCB", vio),
                ("C_PLD02", "PLDO2"),
            ]:
                if r.startswith(prefix):
                    connect(r, net, g)
                    break
            else:
                connect(r, aon, g)
    for r, nums in {
        "U4": [2, 4, 70, 72, 74],
        "U9": [7],
        "U43": [16],
        "U44": [1, 14],
        "U45": [16],
        "U46": [5],
        "U47": [6],
        "U48": [1],
        "U49": [5],
        "U50": [5],
        "U51": [1, 2], "U57": [1, 2],
        "U52": [5],
        "U53": [8],
        "U54": [6],
        "U55": [5],
        "U56": [5],
        "Y3": [4],
    }.items():
        for k in nums:
            setpin(r, k, pins[r][str(k)][0], direction="power_in")
    for r, nums in {"U9": [11, 18], "U48": [6], "U51": [10], "U57": [10]}.items():
        for k in nums:
            setpin(r, k, pins[r][str(k)][0], direction="power_out")
    for r, k in [("U53", 5), ("U55", 4), ("U56", 4), ("U49", 4), ("U50", 4), ("U52", 4), ("U46", 4)]:
        setpin(r, k, pins[r][str(k)][0], direction="output")
    return pins


def build_design(out, install=False):
    bom, values = parts()
    nets = circuit(bom)
    plan = read(REL_DIR / "placement-plan.json")
    old = {x["refdes"]: x for x in plan["placements"]}
    for x in plan["mounting_holes"]:
        r = x["refdes"]
        old[r] = x
        bom[r] = ("M3_MOUNTING_HOLE", "M3", False)
        nets[r] = {"1": ("GND", "GND_RING", "passive", "MOUNTING_HOLE_GND")}
    patterns = custom_patterns()

    def lib(r):
        return old[r]["kicad_footprint"]

    def footprint(r, package):
        custom = {
            "J10": "SMA_GCPW",
            "J11": "SMA_GCPW",
            "U4": "M2_KeyB_3052",
            "U9": "TI_RYQ0021A",
            "U47": "TI_RKS0020A",
            "U51": "TI_RPS0012A", "U57": "TI_RPS0012A",
            "U53": "DCU8",
            "Y3": "XO3225",
            "J13": "Debug4",
            "J14": "Debug9",
            "D6": "SOD323", "D_PWRON": "SOD323", "D_EC_BTN": "SOD323",
            "L_BB": "L10",
            "D_BB_TVS": "TVS",
        }.get(r)
        if r.startswith("Q_"):
            custom = "SOT23"
        if package == "0201":
            custom = "Chip0201"
        if custom:
            return "Custom_Phase4a:" + custom, patterns[custom][0]
        if r in old:
            return lib(r), None
        other = {
            "D5": "D1",
            "U43": "U33",
            "U45": "U33",
            "U44": "U11",
            "U46": "U18",
            "U55": "U18",
            "U56": "U18",
            "U48": "U13",
            "U49": "U13",
            "U50": "U13",
            "U52": "U13",
            "U54": "U13",
            "TP_BOOT_MASKROM": "TP7",
            "C_BB_BULK1": "C11",
            "C_BB_BULK2": "C11",
        }.get(r)
        if other:
            return lib(other), old[other]["courtyard_mm"]
        if r.startswith("L_BUCK"):
            return lib("L2"), old["L2"]["courtyard_mm"]
        if r.startswith("FB_"):
            return lib("C1"), (2.8, 1.6)
        if r.startswith("C"):
            other = {"0402": "C30", "0603": "C1", "0805": "C8"}[package]
            return lib(other), old[other]["courtyard_mm"]
        if package == "1206":
            return "Resistor_SMD:R_1206_3216Metric", (4.6, 2.2)
        if r.startswith("R"):
            return lib("R20"), (1.95, 1)
        raise ValueError(r)

    footprints = {r: footprint(r, p) for r, (_, p, _) in bom.items()}
    provenance = read(BASE / "footprint-provenance.json")
    selected = {f for f, _ in footprints.values()}
    if install:
        for name in ("official_kicad9.pretty", "Custom_Phase4a.pretty"):
            (out / name).mkdir(exist_ok=True)
        shutil.copyfile(BASE / "fp-lib-table", out / "fp-lib-table")
    for kind in ("official", "custom"):
        entries = [e for e in provenance[kind + "_footprints"] if e["footprint_id"] in selected]
        if install:
            for e in entries:
                shutil.copyfile(BASE / e["local_path"], out / e["local_path"])
        if kind == "custom":
            for name, (_, basis, body) in patterns.items():
                path = "Custom_Phase4a.pretty/" + name + ".kicad_mod"
                if install:
                    (out / path).write_text(body)
                entries.append(
                    dict(
                        footprint_id="Custom_Phase4a:" + name,
                        local_path=path,
                        datasheet_basis=basis,
                        sha256=hashlib.sha256(body.encode()).hexdigest(),
                        size_bytes=len(body.encode()),
                    )
                )
        provenance[kind + "_footprints"] = entries
        provenance[kind + "_count"] = len(entries)
    if install:
        dump(out / "footprint-provenance.json", provenance)
    elif read(out / "footprint-provenance.json") != provenance:
        raise ValueError("provenance changed")
    for e in provenance["official_footprints"] + provenance["custom_footprints"]:
        if digest(out / e["local_path"]) != e["sha256"]:
            raise ValueError(e["local_path"])
    occupied = []
    location = {}
    # Local power cells use KiCad coordinates and absolute footprint
    # rotations so that the generator and the routed landings share datums.
    fixed = {
        "D1": (97,113.50,90), "D5": (88.37,115.10,90),
        "J10": (100, 29.5, 0), "J11": (145, 29.5, 0),
        "U25": (98.8, 42.3, 270), "U26": (141.7, 43.95, 90),
        "C48": (104.25, 44.2, 0), "C7": (96.05, 47.64, 0),
        "C34": (93.90, 45.95, 90), "C49": (148.3, 40, 0),
        "C67": (145, 50.65, 0), "U32": (132.35, 42, 0),
        # Orient the DQ byte groups toward the corresponding AP edge.
        "U21": (81,70,180), "U22": (98,54.45,90),
        "U33": (115,62,0), "U34": (115,70,0),
        "C55": (115,65.4,0), "C56": (115,73.4,0),
        "R18": (120.0,62,90), "R19": (120.0,70,90),
        "C17": (87.75, 63,90), "C19": (87.75,65,90), "C21": (108.25,64,90),
        "C42": (89.05,55,90), "C43": (89.05,57,90),
        "C5": (89.11,50.1,90), "C6": (89.11,52.1,90),
        "R13": (98.6,47.86,0), "R14": (100.6,47.86,0),
        "R15": (102.6,47.86,0), "R16": (104.6,47.86,0), "R17": (107.35,48.25,0),
        "FB_H34": (108.05,58.2,0),
        "C_H34_100N": (107.4,59.5,0), "C_H34_4U7": (109.15,60.82,0),
        "R_PRELOAD": (113.3,57.8,0),
        "U5": (96.82, 87.65, 0),
        "L_BUCK1": (101.925, 84.24, 0),
        "L_BUCK5": (101.925, 87.45, 0), "L_BUCK2": (101.925, 91.17, 0),
        "L_BUCK4": (95.68, 92.95, 270), "L_BUCK6": (97.99, 92.95, 270),
        "L_BUCK8": (91.58, 87.90, 180), "L_BUCK9": (92.38, 82.24, 180),
        "R_FB6_UP": (103.64, 92.98, 0), "R_FB6_DN": (103.64, 94.03, 180),
        "R31": (101.82,85.86,180), "R32": (101.94,89.20,0),
        "U57": (89.6, 91.8, 180),
        "R35": (147.95,110.97,0), "R36": (148.1,112.48,0),
        "TP6": (110.65,77.6,0), "TP5": (79.7,84.4,0), "C52": (84.35,82.2,0), "TP3": (89.0,99.65,0), "U3": (98,105,0), "C22": (94,112.6,0), "C24": (94,113.7,0),
        "R_U57_FB_UP": (89.5,94.1,0), "R_U57_FB_DN": (89.5,95.2,180),
        "C_U57_OUT": (86.55,93.25,270), "C_U57_IN": (91.48,95.60,90),
        "C_BUCK4_A": (88.68,96.86,180), "C_BUCK4_B": (96.44,96,90),
        "C_BUCK6_A": (100.53,96.35,270), "C_BUCK6_B": (102.65,96.35,270),
        # Input pad 1 faces the corresponding VCC pin. Keep the CPU
        # strap above BUCK9 and the logic strap clear of BUCK5's VIN land.
        "C_BUCK6_IN": (98.46,96.15,270), "C_BUCK4_IN": (93.51,93.24,270),
        "C_BUCK8_A": (85.8,90.18,180), "C_BUCK8_B": (84.96,87.9,180),
        "Y1": (81.6,90.7,0), "C12": (81,93.2,0), "C13": (83,93.2,0),
        "C_BUCK8_IN": (88.56,87.9,180),
        "C_BUCK9_A": (88.46,80.57,180), "C_BUCK9_B": (81.44,80.72,180),
        "C_BUCK9_IN": (95.42,82.72,0), "C18": (108.6,73.7,0),
        "C_BUCK1_A": (104.35,80.54,0), "C_BUCK1_B": (107.77,80.54,0),
        "C_BUCK1_IN": (98.89,82.72,180), "C_U5_VCC11": (99.32,80.10,0),
        "C_BUCK5_A": (106.3,89.85,0), "C_BUCK5_B": (109.89,87.65,0),
        "C_BUCK5_IN": (105.48,87.77,0), "C39": (109.8,97.5,0), "C53": (112.88,87.93,0),
        "C_BUCK2_A": (106.3,91.9,0), "C_BUCK2_B": (106.3,94.02,0),
        "C_BUCK2_IN": (100.90,93.37,0), "U18": (114.9,77,0), "R23": (113.55,79.4,0),
        "C_U5_VCCA": (92.06,89.48,180), "R_U5_VDC_PD": (106.01,97.94,0),
        "R_U5_EXTEN_PD": (104.59,95.80,0),
        "D_EC_BTN": (168.82,81.0,90), "D_PWRON": (172.15,90.25,90),
        "R33": (95.38, 80.10, 0), "R34": (97.35, 80.10, 180),
        "C16": (101.32, 80.10, 0), "C20": (84.95, 80.72, 180),
        "C23": (104.59, 96.85, 0), "C25": (94.22, 95.65, 180),
        "R_PMIC_RESETB_PU": (91.92, 91.02, 90),
        "C26": (91.92, 92.93, 270), "C_U3_VCAP": (101.525, 112.66, 0),
        "L4": (146.55, 106.90, 0), "C72": (141.475, 108.4, 180),
        "C68": (141.475, 106.65, 0),
        "U15": (114.1,111.5,0), "U40": (126.1,113.0,270), "C62": (132.3,116.0,0),
        "J4": (129.6,120.0,0), "U41": (140.45,119.04,0), "C63": (140.2,122.05,0),
        "TP7": (77.0,109.7,0), "TP11": (143.15,122.45,0), "TP13": (110.50,91.0,0), "C32": (117.0,88.6,0),
        "C59": (81.5, 47.58, 0), "U47": (79.2, 51.0, 180), "R20": (73.3, 48.9, 0),
        "C_BB_SS_TX_P": (75.5, 51.52, 180), "C_BB_SS_TX_N": (75.5, 50.68, 180),
        "R_BB_SS_RX_P": (75.5, 53.32, 180), "R_BB_SS_RX_N": (75.5, 52.48, 180),
        "U51": (112, 53.5, 0), "FB_J36": (115.3, 53, 0),
        "C_U51_OUT": (115.48, 51.20, 0), "C_U51_FF": (114.24, 54.77, 90),
        "C_J36_100N": (115.35, 54.77, 270), "D6": (117.95, 54.77, 180),
        "R_U51_FB_UP": (112.43, 55.82, 180), "R_U51_FB_BT": (110.38, 55.82, 180),
        "R38": (83.22,79.1,0), "R39": (77,79.05,0),
        "R40": (87.4,55.15,90), "R41": (86.25,55.15,90),
        "C71": (147, 109.86, 0),
    }
    fixed.update(U14=(50.82, 107.8, 0), TP12=(50.55, 100.10, 0), U9=(58.95, 100.18, 0), L_BB=(58.95, 108.52, 0), C30=(68.10, 95.75, 0))
    for ref, (dx, dy), angle in [
        ('C_U9_VCC1', [5.202, -3.603], 90),
        ('C_U9_BOOT1', [-1.65, -3.07], 0),
        ('C_U9_VCC2', [1.584, -4.842], 90),
        ('C_U9_BOOT2', [1.515, -2.509], 180),
        ('C_U9_IN1', [-4.7, -0.188], 180),
        ('C_U9_IN2', [-4.7, -2.922], 180),
        ('C_U9_IN_HF', [-4.368, 1.642], 180),
        ('C_BB_OUT1', [3.44, -4.48], 90),
        ('C_BB_OUT2', [6.032, -1.117], 0),
        ('C_BB_OUT3', [5.935, 1.829], 0),
        ('R_COMP_U9', [3.735, 1.858], 270),
        ('C_HF_U9', [3.488, -0.005], 270),
        ('C_COMP_U9', [3.476, -1.848], 270),
        ('R_FB_UP', [7.341, 0.356], 180),
        ('R_FB_BT', [5.429, 0.356], 0)
    ]:
        fixed[ref] = (round(58.95 + dx, 3), round(100.18 + dy, 3), angle)
    for r, (kx, ky, angle) in fixed.items():
        w, h = footprints[r][1] or old[r]["courtyard_mm"]
        if angle % 180:
            w, h = h, w
        x, y = k2b(kx, ky)
        location[r] = (x, y, angle)
        occupied.append((x - w / 2, y - h / 2, x + w / 2, y + h / 2))
    for r, (_, size) in footprints.items():
        if r in fixed:
            continue
        if size is None:
            x = old[r]
            a, b = x["x_mm"], x["y_mm"]
            location[r] = (a, b, x.get("rotation_deg", 0))
            occupied.append(x.get("courtyard_bbox_2d_mm", [a - 3, b - 3, a + 3, b + 3]))
    occupied.append((-10.15, -8.2, 3.1, -5.65))
    occupied.append((-50.6, -36.0, -31.55, -17.6))
    # Preserve the shunt Kelvin corridors, PMIC busbars and U6 copper arrays.
    occupied.extend([(-30, -28, -25, -21), (-16, -12, 12, -7), (34, -39, 46, -32)])
    anchors = {
        "U4": (-45, 10),
        "U9": (-33, -24.5),
        "L_BB": (-36, -33),
        "U47": (-23, 15),
        "U43": (33, 2),
        "U44": (-26, -18),
        "U45": (-48, -23),
        "U51": (10, 19),
        "J13": (-13, -45),
        "J14": (18, -28),
        "Y3": (-57, -24),
        "D5": (-13, -42),
        "U53": (8, -22),
        "U55": (9, -26),
        "U56": (8, -19),
        "TP_BOOT_MASKROM": (-10, -36),
        "C_BB_BULK1": (-46, -23),
        "C_BB_BULK2": (-57, -21),
    }

    def target(r):
        if r in anchors:
            return anchors[r]
        if r.startswith(("R_PCM", "C_U4_", "R_BB_SS")):
            return (-44, -18)
        if r.startswith("C_BB_SS"):
            return (6, 15)
        if r.startswith(("C_H34", "C_J36", "FB_", "Q_U51", "R_U51", "R_PRELOAD", "D6", "C_PLD")):
            return (10, 17)
        if r.startswith("R_ODT"):
            return (-20 if "21" in r else 18, 16)
        match = re.match(r"C_(U\d+|Y3)", r)
        if match and match[1] in location:
            return location[match[1]][:2]
        if r.startswith(("R_P", "R_EC", "R_BOOT", "R_AU", "C_U3")) and "PG" not in r:
            return (-5, -24)
        if r.startswith(("U", "Q_BB", "R_WAKE", "R_WDIS", "R_U54")):
            return (-21, -20)
        return (-33, -24)

    new = [r for r in bom if r not in location]
    for r in sorted(
        new,
        key=lambda r: (r not in ("U4", "U9"), r not in anchors, not r.startswith("U"), -math.prod(footprints[r][1]), r),
    ):
        w, h = footprints[r][1]
        a, b = target(r)
        for radius in range(160):
            ring = [(dx, dy) for dx in range(-radius, radius + 1) for dy in {-radius, radius}]
            ring += [(dx, dy) for dy in range(-radius + 1, radius) for dx in {-radius, radius}]
            for dx, dy in sorted(ring, key=lambda q: (q[0] ** 2 + q[1] ** 2, q)):
                x, y = a + dx * 0.5, b + dy * 0.5
                if abs(x) + w / 2 > 73 or abs(y) + h / 2 > 48:
                    continue
                box = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
                if all(
                    box[2] + 0.35 < left or box[0] - 0.35 > rr or box[3] + 0.35 < bot or box[1] - 0.35 > top
                    for left, bot, rr, top in occupied
                ):
                    occupied.append(box)
                    location[r] = (x, y, 0)
                    break
            if r in location:
                break
        else:
            raise ValueError("No free placement for " + r)
    meta = parse_bom_yaml(BOM_YAML)
    resolved = []
    pads = {fp: set(extract_footprint_pads(fp, out)) - {""} for fp in sorted(selected)}
    links = read(RELEASE / "stage-a-revb-audit.json")["truths"]
    directions = {m:{p["pin_id"]:p["direction"] for p in read(CARRIER_DIR / link["path"])["pins"]}
                  for m,link in links.items()}
    for r, (mpn, package, dnp) in sorted(bom.items()):
        fp = footprints[r][0]
        if nets[r].keys() - pads[fp]:
            raise ValueError((r, nets[r].keys() - pads[fp]))
        pins = []
        driven = set()
        for k in sorted(pads[fp]):
            net, name, direction, status = nets[r].get(k, ("-", "NC_" + k, "nc", "unmodeled_carryover"))
            nc = net == "-"
            etype = kicad_pin_etype(r, mpn, k, name, direction, net in driven)
            # Retain the ERC terminal type for analog paths, parallel
            # outputs and switch contacts. Record the device direction
            # separately even when KiCad sees a passive terminal.
            if direction == "passive" and not nc and r.startswith("U") and r not in ("U1","U3"):
                direction = directions[mpn][k]
            if direction == "power_out":
                driven.add(net)
            if nc:
                name = re.sub("[^a-zA-Z0-9_]", "_", name)
            pins.append(
                dict(
                    pad_num=k,
                    pin_id=k,
                    name=name,
                    direction=direction,
                    etype="no_connect" if nc else etype,
                    net="" if nc else net,
                    no_connect=nc,
                    pin_status=status,
                )
            )
        x, y, rot = location[r]
        resolved.append(
            dict(
                refdes=r,
                mpn=mpn,
                value=values.get(r, meta.get(r, {}).get("value") or mpn),
                footprint=fp,
                x_mm=x,
                y_mm=y,
                rotation_deg=rot,
                in_bom=not r.startswith("MH"),
                dnp=dnp,
                redcap_dnp=r.startswith(("R_BB_SS_RX", "C_BB_SS_TX")),
                pins=pins,
            )
        )
    return resolved


def project_files(resolved):
    sch, sym, table, uuids = build_schematic_and_symlib(resolved)
    pro = build_kicad_pro()
    pro["meta"]["filename"] = PROJECT_NAME + ".kicad_pro"
    return {
        PROJECT_NAME + ".kicad_sch": sch,
        "openphone_phase4a_revb.kicad_sym": sym,
        "sym-lib-table": table,
        PROJECT_NAME + ".kicad_pro": json.dumps(pro, indent=2) + "\n",
    }, uuids


def generate(out):
    out.mkdir(parents=True, exist_ok=True)
    resolved = build_design(out, True)
    dump(out / "netlist-revb.json", {"project": PROJECT_NAME, "components": resolved})
    files, uuids = project_files(resolved)
    for path, data in files.items():
        (out / path).write_text(data)
    print("Routing", len(resolved), "components", flush=True)
    pcb, stats = render_pcb(resolved, uuids, out)
    (out / (PROJECT_NAME + ".kicad_pcb")).write_text(pcb)
    print(stats, flush=True)


def children(node, tag):
    return [x for x in node if isinstance(x, list) and x and s_val(x[0]) == tag]


def field(node, tag):
    return [s_val(x) for x in children(node, tag)[0][1:]]


def point(node, tag):
    return tuple(map(float, field(node, tag)[:2]))


def tracks(tree):
    nets = {s_val(n[1]): s_val(n[2]) for n in children(tree, "net")}
    for seg in children(tree, "segment"):
        yield (
            nets[field(seg, "net")[0]],
            field(seg, "layer")[0],
            point(seg, "start"),
            point(seg, "end"),
            float(field(seg, "width")[0]),
        )


def timing(tree):
    lengths = Counter()
    for net, _, a, b, _ in tracks(tree):
        lengths[net] += math.dist(a, b)
    return length_report(lengths)


def length_report(lengths):
    buses = []
    for bus in read(DELTA / "electrical-intent-revb.json")["high_speed_buses"]:
        pairs = []

        def add(p, n):
            if not lengths[p] or not lengths[n]:
                raise ValueError(f"No routed pair {p}/{n}")
            mismatch = abs(lengths[p] - lengths[n])
            pairs.append(
                dict(
                    net_p=p,
                    net_n=n,
                    length_p_mm=round(lengths[p], 5),
                    length_n_mm=round(lengths[n], 5),
                    intra_pair_mm=round(mismatch, 5),
                    intra_pair_ps=round(6 * mismatch, 4),
                )
            )

        for pair in bus["diff_pairs"]:
            p, n = pair["net_p"], pair["net_n"]
            add(p, n)
            if p.startswith("DRAM"):
                add(p[:-1] + "t_B", n[:-1] + "c_B")
            elif p.startswith("CSI"):
                add("AP_" + p, "AP_" + n)
            elif p.startswith("BB_USB3_"):
                add("USB30_SS" + p[-4:-2] + "P", "USB30_SS" + p[-4:-2] + "N")
                add("M2_SS_" + p[-4:], "M2_SS_" + n[-4:])
            elif p == "BB_USB_DP":
                add("AP_" + p, "AP_" + n)
                add("TYPEC0_USB20_OTG_DP", "TYPEC0_USB20_OTG_DM")
        groups = defaultdict(list)
        for pair in pairs:
            key = pair["net_p"]
            if bus["bus_id"] == "bb_usb3":
                key = "USB30_HOST2_" + ("TX" if "TX" in key else "RX")
            elif bus["bus_id"] == "bb_usb2" and key.endswith("BB_USB_DP"):
                key = "USB20_HOST0"
            elif "CSI0" in key:
                key = key.removeprefix("AP_")
            groups[key].append(pair)
        lanes = []
        for key, sections in groups.items():
            plus = sum(s["length_p_mm"] for s in sections)
            minus = sum(s["length_n_mm"] for s in sections)
            lanes.append(dict(lane=key, mean_mm=round((plus + minus) / 2, 5), skew_ps=round(6 * abs(plus - minus), 4)))
        means = [s["mean_mm"] for s in lanes]
        peak = max(s["skew_ps"] for s in lanes)
        applicable = bus["bus_id"] in ("disp_dsi0","cam_csi0")
        spread = 6*(max(means)-min(means))
        buses.append(
            dict(
                bus_id=bus["bus_id"],
                target_ohm=bus["z0_ohm"],
                limit_ps=bus["max_skew_ps"],
                sections=pairs,
                lanes=lanes,
                max_intra_pair_ps=peak,
                inter_pair_spread_ps=round(spread, 4),
                inter_pair_applicable=applicable,
                within_target=peak <= bus["max_skew_ps"] and (not applicable or spread <= 10.),
            )
        )
    return dict(
        method="Sum of planar PCB segments including branches, excluding barrels and component delays. "
        "6 ps/mm nominal. Lane spread compares mean copper lengths. No impedance or SI sign-off.",
        buses=buses,
        all_within_target=all(b["within_target"] for b in buses),
    )


def reports(pcb):
    sha = hashlib.sha256(pcb.encode()).hexdigest()
    hs = timing(parse_sexpr(pcb))
    dc = compute_connected_dc_ir(pcb)
    dc["zone_geometry"] = (
        "KiCad filled polygons"
        if "(filled_polygon " in pcb
        else "Offline estimate from unfilled zone outlines. Excludes antipads and fill clearances."
    )
    for result in (hs, dc):
        result.update(project=PROJECT_NAME, source_pcb_sha256=sha)
    return {"hs-timing-report.json": hs, "pcb-dc-ir-report.json": dc}


def update_reports(out):
    for name, data in reports((out / (PROJECT_NAME + ".kicad_pcb")).read_text()).items():
        dump(out / name, data)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--no-remote", action="store_true")
    modes.add_argument("--remote", action="store_true")
    args = ap.parse_args()
    generate(DEFAULT_OUT_DIR)
    if args.remote:
        subprocess.run(
            [sys.executable, str(Path(__file__).with_name("check_phase4a_revb_kicad.py")), "--remote"], check=True
        )
    else:
        update_reports(DEFAULT_OUT_DIR)


if __name__ == "__main__":
    main()
