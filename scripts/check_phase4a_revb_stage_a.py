#!/usr/bin/env python3
"""Fail-closed Stage A checks. Run with or without Python optimization."""
import copy
import json
import math
import os
import subprocess
import tempfile
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import generate_phase4a_revb_stage_a as gen
import validate_schemas as vs

from generate_phase4a_revb_stage_a import A, B, BASE, DELTA, ROOT, read, sha


def require(ok, message):
    if not ok:
        raise ValueError(message)


@lru_cache(None)
def schema(name):
    obj = read(ROOT / "schemas" / (name + ".schema.json"))
    require(obj["$schema"] == vs.DRAFT_2020_12, name + " draft")
    return obj


def validate(name, obj):
    errors = vs.validate_instance(obj, schema(name), schema(name))
    if name == "component-truth":
        errors += vs.check_component_truth_invariants(obj)
    require(not errors, f"{name} {obj.get('mpn', '')}: {errors}")


def load():
    audit = read(B / "stage-a-revb-audit.json")
    truth_paths = {m: BASE / link["path"] for m, link in audit["truths"].items()}
    parts = {}
    for p in sorted((B / "parts").glob("*.part-record.json")):
        part = read(p)
        validate("part-record", part)
        require(part["mpn"] not in parts, "duplicate part")
        parts[part["mpn"]] = part
    truths = {}
    for m, path in truth_paths.items():
        t = read(path)
        validate("component-truth", t)
        require(t["mpn"] == m and sha(path.read_bytes()) == audit["truths"][m]["sha256"], m + " digest")
        ids = [p["pin_id"] for p in t["pins"]]
        require(len(ids) == len(set(ids)), m + " duplicate pin")
        if path.parent == B / "truths":
            require(t["part_record_sha256"] == sha(gen.encode(parts[m])), m + " part link")
            require(all(p["provenance"]["source_sha256"] == t["provenance"]["datasheet_sha256"]
                        for p in t["pins"]), m + " pin source")
        else:
            original = path.parent.parent / "parts" / path.name.replace("component-truth", "part-record")
            require(t["part_record_sha256"] == sha(original.read_bytes()), m + " original part link")
        truths[m] = t
    intent = read(B / "electrical-intent.json")
    validate("electrical-intent", intent)
    for e in intent["instances"]:
        if "truth_sha256" in e:
            require(audit["truths"][e["mpn"]]["sha256"] == e["truth_sha256"], e["refdes"] + " Rev B link")
    return dict(audit=audit, intent=intent, parts=parts, truths=truths, bom=read(B / "bom-revb.yaml"),
                lock=read(B / "bom-revb.lock.json"), module=read(B / "u4-pinout.json"),
                clamp=read(B / "d6-qualification.json"), silicon=read(B / "silicon-closure-addendum.json"),
                decks={p.stem: p.read_text() for p in (B / "spice").glob("*.sp")})


def check_bom(data):
    parts, bom, lock = data["parts"], data["bom"], data["lock"]
    refs = {}
    total = Decimal(0)
    for line, row in zip(bom["lines"], lock["lines"], strict=True):
        mpn = line["mpn"]
        require(all(row[k] == line[k] for k in ("refdes", "mpn", "dnp")), "lock line " + mpn)
        for ref in row["refdes"]:
            require(ref not in refs, "duplicate ref " + ref)
            refs[ref] = mpn
            require(row["dnp"] == (ref in gen.DNP), "stuffing " + ref)
        qty = 0 if row["dnp"] else len(row["refdes"])
        require(row["qty_per_board"] == qty, "quantity " + mpn)
        tier = row["tier_allocations"]["5"]
        offer, = parts[mpn]["offers"]
        price, = offer["price_breaks"]
        unit = Decimal(tier["unit_price"])
        require(price["qty"] == 5 and Decimal(str(price["unit_price_usd"])) == unit, "price " + mpn)
        require(tier["required_qty"] == 5*qty and Decimal(tier["parts_cost"]) == unit*5*qty, "cost " + mpn)
        total += unit*qty
        require(tier["is_stale"] and tier["stock_qty"] == offer["in_stock_qty"], "stock " + mpn)
        require(tier["provider"] == offer["distributor"] and tier["distributor_sku"] == offer["sku"],
                "source " + mpn)
        if offer["distributor"] == "OFFLINE":
            require(offer["in_stock_qty"] == 0 and tier["fetched_at"] is None and
                    parts[mpn]["provenance"]["fetched_at_utc"] == gen.UNKNOWN and
                    gen.ESTIMATE in row["risk_flags"] and "FU-023" in row["risk_flags"], "estimate " + mpn)
    require(total == Decimal(lock["tier_totals_amortized"]["5"]), "extended total")
    placed = {p["refdes"] for p in read(BASE / "kicad-revb/netlist-revb.json")["components"] if p["in_bom"]}
    require(len(lock["lines"]) == data["audit"]["bom_line_count"] == 158 and
            len(placed) == 384 and len(refs) == 385 and set(refs) == placed | {"J_M2"} and
            refs["J_M2"] == "REQ-M2-KEY-B-3052" and refs["U4"] == "RM520N-GL", "BOM/PCB coverage")
    require(set(refs.values()) == set(parts), "orphan part")
    require(all(refs.get(f"L_BUCK{i}") == "MWTC201610SR47MT" for i in (1, 2, 4, 5, 6, 8, 9))
            and total == Decimal("542.49945"), "cached U5 inductor allocation")
    # The frozen M1 intent reserves D6 with a placeholder. The Stage A
    # BOM and qualification bind its replacement until Rev B capture lands.
    expected = {e["refdes"]: e["mpn"] for e in data["intent"]["instances"]}
    if expected["D6"] == "SCHOTTKY_CLAMP_TBD_M2_QUAL":
        expected["D6"] = "PMEG2020AEA"
    require(all(refs.get(ref) == mpn for ref, mpn in expected.items()), "intent coverage")
    require(not {"W25Q256JWEIQ", "EG25GGB-MINIPCIE", "TPS62A06DRLR"}.intersection(parts), "retired SKU")
    for net, (uf, names) in gen.BYPASS.items():
        actual = sum({"CL10A106KP8NNNC": 10, "REQ-4U7-10V": 4.7}.get(refs.get(n), 0) for n in names)
        require(actual == uf == data["audit"]["u6_bypass"][net]["total_uf"], "U6 " + net)
    for link in read(gen.PINMUX)["u47_usb3_iso_wiring"]["redcap_reserved_ss_stuffing_links"]["links"]:
        ref = link["refdes"]
        require(refs.get(ref) == ("REQ-100NF-0201" if ref.startswith("C") else "REQ-0R-0201"), ref)
    require(all(refs.get(r) == "REQ-0R" for r in ("R_PCM_DIN", "R_PCM_DOUT", "R_PCM_SYNC", "R_PCM_CLK")),
            "PCM straps")
    for mpn in gen.D17_ESTIMATES:
        require(parts[mpn]["offers"][0]["distributor"] == "OFFLINE", "D17.2 estimate " + mpn)
    return refs


DECKS = {
    "d6_u51_powerdown_clamp": ("B_Q_U51_DIS en 0", "R_PD2_PD pd2 0 10k", "R_U51_EN_PU hold en 100k",
                              "12.052m 1.746", "Chold heldout 0 47u", "Rhold heldout 0 161.6",
                              "B_U51_source 0 heldout I=ternary_fcn(time<52u",
                              "Vslow bounded_in 0 PWL(0 1.854 4m 0)", "Vfast fault_in 0 PWL(0 1.854 10u 0)",
                              "B_D6_slow d6_slow bounded_in", "B_D6_fast d6_fast fault_in",
                              "orderly_out_v", "bounded_delta_max", "hard_short_clamp_peak"),
    "u51_cnr_ss_dnp_startup": ("400u 1.8", "1.39", "1.92m-settle-1m", "2m-settle", "slow_settle"),
    "u9_low_vin_and_vcc_decay": ("Cvcc1 vcc 0 10u", "Cvcc2 vcc 0 10u", "Rpu vcc pg 47k",
                                "Rpd pg 0 100k", "506u", "Rbleed bb 0 100", "L_BB sw1 0 4.7u",
                                "L_BB_eff sw1 0 3.5u", "R_COMP_U9 comp comp_series 10k",
                                "C_COMP_U9 comp_series 0 4.7n", "C_HF_U9 comp 0 100p",
                                "comp_step_v", "ilim_margin", "sys_cap_margin"),
}


def static_deck(name, text):
    lines = [s.strip() for s in text.splitlines()[1:] if s.strip() and not s.lstrip().startswith("*")]
    require(lines and lines[-1] == ".end" and lines.count(".end") == 1, name + " terminator")
    require(sum(s.startswith(".tran ") for s in lines) == 1, name + " transient")
    require(sum(s.startswith(".meas tran ") for s in lines) >= 4, name + " measurements")
    names = set()
    for s in lines:
        words = s.split()
        tag = words[0].lower()
        if tag.startswith("."):
            require(tag in {".param", ".func", ".tran", ".meas", ".end"}, name + " external directive")
        else:
            require(tag[0] in "rcvbli" and tag not in names and len(words) >= 4, name + " element " + s)
            names.add(tag)
        require(s.count("(") == s.count(")") and s.count("{") == s.count("}") and s.count("'") % 2 == 0,
                name + " delimiter")
    require(all(t in "\n".join(lines) for t in DECKS[name]), name + " coverage")


def check(data):
    audit, clamp, si = data["audit"], data["clamp"], data["silicon"]
    require(audit["po_count"] == audit["live_api_calls"] == 0 and
            audit["supply_refresh_mode"] == "OFFLINE_CACHED_NO_LIVE_API", "offline scope")
    require(audit["truth_count"] == len(data["truths"]) and audit["part_record_count"] == len(data["parts"]),
            "inventory")
    refs = check_bom(data)
    d19 = {
        "0402WGF4643TCE": ["R31"], "0402WGF1003TCE": ["R32", "R34", "R_FB6_DN"],
        "0402WGF2002TCE": ["R_FB6_UP", "R_U57_FB_DN"], "REQ-120K-0402": ["R33"],
        "0402WGF1002TCE": ["R_U5_EXTEN_PD", "R_U5_VDC_PD", "R_U57_FB_UP", "R_PMIC_RESETB_PU"],
        "PMEG2020AEA": ["D_PWRON"], "BAS70WS": ["D_EC_BTN"], "TPS7A5201RPSR": ["U57"],
        "REQ-2U2-0402": ["C26", "C_PLD02"], "CL05A105KA5NQNC": ["C_U5_VCCA", "C_U5_VCC11"],
        "CL21A476MQYNNNE": [f"C_BUCK{i}_{k}" for i in (1, 2, 4) for k in "AB"],
        "CL21A226MAQNNNE": ["C_U57_IN", "C_U57_OUT", *[f"C_BUCK{i}_IN" for i in (1, 2, 4, 5, 6, 8, 9)],
                            *[f"C_BUCK{i}_{k}" for i in (5, 6, 8, 9) for k in "AB"]],
    }
    for mpn, parts in d19.items():
        require(all(refs.get(ref) == mpn for ref in parts), "D19 population " + mpn)
    diode = data["parts"]["BAS70WS"]
    require(diode["manufacturer"] == audit["ec_button"]["manufacturer"] == "Rectron"
            and diode["package"]["name"] == "SOD323" and diode["offers"][0]["distributor"] == "OFFLINE",
            "D20 EC button diode source")
    rails = {r["rail_id"]: r for r in data["intent"]["power_rails"]}
    aon, cam = rails["1V8_AON"], rails["VDD_CAM_1V2_PRE"]
    source = "power.cam_ldo_1v2.U57"
    require(source == cam["source_ref"] and source in aon["sinks"] and "switching_freq_mhz" not in cam
            and (aon["load_ma_burst"], aon["load_ma_steady"]) == (1081, 359), "U57 source and load")
    edges = {(e["from_rail"], e["to_rail"], e["delay_ms"]) for e in data["intent"]["sequencing_edges"]}
    require({("VSYS_NVDC", "VDD_CAM_2V8_PRE", 2), ("1V8_AON", "VDD_DDR_VDD2_1V1", 1),
             ("VDD_DDR_VDD2_1V1", "VDD_DDR_VDDQ_0V6", 3), ("1V8_AON", "VDD_CAM_1V2_PRE", 0)}
            <= edges, "D19 sequencing")
    screen = si["u5_buck_screen"]
    require(screen == gen.buck_screen(data["intent"]) and screen["isat_requirement_a"] == 4.0
            and screen["mpn"] == "MWTC201610SR47MT"
            and {row["refdes"] for row in screen["rows"]} == {f"L_BUCK{i}" for i in (1, 2, 4, 5, 6, 8, 9)}
            and all(row["burst_a"] < row["i_peak_nominal_l_a"] < row["i_peak_min_l_a"] < 4.0
                    for row in screen["rows"]), "U5 buck sizing")
    loop = audit["u9_loop_stability"]
    require(loop["status"] == gen.LOOP and loop["fsw_khz"] == 400 and
            loop["nominal_inductance_uh"] == 4.7 and loop["isat_min_a"] >= 12 and
            loop["effective_inductance_min_uh"] == 3.5 > loop["effective_inductance_exclusive_min_uh"] ==
            1200 / loop["fsw_khz"] == 3.0 and refs.get(loop["inductor"]) == "REQ-4U7-12A", "U9 stability")
    comp = loop["compensation"]
    require((comp["comp_pin"], comp["agnd_pin"], comp["r_ohm"], comp["c_nf"], comp["c_hf_pf"]) ==
            (15, 17, 10000, 4.7, 100) and
            [(comp[k], refs.get(comp[k])) for k in ("series_resistor", "series_capacitor", "shunt_capacitor")] ==
            [("R_COMP_U9", "REQ-10K-COMP"), ("C_COMP_U9", "REQ-4N7"), ("C_HF_U9", "REQ-100PF-C0G")],
            "U9 COMP")
    require(len(data["module"]["positions"]) == 75, "U4 position count")
    module = {p["pin"]: p for p in data["module"]["positions"]}
    require(set(module) == set(range(1, 76)) and module[24]["name"] == "VDDIO_1V8" and
            module[24]["direction"] == "power_out", "U4 power output")
    for n in (29, 31, 35, 37):
        require("RESERVED" in module[n]["redcap"], "RedCap SS")
    for ref, num, name in (("U9", 15, "COMP"), ("U9", 17, "AGND"), ("U9", 18, "VCC"), ("U24", 3, "WP_N_IO2"), ("U46", 4, "Y"),
                           ("U47", 2, "OEn"), ("U48", 5, "QOD"), ("U49", 1, "B"), ("U50", 1, "B"),
                           ("U51", 9, "FB"), ("U52", 6, "C"), ("U53", 6, "CLR_N"),
                           ("U54", 3, "MR_N"), ("U55", 2, "B"), ("U56", 4, "Y")):
        pins = {p["pin_id"]: p["name"] for p in data["truths"][refs[ref]]["pins"]}
        require(pins.get(str(num)) == name, f"{ref}.{num}")
    require(clamp["status"] == audit["d6_qualification_status"] == gen.CLAMP and
            clamp["unbounded_fault_current"] and clamp["limit_v"] == .30 and
            clamp["mpn"] == refs.get("D6") == "PMEG2020AEA" and
            clamp["anode"] == "VDD_USB3_PHY_0V85" and clamp["cathode"] == "1V8_AON", "D6 release guard")
    require(clamp["ratings"] == {"forward_a": 2, "reverse_v": 20} and
            clamp["diode_vf_max_mv_at_25c"] == {"10mA": 220, "100mA": 290, "2A": 525}, "PMEG2020AEA")
    require(clamp["fault_start_v"] == 1.854 and clamp["bounded_slew_us"] == 4000 and
            clamp["fault_fall_us"] == 10 and clamp["fault_status"] == "PHASE_5_BENCH_DIRECT_1V8_AON_HARD_SHORT" and
            clamp["tracking_current_a"] == [4.635, 8.7138] and clamp["preload_ma_at_0v86"] == 5.375, "D6 current")
    shutdown = clamp["shutdown"]
    require((shutdown["ec_pin"], shutdown["ec_pin_number"], shutdown["assert_level"]) == ("U3.PD2", 54, 1) and
            shutdown["fet"] == "Q_U51_DIS" and shutdown["fet_mpn"] == refs.get("Q_U51_DIS") == "DMN2058U" and
            (shutdown["gate_pulldown"], shutdown["gate_pulldown_ohm"], refs.get("R_PD2_PD")) ==
            ("R_PD2_PD", 10000, "0402WGF1002TCE") and
            (shutdown["en_pullup"], shutdown["en_pullup_ohm"], refs.get("R_U51_EN_PU")) ==
            ("R_U51_EN_PU", 100000, "REQ-100K") and
            (shutdown["en"], shutdown["en_pullup_rail"], shutdown["subsequent_rail"]) ==
            ("U51.EN", "1V8_AON", "BUCK8"), "U51 shutdown")
    residual = .86 * math.exp(-clamp["hold_ms"] / (161.6 * .047))
    require(clamp["hold_ms"] >= 12 and math.isclose(clamp["residual_v"], residual, abs_tol=1e-6) and
            residual <= clamp["orderly_target_v"] == .18 < clamp["release_threshold_v"] == .20, "D6 residual")
    require(si["fu009_dram_ball_status"] == audit["fu009_dram_ball_status"] == gen.DRAM and
            si["a6_disposition"] == "no_connect" and si["odt_rail"] == "VDD_DDR_VDD2_1V1" and si["pullup_ohm"] == 10000 and
            [(r["ball"], r["old_endpoint"], r["pullup"]) for r in si["dram"]] ==
            [("AM2", "U21.G2", "R_ODT_21A"), ("H1", "U21.T2", "R_ODT_21B"),
             ("B7", "U22.G2", "R_ODT_22A"), ("A33", "U22.T2", "R_ODT_22B")] and
            all(refs.get(r["pullup"]) == "0402WGF1002TCE" for r in si["dram"]), "FU-009")
    require(si["ac39"]["hw_tshut_mode"] == 0 and not si["ac39"]["connected"] and
            si["ac39"]["alternate_ball"] == "W41" and not si["ac39"]["alternate_connected"], "AC39/W41")
    require(len(si["strap_table"]) == 7 and si["selected_level"] == 6 and si["strap"] == "SARADC_IN0_BOOT" and
            si["strap_table"][5] == dict(level=6, rup_ohm=100000, rdown_ohm=499000, adc=3412,
                                         boot_order="FSPI_M2 → USB") and
            si["boot_divider"] == dict(up_ref="R_BOOT_UP", up_net="1V8_AON", down_ref="R_BOOT_DN",
                                       down_net="GND", maskrom_test_pad="TP_BOOT_MASKROM") and
            (refs.get("R_BOOT_UP"), refs.get("R_BOOT_DN"), refs.get("TP_BOOT_MASKROM")) ==
            ("REQ-100K", "REQ-499K", "REQ-TEST-PAD"), "AW15")
    require(audit["d17_2"] == dict(u9_loop=gen.LOOP, u51_d6_shutdown=gen.CLAMP, aw15="LEVEL_6_LOCKED",
                                   odt_ca="FOUR_PULLUPS_LOCKED_A6_QUARANTINED", tshut="CRU_UNWIRED"),
            "D17.2 closure inventory")
    require(data["decks"].keys() == DECKS.keys(), "deck inventory")
    for name, deck in data["decks"].items():
        static_deck(name, deck)


def negatives(data):
    modem = "RM520N-GL"
    tests = [
        (("audit", "po_count"), 1, "offline scope"),
        (("audit", "live_api_calls"), 1, "offline scope"),
        (("audit", "u9_loop_stability", "status"), "QUALIFIED", "U9 stability"),
        (("silicon", "u5_buck_screen", "rows", 0, "i_peak_min_l_a"), 4.1, "U5 buck sizing"),
        (("silicon", "u5_buck_screen", "isat_requirement_a"), 3.0, "U5 buck sizing"),
        (("audit", "truth_count"), 0, "inventory"),
        (("lock", "lines", 0, "qty_per_board"), 42, "quantity"),
        (("lock", "lines", 0, "tier_allocations", "5", "unit_price"), "999", "price"),
        (("parts", modem, "offers", 0, "in_stock_qty"), 500, "stock"),
        (("parts", modem, "provenance", "fetched_at_utc"), gen.STAMP, "estimate"),
        (("audit", "u6_bypass", "REGN", "total_uf"), 1, "U6 REGN"),
        (("audit", "u6_bypass", "SYS", "total_uf"), 10, "U6 SYS"),
        (("audit", "u6_bypass", "BAT", "total_uf"), 0, "U6 BAT"),
        (("module", "positions", 23, "direction"), "input", "U4 power"),
        (("module", "positions", 28, "redcap"), "USB", "RedCap"),
        (("truths", "TPS3808G15DBVR", "pins", 2, "name"), "CT", "U54.3"),
        (("truths", "SN74LVC1G74DCUR", "pins", 5, "name"), "Q", "U53.6"),
        (("clamp", "status"), "QUALIFIED", "D6 release"),
        (("clamp", "limit_v"), .4, "D6 release"),
        (("clamp", "anode"), "1V8_AON", "D6 release"),
        (("clamp", "diode_vf_max_mv_at_25c", "10mA"), 250, "PMEG2020AEA"),
        (("clamp", "shutdown", "ec_pin_number"), 53, "U51 shutdown"),
        (("audit", "u9_loop_stability", "effective_inductance_min_uh"), 2.2, "U9 stability"),
        (("audit", "u9_loop_stability", "compensation", "comp_pin"), 17, "U9 COMP"),
        (("silicon", "ac39", "alternate_connected"), True, "AC39/W41"),
        (("silicon", "dram", 0, "pullup"), "R_ODT_22A", "FU-009"),
        (("clamp", "tracking_current_a", 1), .01, "D6 current"),
        (("clamp", "hold_ms"), 5, "D6 residual"),
        (("silicon", "dram", 0, "old_endpoint"), "U21.T2", "FU-009"),
        (("silicon", "strap_table", 5, "rdown_ohm"), 100000, "AW15"),
        (("silicon", "ac39", "connected"), True, "AC39"),
    ]
    for name, deck in data["decks"].items():
        tests.append((("decks", name), deck.replace(".end", ""), "terminator"))
        tests.append((("decks", name), deck.replace(DECKS[name][-1], "missing"), "coverage"))
    for path, value, expected in tests:
        bad = copy.deepcopy(data)
        target = bad
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        try:
            check(bad)
        except ValueError as exc:
            require(expected in str(exc), f"wrong failure for {path}: {exc}")
        else:
            raise ValueError(f"mutation survived: {path}")
    return len(tests)


def binaries():
    # Permit an existing primary-checkout build in a linked worktree.
    locations = [ROOT / "tools/target/debug"]
    if "REVB_BIN_DIR" in os.environ:
        locations.insert(0, Path(os.environ["REVB_BIN_DIR"]))
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, text=True, capture_output=True)
    if common.returncode == 0:
        locations.append((ROOT / common.stdout.strip()).resolve().parent / "tools/target/debug")
    for folder in locations:
        tools = [folder / n for n in ("ee-verify-mcp", "sec-arch-mcp", "fw-hil-mcp")]
        if all(exe.is_file() for exe in tools):
            return tools
    raise ValueError("Build local ee-verify-mcp, sec-arch-mcp and fw-hil-mcp or set REVB_BIN_DIR")


def verify_mcp(data):
    ee, sec, fw = binaries()
    truth_args = [item for link in data["audit"]["truths"].values() for item in ("--truth", BASE / link["path"])]
    budget = read(A / "phone-budget.json")
    budget["security_policy"] = read(B / "security-policy-revb.json")
    validate("phone-budget", budget)
    dts = (DELTA / "rk3588s-openphone-revb.dts").read_bytes()
    # Frozen M1 DTS is generated from the M1 rail list and sequencing.
    # Check its exact interface with the release pinmux and updated truths.
    m1 = read(gen.INTENT)
    require(m1["pinmux_assignments"] == data["intent"]["pinmux_assignments"], "pinmux drift")
    bundle = dict(intent=m1, truths=list(data["truths"].values()), existing_dts=dts.decode())

    def evaluate(command, stdin=None, expected=0):
        result = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=60)
        require(result.returncode == expected, f"{command[0].name}: {result.stdout} {result.stderr}")
        report = json.loads(result.stdout)
        validate("verifier-report", report)
        if not expected:
            require(report["ok"] and not report["summary"]["errors"], command[0].name)
            print(f"{command[0].name}: {report['summary']['errors']} errors, {report['summary']['warnings']} warnings")
        return report

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "budget.json"
        path.write_bytes(gen.encode(budget))
        args = ["eval", B / "electrical-intent.json", *truth_args, "--budget"]
        report = evaluate([ee, *args, path])
        require(report["metrics"]["truths_matched"] == len(data["truths"]), "EE truth coverage")
        policy_args = ["--boot-nor-mux", DELTA / "boot-nor-mux.json",
                       "--ec-protocol", ROOT / "firmware/ec/protocol/ap_ec_i2c_protocol.json"]
        report = evaluate([sec, *args, path, *policy_args])
        facts = report["facts"]
        require(facts["boot_nor_mux_verified"] and any(
            e["mpn"] == "RM520N-GL" and e["status"] == "allowed_by_exception" and
            e["adr_ref"] == "ADR-0010" and not e["dma_capable"] for e in facts["blob_disclosures"]),
            "security disclosure")
        rejected = evaluate([sec, *args, A / "phone-budget.json", *policy_args], expected=3)
        require(any(e["subcode"] == "BLOB_POLICY_VIOLATION" and "RM520N-GL" in e["target"]
                    for e in rejected["errors"]), "Rev A policy failed to reject new modem")
    report = evaluate([fw, "eval", "-"], json.dumps(bundle))
    require(report["facts"]["generated_dts_sha256"] == sha(dts), "DTS drift")
    # Exercise D19's rail graph independently. The archived M1 DTS is
    # immutable and cannot describe the new camera regulator.
    release = dict(intent=data["intent"], truths=bundle["truths"])
    evaluate([fw, "eval", "-"], json.dumps(release))


def pin_audit(components, truths):
    """Match package IDs first. Never infer an IC pin from its routed net."""
    delta = read(gen.PINMUX)
    silicon = read(DELTA / "silicon-bsdl-audit.json")
    ap = silicon["u1_rk3588s_1253_ball_audit"]
    ec = silicon["u3_stm32u575rit6_ds13737_audit"]
    ballmap = read(ROOT / delta["ballmap_ref"])
    require(ballmap["datasheet_sha256"] == ap["datasheet_sha256"] and not ap["conflict_count"]
            and not ec["pin_conflict_count"], "silicon reconciliation")
    balls = {p["ball_id"]:p for p in ballmap["balls"]}
    gpios = {str(p["pin"]):p for p in ec["all_64_pins"]}
    moved = {p["ball_id"]:p for p in delta["u1_delta"]}
    added = {str(p["pin_number"]):p for p in delta["u3_delta"]}
    # USB supply aliases and FU-009 guard names are board labels.
    aliases = dict(H34="VDD_USB3_PHY_1V8", J36="VDD_USB3_PHY_0V85", AT10="VDD_3V3_IO",
                   AT11="VDD_LOGIC_0V75", AT12="VDD_LOGIC_0V75", AT13="1V8_AON", AT14="1V8_AON",
                   AN37="VSS_AN37_FU009_GUARD", AN38="VSS_AN38_FU009_GUARD")
    # Unchanged AP/EC signals inherit the frozen capture's direction.
    carry = {(c["refdes"],str(p.get("footprint_pad",p["pin_id"]))):p for c in read(A / "netlist-spec.json")["components"]
             if c["refdes"] in ("U1","U3") for p in c["pins"]}
    counts = {}
    for ref, c in components.items():
        if not ref.startswith("U"):
            continue
        t = truths[c["mpn"]]
        pins = {p["pin_id"]:p for p in t["pins"]}
        if ref == "U5":
            require(t["provenance"]["datasheet_sha256"] ==
                    "a76cfc8406394438bf195cc2b39a77bf346096a6357d93cc37ccdc59a1f3a141", "U5 Rev 1.5")
            require(set(pins) == {str(i) for i in range(1,70)} and
                    [pins[str(i)]["name"] for i in range(1,70)] == gen.PMIC_NAMES, "U5 package")
        counts[ref] = 0
        for p in c["pins"]:
            n, name, d = p["pad_num"], p["name"], p["direction"]
            label = f"{ref}.{n} {name}"
            require(n == p["pin_id"] and p["no_connect"] == (not p["net"]), label + " pin status")
            if p["no_connect"] and ref != "U5":
                continue
            if ref == "U1":
                ball = balls[n]
                require(ball["classification"] != "nc", label)
                if n in moved:
                    require(moved[n]["ballmap_pin_name"] == ball["pin_name"] and
                            moved[n]["rev_b_signal"] == name and d == "passive", label + " mux")
                elif n in aliases:
                    require(name == aliases[n] and (d,ball["classification"]) in
                            (("ground","ground"), ("passive","power")), label + " USB or guard")
                else:
                    require((name == ball["pin_name"] or name in ball["pin_name"].split("/"))
                            and d == carry[ref,n]["direction"], label + " ballmap")
            elif ref == "U3":
                gpio = gpios[n]["pin_name"].replace("-", "_")
                require((name == gpio or name.startswith(gpio+"_")) and
                        (n not in added or added[n]["pin_name"] == name), label + " DS13737")
                expected = "output" if n == "54" else "passive" if n in added or n in {
                    str(k) for v in ec["power_ground_system_pins"].values() for k in v if k != 7
                } else carry[ref,n]["direction"]
                require(d == expected, label + " direction")
            else:
                require(n in pins, label + " missing truth")
                spec = pins[n]
                require(name == spec["name"], label + " name")
                require(d == spec["direction"] or (ref == "U24" and n in ("3","7") and
                        d == "input" and spec["direction"] == "bidir"), label + " direction")
            counts[ref] += bool(p["net"])
    require(counts["U1"] == 191 and counts["U3"] == 59 and len(counts) == 57
            and sum(counts.values()) == 941, "IC pin coverage")
    return counts


def main():
    outputs = gen.generate()
    for name, expected in outputs.items():
        require((B / name).read_bytes() == expected, "regenerate " + name)
    for folder in ("parts", "truths"):
        require({str(p.relative_to(B)) for p in (B / folder).glob("*.json")} ==
                {name for name in outputs if name.startswith(folder + "/")}, "unexpected " + folder)
    data = load()
    check(data)
    n = negatives(data)
    components = {c["refdes"]:c for c in read(BASE / "kicad-revb/netlist-revb.json")["components"]}
    counts = pin_audit(components, data["truths"])
    bad = copy.deepcopy(data["truths"])
    bad["BQ25890RTWR"]["pins"] = [p for p in bad["BQ25890RTWR"]["pins"] if p["pin_id"] != "16"]
    try:
        pin_audit(components, bad)
    except ValueError as exc:
        require("U6.16" in str(exc) and "missing truth" in str(exc), "wrong missing-pin diagnostic")
    else:
        raise ValueError("connected pin missing from truth accepted")
    print(f"PASS {len(counts)} ICs, {sum(counts.values())} connected pins including U1 191 and U3 59")
    verify_mcp(data)
    print(f"PASS Stage A: {len(data['truths'])} truths, {len(data['parts'])} PartRecords, "
          f"{len(data['lock']['lines'])} BOM lines / 385 refdes, {len(data['audit']['d17_2'])} D17.2 dispositions, 3 static decks, {n+2} negative tests, 0 POs.")
    print("OPEN: U9 loop and D6 bench qualification, four A6 vendor dispositions.")


if __name__ == "__main__":
    main()
