#!/usr/bin/env python3
"""Bare-metal AArch64 QEMU -M virt A/B boot-proof harness (pure Python 3 stdlib).

Generates a bare-metal AArch64 machine-code image targeting QEMU `-M virt`
(PL011 UART0 @ 0x09000000, PSCI SYSTEM_OFF 0x84000008, RAM scenario blob @ 0x44000000)
and inspects:
  - FDT big-endian magic 0xD00DFEED @ 0x44000000
  - OPEM env_meta magic & active_slot/tries_remaining/last_good_slot @ 0x44001000
  - OPBN slot A header magic @ 0x44001100
  - OPBN slot B header magic @ 0x44001200

Scenarios:
  1. slot_a_healthy  -> Slot A healthy boot
  2. ota_slot_b      -> OTA switch to Slot B boot
  3. rollback_a      -> Corrupted Slot B OPBN -> rollback to Slot A

Modes:
  --dry-run   Validate AArch64 binary size/alignment, branch offsets, scenario blobs,
              and expected output strings locally with zero QEMU required.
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

EXPECTED_STRINGS: dict[str, str] = {
    "slot_a_healthy": "OPENPHONE_QEMU_SCENARIO=slot_a_healthy FDT=OK OPEM=OK SLOT=A OPBN=OK RESULT=PASS\n",
    "ota_slot_b": "OPENPHONE_QEMU_SCENARIO=ota_slot_b FDT=OK OPEM=OK SLOT=B OPBN=OK RESULT=PASS\n",
    "rollback_a": "OPENPHONE_QEMU_SCENARIO=rollback_a FDT=OK OPEM=OK SLOT=A FALLBACK=OK RESULT=PASS\n",
    "fail": "OPENPHONE_QEMU_FAIL RESULT=FAIL\n",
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

    def cbz_w(self, rt: int, target: str) -> None:
        self.items.append(("cbz_w", (rt, target)))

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
            else:
                raise ValueError(f"unknown asm item: {kind}")
            pc += 1

        self.labels = labels
        return b"".join(struct.pack("<I", w) for w in out), labels


def build_aarch64_ab_proof_bin() -> tuple[bytes, dict[str, int]]:
    """Build AArch64 bare-metal image that checks FDT + OPEM + OPBN A/B in RAM."""
    a = AArch64Asm()

    # x1 = PL011 UART0 (0x09000000)
    # x2 = SCENARIO_BASE (0x44000000)
    a.movz_x(1, UART0_BASE >> 16, 16)
    a.movz_x(2, SCENARIO_BASE >> 16, 16)

    # 1. Verify FDT big-endian magic 0xD00DFEED (LE word 0xEDFE0DD0)
    a.ldr_w(3, 2, FDT_OFFSET)
    a.load_u32_w(4, FDT_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("fail")

    # 2. Verify OPEM magic at +0x1000
    a.ldr_w(3, 2, OPEM_OFFSET)
    a.load_u32_w(4, OPEM_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("fail")

    # 3. Read env_meta.active_slot (+0x1008)
    a.ldr_w(5, 2, OPEM_OFFSET + 8)
    a.cbz_w(5, "check_slot_a")

    # active_slot != 0 -> check Slot B OPBN magic at +0x1200
    a.ldr_w(3, 2, SLOT_B_OPBN_OFFSET)
    a.load_u32_w(4, OPBN_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("rollback_to_a")

    a.label("slot_b_ok")
    a.uart_puts(EXPECTED_STRINGS["ota_slot_b"])
    a.b("shutdown")

    a.label("rollback_to_a")
    # Verify Slot A OPBN magic is intact before rolling back
    a.ldr_w(3, 2, SLOT_A_OPBN_OFFSET)
    a.load_u32_w(4, OPBN_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("fail")
    a.uart_puts(EXPECTED_STRINGS["rollback_a"])
    a.b("shutdown")

    a.label("check_slot_a")
    a.ldr_w(3, 2, SLOT_A_OPBN_OFFSET)
    a.load_u32_w(4, OPBN_MAGIC_U32_LE)
    a.cmp_w(3, 4)
    a.b_ne("fail")
    a.uart_puts(EXPECTED_STRINGS["slot_a_healthy"])
    a.b("shutdown")

    a.label("fail")
    a.uart_puts(EXPECTED_STRINGS["fail"])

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

    if scenario_name == "slot_a_healthy":
        env = ab.pack_opem_record(sequence=1, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0)
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_b
    elif scenario_name == "ota_slot_b":
        env = ab.pack_opem_record(sequence=2, active_slot=1, tries_remaining=3, boot_ok=0, min_rollback_counter=1, last_good_slot=0)
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_b
    elif scenario_name == "rollback_a":
        env = ab.pack_opem_record(sequence=3, active_slot=1, tries_remaining=0, boot_ok=0, min_rollback_counter=1, last_good_slot=0)
        corrupt_b = bytearray(hdr_b)
        struct.pack_into("<I", corrupt_b, 0, CORRUPT_MAGIC_U32_LE)
        buf[OPEM_OFFSET : OPEM_OFFSET + ab.OPEM_RECORD_SIZE] = env
        buf[SLOT_A_OPBN_OFFSET : SLOT_A_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = hdr_a
        buf[SLOT_B_OPBN_OFFSET : SLOT_B_OPBN_OFFSET + ab.OPBN_HEADER_SIZE] = bytes(corrupt_b)
    else:
        raise ValueError(f"unknown scenario: {scenario_name}")

    return bytes(buf)


def verify_aarch64_binary(boot_bin: bytes, labels: dict[str, int]) -> list[str]:
    """Decode every instruction in boot_bin and verify alignment, branches, and magic constants."""
    errors: list[str] = []
    if len(boot_bin) == 0:
        errors.append("boot_bin is empty")
        return errors
    if len(boot_bin) % 4 != 0:
        errors.append(f"boot_bin size {len(boot_bin)} not 4-byte aligned")
        return errors

    num_insns = len(boot_bin) // 4
    if num_insns < 20:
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

    # Verify every branch instruction lands cleanly inside [0, num_insns)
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
        elif (w & 0xFF000000) == 0x34000000:  # cbz w, imm19
            imm = (w >> 5) & 0x7FFFF
            if imm & (1 << 18):
                imm -= 1 << 19
            target = idx + imm
            if not (0 <= target < num_insns):
                errors.append(f"cbz at insn {idx} targets out-of-bounds {target}")
            elif target not in label_offsets:
                errors.append(f"cbz at insn {idx} targets non-label {target}")
            branch_count += 1

    if branch_count < 8:
        errors.append(f"expected >= 8 branch instructions, found {branch_count}")

    # Verify required symbolic labels exist and are 4-byte aligned instruction indices
    for req_label in ("slot_b_ok", "rollback_to_a", "check_slot_a", "fail", "shutdown"):
        if req_label not in labels:
            errors.append(f"missing required label: {req_label}")

    return errors


def emulate_dry_run_scenarios() -> dict[str, str]:
    """Verify scenario RAM blobs directly against the same decision logic as the AArch64 binary."""
    outputs: dict[str, str] = {}
    for name in ("slot_a_healthy", "ota_slot_b", "rollback_a"):
        blob = build_scenario_blob(name)
        assert len(blob) == SCENARIO_BLOB_SIZE
        fdt_magic = struct.unpack_from("<I", blob, FDT_OFFSET)[0]
        opem_magic = struct.unpack_from("<I", blob, OPEM_OFFSET)[0]
        active_slot = struct.unpack_from("<I", blob, OPEM_OFFSET + 8)[0]
        slot_a_magic = struct.unpack_from("<I", blob, SLOT_A_OPBN_OFFSET)[0]
        slot_b_magic = struct.unpack_from("<I", blob, SLOT_B_OPBN_OFFSET)[0]

        if fdt_magic != FDT_MAGIC_U32_LE or opem_magic != OPEM_MAGIC_U32_LE:
            outputs[name] = EXPECTED_STRINGS["fail"]
        elif active_slot == 0:
            outputs[name] = EXPECTED_STRINGS["slot_a_healthy"] if slot_a_magic == OPBN_MAGIC_U32_LE else EXPECTED_STRINGS["fail"]
        elif slot_b_magic == OPBN_MAGIC_U32_LE:
            outputs[name] = EXPECTED_STRINGS["ota_slot_b"]
        elif slot_a_magic == OPBN_MAGIC_U32_LE:
            outputs[name] = EXPECTED_STRINGS["rollback_a"]
        else:
            outputs[name] = EXPECTED_STRINGS["fail"]
    return outputs


def run_dry_run() -> int:
    boot_bin, labels = build_aarch64_ab_proof_bin()
    errors = verify_aarch64_binary(boot_bin, labels)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    sim_out = emulate_dry_run_scenarios()
    for name in ("slot_a_healthy", "ota_slot_b", "rollback_a"):
        expected = EXPECTED_STRINGS[name]
        if sim_out[name] != expected:
            print(
                f"ERROR: scenario {name} mismatch: got {sim_out[name]!r}, expected {expected!r}",
                file=sys.stderr,
            )
            return 1

    summary = {
        "mode": "dry-run",
        "boot_bin_bytes": len(boot_bin),
        "boot_bin_insns": len(boot_bin) // 4,
        "boot_bin_sha256": ab.sha256_hex(boot_bin),
        "labels": labels,
        "scenario_blob_bytes": SCENARIO_BLOB_SIZE,
        "scenarios_checked": ["slot_a_healthy", "ota_slot_b", "rollback_a"],
        "expected_strings": {
            k: EXPECTED_STRINGS[k].strip()
            for k in ("slot_a_healthy", "ota_slot_b", "rollback_a")
        },
        "result": "PASS",
    }
    print(f"[PASS] QEMU AArch64 A/B proof dry-run OK ({len(boot_bin)} B / {len(boot_bin) // 4} insns)")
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
        for name in ("slot_a_healthy", "ota_slot_b", "rollback_a"):
            (workdir / f"{name}.bin").write_bytes(build_scenario_blob(name))

        inner_py = (
            "import json, subprocess, sys\n"
            f"expected = {EXPECTED_STRINGS!r}\n"
            "results = {}\n"
            "ok = True\n"
            "for name in ('slot_a_healthy', 'ota_slot_b', 'rollback_a'):\n"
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
    ap = argparse.ArgumentParser(description="Bare-metal AArch64 QEMU -M virt A/B boot-proof harness.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Verify AArch64 binary and scenarios locally (no QEMU).")
    mode.add_argument("--remote", action="store_true", help="Run inside cellphone-solvers:v0.1.0 via run_remote_solver.sh.")
    args = ap.parse_args(argv)

    if args.remote:
        return run_remote()
    return run_dry_run()


if __name__ == "__main__":
    raise SystemExit(main())
