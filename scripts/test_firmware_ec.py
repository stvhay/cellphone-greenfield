#!/usr/bin/env python3
"""Host verification harness for OpenPhone Rev B Zephyr STM32U575 EC firmware.

Checks (safe under `python3 -O`, zero bare `assert` statements):
  1. Zero dynamic allocation audit over firmware/ec/src/*.c.
  2. Strict opcode + direction + safety-flag parity between
     firmware/ec/protocol/ap_ec_i2c_protocol.json and firmware/ec/include/ec_protocol.h.
  3. Overlay & Renode 1.17.1 hardware contract parity:
     - INA232 addresses strictly {0x48, 0x49, 0x4a, 0x4b} in both overlay and .repl
     - Overlay &i2c1 timings value matches ec_i2c_calc_timingr(160 MHz, 400 kHz)
     - Overlay outputs in zephyr,user with physical GPIO_ACTIVE_HIGH (PB12 OD active-LOW)
     - D1-R2 32 MiB partition map in overlay
     - Renode .repl uses real Renode 1.17.1 classes (Mocks.DummyI2CSlave, SPI.Micron_MT25Q @ spi3)
     - Renode .resc invokes its verification macro and prints OPENPHONE_EC_RENODE_BRINGUP_OK
  4. Strict C11 (-std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined)
     compile & execution of firmware/ec/tests/test_ec_core.c (fails on any ASan/UBSan stderr).
  5. Strict compile & 32 MiB D1-R2 NOR image smoke test of ec_verify_cli
     (valid Slot A + --expect-slot + --floor, forged low OPEM rejected by --floor,
      boot_idb tamper rejected, wrong key -> exit 3, tampered A -> fallback B, both tampered -> exit 3).
  6. Optional --remote Renode 1.17.1 platform load check via scripts/run_remote_solver.sh
     when CG_SOLVER_HOST is set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EC_DIR = REPO_ROOT / "firmware" / "ec"
SRC_DIR = EC_DIR / "src"
INC_DIR = EC_DIR / "include"
TEST_DIR = EC_DIR / "tests"
PROTO_JSON = EC_DIR / "protocol" / "ap_ec_i2c_protocol.json"
PROTO_HDR = INC_DIR / "ec_protocol.h"
OVERLAY_PATH = EC_DIR / "boards" / "openphone_ec_revb.overlay"
RENODE_DIR = EC_DIR / "renode"
RENODE_REPL = RENODE_DIR / "openphone_ec_stm32u575.repl"
RENODE_RESC = RENODE_DIR / "test_ec_bringup.resc"

# D1-R2 U24 (W25Q256JWEIQ) 32 MiB 64 KiB-aligned partition map
NOR_TOTAL_SIZE = 0x02000000
NOR_BOOT_IDB_OFF = 0x00000000
NOR_BOOT_A_OFF = 0x00080000
NOR_BOOT_B_OFF = 0x00400000
NOR_RECOVERY_OFF = 0x00780000
NOR_ENV_A_OFF = 0x01F00000
NOR_ENV_B_OFF = 0x01F40000

OPBN_MAGIC = 0x4E42504F
OPEM_MAGIC = 0x4D45504F
OPBN_FLAG_NORMAL = 0
OPBN_FLAG_RECOVERY = 1
OPBN_FLAG_IDB = 2

EXPECTED_INA232_ADDRS = {0x48, 0x49, 0x4A, 0x4B}
EXPECTED_TIMINGR_160M_400K = 0x30962939
RENODE_SENTINEL = "OPENPHONE_EC_RENODE_BRINGUP_OK"

CORE_SRCS = [
    SRC_DIR / "ec_sha256.c",
    SRC_DIR / "ec_i2c_timing.c",
    SRC_DIR / "ec_w25q256_wire.c",
    SRC_DIR / "ec_boot_verify.c",
    SRC_DIR / "ec_protocol.c",
    SRC_DIR / "ec_wake.c",
    SRC_DIR / "zephyr_main.c",
]

CLI_SRCS = [
    SRC_DIR / "ec_sha256.c",
    SRC_DIR / "ec_i2c_timing.c",
    SRC_DIR / "ec_boot_verify.c",
    SRC_DIR / "ec_protocol.c",
    SRC_DIR / "ec_wake.c",
]

CC_FLAGS = [
    "-std=c11",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-fsanitize=address,undefined",
    "-fno-omit-frame-pointer",
    "-O1",
    "-g",
]

SANITIZER_RE = re.compile(
    r"(AddressSanitizer|UndefinedBehaviorSanitizer|LeakSanitizer|runtime error:|ERROR:\s+.*Sanitizer)",
    re.IGNORECASE,
)


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def check_no_sanitizer_stderr(label: str, stderr: str) -> None:
    if SANITIZER_RE.search(stderr):
        raise AssertionError(f"{label}: sanitizer diagnostic detected on stderr:\n{stderr}")


def default_rot_key() -> bytes:
    return hashlib.sha256(b"openphone-revb-test-rot-key-v1").digest()


def mock_rot_sign(key: bytes, msg: bytes) -> bytes:
    p0 = hashlib.sha256(key + msg).digest()
    p1 = hashlib.sha256(key + b"\x01" + msg).digest()
    return p0 + p1


def build_opem(
    seq: int,
    active_slot: int,
    tries: int,
    boot_ok: int,
    min_rollback: int,
    last_good: int,
) -> bytes:
    hdr = struct.pack("<IIIIIII", OPEM_MAGIC, seq, active_slot, tries, boot_ok, min_rollback, last_good)
    crc = zlib.crc32(hdr) & 0xFFFFFFFF
    with_crc = hdr + struct.pack("<I", crc)
    digest = hashlib.sha256(with_crc).digest()
    return with_crc + digest


def build_opbn_region(
    key: bytes,
    slot_id: int,
    rollback_counter: int,
    flags: int,
    payload: bytes,
) -> bytes:
    payload_sha = hashlib.sha256(payload).digest()
    first56 = struct.pack("<IIIIII", OPBN_MAGIC, 1, slot_id, rollback_counter, len(payload), flags) + payload_sha
    sig = mock_rot_sign(key, first56)
    hdr = first56 + sig + (b"\x00" * 8)
    require(len(hdr) == 128, f"OPBN header must be 128 bytes, got {len(hdr)}")
    return hdr + payload


def build_boot_idb_payload() -> bytes:
    buf = bytearray(b"\xCC" * 0x8100)
    rkns_off = 0x8000 - 128
    buf[rkns_off : rkns_off + 4] = b"RKNS"
    return bytes(buf)


def check_no_heap_in_core() -> None:
    banned_re = re.compile(r"\b(malloc|calloc|realloc|free)\s*\(")
    for src in sorted(SRC_DIR.glob("*.c")):
        text = src.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("*") or stripped.startswith("//"):
                continue
            if banned_re.search(line):
                raise AssertionError(f"Dynamic allocation forbidden in EC core: {src}:{lineno}: {line.strip()}")
    print("[PASS] Zero dynamic allocation in firmware/ec/src/*.c")


def check_protocol_parity() -> None:
    proto = json.loads(PROTO_JSON.read_text(encoding="utf-8"))
    hdr = PROTO_HDR.read_text(encoding="utf-8")

    require(proto["schema_version"] == "0.1.0", f"unexpected schema_version: {proto['schema_version']!r}")
    require(proto["bus_id"] == "ap_ec_i2c", f"unexpected bus_id: {proto['bus_id']!r}")
    require(proto["target_addr_7bit"] == "0x38", f"unexpected target_addr_7bit: {proto['target_addr_7bit']!r}")
    require(proto["io_voltage_v"] == 1.8, f"unexpected io_voltage_v: {proto['io_voltage_v']!r}")
    require(proto["ec_i2c1_sda_hold_ns"] == 150, f"unexpected ec_i2c1_sda_hold_ns: {proto['ec_i2c1_sda_hold_ns']!r}")
    opcodes = proto["opcodes"]
    require(len(opcodes) == 8, f"Expected 8 opcodes, got {len(opcodes)}")

    hdr_defines: dict[str, int] = {}
    for m in re.finditer(r"#define\s+(EC_OP_(?!DIR_)[A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+)U", hdr):
        hdr_defines[m.group(1)] = int(m.group(2), 16)
    require(len(hdr_defines) == 8, f"Expected 8 EC_OP_* defines in header, got {len(hdr_defines)}")

    hdr_dirs: dict[str, str] = {}
    for m in re.finditer(r"#define\s+(EC_OP_DIR_[A-Z0-9_]+)\s+EC_OP_DIR_(READ|WRITE)", hdr):
        hdr_dirs[m.group(1)] = m.group(2).lower()
    require(len(hdr_dirs) == 8, f"Expected 8 EC_OP_DIR_* defines in header, got {len(hdr_dirs)}")

    for entry in opcodes:
        for flag in ("actuates_kill_switch", "relaxes_jeita_ovp", "bypasses_rot_verify", "mutates_boot_policy"):
            require(entry[flag] is False, f"{entry['name']}.{flag} must be false")
        define_name = f"EC_OP_{entry['name']}"
        dir_define = f"EC_OP_DIR_{entry['name']}"
        expected_val = int(entry["opcode_hex"], 16)
        require(define_name in hdr_defines, f"Missing {define_name} in ec_protocol.h")
        require(
            hdr_defines[define_name] == expected_val,
            f"Mismatch for {define_name}: JSON={hex(expected_val)} hdr={hex(hdr_defines[define_name])}",
        )
        require(dir_define in hdr_dirs, f"Missing {dir_define} in ec_protocol.h")
        require(
            hdr_dirs[dir_define] == entry["direction"],
            f"Direction mismatch for {entry['name']}: JSON={entry['direction']!r} hdr={hdr_dirs[dir_define]!r}",
        )

    require("EC_AP_I2C_TARGET_ADDR_7BIT      0x38U" in hdr, "Missing EC_AP_I2C_TARGET_ADDR_7BIT in header")
    require("EC_CHARGE_MAX_VOLTAGE_MV        4208U" in hdr, "Missing EC_CHARGE_MAX_VOLTAGE_MV in header")
    require("EC_CHARGE_MAX_CURRENT_MA        2048U" in hdr, "Missing EC_CHARGE_MAX_CURRENT_MA in header")
    require("EC_ERR_UNSUPPORTED              0xFEU" in hdr, "Missing EC_ERR_UNSUPPORTED in header")
    print("[PASS] Protocol parity: ap_ec_i2c_protocol.json <-> ec_protocol.h (8/8 opcodes + direction + safety flags)")


def check_overlay_and_renode_contracts() -> None:
    overlay = OVERLAY_PATH.read_text(encoding="utf-8")
    repl = RENODE_REPL.read_text(encoding="utf-8")
    resc = RENODE_RESC.read_text(encoding="utf-8")

    # 1. Overlay INA232 addresses strictly {0x48, 0x49, 0x4a, 0x4b}
    overlay_ina = {int(m.group(1), 16) for m in re.finditer(r"ina232@([0-9a-fA-F]+)", overlay)}
    require(
        overlay_ina == EXPECTED_INA232_ADDRS,
        f"Overlay INA232 addresses mismatch: got {[hex(a) for a in sorted(overlay_ina)]}, "
        f"expected {[hex(a) for a in sorted(EXPECTED_INA232_ADDRS)]}",
    )

    # 2. Overlay &i2c1 timings matches ec_i2c_calc_timingr(160 MHz, 400 kHz)
    m_tim = re.search(r"timings\s*=\s*<(\d+)\s+(\d+)\s+0x([0-9a-fA-F]+)>\s*;", overlay)
    require(m_tim is not None, "Missing `timings = <160000000 400000 0x...>;` in openphone_ec_revb.overlay")
    pclk_hz, bus_hz, timingr = int(m_tim.group(1)), int(m_tim.group(2)), int(m_tim.group(3), 16)
    require(pclk_hz == 160000000 and bus_hz == 400000, f"Unexpected overlay timings clock/bus: {pclk_hz}/{bus_hz}")
    require(
        timingr == EXPECTED_TIMINGR_160M_400K,
        f"Overlay TIMINGR {hex(timingr)} != ec_i2c_calc_timingr(160 MHz, 400 kHz) = {hex(EXPECTED_TIMINGR_160M_400K)}",
    )

    # 3. Outputs moved out of gpio-keys into zephyr,user with physical GPIO_ACTIVE_HIGH (PB12 OD active-LOW)
    require("zephyr,user" in overlay, "Expected zephyr,user node for EC outputs in overlay")
    require("nor-mux-en-n-gpios  = <&gpiob 4 GPIO_ACTIVE_HIGH>" in overlay, "U43 EN_N must use physical GPIO_ACTIVE_HIGH")
    require("nor-mux-sel-gpios   = <&gpiob 3 GPIO_ACTIVE_HIGH>" in overlay, "U43 SEL must use physical GPIO_ACTIVE_HIGH")
    require("rot-ec-oe-gpios     = <&gpiob 1 GPIO_ACTIVE_HIGH>" in overlay, "PB1 ROT_EC_OE missing or wrong polarity")
    require("rot-ap-oe-gpios     = <&gpiob 2 GPIO_ACTIVE_HIGH>" in overlay, "PB2 ROT_AP_OE missing or wrong polarity")
    require(
        "ap-int-n-gpios      = <&gpiob 12 (GPIO_OPEN_DRAIN | GPIO_ACTIVE_LOW)>" in overlay,
        "PB12 EC_AP_INT_N must stay GPIO_OPEN_DRAIN | GPIO_ACTIVE_LOW",
    )
    keys_match = re.search(r"ec_input_gpios\s*\{\s*compatible\s*=\s*\"gpio-keys\";(.*?)\n    \};", overlay, re.DOTALL)
    require(keys_match is not None, "Missing gpio-keys block in overlay")
    keys_block = keys_match.group(1)
    require("label =" not in keys_block, "Deprecated `label =` properties must be removed from gpio-keys")
    for forbidden_in_keys in ("ap_rst_rel", "nor_mux_sel", "nor_mux_en_n", "audio_mux_sel", "osc_12m288_en", "rot_ec_oe"):
        require(forbidden_in_keys not in keys_block, f"Output {forbidden_in_keys} must not live inside gpio-keys")

    # 4. D1-R2 partition offsets in overlay
    for expected_reg in (
        "<0x00000000 0x00080000>",
        "<0x00080000 0x00380000>",
        "<0x00400000 0x00380000>",
        "<0x00780000 0x01780000>",
        "<0x01F00000 0x00040000>",
        "<0x01F40000 0x00040000>",
        "<0x01F80000 0x00080000>",
    ):
        require(expected_reg in overlay, f"Missing D1-R2 partition {expected_reg} in overlay")

    # 5. Renode 1.17.1 .repl parity & honesty — verify ALL 7 declared children (B13)
    require('using "platforms/cpus/stm32u575.repl"' not in repl, ".repl must not reference non-existent stm32u575.repl")
    require("I2C.DummyI2CSlave" not in repl, ".repl must use Mocks.DummyI2CSlave, not non-existent I2C.DummyI2CSlave")
    require("@ sysbus 0x90000000" not in repl, ".repl must not fake SPI3 NOR as bare sysbus MappedMemory")
    require("size: 0x02000000" in repl, ".repl NOR backing must be 32 MiB (0x02000000)")

    expected_repl_children = [
        ("bq25890", r"bq25890:\s+Mocks\.DummyI2CSlave\s+@\s+i2c1\s+0x6[Aa]\b", "sysbus.i2c1.bq25890"),
        ("ina232_rs1", r"ina232_rs1:\s+Mocks\.DummyI2CSlave\s+@\s+i2c1\s+0x48\b", "sysbus.i2c1.ina232_rs1"),
        ("ina232_rs2", r"ina232_rs2:\s+Mocks\.DummyI2CSlave\s+@\s+i2c1\s+0x49\b", "sysbus.i2c1.ina232_rs2"),
        ("ina232_rs3", r"ina232_rs3:\s+Mocks\.DummyI2CSlave\s+@\s+i2c1\s+0x4[Aa]\b", "sysbus.i2c1.ina232_rs3"),
        ("ina232_rs4", r"ina232_rs4:\s+Mocks\.DummyI2CSlave\s+@\s+i2c1\s+0x4[Bb]\b", "sysbus.i2c1.ina232_rs4"),
        ("fusb302b", r"fusb302b:\s+Mocks\.DummyI2CSlave\s+@\s+i2c3\s+0x22\b", "sysbus.i2c3.fusb302b"),
        ("u24_nor", r"u24_nor:\s+SPI\.Micron_MT25Q\s+@\s+spi3\b", "sysbus.spi3.u24_nor"),
    ]
    for child_name, repl_pat, resc_ref in expected_repl_children:
        require(re.search(repl_pat, repl) is not None, f"Renode .repl missing required child {child_name}")

    repl_ina = {
        int(m.group(1), 16)
        for m in re.finditer(r"ina232_rs\d+:\s+Mocks\.DummyI2CSlave\s+@\s+i2c1\s+0x([0-9a-fA-F]+)", repl)
    }
    require(
        repl_ina == EXPECTED_INA232_ADDRS,
        f"Renode .repl INA232 addresses mismatch: got {[hex(a) for a in sorted(repl_ina)]}, "
        f"expected {[hex(a) for a in sorted(EXPECTED_INA232_ADDRS)]}",
    )

    # 6. Renode .resc invokes verification macro, resolves ALL 7 children, and emits sentinel
    macro_m = re.search(r'macro\s+verify_platform\s*"""(.*?)"""', resc, re.DOTALL)
    require(macro_m is not None, "test_ec_bringup.resc missing `macro verify_platform` block")
    verify_body = macro_m.group(1)
    for child_name, _repl_pat, resc_ref in expected_repl_children:
        require(
            resc_ref in verify_body,
            f"test_ec_bringup.resc $verify_platform must explicitly verify {resc_ref} ({child_name})",
        )
    require("runMacro $verify_platform" in resc, "test_ec_bringup.resc must invoke `runMacro $verify_platform`")
    require(RENODE_SENTINEL in verify_body, f"test_ec_bringup.resc $verify_platform must emit {RENODE_SENTINEL}")

    # 7. Static EXTI-line uniqueness & Zephyr B01/B03/B11/NEW-1/N5 checks on zephyr_main.c
    zmain = (SRC_DIR / "zephyr_main.c").read_text(encoding="utf-8")

    # 7a. Parse overlay gpio-keys node labels -> (port, pin)
    overlay_inputs: dict[str, tuple[str, int]] = {}
    for m in re.finditer(
        r"([a-z0-9_]+)\s*:\s*[a-z0-9_]+\s*\{\s*gpios\s*=\s*<&(gpio[a-z])\s+(\d+)\b",
        keys_block,
        re.DOTALL,
    ):
        overlay_inputs[m.group(1)] = (m.group(2), int(m.group(3)))
    require(
        len(overlay_inputs) == 8,
        f"Expected 8 gpio-keys inputs in overlay, found {len(overlay_inputs)}: {sorted(overlay_inputs)}",
    )
    require(overlay_inputs.get("kill_sw_mic_n") == ("gpioc", 8), "Locked pad kill_sw_mic_n must remain PC8")
    require(overlay_inputs.get("kill_sw_gnss") == ("gpioa", 8), "Locked pad kill_sw_gnss must remain PA8")

    # Map C gpio_dt_spec variable -> DT nodelabel
    var_to_label: dict[str, str] = {}
    for m in re.finditer(
        r"static\s+const\s+struct\s+gpio_dt_spec\s+([a-z0-9_]+)\s*=\s*GPIO_DT_SPEC_GET\s*\(\s*DT_NODELABEL\(([a-z0-9_]+)\)\s*,\s*gpios\s*\)",
        zmain,
    ):
        var_to_label[m.group(1)] = m.group(2)

    # Extract irq_inputs[] table in configure_input_gpios_and_irqs()
    irq_tbl_m = re.search(r"irq_inputs\[\]\s*=\s*\{(.*?)\};", zmain, re.DOTALL)
    require(irq_tbl_m is not None, "zephyr_main.c missing irq_inputs[] table in configure_input_gpios_and_irqs()")
    irq_vars = re.findall(r"\{\s*&([a-z0-9_]+)\s*,\s*GPIO_INT_", irq_tbl_m.group(1))
    require(len(irq_vars) == 7, f"Expected 7 pairwise-unique EXTI IRQ inputs, got {len(irq_vars)}: {irq_vars}")

    seen_exti_lines: dict[int, tuple[str, str]] = {}
    irq_labels: set[str] = set()
    for var_name in irq_vars:
        require(var_name in var_to_label, f"IRQ variable {var_name} missing GPIO_DT_SPEC_GET mapping")
        label = var_to_label[var_name]
        require(label in overlay_inputs, f"IRQ nodelabel {label} missing from overlay gpio-keys")
        port, pin = overlay_inputs[label]
        require(
            pin not in seen_exti_lines,
            f"STM32 EXTI{pin} collision between {seen_exti_lines.get(pin)} and ({port}, {label})",
        )
        seen_exti_lines[pin] = (port, label)
        irq_labels.add(label)

    # Confirm kill_sw_gnss (PA8, line 8) is NOT IRQ-configured and IS polled every <= 250 ms
    require("kill_sw_gnss" not in irq_labels, "kill_sw_gnss (PA8) must NOT be in irq_inputs[] (EXTI8 collides with PC8)")
    require(
        "gpio_pin_configure_dt(&kill_sw_gnss_gpio, GPIO_INPUT)" in zmain,
        "kill_sw_gnss_gpio (PA8) must be configured as plain GPIO_INPUT",
    )
    require(
        "EC_MAIN_POLL_MS      250U" in zmain and "poll_gnss_kill_switch_250ms();" in zmain,
        "zephyr_main.c must poll PA8 (kill_sw_gnss) at <= 250 ms cadence in main()",
    )

    # 7b. B03: real Zephyr STM32U5 RCC compatible, strict domain clock #if/#else, return 0U & PM resume notifier
    require("st_stm32u5_rcc" in zmain, "zephyr_main.c must use st_stm32u5_rcc (not st_stm32_rcc)")
    require("st_stm32_rcc" not in zmain, "zephyr_main.c must NOT reference stale st_stm32_rcc")
    require(
        "DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 1, bus)" in zmain
        and "DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 0, bus)" in zmain
        and "#else" in zmain
        and "ec_i2c1_select_clock_hz(" in zmain,
        "zephyr_main.c must use strict #if/#else + ec_i2c1_select_clock_hz (no PCLK fallback when domain clock exists)",
    )
    require(
        "DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 1, bits)" in zmain
        and "DT_CLOCKS_CELL_BY_IDX(DT_NODELABEL(i2c1), 0, bits)" in zmain,
        "zephyr_main.c missing DT_CLOCKS_CELL_BY_IDX bits lookup (domain idx 1 + pclk idx 0)",
    )
    require("return 0U;" in zmain and "EC_STM32U5_PCLK_HZ" not in zmain, "zephyr_main.c must return 0U on clock lookup failure (no silent 160 MHz fallback)")
    require(
        "ec_i2c1_revalidate_timing(" in zmain
        and "openphone_ec_on_clock_or_resume" in zmain
        and "pm_notifier_register(&g_pm_notifier)" in zmain,
        "zephyr_main.c missing ec_i2c1_revalidate_timing + PM resume notifier registration",
    )

    # 7c. B01/B11/R3-1/N1/N5: deferred OPAJ journal, EC_NV_EMPTY, switch validity, i2c_target_ready, and non-fatal main()
    require("g_ec_state.defer_rot_commit_to_gate = true;" in zmain, "zephyr_main.c must set defer_rot_commit_to_gate = true")
    require("g_boot_gate_in_progress" in zmain, "zephyr_main.c missing g_boot_gate_in_progress guard")
    require("should_trigger_wdog" in zmain and "do_cold_start" in zmain, "zephyr_main.c missing watchdog/cold-start flags")
    require("if (should_trigger_wdog || do_cold_start)" in zmain, "zephyr_main.c must route both watchdog and cold-start to boot gate")
    require("ec_boot_gate_release(&g_ec_state, &g_zephyr_hal, &br)" in zmain or "ec_boot_gate_release(&g_ec_state, &g_zephyr_hal, br)" in zmain,
            "zephyr_main.c must call ec_boot_gate_release()")
    require("g_cold_start_requested" in zmain, "zephyr_main.c missing BTN_POWER cold-start trigger")
    require(
        "zephyr_nv_save_journal" in zmain and "zephyr_nv_load_journal" in zmain and "zephyr_nv_clear_journal" in zmain
        and "return EC_NV_EMPTY;" in zmain,
        "zephyr_main.c missing 2-phase OPAJ NV journal hooks or EC_NV_EMPTY",
    )
    require(
        "ec_run_aux_init_and_boot_gate(" in zmain
        and "ec_poll_gnss_and_retry_int(" in zmain
        and "ec_i2c1_select_clock_hz(" in zmain
        and "pm_notifier_register(&g_pm_notifier)" in zmain
        and "return EC_NV_EMPTY;" in zmain,
        "zephyr_main.c missing shared host-testable aux-init/poll/clock/PM/EC_NV_EMPTY wiring",
    )

    # Confirm main() has ZERO `return` statements between ec_core_state_init() and ec_run_aux_init_and_boot_gate()!
    main_m = re.search(r"int\s+main\s*\(\s*void\s*\)\s*\{(.*)", zmain, re.DOTALL)
    require(main_m is not None, "zephyr_main.c missing main()")
    main_body = main_m.group(1)
    init_idx = main_body.find("ec_core_state_init(")
    gate_idx = main_body.find("ec_run_aux_init_and_boot_gate(")
    require(init_idx != -1 and gate_idx != -1 and init_idx < gate_idx, "zephyr_main.c main() must call ec_core_state_init before ec_run_aux_init_and_boot_gate")
    aux_region = main_body[init_idx:gate_idx]
    require(
        re.search(r"\breturn\b", aux_region) is None,
        "zephyr_main.c main() must NEVER return on auxiliary init failures before reaching boot gate!",
    )

    print("[PASS] Overlay, EXTI uniqueness, Zephyr B01/B03/B11/NEW-1 & Renode 1.17.1 7-child parity")


def compile_and_run_host_tests(cc: str) -> None:
    with tempfile.TemporaryDirectory(prefix="openphone-ec-test-") as td:
        tmp = Path(td)
        test_bin = tmp / "test_ec_core"
        cli_bin = tmp / "ec_verify_cli"

        cmd_test = [
            cc,
            *CC_FLAGS,
            f"-I{INC_DIR}",
            *[str(p) for p in CORE_SRCS],
            str(TEST_DIR / "test_ec_core.c"),
            "-o",
            str(test_bin),
        ]
        comp_test = subprocess.run(cmd_test, capture_output=True, text=True, check=False)
        require(comp_test.returncode == 0, f"test_ec_core compile failed:\n{comp_test.stderr}")

        run_test = subprocess.run([str(test_bin)], capture_output=True, text=True, check=False)
        sys.stdout.write(run_test.stdout)
        check_no_sanitizer_stderr("test_ec_core", run_test.stderr)
        require(run_test.returncode == 0, f"test_ec_core failed ({run_test.returncode}):\n{run_test.stderr}")

        # Compile ec_verify_cli with exact CLI_SRCS (matching cross-slice check_prefab_sw_track.py too)
        cmd_cli = [
            cc,
            *CC_FLAGS,
            f"-I{INC_DIR}",
            *[str(p) for p in CLI_SRCS],
            str(TEST_DIR / "ec_verify_cli.c"),
            "-o",
            str(cli_bin),
        ]
        comp_cli = subprocess.run(cmd_cli, capture_output=True, text=True, check=False)
        require(comp_cli.returncode == 0, f"ec_verify_cli compile failed:\n{comp_cli.stderr}")

        # Build a real D1-R2 32 MiB NOR image and verify CLI exit codes + JSON contract.
        key = default_rot_key()
        nor = bytearray(b"\xFF" * NOR_TOTAL_SIZE)
        boot_idb = build_opbn_region(key, slot_id=0, rollback_counter=2, flags=OPBN_FLAG_IDB, payload=build_boot_idb_payload())
        env_a = build_opem(seq=4, active_slot=0, tries=3, boot_ok=1, min_rollback=2, last_good=0)
        slot_a = build_opbn_region(key, slot_id=0, rollback_counter=2, flags=OPBN_FLAG_NORMAL, payload=b"SPL_A" * 256)
        slot_b = build_opbn_region(key, slot_id=1, rollback_counter=2, flags=OPBN_FLAG_NORMAL, payload=b"SPL_B" * 256)
        nor[NOR_BOOT_IDB_OFF : NOR_BOOT_IDB_OFF + len(boot_idb)] = boot_idb
        nor[NOR_ENV_A_OFF : NOR_ENV_A_OFF + len(env_a)] = env_a
        nor[NOR_BOOT_A_OFF : NOR_BOOT_A_OFF + len(slot_a)] = slot_a
        nor[NOR_BOOT_B_OFF : NOR_BOOT_B_OFF + len(slot_b)] = slot_b

        img_path = tmp / "u24_valid.bin"
        img_path.write_bytes(nor)

        def run_cli(label: str, args: list[str], expected_rc: int) -> dict:
            proc = subprocess.run([str(cli_bin), *args], capture_output=True, text=True, check=False)
            check_no_sanitizer_stderr(f"ec_verify_cli ({label})", proc.stderr)
            require(
                proc.returncode == expected_rc,
                f"ec_verify_cli ({label}): expected rc={expected_rc}, got {proc.returncode}: "
                f"stdout={proc.stdout!r} stderr={proc.stderr!r}",
            )
            return json.loads(proc.stdout)

        # Case 1: valid Slot A with --floor 2 and --expect-slot 0.
        j1 = run_cli(
            "valid_slot_a",
            ["--verify-nor-image", str(img_path), "--floor", "2", "--expect-slot", "0", "--json"],
            0,
        )
        require(
            j1["ok"] is True
            and j1["idb_verified"] is True
            and j1["selected_slot"] == 0
            and j1["rollback_counter"] == 2
            and j1["trusted_floor"] == 2
            and j1["ap_npor_released"] is True
            and j1["bbm_ok"] is True
            and j1["env_source"] == "env_meta_a",
            f"Unexpected Case 1 JSON: {j1!r}",
        )

        # Case 2: --expect-slot mismatch -> exit 3.
        j1_mismatch = run_cli(
            "expect_slot_mismatch",
            ["--verify-nor-image", str(img_path), "--expect-slot", "1", "--json"],
            3,
        )
        require(j1_mismatch["ok"] is False and j1_mismatch["error"] == "err_slot_mismatch", f"Unexpected: {j1_mismatch!r}")

        # Case 3: --floor 5 rejects rollback_counter=2 image even with valid sig -> exit 3.
        j_floor = run_cli(
            "floor_reject",
            ["--verify-nor-image", str(img_path), "--floor", "5", "--json"],
            3,
        )
        require(
            j_floor["ok"] is False and j_floor["ap_npor_released"] is False and j_floor["error"] == "err_rollback",
            f"Unexpected floor reject JSON: {j_floor!r}",
        )

        # Case 4: tampered boot_idb -> exit 3 even with valid Slot A & Slot B.
        nor_idb_bad = bytearray(nor)
        nor_idb_bad[NOR_BOOT_IDB_OFF + 0x8000] ^= 0xFF
        idb_bad_path = tmp / "u24_idb_bad.bin"
        idb_bad_path.write_bytes(nor_idb_bad)
        j_idb = run_cli("boot_idb_tamper", ["--verify-nor-image", str(idb_bad_path), "--json"], 3)
        require(
            j_idb["ok"] is False and j_idb["idb_verified"] is False and j_idb["ap_npor_released"] is False,
            f"Unexpected boot_idb tamper JSON: {j_idb!r}",
        )

        # Case 5: wrong key -> rc=3, AP_NPOR LOW.
        wrong_key_hex = hashlib.sha256(b"wrong-key").hexdigest()
        j2 = run_cli(
            "wrong_key",
            ["--verify-nor-image", str(img_path), "--key-hex", wrong_key_hex, "--json"],
            3,
        )
        require(j2["ok"] is False and j2["ap_npor_released"] is False, f"Unexpected wrong_key JSON: {j2!r}")

        # Case 6: tampered Slot A -> fallback Slot B.
        nor_fb = bytearray(nor)
        nor_fb[NOR_BOOT_A_OFF + 128] ^= 0x01
        fb_path = tmp / "u24_fallback.bin"
        fb_path.write_bytes(nor_fb)
        j3 = run_cli(
            "fallback_b",
            ["--verify-nor-image", str(fb_path), "--expect-slot", "1", "--json"],
            0,
        )
        require(
            j3["ok"] is True and j3["selected_slot"] == 1 and j3["fallback_used"] is True and j3["ap_npor_released"] is True,
            f"Unexpected fallback JSON: {j3!r}",
        )

        # Case 7: both tampered -> rc=3, AP_NPOR LOW (default allow_recovery=false).
        nor_bad = bytearray(nor_fb)
        nor_bad[NOR_BOOT_B_OFF + 128] ^= 0x01
        bad_path = tmp / "u24_bad.bin"
        bad_path.write_bytes(nor_bad)
        j4 = run_cli("both_bad", ["--verify-nor-image", str(bad_path), "--json"], 3)
        require(j4["ok"] is False and j4["ap_npor_released"] is False and j4["recovery_used"] is False, f"Unexpected both_bad JSON: {j4!r}")

        # Case 8: --idb-floor 3 rejects boot_idb rollback_counter=2 even when --floor 2 passes slots.
        j_idb_floor = run_cli(
            "idb_floor_reject",
            ["--verify-nor-image", str(img_path), "--floor", "2", "--idb-floor", "3", "--json"],
            3,
        )
        require(
            j_idb_floor["ok"] is False
            and j_idb_floor["idb_verified"] is False
            and j_idb_floor["trusted_idb_floor"] == 3
            and j_idb_floor["error"] == "err_rollback",
            f"Unexpected idb_floor reject JSON: {j_idb_floor!r}",
        )

        # Case 9: explicit --allow-recovery boots verified recovery (flags=1) when both normal slots fail!
        nor_rec = bytearray(nor_bad)
        rec_region = build_opbn_region(key, slot_id=0, rollback_counter=2, flags=OPBN_FLAG_RECOVERY, payload=b"REC" * 128)
        nor_rec[NOR_RECOVERY_OFF : NOR_RECOVERY_OFF + len(rec_region)] = rec_region
        rec_path = tmp / "u24_recovery.bin"
        rec_path.write_bytes(nor_rec)
        j_rec_default = run_cli("recovery_default_halt", ["--verify-nor-image", str(rec_path), "--json"], 3)
        require(j_rec_default["ok"] is False and j_rec_default["recovery_used"] is False, f"Default must halt: {j_rec_default!r}")
        j_rec_allow = run_cli("recovery_explicit", ["--verify-nor-image", str(rec_path), "--allow-recovery", "--json"], 0)
        require(
            j_rec_allow["ok"] is True
            and j_rec_allow["recovery_used"] is True
            and j_rec_allow["selected_slot"] == 2
            and j_rec_allow["ap_npor_released"] is True,
            f"Explicit --allow-recovery failed: {j_rec_allow!r}",
        )
        # R3-1: recovery MUST be rejected by --expect-slot 0 (never masquerade as Slot A!)
        j_rec_mismatch = run_cli(
            "recovery_reject_expect_slot_0",
            ["--verify-nor-image", str(rec_path), "--allow-recovery", "--expect-slot", "0", "--json"],
            3,
        )
        require(
            j_rec_mismatch["ok"] is False and j_rec_mismatch["error"] == "err_slot_mismatch",
            f"Recovery must reject --expect-slot 0: {j_rec_mismatch!r}",
        )

        # Case 10: short boot_idb payload (B10: < 32644 B) rejected with err_format.
        nor_short_idb = bytearray(nor)
        short_idb = build_opbn_region(key, slot_id=0, rollback_counter=2, flags=OPBN_FLAG_IDB, payload=b"X" * 16)
        nor_short_idb[NOR_BOOT_IDB_OFF : NOR_BOOT_IDB_OFF + len(short_idb)] = short_idb
        short_idb_path = tmp / "u24_short_idb.bin"
        short_idb_path.write_bytes(nor_short_idb)
        j_short = run_cli("boot_idb_short", ["--verify-nor-image", str(short_idb_path), "--json"], 3)
        require(j_short["ok"] is False and j_short["error"] == "err_format", f"Unexpected short idb JSON: {j_short!r}")

        print("[PASS] ec_verify_cli 32 MiB D1-R2 NOR smoke (10/10 cases incl. --idb-floor, --allow-recovery, B10)")


def run_remote_renode() -> None:
    host = os.environ.get("CG_SOLVER_HOST", "").strip()
    if not host:
        print("[SKIP] --remote requested but CG_SOLVER_HOST is not set")
        return
    runner = REPO_ROOT / "scripts" / "run_remote_solver.sh"
    cmd = [
        str(runner),
        "--workdir",
        str(RENODE_DIR),
        "--",
        "renode",
        "--disable-xwt",
        "--console",
        "-e",
        "include @/work/test_ec_bringup.resc; quit",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    require(proc.returncode == 0, f"Remote Renode exited {proc.returncode}:\n{combined}")
    require(RENODE_SENTINEL in combined, f"Remote Renode missing sentinel {RENODE_SENTINEL}:\n{combined}")
    for child in ("bq25890", "ina232_rs1", "ina232_rs2", "ina232_rs3", "ina232_rs4", "fusb302b", "u24_nor"):
        require(child in combined, f"Remote Renode output missing required peripheral {child!r}:\n{combined}")
    for err_tok in ("Exception", "Could not", "Error loading", "There is no", "No such"):
        require(err_tok not in combined, f"Remote Renode reported {err_tok!r}:\n{combined}")
    print("[PASS] Remote Renode 1.17.1 platform load & 7-child verification macro check")


def main() -> int:
    ap = argparse.ArgumentParser(description="Test OpenPhone Rev B Zephyr EC firmware.")
    ap.add_argument("--cc", default=os.environ.get("CC", "cc"), help="C11 compiler binary (default: cc)")
    ap.add_argument("--remote", action="store_true", help="Also run Renode platform load via CG_SOLVER_HOST")
    args = ap.parse_args()

    check_no_heap_in_core()
    check_protocol_parity()
    check_overlay_and_renode_contracts()
    compile_and_run_host_tests(args.cc)

    if args.remote:
        run_remote_renode()

    print("[PASS] scripts/test_firmware_ec.py completed cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
