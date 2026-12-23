#!/usr/bin/env python3
"""Offline Rev B parity, copper connectivity, timing and DC checks. Explicit live mode only."""

from __future__ import annotations

import argparse
import copy
import csv
import math
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import generate_phase4a_revb_kicad as gen
from check_phase4a_kicad import HEX64_RE, canonical_sha256, raw_sha256
from generate_phase4a_revb_kicad import (
    DEFAULT_OUT_DIR as ROOT,
    PROJECT_NAME,
    REPO_ROOT,
    RUNNER_SH,
    children,
    field,
    point,
    read,
    s_val,
    tracks,
    parse_sexpr,
)

PCB = ROOT / (PROJECT_NAME + ".kicad_pcb")
EXPECTED_VERSION = "9.0.9"
MANIFEST_NAME = "fab-export-manifest.json"
DIAGNOSTIC_NAMES = ("erc-report.json", "drc-report.json")
SOURCE_NAMES = (
    PROJECT_NAME + ".kicad_pro",
    PROJECT_NAME + ".kicad_sch",
    PCB.name,
    "openphone_phase4a_revb.kicad_sym",
    "fp-lib-table",
    "sym-lib-table",
    "footprint-provenance.json",
    "netlist-revb.json",
)
CPL_NAME = f"cpl/{PROJECT_NAME}-cpl.csv"
CPL_FIELDS = ("refdes", "val", "package", "pos_x_mm", "pos_y_mm", "rot_deg", "side")
CPL_HEADER = ("Ref", "Val", "Package", "PosX", "PosY", "Rot", "Side")
PRIVATE_PATH = re.compile(r"file://|(?:^|[\s\"'=:(<])(?:[/\\][^\s]|[A-Za-z]:[/\\])", re.I)
SHEET_UUID_PATH = re.compile(r"(?:/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})+")
REPORT_SCHEMAS = {kind: f"https://schemas.kicad.org/{kind}.v1.json" for kind in ("erc", "drc")}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_design(components):
    parts = {c["refdes"]: c for c in components}
    pads = {(r, p["pad_num"]): p["net"] for r, c in parts.items() for p in c["pins"]}
    require(len(parts) == len(components), "duplicate refdes")
    require(len(pads) == sum(len(c["pins"]) for c in components), "duplicate pin")
    require(len(parts["U1"]["pins"]) == 1253, "RK3588S ball count")
    require({int(p["pad_num"]) for p in parts["U4"]["pins"]} == set(range(1, 76)) - set(range(12, 20)), "Key B notch")
    for net, count in Counter(pads.values()).items():
        require(not net or count > 1, "single pad net " + net)
    for r, v in {
        "C26": "2.2uF",
        "R_PMIC_RESETB_PU": "10k",
        "D_PWRON": "PMEG2020AEA",
        "D_EC_BTN": "BAS70WS",
        "R_COMP_U9": "10k",
        "C_COMP_U9": "4.7nF X7R",
        "C_HF_U9": "100pF C0G",
        "L_BB": "4.7uH Isat>=12A Leff>=3.5uH",
        "R_BOOT_UP": "100k",
        "R_BOOT_DN": "499k",
        "Q_U51_DIS": "DMN2058U",
        "R_PD2_PD": "10k",
        "R_U51_EN_PU": "100k",
        "D6": "PMEG2020AEA",
        "C_U6_BAT": "10uF",
        "C_U6_SYS1": "10uF",
        "C_U6_SYS2": "10uF",
        "C_U6_REGN": "4.7uF",
    }.items():
        require(parts[r]["value"] == v and not parts[r]["dnp"], "value or population " + r)
    for net, contacts in {
        "": "U5.25 U5.26 U5.27 U5.41 U5.42 U5.43 U5.54 U5.55 U5.56 U1.AM2 U1.H1 U1.B7 U1.A33 U1.AC39 U1.W41 U4.41 U4.43 U4.47 U4.49",
        "GND": "R_U57_FB_DN.2 R_U5_VDC_PD.2 R_U5_EXTEN_PD.2 U9.17 R_PD2_PD.2 Q_U51_DIS.2 R_BOOT_DN.2 U47.9",
        "1V8_AON": "L_BUCK8.2 U5.5 U57.1 U57.2 U57.3 D6.1 R_U51_EN_PU.1 R_BOOT_UP.1 U51.1 U51.2",
        "VDD_USB3_PHY_0V85": "D6.2 U1.J36 FB_J36.2 R_U51_FB_UP.1",
        "SARADC_IN0_BOOT": "U1.AW15 R_BOOT_UP.2 R_BOOT_DN.1 TP_BOOT_MASKROM.1",
        "U51_DISABLE": "U3.54 R_PD2_PD.1 Q_U51_DIS.1",
        "U51_EN": "U51.3 Q_U51_DIS.3 R_U51_EN_PU.2",
        "U9_COMP": "U9.15 R_COMP_U9.1 C_HF_U9.1",
        "COMP_RC": "R_COMP_U9.2 C_COMP_U9.1",
        "PMIC_VCCIO_1V8": "U5.20 C26.1 R_PMIC_RESETB_PU.1",
        "PMIC_RESETB": "U5.40 U56.1 R_PMIC_RESETB_PU.2",
        "TRRS_HP_R": "U8.19 J8.R1",
        "TRRS_HP_L": "U8.20 J8.T",
        "U5_SW1": "U5.50 U5.51 L_BUCK1.1",
        "U5_SW2": "U5.35 U5.36 L_BUCK2.1",
        "U5_SW4": "U5.23 L_BUCK4.1",
        "U5_SW5": "U5.45 L_BUCK5.1",
        "U5_SW6": "U5.29 L_BUCK6.1",
        "VSYS_NVDC": "U5.1 U5.7 U5.21 U5.22 U5.28 U5.33 U5.34 U5.44 U5.52 U5.53 U5.59",
        "PMIC_PWRON_N": "D_PWRON.2 U5.4",
        "PMIC_VDC": "U5.32 R_U5_VDC_PD.1",
        "PMIC_EXT_EN": "U5.39 R_U5_EXTEN_PD.1",
        "BTN_POWER_N": "SW6.1 D_PWRON.1 D_EC_BTN.1",
        "EC_BTN_POWER_N": "U3.17 D_EC_BTN.2 R52.2",
        "U5_SW8": "U5.6 L_BUCK8.1",
        "U5_SW9": "U5.68 L_BUCK9.1",
        "VDD_CPU_BIG_0V85_PRE": "L_BUCK1.2 U5.49 RS3.1",
        "VDD_LOGIC_0V75_PRE": "L_BUCK2.2 U5.37 RS4.1",
        "VDD_3V3_IO": "L_BUCK4.2 U5.24",
        "VDD_DDR_VDD2_1V1": "L_BUCK9.2 U5.67 R33.1",
        "VDD_CAM_2V8_PRE": "L_BUCK5.2 U5.46 R31.1 U15.1",
        "PMIC_FB5": "U5.47 R31.2 R32.1",
        "PMIC_FB6": "U5.31 R_FB6_UP.2 R_FB6_DN.1",
        "VDD_DDR_VDDQ_0V6": "L_BUCK6.2 U5.30 R_FB6_UP.1",
        "VDD_CAM_1V2_PRE": "U57.10 U57.11 C_U57_OUT.1 R_U57_FB_UP.1 U16.1 U16.2",
        "U57_FB": "U57.9 R_U57_FB_UP.2 R_U57_FB_DN.1",
        "PMIC_FB9": "U5.66 R33.2 R34.1",
        "BB_SW1": "U9.8 L_BB.1",
        "BB_SW2": "U9.10 L_BB.2",
        "BB_PWR_GOOD_SW": "U49.4 U54.3 U3.44 U48.3 U50.3",
        "KILL_CELL_ACTIVE_H": "U39.6 U10.6 U47.2 Q_BB_DISCHG.1",
        "U9_VCC": "U9.18 C_U9_VCC1.1 C_U9_VCC2.1 R_PG_PU.1",
        "AP_NPOR": "U18.4 U3.24 U1.V42",
        "U24_WP_N": "U3.10 U24.3",
    }.items():
        for contact in contacts.split():
            require(pads[tuple(contact.split("."))] == net, contact + " expected " + net)
    for r in ["21", "22"]:
        for pin, letter in [("G2", "A"), ("T2", "B")]:
            pull = "R_ODT_" + r + letter
            require(
                parts[pull]["value"] == "10k"
                and pads[pull, "2"] == "VDD_DDR_VDD2_1V1"
                and pads[pull, "1"] == pads["U" + r, pin]
                and list(pads.values()).count(pads[pull, "1"]) == 2,
                pull,
            )
    for r, c in parts.items():
        if r.startswith("L_BUCK"):
            require(c["mpn"] == "MWTC201610SR47MT" and c["footprint"] == "Inductor_SMD:L_Murata_DFE201610P"
                    and c["value"] == "0.47uH Isat>=4A" and not c["dnp"], r)
        if r.startswith("R_PCM_") or r == "C_U51_NR":
            require(c["dnp"], r)
        if r.startswith(("C_BB_SS_TX_", "R_BB_SS_RX_")):
            require(c["redcap_dnp"] and not c["dnp"], r)
    return pads


def parity(tree, components):
    # Compare every physical pad, including duplicate shield/thermal lands and NC labels.
    expected = check_design(components)
    ids = {s_val(n[1]): s_val(n[2]) for n in children(tree, "net")}
    require(len(ids) == len(children(tree, "net")) == len(set(ids.values())), "nonunique net table")
    actual = {}
    refs = {c["refdes"]: c for c in components}
    seen = set()
    for fp in children(tree, "footprint"):
        properties = {s_val(n[1]): s_val(n[2]) for n in children(fp, "property")}
        ref = properties["Reference"]
        require(ref not in seen, ref)
        seen.add(ref)
        c = refs[ref]
        require(properties["Value"] == c["value"] and s_val(fp[1]) == c["footprint"], ref + " footprint/value")
        require(("dnp" in field(fp, "attr")) == c["dnp"], ref + " DNP")
        for pad in children(fp, "pad"):
            num = s_val(pad[1])
            if not num:
                continue
            nid, name = field(pad, "net")
            require(ids[nid] == name, ref + " net ID mismatch")
            net = "" if name.startswith("unconnected-(") else name
            require((ref, num) in expected and expected[ref, num] == net, ref + "." + num + " net mismatch")
            actual[ref, num] = net
    require(actual == expected and seen == refs.keys(), "PCB pad parity")
    return ids


def check_shield(tree):
    names = {
        "AP_GNSS_UART_TX",
        "AP_GNSS_UART_RX",
        "AP_ROT_SPI_CLK",
        "AP_ROT_SPI_MOSI",
        "AP_ROT_SPI_MISO",
        "AP_ROT_SPI_CS_N",
    }
    inner = set()
    escapes = Counter()
    ends = defaultdict(Counter)
    ids = {s_val(n[1]): s_val(n[2]) for n in children(tree, "net")}
    top = defaultdict(set)
    core = defaultdict(set)
    for via in children(tree, "via"):
        net = ids[field(via, "net")[0]]
        if net in names:
            (top if "F.Cu" in field(via, "layers") else core)[net].add(point(via, "at"))
    for net, layer, a, b, _ in tracks(tree):
        if net not in names:
            continue
        if layer in ("In3.Cu", "In4.Cu"):
            inner.add(net)
        else:
            require(layer == "In1.Cu" and net != "AP_GNSS_UART_RX", net + " outside stripline")
            escapes[net] += math.dist(a, b)
            ends[net].update((a, b))
    for net in names - {"AP_GNSS_UART_RX"}:
        tips = {p for p, n in ends[net].items() if n == 1}
        require(
            escapes[net] <= 2
            and len(top[net]) == 2
            and top[net] <= tips
            and len(tips) == 4
            and tips - top[net] <= core[net],
            net + " invalid In1 escape",
        )
    require(inner == names, "missing shielded route")
    return dict(escapes)


def point_distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == dy == 0:
        return math.dist(p, a)
    t = min(1, max(0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def distance(a, b, c, d):
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0
    return min(point_distance(a, c, d), point_distance(b, c, d), point_distance(c, a, b), point_distance(d, a, b))


def check_core_planes(tree, ids):
    # Test the emitted copper independently of the router's grid. Include
    # segments crossing the entire corridor with both endpoints outside it.
    for net, layer, a, b, width in tracks(tree):
        if layer not in ("In5.Cu", "B.Cu") or net in gen.HIGH_CURRENT_POWER_NETS:
            continue
        r = width / 2
        require(
            max(a[0], b[0]) + r < 77
            or min(a[0], b[0]) - r > 111
            or max(a[1], b[1]) + r < 62
            or min(a[1], b[1]) - r > 92,
            f"{net} cuts the core power corridor on {layer} at {a}–{b}",
        )

    counts = Counter((ids[field(v, "net")[0]], *field(v, "layers")) for v in children(tree, "via"))
    for net, buried, laser in (("VDD_CPU_BIG_0V85", 25, 21), ("VDD_LOGIC_0V75", 14, 14)):
        require(counts[net, "In1.Cu", "In6.Cu"] >= buried, net + " buried via count")
        require(counts[net, "In6.Cu", "B.Cu"] >= laser, net + " backside stitch count")


def check_npth_clearance(tree):
    holes = []
    for fp in children(tree, "footprint"):
        fp_x, fp_y = point(fp, "at")
        fp_rot = float((field(fp, "at") + [0])[2])
        ref = next(s_val(p[2]) for p in children(fp, "property") if s_val(p[1]) == "Reference")
        for pad in children(fp, "pad"):
            if s_val(pad[2]) != "np_thru_hole":
                continue
            center = gen.xform_kicad(fp_x, fp_y, fp_rot, *point(pad, "at"))
            pad_rot = float((field(pad, "at") + [0])[2])
            a, b, radius = gen.npth_drill(pad)
            holes.append((ref, gen.xform_kicad(*center, pad_rot, *a), gen.xform_kicad(*center, pad_rot, *b), radius))

    def check(a, b, r, label):
        for ref, c, d, drill_r in holes:
            gap = distance(a, b, c, d) - r - drill_r
            require(gap >= 0.150 - 1e-6, f"{label} at {a} clears {ref} NPTH at {c} by {gap:.4f} mm, minimum 0.150 mm")

    for net, layer, a, b, width in tracks(tree):
        check(a, b, width / 2, f"{net} {layer} track")
    for via in children(tree, "via"):
        xy = point(via, "at")
        check(xy, xy, float(field(via, "size")[0]) / 2, "via")


def connectivity(tree, ids):
    """Graph of same-layer copper contacts. Vias join only their actual span.
    In offline mode zone outlines predict plane contacts pending physical refill.
    """
    cu = gen.CU_LAYER_ORDER
    parent = []
    owners = defaultdict(list)
    buckets = defaultdict(list)
    vias = defaultdict(list)
    items = []
    item_layers = []
    conflicts = set()
    ends = {}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        parent[find(i)] = find(j)

    def add(net, layers, a, b, r, label):
        i = len(parent)
        parent.append(i)
        items.append((net, a, b, r, label))
        item_layers.append(layers)
        if not net.startswith("unconnected-("):
            owners[net].append(i)
        if label == "track":
            ends[i] = {a, b}
        for layer in layers:
            seen = set()
            for x in range(math.floor(min(a[0], b[0]) - r - 0.08), math.floor(max(a[0], b[0]) + r + 0.08) + 1):
                for y in range(math.floor(min(a[1], b[1]) - r - 0.08), math.floor(max(a[1], b[1]) + r + 0.08) + 1):
                    bucket = buckets[layer, x, y]
                    for j in bucket:
                        if j in seen:
                            continue
                        seen.add(j)
                        other, c, d, s, tag = items[j]
                        gap = distance(a, b, c, d) - r - s
                        if net != other:
                            if gap < 0.075 - 1e-6:
                                conflicts.add((layer, net, other, a, c, round(gap, 5)))
                        elif gap <= 1e-6:
                            join(i, j)
                            for k, u, v in ((i, c, d), (j, a, b)):
                                if k in ends:
                                    ends[k] = {t for t in ends[k] if point_distance(t, u, v) > r + s + 1e-6}
                    bucket.append(i)
        return i

    for fp in children(tree, "footprint"):
        fx, fy = point(fp, "at")
        rot = float((field(fp, "at") + [0])[2])
        ref = field(fp, "property")[1]
        for p in children(fp, "pad"):
            if not s_val(p[1]):
                continue
            name = field(p, "net")[1]
            x, y = gen.xform_kicad(fx, fy, rot, *point(p, "at"))
            w, h = point(p, "size")
            angle = math.radians(float((field(p, "at") + [0])[2]) + (90 if h > w else 0))
            dx, dy = abs(w - h) * 0.5 * math.cos(angle), -abs(w - h) * 0.5 * math.sin(angle)
            layers = cu if "*.Cu" in field(p, "layers") else ["F.Cu"]
            idx = add(name, layers, (x - dx, y - dy), (x + dx, y + dy), min(w, h) / 2, "pad " + ref + "." + s_val(p[1]))
            if layers == cu:
                vias[name].append((idx, layers, (x, y)))
    for v in children(tree, "via"):
        net = ids[field(v, "net")[0]]
        a, b = map(cu.index, field(v, "layers"))
        layers = cu[min(a, b) : max(a, b) + 1]
        xy = point(v, "at")
        idx = add(net, layers, xy, xy, float(field(v, "size")[0]) / 2, "via")
        vias[net].append((idx, layers, xy))
    strap = defaultdict(set)
    seen = set()
    for net, layer, a, b, w in tracks(tree):
        key = (layer, *sorted([a, b]))
        require(key not in seen and a != b, "duplicate or zero track " + net)
        seen.add(key)
        add(net, [layer], a, b, w / 2, "track")
        if net == "VDD_CPU_BIG_0V85" and layer == "B.Cu" and w >= 0.50:
            strap[a].add(b)
            strap[b].add(a)
    # An outline can cover both CPU rail islands even when foreign tracks
    # separate their fills. Require a routed connection before joining zones.
    north, shunt = (98.64, 66.16), (91.9, 86.45)
    # The rerouted board has parallel paths through narrow stitches.
    # Require the dedicated half-millimetre strap end to end as well.
    reached, pending = {north}, [north]
    while pending:
        neighbors = strap[pending.pop()] - reached
        reached.update(neighbors)
        pending.extend(neighbors)
    require(shunt in reached, "VDD_CPU_BIG_0V85 missing continuous 0.50 mm B.Cu strap to RS3")
    cpu_bridge = {
        xy: find(i)
        for i, layers, xy in vias["VDD_CPU_BIG_0V85"]
        if "B.Cu" in layers and xy in (north, shunt)
    }
    require(
        cpu_bridge.keys() == {north, shunt} and cpu_bridge[north] == cpu_bridge[shunt],
        "VDD_CPU_BIG_0V85 lacks a routed connection from the U1 north escape to RS3",
    )
    for zone in children(tree, "zone"):
        net, layer = field(zone, "net_name")[0], field(zone, "layer")[0]
        for contour in children(zone, "filled_polygon") or children(zone, "polygon"):
            poly = [(float(a), float(b)) for _, a, b in children(children(contour, "pts")[0], "xy")]
            members = [i for i, ls, xy in vias[net] if layer in ls and gen._point_in_poly(*xy, poly)]
            # A power track may terminate directly in a filled inner
            # plane. Only credit the actual layer and filled contour.
            if net != "GND":
                for i in owners[net]:
                    _, a, b, radius, label = items[i]
                    if layer == "F.Cu" and label.startswith("pad ") and (
                        gen._point_in_poly((a[0]+b[0])/2, (a[1]+b[1])/2, poly)
                        or any(distance(a, b, c, d) < radius for c, d in zip(poly, poly[1:] + poly[:1]))
                    ):
                        members.append(i)
                    if i in ends and item_layers[i] == [layer]:
                        hits = {xy for xy in (a, b) if gen._point_in_poly(*xy, poly)}
                        if hits:
                            members.append(i)
                            ends[i] -= hits
            for i in members[1:]:
                join(i, members[0])
    opens = {}
    for net, indices in owners.items():
        groups = {}
        for i in indices:
            groups.setdefault(find(i), items[i][1:])
        if len(groups) > 1:
            opens[net] = list(groups.values())[:4]
    dangling = [(items[i][0], ps) for i, ps in ends.items() if ps]
    require(
        not (opens or conflicts or dangling),
        f"opens={len(opens)} {str(opens)[:1700]} conflicts={len(conflicts)} {sorted(conflicts)[:8]} dangling={len(dangling)} {dangling[:8]}",
    )


def verify_reports(reports):
    dc = reports["pcb-dc-ir-report.json"]
    require(
        dc["all_pass"] and len(dc["paths"]) == 4 and all(p["pass"] and 0 < p["v_drop_pct"] <= 3 for p in dc["paths"]),
        "DC limit or Kelvin failure",
    )
    for path in dc["paths"]:
        if path["shunt"] in ("RS3", "RS4"):
            number = int(path["shunt"][-1]) - 2
            require(path["leg_pre"]["sources"] == [f"L_BUCK{number}.2"], "regulated shunt source")
    pcb_limits = {p["shunt"]: p["r_pcb_total_mohm"] for p in dc["paths"] if p["shunt"] in ("RS3", "RS4")}
    require(pcb_limits.keys() == {"RS3", "RS4"} and all(0 < r <= 4.50 for r in pcb_limits.values()), "RS3/RS4 PCB resistance")
    hs = reports["hs-timing-report.json"]
    require(
        {x["bus_id"] for x in hs["buses"]}
        == {"dram_lpddr4x_ch0", "dram_lpddr4x_ch1", "disp_dsi0", "cam_csi0", "bb_usb2", "bb_usb3", "usbc_usb3"},
        "missing HS bus",
    )
    print("Maximum DC drop", max(p["v_drop_pct"] for p in dc["paths"]), "%", dc["zone_geometry"])
    print(
        "Peak intra / inter-pair ps",
        [(b["bus_id"], b["max_intra_pair_ps"], b["inter_pair_spread_ps"]) for b in hs["buses"]],
    )
    require(
        hs["all_within_target"] and all(b["max_intra_pair_ps"] <= b["limit_ps"] and b["within_target"]
                                and b["inter_pair_applicable"] == (b["bus_id"] in ("disp_dsi0", "cam_csi0"))
                                and (not b["inter_pair_applicable"] or b["inter_pair_spread_ps"] <= 10)
                                for b in hs["buses"]),
        "HS intra/inter-pair skew limit exceeded",
    )


def check_public_paths(value, field_name=None):
    if isinstance(value, dict):
        for key, item in value.items():
            check_public_paths(key)
            check_public_paths(item, key)
    elif isinstance(value, list):
        for item in value:
            check_public_paths(item)
    elif isinstance(value, str):
        if field_name == "$schema" and value in REPORT_SCHEMAS.values():
            return
        if field_name == "uuid_path" and SHEET_UUID_PATH.fullmatch(value):
            return
        require(not PRIVATE_PATH.search(value), "private path in live output")


def clean_report_summary(erc, drc):
    for kind, report, source in (("erc", erc, PROJECT_NAME + ".kicad_sch"), ("drc", drc, PCB.name)):
        require(report.get("$schema") == REPORT_SCHEMAS[kind], kind + " report schema")
        require(
            report.get("source") == source
            and report.get("kicad_version") == EXPECTED_VERSION
            and report.get("coordinate_units") == "mm"
            and set(report.get("included_severities", [])) == {"error", "warning", "exclusion"}
            and isinstance(report.get("date"), str) and bool(report["date"]),
            kind + " report metadata",
        )
        check_public_paths(report)
    sheets = erc.get("sheets")
    require(
        isinstance(sheets, list)
        and bool(sheets)
        and all(
            isinstance(s, dict) and isinstance(s.get("path"), str)
            and isinstance(s.get("uuid_path"), str) and s.get("violations") == []
            for s in sheets
        ),
        "invalid ERC sheets or ERC violations",
    )
    require(
        all(drc.get(k) == [] for k in ("violations", "unconnected_items", "schematic_parity")),
        "invalid DRC report or DRC/parity violations",
    )
    erc_summary = {"errors": 0, "warnings": 0, "warning_types": {}}
    drc_summary = {**erc_summary, "unconnected_items": 0, "schematic_parity_issues": 0}
    return {"erc_summary": erc_summary, "drc_summary": drc_summary}


def read_live_report(path, source):
    report = read(path)
    raw_source = report.get("source", "")
    require(isinstance(raw_source, str) and re.split(r"[/\\]", raw_source)[-1] == source, "live report source")
    return {**report, "source": source}


def file_identity(path):
    return {"bytes": path.stat().st_size, "sha256": raw_sha256(path)}


def reference_artifacts():
    return {
        row["path"].replace("openphone-v1-phase4a", PROJECT_NAME): row["kind"]
        for row in read(gen.BASE / MANIFEST_NAME)["artifacts"]
    }


def artifact_kind(path):
    require(isinstance(path, str), "invalid fabrication artifact path")
    directory, _, name = path.partition("/")
    prefix = PROJECT_NAME + ("." if directory == "ipc2581" else "-")
    require("/" not in name and "\\" not in name and name.startswith(prefix), "invalid fabrication artifact path")
    suffix = Path(name).suffix
    if directory == "gerbers":
        return "gerber_job" if suffix == ".gbrjob" else "gerber"
    kind = {
        ("cpl", ".csv"): "cpl",
        ("drill", ".gbr"): "drill_map",
        ("drill", ".drl"): "excellon_drill",
        ("ipc2581", ".xml"): "ipc2581",
    }.get((directory, suffix))
    require(kind is not None, "unknown fabrication artifact kind")
    return kind


def parse_cpl(path):
    with path.open(encoding="utf-8", newline="") as file:
        csv_rows = csv.reader(file)
        require(tuple(next(csv_rows, ())) == CPL_HEADER, "unexpected CPL header")
        result = []
        for row in csv_rows:
            require(len(row) == len(CPL_FIELDS), "unexpected CPL row")
            values = [*row[:3], *map(float, row[3:6]), row[6]]
            result.append(dict(zip(CPL_FIELDS, values)))
    return sorted(result, key=lambda row: row["refdes"])


def cpl_position_error(tree, rows):
    origin = point(children(tree, "setup")[0], "aux_axis_origin")
    require(origin == (gen.BOARD_CX, gen.BOARD_CY), "unexpected CPL drill origin")
    placements = {}
    for fp in children(tree, "footprint"):
        if field(fp, "layer") != ["F.Cu"] or any("exclude_from_pos_files" in attr for attr in children(fp, "attr")):
            continue
        ref = next(s_val(p[2]) for p in children(fp, "property") if s_val(p[1]) == "Reference")
        placements[ref] = gen.k2b(*point(fp, "at"))
    refs = [row["refdes"] for row in rows]
    require(bool(refs) and refs == sorted(placements), "CPL reference coverage or order")
    worst = 0.0
    for row in rows:
        require(set(row) == set(CPL_FIELDS) and row["side"] == "top", "invalid CPL row")
        require(all(isinstance(row[k], str) for k in ("val", "package")), "invalid CPL text")
        x, y, angle = (row[key] for key in ("pos_x_mm", "pos_y_mm", "rot_deg"))
        require(all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, angle)), "invalid CPL coordinate")
        expected_x, expected_y = placements[row["refdes"]]
        error = max(abs(x - expected_x), abs(y - expected_y))
        require(error <= 0.01 + 1e-9, f"CPL position drift on {row['refdes']}: {error:.4f} mm > 0.01 mm")
        worst = max(worst, error)
    return round(worst, 6)


def manifest_metadata():
    return {
        "schema_version": "0.1.0",
        "project": PROJECT_NAME,
        "revision": "rev-b",
        "stackup": "8L 1+N+1 HDI (150 x 100 x 1.60 mm)",
        "u1_pinout_disclosure": "CLOSED_1253_OF_1253_WITH_4_DRAM_ODT_CA_QUARANTINED",
        "kicad_cli_version": EXPECTED_VERSION,
    }


def check_image_digest(image):
    require(
        isinstance(image, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}", image),
        "KiCad image digest",
    )


def verify_fab_manifest(work, tree, erc, drc, manifest):
    expected = {
        **manifest_metadata(),
        **clean_report_summary(erc, drc),
        "source_files": {name: file_identity(work / name) for name in SOURCE_NAMES},
    }
    rows = manifest.get("cpl_rows")
    require(isinstance(rows, list), "missing CPL rows")
    expected.update(cpl_rows=rows, cpl_placements=len(rows), cpl_max_position_error_mm=cpl_position_error(tree, rows))
    image = manifest.get("kicad_image_digest")
    check_image_digest(image)
    artifacts = manifest.get("artifacts")
    require(isinstance(artifacts, list), "missing fabrication artifacts")
    kinds = {}
    for artifact in artifacts:
        require(set(artifact) == {"path", "kind", "bytes", "sha256", "canonical_sha256"}, "invalid artifact fields")
        path = artifact["path"]
        kind = artifact_kind(path)
        require(path not in kinds and kind == artifact["kind"], "duplicate artifact or kind mismatch")
        require(type(artifact["bytes"]) is int and artifact["bytes"] > 0, "empty artifact")
        require(all(HEX64_RE.fullmatch(artifact[k]) for k in ("sha256", "canonical_sha256")), "invalid artifact SHA-256")
        kinds[path] = kind
    require(list(kinds) == sorted(kinds), "unsorted fabrication artifacts")
    require(reference_artifacts().items() <= kinds.items(), "missing expected fabrication artifacts")
    expected.update(kicad_image_digest=image, artifacts=artifacts, artifact_counts=dict(Counter(kinds.values())))
    require(manifest == expected, "fabrication manifest metadata, counts, or source hashes differ")
    check_public_paths(manifest)


def build_fab_manifest(work, export, image, erc, drc):
    summaries = clean_report_summary(erc, drc)
    tree = parse_sexpr((work / PCB.name).read_text())
    rows = parse_cpl(export / CPL_NAME)
    artifacts = []
    for path in sorted(export.rglob("*"), key=lambda p: p.relative_to(export).as_posix()):
        relative = path.relative_to(export).as_posix()
        if path.is_file() and relative not in (*DIAGNOSTIC_NAMES, "fp-sha-check.json"):
            artifacts.append(
                {
                    "path": relative,
                    "kind": artifact_kind(relative),
                    **file_identity(path),
                    "canonical_sha256": canonical_sha256(path),
                }
            )
    manifest = {
        **manifest_metadata(),
        "kicad_image_digest": image,
        "source_files": {name: file_identity(work / name) for name in SOURCE_NAMES},
        **summaries,
        "cpl_placements": len(rows),
        "cpl_max_position_error_mm": cpl_position_error(tree, rows),
        "artifact_counts": dict(Counter(a["kind"] for a in artifacts)),
        "artifacts": artifacts,
        "cpl_rows": rows,
    }
    verify_fab_manifest(work, tree, erc, drc, manifest)
    return manifest


def offline():
    tracked = subprocess.check_output(["git", "ls-files", "--", str(ROOT / "out")], cwd=REPO_ROOT)
    require(not tracked, "tracked output files")
    require((ROOT / "fp-lib-table").read_bytes() == (gen.BASE / "fp-lib-table").read_bytes(), "footprint library table")
    components = gen.build_design(ROOT)
    require(read(ROOT / "netlist-revb.json") == {"project": PROJECT_NAME, "components": components}, "netlist drift")
    files, uuids = gen.project_files(components)
    for name, expected in files.items():
        require((ROOT / name).read_text() == expected, name + " differs from resolved netlist")
    pcb = PCB.read_text()
    tree = parse_sexpr(pcb)
    ids = parity(tree, components)
    for c in components:
        block, _ = gen.embed_footprint(c, uuids[c["refdes"]], {n: int(i) for i, n in ids.items()}, ROOT)
        require(block in pcb, c["refdes"] + " footprint placement, pin, or pad geometry drift")
    require(len(children(tree, "zone")) == 42, "zone count")
    layers = [s_val(n[1]) for n in children(tree, "layers")[0][1:] if isinstance(n, list)]
    require(tuple(layers[:8]) == gen.CU_LAYER_ORDER, "8L stack")
    require(
        {"J13", "J14", "U4"} <= {s_val(t[1]) for t in children(tree, "gr_text") if field(t, "layer")[0] == "F.SilkS"},
        "reference silk",
    )
    check_core_planes(tree, ids)
    escapes = check_shield(tree)
    check_npth_clearance(tree)
    connectivity(tree, ids)
    result = gen.reports(pcb)
    for name, report in result.items():
        require(read(ROOT / name) == report, name + " differs from PCB")
    verify_reports(result)
    live_files = (*DIAGNOSTIC_NAMES, MANIFEST_NAME)
    if any((ROOT / name).exists() for name in live_files):
        require(all((ROOT / name).is_file() for name in live_files), "incomplete live fabrication report set")
        erc, drc, manifest = (read(ROOT / name) for name in live_files)
        verify_fab_manifest(ROOT, tree, erc, drc, manifest)
    print("FU-018 In1 escape totals mm", {k: round(v, 3) for k, v in escapes.items()})

    def count(tag):
        return len(children(tree, tag))

    print(
        f"Offline parity {len(components)} components, {sum(len(c['pins']) for c in components)} pins, "
        f"{sum(bool(n) and not n.startswith('unconnected-(') for n in ids.values())} active nets, "
        f"{count('via')} vias, {count('segment')} segments, {count('zone')} zones. No predicted opens, dangling tracks or track conflicts."
    )
    return components, tree


def self_test(components, tree):
    # A 0.02 mm void crosses a 0.50 mm edge between 34% and 38%.
    # KiCad encodes holes with a doubled bridge from the outside contour.
    poly = [
        (0, 0),
        (1, 0),
        (1, 0.5),
        (0, 0.5),
        (0, 0),
        (0.42, 0.22),
        (0.42, 0.28),
        (0.44, 0.28),
        (0.44, 0.22),
        (0.42, 0.22),
        (0, 0),
    ]
    for contour in [poly, [(y, x) for x, y in poly]]:
        cells, edges, *_ = gen.build_zone_fd_mesh(contour, [])
        require(len(cells) == 2 and not edges, "FU-017 mesh crossed a void")
    require(all(gen._point_in_poly(0.25 + 0.5 * t, 0.25, poly) for t in (0.25, 0.50, 0.75)), "void fixture placement")
    require(len(gen.build_zone_fd_mesh(poly[:4], [])[1]) == 1, "FU-017 solid copper disconnected")
    count = 0

    def rejects(fn, *args):
        nonlocal count
        try:
            fn(*args)
        except ValueError:
            count += 1
            return
        raise ValueError(f"negative mutation {count + 1} escaped")

    for changes in ({"44":"PMIC_FB5","47":"VSYS_NVDC"}, {"49":""}, {"44":""},
                    {"42":"U5_SW7","43":""}, {"4":"","32":""}):
        mutated = copy.deepcopy(components)
        for pin in next(c for c in mutated if c["refdes"] == "U5")["pins"]:
            if pin["pad_num"] in changes:
                pin["net"] = changes[pin["pad_num"]]
                pin["no_connect"] = not pin["net"]
        rejects(check_design, mutated)
    mutated = copy.deepcopy(components)
    next(c for c in mutated if c["refdes"] == "C26")["value"] = "100nF"
    rejects(check_design, mutated)
    for contact in (
        "U1.AM2 U1.H1 U1.B7 U1.A33 U1.AC39 U1.W41 U1.AW15 U3.54 D6.1 D6.2 U9.15 U9.17 "
        "U54.3 U47.2 U10.6 U4.41 U24.3 U21.G2 U21.T2 U22.G2 U22.T2"
    ).split():
        r, k = contact.split(".")
        mutated = copy.deepcopy(components)
        pin = next(p for c in mutated if c["refdes"] == r for p in c["pins"] if p["pad_num"] == k)
        pin["net"] = "1V8_AON" if pin["net"] == "GND" else "GND"
        rejects(check_design, mutated)
    for r in "L_BB R_COMP_U9 C_COMP_U9 C_HF_U9 R_BOOT_UP R_BOOT_DN Q_U51_DIS R_PCM_DOUT C_U51_NR R_BB_SS_RX_N".split():
        mutated = copy.deepcopy(components)
        c = next(x for x in mutated if x["refdes"] == r)
        c["dnp"] = not c["dnp"]
        rejects(check_design, mutated)
    target = next(n for n in children(tree, "net") if s_val(n[2]) == "AP_GNSS_UART_TX")
    seg = next(s for s in children(tree, "segment") if field(s, "net")[0] == s_val(target[1]))
    layer = children(seg, "layer")[0]
    original = layer[1]
    layer[1] = "F.Cu"
    rejects(check_shield, tree)
    layer[1] = original
    # Break the long GNSS run, then assign its copper to a different net.
    ids = {s_val(n[1]): s_val(n[2]) for n in children(tree, "net")}
    run = max(
        (s for s in children(tree, "segment") if ids[field(s, "net")[0]] == "AP_GNSS_UART_TX"),
        key=lambda s: math.dist(point(s, "start"), point(s, "end")),
    )
    rejects(connectivity, [s for s in tree if s is not run], ids)
    owner = children(run, "net")[0]
    before = owner[1]
    owner[1] = next(n[1] for n in children(tree, "net") if s_val(n[2]) == "GND")
    rejects(connectivity, tree, ids)
    owner[1] = before
    cpu_strap = next(
        s
        for s in children(tree, "segment")
        if ids[field(s, "net")[0]] == "VDD_CPU_BIG_0V85"
        and field(s, "layer")[0] == "B.Cu"
        and (98.64, 66.16) in (point(s, "start"), point(s, "end"))
    )
    rejects(connectivity, [s for s in tree if s is not cpu_strap], ids)
    narrow = copy.deepcopy(cpu_strap)
    children(narrow, "width")[0][1] = "0.20"
    rejects(connectivity, [narrow if s is cpu_strap else s for s in tree], ids)
    for layer in ("In5.Cu", "B.Cu"):
        trench = [
            "segment",
            ["start", "76", "68"],
            ["end", "112", "68"],
            ["width", "0.08"],
            ["layer", layer],
            ["net", next(i for i, net in ids.items() if net == "EMMC_DAT7")],
        ]
        rejects(check_core_planes, [*tree, trench], ids)
    for net in ("VDD_CPU_BIG_0V85", "VDD_LOGIC_0V75"):
        for span in (["In1.Cu", "In6.Cu"], ["In6.Cu", "B.Cu"]):
            without_stitches = [
                node
                for node in tree
                if not (
                    isinstance(node, list)
                    and node[0] == "via"
                    and ids[field(node, "net")[0]] == net
                    and field(node, "layers") == span
                )
            ]
            rejects(check_core_planes, without_stitches, ids)
    # Reinsert the baseline U4 clearance failure on an inner copper layer.
    hole_segment = [
        "segment",
        ["start", "54.2", "39.8"],
        ["end", "54.6", "39.8"],
        ["width", "0.08"],
        ["layer", "In2.Cu"],
        ["net", next(nid for nid, net in ids.items() if net == "KILL_SW_WIFI")],
    ]
    rejects(check_npth_clearance, [*tree, hole_segment])
    hole_via = ["via", ["at", "53.8", "41.0"], ["size", "0.2"], ["layers", "In6.Cu", "B.Cu"]]
    rejects(check_npth_clearance, [*tree, hole_via])
    self_test_fab_manifest(rejects)
    print(
        f"FU-017 horizontal + vertical off-center holes excluded, solid control connected. {count}/{count} negative mutations rejected."
    )


def self_test_fab_manifest(rejects):
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        export = work / "export"
        for path in reference_artifacts():
            artifact = export / path
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("CreationDate,2026-12-22T03:01:16+0000*\n")
        for name in SOURCE_NAMES:
            (work / name).write_text("synthetic source\n")
        (work / PCB.name).write_text(
            '(kicad_pcb (setup (aux_axis_origin 100 75))'
            ' (footprint "Test:Part" (layer "F.Cu") (at 81.5 36) (property "Reference" "U1"))'
            ' (footprint "Test:Part" (layer "F.Cu") (at 62 102.5) (property "Reference" "C1")))'
        )
        reports = []
        for name, source in zip(DIAGNOSTIC_NAMES, (PROJECT_NAME + ".kicad_sch", PCB.name)):
            gen.dump(export / name, {**read(gen.BASE / name), "source": "/work/" + source})
            reports.append(read_live_report(export / name, source))
        erc, drc = reports
        gen.dump(export / "fp-sha-check.json", {"checked": 40, "mismatches": []})
        cpl = export / CPL_NAME
        placements = 'Ref,Val,Package,PosX,PosY,Rot,Side\nU1,Test,Part,-18.49,39.0,90,top\nC1,Test,Part,-38,-27.5,0,top\n'
        cpl.write_text(placements)
        image = "example/kicad@sha256:" + "a" * 64
        manifest = build_fab_manifest(work, export, image, erc, drc)
        require(manifest["cpl_max_position_error_mm"] == 0.01 and manifest["cpl_placements"] == 2, "CPL boundary fixture")
        require(erc["source"] == PROJECT_NAME + ".kicad_sch" and drc["source"] == PCB.name, "sanitized report sources")
        require(manifest["artifact_counts"] == read(gen.BASE / MANIFEST_NAME)["artifact_counts"], "artifact kinds")
        require(any(row["sha256"] != row["canonical_sha256"] for row in manifest["artifacts"]), "timestamps canonicalized")
        cpl.write_text(placements.replace("-18.49", "-18.489"))
        rejects(build_fab_manifest, work, export, image, erc, drc)
        tree = parse_sexpr((work / PCB.name).read_text())
        rejects(verify_fab_manifest, work, tree, erc, {**drc, "source": "/work/" + PCB.name}, manifest)
        rejects(verify_fab_manifest, work, tree, {**erc, "other_path": "/private/tmp/project"}, drc, manifest)
        rejects(verify_fab_manifest, work, tree, erc, {**drc, "violations": [{"severity": "warning"}]}, manifest)
        (work / SOURCE_NAMES[0]).write_text("changed source\n")
        rejects(verify_fab_manifest, work, tree, erc, drc, manifest)


def remote():
    image = os.environ.get("CG_KICAD_IMAGE") or read(REPO_ROOT / "solvers" / "KICAD_IMAGE_LOCK.json")["repo_digest"]
    check_image_digest(image)
    require(
        subprocess.check_output([RUNNER_SH, "--image", image, "--version"], text=True).strip() == EXPECTED_VERSION,
        "KiCad version",
    )
    # Stage only the project, never transfer ignored local outputs.
    with tempfile.TemporaryDirectory() as td:
        work = Path(td) / "project"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("out", "*.kicad_prl", "*.lck", "*-backups"))
        pcb = work / PCB.name
        if "(filled_polygon " in pcb.read_text():
            # Refill the supplied board without discarding offline layout edits.
            text = pcb.read_text()
            text = re.sub(r"(?ms)^\t\t\(filled_polygon .*?^\t\t\)\n", "", text)
            pcb.write_text(text.replace("(fill yes (thermal_gap", "(fill (thermal_gap"))
        gen.fill_zones_remote(work, work, image=image)
        out = ROOT / "out"
        out.mkdir(exist_ok=True)
        export = Path(tempfile.mkdtemp(dir=out, prefix="live-"))
        print("KiCad diagnostics and exports", export.name)
        remote_sh = """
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
kicad-cli sch erc --format json --severity-all --output /work/out/erc-report.json /work/openphone-v1-phase4a-revb.kicad_sch
kicad-cli pcb drc --format json --severity-all --all-track-errors --schematic-parity --output /work/out/drc-report.json /work/openphone-v1-phase4a-revb.kicad_pcb
kicad-cli pcb export gerbers \
  --layers "F.Cu,In1.Cu,In2.Cu,In3.Cu,In4.Cu,In5.Cu,In6.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.SilkS,B.SilkS,Edge.Cuts" \
  --output /work/out/gerbers/ /work/openphone-v1-phase4a-revb.kicad_pcb
kicad-cli pcb export drill \
  --format excellon --drill-origin absolute --excellon-units mm \
  --excellon-separate-th --generate-map --map-format gerberx2 \
  --output /work/out/drill/ /work/openphone-v1-phase4a-revb.kicad_pcb
kicad-cli pcb export ipc2581 \
  --output /work/out/ipc2581/openphone-v1-phase4a-revb.xml /work/openphone-v1-phase4a-revb.kicad_pcb
kicad-cli pcb export pos \
  --format csv --units mm --side front --use-drill-file-origin \
  --output /work/out/cpl/openphone-v1-phase4a-revb-cpl.csv /work/openphone-v1-phase4a-revb.kicad_pcb
"""
        subprocess.run(
            [
                RUNNER_SH,
                "--image",
                image,
                "--workdir",
                work,
                "--pull-dir",
                export,
                "--pull-subpath",
                "out",
                "--",
                "bash",
                "-c",
                remote_sh,
            ],
            check=True,
        )
        erc = read_live_report(export / DIAGNOSTIC_NAMES[0], PROJECT_NAME + ".kicad_sch")
        drc = read_live_report(export / DIAGNOSTIC_NAMES[1], PCB.name)
        clean_report_summary(erc, drc)
        checked = read(export / "fp-sha-check.json")
        expected_count = len(read(work / "footprint-provenance.json")["official_footprints"])
        require(checked == {"checked": expected_count, "mismatches": []}, "official footprint mismatch")
        gen.update_reports(work)
        engineering_reports = ("hs-timing-report.json", "pcb-dc-ir-report.json")
        verify_reports({name: read(work / name) for name in engineering_reports})
        manifest = build_fab_manifest(work, export, image, erc, drc)
        for name, document in zip((*DIAGNOSTIC_NAMES, MANIFEST_NAME), (erc, drc, manifest)):
            gen.dump(work / name, document)
        for name in (PCB.name, *engineering_reports, *DIAGNOSTIC_NAMES, MANIFEST_NAME):
            shutil.copyfile(work / name, ROOT / name)
        print("KiCad 9.0.9 ERC/DRC and schematic parity clean, exports verified")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--remote", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.remote:
        remote()
    components, tree = offline()
    if args.self_test:
        self_test(components, tree)


if __name__ == "__main__":
    main()
