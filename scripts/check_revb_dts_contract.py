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
import math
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
AUDIT_PATH = REVB_DIR / "silicon-bsdl-audit.json"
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


REVA_U1_MOVE_ALLOWLIST: dict[str, tuple[str, str]] = {
    "AR38": ("AP_WIFI_SDIO_D0", "moved_from_sdio_m1_to_fspi_m2"),
    "AR37": ("AP_WIFI_SDIO_D1", "moved_from_sdio_m1_to_fspi_m2"),
    "AT38": ("AP_WIFI_SDIO_D2", "reserved_quad_spi_phase6"),
    "AT40": ("AP_WIFI_SDIO_D3", "reserved_quad_spi_phase6"),
    "AV38": ("AP_WIFI_SDIO_CLK", "moved_from_sdio_m1_to_fspi_m2"),
    "AH39": ("AP_CAM_I2C_SCL", "reassigned_from_cam_i2c"),
    "AH40": ("AP_CAM_I2C_SDA", "reassigned_from_cam_i2c"),
}

FREE_BALL_CHANGE_TYPES = {
    "added",
    "moved_from_sdio_m1_to_sdmmc",
    "moved_from_ah39",
    "moved_from_ah40",
}

REVA_U1_RETAIN_ALLOWLIST: dict[str, str] = {
    "AW6": "AP_BB_USB_DP",
    "AV6": "AP_BB_USB_DM",
}

RESERVED_QUAD_SPI_EXPECTED_AF = {
    "AT38": "FSPI_D2_M2",
    "AT40": "FSPI_D3_M2",
}


def _mux_mode_matches_ballmap(
    ball: str,
    mux_mode: str,
    pad_id: str,
    af_tokens: set[str],
) -> tuple[bool, str]:
    """Verify an AP_<BALL>_* pinmux entry's mux_mode & signal against RK3588S physical AFs."""
    prefix = f"AP_{ball}_"
    if not pad_id.startswith(prefix):
        return False, f"pad_id `{pad_id}` does not start with `{prefix}`"
    pad_sig = pad_id[len(prefix) :]

    # Documented Rev 1.1 ballmap erratum: AR37 carries FSPI_D2_M2 in Table 2-1 while
    # Rev B treats AR37 as FSPI_D1_M2 (flagged in datasheet_checks_required).
    if ball == "AR37" and mux_mode == "FSPI_M2" and pad_sig == "FSPI_D1_M2":
        if "FSPI_D2_M2" in af_tokens:
            return True, "FSPI_D1_M2 (AR37 erratum verified against FSPI_D2_M2)"
        return False, f"AR37 ballmap missing expected FSPI_D2_M2 erratum token: {sorted(af_tokens)}"

    if mux_mode == "USB2_OTG0":
        expected_tok = f"TYPEC0_{pad_sig}"
        if expected_tok in af_tokens:
            return True, expected_tok
        return False, f"USB2_OTG0 token `{expected_tok}` not in {sorted(af_tokens)}"

    if mux_mode.upper().startswith("GPIO"):
        for tok in af_tokens:
            if tok.upper() == mux_mode.upper():
                return True, tok
        return False, f"GPIO mux_mode `{mux_mode}` not in {sorted(af_tokens)}"

    if mux_mode == "SARADC_IN0_BOOT":
        if pad_sig == "SARADC_IN0_BOOT" and "SARADC_IN0_BOOT" in af_tokens:
            return True, "SARADC_IN0_BOOT"
        return False, f"SARADC_IN0_BOOT mismatch on `{ball}`: {sorted(af_tokens)}"

    # Controller-instance mux modes with _M<n> suffix (e.g., I2C2_M0, SPI0_M2, FSPI_M2, UART2_M0)
    m_inst = re.match(r"^([A-Z0-9]+)_M(\d+)$", mux_mode)
    if m_inst:
        ctrl, inst = m_inst.group(1), m_inst.group(2)
        if not (pad_sig.startswith(f"{ctrl}_") and pad_sig.endswith(f"_M{inst}")):
            return (
                False,
                f"pad signal `{pad_sig}` does not match controller mux_mode `{mux_mode}`",
            )
        if pad_sig in af_tokens:
            return True, pad_sig
        return False, f"physical AF `{pad_sig}` not in ball `{ball}` AFs {sorted(af_tokens)}"

    # Non-M-suffixed controller families (SDMMC, I2S0, USB30_HOST2, USB20_HOST0)
    if mux_mode in {"SDMMC", "I2S0"}:
        if not pad_sig.startswith(f"{mux_mode}_"):
            return (
                False,
                f"pad signal `{pad_sig}` does not match controller mux_mode `{mux_mode}`",
            )
        if pad_sig in af_tokens:
            return True, pad_sig
        return False, f"physical AF `{pad_sig}` not in ball `{ball}` AFs {sorted(af_tokens)}"

    if mux_mode in {"USB30_HOST2", "USB20_HOST0"}:
        if pad_sig in af_tokens:
            return True, pad_sig
        return False, f"physical AF `{pad_sig}` not in ball `{ball}` AFs {sorted(af_tokens)}"

    return False, f"unrecognized RK3588S mux_mode `{mux_mode}` on `{pad_id}`"


def verify_pinmux_and_ballmap(intent: dict, delta: dict) -> tuple[int, int]:
    ballmap = json.loads(BALLMAP_PATH.read_text(encoding="utf-8"))
    ballmap_by_id = {b["ball_id"]: b for b in ballmap["balls"]}
    valid_balls = set(ballmap_by_id.keys())

    netlist = json.loads(NETLIST_PATH.read_text(encoding="utf-8"))
    reva_u1_nets: dict[str, str] = {}
    reva_u3_pins: set[str] = set()
    for net in netlist.get("nets", []):
        net_name = str(net.get("name", ""))
        for pin_ref in net.get("pins", []):
            if not isinstance(pin_ref, str):
                continue
            if pin_ref.startswith("U1."):
                reva_u1_nets[pin_ref.split(".", 1)[1]] = net_name
            elif pin_ref.startswith("U3."):
                reva_u3_pins.add(pin_ref.split(".", 1)[1])

    reva_intent = json.loads(REVA_INTENT_PATH.read_text(encoding="utf-8"))
    ap_ball_re = re.compile(r"^AP_([A-Z]{1,2}\d{1,2})_")
    reva_ap_by_ball: dict[str, dict] = {}
    for p in reva_intent.get("pinmux_assignments", []):
        m = ap_ball_re.match(p["pad_id"])
        if m:
            reva_ap_by_ball[m.group(1)] = p

    require(
        not delta.get("datasheet_checks_required"),
        f"rev-b-pinmux-delta datasheet_checks_required must be empty (all 5 closed), got {delta.get('datasheet_checks_required')}",
    )
    closed_checks = delta.get("datasheet_checks_closed", [])
    require(
        len(closed_checks) == 5,
        f"rev-b-pinmux-delta datasheet_checks_closed must have 5 closed entries, got {len(closed_checks)}",
    )
    closed_blob = " | ".join(
        f"{c.get('id')} {c.get('summary')} {c.get('primary_citation')}"
        for c in closed_checks
        if c.get("status") in {"CLOSED", "CLOSED_INVENTORY_PARTIAL_FU009_M2_GATED"}
        and c.get("primary_citation")
    )
    require(
        "AR37" in closed_blob and "FSPI_D1_M2" in closed_blob and "rk3588-base-pinctrl.dtsi" in closed_blob,
        "datasheet_checks_closed missing AR37 FSPI_D1_M2 primary citation",
    )
    require(
        "0x00008000" in closed_blob
        and "boot_idb" in closed_blob
        and "rk3588s-u-boot.dtsi" in closed_blob
        and "rksd" in closed_blob,
        "datasheet_checks_closed missing RK3588S BootROM 0x00008000 rksd / rk3588s-u-boot.dtsi check",
    )
    require(
        "AP_RESET_SENSE" not in closed_blob or ("PC4" in closed_blob and "EXTI4" in closed_blob),
        "datasheet_checks_closed inconsistent PC4 EXTI4 check",
    )
    require(
        "U24.WP_N" in closed_blob or ("/WP=LOW" in closed_blob and "W25Q256JWEIM" in closed_blob),
        "datasheet_checks_closed missing structural W25Q256JWEIM /WP (PC2) check",
    )
    require(
        "PC2" in closed_blob
        and "PC4" in closed_blob
        and "EXTI4" in closed_blob
        and "U55" in closed_blob
        and "U56" in closed_blob
        and "U53" in closed_blob
        and "CRU_GLB_SRST_SND" in closed_blob,
        "datasheet_checks_closed missing PC2 + PC4 EXTI4 + U55/U56/U53 FSPI_CS0N trap + CRU_GLB_SRST_SND closure",
    )
    require(
        "DS13737" in closed_blob and "LQFP-64" in closed_blob and "VCAP" in closed_blob and "64/64" in closed_blob,
        "datasheet_checks_closed missing ST DS13737 Rev 10 64/64 LQFP-64 + VCAP audit",
    )
    require(
        "1,253" in closed_blob
        and "FU-009" in closed_blob
        and "PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA" in closed_blob
        and "PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2" in closed_blob,
        "datasheet_checks_closed missing RK3588S 1,253-ball / honest FU-009 2-of-69 split",
    )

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
    for fb in sorted(freed_u1):
        require(
            fb in reva_u1_nets,
            f"u1_freed_rev_a_balls entry `{fb}` was not wired on U1 in Rev A.2 netlist",
        )
    freed_overlap = sorted(seen_u1 & freed_u1)
    require(
        not freed_overlap,
        f"U1 ball alias collision between u1_delta and u1_freed_rev_a_balls: {freed_overlap}",
    )

    # F21: Physical AF + Rev A.2 move-allowlist validation for every entry in u1_delta
    u1_delta_by_ball: dict[str, dict] = {}
    for entry in delta["u1_delta"]:
        ball = entry["ball_id"]
        u1_delta_by_ball[ball] = entry
        bm_rec = ballmap_by_id[ball]
        require(
            bm_rec.get("classification") == "signal",
            f"Rev B U1 ball `{ball}` is not a signal ball (classification={bm_rec.get('classification')})",
        )
        bm_name = bm_rec["pin_name"]
        require(
            entry.get("ballmap_pin_name") == bm_name,
            f"u1_delta ball `{ball}` ballmap_pin_name (`{entry.get('ballmap_pin_name')}`) "
            f"!= Rev 1.1 ballmap (`{bm_name}`)",
        )
        af_tokens = set(bm_name.split("/"))
        ctype = str(entry.get("change_type", ""))
        sig = str(entry.get("rev_b_signal", ""))

        if ball in reva_u1_nets:
            if ball in REVA_U1_RETAIN_ALLOWLIST and ctype == "retained_from_rev_a":
                require(
                    reva_u1_nets[ball] == REVA_U1_RETAIN_ALLOWLIST[ball],
                    f"Rev A.2 retained net mismatch on `{ball}`: {reva_u1_nets[ball]}",
                )
            else:
                require(
                    ball in REVA_U1_MOVE_ALLOWLIST,
                    f"Rev B U1 ball `{ball}` collides with Rev A.2 net `{reva_u1_nets[ball]}` "
                    f"and is not in REVA_U1_MOVE_ALLOWLIST",
                )
                exp_net, exp_ctype = REVA_U1_MOVE_ALLOWLIST[ball]
                require(
                    reva_u1_nets[ball] == exp_net,
                    f"Rev A.2 net mismatch on allowlisted ball `{ball}`: "
                    f"got `{reva_u1_nets[ball]}`, expected `{exp_net}`",
                )
                require(
                    ctype == exp_ctype,
                    f"u1_delta ball `{ball}` change_type `{ctype}` != allowlisted `{exp_ctype}`",
                )
        else:
            require(
                ball not in REVA_U1_MOVE_ALLOWLIST,
                f"allowlisted occupied ball `{ball}` unexpectedly absent from Rev A.2 netlist",
            )
            require(
                ctype in FREE_BALL_CHANGE_TYPES,
                f"free Rev B U1 ball `{ball}` has unexpected change_type `{ctype}`",
            )

        if ctype == "reserved_quad_spi_phase6":
            exp_qaf = RESERVED_QUAD_SPI_EXPECTED_AF.get(ball)
            require(
                sig == "RESERVED_QUAD_SPI_PHASE6" and entry.get("target_ref") == "unconnected",
                f"reserved quad-SPI ball `{ball}` must have RESERVED_QUAD_SPI_PHASE6 / unconnected",
            )
            require(
                exp_qaf is not None and exp_qaf in af_tokens,
                f"reserved quad-SPI ball `{ball}` missing physical AF `{exp_qaf}` in {sorted(af_tokens)}",
            )
        elif ball == "AR37" and sig == "FSPI_D1_M2":
            require(
                "FSPI_D2_M2" in af_tokens,
                f"AR37 ballmap missing expected FSPI_D2_M2 erratum token: {sorted(af_tokens)}",
            )
        else:
            require(
                sig in af_tokens,
                f"u1_delta ball `{ball}` rev_b_signal `{sig}` not in physical ballmap AFs {sorted(af_tokens)}",
            )

    # Verify unique pad_ids, unique U1 physical balls, and physical AF + move-allowlist
    # parity across all AP_<BALL>_* entries in electrical-intent-revb.json
    seen_pads: set[str] = set()
    dup_pads: list[str] = []
    seen_ap_balls: dict[str, dict] = {}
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
                ball not in freed_u1,
                f"pinmux pad `{pad}` reuses freed Rev A.2 ball `{ball}`",
            )
            require(
                ball not in seen_ap_balls,
                f"Duplicate physical U1 ball `{ball}` across "
                f"`{seen_ap_balls.get(ball, {}).get('pad_id')}` and `{pad}`",
            )
            af_tokens = set(ballmap_by_id[ball]["pin_name"].split("/"))
            ok_af, af_detail = _mux_mode_matches_ballmap(
                ball, str(p.get("mux_mode", "")), pad, af_tokens
            )
            require(
                ok_af,
                f"pinmux pad `{pad}` physical AF mismatch for mux_mode `{p.get('mux_mode')}`: {af_detail}",
            )
            if ball in u1_delta_by_ball:
                d_entry = u1_delta_by_ball[ball]
                require(
                    d_entry["change_type"] != "reserved_quad_spi_phase6",
                    f"reserved quad-SPI ball `{ball}` must not be wired in pinmux_assignments (`{pad}`)",
                )
                require(
                    p.get("peripheral") == d_entry.get("target_ref"),
                    f"pinmux pad `{pad}` peripheral `{p.get('peripheral')}` != "
                    f"u1_delta target_ref `{d_entry.get('target_ref')}`",
                )
                require(
                    p.get("bank_rail") == d_entry.get("rail"),
                    f"pinmux pad `{pad}` bank_rail `{p.get('bank_rail')}` != "
                    f"u1_delta rail `{d_entry.get('rail')}`",
                )
            else:
                require(
                    ball in reva_ap_by_ball,
                    f"AP pinmux pad `{pad}` uses ball `{ball}` absent from both u1_delta and Rev A.2 intent",
                )
                prev = reva_ap_by_ball[ball]
                for field in ("pad_id", "peripheral", "signal", "mux_mode"):
                    require(
                        p.get(field) == prev.get(field),
                        f"carried-over Rev A.2 ball `{ball}` drifted in `{field}`: "
                        f"{p.get(field)!r} != {prev.get(field)!r}",
                    )
            seen_ap_balls[ball] = p
    require(not dup_pads, f"Duplicate pad_id(s) in electrical-intent-revb.json: {dup_pads}")

    for ball, d_entry in u1_delta_by_ball.items():
        if d_entry["change_type"] == "reserved_quad_spi_phase6":
            require(
                ball not in seen_ap_balls,
                f"reserved quad-SPI ball `{ball}` unexpectedly present in pinmux_assignments",
            )
        else:
            require(
                ball in seen_ap_balls,
                f"active u1_delta ball `{ball}` ({d_entry['rev_b_signal']}) missing from pinmux_assignments",
            )

    # Verify unique U3 pins and zero overlap with Rev A.2 netlist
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

    return len(delta["u1_delta"]), len(delta["u3_delta"])


def verify_audio_pcm_direction_invariants(intent: dict, delta: dict) -> None:
    """B04/F06: Verify U44 (TXU0304PWR 3+1) + U45 (TMUX1574PWR) audio directionality
    and strictly one driver per net in BOTH SEL=0 (AP media) and SEL=1 (voice call) modes.
    """
    pinmux = intent.get("pinmux_assignments", [])
    switches = {sw["switch_id"]: sw for sw in intent.get("kill_switches", [])}
    wiring = delta.get("u44_u45_audio_wiring", {})

    require(
        wiring.get("isolator_ref") == "audio.bb_pcm_iso.U44"
        and wiring.get("isolator_mpn") == "TXU0304PWR",
        f"u44_u45_audio_wiring isolator must be audio.bb_pcm_iso.U44 / TXU0304PWR: {wiring}",
    )
    require(
        wiring.get("mux_ref") == "audio.pcm_mux.U45"
        and wiring.get("mux_mpn") == "TMUX1574PWR",
        f"u44_u45_audio_wiring mux must be audio.pcm_mux.U45 / TMUX1574PWR: {wiring}",
    )
    iso_oe_doc = str(wiring.get("isolator_oe", ""))
    require(
        "SW1" in iso_oe_doc and "10 kOhm" in iso_oe_doc and "Ioff" in iso_oe_doc,
        f"u44_u45_audio_wiring isolator_oe must specify SW1 + 10 kOhm PD + Ioff: {iso_oe_doc}",
    )
    require(
        "SW3" in str(wiring.get("sw3_mic_kill_invariant", ""))
        and "U8.LIN1" in str(wiring.get("sw3_mic_kill_invariant", "")),
        "u44_u45_audio_wiring missing SW3 upstream of U8.LIN1 invariant",
    )

    # 1. Verify U44 TXU0304PWR 3+1 channel directions (A1->B1Y, A2->B2Y, A3->B3Y, B4->A4Y)
    u44_ch = wiring.get("u44_channels_3_plus_1", {})
    expected_u44_ch = {
        "BB_PCM_CLK": ("U44.A1 -> U44.B1Y", "A1", "in"),
        "BB_PCM_SYNC": ("U44.A2 -> U44.B2Y", "A2", "in"),
        "BB_PCM_DIN": ("U44.A3 -> U44.B3Y", "A3", "in"),
        "BB_PCM_DOUT": ("U44.B4 -> U44.A4Y", "A4Y", "out"),
    }
    require(
        set(u44_ch.keys()) == set(expected_u44_ch.keys()),
        f"u44_channels_3_plus_1 keys mismatch: {sorted(u44_ch.keys())}",
    )
    u44_pin_dir: dict[str, tuple[str, str]] = {}
    for pcm_sig, (prefix, u44_pin, a_side_dir) in expected_u44_ch.items():
        desc = str(u44_ch.get(pcm_sig, ""))
        require(
            desc.startswith(prefix),
            f"u44_channels_3_plus_1[{pcm_sig}] must start with `{prefix}`, got `{desc}`",
        )
        u44_pin_dir[u44_pin] = (pcm_sig, a_side_dir)

    u44_intent_pins = {
        p["pad_id"]: p["signal"]
        for p in pinmux
        if p["peripheral"] == "audio.bb_pcm_iso.U44" and p.get("bus_id") == "bb_pcm_i2s"
    }
    expected_u44_intent = {
        "BB_PCM_ISO_CLK": "A1",
        "BB_PCM_ISO_SYNC": "A2",
        "BB_PCM_ISO_DIN": "A3",
        "BB_PCM_ISO_DOUT": "A4Y",
    }
    require(
        u44_intent_pins == expected_u44_intent,
        f"electrical-intent U44 bb_pcm_i2s pinmux mismatch: {u44_intent_pins} != {expected_u44_intent}",
    )
    require(
        any(
            p["pad_id"] == "SW1_BB_PCM_ISO_OE"
            and p["peripheral"] == "audio.bb_pcm_iso.U44"
            and p["signal"] == "OE"
            for p in pinmux
        ),
        "Missing SW1_BB_PCM_ISO_OE gating U44.OE (required for zero modem drive with SW1 off)",
    )
    cell_iso = set(switches.get("kill_sw_cell", {}).get("isolated_signals", []))
    require(
        {"BB_PCM_CLK", "BB_PCM_SYNC", "BB_PCM_DIN", "BB_PCM_DOUT"}.issubset(cell_iso),
        "kill_sw_cell.isolated_signals must cover all 4 BB_PCM_* signals",
    )

    # 2. Verify U45 D-side (U8 ES8316 codec) across delta and electrical-intent
    u45_d_delta = wiring.get("u45_d_side_codec", {})
    expected_d_delta = {
        "D1": "U8.SCLK",
        "D2": "U8.LRCK",
        "D3": "U8.DSDIN",
        "D4": "U8.ASDOUT",
    }
    require(
        u45_d_delta == expected_d_delta,
        f"u45_d_side_codec mismatch: {u45_d_delta} != {expected_d_delta}",
    )
    u8_intent_by_ch: dict[int, tuple[str, str]] = {}
    for p in pinmux:
        if p["peripheral"] == "audio.codec.U8" and p.get("bus_id") == "codec_aif_i2s":
            m = re.match(r"^U45_D([1-4])_CODEC_(.+)$", p["pad_id"])
            require(m is not None, f"Unexpected U8 codec_aif_i2s pad_id `{p['pad_id']}`")
            ch = int(m.group(1))
            u8_intent_by_ch[ch] = (p["pad_id"], p["signal"])
    expected_u8_intent = {
        1: ("U45_D1_CODEC_SCLK", "SCLK"),
        2: ("U45_D2_CODEC_LRCK", "LRCK"),
        3: ("U45_D3_CODEC_DSDIN", "DSDIN"),
        4: ("U45_D4_CODEC_ASDOUT", "ASDOUT"),
    }
    require(
        u8_intent_by_ch == expected_u8_intent,
        f"U8 codec_aif_i2s D1..D4 mapping mismatch: {u8_intent_by_ch} != {expected_u8_intent}",
    )

    # Physical U8 ES8316 pin directions per mode:
    #   SEL=0 (AP media): U1 I2S0 drives SCLK/LRCK/SDO0; U8 drives ASDOUT.
    #   SEL=1 (voice call): U8 (clocked by Y3 12.288 MHz) is PCM clock master driving SCLK/LRCK/ASDOUT;
    #                       U8.DSDIN is always codec RX input.
    d_dir_sel0 = {1: "in", 2: "in", 3: "in", 4: "out"}
    d_dir_sel1 = {1: "out", 2: "out", 3: "in", 4: "out"}

    # 3. SEL=0 (AP media): Verify U45 A-side (U1 I2S0) & single-driver-per-net invariant
    u45_a_delta = wiring.get("u45_a_side_ap_i2s0", {})
    expected_a_delta = {
        "S1A": ("U1.M42 I2S0_SCLK_TX", "AP_M42_I2S0_SCLK_TX", "S1A_SCLK", "out"),
        "S2A": ("U1.P39 I2S0_LRCK_TX", "AP_P39_I2S0_LRCK_TX", "S2A_LRCK", "out"),
        "S3A": ("U1.P41 I2S0_SDO0", "AP_P41_I2S0_SDO0", "S3A_DSDIN", "out"),
        "S4A": ("U1.N42 I2S0_SDI0", "AP_N42_I2S0_SDI0", "S4A_ASDOUT", "in"),
    }
    u45_a_intent = {
        p["signal"].split("_", 1)[0]: (p["pad_id"], p["signal"])
        for p in pinmux
        if p["peripheral"] == "audio.pcm_mux.U45" and p.get("bus_id") == "ap_i2s0"
    }
    for ch in (1, 2, 3, 4):
        s_key = f"S{ch}A"
        exp_desc, exp_pad, exp_sig, a_dir = expected_a_delta[s_key]
        require(
            u45_a_delta.get(s_key) == exp_desc,
            f"u45_a_side_ap_i2s0[{s_key}] mismatch: got `{u45_a_delta.get(s_key)}`, expected `{exp_desc}`",
        )
        require(
            u45_a_intent.get(s_key) == (exp_pad, exp_sig),
            f"U45 A-side intent[{s_key}] mismatch: got `{u45_a_intent.get(s_key)}`, expected `{(exp_pad, exp_sig)}`",
        )
        dirs = [d_dir_sel0[ch], a_dir]
        require(
            dirs.count("out") == 1 and dirs.count("in") == 1,
            f"SEL=0 audio direction violation on U45 D{ch}<->{s_key}: "
            f"D{ch}={expected_d_delta[f'D{ch}']}({d_dir_sel0[ch]}), {s_key}={exp_desc}({a_dir})",
        )

    # 4. SEL=1 (voice call): Verify U45 B-side (U44 PCM) & single-driver-per-net invariant
    u45_b_delta = wiring.get("u45_b_side_u44_pcm", {})
    require(
        set(u45_b_delta.keys()) == {"S1B", "S2B", "S3B", "S4B"},
        f"u45_b_side_u44_pcm keys must be S1B..S4B, got {sorted(u45_b_delta.keys())}",
    )
    u45_b_intent: dict[str, tuple[str, str]] = {}
    for p in pinmux:
        if p["peripheral"] == "audio.pcm_mux.U45" and p.get("bus_id") == "bb_pcm_i2s":
            s_key = p["signal"].split("_", 1)[0]
            require(
                s_key in {"S1B", "S2B", "S3B", "S4B"} and s_key not in u45_b_intent,
                f"Unexpected or duplicate U45 B-side signal `{p['signal']}` (`{p['pad_id']}`)",
            )
            u45_b_intent[s_key] = (p["pad_id"], p["signal"])
    require(
        set(u45_b_intent.keys()) == {"S1B", "S2B", "S3B", "S4B"},
        f"U45 B-side intent missing channels: {sorted(u45_b_intent.keys())}",
    )

    pcm_sig_to_dir = {pcm_sig: a_side_dir for _, (pcm_sig, a_side_dir) in u44_pin_dir.items()}
    b_delta_re = re.compile(r"^U44\.(A[1-3]|A4Y)\s+(BB_PCM_(?:CLK|SYNC|DIN|DOUT))$")
    b_pad_re = re.compile(r"^U45_(S[1-4]B)_(BB_PCM_(?:CLK|SYNC|DIN|DOUT))$")
    b_sig_re = re.compile(r"^(S[1-4]B)_(PCM_(?:CLK|SYNC|DIN|DOUT))$")

    seen_b_pcm_sigs: set[str] = set()
    for ch in (1, 2, 3, 4):
        s_key = f"S{ch}B"
        delta_val = str(u45_b_delta[s_key])
        md = b_delta_re.match(delta_val)
        require(
            md is not None,
            f"u45_b_side_u44_pcm[{s_key}] malformed `{delta_val}`",
        )
        u44_pin, delta_pcm_sig = md.group(1), md.group(2)
        exp_pcm_for_pin, b_delta_dir = u44_pin_dir[u44_pin]
        require(
            delta_pcm_sig == exp_pcm_for_pin,
            f"u45_b_side_u44_pcm[{s_key}] U44.{u44_pin} carries `{exp_pcm_for_pin}`, not `{delta_pcm_sig}`",
        )

        # Single-driver-per-net check on delta wiring
        delta_dirs = [d_dir_sel1[ch], b_delta_dir]
        require(
            delta_dirs.count("out") == 1 and delta_dirs.count("in") == 1,
            f"SEL=1 audio direction / single-driver violation in rev-b-pinmux-delta on "
            f"U45 D{ch}<->{s_key}: D{ch}={expected_d_delta[f'D{ch}']}({d_dir_sel1[ch]}), "
            f"{s_key}={delta_val}({b_delta_dir})",
        )

        # Parse & single-driver-per-net check on electrical-intent pinmux
        pad_id, sig = u45_b_intent[s_key]
        mp = b_pad_re.match(pad_id)
        ms = b_sig_re.match(sig)
        require(
            mp is not None and mp.group(1) == s_key and ms is not None and ms.group(1) == s_key,
            f"U45 B-side intent[{s_key}] malformed pad/signal: pad_id=`{pad_id}`, signal=`{sig}`",
        )
        intent_pcm_sig = mp.group(2)
        require(
            intent_pcm_sig == f"BB_{ms.group(2)}",
            f"U45 B-side intent[{s_key}] pad_id `{pad_id}` disagrees with signal `{sig}`",
        )
        b_intent_dir = pcm_sig_to_dir[intent_pcm_sig]
        intent_dirs = [d_dir_sel1[ch], b_intent_dir]
        require(
            intent_dirs.count("out") == 1 and intent_dirs.count("in") == 1,
            f"SEL=1 audio direction / single-driver violation in electrical-intent on "
            f"U45 D{ch}<->{s_key}: D{ch}={expected_d_delta[f'D{ch}']}({d_dir_sel1[ch]}), "
            f"{s_key}={pad_id}/{sig}({b_intent_dir})",
        )
        require(
            intent_pcm_sig == delta_pcm_sig,
            f"U45 B-side [{s_key}] mismatch between electrical-intent (`{intent_pcm_sig}`) "
            f"and rev-b-pinmux-delta (`{delta_pcm_sig}`)",
        )
        seen_b_pcm_sigs.add(intent_pcm_sig)

    require(
        seen_b_pcm_sigs == {"BB_PCM_CLK", "BB_PCM_SYNC", "BB_PCM_DIN", "BB_PCM_DOUT"},
        f"U45 B-side PCM signals incomplete: {sorted(seen_b_pcm_sigs)}",
    )
    # Explicit canonical channel locks (S3B = modem TX -> D3 codec RX; S4B = codec TX -> modem RX)
    require(
        u45_b_intent["S3B"] == ("U45_S3B_BB_PCM_DOUT", "S3B_PCM_DOUT")
        and u45_b_delta["S3B"] == "U44.A4Y BB_PCM_DOUT",
        f"U45 S3B (D3=U8.DSDIN) must route U44.A4Y BB_PCM_DOUT, got {u45_b_intent['S3B']} / {u45_b_delta['S3B']}",
    )
    require(
        u45_b_intent["S4B"] == ("U45_S4B_BB_PCM_DIN", "S4B_PCM_DIN")
        and u45_b_delta["S4B"] == "U44.A3 BB_PCM_DIN",
        f"U45 S4B (D4=U8.ASDOUT) must route U44.A3 BB_PCM_DIN, got {u45_b_intent['S4B']} / {u45_b_delta['S4B']}",
    )


def verify_revb_hardware_invariants(intent: dict, delta: dict, mux: dict) -> None:
    instances = {inst["hierarchical_id"]: inst for inst in intent.get("instances", [])}
    pinmux = intent.get("pinmux_assignments", [])
    links = {lnk["link_id"]: lnk for lnk in intent.get("bus_links", [])}
    switches = {sw["switch_id"]: sw for sw in intent.get("kill_switches", [])}

    # 1. F06/B04: U44 must be TXU0304PWR (3+1) matching truth_sha256 + U45 A/B/D single-driver-per-net + SW1 isolation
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
        "BB_USB3_TX_P",
        "BB_USB3_TX_N",
        "BB_USB3_RX_P",
        "BB_USB3_RX_N",
        "BB_PCM_CLK",
        "BB_PCM_SYNC",
        "BB_PCM_DIN",
        "BB_PCM_DOUT",
        "BB_RI_WAKE",
        "BB_FULL_CARD_PWR_OFF_N",
        "BB_W_DISABLE1_N",
        "BB_RESET_N",
    }
    require(
        required_cell_iso.issubset(cell_iso),
        f"kill_sw_cell.isolated_signals missing {sorted(required_cell_iso - cell_iso)}",
    )
    require(
        set(switches.get("kill_sw_cell", {}).get("cut_rails", [])) == {"VCC_BB_3V7", "VDD_BB_1V8_SW"},
        f"kill_sw_cell.cut_rails must be {{'VCC_BB_3V7', 'VDD_BB_1V8_SW'}} per ADR 0010 R2, got {switches.get('kill_sw_cell', {}).get('cut_rails')}",
    )
    verify_audio_pcm_direction_invariants(intent, delta)
    verify_m1_adr0010_and_reset_sense(intent, delta)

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


def _verify_d6_clamp_contract(clamp_doc: dict, d6_inst: dict | None, label: str) -> None:
    """Codex R5-2 + Opus P2 / D14: Strict D6 reverse-current clamp polarity & honest
    qualification-gate validator (called for BOTH delta and silicon-bsdl-audit!)."""
    require(
        d6_inst is not None
        and d6_inst.get("hierarchical_id") == "power.usb3_clamp.D6"
        and d6_inst.get("refdes") == "D6",
        f"Codex R5-2 ({label}): missing power.usb3_clamp.D6 instance in electrical-intent-revb.json",
    )
    inst_mpn = str(d6_inst.get("mpn", ""))
    doc_mpn = str(clamp_doc.get("mpn", ""))
    require(
        "BAT54" not in inst_mpn.upper() and "BAT54" not in doc_mpn.upper(),
        f"Codex R5-2 ({label}): generic BAT54 cannot certify U51 VOUT <= VIN + 0.30 V (320 mV @ 1 mA > 300 mV): inst={inst_mpn!r}, doc={doc_mpn!r}",
    )
    if "vf_max_v" in clamp_doc and clamp_doc["vf_max_v"] is not None:
        vf_val = float(clamp_doc["vf_max_v"])
        require(
            vf_val <= 0.30 + 1e-9,
            f"Codex R5-2 ({label}): D6 diode declaring vf_max_v={vf_val:.3f} V > 0.30 V cannot certify U51 VOUT <= VIN + 0.30 V",
        )
    qual = str(clamp_doc.get("qualification_status", ""))
    require(
        qual == "OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE",
        f"Codex R5-2 ({label}): D6 qualification_status must be OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE (never CLOSED / unconditional <= 0.30 V guarantee), got {qual!r}",
    )
    require(
        inst_mpn == "SCHOTTKY_CLAMP_TBD_M2_QUAL"
        and doc_mpn == "SCHOTTKY_CLAMP_TBD_M2_QUAL"
        and clamp_doc.get("refdes") == "D6"
        and clamp_doc.get("hierarchical_id") == "power.usb3_clamp.D6",
        f"Codex R5-2 ({label}): D6 must declare mpn=SCHOTTKY_CLAMP_TBD_M2_QUAL & refdes=D6: {clamp_doc}",
    )
    anode = str(clamp_doc.get("anode", ""))
    cathode = str(clamp_doc.get("cathode", ""))
    require(
        ("J36" in anode or "VDD_USB3_PHY_0V85" in anode)
        and "VDD_USB3_PHY_0V85" in anode
        and "J36" in anode
        and "1V8_AON" not in anode,
        f"Codex R5-2 ({label}): D6 anode polarity invalid/swapped (must be VDD_USB3_PHY_0V85 / U1.J36, never 1V8_AON): anode={anode!r}, cathode={cathode!r}",
    )
    require(
        "1V8_AON" in cathode
        and "J36" not in cathode
        and "VDD_USB3_PHY_0V85" not in cathode,
        f"Codex R5-2 ({label}): D6 cathode polarity invalid/swapped (must be 1V8_AON, never J36/VDD_USB3_PHY_0V85): anode={anode!r}, cathode={cathode!r}",
    )


def _is_ac39_tshut_wired(intent: dict, delta: dict | None = None) -> bool:
    """Check electrical-intent-revb.json and rev-b-pinmux-delta.json u1_delta for any wired U1.AC39/W41 TSADC_SHUT net."""
    for p in intent.get("pinmux_assignments", []):
        blob = f"{p.get('pad_id', '')} {p.get('signal', '')} {p.get('peripheral', '')} {p.get('mux_mode', '')}".upper()
        if any(tok in blob for tok in ("AC39", "TSADC_SHUT", "TSADCM1_SHUT")):
            return True
    if delta is not None:
        for e in delta.get("u1_delta", []):
            ball = str(e.get("ball", "")).upper()
            sig = f"{e.get('rev_b_signal', '')} {e.get('af_function', '')}".upper()
            if ball in {"AC39", "W41"} or "TSADC_SHUT" in sig or "TSADCM1_SHUT" in sig:
                return True
    return False


def _assert_no_unwired_soc_tshut_pmic_claim(text: str, where: str, ac39_wired: bool) -> None:
    """D15 R6-2: When U1.AC39/W41 is unwired, forbid hw-tshut-mode = <1> and any active SoC TSADC_SHUT -> PMIC_RESETB / U53 claim."""
    if ac39_wired:
        return
    if re.search(r"hw-tshut-mode\s*=\s*<1>", text, re.I):
        raise AssertionError(
            f"D15 R6-2 violation in `{where}`: hw-tshut-mode = <1> is forbidden while U1.AC39 is unwired: {text[:180]}"
        )
    if re.search(r"gpio\s+tshut\s*->\s*pmic_resetb", text, re.I):
        raise AssertionError(
            f"D15 R6-2 violation in `{where}`: GPIO TSHUT -> PMIC_RESETB claim forbidden while U1.AC39 is unwired: {text[:180]}"
        )
    for clause in re.split(r"(?:\.\s+|[;\n])", text):
        low = clause.lower()
        if not any(tok in low for tok in ("tsadc", "tshut")):
            continue
        if not any(tok in low for tok in ("u53", "pmic_resetb", "pmic path", "to pmic", "via pmic", "pmic tshut")):
            continue
        # Permit explicitly scoped RK806S-5 PMIC-internal die TSHUT, deferred M2 optional open-drain AC39 evaluation,
        # or explicit "independent of unwired" clarification.
        if (
            "pmic-internal" in low
            or "rk806s-5" in low
            or "optional open-drain" in low
            or "independent of unwired" in low
        ):
            # Strip explicitly deferred M2 optional open-drain AC39 evaluation phrases, then still reject
            # any active claim that SoC TSADC clears U53 or drives PMIC_RESETB in the same clause!
            stripped = re.sub(
                r"optional\s+open-drain\s+u1\.ac39(?:\s*\(tsadc_shut\))?\s*->\s*pmic_resetb",
                "",
                low,
            )
            if re.search(
                r"(?:soc\s+)?tsadc[_\s-]*(?:tshut|shut)[^,]{0,60}(?:clears?\s+u53|latches?\s+u53|asserts?\s+pmic_resetb|drives?\s+(?:u5\.40\s+)?pmic_resetb|->\s*pmic_resetb|to\s+(?:the\s+)?pmic)",
                stripped,
            ):
                raise AssertionError(
                    f"D15 R6-2 violation in `{where}`: active SoC TSADC_SHUT -> PMIC_RESETB / U53 claim forbidden while U1.AC39 is unwired: {clause.strip()[:180]}"
                )
            continue
        if re.search(
            r"(?:clears?\s+u53|latches?\s+u53|asserts?\s+pmic_resetb|drives?\s+(?:u5\.40\s+)?pmic_resetb|->\s*pmic_resetb|to\s+(?:the\s+)?pmic\s+path|strictly\s+to\s+(?:the\s+)?pmic|via\s+pmic|pmic\s+tshut)",
            low,
        ):
            raise AssertionError(
                f"D15 R6-2 violation in `{where}`: active SoC TSADC/TSHUT -> PMIC_RESETB / U53 claim forbidden while U1.AC39 is unwired: {clause.strip()[:180]}"
            )


def _verify_d15_panic_and_tshut_policy(
    intent: dict,
    ars: dict,
    checks: list,
    label: str,
    delta_for_ac39: dict | None = None,
    ota_write_protocol: str = "",
) -> None:
    """D15 R6-1 + R6-2 verifier applied independently to BOTH rev-b-pinmux-delta.json and silicon-bsdl-audit.json."""
    ac39_wired = _is_ac39_tshut_wired(intent, delta_for_ac39)
    require(
        not ac39_wired,
        f"D15 R6-2: expected U1.AC39/W41 TSADC_SHUT unwired in Rev B intent/delta, but found wired entry in {label}",
    )
    trap_doc = ars.get("runtime_u43_reclaim_and_fspi_cs0n_hardware_trap", {})
    windows = trap_doc.get("u43_ownership_windows", {})
    w2_disp = str(windows.get("window_2_updater_grant", {}).get("ap_internal_reset_disposition", ""))
    upd = ars.get("u24_wp_n_structural_lock", {}).get("ota_mediation_updater_mode", {})
    safe_pol = upd.get("updater_safe_reset_policy", [])
    safe_pol_blob = " ".join(str(x) for x in safe_pol) if isinstance(safe_pol, list) else ""
    mgates = upd.get("milestone_gates", {})

    # R6-1: panic=0 required in BOTH window_2_updater_grant disposition AND updater_safe_reset_policy;
    # reject panic=-1, positive panic=<n>, or missing panic=0 (not fooled by kernel.panic=0!) independently in either location!
    for loc_name, loc_text in (
        (f"{label}.window_2_updater_grant.ap_internal_reset_disposition", w2_disp),
        (f"{label}.updater_safe_reset_policy", safe_pol_blob),
    ):
        require(
            bool(re.search(r"(?<![.\w])panic=0\b", loc_text)),
            f"D15 R6-1 violation: `{loc_name}` missing mandatory cmdline `panic=0` (CONFIG_PANIC_TIMEOUT=0)",
        )
        bad_panic = re.search(r"(?<![.\w])(?:kernel\.)?panic=(?!0\b)-?\d+", loc_text)
        require(
            bad_panic is None,
            f"D15 R6-1 violation: `{loc_name}` contains forbidden nonzero panic timeout `{bad_panic.group(0) if bad_panic else ''}` (must be panic=0)",
        )
    require(
        "CONFIG_PANIC_TIMEOUT=0" in safe_pol_blob and "kernel.panic=0" in safe_pol_blob,
        f"D15 R6-1 violation: `{label}.updater_safe_reset_policy` must specify CONFIG_PANIC_TIMEOUT=0 and kernel.panic=0",
    )

    # R6-2: hw-tshut-mode = <0> (CRU) required, AC39 unwired & RK806S-5 PMIC-internal TSHUT distinction required
    for loc_name, loc_text in (
        (f"{label}.window_2_updater_grant.ap_internal_reset_disposition", w2_disp),
        (f"{label}.updater_safe_reset_policy", safe_pol_blob),
    ):
        require(
            bool(re.search(r"hw-tshut-mode\s*=\s*<0>", loc_text)),
            f"D15 R6-2 violation: `{loc_name}` missing mandatory `hw-tshut-mode = <0>` (CRU)",
        )
        require(
            "AC39" in loc_text and "RK806S-5" in loc_text and "PMIC-internal" in loc_text,
            f"D15 R6-2 violation: `{loc_name}` must disclose unwired U1.AC39 and distinguish RK806S-5 PMIC-internal die TSHUT",
        )
    require(
        "AC39" in str(mgates.get("M2", "")),
        f"D15 R6-2 violation: `{label}.milestone_gates.M2` must defer optional open-drain U1.AC39 -> PMIC_RESETB evaluation to M2",
    )
    require(
        bool(re.search(r"hw-tshut-mode\s*=\s*<0>", str(mgates.get("M4_M5", ""))))
        and bool(re.search(r"(?<![.\w])panic=0\b", str(mgates.get("M4_M5", "")))),
        f"D15 R6-1/R6-2 violation: `{label}.milestone_gates.M4_M5` must enforce panic=0 and hw-tshut-mode = <0>",
    )

    # Scan all policy/reset/check_3/case strings for forbidden nonzero panic=<n>, hw-tshut-mode=<1>, or unwired SoC TSHUT->PMIC claims
    scan_targets: list[tuple[str, str]] = [
        (f"{label}.window_2_updater_grant.ap_internal_reset_disposition", w2_disp),
        (f"{label}.window_2_updater_grant.protection", str(windows.get("window_2_updater_grant", {}).get("protection", ""))),
        (f"{label}.updater_safe_reset_policy", safe_pol_blob),
        (f"{label}.pb3_high_mid_erase_disclosure", str(upd.get("pb3_high_mid_erase_disclosure", ""))),
        (f"{label}.warm_reset_gate_policy", str(ars.get("warm_reset_gate_policy", ""))),
    ]
    if ota_write_protocol:
        scan_targets.append((f"{label}.ota_write_protocol", ota_write_protocol))
    for k, v in mgates.items():
        scan_targets.append((f"{label}.milestone_gates.{k}", str(v)))
    for idx, case_text in enumerate(ars.get("m4_m6_virtual_hil_closure_cases", [])):
        scan_targets.append((f"{label}.m4_m6_virtual_hil_closure_cases[{idx}]", str(case_text)))
    for chk in checks:
        if chk.get("id") == "check_3_ap_reset_sense_warm_reset":
            scan_targets.append((f"{label}.check_3.summary", str(chk.get("summary", ""))))

    tsadc_row_seen = False
    for v in ars.get("reset_vectors_enumerated", []):
        vname = str(v.get("vector", ""))
        vblob_parts = [
            ("source", str(v.get("source", ""))),
            ("mitigation", str(v.get("mitigation", ""))),
            ("pb3_window_split", str(v.get("pb3_window_split", ""))),
        ]
        for fk, fv in v.get("flash_state_matrix", {}).items():
            vblob_parts.append((f"flash_state_matrix.{fk}", str(fv)))
        for pk, pv in vblob_parts:
            scan_targets.append((f"{label}.reset_vectors.{vname}.{pk}", pv))
        if vname == "TSADC_TSHUT_CRU_RESET":
            tsadc_row_seen = True
            t_all = " ".join(pv for _, pv in vblob_parts)
            require(
                bool(re.search(r"hw-tshut-mode\s*=\s*<0>", t_all)) and "AC39" in t_all,
                f"D15 R6-2 violation: `{label}.reset_vectors.TSADC_TSHUT_CRU_RESET` must require hw-tshut-mode = <0> and disclose unwired AC39",
            )
    require(tsadc_row_seen, f"Missing TSADC_TSHUT_CRU_RESET row in `{label}`")

    for where, text in scan_targets:
        bad_panic = re.search(r"(?<![.\w])(?:kernel\.)?panic=(?!0\b)-?\d+", text)
        require(
            bad_panic is None,
            f"D15 R6-1 violation: `{where}` contains forbidden nonzero panic timeout `{bad_panic.group(0) if bad_panic else ''}`",
        )
        _assert_no_unwired_soc_tshut_pmic_claim(text, where, ac39_wired)

    # D16 (Codex R7): scan thermal policy on ALL ownership windows (incl. Window 1 & Window 3), keeping panic=0 scoped to recovery.
    for wname, wobj in sorted(windows.items()):
        if isinstance(wobj, dict):
            for field in ("ap_internal_reset_disposition", "protection"):
                _assert_no_unwired_soc_tshut_pmic_claim(
                    str(wobj.get(field, "")),
                    f"{label}.u43_ownership_windows.{wname}.{field}",
                    ac39_wired,
                )


def verify_m1_adr0010_and_reset_sense(intent: dict, delta: dict) -> None:
    """M1 Round-4 Final Structural Closures (D12):
    - R3-1: U9 = TI TPS552892RYQR; pin 18 VCC cap > 4.7 uF (2x 10 uF); Q_UV_P=DMG2301L + 100k + Q_UV_N=DMN2058U;
      RECOMPUTES FB corners from R_FB_UP/R_FB_BT/VREF/IFB, EN/UVLO corners from R_UV1/R_UV2/VUVLO/HYS/IUVLO,
      AND every row of the R_cell battery & USB-PD matrix at eta=90%, both FB corners, full 0.5 A Wi-Fi,
      requiring explicit r_cell_mohm and VSYS_hi >= V_IN(OFF)max + 0.050 V & I_BAT <= limit for EVERY permitted row.
    - R3-2: U9.PG biased strictly from U9.VCC (47k/100k, <= U9.VCC + 0.3 V, 0 uA 1V8_AON); U54 TPS3808G15DBVR
      hardware Tpr >= 180 ms; U52 SN74LVC1G08DBVR pin 6 interlock (PB15 AND U54.RESET_N); U50 SN74LVC1G00DBVR
      NAND zero-glitch PC5 gate; U48 TPS22918 TI SLVSD76C (45/60 Ohm QOD); full U3 reset/running/stalled_LOW/stalled_HIGH matrix.
    - R3-3: U51 = TI TPS7A5201RPSR off 1V8_AON (Slot 3) with Kelvin sense after 120 Ohm ferrite; RECOMPUTES ball-level
      corners from R1/R2/VFB/IFB/trace IR; enforces sequencing edge from_rail in Slot <= 3 (1V8_AON) and max_ir_drop_pct <= 0.45.
    - R3-4 / Challenger R3-2: U1.D39/U3.PD2 AP_ALIVE_EC removed; runtime U43 reclaim (0x09) + pure-hardware U55/U56/U53
      FSPI_CS0N CLR_N trap (<= 23 ns even in STOP2); 6-vector x 4-flash-state matrix incl. CRU_GLB_SRST_SND_DIRECT_0XECA8;
      BL31 CRU_GLB_RST_CON (0x0C10) + SGRF defense-in-depth.
    - R3-5: Active U24 = W25Q256JWEIM + PC2 /WP; Trusted EC Maintenance Window (ec_nor_write_env_meta(), PB3=0, mandatory
      SR-1/2/3 readback); 240 s EC-attested recovery Updater Mode (0x0A/0x0B).
    """
    instances = {inst["hierarchical_id"]: inst for inst in intent.get("instances", [])}
    pinmux = intent.get("pinmux_assignments", [])
    links = {lnk["link_id"]: lnk for lnk in intent.get("bus_links", [])}
    rails = {r["rail_id"]: r for r in intent.get("power_rails", [])}
    switches = {sw["switch_id"]: sw for sw in intent.get("kill_switches", [])}
    seq_edges = intent.get("sequencing_edges", [])

    # 1. R3-4 / Challenger R3-2 / R3-5: Active U24=W25Q256JWEIM, U55/U56/U53 hardware FSPI_CS0N trap, PC2, PC4, EC env_meta window, 240 s Updater Mode
    u24 = instances.get("memory.boot_nor.U24")
    require(
        u24 is not None and u24.get("mpn") == "W25Q256JWEIM" and "truth_sha256" not in u24,
        f"Active Rev B U24 must be W25Q256JWEIM (QE=0, no stale JWEIQ truth_sha256), got {u24}",
    )
    u53 = instances.get("security.rst_latch.U53")
    require(
        u53 is not None and u53.get("mpn") == "SN74LVC1G74DCUR",
        f"Missing or wrong U53 PMIC_RESETB/FSPI latch (expected SN74LVC1G74DCUR): {u53}",
    )
    u55 = instances.get("security.fspi_trap_or.U55")
    require(
        u55 is not None and u55.get("mpn") == "SN74LVC1G32DBVR",
        f"Missing or wrong U55 FSPI_CS0N trap OR gate (expected SN74LVC1G32DBVR): {u55}",
    )
    u56 = instances.get("security.rst_clr_and.U56")
    require(
        u56 is not None and u56.get("mpn") == "SN74LVC1G08DBVR",
        f"Missing or wrong U56 CLR_N combiner AND gate (expected SN74LVC1G08DBVR): {u56}",
    )
    ars = delta.get("ap_reset_sense_wiring", {})
    existing_exti = {0, 3, 5, 6, 7, 8, 9}
    ars_exti = ars.get("u3_exti_line")
    require(
        ars.get("u3_pin_number") == 24
        and ars.get("u3_pin_name") == "PC4"
        and ars_exti == 4
        and ars_exti not in existing_exti
        and ars_exti != ars.get("polled_exti_line_avoided", -1),
        f"AP_RESET_SENSE pin/EXTI invalid or collides with existing EXTI lines: {ars}",
    )
    require(
        any(
            e.get("pin_name") == "PC4"
            and e.get("pin_number") == 24
            and e.get("rev_b_signal") == "AP_RESET_SENSE"
            and e.get("exti_line") == 4
            for e in delta.get("u3_delta", [])
        ),
        "u3_delta missing PC4 pin 24 AP_RESET_SENSE EXTI4 entry",
    )
    require(
        any(
            p.get("pad_id") == "EC_PC4_AP_RESET_SENSE"
            and p.get("peripheral") == "ap.core.U1"
            and p.get("signal") == "AP_NPOR"
            and p.get("mux_mode") == "EXTI4_IN"
            for p in pinmux
        ),
        "electrical-intent-revb missing EC_PC4_AP_RESET_SENSE AP_NPOR EXTI4_IN pinmux entry",
    )
    # Removed AP_ALIVE_EC (U1.D39 -> U3.PD2) must NOT linger in active pinmux
    require(
        not any(p.get("pad_id") in {"AP_D39_GPIO1_A6_d", "EC_PD2_AP_ALIVE_EC"} for p in pinmux),
        "Removed AP_ALIVE_EC (U1.D39/U3.PD2) must not remain in active electrical-intent pinmux",
    )
    latch_doc = ars.get("u53_pmic_reset_latch", {})
    require(
        latch_doc.get("mpn") == "SN74LVC1G74DCUR"
        and "U56.Y" in str(latch_doc.get("pin_clr_n", ""))
        and "PB9" in str(latch_doc.get("pin_clk", "")),
        f"ap_reset_sense_wiring missing U53 SN74LVC1G74DCUR U56.Y CLR_N latch spec: {latch_doc}",
    )
    require(
        any(
            p.get("pad_id") == "EC_PB9_AP_RST_LATCH_CLK"
            and p.get("peripheral") == "security.rst_latch.U53"
            and p.get("signal") == "CLK"
            for p in pinmux
        )
        and any(
            p.get("pad_id") == "U53_Q_U18_A_PMIC_RST_LATCHED"
            and p.get("peripheral") == "security.rst_gate.U18"
            and p.get("signal") == "A"
            for p in pinmux
        )
        and any(p.get("pad_id") == "EC_PB3_U55_A_NOR_MUX_SEL" and p.get("peripheral") == "security.fspi_trap_or.U55" for p in pinmux)
        and any(p.get("pad_id") == "U1_AU34_U55_B_FSPI_CS0N_M2" and p.get("peripheral") == "security.fspi_trap_or.U55" for p in pinmux)
        and any(p.get("pad_id") == "PMIC_RESETB_U56_A" and p.get("peripheral") == "security.rst_clr_and.U56" for p in pinmux)
        and any(p.get("pad_id") == "U55_Y_U56_B_FSPI_TRAP_CLR_N" and p.get("peripheral") == "security.rst_clr_and.U56" for p in pinmux)
        and any(p.get("pad_id") == "U56_Y_U53_CLR_N_AP_RST_LATCH_CLR_N" and p.get("peripheral") == "security.rst_latch.U53" for p in pinmux),
        "electrical-intent-revb missing U55/U56/U53 FSPI_CS0N hardware trap pinmux chain",
    )
    trap_doc = ars.get("runtime_u43_reclaim_and_fspi_cs0n_hardware_trap", {})
    reclaim_doc = trap_doc.get("runtime_u43_reclaim", {})
    bl31_doc = trap_doc.get("bl31_reset_policy", {})
    stages = trap_doc.get("stage_propagation_delays_ns_85c", {})
    s_u55 = float(stages.get("u55_1g32_ns", 0.0))
    s_u56 = float(stages.get("u56_1g08_ns", 0.0))
    s_u53 = float(stages.get("u53_1g74_clr_to_q_ns", 0.0))
    s_u18 = float(stages.get("u18_1g08_ns", 0.0))
    calc_to_q = round(s_u55 + s_u56 + s_u53, 3)
    calc_to_npor = round(calc_to_q + s_u18, 3)
    calc_pmic = round(s_u56 + s_u53 + s_u18, 3)
    require(
        s_u55 >= 7.2
        and s_u56 >= 7.2
        and s_u53 >= 12.9
        and s_u18 >= 7.2
        and abs(calc_to_q - float(stages.get("total_to_u53_q_ns", -1.0))) < 1e-3
        and abs(calc_to_npor - float(stages.get("total_to_ap_npor_ns", -1.0))) < 1e-3
        and abs(calc_pmic - float(stages.get("pmic_resetb_to_ap_npor_ns", -1.0))) < 1e-3
        and abs(calc_to_npor - float(trap_doc.get("hardware_latch_propagation_ns_max", -1.0))) < 1e-3
        and abs(calc_to_q - float(trap_doc.get("hardware_latch_to_u53_q_ns_max", -1.0))) < 1e-3,
        f"Codex R4-4 4-stage reset sum invalid or incomplete (expected U55+U56+U53+U18={calc_to_npor} ns, to Q={calc_to_q} ns): {stages}",
    )
    windows = trap_doc.get("u43_ownership_windows", {})
    require(
        {"window_1_early_boot", "window_2_updater_grant", "window_3_runtime_userspace"}.issubset(windows.keys())
        and "switch_root" in str(reclaim_doc.get("linux_fspi_unbind_policy", ""))
        and "FSPI" in str(reclaim_doc.get("linux_fspi_unbind_policy", "")),
        f"Codex R4-4 missing 3 U43 ownership windows or Linux FSPI unbind policy: {sorted(windows.keys())}",
    )
    # Opus R5-1 / D14: Every ownership window MUST carry ap_internal_reset_disposition and au34_trap_armed;
    # PB3=1 windows MUST have au34_trap_armed=False and ONLY PB3=0 window_3_runtime_userspace has True!
    for wname in ("window_1_early_boot", "window_2_updater_grant", "window_3_runtime_userspace"):
        wobj = windows.get(wname, {})
        disp = str(wobj.get("ap_internal_reset_disposition", "")).strip()
        require(
            bool(disp),
            f"Opus R5-1 violation: U43 ownership window `{wname}` missing ap_internal_reset_disposition",
        )
        require(
            isinstance(wobj.get("au34_trap_armed"), bool),
            f"Opus R5-1 violation: U43 ownership window `{wname}` missing boolean au34_trap_armed",
        )
        pb3_st = wobj.get("pb3_state")
        if pb3_st == 1:
            require(
                wobj["au34_trap_armed"] is False,
                f"Opus R5-1 violation: PB3=1 window `{wname}` MUST have au34_trap_armed=False (U55.Y=PB3 OR AU34=1)",
            )
        elif pb3_st == 0:
            require(
                wobj["au34_trap_armed"] is True,
                f"Opus R5-1 violation: PB3=0 window `{wname}` MUST have au34_trap_armed=True",
            )
        else:
            raise AssertionError(f"Unexpected pb3_state {pb3_st!r} on window `{wname}`")
    require(
        "0x0B" in str(windows["window_2_updater_grant"].get("ap_internal_reset_disposition", ""))
        and "240 s" in str(windows["window_2_updater_grant"].get("ap_internal_reset_disposition", ""))
        and bool(re.search(r"(?<![.\w])panic=0\b", str(windows["window_2_updater_grant"].get("ap_internal_reset_disposition", ""))))
        and "hw-tshut-mode = <0>" in str(windows["window_2_updater_grant"].get("ap_internal_reset_disposition", "")),
        "D15 R6-1/R6-2 violation: window_2_updater_grant ap_internal_reset_disposition missing 5-part updater safe reset policy (panic=0, hw-tshut-mode = <0>)",
    )
    require(
        reclaim_doc.get("opcode_hex") == "0x09"
        and reclaim_doc.get("opcode_name") == "RELEASE_NOR_TO_EC"
        and trap_doc.get("u55_fspi_trap_or", {}).get("mpn") == "SN74LVC1G32DBVR"
        and trap_doc.get("u56_rst_clr_and", {}).get("mpn") == "SN74LVC1G08DBVR"
        and float(trap_doc.get("isr_latency_dependency_us", 999.0)) == 0.0
        and "0x0C10" in str(trap_doc.get("reset_domain_citation", ""))
        and "0x0C0C" in str(trap_doc.get("reset_domain_citation", ""))
        and "0x0C10" in str(bl31_doc.get("cru_glb_rst_con_offset", ""))
        and "0x0C0C" in str(bl31_doc.get("cru_glb_srst_snd_offset", ""))
        and int(bl31_doc.get("wdt_select_bit", -1)) == 11
        and int(bl31_doc.get("wdt_enable_bit", -1)) == 6
        and int(bl31_doc.get("tsadc_select_bit", -1)) == 0
        and int(bl31_doc.get("tsadc_enable_bit", -1)) == 1
        and "sgrf_secure_firewall" not in bl31_doc
        and "root-reachable" in str(bl31_doc.get("snd_reachability_disclosure", ""))
        and "SARADC_IN0_BOOT" in str(trap_doc.get("saradc_boot_strap_and_rom_order_disclosure", "")),
        f"D13 runtime U43 reclaim / U55+U56+U53+U18 trap / BL31 0x0C10 bits (11,6,0,1) incomplete: {bl31_doc}",
    )
    wp = ars.get("u24_wp_n_structural_lock", {})
    require(
        wp.get("active_u24_mpn") == "W25Q256JWEIM"
        and wp.get("u3_pin_number") == 10
        and wp.get("u3_pin_name") == "PC2"
        and wp.get("pull") == "ext_10k_pd_to_gnd",
        f"O2 structural U24_WP_N lock missing or invalid (expected W25Q256JWEIM + U3.PC2 pin 10 + ext_10k_pd_to_gnd): {wp}",
    )
    relock = wp.get("boot_entry_relock_protocol", {})
    require(
        relock.get("t_shwl_before_pc2_low") is True
        and float(relock.get("t_w_max_ms", 999.0)) <= 30.0
        and float(relock.get("t_shwl_min_ns", 0.0)) >= 100.0
        and "allow_recovery" in str(relock.get("centralized_release_guard", ""))
        and "MC1" in str(relock.get("recovery_floor_separation", "")),
        f"Opus R4-1 / Codex R4-5 boot_entry_relock_protocol missing or incomplete: {relock}",
    )
    maint = wp.get("ec_trusted_maintenance_window_env_meta", {})
    require(
        maint.get("function_name") == "ec_nor_write_env_meta()"
        and maint.get("sr_readback_mandatory") is True
        and float(maint.get("t_whsl_min_ns", 0.0)) >= 20.0
        and float(maint.get("t_shwl_min_ns", 0.0)) >= 100.0
        and "PB3=0" in str(maint.get("precondition", "")),
        f"Critic R3-5 Trusted EC Maintenance Window (ec_nor_write_env_meta) missing or incomplete: {maint}",
    )
    upd = wp.get("ota_mediation_updater_mode", {})
    tpp_ms = float(upd.get("tpp_max_ms", 0.0))
    calc_slot_s = round(56 * 2.0 + 14336 * (tpp_ms / 1000.0), 2)
    calc_env_s = round(4 * 2.0 + 1024 * (tpp_ms / 1000.0), 2)
    calc_tot_s = round(calc_slot_s + calc_env_s, 2)
    safe_pol = upd.get("updater_safe_reset_policy", [])
    safe_pol_blob = " ".join(str(x) for x in safe_pol) if isinstance(safe_pol, list) else ""
    mgates = upd.get("milestone_gates", {})
    require(
        upd.get("mode_name") == "EC_ATTESTED_RECOVERY_UPDATER_MODE"
        and int(upd.get("updater_watchdog_s", 0)) >= 240
        and tpp_ms >= 5.0
        and abs(calc_slot_s - float(upd.get("slot_3v5_mib_worst_case_s", -1.0))) < 1e-2
        and abs(calc_env_s - float(upd.get("env_meta_256_kib_worst_case_s", -1.0))) < 1e-2
        and abs(calc_tot_s - float(upd.get("total_erase_program_worst_case_s", -1.0))) < 1e-2
        and calc_tot_s < int(upd.get("updater_watchdog_s", 0))
        and "REQUEST_UPDATER_MODE" in str(upd.get("step_1_stage", ""))
        and "PB0=0" in str(upd.get("step_1_stage", ""))
        and "FSPI_CS0N" in str(upd.get("step_2_ec_verify_and_grant", ""))
        and "MC1" in str(upd.get("step_2_ec_verify_and_grant", ""))
        and "FINISH_UPDATER_REBOOT" in str(upd.get("step_3_recovery_write", ""))
        and "PC2=LOW" in str(upd.get("step_4_ec_relock_and_reverify", ""))
        and "readback" in str(upd.get("step_4_ec_relock_and_reverify", "")).lower(),
        f"EC-attested recovery Updater Mode missing, < 240 s WDT, wrong tPP=5ms math ({calc_tot_s}s), or missing PB0=0 pre-reset ordering: {upd}",
    )
    # Codex R5-1 / D14: 0x0A updater entry MUST run common boot_entry_recover_and_relock() before verifying boot_idb + recovery!
    require(
        upd.get("updater_entry_sr_recovery_required") is True
        and upd.get("updater_entry_sr_recovery_failure_code") == "REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED"
        and "boot_entry_recover_and_relock" in str(upd.get("step_2_ec_verify_and_grant", ""))
        and "REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED" in str(upd.get("step_2_ec_verify_and_grant", ""))
        and "boot_idb" in str(upd.get("step_2_ec_verify_and_grant", "")),
        f"Codex R5-1 violation: 0x0A updater entry missing mandatory boot_entry_recover_and_relock() gate: {upd}",
    )
    # D15 R6-1 + R6-2: 5-part updater safe reset policy (panic=0, hw-tshut-mode = <0>, unwired AC39) + M2/M4-M5/M6 gates
    require(
        isinstance(safe_pol, list)
        and len(safe_pol) >= 5
        and "RAM" in safe_pol_blob
        and "eMMC" in safe_pol_blob
        and "0x0B" in safe_pol_blob
        and bool(re.search(r"(?<![.\w])panic=0\b", safe_pol_blob))
        and "watchdog" in safe_pol_blob.lower()
        and "hw-tshut-mode = <0>" in safe_pol_blob
        and {"M2", "M4_M5", "M6"}.issubset(mgates.keys()),
        f"D15 R6-1/R6-2 violation: updater_safe_reset_policy (5 parts: panic=0, hw-tshut-mode = <0>) or M2/M4_M5/M6 milestone_gates incomplete: {upd}",
    )
    _verify_d15_panic_and_tshut_policy(
        intent,
        ars,
        delta.get("datasheet_checks_closed", []),
        "rev-b-pinmux-delta.json",
        delta_for_ac39=delta,
        ota_write_protocol=str(delta.get("u43_nor_mux_wiring", {}).get("wp_n_hardware_control", {}).get("ota_write_protocol", "")),
    )
    require(
        any(
            p.get("pad_id") == "EC_PC2_U24_WP_N"
            and p.get("peripheral") == "memory.boot_nor.U24"
            and p.get("signal") == "WP_N_IO2"
            for p in pinmux
        ),
        "electrical-intent-revb missing EC_PC2_U24_WP_N pinmux entry (O2 structural warm-reset closure)",
    )
    vec_names = set()
    for v in ars.get("reset_vectors_enumerated", []):
        if v.get("primary_citation"):
            vec_names.add(v.get("vector"))
            fsm = v.get("flash_state_matrix", {})
            require(
                {"normal", "b9h_deep_power_down", "d8h_erase_busy_0x01f80000", "b7h_volatile_4b_mode"}.issubset(fsm.keys()),
                f"Reset vector {v.get('vector')} missing 4-flash-state matrix entries: {sorted(fsm.keys())}",
            )
    required_vectors = {
        "PMIC_RESETB",
        "EC_PB0_RESET_HOLD",
        "PSCI_SYSTEM_RESET_CRU_GLB_SRST_FST",
        "CRU_GLB_SRST_SND_DIRECT_0XECA8",
        "AP_WATCHDOG_CRU_RESET",
        "TSADC_TSHUT_CRU_RESET",
    }
    require(
        required_vectors.issubset(vec_names),
        f"ap_reset_sense_wiring missing enumerated 6-vector reset rows: {sorted(required_vectors - vec_names)}",
    )

    # 2. R4-2 + R4-3 + R5-2 + R2-5: U9.PG <= U9.VCC + 0.3V, Schmitt U49(1G97) -> U48(SLVSD76C) & U54.MR_N(pin3) -> Schmitt U52(1G97) & U50(1G98) -> U46(1G32), U51 TPS7A5201RPSR Slot-3 >= 1.0 ms lead + D6 SCHOTTKY_CLAMP_TBD_M2_QUAL
    u46 = instances.get("security.bb_ri_gate.U46")
    require(
        u46 is not None and u46.get("mpn") == "SN74LVC1G32DBVR",
        f"U46 must be SN74LVC1G32DBVR OR gate (not SN74LVC1G08DBVR AND gate): {u46}",
    )
    u49 = instances.get("security.bb_pg_gate.U49")
    require(
        u49 is not None and u49.get("mpn") == "SN74LVC1G97DBVR",
        f"Missing or wrong U49 Schmitt PG gate (expected SN74LVC1G97DBVR): {u49}",
    )
    u50 = instances.get("security.bb_pg_inv.U50")
    require(
        u50 is not None and u50.get("mpn") == "SN74LVC1G98DBVR",
        f"Missing or wrong U50 Schmitt zero-glitch NAND gate (expected SN74LVC1G98DBVR): {u50}",
    )
    u51 = instances.get("power.usb3_ldo_0v85.U51")
    require(
        u51 is not None and u51.get("mpn") == "TPS7A5201RPSR",
        f"Missing or wrong U51 J36 Slot-3 LDO (expected TPS7A5201RPSR): {u51}",
    )
    d6_clamp = instances.get("power.usb3_clamp.D6")
    require(
        d6_clamp is not None
        and d6_clamp.get("mpn") == "SCHOTTKY_CLAMP_TBD_M2_QUAL"
        and "BAT54" not in str(d6_clamp.get("mpn", "")).upper(),
        f"Codex R5-2: power.usb3_clamp.D6 must be SCHOTTKY_CLAMP_TBD_M2_QUAL (generic BAT54 rejected): {d6_clamp}",
    )
    u52 = instances.get("security.bb_pwr_off_buf.U52")
    require(
        u52 is not None and u52.get("mpn") == "SN74LVC1G97DBVR",
        f"Missing or wrong U52 M.2 pin 6 Schmitt hardware-Tpr AND gate (expected SN74LVC1G97DBVR): {u52}",
    )
    u54 = instances.get("security.bb_tpr_sup.U54")
    require(
        u54 is not None and u54.get("mpn") == "TPS3808G15DBVR",
        f"Missing or wrong U54 hardware Tpr supervisor (expected TPS3808G15DBVR): {u54}",
    )
    u46_doc = delta.get("u46_wake_and_u48_vdd_bb_1v8_sw", {})
    pg_net = u46_doc.get("u9_pg_bias_network", {})
    r_pg_pu = float(pg_net.get("r_pg_pu_ohm", 0.0))
    r_pg_pd = float(pg_net.get("r_pg_pd_ohm", 0.0))
    require(
        pg_net.get("source_rail") == "U9.VCC"
        and pg_net.get("always_on_pullup_removed") is True
        and float(pg_net.get("aon_1v8_leakage_ua", 99.0)) == 0.0
        and r_pg_pu > 0.0
        and r_pg_pd > 0.0,
        f"Critic R3-2 U9.PG bias must be strictly from U9.VCC (never 1V8_AON): {pg_net}",
    )
    pg_ratio = r_pg_pd / (r_pg_pu + r_pg_pd)
    require(
        pg_ratio <= 1.0
        and (3.0 * pg_ratio) >= 1.56
        and (5.45 * pg_ratio) <= 5.5
        and abs(pg_ratio - float(pg_net.get("divider_ratio", -1.0))) < 1e-3,
        f"U9.PG divider ratio {pg_ratio:.4f} violates SLVSH28A V_PG<=VCC or SN74LVC1G97 Schmitt VT+/VI_max",
    )
    u54_doc = u46_doc.get("u54_tpr_supervisor", {})
    u49_doc = u46_doc.get("u49_pg_gate", {})
    u50_doc = u46_doc.get("u50_pg_inverter", {})
    u52_doc = u46_doc.get("u52_pin6_buffer", {})
    aon_q = u54_doc.get("aon_1v8_off_state_quiescent_budget", {})
    calc_u49_u50_85 = round(float(u49_doc.get("t_pd_max_85c_ns", 0.0)) + float(u50_doc.get("t_pd_max_85c_ns", 0.0)), 2)
    calc_u49_u50_125 = round(float(u49_doc.get("t_pd_max_125c_ns", 0.0)) + float(u50_doc.get("t_pd_max_125c_ns", 0.0)), 2)
    require(
        u46_doc.get("u46_mpn") == "SN74LVC1G32DBVR"
        and u49_doc.get("mpn") == "SN74LVC1G97DBVR"
        and u50_doc.get("mpn") == "SN74LVC1G98DBVR"
        and u52_doc.get("mpn") == "SN74LVC1G97DBVR"
        and u54_doc.get("mpn") == "TPS3808G15DBVR"
        and u54_doc.get("mr_n_wired_to") == "U49.Y (BB_PWR_GOOD_SW)"
        and int(u54_doc.get("mr_n_pin_number_dbv", 0)) == 3
        and float(u54_doc.get("t_d_min_ms", 0.0)) >= 180.0
        and abs(calc_u49_u50_85 - 28.8) < 1e-2
        and abs(calc_u49_u50_125 - 32.8) < 1e-2
        and abs(float(u46_doc.get("u49_plus_u50_prop_delay_85c_ns", 0.0)) - calc_u49_u50_85) < 1e-2
        and float(aon_q.get("u54_i_mr_typ_ua_at_1v80", 0.0)) == 20.0
        and float(aon_q.get("u54_i_mr_max_ua_at_1v854", 0.0)) >= 26.4,
        f"Codex R4-2 U49(1G97)/U50(1G98)/U52(1G97)/U54(MR_N<-U49.Y, pin3, I_MR) chain incomplete: {u54_doc}",
    )
    qod = u46_doc.get("u48_qod_spec", {})
    require(
        float(qod.get("rpd_typ_ohm_at_1v8", 0.0)) == 45.0
        and float(qod.get("rpd_max_ohm_at_1v8", 0.0)) == 60.0
        and "SLVSD76C" in str(qod.get("citation", ""))
        and "SLVSDE2" not in str(qod.get("citation", ""))
        and "150 Ohm" not in str(u46_doc.get("u48_output_rail", "")),
        f"U48 TPS22918 QOD must be 45 Ohm typ / 60 Ohm max @ 1.8 V citing TI SLVSD76C (never stale 150 Ohm / SLVSDE2): {qod}",
    )
    tpr_doc = u46_doc.get("u52_pin6_buffer", {}).get("tpr_sequencing", {})
    require(
        float(tpr_doc.get("hardware_tpr_min_ms", 0.0)) >= 180.0
        and float(tpr_doc.get("ec_enforced_delay_ms", 0.0)) >= 180.0
        and float(tpr_doc.get("rm520n_gl_min_tpr_ms", 0.0)) >= 100.0,
        f"M.2 pin 6 hardware Tpr must be >= 180 ms (U54 TPS3808G15 > 100 ms RM520N-GL): {tpr_doc}",
    )
    tt = u46_doc.get("truth_table", [])
    tt_keys = {(r.get("sw1"), r.get("u9_pg"), r.get("u54_reset_n"), r.get("wake_on_wan_n")) for r in tt}
    require(
        {(0, 0, 0, "0"), (0, 0, 0, "1"), (0, 0, 0, "float"), (1, 0, 0, "0"), (1, 0, 0, "float"), (1, 1, 0, "0"), (1, 1, 1, "1"), (1, 1, 1, "float"), (1, 1, 1, "0")}.issubset(tt_keys),
        f"U46/U50/U54 truth_table missing required states (incl. Tpr-wait zero-glitch row), got {sorted(tt_keys)}",
    )
    for row in tt:
        if row["sw1"] == 0 or row["u9_pg"] == 0 or row["u54_reset_n"] == 0:
            require(
                row.get("pc5_y") == 1,
                f"U46/U50 truth_table violates de-asserted HIGH on SW1=0, U9.PG=0, or U54=0: {row}",
            )
        elif row["wake_on_wan_n"] == "0":
            require(row.get("pc5_y") == 0, f"U46 truth_table must pass active-LOW wake when SW1=1 & U9.PG=1 & U54=1: {row}")
        else:
            require(row.get("pc5_y") == 1, f"U46 truth_table must idle HIGH when WAKE#!=0: {row}")
    full_tt = u46_doc.get("full_power_startup_truth_table", [])
    u3_states = {r.get("u3_state") for r in full_tt}
    require(
        {"reset", "running", "stalled_LOW", "stalled_HIGH"}.issubset(u3_states),
        f"full_power_startup_truth_table must cover U3 in {{reset, running, stalled_LOW, stalled_HIGH}}, got {sorted(u3_states)}",
    )

    u48 = instances.get("power.sw_bb1v8.U48")
    require(
        u48 is not None and u48.get("mpn") == "TPS22918DBVR",
        f"Missing or wrong U48 (expected TPS22918DBVR for VDD_BB_1V8_SW): {u48}",
    )
    vdd_bb_1v8 = rails.get("VDD_BB_1V8_SW")
    require(
        vdd_bb_1v8 is not None
        and vdd_bb_1v8.get("source_ref") == "power.sw_bb1v8.U48"
        and "security.bb_pwr_off_buf.U52" in vdd_bb_1v8.get("sinks", []),
        f"Missing or invalid VDD_BB_1V8_SW rail or U52 sink: {vdd_bb_1v8}",
    )
    require(
        any(
            p.get("pad_id") == "U49_Y_BB_PWR_GOOD_SW_U48_ON"
            and p.get("peripheral") == "power.sw_bb1v8.U48"
            and p.get("signal") == "ON"
            for p in pinmux
        )
        and any(
            se.get("from_rail") == "VCC_BB_3V7"
            and se.get("to_rail") == "VDD_BB_1V8_SW"
            and se.get("mechanism") == "pgood"
            for se in seq_edges
        )
        and any(
            p.get("pad_id") == "EC_PA11_BB_PWR_GOOD_SW"
            and p.get("peripheral") == "security.bb_pg_gate.U49"
            and p.get("mux_mode") == "EXTI11_IN"
            for p in pinmux
        )
        and any(p.get("pad_id") == "U49_Y_U54_MR_N_BB_PWR_GOOD_SW" and p.get("peripheral") == "security.bb_tpr_sup.U54" and p.get("signal") == "MR_N" for p in pinmux)
        and any(p.get("pad_id") == "U54_RESET_N_U52_C_BB_TPR_ELAPSED_H" and p.get("peripheral") == "security.bb_pwr_off_buf.U52" and p.get("signal") == "C" for p in pinmux)
        and any(p.get("pad_id") == "U54_RESET_N_U50_C_BB_TPR_ELAPSED_H" and p.get("peripheral") == "security.bb_pg_inv.U50" and p.get("signal") == "C" for p in pinmux),
        "U48.ON must be PG-gated via U49, U49.Y must wire directly to U54.MR_N, and U54.RESET_N must feed Schmitt U52.C & U50.C",
    )

    u47 = instances.get("security.usb3_iso.U47")
    require(
        u47 is not None and u47.get("mpn") == "TMUXHS4212IRKSR",
        f"Missing or wrong U47 MPN (expected TMUXHS4212IRKSR): {u47}",
    )
    aon_sinks = set(rails.get("1V8_AON", {}).get("sinks", []))
    req_aon_sinks = {
        "security.usb3_iso.U47",
        "power.sw_bb1v8.U48",
        "security.bb_pg_gate.U49",
        "security.bb_pg_inv.U50",
        "power.usb3_ldo_0v85.U51",
        "security.rst_latch.U53",
        "security.bb_tpr_sup.U54",
        "security.fspi_trap_or.U55",
        "security.rst_clr_and.U56",
    }
    require(
        req_aon_sinks.issubset(aon_sinks),
        f"1V8_AON.sinks missing {sorted(req_aon_sinks - aon_sinks)}",
    )
    u47_doc = delta.get("u47_usb3_iso_wiring", {})
    require(
        "alternate_mpn" not in u47_doc
        and "1" in str(u47_doc.get("mandatory_reserved_ties", ""))
        and "10" in str(u47_doc.get("mandatory_reserved_ties", ""))
        and "U39A" in str(u47_doc.get("en_pin", "")),
        f"U47 wiring missing mandatory pins 1/10 tie, unified U39A push-pull OEn, or still lists HD3SS3212 as 1.8V drop-in: {u47_doc}",
    )

    # R3-3: J36 = U51 TPS7A5201RPSR off 1V8_AON Slot 3 + Kelvin sense; RECOMPUTE ball-level corners from R1/R2/VFB/IFB/IR!
    vdd_u3_0v85 = rails.get("VDD_USB3_PHY_0V85")
    require(
        "VDD_USB3_PHY_1V8" in rails
        and vdd_u3_0v85 is not None
        and vdd_u3_0v85.get("source_ref") == "power.usb3_ldo_0v85.U51"
        and float(vdd_u3_0v85.get("max_ir_drop_pct", 9.9)) <= 0.45
        and float(vdd_u3_0v85.get("v_tol_pct", 9.9)) <= 2.0,
        f"J36 VDD_USB3_PHY_0V85 must be sourced by power.usb3_ldo_0v85.U51 with max_ir_drop_pct <= 0.45 & v_tol_pct <= 2.0: {vdd_u3_0v85}",
    )
    # Sequencing edges: J36 from 1V8_AON (Slot 3) must settle >= 1.0 ms BEFORE BOTH H34 (Slot 5) AND VDD_3V3_IO (Slot 5)!
    j36_edges = [se for se in seq_edges if se.get("to_rail") == "VDD_USB3_PHY_0V85"]
    h34_edges = [se for se in seq_edges if se.get("to_rail") == "VDD_USB3_PHY_1V8" and se.get("from_rail") == "1V8_AON"]
    require(
        len(j36_edges) >= 1 and all(se.get("from_rail") in {"1V8_AON", "VDD_LOGIC_0V75"} for se in j36_edges),
        f"Challenger R3-3: VDD_USB3_PHY_0V85 sequencing edge must originate from Slot <= 3 (1V8_AON), not VDD_3V3_IO: {j36_edges}",
    )
    require(len(h34_edges) == 1, f"Missing 1V8_AON -> VDD_USB3_PHY_1V8 sequencing edge: {h34_edges}")
    j36_delay_ms = float(j36_edges[0].get("delay_ms", 99.0))
    h34_delay_ms = float(h34_edges[0].get("delay_ms", 0.0))
    # Compute cumulative delay from 1V8_AON -> VDD_3V3_IO (via VDD_CAM_1V2_PRE or direct)
    cam1v2_delay = next((float(se.get("delay_ms", 0.0)) for se in seq_edges if se.get("from_rail") == "1V8_AON" and se.get("to_rail") == "VDD_CAM_1V2_PRE"), 0.0)
    io3v3_step = next((float(se.get("delay_ms", 0.0)) for se in seq_edges if se.get("from_rail") == "VDD_CAM_1V2_PRE" and se.get("to_rail") == "VDD_3V3_IO"), 0.0)
    io3v3_from_aon_ms = cam1v2_delay + io3v3_step
    require(
        (h34_delay_ms - j36_delay_ms) >= 1.0 - 1e-6
        and (io3v3_from_aon_ms - j36_delay_ms) >= 1.0 - 1e-6,
        f"Codex R4-3 J36 startup lead < 1.0 ms: H34({h34_delay_ms} ms)-J36({j36_delay_ms} ms)={h34_delay_ms-j36_delay_ms:.2f} ms, 3V3_IO({io3v3_from_aon_ms} ms)-J36={io3v3_from_aon_ms-j36_delay_ms:.2f} ms",
    )
    j36_doc = u47_doc.get("phy_power_rails", {}).get("J36_PCIE20_SATA30_USB30_2_AVDD_0V85", {})
    clamp_doc = j36_doc.get("reverse_current_schottky_clamp", {})
    _verify_d6_clamp_contract(clamp_doc, d6_clamp, "rev-b-pinmux-delta.json")
    j36_fb = j36_doc.get("fb_divider", {})
    u51_r1 = float(j36_fb.get("r1_ohm", 0.0))
    u51_r2 = float(j36_fb.get("r2_ohm", 0.0))
    u51_tol = float(j36_fb.get("resistor_tol_pct", 1.0)) / 100.0
    u51_vfb = float(j36_fb.get("vfb_nom_v", 0.0))
    u51_acc = float(j36_fb.get("vfb_acc_pct", 5.0)) / 100.0
    u51_ifb = float(j36_fb.get("ifb_max_ua", 1.0)) * 1e-6
    u51_tr_ohm = float(j36_fb.get("post_sense_trace_max_mohm", 999.0)) / 1000.0
    u51_iload = float(j36_fb.get("max_load_ma", 0.0)) / 1000.0
    u51_rpre = float(j36_fb.get("r_preload_ohm", 999999.0))
    require(u51_r1 > 0.0 and u51_r2 > 0.0 and u51_vfb > 0.0, f"Invalid U51 FB inputs: {j36_fb}")
    calc_u51_nom = u51_vfb * (1.0 + u51_r1 / u51_r2)
    calc_u51_hi = u51_vfb * (1.0 + u51_acc) * (1.0 + (u51_r1 * (1.0 + u51_tol)) / (u51_r2 * (1.0 - u51_tol))) + u51_ifb * (u51_r1 * (1.0 + u51_tol))
    calc_u51_lo = u51_vfb * (1.0 - u51_acc) * (1.0 + (u51_r1 * (1.0 - u51_tol)) / (u51_r2 * (1.0 + u51_tol))) - u51_ifb * (u51_r1 * (1.0 - u51_tol))
    calc_u51_ball_lo = calc_u51_lo - u51_tr_ohm * u51_iload
    calc_i_preload_ma = (calc_u51_nom / u51_rpre) * 1000.0
    require(
        j36_doc.get("mpn") == "TPS7A5201RPSR"
        and j36_doc.get("source_ref") == "power.usb3_ldo_0v85.U51"
        and abs(calc_u51_nom - float(j36_fb.get("v_sense_nom_v", -1.0))) < 1e-4
        and abs(calc_u51_hi - float(j36_fb.get("v_sense_hi_v", -1.0))) < 1e-4
        and abs(calc_u51_lo - float(j36_fb.get("v_sense_lo_v", -1.0))) < 1e-4
        and abs(calc_u51_ball_lo - float(j36_fb.get("v_j36_ball_lo_v", -1.0))) < 1e-4
        and calc_u51_ball_lo >= 0.8245
        and calc_u51_hi <= 0.8755
        and calc_i_preload_ma >= 5.0
        and len(j36_doc.get("sequencing_table", [])) >= 4,
        f"J36 U51 TPS7A5201RPSR recomputed ball bounds [{calc_u51_ball_lo:.5f}, {calc_u51_hi:.5f}] V or preload {calc_i_preload_ma:.2f} mA invalid: {j36_fb}",
    )

    u47_pads = {
        p["pad_id"]: p["signal"]
        for p in pinmux
        if p.get("peripheral") == "security.usb3_iso.U47" and p.get("bus_id") == "ap_usb3_host2"
    }
    require(
        u47_pads
        == {
            "AP_C42_USB30_SSRXN": "A0n",
            "AP_D42_USB30_SSRXP": "A0p",
            "AP_D41_USB30_SSTXN": "A1n",
            "AP_E41_USB30_SSTXP": "A1p",
        },
        f"U47 USB30_HOST2 ball mapping mismatch: {u47_pads}",
    )
    require(
        any(
            p.get("pad_id") == "SW1_BB_USB3_ISO_OEN"
            and p.get("peripheral") == "security.usb3_iso.U47"
            and p.get("signal") == "OEn"
            for p in pinmux
        ),
        "Missing SW1_BB_USB3_ISO_OEN gating U47.OEn",
    )
    u10_ap_pads = {
        p["pad_id"]
        for p in pinmux
        if p.get("peripheral") == "radio.bb_usb_iso.U10" and p.get("bus_id") == "ap_usb2_host0"
    }
    u10_bb_pads = {
        p["pad_id"]
        for p in pinmux
        if p.get("peripheral") == "radio.baseband.U4" and p.get("bus_id") == "bb_usb2_host0"
    }
    require(
        u10_ap_pads == {"AP_AW6_USB20_HOST0_DP", "AP_AV6_USB20_HOST0_DM"}
        and u10_bb_pads == {"U10_1DP_BB_USB_DP", "U10_1DN_BB_USB_DM"}
        and any(
            p.get("pad_id") == "SW1_BB_USB2_ISO_OEN"
            and p.get("peripheral") == "radio.bb_usb_iso.U10"
            and p.get("signal") == "OE"
            for p in pinmux
        ),
        f"U10 USB20_HOST0 symmetry (AP + modem + OE) invalid: ap={sorted(u10_ap_pads)}, bb={sorted(u10_bb_pads)}",
    )
    usb3_link = links.get("link_ap_baseband_usb3")
    require(
        usb3_link is not None
        and usb3_link.get("bus_type") == "usb3"
        and usb3_link.get("dma_capable") is False
        and usb3_link.get("from_domain") == "dom_ap"
        and usb3_link.get("to_domain") == "dom_baseband",
        f"link_ap_baseband_usb3 missing or unsafe: {usb3_link}",
    )
    cell_iso = set(switches.get("kill_sw_cell", {}).get("isolated_signals", []))
    require(
        {"BB_USB3_TX_P", "BB_USB3_TX_N", "BB_USB3_RX_P", "BB_USB3_RX_N"}.issubset(cell_iso),
        "kill_sw_cell.isolated_signals missing BB_USB3_* pairs",
    )

    # 3. R3-1: U9 = TI TPS552892RYQR; RECOMPUTE FB divider, EN/UVLO corners, AND full R_cell battery/PD matrix!
    u9 = instances.get("power.bb_sw.U9")
    require(
        u9 is not None and u9.get("mpn") == "TPS552892RYQR" and "truth_sha256" not in u9,
        f"power.bb_sw.U9 must be TPS552892RYQR synchronous buck-boost (not TPS259470ARPWR or TPS22975DSGR), got {u9}",
    )
    vcc_bb = rails.get("VCC_BB_3V7")
    require(vcc_bb is not None and vcc_bb.get("source_ref") == "power.bb_sw.U9", f"VCC_BB_3V7 missing: {vcc_bb}")
    vbb_nom = float(vcc_bb.get("v_nom_v", 0.0))
    vbb_tol = float(vcc_bb.get("v_tol_pct", 0.0))
    vbb_min = vbb_nom * (1.0 - vbb_tol / 100.0)
    vbb_max = vbb_nom * (1.0 + vbb_tol / 100.0)
    require(
        vbb_min >= 3.135 - 1e-6 and vbb_max <= 4.40 + 1e-6,
        f"VCC_BB_3V7 declared range ({vbb_min:.4f}..{vbb_max:.4f} V) violates M.2 3.135..4.40 V bounds",
    )
    require(
        float(vcc_bb.get("i_rated_ma", 0.0)) >= 5000.0 and float(vcc_bb.get("load_ma_burst", 0.0)) >= 4000.0,
        f"VCC_BB_3V7 current contract invalid (need >= 5000 mA rated, >= 4000 mA burst): {vcc_bb}",
    )
    pwr = delta.get("vcc_bb_3v7_power_path", {})
    require(
        pwr.get("mpn") == "TPS552892RYQR",
        f"vcc_bb_3v7_power_path.mpn must be TPS552892RYQR, got {pwr.get('mpn')}",
    )
    vcc_cap = pwr.get("pin_configuration", {}).get("vcc_cap_spec", {})
    require(
        int(vcc_cap.get("count", 0)) >= 2
        and float(vcc_cap.get("effective_min_uf", 0.0)) > 4.7,
        f"U9 pin 18 VCC cap must exceed 4.7 uF effective min per TI SLVSH28A Table 5-1: {vcc_cap}",
    )
    # Recompute U9 FB corners from resistors & references (never trust declared strings!)
    fb_c = pwr.get("fb_divider_corner_analysis", {})
    r_fb_up = float(fb_c.get("r_fb_up_ohm", 0.0))
    r_fb_bt = float(fb_c.get("r_fb_bt_ohm", 0.0))
    fb_tol = float(fb_c.get("resistor_tol_pct", 1.0)) / 100.0
    vrefs = fb_c.get("vref_min_typ_max_v", [0.0, 0.0, 0.0])
    ifb_lkg = float(fb_c.get("ifb_lkg_max_ua", 0.0)) * 1e-6
    ifb_cdc = float(fb_c.get("ifb_cdc_max_ua", 0.0)) * 1e-6
    cu_ohm = float(fb_c.get("pcb_copper_drop_mohm", 0.0)) / 1000.0
    require(r_fb_up > 0.0 and r_fb_bt > 0.0 and len(vrefs) == 3, f"Invalid U9 FB inputs: {fb_c}")
    calc_fb_nom = float(vrefs[1]) * (1.0 + r_fb_up / r_fb_bt)
    calc_fb_lo = float(vrefs[0]) * (1.0 + (r_fb_up * (1.0 - fb_tol)) / (r_fb_bt * (1.0 + fb_tol))) - ifb_lkg * (r_fb_up * (1.0 - fb_tol))
    calc_fb_hi = float(vrefs[2]) * (1.0 + (r_fb_up * (1.0 + fb_tol)) / (r_fb_bt * (1.0 - fb_tol))) + (ifb_lkg + ifb_cdc) * (r_fb_up * (1.0 + fb_tol))
    calc_fb_4a_lo = calc_fb_lo - cu_ohm * 4.0
    require(
        abs(calc_fb_nom - float(fb_c.get("vout_nom_v", -1.0))) < 2e-4
        and abs(calc_fb_lo - float(fb_c.get("vout_min_corner_v", -1.0))) < 2e-4
        and abs(calc_fb_hi - float(fb_c.get("vout_max_corner_v", -1.0))) < 2e-4
        and abs(calc_fb_4a_lo - float(fb_c.get("vout_min_4a_dc_v", -1.0))) < 2e-4
        and calc_fb_hi < 4.40
        and calc_fb_lo > 3.135
        and calc_fb_4a_lo > 3.135,
        f"U9 TPS552892 recomputed FB corner bounds [{calc_fb_4a_lo:.4f}, {calc_fb_hi:.4f}] V mismatch or violate M.2 (3.135, 4.40) V: {fb_c}",
    )

    # Recompute U9 EN/UVLO corners from R_UV1/R_UV2/VUVLO/VUVLO_HYS/IUVLO
    uv = pwr.get("sw1_gated_en_uvlo", {})
    require(
        uv.get("q_uv_p_mpn") == "DMG2301L"
        and float(uv.get("r_uv_p_gs_ohm", 0.0)) == 100000.0
        and uv.get("q_uv_n_mpn") == "DMN2058U",
        f"U9 EN/UVLO missing explicit Q_UV_P=DMG2301L + R_UV_P_GS=100k + Q_UV_N=DMN2058U: {uv}",
    )
    r_uv1 = float(uv.get("r_uv1_ohm", 0.0))
    r_uv2 = float(uv.get("r_uv2_ohm", 0.0))
    uv_tol = float(uv.get("resistor_tol_pct", 1.0)) / 100.0
    vuv = uv.get("vuvlo_min_typ_max_v", [0.0, 0.0, 0.0])
    hys = uv.get("vuvlo_hys_min_typ_max_mv", [0.0, 0.0, 0.0])
    iuv = uv.get("iuvlo_min_typ_max_ua", [0.0, 0.0, 0.0])
    require(r_uv1 > 0.0 and r_uv2 > 0.0 and len(vuv) == 3 and len(hys) == 3 and len(iuv) == 3, f"Invalid U9 UVLO inputs: {uv}")
    calc_on_min = float(vuv[0]) * (1.0 + (r_uv1 * (1.0 - uv_tol)) / (r_uv2 * (1.0 + uv_tol)))
    calc_on_typ = float(vuv[1]) * (1.0 + r_uv1 / r_uv2)
    calc_on_max = float(vuv[2]) * (1.0 + (r_uv1 * (1.0 + uv_tol)) / (r_uv2 * (1.0 - uv_tol)))
    calc_off_min = (float(vuv[0]) - float(hys[2]) / 1000.0) * (1.0 + (r_uv1 * (1.0 - uv_tol)) / (r_uv2 * (1.0 + uv_tol))) - (float(iuv[2]) * 1e-6) * (r_uv1 * (1.0 + uv_tol))
    calc_off_typ = (float(vuv[1]) - float(hys[1]) / 1000.0) * (1.0 + r_uv1 / r_uv2) - (float(iuv[1]) * 1e-6) * r_uv1
    calc_off_max = (float(vuv[2]) - float(hys[0]) / 1000.0) * (1.0 + (r_uv1 * (1.0 + uv_tol)) / (r_uv2 * (1.0 - uv_tol))) - (float(iuv[0]) * 1e-6) * (r_uv1 * (1.0 - uv_tol))
    uv_on = uv.get("v_in_on_min_typ_max_v", [0.0, 0.0, 0.0])
    uv_off = uv.get("v_in_off_min_typ_max_v", [0.0, 0.0, 0.0])
    require(
        len(uv_on) == 3
        and len(uv_off) == 3
        and abs(calc_on_min - float(uv_on[0])) < 5e-4
        and abs(calc_on_typ - float(uv_on[1])) < 5e-4
        and abs(calc_on_max - float(uv_on[2])) < 5e-4
        and abs(calc_off_min - float(uv_off[0])) < 5e-4
        and abs(calc_off_typ - float(uv_off[1])) < 5e-4
        and abs(calc_off_max - float(uv_off[2])) < 5e-4
        and calc_off_min > 3.00
        and float(uv.get("uvlo_restart_vsys_floor_v", 0.0)) >= calc_on_max + 0.150,
        f"U9 EN/UVLO recomputed corners ON={[calc_on_min, calc_on_typ, calc_on_max]} OFF={[calc_off_min, calc_off_typ, calc_off_max]} invalid or <= 3.00 V VIN_min",
    )

    vsys = rails.get("VSYS_NVDC")
    vsys_rec = pwr.get("vsys_burst_reconciliation", {})
    vsys_burst = float((vsys or {}).get("load_ma_burst", 0.0))
    alg_sum = float(vsys_rec.get("algebraic_sum_sinks_ma", 0.0))
    derated_burst = float(vsys_rec.get("coexistence_derated_burst_ma", 0.0))
    derate_policy = str(vsys_rec.get("coexistence_derating_policy", "")).strip()
    if derate_policy:
        require(
            alg_sum >= 7000.0 and derated_burst >= 7000.0 and vsys_burst >= derated_burst - 1e-6,
            f"VSYS_NVDC burst ({vsys_burst} mA) below coexistence-derated sum ({derated_burst} mA) or invalid policy",
        )
    else:
        require(
            alg_sum > 0.0 and vsys_burst >= alg_sum - 1e-6,
            f"VSYS_NVDC burst ({vsys_burst} mA) < algebraic Σ sinks ({alg_sum} mA) without documented de-rating policy",
        )

    # Recompute FULL 30-row R_cell + both-FB-corners battery, USB-PD & adapter-removal matrix!
    ec_pol = pwr.get("m4_ec_policy", {})
    run_inhibit_v = float(ec_pol.get("running_loaded_inhibit_v", 9.9))
    run_cutback_v = float(ec_pol.get("running_cutback_v", 9.9))
    idle_retry_v = float(ec_pol.get("idle_admission_and_retry_v", 0.0))
    sys_cap_a = float(ec_pol.get("sys_total_current_cap_a", 0.0))
    require(
        abs(run_inhibit_v - 3.265) < 1e-4
        and run_inhibit_v > calc_off_max
        and abs(run_cutback_v - 3.280) < 1e-4
        and idle_retry_v >= 3.55 - 1e-6
        and abs(sys_cap_a - 7.200) < 1e-4,
        f"Codex R4-1 split m4_ec_policy invalid (expected inhibit=3.265 V, cutback=3.280 V, idle/retry>=3.55 V, sys_cap=7.200 A): {ec_pol}",
    )
    matrix = pwr.get("operating_charging_supplement_matrix", [])
    expected_case_ids = {
        "batt_25c_4v35_4a_peak",
        "batt_25c_4v35_3a_cont",
        "batt_25c_4v00_4a_peak",
        "batt_25c_3v85_3a_cont",
        "batt_25c_3v85_4a_blocked",
        "batt_25c_3v72_2a_backoff",
        "batt_25c_3v62_1v5a_backoff",
        "batt_25c_3v55_1v5a_inhibit",
        "batt_25c_3v55_0a_idle",
        "batt_25c_3v45_2a_inhibit",
        "batt_25c_3v45_0a_idle",
        "batt_25c_3v2725_0a_uvlo",
        "batt_0c_4v20_2a_cont",
        "batt_0c_4v00_1v5a_cont",
        "batt_0c_3v85_1a_cont",
        "batt_0c_3v65_1a_inhibit",
        "pd_lowpack_3v2725_por3v5_1v5a",
        "pd_lowpack_3v2725_m4_3v7_1v5a",
        "pd_supp_25c_3v55_3a_cont",
        "pd_supp_25c_3v55_4a_peak",
        "pd_supp_0c_3v55_3a_cont",
        "pd_supp_0c_3v55_4a_blocked",
        "pd_vreg_4v144_4a_peak",
        "pd_vreg_4v208_por_4a_peak",
        "pd_vreg_4v352_4a_peak",
        "pd_removal_25c_3v55_4a_unmanaged",
        "pd_removal_25c_3v55_inhibited_0a",
        "pd_removal_25c_3v2725_1v5a_unmanaged",
        "pd_removal_0c_3v55_3a_unmanaged",
        "pd_removal_0c_3v55_inhibited_0a",
    }
    got_case_ids = {r.get("case_id") for r in matrix}
    require(
        isinstance(matrix, list) and len(matrix) == len(expected_case_ids) and got_case_ids == expected_case_ids,
        f"Codex R4-1 operating_charging_supplement_matrix must match exact 30-row case set; missing={sorted(expected_case_ids - got_case_ids)} extra={sorted(got_case_ids - expected_case_ids)}",
    )
    vsys_burst_limit_a = float(rails.get("VSYS_NVDC", {}).get("load_ma_burst", 7200.0)) / 1000.0
    temps_seen: set[int] = set()
    for row in matrix:
        cid = row.get("case_id", "<unnamed>")
        require("r_cell_mohm" in row and row["r_cell_mohm"] is not None, f"Matrix row {cid} missing explicit r_cell_mohm")
        r_cell = float(row["r_cell_mohm"])
        r_path = float(row.get("r_path_mohm", 34.0))
        vocv = float(row["vbat_ocv_v"])
        isys = float(row["i_sys_a"])
        iout = float(row["i_out_a"])
        eta_r = float(row.get("eta", 0.90))
        require(float(row.get("i_wifi_a", 0.0)) >= 0.5 and isys >= 0.5, f"Matrix row {cid} missing full 0.5 A Wi-Fi allowance")
        require(eta_r <= 0.90 + 1e-6, f"Matrix row {cid} eta={eta_r} must be <= conservative 0.90")
        temps_seen.add(int(row["temp_c"]))
        r_tot = (r_cell + r_path) / 1000.0
        if row.get("mode") == "battery_only":
            def _solve_b(vout_val: float) -> tuple[float, float, float]:
                p_in = vout_val * iout / eta_r
                b = vocv - r_tot * isys
                disc = b * b - 4.0 * r_tot * p_in
                require(disc >= 0.0, f"Matrix row {cid} voltage collapse at Vout={vout_val}")
                vsys_v = (b + math.sqrt(disc)) / 2.0
                iu9_v = p_in / vsys_v
                return vsys_v, isys + iu9_v, isys + iu9_v
            c_vh, c_ibh, c_itoth = _solve_b(calc_fb_hi)
            c_vl, _, _ = _solve_b(calc_fb_lo)
        else:
            vreg = float(row["vsys_reg_v"])
            ibuck = float(row.get("i_buck_max_a", 5.0))
            def _solve_pd(vout_val: float) -> tuple[float, float, float]:
                p_in = vout_val * iout / eta_r
                if isys + p_in / vreg <= ibuck:
                    iu9_v = p_in / vreg
                    return vreg, 0.0, isys + iu9_v
                b = vocv - r_tot * (isys - ibuck)
                disc = b * b - 4.0 * r_tot * p_in
                require(disc >= 0.0, f"Matrix row {cid} PD-supplement collapse at Vout={vout_val}")
                vsys_v = (b + math.sqrt(disc)) / 2.0
                iu9_v = p_in / vsys_v
                return vsys_v, max(0.0, isys + iu9_v - ibuck), isys + iu9_v
            c_vh, c_ibh, c_itoth = _solve_pd(calc_fb_hi)
            c_vl, _, _ = _solve_pd(calc_fb_lo)
        require(
            abs(c_vh - float(row["vsys_vout_hi_v"])) < 2e-3
            and abs(c_vl - float(row["vsys_vout_lo_v"])) < 2e-3
            and abs(c_ibh - float(row["i_bat_vout_hi_a"])) < 3e-3
            and abs(c_itoth - float(row.get("i_sys_total_vout_hi_a", -1.0))) < 3e-3,
            f"Matrix row {cid} declared numbers diverge from recomputed quadratic: calc=({c_vl:.4f}, {c_vh:.4f}, ibat={c_ibh:.3f}, itot={c_itoth:.3f}) vs row={row}",
        )
        if cid == "batt_25c_3v2725_0a_uvlo":
            require(
                "UVLO_TRANSITION_BAND_EC_INHIBITED" in str(row.get("disposition", "")),
                f"3.1315 V idle row must be labeled UVLO_TRANSITION_BAND_EC_INHIBITED: {row}",
            )
        if row.get("permitted"):
            i_lim = float(row.get("i_bat_limit_a", 6.0))
            max_allowed_i = 7.65 if iout >= 4.0 else 6.00
            require(
                c_vh >= calc_off_max + 0.050 - 1e-4
                and c_vh > run_inhibit_v
                and c_vh > run_cutback_v
                and c_ibh <= min(i_lim, max_allowed_i) + 1e-3
                and c_itoth <= min(sys_cap_a, vsys_burst_limit_a) + 1e-3,
                f"Permitted matrix row {cid} violates VSYS >= max(3.283 V, cutback={run_cutback_v} V, inhibit={run_inhibit_v} V) ({c_vh:.4f} V), I_BAT <= {max_allowed_i} A ({c_ibh:.3f} A), or I_SYS_total <= {min(sys_cap_a, vsys_burst_limit_a):.3f} A ({c_itoth:.3f} A)",
            )
    require({25, 0}.issubset(temps_seen), f"Matrix must include both 25 C BOL and 0 C EOL rows, got {sorted(temps_seen)}")

    # 4. C2 + R3-2 + R2-5: Complete 75/75 M.2 Key-B per-SKU map, pin 24 DNP, RedCap DNP links (29/31/35/37), & pins {6,8,23,67}
    m2 = delta.get("m2_key_b_pinout_cross_check", {})
    by_pin = {row["pin"]: row for row in m2.get("signals", [])}
    require(
        set(by_pin.keys()) == set(range(1, 76)),
        f"m2_key_b_pinout_cross_check must account for exact 75/75 positions (1..75), missing={sorted(set(range(1, 76)) - set(by_pin.keys()))}",
    )
    for pnum, row in by_pin.items():
        require(
            bool(str(row.get("rm520n_gl", "")).strip()) and bool(str(row.get("rm255c_gl", "")).strip()),
            f"M.2 pin {pnum} missing per-SKU rm520n_gl or rm255c_gl disposition",
        )
    require(
        "DNP" in str(by_pin[24].get("carrier_net", ""))
        and "VDDIO_1V8" in str(by_pin[24].get("rm520n_gl", ""))
        and "VDDIO_1V8" in str(by_pin[24].get("rm255c_gl", "")),
        "M.2 Key-B pin 24 MUST document VDDIO_1V8 default on BOTH RM520N-GL & RM255C-GL + 0R DNP strap guard",
    )
    for pcm_pin in (20, 22, 24, 28):
        require(
            "DNP" in str(by_pin[pcm_pin].get("carrier_net", "")),
            f"M.2 PCM pin {pcm_pin} must remain behind 0R DNP strap",
        )
    expected_ss_links = {
        29: "R_BB_SS_RX_N",
        31: "R_BB_SS_RX_P",
        35: "C_BB_SS_TX_N",
        37: "C_BB_SS_TX_P",
    }
    for ss_pin, exp_ref in expected_ss_links.items():
        slink = by_pin[ss_pin].get("stuffing_link", {})
        require(
            slink.get("refdes") == exp_ref
            and slink.get("rm520n_gl_aa") == "POPULATED"
            and slink.get("rm255c_gl_redcap") == "DNP",
            f"RedCap reserved SS pin {ss_pin} must have DNP stuffing link `{exp_ref}` (POPULATED on RM520N-GL -AA, DNP on RM255C-GL): {by_pin[ss_pin]}",
        )
    require(
        "GND" in str(by_pin[75].get("rm255c_gl", "")),
        "M.2 pin 75 (CONFIG_2) must record internal GND on RM255C-GL",
    )
    require(
        "WAKE_ON_WAN#" in str(by_pin[23].get("signal", "")),
        "M.2 Key-B pin 23 must map to WAKE_ON_WAN#",
    )
    terms = m2.get("control_pin_terminations", {})
    req_terms = {
        "pin_6_full_card_power_off_n": (6, "VDD_BB_1V8_SW"),
        "pin_8_w_disable1_n": (8, "VDD_BB_1V8_SW"),
        "pin_23_wake_on_wan_n": (23, "VDD_BB_1V8_SW"),
        "pin_67_reset_n": (67, "MODULE_INTERNAL_1V8"),
    }
    for tkey, (epin, erail) in req_terms.items():
        trec = terms.get(tkey)
        require(trec is not None and trec.get("pin") == epin, f"Missing M.2 control termination `{tkey}` (pin {epin})")
        prail = str(trec.get("pull_up_rail", ""))
        require(
            prail == erail and prail != "1V8_AON",
            f"M.2 control termination `{tkey}` pull_up_rail `{prail}` must be `{erail}` (never always-on 1V8_AON!)",
        )
    p6_term = terms["pin_6_full_card_power_off_n"]
    require(
        p6_term.get("drive_topology") == "HARDWARE_TPR_AND_GATE_U52_WITH_U54_SUPERVISOR"
        and p6_term.get("buffer_mpn") == "SN74LVC1G97DBVR"
        and p6_term.get("supervisor_mpn") == "TPS3808G15DBVR"
        and float(p6_term.get("reset_default_v", 9.9)) == 0.0
        and float(p6_term.get("tpr_min_ms", 0.0)) >= 180.0,
        f"M.2 pin 6 must use Schmitt U52 SN74LVC1G97DBVR + U54 TPS3808G15DBVR (0 V reset default, hardware Tpr >= 180 ms): {p6_term}",
    )
    require(
        any(
            p.get("pad_id") == "EC_PB15_BB_FULL_CARD_PWR_OFF_N"
            and p.get("peripheral") == "security.bb_pwr_off_buf.U52"
            and p.get("mux_mode") == "GPIO_PP"
            for p in pinmux
        )
        and any(
            p.get("pad_id") == "U52_Y_BB_FULL_CARD_PWR_OFF_N"
            and p.get("peripheral") == "radio.baseband.U4"
            and p.get("bank_rail") == "VDD_BB_1V8_SW"
            for p in pinmux
        ),
        "Missing U52 M.2 pin 6 pinmux chain (EC_PB15_BB_FULL_CARD_PWR_OFF_N -> U52 -> U4)",
    )
    for pad_id in ("EC_PB10_BB_W_DISABLE1_N", "EC_PA1_BB_RESET_N"):
        require(
            any(p.get("pad_id") == pad_id and p.get("peripheral") == "radio.baseband.U4" for p in pinmux),
            f"Missing EC M.2 control driver pinmux entry `{pad_id}`",
        )


def verify_dts_and_overlay_semantics(dts_text: str, ov_text: str) -> None:
    require(
        "openphone,min-sda-hold-ns = <100>;" in ov_text,
        "EC overlay missing INA232 openphone,min-sda-hold-ns = <100>;",
    )
    require(
        'openphone,pad-id = "EC_PC4_AP_RESET_SENSE";' in ov_text
        and 'openphone,mux-mode = "EXTI4_IN";' in ov_text,
        "EC overlay missing EC_PC4_AP_RESET_SENSE EXTI4_IN node",
    )
    require(
        'regulator-name = "VCC_BB_3V7";' in dts_text
        and 'regulator-name = "VDD_BB_1V8_SW";' in dts_text
        and 'regulator-name = "VDD_USB3_PHY_1V8";' in dts_text
        and 'regulator-name = "VDD_USB3_PHY_0V85";' in dts_text
        and "ap_usb3_host2 {" in dts_text
        and "bb_usb3_host2 {" in dts_text
        and "ap_usb2_host0 {" in dts_text
        and "bb_usb2_host0 {" in dts_text,
        "DTS missing ADR 0010 R2 VCC_BB_3V7 / VDD_BB_1V8_SW / VDD_USB3_PHY_* / USB3 / USB2 nodes",
    )
    require(
        'openphone,pad-id = "EC_PC2_U24_WP_N";' in ov_text
        and 'openphone,pad-id = "EC_PB15_BB_FULL_CARD_PWR_OFF_N";' in ov_text
        and 'openphone,pad-id = "EC_PB10_BB_W_DISABLE1_N";' in ov_text
        and 'openphone,pad-id = "EC_PA1_BB_RESET_N";' in ov_text
        and 'openphone,pad-id = "EC_PA11_BB_PWR_GOOD_SW";' in ov_text
        and 'openphone,pad-id = "EC_PB9_AP_RST_LATCH_CLK";' in ov_text
        and 'openphone,pad-id = "EC_PD2_AP_ALIVE_EC";' not in ov_text,
        "EC overlay missing D12 EC GPIO bindings (PC2, PB15, PB10, PA1, PA11, PB9) or still carries removed PD2",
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


def _check_no_stale_tokens(obj: object, label: str, path: str = "") -> None:
    """Opus R4-2 anti-staleness gate: reject AP_ALIVE_EC, U1.D39 ->, 120 s updater, TPS74601,
    and 663 GND anywhere outside explicit removed/history notes."""
    ALLOWED_HISTORY_KEYS = {
        "replaces_removed_ap_alive_ec",
        "why_tps746_and_pldo1_removed",
    }
    BANNED = ("AP_ALIVE_EC", "U1.D39 ->", "120 s updater", "TPS74601", "663 GND")
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ALLOWED_HISTORY_KEYS:
                continue
            _check_no_stale_tokens(v, label, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _check_no_stale_tokens(item, label, f"{path}[{i}]")
    elif isinstance(obj, str):
        for tok in BANNED:
            if tok in obj:
                # Allow explicit "replaced removed AP_ALIVE_EC" / "replaced AP_ALIVE_EC" historical note ONLY on PD2 spare pin or check_4 summary
                if tok == "AP_ALIVE_EC" and ("replaced AP_ALIVE_EC" in obj or "replaced removed AP_ALIVE_EC" in obj) and (
                    "all_64_pins" in path or "datasheet_checks_closed" in path
                ):
                    continue
                raise AssertionError(
                    f"Stale token `{tok}` found in {label} at `{path}`: {obj[:160]}"
                )


def verify_silicon_bsdl_audit(audit: dict, intent: dict, delta: dict | None = None) -> None:
    require(
        audit.get("rev_b_source_sha256") == intent.get("source_sha256"),
        "silicon-bsdl-audit.json rev_b_source_sha256 mismatch",
    )
    _check_no_stale_tokens(audit, "silicon-bsdl-audit.json")
    if delta is not None:
        _check_no_stale_tokens(delta, "rev-b-pinmux-delta.json")
    u1a = audit.get("u1_rk3588s_1253_ball_audit", {})
    require(
        u1a.get("total_balls") == 1253
        and u1a.get("conflict_count") == 0
        and len(u1a.get("fu009_26_ball_bsdl_reconciliation", [])) == 26,
        f"silicon-bsdl-audit.json U1 1253/FU-009 audit invalid: total={u1a.get('total_balls')}, conflicts={u1a.get('conflict_count')}",
    )
    fu009 = audit.get("fu009_scope_status", {})
    p_domains = u1a.get("power_domains", [])
    mapped_count = sum(1 for g in p_domains if g.get("regulated_source"))
    srm = fu009.get("supply_rail_mapping", "")
    if mapped_count < len(p_domains):
        require(
            srm != "MAPPED",
            f"Dishonest FU-009 supply_rail_mapping='MAPPED' while only {mapped_count}/{len(p_domains)} power_domains have regulated_source",
        )
    require(
        fu009.get("ball_inventory") == "CLOSED_1253_OF_1253"
        and fu009.get("preliminary_26_reconciliation") == "PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA"
        and fu009.get("open_dram_balls") == ["AM2", "H1", "B7", "A33"]
        and srm == "PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2"
        and mapped_count == 2
        and fu009.get("stackup_8l_feasibility") == "PRELIMINARY_PENDING_M2_ROUTING",
        f"C5/R2-2 FU-009 honest scope split invalid (mapped={mapped_count}/69): {fu009}",
    )
    u3a = audit.get("u3_stm32u575rit6_ds13737_audit", {})
    # Opus R4-2: forbid duplicate stale ap_reset_sense block and enforce verbatim parity with delta!
    require(
        "ap_reset_sense" not in u3a,
        "Opus R4-2 violation: duplicate stale `ap_reset_sense` block present in silicon-bsdl-audit.json",
    )
    if delta is not None:
        require(
            u3a.get("ap_reset_sense_wiring") == delta.get("ap_reset_sense_wiring"),
            "Opus R4-2 violation: silicon-bsdl-audit.json ap_reset_sense_wiring diverges from rev-b-pinmux-delta.json",
        )
        require(
            audit.get("vcc_bb_3v7_power_path") == delta.get("vcc_bb_3v7_power_path")
            and audit.get("u46_wake_and_u48_vdd_bb_1v8_sw") == delta.get("u46_wake_and_u48_vdd_bb_1v8_sw")
            and audit.get("u47_usb3_iso_selection") == delta.get("u47_usb3_iso_wiring")
            and audit.get("adr0010_m2_key_b_audit") == delta.get("m2_key_b_pinout_cross_check"),
            "silicon-bsdl-audit.json shared hardware blocks diverge from rev-b-pinmux-delta.json",
        )
    # Opus R5 P2: Validate exti_irq_lines_existing ∪ exti_irq_lines_added == 9 unique lines, no overlap, PD2 absent!
    exti_existing = u3a.get("exti_irq_lines_existing", {})
    exti_added = u3a.get("exti_irq_lines_added", {})
    require(
        "PD2" not in exti_existing and "PD2" not in exti_added,
        f"Opus R5 P2 violation: leftover PD2 must be absent from exti_irq_lines_existing/added: existing={exti_existing}, added={exti_added}",
    )
    ex_vals = set(exti_existing.values())
    ad_vals = set(exti_added.values())
    require(
        ex_vals.isdisjoint(ad_vals) and len(ex_vals | ad_vals) == 9,
        f"Opus R5 P2 violation: exti_irq_lines_existing ({sorted(ex_vals)}) and exti_irq_lines_added ({sorted(ad_vals)}) must be disjoint with union size 9",
    )
    require(
        sorted(ex_vals | ad_vals) == u3a.get("ap_reset_sense_wiring", {}).get("all_unique_irq_exti_lines"),
        "Opus R5 P2 violation: exti_irq_lines_existing ∪ added diverges from ap_reset_sense_wiring.all_unique_irq_exti_lines",
    )
    # Codex R5-2: Validate D6 clamp polarity & qualification status independently on audit copy as well
    # (catches swapped pins even if both delta and audit JSON copies were mutated identically!).
    d6_inst = next((i for i in intent.get("instances", []) if i.get("hierarchical_id") == "power.usb3_clamp.D6"), None)
    audit_d6_clamp = (
        audit.get("u47_usb3_iso_selection", {})
        .get("phy_power_rails", {})
        .get("J36_PCIE20_SATA30_USB30_2_AVDD_0V85", {})
        .get("reverse_current_schottky_clamp", {})
    )
    _verify_d6_clamp_contract(audit_d6_clamp, d6_inst, "silicon-bsdl-audit.json")
    # D15 R6-1 + R6-2: Independently validate panic=0 & hw-tshut-mode=<0> / unwired AC39 on audit copy as well
    # (catches mutations applied identically to BOTH delta and audit JSON copies!).
    _verify_d15_panic_and_tshut_policy(
        intent,
        u3a.get("ap_reset_sense_wiring", {}),
        audit.get("datasheet_checks_closed", []),
        "silicon-bsdl-audit.json",
        delta_for_ac39=delta,
    )

    pins_64 = u3a.get("all_64_pins", [])
    by_p = {r.get("pin"): r for r in pins_64}
    require(
        set(by_p.keys()) == set(range(1, 65)),
        f"U3 LQFP-64 audit must cover all 64/64 pins (1..64), missing={sorted(set(range(1, 65)) - set(by_p.keys()))}",
    )
    require(
        u3a.get("rev_a_wired_count") == 23
        and u3a.get("rev_b_delta_count") == 24
        and u3a.get("system_power_remaining_count") == 11
        and u3a.get("spare_gpio_count") == 6
        and by_p[30].get("pin_name") == "VCAP"
        and 30 in u3a.get("power_ground_system_pins", {}).get("VCAP", [])
        and u3a.get("vcap_requirement", {}).get("pin") == 30
        and by_p[44].get("signal") == "BB_PWR_GOOD_SW"
        and by_p[54].get("disposition") == "spare_gpio"
        and by_p[62].get("signal") == "EC_AP_RST_LATCH_CLK",
        f"U3 LQFP-64 audit missing VCAP=30 or D12 pins 44/62/spare-54 (23+24+11+6=64): {u3a.get('rev_b_delta_count')}",
    )


def verify_contract_negative_mutations(intent: dict, delta: dict, audit: dict) -> int:
    """B04 + F21 + M1-R2 negative mutation tests proving crossed U45 B-side PCM channels,
    unallowlisted Rev A.2 ball collisions, bad physical AFs, VCC_BB_3V7 > 4.40 V,
    unreconciled VSYS burst, non-RCB U9, inverted U46 '1G08, always-on M.2 pull-ups,
    missing M.2 control terminations, missing U24_WP_N, and missing U3 VCAP are rejected.
    """
    def _swap_intent_u45_b(mut_intent: dict) -> None:
        for p in mut_intent["pinmux_assignments"]:
            if p["pad_id"] == "U45_S3B_BB_PCM_DOUT":
                p["pad_id"] = "U45_S3B_BB_PCM_DIN"
                p["signal"] = "S3B_PCM_DIN"
            elif p["pad_id"] == "U45_S4B_BB_PCM_DIN":
                p["pad_id"] = "U45_S4B_BB_PCM_DOUT"
                p["signal"] = "S4B_PCM_DOUT"

    def _swap_delta_u45_b(mut_delta: dict) -> None:
        b_side = mut_delta["u44_u45_audio_wiring"]["u45_b_side_u44_pcm"]
        b_side["S3B"] = "U44.A3 BB_PCM_DIN"
        b_side["S4B"] = "U44.A4Y BB_PCM_DOUT"

    neg_count = 0

    def _assert_rejected(name: str, fn, expected_substr: str) -> None:
        nonlocal neg_count
        try:
            fn()
        except AssertionError as exc:
            require(
                expected_substr in str(exc),
                f"negative contract case `{name}` raised unexpected AssertionError: {exc}",
            )
            neg_count += 1
            return
        raise AssertionError(f"negative contract case `{name}` unexpectedly passed!")

    # 1. B04: Swap S3B/S4B back in both intent & delta (original crossed bug)
    mi_both, md_both = copy.deepcopy(intent), copy.deepcopy(delta)
    _swap_intent_u45_b(mi_both)
    _swap_delta_u45_b(md_both)
    _assert_rejected(
        "u45_b_side_crossed_both",
        lambda: verify_audio_pcm_direction_invariants(mi_both, md_both),
        "single-driver violation",
    )

    # 2. B04: Swap S3B/S4B back in electrical-intent only
    mi_only = copy.deepcopy(intent)
    _swap_intent_u45_b(mi_only)
    _assert_rejected(
        "u45_b_side_crossed_intent_only",
        lambda: verify_audio_pcm_direction_invariants(mi_only, copy.deepcopy(delta)),
        "single-driver violation",
    )

    # 3. B04: Swap S3B/S4B back in rev-b-pinmux-delta only
    md_only = copy.deepcopy(delta)
    _swap_delta_u45_b(md_only)
    _assert_rejected(
        "u45_b_side_crossed_delta_only",
        lambda: verify_audio_pcm_direction_invariants(copy.deepcopy(intent), md_only),
        "single-driver violation",
    )

    # 4. F21: Unallowlisted Rev A.2 occupied U1 ball collision in u1_delta
    md_coll = copy.deepcopy(delta)
    md_coll["u1_delta"].append(
        {
            "ball_id": "N41",
            "ballmap_pin_name": "I2C3_SCL_M0/UART3_TX_M0/SPI4_MOSI_M0/GPIO1_C1_z",
            "rev_b_signal": "UART3_TX_M0",
            "target_ref": "ap.core.U1",
            "change_type": "added",
            "rail": "1V8_AON",
        }
    )
    _assert_rejected(
        "u1_unallowlisted_reva_collision",
        lambda: verify_pinmux_and_ballmap(copy.deepcopy(intent), md_coll),
        "REVA_U1_MOVE_ALLOWLIST",
    )

    # 5. F21: Invalid physical AF / mux_mode mismatch on an active U1 ball
    mi_af = copy.deepcopy(intent)
    for p in mi_af["pinmux_assignments"]:
        if p["pad_id"] == "AP_AH39_UART2_TX_M0":
            p["mux_mode"] = "I2C6_M0"
            break
    _assert_rejected(
        "u1_bad_physical_af",
        lambda: verify_pinmux_and_ballmap(mi_af, copy.deepcopy(delta)),
        "physical AF mismatch",
    )

    # 6. B04/F06: Removing SW1 gating on U44.OE must be rejected (modem could drive with SW1 off)
    mi_oe = copy.deepcopy(intent)
    mi_oe["pinmux_assignments"] = [
        p for p in mi_oe["pinmux_assignments"] if p["pad_id"] != "SW1_BB_PCM_ISO_OE"
    ]
    _assert_rejected(
        "u44_missing_sw1_oe",
        lambda: verify_audio_pcm_direction_invariants(mi_oe, copy.deepcopy(delta)),
        "SW1_BB_PCM_ISO_OE",
    )

    # 7. M1-W2: AP_RESET_SENSE EXTI collision with existing IRQ line (e.g. EXTI5) must be rejected
    md_exti = copy.deepcopy(delta)
    md_exti["ap_reset_sense_wiring"]["u3_exti_line"] = 5
    _assert_rejected(
        "ap_reset_sense_exti_collision",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_exti),
        "EXTI",
    )

    # 8. M1-W2: Removing SW1 gating on U47.OEn must be rejected
    mi_u47 = copy.deepcopy(intent)
    mi_u47["pinmux_assignments"] = [
        p for p in mi_u47["pinmux_assignments"] if p["pad_id"] != "SW1_BB_USB3_ISO_OEN"
    ]
    _assert_rejected(
        "u47_missing_sw1_oen",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u47, copy.deepcopy(delta)),
        "SW1_BB_USB3_ISO_OEN",
    )

    # 9. M1-W2: Removing DNP guard from M.2 pin 24 (VDDIO_1V8 vs PCM_DOUT) must be rejected
    md_p24 = copy.deepcopy(delta)
    for row in md_p24["m2_key_b_pinout_cross_check"]["signals"]:
        if row["pin"] == 24:
            row["carrier_net"] = "BB_PCM_DOUT direct"
    _assert_rejected(
        "m2_pin24_missing_dnp_guard",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_p24),
        "DNP",
    )

    # 10. C1/O4: VCC_BB_3V7 exceeding 4.40 V M.2 abs max must be rejected
    mi_ov = copy.deepcopy(intent)
    for r in mi_ov["power_rails"]:
        if r["rail_id"] == "VCC_BB_3V7":
            r["v_nom_v"] = 3.9
            r["v_tol_pct"] = 15.5
    _assert_rejected(
        "vcc_bb_3v7_exceeds_4v40",
        lambda: verify_m1_adr0010_and_reset_sense(mi_ov, copy.deepcopy(delta)),
        "4.40 V",
    )

    # 11. C1/O4: Unreconciled VSYS_NVDC burst < algebraic Σ sinks without documented de-rating must be rejected
    mi_vsys, md_vsys = copy.deepcopy(intent), copy.deepcopy(delta)
    for r in mi_vsys["power_rails"]:
        if r["rail_id"] == "VSYS_NVDC":
            r["load_ma_burst"] = 4800.0
    md_vsys["vcc_bb_3v7_power_path"]["vsys_burst_reconciliation"]["coexistence_derating_policy"] = ""
    _assert_rejected(
        "vsys_burst_unreconciled",
        lambda: verify_m1_adr0010_and_reset_sense(mi_vsys, md_vsys),
        "algebraic Σ sinks",
    )

    # 12. R2-1: Reverting U9 to non-buck-boost TPS22975DSGR or stale TPS259470ARPWR must be rejected
    mi_u9 = copy.deepcopy(intent)
    for inst in mi_u9["instances"]:
        if inst["hierarchical_id"] == "power.bb_sw.U9":
            inst["mpn"] = "TPS22975DSGR"
    _assert_rejected(
        "u9_non_rcb_tps22975",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u9, copy.deepcopy(delta)),
        "TPS552892RYQR",
    )

    # 13. C2/O3: Deleting M.2 pin 6 FULL_CARD_POWER_OFF# termination must be rejected
    md_p6 = copy.deepcopy(delta)
    md_p6["m2_key_b_pinout_cross_check"]["control_pin_terminations"].pop("pin_6_full_card_power_off_n", None)
    _assert_rejected(
        "m2_missing_pin6_termination",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_p6),
        "pin_6_full_card_power_off_n",
    )

    # 14. C2/O3/O1: Always-on 1V8_AON pull-up on M.2 pin 23 WAKE_ON_WAN# must be rejected
    md_p23_pu = copy.deepcopy(delta)
    md_p23_pu["m2_key_b_pinout_cross_check"]["control_pin_terminations"]["pin_23_wake_on_wan_n"]["pull_up_rail"] = "1V8_AON"
    _assert_rejected(
        "m2_pin23_always_on_1v8_aon_pu",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_p23_pu),
        "1V8_AON",
    )

    # 15. C3/O1: Reverting U46 to SN74LVC1G08DBVR AND gate must be rejected
    mi_u46 = copy.deepcopy(intent)
    for inst in mi_u46["instances"]:
        if inst["hierarchical_id"] == "security.bb_ri_gate.U46":
            inst["mpn"] = "SN74LVC1G08DBVR"
    _assert_rejected(
        "u46_reverted_1g08_and",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u46, copy.deepcopy(delta)),
        "SN74LVC1G32DBVR",
    )

    # 16. O2: Removing EC-controlled U24_WP_N (EC_PC2_U24_WP_N) must be rejected
    mi_wp = copy.deepcopy(intent)
    mi_wp["pinmux_assignments"] = [
        p for p in mi_wp["pinmux_assignments"] if p["pad_id"] != "EC_PC2_U24_WP_N"
    ]
    _assert_rejected(
        "u24_wp_n_removed",
        lambda: verify_m1_adr0010_and_reset_sense(mi_wp, copy.deepcopy(delta)),
        "EC_PC2_U24_WP_N",
    )

    # 17. C4: Removing VCAP pin 30 from U3 64-pin audit must be rejected
    ma_vcap = copy.deepcopy(audit)
    ma_vcap["u3_stm32u575rit6_ds13737_audit"]["all_64_pins"] = [
        r for r in ma_vcap["u3_stm32u575rit6_ds13737_audit"]["all_64_pins"] if r["pin"] != 30
    ]
    _assert_rejected(
        "u3_missing_vcap_pin30",
        lambda: verify_silicon_bsdl_audit(ma_vcap, copy.deepcopy(intent)),
        "64/64",
    )

    # 18. R2-1: U9 VOUT_max >= 4.40 V must be rejected
    md_u9_hi = copy.deepcopy(delta)
    md_u9_hi["vcc_bb_3v7_power_path"]["fb_divider_corner_analysis"]["vout_max_corner_v"] = 4.41
    _assert_rejected(
        "u9_vout_max_ge_4v40",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_u9_hi),
        "FB corner bounds",
    )

    # 19. R2-1: U9 VOUT_min <= 3.135 V must be rejected
    md_u9_lo = copy.deepcopy(delta)
    md_u9_lo["vcc_bb_3v7_power_path"]["fb_divider_corner_analysis"]["vout_min_4a_dc_v"] = 3.12
    _assert_rejected(
        "u9_vout_min_le_3v135",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_u9_lo),
        "FB corner bounds",
    )

    # 20. R2-1: U9 V_IN(OFF)_min <= 3.00 V must be rejected
    md_uvlo = copy.deepcopy(delta)
    md_uvlo["vcc_bb_3v7_power_path"]["sw1_gated_en_uvlo"]["v_in_off_min_typ_max_v"][0] = 2.98
    _assert_rejected(
        "u9_uvlo_off_min_le_3v00",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_uvlo),
        "VIN_min",
    )

    # 21. R2-1: Stale TPS259470ARPWR eFuse must be rejected
    mi_u9_old = copy.deepcopy(intent)
    for inst in mi_u9_old["instances"]:
        if inst["hierarchical_id"] == "power.bb_sw.U9":
            inst["mpn"] = "TPS259470ARPWR"
    _assert_rejected(
        "u9_stale_tps259470",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u9_old, copy.deepcopy(delta)),
        "TPS552892RYQR",
    )

    # 22. R2-2: J36 wired to RK806S-5 PLDO1 (power.pmic.U5) must be rejected
    mi_j36 = copy.deepcopy(intent)
    for r in mi_j36["power_rails"]:
        if r["rail_id"] == "VDD_USB3_PHY_0V85":
            r["source_ref"] = "power.pmic.U5"
    _assert_rejected(
        "j36_wired_to_pmic_pldo1",
        lambda: verify_m1_adr0010_and_reset_sense(mi_j36, copy.deepcopy(delta)),
        "power.usb3_ldo_0v85.U51",
    )

    # 23. R2-2: Dishonest FU-009 supply_rail_mapping == "MAPPED" while < 69 groups mapped must be rejected
    ma_fu = copy.deepcopy(audit)
    ma_fu["fu009_scope_status"]["supply_rail_mapping"] = "MAPPED"
    _assert_rejected(
        "fu009_dishonest_mapped_claim",
        lambda: verify_silicon_bsdl_audit(ma_fu, copy.deepcopy(intent)),
        "Dishonest FU-009",
    )

    # 24. R2-3: Active U24 bound to W25Q256JWEIQ must be rejected
    mi_q = copy.deepcopy(intent)
    for inst in mi_q["instances"]:
        if inst["hierarchical_id"] == "memory.boot_nor.U24":
            inst["mpn"] = "W25Q256JWEIQ"
    _assert_rejected(
        "u24_bound_to_jweiq",
        lambda: verify_m1_adr0010_and_reset_sense(mi_q, copy.deepcopy(delta)),
        "W25Q256JWEIM",
    )

    # 25. R3-4 / Challenger R3-2: Missing U55, U56, U53, or CRU_GLB_SRST_SND row must be rejected
    mi_u55 = copy.deepcopy(intent)
    mi_u55["instances"] = [i for i in mi_u55["instances"] if i["hierarchical_id"] != "security.fspi_trap_or.U55"]
    _assert_rejected(
        "missing_u55_fspi_trap_or",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u55, copy.deepcopy(delta)),
        "U55",
    )
    mi_u56 = copy.deepcopy(intent)
    mi_u56["instances"] = [i for i in mi_u56["instances"] if i["hierarchical_id"] != "security.rst_clr_and.U56"]
    _assert_rejected(
        "missing_u56_rst_clr_and",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u56, copy.deepcopy(delta)),
        "U56",
    )
    mi_u53 = copy.deepcopy(intent)
    mi_u53["instances"] = [i for i in mi_u53["instances"] if i["hierarchical_id"] != "security.rst_latch.U53"]
    _assert_rejected(
        "missing_u53_pmic_latch",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u53, copy.deepcopy(delta)),
        "SN74LVC1G74DCUR",
    )
    md_snd = copy.deepcopy(delta)
    md_snd["ap_reset_sense_wiring"]["reset_vectors_enumerated"] = [
        v for v in md_snd["ap_reset_sense_wiring"]["reset_vectors_enumerated"]
        if v.get("vector") != "CRU_GLB_SRST_SND_DIRECT_0XECA8"
    ]
    _assert_rejected(
        "missing_cru_glb_srst_snd_vector",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_snd),
        "CRU_GLB_SRST_SND_DIRECT_0XECA8",
    )

    # 26. R3-5: Missing EC-attested recovery Updater Mode, <240s WDT, or missing EC env_meta maintenance window must be rejected
    md_upd = copy.deepcopy(delta)
    md_upd["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"] = {}
    _assert_rejected(
        "missing_ec_updater_mode",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_upd),
        "Updater Mode",
    )
    md_wdt120 = copy.deepcopy(delta)
    md_wdt120["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_watchdog_s"] = 120
    _assert_rejected(
        "updater_wdt_120s_too_short",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_wdt120),
        "240 s",
    )
    md_maint = copy.deepcopy(delta)
    md_maint["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ec_trusted_maintenance_window_env_meta"] = {}
    _assert_rejected(
        "missing_env_meta_maintenance_window",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_maint),
        "ec_nor_write_env_meta",
    )

    # 27. R3-2: U48 not PG-gated, pin 6 early-HIGH in reset, Tpr < 180 ms, stale 150 Ohm QOD, U9.PG 1V8_AON PU, missing U54
    mi_pg = copy.deepcopy(intent)
    for se in mi_pg["sequencing_edges"]:
        if se["from_rail"] == "VCC_BB_3V7" and se["to_rail"] == "VDD_BB_1V8_SW":
            se["mechanism"] = "rc_delay"
    _assert_rejected(
        "u48_not_pg_gated",
        lambda: verify_m1_adr0010_and_reset_sense(mi_pg, copy.deepcopy(delta)),
        "PG-gated",
    )
    md_p6_hi = copy.deepcopy(delta)
    md_p6_hi["m2_key_b_pinout_cross_check"]["control_pin_terminations"]["pin_6_full_card_power_off_n"]["reset_default_v"] = 1.636
    _assert_rejected(
        "m2_pin6_early_high_reset",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_p6_hi),
        "0 V reset default",
    )
    md_tpr = copy.deepcopy(delta)
    md_tpr["u46_wake_and_u48_vdd_bb_1v8_sw"]["u52_pin6_buffer"]["tpr_sequencing"]["hardware_tpr_min_ms"] = 20.0
    _assert_rejected(
        "m2_pin6_tpr_lt_180ms",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_tpr),
        "hardware Tpr must be >= 180 ms",
    )
    md_qod = copy.deepcopy(delta)
    md_qod["u46_wake_and_u48_vdd_bb_1v8_sw"]["u48_qod_spec"]["rpd_typ_ohm_at_1v8"] = 150.0
    _assert_rejected(
        "u48_stale_150r_qod",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_qod),
        "45 Ohm typ / 60 Ohm max",
    )
    md_pg_aon = copy.deepcopy(delta)
    md_pg_aon["u46_wake_and_u48_vdd_bb_1v8_sw"]["u9_pg_bias_network"]["source_rail"] = "1V8_AON"
    _assert_rejected(
        "u9_pg_1v8_aon_pullup",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_pg_aon),
        "strictly from U9.VCC",
    )
    mi_u54 = copy.deepcopy(intent)
    mi_u54["instances"] = [i for i in mi_u54["instances"] if i["hierarchical_id"] != "security.bb_tpr_sup.U54"]
    _assert_rejected(
        "missing_u54_tpr_supervisor",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u54, copy.deepcopy(delta)),
        "TPS3808G15DBVR",
    )

    # 28. R2-5: RedCap continuity on reserved SuperSpeed pin 35 must be rejected
    md_rc = copy.deepcopy(delta)
    for row in md_rc["m2_key_b_pinout_cross_check"]["signals"]:
        if row["pin"] == 35:
            row["stuffing_link"]["rm255c_gl_redcap"] = "POPULATED"
    _assert_rejected(
        "redcap_reserved_ss_continuity",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_rc),
        "DNP stuffing link",
    )

    # 29. R3-1: Mutating R_FB_UP alone (recomputation catches!), restoring 3.45V/2A permitted, missing r_cell_mohm, 4.7 uF VCC cap
    md_rfb = copy.deepcopy(delta)
    md_rfb["vcc_bb_3v7_power_path"]["fb_divider_corner_analysis"]["r_fb_up_ohm"] = 120000.0
    _assert_rejected(
        "u9_r_fb_up_mutated_recompute",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_rfb),
        "recomputed FB corner bounds",
    )
    md_3v45 = copy.deepcopy(delta)
    for r in md_3v45["vcc_bb_3v7_power_path"]["operating_charging_supplement_matrix"]:
        if r["case_id"] == "batt_25c_3v45_2a_inhibit":
            r["permitted"] = True
    _assert_rejected(
        "u9_3v45_2a_restored_permitted",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_3v45),
        "violates VSYS",
    )
    md_norcell = copy.deepcopy(delta)
    md_norcell["vcc_bb_3v7_power_path"]["operating_charging_supplement_matrix"][0].pop("r_cell_mohm", None)
    _assert_rejected(
        "u9_missing_r_cell_mohm",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_norcell),
        "r_cell_mohm",
    )
    md_vcc47 = copy.deepcopy(delta)
    md_vcc47["vcc_bb_3v7_power_path"]["pin_configuration"]["vcc_cap_spec"]["effective_min_uf"] = 4.7
    _assert_rejected(
        "u9_vcc_cap_not_gt_4v7uf",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_vcc47),
        "4.7 uF effective min",
    )

    # 30. R3-3: Restoring VDD_3V3_IO -> VDD_USB3_PHY_0V85 sequencing edge, mutating U51 R1 alone, unsensed 2% IR drop
    mi_seq = copy.deepcopy(intent)
    for se in mi_seq["sequencing_edges"]:
        if se["to_rail"] == "VDD_USB3_PHY_0V85":
            se["from_rail"] = "VDD_3V3_IO"
    _assert_rejected(
        "j36_restored_vdd_3v3_io_seq_edge",
        lambda: verify_m1_adr0010_and_reset_sense(mi_seq, copy.deepcopy(delta)),
        "Slot <= 3",
    )
    md_u51_r1 = copy.deepcopy(delta)
    md_u51_r1["u47_usb3_iso_wiring"]["phy_power_rails"]["J36_PCIE20_SATA30_USB30_2_AVDD_0V85"]["fb_divider"]["r1_ohm"] = 1800.0
    _assert_rejected(
        "j36_u51_r1_mutated_recompute",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_u51_r1),
        "recomputed ball bounds",
    )
    mi_ir2 = copy.deepcopy(intent)
    for r in mi_ir2["power_rails"]:
        if r["rail_id"] == "VDD_USB3_PHY_0V85":
            r["max_ir_drop_pct"] = 2.0
    _assert_rejected(
        "j36_unsensed_2pct_ir_drop",
        lambda: verify_m1_adr0010_and_reset_sense(mi_ir2, copy.deepcopy(delta)),
        "max_ir_drop_pct <= 0.45",
    )

    # 31. D13 / Codex R4-1: Running inhibit raised to 3.35 V, 3.55 V PD 4A I_sys=2.5 A (>7.2 A SYS cap), dropped row, missing UVLO_TRANSITION_BAND_EC_INHIBITED
    md_inh335 = copy.deepcopy(delta)
    md_inh335["vcc_bb_3v7_power_path"]["m4_ec_policy"]["running_loaded_inhibit_v"] = 3.35
    _assert_rejected(
        "u9_running_inhibit_3v35_conflict",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_inh335),
        "Codex R4-1 split m4_ec_policy",
    )
    md_sys772 = copy.deepcopy(delta)
    for r in md_sys772["vcc_bb_3v7_power_path"]["operating_charging_supplement_matrix"]:
        if r["case_id"] == "pd_supp_25c_3v55_4a_peak":
            r["i_sys_a"] = 2.5
            r["vsys_vout_lo_v"] = 3.3144
            r["vsys_vout_hi_v"] = 3.2943
            r["i_bat_vout_hi_a"] = 2.720
            r["i_sys_total_vout_hi_a"] = 7.720
    _assert_rejected(
        "u9_pd_4a_exceeds_7200ma_sys_cap",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_sys772),
        "I_SYS_total <=",
    )
    md_drop_row = copy.deepcopy(delta)
    md_drop_row["vcc_bb_3v7_power_path"]["operating_charging_supplement_matrix"].pop()
    _assert_rejected(
        "u9_matrix_missing_exact_row",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_drop_row),
        "exact 30-row case set",
    )
    md_uvlo_lbl = copy.deepcopy(delta)
    for r in md_uvlo_lbl["vcc_bb_3v7_power_path"]["operating_charging_supplement_matrix"]:
        if r["case_id"] == "batt_25c_3v2725_0a_uvlo":
            r["disposition"] = "HW UVLO OFF"
    _assert_rejected(
        "u9_3v1315_missing_transition_band_label",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_uvlo_lbl),
        "UVLO_TRANSITION_BAND_EC_INHIBITED",
    )

    # 32. D13 / Codex R4-2: Disconnecting U54.MR_N, reverting U49/U52 to non-Schmitt 1G08, reverting U50 to non-Schmitt 1G00
    mi_nomr = copy.deepcopy(intent)
    mi_nomr["pinmux_assignments"] = [p for p in mi_nomr["pinmux_assignments"] if p["pad_id"] != "U49_Y_U54_MR_N_BB_PWR_GOOD_SW"]
    _assert_rejected(
        "u54_mr_n_disconnected",
        lambda: verify_m1_adr0010_and_reset_sense(mi_nomr, copy.deepcopy(delta)),
        "U54.MR_N",
    )
    mi_u49_old = copy.deepcopy(intent)
    for inst in mi_u49_old["instances"]:
        if inst["hierarchical_id"] == "security.bb_pg_gate.U49":
            inst["mpn"] = "SN74LVC1G08DBVR"
    _assert_rejected(
        "u49_reverted_non_schmitt_1g08",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u49_old, copy.deepcopy(delta)),
        "SN74LVC1G97DBVR",
    )
    mi_u50_old = copy.deepcopy(intent)
    for inst in mi_u50_old["instances"]:
        if inst["hierarchical_id"] == "security.bb_pg_inv.U50":
            inst["mpn"] = "SN74LVC1G00DBVR"
    _assert_rejected(
        "u50_reverted_non_schmitt_1g00",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u50_old, copy.deepcopy(delta)),
        "SN74LVC1G98DBVR",
    )
    mi_u52_old = copy.deepcopy(intent)
    for inst in mi_u52_old["instances"]:
        if inst["hierarchical_id"] == "security.bb_pwr_off_buf.U52":
            inst["mpn"] = "SN74LVC1G08DBVR"
    _assert_rejected(
        "u52_reverted_non_schmitt_1g08",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u52_old, copy.deepcopy(delta)),
        "SN74LVC1G97DBVR",
    )

    # 33. D13 / Codex R4-3 & D14 / Codex R5-2: Restoring 0.06 ms J36->H34 gap, missing D6, swapped D6 pins (matching copies), BAT54 + 0.30 V/CLOSED claim, vf_max_v=0.32
    mi_gap06 = copy.deepcopy(intent)
    for se in mi_gap06["sequencing_edges"]:
        if se["from_rail"] == "1V8_AON" and se["to_rail"] == "VDD_USB3_PHY_1V8":
            se["delay_ms"] = 1.0
        elif se["from_rail"] == "1V8_AON" and se["to_rail"] == "VDD_USB3_PHY_0V85":
            se["delay_ms"] = 0.94
    _assert_rejected(
        "j36_h34_0v06ms_gap_restored",
        lambda: verify_m1_adr0010_and_reset_sense(mi_gap06, copy.deepcopy(delta)),
        "Codex R4-3 J36 startup lead < 1.0 ms",
    )
    mi_nod6 = copy.deepcopy(intent)
    mi_nod6["instances"] = [i for i in mi_nod6["instances"] if i["hierarchical_id"] != "power.usb3_clamp.D6"]
    _assert_rejected(
        "j36_missing_d6_clamp",
        lambda: verify_m1_adr0010_and_reset_sense(mi_nod6, copy.deepcopy(delta)),
        "power.usb3_clamp.D6",
    )
    md_swap, ma_swap = copy.deepcopy(delta), copy.deepcopy(audit)
    for clamp_ref in (
        md_swap["u47_usb3_iso_wiring"]["phy_power_rails"]["J36_PCIE20_SATA30_USB30_2_AVDD_0V85"]["reverse_current_schottky_clamp"],
        ma_swap["u47_usb3_iso_selection"]["phy_power_rails"]["J36_PCIE20_SATA30_USB30_2_AVDD_0V85"]["reverse_current_schottky_clamp"],
    ):
        clamp_ref["anode"], clamp_ref["cathode"] = clamp_ref["cathode"], clamp_ref["anode"]
    _assert_rejected(
        "j36_d6_swapped_pins_delta_matching_copies",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_swap),
        "polarity invalid/swapped",
    )
    _assert_rejected(
        "j36_d6_swapped_pins_audit_matching_copies",
        lambda: verify_silicon_bsdl_audit(ma_swap, copy.deepcopy(intent), md_swap),
        "polarity invalid/swapped",
    )
    mi_bat54, md_bat54 = copy.deepcopy(intent), copy.deepcopy(delta)
    for inst in mi_bat54["instances"]:
        if inst["hierarchical_id"] == "power.usb3_clamp.D6":
            inst["mpn"] = "BAT54"
    c_bat54 = md_bat54["u47_usb3_iso_wiring"]["phy_power_rails"]["J36_PCIE20_SATA30_USB30_2_AVDD_0V85"]["reverse_current_schottky_clamp"]
    c_bat54["mpn"] = "BAT54"
    c_bat54["vf_max_v"] = 0.30
    c_bat54["qualification_status"] = "CLOSED"
    _assert_rejected(
        "j36_d6_bat54_0v30_closed_claim",
        lambda: verify_m1_adr0010_and_reset_sense(mi_bat54, md_bat54),
        "BAT54",
    )
    md_vf32 = copy.deepcopy(delta)
    c_vf32 = md_vf32["u47_usb3_iso_wiring"]["phy_power_rails"]["J36_PCIE20_SATA30_USB30_2_AVDD_0V85"]["reverse_current_schottky_clamp"]
    c_vf32["vf_max_v"] = 0.32
    _assert_rejected(
        "j36_d6_vf_max_0v32_exceeds_0v30",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_vf32),
        "vf_max_v=0.320 V > 0.30 V",
    )
    md_closed = copy.deepcopy(delta)
    c_closed = md_closed["u47_usb3_iso_wiring"]["phy_power_rails"]["J36_PCIE20_SATA30_USB30_2_AVDD_0V85"]["reverse_current_schottky_clamp"]
    c_closed["qualification_status"] = "CLOSED"
    _assert_rejected(
        "j36_d6_unqualified_closed_claim",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_closed),
        "OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE",
    )

    # 34. D13 / Codex R4-4 & Opus P2: Incomplete 23 ns sum (omitting U18), wrong BL31 0x0C10 bit, missing ownership window
    md_sum23 = copy.deepcopy(delta)
    md_sum23["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["hardware_latch_propagation_ns_max"] = 23.0
    _assert_rejected(
        "reset_trap_incomplete_23ns_sum",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_sum23),
        "Codex R4-4 4-stage reset sum",
    )
    md_bl31_bad = copy.deepcopy(delta)
    md_bl31_bad["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["bl31_reset_policy"]["wdt_select_bit"] = 5
    _assert_rejected(
        "bl31_0x0c10_wrong_wdt_bit",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_bl31_bad),
        "BL31 0x0C10 bits",
    )
    md_win = copy.deepcopy(delta)
    md_win["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"].pop("window_2_updater_grant", None)
    _assert_rejected(
        "missing_u43_ownership_window",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_win),
        "3 U43 ownership windows",
    )

    # 35. D13 / Opus R4-1 & Codex R4-5: Missing boot_entry_relock_protocol, missing PB0=0 in 0x0A, wrong tPP=3ms
    md_norelock = copy.deepcopy(delta)
    md_norelock["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"].pop("boot_entry_relock_protocol", None)
    _assert_rejected(
        "missing_boot_entry_relock_protocol",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_norelock),
        "boot_entry_relock_protocol",
    )
    md_nopb0 = copy.deepcopy(delta)
    md_nopb0["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["step_1_stage"] = "Normal OS sends 0x0A REQUEST_UPDATER_MODE and reboots."
    _assert_rejected(
        "updater_0x0a_missing_pb0_pre_reset",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_nopb0),
        "PB0=0",
    )
    md_tpp3 = copy.deepcopy(delta)
    md_tpp3["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["tpp_max_ms"] = 3.0
    _assert_rejected(
        "updater_stale_tpp_3ms",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_tpp3),
        "tPP=5ms",
    )

    # 36. D13 / Opus R4-2: Reinserting duplicate stale ap_reset_sense block, drifting audit vs delta, stale tokens (AP_ALIVE_EC, 120 s updater, TPS74601, 663 GND)
    ma_dup = copy.deepcopy(audit)
    ma_dup["u3_stm32u575rit6_ds13737_audit"]["ap_reset_sense"] = {"stale": True}
    _assert_rejected(
        "audit_duplicate_stale_ap_reset_sense_block",
        lambda: verify_silicon_bsdl_audit(ma_dup, copy.deepcopy(intent), copy.deepcopy(delta)),
        "duplicate stale `ap_reset_sense`",
    )
    ma_drift = copy.deepcopy(audit)
    ma_drift["u3_stm32u575rit6_ds13737_audit"]["ap_reset_sense_wiring"]["pull"] = "drifted"
    _assert_rejected(
        "audit_reset_contract_diverges_from_delta",
        lambda: verify_silicon_bsdl_audit(ma_drift, copy.deepcopy(intent), copy.deepcopy(delta)),
        "diverges from rev-b-pinmux-delta.json",
    )
    ma_alive = copy.deepcopy(audit)
    ma_alive["u3_stm32u575rit6_ds13737_audit"]["m4_exti_guards"][1] = "Shares EXTI2 with PD2 AP_ALIVE_EC NVIC prio 0"
    _assert_rejected(
        "audit_stale_ap_alive_ec_guard",
        lambda: verify_silicon_bsdl_audit(ma_alive, copy.deepcopy(intent), copy.deepcopy(delta)),
        "Stale token `AP_ALIVE_EC`",
    )
    md_120s = copy.deepcopy(delta)
    md_120s["u43_nor_mux_wiring"]["wp_n_hardware_control"]["ota_write_protocol"] = "120 s updater WDT"
    _assert_rejected(
        "delta_stale_120s_updater_token",
        lambda: verify_silicon_bsdl_audit(copy.deepcopy(audit), copy.deepcopy(intent), md_120s),
        "Stale token `120 s updater`",
    )
    md_746 = copy.deepcopy(delta)
    md_746["u1_delta"][0]["note"] = "J36 powered by TPS74601PDRVR"
    _assert_rejected(
        "delta_stale_tps74601_u1_note",
        lambda: verify_silicon_bsdl_audit(copy.deepcopy(audit), copy.deepcopy(intent), md_746),
        "Stale token `TPS74601`",
    )
    ma_663 = copy.deepcopy(audit)
    ma_663["stackup_impact"] = "663 GND + 168 power"
    _assert_rejected(
        "audit_stale_663_gnd_prose",
        lambda: verify_silicon_bsdl_audit(ma_663, copy.deepcopy(intent), copy.deepcopy(delta)),
        "Stale token `663 GND`",
    )

    # 37. D14 / Codex R5-1, Opus R5-1 & Opus R5 P2:
    #     - Dropping updater-entry SR recovery (Codex R5-1)
    #     - Removing ap_internal_reset_disposition on an ownership window (Opus R5-1)
    #     - Claiming au34_trap_armed=True on a PB3=1 window (Opus R5-1)
    #     - Disarming au34_trap_armed on PB3=0 window_3_runtime_userspace (Opus R5-1)
    #     - Reinserting leftover PD2: 2 into exti_irq_lines_added (Opus R5 P2)
    md_nosr = copy.deepcopy(delta)
    md_nosr["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_entry_sr_recovery_required"] = False
    _assert_rejected(
        "updater_0x0a_dropped_sr_recovery",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_nosr),
        "Codex R5-1 violation",
    )
    md_nodisp = copy.deepcopy(delta)
    md_nodisp["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"].pop("ap_internal_reset_disposition", None)
    _assert_rejected(
        "window2_missing_ap_internal_reset_disposition",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_nodisp),
        "ap_internal_reset_disposition",
    )
    md_armed_pb3_hi = copy.deepcopy(delta)
    md_armed_pb3_hi["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["au34_trap_armed"] = True
    _assert_rejected(
        "window2_pb3_high_claiming_au34_trap_armed",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_armed_pb3_hi),
        "MUST have au34_trap_armed=False",
    )
    md_unarmed_pb3_lo = copy.deepcopy(delta)
    md_unarmed_pb3_lo["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_3_runtime_userspace"]["au34_trap_armed"] = False
    _assert_rejected(
        "window3_pb3_low_claiming_au34_trap_unarmed",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_unarmed_pb3_lo),
        "MUST have au34_trap_armed=True",
    )
    ma_pd2 = copy.deepcopy(audit)
    ma_pd2["u3_stm32u575rit6_ds13737_audit"]["exti_irq_lines_added"]["PD2"] = 2
    _assert_rejected(
        "audit_leftover_pd2_exti2",
        lambda: verify_silicon_bsdl_audit(ma_pd2, copy.deepcopy(intent), copy.deepcopy(delta)),
        "leftover PD2",
    )

    # 38. D15 / R6-1 & R6-2 negative mutations:
    #     - R6-1: panic=-1, panic=5, and missing panic=0 independently in window_2_updater_grant
    #       AND updater_safe_reset_policy, plus matching-copy mutations across BOTH delta and audit!
    #     - R6-2: hw-tshut-mode = <1>, missing hw-tshut-mode = <0>, and active SoC TSADC TSHUT -> U53
    #       claim when U1.AC39 is unwired (independent & matching copies)!
    md_w2_pm1 = copy.deepcopy(delta)
    md_w2_pm1["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"] = (
        md_w2_pm1["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"].replace("panic=0", "panic=-1")
    )
    _assert_rejected(
        "d15_r6_1_window2_panic_neg1",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_w2_pm1),
        "panic=0",
    )
    md_w2_p5 = copy.deepcopy(delta)
    md_w2_p5["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"] = (
        md_w2_p5["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"].replace("panic=0", "panic=5")
    )
    _assert_rejected(
        "d15_r6_1_window2_panic_pos5",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_w2_p5),
        "panic=0",
    )
    md_w2_p_both = copy.deepcopy(delta)
    md_w2_p_both["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"] += " panic=5"
    _assert_rejected(
        "d15_r6_1_window2_panic_extra_pos5",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_w2_p_both),
        "forbidden nonzero panic timeout",
    )
    md_w2_pmiss = copy.deepcopy(delta)
    md_w2_pmiss["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"] = (
        md_w2_pmiss["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"].replace("panic=0", "halt")
    )
    _assert_rejected(
        "d15_r6_1_window2_missing_panic0",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_w2_pmiss),
        "panic=0",
    )
    md_pol_pm1 = copy.deepcopy(delta)
    md_pol_pm1["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][2] = (
        "3. Updater kernel runs with panic=-1 (CONFIG_PANIC_TIMEOUT=0, effective kernel.panic=0)."
    )
    _assert_rejected(
        "d15_r6_1_policy_panic_neg1",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_pol_pm1),
        "panic=0",
    )
    md_pol_p5 = copy.deepcopy(delta)
    md_pol_p5["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][2] = (
        "3. Updater kernel runs with panic=0 and fallback panic=5 (CONFIG_PANIC_TIMEOUT=0, effective kernel.panic=0)."
    )
    _assert_rejected(
        "d15_r6_1_policy_panic_pos5",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_pol_p5),
        "forbidden nonzero panic timeout",
    )
    md_pol_pmiss = copy.deepcopy(delta)
    md_pol_pmiss["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][2] = (
        "3. Updater kernel halts indefinitely (CONFIG_PANIC_TIMEOUT=0, effective kernel.panic=0)."
    )
    _assert_rejected(
        "d15_r6_1_policy_missing_panic0",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_pol_pmiss),
        "panic=0",
    )
    # Matching copies (delta + audit identically mutated to panic=-1) MUST be rejected by verify_silicon_bsdl_audit too!
    ma_match_pm1 = copy.deepcopy(audit)
    ma_match_pm1["u3_stm32u575rit6_ds13737_audit"]["ap_reset_sense_wiring"] = copy.deepcopy(md_pol_pm1["ap_reset_sense_wiring"])
    _assert_rejected(
        "d15_r6_1_matching_copies_panic_neg1",
        lambda: verify_silicon_bsdl_audit(ma_match_pm1, copy.deepcopy(intent), md_pol_pm1),
        "D15 R6-1 violation",
    )
    # R6-2: hw-tshut-mode = <1> in window_2 / policy / TSADC row (independent and matching copies)
    md_tshut1 = copy.deepcopy(delta)
    md_tshut1["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][4] = (
        "5. SoC TSADC TSHUT uses hw-tshut-mode = <1> (AC39, RK806S-5 PMIC-internal)."
    )
    _assert_rejected(
        "d15_r6_2_policy_hw_tshut_mode_1",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_tshut1),
        "hw-tshut-mode = <0>",
    )
    md_tshut1_extra = copy.deepcopy(delta)
    md_tshut1_extra["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][4] += " Also allow hw-tshut-mode = <1>."
    _assert_rejected(
        "d15_r6_2_policy_extra_hw_tshut_mode_1",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_tshut1_extra),
        "hw-tshut-mode = <1> is forbidden while U1.AC39 is unwired",
    )
    md_soc_u53 = copy.deepcopy(delta)
    md_soc_u53["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][4] += " SoC TSADC TSHUT asserts PMIC_RESETB and clears U53 even while PB3=1."
    _assert_rejected(
        "d15_r6_2_policy_soc_tshut_clears_u53",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_soc_u53),
        "D15 R6-2 violation",
    )
    md_w2_soc_u53 = copy.deepcopy(delta)
    md_w2_soc_u53["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_2_updater_grant"]["ap_internal_reset_disposition"] += " TSADC TSHUT clears U53 in 27.3 ns."
    _assert_rejected(
        "d15_r6_2_window2_soc_tshut_clears_u53",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_w2_soc_u53),
        "D15 R6-2 violation",
    )
    ma_match_tshut = copy.deepcopy(audit)
    ma_match_tshut["u3_stm32u575rit6_ds13737_audit"]["ap_reset_sense_wiring"] = copy.deepcopy(md_soc_u53["ap_reset_sense_wiring"])
    _assert_rejected(
        "d15_r6_2_matching_copies_soc_tshut_clears_u53",
        lambda: verify_silicon_bsdl_audit(ma_match_tshut, copy.deepcopy(intent), md_soc_u53),
        "D15 R6-2 violation",
    )
    md_vec_tshut1 = copy.deepcopy(delta)
    for _v in md_vec_tshut1["ap_reset_sense_wiring"]["reset_vectors_enumerated"]:
        if _v.get("vector") == "TSADC_TSHUT_CRU_RESET":
            _v["mitigation"] += " Route TSADC_SHUT -> PMIC_RESETB with hw-tshut-mode = <1>."
    _assert_rejected(
        "d15_r6_2_tsadc_vector_hw_tshut_mode_1",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_vec_tshut1),
        "D15 R6-2 violation",
    )
    # D16 (Codex R7 + Opus R7 N1): Window 3 thermal policy (Delta, Audit standalone, and matching copies) + `drives` verb
    for _tag, _repl in (
        ("hw_tshut_mode_1", "WDT, SoC TSADC TSHUT hw-tshut-mode = <1>)"),
        ("soc_tsadc_pmic_resetb", "WDT, SoC TSADC_SHUT -> PMIC_RESETB)"),
    ):
        _md_w3 = copy.deepcopy(delta)
        _w3 = _md_w3["ap_reset_sense_wiring"]["runtime_u43_reclaim_and_fspi_cs0n_hardware_trap"]["u43_ownership_windows"]["window_3_runtime_userspace"]
        require("WDT, TSHUT)" in _w3["ap_internal_reset_disposition"], "expected Window 3 anchor text")
        _w3["ap_internal_reset_disposition"] = _w3["ap_internal_reset_disposition"].replace("WDT, TSHUT)", _repl)
        _assert_rejected(
            f"d16_r7_window3_delta_{_tag}",
            lambda d=_md_w3: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), d),
            "D15 R6-2 violation",
        )
        _ma_w3_only = copy.deepcopy(audit)
        _ma_w3_only["u3_stm32u575rit6_ds13737_audit"]["ap_reset_sense_wiring"] = copy.deepcopy(_md_w3["ap_reset_sense_wiring"])
        _assert_rejected(
            f"d16_r7_window3_audit_standalone_{_tag}",
            lambda a=_ma_w3_only: verify_silicon_bsdl_audit(a, copy.deepcopy(intent), None),
            "D15 R6-2 violation",
        )
        _assert_rejected(
            f"d16_r7_window3_matching_copies_{_tag}",
            lambda a=_ma_w3_only, d=_md_w3: verify_silicon_bsdl_audit(a, copy.deepcopy(intent), d),
            "D15 R6-2 violation",
        )
    md_drives_pmic = copy.deepcopy(delta)
    md_drives_pmic["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"]["updater_safe_reset_policy"][4] += (
        " SoC TSADC TSHUT independently drives U5.40 PMIC_RESETB -> U56 -> U53 -> U18."
    )
    _assert_rejected(
        "d16_r7_policy_soc_tshut_drives_pmic_resetb",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_drives_pmic),
        "D15 R6-2 violation",
    )

    return neg_count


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

    # 7. M1 Round-5 silicon-bsdl-audit.json parity (1253 balls, honest FU-009 split, 64/64 U3 + VCAP, Opus R4-2 verbatim parity + anti-staleness)
    audit = json.loads(AUDIT_PATH.read_text(encoding="utf-8"))
    verify_silicon_bsdl_audit(audit, intent, delta)

    # 8. 4 fw-hil-mcp negative mutations + B04/F21/M1-R5 contract negative mutations
    verify_negative_mutations(intent, truths, dts_text, report_schema, subcodes)
    contract_neg_count = verify_contract_negative_mutations(intent, delta, audit)

    remote_note = verify_remote_dtc() if args.remote else "not requested"
    print(
        f"[PASS] check_revb_dts_contract.py: schema+SHA OK, 5/5 checks closed, U1 balls={u1_count} unique/AF+allowlist verified, "
        f"U3 pins={u3_count} delta (64/64 DS13737 incl. VCAP=30, 9 EXTI, 0 conflicts), O2=W25Q256JWEIM+PC2+boot_entry_relock+ec_nor_write_env_meta+0x09_reclaim+U55/U56/U53/U18_FSPI_trap(34.5ns)+6x4_SND+BL31_0x0C10(11,6,0,1)+240s_Updater(tPP=5ms,0x0A_PB0), "
        f"ADR0010=75/75 M.2(RedCap DNP 29/31/35/37)+U9.PG(U9.VCC 47k/100k)+U49(1G97)->U48(SLVSD76C 45/60R)&U54.MR_N(TPS3808G15 >=180ms)->U52(1G97)&U50(1G98,<=28.8ns)->U46(1G32)+U47+U10+U51(J36 TPS7A5201 Slot3 >=1.27ms lead + D6 SCHOTTKY_CLAMP_TBD_M2_QUAL)+U9(TPS552892 30-row <=7.2A, inhibit<3.265V, retry>=3.55V), "
        f"U44=TXU0304PWR(3+1), U45=single-driver-per-net(SEL=0/1, S3B=A4Y_DOUT/S4B=A3_DIN), U43=A:EC/B:AP(4-ch), "
        f"INA232=0x48..0x4b, 1253-ball+FU-009(22/26+4 OPEN M2, 2/69 mapped) OK, fw-hil=exit 0 (dts={dts_sha[:12]}), overlay parity+sense-index OK "
        f"(ov={ov_sha_exp[:12]}), ee-verify=exit 0, sec-arch=exit 0, "
        f"4/4 fw-hil + {contract_neg_count}/{contract_neg_count} B04/F21/M1-R7 negative mutations caught, "
        f"remote_dtc={remote_note}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
