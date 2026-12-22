#!/usr/bin/env python3
"""Deterministic U24 (32 MiB W25Q256JWEIQ) SPI NOR + dm-verity A/B image builder.

Pure Python 3 standard library only (zero external dependencies).
Matches firmware/ec C11 binary contracts byte-for-byte:
  - U24 32 MiB (33,554,432 B) 64 KiB-aligned partition map
  - OPBN 128-byte LE boot_nor header + mock TROPIC01 SHA-256 test signature
  - OPEM 64-byte LE env_meta record (IEEE CRC-32 + SHA-256)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path
from typing import Any

# Exact U24 SPI NOR constants (32 MiB, 64 KiB erase block)
U24_TOTAL_BYTES = 33_554_432
U24_ERASE_BLOCK = 65_536
NOR_ERASED_BYTE = 0xFF

PARTITIONS: list[tuple[str, int, int]] = [
    ("nor_header", 0x00000000, 65_536),
    ("boot_nor_a", 0x00010000, 4_194_304),
    ("boot_nor_b", 0x00410000, 4_194_304),
    ("recovery", 0x00810000, 24_117_248),
    ("env_meta_a", 0x01F10000, 262_144),
    ("env_meta_b", 0x01F50000, 262_144),
    ("tropic01_nv_reserved", 0x01F90000, 458_752),
]
PARTITION_MAP: dict[str, tuple[int, int]] = {
    name: (offset, size) for name, offset, size in PARTITIONS
}

# Budgets
BOOT_NOR_MAX_BYTES = 4 * 1024 * 1024
RECOVERY_MAX_BYTES = 23 * 1024 * 1024

# OPBN 128-byte LE boot_nor header
OPBN_MAGIC = b"OPBN"
OPBN_MAGIC_U32_LE = 0x4E42504F
OPBN_HEADER_VERSION = 1
OPBN_HEADER_SIZE = 128
OPBN_STRUCT = struct.Struct("<4sIIIII32s64s8s")
FLAG_NORMAL = 0
FLAG_RECOVERY = 1

# OPEM 64-byte LE env_meta record
OPEM_MAGIC = b"OPEM"
OPEM_MAGIC_U32_LE = 0x4D45504F
OPEM_RECORD_SIZE = 64
OPEM_STRUCT = struct.Struct("<4sIIIIIII32s")
MAX_TRIES = 3

# dm-verity constants
VERITY_BLOCK_SIZE = 4096
VERITY_DIGEST_SIZE = 32
DEFAULT_VERITY_SALT = hashlib.sha256(b"openphone-revb-dm-verity-salt-v1").digest()

# Default mock TROPIC01 test key (shared byte-for-byte with C11 firmware/ec)
DEFAULT_TEST_KEY_SEED = b"openphone-revb-test-rot-key-v1"
DEFAULT_TEST_KEY = hashlib.sha256(DEFAULT_TEST_KEY_SEED).digest()

# Fixed deterministic metadata
FIXED_BUILD_EPOCH = 1766400000  # 2025-12-22T10:40:00Z
DEFAULT_ROOT_IMAGE_BLOCKS = 64  # 256 KiB synthetic rootfs per slot (4096 B blocks)

LAYOUT_JSON_PATH = Path(__file__).resolve().parent / "flash_layout.json"


def sha256_bytes(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_key_hex(key_hex: str | None) -> bytes:
    if key_hex is None:
        return DEFAULT_TEST_KEY
    cleaned = key_hex.strip().lower()
    if len(cleaned) != 64:
        raise ValueError(f"--key-hex must be exactly 64 hex chars (32 bytes), got {len(cleaned)}")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError(f"invalid --key-hex: {exc}") from exc


def mock_tropic01_sign(key: bytes, header_56: bytes) -> bytes:
    """Shared mock TROPIC01 signature over bytes [0..56] of an OPBN header (or digest blob)."""
    if len(key) != 32:
        raise ValueError(f"key must be 32 bytes, got {len(key)}")
    if len(header_56) != 56:
        raise ValueError(f"header_56 must be 56 bytes, got {len(header_56)}")
    part0 = hashlib.sha256(key + header_56).digest()
    part1 = hashlib.sha256(key + b"\x01" + header_56).digest()
    return part0 + part1


def mock_tropic01_verify(key: bytes, header_56: bytes, sig: bytes) -> bool:
    if len(key) != 32 or len(header_56) != 56 or len(sig) != 64:
        return False
    expected = mock_tropic01_sign(key, header_56)
    return sig == expected


def pack_opbn_header(
    slot_id: int,
    rollback_counter: int,
    payload: bytes,
    flags: int = FLAG_NORMAL,
    key: bytes = DEFAULT_TEST_KEY,
    max_payload_size: int = BOOT_NOR_MAX_BYTES - OPBN_HEADER_SIZE,
) -> bytes:
    if slot_id not in (0, 1):
        raise ValueError(f"slot_id must be 0 or 1, got {slot_id}")
    if rollback_counter < 1:
        raise ValueError(f"rollback_counter must be >= 1, got {rollback_counter}")
    payload_size = len(payload)
    if payload_size <= 0 or payload_size > max_payload_size:
        raise ValueError(
            f"payload_size {payload_size} out of range (1..{max_payload_size})"
        )
    digest = sha256_bytes(payload)
    header_56 = struct.pack(
        "<4sIIIII32s",
        OPBN_MAGIC,
        OPBN_HEADER_VERSION,
        slot_id,
        rollback_counter,
        payload_size,
        flags,
        digest,
    )
    assert len(header_56) == 56
    sig = mock_tropic01_sign(key, header_56)
    header = OPBN_STRUCT.pack(
        OPBN_MAGIC,
        OPBN_HEADER_VERSION,
        slot_id,
        rollback_counter,
        payload_size,
        flags,
        digest,
        sig,
        b"\x00" * 8,
    )
    assert len(header) == OPBN_HEADER_SIZE
    return header


def unpack_opbn_header(raw: bytes) -> dict[str, Any]:
    if len(raw) < OPBN_HEADER_SIZE:
        raise ValueError(f"OPBN header truncated: {len(raw)} < {OPBN_HEADER_SIZE}")
    magic, version, slot_id, rollback_counter, payload_size, flags, digest, sig, reserved = (
        OPBN_STRUCT.unpack(raw[:OPBN_HEADER_SIZE])
    )
    return {
        "magic": magic,
        "header_version": version,
        "slot_id": slot_id,
        "rollback_counter": rollback_counter,
        "payload_size": payload_size,
        "flags": flags,
        "payload_sha256": digest,
        "tropic01_sig": sig,
        "reserved": reserved,
        "header_56": raw[:56],
    }


def verify_opbn_region(
    region: bytes,
    expected_slot_id: int | None,
    min_rollback_counter: int,
    key: bytes = DEFAULT_TEST_KEY,
    expect_recovery: bool = False,
) -> tuple[bool, str, dict[str, Any] | None]:
    if len(region) < OPBN_HEADER_SIZE:
        return False, "region_too_small", None
    hdr = unpack_opbn_header(region[:OPBN_HEADER_SIZE])
    if hdr["magic"] != OPBN_MAGIC:
        return False, "bad_magic", hdr
    if hdr["header_version"] != OPBN_HEADER_VERSION:
        return False, "bad_header_version", hdr
    if expected_slot_id is not None and hdr["slot_id"] != expected_slot_id:
        return False, "slot_id_mismatch", hdr
    if hdr["slot_id"] not in (0, 1):
        return False, "invalid_slot_id", hdr
    if hdr["rollback_counter"] < 1:
        return False, "invalid_rollback_counter", hdr
    if hdr["rollback_counter"] < min_rollback_counter:
        return False, "rollback_rejected", hdr
    is_recovery = bool(hdr["flags"] & FLAG_RECOVERY)
    if is_recovery != expect_recovery:
        return False, "flags_mismatch", hdr
    if hdr["reserved"] != b"\x00" * 8:
        return False, "nonzero_reserved", hdr
    max_payload = len(region) - OPBN_HEADER_SIZE
    payload_size = hdr["payload_size"]
    if payload_size <= 0 or payload_size > max_payload:
        return False, "payload_size_out_of_range", hdr
    if not mock_tropic01_verify(key, hdr["header_56"], hdr["tropic01_sig"]):
        return False, "bad_signature", hdr
    payload = region[OPBN_HEADER_SIZE : OPBN_HEADER_SIZE + payload_size]
    if sha256_bytes(payload) != hdr["payload_sha256"]:
        return False, "payload_sha256_mismatch", hdr
    return True, "ok", hdr


def pack_opem_record(
    sequence: int,
    active_slot: int,
    tries_remaining: int,
    boot_ok: int,
    min_rollback_counter: int,
    last_good_slot: int,
) -> bytes:
    if active_slot not in (0, 1):
        raise ValueError(f"active_slot must be 0 or 1, got {active_slot}")
    if last_good_slot not in (0, 1):
        raise ValueError(f"last_good_slot must be 0 or 1, got {last_good_slot}")
    if not (0 <= tries_remaining <= MAX_TRIES):
        raise ValueError(f"tries_remaining must be 0..{MAX_TRIES}, got {tries_remaining}")
    if boot_ok not in (0, 1):
        raise ValueError(f"boot_ok must be 0 or 1, got {boot_ok}")
    if min_rollback_counter < 1:
        raise ValueError(f"min_rollback_counter must be >= 1, got {min_rollback_counter}")
    if sequence < 0:
        raise ValueError(f"sequence must be >= 0, got {sequence}")
    prefix_28 = struct.pack(
        "<4sIIIIII",
        OPEM_MAGIC,
        sequence,
        active_slot,
        tries_remaining,
        boot_ok,
        min_rollback_counter,
        last_good_slot,
    )
    assert len(prefix_28) == 28
    crc = zlib.crc32(prefix_28) & 0xFFFFFFFF
    prefix_32 = prefix_28 + struct.pack("<I", crc)
    rec_hash = sha256_bytes(prefix_32)
    rec = prefix_32 + rec_hash
    assert len(rec) == OPEM_RECORD_SIZE
    return rec


def unpack_opem_record(raw: bytes) -> dict[str, Any]:
    if len(raw) < OPEM_RECORD_SIZE:
        raise ValueError(f"OPEM record truncated: {len(raw)} < {OPEM_RECORD_SIZE}")
    (
        magic,
        sequence,
        active_slot,
        tries_remaining,
        boot_ok,
        min_rollback_counter,
        last_good_slot,
        header_crc32,
        record_sha256,
    ) = OPEM_STRUCT.unpack(raw[:OPEM_RECORD_SIZE])
    return {
        "magic": magic,
        "sequence": sequence,
        "active_slot": active_slot,
        "tries_remaining": tries_remaining,
        "boot_ok": boot_ok,
        "min_rollback_counter": min_rollback_counter,
        "last_good_slot": last_good_slot,
        "header_crc32": header_crc32,
        "record_sha256": record_sha256,
    }


def verify_opem_record(raw: bytes) -> tuple[bool, str, dict[str, Any] | None]:
    if len(raw) < OPEM_RECORD_SIZE:
        return False, "record_too_small", None
    rec = unpack_opem_record(raw[:OPEM_RECORD_SIZE])
    if rec["magic"] != OPEM_MAGIC:
        return False, "bad_magic", rec
    if rec["active_slot"] not in (0, 1):
        return False, "invalid_active_slot", rec
    if rec["last_good_slot"] not in (0, 1):
        return False, "invalid_last_good_slot", rec
    if rec["tries_remaining"] > MAX_TRIES:
        return False, "invalid_tries_remaining", rec
    if rec["boot_ok"] not in (0, 1):
        return False, "invalid_boot_ok", rec
    if rec["min_rollback_counter"] < 1:
        return False, "invalid_min_rollback_counter", rec
    expected_crc = zlib.crc32(raw[:28]) & 0xFFFFFFFF
    if rec["header_crc32"] != expected_crc:
        return False, "bad_crc32", rec
    expected_sha = sha256_bytes(raw[:32])
    if rec["record_sha256"] != expected_sha:
        return False, "bad_sha256", rec
    return True, "ok", rec


def select_valid_env_meta(env_a: bytes, env_b: bytes) -> tuple[str, dict[str, Any]]:
    """Select the valid OPEM record with highest sequence (failover if one copy is corrupt)."""
    ok_a, reason_a, rec_a = verify_opem_record(env_a)
    ok_b, reason_b, rec_b = verify_opem_record(env_b)
    if ok_a and ok_b:
        assert rec_a is not None and rec_b is not None
        if rec_b["sequence"] > rec_a["sequence"]:
            return "env_meta_b", rec_b
        return "env_meta_a", rec_a
    if ok_a:
        assert rec_a is not None
        return "env_meta_a", rec_a
    if ok_b:
        assert rec_b is not None
        return "env_meta_b", rec_b
    raise RuntimeError(f"both env_meta copies invalid (a={reason_a}, b={reason_b})")


def build_dm_verity_tree(
    data: bytes,
    salt: bytes = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
) -> tuple[bytes, str, list[int]]:
    """Build a standard 4096 B-block salted SHA-256 dm-verity Merkle tree.

    Returns (tree_bytes_level_0_to_root, root_hash_hex, level_block_counts).
    """
    if block_size != VERITY_BLOCK_SIZE:
        raise ValueError(f"block_size must be {VERITY_BLOCK_SIZE}, got {block_size}")
    if len(data) == 0:
        raise ValueError("data image must be non-empty")
    if len(data) % block_size != 0:
        pad = block_size - (len(data) % block_size)
        data = data + (b"\x00" * pad)

    hashes_per_block = block_size // VERITY_DIGEST_SIZE  # 128

    def hash_level(level_data: bytes) -> tuple[bytes, bytes]:
        num_blocks = len(level_data) // block_size
        digests = bytearray()
        for idx in range(num_blocks):
            blk = level_data[idx * block_size : (idx + 1) * block_size]
            digests.extend(hashlib.sha256(salt + blk).digest())
        if len(digests) % block_size != 0:
            digests.extend(b"\x00" * (block_size - (len(digests) % block_size)))
        return bytes(digests), hashlib.sha256(salt + bytes(digests[:block_size])).digest()

    levels: list[bytes] = []
    level_counts: list[int] = []
    current = data
    while True:
        num_blocks = len(current) // block_size
        if num_blocks <= 1:
            root_hash = hashlib.sha256(salt + current[:block_size]).digest()
            break
        next_level, root_hash = hash_level(current)
        levels.append(next_level)
        level_counts.append(len(next_level) // block_size)
        if len(next_level) // block_size == 1:
            root_hash = hashlib.sha256(salt + next_level[:block_size]).digest()
            break
        current = next_level
        if len(current) // block_size > num_blocks:
            raise RuntimeError("Merkle tree failed to converge")
        _ = hashes_per_block

    tree_bytes = b"".join(levels)
    return tree_bytes, root_hash.hex(), level_counts


def verify_dm_verity_tree(
    data: bytes,
    tree_bytes: bytes,
    expected_root_hash_hex: str,
    salt: bytes = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
) -> bool:
    """Recompute the Merkle tree and verify both tree bytes and root hash match."""
    rebuilt_tree, rebuilt_root, _ = build_dm_verity_tree(data, salt=salt, block_size=block_size)
    return rebuilt_tree == tree_bytes and rebuilt_root == expected_root_hash_hex


def make_deterministic_payload(label: str, size_bytes: int) -> bytes:
    """Generate a reproducible non-trivial payload using chained SHA-256 blocks."""
    out = bytearray()
    header = f"OPENPHONE_V1_REVB_PAYLOAD:{label}:EPOCH={FIXED_BUILD_EPOCH}\n".encode("ascii")
    out.extend(header)
    counter = 0
    while len(out) < size_bytes:
        chunk = hashlib.sha256(f"{label}:{counter}:{FIXED_BUILD_EPOCH}".encode("ascii")).digest()
        out.extend(chunk)
        counter += 1
    return bytes(out[:size_bytes])


def make_deterministic_rootfs(slot_name: str, blocks: int = DEFAULT_ROOT_IMAGE_BLOCKS) -> bytes:
    total = blocks * VERITY_BLOCK_SIZE
    return make_deterministic_payload(f"pmos-root-{slot_name}-squashfs-stub", total)


def build_nor_header_bytes() -> bytes:
    header_obj = {
        "format": "openphone-u24-nor-dir-v1",
        "total_bytes": U24_TOTAL_BYTES,
        "erase_block_bytes": U24_ERASE_BLOCK,
        "build_epoch": FIXED_BUILD_EPOCH,
        "partitions": [
            {"name": name, "offset": off, "size": size}
            for name, off, size in PARTITIONS
        ],
    }
    raw = (json.dumps(header_obj, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if len(raw) > PARTITION_MAP["nor_header"][1]:
        raise ValueError("nor_header JSON exceeds 64 KiB partition")
    return raw


def build_fit_manifest(
    slot_name: str,
    slot_id: int,
    rollback_counter: int,
    root_hash_hex: str,
    key: bytes,
) -> dict[str, Any]:
    kernel_digest = sha256_hex(f"openphone-kernel-rk3588s-{slot_name}-{FIXED_BUILD_EPOCH}".encode("ascii"))
    dtb_digest = sha256_hex(f"rk3588s-openphone-revb.dtb-{slot_name}-{FIXED_BUILD_EPOCH}".encode("ascii"))
    initramfs_digest = sha256_hex(f"openphone-initramfs-{slot_name}-{FIXED_BUILD_EPOCH}".encode("ascii"))
    fit_core = {
        "schema_version": "1.0",
        "format": "openphone-fit-manifest-v1",
        "slot": slot_name,
        "slot_id": slot_id,
        "rollback_counter": rollback_counter,
        "build_epoch": FIXED_BUILD_EPOCH,
        "dtb": "rk3588s-openphone-revb.dtb",
        "console": "ttyS2,1500000n8",
        "images": {
            "kernel": {"algo": "sha256", "sha256": kernel_digest},
            "fdt": {"algo": "sha256", "sha256": dtb_digest},
            "initramfs": {"algo": "sha256", "sha256": initramfs_digest},
        },
        "dm_verity": {
            "hash_algorithm": "sha256",
            "data_block_size_bytes": VERITY_BLOCK_SIZE,
            "hash_block_size_bytes": VERITY_BLOCK_SIZE,
            "salt_hex": DEFAULT_VERITY_SALT.hex(),
            "root_hash": root_hash_hex,
        },
    }
    canonical = json.dumps(fit_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest_32 = sha256_bytes(canonical)
    # Construct 56-byte signing input: magic(4) + ver(4) + slot_id(4) + rollback(4) + pad(8) + digest(32)
    sig_input_56 = struct.pack(
        "<4sIIII4s32s",
        b"OPFT",
        1,
        slot_id,
        rollback_counter,
        0,
        b"\x00" * 4,
        digest_32,
    )
    assert len(sig_input_56) == 56
    sig = mock_tropic01_sign(key, sig_input_56)
    return {
        **fit_core,
        "signature": {
            "scheme": "mock-tropic01-sha256-v1",
            "manifest_sha256": digest_32.hex(),
            "sig_hex": sig.hex(),
            "note": "Pre-fab deterministic test signature; real hardware uses U2 TROPIC01 EdDSA key enrolled by user.",
        },
    }


def build_userdata_luks2_policy() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "partition": "userdata",
        "cipher": "aes-xts-plain64",
        "key_size_bits": 512,
        "luks_version": 2,
        "kdf": {
            "type": "argon2id",
            "memory_kib": 131072,
            "iterations": 4,
            "parallel": 4,
        },
        "key_sealing": {
            "primary_factor": "TROPIC01 hardware-bound secret (U2)",
            "secondary_factor": "User PIN / passphrase (interactive initramfs prompt)",
            "recovery_factor": "User-printed 24-word recovery passphrase",
            "vendor_escrow": False,
            "requires_physical_presence_for_reenroll": True,
        },
        "keyslots": {
            "slot_0": "TROPIC01 + user PIN/passphrase (normal boot)",
            "slot_1": "Offline recovery passphrase (break-glass)",
        },
    }


def write_json(path: Path, obj: dict[str, Any]) -> bytes:
    raw = (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def build_ab_images(
    out_dir: Path,
    *,
    active_slot: int = 0,
    rollback_counter: int = 1,
    slot_a_rollback_counter: int | None = None,
    slot_b_rollback_counter: int | None = None,
    min_rollback_counter: int | None = None,
    sequence: int = 1,
    tries: int = 3,
    boot_ok: int = 1,
    last_good_slot: int = 0,
    key: bytes = DEFAULT_TEST_KEY,
    tamper_slot_a: bool = False,
    tamper_slot_b: bool = False,
    corrupt_env_a: bool = False,
    boot_nor_payload_bytes: int = 65_536,
    recovery_payload_bytes: int = 131_072,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rb_a = slot_a_rollback_counter if slot_a_rollback_counter is not None else rollback_counter
    rb_b = slot_b_rollback_counter if slot_b_rollback_counter is not None else rollback_counter
    min_rb = min_rollback_counter if min_rollback_counter is not None else rollback_counter

    # Start with erased 0xFF 32 MiB NOR image
    nor = bytearray([NOR_ERASED_BYTE]) * U24_TOTAL_BYTES

    # 1. nor_header
    nor_hdr_off, _ = PARTITION_MAP["nor_header"]
    nor_hdr_bytes = build_nor_header_bytes()
    nor[nor_hdr_off : nor_hdr_off + len(nor_hdr_bytes)] = nor_hdr_bytes

    # 2. boot_nor_a
    a_off, a_size = PARTITION_MAP["boot_nor_a"]
    payload_a = make_deterministic_payload("boot_nor_a", boot_nor_payload_bytes)
    hdr_a = pack_opbn_header(0, rb_a, payload_a, flags=FLAG_NORMAL, key=key, max_payload_size=a_size - OPBN_HEADER_SIZE)
    nor[a_off : a_off + OPBN_HEADER_SIZE] = hdr_a
    nor[a_off + OPBN_HEADER_SIZE : a_off + OPBN_HEADER_SIZE + len(payload_a)] = payload_a
    if tamper_slot_a:
        nor[a_off + OPBN_HEADER_SIZE + 16] ^= 0x5A

    # 3. boot_nor_b
    b_off, b_size = PARTITION_MAP["boot_nor_b"]
    payload_b = make_deterministic_payload("boot_nor_b", boot_nor_payload_bytes)
    hdr_b = pack_opbn_header(1, rb_b, payload_b, flags=FLAG_NORMAL, key=key, max_payload_size=b_size - OPBN_HEADER_SIZE)
    nor[b_off : b_off + OPBN_HEADER_SIZE] = hdr_b
    nor[b_off + OPBN_HEADER_SIZE : b_off + OPBN_HEADER_SIZE + len(payload_b)] = payload_b
    if tamper_slot_b:
        nor[b_off + OPBN_HEADER_SIZE + 16] ^= 0xA5

    # 4. recovery (flags bit 0 = 1)
    r_off, r_size = PARTITION_MAP["recovery"]
    payload_r = make_deterministic_payload("recovery-alpine-initramfs", recovery_payload_bytes)
    hdr_r = pack_opbn_header(0, rb_a, payload_r, flags=FLAG_RECOVERY, key=key, max_payload_size=r_size - OPBN_HEADER_SIZE)
    nor[r_off : r_off + OPBN_HEADER_SIZE] = hdr_r
    nor[r_off + OPBN_HEADER_SIZE : r_off + OPBN_HEADER_SIZE + len(payload_r)] = payload_r

    # 5. env_meta_a and env_meta_b (redundant copies)
    env_rec = pack_opem_record(
        sequence=sequence,
        active_slot=active_slot,
        tries_remaining=tries,
        boot_ok=boot_ok,
        min_rollback_counter=min_rb,
        last_good_slot=last_good_slot,
    )
    ea_off, _ = PARTITION_MAP["env_meta_a"]
    eb_off, _ = PARTITION_MAP["env_meta_b"]
    nor[ea_off : ea_off + OPEM_RECORD_SIZE] = env_rec
    nor[eb_off : eb_off + OPEM_RECORD_SIZE] = env_rec
    if corrupt_env_a:
        nor[ea_off + 12] ^= 0xFF

    assert len(nor) == U24_TOTAL_BYTES
    nor_bytes = bytes(nor)
    (out_dir / "u24-nor.bin").write_bytes(nor_bytes)

    # 6. Synthetic root_a / root_b + dm-verity Merkle trees
    root_a = make_deterministic_rootfs("a")
    root_b = make_deterministic_rootfs("b")
    tree_a, root_hash_a, levels_a = build_dm_verity_tree(root_a)
    tree_b, root_hash_b, levels_b = build_dm_verity_tree(root_b)
    (out_dir / "root_a.img").write_bytes(root_a)
    (out_dir / "root_b.img").write_bytes(root_b)
    (out_dir / "root_a.verity").write_bytes(tree_a)
    (out_dir / "root_b.verity").write_bytes(tree_b)

    # 7. Signed FIT-style manifest for boot_a
    fit_a = build_fit_manifest("boot_a", 0, rb_a, root_hash_a, key)
    fit_a_bytes = write_json(out_dir / "boot_a.fit-manifest.json", fit_a)

    # 8. LUKS2 userdata sealing policy descriptor
    luks_policy = build_userdata_luks2_policy()
    luks_bytes = write_json(out_dir / "userdata-luks2-policy.json", luks_policy)

    # 9. Summary ab-manifest.json with digests and headroom checks
    boot_nor_used_a = OPBN_HEADER_SIZE + len(payload_a)
    boot_nor_used_b = OPBN_HEADER_SIZE + len(payload_b)
    recovery_used = OPBN_HEADER_SIZE + len(payload_r)
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "format": "openphone-ab-manifest-v1",
        "build_epoch": FIXED_BUILD_EPOCH,
        "u24_size_bytes": len(nor_bytes),
        "u24_layout_file": "flash_layout.json",
        "key_fingerprint_sha256": sha256_hex(key),
        "tamper_flags": {
            "tamper_slot_a": tamper_slot_a,
            "tamper_slot_b": tamper_slot_b,
            "corrupt_env_a": corrupt_env_a,
        },
        "env_meta": {
            "sequence": sequence,
            "active_slot": active_slot,
            "tries_remaining": tries,
            "boot_ok": boot_ok,
            "min_rollback_counter": min_rb,
            "last_good_slot": last_good_slot,
        },
        "headroom": {
            "boot_nor_a_used_bytes": boot_nor_used_a,
            "boot_nor_a_limit_bytes": BOOT_NOR_MAX_BYTES,
            "boot_nor_a_headroom_bytes": BOOT_NOR_MAX_BYTES - boot_nor_used_a,
            "boot_nor_b_used_bytes": boot_nor_used_b,
            "boot_nor_b_limit_bytes": BOOT_NOR_MAX_BYTES,
            "boot_nor_b_headroom_bytes": BOOT_NOR_MAX_BYTES - boot_nor_used_b,
            "recovery_used_bytes": recovery_used,
            "recovery_limit_bytes": RECOVERY_MAX_BYTES,
            "recovery_headroom_bytes": RECOVERY_MAX_BYTES - recovery_used,
        },
        "dm_verity": {
            "block_size_bytes": VERITY_BLOCK_SIZE,
            "salt_hex": DEFAULT_VERITY_SALT.hex(),
            "root_a": {
                "data_size_bytes": len(root_a),
                "tree_size_bytes": len(tree_a),
                "level_blocks": levels_a,
                "root_hash": root_hash_a,
            },
            "root_b": {
                "data_size_bytes": len(root_b),
                "tree_size_bytes": len(tree_b),
                "level_blocks": levels_b,
                "root_hash": root_hash_b,
            },
        },
        "artifacts": {
            "u24-nor.bin": {"size_bytes": len(nor_bytes), "sha256": sha256_hex(nor_bytes)},
            "root_a.img": {"size_bytes": len(root_a), "sha256": sha256_hex(root_a)},
            "root_b.img": {"size_bytes": len(root_b), "sha256": sha256_hex(root_b)},
            "root_a.verity": {"size_bytes": len(tree_a), "sha256": sha256_hex(tree_a)},
            "root_b.verity": {"size_bytes": len(tree_b), "sha256": sha256_hex(tree_b)},
            "boot_a.fit-manifest.json": {"size_bytes": len(fit_a_bytes), "sha256": sha256_hex(fit_a_bytes)},
            "userdata-luks2-policy.json": {"size_bytes": len(luks_bytes), "sha256": sha256_hex(luks_bytes)},
        },
    }
    write_json(out_dir / "ab-manifest.json", manifest)
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Build deterministic 32 MiB U24 NOR + dm-verity A/B images."
    )
    ap.add_argument("--out-dir", required=True, type=Path, help="Output directory for generated artifacts.")
    ap.add_argument("--active-slot", type=int, choices=(0, 1), default=0, help="Active slot (0=A, 1=B).")
    ap.add_argument("--rollback-counter", type=int, default=1, help="Rollback counter for OPBN headers (>=1).")
    ap.add_argument("--slot-a-rollback-counter", type=int, default=None, help="Override rollback counter for Slot A.")
    ap.add_argument("--slot-b-rollback-counter", type=int, default=None, help="Override rollback counter for Slot B.")
    ap.add_argument("--min-rollback-counter", type=int, default=None, help="Minimum rollback counter in OPEM.")
    ap.add_argument("--sequence", type=int, default=1, help="Monotonic OPEM sequence number.")
    ap.add_argument("--tries", type=int, choices=(0, 1, 2, 3), default=3, help="Remaining boot attempts (0..3).")
    ap.add_argument("--boot-ok", type=int, choices=(0, 1), default=1, help="boot_ok flag (0=pending, 1=healthy).")
    ap.add_argument("--last-good-slot", type=int, choices=(0, 1), default=0, help="Last known good slot (0=A, 1=B).")
    ap.add_argument("--key-hex", type=str, default=None, help="64-hex mock TROPIC01 test key.")
    ap.add_argument("--tamper-slot-a", action="store_true", help="Flip 1 byte in boot_nor_a payload.")
    ap.add_argument("--tamper-slot-b", action="store_true", help="Flip 1 byte in boot_nor_b payload.")
    ap.add_argument("--corrupt-env-a", action="store_true", help="Corrupt env_meta_a to test failover to env_meta_b.")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        key = parse_key_hex(args.key_hex)
        manifest = build_ab_images(
            args.out_dir,
            active_slot=args.active_slot,
            rollback_counter=args.rollback_counter,
            slot_a_rollback_counter=args.slot_a_rollback_counter,
            slot_b_rollback_counter=args.slot_b_rollback_counter,
            min_rollback_counter=args.min_rollback_counter,
            sequence=args.sequence,
            tries=args.tries,
            boot_ok=args.boot_ok,
            last_good_slot=args.last_good_slot,
            key=key,
            tamper_slot_a=args.tamper_slot_a,
            tamper_slot_b=args.tamper_slot_b,
            corrupt_env_a=args.corrupt_env_a,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"[OK] Built U24 ({manifest['u24_size_bytes']} B) + dm-verity A/B artifacts in {args.out_dir}"
    )
    print(f"     u24-nor.bin sha256={manifest['artifacts']['u24-nor.bin']['sha256']}")
    print(f"     root_a verity={manifest['dm_verity']['root_a']['root_hash']}")
    print(f"     root_b verity={manifest['dm_verity']['root_b']['root_hash']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
