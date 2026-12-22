#!/usr/bin/env python3
"""Pure-stdlib verification gate for Phase 4a Stage A3 canonical Rev A.1 contracts.

Verifies:
  1. Draft 2020-12 JSON Schema conformance of rev-a-release/{phone-budget,mechanical-contract,electrical-intent}.json
  2. 100% BOM <-> placement-plan.json <-> netlist-spec.json refdes parity (201 parts + 4 M3 mounting holes)
  3. Zero 2D courtyard overlaps across all 201 placements + 4 M3 holes, all within 150x100 mm, Kelvin <= 8 mm
  4. 100% Keepout3D containment (3-field sculta_meta v1.0 shape) + exact J2 <-> sim_tray & RF/switch datum alignment
  5. 100% pin-number/name parity across all 28 PDF-verified ComponentTruth JSONs, zero power/GND swaps,
     exact U25 SR_VLX(28)->L3->VIN_LDO(25)+C70, J12->VBAT_PACK->U6, dual LPDDR4X CH0/CH1, FU-009 AN37/AN38 guard
  6. Coherent 2-state truth-table & net connectivity across all 5 kill switches (SW1..SW5)
  7. Live phone-orch (6/6 verifiers, 0 L1 errors), sec-arch-mcp (4 blob disclosures incl. brcmfmac43455-sdio.bin),
     and dfm-compliance-mcp (0 L1 errors, esd_ports_checked > 0, exposed_datums_checked > 0, microvia ring 0.050 mm),
     plus zero private path leaks.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import generate_phase4a_kicad as gen  # noqa: E402
import validate_schemas as vs  # noqa: E402

CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
REL_DIR = CARRIER_DIR / "rev-a-release"
BOM_LOCK = CARRIER_DIR / "bom.lock.json"
ADR_0008 = REPO_ROOT / "docs" / "adr" / "0008-phase4a-8l-hdi-stackup-and-release-gate.md"

FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\")
BOARD_HALF_X = 75.0
BOARD_HALF_Y = 50.0


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_no_private_paths(paths: list[Path], errors: list[str]) -> None:
    for p in paths:
        if not p.is_file():
            errors.append(f"missing required Stage A3 artifact: {p.relative_to(REPO_ROOT)}")
            continue
        text = p.read_text(encoding="utf-8")
        for tok in FORBIDDEN_PATH_TOKENS:
            if tok in text:
                errors.append(f"private path token {tok!r} leaked into {p.relative_to(REPO_ROOT)}")


def check_schemas(errors: list[str]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    pairs = [
        ("phone-budget.json", "phone-budget.schema.json"),
        ("mechanical-contract.json", "mechanical-contract.schema.json"),
        ("electrical-intent.json", "electrical-intent.schema.json"),
    ]
    loaded: list[dict[str, Any]] = []
    for fname, sname in pairs:
        fpath = REL_DIR / fname
        spath = REPO_ROOT / "schemas" / sname
        inst = json.loads(fpath.read_text(encoding="utf-8"))
        sch = json.loads(spath.read_text(encoding="utf-8"))
        serrs = vs.validate_instance(inst, sch, sch)
        for e in serrs:
            errors.append(f"schema {fname}: {e}")
        loaded.append(inst)
    return loaded[0], loaded[1], loaded[2]


def rects_overlap(a: list[float], b: list[float], eps: float = 1e-6) -> bool:
    return not (a[2] <= b[0] + eps or b[2] <= a[0] + eps or a[3] <= b[1] + eps or b[3] <= a[1] + eps)


def edge_gap(a: list[float], b: list[float]) -> float:
    dx = max(0.0, max(a[0] - b[2], b[0] - a[2]))
    dy = max(0.0, max(a[1] - b[3], b[1] - a[3]))
    return math.hypot(dx, dy)


def check_placement_and_mechanical(
    bom_refs: set[str],
    plan: dict[str, Any],
    mech: dict[str, Any],
    errors: list[str],
) -> None:
    placements = plan.get("placements", [])
    mhs = plan.get("mounting_holes", [])
    plan_refs = [p["refdes"] for p in placements]
    if len(plan_refs) != len(set(plan_refs)):
        errors.append("placement-plan.json contains duplicate refdes")
    plan_ref_set = set(plan_refs)
    if plan_ref_set != bom_refs:
        errors.append(
            f"placement-plan.json BOM mismatch: missing={sorted(bom_refs - plan_ref_set)}, "
            f"extra={sorted(plan_ref_set - bom_refs)}"
        )
    if len(mhs) != 4:
        errors.append(f"placement-plan.json expected 4 mounting holes, got {len(mhs)}")

    # Bounds and zero 2D courtyard overlaps across ALL placements + M3 pads (6.0mm diameter)
    boxes: list[tuple[str, list[float]]] = []
    by_ref: dict[str, dict[str, Any]] = {}
    for mh in mhs:
        cx, cy = float(mh["x_mm"]), float(mh["y_mm"])
        half = float(mh["keepout_d_mm"]) / 2.0
        b = [cx - half, cy - half, cx + half, cy + half]
        boxes.append((mh["refdes"], b))
    for p in placements:
        ref = p["refdes"]
        by_ref[ref] = p
        if not p.get("kicad_footprint"):
            errors.append(f"placement-plan.json {ref} missing kicad_footprint")
        b = [float(v) for v in p["courtyard_bbox_2d_mm"]]
        y_max_lim = 57.55 if ref in ("J9", "J10", "J11") else BOARD_HALF_Y + 1e-6
        if b[0] < -BOARD_HALF_X - 1e-6 or b[2] > BOARD_HALF_X + 1e-6 or b[1] < -BOARD_HALF_Y - 1e-6 or b[3] > y_max_lim:
            errors.append(f"placement-plan.json {ref} courtyard {b} exceeds 150x100 mm board bounds")
        boxes.append((ref, b))

    for i in range(len(boxes)):
        r1, b1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            r2, b2 = boxes[j]
            if rects_overlap(b1, b2):
                errors.append(f"2D courtyard overlap: {r1} {b1} overlaps {r2} {b2}")

    # Kelvin shunt & inductor proximity (<= 8.0 mm pad-to-pad)
    for shunt, pwr_ic, ina_ic in [("RS1", "U6", "U27"), ("RS2", "U9", "U28"), ("RS3", "U5", "U30"), ("RS4", "U5", "U31")]:
        g_pwr = edge_gap(by_ref[shunt]["courtyard_bbox_2d_mm"], by_ref[pwr_ic]["courtyard_bbox_2d_mm"])
        g_ina = edge_gap(by_ref[shunt]["courtyard_bbox_2d_mm"], by_ref[ina_ic]["courtyard_bbox_2d_mm"])
        if g_pwr > 8.0:
            errors.append(f"Kelvin shunt {shunt} too far from {pwr_ic}: {g_pwr:.2f} mm > 8.0 mm")
        if g_ina > 8.0:
            errors.append(f"INA232 {ina_ic} too far from shunt {shunt}: {g_ina:.2f} mm > 8.0 mm")
    for ind, ic in [("L1", "U9"), ("L2", "U29"), ("L3", "U25"), ("L4", "U6")]:
        g = edge_gap(by_ref[ind]["courtyard_bbox_2d_mm"], by_ref[ic]["courtyard_bbox_2d_mm"])
        if g > 8.0:
            errors.append(f"Inductor {ind} too far from {ic}: {g:.2f} mm > 8.0 mm")

    # Keepout3D strict 3-field sculta_meta v1.0 shape + 100% containment of placed footprints
    keepouts = {k["refdes"]: k for k in mech.get("keepouts_3d", [])}
    for k in mech.get("keepouts_3d", []):
        if set(k.keys()) != {"refdes", "bbox_mm", "layer"}:
            errors.append(f"Keepout3D {k.get('refdes')} violates exact 3-field sculta_meta v1.0 shape: {sorted(k.keys())}")
    for ref, p in by_ref.items():
        if ref.startswith(("U", "J", "SW", "D", "L")) or ref == "C11":
            if ref not in keepouts:
                errors.append(f"mechanical-contract.json missing Keepout3D for {ref}")
                continue
            kb = keepouts[ref]["bbox_mm"]
            pb = p["courtyard_bbox_2d_mm"]
            if kb[0] > pb[0] + 1e-6 or kb[1] > pb[1] + 1e-6 or kb[3] < pb[2] - 1e-6 or kb[4] < pb[3] - 1e-6:
                errors.append(f"Keepout3D {ref} {kb} fails to contain placement courtyard {pb}")
            if kb[5] < p["height_mm"] - 1e-6:
                errors.append(f"Keepout3D {ref} z_max {kb[5]} < height_mm {p['height_mm']}")

    # External datum alignment (closing F5: J2 <-> sim_tray, J1 <-> port_usb_c, J9-J11 <-> ant_sma_*, SW1-SW5 <-> sw_kill_*)
    datums = {d["id"]: d for d in mech.get("external_datums", [])}
    if "sim_tray" not in datums:
        errors.append("mechanical-contract.json missing sim_tray datum")
    else:
        st = datums["sim_tray"]
        j2 = by_ref["J2"]
        if abs(st["center_mm"][1] - j2["y_mm"]) > 0.25 or st["axis"] != "+x" or j2["courtyard_bbox_2d_mm"][2] < 73.0:
            errors.append(f"F5 violation: J2 {j2['x_mm']},{j2['y_mm']} not aligned to sim_tray {st['center_mm']} ({st['axis']})")
    if abs(datums["port_usb_c"]["center_mm"][0] - by_ref["J1"]["x_mm"]) > 0.25:
        errors.append("J1 not aligned to port_usb_c datum")
    for did, jref in [("ant_sma_lte", "J9"), ("ant_sma_wifi", "J10"), ("ant_sma_gnss", "J11")]:
        if abs(datums[did]["center_mm"][0] - by_ref[jref]["x_mm"]) > 0.25 or datums[did]["center_mm"][1] != 50.0:
            errors.append(f"{jref} not aligned to {did} on +y=50mm edge")
    for did, swref in [
        ("sw_kill_cellular", "SW1"), ("sw_kill_wifi_bt", "SW2"),
        ("sw_kill_mic", "SW3"), ("sw_kill_cam", "SW4"), ("sw_kill_gnss", "SW5"),
    ]:
        if abs(datums[did]["center_mm"][1] - by_ref[swref]["y_mm"]) > 0.25 or datums[did]["axis"] != "-x":
            errors.append(f"{swref} not aligned to {did} on -x=-75mm edge")
    for did, swref in [("btn_power", "SW6"), ("btn_volume", "SW7")]:
        if abs(datums[did]["center_mm"][1] - by_ref[swref]["y_mm"]) > 0.25 or datums[did]["axis"] != "+x":
            errors.append(f"{swref} not aligned to {did} on +x=+75mm edge")


def check_netlist_and_truths(
    bom_refs: set[str],
    intent: dict[str, Any],
    netlist: dict[str, Any],
    errors: list[str],
) -> None:
    # Load all 28 PDF-verified ComponentTruth files
    truths: dict[str, dict[str, Any]] = {}
    for folder in [CARRIER_DIR / "truths", REL_DIR / "truths"]:
        for p in sorted(folder.glob("*.component-truth.json")):
            obj = json.loads(p.read_text(encoding="utf-8"))
            truths[obj["mpn"]] = {"sha256": sha256_file(p), "data": obj}
    if len(truths) != 28:
        errors.append(f"expected 28 PDF-verified ComponentTruth files, found {len(truths)}")

    # 100% BOM <-> netlist-spec refdes parity
    comps = {c["refdes"]: c for c in netlist.get("components", [])}
    if set(comps.keys()) != bom_refs:
        errors.append(
            f"netlist-spec.json BOM mismatch: missing={sorted(bom_refs - set(comps))}, "
            f"extra={sorted(set(comps) - bom_refs)}"
        )

    # [R3-1 & R3-2] Bidirectional netlist graph integrity, NC-contradiction rejection, and universal mandatory IC pad guard
    expected_active_nets: dict[str, list[str]] = defaultdict(list)
    actual_nc_count = 0
    for ref, comp in sorted(comps.items()):
        wired_pads_by_fp: dict[str, dict[str, Any]] = {}
        for p in comp.get("pins", []):
            pid = str(p["pin_id"])
            fpad = str(p.get("footprint_pad", pid))
            pname = str(p.get("name", ""))
            pdir = str(p.get("direction", ""))
            net = str(p.get("net", ""))
            raw_nc = bool(p.get("no_connect"))
            if raw_nc and net and not net.startswith("NC_"):
                errors.append(
                    f"[R3-2] netlist-spec.json contradictory no_connect=true with active net {net!r} on {ref}.{pid} (pad {fpad}:{pname})"
                )
            is_nc = raw_nc or net.startswith("NC_") or net == ""
            if is_nc:
                actual_nc_count += 1
                if (ref, fpad) not in gen.OPTIONAL_POWER_NC_ALLOWLIST and (
                    pdir in ("power_in", "power_out", "ground") or gen.MANDATORY_PIN_NAME_RE.search(pname)
                ):
                    errors.append(
                        f"[R3-2] netlist-spec.json mandatory pin {ref}.{fpad} ({pname}, dir={pdir}) marked no_connect/unwired"
                    )
            else:
                if net.startswith("unconnected-("):
                    errors.append(f"[R3-2] netlist-spec.json unexpected unconnected net {net!r} on {ref}.{fpad}")
                expected_active_nets[net].append(f"{ref}.{pid}")
            wired_pads_by_fp[fpad] = {"is_nc": is_nc, "net": net}
        for req_pad in sorted(gen.MANDATORY_PADS_BY_REF.get(ref, ())):
            wp = wired_pads_by_fp.get(req_pad)
            if wp is None or wp["is_nc"] or not wp["net"] or wp["net"].startswith("unconnected-("):
                errors.append(
                    f"[R3-2] netlist-spec.json mandatory IC pad {ref}.{req_pad} ({comp.get('mpn')}) omitted, unwired, or marked no_connect"
                )

    declared_nets_list = netlist.get("nets", [])
    if netlist.get("net_count") != len(declared_nets_list):
        errors.append(
            f"[R3-1] netlist-spec.json net_count={netlist.get('net_count')} != len(nets)={len(declared_nets_list)}"
        )
    if not isinstance(netlist.get("nc_pin_count"), int) or netlist.get("nc_pin_count") != actual_nc_count:
        errors.append(
            f"[R3-1] netlist-spec.json nc_pin_count={netlist.get('nc_pin_count')!r} != actual NC pin count {actual_nc_count}"
        )
    declared_net_names = [str(n.get("name", "")) for n in declared_nets_list]
    if declared_net_names != sorted(declared_net_names):
        errors.append("[R3-1] netlist-spec.json nets[] is not sorted by name")
    if len(declared_net_names) != len(set(declared_net_names)):
        errors.append("[R3-1] netlist-spec.json nets[] contains duplicate net names")
    declared_nets_map: dict[str, list[str]] = {}
    for entry in declared_nets_list:
        nname = str(entry.get("name", ""))
        npins = [str(x) for x in entry.get("pins", [])]
        if not nname or nname.startswith("NC_") or nname == "no_connect":
            errors.append(f"[R3-1] netlist-spec.json nets[] contains forbidden NC/empty net {nname!r}")
        if npins != sorted(npins):
            errors.append(f"[R3-1] netlist-spec.json nets[{nname!r}].pins is not sorted")
        declared_nets_map[nname] = npins
    missing_nets = sorted(set(expected_active_nets.keys()) - set(declared_nets_map.keys()))
    extra_nets = sorted(set(declared_nets_map.keys()) - set(expected_active_nets.keys()))
    if missing_nets:
        errors.append(f"[R3-1] netlist-spec.json nets[] missing active nets: {missing_nets[:10]} (total {len(missing_nets)})")
    if extra_nets:
        errors.append(f"[R3-1] netlist-spec.json nets[] has stale/extra nets: {extra_nets[:10]} (total {len(extra_nets)})")
    for nname in sorted(set(expected_active_nets.keys()) & set(declared_nets_map.keys())):
        exp_pins = sorted(expected_active_nets[nname])
        got_pins = declared_nets_map[nname]
        if got_pins != exp_pins:
            errors.append(
                f"[R3-1] netlist-spec.json nets[{nname!r}] endpoint mismatch: "
                f"missing={sorted(set(exp_pins) - set(got_pins))[:5]}, extra={sorted(set(got_pins) - set(exp_pins))[:5]}"
            )

    # Exact rail parity between electrical-intent.json and netlist-spec.json
    intent_rails = [r["rail_id"] for r in intent.get("power_rails", [])]
    if intent_rails != netlist.get("power_rails", []):
        errors.append(f"rail mismatch between electrical-intent and netlist-spec: {intent_rails} vs {netlist.get('power_rails')}")
    for req_rail in ("VBAT_PACK", "VDD_CAM_1V8", "VDD_DDR_VDD2_1V1", "VDD_DDR_VDDQ_0V6", "VDD_WIFI_VBAT_3V7", "VDD_WIFI_VIO_1V8", "VDD_GNSS_3V3", "VDD_MIC_1V8"):
        if req_rail not in intent_rails:
            errors.append(f"missing required canonical rail {req_rail}")

    # Sequencing mechanisms: no false ec_gpio on hardware switches
    for edge in intent.get("sequencing_edges", []):
        if edge["mechanism"] == "ec_gpio":
            errors.append(f"sequencing edge {edge['from_rail']}->{edge['to_rail']} falsely uses ec_gpio for hardware-switched rail")

    # 100% pin-number/name parity against all 28 ComponentTruth JSONs + zero power/GND swaps
    truths_covered: set[str] = set()
    for ref, comp in comps.items():
        mpn = comp["mpn"]
        if mpn not in truths:
            continue
        truths_covered.add(mpn)
        t_sha = truths[mpn]["sha256"]
        if comp.get("truth_sha256") != t_sha:
            errors.append(f"netlist-spec {ref} ({mpn}) truth_sha256 mismatch")
        c_pins = {str(p["pin_id"]): p for p in comp["pins"]}
        for tp in truths[mpn]["data"]["pins"]:
            pid = str(tp["pin_id"])
            pname = str(tp["name"])
            tdir = str(tp["direction"])
            if pid not in c_pins:
                errors.append(f"netlist-spec {ref} ({mpn}) missing PDF-verified pin {pid}:{pname}")
                continue
            cp = c_pins[pid]
            if cp["name"] != pname:
                errors.append(f"netlist-spec {ref} ({mpn}) pin {pid} name mismatch: {cp['name']!r} != {pname!r}")
            net = cp["net"]
            if tdir == "ground" and net != "GND":
                errors.append(f"POWER/GND SWAP: {ref} ({mpn}) ground pin {pid}:{pname} wired to {net!r}")
            if tdir in {"power_in", "power_out"} and net == "GND":
                errors.append(f"POWER/GND SWAP: {ref} ({mpn}) power pin {pid}:{pname} shorted to GND")
    if truths_covered != set(truths.keys()):
        errors.append(f"uncovered ComponentTruth MPNs in netlist-spec: {sorted(set(truths) - truths_covered)}")

    def pin_net(ref: str, pid: str) -> str | None:
        for p in comps[ref]["pins"]:
            if str(p["pin_id"]) == pid:
                return str(p["net"])
        return None

    # Exact U25 SR_VLX(28) -> L3 -> VIN_LDO(25) + C70
    sr_vlx = pin_net("U25", "28")
    vin_ldo = pin_net("U25", "25")
    l3_nets = {pin_net("L3", "1"), pin_net("L3", "2")}
    c70_nets = {pin_net("C70", "1"), pin_net("C70", "2")}
    if l3_nets != {sr_vlx, vin_ldo} or sr_vlx == vin_ldo:
        errors.append(f"U25 CBUCK L3 mismatch: U25.28={sr_vlx}, U25.25={vin_ldo}, L3={l3_nets}")
    if c70_nets != {vin_ldo, "GND"}:
        errors.append(f"U25 CBUCK C70 mismatch: expected {{{vin_ldo}, 'GND'}}, got {c70_nets}")

    # J12 -> VBAT_PACK -> U6.BAT
    if pin_net("J12", "1") != "VBAT_PACK" or pin_net("U6", "13") != "VBAT_PACK":
        errors.append(f"VBAT_PACK connectivity broken between J12.1 ({pin_net('J12', '1')}) and U6.13 ({pin_net('U6', '13')})")

    # Dual independent LPDDR4X channels + R38-R41 ZQ resistors
    if pin_net("U21", "J8") != "DRAM_CH0_CK_P" or pin_net("U22", "J8") != "DRAM_CH1_CK_P":
        errors.append("LPDDR4X channels U21/U22 are not independent DRAM_CH0_CK_P / DRAM_CH1_CK_P")
    for rref, zq_net in [("R38", "U21_ZQ0"), ("R39", "U21_ZQ1"), ("R40", "U22_ZQ0"), ("R41", "U22_ZQ1")]:
        if {pin_net(rref, "1"), pin_net(rref, "2")} != {zq_net, "VDD_DDR_VDDQ_0V6"}:
            errors.append(f"LPDDR4X ZQ resistor {rref} not wired between {zq_net} and VDD_DDR_VDDQ_0V6")

    # FU-009 U1 AN37/AN38 VSS guard & honest PRELIMINARY_PINOUT_PENDING_FULL_BSDL tagging
    if pin_net("U1", "AN37") != "GND" or pin_net("U1", "AN38") != "GND":
        errors.append("FU-009 guard failed: U1 AN37/AN38 must be tied to GND")
    if not any(p.get("pin_status") == "PRELIMINARY_PINOUT_PENDING_FULL_BSDL" for p in comps["U1"]["pins"]):
        errors.append("U1 missing honest PRELIMINARY_PINOUT_PENDING_FULL_BSDL tag on unextracted balls")

    # AP_GNSS_UART_RX inner-layer shielded net declaration
    shielded = netlist.get("inner_layer_shielded_nets", {})
    if "AP_GNSS_UART_RX" not in shielded.get("nets", []) or not {"In3.Cu", "In4.Cu"}.issubset(set(shielded.get("layers", []))):
        errors.append("AP_GNSS_UART_RX missing from inner_layer_shielded_nets (In3.Cu/In4.Cu)")

    # Coherent 2-state isolation verification across ALL 5 kill switches (SW1..SW5)
    tt = netlist.get("kill_switch_truth_tables", {})
    for key in ("SW1_cellular", "SW2_wifi_bt", "SW3_microphone", "SW4_camera", "SW5_gnss"):
        if key not in tt or set(tt[key].get("states", {}).keys()) != {"ON", "KILLED"}:
            errors.append(f"kill_switch_truth_tables missing coherent ON/KILLED states for {key}")
    # SW1: U9.EN = KILL_SW_CELL, U39A inverts KILL_SW_CELL -> CELL_USB_nOE -> U10.OE (+ R20 pull-up to 1V8_AON)
    if not (
        pin_net("SW1", "2") == "KILL_SW_CELL"
        and pin_net("U9", "4") == "KILL_SW_CELL"
        and pin_net("U39", "1") == "KILL_SW_CELL"
        and pin_net("U39", "6") == "CELL_USB_nOE"
        and pin_net("U10", "6") == "CELL_USB_nOE"
        and {pin_net("R20", "1"), pin_net("R20", "2")} == {"1V8_AON", "CELL_USB_nOE"}
    ):
        errors.append("SW1 cellular kill-switch 2-state polarity chain broken (U9.EN / U39A / U10.OE / R20)")
    # SW2: full FU-012 chain + R2-2 U42 32kHz LPO isolation
    if not (
        pin_net("SW2", "2") == "KILL_SW_WIFI"
        and pin_net("U29", "1") == "U29_EN_RC"
        and pin_net("U29", "5") == "U36_MR_N"
        and pin_net("U36", "3") == "U36_MR_N"
        and pin_net("U36", "1") == "U36_RESET_N"
        and pin_net("U37", "3") == "U36_RESET_N"
        and pin_net("U37", "1") == "U37_RESET_N"
        and pin_net("U38", "1") == "U37_RESET_N"
        and pin_net("U38", "6") == "WIFI_ISO_nEN"
        and pin_net("U38", "3") == "WIFI_ISO_nEN"
        and pin_net("U38", "4") == "WIFI_UART_OE"
        and pin_net("U33", "15") == "WIFI_ISO_nEN"
        and pin_net("U34", "15") == "WIFI_ISO_nEN"
        and pin_net("U35", "8") == "WIFI_UART_OE"
        and pin_net("U13", "3") == "U13_ON_RC"
        and pin_net("U3", "16") == "EC_LSCO_32K"
        and pin_net("U42", "1") == "EC_LSCO_32K"
        and pin_net("U42", "2") == "WIFI_UART_OE"
        and pin_net("U42", "4") == "WIFI_LPO_32K"
        and pin_net("U25", "30") == "WIFI_LPO_32K"
    ):
        errors.append("SW2 Wi-Fi/BT FU-012 sequencing/isolation + U42 LPO_IN chain broken")
    # R2-3: U9 feedback divider (R50=45.3k / R51=10.0k) + U6 mandatory power stage (L4, C71, C72)
    if not (
        pin_net("U9", "5") == "U9_FB"
        and {pin_net("R50", "1"), pin_net("R50", "2")} == {"VCC_3V3_BB_PRE", "U9_FB"}
        and {pin_net("R51", "1"), pin_net("R51", "2")} == {"U9_FB", "GND"}
        and pin_net("U6", "9") == "GND"
        and pin_net("U6", "13") == "VBAT_PACK"
        and pin_net("U6", "14") == "VBAT_PACK"
        and pin_net("U6", "15") == "VSYS_NVDC_PRE"
        and pin_net("U6", "16") == "VSYS_NVDC_PRE"
        and pin_net("U6", "17") == "GND"
        and pin_net("U6", "18") == "GND"
        and pin_net("U6", "19") == "U6_SW"
        and pin_net("U6", "20") == "U6_SW"
        and pin_net("U6", "21") == "U6_BTST"
        and pin_net("U6", "23") == "U6_PMID"
        and {pin_net("L4", "1"), pin_net("L4", "2")} == {"U6_SW", "VSYS_NVDC_PRE"}
        and {pin_net("C71", "1"), pin_net("C71", "2")} == {"U6_BTST", "U6_SW"}
        and {pin_net("C72", "1"), pin_net("C72", "2")} == {"U6_PMID", "GND"}
    ):
        errors.append("R2-3 U9 FB divider or U6 BQ25890 mandatory power terminals broken")
    # SW3: 3.3V -> U12/U19/U14 + U39B -> 1.8V EC_KILL_SW_MIC_N
    if not (
        pin_net("SW3", "1") == "VDD_3V3_IO"
        and pin_net("SW3", "2") == "KILL_SW_MIC_3V3"
        and pin_net("U12", "6") == "KILL_SW_MIC_3V3"
        and pin_net("U19", "6") == "KILL_SW_MIC_3V3"
        and pin_net("U14", "3") == "KILL_SW_MIC_3V3"
        and pin_net("U39", "3") == "KILL_SW_MIC_3V3"
        and pin_net("U39", "4") == "EC_KILL_SW_MIC_N"
        and pin_net("U39", "5") == "1V8_AON"
        and pin_net("TP12", "1") == "VDD_MIC_1V8"
        and pin_net("J8", "S") == "TRRS_MIC_IN"
        and pin_net("J8", "R2") == "GND"
        and pin_net("J8", "R1") == "TRRS_HP_R"
        and pin_net("J8", "T") == "TRRS_HP_L"
    ):
        errors.append("SW3 mic kill-switch 3.3V->1.8V chain broken")
    # SW4: U15/U16/U41 all 3 rails + U40.EN + zero 1V8_AON on J4
    j4_nets = {p["net"] for p in comps["J4"]["pins"]}
    if not (
        pin_net("SW4", "2") == "KILL_SW_CAM"
        and pin_net("U15", "3") == "KILL_SW_CAM"
        and pin_net("U16", "3") == "KILL_SW_CAM"
        and pin_net("U41", "3") == "KILL_SW_CAM"
        and pin_net("U41", "6") == "VDD_CAM_1V8"
        and pin_net("U40", "2") == "KILL_SW_CAM"
        and {"VDD_CAM_2V8", "VDD_CAM_1V2", "VDD_CAM_1V8"}.issubset(j4_nets)
        and "1V8_AON" not in j4_nets
    ):
        errors.append("SW4 camera kill-switch chain broken (U15/U16/U41/U40/J4)")
    # SW5: U17 3.3V-only feeding U26 VCC+V_IO + U32.OE
    if not (
        pin_net("SW5", "2") == "KILL_SW_GNSS"
        and pin_net("U17", "1") == "VDD_3V3_IO"
        and pin_net("U17", "6") == "VDD_GNSS_3V3"
        and pin_net("U26", "7") == "VDD_GNSS_3V3"
        and pin_net("U26", "8") == "VDD_GNSS_3V3"
        and pin_net("U32", "8") == "KILL_SW_GNSS"
        and pin_net("U32", "14") == "VDD_GNSS_3V3"
    ):
        errors.append("SW5 GNSS 3.3V-only kill-switch chain broken (U17/U26/U32)")


def ensure_rust_binaries() -> tuple[Path, Path, Path]:
    target = REPO_ROOT / "tools" / "target" / "debug"
    bins = (target / "phone-orch", target / "sec-arch-mcp", target / "dfm-compliance-mcp")
    if all(b.is_file() for b in bins):
        return bins
    if shutil.which("rustc"):
        cmd = ["cargo", "build", "--manifest-path", str(REPO_ROOT / "tools" / "Cargo.toml"), "-p", "phone-orch", "-p", "sec-arch-mcp", "-p", "dfm-compliance-mcp"]
    else:
        cmd = ["nix", "develop", "--command", "cargo", "build", "--manifest-path", str(REPO_ROOT / "tools" / "Cargo.toml"), "-p", "phone-orch", "-p", "sec-arch-mcp", "-p", "dfm-compliance-mcp"]
    res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"failed building Rust verifiers: {res.stderr}")
    return bins


def check_live_verifiers(
    budget: dict[str, Any],
    mech: dict[str, Any],
    intent: dict[str, Any],
    netlist: dict[str, Any],
    errors: list[str],
) -> dict[str, Any]:
    orch_bin, sec_bin, dfm_bin = ensure_rust_binaries()
    truths = sorted(list((CARRIER_DIR / "truths").glob("*.component-truth.json")) + list((REL_DIR / "truths").glob("*.component-truth.json")))
    parts = sorted(list((CARRIER_DIR / "parts").glob("*.part-record.json")) + list((REL_DIR / "parts").glob("*.part-record.json")))

    # 1. phone-orch 6/6 native verifiers
    orch_cmd = [
        str(orch_bin), "eval", str(REL_DIR / "phone-budget.json"),
        "--intent", str(REL_DIR / "electrical-intent.json"),
        "--mech", str(REL_DIR / "mechanical-contract.json"),
        "--no-strict", "--json",
    ]
    for t in truths:
        orch_cmd += ["--truth", str(t)]
    for p in parts:
        orch_cmd += ["--part", str(p)]
    orch_res = subprocess.run(orch_cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if orch_res.returncode != 0:
        errors.append(f"phone-orch exited {orch_res.returncode}: {orch_res.stderr[:300]}")
        return {}
    orch_rep = json.loads(orch_res.stdout)
    expected_v = ["dfm-compliance-mcp", "ee-verify-mcp", "fw-hil-mcp", "rf-mcp", "sec-arch-mcp", "thermal-mec-mcp"]
    got_v = sorted(orch_rep.get("facts", {}).get("verifiers_run", []))
    if got_v != expected_v:
        errors.append(f"phone-orch did not run all 6 verifiers: {got_v}")
    if orch_rep.get("errors"):
        for e in orch_rep["errors"]:
            errors.append(f"phone-orch L1 error: {e.get('subcode')} {e.get('target')}: {e.get('message')}")

    # 2. sec-arch-mcp: verify 4 blob disclosures incl. brcmfmac43455-sdio.bin
    sec_cmd = [
        str(sec_bin), "eval", str(REL_DIR / "electrical-intent.json"),
        "--budget", str(REL_DIR / "phone-budget.json"),
        "--no-strict", "--json",
    ]
    for t in truths:
        sec_cmd += ["--truth", str(t)]
    sec_res = subprocess.run(sec_cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if sec_res.returncode != 0:
        errors.append(f"sec-arch-mcp exited {sec_res.returncode}: {sec_res.stderr[:300]}")
        return {}
    sec_rep = json.loads(sec_res.stdout)
    disclosures = sec_rep.get("facts", {}).get("blob_disclosures", [])
    blob_names = {b.get("blob_name") for b in disclosures}
    if len(disclosures) != 4 or "brcmfmac43455-sdio.bin" not in blob_names:
        errors.append(f"sec-arch-mcp expected 4 blob_disclosures incl. brcmfmac43455-sdio.bin, got {len(disclosures)}: {sorted(blob_names)}")

    # 3. dfm-compliance-mcp: verify 8L 1+N+1 HDI microvia ring + esd_ports_checked > 0 + exposed_datums_checked > 0
    dfm_bundle = {
        "budget": budget,
        "intent": intent,
        "mechanical": mech,
        "pcb_metrics": {
            "layer_count": 8,
            "board_thickness_mm": 1.6,
            "min_trace_mm": 0.075,
            "min_space_mm": 0.075,
            "min_microvia_drill_mm": 0.10,
            "min_annular_ring_mm": 0.10,
            "min_microvia_annular_ring_mm": 0.050,
            "microvia_depth_mm": 0.065,
            "microvia_aspect_ratio_max": 0.65,
            "has_vippo": True,
        },
        "compliance": netlist["compliance_dfm_block"],
        "part_records": [json.loads(p.read_text(encoding="utf-8")) for p in parts],
    }
    dfm_eval = subprocess.run(
        [str(dfm_bin), "eval", "-", "--no-strict", "--json"],
        input=json.dumps(dfm_bundle), cwd=REPO_ROOT, capture_output=True, text=True,
    )
    if dfm_eval.returncode != 0:
        errors.append(f"dfm-compliance-mcp eval exited {dfm_eval.returncode}: {dfm_eval.stderr[:300]}")
    else:
        dfm_rep = json.loads(dfm_eval.stdout)
        for e in dfm_rep.get("errors", []):
            errors.append(f"dfm-compliance-mcp L1 error: {e.get('subcode')} {e.get('target')}: {e.get('message')}")

    dfm_insp = subprocess.run(
        [str(dfm_bin), "inspect", "-", "--json"],
        input=json.dumps(dfm_bundle), cwd=REPO_ROOT, capture_output=True, text=True,
    )
    esd_checked = 0
    datums_checked = 0
    microvia_ring = None
    if dfm_insp.returncode != 0:
        errors.append(f"dfm-compliance-mcp inspect exited {dfm_insp.returncode}")
    else:
        proof = json.loads(dfm_insp.stdout).get("proof", {})
        esd_checked = int(proof.get("esd_ports_checked", 0))
        datums_checked = int(proof.get("exposed_datums_checked", 0))
        microvia_ring = proof.get("min_microvia_annular_ring_mm")
        if esd_checked <= 0:
            errors.append(f"dfm-compliance-mcp esd_ports_checked={esd_checked} (expected > 0)")
        if datums_checked <= 0:
            errors.append(f"dfm-compliance-mcp exposed_datums_checked={datums_checked} (expected > 0)")
        if microvia_ring != 0.05:
            errors.append(f"dfm-compliance-mcp min_microvia_annular_ring_mm={microvia_ring} (expected 0.05)")

    return {
        "verifiers_run": len(got_v),
        "orch_warnings": len(orch_rep.get("warnings", [])),
        "blob_disclosures": len(disclosures),
        "esd_ports_checked": esd_checked,
        "exposed_datums_checked": datums_checked,
        "min_microvia_annular_ring_mm": microvia_ring,
    }


def main() -> int:
    errors: list[str] = []
    stage_files = [
        REL_DIR / "placement-plan.json",
        REL_DIR / "mechanical-contract.json",
        REL_DIR / "phone-budget.json",
        REL_DIR / "electrical-intent.json",
        REL_DIR / "netlist-spec.json",
        ADR_0008,
    ]
    check_no_private_paths(stage_files, errors)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    bom_lock = json.loads(BOM_LOCK.read_text(encoding="utf-8"))
    bom_refs = {str(r) for ln in bom_lock["lines"] for r in ln["refdes"]}

    budget, mech, intent = check_schemas(errors)
    plan = json.loads((REL_DIR / "placement-plan.json").read_text(encoding="utf-8"))
    netlist = json.loads((REL_DIR / "netlist-spec.json").read_text(encoding="utf-8"))

    check_placement_and_mechanical(bom_refs, plan, mech, errors)
    check_netlist_and_truths(bom_refs, intent, netlist, errors)
    summary = check_live_verifiers(budget, mech, intent, netlist, errors)

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Phase 4a Stage A3 canonical contracts valid "
        f"({len(bom_refs)} BOM parts + 4 M3 holes, 0 overlaps, {len(mech['keepouts_3d'])} Keepout3D, "
        f"28/28 truths pin-verified, 5/5 kill switches coherent, "
        f"phone-orch {summary['verifiers_run']}/6 0 L1 errors [{summary['orch_warnings']} L2 warnings], "
        f"sec-arch {summary['blob_disclosures']} blob disclosures incl. brcmfmac43455-sdio.bin, "
        f"dfm esd_ports={summary['esd_ports_checked']} exposed_datums={summary['exposed_datums_checked']} "
        f"microvia_ring={summary['min_microvia_annular_ring_mm']}mm)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
