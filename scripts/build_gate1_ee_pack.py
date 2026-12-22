#!/usr/bin/env python3
"""Deterministic generator for the Phase 4 Exit / Gate 1 EE Review Pack (4a-5).

Pure Python 3 stdlib (zero third-party dependencies).

Modes:
  --remote      Run headless KiCad 9 exports/renders on the remote x86_64 host
                via scripts/run_remote_kicad.sh (using CG_KICAD_HOST / CG_SOLVER_HOST)
                and generate all offline BOM/iBOM/plates/BRINGUP/checklist artifacts.
  --no-remote   Reuse existing KiCad PDF/PNG/STEP outputs under ee-pack/ and
                deterministically regenerate BOM.csv, BOM.xlsx, BOM.md, ibom.html,
                plates/, BRINGUP.md, and EE-SIGNOFF-CHECKLIST.md offline.
"""

from __future__ import annotations

import argparse
import csv
import html
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

REPO_ROOT = Path(__file__).resolve().parent.parent
CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
REV_A_DIR = CARRIER_DIR / "rev-a-release"
KICAD_DIR = CARRIER_DIR / "kicad"
PLATES_SRC_DIR = CARRIER_DIR / "plates"
EE_PACK_DIR = CARRIER_DIR / "gate1-review-pack" / "ee-pack"
REMOTE_KICAD_SCRIPT = REPO_ROOT / "scripts" / "run_remote_kicad.sh"

LOCKED_TIMESTAMP = (2026, 12, 21, 0, 0, 0)
LOCKED_ISO_DATE = "2026-12-21T00:00:00Z"
PENDING_TRACK_A_MSG = (
    "Pending Track A merge — run build_gate1_ee_pack.py --no-remote after integration"
)

EXPECTED_KICAD_OUTPUTS = (
    "schematic/openphone-v1-phase4a-schematic.pdf",
    "pcb/openphone-v1-phase4a-assembly-top.pdf",
    "pcb/openphone-v1-phase4a-assembly-bottom.pdf",
    "pcb/openphone-v1-phase4a-copper-layers.pdf",
    "pcb/openphone-v1-phase4a-board.step",
    "pcb/pcb-3d-top.png",
    "pcb/pcb-3d-bottom.png",
    "pcb/pcb-3d-iso.png",
)


# ---------------------------------------------------------------------------
# Pure-stdlib data loaders
# ---------------------------------------------------------------------------


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_optional_json(path: Path) -> Any | None:
    if not path.is_file():
        return None
    return load_json(path)


def parse_bom_yaml(path: Path) -> dict[str, dict[str, str]]:
    """Parse top-level BOM line metadata from bom.yaml using pure stdlib.

    Keyed by canonical sorted comma-joined refdes string (matching bom.lock.json line_id)
    and also by individual refdes via secondary lookup if needed.
    """
    text = path.read_text(encoding="utf-8")
    marker = "\nlines:\n"
    idx = text.index(marker) + len(marker)
    body = text[idx:]
    raw_blocks = re.split(r"(?m)^  - ", body)

    by_line_id: dict[str, dict[str, str]] = {}
    for block in raw_blocks:
        stripped = block.strip()
        if not stripped or stripped.startswith("#"):
            continue
        rec: dict[str, str] = {}
        for line_idx, raw_line in enumerate(block.splitlines()):
            # First line of a split block starts directly with the key (e.g. "refdes: [U1]")
            # Subsequent top-level keys of the line entry are indented by exactly 4 spaces.
            if line_idx == 0:
                s = raw_line.strip()
            elif raw_line.startswith("    ") and not raw_line.startswith("      "):
                s = raw_line.strip()
            else:
                continue
            if not s or s.startswith("#") or ":" not in s:
                continue
            k, v = s.split(":", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                v = v[1:-1]
            elif len(v) >= 2 and v[0] == "'" and v[-1] == "'":
                v = v[1:-1]
            if k not in rec:
                rec[k] = v
        ref_raw = rec.get("refdes", "")
        refs = [r.strip() for r in ref_raw.strip("[]").split(",") if r.strip()]
        if refs:
            line_id = ",".join(sorted(refs))
            rec["refdes_list"] = ",".join(refs)
            by_line_id[line_id] = rec
    return by_line_id


def parse_kicad_stackup(pcb_text: str) -> list[dict[str, str]]:
    """Extract the (stackup ...) table from openphone-v1-phase4a.kicad_pcb."""
    m = re.search(r"\(stackup\b(.*?)\n\t\t\)", pcb_text, re.S)
    if not m:
        return []
    block = m.group(1)
    layers: list[dict[str, str]] = []
    for lm in re.finditer(r'\(layer\s+"([^"]+)"([^\n]*)\)', block):
        name = lm.group(1)
        rest = lm.group(2)

        def grab(key: str) -> str:
            km = re.search(rf'\({key}\s+"?([^")]+)"?\)', rest)
            return km.group(1) if km else ""

        layers.append(
            {
                "name": name,
                "type": grab("type"),
                "thickness_mm": grab("thickness"),
                "material": grab("material"),
                "epsilon_r": grab("epsilon_r"),
                "loss_tangent": grab("loss_tangent"),
                "color": grab("color"),
            }
        )
    return layers


def _iter_sexpr_blocks(text: str, head: str) -> list[str]:
    """Iterate balanced top-level S-expression blocks starting with '\\n\\t(<head> '."""
    pat = f"\n\t({head} "
    out: list[str] = []
    pos = 0
    n = len(text)
    while True:
        idx = text.find(pat, pos)
        if idx == -1:
            break
        start = idx + 2
        depth = 0
        in_str = False
        esc = False
        i = start
        while i < n:
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        out.append(text[start : i + 1])
                        pos = i + 1
                        break
            i += 1
        else:
            break
    return out


def parse_kicad_pcb_for_ibom(pcb_path: Path) -> dict[str, Any]:
    """Extract board outline, footprints, real F.CrtYd/B.CrtYd boxes, pads, and nets from .kicad_pcb."""
    pcb = pcb_path.read_text(encoding="utf-8")

    # Board outline from Edge.Cuts gr_rect
    m_edge = re.search(
        r'\(gr_rect\s+\(start\s+([-0-9.]+)\s+([-0-9.]+)\)\s+\(end\s+([-0-9.]+)\s+([-0-9.]+)\).*?\(layer\s+"Edge\.Cuts"\)',
        pcb,
        re.S,
    )
    if m_edge:
        x0, y0, x1, y1 = (float(m_edge.group(i)) for i in range(1, 5))
    else:
        x0, y0, x1, y1 = 25.0, 25.0, 175.0, 125.0
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    board_w = round(abs(x1 - x0), 4)
    board_h = round(abs(y1 - y0), 4)

    net_list: list[str] = [""]
    net_to_idx: dict[str, int] = {"": 0}

    def get_net_idx(name: str) -> int:
        if name not in net_to_idx:
            net_to_idx[name] = len(net_list)
            net_list.append(name)
        return net_to_idx[name]

    footprints: dict[str, dict[str, Any]] = {}
    mounting_holes: list[dict[str, Any]] = []

    pad_re = re.compile(
        r'\(pad\s+"([^"]*)"\s+(\S+)\s+(\S+)\s+'
        r"\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)\s+"
        r"\(size\s+([-0-9.]+)\s+([-0-9.]+)\)"
        r'(.*?)\n\t\t\)',
        re.S,
    )
    rect_re = re.compile(
        r'\(fp_rect\s+\(start\s+([-0-9.]+)\s+([-0-9.]+)\)\s+\(end\s+([-0-9.]+)\s+([-0-9.]+)\).*?\(layer\s+"([^"]+)"\)',
        re.S,
    )
    line_re = re.compile(
        r'\(fp_line\s+\(start\s+([-0-9.]+)\s+([-0-9.]+)\)\s+\(end\s+([-0-9.]+)\s+([-0-9.]+)\).*?\(layer\s+"([^"]+)"\)',
        re.S,
    )
    circle_re = re.compile(
        r'\(fp_circle\s+\(center\s+([-0-9.]+)\s+([-0-9.]+)\)\s+\(end\s+([-0-9.]+)\s+([-0-9.]+)\).*?\(layer\s+"([^"]+)"\)',
        re.S,
    )

    for block in _iter_sexpr_blocks(pcb, "footprint"):
        m_fp_name = re.match(r'\(footprint\s+"([^"]+)"', block)
        fp_lib_name = m_fp_name.group(1) if m_fp_name else ""

        m_layer = re.search(r'\n\t\t\(layer\s+"([^"]+)"\)', block)
        layer = m_layer.group(1) if m_layer else "F.Cu"
        side = "B" if layer.startswith("B.") else "F"

        m_at = re.search(r"\n\t\t\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)", block)
        if not m_at:
            continue
        fx = float(m_at.group(1))
        fy = float(m_at.group(2))
        frot = float(m_at.group(3) or 0.0)

        m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]*)"', block)
        m_val = re.search(r'\(property\s+"Value"\s+"([^"]*)"', block)
        ref = m_ref.group(1) if m_ref else ""
        val = m_val.group(1) if m_val else ""

        # Compute local courtyard bounding box from CrtYd primitives
        crtyd_xs: list[float] = []
        crtyd_ys: list[float] = []
        for rm in rect_re.finditer(block):
            if "CrtYd" in rm.group(5):
                crtyd_xs.extend([float(rm.group(1)), float(rm.group(3))])
                crtyd_ys.extend([float(rm.group(2)), float(rm.group(4))])
        for lm in line_re.finditer(block):
            if "CrtYd" in lm.group(5):
                crtyd_xs.extend([float(lm.group(1)), float(lm.group(3))])
                crtyd_ys.extend([float(lm.group(2)), float(lm.group(4))])
        for cm in circle_re.finditer(block):
            if "CrtYd" in cm.group(5):
                ccx, ccy = float(cm.group(1)), float(cm.group(2))
                ex, ey = float(cm.group(3)), float(cm.group(4))
                r = math.hypot(ex - ccx, ey - ccy)
                crtyd_xs.extend([ccx - r, ccx + r])
                crtyd_ys.extend([ccy - r, ccy + r])

        # Extract pads (in local footprint coords)
        pads: list[list[Any]] = []
        fp_nets: set[int] = set()
        for pm in pad_re.finditer(block):
            pnum = pm.group(1)
            ptype = pm.group(2)
            pshape = pm.group(3)
            px = float(pm.group(4))
            py = float(pm.group(5))
            pw = float(pm.group(7))
            ph = float(pm.group(8))
            prest = pm.group(9)
            m_net = re.search(r'\(net\s+\d+\s+"([^"]*)"\)', prest)
            net_name = m_net.group(1) if m_net else ""
            nidx = get_net_idx(net_name)
            if nidx:
                fp_nets.add(nidx)
            # Compact pad tuple: [x, y, w, h, shape_code, net_idx, pin_num]
            sc = "c" if pshape == "circle" else ("o" if pshape == "oval" else "r")
            if ptype == "thru_hole":
                sc = "t"
            pads.append([round(px, 3), round(py, 3), round(pw, 3), round(ph, 3), sc, nidx, pnum])
            if not crtyd_xs:
                crtyd_xs.extend([px - pw / 2.0, px + pw / 2.0])
                crtyd_ys.extend([py - ph / 2.0, py + ph / 2.0])

        if crtyd_xs and crtyd_ys:
            bbox = [
                round(min(crtyd_xs), 3),
                round(min(crtyd_ys), 3),
                round(max(crtyd_xs), 3),
                round(max(crtyd_ys), 3),
            ]
        else:
            bbox = [-0.5, -0.5, 0.5, 0.5]

        # Store position relative to top-left of board outline (SVG coordinates: +x right, +y down)
        # Plus canonical board-center coordinates (right-handed Z-up: +x right, +y up).
        rec = {
            "ref": ref,
            "val": val,
            "fp": fp_lib_name,
            "side": side,
            "sx": round(fx - x0, 3),
            "sy": round(fy - y0, 3),
            "x": round(fx - cx, 3),
            "y": round(cy - fy, 3),
            "rot": round(frot, 2),
            "bbox": bbox,
            "pads": pads,
            "nets": sorted(fp_nets),
        }
        if ref.startswith("MH"):
            mounting_holes.append(rec)
        else:
            footprints[ref] = rec

    return {
        "board_w": board_w,
        "board_h": board_h,
        "origin_kicad": [x0, y0, x1, y1],
        "nets": net_list,
        "footprints": footprints,
        "mounting_holes": mounting_holes,
    }


# ---------------------------------------------------------------------------
# Step 1: Remote KiCad 9 generation & plates copy
# ---------------------------------------------------------------------------


def run_remote_kicad_exports(host: str | None) -> None:
    """Invoke scripts/run_remote_kicad.sh once to export all KiCad 9 EE review artifacts."""
    env = os.environ.copy()
    if host:
        env["CG_KICAD_HOST"] = host
    if not env.get("CG_KICAD_HOST") and not env.get("CG_SOLVER_HOST"):
        raise SystemExit(
            "ERROR: --remote requires CG_KICAD_HOST (or CG_SOLVER_HOST) in environment or --host"
        )

    # Single atomic container run inside /work (which maps designs/phase4a-carrier/kicad)
    kicad_cmds = " && ".join(
        [
            "mkdir -p ee_out/schematic ee_out/pcb",
            (
                "kicad-cli sch export pdf --exclude-pdf-metadata "
                "-o ee_out/schematic/openphone-v1-phase4a-schematic.pdf "
                "openphone-v1-phase4a.kicad_sch"
            ),
            (
                "kicad-cli pcb export pdf "
                "-l F.SilkS,F.Fab,F.CrtYd,Edge.Cuts,F.Cu "
                "--mode-single --include-border-title "
                "-o ee_out/pcb/openphone-v1-phase4a-assembly-top.pdf "
                "openphone-v1-phase4a.kicad_pcb"
            ),
            (
                "kicad-cli pcb export pdf "
                "-l B.SilkS,B.Fab,B.CrtYd,Edge.Cuts,B.Cu "
                "--mode-single --mirror --include-border-title "
                "-o ee_out/pcb/openphone-v1-phase4a-assembly-bottom.pdf "
                "openphone-v1-phase4a.kicad_pcb"
            ),
            (
                "mkdir -p ee_out/pcb/copper_tmp && "
                "kicad-cli pcb export pdf "
                "-l F.Cu,In1.Cu,In2.Cu,In3.Cu,In4.Cu,In5.Cu,In6.Cu,B.Cu "
                "--common-layers Edge.Cuts --mode-multipage --include-border-title "
                "-o ee_out/pcb/copper_tmp "
                "openphone-v1-phase4a.kicad_pcb && "
                "mv ee_out/pcb/copper_tmp/openphone-v1-phase4a.pdf "
                "ee_out/pcb/openphone-v1-phase4a-copper-layers.pdf && "
                "rmdir ee_out/pcb/copper_tmp"
            ),
            (
                "kicad-cli pcb export step --board-only --force "
                "-o ee_out/pcb/openphone-v1-phase4a-board.step "
                "openphone-v1-phase4a.kicad_pcb"
            ),
            (
                "kicad-cli pcb render --quality high --width 1600 --height 1200 "
                "--perspective --floor --background opaque --side top "
                "-o ee_out/pcb/pcb-3d-top.png "
                "openphone-v1-phase4a.kicad_pcb"
            ),
            (
                "kicad-cli pcb render --quality high --width 1600 --height 1200 "
                "--perspective --floor --background opaque --side bottom "
                "-o ee_out/pcb/pcb-3d-bottom.png "
                "openphone-v1-phase4a.kicad_pcb"
            ),
            (
                "kicad-cli pcb render --quality high --width 1600 --height 1200 "
                "--perspective --floor --background opaque --side top "
                '--rotate "-35,0,30" --zoom 0.88 '
                "-o ee_out/pcb/pcb-3d-iso.png "
                "openphone-v1-phase4a.kicad_pcb"
            ),
        ]
    )

    with tempfile.TemporaryDirectory(prefix="gate1_kicad_pull_") as tmp_dir:
        cmd = [
            str(REMOTE_KICAD_SCRIPT),
            "--workdir",
            str(KICAD_DIR),
            "--pull-dir",
            tmp_dir,
            "--pull-subpath",
            "ee_out",
            "--",
            "sh",
            "-c",
            kicad_cmds,
        ]
        print("[gate1-ee-pack] Running remote KiCad 9 exports & 3D renders...")
        res = subprocess.run(cmd, env=env, check=False)
        if res.returncode != 0:
            raise SystemExit(f"ERROR: remote KiCad 9 export failed with exit code {res.returncode}")

        pull_root = Path(tmp_dir)
        for rel in EXPECTED_KICAD_OUTPUTS:
            src = pull_root / rel
            if not src.is_file():
                raise SystemExit(f"ERROR: expected remote KiCad output missing: {rel}")
            dst = EE_PACK_DIR / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith(".step"):
                step_txt = src.read_text(encoding="utf-8")
                step_clean = "\n".join(line.rstrip(" \t") for line in step_txt.splitlines()) + "\n"
                dst.write_text(step_clean, encoding="utf-8")
            else:
                shutil.copy2(src, dst)
            print(f"  [ok] {rel} ({dst.stat().st_size:,} bytes)")


def copy_plates() -> list[str]:
    """Copy verified Phase 4a SVG/PNG plates into ee-pack/plates/."""
    dst_dir = EE_PACK_DIR / "plates"
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for ext in ("*.svg", "*.png"):
        for src in sorted(PLATES_SRC_DIR.glob(ext)):
            dst = dst_dir / src.name
            shutil.copy2(src, dst)
            copied.append(src.name)
    return copied


# ---------------------------------------------------------------------------
# Step 2: BOM normalization + BOM.csv + BOM.xlsx + BOM.md
# ---------------------------------------------------------------------------


def _refdes_sort_key(ref: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Za-z]+)(\d+)(.*)$", ref)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    return (ref, 0, "")


def _line_sort_key(line: dict[str, Any]) -> tuple[str, int, str]:
    refs = sorted(line.get("refdes", []), key=_refdes_sort_key)
    first = refs[0] if refs else line.get("line_id", "")
    return _refdes_sort_key(first)


def build_bom_rows(
    bom_lock: dict[str, Any],
    bom_yaml_map: dict[str, dict[str, str]],
    live_supply: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build normalized procurement BOM rows (80 lines / 213 placements)."""
    live_by_mpn: dict[str, dict[str, Any]] = {}
    if isinstance(live_supply, dict):
        for item in live_supply.get("items", live_supply.get("lines", live_supply.get("skus", []))):
            if isinstance(item, dict):
                key = str(item.get("mpn") or item.get("sku") or item.get("line_id") or "")
                if key:
                    live_by_mpn[key] = item

    rows: list[dict[str, Any]] = []
    for line in sorted(bom_lock["lines"], key=_line_sort_key):
        line_id = line["line_id"]
        refs_sorted = sorted(line["refdes"], key=_refdes_sort_key)
        ym = bom_yaml_map.get(line_id, {})
        t5 = line.get("tier_allocations", {}).get("5") or {}
        t100 = line.get("tier_allocations", {}).get("100") or {}

        mfg = ym.get("manufacturer") or line.get("manufacturer_norm", "")
        mpn = line["mpn"]
        qty = int(line["qty_per_board"])
        up5 = t5.get("unit_price", "")
        up100 = t100.get("unit_price", "")
        am5 = line.get("tier_amortized_per_board", {}).get("5", "")
        am100 = line.get("tier_amortized_per_board", {}).get("100", "")
        co5 = line.get("tier_cash_outlay", {}).get("5", "")
        co100 = line.get("tier_cash_outlay", {}).get("100", "")

        prov5 = t5.get("provider", "")
        prov100 = t100.get("provider", "")
        provider = prov5 if (not prov100 or prov5 == prov100) else f"{prov5} (@5) / {prov100} (@100)"

        sku5 = t5.get("distributor_sku", "")
        sku100 = t100.get("distributor_sku", "")
        sku = sku5 if (not sku100 or sku5 == sku100) else f"{sku5} (@5) / {sku100} (@100)"

        stock = t5.get("stock_qty")
        pkg = t5.get("packaging_type", "")
        openness = line.get("openness_class", "unknown")
        risk_flags = list(line.get("risk_flags", []))
        unpriced = list(line.get("unpriced_tiers", []))
        notes = ym.get("notes", "")
        category = ym.get("category", "")
        group = ym.get("group", "")
        package_code = ym.get("package_code", "")

        live_rec = live_by_mpn.get(mpn) or live_by_mpn.get(sku5) or live_by_mpn.get(line_id)
        rows.append(
            {
                "line_id": line_id,
                "mpn": mpn,
                "manufacturer": mfg,
                "refdes_str": ",".join(refs_sorted),
                "qty": qty,
                "unit_price_5": up5,
                "unit_price_100": up100,
                "amort_5": am5,
                "amort_100": am100,
                "outlay_5": co5,
                "outlay_100": co100,
                "provider": provider,
                "sku": sku,
                "stock": stock,
                "packaging": pkg,
                "openness": openness,
                "risk_flags": risk_flags,
                "unpriced_tiers": unpriced,
                "notes": notes,
                "category": category,
                "group": group,
                "package_code": package_code,
                "pcba_tier": t5.get("pcba_tier", ""),
                "live_rec": live_rec,
            }
        )
    return rows


def write_bom_csv(rows: list[dict[str, Any]], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        "MPN",
        "Manufacturer",
        "RefDes",
        "Qty",
        "Unit Price @5 (USD)",
        "Unit Price @100 (USD)",
        "Amortized/bd @5 (USD)",
        "Amortized/bd @100 (USD)",
        "Cash Outlay @5 (USD)",
        "Cash Outlay @100 (USD)",
        "Provider",
        "SKU",
        "Stock",
        "Packaging",
        "Openness",
        "Risk Flags",
        "Unpriced Tiers",
        "Notes",
    ]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    for r in rows:
        writer.writerow(
            [
                r["mpn"],
                r["manufacturer"],
                r["refdes_str"],
                r["qty"],
                r["unit_price_5"],
                r["unit_price_100"],
                r["amort_5"],
                r["amort_100"],
                r["outlay_5"],
                r["outlay_100"],
                r["provider"],
                r["sku"],
                "" if r["stock"] is None else r["stock"],
                r["packaging"],
                r["openness"],
                "; ".join(r["risk_flags"]),
                ",".join(r["unpriced_tiers"]),
                r["notes"],
            ]
        )
    out_path.write_text(buf.getvalue(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Pure-stdlib OpenXML .xlsx generator
# ---------------------------------------------------------------------------


def _col_letter(col_idx_1based: int) -> str:
    res = []
    n = col_idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res.append(chr(ord("A") + rem))
    return "".join(reversed(res))


def _sanitize_xml_text(val: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", val)


class _XlsxBuilder:
    """Minimal, strict ECMA-376 OpenXML .xlsx writer using pure Python 3 stdlib."""

    # Style indices matching styles_xml() below:
    S_DEFAULT = 0
    S_HEADER = 1
    S_BOLD = 2
    S_INT = 3
    S_USD5 = 4
    S_USD2 = 5
    S_DEC3 = 6
    S_TOTAL_LABEL = 7
    S_TOTAL_INT = 8
    S_TOTAL_USD5 = 9
    S_WARN = 10
    S_WARN_INT = 11
    S_WRAP = 12
    S_TITLE = 13

    def __init__(self) -> None:
        self._sst: list[str] = []
        self._sst_map: dict[str, int] = {}
        self._sheets: list[tuple[str, str]] = []  # (name, xml_content)

    def _sidx(self, s: str) -> int:
        clean = _sanitize_xml_text(s)
        idx = self._sst_map.get(clean)
        if idx is None:
            idx = len(self._sst)
            self._sst.append(clean)
            self._sst_map[clean] = idx
        return idx

    def _cell_xml(
        self,
        row_idx: int,
        col_idx: int,
        val: Any,
        style: int = 0,
        formula: str | None = None,
    ) -> str:
        ref = f"{_col_letter(col_idx)}{row_idx}"
        s_attr = f' s="{style}"' if style else ""
        if formula is not None:
            f_esc = xml_escape(_sanitize_xml_text(formula))
            v_part = f"<v>{val}</v>" if val is not None and val != "" else ""
            return f'<c r="{ref}"{s_attr}><f>{f_esc}</f>{v_part}</c>'
        if val is None or val == "":
            return f'<c r="{ref}"{s_attr}/>'
        if isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
            return f'<c r="{ref}"{s_attr} t="n"><v>{val}</v></c>'
        si = self._sidx(str(val))
        return f'<c r="{ref}"{s_attr} t="s"><v>{si}</v></c>'

    def add_sheet(
        self,
        name: str,
        rows_data: list[list[tuple[Any, int, str | None]]],
        col_widths: list[float],
        freeze_row: int = 1,
        autofilter_ref: str | None = None,
    ) -> None:
        if len(name) > 31:
            raise ValueError(f"Excel worksheet name exceeds 31 chars: {name}")
        max_col = max((len(r) for r in rows_data), default=1)
        max_row = max(len(rows_data), 1)
        dim_ref = f"A1:{_col_letter(max_col)}{max_row}"

        parts: list[str] = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
            f'<dimension ref="{dim_ref}"/>',
            "<sheetViews>",
        ]
        tab_sel = ' tabSelected="1"' if len(self._sheets) == 0 else ""
        if freeze_row > 0:
            parts.append(
                f'<sheetView{tab_sel} workbookViewId="0">'
                f'<pane ySplit="{freeze_row}" topLeftCell="A{freeze_row + 1}" '
                f'activePane="bottomLeft" state="frozen"/>'
                "</sheetView>"
            )
        else:
            parts.append(f'<sheetView{tab_sel} workbookViewId="0"/>')
        parts.append("</sheetViews>")
        parts.append('<sheetFormatPr defaultRowHeight="15"/>')

        if col_widths:
            parts.append("<cols>")
            for idx, w in enumerate(col_widths, 1):
                parts.append(f'<col min="{idx}" max="{idx}" width="{w:.2f}" customWidth="1"/>')
            parts.append("</cols>")

        parts.append("<sheetData>")
        for r_idx, row in enumerate(rows_data, 1):
            cells = []
            for c_idx, (val, style, formula) in enumerate(row, 1):
                cells.append(self._cell_xml(r_idx, c_idx, val, style, formula))
            parts.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
        parts.append("</sheetData>")

        if autofilter_ref:
            parts.append(f'<autoFilter ref="{autofilter_ref}"/>')
        parts.append("</worksheet>")
        self._sheets.append((name, "".join(parts)))

    def _styles_xml(self) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="3">'
            '<numFmt numFmtId="164" formatCode="$#,##0.00000"/>'
            '<numFmt numFmtId="165" formatCode="$#,##0.00"/>'
            '<numFmt numFmtId="166" formatCode="0.000"/>'
            "</numFmts>"
            '<fonts count="4">'
            '<font><sz val="10"/><name val="Calibri"/></font>'
            '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
            '<font><b/><sz val="10"/><name val="Calibri"/></font>'
            '<font><b/><sz val="13"/><color rgb="FF0F172A"/><name val="Calibri"/></font>'
            "</fonts>"
            '<fills count="5">'
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FF1E293B"/><bgColor indexed="64"/></patternFill></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFE2E8F0"/><bgColor indexed="64"/></patternFill></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFFEF3C7"/><bgColor indexed="64"/></patternFill></fill>'
            "</fills>"
            '<borders count="2">'
            "<border><left/><right/><top/><bottom/><diagonal/></border>"
            '<border><left/><right/><top style="thin"><color rgb="FF475569"/></top>'
            '<bottom style="double"><color rgb="FF0F172A"/></bottom><diagonal/></border>'
            "</borders>"
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="14">'
            # 0: default
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            # 1: header
            '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1">'
            '<alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
            # 2: bold
            '<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
            # 3: integer
            '<xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            # 4: USD 5-dec
            '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            # 5: USD 2-dec
            '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            # 6: 3-dec mm/deg
            '<xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            # 7: total label
            '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>'
            # 8: total int
            '<xf numFmtId="3" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyNumberFormat="1"/>'
            # 9: total USD 5-dec
            '<xf numFmtId="164" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyNumberFormat="1"/>'
            # 10: warning text
            '<xf numFmtId="0" fontId="2" fillId="4" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
            # 11: warning int
            '<xf numFmtId="3" fontId="2" fillId="4" borderId="0" xfId="0" applyFont="1" applyFill="1" applyNumberFormat="1"/>'
            # 12: wrap text
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
            '<alignment vertical="top" wrapText="1"/></xf>'
            # 13: title
            '<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
            "</cellXfs>"
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            "</styleSheet>"
        )

    def _shared_strings_xml(self) -> str:
        items = "".join(f"<si><t>{xml_escape(s)}</t></si>" for s in self._sst)
        n = len(self._sst)
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{n}" uniqueCount="{n}">'
            f"{items}</sst>"
        )

    def write(self, out_path: Path) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        n_sheets = len(self._sheets)

        ct_overrides = [
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>',
        ]
        wb_sheets = []
        wb_rels = [
            '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
            '<Relationship Id="rIdStrings" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>',
        ]
        app_titles = []

        for idx, (sname, _) in enumerate(self._sheets, 1):
            ct_overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            wb_sheets.append(
                f'<sheet name="{xml_escape(sname)}" sheetId="{idx}" r:id="rIdSheet{idx}"/>'
            )
            wb_rels.append(
                f'<Relationship Id="rIdSheet{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )
            app_titles.append(f"<vt:lpstr>{xml_escape(sname)}</vt:lpstr>")

        content_types_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'{"".join(ct_overrides)}</Types>'
        )
        root_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
            "</Relationships>"
        )
        core_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            "<dc:title>openphone-v1-phase4a Rev A.2 Gate 1 Procurement &amp; Assembly BOM</dc:title>"
            "<dc:creator>cellphone-greenfield build_gate1_ee_pack.py</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{LOCKED_ISO_DATE}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{LOCKED_ISO_DATE}</dcterms:modified>'
            "</cp:coreProperties>"
        )
        app_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
            'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            "<Application>cellphone-greenfield pure-stdlib OpenXML generator</Application>"
            f'<HeadingPairs><vt:vector size="2" baseType="variant"><vt:variant><vt:lpstr>Worksheets</vt:lpstr></vt:variant>'
            f'<vt:variant><vt:i4>{n_sheets}</vt:i4></vt:variant></vt:vector></HeadingPairs>'
            f'<TitlesOfParts><vt:vector size="{n_sheets}" baseType="lpstr">{"".join(app_titles)}</vt:vector></TitlesOfParts>'
            "</Properties>"
        )
        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{''.join(wb_sheets)}</sheets>"
            "</workbook>"
        )
        wb_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(wb_rels)}</Relationships>"
        )

        files: list[tuple[str, str]] = [
            ("[Content_Types].xml", content_types_xml),
            ("_rels/.rels", root_rels_xml),
            ("docProps/core.xml", core_xml),
            ("docProps/app.xml", app_xml),
            ("xl/workbook.xml", workbook_xml),
            ("xl/_rels/workbook.xml.rels", wb_rels_xml),
            ("xl/styles.xml", self._styles_xml()),
            ("xl/sharedStrings.xml", self._shared_strings_xml()),
        ]
        for idx, (_, sxml) in enumerate(self._sheets, 1):
            files.append((f"xl/worksheets/sheet{idx}.xml", sxml))

        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, content in files:
                zi = zipfile.ZipInfo(filename=arcname, date_time=LOCKED_TIMESTAMP)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(zi, content.encode("utf-8"))


def write_bom_xlsx(
    rows: list[dict[str, Any]],
    bom_lock: dict[str, Any],
    cpl_rows: list[dict[str, Any]],
    placement_plan: dict[str, Any],
    pcb_data: dict[str, Any],
    live_supply: dict[str, Any] | None,
    solver_proofs: dict[str, Any] | None,
    out_path: Path,
) -> None:
    xb = _XlsxBuilder()
    S = _XlsxBuilder

    tot_amort_5 = Decimal(bom_lock["tier_totals_amortized"]["5"])
    tot_amort_100 = Decimal(bom_lock["tier_totals_amortized"]["100"])
    tot_outlay_5 = Decimal(bom_lock["tier_totals_outlay"]["5"])
    tot_outlay_100 = Decimal(bom_lock["tier_totals_outlay"]["100"])
    tot_placements = sum(r["qty"] for r in rows)

    live_ts = (
        live_supply.get("refreshed_at_utc")
        or live_supply.get("refreshed_at")
        or live_supply.get("timestamp")
        or "present"
        if isinstance(live_supply, dict)
        else ""
    )
    solver_ts = (
        solver_proofs.get("verified_at_utc")
        or solver_proofs.get("verified_at")
        or solver_proofs.get("timestamp")
        or "present"
        if isinstance(solver_proofs, dict)
        else ""
    )
    live_status_str = (
        f"Loaded ({live_ts}; DigiKey v4: {(live_supply.get('summary') or {}).get('western_digikey_in_stock_count', '?')}/"
        f"{(live_supply.get('summary') or {}).get('total_critical_skus', '?')} in stock; Mouser key rotation needed)"
        if isinstance(live_supply, dict)
        else PENDING_TRACK_A_MSG
    )
    if isinstance(solver_proofs, dict):
        expected_carrier = ("ElmerSolver", "dtc+qemu+renode", "ngspice")
        backends_dict = solver_proofs.get("backends") or {}
        carrier_pass = sorted(
            name for name, b in backends_dict.items()
            if isinstance(b, dict) and b.get("ok") is True and str(b.get("fixture", "")).startswith("designs/phase4a-carrier/")
        )
        ref_liveness = sorted(
            name for name, b in backends_dict.items()
            if isinstance(b, dict) and not str(b.get("fixture", "")).startswith("designs/phase4a-carrier/")
        )
        ref_note = f"; {', '.join(ref_liveness)} reference-sample liveness exit 3" if ref_liveness else ""
        solver_status_str = (
            f"Loaded ({solver_ts}; {len(carrier_pass)}/{len(expected_carrier)} carrier-fixture PASS "
            f"[{', '.join(carrier_pass)}]{ref_note})"
        )
    else:
        solver_status_str = PENDING_TRACK_A_MSG

    # Sheet 1: Summary
    bom_sheet_ref = "'Procurement BOM (80)'"
    last_bom_row = len(rows) + 1  # row 81
    summary_rows: list[list[tuple[Any, int, str | None]]] = [
        [("openphone-v1-phase4a Rev A.2 — Gate 1 Procurement & Assembly BOM Summary", S.S_TITLE, None)],
        [("Metric", S.S_HEADER, None), ("Value", S.S_HEADER, None), ("Notes / Provenance", S.S_HEADER, None)],
        [("Project / Revision", S.S_BOLD, None), ("openphone-v1-phase4a-carrier / rev-a.2", S.S_DEFAULT, None), ("8L 1+N+1 HDI (150 x 100 x 1.60 mm), ADR 0008", S.S_DEFAULT, None)],
        [("BOM Lock Schema / Profile", S.S_BOLD, None), (f"{bom_lock['schema_version']} / pcba={bom_lock['pcba_profile']}", S.S_DEFAULT, None), (f"bom_sha256={bom_lock['bom_sha256']}", S.S_DEFAULT, None)],
        [("Unique BOM Lines", S.S_BOLD, None), (len(rows), S.S_INT, f"COUNTA({bom_sheet_ref}!A2:A{last_bom_row})"), ("80/80 lines priced at qty=5 (0 unpriced)", S.S_DEFAULT, None)],
        [("Total Board Placements", S.S_BOLD, None), (tot_placements, S.S_INT, f"SUM({bom_sheet_ref}!D2:D{last_bom_row})"), ("213 BOM components + 4 M3 mounting holes (MH1-MH4)", S.S_DEFAULT, None)],
        [("Amortized BOM Cost / Board @ qty=5 (USD)", S.S_BOLD, None), (tot_amort_5, S.S_USD5, f"SUM({bom_sheet_ref}!G2:G{last_bom_row})"), ("Target $442.38/bd, Gate Cap $520.00/bd (PASS)", S.S_DEFAULT, None)],
        [("Cash Outlay (Pack-Min) @ qty=5 (USD)", S.S_BOLD, None), (tot_outlay_5, S.S_USD5, f"SUM({bom_sheet_ref}!I2:I{last_bom_row})"), ("$2,548.98 ($509.80/bd) MOQ-1 BULK/TRAY checkout", S.S_DEFAULT, None)],
        [("Amortized BOM Cost / Board @ qty=100 (USD, PARTIAL)", S.S_WARN, None), (tot_amort_100, S.S_USD5, f"SUM({bom_sheet_ref}!H2:H{last_bom_row})"), ("PARTIAL: U1 (RK3588S), U2 (MIKROE-6559), U21/U22 (H9HCNNNCPMMLXR-NEE) unpriced at qty=100", S.S_WARN, None)],
        [("Cash Outlay @ qty=100 (USD, PARTIAL)", S.S_WARN, None), (tot_outlay_100, S.S_USD5, f"SUM({bom_sheet_ref}!J2:J{last_bom_row})"), ("PARTIAL: excludes U1, U2, U21/U22 unpriced qty=100 tiers", S.S_WARN, None)],
        [("Live Supply Refresh Status (ADR 0008 #9)", S.S_BOLD, None), (live_status_str, S.S_DEFAULT, None), ("ee-pack/live-supply-refresh.json", S.S_DEFAULT, None)],
        [("Remote Solver Proofs Status", S.S_BOLD, None), (solver_status_str, S.S_DEFAULT, None), ("ee-pack/remote-solver-proofs.json", S.S_DEFAULT, None)],
    ]
    xb.add_sheet("Summary", summary_rows, [46.0, 36.0, 74.0], freeze_row=2, autofilter_ref=None)

    # Sheet 2: Procurement BOM (80)
    bom_headers = [
        "MPN",
        "Manufacturer",
        "RefDes",
        "Qty",
        "Unit Price @5",
        "Unit Price @100",
        "Amortized/bd @5",
        "Amortized/bd @100",
        "Cash Outlay @5",
        "Cash Outlay @100",
        "Provider",
        "SKU",
        "Stock",
        "Packaging",
        "Openness",
        "Risk Flags",
        "Unpriced Tiers",
        "Notes",
    ]
    bom_sheet_rows: list[list[tuple[Any, int, str | None]]] = [
        [(h, S.S_HEADER, None) for h in bom_headers]
    ]
    for r in rows:
        is_cliff = "STOCK_CLIFF" in r["risk_flags"] or bool(r["unpriced_tiers"])
        def _num(s: str) -> Decimal | str:
            return Decimal(s) if s != "" else ""

        bom_sheet_rows.append(
            [
                (r["mpn"], S.S_WARN if is_cliff else S.S_DEFAULT, None),
                (r["manufacturer"], S.S_DEFAULT, None),
                (r["refdes_str"], S.S_DEFAULT, None),
                (r["qty"], S.S_INT, None),
                (_num(r["unit_price_5"]), S.S_USD5, None),
                (_num(r["unit_price_100"]), S.S_USD5, None),
                (_num(r["amort_5"]), S.S_USD5, None),
                (_num(r["amort_100"]), S.S_USD5, None),
                (_num(r["outlay_5"]), S.S_USD5, None),
                (_num(r["outlay_100"]), S.S_USD5, None),
                (r["provider"], S.S_DEFAULT, None),
                (r["sku"], S.S_DEFAULT, None),
                (r["stock"] if r["stock"] is not None else "", S.S_WARN_INT if (r["stock"] is not None and r["stock"] < 500) else S.S_INT, None),
                (r["packaging"], S.S_DEFAULT, None),
                (r["openness"], S.S_DEFAULT, None),
                ("; ".join(r["risk_flags"]), S.S_DEFAULT, None),
                (",".join(r["unpriced_tiers"]), S.S_WARN if r["unpriced_tiers"] else S.S_DEFAULT, None),
                (r["notes"], S.S_WRAP, None),
            ]
        )
    # Totals row (row 82)
    bom_sheet_rows.append(
        [
            ("TOTAL (80 lines)", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            ("qty=100 PARTIAL (U1, U2, U21/U22 unpriced)", S.S_TOTAL_LABEL, None),
            (tot_placements, S.S_TOTAL_INT, f"SUM(D2:D{last_bom_row})"),
            ("", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            (tot_amort_5, S.S_TOTAL_USD5, f"SUM(G2:G{last_bom_row})"),
            (tot_amort_100, S.S_TOTAL_USD5, f"SUM(H2:H{last_bom_row})"),
            (tot_outlay_5, S.S_TOTAL_USD5, f"SUM(I2:I{last_bom_row})"),
            (tot_outlay_100, S.S_TOTAL_USD5, f"SUM(J2:J{last_bom_row})"),
            ("", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
            ("3 lines @100", S.S_TOTAL_LABEL, None),
            ("", S.S_TOTAL_LABEL, None),
        ]
    )
    xb.add_sheet(
        "Procurement BOM (80)",
        bom_sheet_rows,
        [24, 22, 22, 7, 15, 15, 16, 17, 16, 17, 14, 22, 11, 14, 12, 34, 14, 54],
        freeze_row=1,
        autofilter_ref=f"A1:R{last_bom_row}",
    )

    # Sheet 3: Placements CPL (213)
    pp_by_ref = {p["refdes"]: p for p in placement_plan["placements"]}
    fp_by_ref = pcb_data["footprints"]
    cpl_headers = [
        "RefDes",
        "MPN",
        "Value",
        "Manufacturer",
        "Package",
        "KiCad Footprint",
        "Mid X (mm)",
        "Mid Y (mm)",
        "Rotation (deg)",
        "Side",
        "Zone",
        "Notes",
    ]
    cpl_sheet_rows: list[list[tuple[Any, int, str | None]]] = [
        [(h, S.S_HEADER, None) for h in cpl_headers]
    ]
    for c in sorted(cpl_rows, key=lambda x: _refdes_sort_key(x["refdes"])):
        ref = c["refdes"]
        pp = pp_by_ref.get(ref, {})
        fp = fp_by_ref.get(ref, {})
        cpl_sheet_rows.append(
            [
                (ref, S.S_BOLD, None),
                (c["mpn"], S.S_DEFAULT, None),
                (fp.get("val", ""), S.S_DEFAULT, None),
                (pp.get("manufacturer", ""), S.S_DEFAULT, None),
                (pp.get("package_code", ""), S.S_DEFAULT, None),
                (pp.get("kicad_footprint", fp.get("fp", "")), S.S_DEFAULT, None),
                (float(c["mid_x_mm"]), S.S_DEC3, None),
                (float(c["mid_y_mm"]), S.S_DEC3, None),
                (float(c["rotation_deg"]), S.S_DEC3, None),
                (c["side"], S.S_DEFAULT, None),
                (pp.get("zone", ""), S.S_DEFAULT, None),
                (pp.get("notes", ""), S.S_WRAP, None),
            ]
        )
    xb.add_sheet(
        "Placements CPL (213)",
        cpl_sheet_rows,
        [10, 24, 16, 22, 20, 44, 12, 12, 14, 8, 18, 44],
        freeze_row=1,
        autofilter_ref=f"A1:L{len(cpl_rows) + 1}",
    )

    # Sheet 4: Stock Cliffs & Risks
    risk_headers = [
        "RefDes",
        "MPN",
        "Manufacturer",
        "Qty/bd",
        "Provider",
        "SKU",
        "Locked Stock",
        "Unpriced Tiers",
        "Risk Flags",
        "Live Refresh Status",
        "Live Stock",
        "Live Unit Price @5",
        "Mitigation / Action",
    ]
    risk_rows: list[list[tuple[Any, int, str | None]]] = [
        [(h, S.S_HEADER, None) for h in risk_headers]
    ]
    cliff_lines = [
        r
        for r in rows
        if ("STOCK_CLIFF" in r["risk_flags"])
        or bool(r["unpriced_tiers"])
        or (r["stock"] is not None and r["stock"] < 500)
    ]
    for r in cliff_lines:
        lr = r["live_rec"] or {}
        if isinstance(live_supply, dict):
            dk = lr.get("digikey_live") if isinstance(lr.get("digikey_live"), dict) else {}
            l_status = str(lr.get("status", "queried"))
            l_stock = dk.get("physical_stock_qty", lr.get("stock_qty", lr.get("stock", "")))
            raw_price = dk.get("unit_price_qty5_usd", lr.get("unit_price_5", lr.get("unit_price", "")))
            try:
                l_price: Any = Decimal(str(raw_price)) if raw_price not in ("", None) else ""
            except Exception:
                l_price = str(raw_price)
        else:
            l_status = PENDING_TRACK_A_MSG
            l_stock = ""
            l_price = ""
        action = (
            str(lr.get("po_action"))
            if isinstance(live_supply, dict) and lr.get("po_action")
            else (
                "FU-009: RK3588S2 permanently blocked (AN37/AN38 VSS vs MIPI_CSI0); verify live LCSC/Mouser stock pre-PO"
                if r["mpn"] == "RK3588S"
                else "Verify live distributor stock & single-unit pricing before Gate 1 PO release (ADR 0008 #9)"
            )
        )
        risk_rows.append(
            [
                (r["refdes_str"], S.S_WARN, None),
                (r["mpn"], S.S_WARN, None),
                (r["manufacturer"], S.S_DEFAULT, None),
                (r["qty"], S.S_INT, None),
                (r["provider"], S.S_DEFAULT, None),
                (r["sku"], S.S_DEFAULT, None),
                (r["stock"] if r["stock"] is not None else "", S.S_WARN_INT, None),
                (",".join(r["unpriced_tiers"]), S.S_WARN if r["unpriced_tiers"] else S.S_DEFAULT, None),
                ("; ".join(r["risk_flags"]), S.S_DEFAULT, None),
                (l_status, S.S_DEFAULT, None),
                (l_stock, S.S_INT if isinstance(l_stock, int) else S.S_DEFAULT, None),
                (l_price, S.S_USD5 if isinstance(l_price, (int, float, Decimal)) else S.S_DEFAULT, None),
                (action, S.S_WRAP, None),
            ]
        )

    # Risk flag aggregate summary below the cliff lines
    rf_counter = Counter(flag for r in rows for flag in r["risk_flags"])
    risk_rows.append([( "", S.S_DEFAULT, None)])
    risk_rows.append([("Aggregate BOM Risk Summary (across all 80 lines)", S.S_TITLE, None)])
    risk_rows.append([("Risk Flag", S.S_HEADER, None), ("Affected Lines", S.S_HEADER, None), ("Explanation / Gate Disposition", S.S_HEADER, None)])
    risk_explanations = {
        "STOCK_CLIFF": "3 critical active lines (U1 RK3588S, U2 MIKROE-6559, U21/U22 LPDDR4X) with <50 pcs mirror stock and unpriced qty=100 tiers; gated by ADR 0008 #9.",
        "SINGLE_SOURCE": "72 lines carry a single locked distributor SKU (28 active/critical reported as L2 SINGLE_SOURCE_CRITICAL by dfm-compliance-mcp).",
        "UNKNOWN_OPENNESS": "78 passive/commodity/support lines not assigned an O0-O4 silicon tier (active SoC/EC/RoT/radios governed by O0-O2 policy in ADR 0006-0008).",
        "STALE_COMMERCIAL_DATA": "All 80 lines locked from 2026-10-15 offline commercial mirror; refreshed at Gate 1 #9 prior to PO.",
        "MISSING_ECAD": "Offline catalog mirror lacks embedded ECAD metadata; real KiCad 9 footprints verified in designs/phase4a-carrier/kicad/footprint-provenance.json (42 official + 5 custom).",
        "LONG_LEAD_TIME": "4 lines flagged for extended factory lead time; verify distributor stock before PO.",
        "MOQ_PENALTY": "2 lines carry reel/tray MOQ pack-min outlay above qty=5 need ($12,050.68 pack-min vs $2,548.98 MOQ-1 BULK/TRAY).",
    }
    for flag, cnt in sorted(rf_counter.items(), key=lambda kv: (-kv[1], kv[0])):
        risk_rows.append([(flag, S.S_BOLD, None), (cnt, S.S_INT, None), (risk_explanations.get(flag, ""), S.S_WRAP, None)])

    xb.add_sheet(
        "Stock Cliffs & Risks",
        risk_rows,
        [14, 24, 20, 9, 14, 22, 13, 15, 36, 36, 12, 16, 56],
        freeze_row=1,
        autofilter_ref=f"A1:M{len(cliff_lines) + 1}",
    )

    xb.write(out_path)


def write_bom_md(
    rows: list[dict[str, Any]],
    bom_lock: dict[str, Any],
    live_supply: dict[str, Any] | None,
    out_path: Path,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tot_amort_5 = Decimal(bom_lock["tier_totals_amortized"]["5"])
    tot_amort_100 = Decimal(bom_lock["tier_totals_amortized"]["100"])
    tot_outlay_5 = Decimal(bom_lock["tier_totals_outlay"]["5"])
    tot_outlay_100 = Decimal(bom_lock["tier_totals_outlay"]["100"])
    tot_placements = sum(r["qty"] for r in rows)

    top15 = sorted(rows, key=lambda r: Decimal(r["amort_5"] or "0"), reverse=True)[:15]
    cliffs = [
        r
        for r in rows
        if ("STOCK_CLIFF" in r["risk_flags"])
        or bool(r["unpriced_tiers"])
        or (r["stock"] is not None and r["stock"] < 500)
    ]
    rf_counter = Counter(flag for r in rows for flag in r["risk_flags"])

    if isinstance(live_supply, dict):
        live_ts = (
            live_supply.get("refreshed_at_utc")
            or live_supply.get("refreshed_at")
            or live_supply.get("timestamp")
            or "present"
        )
        lsum = live_supply.get("summary") or {}
        dk_ok = lsum.get("western_digikey_in_stock_count", "?")
        tot_skus = lsum.get("total_critical_skus", "?")
        lcsc_only = lsum.get("lcsc_only_verify_at_po_checkout_count", "?")
        live_note = (
            f"Loaded from [`../live-supply-refresh.json`](../live-supply-refresh.json) (`{live_ts}`): "
            f"`{dk_ok}/{tot_skus}` critical SKUs live in stock on DigiKey v4; `{lcsc_only}/{tot_skus}` China/LCSC-only "
            f"(`LCSC_ONLY_VERIFY_AT_PO_CHECKOUT`); Mouser API key rejected (`dev-pass` rotation required before dual-Western PO quoting)."
        )
    else:
        live_note = PENDING_TRACK_A_MSG

    lines: list[str] = [
        "# Phase 4a Carrier Rev A.2 — Procurement & Assembly BOM Summary",
        "",
        f"- **Project / Revision:** `{bom_lock['project_name']}` (`{bom_lock['revision']}`)",
        f"- **Lockfile Schema / PCBA Profile:** `{bom_lock['schema_version']}` (`pcba={bom_lock['pcba_profile']}`, `bom_sha256={bom_lock['bom_sha256']}`)",
        f"- **Line / Placement Count:** **`{len(rows)}` unique BOM lines / `{tot_placements}` placements** (+ `4` plated M3 mounting holes `MH1`–`MH4`)",
        f"- **Live Supply Refresh (`ADR 0008 §3 #9`):** {live_note}",
        "- **Companion Files:** [`BOM.csv`](BOM.csv), [`BOM.xlsx`](BOM.xlsx) (4 worksheets with live `SUM` formulas), [`ibom.html`](ibom.html) (offline interactive placement viewer)",
        "",
        "## 1. Exact Locked Cost Summary",
        "",
        "| Build Tier | Amortized / Board (USD) | Pack-Min Cash Outlay (USD) | Coverage Status | Notes |",
        "| :--- | :---: | :---: | :---: | :--- |",
        f"| **`qty = 5` (Bring-Up Lot)** | **`${tot_amort_5:.5f}`** (`${tot_amort_5:.2f}`) | **`${tot_outlay_5:,.5f}`** (`$2,548.98` MOQ-1 `BULK`/`TRAY`) | **80 / 80 Complete** | Target `$442.38/bd`, Gate Cap `$520.00/bd` (PASS) |",
        f"| **`qty = 100` (Reference)** | **`${tot_amort_100:.5f}`** *(partial)* | **`${tot_outlay_100:,.5f}`** *(partial)* | **77 / 80 Partial** | Unpriced tiers at `qty=100`: `U1` (`RK3588S`), `U2` (`MIKROE-6559`), `U21`/`U22` (`H9HCNNNCPMMLXR-NEE`) |",
        "",
        "## 2. Top-15 Cost Drivers (`@qty=5` Amortized / Board)",
        "",
        "| Rank | RefDes | MPN | Manufacturer | Qty | Unit @5 (USD) | Amortized/bd @5 (USD) | Share @5 | Provider / SKU |",
        "| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]

    for idx, r in enumerate(top15, 1):
        am5 = Decimal(r["amort_5"])
        share = (am5 / tot_amort_5) * Decimal(100)
        lines.append(
            f"| {idx} | `{r['refdes_str']}` | `{r['mpn']}` | {r['manufacturer']} | {r['qty']} | "
            f"`${Decimal(r['unit_price_5']):.5f}` | **`${am5:.5f}`** | {share:.1f}% | `{r['provider']}` / `{r['sku']}` |"
        )

    top15_sum = sum(Decimal(r["amort_5"]) for r in top15)
    top15_pct = (top15_sum / tot_amort_5) * Decimal(100)
    lines.extend(
        [
            "",
            f"*Top-15 lines account for **`${top15_sum:.5f}` ({top15_pct:.1f}%)** of the `${tot_amort_5:.5f}` `@qty=5` board BOM.*",
            "",
            "## 3. Stock Cliffs, Unpriced Tiers & Low-Stock Watchlist (`< 500` pcs)",
            "",
            "| RefDes | MPN | Manufacturer | Qty/bd | Provider / SKU | Mirror Stock | Unpriced Tiers | Risk Flags | Gate 1 Action |",
            "| :--- | :--- | :--- | :---: | :--- | :---: | :---: | :--- | :--- |",
        ]
    )

    for r in cliffs:
        action = (
            "`FU-009`: `RK3588S2` permanently blocked; confirm live stock pre-PO"
            if r["mpn"] == "RK3588S"
            else "Refresh live distributor stock & quote before PO (`ADR 0008 #9`)"
        )
        lines.append(
            f"| `{r['refdes_str']}` | `{r['mpn']}` | {r['manufacturer']} | {r['qty']} | "
            f"`{r['provider']}` / `{r['sku']}` | `{r['stock']}` | `{','.join(r['unpriced_tiers']) or 'none'}` | "
            f"`{', '.join(r['risk_flags'])}` | {action} |"
        )

    lines.extend(
        [
            "",
            "## 4. Sourcing Risk Distribution (All 80 Lines)",
            "",
            "| Risk Flag | Affected Lines | Engineering Disposition |",
            "| :--- | :---: | :--- |",
            f"| `STOCK_CLIFF` | `{rf_counter.get('STOCK_CLIFF', 0)}` | Gated by `ADR 0008 §3 #9` live distributor refresh (`U1`, `U2`, `U21`/`U22`) |",
            f"| `SINGLE_SOURCE` | `{rf_counter.get('SINGLE_SOURCE', 0)}` | `28` active/critical single-source lines tracked as L2 `SINGLE_SOURCE_CRITICAL` in `dfm-release.json` |",
            f"| `UNKNOWN_OPENNESS` | `{rf_counter.get('UNKNOWN_OPENNESS', 0)}` | Passive/support components; core silicon/radios governed by `O0`–`O2` policy (`ADR 0006`–`0008`) |",
            f"| `LONG_LEAD_TIME` | `{rf_counter.get('LONG_LEAD_TIME', 0)}` | Confirm in-stock distributor lots prior to PO |",
            f"| `MOQ_PENALTY` | `{rf_counter.get('MOQ_PENALTY', 0)}` | Confirm MOQ-1 `BULK`/`TRAY` checkout on `U3` (`STM32U575RIT6`) & `U4` (`EG25GGB-MINIPCIE`) |",
            f"| `STALE_COMMERCIAL_DATA` | `{rf_counter.get('STALE_COMMERCIAL_DATA', 0)}` | Offline mirror dated `2026-10-15`; refreshed at Gate 1 `#9` |",
            f"| `MISSING_ECAD` | `{rf_counter.get('MISSING_ECAD', 0)}` | Catalog-mirror flag only; all `47` footprints (`42` official KiCad 9 + `5` custom) verified in `kicad/footprint-provenance.json` |",
            "",
        ]
    )

    out_path.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# Step 3: 100% Offline Interactive HTML+SVG BOM & PCB Placement Viewer
# ---------------------------------------------------------------------------


def write_ibom_html(
    rows: list[dict[str, Any]],
    cpl_rows: list[dict[str, Any]],
    placement_plan: dict[str, Any],
    pcb_data: dict[str, Any],
    bom_lock: dict[str, Any],
    out_path: Path,
) -> None:
    """Generate 100% offline, self-contained interactive HTML+SVG BOM & Placement Viewer."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pp_by_ref = {p["refdes"]: p for p in placement_plan["placements"]}
    bom_by_ref: dict[str, dict[str, Any]] = {}
    for r in rows:
        for ref in r["refdes_str"].split(","):
            bom_by_ref[ref.strip()] = r

    # Build compact inline payload
    components_payload: list[dict[str, Any]] = []
    for c in sorted(cpl_rows, key=lambda x: _refdes_sort_key(x["refdes"])):
        ref = c["refdes"]
        fp = pcb_data["footprints"].get(ref, {})
        pp = pp_by_ref.get(ref, {})
        br = bom_by_ref.get(ref, {})
        components_payload.append(
            {
                "ref": ref,
                "mpn": c["mpn"],
                "val": fp.get("val", ""),
                "mfg": br.get("manufacturer", pp.get("manufacturer", "")),
                "pkg": pp.get("package_code", ""),
                "fp": pp.get("kicad_footprint", fp.get("fp", "")),
                "side": "B" if c["side"] == "bottom" else "F",
                "sx": fp.get("sx", round(float(c["mid_x_mm"]) + pcb_data["board_w"] / 2.0, 3)),
                "sy": fp.get("sy", round(pcb_data["board_h"] / 2.0 - float(c["mid_y_mm"]), 3)),
                "x": round(float(c["mid_x_mm"]), 3),
                "y": round(float(c["mid_y_mm"]), 3),
                "rot": round(float(c["rotation_deg"]), 2),
                "zone": pp.get("zone", ""),
                "sku": br.get("sku", ""),
                "up5": br.get("unit_price_5", ""),
                "bbox": fp.get("bbox", [-0.6, -0.6, 0.6, 0.6]),
                "pads": fp.get("pads", []),
                "nets": fp.get("nets", []),
            }
        )

    holes_payload = [
        {
            "ref": mh["ref"],
            "sx": mh["sx"],
            "sy": mh["sy"],
            "x": mh["x"],
            "y": mh["y"],
            "d": 3.2,
            "kd": 6.0,
        }
        for mh in pcb_data["mounting_holes"]
    ]

    payload = {
        "meta": {
            "project": bom_lock["project_name"],
            "revision": bom_lock["revision"],
            "board_w": pcb_data["board_w"],
            "board_h": pcb_data["board_h"],
            "bom_lines": len(rows),
            "placements": len(components_payload),
            "total_amort_5": bom_lock["tier_totals_amortized"]["5"],
            "total_amort_100": bom_lock["tier_totals_amortized"]["100"],
        },
        "nets": pcb_data["nets"],
        "holes": holes_payload,
        "components": components_payload,
    }
    payload_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>openphone-v1-phase4a Rev A.2 — Offline Interactive BOM &amp; PCB Viewer</title>
<style>
:root {{
  --bg: #f8fafc;
  --panel: #ffffff;
  --border: #cbd5e1;
  --text: #0f172a;
  --muted: #475569;
  --accent: #0284c7;
  --accent-soft: #e0f2fe;
  --hi: #f59e0b;
  --pcb-bg: #0f3d2e;
  --pcb-edge: #facc15;
  --pad-f: #d97706;
  --pad-b: #38bdf8;
  --crtyd-f: #94a3b8;
  --crtyd-b: #7dd3fc;
  --placed: #16a34a;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}}
body.dark {{
  --bg: #0b1120;
  --panel: #111827;
  --border: #334155;
  --text: #f1f5f9;
  --muted: #94a3b8;
  --accent: #38bdf8;
  --accent-soft: #1e293b;
  --pcb-bg: #07231a;
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0; padding: 0; height: 100%; overflow: hidden;
  font-family: var(--sans); font-size: 13px; color: var(--text); background: var(--bg);
}}
.app {{ display: flex; flex-direction: column; height: 100vh; }}
header {{
  display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
  padding: 8px 14px; background: var(--panel); border-bottom: 1px solid var(--border);
}}
header h1 {{ margin: 0; font-size: 14px; font-weight: 700; letter-spacing: -0.01em; }}
.badge {{
  font-family: var(--mono); font-size: 11px; padding: 2px 7px; border-radius: 4px;
  background: var(--accent-soft); color: var(--accent); border: 1px solid var(--border);
}}
.controls {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-left: auto; }}
input[type="search"] {{
  padding: 5px 8px; width: 220px; border: 1px solid var(--border); border-radius: 5px;
  background: var(--bg); color: var(--text); font-size: 12px;
}}
button {{
  padding: 5px 9px; border: 1px solid var(--border); border-radius: 5px; cursor: pointer;
  background: var(--panel); color: var(--text); font-size: 12px; font-weight: 500;
}}
button:hover {{ border-color: var(--accent); }}
button.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
.main {{ display: flex; flex: 1; min-height: 0; }}
.left {{
  width: 44%; min-width: 340px; max-width: 680px; display: flex; flex-direction: column;
  border-right: 1px solid var(--border); background: var(--panel);
}}
.stats {{
  display: flex; justify-content: space-between; align-items: center;
  padding: 6px 10px; border-bottom: 1px solid var(--border); font-size: 11.5px; color: var(--muted);
}}
.table-wrap {{ flex: 1; overflow: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
thead th {{
  position: sticky; top: 0; background: var(--panel); border-bottom: 2px solid var(--border);
  text-align: left; padding: 6px 7px; font-size: 11px; color: var(--muted); z-index: 2;
}}
tbody td {{ padding: 5px 7px; border-bottom: 1px solid var(--border); vertical-align: top; }}
tbody tr {{ cursor: pointer; }}
tbody tr:hover {{ background: var(--accent-soft); }}
tbody tr.selected {{ background: #fef3c7; color: #0f172a; }}
body.dark tbody tr.selected {{ background: #78350f; color: #fef3c7; }}
tbody tr.placed-row {{ opacity: 0.62; }}
.mono {{ font-family: var(--mono); font-size: 11.5px; }}
.right {{ flex: 1; display: flex; flex-direction: column; min-width: 0; position: relative; }}
.canvas-wrap {{
  flex: 1; position: relative; overflow: hidden; background: #0f172a; cursor: grab;
}}
.canvas-wrap.dragging {{ cursor: grabbing; }}
svg#pcb {{ width: 100%; height: 100%; display: block; }}
.fp-group {{ cursor: pointer; }}
.fp-box {{ fill: rgba(148, 163, 184, 0.14); stroke: var(--crtyd-f); stroke-width: 0.14; }}
.fp-group.side-B .fp-box {{ stroke: var(--crtyd-b); }}
.fp-group.placed .fp-box {{ fill: rgba(22, 163, 74, 0.30); stroke: #4ade80; stroke-width: 0.22; }}
.fp-group.selected .fp-box {{ fill: rgba(245, 158, 11, 0.42); stroke: #facc15; stroke-width: 0.42; }}
.fp-group.dimmed {{ opacity: 0.16; }}
.fp-pad {{ fill: var(--pad-f); opacity: 0.85; }}
.fp-group.side-B .fp-pad {{ fill: var(--pad-b); }}
.fp-group.selected .fp-pad {{ fill: #fde047; opacity: 1; }}
.fp-label {{
  fill: #f8fafc; font-family: var(--mono); font-weight: 700; text-anchor: middle;
  dominant-baseline: central; pointer-events: none; user-select: none;
}}
.inspector {{
  padding: 8px 12px; border-top: 1px solid var(--border); background: var(--panel);
  font-size: 12px; display: flex; flex-wrap: wrap; gap: 14px; align-items: center;
}}
.inspector .kv {{ display: flex; gap: 5px; }}
.inspector .k {{ color: var(--muted); }}
.inspector .v {{ font-family: var(--mono); font-weight: 600; }}
</style>
</head>
<body>
<div class="app">
  <header>
    <h1>openphone-v1-phase4a Rev A.2 — Interactive BOM &amp; PCB Viewer</h1>
    <span class="badge">8L 1+N+1 HDI · 150×100 mm</span>
    <span class="badge" id="hdrCounts">80 lines · 213 placements</span>
    <div class="controls">
      <input type="search" id="searchBox" placeholder="Search RefDes, MPN, Value, Net..." aria-label="Search BOM">
      <button id="btnLayerBoth" class="active" title="Show Top and Bottom">Both</button>
      <button id="btnLayerF" title="Show Top (F.Cu) only">Top</button>
      <button id="btnLayerB" title="Show Bottom (B.Cu) only">Bottom</button>
      <button id="btnGroup" class="active" title="Toggle BOM grouping">Grouped</button>
      <button id="btnReset" title="Reset zoom & pan">Reset View</button>
      <button id="btnTheme" title="Toggle Light/Dark theme">Theme</button>
    </div>
  </header>
  <div class="main">
    <section class="left">
      <div class="stats">
        <span id="filterStat">Showing 213 placements</span>
        <span id="placedStat">Placed: 0 / 213</span>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th style="width:28px;">✓</th>
              <th>RefDes</th>
              <th>MPN / Value</th>
              <th style="width:36px;">Qty</th>
              <th style="width:42px;">Side</th>
              <th>Zone / Pkg</th>
            </tr>
          </thead>
          <tbody id="bomBody"></tbody>
        </table>
      </div>
    </section>
    <section class="right">
      <div class="canvas-wrap" id="canvasWrap">
        <svg id="pcb" viewBox="-8 -8 166 116">
          <g id="viewport">
            <rect id="boardRect" x="0" y="0" width="150" height="100" fill="#0f3d2e" stroke="#facc15" stroke-width="0.45" rx="0.5"/>
            <g id="gridLayer" opacity="0.18"></g>
            <g id="holesLayer"></g>
            <g id="fpLayer"></g>
          </g>
        </svg>
      </div>
      <div class="inspector" id="inspector">
        <span class="k">Click a BOM row or PCB footprint to cross-highlight · Wheel to zoom · Drag to pan · 100% Offline</span>
      </div>
    </section>
  </div>
</div>
<script>
(function() {{
  "use strict";
  const DATA = {payload_json};
  const STORAGE_KEY = "openphone_v1_phase4a_ibom_placed_v1";

  let layerMode = "Both";
  let grouped = true;
  let query = "";
  let selectedRefs = new Set();
  let placedSet = new Set();

  try {{
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {{
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) parsed.forEach(r => placedSet.add(r));
    }}
  }} catch (_e) {{}}

  function savePlaced() {{
    try {{
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(placedSet)));
    }} catch (_e) {{}}
  }}

  const compByRef = new Map();
  DATA.components.forEach(c => compByRef.set(c.ref, c));

  // Precompute searchable string per component (includes net names)
  DATA.components.forEach(c => {{
    const netNames = c.nets.map(i => DATA.nets[i] || "").join(" ");
    c._netStr = netNames;
    c._search = (c.ref + " " + c.mpn + " " + c.val + " " + c.mfg + " " + c.pkg + " " + c.zone + " " + netNames).toLowerCase();
  }});

  const SVG_NS = document.getElementById("pcb").namespaceURI;
  function el(tag, attrs) {{
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  }}

  // Render 10mm reference grid
  const gridLayer = document.getElementById("gridLayer");
  for (let x = 10; x < DATA.meta.board_w; x += 10) {{
    gridLayer.appendChild(el("line", {{ x1: x, y1: 0, x2: x, y2: DATA.meta.board_h, stroke: "#94a3b8", "stroke-width": 0.12 }}));
  }}
  for (let y = 10; y < DATA.meta.board_h; y += 10) {{
    gridLayer.appendChild(el("line", {{ x1: 0, y1: y, x2: DATA.meta.board_w, y2: y, stroke: "#94a3b8", "stroke-width": 0.12 }}));
  }}

  // Render M3 mounting holes
  const holesLayer = document.getElementById("holesLayer");
  DATA.holes.forEach(h => {{
    const g = el("g", {{ transform: "translate(" + h.sx + "," + h.sy + ")" }});
    g.appendChild(el("circle", {{ cx: 0, cy: 0, r: h.kd / 2, fill: "none", stroke: "#eab308", "stroke-width": 0.25, "stroke-dasharray": "0.6 0.4" }}));
    g.appendChild(el("circle", {{ cx: 0, cy: 0, r: h.d / 2, fill: "#0f172a", stroke: "#f8fafc", "stroke-width": 0.25 }}));
    holesLayer.appendChild(g);
  }});

  // Render footprints
  const fpLayer = document.getElementById("fpLayer");
  const fpNodes = new Map();
  DATA.components.forEach(c => {{
    const g = el("g", {{
      class: "fp-group side-" + c.side,
      "data-ref": c.ref,
      transform: "translate(" + c.sx + "," + c.sy + ") rotate(" + (-c.rot) + ")"
    }});
    const [bx0, by0, bx1, by1] = c.bbox;
    const bw = Math.max(0.6, bx1 - bx0);
    const bh = Math.max(0.6, by1 - by0);
    g.appendChild(el("rect", {{ class: "fp-box", x: bx0, y: by0, width: bw, height: bh, rx: 0.12 }}));

    // Render pads (downsample visual clutter only if massive BGA? No: 1253 tiny circles render cleanly in SVG)
    c.pads.forEach(p => {{
      const [px, py, pw, ph, sc] = p;
      if (sc === "c" || sc === "t") {{
        g.appendChild(el("circle", {{ class: "fp-pad", cx: px, cy: py, r: Math.max(0.08, Math.min(pw, ph) / 2) }}));
      }} else {{
        g.appendChild(el("rect", {{ class: "fp-pad", x: px - pw / 2, y: py - ph / 2, width: pw, height: ph, rx: sc === "o" ? Math.min(pw, ph) / 2 : 0.04 }}));
      }}
    }});

    const fontSize = Math.max(0.55, Math.min(2.2, Math.min(bw, bh) * 0.34));
    const lbl = el("text", {{ class: "fp-label", x: (bx0 + bx1) / 2, y: (by0 + by1) / 2, "font-size": fontSize.toFixed(2) }});
    lbl.textContent = c.ref;
    g.appendChild(lbl);

    g.addEventListener("click", ev => {{
      ev.stopPropagation();
      selectRefs([c.ref], true);
    }});
    fpLayer.appendChild(g);
    fpNodes.set(c.ref, g);
  }});

  function matches(c) {{
    if (layerMode === "Top" && c.side !== "F") return false;
    if (layerMode === "Bottom" && c.side !== "B") return false;
    if (query && !c._search.includes(query)) return false;
    return true;
  }}

  function buildRows() {{
    const visible = DATA.components.filter(matches);
    if (!grouped) {{
      return visible.map(c => ({{
        key: c.ref,
        refs: [c.ref],
        mpn: c.mpn,
        val: c.val,
        side: c.side,
        zone: c.zone,
        pkg: c.pkg
      }}));
    }}
    const groups = new Map();
    visible.forEach(c => {{
      const k = c.mpn + "|" + c.val + "|" + c.side;
      if (!groups.has(k)) {{
        groups.set(k, {{ key: k, refs: [], mpn: c.mpn, val: c.val, side: c.side, zone: c.zone, pkg: c.pkg }});
      }}
      groups.get(k).refs.push(c.ref);
    }});
    return Array.from(groups.values());
  }}

  function updateInspector() {{
    const box = document.getElementById("inspector");
    if (selectedRefs.size === 0) {{
      box.innerHTML = '<span class="k">Click a BOM row or PCB footprint to cross-highlight · Wheel to zoom · Drag to pan · 100% Offline</span>';
      return;
    }}
    const first = compByRef.get(Array.from(selectedRefs)[0]);
    if (!first) return;
    const refsTxt = Array.from(selectedRefs).join(", ");
    const netNames = first.nets.slice(0, 12).map(i => DATA.nets[i]).filter(Boolean);
    const netMore = first.nets.length > 12 ? " (+" + (first.nets.length - 12) + " more)" : "";
    const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    box.innerHTML =
      '<div class="kv"><span class="k">Ref:</span><span class="v">' + esc(refsTxt) + '</span></div>' +
      '<div class="kv"><span class="k">MPN:</span><span class="v">' + esc(first.mpn) + '</span></div>' +
      '<div class="kv"><span class="k">Val:</span><span class="v">' + esc(first.val || "-") + '</span></div>' +
      '<div class="kv"><span class="k">Pos (Z-up mm):</span><span class="v">(' + first.x + ', ' + first.y + ') rot ' + first.rot + '°</span></div>' +
      '<div class="kv"><span class="k">Footprint:</span><span class="v">' + esc(first.fp) + '</span></div>' +
      '<div class="kv"><span class="k">Nets:</span><span class="v">' + esc(netNames.join(", ") + netMore || "-") + '</span></div>';
  }}

  function syncSvgClasses() {{
    const visibleSet = new Set(DATA.components.filter(matches).map(c => c.ref));
    DATA.components.forEach(c => {{
      const g = fpNodes.get(c.ref);
      if (!g) return;
      g.classList.toggle("selected", selectedRefs.has(c.ref));
      g.classList.toggle("placed", placedSet.has(c.ref));
      g.classList.toggle("dimmed", !visibleSet.has(c.ref));
    }});
  }}

  function renderTable() {{
    const tbody = document.getElementById("bomBody");
    const rows = buildRows();
    const visibleCount = DATA.components.filter(matches).length;
    document.getElementById("filterStat").textContent =
      "Showing " + visibleCount + " / " + DATA.components.length + " placements (" + rows.length + " rows)";
    document.getElementById("placedStat").textContent =
      "Placed: " + placedSet.size + " / " + DATA.components.length;

    tbody.innerHTML = "";
    rows.forEach(row => {{
      const tr = document.createElement("tr");
      const allPlaced = row.refs.every(r => placedSet.has(r));
      const anySelected = row.refs.some(r => selectedRefs.has(r));
      if (allPlaced) tr.classList.add("placed-row");
      if (anySelected) tr.classList.add("selected");

      const tdChk = document.createElement("td");
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = allPlaced;
      chk.addEventListener("click", ev => {{
        ev.stopPropagation();
        if (chk.checked) row.refs.forEach(r => placedSet.add(r));
        else row.refs.forEach(r => placedSet.delete(r));
        savePlaced();
        renderTable();
        syncSvgClasses();
      }});
      tdChk.appendChild(chk);

      const tdRef = document.createElement("td");
      tdRef.className = "mono";
      tdRef.textContent = row.refs.join(", ");

      const tdMpn = document.createElement("td");
      tdMpn.innerHTML = '<div class="mono">' + row.mpn.replace(/</g, "&lt;") + '</div>' +
        (row.val ? '<div style="font-size:11px;color:var(--muted);">' + row.val.replace(/</g, "&lt;") + '</div>' : '');

      const tdQty = document.createElement("td");
      tdQty.className = "mono";
      tdQty.textContent = String(row.refs.length);

      const tdSide = document.createElement("td");
      tdSide.className = "mono";
      tdSide.textContent = row.side === "F" ? "Top" : "Bot";

      const tdZone = document.createElement("td");
      tdZone.textContent = (row.zone || "") + (row.pkg ? " · " + row.pkg : "");

      tr.append(tdChk, tdRef, tdMpn, tdQty, tdSide, tdZone);
      tr.addEventListener("click", () => selectRefs(row.refs, false));
      tbody.appendChild(tr);
    }});
  }}

  function selectRefs(refs, scrollRow) {{
    selectedRefs = new Set(refs);
    renderTable();
    syncSvgClasses();
    updateInspector();
    if (scrollRow) {{
      const sel = document.querySelector("#bomBody tr.selected");
      if (sel) sel.scrollIntoView({{ block: "nearest" }});
    }}
  }}

  // Zoom & Pan
  const svg = document.getElementById("pcb");
  const wrap = document.getElementById("canvasWrap");
  let vb = {{ x: -8, y: -8, w: DATA.meta.board_w + 16, h: DATA.meta.board_h + 16 }};
  const defaultVb = Object.assign({{}}, vb);
  function applyVb() {{
    svg.setAttribute("viewBox", vb.x + " " + vb.y + " " + vb.w + " " + vb.h);
  }}
  applyVb();

  wrap.addEventListener("wheel", ev => {{
    ev.preventDefault();
    const rect = svg.getBoundingClientRect();
    const mx = (ev.clientX - rect.left) / rect.width;
    const my = (ev.clientY - rect.top) / rect.height;
    const factor = ev.deltaY < 0 ? 0.85 : 1.18;
    const nw = Math.max(12, Math.min(400, vb.w * factor));
    const nh = nw * (vb.h / vb.w);
    vb.x += (vb.w - nw) * mx;
    vb.y += (vb.h - nh) * my;
    vb.w = nw;
    vb.h = nh;
    applyVb();
  }}, {{ passive: false }});

  let drag = null;
  wrap.addEventListener("mousedown", ev => {{
    if (ev.button !== 0) return;
    drag = {{ x: ev.clientX, y: ev.clientY, vx: vb.x, vy: vb.y }};
    wrap.classList.add("dragging");
  }});
  window.addEventListener("mousemove", ev => {{
    if (!drag) return;
    const rect = svg.getBoundingClientRect();
    vb.x = drag.vx - ((ev.clientX - drag.x) / rect.width) * vb.w;
    vb.y = drag.vy - ((ev.clientY - drag.y) / rect.height) * vb.h;
    applyVb();
  }});
  window.addEventListener("mouseup", () => {{
    drag = null;
    wrap.classList.remove("dragging");
  }});
  svg.addEventListener("click", () => selectRefs([], false));

  // Controls
  document.getElementById("searchBox").addEventListener("input", ev => {{
    query = ev.target.value.trim().toLowerCase();
    renderTable();
    syncSvgClasses();
  }});
  function setLayer(mode) {{
    layerMode = mode;
    document.getElementById("btnLayerBoth").classList.toggle("active", mode === "Both");
    document.getElementById("btnLayerF").classList.toggle("active", mode === "Top");
    document.getElementById("btnLayerB").classList.toggle("active", mode === "Bottom");
    renderTable();
    syncSvgClasses();
  }}
  document.getElementById("btnLayerBoth").addEventListener("click", () => setLayer("Both"));
  document.getElementById("btnLayerF").addEventListener("click", () => setLayer("Top"));
  document.getElementById("btnLayerB").addEventListener("click", () => setLayer("Bottom"));
  document.getElementById("btnGroup").addEventListener("click", ev => {{
    grouped = !grouped;
    ev.target.classList.toggle("active", grouped);
    ev.target.textContent = grouped ? "Grouped" : "Flat (213)";
    renderTable();
  }});
  document.getElementById("btnReset").addEventListener("click", () => {{
    vb = Object.assign({{}}, defaultVb);
    applyVb();
  }});
  document.getElementById("btnTheme").addEventListener("click", () => {{
    document.body.classList.toggle("dark");
  }});

  renderTable();
  syncSvgClasses();
}})();
</script>
</body>
</html>
"""
    # Strict self-check: zero external http/https URLs anywhere in ibom.html
    if re.search(r"https?://", html_doc, re.IGNORECASE):
        raise AssertionError("ibom.html must contain ZERO external http:// or https:// URLs")
    out_path.write_text(html_doc, encoding="utf-8")


# ---------------------------------------------------------------------------
# Step 4: BRINGUP.md & EE-SIGNOFF-CHECKLIST.md
# ---------------------------------------------------------------------------


def write_bringup_md(
    netlist_spec: dict[str, Any],
    elec_intent: dict[str, Any],
    placement_plan: dict[str, Any],
    dc_ir: dict[str, Any],
    bom_yaml_map: dict[str, dict[str, str]],
    out_path: Path,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pp_by_ref = {p["refdes"]: p for p in placement_plan["placements"]}

    # Extract TP1..TP16 directly from netlist-spec.json + placement-plan.json
    tp_comps = sorted(
        [c for c in netlist_spec["components"] if c["refdes"].startswith("TP")],
        key=lambda c: int(c["refdes"][2:]),
    )

    # Extract INA232 (U27, U28, U30, U31) details directly from netlist-spec.json + bom.yaml
    ina_refs = ("U27", "U28", "U30", "U31")
    ina_rows = []
    dc_by_ina = {p["ina"]: p for p in dc_ir["paths"]}
    kp_by_ina = {k["ina"]: k for k in dc_ir["kelvin_pairs"]}
    for ref in ina_refs:
        comp = next(c for c in netlist_spec["components"] if c["refdes"] == ref)
        pins = {p["name"]: p["net"] for p in comp["pins"]}
        a0_net = pins.get("A0", "")
        addr = bom_yaml_map.get(ref, {}).get("i2c_address", "")
        dcp = dc_by_ina[ref]
        kp = kp_by_ina[ref]
        ina_rows.append((ref, dcp["shunt"], dcp["rail"], a0_net, addr, dcp, kp))

    lines: list[str] = [
        "# Phase 4a Carrier Rev A.2 — Hardware Bring-Up & Bench Qualification Runbook",
        "",
        "- **Board:** `openphone-v1-phase4a-carrier` Rev `rev-a.2` (`150 × 100 × 1.60 mm`, `8L 1+N+1` HDI, [ADR 0008](../../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md))",
        "- **Precondition:** Do **not** energize or order PCBA until **Gate 1 Pre-Fab (`ADR 0008 §3 #1–#5, #9`)** is signed off in [`EE-SIGNOFF-CHECKLIST.md`](EE-SIGNOFF-CHECKLIST.md).",
        "- **Scope:** Bench pre-power safety checks, `TP1`–`TP16` probe map, 18-rail sequencing, `INA232` telemetry + `U30` `100 ns` hold-time verification, `SW1`–`SW5` kill-switch / `U42` 32 kHz gate / `<= 50 µA` leakage checks, `STM32U575` EC + `TROPIC01` SPI smoke test, `RK3588S` LPDDR4X / U-Boot bring-up, Phase 5 bench qualification (`#6`–`#8`), and explicit 4-blob disclosure.",
        "",
        "## 1. Pre-Power Resistance / Continuity Checks & Bench Current Limits",
        "",
        "Before applying power to a newly assembled Rev A.2 board:",
        "",
        "1. **Visual & X-Ray Inspection:** Verify `U1` (`RK3588S` `FCCSP-1253L` `0.40 mm` VIPPO), `U21`/`U22` (`H9HCNNNCPMMLXR-NEE`), `U23` (`FEMDNN064G-C9A61`), `U5` (`RK806S-5`), `U6` (`BQ25890RTWR`), and `D1`–`D4` (`TPD4E05U06DQAR`) orientation and solder-ball uniformity. Confirm **`U1` marking is `RK3588S` (NEVER `RK3588S2`, `FU-009`)**.",
        "2. **Kill-Switch Initial State:** Set all five physical slide switches **`SW1`–`SW5` to `KILLED` (`GND`)** before first power-on.",
        "3. **Unpowered Rail-to-GND Resistance Check (DMM clipped to `TP16` `GND`):**",
        "   - Verify **no dead shorts** (`R_to_GND > 10 Ω` on core buck rails `TP5` `VDD_CPU_BIG_0V85` / `TP6` `VDD_LOGIC_0V75`; `R_to_GND > 100 Ω` on `TP1` `VSYS_NVDC`, `TP2` `VBAT_PACK`, `TP3` `1V8_AON`, `TP4` `VDD_3V3_IO`, `TP7`–`TP12`).",
        "   - Verify continuity across `RS1`–`RS4` (`2 mΩ ±1%`) and non-short across `J1` `VBUS` to `GND`.",
        "4. **Staged Bench Power Current Limits:**",
        "   - **Stage 0 (EC + PMIC dry bring-up, `SW1`–`SW5` = `KILLED`):** Apply `3.80 V` to `J12` (`VBAT_PACK`, `B3P-VH(LF)(SN)`) with bench current limit **`I_lim = 250 mA`**. Verify `VSYS_NVDC` (`TP1`), `1V8_AON` (`TP3`), and `VDD_3V3_IO` (`TP4`) come up cleanly without hitting current limit.",
        "   - **Stage 1 (AP + LPDDR4X bring-up):** Raise `J12` bench limit to **`1.50 A`** (then **`3.00 A`** once U-Boot is running). For USB-C (`J1`) charger testing via `U6` (`BQ25890RTWR`) + `U7` (`FUSB302BMPX`), start with **`5.0 V / 500 mA`** before enabling USB-PD contracts.",
        "   - **Stage 2 (Peripheral / Radio enablement):** Raise `J12` limit to **`3.50 A`** (`>= 4.0 A` peak transient capability) before toggling `SW1` (`EG25-G` `1.2 A` LTE TX burst) or `SW2` (`LBEE5HY1MW-230` `550 mA` TX burst).",
        "",
        "## 2. Bench Test Point Map (`TP1`–`TP16`)",
        "",
        "Extracted verbatim from `rev-a-release/netlist-spec.json` and `rev-a-release/placement-plan.json` (`right_handed_z_up_pcb_top_center`, origin at PCB center):",
        "",
        "| Test Point | Net Name | X (mm) | Y (mm) | Side | Purpose / Notes |",
        "| :---: | :--- | :---: | :---: | :---: | :--- |",
    ]

    for tp in tp_comps:
        ref = tp["refdes"]
        net = tp["pins"][0]["net"]
        pp = pp_by_ref.get(ref, {})
        note = (
            "VDD_CAM_1V8 bench probe (probe J4.15 for VDD_CAM_2V8, J4.16/TP11 for VDD_CAM_1V8, J4.17 for VDD_CAM_1V2)"
            if ref == "TP11"
            else pp.get("notes", "")
        )
        lines.append(
            f"| **`{ref}`** | `{net}` | `{pp.get('x_mm', '')}` | `{pp.get('y_mm', '')}` | `{pp.get('layer', 'top')}` | {note} |"
        )

    lines.extend(
        [
            "",
            "## 3. 18-Rail Power-Up Sequence & `C_VIO` Discharge Verification",
            "",
            "### 3.1 Power Rail Inventory (`18` Rails)",
            "",
            "| Rail ID | Source | `V_nom` | Tol | `I_rated` | Steady / Burst | Max IR | `f_sw` | Sinks |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ]
    )

    for r in elec_intent["power_rails"]:
        fsw = f"{r['switching_freq_mhz']} MHz" if r.get("switching_freq_mhz") else "LDO / Switch"
        sinks = ", ".join(s.split(".")[-1] for s in r.get("sinks", []))
        lines.append(
            f"| `{r['rail_id']}` | `{r['source_ref'].split('.')[-1]}` | `{r['v_nom_v']} V` | `±{r['v_tol_pct']}%` | "
            f"`{int(r['i_rated_ma'])} mA` | `{int(r['load_ma_steady'])} / {int(r['load_ma_burst'])} mA` | "
            f"`<= {r['max_ir_drop_pct']}%` | `{fsw}` | `{sinks}` |"
        )

    lines.extend(
        [
            "",
            "### 3.2 Power-Up Sequencing Edges (`17` Edges)",
            "",
            "| Step | Upstream Rail | Downstream Rail | Mechanism | Nominal Delay |",
            "| :---: | :--- | :--- | :---: | :---: |",
        ]
    )
    for idx, edge in enumerate(elec_intent["sequencing_edges"], 1):
        lines.append(
            f"| {idx} | `{edge['from_rail']}` | `{edge['to_rail']}` | `{edge['mechanism']}` | `{edge['delay_ms']} ms` |"
        )

    lines.extend(
        [
            "",
            "### 3.3 `VDD_WIFI_VIO_1V8` Active Discharge Check (`C_VIO = 2.50 µF`, `<= 1.02 ms`)",
            "",
            "- **Hardware configuration (Rev A.2 `R2-2`):** `C7 = 2.2 µF ±10%` `0603` (`CL10A225KO8NNNC`, `C23630`, separated from `C70 = 4.7 µF` on `VIN_LDO`) plus `3× 0.1 µF` local bypass (`C48`, `U33`–`U35` decouplers) yields **`C_VIO = 2.50 µF` nominal** (`3.00 µF` worst-case `+20%` `<< 4.7 µF` Murata 1MW limit).",
            "- **Oscilloscope check:** Trigger falling edge on `SW2` (`KILL_SW_WIFI` HIGH → LOW) while probing `TP9` (`VDD_WIFI_VIO_1V8`) and `TP8` (`VDD_WIFI_VBAT_3V7`). Confirm `U13` (`TPS22918DBVR`, `60 Ω` integrated quick output discharge) pulls `VDD_WIFI_VIO_1V8` to **`<= 50 mV` within `0.645 ms` nominal (`<= 1.02 ms` max)**, strictly before `VDD_WIFI_VBAT_3V7` decays below `3.20 V`.",
            "",
            "## 4. `RS1`–`RS4` / `INA232` Telemetry Bus Map & `U30` `100 ns` Hold-Time Verification",
            "",
            "All four `INA232BIDDFR` monitors (`VS = 1V8_AON`, `1.8 V` native I²C, `RLM12FTCMR002` `2 mΩ ±1% 1 W` Kelvin shunts, `0.3125 mA/LSB` @ `ADCRANGE=1` `±10.24 A FS`) share `ec_i2c1` (`EC_I2C1_SCL` probed at `TP15`, `EC_I2C1_SDA`) alongside `U6` (`BQ25890RTWR` @ **`0x6a`**). Other I²C buses: `ec_i2c3` (`U7` `FUSB302BMPX` @ **`0x22`**), `ap_i2c3` (`U8` `ES8316` @ **`0x11`**, `CE` pin 31 strapped HIGH).",
            "",
            "| Monitor IC | Shunt | Monitored Rail | `A0` Strap Net | 7-Bit I²C Addr | Bus | `R_pcb` (2D-FD) | Total Drop @ `I_max` | Kelvin `F.Cu` ΔL |",
            "| :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
        ]
    )

    for ref, shunt, rail, a0_net, addr, dcp, kp in ina_rows:
        lines.append(
            f"| **`{ref}`** | `{shunt}` (`2 mΩ`) | `{rail}` (`{dcp['v_nom_v']} V` / `{dcp['i_max_a']} A`) | `{a0_net}` | **`{addr}`** | `ec_i2c1` | "
            f"`{dcp['r_pcb_total_mohm']} mΩ` | `{dcp['v_drop_mv']} mV` (`{dcp['v_drop_pct']}%`) | `{kp['length_delta_mm']} mm` (`0.15 mm` `F.Cu`) |"
        )

    lines.extend(
        [
            "",
            "- **Mandatory `U30` (`0x4a`, `A0 = SDA`) `>= 100 ns` Hold-Time Verification:** Because `U30.7 (A0)` is tied to `EC_I2C1_SDA` (`0x4a`), the TI `INA232` datasheet mandates a **`>= 100 ns` address-MSB hold time (`t_HD;DAT`)** after the falling edge of `SCL` during address decode. Capture `TP15` (`EC_I2C1_SCL`) + `EC_I2C1_SDA` on a `>= 200 MHz` oscilloscope during Zephyr `ec_i2c1` boot scan (`400 kHz` Fast-Mode or `100 kHz` Standard-Mode) and confirm **`t_HD;DAT >= 100 ns`** and deterministic ACK at `0x48`, `0x49`, **`0x4a`**, `0x4b`, and `0x6a`.",
            "",
            "## 5. `SW1`–`SW5` Physical Kill-Switch Truth Table, `U42` 32 kHz Gate & `<= 50 µA` Leakage Protocol",
            "",
            "Derived directly from `rev-a-release/netlist-spec.json[\"kill_switch_truth_tables\"]`:",
            "",
            "| Switch | Domain | Control Net | Cut Rails | Rail & Signal Actors | `ON` State | `KILLED` State |",
            "| :---: | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )

    for sw_key in ("SW1_cellular", "SW2_wifi_bt", "SW3_microphone", "SW4_camera", "SW5_gnss"):
        sw = netlist_spec["kill_switch_truth_tables"][sw_key]
        ref = sw["switch_ref"]
        dom = sw["domain"]
        ctrl = sw["control_net"]
        cuts = ", ".join(f"`{r}`" for r in sw["cut_rails"])
        if "actors" in sw:
            clean_actors = [
                a.replace(
                    "-> R10(10k)/C5(1nF) -> U13.ON & U37./MR",
                    "-> U37./MR (U37.3 direct on U36_RESET_N) and separately -> R10(10k)/C5(1nF) -> U13.ON (U13.3 delayed U13_ON_RC)",
                )
                for a in sw["actors"][:4]
            ]
            actors = "; ".join(clean_actors) + f" (+{len(sw['actors']) - 4} stages incl. `U42` 32 kHz gate)"
        else:
            ra = sw.get("rail_actor") or ", ".join(sw.get("rail_actors", []))
            sa = sw.get("signal_actor") or ", ".join(sw.get("signal_actors", []))
            extra = sw.get("inverter") or sw.get("level_shift_inverter") or ""
            actors = f"Rail: {ra}; Signal: {sa}" + (f"; Inv: {extra}" if extra else "")
        on_s = "; ".join(f"`{k}`={v}" for k, v in sw["states"]["ON"].items())
        off_s = "; ".join(f"`{k}`={v}" for k, v in sw["states"]["KILLED"].items())
        lines.append(f"| **`{ref}`** | `{dom}` | `{ctrl}` | {cuts} | {actors} | {on_s} | {off_s} |")

    lines.extend(
        [
            "",
            "### 5.1 `U42` (`SN74LVC1G08DBVR`) 32 kHz Sleep-Clock Gate Verification",
            "",
            "- `U42` (`VCC = 1V8_AON`, `Ioff`-rated) gates `A = EC_LSCO_32K` (`U3.16 PA2`) with `B = WIFI_UART_OE` (`U38B.2Y`) to drive `Y = WIFI_LPO_32K` → `U25.30 (LPO_IN)`.",
            "- **Verification:** With `SW2 = ON`, verify clean `32.768 kHz` `1.8 V` square wave on `U25.30`. Toggle `SW2 = KILLED`: confirm `WIFI_UART_OE` drops to `0 V` and `U25.30` drops immediately to **`<= 20 mV` DC (zero `32.768 kHz` clock bleed / back-powering)**.",
            "",
            "### 5.2 `<= 50 µA` Off-State Leakage Bench Protocol",
            "",
            "1. Power the board in Stage 1 with AP (`U1`) and EC (`U3`) actively driving all peripheral interfaces (holding `AP_WL_REG_ON` / `AP_BT_REG_ON` HIGH, `EC_LSCO_32K` toggling, `AP_I2C`/UART/SDIO/CSI lines idle-HIGH).",
            "2. Flip each switch `SW1`–`SW5` individually to **`KILLED`** and measure:",
            "   - Switched rail residual voltage at `TP7` (`VCC_3V3_BB`), `TP8` (`VDD_WIFI_VBAT_3V7`), `TP9` (`VDD_WIFI_VIO_1V8`), `TP10` (`VDD_GNSS_3V3`), **`TP11` (`VDD_CAM_1V8` only)**, **`J4.15` (`VDD_CAM_2V8`)**, **`J4.16` (`VDD_CAM_1V8`, also on `TP11`)**, **`J4.17` (`VDD_CAM_1V2`)**, and `TP12` (`VDD_MIC_1V8`) — all must settle to **`<= 50 mV`** (confirming zero parasitic diode back-powering through `U10`, `U12`/`U19`, `U32`, `U33`/`U34`/`U35`, `U39`, `U40`, or `U42`).",
            "   - Series micro-ammeter / differential shunt drop across each cut domain: **total aggregate off-state leakage `<= 50 µA`** across all 5 killed domains.",
            "3. Confirm EC readback GPIOs (`EC_KILL_SW_*`, including `U39B`-shifted `1.8 V` `EC_KILL_SW_MIC_N`) accurately report `KILLED` while read-only telemetry stays isolated from actuation.",
            "",
            "## 6. `STM32U575` EC (`U3`) + `MIKROE-6559` TROPIC01 (`U2`) Bring-Up & Programming Constraints",
            "",
            "> **BLOCKED ON REV A.2 NETLIST — PROGRAMMING & CONSOLE HEADERS ABSENT:** Rev A.2 `netlist-spec.json` wires **no `U3` SWD (`PA13`/`PA14`) header and no EC debug UART header**. Before running executable bench flashing steps below, either (a) pre-program `U3` (`STM32U575RIT6`) off-board via socket/pogo fixture prior to reflow, or (b) add a `1.8 V` 10-pin SWD + EC UART header in Rev B (`EE-SIGNOFF-CHECKLIST.md` Section 3).",
            "",
            "1. **EC Firmware Load (Blocked on Rev A.2 — requires pre-programming or Rev B SWD header):** Once `U3` holds bring-up firmware (via pre-programmed IC, bare-pad fixture, or Rev B `1.8 V` SWD header with `VREF = TP3 1V8_AON`), verify `ec_i2c1` (`0x48`, `0x49`, `0x4a`, `0x4b`, `0x6a`) and `ec_i2c3` (`0x22`) probe cleanly with zero NACKs.",
            "2. **Break-Before-Make RoT SPI Arbitration:** Hold `AP_NPOR` (`TP13`) LOW via `U18` (`SN74LVC1G08DBVR`), disable `U20` (`TXU0304PWR` AP↔RoT translator), and enable `U11` (`TXU0304PWR` EC↔RoT `1.8 V ↔ 3.3 V` translator).",
            "3. **TROPIC01 Smoke Transaction:** Execute `TROPIC01` (`U2` `MIKROE-6559`) `GET_INFO` / `CHIP_ID` command over SPI (`<= 1 MHz` initial clock); verify clean `3.3 V` clock edges on `TP14` (`ROT_SPI_SCK_3V3`) and valid `TROPIC01` response frame before handing off bus ownership to `U1`.",
            "",
            "## 7. `RK3588S` (`U1`) LPDDR4X (`U21`/`U22`, `8 GB = 2× 4 GB`) & Boot Bring-Up Constraints",
            "",
            "> **BLOCKED ON REV A.2 NETLIST — `J1` USB2 OTG MASKROM & `UART2` CONSOLE ABSENT:** In Rev A.2 `netlist-spec.json`, `J1` (`1054500101` USB-C) wires `VBUS_USB_C`, `USB_CC1`/`USB_CC2`, and SuperSpeed TX/RX pairs only — **`U1` USB2 OTG MaskROM balls `AY10`/`AY11` and the AP `UART2` debug console are NOT wired**. (The wired `U1` USB2 host pair routes exclusively to `U4` `EG25-G` via `U10`.) Executable MaskROM / serial-console recovery requires either a **Rev B hardware revision** routing `AY10`/`AY11` → `J1` plus `UART2` header, or **off-board pre-programming** of `U24` (SPI NOR) and `U23` (eMMC) prior to reflow.",
            "",
            "1. **PMIC SPI Initialization:** Verify `U5` (`RK806S-5`) 4-wire SPI defaults (`0xE8[2]=1`, `0xE9[5]=1`) and confirm `VDD_LOGIC_0V75` (`TP6`), `VDD_CPU_BIG_0V85` (`TP5`), `1V8_AON` (`TP3`), `VDD_DDR_VDD2_1V1`, and `VDD_DDR_VDDQ_0V6` (`R38`–`R41` `240 Ω ±1%` `ZQ0`/`ZQ1` to `VDD_DDR_VDDQ_0V6`) settle within `±3%` before `AP_NPOR` (`TP13`) releases HIGH.",
            "2. **MaskROM Recovery & Serial Console (Blocked on Rev A.2 — requires Rev B `AY10`/`AY11` + `UART2` routing):** Do **not** expect `2207:350b` MaskROM enumeration over `J1` on Rev A.2 silicon without Rev B USB2 OTG wiring.",
            "3. **Pre-Programmed SPI NOR & eMMC Boot Path:** For Rev A.2 without Rev B debug headers, pre-program `U24` (`W25Q256JWEIQ` SPI NOR) with `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` + mainline TF-A/U-Boot and `U23` (`FEMDNN064G-C9A61` 64 GB eMMC) with Linux kernel/rootfs off-board prior to assembly; verify dual-channel (`CH0` `U21` + `CH1` `U22`, `2× 32 Gbit / 4 GB = 8 GB total` carrier RAM) training passes once console access is provided, plus `ap_i2c3` probe of `U8` (`ES8316` @ `0x11`).",
            "",
            "## 8. Phase 5 Bench Qualification Procedures (`ADR 0008 §3 #6–#8`)",
            "",
            "These three tests execute **after** Rev A.2 PCBA arrival and gate Phase 5 bring-up sign-off (they do **not** block Gate 1 copper fabrication):",
            "",
            "- **`#6` — `U29` (`TPS63802DLAR`) Low-Battery Burst Transient Qualification (`3.40 V` UVLO):** Set `J12` bench supply to `3.40 V` (simulating cellular-shed UVLO with `VSYS_NVDC ~3.23–3.29 V`). Inject `550 mA` Wi-Fi TX bursts on `U25` (`LBEE5HY1MW-230`). Probe `TP8` (`VDD_WIFI_VBAT_3V7`, nominal `3.702 V ±2.2%`, `R1 = 301 kΩ` / `R2 = 47 kΩ`, `C2`/`C3 = 2× 22 µF`): confirm droop stays **`>= 3.20 V`** (Murata Table 5 min), zero inductor saturation on `L2` (`0.47 µH`) and `L3` (`2.2 µH` CBUCK on `U25.SR_VLX` → `VIN_LDO` + `C70` `4.7 µF`), and monotonic `>= 40 µs` `VBAT` ramp.",
            "- **`#7` — `U36./MR` / `U29.PG` `56 ms` Residual-`VBAT` Corner & Kill-Switch Leakage Sign-Off:** With AP holding `WL_REG_ON` HIGH, cycle `SW2` OFF for **`56 ms`** (inside the `19.4 ms–1.71 s` residual-`VBAT` decay window) and back ON. Confirm open-drain `U29.PG` clamps `U36./MR <= 0.40 V`, `VDD_WIFI_VIO_1V8` (`TP9`, `C_VIO = 2.50 µF`) discharges to `<= 50 mV` in **`<= 1.02 ms`**, `U38` (`SN74AUP2G14DCKR`) retains `>= +70 mV` LOW / `+290 mV` HIGH Schmitt margins, and total `SW1`–`SW5` off-state leakage is **`<= 50 µA`**.",
            "- **`#8` — `EG25-G` (`U4`) LTE `1,200 mA` Burst & `U9` Loop Stability Qualification:** Connect `J9` (SMA `50 Ω`) through an RF attenuator/circulator configured for `3:1` VSWR across LTE bands B1–B28 at elevated ambient temperature (`55 °C`). Log worst-case TX burst current via `RS2` (`2 mΩ`) + `U28` (`INA232BIDDFR` @ `0x49`). Probe `TP7` (`VCC_3V3_BB`, `U9` `TPS62A06DRLR`, `R50 = 45.3 kΩ` / `R51 = 10.0 kΩ` → `3.318 V`, `L1 = 0.22 µH`) to confirm clean soft-start inrush (zero `HICCUP` trip) and stable phase margin driving `C8`–`C10` (`3× 47 µF`) + `C11` (`470 µF`).",
            "",
            "## 9. Explicit Binary Firmware Blob Disclosure (`4` Blobs, `sec-arch-mcp` Clean)",
            "",
            "All four non-source firmware blobs required on the Phase 4a v1 reference baseline are explicitly disclosed and policy-authorized (`0` L1 `sec-arch-mcp` errors; `3` `B2` L2 disclosures surfaced honestly):",
            "",
            "| # | Binary Artifact | Component | Severity | Role & Hardware Isolation Boundary | Authorization |",
            "| :---: | :--- | :---: | :---: | :--- | :---: |",
            "| 1 | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` | `U1` (`RK3588S`) | `B1` | Early DRAM TPL training blob (executes prior to OS; redistributable Rockchip binary) | [ADR 0007](../../../../docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) |",
            "| 2 | `mali_csffw.bin` | `U1` (`RK3588S`) | `B2` | Mali-G610 CSF GPU microcontroller firmware (`linux-firmware`, mainline Panthor driver) | [ADR 0007](../../../../docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) |",
            "| 3 | `eg25g_mdm9207_modem_fw` | `U4` (`EG25-G`) | `B2` | Quectel LTE baseband firmware; isolated on zero-DMA USB2 (`U10`) behind physical kill switch `SW1` (`O2`) | [ADR 0006](../../../../docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) |",
            "| 4 | `brcmfmac43455-sdio.bin` *(+ `.clm_blob`, NVRAM `.txt`, BT `.hcd`)* | `U25` (`LBEE5HY1MW-230`) | `B2` | CYW43455 Wi-Fi/BT firmware (`linux-firmware WHENCE[89]`); isolated on zero-DMA SDIO 3.0 + HCI UART + `U42`-gated 32 kHz behind physical kill switch `SW2` (`O2`) | [ADR 0008](../../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) |",
            "",
        ]
    )

    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_ee_signoff_checklist_md(
    netlist_spec: dict[str, Any],
    ballmap: dict[str, Any],
    dc_ir: dict[str, Any],
    bom_yaml_map: dict[str, dict[str, str]],
    stackup_layers: list[dict[str, str]],
    live_supply: dict[str, Any] | None,
    solver_proofs: dict[str, Any] | None,
    out_path: Path,
) -> tuple[int, int]:
    """Generate EE-SIGNOFF-CHECKLIST.md and return (u1_prelim_count, u1_wired_total)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    bm_by_id = {b["ball_id"]: b for b in ballmap["balls"]}
    u1 = next(c for c in netlist_spec["components"] if c["refdes"] == "U1")
    u1_pins = u1["pins"]
    status_counts = Counter(p["pin_status"] for p in u1_pins)
    prelim_pins = [p for p in u1_pins if p["pin_status"] == "PRELIMINARY_PINOUT_PENDING_FULL_BSDL"]

    # Verify FU-009 guard directly from live data
    u1_by_pin = {p["pin_id"]: p for p in u1_pins}
    an37 = u1_by_pin.get("AN37", {})
    an38 = u1_by_pin.get("AN38", {})
    assert an37.get("net") == "GND" and bm_by_id["AN37"]["classification"] == "ground", "FU-009 AN37 check failed"
    assert an38.get("net") == "GND" and bm_by_id["AN38"]["classification"] == "ground", "FU-009 AN38 check failed"

    def _ball_sort_key(pin: dict[str, Any]) -> tuple[int, str, int]:
        bid = pin["pin_id"]
        m = re.match(r"^([A-Z]+)(\d+)$", bid)
        if m:
            return (len(m.group(1)), m.group(1), int(m.group(2)))
        return (99, bid, 0)

    prelim_sorted = sorted(prelim_pins, key=_ball_sort_key)
    all_u1_sorted = sorted(u1_pins, key=_ball_sort_key)

    # Item #9 status dynamically reflects Track A live-supply-refresh.json if present
    if isinstance(live_supply, dict):
        ts = live_supply.get("refreshed_at_utc") or live_supply.get("refreshed_at") or live_supply.get("timestamp") or "present"
        lsum = live_supply.get("summary") or {}
        dk_ok = lsum.get("western_digikey_in_stock_count", "?")
        tot_skus = lsum.get("total_critical_skus", "?")
        lcsc_only = lsum.get("lcsc_only_verify_at_po_checkout_count", "?")
        item9_status = f"[ ] OPEN — LIVE REFRESH LOADED (`{ts}`: `{dk_ok}/{tot_skus}` DigiKey live, `{lcsc_only}` LCSC-only), AWAITING FINAL PRE-PO SIGN-OFF"
        track_a_supply_line = (
            f"Loaded ([`live-supply-refresh.json`](live-supply-refresh.json) / [`live-supply-refresh.md`](live-supply-refresh.md), "
            f"`{ts}`: `{dk_ok}/{tot_skus}` DigiKey v4 live in stock, `{lcsc_only}` LCSC-only checkout verify; Mouser API key rejected — rotate before dual-Western PO quoting)"
        )
    else:
        item9_status = "[ ] OPEN — PENDING TRACK A LIVE SUPPLY REFRESH"
        track_a_supply_line = PENDING_TRACK_A_MSG

    if isinstance(solver_proofs, dict):
        sts = solver_proofs.get("verified_at_utc") or solver_proofs.get("verified_at") or solver_proofs.get("timestamp") or "present"
        backends_dict = solver_proofs.get("backends") or {}
        expected_carrier = ("ElmerSolver", "dtc+qemu+renode", "ngspice")
        carrier_pass = sorted(
            name for name, b in backends_dict.items()
            if isinstance(b, dict) and b.get("ok") is True and str(b.get("fixture", "")).startswith("designs/phase4a-carrier/")
        )
        ref_liveness = sorted(
            name for name, b in backends_dict.items()
            if isinstance(b, dict) and not str(b.get("fixture", "")).startswith("designs/phase4a-carrier/")
        )
        track_a_solver_line = (
            f"Loaded ([`remote-solver-proofs.json`](remote-solver-proofs.json), `{sts}`: "
            f"`{len(carrier_pass)}/{len(expected_carrier)}` carrier-fixture backends PASS [`{', '.join(carrier_pass)}`]; "
            f"`{', '.join(ref_liveness)}` liveness on reference sample [expected exit `3`, not a carrier RF proof])"
        )
    else:
        track_a_solver_line = PENDING_TRACK_A_MSG

    cls_counts = ballmap["classification_counts"]
    kp_by_ina = {k["ina"]: k for k in dc_ir["kelvin_pairs"]}
    conv_by_shunt = {c["shunt"]: c for c in dc_ir["mesh_validation"]["mesh_convergence"]}

    lines: list[str] = [
        "# Phase 4 Exit / Gate 1 — Blind Human EE Pre-Fab Sign-Off Checklist",
        "",
        "- **Project / Board:** `openphone-v1-phase4a` (`openphone-v1-phase4a-carrier`, Rev `rev-a.2`)",
        "- **Governance Basis:** [ADR 0008 §3](../../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) — **Phase 4 Exit / Gate 1 Pre-Fab (`#1–#5, #9`)** blocks copper fabrication & PCBA purchase orders. **Phase 5 Bench Qualification (`#6–#8`)** is strictly separated below and gates post-PCBA bring-up sign-off.",
        "- **Automated Layer 1–3 Baseline:** KiCad 9.0.9 ERC `0/0`, DRC `0/0` (`0` unconnected, `0` parity), `dfm-compliance-mcp` `0` L1 errors, `phone-orch` `6/6` native verifiers PASS, 2D-FD-mesh Kirchhoff `G*V=I` DC-IR (`schema_version=0.3.0`) PASS, `v2-verify-4a4-r4` PASS (`23/23` findings closed).",
        f"- **Track A Live Supply Refresh (`#9`):** {track_a_supply_line}",
        f"- **Track A Remote Solver Proofs:** {track_a_solver_line}",
        "",
        "> **HARD GATE RULE:** Items **`#1`–`#5`** MUST remain **`[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF`** until an independent human electrical engineer reviews the schematic PDF, assembly/copper PDFs, 3D renders, BOM/iBOM, and `U1` ballmap audit table and signs below.",
        "",
        "## 1. Gate 1 Pre-Fab Sign-Off Matrix (`ADR 0008 §3 #1–#5, #9`)",
        "",
        "| Gate Item | Status | Summary of Required Blind-EE Verification | Reviewer Name | Date | Signature / Initials |",
        "| :--- | :--- | :--- | :---: | :---: | :---: |",
        f"| **`#1`** Full `1,253`-ball `RK3588S` BSDL & Alternate-Mux Sign-Off (`FU-009`) | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Verify all **`{len(prelim_sorted)}`** `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` alternate-mux balls (Section 2A) + full `{len(all_u1_sorted)}`-ball wired audit (Section 2B) against official Rockchip `RK3588S` BSDL/pinmux tables; verify `AN37`/`AN38` = `GND` (`VSS`) and `RK3588S2` permanently blocked. | `________________` | `____-__-__` | `________` |",
        "| **`#2`** Full Support Passives & Per-Rail Decoupling Completion | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Review Rev B delta (`FU-016`: `U6` `10 µF` `BAT`, `20 µF` `SYS`, `4.7 µF` `REGN` bypass caps; note JEITA divider `R35` `5.23 kΩ` / `R36` `30.1 kΩ` to `J12` is **already populated** in Rev A.2), `RK806S-5` (`U5`) `BUCK1`–`BUCK10` inductors/output banks, `U1` per-ball decoupling matrix, and `50 Ω` RF matching pads (`J9`–`J11`). | `________________` | `____-__-__` | `________` |",
        "| **`#3`** Solid Copper Planes, Return-Path Stitching & EMI Shield Grounding | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Inspect `pcb/openphone-v1-phase4a-copper-layers.pdf`: unbroken `In1.Cu` (`13,806.27 mm²`) / `In6.Cu` (`13,969.31 mm²`) GND planes, `<= 2.0 mm` shield perimeter stitching vias, `rf_keepout_{lte,wifi,gnss}` (`y ∈ [58.0, 66.0] mm`) clearance, and `In3.Cu`/`In4.Cu` shielding (`FU-018`). | `________________` | `____-__-__` | `________` |",
        "| **`#4`** Kelvin 4-Wire Sensing & `U30` `100 ns` I²C Hold-Time Compliance | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Inspect `RS1`–`RS4` symmetric `F.Cu` `0.15 mm` Kelvin sense pairs (`ΔL <= 1.10 mm`, Section 5) and confirm Zephyr `ec_i2c1` driver enforces TI `>= 100 ns` address-MSB hold time on `U30` (`0x4a`, `A0 = SDA`). | `________________` | `____-__-__` | `________` |",
        "| **`#5`** High-Speed Impedance & Length-Matching Sign-Off | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Verify `8L 1+N+1` stackup impedance targets (Section 4) and intra-/inter-pair skew budgets across dual-channel LPDDR4X (`U21`/`U22`, `80 Ω`/`40 Ω`, `<= 15 ps`), MIPI CSI-2/DSI (`100 Ω`, `<= 10 ps`), USB 3.2/USB2 (`90 Ω`, `<= 5 ps`), and `50 Ω` GCPW SMA launches (`J9`–`J11`, `FU-016`). | `________________` | `____-__-__` | `________` |",
        f"| **`#9`** Live Distributor PO Stock & Pricing Refresh | `{item9_status}` | Confirm live stock & single-unit `BULK`/`TRAY` checkout for `STOCK_CLIFF` SKUs (`U1` `C7422743`, `U2` `MIKROE-6559`, `U21`/`U22` `C19192462`, `U23` `C49284704`) and `U3`/`U4` before releasing POs. | `________________` | `____-__-__` | `________` |",
        "",
        "### Final Fabrication Release Disposition",
        "",
        "- **Lead Blind EE Reviewer:** `________________________________________`",
        "- **Engineering License / Affiliation:** `_______________________________`",
        "- **Review Date:** `____-__-__`",
        "- **Signature:** `_____________________________________________________`",
        "- **Disposition:** `[ ] APPROVED FOR REV A.2 FAB`  `[ ] APPROVED WITH REV B DELTA (Section 3)`  `[ ] REJECTED — HOLD FAB`",
        "",
        "---",
        "",
        "## 2. `U1` (`RK3588S`) Ballmap & `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` Audit (`FU-009`)",
        "",
        f"- **Pinned Manufacturer Ballmap:** `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (Rockchip `RK3588S` Datasheet Rev 1.1 §2.4, `datasheet_sha256={ballmap['datasheet_sha256']}`)",
        f"- **Exact `1,253`-Ball Package Breakdown (`FCCSP-1253L`, `17 × 17 mm`, `0.40 mm` pitch):** `ground={cls_counts.get('ground', 0)}`, `power={cls_counts.get('power', 0)}`, `signal={cls_counts.get('signal', 0)}`, `nc={cls_counts.get('nc', 0)}` (`0` nonexistent balls, `0` signals placed on ground/power balls).",
        f"- **Wired `U1` Pins in `netlist-spec.json` (`{len(all_u1_sorted)}` total wired balls):**",
        f"  - **`PRELIMINARY_PINOUT_PENDING_FULL_BSDL`:** **`{status_counts.get('PRELIMINARY_PINOUT_PENDING_FULL_BSDL', 0)}`** alternate-mux signal balls *(mandatory Gate 1 `#1` BSDL review — Table 2A)*",
        f"  - **`REV11_TABLE21_VERIFIED`:** **`{status_counts.get('REV11_TABLE21_VERIFIED', 0)}`** balls (`112` signal + `11` power directly matched to Rev 1.1 Table 2-1)",
        f"  - **`TRUTH_VERIFIED`:** **`{status_counts.get('TRUTH_VERIFIED', 0)}`** balls (`13` signal + `5` power + `1` ground `A1`)",
        f"  - **`TRUTH_VERIFIED_FU009_GUARD`:** **`{status_counts.get('TRUTH_VERIFIED_FU009_GUARD', 0)}`** balls (`AN37` = `{bm_by_id['AN37']['pin_name']}` → `GND`, `AN38` = `{bm_by_id['AN38']['pin_name']}` → `GND`)",
        "",
        "> **`FU-009` PERMANENT SILICON BLOCK VERIFIED:** Ball **`AN37`** (`VSS_498`) = **`GND`** and ball **`AN38`** (`VSS_499`) = **`GND`** are explicitly locked and guarded. **`RK3588S2` is PERMANENTLY BLOCKED** in BOM/PCBA sourcing (`AN37`/`AN38` are repurposed as `MIPI_CSI0_CLK1P/N` on `RK3588S2` and would dead-short MIPI clock rails to `GND`).",
        "",
        f"### 2A. Priority Gate 1 Audit — All `{len(prelim_sorted)}` `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` Alternate-Mux Balls",
        "",
        "| # | Ball | Rev 1.1 Datasheet Name | Assigned Net | Status | EE Check |",
        "| :---: | :---: | :--- | :--- | :--- | :---: |",
    ]

    for idx, p in enumerate(prelim_sorted, 1):
        b = bm_by_id[p["pin_id"]]
        lines.append(
            f"| {idx} | **`{p['pin_id']}`** | `{b['pin_name']}` | `{p['net']}` | `{p['pin_status']}` | `[ ]` |"
        )

    lines.extend(
        [
            "",
            f"### 2B. Complete Wired `U1` (`RK3588S`) Ball Audit Table (All `{len(all_u1_sorted)}` Wired Balls: `{status_counts.get('PRELIMINARY_PINOUT_PENDING_FULL_BSDL', 0)}` Preliminary + `{status_counts.get('REV11_TABLE21_VERIFIED', 0)}` Rev 1.1 Verified + `{status_counts.get('TRUTH_VERIFIED', 0)}` Truth Verified + `{status_counts.get('TRUTH_VERIFIED_FU009_GUARD', 0)}` `FU-009` Guard)",
            "",
            "| # | Ball | Rev 1.1 Datasheet Name | Class | Assigned Net | Status |",
            "| :---: | :---: | :--- | :---: | :--- | :--- |",
        ]
    )

    for idx, p in enumerate(all_u1_sorted, 1):
        b = bm_by_id[p["pin_id"]]
        lines.append(
            f"| {idx} | `{p['pin_id']}` | `{b['pin_name']}` | `{b['classification']}` | `{p['net']}` | `{p['pin_status']}` |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Rev B Pre-Fab Polish Delta Table (`FU-016`–`FU-019`)",
            "",
            "Tracked engineering polish items identified during Rev A.2 verification (`v2-verify-4a4-r3`/`r4`) for blind-EE disposition before final copper release or Rev B spin:",
            "",
            "| ID | Priority / Scope | Description & Exact Engineering Delta | Gate Disposition |",
            "| :---: | :--- | :--- | :--- |",
            "| **`FU-016`** | Pre-Fab Hardware Polish (`ADR 0008 #2, #5`) | Add `U6` (`BQ25890RTWR`) `10 µF` `BAT`, `20 µF` `SYS`, and `4.7 µF` `REGN` (currently `C66 = 1 µF`) bypass caps; note JEITA NTC divider **`R35` (`5.23 kΩ`, `CHG_REGN ↔ BAT_NTC_TS`) / `R36` (`30.1 kΩ`, `BAT_NTC_TS ↔ GND`) connected to `J12`** (`bom.yaml:708-729`) is **already populated** — require explicit EE disposition before substituting or supplementing with a fixed `10 kΩ / 10 kΩ` bench bypass. Also add **Rev B debug headers** absent on Rev A.2 (`U3` `1.8 V` SWD + EC UART header; `U1` `AY10`/`AY11` USB2 OTG routed to `J1` for MaskROM + `UART2` console header); restore selective `F.SilkS` reference designators; run formal LPDDR4X/MIPI/USB-C skew tuning and exact-geometry `openEMS` `50 Ω` GCPW launch S-parameter verification (`J9`–`J11`). | `[ ] Fold into Rev B pre-fab spin` / `[ ] Waive for Rev A.2 bench` |",
            "| **`FU-017`** | DC-IR Solver Precision (`P2`) | Replace 3-point (`0.25/0.50/0.75`) edge sampling with continuous segment-in-polygon interval containment in `build_zone_fd_mesh` (`scripts/generate_phase4a_kicad.py`) + off-center small-void regression fixture (`RS1` 6 edges / `RS2` 2 edges `< 0.004 mΩ` delta, zero acceptance impact, `RS3`/`RS4` unchanged). | `[ ] Non-blocking tool polish` |",
            "| **`FU-018`** | Inner-Layer Shielding Polish (`P2`, `ADR 0008 #3`) | `AP_GNSS_UART_RX` already routes `100%` strictly on `In3.Cu`/`In4.Cu` (`R2-6` closed); evaluate moving `AP_GNSS_UART_TX` and AP↔RoT SPI short `In1.Cu` escape stubs onto `In3.Cu`/`In4.Cu` alongside `FU-011` `50 Ω` CPWG cutouts during Gate 1 polish. | `[ ] Evaluate during Gate 1 #3` |",
            "| **`FU-019`** | Release Tooling & Metadata Reconciliation (`P2`/`P3`) | Canonicalize `truths`/`part_records` hashing order inside `phone-orch` `compute_source_sha256`; reconcile `PartRecord` unit price breaks with `bom.lock.json` @ `qty=5` (`$451.35` vs `$442.38` honest L2 `OVERFLOW` notice); sync `netlist-spec.json[\"compliance_dfm_block\"][\"esd_ports\"]` `contact_kv` from `8.0` to `12.0` (`TPD4E05U06DQAR` actual rating already derived from `.kicad_pcb` in `compliance.json`). | `[ ] Non-blocking metadata sync` |",
            "",
            "---",
            "",
            "## 4. `8L 1+N+1` HDI Controlled-Impedance Stackup Table",
            "",
            "Extracted directly from `designs/phase4a-carrier/kicad/openphone-v1-phase4a.kicad_pcb` `(stackup ...)` (`jlcpcb_pcbway_eurocircuits_hdi`, finish **`ENIG`**, finished board thickness **`1.60 mm`**):",
            "",
            "| Layer | Type | Material / Finish | Thickness (mm) | `ε_r` | `tan δ` | Functional Role / Impedance Target |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
        ]
    )

    role_map = {
        "F.Mask": "Top soldermask (Green)",
        "F.Cu": "L1 Outer signal + BGA escape + 50 Ω GCPW RF (`J9`–`J11`) + Kelvin `RS1`–`RS4`",
        "dielectric 1": "L1–L2 laser prepreg (VIPPO aspect ratio `0.065 / 0.10 = 0.65 <= 0.80`)",
        "In1.Cu": "L2 Solid GND reference plane (`13,806.27 mm²` poured copper)",
        "dielectric 2": "L2–L3 core",
        "In2.Cu": "L3 High-speed routing (LPDDR4X `80 Ω` diff / `40 Ω` SE, MIPI `100 Ω`, USB `90 Ω`)",
        "dielectric 3": "L3–L4 prepreg",
        "In3.Cu": "L4 Shielded inner signal (`100%` `AP_GNSS_UART_RX`, RoT SPI, high-speed)",
        "dielectric 4": "L4–L5 central core",
        "In4.Cu": "L5 Shielded inner signal (`AP_GNSS_UART_RX/TX`, MIPI/LPDDR4X)",
        "dielectric 5": "L5–L6 prepreg",
        "In5.Cu": "L6 Power planes (`VSYS_NVDC`, `VCC_3V3_BB`, `VDD_CPU_BIG_0V85`, `VDD_LOGIC_0V75`, etc.)",
        "dielectric 6": "L6–L7 core",
        "In6.Cu": "L7 Solid GND reference plane (`13,969.31 mm²` poured copper)",
        "dielectric 7": "L7–L8 laser prepreg (VIPPO `0.10 / 0.20 mm`)",
        "B.Cu": "L8 Bottom power islands (`VSYS_NVDC_PRE`, core/BB pre-shunt pours) & through-vias",
        "B.Mask": "Bottom soldermask (Green)",
    }
    for sl in stackup_layers:
        if sl["name"] in ("F.SilkS", "F.Paste", "B.Paste", "B.SilkS"):
            continue
        mat = sl["material"] or sl["color"] or ("Copper (1 oz)" if sl["type"] == "copper" else "-")
        th = sl["thickness_mm"] or "-"
        er = sl["epsilon_r"] or "-"
        lt = sl["loss_tangent"] or "-"
        lines.append(
            f"| `{sl['name']}` | `{sl['type']}` | `{mat}` | `{th}` | `{er}` | `{lt}` | {role_map.get(sl['name'], '')} |"
        )

    lines.extend(
        [
            "",
            "- **DFM Via Geometry Floors:** Laser `VIPPO` microvias **`0.10 / 0.20 mm`** (`0.050 mm` ring, `0.65` aspect ratio); mechanical core/through vias **`0.20 / 0.40 mm`** (`0.100 mm` ring, `+0.025 mm` above `0.075 mm` rulepack floor); min trace/space **`0.075 / 0.075 mm`**.",
            "",
            "---",
            "",
            "## 5. `0.3.0` 2D-FD-Mesh Kirchhoff `G*V=I` DC-IR & Kelvin Sense Proof Table",
            "",
            f"Extracted directly from `designs/phase4a-carrier/kicad/pcb-dc-ir-report.json` (`schema_version={dc_ir['schema_version']}`, `method={dc_ir['method']}`, `all_pass={dc_ir['all_pass']}`, analytical uniform-rectangle error `0.0%`, `R_shunt = 2.0 mΩ`, IR drop budget `<= 3.0%`):",
            "",
            "| Shunt / INA (Addr) | Rail (`V_nom` / `I_max`) | `R_pre` | `R_post` | `R_gnd` | `R_pcb` | `0.5×` Refined | `R_total` (incl. `2 mΩ`) | Drop @ `I_max` | Kelvin `F.Cu` `0.15 mm` (`ΔL`) | Status |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )

    for p in dc_ir["paths"]:
        shunt = p["shunt"]
        ina = p["ina"]
        addr = bom_yaml_map.get(ina, {}).get("i2c_address", "")
        kp = kp_by_ina[ina]
        conv = conv_by_shunt.get(shunt)
        ref_str = f"`{conv['r_0p5x_mohm']} mΩ` (`{conv['rel_delta_pct']}%`)" if conv else "N/A"
        lines.append(
            f"| **`{shunt}`** / `{ina}` (`{addr}`) | `{p['rail']}` (`{p['v_nom_v']} V` / `{p['i_max_a']} A`) | "
            f"`{p['leg_pre']['r_mohm']} mΩ` | `{p['leg_post']['r_mohm']} mΩ` | `{p['r_gnd_return_mohm']} mΩ` | "
            f"**`{p['r_pcb_total_mohm']} mΩ`** | {ref_str} | `{p['r_total_incl_shunt_mohm']} mΩ` | "
            f"**`{p['v_drop_mv']} mV` (`{p['v_drop_pct']}%`)** | "
            f"`{kp['pre']['length_mm']} / {kp['post']['length_mm']} mm` (`Δ={kp['length_delta_mm']} mm`) | **PASS** |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 6. Phase 5 Physical Bench Gate Preview (`ADR 0008 §3 #6–#8` — Post-PCBA Only)",
            "",
            "*Strictly separated from Phase 4 Exit / Gate 1 Pre-Fab. Do **not** sign off prior to physical Rev A.2 PCBA arrival; see [`BRINGUP.md`](BRINGUP.md) Section 8 for full test procedures:*",
            "",
            "| Phase 5 Item | Status | Bench Qualification Requirement |",
            "| :--- | :--- | :--- |",
            "| **`#6`** `U29` (`TPS63802DLAR`) Low-Battery Burst Transient (`3.40 V` UVLO) | `[ ] DEFERRED TO PHASE 5 BENCH BRING-UP` | `550 mA` Wi-Fi TX bursts down to `3.40 V` UVLO (`>= 3.20 V` Murata Table 5 min, zero `L2`/`L3` saturation, `>= 40 µs` monotonic ramp). |",
            "| **`#7`** `U36./MR` / `U29.PG` `56 ms` Residual-`VBAT` Corner & Leakage | `[ ] DEFERRED TO PHASE 5 BENCH BRING-UP` | Verify `U29.PG` clamps `U36./MR <= 0.40 V` across `19.4 ms–1.71 s` (`56 ms` corner), `C_VIO = 2.50 µF` `<= 1.02 ms` discharge, `U38` Schmitt margins, `SW1`–`SW5` `<= 50 µA` off-state leakage. |",
            "| **`#8`** `EG25-G` (`U4`) LTE `1,200 mA` Burst & `U9` Loop Stability | `[ ] DEFERRED TO PHASE 5 BENCH BRING-UP` | Measure worst-case LTE TX burst via `RS2` + `U28` (`0x49`) across B1–B28 at `3:1` VSWR & elevated ambient; verify `U9` (`3.318 V`) soft-start inrush (no `HICCUP`) and loop phase margin into `3× 47 µF` + `470 µF`. |",
            "",
        ]
    )

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return len(prelim_sorted), len(all_u1_sorted)


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------


def verify_xlsx_integrity(xlsx_path: Path) -> None:
    """Verify .xlsx archive opens cleanly, all XML parts parse, and no personal paths exist."""
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(xlsx_path, "r") as zf:
        names = set(zf.namelist())
        required = {
            "[Content_Types].xml",
            "_rels/.rels",
            "docProps/core.xml",
            "docProps/app.xml",
            "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels",
            "xl/styles.xml",
            "xl/sharedStrings.xml",
            "xl/worksheets/sheet1.xml",
            "xl/worksheets/sheet2.xml",
            "xl/worksheets/sheet3.xml",
            "xl/worksheets/sheet4.xml",
        }
        missing = required - names
        if missing:
            raise AssertionError(f"BOM.xlsx missing required OpenXML parts: {sorted(missing)}")
        for name in sorted(names):
            raw = zf.read(name)
            ET.fromstring(raw)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Build the deterministic Phase 4 Exit / Gate 1 EE Review Pack (4a-5)."
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--remote",
        action="store_true",
        help="Run headless KiCad 9 exports/renders via scripts/run_remote_kicad.sh using CG_KICAD_HOST.",
    )
    mode.add_argument(
        "--no-remote",
        action="store_true",
        help="Regenerate offline BOM/iBOM/plates/BRINGUP/checklist artifacts reusing existing KiCad outputs.",
    )
    ap.add_argument(
        "--host",
        default=None,
        help="Optional SSH host override for --remote (defaults to CG_KICAD_HOST / CG_SOLVER_HOST).",
    )
    args = ap.parse_args()

    EE_PACK_DIR.mkdir(parents=True, exist_ok=True)

    if args.remote:
        run_remote_kicad_exports(args.host)
    else:
        existing = [rel for rel in EXPECTED_KICAD_OUTPUTS if (EE_PACK_DIR / rel).is_file()]
        missing = [rel for rel in EXPECTED_KICAD_OUTPUTS if not (EE_PACK_DIR / rel).is_file()]
        print(
            f"[gate1-ee-pack] Offline mode (--no-remote): reusing {len(existing)}/{len(EXPECTED_KICAD_OUTPUTS)} KiCad outputs"
            + (f" (missing: {', '.join(missing)})" if missing else "")
        )

    # Load canonical Rev A.2 inputs
    bom_lock = load_json(CARRIER_DIR / "bom.lock.json")
    bom_yaml_map = parse_bom_yaml(CARRIER_DIR / "bom.yaml")
    cpl_rows = load_json(REV_A_DIR / "cpl-manifest-rows.json")
    placement_plan = load_json(REV_A_DIR / "placement-plan.json")
    netlist_spec = load_json(REV_A_DIR / "netlist-spec.json")
    elec_intent = load_json(REV_A_DIR / "electrical-intent.json")
    ballmap = load_json(REV_A_DIR / "rk3588s-ballmap-rev1.1.json")
    dc_ir = load_json(KICAD_DIR / "pcb-dc-ir-report.json")
    pcb_path = KICAD_DIR / "openphone-v1-phase4a.kicad_pcb"
    pcb_text = pcb_path.read_text(encoding="utf-8")
    stackup_layers = parse_kicad_stackup(pcb_text)
    pcb_data = parse_kicad_pcb_for_ibom(pcb_path)

    # Optional Track A inputs (gracefully handled when absent)
    live_supply = load_optional_json(EE_PACK_DIR / "live-supply-refresh.json")
    solver_proofs = load_optional_json(EE_PACK_DIR / "remote-solver-proofs.json")

    # Copy verified plates
    copied_plates = copy_plates()
    print(f"[gate1-ee-pack] Copied {len(copied_plates)} plate(s): {', '.join(copied_plates)}")

    # Build procurement & assembly BOM suite
    bom_rows = build_bom_rows(bom_lock, bom_yaml_map, live_supply)
    assert len(bom_rows) == 80, f"expected 80 BOM lines, got {len(bom_rows)}"
    assert sum(r["qty"] for r in bom_rows) == 213, "expected 213 total placements"

    bom_dir = EE_PACK_DIR / "bom"
    write_bom_csv(bom_rows, bom_dir / "BOM.csv")
    write_bom_xlsx(
        bom_rows,
        bom_lock,
        cpl_rows,
        placement_plan,
        pcb_data,
        live_supply,
        solver_proofs,
        bom_dir / "BOM.xlsx",
    )
    verify_xlsx_integrity(bom_dir / "BOM.xlsx")
    write_bom_md(bom_rows, bom_lock, live_supply, bom_dir / "BOM.md")
    write_ibom_html(bom_rows, cpl_rows, placement_plan, pcb_data, bom_lock, bom_dir / "ibom.html")
    print("[gate1-ee-pack] Generated bom/{BOM.csv, BOM.xlsx, BOM.md, ibom.html} (80 lines / 213 placements)")

    # Write BRINGUP.md & EE-SIGNOFF-CHECKLIST.md
    write_bringup_md(
        netlist_spec,
        elec_intent,
        placement_plan,
        dc_ir,
        bom_yaml_map,
        EE_PACK_DIR / "BRINGUP.md",
    )
    u1_prelim, u1_wired = write_ee_signoff_checklist_md(
        netlist_spec,
        ballmap,
        dc_ir,
        bom_yaml_map,
        stackup_layers,
        live_supply,
        solver_proofs,
        EE_PACK_DIR / "EE-SIGNOFF-CHECKLIST.md",
    )
    print(
        f"[gate1-ee-pack] Generated BRINGUP.md & EE-SIGNOFF-CHECKLIST.md "
        f"(U1 wired={u1_wired}, PRELIMINARY_PINOUT_PENDING_FULL_BSDL={u1_prelim})"
    )
    print("[PASS] Gate 1 EE Review Pack build complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
