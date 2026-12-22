#!/usr/bin/env python3
"""Unit and integration tests for D1-R2 U24 32 MiB NOR, OPBN/OPEM, Linux dm-verity v1,
dual Slot A/B FIT manifests, trusted RoT monotonic floor, pmOS shell hooks, and AArch64 smoke.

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
import zlib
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


def simulate_boot_step(
    nor: bytearray,
    key: bytes,
    *,
    rot_monotonic_floor: int = 1,
) -> tuple[str, int, str]:
    """Model U3 EC boot-attempt state machine over a D1-R2 32 MiB U24 NOR image.

    Enforces:
      1. Redundant OPEM selection (higher valid sequence wins).
      2. Independent trusted RoT monotonic floor: effective_min_rb = max(opem.min_rb, rot_floor).
      3. Mandatory boot_idb verification at 0x00000000 (slot_id=0, flags=2, covering RKNS @ 0x00008000).
      4. Active slot verification (flags=0), tries decrement on pending OTA, auto-revert on tries==0,
         fallback to alternate slot, and U24 recovery (flags=1) fallback.
    """
    ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
    eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
    _, rec = ab.select_valid_env_meta(
        bytes(nor[ea_off : ea_off + ea_size]),
        bytes(nor[eb_off : eb_off + eb_size]),
    )

    active = rec["active_slot"]
    last_good = rec["last_good_slot"]
    effective_min_rb = max(rec["min_rollback_counter"], rot_monotonic_floor)
    tries = rec["tries_remaining"]
    boot_ok = rec["boot_ok"]
    seq = rec["sequence"]

    # Always verify boot_idb @ 0x00000000 (covers RK3588S BootROM RKNS @ 0x00008000) before AP_NPOR!
    idb_off, idb_size = ab.PARTITION_MAP["boot_idb"]
    ok_idb, reason_idb, _ = ab.verify_opbn_region(
        bytes(nor[idb_off : idb_off + idb_size]),
        expected_slot_id=0,
        min_rollback_counter=effective_min_rb,
        key=key,
        expect_idb=True,
    )
    if not ok_idb:
        return "halt", -1, f"boot_idb_failed:{reason_idb}"

    # If pending OTA slot exhausted its 3 attempts, auto-revert to last_good_slot.
    if boot_ok == 0 and tries == 0:
        active = last_good
        boot_ok = 1
        tries = ab.MAX_TRIES
        seq = ab.increment_opem_sequence(seq)
        new_rec = ab.pack_opem_record(seq, active, tries, boot_ok, rec["min_rollback_counter"], last_good)
        nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = new_rec
        nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = new_rec
        slot_name = "boot_nor_a" if active == 0 else "boot_nor_b"
        off, size = ab.PARTITION_MAP[slot_name]
        ok, reason, _ = ab.verify_opbn_region(
            bytes(nor[off : off + size]), active, effective_min_rb, key=key, expected_flags=ab.FLAG_NORMAL
        )
        if ok:
            return slot_name, active, "auto_reverted_to_last_good"
        return "halt", -1, f"auto_revert_slot_failed:{reason}"

    def try_slot(slot_id: int) -> tuple[bool, str, dict[str, Any] | None]:
        name = "boot_nor_a" if slot_id == 0 else "boot_nor_b"
        off, size = ab.PARTITION_MAP[name]
        return ab.verify_opbn_region(
            bytes(nor[off : off + size]), slot_id, effective_min_rb, key=key, expected_flags=ab.FLAG_NORMAL
        )

    ok_active, reason_active, _ = try_slot(active)
    if ok_active:
        if boot_ok == 0:
            # Decrement tries_remaining before releasing AP_NPOR (watchdog armed).
            # NOTE: rot_monotonic_floor MUST NOT advance on pending OTA boot!
            next_seq = ab.increment_opem_sequence(seq)
            new_rec = ab.pack_opem_record(
                next_seq, active, tries - 1, 0, rec["min_rollback_counter"], last_good
            )
            nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = new_rec
            nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = new_rec
        return ("boot_nor_a" if active == 0 else "boot_nor_b"), active, "active_verified"

    # Try alternate normal slot before falling back to recovery.
    alt = 1 - active
    ok_alt, _, _ = try_slot(alt)
    if ok_alt:
        return ("boot_nor_a" if alt == 0 else "boot_nor_b"), alt, f"fallback_from_{reason_active}"

    # Recovery partition (slot_id=0, flags=1)
    r_off, r_size = ab.PARTITION_MAP["recovery"]
    ok_rec, reason_rec, _ = ab.verify_opbn_region(
        bytes(nor[r_off : r_off + r_size]), 0, effective_min_rb, key=key, expect_recovery=True
    )
    if ok_rec:
        return "recovery", -1, "recovery_verified"
    return "halt", -1, f"all_slots_failed:{reason_rec}"


def simulate_ack_boot_ok(
    nor: bytearray,
    key: bytes,
    *,
    rot_monotonic_floor: int = 1,
) -> tuple[dict[str, Any], int]:
    """Commit active slot healthy and advance the trusted RoT monotonic floor to the active slot's counter."""
    ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
    eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
    _, rec = ab.select_valid_env_meta(
        bytes(nor[ea_off : ea_off + ea_size]),
        bytes(nor[eb_off : eb_off + eb_size]),
    )
    active = rec["active_slot"]
    slot_name = "boot_nor_a" if active == 0 else "boot_nor_b"
    s_off, s_size = ab.PARTITION_MAP[slot_name]
    ok, reason, hdr = ab.verify_opbn_region(
        bytes(nor[s_off : s_off + s_size]),
        expected_slot_id=active,
        min_rollback_counter=max(rec["min_rollback_counter"], rot_monotonic_floor),
        key=key,
        expected_flags=ab.FLAG_NORMAL,
    )
    if not ok or hdr is None:
        raise RuntimeError(f"cannot ACK unverified slot {slot_name}: {reason}")

    # Advance independent RoT monotonic counter ONLY on confirmed ACK_BOOT_OK!
    new_rot_floor = max(rot_monotonic_floor, hdr["rollback_counter"])
    new_min_rb = max(rec["min_rollback_counter"], new_rot_floor)
    updated = ab.pack_opem_record(
        sequence=ab.increment_opem_sequence(rec["sequence"]),
        active_slot=active,
        tries_remaining=ab.MAX_TRIES,
        boot_ok=1,
        min_rollback_counter=new_min_rb,
        last_good_slot=active,
    )
    nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = updated
    nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = updated
    _, out = ab.select_valid_env_meta(
        bytes(nor[ea_off : ea_off + ea_size]),
        bytes(nor[eb_off : eb_off + eb_size]),
    )
    return out, new_rot_floor


def independent_top_down_verity_verify(
    data: bytes,
    verity_blob: bytes,
    expected_root_hash_hex: str,
    expected_salt: bytes,
) -> tuple[bool, str, list[int]]:
    """Completely independent Linux dm-verity v1 top-down verifier for unit tests.

    Does NOT call build_dm_verity_tree() or verify_dm_verity_tree().
    """
    bs = 4096
    if len(verity_blob) < 2 * bs or len(verity_blob) % bs != 0:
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
    if salt_size != len(expected_salt) or salt_f[:salt_size] != expected_salt:
        return False, "bad_salt", []
    if salt_f[salt_size:] != b"\x00" * (256 - salt_size):
        return False, "dirty_salt_pad", []
    if pad1 != b"\x00" * 6 or pad2 != b"\x00" * 168 or sb[512:] != b"\x00" * (bs - 512):
        return False, "dirty_sb_pad", []
    if len(data) != data_blocks * bs:
        return False, "data_size_mismatch", []

    # Compute level counts bottom-up: [leaf_blocks, ..., 1]
    counts: list[int] = []
    n = data_blocks
    while True:
        n = (n + 127) // 128
        counts.append(n)
        if n == 1:
            break

    if len(verity_blob) != (1 + sum(counts)) * bs:
        return False, "tree_blocks_mismatch", counts

    # Slice top-down: root block at offset 4096, leaf blocks last.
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


def _make_exec_script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat_mod.S_IXUSR | stat_mod.S_IXGRP | stat_mod.S_IXOTH)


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
        self.assertEqual(budgets["boot_idb_rkns_file_offset_bytes"], 0x00008000)
        self.assertEqual(budgets["boot_nor_slot_max_bytes"], 3_670_016)
        self.assertLessEqual(budgets["boot_nor_expected_fit_bytes"], budgets["boot_nor_slot_max_bytes"])
        self.assertEqual(budgets["recovery_max_bytes"], 24_641_536)
        self.assertLessEqual(budgets["recovery_expected_fit_bytes"], budgets["recovery_max_bytes"])

    def test_u23_emmc_64gb_and_128gb_gpt_headroom(self) -> None:
        layout = json.loads(ab.LAYOUT_JSON_PATH.read_text(encoding="utf-8"))
        u23 = layout["u23_block_storage"]
        self.assertEqual(u23["dm_verity_format"], "dm-verity-v1-superblock")
        self.assertEqual(u23["dm_verity_hash_offset_bytes"], 4096)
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
            # Craft signed header with bad_flag directly to test verify_opbn_region rejection
            digest = ab.sha256_bytes(payload)
            h56 = struct.pack("<4sIIIII32s", ab.OPBN_MAGIC, 1, 0, 1, len(payload), bad_flag, digest)
            sig = ab.mock_tropic01_sign(ab.DEFAULT_TEST_KEY, h56)
            raw_bad = h56 + sig + b"\x00" * 8 + payload
            ok_bf, reason_bf, _ = ab.verify_opbn_region(raw_bad, 0, 1)
            self.assertFalse(ok_bf)
            self.assertEqual(reason_bf, "invalid_flags")

        # Flag mismatch: idb header must fail normal/recovery checks; recovery header must fail normal/idb checks
        hdr_idb = ab.pack_opbn_header(0, 1, payload, flags=ab.FLAG_IDB)
        ok_idb_as_norm, reason_in, _ = ab.verify_opbn_region(hdr_idb + payload, 0, 1)
        self.assertFalse(ok_idb_as_norm)
        self.assertEqual(reason_in, "flags_mismatch")
        ok_idb_as_rec, reason_ir, _ = ab.verify_opbn_region(hdr_idb + payload, 0, 1, expect_recovery=True)
        self.assertFalse(ok_idb_as_rec)
        self.assertEqual(reason_ir, "flags_mismatch")
        ok_idb_ok, reason_io, _ = ab.verify_opbn_region(hdr_idb + payload, 0, 1, expect_idb=True)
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

        # OPEM: reject min_rollback_counter < 1 both on pack and on raw verify (even with valid CRC+SHA!)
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

    def test_boot_idb_rkns_marker_and_tamper_idb_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clean_dir = Path(tmp) / "clean"
            tamper_dir = Path(tmp) / "tamper"

            ab.build_ab_images(clean_dir, rollback_counter=2)
            clean_nor = bytearray((clean_dir / "u24-nor.bin").read_bytes())

            # File offset 0x00008000 MUST hold deterministic RKNS marker inside boot_idb payload
            self.assertEqual(clean_nor[0x00008000:0x00008004], b"RKNS")
            idb_off, idb_size = ab.PARTITION_MAP["boot_idb"]
            ok_idb, reason_idb, hdr_idb = ab.verify_opbn_region(
                bytes(clean_nor[idb_off : idb_off + idb_size]), 0, 2, expect_idb=True
            )
            self.assertTrue(ok_idb, reason_idb)
            self.assertIsNotNone(hdr_idb)
            if hdr_idb is not None:
                self.assertEqual(hdr_idb["flags"], ab.FLAG_IDB)
                self.assertGreater(
                    ab.OPBN_HEADER_SIZE + hdr_idb["payload_size"],
                    0x00008000 + 4,
                    "boot_idb OPBN payload must cover file offset 0x00008000 RKNS marker",
                )

            # Build via CLI --tamper-idb and confirm byte @ 0x00008000 flipped and EC halts!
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

            # Exactly 1 byte differs at file offset 0x00008000
            diffs = [i for i in range(len(clean_nor)) if clean_nor[i] != tamper_nor[i]]
            self.assertEqual(diffs, [0x00008000])
            self.assertNotEqual(tamper_nor[0x00008000:0x00008004], b"RKNS")

            ok_tidb, reason_tidb, _ = ab.verify_opbn_region(
                bytes(tamper_nor[idb_off : idb_off + idb_size]), 0, 2, expect_idb=True
            )
            self.assertFalse(ok_tidb)
            self.assertEqual(reason_tidb, "payload_sha256_mismatch")

            # Even though boot_nor_a & boot_nor_b are intact, tampered boot_idb MUST halt!
            target, slot, detail = simulate_boot_step(tamper_nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=2)
            self.assertEqual(target, "halt")
            self.assertEqual(slot, -1)
            self.assertEqual(detail, "boot_idb_failed:payload_sha256_mismatch")


class TestDmVerityV1TopDown(unittest.TestCase):
    def test_top_down_superblock_and_multi_level_trees_1_2_64_128_129(self) -> None:
        cases = [
            (1, [1]),
            (2, [1]),
            (64, [1]),
            (128, [1]),
            (129, [2, 1]),
        ]
        for num_blocks, expected_levels in cases:
            with self.subTest(blocks=num_blocks):
                data = ab.make_deterministic_rootfs(f"test-{num_blocks}", blocks=num_blocks)
                verity_blob, root_hash, level_counts = ab.build_dm_verity_tree(data)

                self.assertEqual(level_counts, expected_levels)
                expected_total_bytes = (1 + sum(expected_levels)) * 4096
                self.assertEqual(len(verity_blob), expected_total_bytes)

                # Verify with both library verifier and independent test verifier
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

                # Check exact 1-block semantics: level 0 is 1 padded hash block and root_hash = SHA256(salt || blk0)
                if num_blocks == 1:
                    leaf_blk = verity_blob[4096:8192]
                    d0 = hashlib.sha256(ab.DEFAULT_VERITY_SALT + data[:4096]).digest()
                    self.assertEqual(leaf_blk[:32], d0)
                    self.assertEqual(leaf_blk[32:], b"\x00" * (4096 - 32))
                    self.assertEqual(
                        hashlib.sha256(ab.DEFAULT_VERITY_SALT + leaf_blk).hexdigest(),
                        root_hash,
                    )

                # Check exact top-down layout for 2-level tree (129 blocks -> [2, 1]):
                # Block 0 [0..4096): superblock
                # Block 1 [4096..8192): Level 1 root hash block (2 digests of Level-0 leaf blocks)
                # Blocks 2..3 [8192..16384): Level 0 leaf hash blocks (129 digests of data blocks)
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

                # 1-byte flip detection in EVERY hash-tree block (both active digest & padding tail)
                for blk_idx in range(1, len(verity_blob) // 4096):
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

                # 1-byte flip detection in superblock fields (magic, version, hash_type, algo, bs, blocks, salt, pad)
                for sb_off in (0, 8, 12, 32, 64, 68, 72, 80, 84, 88, 150, 400, 4095):
                    mut_sb = bytearray(verity_blob)
                    mut_sb[sb_off] ^= 0x01
                    ok_sb, _, _ = independent_top_down_verity_verify(
                        data, bytes(mut_sb), root_hash, ab.DEFAULT_VERITY_SALT
                    )
                    self.assertFalse(ok_sb, f"missed superblock flip at +{sb_off} (blocks={num_blocks})")
                    self.assertFalse(ab.verify_dm_verity_tree(data, bytes(mut_sb), root_hash))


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

            # Both boot_a and boot_b manifests + verity-roots.env exist and are tracked in ab-manifest.json
            for fname in (
                "boot_a.fit-manifest.json",
                "boot_b.fit-manifest.json",
                "verity-roots.env",
            ):
                p = out / fname
                self.assertTrue(p.is_file(), f"missing {fname}")
                self.assertIn(fname, manifest["artifacts"])
                self.assertEqual(manifest["artifacts"][fname]["sha256"], ab.sha256_hex(p.read_bytes()))

            fit_a = json.loads((out / "boot_a.fit-manifest.json").read_text(encoding="utf-8"))
            fit_b = json.loads((out / "boot_b.fit-manifest.json").read_text(encoding="utf-8"))
            rh_a = manifest["dm_verity"]["root_a"]["root_hash"]
            rh_b = manifest["dm_verity"]["root_b"]["root_hash"]

            # Positive independent verification of both Slot A and Slot B manifests
            ok_a, r_a = ab.verify_fit_manifest(fit_a, 0, 2, expected_root_hash=rh_a)
            self.assertTrue(ok_a, r_a)
            ok_b, r_b = ab.verify_fit_manifest(fit_b, 1, 3, expected_root_hash=rh_b)
            self.assertTrue(ok_b, r_b)

            # Verify verity-roots.env exact keys and values
            env_text = (out / "verity-roots.env").read_text(encoding="utf-8")
            env_kv = {}
            for line in env_text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                k, v = line.split("=", 1)
                env_kv[k] = v
            self.assertEqual(env_kv["ROOT_HASH_A"], rh_a)
            self.assertEqual(env_kv["ROOT_HASH_B"], rh_b)
            self.assertEqual(env_kv["VERITY_SALT"], ab.DEFAULT_VERITY_SALT.hex())
            self.assertEqual(env_kv["VERITY_DATA_BLOCKS_A"], str(ab.DEFAULT_ROOT_IMAGE_BLOCKS))
            self.assertEqual(env_kv["VERITY_DATA_BLOCKS_B"], str(ab.DEFAULT_ROOT_IMAGE_BLOCKS))
            self.assertEqual(env_kv["VERITY_HASH_OFFSET"], "4096")

            # Negative 1: missing manifest / missing signature
            bad_missing = dict(fit_a)
            del bad_missing["signature"]
            ok, reason = ab.verify_fit_manifest(bad_missing, 0, 2)
            self.assertFalse(ok)
            self.assertEqual(reason, "missing_signature")

            # Negative 2: swapped Slot A manifest presented as Slot B (and vice versa)
            ok, reason = ab.verify_fit_manifest(fit_a, 1, 2)
            self.assertFalse(ok)
            self.assertEqual(reason, "slot_mismatch")
            ok, reason = ab.verify_fit_manifest(fit_b, 0, 2)
            self.assertFalse(ok)
            self.assertEqual(reason, "slot_mismatch")

            # Negative 3: rollback counter below floor
            ok, reason = ab.verify_fit_manifest(fit_a, 0, 3)
            self.assertFalse(ok)
            self.assertEqual(reason, "rollback_rejected")

            # Negative 4: wrong key
            ok, reason = ab.verify_fit_manifest(fit_b, 1, 3, key=ab.sha256_bytes(b"other-key"))
            self.assertFalse(ok)
            self.assertEqual(reason, "bad_signature")

            # Negative 5: changed root_hash inside manifest
            tampered_rh = json.loads(json.dumps(fit_b))
            tampered_rh["dm_verity"]["root_hash"] = "0" * 64
            ok, reason = ab.verify_fit_manifest(tampered_rh, 1, 3)
            self.assertFalse(ok)
            self.assertEqual(reason, "manifest_sha256_mismatch")

            # Negative 6: expected_root_hash mismatch
            ok, reason = ab.verify_fit_manifest(fit_b, 1, 3, expected_root_hash=rh_a)
            self.assertFalse(ok)
            self.assertEqual(reason, "root_hash_mismatch")

    def test_independent_rot_monotonic_floor_advances_only_on_ack_boot_ok(self) -> None:
        # Scenario A: Pending OTA B (rb=3) over healthy A (rb=2) with rot_floor=2.
        # Pending boots MUST NOT advance rot_floor; after 3 failed tries, rollback to A (rb=2) succeeds!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ota_fail_floor"
            ab.build_ab_images(
                out,
                active_slot=1,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=3,
                min_rollback_counter=2,
                sequence=5,
                tries=3,
                boot_ok=0,
                last_good_slot=0,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            rot_floor = 2

            for expected_tries_after in (2, 1, 0):
                target, slot, detail = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=rot_floor)
                self.assertEqual(target, "boot_nor_b")
                self.assertEqual(slot, 1)
                self.assertEqual(detail, "active_verified")
                # rot_floor has NOT advanced before ACK_BOOT_OK!
                self.assertEqual(rot_floor, 2)
                ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
                eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
                _, rec = ab.select_valid_env_meta(
                    bytes(nor[ea_off : ea_off + ea_size]),
                    bytes(nor[eb_off : eb_off + eb_size]),
                )
                self.assertEqual(rec["tries_remaining"], expected_tries_after)

            # 4th boot reverts to Slot A (rb=2) and SUCCEEDS because rot_floor stayed 2!
            target, slot, detail = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=rot_floor)
            self.assertEqual(target, "boot_nor_a")
            self.assertEqual(slot, 0)
            self.assertEqual(detail, "auto_reverted_to_last_good")

        # Scenario B: Confirmed ACK_BOOT_OK on Slot B (rb=3) advances rot_floor to 3.
        # Even if an attacker replays an old OPEM record pointing to Slot A (rb=2) with opem.min_rb=2,
        # the independent trusted RoT floor (3) REJECTS Slot A!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ota_ack_floor"
            ab.build_ab_images(
                out,
                active_slot=1,
                slot_a_rollback_counter=2,
                slot_b_rollback_counter=3,
                min_rollback_counter=2,
                sequence=10,
                tries=3,
                boot_ok=0,
                last_good_slot=0,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            rot_floor = 2

            target, slot, _ = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=rot_floor)
            self.assertEqual((target, slot), ("boot_nor_b", 1))
            committed, rot_floor = simulate_ack_boot_ok(nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=rot_floor)
            self.assertEqual(rot_floor, 3)
            self.assertEqual(committed["min_rollback_counter"], 3)
            self.assertEqual(committed["last_good_slot"], 1)
            self.assertEqual(committed["boot_ok"], 1)

            # Attacker replays old OPEM with active_slot=0 and min_rollback_counter=2
            ea_off, _ = ab.PARTITION_MAP["env_meta_a"]
            eb_off, _ = ab.PARTITION_MAP["env_meta_b"]
            replayed_opem = ab.pack_opem_record(
                sequence=99, active_slot=0, tries_remaining=3, boot_ok=1, min_rollback_counter=2, last_good_slot=0
            )
            nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = replayed_opem
            nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = replayed_opem

            # Slot A (rb=2) is REJECTED by rot_floor=3; EC falls back to valid Slot B (rb=3)!
            target2, slot2, detail2 = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=rot_floor)
            self.assertEqual(target2, "boot_nor_b")
            self.assertEqual(slot2, 1)
            self.assertEqual(detail2, "fallback_from_rollback_rejected")

    def test_env_meta_redundant_failover_and_recovery_bootable(self) -> None:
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

        # Both normal slots tampered -> U24 recovery (flags=1) still verifies and boots!
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "recovery"
            ab.build_ab_images(out, active_slot=0, rollback_counter=3, tamper_slot_a=True, tamper_slot_b=True)
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            target, slot, detail = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY, rot_monotonic_floor=3)
            self.assertEqual((target, slot, detail), ("recovery", -1, "recovery_verified"))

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

        apkbuild = (PMOS_DIR / "APKBUILD").read_text(encoding="utf-8")
        # Extract depends="..." block and verify waydroid is strictly absent
        dep_start = apkbuild.index('depends="')
        dep_end = apkbuild.index('"', dep_start + len('depends="'))
        depends_block = apkbuild[dep_start:dep_end].lower()
        self.assertNotIn("waydroid", depends_block)
        self.assertIn("/etc/openphone/verity-roots.env", apkbuild)
        self.assertIn("openphone-boot-ack", apkbuild)
        self.assertIn("/etc/runlevels/default/openphone-boot-ack", apkbuild)

        placeholder_env = (PMOS_DIR / "verity-roots.env").read_text(encoding="utf-8")
        self.assertIn("PRE-BUILD PLACEHOLDER", placeholder_env)

    def _run_boot_ack(
        self,
        tmp: Path,
        *,
        mountinfo_line: str = "24 1 253:0 / / ro,relatime shared:1 - squashfs /dev/mapper/openphone-root ro\n",
        stat_output: str = "fd:0",
        dmsetup_output: str | None = "0 524288 verity V",
        i2c_output: str = "0x00 0x00 0x01 0x00 0x03",
        i2c_rc: int = 0,
        sysfs_bus: str | None = "i2c-2",
        sysfs_of_node_target: str = "../../../firmware/devicetree/base/i2c@feaa0000",
        extra_env: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        shim_dir = tmp / "bin"
        shim_dir.mkdir(exist_ok=True)
        log_file = tmp / "i2c.log"

        _make_exec_script(shim_dir / "stat", f"echo '{stat_output}'\n")
        if dmsetup_output is not None:
            _make_exec_script(shim_dir / "dmsetup", f"echo '{dmsetup_output}'\n")
        _make_exec_script(
            shim_dir / "i2ctransfer",
            f'printf "%s\\n" "$*" >> "{log_file}"\n'
            f"echo '{i2c_output}'\n"
            f"exit {i2c_rc}\n",
        )

        mountinfo = tmp / "mountinfo"
        mountinfo.write_text(mountinfo_line, encoding="utf-8")

        sysfs = tmp / "sysfs_i2c"
        sysfs.mkdir(exist_ok=True)
        if sysfs_bus is not None:
            bus_dir = sysfs / sysfs_bus
            bus_dir.mkdir(exist_ok=True)
            of_link = bus_dir / "of_node"
            if of_link.exists() or of_link.is_symlink():
                of_link.unlink()
            os.symlink(sysfs_of_node_target, of_link)

        # Restrict PATH to shim_dir + /usr/bin:/bin (excluding any host dmsetup)
        env = {
            "PATH": f"{shim_dir}:/usr/bin:/bin",
            "OPENPHONE_MOUNTINFO": str(mountinfo),
            "OPENPHONE_VERITY_DEV": str(tmp / "fake_mapper"),
            "OPENPHONE_I2C_SYSFS_DIR": str(sysfs),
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

    def test_boot_ack_shell_unit_cases(self) -> None:
        # 1. Valid pass: sysfs resolves i2c-2 (i2c@feaa0000), exact i2ctransfer args & 5-byte ACK OK
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td))
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(log_file.read_text(encoding="utf-8").strip(), "-y 2 w1@0x38 0x05 r5@0x38")

        # 2. Valid pass on dynamically discovered bus i2c-4 via openphone,bus-id=ap_ec_i2c + Slot B ACK
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sysfs = tmp / "sysfs_i2c"
            node_dir = sysfs / "i2c-4" / "of_node"
            node_dir.mkdir(parents=True)
            (node_dir / "openphone,bus-id").write_bytes(b"ap_ec_i2c\x00")
            proc, log_file = self._run_boot_ack(
                tmp,
                sysfs_bus=None,
                i2c_output="0x00 0x01 0x01 0x00 0x03",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(log_file.read_text(encoding="utf-8").strip(), "-y 4 w1@0x38 0x05 r5@0x38")

        # 3. Default fallback when sysfs is empty MUST be /dev/i2c-2 (NOT /dev/i2c-1!)
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), sysfs_bus=None)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(log_file.read_text(encoding="utf-8").strip(), "-y 2 w1@0x38 0x05 r5@0x38")

        # 4. Mismatched '/' device major:minor rejected (mountinfo 253:0 vs stat fd:1 -> 253:1)
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), stat_output="fd:1")
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists(), "i2ctransfer must NOT run on mismatched '/' device")

        # 5. rw root mount rejected
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(
                Path(td),
                mountinfo_line="24 1 253:0 / / rw,relatime shared:1 - ext4 /dev/mapper/openphone-root rw\n",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists(), "i2ctransfer must NOT run on rw root")

        # 6. Missing dmsetup rejected (fail closed)
        with tempfile.TemporaryDirectory() as td:
            proc, log_file = self._run_boot_ack(Path(td), dmsetup_output=None)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(log_file.exists(), "i2ctransfer must NOT run when dmsetup is missing")

        # 7. Corrupt / non-V dm-verity status rejected
        for bad_status in ("0 524288 verity C", "0 524288 linear 8:1 0", ""):
            with tempfile.TemporaryDirectory() as td:
                proc, log_file = self._run_boot_ack(Path(td), dmsetup_output=bad_status)
                self.assertNotEqual(proc.returncode, 0, f"should reject dmsetup status {bad_status!r}")
                self.assertFalse(log_file.exists())

        # 8. EC_ERR_BAD_STATE (0xFC) rejected
        with tempfile.TemporaryDirectory() as td:
            proc, _ = self._run_boot_ack(Path(td), i2c_output="0xfc 0x00 0x00 0x01 0x03")
            self.assertNotEqual(proc.returncode, 0)

        # 9. Non-zero watchdog_armed (byte[3] == 0x01) rejected
        with tempfile.TemporaryDirectory() as td:
            proc, _ = self._run_boot_ack(Path(td), i2c_output="0x00 0x00 0x01 0x01 0x03")
            self.assertNotEqual(proc.returncode, 0)

        # 10. Zero boot_ok (byte[2] == 0x00) rejected
        with tempfile.TemporaryDirectory() as td:
            proc, _ = self._run_boot_ack(Path(td), i2c_output="0x00 0x00 0x00 0x00 0x03")
            self.assertNotEqual(proc.returncode, 0)

    def _run_initfs_hook(
        self,
        tmp: Path,
        *,
        cmdline: str,
        slot_marker: str = "0",
        provide_tropic_dev: bool = True,
        provide_unseal_bin: bool = True,
        unseal_rc: int = 0,
        ec_boot_status_resp: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
        shim_dir = tmp / "bin"
        shim_dir.mkdir(exist_ok=True)
        verity_log = tmp / "verity.log"
        crypt_log = tmp / "crypt.log"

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
        hash_a = "a" * 64
        hash_b = "b" * 64
        roots_file.write_text(
            f"ROOT_HASH_A={hash_a}\n"
            f"ROOT_HASH_B={hash_b}\n"
            f"VERITY_SALT={'11' * 32}\n"
            f"VERITY_DATA_BLOCKS_A=64\n"
            f"VERITY_DATA_BLOCKS_B=64\n"
            f"VERITY_HASH_OFFSET=4096\n",
            encoding="utf-8",
        )

        slot_file = tmp / "fit-slot"
        slot_file.write_text(slot_marker + "\n", encoding="utf-8")

        cmdline_file = tmp / "cmdline"
        cmdline_file.write_text(cmdline + "\n", encoding="utf-8")

        tropic_dev = tmp / "tropic0"
        if provide_tropic_dev:
            tropic_dev.write_text("mock-tropic0\n", encoding="utf-8")

        unseal_bin = tmp / "openphone-tropic-unseal"
        if provide_unseal_bin:
            _make_exec_script(unseal_bin, f"echo 'derived-key-material'\nexit {unseal_rc}\n")

        env = {
            "PATH": f"{shim_dir}:/usr/bin:/bin",
            "OPENPHONE_VERITY_ROOTS_FILE": str(roots_file),
            "OPENPHONE_PROC_CMDLINE": str(cmdline_file),
            "OPENPHONE_SLOT_FILE": str(slot_file),
            "OPENPHONE_TROPIC01_DEV": str(tropic_dev),
            "OPENPHONE_TROPIC_UNSEAL_BIN": str(unseal_bin),
            "OPENPHONE_BREAK_GLASS_FLAG_FILE": str(tmp / "no-break-glass"),
            "OPENPHONE_I2C_SYSFS_DIR": str(tmp / "empty_sysfs"),
        }
        if ec_boot_status_resp is not None:
            env["OPENPHONE_ALLOW_NONCHAR_I2C"] = "1"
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
        return proc, verity_log, crypt_log

    def test_initfs_hook_shell_unit_cases(self) -> None:
        # 1. Happy path (Slot B via EC GET_BOOT_STATUS 0x04) + TROPIC01 unseal
        with tempfile.TemporaryDirectory() as td:
            # 49-byte GET_BOOT_STATUS: byte0=0x00(OK), byte1=0x01(slot B), byte2=0x03, byte3=0x01, byte4=0x01(rot_verified)
            resp_49 = " ".join(["0x00", "0x01", "0x03", "0x01", "0x01"] + ["0x00"] * 44)
            proc, v_log, c_log = self._run_initfs_hook(
                Path(td),
                cmdline="console=ttyS2,1500000n8 openphone.root_dev=/dev/mmcblk0p4 openphone.verity_dev=/dev/mmcblk0p4v openphone.userdata_dev=/dev/mmcblk0p5",
                ec_boot_status_resp=resp_49,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            v_args = v_log.read_text(encoding="utf-8").strip()
            self.assertIn("--panic-on-corruption", v_args)
            self.assertIn("--hash-offset=0", v_args)
            self.assertIn("b" * 64, v_args)
            c_args = c_log.read_text(encoding="utf-8").strip()
            self.assertIn("--key-file=-", c_args)

        # 2. Forged /proc/cmdline openphone.verity_root_hash MUST be rejected!
        with tempfile.TemporaryDirectory() as td:
            forged = "f" * 64
            proc, v_log, _ = self._run_initfs_hook(
                Path(td),
                cmdline=f"console=ttyS2,1500000n8 openphone.root_dev=/dev/mmcblk0p3 openphone.verity_dev=/dev/mmcblk0p3v openphone.verity_root_hash={forged}",
                slot_marker="0",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(v_log.exists(), "veritysetup must NOT run on forged /proc/cmdline root hash")

        # 3. Missing openphone-tropic-unseal MUST fail closed (zero silent downgrade!)
        with tempfile.TemporaryDirectory() as td:
            proc, _, c_log = self._run_initfs_hook(
                Path(td),
                cmdline="openphone.root_dev=/dev/mmcblk0p3 openphone.verity_dev=/dev/mmcblk0p3v openphone.userdata_dev=/dev/mmcblk0p5",
                provide_unseal_bin=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(c_log.exists(), "cryptsetup must NOT silently fall back to passphrase")

        # 4. Failing openphone-tropic-unseal (rc=1) MUST fail closed!
        with tempfile.TemporaryDirectory() as td:
            proc, _, _ = self._run_initfs_hook(
                Path(td),
                cmdline="openphone.root_dev=/dev/mmcblk0p3 openphone.verity_dev=/dev/mmcblk0p3v openphone.userdata_dev=/dev/mmcblk0p5",
                unseal_rc=1,
            )
            self.assertNotEqual(proc.returncode, 0)

        # 5. Explicit break-glass opt-in clearly labels 24-word recovery passphrase
        with tempfile.TemporaryDirectory() as td:
            proc, _, c_log = self._run_initfs_hook(
                Path(td),
                cmdline="openphone.root_dev=/dev/mmcblk0p3 openphone.verity_dev=/dev/mmcblk0p3v openphone.userdata_dev=/dev/mmcblk0p5",
                provide_tropic_dev=False,
                provide_unseal_bin=False,
                extra_env={"OPENPHONE_BREAK_GLASS": "1"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn("24-word break-glass recovery passphrase (NOT your daily PIN)", proc.stdout)
            self.assertTrue(c_log.exists())

        # 6. OPENPHONE_HOOK_SOURCE_ONLY=1 sources cleanly without running main
        proc_src = subprocess.run(
            ["/bin/sh", "-c", 'OPENPHONE_HOOK_SOURCE_ONLY=1; . "$1"; type setup_dm_verity_root >/dev/null', "_", str(PMOS_DIR / "initfs-hook-verity-tropic.sh")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_src.returncode, 0, proc_src.stderr)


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
