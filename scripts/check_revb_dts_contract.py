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
        "PC2" in closed_blob and "PC4" in closed_blob and "EXTI4" in closed_blob and "AP_ALIVE_EC" in closed_blob and "U53" in closed_blob,
        "datasheet_checks_closed missing PC2 + PC4 EXTI4 + AP_ALIVE_EC + U53 latch closure",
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


def verify_m1_adr0010_and_reset_sense(intent: dict, delta: dict) -> None:
    """M1 Round-3 Hardware Lock (D11):
    - R2-1 / Challenger R2-1: U9 = TI TPS552892RYQR regulated 3.79 V buck-boost, FB corner bounds
      (< 4.40 V, > 3.135 V), SW1-gated EN/UVLO V_IN(OFF)_min > 3.00 V, Q_BB_DISCHG bleed,
      full Wi-Fi co-load + USB-PD supplement-mode matrix, zero stale TPS259470/4.214 V claims.
    - R2-2: J36 = dedicated U51 TI TPS74601PDRVR 0.85 V LDO off VDD_3V3_IO Slot 5 ([0.8245, 0.8755] V),
      never RK806S-5 PLDO1 (1.8 V POR default).
    - R2-3 / Challenger R2-2 & R2-3: Active U24 = W25Q256JWEIM (never JWEIQ), U53 SN74LVC1G74DCUR
      PMIC_RESETB latch + PB9, AP_ALIVE_EC (U1.D39 -> U3.PD2 EXTI2), PC4/EXTI4, PC2 /WP,
      and EC-attested recovery Updater Mode.
    - R2-4: U49 SN74LVC1G08DBVR (SW1 AND U9.PG) gates U48.ON (45/60 Ohm QOD, never 150 Ohm),
      U50 SN74LVC1G14DBVR -> U46.B (SN74LVC1G32DBVR OR), U3.PA11 EXTI11 (Tpr >= 120 ms >= 100 ms),
      U52 SN74LVC1G17DBVR non-inverting buffer on VDD_BB_1V8_SW driving M.2 pin 6 (0 V in EC reset).
    - R2-5: 4x explicit RedCap DNP stuffing links on pins 29/31/35/37 (POPULATED on -AA, DNP on RM255C-GL).
    """
    instances = {inst["hierarchical_id"]: inst for inst in intent.get("instances", [])}
    pinmux = intent.get("pinmux_assignments", [])
    links = {lnk["link_id"]: lnk for lnk in intent.get("bus_links", [])}
    rails = {r["rail_id"]: r for r in intent.get("power_rails", [])}
    switches = {sw["switch_id"]: sw for sw in intent.get("kill_switches", [])}
    seq_edges = intent.get("sequencing_edges", [])

    # 1. R2-3 + Challenger R2-2 & R2-3: Active U24=W25Q256JWEIM, U53 latch, AP_ALIVE_EC (D39->PD2), PC2, PC4, Updater Mode
    u24 = instances.get("memory.boot_nor.U24")
    require(
        u24 is not None and u24.get("mpn") == "W25Q256JWEIM" and "truth_sha256" not in u24,
        f"Active Rev B U24 must be W25Q256JWEIM (QE=0, no stale JWEIQ truth_sha256), got {u24}",
    )
    u53 = instances.get("security.rst_latch.U53")
    require(
        u53 is not None and u53.get("mpn") == "SN74LVC1G74DCUR",
        f"Missing or wrong U53 PMIC_RESETB latch (expected SN74LVC1G74DCUR): {u53}",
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
    latch_doc = ars.get("u53_pmic_reset_latch", {})
    require(
        latch_doc.get("mpn") == "SN74LVC1G74DCUR"
        and "PMIC_RESETB" in str(latch_doc.get("pin_clr_n", ""))
        and "PB9" in str(latch_doc.get("pin_clk", "")),
        f"ap_reset_sense_wiring missing U53 SN74LVC1G74DCUR PMIC_RESETB latch spec: {latch_doc}",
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
        ),
        "electrical-intent-revb missing U53 latch pinmux (EC_PB9_AP_RST_LATCH_CLK / U53_Q_U18_A_PMIC_RST_LATCHED)",
    )
    alive_doc = ars.get("ap_alive_ec_internal_reset_detector", {})
    require(
        alive_doc.get("u1_ball") == "D39"
        and alive_doc.get("u3_pin_name") == "PD2"
        and alive_doc.get("u3_pin_number") == 54
        and alive_doc.get("u3_exti_line") == 2,
        f"ap_reset_sense_wiring missing AP_ALIVE_EC (U1.D39 -> U3.PD2 pin 54 EXTI2): {alive_doc}",
    )
    require(
        any(
            p.get("pad_id") == "AP_D39_GPIO1_A6_d"
            and p.get("peripheral") == "ec.ctrl.U3"
            and p.get("signal") == "AP_ALIVE_EC"
            for p in pinmux
        )
        and any(
            p.get("pad_id") == "EC_PD2_AP_ALIVE_EC"
            and p.get("peripheral") == "ap.core.U1"
            and p.get("signal") == "AP_ALIVE_EC"
            and p.get("mux_mode") == "EXTI2_IN"
            for p in pinmux
        ),
        "electrical-intent-revb missing AP_ALIVE_EC pinmux (AP_D39_GPIO1_A6_d / EC_PD2_AP_ALIVE_EC)",
    )
    wp = ars.get("u24_wp_n_structural_lock", {})
    require(
        wp.get("active_u24_mpn") == "W25Q256JWEIM"
        and wp.get("u3_pin_number") == 10
        and wp.get("u3_pin_name") == "PC2"
        and wp.get("pull") == "ext_10k_pd_to_gnd",
        f"O2 structural U24_WP_N lock missing or invalid (expected W25Q256JWEIM + U3.PC2 pin 10 + ext_10k_pd_to_gnd): {wp}",
    )
    upd = wp.get("ota_mediation_updater_mode", {})
    require(
        upd.get("mode_name") == "EC_ATTESTED_RECOVERY_UPDATER_MODE"
        and "REQUEST_UPDATER_MODE" in str(upd.get("step_1_stage", ""))
        and "AP_ALIVE_EC" in str(upd.get("step_2_ec_verify_and_grant", ""))
        and "FINISH_UPDATER_REBOOT" in str(upd.get("step_3_recovery_write", ""))
        and "PC2=LOW" in str(upd.get("step_4_ec_relock_and_reverify", "")),
        f"Challenger R2-3 EC-attested recovery Updater Mode missing or incomplete: {upd}",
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
        "AP_WATCHDOG_CRU_RESET",
        "TSADC_TSHUT_CRU_RESET",
    }
    require(
        required_vectors.issubset(vec_names),
        f"ap_reset_sense_wiring missing enumerated reset vectors: {sorted(required_vectors - vec_names)}",
    )

    # 2. R2-4 + R2-2 + R2-5: U49 PG-gate -> U48 (45/60 Ohm QOD) & U50 -> U46 OR, U52 pin 6 non-inv buffer, Tpr >= 100 ms, U51 J36 LDO, U47/U10, RedCap DNP links
    u46 = instances.get("security.bb_ri_gate.U46")
    require(
        u46 is not None and u46.get("mpn") == "SN74LVC1G32DBVR",
        f"U46 must be SN74LVC1G32DBVR OR gate (not SN74LVC1G08DBVR AND gate): {u46}",
    )
    u49 = instances.get("security.bb_pg_gate.U49")
    require(
        u49 is not None and u49.get("mpn") == "SN74LVC1G08DBVR",
        f"Missing or wrong U49 PG gate (expected SN74LVC1G08DBVR): {u49}",
    )
    u50 = instances.get("security.bb_pg_inv.U50")
    require(
        u50 is not None and u50.get("mpn") == "SN74LVC1G14DBVR",
        f"Missing or wrong U50 PG inverter (expected SN74LVC1G14DBVR): {u50}",
    )
    u51 = instances.get("power.usb3_ldo_0v85.U51")
    require(
        u51 is not None and u51.get("mpn") == "TPS74601PDRVR",
        f"Missing or wrong U51 J36 0.85 V LDO (expected TPS74601PDRVR): {u51}",
    )
    u52 = instances.get("security.bb_pwr_off_buf.U52")
    require(
        u52 is not None and u52.get("mpn") == "SN74LVC1G17DBVR",
        f"Missing or wrong U52 M.2 pin 6 non-inverting buffer (expected SN74LVC1G17DBVR): {u52}",
    )
    u46_doc = delta.get("u46_wake_and_u48_vdd_bb_1v8_sw", {})
    require(
        u46_doc.get("u46_mpn") == "SN74LVC1G32DBVR"
        and u46_doc.get("u49_pg_gate", {}).get("mpn") == "SN74LVC1G08DBVR"
        and u46_doc.get("u50_pg_inverter", {}).get("mpn") == "SN74LVC1G14DBVR"
        and u46_doc.get("u52_pin6_buffer", {}).get("mpn") == "SN74LVC1G17DBVR",
        f"u46_wake_and_u48_vdd_bb_1v8_sw missing U49/U50/U52/U46 hardware chain: {u46_doc.keys()}",
    )
    qod = u46_doc.get("u48_qod_spec", {})
    require(
        float(qod.get("rpd_typ_ohm_at_1v8", 0.0)) == 45.0
        and float(qod.get("rpd_max_ohm_at_1v8", 0.0)) == 60.0
        and "150 Ohm" not in str(u46_doc.get("u48_output_rail", "")),
        f"U48 TPS22918 QOD must be 45 Ohm typ / 60 Ohm max @ 1.8 V (never stale 150 Ohm): {qod}",
    )
    tpr_doc = u46_doc.get("u52_pin6_buffer", {}).get("tpr_sequencing", {})
    require(
        float(tpr_doc.get("ec_enforced_delay_ms", 0.0)) >= 100.0
        and float(tpr_doc.get("rm520n_gl_min_tpr_ms", 0.0)) >= 100.0,
        f"M.2 pin 6 Tpr must be >= 100 ms (120 ms EC enforced per RM520N-GL Fig.9/Table 9): {tpr_doc}",
    )
    tt = u46_doc.get("truth_table", [])
    tt_keys = {(r.get("sw1"), r.get("u9_pg"), r.get("wake_on_wan_n")) for r in tt}
    require(
        {(0, 0, "0"), (0, 0, "1"), (0, 0, "float"), (1, 0, "0"), (1, 0, "float"), (1, 1, "1"), (1, 1, "float"), (1, 1, "0")}.issubset(tt_keys),
        f"U46 truth_table must cover SW1=0, SW1=1/U9.PG=0 fault, and SW1=1/U9.PG=1 states, got {sorted(tt_keys)}",
    )
    for row in tt:
        if row["sw1"] == 0 or row["u9_pg"] == 0:
            require(
                row.get("pc5_y") == 1,
                f"U46 truth_table violates de-asserted HIGH on SW1=0 or U9.PG=0: {row}",
            )
        elif row["wake_on_wan_n"] == "0":
            require(row.get("pc5_y") == 0, f"U46 truth_table must pass active-LOW wake when SW1=1 & U9.PG=1: {row}")
        else:
            require(row.get("pc5_y") == 1, f"U46 truth_table must idle HIGH when SW1=1 & U9.PG=1 & WAKE#!=0: {row}")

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
        ),
        "U48.ON must be PG-gated via U49 (U49_Y_BB_PWR_GOOD_SW_U48_ON + sequencing mechanism=pgood + EC_PA11_BB_PWR_GOOD_SW)",
    )

    u47 = instances.get("security.usb3_iso.U47")
    require(
        u47 is not None and u47.get("mpn") == "TMUXHS4212IRKSR",
        f"Missing or wrong U47 MPN (expected TMUXHS4212IRKSR): {u47}",
    )
    aon_sinks = set(rails.get("1V8_AON", {}).get("sinks", []))
    req_aon_sinks = {"security.usb3_iso.U47", "power.sw_bb1v8.U48", "security.bb_pg_gate.U49", "security.bb_pg_inv.U50", "security.rst_latch.U53"}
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
    # R2-2: J36 must be powered by dedicated U51 TPS74601PDRVR (never RK806S-5 PLDO1) inside [0.8245, 0.8755] V
    vdd_u3_0v85 = rails.get("VDD_USB3_PHY_0V85")
    require(
        "VDD_USB3_PHY_1V8" in rails
        and vdd_u3_0v85 is not None
        and vdd_u3_0v85.get("source_ref") == "power.usb3_ldo_0v85.U51",
        f"J36 VDD_USB3_PHY_0V85 must be sourced by power.usb3_ldo_0v85.U51 (not RK806S-5 PLDO1): {vdd_u3_0v85}",
    )
    j36_doc = u47_doc.get("phy_power_rails", {}).get("J36_PCIE20_SATA30_USB30_2_AVDD_0V85", {})
    j36_fb = j36_doc.get("fb_divider", {})
    require(
        j36_doc.get("mpn") == "TPS74601PDRVR"
        and j36_doc.get("source_ref") == "power.usb3_ldo_0v85.U51"
        and float(j36_fb.get("vout_min_125c_v", 0.0)) >= 0.8245
        and float(j36_fb.get("vout_max_125c_v", 9.9)) <= 0.8755,
        f"J36 U51 TPS74601PDRVR 0.85 V bounds [0.8245, 0.8755] V invalid: {j36_doc}",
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

    # 3. R2-1 / Challenger R2-1: U9 = TI TPS552892RYQR regulated 3.79 V buck-boost + corner math + VSYS burst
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
    fb_c = pwr.get("fb_divider_corner_analysis", {})
    require(
        float(fb_c.get("vout_max_corner_v", 9.9)) < 4.40
        and float(fb_c.get("vout_min_corner_v", 0.0)) > 3.135
        and float(fb_c.get("vout_min_4a_dc_v", 0.0)) > 3.135,
        f"U9 TPS552892 FB corner bounds violate M.2 (3.135, 4.40) V: {fb_c}",
    )
    uv = pwr.get("sw1_gated_en_uvlo", {})
    uv_off = uv.get("v_in_off_min_typ_max_v", [0.0, 0.0, 0.0])
    require(
        len(uv_off) == 3 and float(uv_off[0]) > 3.00,
        f"U9 EN/UVLO V_IN(OFF)_min ({uv_off}) must be strictly > 3.00 V TPS552892 VIN_min",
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

    # 4. C2 + R2-4 + R2-5: Complete 75/75 M.2 Key-B per-SKU map, pin 24 DNP, RedCap DNP links (29/31/35/37), & pins {6,8,23,67}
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
    # R2-5: Explicit DNP stuffing links on RedCap reserved SuperSpeed pins 29/31/35/37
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
        p6_term.get("drive_topology") == "NON_INVERTING_PUSH_PULL_BUFFER_U52"
        and p6_term.get("buffer_mpn") == "SN74LVC1G17DBVR"
        and float(p6_term.get("reset_default_v", 9.9)) == 0.0
        and float(p6_term.get("tpr_min_ms", 0.0)) >= 100.0,
        f"M.2 pin 6 must use non-inverting U52 SN74LVC1G17DBVR (0 V reset default, Tpr >= 100 ms): {p6_term}",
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
        "Missing non-inverting U52 M.2 pin 6 pinmux chain (EC_PB15_BB_FULL_CARD_PWR_OFF_N -> U52 -> U4)",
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
        and 'openphone,pad-id = "EC_PD2_AP_ALIVE_EC";' in ov_text
        and 'openphone,pad-id = "EC_PB9_AP_RST_LATCH_CLK";' in ov_text,
        "EC overlay missing D11 EC GPIO bindings (PC2, PB15, PB10, PA1, PA11, PD2, PB9)",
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


def verify_silicon_bsdl_audit(audit: dict, intent: dict) -> None:
    require(
        audit.get("rev_b_source_sha256") == intent.get("source_sha256"),
        "silicon-bsdl-audit.json rev_b_source_sha256 mismatch",
    )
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
    pins_64 = u3a.get("all_64_pins", [])
    by_p = {r.get("pin"): r for r in pins_64}
    require(
        set(by_p.keys()) == set(range(1, 65)),
        f"U3 LQFP-64 audit must cover all 64/64 pins (1..64), missing={sorted(set(range(1, 65)) - set(by_p.keys()))}",
    )
    require(
        u3a.get("rev_a_wired_count") == 23
        and u3a.get("rev_b_delta_count") == 25
        and u3a.get("system_power_remaining_count") == 11
        and u3a.get("spare_gpio_count") == 5
        and by_p[30].get("pin_name") == "VCAP"
        and 30 in u3a.get("power_ground_system_pins", {}).get("VCAP", [])
        and u3a.get("vcap_requirement", {}).get("pin") == 30
        and by_p[44].get("signal") == "BB_PWR_GOOD_SW"
        and by_p[54].get("signal") == "AP_ALIVE_EC"
        and by_p[62].get("signal") == "EC_AP_RST_LATCH_CLK",
        f"U3 LQFP-64 audit missing VCAP=30 or D11 pins 44/54/62 (23+25+11+5=64): {u3a.get('rev_b_delta_count')}",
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

    def _assert_rejected(name: str, fn, expected_substr: str) -> None:
        try:
            fn()
        except AssertionError as exc:
            require(
                expected_substr in str(exc),
                f"negative contract case `{name}` raised unexpected AssertionError: {exc}",
            )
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

    # 25. R2-3 / Challenger R2-2: Missing AP_ALIVE_EC (U1.D39/U3.PD2) or U53 latch must be rejected
    mi_alive = copy.deepcopy(intent)
    mi_alive["pinmux_assignments"] = [
        p for p in mi_alive["pinmux_assignments"] if p["pad_id"] != "EC_PD2_AP_ALIVE_EC"
    ]
    _assert_rejected(
        "missing_ap_alive_ec",
        lambda: verify_m1_adr0010_and_reset_sense(mi_alive, copy.deepcopy(delta)),
        "AP_ALIVE_EC",
    )
    mi_u53 = copy.deepcopy(intent)
    mi_u53["instances"] = [i for i in mi_u53["instances"] if i["hierarchical_id"] != "security.rst_latch.U53"]
    _assert_rejected(
        "missing_u53_pmic_latch",
        lambda: verify_m1_adr0010_and_reset_sense(mi_u53, copy.deepcopy(delta)),
        "SN74LVC1G74DCUR",
    )

    # 26. Challenger R2-3: Missing EC-attested recovery Updater Mode must be rejected
    md_upd = copy.deepcopy(delta)
    md_upd["ap_reset_sense_wiring"]["u24_wp_n_structural_lock"]["ota_mediation_updater_mode"] = {}
    _assert_rejected(
        "missing_ec_updater_mode",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_upd),
        "Updater Mode",
    )

    # 27. R2-4: U48 not PG-gated, pin 6 early-HIGH in reset, Tpr < 100 ms, and stale 150 Ohm QOD must be rejected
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
    md_tpr["u46_wake_and_u48_vdd_bb_1v8_sw"]["u52_pin6_buffer"]["tpr_sequencing"]["ec_enforced_delay_ms"] = 20.0
    _assert_rejected(
        "m2_pin6_tpr_lt_100ms",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_tpr),
        "Tpr must be >= 100 ms",
    )
    md_qod = copy.deepcopy(delta)
    md_qod["u46_wake_and_u48_vdd_bb_1v8_sw"]["u48_qod_spec"]["rpd_typ_ohm_at_1v8"] = 150.0
    _assert_rejected(
        "u48_stale_150r_qod",
        lambda: verify_m1_adr0010_and_reset_sense(copy.deepcopy(intent), md_qod),
        "45 Ohm typ / 60 Ohm max",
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

    return 31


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

    # 7. M1 Round-2 silicon-bsdl-audit.json parity (1253 balls, honest FU-009 split, 64/64 U3 + VCAP)
    audit = json.loads(AUDIT_PATH.read_text(encoding="utf-8"))
    verify_silicon_bsdl_audit(audit, intent)

    # 8. 4 fw-hil-mcp negative mutations + 17 B04/F21/M1-R2 contract negative mutations
    verify_negative_mutations(intent, truths, dts_text, report_schema, subcodes)
    contract_neg_count = verify_contract_negative_mutations(intent, delta, audit)

    remote_note = verify_remote_dtc() if args.remote else "not requested"
    print(
        f"[PASS] check_revb_dts_contract.py: schema+SHA OK, 5/5 checks closed, U1 balls={u1_count} unique/AF+allowlist verified, "
        f"U3 pins={u3_count} delta (64/64 DS13737 incl. VCAP=30, 0 conflicts), O2=W25Q256JWEIM+PC2+U53(1G74)+AP_ALIVE_EC(D39/PD2)+PC4+UpdaterMode, "
        f"ADR0010=75/75 M.2(RedCap DNP 29/31/35/37)+U49(PG-gate)->U48(45/60R QOD)/U50->U46(1G32 OR)+U52(1G17 pin6 Tpr>=120ms)+U47+U10+U51(J36 TPS74601)+U9(TPS552892 3.79V), "
        f"U44=TXU0304PWR(3+1), U45=single-driver-per-net(SEL=0/1, S3B=A4Y_DOUT/S4B=A3_DIN), U43=A:EC/B:AP(4-ch), "
        f"INA232=0x48..0x4b, 1253-ball+FU-009(22/26+4 OPEN M2, 2/69 mapped) OK, fw-hil=exit 0 (dts={dts_sha[:12]}), overlay parity+sense-index OK "
        f"(ov={ov_sha_exp[:12]}), ee-verify=exit 0, sec-arch=exit 0, "
        f"4/4 fw-hil + {contract_neg_count}/{contract_neg_count} B04/F21/M1-R3 negative mutations caught, "
        f"remote_dtc={remote_note}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
