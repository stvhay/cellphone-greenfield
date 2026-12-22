#!/usr/bin/env python3
"""Unit and integration tests for U24 32 MiB NOR, OPBN/OPEM, dm-verity, and A/B rollback.

Pure Python 3 stdlib (unittest). Run with:
  python3 software/ab-image/test_ab_rollback.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_ab_images as ab  # noqa: E402


def simulate_boot_step(nor: bytearray, key: bytes) -> tuple[str, int, str]:
    """Model U3 EC boot-attempt state machine over a 32 MiB U24 NOR image.

    Returns (selected_target, selected_slot_or_neg1, detail).
    """
    ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
    eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
    _, rec = ab.select_valid_env_meta(
        bytes(nor[ea_off : ea_off + ea_size]),
        bytes(nor[eb_off : eb_off + eb_size]),
    )

    active = rec["active_slot"]
    last_good = rec["last_good_slot"]
    min_rb = rec["min_rollback_counter"]
    tries = rec["tries_remaining"]
    boot_ok = rec["boot_ok"]
    seq = rec["sequence"]

    # If pending OTA slot exhausted its 3 attempts, auto-revert to last_good_slot.
    if boot_ok == 0 and tries == 0:
        active = last_good
        boot_ok = 1
        tries = ab.MAX_TRIES
        seq += 1
        new_rec = ab.pack_opem_record(seq, active, tries, boot_ok, min_rb, last_good)
        nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = new_rec
        nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = new_rec
        slot_name = "boot_nor_a" if active == 0 else "boot_nor_b"
        off, size = ab.PARTITION_MAP[slot_name]
        ok, reason, _ = ab.verify_opbn_region(bytes(nor[off : off + size]), active, min_rb, key=key)
        if ok:
            return slot_name, active, "auto_reverted_to_last_good"

    def try_slot(slot_id: int) -> tuple[bool, str]:
        name = "boot_nor_a" if slot_id == 0 else "boot_nor_b"
        off, size = ab.PARTITION_MAP[name]
        ok, reason, _ = ab.verify_opbn_region(bytes(nor[off : off + size]), slot_id, min_rb, key=key)
        return ok, reason

    ok_active, reason_active = try_slot(active)
    if ok_active:
        if boot_ok == 0:
            # Decrement tries_remaining before releasing AP_NPOR (watchdog armed).
            new_rec = ab.pack_opem_record(seq + 1, active, tries - 1, 0, min_rb, last_good)
            nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = new_rec
            nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = new_rec
        return ("boot_nor_a" if active == 0 else "boot_nor_b"), active, "active_verified"

    # Try alternate normal slot before falling back to recovery.
    alt = 1 - active
    ok_alt, _ = try_slot(alt)
    if ok_alt:
        return ("boot_nor_a" if alt == 0 else "boot_nor_b"), alt, f"fallback_from_{reason_active}"

    # Recovery partition (flags bit 0 == 1)
    r_off, r_size = ab.PARTITION_MAP["recovery"]
    ok_rec, reason_rec, _ = ab.verify_opbn_region(
        bytes(nor[r_off : r_off + r_size]), None, min_rb, key=key, expect_recovery=True
    )
    if ok_rec:
        return "recovery", -1, "recovery_verified"
    return "halt", -1, f"all_slots_failed:{reason_rec}"


def simulate_ack_boot_ok(nor: bytearray) -> dict:
    ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
    eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]
    _, rec = ab.select_valid_env_meta(
        bytes(nor[ea_off : ea_off + ea_size]),
        bytes(nor[eb_off : eb_off + eb_size]),
    )
    active = rec["active_slot"]
    updated = ab.pack_opem_record(
        sequence=rec["sequence"] + 1,
        active_slot=active,
        tries_remaining=ab.MAX_TRIES,
        boot_ok=1,
        min_rollback_counter=rec["min_rollback_counter"],
        last_good_slot=active,
    )
    nor[ea_off : ea_off + ab.OPEM_RECORD_SIZE] = updated
    nor[eb_off : eb_off + ab.OPEM_RECORD_SIZE] = updated
    _, out = ab.select_valid_env_meta(
        bytes(nor[ea_off : ea_off + ea_size]),
        bytes(nor[eb_off : eb_off + eb_size]),
    )
    return out


class TestFlashLayoutAndContracts(unittest.TestCase):
    def test_u24_layout_exact_sum_alignment_and_zero_overlaps(self) -> None:
        layout = json.loads(ab.LAYOUT_JSON_PATH.read_text(encoding="utf-8"))
        u24 = layout["u24_spi_nor"]
        self.assertEqual(u24["capacity_bytes"], 33_554_432)
        self.assertEqual(u24["erase_block_bytes"], 65_536)

        parts = u24["partitions"]
        expected = [
            ("nor_header", 0x00000000, 65_536),
            ("boot_nor_a", 0x00010000, 4_194_304),
            ("boot_nor_b", 0x00410000, 4_194_304),
            ("recovery", 0x00810000, 24_117_248),
            ("env_meta_a", 0x01F10000, 262_144),
            ("env_meta_b", 0x01F50000, 262_144),
            ("tropic01_nv_reserved", 0x01F90000, 458_752),
        ]
        self.assertEqual(
            [(p["name"], p["offset_bytes"], p["size_bytes"]) for p in parts],
            expected,
        )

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

        # Headroom budgets
        budgets = u24["budgets"]
        self.assertLessEqual(budgets["boot_nor_slot_max_bytes"], 4 * 1024 * 1024)
        self.assertLessEqual(budgets["boot_nor_expected_fit_bytes"], budgets["boot_nor_slot_max_bytes"])
        self.assertLessEqual(budgets["recovery_max_bytes"], 23 * 1024 * 1024)
        self.assertLessEqual(budgets["recovery_expected_fit_bytes"], budgets["recovery_max_bytes"])

    def test_u23_emmc_64gb_and_128gb_gpt_headroom(self) -> None:
        layout = json.loads(ab.LAYOUT_JSON_PATH.read_text(encoding="utf-8"))
        u23 = layout["u23_block_storage"]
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

    def test_opbn_and_opem_binary_round_trip_and_endianness(self) -> None:
        import struct

        self.assertEqual(struct.unpack("<I", ab.OPBN_MAGIC)[0], 0x4E42504F)
        self.assertEqual(struct.unpack("<I", ab.OPEM_MAGIC)[0], 0x4D45504F)
        self.assertEqual(ab.OPBN_STRUCT.size, 128)
        self.assertEqual(ab.OPEM_STRUCT.size, 64)

        payload = b"hello-openphone-boot-nor-payload" * 32
        hdr = ab.pack_opbn_header(slot_id=1, rollback_counter=5, payload=payload, flags=0)
        self.assertEqual(len(hdr), 128)
        ok, reason, parsed = ab.verify_opbn_region(hdr + payload, expected_slot_id=1, min_rollback_counter=5)
        self.assertTrue(ok, reason)
        assert parsed is not None
        self.assertEqual(parsed["slot_id"], 1)
        self.assertEqual(parsed["rollback_counter"], 5)
        self.assertEqual(parsed["payload_size"], len(payload))

        # Wrong key must fail signature verify
        wrong_key = ab.sha256_bytes(b"wrong-key")
        ok_wrong, reason_wrong, _ = ab.verify_opbn_region(
            hdr + payload, expected_slot_id=1, min_rollback_counter=5, key=wrong_key
        )
        self.assertFalse(ok_wrong)
        self.assertEqual(reason_wrong, "bad_signature")

        # Anti-rollback rejection
        ok_rb, reason_rb, _ = ab.verify_opbn_region(hdr + payload, expected_slot_id=1, min_rollback_counter=6)
        self.assertFalse(ok_rb)
        self.assertEqual(reason_rb, "rollback_rejected")

        # OPEM round-trip
        rec_raw = ab.pack_opem_record(
            sequence=42,
            active_slot=1,
            tries_remaining=2,
            boot_ok=0,
            min_rollback_counter=5,
            last_good_slot=0,
        )
        self.assertEqual(len(rec_raw), 64)
        ok_em, reason_em, rec = ab.verify_opem_record(rec_raw)
        self.assertTrue(ok_em, reason_em)
        assert rec is not None
        self.assertEqual(rec["sequence"], 42)
        self.assertEqual(rec["active_slot"], 1)
        self.assertEqual(rec["tries_remaining"], 2)
        self.assertEqual(rec["boot_ok"], 0)
        self.assertEqual(rec["min_rollback_counter"], 5)
        self.assertEqual(rec["last_good_slot"], 0)

    def test_env_meta_redundant_failover_and_higher_sequence_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build"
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
            self.assertEqual(rec["active_slot"], 1)

        # Higher valid sequence wins
        rec_low = ab.pack_opem_record(10, 0, 3, 1, 1, 0)
        rec_high = ab.pack_opem_record(11, 1, 3, 0, 2, 0)
        chosen2, rec2 = ab.select_valid_env_meta(rec_low, rec_high)
        self.assertEqual(chosen2, "env_meta_b")
        self.assertEqual(rec2["sequence"], 11)

    def test_dm_verity_detects_single_byte_flips(self) -> None:
        data = ab.make_deterministic_rootfs("a", blocks=64)
        tree, root_hash, level_blocks = ab.build_dm_verity_tree(data)
        self.assertTrue(level_blocks)
        self.assertTrue(ab.verify_dm_verity_tree(data, tree, root_hash))

        # Test start, block boundary, middle, and end bytes
        probe_offsets = [0, 1, 4095, 4096, len(data) // 2, len(data) - 2, len(data) - 1]
        for off in probe_offsets:
            mutated = bytearray(data)
            mutated[off] ^= 0x01
            self.assertFalse(
                ab.verify_dm_verity_tree(bytes(mutated), tree, root_hash),
                f"dm-verity failed to detect 1-byte flip at offset {off}",
            )

        # Also detect tampering inside the Merkle tree itself
        mutated_tree = bytearray(tree)
        mutated_tree[0] ^= 0x80
        self.assertFalse(ab.verify_dm_verity_tree(data, bytes(mutated_tree), root_hash))

    def test_ota_a_to_b_commit_and_failed_b_three_tries_rollback(self) -> None:
        # Scenario 1: Healthy A -> OTA switch to B -> ACK_BOOT_OK commits B
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ota_ok"
            ab.build_ab_images(
                out,
                active_slot=1,
                sequence=2,
                tries=3,
                boot_ok=0,
                last_good_slot=0,
                rollback_counter=2,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            target, slot, detail = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY)
            self.assertEqual(target, "boot_nor_b")
            self.assertEqual(slot, 1)
            self.assertEqual(detail, "active_verified")

            committed = simulate_ack_boot_ok(nor)
            self.assertEqual(committed["active_slot"], 1)
            self.assertEqual(committed["last_good_slot"], 1)
            self.assertEqual(committed["boot_ok"], 1)
            self.assertEqual(committed["tries_remaining"], 3)

        # Scenario 2: Failed B boot x3 (tries 3->2->1->0) auto-reverts to Slot A
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ota_fail"
            ab.build_ab_images(
                out,
                active_slot=1,
                sequence=5,
                tries=3,
                boot_ok=0,
                last_good_slot=0,
                rollback_counter=2,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())
            ea_off, ea_size = ab.PARTITION_MAP["env_meta_a"]
            eb_off, eb_size = ab.PARTITION_MAP["env_meta_b"]

            for expected_tries_after in (2, 1, 0):
                target, slot, _ = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY)
                self.assertEqual(target, "boot_nor_b")
                self.assertEqual(slot, 1)
                _, rec = ab.select_valid_env_meta(
                    bytes(nor[ea_off : ea_off + ea_size]),
                    bytes(nor[eb_off : eb_off + eb_size]),
                )
                self.assertEqual(rec["tries_remaining"], expected_tries_after)
                self.assertEqual(rec["boot_ok"], 0)

            # 4th boot sees tries==0 & boot_ok==0 -> auto-reverts to Slot A
            target, slot, detail = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY)
            self.assertEqual(target, "boot_nor_a")
            self.assertEqual(slot, 0)
            self.assertEqual(detail, "auto_reverted_to_last_good")
            _, final_rec = ab.select_valid_env_meta(
                bytes(nor[ea_off : ea_off + ea_size]),
                bytes(nor[eb_off : eb_off + eb_size]),
            )
            self.assertEqual(final_rec["active_slot"], 0)
            self.assertEqual(final_rec["boot_ok"], 1)
            self.assertEqual(final_rec["tries_remaining"], 3)

    def test_corrupted_slots_and_emmc_leave_u24_recovery_bootable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "recovery"
            manifest = ab.build_ab_images(
                out,
                active_slot=0,
                rollback_counter=3,
                tamper_slot_a=True,
                tamper_slot_b=True,
            )
            nor = bytearray((out / "u24-nor.bin").read_bytes())

            # Simulate corrupted eMMC rootfs as well
            corrupt_root_a = bytearray((out / "root_a.img").read_bytes())
            corrupt_root_a[123] ^= 0xFF
            tree_a = (out / "root_a.verity").read_bytes()
            self.assertFalse(
                ab.verify_dm_verity_tree(
                    bytes(corrupt_root_a),
                    tree_a,
                    manifest["dm_verity"]["root_a"]["root_hash"],
                )
            )

            # Both NOR boot slots fail, recovery in U24 still verifies and boots!
            target, slot, detail = simulate_boot_step(nor, ab.DEFAULT_TEST_KEY)
            self.assertEqual(target, "recovery")
            self.assertEqual(slot, -1)
            self.assertEqual(detail, "recovery_verified")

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
            for name in files1:
                b1 = (dir1 / name).read_bytes()
                b2 = (dir2 / name).read_bytes()
                self.assertEqual(b1, b2, f"non-deterministic artifact: {name}")

            # Verify u24-nor.bin exact size and erased trailing bytes in tropic01_nv_reserved
            nor = (dir1 / "u24-nor.bin").read_bytes()
            self.assertEqual(len(nor), 33_554_432)
            nv_off, nv_size = ab.PARTITION_MAP["tropic01_nv_reserved"]
            self.assertEqual(nor[nv_off : nv_off + nv_size], b"\xff" * nv_size)

            # Verify boot_nor_b verifies with custom key and rejects default key
            b_off, b_size = ab.PARTITION_MAP["boot_nor_b"]
            ok_custom, reason_c, _ = ab.verify_opbn_region(
                nor[b_off : b_off + b_size], 1, 4, key=bytes.fromhex(custom_key)
            )
            self.assertTrue(ok_custom, reason_c)
            ok_def, reason_d, _ = ab.verify_opbn_region(
                nor[b_off : b_off + b_size], 1, 4, key=ab.DEFAULT_TEST_KEY
            )
            self.assertFalse(ok_def)
            self.assertEqual(reason_d, "bad_signature")


if __name__ == "__main__":
    unittest.main(verbosity=2)
