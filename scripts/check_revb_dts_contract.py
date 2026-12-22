#!/usr/bin/env python3
"""Rev B interface delta contract, pinmux/ballmap collision, DTS/overlay parity,
U43/U44/U45/INA232/sense-index/controller-prop invariants, and negative-mutation
verifier for cellphone-greenfield (ADR 0009).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REVB_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-b-delta"
REVA_DIR = REPO_ROOT / "designs" / "phase4a-carrier" / "rev-a-release"
INTENT_PATH = REVB_DIR / "electrical-intent-revb.json"
REVA_INTENT_PATH = REVA_DIR / "electrical-intent.json"
DELTA_PATH = REVB_DIR / "rev-b-pinmux-delta.json"
MUX_PATH = REVB_DIR / "boot-nor-mux.json"
EC_PROTO_PATH = REPO_ROOT / "firmware" / "ec" / "protocol" / "ap_ec_i2c_protocol.json"
DTS_PATH = REVB_DIR / "rk3588s-openphone-revb.dts"
OVERLAY_PATH = REVB_DIR / "stm32u575_openphone_revb.overlay"
BALLMAP_PATH = REVA_DIR / "rk3588s-ballmap-rev1.1.json"
NETLIST_PATH = REVA_DIR / "netlist-spec.json"
BUDGET_PATH = REVA_DIR / "phone-budget.json"
TXU0304_TRUTH_PATH = REPO_ROOT / "designs" / "phase4a-carrier" / "truths" / "txu0304pwr.component-truth.json"
INTENT_SCHEMA_PATH = REPO_ROOT / "schemas" / "electrical-intent.schema.json"
REPORT_SCHEMA_PATH = REPO_ROOT / "schemas" / "verifier-report.schema.json"
FW_BIN = REPO_ROOT / "tools" / "target" / "debug" / "fw-hil-mcp"
EE_BIN = REPO_ROOT / "tools" / "target" / "debug" / "ee-verify-mcp"
SEC_BIN = REPO_ROOT / "tools" / "target" / "debug" / "sec-arch-mcp"
REMOTE_RUNNER = REPO_ROOT / "scripts" / "run_remote_solver.sh"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


def require(cond: bool, msg: str) -> None:
    """Assertion helper that stays active under `python3 -O`."""
    if not cond:
        raise AssertionError(msg)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_intent_sha256(intent: dict) -> str:
    body = {k: v for k, v in intent.items() if k != "source_sha256"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(raw)


def all_truth_paths() -> list[Path]:
    return sorted(
        list((REPO_ROOT / "designs" / "phase4a-carrier" / "truths").glob("*.component-truth.json"))
        + list((REVA_DIR / "truths").glob("*.component-truth.json"))
    )


def load_all_truths() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in all_truth_paths()]


def verify_source_sha_consistency(intent: dict, delta: dict) -> None:
    reva_intent = json.loads(REVA_INTENT_PATH.read_text(encoding="utf-8"))
    require(
        delta.get("base_source_sha256") == reva_intent.get("source_sha256"),
        f"rev-b-pinmux-delta base_source_sha256 ({delta.get('base_source_sha256')}) "
        f"!= Rev A.2 source_sha256 ({reva_intent.get('source_sha256')})",
    )
    expected_sha = canonical_intent_sha256(intent)
    require(
        intent.get("source_sha256") == expected_sha,
        f"electrical-intent-revb.json source_sha256 ({intent.get('source_sha256')}) "
        f"!= canonical self-hash ({expected_sha})",
    )
    require(
        delta.get("rev_b_source_sha256") == expected_sha,
        f"rev-b-pinmux-delta.json rev_b_source_sha256 ({delta.get('rev_b_source_sha256')}) "
        f"!= electrical-intent-revb.json source_sha256 ({expected_sha})",
    )


def verify_pinmux_and_ballmap(intent: dict, delta: dict) -> tuple[int, int]:
    ballmap = json.loads(BALLMAP_PATH.read_text(encoding="utf-8"))
    valid_balls = {b["ball_id"] for b in ballmap["balls"]}

    u1_balls = [entry["ball_id"] for entry in delta["u1_delta"]]
    missing_balls = [b for b in u1_balls if b not in valid_balls]
    require(not missing_balls, f"Rev B U1 ball(s) missing from ballmap: {missing_balls}")

    seen_u1: set[str] = set()
    dup_u1: list[str] = []
    for b in u1_balls:
        if b in seen_u1:
            dup_u1.append(b)
        seen_u1.add(b)
    require(not dup_u1, f"Duplicate U1 ball(s) in u1_delta: {sorted(set(dup_u1))}")

    freed_u1 = {entry["ball_id"] for entry in delta.get("u1_freed_rev_a_balls", [])}
    freed_overlap = sorted(seen_u1 & freed_u1)
    require(
        not freed_overlap,
        f"U1 ball alias collision between u1_delta and u1_freed_rev_a_balls: {freed_overlap}",
    )

    # Verify unique pad_ids and unique U1 physical balls in pinmux_assignments
    seen_pads: set[str] = set()
    dup_pads: list[str] = []
    ap_ball_re = re.compile(r"^AP_([A-Z]{1,2}\d{1,2})_")
    seen_ap_balls: dict[str, str] = {}
    for p in intent.get("pinmux_assignments", []):
        pad = p["pad_id"]
        if pad in seen_pads:
            dup_pads.append(pad)
        seen_pads.add(pad)
        m = ap_ball_re.match(pad)
        if m:
            ball = m.group(1)
            require(
                ball in valid_balls,
                f"pinmux pad `{pad}` references unknown RK3588S ball `{ball}`",
            )
            require(
                ball not in seen_ap_balls,
                f"Duplicate physical U1 ball `{ball}` across `{seen_ap_balls.get(ball)}` and `{pad}`",
            )
            seen_ap_balls[ball] = pad
    require(not dup_pads, f"Duplicate pad_id(s) in electrical-intent-revb.json: {dup_pads}")

    # Verify unique U3 pins and zero overlap with Rev A.2 netlist
    netlist = json.loads(NETLIST_PATH.read_text(encoding="utf-8"))
    reva_u3_pins: set[str] = set()
    for net in netlist.get("nets", []):
        for pin_ref in net.get("pins", []):
            if isinstance(pin_ref, str) and pin_ref.startswith("U3."):
                reva_u3_pins.add(pin_ref.split(".", 1)[1])

    seen_u3_nums: set[str] = set()
    seen_u3_names: set[str] = set()
    for entry in delta["u3_delta"]:
        pnum = str(entry["pin_number"])
        pname = str(entry["pin_name"])
        require(pnum not in seen_u3_nums, f"Duplicate U3 pin_number `{pnum}` in u3_delta")
        require(pname not in seen_u3_names, f"Duplicate U3 pin_name `{pname}` in u3_delta")
        seen_u3_nums.add(pnum)
        seen_u3_names.add(pname)

    u3_overlap = sorted(reva_u3_pins & seen_u3_nums)
    require(
        not u3_overlap,
        f"Rev B U3 pin collision(s) with Rev A.2 netlist: {u3_overlap}",
    )

    checks = " | ".join(delta.get("datasheet_checks_required", []))
    require(
        "AR37" in checks and "FSPI_D1_M2" in checks and "FSPI_D2_M2" in checks,
        "rev-b-pinmux-delta datasheet_checks_required missing AR37 FSPI_D1_M2/D2_M2 check",
    )
    require(
        "0x00008000" in checks and "boot_idb" in checks,
        "rev-b-pinmux-delta datasheet_checks_required missing RK3588S BootROM 0x00008000 boot_idb check",
    )
    require(
        "AP_RESET_SENSE" in checks,
        "rev-b-pinmux-delta datasheet_checks_required missing AP_RESET_SENSE warm-reset gate check",
    )

    return len(delta["u1_delta"]), len(delta["u3_delta"])


def verify_revb_hardware_invariants(intent: dict, delta: dict, mux: dict) -> None:
    instances = {inst["hierarchical_id"]: inst for inst in intent.get("instances", [])}
    pinmux = intent.get("pinmux_assignments", [])
    links = {lnk["link_id"]: lnk for lnk in intent.get("bus_links", [])}
    switches = {sw["switch_id"]: sw for sw in intent.get("kill_switches", [])}

    # 1. F06: U44 must be TXU0304PWR (3+1) matching truth_sha256 + U45 A/B/D wiring + SW1 isolation
    u44 = instances.get("audio.bb_pcm_iso.U44")
    require(u44 is not None, "Missing instance audio.bb_pcm_iso.U44")
    require(
        u44["mpn"] == "TXU0304PWR",
        f"U44 MPN must be TXU0304PWR (3+1), got `{u44['mpn']}`",
    )
    expected_txu0304_sha = sha256_bytes(TXU0304_TRUTH_PATH.read_bytes())
    require(
        u44.get("truth_sha256") == expected_txu0304_sha,
        f"U44 truth_sha256 ({u44.get('truth_sha256')}) != {expected_txu0304_sha}",
    )
    u44_pcm_sigs = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "audio.bb_pcm_iso.U44" and p.get("bus_id") == "bb_pcm_i2s"
    }
    require(
        u44_pcm_sigs == {"A1", "A2", "A3", "A4Y"},
        f"U44 bb_pcm_i2s signals must be 3+1 {{A1, A2, A3, A4Y}}, got {sorted(u44_pcm_sigs)}",
    )
    u44_oe = [
        p for p in pinmux if p["peripheral"] == "audio.bb_pcm_iso.U44" and p["signal"] == "OE"
    ]
    require(bool(u44_oe), "U44 missing SW1-gated OE pinmux entry")

    u45 = instances.get("audio.pcm_mux.U45")
    require(u45 is not None and u45["mpn"] == "TMUX1574PWR", "U45 must be TMUX1574PWR")
    u45_a = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "audio.pcm_mux.U45" and p.get("bus_id") == "ap_i2s0"
    }
    u45_b = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "audio.pcm_mux.U45" and p.get("bus_id") == "bb_pcm_i2s"
    }
    u45_sel = [
        p for p in pinmux if p["peripheral"] == "audio.pcm_mux.U45" and p["signal"] == "SEL"
    ]
    u8_d = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "audio.codec.U8" and p.get("bus_id") == "codec_aif_i2s"
    }
    require(
        len(u45_a) == 4 and all(s.startswith(("S1A", "S2A", "S3A", "S4A")) for s in u45_a),
        f"U45 A-side (ap_i2s0) must wire S1A-S4A, got {sorted(u45_a)}",
    )
    require(
        len(u45_b) == 4 and all(s.startswith(("S1B", "S2B", "S3B", "S4B")) for s in u45_b),
        f"U45 B-side (bb_pcm_i2s) must wire S1B-S4B, got {sorted(u45_b)}",
    )
    require(bool(u45_sel), "U45 missing SEL pinmux entry")
    require(
        u8_d == {"SCLK", "LRCK", "DSDIN", "ASDOUT"},
        f"U45 D-side -> U8 codec_aif_i2s signals mismatch: {sorted(u8_d)}",
    )

    cell_iso = set(switches.get("kill_sw_cell", {}).get("isolated_signals", []))
    required_cell_iso = {
        "BB_USB_DP",
        "BB_USB_DM",
        "BB_PCM_CLK",
        "BB_PCM_SYNC",
        "BB_PCM_DIN",
        "BB_PCM_DOUT",
        "BB_RI_WAKE",
    }
    require(
        required_cell_iso.issubset(cell_iso),
        f"kill_sw_cell.isolated_signals missing {sorted(required_cell_iso - cell_iso)}",
    )

    # 2. F01: U43 A-side = EC (ec_spi3), B-side = AP (ap_fspi_m2, 4-ch only), D-side = U24, + SEL/EN_N
    require(mux["flash_ref"] == "memory.boot_nor.U24", "boot-nor-mux flash_ref mismatch")
    require(mux["mux_ref"] == "security.nor_mux.U43", "boot-nor-mux mux_ref mismatch")
    require(mux["mux_mpn"] == "TMUX1574PWR", "boot-nor-mux mux_mpn mismatch")
    require(mux["flash_ref"] in instances, "boot-nor-mux flash_ref missing from instances")
    u43 = instances.get(mux["mux_ref"])
    require(
        u43 is not None and u43["mpn"] == mux["mux_mpn"],
        "U43 instance missing or MPN mismatches boot-nor-mux.json",
    )

    ec_spi3_sigs = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "security.nor_mux.U43" and p.get("bus_id") == mux["ec_spi_bus"]
    }
    ap_fspi_sigs = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "security.nor_mux.U43" and p.get("bus_id") == mux["ap_fspi_bus"]
    }
    nor_d_sigs = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "memory.boot_nor.U24" and p.get("bus_id") == "boot_nor_spi"
    }
    u43_ctrl_sigs = {
        p["signal"]
        for p in pinmux
        if p["peripheral"] == "security.nor_mux.U43" and not p.get("bus_id")
    }
    require(
        ec_spi3_sigs == {"S1A_CS_N", "S2A_SCK", "S3A_MOSI", "S4A_MISO"},
        f"U43 A-side (ec_spi3) must be EC SPI3 S1A-S4A, got {sorted(ec_spi3_sigs)}",
    )
    require(
        ap_fspi_sigs == {"S1B_CS0N", "S2B_CLK", "S3B_D0", "S4B_D1"},
        f"U43 B-side (ap_fspi_m2) must be 4-ch AP FSPI S1B-S4B, got {sorted(ap_fspi_sigs)}",
    )
    require(
        nor_d_sigs == {"CS_N", "CLK", "DI_IO0", "DO_IO1"},
        f"U43 D-side (boot_nor_spi -> U24) must be 4-ch CS_N/CLK/DI_IO0/DO_IO1, got {sorted(nor_d_sigs)}",
    )
    require(
        {"SEL", "EN_N"}.issubset(u43_ctrl_sigs),
        f"U43 missing SEL/EN_N control entries, got {sorted(u43_ctrl_sigs)}",
    )

    u1_by_ball = {e["ball_id"]: e for e in delta["u1_delta"]}
    for qball in ("AT38", "AT40"):
        entry = u1_by_ball.get(qball)
        require(
            entry is not None
            and entry.get("rev_b_signal") == "RESERVED_QUAD_SPI_PHASE6"
            and entry.get("target_ref") == "unconnected",
            f"U1 ball {qball} must be marked RESERVED_QUAD_SPI_PHASE6 / unconnected in rev-b-pinmux-delta.json",
        )

    for lid, fdom in (("link_ec_nor_spi", "dom_ec"), ("link_ap_nor_fspi", "dom_ap")):
        lnk = links.get(lid)
        require(
            lnk is not None
            and lnk["from_domain"] == fdom
            and lnk["to_domain"] == "dom_rot"
            and lnk["bus_type"] == "spi"
            and lnk["layer_class"] == "buried_shielded",
            f"bus_link `{lid}` missing or invalid: {lnk}",
        )

    # 3. F05: ec_i2c1 INA232 exact address parity (U27=0x48, U28=0x49, U30=0x4a, U31=0x4b)
    expected_ina = {
        "telemetry.ina_vsys.U27": "0x48",
        "telemetry.ina_bb.U28": "0x49",
        "telemetry.ina_cpu.U30": "0x4a",
        "telemetry.ina_logic.U31": "0x4b",
    }
    found_ina: dict[str, set[str]] = {}
    for p in pinmux:
        if p.get("bus_id") == "ec_i2c1" and p["peripheral"].startswith("telemetry.ina_"):
            found_ina.setdefault(p["peripheral"], set()).add(
                str(p.get("i2c_addr_7bit", "")).lower()
            )
    require(
        set(found_ina.keys()) == set(expected_ina.keys()),
        f"ec_i2c1 INA232 peripheral set mismatch: {sorted(found_ina.keys())}",
    )
    for periph, addr in expected_ina.items():
        require(
            found_ina[periph] == {addr},
            f"ec_i2c1 {periph} address mismatch: expected {addr}, got {found_ina[periph]}",
        )
    for lid, addr in (
        ("link_ec_ina_vsys_i2c", "0x48"),
        ("link_ec_ina_bb_i2c", "0x49"),
        ("link_ec_ina_cpu_i2c", "0x4a"),
        ("link_ec_ina_logic_i2c", "0x4b"),
    ):
        require(
            links.get(lid, {}).get("shared_bus_address", "").lower() == addr,
            f"bus_link `{lid}` shared_bus_address != {addr}",
        )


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


def verify_dts_and_overlay_semantics(dts_text: str, ov_text: str) -> None:
    require(
        "openphone,min-sda-hold-ns = <100>;" in ov_text,
        "EC overlay missing INA232 openphone,min-sda-hold-ns = <100>;",
    )

    # P3-2: Canonical SW1..SW5 sense-index order in overlay
    expected_switches = [
        ("kill_sw_cell", "cellular", 0),
        ("kill_sw_wifi", "wifi_bt", 1),
        ("kill_sw_mic", "microphone", 2),
        ("kill_sw_cam", "camera", 3),
        ("kill_sw_gnss", "gnss", 4),
    ]
    for sw_node, domain, idx in expected_switches:
        needle = (
            f"\t\t{sw_node} {{\n"
            f'\t\t\tlabel = "{sw_node}";\n'
            f'\t\t\topenphone,domain = "{domain}";\n'
            f"\t\t\topenphone,sense-index = <{idx}>;"
        )
        require(
            needle in ov_text,
            f"EC overlay missing canonical sense-index <{idx}> for {sw_node} ({domain})",
        )

    # F21: Zero synthetic reg = <0x0>; controller child node on ap_ec_i2c in both DTS and overlay
    for label, text, end_marker in (
        ("DTS", dts_text, "\n\t};"),
        ("EC overlay", ov_text, "\n\t\t};"),
    ):
        start = text.find("ap_ec_i2c {")
        require(start != -1, f"{label} missing ap_ec_i2c bus node")
        end = text.find(end_marker, start)
        require(end != -1, f"{label} malformed ap_ec_i2c block")
        block = text[start:end]
        require(
            "ap-core-u1@0" not in block and "reg = <0x0>;" not in block,
            f"{label} ap_ec_i2c leaked synthetic controller child node / reg = <0x0>:\n{block}",
        )
        require(
            'openphone,controller-peripheral = "ap.core.U1";' in block
            and 'openphone,controller-signals = "I2C2_SCL_M0", "I2C2_SDA_M0";' in block
            and "ec-ctrl-u3@38 {" in block
            and "reg = <0x38>;" in block,
            f"{label} ap_ec_i2c missing controller properties or real 0x38 target:\n{block}",
        )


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
        require(
            proc.returncode == 0,
            f"fw-hil-mcp export failed (rc={proc.returncode}): {proc.stderr}",
        )
        got_dts = (Path(tmp) / "revb-report.dts").read_bytes()
        got_ov = (Path(tmp) / "ec-zephyr.overlay").read_bytes()

    require(
        got_dts == expected_dts,
        f"DTS parity mismatch: committed={sha256_bytes(expected_dts)} exported={sha256_bytes(got_dts)}",
    )
    require(
        got_ov == expected_ov,
        f"EC overlay parity mismatch: committed={sha256_bytes(expected_ov)} exported={sha256_bytes(got_ov)}",
    )
    verify_dts_and_overlay_semantics(
        expected_dts.decode("utf-8"), expected_ov.decode("utf-8")
    )
    return sha256_bytes(expected_dts), sha256_bytes(expected_ov)


def verify_ee_eval() -> None:
    cmd = [str(EE_BIN), "eval", str(INTENT_PATH), "--budget", str(BUDGET_PATH)]
    for tf in all_truth_paths():
        cmd.extend(["--truth", str(tf)])
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    require(
        proc.returncode == 0,
        f"ee-verify-mcp eval exited {proc.returncode}: {proc.stdout}\n{proc.stderr}",
    )
    report = json.loads(proc.stdout)
    require(
        bool(report.get("ok")) and report.get("summary", {}).get("errors", 0) == 0,
        f"ee-verify-mcp reported L1 error(s): {report}",
    )


def verify_sec_eval() -> None:
    cmd = [
        str(SEC_BIN),
        "eval",
        str(INTENT_PATH),
        "--budget",
        str(BUDGET_PATH),
        "--boot-nor-mux",
        str(MUX_PATH),
    ]
    if EC_PROTO_PATH.is_file():
        cmd.extend(["--ec-protocol", str(EC_PROTO_PATH)])
    for tf in all_truth_paths():
        cmd.extend(["--truth", str(tf)])
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    require(
        proc.returncode == 0,
        f"sec-arch-mcp eval exited {proc.returncode}: {proc.stdout}\n{proc.stderr}",
    )
    report = json.loads(proc.stdout)
    require(
        bool(report.get("ok")) and report.get("summary", {}).get("errors", 0) == 0,
        f"sec-arch-mcp reported L1 error(s): {report}",
    )
    require(
        report.get("facts", {}).get("boot_nor_mux_verified") is True,
        f"sec-arch-mcp boot_nor_mux_verified not true: {report}",
    )


def verify_negative_mutations(
    intent: dict,
    truths: list[dict],
    dts_text: str,
    report_schema: dict,
    subcodes: set[str],
) -> None:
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
        require(rc == 3, f"negative case `{name}` exited {rc} (expected 3): {report}")
        errs = validate_schemas.validate_instance(report, report_schema, report_schema)
        errs.extend(validate_schemas.check_report_subcodes(report, subcodes))
        require(not errs, f"negative case `{name}` report failed schema/subcodes: {errs}")
        emitted = {d["subcode"] for d in report.get("errors", []) if "subcode" in d}
        require(
            expected_sub in emitted,
            f"negative case `{name}` missing `{expected_sub}` (emitted={sorted(emitted)})",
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
                "dtc -I dts -O dtb -Werror -o /tmp/revb.dtb /work/revb.dts && "
                "dtc -I dts -O dtb -Werror -o /tmp/ec.dtb /work/ec.overlay",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        require(
            proc.returncode == 0,
            f"remote dtc failed (rc={proc.returncode}): {proc.stderr}",
        )
    return "PASS (dtc -I dts -O dtb -Werror clean on both .dts and .overlay)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Phase 4a Rev B interface delta & DTS contract.")
    ap.add_argument(
        "--remote",
        action="store_true",
        help="Compile .dts and .overlay with dtc inside cellphone-solvers:v0.1.0 when CG_SOLVER_HOST is set.",
    )
    args = ap.parse_args()

    for req in (INTENT_PATH, DELTA_PATH, MUX_PATH, DTS_PATH, OVERLAY_PATH, FW_BIN, EE_BIN, SEC_BIN):
        if not req.is_file():
            print(f"ERROR: missing required file {req}", file=sys.stderr)
            return 1

    intent = json.loads(INTENT_PATH.read_text(encoding="utf-8"))
    delta = json.loads(DELTA_PATH.read_text(encoding="utf-8"))
    mux = json.loads(MUX_PATH.read_text(encoding="utf-8"))
    intent_schema = json.loads(INTENT_SCHEMA_PATH.read_text(encoding="utf-8"))
    report_schema = json.loads(REPORT_SCHEMA_PATH.read_text(encoding="utf-8"))
    subcodes, sub_errs = validate_schemas.load_contract_subcodes()
    if sub_errs:
        print(f"ERROR: {sub_errs}", file=sys.stderr)
        return 1

    # 1. Schema validation & source_sha256 consistency
    schema_errs = validate_schemas.validate_instance(intent, intent_schema, intent_schema)
    if schema_errs:
        print(f"ERROR: electrical-intent-revb.json failed schema: {schema_errs}", file=sys.stderr)
        return 1
    verify_source_sha_consistency(intent, delta)

    # 2. Ballmap + unique U1/U3 + Rev A.2 U3 collision checks
    u1_count, u3_count = verify_pinmux_and_ballmap(intent, delta)

    # 3. Rev B hardware invariants (U44 TXU0304PWR 3+1, U45 A/B/D, U43 A/B 4-ch, INA232 parity)
    verify_revb_hardware_invariants(intent, delta, mux)

    # 4. Clean fw-hil-mcp eval with committed DTS + all truths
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

    # 5. Byte-for-byte export parity (.dts + .overlay) & sense-index / controller props
    dts_sha_exp, ov_sha_exp = verify_export_parity()
    require(dts_sha_exp == dts_sha, f"DTS SHA mismatch: {dts_sha_exp} != {dts_sha}")

    # 6. ee-verify-mcp eval + sec-arch-mcp eval (0 L1 errors)
    verify_ee_eval()
    verify_sec_eval()

    # 7. 4 negative mutations
    verify_negative_mutations(intent, truths, dts_text, report_schema, subcodes)

    remote_note = verify_remote_dtc() if args.remote else "not requested"
    print(
        f"[PASS] check_revb_dts_contract.py: schema+SHA OK, U1 balls={u1_count} unique/verified, "
        f"U3 pins={u3_count} unique/zero Rev A.2 collisions, U44=TXU0304PWR(3+1), U43=A:EC/B:AP(4-ch), "
        f"INA232=0x48..0x4b, fw-hil=exit 0 (dts={dts_sha[:12]}), overlay parity+sense-index OK "
        f"(ov={ov_sha_exp[:12]}), ee-verify=exit 0, sec-arch=exit 0, 4/4 negative mutations caught, "
        f"remote_dtc={remote_note}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
