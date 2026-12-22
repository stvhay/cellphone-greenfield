#!/usr/bin/env python3
"""Rev B interface delta contract, pinmux/ballmap collision, DTS/overlay parity,
and negative-mutation verifier for cellphone-greenfield (ADR 0009).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REVB_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-b-delta"
REVA_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-a-release"
INTENT_PATH = REVB_DIR / "electrical-intent-revb.json"
DELTA_PATH = REVB_DIR / "rev-b-pinmux-delta.json"
MUX_PATH = REVB_DIR / "boot-nor-mux.json"
DTS_PATH = REVB_DIR / "rk3588s-openphone-revb.dts"
OVERLAY_PATH = REVB_DIR / "stm32u575_openphone_revb.overlay"
BALLMAP_PATH = REVA_DIR / "rk3588s-ballmap-rev1.1.json"
NETLIST_PATH = REVA_DIR / "netlist-spec.json"
BUDGET_PATH = REVA_DIR / "phone-budget.json"
INTENT_SCHEMA_PATH = REPO_ROOT / "schemas" / "electrical-intent.schema.json"
REPORT_SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"
FW_BIN = REPO_ROOT / "tools" / "target" / "debug" / "fw-hil-mcp"
EE_BIN = REPO_ROOT / "tools" / "target" / "debug" / "ee-verify-mcp"
REMOTE_RUNNER = REPO_ROOT / "scripts" / "run_remote_solver.sh"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_all_truths() -> list[dict]:
    truth_files = sorted(
        list((REPO_ROOT / "designs" / "phase4a-carrier" / "truths").glob("*.component-truth.json"))
        + list((REVA_DIR / "truths").glob("*.component-truth.json"))
    )
    return [json.loads(p.read_text(encoding="utf-8")) for p in truth_files]


def verify_pinmux_and_ballmap(delta: dict) -> tuple[int, int]:
    ballmap = json.loads(BALLMAP_PATH.read_text(encoding="utf-8"))
    valid_balls = {b["ball_id"] for b in ballmap["balls"]}
    missing_balls = [
        entry["ball_id"] for entry in delta["u1_delta"] if entry["ball_id"] not in valid_balls
    ]
    if missing_balls:
        raise AssertionError(f"Rev B U1 ball(s) missing from ballmap: {missing_balls}")

    netlist = json.loads(NETLIST_PATH.read_text(encoding="utf-8"))
    reva_u3_pins: set[str] = set()
    for net in netlist.get("nets", []):
        for pin_ref in net.get("pins", []):
            if isinstance(pin_ref, str) and pin_ref.startswith("U3."):
                reva_u3_pins.add(pin_ref.split(".", 1)[1])

    revb_u3_pins = {str(entry["pin_number"]) for entry in delta["u3_delta"]}
    u3_overlap = sorted(reva_u3_pins & revb_u3_pins)
    if u3_overlap:
        raise AssertionError(f"Rev B U3 pin collision(s) with Rev A.2 netlist: {u3_overlap}")

    return len(delta["u1_delta"]), len(delta["u3_delta"])


def run_fw_eval_bundle(bundle: dict) -> tuple[int, dict]:
    proc = subprocess.run(
        [str(FW_BIN), "eval", "-"],
        input=json.dumps(bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"fw-hil-mcp produced non-JSON stdout (rc={proc.returncode}): {proc.stderr}"
        ) from exc
    return proc.returncode, payload


def verify_export_parity() -> tuple[str, str]:
    expected_dts = DTS_PATH.read_bytes()
    expected_ov = OVERLAY_PATH.read_bytes()

    with tempfile.TemporaryDirectory(prefix="cg_revb_export_") as tmp:
        out_json = Path(tmp) / "revb-report.json"
        proc = subprocess.run(
            [str(FW_BIN), "export", str(INTENT_PATH), "--out", str(out_json), "--no-meta"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"fw-hil-mcp export failed (rc={proc.returncode}): {proc.stderr}")
        got_dts = (Path(tmp) / "revb-report.dts").read_bytes()
        got_ov = (Path(tmp) / "ec-zephyr.overlay").read_bytes()

    if got_dts != expected_dts:
        raise AssertionError(
            f"DTS parity mismatch: committed={sha256_bytes(expected_dts)} exported={sha256_bytes(got_dts)}"
        )
    if got_ov != expected_ov:
        raise AssertionError(
            f"EC overlay parity mismatch: committed={sha256_bytes(expected_ov)} exported={sha256_bytes(got_ov)}"
        )
    ov_text = expected_ov.decode("utf-8")
    if "openphone,min-sda-hold-ns = <100>;" not in ov_text:
        raise AssertionError("EC overlay missing INA232 openphone,min-sda-hold-ns = <100>;")
    return sha256_bytes(expected_dts), sha256_bytes(expected_ov)


def verify_ee_eval() -> None:
    cmd = [str(EE_BIN), "eval", str(INTENT_PATH), "--budget", str(BUDGET_PATH)]
    for tf in sorted(
        list((REPO_ROOT / "designs" / "phase4a-carrier" / "truths").glob("*.component-truth.json"))
        + list((REVA_DIR / "truths").glob("*.component-truth.json"))
    ):
        cmd.extend(["--truth", str(tf)])
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(
            f"ee-verify-mcp eval exited {proc.returncode}: {proc.stdout}\n{proc.stderr}"
        )
    report = json.loads(proc.stdout)
    if not report.get("ok") or report.get("summary", {}).get("errors", 0) != 0:
        raise AssertionError(f"ee-verify-mcp reported L1 error(s): {report}")


def verify_negative_mutations(
    intent: dict,
    truths: list[dict],
    dts_text: str,
    report_schema: dict,
    subcodes: set[str],
) -> None:
    cases: list[tuple[str, str, callable]] = []

    def mut_pad_collision(b: dict) -> None:
        b["intent"]["pinmux_assignments"].append(
            {
                "pad_id": "AP_AH39_UART2_TX_M0",
                "peripheral": "camera.csi_iso.U40",
                "signal": "CAM_I2C_SCL",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "I2C1_M0",
                "bus_id": "ap_i2c1_m0",
            }
        )

    def mut_voltage_conflict(b: dict) -> None:
        b["intent"]["pinmux_assignments"].append(
            {
                "pad_id": "MUT_BAD_3V3_ON_1V8",
                "peripheral": "audio.pcm_mux.U45",
                "signal": "SEL",
                "bank_rail": "1V8_AON",
                "peer_io_v": 3.3,
                "mux_mode": "GPIO_PP",
            }
        )

    def mut_i2c_0x38_collision(b: dict) -> None:
        b["intent"]["pinmux_assignments"].append(
            {
                "pad_id": "MUT_DUP_0X38",
                "peripheral": "sensors.aux.U99",
                "signal": "SCL",
                "bank_rail": "1V8_AON",
                "peer_io_v": 1.8,
                "mux_mode": "I2C2_M0",
                "bus_id": "ap_ec_i2c",
                "i2c_addr_7bit": "0x38",
            }
        )

    def mut_drifted_dts(b: dict) -> None:
        b["existing_dts"] = '/dts-v1/; / { model = "drifted-revb"; };\n'

    cases = [
        ("pad_collision", "PINMUX_CONFLICT", mut_pad_collision),
        ("voltage_3v3_on_1v8_aon", "IO_BANK_VOLTAGE_CONFLICT", mut_voltage_conflict),
        ("i2c_0x38_collision", "BUS_ADDR_COLLISION", mut_i2c_0x38_collision),
        ("drifted_dts", "DTS_NETLIST_DRIFT", mut_drifted_dts),
    ]

    for name, expected_sub, mutate in cases:
        bundle = {
            "intent": copy.deepcopy(intent),
            "truths": truths,
            "existing_dts": dts_text,
        }
        mutate(bundle)
        rc, report = run_fw_eval_bundle(bundle)
        if rc != 3:
            raise AssertionError(f"negative case `{name}` exited {rc} (expected 3): {report}")
        errs = validate_schemas.validate_instance(report, report_schema, report_schema)
        errs.extend(validate_schemas.check_report_subcodes(report, subcodes))
        if errs:
            raise AssertionError(f"negative case `{name}` report failed schema/subcodes: {errs}")
        emitted = {d["subcode"] for d in report.get("errors", []) if "subcode" in d}
        if expected_sub not in emitted:
            raise AssertionError(
                f"negative case `{name}` missing `{expected_sub}` (emitted={sorted(emitted)})"
            )


def verify_remote_dtc() -> str:
    host = os.environ.get("CG_SOLVER_HOST", "").strip()
    if not host:
        return "skipped (CG_SOLVER_HOST not set)"
    with tempfile.TemporaryDirectory(prefix="cg_revb_dtc_") as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "revb.dts").write_bytes(DTS_PATH.read_bytes())
        (tmp_path / "ec.overlay").write_bytes(OVERLAY_PATH.read_bytes())
        proc = subprocess.run(
            [
                str(REMOTE_RUNNER),
                "--workdir",
                str(tmp_path),
                "--",
                "sh",
                "-c",
                "dtc -I dts -O dtb -o /tmp/revb.dtb /work/revb.dts && "
                "dtc -I dts -O dtb -o /tmp/ec.dtb /work/ec.overlay",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"remote dtc failed (rc={proc.returncode}): {proc.stderr}")
    return "PASS (dtc -I dts -O dtb clean on both .dts and .overlay)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Phase 4a Rev B interface delta & DTS contract.")
    ap.add_argument(
        "--remote",
        action="store_true",
        help="Compile .dts and .overlay with dtc inside cellphone-solvers:v0.1.0 when CG_SOLVER_HOST is set.",
    )
    args = ap.parse_args()

    for req in (INTENT_PATH, DELTA_PATH, MUX_PATH, DTS_PATH, OVERLAY_PATH, FW_BIN, EE_BIN):
        if not req.is_file():
            print(f"ERROR: missing required file {req}", file=sys.stderr)
            return 1

    intent = json.loads(INTENT_PATH.read_text(encoding="utf-8"))
    delta = json.loads(DELTA_PATH.read_text(encoding="utf-8"))
    intent_schema = json.loads(INTENT_SCHEMA_PATH.read_text(encoding="utf-8"))
    report_schema = json.loads(REPORT_SCHEMA_PATH.read_text(encoding="utf-8"))
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    if sub_errs:
        print(f"ERROR: {sub_errs}", file=sys.stderr)
        return 1

    # 1. Schema validation
    schema_errs = validate_schemas.validate_instance(intent, intent_schema, intent_schema)
    if schema_errs:
        print(f"ERROR: electrical-intent-revb.json failed schema: {schema_errs}", file=sys.stderr)
        return 1

    # 2. Ballmap + Rev A.2 U3 collision checks
    u1_count, u3_count = verify_pinmux_and_ballmap(delta)

    # 3. Clean fw-hil-mcp eval with committed DTS + all truths
    truths = load_all_truths()
    dts_text = DTS_PATH.read_text(encoding="utf-8")
    clean_bundle = {
        "intent": intent,
        "truths": truths,
        "existing_dts": dts_text,
    }
    rc, clean_report = run_fw_eval_bundle(clean_bundle)
    if rc != 0:
        print(f"ERROR: clean Rev B fw-hil-mcp eval exited {rc}: {clean_report}", file=sys.stderr)
        return 1
    clean_errs = validate_schemas.validate_instance(clean_report, report_schema, report_schema)
    clean_errs.extend(validate_schemas.check_report_subcodes(clean_report, subcodes))
    if clean_errs:
        print(f"ERROR: clean Rev B report failed oracle: {clean_errs}", file=sys.stderr)
        return 1
    if "errors" in clean_report or "warnings" in clean_report or "tool" in clean_report:
        print(f"ERROR: clean Rev B report violated silent-when-clean: {clean_report}", file=sys.stderr)
        return 1
    dts_sha = sha256_bytes(DTS_PATH.read_bytes())
    if clean_report.get("facts", {}).get("generated_dts_sha256") != dts_sha:
        print("ERROR: generated_dts_sha256 does not match committed DTS", file=sys.stderr)
        return 1

    # 4. Byte-for-byte export parity (.dts + .overlay)
    dts_sha_exp, ov_sha_exp = verify_export_parity()
    assert dts_sha_exp == dts_sha

    # 5. ee-verify-mcp eval (0 L1 errors)
    verify_ee_eval()

    # 6. 4 negative mutations
    verify_negative_mutations(intent, truths, dts_text, report_schema, subcodes)

    remote_note = verify_remote_dtc() if args.remote else "not requested"
    print(
        f"[PASS] check_revb_dts_contract.py: schema OK, U1 balls={u1_count} verified, "
        f"U3 pins={u3_count} zero Rev A.2 collisions, fw-hil=exit 0 (dts={dts_sha[:12]}), "
        f"overlay parity OK (ov={ov_sha_exp[:12]}), ee-verify=exit 0, "
        f"4/4 negative mutations caught, remote_dtc={remote_note}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
