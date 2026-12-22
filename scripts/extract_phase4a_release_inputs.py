#!/usr/bin/env python3
"""Deterministic pure-stdlib extractor for Phase 4a Rev A.2 manufacturing release inputs.

Reads finished READ-ONLY KiCad 9, BOM lock, placement, mechanical-contract, netlist-spec,
and PartRecord inputs and deterministically emits 5 JSON files into `--out-dir` (default:
`designs/phase4a-carrier/rev-a-release`):
  - pcb-metrics.json         (100% extracted from actual .kicad_pcb & .kicad_pro)
  - compliance.json          (9/9 esd_ports derived & verified directly from .kicad_pcb D1-D4 TVS pads/copper)
  - bom-manifest-rows.json   (80 Rev A.2 BOM lines / 213 placements bound to bom.lock & PartRecords)
  - cpl-manifest-rows.json   (213 real CPL rows bound to KiCad live CPL & placement-plan <= 0.01 mm)
  - fab-artifacts-input.json (28 real KiCad fab artifacts + generated bom + explicit odbpp unavailable)
"""

from __future__ import annotations

import argparse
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


def _parse_pcb_connectivity(
    tree: list[Any],
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[tuple[float, float]]],
    dict[str, list[tuple[float, float]]],
]:
    """Extract footprint values/pads (with world coordinates & sizes) and copper endpoints by net."""
    net_id_to_name: dict[int, str] = {}
    seg_pts_by_net_id: dict[int, list[tuple[float, float]]] = {}
    via_pts_by_net_id: dict[int, list[tuple[float, float]]] = {}
    fp_info: dict[str, dict[str, Any]] = {}

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = str(node[0])
        if tag == "net" and len(node) >= 3:
            net_id_to_name[int(node[1])] = str(node[2])
        elif tag == "segment":
            sx = sy = ex_ = ey = 0.0
            nid = 0
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "start" and len(ch) >= 3:
                        sx, sy = float(ch[1]), float(ch[2])
                    elif ct == "end" and len(ch) >= 3:
                        ex_, ey = float(ch[1]), float(ch[2])
                    elif ct == "net" and len(ch) >= 2:
                        nid = int(ch[1])
            seg_pts_by_net_id.setdefault(nid, []).extend([(sx, sy), (ex_, ey)])
        elif tag == "via":
            vx = vy = 0.0
            nid = 0
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "at" and len(ch) >= 3:
                        vx, vy = float(ch[1]), float(ch[2])
                    elif ct == "net" and len(ch) >= 2:
                        nid = int(ch[1])
            via_pts_by_net_id.setdefault(nid, []).append((vx, vy))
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
            pads: dict[str, list[tuple[str, float, float, float, float]]] = {}
            for ch in node[2:]:
                if isinstance(ch, list) and len(ch) >= 4 and str(ch[0]) == "pad":
                    pnum = str(ch[1])
                    lx = ly = sx = sy = 0.0
                    net_name = ""
                    for pch in ch[4:]:
                        if isinstance(pch, list) and pch:
                            pct = str(pch[0])
                            if pct == "at" and len(pch) >= 3:
                                lx, ly = float(pch[1]), float(pch[2])
                            elif pct == "size" and len(pch) >= 3:
                                sx, sy = float(pch[1]), float(pch[2])
                            elif pct == "net" and len(pch) >= 3:
                                net_name = str(pch[2])
                    px, py = xform_kicad(fx, fy, frot, lx, ly)
                    pads.setdefault(pnum, []).append((net_name, px, py, sx, sy))
            fp_info[ref] = {"value": val, "pads": pads}

    seg_pts_by_net = {
        net_id_to_name[nid]: pts for nid, pts in seg_pts_by_net_id.items() if nid in net_id_to_name
    }
    via_pts_by_net = {
        net_id_to_name[nid]: pts for nid, pts in via_pts_by_net_id.items() if nid in net_id_to_name
    }
    return fp_info, seg_pts_by_net, via_pts_by_net


def extract_compliance_from_pcb(
    pcb_tree: list[Any],
    mech: dict[str, Any],
    netlist: dict[str, Any],
    parts_by_mpn: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Derive and verify all 9 esd_ports directly from .kicad_pcb TVS D1-D4 physical copper.

    Never copies declared `has_tvs` / `contact_kv` / `air_kv` from netlist-spec.json; fails
    loudly if any declared exposed port lacks TVS channel copper on D1-D4 or if any TVS pad
    carries an unrelated net or lacks GND return copper.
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

    fp_info, seg_pts_by_net, via_pts_by_net = _parse_pcb_connectivity(pcb_tree)

    def pad_has_copper(net_name: str, px: float, py: float, sx: float, sy: float) -> bool:
        tol = max(sx, sy) / 2.0 + 0.05
        for x, y in seg_pts_by_net.get(net_name, ()):
            if abs(x - px) <= tol and abs(y - py) <= tol:
                return True
        for x, y in via_pts_by_net.get(net_name, ()):
            if abs(x - px) <= tol and abs(y - py) <= tol:
                return True
        return False

    # Inspect every TVS array D1-D4 directly in .kicad_pcb
    tvs_active_nets: dict[str, set[str]] = {}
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

        # Both GND return pads (3 & 8) must be wired to GND with physical copper
        for gp in TVS_GND_PADS:
            g_entries = pads.get(gp, [])
            if len(g_entries) != 1 or g_entries[0][0] != "GND":
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} GND pad {gp} not tied to GND: {g_entries}")
            _, px, py, sx, sy = g_entries[0]
            if not pad_has_copper("GND", px, py, sx, sy):
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} GND pad {gp} lacks copper/via return in .kicad_pcb")

        # All 4 flow-through channels must be coherent, copper-connected, and free of unrelated nets
        clamped: set[str] = set()
        for p_in, p_out in TVS_CHANNEL_PAD_PAIRS:
            e_in = pads.get(p_in, [])
            e_out = pads.get(p_out, [])
            if len(e_in) != 1 or len(e_out) != 1:
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) missing pad in .kicad_pcb")
            net_in, px_in, py_in, sx_in, sy_in = e_in[0]
            net_out, px_out, py_out, sx_out, sy_out = e_out[0]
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
                if not (
                    pad_has_copper("GND", px_in, py_in, sx_in, sy_in)
                    and pad_has_copper("GND", px_out, py_out, sx_out, sy_out)
                ):
                    raise RuntimeError(
                        f"[R2-7] TVS {tvs_ref} grounded spare channel ({p_in},{p_out}) lacks GND copper"
                    )
                continue
            if net_in not in allowed_nets:
                raise RuntimeError(
                    f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) carries unrelated net {net_in!r} "
                    f"(allowed on {tvs_ref}: {sorted(allowed_nets)})"
                )
            if not seg_pts_by_net.get(net_in):
                raise RuntimeError(f"[R2-7] TVS {tvs_ref} net {net_in!r} has zero copper segments in .kicad_pcb")
            if not (
                pad_has_copper(net_in, px_in, py_in, sx_in, sy_in)
                and pad_has_copper(net_in, px_out, py_out, sx_out, sy_out)
            ):
                raise RuntimeError(
                    f"[R2-7] TVS {tvs_ref} channel ({p_in},{p_out}) net {net_in!r} lacks copper touching TVS pads"
                )
            clamped.add(net_in)

        missing_on_tvs = sorted(allowed_nets - clamped)
        if missing_on_tvs:
            raise RuntimeError(
                f"[R2-7] TVS {tvs_ref} missing physical channel clamping for net(s): {missing_on_tvs}"
            )
        tvs_active_nets[tvs_ref] = clamped

    # Derive all 9 esd_ports strictly from physical port-to-TVS connectivity in .kicad_pcb
    derived_esd_ports: list[dict[str, Any]] = []
    for port_id, kind, port_refdes, req_nets, expected_tvs_refs in EXPOSED_ESD_PORT_SPEC:
        if port_refdes not in fp_info:
            raise RuntimeError(f"[R2-7] exposed port {port_id} footprint {port_refdes} missing from .kicad_pcb")
        port_nets = {
            net_name
            for entries in fp_info[port_refdes]["pads"].values()
            for (net_name, _, _, _, _) in entries
            if net_name and not net_name.startswith("unconnected-(")
        }
        tvs_union = set().union(*(tvs_active_nets[r] for r in expected_tvs_refs))
        for net_name in req_nets:
            if net_name not in port_nets:
                raise RuntimeError(
                    f"[R2-7] exposed port {port_id} ({port_refdes}) missing physical net {net_name!r} in .kicad_pcb"
                )
            if net_name not in tvs_union:
                raise RuntimeError(
                    f"[R2-7] exposed port {port_id} ({port_refdes}) net {net_name!r} lacks physical TVS channel "
                    f"copper on {expected_tvs_refs}"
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


def extract_all(
    out_dir: Path,
    *,
    pcb_path: Path = PCB_PATH,
    verify_pcb_hashes: bool = True,
) -> dict[str, Path]:
    # Verify read-only DC IR report (schema 0.2.0, Kirchhoff G*V=I + Kelvin pairs) & fab manifest parity
    pcb_sha = sha256_file(pcb_path)
    dc_ir = json.loads(DC_IR_REPORT_PATH.read_text(encoding="utf-8"))
    if dc_ir.get("schema_version") != "0.2.0" or not dc_ir.get("all_pass"):
        raise RuntimeError("pcb-dc-ir-report.json failed schema_version=='0.2.0' or all_pass check")
    kelvin = dc_ir.get("kelvin_pairs", [])
    if len(kelvin) != 4 or not all(kp.get("pass") is True for kp in kelvin):
        raise RuntimeError("pcb-dc-ir-report.json failed 4/4 kelvin_pairs pass check")
    if verify_pcb_hashes and dc_ir.get("source_pcb_sha256") != pcb_sha:
        raise RuntimeError("pcb-dc-ir-report.json failed source_pcb_sha256 parity check")

    fab_manifest = json.loads(FAB_MANIFEST_PATH.read_text(encoding="utf-8"))
    if verify_pcb_hashes and fab_manifest.get("source_files", {}).get("openphone-v1-phase4a.kicad_pcb", {}).get("sha256") != pcb_sha:
        raise RuntimeError("fab-export-manifest.json .kicad_pcb sha256 mismatch")

    plan = json.loads(PLACEMENT_PLAN_PATH.read_text(encoding="utf-8"))
    mech = json.loads(MECHANICAL_CONTRACT_PATH.read_text(encoding="utf-8"))
    netlist = json.loads(NETLIST_SPEC_PATH.read_text(encoding="utf-8"))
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
