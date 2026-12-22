#!/usr/bin/env python3
"""Bare-metal AArch64 boot-selection smoke harness (pure Python 3 stdlib).

Scope note:
  This is an AArch64 boot-selection smoke test targeting QEMU `-M virt`
  (PL011 UART0 @ 0x09000000, PSCI SYSTEM_OFF 0x84000008, RAM scenario blob @ 0x44000000).
  Full cryptographic SHA-256 + TROPIC01 signature verification of U24 SPI NOR images
  is enforced by the U3 STM32U575 EC (`firmware/ec`) before AP_NPOR release.

The emitted bare-metal AArch64 machine-code image inspects RAM @ 0x44000000:
  - FDT big-endian magic 0xD00DFEED @ +0x0000
  - OPEM magic (0x4D45504F LE), active_slot <= 1, last_good_slot <= 1, boot_ok <= 1 @ +0x1000
  - Exhausted pending slot rule: (boot_ok == 0 && tries_remaining == 0) -> route to last_good_slot
  - Selected OPBN magic (0x4E42504F LE) @ +0x1100 (Slot A) / +0x1200 (Slot B)
    with fallback to alternate slot or HALT.

Scenarios (6):
  1. slot_a_healthy              -> Slot A healthy active boot
  2. ota_slot_b                  -> Pending OTA Slot B active boot (tries > 0)
  3. exhausted_slot_b_rollback_a -> Intact Slot B exhausted (boot_ok=0, tries=0) -> rollback to last_good Slot A
  4. corrupt_slot_b_rollback_a   -> Corrupt Slot B OPBN (tries > 0) -> fallback to Slot A
  5. invalid_active_slot_9       -> Out-of-range OPEM active_slot=9 -> HALT
  6. both_slots_bad_halt         -> Both Slot A & Slot B OPBN corrupt -> HALT

Modes:
  --dry-run   Validate AArch64 binary encoding/branches and execute the actual emitted
              machine-code instructions from 0x40200000 through PL011 UART0 writes and
              PSCI SYSTEM_OFF using a compact built-in AArch64 instruction interpreter.
  --remote    Execute inside cellphone-solvers:v0.1.0 via scripts/run_remote_solver.sh
              when CG_SOLVER_HOST is set.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
AB_IMAGE_DIR = SCRIPT_DIR.parent
REPO_ROOT = AB_IMAGE_DIR.parent.parent
if str(AB_IMAGE_DIR) not in sys.path:
    sys.path.insert(0, str(AB_IMAGE_DIR))

import build_ab_images as ab  # noqa: E402

UART0_BASE = 0x09000000
BOOT_LOAD_ADDR = 0x40200000
SCENARIO_BASE = 0x44000000
PSCI_SYSTEM_OFF_FN = 0x84000008

FDT_OFFSET = 0x0000
OPEM_OFFSET = 0x1000
SLOT_A_OPBN_OFFSET = 0x1100
SLOT_B_OPBN_OFFSET = 0x1200
SCENARIO_BLOB_SIZE = 0x1400  # 5120 bytes (4-byte and 256-byte aligned)

FDT_MAGIC_BE = b"\xd0\x0d\xfe\xed"
FDT_MAGIC_U32_LE = struct.unpack("<I", FDT_MAGIC_BE)[0]  # 0xEDFE0DD0
OPEM_MAGIC_U32_LE = ab.OPEM_MAGIC_U32_LE  # 0x4D45504F
OPBN_MAGIC_U32_LE = ab.OPBN_MAGIC_U32_LE  # 0x4E42504F
CORRUPT_MAGIC_U32_LE = 0xDEADBEEF

SCENARIOS: tuple[str, ...] = (
    "slot_a_healthy",
    "ota_slot_b",
    "exhausted_slot_b_rollback_a",
    "corrupt_slot_b_rollback_a",
    "invalid_active_slot_9",
    "both_slots_bad_halt",
)

MSG_SLOT_A_ACTIVE = "OPENPHONE_AARCH64_SMOKE FDT=OK OPEM=OK SLOT=A OPBN=OK REASON=ACTIVE RESULT=PASS\n"
MSG_SLOT_B_ACTIVE = "OPENPHONE_AARCH64_SMOKE FDT=OK OPEM=OK SLOT=B OPBN=OK REASON=ACTIVE RESULT=PASS\n"
MSG_EXHAUSTED_TO_A = "OPENPHONE_AARCH64_SMOKE FDT=OK OPEM=OK SLOT=A OPBN=OK REASON=EXHAUSTED_ROLLBACK RESULT=PASS\n"
MSG_EXHAUSTED_TO_B = "OPENPHONE_AARCH64_SMOKE FDT=OK OPEM=OK SLOT=B OPBN=OK REASON=EXHAUSTED_ROLLBACK RESULT=PASS\n"
MSG_CORRUPT_FALLBACK_A = "OPENPHONE_AARCH64_SMOKE FDT=OK OPEM=OK SLOT=A OPBN=OK REASON=CORRUPT_FALLBACK RESULT=PASS\n"
MSG_CORRUPT_FALLBACK_B = "OPENPHONE_AARCH64_SMOKE FDT=OK OPEM=OK SLOT=B OPBN=OK REASON=CORRUPT_FALLBACK RESULT=PASS\n"
MSG_HALT = "OPENPHONE_AARCH64_SMOKE RESULT=HALT\n"

EXPECTED_STRINGS: dict[str, str] = {
    "slot_a_healthy": MSG_SLOT_A_ACTIVE,
    "ota_slot_b": MSG_SLOT_B_ACTIVE,
    "exhausted_slot_b_rollback_a": MSG_EXHAUSTED_TO_A,
    "corrupt_slot_b_rollback_a": MSG_CORRUPT_FALLBACK_A,
    "invalid_active_slot_9": MSG_HALT,
    "both_slots_bad_halt": MSG_HALT,
}


class AArch64Asm:
    """Minimal two-pass AArch64 instruction encoder with symbolic branch resolution."""

    def __init__(self) -> None:
        self.items: list[tuple[str, Any]] = []
        self.labels: dict[str, int] = {}

    def label(self, name: str) -> None:
        self.items.append(("label", name))

    def raw(self, word: int) -> None:
        self.items.append(("word", word & 0xFFFFFFFF))

    def movz_x(self, rd: int, imm16: int, shift: int = 0) -> None:
        hw = shift // 16
        self.raw(0xD2800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | rd)

    def movk_x(self, rd: int, imm16: int, shift: int = 0) -> None:
        hw = shift // 16
        self.raw(0xF2800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | rd)

    def movz_w(self, rd: int, imm16: int, shift: int = 0) -> None:
        hw = shift // 16
        self.raw(0x52800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | rd)

    def movk_w(self, rd: int, imm16: int, shift: int = 0) -> None:
        hw = shift // 16
        self.raw(0x72800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | rd)

    def load_u32_w(self, rd: int, val: int) -> None:
        self.movz_w(rd, val & 0xFFFF, 0)
        hi = (val >> 16) & 0xFFFF
        if hi:
            self.movk_w(rd, hi, 16)

    def ldr_w(self, rt: int, rn: int, byte_offset: int = 0) -> None:
        if byte_offset < 0 or byte_offset % 4 != 0 or (byte_offset // 4) > 0xFFF:
            raise ValueError(f"ldr_w offset out of range: {byte_offset}")
        self.raw(0xB9400000 | ((byte_offset // 4) << 10) | (rn << 5) | rt)

    def str_w(self, rt: int, rn: int, byte_offset: int = 0) -> None:
        if byte_offset < 0 or byte_offset % 4 != 0 or (byte_offset // 4) > 0xFFF:
            raise ValueError(f"str_w offset out of range: {byte_offset}")
        self.raw(0xB9000000 | ((byte_offset // 4) << 10) | (rn << 5) | rt)

    def cmp_w(self, rn: int, rm: int) -> None:
        self.raw(0x6B00001F | (rm << 16) | (rn << 5))

    def b_cond(self, cond: int, target: str) -> None:
        self.items.append(("bcond", (cond, target)))

    def b_eq(self, target: str) -> None:
        self.b_cond(0x0, target)

    def b_ne(self, target: str) -> None:
        self.b_cond(0x1, target)

    def b_hi(self, target: str) -> None:
        self.b_cond(0x8, target)

    def cbz_w(self, rt: int, target: str) -> None:
        self.items.append(("cbz_w", (rt, target)))

    def cbnz_w(self, rt: int, target: str) -> None:
        self.items.append(("cbnz_w", (rt, target)))

    def b(self, target: str) -> None:
        self.items.append(("b", target))

    def uart_puts(self, msg: str, uart_reg: int = 1) -> None:
        for ch in msg.encode("ascii"):
            self.movz_w(0, ch)
            self.str_w(0, uart_reg, 0)

    def psci_system_off(self) -> None:
        self.movz_x(0, 0x0008, 0)
        self.movk_x(0, 0x8400, 16)
        self.raw(0xD4000002)  # hvc #0
        self.raw(0x14000000)  # b .

    def assemble(self) -> tuple[bytes, dict[str, int]]:
        words_idx = 0
        labels: dict[str, int] = {}
        for kind, val in self.items:
            if kind == "label":
                if val in labels:
                    raise ValueError(f"duplicate label: {val}")
                labels[val] = words_idx
            else:
                words_idx += 1

        out: list[int] = []
        pc = 0
        for kind, val in self.items:
            if kind == "label":
                continue
            if kind == "word":
                out.append(val)
            elif kind == "b":
                delta = labels[val] - pc
                if not (-(1 << 25) <= delta < (1 << 25)):
                    raise ValueError(f"b target {val} out of imm26 range: {delta}")
                out.append(0x14000000 | (delta & 0x3FFFFFF))
            elif kind == "bcond":
                cond, target = val
                delta = labels[target] - pc
                if not (-(1 << 18) <= delta < (1 << 18)):
                    raise ValueError(f"b.cond target {target} out of imm19 range: {delta}")
                out.append(0x54000000 | ((delta & 0x7FFFF) << 5) | (cond & 0xF))
            elif kind == "cbz_w":
                rt, target = val
                delta = labels[target] - pc
                if not (-(1 << 18) <= delta < (1 << 18)):
                    raise ValueError(f"cbz target {target} out of imm19 range: {delta}")
                out.append(0x34000000 | ((delta & 0x7FFFF) << 5) | (rt & 0x1F))
            elif kind == "cbnz_w":
                rt, target = val
                delta = labels[target] - pc
                if not (-(1 << 18) <= delta < (1 << 18)):
                    raise ValueError(f"cbnz target {target} out of imm19 range: {delta}")
                out.append(0x35000000 | ((delta & 0x7FFFF) << 5) | (rt & 0x1F))
            else:
                raise ValueError(f"unknown asm item: {kind}")
            pc += 1

        self.labels = labels
        return b"".join(struct.pack("<I", w) for w in out), labels


def build_aarch64_ab_proof_bin() -> tuple[bytes, dict[str, int]]:
    """Build bare-metal AArch64 boot-selection smoke image checking FDT + OPEM + OPBN A/B."""
    a = AArch64Asm()

    # x1 = PL011 UART0 (0x09000000)
    # x2 = SCENARIO_BASE (0x44000000)
    # w9 = 1 (upper bound for slot_id / boot_ok)
    a.movz_x(1, UART0_BASE >> 16, 16)
    a.movz_x(2, SCENARIO_BASE >> 16, 16)
    a.movz_w(9, 1)

    # 1. Verify FDT big-endian magic 0xD00DFEED (LE word 0xEDFE0DD0)
    a.ldr_w(3, 2, FDT_OFFSET)
    a.load_u32_w(4, FDT_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("halt_fail")

    # 2. Verify OPEM magic at +0x1000
    a.ldr_w(3, 2, OPEM_OFFSET)
    a.load_u32_w(4, OPEM_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("halt_fail")

    # 3. Load OPEM active_slot (+0x08), tries_remaining (+0x0C), boot_ok (+0x10), last_good_slot (+0x18)
    a.ldr_w(5, 2, OPEM_OFFSET + 0x08)  # w5 = active_slot
    a.ldr_w(6, 2, OPEM_OFFSET + 0x0C)  # w6 = tries_remaining
    a.ldr_w(7, 2, OPEM_OFFSET + 0x10)  # w7 = boot_ok
    a.ldr_w(8, 2, OPEM_OFFSET + 0x18)  # w8 = last_good_slot

    # 4. Enforce OPEM active_slot <= 1, last_good_slot <= 1, boot_ok <= 1
    a.cmp_w(5, 9)
    a.b_hi("halt_fail")
    a.cmp_w(8, 9)
    a.b_hi("halt_fail")
    a.cmp_w(7, 9)
    a.b_hi("halt_fail")

    # 5. Preload OPBN magic constant into w4
    a.load_u32_w(4, OPBN_MAGIC_U32_LE)

    # 6. Check exhausted pending slot: boot_ok == 0 && tries_remaining == 0 -> route to last_good_slot
    a.cbnz_w(7, "try_active_slot")
    a.cbnz_w(6, "try_active_slot")

    # Exhausted pending OTA: route to last_good_slot (w8)
    a.cbz_w(8, "exhausted_to_a")

    a.label("exhausted_to_b")
    a.ldr_w(3, 2, SLOT_B_OPBN_OFFSET)
    a.cmp_w(3, 4)
    a.b_ne("corrupt_b_fallback_a")
    a.uart_puts(MSG_EXHAUSTED_TO_B)
    a.b("shutdown")

    a.label("exhausted_to_a")
    a.ldr_w(3, 2, SLOT_A_OPBN_OFFSET)
    a.cmp_w(3, 4)
    a.b_ne("corrupt_a_fallback_b")
    a.uart_puts(MSG_EXHAUSTED_TO_A)
    a.b("shutdown")

    # 7. Active slot selection (boot_ok == 1 or tries_remaining > 0)
    a.label("try_active_slot")
    a.cbz_w(5, "check_slot_a")

    a.label("check_slot_b")
    a.ldr_w(3, 2, SLOT_B_OPBN_OFFSET)
    a.cmp_w(3, 4)
    a.b_ne("corrupt_b_fallback_a")
    a.uart_puts(MSG_SLOT_B_ACTIVE)
    a.b("shutdown")

    a.label("corrupt_b_fallback_a")
    a.ldr_w(3, 2, SLOT_A_OPBN_OFFSET)
    a.cmp_w(3, 4)
    a.b_ne("halt_fail")
    a.uart_puts(MSG_CORRUPT_FALLBACK_A)
    a.b("shutdown")

    a.label("check_slot_a")
    a.ldr_w(3, 2, SLOT_A_OPBN_OFFSET)
    a.cmp_w(3, 4)
    a.b_ne("corrupt_a_fallback_b")
    a.uart_puts(MSG_SLOT_A_ACTIVE)
    a.b("shutdown")

    a.label("corrupt_a_fallback_b")
    a.ldr_w(3, 2, SLOT_B_OPBN_OFFSET)
    a.cmp_w(3, 4)
    a.b_ne("halt_fail")
    a.uart_puts(MSG_CORRUPT_FALLBACK_B)
    a.b("shutdown")

    a.label("halt_fail")
    a.uart_puts(MSG_HALT)

    a.label("shutdown")
    a.psci_system_off()

    return a.assemble()


def build_scenario_blob(scenario_name: str) -> bytes:
    """Build a deterministic 5120 B RAM blob containing FDT + OPEM + OPBN A + OPBN B."""
    buf = bytearray(SCENARIO_BLOB_SIZE)

    # FDT header stub with big-endian magic 0xD00DFEED and totalsize 4096
    buf[FDT_OFFSET : FDT_OFFSET + 4] = FDT_MAGIC_BE
    struct.pack_into(">I", buf, FDT_OFFSET + 4, 4096)

    payload_a = ab.make_deterministic_payload("qemu-slot-a", 1024)
    payload_b = ab.make_deterministic_payload("qemu-slot-b", 1024)
    hdr_a = ab.pack_opbn_header(0, 1, payload_a, flags=ab.FLAG_NORMAL)
    hdr_b = ab.pack_opbn_header(1, 2, payload_b, flags=ab.FLAG_NORMAL)

    corrupt_a = bytearray(hdr_a)
    struct.pack_into("<I", corrupt_a, 0, CORRUPT_MAGIC_U32_LE)
    corrupt_b = bytearray(hdr_b)
    struct.pack_into("<I", corrupt_b, 0, CORRUPT_MAGIC_U32_LE)

    if scenario_name == "slot_a_healthy":
        env = ab.pack_opem_record(
            sequence=1, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0
        )
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_b
    elif scenario_name == "ota_slot_b":
        env = ab.pack_opem_record(
            sequence=2, active_slot=1, tries_remaining=3, boot_ok=0, min_rollback_counter=1, last_good_slot=0
        )
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_b
    elif scenario_name == "exhausted_slot_b_rollback_a":
        # Slot B OPBN is INTACT, but boot_ok=0 & tries_remaining=0 -> must roll back to last_good Slot A!
        env = ab.pack_opem_record(
            sequence=3, active_slot=1, tries_remaining=0, boot_ok=0, min_rollback_counter=1, last_good_slot=0
        )
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_b
    elif scenario_name == "corrupt_slot_b_rollback_a":
        # Active Slot B has tries remaining, but OPBN magic is corrupt -> fallback to Slot A!
        env = ab.pack_opem_record(
            sequence=4, active_slot=1, tries_remaining=2, boot_ok=0, min_rollback_counter=1, last_good_slot=0
        )
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = bytes(corrupt_b)
    elif scenario_name == "invalid_active_slot_9":
        # Corrupt active_slot=9 (> 1) injected directly into OPEM record -> must HALT!
        env = bytearray(
            ab.pack_opem_record(
                sequence=5, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0
            )
        )
        struct.pack_into("<I", env, 8, 9)
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = bytes(env)
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_b
    elif scenario_name == "both_slots_bad_halt":
        env = ab.pack_opem_record(
            sequence=6, active_slot=1, tries_remaining=2, boot_ok=0, min_rollback_counter=1, last_good_slot=0
        )
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = bytes(corrupt_a)
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = bytes(corrupt_b)
    else:
        raise ValueError(f"unknown scenario: {scenario_name}")

    return bytes(buf)


def verify_aarch64_binary(boot_bin: bytes, labels: dict[str, int]) -> list[str]:
    """Decode every instruction in boot_bin and verify alignment, branches, and epilogue."""
    errors: list[str] = []
    if len(boot_bin) == 0:
        errors.append("boot_bin is empty")
        return errors
    if len(boot_bin) % 4 != 0:
        errors.append(f"boot_bin size {len(boot_bin)} not 4-byte aligned")
        return errors

    num_insns = len(boot_bin) // 4
    if num_insns < 30:
        errors.append(f"boot_bin suspiciously small: {num_insns} instructions")

    words = [struct.unpack_from("<I", boot_bin, i * 4)[0] for i in range(num_insns)]

    # Verify entry loads UART0 and SCENARIO_BASE
    if words[0] != 0xD2A12001:
        errors.append(f"unexpected insn[0] UART0 movz: 0x{words[0]:08x}")
    if words[1] != 0xD2A88002:
        errors.append(f"unexpected insn[1] SCENARIO_BASE movz: 0x{words[1]:08x}")

    # Verify trailing PSCI SYSTEM_OFF sequence (movz x0,#8; movk x0,#0x8400,lsl #16; hvc #0; b .)
    if words[-4:] != [0xD2800100, 0xF2B08000, 0xD4000002, 0x14000000]:
        errors.append(f"unexpected PSCI epilogue: {[hex(w) for w in words[-4:]]}")

    # Verify every branch instruction lands cleanly on a symbolic label inside [0, num_insns)
    label_offsets = set(labels.values())
    branch_count = 0
    for idx, w in enumerate(words):
        if (w & 0xFC000000) == 0x14000000:  # b imm26
            imm = w & 0x3FFFFFF
            if imm & (1 << 25):
                imm -= 1 << 26
            target = idx + imm
            if not (0 <= target < num_insns):
                errors.append(f"b at insn {idx} targets out-of-bounds {target}")
            elif imm != 0 and target not in label_offsets:
                errors.append(f"b at insn {idx} targets non-label {target}")
            branch_count += 1
        elif (w & 0xFF000010) == 0x54000000:  # b.cond imm19
            imm = (w >> 5) & 0x7FFFF
            if imm & (1 << 18):
                imm -= 1 << 19
            target = idx + imm
            if not (0 <= target < num_insns):
                errors.append(f"b.cond at insn {idx} targets out-of-bounds {target}")
            elif target not in label_offsets:
                errors.append(f"b.cond at insn {idx} targets non-label {target}")
            branch_count += 1
        elif (w & 0xFE000000) == 0x34000000:  # cbz / cbnz w, imm19
            imm = (w >> 5) & 0x7FFFF
            if imm & (1 << 18):
                imm -= 1 << 19
            target = idx + imm
            if not (0 <= target < num_insns):
                errors.append(f"cbz/cbnz at insn {idx} targets out-of-bounds {target}")
            elif target not in label_offsets:
                errors.append(f"cbz/cbnz at insn {idx} targets non-label {target}")
            branch_count += 1

    if branch_count < 16:
        errors.append(f"expected >= 16 branch instructions, found {branch_count}")

    for req_label in (
        "exhausted_to_a",
        "exhausted_to_b",
        "try_active_slot",
        "check_slot_a",
        "check_slot_b",
        "corrupt_b_fallback_a",
        "corrupt_a_fallback_b",
        "halt_fail",
        "shutdown",
    ):
        if req_label not in labels:
            errors.append(f"missing required label: {req_label}")

    return errors


def _sign_extend(val: int, bits: int) -> int:
    sign_bit = 1 << (bits - 1)
    return (val & (sign_bit - 1)) - (val & sign_bit)


def execute_aarch64_binary(
    boot_bin: bytes,
    scenario_blob: bytes,
    *,
    max_steps: int = 50_000,
) -> dict[str, Any]:
    """Execute actual emitted AArch64 machine code from 0x40200000 through UART0 & PSCI SYSTEM_OFF."""
    if len(boot_bin) % 4 != 0 or len(boot_bin) == 0:
        raise ValueError("boot_bin must be non-empty and 4-byte aligned")
    if len(scenario_blob) != SCENARIO_BLOB_SIZE:
        raise ValueError(f"scenario_blob must be {SCENARIO_BLOB_SIZE} B, got {len(scenario_blob)}")

    regs = [0] * 32  # regs[31] stays 0 (XZR/WZR)
    pc = BOOT_LOAD_ADDR
    flag_n = 0
    flag_z = 0
    flag_c = 0
    flag_v = 0
    uart = bytearray()

    for step in range(1, max_steps + 1):
        if pc < BOOT_LOAD_ADDR or pc + 4 > BOOT_LOAD_ADDR + len(boot_bin) or (pc & 3) != 0:
            raise RuntimeError(f"AArch64 PC out of bounds or unaligned: 0x{pc:08x}")

        w = struct.unpack_from("<I", boot_bin, pc - BOOT_LOAD_ADDR)[0]
        next_pc = pc + 4

        if (w & 0x7F800000) == 0x52800000:
            # MOVZ (32-bit or 64-bit)
            sf = (w >> 31) & 1
            hw = (w >> 21) & 3
            imm16 = (w >> 5) & 0xFFFF
            rd = w & 0x1F
            if not sf and hw >= 2:
                raise RuntimeError(f"invalid 32-bit MOVZ hw={hw} at 0x{pc:08x}")
            if rd != 31:
                mask = 0xFFFFFFFFFFFFFFFF if sf else 0xFFFFFFFF
                regs[rd] = (imm16 << (hw * 16)) & mask
        elif (w & 0x7F800000) == 0x72800000:
            # MOVK (32-bit or 64-bit)
            sf = (w >> 31) & 1
            hw = (w >> 21) & 3
            imm16 = (w >> 5) & 0xFFFF
            rd = w & 0x1F
            if not sf and hw >= 2:
                raise RuntimeError(f"invalid 32-bit MOVK hw={hw} at 0x{pc:08x}")
            if rd != 31:
                shift = hw * 16
                mask = 0xFFFFFFFFFFFFFFFF if sf else 0xFFFFFFFF
                cur = regs[rd] & mask
                regs[rd] = ((cur & ~(0xFFFF << shift)) | (imm16 << shift)) & mask
        elif (w & 0xFFC00000) == 0xB9400000:
            # LDR Wt, [Xn, #pimm]
            imm12 = (w >> 10) & 0xFFF
            rn = (w >> 5) & 0x1F
            rt = w & 0x1F
            base = regs[rn] if rn != 31 else 0
            addr = base + imm12 * 4
            if addr < SCENARIO_BASE or addr + 4 > SCENARIO_BASE + len(scenario_blob) or (addr & 3) != 0:
                raise RuntimeError(f"LDR W unmapped/unaligned read @ 0x{addr:08x} from PC=0x{pc:08x}")
            val = struct.unpack_from("<I", scenario_blob, addr - SCENARIO_BASE)[0]
            if rt != 31:
                regs[rt] = val & 0xFFFFFFFF
        elif (w & 0xFFC00000) == 0xB9000000:
            # STR Wt, [Xn, #pimm]
            imm12 = (w >> 10) & 0xFFF
            rn = (w >> 5) & 0x1F
            rt = w & 0x1F
            base = regs[rn] if rn != 31 else 0
            addr = base + imm12 * 4
            val = (regs[rt] if rt != 31 else 0) & 0xFFFFFFFF
            if addr == UART0_BASE:
                uart.append(val & 0xFF)
            else:
                raise RuntimeError(f"STR W unmapped write @ 0x{addr:08x} from PC=0x{pc:08x}")
        elif (w & 0xFFE0FC1F) == 0x6B00001F:
            # CMP Wn, Wm (SUBS WZR, Wn, Wm)
            rm = (w >> 16) & 0x1F
            rn = (w >> 5) & 0x1F
            a = (regs[rn] if rn != 31 else 0) & 0xFFFFFFFF
            b = (regs[rm] if rm != 31 else 0) & 0xFFFFFFFF
            res = (a - b) & 0xFFFFFFFF
            flag_n = (res >> 31) & 1
            flag_z = 1 if res == 0 else 0
            flag_c = 1 if a >= b else 0
            flag_v = 1 if (((a ^ b) & (a ^ res)) >> 31) & 1 else 0
        elif (w & 0xFC000000) == 0x14000000:
            # B imm26
            delta = _sign_extend(w & 0x3FFFFFF, 26)
            next_pc = pc + delta * 4
        elif (w & 0xFF000010) == 0x54000000:
            # B.cond imm19
            cond = w & 0xF
            delta = _sign_extend((w >> 5) & 0x7FFFF, 19)
            if cond == 0x0:  # EQ
                taken = flag_z == 1
            elif cond == 0x1:  # NE
                taken = flag_z == 0
            elif cond == 0x2:  # CS/HS
                taken = flag_c == 1
            elif cond == 0x3:  # CC/LO
                taken = flag_c == 0
            elif cond == 0x8:  # HI (unsigned >)
                taken = flag_c == 1 and flag_z == 0
            elif cond == 0x9:  # LS (unsigned <=)
                taken = flag_c == 0 or flag_z == 1
            else:
                raise RuntimeError(f"unsupported B.cond cond=0x{cond:x} at 0x{pc:08x}")
            if taken:
                next_pc = pc + delta * 4
        elif (w & 0xFF000000) == 0x34000000:
            # CBZ Wt, imm19
            rt = w & 0x1F
            delta = _sign_extend((w >> 5) & 0x7FFFF, 19)
            val = (regs[rt] if rt != 31 else 0) & 0xFFFFFFFF
            if val == 0:
                next_pc = pc + delta * 4
        elif (w & 0xFF000000) == 0x35000000:
            # CBNZ Wt, imm19
            rt = w & 0x1F
            delta = _sign_extend((w >> 5) & 0x7FFFF, 19)
            val = (regs[rt] if rt != 31 else 0) & 0xFFFFFFFF
            if val != 0:
                next_pc = pc + delta * 4
        elif w == 0xD4000002:
            # HVC #0 -> PSCI SYSTEM_OFF
            if regs[0] != PSCI_SYSTEM_OFF_FN:
                raise RuntimeError(f"unexpected HVC #0 function x0=0x{regs[0]:08x} at 0x{pc:08x}")
            return {
                "uart_output": uart.decode("ascii"),
                "steps": step,
                "psci_system_off": True,
                "final_pc_hex": f"0x{pc:08x}",
            }
        else:
            raise RuntimeError(f"unknown AArch64 instruction 0x{w:08x} at 0x{pc:08x}")

        pc = next_pc

    raise RuntimeError(f"AArch64 interpreter exceeded step limit ({max_steps}) without PSCI SYSTEM_OFF")


def run_dry_run() -> int:
    boot_bin, labels = build_aarch64_ab_proof_bin()
    errors = verify_aarch64_binary(boot_bin, labels)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    scenario_results: dict[str, Any] = {}
    for name in SCENARIOS:
        blob = build_scenario_blob(name)
        res = execute_aarch64_binary(boot_bin, blob)
        expected = EXPECTED_STRINGS[name]
        if res["uart_output"] != expected or not res["psci_system_off"]:
            print(
                f"ERROR: scenario {name} mismatch: got {res['uart_output']!r}, expected {expected!r}",
                file=sys.stderr,
            )
            return 1
        scenario_results[name] = {
            "steps": res["steps"],
            "psci_system_off": res["psci_system_off"],
            "uart_output": res["uart_output"].strip(),
        }

    summary = {
        "mode": "dry-run-aarch64-interpreter",
        "scope": "AArch64 boot-selection smoke (full SHA-256/TROPIC01 verified by U3 EC)",
        "boot_bin_bytes": len(boot_bin),
        "boot_bin_insns": len(boot_bin) // 4,
        "boot_bin_sha256": ab.sha256_hex(boot_bin),
        "labels": labels,
        "scenario_blob_bytes": SCENARIO_BLOB_SIZE,
        "scenarios_checked": list(SCENARIOS),
        "scenario_results": scenario_results,
        "result": "PASS",
    }
    print(
        f"[PASS] AArch64 boot-selection smoke dry-run OK ({len(boot_bin)} B / {len(boot_bin) // 4} insns, "
        f"{len(SCENARIOS)}/{len(SCENARIOS)} scenarios executed via AArch64 interpreter)"
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def run_remote() -> int:
    host = os.environ.get("CG_SOLVER_HOST", "").strip()
    if not host:
        print(
            "ERROR: CG_SOLVER_HOST is not set; export CG_SOLVER_HOST to run --remote inside cellphone-solvers:v0.1.0",
            file=sys.stderr,
        )
        return 2

    runner = REPO_ROOT / "scripts" / "run_remote_solver.sh"
    if not runner.is_file():
        print(f"ERROR: remote runner not found: {runner}", file=sys.stderr)
        return 1

    boot_bin, labels = build_aarch64_ab_proof_bin()
    errors = verify_aarch64_binary(boot_bin, labels)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="cg_qemu_ab_") as tmp:
        workdir = Path(tmp)
        (workdir / "boot.bin").write_bytes(boot_bin)
        for name in SCENARIOS:
            (workdir / f"{name}.bin").write_bytes(build_scenario_blob(name))

        inner_py = (
            "import json, subprocess, sys\n"
            f"scenarios = {SCENARIOS!r}\n"
            f"expected = {EXPECTED_STRINGS!r}\n"
            "results = {}\n"
            "ok = True\n"
            "for name in scenarios:\n"
            "    proc = subprocess.run([\n"
            "        'qemu-system-aarch64', '-M', 'virt', '-cpu', 'cortex-a53', '-m', '128M',\n"
            "        '-nographic', '-nic', 'none', '-monitor', 'none', '-serial', 'stdio',\n"
            "        '-device', f'loader,file=/work/{name}.bin,addr=0x44000000,force-raw=on',\n"
            "        '-device', 'loader,file=/work/boot.bin,addr=0x40200000,force-raw=on,cpu-num=0',\n"
            "    ], capture_output=True, text=True, timeout=20, check=False)\n"
            "    combined = (proc.stdout or '') + (proc.stderr or '')\n"
            "    passed = proc.returncode == 0 and expected[name].strip() in combined\n"
            "    ok = ok and passed\n"
            "    results[name] = {'returncode': proc.returncode, 'passed': passed, 'output': combined[-400:]}\n"
            "print(json.dumps({'ok': ok, 'results': results}, indent=2))\n"
            "sys.exit(0 if ok else 1)\n"
        )
        proc = subprocess.run(
            [str(runner), "--host", host, "--workdir", str(workdir), "--", "python3", "-c", inner_py],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.stdout:
            print(proc.stdout.rstrip())
        if proc.stderr:
            print(proc.stderr.rstrip(), file=sys.stderr)
        return proc.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bare-metal AArch64 boot-selection smoke harness.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate binary and execute emitted AArch64 machine code via built-in interpreter.",
    )
    mode.add_argument(
        "--remote",
        action="store_true",
        help="Run inside cellphone-solvers:v0.1.0 via run_remote_solver.sh.",
    )
    args = ap.parse_args(argv)

    if args.remote:
        return run_remote()
    return run_dry_run()


if __name__ == "__main__":
    raise SystemExit(main())
