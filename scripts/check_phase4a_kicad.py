#!/usr/bin/env python3
"""Hardened offline, self-test, and live knuth validator for Phase 4a KiCad 9 8L HDI carrier.

Default mode (CI-safe offline):
  1. Verifies pinned KiCad 9.0.9 container digest in solvers/KICAD_IMAGE_LOCK.json & scripts/run_knuth_kicad.sh
  2. Verifies zero private path leaks (/Users/, /home/, file://, \\\\) and .gitignore ignoring out/
  3. Verifies full KiCad 9 ERC/DRC default severity baseline in .kicad_pro
     (power_pin_not_driven==error, track_dangling==warning, empty exclusions, unmodified 12x12 pin_map, 8L HDI rules)
  4. Verifies committed erc-report.json (0 errors, 0 unexpected warnings) and drc-report.json
     (0 errors, 0 unexpected warnings, 0 unconnected, 0 schematic parity)
  5. Verifies justified-only PWR_FLAG allowlist in .kicad_sch (zero PWR_FLAGs on directly-driven power_out rails)
  6. Verifies 201/201 BOM refdes parity in .kicad_sch & .kicad_pcb + 4 M3 holes + 8 Cu layers + 150x100 Edge.Cuts
  7. Verifies 100% pin-to-truth parity across all 28 ComponentTruth JSONs directly on embedded .kicad_pcb pads
     (zero power/GND swaps, SW1 2-state inverter polarity chain, PRELIMINARY_PINOUT_PENDING_FULL_BSDL disclosure)
  8. Verifies real 0.40 mm 1,253-ball FCCSP-1253L U1 footprint with >0 non-GND signal laser VIPPO microvias
  9. Verifies zero duplicate or reversed copper segments in .kicad_pcb
 10. Verifies continuous L2 (In1.Cu) and L7 (In6.Cu) GND poured zones with real (filled_polygon ...)
 11. Verifies AP_GNSS_UART_RX strictly on inner shielded layers (In3.Cu / In4.Cu; zero F.Cu/B.Cu)
 12. Verifies 201/201 CPL vs placement-plan.json (<= 0.01 mm) and 61/61 real footprint containment in mechanical-contract.json
 13. Extracts and verifies 4-path DC IR resistances directly from .kicad_pcb (RS3/RS4 <= 4.5 mOhm, all 4 <= 3.0% drop)
 14. Verifies local official_kicad9.pretty (40) & Custom_Phase4a.pretty (5) SHA-256s vs footprint-provenance.json
 15. Verifies fab-export-manifest.json source hashes, counts, and 64-hex artifact hashes

--self-test mode:
  Runs 7 negative mutations in temporary copies and asserts every single one is caught:
    (1) power_pin_not_driven=ignore
    (2) track_dangling warning in DRC report
    (3) unjustified PWR_FLAG on directly-driven 1V8_AON
    (4) reintroduced 49.8 mm x 0.22 mm series trace on VDD_CPU_BIG_0V85
    (5) AP_GNSS_UART_RX segment placed on B.Cu
    (6) power/GND swap on U1.H27 (VDD_LOGIC_1 -> GND)
    (7) SW1 polarity inversion (U10.6 -> KILL_SW_CELL bypassing U39A)

--knuth mode (opt-in live remote execution via scripts/run_knuth_kicad.sh):
  Runs all offline checks, then verifies on knuth:
    - kicad-cli --version == 9.0.9
    - All 40 official footprint SHA-256s match /usr/share/kicad/footprints verbatim
    - Live ERC, DRC (--severity-all --all-track-errors --schematic-parity), Gerbers, Drills, IPC-2581, CPL
    - Live 0 ERC/DRC errors/warnings/unconnected/parity
    - Live CPL byte-for-byte raw SHA-256 identical + canonical_sha256 identical across all 28 fab artifacts
"""

from __future__ import annotations

import argparse
import copy
import csv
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

CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
REL_DIR = CARRIER_DIR / "rev-a-release"
BOM_YAML = CARRIER_DIR / "bom.yaml"
KICAD_DIR = CARRIER_DIR / "kicad"
IMAGE_LOCK = REPO_ROOT / "solvers" / "KICAD_IMAGE_LOCK.json"
RUNNER_SH = REPO_ROOT / "scripts" / "run_knuth_kicad.sh"

PROJECT_NAME = "openphone-v1-phase4a"
EXPECTED_DIGEST = "kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729"
EXPECTED_VERSION = "9.0.9"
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

RHO_CU = 1.7e-8
T_CU = 35e-6
R_SQ_MOHM = (RHO_CU / T_CU) * 1e3
R_MICROVIA_MOHM = (RHO_CU * 0.065e-3 / (math.pi * 0.10e-3 * 20e-6)) * 1e3
R_COREVIA_MOHM = (RHO_CU * 1.370e-3 / (math.pi * 0.20e-3 * 25e-6)) * 1e3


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


def parse_and_check_pcb(
    pcb_text: str,
    bom_refs: set[str],
    plan: dict[str, Any],
    mech: dict[str, Any],
    netlist: dict[str, Any],
    truths: dict[str, dict[str, Any]],
    errors: list[str],
) -> dict[str, Any]:
    check_sexpr_balanced(pcb_text, ".kicad_pcb", errors)
    if U1_DISCLOSURE not in pcb_text:
        errors.append(f".kicad_pcb missing required {U1_DISCLOSURE} disclosure")

    tree = gen.parse_sexpr(pcb_text)
    copper_layers: set[str] = set()
    net_id_to_name: dict[int, str] = {}
    fp_by_ref: dict[str, dict[str, Any]] = {}
    pad_net_by_ref: dict[str, dict[str, str]] = defaultdict(dict)
    fp_pad_pos: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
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
                fp_by_ref[ref] = {"fp_id": fp_id, "kx": fx, "ky": fy, "rot": frot, "pads": pads_local}
                for pd in pads_local:
                    if pd["num"]:
                        pad_net_by_ref[ref][pd["num"]] = pd["net"]
                        pkx, pky = gen.xform_kicad(fx, fy, frot, pd["lx"], pd["ly"])
                        fp_pad_pos[(ref, pd["num"])].append((pkx, pky))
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

    # 2. 201/201 BOM refdes + 4 M3 mounting holes
    pcb_bom_refs = {r for r in fp_by_ref if not r.startswith("MH")}
    pcb_mh_refs = {r for r in fp_by_ref if r.startswith("MH")}
    if pcb_bom_refs != bom_refs:
        errors.append(f".kicad_pcb BOM refdes mismatch: missing={sorted(bom_refs - pcb_bom_refs)[:10]}, extra={sorted(pcb_bom_refs - bom_refs)[:10]}")
    if len(pcb_mh_refs) != 4:
        errors.append(f".kicad_pcb expected 4 MH footprints, found {len(pcb_mh_refs)}")

    # 3. Zero duplicate or reversed segments
    if dup_seg_count > 0:
        errors.append(f".kicad_pcb contains {dup_seg_count} duplicate or reversed copper segments")

    # 4. Real 0.40 mm 1,253-ball FCCSP-1253L U1 + >0 non-GND signal laser VIPPO microvias
    u1_fp = fp_by_ref.get("U1")
    if not u1_fp:
        errors.append(".kicad_pcb missing U1 footprint")
    else:
        u1_pads = [p for p in u1_fp["pads"] if p["num"]]
        if len(u1_pads) != 1253:
            errors.append(f".kicad_pcb U1 pad count={len(u1_pads)} (expected exact 1,253 FCCSP-1253L balls)")
        if any(abs(p["sx"] - 0.22) > 0.01 or abs(p["sy"] - 0.22) > 0.01 for p in u1_pads):
            errors.append(".kicad_pcb U1 pads must be 0.22 mm NSMD circular BGA lands")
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

    # 5. Continuous L2 (In1.Cu) and L7 (In6.Cu) GND poured zones with real (filled_polygon ...)
    gnd_areas: dict[str, float] = {}
    for z in zones_by_net.get("GND", []):
        gnd_areas[z["layer"]] = gnd_areas.get(z["layer"], 0.0) + sum(fp["area_mm2"] for fp in z["filled_polygons"])
    for req_lay in ("In1.Cu", "In6.Cu"):
        if gnd_areas.get(req_lay, 0.0) < 10000.0:
            errors.append(f".kicad_pcb {req_lay} GND poured filled_polygon area={gnd_areas.get(req_lay, 0.0):.1f} mm2 (< 10000 mm2)")

    # 6. AP_GNSS_UART_RX strictly on inner shielded layers (In3.Cu / In4.Cu; ZERO F.Cu or B.Cu!)
    rx_segs = segs_by_net.get("AP_GNSS_UART_RX", [])
    if not rx_segs:
        errors.append(".kicad_pcb AP_GNSS_UART_RX has 0 routed segments")
    rx_layers = {lay for lay, _, _, _ in rx_segs}
    forbidden_rx = rx_layers & {"F.Cu", "B.Cu"}
    if forbidden_rx:
        errors.append(f".kicad_pcb AP_GNSS_UART_RX violates inner-layer shielding: found segments on {sorted(forbidden_rx)}")
    if not (rx_layers & {"In3.Cu", "In4.Cu"}):
        errors.append(f".kicad_pcb AP_GNSS_UART_RX must route on In3.Cu/In4.Cu, found {sorted(rx_layers)}")

    # 7. 100% Pin-to-truth parity across all 28 ComponentTruth JSONs directly on embedded .kicad_pcb pads + SW1 polarity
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

    # 8. Extract and verify 4-path DC IR resistances directly from .kicad_pcb copper geometry!
    def pad_center(ref: str, pnums: list[str]) -> tuple[float, float]:
        pts = [pt for pn in pnums for pt in fp_pad_pos[(ref, pn)]]
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

    def eval_leg(net_name: str, sxy: tuple[float, float], dxy: tuple[float, float]) -> dict[str, Any]:
        span = math.hypot(dxy[0] - sxy[0], dxy[1] - sxy[1])
        best_r: float | None = None
        for z in zones_by_net.get(net_name, []):
            for fp in z["filled_polygons"]:
                bb = fp["bbox"]
                m = 2.0
                if (bb[0] - m <= sxy[0] <= bb[2] + m and bb[1] - m <= sxy[1] <= bb[3] + m
                        and bb[0] - m <= dxy[0] <= bb[2] + m and bb[1] - m <= dxy[1] <= bb[3] + m):
                    bw = bb[2] - bb[0]
                    bh = bb[3] - bb[1]
                    eff_w = min(fp["area_mm2"] / max(span, 1.0), max(min(bw, bh), 1.0))
                    rp = R_SQ_MOHM * (span / max(eff_w, 0.2))
                    if best_r is None or rp < best_r:
                        best_r = rp
        if best_r is not None:
            r_cu = best_r
            mode = "poured_zone"
        else:
            r_cu = sum(
                R_SQ_MOHM * (math.hypot(p2[0] - p1[0], p2[1] - p1[1]) / max(w, 0.05))
                for lay, w, p1, p2 in segs_by_net.get(net_name, [])
                if lay != "In1.Cu"
            )
            mode = "series_trace"
        uv_s = sum(1 for k, x, y, s, d, l in vias_by_net[net_name] if k == "micro" and math.hypot(x - sxy[0], y - sxy[1]) <= 3.2)
        uv_d = sum(1 for k, x, y, s, d, l in vias_by_net[net_name] if k == "micro" and math.hypot(x - dxy[0], y - dxy[1]) <= 3.2)
        cv_s = sum(1 for k, x, y, s, d, l in vias_by_net[net_name] if k == "blind" and math.hypot(x - sxy[0], y - sxy[1]) <= 3.2)
        cv_d = sum(1 for k, x, y, s, d, l in vias_by_net[net_name] if k == "blind" and math.hypot(x - dxy[0], y - dxy[1]) <= 3.2)
        r_v = R_MICROVIA_MOHM / max(uv_s, 1) + R_MICROVIA_MOHM / max(uv_d, 1) + R_COREVIA_MOHM / max(cv_s, 1) + R_COREVIA_MOHM / max(cv_d, 1)
        return {"mode": mode, "span_mm": span, "r_cu": r_cu, "r_via": r_v}

    dc_ir_results: dict[str, float] = {}
    for sh, rl, vn, im, lim, p1, p2 in [
        ("RS1", "VSYS_NVDC",        3.80, 3.0, None, ("VSYS_NVDC_PRE", ("U6", ["15"]), ("RS1", ["1"])), ("VSYS_NVDC", ("RS1", ["2"]), ("U5", ["21", "22", "28", "33", "34"]))),
        ("RS2", "VCC_3V3_BB",       3.30, 1.2, None, ("VCC_3V3_BB_PRE", ("L1", ["2"]), ("RS2", ["1"])), ("VCC_3V3_BB", ("RS2", ["2"]), ("U4", ["2", "39"]))),
        ("RS3", "VDD_CPU_BIG_0V85", 0.85, 3.0, 4.5,  ("VDD_CPU_BIG_0V85_PRE", ("U5", ["50", "51"]), ("RS3", ["1"])), ("VDD_CPU_BIG_0V85", ("RS3", ["2"]), ("U1", ["M24"]))),
        ("RS4", "VDD_LOGIC_0V75",   0.75, 3.0, 4.5,  ("VDD_LOGIC_0V75_PRE", ("U5", ["35", "36"]), ("RS4", ["1"])), ("VDD_LOGIC_0V75", ("RS4", ["2"]), ("U1", ["H27"]))),
    ]:
        a = eval_leg(p1[0], pad_center(*p1[1]), pad_center(*p1[2]))
        b = eval_leg(p2[0], pad_center(*p2[1]), pad_center(*p2[2]))
        rg = 0.5 * R_SQ_MOHM * ((a["span_mm"] + b["span_mm"]) / 20.0)
        rpcb = a["r_cu"] + a["r_via"] + b["r_cu"] + b["r_via"] + rg
        pct = 100.0 * im * (rpcb + 2.0) / (vn * 1000.0)
        dc_ir_results[sh] = round(rpcb, 3)
        if lim is not None and rpcb > lim:
            errors.append(f".kicad_pcb DC IR failure on {sh} ({rl}): R_pcb={rpcb:.3f} mOhm > {lim:.2f} mOhm limit")
        if pct > 3.0:
            errors.append(f".kicad_pcb DC IR budget exceeded on {sh} ({rl}): {pct:.2f}% > 3.0%")

    # 9. Verify 61/61 real footprint envelope containment in mechanical-contract.json (exact 3-field shape!)
    keepouts = {k["refdes"]: k for k in mech.get("keepouts_3d", [])}
    if len(keepouts) != 61:
        errors.append(f"mechanical-contract.json expected 61 Keepout3D boxes, got {len(keepouts)}")
    for k in mech.get("keepouts_3d", []):
        if set(k.keys()) != {"refdes", "bbox_mm", "layer"}:
            errors.append(f"mechanical-contract.json Keepout3D {k.get('refdes')} violates exact 3-field sculta_meta v1.0 shape")
    pl_by_ref = {p["refdes"]: p for p in plan["placements"]}
    for ref, k in keepouts.items():
        kb = k["bbox_mm"]
        pb = pl_by_ref[ref]["courtyard_bbox_2d_mm"]
        if kb[0] > pb[0] + 1e-6 or kb[1] > pb[1] + 1e-6 or kb[3] < pb[2] - 1e-6 or kb[4] < pb[3] - 1e-6:
            errors.append(f"Keepout3D {ref} {kb} does not contain real footprint envelope {pb}")

    return {
        "u1_signal_microvias": u1_sig_uv if u1_fp else 0,
        "total_microvias": sum(1 for vlst in vias_by_net.values() for v in vlst if v[0] == "micro"),
        "total_core_vias": sum(1 for vlst in vias_by_net.values() for v in vlst if v[0] == "blind"),
        "segment_count": sum(len(v) for v in segs_by_net.values()),
        "zone_count": sum(len(v) for v in zones_by_net.values()),
        "gnd_areas_mm2": {k: round(v, 1) for k, v in gnd_areas.items()},
        "dc_ir_mohm": dc_ir_results,
    }


def load_all_truths() -> dict[str, dict[str, Any]]:
    truths: dict[str, dict[str, Any]] = {}
    for folder in (CARRIER_DIR / "truths", REL_DIR / "truths"):
        for p in sorted(folder.glob("*.component-truth.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            truths[d["mpn"]] = d
    return truths


def run_offline_checks(kicad_dir: Path, errors: list[str], check_manifest: bool = True) -> dict[str, Any]:
    # 1. Pinned image lock & runner
    lock = json.loads(IMAGE_LOCK.read_text(encoding="utf-8"))
    if lock.get("repo_digest") != EXPECTED_DIGEST or lock.get("kicad_cli_version") != EXPECTED_VERSION:
        errors.append("solvers/KICAD_IMAGE_LOCK.json digest or version mismatch")
    runner_txt = RUNNER_SH.read_text(encoding="utf-8")
    if EXPECTED_DIGEST not in runner_txt:
        errors.append("scripts/run_knuth_kicad.sh missing pinned KiCad 9.0.9 digest")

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

    bom_refs = set(gen.parse_bom_yaml(BOM_YAML).keys())
    plan = json.loads((REL_DIR / "placement-plan.json").read_text(encoding="utf-8"))
    mech = json.loads((REL_DIR / "mechanical-contract.json").read_text(encoding="utf-8"))
    netlist = json.loads((REL_DIR / "netlist-spec.json").read_text(encoding="utf-8"))
    truths = load_all_truths()

    pro_obj = json.loads((kicad_dir / f"{PROJECT_NAME}.kicad_pro").read_text(encoding="utf-8"))
    check_pro_baseline(pro_obj, errors)

    erc_obj = json.loads((kicad_dir / "erc-report.json").read_text(encoding="utf-8"))
    drc_obj = json.loads((kicad_dir / "drc-report.json").read_text(encoding="utf-8"))
    check_reports(erc_obj, drc_obj, errors)

    sch_stats = check_schematic((kicad_dir / f"{PROJECT_NAME}.kicad_sch").read_text(encoding="utf-8"), bom_refs, errors)
    pcb_stats = parse_and_check_pcb(
        (kicad_dir / f"{PROJECT_NAME}.kicad_pcb").read_text(encoding="utf-8"),
        bom_refs, plan, mech, netlist, truths, errors,
    )

    if check_manifest:
        # Footprint provenance SHA-256 verification
        prov = json.loads((kicad_dir / "footprint-provenance.json").read_text(encoding="utf-8"))
        if prov.get("official_count") != 40 or prov.get("custom_count") != 5:
            errors.append(f"footprint-provenance.json expected 40 official + 5 custom, got {prov.get('official_count')}+{prov.get('custom_count')}")
        for item in prov.get("official_footprints", []) + prov.get("custom_footprints", []):
            fp_p = kicad_dir / item["local_path"]
            if not fp_p.is_file():
                errors.append(f"missing footprint file: {item['local_path']}")
            elif raw_sha256(fp_p) != item["sha256"]:
                errors.append(f"footprint SHA-256 mismatch: {item['local_path']}")

        # fab-export-manifest.json & 201/201 CPL check (<= 0.01 mm vs placement-plan.json)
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

        # pcb-dc-ir-report.json parity check
        ir_doc = json.loads((kicad_dir / "pcb-dc-ir-report.json").read_text(encoding="utf-8"))
        if ir_doc.get("source_pcb_sha256") != raw_sha256(kicad_dir / f"{PROJECT_NAME}.kicad_pcb"):
            errors.append("pcb-dc-ir-report.json source_pcb_sha256 mismatch")
        if not ir_doc.get("all_pass") or len(ir_doc.get("paths", [])) != 4:
            errors.append("pcb-dc-ir-report.json must pass all 4 monitored shunt paths")

    return {"sch": sch_stats, "pcb": pcb_stats}


def run_self_test() -> int:
    """Run 7 mandatory negative mutation tests; every single mutation MUST fail cleanly."""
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

        # 4. Reintroduced 49.8 mm x 0.22 mm series trace replacing VDD_CPU_BIG_0V85 poured zone
        c4 = copy_case("m4_dcir_series")
        pcb = (c4 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_nid = re.search(r'\(net (\d+) "VDD_CPU_BIG_0V85"\)', pcb)
        assert m_nid
        cpu_nid = m_nid.group(1)
        # Strip VDD_CPU_BIG_0V85 poured zone & inject 49.8mm x 0.22mm series trace
        pcb_mut = re.sub(r'\t\(zone \(net ' + cpu_nid + r'\) \(net_name "VDD_CPU_BIG_0V85"\).*?\n\t\)\n', "", pcb, flags=re.S)
        pcb_mut = pcb_mut[:-2] + f'\n\t(segment (start 10.0 10.0) (end 59.8 10.0) (width 0.22) (layer "In3.Cu") (net {cpu_nid}) (uuid "00000000-0000-0000-0000-000000000001"))\n)\n'
        (c4 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e4: list[str] = []
        run_offline_checks(c4, e4, check_manifest=False)
        assert any("DC IR failure on RS3" in x for x in e4), f"M4 missed: {e4}"
        cases.append(("reintroduced_49.8mm_x_0.22mm_series_trace", e4[0]))

        # 5. AP_GNSS_UART_RX on B.Cu
        c5 = copy_case("m5_gnss_bcu")
        pcb = (c5 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_rx = re.search(r'\(net (\d+) "AP_GNSS_UART_RX"\)', pcb)
        assert m_rx
        rx_nid = m_rx.group(1)
        pcb_mut = pcb[:-2] + f'\n\t(segment (start 50.0 50.0) (end 60.0 50.0) (width 0.1) (layer "B.Cu") (net {rx_nid}) (uuid "00000000-0000-0000-0000-000000000002"))\n)\n'
        (c5 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e5: list[str] = []
        run_offline_checks(c5, e5, check_manifest=False)
        assert any("AP_GNSS_UART_RX" in x and "B.Cu" in x for x in e5), f"M5 missed: {e5}"
        cases.append(("AP_GNSS_UART_RX_on_B.Cu", e5[0]))

        # 6. Power/GND swap on U1.H27 (VDD_LOGIC_1 -> GND)
        c6 = copy_case("m6_pwr_gnd_swap")
        pcb = (c6 / f"{PROJECT_NAME}.kicad_pcb").read_text()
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
        (c6 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb_mut)
        e6: list[str] = []
        run_offline_checks(c6, e6, check_manifest=False)
        assert any("POWER/GND SWAP" in x and "U1.H27" in x for x in e6), f"M6 missed: {e6}"
        cases.append(("power_gnd_swap_U1.H27", e6[0]))

        # 7. SW1 polarity inversion (U10.6 -> KILL_SW_CELL bypassing U39A)
        c7 = copy_case("m7_sw1_polarity")
        pcb = (c7 / f"{PROJECT_NAME}.kicad_pcb").read_text()
        m_ksc = re.search(r'\(net (\d+) "KILL_SW_CELL"\)', pcb)
        assert m_ksc
        ksc_nid = m_ksc.group(1)
        # Mutate U10 pad "6" net from CELL_USB_nOE to KILL_SW_CELL
        u10_pos = pcb.find('Reference" "U10"')
        assert u10_pos != -1
        tail = pcb[u10_pos:]
        tail_mut = re.sub(r'\(net \d+ "CELL_USB_nOE"\)', f'(net {ksc_nid} "KILL_SW_CELL")', tail, count=1)
        assert tail_mut != tail
        (c7 / f"{PROJECT_NAME}.kicad_pcb").write_text(pcb[:u10_pos] + tail_mut)
        e7: list[str] = []
        run_offline_checks(c7, e7, check_manifest=False)
        assert any("SW1 cellular kill-switch" in x for x in e7), f"M7 missed: {e7}"
        cases.append(("SW1_polarity_inversion", e7[0]))

        for name, msg in cases:
            print(f"  [PASS negative] {name}: caught -> {msg}")
        print(f"[PASS] check_phase4a_kicad.py --self-test ({len(cases)}/7 negative mutations cleanly rejected)")
        return 0


def run_knuth_checks(errors: list[str]) -> dict[str, Any]:
    # 1. Verify pinned kicad-cli version on knuth
    v_res = subprocess.run([str(RUNNER_SH), "--version"], cwd=REPO_ROOT, capture_output=True, text=True)
    if v_res.returncode != 0 or v_res.stdout.strip() != EXPECTED_VERSION:
        errors.append(f"knuth kicad-cli --version failed or mismatch: rc={v_res.returncode} out={v_res.stdout.strip()!r}")
        return {}

    # 2. Verify all 40 official footprints SHA-256 directly against /usr/share/kicad/footprints inside pinned container!
    prov = json.loads((KICAD_DIR / "footprint-provenance.json").read_text(encoding="utf-8"))
    out_dir = KICAD_DIR / "out"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    knuth_sh = """
set -euo pipefail
mkdir -p /work/out/gerbers /work/out/drill /work/out/ipc2581 /work/out/cpl
python3 - <<'PY'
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
        [str(RUNNER_SH), "--workdir", str(KICAD_DIR), "--pull-dir", str(out_dir), "--pull-subpath", "out", "--", "bash", "-c", knuth_sh],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    if res.returncode != 0:
        errors.append(f"knuth live verification failed (rc={res.returncode}): {res.stderr[:400]}")
        return {}

    fp_chk = json.loads((out_dir / "fp-sha-check.json").read_text(encoding="utf-8"))
    if fp_chk["checked"] != 40 or fp_chk["mismatches"]:
        errors.append(f"knuth official footprint SHA-256 check failed: {fp_chk}")

    live_erc = json.loads((out_dir / "erc-report.json").read_text(encoding="utf-8"))
    live_drc = json.loads((out_dir / "drc-report.json").read_text(encoding="utf-8"))
    check_reports(live_erc, live_drc, errors, label_prefix="[knuth live] ")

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
        errors.append(f"knuth live artifact set mismatch: missing={sorted(set(expected_arts)-set(live_arts))}, extra={sorted(set(live_arts)-set(expected_arts))}")
    else:
        for rel, exp in expected_arts.items():
            got = live_arts[rel]
            if exp["kind"] == "cpl" and got["sha256"] != exp["sha256"]:
                errors.append(f"knuth live CPL raw SHA-256 mismatch: {got['sha256']} != {exp['sha256']}")
            if got["canonical_sha256"] != exp["canonical_sha256"]:
                errors.append(f"knuth live canonical SHA-256 mismatch on {rel}: {got['canonical_sha256']} != {exp['canonical_sha256']}")

    return {"official_fps_verified": fp_chk["checked"], "live_artifacts_verified": len(live_arts)}


def main() -> int:
    ap = argparse.ArgumentParser(description="Hardened validator for Phase 4a Rev A.1 KiCad 9 8L HDI release")
    ap.add_argument("--self-test", action="store_true", help="Run 7 negative mutation self-tests")
    ap.add_argument("--knuth", action="store_true", help="Also run live ERC/DRC/fab/CPL/footprint-SHA checks on knuth")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    errors: list[str] = []
    stats = run_offline_checks(KICAD_DIR, errors, check_manifest=True)
    knuth_stats: dict[str, Any] = {}
    if args.knuth and not errors:
        knuth_stats = run_knuth_checks(errors)

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    pcb_s = stats["pcb"]
    sch_s = stats["sch"]
    ir = pcb_s["dc_ir_mohm"]
    extra = (
        f", knuth live: 40/40 official FP SHAs + {knuth_stats['live_artifacts_verified']} fab artifacts canonical-SHA & CPL raw-SHA verified"
        if args.knuth else ""
    )
    print(
        f"[PASS] Phase 4a Rev A.1 KiCad 9 8L HDI valid "
        f"(201/201 BOM + 4 MH, 0 ERC err/warn, 0 DRC err/warn/unconn/parity, "
        f"PWR_FLAGs={len(sch_s['pwr_flags'])}, U1 VIPPO={pcb_s['u1_signal_microvias']} sig uV, "
        f"uV={pcb_s['total_microvias']}, coreV={pcb_s['total_core_vias']}, segs={pcb_s['segment_count']}, "
        f"zones={pcb_s['zone_count']} [L2/L7 GND={pcb_s['gnd_areas_mm2']}], "
        f"DC IR mOhm: RS1={ir['RS1']} RS2={ir['RS2']} RS3={ir['RS3']} RS4={ir['RS4']}{extra})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
