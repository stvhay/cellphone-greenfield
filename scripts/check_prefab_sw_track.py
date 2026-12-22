#!/usr/bin/env python3
"""Cross-slice end-to-end verification gate for the $0 pre-purchase software track.

Exercises all four slices together:
  1. S1 x S2 x S3: live `sec-arch-mcp` audit over Rev B electrical-intent,
     `boot-nor-mux.json`, and `ap_ec_i2c_protocol.json`, plus 5 negative mutations.
  2. S2: `scripts/check_revb_dts_contract.py`.
  3. S3: `scripts/test_firmware_ec.py`.
  4. S4: `software/ab-image/test_ab_rollback.py` and `run_qemu_ab_proof.py --dry-run`.
  5. S3 x S4: C11 `ec_verify_cli` (ASan/UBSan) parsing 6 real 32 MiB `u24-nor.bin`
     images produced by Python `software/ab-image/build_ab_images.py`.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEC_BIN = REPO_ROOT / "tools" / "target" / "debug" / "sec-arch-mcp"
SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"

REVB_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-b-delta"
REVB_INTENT = REVB_DIR / "electrical-intent-revb.json"
REVB_MUX = REVB_DIR / "boot-nor-mux.json"
REVA_BUDGET = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-a-release" / "phone-budget.json"
EC_DIR = REPO_ROOT / "firmware" / "ec"
EC_PROTOCOL = EC_DIR / "protocol" / "ap_ec_i2c_protocol.json"
AB_DIR = REPO_ROOT / "software" / "ab-image"
AB_BUILDER = AB_DIR / "build_ab_images.py"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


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
    if errs:
        raise AssertionError(f"{label}: report schema/subcode errors: {errs}")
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
    if not SEC_BIN.is_file():
        raise FileNotFoundError(
            f"missing binary {SEC_BIN}; run `make test-tools` or `cargo build -p sec-arch-mcp` first"
        )

    truth_args = _truth_args()
    # Positive Rev B pass
    ok_proc = _run_sec_arch(REVB_INTENT, REVB_MUX, EC_PROTOCOL, truth_args)
    if ok_proc.returncode != 0:
        raise AssertionError(
            f"sec-arch-mcp Rev B positive exited {ok_proc.returncode}: "
            f"stdout={ok_proc.stdout[:400]} stderr={ok_proc.stderr[:400]}"
        )
    ok_rep = _validate_report(ok_proc.stdout, schema, subcodes, "sec-arch Rev B positive")
    if ok_rep.get("errors"):
        raise AssertionError(f"sec-arch-mcp Rev B positive had L1 errors: {ok_rep['errors']}")
    facts = ok_rep.get("facts", {})
    if facts.get("boot_nor_mux_verified") is not True:
        raise AssertionError(f"expected facts.boot_nor_mux_verified=True, got {facts!r}")
    if facts.get("ec_protocol_verified") is not True:
        raise AssertionError(f"expected facts.ec_protocol_verified=True, got {facts!r}")

    base_intent = json.loads(REVB_INTENT.read_text(encoding="utf-8"))
    base_mux = json.loads(REVB_MUX.read_text(encoding="utf-8"))
    base_proto = json.loads(EC_PROTOCOL.read_text(encoding="utf-8"))

    # 5 negative mutations
    with tempfile.TemporaryDirectory(prefix="prefab-sw-sec-") as td:
        tmp = Path(td)

        def expect_fail(
            label: str,
            intent_obj: dict[str, Any],
            mux_obj: dict[str, Any],
            proto_obj: dict[str, Any],
            expected_sub: str,
        ) -> None:
            ip = tmp / f"{label}.intent.json"
            mp = tmp / f"{label}.mux.json"
            pp = tmp / f"{label}.proto.json"
            ip.write_text(json.dumps(intent_obj), encoding="utf-8")
            mp.write_text(json.dumps(mux_obj), encoding="utf-8")
            pp.write_text(json.dumps(proto_obj), encoding="utf-8")
            proc = _run_sec_arch(ip, mp, pp, truth_args)
            if proc.returncode != 3:
                raise AssertionError(
                    f"mutation {label}: expected exit 3, got {proc.returncode}: "
                    f"stdout={proc.stdout[:400]} stderr={proc.stderr[:400]}"
                )
            rep = _validate_report(proc.stdout, schema, subcodes, f"mutation {label}")
            got_subs = {str(d.get("subcode")) for d in rep.get("errors", [])}
            if expected_sub not in got_subs:
                raise AssertionError(
                    f"mutation {label}: expected {expected_sub}, got {sorted(got_subs)}"
                )

        # (a) Drop BB_PCM_* from kill_sw_cell.isolated_signals
        m_a = copy.deepcopy(base_intent)
        for sw in m_a["kill_switches"]:
            if sw["switch_id"] == "kill_sw_cell":
                sw["isolated_signals"] = [
                    s for s in sw["isolated_signals"] if not s.startswith("BB_PCM_")
                ]
        expect_fail("drop_bb_pcm", m_a, base_mux, base_proto, "KILLSWITCH_BACKPOWER_PATH")

        # (b) Replace BB_RI_WAKE with PRIMARY_CLK (token-boundary RI check)
        m_b = copy.deepcopy(base_intent)
        for sw in m_b["kill_switches"]:
            if sw["switch_id"] == "kill_sw_cell":
                sw["isolated_signals"] = [
                    "PRIMARY_CLK" if s == "BB_RI_WAKE" else s for s in sw["isolated_signals"]
                ]
        expect_fail("ri_primary_clk", m_b, base_mux, base_proto, "KILLSWITCH_BACKPOWER_PATH")

        # (c) Non-BootROM SPI1 + break_before_make=false in boot-nor-mux.json
        m_c = copy.deepcopy(base_mux)
        m_c["ap_fspi_bus"] = "ap_spi1"
        m_c["break_before_make"] = False
        expect_fail("bad_nor_mux", base_intent, m_c, base_proto, "ROT_BOOTCHAIN_BROKEN")

        # (d) ec_i2c1_sda_hold_ns=80 (< 100 ns INA232 erratum)
        m_d = copy.deepcopy(base_proto)
        m_d["ec_i2c1_sda_hold_ns"] = 80
        expect_fail("bad_sda_hold", base_intent, base_mux, m_d, "ERRATA_UNMITIGATED")

        # (e) Inject kill-switch-actuating write opcode
        m_e = copy.deepcopy(base_proto)
        m_e["opcodes"].append(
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
        expect_fail("bad_opcode", base_intent, base_mux, m_e, "KILLSWITCH_BACKPOWER_PATH")

    print("[PASS] S1xS2xS3 sec-arch-mcp Rev B positive (exit 0) + 5/5 negative mutations (exit 3)")


def run_subgate(label: str, cmd: list[str]) -> None:
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(
            f"{label} exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    print(f"[PASS] {label}")


def check_c11_python_nor_interop() -> None:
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
            "-o",
            str(cli_bin),
        ]
        comp = subprocess.run(compile_cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        if comp.returncode != 0:
            raise AssertionError(
                f"ec_verify_cli compile failed ({comp.returncode}): {comp.stderr}"
            )

        cases: list[tuple[str, list[str], list[str], int, dict[str, Any]]] = [
            (
                "slot_a_healthy",
                [],
                [],
                0,
                {
                    "ok": True,
                    "selected_slot": 0,
                    "ap_npor_released": True,
                    "bbm_ok": True,
                    "fallback_used": False,
                },
            ),
            (
                "ota_slot_b",
                ["--active-slot", "1", "--sequence", "2", "--tries", "3", "--boot-ok", "0"],
                [],
                0,
                {
                    "ok": True,
                    "selected_slot": 1,
                    "ap_npor_released": True,
                    "bbm_ok": True,
                },
            ),
            (
                "env_meta_a_corrupt_failover",
                ["--corrupt-env-a"],
                [],
                0,
                {
                    "ok": True,
                    "env_source": "env_meta_b",
                    "ap_npor_released": True,
                },
            ),
            (
                "slot_a_tamper_fallback_b",
                ["--tamper-slot-a"],
                [],
                0,
                {
                    "ok": True,
                    "selected_slot": 1,
                    "fallback_used": True,
                    "ap_npor_released": True,
                },
            ),
            (
                "both_slots_tampered_halt",
                ["--tamper-slot-a", "--tamper-slot-b"],
                [],
                3,
                {
                    "ok": False,
                    "ap_npor_released": False,
                },
            ),
            (
                "wrong_tropic01_key_halt",
                [],
                ["--key-hex", "00" * 32],
                3,
                {
                    "ok": False,
                    "ap_npor_released": False,
                },
            ),
        ]

        for name, build_args, cli_args, expected_rc, expected_fields in cases:
            out_dir = tmp / name
            b_proc = subprocess.run(
                [sys.executable, str(AB_BUILDER), "--out-dir", str(out_dir), *build_args],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            if b_proc.returncode != 0:
                raise AssertionError(
                    f"build_ab_images.py ({name}) exited {b_proc.returncode}: {b_proc.stderr}"
                )
            nor_path = out_dir / "u24-nor.bin"
            c_proc = subprocess.run(
                [str(cli_bin), "--verify-nor-image", str(nor_path), *cli_args, "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            if c_proc.returncode != expected_rc:
                raise AssertionError(
                    f"ec_verify_cli ({name}): expected rc={expected_rc}, got {c_proc.returncode}; "
                    f"stdout={c_proc.stdout!r} stderr={c_proc.stderr!r}"
                )
            payload = json.loads(c_proc.stdout)
            for key, val in expected_fields.items():
                if payload.get(key) != val:
                    raise AssertionError(
                        f"ec_verify_cli ({name}): expected {key}={val!r}, got {payload.get(key)!r} "
                        f"in {payload!r}"
                    )

    print("[PASS] S3xS4 C11 ec_verify_cli <-> Python 32 MiB u24-nor.bin interop (6/6 cases)")


def main() -> int:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    if sub_errs:
        for e in sub_errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    check_s1_s2_s3_sec_arch(schema, subcodes)
    run_subgate("S2 check_revb_dts_contract.py", [sys.executable, str(REPO_ROOT / "scripts" / "check_revb_dts_contract.py")])
    run_subgate("S3 test_firmware_ec.py", [sys.executable, str(REPO_ROOT / "scripts" / "test_firmware_ec.py")])
    run_subgate("S4 test_ab_rollback.py", [sys.executable, str(AB_DIR / "test_ab_rollback.py")])
    run_subgate(
        "S4 run_qemu_ab_proof.py --dry-run",
        [sys.executable, str(AB_DIR / "qemu" / "run_qemu_ab_proof.py"), "--dry-run"],
    )
    check_c11_python_nor_interop()
    print("[PASS] check_prefab_sw_track: all 5 cross-slice gates passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
