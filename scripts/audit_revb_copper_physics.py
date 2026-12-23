#!/usr/bin/env python3
"""Screen the filled Rev B PCB independently of the router and its reports.

Run with uv run --frozen python. Distances are mm, resistances mOhm. Each
connected filled polygon is one ideal node. This deliberately optimistic
screen cannot certify plane spreading, thermal rise, impedance or EMI.
"""

from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra, laplacian, maximum_flow
from scipy.sparse.linalg import splu
from scipy.spatial import cKDTree

BASE = Path(__file__).resolve().parents[1] / "designs/phase4a-carrier"
PCB = BASE / "kicad-revb/openphone-v1-phase4a-revb.kicad_pcb"
NETLIST = PCB.with_name("netlist-revb.json")
INTENT = BASE / "rev-b-release/electrical-intent.json"
LAYERS = ("F.Cu", *(f"In{i}.Cu" for i in range(1, 7)), "B.Cu")
DIELECTRIC = (0.065, 0.175, 0.215, 0.380, 0.215, 0.175, 0.065)
Z = np.cumsum([0.0, *(h + 0.035 for h in DIELECTRIC)])
SHEET = 1.72e-8 / 35e-6 * 1000
EPS = 1e-7
BUCKS = {
    1: ((50, 51), "VDD_CPU_BIG_0V85_PRE", 3.0),
    2: ((35, 36), "VDD_LOGIC_0V75_PRE", 2.6),
    4: ((23,), "VDD_3V3_IO", 0.760),
    5: ((45,), "VDD_CAM_2V8_PRE", 0.354),
    6: ((29,), "VDD_DDR_VDDQ_0V6", 0.600),
    8: ((6,), "1V8_AON", 1.081),
    9: ((68,), "VDD_DDR_VDD2_1V1", 1.350),
}
VCC = {1:(52,53), 2:(33,34), 4:(22,), 5:(44,), 6:(28,), 8:(7,), 9:(1,)}
VOUT = {1:49, 2:37, 4:24, 5:46, 6:30, 8:5, 9:67}
FB = {5:47, 6:31, 9:66}
VBUS = dict(
    rail_id="VBUS_USB_C",
    source_ref="usb.conn.J1",
    sinks=["power.charger.U6", "usb.pd.U7"],
    v_nom_v=5.0,
    i_rated_ma=3000.0,
    load_ma_steady=1500.0,
    load_ma_burst=2500.0,
    max_ir_drop_pct=3.0,
)
Point = tuple[float, float]


def parse(text):
    """KiCad S-expressions. Collapse long coordinate lists before tokenization."""
    polygons = []

    def packed(match):
        body = match[1].replace("(xy", " ").replace(")", " ")
        polygons.append(np.fromstring(body, sep=" ").reshape(-1, 2))
        return f"(points_array {len(polygons) - 1})"

    text = re.sub(r"\(pts\s*((?:\(xy\s+[^()]+\)\s*)+)\)", packed, text)
    stack = [[]]
    for token in re.findall(r'"(?:[^"\\]|\\.)*"|[()]|[^()"\s]+', text):
        if token == "(":
            stack.append([])
        elif token == ")":
            item = stack.pop()
            stack[-1].append(item)
        else:
            stack[-1].append(token[1:-1] if token.startswith('"') else token)
    if len(stack) != 1 or len(stack[0]) != 1 or stack[0][0][0] != "kicad_pcb":
        raise ValueError("expected one balanced KiCad PCB")
    return stack[0][0], polygons


def children(node, tag):
    return (x for x in node if isinstance(x, list) and x and x[0] == tag)


def values(node, tag):
    return next(children(node, tag), [])[1:]


def point(node, tag):
    x, y = values(node, tag)[:2]
    return float(x), float(y)


def transform(origin, rotation, xy):
    a = math.radians(rotation)
    c, s = math.cos(a), math.sin(a)
    return (round(origin[0] + xy[0] * c + xy[1] * s, 7), round(origin[1] + xy[1] * c - xy[0] * s, 7))


@dataclass(frozen=True)
class Pad:
    name: str
    net: str
    xy: Point
    size: Point
    shape: str
    layers: tuple
    angle: float = 0.0
    drill: float = 0.0
    ratio: float = 0.0

    def touches(self, xy, radius):
        x, y = transform((0, 0), -self.angle, (xy[0] - self.xy[0], xy[1] - self.xy[1]))
        w, h = self.size
        corner = min(w, h) * (0.5 if self.shape in ("circle", "oval") else self.ratio)
        return (
            math.hypot(max(0, abs(x) - w / 2 + corner), max(0, abs(y) - h / 2 + corner)) <= corner + radius + EPS
        )


@dataclass(frozen=True)
class Trace:
    a: Point
    b: Point
    width: float
    layer: int

    @property
    def length(self):
        return math.dist(self.a, self.b)


@dataclass(frozen=True)
class Via:
    xy: Point
    size: float
    drill: float
    lo: int
    hi: int
    micro: bool = False


@dataclass
class Polygon:
    layer: int
    xy: np.ndarray

    @cached_property
    def edges(self):
        a, b = self.xy, np.roll(self.xy, -1, axis=0)
        return a[:, 0], a[:, 1], b[:, 0], b[:, 1]

    def distance(self, xy):
        """Minimum distance to filled copper, including hole contours and via tangency."""
        x, y = xy
        a, b, c, d = self.edges
        crossing = (b > y) != (d > y)
        xx = a[crossing] + (y - b[crossing]) * (c[crossing] - a[crossing]) / (d[crossing] - b[crossing])
        if np.count_nonzero(xx > x) % 2:
            return 0.0
        dx, dy = c - a, d - b
        t = np.clip(((x - a) * dx + (y - b) * dy) / np.maximum(dx * dx + dy * dy, 1e-30), 0, 1)
        return float(np.sqrt(np.min((a + t * dx - x) ** 2 + (b + t * dy - y) ** 2)))


@dataclass
class Copper:
    pads: list[Pad] = field(default_factory=list)
    traces: list[Trace] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    fills: list[Polygon] = field(default_factory=list)

    @property
    def length(self):
        return sum(t.length for t in self.traces)

    def pins(self, ref):
        return list(dict.fromkeys(p.name for p in self.pads if p.name.split(".")[0] == ref))


class Board:
    def __init__(self, text):
        tree, polygons = parse(text)
        self.nets = defaultdict(Copper)
        self.pads = {}
        self.parts = {}
        self.courtyards = {}
        self.land_shapes = defaultdict(dict)
        self.graphs = {}
        self.errors = []
        self.results = {}
        self.sha = hashlib.sha256(text.encode()).hexdigest()
        ids = {n[1]: n[2] for n in children(tree, "net")}
        if next(children(tree, "arc"), None):
            raise ValueError("copper arcs require arc extraction")
        stack = values(values(tree, "setup"), "stackup")
        layers = list(children(stack, "layer"))
        cu = [(x[1], float(values(x, "thickness")[0])) for x in layers if x[1] in LAYERS]
        die = [float(values(x, "thickness")[0]) for x in layers if x[1].startswith("dielectric")]
        self.check(
            cu == [(layer, 0.035) for layer in LAYERS] and tuple(die) == DIELECTRIC
            and tuple(float(values(x, "epsilon_r")[0]) for x in layers if x[1].startswith("dielectric")) == ER,
            "stack",
            "unexpected thickness or layer order",
        )
        for fp in children(tree, "footprint"):
            ref = next(p[2] for p in children(fp, "property") if p[1] == "Reference")
            self.parts[ref] = (next(p[2] for p in children(fp,"property") if p[1] == "Value"),
                               "dnp" in values(fp, "attr"))
            origin = point(fp, "at")
            rot = float((values(fp, "at") + [0])[2])
            for rect in children(fp, "fp_rect"):
                if values(rect, "layer")[0].endswith(".CrtYd"):
                    a, b = point(rect, "start"), point(rect, "end")
                    center = transform(origin, rot, tuple((x + y) / 2 for x, y in zip(a, b)))
                    self.courtyards[ref] = rectangle(center, tuple(abs(x - y) for x, y in zip(a, b)), rot)
            for item in children(fp, "pad"):
                if not values(item, "net"):
                    continue
                net = ids[values(item, "net")[0]]
                names = values(item, "layers")
                span = tuple(i for i, layer in enumerate(LAYERS) if layer in names or "*.Cu" in names)
                if not span:
                    continue
                xy = transform(origin, rot, point(item, "at"))
                drill = (values(item, "drill") or [0])[0]
                pad = Pad(
                    ref + "." + item[1],
                    net,
                    xy,
                    point(item, "size"),
                    item[3],
                    span,
                    float((values(item, "at") + [0])[2]),
                    float(drill) if drill != "oval" else 0.0,
                    float((values(item, "roundrect_rratio") or [0])[0]),
                )
                self.nets[net].pads.append(pad)
                self.pads.setdefault(pad.name, pad)
                if ref in ("J10", "J11") and item[1] == "1":
                    for layer in span:
                        self.land_shapes[ref][layer] = (pad.shape, *pad.size)
                    for spec in children(values(item, "padstack"), "layer"):
                        if spec[1] in LAYERS and values(spec, "size"):
                            self.land_shapes[ref][LAYERS.index(spec[1])] = (
                                (values(spec, "shape") or [item[3]])[0],
                                *point(spec, "size"),
                            )
                    if values(item, "remove_unused_layers") == ["yes"]:
                        for layer in range(1, 7):
                            self.land_shapes[ref].pop(layer, None)
        for item in children(tree, "segment"):
            self.nets[ids[values(item, "net")[0]]].traces.append(
                Trace(
                    point(item, "start"),
                    point(item, "end"),
                    float(values(item, "width")[0]),
                    LAYERS.index(values(item, "layer")[0]),
                )
            )
        for item in children(tree, "via"):
            lo, hi = sorted(map(LAYERS.index, values(item, "layers")))
            self.nets[ids[values(item, "net")[0]]].vias.append(
                Via(
                    point(item, "at"),
                    float(values(item, "size")[0]),
                    float(values(item, "drill")[0]),
                    lo,
                    hi,
                    item[1] == "micro",
                )
            )
        for zone in children(tree, "zone"):
            if not values(zone, "net"):
                continue
            net = ids[values(zone, "net")[0]]
            for fill in children(zone, "filled_polygon"):
                xy = polygons[int(values(fill, "points_array")[0])]
                self.nets[net].fills.append(Polygon(LAYERS.index(values(fill, "layer")[0]), xy))
        self.check({p.layer for p in self.nets["GND"].fills} >= {1, 6}, "stack", "missing GND fills")

    def check(self, ok, code, detail):
        if not ok:
            self.errors.append(f"{code} {detail}")

    def graph(self, net):
        if net not in self.graphs:
            self.graphs[net] = Network(self.nets[net])
        return self.graphs[net]

    def measure(self, net, sources, sinks, code="M2C-2", loads=None):
        try:
            return self.graph(net).solve(sources, sinks, loads)
        except ValueError as exc:
            self.check(False, code, f"{net} {exc}")
            return None


def ampacity(area, inner):
    """IPC-2221 screening curve, area in square mm converted to square mil."""
    return (0.024 if inner else 0.048) * 20**0.44 * (area / 0.0254**2) ** 0.725


class Network:
    """Union ideal contacts, split traces at taps, then solve the grounded Laplacian."""

    def __init__(self, copper):
        parent, nodes, edges = {}, defaultdict(dict), []

        def find(k):
            parent.setdefault(k, k)
            while k != parent[k]:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        def join(a, b):
            parent[find(a)] = find(b)

        def contact(layer, xy, radius):
            locations = nodes[layer]
            locations[xy] = max(locations.get(xy, 0.0), radius)
            return layer, xy

        for via in copper.vias:
            area = math.pi * via.drill * (0.020 if via.micro else 0.025)
            previous = contact(via.lo, via.xy, via.size / 2)
            for i in range(via.lo + 1, via.hi + 1):
                b = contact(i, via.xy, via.size / 2)
                edges.append(
                    (
                        previous,
                        b,
                        0.0172 * (Z[i] - Z[i - 1]) / area,
                        ampacity(area, True),
                        f"via {via.drill:g} mm {via.xy} {LAYERS[i - 1]}-{LAYERS[i]}",
                    )
                )
                previous = b
        for pad in copper.pads:
            for layer in pad.layers:
                join(pad.name, contact(layer, pad.xy, 0))
        by_layer = defaultdict(list)
        for t in copper.traces:
            by_layer[t.layer].append(t)
            for xy in (t.a, t.b):
                contact(t.layer, xy, t.width / 2)
        for layer, locations in nodes.items():
            pts = list(locations)
            radii = list(locations.values())
            tree = cKDTree(pts)
            rmax = max(radii)
            for p in copper.pads:
                if layer in p.layers:
                    for i in tree.query_ball_point(p.xy, math.hypot(*p.size) / 2 + rmax + EPS):
                        if p.touches(pts[i], radii[i]):
                            join(p.name, (layer, pts[i]))
            for via in copper.vias:
                if via.lo <= layer <= via.hi:
                    for i in tree.query_ball_point(via.xy, via.size / 2 + rmax + EPS):
                        if math.dist(pts[i], via.xy) <= via.size / 2 + radii[i] + EPS:
                            join((layer, via.xy), (layer, pts[i]))
            for j, poly in enumerate(copper.fills):
                if poly.layer != layer:
                    continue
                for xy, r in locations.items():
                    if poly.distance(xy) <= r + EPS:
                        join(("fill", j), (layer, xy))
            for t in by_layer[layer]:
                x, y = t.a
                dx, dy = t.b[0] - x, t.b[1] - y
                length = t.length
                if not length:
                    continue
                dx, dy = dx / length, dy / length
                cuts = [(0.0, t.a), (length, t.b)]
                mid = ((x + t.b[0]) / 2, (y + t.b[1]) / 2)
                for i in tree.query_ball_point(mid, length / 2 + rmax + t.width / 2):
                    q = pts[i]
                    if q in (t.a, t.b):
                        continue
                    a, b = q[0] - x, q[1] - y
                    s = min(length, max(0.0, a * dx + b * dy))
                    if math.hypot(a - s * dx, b - s * dy) <= radii[i] + t.width / 2 + EPS:
                        cuts.append((s, q))
                cuts.sort()
                for (u, a), (v, b) in zip(cuts, cuts[1:]):
                    if v - u < EPS:
                        join((layer, a), (layer, b))
                    else:
                        edges.append(
                            (
                                (layer, a),
                                (layer, b),
                                SHEET * (v - u) / t.width,
                                ampacity(t.width * 0.035, layer not in (0, 7)),
                                f"{LAYERS[layer]} {t.width:g} mm {a} to {b}",
                            )
                        )
        self.ends = {p.name: find(p.name) for p in copper.pads}
        self.edges = [(find(a), find(b), r, cap, label) for a, b, r, cap, label in edges if find(a) != find(b)]
        self.residual = 0.0

    def solve(self, sources, sinks, loads=None):
        """Unit current at each sink, with the connected source pins at zero V.

        The diagonal gives the resistance to each pad. The full transfer matrix
        also gives the minimum drop when receivers are ideally shorted together.
        Optional loads are in amperes and use the actual branch currents.
        """
        if not sources or not sinks:
            raise ValueError("missing source or sink")
        missing = set(sources).union(sinks) - self.ends.keys()
        if missing:
            raise ValueError("missing pads " + ", ".join(sorted(missing)))
        numbering = {self.ends[p]: 0 for p in sources}
        n = 1
        for a, b, *_ in self.edges:
            for p in (a, b):
                if p not in numbering:
                    numbering[p] = n
                    n += 1
        at = np.array([numbering.get(self.ends[p], -1) for p in sinks])
        a = np.array([numbering[e[0]] for e in self.edges], dtype=int)
        b = np.array([numbering[e[1]] for e in self.edges], dtype=int)
        g = np.array([1 / e[2] for e in self.edges])
        mat = coo_matrix((np.r_[g, g, -g, -g], (np.r_[a, b, a, b], np.r_[a, b, b, a])), shape=(n, n)).tocsc()
        _, component = connected_components(mat, directed=False)
        bad = [p for p, i in zip(sinks, at) if i < 0 or component[i] != component[0]]
        if bad:
            raise ValueError("open to " + ", ".join(bad))
        active = np.flatnonzero(component == component[0])[1:]
        rhs = np.zeros((n, len(at)))
        rhs[at, np.arange(len(at))] = 1
        rhs[0] -= 1
        v = np.zeros_like(rhs)
        if len(active):
            lap = mat[active, :][:, active].tocsc()
            factor = splu(lap)
            v[active] = factor.solve(rhs[active])
            v[active] += factor.solve(rhs[active] - lap @ v[active])
        residual = float(np.max(np.abs(mat @ v - rhs)))
        self.residual = max(residual, self.residual)
        if not residual < 1e-9:
            raise ValueError(f"KCL residual {residual:g} A")
        transfer = v[at]
        diagonal = np.diag(transfer)
        shorted = 0.0 if 0 in at else 1 / float(np.linalg.pinv(transfer, hermitian=True).sum())
        out = dict(
            r_mohm=dict(zip(sinks, diagonal.tolist())),
            shorted_mohm=shorted,
            worst_mohm=float(max(diagonal)),
            kcl_a=residual,
        )
        if loads is not None:
            volts = v @ np.array(loads)
            out["pad_drop_mv"] = dict(zip(sinks, volts[at].tolist()))
            amps = np.abs((volts[a] - volts[b]) * g)
            out["overloads"] = [
                dict(path=e[4], current_a=float(i), limit_a=e[3])
                for i, e in zip(amps, self.edges)
                if i > e[3] + EPS
            ]
        return out


def pin_directions(folder):
    result = {}
    for path in sorted(folder.glob("*.component-truth.json")):
        truth = json.loads(path.read_text())
        result[truth["mpn"]] = {p["pin_id"]: p["direction"] for p in truth["pins"]}
    return result


def check_open_drains(b, intent, revision, components, bom):
    """Use pin identities from the device tables and actual pad nets from the PCB."""
    frozen = pin_directions(BASE / "truths")
    for mpn, pins in revision.items():
        for pin, direction in frozen.get(mpn, {}).items():
            b.check(pins.get(pin) == direction, "M2R3-1",
                    f"{mpn}.{pin} must retain frozen direction {direction}")
    directions = frozen | pin_directions(BASE / "rev-a-release/truths") | revision
    rails = {r["rail_id"]: b.nets[r["rail_id"]].pins(r["source_ref"].split(".")[-1])
             for r in intent["power_rails"]}
    for i, (_, rail, _) in BUCKS.items():
        if rail in rails:
            rails[rail] = [f"L_BUCK{i}.2"]
    # Local regulator outputs and the switched 1V8 supply are outside the rail budget.
    for key, net in (("U5.20", "PMIC_VCCIO_1V8"), ("U9.18", "U9_VCC")):
        if key in b.pads and b.pads[key].net == net:
            rails[net] = [key]
    fitted = {c["refdes"] for c in components if not c["dnp"]
              and c["refdes"] in b.parts and not b.parts[c["refdes"]][1]}
    if "SW2" in fitted and all(key in b.pads and b.pads[key].net == net for key, net in
                                (("SW2.1", "1V8_AON"), ("SW2.2", "KILL_SW_WIFI"))):
        rails["KILL_SW_WIFI"] = ["SW2.2"]

    pullups = defaultdict(list)
    for row in bom["lines"]:
        if row["category"] != "Resistors" or row["dnp"]:
            continue
        for ref in row["refdes"]:
            if ref not in fitted or not all(f"{ref}.{n}" in b.pads for n in "12"):
                continue
            a, z = (b.pads[f"{ref}.{n}"] for n in "12")
            if (a.net in rails) != (z.net in rails):
                supply, signal = (a, z) if a.net in rails else (z, a)
                pullups[signal.net].append((signal, supply))

    checked = {}
    for c in components:
        ref = c["refdes"]
        if not ref.startswith("U"):
            continue
        pins = directions[c["mpn"]]
        for p in c["pins"]:
            if "open_drain" not in (pins.get(p["pin_id"]), p["direction"]):
                continue
            key = ref + "." + p["pad_num"]
            pad = b.pads.get(key)
            if not p["net"] and (not pad or pad.net.startswith("unconnected-")):
                continue
            b.check(pad and pad.net == p["net"] and pullups[pad.net], "M2R3-1",
                    f"{key} {p['net']} open_drain needs a fitted pull-up to a supply")
            checked[key] = []
            for signal, supply in pullups[p["net"]]:
                # Matching pad names cannot prove that either trace survived a cut.
                b.measure(signal.net, [key], [signal.name], f"M2R3-1 {key}")
                b.measure(supply.net, rails[supply.net], [supply.name], f"M2R3-1 {key}")
                checked[key].append(signal.name.split(".")[0])
    b.results["open_drain_pullups"] = checked


def check_button(b, spec):
    """Screen D20 acceptance limits. Temperature curves give typical values only."""
    limits = spec["qualification_required"]
    hot = limits["ir_max_ua_4p5v_85c"]
    cold = limits["vf_max_v_0p2ma_minus40c"]
    drop = hot * 1e-6 * 45000
    typical = spec["typical_curves"]
    b.check(b.parts.get("D_EC_BTN") == (spec["mpn"], False) and
            (spec["manufacturer"], spec["mpn"], spec["ir_max_na_50v_25c"]) == ("Rectron", "BAS70WS", 100),
            "M2R3-2", "D_EC_BTN requires the screened Rectron BAS70WS")
    b.check(0 < typical["ir_ua_5v_85c"] <= hot <= 10 and drop < 0.3 * 4.2,
            "M2R3-2", "D_EC_BTN hot leakage exceeds PWRON budget")
    b.check(0 < typical["vf_v_0p2ma_minus40c"] <= cold <= 0.40 < 0.54,
            "M2R3-2", "D_EC_BTN cold forward voltage exceeds EC budget")
    b.results["ec_button"] = dict(qualification_required=True, hot_drop_budget_v=drop,
                                  cold_forward_budget_v=cold)


def check_pmic_parts(b):
    """Population and feedback guards independent of generated symbols."""
    def require(ref, value, net, other="GND"):
        b.check(b.parts.get(ref) == (value, False) and
                all(f"{ref}.{k}" in b.pads and b.pads[f"{ref}.{k}"].net == expected
                    for k,expected in enumerate((net,other),1)), "U5", f"{ref} require fitted {value} {net} to {other}")

    for key, net in {"U5.4":"PMIC_PWRON_N", "U5.32":"PMIC_VDC", "U5.39":"PMIC_EXT_EN",
                     "U5.21":"VSYS_NVDC", "U5.59":"VSYS_NVDC", "U5.69":"GND", "SW6.1":"BTN_POWER_N",
                     "U3.17":"EC_BTN_POWER_N", "R52.2":"EC_BTN_POWER_N", "U5.58":"PLDO2",
                     "U57.1":"1V8_AON", "U57.2":"1V8_AON", "U57.3":"1V8_AON",
                     "U57.9":"U57_FB", "U57.10":"VDD_CAM_1V2_PRE", "U57.11":"VDD_CAM_1V2_PRE",
                     "U16.1":"VDD_CAM_1V2_PRE", "U16.2":"VDD_CAM_1V2_PRE"}.items():
        b.check(key in b.pads and b.pads[key].net == net, "U5", f"{key} expected {net}")
    for n in (25,26,27,41,42,43,54,55,56):
        k = f"U5.{n}"
        b.check(k not in b.pads or b.pads[k].net.startswith("unconnected-"), "U5", k+" unused buck must be NC")
    b.check({r for r in b.parts if r.startswith("L_BUCK")} == {f"L_BUCK{i}" for i in BUCKS},
            "U5", "unexpected buck population")
    require("D_PWRON","PMEG2020AEA","BTN_POWER_N","PMIC_PWRON_N")
    require("D_EC_BTN","BAS70WS","BTN_POWER_N","EC_BTN_POWER_N")
    require("R_PMIC_RESETB_PU","10k","PMIC_VCCIO_1V8","PMIC_RESETB")
    require("R_U5_VDC_PD","10k","PMIC_VDC")
    require("R_U5_EXTEN_PD","10k","PMIC_EXT_EN")
    require("C26","2.2uF","PMIC_VCCIO_1V8")
    require("C_PLD02","2.2uF","PLDO2")
    require("C_U57_OUT","22uF","VDD_CAM_1V2_PRE")
    require("C_U57_IN","22uF","1V8_AON")
    for name in ("VCCA","VCC11"):
        require("C_U5_"+name,"1uF","VSYS_NVDC")
    for up,dn,hi,lo,rail,fb,vref,target in [
        ("R31","R32","464kOhm","100kOhm",BUCKS[5][1],"PMIC_FB5",.5,2.82),
        ("R_FB6_UP","R_FB6_DN","20k","100k",BUCKS[6][1],"PMIC_FB6",.5,.6),
        ("R33","R34","120k","100kOhm",BUCKS[9][1],"PMIC_FB9",.5,1.1),
        ("R_U57_FB_UP","R_U57_FB_DN","10k","20k","VDD_CAM_1V2_PRE","U57_FB",.8,1.2)]:
        require(up,hi,rail,fb)
        require(dn,lo,fb)
        b.check(math.isclose(vref*(1+float(hi.split("k")[0])/float(lo.split("k")[0])),target),
                "U5", fb+" setpoint")
    for i, (_, rail, _) in BUCKS.items():
        part = f"L_BUCK{i}"
        cap, minimum = (47,66) if i in (1,2,4) else (22,44)
        require(f"C_BUCK{i}_IN","22uF","VSYS_NVDC")
        for suffix in "AB":
            require(f"C_BUCK{i}_{suffix}",f"{cap}uF",rail)
        pad = f"C_BUCK{i}_IN.1"
        distance = min((math.dist(b.pads[f"U5.{p}"].xy, b.pads[pad].xy)
                        for p in VCC[i] if f"U5.{p}" in b.pads and pad in b.pads), default=None)
        b.check(distance is not None and distance <= 4.5, "N3-1",
                f"{pad} must be within 4.5 mm of U5 VCC{i}, measured {distance} mm")
        b.results["bucks"][part].update(fitted_uf=2*cap, minimum_uf=minimum, input_distance_mm=distance)
    b.check({p.name for p in b.pads.values() if p.net == "PMIC_VCCIO_1V8"}
            == {"C26.1","U5.20","R_PMIC_RESETB_PU.1"},
            "U5", "PLDO6 domain isolation")
    b.check({p.name for p in b.pads.values() if p.net == "PMIC_RESETB"}
            == {"U5.40","U56.1","R_PMIC_RESETB_PU.2"},
            "M2R3-1", "U5.40 RESETB must have only the pull-up and U56 input, no added capacitor")


def check_bucks(b):
    rows = {}
    for i, (pins, rail, amps) in BUCKS.items():
        net, part = f"U5_SW{i}", f"L_BUCK{i}"
        sources = [f"U5.{p}" for p in pins]
        targets = sources + [part + ".1"]
        expected = {**dict.fromkeys(targets, net), part + ".2": rail}
        expected.update({f"U5.{k}": "VSYS_NVDC" for k in VCC[i]})
        expected[f"U5.{VOUT[i]}"] = rail
        if i in FB:
            expected[f"U5.{FB[i]}"] = f"PMIC_FB{i}"
        if i == 8:
            expected.update({"U5.20": "PMIC_VCCIO_1V8", "C26.1": "PMIC_VCCIO_1V8", "C26.2": "GND"})
        actual = {pin: b.pads[pin].net if pin in b.pads else None for pin in expected}
        c = b.nets[net]
        correct = actual == expected and set(p.name for p in c.pads) == set(targets)
        b.check(correct, "U5", f"{part} switch/output topology {actual}")
        b.check(0 < c.length <= 3.5 + EPS, "U5", f"{net} {c.length:.4f} mm, require (0,3.5]")
        rows[part] = dict(pin_nets=actual, switch_mm=c.length, topology_ok=correct)
        if correct:
            rows[part]["dc"] = feed(b, net, sources, [part + ".1"], [amps])
    b.results["bucks"] = rows


def feed(b, net, sources, sinks, amps):
    row = b.measure(net, sources, sinks, loads=amps)
    if row and row["overloads"]:
        worst = max(row["overloads"], key=lambda x: x["current_a"] / x["limit_a"])
        b.check(
            False,
            "M2C-2",
            f"{net} {worst['path']} {worst['current_a']:.3f} A > "
            f"{worst['limit_a']:.3f} A ({len(row['overloads'])} overloaded sections)",
        )
    return row


def check_feeds(b):
    feeds = {
        "VBUS_USB_C": (b.nets["VBUS_USB_C"].pins("J1"), ["U6.1"], [2.5]),
        "U6_SW": (["U6.19", "U6.20"], ["L4.1"], [2.5]),
        "VSYS_NVDC": (["RS1.2"], ["U9.7"], [5.14]),
        "VBAT_PACK": (["J12.1"], ["U6.13", "U6.14"], [3.8, 3.8]),
    }
    b.results["feeds"] = {net: feed(b, net, *args) for net, args in feeds.items()}


def check_sense(b):
    net = "VDD_USB3_PHY_0V85"
    ball, tap = "U1.J36", "R_U51_FB_UP.1"
    path = b.measure(net, ["FB_J36.2"], [ball, tap], "M2C-3")
    shared = b.measure(net, [tap], [ball], "M2C-3")
    result = {}
    if path and shared:
        r = (path["r_mohm"][ball] + shared["worst_mohm"] - path["r_mohm"][tap]) / 2
        result["J36"] = dict(post_sense_mohm=r, drop_mv=0.15 * r, min_ball_v=0.84673 - 0.00015 * r)
        b.check(-EPS <= r <= 25.0 + EPS, "M2C-3", f"U1.J36 post-sense {r:.4f} mOhm > 25")
    for name, ic, top, bottom, output in [
        ("U9_FB", "U9.14", "R_FB_UP", "R_FB_BT", "U9.11"),
        ("U29_FB", "U29.4", "R1", "R2", "U29.6"),
        ("PMIC_FB5", "U5.47", "R31", "R32", "U5.46"),
        ("PMIC_FB6", "U5.31", "R_FB6_UP", "R_FB6_DN", "U5.30"),
        ("U57_FB", "U57.9", "R_U57_FB_UP", "R_U57_FB_DN", "U57.10"),
        ("PMIC_FB9", "U5.66", "R33", "R34", "U5.67"),
    ]:
        divider = [top + ".2", bottom + ".1"]
        b.check(
            {p.name for p in b.nets[name].pads} == {ic, *divider}
            and bottom + ".2" in b.pads
            and b.pads[bottom + ".2"].net == "GND",
            "M2C-3",
            name + " divider topology",
        )
        upper = b.pads.get(output)
        result[name] = dict(
            divider=b.measure(name, [ic], divider, "M2C-3"),
            output_tap=b.measure(upper.net if upper else "", [output], [top + ".1"], "M2C-3"),
        )
    b.results["sense"] = result


def sink_loads(name, sinks, burst, power_inputs):
    """Allocate amperes per device, then equally across its supply pins.

    Voltage observers remain in the transfer matrix even at zero current.
    VSYS is a simultaneous-load stress case (7.69 A vs 7.20 A declared).
    """
    groups = defaultdict(list)
    for pin in sinks:
        groups[pin.split(".")[0]].append(pin)
    fixed = {
        "VSYS_NVDC": {"U9": 5.14, "U5": 2.0, "U29": 0.55},
        "1V8_AON": {"U51": 0.155, "U57": 0.309, "J3": 0.0},
        "VBUS_USB_C": {"U6": 2.5, "U7": 0.0},
    }.get(name, {})
    fixed = {k:v for k,v in fixed.items() if k in groups}
    share = max(0.0, burst - sum(fixed.values())) / max(1, len(groups.keys() - fixed.keys()))
    loads = dict.fromkeys(sinks, 0.0)
    for ref, pins in groups.items():
        supplied = [pin for pin in pins if pin in power_inputs] or pins
        for pin in supplied:
            loads[pin] = fixed.get(ref, share) / len(supplied)
    return loads


def bind_sinks(b, name, targets, row):
    c = b.nets[name]
    refs = {target.split(".")[-1]: target for target in targets}
    if name == "VDD_BB_1V8_SW":
        for ref in ("audio.bb_pcm_iso.U44", "security.bb_tpr_sup.U54", "security.bb_pwr_off_buf.U52"):
            key = ref.split(".")[-1]
            b.check(refs.get(key) == ref, "M2C-2", f"{name} missing declared sink {ref}")
            refs[key] = ref
    if name == "1V8_AON":
        # U5.20 is a separate PLDO6 output (RK806S-5 truth §2.7), never
        # a BUCK8 load. Retain the cross-tied pad in baseline measurements.
        if "U5.20" in c.pins("U5"):
            refs["U5"] = "power.pmic.U5"
        refs["J3"] = "J3"  # Check the display breakout at the active IC load.
    bindings = {
        "1V8_AON": ("power.charger.U6", [("R42", "U6.5", "EC_I2C1_SCL"), ("R43", "U6.6", "EC_I2C1_SDA")]),
        "VDD_BB_1V8_SW": (
            "radio.baseband.U4",
            [("R_WAKE_PU", "U4.23", "BB_WAKE_ON_WAN_N"), ("R_WDIS_PU", "U4.8", "BB_W_DISABLE1_N")],
        ),
    }
    if name in bindings:
        target, links = bindings[name]
        ref = target.split(".")[-1]
        b.check(refs.pop(ref, None) == target and not c.pins(ref), "M2C-2", f"{name} I/O reference {target}")
        row["io_reference"] = target
        row["pullups"] = links
        for resistor, pin, net in links:
            expected = {resistor + ".1": name, resistor + ".2": net, pin: net}
            b.check(
                all(k in b.pads and b.pads[k].net == v for k, v in expected.items()),
                "M2C-2",
                f"{name} invalid {resistor} pull-up to {pin}",
            )
    if name == "VDD_MIC_1V8":
        row["breakout"] = "U14.6 -> TP12.1"
        b.check(
            refs.pop("J8", None) == "audio.trrs_jack.J8" and c.pins("TP12") == ["TP12.1"],
            "M2C-2",
            "VDD_MIC_1V8 missing J8 intent or TP12.1 breakout",
        )
        refs["TP12"] = "TP12"
    sinks = []
    for ref, target in refs.items():
        pads = c.pins(ref)
        if (name, ref) == ("1V8_AON", "U5"):
            pads = [pin for pin in pads if pin == "U5.20"]
        if not pads:
            row["missing_sinks"].append(target)
            b.check(False, "M2C-2", f"{name} has no copper pad at declared load {target}")
        sinks.extend(pads)
    return sinks


def sys_exit(b):
    # The ideal polygon model can hide a thin trace inside a shared
    # spreading tab. Check the physical exit and via field independently.
    cu = b.nets["VSYS_NVDC_PRE"]
    for k in ("U6.15", "U6.16"):
        p = b.pads[k]
        exits = [t for t in cu.traces if t.layer == 0 and p.xy in (t.a,t.b)]
        b.check(len(exits)==1 and exits[0].width >= .45, "N-1", k+" SYS exit below 0.45 mm")
        barrels = [v for v in cu.vias if (v.lo,v.hi)==(0,7) and v.drill >= .2 and
                   abs(v.xy[1]-p.xy[1]) < .1 and abs(v.xy[0]-p.xy[0]) <= 2.]
        b.check(len(barrels)>=5, "N-1", k+" missing parallel SYS vias")


def check_ampacity(b):
    """Only individually disclosed, current-bounded sections may remain.

    This engineering review file is deliberately independent of regeneration.
    The 7.69 A SYS pre-shunt path never accepts exceptions.
    """
    review = json.loads((INTENT.parent/"ampacity-review.json").read_text())
    rows = {}
    for name, rail in b.results["rails"].items():
        known = review.get(name, {})
        actual = {}
        for leg in ("pre", "post"):
            if leg not in rail:
                continue
            for item in rail[leg]["overloads"]:
                key = leg + " " + item["path"]
                b.check(key not in actual, "N-1", name+" duplicate overloaded section "+key)
                actual[key] = item
                limit = known.get("sections_ma",{}).get(key,0)
                b.check(not (name=="VSYS_NVDC" and leg=="pre") and bool(known.get("review")) and
                        item["current_a"]*1000 <= limit+EPS, "N-1", f"{name} unacknowledged {key}")
        b.check(set(actual)==set(known.get("sections_ma",{})), "N-1", name+" review inventory changed")
        rows[name] = dict(count=len(actual), worst_ratio=max((x["current_a"]/x["limit_a"]
                          for x in actual.values()),default=0.), review=known.get("review","—"))
    b.check(set(review)=={n for n,r in rows.items() if r["count"]}, "N-1", "ampacity review coverage")
    b.results["ampacity"] = rows


def check_rails(b, intent, power_inputs=None):
    power_inputs = power_inputs or {}
    declared = {r["rail_id"]: r for r in intent["power_rails"]}
    b.check(len(declared) == len(intent["power_rails"]) == 22, "M2C-2", "expected 22 unique rails")
    b.check("VBUS_USB_C" in declared, "M2C-2", "VBUS_USB_C undeclared")
    # Still evaluate the physical feed on an old board that omitted it.
    usb = declared.setdefault("VBUS_USB_C", VBUS)
    for k, v in VBUS.items():
        ok = sorted(usb.get(k, [])) == sorted(v) if k == "sinks" else usb.get(k) == v
        b.check(ok, "M2C-2", "VBUS_USB_C " + k)
    rows = {}
    series = {
        "VSYS_NVDC": ("VSYS_NVDC_PRE", ["U6.15", "U6.16"], "RS1"),
        "VCC_BB_3V7": ("VCC_BB_3V7_PRE", ["U9.11", "U9.12", "U9.13"], "RS2"),
        "VDD_CPU_BIG_0V85": ("VDD_CPU_BIG_0V85_PRE", None, "RS3"),
        "VDD_LOGIC_0V75": ("VDD_LOGIC_0V75_PRE", None, "RS4"),
        "VDD_USB3_PHY_1V8": ("PLDO2", ["U5.58"], "FB_H34"),
        "VDD_USB3_PHY_0V85": ("U51_OUT", ["U51.10", "U51.11"], "FB_J36"),
    }

    # Do not count VOUT sense pins as additional sources. On an uncorrected
    # board explicitly measure from the SW pins for baseline comparison only.
    def buck_source(net):
        for i, (pins, rail, _) in BUCKS.items():
            if net == rail:
                part = f"L_BUCK{i}.2"
                return [part] if part in b.pads else [f"U5.{k}" for k in pins]
        return []

    for name, r in declared.items():
        c = b.nets[name]
        src = buck_source(name) or c.pins(r["source_ref"].split(".")[-1])
        row = rows[name] = dict(missing_sinks=[], max_ir_drop_pct=r["max_ir_drop_pct"])
        pre = 0.0
        if name in series:
            before, pins, part = series[name]
            amps = 7.69 if name == "VSYS_NVDC" else r["load_ma_burst"]/1000
            leg = b.measure(before, pins or buck_source(before), [part + ".1"], loads=[amps])
            row["pre"] = leg
            if not leg:
                continue
            pre, src = leg["worst_mohm"], [part + ".2"]
        if name == "VDD_MIC_1V8":
            src = ["U14.6"]  # U14.5 is QOD.
        sinks = bind_sinks(b, name, r["sinks"], row)
        if name in ("1V8_AON", "VSYS_NVDC"):
            required = {"U51.1", "U51.2", "U57.1", "U57.2"} if name == "1V8_AON" else {"U9.7", "U29.10"}
            for pin in sorted(power_inputs.get(name, set()) | required):
                b.check(pin in sinks, "M2C-2", f"{name} missing supply pin {pin}")
        burst = r["load_ma_burst"] / 1000
        loads = sink_loads(name, sinks, burst, power_inputs.get(name, set()))
        total = sum(loads.values())
        b.check(abs(total - (7.69 if name == "VSYS_NVDC" else burst)) < EPS, "M2C-2", f"{name} load mismatch")
        row.update(sources=src, loads_a=loads, distributed_a=total)
        post = b.measure(name, src, sinks, loads=[loads[p] for p in sinks])
        if not post:
            continue
        row["post"] = post
        row["source_to_pad_mohm"] = {p: v + pre for p, v in post["r_mohm"].items()}
        row["worst_source_to_pad_mohm"] = pre + post["worst_mohm"]
        row["all_sinks_shorted_mohm"] = pre + post["shorted_mohm"]
        row["shorted_drop_pct"] = row["all_sinks_shorted_mohm"] * burst / (10 * r["v_nom_v"])
        drops = {pin: mv + pre * total for pin, mv in post["pad_drop_mv"].items()}
        row["pad_drop_mv"] = drops
        worst_mv = max(drops.values())
        row["max_pad_drop_pct"] = worst_mv / (10 * r["v_nom_v"])
        row["r_path_mohm"] = row["r_eff_mohm"] = worst_mv / burst
        row["drop_pct"] = row["max_pad_drop_pct"]
        for metric in ("shorted_drop_pct", "max_pad_drop_pct"):
            b.check(
                row[metric] <= r["max_ir_drop_pct"] + EPS,
                "M2C-2",
                f"{name} {metric} {row[metric]:.3f}% > {r['max_ir_drop_pct']}%",
            )
        if name == "VBUS_USB_C":
            r_usb = row["source_to_pad_mohm"].get("U6.1", math.inf)
            b.check(r_usb <= 25 + EPS, "M2C-2", f"VBUS_USB_C {r_usb:.3f} mOhm > 25")
        if name == "1V8_AON":
            for pin in ("U51.1", "U51.2"):
                drop = drops.get(pin, math.inf)
                b.check(drop <= 35 + EPS, "M2C-2", f"{pin} {drop:.3f} mV > 35")
    b.results["rails"] = rows


def rectangle(center, size, angle=0):
    w, h = (x / 2 for x in size)
    return np.array([transform(center, angle, xy) for xy in ((-w, -h), (w, -h), (w, h), (-w, h))])


def rect_gap(a, b):
    """Exact separation of oriented rectangles, negative for overlap."""
    gap = -math.inf
    distance = math.inf
    for src, dst in ((a, b), (b, a)):
        for u, v in zip(src, np.roll(src, -1, axis=0)):
            axis = (v - u) / math.dist(u, v)
            gap = max(gap, float(min(dst @ axis) - max(src @ axis)))
            t = np.clip((dst - u) @ axis, 0, math.dist(u, v))
            distance = min(distance, float(np.linalg.norm(dst - u - np.outer(t, axis), axis=1).min()))
    return gap if gap < -EPS else distance


def ipc2152(width):
    """20 C, 35 um, unmodified Fig 5-2 universal chart fit (smps.us/pcb-calculator.html).

    This is a sizing screen. No credit for unverified local plane cooling.
    """
    area_mil2 = width * 0.035 / 0.0254**2
    return (area_mil2 / (117.555 * 20**-0.913 + 1.15)) ** (1 / (0.84 * 20**-0.108 + 1.159))


def switch_exit_mm(pad, left, right):
    """Upper bound for F.Cu leaving a switch land between two continuous lands.

    Both ends may fan out instantly. Other parts, traces and drill keepouts
    can only subtract copper. Measure in the local axes of the RYQ package.
    """
    edges = []
    for p in (left, right):
        if not p or p.shape != "rect" or p.net == pad.net or 0 not in p.layers:
            return None
        rel = [transform((0, 0), -pad.angle, q - pad.xy) for q in rectangle(p.xy, p.size, p.angle)]
        x, y = zip(*rel)
        if min(y) > -pad.size[1] / 2 + EPS or max(y) < pad.size[1] / 2 - EPS or (p.angle - pad.angle) % 180:
            return None
        edges.append((min(x), max(x)))
    a, b = sorted(edges)
    if a[1] >= 0 or b[0] <= 0:
        return None
    return max(0.0, b[0] - a[1] - 2 * 0.075)


def neck_rise(length_mm, width_mm):
    """Axial heating between isothermal ends. No long-trace derating inside the escape."""
    area = width_mm * 1e-3 * 35e-6
    return 5.14**2 * 1.72e-8 * (length_mm * 1e-3)**2 / (8 * 385 * area**2)


def switch_pour(fills, source, sink, pitch=0.025, *, escape=False):
    """Solve the F.Cu pour separately. An ideal polygon would conceal any neck.

    Rasterize actual KiCad contours by even/odd scanlines, including holes.
    Collapse the two solder lands. Unit square edges give sheet resistance
    and an independent minimum cut bounds the available parallel width.
    """
    if not fills:
        return None
    lo, hi = np.min(np.vstack(fills), axis=0), np.max(np.vstack(fills), axis=0)
    x, y = [np.arange(a + pitch / 2, b, pitch) for a, b in zip(lo, hi)]
    copper = np.zeros((len(y), len(x)), dtype=bool)

    def raster(vertices):
        a, b, c, d = Polygon(0, vertices).edges
        cells = np.zeros_like(copper)
        for j, v in enumerate(y):
            mask = (b > v) != (d > v)
            if mask.any():
                crossings = a[mask] + (v - b[mask]) * (c[mask] - a[mask]) / (d[mask] - b[mask])
                cells[j] = np.searchsorted(np.sort(crossings), x) % 2
        return cells

    for vertices in fills:
        copper |= raster(vertices)

    def terminal(land):
        if isinstance(land, np.ndarray):
            return raster(land)
        # Separate barrel contacts. Never collapse the space between vias.
        cells = np.zeros_like(copper)
        for via in land:
            cells |= (x - via.xy[0])**2 + (y[:, None] - via.xy[1])**2 <= (via.size / 2)**2
        return cells

    start, end = terminal(source) & copper, terminal(sink) & copper
    if not start.any() or not end.any() or (start & end).any():
        return None
    result = _solve_sheet(copper.shape, pitch, escape, copper.tobytes(), start.tobytes(), end.tobytes())
    return result.copy() if result else None


@lru_cache(maxsize=32)
def _solve_sheet(shape, pitch, escape, *masks):
    """Reuse identical meshes across the two legs and mutation fixtures."""
    copper, start, end = (np.frombuffer(mask, dtype=bool).reshape(shape) for mask in masks)
    nodes = np.full(copper.shape, -1, dtype=np.int32)
    nodes[start], nodes[end] = 0, 1
    inner = copper & ~(start | end)
    nodes[inner] = np.arange(2, 2 + inner.sum())
    u = np.r_[nodes[:-1].ravel(), nodes[:, :-1].ravel()]
    v = np.r_[nodes[1:].ravel(), nodes[:, 1:].ravel()]
    keep = (u >= 0) & (v >= 0) & (u != v)
    u, v = u[keep], v[keep]
    graph = coo_matrix((np.ones(len(u), dtype=np.int32), (u, v)), shape=(2 + int(inner.sum()),) * 2).tocsr()
    graph = graph + graph.T
    # These sparse grids have unit edges and short cuts. Edmonds-Karp
    # avoids building a new blocking-flow graph at each distance level.
    def cut_width(adjacency):
        return float(maximum_flow(adjacency, 0, 1, method="edmonds_karp").flow_value * pitch)

    width = cut_width(graph)
    if not width:
        return None
    _, labels = connected_components(graph)
    active = np.flatnonzero(labels == labels[0])[1:]
    mat = laplacian(graph.astype(float)).tocsc()[active, :][:, active]
    rhs = np.zeros(len(active))
    rhs[0] = 1
    potential = splu(mat).solve(rhs)
    if np.max(np.abs(mat @ potential - rhs)) >= 1e-9:
        raise ValueError("switch pour KCL residual")
    result = dict(front_mohm=float(potential[0]) * SHEET, cut_mm=float(width))
    if escape:
        # Only exempt reachable copper within 1 mm of the QFN contact. Short
        # those edges for the *width* test only. Retain the entire resistive
        # mesh above. Graph distance prevents credit across slots and voids.
        dist = dijkstra(graph, indices=0, unweighted=True, limit=1 / pitch)

        def outside(steps):
            # Contract the exempt region to the source, retaining separate
            # unit-capacity edges everywhere else. Never bypass a slot.
            a, b = np.where(dist[u] <= steps, 0, u), np.where(dist[v] <= steps, 0, v)
            keep = a != b
            g = coo_matrix((np.ones(keep.sum(), dtype=np.int32), (a[keep], b[keep])), shape=graph.shape).tocsr()
            return cut_width(g + g.T)

        lo, hi = 0, round(1 / pitch)
        flared = outside(hi)
        # First distance with a full-width path through all remaining
        # sections. Bound axial rise using the narrowest cut over that run.
        while flared >= 3.0 - EPS and lo < hi:
            mid = (lo + hi) // 2
            if outside(mid) >= 3.0 - EPS:
                hi = mid
            else:
                lo = mid + 1
        result.update(neck_mm=hi * pitch, neck_width_mm=float(width),
                      delta_t_neck_c=float(neck_rise(hi * pitch, width)), flare_mm=flared)
        width = flared
    result["ampacity_a"] = float(ipc2152(width))
    return result


def switch_stitching(b, net, src, dst, row):
    """Require two banks joining the *same* connected front and inner pours."""
    cu = b.nets[net]
    source, sink = Polygon(0, src), Polygon(0, dst)
    fronts = [f for f in cu.fills if f.layer == 0 and
              f.distance(src.mean(axis=0)) <= EPS and f.distance(dst.mean(axis=0)) <= EPS]
    via_set = {v.xy: v for v in cu.vias}
    b.check(len(via_set) == len(cu.vias) and all(v.lo == 0 and v.hi >= 2 and not v.micro
            for v in cu.vias), "M2C-5", f"{net} unpaired or single microvia")
    for inner in (p for p in cu.fills if p.layer in (2, 3)):
        for front in fronts:
            banks = [[], []]
            for v in via_set.values():
                if v.lo or v.hi < inner.layer or v.micro or max(
                        front.distance(v.xy), inner.distance(v.xy)) > EPS:
                    continue
                a, z = source.distance(v.xy), sink.distance(v.xy)
                if min(a, z) <= 2.0 + EPS:
                    banks[int(z < a)].append(v)
            if sum(map(len, banks)) != len(cu.vias) or min(map(len, banks)) < 4:
                continue
            # Equivalent 35 um foil width of each parallel group at 25 um plating.
            ratings = [ipc2152(sum(math.pi * v.drill * 0.025 for v in bank) / 0.035) for bank in banks]
            route = switch_pour([inner.xy], *banks)
            if route is None:
                continue
            row.update(inner_layer=LAYERS[inner.layer], inner_cut_mm=route["cut_mm"],
                       inner_ampacity_a=route["ampacity_a"], bank_vias=list(map(len, banks)),
                       bank_ampacity_a=ratings)
            b.check(min(ratings) >= 5.14 - EPS, "M2C-5", f"{net} via array IPC-2152 {min(ratings):.3f} A")
            b.check(route["cut_mm"] >= 2 - EPS and route["ampacity_a"] >= 5.14 - EPS,
                    "M2C-5", f"{net} inner pour {route['cut_mm']:.3f} mm, {route['ampacity_a']:.3f} A")
            return
    b.check(False, "M2C-5", f"{net} requires parallel arrays of >=4 vias and a connected In2/In3 pour")


def check_switch(b):
    if not {"L_BB", "U9"} <= b.courtyards.keys():
        b.check(False, "M2C-5", "missing switch courtyards")
        return
    gap = rect_gap(b.courtyards["U9"], b.courtyards["L_BB"])
    geometry = b.results["switch_geometry"] = dict(courtyard_gap_mm=gap)
    b.check(-EPS <= gap <= 1 + EPS, "M2C-5", f"U9/L_BB courtyard gap {gap:.3f} mm outside [0,1]")
    for i in (1, 2):
        net = f"BB_SW{i}"
        a, z = b.pads.get(f"U9.{6 + 2 * i}"), b.pads.get(f"L_BB.{i}")
        if not all(p and p.net == net and p.layers == (0,) and p.shape == "rect" for p in (a, z)):
            b.check(False, "M2C-5", net + " missing F.Cu switch lands")
            continue
        src, dst = (rectangle(p.xy, p.size, p.angle) for p in (a, z))
        edge = rect_gap(src, dst)
        c = b.nets[net]
        row = geometry[net] = dict(pad_edge_mm=edge, vias=len(c.vias))
        b.check(-EPS <= edge <= 5 + EPS, "M2C-5", f"{net} pad edge gap {edge:.3f} mm outside [0,5]")
        switch_stitching(b, net, src, dst, row)
        pour = switch_pour([f.xy for f in c.fills if f.layer == 0], src, dst, escape=True)
        b.check(pour is not None, "M2C-5", f"{net} missing continuous F.Cu pour")
        if pour:
            row.update(pour)
            # F.Cu alone is a conservative upper bound on the parallel leg R.
            b.check(row["front_mohm"] <= 5 + EPS, "M2C-5", f"{net} {row['front_mohm']:.3f} mOhm > 5")
            b.check(row["flare_mm"] >= 3 - EPS and row["ampacity_a"] >= 5.14 - EPS, "M2C-5",
                    f"{net} F.Cu beyond 1 mm {row['flare_mm']:.3f} mm, IPC-2152 {row['ampacity_a']:.3f} A")
            b.check(row["delta_t_neck_c"] <= 5 + EPS, "M2C-5", f"{net} neck rise {row['delta_t_neck_c']:.3f} C")
        elif c.pads:
            # Retain diagnostics for legacy boards with signal traces only.
            b.results.setdefault("feeds", {})[net] = feed(b, net, [a.name], [z.name], [5.14])


def check_passives(b):
    rows = {}

    def check(pin, pad, limit, *, same_layer=False, via_part=None):
        key = f"{pin}-{pad}"
        if pin not in b.pads or pad not in b.pads:
            b.check(False, "M2C-5", key + " missing")
            return
        p, q = b.pads[pin], b.pads[pad]
        d = math.dist(p.xy, q.xy)
        b.check(d <= limit + EPS, "M2C-5", f"{key} {d:.3f} mm > {limit}")
        legs = [(pin, pad)] if not via_part else [(pin, via_part + ".1"), (via_part + ".2", pad)]
        row = rows[key] = dict(distance_mm=d, limit_mm=limit)
        resistance = 0.0
        for a, c in legs:
            if a not in b.pads:
                b.check(False, "M2C-5", a + " missing")
                return
            net = b.pads[a].net
            dc = b.measure(net, [a], [c], "M2C-5")
            if not dc:
                return
            resistance += dc["worst_mohm"]
            if same_layer:
                cu = b.nets[net]
                front = Copper(
                    [p for p in cu.pads if 0 in p.layers],
                    [t for t in cu.traces if t.layer == 0],
                    [],
                    [f for f in cu.fills if f.layer == 0],
                )
                try:
                    r = Network(front).solve([a], [c])["worst_mohm"]
                    row["front_mohm"] = row.get("front_mohm", 0) + r
                except ValueError:
                    b.check(False, "M2C-5", key + " no F.Cu path")
        row["r_mohm"] = resistance
        if pin == "U3.30":
            b.check(row.get("front_mohm", math.inf) <= 10 + EPS, "M2C-5", key + " VCAP exceeds F.Cu budget")
            row["esr_budget_exclusive_mohm"] = 20 - resistance

    check("U3.30", "C_U3_VCAP.1", 2.5, same_layer=True)
    for number in (1, 2):
        check("U9.18", f"C_U9_VCC{number}.1", 3.5, same_layer=True)
        check(f"U9.{21 - number}", f"C_U9_BOOT{number}.1", 3.5, same_layer=True)
    for suffix in ("1", "2", "_HF"):
        check("U9.7", f"C_U9_IN{suffix}.1", 3.5 if suffix == "_HF" else 4.5, same_layer=True)
    for number in (1, 2, 3):
        check("U9.11", f"C_BB_OUT{number}.1", 4.5, same_layer=True)
    for a, c in [
        ("15", "R_COMP_U9.1"),
        ("15", "C_HF_U9.1"),
        ("17", "C_COMP_U9.2"),
        ("14", "R_FB_UP.2"),
        ("14", "R_FB_BT.1"),
    ]:
        check("U9." + a, c, 4.5, same_layer=True)
    check("U6.23", "C72.1", 3.5)
    for pin in ("19", "20"):
        check("U6." + pin, "L4.1", 4.0)
    for i, (pins, _, _) in BUCKS.items():
        for pin in pins:
            check(f"U5.{pin}", f"L_BUCK{i}.1", 4.5)
    # D19 substitutes U57 for the removed camera buck. Cover its local
    # output reservoir and the feedback network as well as the input.
    check("U57.1", "C_U57_IN.1", 4.5)
    check("U57.10", "C_U57_OUT.1", 3.5)
    for part in ("R_U57_FB_UP.2", "R_U57_FB_DN.1"):
        check("U57.9", part, 4.5)
    check("U51.10", "C_U51_OUT.1", 3.5)
    check("U51.9", "C_U51_FF.2", 3.5)
    for pad in ("C_J36_100N.1", "D6.2"):
        check("U51.10", pad, 4.5, via_part="FB_J36")
    b.results["passives"] = rows
    check_switch(b)


def line_distance(p, t):
    x, y = t.a
    dx, dy = t.b[0] - x, t.b[1] - y
    s = min(1.0, max(0.0, ((p[0] - x) * dx + (p[1] - y) * dy) / max(t.length**2, 1e-30)))
    return math.hypot(p[0] - x - s * dx, p[1] - y - s * dy)


def front_distance(c, xy):
    return min(
        [line_distance(xy, t) - t.width / 2 for t in c.traces if t.layer == 0]
        + [f.distance(xy) for f in c.fills if f.layer == 0],
        default=math.inf,
    )


def check_coupon(b):
    # Read literal assignments only. Never execute the solver during an offline audit.
    source = BASE / "rev-b-release/rf/openems_gcpw_sma_launch.py"
    constants = {}
    for item in ast.parse(source.read_text()).body:
        if not isinstance(item, ast.Assign):
            continue
        try:
            val = ast.literal_eval(item.value)
        except (TypeError, ValueError):
            continue
        target = item.targets[0]
        if isinstance(target, ast.Tuple):
            constants.update((n.id, v) for n, v in zip(target.elts, val))
        elif isinstance(target, ast.Name):
            constants[target.id] = val
    for name, v in dict(
        WIDTH=0.120,
        GAP=0.150,
        TOP_PAD_RADIUS=0.95,
        BOTTOM_PAD_RADIUS=0.90,
        PIN_RADIUS=0.7,
        ANTIPAD_RADIUS=2.42,
        TAPER_ROOT_X=0.82,
        TAPER_ROOT_HALF=0.42,
        MATCH_START=1.17,
        MATCH_STOP=2.15,
        MATCH_HALF=0.27,
        TRACE_START=2.65,
        VIA_Y=0.53,
        VIA_PITCH=0.75,
        VIA_DRILL=0.2,
        VIA_PAD=0.4,
    ).items():
        b.check(constants.get(name) == v, "M2C-1", "coupon constant " + name)


def launch(b, ref, net):
    c, ground = b.nets[net], b.nets["GND"]
    p = b.pads.get(ref + ".1")
    if not p or p.net != net or not c.traces:
        b.check(False, "M2C-1", ref + " missing signal pad or traces")
        return {}

    def require(ok, detail):
        b.check(ok, "M2C-1", ref + " " + detail)

    origin = p.xy
    lands = b.land_shapes[ref]
    require(
        lands == {0: ("circle", 1.9, 1.9), 7: ("circle", 1.8, 1.8)} and p.drill == 1.4,
        "signal lands must be round 0.95/0.90 mm radii, no inner lands",
    )
    planes = {}
    for layer in (1, 4, 5, 6, 7):
        distances = [
            f.distance(origin) for name, cu in b.nets.items() if name != net for f in cu.fills if f.layer == layer
        ]
        r = min(distances, default=None)
        planes[LAYERS[layer]] = r
        require(
            (r is None and layer not in (1, 6)) or (r is not None and r >= 2.42 - EPS),
            f"{LAYERS[layer]} antipad {r} mm, need >=2.42",
        )
    row = dict(
        net=net,
        lands=lands,
        plane_clearance_mm=planes,
        total_mm=c.length,
        off_front_mm=sum(t.length for t in c.traces if t.layer != 0),
        widths_mm=sorted(set(t.width for t in c.traces)),
        fence_vias=0,
    )
    require(not c.vias and row["off_front_mm"] == 0, "RF must stay on F.Cu")
    # Recover launch axis from the start of the uniform line.
    starts = [q for t in c.traces if t.layer == 0 for q in (t.a, t.b) if abs(math.dist(q, origin) - 2.65) <= 0.005]
    require(bool(starts), "no taper terminating at 2.65 mm")
    widths_ok = True
    for t in c.traces:
        far = max(math.dist(q, origin) for q in (t.a, t.b))
        if far > 2.655:
            widths_ok &= abs(t.width - 0.120) <= 0.005 + EPS
        elif not (0.115 - EPS <= t.width <= 0.84 + EPS):
            widths_ok = False
    require(widths_ok, "RF width outside coupon")
    if not starts:
        require(False, "no launch axis for ground fence or coplanar gaps")
        return row
    a = math.atan2(starts[0][1] - origin[1], starts[0][0] - origin[0])

    def coord(x, y):
        return transform(origin, -math.degrees(a), (x, y))

    # Sample both sides of the taper and the two coplanar ground edges.
    taper, gap = True, True
    for x in np.linspace(0.84, 2.65, 47):
        half = np.interp(x, [0.82, 1.17, 2.15, 2.65], [0.42, 0.27, 0.27, 0.06])
        for sign in (-1, 1):
            inside = coord(x, sign * (half - 0.005))
            outside = coord(x, sign * (half + 0.005))
            taper &= front_distance(c, inside) <= EPS and front_distance(c, outside) > EPS
            if x > 1.5:
                gap &= (
                    front_distance(ground, coord(x, sign * (half + 0.145))) > EPS
                    and front_distance(ground, coord(x, sign * (half + 0.155))) <= EPS
                )
    require(taper, "0.54 mm matching section or taper absent")
    for t in c.traces:
        if t.layer or abs(t.width - 0.12) > 0.005 + EPS or not t.length:
            continue
        for s in np.linspace(0.0, 1.0, max(3, math.ceil(t.length / 0.1) + 1)):
            dx, dy = t.b[0] - t.a[0], t.b[1] - t.a[1]
            x, y = t.a[0] + s * dx, t.a[1] + s * dy
            if math.dist(origin, (x, y)) < 2.65 - EPS:
                continue
            for sign in (-1, 1):

                def ground_at(r):
                    return front_distance(ground, (x - sign * dy * r / t.length, y + sign * dx * r / t.length))

                gap &= ground_at(t.width / 2 + 0.145) > EPS and ground_at(t.width / 2 + 0.155) <= EPS
            if not gap:
                break
    require(gap, "0.150 mm coplanar ground gaps")
    for j in range(6):
        for side in (-1, 1):
            q = coord(3.5 + 0.75 * j, side * 0.53)
            if any(
                v.lo == 0 and v.hi == 7 and v.size == 0.4 and v.drill == 0.2 and math.dist(q, v.xy) <= 0.005 + EPS
                for v in ground.vias
            ):
                row["fence_vias"] += 1
    require(row["fence_vias"] >= 12, "missing ground fence vias")
    row.update(taper_ok=bool(taper), gap_ok=bool(gap))
    return row


def sections(bus):
    for pair in bus["diff_pairs"]:
        p, n = pair["net_p"], pair["net_n"]
        yield p, n
        if p.startswith("DRAM"):
            yield p[:-1] + "t_B", n[:-1] + "c_B"
        elif p.startswith("CSI"):
            yield "AP_" + p, "AP_" + n
        elif p.startswith("BB_USB3_"):
            yield "USB30_SS" + p[-4:-2] + "P", "USB30_SS" + p[-4:-2] + "N"
            yield "M2_SS_" + p[-4:], "M2_SS_" + n[-4:]
        elif p == "BB_USB_DP":
            yield "AP_" + p, "AP_" + n
            yield "TYPEC0_USB20_OTG_DP", "TYPEC0_USB20_OTG_DM"


ER = (4.1, 4.4, 4.3, 4.4, 4.3, 4.4, 4.1)


def field_z(layer, width, gap=None, thickness=0.035):
    """Odd-mode half-section. Solve div(epsilon grad V)=0 twice.

    A grounded mirror at x=0 represents the opposite trace at -1 V.
    For the single-line benchmark use a symmetry (zero flux) boundary
    through the centre instead. Flux through each face uses the two
    adjacent half-cell permittivities. Energy gives capacitance per m.
    """
    outer = layer in (0, 7)
    left = 0 if gap is None else gap / 2
    right = left + (width / 2 if gap is None else width)
    if outer:
        bottom, top = -DIELECTRIC[0], 1.6
        interfaces = [bottom, 0., top]
        er = [ER[0], 1.]
    else:
        # In1 and In6 are the reference planes. At the unused routing
        # levels continue the adjacent prepreg through the copper void.
        bottom = float(Z[1] + 0.035 - Z[layer])
        top = float(Z[6] - Z[layer])
        interfaces = [bottom, *[float(Z[i]) - float(Z[layer]) for i in range(2, 6)], top]
        er = ER[1:6]

    def mesh(points):
        nodes = []
        for a, b in zip(points, points[1:]):
            if b - a < 1e-10:
                continue
            # Geometrically graded towards metal corners and interfaces.
            n = math.ceil(math.log1p((b-a)*0.5*0.18/0.0012)/math.log(1.18))
            x = np.expm1(np.arange(n+1)*math.log(1.18))
            x *= (b-a)/(2*x[-1])
            nodes.extend(a+x[:-1])
            nodes.extend(b-x[:0:-1])
        return np.array([*nodes, points[-1]])

    x = mesh([0., left, right, right + 2.5])
    y = mesh(sorted([*interfaces, thickness]))
    dx, dy = np.diff(x), np.diff(y)
    eps = np.array(er)[np.searchsorted(interfaces, (y[1:]+y[:-1])/2)-1]
    X, Y = np.meshgrid(x, y)
    metal = (X >= left-EPS) & (X <= right+EPS) & (Y >= -EPS) & (Y <= thickness+EPS)
    free = ~(metal | (Y == bottom) | (Y == top) | ((X == 0) & (gap is not None)))
    ids = np.arange(X.size).reshape(X.shape)
    a = np.r_[ids[:, :-1].ravel(), ids[:-1].ravel()]
    b = np.r_[ids[:, 1:].ravel(), ids[1:].ravel()]

    def capacitance(e):
        def dual(w):
            return (np.r_[0., w]+np.r_[w, 0.])/2
        weights = np.r_[np.outer(dual(dy*e), 1/dx).ravel(), np.outer(e/dy, dual(dx)).ravel()]
        matrix = coo_matrix((np.r_[weights, weights, -weights, -weights],
                             (np.r_[a,b,a,b], np.r_[a,b,b,a])), shape=(X.size, X.size)).tocsc()
        v = metal.ravel().astype(float)
        u = free.ravel()
        v[u] = splu(matrix[u][:, u]).solve(-(matrix @ v)[u])
        return 8.8541878128e-12 * float(weights @ (v[a]-v[b])**2)

    # Single conductor has two symmetric halves. Differential Z = 2 Zodd.
    return (0.5 if gap is None else 2) / (299792458 * math.sqrt(capacitance(eps)*capacitance(1.)))


@lru_cache(None)
def benchmark():
    # Hammerstad-Jensen, zero-thickness microstrip with w/h=2.
    u, e = 2., ER[0]
    a = 1 + math.log((u**4+(u/52)**2)/(u**4+0.432))/49 + math.log1p((u/18.1)**3)/18.7
    b = 0.564*((e-0.9)/(e+3))**0.053
    eff = (e+1)/2 + (e-1)/2*(1+10/u)**(-a*b)
    f = 6+(2*math.pi-6)*math.exp(-(30.666/u)**0.7528)
    hj = 59.95849 * math.log(f/u+math.sqrt(1+(2/u)**2))/math.sqrt(eff)
    fd = field_z(0, u*DIELECTRIC[0], thickness=0.)
    if abs(fd/hj-1) > .03:
        raise ValueError("Hammerstad benchmark outside 3%")
    return dict(hammerstad_ohm=hj, fd_ohm=fd)


@lru_cache(None)
def estimate_z(layer, width, gap):
    return None if layer in (1, 6) else field_z(layer, width, gap)


def coupled(first, second):
    """Union same-layer parallel projections. Crossings do not count as coupling."""
    length = 0.0
    geometry = set()
    for t in first:
        if not t.length:
            continue
        x, y = t.a
        dx, dy = (t.b[0] - x) / t.length, (t.b[1] - y) / t.length
        spans = []
        for u in second:
            if t.layer != u.layer:
                continue
            ax, ay = u.a[0] - x, u.a[1] - y
            bx, by = u.b[0] - x, u.b[1] - y
            # Endpoints are rounded to 0.1 µm. Bound total normal
            # displacement across the overlap, even for long trunks.
            if abs((bx - ax) * dy - (by - ay) * dx) > 0.00025:
                continue
            pitch = abs(ax * dy - ay * dx)
            gap = pitch - (t.width + u.width) / 2
            if pitch > 0.4 + EPS or gap < 0.075 - EPS:
                continue
            a, b = sorted((ax * dx + ay * dy, bx * dx + by * dy))
            a, b = max(0.0, a), min(t.length, b)
            if b - a > EPS:
                spans.append((a, b))
                geometry.add((t.layer, t.width, u.width, round(gap, 6)))
        last = 0.0
        for lo, hi in sorted(spans):
            length += max(0.0, hi - max(last, lo))
            last = max(last, hi)
    return length, geometry


def transitions(p, n, ground):
    # Require a one-to-one matching by actual span and position. The
    # 0.40 mm trace pitch need not be maintained inside a 0.40 mm via land.
    matches = {}

    def pair(i, seen):
        x = p[i]
        for j, y in enumerate(n):
            if j in seen or (x.lo, x.hi) != (y.lo, y.hi) or math.dist(x.xy, y.xy) > 1.0 + EPS:
                continue
            seen.add(j)
            if j not in matches or pair(matches[j], seen):
                matches[j] = i
                return True
        return False

    matched = len(p) == len(n) and all(pair(i, set()) for i in range(len(p)))
    missing = sum(
        not any(g.lo <= v.lo and g.hi >= v.hi and math.dist(g.xy, v.xy) <= 1.0 + EPS for g in ground)
        for v in p + n
    )
    return matched, missing


def check_pair(b, bus, p, n):
    plus, minus = b.nets[p], b.nets[n]
    cp, geometry = coupled(plus.traces, minus.traces)
    cn, _ = coupled(minus.traces, plus.traces)
    uncoupled = max(plus.length - cp, minus.length - cn)
    skew = 6 * abs(plus.length - minus.length)
    matched, missing = transitions(plus.vias, minus.vias, b.nets["GND"].vias)
    b.check(
        plus.length and minus.length and uncoupled <= bus["max_uncoupled_mm"] + EPS,
        "M2C-4",
        f"{p}/{n} {uncoupled:.3f} mm uncoupled, limit {bus['max_uncoupled_mm']}",
    )
    b.check(matched and not missing, "M2C-4", f"{p}/{n} via match={matched}, {missing} missing returns")
    b.check(skew <= min(0.91, bus["max_skew_ps"]) + EPS, "M2C-4", f"{p}/{n} skew {skew:.4f} ps")
    impedances = []
    for layer, w1, w2, gap in sorted(geometry):
        z = estimate_z(layer, w1, gap)
        impedances.append(dict(layer=LAYERS[layer], widths_mm=[w1, w2], gap_mm=gap, z_diff_ohm=z))
    # Compare unrounded field solutions, including all coupled bends.
    ok = impedances and all(
        r["widths_mm"][0] == r["widths_mm"][1]
        and r["z_diff_ohm"] is not None
        and abs(r["z_diff_ohm"] / bus["z0_ohm"] - 1) < .10
        for r in impedances
    )
    b.check(ok, "M2C-4", f"{p}/{n} width/gap not matched to {bus['z0_ohm']} ohm")
    return dict(
        bus=bus["bus_id"],
        net_p=p,
        net_n=n,
        p_mm=plus.length,
        n_mm=minus.length,
        coupled_p_mm=cp,
        coupled_n_mm=cn,
        uncoupled_mm=uncoupled,
        skew_ps=skew,
        max_uncoupled_mm=bus["max_uncoupled_mm"],
        matched_vias=matched,
        missing_returns=missing,
        target_ohm=bus["z0_ohm"],
        geometries=impedances,
    )


def check_dram(b, name, strobe):
    data = b.nets[name].length
    lengths = [b.nets[s].length for s in strobe]
    delta = max(abs(data - v) for v in lengths)
    b.check(data and min(lengths) and delta <= 2.5 + EPS, "M2C-4", f"{name} DQS mismatch {delta * 6:.3f} ps")
    return dict(data_mm=data, strobe=strobe, strobe_mm=lengths, worst_skew_ps=delta * 6)


def check_buses(b, intent, wired):
    buses = intent["high_speed_buses"]
    pairs = [check_pair(b, bus, p, n) for bus in buses for p, n in sections(bus)]
    b.check(
        len({bus["bus_id"] for bus in buses}) == 7 and len({r["net_p"] for r in pairs}) == 32,
        "M2C-4",
        "expected 7 buses and 32 unique sections",
    )
    data, absent = {}, []
    for ch in (0, 1):
        for side in ("A", "B"):
            base = f"DRAM_CH{ch}_"
            for byte in (0, 1):
                strobe = [base + f"DQS{byte}_" + leg for leg in (("P", "N") if side == "A" else ("t_B", "c_B"))]
                for i in range(byte * 8, byte * 8 + 8):
                    name = base + f"DQ{i}_{side}"
                    if i % 8 in (0, 7):
                        data[name] = check_dram(b, name, strobe)
                    else:
                        absent.append(name)
                name = base + f"DMI{byte}_{side}"
                data[name] = check_dram(b, name, strobe)
    check_capture(b, data, absent, wired)
    spreads = mipi_spread(b, pairs)
    b.results.update(pairs=pairs, dram=data, benchmark=benchmark(), mipi_ps=spreads)


def mipi_spread(b, pairs):
    spreads = {}
    for name in ("disp_dsi0", "cam_csi0"):
        lanes = defaultdict(float)
        for pair in pairs:
            if pair["bus"] == name:
                lanes[pair["net_p"].removeprefix("AP_")] += (pair["p_mm"]+pair["n_mm"])/2
        spreads[name] = 6 * (max(lanes.values()) - min(lanes.values()))
        b.check(len(lanes) == 3 and spreads[name] <= 10, "M2R2-3", f"{name} spread {spreads[name]:.4f} ps")
    return spreads


def check_capture(b, data, absent, wired):
    pattern = r"DRAM_CH[01]_(?:DQ|DMI)\d+_[AB]"
    actual = {name for name, c in b.nets.items() if re.fullmatch(pattern, name) and (c.pads or c.traces)}
    expected = set(data)
    b.check(len(data) == 24 and expected == actual == set(wired), "M2C-4", "representative DQ/DMI set mismatch")
    for name, pins in wired.items():
        b.check(len(pins) == 2 and pins == {p.name for p in b.nets[name].pads}, "M2C-4", name + " pin mismatch")
    b.results.update(
        uncaptured_representative_dq_count=len(absent), missing_dq=absent, uncaptured_gate="ADR 0008 §3 #1"
    )


def audit(text, intent):
    b = Board(text)
    check_bucks(b)
    check_pmic_parts(b)
    check_coupon(b)
    b.results["rf"] = {r: launch(b, r, n) for r, n in (("J10", "RF_WIFI_50OHM"), ("J11", "RF_GNSS_50OHM"))}
    check_sense(b)
    inputs, wired = defaultdict(set), defaultdict(set)
    components = json.loads(NETLIST.read_text())["components"]
    check_open_drains(b, intent, pin_directions(INTENT.parent / "truths"), components,
                      json.loads((INTENT.parent / "bom-revb.yaml").read_text()))
    check_button(b, json.loads((INTENT.parent / "stage-a-revb-audit.json").read_text())["ec_button"])
    for component in components:
        for pin in component["pins"]:
            net = pin["net"]
            name = component["refdes"] + "." + pin["pad_num"]
            if pin["etype"] == "power_in":
                inputs[net].add(name)
            if re.fullmatch(r"DRAM_CH[01]_(?:DQ|DMI)\d+_[AB]", net):
                wired[net].add(name)
    check_rails(b, intent, inputs)
    sys_exit(b)
    check_ampacity(b)
    check_feeds(b)
    check_buses(b, intent, wired)
    check_passives(b)
    return dict(
        source_pcb_sha256=b.sha,
        method="35 um Cu, 1.72e-8 ohm m. Ideal contacts and filled polygon supernodes. "
        "Distributed pad burst and shorted-sink lower bound. Copper only, excluding series devices. "
        "IPC-2221 20 C screening, 20/25 um micro/mechanical plating. "
        "Parallel coupling, 2D FD nominal impedance with ideal In1/In6 planes. SI sign-off open. "
        "Via match and return search radius 1 mm. L_BB edge gaps, 25 um pour mesh and IPC-2152 Fig 5-2.",
        worst_kcl_a=max((g.residual for g in b.graphs.values()), default=0.0),
        **b.results,
        errors=b.errors,
        passed=not b.errors,
    )


def measured_paths(report):
    """In-memory verifier input, including negative cases. Never publish a failed export."""
    return [dict(rail_id=n, r_path_mohm=r["r_eff_mohm"]) for n, r in report["rails"].items()]


def pdn_models(report):
    if not report["passed"] or len(report["rails"]) != 22:
        raise ValueError("PDN export blocked by copper audit")
    return measured_paths(report)


def self_test():
    """Known analytical circuits and valid geometries followed by single changes."""
    import copy
    from dataclasses import replace

    tests = []

    def expect(ok, name):
        if not ok:
            raise ValueError("self-test failed: " + name)
        tests.append(name)

    def fixture():
        b = Board.__new__(Board)
        b.nets = defaultdict(Copper)
        b.pads, b.graphs, b.results, b.courtyards, b.land_shapes = {}, {}, {}, {}, {}
        b.errors = []
        return b

    def pad(name, xy, net="N"):
        return Pad(name, net, xy, (0.2, 0.2), "circle", (0,))

    a, z = pad("A.1", (0.0, 0.0)), pad("Z.1", (10.0, 0.0))
    trace = Trace(a.xy, z.xy, 0.1, 0)
    test = Copper([a, z], [trace])
    result = Network(test).solve([a.name], [z.name], [2.5])
    expect(abs(result["worst_mohm"] - 100 * SHEET) < 1e-9 and result["kcl_a"] < 1e-9, "100 squares and KCL")
    expect(len(result["overloads"]) == 1, "narrow VBUS rejected")
    wide = Network(Copper([a, z], [replace(trace, width=1.0)])).solve([a.name], [z.name], [2.5])
    expect(not wide["overloads"], "wide VBUS")
    # Six independent via barrels between two equipotential filled sheets.
    box = np.array([[-1.0, -1.0], [11.0, -1.0], [11.0, 1.0], [-1.0, 1.0]])
    vias = [Via((i + 1.0, 0.0), 0.2, 0.1, 0, 1, True) for i in range(6)]
    array = Copper([a, replace(z, layers=(1,))], vias=vias, fills=[Polygon(layer, box) for layer in (0, 1)])
    multi = Network(array).solve([a.name], [z.name], [2.5])
    expect(not multi["overloads"] and multi["worst_mohm"] > 0, "filled sheets and parallel vias")
    array.vias = vias[:1]
    single = Network(array).solve([a.name], [z.name], [2.5])
    expect(
        single["overloads"] and abs(single["worst_mohm"] / multi["worst_mohm"] - 6) < EPS,
        "removed power array rejected",
    )
    other = replace(z, layers=(1,))
    via = Via(z.xy, 0.2, 0.1, 0, 1, True)
    dc = Network(Copper([a, other], [replace(trace, width=1.0)], [via])).solve([a.name], [z.name], [2.5])
    expect(len(dc["overloads"]) == 1 and "via" in dc["overloads"][0]["path"], "single microvia rejected")
    try:
        Network(Copper([a, other], [trace])).solve([a.name], [z.name])
    except ValueError as exc:
        expect("open" in str(exc), "unconnected layers rejected")
    else:
        raise ValueError("shorted disjoint layers")
    poly = Polygon(0, np.array([[0.0, 0.0], [0.0, 5.0], [5.0, 5.0], [5.0, 0.0]]))
    expect(
        poly.distance((1.0, 1.0)) == 0 and abs(poly.distance((5.09, 2.0)) - 0.09) < EPS,
        "polygon interior and edge",
    )
    side = pad("Z.2", (0.0, 10.0))
    parallel = Network(Copper([a, z, side], [trace, replace(trace, b=side.xy)])).solve(
        [a.name], [z.name, side.name]
    )
    expect(abs(parallel["shorted_mohm"] - 50 * SHEET) < EPS, "parallel receiver bound")

    distributed = Network(Copper([a, z, side], [trace, replace(trace, b=side.xy)])).solve(
        [a.name], [z.name, side.name], [0.25, 0.75]
    )
    expect(
        abs(distributed["pad_drop_mv"][side.name] - 75 * SHEET) < EPS
        and abs(distributed["pad_drop_mv"][z.name] - 25 * SHEET) < EPS,
        "unequal loads differ from shorted-sink bound",
    )
    loads = sink_loads("VSYS_NVDC", ["U9.7", "U5.1", "U5.7", "U29.10"], 7.2, set())
    expect(list(loads.values()) == [5.14, 1, 1, 0.55], "VSYS simultaneous load and VCC split")
    loads = sink_loads("1V8_AON", ["U51.1", "U51.2", "U53.2", "U53.8"], 0.772, {"U53.8"})
    expect(list(loads.values()) == [0.0775, 0.0775, 0.0, 0.617], "U51 split, logic strap unloaded")

    # Both pin drops must be checked. The low-resistance pin can make the
    # shorted lower bound look good even with an overloaded branch.
    b = fixture()
    b.nets["N"] = Copper([a, z, side], [trace, replace(trace, b=side.xy, width=1.0)])
    rail = dict(rail_id="N", source_ref="A", sinks=["Z"], v_nom_v=1.0, load_ma_burst=1000.0, max_ir_drop_pct=2.0)
    check_rails(b, dict(power_rails=[rail]))
    row = b.results["rails"]["N"]
    expect(
        row["shorted_drop_pct"] < 2 < row["max_pad_drop_pct"] and any("N max_pad_drop_pct" in e for e in b.errors),
        "distributed failure despite low bound",
    )
    expect(abs(row["r_eff_mohm"] - 50 * SHEET) < EPS, "worst loaded pad sets measured EE resistance")
    b = fixture()
    check_rails(b, dict(power_rails=[dict(VBUS, sinks=["power.charger.U6"])]))
    expect(any("VBUS_USB_C sinks" in e for e in b.errors), "missing VBUS monitor rejected")

    b = fixture()
    b.nets["VDD_MIC_1V8"].pads = [pad("TP12.1", (1, 0))]
    expect(
        bind_sinks(b, "VDD_MIC_1V8", ["audio.trrs_jack.J8"], {}) == ["TP12.1"] and not b.errors,
        "microphone breakout",
    )
    b.nets["VDD_MIC_1V8"].pads.clear()
    bind_sinks(b, "VDD_MIC_1V8", ["audio.trrs_jack.J8"], {"missing_sinks": []})
    expect(any("TP12" in e for e in b.errors), "missing microphone breakout rejected")
    for name, refs, links in [
        ("1V8_AON", ["power.charger.U6"], [("R42", "U6.5", "EC_I2C1_SCL"), ("R43", "U6.6", "EC_I2C1_SDA")]),
        (
            "VDD_BB_1V8_SW",
            [
                "radio.baseband.U4",
                "audio.bb_pcm_iso.U44",
                "security.bb_tpr_sup.U54",
                "security.bb_pwr_off_buf.U52",
            ],
            [("R_WAKE_PU", "U4.23", "BB_WAKE_ON_WAN_N"), ("R_WDIS_PU", "U4.8", "BB_W_DISABLE1_N")],
        ),
    ]:
        b = fixture()
        for r, pin, n in links:
            for key, net in [(r + ".1", name), (r + ".2", n), (pin, n)]:
                b.pads[key] = pad(key, (0, 0), net)
        b.nets[name].pads = [pad(k, (0, 0), name) for k in ("U5.20", "J3.3", "U44.14", "U54.5", "U52.5")]
        bind_sinks(b, name, refs, {"missing_sinks": []})
        expect(not b.errors, name + " pull-up binding")
        del b.pads[pin]
        bind_sinks(b, name, refs, {"missing_sinks": []})
        expect(any("pull-up" in e for e in b.errors), name + " broken pull-up rejected")

    def rf(layer=0, width=0.12, aperture=2.42):
        b = fixture()
        name = "RF_WIFI_50OHM"
        p = replace(pad("J10.1", (0.0, 0.0), name), drill=1.4)
        b.pads[p.name] = p
        b.land_shapes["J10"] = {0: ("circle", 1.9, 1.9), 7: ("circle", 1.8, 1.8)}
        taper = np.array([[0.82, 0.42], [1.17, 0.27], [2.15, 0.27], [2.65, 0.06]])
        b.nets[name] = Copper(
            [p],
            [Trace((2.65, 0.0), (8.0, 0.0), width, layer)],
            fills=[Polygon(0, np.vstack([taper, taper[::-1] * [1, -1]]))],
        )
        ground = b.nets["GND"]
        for layer in (1, 4, 5, 6, 7):
            ground.fills.append(Polygon(layer, np.array([[aperture, -2], [aperture, 2], [9, 2], [9, -2]])))
        for s in (-1, 1):
            ground.fills.append(
                Polygon(
                    0, np.array([[1.5, 0.42], [2.15, 0.42], [2.65, 0.21], [9, 0.21], [9, 2], [1.5, 2]]) * [1, s]
                )
            )
            ground.vias.extend(Via((3.5 + 0.75 * j, s * 0.53), 0.4, 0.2, 0, 7) for j in range(6))
        launch(b, "J10", name)
        return " ".join(b.errors)

    expect(not rf(), "nominal coupon")
    expect("F.Cu" in rf(layer=3), "inner RF rejected")
    expect("width" in rf(width=0.08), "0.08 mm RF rejected")
    expect("antipad" in rf(aperture=0.85), "0.85 mm antipad rejected")

    b = fixture()
    bus = dict(bus_id="test", z0_ohm=90, max_uncoupled_mm=1.0, max_skew_ps=5.0)
    b.nets["P"].traces = [replace(trace, width=0.106)]
    b.nets["N"].traces = [Trace((0.0, 0.241), (10.0, 0.241), 0.106, 0)]
    check_pair(b, bus, "P", "N")
    expect(not b.errors, "nominal 90 ohm pair")
    b.nets["N"].traces[0] = replace(b.nets["N"].traces[0], layer=3)
    check_pair(b, bus, "P", "N")
    expect(any("uncoupled" in e for e in b.errors), "equal length layer swap rejected")
    b.errors.clear()
    b.nets["DQ"].traces = [trace]
    check_dram(b, "DQ", ["P", "N"])
    expect(not b.errors, "matched DQ")
    b.nets["DQ"].traces.append(replace(trace, a=(10.0, 0.0), b=(20.0, 0.0)))
    check_dram(b, "DQ", ["P", "N"])
    expect(any("DQS mismatch" in e for e in b.errors), "DQ +10 mm rejected")

    b = fixture()
    wired = {}
    for channel in range(2):
        for side in ("A", "B"):
            for suffix in ("DQ0", "DQ7", "DQ8", "DQ15", "DMI0", "DMI1"):
                name = f"DRAM_CH{channel}_{suffix}_{side}"
                wired[name] = {"U1.1", "U21.1"}
                b.nets[name].pads = [pad(k, (0, 0), name) for k in wired[name]]
    absent = [
        f"DRAM_CH{ch}_DQ{i}_{side}"
        for ch in range(2)
        for side in ("A", "B")
        for i in range(16)
        if i % 8 not in (0, 7)
    ]
    check_capture(b, wired, absent, wired)
    expect(not b.errors and b.results["uncaptured_representative_dq_count"] == 48, "24 wired, 48 disclosed")
    b.nets["DRAM_CH1_DQ15_B"].pads.clear()
    check_capture(b, wired, absent, wired)
    expect(any("pin mismatch" in e for e in b.errors), "lost wired DQ rejected")

    def vcap(x):
        b = fixture()
        pins = [pad("U3.30", (0.0, 0.0)), pad("C_U3_VCAP.1", (x, 0.0))]
        b.pads = {p.name: p for p in pins}
        b.nets["N"] = Copper(pins, [Trace(pins[0].xy, pins[1].xy, 0.25, 0)])
        check_passives(b)
        return [e for e in b.errors if "VCAP" in e]

    expect(not vcap(1.0), "nearby VCAP")
    expect(any("mm >" in e for e in vcap(6.0)), "VCAP +5 mm rejected")

    def switch_fixture(y=7.6, width=4.2, offset=0, count=5, inner=4.2, neck=0.5, length=0.1, drill=0.30):
        b = fixture()
        b.courtyards = {"U9": rectangle((0, 0), (5.9, 4)), "L_BB": rectangle((offset, y), (11.5, 11))}
        for i, sign in ((1, -1), (2, 1)):
            net = f"BB_SW{i}"
            for key, xy, size in [
                (f"U9.{6 + 2 * i}", (2.0 * sign, 0), (0.25, 3.4)),
                (f"L_BB.{i}", (offset + 4 * sign, y), (2.6, 4.5)),
            ]:
                b.pads[key] = Pad(key, net, xy, size, "rect", (0,))
            # One filled contour including a rectangular throat and flare.
            center = 2.0
            left, right = 0.1, 0.1 + width
            low, high = center - neck / 2, center + neck / 2
            edge = 1.7 + length
            xy = np.array([(low, -1.7), (high, -1.7), (high, edge), (right, edge),
                           (right, y + 1), (left, y + 1), (left, edge), (low, edge)]) * [sign, 1]
            c = b.nets[net]
            c.fills = [Polygon(0, xy), Polygon(2, rectangle((2 * sign, 4.5), (inner, 5)))]
            c.vias = [Via((sign * (0.85 + j * 0.7), h), 0.5, drill, 0, 7)
                      for h in (2.6, 6.2) for j in range(count)]
            if count == 1:
                c.vias = [Via((0.6 * sign, 2.6), 0.2, 0.1, 0, 1, True)]
        check_switch(b)
        return " ".join(b.errors)

    sheet = switch_pour([rectangle((0, 0), (5, 3))], rectangle((-2, 0), (1, 3)), rectangle((2, 0), (1, 3)))
    expect(abs(sheet["front_mohm"] / SHEET - 1) < 0.01 and sheet["cut_mm"] == 3, "one square F.Cu pour")
    expect(not switch_fixture(), "L_BB edge geometry and wide sheet")
    expect("courtyard" in switch_fixture(y=7.4), "L_BB overlap rejected")
    expect("courtyard" in switch_fixture(y=8.6), "L_BB courtyard gap rejected")
    expect("edge gap" in switch_fixture(offset=4), "L_BB pad gap rejected")
    expect("microvia" in switch_fixture(count=1), "single microvia rejected")
    expect("arrays" in switch_fixture(count=3), "three-via bank rejected")
    expect("via array IPC" in switch_fixture(drill=0.2), "under-rated via arrays rejected")
    expect("pour" in switch_fixture(inner=1.9), "thin inner pour rejected")
    expect("beyond 1 mm" in switch_fixture(length=1.1), "long narrow escape rejected")
    expect("neck rise" in switch_fixture(neck=0.075, length=0.85), "hot short escape rejected")
    expect("IPC-2152" in switch_fixture(width=2.8), "undersized continuous switch pour rejected")
    expect(ipc2152(2.9) < 5.14 < ipc2152(3.0), "20 C IPC-2152 width boundary")
    for angle in (0, 90, 180, 270):
        lands = [
            Pad(str(i), str(i), transform((5, 7), angle, (x, 0)), (w, 3.4), "rect", (0,), angle)
            for i, (x, w) in enumerate(((-1.04, 0.25), (-0.54, 0.25), (0, 0.33)))
        ]
        width = switch_exit_mm(lands[1], lands[0], lands[2])
        expect(abs(width - 0.6) < EPS and ipc2152(2 * width) < 5.14, f"RYQ two exits at {angle} degrees")
    sheets = [
        rectangle((0, 0), (0.6, 4)),
        rectangle((0, -3), (4, 2.05)),
        rectangle((0, 3), (4, 2.05)),
        rectangle((1.75, 0), (0.5, 7)),
    ]
    optimistic = switch_pour(sheets, rectangle((0, 0), (0.25, 3.4)), sheets[-1])
    expect(
        abs(optimistic["cut_mm"] - 1.2) < EPS and optimistic["front_mohm"] < 5 and optimistic["ampacity_a"] < 5.14,
        "low resistance two-ended RYQ neck fails ampacity",
    )

    def kelvin(x):
        b = fixture()
        n = "VDD_USB3_PHY_0V85"
        points = [pad("FB_J36.2", (0.0, 0.0), n), pad("U1.J36", (10.0, 0.0), n), pad("R_U51_FB_UP.1", (x, 2.0), n)]
        b.nets[n] = Copper(points, [trace, Trace((x, 0.0), (x, 2.0), 0.1, 0)])
        check_sense(b)
        return b.results["sense"]["J36"]["post_sense_mohm"]

    expect(abs(kelvin(10.0)) < EPS and kelvin(0.0) > 25.0, "Kelvin tap at load vs source")

    b = fixture()
    for i, (pins, rail, _) in BUCKS.items():
        sw = f"U5_SW{i}"
        part = f"L_BUCK{i}"
        points = [pad(f"U5.{p}", (0.0, 0.0), sw) for p in pins] + [pad(part + ".1", (1.0, 0.0), sw)]
        b.nets[sw] = Copper(points, [Trace((0.0, 0.0), (1.0, 0.0), 1.5, 0)])
        b.pads.update({p.name: p for p in points})
        b.pads[part + ".2"] = pad(part + ".2", (3.0, 0.0), rail)
        for k in VCC[i]:
            b.pads[f"U5.{k}"] = pad(f"U5.{k}", (0.,0.), "VSYS_NVDC")
        key = f"U5.{VOUT[i]}"
        b.pads[key] = pad(key, (4.,0.), rail)
        if i in FB:
            key = f"U5.{FB[i]}"
            b.pads[key] = pad(key, (4.,0.), f"PMIC_FB{i}")
    for k in ("U5.20", "C26.1", "C26.2"):
        b.pads[k] = pad(k, (0.0, 0.0), "GND" if k == "C26.2" else "PMIC_VCCIO_1V8")
    check_bucks(b)
    expect(not b.errors, "seven switch nodes")
    for n in (44,49,47):
        key = f"U5.{n}"
        bad = copy.deepcopy(b)
        bad.pads[key] = replace(bad.pads[key], net="NC")
        check_bucks(bad)
        expect(any(key in e for e in bad.errors), f"{key} disconnected")
    old = fixture()
    old.nets["USB30_SSRXP"] = Copper([], [Trace((0.,0.),(10.,0.),.244,4)])
    old.nets["USB30_SSRXN"] = Copper([], [Trace((0.,.32),(10.,.32),.244,4)])
    check_pair(old, dict(bus_id="bb_usb3",max_uncoupled_mm=1,max_skew_ps=10,z0_ohm=90),
               "USB30_SSRXP","USB30_SSRXN")
    expect(62 < estimate_z(4,.244,.076) < 67 and any("width/gap" in e for e in old.errors),
           "legacy 64 ohm USB30_SSRX rejected")
    pairs = [dict(bus=bus,net_p=name,p_mm=length,n_mm=length)
             for bus in ("disp_dsi0","cam_csi0") for name,length in (("CLK",10),("D0",10),("D1",12))]
    old = fixture()
    mipi_spread(old,pairs)
    expect(len(old.errors)==2,"both MIPI lane spreads rejected")
    b.pads["U5.20"] = replace(b.pads["U5.20"], net="1V8_AON")
    check_bucks(b)
    expect(any("L_BUCK8" in e for e in b.errors), "PLDO6 and BUCK8 output short rejected")
    b.pads["U5.45"] = replace(b.pads["U5.45"], net=BUCKS[5][1])
    check_bucks(b)
    expect(any("L_BUCK5" in e for e in b.errors), "direct SW-to-rail rejected")
    # Mutate the captured board in memory so the test includes the
    # real spreading tab, which an ideal equipotential would short.
    real = Board(PCB.read_text())
    check_bucks(real)
    check_pmic_parts(real)
    sys_exit(real)
    expect(not real.errors, "populated D19 board and SYS exit")
    revision = pin_directions(INTENT.parent / "truths")
    components = json.loads(NETLIST.read_text())["components"]
    intent = json.loads(INTENT.read_text())
    bom = json.loads((INTENT.parent / "bom-revb.yaml").read_text())
    button = json.loads((INTENT.parent / "stage-a-revb-audit.json").read_text())["ec_button"]

    def controls(spec=button):
        real.errors.clear()
        check_open_drains(real, intent, revision, components, bom)
        check_button(real, spec)
        check_pmic_parts(real)
        return "\n".join(real.errors)

    pu = "R_PMIC_RESETB_PU"
    expect(not controls() and real.results["open_drain_pullups"]["U5.40"] == [pu],
           "D20 fitted reset pull-up and BAS70WS qualification budgets")
    pad1 = real.pads.pop(pu + ".1")
    pad2 = real.pads.pop(pu + ".2")
    expect("U5.40 PMIC_RESETB open_drain" in controls(), "floating PMIC reset rejected")
    real.pads[pad2.name] = pad2
    real.pads[pad1.name] = replace(pad1, net="GND")
    expect("U5.40 PMIC_RESETB open_drain" in controls(), "grounded reset pull-up rejected")
    real.pads[pad1.name] = pad1
    real.parts[pu] = ("10k", True)
    expect("U5.40 PMIC_RESETB open_drain" in controls(), "DNP reset pull-up rejected")
    real.parts[pu] = ("10k", False)
    for net in ("PMIC_RESETB", "PMIC_VCCIO_1V8"):
        traces = real.nets[net].traces
        real.nets[net].traces = []
        real.graphs.pop(net, None)
        expect(f"M2R3-1 U5.40 {net} open" in controls(), f"cut {net} pull-up copper rejected")
        real.nets[net].traces = traces
        real.graphs.pop(net, None)
    bias = next(row for row in bom["lines"] if "R43" in row["refdes"])
    bias["dnp"] = True
    expect("U27.6 EC_I2C1_SDA open_drain" in controls(), "DNP shared I2C pull-up in BOM rejected")
    bias["dnp"] = False
    revision["RK806S-5"]["40"] = "bidir"
    expect("RK806S-5.40 must retain frozen direction open_drain" in controls(), "reset direction drift rejected")
    revision["RK806S-5"]["40"] = "open_drain"
    pl = real.pads["U5.20"]
    real.pads[pl.name] = replace(pl, net="1V8_AON")
    expect("PLDO6 domain isolation" in controls(), "U5.20 directly tied to 1V8_AON rejected")
    real.pads[pl.name] = pl
    real.parts["D_EC_BTN"] = ("PMEG2020AEA", False)
    expect("M2R3-2" in controls(), "high-leakage PMEG2020AEA on EC side rejected")
    real.parts["D_EC_BTN"] = ("BAS70WS", False)
    for field, value, message in [("ir_max_ua_4p5v_85c", 29, "hot leakage"),
                                  ("vf_max_v_0p2ma_minus40c", .41, "cold forward")]:
        bad = copy.deepcopy(button)
        bad["qualification_required"][field] = value
        expect(message in controls(bad), message + " budget exceeded")
    k, a = (real.pads["D_EC_BTN." + n] for n in "12")
    real.pads[k.name], real.pads[a.name] = replace(k, net=a.net), replace(a, net=k.net)
    expect("D_EC_BTN require fitted" in controls(), "reversed EC button diode rejected")
    real.pads[k.name], real.pads[a.name] = k, a
    for i in BUCKS:
        cap = real.pads[f"C_BUCK{i}_IN.1"]
        real.pads[cap.name] = replace(cap, xy=(0, 0))
        expect("N3-1 " + cap.name in controls(), f"remote BUCK{i} input rejected")
        real.pads[cap.name] = cap
    expect(not controls(), "D20 control fixtures restored")
    real.parts["C26"] = ("100nF",False)
    check_pmic_parts(real)
    expect(any("C26" in e for e in real.errors), "100 nF PLDO6 rejected")
    real.errors.clear()
    for k in ("U5.4","U5.32"):
        del real.pads[k]
    check_pmic_parts(real)
    expect(any("U5.4 " in e for e in real.errors) and any("U5.32 " in e for e in real.errors),
           "both turn-on inputs open rejected")
    cu = real.nets["VSYS_NVDC_PRE"]
    cu.traces = [replace(t,width=.08) if real.pads["U6.15"].xy in (t.a,t.b) else t for t in cu.traces]
    sys_exit(real)
    expect(any("U6.15 SYS" in e for e in real.errors), "0.08 mm SYS stub rejected")
    real.results["rails"] = {"VDD_MIC_1V8":{"post":{"overloads":[dict(path="test",current_a=.5,limit_a=.4)]}}}
    check_ampacity(real)
    expect(any("unacknowledged" in e for e in real.errors), "unacknowledged overload rejected")
    b = fixture()
    check_rails(b, dict(power_rails=[]))
    expect(any("VBUS_USB_C undeclared" in e for e in b.errors), "missing VBUS intent rejected")
    try:
        pdn_models(dict(passed=False))
    except ValueError:
        expect(True, "failed PDN export refused")
    else:
        raise ValueError("exported failed audit")
    return tests


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--pcb", type=Path, default=PCB)
    args.add_argument("--intent", type=Path, default=INTENT)
    args.add_argument("--json", action="store_true")
    args.add_argument("--self-test", action="store_true")
    args.add_argument("--export-pdn-models", type=Path)
    opt = args.parse_args()
    if opt.self_test:
        if opt.export_pdn_models:
            args.error("self-test does not export measured copper")
        tests = self_test()
        print(json.dumps(dict(passed=True, tests=tests)) if opt.json else f"PASS {len(tests)} copper self-tests")
        return 0
    report = audit(opt.pcb.read_text(), json.loads(opt.intent.read_text()))
    if opt.export_pdn_models:
        if report["passed"]:
            opt.export_pdn_models.write_text(json.dumps(pdn_models(report), indent=2, allow_nan=False) + "\n")
        else:
            print("PDN export blocked by copper audit", file=sys.stderr)
    if opt.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print("Rev B filled copper | ideal filled zones | distributed pad burst")
        for name, row in report["rails"].items():
            if "r_path_mohm" in row:
                print(
                    f"{name:26s} {row['r_path_mohm']:9.3f} mOhm {row['drop_pct']:8.3f}% / "
                    f"{row['max_ir_drop_pct']:.2f}%" + (" (incomplete)" if row["missing_sinks"] else "")
                )
            else:
                print(f"{name:26s} no measurable path")
        for error in report["errors"]:
            print("FAIL", error)
        print(
            f"{'PASS' if report['passed'] else 'FAIL'} {len(report['errors'])} findings, "
            f"max KCL residual {report['worst_kcl_a']:.3g} A"
        )
    return int(not report["passed"])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, IndexError, KeyError, RuntimeError, StopIteration) as exc:
        print(f"Copper audit error: {exc.strerror if isinstance(exc, OSError) else exc}", file=sys.stderr)
        sys.exit(2)
