#!/usr/bin/env python3
"""Verify the Rev B release against live local Rust tools and the committed KiCad and solver evidence."""
import argparse
from collections import Counter
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import audit_revb_copper_physics as physics
import extract_phase4a_revb_release_inputs as extract
import generate_phase4a_revb_stage_a as gen
import run_phase4a_revb_solvers as solvers
from check_phase4a_revb_stage_a import require, validate
from extract_phase4a_revb_release_inputs import K, PCB, copper, digest
from generate_phase4a_revb_stage_a import B, BASE, ROOT, encode, read

BIN = Path(os.environ.get("REVB_BIN_DIR", ROOT / "tools/target/debug"))
DFM = "dfm-compliance-mcp"
ORCH = "phone-orch"
REPORTS = {DFM: "dfm-release.json", ORCH: "phone-orch-release.json"}
VERIFIERS = {DFM, "ee-verify-mcp", "fw-hil-mcp", "rf-mcp", "sec-arch-mcp", "thermal-mec-mcp"}
LOCK = ["--lock-version", "0.3.0", "--lock-status", "final", "--lock-date", "2026-12-23"]


def truth_args():
    return [arg for link in read(B / "stage-a-revb-audit.json")["truths"].values()
            for arg in ("--truth", BASE / link["path"])]


def arguments(tool, folder=B):
    budget = folder / "phone-budget.json"
    args = [budget, "--intent", folder / "electrical-intent.json", "--mech", folder / "mechanical-contract.json"]
    if tool == DFM:
        args += ["--budget", budget, "--pcb-metrics", folder / "pcb-metrics.json",
                 "--compliance", folder / "compliance.json", "--bom-rows", folder / "bom-manifest-rows.json",
                 "--cpl-rows", folder / "cpl-manifest-rows.json", "--fab-artifacts", folder / "fab-artifacts-input.json"]
    else:
        args += truth_args()
    for part in sorted((B / "parts").glob("*.part-record.json")):
        args += ["--part", part]
    return args + LOCK


def run(tool, verb, args, expected=0):
    proc = subprocess.run([BIN / tool, verb, *args], cwd=ROOT, text=True, capture_output=True, timeout=90)
    require(proc.returncode == expected, f"{tool} {verb} exit {proc.returncode}: {proc.stderr[:800]} {proc.stdout[:1200]}")
    if verb != "export":
        return json.loads(proc.stdout)


def export(folder):
    for tool, name in REPORTS.items():
        run(tool, "export", [*arguments(tool), "--out", folder / name])


def check_blobs(facts):
    disclosures = extract.index(facts["blob_disclosures"], "blob_name")
    wifi = "brcmfmac43455-sdio.bin"
    modem = "RM520N-GL factory modem firmware"
    require({name: (d["status"], d.get("adr_ref")) for name, d in disclosures.items()} == {
        "rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin": ("allowed_by_exception", "ADR-0007"),
        "mali_csffw.bin": ("allowed_by_exception", "ADR-0007"),
        modem: ("allowed_by_exception", "ADR-0010"),
        wifi: ("allowed_by_tier", None),
    } and facts["allowed_by_tier"] == [disclosures[wifi]] and disclosures[modem]["mpn"] == "RM520N-GL"
        and all(d["dma_capable"] is False for d in disclosures.values()), "blob disclosure drift")


def check_live():
    for tool, name in REPORTS.items():
        args = [*arguments(tool), "--lockfile", B / (name + ".sculta-lock.json"), "--json"]
        result = run(tool, "eval", args)
        validate("verifier-report", result)
        require(result["ok"] and result["summary"]["errors"] == 0, tool + " L1 errors")
        facts = result["facts"]
        if tool == DFM:
            # Only inspect exposes the detailed proof. Both calls use the same final lock.
            proof = run(tool, "inspect", args)["proof"]
            require(proof["lockfile_verified"] is True and proof["esd_ports_checked"] ==
                    proof["exposed_datums_checked"] == 9 and proof["min_microvia_annular_ring_mm"] == 0.05,
                    "DFM lock, ESD or microvia evidence")
        else:
            require(facts["lockfile_status"] == "verified" and sorted(facts["verifiers_run"]) == sorted(VERIFIERS)
                    and not facts["verifiers_cached"], "orchestrator lock or verifier coverage")
            check_blobs(facts)
        print(f"PASS {tool} verified lock, 0 errors, {result['summary']['warnings']} warnings")
    truths = truth_args()
    intent, budget = B / "electrical-intent.json", B / "phone-budget.json"
    sec = run("sec-arch-mcp", "eval", [intent, "--budget", budget, *truths, "--json"])
    check_blobs(sec["facts"])
    thermal = run("thermal-mec-mcp", "inspect", [B / "mechanical-contract.json", "--budget", budget,
                                                "--intent", intent, *truths, "--json"])["proof"]["thermal"]
    require(thermal["clean"] and thermal["junction_burst_degc"] <= 105.0, "thermal burst")
    print(f"PASS 6/6 verifiers, 4 blob disclosures, burst {thermal['junction_burst_degc']} °C")


def compare(name, actual, expected):
    if name == REPORTS[ORCH]:
        # Match only unsigned numeric durations, keeping all other bytes including whitespace.
        def normalize(data):
            return re.sub(rb'("elapsed_ms": )[0-9]+(?=[,\n])', rb'\g<1>0', data)
        actual, expected = normalize(actual), normalize(expected)
    require(actual == expected, "byte drift: " + name)


def check_exports(folder):
    export(folder)
    boxes = read(B / "mechanical-contract.json")["keepouts_3d"]
    require(len(extract.index(boxes, "refdes")) >= 67 and
            all(k.keys() == {"refdes", "bbox_mm", "layer"} for k in boxes), "Keepout3D shape")
    for name in REPORTS.values():
        for suffix in ("", ".sculta-lock.json", ".sculta-meta.json"):
            compare(name + suffix, (B / (name + suffix)).read_bytes(), (folder / (name + suffix)).read_bytes())
        meta = read(B / (name + ".sculta-meta.json"))
        require(meta["schema_version"] == "1.0" and meta["keepouts_3d"] == boxes, name + " meta")
    name = "fab-bundle-manifest.json"
    compare(name, (B / name).read_bytes(), (folder / name).read_bytes())
    manifest = read(B / name)
    for key, filename in (("cpl", "cpl-manifest-rows.json"), ("bom", "bom-manifest-rows.json"),
                          ("artifacts", "fab-artifacts-input.json")):
        require(manifest[key] == read(B / filename), "manifest " + key)
    print(f"PASS byte parity on 4 DFM and 3 orch outputs (elapsed_ms only), {len(boxes)} keepouts")


def check_binding(proof, pending=False):
    require(copper.HEX64_RE.fullmatch(proof["stage_a_manifest_sha256"]), "invalid stage_a_manifest_sha256")
    if proof["stage_a_manifest_sha256"] != digest(solvers.AUDIT):
        require(pending, "stage_a_manifest_sha256 mismatch, solver rebind required")
        print("PENDING stage_a_manifest_sha256 mismatch permitted by --allow-pending-solver-rebind")


def check_solver(proof, folder):
    require(solvers.PCB == PCB == physics.PCB and proof["inputs_sha256"]["stackup.kicad_pcb"] == digest(PCB),
            "solver proof must bind the Rev B PCB")
    require(proof["versions"]["ngspice"] == "42" and proof["versions"]["openems"] == "0.37.0",
            "solver version drift")
    decks = solvers.check_inputs()
    paths = {solvers.MODEL.name: solvers.MODEL, "stackup.kicad_pcb": solvers.PCB,
             **{p.name: p for p in decks.values()}}
    hashes = {name: digest(path) for name, path in paths.items()}
    require(proof["inputs_sha256"] == hashes, "solver input SHA mismatch")
    require(proof["spice"].keys() == solvers.SPICE.keys(), "SPICE deck inventory")
    for name, measures in proof["spice"].items():
        require(measures.keys() == solvers.SPICE[name].keys(), name + " measures")
        solvers.finite_numbers(measures, measures)
        solvers.check_measure_bounds(name, measures)
    launch, details = proof["sma_launch"], proof["rf_details"]
    solvers.check_rf_bounds(launch, details)
    # The runner strips the model label after validating the raw solver sidecar.
    sidecar = copy.deepcopy(details)
    sidecar["provenance"]["model"] = solvers.MODEL.name
    solvers.parse_rf(encode(launch).decode(), json.dumps(sidecar), hashes[solvers.MODEL.name],
                     hashes["stackup.kicad_pcb"])
    path = folder / "sma-launch.json"
    path.write_bytes(encode(launch))
    rf = run("rf-mcp", "eval", [B / "electrical-intent.json", "--sma-launch", path, "--json"])
    require(rf["ok"] and rf["facts"]["sma_launch"] == launch, "rf-mcp launch mismatch")
    print(f"PASS 5 solver input hashes, 3 decks, rf-mcp S11 {launch['s11_db']:.2f} dB, Z0 {launch['z0_ohm']:.2f} Ω")


def check_inputs(folder):
    for name, data in gen.generate().items():
        compare(name, (B / name).read_bytes(), data)
    for name, obj in gen.release_inputs().items():
        compare(name, (B / name).read_bytes(), encode(obj))
        if name != "placement-plan.json":
            validate(Path(name).stem, obj)
    pins = {c["truth_sha256"] for c in read(B / "electrical-intent.json")["instances"] if "truth_sha256" in c}
    require(len(pins) == 35 and pins == {v["sha256"] for v in read(solvers.AUDIT)["truths"].values()}, "truth pins")
    require(not subprocess.check_output(["git", "ls-files", "--", K / "out"], cwd=ROOT), "tracked KiCad output")
    for path in B.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            require(not re.search(rb"manifest_stub|stub_awaiting_kicad_pcb|/(Users|home|tmp|private|Volumes)/|file://|[A-Za-z]:\\",
                                  path.read_bytes()), "stub or private path in " + path.name)
    outputs = extract.extract_all(folder)
    require(len(outputs) == 5, "extraction inventory")
    for name in outputs:
        compare(name, (B / name).read_bytes(), (folder / name).read_bytes())
    tree = copper.parse_sexpr(PCB.read_text())
    zones = copper._parse_pcb_connectivity(tree)["zones_by_net"]["GND"]
    require({"In1.Cu", "In6.Cu"} <= {layer for layer, _, _, area in zones
                                    if area >= copper.CONTINUOUS_GND_PLANE_MIN_MM2}, "GND plane coverage")
    check_esd(tree)
    print("PASS 35 truth digests, 5 byte-identical extracted inputs, 9/9 copper BFS ports and both GND planes")
    return tree


def check_esd(tree):
    components = extract.index(read(extract.NETLIST)["components"], "refdes")
    result = extract.compliance(tree, read(B / "mechanical-contract.json"), components, extract.parts())
    require(len(result["esd_ports"]) == 9 and result == read(B / "compliance.json"), "PCB ESD parity")


def pdn_peak(r_eff_mohm, rated_ma):
    """Mirror resolve_rail_model and analytic_pdn_peak in ee-verify-mcp."""
    if rated_ma >= 4000:
        caps = ((220, 3, 0.5), (44, 2, 0.1))
    elif rated_ma >= 1500:
        caps = ((100, 4, 0.6), (22, 2.5, 0.25))
    else:
        caps = ((47, 5, 0.6), (10, 3, 0.3))
    supply = 1 / max(r_eff_mohm * 1e-3, 1e-6)
    peak, khz = 0.0, 10.0
    for i in range(241):
        freq = 10 ** (4 + 3 * (i / 240))
        w = 2 * math.pi * freq
        shunt = sum(1 / complex(r * 1e-3, w * (l * 1e-9) - 1 / (w * (c * 1e-6)))
                    for c, r, l in caps)
        z = abs(1 / (supply + shunt)) * 1000
        if z > peak:
            peak, khz = z, freq / 1000
    return peak, khz


def evaluate_measured(intent, rows):
    require(len(rows) == 22 and set(rows) == {r["rail_id"] for r in intent["power_rails"]}
            and all("r_eff_mohm" in row and not row["missing_sinks"] for row in rows.values()),
            "incomplete measured PDN, refusing default paths")
    # These are DC and passive impedance measurements only. No control-loop
    # phase margin is available without a compensated AC sweep.
    sim = dict(solver="audit_revb_copper_physics", rails=[])
    failures = set()
    for rail in intent["power_rails"]:
        name = rail["rail_id"]
        row = rows[name]
        pk, khz = pdn_peak(row["r_eff_mohm"], rail["i_rated_ma"])
        sim["rails"].append(dict(rail_id=name, ir_drop_pct=row["max_pad_drop_pct"],
                                 z_peak_mohm=pk, z_peak_khz=khz))
        target = rail["v_nom_v"] * rail.get("v_tol_pct", 3.0) * 1e4 / rail["load_ma_burst"]
        if pk > target + 1e-6:
            failures.add(name)
    proc = subprocess.run([BIN / "ee-verify-mcp", "eval", "-", "--budget", B / "phone-budget.json",
                           *truth_args(), "--json"], cwd=ROOT, text=True, timeout=90, capture_output=True,
                          input=json.dumps(dict(intent=intent, sim_results=sim), allow_nan=False))
    require(proc.returncode in (0, 3), "measured EE evaluation failed to run")
    report = json.loads(proc.stdout)
    validate("verifier-report", report)
    require(report["metrics"]["rails_checked"] == len(sim["rails"]) and report["metrics"]["truths_matched"] == 35
            and (proc.returncode == 0) == report["ok"], "measured EE coverage or exit code")
    actual = {e["target"] for e in report.get("errors", []) if e.get("subcode") == "IR_DROP_EXCEEDED"}
    expected = {name for name, r in rows.items() if r["max_pad_drop_pct"] > r["max_ir_drop_pct"] + 1e-6}
    require(actual == expected, "EE and distributed copper disagree on failing IR rails")
    actual = {e["target"] for e in report.get("errors", []) if e.get("subcode") == "PDN_IMPEDANCE_EXCEEDED"}
    require(actual == failures, "EE and measured impedance disagree on failing rails")
    return report


def evaluate_copper():
    """Run the measured EE case even when another copper check already failed."""
    intent = read(B / "electrical-intent.json")
    audit = physics.audit(PCB.read_text(), intent)
    return audit, evaluate_measured(intent, audit["rails"])


def measurement_tables(audit, ee, proof):
    """Derive the report tables from the same measured inputs checked for release."""
    lines = ["<!-- copper-begin -->", "## Measured copper", "",
             f"PCB SHA-256 `{audit['source_pcb_sha256']}`. "
             f"Maximum KCL residual {audit['worst_kcl_a']:.3g} A. "
             f"The independent audit recorded {len(audit['errors'])} findings.", ""]
    counts = Counter(e.get("subcode", e["code"]) for e in ee.get("errors", []))
    lines.extend([f"Measured `ee-verify-mcp eval` checked {ee['metrics']['rails_checked']}/22 rails "
                  f"and returned {ee['summary']['errors']} errors."
                  + (" " + ", ".join(f"{k} × {v}" for k, v in sorted(counts.items())) if counts else ""), ""])

    def table(title, columns, rows):
        lines.extend(["### " + title, "", "| " + " | ".join(columns) + " |", "|" + " --- |" * len(columns)])
        lines.extend("| " + " | ".join(str(value) for value in row) + " |" for row in rows)
        lines.append("")

    shunts = read(K / "pcb-dc-ir-report.json")
    require(shunts["source_pcb_sha256"] == audit["source_pcb_sha256"] and shunts["all_pass"]
            and [p["leg_pre"]["sources"] for p in shunts["paths"] if p["shunt"] in ("RS3", "RS4")]
            == [["L_BUCK1.2"], ["L_BUCK2.2"]], "stale or misbound filled shunt mesh")
    table("Filled-plane shunt paths", ["Shunt", "Source", "Load A", "PCB mΩ", "With shunt mΩ", "Total drop %"],
          [(p["shunt"], ", ".join(p["leg_pre"]["sources"]), p["i_max_a"], f"{p['r_pcb_total_mohm']:.3f}",
            f"{p['r_total_incl_shunt_mohm']:.3f}", f"{p['v_drop_pct']:.3f}") for p in shunts["paths"]])
    table("Burst IR drop", ["Rail", "Shorted mΩ", "Shorted %", "Effective mΩ", "Worst pad", "Drop %", "Limit %"],
          [(n, f"{r['all_sinks_shorted_mohm']:.3f}", f"{r['shorted_drop_pct']:.3f}", f"{r['r_eff_mohm']:.3f}",
            max(r["pad_drop_mv"], key=r["pad_drop_mv"].get), f"{r['max_pad_drop_pct']:.3f}", r["max_ir_drop_pct"])
           for n, r in audit["rails"].items()])
    drops = audit["rails"]["1V8_AON"]["pad_drop_mv"]
    sense = audit["sense"]["J36"]
    lines.extend([f"U51.1 and U51.2 drop {drops['U51.1']:.3f} and {drops['U51.2']:.3f} mV "
                  f"against 35 mV. U1.J36 post-sense resistance is {sense['post_sense_mohm']:.3f} mΩ "
                  f"against 25 mΩ, or {sense['drop_mv']:.3f} mV at 150 mA.", ""])
    impedance = []
    for rail in read(B / "electrical-intent.json")["power_rails"]:
        name = rail["rail_id"]
        peak, khz = pdn_peak(audit["rails"][name]["r_eff_mohm"], rail["i_rated_ma"])
        limit = rail["v_nom_v"] * rail.get("v_tol_pct", 3.0) * 1e4 / rail["load_ma_burst"]
        impedance.append((name, f"{peak:.3f}", f"{khz:.3f}", f"{limit:.3f}"))
    table("Passive PDN screen", ["Rail", "Peak mΩ", "Frequency kHz", "Target mΩ"], impedance)
    table("High-current paths", ["Feed", "Worst mΩ", "Overloaded sections"],
          [(net, f"{r['worst_mohm']:.3f}", len(r["overloads"])) for net, r in audit["feeds"].items()])
    currents = audit["ampacity"]
    total = sum(r["count"] for r in currents.values())
    affected = sum(r["count"] > 0 for r in currents.values())
    lines.extend([f"The 20 °C IPC-2221 burst screen flags **{total} sections on {affected} rails**. "
                  "These are open pre-fab items. The [review list](ampacity-review.json) limits each "
                  "exception by leg, physical section and current in mA. New, changed or undisclosed "
                  "overloads fail the check. VSYS_NVDC_PRE has zero overloads and allows no exceptions. "
                  "The ratio compares worst flagged current to the guide. A dash means none exceeded it.", ""])
    table("Ampacity across all 22 rails", ["Rail", "Flagged sections", "Worst ratio", "Required before fabrication"],
          [(n, r["count"], f"{r['worst_ratio']:.2f}×" if r["count"] else "—", r["review"])
           for n, r in currents.items()])
    banks = audit["bucks"]
    table("U5 fitted output banks vs RK806S-5 §3.3", ["Position", "Output net", "Input µF",
          "VCC to input cap mm", "Fitted µF", "Minimum µF"],
          [(part, physics.BUCKS[int(part.removeprefix("L_BUCK"))][1], 22, f"{r['input_distance_mm']:.2f}",
            f"2 × {r['fitted_uf']//2} = {r['fitted_uf']}", r["minimum_uf"]) for part,r in banks.items()])
    screen = read(B / "silicon-closure-addendum.json")["u5_buck_screen"]
    table("U5 buck inductors", ["Position", "Load rail", "Peak at nominal L (A)", "Peak at −20% L (A)",
                                "Required Isat (A)", "SW topology"],
          [(r["refdes"], r["rail_id"], r["i_peak_nominal_l_a"], r["i_peak_min_l_a"], screen["isat_requirement_a"],
            "connected" if audit["bucks"][r["refdes"]]["topology_ok"] else "FAIL")
           for r in screen["rows"]])
    rf = proof["sma_launch"]
    lines.extend([f"openEMS {proof['versions']['openems']} coupon S11 {rf['s11_db']:.2f} dB and "
                  f"nominal Z0 {rf['z0_ohm']:.2f} Ω. The following measurements use the actual board.", ""])
    table("L1 GCPW launches", ["Port", "F.Cu mm", "Other layers mm", "Widths mm", "In1 antipad mm",
                                "Fence vias matched", "Taper", "Gap"],
          [(ref, f"{r['total_mm'] - r['off_front_mm']:.3f}", f"{r['off_front_mm']:.3f}",
            ", ".join(map(str, r["widths_mm"])), f"{r['plane_clearance_mm']['In1.Cu']:.3f}", r["fence_vias"],
            "pass" if r.get("taper_ok") else "FAIL", "pass" if r.get("gap_ok") else "FAIL")
           for ref, r in audit["rf"].items()])
    ref = audit["benchmark"]
    error = 100 * abs(ref["fd_ohm"]/ref["hammerstad_ohm"]-1)
    passing = sum(bool(r["geometries"]) and all(g["z_diff_ohm"] is not None and
                  abs(g["z_diff_ohm"]/r["target_ohm"]-1) < .10 for g in r["geometries"]) for r in audit["pairs"])
    lines.extend([f"2D finite-difference impedance passes {passing}/32 sections across seven buses within ±10%. "
                  f"At w/h = 2 the zero-thickness microstrip gives {ref['fd_ohm']:.3f} Ω against "
                  f"Hammerstad–Jensen {ref['hammerstad_ohm']:.3f} Ω ({error:.2f}% deviation, 3% limit).", ""])
    table("MIPI inter-pair spread", ["Link", "CLK/D0/D1 spread ps", "Limit ps"],
          [(n, f"{ps:.4f}", "10.0") for n, ps in audit["mipi_ps"].items()])
    table("32 differential sections", ["Bus", "Positive leg", "Skew ps", "Uncoupled mm", "Limit mm",
                                        "Via pairing", "Missing returns", "Target Ω", "2D FD Ω"],
          [(r["bus"], r["net_p"], f"{r['skew_ps']:.3f}", f"{r['uncoupled_mm']:.3f}", r["max_uncoupled_mm"],
            "pass" if r["matched_vias"] else "FAIL", r["missing_returns"], r["target_ohm"],
            ", ".join(sorted({f"{g['z_diff_ohm']:.1f}" if g["z_diff_ohm"] is not None else "unreferenced"
                              for g in r["geometries"]})) or "no coupling") for r in audit["pairs"]])
    table("Wired DRAM byte lanes", ["Signal", "Length mm", "DQS pair mm", "Worst skew ps", "Limit ps"],
          [(n, f"{r['data_mm']:.3f}", " / ".join(f"{v:.3f}" for v in r["strobe_mm"]),
            f"{r['worst_skew_ps']:.3f}", 15) for n, r in audit["dram"].items()])
    table("Loop-critical passives", ["Pad centers", "Distance mm", "Limit mm", "Path mΩ", "F.Cu mΩ"],
          [(n, f"{r['distance_mm']:.3f}", r["limit_mm"], f"{r['r_mohm']:.3f}",
            f"{r['front_mohm']:.3f}" if "front_mohm" in r else "—") for n, r in audit["passives"].items()])
    geom = audit["switch_geometry"]
    lines.extend([f"U9 to L_BB courtyard gap {geom['courtyard_gap_mm']:.3f} mm, permitted 0–1 mm. "
                  "Limits are 5 mm pad separation, 5 mΩ per leg and 5 °C axial rise in the first 1 mm. "
                  "The F.Cu flare must span ≥3 mm and the parallel inner pour ≥2 mm. "
                  "Each pour and stitching bank must carry 5.14 A at 20 °C rise.", ""])

    def switch_row(net):
        r = geom[net]

        def number(k):
            return f"{r[k]:.3f}" if k in r else "—"

        return [net, number("pad_edge_mm"), number("front_mohm"), number("neck_mm"),
                number("neck_width_mm"), number("delta_t_neck_c"), number("flare_mm"),
                number("ampacity_a"), r.get("inner_layer", "—"), number("inner_cut_mm"),
                number("inner_ampacity_a"), "/".join(map(str, r.get("bank_vias", []))) or "—",
                "/".join(f"{v:.3f}" for v in r.get("bank_ampacity_a", [])) or "—"]

    table("L_BB switch pours", ["Net", "Edge gap mm", "F.Cu mΩ", "Neck mm", "Neck width mm", "Rise °C",
                                "Flare mm", "F.Cu A", "Inner", "Inner mm", "Inner A", "Vias per bank", "Bank A"],
          [switch_row(n) for n in ("BB_SW1", "BB_SW2")])
    return "\n".join([*lines, "<!-- copper-end -->"])


def check_disclosures(text, tables):
    require(tables in text, "stale measured copper tables")
    for term in ("blocked for fabrication", "0 live distributor API calls", "0 POs", "FU-023", "Phase 5",
                 "D6 direct 10 µs hard-short", "AM2, H1, B7 and A33", "blind human EE sign-off",
                 "24/64 wired", "48/64 uncaptured", "ADR 0008 §3 #1", "U14.6 → TP12.1",
                 "seven active U5 bucks", "L_BUCK1/2/4/5/6/8/9", "VOUT1", "VOUT2", "PWRON", "VDC",
                 "EXT_EN", "PLDO2", "PLDO6", "C26 = 2.2 µF", "PMIC_VCCIO_1V8", "U57", "1.200 V",
                 "0.47 µH", "0.22 µH", "BUCK1/2/4", "transient", "ADR 0008 §3 #2", "66 µF", "44 µF",
                 "default decoupling", "not fitted", "via-in-pad", "BOARD_GND_LAND", "941 connected",
                 "U6", "R42", "R43", "U4", "R_WAKE_PU", "R_WDIS_PU", "U44", "U54",
                 "R_PMIC_RESETB_PU", "U5.40 RESETB is open-drain", "0.3 µF", "D_EC_BTN",
                 "Rectron BAS70WS", "typical curves only", "Temperature qualification remains open",
                 "10 µA × 45 kΩ = 0.45 V", "≤0.40 V at 0.2 mA", "seven distances to 4.5 mm"):
        require(term in text, "missing disclosure " + term)


def self_test(folder, tree, proof, text, tables, audit):
    passed = []
    intent = read(B / "electrical-intent.json")
    broken = copy.deepcopy(audit["rails"])
    # Replay a 44.3 mm x 80 um 35 um-thick DDR feeder at declared burst.
    name = "VDD_DDR_VDD2_1V1"
    rail = next(r for r in intent["power_rails"] if r["rail_id"] == name)
    r_path = physics.SHEET * 44.3 / 0.080
    broken[name].update(r_eff_mohm=r_path,
                        max_pad_drop_pct=r_path * rail["load_ma_burst"] / (1e4 * rail["v_nom_v"]))
    result = evaluate_measured(intent, broken)
    for code in ("IR_DROP_EXCEEDED", "PDN_IMPEDANCE_EXCEEDED"):
        require(not result["ok"] and any(e.get("subcode") == code and e["target"] == name
                for e in result["errors"]), "measured EE negative " + code)
        passed.append(code)

    def rejected(label, token, action):
        try:
            action()
        except (ValueError, RuntimeError) as exc:
            require(token in str(exc), f"{label} unexpected failure: {exc}")
        else:
            raise ValueError(label + " accepted")
        passed.append(label)

    rejected("missing DQ gate", "missing disclosure", lambda: check_disclosures(text.replace("48/64", ""), tables))
    for token in ("not fitted", "ADR 0008 §3 #2", "C26 = 2.2 µF", "PWRON", "0.22 µH", "via-in-pad",
                  "R_PMIC_RESETB_PU", "Temperature qualification remains open", "typical curves only"):
        rejected("missing " + token, "missing disclosure", lambda: check_disclosures(text.replace(token, ""), tables))
    rejected("missing tables", "stale measured", lambda: check_disclosures(text.replace(tables, ""), tables))
    stale = copy.deepcopy(proof)
    stale["inputs_sha256"]["stackup.kicad_pcb"] = "0" * 64
    rejected("wrong stackup", "Rev B PCB", lambda: check_solver(stale, folder))
    # Mutate one committed output in memory against the actual re-export.
    def drift(label, name, obj):
        rejected(label, "byte drift", lambda: compare(name, encode(obj), (folder / name).read_bytes()))

    dfm = read(B / REPORTS[DFM])
    dfm["report"] = {}
    drift("F8-1", REPORTS[DFM], dfm)
    meta_name = REPORTS[ORCH] + ".sculta-meta.json"
    meta = read(B / meta_name)
    meta["keepouts_3d"] = []
    drift("F8-2", meta_name, meta)
    name = "fab-bundle-manifest.json"
    manifest = read(B / name)
    manifest["section_sha256"]["intent"] = "0" * 64
    drift("F8-3", name, manifest)
    manifest = read(B / name)
    manifest["cpl"][0]["mpn"] = "wrong"
    manifest["section_sha256"]["cpl"] = copper.canonical_json_sha256(manifest["cpl"])
    drift("F8-4", name, manifest)

    def dfm_negative(label, flag, obj, subcode):
        args = arguments(DFM)
        path = folder / (label + ".json")
        path.write_bytes(encode(obj))
        args[args.index(flag) + 1] = path
        if subcode == "LOCKFILE_DRIFT":
            args += ["--lockfile", B / (REPORTS[DFM] + ".sculta-lock.json")]
        result = run(DFM, "eval", [*args, "--json"], 3)
        require(any(d.get("subcode") == subcode for d in result["errors"]), label + " missed " + subcode)
        passed.append(label)

    dfm_negative("F4", "--pcb-metrics", dict(read(B / "pcb-metrics.json"), min_annular_ring_mm=0.05),
                 "HDI_FAB_CAPABILITY")
    budget = read(B / "phone-budget.json")
    budget["bom_budget"]["target_unit_usd"] += 1
    dfm_negative("budget", "--budget", budget, "LOCKFILE_DRIFT")
    cpl = read(B / "cpl-manifest-rows.json")
    cpl[0]["mid_x_mm"] += 0.1
    dfm_negative("CPL", "--cpl-rows", cpl, "LOCKFILE_DRIFT")
    artifacts = read(B / "fab-artifacts-input.json")
    artifacts[0]["sha256"] = "0" * 64
    dfm_negative("artifact", "--fab-artifacts", artifacts, "LOCKFILE_DRIFT")
    dfm_negative("ESD", "--compliance", dict(read(B / "compliance.json"), esd_ports=[]), "PD_SINK_UNPROTECTED")
    facts = read(B / REPORTS[ORCH])["report"]["facts"]
    facts["blob_disclosures"] = [d for d in facts["blob_disclosures"] if d["mpn"] != "LBEE5HY1MW-230"]
    rejected("Wi-Fi disclosure", "blob disclosure drift", lambda: check_blobs(facts))

    # Isolate copper failures from hash checks. Leave the entire pad/net table intact.
    net, = [n[1] for n in tree if isinstance(n, list) and n[0] == "net" and n[2] == "BTN_POWER_N"]
    # Cut the trunk between switch and TVS. Its endpoints change when
    # steering diodes are placed or nearby channels are rerouted.
    def on_button(item, kind):
        return isinstance(item, list) and item[0] == kind and ["net", net] in item

    def length(item):
        coords = {f[0]: tuple(map(float, f[1:])) for f in item
                  if isinstance(f, list) and f[0] in ("start", "end")}
        return math.dist(coords["start"], coords["end"])

    via, = [n for n in tree if on_button(n, "via") and ["at", "172.5", "83.3"] in n]
    trunk = max((n for n in tree if on_button(n, "segment") and ["layer", "In3.Cu"] in n), key=length)
    for label, target in (("SW6 via", via), ("In3 trace", trunk)):
        cut = [n for n in tree if n is not target]
        require(len(cut) == len(tree) - 1, label + " mutation setup")
        rejected(label, "BTN_POWER_N", lambda: check_esd(cut))
    no_ground = [n for n in tree if not (isinstance(n, list) and n[0] == "zone" and ["net_name", "GND"] in n)]
    rejected("ground return", "GND pad", lambda: check_esd(no_ground))
    bad = dict(proof["sma_launch"], s11_db=-14.99)
    rejected("S11", "S11", lambda: solvers.check_rf_bounds(bad, proof["rf_details"]))
    path = folder / "bad-sma.json"
    path.write_bytes(encode(bad))
    result = run("rf-mcp", "eval", [B / "electrical-intent.json", "--sma-launch", path, "--json"], 3)
    require(any(e.get("subcode") == "RF_S11_OUT_OF_BAND" for e in result["errors"]), "RF S11 negative")
    rejected("stale Stage A", "stage_a_manifest_sha256", lambda: check_binding(dict(proof, stage_a_manifest_sha256="0"*64)))
    print(f"PASS {len(passed)} isolated negatives: " + ", ".join(passed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-pending-solver-rebind", action="store_true",
                        help="permit only the pending Stage A audit digest during integration")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if any(not (BIN / tool).is_file() for tool in REPORTS.keys() | {"rf-mcp", "sec-arch-mcp", "thermal-mec-mcp", "ee-verify-mcp"}):
        require("REVB_BIN_DIR" not in os.environ, "incomplete REVB_BIN_DIR")
        prefix = [] if shutil.which("cargo") else ["nix", "develop", "--command"]
        subprocess.run([*prefix, "cargo", "build", "--offline", "--manifest-path", "tools/Cargo.toml"],
                       cwd=ROOT, check=True)
    with TemporaryDirectory(prefix="revb-release-") as temp:
        folder = Path(temp)
        tree = check_inputs(folder)
        check_live()
        check_exports(folder)
        proof = read(solvers.PROOF)
        check_solver(proof, folder)
        check_binding(proof, args.allow_pending_solver_rebind)
        audit, ee = evaluate_copper()
        tables = measurement_tables(audit, ee, proof)
        text = (B / "SLICE-M2-REVB-REPORT.md").read_text()
        check_disclosures(text, tables)
        if args.self_test:
            self_test(folder, tree, proof, text, tables, audit)
        print("Measured copper", dict(Counter(e.split()[0] for e in audit["errors"])))
        print("Measured EE", dict(Counter(e.get("subcode") for e in ee.get("errors", []))))
        require(audit["passed"] and ee["ok"] and ee["summary"]["errors"] == 0,
                "measured copper or EE failures, fabrication blocked")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(f"FAIL Rev B release: {exc}")
