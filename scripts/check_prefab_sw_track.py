#!/usr/bin/env python3
"""Cross-slice end-to-end verification gate for the $0 pre-purchase software track.

Safe under `python3 -O` (zero bare `assert` statements; explicit `require()` checks).

Local offline gates exercised:
  1. Rust verifier binary freshness (`sec-arch-mcp`, `fw-hil-mcp`, `ee-verify-mcp`).
  2. S1 x S2 x S3: live `sec-arch-mcp` audit over Rev B electrical-intent,
     `boot-nor-mux.json`, and `ap_ec_i2c_protocol.json`, plus 8 single-invariant
     negative mutations asserting exact `(code, subcode, target)` tuples and exact
     boolean `facts`.
  3. Cross-slice hardware & wire parity:
     - `ec_i2c1` INA232 addresses `{0x48, 0x49, 0x4a, 0x4b}` (`U30` / `ina232_rs3`
       at `0x4a`, zero `0x40`/`0x41`/`0x44`) across Rev B intent, generated EC
       overlay, Zephyr firmware overlay, and Renode `.repl`.
     - Canonical `openphone,sense-index` `0..4` vs `EC_SW1_CELL_BIT..EC_SW5_GNSS_BIT`.
     - Zephyr overlay `&i2c1` `timings = <160000000 400000 0x30962939>;` vs
       `ec_i2c_timing.c` invariants.
     - `AP_EC_I2C` wire contract (`0x38`, `0x04` `r49@0x38`, `0x05` `r5@0x38`,
       `/dev/i2c-2`, `deviceinfo_generate_extlinux_config="false"`).
  4. S2: `scripts/check_revb_dts_contract.py` (under `-O`).
  5. S3: `scripts/test_firmware_ec.py` (under `-O`).
  6. S4: `software/ab-image/test_ab_rollback.py` and `run_qemu_ab_proof.py --dry-run`
     (under `-O`).
  7. S3 x S4: C11 `ec_verify_cli` (ASan/UBSan, incl. `ec_w25q256_wire.c`) parsing
     8 real 32 MiB D1-R2 `u24-nor.bin` images produced by Python `build_ab_images.py`.

Remote hooks (`dtc`, `Renode`, `QEMU`, `west build`, `veritysetup`) are NOT invoked here.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
TARGET_DEBUG = TOOLS_DIR / "target" / "debug"
SEC_BIN = TARGET_DEBUG / "sec-arch-mcp"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

REVB_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-b-delta"
REVB_INTENT = REVB_DIR / "electrical-intent-revb.json"
REVB_MUX = REVB_DIR / "boot-nor-mux.json"
REVB_EC_OVERLAY = REVB_DIR / "stm32u575_openphone_revb.overlay"
REVA_BUDGET = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-a-release" / "phone-budget.json"

EC_DIR = REPO_ROOT / "firmware" / "ec"
EC_PROTOCOL = EC_DIR / "protocol" / "ap_ec_i2c_protocol.json"
EC_PROTO_HDR = EC_DIR / "include" / "ec_protocol.h"
EC_TIMING_C = EC_DIR / "src" / "ec_i2c_timing.c"
EC_FW_OVERLAY = EC_DIR / "boards" / "openphone_ec_revb.overlay"
EC_ZEPHYR_MAIN_C = EC_DIR / "src" / "zephyr_main.c"
EC_RENODE_REPL = EC_DIR / "renode" / "openphone_ec_stm32u575.repl"

AB_DIR = REPO_ROOT / "software" / "ab-image"
AB_BUILDER = AB_DIR / "build_ab_images.py"
PMOS_DIR = REPO_ROOT / "software" / "pmos" / "device-openphone-v1"
PMOS_DEVICEINFO = PMOS_DIR / "deviceinfo"
PMOS_BOOT_ACK = PMOS_DIR / "openphone-boot-ack.initd"
PMOS_INITFS_HOOK = PMOS_DIR / "initfs-hook-verity-tropic.sh"

REQUIRED_VERIFIER_BINS = ("sec-arch-mcp", "fw-hil-mcp", "ee-verify-mcp")
CHECKED_CRATES = ("phone-contract", "sec-arch-mcp", "fw-hil-mcp", "ee-verify-mcp")
EXPECTED_INA232_ADDRS = {0x48, 0x49, 0x4A, 0x4B}
EXPECTED_INA232_U30_ADDR = 0x4A
EXPECTED_TIMINGR_160M_400K = 0x30962939
FORBIDDEN_OLD_INA232_HEX = ("0x40", "0x41", "0x44")

SANITIZER_RE = re.compile(
    r"(AddressSanitizer|UndefinedBehaviorSanitizer|LeakSanitizer|runtime error:|SUMMARY:)",
    re.IGNORECASE,
)

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _check_no_sanitizer_stderr(label: str, stderr: str) -> None:
    match = SANITIZER_RE.search(stderr)
    require(
        match is None,
        f"{label}: sanitizer diagnostic detected in stderr ({match.group(0) if match else ''}):\n{stderr}",
    )


def _assert_exact_field(label: str, payload: dict[str, Any], key: str, expected: Any) -> None:
    require(key in payload, f"{label}: missing key `{key}` in {payload!r}")
    actual = payload[key]
    require(
        type(actual) is type(expected) and actual == expected,
        f"{label}: expected `{key}`={expected!r} ({type(expected).__name__}), "
        f"got {actual!r} ({type(actual).__name__}) in {payload!r}",
    )


def _check_binary_freshness() -> None:
    common_sources: list[Path] = [TOOLS_DIR / "Cargo.toml"]
    common_dir = TOOLS_DIR / "crates" / "phone-contract"
    if (common_dir / "Cargo.toml").is_file():
        common_sources.append(common_dir / "Cargo.toml")
    if (common_dir / "src").is_dir():
        common_sources.extend(sorted((common_dir / "src").rglob("*.rs")))

    newest_label = ""
    for bin_name in REQUIRED_VERIFIER_BINS:
        bin_path = TARGET_DEBUG / bin_name
        require(
            bin_path.is_file(),
            f"missing binary {bin_path}; run `make prefab-sw-check` or `cargo build -p {bin_name}` first",
        )
        crate_sources = list(common_sources)
        crate_dir = TOOLS_DIR / "crates" / bin_name
        if (crate_dir / "Cargo.toml").is_file():
            crate_sources.append(crate_dir / "Cargo.toml")
        if (crate_dir / "src").is_dir():
            crate_sources.extend(sorted((crate_dir / "src").rglob("*.rs")))
        require(bool(crate_sources), f"no Rust source files discovered for {bin_name}")
        newest_src = max(crate_sources, key=lambda p: p.stat().st_mtime)
        newest_src_mtime = newest_src.stat().st_mtime
        bin_mtime = bin_path.stat().st_mtime
        require(
            bin_mtime >= newest_src_mtime,
            f"stale binary {bin_path} (mtime={bin_mtime:.3f}) is older than {newest_src} (mtime={newest_src_mtime:.3f}); rebuild via cargo build",
        )
        if not newest_label or newest_src_mtime >= (REPO_ROOT / newest_label).stat().st_mtime:
            newest_label = str(newest_src.relative_to(REPO_ROOT))

    print(
        f"[PASS] Verifier binary freshness ({', '.join(REQUIRED_VERIFIER_BINS)} >= newest dep/crate source {newest_label})"
    )


def _truth_args() -> list[str]:
    paths = sorted(
        (REPO_ROOT / "designs" / "phase4a-carrier" / "truths").glob("*.component-truth.json")
    ) + sorted(
        (REPO_ROOT / "designs" / "phase4a-carrier" / "rev-a-release" / "truths").glob(
            "*.component-truth.json"
        )
    )
    args: list[str] = []
    for p in paths:
        args.extend(["--truth", str(p)])
    return args


def _validate_report(
    raw_stdout: str, schema: dict[str, Any], subcodes: set[str], label: str
) -> dict[str, Any]:
    rep = json.loads(raw_stdout)
    errs = validate_schemas.validate_instance(rep, schema, schema)
    errs.extend(validate_schemas.check_report_subcodes(rep, subcodes))
    require(not errs, f"{label}: report schema/subcode errors: {errs}")
    return rep


def _run_sec_arch(
    intent_path: Path,
    mux_path: Path,
    proto_path: Path,
    truth_args: list[str],
) -> subprocess.CompletedProcess[str]:
    cmd = [
        str(SEC_BIN),
        "eval",
        str(intent_path),
        "--budget",
        str(REVA_BUDGET),
        *truth_args,
        "--boot-nor-mux",
        str(mux_path),
        "--ec-protocol",
        str(proto_path),
        "--no-strict",
        "--json",
    ]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def check_s1_s2_s3_sec_arch(schema: dict[str, Any], subcodes: set[str]) -> None:
    truth_args = _truth_args()
    # Positive Rev B pass
    ok_proc = _run_sec_arch(REVB_INTENT, REVB_MUX, EC_PROTOCOL, truth_args)
    _check_no_sanitizer_stderr("sec-arch Rev B positive", ok_proc.stderr)
    require(
        ok_proc.returncode == 0,
        f"sec-arch-mcp Rev B positive exited {ok_proc.returncode}: "
        f"stdout={ok_proc.stdout[:400]} stderr={ok_proc.stderr[:400]}",
    )
    ok_rep = _validate_report(ok_proc.stdout, schema, subcodes, "sec-arch Rev B positive")
    require(not ok_rep.get("errors"), f"sec-arch-mcp Rev B positive had L1 errors: {ok_rep.get('errors')}")
    facts = ok_rep.get("facts", {})
    _assert_exact_field("sec-arch Rev B positive facts", facts, "boot_nor_mux_verified", True)
    _assert_exact_field("sec-arch Rev B positive facts", facts, "ec_protocol_verified", True)

    base_intent = json.loads(REVB_INTENT.read_text(encoding="utf-8"))
    base_mux = json.loads(REVB_MUX.read_text(encoding="utf-8"))
    base_proto = json.loads(EC_PROTOCOL.read_text(encoding="utf-8"))

    # 8 single-invariant negative mutations
    with tempfile.TemporaryDirectory(prefix="prefab-sw-sec-") as td:
        tmp = Path(td)

        def expect_fail(
            label: str,
            intent_obj: dict[str, Any],
            mux_obj: dict[str, Any],
            proto_obj: dict[str, Any],
            expected_tuple: tuple[str, str, str],
            expected_facts: dict[str, bool] | None = None,
        ) -> None:
            ip = tmp / f"{label}.intent.json"
            mp = tmp / f"{label}.mux.json"
            pp = tmp / f"{label}.proto.json"
            ip.write_text(json.dumps(intent_obj), encoding="utf-8")
            mp.write_text(json.dumps(mux_obj), encoding="utf-8")
            pp.write_text(json.dumps(proto_obj), encoding="utf-8")
            proc = _run_sec_arch(ip, mp, pp, truth_args)
            _check_no_sanitizer_stderr(f"mutation {label}", proc.stderr)
            require(
                proc.returncode == 3,
                f"mutation {label}: expected exit 3, got {proc.returncode}: "
                f"stdout={proc.stdout[:400]} stderr={proc.stderr[:400]}",
            )
            rep = _validate_report(proc.stdout, schema, subcodes, f"mutation {label}")
            got_tuples = {
                (str(d.get("code")), str(d.get("subcode")), str(d.get("target")))
                for d in rep.get("errors", [])
            }
            require(
                expected_tuple in got_tuples,
                f"mutation {label}: expected {expected_tuple!r}, got {sorted(got_tuples)!r}",
            )
            if expected_facts:
                rep_facts = rep.get("facts", {})
                for fkey, fval in expected_facts.items():
                    _assert_exact_field(f"mutation {label} facts", rep_facts, fkey, fval)

        # (1) Drop ONLY BB_PCM_SYNC from kill_sw_cell.isolated_signals
        m1 = copy.deepcopy(base_intent)
        for sw in m1["kill_switches"]:
            if sw["switch_id"] == "kill_sw_cell":
                sw["isolated_signals"] = [s for s in sw["isolated_signals"] if s != "BB_PCM_SYNC"]
        expect_fail(
            "drop_bb_pcm_sync",
            m1,
            base_mux,
            base_proto,
            ("ERC_ERROR", "KILLSWITCH_BACKPOWER_PATH", "security.bus.link_bb_audio_pcm"),
        )

        # (2) Replace BB_RI_WAKE with PRIMARY_CLK (token-boundary RI check)
        m2 = copy.deepcopy(base_intent)
        for sw in m2["kill_switches"]:
            if sw["switch_id"] == "kill_sw_cell":
                sw["isolated_signals"] = [
                    "PRIMARY_CLK" if s == "BB_RI_WAKE" else s for s in sw["isolated_signals"]
                ]
        expect_fail(
            "ri_primary_clk",
            m2,
            base_mux,
            base_proto,
            ("ERC_ERROR", "KILLSWITCH_BACKPOWER_PATH", "security.bus.link_bb_ec_ri"),
        )

        # (3) Append core rail VDD_DDR_VDD2_1V1 to kill_sw_cell.cut_rails
        m3 = copy.deepcopy(base_intent)
        for sw in m3["kill_switches"]:
            if sw["switch_id"] == "kill_sw_cell":
                sw["cut_rails"].append("VDD_DDR_VDD2_1V1")
        expect_fail(
            "core_rail_vdd_ddr",
            m3,
            base_mux,
            base_proto,
            ("ERC_ERROR", "KILLSWITCH_BACKPOWER_PATH", "security.kill_sw_cell"),
        )

        # (4) ONLY non-BootROM AP SPI bus in boot-nor-mux.json
        m4 = copy.deepcopy(base_mux)
        m4["ap_fspi_bus"] = "ap_spi1"
        expect_fail(
            "nor_mux_bad_ap_bus",
            base_intent,
            m4,
            base_proto,
            ("UNCONNECTED", "ROT_BOOTCHAIN_BROKEN", "security.nor_mux.U43"),
            {"boot_nor_mux_verified": False},
        )

        # (5) ONLY break_before_make=false in boot-nor-mux.json
        m5 = copy.deepcopy(base_mux)
        m5["break_before_make"] = False
        expect_fail(
            "nor_mux_bad_bbm",
            base_intent,
            m5,
            base_proto,
            ("UNCONNECTED", "ROT_BOOTCHAIN_BROKEN", "security.nor_mux.U43"),
            {"boot_nor_mux_verified": False},
        )

        # (6) ONLY wrong TMUX1574 SEL side (EC_PA15_SPI3_NSS wired to S1B_CS_N instead of S1A_CS_N)
        m6 = copy.deepcopy(base_intent)
        changed = False
        for pmx in m6["pinmux_assignments"]:
            if pmx.get("pad_id") == "EC_PA15_SPI3_NSS":
                pmx["signal"] = "S1B_CS_N"
                changed = True
        require(changed, "failed to locate EC_PA15_SPI3_NSS in Rev B intent")
        expect_fail(
            "nor_mux_wrong_sel_side",
            m6,
            base_mux,
            base_proto,
            ("UNCONNECTED", "ROT_BOOTCHAIN_BROKEN", "security.nor_mux.U43"),
            {"boot_nor_mux_verified": False},
        )

        # (7) ONLY ec_i2c1_sda_hold_ns=99 (< 100 ns INA232 U30 erratum)
        m7 = copy.deepcopy(base_proto)
        m7["ec_i2c1_sda_hold_ns"] = 99
        expect_fail(
            "bad_sda_hold_99ns",
            base_intent,
            base_mux,
            m7,
            ("EVIDENCE_COMPLETENESS", "ERRATA_UNMITIGATED", "security.ec_protocol.ap_ec_i2c"),
            {"ec_protocol_verified": False},
        )

        # (8) ONLY inject kill-switch-actuating write opcode 0x09 SET_KILL_SWITCH
        m8 = copy.deepcopy(base_proto)
        m8["opcodes"].append(
            {
                "opcode_hex": "0x09",
                "name": "SET_KILL_SWITCH",
                "direction": "write",
                "actuates_kill_switch": True,
                "relaxes_jeita_ovp": False,
                "bypasses_rot_verify": False,
                "mutates_boot_policy": False,
                "description": "Negative test forbidden opcode.",
            }
        )
        expect_fail(
            "bad_opcode_kill",
            base_intent,
            base_mux,
            m8,
            ("ERC_ERROR", "KILLSWITCH_BACKPOWER_PATH", "security.ec_protocol.ap_ec_i2c.SET_KILL_SWITCH"),
            {"ec_protocol_verified": False},
        )

        # (9) ONLY drop link_bb_audio_pcm (keeping pads + isolated_signals intact) (B07)
        m9 = copy.deepcopy(base_intent)
        m9["bus_links"] = [l for l in m9["bus_links"] if l.get("link_id") != "link_bb_audio_pcm"]
        expect_fail(
            "drop_link_bb_audio_pcm",
            m9,
            base_mux,
            base_proto,
            ("ERC_ERROR", "KILLSWITCH_BACKPOWER_PATH", "security.pinmux.bb_pcm"),
        )

        # (10) ONLY change flash_ref to eMMC storage.emmc.U23 (B08)
        m10 = copy.deepcopy(base_mux)
        m10["flash_ref"] = "storage.emmc.U23"
        expect_fail(
            "flash_ref_emmc_u23",
            base_intent,
            m10,
            base_proto,
            ("UNCONNECTED", "ROT_BOOTCHAIN_BROKEN", "storage.emmc.U23"),
            {"boot_nor_mux_verified": False},
        )

        # (11) ONLY remove EC_PC12_SPI3_MOSI (S3A_MOSI) from U43 (B08)
        m11 = copy.deepcopy(base_intent)
        orig_len = len(m11["pinmux_assignments"])
        m11["pinmux_assignments"] = [
            p for p in m11["pinmux_assignments"] if p.get("pad_id") != "EC_PC12_SPI3_MOSI"
        ]
        require(len(m11["pinmux_assignments"]) == orig_len - 1, "failed to remove EC_PC12_SPI3_MOSI")
        expect_fail(
            "drop_u43_s3a_mosi",
            m11,
            base_mux,
            base_proto,
            ("UNCONNECTED", "ROT_BOOTCHAIN_BROKEN", "security.nor_mux.U43"),
            {"boot_nor_mux_verified": False},
        )

        # (12) ONLY change EC_PB3_NOR_MUX_SEL pad_id to EC_PB5_NOR_MUX_SEL (B08)
        m12 = copy.deepcopy(base_intent)
        sel_changed = False
        for pmx in m12["pinmux_assignments"]:
            if pmx.get("pad_id") == "EC_PB3_NOR_MUX_SEL":
                pmx["pad_id"] = "EC_PB5_NOR_MUX_SEL"
                sel_changed = True
        require(sel_changed, "failed to locate EC_PB3_NOR_MUX_SEL in Rev B intent")
        expect_fail(
            "bad_u43_sel_pad_pb5",
            m12,
            base_mux,
            base_proto,
            ("UNCONNECTED", "ROT_BOOTCHAIN_BROKEN", "security.nor_mux.U43"),
            {"boot_nor_mux_verified": False},
        )

        # (13) ONLY delete link_ap_ec_i2c (B12)
        m13 = copy.deepcopy(base_intent)
        m13["bus_links"] = [l for l in m13["bus_links"] if l.get("link_id") != "link_ap_ec_i2c"]
        expect_fail(
            "delete_link_ap_ec_i2c",
            m13,
            base_mux,
            base_proto,
            ("COLLISION", "BUS_ADDR_COLLISION", "security.ec_protocol.ap_ec_i2c"),
            {"ec_protocol_verified": False},
        )

        # (14) Coordinated drift of protocol + bus_link + PB13/PB14 all to 0x39 (B12)
        m14_intent = copy.deepcopy(base_intent)
        m14_proto = copy.deepcopy(base_proto)
        m14_proto["target_addr_7bit"] = "0x39"
        for link in m14_intent["bus_links"]:
            if link.get("link_id") == "link_ap_ec_i2c":
                link["shared_bus_address"] = "0x39"
        pmx_hits = 0
        for pmx in m14_intent["pinmux_assignments"]:
            if pmx.get("pad_id") in ("EC_PB13_I2C2_SCL", "EC_PB14_I2C2_SDA"):
                pmx["i2c_addr_7bit"] = "0x39"
                pmx_hits += 1
        require(pmx_hits == 2, f"expected 2 AP_EC_I2C pinmux entries, got {pmx_hits}")
        expect_fail(
            "coordinated_0x39_drift",
            m14_intent,
            base_mux,
            m14_proto,
            ("COLLISION", "BUS_ADDR_COLLISION", "security.ec_protocol.ap_ec_i2c"),
            {"ec_protocol_verified": False},
        )

        # (15) Rename link_ap_ec_i2c to bare ap_ec_i2c (B12 Cycle-3)
        m15_intent = copy.deepcopy(base_intent)
        for link in m15_intent["bus_links"]:
            if link.get("link_id") == "link_ap_ec_i2c":
                link["link_id"] = "ap_ec_i2c"
        expect_fail(
            "rename_link_ap_ec_i2c_bare",
            m15_intent,
            base_mux,
            base_proto,
            ("COLLISION", "BUS_ADDR_COLLISION", "security.ec_protocol.ap_ec_i2c"),
            {"ec_protocol_verified": False},
        )

        # (16) Move 0x38 from U3 (PB13/PB14) to U1 alone (B12 Cycle-3)
        m16_intent = copy.deepcopy(base_intent)
        for pmx in m16_intent["pinmux_assignments"]:
            if pmx.get("bus_id") == "ap_ec_i2c":
                if pmx.get("peripheral") == "ec.ctrl.U3":
                    pmx.pop("i2c_addr_7bit", None)
                elif pmx.get("peripheral") == "ap.core.U1":
                    pmx["i2c_addr_7bit"] = "0x38"
        expect_fail(
            "u1_only_0x38_target",
            m16_intent,
            base_mux,
            base_proto,
            ("COLLISION", "BUS_ADDR_COLLISION", "security.ec_protocol.ap_ec_i2c"),
            {"ec_protocol_verified": False},
        )

        # (17) Rename both link_ap_ec_i2c -> link_other_i2c and ap_ec_i2c -> other_i2c (B12 Cycle-3)
        m17_intent = copy.deepcopy(base_intent)
        m17_proto = copy.deepcopy(base_proto)
        m17_proto["bus_id"] = "other_i2c"
        for link in m17_intent["bus_links"]:
            if link.get("link_id") == "link_ap_ec_i2c":
                link["link_id"] = "link_other_i2c"
        for pmx in m17_intent["pinmux_assignments"]:
            if pmx.get("bus_id") == "ap_ec_i2c":
                pmx["bus_id"] = "other_i2c"
        expect_fail(
            "rename_other_i2c",
            m17_intent,
            base_mux,
            m17_proto,
            ("COLLISION", "BUS_ADDR_COLLISION", "security.ec_protocol.ap_ec_i2c"),
            {"ec_protocol_verified": False},
        )

    print(
        "[PASS] S1xS2xS3 sec-arch-mcp Rev B positive (exit 0) + 17/17 single-invariant negative mutations (exit 3)"
    )


def check_cross_slice_hardware_and_wire_parity() -> None:
    # (a) ec_i2c1 INA232 address parity across all 4 artifacts
    intent = json.loads(REVB_INTENT.read_text(encoding="utf-8"))
    expected_map = {
        "link_ec_ina_vsys_i2c": 0x48,
        "link_ec_ina_bb_i2c": 0x49,
        "link_ec_ina_cpu_i2c": 0x4A,
        "link_ec_ina_logic_i2c": 0x4B,
    }
    intent_addrs: dict[str, int] = {}
    for link in intent.get("bus_links", []):
        lid = link.get("link_id")
        if lid in expected_map:
            intent_addrs[lid] = int(str(link["shared_bus_address"]), 16)
    require(
        intent_addrs == expected_map,
        f"electrical-intent-revb.json INA232 map mismatch: {intent_addrs!r} != {expected_map!r}",
    )

    revb_ov = REVB_EC_OVERLAY.read_text(encoding="utf-8")
    expected_revb_ina_map = {
        "ina_vsys-u27": 0x48,
        "ina_bb-u28": 0x49,
        "ina_cpu-u30": 0x4A,
        "ina_logic-u31": 0x4B,
    }
    revb_ina_map = {
        m.group(1): int(m.group(2), 16)
        for m in re.finditer(r"telemetry-(ina_[a-z]+-u\d+)@([0-9a-fA-F]+)", revb_ov)
    }
    require(
        revb_ina_map == expected_revb_ina_map,
        f"stm32u575_openphone_revb.overlay per-refdes INA232 mismatch: {revb_ina_map!r} != {expected_revb_ina_map!r}",
    )

    expected_rs_ina_map = {
        "ina232_rs1": 0x48,
        "ina232_rs2": 0x49,
        "ina232_rs3": 0x4A,
        "ina232_rs4": 0x4B,
    }
    fw_ov = EC_FW_OVERLAY.read_text(encoding="utf-8")
    fw_ina_map = {
        m.group(1): int(m.group(2), 16)
        for m in re.finditer(r"(ina232_rs\d+):\s*ina232@([0-9a-fA-F]+)", fw_ov)
    }
    require(
        fw_ina_map == expected_rs_ina_map,
        f"openphone_ec_revb.overlay per-refdes INA232 mismatch: {fw_ina_map!r} != {expected_rs_ina_map!r}",
    )

    repl = EC_RENODE_REPL.read_text(encoding="utf-8")
    repl_ina_map = {
        m.group(1): int(m.group(2), 16)
        for m in re.finditer(
            r"(ina232_rs\d+):\s*Mocks\.DummyI2CSlave\s*@\s*i2c1\s+0x([0-9a-fA-F]+)", repl
        )
    }
    require(
        repl_ina_map == expected_rs_ina_map,
        f"openphone_ec_stm32u575.repl per-refdes INA232 mismatch: {repl_ina_map!r} != {expected_rs_ina_map!r}",
    )

    for label, text in (
        ("stm32u575_openphone_revb.overlay", revb_ov),
        ("openphone_ec_revb.overlay", fw_ov),
        ("openphone_ec_stm32u575.repl", repl),
    ):
        for old_hex in FORBIDDEN_OLD_INA232_HEX:
            require(
                re.search(rf"\b{re.escape(old_hex)}\b", text, re.IGNORECASE) is None,
                f"{label}: stale INA232 address `{old_hex}` present",
            )

    # (b) Canonical openphone,sense-index 0..4 vs ec_protocol.h EC_SW1..SW5 bit positions
    expected_switches = [
        ("kill_sw_cell", "EC_SW1_CELL_BIT", 0),
        ("kill_sw_wifi", "EC_SW2_WIFI_BT_BIT", 1),
        ("kill_sw_mic", "EC_SW3_MIC_BIT", 2),
        ("kill_sw_cam", "EC_SW4_CAM_BIT", 3),
        ("kill_sw_gnss", "EC_SW5_GNSS_BIT", 4),
    ]
    proto_hdr = EC_PROTO_HDR.read_text(encoding="utf-8")
    for node_name, macro, idx in expected_switches:
        node_match = re.search(
            rf"{re.escape(node_name)}\s*\{{[^}}]*openphone,sense-index\s*=\s*<(\d+)>;",
            revb_ov,
            re.DOTALL,
        )
        require(node_match is not None, f"missing openphone,sense-index for {node_name} in {REVB_EC_OVERLAY}")
        require(
            int(node_match.group(1)) == idx,
            f"{node_name} sense-index={node_match.group(1)}, expected {idx}",
        )
        macro_match = re.search(rf"#define\s+{re.escape(macro)}\s+\(1U\s*<<\s*(\d+)\)", proto_hdr)
        require(macro_match is not None, f"missing {macro} in {EC_PROTO_HDR}")
        require(
            int(macro_match.group(1)) == idx,
            f"{macro} bit={macro_match.group(1)}, expected {idx}",
        )

    # (c) Overlay &i2c1 timings vs ec_i2c_timing.c minimum hold invariant
    m_tim = re.search(r"timings\s*=\s*<(\d+)\s+(\d+)\s+0x([0-9a-fA-F]+)>\s*;", fw_ov)
    require(m_tim is not None, f"missing &i2c1 timings property in {EC_FW_OVERLAY}")
    require(
        int(m_tim.group(1)) == 160000000
        and int(m_tim.group(2)) == 400000
        and int(m_tim.group(3), 16) == EXPECTED_TIMINGR_160M_400K,
        f"overlay timings mismatch: {m_tim.group(0)}",
    )
    timing_src = EC_TIMING_C.read_text(encoding="utf-8")
    require(
        "ec_i2c_validate_timingr" in timing_src and "ec_i2c_calc_timingr" in timing_src,
        f"{EC_TIMING_C} missing TIMINGR calculator/validator",
    )
    require(
        "EC_I2C1_MIN_SDA_HOLD_NS         100U" in proto_hdr,
        f"{EC_PROTO_HDR} missing EC_I2C1_MIN_SDA_HOLD_NS 100U",
    )

    # (d) AP_EC_I2C wire contract parity across JSON, C header, pmOS scripts & deviceinfo
    proto = json.loads(EC_PROTOCOL.read_text(encoding="utf-8"))
    require(proto.get("target_addr_7bit") == "0x38", f"unexpected protocol target_addr_7bit: {proto.get('target_addr_7bit')!r}")
    op_by_name = {op["name"]: op["opcode_hex"] for op in proto.get("opcodes", [])}
    require(op_by_name.get("GET_BOOT_STATUS") == "0x04", f"GET_BOOT_STATUS opcode mismatch: {op_by_name!r}")
    require(op_by_name.get("ACK_BOOT_OK") == "0x05", f"ACK_BOOT_OK opcode mismatch: {op_by_name!r}")
    require("EC_AP_I2C_TARGET_ADDR_7BIT      0x38U" in proto_hdr, "ec_protocol.h target addr mismatch")
    require("EC_OP_GET_BOOT_STATUS               0x04U" in proto_hdr, "ec_protocol.h 0x04 mismatch")
    require("EC_OP_ACK_BOOT_OK                   0x05U" in proto_hdr, "ec_protocol.h 0x05 mismatch")
    require("EC_RESP_LEN_BOOT_STATUS         48U" in proto_hdr, "ec_protocol.h BOOT_STATUS len != 48 (1+48=r49)")
    require("EC_RESP_LEN_ACK_BOOT_OK         4U" in proto_hdr, "ec_protocol.h ACK_BOOT_OK len != 4 (1+4=r5)")

    devinfo = PMOS_DEVICEINFO.read_text(encoding="utf-8")
    require('deviceinfo_generate_extlinux_config="false"' in devinfo, "deviceinfo must disable extlinux")
    require("i2c_dev" in devinfo, "deviceinfo_modules_initfs must include i2c_dev (N10)")
    require('deviceinfo_ec_i2c_default_bus="/dev/i2c-2"' in devinfo, "deviceinfo default bus must be /dev/i2c-2")
    require('deviceinfo_ec_i2c_addr="0x38"' in devinfo, "deviceinfo EC addr must be 0x38")
    require('deviceinfo_ec_get_boot_status_opcode="0x04"' in devinfo, "deviceinfo GET_BOOT_STATUS must be 0x04")
    require('deviceinfo_ec_ack_boot_ok_opcode="0x05"' in devinfo, "deviceinfo ACK_BOOT_OK must be 0x05")

    boot_ack = PMOS_BOOT_ACK.read_text(encoding="utf-8")
    require("/dev/i2c-2" in boot_ack, "openphone-boot-ack.initd default bus must be /dev/i2c-2")
    require("0x38" in boot_ack and "0x05" in boot_ack and "0x04" in boot_ack, "openphone-boot-ack.initd missing 0x38 / 0x04 / 0x05")
    require("r49@" in boot_ack and "r5@" in boot_ack, "openphone-boot-ack.initd must read r49@0x38 (0x04) before r5@0x38 (0x05)")
    idx_status_cmd = boot_ack.find('"r49@${OPENPHONE_EC_I2C_ADDR}"')
    idx_ack_cmd = boot_ack.find('"r5@${OPENPHONE_EC_I2C_ADDR}"')
    require(0 <= idx_status_cmd < idx_ack_cmd, "openphone-boot-ack.initd must query GET_BOOT_STATUS before ACK_BOOT_OK")

    initfs_hook = PMOS_INITFS_HOOK.read_text(encoding="utf-8")
    require("/dev/i2c-2" in initfs_hook, "initfs-hook-verity-tropic.sh default bus must be /dev/i2c-2")
    require("0x38" in initfs_hook and "0x04" in initfs_hook, "initfs-hook-verity-tropic.sh missing 0x38 / 0x04")
    require("r49@" in initfs_hook, "initfs-hook-verity-tropic.sh must read r49@0x38")
    require(
        '--hash-offset="$_auth_hash_offset"' in initfs_hook
        and '"$_root_dev" "$VERITY_MAPPER" "$_root_dev" "$_auth_root_hash"' in initfs_hook,
        "initfs-hook-verity-tropic.sh must open same GPT device with --hash-offset=\"$_auth_hash_offset\"",
    )

    # (e) STM32 EXTI-line uniqueness cross-check over openphone_ec_revb.overlay + zephyr_main.c (NEW-1)
    overlay_pins: dict[str, tuple[str, int]] = {}
    for m in re.finditer(
        r"(\w+):\s*\w+\s*\{\s*gpios\s*=\s*<&gpio([a-z])\s+(\d+)\b", fw_ov
    ):
        overlay_pins[m.group(1)] = (f"P{m.group(2).upper()}{m.group(3)}", int(m.group(3)))
    zmain = EC_ZEPHYR_MAIN_C.read_text(encoding="utf-8")
    spec_to_nodelabel = {
        m.group(1): m.group(2)
        for m in re.finditer(
            r"static\s+const\s+struct\s+gpio_dt_spec\s+(\w+_gpio)\s*=\s*GPIO_DT_SPEC_GET\(DT_NODELABEL\((\w+)\)",
            zmain,
        )
    }
    irq_block = re.search(
        r"inputs\[\]\s*=\s*\{(.*?)\};", zmain, re.DOTALL
    )
    require(irq_block is not None, "could not locate IRQ inputs[] table in zephyr_main.c")
    irq_spec_names = re.findall(r"&(\w+_gpio)", irq_block.group(1))
    require(len(irq_spec_names) == 7, f"expected 7 unique EXTI IRQ inputs, got {irq_spec_names!r}")
    seen_exti: dict[int, tuple[str, str]] = {}
    for spec_name in irq_spec_names:
        ov_key = spec_to_nodelabel.get(spec_name, "")
        require(ov_key in overlay_pins, f"IRQ spec {spec_name} (nodelabel={ov_key!r}) missing from overlay: {sorted(overlay_pins)}")
        pad_name, line = overlay_pins[ov_key]
        if line in seen_exti:
            raise AssertionError(
                f"STM32 EXTI{line} collision between {seen_exti[line]} and ({ov_key}, {pad_name})"
            )
        seen_exti[line] = (ov_key, pad_name)
    require("kill_sw_gnss_gpio" not in irq_spec_names and "kill_sw_gnss_gpio" in zmain, "PA8 kill_sw_gnss must be polled, not IRQ")

    print(
        "[PASS] Cross-slice hardware & wire parity (per-refdes INA232 x4, sense-index 0..4, EXTI 7 unique + PA8 polled, TIMINGR 0x30962939, AP_EC_I2C 0x38/0x04/0x05/i2c-2, i2c_dev, appended verity, extlinux=false)"
    )


def run_subgate(label: str, cmd: list[str]) -> None:
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    _check_no_sanitizer_stderr(label, proc.stderr)
    require(
        proc.returncode == 0,
        f"{label} exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
    )
    print(f"[PASS] {label}")


def check_c11_python_nor_interop() -> None:
    if str(AB_DIR) not in sys.path:
        sys.path.insert(0, str(AB_DIR))
    import build_ab_images as ab  # noqa: E402
    import test_ab_rollback as py_ab  # noqa: E402

    with tempfile.TemporaryDirectory(prefix="prefab-sw-interop-") as td:
        tmp = Path(td)
        cli_bin = tmp / "ec_verify_cli"
        compile_cmd = [
            "cc",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            f"-I{EC_DIR / 'include'}",
            str(EC_DIR / "tests" / "ec_verify_cli.c"),
            str(EC_DIR / "src" / "ec_sha256.c"),
            str(EC_DIR / "src" / "ec_i2c_timing.c"),
            str(EC_DIR / "src" / "ec_boot_verify.c"),
            str(EC_DIR / "src" / "ec_protocol.c"),
            str(EC_DIR / "src" / "ec_wake.c"),
            str(EC_DIR / "src" / "ec_w25q256_wire.c"),
            "-o",
            str(cli_bin),
        ]
        comp = subprocess.run(compile_cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        require(comp.returncode == 0, f"ec_verify_cli compile failed ({comp.returncode}): {comp.stderr}")

        # (name, build_args, cli_args, py_kwargs, expected_rc, expected_c_fields, expected_py_target)
        cases: list[
            tuple[str, list[str], list[str], dict[str, Any], int, dict[str, Any], tuple[str, int]]
        ] = [
            (
                "slot_a_healthy",
                [],
                [],
                {},
                0,
                {
                    "ok": True,
                    "idb_verified": True,
                    "selected_slot": 0,
                    "ap_npor_released": True,
                    "bbm_ok": True,
                    "fallback_used": False,
                    "recovery_used": False,
                },
                ("boot_nor_a", 0),
            ),
            (
                "ota_slot_b",
                ["--active-slot", "1", "--sequence", "2", "--tries", "3", "--boot-ok", "0"],
                [],
                {},
                0,
                {
                    "ok": True,
                    "idb_verified": True,
                    "selected_slot": 1,
                    "ap_npor_released": True,
                    "bbm_ok": True,
                    "recovery_used": False,
                },
                ("boot_nor_b", 1),
            ),
            (
                "env_meta_a_corrupt_failover",
                ["--corrupt-env-a"],
                [],
                {},
                0,
                {
                    "ok": True,
                    "env_source": "env_meta_b",
                    "selected_slot": 0,
                    "ap_npor_released": True,
                },
                ("boot_nor_a", 0),
            ),
            (
                "slot_a_tamper_fallback_b",
                ["--tamper-slot-a"],
                [],
                {},
                0,
                {
                    "ok": True,
                    "selected_slot": 1,
                    "fallback_used": True,
                    "ap_npor_released": True,
                },
                ("boot_nor_b", 1),
            ),
            (
                "both_slots_tampered_halt",
                ["--tamper-slot-a", "--tamper-slot-b"],
                [],
                {"allow_recovery": False},
                3,
                {
                    "ok": False,
                    "ap_npor_released": False,
                    "recovery_used": False,
                },
                ("halt", -1),
            ),
            (
                "both_slots_tampered_recovery_explicit",
                ["--tamper-slot-a", "--tamper-slot-b"],
                ["--allow-recovery"],
                {"allow_recovery": True},
                0,
                {
                    "ok": True,
                    "idb_verified": True,
                    "selected_slot": 2,
                    "recovery_used": True,
                    "ap_npor_released": True,
                },
                ("recovery", -1),
            ),
            (
                "wrong_tropic01_key_halt",
                [],
                ["--key-hex", "00" * 32],
                {"key": bytes.fromhex("00" * 32)},
                3,
                {
                    "ok": False,
                    "ap_npor_released": False,
                },
                ("halt", -1),
            ),
            (
                "boot_idb_rkns_tampered_halt",
                ["--tamper-idb"],
                [],
                {},
                3,
                {
                    "ok": False,
                    "idb_verified": False,
                    "ap_npor_released": False,
                },
                ("halt", -1),
            ),
            (
                "forged_opem_floor_rejected",
                ["--rollback-counter", "1", "--min-rollback-counter", "1"],
                ["--floor", "5"],
                {"rot_monotonic_floor": 5},
                3,
                {
                    "ok": False,
                    "ap_npor_released": False,
                },
                ("halt", -1),
            ),
            (
                "boot_nor_only_ota_post_ack",
                [
                    "--active-slot", "1",
                    "--idb-rollback-counter", "2",
                    "--slot-a-rollback-counter", "2",
                    "--slot-b-rollback-counter", "5",
                    "--min-rollback-counter", "5",
                    "--sequence", "20",
                    "--boot-ok", "1",
                    "--last-good-slot", "1",
                ],
                ["--floor", "5", "--idb-floor", "2"],
                {"rot_monotonic_floor": 5, "rot_idb_monotonic_floor": 2},
                0,
                {
                    "ok": True,
                    "idb_verified": True,
                    "selected_slot": 1,
                    "rollback_counter": 5,
                    "trusted_floor": 5,
                    "trusted_idb_floor": 2,
                    "ap_npor_released": True,
                },
                ("boot_nor_b", 1),
            ),
            (
                "boot_idb_mc1_downgrade_halt",
                [
                    "--idb-rollback-counter", "1",
                    "--slot-a-rollback-counter", "5",
                    "--slot-b-rollback-counter", "5",
                    "--min-rollback-counter", "5",
                ],
                ["--floor", "5", "--idb-floor", "2"],
                {"rot_monotonic_floor": 5, "rot_idb_monotonic_floor": 2},
                3,
                {
                    "ok": False,
                    "idb_verified": False,
                    "ap_npor_released": False,
                },
                ("halt", -1),
            ),
        ]

        for name, build_args, cli_args, py_kwargs, expected_rc, expected_c_fields, expected_py in cases:
            out_dir = tmp / name
            b_proc = subprocess.run(
                [sys.executable, "-O", str(AB_BUILDER), "--out-dir", str(out_dir), *build_args],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            _check_no_sanitizer_stderr(f"build_ab_images.py ({name})", b_proc.stderr)
            require(
                b_proc.returncode == 0,
                f"build_ab_images.py ({name}) exited {b_proc.returncode}: {b_proc.stderr}",
            )
            nor_path = out_dir / "u24-nor.bin"
            nor_bytes = nor_path.read_bytes()

            c_proc = subprocess.run(
                [str(cli_bin), "--verify-nor-image", str(nor_path), *cli_args, "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            _check_no_sanitizer_stderr(f"ec_verify_cli ({name})", c_proc.stderr)
            require(
                c_proc.returncode == expected_rc,
                f"ec_verify_cli ({name}): expected rc={expected_rc}, got {c_proc.returncode}; "
                f"stdout={c_proc.stdout!r} stderr={c_proc.stderr!r}",
            )
            payload = json.loads(c_proc.stdout)
            for key, val in expected_c_fields.items():
                _assert_exact_field(f"ec_verify_cli ({name})", payload, key, val)

            # Run Python state machine on identical independent NOR copy and assert C11 == Python parity
            # including env_sequence and env_source!
            py_key = py_kwargs.get("key", ab.DEFAULT_TEST_KEY)
            py_opts = {k: v for k, v in py_kwargs.items() if k != "key"}
            py_rel = py_ab.simulate_boot_release(
                bytearray(nor_bytes), py_key, **py_opts
            )
            py_target, py_slot, py_reason = py_rel.target, py_rel.slot_id, py_rel.reason
            require(
                (py_target, py_slot) == expected_py,
                f"Python simulate_boot_release ({name}): expected {expected_py!r}, "
                f"got {(py_target, py_slot)!r} (reason={py_reason!r})",
            )
            # Cross-check C11 outcome directly against Python outcome
            c_ok = payload["ok"]
            if c_ok is False:
                require(py_target == "halt", f"C11 halted on {name} but Python returned {py_target}")
            elif payload["recovery_used"] is True:
                require(py_target == "recovery", f"C11 entered recovery on {name} but Python returned {py_target}")
            else:
                require(
                    py_target in ("boot_nor_a", "boot_nor_b") and py_slot == payload["selected_slot"],
                    f"C11/Python slot mismatch on {name}: C11={payload['selected_slot']} vs Python=({py_target}, {py_slot})",
                )
            if py_rel.released_env is not None:
                require(
                    py_rel.released_env_source == payload["env_source"],
                    f"C11/Python env_source mismatch on {name}: C11={payload['env_source']!r} vs Python={py_rel.released_env_source!r}",
                )
                require(
                    py_rel.released_env["sequence"] == payload["env_sequence"],
                    f"C11/Python env_sequence mismatch on {name}: C11={payload['env_sequence']} vs Python={py_rel.released_env['sequence']}",
                )

            # R3-1: recovery MUST reject --expect-slot 0 (never masquerade as normal Slot A)
            if name == "both_slots_tampered_recovery_explicit":
                m_proc = subprocess.run(
                    [str(cli_bin), "--verify-nor-image", str(nor_path), "--allow-recovery", "--expect-slot", "0", "--json"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                _check_no_sanitizer_stderr("ec_verify_cli (recovery_expect_slot_0)", m_proc.stderr)
                require(
                    m_proc.returncode == 3,
                    f"ec_verify_cli recovery --expect-slot 0 expected rc=3, got {m_proc.returncode}: {m_proc.stdout}",
                )
                m_payload = json.loads(m_proc.stdout)
                _assert_exact_field("ec_verify_cli (recovery_expect_slot_0)", m_payload, "ok", False)
                _assert_exact_field("ec_verify_cli (recovery_expect_slot_0)", m_payload, "error", "err_slot_mismatch")

    print("[PASS] S3xS4 C11 ec_verify_cli == Python simulate_boot_release parity on 32 MiB D1-R3 u24-nor.bin (11/11 cases incl. env_source + env_sequence)")


def main() -> int:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    if sub_errs:
        for e in sub_errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    _check_binary_freshness()
    check_s1_s2_s3_sec_arch(schema, subcodes)
    check_cross_slice_hardware_and_wire_parity()
    run_subgate(
        "S2 check_revb_dts_contract.py (-O)",
        [sys.executable, "-O", str(REPO_ROOT / "scripts" / "check_revb_dts_contract.py")],
    )
    run_subgate(
        "S3 test_firmware_ec.py (-O)",
        [sys.executable, "-O", str(REPO_ROOT / "scripts" / "test_firmware_ec.py")],
    )
    run_subgate(
        "S4 test_ab_rollback.py (-O)",
        [sys.executable, "-O", str(AB_DIR / "test_ab_rollback.py")],
    )
    run_subgate(
        "S4 run_qemu_ab_proof.py --dry-run (-O)",
        [sys.executable, "-O", str(AB_DIR / "qemu" / "run_qemu_ab_proof.py"), "--dry-run"],
    )
    check_c11_python_nor_interop()
    print(
        "[PASS] check_prefab_sw_track: local offline gates PASS; remote Zephyr/Renode/QEMU/dtc hooks not run"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
