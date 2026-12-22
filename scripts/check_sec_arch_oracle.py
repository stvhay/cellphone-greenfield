#!/usr/bin/env python3
"""Cross-language oracle check: validate live sec-arch-mcp JSON outputs against
schemas/verifier-report.schema.json and CONTRACT.md's 52-subcode registry.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "tools" / "target" / "debug" / "sec-arch-mcp"
EXAMPLES = REPO_ROOT / "examples"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


def main() -> int:
    if not BIN_PATH.is_file():
        print(f"ERROR: missing binary {BIN_PATH}; run cargo test/build first", file=sys.stderr)
        return 1

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    if sub_errs:
        for e in sub_errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    # 1. Clean baseline payload -> exit 0 + schema valid
    clean_proc = subprocess.run(
        [
            str(BIN_PATH),
            "eval",
            str(EXAMPLES / "sample-electrical-intent.json"),
            "--budget",
            str(EXAMPLES / "phone-v1.budget.json"),
            "--truth",
            str(EXAMPLES / "sample-component-truth.json"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if clean_proc.returncode != 0:
        print(f"ERROR: clean baseline exited {clean_proc.returncode}: {clean_proc.stderr}", file=sys.stderr)
        return 1
    clean_report = json.loads(clean_proc.stdout)
    errs = validate_schemas.validate_instance(clean_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if errs:
        print(f"ERROR: clean report failed oracle: {errs}", file=sys.stderr)
        return 1

    # 2. Injected violation -> exit 3 + schema valid + all subcodes registered
    intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    intent["rot_boot_chain"]["debug_fuse_locked"] = False
    intent["battery_protection"]["usb_pd_ovp_clamp"] = False
    fail_proc = subprocess.run(
        [str(BIN_PATH), "eval", "-"],
        input=json.dumps(intent),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if fail_proc.returncode != 3:
        print(f"ERROR: failing payload exited {fail_proc.returncode} (expected 3)", file=sys.stderr)
        return 1
    fail_report = json.loads(fail_proc.stdout)
    errs = validate_schemas.validate_instance(fail_report, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(fail_report, subcodes))
    if errs:
        print(f"ERROR: failing report failed oracle: {errs}", file=sys.stderr)
        return 1

    emitted_subs = sorted({d["subcode"] for d in fail_report.get("errors", []) if "subcode" in d})

    # 3. Rev B passing + failing bundles with self-contained Rev B intent, --boot-nor-mux & --ec-protocol
    revb_intent = json.loads((EXAMPLES / "sample-electrical-intent.json").read_text(encoding="utf-8"))
    revb_intent["instances"].extend(
        [
            {
                "hierarchical_id": "memory.boot_nor.U24",
                "refdes": "U24",
                "uuid": "00000000-0000-5000-8000-000000000024",
                "mpn": "W25Q256JWEIQ",
                "trust_domain": "dom_rot",
                "power_mw_sustained": 5.0,
                "power_mw_burst": 35.0,
            },
            {
                "hierarchical_id": "security.nor_mux.U43",
                "refdes": "U43",
                "uuid": "00000000-0000-5000-8000-000000000043",
                "mpn": "TMUX1574PWR",
                "trust_domain": "dom_rot",
                "power_mw_sustained": 0.5,
                "power_mw_burst": 4.0,
            },
        ]
    )
    revb_intent["bus_links"].extend(
        [
            {
                "link_id": "link_ec_nor_spi",
                "from_domain": "dom_ec",
                "to_domain": "dom_rot",
                "bus_type": "spi",
                "dma_capable": False,
                "iommu_gated": False,
                "layer_class": "buried_shielded",
            },
            {
                "link_id": "link_ap_nor_fspi",
                "from_domain": "dom_ap",
                "to_domain": "dom_rot",
                "bus_type": "spi",
                "dma_capable": False,
                "iommu_gated": False,
                "layer_class": "buried_shielded",
            },
            {
                "link_id": "link_ap_ec_i2c",
                "from_domain": "dom_ap",
                "to_domain": "dom_ec",
                "bus_type": "i2c",
                "dma_capable": False,
                "iommu_gated": False,
                "layer_class": "inner",
                "shared_bus_address": "0x38",
            },
        ]
    )
    revb_intent["pinmux_assignments"].extend(
        [
            {
                "pad_id": "EC_PA15_SPI3_NSS",
                "peripheral": "security.nor_mux.U43",
                "signal": "S1A_CS_N",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "AF6_SPI3",
                "bus_id": "ec_spi3",
            },
            {
                "pad_id": "EC_PC10_SPI3_SCK",
                "peripheral": "security.nor_mux.U43",
                "signal": "S2A_SCK",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "AF6_SPI3",
                "bus_id": "ec_spi3",
            },
            {
                "pad_id": "EC_PC12_SPI3_MOSI",
                "peripheral": "security.nor_mux.U43",
                "signal": "S3A_MOSI",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "AF6_SPI3",
                "bus_id": "ec_spi3",
            },
            {
                "pad_id": "EC_PC11_SPI3_MISO",
                "peripheral": "security.nor_mux.U43",
                "signal": "S4A_MISO",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "AF6_SPI3",
                "bus_id": "ec_spi3",
            },
            {
                "pad_id": "AP_AU34_FSPI_CS0N_M2",
                "peripheral": "security.nor_mux.U43",
                "signal": "S1B_CS0N",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "FSPI_M2",
                "bus_id": "ap_fspi_m2",
            },
            {
                "pad_id": "AP_AV38_FSPI_CLK_M2",
                "peripheral": "security.nor_mux.U43",
                "signal": "S2B_CLK",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "FSPI_M2",
                "bus_id": "ap_fspi_m2",
            },
            {
                "pad_id": "AP_AR38_FSPI_D0_M2",
                "peripheral": "security.nor_mux.U43",
                "signal": "S3B_D0",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "FSPI_M2",
                "bus_id": "ap_fspi_m2",
            },
            {
                "pad_id": "AP_AR37_FSPI_D1_M2",
                "peripheral": "security.nor_mux.U43",
                "signal": "S4B_D1",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "FSPI_M2",
                "bus_id": "ap_fspi_m2",
            },
            {
                "pad_id": "EC_PB3_NOR_MUX_SEL",
                "peripheral": "security.nor_mux.U43",
                "signal": "SEL",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "GPIO_PP",
            },
            {
                "pad_id": "EC_PB4_NOR_MUX_EN_N",
                "peripheral": "security.nor_mux.U43",
                "signal": "EN_N",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "GPIO_PP",
            },
            {
                "pad_id": "EC_PB13_I2C2_SCL",
                "peripheral": "ec.ctrl.U3",
                "signal": "PB13",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "AF4_I2C2",
                "bus_id": "ap_ec_i2c",
                "i2c_addr_7bit": "0x38",
            },
            {
                "pad_id": "EC_PB14_I2C2_SDA",
                "peripheral": "ec.ctrl.U3",
                "signal": "PB14",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "AF4_I2C2",
                "bus_id": "ap_ec_i2c",
                "i2c_addr_7bit": "0x38",
            },
        ]
    )

    valid_mux = {
        "schema_version": "0.1.0",
        "flash_ref": "memory.boot_nor.U24",
        "mux_ref": "security.nor_mux.U43",
        "mux_mpn": "TMUX1574PWR",
        "io_voltage_v": 1.8,
        "ec_owns_at_reset": True,
        "ap_held_in_reset_until_verified": True,
        "break_before_make": True,
        "rot_verifies_before_handoff": True,
        "mutual_exclusion_enforced": True,
        "reset_pull_defaults_safe": True,
        "ec_spi_bus": "ec_spi3",
        "ap_fspi_bus": "ap_fspi_m2",
    }

    def _op(hex_code: str, name: str, direction: str, desc: str) -> dict:
        return {
            "opcode_hex": hex_code,
            "name": name,
            "direction": direction,
            "actuates_kill_switch": False,
            "relaxes_jeita_ovp": False,
            "bypasses_rot_verify": False,
            "mutates_boot_policy": False,
            "description": desc,
        }

    valid_proto = {
        "schema_version": "0.1.0",
        "bus_id": "ap_ec_i2c",
        "target_addr_7bit": "0x38",
        "io_voltage_v": 1.8,
        "ec_i2c1_sda_hold_ns": 150,
        "opcodes": [
            _op("0x01", "GET_SWITCH_STATE", "read", "Read-only hardware kill-switch telemetry"),
            _op("0x02", "GET_RAIL_TELEMETRY", "read", "Read INA232 rail telemetry"),
            _op("0x03", "GET_BATTERY_PD", "read", "Read BQ25890 and FUSB302B status"),
            _op("0x04", "GET_BOOT_STATUS", "read", "Read active NOR slot and RoT measurement"),
            _op("0x05", "ACK_BOOT_OK", "write", "Acknowledge verified boot completion"),
            _op("0x06", "GET_WAKE_REASON", "read", "Read latched EC_AP_INT_N wake-reason bitmask"),
            _op("0x07", "SET_RTC_ALARM", "write", "Program XTAL_32K RTC wake alarm"),
            _op("0x08", "SET_CHARGE_LIMIT_CONSERVATIVE", "write", "Tighten charge caps within ceiling"),
        ],
    }

    with tempfile.TemporaryDirectory(prefix="sec-arch-revb-oracle-") as td:
        td_path = Path(td)
        revb_intent_path = td_path / "electrical-intent-revb.json"
        mux_ok = td_path / "boot-nor-mux.json"
        proto_ok = td_path / "ap_ec_i2c_protocol.json"
        revb_intent_path.write_text(json.dumps(revb_intent), encoding="utf-8")
        mux_ok.write_text(json.dumps(valid_mux), encoding="utf-8")
        proto_ok.write_text(json.dumps(valid_proto), encoding="utf-8")

        revb_ok_proc = subprocess.run(
            [
                str(BIN_PATH),
                "eval",
                str(revb_intent_path),
                "--budget",
                str(EXAMPLES / "phone-v1.budget.json"),
                "--truth",
                str(EXAMPLES / "sample-component-truth.json"),
                "--boot-nor-mux",
                str(mux_ok),
                "--ec-protocol",
                str(proto_ok),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if revb_ok_proc.returncode != 0:
            print(
                f"ERROR: Rev B passing bundle exited {revb_ok_proc.returncode}: {revb_ok_proc.stdout} {revb_ok_proc.stderr}",
                file=sys.stderr,
            )
            return 1
        revb_ok_report = json.loads(revb_ok_proc.stdout)
        errs = validate_schemas.validate_instance(revb_ok_report, schema, schema)
        errs.extend(validate_schemas.check_report_subcodes(revb_ok_report, subcodes))
        if errs:
            print(f"ERROR: Rev B passing report failed oracle: {errs}", file=sys.stderr)
            return 1
        if revb_ok_report.get("facts", {}).get("boot_nor_mux_verified") is not True:
            print("ERROR: Rev B passing report missing boot_nor_mux_verified=true", file=sys.stderr)
            return 1
        if revb_ok_report.get("facts", {}).get("ec_protocol_verified") is not True:
            print("ERROR: Rev B passing report missing ec_protocol_verified=true", file=sys.stderr)
            return 1

        # Failing Rev B bundle: non-canonical FSPI bus + SDA hold < 100 ns + disallowed write opcode
        bad_mux = dict(valid_mux, ap_fspi_bus="fake_fspi_spi1")
        bad_proto = dict(
            valid_proto,
            ec_i2c1_sda_hold_ns=99,
            opcodes=valid_proto["opcodes"]
            + [
                {
                    "opcode_hex": "0x99",
                    "name": "SET_KILL_OVERRIDE",
                    "direction": "write",
                    "actuates_kill_switch": True,
                    "relaxes_jeita_ovp": False,
                    "bypasses_rot_verify": False,
                    "mutates_boot_policy": False,
                    "description": "Disallowed software kill override",
                }
            ],
        )
        mux_bad = td_path / "boot-nor-mux-bad.json"
        proto_bad = td_path / "ap_ec_i2c_protocol-bad.json"
        mux_bad.write_text(json.dumps(bad_mux), encoding="utf-8")
        proto_bad.write_text(json.dumps(bad_proto), encoding="utf-8")

        revb_fail_proc = subprocess.run(
            [
                str(BIN_PATH),
                "eval",
                str(revb_intent_path),
                "--budget",
                str(EXAMPLES / "phone-v1.budget.json"),
                "--truth",
                str(EXAMPLES / "sample-component-truth.json"),
                "--boot-nor-mux",
                str(mux_bad),
                "--ec-protocol",
                str(proto_bad),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if revb_fail_proc.returncode != 3:
            print(
                f"ERROR: Rev B failing bundle exited {revb_fail_proc.returncode} (expected 3)",
                file=sys.stderr,
            )
            return 1
        revb_fail_report = json.loads(revb_fail_proc.stdout)
        errs = validate_schemas.validate_instance(revb_fail_report, schema, schema)
        errs.extend(validate_schemas.check_report_subcodes(revb_fail_report, subcodes))
        if errs:
            print(f"ERROR: Rev B failing report failed oracle: {errs}", file=sys.stderr)
            return 1
        revb_subs = sorted({d["subcode"] for d in revb_fail_report.get("errors", []) if "subcode" in d})
        for req in ("ERRATA_UNMITIGATED", "KILLSWITCH_BACKPOWER_PATH", "ROT_BOOTCHAIN_BROKEN"):
            if req not in revb_subs:
                print(f"ERROR: Rev B failing report missing expected subcode {req}: {revb_subs}", file=sys.stderr)
                return 1

    print(
        f"[PASS] sec-arch-mcp Python schema oracle: clean=exit 0 (silent), "
        f"fail=exit 3 ({', '.join(emitted_subs)}), "
        f"revb_ok=exit 0, revb_fail=exit 3 ({', '.join(revb_subs)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
