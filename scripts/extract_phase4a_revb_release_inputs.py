#!/usr/bin/env python3
"""Rebuild the five Rev B fabrication inputs from the committed filled board and offline lock."""
import argparse
from decimal import Decimal
from pathlib import Path

import extract_phase4a_release_inputs as copper
from generate_phase4a_revb_stage_a import B, BASE, DNP, encode, read

K = BASE / "kicad-revb"
PROJECT = "openphone-v1-phase4a-revb"
PCB = K / (PROJECT + ".kicad_pcb")
PRO = K / (PROJECT + ".kicad_pro")
NETLIST = K / "netlist-revb.json"
LOCK = B / "bom-revb.lock.json"
digest = copper.sha256_file

# KiCad's capture uses engineering values in the MPN field for these positions.
VALUE_ALIASES = {
    "0402WGF1002TCE": "10k", "0402WGF4701TCE": "4.7k", "REQ-2U2-0402": "2.2uF",
    "CL05B104KB54PNC": "100nF", "REQ-100K": "100k", "REQ-499K": "499k",
    "REQ-TEST-PAD": "MaskROM", "REQ-4U7-12A": "4.7uH Isat>=12A Leff>=3.5uH",
    "REQ-10K-COMP": "10k", "REQ-4N7": "4.7nF X7R", "REQ-100PF-C0G": "100pF C0G",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def index(rows, key):
    result = {r[key]: r for r in rows}
    require(len(result) == len(rows), "duplicate " + key)
    return result


def parts():
    return index([read(p) for p in sorted((B / "parts").glob("*.part-record.json"))], "mpn")


def compliance(tree, mech, components, records):
    # The same nine exposed datums and TVS channel assignments as Rev A.
    # Declare only the protected signals present in the captured pin table.
    # The shared extractor independently proves both channel pads and both
    # GND returns by layer-aware BFS over tracks, vias and actual plane fills.
    ports = []
    for pid, kind, ref, nets, _ in copper.EXPOSED_ESD_PORT_SPEC:
        require(set(nets) <= {p["net"] for p in components[ref]["pins"]}, ref + " ESD net mismatch")
        ports.append(dict(port_id=pid, kind=kind))
    for ref in copper.ALLOWED_TVS_NETS_BY_REF:
        require(components[ref]["mpn"] == copper.TVS_MPN and not components[ref]["dnp"], ref + " TVS")
    block = dict(esd_ports=ports, require_all_exposed_datums=True, iec_62133_2=None, un_38_3=None,
                 fcc_ce_sar_tested=False)
    result = copper.extract_compliance_from_pcb(tree, mech, {"compliance_dfm_block": block}, records)
    # Battery certification evidence is outside the PCB capture. Leave optional
    # fields unspecified instead of inferring certification from the layout.
    del result["iec_62133_2"], result["un_38_3"]
    return result


def bom_rows(lock, records, components):
    rows, seen = [], set()
    total = Decimal(0)
    for line in lock["lines"]:
        refs, mpn = sorted(line["refdes"]), line["mpn"]
        part = records[mpn]
        qty = 0 if line["dnp"] else len(refs)
        tier = line["tier_allocations"]["5"]
        offer, = part["offers"]
        price, = offer["price_breaks"]
        unit = Decimal(tier["unit_price"])
        require(price["qty"] == 5 and unit == Decimal(str(price["unit_price_usd"])) and
                (offer["distributor"], offer["sku"]) == (tier["provider"], tier["distributor_sku"]) and
                qty == line["qty_per_board"] and tier["required_qty"] == qty * 5 and
                Decimal(tier["parts_cost"]) == unit * qty * 5 and
                Decimal(line["tier_amortized_per_board"]["5"]) == unit * qty, mpn + " allocation")
        total += unit * qty
        for ref in refs:
            require(ref not in seen and line["dnp"] == (ref in DNP), ref + " duplicate or stuffing mismatch")
            seen.add(ref)
            if ref == "J_M2":
                require(mpn == "REQ-M2-KEY-B-3052", "socket SKU")
                continue
            c = components[ref]
            require(c["mpn"] == mpn or c["mpn"] == c["value"] == VALUE_ALIASES.get(mpn), ref + " SKU")
            require(c["in_bom"] and c["dnp"] == line["dnp"], ref + " population")
        rows.append(dict(mpn=mpn, manufacturer=part["manufacturer"], refdes_list=refs, qty=qty,
                         package=part["package"]["name"], lifecycle=part["lifecycle"],
                         snapshot_sha256=part["provenance"]["snapshot_sha256"]))
    require(total == Decimal(lock["tier_totals_amortized"]["5"]), "qty-5 total")
    require(len(rows) == 158 and len(seen) == 385 and {r["mpn"] for r in rows} == records.keys() and
            seen == {r for r, c in components.items() if c["in_bom"]} | {"J_M2"}, "BOM coverage")
    require(components["U4"]["footprint"] == "Custom_Phase4a:M2_KeyB_3052" and
            components["U4"]["value"] == "RM520N-GL -AA", "U4 lands or variant")
    return sorted(rows, key=lambda r: (r["mpn"], r["refdes_list"]))


def cpl_rows(fab, plan, bom, components):
    placements = index(plan["placements"], "refdes")
    holes = index(plan["mounting_holes"], "refdes")
    actual = index(fab["cpl_rows"], "refdes")
    mpns = {r: line["mpn"] for line in bom for r in line["refdes_list"] if r != "J_M2"}
    require(actual.keys() == placements.keys() == mpns.keys() and len(actual) == plan["placement_count"] == 384,
            "CPL coverage")
    require(holes.keys() == {"MH1", "MH2", "MH3", "MH4"} and
            len(components) == plan["component_count"] == 388 and
            components.keys() == placements.keys() | holes.keys(), "mechanical coverage")
    rows = []
    for ref, c in sorted(components.items()):
        p = holes[ref] if ref in holes else placements[ref]
        require((p["x_mm"], p["y_mm"], p["kicad_footprint"]) == (c["x_mm"], c["y_mm"], c["footprint"]),
                ref + " netlist placement mismatch")
        if ref in holes:
            continue
        a = actual[ref]
        require(p["mpn"] == mpns[ref] and all(p[k] == c[k] for k in ("dnp", "value", "rotation_deg", "redcap_dnp"))
                and a["package"] == c["footprint"].split(":")[-1] and a["val"] == c["value"], ref + " CPL identity")
        require(a["side"] == p["layer"] == "top" and (a["rot_deg"] - p["rotation_deg"]) % 360 == 0 and
                max(abs(a["pos_x_mm"] - p["x_mm"]), abs(a["pos_y_mm"] - p["y_mm"])) <= 0.01, ref + " CPL drift")
        rows.append(dict(refdes=ref, mpn=p["mpn"], mid_x_mm=a["pos_x_mm"], mid_y_mm=a["pos_y_mm"],
                         rotation_deg=a["rot_deg"], side=a["side"],
                         status="dnp" if p["dnp"] else "generated_from_kicad_pcb"))
    require({r["refdes"] for r in rows if r["status"] == "dnp"} == DNP, "CPL DNP")
    return rows


def extract_all(out_dir):
    fab = read(K / "fab-export-manifest.json")
    require(fab["kicad_cli_version"] == "9.0.9", "KiCad version")
    for path in (PCB, PRO, NETLIST):
        require(fab["source_files"][path.name]["sha256"] == digest(path), path.name + " SHA mismatch")
    dc = read(K / "pcb-dc-ir-report.json")
    require(dc["source_pcb_sha256"] == digest(PCB) and dc["method"] == copper.EXPECTED_DC_IR_METHOD and
            dc["zone_geometry"] == "KiCad filled polygons" and dc["all_pass"] and
            {p["shunt"] for p in dc["paths"]} == {"RS1", "RS2", "RS3", "RS4"} and
            len(dc["paths"]) == len(dc["kelvin_pairs"]) == 4 and
            all(p["pass"] for p in dc["paths"] + dc["kelvin_pairs"]), "filled DC-IR/Kelvin evidence")
    plan = read(B / "placement-plan.json")
    require(plan["bom_lock_sha256"] == digest(LOCK), "placement lock SHA mismatch")
    components = index(read(NETLIST)["components"], "refdes")
    records = parts()
    bom = bom_rows(read(LOCK), records, components)
    cpl = cpl_rows(fab, plan, bom, components)
    artifacts = copper.extract_fab_artifacts(fab, bom)
    odb, = [a for a in artifacts if a["kind"] == "odbpp"]
    odb["filename"] = PROJECT + ".odb.tgz"
    tree = copper.parse_sexpr(PCB.read_text())
    outputs = {
        "pcb-metrics.json": copper.extract_pcb_metrics(PCB, PRO, tree=tree),
        "compliance.json": compliance(tree, read(B / "mechanical-contract.json"), components, records),
        "bom-manifest-rows.json": bom,
        "cpl-manifest-rows.json": cpl,
        "fab-artifacts-input.json": artifacts,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, obj in outputs.items():
        (out_dir / name).write_bytes(encode(obj))
    return outputs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=B)
    extract_all(parser.parse_args().out_dir)
    print("Extracted 5 Rev B inputs, 9 ESD ports, 158 BOM lines, 384 CPL rows (6 DNP), 28 KiCad artifacts.")
