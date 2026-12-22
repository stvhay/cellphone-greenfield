#!/usr/bin/env python3
"""Deterministic U24 (32 MiB W25Q256JWEIQ) SPI NOR + dm-verity v1 A/B image builder.

Pure Python 3 standard library only (zero external dependencies).
Matches firmware/ec C11 Round-2 binary contracts byte-for-byte:
  - D1-R2 U24 32 MiB (33,554,432 B) 64 KiB-aligned partition map:
      boot_idb             @ 0x00000000 (512 KiB, OPBN slot_id=0 flags=2, RKNS @ 0x00008000)
      boot_nor_a           @ 0x00080000 (3.5 MiB, OPBN slot_id=0 flags=0)
      boot_nor_b           @ 0x00400000 (3.5 MiB, OPBN slot_id=1 flags=0)
      recovery             @ 0x00780000 (23.5 MiB, OPBN slot_id=0 flags=1)
      env_meta_a           @ 0x01F00000 (256 KiB, OPEM 64 B LE)
      env_meta_b           @ 0x01F40000 (256 KiB, OPEM 64 B LE)
      tropic01_nv_reserved @ 0x01F80000 (512 KiB)
  - D2-R2 / D3-R2 strict OPBN & OPEM validation parity
  - Linux dm-verity v1 4096 B superblock + top-down (root-first, leaf-last) Merkle tree
  - Signed Slot A & Slot B FIT manifests + initramfs-baked verity-roots.env
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import struct
import sys
import zlib
from pathlib import Path
from typing import Any

# Exact D1-R2 U24 SPI NOR constants (32 MiB, 64 KiB erase block)
U24_TOTAL_BYTES = 33_554_432
U24_ERASE_BLOCK = 65_536
NOR_ERASED_BYTE = 0xFF
UINT32_MAX = 0xFFFFFFFF

PARTITIONS: list[tuple[str, int, int]] = [
    ("boot_idb", 0x00000000, 524_288),
    ("boot_nor_a", 0x00080000, 3_670_016),
    ("boot_nor_b", 0x00400000, 3_670_016),
    ("recovery", 0x00780000, 24_641_536),
    ("env_meta_a", 0x01F00000, 262_144),
    ("env_meta_b", 0x01F40000, 262_144),
    ("tropic01_nv_reserved", 0x01F80000, 524_288),
]
PARTITION_MAP: dict[str, tuple[int, int]] = {
    name: (offset, size) for name, offset, size in PARTITIONS
}

# Region budgets (D1-R2)
BOOT_IDB_MAX_BYTES = 524_288        # 512 KiB
BOOT_NOR_MAX_BYTES = 3_670_016      # 3.5 MiB
RECOVERY_MAX_BYTES = 24_641_536     # 23.5 MiB

# RK3588S BootROM SPI NOR idblock scan offset (64 sectors * 512 B = 0x00008000)
IDB_RKNS_FILE_OFFSET = 0x00008000
IDB_RKNS_MAGIC = b"RKNS"

# OPBN 128-byte LE header
OPBN_MAGIC = b"OPBN"
OPBN_MAGIC_U32_LE = 0x4E42504F
OPBN_HEADER_VERSION = 1
OPBN_HEADER_SIZE = 128
OPBN_STRUCT = struct.Struct("<4sIIIII32s64s8s")
FLAG_NORMAL = 0
FLAG_RECOVERY = 1
FLAG_IDB = 2
VALID_OPBN_FLAGS = (FLAG_NORMAL, FLAG_RECOVERY, FLAG_IDB)

IDB_RKNS_PAYLOAD_OFFSET = IDB_RKNS_FILE_OFFSET - OPBN_HEADER_SIZE  # 0x7F80 (32,640 B)
IDB_MIN_PAYLOAD_BYTES = IDB_RKNS_PAYLOAD_OFFSET + len(IDB_RKNS_MAGIC)  # 32,644 B (covers 0x00008000..0x00008003)
IDB_MAX_PAYLOAD_BYTES = BOOT_IDB_MAX_BYTES - OPBN_HEADER_SIZE       # 524,160 B
NORMAL_MIN_PAYLOAD_BYTES = 1
NORMAL_MAX_PAYLOAD_BYTES = BOOT_NOR_MAX_BYTES - OPBN_HEADER_SIZE    # 3,669,888 B
RECOVERY_MIN_PAYLOAD_BYTES = 1
RECOVERY_MAX_PAYLOAD_BYTES = RECOVERY_MAX_BYTES - OPBN_HEADER_SIZE  # 24,641,408 B
DEFAULT_BOOT_IDB_PAYLOAD_BYTES = 65_536 - OPBN_HEADER_SIZE          # 65,408 B (total 64 KiB)

# OPEM 64-byte LE env_meta record
OPEM_MAGIC = b"OPEM"
OPEM_MAGIC_U32_LE = 0x4D45504F
OPEM_RECORD_SIZE = 64
OPEM_STRUCT = struct.Struct("<4sIIIIIII32s")
MAX_TRIES = 3

# Linux dm-verity v1 superblock + top-down hash tree constants
VERITY_BLOCK_SIZE = 4096
VERITY_DIGEST_SIZE = 32
VERITY_HASHES_PER_BLOCK = VERITY_BLOCK_SIZE // VERITY_DIGEST_SIZE  # 128
VERITY_SB_MAGIC = b"verity\x00\x00"
VERITY_SB_VERSION = 1
VERITY_HASH_TYPE = 1
VERITY_ALGORITHM_FIELD = b"sha256" + (b"\x00" * 26)
VERITY_SB_STRUCT = struct.Struct("<8sII16s32sIIQH6s256s168s")
VERITY_SB_STRUCT_SIZE = 512
VERITY_HASH_FORMAT = "dm-verity-v1-superblock"
VERITY_STORAGE_LAYOUT = "appended-gpt-partition"
ROOT_PARTITION_MAX_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB GPT root_a/root_b bound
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
    """Shared mock TROPIC01 signature over bytes [0..56] of an OPBN/OPFT header."""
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
    return hmac.compare_digest(sig, expected)


def region_max_payload_size(region_name: str) -> int:
    if region_name not in PARTITION_MAP:
        raise ValueError(f"unknown U24 partition: {region_name}")
    _, part_size = PARTITION_MAP[region_name]
    if part_size <= OPBN_HEADER_SIZE:
        raise ValueError(f"partition {region_name} too small for OPBN header")
    return part_size - OPBN_HEADER_SIZE


def opbn_payload_bounds(flags: int) -> tuple[int, int]:
    """Return (min_payload_bytes, max_payload_bytes) enforced for an OPBN flag value."""
    if flags == FLAG_NORMAL:
        return NORMAL_MIN_PAYLOAD_BYTES, NORMAL_MAX_PAYLOAD_BYTES
    if flags == FLAG_RECOVERY:
        return RECOVERY_MIN_PAYLOAD_BYTES, RECOVERY_MAX_PAYLOAD_BYTES
    if flags == FLAG_IDB:
        return IDB_MIN_PAYLOAD_BYTES, IDB_MAX_PAYLOAD_BYTES
    raise ValueError(f"flags must be one of {VALID_OPBN_FLAGS}, got {flags}")


def pack_opbn_header(
    slot_id: int,
    rollback_counter: int,
    payload: bytes,
    flags: int = FLAG_NORMAL,
    key: bytes = DEFAULT_TEST_KEY,
    max_payload_size: int | None = None,
) -> bytes:
    if flags not in VALID_OPBN_FLAGS:
        raise ValueError(f"flags must be one of {VALID_OPBN_FLAGS}, got {flags}")
    if slot_id not in (0, 1):
        raise ValueError(f"slot_id must be 0 or 1, got {slot_id}")
    if flags in (FLAG_RECOVERY, FLAG_IDB) and slot_id != 0:
        raise ValueError(f"flags={flags} requires slot_id=0, got {slot_id}")
    if rollback_counter < 1 or rollback_counter > UINT32_MAX:
        raise ValueError(f"rollback_counter must be in 1..{UINT32_MAX}, got {rollback_counter}")
    flag_min, flag_max = opbn_payload_bounds(flags)
    effective_max = flag_max if max_payload_size is None else min(flag_max, max_payload_size)
    payload_size = len(payload)
    if payload_size < flag_min or payload_size > effective_max:
        raise ValueError(
            f"payload_size {payload_size} out of range ({flag_min}..{effective_max}) for flags={flags}"
        )
    if flags == FLAG_IDB:
        rkns_slice = payload[IDB_RKNS_PAYLOAD_OFFSET : IDB_RKNS_PAYLOAD_OFFSET + len(IDB_RKNS_MAGIC)]
        if rkns_slice != IDB_RKNS_MAGIC:
            raise ValueError(
                f"boot_idb payload missing {IDB_RKNS_MAGIC!r} magic at file offset 0x{IDB_RKNS_FILE_OFFSET:08x}"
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
    if len(header_56) != 56:
        raise RuntimeError(f"internal error: header_56 len={len(header_56)}")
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
    if len(header) != OPBN_HEADER_SIZE:
        raise RuntimeError(f"internal error: header len={len(header)}")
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
    expect_idb: bool = False,
    expected_flags: int | None = None,
    max_payload_size: int | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    if min_rollback_counter < 1 or min_rollback_counter > UINT32_MAX:
        return False, "invalid_min_rollback_counter", None
    if expect_recovery and expect_idb:
        return False, "invalid_expected_flags", None
    if len(region) < OPBN_HEADER_SIZE:
        return False, "region_too_small", None
    hdr = unpack_opbn_header(region[:OPBN_HEADER_SIZE])
    if hdr["magic"] != OPBN_MAGIC:
        return False, "bad_magic", hdr
    if hdr["header_version"] != OPBN_HEADER_VERSION:
        return False, "bad_header_version", hdr
    if hdr["slot_id"] not in (0, 1):
        return False, "invalid_slot_id", hdr
    if expected_slot_id is not None and hdr["slot_id"] != expected_slot_id:
        return False, "slot_id_mismatch", hdr
    if hdr["flags"] not in VALID_OPBN_FLAGS:
        return False, "invalid_flags", hdr

    if expected_flags is not None:
        req_flags = expected_flags
    elif expect_idb:
        req_flags = FLAG_IDB
    elif expect_recovery:
        req_flags = FLAG_RECOVERY
    else:
        req_flags = FLAG_NORMAL

    if hdr["flags"] != req_flags:
        return False, "flags_mismatch", hdr
    if req_flags in (FLAG_RECOVERY, FLAG_IDB) and hdr["slot_id"] != 0:
        return False, "slot_id_mismatch", hdr
    if hdr["rollback_counter"] < 1:
        return False, "invalid_rollback_counter", hdr
    if hdr["rollback_counter"] < min_rollback_counter:
        return False, "rollback_rejected", hdr
    if hdr["reserved"] != b"\x00" * 8:
        return False, "nonzero_reserved", hdr

    flag_min, flag_max = opbn_payload_bounds(req_flags)
    region_payload_cap = len(region) - OPBN_HEADER_SIZE
    effective_cap = min(region_payload_cap, flag_max)
    if max_payload_size is not None:
        effective_cap = min(effective_cap, max_payload_size)
    payload_size = hdr["payload_size"]
    if payload_size < flag_min or payload_size > effective_cap:
        return False, "payload_size_out_of_range", hdr
    if not mock_tropic01_verify(key, hdr["header_56"], hdr["tropic01_sig"]):
        return False, "bad_signature", hdr
    payload = region[OPBN_HEADER_SIZE : OPBN_HEADER_SIZE + payload_size]
    if not hmac.compare_digest(sha256_bytes(payload), hdr["payload_sha256"]):
        return False, "payload_sha256_mismatch", hdr
    if req_flags == FLAG_IDB:
        rkns_slice = payload[IDB_RKNS_PAYLOAD_OFFSET : IDB_RKNS_PAYLOAD_OFFSET + len(IDB_RKNS_MAGIC)]
        if rkns_slice != IDB_RKNS_MAGIC:
            return False, "missing_rkns_magic", hdr
    return True, "ok", hdr


def increment_opem_sequence(sequence: int) -> int:
    """Strictly increment a 32-bit OPEM sequence counter, rejecting UINT32_MAX wrap."""
    if sequence < 0 or sequence > UINT32_MAX:
        raise ValueError(f"sequence out of uint32 range: {sequence}")
    if sequence == UINT32_MAX:
        raise OverflowError("OPEM sequence counter wrap at UINT32_MAX is forbidden")
    return sequence + 1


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
    if min_rollback_counter < 1 or min_rollback_counter > UINT32_MAX:
        raise ValueError(f"min_rollback_counter must be in 1..{UINT32_MAX}, got {min_rollback_counter}")
    if sequence < 0 or sequence > UINT32_MAX:
        raise ValueError(f"sequence must be in 0..{UINT32_MAX}, got {sequence}")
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
    if len(prefix_28) != 28:
        raise RuntimeError(f"internal error: prefix_28 len={len(prefix_28)}")
    crc = zlib.crc32(prefix_28) & 0xFFFFFFFF
    prefix_32 = prefix_28 + struct.pack("<I", crc)
    rec_hash = sha256_bytes(prefix_32)
    rec = prefix_32 + rec_hash
    if len(rec) != OPEM_RECORD_SIZE:
        raise RuntimeError(f"internal error: opem len={len(rec)}")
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
    if not hmac.compare_digest(rec["record_sha256"], expected_sha):
        return False, "bad_sha256", rec
    return True, "ok", rec


def select_valid_env_meta(env_a: bytes, env_b: bytes) -> tuple[str, dict[str, Any]]:
    """Select the valid OPEM record with highest sequence (failover if one copy is corrupt)."""
    ok_a, reason_a, rec_a = verify_opem_record(env_a)
    ok_b, reason_b, rec_b = verify_opem_record(env_b)
    if ok_a and ok_b:
        if rec_a is None or rec_b is None:
            raise RuntimeError("internal error: verified OPEM missing record")
        if rec_b["sequence"] > rec_a["sequence"]:
            return "env_meta_b", rec_b
        return "env_meta_a", rec_a
    if ok_a and rec_a is not None:
        return "env_meta_a", rec_a
    if ok_b and rec_b is not None:
        return "env_meta_b", rec_b
    raise RuntimeError(f"both env_meta copies invalid (a={reason_a}, b={reason_b})")


def derive_dm_verity_uuid(
    data_blocks: int,
    salt: bytes = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
) -> bytes:
    """Derive a deterministic RFC 4122 v5-shaped 16-byte UUID for the dm-verity superblock."""
    raw = bytearray(
        hashlib.sha256(
            b"openphone-dm-verity-uuid-v1:" + salt + struct.pack("<QI", data_blocks, block_size)
        ).digest()[:16]
    )
    raw[6] = (raw[6] & 0x0F) | 0x50
    raw[8] = (raw[8] & 0x3F) | 0x80
    return bytes(raw)


def pack_dm_verity_superblock(
    data_blocks: int,
    salt: bytes = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
    uuid_bytes: bytes | None = None,
) -> bytes:
    """Pack a Linux dm-verity v1 superblock padded to 4096 B (hash_block_size)."""
    if block_size != VERITY_BLOCK_SIZE:
        raise ValueError(f"block_size must be {VERITY_BLOCK_SIZE}, got {block_size}")
    if data_blocks < 1:
        raise ValueError(f"data_blocks must be >= 1, got {data_blocks}")
    if len(salt) > 256:
        raise ValueError(f"salt length {len(salt)} exceeds 256-byte superblock field")
    sb_uuid = uuid_bytes if uuid_bytes is not None else derive_dm_verity_uuid(data_blocks, salt, block_size)
    if len(sb_uuid) != 16:
        raise ValueError(f"uuid_bytes must be 16 bytes, got {len(sb_uuid)}")
    salt_padded = salt + (b"\x00" * (256 - len(salt)))
    sb_512 = VERITY_SB_STRUCT.pack(
        VERITY_SB_MAGIC,
        VERITY_SB_VERSION,
        VERITY_HASH_TYPE,
        sb_uuid,
        VERITY_ALGORITHM_FIELD,
        block_size,
        block_size,
        data_blocks,
        len(salt),
        b"\x00" * 6,
        salt_padded,
        b"\x00" * 168,
    )
    if len(sb_512) != VERITY_SB_STRUCT_SIZE:
        raise RuntimeError(f"internal error: verity superblock struct len={len(sb_512)}")
    return sb_512 + (b"\x00" * (block_size - VERITY_SB_STRUCT_SIZE))


def parse_dm_verity_superblock(raw_block: bytes) -> dict[str, Any]:
    """Unpack a 4096 B Linux dm-verity v1 superblock without mutating fields."""
    if len(raw_block) < VERITY_BLOCK_SIZE:
        raise ValueError(f"superblock truncated: {len(raw_block)} < {VERITY_BLOCK_SIZE}")
    (
        magic,
        version,
        hash_type,
        uuid_bytes,
        algorithm,
        data_block_size,
        hash_block_size,
        data_blocks,
        salt_size,
        pad1,
        salt_field,
        pad2,
    ) = VERITY_SB_STRUCT.unpack(raw_block[:VERITY_SB_STRUCT_SIZE])
    return {
        "magic": magic,
        "version": version,
        "hash_type": hash_type,
        "uuid": uuid_bytes,
        "algorithm": algorithm,
        "data_block_size": data_block_size,
        "hash_block_size": hash_block_size,
        "data_blocks": data_blocks,
        "salt_size": salt_size,
        "pad1": pad1,
        "salt_field": salt_field,
        "salt": salt_field[: min(salt_size, 256)],
        "pad2": pad2,
        "tail_pad": raw_block[VERITY_SB_STRUCT_SIZE:VERITY_BLOCK_SIZE],
    }


def compute_dm_verity_level_counts(
    data_blocks: int,
    block_size: int = VERITY_BLOCK_SIZE,
) -> list[int]:
    """Return bottom-up Merkle tree block counts matching Linux dm-verity-target.c.

    Exact Linux dm-verity parity:
      - data_blocks == 1  -> [] (0 tree levels; superblock only, root_hash = SHA256(salt || block_0))
      - data_blocks 2..128 -> [1]
      - data_blocks == 129 -> [2, 1]
      - data_blocks == 16385 -> [129, 2, 1]
    """
    if block_size != VERITY_BLOCK_SIZE:
        raise ValueError(f"block_size must be {VERITY_BLOCK_SIZE}, got {block_size}")
    if data_blocks < 1:
        raise ValueError(f"data_blocks must be >= 1, got {data_blocks}")
    hashes_per_block = block_size // VERITY_DIGEST_SIZE
    counts: list[int] = []
    n = data_blocks
    while n > 1:
        n = (n + hashes_per_block - 1) // hashes_per_block
        counts.append(n)
    return counts


def check_verity_partition_fit(
    data_blocks: int,
    block_size: int = VERITY_BLOCK_SIZE,
    max_partition_bytes: int = ROOT_PARTITION_MAX_BYTES,
) -> tuple[int, int, list[int]]:
    """Validate combined padded data + superblock + Merkle tree fits in the GPT root partition.

    Returns (hash_offset_bytes, combined_total_bytes, level_counts_bottom_up).
    """
    counts = compute_dm_verity_level_counts(data_blocks, block_size=block_size)
    data_bytes = data_blocks * block_size
    verity_bytes = (1 + sum(counts)) * block_size
    combined_bytes = data_bytes + verity_bytes
    if combined_bytes > max_partition_bytes:
        raise ValueError(
            f"combined dm-verity image ({combined_bytes} B = {data_bytes} B data + {verity_bytes} B metadata) "
            f"exceeds GPT partition limit ({max_partition_bytes} B)"
        )
    return data_bytes, combined_bytes, counts


def build_dm_verity_tree(
    data: bytes,
    salt: bytes = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
    uuid_bytes: bytes | None = None,
    max_partition_bytes: int = ROOT_PARTITION_MAX_BYTES,
) -> tuple[bytes, str, list[int]]:
    """Build a Linux dm-verity v1 superblock + top-down salted SHA-256 Merkle tree.

    Unified GPT-backed appended layout inside /dev/disk/by-partlabel/root_{a,b}:
      [4096-aligned padded root data] || [4096 B dm-verity v1 superblock @ hash_offset=data_bytes] || [top-down Merkle tree]

    Layout of returned verity_bytes (matches `veritysetup format` / `dm-verity-target.c`):
      - Block 0 [0 .. 4096):         dm-verity v1 4096 B superblock
      - Block 1+ [4096 .. ...):      Hash levels ordered HIGHEST-TO-LOWEST
                                     (root hash block FIRST at +4096, leaf level 0 LAST)

    Exact Linux dm-verity semantics:
      - When data_blocks == 1: 0 tree levels (levels = [], tree_bytes = b"", verity_bytes = 4096 B superblock only)
        and root_hash = SHA256(salt || data_block_0).
      - When data_blocks >= 2: 1+ tree levels ordered top-down, root_hash = SHA256(salt || root_hash_block).

    Returns:
      (verity_bytes, root_hash_hex, level_counts_bottom_up)
      where level_counts_bottom_up is [] for 1 block, [1] for 2..128, [2, 1] for 129, [129, 2, 1] for 16,385.
    """
    if block_size != VERITY_BLOCK_SIZE:
        raise ValueError(f"block_size must be {VERITY_BLOCK_SIZE}, got {block_size}")
    if len(data) == 0:
        raise ValueError("data image must be non-empty")
    if len(data) % block_size != 0:
        pad = block_size - (len(data) % block_size)
        data = data + (b"\x00" * pad)

    data_blocks = len(data) // block_size
    check_verity_partition_fit(data_blocks, block_size=block_size, max_partition_bytes=max_partition_bytes)

    superblock = pack_dm_verity_superblock(
        data_blocks=data_blocks,
        salt=salt,
        block_size=block_size,
        uuid_bytes=uuid_bytes,
    )

    if data_blocks == 1:
        root_hash = hashlib.sha256(salt + data[:block_size]).digest()
        return superblock, root_hash.hex(), []

    def build_next_level(lower_bytes: bytes) -> bytes:
        lower_blocks = len(lower_bytes) // block_size
        digests = bytearray()
        for idx in range(lower_blocks):
            blk = lower_bytes[idx * block_size : (idx + 1) * block_size]
            digests.extend(hashlib.sha256(salt + blk).digest())
        rem = len(digests) % block_size
        if rem != 0:
            digests.extend(b"\x00" * (block_size - rem))
        return bytes(digests)

    levels_bottom_up: list[bytes] = []
    current_level = build_next_level(data)
    levels_bottom_up.append(current_level)

    while (len(current_level) // block_size) > 1:
        next_level = build_next_level(current_level)
        if len(next_level) >= len(current_level):
            raise RuntimeError("dm-verity Merkle tree failed to converge")
        levels_bottom_up.append(next_level)
        current_level = next_level

    root_hash_block = levels_bottom_up[-1]
    if len(root_hash_block) != block_size:
        raise RuntimeError(f"internal error: top level has {len(root_hash_block)} B != {block_size}")
    root_hash = hashlib.sha256(salt + root_hash_block).digest()

    level_counts_bottom_up = [len(lvl) // block_size for lvl in levels_bottom_up]
    # Serialize HIGHEST-TO-LOWEST after the 4096 B superblock: root block FIRST, leaf level LAST.
    verity_bytes = superblock + b"".join(reversed(levels_bottom_up))
    return verity_bytes, root_hash.hex(), level_counts_bottom_up


def build_appended_verity_image(
    data: bytes,
    salt: bytes = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
    uuid_bytes: bytes | None = None,
    max_partition_bytes: int = ROOT_PARTITION_MAX_BYTES,
) -> tuple[bytes, bytes, str, list[int], int, int]:
    """Build combined GPT-ready image: [4096-aligned data] || [4096 B superblock @ hash_offset] || [Merkle tree].

    Returns (combined_img, verity_bytes, root_hash_hex, level_counts_bottom_up, hash_offset_bytes, data_blocks).
    """
    if block_size != VERITY_BLOCK_SIZE:
        raise ValueError(f"block_size must be {VERITY_BLOCK_SIZE}, got {block_size}")
    if len(data) == 0:
        raise ValueError("data image must be non-empty")
    if len(data) % block_size != 0:
        padded_data = data + (b"\x00" * (block_size - (len(data) % block_size)))
    else:
        padded_data = data
    data_blocks = len(padded_data) // block_size
    verity_bytes, root_hash_hex, level_counts = build_dm_verity_tree(
        padded_data,
        salt=salt,
        block_size=block_size,
        uuid_bytes=uuid_bytes,
        max_partition_bytes=max_partition_bytes,
    )
    hash_offset_bytes = len(padded_data)
    combined_img = padded_data + verity_bytes
    if len(combined_img) > max_partition_bytes:
        raise ValueError(
            f"combined dm-verity image ({len(combined_img)} B) exceeds GPT limit ({max_partition_bytes} B)"
        )
    return combined_img, verity_bytes, root_hash_hex, level_counts, hash_offset_bytes, data_blocks


def verify_dm_verity_tree_detailed(
    data: bytes,
    verity_bytes: bytes,
    expected_root_hash_hex: str,
    salt: bytes | None = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
    expected_uuid: bytes | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Independent top-down Linux dm-verity v1 verifier (superblock + root-to-leaf walk)."""
    if block_size != VERITY_BLOCK_SIZE:
        return False, "invalid_block_size", None
    if len(verity_bytes) < block_size or len(verity_bytes) % block_size != 0:
        return False, "invalid_verity_size", None

    sb = parse_dm_verity_superblock(verity_bytes[:block_size])
    if sb["magic"] != VERITY_SB_MAGIC:
        return False, "bad_superblock_magic", sb
    if sb["version"] != VERITY_SB_VERSION:
        return False, "bad_superblock_version", sb
    if sb["hash_type"] != VERITY_HASH_TYPE:
        return False, "bad_hash_type", sb
    if sb["algorithm"] != VERITY_ALGORITHM_FIELD:
        return False, "bad_algorithm", sb
    if sb["data_block_size"] != block_size or sb["hash_block_size"] != block_size:
        return False, "bad_superblock_block_size", sb
    data_blocks = sb["data_blocks"]
    if data_blocks < 1:
        return False, "invalid_data_blocks", sb
    salt_size = sb["salt_size"]
    if salt_size > 256:
        return False, "invalid_salt_size", sb
    if sb["pad1"] != b"\x00" * 6 or sb["pad2"] != b"\x00" * 168:
        return False, "nonzero_superblock_pad", sb
    if sb["tail_pad"] != b"\x00" * (block_size - VERITY_SB_STRUCT_SIZE):
        return False, "nonzero_superblock_tail", sb
    if sb["salt_field"][salt_size:] != b"\x00" * (256 - salt_size):
        return False, "nonzero_salt_padding", sb

    sb_salt = sb["salt"]
    if salt is not None and not hmac.compare_digest(sb_salt, salt):
        return False, "salt_mismatch", sb
    if expected_uuid is not None and not hmac.compare_digest(sb["uuid"], expected_uuid):
        return False, "uuid_mismatch", sb

    if len(data) == 0:
        return False, "empty_data", sb
    if len(data) % block_size != 0:
        data = data + (b"\x00" * (block_size - (len(data) % block_size)))
    if len(data) != data_blocks * block_size:
        return False, "data_block_count_mismatch", sb

    counts_bottom_up = compute_dm_verity_level_counts(data_blocks, block_size=block_size)
    expected_total_bytes = (1 + sum(counts_bottom_up)) * block_size
    if len(verity_bytes) != expected_total_bytes:
        return False, "tree_length_mismatch", sb

    # Exact Linux dm-verity 1-block parity: 0 tree levels; root_hash = SHA256(salt || data_block_0).
    if data_blocks == 1:
        computed_root = hashlib.sha256(sb_salt + data[:block_size]).hexdigest()
        if not hmac.compare_digest(computed_root, expected_root_hash_hex.strip().lower()):
            return False, "root_hash_mismatch", sb
        return True, "ok", sb

    # Slice levels top-down (root block at +4096, leaf level last).
    cursor = block_size
    levels_top_down: list[bytes] = []
    for blk_count in reversed(counts_bottom_up):
        lvl_len = blk_count * block_size
        levels_top_down.append(verity_bytes[cursor : cursor + lvl_len])
        cursor += lvl_len

    # 1. Verify root hash block against expected_root_hash_hex.
    top_block = levels_top_down[0]
    computed_root = hashlib.sha256(sb_salt + top_block).hexdigest()
    if not hmac.compare_digest(computed_root, expected_root_hash_hex.strip().lower()):
        return False, "root_hash_mismatch", sb

    # 2. Verify every internal level top-down.
    for lvl_idx in range(len(levels_top_down) - 1):
        parent = levels_top_down[lvl_idx]
        child = levels_top_down[lvl_idx + 1]
        child_blocks = len(child) // block_size
        for child_idx in range(child_blocks):
            c_blk = child[child_idx * block_size : (child_idx + 1) * block_size]
            expected_digest = parent[child_idx * VERITY_DIGEST_SIZE : (child_idx + 1) * VERITY_DIGEST_SIZE]
            actual_digest = hashlib.sha256(sb_salt + c_blk).digest()
            if not hmac.compare_digest(actual_digest, expected_digest):
                return False, f"internal_level_{lvl_idx}_block_{child_idx}_mismatch", sb
        used_parent_bytes = child_blocks * VERITY_DIGEST_SIZE
        if parent[used_parent_bytes:] != b"\x00" * (len(parent) - used_parent_bytes):
            return False, f"internal_level_{lvl_idx}_nonzero_padding", sb

    # 3. Verify leaf level against every data block.
    leaf = levels_top_down[-1]
    for blk_idx in range(data_blocks):
        d_blk = data[blk_idx * block_size : (blk_idx + 1) * block_size]
        expected_digest = leaf[blk_idx * VERITY_DIGEST_SIZE : (blk_idx + 1) * VERITY_DIGEST_SIZE]
        actual_digest = hashlib.sha256(sb_salt + d_blk).digest()
        if not hmac.compare_digest(actual_digest, expected_digest):
            return False, f"data_block_{blk_idx}_mismatch", sb
    used_leaf_bytes = data_blocks * VERITY_DIGEST_SIZE
    if leaf[used_leaf_bytes:] != b"\x00" * (len(leaf) - used_leaf_bytes):
        return False, "leaf_nonzero_padding", sb

    return True, "ok", sb


def verify_appended_verity_image(
    combined_img: bytes,
    expected_root_hash_hex: str,
    expected_hash_offset_bytes: int,
    salt: bytes | None = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
    max_partition_bytes: int = ROOT_PARTITION_MAX_BYTES,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify a unified GPT-backed appended dm-verity image at hash_offset = data_bytes."""
    if len(combined_img) > max_partition_bytes:
        return False, "exceeds_partition_limit", None
    if (
        expected_hash_offset_bytes <= 0
        or expected_hash_offset_bytes % block_size != 0
        or expected_hash_offset_bytes >= len(combined_img)
    ):
        return False, "invalid_hash_offset", None
    data_part = combined_img[:expected_hash_offset_bytes]
    verity_part = combined_img[expected_hash_offset_bytes:]
    ok, reason, sb = verify_dm_verity_tree_detailed(
        data_part,
        verity_part,
        expected_root_hash_hex,
        salt=salt,
        block_size=block_size,
    )
    if not ok:
        return False, reason, sb
    if sb is None or sb["data_blocks"] * block_size != expected_hash_offset_bytes:
        return False, "hash_offset_data_blocks_mismatch", sb
    return True, "ok", sb


def verify_dm_verity_tree(
    data: bytes,
    tree_bytes: bytes,
    expected_root_hash_hex: str,
    salt: bytes | None = DEFAULT_VERITY_SALT,
    block_size: int = VERITY_BLOCK_SIZE,
) -> bool:
    """Verify a Linux dm-verity v1 superblock + top-down Merkle tree against data."""
    ok, _, _ = verify_dm_verity_tree_detailed(
        data,
        tree_bytes,
        expected_root_hash_hex,
        salt=salt,
        block_size=block_size,
    )
    return ok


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


def make_deterministic_idb_payload(size_bytes: int = DEFAULT_BOOT_IDB_PAYLOAD_BYTES) -> bytes:
    """Build deterministic boot_idb payload with RKNS marker at NOR file offset 0x00008000."""
    max_sz = IDB_MAX_PAYLOAD_BYTES
    min_sz = IDB_MIN_PAYLOAD_BYTES
    if size_bytes < min_sz or size_bytes > max_sz:
        raise ValueError(f"boot_idb payload size {size_bytes} out of range ({min_sz}..{max_sz})")
    pre = make_deterministic_payload("boot_idb_pre_rkns", IDB_RKNS_PAYLOAD_OFFSET)
    tail_len = size_bytes - IDB_RKNS_PAYLOAD_OFFSET - len(IDB_RKNS_MAGIC)
    tail = make_deterministic_payload("rk3588s-rkns-idblock-v1", tail_len) if tail_len > 0 else b""
    payload = pre + IDB_RKNS_MAGIC + tail
    if len(payload) != size_bytes:
        raise RuntimeError(f"internal error: idb payload len={len(payload)} != {size_bytes}")
    return payload


def make_deterministic_rootfs(slot_name: str, blocks: int = DEFAULT_ROOT_IMAGE_BLOCKS) -> bytes:
    total = blocks * VERITY_BLOCK_SIZE
    return make_deterministic_payload(f"pmos-root-{slot_name}-squashfs-stub", total)


def _is_sha256_hex(val: Any) -> bool:
    if not isinstance(val, str) or len(val) != 64:
        return False
    try:
        bytes.fromhex(val)
    except ValueError:
        return False
    return True


def parse_verity_roots_env(raw: bytes) -> dict[str, str]:
    """Parse POSIX-shell verity-roots.env KEY=VALUE pairs strictly."""
    out: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise ValueError(f"malformed verity-roots.env line: {stripped!r}")
        k, v = stripped.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        out[k] = v
    return out


def build_fit_manifest(
    slot_name: str,
    slot_id: int,
    rollback_counter: int,
    root_hash_hex: str,
    data_blocks: int,
    key: bytes,
    salt: bytes = DEFAULT_VERITY_SALT,
    *,
    verity_hash_offset_bytes: int | None = None,
    verity_roots_env_sha256: str,
) -> dict[str, Any]:
    if slot_id not in (0, 1):
        raise ValueError(f"slot_id must be 0 or 1, got {slot_id}")
    if rollback_counter < 1 or rollback_counter > UINT32_MAX:
        raise ValueError(f"rollback_counter out of range: {rollback_counter}")
    if data_blocks < 1:
        raise ValueError(f"data_blocks must be >= 1, got {data_blocks}")
    if not _is_sha256_hex(root_hash_hex):
        raise ValueError(f"invalid root_hash_hex: {root_hash_hex!r}")
    if not _is_sha256_hex(verity_roots_env_sha256):
        raise ValueError(f"verity_roots_env_sha256 must be a real 64-hex SHA-256 digest, got {verity_roots_env_sha256!r}")
    hash_offset = data_blocks * VERITY_BLOCK_SIZE if verity_hash_offset_bytes is None else verity_hash_offset_bytes
    if hash_offset <= 0 or hash_offset % VERITY_BLOCK_SIZE != 0 or hash_offset != data_blocks * VERITY_BLOCK_SIZE:
        raise ValueError(
            f"verity_hash_offset_bytes ({hash_offset}) must equal data_blocks * {VERITY_BLOCK_SIZE} ({data_blocks * VERITY_BLOCK_SIZE})"
        )
    check_verity_partition_fit(data_blocks)

    kernel_digest = sha256_hex(f"openphone-kernel-rk3588s-{slot_name}-{FIXED_BUILD_EPOCH}".encode("ascii"))
    dtb_digest = sha256_hex(f"rk3588s-openphone-revb.dtb-{slot_name}-{FIXED_BUILD_EPOCH}".encode("ascii"))
    initramfs_digest = sha256_hex(
        f"openphone-initramfs-{slot_name}-{verity_roots_env_sha256.lower()}-{FIXED_BUILD_EPOCH}".encode("ascii")
    )
    fit_core: dict[str, Any] = {
        "schema_version": "1.0",
        "format": "openphone-fit-manifest-v1",
        "dev_mock_only": True,
        "slot": slot_name,
        "slot_id": slot_id,
        "rollback_counter": rollback_counter,
        "build_epoch": FIXED_BUILD_EPOCH,
        "dtb": "rk3588s-openphone-revb.dtb",
        "console": "ttyS2,1500000n8",
        "verity_roots_env_sha256": verity_roots_env_sha256.lower(),
        "images": {
            "kernel": {"algo": "sha256", "sha256": kernel_digest},
            "fdt": {"algo": "sha256", "sha256": dtb_digest},
            "initramfs": {
                "algo": "sha256",
                "sha256": initramfs_digest,
                "verity_roots_env_sha256": verity_roots_env_sha256.lower(),
            },
        },
        "dm_verity": {
            "storage_layout": VERITY_STORAGE_LAYOUT,
            "hash_format": VERITY_HASH_FORMAT,
            "hash_algorithm": "sha256",
            "block_size_bytes": VERITY_BLOCK_SIZE,
            "data_block_size_bytes": VERITY_BLOCK_SIZE,
            "hash_block_size_bytes": VERITY_BLOCK_SIZE,
            "data_blocks": data_blocks,
            "verity_hash_offset_bytes": hash_offset,
            "hash_offset_bytes": hash_offset,
            "verity_salt": salt.hex(),
            "salt_hex": salt.hex(),
            "root_hash": root_hash_hex.lower(),
            "verity_roots_env_sha256": verity_roots_env_sha256.lower(),
        },
    }
    canonical = json.dumps(fit_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest_32 = sha256_bytes(canonical)
    # 56-byte signing input: magic(4) + ver(4) + slot_id(4) + rollback(4) + pad(8) + digest(32)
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
    if len(sig_input_56) != 56:
        raise RuntimeError(f"internal error: sig_input_56 len={len(sig_input_56)}")
    sig = mock_tropic01_sign(key, sig_input_56)
    return {
        **fit_core,
        "signature": {
            "scheme": "mock-tropic01-sha256-v1",
            "dev_mock_only": True,
            "manifest_sha256": digest_32.hex(),
            "sig_hex": sig.hex(),
            "note": "Pre-fab deterministic test signature (dev_mock_only=true); real hardware uses U2 TROPIC01 EdDSA key enrolled by user.",
        },
    }


def verify_fit_manifest(
    manifest: dict[str, Any],
    expected_slot_id: int,
    min_rollback_counter: int,
    *,
    expected_root_hash: str | None = None,
    expected_data_blocks: int | None = None,
    expected_hash_offset_bytes: int | None = None,
    expected_salt_hex: str | None = None,
    expected_verity_roots_env_sha256: str | None = None,
    verity_roots_env_bytes: bytes | None = None,
    key: bytes = DEFAULT_TEST_KEY,
) -> tuple[bool, str]:
    """Independently verify a signed Slot A or Slot B FIT manifest and its verity-roots.env binding."""
    if expected_slot_id not in (0, 1):
        return False, "invalid_expected_slot_id"
    if min_rollback_counter < 1:
        return False, "invalid_min_rollback_counter"
    if not isinstance(manifest, dict):
        return False, "manifest_not_object"

    sig_obj = manifest.get("signature")
    if not isinstance(sig_obj, dict):
        return False, "missing_signature"
    if manifest.get("format") != "openphone-fit-manifest-v1":
        return False, "bad_format"
    if manifest.get("dev_mock_only") is not True:
        return False, "missing_dev_mock_only"

    slot_id = manifest.get("slot_id")
    expected_slot_name = "boot_a" if expected_slot_id == 0 else "boot_b"
    if slot_id != expected_slot_id or manifest.get("slot") != expected_slot_name:
        return False, "slot_mismatch"

    rb = manifest.get("rollback_counter")
    if not isinstance(rb, int) or isinstance(rb, bool) or rb < 1:
        return False, "invalid_rollback_counter"
    if rb < min_rollback_counter:
        return False, "rollback_rejected"

    verity = manifest.get("dm_verity")
    if not isinstance(verity, dict):
        return False, "missing_dm_verity"
    if verity.get("storage_layout") != VERITY_STORAGE_LAYOUT:
        return False, "bad_storage_layout"
    if verity.get("hash_format") != VERITY_HASH_FORMAT:
        return False, "bad_hash_format"
    if verity.get("block_size_bytes") != VERITY_BLOCK_SIZE:
        return False, "bad_block_size"
    data_blocks = verity.get("data_blocks")
    if not isinstance(data_blocks, int) or isinstance(data_blocks, bool) or data_blocks < 1:
        return False, "invalid_data_blocks"
    if expected_data_blocks is not None and data_blocks != expected_data_blocks:
        return False, "data_blocks_mismatch"

    hash_offset = verity.get("verity_hash_offset_bytes")
    if (
        not isinstance(hash_offset, int)
        or isinstance(hash_offset, bool)
        or hash_offset <= 0
        or hash_offset % VERITY_BLOCK_SIZE != 0
        or hash_offset != data_blocks * VERITY_BLOCK_SIZE
    ):
        return False, "bad_hash_offset"
    if verity.get("hash_offset_bytes") != hash_offset:
        return False, "bad_hash_offset"
    if expected_hash_offset_bytes is not None and hash_offset != expected_hash_offset_bytes:
        return False, "hash_offset_mismatch"

    try:
        check_verity_partition_fit(data_blocks)
    except ValueError:
        return False, "exceeds_partition_limit"

    verity_salt = verity.get("verity_salt")
    if not isinstance(verity_salt, str) or len(verity_salt) == 0 or len(verity_salt) % 2 != 0 or len(verity_salt) > 512:
        return False, "invalid_verity_salt"
    try:
        bytes.fromhex(verity_salt)
    except ValueError:
        return False, "invalid_verity_salt"
    if verity.get("salt_hex") != verity_salt:
        return False, "verity_salt_mismatch"
    if expected_salt_hex is not None and not hmac.compare_digest(verity_salt.lower(), expected_salt_hex.lower()):
        return False, "verity_salt_mismatch"

    root_hash = verity.get("root_hash")
    if not _is_sha256_hex(root_hash):
        return False, "invalid_root_hash"
    if expected_root_hash is not None and not hmac.compare_digest(root_hash.lower(), expected_root_hash.lower()):
        return False, "root_hash_mismatch"

    env_sha = manifest.get("verity_roots_env_sha256")
    verity_env_sha = verity.get("verity_roots_env_sha256")
    images_obj = manifest.get("images")
    initramfs_obj = images_obj.get("initramfs") if isinstance(images_obj, dict) else None
    initramfs_env_sha = initramfs_obj.get("verity_roots_env_sha256") if isinstance(initramfs_obj, dict) else None
    if (
        not _is_sha256_hex(env_sha)
        or not _is_sha256_hex(verity_env_sha)
        or not _is_sha256_hex(initramfs_env_sha)
        or not hmac.compare_digest(env_sha.lower(), verity_env_sha.lower())
        or not hmac.compare_digest(env_sha.lower(), initramfs_env_sha.lower())
    ):
        return False, "invalid_verity_roots_env_sha256"

    if expected_verity_roots_env_sha256 is not None and not hmac.compare_digest(
        env_sha.lower(), expected_verity_roots_env_sha256.lower()
    ):
        return False, "verity_roots_env_sha256_mismatch"

    fit_core = {k: v for k, v in manifest.items() if k != "signature"}
    canonical = json.dumps(fit_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest_32 = sha256_bytes(canonical)
    declared_sha = sig_obj.get("manifest_sha256")
    if not isinstance(declared_sha, str) or not hmac.compare_digest(declared_sha.lower(), digest_32.hex()):
        return False, "manifest_sha256_mismatch"

    sig_hex = sig_obj.get("sig_hex")
    if not isinstance(sig_hex, str) or len(sig_hex) != 128:
        return False, "invalid_sig_hex"
    try:
        sig_bytes = bytes.fromhex(sig_hex)
    except ValueError:
        return False, "invalid_sig_hex"

    sig_input_56 = struct.pack(
        "<4sIIII4s32s",
        b"OPFT",
        1,
        expected_slot_id,
        rb,
        0,
        b"\x00" * 4,
        digest_32,
    )
    if not mock_tropic01_verify(key, sig_input_56, sig_bytes):
        return False, "bad_signature"

    if verity_roots_env_bytes is not None:
        actual_env_sha = sha256_hex(verity_roots_env_bytes)
        if not hmac.compare_digest(env_sha.lower(), actual_env_sha):
            return False, "verity_roots_env_sha256_mismatch"
        try:
            env_kv = parse_verity_roots_env(verity_roots_env_bytes)
        except Exception:
            return False, "verity_roots_env_parse_error"
        suffix = "A" if expected_slot_id == 0 else "B"
        if not hmac.compare_digest(env_kv.get(f"ROOT_HASH_{suffix}", "").lower(), root_hash.lower()):
            return False, "verity_roots_env_root_mismatch"
        if env_kv.get(f"VERITY_DATA_BLOCKS_{suffix}") != str(data_blocks):
            return False, "verity_roots_env_blocks_mismatch"
        if env_kv.get(f"VERITY_HASH_OFFSET_{suffix}") != str(hash_offset):
            return False, "verity_roots_env_offset_mismatch"
        if not hmac.compare_digest(env_kv.get("VERITY_SALT", "").lower(), verity_salt.lower()):
            return False, "verity_roots_env_salt_mismatch"

    return True, "ok"


def build_verity_roots_env(
    root_hash_a: str,
    root_hash_b: str,
    data_blocks_a: int,
    data_blocks_b: int,
    salt: bytes = DEFAULT_VERITY_SALT,
    *,
    hash_offset_a: int | None = None,
    hash_offset_b: int | None = None,
) -> bytes:
    """Emit POSIX-shell verity-roots.env for baking into signed FIT initramfs."""
    off_a = data_blocks_a * VERITY_BLOCK_SIZE if hash_offset_a is None else hash_offset_a
    off_b = data_blocks_b * VERITY_BLOCK_SIZE if hash_offset_b is None else hash_offset_b
    if off_a != data_blocks_a * VERITY_BLOCK_SIZE or off_b != data_blocks_b * VERITY_BLOCK_SIZE:
        raise ValueError("VERITY_HASH_OFFSET_{A,B} must equal data_blocks * 4096")
    lines = [
        "# OpenPhone v1 Rev B — initramfs-baked dm-verity root hashes & appended offsets",
        "# Generated deterministically by software/ab-image/build_ab_images.py",
        "# Unified GPT-backed appended layout inside /dev/disk/by-partlabel/root_{a,b}:",
        "#   [4096-aligned padded root data] || [4096 B dm-verity v1 superblock @ hash_offset] || [top-down Merkle tree]",
        "# Baked into signed FIT initramfs (/etc/openphone/verity-roots.env); NEVER overridden by /proc/cmdline.",
        f"ROOT_HASH_A={root_hash_a}",
        f"ROOT_HASH_B={root_hash_b}",
        f"VERITY_SALT={salt.hex()}",
        f"VERITY_DATA_BLOCKS_A={data_blocks_a}",
        f"VERITY_DATA_BLOCKS_B={data_blocks_b}",
        f"VERITY_HASH_OFFSET_A={off_a}",
        f"VERITY_HASH_OFFSET_B={off_b}",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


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
            "recovery_factor": "User-printed 24-word recovery passphrase (explicit opt-in break-glass only)",
            "vendor_escrow": False,
            "requires_physical_presence_for_reenroll": True,
        },
        "keyslots": {
            "slot_0": "TROPIC01 + user PIN/passphrase (normal boot)",
            "slot_1": "Offline 24-word recovery passphrase (explicit break-glass only)",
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
    idb_rollback_counter: int | None = None,
    min_rollback_counter: int | None = None,
    sequence: int = 1,
    tries: int = 3,
    boot_ok: int = 1,
    last_good_slot: int = 0,
    key: bytes = DEFAULT_TEST_KEY,
    tamper_idb: bool = False,
    tamper_slot_a: bool = False,
    tamper_slot_b: bool = False,
    corrupt_env_a: bool = False,
    boot_idb_payload_bytes: int = DEFAULT_BOOT_IDB_PAYLOAD_BYTES,
    boot_nor_payload_bytes: int = 65_536,
    recovery_payload_bytes: int = 131_072,
    root_a_blocks: int = DEFAULT_ROOT_IMAGE_BLOCKS,
    root_b_blocks: int = DEFAULT_ROOT_IMAGE_BLOCKS,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rb_a = slot_a_rollback_counter if slot_a_rollback_counter is not None else rollback_counter
    rb_b = slot_b_rollback_counter if slot_b_rollback_counter is not None else rollback_counter
    min_rb = min_rollback_counter if min_rollback_counter is not None else rollback_counter
    rb_idb = idb_rollback_counter if idb_rollback_counter is not None else max(rb_a, rb_b, min_rb)
    rb_rec = max(rb_a, rb_b, min_rb)

    # Start with erased 0xFF 32 MiB NOR image
    nor = bytearray([NOR_ERASED_BYTE]) * U24_TOTAL_BYTES

    # 1. boot_idb @ 0x00000000 (512 KiB, OPBN slot_id=0, flags=2, RKNS @ file offset 0x00008000)
    idb_off, idb_size = PARTITION_MAP["boot_idb"]
    payload_idb = make_deterministic_idb_payload(boot_idb_payload_bytes)
    hdr_idb = pack_opbn_header(
        0,
        rb_idb,
        payload_idb,
        flags=FLAG_IDB,
        key=key,
        max_payload_size=idb_size - OPBN_HEADER_SIZE,
    )
    nor[idb_off : idb_off + OPBN_HEADER_SIZE] = hdr_idb
    nor[idb_off + OPBN_HEADER_SIZE : idb_off + OPBN_HEADER_SIZE + len(payload_idb)] = payload_idb
    if nor[IDB_RKNS_FILE_OFFSET : IDB_RKNS_FILE_OFFSET + 4] != IDB_RKNS_MAGIC:
        raise RuntimeError("internal error: RKNS marker not aligned at file offset 0x00008000")
    if tamper_idb:
        nor[IDB_RKNS_FILE_OFFSET] ^= 0x5A

    # 2. boot_nor_a @ 0x00080000 (3.5 MiB, OPBN slot_id=0, flags=0)
    a_off, a_size = PARTITION_MAP["boot_nor_a"]
    payload_a = make_deterministic_payload("boot_nor_a", boot_nor_payload_bytes)
    hdr_a = pack_opbn_header(
        0,
        rb_a,
        payload_a,
        flags=FLAG_NORMAL,
        key=key,
        max_payload_size=a_size - OPBN_HEADER_SIZE,
    )
    nor[a_off : a_off + OPBN_HEADER_SIZE] = hdr_a
    nor[a_off + OPBN_HEADER_SIZE : a_off + OPBN_HEADER_SIZE + len(payload_a)] = payload_a
    if tamper_slot_a:
        nor[a_off + OPBN_HEADER_SIZE + 16] ^= 0x5A

    # 3. boot_nor_b @ 0x00400000 (3.5 MiB, OPBN slot_id=1, flags=0)
    b_off, b_size = PARTITION_MAP["boot_nor_b"]
    payload_b = make_deterministic_payload("boot_nor_b", boot_nor_payload_bytes)
    hdr_b = pack_opbn_header(
        1,
        rb_b,
        payload_b,
        flags=FLAG_NORMAL,
        key=key,
        max_payload_size=b_size - OPBN_HEADER_SIZE,
    )
    nor[b_off : b_off + OPBN_HEADER_SIZE] = hdr_b
    nor[b_off + OPBN_HEADER_SIZE : b_off + OPBN_HEADER_SIZE + len(payload_b)] = payload_b
    if tamper_slot_b:
        nor[b_off + OPBN_HEADER_SIZE + 16] ^= 0xA5

    # 4. recovery @ 0x00780000 (23.5 MiB, OPBN slot_id=0, flags=1)
    r_off, r_size = PARTITION_MAP["recovery"]
    payload_r = make_deterministic_payload("recovery-alpine-initramfs", recovery_payload_bytes)
    hdr_r = pack_opbn_header(
        0,
        rb_rec,
        payload_r,
        flags=FLAG_RECOVERY,
        key=key,
        max_payload_size=r_size - OPBN_HEADER_SIZE,
    )
    nor[r_off : r_off + OPBN_HEADER_SIZE] = hdr_r
    nor[r_off + OPBN_HEADER_SIZE : r_off + OPBN_HEADER_SIZE + len(payload_r)] = payload_r

    # 5. env_meta_a @ 0x01F00000 and env_meta_b @ 0x01F40000 (redundant OPEM copies)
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

    if len(nor) != U24_TOTAL_BYTES:
        raise RuntimeError(f"internal error: nor size {len(nor)} != {U24_TOTAL_BYTES}")
    nor_bytes = bytes(nor)
    (out_dir / "u24-nor.bin").write_bytes(nor_bytes)

    # 6. Unified GPT-backed appended root_a / root_b images:
    #    [4096-aligned padded root data] || [4096 B dm-verity v1 superblock @ hash_offset=data_bytes] || [top-down Merkle tree]
    #    Combined image <= 4 GiB GPT partition bound; detached .verity blobs also emitted for inspection.
    root_a_data = make_deterministic_rootfs("a", blocks=root_a_blocks)
    root_b_data = make_deterministic_rootfs("b", blocks=root_b_blocks)
    root_a_img, tree_a, root_hash_a, levels_a, hash_offset_a, data_blocks_a = build_appended_verity_image(
        root_a_data
    )
    root_b_img, tree_b, root_hash_b, levels_b, hash_offset_b, data_blocks_b = build_appended_verity_image(
        root_b_data
    )
    (out_dir / "root_a.img").write_bytes(root_a_img)
    (out_dir / "root_b.img").write_bytes(root_b_img)
    (out_dir / "root_a.verity").write_bytes(tree_a)
    (out_dir / "root_b.verity").write_bytes(tree_b)

    # 7. Initramfs-baked verity-roots.env FIRST, then bind BOTH signed FIT manifests to its real SHA-256!
    verity_roots_bytes = build_verity_roots_env(
        root_hash_a=root_hash_a,
        root_hash_b=root_hash_b,
        data_blocks_a=data_blocks_a,
        data_blocks_b=data_blocks_b,
        hash_offset_a=hash_offset_a,
        hash_offset_b=hash_offset_b,
    )
    verity_roots_sha256 = sha256_hex(verity_roots_bytes)
    (out_dir / "verity-roots.env").write_bytes(verity_roots_bytes)

    fit_a = build_fit_manifest(
        "boot_a",
        0,
        rb_a,
        root_hash_a,
        data_blocks_a,
        key,
        verity_hash_offset_bytes=hash_offset_a,
        verity_roots_env_sha256=verity_roots_sha256,
    )
    fit_b = build_fit_manifest(
        "boot_b",
        1,
        rb_b,
        root_hash_b,
        data_blocks_b,
        key,
        verity_hash_offset_bytes=hash_offset_b,
        verity_roots_env_sha256=verity_roots_sha256,
    )
    fit_a_bytes = write_json(out_dir / "boot_a.fit-manifest.json", fit_a)
    fit_b_bytes = write_json(out_dir / "boot_b.fit-manifest.json", fit_b)

    # 8. LUKS2 userdata sealing policy descriptor
    luks_policy = build_userdata_luks2_policy()
    luks_bytes = write_json(out_dir / "userdata-luks2-policy.json", luks_policy)

    # 9. Summary ab-manifest.json with digests and exact D1-R2 headroom checks
    boot_idb_used = OPBN_HEADER_SIZE + len(payload_idb)
    boot_nor_used_a = OPBN_HEADER_SIZE + len(payload_a)
    boot_nor_used_b = OPBN_HEADER_SIZE + len(payload_b)
    recovery_used = OPBN_HEADER_SIZE + len(payload_r)
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "format": "openphone-ab-manifest-v1",
        "layout_revision": "D1-R2",
        "dev_mock_only": True,
        "build_epoch": FIXED_BUILD_EPOCH,
        "u24_size_bytes": len(nor_bytes),
        "u24_layout_file": "flash_layout.json",
        "key_fingerprint_sha256": sha256_hex(key),
        "tamper_flags": {
            "tamper_idb": tamper_idb,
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
            "boot_idb_used_bytes": boot_idb_used,
            "boot_idb_limit_bytes": BOOT_IDB_MAX_BYTES,
            "boot_idb_headroom_bytes": BOOT_IDB_MAX_BYTES - boot_idb_used,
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
            "storage_layout": VERITY_STORAGE_LAYOUT,
            "hash_format": VERITY_HASH_FORMAT,
            "block_size_bytes": VERITY_BLOCK_SIZE,
            "superblock_bytes": VERITY_BLOCK_SIZE,
            "partition_max_bytes": ROOT_PARTITION_MAX_BYTES,
            "hash_offset_contract": "hash_offset = data_size_bytes inside root_{a,b}.img; .verity files are detached metadata copies starting at hash_offset",
            "salt_hex": DEFAULT_VERITY_SALT.hex(),
            "verity_roots_env_sha256": verity_roots_sha256,
            "root_a": {
                "data_blocks": data_blocks_a,
                "data_size_bytes": len(root_a_data),
                "hash_offset_bytes": hash_offset_a,
                "tree_size_bytes": len(tree_a),
                "combined_size_bytes": len(root_a_img),
                "level_blocks": levels_a,
                "root_hash": root_hash_a,
            },
            "root_b": {
                "data_blocks": data_blocks_b,
                "data_size_bytes": len(root_b_data),
                "hash_offset_bytes": hash_offset_b,
                "tree_size_bytes": len(tree_b),
                "combined_size_bytes": len(root_b_img),
                "level_blocks": levels_b,
                "root_hash": root_hash_b,
            },
        },
        "artifacts": {
            "u24-nor.bin": {"size_bytes": len(nor_bytes), "sha256": sha256_hex(nor_bytes)},
            "root_a.img": {"size_bytes": len(root_a_img), "sha256": sha256_hex(root_a_img)},
            "root_b.img": {"size_bytes": len(root_b_img), "sha256": sha256_hex(root_b_img)},
            "root_a.verity": {"size_bytes": len(tree_a), "sha256": sha256_hex(tree_a)},
            "root_b.verity": {"size_bytes": len(tree_b), "sha256": sha256_hex(tree_b)},
            "boot_a.fit-manifest.json": {"size_bytes": len(fit_a_bytes), "sha256": sha256_hex(fit_a_bytes)},
            "boot_b.fit-manifest.json": {"size_bytes": len(fit_b_bytes), "sha256": sha256_hex(fit_b_bytes)},
            "verity-roots.env": {"size_bytes": len(verity_roots_bytes), "sha256": verity_roots_sha256},
            "userdata-luks2-policy.json": {"size_bytes": len(luks_bytes), "sha256": sha256_hex(luks_bytes)},
        },
    }
    write_json(out_dir / "ab-manifest.json", manifest)
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Build deterministic D1-R2 32 MiB U24 NOR + Linux dm-verity v1 A/B images."
    )
    ap.add_argument("--out-dir", required=True, type=Path, help="Output directory for generated artifacts.")
    ap.add_argument("--active-slot", type=int, choices=(0, 1), default=0, help="Active slot (0=A, 1=B).")
    ap.add_argument("--rollback-counter", type=int, default=1, help="Rollback counter for OPBN headers (>=1).")
    ap.add_argument("--slot-a-rollback-counter", type=int, default=None, help="Override rollback counter for Slot A.")
    ap.add_argument("--slot-b-rollback-counter", type=int, default=None, help="Override rollback counter for Slot B.")
    ap.add_argument("--idb-rollback-counter", type=int, default=None, help="Override rollback counter for boot_idb (MC1).")
    ap.add_argument("--min-rollback-counter", type=int, default=None, help="Minimum rollback counter in OPEM (>=1).")
    ap.add_argument("--sequence", type=int, default=1, help="Monotonic OPEM sequence number.")
    ap.add_argument("--tries", type=int, choices=(0, 1, 2, 3), default=3, help="Remaining boot attempts (0..3).")
    ap.add_argument("--boot-ok", type=int, choices=(0, 1), default=1, help="boot_ok flag (0=pending, 1=healthy).")
    ap.add_argument("--last-good-slot", type=int, choices=(0, 1), default=0, help="Last known good slot (0=A, 1=B).")
    ap.add_argument("--key-hex", type=str, default=None, help="64-hex mock TROPIC01 test key.")
    ap.add_argument("--tamper-idb", action="store_true", help="Flip 1 byte at file offset 0x00008000 (RKNS boot_idb region).")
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
            idb_rollback_counter=args.idb_rollback_counter,
            min_rollback_counter=args.min_rollback_counter,
            sequence=args.sequence,
            tries=args.tries,
            boot_ok=args.boot_ok,
            last_good_slot=args.last_good_slot,
            key=key,
            tamper_idb=args.tamper_idb,
            tamper_slot_a=args.tamper_slot_a,
            tamper_slot_b=args.tamper_slot_b,
            corrupt_env_a=args.corrupt_env_a,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"[OK] Built D1-R2 U24 ({manifest['u24_size_bytes']} B) + dm-verity v1 A/B artifacts in {args.out_dir}"
    )
    print(f"     u24-nor.bin sha256={manifest['artifacts']['u24-nor.bin']['sha256']}")
    print(f"     root_a verity={manifest['dm_verity']['root_a']['root_hash']}")
    print(f"     root_b verity={manifest['dm_verity']['root_b']['root_hash']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
