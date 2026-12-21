#!/usr/bin/env python3
"""Validate designs/phase4a-carrier/ contracts, manifest provenance, topology, and phone-orch 6/6 gate."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
SCHEMAS_DIR = REPO_ROOT / "schemas"
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "phone-orch"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402

EXPECTED_PART_MPNS = frozenset(
    {
        "BQ25890RTWR",
        "EG25GGB-MINIPCIE",
        "ES8316",
        "FUSB302BMPX",
        "MIKROE-6559",
        "RK3588S",
        "RK806S-5",
        "SN74LVC1G08DBVR",
        "STM32U575RIT6",
        "TPD4E05U06DQAR",
        "TPS22918DBVR",
        "TPS62A06DRLR",
        "TS3USB221ARSER",
        "TS5A3159ADBVR",
        "TXU0304PWR",
    }
)

EXPECTED_TRUTH_MPNS = EXPECTED_PART_MPNS - {"TPD4E05U06DQAR"}

EXPECTED_MANIFEST_DOCS = {
    "RK3588S": (
        "Rockchip RK3588S Datasheet",
        "Rev 1.1 (Jan. 2022)",
        "349512664de053b23d5fd1c6c30e5bd2643107f2f4f7b8dfe29ae5ef32021e44",
    ),
    "RK806S-5": (
        "Rockchip RK806S Datasheet",
        "Rev 1.5 (Jul. 2024)",
        "a76cfc8406394438bf195cc2b39a77bf346096a6357d93cc37ccdc59a1f3a141",
    ),
    "EG25GGB-MINIPCIE": (
        "Quectel EG25-G Mini PCIe Hardware Design",
        "V1.3 (2021-09-28)",
        "1f2790205cf1437a82f5a084b5c96f86855bd0cd9b1bb41379f4248d2950b938",
    ),
    "MIKROE-6559": (
        "Secure Tropic Click Schematic v101",
        "v101",
        "5eb1e91bebb3694eaf34aad0fd4f3570d2135e9b7944a600f0f6fa178483c2f0",
    ),
    "STM32U575RIT6": (
        "ST DS13737",
        "Rev 10",
        "f3de0b5e62ad45ed46bdaf8dbebec358edae1fd3305c558c5835589085454345",
    ),
    "BQ25890RTWR": (
        "TI SLUSC86D",
        "Rev D (Oct. 2022)",
        "4538974a81366d774fcd750aa5583bc7800d7aff1c98b32a7e1f8bc5fb1b7eeb",
    ),
    "FUSB302BMPX": (
        "onsemi FUSB302B-D",
        "Rev 5 (Aug. 2021)",
        "4cdb4874aee1292b5686c151c2c1fdc3c10a454dd40e656155a54e38aa33a5d7",
    ),
    "ES8316": (
        "Everest Semiconductor ES8316",
        "Rev 6.0 (Sep. 2018)",
        "87fd94615aea6f5ccbc5b20318e4d4de0f2973ecf571b42118b84779bdc1a923",
    ),
    "TPS62A06DRLR": (
        "TI SLUSET0A",
        "Rev A (Jun. 2023)",
        "64383dc84dc949e900455cdae53f129a272eff6ed0747b072eedf61c410abb12",
    ),
    "TS3USB221ARSER": (
        "TI SCDS277C",
        "Rev C (Oct. 2024)",
        "cccebf8c10df605133d24bd3ab3abeb97a19dbf539d3465b53562fc19f7a242e",
    ),
    "TXU0304PWR": (
        "TI SCES935A",
        "Rev A (Nov. 2021)",
        "acdced0f699bb7873520626328c6e8e9aa8db412067e22ffe8a4bd33b6892aac",
    ),
    "TS5A3159ADBVR": (
        "TI SCDS200F",
        "Rev F (Jan. 2018)",
        "79be598907dfe7ba85c0bcd091caea54385da12e10f4c1b5c8178177ad274d54",
    ),
    "TPS22918DBVR": (
        "TI SLVSD76C",
        "Rev C (Jul. 2017)",
        "766d8364c068a616f89506ab8bc777162d8716edc8a6a5d939ebdf4ed2aeb046",
    ),
    "SN74LVC1G08DBVR": (
        "TI SCES217AA",
        "Rev AA (Aug. 2026)",
        "627e4419b28215e00ddec21405c2cf1b0193d870ccae0f8768475da620bc1cf4",
    ),
}

EXPECTED_TRUTH_REVISIONS = {
    "BQ25890RTWR": "SLUSC86D (Oct. 2022)",
    "EG25GGB-MINIPCIE": "V1.3 (2021-09-28)",
    "ES8316": "Rev 6.0 (Sep. 2018)",
    "FUSB302BMPX": "onsemi FUSB302B-D Rev 5 (Aug. 2021)",
    "MIKROE-6559": "Secure Tropic Click Schematic v101 + ODD_TR01 Rev A.11",
    "RK3588S": "Rev 1.1 (Jan. 2022)",
    "RK806S-5": "Rev 1.5 (Jul. 2024)",
    "SN74LVC1G08DBVR": "TI SCES217AA (Aug. 2026)",
    "STM32U575RIT6": "DS13737 Rev 10",
    "TPS22918DBVR": "SLVSD76C (Jul. 2017)",
    "TPS62A06DRLR": "SLUSET0A (Jun. 2023)",
    "TS3USB221ARSER": "TI SCDS277C (Oct. 2024)",
    "TS5A3159ADBVR": "TI SCDS200F (Jan. 2018)",
    "TXU0304PWR": "TI SCES935A (Nov. 2021)",
}

EXPECTED_COMPANION_DOCUMENTS = {
    "MIKROE-6559": frozenset(
        {
            (
                "Tropic Square ODD_TR01 Datasheet",
                "Rev A.11",
                "ae647fa59ace0f386d3e964ab6dc476fcc6b6ac584932f5a8bab360478a7978a",
            )
        }
    )
}

EXPECTED_INSTANCES = frozenset(
    {
        ("ap.core.U1", "U1", "RK3588S", "dom_ap"),
        ("security.rot.U2", "U2", "MIKROE-6559", "dom_rot"),
        ("ec.ctrl.U3", "U3", "STM32U575RIT6", "dom_ec"),
        ("radio.baseband.U4", "U4", "EG25GGB-MINIPCIE", "dom_baseband"),
        ("power.pmic.U5", "U5", "RK806S-5", "dom_ec"),
        ("power.charger.U6", "U6", "BQ25890RTWR", "dom_ec"),
        ("usb.pd.U7", "U7", "FUSB302BMPX", "dom_ec"),
        ("audio.codec.U8", "U8", "ES8316", "dom_av"),
        ("power.bb_buck.U9", "U9", "TPS62A06DRLR", "dom_ec"),
        ("radio.bb_usb_iso.U10", "U10", "TS3USB221ARSER", "dom_ec"),
        ("security.rot_xlat.U11", "U11", "TXU0304PWR", "dom_rot"),
        ("audio.mic_iso_sig.U12", "U12", "TS5A3159ADBVR", "dom_av"),
        ("power.sw_wifi.U13", "U13", "TPS22918DBVR", "dom_ec"),
        ("power.sw_mic.U14", "U14", "TPS22918DBVR", "dom_ec"),
        ("power.sw_cam2v8.U15", "U15", "TPS22918DBVR", "dom_ec"),
        ("power.sw_cam1v2.U16", "U16", "TPS22918DBVR", "dom_ec"),
        ("power.sw_gnss.U17", "U17", "TPS22918DBVR", "dom_ec"),
        ("security.rst_gate.U18", "U18", "SN74LVC1G08DBVR", "dom_ec"),
        ("audio.mic_iso_bias.U19", "U19", "TS5A3159ADBVR", "dom_av"),
        ("security.rot_ap_xlat.U20", "U20", "TXU0304PWR", "dom_rot"),
        ("usb.esd.D1", "D1", "TPD4E05U06DQAR", "dom_io"),
        ("usb.esd.D2", "D2", "TPD4E05U06DQAR", "dom_io"),
        ("camera.csi_hdr.J4", "J4", "HDR-CSI0-BENCH", "dom_av"),
        ("radio.wifi_hdr.J5", "J5", "HDR-WIFI-BENCH", "dom_wifi"),
        ("audio.mic_hdr.J6", "J6", "HDR-MIC-BENCH", "dom_av"),
        ("radio.gnss_hdr.J7", "J7", "HDR-GNSS-BENCH", "dom_gnss"),
    }
)

# Preserve original 8650fe5 UUID assignments (stable incremental layout identity)
LOCKED_ORIGINAL_UUIDS = {
    "ap.core.U1": "4a010000-0000-5000-8000-000000000001",
    "security.rot.U2": "4a010000-0000-5000-8000-000000000002",
    "ec.ctrl.U3": "4a010000-0000-5000-8000-000000000003",
    "radio.baseband.U4": "4a010000-0000-5000-8000-000000000004",
    "power.pmic.U5": "4a010000-0000-5000-8000-000000000005",
    "power.charger.U6": "4a010000-0000-5000-8000-000000000006",
    "usb.pd.U7": "4a010000-0000-5000-8000-000000000007",
    "audio.codec.U8": "4a010000-0000-5000-8000-000000000008",
    "usb.esd.D1": "4a010000-0000-5000-8000-000000000009",
    "usb.esd.D2": "4a010000-0000-5000-8000-000000000010",
}

EXPECTED_RAIL_TOPOLOGY = {
    "VSYS_NVDC": ("power.charger.U6", frozenset({"power.pmic.U5", "power.bb_buck.U9"})),
    "1V8_AON": (
        "power.pmic.U5",
        frozenset(
            {
                "ap.core.U1",
                "ec.ctrl.U3",
                "power.charger.U6",
                "audio.codec.U8",
                "security.rot_xlat.U11",
                "security.rot_ap_xlat.U20",
                "power.sw_mic.U14",
                "power.sw_gnss.U17",
                "security.rst_gate.U18",
            }
        ),
    ),
    "VDD_LOGIC_0V75": ("power.pmic.U5", frozenset({"ap.core.U1"})),
    "VDD_CPU_BIG_0V85": ("power.pmic.U5", frozenset({"ap.core.U1"})),
    "VDD_3V3_IO": (
        "power.pmic.U5",
        frozenset(
            {
                "security.rot.U2",
                "usb.pd.U7",
                "audio.codec.U8",
                "radio.bb_usb_iso.U10",
                "security.rot_xlat.U11",
                "security.rot_ap_xlat.U20",
                "audio.mic_iso_sig.U12",
                "audio.mic_iso_bias.U19",
                "power.sw_wifi.U13",
            }
        ),
    ),
    "VCC_3V3_BB": ("power.bb_buck.U9", frozenset({"radio.baseband.U4"})),
    "VDD_CAM_2V8_PRE": ("power.pmic.U5", frozenset({"power.sw_cam2v8.U15"})),
    "VDD_CAM_1V2_PRE": ("power.pmic.U5", frozenset({"power.sw_cam1v2.U16"})),
    "VDD_WIFI_3V3": ("power.sw_wifi.U13", frozenset({"radio.wifi_hdr.J5"})),
    "VDD_MIC_1V8": ("power.sw_mic.U14", frozenset({"audio.mic_hdr.J6"})),
    "VDD_CAM_2V8": ("power.sw_cam2v8.U15", frozenset({"camera.csi_hdr.J4"})),
    "VDD_CAM_1V2": ("power.sw_cam1v2.U16", frozenset({"camera.csi_hdr.J4"})),
    "VDD_GNSS_1V8": ("power.sw_gnss.U17", frozenset({"radio.gnss_hdr.J7"})),
}

EXPECTED_U5_RAILS = frozenset(
    {
        "1V8_AON",
        "VDD_LOGIC_0V75",
        "VDD_CPU_BIG_0V85",
        "VDD_3V3_IO",
        "VDD_CAM_2V8_PRE",
        "VDD_CAM_1V2_PRE",
    }
)

EXPECTED_RK806_REQUIRED_PINS = (
    ("21", "VCCA", "power_in", "VSYS_NVDC"),
    ("52", "VCC1", "power_in", "VSYS_NVDC"),
    ("53", "VCC1_B", "power_in", "VSYS_NVDC"),
    ("33", "VCC2", "power_in", "VSYS_NVDC"),
    ("34", "VCC2_B", "power_in", "VSYS_NVDC"),
    ("22", "VCC4", "power_in", "VSYS_NVDC"),
    ("28", "VCC6", "power_in", "VSYS_NVDC"),
    ("7", "VCC8", "power_in", "VSYS_NVDC"),
    ("1", "VCC9", "power_in", "VSYS_NVDC"),
    ("50", "SW1", "power_out", "VDD_CPU_BIG_0V85"),
    ("51", "SW1_B", "power_out", "VDD_CPU_BIG_0V85"),
    ("35", "SW2", "power_out", "VDD_LOGIC_0V75"),
    ("36", "SW2_B", "power_out", "VDD_LOGIC_0V75"),
    ("23", "SW4", "power_out", "VDD_3V3_IO"),
    ("29", "SW6", "power_out", "VDD_CAM_2V8_PRE"),
    ("30", "VOUT6", "input", "VDD_CAM_2V8_PRE"),
    ("31", "FB6", "input", "FB_DIV"),
    ("6", "SW8", "power_out", "1V8_AON"),
    ("68", "SW9", "power_out", "VDD_CAM_1V2_PRE"),
    ("67", "VOUT9", "input", "VDD_CAM_1V2_PRE"),
    ("66", "FB9", "input", "FB_DIV"),
    ("20", "VCCIO", "power_out", "PMIC_VCCIO_1V8"),
)

EXPECTED_RK3588_REQUIRED_PINS = (
    ("H27", "VDD_LOGIC_1", "power_in", "VDD_LOGIC_0V75"),
    ("M24", "VDD_CPU_BIG0_1", "power_in", "VDD_CPU_BIG_0V85"),
    ("H31", "VCCIO1_1V8", "power_in", "1V8_AON"),
    ("N37", "PMUIO1_1V8_1", "power_in", "1V8_AON"),
    ("V37", "PMUIO2_1V8_1", "power_in", "1V8_AON"),
)

EXPECTED_LOAD_SWITCH_PATHS = {
    "power.sw_wifi.U13": ("VDD_3V3_IO", "VDD_WIFI_3V3", "radio.wifi_hdr.J5"),
    "power.sw_mic.U14": ("1V8_AON", "VDD_MIC_1V8", "audio.mic_hdr.J6"),
    "power.sw_cam2v8.U15": ("VDD_CAM_2V8_PRE", "VDD_CAM_2V8", "camera.csi_hdr.J4"),
    "power.sw_cam1v2.U16": ("VDD_CAM_1V2_PRE", "VDD_CAM_1V2", "camera.csi_hdr.J4"),
    "power.sw_gnss.U17": ("1V8_AON", "VDD_GNSS_1V8", "radio.gnss_hdr.J7"),
}

EXPECTED_IC_SUPPLIES = {
    "ap.core.U1": frozenset({"VDD_LOGIC_0V75", "VDD_CPU_BIG_0V85", "1V8_AON"}),
    "security.rot.U2": frozenset({"VDD_3V3_IO"}),
    "ec.ctrl.U3": frozenset({"1V8_AON"}),
    "radio.baseband.U4": frozenset({"VCC_3V3_BB"}),
    "power.pmic.U5": frozenset({"VSYS_NVDC"}),
    "power.charger.U6": frozenset({"1V8_AON"}),
    "usb.pd.U7": frozenset({"VDD_3V3_IO"}),
    "audio.codec.U8": frozenset({"1V8_AON", "VDD_3V3_IO"}),
    "power.bb_buck.U9": frozenset({"VSYS_NVDC"}),
    "radio.bb_usb_iso.U10": frozenset({"VDD_3V3_IO"}),
    "security.rot_xlat.U11": frozenset({"1V8_AON", "VDD_3V3_IO"}),
    "audio.mic_iso_sig.U12": frozenset({"VDD_3V3_IO"}),
    "power.sw_wifi.U13": frozenset({"VDD_3V3_IO"}),
    "power.sw_mic.U14": frozenset({"1V8_AON"}),
    "power.sw_cam2v8.U15": frozenset({"VDD_CAM_2V8_PRE"}),
    "power.sw_cam1v2.U16": frozenset({"VDD_CAM_1V2_PRE"}),
    "power.sw_gnss.U17": frozenset({"1V8_AON"}),
    "security.rst_gate.U18": frozenset({"1V8_AON"}),
    "audio.mic_iso_bias.U19": frozenset({"VDD_3V3_IO"}),
    "security.rot_ap_xlat.U20": frozenset({"1V8_AON", "VDD_3V3_IO"}),
}

NON_REGULATOR_POWERED_ICS = (
    "ap.core.U1",
    "security.rot.U2",
    "ec.ctrl.U3",
    "radio.baseband.U4",
    "usb.pd.U7",
    "audio.codec.U8",
    "radio.bb_usb_iso.U10",
    "security.rot_xlat.U11",
    "audio.mic_iso_sig.U12",
    "security.rst_gate.U18",
    "audio.mic_iso_bias.U19",
    "security.rot_ap_xlat.U20",
)

EXPECTED_SEQUENCING_EDGES = frozenset(
    {
        ("VSYS_NVDC", "VDD_LOGIC_0V75", "pmic_internal", 2.0),
        ("VDD_LOGIC_0V75", "VDD_CPU_BIG_0V85", "pmic_internal", 0.0),
        ("VDD_LOGIC_0V75", "1V8_AON", "pmic_internal", 1.0),
        ("1V8_AON", "VDD_CAM_1V2_PRE", "pmic_internal", 1.0),
        ("VDD_CAM_1V2_PRE", "VDD_3V3_IO", "pmic_internal", 1.0),
        ("VDD_3V3_IO", "VDD_CAM_2V8_PRE", "pmic_internal", 2.0),
        ("1V8_AON", "VCC_3V3_BB", "ec_gpio", 12.0),
        ("VDD_3V3_IO", "VDD_WIFI_3V3", "ec_gpio", 5.0),
        ("1V8_AON", "VDD_MIC_1V8", "ec_gpio", 5.0),
        ("VDD_CAM_2V8_PRE", "VDD_CAM_2V8", "ec_gpio", 2.0),
        ("VDD_CAM_1V2_PRE", "VDD_CAM_1V2", "ec_gpio", 2.0),
        ("1V8_AON", "VDD_GNSS_1V8", "ec_gpio", 5.0),
    }
)

EXPECTED_TRUTH_ROLES = {
    "BQ25890RTWR": "charger_fuel_gauge",
    "EG25GGB-MINIPCIE": "cellular_baseband",
    "ES8316": "audio_codec",
    "FUSB302BMPX": "power_switch",
    "MIKROE-6559": "root_of_trust",
    "RK3588S": "application_processor",
    "RK806S-5": "pmic",
    "SN74LVC1G08DBVR": "bus_isolator",
    "STM32U575RIT6": "embedded_controller",
    "TPS22918DBVR": "power_switch",
    "TPS62A06DRLR": "pmic",
    "TS3USB221ARSER": "bus_isolator",
    "TS5A3159ADBVR": "bus_isolator",
    "TXU0304PWR": "bus_isolator",
}

EXPECTED_TRUTH_POWER_RAILS = {
    "BQ25890RTWR": frozenset({"1V8_AON"}),
    "EG25GGB-MINIPCIE": frozenset({"VCC_3V3_BB"}),
    "ES8316": frozenset({"VDD_3V3_IO", "1V8_AON"}),
    "FUSB302BMPX": frozenset({"VDD_3V3_IO"}),
    "MIKROE-6559": frozenset({"VDD_3V3_IO"}),
    "RK3588S": frozenset({"VDD_LOGIC_0V75", "VDD_CPU_BIG_0V85", "1V8_AON"}),
    "RK806S-5": frozenset({"VSYS_NVDC"}),
    "SN74LVC1G08DBVR": frozenset({"1V8_AON"}),
    "STM32U575RIT6": frozenset({"1V8_AON"}),
    "TPS22918DBVR": frozenset({"VDD_3V3_IO", "1V8_AON", "VDD_CAM_2V8_PRE", "VDD_CAM_1V2_PRE"}),
    "TPS62A06DRLR": frozenset({"VSYS_NVDC"}),
    "TS3USB221ARSER": frozenset({"VDD_3V3_IO"}),
    "TS5A3159ADBVR": frozenset({"VDD_3V3_IO"}),
    "TXU0304PWR": frozenset({"1V8_AON", "VDD_3V3_IO"}),
}

PASSIVE_INSTANCES = frozenset(
    {
        "usb.esd.D1",
        "usb.esd.D2",
        "camera.csi_hdr.J4",
        "radio.wifi_hdr.J5",
        "audio.mic_hdr.J6",
        "radio.gnss_hdr.J7",
    }
)

BGA_BALL_COORD_MPNS = frozenset({"RK3588S"})

EXPECTED_RAIL_NOMINAL_V = {
    "VSYS_NVDC": 3.9,
    "1V8_AON": 1.8,
    "VDD_LOGIC_0V75": 0.75,
    "VDD_CPU_BIG_0V85": 0.85,
    "VDD_3V3_IO": 3.3,
    "VCC_3V3_BB": 3.3,
    "VDD_CAM_2V8_PRE": 2.8,
    "VDD_CAM_1V2_PRE": 1.2,
    "VDD_WIFI_3V3": 3.3,
    "VDD_MIC_1V8": 1.8,
    "VDD_CAM_2V8": 2.8,
    "VDD_CAM_1V2": 1.2,
    "VDD_GNSS_1V8": 1.8,
}

EXPECTED_RAIL_RATED_MA = {
    "VSYS_NVDC": 6000.0,
    "1V8_AON": 1500.0,
    "VDD_LOGIC_0V75": 4000.0,
    "VDD_CPU_BIG_0V85": 5000.0,
    "VDD_3V3_IO": 2000.0,
    "VCC_3V3_BB": 6000.0,
    "VDD_CAM_2V8_PRE": 500.0,
    "VDD_CAM_1V2_PRE": 500.0,
    "VDD_WIFI_3V3": 1500.0,
    "VDD_MIC_1V8": 300.0,
    "VDD_CAM_2V8": 500.0,
    "VDD_CAM_1V2": 500.0,
    "VDD_GNSS_1V8": 400.0,
}

EXPECTED_RAIL_SW_FREQ_MHZ = {
    "VSYS_NVDC": 1.5,
    "1V8_AON": 2.3,
    "VDD_LOGIC_0V75": 2.3,
    "VDD_CPU_BIG_0V85": 2.3,
    "VDD_3V3_IO": 2.3,
    "VCC_3V3_BB": 2.2,
    "VDD_CAM_2V8_PRE": 2.3,
    "VDD_CAM_1V2_PRE": 2.3,
}

EXPECTED_MOUNTING_HOLES = frozenset({"mh_bl", "mh_br", "mh_tl", "mh_tr"})
EXPECTED_EXTERNAL_DATUMS = {
    "port_usb_c": ("usb_c", "-y"),
    "btn_power": ("power_button", "+x"),
    "btn_volume": ("volume_button", "+x"),
    "sw_kill_cellular": ("kill_switch", "-x"),
    "sw_kill_wifi_bt": ("kill_switch", "-x"),
    "sw_kill_mic": ("kill_switch", "-x"),
    "sw_kill_cam": ("kill_switch", "-x"),
    "sw_kill_gnss": ("kill_switch", "-x"),
    "sim_tray": ("sim_tray", "+x"),
    "speaker_hdr": ("speaker", "+z"),
    "mic_hdr": ("microphone", "+z"),
    "ant_sma_lte": ("antenna_slit", "+y"),
    "ant_sma_wifi": ("antenna_slit", "+y"),
    "ant_sma_gnss": ("antenna_slit", "+y"),
}
EXPECTED_ANTENNA_KEEPOUTS = frozenset({"rf_keepout_lte", "rf_keepout_wifi", "rf_keepout_gnss"})
EXPECTED_ANTENNA_KEEPOUT_DATUMS = {
    "rf_keepout_lte": "ant_sma_lte",
    "rf_keepout_wifi": "ant_sma_wifi",
    "rf_keepout_gnss": "ant_sma_gnss",
}
EXPECTED_BANNED_MATERIALS = frozenset(
    {"copper", "aluminum", "steel_fastener", "emi_shield", "battery"}
)
EXPECTED_FPC_ROUTES = {
    "fpc_dsi0": ("ap.core.U1", "display.conn.J3"),
    "fpc_csi0": ("ap.core.U1", "camera.csi_hdr.J4"),
    "fpc_batt": ("power.charger.U6", "battery.pack.BT1"),
}
EXTERNAL_FPC_ENDPOINTS = frozenset({"display.conn.J3", "battery.pack.BT1"})
EXPECTED_ASSEMBLY_STEPS = frozenset(
    {
        (1, "standoffs_m3_4x"),
        (2, "pcb_6l_carrier"),
        (3, "battery_pack_bench"),
        (4, "eg25g_minipcie_module"),
        (5, "mikroe_6559_rot_click"),
    }
)
EXPECTED_TRUST_DOMAINS = frozenset(
    {
        ("dom_ap", "ap_rich_os", False),
        ("dom_rot", "root_of_trust", False),
        ("dom_ec", "embedded_controller", False),
        ("dom_baseband", "baseband", True),
        ("dom_wifi", "wifi_bt", True),
        ("dom_gnss", "gnss", True),
        ("dom_av", "sensors_av", False),
        ("dom_io", "external_io", True),
    }
)
EXPECTED_BUS_LINKS = frozenset(
    {
        ("link_ap_baseband_usb", "dom_ap", "dom_baseband", "usb2", False, False, "inner", None),
        ("link_ap_rot_spi", "dom_ap", "dom_rot", "spi", False, False, "buried_shielded", None),
        ("link_ec_rot_spi", "dom_ec", "dom_rot", "spi", False, False, "buried_shielded", None),
        ("link_ap_pmic_spi", "dom_ap", "dom_ec", "spi", False, False, "inner", None),
        ("link_ec_charger_i2c", "dom_ec", "dom_ec", "i2c", False, False, "inner", "0x6a"),
        ("link_ec_pd_i2c", "dom_ec", "dom_ec", "i2c", False, False, "inner", "0x22"),
        ("link_ap_audio_i2c", "dom_ap", "dom_av", "i2c", False, False, "inner", "0x11"),
        ("link_usbc_external_usb", "dom_io", "dom_ap", "usb3", False, False, "inner", None),
    }
)
EXPECTED_RF_CHAINS = frozenset(
    {
        (
            "rf_lte_main",
            "ant_sma_lte",
            "radio.baseband.U4",
            50.0,
            "pi",
            frozenset({"lte_low_band", "lte_mid_high_band"}),
        ),
        (
            "rf_wifi_dual",
            "ant_sma_wifi",
            "radio.wifi_hdr.J5",
            50.0,
            "t",
            frozenset({"wifi_2g4", "wifi_5g"}),
        ),
        (
            "rf_gnss_rx",
            "ant_sma_gnss",
            "radio.gnss_hdr.J7",
            50.0,
            "l",
            frozenset({"gnss_l1"}),
        ),
    }
)
EXPECTED_CLOCK_HARMONICS = frozenset(
    {
        ("clk_ap_24m", 24.0, 5),
        ("clk_ec_32k", 0.032768, 3),
        ("clk_aud_mclk", 12.288, 5),
    }
)
EXPECTED_MAX_OPENNESS_TIER = {
    "application_processor": "O1",
    "root_of_trust": "O0",
    "embedded_controller": "O1",
    "cellular_baseband": "O2",
    "wifi_bt_radio": "O2",
}
EXPECTED_REQUIRED_KILL_SWITCHES = frozenset(
    {"cellular", "wifi_bt", "microphone", "camera", "gnss"}
)
EXPECTED_BLOB_EXCEPTIONS = frozenset(
    {
        ("application_processor", "rk3588_ddr_*", "B1", False, "ADR-0007"),
        ("application_processor", "mali_csffw*", "B2", False, "ADR-0007"),
        ("cellular_baseband", "eg25g_*", "B2", True, "ADR-0006"),
    }
)
EXPECTED_TRUTH_OPENNESS = {
    mpn: (
        "O0" if mpn == "MIKROE-6559" else ("O2" if mpn == "EG25GGB-MINIPCIE" else "O1"),
        False,
        True,
    )
    for mpn in EXPECTED_TRUTH_MPNS
}
EXPECTED_TRUTH_BLOBS = {
    "RK3588S": frozenset(
        {
            (
                "rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin",
                "B1",
                "boot_init_once",
                False,
                True,
                False,
                "ddr_phy_spl",
                "BSD-3-Clause-Clear",
            ),
            (
                "mali_csffw.bin",
                "B2",
                "runtime_isolated_coprocessor",
                False,
                True,
                True,
                "gpu_csf_mcu",
                "LicenseRef-LICENCE.mali-csffw-vpu",
            ),
        }
    ),
    "EG25GGB-MINIPCIE": frozenset(
        {
            (
                "eg25g_mdm9207_modem_fw",
                "B2",
                "runtime_isolated_coprocessor",
                False,
                False,
                True,
                "mdm9207_baseband",
                None,
            ),
        }
    ),
}
EXPECTED_RF_BANDS = {
    "lte_low_band": (698.0, 960.0, -6.0, -5.5, 12.0, 1.6, "1g_fcc"),
    "lte_mid_high_band": (1710.0, 2690.0, -6.0, -4.0, 14.0, 1.6, "1g_fcc"),
    "wifi_2g4": (2400.0, 2483.5, -10.0, -3.5, 15.0, 1.6, "1g_fcc"),
    "wifi_5g": (5150.0, 5850.0, -10.0, -4.0, 15.0, 1.6, "1g_fcc"),
    "gnss_l1": (1574.4, 1576.4, -10.0, -4.5, 18.0, 1.6, "1g_fcc"),
}
EXPECTED_Z_STACKUP = {
    "bottom_standoffs_clearance": (2.0, 0.1, 0.1),
    "pcb_6l_fr4": (1.6, 0.16, 0.16),
    "top_soc_heatsink_sockets": (12.5, 0.5, 0.5),
    "mikroe_click_and_headers": (4.5, 0.4, 0.4),
}
EXPECTED_MASS_SUBSYSTEMS = {
    "pcb_6l_populated_carrier": 88.0,
    "soc_heatsink_and_brackets": 54.0,
    "battery_pack_bench": 64.0,
    "cellular_and_rot_modules": 28.0,
    "standoffs_headers_fasteners": 16.0,
}
EXPECTED_POWER_PROFILES = {
    "deep_sleep_modem_killed": (45.0, 180.0, 120.0),
    "cellular_standby_idle": (190.0, 900.0, 60.0),
    "screen_on_light_browse": (1450.0, 4200.0, 9.0),
    "sustained_compute_burst": (4500.0, 10500.0, 2.5),
}

EXPECTED_BOARD_OUTLINE = (
    (-75.0, -50.0),
    (75.0, -50.0),
    (75.0, 50.0),
    (-75.0, 50.0),
)

EXPECTED_KEEPOUTS = frozenset({"U1", "U2", "U4", "U5", "U6", "U9", "U11", "U18", "U20", "J1", "J2"})

EXPECTED_SHIELD_MEMBERS = {
    "shield_pmic_power": frozenset({"U5", "U6", "U9", "U11", "U18", "U20"}),
    "shield_baseband_zone": frozenset({"U4"}),
}

EXPECTED_KILL_SWITCHES = {
    ("kill_sw_cell", "cellular"): (
        frozenset({"VCC_3V3_BB"}),
        frozenset({"BB_USB_DP", "BB_USB_DM", "BB_UART_TX", "BB_UART_RX"}),
    ),
    ("kill_sw_wifi", "wifi_bt"): (
        frozenset({"VDD_WIFI_3V3"}),
        frozenset({"WIFI_SDIO_CLK", "WIFI_SDIO_CMD", "BT_UART_TX"}),
    ),
    ("kill_sw_mic", "microphone"): (
        frozenset({"VDD_MIC_1V8"}),
        frozenset({"MIC_PDM_CLK", "MIC_PDM_DATA", "TRRS_MIC_IN", "MICBIAS"}),
    ),
    ("kill_sw_cam", "camera"): (
        frozenset({"VDD_CAM_2V8", "VDD_CAM_1V2"}),
        frozenset(
            {"CAM_I2C_SDA", "CAM_I2C_SCL", "CSI0_CLK_P", "CSI0_CLK_N", "CSI0_D0_P", "CSI0_D0_N"}
        ),
    ),
    ("kill_sw_gnss", "gnss"): (
        frozenset({"VDD_GNSS_1V8"}),
        frozenset({"GNSS_UART_TX", "GNSS_UART_RX"}),
    ),
}

EXPECTED_HIGH_SPEED_BUS_PAIRS = {
    "dram_lpddr4x": ("lpddr4x", 80.0, 15.0, 2.0, frozenset({("DRAM_CK_P", "DRAM_CK_N")})),
    "disp_dsi0": (
        "mipi_dsi",
        100.0,
        10.0,
        1.5,
        frozenset({("DSI0_CLK_P", "DSI0_CLK_N"), ("DSI0_D0_P", "DSI0_D0_N")}),
    ),
    "cam_csi0": (
        "mipi_csi2",
        100.0,
        10.0,
        1.5,
        frozenset({("CSI0_CLK_P", "CSI0_CLK_N"), ("CSI0_D0_P", "CSI0_D0_N")}),
    ),
    "bb_usb2": ("usb2", 90.0, 25.0, 3.0, frozenset({("BB_USB_DP", "BB_USB_DM")})),
    "usbc_usb3": (
        "usb3",
        90.0,
        5.0,
        1.0,
        frozenset({("USBC_TX_P", "USBC_TX_N"), ("USBC_RX_P", "USBC_RX_N")}),
    ),
}

EXPECTED_PINMUX_ASSIGNMENTS = frozenset(
    {
        ("EC_PB6_I2C1_SCL", "power.charger.U6", "SCL", "1V8_AON", 1.8, "AF4_I2C1", "ec_i2c1", "0x6a"),
        ("EC_PB7_I2C1_SDA", "power.charger.U6", "SDA", "1V8_AON", 1.8, "AF4_I2C1", "ec_i2c1", "0x6a"),
        ("EC_PC0_I2C3_SCL", "usb.pd.U7", "SCL", "1V8_AON", 1.8, "AF4_I2C3", "ec_i2c3", "0x22"),
        ("EC_PC1_I2C3_SDA", "usb.pd.U7", "SDA", "1V8_AON", 1.8, "AF4_I2C3", "ec_i2c3", "0x22"),
        ("AP_N41_I2C3_SCL_M0", "audio.codec.U8", "CCLK", "1V8_AON", 1.8, "I2C3_M0", "ap_i2c3", "0x11"),
        ("AP_R38_I2C3_SDA_M0", "audio.codec.U8", "CDATA", "1V8_AON", 1.8, "I2C3_M0", "ap_i2c3", "0x11"),
        ("EC_PA5_SPI1_SCK", "security.rot_xlat.U11", "A1", "1V8_AON", 1.8, "AF5_SPI1", "ec_spi1", None),
        ("EC_PA7_SPI1_MOSI", "security.rot_xlat.U11", "A2", "1V8_AON", 1.8, "AF5_SPI1", "ec_spi1", None),
        ("EC_PA6_SPI1_MISO", "security.rot_xlat.U11", "A4Y", "1V8_AON", 1.8, "AF5_SPI1", "ec_spi1", None),
        ("EC_PA4_SPI1_NSS", "security.rot_xlat.U11", "A3", "1V8_AON", 1.8, "AF5_SPI1", "ec_spi1", None),
        ("XLAT_B1Y_SPI_SCK", "security.rot.U2", "SPI_SCK", "VDD_3V3_IO", 3.3, "SPI_3V3", "rot_spi_3v3", None),
        ("XLAT_B2Y_SPI_MOSI", "security.rot.U2", "SPI_SDI", "VDD_3V3_IO", 3.3, "SPI_3V3", "rot_spi_3v3", None),
        ("XLAT_B4_SPI_MISO", "security.rot.U2", "SPI_SDO", "VDD_3V3_IO", 3.3, "SPI_3V3", "rot_spi_3v3", None),
        ("XLAT_B3Y_SPI_CSN", "security.rot.U2", "SPI_CSN", "VDD_3V3_IO", 3.3, "SPI_3V3", "rot_spi_3v3", None),
        ("AP_Y39_SPI2_CLK_M2", "power.pmic.U5", "CLK", "1V8_AON", 1.8, "SPI2_M2", "ap_spi2", None),
        ("AP_W39_SPI2_MOSI_M2", "power.pmic.U5", "MOSI", "1V8_AON", 1.8, "SPI2_M2", "ap_spi2", None),
        ("AP_Y38_SPI2_MISO_M2", "power.pmic.U5", "MISO", "1V8_AON", 1.8, "SPI2_M2", "ap_spi2", None),
        ("AP_W40_SPI2_CS0_M2", "power.pmic.U5", "CS", "1V8_AON", 1.8, "SPI2_M2", "ap_spi2", None),
        ("EC_PB0_AP_RST_REL_H", "security.rst_gate.U18", "B", "1V8_AON", 1.8, "GPIO_PP", None, None),
        ("EC_PB1_ROT_EC_OE", "security.rot_xlat.U11", "OE", "1V8_AON", 1.8, "GPIO_PP", None, None),
        ("EC_PB2_ROT_AP_OE", "security.rot_ap_xlat.U20", "OE", "1V8_AON", 1.8, "GPIO_PP", None, None),
        ("AP_M37_SPI0_CLK_M2", "security.rot_ap_xlat.U20", "A1", "1V8_AON", 1.8, "SPI0_M2", "ap_spi0", None),
        ("AP_M38_SPI0_MOSI_M2", "security.rot_ap_xlat.U20", "A2", "1V8_AON", 1.8, "SPI0_M2", "ap_spi0", None),
        ("AP_G39_SPI0_MISO_M2", "security.rot_ap_xlat.U20", "A4Y", "1V8_AON", 1.8, "SPI0_M2", "ap_spi0", None),
        ("AP_M39_SPI0_CS0_M2", "security.rot_ap_xlat.U20", "A3", "1V8_AON", 1.8, "SPI0_M2", "ap_spi0", None),
        ("AP_XLAT_B1Y_SPI_SCK", "security.rot.U2", "SPI_SCK", "VDD_3V3_IO", 3.3, "SPI_3V3", "ap_rot_spi_3v3", None),
        ("AP_XLAT_B2Y_SPI_MOSI", "security.rot.U2", "SPI_SDI", "VDD_3V3_IO", 3.3, "SPI_3V3", "ap_rot_spi_3v3", None),
        ("AP_XLAT_B4_SPI_MISO", "security.rot.U2", "SPI_SDO", "VDD_3V3_IO", 3.3, "SPI_3V3", "ap_rot_spi_3v3", None),
        ("AP_XLAT_B3Y_SPI_CSN", "security.rot.U2", "SPI_CSN", "VDD_3V3_IO", 3.3, "SPI_3V3", "ap_rot_spi_3v3", None),
    }
)

EXPECTED_PINMUX_PHYSICAL_PINS = {
    "EC_PB6_I2C1_SCL": (
        ("ec.ctrl.U3", "58", "PB6", "bidir", "1V8_AON", False, "AF4_I2C1"),
        ("power.charger.U6", "5", "SCL", "input", "1V8_AON", False, "AF4_I2C1"),
    ),
    "EC_PB7_I2C1_SDA": (
        ("ec.ctrl.U3", "59", "PB7", "bidir", "1V8_AON", False, "AF4_I2C1"),
        ("power.charger.U6", "6", "SDA", "bidir", "1V8_AON", False, "AF4_I2C1"),
    ),
    "EC_PC0_I2C3_SCL": (
        ("ec.ctrl.U3", "8", "PC0", "bidir", "1V8_AON", False, "AF4_I2C3"),
        ("usb.pd.U7", "6", "SCL", "input", "1V8_AON", False, "AF4_I2C3"),
    ),
    "EC_PC1_I2C3_SDA": (
        ("ec.ctrl.U3", "9", "PC1", "bidir", "1V8_AON", False, "AF4_I2C3"),
        ("usb.pd.U7", "7", "SDA", "open_drain", "1V8_AON", False, "AF4_I2C3"),
    ),
    "AP_N41_I2C3_SCL_M0": (
        ("ap.core.U1", "N41", "I2C3_SCL_M0", "bidir", "1V8_AON", False, "I2C3_M0"),
        ("audio.codec.U8", "1", "CCLK", "input", "1V8_AON", False, "I2C3_M0"),
    ),
    "AP_R38_I2C3_SDA_M0": (
        ("ap.core.U1", "R38", "I2C3_SDA_M0", "bidir", "1V8_AON", False, "I2C3_M0"),
        ("audio.codec.U8", "32", "CDATA", "bidir", "1V8_AON", False, "I2C3_M0"),
    ),
    "EC_PA5_SPI1_SCK": (
        ("ec.ctrl.U3", "21", "PA5", "output", "1V8_AON", False, "AF5_SPI1"),
        ("security.rot_xlat.U11", "2", "A1", "input", "1V8_AON", False, "AF5_SPI1"),
    ),
    "EC_PA7_SPI1_MOSI": (
        ("ec.ctrl.U3", "23", "PA7", "output", "1V8_AON", False, "AF5_SPI1"),
        ("security.rot_xlat.U11", "3", "A2", "input", "1V8_AON", False, "AF5_SPI1"),
    ),
    "EC_PA6_SPI1_MISO": (
        ("ec.ctrl.U3", "22", "PA6", "input", "1V8_AON", False, "AF5_SPI1"),
        ("security.rot_xlat.U11", "5", "A4Y", "output", "1V8_AON", False, "AF5_SPI1"),
    ),
    "EC_PA4_SPI1_NSS": (
        ("ec.ctrl.U3", "20", "PA4", "output", "1V8_AON", True, "AF5_SPI1"),
        ("security.rot_xlat.U11", "4", "A3", "input", "1V8_AON", True, "AF5_SPI1"),
    ),
    "XLAT_B1Y_SPI_SCK": (
        ("security.rot_xlat.U11", "13", "B1Y", "output", "VDD_3V3_IO", False, None),
        ("security.rot.U2", "4", "SPI_SCK", "input", "VDD_3V3_IO", False, "SPI_3V3"),
    ),
    "XLAT_B2Y_SPI_MOSI": (
        ("security.rot_xlat.U11", "12", "B2Y", "output", "VDD_3V3_IO", False, None),
        ("security.rot.U2", "6", "SPI_SDI", "input", "VDD_3V3_IO", False, "SPI_3V3"),
    ),
    "XLAT_B4_SPI_MISO": (
        ("security.rot_xlat.U11", "10", "B4", "input", "VDD_3V3_IO", False, None),
        ("security.rot.U2", "5", "SPI_SDO", "output", "VDD_3V3_IO", False, "SPI_3V3"),
    ),
    "XLAT_B3Y_SPI_CSN": (
        ("security.rot_xlat.U11", "11", "B3Y", "output", "VDD_3V3_IO", True, None),
        ("security.rot.U2", "3", "SPI_CSN", "input", "VDD_3V3_IO", True, "SPI_3V3"),
    ),
    "AP_Y39_SPI2_CLK_M2": (
        ("ap.core.U1", "Y39", "SPI2_CLK_M2", "output", "1V8_AON", False, "SPI2_M2"),
        ("power.pmic.U5", "17", "CLK", "input", "1V8_AON", False, "SPI2_M2"),
    ),
    "AP_W39_SPI2_MOSI_M2": (
        ("ap.core.U1", "W39", "SPI2_MOSI_M2", "output", "1V8_AON", False, "SPI2_M2"),
        ("power.pmic.U5", "15", "MOSI", "bidir", "1V8_AON", False, "SPI2_M2"),
    ),
    "AP_Y38_SPI2_MISO_M2": (
        ("ap.core.U1", "Y38", "SPI2_MISO_M2", "input", "1V8_AON", False, "SPI2_M2"),
        ("power.pmic.U5", "16", "MISO", "bidir", "1V8_AON", False, "SPI2_M2"),
    ),
    "AP_W40_SPI2_CS0_M2": (
        ("ap.core.U1", "W40", "SPI2_CS0_M2", "output", "1V8_AON", True, "SPI2_M2"),
        ("power.pmic.U5", "18", "CS", "input", "1V8_AON", True, "SPI2_M2"),
    ),
    "EC_PB0_AP_RST_REL_H": (
        ("ec.ctrl.U3", "26", "PB0_AP_RST_REL_H", "output", "1V8_AON", False, "GPIO_PP"),
        ("security.rst_gate.U18", "2", "B", "input", "1V8_AON", False, "GPIO_PP"),
    ),
    "EC_PB1_ROT_EC_OE": (
        ("ec.ctrl.U3", "27", "PB1_ROT_EC_OE", "output", "1V8_AON", False, "GPIO_PP"),
        ("security.rot_xlat.U11", "8", "OE", "input", "1V8_AON", False, "GPIO_PP"),
    ),
    "EC_PB2_ROT_AP_OE": (
        ("ec.ctrl.U3", "28", "PB2_ROT_AP_OE", "output", "1V8_AON", False, "GPIO_PP"),
        ("security.rot_ap_xlat.U20", "8", "OE", "input", "1V8_AON", False, "GPIO_PP"),
    ),
    "AP_M37_SPI0_CLK_M2": (
        ("ap.core.U1", "M37", "SPI0_CLK_M2", "output", "1V8_AON", False, "SPI0_M2"),
        ("security.rot_ap_xlat.U20", "2", "A1", "input", "1V8_AON", False, "SPI0_M2"),
    ),
    "AP_M38_SPI0_MOSI_M2": (
        ("ap.core.U1", "M38", "SPI0_MOSI_M2", "output", "1V8_AON", False, "SPI0_M2"),
        ("security.rot_ap_xlat.U20", "3", "A2", "input", "1V8_AON", False, "SPI0_M2"),
    ),
    "AP_G39_SPI0_MISO_M2": (
        ("ap.core.U1", "G39", "SPI0_MISO_M2", "input", "1V8_AON", False, "SPI0_M2"),
        ("security.rot_ap_xlat.U20", "5", "A4Y", "output", "1V8_AON", False, "SPI0_M2"),
    ),
    "AP_M39_SPI0_CS0_M2": (
        ("ap.core.U1", "M39", "SPI0_CS0_M2", "output", "1V8_AON", True, "SPI0_M2"),
        ("security.rot_ap_xlat.U20", "4", "A3", "input", "1V8_AON", True, "SPI0_M2"),
    ),
    "AP_XLAT_B1Y_SPI_SCK": (
        ("security.rot_ap_xlat.U20", "13", "B1Y", "output", "VDD_3V3_IO", False, None),
        ("security.rot.U2", "4", "SPI_SCK", "input", "VDD_3V3_IO", False, "SPI_3V3"),
    ),
    "AP_XLAT_B2Y_SPI_MOSI": (
        ("security.rot_ap_xlat.U20", "12", "B2Y", "output", "VDD_3V3_IO", False, None),
        ("security.rot.U2", "6", "SPI_SDI", "input", "VDD_3V3_IO", False, "SPI_3V3"),
    ),
    "AP_XLAT_B4_SPI_MISO": (
        ("security.rot_ap_xlat.U20", "10", "B4", "input", "VDD_3V3_IO", False, None),
        ("security.rot.U2", "5", "SPI_SDO", "output", "VDD_3V3_IO", False, "SPI_3V3"),
    ),
    "AP_XLAT_B3Y_SPI_CSN": (
        ("security.rot_ap_xlat.U20", "11", "B3Y", "output", "VDD_3V3_IO", True, None),
        ("security.rot.U2", "3", "SPI_CSN", "input", "VDD_3V3_IO", True, "SPI_3V3"),
    ),
}

EXPECTED_HARDWARE_CHAIN_PINS = (
    # Reset chain: U5 RESETB -> U18 A/B/Y -> U1 NPOR
    ("power.pmic.U5", "40", "RESETB", "open_drain", "1V8_AON", True),
    ("security.rst_gate.U18", "1", "A", "input", "1V8_AON", False),
    ("security.rst_gate.U18", "2", "B", "input", "1V8_AON", False),
    ("security.rst_gate.U18", "4", "Y", "output", "1V8_AON", False),
    ("ap.core.U1", "V42", "NPOR", "input", "1V8_AON", True),
    # Baseband USB2, power, control, & kill switch (U1 -> U10 -> U4, plus U9)
    ("ap.core.U1", "AV6", "USB20_HOST0_DM", "bidir", "1V8_AON", False),
    ("ap.core.U1", "AW6", "USB20_HOST0_DP", "bidir", "1V8_AON", False),
    ("radio.baseband.U4", "36", "USB_DM", "bidir", "VCC_3V3_BB", False),
    ("radio.baseband.U4", "38", "USB_DP", "bidir", "VCC_3V3_BB", False),
    ("radio.baseband.U4", "2", "VCC_3V3", "power_in", "VCC_3V3_BB", False),
    ("radio.baseband.U4", "39", "VCC_3V3_39", "power_in", "VCC_3V3_BB", False),
    ("radio.baseband.U4", "20", "W_DISABLE_N", "input", "VCC_3V3_BB", True),
    ("radio.baseband.U4", "22", "PERST_N", "input", "VCC_3V3_BB", True),
    ("radio.bb_usb_iso.U10", "6", "OE", "input", "1V8_AON", True),
    ("radio.bb_usb_iso.U10", "7", "D-", "bidir", "VDD_3V3_IO", False),
    ("radio.bb_usb_iso.U10", "8", "D+", "bidir", "VDD_3V3_IO", False),
    ("radio.bb_usb_iso.U10", "1", "1D+", "bidir", "VCC_3V3_BB", False),
    ("radio.bb_usb_iso.U10", "2", "1D-", "bidir", "VCC_3V3_BB", False),
    ("radio.bb_usb_iso.U10", "9", "S", "input", "1V8_AON", False),
    ("radio.bb_usb_iso.U10", "10", "VCC", "power_in", "VDD_3V3_IO", False),
    ("power.bb_buck.U9", "3", "VIN", "power_in", "VSYS_NVDC", False),
    ("power.bb_buck.U9", "2", "SW", "output", "VCC_3V3_BB", False),
    ("power.bb_buck.U9", "4", "EN", "input", "1V8_AON", False),
    # Load switches U13-U17
    *(
        pin_spec
        for hid in (
            "power.sw_wifi.U13",
            "power.sw_mic.U14",
            "power.sw_cam2v8.U15",
            "power.sw_cam1v2.U16",
            "power.sw_gnss.U17",
        )
        for pin_spec in (
            (hid, "1", "VIN", "power_in", "VIN_SW", False),
            (hid, "6", "VOUT", "power_out", "VIN_SW", False),
            (hid, "3", "ON", "input", "1V8_AON", False),
        )
    ),
    # Mic isolation
    ("audio.codec.U8", "30", "LIN1", "input", "VDD_3V3_IO", False),
    ("audio.codec.U8", "26", "MICBIAS", "output", "VDD_3V3_IO", False),
    ("audio.mic_iso_sig.U12", "5", "V+", "power_in", "VDD_3V3_IO", False),
    ("audio.mic_iso_sig.U12", "6", "IN", "input", "VDD_3V3_IO", False),
    ("audio.mic_iso_sig.U12", "1", "NO", "bidir", "VDD_3V3_IO", False),
    ("audio.mic_iso_sig.U12", "4", "COM", "bidir", "VDD_3V3_IO", False),
    ("audio.mic_iso_bias.U19", "5", "V+", "power_in", "VDD_3V3_IO", False),
    ("audio.mic_iso_bias.U19", "6", "IN", "input", "VDD_3V3_IO", False),
    ("audio.mic_iso_bias.U19", "1", "NO", "bidir", "VDD_3V3_IO", False),
    ("audio.mic_iso_bias.U19", "4", "COM", "bidir", "VDD_3V3_IO", False),
)

EXPECTED_USB_DIFF_PINS = (
    ("ap.core.U1", "AV6", "USB20_HOST0_DM", "bidir", "1V8_AON", False, "BB_USB2", "N"),
    ("ap.core.U1", "AW6", "USB20_HOST0_DP", "bidir", "1V8_AON", False, "BB_USB2", "P"),
    ("radio.bb_usb_iso.U10", "7", "D-", "bidir", "VDD_3V3_IO", False, "BB_USB2_HOST", "N"),
    ("radio.bb_usb_iso.U10", "8", "D+", "bidir", "VDD_3V3_IO", False, "BB_USB2_HOST", "P"),
    ("radio.bb_usb_iso.U10", "2", "1D-", "bidir", "VCC_3V3_BB", False, "BB_USB2_MODEM", "N"),
    ("radio.bb_usb_iso.U10", "1", "1D+", "bidir", "VCC_3V3_BB", False, "BB_USB2_MODEM", "P"),
    ("radio.baseband.U4", "36", "USB_DM", "bidir", "VCC_3V3_BB", False, "BB_USB2", "N"),
    ("radio.baseband.U4", "38", "USB_DP", "bidir", "VCC_3V3_BB", False, "BB_USB2", "P"),
)

# Multi-rail non-regulator IC power splits (sums to 100% per IC; U1 1V8_AON taken from truth rail)
MULTI_RAIL_IC_SPLITS = {
    "audio.codec.U8": {"VDD_3V3_IO": (0.80, 0.75), "1V8_AON": (0.20, 0.25)},
    "security.rot_xlat.U11": {"VDD_3V3_IO": (0.60, 0.60), "1V8_AON": (0.40, 0.40)},
    "security.rot_ap_xlat.U20": {"VDD_3V3_IO": (0.60, 0.60), "1V8_AON": (0.40, 0.40)},
}

EXPECTED_VERIFIERS = (
    "dfm-compliance-mcp",
    "ee-verify-mcp",
    "fw-hil-mcp",
    "rf-mcp",
    "sec-arch-mcp",
    "thermal-mec-mcp",
)

EXPECTED_BLOB_DISCLOSURES = frozenset(
    {
        ("warning", "BLOB_POLICY_VIOLATION", "RK3588S:rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin"),
        ("warning", "BLOB_POLICY_VIOLATION", "RK3588S:mali_csffw.bin"),
        ("warning", "BLOB_POLICY_VIOLATION", "EG25GGB-MINIPCIE:eg25g_mdm9207_modem_fw"),
    }
)

EXPECTED_WARNINGS = EXPECTED_BLOB_DISCLOSURES | frozenset(
    {("warning", "SINGLE_SOURCE_CRITICAL", mpn) for mpn in EXPECTED_PART_MPNS}
)

EPS = 1e-6
U1_CORE_SUSTAINED_FLOOR_MW = 1950.0
U1_CORE_BURST_FLOOR_MW = 4500.0
EXPECTED_AP_CORE_MAX_MA = {
    "VDD_LOGIC_0V75": 3200.0,
    "VDD_CPU_BIG_0V85": 4000.0,
}
SPECIAL_PIN_DOMAIN_MAX_V = {
    "GND": 0.0,
    "PMIC_VCCIO_1V8": 1.8 * 1.03,
    "FB_DIV": 0.5 * 1.05,
    "REGN_LDO": 5.0 * 1.05,
    "VBUS_USB_C": 20.0 * 1.05,
    "USB_CC": 5.5,
    "VBAT_PACK": 4.4,
}
U5_EFF_BURST = 0.82
U5_EFF_STEADY = 0.84
U5_MAX_LOSS_W = 2.0
U6_BATFET_RON_MAX_OHM = 0.019
U9_EFF_PWM = 0.88
LTE_BURST_FLOOR_MA = 1200.0
LTE_BURST_CAP_MA = 1200.0
LTE_BURST_CAP_MW = 3960.0
BB_STEADY_FLOOR_MA = 220.0
BB_HARDWARE_RATING_FLOOR_MA = 3500.0
EXPECTED_PART_PACKAGE_SPECS: dict[str, tuple[str, int | None]] = {
    "BQ25890RTWR": ("WQFN-24-EP(4x4)", 24),
    "EG25GGB-MINIPCIE": ("Module", None),
    "ES8316": ("QFN-32-EP(4x4)", 32),
    "FUSB302BMPX": ("WFQFN-14(2.5x2.5)", 14),
    "MIKROE-6559": ("Unspecified", None),
    "RK3588S": ("FCCSP-1253L(17x17)", 1253),
    "RK806S-5": ("QFN-68(7x7)", 68),
    "SN74LVC1G08DBVR": ("SOT-23-5", 5),
    "STM32U575RIT6": ("64-LQFP (10x10)", 64),
    "TPD4E05U06DQAR": ("USON-10(1x2.5)", 10),
    "TPS22918DBVR": ("SOT-23-6", 6),
    "TPS62A06DRLR": ("SOT-5X3-6", 6),
    "TS3USB221ARSER": ("UQFN-10(1.5x2)", 10),
    "TS5A3159ADBVR": ("SOT-23-6", 6),
    "TXU0304PWR": ("TSSOP-14", 14),
}

EXPECTED_TRUTH_THERMAL_LIMITS: dict[str, tuple[float, float | None]] = {
    "BQ25890RTWR": (125.0, 31.8),
    "EG25GGB-MINIPCIE": (85.0, None),
    "ES8316": (85.0, None),
    "FUSB302BMPX": (125.0, None),
    "MIKROE-6559": (85.0, None),
    "RK3588S": (105.0, 8.2),
    "RK806S-5": (125.0, 24.0),
    "SN74LVC1G08DBVR": (125.0, 357.1),
    "STM32U575RIT6": (105.0, 45.0),
    "TPS22918DBVR": (125.0, 183.2),
    "TPS62A06DRLR": (125.0, 137.5),
    "TS3USB221ARSER": (85.0, None),
    "TS5A3159ADBVR": (85.0, None),
    "TXU0304PWR": (125.0, None),
}

EXPECTED_RK3588_DECOUPLING_RULES = frozenset({("H27", 22.0, 2.0, "X5R")})
EXPECTED_RK3588_TRUTH_SEQ_EDGES = frozenset(
    {
        ("VDD_LOGIC_0V75", "VDD_CPU_BIG_0V85", 0.0, 50.0, "power_up"),
        ("VDD_LOGIC_0V75", "1V8_AON", 0.9, 50.0, "power_up"),
        ("1V8_AON", "VDD_3V3_IO", 0.9, 50.0, "power_up"),
    }
)

EXPECTED_SUPPLY_AND_SPECIAL_PINS = (
    ("BQ25890RTWR", "15", "SYS", "power_out", "VSYS_NVDC", False),
    ("BQ25890RTWR", "22", "REGN", "power_out", "REGN_LDO", False),
    ("ES8316", "22", "AVDD", "power_in", "VDD_3V3_IO", False),
    ("ES8316", "3", "DVDD", "power_in", "1V8_AON", False),
    ("ES8316", "4", "PVDD", "power_in", "1V8_AON", False),
    ("ES8316", "31", "CE", "input", "1V8_AON", False),
    ("FUSB302BMPX", "3", "VDD", "power_in", "VDD_3V3_IO", False),
    ("FUSB302BMPX", "2", "VBUS", "input", "VBUS_USB_C", False),
    ("FUSB302BMPX", "10", "CC1", "bidir", "USB_CC", False),
    ("FUSB302BMPX", "1", "CC2", "bidir", "USB_CC", False),
    ("MIKROE-6559", "7", "VDD_3V3", "power_in", "VDD_3V3_IO", False),
    ("MIKROE-6559", "8", "GND", "ground", "GND", False),
    ("RK3588S", "A1", "VSS_1", "ground", "GND", False),
    ("SN74LVC1G08DBVR", "5", "VCC", "power_in", "1V8_AON", False),
    ("SN74LVC1G08DBVR", "3", "GND", "ground", "GND", False),
    ("STM32U575RIT6", "64", "VDD", "power_in", "1V8_AON", False),
    ("STM32U575RIT6", "63", "VSS", "ground", "GND", False),
    ("TPS22918DBVR", "5", "QOD", "output", "VIN_SW", False),
    ("TPS22918DBVR", "2", "GND", "ground", "GND", False),
    ("TPS62A06DRLR", "5", "FB", "input", "FB_DIV", False),
    ("TPS62A06DRLR", "6", "PG", "open_drain", "1V8_AON", False),
    ("TPS62A06DRLR", "1", "GND", "ground", "GND", False),
    ("TS3USB221ARSER", "5", "GND", "ground", "GND", False),
    ("TS5A3159ADBVR", "3", "NC", "bidir", "VDD_3V3_IO", False),
    ("TS5A3159ADBVR", "2", "GND", "ground", "GND", False),
    ("TXU0304PWR", "1", "VCCA", "power_in", "1V8_AON", False),
    ("TXU0304PWR", "14", "VCCB", "power_in", "VDD_3V3_IO", False),
    ("TXU0304PWR", "7", "GND", "ground", "GND", False),
)

EXPECTED_PIN_STRAPPING_ROLES: dict[tuple[str, str, str], str] = {
    ("ES8316", "31", "CE"): "strapped_high_selects_i2c_0x11",
    ("RK806S-5", "18", "CS"): "floating_or_gnd_selects_spi_mode",
    ("SN74LVC1G08DBVR", "2", "B"): "external_10k_pulldown_fail_closed_low",
    ("STM32U575RIT6", "26", "PB0_AP_RST_REL_H"): "external_10k_pulldown_holds_ap_npor_low_until_rot_attestation",
    ("STM32U575RIT6", "27", "PB1_ROT_EC_OE"): "external_10k_pulldown_fail_closed_low_gates_u11_oe",
    ("STM32U575RIT6", "28", "PB2_ROT_AP_OE"): "external_10k_pulldown_fail_closed_low_gates_u20_oe",
    ("TPS62A06DRLR", "4", "EN"): "gated_by_kill_sw_cell",
    ("TS3USB221ARSER", "6", "OE"): "gated_by_kill_sw_cell",
    ("TS3USB221ARSER", "9", "S"): "pulled_low_selects_port1_1D",
    ("TS5A3159ADBVR", "6", "IN"): "driven_by_kill_sw_mic_3v3_pullup_gte_2v4_vih",
}

PIN_SWITCHING_INPUT_RAIL: dict[tuple[str, str], str] = {
    **{("RK806S-5", pid): "VSYS_NVDC" for pid in ("50", "51", "35", "36", "23", "29", "6", "68")},
    ("TPS62A06DRLR", "2"): "VSYS_NVDC",
}

PIN_SPECIFIC_MIN_ABS_MAX_V: dict[tuple[str, str], float] = {
    ("TPS62A06DRLR", "5"): 0.6 * 1.05,
    ("RK806S-5", "31"): 0.5 * 1.05,
    ("RK806S-5", "66"): 0.5 * 1.05,
    ("RK3588S", "AV6"): 3.3,
    ("RK3588S", "AW6"): 3.3,
}

VSYS_VBAT_CUTOFF_V = 3.55
VSYS_PATH_R_OHM = 0.034  # 19 mOhm max BATFET RON + 15 mOhm PCB


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS_DIR / name).read_text(encoding="utf-8"))


def _is_valid_sha256(sha: str) -> bool:
    return (
        len(sha) == 64
        and all(ch in "0123456789abcdef" for ch in sha)
        and not sha.endswith("0" * 32)
    )


def _load_json_object(path: Path, label: str, errors: list[str]) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
        obj = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        errors.append(f"{label}: invalid JSON ({exc})")
        return None
    if not isinstance(obj, dict):
        errors.append(f"{label}: expected JSON object")
        return None
    return obj


def _as_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        fval = float(val)
    except OverflowError:
        return None
    return fval if math.isfinite(fval) else None


def _rail_v_bounds(r_obj: dict[str, Any]) -> tuple[float, float] | None:
    v_nom = _as_float(r_obj.get("v_nom_v"))
    v_tol = _as_float(r_obj.get("v_tol_pct"))
    if v_nom is None or v_tol is None:
        return None
    tol_frac = v_tol / 100.0
    return v_nom * (1.0 - tol_frac), v_nom * (1.0 + tol_frac)


def _check_json_finite_numbers(
    obj: Any, label: str, errors: list[str], max_abs: float = 1e100, max_depth: int = 64
) -> bool:
    stack: list[tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            errors.append(f"{label}: JSON nesting depth exceeds {max_depth}")
            return False
        if isinstance(cur, bool) or cur is None or isinstance(cur, str):
            continue
        if isinstance(cur, (int, float)):
            fval = _as_float(cur)
            if fval is None or abs(fval) > max_abs:
                errors.append(f"{label}: numeric value out of finite range")
                return False
        elif isinstance(cur, list):
            for item in cur:
                stack.append((item, depth + 1))
        elif isinstance(cur, dict):
            for val in cur.values():
                stack.append((val, depth + 1))
    return True


def _check_unique(
    items: Any, key: str, label: str, errors: list[str]
) -> dict[str, dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    if not isinstance(items, list):
        errors.append(f"{label}: expected list")
        return seen
    for item in items:
        if not isinstance(item, dict):
            errors.append(f"{label}: expected object item")
            continue
        val = item.get(key)
        if not isinstance(val, str) or not val:
            errors.append(f"{label}: missing/invalid {key}")
            continue
        if val in seen:
            errors.append(f"{label}: duplicate {key} {val}")
        else:
            seen[val] = item
    return seen


def _boxes_overlap_3d(a: list[float], b: list[float]) -> bool:
    return (
        min(a[3], b[3]) > max(a[0], b[0])
        and min(a[4], b[4]) > max(a[1], b[1])
        and min(a[5], b[5]) > max(a[2], b[2])
    )


def _circle_intersects_box_xy(cx: float, cy: float, r: float, box: list[float]) -> bool:
    closest_x = max(box[0], min(cx, box[3]))
    closest_y = max(box[1], min(cy, box[4]))
    dx = cx - closest_x
    dy = cy - closest_y
    return (dx * dx + dy * dy) < (r * r) - EPS


def _contains_xyz(outer: list[float], inner: list[float]) -> bool:
    return (
        outer[0] <= inner[0] + EPS
        and inner[3] <= outer[3] + EPS
        and outer[1] <= inner[1] + EPS
        and inner[4] <= outer[4] + EPS
        and outer[2] <= inner[2] + EPS
        and inner[5] <= outer[5] + EPS
    )


def _check_layer_z(
    label: str,
    layer: str | None,
    box: list[float],
    pcb_thickness_mm: float,
    top_max_z_mm: float,
    bot_min_z_mm: float,
    errors: list[str],
) -> None:
    if layer == "top":
        if box[2] < -EPS or box[5] <= box[2] + EPS:
            errors.append(
                f"mechanical-contract.json: top {label} has invalid Z span {box[2:]} "
                "(expected z_min >= 0, z_max > z_min)"
            )
        elif box[5] > top_max_z_mm + EPS:
            errors.append(
                f"mechanical-contract.json: top {label} exceeds Z envelope "
                f"(z_max={box[5]} > {top_max_z_mm:.2f} mm)"
            )
    elif layer == "bottom":
        if box[5] > -pcb_thickness_mm + EPS or box[2] >= box[5] - EPS:
            errors.append(
                f"mechanical-contract.json: bottom {label} has invalid Z span {box[2:]} "
                f"(expected z_max <= {-pcb_thickness_mm:.2f}, z_min < z_max)"
            )
        elif box[2] < bot_min_z_mm - EPS:
            errors.append(
                f"mechanical-contract.json: bottom {label} exceeds Z envelope "
                f"(z_min={box[2]} < {bot_min_z_mm:.2f} mm)"
            )
    else:
        errors.append(f"mechanical-contract.json: {label} has unsupported layer {layer!r}")


def _check_inside_board_xy(
    label: str, box: list[float], min_x: float, min_y: float, max_x: float, max_y: float, errors: list[str]
) -> None:
    if box[3] <= box[0] + EPS or box[4] <= box[1] + EPS:
        errors.append(
            f"mechanical-contract.json: {label} has non-positive/inverted XY span {box[:2] + box[3:5]}"
        )
    if (
        box[0] < min_x - EPS
        or box[3] > max_x + EPS
        or box[1] < min_y - EPS
        or box[4] > max_y + EPS
    ):
        errors.append(
            f"mechanical-contract.json: {label} XY bounds {box[:2] + box[3:5]} "
            f"extend outside board_outline_mm [{min_x}, {min_y}, {max_x}, {max_y}]"
        )


def _safe_sort_key(tup: tuple[Any, ...]) -> tuple[str, ...]:
    return tuple("" if x is None else str(x) for x in tup)


def _require_positive_number(val: Any, label: str, errors: list[str]) -> float | None:
    fval = _as_float(val)
    if fval is None:
        errors.append(f"{label}: missing/non-finite/non-numeric value {val!r}")
        return None
    if fval <= 0.0:
        errors.append(f"{label}: expected finite positive value, got {val!r}")
        return None
    return fval


def _require_non_negative_number(val: Any, label: str, errors: list[str]) -> float | None:
    fval = _as_float(val)
    if fval is None:
        errors.append(f"{label}: missing/non-finite/non-numeric value {val!r}")
        return None
    if fval < 0.0:
        errors.append(f"{label}: expected finite non-negative value, got {val!r}")
        return None
    return fval


def _require_rail_current(
    rail_dict: dict[str, Any], field: str, label: str, errors: list[str]
) -> float | None:
    return _require_positive_number(rail_dict.get(field), f"{label}.{field}", errors)


def validate_bundle_dir(bundle_dir: Path) -> tuple[list[str], list[Path], list[Path]]:
    """Validate schemas, manifest + companion provenance, uniqueness, topology, rails, and mechanics."""
    errors: list[str] = []

    budget_path = bundle_dir / "phone-budget.json"
    mech_path = bundle_dir / "mechanical-contract.json"
    intent_path = bundle_dir / "electrical-intent.json"
    manifest_path = bundle_dir / "datasheet-manifest.json"
    part_paths = sorted((bundle_dir / "parts").glob("*.part-record.json"))
    truth_paths = sorted((bundle_dir / "truths").glob("*.component-truth.json"))

    budget_schema = load_schema("phone-budget.schema.json")
    mech_schema = load_schema("mechanical-contract.schema.json")
    intent_schema = load_schema("electrical-intent.schema.json")
    part_schema = load_schema("part-record.schema.json")
    truth_schema = load_schema("component-truth.schema.json")

    # Stage 1: Safe JSON parsing + Draft 2020-12 schema gate (never run unsafe semantic checks on malformed inputs)
    parse_failed = False
    schema_errors: list[str] = []

    budget = _load_json_object(budget_path, "phone-budget.json", errors)
    mech = _load_json_object(mech_path, "mechanical-contract.json", errors)
    intent = _load_json_object(intent_path, "electrical-intent.json", errors)
    if budget is None or mech is None or intent is None:
        parse_failed = True

    for label, obj, schema in (
        ("phone-budget.json", budget, budget_schema),
        ("mechanical-contract.json", mech, mech_schema),
        ("electrical-intent.json", intent, intent_schema),
    ):
        if obj is None:
            continue
        if not _check_json_finite_numbers(obj, label, errors):
            parse_failed = True
            continue
        for err in validate_schemas.validate_instance(obj, schema, schema):
            schema_errors.append(f"{label}: {err}")

    parsed_parts: list[tuple[Path, dict[str, Any]]] = []
    for p in part_paths:
        rec = _load_json_object(p, f"parts/{p.name}", errors)
        if rec is None:
            parse_failed = True
            continue
        if not _check_json_finite_numbers(rec, f"parts/{p.name}", errors):
            parse_failed = True
            continue
        parsed_parts.append((p, rec))
        for err in validate_schemas.validate_instance(rec, part_schema, part_schema):
            schema_errors.append(f"parts/{p.name}: {err}")

    parsed_truths: list[tuple[Path, dict[str, Any]]] = []
    for t in truth_paths:
        rec = _load_json_object(t, f"truths/{t.name}", errors)
        if rec is None:
            parse_failed = True
            continue
        if not _check_json_finite_numbers(rec, f"truths/{t.name}", errors):
            parse_failed = True
            continue
        parsed_truths.append((t, rec))
        t_schema_errs = validate_schemas.validate_instance(rec, truth_schema, truth_schema)
        for err in t_schema_errs:
            schema_errors.append(f"truths/{t.name}: {err}")

    # Independent PDF digest manifest (no JSON Schema; parsed & checked defensively)
    manifest_sha_by_mpn: dict[str, str] = {}
    if not manifest_path.is_file():
        errors.append("missing datasheet-manifest.json")
        parse_failed = True
    else:
        manifest = _load_json_object(manifest_path, "datasheet-manifest.json", errors)
        if manifest is None:
            parse_failed = True
        elif not _check_json_finite_numbers(manifest, "datasheet-manifest.json", errors):
            parse_failed = True
        else:
            docs = manifest.get("documents")
            if not isinstance(docs, list):
                errors.append("datasheet-manifest.json: documents must be a list")
                parse_failed = True
            else:
                for doc in docs:
                    if not isinstance(doc, dict):
                        errors.append("datasheet-manifest.json: document entry must be an object")
                        continue
                    mpn = doc.get("mpn")
                    doc_id = doc.get("document_id")
                    rev = doc.get("revision")
                    sha = doc.get("sha256")
                    if not isinstance(mpn, str) or not mpn:
                        errors.append("datasheet-manifest.json: document missing/invalid mpn")
                        continue
                    if mpn in manifest_sha_by_mpn:
                        errors.append(f"datasheet-manifest.json: duplicate MPN {mpn}")
                    doc_id_s = doc_id if isinstance(doc_id, str) else ""
                    rev_s = rev if isinstance(rev, str) else ""
                    sha_s = sha if isinstance(sha, str) else ""
                    if not _is_valid_sha256(sha_s):
                        errors.append(f"datasheet-manifest.json: invalid sha256 for {mpn}: {sha!r}")
                    manifest_sha_by_mpn[mpn] = sha_s

                    exp_doc = EXPECTED_MANIFEST_DOCS.get(mpn)
                    if exp_doc is not None and (doc_id_s, rev_s, sha_s) != exp_doc:
                        errors.append(
                            f"datasheet-manifest.json: {mpn} metadata mismatch: "
                            f"got={(doc_id_s, rev_s, sha_s)}, expected={exp_doc}"
                        )

                    companions = doc.get("companion_documents")
                    expected_comp = EXPECTED_COMPANION_DOCUMENTS.get(mpn)
                    if expected_comp is not None:
                        if not isinstance(companions, list) or not companions:
                            errors.append(
                                f"datasheet-manifest.json: {mpn} missing required companion_documents"
                            )
                        else:
                            comp_tuples: list[tuple[str, str, str]] = []
                            for comp in companions:
                                if not isinstance(comp, dict):
                                    errors.append(
                                        f"datasheet-manifest.json: {mpn} companion entry must be an object"
                                    )
                                    continue
                                c_id = comp.get("document_id") if isinstance(comp.get("document_id"), str) else ""
                                c_rev = comp.get("revision") if isinstance(comp.get("revision"), str) else ""
                                c_sha = comp.get("sha256") if isinstance(comp.get("sha256"), str) else ""
                                if not _is_valid_sha256(c_sha):
                                    errors.append(
                                        f"datasheet-manifest.json: {mpn} companion {c_id} invalid sha256 {comp.get('sha256')!r}"
                                    )
                                comp_tuples.append((c_id, c_rev, c_sha))
                            if len(comp_tuples) != len(set(comp_tuples)):
                                errors.append(f"datasheet-manifest.json: {mpn} duplicate companion_documents")
                            if frozenset(comp_tuples) != expected_comp:
                                errors.append(
                                    f"datasheet-manifest.json: {mpn} companion_documents mismatch: "
                                    f"got={sorted(comp_tuples)}, expected={sorted(expected_comp)}"
                                )
                    elif companions:
                        errors.append(f"datasheet-manifest.json: unexpected companion_documents for {mpn}")

                if frozenset(manifest_sha_by_mpn) != EXPECTED_TRUTH_MPNS:
                    missing = sorted(EXPECTED_TRUTH_MPNS - frozenset(manifest_sha_by_mpn))
                    extra = sorted(frozenset(manifest_sha_by_mpn) - EXPECTED_TRUTH_MPNS)
                    errors.append(f"datasheet-manifest.json MPN mismatch: missing={missing}, extra={extra}")

    if schema_errors:
        errors.extend(schema_errors)
    if parse_failed or schema_errors:
        return errors, part_paths, truth_paths

    assert budget is not None and mech is not None and intent is not None

    # Budget -> electrical-intent source_sha256 binding
    budget_sha = file_sha256(budget_path)
    if intent.get("source_sha256") != budget_sha:
        errors.append(
            f"electrical-intent.json: source_sha256 {intent.get('source_sha256')} != phone-budget.json {budget_sha}"
        )

    # Exact PartRecord MPN set (unique, no omissions, no extras)
    part_sha_by_mpn: dict[str, str] = {}
    part_by_mpn: dict[str, dict[str, Any]] = {}
    all_snapshot_shas: set[str] = set()
    for p, rec in parsed_parts:
        mpn = rec["mpn"]
        if mpn in part_sha_by_mpn:
            errors.append(f"parts/{p.name}: duplicate PartRecord MPN {mpn}")
        part_sha_by_mpn[mpn] = file_sha256(p)
        part_by_mpn[mpn] = rec
        snap = rec.get("provenance", {}).get("snapshot_sha256", "")
        if snap:
            all_snapshot_shas.add(snap)
        pkg_spec = EXPECTED_PART_PACKAGE_SPECS.get(mpn)
        if pkg_spec is not None:
            exp_pkg_name, exp_pc = pkg_spec
            pkg_obj = rec.get("package", {})
            got_pkg_name = pkg_obj.get("name") if isinstance(pkg_obj, dict) else None
            got_pc = pkg_obj.get("pin_count") if isinstance(pkg_obj, dict) else None
            if got_pkg_name != exp_pkg_name:
                errors.append(
                    f"parts/{p.name}: package.name {got_pkg_name!r} != expected {exp_pkg_name!r}"
                )
            if isinstance(got_pc, bool) or got_pc != exp_pc:
                errors.append(
                    f"parts/{p.name}: package.pin_count {got_pc!r} != expected {exp_pc!r}"
                )

    got_part_mpns = frozenset(part_sha_by_mpn)
    if got_part_mpns != EXPECTED_PART_MPNS:
        missing = sorted(EXPECTED_PART_MPNS - got_part_mpns)
        extra = sorted(got_part_mpns - EXPECTED_PART_MPNS)
        errors.append(f"PartRecord MPN set mismatch: missing={missing}, extra={extra}")

    # Exact ComponentTruth MPN set, roles, revisions, per-truth uniqueness, ball_coord, part_record_sha256, PDF provenance
    truth_sha_by_mpn: dict[str, str] = {}
    truth_by_mpn: dict[str, dict[str, Any]] = {}
    for t, rec in parsed_truths:
        for err in validate_schemas.check_component_truth_invariants(rec):
            errors.append(f"truths/{t.name}: {err}")
        mpn = rec["mpn"]
        if mpn in truth_sha_by_mpn:
            errors.append(f"truths/{t.name}: duplicate ComponentTruth MPN {mpn}")
        truth_sha_by_mpn[mpn] = file_sha256(t)
        truth_by_mpn[mpn] = rec

        exp_role = EXPECTED_TRUTH_ROLES.get(mpn)
        if exp_role is not None and rec.get("role") != exp_role:
            errors.append(f"truths/{t.name}: role {rec.get('role')!r} != expected {exp_role!r}")

        t_pins = rec.get("pins", [])
        for pin in t_pins:
            pid = pin.get("pin_id") if isinstance(pin, dict) else None
            if not isinstance(pid, str) or not pid or not pid.isascii() or len(pid) > 16:
                errors.append(
                    f"truths/{t.name}: pin_id {pid!r} must be non-empty ASCII (<= 16 chars)"
                )

        part_rec = part_by_mpn.get(mpn)
        if part_rec is not None:
            part_pkg_obj = part_rec.get("package", {})
            part_pkg_name = part_pkg_obj.get("name") if isinstance(part_pkg_obj, dict) else None
            exp_truth_pkg = (
                "mikroBUS Click (TROPIC01)"
                if (mpn == "MIKROE-6559" and part_pkg_name == "Unspecified")
                else part_pkg_name
            )
            if rec.get("package") != exp_truth_pkg:
                errors.append(
                    f"truths/{t.name}: package {rec.get('package')!r} != expected {exp_truth_pkg!r}"
                )
            part_pc = part_pkg_obj.get("pin_count") if isinstance(part_pkg_obj, dict) else None
            if isinstance(part_pc, int) and not isinstance(part_pc, bool) and part_pc > 0:
                if len(t_pins) > part_pc:
                    errors.append(
                        f"truths/{t.name}: {len(t_pins)} pins exceed PartRecord package.pin_count ({part_pc})"
                    )
                for pin in t_pins:
                    pid = pin.get("pin_id") if isinstance(pin, dict) else None
                    if (
                        isinstance(pid, str)
                        and pid
                        and pid.isascii()
                        and len(pid) <= 16
                        and pid.isdigit()
                    ):
                        pid_num = int(pid)
                        if str(pid_num) != pid or not (1 <= pid_num <= part_pc):
                            errors.append(
                                f"truths/{t.name}: pin_id {pid!r} outside PartRecord package.pin_count (1..{part_pc})"
                            )

        # Thermal limits locked across all 14 truths
        therm_spec = EXPECTED_TRUTH_THERMAL_LIMITS.get(mpn)
        if therm_spec is not None:
            exp_tj, exp_theta = therm_spec
            bounds = rec.get("body_bounds_mm", {})
            raw_tj = bounds.get("tj_max_degc") if isinstance(bounds, dict) else None
            got_tj = _as_float(raw_tj)
            if got_tj is None or abs(got_tj - exp_tj) > EPS:
                errors.append(
                    f"truths/{t.name}: body_bounds_mm.tj_max_degc ({raw_tj!r}) != expected {exp_tj}"
                )
            raw_theta = bounds.get("thermal_theta_ja_degc_per_w") if isinstance(bounds, dict) else None
            if exp_theta is None:
                if raw_theta is not None:
                    errors.append(
                        f"truths/{t.name}: body_bounds_mm.thermal_theta_ja_degc_per_w ({raw_theta!r}) != expected None"
                    )
            else:
                got_theta = _as_float(raw_theta)
                if got_theta is None or abs(got_theta - exp_theta) > EPS:
                    errors.append(
                        f"truths/{t.name}: body_bounds_mm.thermal_theta_ja_degc_per_w ({raw_theta!r}) != expected {exp_theta!r}"
                    )

        # Decoupling rules, truth sequencing edges, and unmitigated errata checks
        pin_ids_set = {p.get("pin_id") for p in t_pins if isinstance(p, dict) and isinstance(p.get("pin_id"), str)}
        dec_rules = rec.get("decoupling_rules", [])
        dec_tuples: list[tuple[Any, Any, Any, Any]] = []
        if isinstance(dec_rules, list):
            for dr in dec_rules:
                if not isinstance(dr, dict):
                    errors.append(f"truths/{t.name}: decoupling_rules entry must be object")
                    continue
                dr_pid = dr.get("pin_id")
                if dr_pid not in pin_ids_set:
                    errors.append(
                        f"truths/{t.name}: decoupling_rules references undefined pin_id {dr_pid!r}"
                    )
                min_cap = _require_positive_number(
                    dr.get("min_capacitance_uf"), f"truths/{t.name}: decoupling_rules.min_capacitance_uf", errors
                )
                max_dist = _require_positive_number(
                    dr.get("max_distance_mm"), f"truths/{t.name}: decoupling_rules.max_distance_mm", errors
                )
                dec_tuples.append((dr_pid, min_cap, max_dist, dr.get("dielectric")))
        if mpn == "RK3588S":
            if len(dec_tuples) != len(set(dec_tuples)) or frozenset(dec_tuples) != EXPECTED_RK3588_DECOUPLING_RULES:
                errors.append(
                    f"truths/{t.name}: decoupling_rules mismatch: "
                    f"got={sorted(dec_tuples, key=_safe_sort_key)}, expected={sorted(EXPECTED_RK3588_DECOUPLING_RULES)}"
                )

        seq_rules = rec.get("sequencing_edges", [])
        seq_rule_tuples: list[tuple[Any, Any, Any, Any, Any]] = []
        if isinstance(seq_rules, list):
            for se in seq_rules:
                if not isinstance(se, dict):
                    errors.append(f"truths/{t.name}: sequencing_edges entry must be object")
                    continue
                seq_rule_tuples.append(
                    (
                        se.get("before_rail"),
                        se.get("after_rail"),
                        _as_float(se.get("min_delay_ms")),
                        _as_float(se.get("max_delay_ms")),
                        se.get("direction"),
                    )
                )
        if mpn == "RK3588S":
            if (
                len(seq_rule_tuples) != len(set(seq_rule_tuples))
                or frozenset(seq_rule_tuples) != EXPECTED_RK3588_TRUTH_SEQ_EDGES
            ):
                errors.append(
                    f"truths/{t.name}: sequencing_edges mismatch: "
                    f"got={sorted(seq_rule_tuples, key=_safe_sort_key)}, expected={sorted(EXPECTED_RK3588_TRUTH_SEQ_EDGES)}"
                )

        errata_list = rec.get("errata", [])
        if isinstance(errata_list, list):
            for er in errata_list:
                if not isinstance(er, dict):
                    errors.append(f"truths/{t.name}: errata entry must be object")
                    continue
                sev = er.get("severity")
                mitigated = er.get("mitigated")
                mit = er.get("mitigation")
                if sev in ("critical", "major") and (
                    mitigated is not True or not isinstance(mit, str) or not mit.strip()
                ):
                    errors.append(
                        f"truths/{t.name}: ERRATA_UNMITIGATED {er.get('erratum_id', '?')} (severity={sev})"
                    )

        _check_unique(rec.get("pins", []), "pin_id", f"truths/{t.name} pins", errors)
        _check_unique(rec.get("pins", []), "name", f"truths/{t.name} pins", errors)
        pr_by_name = _check_unique(rec.get("power_rails", []), "name", f"truths/{t.name} power_rails", errors)
        exp_pr_names = EXPECTED_TRUTH_POWER_RAILS.get(mpn)
        if exp_pr_names is not None and frozenset(pr_by_name) != exp_pr_names:
            errors.append(
                f"truths/{t.name}: power_rails mismatch: "
                f"got={sorted(pr_by_name)}, expected={sorted(exp_pr_names)}"
            )
        for r_name, pr in pr_by_name.items():
            v_nom = _require_positive_number(pr.get("v_nom_v"), f"truths/{t.name} {r_name}.v_nom_v", errors)
            exp_v = EXPECTED_RAIL_NOMINAL_V.get(r_name)
            if exp_v is not None and (v_nom is None or abs(v_nom - exp_v) > EPS):
                errors.append(
                    f"truths/{t.name}: power_rail {r_name} v_nom_v ({pr.get('v_nom_v')}) != expected {exp_v}"
                )
            v_min = _require_non_negative_number(pr.get("v_min_v"), f"truths/{t.name} {r_name}.v_min_v", errors)
            v_max = _require_positive_number(pr.get("v_max_v"), f"truths/{t.name} {r_name}.v_max_v", errors)
            if v_min is not None and v_nom is not None and v_max is not None:
                if not (v_min <= v_nom + EPS and v_nom <= v_max + EPS):
                    errors.append(
                        f"truths/{t.name}: power_rail {r_name} voltage range invalid ({v_min} <= {v_nom} <= {v_max})"
                    )
            i_typ = _require_rail_current(pr, "i_typ_ma", f"truths/{t.name} {r_name}", errors)
            i_max = _require_rail_current(pr, "i_max_ma", f"truths/{t.name} {r_name}", errors)
            if i_typ is not None and i_max is not None and i_typ > i_max + EPS:
                errors.append(
                    f"truths/{t.name}: power_rail {r_name} i_typ_ma ({i_typ}) > i_max_ma ({i_max})"
                )

        seen_balls: set[str] = set()
        for pin in rec.get("pins", []):
            if "ball_coord" in pin or mpn in BGA_BALL_COORD_MPNS:
                bc = pin.get("ball_coord")
                pid = pin.get("pin_id")
                if not isinstance(bc, str) or not bc or bc != pid:
                    errors.append(
                        f"truths/{t.name}: pin {pid!r} ball_coord {bc!r} != pin_id"
                    )
                elif bc in seen_balls:
                    errors.append(f"truths/{t.name}: duplicate ball_coord {bc}")
                else:
                    seen_balls.add(bc)

        openness = rec.get("openness", {})
        if not isinstance(openness, dict):
            errors.append(f"truths/{t.name}: openness policy mismatch: openness must be an object")
            openness = {}
        if not isinstance(openness.get("nda_required"), bool) or not isinstance(openness.get("trm_public"), bool):
            errors.append(
                f"truths/{t.name}: openness policy mismatch: nda_required/trm_public must be booleans"
            )
        else:
            got_open = (openness.get("tier"), openness.get("nda_required"), openness.get("trm_public"))
            exp_open = EXPECTED_TRUTH_OPENNESS.get(mpn)
            if exp_open is not None and got_open != exp_open:
                errors.append(
                    f"truths/{t.name}: openness policy mismatch: got={got_open}, expected={exp_open}"
                )

        blobs_raw = openness.get("blobs", [])
        got_blobs = []
        blob_valid = True
        if not isinstance(blobs_raw, list):
            errors.append(f"truths/{t.name}: openness.blobs policy mismatch: blobs must be a list")
            blob_valid = False
        else:
            for b in blobs_raw:
                if not isinstance(b, dict):
                    errors.append(f"truths/{t.name}: openness.blobs policy mismatch: blob entry must be an object")
                    blob_valid = False
                    continue
                if (
                    not isinstance(b.get("dma_capable"), bool)
                    or not isinstance(b.get("redistributable"), bool)
                    or not isinstance(b.get("signed"), bool)
                    or not all(isinstance(b.get(k), str) for k in ("name", "severity", "execution_stage", "target_unit"))
                    or not (b.get("license_spdx") is None or isinstance(b.get("license_spdx"), str))
                ):
                    errors.append(
                        f"truths/{t.name}: openness.blobs policy mismatch: blob {b.get('name')!r} "
                        "has invalid field types"
                    )
                    blob_valid = False
                    continue
                got_blobs.append(
                    (
                        b.get("name"),
                        b.get("severity"),
                        b.get("execution_stage"),
                        b.get("dma_capable"),
                        b.get("redistributable"),
                        b.get("signed"),
                        b.get("target_unit"),
                        b.get("license_spdx"),
                    )
                )
        exp_blobs = EXPECTED_TRUTH_BLOBS.get(mpn, frozenset())
        if blob_valid and (len(got_blobs) != len(set(got_blobs)) or frozenset(got_blobs) != exp_blobs):
            errors.append(
                f"truths/{t.name}: openness.blobs policy mismatch: "
                f"got={sorted(got_blobs, key=_safe_sort_key)}, expected={sorted(exp_blobs, key=_safe_sort_key)}"
            )

        exp_rev = EXPECTED_TRUTH_REVISIONS.get(mpn)
        got_rev = rec.get("provenance", {}).get("revision")
        if exp_rev is not None and got_rev != exp_rev:
            errors.append(f"truths/{t.name}: revision {got_rev!r} != expected {exp_rev!r}")

        linked = rec.get("part_record_sha256")
        if linked is None:
            errors.append(f"truths/{t.name}: missing required part_record_sha256")
        elif linked != part_sha_by_mpn.get(mpn):
            errors.append(
                f"truths/{t.name}: part_record_sha256 {linked} != actual {part_sha_by_mpn.get(mpn)}"
            )

        ds_sha = rec.get("provenance", {}).get("datasheet_sha256", "")
        if ds_sha.endswith("0" * 32):
            errors.append(f"truths/{t.name}: zero-padded fake datasheet_sha256 {ds_sha}")
        if ds_sha and ds_sha in all_snapshot_shas:
            errors.append(
                f"truths/{t.name}: datasheet_sha256 matches a distributor snapshot_sha256 {ds_sha}"
            )
        if mpn in manifest_sha_by_mpn and ds_sha != manifest_sha_by_mpn[mpn]:
            errors.append(
                f"truths/{t.name}: datasheet_sha256 {ds_sha} != manifest {manifest_sha_by_mpn[mpn]}"
            )
        for pin in rec.get("pins", []):
            pprov = pin.get("provenance", {})
            pin_sha = pprov.get("source_sha256", "")
            table_ref = pprov.get("table_ref", "")
            via = pprov.get("cross_checked_via", [])
            if pin_sha != ds_sha:
                errors.append(
                    f"truths/{t.name}: pin {pin.get('name')} source_sha256 {pin_sha} != datasheet_sha256 {ds_sha}"
                )
            if pin_sha.endswith("0" * 32):
                errors.append(
                    f"truths/{t.name}: pin {pin.get('name')} has zero-padded source_sha256"
                )
            if "placeholder" in table_ref.lower():
                errors.append(
                    f"truths/{t.name}: pin {pin.get('name')} has placeholder table_ref: {table_ref!r}"
                )
            if "datasheet_pdf" not in via:
                errors.append(
                    f"truths/{t.name}: pin {pin.get('name')} missing 'datasheet_pdf' in cross_checked_via"
                )

    got_truth_mpns = frozenset(truth_sha_by_mpn)
    if got_truth_mpns != EXPECTED_TRUTH_MPNS:
        missing = sorted(EXPECTED_TRUTH_MPNS - got_truth_mpns)
        extra = sorted(got_truth_mpns - EXPECTED_TRUTH_MPNS)
        errors.append(f"ComponentTruth MPN set mismatch: missing={missing}, extra={extra}")

    # RK806S-5 explicit power_in, SW*, VOUT/FB, and separated VCCIO pin bindings
    rk806_truth = truth_by_mpn.get("RK806S-5")
    if rk806_truth is not None:
        rk_pins = rk806_truth.get("pins", [])
        for exp_pin_id, exp_name, exp_dir, exp_dom in EXPECTED_RK806_REQUIRED_PINS:
            matches = [
                p
                for p in rk_pins
                if p.get("pin_id") == exp_pin_id
                and p.get("name") == exp_name
                and p.get("direction") == exp_dir
                and p.get("power_domain") == exp_dom
                and p.get("active_low") is False
            ]
            if len(matches) != 1:
                errors.append(
                    f"truths/rk806s-5.component-truth.json: expected unique {exp_dir} pin "
                    f"{exp_pin_id} {exp_name} bound to {exp_dom}"
                )
        vccio_pins = [p for p in rk_pins if p.get("pin_id") == "20" or p.get("name") == "VCCIO"]
        if (
            len(vccio_pins) != 1
            or vccio_pins[0].get("pin_id") != "20"
            or vccio_pins[0].get("name") != "VCCIO"
            or vccio_pins[0].get("direction") != "power_out"
            or vccio_pins[0].get("power_domain") != "PMIC_VCCIO_1V8"
            or vccio_pins[0].get("active_low") is not False
        ):
            errors.append(
                "truths/rk806s-5.component-truth.json: VCCIO (pin 20) must be uniquely pinned as "
                "power_out on dedicated PMIC_VCCIO_1V8 (strictly separate from 1V8_AON)"
            )

    # RK3588S explicit core + 1V8_AON I/O power_in pins and 1V8_AON rail
    rk3588_truth = truth_by_mpn.get("RK3588S")
    if rk3588_truth is not None:
        rk3588_pins = rk3588_truth.get("pins", [])
        for exp_pin_id, exp_name, exp_dir, exp_dom in EXPECTED_RK3588_REQUIRED_PINS:
            matches = [
                p
                for p in rk3588_pins
                if p.get("pin_id") == exp_pin_id
                and p.get("ball_coord") == exp_pin_id
                and p.get("name") == exp_name
                and p.get("direction") == exp_dir
                and p.get("power_domain") == exp_dom
                and p.get("active_low") is False
            ]
            if len(matches) != 1:
                errors.append(
                    f"truths/rk3588s.component-truth.json: expected unique {exp_dir} pin "
                    f"{exp_pin_id} {exp_name} bound to {exp_dom}"
                )
        if not any(pr.get("name") == "1V8_AON" for pr in rk3588_truth.get("power_rails", [])):
            errors.append("truths/rk3588s.component-truth.json: missing required 1V8_AON power_rails entry")

    # phone-budget.json identity & physical Z envelope (used to constrain mechanical-contract.json)
    if budget.get("device_id") != "openphone-v1-phase4a-carrier" or budget.get("units") != "mm":
        errors.append(
            f"phone-budget.json: device_id/units mismatch: device_id={budget.get('device_id')!r}, units={budget.get('units')!r}"
        )

    env = budget.get("envelope", {})
    env_z_max = _as_float(env.get("z_max_mm")) or 24.0
    pcb_thickness_mm = _as_float(mech.get("pcb_thickness_mm")) or 1.6
    z_by_id = _check_unique(budget.get("z_stackup", []), "layer_id", "phone-budget.json z_stackup", errors)
    bottom_clearance_mm = (
        _as_float(z_by_id["bottom_standoffs_clearance"].get("nominal_mm"))
        if "bottom_standoffs_clearance" in z_by_id
        else None
    )
    top_soc_z = (
        _as_float(z_by_id["top_soc_heatsink_sockets"].get("nominal_mm"))
        if "top_soc_heatsink_sockets" in z_by_id
        else None
    )
    top_hdr_z = (
        _as_float(z_by_id["mikroe_click_and_headers"].get("nominal_mm"))
        if "mikroe_click_and_headers" in z_by_id
        else None
    )
    bottom_clr_eff = bottom_clearance_mm if bottom_clearance_mm is not None else 2.0
    top_max_z_mm = env_z_max - pcb_thickness_mm - bottom_clr_eff
    if top_soc_z is not None and top_hdr_z is not None:
        top_max_z_mm = min(top_max_z_mm, top_soc_z + top_hdr_z)
    bot_min_z_mm = -(pcb_thickness_mm + bottom_clr_eff)

    # Unique identifiers, exact board outline & no cutouts across mechanical-contract.json
    outline_obj = mech.get("board_outline_mm", {})
    cutouts = outline_obj.get("cutouts")
    if cutouts is not None and (not isinstance(cutouts, list) or len(cutouts) > 0):
        errors.append(
            "mechanical-contract.json: board_outline_mm.cutouts must be empty for solid Phase 4a carrier"
        )
    poly = outline_obj.get("outer_polygon", [])
    got_poly = tuple((float(pt[0]), float(pt[1])) for pt in poly if isinstance(pt, list) and len(pt) == 2)
    if got_poly != EXPECTED_BOARD_OUTLINE:
        errors.append(
            f"mechanical-contract.json: board_outline_mm.outer_polygon mismatch: "
            f"got={list(got_poly)}, expected={list(EXPECTED_BOARD_OUTLINE)}"
        )
    b_min_x = min((pt[0] for pt in poly), default=-75.0)
    b_max_x = max((pt[0] for pt in poly), default=75.0)
    b_min_y = min((pt[1] for pt in poly), default=-50.0)
    b_max_y = max((pt[1] for pt in poly), default=50.0)

    holes_by_id = _check_unique(
        mech.get("mounting_holes", []), "id", "mechanical-contract.json mounting_holes", errors
    )
    datums_by_id = _check_unique(
        mech.get("external_datums", []), "id", "mechanical-contract.json external_datums", errors
    )
    ant_by_id = _check_unique(
        mech.get("antenna_keepouts", []), "id", "mechanical-contract.json antenna_keepouts", errors
    )
    fpc_by_id = _check_unique(
        mech.get("fpc_routes", []), "id", "mechanical-contract.json fpc_routes", errors
    )
    cans_by_id = _check_unique(
        mech.get("emi_shield_cans", []), "id", "mechanical-contract.json emi_shield_cans", errors
    )

    if frozenset(holes_by_id) != EXPECTED_MOUNTING_HOLES:
        errors.append(
            f"mechanical-contract.json: mounting_holes mismatch: "
            f"got={sorted(holes_by_id)}, expected={sorted(EXPECTED_MOUNTING_HOLES)}"
        )
    for hid, h in holes_by_id.items():
        if (
            abs(float(h.get("drill_d_mm", 0.0)) - 3.2) > EPS
            or abs(float(h.get("keepout_d_mm", 0.0)) - 6.0) > EPS
            or h.get("plated") is not True
        ):
            errors.append(
                f"mechanical-contract.json: mounting hole {hid} must be plated M3 "
                f"(drill_d_mm=3.2, keepout_d_mm=6.0, plated=true)"
            )
    if frozenset(datums_by_id) != frozenset(EXPECTED_EXTERNAL_DATUMS):
        errors.append(
            f"mechanical-contract.json: external_datums mismatch: "
            f"got={sorted(datums_by_id)}, expected={sorted(EXPECTED_EXTERNAL_DATUMS)}"
        )
    valid_datums: list[tuple[str, str, float, float, float, float, float]] = []
    for did, (exp_kind, exp_axis) in EXPECTED_EXTERNAL_DATUMS.items():
        d_obj = datums_by_id.get(did)
        if d_obj is None:
            continue
        if d_obj.get("kind") != exp_kind or d_obj.get("axis") != exp_axis:
            errors.append(
                f"mechanical-contract.json: external_datum {did} "
                f"(kind={d_obj.get('kind')}, axis={d_obj.get('axis')}) != ({exp_kind}, {exp_axis})"
            )
        ctr = d_obj.get("center_mm")
        apt = d_obj.get("aperture_mm")
        tol = d_obj.get("tolerance_mm")
        ctr_nums = (
            [_as_float(v) for v in ctr] if isinstance(ctr, list) and len(ctr) == 3 else []
        )
        apt_nums = (
            [_as_float(v) for v in apt] if isinstance(apt, list) and len(apt) == 2 else []
        )
        tol_num = _as_float(tol)
        apt_ok = len(apt_nums) == 2 and all(v is not None and v > 0.0 for v in apt_nums)
        ctr_ok = (
            len(ctr_nums) == 3
            and all(v is not None for v in ctr_nums)
            and b_min_x - EPS <= ctr_nums[0] <= b_max_x + EPS  # type: ignore[operator]
            and b_min_y - EPS <= ctr_nums[1] <= b_max_y + EPS  # type: ignore[operator]
            and 0.0 < ctr_nums[2] <= top_max_z_mm + EPS  # type: ignore[operator]
        )
        if ctr_ok and apt_ok:
            cx_d, cy_d, cz_d = float(ctr_nums[0]), float(ctr_nums[1]), float(ctr_nums[2])  # type: ignore[arg-type]
            apt_w_d, apt_h_d = float(apt_nums[0]), float(apt_nums[1])  # type: ignore[arg-type]
            axis_d = d_obj.get("axis")
            if axis_d in {"-x", "+x"}:
                edge_x = b_min_x if axis_d == "-x" else b_max_x
                if (
                    abs(cx_d - edge_x) > EPS
                    or cy_d - apt_w_d / 2.0 < b_min_y - EPS
                    or cy_d + apt_w_d / 2.0 > b_max_y + EPS
                    or cz_d - apt_h_d / 2.0 < bot_min_z_mm - EPS
                    or cz_d + apt_h_d / 2.0 > top_max_z_mm + EPS
                ):
                    ctr_ok = False
            elif axis_d in {"-y", "+y"}:
                edge_y = b_min_y if axis_d == "-y" else b_max_y
                if (
                    abs(cy_d - edge_y) > EPS
                    or cx_d - apt_w_d / 2.0 < b_min_x - EPS
                    or cx_d + apt_w_d / 2.0 > b_max_x + EPS
                    or cz_d - apt_h_d / 2.0 < bot_min_z_mm - EPS
                    or cz_d + apt_h_d / 2.0 > top_max_z_mm + EPS
                ):
                    ctr_ok = False
            elif axis_d == "+z":
                if (
                    cx_d - apt_w_d / 2.0 < b_min_x - EPS
                    or cx_d + apt_w_d / 2.0 > b_max_x + EPS
                    or cy_d - apt_h_d / 2.0 < b_min_y - EPS
                    or cy_d + apt_h_d / 2.0 > b_max_y + EPS
                ):
                    ctr_ok = False
        tol_ok = tol_num is not None and 0.0 < tol_num <= 0.5 + EPS
        if not (ctr_ok and apt_ok and tol_ok):
            errors.append(
                f"mechanical-contract.json: external_datum {did} geometry/tolerance invalid: "
                f"center_mm={ctr!r}, aperture_mm={apt!r}, tolerance_mm={tol!r}"
            )
        elif ctr_ok and apt_ok:
            valid_datums.append(
                (
                    did,
                    str(d_obj.get("axis")),
                    float(ctr_nums[0]),  # type: ignore[arg-type]
                    float(ctr_nums[1]),  # type: ignore[arg-type]
                    float(ctr_nums[2]),  # type: ignore[arg-type]
                    float(apt_nums[0]),  # type: ignore[arg-type]
                    float(apt_nums[1]),  # type: ignore[arg-type]
                )
            )
    for i in range(len(valid_datums)):
        for j in range(i + 1, len(valid_datums)):
            id_a, ax_a, xa, ya, za, wa, ha = valid_datums[i]
            id_b, ax_b, xb, yb, zb, wb, hb = valid_datums[j]
            if ax_a != ax_b:
                continue
            if ax_a in {"-x", "+x"}:
                ov = (
                    min(ya + wa / 2.0, yb + wb / 2.0) > max(ya - wa / 2.0, yb - wb / 2.0) + EPS
                    and min(za + ha / 2.0, zb + hb / 2.0) > max(za - ha / 2.0, zb - hb / 2.0) + EPS
                )
            elif ax_a in {"-y", "+y"}:
                ov = (
                    min(xa + wa / 2.0, xb + wb / 2.0) > max(xa - wa / 2.0, xb - wb / 2.0) + EPS
                    and min(za + ha / 2.0, zb + hb / 2.0) > max(za - ha / 2.0, zb - hb / 2.0) + EPS
                )
            else:
                ov = (
                    min(xa + wa / 2.0, xb + wb / 2.0) > max(xa - wa / 2.0, xb - wb / 2.0) + EPS
                    and min(ya + ha / 2.0, yb + hb / 2.0) > max(ya - ha / 2.0, yb - hb / 2.0) + EPS
                )
            if ov:
                errors.append(
                    f"mechanical-contract.json: external_datums {id_a} and {id_b} overlap on face {ax_a}"
                )
    if frozenset(ant_by_id) != EXPECTED_ANTENNA_KEEPOUTS:
        errors.append(
            f"mechanical-contract.json: antenna_keepouts mismatch: "
            f"got={sorted(ant_by_id)}, expected={sorted(EXPECTED_ANTENNA_KEEPOUTS)}"
        )
    valid_ant_boxes: list[tuple[str, list[float]]] = []
    for aid, a_obj in ant_by_id.items():
        banned_raw = a_obj.get("banned_materials", [])
        if (
            not isinstance(banned_raw, list)
            or not all(isinstance(m, str) for m in banned_raw)
            or len(banned_raw) != len(set(banned_raw))
        ):
            errors.append(
                f"mechanical-contract.json: antenna_keepout {aid} has duplicate banned_materials"
            )
        else:
            banned = frozenset(banned_raw)
            if not EXPECTED_BANNED_MATERIALS.issubset(banned):
                errors.append(
                    f"mechanical-contract.json: antenna_keepout {aid} missing banned_materials "
                    f"{sorted(EXPECTED_BANNED_MATERIALS - banned)}"
                )
        abox = a_obj.get("bbox_mm")
        abox_nums = (
            [_as_float(v) for v in abox] if isinstance(abox, list) and len(abox) == 6 else []
        )
        abox_ok = (
            len(abox_nums) == 6
            and all(v is not None for v in abox_nums)
            and abox_nums[3] > abox_nums[0] + EPS  # type: ignore[operator]
            and abox_nums[4] > abox_nums[1] + EPS  # type: ignore[operator]
            and abox_nums[5] > abox_nums[2] + EPS  # type: ignore[operator]
        )
        if not abox_ok:
            errors.append(
                f"mechanical-contract.json: antenna_keepout {aid} has invalid bbox_mm {abox!r}"
            )
        else:
            box_f = [float(v) for v in abox_nums]  # type: ignore[arg-type]
            if box_f[2] < bot_min_z_mm - EPS or box_f[5] > top_max_z_mm + EPS:
                errors.append(
                    f"mechanical-contract.json: antenna_keepout {aid} exceeds Z envelope "
                    f"({box_f[2]}..{box_f[5]} mm vs {bot_min_z_mm:.2f}..{top_max_z_mm:.2f} mm)"
                )
            valid_ant_boxes.append((aid, box_f))

    for i in range(len(valid_ant_boxes)):
        for j in range(i + 1, len(valid_ant_boxes)):
            aid_a, box_a = valid_ant_boxes[i]
            aid_b, box_b = valid_ant_boxes[j]
            if _boxes_overlap_3d(box_a, box_b):
                errors.append(
                    f"mechanical-contract.json: antenna_keepouts {aid_a} and {aid_b} overlap in 3D"
                )

    valid_ant_map = dict(valid_ant_boxes)
    for aid, datum_id in EXPECTED_ANTENNA_KEEPOUT_DATUMS.items():
        box_f = valid_ant_map.get(aid)
        d_obj = datums_by_id.get(datum_id)
        if box_f is None or d_obj is None:
            continue
        ctr_raw = d_obj.get("center_mm")
        apt_raw = d_obj.get("aperture_mm")
        ctr_n = [_as_float(v) for v in ctr_raw] if isinstance(ctr_raw, list) and len(ctr_raw) == 3 else []
        apt_n = [_as_float(v) for v in apt_raw] if isinstance(apt_raw, list) and len(apt_raw) == 2 else []
        if len(ctr_n) != 3 or len(apt_n) != 2 or any(v is None for v in ctr_n + apt_n):
            continue
        dx, dy, dz = float(ctr_n[0]), float(ctr_n[1]), float(ctr_n[2])  # type: ignore[arg-type]
        apt_w, apt_h = float(apt_n[0]), float(apt_n[1])  # type: ignore[arg-type]
        aligned = (
            box_f[0] <= dx - apt_w / 2.0 + EPS
            and dx + apt_w / 2.0 <= box_f[3] + EPS
            and abs((box_f[0] + box_f[3]) / 2.0 - dx) <= 1.0 + EPS
            and dy <= box_f[1] <= dy + 2.0 + EPS
            and (box_f[4] - box_f[1]) >= 5.0 - EPS
            and box_f[2] <= dz - apt_h / 2.0 + EPS
            and dz + apt_h / 2.0 <= box_f[5] + EPS
        )
        if not aligned:
            errors.append(
                f"mechanical-contract.json: antenna_keepout {aid} misaligned with datum {datum_id}"
            )
    if frozenset(fpc_by_id) != frozenset(EXPECTED_FPC_ROUTES):
        errors.append(
            f"mechanical-contract.json: fpc_routes mismatch: "
            f"got={sorted(fpc_by_id)}, expected={sorted(EXPECTED_FPC_ROUTES)}"
        )
    got_steps = [
        (step.get("step"), step.get("part_id")) for step in mech.get("assembly_sequence", [])
    ]
    if len(got_steps) != len(set(got_steps)) or frozenset(got_steps) != EXPECTED_ASSEMBLY_STEPS:
        errors.append(
            f"mechanical-contract.json: assembly_sequence mismatch: "
            f"got={sorted(got_steps, key=_safe_sort_key)}, expected={sorted(EXPECTED_ASSEMBLY_STEPS)}"
        )
    for step in mech.get("assembly_sequence", []):
        if step.get("serviceable") is not True:
            errors.append(
                f"mechanical-contract.json: assembly step {step.get('step')} ({step.get('part_id')}) "
                f"must have serviceable=true"
            )
        axis = step.get("insertion_axis")
        if not isinstance(axis, str) or axis not in {"+z", "-z"}:
            errors.append(
                f"mechanical-contract.json: assembly step {step.get('step')} ({step.get('part_id')}) "
                f"invalid insertion_axis {axis!r}"
            )
        tool = step.get("tool")
        if not isinstance(tool, str) or not tool.strip():
            errors.append(
                f"mechanical-contract.json: assembly step {step.get('step')} ({step.get('part_id')}) "
                f"missing/invalid tool {tool!r}"
            )
        elif step.get("part_id") == "battery_pack_bench" and tool != "pull_tab_no_glue":
            errors.append(
                f"mechanical-contract.json: assembly step {step.get('step')} battery_pack_bench "
                f"must use tool='pull_tab_no_glue', got {tool!r}"
            )

    # phone-budget.json complete envelope, stackup, mass, BOM, battery, profiles, thermal, RF bands, security, & fab locks
    if (
        abs(float(env.get("x_max_mm", 0.0)) - 160.0) > EPS
        or abs(float(env.get("y_max_mm", 0.0)) - 110.0) > EPS
        or abs(float(env.get("z_max_mm", 0.0)) - 24.0) > EPS
        or abs(float(env.get("min_clearance_mm", 0.0)) - 0.25) > EPS
    ):
        errors.append(f"phone-budget.json: envelope mismatch for Phase 4a carrier: {env}")

    if frozenset(z_by_id) != frozenset(EXPECTED_Z_STACKUP):
        errors.append(
            f"phone-budget.json: z_stackup layers mismatch: "
            f"got={sorted(z_by_id)}, expected={sorted(EXPECTED_Z_STACKUP)}"
        )
    worst_z_mm = 0.0
    worst_z_valid = True
    for lid, (exp_nom, exp_tp, exp_tm) in EXPECTED_Z_STACKUP.items():
        layer = z_by_id.get(lid)
        if layer is None:
            worst_z_valid = False
            continue
        nom = _require_positive_number(layer.get("nominal_mm"), f"phone-budget.json: z_stackup {lid}.nominal_mm", errors)
        tp = _require_non_negative_number(layer.get("tol_plus_mm"), f"phone-budget.json: z_stackup {lid}.tol_plus_mm", errors)
        tm = _require_non_negative_number(layer.get("tol_minus_mm"), f"phone-budget.json: z_stackup {lid}.tol_minus_mm", errors)
        if nom is None or tp is None or tm is None:
            worst_z_valid = False
            continue
        worst_z_mm += nom + tp
        if tm >= nom - EPS:
            errors.append(
                f"phone-budget.json: z_stackup layer {lid} tol_minus_mm ({tm}) >= nominal_mm ({nom})"
            )
        if abs(nom - exp_nom) > EPS or abs(tp - exp_tp) > EPS or abs(tm - exp_tm) > EPS:
            errors.append(
                f"phone-budget.json: z_stackup layer {lid} dimensions {(nom, tp, tm)} "
                f"!= expected {(exp_nom, exp_tp, exp_tm)}"
            )
    if worst_z_valid and worst_z_mm > float(env.get("z_max_mm", 0.0)) + EPS:
        errors.append(
            f"phone-budget.json: z_stackup worst-case height ({worst_z_mm:.3f} mm) "
            f"exceeds envelope.z_max_mm ({env.get('z_max_mm')})"
        )
    pcb_layer = z_by_id.get("pcb_6l_fr4")
    pcb_nom = _as_float(pcb_layer.get("nominal_mm")) if pcb_layer is not None else None
    if pcb_layer is not None and (
        pcb_nom is None
        or abs(pcb_nom - 1.6) > EPS
        or abs(pcb_nom - pcb_thickness_mm) > EPS
    ):
        errors.append(
            f"phone-budget.json: z_stackup pcb_6l_fr4 nominal_mm ({pcb_layer.get('nominal_mm')}) "
            f"!= pcb_thickness_mm ({pcb_thickness_mm})"
        )

    mass = budget.get("mass_budget", {})
    mass_subs = _check_unique(mass.get("subsystems", []), "name", "phone-budget.json mass_budget.subsystems", errors)
    if frozenset(mass_subs) != frozenset(EXPECTED_MASS_SUBSYSTEMS):
        errors.append(
            f"phone-budget.json: mass_budget.subsystems mismatch: "
            f"got={sorted(mass_subs)}, expected={sorted(EXPECTED_MASS_SUBSYSTEMS)}"
        )
    mass_sum = 0.0
    for sname, exp_mass in EXPECTED_MASS_SUBSYSTEMS.items():
        s_obj = mass_subs.get(sname)
        if s_obj is None:
            continue
        mval = _require_positive_number(
            s_obj.get("mass_g"), f"phone-budget.json: mass_budget subsystem {sname}.mass_g", errors
        )
        if mval is None:
            continue
        mass_sum += mval
        if abs(mval - exp_mass) > EPS:
            errors.append(
                f"phone-budget.json: mass_budget subsystem {sname} mass_g ({mval}) != expected {exp_mass}"
            )
    if abs(float(mass.get("max_g", 0.0)) - 320.0) > EPS or mass_sum > 320.0 + EPS:
        errors.append(f"phone-budget.json: mass_budget mismatch (max_g={mass.get('max_g')}, sum={mass_sum:.1f})")

    bom = budget.get("bom_budget", {})
    if (
        abs(float(bom.get("target_unit_usd", 0.0)) - 260.0) > EPS
        or abs(float(bom.get("max_unit_usd", 0.0)) - 380.0) > EPS
        or bom.get("volume_tier") != 5
        or bom.get("includes_pcba") is not True
    ):
        errors.append(f"phone-budget.json: bom_budget mismatch: {bom}")

    batt = budget.get("battery", {})
    if (
        batt.get("chemistry") != "li_po"
        or abs(float(batt.get("min_capacity_mah", 0.0)) - 4500.0) > EPS
        or abs(float(batt.get("nominal_v", 0.0)) - 3.85) > EPS
        or abs(float(batt.get("max_charge_v", 0.0)) - 4.4) > EPS
        or batt.get("replaceable") is not True
        or abs(float(batt.get("max_charge_a", 0.0)) - 2.5) > EPS
    ):
        errors.append(f"phone-budget.json: battery mismatch: {batt}")

    prof_by_state = _check_unique(budget.get("power_profiles", []), "state", "phone-budget.json power_profiles", errors)
    if frozenset(prof_by_state) != frozenset(EXPECTED_POWER_PROFILES):
        errors.append(
            f"phone-budget.json: power_profiles mismatch: "
            f"got={sorted(prof_by_state)}, expected={sorted(EXPECTED_POWER_PROFILES)}"
        )
    for state, (exp_avg, exp_peak, exp_hrs) in EXPECTED_POWER_PROFILES.items():
        p_obj = prof_by_state.get(state)
        if p_obj is None:
            continue
        avg = _require_positive_number(
            p_obj.get("avg_power_mw"), f"phone-budget.json: power_profile {state}.avg_power_mw", errors
        )
        peak = _require_positive_number(
            p_obj.get("peak_power_mw"), f"phone-budget.json: power_profile {state}.peak_power_mw", errors
        )
        hrs = _require_positive_number(
            p_obj.get("min_runtime_hours"), f"phone-budget.json: power_profile {state}.min_runtime_hours", errors
        )
        if avg is not None and peak is not None and peak + EPS < avg:
            errors.append(
                f"phone-budget.json: power_profile {state} peak_power_mw ({peak}) < avg_power_mw ({avg})"
            )
        if (
            avg is not None
            and peak is not None
            and hrs is not None
            and (abs(avg - exp_avg) > EPS or abs(peak - exp_peak) > EPS or abs(hrs - exp_hrs) > EPS)
        ):
            errors.append(
                f"phone-budget.json: power_profile {state} {(avg, peak, hrs)} "
                f"!= expected {(exp_avg, exp_peak, exp_hrs)}"
            )

    th = budget.get("thermal_limits", {})
    if (
        abs(float(th.get("ambient_ref_degc", 0.0)) - 25.0) > EPS
        or abs(float(th.get("skin_max_degc", 0.0)) - 43.0) > EPS
        or abs(float(th.get("batt_charge_max_degc", 0.0)) - 45.0) > EPS
        or abs(float(th.get("junction_sustained_max_degc", 0.0)) - 90.0) > EPS
        or abs(float(th.get("junction_burst_max_degc", 0.0)) - 105.0) > EPS
    ):
        errors.append(f"phone-budget.json: thermal_limits mismatch: {th}")

    rf_bands_by_id = _check_unique(budget.get("rf_bands", []), "band_id", "phone-budget.json rf_bands", errors)
    if frozenset(rf_bands_by_id) != frozenset(EXPECTED_RF_BANDS):
        errors.append(
            f"phone-budget.json: rf_bands mismatch: "
            f"got={sorted(rf_bands_by_id)}, expected={sorted(EXPECTED_RF_BANDS)}"
        )
    for bid, exp_spec in EXPECTED_RF_BANDS.items():
        b_obj = rf_bands_by_id.get(bid)
        if b_obj is None:
            continue
        got_spec = (
            float(b_obj.get("freq_low_mhz", 0.0)),
            float(b_obj.get("freq_high_mhz", 0.0)),
            float(b_obj.get("s11_max_db", 0.0)),
            float(b_obj.get("min_efficiency_db", 0.0)),
            float(b_obj.get("min_isolation_db", 0.0)),
            float(b_obj.get("sar_max_w_per_kg", 0.0)),
            b_obj.get("sar_averaging"),
        )
        if got_spec != exp_spec:
            errors.append(f"phone-budget.json: rf_band {bid} spec {got_spec} != expected {exp_spec}")

    fab = budget.get("fab_profile", {})
    if (
        fab.get("vendor_class") != "standard_4l_6l"
        or fab.get("layer_count") != 6
        or fab.get("stackup_type") != "through_hole"
        or abs(float(fab.get("board_thickness_mm", 0.0)) - 1.6) > EPS
        or abs(float(fab.get("min_trace_mm", 0.0)) - 0.1) > EPS
        or abs(float(fab.get("min_space_mm", 0.0)) - 0.1) > EPS
        or abs(float(fab.get("min_microvia_drill_mm", 0.0)) - 0.2) > EPS
        or abs(float(fab.get("min_annular_ring_mm", 0.0)) - 0.125) > EPS
        or fab.get("vippo_allowed") is not False
    ):
        errors.append(
            f"phone-budget.json: fab_profile mismatch for 6L non-HDI Phase 4a carrier: {fab}"
        )

    sec_pol = budget.get("security_policy", {})
    if (
        sec_pol.get("require_baseband_isolation") is not True
        or sec_pol.get("require_discrete_open_rot") is not True
        or sec_pol.get("require_production_debug_lock") is not False
    ):
        errors.append(
            f"phone-budget.json: security_policy mismatch for Phase 4a bring-up carrier: {sec_pol}"
        )
    if sec_pol.get("max_openness_tier") != EXPECTED_MAX_OPENNESS_TIER:
        errors.append(
            f"phone-budget.json: security_policy.max_openness_tier mismatch: "
            f"got={sec_pol.get('max_openness_tier')}, expected={EXPECTED_MAX_OPENNESS_TIER}"
        )
    req_sw = sec_pol.get("required_kill_switches", [])
    if len(req_sw) != len(set(req_sw)) or frozenset(req_sw) != EXPECTED_REQUIRED_KILL_SWITCHES:
        errors.append(
            f"phone-budget.json: security_policy.required_kill_switches mismatch: "
            f"got={req_sw}, expected={sorted(EXPECTED_REQUIRED_KILL_SWITCHES)}"
        )
    leak_ua = sec_pol.get("max_killswitch_leak_ua")
    if isinstance(leak_ua, bool) or not isinstance(leak_ua, (int, float)) or leak_ua <= 0.0 or leak_ua > 50.0 + EPS:
        errors.append(
            f"phone-budget.json: security_policy.max_killswitch_leak_ua ({leak_ua!r}) exceeds approved 50.0 uA limit"
        )
    exc_list = sec_pol.get("allowed_blob_exceptions", [])
    got_exc = [
        (
            e.get("role"),
            e.get("blob_name_pattern"),
            e.get("max_severity"),
            e.get("allow_non_redistributable_eula"),
            e.get("adr_ref"),
        )
        for e in exc_list
    ]
    if len(got_exc) != len(set(got_exc)) or frozenset(got_exc) != EXPECTED_BLOB_EXCEPTIONS:
        errors.append(
            f"phone-budget.json: security_policy.allowed_blob_exceptions mismatch: "
            f"got={sorted(got_exc, key=_safe_sort_key)}, expected={sorted(EXPECTED_BLOB_EXCEPTIONS, key=_safe_sort_key)}"
        )

    # Unique identifiers across electrical-intent.json
    instances = intent.get("instances", [])
    inst_by_hid = _check_unique(instances, "hierarchical_id", "electrical-intent.json instances", errors)
    inst_by_refdes = _check_unique(instances, "refdes", "electrical-intent.json instances", errors)
    _check_unique(instances, "uuid", "electrical-intent.json instances", errors)
    trust_domains_by_id = _check_unique(
        intent.get("trust_domains", []), "domain_id", "electrical-intent.json trust_domains", errors
    )
    bus_links_by_id = _check_unique(
        intent.get("bus_links", []), "link_id", "electrical-intent.json bus_links", errors
    )
    rf_chains_by_id = _check_unique(
        intent.get("rf_chains", []), "chain_id", "electrical-intent.json rf_chains", errors
    )
    _check_unique(intent.get("pinmux_assignments", []), "pad_id", "electrical-intent.json pinmux_assignments", errors)
    clk_by_id = _check_unique(
        intent.get("clock_harmonics_mhz", []), "source_id", "electrical-intent.json clock_harmonics_mhz", errors
    )

    # Validate fpc_routes endpoints & bend radius once inst_by_hid is built
    for fid, (exp_from, exp_to) in EXPECTED_FPC_ROUTES.items():
        f_obj = fpc_by_id.get(fid)
        if f_obj is None:
            continue
        got_from = f_obj.get("from_ref")
        got_to = f_obj.get("to_ref")
        if got_from != exp_from or got_to != exp_to:
            errors.append(
                f"mechanical-contract.json: fpc_route {fid} endpoints "
                f"({got_from} -> {got_to}) != expected ({exp_from} -> {exp_to})"
            )
        if got_from not in inst_by_hid:
            errors.append(
                f"mechanical-contract.json: fpc_route {fid} from_ref {got_from} does not exist in instances[]"
            )
        if got_to in EXTERNAL_FPC_ENDPOINTS:
            if got_to in inst_by_hid:
                errors.append(
                    f"mechanical-contract.json: fpc_route {fid} to_ref {got_to} is classified external but present in instances[]"
                )
        elif got_to not in inst_by_hid:
            errors.append(
                f"mechanical-contract.json: fpc_route {fid} to_ref {got_to} does not exist in instances[]"
            )
        min_r = _require_positive_number(
            f_obj.get("min_bend_radius_mm"),
            f"mechanical-contract.json: fpc_route {fid}.min_bend_radius_mm",
            errors,
        )
        act_r = _require_positive_number(
            f_obj.get("actual_min_radius_mm"),
            f"mechanical-contract.json: fpc_route {fid}.actual_min_radius_mm",
            errors,
        )
        if min_r is not None and act_r is not None and act_r + EPS < min_r:
            errors.append(
                f"mechanical-contract.json: fpc_route {fid} actual_min_radius_mm < min_bend_radius_mm"
            )

    # Exact trust_domains, bus_links, rot_boot_chain, battery_protection, rf_chains, clock_harmonics_mhz
    got_domains = frozenset(
        (d.get("domain_id"), d.get("class"), d.get("untrusted"))
        for d in intent.get("trust_domains", [])
    )
    if got_domains != EXPECTED_TRUST_DOMAINS:
        errors.append(
            f"electrical-intent.json: trust_domains mismatch: "
            f"got={sorted(got_domains, key=_safe_sort_key)}, expected={sorted(EXPECTED_TRUST_DOMAINS, key=_safe_sort_key)}"
        )

    got_links = [
        (
            lk.get("link_id"),
            lk.get("from_domain"),
            lk.get("to_domain"),
            lk.get("bus_type"),
            lk.get("dma_capable"),
            lk.get("iommu_gated"),
            lk.get("layer_class"),
            lk.get("shared_bus_address"),
        )
        for lk in intent.get("bus_links", [])
    ]
    if len(got_links) != len(set(got_links)) or frozenset(got_links) != EXPECTED_BUS_LINKS:
        errors.append(
            f"electrical-intent.json: bus_links mismatch: "
            f"missing={sorted(EXPECTED_BUS_LINKS - frozenset(got_links), key=_safe_sort_key)}, "
            f"extra={sorted(frozenset(got_links) - EXPECTED_BUS_LINKS, key=_safe_sort_key)}"
        )
    for lk_id, lk in bus_links_by_id.items():
        for end_k in ("from_domain", "to_domain"):
            dom = lk.get(end_k)
            if dom not in trust_domains_by_id:
                errors.append(
                    f"electrical-intent.json: bus_link {lk_id} {end_k} {dom!r} missing from trust_domains[]"
                )

    rot_bc = intent.get("rot_boot_chain", {})
    if (
        rot_bc.get("rot_ref") != "security.rot.U2"
        or rot_bc.get("ap_ref") != "ap.core.U1"
        or rot_bc.get("measured_boot") is not True
        or rot_bc.get("anti_rollback_counters") is not True
        or rot_bc.get("debug_fuse_locked") is not False
        or rot_bc.get("boot_flash_layer") != "buried_shielded"
    ):
        errors.append(
            f"electrical-intent.json: rot_boot_chain mismatch for Phase 4a bring-up carrier: {rot_bc}"
        )

    batt_prot = intent.get("battery_protection", {})
    for flag in ("ovp", "uvp", "ocp", "ntc_jeita", "secondary_protector", "usb_pd_ovp_clamp"):
        if batt_prot.get(flag) is not True:
            errors.append(
                f"electrical-intent.json: battery_protection.{flag} must be true (got {batt_prot.get(flag)!r})"
            )

    got_rf = []
    for ch in intent.get("rf_chains", []):
        bands_raw = ch.get("bands", [])
        if (
            not isinstance(bands_raw, list)
            or not all(isinstance(b, str) for b in bands_raw)
            or len(bands_raw) != len(set(bands_raw))
        ):
            errors.append(
                f"electrical-intent.json: rf_chain {ch.get('chain_id')} has duplicate bands {bands_raw}"
            )
            continue
        got_rf.append(
            (
                ch.get("chain_id"),
                ch.get("antenna_id"),
                ch.get("radio_ref"),
                float(ch.get("z0_ohm", 0.0)),
                ch.get("matching_topology"),
                frozenset(bands_raw),
            )
        )
    if len(got_rf) != len(set(got_rf)) or frozenset(got_rf) != EXPECTED_RF_CHAINS:
        errors.append(
            f"electrical-intent.json: rf_chains mismatch: "
            f"got={sorted(str(x) for x in got_rf)}, expected={sorted(str(x) for x in EXPECTED_RF_CHAINS)}"
        )
    for ch_id, ch in rf_chains_by_id.items():
        ant_id = ch.get("antenna_id")
        rad_ref = ch.get("radio_ref")
        if ant_id not in datums_by_id:
            errors.append(
                f"electrical-intent.json: rf_chain {ch_id} antenna_id {ant_id!r} missing from external_datums[]"
            )
        if rad_ref not in inst_by_hid:
            errors.append(
                f"electrical-intent.json: rf_chain {ch_id} radio_ref {rad_ref!r} does not exist in instances[]"
            )
        for band_id in ch.get("bands", []):
            if not isinstance(band_id, str) or band_id not in rf_bands_by_id:
                errors.append(
                    f"electrical-intent.json: rf_chain {ch_id} band {band_id!r} missing from phone-budget.json rf_bands[]"
                )

    got_clk = [
        (c.get("source_id"), float(c.get("fundamental_mhz", 0.0)), c.get("max_order"))
        for c in clk_by_id.values()
    ]
    if len(got_clk) != len(intent.get("clock_harmonics_mhz", [])) or frozenset(got_clk) != EXPECTED_CLOCK_HARMONICS:
        errors.append(
            f"electrical-intent.json: clock_harmonics_mhz mismatch: "
            f"got={sorted(got_clk, key=_safe_sort_key)}, expected={sorted(EXPECTED_CLOCK_HARMONICS, key=_safe_sort_key)}"
        )

    # Exact instance topology, locked original UUIDs, & truth_sha256 links
    inst_tuples: list[tuple[str, str, str, Any]] = []
    for inst in instances:
        hid = inst["hierarchical_id"]
        refdes = inst["refdes"]
        mpn = inst["mpn"]
        tdom = inst.get("trust_domain")
        if not isinstance(tdom, str):
            errors.append(
                f"electrical-intent.json: instance {hid} trust_domain must be a string, got {tdom!r}"
            )
            tdom = ""
        inst_tuples.append((hid, refdes, mpn, tdom))
        if tdom not in trust_domains_by_id:
            errors.append(
                f"electrical-intent.json: instance {hid} trust_domain {tdom!r} missing from trust_domains[]"
            )
        if hid in LOCKED_ORIGINAL_UUIDS and inst.get("uuid") != LOCKED_ORIGINAL_UUIDS[hid]:
            errors.append(
                f"electrical-intent.json: instance {hid} uuid {inst.get('uuid')} != locked original "
                f"{LOCKED_ORIGINAL_UUIDS[hid]}"
            )
        linked_t = inst.get("truth_sha256")
        if mpn in EXPECTED_TRUTH_MPNS:
            if linked_t is None:
                errors.append(
                    f"electrical-intent.json: instance {refdes} ({mpn}) missing required truth_sha256"
                )
            elif linked_t != truth_sha_by_mpn.get(mpn):
                errors.append(
                    f"electrical-intent.json: instance {refdes} ({mpn}) truth_sha256 {linked_t} != actual {truth_sha_by_mpn.get(mpn)}"
                )
        elif linked_t is not None:
            errors.append(
                f"electrical-intent.json: instance {refdes} ({mpn}) has unexpected truth_sha256"
            )

    if len(inst_tuples) != len(set(inst_tuples)):
        errors.append("electrical-intent.json: duplicate instance entries detected")
    got_instances = frozenset(inst_tuples)
    if got_instances != EXPECTED_INSTANCES:
        missing = sorted(EXPECTED_INSTANCES - got_instances)
        extra = sorted(got_instances - EXPECTED_INSTANCES)
        errors.append(f"electrical-intent.json instance mismatch: missing={missing}, extra={extra}")

    # Mechanical keepout set, 3-field shape, board bounds, layer/Z, unconditional 3D overlap, holes, shields
    keepouts = mech.get("keepouts_3d", [])
    k3_by_ref: dict[str, dict[str, Any]] = {}
    for k3 in keepouts:
        if set(k3.keys()) != {"refdes", "bbox_mm", "layer"}:
            errors.append(
                f"mechanical-contract.json: keepouts_3d {k3.get('refdes')} must have exact 3-field shape"
            )
        refdes = k3["refdes"]
        if refdes in k3_by_ref:
            errors.append(f"mechanical-contract.json: duplicate keepout refdes {refdes}")
        k3_by_ref[refdes] = k3
        box = k3["bbox_mm"]
        _check_layer_z(
            f"keepout {refdes}",
            k3.get("layer"),
            box,
            pcb_thickness_mm,
            top_max_z_mm,
            bot_min_z_mm,
            errors,
        )
        _check_inside_board_xy(f"keepout {refdes}", box, b_min_x, b_min_y, b_max_x, b_max_y, errors)
        dx, dy, dz = box[3] - box[0], box[4] - box[1], box[5] - box[2]
        inst = inst_by_refdes.get(refdes)
        if inst and inst["mpn"] in truth_by_mpn:
            bounds = truth_by_mpn[inst["mpn"]]["body_bounds_mm"]
            if dx + EPS < bounds["courtyard_x_mm"] or dy + EPS < bounds["courtyard_y_mm"]:
                errors.append(
                    f"mechanical-contract.json: keepout {refdes} ({dx:.2f}x{dy:.2f} mm) smaller than "
                    f"{inst['mpn']} courtyard ({bounds['courtyard_x_mm']:.2f}x{bounds['courtyard_y_mm']:.2f} mm)"
                )
            if dz + EPS < bounds["max_height_mm"]:
                errors.append(
                    f"mechanical-contract.json: keepout {refdes} height ({dz:.2f} mm) smaller than "
                    f"{inst['mpn']} max_height_mm ({bounds['max_height_mm']:.2f} mm)"
                )

    got_keepouts = frozenset(k3_by_ref)
    if got_keepouts != EXPECTED_KEEPOUTS:
        missing = sorted(EXPECTED_KEEPOUTS - got_keepouts)
        extra = sorted(got_keepouts - EXPECTED_KEEPOUTS)
        errors.append(f"mechanical-contract.json keepout set mismatch: missing={missing}, extra={extra}")

    for i in range(len(keepouts)):
        for j in range(i + 1, len(keepouts)):
            a, b = keepouts[i], keepouts[j]
            if _boxes_overlap_3d(a["bbox_mm"], b["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: keepouts {a['refdes']} and {b['refdes']} overlap in 3D"
                )

    usbc_datum = datums_by_id.get("port_usb_c")
    j1_k3 = k3_by_ref.get("J1")
    if usbc_datum is not None and j1_k3 is not None:
        u_ctr = usbc_datum.get("center_mm")
        u_apt = usbc_datum.get("aperture_mm")
        u_ctr_n = [_as_float(v) for v in u_ctr] if isinstance(u_ctr, list) and len(u_ctr) == 3 else []
        u_apt_n = [_as_float(v) for v in u_apt] if isinstance(u_apt, list) and len(u_apt) == 2 else []
        if len(u_ctr_n) == 3 and len(u_apt_n) == 2 and all(v is not None for v in u_ctr_n + u_apt_n):
            ux, uy, uz = float(u_ctr_n[0]), float(u_ctr_n[1]), float(u_ctr_n[2])  # type: ignore[arg-type]
            uw, uh = float(u_apt_n[0]), float(u_apt_n[1])  # type: ignore[arg-type]
            j1b = j1_k3["bbox_mm"]
            if (
                j1b[0] > ux - uw / 2.0 + EPS
                or ux + uw / 2.0 > j1b[3] + EPS
                or abs(uy - j1b[1]) > EPS
                or j1b[2] - EPS > uz
                or uz > j1b[5] + EPS
                or min(j1b[5], uz + uh / 2.0) <= max(j1b[2], uz - uh / 2.0) + EPS
                or uz + uh / 2.0 > j1b[5] + EPS
            ):
                errors.append(
                    f"mechanical-contract.json: external_datum port_usb_c misaligned with keepout J1"
                )

    holes = mech.get("mounting_holes", [])
    for hole in holes:
        cx, cy = hole["center_mm"]
        r = hole["keepout_d_mm"] / 2.0
        if (
            cx - r < b_min_x - EPS
            or cx + r > b_max_x + EPS
            or cy - r < b_min_y - EPS
            or cy + r > b_max_y + EPS
        ):
            errors.append(
                f"mechanical-contract.json: mounting hole {hole['id']} keepout circle extends outside board_outline_mm"
            )
        for refdes, k3 in k3_by_ref.items():
            if _circle_intersects_box_xy(cx, cy, r, k3["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: mounting hole {hole['id']} intersects keepout {refdes}"
                )
        for can_id, can in cans_by_id.items():
            if _circle_intersects_box_xy(cx, cy, r, can["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: mounting hole {hole['id']} intersects shield {can_id}"
                )

    for i in range(len(holes)):
        for j in range(i + 1, len(holes)):
            h1, h2 = holes[i], holes[j]
            cx1, cy1 = h1["center_mm"]
            cx2, cy2 = h2["center_mm"]
            r1 = h1["keepout_d_mm"] / 2.0
            r2 = h2["keepout_d_mm"] / 2.0
            if math.hypot(cx1 - cx2, cy1 - cy2) < (r1 + r2) - EPS:
                errors.append(
                    f"mechanical-contract.json: mounting holes {h1['id']} and {h2['id']} "
                    f"overlap/violate keepout clearance"
                )

    for did, ax_d, dx, dy, dz, dw, dh in valid_datums:
        if ax_d != "+z":
            continue
        dbox = [dx - dw / 2.0, dy - dh / 2.0, 0.0, dx + dw / 2.0, dy + dh / 2.0, dz]
        for refdes, k3 in k3_by_ref.items():
            if _boxes_overlap_3d(dbox, k3["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: external_datum {did} intersects keepout {refdes}"
                )
        for can_id, can in cans_by_id.items():
            if _boxes_overlap_3d(dbox, can["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: external_datum {did} intersects shield {can_id}"
                )
        for hole in holes:
            hx, hy = hole["center_mm"]
            hr = hole["keepout_d_mm"] / 2.0
            if _circle_intersects_box_xy(hx, hy, hr, dbox):
                errors.append(
                    f"mechanical-contract.json: external_datum {did} intersects mounting hole {hole['id']}"
                )

    for can_id, can in cans_by_id.items():
        _check_layer_z(
            f"shield {can_id}",
            can.get("layer"),
            can["bbox_mm"],
            pcb_thickness_mm,
            top_max_z_mm,
            bot_min_z_mm,
            errors,
        )
        _check_inside_board_xy(
            f"shield {can_id}", can["bbox_mm"], b_min_x, b_min_y, b_max_x, b_max_y, errors
        )
        pitch = _require_positive_number(
            can.get("grounded_fence_pitch_mm"),
            f"mechanical-contract.json: shield {can_id} grounded_fence_pitch_mm",
            errors,
        )
        if pitch is not None and pitch > 2.5 + EPS:
            errors.append(
                f"mechanical-contract.json: shield {can_id} grounded_fence_pitch_mm ({pitch}) exceeds 2.5 mm"
            )

    for aid, a_obj in ant_by_id.items():
        abox = a_obj.get("bbox_mm")
        if not (
            isinstance(abox, list)
            and len(abox) == 6
            and all(not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v)) for v in abox)
        ):
            continue
        for refdes, k3 in k3_by_ref.items():
            if _boxes_overlap_3d(abox, k3["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: antenna_keepout {aid} overlaps keepout {refdes}"
                )
        for can_id, can in cans_by_id.items():
            if _boxes_overlap_3d(abox, can["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: antenna_keepout {aid} overlaps shield {can_id}"
                )

    if frozenset(cans_by_id) != frozenset(EXPECTED_SHIELD_MEMBERS):
        errors.append(
            f"mechanical-contract.json: emi_shield_cans mismatch: "
            f"got={sorted(cans_by_id)}, expected={sorted(EXPECTED_SHIELD_MEMBERS)}"
        )

    can_list = list(cans_by_id.values())
    for i in range(len(can_list)):
        for j in range(i + 1, len(can_list)):
            if _boxes_overlap_3d(can_list[i]["bbox_mm"], can_list[j]["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: shields {can_list[i]['id']} and "
                    f"{can_list[j]['id']} overlap in 3D"
                )

    for can_id, members in EXPECTED_SHIELD_MEMBERS.items():
        can = cans_by_id.get(can_id)
        if can is None:
            errors.append(f"mechanical-contract.json: missing required shield can {can_id}")
            continue
        cbox = can["bbox_mm"]
        for refdes, k3 in k3_by_ref.items():
            if refdes in members:
                if can.get("layer") != k3.get("layer") or not _contains_xyz(cbox, k3["bbox_mm"]):
                    errors.append(
                        f"mechanical-contract.json: shield {can_id} does not completely enclose {refdes}"
                    )
            elif _boxes_overlap_3d(cbox, k3["bbox_mm"]):
                errors.append(
                    f"mechanical-contract.json: shield {can_id} overlaps non-member keepout {refdes}"
                )

    # Power rails uniqueness, exact complete topology, exact sequencing edges, power conservation
    rails = intent.get("power_rails", [])
    rails_by_id = _check_unique(rails, "rail_id", "electrical-intent.json power_rails", errors)
    expected_rail_ids = frozenset(EXPECTED_RAIL_TOPOLOGY)
    got_rail_ids = frozenset(rails_by_id)
    if got_rail_ids != expected_rail_ids:
        missing = sorted(expected_rail_ids - got_rail_ids)
        extra = sorted(got_rail_ids - expected_rail_ids)
        errors.append(f"electrical-intent.json rail_id set mismatch: missing={missing}, extra={extra}")

    for rail in rails:
        rid = rail["rail_id"]
        src = rail["source_ref"]
        if src not in inst_by_hid:
            errors.append(
                f"electrical-intent.json: rail {rid} source_ref {src} does not exist in instances[]"
            )
        sinks = rail.get("sinks", [])
        if len(sinks) != len(set(sinks)):
            errors.append(f"electrical-intent.json: rail {rid} has duplicate entries in sinks[]")
        for sink in sinks:
            if sink not in inst_by_hid:
                errors.append(
                    f"electrical-intent.json: rail {rid} sink {sink} does not exist in instances[]"
                )
        exp_v = EXPECTED_RAIL_NOMINAL_V.get(rid)
        if exp_v is not None and abs(float(rail["v_nom_v"]) - exp_v) > EPS:
            errors.append(
                f"electrical-intent.json: rail {rid} v_nom_v ({rail['v_nom_v']} V) != expected {exp_v} V"
            )
        exp_rated = EXPECTED_RAIL_RATED_MA.get(rid)
        r_rated = _as_float(rail.get("i_rated_ma"))
        if exp_rated is not None and (r_rated is None or abs(r_rated - exp_rated) > EPS):
            errors.append(
                f"electrical-intent.json: rail {rid} i_rated_ma ({rail.get('i_rated_ma')} mA) "
                f"!= expected {exp_rated} mA"
            )
        r_steady = _as_float(rail.get("load_ma_steady"))
        r_burst = _as_float(rail.get("load_ma_burst"))
        if (
            r_rated is None
            or r_steady is None
            or r_burst is None
            or not (0.0 < r_steady <= r_burst <= r_rated * 0.85 + EPS)
        ):
            errors.append(
                f"electrical-intent.json: rail {rid} load exceeds 85% derated rating or steady > burst "
                f"(steady={rail.get('load_ma_steady')}, burst={rail.get('load_ma_burst')}, rated={rail.get('i_rated_ma')})"
            )
        exp_freq = EXPECTED_RAIL_SW_FREQ_MHZ.get(rid)
        if exp_freq is not None:
            r_freq = _as_float(rail.get("switching_freq_mhz"))
            if r_freq is None or abs(r_freq - exp_freq) > EPS:
                errors.append(
                    f"electrical-intent.json: rail {rid} switching_freq_mhz mismatch "
                    f"(got={rail.get('switching_freq_mhz')!r}, expected={exp_freq})"
                )
        elif rail.get("switching_freq_mhz") is not None:
            errors.append(
                f"electrical-intent.json: non-switching pass-switch rail {rid} must not declare "
                f"switching_freq_mhz (got {rail.get('switching_freq_mhz')!r})"
            )
        v_tol = _require_positive_number(
            rail.get("v_tol_pct"), f"electrical-intent.json: rail {rid} v_tol_pct", errors
        )
        max_tol = 16.0 if rid == "VSYS_NVDC" else 5.0
        if v_tol is not None and v_tol > max_tol + EPS:
            errors.append(
                f"electrical-intent.json: rail {rid} v_tol_pct ({v_tol}%) exceeds {max_tol:.1f}%"
            )
        ir_drop = _require_positive_number(
            rail.get("max_ir_drop_pct"), f"electrical-intent.json: rail {rid} max_ir_drop_pct", errors
        )
        if ir_drop is not None and ir_drop > 3.0 + EPS:
            errors.append(
                f"electrical-intent.json: rail {rid} max_ir_drop_pct ({ir_drop}%) exceeds 3.0%"
            )
        exp_topo = EXPECTED_RAIL_TOPOLOGY.get(rid)
        if exp_topo is not None:
            exp_src, exp_sinks = exp_topo
            if src != exp_src or frozenset(sinks) != exp_sinks:
                errors.append(
                    f"electrical-intent.json: rail {rid} topology mismatch: "
                    f"got=(src={src}, sinks={sorted(sinks)}), "
                    f"expected=(src={exp_src}, sinks={sorted(exp_sinks)})"
                )

    # Exact sequencing edges check
    seq_edges_raw = intent.get("sequencing_edges", [])
    seq_pairs: set[tuple[str, str]] = set()
    seq_tuples: list[tuple[str, str, str, float]] = []
    for edge in seq_edges_raw:
        pair = (edge.get("from_rail", ""), edge.get("to_rail", ""))
        if pair in seq_pairs:
            errors.append(f"electrical-intent.json: duplicate sequencing edge {pair[0]} -> {pair[1]}")
        seq_pairs.add(pair)
        seq_tuples.append(
            (pair[0], pair[1], str(edge.get("mechanism", "")), float(edge.get("delay_ms", -1.0)))
        )
    if frozenset(seq_tuples) != EXPECTED_SEQUENCING_EDGES:
        errors.append(
            f"electrical-intent.json: sequencing_edges mismatch: "
            f"got={sorted(seq_tuples)}, expected={sorted(EXPECTED_SEQUENCING_EDGES)}"
        )

    # Every active IC U1-U20 must be listed on its exact expected supply rail(s)
    for hid, req_rails in EXPECTED_IC_SUPPLIES.items():
        actual_rails = frozenset(r["rail_id"] for r in rails if hid in r.get("sinks", []))
        if actual_rails != req_rails:
            errors.append(
                f"electrical-intent.json: active IC {hid} supply rails {sorted(actual_rails)} "
                f"!= expected {sorted(req_rails)}"
            )

    # Exact TPS22918DBVR load-switch paths, voltage/current continuity, and upstream load accounting
    downstream_by_upstream: dict[str, list[dict[str, Any]]] = {}
    for hid, inst in inst_by_hid.items():
        if inst["mpn"] != "TPS22918DBVR":
            continue
        in_rails = [r for r in rails if hid in r.get("sinks", [])]
        out_rails = [r for r in rails if r["source_ref"] == hid]
        if len(in_rails) != 1 or len(out_rails) != 1:
            errors.append(
                f"electrical-intent.json: load switch {hid} must have exactly 1 input rail and 1 output rail "
                f"(got in={len(in_rails)}, out={len(out_rails)})"
            )
            continue
        r_in, r_out = in_rails[0], out_rails[0]
        expected_path = EXPECTED_LOAD_SWITCH_PATHS.get(hid)
        out_sinks = tuple(r_out.get("sinks", []))
        if expected_path is not None:
            exp_in, exp_out, exp_sink = expected_path
            if r_in["rail_id"] != exp_in or r_out["rail_id"] != exp_out or out_sinks != (exp_sink,):
                errors.append(
                    f"electrical-intent.json: load switch {hid} path "
                    f"({r_in['rail_id']} -> {r_out['rail_id']} -> {list(out_sinks)}) "
                    f"!= expected ({exp_in} -> {exp_out} -> [{exp_sink}])"
                )
        if abs(r_out["v_nom_v"] - r_in["v_nom_v"]) > EPS:
            errors.append(
                f"electrical-intent.json: load switch {hid} cannot pass {r_in['rail_id']} ({r_in['v_nom_v']} V) "
                f"to {r_out['rail_id']} ({r_out['v_nom_v']} V)"
            )
        r_in_tol = _as_float(r_in.get("v_tol_pct"))
        r_out_tol = _as_float(r_out.get("v_tol_pct"))
        if r_in_tol is not None and r_out_tol is not None and r_out_tol + EPS < r_in_tol:
            errors.append(
                f"electrical-intent.json: load switch {hid} output rail {r_out['rail_id']} "
                f"v_tol_pct ({r_out_tol}%) cannot be tighter than input rail {r_in['rail_id']} "
                f"v_tol_pct ({r_in_tol}%)"
            )
        sw_truth = truth_by_mpn.get("TPS22918DBVR")
        sw_pr = (
            next(
                (pr for pr in sw_truth.get("power_rails", []) if pr.get("name") == r_in["rail_id"]),
                None,
            )
            if sw_truth is not None
            else None
        )
        sw_i_max = _as_float(sw_pr.get("i_max_ma")) if sw_pr is not None else None
        if sw_i_max is None or sw_i_max <= 0.0:
            errors.append(
                f"electrical-intent.json: load switch {hid} missing TPS22918DBVR "
                f"{r_in['rail_id']} truth i_max_ma ceiling"
            )
            sw_cap_ma = min(2000.0, float(r_in["i_rated_ma"]))
        else:
            sw_cap_ma = min(2000.0, sw_i_max, float(r_in["i_rated_ma"]))
            if float(r_out["load_ma_burst"]) > sw_i_max + EPS:
                errors.append(
                    f"electrical-intent.json: load switch {hid} output burst ({r_out['load_ma_burst']} mA) "
                    f"exceeds TPS22918DBVR {r_in['rail_id']} truth i_max_ma ({sw_i_max} mA)"
                )
            if float(r_out["load_ma_steady"]) > sw_i_max + EPS:
                errors.append(
                    f"electrical-intent.json: load switch {hid} output steady ({r_out['load_ma_steady']} mA) "
                    f"exceeds TPS22918DBVR {r_in['rail_id']} truth i_max_ma ({sw_i_max} mA)"
                )
        if r_out["i_rated_ma"] > sw_cap_ma + EPS:
            errors.append(
                f"electrical-intent.json: load switch {hid} output rail {r_out['rail_id']} ({r_out['i_rated_ma']} mA) "
                f"exceeds min(2000 mA, truth i_max_ma, {r_in['rail_id']} {r_in['i_rated_ma']} mA)"
            )
        downstream_by_upstream.setdefault(r_in["rail_id"], []).append(r_out)

    for up_id, down_list in downstream_by_upstream.items():
        r_up = rails_by_id.get(up_id)
        if r_up is None:
            continue
        sum_steady = sum(float(r["load_ma_steady"]) for r in down_list)
        sum_burst = sum(float(r["load_ma_burst"]) for r in down_list)
        if float(r_up["load_ma_steady"]) + EPS < sum_steady:
            errors.append(
                f"electrical-intent.json: upstream rail {up_id} steady load ({r_up['load_ma_steady']} mA) "
                f"< sum of downstream load switches ({sum_steady:.1f} mA)"
            )
        if float(r_up["load_ma_burst"]) + EPS < sum_burst:
            errors.append(
                f"electrical-intent.json: upstream rail {up_id} burst load ({r_up['load_ma_burst']} mA) "
                f"< sum of downstream load switches ({sum_burst:.1f} mA)"
            )

    # Instance-to-supply power reconciliation: explicit positive IC demand + independent U1 core + aggregate shared rails
    u1_1v8_steady_mw = 0.0
    u1_1v8_burst_mw = 0.0
    if rk3588_truth is not None:
        rk_1v8_rail = next(
            (pr for pr in rk3588_truth.get("power_rails", []) if pr.get("name") == "1V8_AON"),
            None,
        )
        if rk_1v8_rail is not None:
            rk_i_typ = _require_rail_current(
                rk_1v8_rail, "i_typ_ma", "truths/rk3588s.component-truth.json 1V8_AON", errors
            )
            rk_i_max = _require_rail_current(
                rk_1v8_rail, "i_max_ma", "truths/rk3588s.component-truth.json 1V8_AON", errors
            )
            if rk_i_typ is not None:
                u1_1v8_steady_mw = 1.8 * rk_i_typ
            if rk_i_max is not None:
                u1_1v8_burst_mw = 1.8 * rk_i_max

    # Every active IC U1..U20 must declare explicit finite positive power_mw_sustained and power_mw_burst
    active_ic_powers: dict[str, tuple[float, float]] = {}
    for hid in sorted(EXPECTED_IC_SUPPLIES):
        inst = inst_by_hid.get(hid)
        if inst is None:
            continue
        p_s = _require_positive_number(
            inst.get("power_mw_sustained"), f"electrical-intent.json: {hid}.power_mw_sustained", errors
        )
        p_b = _require_positive_number(
            inst.get("power_mw_burst"), f"electrical-intent.json: {hid}.power_mw_burst", errors
        )
        if p_s is not None and p_b is not None:
            if p_b + EPS < p_s:
                errors.append(
                    f"electrical-intent.json: {hid}.power_mw_burst ({p_b:.1f} mW) "
                    f"< power_mw_sustained ({p_s:.1f} mW)"
                )
            active_ic_powers[hid] = (p_s, p_b)

    # Passive ESD and bench header instances must declare zero power
    for hid in sorted(PASSIVE_INSTANCES):
        inst = inst_by_hid.get(hid)
        if inst is None:
            continue
        p_s = _require_non_negative_number(
            inst.get("power_mw_sustained"), f"electrical-intent.json: {hid}.power_mw_sustained", errors
        )
        p_b = _require_non_negative_number(
            inst.get("power_mw_burst"), f"electrical-intent.json: {hid}.power_mw_burst", errors
        )
        if p_s is not None and p_b is not None and (p_s > EPS or p_b > EPS):
            errors.append(
                f"electrical-intent.json: passive instance {hid} must declare zero power "
                f"(got sustained={inst.get('power_mw_sustained')}, burst={inst.get('power_mw_burst')})"
            )

    # Include TPS22918DBVR load-switch dissipation (U13-U17) physics bounds (summed in unified per-rail loop)
    for hid, inst in inst_by_hid.items():
        if inst["mpn"] != "TPS22918DBVR":
            continue
        in_rails = [r for r in rails if hid in r.get("sinks", [])]
        out_rails = [r for r in rails if r["source_ref"] == hid]
        sw_pwr = active_ic_powers.get(hid)
        if len(in_rails) != 1 or len(out_rails) != 1 or sw_pwr is None:
            continue
        _r_in, r_out = in_rails[0], out_rails[0]
        sw_s, sw_b = sw_pwr
        i_down_s_a = float(r_out["load_ma_steady"]) / 1000.0
        down_s_mw = float(r_out["v_nom_v"]) * float(r_out["load_ma_steady"])
        min_sw_s_mw = (i_down_s_a * i_down_s_a) * 50.0
        max_sw_s_mw = max(2.0, 0.05 * down_s_mw)
        if sw_s + EPS < min_sw_s_mw:
            errors.append(
                f"electrical-intent.json: load switch {hid} power_mw_sustained ({sw_s:.3f} mW) "
                f"< conduction loss floor ({min_sw_s_mw:.3f} mW)"
            )
        if sw_s > max_sw_s_mw + EPS:
            errors.append(
                f"electrical-intent.json: load switch {hid} power_mw_sustained ({sw_s:.3f} mW) "
                f"exceeds pass-switch dissipation ceiling ({max_sw_s_mw:.3f} mW)"
            )
        i_down_b_a = float(r_out["load_ma_burst"]) / 1000.0
        down_b_mw = float(r_out["v_nom_v"]) * float(r_out["load_ma_burst"])
        min_sw_loss_mw = (i_down_b_a * i_down_b_a) * 50.0
        max_sw_loss_mw = max(5.0, 0.05 * down_b_mw)
        if sw_b + EPS < min_sw_loss_mw:
            errors.append(
                f"electrical-intent.json: load switch {hid} power_mw_burst ({sw_b:.2f} mW) "
                f"< conduction loss floor ({min_sw_loss_mw:.2f} mW)"
            )
        if sw_b > max_sw_loss_mw + EPS:
            errors.append(
                f"electrical-intent.json: load switch {hid} power_mw_burst ({sw_b:.2f} mW) "
                f"exceeds pass-switch dissipation ceiling ({max_sw_loss_mw:.2f} mW)"
            )

    for hid in NON_REGULATOR_POWERED_ICS:
        inst = inst_by_hid.get(hid)
        if inst is None:
            continue
        ic_truth = truth_by_mpn.get(inst["mpn"])
        ic_pwr_check = active_ic_powers.get(hid)
        if ic_truth is not None and ic_pwr_check is not None:
            req_sup = EXPECTED_IC_SUPPLIES.get(hid, frozenset())
            t_rail_max_mw: dict[str, float] = {}
            for pr in ic_truth.get("power_rails", []):
                pr_name = pr.get("name")
                if pr_name not in req_sup:
                    continue
                v_nom = _as_float(pr.get("v_nom_v"))
                i_max = _as_float(pr.get("i_max_ma"))
                if v_nom is not None and i_max is not None and v_nom > 0.0 and i_max > 0.0:
                    t_rail_max_mw[pr_name] = v_nom * i_max
            missing_ceil = sorted(req_sup - frozenset(t_rail_max_mw))
            if missing_ceil:
                errors.append(
                    f"electrical-intent.json: instance {hid} missing valid ComponentTruth "
                    f"power_rails ceiling for {missing_ceil}"
                )
            else:
                truth_max_mw = sum(t_rail_max_mw.values())
                ps_c, pb_c = ic_pwr_check
                if ps_c > truth_max_mw + EPS or pb_c > truth_max_mw + EPS:
                    errors.append(
                        f"electrical-intent.json: instance {hid} power ({max(ps_c, pb_c):.1f} mW) "
                        f"exceeds ComponentTruth i_max_ma power ceiling ({truth_max_mw:.1f} mW)"
                    )
                if hid in MULTI_RAIL_IC_SPLITS:
                    for rid, (frac_s, frac_b) in MULTI_RAIL_IC_SPLITS[hid].items():
                        rmax = t_rail_max_mw.get(rid)
                        if rmax is not None:
                            if ps_c * frac_s > rmax + EPS:
                                errors.append(
                                    f"electrical-intent.json: instance {hid} rail {rid} sustained share "
                                    f"({ps_c * frac_s:.1f} mW) exceeds ComponentTruth i_max_ma power ceiling ({rmax:.1f} mW)"
                                )
                            if pb_c * frac_b > rmax + EPS:
                                errors.append(
                                    f"electrical-intent.json: instance {hid} rail {rid} burst share "
                                    f"({pb_c * frac_b:.1f} mW) exceeds ComponentTruth i_max_ma power ceiling ({rmax:.1f} mW)"
                                )
        if hid == "ap.core.U1":
            if rk3588_truth is not None:
                rk_rails_map = {
                    pr.get("name"): pr for pr in rk3588_truth.get("power_rails", [])
                }
                for rid, cap_ma in EXPECTED_AP_CORE_MAX_MA.items():
                    r_obj = rails_by_id.get(rid)
                    rk_pr = rk_rails_map.get(rid)
                    rk_i_max = _as_float(rk_pr.get("i_max_ma")) if rk_pr is not None else None
                    if rk_i_max is not None and rk_i_max > cap_ma + EPS:
                        errors.append(
                            f"truths/rk3588s.component-truth.json: {rid} i_max_ma ({rk_i_max} mA) "
                            f"exceeds contractual AP core ceiling ({cap_ma} mA)"
                        )
                    eff_cap_ma = min(rk_i_max, cap_ma) if (rk_i_max is not None and rk_i_max > 0.0) else cap_ma
                    if r_obj is not None and float(r_obj["load_ma_burst"]) > eff_cap_ma + EPS:
                        errors.append(
                            f"electrical-intent.json: rail {rid} burst load ({r_obj['load_ma_burst']} mA) "
                            f"exceeds RK3588S i_max_ma / contractual ceiling ({eff_cap_ma} mA)"
                        )
            core_rails = [
                rails_by_id[rid]
                for rid in ("VDD_LOGIC_0V75", "VDD_CPU_BIG_0V85")
                if rid in rails_by_id
            ]
            core_sup_steady_mw = sum(float(r["v_nom_v"]) * float(r["load_ma_steady"]) for r in core_rails)
            core_sup_burst_mw = sum(float(r["v_nom_v"]) * float(r["load_ma_burst"]) for r in core_rails)
            u1_pwr = active_ic_powers.get("ap.core.U1")
            if u1_pwr is not None:
                p_s, p_b = u1_pwr
                u1_core_steady_mw = p_s - u1_1v8_steady_mw
                u1_core_burst_mw = p_b - u1_1v8_burst_mw
                if u1_core_steady_mw + 1.0 < U1_CORE_SUSTAINED_FLOOR_MW:
                    errors.append(
                        f"electrical-intent.json: ap.core.U1 core sustained demand ({u1_core_steady_mw:.1f} mW) "
                        f"< core sustained floor ({U1_CORE_SUSTAINED_FLOOR_MW:.1f} mW)"
                    )
                if u1_core_burst_mw + 1.0 < U1_CORE_BURST_FLOOR_MW:
                    errors.append(
                        f"electrical-intent.json: ap.core.U1 core burst demand ({u1_core_burst_mw:.1f} mW) "
                        f"< core burst floor ({U1_CORE_BURST_FLOOR_MW:.1f} mW)"
                    )
                req_core_steady = max(u1_core_steady_mw, U1_CORE_SUSTAINED_FLOOR_MW)
                req_core_burst = max(u1_core_burst_mw, U1_CORE_BURST_FLOOR_MW)
            else:
                req_core_steady = U1_CORE_SUSTAINED_FLOOR_MW
                req_core_burst = U1_CORE_BURST_FLOOR_MW
            if req_core_steady > core_sup_steady_mw + 1.0:
                errors.append(
                    f"electrical-intent.json: ap.core.U1 core sustained demand ({req_core_steady:.1f} mW) "
                    f"exceeds core rails ({core_sup_steady_mw:.1f} mW)"
                )
            if req_core_burst > core_sup_burst_mw + 1.0:
                errors.append(
                    f"electrical-intent.json: ap.core.U1 core burst demand ({req_core_burst:.1f} mW) "
                    f"exceeds core rails ({core_sup_burst_mw:.1f} mW)"
                )
            continue

        ic_pwr = active_ic_powers.get(hid)
        if ic_pwr is None:
            continue
        p_s, p_b = ic_pwr
        sup_rails = [r for r in rails if hid in r.get("sinks", [])]
        sup_steady_mw = sum(float(r["v_nom_v"]) * float(r["load_ma_steady"]) for r in sup_rails)
        sup_burst_mw = sum(float(r["v_nom_v"]) * float(r["load_ma_burst"]) for r in sup_rails)
        if p_s > sup_steady_mw + 1.0:
            errors.append(
                f"electrical-intent.json: instance {hid} sustained demand ({p_s:.1f} mW) "
                f"exceeds supply rails ({sup_steady_mw:.1f} mW)"
            )
        if p_b > sup_burst_mw + 1.0:
            errors.append(
                f"electrical-intent.json: instance {hid} burst demand ({p_b:.1f} mW) "
                f"exceeds supply rails ({sup_burst_mw:.1f} mW)"
            )

    # Include BQ25890RTWR 1V8_AON I2C logic draw on 1V8_AON
    bq_1v8_steady_mw = 0.0
    bq_1v8_burst_mw = 0.0
    bq_truth = truth_by_mpn.get("BQ25890RTWR")
    if bq_truth is not None:
        bq_1v8_rail = next(
            (pr for pr in bq_truth.get("power_rails", []) if pr.get("name") == "1V8_AON"),
            None,
        )
        if bq_1v8_rail is not None:
            bq_i_typ = _require_rail_current(
                bq_1v8_rail, "i_typ_ma", "truths/bq25890rtwr.component-truth.json 1V8_AON", errors
            )
            bq_i_max = _require_rail_current(
                bq_1v8_rail, "i_max_ma", "truths/bq25890rtwr.component-truth.json 1V8_AON", errors
            )
            if bq_i_typ is not None:
                bq_1v8_steady_mw = 1.8 * bq_i_typ
            if bq_i_max is not None:
                bq_1v8_burst_mw = 1.8 * bq_i_max

    # Safe i_typ_ma and universal operating-voltage window check across all truths' power_rails
    for mpn, t_rec in sorted(truth_by_mpn.items()):
        for pr in t_rec.get("power_rails", []):
            r_name = pr.get("name", "")
            r_obj = rails_by_id.get(r_name)
            i_typ = _require_rail_current(
                pr, "i_typ_ma", f"truths/{mpn.lower()}.component-truth.json {r_name}", errors
            )
            if r_obj is not None and i_typ is not None and float(r_obj["load_ma_steady"]) + EPS < i_typ:
                errors.append(
                    f"electrical-intent.json: {r_name} steady load ({r_obj['load_ma_steady']} mA) "
                    f"< {mpn} i_typ_ma ({i_typ} mA)"
                )
            v_min_t = _as_float(pr.get("v_min_v"))
            v_max_t = _as_float(pr.get("v_max_v"))
            r_bounds = _rail_v_bounds(r_obj) if r_obj is not None else None
            if r_bounds is not None and v_min_t is not None and v_max_t is not None:
                r_min, r_max = r_bounds
                if r_min < v_min_t - EPS or r_max > v_max_t + EPS:
                    errors.append(
                        f"electrical-intent.json: rail {r_name} tolerance window [{r_min:.3f}, {r_max:.3f}] V "
                        f"exceeds {mpn} operating range [{v_min_t}, {v_max_t}] V"
                    )

    # Verify all truth sequencing_edges reference defined rails
    for mpn, t_rec in sorted(truth_by_mpn.items()):
        for se in t_rec.get("sequencing_edges", []):
            if not isinstance(se, dict):
                continue
            for field in ("before_rail", "after_rail"):
                r_ref = se.get(field)
                if r_ref not in rails_by_id:
                    errors.append(
                        f"truths/{mpn.lower()}.component-truth.json: sequencing_edges {field} "
                        f"references undefined rail {r_ref!r}"
                    )

    # Unified per-sink shared-rail demand conservation across all rails (max(declared, truth i_typ_ma) per sink)
    for rid, r_obj in sorted(rails_by_id.items()):
        v_nom = float(r_obj["v_nom_v"])
        cap_steady_mw = v_nom * float(r_obj["load_ma_steady"])
        cap_burst_mw = v_nom * float(r_obj["load_ma_burst"])
        down_list = downstream_by_upstream.get(rid, [])
        agg_steady_mw = sum(float(r["v_nom_v"]) * float(r["load_ma_steady"]) for r in down_list)
        agg_burst_mw = sum(float(r["v_nom_v"]) * float(r["load_ma_burst"]) for r in down_list)
        for hid in r_obj.get("sinks", []):
            inst = inst_by_hid.get(hid)
            if inst is None:
                continue
            if inst["mpn"] == "TPS22918DBVR":
                sw_pwr = active_ic_powers.get(hid)
                if sw_pwr is not None:
                    agg_steady_mw += sw_pwr[0]
                    agg_burst_mw += sw_pwr[1]
                continue
            t_rec = truth_by_mpn.get(inst["mpn"])
            truth_s_mw = 0.0
            if t_rec is not None:
                for pr in t_rec.get("power_rails", []):
                    if pr.get("name") == rid:
                        i_typ = _as_float(pr.get("i_typ_ma"))
                        if i_typ is not None:
                            truth_s_mw = v_nom * i_typ
            if hid == "ap.core.U1":
                decl_s_mw, decl_b_mw = (u1_1v8_steady_mw, u1_1v8_burst_mw) if rid == "1V8_AON" else (0.0, 0.0)
            elif hid == "power.charger.U6":
                decl_s_mw, decl_b_mw = (bq_1v8_steady_mw, bq_1v8_burst_mw) if rid == "1V8_AON" else (0.0, 0.0)
            elif hid in ("power.pmic.U5", "power.bb_buck.U9"):
                decl_s_mw, decl_b_mw = 0.0, 0.0
            elif hid in MULTI_RAIL_IC_SPLITS and rid in MULTI_RAIL_IC_SPLITS[hid]:
                ic_pwr = active_ic_powers.get(hid, (0.0, 0.0))
                frac_s, frac_b = MULTI_RAIL_IC_SPLITS[hid][rid]
                decl_s_mw, decl_b_mw = ic_pwr[0] * frac_s, ic_pwr[1] * frac_b
            else:
                decl_s_mw, decl_b_mw = active_ic_powers.get(hid, (0.0, 0.0))
            eff_s_mw = max(decl_s_mw, truth_s_mw)
            eff_b_mw = max(decl_b_mw, eff_s_mw)
            agg_steady_mw += eff_s_mw
            agg_burst_mw += eff_b_mw
        if agg_steady_mw > cap_steady_mw + EPS:
            errors.append(
                f"electrical-intent.json: shared rail {rid} aggregate steady load "
                f"({agg_steady_mw:.1f} mW / {agg_steady_mw / v_nom:.2f} mA; incl. aggregate sink truth i_typ_ma) "
                f"exceeds rail capacity ({cap_steady_mw:.1f} mW)"
            )
        if agg_burst_mw > cap_burst_mw + EPS:
            errors.append(
                f"electrical-intent.json: shared rail {rid} aggregate burst load "
                f"({agg_burst_mw:.1f} mW / {agg_burst_mw / v_nom:.2f} mA) "
                f"exceeds rail capacity ({cap_burst_mw:.1f} mW)"
            )

    u4 = inst_by_hid.get("radio.baseband.U4")
    bb_rail = rails_by_id.get("VCC_3V3_BB")
    eg25_truth = truth_by_mpn.get("EG25GGB-MINIPCIE")
    eg25_hw_floor_ma = BB_HARDWARE_RATING_FLOOR_MA
    eg25_steady_floor_ma = BB_STEADY_FLOOR_MA
    if eg25_truth is not None:
        eg25_bb_rail = next(
            (pr for pr in eg25_truth.get("power_rails", []) if pr.get("name") == "VCC_3V3_BB"),
            None,
        )
        if eg25_bb_rail is None:
            errors.append(
                "truths/eg25ggb-minipcie.component-truth.json: missing required VCC_3V3_BB power_rails entry"
            )
        else:
            eg25_i_typ = _require_rail_current(
                eg25_bb_rail,
                "i_typ_ma",
                "truths/eg25ggb-minipcie.component-truth.json VCC_3V3_BB",
                errors,
            )
            if eg25_i_typ is not None:
                if eg25_i_typ + EPS < BB_STEADY_FLOOR_MA:
                    errors.append(
                        f"truths/eg25ggb-minipcie.component-truth.json: VCC_3V3_BB i_typ_ma ({eg25_i_typ} mA) "
                        f"< baseband steady floor ({BB_STEADY_FLOOR_MA:.1f} mA)"
                    )
                eg25_steady_floor_ma = max(BB_STEADY_FLOOR_MA, eg25_i_typ)
            eg25_i_max = _require_rail_current(
                eg25_bb_rail,
                "i_max_ma",
                "truths/eg25ggb-minipcie.component-truth.json VCC_3V3_BB",
                errors,
            )
            if eg25_i_max is not None:
                if eg25_i_max + EPS < BB_HARDWARE_RATING_FLOOR_MA:
                    errors.append(
                        f"truths/eg25ggb-minipcie.component-truth.json: VCC_3V3_BB i_max_ma ({eg25_i_max} mA) "
                        f"< Quectel §3.5 hardware rating floor ({BB_HARDWARE_RATING_FLOOR_MA:.1f} mA)"
                    )
                eg25_hw_floor_ma = max(BB_HARDWARE_RATING_FLOOR_MA, eg25_i_max)
    if bb_rail is not None and float(bb_rail["i_rated_ma"]) + EPS < eg25_hw_floor_ma:
        errors.append(
            f"electrical-intent.json: VCC_3V3_BB i_rated_ma ({bb_rail['i_rated_ma']} mA) "
            f"< hardware rating floor ({eg25_hw_floor_ma:.1f} mA; Quectel §3.5)"
        )
    if bb_rail is not None and float(bb_rail["load_ma_steady"]) + EPS < eg25_steady_floor_ma:
        errors.append(
            f"electrical-intent.json: VCC_3V3_BB steady load ({bb_rail['load_ma_steady']} mA) "
            f"< baseband steady floor ({eg25_steady_floor_ma:.1f} mA)"
        )
    if bb_rail is not None and float(bb_rail["load_ma_burst"]) + EPS < LTE_BURST_FLOOR_MA:
        errors.append(
            f"electrical-intent.json: VCC_3V3_BB burst load ({bb_rail['load_ma_burst']} mA) "
            f"< LTE burst floor ({LTE_BURST_FLOOR_MA:.1f} mA; Quectel Table 25 B7 Typ. 1,114 mA)"
        )
    if bb_rail is not None and float(bb_rail["load_ma_burst"]) > LTE_BURST_CAP_MA + EPS:
        errors.append(
            f"electrical-intent.json: VCC_3V3_BB burst load ({bb_rail['load_ma_burst']} mA) "
            f"> assumed LTE-only design cap ({LTE_BURST_CAP_MA:.1f} mA; pending Phase 4a bench thermal/power qualification)"
        )
    if u4 is not None and bb_rail is not None:
        bb_burst_mw = float(bb_rail["v_nom_v"]) * float(bb_rail["load_ma_burst"])
        u4_pwr = active_ic_powers.get("radio.baseband.U4")
        if u4_pwr is not None and abs(u4_pwr[1] - bb_burst_mw) > 1.0:
            errors.append(
                f"electrical-intent.json: U4 burst power ({u4_pwr[1]} mW) "
                f"does not match VCC_3V3_BB burst power ({bb_burst_mw:.1f} mW)"
            )
        if u4_pwr is not None and u4_pwr[1] > LTE_BURST_CAP_MW + 1.0:
            errors.append(
                f"electrical-intent.json: U4 burst power ({u4_pwr[1]:.1f} mW) "
                f"exceeds assumed LTE burst power cap ({LTE_BURST_CAP_MW:.1f} mW)"
            )

    # Simultaneous VSYS_NVDC power, low-VIN current (both 100% duty and 88% PWM), and U5/U6/U9 thermal loss
    vsys = rails_by_id.get("VSYS_NVDC")
    u5 = inst_by_hid.get("power.pmic.U5")
    u6 = inst_by_hid.get("power.charger.U6")
    u9 = inst_by_hid.get("power.bb_buck.U9")
    if vsys is not None and bb_rail is not None and EXPECTED_U5_RAILS.issubset(rails_by_id):
        u5_out_steady_w = sum(
            float(rails_by_id[r]["v_nom_v"]) * float(rails_by_id[r]["load_ma_steady"]) / 1000.0
            for r in EXPECTED_U5_RAILS
        )
        u5_out_burst_w = sum(
            float(rails_by_id[r]["v_nom_v"]) * float(rails_by_id[r]["load_ma_burst"]) / 1000.0
            for r in EXPECTED_U5_RAILS
        )
        u5_in_steady_w = u5_out_steady_w / U5_EFF_STEADY
        u5_in_burst_w = u5_out_burst_w / U5_EFF_BURST
        u5_loss_steady_mw = (u5_in_steady_w - u5_out_steady_w) * 1000.0
        u5_loss_burst_w = u5_in_burst_w - u5_out_burst_w
        u5_loss_burst_mw = u5_loss_burst_w * 1000.0
        if u5_loss_burst_w > U5_MAX_LOSS_W + EPS:
            errors.append(
                f"electrical-intent.json: RK806S-5 simultaneous burst loss ({u5_loss_burst_w:.3f} W) "
                f"exceeds §3.2 max package dissipation ({U5_MAX_LOSS_W:.1f} W)"
            )
        if u5 is not None:
            if float(u5.get("power_mw_sustained", 0.0)) + 1.0 < u5_loss_steady_mw:
                errors.append(
                    f"electrical-intent.json: U5 thermal power_mw_sustained ({u5.get('power_mw_sustained')} mW) "
                    f"< modeled steady converter loss ({u5_loss_steady_mw:.1f} mW)"
                )
            if float(u5.get("power_mw_burst", 0.0)) + 1.0 < u5_loss_burst_mw:
                errors.append(
                    f"electrical-intent.json: U5 thermal power_mw_burst ({u5.get('power_mw_burst')} mW) "
                    f"< modeled burst converter loss ({u5_loss_burst_mw:.1f} mW)"
                )
            if float(u5.get("power_mw_burst", 0.0)) > U5_MAX_LOSS_W * 1000.0 + EPS:
                errors.append(
                    f"electrical-intent.json: U5 thermal power_mw_burst ({u5.get('power_mw_burst')} mW) "
                    f"exceeds §3.2 max package dissipation ({U5_MAX_LOSS_W * 1000.0:.1f} mW)"
                )

        bb_steady_a = float(bb_rail["load_ma_steady"]) / 1000.0
        bb_burst_a = float(bb_rail["load_ma_burst"]) / 1000.0
        bb_out_steady_w = float(bb_rail["v_nom_v"]) * bb_steady_a
        bb_out_burst_w = float(bb_rail["v_nom_v"]) * bb_burst_a
        bb_in_steady_w = bb_out_steady_w / U9_EFF_PWM
        bb_in_burst_w = bb_out_burst_w / U9_EFF_PWM
        u9_loss_steady_mw = (bb_in_steady_w - bb_out_steady_w) * 1000.0
        u9_loss_burst_mw = (bb_in_burst_w - bb_out_burst_w) * 1000.0
        if u9 is not None:
            if float(u9.get("power_mw_sustained", 0.0)) + 1.0 < u9_loss_steady_mw:
                errors.append(
                    f"electrical-intent.json: U9 thermal power_mw_sustained ({u9.get('power_mw_sustained')} mW) "
                    f"< modeled PWM steady loss ({u9_loss_steady_mw:.1f} mW)"
                )
            if float(u9.get("power_mw_burst", 0.0)) + 1.0 < u9_loss_burst_mw:
                errors.append(
                    f"electrical-intent.json: U9 thermal power_mw_burst ({u9.get('power_mw_burst')} mW) "
                    f"< modeled PWM burst loss ({u9_loss_burst_mw:.1f} mW)"
                )

        vsys_v_nom = float(vsys["v_nom_v"])
        vsys_steady_a = float(vsys["load_ma_steady"]) / 1000.0
        vsys_burst_a = float(vsys["load_ma_burst"]) / 1000.0
        vsys_min_loaded_v = VSYS_VBAT_CUTOFF_V - max(vsys_burst_a, vsys_steady_a) * VSYS_PATH_R_OHM
        if vsys_min_loaded_v <= 0.1:
            errors.append(
                f"electrical-intent.json: VSYS_NVDC loaded voltage collapses ({vsys_min_loaded_v:.4f} V) "
                f"at {max(vsys_burst_a, vsys_steady_a):.3f} A"
            )
        else:
            vsys_bounds = _rail_v_bounds(vsys)
            if vsys_bounds is not None:
                vsys_min_tol, vsys_max_tol = vsys_bounds
                if vsys_min_tol > vsys_min_loaded_v + EPS or vsys_min_loaded_v > vsys_max_tol + EPS:
                    errors.append(
                        f"electrical-intent.json: VSYS_NVDC tolerance window [{vsys_min_tol:.3f}, {vsys_max_tol:.3f}] V "
                        f"does not enclose low-VIN design point {vsys_min_loaded_v:.4f} V"
                    )
            u5_decl_s_w = (float(u5.get("power_mw_sustained", 0.0)) / 1000.0) if u5 is not None else 0.0
            u5_decl_b_w = (float(u5.get("power_mw_burst", 0.0)) / 1000.0) if u5 is not None else 0.0
            u9_decl_s_w = (float(u9.get("power_mw_sustained", 0.0)) / 1000.0) if u9 is not None else 0.0
            u9_decl_b_w = (float(u9.get("power_mw_burst", 0.0)) / 1000.0) if u9 is not None else 0.0
            u5_in_steady_eff_w = max(u5_in_steady_w, u5_out_steady_w + u5_decl_s_w)
            u5_in_burst_eff_w = max(u5_in_burst_w, u5_out_burst_w + u5_decl_b_w)
            u9_in_steady_eff_w = max(bb_in_steady_w, bb_out_steady_w + u9_decl_s_w)
            u9_in_burst_eff_w = max(bb_in_burst_w, bb_out_burst_w + u9_decl_b_w)

            u5_in_burst_ma = (u5_in_burst_eff_w / vsys_min_loaded_v) * 1000.0
            u9_in_burst_ma = max((u9_in_burst_eff_w / vsys_min_loaded_v) * 1000.0, bb_burst_a * 1000.0)
            if rk806_truth is not None:
                rk806_vsys = next(
                    (pr for pr in rk806_truth.get("power_rails", []) if pr.get("name") == "VSYS_NVDC"),
                    None,
                )
                if rk806_vsys is not None:
                    rv_min = _as_float(rk806_vsys.get("v_min_v"))
                    rv_max = _as_float(rk806_vsys.get("v_max_v"))
                    if (
                        rv_min is not None
                        and rv_max is not None
                        and (rv_min > vsys_min_loaded_v + EPS or vsys_min_loaded_v > rv_max + EPS)
                    ):
                        errors.append(
                            f"electrical-intent.json: RK806S-5 VSYS_NVDC operating window [{rv_min}, {rv_max}] V "
                            f"does not cover low-VIN {vsys_min_loaded_v:.4f} V"
                        )
                rk806_i_max = _as_float(rk806_vsys.get("i_max_ma")) if rk806_vsys is not None else None
                if rk806_i_max is not None and rk806_i_max > 0.0 and u5_in_burst_ma > rk806_i_max + EPS:
                    errors.append(
                        f"electrical-intent.json: U5 modeled low-VIN burst input ({u5_in_burst_ma:.1f} mA) "
                        f"exceeds RK806S-5 VSYS_NVDC i_max_ma ({rk806_i_max} mA)"
                    )
            u9_truth = truth_by_mpn.get("TPS62A06DRLR")
            if u9_truth is not None:
                u9_vsys = next(
                    (pr for pr in u9_truth.get("power_rails", []) if pr.get("name") == "VSYS_NVDC"),
                    None,
                )
                if u9_vsys is not None:
                    uv_min = _as_float(u9_vsys.get("v_min_v"))
                    uv_max = _as_float(u9_vsys.get("v_max_v"))
                    if (
                        uv_min is not None
                        and uv_max is not None
                        and (uv_min > vsys_min_loaded_v + EPS or vsys_min_loaded_v > uv_max + EPS)
                    ):
                        errors.append(
                            f"electrical-intent.json: TPS62A06DRLR VSYS_NVDC operating window [{uv_min}, {uv_max}] V "
                            f"does not cover low-VIN {vsys_min_loaded_v:.4f} V"
                        )
                u9_i_max = _as_float(u9_vsys.get("i_max_ma")) if u9_vsys is not None else None
                if u9_i_max is not None and u9_i_max > 0.0 and u9_in_burst_ma > u9_i_max + EPS:
                    errors.append(
                        f"electrical-intent.json: U9 modeled low-VIN burst input ({u9_in_burst_ma:.1f} mA) "
                        f"exceeds TPS62A06DRLR VSYS_NVDC i_max_ma ({u9_i_max} mA)"
                    )
            if u6 is not None:
                u6_batfet_steady_mw = (vsys_steady_a * vsys_steady_a) * U6_BATFET_RON_MAX_OHM * 1000.0
                u6_batfet_burst_mw = (vsys_burst_a * vsys_burst_a) * U6_BATFET_RON_MAX_OHM * 1000.0
                if float(u6.get("power_mw_sustained", 0.0)) <= 0.0 or float(u6.get("power_mw_sustained", 0.0)) + 1.0 < u6_batfet_steady_mw:
                    errors.append(
                        f"electrical-intent.json: U6 thermal power_mw_sustained ({u6.get('power_mw_sustained')} mW) "
                        f"< BATFET steady conduction loss ({u6_batfet_steady_mw:.1f} mW)"
                    )
                if float(u6.get("power_mw_burst", 0.0)) + 1.0 < u6_batfet_burst_mw:
                    errors.append(
                        f"electrical-intent.json: U6 thermal power_mw_burst ({u6.get('power_mw_burst')} mW) "
                        f"< BATFET burst conduction loss ({u6_batfet_burst_mw:.1f} mW)"
                    )

            if vsys_v_nom * vsys_steady_a + EPS < (u5_in_steady_eff_w + u9_in_steady_eff_w):
                errors.append(
                    f"electrical-intent.json: VSYS_NVDC steady power ({vsys_v_nom * vsys_steady_a:.3f} W) "
                    f"< simultaneous U5+U9 input ({u5_in_steady_eff_w + u9_in_steady_eff_w:.3f} W)"
                )
            if vsys_v_nom * vsys_burst_a + EPS < (u5_in_burst_eff_w + u9_in_burst_eff_w):
                errors.append(
                    f"electrical-intent.json: VSYS_NVDC burst power ({vsys_v_nom * vsys_burst_a:.3f} W) "
                    f"< simultaneous U5+U9 input ({u5_in_burst_eff_w + u9_in_burst_eff_w:.3f} W)"
                )
            req_100pct_steady_ma = (u5_in_steady_eff_w / vsys_min_loaded_v + bb_steady_a) * 1000.0
            req_pwm_steady_ma = ((u5_in_steady_eff_w + u9_in_steady_eff_w) / vsys_min_loaded_v) * 1000.0
            req_100pct_burst_ma = (u5_in_burst_eff_w / vsys_min_loaded_v + bb_burst_a) * 1000.0
            req_pwm_burst_ma = ((u5_in_burst_eff_w + u9_in_burst_eff_w) / vsys_min_loaded_v) * 1000.0
            req_min_steady_ma = max(req_100pct_steady_ma, req_pwm_steady_ma)
            req_min_burst_ma = max(req_100pct_burst_ma, req_pwm_burst_ma)
            if float(vsys["load_ma_steady"]) + EPS < req_min_steady_ma:
                errors.append(
                    f"electrical-intent.json: VSYS_NVDC steady load ({vsys['load_ma_steady']} mA) "
                    f"< low-VIN {vsys_min_loaded_v:.4f} V demand (100%={req_100pct_steady_ma:.1f} mA, "
                    f"88% PWM={req_pwm_steady_ma:.1f} mA)"
                )
            if float(vsys["load_ma_burst"]) + EPS < req_min_burst_ma:
                errors.append(
                    f"electrical-intent.json: VSYS_NVDC burst load ({vsys['load_ma_burst']} mA) "
                    f"< low-VIN {vsys_min_loaded_v:.4f} V demand (100%={req_100pct_burst_ma:.1f} mA, "
                    f"88% PWM={req_pwm_burst_ma:.1f} mA)"
                )

    # Kill-switch uniqueness, exact (switch_id, domain), cut_rails, and exact isolated_signals
    kill_switches = intent.get("kill_switches", [])
    _check_unique(kill_switches, "switch_id", "electrical-intent.json kill_switches", errors)
    sw_by_domain = _check_unique(kill_switches, "domain", "electrical-intent.json kill_switches", errors)
    got_sw_keys = frozenset((sw.get("switch_id"), sw.get("domain")) for sw in kill_switches)
    exp_sw_keys = frozenset(EXPECTED_KILL_SWITCHES)
    if got_sw_keys != exp_sw_keys:
        errors.append(
            f"electrical-intent.json: kill_switches mismatch: "
            f"got={sorted(str(k) for k in got_sw_keys)}, expected={sorted(str(k) for k in exp_sw_keys)}"
        )

    for (sw_id, domain), (expected_rails, expected_iso) in EXPECTED_KILL_SWITCHES.items():
        sw = sw_by_domain.get(domain)
        if sw is None:
            continue
        got_rails = frozenset(sw.get("cut_rails", []))
        if len(sw.get("cut_rails", [])) != len(got_rails):
            errors.append(f"electrical-intent.json: kill_switch {sw_id} has duplicate cut_rails")
        if got_rails != expected_rails:
            errors.append(
                f"electrical-intent.json: kill_switch {sw_id} ({domain}) cut_rails "
                f"{sorted(got_rails)} != expected {sorted(expected_rails)}"
            )
        for rid in got_rails:
            if rid not in rails_by_id:
                errors.append(
                    f"electrical-intent.json: kill_switch {sw_id} references undefined rail {rid}"
                )
        iso_list = sw.get("isolated_signals", [])
        if len(iso_list) != len(set(iso_list)):
            errors.append(f"electrical-intent.json: kill_switch {sw_id} has duplicate isolated_signals")
        got_iso = frozenset(iso_list)
        if got_iso != expected_iso:
            errors.append(
                f"electrical-intent.json: kill_switch {sw_id} ({domain}) isolated_signals mismatch: "
                f"got={sorted(got_iso)}, expected={sorted(expected_iso)}"
            )
        if sw.get("unisolated_signals"):
            errors.append(
                f"electrical-intent.json: kill_switch {sw_id} ({domain}) has non-empty unisolated_signals "
                f"{sw['unisolated_signals']}"
            )
        if sw.get("ec_telemetry_readonly") is not True:
            errors.append(
                f"electrical-intent.json: kill_switch {sw_id} ({domain}) must have ec_telemetry_readonly=true"
            )

    # High-speed bus exact pairs across all 5 buses & global diff-pair net uniqueness
    buses = intent.get("high_speed_buses", [])
    buses_by_id = _check_unique(buses, "bus_id", "electrical-intent.json high_speed_buses", errors)
    if frozenset(buses_by_id) != frozenset(EXPECTED_HIGH_SPEED_BUS_PAIRS):
        errors.append(
            f"electrical-intent.json: high_speed_buses mismatch: "
            f"got={sorted(buses_by_id)}, expected={sorted(EXPECTED_HIGH_SPEED_BUS_PAIRS)}"
        )

    seen_diff_nets: set[str] = set()
    for bus in buses:
        bid = bus.get("bus_id", "?")
        pairs_raw = []
        for dp in bus.get("diff_pairs", []):
            np_name = dp.get("net_p", "")
            nn_name = dp.get("net_n", "")
            pairs_raw.append((np_name, nn_name))
            if np_name == nn_name:
                errors.append(f"electrical-intent.json: bus {bid} diff pair has identical net_p/net_n {np_name!r}")
            for net in (np_name, nn_name):
                if net in seen_diff_nets:
                    errors.append(f"electrical-intent.json: duplicate diff-pair net {net!r} in bus {bid}")
                seen_diff_nets.add(net)
        exp_bus = EXPECTED_HIGH_SPEED_BUS_PAIRS.get(bid)
        if exp_bus is not None:
            exp_proto, exp_z0, exp_skew, exp_uncoupled, exp_pairs = exp_bus
            z0 = _require_positive_number(
                bus.get("z0_ohm"), f"electrical-intent.json: bus {bid} z0_ohm", errors
            )
            skew = _require_positive_number(
                bus.get("max_skew_ps"), f"electrical-intent.json: bus {bid} max_skew_ps", errors
            )
            uncoupled = _require_positive_number(
                bus.get("max_uncoupled_mm"), f"electrical-intent.json: bus {bid} max_uncoupled_mm", errors
            )
            if (
                bus.get("protocol") != exp_proto
                or z0 is None
                or abs(z0 - exp_z0) > EPS
                or skew is None
                or abs(skew - exp_skew) > EPS
                or uncoupled is None
                or abs(uncoupled - exp_uncoupled) > EPS
                or len(pairs_raw) != len(set(pairs_raw))
                or frozenset(pairs_raw) != exp_pairs
            ):
                errors.append(
                    f"electrical-intent.json: bus {bid} mismatch: "
                    f"got=(proto={bus.get('protocol')}, z0={bus.get('z0_ohm')}, "
                    f"skew={bus.get('max_skew_ps')}, uncoupled={bus.get('max_uncoupled_mm')}, pairs={pairs_raw}), "
                    f"expected=(proto={exp_proto}, z0={exp_z0}, skew={exp_skew}, uncoupled={exp_uncoupled}, pairs={sorted(exp_pairs)})"
                )

    for bus_id, domain in (("cam_csi0", "camera"), ("bb_usb2", "cellular")):
        bus = buses_by_id.get(bus_id)
        sw = sw_by_domain.get(domain)
        if bus is not None and sw is not None:
            iso = set(sw.get("isolated_signals", []))
            for dp in bus.get("diff_pairs", []):
                for net in (dp["net_p"], dp["net_n"]):
                    if net not in iso:
                        errors.append(
                            f"electrical-intent.json: {bus_id} net {net} missing from {sw['switch_id']}.isolated_signals"
                        )

    # Exact 29 pinmux assignments backing both AP-to-RoT (U20) and EC-to-RoT (U11) SPI paths
    got_pm_list = [
        (
            pm.get("pad_id"),
            pm.get("peripheral"),
            pm.get("signal"),
            pm.get("bank_rail"),
            pm.get("peer_io_v"),
            pm.get("mux_mode"),
            pm.get("bus_id"),
            pm.get("i2c_addr_7bit"),
        )
        for pm in intent.get("pinmux_assignments", [])
    ]
    if len(got_pm_list) != len(set(got_pm_list)) or frozenset(got_pm_list) != EXPECTED_PINMUX_ASSIGNMENTS:
        missing = sorted(EXPECTED_PINMUX_ASSIGNMENTS - frozenset(got_pm_list), key=_safe_sort_key)
        extra = sorted(frozenset(got_pm_list) - EXPECTED_PINMUX_ASSIGNMENTS, key=_safe_sort_key)
        errors.append(f"electrical-intent.json: pinmux_assignments mismatch: missing={missing}, extra={extra}")

    # Physical-pin backing in truths/ for all 29 pinmux_assignments[] (controller + peer) and hardware chains
    def _has_truth_pin(
        hid: str,
        pin_id: str,
        pin_name: str,
        direction: str,
        domain: str,
        active_low: bool,
        required_mux: str | None = None,
        diff_pair_group: str | None = None,
        diff_polarity: str | None = None,
    ) -> bool:
        inst = inst_by_hid.get(hid)
        if inst is None:
            return False
        t_rec = truth_by_mpn.get(inst["mpn"])
        if t_rec is None:
            return False
        matches = [
            p
            for p in t_rec.get("pins", [])
            if p.get("pin_id") == pin_id
            and ("ball_coord" not in p or p.get("ball_coord") == pin_id)
            and (inst["mpn"] not in BGA_BALL_COORD_MPNS or p.get("ball_coord") == pin_id)
            and p.get("name") == pin_name
            and p.get("direction") == direction
            and p.get("power_domain") == domain
            and isinstance(p.get("active_low"), bool)
            and p.get("active_low") is active_low
            and (
                required_mux is None
                or (isinstance(p.get("mux_functions"), list) and required_mux in p["mux_functions"])
            )
            and (diff_pair_group is None or p.get("diff_pair_group") == diff_pair_group)
            and (diff_polarity is None or p.get("diff_polarity") == diff_polarity)
        ]
        return len(matches) == 1

    for pad_id, (ctrl_spec, peer_spec) in EXPECTED_PINMUX_PHYSICAL_PINS.items():
        c_hid, c_pid, c_name, c_dir, c_dom, c_al, c_mux = ctrl_spec
        p_hid, p_pid, p_name, p_dir, p_dom, p_al, p_mux = peer_spec
        if not _has_truth_pin(c_hid, c_pid, c_name, c_dir, c_dom, c_al, c_mux):
            errors.append(
                f"truths/: pinmux {pad_id} missing/mismatched controller pin "
                f"{c_hid}:{c_pid} ({c_name}, dir={c_dir}, dom={c_dom}, active_low={c_al}, mux={c_mux})"
            )
        if not _has_truth_pin(p_hid, p_pid, p_name, p_dir, p_dom, p_al, p_mux):
            errors.append(
                f"truths/: pinmux {pad_id} missing/mismatched peer pin "
                f"{p_hid}:{p_pid} ({p_name}, dir={p_dir}, dom={p_dom}, active_low={p_al}, mux={p_mux})"
            )

    for hid, pid, pname, pdir, pdom, pal in EXPECTED_HARDWARE_CHAIN_PINS:
        if not _has_truth_pin(hid, pid, pname, pdir, pdom, pal):
            errors.append(
                f"truths/: hardware chain missing/mismatched physical pin "
                f"{hid}:{pid} ({pname}, dir={pdir}, dom={pdom}, active_low={pal})"
            )

    for hid, pid, pname, pdir, pdom, pal, dgroup, dpol in EXPECTED_USB_DIFF_PINS:
        if not _has_truth_pin(hid, pid, pname, pdir, pdom, pal, diff_pair_group=dgroup, diff_polarity=dpol):
            errors.append(
                f"truths/: USB diff pair missing/mismatched pin {hid}:{pid} "
                f"({pname}, dir={pdir}, dom={pdom}, diff_pair_group={dgroup}, diff_polarity={dpol})"
            )

    # Remaining supply, ground, and special-function pins across all truths
    for mpn, pid, pname, pdir, pdom, pal in EXPECTED_SUPPLY_AND_SPECIAL_PINS:
        t_rec = truth_by_mpn.get(mpn)
        matches = (
            [
                p
                for p in t_rec.get("pins", [])
                if p.get("pin_id") == pid
                and (mpn not in BGA_BALL_COORD_MPNS or p.get("ball_coord") == pid)
                and p.get("name") == pname
                and p.get("direction") == pdir
                and p.get("power_domain") == pdom
                and isinstance(p.get("active_low"), bool)
                and p.get("active_low") is pal
            ]
            if t_rec is not None
            else []
        )
        if len(matches) != 1:
            errors.append(
                f"truths/: supply/special pin missing/mismatched {mpn}:{pid} "
                f"({pname}, dir={pdir}, dom={pdom}, active_low={pal})"
            )

    # Exact strapping_role locks across all 14 truths
    got_strappings: dict[tuple[str, str, str], Any] = {}
    for mpn, t_rec in sorted(truth_by_mpn.items()):
        for p in t_rec.get("pins", []):
            sr = p.get("strapping_role")
            if sr is not None:
                got_strappings[(mpn, p.get("pin_id", ""), p.get("name", ""))] = sr
    if got_strappings != EXPECTED_PIN_STRAPPING_ROLES:
        errors.append(
            f"truths/: strapping_role mismatch: "
            f"got={sorted(got_strappings.items(), key=_safe_sort_key)}, "
            f"expected={sorted(EXPECTED_PIN_STRAPPING_ROLES.items(), key=_safe_sort_key)}"
        )

    # Physical-pin abs_min_v / abs_max_v voltage validation across every pin of every truth
    sw_all_rails = sorted(
        {rid for (r_in, r_out, _) in EXPECTED_LOAD_SWITCH_PATHS.values() for rid in (r_in, r_out)}
    )
    for mpn, t_rec in sorted(truth_by_mpn.items()):
        for p in t_rec.get("pins", []):
            abs_min = _as_float(p.get("abs_min_v"))
            abs_max = _as_float(p.get("abs_max_v"))
            pid_s = p.get("pin_id")
            pname_s = p.get("name")
            if abs_min is None or abs_max is None or abs_min > EPS or abs_max <= abs_min + EPS:
                errors.append(
                    f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                    f"invalid abs voltage range [{p.get('abs_min_v')!r}, {p.get('abs_max_v')!r}]"
                )
                continue
            dom = p.get("power_domain", "")
            if dom == "VIN_SW":
                for r_sw_id in sw_all_rails:
                    r_obj = rails_by_id.get(r_sw_id)
                    r_bounds = _rail_v_bounds(r_obj) if r_obj is not None else None
                    if r_bounds is None:
                        continue
                    vmax = r_bounds[1]
                    if vmax > abs_max + EPS:
                        errors.append(
                            f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                            f"domain VIN_SW ({r_sw_id}) max voltage ({vmax:.3f} V) exceeds abs_max_v ({abs_max} V)"
                        )
            elif dom in rails_by_id:
                r_bounds = _rail_v_bounds(rails_by_id[dom])
                if r_bounds is not None:
                    vmax = r_bounds[1]
                    if vmax > abs_max + EPS:
                        errors.append(
                            f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                            f"domain {dom} max voltage ({vmax:.3f} V) exceeds abs_max_v ({abs_max} V)"
                        )
            elif dom in SPECIAL_PIN_DOMAIN_MAX_V:
                vmax = SPECIAL_PIN_DOMAIN_MAX_V[dom]
                if vmax > abs_max + EPS:
                    errors.append(
                        f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                        f"domain {dom} max voltage ({vmax:.3f} V) exceeds abs_max_v ({abs_max} V)"
                    )
            else:
                errors.append(
                    f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                    f"has unmapped power_domain {dom!r}"
                )
            sw_in_rail = PIN_SWITCHING_INPUT_RAIL.get((mpn, pid_s))
            if sw_in_rail is not None and sw_in_rail in rails_by_id:
                sw_bounds = _rail_v_bounds(rails_by_id[sw_in_rail])
                if sw_bounds is not None and sw_bounds[1] > abs_max + EPS:
                    errors.append(
                        f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                        f"switching node input rail {sw_in_rail} max voltage ({sw_bounds[1]:.3f} V) "
                        f"exceeds abs_max_v ({abs_max} V)"
                    )
            pin_min_v = PIN_SPECIFIC_MIN_ABS_MAX_V.get((mpn, pid_s))
            if pin_min_v is not None and pin_min_v > abs_max + EPS:
                errors.append(
                    f"truths/{mpn.lower()}.component-truth.json: pin {pid_s} ({pname_s}) "
                    f"pin-specific voltage ceiling ({pin_min_v:.3f} V) exceeds abs_max_v ({abs_max} V)"
                )

    return errors, part_paths, truth_paths


def validate_orch_report(report: dict[str, Any], report_schema: dict[str, Any]) -> list[str]:
    """Validate phone-orch report schema, verifier coverage, strict_failed, summary, and exact warnings."""
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    errs = sub_errs + validate_schemas.validate_instance(report, report_schema, report_schema)
    errs.extend(validate_schemas.check_report_subcodes(report, subcodes))
    if errs:
        return errs

    summary = report.get("summary", {})
    rep_errors = report.get("errors", [])
    warnings = report.get("warnings", [])

    if report.get("strict_failed") is not False:
        errs.append(f"expected strict_failed=false, got {report.get('strict_failed')!r}")
    if report.get("ok") is not True or summary.get("errors") != 0 or len(rep_errors) != 0:
        errs.append(f"expected ok=true and 0 errors, got summary={summary}, len(errors)={len(rep_errors)}")
    if summary.get("warnings") != len(warnings) or len(warnings) != len(EXPECTED_WARNINGS):
        errs.append(
            f"warning count mismatch: summary.warnings={summary.get('warnings')}, "
            f"len(warnings)={len(warnings)}, expected={len(EXPECTED_WARNINGS)}"
        )

    raw_verifiers = report.get("facts", {}).get("verifiers_run")
    if not isinstance(raw_verifiers, list) or not all(
        isinstance(v, str) and bool(v) for v in raw_verifiers
    ):
        errs.append(f"verifiers_run must be a list of non-empty strings, got {raw_verifiers!r}")
    else:
        got_verifiers = tuple(sorted(raw_verifiers))
        if got_verifiers != EXPECTED_VERIFIERS:
            errs.append(
                f"expected all 6 native verifiers {list(EXPECTED_VERIFIERS)}, got {list(got_verifiers)}"
            )

    got_warning_tuples: list[tuple[Any, Any, Any]] = []
    for idx, w in enumerate(warnings):
        for field in ("severity", "subcode", "target"):
            val = w.get(field)
            if not isinstance(val, str) or not val:
                errs.append(f"warning[{idx}] missing/invalid required field {field!r}: {val!r}")
        got_warning_tuples.append((w.get("severity"), w.get("subcode"), w.get("target")))

    if len(got_warning_tuples) != len(set(got_warning_tuples)):
        errs.append(f"duplicate warning entries found: {sorted(got_warning_tuples, key=_safe_sort_key)}")
    got_warning_set = frozenset(got_warning_tuples)
    if got_warning_set != EXPECTED_WARNINGS:
        missing = sorted(EXPECTED_WARNINGS - got_warning_set, key=_safe_sort_key)
        extra = sorted(got_warning_set - EXPECTED_WARNINGS, key=_safe_sort_key)
        errs.append(f"warning set mismatch: missing={missing}, extra={extra}")

    return errs


def _copy_bundle_to(dst: Path) -> None:
    (dst / "parts").mkdir(parents=True, exist_ok=True)
    (dst / "truths").mkdir(parents=True, exist_ok=True)
    for name in (
        "phone-budget.json",
        "mechanical-contract.json",
        "electrical-intent.json",
        "datasheet-manifest.json",
    ):
        (dst / name).write_bytes((BUNDLE_DIR / name).read_bytes())
    for p in (BUNDLE_DIR / "parts").glob("*.part-record.json"):
        (dst / "parts" / p.name).write_bytes(p.read_bytes())
    for t in (BUNDLE_DIR / "truths").glob("*.component-truth.json"):
        (dst / "truths" / t.name).write_bytes(t.read_bytes())


def _expect_rejected(
    failures: list[str], label: str, errs: list[str], token: str
) -> None:
    if not any(token in e for e in errs):
        failures.append(f"negative test {label} failed (expected {token!r}): got {errs}")


def run_negative_self_tests(good_report: dict[str, Any], report_schema: dict[str, Any]) -> list[str]:
    """Run 119 negative self-tests covering omissions, spoofing, topology, unified shared-rail/PWM/thermal/cap/voltage balance, pin/diff/strapping polarity semantics, bus/RF/FPC/clock/RoT/budget/blob policy locks, exporter finite-price guards, decoupling/sequencing/errata, and geometry completeness."""
    failures: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # 1. Omit tpd4e05u06dqar.part-record.json
        c1 = root / "c1"
        _copy_bundle_to(c1)
        (c1 / "parts" / "tpd4e05u06dqar.part-record.json").unlink()
        _expect_rejected(failures, "1 (missing part)", validate_bundle_dir(c1)[0], "TPD4E05U06DQAR")

        # 2. Mismatched electrical-intent.json source_sha256
        c2 = root / "c2"
        _copy_bundle_to(c2)
        i2 = json.loads((c2 / "electrical-intent.json").read_text(encoding="utf-8"))
        i2["source_sha256"] = "0" * 64
        (c2 / "electrical-intent.json").write_text(json.dumps(i2), encoding="utf-8")
        _expect_rejected(failures, "2 (bad source_sha256)", validate_bundle_dir(c2)[0], "source_sha256")

        # 3. Zero-padded datasheet_sha256 & placeholder table_ref
        c3 = root / "c3"
        _copy_bundle_to(c3)
        rk_p = c3 / "truths" / "rk3588s.component-truth.json"
        rk = json.loads(rk_p.read_text(encoding="utf-8"))
        fake_sha = "05798ab0a8b8" + "0" * 52
        rk["provenance"]["datasheet_sha256"] = fake_sha
        rk["pins"][0]["provenance"]["source_sha256"] = fake_sha
        rk["pins"][0]["provenance"]["table_ref"] = "preliminary placeholder"
        rk_p.write_text(json.dumps(rk), encoding="utf-8")
        e3 = validate_bundle_dir(c3)[0]
        _expect_rejected(failures, "3a (zero-padded)", e3, "zero-padded")
        _expect_rejected(failures, "3b (placeholder)", e3, "placeholder")

        # 4. Cross-part distributor snapshot SHA substituted into txu0304pwr datasheet_sha256
        c4 = root / "c4"
        _copy_bundle_to(c4)
        es_snap = json.loads((c4 / "parts" / "es8316.part-record.json").read_text(encoding="utf-8"))[
            "provenance"
        ]["snapshot_sha256"]
        tx_p = c4 / "truths" / "txu0304pwr.component-truth.json"
        tx = json.loads(tx_p.read_text(encoding="utf-8"))
        tx["provenance"]["datasheet_sha256"] = es_snap
        for pin in tx["pins"]:
            pin["provenance"]["source_sha256"] = es_snap
        tx_p.write_text(json.dumps(tx), encoding="utf-8")
        new_tx_sha = file_sha256(tx_p)
        i4 = json.loads((c4 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i4["instances"]:
            if inst["mpn"] == "TXU0304PWR":
                inst["truth_sha256"] = new_tx_sha
        (c4 / "electrical-intent.json").write_text(json.dumps(i4), encoding="utf-8")
        e4 = validate_bundle_dir(c4)[0]
        _expect_rejected(failures, "4a (cross-part snapshot)", e4, "snapshot_sha256")
        _expect_rejected(failures, "4b (manifest mismatch)", e4, "!= manifest")

        # 5. Remove U4 keepout
        c5 = root / "c5"
        _copy_bundle_to(c5)
        m5 = json.loads((c5 / "mechanical-contract.json").read_text(encoding="utf-8"))
        m5["keepouts_3d"] = [k for k in m5["keepouts_3d"] if k["refdes"] != "U4"]
        (c5 / "mechanical-contract.json").write_text(json.dumps(m5), encoding="utf-8")
        _expect_rejected(failures, "5 (missing U4 keepout)", validate_bundle_dir(c5)[0], "U4")

        # 6. Shift shield_pmic_power edge off U11
        c6 = root / "c6"
        _copy_bundle_to(c6)
        m6 = json.loads((c6 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for can in m6["emi_shield_cans"]:
            if can["id"] == "shield_pmic_power":
                can["bbox_mm"][3] = 16.0
        (c6 / "mechanical-contract.json").write_text(json.dumps(m6), encoding="utf-8")
        _expect_rejected(failures, "6 (shield clips U11)", validate_bundle_dir(c6)[0], "U11")

        # 7. Move mounting hole mh_tl inside U4 keepout
        c7 = root / "c7"
        _copy_bundle_to(c7)
        m7 = json.loads((c7 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for hole in m7["mounting_holes"]:
            if hole["id"] == "mh_tl":
                hole["center_mm"] = [-45.0, 10.0]
        (c7 / "mechanical-contract.json").write_text(json.dumps(m7), encoding="utf-8")
        _expect_rejected(failures, "7 (hole intersects U4)", validate_bundle_dir(c7)[0], "mh_tl")

        # 8. Replace U9 rail source_ref with nonexistent ghost.fake.U99
        c8 = root / "c8"
        _copy_bundle_to(c8)
        i8 = json.loads((c8 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i8["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["source_ref"] = "ghost.fake.U99"
        (c8 / "electrical-intent.json").write_text(json.dumps(i8), encoding="utf-8")
        _expect_rejected(failures, "8 (ghost source_ref)", validate_bundle_dir(c8)[0], "ghost.fake.U99")

        # 9. Feed U14 (VDD_MIC_1V8 1.8 V) from VDD_3V3_IO (3.3 V)
        c9 = root / "c9"
        _copy_bundle_to(c9)
        i9 = json.loads((c9 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i9["power_rails"]:
            if r["rail_id"] == "1V8_AON":
                r["sinks"] = [s for s in r["sinks"] if s != "power.sw_mic.U14"]
            elif r["rail_id"] == "VDD_3V3_IO":
                r["sinks"].append("power.sw_mic.U14")
        (c9 / "electrical-intent.json").write_text(json.dumps(i9), encoding="utf-8")
        _expect_rejected(failures, "9 (load-switch voltage mismatch)", validate_bundle_dir(c9)[0], "cannot pass")

        # 10. Replace camera cut_rails with VDD_WIFI_3V3 and rename cam_csi0 bus
        c10 = root / "c10"
        _copy_bundle_to(c10)
        i10 = json.loads((c10 / "electrical-intent.json").read_text(encoding="utf-8"))
        for sw in i10["kill_switches"]:
            if sw["domain"] == "camera":
                sw["cut_rails"] = ["VDD_WIFI_3V3"]
        for b in i10["high_speed_buses"]:
            if b["bus_id"] == "cam_csi0":
                b["bus_id"] = "renamed_csi"
        (c10 / "electrical-intent.json").write_text(json.dumps(i10), encoding="utf-8")
        e10 = validate_bundle_dir(c10)[0]
        _expect_rejected(failures, "10a (camera cut_rails)", e10, "kill_sw_cam")
        _expect_rejected(failures, "10b (missing cam_csi0)", e10, "high_speed_buses mismatch")

        # 11. Delete audio.mic_iso_sig.U12
        c11 = root / "c11"
        _copy_bundle_to(c11)
        i11 = json.loads((c11 / "electrical-intent.json").read_text(encoding="utf-8"))
        i11["instances"] = [x for x in i11["instances"] if x["refdes"] != "U12"]
        (c11 / "electrical-intent.json").write_text(json.dumps(i11), encoding="utf-8")
        _expect_rejected(failures, "11 (deleted U12)", validate_bundle_dir(c11)[0], "audio.mic_iso_sig.U12")

        # 13. Duplicate CSI clock pair replacing data pair
        c13 = root / "c13"
        _copy_bundle_to(c13)
        i13 = json.loads((c13 / "electrical-intent.json").read_text(encoding="utf-8"))
        for b in i13["high_speed_buses"]:
            if b["bus_id"] == "cam_csi0":
                b["diff_pairs"] = [
                    {"net_p": "CSI0_CLK_P", "net_n": "CSI0_CLK_N"},
                    {"net_p": "CSI0_CLK_P", "net_n": "CSI0_CLK_N"},
                ]
        (c13 / "electrical-intent.json").write_text(json.dumps(i13), encoding="utf-8")
        _expect_rejected(failures, "13 (dup CSI clk pair)", validate_bundle_dir(c13)[0], "bus cam_csi0 mismatch")

        # 14. Cross-pair CSI clock and data negative nets
        c14 = root / "c14"
        _copy_bundle_to(c14)
        i14 = json.loads((c14 / "electrical-intent.json").read_text(encoding="utf-8"))
        for b in i14["high_speed_buses"]:
            if b["bus_id"] == "cam_csi0":
                b["diff_pairs"] = [
                    {"net_p": "CSI0_CLK_P", "net_n": "CSI0_D0_N"},
                    {"net_p": "CSI0_D0_P", "net_n": "CSI0_CLK_N"},
                ]
        (c14 / "electrical-intent.json").write_text(json.dumps(i14), encoding="utf-8")
        _expect_rejected(failures, "14 (cross-pair CSI swap)", validate_bundle_dir(c14)[0], "bus cam_csi0 mismatch")

        # 15. Additional camera kill switch cutting Wi-Fi
        c15 = root / "c15"
        _copy_bundle_to(c15)
        i15 = json.loads((c15 / "electrical-intent.json").read_text(encoding="utf-8"))
        i15["kill_switches"].append(
            {
                "switch_id": "kill_sw_cam_extra",
                "domain": "camera",
                "cut_rails": ["VDD_WIFI_3V3"],
                "isolated_signals": [],
                "unisolated_signals": [],
                "ec_telemetry_readonly": True,
            }
        )
        (c15 / "electrical-intent.json").write_text(json.dumps(i15), encoding="utf-8")
        _expect_rejected(failures, "15 (extra cam switch)", validate_bundle_dir(c15)[0], "duplicate domain camera")

        # 16. Remove MICBIAS from kill_sw_mic isolated_signals
        c16 = root / "c16"
        _copy_bundle_to(c16)
        i16 = json.loads((c16 / "electrical-intent.json").read_text(encoding="utf-8"))
        for sw in i16["kill_switches"]:
            if sw["domain"] == "microphone":
                sw["isolated_signals"] = [s for s in sw["isolated_signals"] if s != "MICBIAS"]
        (c16 / "electrical-intent.json").write_text(json.dumps(i16), encoding="utf-8")
        _expect_rejected(failures, "16 (missing MICBIAS)", validate_bundle_dir(c16)[0], "MICBIAS")

        # 17. Swap U14/U17 output sources
        c17 = root / "c17"
        _copy_bundle_to(c17)
        i17 = json.loads((c17 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i17["power_rails"]:
            if r["rail_id"] == "VDD_MIC_1V8":
                r["source_ref"] = "power.sw_gnss.U17"
            elif r["rail_id"] == "VDD_GNSS_1V8":
                r["source_ref"] = "power.sw_mic.U14"
        (c17 / "electrical-intent.json").write_text(json.dumps(i17), encoding="utf-8")
        _expect_rejected(failures, "17 (swapped U14/U17)", validate_bundle_dir(c17)[0], "power.sw_mic.U14 path")

        # 18. Zero VDD_CAM_2V8_PRE load despite 350 mA downstream burst
        c18 = root / "c18"
        _copy_bundle_to(c18)
        i18 = json.loads((c18 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i18["power_rails"]:
            if r["rail_id"] == "VDD_CAM_2V8_PRE":
                r["load_ma_steady"] = 0.0
                r["load_ma_burst"] = 0.0
        (c18 / "electrical-intent.json").write_text(json.dumps(i18), encoding="utf-8")
        _expect_rejected(failures, "18 (zero upstream cam load)", validate_bundle_dir(c18)[0], "VDD_CAM_2V8_PRE burst load")

        # 19. Remove U18 from 1V8_AON sinks
        c19 = root / "c19"
        _copy_bundle_to(c19)
        i19 = json.loads((c19 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i19["power_rails"]:
            if r["rail_id"] == "1V8_AON":
                r["sinks"] = [s for s in r["sinks"] if s != "security.rst_gate.U18"]
        (c19 / "electrical-intent.json").write_text(json.dumps(i19), encoding="utf-8")
        _expect_rejected(failures, "19 (U18 missing supply)", validate_bundle_dir(c19)[0], "security.rst_gate.U18")

        # 20. Remove U19 from VDD_3V3_IO sinks
        c20 = root / "c20"
        _copy_bundle_to(c20)
        i20 = json.loads((c20 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i20["power_rails"]:
            if r["rail_id"] == "VDD_3V3_IO":
                r["sinks"] = [s for s in r["sinks"] if s != "audio.mic_iso_bias.U19"]
        (c20 / "electrical-intent.json").write_text(json.dumps(i20), encoding="utf-8")
        _expect_rejected(failures, "20 (U19 missing supply)", validate_bundle_dir(c20)[0], "audio.mic_iso_bias.U19")

        # 21. Duplicate a power rail (1V8_AON)
        c21 = root / "c21"
        _copy_bundle_to(c21)
        i21 = json.loads((c21 / "electrical-intent.json").read_text(encoding="utf-8"))
        dup_rail = copy.deepcopy(next(r for r in i21["power_rails"] if r["rail_id"] == "1V8_AON"))
        i21["power_rails"].append(dup_rail)
        (c21 / "electrical-intent.json").write_text(json.dumps(i21), encoding="utf-8")
        _expect_rejected(failures, "21 (duplicate rail)", validate_bundle_dir(c21)[0], "duplicate rail_id 1V8_AON")

        # 22. Identical overlapping XYZ keepout boxes labeled opposite layers
        c22 = root / "c22"
        _copy_bundle_to(c22)
        m22 = json.loads((c22 / "mechanical-contract.json").read_text(encoding="utf-8"))
        dup_box = copy.deepcopy(next(k for k in m22["keepouts_3d"] if k["refdes"] == "U5"))
        dup_box["refdes"] = "U5_DUP"
        dup_box["layer"] = "bottom"
        m22["keepouts_3d"].append(dup_box)
        (c22 / "mechanical-contract.json").write_text(json.dumps(m22), encoding="utf-8")
        e22 = validate_bundle_dir(c22)[0]
        _expect_rejected(failures, "22a (cross-layer overlap)", e22, "overlap in 3D")
        _expect_rejected(failures, "22b (invalid bottom Z)", e22, "bottom keepout U5_DUP")

        # 23. Delete companion_documents from datasheet-manifest.json
        c23 = root / "c23"
        _copy_bundle_to(c23)
        dm23 = json.loads((c23 / "datasheet-manifest.json").read_text(encoding="utf-8"))
        for doc in dm23["documents"]:
            if doc["mpn"] == "MIKROE-6559":
                doc.pop("companion_documents", None)
        (c23 / "datasheet-manifest.json").write_text(json.dumps(dm23), encoding="utf-8")
        _expect_rejected(failures, "23 (deleted companion_documents)", validate_bundle_dir(c23)[0], "companion_documents")

        # 25. U1 supply shortfall (set both core rails explicitly so test is split-independent)
        c25 = root / "c25"
        _copy_bundle_to(c25)
        i25 = json.loads((c25 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i25["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["load_ma_steady"] = 1000.0
                r["load_ma_burst"] = 2000.0
            elif r["rail_id"] == "VDD_CPU_BIG_0V85":
                r["load_ma_steady"] = 1000.0
                r["load_ma_burst"] = 2500.0
        (c25 / "electrical-intent.json").write_text(json.dumps(i25), encoding="utf-8")
        e25 = validate_bundle_dir(c25)[0]
        _expect_rejected(failures, "25 (U1 supply shortfall)", e25, "ap.core.U1 core burst demand")

        # 26. U4 burst power mismatch
        c26 = root / "c26"
        _copy_bundle_to(c26)
        i26 = json.loads((c26 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i26["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["load_ma_burst"] = 220.0
        (c26 / "electrical-intent.json").write_text(json.dumps(i26), encoding="utf-8")
        _expect_rejected(failures, "26 (U4 burst mismatch)", validate_bundle_dir(c26)[0], "U4 burst power")

        # 27. U5 thermal loss under-allocation
        c27 = root / "c27"
        _copy_bundle_to(c27)
        i27 = json.loads((c27 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i27["instances"]:
            if inst["hierarchical_id"] == "power.pmic.U5":
                inst["power_mw_burst"] = 420.0
        (c27 / "electrical-intent.json").write_text(json.dumps(i27), encoding="utf-8")
        _expect_rejected(failures, "27 (U5 thermal loss)", validate_bundle_dir(c27)[0], "U5 thermal power_mw_burst")

        # 28. Kill-switch bypasses & invalid rail source
        c28 = root / "c28"
        _copy_bundle_to(c28)
        i28 = json.loads((c28 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i28["power_rails"]:
            if r["rail_id"] == "VDD_3V3_IO":
                r["sinks"].extend(["radio.baseband.U4", "radio.wifi_hdr.J5"])
            elif r["rail_id"] == "VSYS_NVDC":
                r["source_ref"] = "security.rst_gate.U18"
        (c28 / "electrical-intent.json").write_text(json.dumps(i28), encoding="utf-8")
        e28 = validate_bundle_dir(c28)[0]
        _expect_rejected(failures, "28a (VDD_3V3_IO bypass)", e28, "rail VDD_3V3_IO topology mismatch")
        _expect_rejected(failures, "28b (VSYS_NVDC U18 source)", e28, "rail VSYS_NVDC topology mismatch")

        # 29. Cleared pinmux_assignments while retaining link_ap_rot_spi
        c29 = root / "c29"
        _copy_bundle_to(c29)
        i29 = json.loads((c29 / "electrical-intent.json").read_text(encoding="utf-8"))
        i29["pinmux_assignments"] = []
        (c29 / "electrical-intent.json").write_text(json.dumps(i29), encoding="utf-8")
        _expect_rejected(failures, "29 (cleared pinmux)", validate_bundle_dir(c29)[0], "pinmux_assignments mismatch")

        # 30. Move RK806S-5 VCCIO from pin 20 to pin 66
        c30 = root / "c30"
        _copy_bundle_to(c30)
        p30 = c30 / "truths" / "rk806s-5.component-truth.json"
        r30 = json.loads(p30.read_text(encoding="utf-8"))
        for pin in r30["pins"]:
            if pin["name"] == "VCCIO":
                pin["pin_id"] = "66"
        p30.write_text(json.dumps(r30), encoding="utf-8")
        _expect_rejected(failures, "30 (VCCIO moved)", validate_bundle_dir(c30)[0], "VCCIO (pin 20)")

        # 31. Remove all RK806S-5 power_in pins
        c31 = root / "c31"
        _copy_bundle_to(c31)
        p31 = c31 / "truths" / "rk806s-5.component-truth.json"
        r31 = json.loads(p31.read_text(encoding="utf-8"))
        r31["pins"] = [pin for pin in r31["pins"] if pin["direction"] != "power_in"]
        p31.write_text(json.dumps(r31), encoding="utf-8")
        _expect_rejected(failures, "31 (missing U5 power_in)", validate_bundle_dir(c31)[0], "power_in pin 21 VCCA")

        # 32. Duplicate RK806S-5 pin and power_rails entry
        c32 = root / "c32"
        _copy_bundle_to(c32)
        p32 = c32 / "truths" / "rk806s-5.component-truth.json"
        r32 = json.loads(p32.read_text(encoding="utf-8"))
        r32["pins"].append(copy.deepcopy(r32["pins"][0]))
        if r32.get("power_rails"):
            r32["power_rails"].append(copy.deepcopy(r32["power_rails"][0]))
        p32.write_text(json.dumps(r32), encoding="utf-8")
        e32 = validate_bundle_dir(c32)[0]
        _expect_rejected(failures, "32a (dup truth pin)", e32, "duplicate pin_id")
        _expect_rejected(failures, "32b (dup truth rail)", e32, "duplicate name VSYS_NVDC")

        # 33. Duplicate clock_harmonics_mhz source_id
        c33 = root / "c33"
        _copy_bundle_to(c33)
        i33 = json.loads((c33 / "electrical-intent.json").read_text(encoding="utf-8"))
        i33["clock_harmonics_mhz"].append(copy.deepcopy(i33["clock_harmonics_mhz"][0]))
        (c33 / "electrical-intent.json").write_text(json.dumps(i33), encoding="utf-8")
        _expect_rejected(failures, "33 (dup clk harmonic)", validate_bundle_dir(c33)[0], "duplicate source_id")

        # 34. Change BUCK6 sequencing delay from 2.0 ms to 0.0 ms
        c34 = root / "c34"
        _copy_bundle_to(c34)
        i34 = json.loads((c34 / "electrical-intent.json").read_text(encoding="utf-8"))
        for edge in i34["sequencing_edges"]:
            if edge["to_rail"] == "VDD_CAM_2V8_PRE":
                edge["delay_ms"] = 0.0
        (c34 / "electrical-intent.json").write_text(json.dumps(i34), encoding="utf-8")
        _expect_rejected(failures, "34 (BUCK6 delay=0)", validate_bundle_dir(c34)[0], "sequencing_edges mismatch")

        # 35. Invented isolated signal & renamed BB_USB_DM
        c35 = root / "c35"
        _copy_bundle_to(c35)
        i35 = json.loads((c35 / "electrical-intent.json").read_text(encoding="utf-8"))
        for sw in i35["kill_switches"]:
            if sw["domain"] == "cellular":
                sw["isolated_signals"].append("INVENTED_SIG")
        for b in i35["high_speed_buses"]:
            if b["bus_id"] == "bb_usb2":
                b["diff_pairs"][0]["net_n"] = "BB_USB_DM_RENAMED"
        (c35 / "electrical-intent.json").write_text(json.dumps(i35), encoding="utf-8")
        e35 = validate_bundle_dir(c35)[0]
        _expect_rejected(failures, "35a (invented iso sig)", e35, "isolated_signals mismatch")
        _expect_rejected(failures, "35b (renamed BB_USB_DM)", e35, "bus bb_usb2 mismatch")

        # 36. Move U1 outside PCB outline
        c36 = root / "c36"
        _copy_bundle_to(c36)
        m36 = json.loads((c36 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for k in m36["keepouts_3d"]:
            if k["refdes"] == "U1":
                k["bbox_mm"] = [100.0, 100.0, 0.0, 124.0, 124.0, 12.0]
        (c36 / "mechanical-contract.json").write_text(json.dumps(m36), encoding="utf-8")
        _expect_rejected(failures, "36 (U1 outside PCB)", validate_bundle_dir(c36)[0], "outside board_outline_mm")

        # 37. Expand shield_pmic_power through unrelated U1
        c37 = root / "c37"
        _copy_bundle_to(c37)
        m37 = json.loads((c37 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for can in m37["emi_shield_cans"]:
            if can["id"] == "shield_pmic_power":
                can["bbox_mm"][4] = 10.0
        (c37 / "mechanical-contract.json").write_text(json.dumps(m37), encoding="utf-8")
        _expect_rejected(failures, "37 (shield overlaps U1)", validate_bundle_dir(c37)[0], "overlaps non-member keepout U1")

        # 38. Change primary manifest or truth revision independently to Rev 0
        c38a = root / "c38a"
        _copy_bundle_to(c38a)
        dm38 = json.loads((c38a / "datasheet-manifest.json").read_text(encoding="utf-8"))
        for doc in dm38["documents"]:
            if doc["mpn"] == "RK806S-5":
                doc["revision"] = "Rev 0"
        (c38a / "datasheet-manifest.json").write_text(json.dumps(dm38), encoding="utf-8")
        _expect_rejected(failures, "38a (manifest Rev 0)", validate_bundle_dir(c38a)[0], "metadata mismatch")

        c38b = root / "c38b"
        _copy_bundle_to(c38b)
        p38 = c38b / "truths" / "rk806s-5.component-truth.json"
        r38 = json.loads(p38.read_text(encoding="utf-8"))
        r38["provenance"]["revision"] = "Rev 0"
        p38.write_text(json.dumps(r38), encoding="utf-8")
        _expect_rejected(failures, "38b (truth Rev 0)", validate_bundle_dir(c38b)[0], "revision 'Rev 0'")

        # 39. Reassign original 8650fe5 D1 UUID
        c39 = root / "c39"
        _copy_bundle_to(c39)
        i39 = json.loads((c39 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i39["instances"]:
            if inst["hierarchical_id"] == "usb.esd.D1":
                inst["uuid"] = "4a010000-0000-5000-8000-000000000099"
        (c39 / "electrical-intent.json").write_text(json.dumps(i39), encoding="utf-8")
        _expect_rejected(failures, "39 (reassigned D1 UUID)", validate_bundle_dir(c39)[0], "locked original")

        # 41. Remove ap.core.U1 from 1V8_AON sinks
        c41 = root / "c41"
        _copy_bundle_to(c41)
        i41 = json.loads((c41 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i41["power_rails"]:
            if r["rail_id"] == "1V8_AON":
                r["sinks"] = [s for s in r["sinks"] if s != "ap.core.U1"]
        (c41 / "electrical-intent.json").write_text(json.dumps(i41), encoding="utf-8")
        _expect_rejected(failures, "41 (U1 missing 1V8_AON)", validate_bundle_dir(c41)[0], "ap.core.U1")

        # 42. Inflate VDD_WIFI_3V3 burst to 680 mA starving direct VDD_3V3_IO ICs
        c42 = root / "c42"
        _copy_bundle_to(c42)
        i42 = json.loads((c42 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i42["power_rails"]:
            if r["rail_id"] == "VDD_WIFI_3V3":
                r["load_ma_burst"] = 680.0
        (c42 / "electrical-intent.json").write_text(json.dumps(i42), encoding="utf-8")
        _expect_rejected(
            failures,
            "42 (shared-rail VDD_3V3_IO starved)",
            validate_bundle_dir(c42)[0],
            "shared rail VDD_3V3_IO aggregate burst load",
        )

        # 43. Lower VSYS_NVDC burst to 4380 mA (passes 100% duty 4378.8 mA, fails 88% PWM 4525.2 mA)
        c43 = root / "c43"
        _copy_bundle_to(c43)
        i43 = json.loads((c43 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i43["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r["load_ma_burst"] = 4380.0
        (c43 / "electrical-intent.json").write_text(json.dumps(i43), encoding="utf-8")
        _expect_rejected(
            failures,
            "43 (VSYS_NVDC 4380 mA PWM shortfall)",
            validate_bundle_dir(c43)[0],
            "88% PWM=",
        )

        # 44. Delete RK3588S SPI0 balls and TXU0304 OE pin 8 (with synced truth_sha256)
        c44 = root / "c44"
        _copy_bundle_to(c44)
        rk44_p = c44 / "truths" / "rk3588s.component-truth.json"
        rk44 = json.loads(rk44_p.read_text(encoding="utf-8"))
        rk44["pins"] = [p for p in rk44["pins"] if p["pin_id"] not in {"M37", "M38", "G39", "M39"}]
        rk44_p.write_text(json.dumps(rk44), encoding="utf-8")
        tx44_p = c44 / "truths" / "txu0304pwr.component-truth.json"
        tx44 = json.loads(tx44_p.read_text(encoding="utf-8"))
        tx44["pins"] = [p for p in tx44["pins"] if p["pin_id"] != "8"]
        tx44_p.write_text(json.dumps(tx44), encoding="utf-8")
        i44 = json.loads((c44 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i44["instances"]:
            if inst["mpn"] == "RK3588S":
                inst["truth_sha256"] = file_sha256(rk44_p)
            elif inst["mpn"] == "TXU0304PWR":
                inst["truth_sha256"] = file_sha256(tx44_p)
        (c44 / "electrical-intent.json").write_text(json.dumps(i44), encoding="utf-8")
        e44 = validate_bundle_dir(c44)[0]
        _expect_rejected(failures, "44a (missing RK3588S SPI0 pin)", e44, "AP_M37_SPI0_CLK_M2")
        _expect_rejected(failures, "44b (missing TXU0304 OE pin)", e44, "EC_PB1_ROT_EC_OE")

        # 45. Delete STM32 PB1/PB2 and RK806S SPI/RESETB pins (with synced truth_sha256)
        c45 = root / "c45"
        _copy_bundle_to(c45)
        st45_p = c45 / "truths" / "stm32u575rit6.component-truth.json"
        st45 = json.loads(st45_p.read_text(encoding="utf-8"))
        st45["pins"] = [p for p in st45["pins"] if p["pin_id"] not in {"27", "28"}]
        st45_p.write_text(json.dumps(st45), encoding="utf-8")
        rk5_p = c45 / "truths" / "rk806s-5.component-truth.json"
        rk5 = json.loads(rk5_p.read_text(encoding="utf-8"))
        rk5["pins"] = [p for p in rk5["pins"] if p["pin_id"] not in {"15", "16", "17", "18", "40"}]
        rk5_p.write_text(json.dumps(rk5), encoding="utf-8")
        i45 = json.loads((c45 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i45["instances"]:
            if inst["mpn"] == "STM32U575RIT6":
                inst["truth_sha256"] = file_sha256(st45_p)
            elif inst["mpn"] == "RK806S-5":
                inst["truth_sha256"] = file_sha256(rk5_p)
        (c45 / "electrical-intent.json").write_text(json.dumps(i45), encoding="utf-8")
        e45 = validate_bundle_dir(c45)[0]
        _expect_rejected(failures, "45a (missing STM32 PB1/PB2)", e45, "EC_PB1_ROT_EC_OE")
        _expect_rejected(failures, "45b (missing RK806S SPI)", e45, "AP_Y39_SPI2_CLK_M2")
        _expect_rejected(failures, "45c (missing RK806S RESETB)", e45, "power.pmic.U5:40 (RESETB")

        # 46. Zero U6 and U9 thermal powers
        c46 = root / "c46"
        _copy_bundle_to(c46)
        i46 = json.loads((c46 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i46["instances"]:
            if inst["hierarchical_id"] in {"power.charger.U6", "power.bb_buck.U9"}:
                inst["power_mw_sustained"] = 0.0
                inst["power_mw_burst"] = 0.0
        (c46 / "electrical-intent.json").write_text(json.dumps(i46), encoding="utf-8")
        e46 = validate_bundle_dir(c46)[0]
        _expect_rejected(failures, "46a (zero U6 thermal)", e46, "U6 thermal power_mw_burst")
        _expect_rejected(failures, "46b (zero U9 thermal)", e46, "U9 thermal power_mw_burst")

        # 47. Lower VCC_3V3_BB burst to 300 mA and U4 burst to 990 mW
        c47 = root / "c47"
        _copy_bundle_to(c47)
        i47 = json.loads((c47 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i47["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["load_ma_burst"] = 300.0
        for inst in i47["instances"]:
            if inst["hierarchical_id"] == "radio.baseband.U4":
                inst["power_mw_burst"] = 990.0
        (c47 / "electrical-intent.json").write_text(json.dumps(i47), encoding="utf-8")
        _expect_rejected(failures, "47 (LTE burst < 1200 mA)", validate_bundle_dir(c47)[0], "LTE burst floor")

        # 48. Concave notch in board_outline_mm cutting through U1
        c48 = root / "c48"
        _copy_bundle_to(c48)
        m48 = json.loads((c48 / "mechanical-contract.json").read_text(encoding="utf-8"))
        m48["board_outline_mm"]["outer_polygon"] = [
            [-75.0, -50.0],
            [75.0, -50.0],
            [75.0, 50.0],
            [10.0, 50.0],
            [10.0, 0.0],
            [-10.0, 0.0],
            [-10.0, 50.0],
            [-75.0, 50.0],
        ]
        (c48 / "mechanical-contract.json").write_text(json.dumps(m48), encoding="utf-8")
        _expect_rejected(
            failures,
            "48 (concave notch board outline)",
            validate_bundle_dir(c48)[0],
            "board_outline_mm.outer_polygon mismatch",
        )

        # 49. Expand shield_pmic_power x_min to -27.0 intersecting shield_baseband_zone (x_max=-26.0)
        c49 = root / "c49"
        _copy_bundle_to(c49)
        m49 = json.loads((c49 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for can in m49["emi_shield_cans"]:
            if can["id"] == "shield_pmic_power":
                can["bbox_mm"][0] = -27.0
        (c49 / "mechanical-contract.json").write_text(json.dumps(m49), encoding="utf-8")
        _expect_rejected(
            failures,
            "49 (overlapping shields)",
            validate_bundle_dir(c49)[0],
            "shields shield_pmic_power and shield_baseband_zone overlap in 3D",
        )

        # 50. Lower VDD_LOGIC_0V75 burst to 2500 mA with explicit core/1V8_AON baseline (no cross-subsidy)
        c50 = root / "c50"
        _copy_bundle_to(c50)
        i50 = json.loads((c50 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i50["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["load_ma_burst"] = 2500.0
            elif r["rail_id"] == "VDD_CPU_BIG_0V85":
                r["load_ma_burst"] = 3000.0
            elif r["rail_id"] == "1V8_AON":
                r["load_ma_burst"] = 400.0
        (c50 / "electrical-intent.json").write_text(json.dumps(i50), encoding="utf-8")
        _expect_rejected(
            failures,
            "50 (1V8_AON cannot subsidize U1 core)",
            validate_bundle_dir(c50)[0],
            "ap.core.U1 core burst demand",
        )

        # Helper to sync a mutated truth file's SHA into electrical-intent.json
        def _sync_truth_sha(case_dir: Path, mpn: str, truth_path: Path) -> None:
            digest = file_sha256(truth_path)
            intent_p = case_dir / "electrical-intent.json"
            intent_obj = json.loads(intent_p.read_text(encoding="utf-8"))
            for inst in intent_obj["instances"]:
                if inst["mpn"] == mpn:
                    inst["truth_sha256"] = digest
            intent_p.write_text(json.dumps(intent_obj), encoding="utf-8")

        # 51. Pin semantics mutations (swapped peer IDs, deleted U4 USB, wrong direction/mux, inverted OE polarity)
        c51 = root / "c51"
        _copy_bundle_to(c51)
        u2_p = c51 / "truths" / "mikroe-6559.component-truth.json"
        u2 = json.loads(u2_p.read_text(encoding="utf-8"))
        for pin in u2["pins"]:
            if pin["name"] == "SPI_SDO":
                pin["pin_id"] = "6"
            elif pin["name"] == "SPI_SDI":
                pin["pin_id"] = "5"
        u2_p.write_text(json.dumps(u2), encoding="utf-8")
        _sync_truth_sha(c51, "MIKROE-6559", u2_p)

        u8_p = c51 / "truths" / "es8316.component-truth.json"
        u8 = json.loads(u8_p.read_text(encoding="utf-8"))
        for pin in u8["pins"]:
            if pin["name"] == "CCLK":
                pin["pin_id"] = "32"
            elif pin["name"] == "CDATA":
                pin["pin_id"] = "1"
        u8_p.write_text(json.dumps(u8), encoding="utf-8")
        _sync_truth_sha(c51, "ES8316", u8_p)

        u4_p = c51 / "truths" / "eg25ggb-minipcie.component-truth.json"
        u4 = json.loads(u4_p.read_text(encoding="utf-8"))
        u4["pins"] = [pin for pin in u4["pins"] if pin["pin_id"] not in {"36", "38"}]
        u4_p.write_text(json.dumps(u4), encoding="utf-8")
        _sync_truth_sha(c51, "EG25GGB-MINIPCIE", u4_p)

        u3_p = c51 / "truths" / "stm32u575rit6.component-truth.json"
        u3 = json.loads(u3_p.read_text(encoding="utf-8"))
        for pin in u3["pins"]:
            if pin["name"] == "PA5":
                pin["direction"] = "input"
                pin["mux_functions"] = ["AF0_GPIO"]
        u3_p.write_text(json.dumps(u3), encoding="utf-8")
        _sync_truth_sha(c51, "STM32U575RIT6", u3_p)

        tx_p51 = c51 / "truths" / "txu0304pwr.component-truth.json"
        tx51 = json.loads(tx_p51.read_text(encoding="utf-8"))
        for pin in tx51["pins"]:
            if pin["pin_id"] == "8":
                pin["active_low"] = True
        tx_p51.write_text(json.dumps(tx51), encoding="utf-8")
        _sync_truth_sha(c51, "TXU0304PWR", tx_p51)

        e51 = validate_bundle_dir(c51)[0]
        _expect_rejected(failures, "51a (swapped U2 SDI/SDO)", e51, "XLAT_B2Y_SPI_MOSI")
        _expect_rejected(failures, "51b (swapped U8 CCLK/CDATA)", e51, "AP_N41_I2C3_SCL_M0")
        _expect_rejected(failures, "51c (missing U4 USB pins)", e51, "radio.baseband.U4:36")
        _expect_rejected(failures, "51d (PA5 input/AF0_GPIO)", e51, "EC_PA5_SPI1_SCK")
        _expect_rejected(failures, "51e (TXU0304 OE active_low=True)", e51, "EC_PB1_ROT_EC_OE")

        # 52. Omit U1 power_mw_burst (and both fields) while dropping VDD_LOGIC_0V75 burst to 1300 mA
        c52a = root / "c52a"
        _copy_bundle_to(c52a)
        i52a = json.loads((c52a / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i52a["instances"]:
            if inst["hierarchical_id"] == "ap.core.U1":
                inst.pop("power_mw_burst", None)
        for r in i52a["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["load_ma_burst"] = 1300.0
        (c52a / "electrical-intent.json").write_text(json.dumps(i52a), encoding="utf-8")
        e52a = validate_bundle_dir(c52a)[0]
        _expect_rejected(failures, "52a (omitted U1 burst)", e52a, "ap.core.U1.power_mw_burst")
        _expect_rejected(failures, "52b (U1 core burst floor)", e52a, "ap.core.U1 core burst demand")

        c52b = root / "c52b"
        _copy_bundle_to(c52b)
        i52b = json.loads((c52b / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i52b["instances"]:
            if inst["hierarchical_id"] == "ap.core.U1":
                inst.pop("power_mw_sustained", None)
                inst.pop("power_mw_burst", None)
        (c52b / "electrical-intent.json").write_text(json.dumps(i52b), encoding="utf-8")
        _expect_rejected(failures, "52c (omitted both U1 powers)", validate_bundle_dir(c52b)[0], "ap.core.U1.power_mw_sustained")

        # 53. Reduce VCC_3V3_BB.i_rated_ma from 6000 to 1500 mA (< Quectel §3.5 3500 mA floor)
        c53 = root / "c53"
        _copy_bundle_to(c53)
        i53 = json.loads((c53 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i53["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["i_rated_ma"] = 1500.0
        (c53 / "electrical-intent.json").write_text(json.dumps(i53), encoding="utf-8")
        _expect_rejected(failures, "53 (VCC_3V3_BB i_rated < 3500)", validate_bundle_dir(c53)[0], "hardware rating floor")

        # 54. Remove optional i_typ_ma from RK3588S and BQ25890RTWR 1V8_AON truth rails (no KeyError)
        c54 = root / "c54"
        _copy_bundle_to(c54)
        rk54_p = c54 / "truths" / "rk3588s.component-truth.json"
        rk54 = json.loads(rk54_p.read_text(encoding="utf-8"))
        for pr in rk54["power_rails"]:
            if pr["name"] == "1V8_AON":
                pr.pop("i_typ_ma", None)
        rk54_p.write_text(json.dumps(rk54), encoding="utf-8")
        _sync_truth_sha(c54, "RK3588S", rk54_p)
        bq54_p = c54 / "truths" / "bq25890rtwr.component-truth.json"
        bq54 = json.loads(bq54_p.read_text(encoding="utf-8"))
        for pr in bq54["power_rails"]:
            if pr["name"] == "1V8_AON":
                pr.pop("i_typ_ma", None)
        bq54_p.write_text(json.dumps(bq54), encoding="utf-8")
        _sync_truth_sha(c54, "BQ25890RTWR", bq54_p)
        e54 = validate_bundle_dir(c54)[0]
        _expect_rejected(failures, "54a (RK3588S missing i_typ_ma)", e54, "rk3588s.component-truth.json 1V8_AON.i_typ_ma")
        _expect_rejected(failures, "54b (BQ25890 missing i_typ_ma)", e54, "bq25890rtwr.component-truth.json 1V8_AON.i_typ_ma")

        # 56. Move mounting hole mh_bl to [-20, -32] crossing shield_pmic_power perimeter
        c56 = root / "c56"
        _copy_bundle_to(c56)
        m56 = json.loads((c56 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for hole in m56["mounting_holes"]:
            if hole["id"] == "mh_bl":
                hole["center_mm"] = [-20.0, -32.0]
        (c56 / "mechanical-contract.json").write_text(json.dumps(m56), encoding="utf-8")
        _expect_rejected(
            failures,
            "56 (hole intersects shield)",
            validate_bundle_dir(c56)[0],
            "mounting hole mh_bl intersects shield shield_pmic_power",
        )

        # 57. Flip U4 W_DISABLE_N active_low=False and zero U4 VCC_3V3_BB i_max_ma (57a, schema-valid), plus popped i_max_ma (57b, schema-invalid)
        c57a = root / "c57a"
        _copy_bundle_to(c57a)
        u4_57a_p = c57a / "truths" / "eg25ggb-minipcie.component-truth.json"
        u4_57a = json.loads(u4_57a_p.read_text(encoding="utf-8"))
        for pin in u4_57a["pins"]:
            if pin["pin_id"] == "20":
                pin["active_low"] = False
        for pr in u4_57a["power_rails"]:
            if pr["name"] == "VCC_3V3_BB":
                pr["i_max_ma"] = 0.0
        u4_57a_p.write_text(json.dumps(u4_57a), encoding="utf-8")
        _sync_truth_sha(c57a, "EG25GGB-MINIPCIE", u4_57a_p)
        e57a = validate_bundle_dir(c57a)[0]
        _expect_rejected(failures, "57a1 (U4 W_DISABLE_N polarity)", e57a, "radio.baseband.U4:20")
        _expect_rejected(failures, "57a2 (U4 zero i_max_ma)", e57a, "eg25ggb-minipcie.component-truth.json VCC_3V3_BB.i_max_ma")

        c57b = root / "c57b"
        _copy_bundle_to(c57b)
        u4_57b_p = c57b / "truths" / "eg25ggb-minipcie.component-truth.json"
        u4_57b = json.loads(u4_57b_p.read_text(encoding="utf-8"))
        for pr in u4_57b["power_rails"]:
            if pr["name"] == "VCC_3V3_BB":
                pr.pop("i_max_ma", None)
        u4_57b_p.write_text(json.dumps(u4_57b), encoding="utf-8")
        _sync_truth_sha(c57b, "EG25GGB-MINIPCIE", u4_57b_p)
        e57b = validate_bundle_dir(c57b)[0]
        _expect_rejected(failures, "57b (U4 missing i_max_ma schema error)", e57b, "i_max_ma")

        # 58. Shrink U1 power_mw_burst to 1000 mW while dropping VDD_LOGIC_0V75 burst to 1300 mA
        c58 = root / "c58"
        _copy_bundle_to(c58)
        i58 = json.loads((c58 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i58["instances"]:
            if inst["hierarchical_id"] == "ap.core.U1":
                inst["power_mw_burst"] = 1000.0
        for r in i58["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["load_ma_burst"] = 1300.0
        (c58 / "electrical-intent.json").write_text(json.dumps(i58), encoding="utf-8")
        _expect_rejected(failures, "58 (shrunk U1 burst floor)", validate_bundle_dir(c58)[0], "core burst floor")

        # 59. Raise VCC_3V3_BB burst to 1250 mA and U4 burst to 4125 mW (> assumed 1200 mA LTE-only cap)
        c59 = root / "c59"
        _copy_bundle_to(c59)
        i59 = json.loads((c59 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i59["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["load_ma_burst"] = 1250.0
        for inst in i59["instances"]:
            if inst["hierarchical_id"] == "radio.baseband.U4":
                inst["power_mw_burst"] = 4125.0
        (c59 / "electrical-intent.json").write_text(json.dumps(i59), encoding="utf-8")
        _expect_rejected(failures, "59 (LTE burst > 1200 mA cap)", validate_bundle_dir(c59)[0], "assumed LTE-only design cap")

        # 60. Reverse USB diff_polarity on U4 (36/38) and U10 (1/2) and corrupt U1 AV6 diff_pair_group
        c60 = root / "c60"
        _copy_bundle_to(c60)
        u4_60_p = c60 / "truths" / "eg25ggb-minipcie.component-truth.json"
        u4_60 = json.loads(u4_60_p.read_text(encoding="utf-8"))
        for pin in u4_60["pins"]:
            if pin["pin_id"] == "36":
                pin["diff_polarity"] = "P"
            elif pin["pin_id"] == "38":
                pin["diff_polarity"] = "N"
        u4_60_p.write_text(json.dumps(u4_60), encoding="utf-8")
        _sync_truth_sha(c60, "EG25GGB-MINIPCIE", u4_60_p)

        u10_60_p = c60 / "truths" / "ts3usb221arser.component-truth.json"
        u10_60 = json.loads(u10_60_p.read_text(encoding="utf-8"))
        for pin in u10_60["pins"]:
            if pin["pin_id"] == "1":
                pin["diff_polarity"] = "N"
            elif pin["pin_id"] == "2":
                pin["diff_polarity"] = "P"
        u10_60_p.write_text(json.dumps(u10_60), encoding="utf-8")
        _sync_truth_sha(c60, "TS3USB221ARSER", u10_60_p)

        u1_60_p = c60 / "truths" / "rk3588s.component-truth.json"
        u1_60 = json.loads(u1_60_p.read_text(encoding="utf-8"))
        for pin in u1_60["pins"]:
            if pin["pin_id"] == "AV6":
                pin["diff_pair_group"] = "WRONG_USB2"
        u1_60_p.write_text(json.dumps(u1_60), encoding="utf-8")
        _sync_truth_sha(c60, "RK3588S", u1_60_p)

        e60 = validate_bundle_dir(c60)[0]
        _expect_rejected(failures, "60a (U4 USB polarity swap)", e60, "USB diff pair missing/mismatched pin radio.baseband.U4:36")
        _expect_rejected(failures, "60b (U10 USB polarity swap)", e60, "USB diff pair missing/mismatched pin radio.bb_usb_iso.U10:1")
        _expect_rejected(failures, "60c (U1 USB diff group mismatch)", e60, "USB diff pair missing/mismatched pin ap.core.U1:AV6")

        # 61. Coincident mounting holes (mh_bl moved onto mh_br)
        c61 = root / "c61"
        _copy_bundle_to(c61)
        m61 = json.loads((c61 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for hole in m61["mounting_holes"]:
            if hole["id"] == "mh_bl":
                hole["center_mm"] = [70.0, -45.0]
        (c61 / "mechanical-contract.json").write_text(json.dumps(m61), encoding="utf-8")
        _expect_rejected(
            failures,
            "61 (coincident mounting holes)",
            validate_bundle_dir(c61)[0],
            "mounting holes mh_bl and mh_br overlap/violate keepout clearance",
        )

        # 62. Lower VCC_3V3_BB steady load to 120 mA (< EG25-G 220 mA typical steady floor)
        c62 = root / "c62"
        _copy_bundle_to(c62)
        i62 = json.loads((c62 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i62["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["load_ma_steady"] = 120.0
        (c62 / "electrical-intent.json").write_text(json.dumps(i62), encoding="utf-8")
        _expect_rejected(failures, "62 (VCC_3V3_BB steady < 220 mA)", validate_bundle_dir(c62)[0], "baseband steady floor")

        # 63. Raise VCC_3V3_BB v_nom_v to 3.36 V and U4 burst power to 4032 mW (bypassing mA-only cap)
        c63 = root / "c63"
        _copy_bundle_to(c63)
        i63 = json.loads((c63 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i63["power_rails"]:
            if r["rail_id"] == "VCC_3V3_BB":
                r["v_nom_v"] = 3.36
        for inst in i63["instances"]:
            if inst["hierarchical_id"] == "radio.baseband.U4":
                inst["power_mw_burst"] = 4032.0
        (c63 / "electrical-intent.json").write_text(json.dumps(i63), encoding="utf-8")
        e63 = validate_bundle_dir(c63)[0]
        _expect_rejected(failures, "63a (VCC_3V3_BB v_nom_v=3.36)", e63, "rail VCC_3V3_BB v_nom_v")
        _expect_rejected(failures, "63b (U4 burst power > 3960 mW)", e63, "assumed LTE burst power cap")

        # 64. Remove mh_tr from mounting_holes and rf_keepout_gnss from antenna_keepouts
        c64 = root / "c64"
        _copy_bundle_to(c64)
        m64 = json.loads((c64 / "mechanical-contract.json").read_text(encoding="utf-8"))
        m64["mounting_holes"] = [h for h in m64["mounting_holes"] if h["id"] != "mh_tr"]
        m64["antenna_keepouts"] = [a for a in m64["antenna_keepouts"] if a["id"] != "rf_keepout_gnss"]
        (c64 / "mechanical-contract.json").write_text(json.dumps(m64), encoding="utf-8")
        e64 = validate_bundle_dir(c64)[0]
        _expect_rejected(failures, "64a (missing mh_tr)", e64, "mounting_holes mismatch")
        _expect_rejected(failures, "64b (missing rf_keepout_gnss)", e64, "antenna_keepouts mismatch")

        # 65. Delete link_ap_baseband_usb (65a) and change its bus_type to uart (65b)
        c65a = root / "c65a"
        _copy_bundle_to(c65a)
        i65a = json.loads((c65a / "electrical-intent.json").read_text(encoding="utf-8"))
        i65a["bus_links"] = [lk for lk in i65a["bus_links"] if lk["link_id"] != "link_ap_baseband_usb"]
        (c65a / "electrical-intent.json").write_text(json.dumps(i65a), encoding="utf-8")
        _expect_rejected(failures, "65a (deleted baseband usb link)", validate_bundle_dir(c65a)[0], "bus_links mismatch")

        c65b = root / "c65b"
        _copy_bundle_to(c65b)
        i65b = json.loads((c65b / "electrical-intent.json").read_text(encoding="utf-8"))
        for lk in i65b["bus_links"]:
            if lk["link_id"] == "link_ap_baseband_usb":
                lk["bus_type"] = "uart"
        (c65b / "electrical-intent.json").write_text(json.dumps(i65b), encoding="utf-8")
        _expect_rejected(failures, "65b (baseband link changed to uart)", validate_bundle_dir(c65b)[0], "bus_links mismatch")

        # 66. Remove all rf_chains (66a) and assign nonexistent GNSS endpoints (66b)
        c66a = root / "c66a"
        _copy_bundle_to(c66a)
        i66a = json.loads((c66a / "electrical-intent.json").read_text(encoding="utf-8"))
        i66a["rf_chains"] = []
        (c66a / "electrical-intent.json").write_text(json.dumps(i66a), encoding="utf-8")
        _expect_rejected(failures, "66a (empty rf_chains)", validate_bundle_dir(c66a)[0], "rf_chains mismatch")

        c66b = root / "c66b"
        _copy_bundle_to(c66b)
        i66b = json.loads((c66b / "electrical-intent.json").read_text(encoding="utf-8"))
        for ch in i66b["rf_chains"]:
            if ch["chain_id"] == "rf_gnss_rx":
                ch["radio_ref"] = "radio.fake.J99"
                ch["antenna_id"] = "ant_fake_gnss"
        (c66b / "electrical-intent.json").write_text(json.dumps(i66b), encoding="utf-8")
        e66b = validate_bundle_dir(c66b)[0]
        _expect_rejected(failures, "66b (fake GNSS radio_ref)", e66b, "does not exist in instances[]")
        _expect_rejected(failures, "66c (fake GNSS antenna_id)", e66b, "missing from external_datums[]")

        # 67. Redirect camera FPC route fpc_csi0 to battery.pack.BT1
        c67 = root / "c67"
        _copy_bundle_to(c67)
        m67 = json.loads((c67 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for fpc in m67["fpc_routes"]:
            if fpc["id"] == "fpc_csi0":
                fpc["to_ref"] = "battery.pack.BT1"
        (c67 / "mechanical-contract.json").write_text(json.dumps(m67), encoding="utf-8")
        _expect_rejected(failures, "67 (fpc_csi0 redirected to battery)", validate_bundle_dir(c67)[0], "fpc_route fpc_csi0 endpoints")

        # 68. Delete clk_ap_24m and set rot_boot_chain.boot_flash_layer to outer
        c68 = root / "c68"
        _copy_bundle_to(c68)
        i68 = json.loads((c68 / "electrical-intent.json").read_text(encoding="utf-8"))
        i68["clock_harmonics_mhz"] = [c for c in i68["clock_harmonics_mhz"] if c["source_id"] != "clk_ap_24m"]
        i68["rot_boot_chain"]["boot_flash_layer"] = "outer"
        (c68 / "electrical-intent.json").write_text(json.dumps(i68), encoding="utf-8")
        e68 = validate_bundle_dir(c68)[0]
        _expect_rejected(failures, "68a (missing clk_ap_24m)", e68, "clock_harmonics_mhz mismatch")
        _expect_rejected(failures, "68b (rot_boot_chain outer layer)", e68, "rot_boot_chain mismatch")

        # Helper to refresh electrical-intent.json source_sha256 after mutating phone-budget.json
        def _sync_budget_sha(case_dir: Path) -> None:
            b_sha = file_sha256(case_dir / "phone-budget.json")
            ip = case_dir / "electrical-intent.json"
            obj = json.loads(ip.read_text(encoding="utf-8"))
            obj["source_sha256"] = b_sha
            ip.write_text(json.dumps(obj), encoding="utf-8")

        # 69. Security policy drift (with refreshed source_sha256): leak=5000 uA, missing cellular, AP O4
        c69 = root / "c69"
        _copy_bundle_to(c69)
        b69 = json.loads((c69 / "phone-budget.json").read_text(encoding="utf-8"))
        b69["security_policy"]["max_killswitch_leak_ua"] = 5000.0
        b69["security_policy"]["required_kill_switches"] = [
            s for s in b69["security_policy"]["required_kill_switches"] if s != "cellular"
        ]
        b69["security_policy"]["max_openness_tier"]["application_processor"] = "O4"
        (c69 / "phone-budget.json").write_text(json.dumps(b69), encoding="utf-8")
        _sync_budget_sha(c69)
        e69 = validate_bundle_dir(c69)[0]
        _expect_rejected(failures, "69a (leak 5000 uA)", e69, "max_killswitch_leak_ua")
        _expect_rejected(failures, "69b (missing cellular kill switch)", e69, "required_kill_switches mismatch")
        _expect_rejected(failures, "69c (AP openness O4)", e69, "max_openness_tier mismatch")

        # 70. DDR blob promoted to runtime B2 AND waiver raised to B2 (both SHAs refreshed)
        c70 = root / "c70"
        _copy_bundle_to(c70)
        rk70_p = c70 / "truths" / "rk3588s.component-truth.json"
        rk70 = json.loads(rk70_p.read_text(encoding="utf-8"))
        for b in rk70["openness"]["blobs"]:
            if b["name"].startswith("rk3588_ddr_"):
                b["severity"] = "B2"
                b["execution_stage"] = "runtime_isolated_coprocessor"
        rk70_p.write_text(json.dumps(rk70), encoding="utf-8")
        _sync_truth_sha(c70, "RK3588S", rk70_p)
        b70 = json.loads((c70 / "phone-budget.json").read_text(encoding="utf-8"))
        for exc in b70["security_policy"]["allowed_blob_exceptions"]:
            if exc["blob_name_pattern"] == "rk3588_ddr_*":
                exc["max_severity"] = "B2"
        (c70 / "phone-budget.json").write_text(json.dumps(b70), encoding="utf-8")
        _sync_budget_sha(c70)
        e70 = validate_bundle_dir(c70)[0]
        _expect_rejected(failures, "70a (DDR waiver raised to B2)", e70, "allowed_blob_exceptions mismatch")
        _expect_rejected(failures, "70b (DDR blob runtime B2)", e70, "openness.blobs policy mismatch")

        # 71. Remove gnss_l1 (71a) and keep only lte_low_band (71b) in budget rf_bands (SHA refreshed)
        c71a = root / "c71a"
        _copy_bundle_to(c71a)
        b71a = json.loads((c71a / "phone-budget.json").read_text(encoding="utf-8"))
        b71a["rf_bands"] = [rb for rb in b71a["rf_bands"] if rb["band_id"] != "gnss_l1"]
        (c71a / "phone-budget.json").write_text(json.dumps(b71a), encoding="utf-8")
        _sync_budget_sha(c71a)
        e71a = validate_bundle_dir(c71a)[0]
        _expect_rejected(failures, "71a (missing gnss_l1 rf_band)", e71a, "rf_bands mismatch")
        _expect_rejected(failures, "71a2 (gnss chain band missing)", e71a, "band 'gnss_l1' missing from phone-budget.json rf_bands[]")

        c71b = root / "c71b"
        _copy_bundle_to(c71b)
        b71b = json.loads((c71b / "phone-budget.json").read_text(encoding="utf-8"))
        b71b["rf_bands"] = [rb for rb in b71b["rf_bands"] if rb["band_id"] == "lte_low_band"]
        (c71b / "phone-budget.json").write_text(json.dumps(b71b), encoding="utf-8")
        _sync_budget_sha(c71b)
        e71b = validate_bundle_dir(c71b)[0]
        _expect_rejected(failures, "71b (only lte_low_band)", e71b, "band 'lte_mid_high_band' missing from phone-budget.json rf_bands[]")

        # 72. Mutate thermal skin limit to 60 C and battery.replaceable to False (SHA refreshed)
        c72 = root / "c72"
        _copy_bundle_to(c72)
        b72 = json.loads((c72 / "phone-budget.json").read_text(encoding="utf-8"))
        b72["thermal_limits"]["skin_max_degc"] = 60.0
        b72["battery"]["replaceable"] = False
        (c72 / "phone-budget.json").write_text(json.dumps(b72), encoding="utf-8")
        _sync_budget_sha(c72)
        e72 = validate_bundle_dir(c72)[0]
        _expect_rejected(failures, "72a (skin_max_degc=60)", e72, "thermal_limits mismatch")
        _expect_rejected(failures, "72b (battery replaceable=False)", e72, "battery mismatch")

        # 73. Mali firmware provenance drift + MIKROE-6559 openness tier drift (truth_sha256 refreshed)
        for suffix, field, bad_val in (
            ("73a (mali signed=False)", "signed", False),
            ("73b (mali target_unit)", "target_unit", "application_processor"),
            ("73c (mali license_spdx)", "license_spdx", "NOASSERTION"),
        ):
            c73 = root / f"c_{suffix[:3]}"
            _copy_bundle_to(c73)
            rk_p = c73 / "truths" / "rk3588s.component-truth.json"
            rk_obj = json.loads(rk_p.read_text(encoding="utf-8"))
            for b in rk_obj["openness"]["blobs"]:
                if b["name"] == "mali_csffw.bin":
                    b[field] = bad_val
            rk_p.write_text(json.dumps(rk_obj), encoding="utf-8")
            _sync_truth_sha(c73, "RK3588S", rk_p)
            _expect_rejected(failures, suffix, validate_bundle_dir(c73)[0], "openness.blobs policy mismatch")

        c73d = root / "c73d"
        _copy_bundle_to(c73d)
        mk_p = c73d / "truths" / "mikroe-6559.component-truth.json"
        mk_obj = json.loads(mk_p.read_text(encoding="utf-8"))
        mk_obj["openness"]["tier"] = "O2"
        mk_p.write_text(json.dumps(mk_obj), encoding="utf-8")
        _sync_truth_sha(c73d, "MIKROE-6559", mk_p)
        _expect_rejected(failures, "73d (MIKROE-6559 openness O2)", validate_bundle_dir(c73d)[0], "openness policy mismatch")

        # 74. Power profile numerical drift (source_sha256 refreshed)
        c74a = root / "c74a"
        _copy_bundle_to(c74a)
        b74a = json.loads((c74a / "phone-budget.json").read_text(encoding="utf-8"))
        for pr in b74a["power_profiles"]:
            if pr["state"] == "sustained_compute_burst":
                pr["peak_power_mw"] = 1.0
        (c74a / "phone-budget.json").write_text(json.dumps(b74a), encoding="utf-8")
        _sync_budget_sha(c74a)
        e74a = validate_bundle_dir(c74a)[0]
        _expect_rejected(failures, "74a1 (burst peak < avg)", e74a, "peak_power_mw")
        _expect_rejected(failures, "74a2 (burst profile tuple)", e74a, "power_profile sustained_compute_burst")

        c74b = root / "c74b"
        _copy_bundle_to(c74b)
        b74b = json.loads((c74b / "phone-budget.json").read_text(encoding="utf-8"))
        for pr in b74b["power_profiles"]:
            if pr["state"] == "deep_sleep_modem_killed":
                pr["min_runtime_hours"] = 0.001
        (c74b / "phone-budget.json").write_text(json.dumps(b74b), encoding="utf-8")
        _sync_budget_sha(c74b)
        _expect_rejected(
            failures, "74b (deep_sleep runtime 0.001 h)", validate_bundle_dir(c74b)[0], "power_profile deep_sleep_modem_killed"
        )

        # 75. Mass subsystems & z_stackup dimensional/tolerance drift (source_sha256 refreshed)
        c75a = root / "c75a"
        _copy_bundle_to(c75a)
        b75a = json.loads((c75a / "phone-budget.json").read_text(encoding="utf-8"))
        b75a["mass_budget"]["subsystems"] = [
            s for s in b75a["mass_budget"]["subsystems"] if s["name"] == "standoffs_headers_fasteners"
        ]
        (c75a / "phone-budget.json").write_text(json.dumps(b75a), encoding="utf-8")
        _sync_budget_sha(c75a)
        _expect_rejected(failures, "75a (removed 4 mass subsystems)", validate_bundle_dir(c75a)[0], "mass_budget.subsystems mismatch")

        c75b = root / "c75b"
        _copy_bundle_to(c75b)
        b75b = json.loads((c75b / "phone-budget.json").read_text(encoding="utf-8"))
        for ly in b75b["z_stackup"]:
            if ly["layer_id"] == "top_soc_heatsink_sockets":
                ly["nominal_mm"] = 0.1
        (c75b / "phone-budget.json").write_text(json.dumps(b75b), encoding="utf-8")
        _sync_budget_sha(c75b)
        _expect_rejected(
            failures, "75b (heatsink nominal 0.1 mm)", validate_bundle_dir(c75b)[0], "z_stackup layer top_soc_heatsink_sockets"
        )

        c75c = root / "c75c"
        _copy_bundle_to(c75c)
        b75c = json.loads((c75c / "phone-budget.json").read_text(encoding="utf-8"))
        for ly in b75c["z_stackup"]:
            if ly["layer_id"] == "pcb_6l_fr4":
                ly["tol_minus_mm"] = 10.0
        (c75c / "phone-budget.json").write_text(json.dumps(b75c), encoding="utf-8")
        _sync_budget_sha(c75c)
        _expect_rejected(failures, "75c (PCB tol_minus_mm 10 mm)", validate_bundle_dir(c75c)[0], "tol_minus_mm")

        # 76. Duplicate RF chain bands & duplicate antenna keepout banned_materials
        c76a = root / "c76a"
        _copy_bundle_to(c76a)
        i76a = json.loads((c76a / "electrical-intent.json").read_text(encoding="utf-8"))
        for ch in i76a["rf_chains"]:
            if ch["chain_id"] == "rf_lte_main":
                ch["bands"] = ["lte_low_band", "lte_low_band", "lte_mid_high_band"]
        (c76a / "electrical-intent.json").write_text(json.dumps(i76a), encoding="utf-8")
        _expect_rejected(failures, "76a (duplicate rf_chain band)", validate_bundle_dir(c76a)[0], "duplicate bands")

        c76b = root / "c76b"
        _copy_bundle_to(c76b)
        m76b = json.loads((c76b / "mechanical-contract.json").read_text(encoding="utf-8"))
        for ant in m76b["antenna_keepouts"]:
            if ant["id"] == "rf_keepout_lte":
                ant["banned_materials"].append("copper")
        (c76b / "mechanical-contract.json").write_text(json.dumps(m76b), encoding="utf-8")
        _expect_rejected(
            failures, "76b (duplicate antenna banned_materials)", validate_bundle_dir(c76b)[0], "duplicate banned_materials"
        )

        # 77. Instance trust_domain drift & high-speed bus impedance/skew relaxation
        c77a = root / "c77a"
        _copy_bundle_to(c77a)
        i77a = json.loads((c77a / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i77a["instances"]:
            if inst["hierarchical_id"] == "radio.baseband.U4":
                inst["trust_domain"] = "dom_ap"
        (c77a / "electrical-intent.json").write_text(json.dumps(i77a), encoding="utf-8")
        _expect_rejected(failures, "77a (U4 trust_domain moved to dom_ap)", validate_bundle_dir(c77a)[0], "instance mismatch")

        c77b = root / "c77b"
        _copy_bundle_to(c77b)
        i77b = json.loads((c77b / "electrical-intent.json").read_text(encoding="utf-8"))
        for bus in i77b["high_speed_buses"]:
            if bus["bus_id"] == "usbc_usb3":
                bus["z0_ohm"] = 1.0
                bus["max_skew_ps"] = 9999.0
        (c77b / "electrical-intent.json").write_text(json.dumps(i77b), encoding="utf-8")
        _expect_rejected(failures, "77b (usb3 z0/skew relaxed)", validate_bundle_dir(c77b)[0], "bus usbc_usb3 mismatch")

        # 78. EMI shield fence pitch, rail tolerance/IR drop, & external datum tolerance drift
        c78 = root / "c78"
        _copy_bundle_to(c78)
        m78 = json.loads((c78 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for can in m78["emi_shield_cans"]:
            if can["id"] == "shield_baseband_zone":
                can["grounded_fence_pitch_mm"] = 50.0
        for dat in m78["external_datums"]:
            if dat["id"] == "port_usb_c":
                dat["tolerance_mm"] = 50.0
        (c78 / "mechanical-contract.json").write_text(json.dumps(m78), encoding="utf-8")
        i78 = json.loads((c78 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i78["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["v_tol_pct"] = 40.0
                r["max_ir_drop_pct"] = 25.0
        (c78 / "electrical-intent.json").write_text(json.dumps(i78), encoding="utf-8")
        e78 = validate_bundle_dir(c78)[0]
        _expect_rejected(failures, "78a (shield fence pitch 50 mm)", e78, "grounded_fence_pitch_mm")
        _expect_rejected(failures, "78b (rail v_tol_pct 40%)", e78, "v_tol_pct")
        _expect_rejected(failures, "78c (rail max_ir_drop_pct 25%)", e78, "max_ir_drop_pct")
        _expect_rejected(failures, "78d (port_usb_c tolerance 50 mm)", e78, "external_datum port_usb_c")

        # 79. PCB cutout removing board beneath U1
        c79 = root / "c79"
        _copy_bundle_to(c79)
        m79 = json.loads((c79 / "mechanical-contract.json").read_text(encoding="utf-8"))
        m79["board_outline_mm"]["cutouts"] = [[[-14.0, -3.0], [-14.0, 23.0], [14.0, 23.0], [14.0, -3.0]]]
        (c79 / "mechanical-contract.json").write_text(json.dumps(m79), encoding="utf-8")
        _expect_rejected(failures, "79 (board_outline_mm cutouts)", validate_bundle_dir(c79)[0], "cutouts must be empty")

        # 80. Physical Z envelope exceeded by keepout, shield, and external datum independently
        for idx, (label, mut_fn, tok) in enumerate(
            (
                ("80a (keepout z_max=100)", lambda m: m["keepouts_3d"][0]["bbox_mm"].__setitem__(5, 100.0), "exceeds Z envelope"),
                ("80b (shield z_max=100)", lambda m: m["emi_shield_cans"][0]["bbox_mm"].__setitem__(5, 100.0), "exceeds Z envelope"),
                ("80c (datum z=100)", lambda m: m["external_datums"][0]["center_mm"].__setitem__(2, 100.0), "geometry/tolerance invalid"),
            )
        ):
            c80 = root / f"c80_{idx}"
            _copy_bundle_to(c80)
            m80 = json.loads((c80 / "mechanical-contract.json").read_text(encoding="utf-8"))
            mut_fn(m80)
            (c80 / "mechanical-contract.json").write_text(json.dumps(m80), encoding="utf-8")
            _expect_rejected(failures, label, validate_bundle_dir(c80)[0], tok)

        # 81. Antenna keepout abandoning LTE datum and overlapping Wi-Fi keepout
        c81 = root / "c81"
        _copy_bundle_to(c81)
        m81 = json.loads((c81 / "mechanical-contract.json").read_text(encoding="utf-8"))
        m81["antenna_keepouts"][0]["bbox_mm"] = [-11.0, 50.5, -2.0, 11.0, 58.5, 8.0]
        (c81 / "mechanical-contract.json").write_text(json.dumps(m81), encoding="utf-8")
        e81 = validate_bundle_dir(c81)[0]
        _expect_rejected(failures, "81a (antenna keepout overlap)", e81, "overlap in 3D")
        _expect_rejected(failures, "81b (antenna keepout misaligned)", e81, "misaligned with datum ant_sma_lte")

        # 82. BGA ball_coord conflict + security truth role mutations (hash-refreshed)
        c82a = root / "c82a"
        _copy_bundle_to(c82a)
        rk82_p = c82a / "truths" / "rk3588s.component-truth.json"
        rk82 = json.loads(rk82_p.read_text(encoding="utf-8"))
        rk82["pins"][0]["ball_coord"] = "A1"
        rk82_p.write_text(json.dumps(rk82), encoding="utf-8")
        _sync_truth_sha(c82a, "RK3588S", rk82_p)
        _expect_rejected(failures, "82a (RK3588S ball_coord A1)", validate_bundle_dir(c82a)[0], "ball_coord")

        for tag, fname, mpn in (
            ("82b (MIKROE-6559 role audio_codec)", "mikroe-6559.component-truth.json", "MIKROE-6559"),
            ("82c (STM32U575RIT6 role audio_codec)", "stm32u575rit6.component-truth.json", "STM32U575RIT6"),
        ):
            c82 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c82)
            tp = c82 / "truths" / fname
            tobj = json.loads(tp.read_text(encoding="utf-8"))
            tobj["role"] = "audio_codec"
            tp.write_text(json.dumps(tobj), encoding="utf-8")
            _sync_truth_sha(c82, mpn, tp)
            _expect_rejected(failures, tag, validate_bundle_dir(c82)[0], "role")

        # 83. Load-switch dissipation overflow, IC truth i_max_ma ceiling, and fabricated rail i_rated_ma
        c83 = root / "c83"
        _copy_bundle_to(c83)
        i83 = json.loads((c83 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i83["instances"]:
            if inst["hierarchical_id"] == "power.sw_cam1v2.U16":
                inst["power_mw_burst"] = 1000.0
            elif inst["hierarchical_id"] == "ec.ctrl.U3":
                inst["power_mw_burst"] = 200.0
        for r in i83["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r["i_rated_ma"] = 60000.0
        (c83 / "electrical-intent.json").write_text(json.dumps(i83), encoding="utf-8")
        e83 = validate_bundle_dir(c83)[0]
        _expect_rejected(failures, "83a (U16 upstream overload)", e83, "VDD_CAM_1V2_PRE aggregate burst load")
        _expect_rejected(failures, "83b (U16 dissipation ceiling)", e83, "pass-switch dissipation ceiling")
        _expect_rejected(failures, "83c (U3 truth ceiling)", e83, "ComponentTruth i_max_ma power ceiling")
        _expect_rejected(failures, "83d (VSYS_NVDC 60 A rating)", e83, "i_rated_ma")

        # 84. Camera FPC endpoint mismatch (legacy camera.conn.J4)
        c84 = root / "c84"
        _copy_bundle_to(c84)
        m84 = json.loads((c84 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for fpc in m84["fpc_routes"]:
            if fpc["id"] == "fpc_csi0":
                fpc["to_ref"] = "camera.conn.J4"
        (c84 / "mechanical-contract.json").write_text(json.dumps(m84), encoding="utf-8")
        e84 = validate_bundle_dir(c84)[0]
        _expect_rejected(failures, "84a (fpc_csi0 endpoint mismatch)", e84, "fpc_route fpc_csi0 endpoints")
        _expect_rejected(failures, "84b (fpc_csi0 missing instance)", e84, "to_ref camera.conn.J4 does not exist in instances[]")

        # 85. All 7 Codex P3 malformed-type probes must return structured errors (zero uncaught exceptions)
        p3_probes = (
            ("85a (rf_chains[0].bands=[{}])", "electrical-intent.json", lambda d: d["rf_chains"][0].__setitem__("bands", [{}]), False, None),
            ("85b (rf_chains[0].bands=None)", "electrical-intent.json", lambda d: d["rf_chains"][0].__setitem__("bands", None), False, None),
            ("85c (RK3588S license_spdx=[])", "truths/rk3588s.component-truth.json", lambda d: d["openness"]["blobs"][0].__setitem__("license_spdx", []), True, "RK3588S"),
            ("85d (instances[0].trust_domain={})", "electrical-intent.json", lambda d: d["instances"][0].__setitem__("trust_domain", {}), False, None),
            ("85e (assembly_sequence[0].insertion_axis=[])", "mechanical-contract.json", lambda d: d["assembly_sequence"][0].__setitem__("insertion_axis", []), False, None),
            ("85f (z_stackup[1].nominal_mm=None)", "phone-budget.json", lambda d: d["z_stackup"][1].__setitem__("nominal_mm", None), False, None),
            ("85g (RK3588S openness.blobs=None)", "truths/rk3588s.component-truth.json", lambda d: d["openness"].__setitem__("blobs", None), True, "RK3588S"),
        )
        for idx, (label, rel, mut_fn, is_truth, mpn) in enumerate(p3_probes):
            c85 = root / f"c85_{idx}"
            _copy_bundle_to(c85)
            target_p = c85 / rel
            obj = json.loads(target_p.read_text(encoding="utf-8"))
            mut_fn(obj)
            target_p.write_text(json.dumps(obj), encoding="utf-8")
            if is_truth and mpn is not None:
                _sync_truth_sha(c85, mpn, target_p)
            try:
                errs85 = validate_bundle_dir(c85)[0]
            except Exception as exc:  # noqa: BLE001
                failures.append(f"negative self-test {label} crashed with {type(exc).__name__}: {exc}")
                continue
            if not errs85:
                failures.append(f"negative self-test {label} was NOT rejected")

        # 86. Truncated JSON in phone-budget / datasheet-manifest & documents=null (structured errors)
        for label, rel, body, tok in (
            ("86a (truncated phone-budget.json)", "phone-budget.json", "{", "invalid JSON"),
            ("86b (truncated datasheet-manifest.json)", "datasheet-manifest.json", "{", "invalid JSON"),
            ("86c (manifest documents=null)", "datasheet-manifest.json", '{"documents": null}', "documents"),
        ):
            c86 = root / f"c_{label[:3]}"
            _copy_bundle_to(c86)
            (c86 / rel).write_text(body, encoding="utf-8")
            try:
                errs86 = validate_bundle_dir(c86)[0]
            except Exception as exc:  # noqa: BLE001
                failures.append(f"negative self-test {label} crashed with {type(exc).__name__}: {exc}")
                continue
            _expect_rejected(failures, label, errs86, tok)

        # 87. Missing, zero, renamed, or wrong-voltage ComponentTruth power_rails (hash-refreshed)
        c87a = root / "c87a"
        _copy_bundle_to(c87a)
        ts87a_p = c87a / "truths" / "ts3usb221arser.component-truth.json"
        ts87a = json.loads(ts87a_p.read_text(encoding="utf-8"))
        ts87a["power_rails"][0]["i_max_ma"] = 0.0
        ts87a_p.write_text(json.dumps(ts87a), encoding="utf-8")
        _sync_truth_sha(c87a, "TS3USB221ARSER", ts87a_p)
        i87a = json.loads((c87a / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i87a["instances"]:
            if inst["hierarchical_id"] == "radio.bb_usb_iso.U10":
                inst["power_mw_burst"] = 100.0
        (c87a / "electrical-intent.json").write_text(json.dumps(i87a), encoding="utf-8")
        _expect_rejected(failures, "87a (TS3USB221ARSER i_max_ma=0, U10=100 mW)", validate_bundle_dir(c87a)[0], "missing valid ComponentTruth")

        for tag, mut_fn, tok in (
            ("87b (empty power_rails)", lambda d: d.__setitem__("power_rails", []), "power_rails mismatch"),
            ("87c (renamed power_rail)", lambda d: d["power_rails"][0].__setitem__("name", "NOT_A_RAIL"), "power_rails mismatch"),
            ("87d (v_nom_v=120)", lambda d: d["power_rails"][0].__setitem__("v_nom_v", 120.0), "v_nom_v"),
        ):
            c87 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c87)
            tp = c87 / "truths" / "ts3usb221arser.component-truth.json"
            tobj = json.loads(tp.read_text(encoding="utf-8"))
            mut_fn(tobj)
            tp.write_text(json.dumps(tobj), encoding="utf-8")
            _sync_truth_sha(c87, "TS3USB221ARSER", tp)
            _expect_rejected(failures, tag, validate_bundle_dir(c87)[0], tok)

        # 88. Individual AP core rail ceiling & U5/U9 converter input current limits
        c88a = root / "c88a"
        _copy_bundle_to(c88a)
        i88a = json.loads((c88a / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i88a["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["load_ma_burst"] = 3280.0
            elif r["rail_id"] == "VDD_CPU_BIG_0V85":
                r["load_ma_burst"] = 2400.0
        (c88a / "electrical-intent.json").write_text(json.dumps(i88a), encoding="utf-8")
        _expect_rejected(failures, "88a (VDD_LOGIC_0V75 > 3200 mA)", validate_bundle_dir(c88a)[0], "exceeds RK3588S i_max_ma")

        for tag, fname, mpn, lim, tok in (
            ("88b (RK806S-5 i_max_ma=1500)", "rk806s-5.component-truth.json", "RK806S-5", 1500.0, "exceeds RK806S-5 VSYS_NVDC i_max_ma"),
            ("88c (TPS62A06DRLR i_max_ma=500)", "tps62a06drlr.component-truth.json", "TPS62A06DRLR", 500.0, "exceeds TPS62A06DRLR VSYS_NVDC i_max_ma"),
        ):
            c88 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c88)
            tp = c88 / "truths" / fname
            tobj = json.loads(tp.read_text(encoding="utf-8"))
            tobj["power_rails"][0]["i_max_ma"] = lim
            tp.write_text(json.dumps(tobj), encoding="utf-8")
            _sync_truth_sha(c88, mpn, tp)
            _expect_rejected(failures, tag, validate_bundle_dir(c88)[0], tok)

        # 89. Sustained load-switch floor, multi-rail sustained split, and tight shared-rail conservation
        c89a = root / "c89a"
        _copy_bundle_to(c89a)
        i89a = json.loads((c89a / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i89a["instances"]:
            if inst["hierarchical_id"] == "power.sw_wifi.U13":
                inst["power_mw_sustained"] = 0.001
        (c89a / "electrical-intent.json").write_text(json.dumps(i89a), encoding="utf-8")
        _expect_rejected(failures, "89a (U13 sustained < floor)", validate_bundle_dir(c89a)[0], "power_mw_sustained")

        c89b = root / "c89b"
        _copy_bundle_to(c89b)
        i89b = json.loads((c89b / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i89b["instances"]:
            if inst["hierarchical_id"] == "audio.codec.U8":
                inst["power_mw_sustained"] = 120.0
        (c89b / "electrical-intent.json").write_text(json.dumps(i89b), encoding="utf-8")
        es89b_p = c89b / "truths" / "es8316.component-truth.json"
        es89b = json.loads(es89b_p.read_text(encoding="utf-8"))
        es89b["power_rails"][0]["i_max_ma"] = 28.0
        es89b_p.write_text(json.dumps(es89b), encoding="utf-8")
        _sync_truth_sha(c89b, "ES8316", es89b_p)
        _expect_rejected(failures, "89b (U8 sustained share > 92.4 mW)", validate_bundle_dir(c89b)[0], "sustained share")

        c89c = root / "c89c"
        _copy_bundle_to(c89c)
        i89c = json.loads((c89c / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i89c["power_rails"]:
            if r["rail_id"] == "VDD_CAM_1V2_PRE":
                r["load_ma_steady"] = 60.0
        (c89c / "electrical-intent.json").write_text(json.dumps(i89c), encoding="utf-8")
        _expect_rejected(failures, "89c (VDD_CAM_1V2_PRE 60 mA deficit)", validate_bundle_dir(c89c)[0], "VDD_CAM_1V2_PRE aggregate steady load")

        # 90. Passive header and ESD instances must declare zero power
        for tag, hid, field in (
            ("90a (J6 burst=1000 mW)", "audio.mic_hdr.J6", "power_mw_burst"),
            ("90b (D1 sustained=1 mW)", "usb.esd.D1", "power_mw_sustained"),
        ):
            c90 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c90)
            i90 = json.loads((c90 / "electrical-intent.json").read_text(encoding="utf-8"))
            for inst in i90["instances"]:
                if inst["hierarchical_id"] == hid:
                    inst[field] = 1000.0 if field == "power_mw_burst" else 1.0
            (c90 / "electrical-intent.json").write_text(json.dumps(i90), encoding="utf-8")
            _expect_rejected(failures, tag, validate_bundle_dir(c90)[0], "must declare zero power")

        # 91. Datum aperture extremes, edge binding, and SMA Z-aperture coverage
        for tag, mut_fn, tok in (
            ("91a (usb_c aperture_h=20)", lambda m: m["external_datums"][0].__setitem__("aperture_mm", [9.4, 20.0]), "geometry/tolerance invalid"),
            ("91b (usb_c aperture_w=500)", lambda m: m["external_datums"][0].__setitem__("aperture_mm", [500.0, 3.6]), "geometry/tolerance invalid"),
            ("91c (usb_c moved interior)", lambda m: m["external_datums"][0].__setitem__("center_mm", [40.0, 0.0, 1.6]), "geometry/tolerance invalid"),
            ("91d (rf_keepout_lte thin Z)", lambda m: m["antenna_keepouts"][0].__setitem__("bbox_mm", [-56.0, 50.5, 2.99, -34.0, 58.5, 3.01]), "misaligned with datum ant_sma_lte"),
        ):
            c91 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c91)
            m91 = json.loads((c91 / "mechanical-contract.json").read_text(encoding="utf-8"))
            mut_fn(m91)
            (c91 / "mechanical-contract.json").write_text(json.dumps(m91), encoding="utf-8")
            _expect_rejected(failures, tag, validate_bundle_dir(c91)[0], tok)

        # 92. Inverted and zero-width connector keepouts
        for tag, x_max in (("92a (inverted J1 X)", -6.0), ("92b (zero-width J1 X)", -5.0)):
            c92 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c92)
            m92 = json.loads((c92 / "mechanical-contract.json").read_text(encoding="utf-8"))
            for k3 in m92["keepouts_3d"]:
                if k3["refdes"] == "J1":
                    k3["bbox_mm"] = [-5.0, -50.0, 0.0, x_max, -41.0, 3.6]
            (c92 / "mechanical-contract.json").write_text(json.dumps(m92), encoding="utf-8")
            _expect_rejected(failures, tag, validate_bundle_dir(c92)[0], "non-positive/inverted XY span")

        # 93. Unexpected switching_freq_mhz on pass-switch output rail
        c93 = root / "c93"
        _copy_bundle_to(c93)
        i93 = json.loads((c93 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i93["power_rails"]:
            if r["rail_id"] == "VDD_MIC_1V8":
                r["switching_freq_mhz"] = 0.99
        (c93 / "electrical-intent.json").write_text(json.dumps(i93), encoding="utf-8")
        _expect_rejected(failures, "93 (VDD_MIC_1V8 switching_freq_mhz)", validate_bundle_dir(c93)[0], "must not declare switching_freq_mhz")

        # 94. P3 uncaught-exception probes: missing aperture_mm, 1e200, 10**350, RK806S-5 empty power_rails
        c94a = root / "c94a"
        _copy_bundle_to(c94a)
        m94a = json.loads((c94a / "mechanical-contract.json").read_text(encoding="utf-8"))
        for d in m94a["external_datums"]:
            if d["id"] == "ant_sma_lte":
                d.pop("aperture_mm", None)
        (c94a / "mechanical-contract.json").write_text(json.dumps(m94a), encoding="utf-8")
        _expect_rejected(failures, "94a (missing ant_sma_lte.aperture_mm)", validate_bundle_dir(c94a)[0], "geometry/tolerance invalid")

        c94b = root / "c94b"
        _copy_bundle_to(c94b)
        i94b = json.loads((c94b / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i94b["power_rails"]:
            if r["rail_id"] == "VDD_WIFI_3V3":
                r["load_ma_burst"] = 1e200
        (c94b / "electrical-intent.json").write_text(json.dumps(i94b), encoding="utf-8")
        _expect_rejected(failures, "94b (VDD_WIFI_3V3 burst=1e200)", validate_bundle_dir(c94b)[0], "out of finite range")

        c94c = root / "c94c"
        _copy_bundle_to(c94c)
        i94c = json.loads((c94c / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i94c["power_rails"]:
            if r["rail_id"] == "1V8_AON":
                r["i_rated_ma"] = 10 ** 350
        (c94c / "electrical-intent.json").write_text(json.dumps(i94c), encoding="utf-8")
        _expect_rejected(failures, "94c (1V8_AON i_rated_ma=10**350)", validate_bundle_dir(c94c)[0], "out of finite range")

        c94d = root / "c94d"
        _copy_bundle_to(c94d)
        rk94d_p = c94d / "truths" / "rk806s-5.component-truth.json"
        rk94d = json.loads(rk94d_p.read_text(encoding="utf-8"))
        rk94d["power_rails"] = []
        rk94d_p.write_text(json.dumps(rk94d), encoding="utf-8")
        _sync_truth_sha(c94d, "RK806S-5", rk94d_p)
        _expect_rejected(failures, "94d (RK806S-5 empty power_rails)", validate_bundle_dir(c94d)[0], "power_rails mismatch")

        # 95. Load-switch truth input current ceilings (hash-refreshed)
        for tag, r_name, lim in (
            ("95a (U13 VDD_3V3_IO i_max=250)", "VDD_3V3_IO", 250.0),
            ("95b (U16 VDD_CAM_1V2_PRE i_max=100)", "VDD_CAM_1V2_PRE", 100.0),
        ):
            c95 = root / f"c_{tag[:3]}"
            _copy_bundle_to(c95)
            tp95 = c95 / "truths" / "tps22918dbvr.component-truth.json"
            t95 = json.loads(tp95.read_text(encoding="utf-8"))
            for pr in t95["power_rails"]:
                if pr["name"] == r_name:
                    pr["i_max_ma"] = lim
            tp95.write_text(json.dumps(t95), encoding="utf-8")
            _sync_truth_sha(c95, "TPS22918DBVR", tp95)
            _expect_rejected(failures, tag, validate_bundle_dir(c95)[0], "exceeds TPS22918DBVR")

        # 96. Low-VIN outside VSYS_NVDC tolerance window or converter operating window
        c96a = root / "c96a"
        _copy_bundle_to(c96a)
        i96a = json.loads((c96a / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i96a["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r["v_tol_pct"] = 1.0
        (c96a / "electrical-intent.json").write_text(json.dumps(i96a), encoding="utf-8")
        _expect_rejected(failures, "96a (VSYS_NVDC v_tol_pct=1.0)", validate_bundle_dir(c96a)[0], "does not enclose low-VIN")

        c96b = root / "c96b"
        _copy_bundle_to(c96b)
        tp96b = c96b / "truths" / "tps62a06drlr.component-truth.json"
        t96b = json.loads(tp96b.read_text(encoding="utf-8"))
        t96b["power_rails"][0]["v_min_v"] = 3.8
        tp96b.write_text(json.dumps(t96b), encoding="utf-8")
        _sync_truth_sha(c96b, "TPS62A06DRLR", tp96b)
        _expect_rejected(failures, "96b (TPS62A06DRLR v_min=3.8)", validate_bundle_dir(c96b)[0], "does not cover low-VIN")

        # 97. USB-C aperture missing J1 vertically
        c97 = root / "c97"
        _copy_bundle_to(c97)
        m97 = json.loads((c97 / "mechanical-contract.json").read_text(encoding="utf-8"))
        for d in m97["external_datums"]:
            if d["id"] == "port_usb_c":
                d["center_mm"] = [0.0, -50.0, 10.0]
        (c97 / "mechanical-contract.json").write_text(json.dumps(m97), encoding="utf-8")
        _expect_rejected(failures, "97 (port_usb_c Z=10 misses J1)", validate_bundle_dir(c97)[0], "port_usb_c misaligned with keepout J1")

        # 98. Same-face kill-switch collision & +z datum inside solid keepout U1
        c98a = root / "c98a"
        _copy_bundle_to(c98a)
        m98a = json.loads((c98a / "mechanical-contract.json").read_text(encoding="utf-8"))
        for d in m98a["external_datums"]:
            if d["id"] == "sw_kill_wifi_bt":
                d["center_mm"] = [-75.0, 20.0, 1.8]
        (c98a / "mechanical-contract.json").write_text(json.dumps(m98a), encoding="utf-8")
        _expect_rejected(failures, "98a (coincident kill switches)", validate_bundle_dir(c98a)[0], "overlap on face -x")

        c98b = root / "c98b"
        _copy_bundle_to(c98b)
        m98b = json.loads((c98b / "mechanical-contract.json").read_text(encoding="utf-8"))
        for d in m98b["external_datums"]:
            if d["id"] == "mic_hdr":
                d["center_mm"] = [0.0, 10.0, 2.0]
        (c98b / "mechanical-contract.json").write_text(json.dumps(m98b), encoding="utf-8")
        _expect_rejected(failures, "98b (mic_hdr inside U1)", validate_bundle_dir(c98b)[0], "intersects keepout U1")

        # 99. U9 declared thermal loss contradicting VSYS_NVDC balance (explicit 4800 mA baseline)
        c99 = root / "c99"
        _copy_bundle_to(c99)
        i99 = json.loads((c99 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i99["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r["load_ma_burst"] = 4800.0
        for inst in i99["instances"]:
            if inst["hierarchical_id"] == "power.bb_buck.U9":
                inst["power_mw_burst"] = 5000.0
        (c99 / "electrical-intent.json").write_text(json.dumps(i99), encoding="utf-8")
        e99 = validate_bundle_dir(c99)[0]
        _expect_rejected(failures, "99a (U9 loss burst power)", e99, "VSYS_NVDC burst power")
        _expect_rejected(failures, "99b (U9 loss burst load)", e99, "VSYS_NVDC burst load")

        # 100. Pin abs_max_v violations on VIN_SW alias and EN control domain (hash-refreshed)
        for tag, fname, mpn, pin_name in (
            ("100a (TPS22918DBVR VIN abs_max=1.0)", "tps22918dbvr.component-truth.json", "TPS22918DBVR", "VIN"),
            ("100b (TPS62A06DRLR EN abs_max=1.0)", "tps62a06drlr.component-truth.json", "TPS62A06DRLR", "EN"),
        ):
            c100 = root / f"c_{tag[:4]}"
            _copy_bundle_to(c100)
            tp100 = c100 / "truths" / fname
            t100 = json.loads(tp100.read_text(encoding="utf-8"))
            for p in t100["pins"]:
                if p["name"] == pin_name:
                    p["abs_max_v"] = 1.0
            tp100.write_text(json.dumps(t100), encoding="utf-8")
            _sync_truth_sha(c100, mpn, tp100)
            _expect_rejected(failures, tag, validate_bundle_dir(c100)[0], "exceeds abs_max_v")

        # 101. Contractual AP core ceiling immutable even with refreshed RK3588S truth
        c101 = root / "c101"
        _copy_bundle_to(c101)
        rk101_p = c101 / "truths" / "rk3588s.component-truth.json"
        rk101 = json.loads(rk101_p.read_text(encoding="utf-8"))
        for pr in rk101["power_rails"]:
            if pr["name"] == "VDD_LOGIC_0V75":
                pr["i_max_ma"] = 3270.0
        rk101_p.write_text(json.dumps(rk101), encoding="utf-8")
        _sync_truth_sha(c101, "RK3588S", rk101_p)
        i101 = json.loads((c101 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i101["power_rails"]:
            if r["rail_id"] == "VDD_LOGIC_0V75":
                r["load_ma_burst"] = 3260.0
            elif r["rail_id"] == "VDD_CPU_BIG_0V85":
                r["load_ma_burst"] = 2420.0
        (c101 / "electrical-intent.json").write_text(json.dumps(i101), encoding="utf-8")
        e101 = validate_bundle_dir(c101)[0]
        _expect_rejected(failures, "101a (truth > contractual ceiling)", e101, "contractual AP core ceiling")
        _expect_rejected(failures, "101b (rail > contractual ceiling)", e101, "exceeds RK3588S i_max_ma / contractual ceiling")

        # 102. Oversized integer literal & excessive/mid JSON nesting (structured errors, zero crash)
        for tag, body, toks in (
            ("102a (4301-digit int)", '{"foo":' + ("9" * 4301) + "}", ("invalid JSON", "out of finite range")),
            ("102b (nesting depth 1100)", '{"foo":' + ("[" * 1100) + "0" + ("]" * 1100) + "}", ("invalid JSON", "nesting depth exceeds")),
            ("102c (nesting depth 120)", '{"foo":' + ("[" * 120) + "0" + ("]" * 120) + "}", ("nesting depth exceeds",)),
        ):
            c102 = root / f"c_{tag[:4]}"
            _copy_bundle_to(c102)
            (c102 / "phone-budget.json").write_text(body, encoding="utf-8")
            try:
                errs102 = validate_bundle_dir(c102)[0]
            except Exception as exc:  # noqa: BLE001
                failures.append(f"negative self-test {tag} crashed with {type(exc).__name__}: {exc}")
                continue
            if not any(any(tok in e for tok in toks) for e in errs102):
                failures.append(
                    f"negative test {tag} failed (expected one of {toks!r}): got {errs102!r}"
                )

        # 103. Combined VSYS_NVDC tolerance + RK806S-5/TPS62A06DRLR operating window mismatch
        c103 = root / "c103"
        _copy_bundle_to(c103)
        i103 = json.loads((c103 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i103["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r["v_tol_pct"] = 1.0
        (c103 / "electrical-intent.json").write_text(json.dumps(i103), encoding="utf-8")
        rk103_p = c103 / "truths" / "rk806s-5.component-truth.json"
        rk103 = json.loads(rk103_p.read_text(encoding="utf-8"))
        rk103["power_rails"][0]["v_min_v"] = 3.5
        rk103_p.write_text(json.dumps(rk103), encoding="utf-8")
        _sync_truth_sha(c103, "RK806S-5", rk103_p)
        t103_p = c103 / "truths" / "tps62a06drlr.component-truth.json"
        t103 = json.loads(t103_p.read_text(encoding="utf-8"))
        t103["power_rails"][0]["v_min_v"] = 3.8
        t103_p.write_text(json.dumps(t103), encoding="utf-8")
        _sync_truth_sha(c103, "TPS62A06DRLR", t103_p)
        e103 = validate_bundle_dir(c103)[0]
        _expect_rejected(failures, "103a (RK806S-5 v_min=3.5)", e103, "RK806S-5 VSYS_NVDC operating window")
        _expect_rejected(failures, "103b (TPS62A06DRLR v_min=3.8)", e103, "TPS62A06DRLR VSYS_NVDC operating window")

        # 104. Deleting optional VSYS_NVDC.v_tol_pct produces structured error (zero KeyError)
        c104 = root / "c104"
        _copy_bundle_to(c104)
        i104 = json.loads((c104 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i104["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r.pop("v_tol_pct", None)
        (c104 / "electrical-intent.json").write_text(json.dumps(i104), encoding="utf-8")
        try:
            e104 = validate_bundle_dir(c104)[0]
            _expect_rejected(failures, "104 (missing VSYS_NVDC.v_tol_pct)", e104, "v_tol_pct")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"negative self-test 104 crashed with {type(exc).__name__}: {exc}")

        # 105. Pin voltage ceilings & supply-domain pinning across truths (hash-refreshed)
        for tag, fname, mpn, pid, field, bad_val, tok in (
            ("105a (FUSB302 VBUS abs_max=4.0)", "fusb302bmpx.component-truth.json", "FUSB302BMPX", "2", "abs_max_v", 4.0, "exceeds abs_max_v"),
            ("105b (FUSB302 CC1 abs_max=4.0)", "fusb302bmpx.component-truth.json", "FUSB302BMPX", "10", "abs_max_v", 4.0, "exceeds abs_max_v"),
            ("105c (TPS62A06 FB abs_max=0.55)", "tps62a06drlr.component-truth.json", "TPS62A06DRLR", "5", "abs_max_v", 0.55, "exceeds abs_max_v"),
            ("105d (RK806S SW2 abs_max=1.0)", "rk806s-5.component-truth.json", "RK806S-5", "35", "abs_max_v", 1.0, "exceeds abs_max_v"),
            ("105e (STM32 VDD domain=GND)", "stm32u575rit6.component-truth.json", "STM32U575RIT6", "64", "power_domain", "GND", "supply/special pin"),
        ):
            c105 = root / f"c_{tag[:4]}"
            _copy_bundle_to(c105)
            tp105 = c105 / "truths" / fname
            t105 = json.loads(tp105.read_text(encoding="utf-8"))
            for p in t105["pins"]:
                if p["pin_id"] == pid:
                    p[field] = bad_val
            tp105.write_text(json.dumps(t105), encoding="utf-8")
            _sync_truth_sha(c105, mpn, tp105)
            _expect_rejected(failures, tag, validate_bundle_dir(c105)[0], tok)

        # 106. Mutated strapping_role values rejected (hash-refreshed)
        for tag, fname, mpn, pin_name in (
            ("106a (TPS62A06 EN strap)", "tps62a06drlr.component-truth.json", "TPS62A06DRLR", "EN"),
            ("106b (SN74LVC1G08 B strap)", "sn74lvc1g08dbvr.component-truth.json", "SN74LVC1G08DBVR", "B"),
            ("106c (ES8316 CE strap)", "es8316.component-truth.json", "ES8316", "CE"),
        ):
            c106 = root / f"c_{tag[:4]}"
            _copy_bundle_to(c106)
            tp106 = c106 / "truths" / fname
            t106 = json.loads(tp106.read_text(encoding="utf-8"))
            for p in t106["pins"]:
                if p["name"] == pin_name:
                    p["strapping_role"] = "tampered_role"
            tp106.write_text(json.dumps(t106), encoding="utf-8")
            _sync_truth_sha(c106, mpn, tp106)
            _expect_rejected(failures, tag, validate_bundle_dir(c106)[0], "strapping_role")

        # 107. Dynamic loaded VSYS sag catches 5000 mA burst + U9 2203 mW (3.3800 V -> 5008.6 mA)
        c107 = root / "c107"
        _copy_bundle_to(c107)
        i107 = json.loads((c107 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i107["power_rails"]:
            if r["rail_id"] == "VSYS_NVDC":
                r["load_ma_burst"] = 5000.0
        for inst in i107["instances"]:
            if inst["hierarchical_id"] == "power.bb_buck.U9":
                inst["power_mw_burst"] = 2203.0
        (c107 / "electrical-intent.json").write_text(json.dumps(i107), encoding="utf-8")
        _expect_rejected(failures, "107 (dynamic VSYS sag 3.3800 V)", validate_bundle_dir(c107)[0], "VSYS_NVDC burst load")

        # 108. Aggregate sink truth i_typ_ma conservation on shared VSYS_NVDC (hash-refreshed)
        c108 = root / "c108"
        _copy_bundle_to(c108)
        tp108 = c108 / "truths" / "tps62a06drlr.component-truth.json"
        t108 = json.loads(tp108.read_text(encoding="utf-8"))
        t108["power_rails"][0]["i_typ_ma"] = 1400.0
        tp108.write_text(json.dumps(t108), encoding="utf-8")
        _sync_truth_sha(c108, "TPS62A06DRLR", tp108)
        _expect_rejected(failures, "108 (aggregate VSYS i_typ_ma)", validate_bundle_dir(c108)[0], "aggregate sink truth i_typ_ma")

        # 109. Pass-switch output v_tol_pct tighter than input v_tol_pct
        c109 = root / "c109"
        _copy_bundle_to(c109)
        i109 = json.loads((c109 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i109["power_rails"]:
            if r["rail_id"] == "VDD_3V3_IO":
                r["v_tol_pct"] = 5.0
            elif r["rail_id"] == "VDD_WIFI_3V3":
                r["v_tol_pct"] = 3.0
        (c109 / "electrical-intent.json").write_text(json.dumps(i109), encoding="utf-8")
        _expect_rejected(failures, "109 (pass-switch tighter v_tol_pct)", validate_bundle_dir(c109)[0], "cannot be tighter than input rail")

        # 110. Shrunk PartRecord package.pin_count rejected even with refreshed hashes
        c110 = root / "c110"
        _copy_bundle_to(c110)
        p110_path = next((c110 / "parts").glob("*stm32u575rit6*.part-record.json"))
        p110 = json.loads(p110_path.read_text(encoding="utf-8"))
        p110["package"]["pin_count"] = 8
        p110_path.write_text(json.dumps(p110), encoding="utf-8")
        t110_path = c110 / "truths" / "stm32u575rit6.component-truth.json"
        t110 = json.loads(t110_path.read_text(encoding="utf-8"))
        t110["part_record_sha256"] = file_sha256(p110_path)
        t110_path.write_text(json.dumps(t110), encoding="utf-8")
        _sync_truth_sha(c110, "STM32U575RIT6", t110_path)
        e110 = validate_bundle_dir(c110)[0]
        _expect_rejected(failures, "110a (PartRecord pin_count mismatch)", e110, "package.pin_count 8 != expected 64")
        _expect_rejected(failures, "110b (truth pin exceeds pin_count)", e110, "outside PartRecord package.pin_count")

        # 111. TPS62A06DRLR SW input-rail ceiling & STM32U575RIT6 package-name reconciliation
        c111a = root / "c111a"
        _copy_bundle_to(c111a)
        t111a_p = c111a / "truths" / "tps62a06drlr.component-truth.json"
        t111a = json.loads(t111a_p.read_text(encoding="utf-8"))
        for p in t111a["pins"]:
            if p["name"] == "SW":
                p["abs_max_v"] = 4.0
        t111a_p.write_text(json.dumps(t111a), encoding="utf-8")
        _sync_truth_sha(c111a, "TPS62A06DRLR", t111a_p)
        _expect_rejected(failures, "111a (TPS62A06 SW abs_max=4.0)", validate_bundle_dir(c111a)[0], "exceeds abs_max_v")

        c111b = root / "c111b"
        _copy_bundle_to(c111b)
        t111b_p = c111b / "truths" / "stm32u575rit6.component-truth.json"
        t111b = json.loads(t111b_p.read_text(encoding="utf-8"))
        t111b["package"] = "QFN-32"
        t111b_p.write_text(json.dumps(t111b), encoding="utf-8")
        _sync_truth_sha(c111b, "STM32U575RIT6", t111b_p)
        _expect_rejected(failures, "111b (STM32 truth package mismatch)", validate_bundle_dir(c111b)[0], "package 'QFN-32' != expected '64-LQFP (10x10)'")

        # 112. Unified per-sink shared-rail demand catches U2 declared 89 mW + ES8316 i_typ_ma=27 mA
        c112 = root / "c112"
        _copy_bundle_to(c112)
        i112 = json.loads((c112 / "electrical-intent.json").read_text(encoding="utf-8"))
        for inst in i112["instances"]:
            if inst["hierarchical_id"] == "security.rot.U2":
                inst["power_mw_sustained"] = 89.0
        (c112 / "electrical-intent.json").write_text(json.dumps(i112), encoding="utf-8")
        t112_p = c112 / "truths" / "es8316.component-truth.json"
        t112 = json.loads(t112_p.read_text(encoding="utf-8"))
        for pr in t112["power_rails"]:
            if pr["name"] == "VDD_3V3_IO":
                pr["i_typ_ma"] = 27.0
        t112_p.write_text(json.dumps(t112), encoding="utf-8")
        _sync_truth_sha(c112, "ES8316", t112_p)
        _expect_rejected(
            failures,
            "112 (unified per-sink VDD_3V3_IO oversubscription)",
            validate_bundle_dir(c112)[0],
            "shared rail VDD_3V3_IO aggregate steady load",
        )

        # 113. Non-ASCII / oversized numeric pin_id rejected cleanly without ValueError
        for tag, bad_pid in (
            ("113a (STM32 pin_id superscript 2)", "²"),
            ("113b (STM32 pin_id 5000 digits)", "9" * 5000),
        ):
            c113 = root / f"c_{tag[:4]}"
            _copy_bundle_to(c113)
            t113_p = c113 / "truths" / "stm32u575rit6.component-truth.json"
            t113 = json.loads(t113_p.read_text(encoding="utf-8"))
            for p in t113["pins"]:
                if p["pin_id"] == "64":
                    p["pin_id"] = bad_pid
            t113_p.write_text(json.dumps(t113), encoding="utf-8")
            _sync_truth_sha(c113, "STM32U575RIT6", t113_p)
            try:
                e113 = validate_bundle_dir(c113)[0]
                _expect_rejected(failures, tag, e113, "must be non-empty ASCII")
            except Exception as exc:  # noqa: BLE001
                failures.append(f"negative self-test {tag} crashed with {type(exc).__name__}: {exc}")

        # 114. Deleting EG25 tj_max_degc or altering RK3588S thermal_theta_ja rejected
        c114a = root / "c114a"
        _copy_bundle_to(c114a)
        t114a_p = c114a / "truths" / "eg25ggb-minipcie.component-truth.json"
        t114a = json.loads(t114a_p.read_text(encoding="utf-8"))
        t114a["body_bounds_mm"].pop("tj_max_degc", None)
        t114a_p.write_text(json.dumps(t114a), encoding="utf-8")
        _sync_truth_sha(c114a, "EG25GGB-MINIPCIE", t114a_p)
        _expect_rejected(failures, "114a (missing EG25 tj_max_degc)", validate_bundle_dir(c114a)[0], "tj_max_degc")

        c114b = root / "c114b"
        _copy_bundle_to(c114b)
        t114b_p = c114b / "truths" / "rk3588s.component-truth.json"
        t114b = json.loads(t114b_p.read_text(encoding="utf-8"))
        t114b["body_bounds_mm"]["thermal_theta_ja_degc_per_w"] = 50.0
        t114b_p.write_text(json.dumps(t114b), encoding="utf-8")
        _sync_truth_sha(c114b, "RK3588S", t114b_p)
        _expect_rejected(
            failures,
            "114b (RK3588S theta_ja tampered)",
            validate_bundle_dir(c114b)[0],
            "thermal_theta_ja_degc_per_w",
        )

        # 115. Exporter rejects non-finite prices (1e400, NaN)
        import export_phase4a_parts  # noqa: PLC0415
        base_row = {
            "lcsc_code": "C999999",
            "mpn_display": "TEST-PART",
            "manufacturer_display": "TestCo",
            "package_code": "SOT-23-5",
            "pcba_tier": "Basic",
            "stock_qty": 100,
            "moq": 1,
            "order_multiple": 1,
            "rohs_status": "RoHS",
            "datasheet_url": "https://example.com/ds.pdf",
            "description": "test",
            "fetched_at": "2026-12-20T00:00:00Z",
        }
        base_spec = {
            "mpn": "TEST-PART",
            "manufacturer_override": "TestCo",
            "category": "Test",
            "mounting": "smd",
            "pin_count": 5,
            "alternates": [],
        }
        for tag, bad_pb in (
            ("115a (exporter 1e400 price)", '[{"qty":1,"unit_price":1e400}]'),
            ("115b (exporter NaN price)", '[{"qty":1,"unit_price":NaN}]'),
            ("115c (exporter string 1e400 price)", '[{"qty":1,"unit_price":"1e400"}]'),
        ):
            bad_row = dict(base_row, price_breaks_json=bad_pb)
            try:
                export_phase4a_parts.convert_row_to_part_record(bad_row, base_spec, "lcsc")
                failures.append(f"negative test {tag} failed: expected RuntimeError/ValueError")
            except (RuntimeError, ValueError):
                pass

        # 116. MIKROE-6559 PartRecord package.name locked to 'Unspecified'
        c116 = root / "c116"
        _copy_bundle_to(c116)
        p116_path = next((c116 / "parts").glob("*mikroe-6559*.part-record.json"))
        p116 = json.loads(p116_path.read_text(encoding="utf-8"))
        p116["package"]["name"] = "SOIC-8"
        p116_path.write_text(json.dumps(p116), encoding="utf-8")
        t116_path = c116 / "truths" / "mikroe-6559.component-truth.json"
        t116 = json.loads(t116_path.read_text(encoding="utf-8"))
        t116["part_record_sha256"] = file_sha256(p116_path)
        t116_path.write_text(json.dumps(t116), encoding="utf-8")
        _sync_truth_sha(c116, "MIKROE-6559", t116_path)
        _expect_rejected(
            failures,
            "116 (MIKROE PartRecord package SOIC-8)",
            validate_bundle_dir(c116)[0],
            "package.name 'SOIC-8' != expected 'Unspecified'",
        )

        # 117. VIN_SW checks downstream pass-switch output tolerance (VDD_WIFI_3V3 5% -> 3.465 V)
        c117 = root / "c117"
        _copy_bundle_to(c117)
        i117 = json.loads((c117 / "electrical-intent.json").read_text(encoding="utf-8"))
        for r in i117["power_rails"]:
            if r["rail_id"] == "VDD_WIFI_3V3":
                r["v_tol_pct"] = 5.0
        (c117 / "electrical-intent.json").write_text(json.dumps(i117), encoding="utf-8")
        t117_p = c117 / "truths" / "tps22918dbvr.component-truth.json"
        t117 = json.loads(t117_p.read_text(encoding="utf-8"))
        for p in t117["pins"]:
            if p["name"] == "VOUT":
                p["abs_max_v"] = 3.4
        t117_p.write_text(json.dumps(t117), encoding="utf-8")
        _sync_truth_sha(c117, "TPS22918DBVR", t117_p)
        _expect_rejected(
            failures,
            "117 (VIN_SW downstream VDD_WIFI_3V3 3.465 V)",
            validate_bundle_dir(c117)[0],
            "domain VIN_SW (VDD_WIFI_3V3)",
        )

        # 118. RK3588S decoupling pin_id Z9999 & deleted truth sequencing_edges rejected
        c118a = root / "c118a"
        _copy_bundle_to(c118a)
        t118a_p = c118a / "truths" / "rk3588s.component-truth.json"
        t118a = json.loads(t118a_p.read_text(encoding="utf-8"))
        t118a["decoupling_rules"][0]["pin_id"] = "Z9999"
        t118a_p.write_text(json.dumps(t118a), encoding="utf-8")
        _sync_truth_sha(c118a, "RK3588S", t118a_p)
        _expect_rejected(
            failures,
            "118a (RK3588S decoupling Z9999)",
            validate_bundle_dir(c118a)[0],
            "undefined pin_id 'Z9999'",
        )

        c118b = root / "c118b"
        _copy_bundle_to(c118b)
        t118b_p = c118b / "truths" / "rk3588s.component-truth.json"
        t118b = json.loads(t118b_p.read_text(encoding="utf-8"))
        t118b["sequencing_edges"] = []
        t118b_p.write_text(json.dumps(t118b), encoding="utf-8")
        _sync_truth_sha(c118b, "RK3588S", t118b_p)
        _expect_rejected(
            failures,
            "118b (RK3588S empty sequencing_edges)",
            validate_bundle_dir(c118b)[0],
            "sequencing_edges mismatch",
        )

        # 119. Unmitigated critical erratum rejected
        c119 = root / "c119"
        _copy_bundle_to(c119)
        t119_p = c119 / "truths" / "rk3588s.component-truth.json"
        t119 = json.loads(t119_p.read_text(encoding="utf-8"))
        t119["errata"] = [
            {
                "erratum_id": "ERR-SPI2",
                "severity": "critical",
                "summary": "Unmitigated SPI2_M2 glitch",
                "mitigated": False,
            }
        ]
        t119_p.write_text(json.dumps(t119), encoding="utf-8")
        _sync_truth_sha(c119, "RK3588S", t119_p)
        _expect_rejected(
            failures,
            "119 (unmitigated critical erratum)",
            validate_bundle_dir(c119)[0],
            "ERRATA_UNMITIGATED",
        )

    # 55. Mixed-type verifiers_run must reject cleanly without TypeError
    bad_ver = copy.deepcopy(good_report)
    bad_ver["facts"]["verifiers_run"] = ["rf-mcp", 123, None]
    _expect_rejected(
        failures,
        "55 (mixed-type verifiers_run)",
        validate_orch_report(bad_ver, report_schema),
        "verifiers_run must be a list of non-empty strings",
    )

    # 12. Dropped BLOB_POLICY_VIOLATION or SINGLE_SOURCE_CRITICAL warning
    bad_blob = copy.deepcopy(good_report)
    bad_blob["warnings"] = [
        w for w in bad_blob["warnings"] if w.get("target") != "RK3588S:mali_csffw.bin"
    ]
    bad_blob["summary"]["warnings"] = len(bad_blob["warnings"])
    _expect_rejected(failures, "12a (dropped blob warning)", validate_orch_report(bad_blob, report_schema), "warning count mismatch")

    bad_ss = copy.deepcopy(good_report)
    bad_ss["warnings"] = [
        w
        for w in bad_ss["warnings"]
        if not (w.get("subcode") == "SINGLE_SOURCE_CRITICAL" and w.get("target") == "TPD4E05U06DQAR")
    ]
    bad_ss["summary"]["warnings"] = len(bad_ss["warnings"])
    _expect_rejected(failures, "12b (dropped single-source)", validate_orch_report(bad_ss, report_schema), "warning count mismatch")

    # 24. summary.warnings disagrees with actual len(warnings)
    bad_sum = copy.deepcopy(good_report)
    bad_sum["summary"]["warnings"] = 0
    _expect_rejected(failures, "24 (summary.warnings=0)", validate_orch_report(bad_sum, report_schema), "warning count mismatch")

    # 40. Warning target=None and target="new" must reject cleanly without TypeError
    bad_none = copy.deepcopy(good_report)
    bad_none["warnings"][0].pop("target", None)
    bad_none["warnings"][1]["target"] = "new"
    _expect_rejected(failures, "40 (warning target=None)", validate_orch_report(bad_none, report_schema), "missing/invalid required field 'target'")

    return failures


def main() -> int:
    errors, part_paths, truth_paths = validate_bundle_dir(BUNDLE_DIR)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Phase 4a contracts, manifest provenance, topology & containment valid "
        f"(budget+mech+intent, {len(part_paths)} PartRecords, {len(truth_paths)} ComponentTruths)"
    )

    if not BIN_PATH.is_file():
        print(f"ERROR: missing binary {BIN_PATH}; run make test-tools first", file=sys.stderr)
        return 1

    cmd = [
        str(BIN_PATH),
        "eval",
        str(BUNDLE_DIR / "phone-budget.json"),
        "--intent",
        str(BUNDLE_DIR / "electrical-intent.json"),
        "--mech",
        str(BUNDLE_DIR / "mechanical-contract.json"),
        "--json",
    ]
    for t in truth_paths:
        cmd.extend(["--truth", str(t)])
    for p in part_paths:
        cmd.extend(["--part", str(p)])

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        print(
            f"ERROR: phone-orch exited {proc.returncode} on Phase 4a bundle:\n"
            f"stdout={proc.stdout}\nstderr={proc.stderr}",
            file=sys.stderr,
        )
        return 1

    report = json.loads(proc.stdout)
    report_schema = load_schema("verifier-report.schema.json")
    rep_errs = validate_orch_report(report, report_schema)
    if rep_errs:
        for e in rep_errs:
            print(f"ERROR: phone-orch report invalid: {e}", file=sys.stderr)
        return 1

    neg_errs = run_negative_self_tests(report, report_schema)
    if neg_errs:
        for e in neg_errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    bom_est = report.get("metrics", {}).get("bom_est_usd")
    warn_count = len(report.get("warnings", []))
    print(
        f"[PASS] Phase 4a phone-orch gate: exit 0, 0 errors, {warn_count} honest L2 warnings "
        f"(3 BLOB_POLICY_VIOLATION + {len(EXPECTED_PART_MPNS)} SINGLE_SOURCE_CRITICAL, "
        f"6/6 native verifiers, 119/119 negative self-tests, core BOM est=${bom_est})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
