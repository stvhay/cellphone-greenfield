#!/usr/bin/env python3
"""Deterministic pure-stdlib extractor for Phase 4a Rev A.2 manufacturing release inputs.

Reads finished READ-ONLY KiCad 9, BOM lock, placement, mechanical-contract, netlist-spec,
and PartRecord inputs and deterministically emits 5 JSON files into `--out-dir` (default:
`designs/phase4a-carrier/rev-a-release`):
  - pcb-metrics.json         (100% extracted from actual .kicad_pcb & .kicad_pro)
  - compliance.json          (9/9 esd_ports verified via layer-aware connected-copper BFS on .kicad_pcb)
  - bom-manifest-rows.json   (80 Rev A.2 BOM lines / 213 placements bound to bom.lock & PartRecords)
  - cpl-manifest-rows.json   (213 real CPL rows bound to KiCad live CPL & placement-plan <= 0.01 mm)
  - fab-artifacts-input.json (28 real KiCad fab artifacts + generated bom + explicit odbpp unavailable)
"""

from __future__ import annotations

import argparse
from collections import deque
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
KICAD_DIR = CARRIER_DIR / "kicad"
DEFAULT_OUT_DIR = CARRIER_DIR / "rev-a-release"

PCB_PATH = KICAD_DIR / "openphone-v1-phase4a.kicad_pcb"
PRO_PATH = KICAD_DIR / "openphone-v1-phase4a.kicad_pro"
FAB_MANIFEST_PATH = KICAD_DIR / "fab-export-manifest.json"
DC_IR_REPORT_PATH = KICAD_DIR / "pcb-dc-ir-report.json"
BOM_LOCK_PATH = CARRIER_DIR / "bom.lock.json"
PLACEMENT_PLAN_PATH = DEFAULT_OUT_DIR / "placement-plan.json"
MECHANICAL_CONTRACT_PATH = DEFAULT_OUT_DIR / "mechanical-contract.json"
NETLIST_SPEC_PATH = DEFAULT_OUT_DIR / "netlist-spec.json"

EXPECTED_BOM_LINES = 80
EXPECTED_PLACEMENTS = 213
EXPECTED_PART_RECORDS = 29
EXPECTED_FAB_ARTIFACTS = 28
EXPECTED_ACTIVE_NETS = 277
EXPECTED_NC_PINS = 54
EXPECTED_DC_IR_SCHEMA = "0.3.0"
EXPECTED_DC_IR_METHOD = "connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I"
CONTINUOUS_GND_PLANE_MIN_MM2 = 10000.0
CU_LAYER_ORDER_DEFAULT: tuple[str, ...] = (
    "F.Cu",
    "In1.Cu",
    "In2.Cu",
    "In3.Cu",
    "In4.Cu",
    "In5.Cu",
    "In6.Cu",
    "B.Cu",
)

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
ARTIFACT_FORMAT_BY_KIND = {
    "cpl": "CSV",
    "drill_map": "RS-274X",
    "excellon_drill": "Excellon",
    "gerber": "RS-274X",
    "gerber_job": "Gerber-Job",
    "ipc2581": "IPC-2581C",
}

# R2-7: Exposed mechanical datum kinds requiring physical ESD TVS protection (matches dfm-compliance-mcp)
EXPOSED_DATUM_KINDS = frozenset({"usb_c", "power_button", "volume_button", "kill_switch", "sim_tray"})

# R2-7: TI TPD4E05U06DQAR (USON-10, SLVSB91) IEC 61000-4-2 ratings and physical pad layout
TVS_MPN = "TPD4E05U06DQAR"
TVS_IEC_CONTACT_KV = 12.0
TVS_IEC_AIR_KV = 15.0
TVS_GND_PADS: tuple[str, ...] = ("3", "8")
TVS_CHANNEL_PAD_PAIRS: tuple[tuple[str, str], ...] = (("1", "10"), ("2", "9"), ("4", "7"), ("5", "6"))

# R2-7: Physical mapping of all 9 exposed ports -> (port_id, kind, port_refdes, required_nets, expected_tvs_refs)
EXPOSED_ESD_PORT_SPEC: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "port_usb_c",
        "usb_c",
        "J1",
        ("USBC_TX_P", "USBC_TX_N", "USBC_RX_P", "USBC_RX_N", "USB_CC1", "USB_CC2", "VBUS_USB_C"),
        ("D1", "D2"),
    ),
    ("btn_power", "power_button", "SW6", ("BTN_POWER_N",), ("D4",)),
    ("btn_volume", "volume_button", "SW7", ("BTN_VOLUME_N",), ("D4",)),
    ("sw_kill_cellular", "kill_switch", "SW1", ("KILL_SW_CELL",), ("D3",)),
    ("sw_kill_wifi_bt", "kill_switch", "SW2", ("KILL_SW_WIFI",), ("D3",)),
    ("sw_kill_mic", "kill_switch", "SW3", ("KILL_SW_MIC_3V3",), ("D3",)),
    ("sw_kill_cam", "kill_switch", "SW4", ("KILL_SW_CAM",), ("D3",)),
    ("sw_kill_gnss", "kill_switch", "SW5", ("KILL_SW_GNSS",), ("D4",)),
    ("sim_tray", "sim_tray", "J2", ("USIM_DATA",), ("D2",)),
)

# Exact set of protected signal nets authorized on each TVS array (rejects unrelated nets on D1-D4)
ALLOWED_TVS_NETS_BY_REF: dict[str, frozenset[str]] = {
    "D1": frozenset({"USBC_TX_P", "USBC_TX_N", "USBC_RX_P", "USBC_RX_N"}),
    "D2": frozenset({"USB_CC1", "USB_CC2", "VBUS_USB_C", "USIM_DATA"}),
    "D3": frozenset({"KILL_SW_CELL", "KILL_SW_WIFI", "KILL_SW_MIC_3V3", "KILL_SW_CAM"}),
    "D4": frozenset({"KILL_SW_GNSS", "BTN_POWER_N", "BTN_VOLUME_N"}),
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_json_sha256(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def parse_sexpr(text: str) -> list[Any]:
    """Minimal iterative pure-stdlib S-expression parser for KiCad files."""
    root: list[Any] = []
    stack: list[list[Any]] = [root]
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch == "(":
            lst: list[Any] = []
            stack[-1].append(lst)
            stack.append(lst)
            i += 1
        elif ch == ")":
            if len(stack) <= 1:
                raise ValueError("unbalanced closing parenthesis in S-expression")
            stack.pop()
            i += 1
        elif ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == chr(92) and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            stack[-1].append("".join(buf))
        else:
            start = i
            while i < n and not text[i].isspace() and text[i] not in "()":
                i += 1
            stack[-1].append(text[start:i])
    if len(stack) != 1 or not root:
        raise ValueError("unbalanced S-expression")
    return root[0]


def xform_kicad(fx: float, fy: float, frot_deg: float, lx: float, ly: float) -> tuple[float, float]:
    rad = math.radians(frot_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (fx + lx * c + ly * s, fy - lx * s + ly * c)


def extract_pcb_metrics(
    pcb_path: Path,
    pro_path: Path,
    *,
    tree: list[Any] | None = None,
) -> dict[str, Any]:
    """Extract PcbDfmMetrics directly from actual .kicad_pcb geometry & .kicad_pro rules."""
    if tree is None:
        pcb_text = pcb_path.read_text(encoding="utf-8")
        tree = parse_sexpr(pcb_text)

    cu_layers: list[str] = []
    stackup_entries: list[tuple[str, str, float | None]] = []
    min_trace_mm: float | None = None
    micro_drills: list[float] = []
    micro_rings: list[float] = []
    micro_spans: list[tuple[str, str]] = []
    micro_coords: list[tuple[float, float]] = []
    mech_rings: list[float] = []
    smd_pads: list[tuple[float, float, float, float]] = []

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = str(node[0])
        if tag == "layers":
            for ch in node[1:]:
                if isinstance(ch, list) and len(ch) >= 3 and str(ch[2]) in ("signal", "power", "mixed"):
                    cu_layers.append(str(ch[1]))
        elif tag == "setup":
            for ch in node[1:]:
                if isinstance(ch, list) and ch and str(ch[0]) == "stackup":
                    for sch in ch[1:]:
                        if isinstance(sch, list) and len(sch) >= 2 and str(sch[0]) == "layer":
                            lname = str(sch[1])
                            ltype = ""
                            thk: float | None = None
                            for attr in sch[2:]:
                                if isinstance(attr, list) and len(attr) >= 2:
                                    if str(attr[0]) == "type":
                                        ltype = str(attr[1])
                                    elif str(attr[0]) == "thickness":
                                        thk = float(attr[1])
                            stackup_entries.append((lname, ltype, thk))
        elif tag == "segment":
            for ch in node[1:]:
                if isinstance(ch, list) and len(ch) >= 2 and str(ch[0]) == "width":
                    w = float(ch[1])
                    if min_trace_mm is None or w < min_trace_mm:
                        min_trace_mm = w
        elif tag == "via":
            kind = str(node[1]) if len(node) > 1 and not isinstance(node[1], list) else "through"
            sz = drl = 0.0
            vx = vy = 0.0
            lays: list[str] = []
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "at":
                        vx, vy = float(ch[1]), float(ch[2])
                    elif ct == "size":
                        sz = float(ch[1])
                    elif ct == "drill":
                        drl = float(ch[1])
                    elif ct == "layers":
                        lays = [str(a) for a in ch[1:]]
            ring = round((sz - drl) / 2.0, 6)
            if kind == "micro":
                micro_drills.append(drl)
                micro_rings.append(ring)
                micro_coords.append((vx, vy))
                if len(lays) == 2:
                    micro_spans.append((lays[0], lays[1]))
            else:
                mech_rings.append(ring)
        elif tag == "footprint":
            fx = fy = frot = 0.0
            for ch in node[2:]:
                if isinstance(ch, list) and ch and str(ch[0]) == "at":
                    fx, fy = float(ch[1]), float(ch[2])
                    frot = float(ch[3]) if len(ch) > 3 else 0.0
                    break
            for ch in node[2:]:
                if isinstance(ch, list) and len(ch) >= 4 and str(ch[0]) == "pad" and str(ch[2]) == "smd":
                    lx = ly = sx = sy = 0.0
                    for pch in ch[4:]:
                        if isinstance(pch, list) and pch:
                            pct = str(pch[0])
                            if pct == "at":
                                lx, ly = float(pch[1]), float(pch[2])
                            elif pct == "size":
                                sx, sy = float(pch[1]), float(pch[2])
                    px, py = xform_kicad(fx, fy, frot, lx, ly)
                    smd_pads.append((px, py, sx, sy))

    if not cu_layers:
        raise RuntimeError("no copper layers found in .kicad_pcb")
    if not stackup_entries:
        raise RuntimeError("no stackup definition found in .kicad_pcb")
    if min_trace_mm is None:
        raise RuntimeError("no copper segments found in .kicad_pcb")
    if not micro_drills or not mech_rings:
        raise RuntimeError("expected both laser microvias and mechanical vias in .kicad_pcb")

    board_thickness_mm = round(sum(t for _, _, t in stackup_entries if t is not None), 4)

    # Extract dielectric thickness spanned by microvia layer pairs directly from stackup
    layer_idx = {lname: idx for idx, (lname, _, _) in enumerate(stackup_entries)}
    span_depths: list[float] = []
    for l1, l2 in set(micro_spans):
        if l1 not in layer_idx or l2 not in layer_idx:
            raise RuntimeError(f"microvia span ({l1}, {l2}) missing from .kicad_pcb stackup")
        i1, i2 = sorted((layer_idx[l1], layer_idx[l2]))
        d_thk = sum(
            thk
            for _, ltype, thk in stackup_entries[i1 + 1 : i2]
            if thk is not None and ltype in ("prepreg", "core")
        )
        span_depths.append(round(d_thk, 6))
    if not span_depths:
        raise RuntimeError("failed extracting microvia dielectric depth from .kicad_pcb stackup")
    microvia_depth_mm = round(max(span_depths), 4)

    # Check whether any microvia lands inside an SMD pad (true VIPPO detection)
    pad_grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
    for px, py, sx, sy in smd_pads:
        pad_grid.setdefault((round(px), round(py)), []).append((px, py, sx, sy))
    has_vippo = False
    for vx, vy in micro_coords:
        cx, cy = round(vx), round(vy)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for px, py, sx, sy in pad_grid.get((cx + dx, cy + dy), ()):
                    if abs(vx - px) <= sx / 2.0 + 0.01 and abs(vy - py) <= sy / 2.0 + 0.01:
                        has_vippo = True
                        break
                if has_vippo:
                    break
            if has_vippo:
                break
        if has_vippo:
            break

    # Extract minimum clearance from .kicad_pro design rules (DRC verified 0 clearance errors)
    pro_obj = json.loads(pro_path.read_text(encoding="utf-8"))
    rules = pro_obj.get("board", {}).get("design_settings", {}).get("rules", {})
    net_classes = pro_obj.get("net_settings", {}).get("classes", [])
    clearances = [float(rules["min_clearance"])]
    for nc in net_classes:
        if "clearance" in nc and nc["clearance"] is not None:
            clearances.append(float(nc["clearance"]))
    min_space_mm = round(min(clearances), 4)

    min_microvia_drill_mm = round(min(micro_drills), 4)
    min_microvia_annular_ring_mm = round(min(micro_rings), 4)
    min_annular_ring_mm = round(min(mech_rings), 4)
    microvia_aspect_ratio_max = round(microvia_depth_mm / min_microvia_drill_mm, 4)

    return {
        "layer_count": len(cu_layers),
        "board_thickness_mm": board_thickness_mm,
        "min_trace_mm": round(min_trace_mm, 4),
        "min_space_mm": min_space_mm,
        "min_microvia_drill_mm": min_microvia_drill_mm,
        "min_annular_ring_mm": min_annular_ring_mm,
        "min_microvia_annular_ring_mm": min_microvia_annular_ring_mm,
        "microvia_depth_mm": microvia_depth_mm,
        "microvia_aspect_ratio_max": microvia_aspect_ratio_max,
        "has_vippo": has_vippo,
    }


def poly_area_mm2(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    return abs(sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))) * 0.5


def point_in_polygon(
    x: float,
    y: float,
    pts: list[tuple[float, float]],
    bbox: tuple[float, float, float, float] | None = None,
) -> bool:
    """Strict even-odd ray-cast test for point (x, y) inside a filled polygon."""
    if bbox is not None:
        min_x, min_y, max_x, max_y = bbox
        if x < min_x or x > max_x or y < min_y or y > max_y:
            return False
    inside = False
    x1, y1 = pts[-1]
    for x2, y2 in pts:
        if (y1 > y) != (y2 > y):
            if x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
        x1, y1 = x2, y2
    return inside


def point_to_segment_dist(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> float:
    dx = x2 - x1
    dy = y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-18:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / len_sq
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def segments_intersect_2d(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    x4: float,
    y4: float,
    eps: float = 1e-9,
) -> bool:
    if max(x1, x2) + eps < min(x3, x4) or max(x3, x4) + eps < min(x1, x2):
        return False
    if max(y1, y2) + eps < min(y3, y4) or max(y3, y4) + eps < min(y1, y2):
        return False

    def cross(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
        return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)

    d1 = cross(x3, y3, x4, y4, x1, y1)
    d2 = cross(x3, y3, x4, y4, x2, y2)
    d3 = cross(x1, y1, x2, y2, x3, y3)
    d4 = cross(x1, y1, x2, y2, x4, y4)
    if ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and (
        (d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps)
    ):
        return True
    if abs(d1) <= eps and min(x3, x4) - eps <= x1 <= max(x3, x4) + eps and min(y3, y4) - eps <= y1 <= max(y3, y4) + eps:
        return True
    if abs(d2) <= eps and min(x3, x4) - eps <= x2 <= max(x3, x4) + eps and min(y3, y4) - eps <= y2 <= max(y3, y4) + eps:
        return True
    if abs(d3) <= eps and min(x1, x2) - eps <= x3 <= max(x1, x2) + eps and min(y1, y2) - eps <= y3 <= max(y1, y2) + eps:
        return True
    if abs(d4) <= eps and min(x1, x2) - eps <= x4 <= max(x1, x2) + eps and min(y1, y2) - eps <= y4 <= max(y1, y2) + eps:
        return True
    return False


def point_in_rotated_pad(
    x: float,
    y: float,
    px: float,
    py: float,
    sx: float,
    sy: float,
    angle_deg: float,
    tol: float = 0.04,
) -> bool:
    """Test whether (x, y) lies inside rotated pad half-extents + tol (in KiCad board frame)."""
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    dx = x - px
    dy = y - py
    ux = dx * c - dy * s
    uy = dx * s + dy * c
    return abs(ux) <= sx / 2.0 + tol and abs(uy) <= sy / 2.0 + tol


def segment_hits_rotated_pad(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    px: float,
    py: float,
    sx: float,
    sy: float,
    angle_deg: float,
    tol: float = 0.04,
) -> bool:
    """Liang-Barsky test for a same-layer segment intersecting a rotated pad rectangle + tol."""
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    dx1, dy1 = x1 - px, y1 - py
    dx2, dy2 = x2 - px, y2 - py
    u1, v1 = dx1 * c - dy1 * s, dx1 * s + dy1 * c
    u2, v2 = dx2 * c - dy2 * s, dx2 * s + dy2 * c
    hx, hy = sx / 2.0 + tol, sy / 2.0 + tol
    du, dv = u2 - u1, v2 - v1
    t0, t1 = 0.0, 1.0
    for p, q in ((-du, u1 + hx), (du, hx - u1), (-dv, v1 + hy), (dv, hy - v1)):
        if abs(p) <= 1e-12:
            if q < 0.0:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return False
                if r < t1:
                    t1 = r
    return True


def _parse_pcb_connectivity(tree: list[Any]) -> dict[str, Any]:
    """Extract layer-aware footprints/pads, segments, via layer spans, and zone filled_polygons."""
    cu_layers: list[str] = []
    for node in tree[1:]:
        if isinstance(node, list) and node and str(node[0]) == "layers":
            for ch in node[1:]:
                if isinstance(ch, list) and len(ch) >= 3 and str(ch[2]) in ("signal", "power", "mixed"):
                    cu_layers.append(str(ch[1]))
            break
    if not cu_layers:
        cu_layers = list(CU_LAYER_ORDER_DEFAULT)
    cu_layer_tuple = tuple(cu_layers)
    cu_idx = {lname: i for i, lname in enumerate(cu_layers)}
    cu_set = set(cu_layers)

    net_id_to_name: dict[int, str] = {}
    segs_by_net_id: dict[int, list[tuple[str, float, float, float, float, float]]] = {}
    vias_by_net_id: dict[int, list[tuple[float, float, tuple[str, ...]]]] = {}
    zones_by_net: dict[str, list[tuple[str, list[tuple[float, float]], tuple[float, float, float, float], float]]] = {}
    pads_by_net: dict[str, list[dict[str, Any]]] = {}
    fp_info: dict[str, dict[str, Any]] = {}

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = str(node[0])
        if tag == "net" and len(node) >= 3:
            net_id_to_name[int(node[1])] = str(node[2])
        elif tag == "segment":
            sx = sy = ex_ = ey = w = 0.0
            lay = ""
            nid = 0
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "start" and len(ch) >= 3:
                        sx, sy = float(ch[1]), float(ch[2])
                    elif ct == "end" and len(ch) >= 3:
                        ex_, ey = float(ch[1]), float(ch[2])
                    elif ct == "width" and len(ch) >= 2:
                        w = float(ch[1])
                    elif ct == "layer" and len(ch) >= 2:
                        lay = str(ch[1])
                    elif ct == "net" and len(ch) >= 2:
                        nid = int(ch[1])
            if lay in cu_set and nid > 0:
                segs_by_net_id.setdefault(nid, []).append((lay, sx, sy, ex_, ey, w))
        elif tag == "via":
            vx = vy = 0.0
            lays: list[str] = []
            nid = 0
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "at" and len(ch) >= 3:
                        vx, vy = float(ch[1]), float(ch[2])
                    elif ct == "layers" and len(ch) >= 3:
                        lays = [str(a) for a in ch[1:]]
                    elif ct == "net" and len(ch) >= 2:
                        nid = int(ch[1])
            if nid > 0 and len(lays) == 2 and lays[0] in cu_idx and lays[1] in cu_idx:
                i1, i2 = sorted((cu_idx[lays[0]], cu_idx[lays[1]]))
                span = cu_layer_tuple[i1 : i2 + 1]
                vias_by_net_id.setdefault(nid, []).append((vx, vy, span))
        elif tag == "zone":
            zn = ""
            zl = ""
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "net_name" and len(ch) >= 2:
                        zn = str(ch[1])
                    elif ct == "layer" and len(ch) >= 2:
                        zl = str(ch[1])
                    elif ct == "filled_polygon" and zn and zl in cu_set:
                        pts = [
                            (float(pt[1]), float(pt[2]))
                            for sub in ch[1:]
                            if isinstance(sub, list) and sub and str(sub[0]) == "pts"
                            for pt in sub[1:]
                            if isinstance(pt, list) and len(pt) >= 3 and str(pt[0]) == "xy"
                        ]
                        if len(pts) >= 3:
                            xs = [p[0] for p in pts]
                            ys = [p[1] for p in pts]
                            bbox = (min(xs), min(ys), max(xs), max(ys))
                            zones_by_net.setdefault(zn, []).append((zl, pts, bbox, poly_area_mm2(pts)))
        elif tag == "footprint":
            ref = ""
            val = ""
            fx = fy = frot = 0.0
            for ch in node[2:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "property" and len(ch) >= 3:
                        if str(ch[1]) == "Reference":
                            ref = str(ch[2])
                        elif str(ch[1]) == "Value":
                            val = str(ch[2])
                    elif ct == "fp_text" and len(ch) >= 3:
                        if str(ch[1]) == "reference" and not ref:
                            ref = str(ch[2])
                        elif str(ch[1]) == "value" and not val:
                            val = str(ch[2])
                    elif ct == "at" and len(ch) >= 3:
                        fx, fy = float(ch[1]), float(ch[2])
                        frot = float(ch[3]) if len(ch) > 3 else 0.0
            if not ref:
                continue
            pads: dict[str, list[dict[str, Any]]] = {}
            for ch in node[2:]:
                if isinstance(ch, list) and len(ch) >= 4 and str(ch[0]) == "pad":
                    pnum = str(ch[1])
                    ptype = str(ch[2])
                    lx = ly = sx = sy = 0.0
                    angle_deg = frot
                    lays_raw: list[str] = []
                    net_name = ""
                    for pch in ch[4:]:
                        if isinstance(pch, list) and pch:
                            pct = str(pch[0])
                            if pct == "at" and len(pch) >= 3:
                                lx, ly = float(pch[1]), float(pch[2])
                                if len(pch) > 3:
                                    angle_deg = float(pch[3])
                            elif pct == "size" and len(pch) >= 3:
                                sx, sy = float(pch[1]), float(pch[2])
                            elif pct == "layers":
                                lays_raw = [str(a) for a in pch[1:]]
                            elif pct == "net" and len(pch) >= 3:
                                net_name = str(pch[2])
                    if ptype == "np_thru_hole":
                        pad_cu: tuple[str, ...] = ()
                    elif ptype == "thru_hole" or "*.Cu" in lays_raw:
                        pad_cu = cu_layer_tuple
                    else:
                        pad_cu = tuple(l for l in lays_raw if l in cu_set)
                    px, py = xform_kicad(fx, fy, frot, lx, ly)
                    pad_rec = {
                        "ref": ref,
                        "pnum": pnum,
                        "ptype": ptype,
                        "net": net_name,
                        "px": px,
                        "py": py,
                        "sx": sx,
                        "sy": sy,
                        "angle_deg": angle_deg,
                        "cu_layers": pad_cu,
                    }
                    pads.setdefault(pnum, []).append(pad_rec)
                    if net_name and pad_cu:
                        pads_by_net.setdefault(net_name, []).append(pad_rec)
            fp_info[ref] = {"value": val, "pads": pads}

    segs_by_net = {
        net_id_to_name[nid]: segs for nid, segs in segs_by_net_id.items() if nid in net_id_to_name
    }
    vias_by_net = {
        net_id_to_name[nid]: vias for nid, vias in vias_by_net_id.items() if nid in net_id_to_name
    }
    return {
        "cu_layers": cu_layer_tuple,
        "fp_info": fp_info,
        "pads_by_net": pads_by_net,
        "segs_by_net": segs_by_net,
        "vias_by_net": vias_by_net,
        "zones_by_net": zones_by_net,
    }


class _NetCopperGraph:
    """Layer-aware connected-copper undirected graph for a single PCB net (R3-4)."""

    def __init__(self, net_name: str, pcb_conn: dict[str, Any]) -> None:
        self.net_name = net_name
        self.adj: list[list[int]] = []
        self.node_pt: dict[int, tuple[str, float, float]] = {}
        self.node_pad: dict[int, dict[str, Any]] = {}
        self.pts_by_layer: dict[str, list[tuple[int, float, float]]] = {}
        self.pads_by_layer: dict[str, list[tuple[int, float, float]]] = {}
        self.pad_nodes: dict[tuple[str, str], list[int]] = {}
        self.polys_by_layer: dict[
            str,
            list[tuple[int, list[tuple[float, float]], tuple[float, float, float, float], float]],
        ] = {}

        pt_map: dict[tuple[str, float, float], int] = {}

        def get_pt(layer: str, x: float, y: float) -> int:
            key = (layer, round(x, 4), round(y, 4))
            idx = pt_map.get(key)
            if idx is None:
                idx = len(self.adj)
                self.adj.append([])
                pt_map[key] = idx
                self.node_pt[idx] = (layer, x, y)
            return idx

        def add_edge(a: int, b: int) -> None:
            if a != b:
                self.adj[a].append(b)
                self.adj[b].append(a)

        # 1. Same-layer copper segments
        segs_by_layer: dict[str, list[tuple[int, int, float, float, float, float, float]]] = {}
        for lay, sx, sy, ex_, ey, w in pcb_conn["segs_by_net"].get(net_name, ()):
            u = get_pt(lay, sx, sy)
            v = get_pt(lay, ex_, ey)
            add_edge(u, v)
            segs_by_layer.setdefault(lay, []).append((u, v, sx, sy, ex_, ey, w))

        # 2. Vias connecting strictly consecutive layers in their declared span
        for vx, vy, span in pcb_conn["vias_by_net"].get(net_name, ()):
            prev: int | None = None
            for lay in span:
                cur = get_pt(lay, vx, vy)
                if prev is not None:
                    add_edge(prev, cur)
                prev = cur

        for idx, (lay, x, y) in self.node_pt.items():
            self.pts_by_layer.setdefault(lay, []).append((idx, x, y))

        # 3. Same-layer coincident points (<= 0.02 mm rounding tolerance), on-segment T-junctions/vias,
        #    and same-layer segment crossings without jumping air gaps or crossing layers
        for lay, lpts in self.pts_by_layer.items():
            n_pts = len(lpts)
            for i in range(n_pts):
                i_idx, ix, iy = lpts[i]
                for j in range(i + 1, n_pts):
                    j_idx, jx, jy = lpts[j]
                    if abs(ix - jx) <= 0.02 and abs(iy - jy) <= 0.02 and math.hypot(ix - jx, iy - jy) <= 0.02:
                        add_edge(i_idx, j_idx)

        for lay, lsegs in segs_by_layer.items():
            lpts = self.pts_by_layer.get(lay, ())
            for u, v, sx, sy, ex_, ey, w in lsegs:
                thresh = max(w / 2.0 + 0.05, 0.06)
                min_x, max_x = min(sx, ex_) - thresh, max(sx, ex_) + thresh
                min_y, max_y = min(sy, ey) - thresh, max(sy, ey) + thresh
                for idx, qx, qy in lpts:
                    if idx == u or idx == v:
                        continue
                    if min_x <= qx <= max_x and min_y <= qy <= max_y:
                        if point_to_segment_dist(qx, qy, sx, sy, ex_, ey) <= thresh:
                            add_edge(idx, u)
            n_segs = len(lsegs)
            for i in range(n_segs):
                u1, _, ax1, ay1, ax2, ay2, _ = lsegs[i]
                for j in range(i + 1, n_segs):
                    u2, _, bx1, by1, bx2, by2, _ = lsegs[j]
                    if segments_intersect_2d(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
                        add_edge(u1, u2)

        # 4. Pads connected strictly to same-layer copper within rotated pad half-extents + 0.04 mm
        for pad in pcb_conn["pads_by_net"].get(net_name, ()):
            pidx = len(self.adj)
            self.adj.append([])
            self.node_pad[pidx] = pad
            self.pad_nodes.setdefault((pad["ref"], pad["pnum"]), []).append(pidx)
            px, py = pad["px"], pad["py"]
            sx, sy = pad["sx"], pad["sy"]
            angle = pad["angle_deg"]
            max_r = max(sx, sy) / 2.0 + 0.05
            for lay in pad["cu_layers"]:
                self.pads_by_layer.setdefault(lay, []).append((pidx, px, py))
                for idx, qx, qy in self.pts_by_layer.get(lay, ()):
                    if abs(qx - px) <= max_r and abs(qy - py) <= max_r:
                        if point_in_rotated_pad(qx, qy, px, py, sx, sy, angle, tol=0.04):
                            add_edge(pidx, idx)
                for u, _, x1, y1, x2, y2, _ in segs_by_layer.get(lay, ()):
                    if segment_hits_rotated_pad(x1, y1, x2, y2, px, py, sx, sy, angle, tol=0.04):
                        add_edge(pidx, u)

        # 5. Zone filled_polygons (indexed per layer; expanded lazily during BFS for exact same-layer pours)
        for poly_idx, (lay, pts, bbox, area) in enumerate(pcb_conn["zones_by_net"].get(net_name, ())):
            self.polys_by_layer.setdefault(lay, []).append((poly_idx, pts, bbox, area))

    def pad_nodes_for(self, ref: str, pnum: str) -> list[int]:
        return list(self.pad_nodes.get((ref, pnum), ()))

    def bfs_reachable(
        self,
        start_nodes: list[int],
        *,
        stop_on_continuous_gnd_plane: bool = False,
    ) -> tuple[set[int], bool]:
        """Run layer-aware BFS from start_nodes; expands same-layer filled_polygons on touch."""
        visited: set[int] = set(start_nodes)
        q: deque[int] = deque(start_nodes)
        expanded_polys: set[int] = set()
        reached_continuous_gnd = False

        while q:
            cur = q.popleft()
            for nxt in self.adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)

            # Check if current node touches any same-layer filled_polygon for this net
            probes: list[tuple[str, float, float]] = []
            if cur in self.node_pt:
                probes.append(self.node_pt[cur])
            elif cur in self.node_pad:
                pad = self.node_pad[cur]
                for lay in pad["cu_layers"]:
                    probes.append((lay, pad["px"], pad["py"]))

            for lay, x, y in probes:
                for poly_idx, pts, bbox, area in self.polys_by_layer.get(lay, ()):
                    if poly_idx in expanded_polys:
                        continue
                    if point_in_polygon(x, y, pts, bbox):
                        if (
                            self.net_name == "GND"
                            and lay in ("In1.Cu", "In6.Cu")
                            and area >= CONTINUOUS_GND_PLANE_MIN_MM2
                        ):
                            reached_continuous_gnd = True
                            if stop_on_continuous_gnd_plane:
                                return visited, True
                        expanded_polys.add(poly_idx)
                        for idx, qx, qy in self.pts_by_layer.get(lay, ()):
                            if idx not in visited and point_in_polygon(qx, qy, pts, bbox):
                                visited.add(idx)
                                q.append(idx)
                        for pidx, qx, qy in self.pads_by_layer.get(lay, ()):
                            if pidx not in visited and point_in_polygon(qx, qy, pts, bbox):
                                visited.add(pidx)
                                q.append(pidx)

        return visited, reached_continuous_gnd


def extract_compliance_from_pcb(
    pcb_tree: list[Any],
    mech: dict[str, Any],
    netlist: dict[str, Any],
    parts_by_mpn: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Derive and verify all 9 esd_ports via layer-aware connected-copper BFS in .kicad_pcb (R3-4).

    Never copies declared `has_tvs` / `contact_kv` / `air_kv` from netlist-spec.json; proves
    continuous layer-aware connected copper from every exposed port pad to both pass-through pads
    `(p_in, p_out)` of its assigned TVS array (`D1`-`D4`) AND from every TVS GND return pad to the
    continuous `In1.Cu`/`In6.Cu` `GND` `filled_polygon`, while strictly rejecting unrelated nets.
    """
    block = netlist.get("compliance_dfm_block")
    if not isinstance(block, dict):
        raise RuntimeError("netlist-spec.json missing compliance_dfm_block")

    # Verify PartRecord exists for TPD4E05U06DQAR (10-pin USON-10 TVS array)
    tvs_part = parts_by_mpn.get(TVS_MPN)
    if tvs_part is None or int(tvs_part.get("package", {}).get("pin_count", 0)) != 10:
        raise RuntimeError(f"[R2-7] missing or invalid 10-pin PartRecord for TVS {TVS_MPN}")

    # Cross-check exposed external datums in mechanical-contract.json against physical port table
    mech_exposed = [
        (str(d["id"]), str(d["kind"]))
        for d in mech.get("external_datums", [])
        if str(d.get("kind")) in EXPOSED_DATUM_KINDS
    ]
    spec_ports = [(pid, kind) for pid, kind, _, _, _ in EXPOSED_ESD_PORT_SPEC]
    if mech_exposed != spec_ports:
        raise RuntimeError(
            f"[R2-7] mechanical-contract.json exposed datums {mech_exposed} != physical ESD port spec {spec_ports}"
        )

    # Cross-check declared port IDs/kinds in netlist-spec (never trusting its has_tvs/kV values)
    declared_ports = block.get("esd_ports")
    if not isinstance(declared_ports, list):
        raise RuntimeError("[R2-7] netlist-spec.json compliance_dfm_block missing esd_ports list")
    declared_id_kinds = [(str(p.get("port_id")), str(p.get("kind"))) for p in declared_ports]
    if declared_id_kinds != spec_ports:
        raise RuntimeError(
            f"[R2-7] netlist-spec.json declared esd_ports {declared_id_kinds} != exposed datums {spec_ports}"
        )

    pcb_conn = _parse_pcb_connectivity(pcb_tree)
    fp_info = pcb_conn["fp_info"]
    segs_by_net = pcb_conn["segs_by_net"]

    net_graphs: dict[str, _NetCopperGraph] = {}

    def get_graph(net_name: str) -> _NetCopperGraph:
        g = net_graphs.get(net_name)
        if g is None:
            g = _NetCopperGraph(net_name, pcb_conn)
            net_graphs[net_name] = g
        return g

    gnd_graph = get_graph("GND")

    # Inspect every TVS array D1-D4 directly in .kicad_pcb
    tvs_active_channels: dict[str, dict[str, tuple[str, str]]] = {}
    expected_pad_nums = set(TVS_GND_PADS) | {p for pair in TVS_CHANNEL_PAD_PAIRS for p in pair}
    for tvs_ref, allowed_nets in ALLOWED_TVS_NETS_BY_REF.items():
        if tvs_ref not in fp_info:
            raise RuntimeError(f"[R2-7] TVS footprint {tvs_ref} missing from .kicad_pcb")
        fpi = fp_info[tvs_ref]
        if fpi["value"] != TVS_MPN:
            raise RuntimeError(f"[R2-7] TVS {tvs_ref} value={fpi['value']!r}, expected {TVS_MPN!r}")
        pads = fpi["pads"]
        extra_pads = set(pads.keys()) - expected_pad_nums
        if extra_pads:
            raise RuntimeError(f"[R2-7] TVS {tvs_ref} has unexpected pad numbers: {sorted(extra_pads)}")

        # Both GND return pads (3 & 8) must reach continuous In1.Cu or In6.Cu GND filled_polygon via BFS
        for gp in TVS_GND_PADS:
            g_entries = pads.get(gp, [])
            if len(g_entries) != 1 or g_entries[0]["net"] != "GND":
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} GND pad {gp} not tied to GND: {g_entries}")
            g_nodes = gnd_graph.pad_nodes_for(tvs_ref, gp)
            _, reached_gnd = gnd_graph.bfs_reachable(g_nodes, stop_on_continuous_gnd_plane=True)
            if not reached_gnd:
                raise RuntimeError(
                    f"[R2-7][R3-4] TVS {tvs_ref} GND pad {gp} lacks continuous layer-aware copper "
                    f"to In1.Cu/In6.Cu GND filled_polygon in .kicad_pcb"
                )

        # All 4 flow-through channels must be coherent, copper-connected, and free of unrelated nets
        clamped_channels: dict[str, tuple[str, str]] = {}
        for p_in, p_out in TVS_CHANNEL_PAD_PAIRS:
            e_in = pads.get(p_in, [])
            e_out = pads.get(p_out, [])
            if len(e_in) != 1 or len(e_out) != 1:
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) missing pad in .kicad_pcb")
            net_in = e_in[0]["net"]
            net_out = e_out[0]["net"]
            if net_in != net_out:
                raise RuntimeError(
                    f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) pass-through mismatch: "
                    f"{net_in!r} != {net_out!r}"
                )
            if not net_in or net_in.startswith("unconnected-("):
                raise RuntimeError(
                    f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) disconnected/unwired ({net_in!r})"
                )
            if net_in == "GND":
                _, ok_in = gnd_graph.bfs_reachable(
                    gnd_graph.pad_nodes_for(tvs_ref, p_in),
                    stop_on_continuous_gnd_plane=True,
                )
                _, ok_out = gnd_graph.bfs_reachable(
                    gnd_graph.pad_nodes_for(tvs_ref, p_out),
                    stop_on_continuous_gnd_plane=True,
                )
                if not (ok_in and ok_out):
                    raise RuntimeError(
                        f"[R2-7][R3-4] TVS {tvs_ref} grounded spare channel ({p_in},{p_out}) lacks "
                        f"continuous layer-aware copper to In1.Cu/In6.Cu GND filled_polygon"
                    )
                continue
            if net_in not in allowed_nets:
                raise RuntimeError(
                    f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) carries unrelated net {net_in!r} "
                    f"(allowed on {tvs_ref}: {sorted(allowed_nets)})"
                )
            if not segs_by_net.get(net_in):
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} net {net_in!r} has zero copper segments in .kicad_pcb")

            ng = get_graph(net_in)
            in_nodes = ng.pad_nodes_for(tvs_ref, p_in)
            out_nodes = ng.pad_nodes_for(tvs_ref, p_out)
            if not in_nodes or not out_nodes:
                raise RuntimeError(
                    f"[R2-7][R3-4] TVS {tvs_ref} channel ({p_in},{p_out}) missing copper-layer pad nodes for {net_in!r}"
                )
            vis_from_in, _ = ng.bfs_reachable(in_nodes)
            if not all(n in vis_from_in for n in out_nodes):
                raise RuntimeError(
                    f"[R2-7][R3-4] TVS {tvs_ref} channel ({p_in},{p_out}) net {net_in!r} lacks "
                    f"continuous layer-aware connected copper between pass-through pads"
                )
            clamped_channels[net_in] = (p_in, p_out)

        missing_on_tvs = sorted(allowed_nets - set(clamped_channels.keys()))
        if missing_on_tvs:
            raise RuntimeError(
                f"[R2-7] TVS {tvs_ref} missing physical channel clamping for net(s): {missing_on_tvs}"
            )
        tvs_active_channels[tvs_ref] = clamped_channels

    # Derive all 9 esd_ports strictly from continuous layer-aware port-to-TVS copper BFS in .kicad_pcb
    derived_esd_ports: list[dict[str, Any]] = []
    for port_id, kind, port_refdes, req_nets, expected_tvs_refs in EXPOSED_ESD_PORT_SPEC:
        if port_refdes not in fp_info:
            raise RuntimeError(f"[R2-7] exposed port {port_id} footprint {port_refdes} missing from .kicad_pcb")
        port_pads_by_net: dict[str, list[dict[str, Any]]] = {}
        for entries in fp_info[port_refdes]["pads"].values():
            for pad in entries:
                nn = pad["net"]
                if nn and not nn.startswith("unconnected-("):
                    port_pads_by_net.setdefault(nn, []).append(pad)

        for net_name in req_nets:
            port_pads = port_pads_by_net.get(net_name, [])
            if not port_pads:
                raise RuntimeError(
                    f"[R2-7] exposed port {port_id} ({port_refdes}) missing physical net {net_name!r} in .kicad_pcb"
                )
            matched_tvs = [
                (tr, tvs_active_channels[tr][net_name])
                for tr in expected_tvs_refs
                if net_name in tvs_active_channels[tr]
            ]
            if not matched_tvs:
                raise RuntimeError(
                    f"[R2-7] exposed port {port_id} ({port_refdes}) net {net_name!r} lacks physical TVS channel "
                    f"copper on {expected_tvs_refs}"
                )
            ng = get_graph(net_name)
            for port_pad in port_pads:
                start_nodes = [
                    idx
                    for idx in ng.pad_nodes_for(port_refdes, port_pad["pnum"])
                    if ng.node_pad[idx] is port_pad
                ]
                if not start_nodes:
                    raise RuntimeError(
                        f"[R2-7][R3-4] exposed port {port_id} ({port_refdes}.{port_pad['pnum']}) "
                        f"has no copper pad node on net {net_name!r}"
                    )
                vis, _ = ng.bfs_reachable(start_nodes)
                for tvs_ref, (p_in, p_out) in matched_tvs:
                    in_nodes = ng.pad_nodes_for(tvs_ref, p_in)
                    out_nodes = ng.pad_nodes_for(tvs_ref, p_out)
                    ok_in = bool(in_nodes) and all(n in vis for n in in_nodes)
                    ok_out = bool(out_nodes) and all(n in vis for n in out_nodes)
                    if not (ok_in and ok_out):
                        raise RuntimeError(
                            f"[R2-7][R3-4] exposed port {port_id} ({port_refdes}.{port_pad['pnum']}) lacks "
                            f"continuous layer-aware connected copper on net {net_name!r} to TVS "
                            f"{tvs_ref}.({p_in}={ok_in},{p_out}={ok_out})"
                        )

        derived_esd_ports.append(
            {
                "port_id": port_id,
                "kind": kind,
                "has_tvs": True,
                "contact_kv": TVS_IEC_CONTACT_KV,
                "air_kv": TVS_IEC_AIR_KV,
            }
        )

    if len(derived_esd_ports) != 9:
        raise RuntimeError(f"[R2-7] expected 9 PCB-derived esd_ports, got {len(derived_esd_ports)}")

    return {
        "esd_ports": derived_esd_ports,
        "require_all_exposed_datums": bool(block["require_all_exposed_datums"]),
        "iec_62133_2": bool(block["iec_62133_2"]),
        "un_38_3": bool(block["un_38_3"]),
        "fcc_ce_sar_tested": bool(block["fcc_ce_sar_tested"]),
        "min_esd_contact_kv": float(block.get("min_esd_contact_kv", 8.0)),
        "min_esd_air_kv": float(block.get("min_esd_air_kv", 15.0)),
    }


def load_part_records() -> dict[str, dict[str, Any]]:
    part_paths = sorted(
        list((CARRIER_DIR / "parts").glob("*.part-record.json"))
        + list((DEFAULT_OUT_DIR / "parts").glob("*.part-record.json"))
    )
    if len(part_paths) != EXPECTED_PART_RECORDS:
        raise RuntimeError(f"expected {EXPECTED_PART_RECORDS} PartRecord snapshots, found {len(part_paths)}")
    by_mpn: dict[str, dict[str, Any]] = {}
    for p in part_paths:
        rec = json.loads(p.read_text(encoding="utf-8"))
        mpn = str(rec["mpn"])
        if mpn in by_mpn:
            raise RuntimeError(f"duplicate PartRecord MPN: {mpn}")
        by_mpn[mpn] = rec
    return by_mpn


def extract_bom_rows(
    bom_lock_path: Path,
    plan: dict[str, Any],
    parts_by_mpn: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    bom_lock = json.loads(bom_lock_path.read_text(encoding="utf-8"))
    bom_lock_sha = sha256_file(bom_lock_path)
    if plan.get("bom_lock_sha256") != bom_lock_sha:
        raise RuntimeError(
            f"placement-plan.json bom_lock_sha256={plan.get('bom_lock_sha256')} != {bom_lock_sha}"
        )

    pl_by_ref = {p["refdes"]: p for p in plan["placements"]}
    rows: list[dict[str, Any]] = []
    total_qty = 0
    for ln in bom_lock["lines"]:
        mpn = str(ln["mpn"])
        refs = sorted(str(r) for r in ln["refdes"])
        qty = len(refs)
        if qty != int(ln["qty_per_board"]):
            raise RuntimeError(f"BOM line {ln.get('line_id')} qty mismatch: {qty} != {ln.get('qty_per_board')}")
        total_qty += qty

        part = parts_by_mpn.get(mpn)
        if part is not None:
            manufacturer = str(part["manufacturer"])
            package = str(part["package"]["name"])
            lifecycle = str(part["lifecycle"])
            snapshot_sha = str(part["provenance"]["snapshot_sha256"])
        else:
            manufacturer = str(ln["manufacturer_norm"])
            package = str(pl_by_ref[refs[0]]["package_code"])
            lifecycle = str(ln["lifecycle_status"])
            snapshot_sha = bom_lock_sha

        rows.append(
            {
                "mpn": mpn,
                "manufacturer": manufacturer,
                "refdes_list": refs,
                "qty": qty,
                "package": package,
                "lifecycle": lifecycle,
                "snapshot_sha256": snapshot_sha,
            }
        )

    rows.sort(key=lambda r: (r["mpn"], r["refdes_list"]))
    if len(rows) != EXPECTED_BOM_LINES or total_qty != EXPECTED_PLACEMENTS:
        raise RuntimeError(
            f"expected {EXPECTED_BOM_LINES} BOM lines / {EXPECTED_PLACEMENTS} placements, "
            f"got {len(rows)} / {total_qty}"
        )
    return rows


def extract_cpl_rows(
    fab_manifest: dict[str, Any],
    plan: dict[str, Any],
    bom_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    pl_by_ref = {p["refdes"]: p for p in plan["placements"]}
    bom_mpn_by_ref = {r: row["mpn"] for row in bom_rows for r in row["refdes_list"]}
    cpl_in = fab_manifest.get("cpl_rows", [])
    if len(cpl_in) != EXPECTED_PLACEMENTS:
        raise RuntimeError(
            f"expected {EXPECTED_PLACEMENTS} live CPL rows in fab-export-manifest.json, got {len(cpl_in)}"
        )

    rows: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    for r in cpl_in:
        ref = str(r["refdes"])
        if ref in seen_refs:
            raise RuntimeError(f"duplicate CPL refdes: {ref}")
        seen_refs.add(ref)
        if ref not in pl_by_ref:
            raise RuntimeError(f"CPL refdes {ref} missing from placement-plan.json")
        p = pl_by_ref[ref]
        mpn = str(p["mpn"])
        if bom_mpn_by_ref.get(ref) != mpn:
            raise RuntimeError(f"MPN mismatch for {ref}: plan={mpn} vs bom={bom_mpn_by_ref.get(ref)}")

        x_mm = round(float(r["pos_x_mm"]), 4)
        y_mm = round(float(r["pos_y_mm"]), 4)
        rot_deg = round(float(r["rot_deg"]), 4)
        side = str(r["side"])

        pos_err = max(abs(x_mm - float(p["x_mm"])), abs(y_mm - float(p["y_mm"])))
        if pos_err > 0.01:
            raise RuntimeError(f"CPL position drift on {ref}: {pos_err:.4f} mm > 0.01 mm")
        if side != str(p["layer"]):
            raise RuntimeError(f"CPL side mismatch on {ref}: {side!r} != {p['layer']!r}")
        rot_delta = (rot_deg - float(p["rotation_deg"])) % 360.0
        if min(rot_delta, 360.0 - rot_delta) > 0.01:
            raise RuntimeError(f"CPL rotation drift on {ref}: {rot_deg} vs {p['rotation_deg']}")

        rows.append(
            {
                "refdes": ref,
                "mpn": mpn,
                "mid_x_mm": x_mm,
                "mid_y_mm": y_mm,
                "rotation_deg": rot_deg,
                "side": side,
                "status": "generated_from_kicad_pcb",
            }
        )

    if seen_refs != set(bom_mpn_by_ref.keys()):
        raise RuntimeError(f"CPL refdes set does not match {EXPECTED_PLACEMENTS} BOM refdes")

    rows.sort(key=lambda row: (row["refdes"], row["mpn"]))
    return rows


def extract_fab_artifacts(
    fab_manifest: dict[str, Any],
    bom_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    in_artifacts = fab_manifest.get("artifacts", [])
    if len(in_artifacts) != EXPECTED_FAB_ARTIFACTS:
        raise RuntimeError(f"expected {EXPECTED_FAB_ARTIFACTS} KiCad fab artifacts, got {len(in_artifacts)}")

    entries: list[dict[str, Any]] = []
    for a in in_artifacts:
        kind = str(a["kind"])
        if kind not in ARTIFACT_FORMAT_BY_KIND:
            raise RuntimeError(f"unexpected fab artifact kind: {kind!r}")
        digest = str(a["canonical_sha256"])
        if not HEX64_RE.match(digest):
            raise RuntimeError(f"invalid canonical_sha256 for {a.get('path')}: {digest!r}")
        entries.append(
            {
                "kind": kind,
                "filename": str(a["path"]),
                "format": ARTIFACT_FORMAT_BY_KIND[kind],
                "status": "generated",
                "sha256": digest,
            }
        )

    entries.append(
        {
            "kind": "bom",
            "filename": "bom-manifest-rows.json",
            "format": "json",
            "status": "generated",
            "sha256": canonical_json_sha256(bom_rows),
        }
    )
    entries.append(
        {
            "kind": "odbpp",
            "filename": "openphone-v1-phase4a.odb.tgz",
            "format": "ODB++",
            "status": "unavailable",
            "sha256": "",
        }
    )

    entries.sort(key=lambda e: (e["kind"], e["filename"]))
    return entries


def validate_dc_ir_report(dc_ir: dict[str, Any], pcb_sha: str, *, verify_pcb_hashes: bool = True) -> None:
    """Validate pcb-dc-ir-report.json against schema 0.3.0 / 2D FD mesh Kirchhoff G*V=I."""
    if dc_ir.get("schema_version") != EXPECTED_DC_IR_SCHEMA:
        raise RuntimeError(
            f"pcb-dc-ir-report.json schema_version={dc_ir.get('schema_version')!r}, "
            f"expected {EXPECTED_DC_IR_SCHEMA!r}"
        )
    if dc_ir.get("method") != EXPECTED_DC_IR_METHOD:
        raise RuntimeError(
            f"pcb-dc-ir-report.json method={dc_ir.get('method')!r}, expected {EXPECTED_DC_IR_METHOD!r}"
        )
    if dc_ir.get("all_pass") is not True:
        raise RuntimeError("pcb-dc-ir-report.json all_pass is not True")
    paths = dc_ir.get("paths", [])
    if len(paths) != 4 or {p.get("shunt") for p in paths} != {"RS1", "RS2", "RS3", "RS4"}:
        raise RuntimeError("pcb-dc-ir-report.json must contain all 4 shunt paths RS1-RS4")
    if not all(p.get("pass") is True for p in paths):
        raise RuntimeError("pcb-dc-ir-report.json has failing shunt path(s)")
    kelvin = dc_ir.get("kelvin_pairs", [])
    if len(kelvin) != 4 or not all(kp.get("pass") is True for kp in kelvin):
        raise RuntimeError("pcb-dc-ir-report.json failed 4/4 kelvin_pairs pass check")
    mv = dc_ir.get("mesh_validation")
    if not isinstance(mv, dict) or mv.get("all_pass") is not True:
        raise RuntimeError("pcb-dc-ir-report.json missing passing mesh_validation block")
    rects = mv.get("analytical_rectangles", [])
    if len(rects) < 2 or not all(r.get("pass") is True for r in rects):
        raise RuntimeError("pcb-dc-ir-report.json failed analytical_rectangles mesh validation")
    conv = mv.get("mesh_convergence", [])
    path_by_shunt = {str(p["shunt"]): p for p in paths}
    if len(conv) != 2 or {str(c.get("shunt")) for c in conv} != {"RS3", "RS4"}:
        raise RuntimeError("pcb-dc-ir-report.json mesh_convergence must cover RS3 and RS4")
    for c in conv:
        if c.get("pass") is not True:
            raise RuntimeError(f"pcb-dc-ir-report.json mesh_convergence failed on {c.get('shunt')}")
        sh = str(c["shunt"])
        if float(c["r_1x_mohm"]) != float(path_by_shunt[sh]["r_pcb_total_mohm"]):
            raise RuntimeError(
                f"pcb-dc-ir-report.json mesh_convergence {sh} r_1x_mohm={c['r_1x_mohm']} != "
                f"path r_pcb_total_mohm={path_by_shunt[sh]['r_pcb_total_mohm']}"
            )
    if verify_pcb_hashes and dc_ir.get("source_pcb_sha256") != pcb_sha:
        raise RuntimeError("pcb-dc-ir-report.json failed source_pcb_sha256 parity check")


def extract_all(
    out_dir: Path,
    *,
    pcb_path: Path = PCB_PATH,
    verify_pcb_hashes: bool = True,
) -> dict[str, Path]:
    # Verify read-only DC IR report (schema 0.3.0, 2D FD mesh Kirchhoff G*V=I + mesh_validation) & fab manifest parity
    pcb_sha = sha256_file(pcb_path)
    dc_ir = json.loads(DC_IR_REPORT_PATH.read_text(encoding="utf-8"))
    validate_dc_ir_report(dc_ir, pcb_sha, verify_pcb_hashes=verify_pcb_hashes)

    fab_manifest = json.loads(FAB_MANIFEST_PATH.read_text(encoding="utf-8"))
    if verify_pcb_hashes and fab_manifest.get("source_files", {}).get("openphone-v1-phase4a.kicad_pcb", {}).get("sha256") != pcb_sha:
        raise RuntimeError("fab-export-manifest.json .kicad_pcb sha256 mismatch")

    plan = json.loads(PLACEMENT_PLAN_PATH.read_text(encoding="utf-8"))
    mech = json.loads(MECHANICAL_CONTRACT_PATH.read_text(encoding="utf-8"))
    netlist = json.loads(NETLIST_SPEC_PATH.read_text(encoding="utf-8"))
    if int(netlist.get("net_count", -1)) != EXPECTED_ACTIVE_NETS or len(netlist.get("nets", [])) != EXPECTED_ACTIVE_NETS:
        raise RuntimeError(
            f"netlist-spec.json net_count={netlist.get('net_count')} / len(nets)={len(netlist.get('nets', []))} "
            f"!= {EXPECTED_ACTIVE_NETS}"
        )
    if int(netlist.get("nc_pin_count", -1)) != EXPECTED_NC_PINS:
        raise RuntimeError(f"netlist-spec.json nc_pin_count={netlist.get('nc_pin_count')} != {EXPECTED_NC_PINS}")
    parts_by_mpn = load_part_records()

    pcb_tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    pcb_metrics = extract_pcb_metrics(pcb_path, PRO_PATH, tree=pcb_tree)
    compliance = extract_compliance_from_pcb(pcb_tree, mech, netlist, parts_by_mpn)
    bom_rows = extract_bom_rows(BOM_LOCK_PATH, plan, parts_by_mpn)
    cpl_rows = extract_cpl_rows(fab_manifest, plan, bom_rows)
    fab_artifacts = extract_fab_artifacts(fab_manifest, bom_rows)

    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Any] = {
        "pcb-metrics.json": pcb_metrics,
        "compliance.json": compliance,
        "bom-manifest-rows.json": bom_rows,
        "cpl-manifest-rows.json": cpl_rows,
        "fab-artifacts-input.json": fab_artifacts,
    }
    written: dict[str, Path] = {}
    for fname, payload in outputs.items():
        path = out_dir / fname
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        written[fname] = path
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for extracted Phase 4a release input JSONs",
    )
    args = parser.parse_args()

    try:
        written = extract_all(args.out_dir)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    metrics = json.loads(written["pcb-metrics.json"].read_text(encoding="utf-8"))
    comp = json.loads(written["compliance.json"].read_text(encoding="utf-8"))
    bom = json.loads(written["bom-manifest-rows.json"].read_text(encoding="utf-8"))
    cpl = json.loads(written["cpl-manifest-rows.json"].read_text(encoding="utf-8"))
    arts = json.loads(written["fab-artifacts-input.json"].read_text(encoding="utf-8"))
    print(
        f"[OK] extracted 5 Phase 4a Rev A.2 release inputs -> {args.out_dir}: "
        f"pcb={metrics['layer_count']}L/{metrics['board_thickness_mm']}mm/"
        f"trace={metrics['min_trace_mm']}mm/uv_ring={metrics['min_microvia_annular_ring_mm']}mm/"
        f"mech_ring={metrics['min_annular_ring_mm']}mm/ar={metrics['microvia_aspect_ratio_max']}, "
        f"esd_ports={len(comp['esd_ports'])} (PCB-derived D1-D4), "
        f"bom={len(bom)} lines/{sum(r['qty'] for r in bom)} pcs, "
        f"cpl={len(cpl)} rows, fab_artifacts={len(arts)} entries"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
