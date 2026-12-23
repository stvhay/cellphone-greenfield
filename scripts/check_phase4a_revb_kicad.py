#!/usr/bin/env python3
"""Offline Rev B parity, copper connectivity, timing and DC checks. Explicit live mode only."""

from __future__ import annotations

import argparse
import copy
import math
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import generate_phase4a_revb_kicad as gen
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
        "": "U1.AM2 U1.H1 U1.B7 U1.A33 U1.AC39 U1.W41 U4.41 U4.43 U4.47 U4.49",
        "GND": "U9.17 R_PD2_PD.2 Q_U51_DIS.2 R_BOOT_DN.2 U47.9",
        "1V8_AON": "D6.1 R_U51_EN_PU.1 R_BOOT_UP.1 U51.1 U51.2",
        "VDD_USB3_PHY_0V85": "D6.2 U1.J36 FB_J36.2 R_U51_FB_UP.1",
        "SARADC_IN0_BOOT": "U1.AW15 R_BOOT_UP.2 R_BOOT_DN.1 TP_BOOT_MASKROM.1",
        "U51_DISABLE": "U3.54 R_PD2_PD.1 Q_U51_DIS.1",
        "U51_EN": "U51.3 Q_U51_DIS.3 R_U51_EN_PU.2",
        "U9_COMP": "U9.15 R_COMP_U9.1 C_HF_U9.1",
        "COMP_RC": "R_COMP_U9.2 C_COMP_U9.1",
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
    seen = set()
    for net, layer, a, b, w in tracks(tree):
        key = (layer, *sorted([a, b]))
        require(key not in seen and a != b, "duplicate or zero track " + net)
        seen.add(key)
        add(net, [layer], a, b, w / 2, "track")
    for zone in children(tree, "zone"):
        net, layer = field(zone, "net_name")[0], field(zone, "layer")[0]
        for contour in children(zone, "filled_polygon") or children(zone, "polygon"):
            poly = [(float(a), float(b)) for _, a, b in children(children(contour, "pts")[0], "xy")]
            members = [i for i, ls, xy in vias[net] if layer in ls and gen._point_in_poly(*xy, poly)]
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
    if not hs["all_within_target"]:
        print("OPEN: HS targets exceeded. Timing report is characterization only.")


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
    require(len(children(tree, "zone")) == 17, "zone count")
    layers = [s_val(n[1]) for n in children(tree, "layers")[0][1:] if isinstance(n, list)]
    require(tuple(layers[:8]) == gen.CU_LAYER_ORDER, "8L stack")
    require(
        {"J13", "J14", "U4"} <= {s_val(t[1]) for t in children(tree, "gr_text") if field(t, "layer")[0] == "F.SilkS"},
        "reference silk",
    )
    escapes = check_shield(tree)
    connectivity(tree, ids)
    result = gen.reports(pcb)
    for name, report in result.items():
        require(read(ROOT / name) == report, name + " differs from PCB")
    verify_reports(result)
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
    print(
        f"FU-017 horizontal + vertical off-center holes excluded, solid control connected. {count}/{count} negative mutations rejected."
    )


def remote():
    require(subprocess.check_output([RUNNER_SH, "--version"], text=True).strip() == EXPECTED_VERSION, "KiCad version")
    # Stage only the project, never transfer ignored local outputs.
    with tempfile.TemporaryDirectory() as td:
        work = Path(td) / "project"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("out", "*.kicad_prl", "*.lck", "*-backups"))
        pcb = work / PCB.name
        if "(filled_polygon " in pcb.read_text():
            # Refill the supplied board without discarding offline layout edits.
            text = pcb.read_text()
            import re

            text = re.sub(r"(?ms)^\t\t\(filled_polygon .*?^\t\t\)\n", "", text)
            pcb.write_text(text.replace("(fill yes (thermal_gap", "(fill (thermal_gap"))
        gen.fill_zones_remote(work, work)
        out = ROOT / "out"
        out.mkdir(exist_ok=True)
        export = Path(tempfile.mkdtemp(dir=out, prefix="live-"))
        print("KiCad diagnostics and exports", export)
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
        erc, drc = [read(export / f"{tool}-report.json") for tool in ("erc", "drc")]
        require(erc["kicad_version"] == drc["kicad_version"] == EXPECTED_VERSION, "report version")
        require(erc["sheets"] and not any(sheet["violations"] for sheet in erc["sheets"]), "ERC violations")
        require(
            not any(drc[k] for k in ("violations", "unconnected_items", "schematic_parity")), "DRC or parity errors"
        )
        require(not read(export / "fp-sha-check.json")["mismatches"], "official footprint mismatch")
        # Same stack, hole spans, plot layers and pinned exporter as the reference release.
        for artifact in read(gen.BASE / "fab-export-manifest.json")["artifacts"]:
            path = export / artifact["path"].replace("openphone-v1-phase4a", PROJECT_NAME)
            require(path.is_file() and path.stat().st_size > 0, "missing or empty " + path.name)
        gen.update_reports(work)
        verify_reports({name: read(work / name) for name in ("hs-timing-report.json", "pcb-dc-ir-report.json")})
        for name in [PCB.name, "hs-timing-report.json", "pcb-dc-ir-report.json"]:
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
