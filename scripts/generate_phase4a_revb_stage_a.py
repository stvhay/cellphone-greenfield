#!/usr/bin/env python3
"""Materialize Stage A from frozen M1, cached release snapshots and reviewed design inputs.

No wall clock, network or distributor client. All paths in the manifest are carrier-relative.
"""
import argparse
import hashlib
import json
import math
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "designs/phase4a-carrier"
A, B, DELTA = (BASE / d for d in ("rev-a-release", "rev-b-release", "rev-b-delta"))
INTENT = DELTA / "electrical-intent-revb.json"
PINMUX = DELTA / "rev-b-pinmux-delta.json"
STAMP = "2026-12-22T00:00:00Z"  # revision epoch for engineering extractions
UNKNOWN = "1970-01-01T00:00:00Z"  # required PartRecord timestamp, no fetch
ESTIMATE = "OFFLINE_ESTIMATE_PENDING_LIVE_PRE_PO_QUOTE"
CLAMP = "CONTROLLED_SHUTDOWN_DESIGNED_SECONDARY_CLAMP_PENDING_VERIFICATION"
LOOP = "DESIGNED_PENDING_LIVE_NGSPICE_VERIFICATION"
D17_ESTIMATES = {"REQ-4U7-12A", "REQ-10K-COMP", "REQ-4N7", "REQ-100PF-C0G",
                 "DMN2058U", "0402WGF1002TCE", "REQ-100K", "PMEG2020AEA",
                 "REQ-499K", "REQ-TEST-PAD"}
DRAM = "ODT_CA_PULLUPS_REQUIRED_A6_NC_PENDING_VENDOR_CONFIRMATION"
TI = "Texas Instruments"
AON = "1V8_AON"


def read(path):
    return json.loads(path.read_bytes())


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def filename(mpn, kind):
    return re.sub(r"[^a-z0-9_.-]", "_", mpn.lower()) + "." + kind + ".json"


# Document fingerprints, printed PDF page of pin table, physical package, reserved
# board envelope (planning dimensions, NOT guaranteed package maxima), USD allowance.
DEVICES = {
    "U4": ("Quectel RM520N-GL Hardware Design V1.0 2022-07-15",
           "139583b38ce1fd47be76d73d47e44902bfd152510dd486956fc54022be0ec179",
           19, "M.2 Key-B 3052 (-AA)", (32, 55, 6), 150),
    "U9": ("TI SLVSH28A", "e6c43e81cf061644829df94d5a31c01b3ed27999af6bbe71f8ea0837e32e2d92",
           3, "VQFN-HR-21 RYQ", (4, 6, 1.5), 5),
    "U24": ("Winbond W25Q256JW SPI Rev J 2021-03-10",
            "9032c4063ead2036bac01a3f49a74c4c6684bf7a0c40c01555505a56d70d1b2a",
            6, "WSON-8 E 8x6", (9, 7, .8), 7),
    "U46": ("TI SCES219W", "58f445df950a01435493e62963d07d8d80813180c6da5b8ca5c853df364ebf93",
            3, "SOT-23-5 DBV", (4, 4, 1.6), .2),
    "U47": ("TI SLASEP7A", "5a8e6d1c52b5a00d98222a867a4aa34fbf1d4d43d68f0a9d65885ddc81894353",
            3, "VQFN-20 RKS", (3.5, 5.5, 1.5), 3),
    "U49": ("TI SCES416O", "e329ed48af78c08ebbb3be8954a1a44fc44741718c26281891e5ed0e5a17a943",
            3, "SOT-23-6 DBV", (4, 4, 1.6), .3),
    "U50": ("TI SCES417M", "c9074be7d6d38856e53c11dd80f1bb53320324aac02ecbdead5b24f95c254ee6",
            3, "SOT-23-6 DBV", (4, 4, 1.6), .3),
    "U51": ("TI SBVS295A", "c175a1861cb8e09cc46b01fa9dd3e307052ccd55d5fef9584fbbc920de12a3e4",
            3, "VQFN-12 RPS", (3.2, 3.5, 1.5), 3),
    "U53": ("TI SCES794G", "e46a5a867fec742290000dca5ed3b291535f3c4418ef2ae267acc4ab51b26d8a",
            4, "VSSOP-8 DCU", (4, 4, 1.5), .5),
    "U54": ("TI SBVS050N", "b25476cfb25be6ec75733b5a468123cc01a57996e4d75981cef11523876b0c83",
            4, "SOT-23-6 DBV", (4, 4, 1.6), 1),
}
NOTES = {
    "U4": "-AA USB/PCIe variant. USB only behind SW1, U10/U47. Leave PCIe NC. See u4-pinout.json "
          "for all 75 positions including analog lanes. Table 43 only rates VCC and digital pins. "
          "Use 1.8 V logic, confirm USIM and interface exceptions before layout. 4 A is board budget.",
    "U9": "MODE low, ISP=ISN=VOUT, EXTVCC and CDC open. PG pulled up from VCC only. "
          "Control maximum is min(6 V,VCC+0.3 V) except EN. BOOT values relative to matching SW. "
          "Type-II from COMP pin 15 to AGND pin 17. Verify buck/boost loop margins, low-VIN ILIM and bootstrap refresh.",
    "U24": "§3.2, §8.1.1 p.25, §§10.6–10.7 pp.94–96. EP to GND per §10.2. IM factory QE=0, EFh 80h 19h. "
           "PC2 controls /WP. Read back QE on each boot. IO ceiling tracks VCC+0.4 V.",
    "U46": "OR with Ioff. U46 gates wake, U55 gates FSPI trap. Driven output <= VCC+0.5 V.",
    "U47": "EP to GND per §9.2.1.2. RSVD1/2 to VCC. SEL low selects B. OEn high isolates. Control limit VCC+0.4 V.",
    "U49": "Schmitt AND with B=GND. U49 on 1V8_AON, U52 on VDD_BB_1V8_SW. "
           "A is input per function table despite type G typo. Driven Y <= VCC+0.5 V.",
    "U50": "Schmitt NAND with B=GND. Driven Y <= VCC+0.5 V.",
    "U51": "IN on 1V8_AON. EN pulled up to IN and pulled low by Q_U51_DIS at orderly shutdown. Thermal pad to ground. "
           "BIAS open. NR/SS and CFF DNP. Kelvin FB at J36. OUT <= min(instantaneous VIN+0.30 V, 7 V).",
    "U53": "D and PRE_N high, CLK from PB9, CLR_N from U56. Driven outputs <= VCC+0.5 V.",
    "U54": "DBV MR_N from U49.Y, SENSE on U48 output. CT via 100k to VDD, CT <= VDD+0.3 V. "
           "RESET_N open drain to switched pull-up. Delay 180..420 ms.",
}
# Pin order is physical, one-based. Supply-relative limits are represented at
# nominal bias in this scalar schema. The dynamic inequalities above govern.
PINS = {
    "U9": "EN/UVLO MODE PG CC DITH/SYNC FSW VIN SW1 PGND SW2 VOUT ISP ISN FB COMP CDC AGND VCC BOOT2 BOOT1 EXTVCC",
    "U24": "CS_N DO_IO1 WP_N_IO2 GND DI_IO0 CLK HOLD_N_IO3 VCC",
    "U46": "A B GND Y VCC",
    "U47": "RSVD1 OEn A0p A0n GND VCC A1p A1n SEL RSVD2 GND C1n C1p C0n C0p B1n B1p B0n B0p GND",
    "U49": "B GND A Y VCC C",
    "U50": "B GND A Y VCC C",
    "U51": "IN IN EN NR/SS BIAS GND GND PG FB OUT OUT GND",
    "U53": "CLK D Q_N GND Q CLR_N PRE_N VCC",
    "U54": "RESET_N GND MR_N CT SENSE VDD",
}
U4_DIR = {
    "power_in": [2, 4, 70, 72, 74], "ground": [3, 5, 11, 27, 33, 39, 45, 51, 57, 71, 73],
    "open_drain": [10, 23, 52, 54], "power_out": [24, 36, 48],
    "input": [6, 8, 25, 26, 35, 37, 38, 40, 47, 49, 50, 62, 66, 67],
    "output": [1, 21, 29, 30, 31, 32, 41, 43, 44, 46, 56, 60, 64, 69, 75],
    "bidir": [7, 9, 34, 42, 53, 55, 58],
    "nc": [*range(12, 21), 22, 28, 59, 61, 63, 65, 68],
}


def module_map(pinmux):
    directions = {n: d for d, ids in U4_DIR.items() for n in ids}
    rows = []
    for signal in pinmux["m2_key_b_pinout_cross_check"]["signals"]:
        n = signal["pin"]
        name = "RESERVED" if n in (20, 22, 28) else signal["signal"].split(" / ")[0]
        rows.append(dict(pin=n, name=name, direction=directions[n], primary=signal["rm520n_gl"], carrier_net=signal["carrier_net"],
                         redcap=signal["rm255c_gl"]))
    return dict(primary=DEVICES["U4"][0], primary_sha256=DEVICES["U4"][1],
                tables="Fig 2, Tables 5, 28, 43. CONFIG_1 grounded internally. Notch 12..19.",
                redcap="RM255C-GL V1.0.0 preliminary Tables 5, 27. DNP SS links 29/31/35/37. "
                       "DNP all R_PCM_* on both defaults. Pin 24 sources VDDIO_1V8.",
                redcap_sha256="c390ac6205642c2ca6eccbe3c58cd5ef647848f82f8e847ff3d5ce4fe76d7566",
                positions=rows)


def pin_spec(ref, name):
    if name in ("GND", "PGND", "AGND"):
        return "ground", "GND", 0
    if ref == "U9":
        return {
            "EN/UVLO": ("input", "VSYS_NVDC", 20), "VIN": ("power_in", "VSYS_NVDC", 42),
            "SW1": ("bidir", "SW1", 42), "SW2": ("bidir", "SW2", 25),
            "ISP": ("input", "VCC_BB_3V7", 25), "ISN": ("input", "VCC_BB_3V7", 25),
            "VOUT": ("power_out", "VCC_BB_3V7", 25), "VCC": ("power_out", "U9.VCC", 6),
            "BOOT1": ("power_out", "SW1", 6), "BOOT2": ("power_out", "SW2", 6),
            "PG": ("open_drain", "U9.VCC", 6), "CC": ("open_drain", "U9.VCC", 6),
            "COMP": ("output", "U9.VCC", 6), "CDC": ("output", "U9.VCC", 6),
        }.get(name, ("input", "U9.VCC", 6))
    if ref == "U24":
        if name == "VCC":
            return "power_in", AON, 2.5
        return ("bidir" if "IO" in name else "input"), AON, 2.2
    if ref == "U47":
        if name in ("VCC", "RSVD1", "RSVD2"):
            return ("power_in" if name == "VCC" else "passive"), AON, 4
        return ("input", AON, 2.2) if name in ("SEL", "OEn") else ("bidir", "USB3", 2.4)
    if ref == "U51":
        return {"OUT": ("power_out", "VDD_USB3_PHY_0V85", 2.1), "NR/SS": ("passive", AON, 3.6),
                "FB": ("input", "VDD_USB3_PHY_0V85", 3.6), "PG": ("open_drain", AON, 7),
                "EN": ("input", AON, 7)}.get(name, ("power_in", AON, 7))
    if ref == "U54":
        return {"RESET_N": ("open_drain", "VDD_BB_1V8_SW", 7), "CT": ("input", AON, 2.1),
                "SENSE": ("input", "VDD_BB_1V8_SW", 7), "MR_N": ("input", AON, 7),
                "VDD": ("power_in", AON, 7)}[name]
    if name in ("Y", "Q", "Q_N"):
        return "output", "VCC", 2.3
    return ("power_in" if name == "VCC" else "input"), "VCC", 6.5


def truth(ref, part, digest, module):
    rev, pdf, page, package, (x, y, z), _ = DEVICES[ref]
    role = {"U4": "cellular_baseband", "U9": "pmic", "U24": "storage",
            "U47": "bus_isolator", "U51": "pmic"}.get(ref, "other")
    openness = dict(tier="O1", nda_required=False, blobs=[])
    drivers = {os + "_mainline": {"status": "not_applicable"} for os in ("linux", "uboot", "zephyr")}
    drivers["notes"] = NOTES[ref]
    # Board current allocations, not claims of guaranteed silicon current limits.
    # Logic reserves 1 mA per instance. See README for input/load assumptions.
    supply = {
        "U9": ("VSYS_NVDC", 3.9, 3, 36, 5600),
        "U47": (AON, 1.8, 1.71, 1.98, .25),
        "U51": (AON, 1.8, 1.4, 6.5, 165),
        "U54": (AON, 1.8, 1.7, 6.5, .032),
    }
    rail, nominal, low, high, current = supply.get(ref, (AON, 1.8, 1.65, 5.5, 1))
    rails = [dict(name=rail, v_nom_v=nominal, v_min_v=low, v_max_v=high, i_max_ma=current)]
    if ref == "U49":
        rails.append(dict(rails[0], name="VDD_BB_1V8_SW"))
    if ref == "U4":
        drivers["notes"] += (
            " ADR 0010. Keep PCM links DNP, including 24 VDDIO_1V8. Table 43 omits separate USB and PO "
            "absolute ratings. USB2 3.6 V and USB3 2.4 V are carrier interface qualification requirements "
            "(including U47), not modem guarantees. Confirm with Quectel before fab.")
        openness.update(tier="O2", blobs=[dict(name="RM520N-GL factory modem firmware",
                        redistributable=False, signed=False, purpose="Isolated radio, signature unverified",
                        severity="B2", execution_stage="runtime_isolated_coprocessor",
                        target_unit="RM520N-GL", dma_capable=False)])
        drivers["linux_mainline"] = {"status": "partial"}
        rails = [dict(name="VCC_BB_3V7", v_nom_v=3.7, v_min_v=3.135, v_max_v=4.4, i_max_ma=4000, max_ripple_mvpp=100)]
    if ref == "U24":
        drivers["linux_mainline"] = drivers["uboot_mainline"] = {"status": "partial"}
        rails = read(A / "truths/w25q256jweiq.component-truth.json")["power_rails"]
    pins = []
    names = [p["name"] for p in module["positions"]] if ref == "U4" else PINS[ref].split()
    for n, name in enumerate(names, 1):
        if ref == "U4":
            direction = module["positions"][n-1]["direction"]
            # No absolute ratings in Table 43 for analog interfaces, power outputs,
            # notches or reserved positions. Keep those in the full connector map.
            if n in (7, 9, 20, 22, 24, 28, 29, 31, 35, 36, 37):
                # Table 5 interface ceilings for screening where Table 43
                # gives no separate abs max. Reserved pads terminate at DNP.
                domain, limit = ("DNP", 0) if direction == "nc" else (
                    ("USIM_VDD", 3.0) if n == 36 else ("VDDIO_1V8", 1.8) if n == 24 else
                    ("USB2", 3.6) if n in (7, 9) else ("USB3", 2.4))
            elif direction in ("power_out", "nc") or n in (41, 43, 47, 49, 53, 55):
                continue
            else:
                domain, limit = {"VCC": ("VCC_BB_3V7", 4.7), "GND": ("GND", 0)}.get(name, ("U4_DIGITAL", 2.3))
        else:
            direction, domain, limit = pin_spec(ref, name)
        if ref == "U4":
            page = 19 + sum(n > boundary for boundary in (5, 27, 47, 67))
        table = {"U4": "ADR 0010, Table 5 pp.19-24, Table 43 p.70. Interface screen where unrated", "U24": "§3.2 and §9.1",
                 "U9": "Table 5-1 pp.3-4 and §6.1", "U51": "§5 Pin Functions and §6.1",
                 "U53": "§5 Pin Functions and §6.1", "U54": "Table 5-1 and §6.1",
                 "U47": "Table 5-1 and §6.1"}.get(ref, "Table 4-1 and §5.1")
        p = dict(pin_id=str(n), name=name, direction=direction, power_domain=domain, abs_max_v=limit,
                 active_low=name.rstrip("*").endswith(("#", "_N")) or name in ("OEn", "WP_N_IO2", "HOLD_N_IO3"),
                 provenance=dict(source_sha256=pdf, page=4 if ref == "U9" and n > 11 else page,
                                 table_ref=rev + " " + table, cross_checked_via=["datasheet_pdf"]))
        if ref == "U47" and direction == "bidir":
            p.update(diff_pair_group=name[:-1], diff_polarity=name[-1].upper())
        if ref in ("U49", "U50") and n == 1:
            p["strapping_role"] = "GND"
        pins.append(p)
    if ref in ("U24", "U47"):
        pins.append(dict(pins[-1], pin_id=str(len(pins)+1), name="THERMAL_PAD", direction="ground",
                         power_domain="GND", abs_max_v=0, active_low=False,
                         provenance=dict(pins[-1]["provenance"], table_ref=rev + " package exposed land")))
    if ref == "U51":
        drivers["notes"] += " SBVS295A §7, VFB=0.800 V. U57 has EN tied to IN and local 10k/20k feedback."
    return dict(schema_version="0.1.0", mpn=part["mpn"], manufacturer=part["manufacturer"], role=role,
                package=package, part_record_sha256=digest, openness=openness, drivers=drivers, pins=pins,
                power_rails=rails, body_bounds_mm=dict(courtyard_x_mm=x, courtyard_y_mm=y, max_height_mm=z),
                provenance=dict(source_tool="phase4a-revb-stage-a", datasheet_sha256=pdf,
                                revision=rev, extracted_at_utc=STAMP))


# Requirements without a selected ordering code use explicit REQ-* identifiers.
# Price allowances are per piece in USD. DNP rows have zero extended cost.
BUCK_IDS = (1, 2, 4, 5, 6, 8, 9)
ADDITIONS = [
    ("R33", "REQ-120K-0402", "0402", .01, "120k 1% U5 FB9, FU-023"),
    ("R_U5_VDC_PD R_U5_EXTEN_PD R_U57_FB_UP R_PMIC_RESETB_PU", "0402WGF1002TCE", "0402", .01, "10k 1%"),
    ("R_FB6_UP R_U57_FB_DN", "0402WGF2002TCE", "0402", .01, "20k 1%"),
    ("R_FB6_DN", "0402WGF1003TCE", "0402", .01, "100k 1%"),
    ("D_PWRON", "PMEG2020AEA", "SOD323", .15, "PMIC PWRON anode, cathode to SW6"),
    ("D_EC_BTN", "BAS70WS", "SOD323", .15, "EC button isolation, cathode to SW6. Qualify hot leakage and cold VF before fab."),
    ("C_U5_VCCA C_U5_VCC11", "CL05A105KA5NQNC", "0402", .05, "1 uF local bypass"),
    (" ".join(f"C_BUCK{i}_IN" for i in BUCK_IDS), "CL21A226MAQNNNE", "0805", .1, "22 uF input"),
    (" ".join(f"C_BUCK{i}_{k}" for i in (1, 2, 4) for k in "AB"),
     "CL21A476MQYNNNE", "0805", .1, "2 x 47 uF per bank, check bias derating before fab"),
    (" ".join(f"C_BUCK{i}_{k}" for i in (5, 6, 8, 9) for k in "AB") + " C_U57_OUT C_U57_IN",
     "CL21A226MAQNNNE", "0805", .1, "22 uF nominal, check effective capacitance"),

    ("J13", "REQ-USB2-OTG0", "TBD", 1, "MaskROM recovery connector, VBUS detect and D5"),
    ("J14", "REQ-UART2-M0", "TBD", .5, "1.8 V AP console header"),
    ("J_M2", "REQ-M2-KEY-B-3052", "M.2", 3, "J_M2 solders onto U4 M2_KeyB_3052 lands. Mate RM520N-GL -AA (U4) into J_M2 at final assembly. Verify key, height and retention."),
    ("Y3", "OSC-12.288MHZ-1V8", "TBD", 2, "12.288 MHz 1.8 V OE from PB8"),
    ("D6", "PMEG2020AEA", "SOD323", .15, "Secondary bounded-slew clamp. Pin 2 anode to VDD_USB3_PHY_0V85, pin 1 cathode to 1V8_AON"),
    ("R_PCM_CLK R_PCM_DIN R_PCM_DOUT R_PCM_SYNC", "REQ-0R", "0402", .01, "DNP on both default SKUs"),
    ("R_BB_SS_RX_P R_BB_SS_RX_N", "REQ-0R-0201", "0201", .01, "0 ohm, DNP only on RedCap"),
    ("C_BB_SS_TX_P C_BB_SS_TX_N", "REQ-100NF-0201", "0201", .03, "100 nF, DNP only on RedCap"),
    ("Q_UV_P", "DMG2301L", "SOT-23", .2, "SW1 gated VSYS source"),
    ("Q_UV_N Q_BB_DISCHG Q_BB_RESET Q_BB_WDIS", "DMN2058U", "SOT-23", .2, "Verify drive at 1.746 V"),
    ("Q_U51_DIS", "DMN2058U", "SOT-23", .2, "U3.PD2 pin 54 drives gate, drain to U51.EN, source to GND"),
    ("R_PD2_PD", "0402WGF1002TCE", "0402", .01, "10k PD2 to GND"),
    ("R_U51_EN_PU", "REQ-100K", "0402", .01, "100k U51.EN to 1V8_AON"),
    ("R_BB_DISCHG", "REQ-100R-250MW", "1206", .05, "100 ohm 0.25 W, check hot derating"),
    ("R_FB_UP", "REQ-100K-0P1", "0402", .05, "100k 0.1% U9"),
    ("R_FB_BT", "REQ-46K4-0P1", "0402", .05, "46.4k 0.1% U9"),
    ("R_UV1", "REQ-24K9-0P1", "0402", .05, "24.9k 0.1% U9"),
    ("R_UV2 R_U51_FB_BT", "REQ-15K-0P1", "0402", .05, "15.0k 0.1%"),
    ("R_U51_FB_UP", "REQ-1K-0P1", "0402", .05, "1.00k 0.1% Kelvin sense at J36"),
    ("R_PRELOAD", "REQ-160R-1", "0402", .01, "160 ohm 1% U51 OUT to GND"),
    ("R_PG_PU", "REQ-47K", "0402", .01, "47k to U9.VCC only"),
    ("R_UV_P_GS R_PG_PD R_U54_CT R_U54_RESET R_PA1_PD R_PB10_PD R_PB15_PD",
     "REQ-100K", "0402", .01, "100k 1%, U54 CT to AON, RESET to switched rail"),
    ("R_BOOT_UP", "REQ-100K", "0402", .01, "100k 1% AW15 to 1V8_AON, Level 6"),
    ("R_BOOT_DN", "REQ-499K", "0402", .01, "499k 1% AW15 to GND, Level 6"),
    ("TP_BOOT_MASKROM", "REQ-TEST-PAD", "PCB test pad", 0, "Integral PCB copper, short AW15 to GND for service"),
    ("R_FSW", "REQ-49K9", "0402", .01, "49.9k 1% U9"),
    ("R_AU7", "REQ-200R", "0402", .01, "200 ohm 1% USB REXT"),
    ("R_ODT_21A R_ODT_21B R_ODT_22A R_ODT_22B", "0402WGF1002TCE", "0402", .01,
     "10k to VDD_DDR_VDD2_1V1 separately per ODT_CA, 5% or better"),
    ("R_PC2_PD R_PC4_PD R_PB3_PD R_PB4_PU R_PB5_PD R_PB8_PD R_PB9_PD R_U44_OE_PD R_WAKE_PU R_WDIS_PU",
     "0402WGF1002TCE", "0402", .01, "10k, WAKE and WDIS pull up to VDD_BB_1V8_SW only"),
    ("L_BB", "REQ-4U7-12A", "TBD", 2, "4.7 uH shielded, Isat >=12 A, L_eff >=3.5 uH at worst DC bias, DCR <=15 milliohm, U9 SW1 to SW2"),
    ("C_U9_IN1 C_U9_IN2", "CL21A226MAQNNNE", "0805", .1, "22 uF each, target >=20 uF effective combined"),
    ("C_U9_IN_HF C_U4_PMU_HF C_U4_APT_HF", "CL05B104KB54PNC", "0402", .01, "100 nF close to supply pins"),
    ("C_U4_PMU_6N8", "REQ-6N8", "0402", .02, "6.8 nF RM520N-GL Fig 6"),
    ("C_U4_PMU_220P C_U4_APT_220P", "REQ-220PF", "0402", .02, "220 pF RM520N-GL Fig 6"),
    ("C_U4_PMU_68P C_U4_APT_68P", "REQ-68PF", "0402", .02, "68 pF RM520N-GL Fig 6"),
    ("C_U4_APT_15P", "REQ-15PF", "0402", .02, "15 pF RM520N-GL Fig 6"),
    ("C_U4_APT_9P1", "REQ-9P1", "0402", .02, "9.1 pF RM520N-GL Fig 6"),
    ("C_U4_APT_4P7", "REQ-4P7", "0402", .02, "4.7 pF RM520N-GL Fig 6"),
    ("R_COMP_U9", "REQ-10K-COMP", "0402", .05, "10k in series with C_COMP_U9 from COMP to AGND"),
    ("C_COMP_U9", "REQ-4N7", "0402", .05, "4.7 nF X7R in series with R_COMP_U9"),
    ("C_HF_U9", "REQ-100PF-C0G", "0402", .05, "100 pF C0G directly from COMP to AGND"),
    ("C_BB_BULK1 C_BB_BULK2", "REQ-220UF-POLY", "TBD", 1, "220 uF low ESR polymer"),
    ("C_BB_OUT1 C_BB_OUT2 C_BB_OUT3 C_U51_IN", "CL21A226MAQNNNE", "0805", .1, "22 uF X5R"),
    ("D_BB_TVS", "REQ-5V-TVS", "TBD", .3, "5 V TVS, check clamping and leakage"),
    ("C_U9_VCC1 C_U9_VCC2", "CL10A106KP8NNNC", "0603", .05, "10 uF X5R 10 V, pair >=10 uF effective"),
    ("C_U9_BOOT1 C_U9_BOOT2", "CL05B104KB54PNC", "0402", .01, "100 nF X7R to matching SW"),
    ("C_U51_OUT", "CL21A476MQYNNNE", "0805", .1, "47 uF, require 25..47 uF effective total for model"),
    ("C_U51_NR C_U51_FF", "REQ-10NF", "0402", .01, "DNP NR/SS and feedforward"),
    ("FB_H34 FB_J36", "REQ-120R-FERRITE", "TBD", .1, "120 ohm, check DCR and FB stability"),
    ("C_H34_4U7", "CL10A475KO8NNNC", "0603", .1, "4.7 uF"),
    ("C_H34_1U C_U48_IN C_U48_OUT", "CL05A105KA5NQNC", "0402", .05, "1 uF"),
    ("C_H34_100N C_J36_100N C_Y3 " + " ".join(f"C_U{i}_BYP" for i in range(43, 57) if i not in (48, 51)),
     "CL05B104KB54PNC", "0402", .01, "100 nF local bypass"),
    ("C_U3_VCAP", "REQ-4U7-10V-LOWESR", "0603", .1, "4.7 uF 10 V ESR <20 milliohm pin 30"),
    ("C_U6_BAT", "CL10A106KP8NNNC", "0603", .05, "10 uF BAT pins 13/14 to PGND"),
    ("C_U6_SYS1 C_U6_SYS2", "CL10A106KP8NNNC", "0603", .05, "2x 10 uF SYS pins 15/16 to PGND before shunt"),
    ("C_U6_REGN", "REQ-4U7-10V", "0603", .1, "4.7 uF 10 V REGN pin 22 to analog GND"),
]
DNP = {"C_U51_NR", "C_U51_FF", "R_PCM_CLK", "R_PCM_SYNC", "R_PCM_DIN", "R_PCM_DOUT"}
REMOVE = set("U4 U9 U24 L1 R33 C26 C8 C9 C10 C11 C66 R50 R51".split())
BYPASS = {"BAT": (10, ["C_U6_BAT"]), "SYS": (20, ["C_U6_SYS1", "C_U6_SYS2"]),
          "REGN": (4.7, ["C_U6_REGN"])}


def make_bom(instances):
    lock = read(BASE / "bom.lock.json")
    meta = {r["mpn"]: r for r in read(A / "bom-manifest-rows.json")}
    cache = {read(p)["mpn"]: p for base in (BASE, A) for p in (base / "parts").glob("*.part-record.json")}
    legacy = {}
    groups = []
    for line in lock["lines"]:
        refs = [r for r in line["refdes"] if r not in REMOVE]
        mpn = line["mpn"]
        legacy[mpn] = line["tier_allocations"]["5"]
        if not refs:
            continue
        if mpn == "MWTC201610SR47MT":
            refs.extend(f"L_BUCK{i}" for i in (1, 2, 4, 5, 6, 8, 9))
            groups.append((refs, mpn, meta[mpn]["package"], None, "L2 and seven 0.47 uH RK806S-5 bucks, Isat >=4 A"))
        else:
            groups.append((refs, mpn, meta[mpn]["package"], None, "Rev A.2 carryover"))
    for ref, (_, _, _, package, _, price) in DEVICES.items():
        mpn = instances[ref]
        groups.append(([r for r, m in instances.items() if m == mpn], mpn, package, price, NOTES[ref]))
    for ref in ("U43", "U44", "U45", "U48", "U56", "D5"):
        mpn = instances[ref]
        groups.append(([ref], mpn, meta[mpn]["package"], None, "Reuse qualified package from cached BOM"))
    groups.extend((refs.split(), *fields) for refs, *fields in ADDITIONS)
    # The netlist captures these 0402 placements by value. The only cached
    # 2.2 uF SKU is 0603, so borrow its price only, never its footprint or SKU.
    groups.extend([
        (["C_PLD02", "C26"], "REQ-2U2-0402", "0402", float(legacy["CL10A225KO8NNNC"]["unit_price"]),
         "2.2 uF 0402 required. CL10A225KO8NNNC (0603) price proxy only. Select 0402 under FU-023."),
        (["C_U3_USB", "C_U3_VBAT", "C_U44_VCCB"], "CL05B104KB54PNC", "0402", None, "100 nF bypass"),
        (["R_AU34_PU", "R_BOOT0_PD", "R_EC_INT_PU", "R_HOLD_PU"], "0402WGF1002TCE", "0402", None, "10k bias"),
        (["R_EC_SCL_PU", "R_EC_SDA_PU"], "0402WGF4701TCE", "0402", None, "4.7k I2C pull-ups"),
    ])
    parts, lines, allocations = {}, [], []
    total = Decimal(0)
    for refs, mpn, package, allowance, note in groups:
        cached = legacy.get(mpn)
        if mpn in D17_ESTIMATES and cached is None:
            allowance, = {fields[2] for _, *fields in ADDITIONS if fields[0] == mpn}
        manufacturer = {"U4": "Quectel", "U24": "Winbond Electronics"}.get(refs[0], TI if refs[0] in DEVICES else "TBD")
        if mpn.startswith("DM"):
            manufacturer = "Diodes Incorporated"
        if cached and mpn in D17_ESTIMATES:
            # Requote this MPN across the full build, including carryover placements.
            allowance = float(cached["unit_price"])
            manufacturer = meta[mpn]["manufacturer"]
            cached = None
        if mpn == "PMEG2020AEA":
            manufacturer = "Nexperia"
        if mpn == "BAS70WS":
            manufacturer = "Rectron"
        if cached:
            manufacturer = meta[mpn]["manufacturer"]
            price = Decimal(cached["unit_price"])
            vendor, sku = cached["provider"], cached["distributor_sku"]
            stock = cached["stock_qty"]
            fetched = cached["fetched_at"][:19] + "Z"
            src = "Rev A.2 cached bom.lock.json build 5 allocation"
            digest = sha(encode(cached))
        else:
            price = Decimal(str(allowance))
            vendor, sku, stock, fetched = "OFFLINE", "UNQUOTED-" + mpn, 0, UNKNOWN
            src = ESTIMATE + " FU-023"
            digest = sha(encode([mpn, package, allowance, src]))
        if mpn in cache:
            part = read(cache[mpn])
            manufacturer = part["manufacturer"]
            source = next((o for o in part["offers"] if o["sku"] == sku), None)
            moq = source["moq"] if source else 1
        else:
            family = {"C":"Capacitors", "L":"Inductors", "R":"Resistors", "J":"Connectors",
                      "Q":"Transistors", "Y":"Oscillators", "D":"Diodes", "F":"Ferrites"}
            category = {"U4":"Cellular Modules", "U9":"Buck-Boost Converters", "U24":"SPI NOR",
                        "U47":"USB Switches", "U51":"LDO Regulators", "U54":"Supervisors"}.get(
                            refs[0], family.get(refs[0][0], "Logic" if refs[0].startswith("U") else "Other"))
            part = dict(schema_version="0.1.0", mpn=mpn, manufacturer=manufacturer, category=category,
                        package={"name": package}, lifecycle="unknown")
            moq = 1
        if refs[0] in PINS:
            part["package"]["pin_count"] = len(PINS[refs[0]].split())
        if refs[0] == "U4":
            part["package"].update(mounting="m2", pin_count=75)
        part.update(provenance=dict(source_tool=src, snapshot_sha256=digest, fetched_at_utc=fetched),
                    offers=[dict(distributor=vendor, sku=sku, in_stock_qty=stock, moq=moq, currency="USD",
                                 price_breaks=[dict(qty=5, unit_price_usd=float(price))])])
        if not cached:
            part["description"] = src + ". No stock observation or orderable offer. " + note
        parts.setdefault(mpn, part)
        dnp = refs[0] in DNP
        lines.append(dict(refdes=refs, mpn=mpn, manufacturer=manufacturer, package_code=package,
                          category=parts[mpn]["category"], group="revb", dnp=dnp, notes=note))
        qty = 0 if dnp else len(refs)
        cost = price * qty
        total += cost
        tier = dict(currency="USD", provider=vendor, distributor_sku=sku, stock_qty=stock,
                    fetched_at=cached["fetched_at"] if cached else None, is_stale=True,
                    unit_price=str(price), required_qty=5*qty, parts_cost=str(5*cost))
        allocations.append(dict(line_id=",".join(refs), refdes=refs, mpn=mpn, dnp=dnp, qty_per_board=qty,
                                risk_flags=["STALE_COMMERCIAL_DATA"] if cached else [ESTIMATE, "FU-023"],
                                tier_allocations={"5": tier}, tier_amortized_per_board={"5": str(cost)}))
    common = dict(project_name=lock["project_name"], revision="rev-b-stage-a", currency="USD",
                  assembly_note="J_M2 solders onto U4 M2_KeyB_3052 lands. U4 (RM520N-GL -AA) mates into J_M2 at final assembly.")
    bom = encode(dict(schema_version="epf.bom.v1", **common, default_build_quantities=[5], lines=lines))
    # This is a comparison lock, not an EPF purchase allocation or executable quote.
    frozen = dict(schema_version="revb.offline.bom.lock.v1", **common, build_quantities=[5],
                  bom_sha256=sha(bom), source_lock_sha256=sha((BASE / "bom.lock.json").read_bytes()),
                  tier_totals_amortized={"5": str(total)}, lines=allocations)
    return parts, bom, frozen


def silicon():
    ballmap = read(A / "rk3588s-ballmap-rev1.1.json")
    balls = {e["ball_id"]: e["pin_name"] for e in ballmap["balls"]}
    dram_file = A / "truths/h9hcnnncpmmlxr-nee.component-truth.json"
    dram = {p["name"]: p["pin_id"] for p in read(dram_file)["pins"]}
    rows = []
    for ball, chip, channel in (("AM2", "U21", "A"), ("H1", "U21", "B"),
                                ("B7", "U22", "A"), ("A33", "U22", "B")):
        name = "ODT_CA_" + channel
        rows.append(dict(ball=ball, signal=balls[ball], old_endpoint=chip+"."+dram[name], name=name,
                         pullup="R_ODT_" + chip[1:] + channel))
    straps = [
        (None, 100000, 0, "USB MaskROM"),
        (100000, 20000, 682, "SD card → USB"),
        (100000, 51000, 1365, "eMMC → USB"),
        (100000, 100000, 2047, "FSPI_M0 → USB"),
        (100000, 200000, 2730, "Unspecified (/)"),
        (100000, 499000, 3412, "FSPI_M2 → USB"),
        (100000, None, 4095, "FSPI_M2 → FSPI_M1 → FSPI_M0 → EMMC_SD Card → USB"),
    ]
    info = dict(rk3588s_datasheet_sha256=ballmap["datasheet_sha256"], dram_truth_sha256=sha(dram_file.read_bytes()),
                guide="Rockchip RK3588S Hardware Design Guide V1.1 (2022-11-03), pp.9, 12–19, 63",
                guide_sha256="e4e9fb1f140b855a56135b0e9e1bd10bd57dd12ec7cb2d0c48fd9adec2f09170",
                guide_url="https://dl.xkwy2018.com/downloads/RK3588S/01_Common%20Document/RK3588S%C2%A0Hardware%C2%A0Design%C2%A0Guide-V1.1-20221103.pdf",
                fu009_dram_ball_status=DRAM, dram=rows, odt_rail="VDD_DDR_VDD2_1V1", pullup_ohm=10000,
                strap=balls["AW15"], selected_level=6,
                boot_divider=dict(up_ref="R_BOOT_UP", up_net=AON, down_ref="R_BOOT_DN",
                                  down_net="GND", maskrom_test_pad="TP_BOOT_MASKROM"),
                a6_disposition="no_connect", strap_table=[
                    dict(level=i, rup_ohm=u, rdown_ohm=d, adc=a, boot_order=o)
                    for i, (u, d, a, o) in enumerate(straps, 1)],
                ac39=dict(signal=balls["AC39"], connected=False, alternate_ball="W41", alternate_connected=False, hw_tshut_mode=0, bom_delta=0))
    md = """# Rev B silicon closure addendum

## FU-009

Rockchip RK3588S Datasheet Rev 1.1 Table 2-1 identifies the SoC balls. SK hynix H9HCNNNCPMMLXR-NEE §3.3 p.8 identifies the DRAM ends. Rev A.2 paired these endpoints. **Do not copy these four direct nets.**

| U1 ball | SoC signal | Old DRAM end | DRAM function | New pull-up |
|---|---|---|---|---|
"""
    for r in rows:
        md += "| " + " | ".join(r.values()) + " |\n"
    md += f"""
The [Rockchip guide]({info['guide_url']}) §2.1.7.3 p.18 requires a separate 10 kΩ ±5% pull-up to VDD2_DDR_S3 (1.1 V) per ODT_CA. Verify retention on VDD_DDR_VDD2_1V1. The DRAM has CA0..5 per half and no CA6. Table 2-4 lists A6 even in the LPDDR4x column but gives no corresponding DRAM pad or NC instruction. Quarantine all four A6 balls pending a Rockchip LPDDR4X reference schematic or vendor pin disposition. A boundary-scan inventory alone would not prove operating mode. The preliminary reconciliation remains 22/26.

## AW15 SARADC_IN0_BOOT

Guide §2.3.2 p.63 and Fig. 2-6 p.9. ADC values are printed nominal codes, not acceptance thresholds. The guide groups eMMC and SD at level 7. Their internal precedence and level 5 behavior remain unconfirmed.

| Level | Rup (Ω) | Rdown (Ω) | ADC | ROM priority |
|---|---|---|---|---|
"""
    for r in info["strap_table"]:
        md += "| " + " | ".join("DNP" if v is None else str(v) for v in r.values()) + " |\n"
    md += """
Level 6 selects FSPI_M2 then USB without eMMC or SD fallback. R_BOOT_UP (100 kΩ) connects AW15 to 1V8_AON. R_BOOT_DN (499 kΩ) connects it to ground. Short TP_BOOT_MASKROM to ground for Level 1 service recovery. Confirm divider leakage, reset sampling and USB recovery on hardware.

## AC39 thermal shutdown

Keep AC39 and W41 unwired and hw-tshut-mode = <0> (CRU), with no BOM change. An external low assertion of PMIC_RESETB could force the hardware reset latch even while PB3 is high. Risks include externally asserting the open-drain PMIC reset line, incorrect polarity, reset-loop lockout and startup glitches. Do not directly tie the pads. A candidate option adds one open-drain buffer with confirmed inactive reset state, a bias resistor and a series isolation link. Verify rail compatibility, PMIC pulse limits, boot defaults and recovery from overtemperature before changing the DTS.
"""
    return info, md.encode()


def qualification():
    slew = 1.854 / 10e-6
    tau = 47e-6 * 160 * 1.01
    return dict(status=CLAMP, mpn="PMEG2020AEA", anode="VDD_USB3_PHY_0V85", cathode=AON,
                limit_v=.30, ratings=dict(forward_a=2, reverse_v=20),
                source="TI SBVS295A §6.1 and §8.1.12 Fig.33, Nexperia PMEG2020AEA Table 7",
                diode_vf_max_mv_at_25c={"10mA": 220, "100mA": 290, "2A": 525},
                shutdown=dict(ec_pin="U3.PD2", ec_pin_number=54, assert_level=1, fet="Q_U51_DIS",
                              fet_mpn="DMN2058U", gate_pulldown="R_PD2_PD", gate_pulldown_ohm=10000,
                              en_pullup="R_U51_EN_PU", en_pullup_ohm=100000, en_pullup_rail=AON,
                              en="U51.EN", subsequent_rail="BUCK8"),
                bounded_slew_us=4000,
                fault_status="PHASE_5_BENCH_DIRECT_1V8_AON_HARD_SHORT",
                fault_fall_us=10, fault_start_v=1.854, imposed_slew_v_per_s=slew,
                tracking_current_a=[round(c*1e-6*slew, 6) for c in (25, 47)],
                preload_ma_at_0v86=1000*.86/160, worst_rc_ms=round(tau*1000, 6),
                hold_ms=12, residual_v=round(.86*math.exp(-.012/tau), 6),
                orderly_target_v=.18, release_threshold_v=.20, unbounded_fault_current=True,
                method="C*dV/dt before subtracting VOUT/R. No finite bound without a slew limit. "
                       "Assert PD2 and keep BUCK8 in regulation for at least 12 ms after U51 stops "
                       "sourcing. The RC estimate assumes no load backfeed. Verify on hardware.")


PMIC_NAMES = """VCC9 SYNC SYNC_CLK PWRON VOUT8 SW8 VCC8 NLDO5 VCC14 NLDO4 NLDO3 NLDO2 VCC13 NLDO1
MOSI/SDA MISO/PWRCRTL3 CLK/SCL CS INT VCCIO VCCA VCC4 SW4 VOUT4 VOUT10 SW10 VCC10 VCC6 SW6 VOUT6
FB6 VDC VCC2 VCC2 SW2 SW2 VOUT2 FB2 EXT_EN RESETB VOUT7 SW7 VCC7 VCC5 SW5 VOUT5 FB5 FB1 VOUT1 SW1
SW1 VCC1 VCC1 VCC3 SW3 VOUT3 PLDO3 PLDO2 VCC11 PLDO1 PWRCRTL2 PWRCRTL1 PLDO4 VCC12 PLDO5 FB9 VOUT9 SW9 ePAD""".split()


def expanded_truth(ref, t, digest):
    """Retain frozen source fingerprints. Numeric land IDs follow the PCB libraries."""
    t["part_record_sha256"] = digest
    pins = {p["pin_id"]: p for p in t["pins"]}

    def add(n, name, direction="ground", domain="GND", limit=0, page=3, table="Pin functions / package land"):
        pins[str(n)] = dict(pin_id=str(n), name=name, direction=direction, power_domain=domain,
                            active_low=name in ("PWRON", "RESETB", "CE_N", "CS"), abs_max_v=limit,
                            provenance=dict(source_sha256=t["provenance"]["datasheet_sha256"], page=page,
                                            table_ref=table, cross_checked_via=["datasheet_pdf"]))

    if ref == "U5":
        t["drivers"]["notes"] = (
            "RK806S-5 master, Rev 1.5 §2.7 and Table 4-3 p.31. 1 ms slots. Slot 2 BUCK1/2 local sense "
            "before RS3/4 and BUCK5 464k/100k camera 2.820 V. Slot 3 BUCK8 1V8_AON and separate PLDO6 "
            "VCCIO. Slot 4 BUCK9 120k/100k DDR VDD2. Slot 5 BUCK4 IO and PLDO2 USB. Slot 7 BUCK6 "
            "20k/100k DDR VDDQ. Slot 12 open-drain RESETB with 10k to VCCIO (Fig. 1-4). BUCK3/7/10 unused. EXT_EN pulled low, PWRON via SW6. "
            "Confirm unloaded OTP outputs, divider tolerances and capacitor bias before fab.")
        for n, name in enumerate(PMIC_NAMES, 1):
            direction = ("ground" if n == 69 else "power_out" if name.startswith(("SW","NLDO","PLDO"))
                         or n == 20 else "power_in" if name.startswith("VCC") else
                         "open_drain" if n == 40 else "bidir" if n in (2,3,15,16,39,61,62) else "output" if n == 19 else "input")
            domain = ("GND" if n == 69 else "VSYS_NVDC" if direction == "power_in" else
                      "PMIC_VCCIO_1V8" if n in (15,16,17,18,19,20,40) else name)
            limit = 0 if n == 69 else 6.5 if name.startswith("SW") else 3.4 if n in (15,16,17,19,20) else 5.5
            add(n, name, direction, domain, limit, 15 if n <= 34 else 16,
                "Rev 1.5 §2.7 pp.15–16, Fig. 2-2, Table 4-3")
    elif ref == "U6":
        for n, name, d, v in [(1,"VBUS","power_in",22), (9,"CE_N","input",7), (10,"ILIM","passive",7),
                               (11,"TS","input",7), (13,"BAT","power_in",6), (14,"BAT_2","power_in",6),
                               (16,"SYS_2","power_out",6), (19,"SW_1","output",22), (20,"SW_2","output",22),
                               (21,"BTST","passive",28), (23,"PMID","power_out",22)]:
            add(n, name, d, "CHARGER", v, 5, "SLUSC86D Pin Functions and §7.1")
        for n, name in [(17,"PGND"), (18,"PGND_2"), (25,"GND_EP")]:
            add(n, name, page=5)
    elif ref == "U7":
        add(8, "GND", page=5, table="Figure 5 MPX and Table 3")
        add(15, "GND_EP", page=5, table="Figure 5 MPX and Table 3 thermal land")
    elif ref == "U8":
        for n, name, d in [(2,"MCLK","input"), (6,"SCLK","bidir"), (7,"DSDIN","input"),
                           (8,"DLRCK","bidir"), (9,"ASDOUT","output"), (19,"ROUT","output"), (20,"LOUT","output")]:
            add(n, name, d, AON if n < 19 else "AVDD", 2.1 if n < 19 else 3.6, 3, "Rev 6.0 Pin Description")
        add(33, "GND_EP", page=3, table="QFN exposed ground land in board library")
        pins["33"]["provenance"]["cross_checked_via"] = ["kicad_official"]
        t["drivers"]["notes"] += " DLRCK uses net LRCK. Pin 19 ROUT to ring 1, pin 20 LOUT to tip."
    elif ref == "U13":
        add(4, "CT", "passive", "VIN", 6)
    elif ref == "U29":
        # The carryover footprint has a grounded board land. Never claim
        # the DLA HotRod silicon has an eleventh terminal.
        add(11, "BOARD_GND_LAND", table="Board-only WSON land 11, no DLA terminal. Verify footprint before fab")
        pins["11"]["provenance"]["cross_checked_via"] = ["kicad_official", "manual_verified"]
        t["drivers"]["notes"] += " 11 is library copper only. DLA footprint substitution remains a fab blocker."
    else:
        n = {"U16": "9", "U40": "43"}[ref]
        pins[n] = dict(pins.pop("EP"), pin_id=n)
    t["pins"] = sorted(pins.values(), key=lambda q: int(q["pin_id"]))
    return t


def d19_intent():
    intent = read(INTENT)
    source = "power.cam_ldo_1v2.U57"
    intent["instances"].append(dict(hierarchical_id=source, refdes="U57", mpn="TPS7A5201RPSR",
        uuid="4a100000-0000-5000-8000-000000000075", trust_domain="dom_ap", power_mw_sustained=37., power_mw_burst=185.))
    rails = {r["rail_id"]:r for r in intent["power_rails"]}
    rails[AON].update(load_ma_burst=1081., load_ma_steady=359.)
    rails[AON]["sinks"].append(source)
    cam = rails["VDD_CAM_1V2_PRE"]
    cam["source_ref"] = source
    del cam["switching_freq_mhz"]
    changes = {"VDD_CAM_2V8_PRE": ("VSYS_NVDC", 2.), "VDD_DDR_VDD2_1V1": (AON, 1.),
               "VDD_DDR_VDDQ_0V6": ("VDD_DDR_VDD2_1V1", 3.), "VDD_CAM_1V2_PRE": (AON, 0.),
               "VDD_3V3_IO": (AON, 2.), "VDD_USB3_PHY_1V8": (AON, 2.)}
    for edge in intent["sequencing_edges"]:
        if edge["to_rail"] in changes:
            edge["from_rail"], edge["delay_ms"] = changes[edge["to_rail"]]
    return intent


def generate():
    intent = d19_intent()
    instances = {e["refdes"]: e["mpn"] for e in intent["instances"]}
    module = module_map(read(PINMUX))
    parts, bom, lock = make_bom(instances)
    info, md = silicon()
    info["u5_buck_screen"] = buck_screen(intent)
    # ADR 0010 supersedes only the isolated cellular SKU in ADR 0006.
    policy = read(A / "phone-budget.json")["security_policy"]
    cellular, = [exc for exc in policy["allowed_blob_exceptions"] if exc["role"] == "cellular_baseband"]
    cellular.update(blob_name_pattern="RM520N-GL factory modem firmware", adr_ref="ADR-0010",
                    justification="Factory-only RM520N-GL -AA firmware inside SW1-isolated O2 module. "
                                  "USB2/3 via U10/U47 only, no routed PCIe or AP DMA. No redistribution.")
    files = {"security-policy-revb.json": encode(policy), "bom-revb.yaml": bom, "bom-revb.lock.json": encode(lock), "u4-pinout.json": encode(module),
             "silicon-closure-addendum.json": encode(info), "silicon-closure-addendum.md": md,
             "d6-qualification.json": encode(qualification())}
    for mpn, part in parts.items():
        files["parts/" + filename(mpn, "part-record")] = encode(part)
    links = {}
    for base in (BASE, A):
        for path in sorted((base / "truths").glob("*.component-truth.json")):
            t = read(path)
            if t["mpn"] in instances.values():
                links[t["mpn"]] = dict(path=str(path.relative_to(BASE)), sha256=sha(path.read_bytes()))
    for ref in DEVICES:
        mpn = instances[ref]
        path = "truths/" + filename(mpn, "component-truth")
        data = encode(truth(ref, parts[mpn], sha(encode(parts[mpn])), module))
        files[path] = data
        links[mpn] = dict(path="rev-b-release/" + path, sha256=sha(data))
    expanded = ("U5", "U6", "U7", "U8", "U13", "U16", "U29", "U40")
    for ref in expanded:
        mpn = instances[ref]
        path = "truths/" + filename(mpn, "component-truth")
        t = expanded_truth(ref, read(BASE / links[mpn]["path"]), sha(encode(parts[mpn])))
        files[path] = encode(t)
        links[mpn] = dict(path="rev-b-release/" + path, sha256=sha(files[path]))
    for mpn, link in links.items():
        link["refs"] = [r for r, m in instances.items() if m == mpn]
    loop = dict(source="TI SLVSH28A §8.2.2.7 and Table 5-1", status=LOOP,
                fsw_khz=400, inductor="L_BB", nominal_inductance_uh=4.7,
                isat_min_a=12, effective_inductance_min_uh=3.5,
                effective_inductance_exclusive_min_uh=3.0,
                compensation=dict(comp_pin=15, agnd_pin=17, series_resistor="R_COMP_U9",
                                  r_ohm=10000, series_capacitor="C_COMP_U9", c_nf=4.7,
                                  shunt_capacitor="C_HF_U9", c_hf_pf=100))
    audit = dict(d17_2=dict(u9_loop=LOOP, u51_d6_shutdown=CLAMP, aw15="LEVEL_6_LOCKED",
                            odt_ca="FOUR_PULLUPS_LOCKED_A6_QUARANTINED", tshut="CRU_UNWIRED"),
                 ec_button=dict(mpn="BAS70WS", manufacturer="Rectron",
                                datasheet="https://rt.rectron.com.tw/uploads/schottky_diodes/bas70ws.pdf",
                                ir_max_na_50v_25c=100,
                                typical_curves=dict(ir_ua_5v_85c=0.4, vf_v_0p2ma_minus40c=0.38),
                                qualification_required=dict(ir_max_ua_4p5v_85c=10, vf_max_v_0p2ma_minus40c=0.40)),
                 u9_loop_stability=loop, supply_refresh_mode="OFFLINE_CACHED_NO_LIVE_API", po_count=0, live_api_calls=0,
                 intent_sha256=sha(INTENT.read_bytes()), source_sha256=intent["source_sha256"],
                 pinmux_sha256=sha(PINMUX.read_bytes()), truth_count=len(links), new_truth_count=len(DEVICES)+len(expanded),
                 part_record_count=len(parts), bom_line_count=len(lock["lines"]), truths=links,
                 d6_qualification_status=CLAMP, fu009_dram_ball_status=DRAM,
                 u6_bypass={k: dict(total_uf=v, refs=rs) for k, (v, rs) in BYPASS.items()},
                 shared_truth_notes={
                     "U48": "TI SLVSD76C p.3, shared Rev B truth. Pin 4 CT output left open "
                            "(no separate abs max specified), pin 5 QOD tied to pin 6 VOUT, pin 3 ON from U49.",
                     "U56": "TI SCES217AA p.3, A=PMIC_RESETB, B=FSPI_TRAP_CLR_N, Y=U53.CLR_N. "
                            "Use Rev B wiring for U18 and U42 as well."},
                 stage="ENGINEERING_ONLY_BLOCKED_FOR_FAB", artifacts={k: sha(v) for k, v in files.items()})
    for path in sorted((B / "spice").glob("*")):
        if path.suffix == ".sp" or path.name == "README.md":
            audit["artifacts"][str(path.relative_to(B))] = sha(path.read_bytes())
    rf = B / "rf/openems_gcpw_sma_launch.py"
    audit["artifacts"][str(rf.relative_to(B))] = sha(rf.read_bytes())
    files["stage-a-revb-audit.json"] = encode(audit)
    return files


def buck_screen(intent):
    """Candidate inductors only. Capture and placement are audited on the PCB."""
    rails = {r["rail_id"]: r for r in intent["power_rails"]}
    vsys = rails["VSYS_NVDC"]
    vin = vsys["v_nom_v"] * (1 + vsys["v_tol_pct"] / 100)
    freq, inductance, isat = 2.2, 0.47, 4.0
    rows = []
    for i, name in [(1, "VDD_CPU_BIG_0V85"), (2, "VDD_LOGIC_0V75"), (4, "VDD_3V3_IO"),
                    (5, "VDD_CAM_2V8_PRE"), (6, "VDD_DDR_VDDQ_0V6"),
                    (8, "1V8_AON"), (9, "VDD_DDR_VDD2_1V1")]:
        rail = rails[name]
        vout, burst = rail["v_nom_v"], rail["load_ma_burst"] / 1000
        half_ripple = vout * (1 - vout / vin) / (2 * freq * inductance)
        peak = burst + half_ripple / 0.8
        if peak >= isat:
            raise ValueError(f"L_BUCK{i} exceeds saturation budget")
        rows.append(dict(refdes=f"L_BUCK{i}", rail_id=name, vout_v=vout, burst_a=burst,
                         i_peak_nominal_l_a=round(burst + half_ripple, 6),
                         i_peak_min_l_a=round(peak, 6), margin_a=round(isat - peak, 6)))
    return dict(scope="Component sizing only, verify installed topology on copper",
                mpn="MWTC201610SR47MT", isat_requirement_a=isat, frequency_mhz=freq,
                max_vsys_v=round(vin, 6), inductance_uh=inductance, tolerance_pct=20, rows=rows)


def release_inputs():
    """Derive the four release design inputs after Stage A and KiCad capture."""
    audit = read(B / "stage-a-revb-audit.json")
    lock_path = B / "bom-revb.lock.json"
    lock = read(lock_path)
    by_ref = {r: line for line in lock["lines"] for r in line["refdes"]}
    intent = d19_intent()
    rails = {r["rail_id"]: r for r in intent["power_rails"]}
    rails["VDD_BB_1V8_SW"]["sinks"].extend(["audio.bb_pcm_iso.U44", "security.bb_tpr_sup.U54"])
    intent["power_rails"].append(dict(rail_id="VBUS_USB_C", source_ref="usb.conn.J1",
                                      v_nom_v=5.0, i_rated_ma=3000.0, load_ma_steady=1500.0,
                                      load_ma_burst=2500.0, max_ir_drop_pct=3.0,
                                      sinks=["power.charger.U6", "usb.pd.U7"]))
    for item in intent["instances"]:
        ref = item["refdes"]
        if ref == "D6":
            item["mpn"] = by_ref[ref]["mpn"]  # Resolve the M1 clamp placeholder.
        if ref == "U4":
            item["power_mw_burst"] = 5000.0
        if item["mpn"] in audit["truths"]:
            item["truth_sha256"] = audit["truths"][item["mpn"]]["sha256"]

    budget = read(A / "phone-budget.json")
    budget.update(device_id=intent["board_id"], revision="rev-b", security_policy=read(B / "security-policy-revb.json"))
    budget["z_stackup"][2]["notes"] = (
        "RK3588S heatsink, M.2 Key-B 3052 RM520N-GL -AA with thermal pad/heatsink, J12 and SMA launches")
    budget["bom_budget"].update(target_unit_usd=float(lock["tier_totals_amortized"]["5"]), max_unit_usd=600.0)
    budget["rf_bands"].insert(2, dict(budget["rf_bands"][1], band_id="nr_n77_n78",
                                      freq_low_mhz=3300.0, freq_high_mhz=4200.0))

    plan = read(A / "placement-plan.json")
    old = {p["refdes"]: p for p in plan.pop("placements")}
    del plan["kelvin_proximity_audit"]  # Live measurements are in pcb-dc-ir-report.json.
    plan.update(board_id=intent["board_id"], revision="rev-b", bom_lock_sha256=sha(lock_path.read_bytes()),
                placements=[])
    mech = read(A / "mechanical-contract.json")
    mech["contract_id"] = intent["board_id"] + "-mech"
    mech["assembly_sequence"][3]["part_id"] = "rm520n_gl_aa_into_j_m2"
    retained = {k["refdes"] for k in mech["keepouts_3d"]} - {"L1", "C11", "U4", "U9", "U24"}
    mech["keepouts_3d"] = []
    # Reuse footprints with the same courtyard. Preserve offsets for asymmetric
    # connectors. Custom sizes follow the Rev B layout pattern table, with
    # planning heights for provisional parts including U4 thermal hardware.
    equivalents = dict(D5="D1", U43="U33", U45="U33", U44="U11", U46="U18", U55="U18", U56="U18",
                       U48="U13", U49="U13", U50="U13", U52="U13", U54="U13", C_BB_BULK1="C11", C_BB_BULK2="C11")
    sizes = dict(U4=(32, 55, 10.5), U9=(5.9, 4, 1.5), U24=(9, 7, 0.8), U47=(3.5, 5.5, 1.5),
                 U51=(3.3, 3.5, 1.5), U57=(3.3, 3.5, 1.5), D_PWRON=(2,4,1.5), D_EC_BTN=(2,4,1.5), U53=(4.7, 2.9, 1.5), J13=(5.68, 5, 6), J14=(12.03, 5, 6),
                 D6=(4, 2, 1.5), D_BB_TVS=(5.4, 3, 2), L_BB=(11.5, 11, 6), Y3=(4, 3.3, 1.5))
    components = read(BASE / "kicad-revb/netlist-revb.json")["components"]
    for c in components:
        ref, x, y = c["refdes"], c["x_mm"], c["y_mm"]
        if not c["in_bom"]:
            hole, = [h for h in plan["mounting_holes"] if h["refdes"] == ref]
            hole.update(x_mm=x, y_mm=y, kicad_footprint=c["footprint"])
            continue
        plan["placements"].append(dict(refdes=ref, mpn=by_ref[ref]["mpn"], value=c["value"],
                                       kicad_footprint=c["footprint"], x_mm=x, y_mm=y, layer="top",
                                       rotation_deg=c["rotation_deg"], dnp=c["dnp"], redcap_dnp=c["redcap_dnp"]))
        if ref in retained:
            p = old[ref]
            x1, y1, x2, y2 = p["courtyard_bbox_2d_mm"]
            dx, dy = x - p["x_mm"], y - p["y_mm"]
            box = [x1+dx, y1+dy, 0, x2+dx, y2+dy, p["height_mm"]]
            if (c["rotation_deg"] - p["rotation_deg"]) % 180:
                w, h = p["courtyard_mm"]
                box = [x-h/2, y-w/2, 0, x+h/2, y+w/2, p["height_mm"]]
        else:
            if ref.startswith("L_BUCK"):
                w, h = old["L2"]["courtyard_mm"]
                z = old["L2"]["body_mm"][2]
                if c["rotation_deg"] % 180:
                    w, h = h, w
            elif ref.startswith("C_BUCK") or ref in ("C_U57_OUT", "C_U57_IN"):
                w, h = old["C8"]["courtyard_mm"]
                z = old["C8"]["height_mm"]
                if c["rotation_deg"] % 180:
                    w, h = h, w
            elif ref in equivalents:
                p = old[equivalents[ref]]
                w, h = p["courtyard_mm"]
                if (c["rotation_deg"] - p["rotation_deg"]) % 180:
                    w, h = h, w
                z = p["height_mm"]
            elif ref in sizes:
                w, h, z = sizes[ref]
            elif ref.startswith("Q_"):
                w, h, z = 4, 3.6, 1.6
            else:
                continue
            box = [x-w/2, y-h/2, 0, x+w/2, y+h/2, z]
        mech["keepouts_3d"].append(dict(refdes=ref, bbox_mm=[round(v, 5) for v in box], layer="top"))
    plan.update(placement_count=len(plan["placements"]), component_count=len(components))
    return {"electrical-intent.json": intent, "phone-budget.json": budget,
            "mechanical-contract.json": mech, "placement-plan.json": plan}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-inputs", action="store_true", help="also derive post-capture Rev B design inputs")
    args = parser.parse_args()
    outputs = generate()
    for name, content in outputs.items():
        dest = B / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    for folder, kind in (("parts", "part-record"), ("truths", "component-truth")):
        for path in (B / folder).glob(f"*.{kind}.json"):
            if path.relative_to(B).as_posix() not in outputs:
                path.unlink()
    print(f"Generated {len(outputs)} Rev B Stage A files. Offline estimates only, 0 POs.")
    if args.release_inputs:
        for name, obj in release_inputs().items():
            (B / name).write_bytes(encode(obj))
