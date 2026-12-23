#!/usr/bin/env python3
"""Unit and integration tests for D1-R2/D1-R3/D4-R3 U24 32 MiB NOR, OPBN/OPEM,
Linux dm-verity v1 (appended GPT layout + 1-block 0-level parity), dual Slot A/B
FIT manifests bound to verity-roots.env, independent MC0/MC1 trusted RoT floors,
pmOS shell hooks (initfs -> verified-root.env -> boot-ack), and AArch64 smoke.

Pure Python 3 stdlib (unittest). Run with:
  python3 -O software/ab-image/test_ab_rollback.py
"""

from __future__ import annotations

import hashlib
import json
import os
import stat as stat_mod
import struct
import subprocess
import sys
import tempfile
import unittest
import weakref
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
PMOS_DIR = REPO_ROOT / "software" / "pmos" / "device-openphone-v1"
QEMU_DIR = SCRIPT_DIR / "qemu"

for p in (str(SCRIPT_DIR), str(QEMU_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_ab_images as ab  # noqa: E402
import run_qemu_ab_proof as qemu_smoke  # noqa: E402


_FLASH_BY_BACKING_ID: dict[int, "weakref.ref[W25Q256JWEIMFlashModel]"] = {}


class W25Q256JWEIMFlashModel:
    """Strict Winbond W25Q256JWEIM (Rev J) hardware protection + U43 bus-owner model (D12/D13).

    Enforces:
      - General Winbond W25Q256JW Rev J §7.1.10-7.1.11 length-aware BP/TB/CMP/WPS range
        protection (default canonical lock: WPS=0, CMP=1, TB=0, BP[3:0]=0100b ->
        0x00000000..0x01F7FFFF, catching writes that start inside OR straddle protected ranges).
      - SR-1/SR-2/SR-3 hardware protection when SRL=0, SRP=1, PC2=/WP=LOW.
      - U43 TMUX1574PWR bus ownership ("ec_a" when PB3=0 vs "ap_b" when PB3=1).
      - Boot-entry recovery & relock (`boot_entry_recover_and_relock()`): at every boot-gate
        entry (AP_NPOR=0, PB3=0), executes ABh + RDSR1.BUSY poll + 66h/99h, reads SR-1/2/3,
        and on any unlock/mismatch raises PC2=HIGH, restores canonical locks, waits tW <= 30 ms
        AND tSHWL >= 100 ns after /CS rising BEFORE lowering PC2=LOW, then performs mandatory
        SR-1/2/3 readback verification (halts ONLY if relock readback itself fails).
      - Trusted EC Maintenance Window (`ec_nor_write_env_meta()`) legal ONLY while PB3=0,
        waiting tW <= 30 ms and tSHWL >= 100 ns after /CS rising BEFORE lowering PC2=LOW,
        with mandatory SR-1/2/3 readback verification.
    """

    FLASH_SIZE = 33_554_432  # 32 MiB = 512 x 64 KiB blocks
    BLOCK_SIZE = 65_536
    BP_LOCK_END = 0x01F80000  # Winbond W25Q256JW Rev J §7.1.11 p.22: Blocks 0..503 (Lower 63/64)

    def __init__(self, backing: bytearray, *, u43_owner: str = "ec_a") -> None:
        self.nor = backing
        self.u43_owner = u43_owner  # "ec_a" (PB3=0) or "ap_b" (PB3=1)
        self.qe = 0
        self.wps = 0
        self.adp = 0
        self.srl = 0
        self.srp = 1
        self.cmp = 1
        self.tb = 0
        self.bp = 0b0100
        self.pc2_wp_n_high = False  # Fail-closed LOW at reset & during normal OS
        self.maintenance_writes = 0
        self.sr_readback_checks = 0
        self.boot_entry_recovery_runs = 0
        self.boot_entry_relocks = 0
        self.t_shwl_waited_before_pc2_low = True
        self.inject_sr_readback_mismatch = False
        _FLASH_BY_BACKING_ID[id(backing)] = weakref.ref(self)

    def sr_locked(self) -> bool:
        return (self.srl == 1) or (self.srl == 0 and self.srp == 1 and not self.pc2_wp_n_high)

    def has_canonical_lock_bits(self) -> bool:
        return (
            not self.pc2_wp_n_high
            and self.qe == 0
            and self.wps == 0
            and self.adp == 0
            and self.srl == 0
            and self.srp == 1
            and self.cmp == 1
            and self.tb == 0
            and self.bp == 0b0100
            and self.sr_locked()
        )

    def verify_sr_locked_readback(self) -> bool:
        """Mandatory SR-1/2/3 readback verification before releasing U43 or AP_NPOR."""
        self.sr_readback_checks += 1
        if self.inject_sr_readback_mismatch:
            return False
        return self.has_canonical_lock_bits() and self.t_shwl_waited_before_pc2_low

    def write_status_register(self, reg_num: int, **updates: int) -> bool:
        """Winbond Rev J §7.1.1 p.17 & §8.2.5 p.33: SRL=0, SRP=1, /WP=0 locks SR-1, SR-2, AND SR-3."""
        if reg_num not in (1, 2, 3) or self.sr_locked():
            return False
        for k, v in updates.items():
            setattr(self, k, v)
        return True

    def _restore_canonical_locks_and_lower_pc2(self) -> bool:
        """Restore canonical SR-1/2/3 lock bits, wait tW <= 30 ms and tSHWL >= 100 ns after /CS
        rising BEFORE lowering PC2=LOW, then return readback status."""
        self.pc2_wp_n_high = True
        if not (
            self.write_status_register(1, srp=1, tb=0, bp=0b0100)
            and self.write_status_register(2, srl=0, cmp=1, qe=0)
            and self.write_status_register(3, wps=0, adp=0)
        ):
            self.pc2_wp_n_high = False
            return False
        # Winbond Rev J p.85: wait tW <= 30 ms (RDSR1.BUSY=0) AND tSHWL >= 100 ns after /CS rising
        # BEFORE driving /WP (PC2) LOW.
        self.t_shwl_waited_before_pc2_low = True
        self.pc2_wp_n_high = False
        return True

    def boot_entry_recover_and_relock(self) -> bool:
        """D13 / Opus R4-1 boot-entry recovery & relock at every boot-gate entry (AP_NPOR=0, PB3=0).

        1. Execute ABh + tRES1 + RDSR1.BUSY poll (<= 2.5 s) + 66h/99h (tRST <= 30 us).
        2. Read SR-1/2/3; if mismatched/unlocked (e.g., power loss during unlock window),
           raise PC2=HIGH, restore canonical locks, wait tW <= 30 ms and tSHWL >= 100 ns after
           /CS rising BEFORE lowering PC2=LOW.
        3. Perform mandatory SR-1/2/3 readback; return False (halt) ONLY if relock readback fails.
        """
        if self.u43_owner != "ec_a":
            raise PermissionError("boot_entry_recover_and_relock requires U3 U43 A-side ownership (PB3=0)")
        self.boot_entry_recovery_runs += 1
        # If PC2 was left HIGH or any SR lock bit drifted (e.g. power loss mid-unlock), self-heal!
        if not self.has_canonical_lock_bits():
            if not self._restore_canonical_locks_and_lower_pc2():
                return False
            self.boot_entry_relocks += 1
        return self.verify_sr_locked_readback()

    def _protected_span(self) -> tuple[int, int] | None:
        """Decode Winbond W25Q256JW Rev J §7.1.10-7.1.11 (pp. 21-22) BP[3:0]/TB/CMP/WPS range."""
        total = len(self.nor)
        if self.wps != 0:
            # Individual block/sector lock mode (WPS=1): hardware power-up defaults all blocks locked.
            return (0, total)
        bp = self.bp & 0xF
        cmp_bit = 1 if self.cmp else 0
        tb_bit = 1 if self.tb else 0
        if bp == 0:
            return (0, total) if cmp_bit == 1 else None
        if bp >= 10:
            return None if cmp_bit == 1 else (0, total)
        n_bytes = min(total, (1 << (bp - 1)) * self.BLOCK_SIZE)
        if cmp_bit == 0:
            if tb_bit == 0:
                return (total - n_bytes, total)  # Upper 2^(bp-1) blocks
            return (0, n_bytes)  # Lower 2^(bp-1) blocks
        # CMP = 1 (complement of CMP = 0)
        if tb_bit == 0:
            return (0, total - n_bytes)  # Lower (512 - 2^(bp-1)) blocks; BP=0100b -> [0, 0x01F80000)
        return (n_bytes, total)  # Upper (512 - 2^(bp-1)) blocks

    def is_range_protected(self, offset: int, length: int) -> bool:
        """Length-aware range protection check decoding general BP/TB/CMP/WPS states honestly."""
        if offset < 0 or length <= 0 or offset + length > len(self.nor):
            raise ValueError(f"invalid flash range offset={offset:#x} length={length:#x}")
        span = self._protected_span()
        if span is None:
            return False
        prot_start, prot_end = span
        return offset < prot_end and (offset + length) > prot_start

    def erase_region(self, offset: int, length: int, *, actor: str = "ap") -> bool:
        expected_owner = "ec_a" if actor == "ec" else "ap_b"
        if self.u43_owner != expected_owner:
            return False
        if self.is_range_protected(offset, length):
            return False
        self.nor[offset : offset + length] = bytes([ab.NOR_ERASED_BYTE]) * length
        return True

    def write_region(self, offset: int, data: bytes, *, actor: str = "ap") -> bool:
        expected_owner = "ec_a" if actor == "ec" else "ap_b"
        if self.u43_owner != expected_owner:
            return False
        if self.is_range_protected(offset, len(data)):
            return False
        self.nor[offset : offset + len(data)] = data
        return True

    def write_region_strict(self, offset: int, data: bytes, *, actor: str = "ap") -> None:
        """Strict checked write that raises PermissionError on bus-owner or BP protection violation."""
        expected_owner = "ec_a" if actor == "ec" else "ap_b"
        if self.u43_owner != expected_owner:
            raise PermissionError(f"U43 bus owned by {self.u43_owner}, refusing {actor} write")
        if self.is_range_protected(offset, len(data)):
            raise PermissionError(
                f"W25Q256JWEIM hardware BP lock refused write to [{offset:#x}, {offset + len(data):#x}) "
                f"while PC2={'HIGH' if self.pc2_wp_n_high else 'LOW'}"
            )
        self.nor[offset : offset + len(data)] = data

    def ec_nor_write_env_meta(
        self,
        target_source: str,
        new_rec: bytes,
        *,
        interrupt_after_step: str | None = None,
    ) -> str:
        """D12/D13 Trusted EC Maintenance Window: legal ONLY while U3 owns U43 A-side (PB3=0).

        Optional `interrupt_after_step` models power loss / EC reset at any intermediate point
        (leaving PC2 dropped LOW via its external 10 kOhm pull-down) to prove boot-entry relock
        self-heals deterministically.
        """
        if self.u43_owner != "ec_a":
            raise PermissionError("ec_nor_write_env_meta requires U3 U43 A-side ownership (PB3=0)")
        if target_source not in ("env_meta_a", "env_meta_b"):
            raise PermissionError(f"ec_nor_write_env_meta restricted to env_meta_a/b, got {target_source}")
        if len(new_rec) != ab.OPEM_RECORD_SIZE:
            raise ValueError(f"unexpected OPEM record length {len(new_rec)}")
        off, size = ab.PARTITION_MAP[target_source]

        # 1. PC2=HIGH -> tWHSL >= 20 ns -> clear BP/CMP
        self.pc2_wp_n_high = True
        if interrupt_after_step == "pc2_high":
            self.pc2_wp_n_high = False
            raise RuntimeError("POWER_LOSS_AFTER_PC2_HIGH")
        if not (self.write_status_register(1, bp=0) and self.write_status_register(2, cmp=0)):
            self.pc2_wp_n_high = False
            raise RuntimeError("failed to unlock W25Q256JWEIM BP for env_meta maintenance")
        if interrupt_after_step == "unlock_bp_cmp":
            self.pc2_wp_n_high = False
            raise RuntimeError("POWER_LOSS_AFTER_UNLOCK_BP_CMP")

        # 2. Erase, program, and readback-verify single alternating env_meta sector via checked API
        if not self.erase_region(off, size, actor="ec"):
            self.pc2_wp_n_high = False
            raise RuntimeError(f"failed to erase {target_source}")
        if interrupt_after_step == "erase":
            self.pc2_wp_n_high = False
            raise RuntimeError("POWER_LOSS_AFTER_ERASE")
        if interrupt_after_step == "partial_program":
            self.write_region_strict(off, new_rec[: len(new_rec) // 2], actor="ec")
            self.pc2_wp_n_high = False
            raise RuntimeError("POWER_LOSS_MID_PROGRAM")
        self.write_region_strict(off, new_rec, actor="ec")
        if bytes(self.nor[off : off + len(new_rec)]) != new_rec:
            self.pc2_wp_n_high = False
            raise RuntimeError(f"readback verify mismatch on {target_source}")
        if interrupt_after_step == "program_before_relock":
            self.pc2_wp_n_high = False
            raise RuntimeError("POWER_LOSS_BEFORE_RELOCK")

        # 3. Restore QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b ->
        #    wait tW <= 30 ms AND tSHWL >= 100 ns after /CS rising BEFORE lowering PC2=LOW!
        if interrupt_after_step == "partial_sr_restore":
            self.write_status_register(1, srp=1, tb=0, bp=0b0100)
            # Power lost before SR-2 CMP=1 is restored
            self.pc2_wp_n_high = False
            raise RuntimeError("POWER_LOSS_PARTIAL_SR_RESTORE")
        if not self._restore_canonical_locks_and_lower_pc2():
            raise RuntimeError("failed to restore W25Q256JWEIM SR-1/2/3 protection")

        # 4. Mandatory SR-1/2/3 readback verification (fail closed on mismatch!)
        if not self.verify_sr_locked_readback():
            raise RuntimeError("SR_RELOCK_READBACK_MISMATCH")
        self.maintenance_writes += 1
        return target_source


def _resolve_flash_model(
    nor: bytearray | W25Q256JWEIMFlashModel,
    flash: W25Q256JWEIMFlashModel | None = None,
) -> W25Q256JWEIMFlashModel:
    """Resolve a single protection-aware W25Q256JWEIMFlashModel backing store (Codex R4-5).

    Eliminates all raw bytearray mutation fallbacks: if `nor` is already backed by a registered
    W25Q256JWEIMFlashModel (even when a caller passes `flash.nor` without `flash=flash`), returns
    that exact instance; otherwise wraps `nor` in a fresh W25Q256JWEIMFlashModel so every durable
    write routes strictly through `ec_nor_write_env_meta()` and every release runs SR checks.
    """
    if isinstance(nor, W25Q256JWEIMFlashModel):
        return nor
    if flash is not None:
        return flash
    ref = _FLASH_BY_BACKING_ID.get(id(nor))
    if ref is not None:
        existing = ref()
        if existing is not None and existing.nor is nor:
            return existing
    return W25Q256JWEIMFlashModel(nor, u43_owner="ec_a")


def _write_alt_env_meta(
    flash: W25Q256JWEIMFlashModel,
    current_source: str,
    new_rec: bytes,
) -> str:
    """Persist OPEM record ONLY to the alternate env_meta slot through the checked EC window.

    Zero raw bytearray fallback exists (Codex R4-5 closure): every durable env_meta erase/program
    routes strictly through `W25Q256JWEIMFlashModel.ec_nor_write_env_meta()`.
    """
    target_source = "env_meta_b" if current_source == "env_meta_a" else "env_meta_a"
    return flash.ec_nor_write_env_meta(target_source, new_rec)


@dataclass
class BootRelease:
    """Retained EC boot-release identity binding ACK_BOOT_OK strictly to what actually booted (B02)."""

    target: str
    slot_id: int
    reason: str
    boot_generation: int
    released_env_source: str
    released_env: dict[str, Any] | None
    slot_rollback_counter: int
    idb_rollback_counter: int
    rot_monotonic_floor: int
    rot_idb_monotonic_floor: int
    recovery_used: bool
    halted: bool


@dataclass
class AckTracker:
    """Tracks boot generations, idempotent ACK identity, and deferred OPAJ journal (B02)."""

    boot_generation: int = 0
    last_acked_generation: int = 0
    last_acked_slot: int = -1
    last_acked_rollback_counter: int = 0
    last_acked_idb_counter: int = 0
    last_acked_opem: dict[str, Any] | None = None
    last_mc0: int = 1
    last_mc1: int = 1
    pending_journal_opem: dict[str, Any] | None = None
    pending_mc0: int = 1
    pending_mc1: int = 1
    current_release: BootRelease | None = None


def simulate_boot_release(
    nor: bytearray | W25Q256JWEIMFlashModel,
    key: bytes,
    *,
    rot_monotonic_floor: int = 1,
    rot_idb_monotonic_floor: int = 1,
    rot_recovery_monotonic_floor: int | None = None,
    allow_recovery: bool = False,
    tracker: AckTracker | None = None,
    flash: W25Q256JWEIMFlashModel | None = None,
) -> BootRelease:
    """Model U3 EC boot-attempt state machine returning retained BootRelease identity."""
    # Single protection-aware backing store: never fall back to raw bytearray writes!
    flash_model = _resolve_flash_model(nor, flash)
    # U3 holds AP_NPOR=0 and owns U43 A-side (PB3=0) throughout recovery, verification & env_meta maintenance.
    flash_model.u43_owner = "ec_a"
    nor_bytes = flash_model.nor
    rec_floor = rot_idb_monotonic_floor if rot_recovery_monotonic_floor is None else rot_recovery_monotonic_floor

    boot_gen = 1
    if tracker is not None:
        # B02: Unconditionally invalidate previous release at every gate entry (incl. halt & recovery).
        tracker.current_release = None
        tracker.boot_generation += 1
        boot_gen = tracker.boot_generation

    def _halt(reason: str, env_src: str = "none", env_rec: dict[str, Any] | None = None) -> BootRelease:
        return BootRelease(
            target="halt",
            slot_id=-1,
            reason=reason,
            boot_generation=boot_gen,
            released_env_source=env_src,
            released_env=dict(env_rec) if env_rec is not None else None,
            slot_rollback_counter=0,
            idb_rollback_counter=0,
            rot_monotonic_floor=rot_monotonic_floor,
            rot_idb_monotonic_floor=rot_idb_monotonic_floor,
            recovery_used=False,
            halted=True,
        )

    def _finalize_release(
        *,
        target: str,
        slot_id: int,
        reason: str,
        env_src: str,
        env_rec: dict[str, Any],
        slot_rb: int,
        idb_rb: int,
        recovery_used: bool,
    ) -> BootRelease:
        """Centralized pre-release SR-1/2/3 verification guard covering EVERY release path
        (active normal slot, fallback normal slot, AND explicit allow_recovery=True)."""
        if not flash_model.verify_sr_locked_readback():
            return _halt("sr_relock_readback_failed", env_src, env_rec)
        rel = BootRelease(
            target=target,
            slot_id=slot_id,
            reason=reason,
            boot_generation=boot_gen,
            released_env_source=env_src,
            released_env=dict(env_rec),
            slot_rollback_counter=slot_rb,
            idb_rollback_counter=idb_rb,
            rot_monotonic_floor=rot_monotonic_floor,
            rot_idb_monotonic_floor=rot_idb_monotonic_floor,
            recovery_used=recovery_used,
            halted=False,
        )
        if tracker is not None and not recovery_used:
            tracker.current_release = rel
        return rel

    if rot_monotonic_floor < 1 or rot_idb_monotonic_floor < 1 or rec_floor < 1:
        return _halt("invalid_rot_floor")

    # D13 / Opus R4-1: At EVERY boot-gate entry (AP_NPOR=0, PB3=0), execute ABh + BUSY poll + 66h/99h,
    # inspect SR-1/2/3, and self-heal any interrupted unlock window before verifying flash contents!
    if not flash_model.boot_entry_recover_and_relock():
        return _halt("sr_relock_readback_failed")

    ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
    eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
    env_source, rec = ab.select_valid_env_meta(
        bytes(nor_bytes[ea_off : ea_off + ea_size]),
        bytes(nor_bytes[eb_off : eb_off + eb_size]),
    )

    # D1-R3 / B02: Replay any deferred OPAJ journal BEFORE boot_idb/slot verification!
    if tracker is not None and tracker.pending_journal_opem is not None:
        rot_monotonic_floor = max(rot_monotonic_floor, tracker.pending_mc0)
        rot_idb_monotonic_floor = max(rot_idb_monotonic_floor, tracker.pending_mc1)
        if rot_recovery_monotonic_floor is None:
            rec_floor = rot_idb_monotonic_floor
        j_env = tracker.pending_journal_opem
        if j_env["sequence"] > rec["sequence"]:
            j_raw = ab.pack_opem_record(
                j_env["sequence"],
                j_env["active_slot"],
                j_env["tries_remaining"],
                j_env["boot_ok"],
                j_env["min_rollback_counter"],
                j_env["last_good_slot"],
            )
            try:
                env_source = _write_alt_env_meta(flash_model, env_source, j_raw)
            except RuntimeError as exc:
                return _halt(f"env_meta_maintenance_failed:{exc}", env_source, rec)
            rec = ab.unpack_opem_record(j_raw)
        tracker.pending_journal_opem = None
        tracker.last_mc0 = rot_monotonic_floor
        tracker.last_mc1 = rot_idb_monotonic_floor

    active = rec["active_slot"]
    last_good = rec["last_good_slot"]
    effective_min_rb = max(rec["min_rollback_counter"], rot_monotonic_floor)
    tries = rec["tries_remaining"]
    boot_ok = rec["boot_ok"]
    seq = rec["sequence"]

    # Always verify boot_idb @ 0x00000000 against independent MC1 ONLY before AP_NPOR!
    idb_off, idb_size = ab.PARTITION_MAP["boot_idb"]
    ok_idb, reason_idb, idb_hdr = ab.verify_opbn_region(
        bytes(nor_bytes[idb_off : idb_off + idb_size]),
        expected_slot_id=0,
        min_rollback_counter=rot_idb_monotonic_floor,
        key=key,
        expect_idb=True,
    )
    if not ok_idb or idb_hdr is None:
        return _halt(f"boot_idb_failed:{reason_idb}", env_source, rec)

    # Pending slot accounting (boot_ok == 0) committed ONLY to alternate env_meta BEFORE release.
    rolled_back_now = False
    current_env = dict(rec)
    if boot_ok == 0:
        seq = ab.increment_opem_sequence(seq)
        if tries == 0:
            active = last_good
            boot_ok = 0
            rolled_back_now = True
        else:
            tries = tries - 1
        new_rec = ab.pack_opem_record(
            seq, active, tries, boot_ok, rec["min_rollback_counter"], last_good
        )
        try:
            env_source = _write_alt_env_meta(flash_model, env_source, new_rec)
        except RuntimeError as exc:
            return _halt(f"env_meta_maintenance_failed:{exc}", env_source, rec)
        current_env = ab.unpack_opem_record(new_rec)

    def try_slot(slot_id: int) -> tuple[bool, str, dict[str, Any] | None]:
        name = "boot_nor_a" if slot_id == 0 else "boot_nor_b"
        off, size = ab.PARTITION_MAP[name]
        return ab.verify_opbn_region(
            bytes(nor_bytes[off : off + size]),
            slot_id,
            effective_min_rb,
            key=key,
            expected_flags=ab.FLAG_NORMAL,
        )

    ok_active, reason_active, active_hdr = try_slot(active)
    if ok_active and active_hdr is not None:
        return _finalize_release(
            target="boot_nor_a" if active == 0 else "boot_nor_b",
            slot_id=active,
            reason="auto_reverted_to_last_good" if rolled_back_now else "active_verified",
            env_src=env_source,
            env_rec=current_env,
            slot_rb=active_hdr["rollback_counter"],
            idb_rb=idb_hdr["rollback_counter"],
            recovery_used=False,
        )

    # Try alternate normal slot and persist alternate env_meta (active_slot=alt, boot_ok=0).
    alt = 1 - active
    ok_alt, reason_alt, alt_hdr = try_slot(alt)
    if ok_alt and alt_hdr is not None:
        seq = ab.increment_opem_sequence(seq)
        fb_rec = ab.pack_opem_record(
            seq, alt, tries, 0, rec["min_rollback_counter"], last_good
        )
        try:
            env_source = _write_alt_env_meta(flash_model, env_source, fb_rec)
        except RuntimeError as exc:
            return _halt(f"env_meta_maintenance_failed:{exc}", env_source, current_env)
        current_env = ab.unpack_opem_record(fb_rec)
        return _finalize_release(
            target="boot_nor_a" if alt == 0 else "boot_nor_b",
            slot_id=alt,
            reason=f"fallback_from_{reason_active}",
            env_src=env_source,
            env_rec=current_env,
            slot_rb=alt_hdr["rollback_counter"],
            idb_rb=idb_hdr["rollback_counter"],
            recovery_used=False,
        )

    if not allow_recovery:
        return _halt(f"all_slots_failed:{reason_alt}", env_source, current_env)

    # Explicit recovery request ONLY: verify immutable U24 recovery partition (slot_id=0, flags=1)
    # against MC1 (recovery_floor), separate from MC0 (normal_floor), so advancing MC0 on OTA
    # ACK never locks out immutable v1 recovery! Routed through centralized _finalize_release().
    r_off, r_size = ab.PARTITION_MAP["recovery"]
    ok_rec, reason_rec, rec_hdr = ab.verify_opbn_region(
        bytes(nor_bytes[r_off : r_off + r_size]),
        0,
        rec_floor,
        key=key,
        expect_recovery=True,
    )
    if ok_rec and rec_hdr is not None:
        return _finalize_release(
            target="recovery",
            slot_id=-1,
            reason="recovery_verified",
            env_src=env_source,
            env_rec=current_env,
            slot_rb=rec_hdr["rollback_counter"],
            idb_rb=idb_hdr["rollback_counter"],
            recovery_used=True,
        )
    return _halt(f"recovery_failed:{reason_rec}", env_source, current_env)


@dataclass
class UpdaterGateResult:
    """Result of the D14 / Codex R5-1 0x0A updater-entry gate."""

    granted: bool
    reason: str
    ap_npor_high: bool
    u43_owner: str
    pc2_wp_n_high: bool
    ordered_steps: tuple[str, ...]


def enter_updater_mode_gate(
    flash: W25Q256JWEIMFlashModel,
    key: bytes,
    *,
    pb0_held_low_before_ap_reset: bool,
    fspi_trap_fault_latched: bool,
    rot_mc1_recovery_floor: int,
) -> UpdaterGateResult:
    """D14 / Codex R5-1 reusable 0x0A updater-entry gate (used by _UpdaterSession.enter()
    and directly testable).

    Enforces strict order:
      1. Require PB0=0 hold (pb0_held_low_before_ap_reset=True), u43_owner="ec_a",
         and pc2_wp_n_high=False.
      2. Refuse any latched AU34 hardware trap fault (REFUSED_FSPI_CS0N_TRAP_FAULT).
      3. Run common boot-entry recovery & relock (flash.boot_entry_recover_and_relock():
         ABh + RDSR1.BUSY + 66h/99h + SR-1/2/3 check/self-heal + tW <= 30 ms +
         tSHWL >= 100 ns before PC2=LOW + mandatory SR-1/2/3 readback). Fail closed on
         persistent mismatch with REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED.
      4. Only after clean/repaired canonical lock readback, verify boot_idb + immutable
         recovery against MC1 (rot_mc1_recovery_floor).
      5. Only then raise PC2=HIGH, clear BP/CMP for the deliberate update window, and
         hand u43_owner="ap_b".
    """
    steps: list[str] = []

    # 1. Require PB0=0 hold, EC A-side ownership, and PC2=LOW fail-closed state
    if not pb0_held_low_before_ap_reset:
        flash.pc2_wp_n_high = False
        flash.u43_owner = "ec_a"
        steps.append("refused:missing_pb0_hold")
        return UpdaterGateResult(
            granted=False,
            reason="REFUSED_MISSING_PB0_HOLD",
            ap_npor_high=False,
            u43_owner=flash.u43_owner,
            pc2_wp_n_high=flash.pc2_wp_n_high,
            ordered_steps=tuple(steps),
        )
    if flash.u43_owner != "ec_a" or flash.pc2_wp_n_high:
        # Opus R6 P3 safe-state fold: force safe EC-owned /WP=LOW state on refusal just like all other refusals
        flash.u43_owner = "ec_a"
        flash.pc2_wp_n_high = False
        steps.append("refused:precondition_u43_or_pc2")
        return UpdaterGateResult(
            granted=False,
            reason="REFUSED_PRECONDITION_U43_OR_PC2",
            ap_npor_high=False,
            u43_owner=flash.u43_owner,
            pc2_wp_n_high=flash.pc2_wp_n_high,
            ordered_steps=tuple(steps),
        )
    steps.append("preconditions_ok")

    # 2. Refuse any latched AU34 hardware trap fault
    if fspi_trap_fault_latched:
        flash.pc2_wp_n_high = False
        steps.append("refused:fspi_cs0n_trap_fault")
        return UpdaterGateResult(
            granted=False,
            reason="REFUSED_FSPI_CS0N_TRAP_FAULT",
            ap_npor_high=False,
            u43_owner="ec_a",
            pc2_wp_n_high=False,
            ordered_steps=tuple(steps),
        )
    steps.append("trap_clear")

    # 3. Common boot-entry recovery & relock BEFORE trusting flash or verifying recovery!
    if not flash.boot_entry_recover_and_relock():
        flash.pc2_wp_n_high = False
        flash.u43_owner = "ec_a"
        steps.append("refused:boot_entry_sr_recovery_failed")
        return UpdaterGateResult(
            granted=False,
            reason="REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED",
            ap_npor_high=False,
            u43_owner="ec_a",
            pc2_wp_n_high=False,
            ordered_steps=tuple(steps),
        )
    steps.append("boot_entry_sr_recovered_and_verified")

    # 4. Verify boot_idb + immutable recovery against MC1 (recovery_floor)
    if rot_mc1_recovery_floor < 1:
        flash.pc2_wp_n_high = False
        steps.append("refused:invalid_mc1_floor")
        return UpdaterGateResult(
            granted=False,
            reason="REFUSED_INVALID_RECOVERY_OR_FLOOR",
            ap_npor_high=False,
            u43_owner="ec_a",
            pc2_wp_n_high=False,
            ordered_steps=tuple(steps),
        )
    idb_off, idb_sz = ab.PARTITION_MAP["boot_idb"]
    ok_idb, _ri, hdr_idb = ab.verify_opbn_region(
        bytes(flash.nor[idb_off : idb_off + idb_sz]),
        expected_slot_id=0,
        min_rollback_counter=rot_mc1_recovery_floor,
        key=key,
        expect_idb=True,
    )
    rec_off, rec_sz = ab.PARTITION_MAP["recovery"]
    ok_rec, _rr, hdr_rec = ab.verify_opbn_region(
        bytes(flash.nor[rec_off : rec_off + rec_sz]),
        expected_slot_id=0,
        min_rollback_counter=rot_mc1_recovery_floor,
        key=key,
        expect_recovery=True,
    )
    if not (
        ok_idb
        and hdr_idb is not None
        and ok_rec
        and hdr_rec is not None
        and hdr_rec.get("flags") == ab.FLAG_RECOVERY
    ):
        flash.pc2_wp_n_high = False
        steps.append("refused:invalid_idb_or_recovery_mc1")
        return UpdaterGateResult(
            granted=False,
            reason="REFUSED_INVALID_RECOVERY_OR_FLOOR",
            ap_npor_high=False,
            u43_owner="ec_a",
            pc2_wp_n_high=False,
            ordered_steps=tuple(steps),
        )
    steps.append("idb_and_recovery_mc1_verified")

    # 5. Deliberate update window unlock & AP handoff (Window 2: PB3=1, PC2=1, AU34 trap unarmed)
    flash.pc2_wp_n_high = True
    if not (flash.write_status_register(1, bp=0) and flash.write_status_register(2, cmp=0)):
        flash.pc2_wp_n_high = False
        steps.append("refused:unlock_failed")
        return UpdaterGateResult(
            granted=False,
            reason="UNLOCK_FAILED",
            ap_npor_high=False,
            u43_owner="ec_a",
            pc2_wp_n_high=False,
            ordered_steps=tuple(steps),
        )
    flash.u43_owner = "ap_b"
    steps.append("unlocked_and_handed_to_ap_b")
    return UpdaterGateResult(
        granted=True,
        reason="OTA_UPDATER_GRANTED",
        ap_npor_high=True,
        u43_owner="ap_b",
        pc2_wp_n_high=True,
        ordered_steps=tuple(steps),
    )


def simulate_boot_step(
    nor: bytearray,
    key: bytes,
    *,
    rot_monotonic_floor: int = 1,
    rot_idb_monotonic_floor: int = 1,
    allow_recovery: bool = False,
) -> tuple[str, int, str]:
    """Thin wrapper over simulate_boot_release() returning (target, slot_id, reason)."""
    rel = simulate_boot_release(
        nor,
        key,
        rot_monotonic_floor=rot_monotonic_floor,
        rot_idb_monotonic_floor=rot_idb_monotonic_floor,
        allow_recovery=allow_recovery,
    )
    return rel.target, rel.slot_id, rel.reason


def simulate_ack_boot_ok(
    nor: bytearray,
    key: bytes,
    *,
    release: BootRelease,
    fit_manifest: dict[str, Any] | None,
    verity_roots_env_bytes: bytes | None,
    verified_root_hash: str | None,
    verified_hash_offset: int | None,
    verified_data_blocks: int | None,
    tracker: AckTracker | None = None,
    boot_verified: bool = True,
    defer_to_next_gate: bool = False,
    flash: W25Q256JWEIMFlashModel | None = None,
) -> tuple[dict[str, Any], int, int]:
    """Strict development boot-to-ACK model bound to retained BootRelease identity (B02 + B09).

    Refuses halted/recovery releases, requires ALL FIT/verity/env evidence, never reselects
    the ACK target from mutable NOR (preserving newer AP-staged OTA records), and makes
    duplicate ACKs within the same boot generation strictly idempotent.
    """
    if not boot_verified:
        raise RuntimeError("cannot ACK unverified boot")
    if release.halted or release.recovery_used or release.slot_id not in (0, 1) or release.released_env is None:
        raise RuntimeError("cannot ACK halted, recovery, or non-normal boot release")
    if release.rot_monotonic_floor < 1 or release.rot_idb_monotonic_floor < 1:
        raise RuntimeError("invalid RoT monotonic floor (< 1)")

    # B02: Require live AckTracker whose current normal release matches EVERY identity field
    # BEFORE the duplicate-ACK check or either commit path (reject stale/superseded/halted/recovery!).
    if tracker is None or tracker.current_release is None:
        raise RuntimeError("cannot ACK without active current release on AckTracker")
    cur = tracker.current_release
    if (
        cur.halted
        or cur.recovery_used
        or release.boot_generation != tracker.boot_generation
        or release.boot_generation != cur.boot_generation
        or release.slot_id != cur.slot_id
        or release.slot_rollback_counter != cur.slot_rollback_counter
        or release.idb_rollback_counter != cur.idb_rollback_counter
        or release.released_env_source != cur.released_env_source
        or release.released_env != cur.released_env
        or release.rot_monotonic_floor != cur.rot_monotonic_floor
        or release.rot_idb_monotonic_floor != cur.rot_idb_monotonic_floor
    ):
        raise RuntimeError("cannot ACK stale or mismatched boot release")

    # B09: ALL FIT manifest, verity-roots.env, root hash, and geometry evidence are MANDATORY.
    if fit_manifest is None:
        raise RuntimeError("cannot ACK without signed FIT manifest")
    if verity_roots_env_bytes is None:
        raise RuntimeError("cannot ACK without verity-roots.env bytes")
    if verified_root_hash is None or not isinstance(verified_root_hash, str):
        raise RuntimeError("cannot ACK without verified_root_hash")
    if verified_hash_offset is None or isinstance(verified_hash_offset, bool) or not isinstance(verified_hash_offset, int):
        raise RuntimeError("cannot ACK without verified_hash_offset")
    if verified_data_blocks is None or isinstance(verified_data_blocks, bool) or not isinstance(verified_data_blocks, int):
        raise RuntimeError("cannot ACK without verified_data_blocks")

    rel_slot = release.slot_id
    rel_env = release.released_env
    effective_min_rb = max(rel_env["min_rollback_counter"], release.rot_monotonic_floor)

    ok_fit, reason_fit = ab.verify_fit_manifest(
        fit_manifest,
        expected_slot_id=rel_slot,
        min_rollback_counter=effective_min_rb,
        expected_root_hash=verified_root_hash,
        expected_data_blocks=verified_data_blocks,
        expected_hash_offset_bytes=verified_hash_offset,
        verity_roots_env_bytes=verity_roots_env_bytes,
        key=key,
    )
    if not ok_fit:
        raise RuntimeError(f"cannot ACK: FIT manifest verification failed ({reason_fit})")
    if fit_manifest.get("rollback_counter") != release.slot_rollback_counter:
        raise RuntimeError(
            f"cannot ACK: FIT rollback_counter ({fit_manifest.get('rollback_counter')}) "
            f"!= released slot {rel_slot} rollback_counter ({release.slot_rollback_counter})"
        )

    # B02: Duplicate ACK for the exact same boot identity is strictly idempotent (zero sequence bump!).
    if (
        tracker is not None
        and tracker.last_acked_opem is not None
        and tracker.last_acked_generation == release.boot_generation
        and tracker.last_acked_slot == rel_slot
        and tracker.last_acked_rollback_counter == release.slot_rollback_counter
        and tracker.last_acked_idb_counter == release.idb_rollback_counter
    ):
        return dict(tracker.last_acked_opem), tracker.last_mc0, tracker.last_mc1

    # Advance independent RoT monotonic counters MC0 & MC1 ONLY on confirmed ACK_BOOT_OK!
    new_mc0 = max(
        release.rot_monotonic_floor,
        rel_env["min_rollback_counter"],
        release.slot_rollback_counter,
    )
    new_mc1 = max(release.rot_idb_monotonic_floor, release.idb_rollback_counter)
    ack_seq = ab.increment_opem_sequence(rel_env["sequence"])
    ack_raw = ab.pack_opem_record(
        sequence=ack_seq,
        active_slot=rel_slot,
        tries_remaining=ab.MAX_TRIES,
        boot_ok=1,
        min_rollback_counter=new_mc0,
        last_good_slot=rel_slot,
    )
    ack_rec = ab.unpack_opem_record(ack_raw)

    if defer_to_next_gate:
        if tracker is None:
            raise RuntimeError("defer_to_next_gate=True requires an AckTracker instance")
        tracker.pending_journal_opem = dict(ack_rec)
        tracker.pending_mc0 = new_mc0
        tracker.pending_mc1 = new_mc1
        tracker.last_acked_generation = release.boot_generation
        tracker.last_acked_slot = rel_slot
        tracker.last_acked_rollback_counter = release.slot_rollback_counter
        tracker.last_acked_idb_counter = release.idb_rollback_counter
        tracker.last_acked_opem = dict(ack_rec)
        tracker.last_mc0 = new_mc0
        tracker.last_mc1 = new_mc1
        return ack_rec, new_mc0, new_mc1

    # Preserve any newer AP-staged OTA already persisted in NOR (commit ONLY if ack_seq > cur_seq).
    # Single protection-aware backing store: immediate ACK routes strictly through ec_nor_write_env_meta()
    # (legal ONLY while U3 owns U43 A-side PB3=0 after 0x09 RELEASE_NOR_TO_EC).
    flash_model = _resolve_flash_model(nor, flash)
    nor_bytes = flash_model.nor
    ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
    eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
    cur_src, cur_rec = ab.select_valid_env_meta(
        bytes(nor_bytes[ea_off : ea_off + ea_size]),
        bytes(nor_bytes[eb_off : eb_off + eb_size]),
    )
    if ack_seq > cur_rec["sequence"]:
        _write_alt_env_meta(flash_model, cur_src, ack_raw)

    if tracker is not None:
        tracker.last_acked_generation = release.boot_generation
        tracker.last_acked_slot = rel_slot
        tracker.last_acked_rollback_counter = release.slot_rollback_counter
        tracker.last_acked_idb_counter = release.idb_rollback_counter
        tracker.last_acked_opem = dict(ack_rec)
        tracker.last_mc0 = new_mc0
        tracker.last_mc1 = new_mc1

    return ack_rec, new_mc0, new_mc1


def independent_top_down_verity_verify(
    data: bytes,
    verity_blob: bytes,
    expected_root_hash_hex: str,
    expected_salt: bytes,
) -> tuple[bool, str, list[int]]:
    """Completely independent Linux dm-verity v1 top-down verifier for unit tests.

    Matches Linux drivers/md/dm-verity-target.c (including 1-block -> 0 tree levels)
    and partial unaligned data tails. Does NOT call build_dm_verity_tree() or
    verify_dm_verity_tree().
    """
    bs = 4096
    if len(verity_blob) < bs or len(verity_blob) % bs != 0:
        return False, "bad_size", []

    sb = verity_blob[:bs]
    magic, version, hash_type, _uuid, algo, data_bs, hash_bs, data_blocks, salt_size, pad1, salt_f, pad2 = (
        struct.unpack("<8sII16s32sIIQH6s256s168s", sb[:512])
    )
    if magic != b"verity\x00\x00":
        return False, "bad_magic", []
    if version != 1 or hash_type != 1:
        return False, "bad_version_or_type", []
    if algo != b"sha256" + b"\x00" * 26:
        return False, "bad_algo", []
    if data_bs != bs or hash_bs != bs:
        return False, "bad_block_sizes", []
    if data_blocks < 1:
        return False, "bad_data_blocks", []
    if salt_size != len(expected_salt) or salt_f[:salt_size] != expected_salt:
        return False, "bad_salt", []
    if salt_f[salt_size:] != b"\x00" * (256 - salt_size):
        return False, "dirty_salt_pad", []
    if pad1 != b"\x00" * 6 or pad2 != b"\x00" * 168 or sb[512:] != b"\x00" * (bs - 512):
        return False, "dirty_sb_pad", []
    if len(data) == 0:
        return False, "empty_data", []
    if len(data) % bs != 0:
        data = data + (b"\x00" * (bs - (len(data) % bs)))
    if len(data) != data_blocks * bs:
        return False, "data_size_mismatch", []

    # Exact Linux dm-verity level counts: 1 block -> [], 2..128 -> [1], 129 -> [2, 1], 16385 -> [129, 2, 1]
    counts: list[int] = []
    n = data_blocks
    while n > 1:
        n = (n + 127) // 128
        counts.append(n)

    if len(verity_blob) != (1 + sum(counts)) * bs:
        return False, "tree_blocks_mismatch", counts

    if data_blocks == 1:
        if hashlib.sha256(expected_salt + data[:bs]).hexdigest() != expected_root_hash_hex:
            return False, "root_mismatch", counts
        return True, "ok", counts

    # Slice top-down: root block at +4096, leaf blocks last.
    offset = bs
    levels_td: list[bytes] = []
    for cnt in reversed(counts):
        levels_td.append(verity_blob[offset : offset + cnt * bs])
        offset += cnt * bs

    if hashlib.sha256(expected_salt + levels_td[0]).hexdigest() != expected_root_hash_hex:
        return False, "root_mismatch", counts

    for li in range(len(levels_td) - 1):
        parent = levels_td[li]
        child = levels_td[li + 1]
        c_cnt = len(child) // bs
        for ci in range(c_cnt):
            want = parent[ci * 32 : (ci + 1) * 32]
            got = hashlib.sha256(expected_salt + child[ci * bs : (ci + 1) * bs]).digest()
            if got != want:
                return False, f"internal_mismatch_{li}_{ci}", counts
        if parent[c_cnt * 32 :] != b"\x00" * (len(parent) - c_cnt * 32):
            return False, f"internal_pad_{li}", counts

    leaf = levels_td[-1]
    for di in range(data_blocks):
        want = leaf[di * 32 : (di + 1) * 32]
        got = hashlib.sha256(expected_salt + data[di * bs : (di + 1) * bs]).digest()
        if got != want:
            return False, f"data_mismatch_{di}", counts
    if leaf[data_blocks * 32 :] != b"\x00" * (len(leaf) - data_blocks * 32):
        return False, "leaf_pad", counts

    return True, "ok", counts


def _make_fast_deterministic_blocks(tag: bytes, num_blocks: int) -> bytes:
    """Fast deterministic block generator (distinct 4096 B blocks without millions of Python loops)."""
    template = (tag + b"\x00" * 16)[:16] * 255  # 4080 bytes
    out = bytearray(num_blocks * 4096)
    mv = memoryview(out)
    for i in range(num_blocks):
        off = i * 4096
        mv[off : off + 16] = struct.pack("<QQ", i, i ^ 0xA5A55A5AF0F00F0F)
        mv[off + 16 : off + 4096] = template
    return bytes(out)


def _make_exec_script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat_mod.S_IXUSR | stat_mod.S_IXGRP | stat_mod.S_IXOTH)


def _make_ec_boot_status_resp(slot: int, *, status: int = 0, tries: int = 3, boot_ok: int = 0, rot_verified: int = 1) -> str:
    hdr = [f"0x{status:02x}", f"0x{slot:02x}", f"0x{tries:02x}", f"0x{boot_ok:02x}", f"0x{rot_verified:02x}"]
    return " ".join(hdr + ["0x00"] * 44)


class TestFlashLayoutAndContracts(unittest.TestCase):
    def test_u24_d1_r2_layout_exact_sum_alignment_and_zero_overlaps(self) -> None:
        layout = json.loads(ab.LAYOUT_JSON_PATH.read_text(encoding="utf-8"))
        self.assertEqual(layout["layout_revision"], "D1-R2")
        u24 = layout["u24_spi_nor"]
        self.assertEqual(u24["capacity_bytes"], 33_554_432)
        self.assertEqual(u24["erase_block_bytes"], 65_536)

        parts = u24["partitions"]
        expected = [
            ("boot_idb", 0x00000000, 524_288),
            ("boot_nor_a", 0x00080000, 3_670_016),
            ("boot_nor_b", 0x00400000, 3_670_016),
            ("recovery", 0x00780000, 24_641_536),
            ("env_meta_a", 0x01F00000, 262_144),
            ("env_meta_b", 0x01F40000, 262_144),
            ("tropic01_nv_reserved", 0x01F80000, 524_288),
        ]
        self.assertEqual(
            [(p["name"], p["offset_bytes"], p["size_bytes"]) for p in parts],
            expected,
        )
        self.assertEqual(ab.PARTITIONS, expected)

        cursor = 0
        total = 0
        for p in parts:
            off = p["offset_bytes"]
            sz = p["size_bytes"]
            self.assertEqual(off % 65_536, 0, f"{p['name']} offset not 64 KiB aligned")
            self.assertEqual(sz % 65_536, 0, f"{p['name']} size not 64 KiB aligned")
            self.assertEqual(off, cursor, f"overlap or gap before {p['name']}")
            cursor += sz
            total += sz
        self.assertEqual(total, 33_554_432)
        self.assertEqual(cursor, 33_554_432)

        budgets = u24["budgets"]
        self.assertEqual(budgets["boot_idb_max_bytes"], 524_288)
        self.assertEqual(budgets["boot_idb_payload_min_bytes"], 32_644)
        self.assertEqual(budgets["boot_idb_payload_max_bytes"], 524_160)
        self.assertEqual(budgets["boot_idb_rkns_file_offset_bytes"], 0x00008000)
        self.assertEqual(budgets["boot_nor_slot_max_bytes"], 3_670_016)
        self.assertLessEqual(budgets["boot_nor_expected_fit_bytes"], budgets["boot_nor_slot_max_bytes"])
        self.assertEqual(budgets["recovery_max_bytes"], 24_641_536)
        self.assertLessEqual(budgets["recovery_expected_fit_bytes"], budgets["recovery_max_bytes"])

    def test_u23_emmc_64gb_and_128gb_gpt_headroom_and_appended_contract(self) -> None:
        layout = json.loads(ab.LAYOUT_JSON_PATH.read_text(encoding="utf-8"))
        u23 = layout["u23_block_storage"]
        self.assertEqual(u23["dm_verity_format"], "dm-verity-v1-superblock")
        self.assertEqual(u23["dm_verity_storage_layout"], "appended-gpt-partition")
        self.assertEqual(u23["dm_verity_superblock_bytes"], 4096)
        self.assertEqual(u23["dm_verity_partition_max_bytes"], 4 * 1024 * 1024 * 1024)
        self.assertIn("hash_offset = data_bytes", u23["dm_verity_hash_offset_contract"])
        self.assertNotIn("dm_verity_hash_offset_bytes", u23)
        fixed = {p["name"]: p["size_bytes"] for p in u23["common_fixed_partitions"]}
        self.assertEqual(fixed["boot_a"], 128 * 1024 * 1024)
        self.assertEqual(fixed["boot_b"], 128 * 1024 * 1024)
        self.assertEqual(fixed["root_a"], 4 * 1024 * 1024 * 1024)
        self.assertEqual(fixed["root_b"], 4 * 1024 * 1024 * 1024)

        for profile_name in ("phase4a_emmc_64gb", "phase6_evt1_128gb"):
            prof = u23["profiles"][profile_name]
            usable = prof["usable_after_vendor_reserve_bytes"]
            gpt = prof["gpt_overhead_bytes"]
            parts = prof["partitions"]
            prev_end = 0
            sum_sizes = 0
            for p in parts:
                self.assertEqual(p["offset_bytes"] % u23["gpt_alignment_bytes"], 0)
                self.assertGreaterEqual(p["offset_bytes"], prev_end, f"overlap in {profile_name}")
                prev_end = p["offset_bytes"] + p["size_bytes"]
                sum_sizes += p["size_bytes"]
            self.assertLessEqual(sum_sizes + gpt, usable)
            self.assertGreaterEqual(
                prof["userdata_bytes"],
                prof["min_userdata_required_bytes"],
                f"insufficient userdata headroom in {profile_name}",
            )
            self.assertGreater(prof["userdata_headroom_over_min_bytes"], 0)

    def test_opbn_and_opem_strict_d2_d3_parity(self) -> None:
        self.assertEqual(struct.unpack("<I", ab.OPBN_MAGIC)[0], 0x4E42504F)
        self.assertEqual(struct.unpack("<I", ab.OPEM_MAGIC)[0], 0x4D45504F)
        self.assertEqual(ab.OPBN_STRUCT.size, 128)
        self.assertEqual(ab.OPEM_STRUCT.size, 64)

        payload = b"hello-openphone-boot-nor-payload" * 32
        hdr = ab.pack_opbn_header(slot_id=1, rollback_counter=5, payload=payload, flags=ab.FLAG_NORMAL)
        ok, reason, parsed = ab.verify_opbn_region(hdr + payload, expected_slot_id=1, min_rollback_counter=5)
        self.assertTrue(ok, reason)
        self.assertIsNotNone(parsed)
        if parsed is not None:
            self.assertEqual(parsed["slot_id"], 1)
            self.assertEqual(parsed["rollback_counter"], 5)
            self.assertEqual(parsed["flags"], 0)

        # Strict flags enforcement: reject unknown bits (3, 4, 0x80) and region mismatches
        for bad_flag in (3, 4, 0x80, 0xFFFFFFFF):
            with self.assertRaises(ValueError):
                ab.pack_opbn_header(0, 1, payload, flags=bad_flag)
            digest = ab.sha256_bytes(payload)
            h56 = struct.pack("<4sIIIII32s", ab.OPBN_MAGIC, 1, 0, 1, len(payload), bad_flag, digest)
            sig = ab.mock_tropic01_sign(ab.DEFAULT_TEST_KEY, h56)
            raw_bad = h56 + sig + b"\x00" * 8 + payload
            ok_bf, reason_bf, _ = ab.verify_opbn_region(raw_bad, 0, 1)
            self.assertFalse(ok_bf)
            self.assertEqual(reason_bf, "invalid_flags")

        # Flag mismatch: valid idb header must fail normal/recovery checks; pass expect_idb
        idb_payload = ab.make_deterministic_idb_payload(ab.IDB_MIN_PAYLOAD_BYTES)
        hdr_idb = ab.pack_opbn_header(0, 1, idb_payload, flags=ab.FLAG_IDB)
        ok_idb_as_norm, reason_in, _ = ab.verify_opbn_region(hdr_idb + idb_payload, 0, 1)
        self.assertFalse(ok_idb_as_norm)
        self.assertEqual(reason_in, "flags_mismatch")
        ok_idb_as_rec, reason_ir, _ = ab.verify_opbn_region(hdr_idb + idb_payload, 0, 1, expect_recovery=True)
        self.assertFalse(ok_idb_as_rec)
        self.assertEqual(reason_ir, "flags_mismatch")
        ok_idb_ok, reason_io, _ = ab.verify_opbn_region(hdr_idb + idb_payload, 0, 1, expect_idb=True)
        self.assertTrue(ok_idb_ok, reason_io)

        # Region max payload cap enforcement
        ok_cap, reason_cap, _ = ab.verify_opbn_region(
            hdr + payload, 1, 5, max_payload_size=len(payload) - 1
        )
        self.assertFalse(ok_cap)
        self.assertEqual(reason_cap, "payload_size_out_of_range")

        # Wrong key & anti-rollback rejection
        wrong_key = ab.sha256_bytes(b"wrong-key")
        ok_wrong, reason_wrong, _ = ab.verify_opbn_region(hdr + payload, 1, 5, key=wrong_key)
        self.assertFalse(ok_wrong)
        self.assertEqual(reason_wrong, "bad_signature")

        ok_rb, reason_rb, _ = ab.verify_opbn_region(hdr + payload, 1, 6)
        self.assertFalse(ok_rb)
        self.assertEqual(reason_rb, "rollback_rejected")

        ok_zero_min, reason_zm, _ = ab.verify_opbn_region(hdr + payload, 1, 0)
        self.assertFalse(ok_zero_min)
        self.assertEqual(reason_zm, "invalid_min_rollback_counter")

        # OPEM: reject min_rollback_counter < 1 both on pack and on raw verify
        with self.assertRaises(ValueError):
            ab.pack_opem_record(1, 0, 3, 1, 0, 0)

        p28 = struct.pack("<4sIIIIII", ab.OPEM_MAGIC, 1, 0, 3, 1, 0, 0)
        p32 = p28 + struct.pack("<I", zlib.crc32(p28) & 0xFFFFFFFF)
        bad_min_opem = p32 + ab.sha256_bytes(p32)
        ok_em0, reason_em0, _ = ab.verify_opem_record(bad_min_opem)
        self.assertFalse(ok_em0)
        self.assertEqual(reason_em0, "invalid_min_rollback_counter")

        # OPEM: reject sequence == UINT32_MAX wrap on increment
        rec_max = ab.pack_opem_record(ab.UINT32_MAX, 0, 3, 1, 1, 0)
        ok_max, reason_max, parsed_max = ab.verify_opem_record(rec_max)
        self.assertTrue(ok_max, reason_max)
        self.assertIsNotNone(parsed_max)
        with self.assertRaises(OverflowError):
            ab.increment_opem_sequence(ab.UINT32_MAX)
        with self.assertRaises(ValueError):
            ab.pack_opem_record(ab.UINT32_MAX + 1, 0, 3, 1, 1, 0)

    def test_b10_boot_idb_extent_bounds_and_rkns_magic_enforcement(self) -> None:
        def craft_signed_raw(slot_id: int, flags: int, payload: bytes) -> bytes:
            digest = ab.sha256_bytes(payload)
            h56 = struct.pack("<4sIIIII32s", ab.OPBN_MAGIC, 1, slot_id, 1, len(payload), flags, digest)
            sig = ab.mock_tropic01_sign(ab.DEFAULT_TEST_KEY, h56)
            return h56 + sig + (b"\x00" * 8) + payload

        # FLAG_IDB boundaries: 1 and 32643 rejected; 32644 and 524160 pass; 524161 rejected
        for bad_len in (1, 32_643, 524_161):
            with self.subTest(bad_idb_len=bad_len):
                raw_payload = bytearray(bad_len)
                if bad_len >= ab.IDB_MIN_PAYLOAD_BYTES:
                    raw_payload[ab.IDB_RKNS_PAYLOAD_OFFSET : ab.IDB_RKNS_PAYLOAD_OFFSET + 4] = b"RKNS"
                with self.assertRaises(ValueError):
                    ab.pack_opbn_header(0, 1, bytes(raw_payload), flags=ab.FLAG_IDB)
                crafted = craft_signed_raw(0, ab.FLAG_IDB, bytes(raw_payload))
                ok, reason, _ = ab.verify_opbn_region(crafted, 0, 1, expect_idb=True)
                self.assertFalse(ok)
                self.assertEqual(reason, "payload_size_out_of_range")

        for good_len in (32_644, 524_160):
            with self.subTest(good_idb_len=good_len):
                payload = ab.make_deterministic_idb_payload(good_len)
                hdr = ab.pack_opbn_header(0, 1, payload, flags=ab.FLAG_IDB)
                region = hdr + payload
                self.assertEqual(region[0x00008000:0x00008004], b"RKNS")
                ok, reason, parsed = ab.verify_opbn_region(region, 0, 1, expect_idb=True)
                self.assertTrue(ok, reason)
                self.assertIsNotNone(parsed)

        # Missing b"RKNS" at file offset 0x00008000 (payload offset 0x7F80) rejected in BOTH pack and verify!
        no_rkns = bytearray(ab.make_deterministic_idb_payload(32_644))
        no_rkns[ab.IDB_RKNS_PAYLOAD_OFFSET : ab.IDB_RKNS_PAYLOAD_OFFSET + 4] = b"NOPE"
        with self.assertRaises(ValueError):
            ab.pack_opbn_header(0, 1, bytes(no_rkns), flags=ab.FLAG_IDB)
        crafted_no_rkns = craft_signed_raw(0, ab.FLAG_IDB, bytes(no_rkns))
        ok_nr, reason_nr, _ = ab.verify_opbn_region(crafted_no_rkns, 0, 1, expect_idb=True)
        self.assertFalse(ok_nr)
        self.assertEqual(reason_nr, "missing_rkns_magic")

        # Flag-specific max bounds for FLAG_NORMAL (3,669,888) and FLAG_RECOVERY (24,641,408)
        self.assertEqual(ab.opbn_payload_bounds(ab.FLAG_NORMAL), (1, 3_669_888))
        self.assertEqual(ab.opbn_payload_bounds(ab.FLAG_RECOVERY), (1, 24_641_408))
        self.assertEqual(ab.opbn_payload_bounds(ab.FLAG_IDB), (32_644, 524_160))

        over_normal = bytes(3_669_889)
        with self.assertRaises(ValueError):
            ab.pack_opbn_header(0, 1, over_normal, flags=ab.FLAG_NORMAL)
        ok_on, reason_on, _ = ab.verify_opbn_region(craft_signed_raw(0, ab.FLAG_NORMAL, over_normal), 0, 1)
        self.assertFalse(ok_on)
        self.assertEqual(reason_on, "payload_size_out_of_range")

        # Recovery payload of 4 MiB (> boot_nor max 3.5 MiB, <= recovery max 23.5 MiB) succeeds cleanly,
        # while recovery max + 1 (24,641,409 B) is rejected in both pack and verify!
        rec_4m = bytes(4 * 1024 * 1024)
        hdr_rec = ab.pack_opbn_header(0, 1, rec_4m, flags=ab.FLAG_RECOVERY)
        ok_rec, reason_rec, _ = ab.verify_opbn_region(hdr_rec + rec_4m, 0, 1, expect_recovery=True)
        self.assertTrue(ok_rec, reason_rec)

        over_rec = bytes(24_641_409)
        with self.assertRaises(ValueError):
            ab.pack_opbn_header(0, 1, over_rec, flags=ab.FLAG_RECOVERY)
        ok_or, reason_or, _ = ab.verify_opbn_region(
            craft_signed_raw(0, ab.FLAG_RECOVERY, over_rec), 0, 1, expect_recovery=True
        )
        self.assertFalse(ok_or)
        self.assertEqual(reason_or, "payload_size_out_of_range")

    def test_boot_idb_rkns_marker_and_tamper_idb_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clean_dir = Path(tmp) / "clean"
            tamper_dir = Path(tmp) / "tamper"

            ab.build_ab_images(clean_dir, rollback_counter=2)
            clean_nor = bytearray((clean_dir / "u24-nor.bin").read_bytes())

            self.assertEqual(clean_nor[0x00008000:0x00008004], b"RKNS")
            idb_off, idb_size = ab.PARTITION_MAP["boot_idb"]
            ok_idb, reason_idb, hdr_idb = ab.verify_opbn_region(
                bytes(clean_nor[idb_off : idb_off + idb_size]), 0, 2, expect_idb=True
            )
            self.assertTrue(ok_idb, reason_idb)
            self.assertIsNotNone(hdr_idb)
            if hdr_idb is not None:
                self.assertEqual(hdr_idb["flags"], ab.FLAG_IDB)
                self.assertGreaterEqual(
                    ab.OPBN_HEADER_SIZE + hdr_idb["payload_size"],
                    0x00008000 + 4,
                    "boot_idb OPBN payload must cover file offset 0x00008000 RKNS marker",
                )

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "build_ab_images.py"),
                    "--out-dir",
                    str(tamper_dir),
                    "--rollback-counter",
                    "2",
                    "--tamper-idb",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            tamper_nor = bytearray((tamper_dir / "u24-nor.bin").read_bytes())

            diffs = [i for i in range(len(clean_nor)) if clean_nor[i] != tamper_nor[i]]
            self.assertEqual(diffs, [0x00008000])
            self.assertNotEqual(tamper_nor[0x00008000:0x00008004], b"RKNS")

            ok_tidb, reason_tidb, _ = ab.verify_opbn_region(
                bytes(tamper_nor[idb_off : idb_off + idb_size]), 0, 2, expect_idb=True
            )
            self.assertFalse(ok_tidb)
            self.assertEqual(reason_tidb, "payload_sha256_mismatch")

            target, slot, detail = simulate_boot_step(
                tamper_nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2
            )
            self.assertEqual(target, "halt")
            self.assertEqual(slot, -1)
            self.assertEqual(detail, "boot_idb_failed:payload_sha256_mismatch")


class TestDmVerityV1TopDown(unittest.TestCase):
    def test_top_down_superblock_and_multi_level_trees_1_2_64_128_129_16385(self) -> None:
        cases = [
            (1, []),
            (2, [1]),
            (64, [1]),
            (128, [1]),
            (129, [2, 1]),
            (16_385, [129, 2, 1]),
        ]
        for num_blocks, expected_levels in cases:
            with self.subTest(blocks=num_blocks):
                data = _make_fast_deterministic_blocks(f"blk{num_blocks}".encode("ascii"), num_blocks)
                verity_blob, root_hash, level_counts = ab.build_dm_verity_tree(data)

                self.assertEqual(level_counts, expected_levels)
                expected_total_bytes = (1 + sum(expected_levels)) * 4096
                self.assertEqual(len(verity_blob), expected_total_bytes)

                ok_lib, reason_lib, sb = ab.verify_dm_verity_tree_detailed(data, verity_blob, root_hash)
                self.assertTrue(ok_lib, reason_lib)
                self.assertIsNotNone(sb)
                if sb is not None:
                    self.assertEqual(sb["magic"], b"verity\x00\x00")
                    self.assertEqual(sb["version"], 1)
                    self.assertEqual(sb["hash_type"], 1)
                    self.assertEqual(sb["data_block_size"], 4096)
                    self.assertEqual(sb["hash_block_size"], 4096)
                    self.assertEqual(sb["data_blocks"], num_blocks)
                    self.assertEqual(sb["salt_size"], 32)
                    self.assertEqual(sb["salt"], ab.DEFAULT_VERITY_SALT)

                ok_ind, reason_ind, ind_counts = independent_top_down_verity_verify(
                    data, verity_blob, root_hash, ab.DEFAULT_VERITY_SALT
                )
                self.assertTrue(ok_ind, reason_ind)
                self.assertEqual(ind_counts, expected_levels)

                # Exact Linux 1-block parity: 0 tree levels, superblock only (4096 B), root_hash = SHA256(salt || data_block_0)
                if num_blocks == 1:
                    self.assertEqual(len(verity_blob), 4096)
                    self.assertEqual(level_counts, [])
                    self.assertEqual(
                        hashlib.sha256(ab.DEFAULT_VERITY_SALT + data[:4096]).hexdigest(),
                        root_hash,
                    )

                # Exact top-down layout for 2-level tree (129 blocks -> [2, 1])
                if num_blocks == 129:
                    root_blk = verity_blob[4096:8192]
                    leaf_blk_0 = verity_blob[8192:12288]
                    leaf_blk_1 = verity_blob[12288:16384]
                    self.assertEqual(
                        hashlib.sha256(ab.DEFAULT_VERITY_SALT + root_blk).hexdigest(),
                        root_hash,
                    )
                    self.assertEqual(
                        root_blk[0:32],
                        hashlib.sha256(ab.DEFAULT_VERITY_SALT + leaf_blk_0).digest(),
                    )
                    self.assertEqual(
                        root_blk[32:64],
                        hashlib.sha256(ab.DEFAULT_VERITY_SALT + leaf_blk_1).digest(),
                    )
                    self.assertEqual(root_blk[64:], b"\x00" * (4096 - 64))
                    self.assertEqual(
                        leaf_blk_1[0:32],
                        hashlib.sha256(ab.DEFAULT_VERITY_SALT + data[128 * 4096 : 129 * 4096]).digest(),
                    )
                    self.assertEqual(leaf_blk_1[32:], b"\x00" * (4096 - 32))

                # 1-byte flip detection in data blocks (start, middle, end)
                data_probes = sorted({0, 1, 4095, len(data) // 2, len(data) - 2, len(data) - 1})
                for off in data_probes:
                    mut_d = bytearray(data)
                    mut_d[off] ^= 0x01
                    ok_m, _, _ = independent_top_down_verity_verify(
                        bytes(mut_d), verity_blob, root_hash, ab.DEFAULT_VERITY_SALT
                    )
                    self.assertFalse(ok_m, f"missed data flip at offset {off} (blocks={num_blocks})")
                    self.assertFalse(ab.verify_dm_verity_tree(bytes(mut_d), verity_blob, root_hash))

                # 1-byte flip detection in hash-tree blocks (all blocks for <= 129, sampled across all 3 levels for 16385)
                total_vblocks = len(verity_blob) // 4096
                if total_vblocks > 1:
                    probe_blks = (
                        list(range(1, total_vblocks))
                        if num_blocks <= 129
                        else [1, 2, 3, 4, total_vblocks // 2, total_vblocks - 1]
                    )
                    for blk_idx in probe_blks:
                        for inner_off in (0, 31, 4095):
                            mut_v = bytearray(verity_blob)
                            mut_v[blk_idx * 4096 + inner_off] ^= 0x80
                            ok_mv, _, _ = independent_top_down_verity_verify(
                                data, bytes(mut_v), root_hash, ab.DEFAULT_VERITY_SALT
                            )
                            self.assertFalse(
                                ok_mv,
                                f"missed hash-tree flip in blk {blk_idx} +{inner_off} (blocks={num_blocks})",
                            )
                            self.assertFalse(ab.verify_dm_verity_tree(data, bytes(mut_v), root_hash))

                # 1-byte flip detection in superblock fields
                for sb_off in (0, 8, 12, 32, 64, 68, 72, 80, 84, 88, 150, 400, 4095):
                    mut_sb = bytearray(verity_blob)
                    mut_sb[sb_off] ^= 0x01
                    ok_sb, _, _ = independent_top_down_verity_verify(
                        data, bytes(mut_sb), root_hash, ab.DEFAULT_VERITY_SALT
                    )
                    self.assertFalse(ok_sb, f"missed superblock flip at +{sb_off} (blocks={num_blocks})")
                    self.assertFalse(ab.verify_dm_verity_tree(data, bytes(mut_sb), root_hash))

    def test_partial_unaligned_tails_appended_gpt_layout_and_4gib_bound(self) -> None:
        # Partial unaligned tails: 100 B (1 block, 0 levels), 4097 B (2 blocks, [1]), 129*4096-13 B (129 blocks, [2, 1])
        tail_cases = [
            (100, 1, []),
            (4097, 2, [1]),
            (129 * 4096 - 13, 129, [2, 1]),
        ]
        for raw_len, expected_blocks, expected_levels in tail_cases:
            with self.subTest(raw_len=raw_len):
                raw = ab.make_deterministic_payload(f"tail-{raw_len}", raw_len)
                combined, verity_blob, root_hash, levels, hash_offset, data_blocks = (
                    ab.build_appended_verity_image(raw)
                )
                self.assertEqual(data_blocks, expected_blocks)
                self.assertEqual(levels, expected_levels)
                self.assertEqual(hash_offset, expected_blocks * 4096)
                self.assertEqual(len(combined), hash_offset + len(verity_blob))
                self.assertEqual(combined[hash_offset:], verity_blob)
                self.assertEqual(combined[hash_offset : hash_offset + 8], b"verity\x00\x00")
                # Padding tail in combined image must be zeroed
                self.assertEqual(combined[raw_len:hash_offset], b"\x00" * (hash_offset - raw_len))

                ok_app, reason_app, _ = ab.verify_appended_verity_image(combined, root_hash, hash_offset)
                self.assertTrue(ok_app, reason_app)
                ok_lib, reason_lib, _ = ab.verify_dm_verity_tree_detailed(raw, verity_blob, root_hash)
                self.assertTrue(ok_lib, reason_lib)
                ok_ind, reason_ind, ind_counts = independent_top_down_verity_verify(
                    raw, verity_blob, root_hash, ab.DEFAULT_VERITY_SALT
                )
                self.assertTrue(ok_ind, reason_ind)
                self.assertEqual(ind_counts, expected_levels)

                # Wrong hash_offset rejected
                ok_bad_off, _, _ = ab.verify_appended_verity_image(combined, root_hash, hash_offset + 4096)
                self.assertFalse(ok_bad_off)

        # Combined 4 GiB GPT partition bound enforced
        # 1,048,576 blocks * 4096 = 4 GiB data alone -> leaves zero room for superblock + Merkle tree -> rejected!
        with self.assertRaises(ValueError):
            ab.check_verity_partition_fit(1_048_576)
        # Just under 4 GiB (e.g. 1,000,000 blocks ~3.81 GiB + ~31 MiB tree < 4 GiB) fits!
        hoff, total, lvls = ab.check_verity_partition_fit(1_000_000)
        self.assertEqual(hoff, 1_000_000 * 4096)
        self.assertLessEqual(total, ab.ROOT_PARTITION_MAX_BYTES)
        self.assertEqual(len(lvls), 3)

        # Small custom partition cap rejects oversize combined image directly in build_appended_verity_image
        two_blks = _make_fast_deterministic_blocks(b"cap", 2)
        with self.assertRaises(ValueError):
            ab.build_appended_verity_image(two_blks, max_partition_bytes=3 * 4096)  # needs 4 * 4096


class TestFitManifestsAndRollback(unittest.TestCase):
    def test_dual_fit_manifests_verity_roots_env_and_negative_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build"
            manifest = ab.build_ab_images(
                out,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=3,
                min_rollback_counter=2,
            )

            for fname in (
                "root_a.img",
                "root_b.img",
                "root_a.verity",
                "root_b.verity",
                "boot_a.fit-manifest.json",
                "boot_b.fit-manifest.json",
                "verity-roots.env",
            ):
                p = out / fname
                self.assertTrue(p.is_file(), f"missing {fname}")
                self.assertIn(fname, manifest["artifacts"])
                self.assertEqual(manifest["artifacts"][fname]["sha256"], ab.sha256_hex(p.read_bytes()))

            # Combined appended root_a.img & root_b.img contain superblock at hash_offset = data_bytes
            root_a_img = (out / "root_a.img").read_bytes()
            root_b_img = (out / "root_b.img").read_bytes()
            hoff_a = manifest["dm_verity"]["root_a"]["hash_offset_bytes"]
            hoff_b = manifest["dm_verity"]["root_b"]["hash_offset_bytes"]
            rh_a = manifest["dm_verity"]["root_a"]["root_hash"]
            rh_b = manifest["dm_verity"]["root_b"]["root_hash"]
            self.assertEqual(hoff_a, ab.DEFAULT_ROOT_IMAGE_BLOCKS * 4096)
            self.assertEqual(hoff_b, ab.DEFAULT_ROOT_IMAGE_BLOCKS * 4096)
            self.assertLessEqual(len(root_a_img), ab.ROOT_PARTITION_MAX_BYTES)
            self.assertLessEqual(len(root_b_img), ab.ROOT_PARTITION_MAX_BYTES)
            self.assertEqual(root_a_img[hoff_a:], (out / "root_a.verity").read_bytes())
            self.assertEqual(root_b_img[hoff_b:], (out / "root_b.verity").read_bytes())
            self.assertTrue(ab.verify_appended_verity_image(root_a_img, rh_a, hoff_a)[0])
            self.assertTrue(ab.verify_appended_verity_image(root_b_img, rh_b, hoff_b)[0])

            fit_a = json.loads((out / "boot_a.fit-manifest.json").read_text(encoding="utf-8"))
            fit_b = json.loads((out / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
            env_bytes = (out / "verity-roots.env").read_bytes()
            env_sha = ab.sha256_hex(env_bytes)

            # FIT manifests bind REAL verity_roots_env_sha256, hash_offset, data_blocks, salt, root_hash
            self.assertEqual(fit_a["verity_roots_env_sha256"], env_sha)
            self.assertEqual(fit_b["verity_roots_env_sha256"], env_sha)
            self.assertEqual(fit_a["dm_verity"]["verity_hash_offset_bytes"], hoff_a)
            self.assertEqual(fit_b["dm_verity"]["verity_hash_offset_bytes"], hoff_b)

            ok_a, r_a = ab.verify_fit_manifest(
                fit_a,
                0,
                2,
                expected_root_hash=rh_a,
                expected_hash_offset_bytes=hoff_a,
                verity_roots_env_bytes=env_bytes,
            )
            self.assertTrue(ok_a, r_a)
            ok_b, r_b = ab.verify_fit_manifest(
                fit_b,
                1,
                3,
                expected_root_hash=rh_b,
                expected_hash_offset_bytes=hoff_b,
                verity_roots_env_bytes=env_bytes,
            )
            self.assertTrue(ok_b, r_b)

            # Exact verity-roots.env keys
            env_kv = ab.parse_verity_roots_env(env_bytes)
            self.assertEqual(env_kv["ROOT_HASH_A"], rh_a)
            self.assertEqual(env_kv["ROOT_HASH_B"], rh_b)
            self.assertEqual(env_kv["VERITY_SALT"], ab.DEFAULT_VERITY_SALT.hex())
            self.assertEqual(env_kv["VERITY_DATA_BLOCKS_A"], str(ab.DEFAULT_ROOT_IMAGE_BLOCKS))
            self.assertEqual(env_kv["VERITY_DATA_BLOCKS_B"], str(ab.DEFAULT_ROOT_IMAGE_BLOCKS))
            self.assertEqual(env_kv["VERITY_HASH_OFFSET_A"], str(hoff_a))
            self.assertEqual(env_kv["VERITY_HASH_OFFSET_B"], str(hoff_b))

            # Negatives
            bad_missing = dict(fit_a)
            del bad_missing["signature"]
            self.assertEqual(ab.verify_fit_manifest(bad_missing, 0, 2), (False, "missing_signature"))
            self.assertEqual(ab.verify_fit_manifest(fit_a, 1, 2), (False, "slot_mismatch"))
            self.assertEqual(ab.verify_fit_manifest(fit_b, 0, 2), (False, "slot_mismatch"))
            self.assertEqual(ab.verify_fit_manifest(fit_a, 0, 3), (False, "rollback_rejected"))
            self.assertEqual(
                ab.verify_fit_manifest(fit_b, 1, 3, key=ab.sha256_bytes(b"other-key")),
                (False, "bad_signature"),
            )

            tampered_rh = json.loads(json.dumps(fit_b))
            tampered_rh["dm_verity"]["root_hash"] = "0" * 64
            self.assertEqual(ab.verify_fit_manifest(tampered_rh, 1, 3), (False, "manifest_sha256_mismatch"))
            self.assertEqual(
                ab.verify_fit_manifest(fit_b, 1, 3, expected_root_hash=rh_a),
                (False, "root_hash_mismatch"),
            )

            # Tampered verity-roots.env bytes rejected via real SHA-256 binding
            tampered_env = env_bytes + b"# tampered\n"
            self.assertEqual(
                ab.verify_fit_manifest(fit_b, 1, 3, verity_roots_env_bytes=tampered_env),
                (False, "verity_roots_env_sha256_mismatch"),
            )

    def test_boot_nor_only_ota_post_ack_independent_mc0_mc1(self) -> None:
        # NEW-2 / B02: IDB=2, A=2, B=5, MC0=5, MC1=2, opem.min_rb=5 -> boots boot_nor_b (slot=1), NOT halt!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "nor_only_ota"
            ab.build_ab_images(
                out,
                active_slot=1,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=5,
                idb_rollback_counter=2,
                min_rollback_counter=5,
                sequence=20,
                tries=3,
                boot_ok=1,
                last_good_slot=1,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            target, slot, detail = simulate_boot_step(
                nor,
                ab.DEFAULT_TEST_KEY,
                rot_monotonic_floor=5,
                rot_idb_monotonic_floor=2,
            )
            self.assertEqual((target, slot, detail), ("boot_nor_b", 1, "active_verified"))

            # Independent MC1 downgrade: IDB=1 with MC1=2 -> halts boot_idb_failed:rollback_rejected!
            out_bad_idb = Path(tmp) / "idb_downgrade"
            ab.build_ab_images(
                out_bad_idb,
                active_slot=1,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=5,
                idb_rollback_counter=1,
                min_rollback_counter=5,
                sequence=20,
                tries=3,
                boot_ok=1,
                last_good_slot=1,
            )
            nor_bad = bytearray((out_bad_idb / "u24-nor.bin").read_bytes())
            t2, s2, d2 = simulate_boot_step(
                nor_bad,
                ab.DEFAULT_TEST_KEY,
                rot_monotonic_floor=5,
                rot_idb_monotonic_floor=2,
            )
            self.assertEqual((t2, s2, d2), ("halt", -1, "boot_idb_failed:rollback_rejected"))

    def test_independent_rot_floors_revert_keeps_boot_ok_zero_alt_writes_and_ack_manifest_binding(self) -> None:
        # Scenario A: Pending OTA B (rb=3) over healthy A (rb=2), IDB=2, MC0=2, MC1=2.
        # Pending boots write ONLY alternate env_meta and never advance floors; revert keeps boot_ok=0!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ota_fail_floor"
            ab.build_ab_images(
                out,
                active_slot=1,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=3,
                idb_rollback_counter=2,
                min_rollback_counter=2,
                sequence=5,
                tries=3,
                boot_ok=0,
                last_good_slot=0,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            mc0, mc1 = 2, 2
            ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
            eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]

            for expected_tries_after, expected_src in ((2, "env_meta_b"), (1, "env_meta_a"), (0, "env_meta_b")):
                target, slot, detail = simulate_boot_step(
                    nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=mc0, rot_idb_monotonic_floor=mc1
                )
                self.assertEqual((target, slot, detail), ("boot_nor_b", 1, "active_verified"))
                src, rec = ab.select_valid_env_meta(
                    bytes(nor[ea_off : ea_off + ea_size]),
                    bytes(nor[eb_off : eb_off + eb_size]),
                )
                self.assertEqual(src, expected_src)
                self.assertEqual(rec["tries_remaining"], expected_tries_after)
                # Alternate copy preserves prior sequence (crash-safe redundancy!)
                _, rec_a = ab.verify_opem_record(bytes(nor[ea_off : ea_off + ea_size]))[0], ab.unpack_opem_record(bytes(nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE]))
                _, rec_b = ab.verify_opem_record(bytes(nor[eb_off : eb_off + eb_size]))[0], ab.unpack_opem_record(bytes(nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE]))
                self.assertEqual(abs(rec_a["sequence"] - rec_b["sequence"]), 1)

            # 4th boot reverts to Slot A (rb=2), writes ONLY alternate env_meta, and KEEPS boot_ok=0 (watchdog armed)!
            tracker_a = AckTracker()
            rel_a = simulate_boot_release(
                nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=mc0, rot_idb_monotonic_floor=mc1, tracker=tracker_a
            )
            self.assertEqual((rel_a.target, rel_a.slot_id, rel_a.reason), ("boot_nor_a", 0, "auto_reverted_to_last_good"))
            src, rec = ab.select_valid_env_meta(
                bytes(nor[ea_off : ea_off + ea_size]),
                bytes(nor[eb_off : eb_off + eb_size]),
            )
            self.assertEqual(src, "env_meta_a")
            self.assertEqual(rec["active_slot"], 0)
            self.assertEqual(rec["boot_ok"], 0)  # Watchdog STILL armed until real ACK_BOOT_OK!

            # Real ACK_BOOT_OK on reverted Slot A marks boot_ok=1, tries=3
            fit_a = json.loads((out / "boot_a.fit-manifest.json").read_text(encoding="utf-8"))
            env_bytes = (out / "verity-roots.env").read_bytes()
            committed_a, mc0, mc1 = simulate_ack_boot_ok(
                nor,
                ab.DEFAULT_TEST_KEY,
                release=rel_a,
                fit_manifest=fit_a,
                verity_roots_env_bytes=env_bytes,
                verified_root_hash=fit_a["dm_verity"]["root_hash"],
                verified_hash_offset=fit_a["dm_verity"]["verity_hash_offset_bytes"],
                verified_data_blocks=fit_a["dm_verity"]["data_blocks"],
                tracker=tracker_a,
            )
            self.assertEqual(committed_a["active_slot"], 0)
            self.assertEqual(committed_a["boot_ok"], 1)
            self.assertEqual(committed_a["tries_remaining"], 3)
            self.assertEqual((mc0, mc1), (2, 2))

        # Scenario B: B02 + B09 — strict BootRelease binding, mandatory FIT/env/root/geometry evidence,
        # idempotent duplicate ACK, and preserving newer AP-staged OTA!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ota_ack_floor"
            ab.build_ab_images(
                out,
                active_slot=1,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=5,
                idb_rollback_counter=2,
                min_rollback_counter=2,
                sequence=10,
                tries=3,
                boot_ok=0,
                last_good_slot=0,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            fit_a = json.loads((out / "boot_a.fit-manifest.json").read_text(encoding="utf-8"))
            fit_b = json.loads((out / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
            env_bytes = (out / "verity-roots.env").read_bytes()
            mc0, mc1 = 2, 2
            tracker_b = AckTracker()

            rel_b = simulate_boot_release(
                nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=mc0, rot_idb_monotonic_floor=mc1, tracker=tracker_b
            )
            self.assertEqual((rel_b.target, rel_b.slot_id), ("boot_nor_b", 1))
            b_ev = {
                "fit_manifest": fit_b,
                "verity_roots_env_bytes": env_bytes,
                "verified_root_hash": fit_b["dm_verity"]["root_hash"],
                "verified_hash_offset": fit_b["dm_verity"]["verity_hash_offset_bytes"],
                "verified_data_blocks": fit_b["dm_verity"]["data_blocks"],
            }

            # B09: omitting ALL evidence, omitting each individual field, wrong root/offset/blocks/manifest/key/env ALL fail!
            with self.assertRaises(RuntimeError):
                simulate_ack_boot_ok(
                    nor, ab.DEFAULT_TEST_KEY, release=rel_b,
                    fit_manifest=None, verity_roots_env_bytes=None,
                    verified_root_hash=None, verified_hash_offset=None, verified_data_blocks=None,
                    tracker=tracker_b,
                )
            for omit_key in list(b_ev.keys()):
                kw = dict(b_ev)
                kw[omit_key] = None
                with self.assertRaises(RuntimeError, msg=f"must reject missing {omit_key}"):
                    simulate_ack_boot_ok(nor, ab.DEFAULT_TEST_KEY, release=rel_b, tracker=tracker_b, **kw)
            for bad_kw in (
                {**b_ev, "fit_manifest": fit_a},
                {**b_ev, "verity_roots_env_bytes": env_bytes + b"\n# bad\n"},
                {**b_ev, "verified_root_hash": "0" * 64},
                {**b_ev, "verified_hash_offset": b_ev["verified_hash_offset"] + 4096},
                {**b_ev, "verified_data_blocks": b_ev["verified_data_blocks"] + 1},
                {**b_ev, "boot_verified": False},
            ):
                with self.assertRaises(RuntimeError):
                    simulate_ack_boot_ok(nor, ab.DEFAULT_TEST_KEY, release=rel_b, tracker=tracker_b, **bad_kw)

            # Wrong key fails verify_fit_manifest
            with self.assertRaises(RuntimeError):
                simulate_ack_boot_ok(nor, ab.sha256_bytes(b"wrong-key"), release=rel_b, tracker=tracker_b, **b_ev)

            # Verify verify_fit_manifest() itself rejects omitted verity_roots_env_bytes
            self.assertEqual(
                ab.verify_fit_manifest(fit_b, expected_slot_id=1, min_rollback_counter=2),
                (False, "missing_verity_roots_env"),
            )

            # B02 Case 1: Stage pending Slot A @ seq=13 BEFORE ACK; ACK with A evidence MUST FAIL;
            # ACK with B evidence marks B@12 (floors 5/2) and preserves newer AP-staged A@13!
            ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
            eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
            nor_ota = bytearray(nor)
            staged_ota_a = ab.pack_opem_record(
                sequence=13, active_slot=0, tries_remaining=3, boot_ok=0, min_rollback_counter=2, last_good_slot=1
            )
            nor_ota[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = staged_ota_a
            a_ev = {
                "fit_manifest": fit_a,
                "verity_roots_env_bytes": env_bytes,
                "verified_root_hash": fit_a["dm_verity"]["root_hash"],
                "verified_hash_offset": fit_a["dm_verity"]["verity_hash_offset_bytes"],
                "verified_data_blocks": fit_a["dm_verity"]["data_blocks"],
            }
            with self.assertRaises(RuntimeError):
                simulate_ack_boot_ok(nor_ota, ab.DEFAULT_TEST_KEY, release=rel_b, tracker=tracker_b, **a_ev)

            committed_ota, mc0_ota, mc1_ota = simulate_ack_boot_ok(
                nor_ota, ab.DEFAULT_TEST_KEY, release=rel_b, tracker=tracker_b, **b_ev
            )
            self.assertEqual((committed_ota["active_slot"], committed_ota["sequence"], committed_ota["boot_ok"]), (1, 12, 1))
            self.assertEqual((mc0_ota, mc1_ota), (5, 2))
            _, nor_after = ab.select_valid_env_meta(
                bytes(nor_ota[ea_off : ea_off + ea_size]),
                bytes(nor_ota[eb_off : eb_off + eb_size]),
            )
            self.assertEqual((nor_after["sequence"], nor_after["active_slot"], nor_after["boot_ok"]), (13, 0, 0))

            # B02 Case 2: No intervening OTA — valid ACK B gives seq=12, duplicate ACK B stays seq=12!
            tracker_dup = AckTracker()
            rel_dup = simulate_boot_release(
                nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=tracker_dup
            )
            # Note rel_dup decremented tries once more on `nor`; reset sequence cleanly by checking exact +1 then +0!
            committed, mc0, mc1 = simulate_ack_boot_ok(
                nor, ab.DEFAULT_TEST_KEY, release=rel_dup, tracker=tracker_dup, **b_ev
            )
            expected_ack_seq = rel_dup.released_env["sequence"] + 1
            self.assertEqual((mc0, mc1), (5, 2))
            self.assertEqual(committed["min_rollback_counter"], 5)
            self.assertEqual(committed["last_good_slot"], 1)
            self.assertEqual(committed["boot_ok"], 1)
            self.assertEqual(committed["sequence"], expected_ack_seq)

            committed_dup, mc0_dup, mc1_dup = simulate_ack_boot_ok(
                nor, ab.DEFAULT_TEST_KEY, release=rel_dup, tracker=tracker_dup, **b_ev
            )
            self.assertEqual(committed_dup["sequence"], expected_ack_seq)
            self.assertEqual((mc0_dup, mc1_dup), (5, 2))

            # B02 deferred OPAJ parity matching C test_ec_core.c 100%:
            # (a) A=2, B=5, IDB=2, floors 2/2; pending B@10->11; ACK B deferred; stage A@13; Gate 2 -> (slot=1, seq=15, boot_ok=0, tries=2, MC0=5, MC1=2)
            # (b) A=5 variant -> Gate 2 -> (slot=0, seq=14, boot_ok=0, tries=2, MC0=5, MC1=2)
            # (c) No OTA; duplicate ACK B deferred; Gate 2 -> (slot=1, seq=12, boot_ok=1, tries=3, MC0=5, MC1=2)
            for a_rb, expect_tuple in (
                (2, ("boot_nor_b", 1, 15, 0, 2, 5, 2)),
                (5, ("boot_nor_a", 0, 14, 0, 2, 5, 2)),
            ):
                d_out = Path(tmp) / f"deferred_b02_a{a_rb}"
                ab.build_ab_images(
                    d_out,
                    active_slot=1,
                    slot_a_rollback_counter=a_rb,
                    slot_b_rollback_counter=5,
                    idb_rollback_counter=2,
                    min_rollback_counter=2,
                    sequence=10,
                    tries=3,
                    boot_ok=0,
                    last_good_slot=0,
                )
                d_nor = bytearray((d_out / "u24-nor.bin").read_bytes())
                d_fit_b = json.loads((d_out / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
                d_env = (d_out / "verity-roots.env").read_bytes()
                d_trk = AckTracker()
                d_rel1 = simulate_boot_release(
                    d_nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=d_trk
                )
                self.assertEqual((d_rel1.slot_id, d_rel1.released_env["sequence"]), (1, 11))
                simulate_ack_boot_ok(
                    d_nor, ab.DEFAULT_TEST_KEY, release=d_rel1,
                    fit_manifest=d_fit_b, verity_roots_env_bytes=d_env,
                    verified_root_hash=d_fit_b["dm_verity"]["root_hash"],
                    verified_hash_offset=d_fit_b["dm_verity"]["verity_hash_offset_bytes"],
                    verified_data_blocks=d_fit_b["dm_verity"]["data_blocks"],
                    tracker=d_trk, defer_to_next_gate=True,
                )
                d_nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = ab.pack_opem_record(
                    sequence=13, active_slot=0, tries_remaining=3, boot_ok=0, min_rollback_counter=2, last_good_slot=1
                )
                d_rel2 = simulate_boot_release(
                    d_nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=d_trk
                )
                self.assertEqual(
                    (
                        d_rel2.target,
                        d_rel2.slot_id,
                        d_rel2.released_env["sequence"],
                        d_rel2.released_env["boot_ok"],
                        d_rel2.released_env["tries_remaining"],
                        d_rel2.rot_monotonic_floor,
                        d_rel2.rot_idb_monotonic_floor,
                    ),
                    expect_tuple,
                )

            d_out_c = Path(tmp) / "deferred_b02_dup"
            ab.build_ab_images(
                d_out_c,
                active_slot=1, slot_a_rollback_counter=2, slot_b_rollback_counter=5,
                idb_rollback_counter=2, min_rollback_counter=2,
                sequence=10, tries=3, boot_ok=0, last_good_slot=0,
            )
            d_nor_c = bytearray((d_out_c / "u24-nor.bin").read_bytes())
            d_fit_bc = json.loads((d_out_c / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
            d_env_c = (d_out_c / "verity-roots.env").read_bytes()
            d_trk_c = AckTracker()
            d_rel_c1 = simulate_boot_release(
                d_nor_c, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=d_trk_c
            )
            for _ in range(2):
                ack_c, _, _ = simulate_ack_boot_ok(
                    d_nor_c, ab.DEFAULT_TEST_KEY, release=d_rel_c1,
                    fit_manifest=d_fit_bc, verity_roots_env_bytes=d_env_c,
                    verified_root_hash=d_fit_bc["dm_verity"]["root_hash"],
                    verified_hash_offset=d_fit_bc["dm_verity"]["verity_hash_offset_bytes"],
                    verified_data_blocks=d_fit_bc["dm_verity"]["data_blocks"],
                    tracker=d_trk_c, defer_to_next_gate=True,
                )
                self.assertEqual(ack_c["sequence"], 12)
            d_rel_c2 = simulate_boot_release(
                d_nor_c, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=d_trk_c
            )
            self.assertEqual(
                (
                    d_rel_c2.target,
                    d_rel_c2.slot_id,
                    d_rel_c2.released_env["sequence"],
                    d_rel_c2.released_env["boot_ok"],
                    d_rel_c2.released_env["tries_remaining"],
                    d_rel_c2.rot_monotonic_floor,
                    d_rel_c2.rot_idb_monotonic_floor,
                ),
                ("boot_nor_b", 1, 12, 1, 3, 5, 2),
            )

            # Critic R4 B02: stale-generation release MUST be rejected in BOTH immediate & deferred modes,
            # leaving NOR, tracker, journal, and floors untouched; next gate matches no-ACK control!
            for defer_mode in (False, True):
                s_out = Path(tmp) / f"stale_b02_defer_{int(defer_mode)}"
                ab.build_ab_images(
                    s_out,
                    active_slot=1, slot_a_rollback_counter=2, slot_b_rollback_counter=5,
                    idb_rollback_counter=2, min_rollback_counter=2,
                    sequence=10, tries=3, boot_ok=0, last_good_slot=0,
                )
                s_nor = bytearray((s_out / "u24-nor.bin").read_bytes())
                s_fit_a = json.loads((s_out / "boot_a.fit-manifest.json").read_text(encoding="utf-8"))
                s_fit_b = json.loads((s_out / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
                s_env = (s_out / "verity-roots.env").read_bytes()
                s_b_ev = {
                    "fit_manifest": s_fit_b, "verity_roots_env_bytes": s_env,
                    "verified_root_hash": s_fit_b["dm_verity"]["root_hash"],
                    "verified_hash_offset": s_fit_b["dm_verity"]["verity_hash_offset_bytes"],
                    "verified_data_blocks": s_fit_b["dm_verity"]["data_blocks"],
                }
                s_a_ev = {
                    "fit_manifest": s_fit_a, "verity_roots_env_bytes": s_env,
                    "verified_root_hash": s_fit_a["dm_verity"]["root_hash"],
                    "verified_hash_offset": s_fit_a["dm_verity"]["verity_hash_offset_bytes"],
                    "verified_data_blocks": s_fit_a["dm_verity"]["data_blocks"],
                }

                # Control (no stale ACK) vs Stale-ACK attempt
                def _run_two_gen(attempt_stale: bool) -> BootRelease:
                    n = bytearray(s_nor)
                    trk = AckTracker()
                    rel1 = simulate_boot_release(
                        n, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=trk
                    )
                    self.assertEqual((rel1.boot_generation, rel1.slot_id, rel1.released_env["sequence"]), (1, 1, 11))
                    n[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = ab.pack_opem_record(
                        sequence=13, active_slot=0, tries_remaining=3, boot_ok=0, min_rollback_counter=2, last_good_slot=1
                    )
                    rel2 = simulate_boot_release(
                        n, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=trk
                    )
                    self.assertEqual((rel2.boot_generation, rel2.slot_id, rel2.released_env["sequence"], rel2.released_env["tries_remaining"]), (2, 0, 14, 2))
                    if attempt_stale:
                        nor_snap = bytes(n)
                        trk_snap = (
                            trk.boot_generation, trk.last_acked_generation, trk.last_mc0, trk.last_mc1,
                            trk.pending_journal_opem, trk.pending_mc0, trk.pending_mc1, trk.current_release,
                        )
                        with self.assertRaises(RuntimeError):
                            simulate_ack_boot_ok(
                                n, ab.DEFAULT_TEST_KEY, release=rel1, tracker=trk,
                                defer_to_next_gate=defer_mode, **s_b_ev,
                            )
                        self.assertEqual(bytes(n), nor_snap)
                        self.assertEqual(
                            (
                                trk.boot_generation, trk.last_acked_generation, trk.last_mc0, trk.last_mc1,
                                trk.pending_journal_opem, trk.pending_mc0, trk.pending_mc1, trk.current_release,
                            ),
                            trk_snap,
                        )
                    return simulate_boot_release(
                        n, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=trk
                    )

                ctrl_rel3 = _run_two_gen(False)
                stale_rel3 = _run_two_gen(True)
                self.assertEqual(
                    (stale_rel3.target, stale_rel3.slot_id, stale_rel3.released_env["sequence"],
                     stale_rel3.released_env["tries_remaining"], stale_rel3.rot_monotonic_floor, stale_rel3.rot_idb_monotonic_floor),
                    ("boot_nor_a", 0, 15, 1, 2, 2),
                )
                self.assertEqual(
                    (stale_rel3.target, stale_rel3.slot_id, stale_rel3.released_env, stale_rel3.rot_monotonic_floor, stale_rel3.rot_idb_monotonic_floor),
                    (ctrl_rel3.target, ctrl_rel3.slot_id, ctrl_rel3.released_env, ctrl_rel3.rot_monotonic_floor, ctrl_rel3.rot_idb_monotonic_floor),
                )

                # Valid current Gen 2 release (A@14 with valid A evidence) succeeds cleanly!
                n_cur = bytearray(s_nor)
                t_cur = AckTracker()
                _ = simulate_boot_release(n_cur, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=t_cur)
                n_cur[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = ab.pack_opem_record(
                    sequence=13, active_slot=0, tries_remaining=3, boot_ok=0, min_rollback_counter=2, last_good_slot=1
                )
                rel_cur = simulate_boot_release(n_cur, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=t_cur)
                ack_cur, mc0_cur, mc1_cur = simulate_ack_boot_ok(
                    n_cur, ab.DEFAULT_TEST_KEY, release=rel_cur, tracker=t_cur, defer_to_next_gate=defer_mode, **s_a_ev
                )
                self.assertEqual((ack_cur["active_slot"], ack_cur["boot_ok"], ack_cur["sequence"], mc0_cur, mc1_cur), (0, 1, 15, 2, 2))

            # Halt and explicit recovery both invalidate prior Gen 1 release!
            h_out = Path(tmp) / "invalidate_halt_rec"
            ab.build_ab_images(
                h_out, active_slot=1, slot_a_rollback_counter=2, slot_b_rollback_counter=5,
                idb_rollback_counter=2, min_rollback_counter=2, sequence=10, tries=3, boot_ok=0, last_good_slot=0,
            )
            h_nor = bytearray((h_out / "u24-nor.bin").read_bytes())
            h_fit_b = json.loads((h_out / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
            h_env = (h_out / "verity-roots.env").read_bytes()
            h_b_ev = {
                "fit_manifest": h_fit_b, "verity_roots_env_bytes": h_env,
                "verified_root_hash": h_fit_b["dm_verity"]["root_hash"],
                "verified_hash_offset": h_fit_b["dm_verity"]["verity_hash_offset_bytes"],
                "verified_data_blocks": h_fit_b["dm_verity"]["data_blocks"],
            }
            for allow_rec in (False, True):
                hn = bytearray(h_nor)
                ht = AckTracker()
                h_rel1 = simulate_boot_release(hn, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2, tracker=ht)
                hn[ab.PARTITION_MAP["boot_nor_a"][0] + ab.OPBN_HEADER_SIZE] ^= 0xFF
                hn[ab.PARTITION_MAP["boot_nor_b"][0] + ab.OPBN_HEADER_SIZE] ^= 0xFF
                h_rel2 = simulate_boot_release(
                    hn, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2, rot_idb_monotonic_floor=2,
                    allow_recovery=allow_rec, tracker=ht,
                )
                self.assertIsNone(ht.current_release)
                self.assertEqual(h_rel2.recovery_used, allow_rec)
                self.assertEqual(h_rel2.halted, not allow_rec)
                with self.assertRaises(RuntimeError):
                    simulate_ack_boot_ok(hn, ab.DEFAULT_TEST_KEY, release=h_rel1, tracker=ht, **h_b_ev)

            # Subsequent boot with MC0=5, MC1=2 still succeeds cleanly!
            t_post, s_post, d_post = simulate_boot_step(
                nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=mc0, rot_idb_monotonic_floor=mc1
            )
            self.assertEqual((t_post, s_post, d_post), ("boot_nor_b", 1, "active_verified"))

            # Attacker replays old OPEM with active_slot=0 and min_rollback_counter=2:
            # Slot A (rb=2) rejected by MC0=5 -> falls back to valid Slot B (rb=5), persists alt env_meta with active=1, boot_ok=0!
            replayed_opem = ab.pack_opem_record(
                sequence=99, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=2, last_good_slot=0
            )
            nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = replayed_opem
            nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = replayed_opem

            rel_fb = simulate_boot_release(
                nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=mc0, rot_idb_monotonic_floor=mc1, tracker=tracker_dup
            )
            self.assertEqual((rel_fb.target, rel_fb.slot_id, rel_fb.reason), ("boot_nor_b", 1, "fallback_from_rollback_rejected"))
            fb_src, fb_rec = ab.select_valid_env_meta(
                bytes(nor[ea_off : ea_off + ea_size]),
                bytes(nor[eb_off : eb_off + eb_size]),
            )
            self.assertEqual(fb_src, "env_meta_b")
            self.assertEqual(fb_rec["active_slot"], 1)
            self.assertEqual(fb_rec["boot_ok"], 0)
            self.assertEqual(fb_rec["sequence"], 100)
            # Alternate env_meta_a still holds sequence 99
            self.assertEqual(ab.unpack_opem_record(bytes(nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE]))["sequence"], 99)

            # Because fallback persisted active_slot=1, ACK now binds strictly to Slot B and succeeds!
            ack_fb, mc0_fb, mc1_fb = simulate_ack_boot_ok(
                nor, ab.DEFAULT_TEST_KEY, release=rel_fb, tracker=tracker_dup, **b_ev
            )
            self.assertEqual(ack_fb["active_slot"], 1)
            self.assertEqual(ack_fb["boot_ok"], 1)
            self.assertEqual((mc0_fb, mc1_fb), (5, 2))

    def test_env_meta_failover_and_both_bad_halts_by_default_recovery_explicit_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "failover"
            ab.build_ab_images(
                out,
                active_slot=1,
                sequence=7,
                tries=2,
                boot_ok=0,
                last_good_slot=0,
                corrupt_env_a=True,
            )
            nor = (out / "u24-nor.bin").read_bytes()
            ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
            eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
            ok_a, _, _ = ab.verify_opem_record(nor[ea_off : ea_off + ea_size])
            self.assertFalse(ok_a)
            chosen, rec = ab.select_valid_env_meta(
                nor[ea_off : ea_off + ea_size],
                nor[eb_off : eb_off + eb_size],
            )
            self.assertEqual(chosen, "env_meta_b")
            self.assertEqual(rec["sequence"], 7)

        # Higher valid sequence wins
        rec_low = ab.pack_opem_record(10, 0, 3, 1, 1, 0)
        rec_high = ab.pack_opem_record(11, 1, 3, 0, 2, 0)
        chosen2, rec2 = ab.select_valid_env_meta(rec_low, rec_high)
        self.assertEqual(chosen2, "env_meta_b")
        self.assertEqual(rec2["sequence"], 11)

        # Both normal slots tampered -> HALT SAFE by default (allow_recovery=False);
        # enters recovery ONLY when allow_recovery=True!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "recovery"
            ab.build_ab_images(out, active_slot=0, rollback_counter=3, tamper_slot_a=True, tamper_slot_b=True)
            nor = bytearray((out / "u24-nor.bin").read_bytes())

            t_def, s_def, d_def = simulate_boot_step(
                nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=3, rot_idb_monotonic_floor=3
            )
            self.assertEqual(t_def, "halt")
            self.assertEqual(s_def, -1)
            self.assertTrue(d_def.startswith("all_slots_failed:"), d_def)

            t_rec, s_rec, d_rec = simulate_boot_step(
                nor,
                ab.DEFAULT_TEST_KEY,
                rot_monotonic_floor=3,
                rot_idb_monotonic_floor=3,
                allow_recovery=True,
            )
            self.assertEqual((t_rec, s_rec, d_rec), ("recovery", -1, "recovery_verified"))

    def test_byte_for_byte_determinism_and_cli_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dir1 = Path(tmp) / "run1"
            dir2 = Path(tmp) / "run2"
            custom_key = "ab" * 32
            script = str(SCRIPT_DIR / "build_ab_images.py")
            for target in (dir1, dir2):
                proc = subprocess.run(
                    [
                        sys.executable,
                        script,
                        "--out-dir",
                        str(target),
                        "--active-slot",
                        "1",
                        "--rollback-counter",
                        "4",
                        "--idb-rollback-counter",
                        "2",
                        "--sequence",
                        "9",
                        "--tries",
                        "2",
                        "--boot-ok",
                        "0",
                        "--last-good-slot",
                        "0",
                        "--key-hex",
                        custom_key,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)

            files1 = sorted(p.name for p in dir1.iterdir())
            files2 = sorted(p.name for p in dir2.iterdir())
            self.assertEqual(files1, files2)
            self.assertIn("boot_a.fit-manifest.json", files1)
            self.assertIn("boot_b.fit-manifest.json", files1)
            self.assertIn("verity-roots.env", files1)
            for name in files1:
                self.assertEqual(
                    (dir1 / name).read_bytes(),
                    (dir2 / name).read_bytes(),
                    f"non-deterministic artifact: {name}",
                )

            nor = (dir1 / "u24-nor.bin").read_bytes()
            self.assertEqual(len(nor), 33_554_432)
            nv_off, nv_size = ab.PARTITION_MAP["tropic01_nv_reserved"]
            self.assertEqual(nor[nv_off : nv_off + nv_size], b"\xff" * nv_size)


class TestPmosPackageAndShellHooks(unittest.TestCase):
    def test_deviceinfo_and_apkbuild_security_policy(self) -> None:
        deviceinfo = (PMOS_DIR / "deviceinfo").read_text(encoding="utf-8")
        self.assertIn('deviceinfo_generate_extlinux_config="false"', deviceinfo)
        self.assertNotIn("dm-mod.create", deviceinfo)
        self.assertIn("CONFIG_FIT_SIGNATURE=y", deviceinfo)
        self.assertIn("CONFIG_LEGACY_IMAGE_FORMAT=n", deviceinfo)
        self.assertIn("/dev/i2c-2", deviceinfo)
        # N10: i2c_dev must be included in initfs modules
        self.assertRegex(deviceinfo, r'deviceinfo_modules_initfs="[^"]*\bi2c_dev\b[^"]*"')

        apkbuild = (PMOS_DIR / "APKBUILD").read_text(encoding="utf-8")
        dep_start = apkbuild.index('depends="')
        dep_end = apkbuild.index('"', dep_start + len('depends="'))
        depends_block = apkbuild[dep_start:dep_end].lower()
        self.assertNotIn("waydroid", depends_block)
        self.assertIn("/etc/openphone/verity-roots.env", apkbuild)
        self.assertIn("openphone-boot-ack", apkbuild)
        self.assertIn("/etc/runlevels/default/openphone-boot-ack", apkbuild)

        placeholder_env = (PMOS_DIR / "verity-roots.env").read_text(encoding="utf-8")
        self.assertIn("PRE-BUILD PLACEHOLDER", placeholder_env)
        for key in (
            "ROOT_HASH_A=",
            "ROOT_HASH_B=",
            "VERITY_SALT=",
            "VERITY_DATA_BLOCKS_A=",
            "VERITY_DATA_BLOCKS_B=",
            "VERITY_HASH_OFFSET_A=",
            "VERITY_HASH_OFFSET_B=",
        ):
            self.assertIn(key, placeholder_env)

    def _run_boot_ack(
        self,
        tmp: Path,
        *,
        verified_slot: int = 0,
        verified_root_hash: str = "a" * 64,
        verified_data_sectors: int = 512,
        verified_root_dev: str = "/dev/disk/by-partlabel/root_a",
        verified_hash_offset: int | None = None,
        create_verified_root_file: bool = True,
        verified_root_file_path: Path | None = None,
        mountinfo_line: str = "24 1 253:0 / / ro,relatime shared:1 - squashfs /dev/mapper/openphone-root ro\n",
        stat_output: str = "fd:0",
        dmsetup_status_output: str | None = "0 512 verity V",
        dmsetup_table_output: str | None = None,
        ec_status_output: str | None = None,
        i2c_ack_output: str | None = None,
        i2c_rc: int = 0,
        sysfs_bus: str | None = "i2c-2",
        sysfs_of_node_target: str = "../../../firmware/devicetree/base/i2c@feaa0000",
        extra_env: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        shim_dir = tmp / "bin"
        shim_dir.mkdir(exist_ok=True)
        log_file = tmp / "i2c.log"

        hoff = verified_data_sectors * 512 if verified_hash_offset is None else verified_hash_offset
        data_blocks = verified_data_sectors // 8
        if dmsetup_table_output is None and dmsetup_status_output is not None:
            dmsetup_table_output = (
                f"0 {verified_data_sectors} verity 1 {verified_root_dev} {verified_root_dev} "
                f"4096 4096 {data_blocks} {data_blocks + 1} sha256 {verified_root_hash} {'11' * 32} 1 panic_on_corruption"
            )
        if ec_status_output is None:
            ec_status_output = _make_ec_boot_status_resp(verified_slot)
        if i2c_ack_output is None:
            i2c_ack_output = f"0x00 0x{verified_slot:02x} 0x01 0x00 0x03"

        _make_exec_script(shim_dir / "stat", f"echo '{stat_output}'\n")
        if dmsetup_status_output is not None or dmsetup_table_output is not None:
            st_file = tmp / "dm_status.txt"
            tb_file = tmp / "dm_table.txt"
            st_file.write_text((dmsetup_status_output or "") + ("\n" if dmsetup_status_output else ""), encoding="utf-8")
            tb_file.write_text((dmsetup_table_output or "") + ("\n" if dmsetup_table_output else ""), encoding="utf-8")
            _make_exec_script(
                shim_dir / "dmsetup",
                f'if [ "$1" = "status" ]; then cat "{st_file}"; exit 0; fi\n'
                f'if [ "$1" = "table" ]; then cat "{tb_file}"; exit 0; fi\n'
                "exit 1\n",
            )
        _make_exec_script(
            shim_dir / "i2ctransfer",
            f'printf "%s\\n" "$*" >> "{log_file}"\n'
            'case " $* " in\n'
            f'  *" 0x04 "*) echo "{ec_status_output}" ;;\n'
            f'  *" 0x05 "*) echo "{i2c_ack_output}" ;;\n'
            '  *) exit 1 ;;\n'
            'esac\n'
            f"exit {i2c_rc}\n",
        )

        mountinfo = tmp / "mountinfo"
        mountinfo.write_text(mountinfo_line, encoding="utf-8")

        if verified_root_file_path is not None:
            vr_file = verified_root_file_path
        else:
            vr_file = tmp / "verified-root.env"
            if create_verified_root_file:
                vr_file.write_text(
                    f"VERIFIED_SLOT={verified_slot}\n"
                    f"VERIFIED_ROOT_HASH={verified_root_hash}\n"
                    f"VERIFIED_DATA_SECTORS={verified_data_sectors}\n"
                    f"VERIFIED_ROOT_DEV={verified_root_dev}\n"
                    f"VERIFIED_HASH_OFFSET={hoff}\n",
                    encoding="utf-8",
                )

        sysfs = tmp / "sysfs_i2c"
        sysfs.mkdir(exist_ok=True)
        if sysfs_bus is not None:
            bus_dir = sysfs / sysfs_bus
            bus_dir.mkdir(exist_ok=True)
            of_link = bus_dir / "of_node"
            if of_link.exists() or of_link.is_symlink():
                of_link.unlink()
            os.symlink(sysfs_of_node_target, of_link)

        env = {
            "PATH": f"{shim_dir}:/usr/bin:/bin",
            "OPENPHONE_MOUNTINFO": str(mountinfo),
            "OPENPHONE_VERITY_DEV": str(tmp / "fake_mapper"),
            "OPENPHONE_I2C_SYSFS_DIR": str(sysfs),
            "OPENPHONE_VERIFIED_ROOT_FILE": str(vr_file),
            "OPENPHONE_ALLOW_NONCHAR_I2C": "1",
        }
        if extra_env:
            env.update(extra_env)

        initd = PMOS_DIR / "openphone-boot-ack.initd"
        proc = subprocess.run(
            ["/bin/sh", "-c", '. "$1" && start', "_", str(initd)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc, log_file

    def _run_initfs_hook(
        self,
        tmp: Path,
        *,
        cmdline: str = "console=ttyS2,1500000n8",
        slot_marker: str | None = "0",
        roots_env_bytes: bytes | None = None,
        provide_tropic_dev: bool = True,
        provide_unseal_bin: bool = True,
        unseal_rc: int = 0,
        ec_boot_status_resp: str | None = None,
        sysfs_bus: str | None = None,
        sysfs_of_node_target: str = "../../../firmware/devicetree/base/i2c@feaa0000",
        extra_env: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path, Path, Path]:
        shim_dir = tmp / "bin"
        shim_dir.mkdir(exist_ok=True)
        verity_log = tmp / "verity.log"
        crypt_log = tmp / "crypt.log"
        verified_root_file = tmp / "run" / "verified-root.env"

        _make_exec_script(
            shim_dir / "veritysetup",
            f'printf "%s\\n" "$*" >> "{verity_log}"\nexit 0\n',
        )
        _make_exec_script(
            shim_dir / "cryptsetup",
            f'printf "%s\\n" "$*" >> "{crypt_log}"\n'
            'case " $* " in *" --key-file=- "*) cat >/dev/null || true ;; esac\n'
            "exit 0\n",
        )
        if ec_boot_status_resp is not None:
            _make_exec_script(
                shim_dir / "i2ctransfer",
                f"echo '{ec_boot_status_resp}'\nexit 0\n",
            )

        roots_file = tmp / "verity-roots.env"
        if roots_env_bytes is not None:
            roots_file.write_bytes(roots_env_bytes)
        else:
            hash_a = "a" * 64
            hash_b = "b" * 64
            roots_file.write_text(
                f"ROOT_HASH_A={hash_a}\n"
                f"ROOT_HASH_B={hash_b}\n"
                f"VERITY_SALT={'11' * 32}\n"
                f"VERITY_DATA_BLOCKS_A=64\n"
                f"VERITY_DATA_BLOCKS_B=64\n"
                f"VERITY_HASH_OFFSET_A={64 * 4096}\n"
                f"VERITY_HASH_OFFSET_B={64 * 4096}\n",
                encoding="utf-8",
            )

        slot_file = tmp / "fit-slot"
        if slot_marker is not None:
            slot_file.write_text(slot_marker + "\n", encoding="utf-8")

        cmdline_file = tmp / "cmdline"
        cmdline_file.write_text(cmdline + "\n", encoding="utf-8")

        tropic_dev = tmp / "tropic0"
        if provide_tropic_dev:
            tropic_dev.write_text("mock-tropic0\n", encoding="utf-8")

        unseal_bin = tmp / "openphone-tropic-unseal"
        if provide_unseal_bin:
            _make_exec_script(unseal_bin, f"echo 'derived-key-material'\nexit {unseal_rc}\n")

        sysfs = tmp / "sysfs_i2c"
        sysfs.mkdir(exist_ok=True)
        if sysfs_bus is not None:
            bus_dir = sysfs / sysfs_bus
            bus_dir.mkdir(exist_ok=True)
            of_link = bus_dir / "of_node"
            if of_link.exists() or of_link.is_symlink():
                of_link.unlink()
            os.symlink(sysfs_of_node_target, of_link)

        env = {
            "PATH": f"{shim_dir}:/usr/bin:/bin",
            "OPENPHONE_VERITY_ROOTS_FILE": str(roots_file),
            "OPENPHONE_VERIFIED_ROOT_FILE": str(verified_root_file),
            "OPENPHONE_PROC_CMDLINE": str(cmdline_file),
            "OPENPHONE_SLOT_FILE": str(slot_file),
            "OPENPHONE_TROPIC01_DEV": str(tropic_dev),
            "OPENPHONE_TROPIC_UNSEAL_BIN": str(unseal_bin),
            "OPENPHONE_BREAK_GLASS_FLAG_FILE": str(tmp / "no-break-glass"),
            "OPENPHONE_I2C_SYSFS_DIR": str(sysfs),
        }
        if ec_boot_status_resp is not None:
            env["OPENPHONE_ALLOW_NONCHAR_I2C"] = "1"
            if sysfs_bus is None:
                env["OPENPHONE_EC_I2C_BUS"] = "/dev/i2c-2"
        if extra_env:
            env.update(extra_env)

        hook = PMOS_DIR / "initfs-hook-verity-tropic.sh"
        proc = subprocess.run(
            ["/bin/sh", str(hook)],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        return proc, verity_log, crypt_log, verified_root_file

    def test_end_to_end_build_manifest_hook_and_boot_ack_both_slots(self) -> None:
        # B05 + B09: build_ab_images -> verify_fit_manifest -> initfs-hook -> verified-root.env -> boot-ack!
        for slot in (0, 1):
            with self.subTest(slot=slot), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                build_dir = tmp / "build"
                manifest = ab.build_ab_images(
                    build_dir,
                    active_slot=slot,
                    slot_a_rollback_counter=2,
                    slot_b_rollback_counter=3,
                    min_rollback_counter=2,
                    root_a_blocks=64,
                    root_b_blocks=129,
                )
                slot_key = "root_a" if slot == 0 else "root_b"
                fit_name = "boot_a.fit-manifest.json" if slot == 0 else "boot_b.fit-manifest.json"
                fit = json.loads((build_dir / fit_name).read_text(encoding="utf-8"))
                env_bytes = (build_dir / "verity-roots.env").read_bytes()
                expected_root = manifest["dm_verity"][slot_key]["root_hash"]
                expected_blocks = manifest["dm_verity"][slot_key]["data_blocks"]
                expected_hoff = manifest["dm_verity"][slot_key]["hash_offset_bytes"]
                expected_dev = f"/dev/disk/by-partlabel/{slot_key}"

                ok_fit, r_fit = ab.verify_fit_manifest(
                    fit,
                    expected_slot_id=slot,
                    min_rollback_counter=2,
                    expected_root_hash=expected_root,
                    expected_data_blocks=expected_blocks,
                    expected_hash_offset_bytes=expected_hoff,
                    verity_roots_env_bytes=env_bytes,
                )
                self.assertTrue(ok_fit, r_fit)

                # Run initfs hook with BOTH EC GET_BOOT_STATUS and FIT slot agreeing
                hook_dir = tmp / "hook"
                hook_dir.mkdir()
                proc_h, v_log, _, vr_file = self._run_initfs_hook(
                    hook_dir,
                    cmdline="console=ttyS2,1500000n8",
                    slot_marker=str(slot),
                    roots_env_bytes=env_bytes,
                    ec_boot_status_resp=_make_ec_boot_status_resp(slot),
                    sysfs_bus="i2c-2",
                )
                self.assertEqual(proc_h.returncode, 0, proc_h.stderr + proc_h.stdout)
                v_args = v_log.read_text(encoding="utf-8").strip()
                self.assertEqual(
                    v_args,
                    f"open --panic-on-corruption --hash-offset={expected_hoff} {expected_dev} openphone-root {expected_dev} {expected_root}",
                )
                self.assertTrue(vr_file.is_file())

                # Feed emitted verified-root.env directly into openphone-boot-ack.initd!
                ack_dir = tmp / "ack"
                ack_dir.mkdir()
                expected_sectors = expected_blocks * 8
                proc_a, i2c_log = self._run_boot_ack(
                    ack_dir,
                    verified_slot=slot,
                    verified_root_hash=expected_root,
                    verified_data_sectors=expected_sectors,
                    verified_root_dev=expected_dev,
                    verified_root_file_path=vr_file,
                    dmsetup_status_output=f"0 {expected_sectors} verity V",
                )
                self.assertEqual(proc_a.returncode, 0, proc_a.stderr + proc_a.stdout)
                lines = i2c_log.read_text(encoding="utf-8").strip().splitlines()
                self.assertEqual(
                    lines,
                    [
                        "-y 2 w1@0x38 0x04 r49@0x38",
                        "-y 2 w1@0x38 0x05 r5@0x38",
                    ],
                )

    def test_boot_ack_shell_unit_cases_and_b05_negatives(self) -> None:
        # 1. Valid pass: sysfs resolves i2c-2 (i2c@feaa0000), GET_BOOT_STATUS (0x04) BEFORE ACK_BOOT_OK (0x05)
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td))
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(
                log_file.read_text(encoding="utf-8").strip().splitlines(),
                ["-y 2 w1@0x38 0x04 r49@0x38", "-y 2 w1@0x38 0x05 r5@0x38"],
            )

        # 2. Dynamically discovered bus i2c-4 via openphone,bus-id=ap_ec_i2c + Slot B ACK
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sysfs = tmp / "sysfs_i2c"
            node_dir = sysfs / "i2c-4" / "of_node"
            node_dir.mkdir(parents=True)
            (node_dir / "openphone,bus-id").write_bytes(b"ap_ec_i2c\x00")
            proc, log_file = self._run_boot_ack(
                tmp,
                verified_slot=1,
                verified_root_hash="b" * 64,
                verified_root_dev="/dev/disk/by-partlabel/root_b",
                sysfs_bus=None,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(
                log_file.read_text(encoding="utf-8").strip().splitlines(),
                ["-y 4 w1@0x38 0x04 r49@0x38", "-y 4 w1@0x38 0x05 r5@0x38"],
            )

        # 3. Default fallback ONLY when NO OF nodes exist in sysfs -> /dev/i2c-2
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), sysfs_bus=None)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(
                log_file.read_text(encoding="utf-8").strip().splitlines(),
                ["-y 2 w1@0x38 0x04 r49@0x38", "-y 2 w1@0x38 0x05 r5@0x38"],
            )

        # 4. Contradictory OF I2C adapter discovery (OF node exists but does NOT match ap_ec_i2c / feaa0000) -> FAIL CLOSED!
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(
                Path(td),
                sysfs_bus="i2c-1",
                sysfs_of_node_target="../../../firmware/devicetree/base/i2c@fea90000",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists(), "must never talk to I2C on contradictory OF discovery")

        # 5. Missing verified-root.env -> FAIL CLOSED!
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), create_verified_root_file=False)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        # 6. Mixed dmsetup status (0 4096 verity V + 4096 4096 linear) -> REJECTED (never issues 0x05!)
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(
                Path(td),
                verified_data_sectors=4096,
                dmsetup_status_output="0 4096 verity V\n4096 4096 linear",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists(), "mixed dmsetup status must NEVER issue 0x05")

        # 7. Truncated dmsetup status (extent smaller than VERIFIED_DATA_SECTORS) -> REJECTED!
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(
                Path(td),
                verified_data_sectors=512,
                dmsetup_status_output="0 256 verity V",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        # 8. dmsetup table root hash mismatch -> REJECTED!
        with tempfile.TemporaryDirectory() as td:
            bad_table = (
                f"0 512 verity 1 /dev/disk/by-partlabel/root_a /dev/disk/by-partlabel/root_a "
                f"4096 4096 64 65 sha256 {'f' * 64} {'11' * 32}"
            )
            proc, log_file = self._run_boot_ack(Path(td), dmsetup_table_output=bad_table)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists(), "dmsetup table root mismatch must NEVER issue 0x05")

        # 9. Wrong EC slot in GET_BOOT_STATUS before 0x05 -> REJECTED (issues ONLY 0x04, NEVER 0x05!)
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(
                Path(td),
                verified_slot=0,
                ec_status_output=_make_ec_boot_status_resp(1),
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(
                log_file.read_text(encoding="utf-8").strip().splitlines(),
                ["-y 2 w1@0x38 0x04 r49@0x38"],
                "wrong EC slot in GET_BOOT_STATUS must NEVER issue mutating 0x05",
            )

        # 10. Wrong EC slot in 0x05 reply -> REJECTED!
        with tempfile.TemporaryDirectory() as td:
            proc, _ = self._run_boot_ack(
                Path(td),
                verified_slot=0,
                ec_status_output=_make_ec_boot_status_resp(0),
                i2c_ack_output="0x00 0x01 0x01 0x00 0x03",
            )
            self.assertNotEqual(proc.returncode, 0)

        # 11. Mismatched '/' device major:minor, rw mount, missing dmsetup, corrupt/linear status, EC error responses
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), stat_output="fd:1")
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(
                Path(td),
                mountinfo_line="24 1 253:0 / / rw,relatime shared:1 - ext4 /dev/mapper/openphone-root rw\n",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), dmsetup_status_output=None, dmsetup_table_output=None)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        for bad_status in ("0 512 verity C", "0 512 verity V C", "0 512 linear 8:1 0", ""):
            with tempfile.TemporaryDirectory() as td:
                proc, log_file = self._run_boot_ack(Path(td), dmsetup_status_output=bad_status)
                self.assertNotEqual(proc.returncode, 0, f"should reject dmsetup status {bad_status!r}")
                self.assertFalse(log_file.exists())

        for bad_ack in (
            "0xfc 0x00 0x00 0x01 0x03",  # EC_ERR_BAD_STATE
            "0x00 0x00 0x01 0x01 0x03",  # watchdog_armed != 0
            "0x00 0x00 0x00 0x00 0x03",  # boot_ok == 0
        ):
            with tempfile.TemporaryDirectory() as td:
                proc, _ = self._run_boot_ack(Path(td), i2c_ack_output=bad_ack)
                self.assertNotEqual(proc.returncode, 0)

        # 12. B05 Cycle-3: unresolved backing device numeric pair (179:99), wrong alias, valid alias,
        # malformed VERIFIED_ROOT_MAJMIN, and exact hash_start (64/65/67)!
        with tempfile.TemporaryDirectory() as td:
            # Unresolved stat + numeric pair 179:99 -> REJECTED (never issues 0x05)
            t_num = f"0 512 verity 1 179:99 179:99 4096 4096 64 65 sha256 {'a' * 64} {'11' * 32}"
            proc, log_file = self._run_boot_ack(Path(td), dmsetup_table_output=t_num)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            vr_file = tmp / "verified-root.env"
            vr_file.write_text(
                f"VERIFIED_SLOT=0\nVERIFIED_ROOT_HASH={'a' * 64}\nVERIFIED_DATA_SECTORS=512\n"
                f"VERIFIED_ROOT_DEV=/dev/disk/by-partlabel/root_a\nVERIFIED_HASH_OFFSET={64 * 4096}\n"
                "VERIFIED_ROOT_MAJMIN=179:2\n",
                encoding="utf-8",
            )
            # Wrong pair 179:99 vs trusted 179:2 -> REJECTED
            t_wrong = f"0 512 verity 1 179:99 179:99 4096 4096 64 65 sha256 {'a' * 64} {'11' * 32}"
            proc, log_file = self._run_boot_ack(tmp, verified_root_file_path=vr_file, dmsetup_table_output=t_wrong)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

            # Matching alias 179:2 == trusted 179:2 -> ACCEPTED (issues 0x04 then 0x05)
            t_ok = f"0 512 verity 1 179:2 179:2 4096 4096 64 65 sha256 {'a' * 64} {'11' * 32}"
            proc_ok, log_ok = self._run_boot_ack(tmp, verified_root_file_path=vr_file, dmsetup_table_output=t_ok)
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr + proc_ok.stdout)
            self.assertEqual(
                log_ok.read_text(encoding="utf-8").strip().splitlines(),
                ["-y 2 w1@0x38 0x04 r49@0x38", "-y 2 w1@0x38 0x05 r5@0x38"],
            )

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            vr_bad = tmp / "verified-root-bad.env"
            vr_bad.write_text(
                f"VERIFIED_SLOT=0\nVERIFIED_ROOT_HASH={'a' * 64}\nVERIFIED_DATA_SECTORS=512\n"
                f"VERIFIED_ROOT_DEV=/dev/disk/by-partlabel/root_a\nVERIFIED_HASH_OFFSET={64 * 4096}\n"
                "VERIFIED_ROOT_MAJMIN=abc\n",
                encoding="utf-8",
            )
            proc, log_file = self._run_boot_ack(tmp, verified_root_file_path=vr_bad)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists())

        for hash_start, expect_ok in ((64, False), (65, True), (67, False)):
            with tempfile.TemporaryDirectory() as td:
                tbl = (
                    f"0 512 verity 1 /dev/disk/by-partlabel/root_a /dev/disk/by-partlabel/root_a "
                    f"4096 4096 64 {hash_start} sha256 {'a' * 64} {'11' * 32}"
                )
                proc, log_file = self._run_boot_ack(Path(td), dmsetup_table_output=tbl)
                if expect_ok:
                    self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                    self.assertTrue(log_file.exists())
                else:
                    self.assertNotEqual(proc.returncode, 0, f"hash_start={hash_start} must fail")
                    self.assertFalse(log_file.exists(), f"hash_start={hash_start} must never issue 0x05")

    def test_initfs_hook_shell_unit_cases_and_b05_b06_b09_negatives(self) -> None:
        # 1. Happy path (Slot B via EC GET_BOOT_STATUS + agreeing FIT marker) + appended hash-offset + TROPIC01 unseal
        with tempfile.TemporaryDirectory() as td:
            proc, v_log, c_log, vr_file = self._run_initfs_hook(
                Path(td),
                cmdline="console=ttyS2,1500000n8 openphone.userdata_dev=/dev/mmcblk0p5",
                slot_marker="1",
                ec_boot_status_resp=_make_ec_boot_status_resp(1),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            v_args = v_log.read_text(encoding="utf-8").strip()
            self.assertEqual(
                v_args,
                f"open --panic-on-corruption --hash-offset={64 * 4096} /dev/disk/by-partlabel/root_b openphone-root /dev/disk/by-partlabel/root_b {'b' * 64}",
            )
            c_args = c_log.read_text(encoding="utf-8").strip()
            self.assertIn("--key-file=-", c_args)
            vr_kv = ab.parse_verity_roots_env(vr_file.read_bytes())
            self.assertEqual(vr_kv["VERIFIED_SLOT"], "1")
            self.assertEqual(vr_kv["VERIFIED_ROOT_HASH"], "b" * 64)
            self.assertEqual(vr_kv["VERIFIED_DATA_SECTORS"], "512")
            self.assertEqual(vr_kv["VERIFIED_ROOT_DEV"], "/dev/disk/by-partlabel/root_b")
            self.assertEqual(vr_kv["VERIFIED_HASH_OFFSET"], str(64 * 4096))

        # 2. EC GET_BOOT_STATUS vs FIT slot marker disagreement -> FAIL CLOSED!
        with tempfile.TemporaryDirectory() as td:
            proc, v_log, _, _ = self._run_initfs_hook(
                Path(td),
                slot_marker="0",
                ec_boot_status_resp=_make_ec_boot_status_resp(1),
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(v_log.exists(), "must fail closed on EC vs FIT slot disagreement")

        # 3. Contradictory OF I2C adapter discovery in initfs hook -> FAIL CLOSED!
        with tempfile.TemporaryDirectory() as td:
            proc, v_log, _, _ = self._run_initfs_hook(
                Path(td),
                slot_marker="0",
                sysfs_bus="i2c-1",
                sysfs_of_node_target="../../../firmware/devicetree/base/i2c@fea90000",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(v_log.exists(), "must fail closed on contradictory OF I2C discovery")

        # 4. Missing / non-numeric / unaligned VERITY_HASH_OFFSET rejected!
        for bad_hoff in ("", "abc", "4097", "0", str(65 * 4096)):
            with tempfile.TemporaryDirectory() as td:
                bad_env = (
                    f"ROOT_HASH_A={'a' * 64}\n"
                    f"ROOT_HASH_B={'b' * 64}\n"
                    f"VERITY_SALT={'11' * 32}\n"
                    f"VERITY_DATA_BLOCKS_A=64\n"
                    f"VERITY_DATA_BLOCKS_B=64\n"
                    f"VERITY_HASH_OFFSET_A={bad_hoff}\n"
                    f"VERITY_HASH_OFFSET_B={64 * 4096}\n"
                ).encode("utf-8")
                proc, v_log, _, _ = self._run_initfs_hook(Path(td), slot_marker="0", roots_env_bytes=bad_env)
                self.assertNotEqual(proc.returncode, 0, f"should reject VERITY_HASH_OFFSET_A={bad_hoff!r}")
                self.assertFalse(v_log.exists())

        # 5. Forged /proc/cmdline openphone.verity_root_hash MUST be rejected!
        with tempfile.TemporaryDirectory() as td:
            proc, v_log, _, _ = self._run_initfs_hook(
                Path(td),
                cmdline=f"console=ttyS2,1500000n8 openphone.verity_root_hash={'f' * 64}",
                slot_marker="0",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(v_log.exists())

        # 6. Missing / failing openphone-tropic-unseal MUST fail closed!
        with tempfile.TemporaryDirectory() as td:
            proc, _, c_log, _ = self._run_initfs_hook(
                Path(td),
                cmdline="openphone.userdata_dev=/dev/mmcblk0p5",
                provide_unseal_bin=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(c_log.exists())

        with tempfile.TemporaryDirectory() as td:
            proc, _, _, _ = self._run_initfs_hook(
                Path(td),
                cmdline="openphone.userdata_dev=/dev/mmcblk0p5",
                unseal_rc=1,
            )
            self.assertNotEqual(proc.returncode, 0)

        # 7. Explicit break-glass opt-in labels 24-word recovery passphrase
        with tempfile.TemporaryDirectory() as td:
            proc, _, c_log, _ = self._run_initfs_hook(
                Path(td),
                cmdline="openphone.userdata_dev=/dev/mmcblk0p5",
                provide_tropic_dev=False,
                provide_unseal_bin=False,
                extra_env={"OPENPHONE_BREAK_GLASS": "1"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn("24-word break-glass recovery passphrase (NOT your daily PIN)", proc.stdout)
            self.assertTrue(c_log.exists())

        # 8. OPENPHONE_HOOK_SOURCE_ONLY=1 sources cleanly without running main
        proc_src = subprocess.run(
            ["/bin/sh", "-c", 'OPENPHONE_HOOK_SOURCE_ONLY=1; . "$1"; type setup_dm_verity_root >/dev/null', "_", str(PMOS_DIR / "initfs-hook-verity-tropic.sh")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_src.returncode, 0, proc_src.stderr)


class TestRevBW25Q256JWEIMWriteProtectAndUpdaterMode(unittest.TestCase):
    """Critic R3-5 / Opus R4-1 / Codex R4-5 / D13 closure: enforce length-aware general
    W25Q256JWEIM protection checks across EVERY modeled erase/program, boot-entry relock on
    interrupted unlock windows, centralized SR readback (incl. allow_recovery=True), single
    backing store (zero raw bytearray fallback), MC1 recovery floor separation, 0x0A PB0=0
    pre-reset ordering, AND 240 s EC-attested recovery Updater Mode.
    """

    BP_LOCK_END = W25Q256JWEIMFlashModel.BP_LOCK_END
    # Winbond W25Q256JW Rev J p.85 tPP max = 5 ms:
    # 3.5 MiB slot = 56*2.0 s + 14,336*0.005 s = 183.68 s; 256 KiB env_meta = 4*2.0 + 1,024*0.005 = 13.12 s;
    # total = 196.80 s < 240 s WDT (43.20 s overhead for transfer, polling, and verification).
    UPDATER_WDT_S = 240

    def _make_signed_region(self, slot_id: int, rollback_counter: int, payload: bytes, *, flags: int, key: bytes) -> bytes:
        return ab.pack_opbn_header(slot_id, rollback_counter, payload, flags=flags, key=key) + payload

    def _build_base_flash(self, key: bytes) -> tuple[W25Q256JWEIMFlashModel, bytes, bytes, bytes]:
        nor = bytearray(33_554_432)
        idb_raw = self._make_signed_region(0, 1, ab.make_deterministic_idb_payload(), flags=ab.FLAG_IDB, key=key)
        slot_a_raw = self._make_signed_region(0, 1, b"slot-a-v1" * 16, flags=ab.FLAG_NORMAL, key=key)
        rec_raw = self._make_signed_region(0, 1, b"recovery-updater-v1" * 16, flags=ab.FLAG_RECOVERY, key=key)
        env_init = ab.pack_opem_record(sequence=5, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0)
        for name, blob in (("boot_idb", idb_raw), ("boot_nor_a", slot_a_raw), ("recovery", rec_raw), ("env_meta_a", env_init)):
            off, _ = ab.PARTITION_MAP[name]
            nor[off : off + len(blob)] = blob
        return W25Q256JWEIMFlashModel(nor, u43_owner="ec_a"), idb_raw, slot_a_raw, rec_raw

    def test_general_bp_tb_cmp_wps_protection_decoding(self) -> None:
        """Opus R4 P3: is_range_protected() decodes general Winbond Rev J §7.1.10-7.1.11 states honestly."""
        key = b"openphone-r5-bp-decode-test-k-v1"
        flash, _, _, _ = self._build_base_flash(key)
        flash.pc2_wp_n_high = True

        # Canonical: WPS=0, CMP=1, TB=0, BP=0100b -> [0, 0x01F80000) protected, [0x01F80000, 0x02000000) open
        self.assertTrue(flash.is_range_protected(0, 16))
        self.assertTrue(flash.is_range_protected(0x01F7FFF0, 32))
        self.assertFalse(flash.is_range_protected(0x01F80000, 32))

        # CMP=1, BP=0 -> ALL 32 MiB protected (including 0x01F80000!)
        flash.write_status_register(1, bp=0)
        self.assertTrue(flash.is_range_protected(0, 16))
        self.assertTrue(flash.is_range_protected(0x01F80000, 32))

        # CMP=0, BP=0 -> NONE protected
        flash.write_status_register(2, cmp=0)
        self.assertFalse(flash.is_range_protected(0, 16))
        self.assertFalse(flash.is_range_protected(0x01F80000, 32))

        # CMP=0, TB=0, BP=4 -> Upper 512 KiB [0x01F80000, 0x02000000) protected, lower open
        flash.write_status_register(1, tb=0, bp=0b0100)
        self.assertFalse(flash.is_range_protected(0, 0x01F80000))
        self.assertTrue(flash.is_range_protected(0x01F80000, 64))
        self.assertTrue(flash.is_range_protected(0x01F7FFF0, 32))

        # CMP=0, TB=1, BP=1 -> Lower 64 KiB [0, 0x10000) protected, rest open
        flash.write_status_register(1, tb=1, bp=0b0001)
        self.assertTrue(flash.is_range_protected(0, 64))
        self.assertTrue(flash.is_range_protected(0xFFF0, 32))
        self.assertFalse(flash.is_range_protected(0x10000, 64))

        # CMP=1, TB=1, BP=4 -> Upper [0x80000, 0x02000000) protected, lower 512 KiB open
        flash.write_status_register(2, cmp=1)
        flash.write_status_register(1, tb=1, bp=0b0100)
        self.assertFalse(flash.is_range_protected(0, 0x80000))
        self.assertTrue(flash.is_range_protected(0x80000, 64))

        # CMP=0, BP=10 -> ALL protected; CMP=1, BP=10 -> NONE protected
        flash.write_status_register(2, cmp=0)
        flash.write_status_register(1, bp=10)
        self.assertTrue(flash.is_range_protected(0, 16))
        flash.write_status_register(2, cmp=1)
        self.assertFalse(flash.is_range_protected(0, 16))

        # WPS=1 -> conservative individual-lock protected by default
        flash.write_status_register(3, wps=1)
        self.assertTrue(flash.is_range_protected(0, 16))
        self.assertTrue(flash.is_range_protected(0x01F80000, 64))

    def test_codex_r4_5_repros_and_opus_r4_1_boot_entry_relock(self) -> None:
        """Replays exact Codex R4-5 repros (raw flash.nor call + allow_recovery SR mismatch)
        AND Opus R4-1 confirmed-A power-loss unlock repro + step-by-step interruption matrix.
        """
        key = b"openphone-r5-repro-test-key-00v1"

        # 1. Codex R4-5 Repro #1: Calling simulate_boot_release(flash.nor, ...) WITHOUT flash=flash
        #    MUST STILL route through flash.ec_nor_write_env_meta() with zero raw bytearray bypass!
        flash1, _, _, _ = self._build_base_flash(key)
        slot_b = self._make_signed_region(1, 2, b"slot-b-v2-pending" * 16, flags=ab.FLAG_NORMAL, key=key)
        sb_off, _ = ab.PARTITION_MAP["boot_nor_b"]
        # Fixture construction populates slot_b
        flash1.nor[sb_off : sb_off + len(slot_b)] = slot_b
        pending_b_rec = ab.pack_opem_record(sequence=6, active_slot=1, tries_remaining=3, boot_ok=0, min_rollback_counter=1, last_good_slot=0)
        flash1.ec_nor_write_env_meta("env_meta_b", pending_b_rec)
        maint_before = flash1.maintenance_writes
        checks_before = flash1.sr_readback_checks
        rel_old_sig = simulate_boot_release(
            flash1.nor, key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1
        )
        self.assertFalse(rel_old_sig.halted)
        self.assertEqual((rel_old_sig.reason, rel_old_sig.slot_id, rel_old_sig.released_env["sequence"]), ("active_verified", 1, 7))
        self.assertEqual(flash1.maintenance_writes, maint_before + 1, "original call signature bypassed ec_nor_write_env_meta!")
        self.assertGreaterEqual(flash1.sr_readback_checks, checks_before + 2, "original call signature skipped SR readback checks!")
        self.assertTrue(flash1.verify_sr_locked_readback())

        # 1b. Immediate ACK (defer_to_next_gate=False) also routes through ec_nor_write_env_meta()
        #     and refuses if U43 is still on AP B-side (PB3=1) before 0x09 RELEASE_NOR_TO_EC!
        with tempfile.TemporaryDirectory() as tmp_ack:
            out_ack = Path(tmp_ack) / "imm_ack"
            ab.build_ab_images(out_ack, active_slot=1, sequence=5, tries=3, boot_ok=0, last_good_slot=0)
            nor_ack = bytearray((out_ack / "u24-nor.bin").read_bytes())
            flash_ack = W25Q256JWEIMFlashModel(nor_ack, u43_owner="ec_a")
            t_ack = AckTracker()
            rel_ack = simulate_boot_release(
                flash_ack.nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, tracker=t_ack
            )
            self.assertFalse(rel_ack.halted)
            fit_b = json.loads((out_ack / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
            dm_b = fit_b["dm_verity"]
            roots_env = (out_ack / "verity-roots.env").read_bytes()
            # Unreclaimed U43 (ap_b) MUST raise PermissionError on immediate ACK!
            flash_ack.u43_owner = "ap_b"
            with self.assertRaises(PermissionError):
                simulate_ack_boot_ok(
                    flash_ack.nor,
                    ab.DEFAULT_TEST_KEY,
                    release=rel_ack,
                    fit_manifest=fit_b,
                    verity_roots_env_bytes=roots_env,
                    verified_root_hash=dm_b["root_hash"],
                    verified_hash_offset=dm_b["verity_hash_offset_bytes"],
                    verified_data_blocks=dm_b["data_blocks"],
                    tracker=t_ack,
                    defer_to_next_gate=False,
                )
            # Reclaimed U43 (0x09 RELEASE_NOR_TO_EC -> ec_a) commits cleanly via ec_nor_write_env_meta()!
            flash_ack.u43_owner = "ec_a"
            m_pre = flash_ack.maintenance_writes
            ack_rec, _, _ = simulate_ack_boot_ok(
                flash_ack.nor,
                ab.DEFAULT_TEST_KEY,
                release=rel_ack,
                fit_manifest=fit_b,
                verity_roots_env_bytes=roots_env,
                verified_root_hash=dm_b["root_hash"],
                verified_hash_offset=dm_b["verity_hash_offset_bytes"],
                verified_data_blocks=dm_b["data_blocks"],
                tracker=t_ack,
                defer_to_next_gate=False,
            )
            self.assertEqual(ack_rec["boot_ok"], 1)
            self.assertEqual(flash_ack.maintenance_writes, m_pre + 1)
            self.assertTrue(flash_ack.verify_sr_locked_readback())

        # 2. Codex R4-5 Repro #2: allow_recovery=True with inject_sr_readback_mismatch=True MUST HALT!
        flash2, _, _, _ = self._build_base_flash(key)
        sa_off, _ = ab.PARTITION_MAP["boot_nor_a"]
        flash2.nor[sa_off + 64] ^= 0xFF  # invalidate A, B is empty
        flash2.inject_sr_readback_mismatch = True
        checks_pre_rec = flash2.sr_readback_checks
        rel_rec_fail = simulate_boot_release(
            flash2.nor,
            key,
            rot_monotonic_floor=1,
            rot_idb_monotonic_floor=1,
            allow_recovery=True,
            flash=flash2,
        )
        self.assertTrue(rel_rec_fail.halted, "allow_recovery=True bypassed mandatory SR readback check!")
        self.assertEqual(rel_rec_fail.reason, "sr_relock_readback_failed")
        self.assertGreater(flash2.sr_readback_checks, checks_pre_rec)
        # Clearing mismatch allows recovery boot cleanly through the centralized SR guard
        flash2.inject_sr_readback_mismatch = False
        rel_rec_ok = simulate_boot_release(
            flash2.nor,
            key,
            rot_monotonic_floor=1,
            rot_idb_monotonic_floor=1,
            allow_recovery=True,
            flash=flash2,
        )
        self.assertFalse(rel_rec_ok.halted)
        self.assertEqual((rel_rec_ok.target, rel_rec_ok.reason, rel_rec_ok.recovery_used), ("recovery", "recovery_verified", True))

        # 3. Opus R4-1 Repro: Confirmed Slot A (boot_ok=1) + power loss in unlock window (BP=0, CMP=0, PC2=LOW)
        #    MUST self-heal via boot-entry relock and boot Slot A cleanly!
        flash3, _, _, _ = self._build_base_flash(key)
        flash3.pc2_wp_n_high = True
        self.assertTrue(flash3.write_status_register(1, bp=0))
        self.assertTrue(flash3.write_status_register(2, cmp=0))
        flash3.pc2_wp_n_high = False  # Power lost; external 10 kOhm PD drops PC2 LOW while flash is unlocked
        self.assertEqual((flash3.bp, flash3.cmp), (0, 0))
        rel_healed = simulate_boot_release(
            flash3.nor, key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, flash=flash3
        )
        self.assertFalse(rel_healed.halted, "Opus R4-1 regression: confirmed A permanently halted after unlock power loss!")
        self.assertEqual((rel_healed.reason, rel_healed.slot_id), ("active_verified", 0))
        self.assertEqual((flash3.bp, flash3.cmp, flash3.pc2_wp_n_high), (0b0100, 1, False))
        self.assertEqual(flash3.boot_entry_relocks, 1)
        self.assertTrue(flash3.t_shwl_waited_before_pc2_low)

        # Persistent readback mismatch STILL halts even with boot-entry relock enabled
        flash3.inject_sr_readback_mismatch = True
        rel_still_halt = simulate_boot_release(
            flash3.nor, key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, flash=flash3
        )
        self.assertTrue(rel_still_halt.halted)
        self.assertEqual(rel_still_halt.reason, "sr_relock_readback_failed")

        # 4. Interrupt AFTER EVERY STEP of ec_nor_write_env_meta() across confirmed A, pending B,
        #    and just-flushed ACK -> next boot self-heals & releases verified slot!
        steps = (
            "pc2_high",
            "unlock_bp_cmp",
            "erase",
            "partial_program",
            "program_before_relock",
            "partial_sr_restore",
        )
        for scenario in ("confirmed_a", "pending_b", "just_flushed_ack"):
            for step in steps:
                with self.subTest(scenario=scenario, interrupt_after=step):
                    fl, _, _, _ = self._build_base_flash(key)
                    if scenario == "confirmed_a":
                        new_rec = ab.pack_opem_record(6, 0, 3, 1, 1, 0)
                        target_env = "env_meta_b"
                        exp_slot = 0
                    elif scenario == "pending_b":
                        fl.nor[sb_off : sb_off + len(slot_b)] = slot_b
                        pb = ab.pack_opem_record(6, 1, 3, 0, 1, 0)
                        fl.ec_nor_write_env_meta("env_meta_b", pb)
                        new_rec = ab.pack_opem_record(7, 1, 2, 0, 1, 0)
                        target_env = "env_meta_a"
                        exp_slot = 1
                    else:  # just_flushed_ack
                        fl.nor[sb_off : sb_off + len(slot_b)] = slot_b
                        pb = ab.pack_opem_record(6, 1, 3, 0, 1, 0)
                        fl.ec_nor_write_env_meta("env_meta_b", pb)
                        new_rec = ab.pack_opem_record(7, 1, 3, 1, 2, 1)
                        target_env = "env_meta_a"
                        exp_slot = 1
                    with self.assertRaises(RuntimeError):
                        fl.ec_nor_write_env_meta(target_env, new_rec, interrupt_after_step=step)
                    rel_next = simulate_boot_release(
                        fl.nor, key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, flash=fl
                    )
                    self.assertFalse(rel_next.halted, f"failed to self-heal {scenario}/{step}: {rel_next}")
                    self.assertEqual(rel_next.slot_id, exp_slot)
                    self.assertTrue(fl.verify_sr_locked_readback())
                    self.assertEqual((fl.bp, fl.cmp, fl.pc2_wp_n_high), (0b0100, 1, False))

    def test_direct_writes_and_straddling_writes_fail_with_permission_error_while_locked(self) -> None:
        key = b"openphone-r4-updater-test-key-v1"
        flash, _, _, _ = self._build_base_flash(key)
        self.assertFalse(flash.pc2_wp_n_high)
        self.assertTrue(flash.sr_locked())
        self.assertTrue(flash.verify_sr_locked_readback())

        # 1. Direct write to protected env_meta while PC2=LOW + BP active MUST fail with PermissionError!
        ea_off, _ = ab.PARTITION_MAP["env_meta_a"]
        eb_off, _ = ab.PARTITION_MAP["env_meta_b"]
        for actor, owner in (("ec", "ec_a"), ("ap", "ap_b")):
            flash.u43_owner = owner
            with self.assertRaises(PermissionError):
                flash.write_region_strict(eb_off, b"\x55" * 64, actor=actor)

        # 2. Straddling write across 0x01F80000 boundary (0x01F7FFF0..0x01F80010) MUST be caught!
        flash.u43_owner = "ap_b"
        self.assertTrue(flash.is_range_protected(self.BP_LOCK_END - 16, 32))
        self.assertTrue(flash.is_range_protected(self.BP_LOCK_END - 1, 1))
        self.assertFalse(flash.is_range_protected(self.BP_LOCK_END, 32))
        with self.assertRaises(PermissionError):
            flash.write_region_strict(self.BP_LOCK_END - 16, b"\xaa" * 32, actor="ap")
        self.assertFalse(flash.write_region(self.BP_LOCK_END - 16, b"\xaa" * 32, actor="ap"))

        # 3. Every protected partition in 0x00000000..0x01F7FFFF fails closed at runtime
        for part in ("boot_idb", "boot_nor_a", "boot_nor_b", "recovery", "env_meta_a", "env_meta_b"):
            off, _ = ab.PARTITION_MAP[part]
            before = bytes(flash.nor[off : off + 64])
            self.assertFalse(flash.write_region(off, b"\xff" * 64, actor="ap"))
            self.assertEqual(bytes(flash.nor[off : off + 64]), before)

        # 4. SR-1/2/3 writes while PC2=LOW fail closed
        self.assertFalse(flash.write_status_register(1, bp=0))
        self.assertFalse(flash.write_status_register(2, cmp=0, qe=1))
        self.assertFalse(flash.write_status_register(3, wps=1, adp=1))
        self.assertEqual((flash.bp, flash.cmp, flash.qe, flash.wps, flash.adp), (0b0100, 1, 0, 0, 0))

        # 5. Runtime U43 reclaim (0x09 RELEASE_NOR_TO_EC -> PB3=0 "ec_a") denies AP access even to tropic01_nv_reserved!
        nv_off, _ = ab.PARTITION_MAP["tropic01_nv_reserved"]
        self.assertEqual(nv_off, self.BP_LOCK_END)
        self.assertTrue(flash.write_region(nv_off, b"NVLOG01", actor="ap"))
        flash.u43_owner = "ec_a"  # 0x09 RELEASE_NOR_TO_EC reclaimed U43 before switch_root
        self.assertFalse(flash.write_region(nv_off, b"EVIL_AP", actor="ap"))
        with self.assertRaises(PermissionError):
            flash.write_region_strict(nv_off, b"EVIL_AP", actor="ap")

        # 6. ec_nor_write_env_meta refuses when U43 is on AP B-side (PB3=1)
        flash.u43_owner = "ap_b"
        rec_raw = ab.pack_opem_record(6, 0, 3, 1, 1, 0)
        with self.assertRaises(PermissionError):
            flash.ec_nor_write_env_meta("env_meta_b", rec_raw)

    def test_trusted_ec_maintenance_window_pending_3_attempts_fallback_deferred_ack_and_updater_mode(self) -> None:
        key = b"openphone-r4-updater-test-key-v1"
        flash, _, slot_a_raw, _ = self._build_base_flash(key)
        slot_b_staged = self._make_signed_region(1, 2, b"slot-b-v2-ota" * 16, flags=ab.FLAG_NORMAL, key=key)

        class _UpdaterSession:
            """Models D15 240 s EC-attested recovery Updater Mode with 0x0A PB0=0 pre-reset
            ordering (no AU34 self-trip), Codex R5-1 common boot-entry SR recovery gate,
            MC1 recovery floor, D15 5-part updater safe reset policy (integer kernel_panic_timeout=0
            and parameterized hw_tshut_mode/ac39_wired_to_pmic_resetb) & PB3=1 mid-erase
            dispositions (PMIC_INTERNAL_TSHUT, SOC_TSADC_TSHUT, PANIC, AP_WDT_DISABLED,
            UNEXPECTED_CRU_RESET_MID_ERASE), and strict partition allowlist.
            """

            def __init__(
                self,
                active_slot: int,
                inactive_slot: int,
                *,
                kernel_panic_timeout: int = 0,
                hw_tshut_mode: int = 0,
                ac39_wired_to_pmic_resetb: bool = False,
            ) -> None:
                self.active_slot = active_slot
                self.inactive_slot = inactive_slot
                self.elapsed_s = 0
                self.granted = False
                self.ap_npor_high = False
                self.pb0_held_low_before_ap_reset = False
                self.fspi_trap_fault_latched = False
                self.last_gate_result: UpdaterGateResult | None = None
                # D15 5-part updater safe reset policy state
                self.bundle_staged_and_verified_in_ram = True
                self.emmc_unmounted = True
                self.kernel_panic_timeout = int(kernel_panic_timeout)  # 0 = panic=0 halt forever; nonzero = emergency_restart()
                self.ap_wdt_reset_disabled = True  # EC 240 s WDT covers hangs
                self.hw_tshut_mode = int(hw_tshut_mode)  # 0 = CRU (mandatory); 1 = GPIO (disables CRU; unwired AC39 fails to reset!)
                self.ac39_wired_to_pmic_resetb = bool(ac39_wired_to_pmic_resetb)  # False in Rev A.2 / Rev B
                self.pc4_edge_observed = False

            @property
            def au34_trap_armed(self) -> bool:
                """U55.Y = PB3 OR AU34: trap is armed ONLY when PB3=0 (u43_owner=='ec_a')."""
                return flash.u43_owner == "ec_a"

            def request_0x0a_from_os(
                self,
                *,
                ec_pulls_pb0_first: bool = True,
                preexisting_fspi_trap_fault: bool = False,
                rot_mc1_recovery_floor: int = 1,
            ) -> tuple[bool, str]:
                """D13/D14/D15 0x0A ordering: when U3 accepts 0x0A REQUEST_UPDATER_MODE, U3 pulls PB0=0
                BEFORE the AP resets so BootROM never asserts AU34 while PB3=0 and never self-trips
                the U55/U56/U53 FSPI_CS0N hardware trap!"""
                trap_latched = preexisting_fspi_trap_fault
                if ec_pulls_pb0_first:
                    self.pb0_held_low_before_ap_reset = True
                    self.ap_npor_high = False
                else:
                    # Unsolicited AP reboot while PB3=0 omits PB0 hold AND trips AU34 hardware trap!
                    self.pb0_held_low_before_ap_reset = False
                    trap_latched = True
                self.fspi_trap_fault_latched = trap_latched
                return self.enter(fspi_trap_fault_latched=trap_latched, rot_rec_floor=rot_mc1_recovery_floor)

            def enter(self, *, fspi_trap_fault_latched: bool, rot_rec_floor: int) -> tuple[bool, str]:
                res = enter_updater_mode_gate(
                    flash,
                    key,
                    pb0_held_low_before_ap_reset=self.pb0_held_low_before_ap_reset,
                    fspi_trap_fault_latched=fspi_trap_fault_latched,
                    rot_mc1_recovery_floor=rot_rec_floor,
                )
                self.last_gate_result = res
                self.granted = res.granted
                self.ap_npor_high = res.ap_npor_high
                return res.granted, res.reason

            def recovery_write_partition(
                self,
                part_name: str,
                data: bytes,
                *,
                step_s: int = 10,
                simulate_mid_program_wdt_timeout: bool = False,
                simulate_mid_program_power_loss: bool = False,
                simulate_mid_erase_event: str | None = None,
            ) -> tuple[bool, str]:
                if not self.granted:
                    return False, "NOT_GRANTED"
                if not (self.bundle_staged_and_verified_in_ram and self.emmc_unmounted):
                    return False, "REFUSED_EMMC_MOUNTED_OR_BUNDLE_NOT_IN_RAM"
                # D15 pre-erase policy guards (checked BEFORE first NOR erase when not injecting fault consequences)
                if simulate_mid_erase_event is None:
                    if self.kernel_panic_timeout != 0:
                        return False, "REFUSED_NONZERO_PANIC_TIMEOUT"
                    if not self.ap_wdt_reset_disabled:
                        return False, "REFUSED_AP_WDT_ENABLED"
                    if self.hw_tshut_mode == 1 and not self.ac39_wired_to_pmic_resetb:
                        return False, "REFUSED_UNWIRED_GPIO_TSHUT_MODE_1"
                inactive_name = "boot_nor_b" if self.inactive_slot == 1 else "boot_nor_a"
                # v1 OTA immutability: refuse boot_idb, recovery, AND active boot_nor slot!
                if part_name not in (inactive_name, "env_meta_a", "env_meta_b"):
                    return False, f"REFUSED_IMMUTABLE_OR_ACTIVE_PARTITION:{part_name}"
                off, size = ab.PARTITION_MAP[part_name]
                # Start actual erase + partial program BEFORE timeout, power loss, or mid-erase event!
                if simulate_mid_erase_event is not None:
                    if not flash.erase_region(off, size, actor="ap"):
                        return False, "ERASE_FAILED"
                    flash.write_region_strict(off, data[: max(1, len(data) // 2)], actor="ap")
                    if simulate_mid_erase_event == "PMIC_INTERNAL_TSHUT":
                        # RK806S-5 PMIC-internal die over-temperature TSHUT independently drives
                        # U5.40 PMIC_RESETB -> U56 -> U53.CLR_N -> U18 (<= 27.3 ns) even while PB3=1!
                        self.ap_npor_high = False
                        self.pc4_edge_observed = True
                        self.granted = False
                        flash.u43_owner = "ec_a"
                        flash.pc2_wp_n_high = False
                        return False, "UPDATER_PMIC_INTERNAL_TSHUT_LATCHED_U53"
                    if simulate_mid_erase_event == "SOC_TSADC_TSHUT":
                        # D15 R6-2: Parameterized by (hw_tshut_mode, ac39_wired_to_pmic_resetb)
                        if self.hw_tshut_mode == 1 and not self.ac39_wired_to_pmic_resetb:
                            # GPIO mode disables CRU shutdown, and unwired U1.AC39 drives nothing -> SoC fails to reset!
                            self.ap_npor_high = True
                            self.pc4_edge_observed = False
                            return False, "NO_SOC_RESET_UNWIRED_TSHUT"
                        if self.hw_tshut_mode == 0:
                            # Mandatory CRU mode in Window 2 (PB3=1): untrapped CRU reset bounded by 240 s EC WDT + relock/re-verify
                            self.ap_npor_high = True
                            self.pc4_edge_observed = False
                            return False, "UNEXPECTED_CRU_RESET_MID_ERASE"
                        if self.hw_tshut_mode == 1 and self.ac39_wired_to_pmic_resetb:
                            # Only if M2 later wires open-drain U1.AC39 -> PMIC_RESETB
                            self.ap_npor_high = False
                            self.pc4_edge_observed = True
                            self.granted = False
                            flash.u43_owner = "ec_a"
                            flash.pc2_wp_n_high = False
                            return False, "UPDATER_WIRED_AC39_TSHUT_LATCHED_U53"
                        raise ValueError(f"unsupported hw_tshut_mode={self.hw_tshut_mode}")
                    if simulate_mid_erase_event in ("PANIC", "PANIC_HALT"):
                        # D15 R6-1: Derive panic behavior directly from integer kernel_panic_timeout per Linux kernel/panic.c:
                        #   timeout == 0 -> halt forever -> 240 s EC watchdog pulls PB0=0, reclaims U43, relocks & recovers
                        #   timeout != 0 (e.g. -1 immediate or 5 delayed) -> emergency_restart() -> UNEXPECTED_CRU_RESET_MID_ERASE!
                        if self.kernel_panic_timeout == 0:
                            self.elapsed_s = TestRevBW25Q256JWEIMWriteProtectAndUpdaterMode.UPDATER_WDT_S + 1
                            self.abort_and_relock()
                            return False, "UPDATER_PANIC_HALT_COVERED_BY_EC_240S_WDT"
                        self.pc4_edge_observed = False
                        self.ap_npor_high = True
                        return False, "UNEXPECTED_CRU_RESET_MID_ERASE"
                    if simulate_mid_erase_event == "AP_WDT_DISABLED":
                        if not self.ap_wdt_reset_disabled:
                            return False, "AP_WDT_ENABLED_UNSAFE"
                        # AP WDT reset disabled in updater mode -> hang covered by EC 240 s WDT!
                        self.elapsed_s = TestRevBW25Q256JWEIMWriteProtectAndUpdaterMode.UPDATER_WDT_S + 1
                        self.abort_and_relock()
                        return False, "UPDATER_HANG_COVERED_BY_EC_240S_WDT"
                    if simulate_mid_erase_event == "UNEXPECTED_CRU_RESET_MID_ERASE":
                        # Opus R5-1 honest PB3=1 Window 2 modeling: U55.Y = PB3 OR AU34 = 1, so AU34 trap
                        # is UNARMED; AP_NPOR stays HIGH and PC4 sees NO edge immediately at CRU reset!
                        # EC relies on 0x0B or the 240 s EC WDT to drop PB0=0, reclaim U43, and relock.
                        self.pc4_edge_observed = False
                        self.ap_npor_high = True
                        return False, "UNEXPECTED_CRU_RESET_MID_ERASE"
                    raise ValueError(f"unknown mid-erase event {simulate_mid_erase_event}")
                if simulate_mid_program_wdt_timeout:
                    if not flash.erase_region(off, size, actor="ap"):
                        return False, "ERASE_FAILED"
                    flash.write_region_strict(off, data[: max(1, len(data) // 2)], actor="ap")
                    self.elapsed_s += step_s
                    if self.elapsed_s > TestRevBW25Q256JWEIMWriteProtectAndUpdaterMode.UPDATER_WDT_S:
                        self.abort_and_relock()
                        return False, "UPDATER_WDT_240S_EXPIRED_MID_PROGRAM"
                if simulate_mid_program_power_loss:
                    if not flash.erase_region(off, size, actor="ap"):
                        return False, "ERASE_FAILED"
                    flash.write_region_strict(off, data[: max(1, len(data) // 2)], actor="ap")
                    # Abrupt power loss: PC2 falls LOW via 10k PD while BP=0/CMP=0 remain unlocked!
                    self.granted = False
                    self.ap_npor_high = False
                    flash.u43_owner = "ec_a"
                    flash.pc2_wp_n_high = False
                    return False, "UPDATER_POWER_LOSS_MID_PROGRAM"
                self.elapsed_s += step_s
                if self.elapsed_s > TestRevBW25Q256JWEIMWriteProtectAndUpdaterMode.UPDATER_WDT_S:
                    self.abort_and_relock()
                    return False, "UPDATER_WDT_240S_EXPIRED"
                if not flash.erase_region(off, size, actor="ap"):
                    return False, "ERASE_FAILED"
                flash.write_region_strict(off, data, actor="ap")
                return True, "OK"

            def finish_and_relock(self) -> bool:
                self.granted = False
                self.ap_npor_high = False
                flash.u43_owner = "ec_a"
                if not flash._restore_canonical_locks_and_lower_pc2():
                    return False
                return flash.verify_sr_locked_readback()

            def abort_and_relock(self) -> bool:
                return self.finish_and_relock()

        # (a) 0x0A ordering: unsolicited AP reset without PB0=0 first omits PB0 hold & trips AU34 -> refused;
        #     preexisting latched FSPI_CS0N hardware-trap fault is also refused!
        s_self_trip = _UpdaterSession(active_slot=0, inactive_slot=1)
        ok, why = s_self_trip.request_0x0a_from_os(ec_pulls_pb0_first=False, rot_mc1_recovery_floor=1)
        self.assertFalse(ok)
        self.assertEqual(why, "REFUSED_MISSING_PB0_HOLD")
        self.assertTrue(s_self_trip.fspi_trap_fault_latched)
        self.assertFalse(s_self_trip.ap_npor_high)
        self.assertEqual(flash.u43_owner, "ec_a")
        self.assertFalse(flash.pc2_wp_n_high)
        self.assertTrue(flash.verify_sr_locked_readback())

        s_fault = _UpdaterSession(active_slot=0, inactive_slot=1)
        ok, why = s_fault.request_0x0a_from_os(ec_pulls_pb0_first=True, preexisting_fspi_trap_fault=True, rot_mc1_recovery_floor=1)
        self.assertFalse(ok)
        self.assertEqual(why, "REFUSED_FSPI_CS0N_TRAP_FAULT")
        self.assertFalse(s_fault.ap_npor_high)
        self.assertEqual(flash.u43_owner, "ec_a")
        self.assertTrue(flash.verify_sr_locked_readback())

        # (a2) Exact Codex R5-1 repro via _UpdaterSession.request_0x0a_from_os():
        #      persistent SR readback mismatch MUST refuse 0x0A with zero AP handoff!
        flash.inject_sr_readback_mismatch = True
        s_sr_fail = _UpdaterSession(active_slot=0, inactive_slot=1)
        runs_before = flash.boot_entry_recovery_runs
        checks_before = flash.sr_readback_checks
        ok_srf, why_srf = s_sr_fail.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertFalse(ok_srf)
        self.assertEqual(why_srf, "REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED")
        self.assertFalse(s_sr_fail.granted)
        self.assertFalse(s_sr_fail.ap_npor_high)
        self.assertEqual(flash.u43_owner, "ec_a")
        self.assertFalse(flash.pc2_wp_n_high)
        self.assertEqual(flash.boot_entry_recovery_runs, runs_before + 1)
        self.assertEqual(flash.sr_readback_checks, checks_before + 1)
        flash.inject_sr_readback_mismatch = False

        # (b) Refusal on insufficient MC1 recovery monotonic floor (recovery is rollback_counter=1, floor=2)
        ok, why = s_fault.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=2)
        self.assertFalse(ok)
        self.assertEqual(why, "REFUSED_INVALID_RECOVERY_OR_FLOOR")
        self.assertTrue(flash.verify_sr_locked_readback())

        # (c) Refusal on tampered recovery FIT
        rec_off, _ = ab.PARTITION_MAP["recovery"]
        saved_byte = flash.nor[rec_off + 200]
        flash.nor[rec_off + 200] ^= 0xFF
        ok, why = s_fault.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertFalse(ok)
        self.assertEqual(why, "REFUSED_INVALID_RECOVERY_OR_FLOOR")
        flash.nor[rec_off + 200] = saved_byte

        # (d) Real mid-program 240 s WDT timeout (AFTER erase + partial program of boot_nor_b!)
        #     preserves active slot A intact, relocks, and boots A!
        s_wdt = _UpdaterSession(active_slot=0, inactive_slot=1)
        ok, _ = s_wdt.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertTrue(ok)
        self.assertTrue(s_wdt.pb0_held_low_before_ap_reset)
        for forbidden in ("boot_idb", "recovery", "boot_nor_a"):
            w_ok, w_why = s_wdt.recovery_write_partition(forbidden, b"\x00" * 64, step_s=1)
            self.assertFalse(w_ok)
            self.assertIn("REFUSED_IMMUTABLE_OR_ACTIVE_PARTITION", w_why)
        w_ok, w_why = s_wdt.recovery_write_partition(
            "boot_nor_b", b"partial-corrupt-payload" * 16, step_s=241, simulate_mid_program_wdt_timeout=True
        )
        self.assertFalse(w_ok)
        self.assertEqual(w_why, "UPDATER_WDT_240S_EXPIRED_MID_PROGRAM")
        self.assertTrue(flash.verify_sr_locked_readback())
        rel_a = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_a.halted)
        self.assertEqual(rel_a.slot_id, 0)
        sa_off, _ = ab.PARTITION_MAP["boot_nor_a"]
        self.assertEqual(bytes(flash.nor[sa_off : sa_off + len(slot_a_raw)]), slot_a_raw)

        # (d2) Real mid-program power loss inside Updater Mode (leaves BP=0/CMP=0 unlocked & partial boot_nor_b!)
        #      Next boot self-heals via boot-entry relock and boots active Slot A cleanly!
        s_pwr = _UpdaterSession(active_slot=0, inactive_slot=1)
        ok, _ = s_pwr.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertTrue(ok)
        w_ok, w_why = s_pwr.recovery_write_partition(
            "boot_nor_b", slot_b_staged, step_s=40, simulate_mid_program_power_loss=True
        )
        self.assertFalse(w_ok)
        self.assertEqual(w_why, "UPDATER_POWER_LOSS_MID_PROGRAM")
        self.assertEqual((flash.bp, flash.cmp), (0, 0))
        rel_healed_upd = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_healed_upd.halted)
        self.assertEqual(rel_healed_upd.slot_id, 0)
        self.assertTrue(flash.verify_sr_locked_readback())

        # (e) Clean Updater Mode (via 0x0A PB0=0 first) stages pending Slot B (v2, seq=6, tries=3, boot_ok=0) & relocks
        s_ok = _UpdaterSession(active_slot=0, inactive_slot=1)
        ok, _ = s_ok.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertTrue(ok)
        self.assertEqual(s_ok.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=184), (True, "OK"))
        ota_env = ab.pack_opem_record(sequence=6, active_slot=1, tries_remaining=3, boot_ok=0, min_rollback_counter=1, last_good_slot=0)
        self.assertEqual(s_ok.recovery_write_partition("env_meta_b", ota_env, step_s=13), (True, "OK"))
        self.assertLess(s_ok.elapsed_s, self.UPDATER_WDT_S)
        self.assertTrue(s_ok.finish_and_relock())
        self.assertTrue(flash.verify_sr_locked_readback())

        # (f) Deferred ACK older (seq=5) & equal (seq=7) MUST NOT clobber newer OTA seq=6;
        #     pending B runs ALL 3 attempts (tries 2 -> 1 -> 0) and auto-reverts to A on 4th boot,
        #     with EVERY env_meta write executed strictly through ec_nor_write_env_meta()!
        tracker = AckTracker()
        tracker.pending_journal_opem = ab.unpack_opem_record(
            ab.pack_opem_record(sequence=5, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0)
        )
        maint_before = flash.maintenance_writes
        rel1 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, tracker=tracker, flash=flash)
        self.assertFalse(rel1.halted)
        self.assertEqual((rel1.slot_id, rel1.released_env["tries_remaining"], rel1.released_env["sequence"]), (1, 2, 7))
        self.assertEqual(flash.maintenance_writes, maint_before + 1)
        self.assertTrue(flash.verify_sr_locked_readback())

        # Equal sequence deferred ACK (seq=7) also must not clobber; attempt 2 -> tries=1, seq=8
        tracker.pending_journal_opem = ab.unpack_opem_record(
            ab.pack_opem_record(sequence=7, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0)
        )
        rel2 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, tracker=tracker, flash=flash)
        self.assertFalse(rel2.halted)
        self.assertEqual((rel2.slot_id, rel2.released_env["tries_remaining"], rel2.released_env["sequence"]), (1, 1, 8))

        # Attempt 3 -> tries=0, seq=9
        rel3 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, tracker=tracker, flash=flash)
        self.assertFalse(rel3.halted)
        self.assertEqual((rel3.slot_id, rel3.released_env["tries_remaining"], rel3.released_env["sequence"]), (1, 0, 9))

        # 4th boot (tries exhausted) -> automatic fallback to last_good Slot A via ec_nor_write_env_meta()!
        rel4 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, tracker=tracker, flash=flash)
        self.assertFalse(rel4.halted)
        self.assertEqual((rel4.slot_id, rel4.reason, rel4.released_env["sequence"]), (0, "auto_reverted_to_last_good", 10))
        self.assertTrue(flash.verify_sr_locked_readback())

        # (g) Newer deferred ACK (seq=11 > cur 10) IS flushed cleanly through ec_nor_write_env_meta()!
        tracker.pending_journal_opem = ab.unpack_opem_record(
            ab.pack_opem_record(sequence=11, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=1, last_good_slot=0)
        )
        maint_pre_ack = flash.maintenance_writes
        rel5 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=1, rot_idb_monotonic_floor=1, tracker=tracker, flash=flash)
        self.assertFalse(rel5.halted)
        self.assertEqual((rel5.slot_id, rel5.released_env["sequence"], rel5.released_env["boot_ok"]), (0, 11, 1))
        self.assertEqual(flash.maintenance_writes, maint_pre_ack + 1)
        self.assertTrue(flash.verify_sr_locked_readback())

        # (h) Successful Slot B (v2) ACK advances MC0 -> 2 while MC1 (recovery_floor) stays 1:
        #     proves normal rollback to Slot A (v1) is blocked, YET immutable recovery (v1) remains
        #     bootable for BOTH next OTA (0x0A -> Slot A v3) AND explicit allow_recovery=True!
        ack_b_rec = ab.pack_opem_record(sequence=12, active_slot=1, tries_remaining=3, boot_ok=1, min_rollback_counter=2, last_good_slot=1)
        flash.ec_nor_write_env_meta("env_meta_b", ack_b_rec)
        rel_b_v2 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_b_v2.halted)
        self.assertEqual((rel_b_v2.slot_id, rel_b_v2.slot_rollback_counter), (1, 2))
        # Next OTA via 0x0A succeeds using MC1=1 even though MC0=2!
        slot_a_v3 = self._make_signed_region(0, 3, b"slot-a-v3-ota" * 16, flags=ab.FLAG_NORMAL, key=key)
        s_next_ota = _UpdaterSession(active_slot=1, inactive_slot=0)
        ok_next, _ = s_next_ota.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertTrue(ok_next, "advancing MC0=2 must NOT lock out immutable recovery (MC1=1) for next OTA!")
        self.assertEqual(s_next_ota.recovery_write_partition("boot_nor_a", slot_a_v3, step_s=80), (True, "OK"))
        ota_a_env = ab.pack_opem_record(sequence=13, active_slot=0, tries_remaining=3, boot_ok=0, min_rollback_counter=2, last_good_slot=1)
        self.assertEqual(s_next_ota.recovery_write_partition("env_meta_a", ota_a_env, step_s=5), (True, "OK"))
        self.assertTrue(s_next_ota.finish_and_relock())
        rel_a_v3 = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_a_v3.halted)
        self.assertEqual((rel_a_v3.slot_id, rel_a_v3.slot_rollback_counter), (0, 3))
        # And if BOTH normal slots fail after MC0=2, explicit allow_recovery=True STILL boots immutable recovery v1 (MC1=1)!
        sb_off, _ = ab.PARTITION_MAP["boot_nor_b"]
        saved_a_byte = flash.nor[sa_off + 64]
        saved_b_byte = flash.nor[sb_off + 64]
        flash.nor[sa_off + 64] ^= 0xFF
        flash.nor[sb_off + 64] ^= 0xFF
        rel_rec_mc1 = simulate_boot_release(
            flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, allow_recovery=True, flash=flash
        )
        self.assertFalse(rel_rec_mc1.halted, "advancing MC0=2 locked out explicit allow_recovery=True (MC1=1)!")
        self.assertEqual((rel_rec_mc1.target, rel_rec_mc1.reason, rel_rec_mc1.recovery_used), ("recovery", "recovery_verified", True))
        flash.nor[sa_off + 64] = saved_a_byte
        flash.nor[sb_off + 64] = saved_b_byte

        # (i) Mandatory SR-1/2/3 relock readback failure MUST hold AP_NPOR=0 (halted=True) on BOTH normal & recovery!
        flash.inject_sr_readback_mismatch = True
        rel_fail = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, tracker=tracker, flash=flash)
        self.assertTrue(rel_fail.halted)
        self.assertEqual(rel_fail.reason, "sr_relock_readback_failed")
        flash.inject_sr_readback_mismatch = False

        # (j) D15 (R6-1 + R6-2): Mid-erase updater reset events & pre-erase policy guards
        #     (j1) Pre-erase policy guards refuse NOR erase BEFORE any sector is erased:
        #          - eMMC still mounted / bundle not in RAM
        #          - nonzero kernel_panic_timeout (-1 or 5)
        #          - unwired GPIO hw_tshut_mode=1 (ac39_wired_to_pmic_resetb=False)
        s_pol = _UpdaterSession(active_slot=0, inactive_slot=1)
        ok_pol, _ = s_pol.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1)
        self.assertTrue(ok_pol)
        self.assertFalse(s_pol.au34_trap_armed, "Window 2 (PB3=1) MUST leave AU34 hardware trap unarmed")
        s_pol.emmc_unmounted = False
        self.assertEqual(
            s_pol.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=5),
            (False, "REFUSED_EMMC_MOUNTED_OR_BUNDLE_NOT_IN_RAM"),
        )
        s_pol.emmc_unmounted = True
        for bad_panic_timeout in (-1, 5):
            s_pol.kernel_panic_timeout = bad_panic_timeout
            self.assertEqual(
                s_pol.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=5),
                (False, "REFUSED_NONZERO_PANIC_TIMEOUT"),
            )
        s_pol.kernel_panic_timeout = 0
        s_pol.hw_tshut_mode = 1
        s_pol.ac39_wired_to_pmic_resetb = False
        self.assertEqual(
            s_pol.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=5),
            (False, "REFUSED_UNWIRED_GPIO_TSHUT_MODE_1"),
        )
        self.assertTrue(s_pol.finish_and_relock())
        self.assertTrue(s_pol.au34_trap_armed, "After 0x0B/relock (PB3=0), AU34 trap is armed")

        #     (j2) D15 R6-2 thermal trip matrix:
        #          - (1, False): hw_tshut_mode=1 without AC39 wire -> NO_SOC_RESET_UNWIRED_TSHUT (fails to reset SoC!)
        s_tshut_bad = _UpdaterSession(active_slot=0, inactive_slot=1, hw_tshut_mode=1, ac39_wired_to_pmic_resetb=False)
        self.assertEqual(s_tshut_bad.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1), (True, "OTA_UPDATER_GRANTED"))
        self.assertEqual(
            s_tshut_bad.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=20, simulate_mid_erase_event="SOC_TSADC_TSHUT"),
            (False, "NO_SOC_RESET_UNWIRED_TSHUT"),
        )
        self.assertTrue(s_tshut_bad.ap_npor_high)
        self.assertFalse(s_tshut_bad.pc4_edge_observed)
        self.assertTrue(s_tshut_bad.abort_and_relock())

        #          - (0, False): mandatory hw_tshut_mode=0 (CRU) in Window 2 (PB3=1) -> UNEXPECTED_CRU_RESET_MID_ERASE
        #            (untrapped CRU reset bounded by 240 s EC WDT + relock + full U24 re-verify!)
        s_tshut_cru = _UpdaterSession(active_slot=0, inactive_slot=1, hw_tshut_mode=0, ac39_wired_to_pmic_resetb=False)
        self.assertEqual(s_tshut_cru.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1), (True, "OTA_UPDATER_GRANTED"))
        self.assertEqual(
            s_tshut_cru.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=25, simulate_mid_erase_event="SOC_TSADC_TSHUT"),
            (False, "UNEXPECTED_CRU_RESET_MID_ERASE"),
        )
        self.assertTrue(s_tshut_cru.ap_npor_high)
        self.assertFalse(s_tshut_cru.pc4_edge_observed)
        self.assertEqual(flash.u43_owner, "ap_b")
        self.assertTrue(s_tshut_cru.abort_and_relock())
        rel_after_soc_cru = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_after_soc_cru.halted)
        self.assertEqual(rel_after_soc_cru.slot_id, 0)
        self.assertTrue(flash.verify_sr_locked_readback())

        #          - PMIC_INTERNAL_TSHUT: RK806S-5 PMIC-internal die over-temperature TSHUT independently asserts
        #            U5.40 PMIC_RESETB -> U56 -> U53.CLR_N -> U18 (PC4 edge) even while PB3=1!
        s_pmic_tshut = _UpdaterSession(active_slot=0, inactive_slot=1, hw_tshut_mode=0, ac39_wired_to_pmic_resetb=False)
        self.assertEqual(s_pmic_tshut.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1), (True, "OTA_UPDATER_GRANTED"))
        self.assertEqual(
            s_pmic_tshut.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=30, simulate_mid_erase_event="PMIC_INTERNAL_TSHUT"),
            (False, "UPDATER_PMIC_INTERNAL_TSHUT_LATCHED_U53"),
        )
        self.assertFalse(s_pmic_tshut.ap_npor_high)
        self.assertTrue(s_pmic_tshut.pc4_edge_observed)
        self.assertEqual(flash.u43_owner, "ec_a")
        self.assertFalse(flash.pc2_wp_n_high)
        rel_after_tshut = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_after_tshut.halted)
        self.assertEqual(rel_after_tshut.slot_id, 0)
        self.assertTrue(flash.verify_sr_locked_readback())

        #     (j3) D15 R6-1 panic timeout behavior derived from integer kernel_panic_timeout (0, -1, 5) + AP_WDT_DISABLED:
        #          - kernel_panic_timeout=0 (panic=0): halts indefinitely -> 240 s EC WDT drops PB0=0 & relocks!
        #          - kernel_panic_timeout=-1 or 5: invokes emergency_restart() -> UNEXPECTED_CRU_RESET_MID_ERASE!
        for evt, exp_why in (
            ("PANIC", "UPDATER_PANIC_HALT_COVERED_BY_EC_240S_WDT"),
            ("AP_WDT_DISABLED", "UPDATER_HANG_COVERED_BY_EC_240S_WDT"),
        ):
            s_ev = _UpdaterSession(active_slot=0, inactive_slot=1, kernel_panic_timeout=0)
            self.assertEqual(s_ev.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1), (True, "OTA_UPDATER_GRANTED"))
            self.assertEqual(
                s_ev.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=20, simulate_mid_erase_event=evt),
                (False, exp_why),
            )
            self.assertFalse(s_ev.ap_npor_high)
            self.assertEqual(flash.u43_owner, "ec_a")
            self.assertTrue(flash.verify_sr_locked_readback())
            rel_ev = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
            self.assertFalse(rel_ev.halted)
            self.assertEqual(rel_ev.slot_id, 0)

        for nonzero_timeout in (-1, 5):
            s_panic_bad = _UpdaterSession(active_slot=0, inactive_slot=1, kernel_panic_timeout=nonzero_timeout)
            self.assertEqual(s_panic_bad.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1), (True, "OTA_UPDATER_GRANTED"))
            self.assertEqual(
                s_panic_bad.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=20, simulate_mid_erase_event="PANIC"),
                (False, "UNEXPECTED_CRU_RESET_MID_ERASE"),
            )
            self.assertTrue(s_panic_bad.ap_npor_high)
            self.assertFalse(s_panic_bad.pc4_edge_observed)
            self.assertEqual(flash.u43_owner, "ap_b")
            self.assertTrue(s_panic_bad.abort_and_relock())
            rel_pb = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
            self.assertFalse(rel_pb.halted)
            self.assertEqual(rel_pb.slot_id, 0)
            self.assertTrue(flash.verify_sr_locked_readback())

        #     (j4) UNEXPECTED_CRU_RESET_MID_ERASE: explicitly models PB3=1 Window 2 hardware reality where
        #          AU34 trap is UNARMED (U55.Y=PB3 OR AU34=1 -> AP_NPOR stays HIGH, PC4 sees NO edge),
        #          followed by EC 240 s WDT / 0x0B dropping PB0=0, reclaiming U43, boot-entry relock, & U24 re-verify!
        s_cru = _UpdaterSession(active_slot=0, inactive_slot=1)
        self.assertEqual(s_cru.request_0x0a_from_os(ec_pulls_pb0_first=True, rot_mc1_recovery_floor=1), (True, "OTA_UPDATER_GRANTED"))
        self.assertFalse(s_cru.au34_trap_armed)
        self.assertEqual(
            s_cru.recovery_write_partition("boot_nor_b", slot_b_staged, step_s=45, simulate_mid_erase_event="UNEXPECTED_CRU_RESET_MID_ERASE"),
            (False, "UNEXPECTED_CRU_RESET_MID_ERASE"),
        )
        # Immediately at the CRU reset while PB3=1: AP_NPOR is NOT pulled LOW and PC4 sees NO edge!
        self.assertTrue(s_cru.ap_npor_high)
        self.assertFalse(s_cru.pc4_edge_observed)
        self.assertEqual(flash.u43_owner, "ap_b")
        # EC 240 s WDT expires -> drops PB0=0, reclaims U43, relocks, and next boot runs boot-entry recovery + full U24 re-verify!
        self.assertTrue(s_cru.abort_and_relock())
        self.assertFalse(s_cru.ap_npor_high)
        self.assertEqual(flash.u43_owner, "ec_a")
        self.assertFalse(flash.pc2_wp_n_high)
        rel_after_cru = simulate_boot_release(flash.nor, key=key, rot_monotonic_floor=2, rot_idb_monotonic_floor=1, flash=flash)
        self.assertFalse(rel_after_cru.halted)
        self.assertEqual(rel_after_cru.slot_id, 0)
        self.assertTrue(flash.verify_sr_locked_readback())

    def test_codex_r5_1_0x0a_updater_entry_runs_common_boot_entry_recovery_all_7_cases(self) -> None:
        """Codex R5-1 / D14 closure: exercises ALL 7 cases via the actual 0x0A updater-entry path
        (`enter_updater_mode_gate`), proving common boot-entry SR recovery & readback run BEFORE
        trusting flash or verifying boot_idb/recovery against MC1, and zero AP handoff occurs on failure."""
        key = b"openphone-r6-codex-r5-1-test-key"  # 32 bytes

        # Case 1: Clean 0x0A entry -> boot_entry_recovery_runs & sr_readback_checks increment BEFORE AP handoff
        flash1, _, _, _ = self._build_base_flash(key)
        self.assertEqual((flash1.boot_entry_recovery_runs, flash1.sr_readback_checks), (0, 0))
        res1 = enter_updater_mode_gate(
            flash1,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=1,
        )
        self.assertTrue(res1.granted)
        self.assertEqual(res1.reason, "OTA_UPDATER_GRANTED")
        self.assertEqual(flash1.boot_entry_recovery_runs, 1)
        self.assertEqual(flash1.boot_entry_relocks, 0)
        self.assertEqual(flash1.sr_readback_checks, 1)
        self.assertEqual(
            res1.ordered_steps,
            (
                "preconditions_ok",
                "trap_clear",
                "boot_entry_sr_recovered_and_verified",
                "idb_and_recovery_mc1_verified",
                "unlocked_and_handed_to_ap_b",
            ),
        )
        self.assertTrue(res1.ap_npor_high)
        self.assertEqual(flash1.u43_owner, "ap_b")
        self.assertTrue(flash1.pc2_wp_n_high)

        # Case 2: Interrupted BP=0/CMP=0 unlock state -> self-healed & read back BEFORE verifying recovery, then granted once
        flash2, _, _, _ = self._build_base_flash(key)
        flash2.bp = 0
        flash2.cmp = 0
        flash2.pc2_wp_n_high = False  # 10 kOhm PD after power loss
        res2 = enter_updater_mode_gate(
            flash2,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=1,
        )
        self.assertTrue(res2.granted)
        self.assertEqual(res2.reason, "OTA_UPDATER_GRANTED")
        self.assertEqual(flash2.boot_entry_recovery_runs, 1)
        self.assertEqual(flash2.boot_entry_relocks, 1)
        self.assertEqual(flash2.sr_readback_checks, 1)
        self.assertEqual(res2.u43_owner, "ap_b")
        self.assertTrue(res2.pc2_wp_n_high)
        self.assertEqual((flash2.qe, flash2.wps, flash2.adp, flash2.srl, flash2.srp), (0, 0, 0, 0, 1))

        # Case 3: WPS=1/ADP=1 drift -> repaired BEFORE verifying recovery, then granted once with WPS=0, ADP=0!
        flash3, _, _, _ = self._build_base_flash(key)
        flash3.wps = 1
        flash3.adp = 1
        res3 = enter_updater_mode_gate(
            flash3,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=1,
        )
        self.assertTrue(res3.granted)
        self.assertEqual(res3.reason, "OTA_UPDATER_GRANTED")
        self.assertEqual(flash3.boot_entry_recovery_runs, 1)
        self.assertEqual(flash3.boot_entry_relocks, 1)
        self.assertEqual(flash3.sr_readback_checks, 1)
        self.assertEqual((flash3.wps, flash3.adp), (0, 0))
        self.assertEqual(flash3.u43_owner, "ap_b")

        # Case 4: Persistent inject_sr_readback_mismatch=True -> REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED, zero AP handoff!
        flash4, _, _, _ = self._build_base_flash(key)
        flash4.inject_sr_readback_mismatch = True
        res4 = enter_updater_mode_gate(
            flash4,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=1,
        )
        self.assertFalse(res4.granted)
        self.assertEqual(res4.reason, "REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED")
        self.assertFalse(res4.ap_npor_high)
        self.assertEqual(flash4.u43_owner, "ec_a")
        self.assertFalse(flash4.pc2_wp_n_high)
        self.assertEqual(flash4.boot_entry_recovery_runs, 1)
        self.assertEqual(flash4.sr_readback_checks, 1)
        self.assertNotIn("idb_and_recovery_mc1_verified", res4.ordered_steps)

        # Case 5: Missing PB0=0 hold -> refused with zero AP handoff and zero SR unlock
        flash5, _, _, _ = self._build_base_flash(key)
        res5 = enter_updater_mode_gate(
            flash5,
            key,
            pb0_held_low_before_ap_reset=False,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=1,
        )
        self.assertFalse(res5.granted)
        self.assertEqual(res5.reason, "REFUSED_MISSING_PB0_HOLD")
        self.assertFalse(res5.ap_npor_high)
        self.assertEqual(flash5.u43_owner, "ec_a")
        self.assertFalse(flash5.pc2_wp_n_high)
        self.assertTrue(flash5.has_canonical_lock_bits())

        # Case 6: Latched AU34 trap fault -> refused with REFUSED_FSPI_CS0N_TRAP_FAULT, zero AP handoff
        flash6, _, _, _ = self._build_base_flash(key)
        res6 = enter_updater_mode_gate(
            flash6,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=True,
            rot_mc1_recovery_floor=1,
        )
        self.assertFalse(res6.granted)
        self.assertEqual(res6.reason, "REFUSED_FSPI_CS0N_TRAP_FAULT")
        self.assertFalse(res6.ap_npor_high)
        self.assertEqual(flash6.u43_owner, "ec_a")
        self.assertFalse(flash6.pc2_wp_n_high)
        self.assertEqual(flash6.boot_entry_recovery_runs, 0)

        # Case 7: Bad MC1 floor (recovery=v1, floor=2) -> boot-entry recovery runs, then refused with locks intact & PC2=LOW!
        flash7, _, _, _ = self._build_base_flash(key)
        flash7.bp = 0
        flash7.cmp = 0
        res7 = enter_updater_mode_gate(
            flash7,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=2,
        )
        self.assertFalse(res7.granted)
        self.assertEqual(res7.reason, "REFUSED_INVALID_RECOVERY_OR_FLOOR")
        self.assertFalse(res7.ap_npor_high)
        self.assertEqual(flash7.u43_owner, "ec_a")
        self.assertFalse(flash7.pc2_wp_n_high)
        self.assertEqual(flash7.boot_entry_recovery_runs, 1)
        self.assertEqual(flash7.boot_entry_relocks, 1)
        self.assertTrue(flash7.has_canonical_lock_bits(), "Refused bad MC1 floor MUST leave canonical SR locks intact!")

        # Bonus check inside Case 7: tampered boot_idb is also refused by step 4 with locks intact!
        idb_off, _ = ab.PARTITION_MAP["boot_idb"]
        flash7.nor[idb_off + 200] ^= 0xFF
        res7_idb = enter_updater_mode_gate(
            flash7,
            key,
            pb0_held_low_before_ap_reset=True,
            fspi_trap_fault_latched=False,
            rot_mc1_recovery_floor=1,
        )
        self.assertFalse(res7_idb.granted)
        self.assertEqual(res7_idb.reason, "REFUSED_INVALID_RECOVERY_OR_FLOOR")
        self.assertFalse(res7_idb.ap_npor_high)
        self.assertEqual(flash7.u43_owner, "ec_a")
        self.assertFalse(flash7.pc2_wp_n_high)
        self.assertTrue(flash7.has_canonical_lock_bits())

        # Case 8 (Opus R6 P3 safe-state fold): REFUSED_PRECONDITION_U43_OR_PC2 MUST force
        # flash.u43_owner = "ec_a" and flash.pc2_wp_n_high = False just like all other refusals!
        for bad_owner, bad_pc2 in (("ap_b", False), ("ec_a", True), ("ap_b", True)):
            flash8, _, _, _ = self._build_base_flash(key)
            flash8.u43_owner = bad_owner
            flash8.pc2_wp_n_high = bad_pc2
            res8 = enter_updater_mode_gate(
                flash8,
                key,
                pb0_held_low_before_ap_reset=True,
                fspi_trap_fault_latched=False,
                rot_mc1_recovery_floor=1,
            )
            self.assertFalse(res8.granted)
            self.assertEqual(res8.reason, "REFUSED_PRECONDITION_U43_OR_PC2")
            self.assertFalse(res8.ap_npor_high)
            self.assertEqual(res8.u43_owner, "ec_a")
            self.assertFalse(res8.pc2_wp_n_high)
            self.assertEqual(flash8.u43_owner, "ec_a")
            self.assertFalse(flash8.pc2_wp_n_high)


class TestAArch64BootSelectionSmoke(unittest.TestCase):
    def test_all_six_scenarios_execute_via_aarch64_interpreter(self) -> None:
        boot_bin, labels = qemu_smoke.build_aarch64_ab_proof_bin()
        self.assertEqual(qemu_smoke.verify_aarch64_binary(boot_bin, labels), [])
        for name in qemu_smoke.SCENARIOS:
            with self.subTest(scenario=name):
                blob = qemu_smoke.build_scenario_blob(name)
                res = qemu_smoke.execute_aarch64_binary(boot_bin, blob)
                self.assertTrue(res["psci_system_off"])
                self.assertGreater(res["steps"], 20)
                self.assertEqual(res["uart_output"], qemu_smoke.EXPECTED_STRINGS[name])


if __name__ == "__main__":
    unittest.main(verbosity=2)
