#!/usr/bin/env python3
"""Host verification harness for OpenPhone Rev B Zephyr STM32U575 EC firmware.

Checks:
  1. Strict C11 (-std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined)
     compile & execution of firmware/ec/tests/test_ec_core.c.
  2. Strict compile & 32 MiB NOR image smoke test of ec_verify_cli
     (valid Slot A, tampered A -> fallback B, both tampered -> exit 3, wrong key -> exit 3).
  3. Zero dynamic allocation audit over firmware/ec/src/*.c.
  4. Opcode parity between firmware/ec/protocol/ap_ec_i2c_protocol.json and
     firmware/ec/include/ec_protocol.h.
  5. Optional --remote Renode 1.17.1 platform load check via scripts/run_remote_solver.sh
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
RENODE_DIR = EC_DIR / "renode"

NOR_TOTAL_SIZE = 0x02000000
NOR_BOOT_A_OFF = 0x00010000
NOR_BOOT_B_OFF = 0x00410000
NOR_ENV_A_OFF = 0x01F10000
NOR_ENV_B_OFF = 0x01F50000

OPBN_MAGIC = 0x4E42504F
OPEM_MAGIC = 0x4D45504F

CORE_SRCS = [
    SRC_DIR / "ec_sha256.c",
    SRC_DIR / "ec_i2c_timing.c",
    SRC_DIR / "ec_boot_verify.c",
    SRC_DIR / "ec_protocol.c",
    SRC_DIR / "ec_wake.c",
    SRC_DIR / "zephyr_main.c",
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


def build_opbn_slot(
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
    assert len(hdr) == 128
    return hdr + payload


def check_no_heap_in_core() -> None:
    banned_re = re.compile(r"\b(malloc|calloc|realloc|free)\s*\(")
    for src in CORE_SRCS:
        text = src.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            # Ignore comments containing words.
            stripped = line.strip()
            if stripped.startswith("*") or stripped.startswith("//"):
                continue
            if banned_re.search(line):
                raise RuntimeError(f"Dynamic allocation forbidden in EC core: {src}:{lineno}: {line.strip()}")
    print("[PASS] Zero dynamic allocation in firmware/ec/src/*.c")


def check_protocol_parity() -> None:
    proto = json.loads(PROTO_JSON.read_text(encoding="utf-8"))
    hdr = PROTO_HDR.read_text(encoding="utf-8")

    assert proto["schema_version"] == "0.1.0"
    assert proto["bus_id"] == "ap_ec_i2c"
    assert proto["target_addr_7bit"] == "0x38"
    assert proto["io_voltage_v"] == 1.8
    assert proto["ec_i2c1_sda_hold_ns"] == 150
    opcodes = proto["opcodes"]
    assert len(opcodes) == 8, f"Expected 8 opcodes, got {len(opcodes)}"

    hdr_defines: dict[str, int] = {}
    for m in re.finditer(r"#define\s+(EC_OP_[A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+)U", hdr):
        hdr_defines[m.group(1)] = int(m.group(2), 16)

    assert len(hdr_defines) == 8, f"Expected 8 EC_OP_* defines in header, got {len(hdr_defines)}"

    for entry in opcodes:
        for flag in ("actuates_kill_switch", "relaxes_jeita_ovp", "bypasses_rot_verify", "mutates_boot_policy"):
            assert entry[flag] is False, f"{entry['name']}.{flag} must be false"
        define_name = f"EC_OP_{entry['name']}"
        expected_val = int(entry["opcode_hex"], 16)
        assert define_name in hdr_defines, f"Missing {define_name} in ec_protocol.h"
        assert hdr_defines[define_name] == expected_val, (
            f"Mismatch for {define_name}: JSON={hex(expected_val)} hdr={hex(hdr_defines[define_name])}"
        )

    assert "EC_AP_I2C_TARGET_ADDR_7BIT      0x38U" in hdr
    assert "EC_CHARGE_MAX_VOLTAGE_MV        4208U" in hdr
    assert "EC_CHARGE_MAX_CURRENT_MA        2048U" in hdr
    assert "EC_ERR_UNSUPPORTED              0xFEU" in hdr
    print("[PASS] Protocol parity: ap_ec_i2c_protocol.json <-> ec_protocol.h (8/8 opcodes + safety flags)")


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
        subprocess.run(cmd_test, check=True)
        subprocess.run([str(test_bin)], check=True)

        cmd_cli = [
            cc,
            *CC_FLAGS,
            f"-I{INC_DIR}",
            *[str(p) for p in CORE_SRCS],
            str(TEST_DIR / "ec_verify_cli.c"),
            "-o",
            str(cli_bin),
        ]
        subprocess.run(cmd_cli, check=True)

        # Build a real 32 MiB NOR image and verify CLI exit codes + JSON contract.
        key = default_rot_key()
        nor = bytearray(b"\xFF" * NOR_TOTAL_SIZE)
        env_a = build_opem(seq=4, active_slot=0, tries=3, boot_ok=1, min_rollback=2, last_good=0)
        slot_a = build_opbn_slot(key, slot_id=0, rollback_counter=2, flags=0, payload=b"SPL_A" * 256)
        slot_b = build_opbn_slot(key, slot_id=1, rollback_counter=2, flags=0, payload=b"SPL_B" * 256)
        nor[NOR_ENV_A_OFF : NOR_ENV_A_OFF + len(env_a)] = env_a
        nor[NOR_BOOT_A_OFF : NOR_BOOT_A_OFF + len(slot_a)] = slot_a
        nor[NOR_BOOT_B_OFF : NOR_BOOT_B_OFF + len(slot_b)] = slot_b

        img_path = tmp / "u24_valid.bin"
        img_path.write_bytes(nor)

        # Case 1: valid Slot A.
        r1 = subprocess.run(
            [str(cli_bin), "--verify-nor-image", str(img_path), "--expect-slot", "0", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r1.returncode == 0, f"expected rc=0, got {r1.returncode}: {r1.stdout} {r1.stderr}"
        j1 = json.loads(r1.stdout)
        assert j1["ok"] is True and j1["selected_slot"] == 0 and j1["rollback_counter"] == 2
        assert j1["ap_npor_released"] is True and j1["bbm_ok"] is True and j1["env_source"] == "env_meta_a"

        # Case 2: wrong key -> rc=3, AP_NPOR LOW.
        wrong_key_hex = hashlib.sha256(b"wrong-key").hexdigest()
        r2 = subprocess.run(
            [str(cli_bin), "--verify-nor-image", str(img_path), "--key-hex", wrong_key_hex, "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r2.returncode == 3, f"expected rc=3 for wrong key, got {r2.returncode}"
        j2 = json.loads(r2.stdout)
        assert j2["ok"] is False and j2["ap_npor_released"] is False

        # Case 3: tampered Slot A -> fallback Slot B.
        nor_fb = bytearray(nor)
        nor_fb[NOR_BOOT_A_OFF + 128] ^= 0x01
        fb_path = tmp / "u24_fallback.bin"
        fb_path.write_bytes(nor_fb)
        r3 = subprocess.run(
            [str(cli_bin), "--verify-nor-image", str(fb_path), "--expect-slot", "1", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r3.returncode == 0, f"expected rc=0 on fallback, got {r3.returncode}: {r3.stdout}"
        j3 = json.loads(r3.stdout)
        assert j3["ok"] is True and j3["selected_slot"] == 1 and j3["fallback_used"] is True

        # Case 4: both tampered -> rc=3, AP_NPOR LOW.
        nor_bad = bytearray(nor_fb)
        nor_bad[NOR_BOOT_B_OFF + 128] ^= 0x01
        bad_path = tmp / "u24_bad.bin"
        bad_path.write_bytes(nor_bad)
        r4 = subprocess.run(
            [str(cli_bin), "--verify-nor-image", str(bad_path), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r4.returncode == 3, f"expected rc=3 when both bad, got {r4.returncode}"
        j4 = json.loads(r4.stdout)
        assert j4["ok"] is False and j4["ap_npor_released"] is False

        print("[PASS] ec_verify_cli 32 MiB NOR smoke (valid A, wrong key, fallback B, both bad)")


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
        "-e",
        "include @/work/test_ec_bringup.resc; quit",
    ]
    subprocess.run(cmd, check=True)
    print("[PASS] Remote Renode 1.17.1 platform load check")


def main() -> int:
    ap = argparse.ArgumentParser(description="Test OpenPhone Rev B Zephyr EC firmware.")
    ap.add_argument("--cc", default=os.environ.get("CC", "cc"), help="C11 compiler binary (default: cc)")
    ap.add_argument("--remote", action="store_true", help="Also run Renode platform load via CG_SOLVER_HOST")
    args = ap.parse_args()

    check_no_heap_in_core()
    check_protocol_parity()
    compile_and_run_host_tests(args.cc)

    if args.remote:
        run_remote_renode()

    print("[PASS] scripts/test_firmware_ec.py completed cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
