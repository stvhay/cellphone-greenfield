#!/usr/bin/env python3
"""Deterministic index generator, semantic parity verifier & negative self-test for Gate 1 Review Pack.

Pure Python 3 stdlib (+ system `pdftotext` for extracted PDF text verification). Supports:
  --write-index   Generate designs/phase4a-carrier/gate1-review-pack/GATE1-INDEX.md
                  with deterministic relative links, Phase 4/5 zero-PO governance
                  banner, and byte-exact SHA-256 checksums for every deliverable.
  --self-test     Copy gate1-review-pack to an isolated temp directory, apply
                  reindexed negative mutations (each re-running --write-index so
                  stale SHA-256 never masks missing semantic checks), and assert
                  every single mutation fails independently.
  (default)       Verify full file set, SHA-256 parity, row-by-row BOM/XLSX/iBOM
                  parity vs. bom.lock.json & cpl-manifest-rows.json, row-by-row U1
                  170/26 ballmap & RS1-RS4 0.3.0 DC-IR parity, BRINGUP netlist
                  constraints, strictly OPEN unsigned sign-offs (zero [x] anywhere),
                  8 GB (2x 4 GB) carrier RAM consistency across JSON/MD/PDF, Track A
                  supply & backend-specific remote solver proofs, bom.lock.json file
                  SHA provenance, PDF claim/AI-tell checks, and deep binary+text
                  hygiene (incl. redacted credential patterns).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import check_repo_hygiene  # noqa: E402
import build_gate1_leadership_pack as lead_gen  # noqa: E402

CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
PACK_ROOT = CARRIER_DIR / "gate1-review-pack"
INDEX_PATH = PACK_ROOT / "GATE1-INDEX.md"

BOM_LOCK_PATH = CARRIER_DIR / "bom.lock.json"
CPL_PATH = CARRIER_DIR / "rev-a-release" / "cpl-manifest-rows.json"
NETLIST_SPEC_PATH = CARRIER_DIR / "rev-a-release" / "netlist-spec.json"
BALLMAP_PATH = CARRIER_DIR / "rev-a-release" / "rk3588s-ballmap-rev1.1.json"
DRAM_TRUTH_PATH = CARRIER_DIR / "rev-a-release" / "truths" / "h9hcnnncpmmlxr-nee.component-truth.json"
DC_IR_PATH = CARRIER_DIR / "kicad" / "pcb-dc-ir-report.json"
IMAGE_LOCK_PATH = REPO_ROOT / "solvers" / "IMAGE_LOCK.json"

REQUIRED_FILES: tuple[str, ...] = (
    # EE Review Pack (20 files)
    "ee-pack/BRINGUP.md",
    "ee-pack/EE-SIGNOFF-CHECKLIST.md",
    "ee-pack/bom/BOM.csv",
    "ee-pack/bom/BOM.md",
    "ee-pack/bom/BOM.xlsx",
    "ee-pack/bom/ibom.html",
    "ee-pack/live-supply-refresh.json",
    "ee-pack/live-supply-refresh.md",
    "ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf",
    "ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf",
    "ee-pack/pcb/openphone-v1-phase4a-board.step",
    "ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf",
    "ee-pack/pcb/pcb-3d-bottom.png",
    "ee-pack/pcb/pcb-3d-iso.png",
    "ee-pack/pcb/pcb-3d-top.png",
    "ee-pack/plates/kill-switch-isolation.svg",
    "ee-pack/plates/power-tree.svg",
    "ee-pack/plates/system-architecture.svg",
    "ee-pack/remote-solver-proofs.json",
    "ee-pack/schematic/openphone-v1-phase4a-schematic.pdf",
    # Leadership, Renders & Marketing Pack (13 files)
    "leadership-pack/DESIGN-BRIEF.md",
    "leadership-pack/DESIGN-BRIEF.pdf",
    "leadership-pack/MARKETING-KIT.md",
    "leadership-pack/ONE-PAGER.pdf",
    "leadership-pack/charts/bom-cost-ladder.svg",
    "leadership-pack/charts/power-ir-budget.svg",
    "leadership-pack/charts/program-phase-gate-timeline.svg",
    "leadership-pack/renders/enclosure-exploded-cad.png",
    "leadership-pack/renders/enclosure-hero-cad.png",
    "leadership-pack/renders/enclosure-internal-cad.png",
    "leadership-pack/renders/enclosure-quad-cad.png",
    "leadership-pack/renders/studio-hero-front-threequarter.png",
    "leadership-pack/renders/studio-rear-modular-open.png",
)

FILE_DESCRIPTIONS: dict[str, str] = {
    "ee-pack/schematic/openphone-v1-phase4a-schematic.pdf": "KiCad 9.0.9 vector schematic PDF",
    "ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf": "Top assembly drawing (SilkS/Fab/CrtYd/Cu)",
    "ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf": "Bottom assembly drawing (mirrored)",
    "ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf": "8-page multipage copper stack (F.Cu–B.Cu)",
    "ee-pack/pcb/openphone-v1-phase4a-board.step": "Board-only STEP 3D model (ISO-10303-21)",
    "ee-pack/pcb/pcb-3d-top.png": "KiCad 9 raytraced 3D PCB top render",
    "ee-pack/pcb/pcb-3d-bottom.png": "KiCad 9 raytraced 3D PCB bottom render",
    "ee-pack/pcb/pcb-3d-iso.png": "KiCad 9 raytraced 3D PCB isometric render",
    "ee-pack/bom/BOM.csv": "80-line / 213-placement procurement CSV",
    "ee-pack/bom/BOM.xlsx": "4-sheet OpenXML workbook w/ SUM formulas",
    "ee-pack/bom/BOM.md": "Procurement summary, top-15 & stock-cliff tables",
    "ee-pack/bom/ibom.html": "Offline self-contained interactive BOM & PCB viewer",
    "ee-pack/plates/kill-switch-isolation.svg": "Verified sculta-2d kill-switch isolation plate",
    "ee-pack/plates/power-tree.svg": "Verified sculta-2d power-tree plate",
    "ee-pack/plates/system-architecture.svg": "Verified sculta-2d system-architecture plate",
    "ee-pack/live-supply-refresh.json": "Live DigiKey v4 supply & 64 Gbit upgrade-candidate JSON (ADR 0008 #9)",
    "ee-pack/live-supply-refresh.md": "Human-readable live supply refresh report",
    "ee-pack/remote-solver-proofs.json": "Sanitized x86_64 solver proofs (3/3 carrier PASS + openEMS ref liveness)",
    "ee-pack/BRINGUP.md": "Phase 5 lab bring-up runbook (incl. Rev A.2 debug-header constraints)",
    "ee-pack/EE-SIGNOFF-CHECKLIST.md": "Blind human EE pre-fab checklist (#1–#5/#9 OPEN) & U1 ballmap audit",
    "leadership-pack/DESIGN-BRIEF.md": "Executive design brief Markdown companion",
    "leadership-pack/DESIGN-BRIEF.pdf": "6-page Letter Executive Design Brief PDF",
    "leadership-pack/MARKETING-KIT.md": "Grounded marketing kit + Declined Claims & Unlock Evidence",
    "leadership-pack/ONE-PAGER.pdf": "1-page Letter product summary & EVT1 targets PDF",
    "leadership-pack/charts/bom-cost-ladder.svg": "Tufte SVG: @qty=5 carrier BOM cost ladder vs 4a cap",
    "leadership-pack/charts/power-ir-budget.svg": "Tufte SVG: 4-path 0.3.0 DC-IR & rail drop proof",
    "leadership-pack/charts/program-phase-gate-timeline.svg": "Tufte SVG: Phases 0–7 gate roadmap",
    "leadership-pack/renders/enclosure-quad-cad.png": "Parametric sculta MCAD 4-view enclosure render",
    "leadership-pack/renders/enclosure-hero-cad.png": "Parametric sculta MCAD isometric hero render",
    "leadership-pack/renders/enclosure-internal-cad.png": "Parametric sculta MCAD open-back internal view",
    "leadership-pack/renders/enclosure-exploded-cad.png": "Parametric sculta MCAD 15-part Z-exploded stackup",
    "leadership-pack/renders/studio-hero-front-threequarter.png": "CAD-grounded studio concept render (not a photo)",
    "leadership-pack/renders/studio-rear-modular-open.png": "CAD-grounded open-rear concept render (not a photo)",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dec_eq(a: str | Decimal | int | float, b: str | Decimal | int | float, tol: Decimal = Decimal("0.00001")) -> bool:
    if a in ("", None) and b in ("", None):
        return True
    if a in ("", None) or b in ("", None):
        return False
    try:
        return abs(Decimal(str(a)) - Decimal(str(b))) <= tol
    except Exception:
        return False


def count_pdf_pages(pdf_bytes: bytes) -> int:
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("missing %PDF- header")
    page_leaves = len(re.findall(rb"/Type\s*/Page(?!s)\b", pdf_bytes))
    counts = [int(m.group(1)) for m in re.finditer(rb"/Type\s*/Pages\b[^>]{0,400}?/Count\s+(\d+)", pdf_bytes, re.S)]
    counts += [int(m.group(1)) for m in re.finditer(rb"/Count\s+(\d+)[^>]{0,400}?/Type\s*/Pages\b", pdf_bytes, re.S)]
    return max(counts) if counts else page_leaves


def extract_pdf_text(pdf_path: Path) -> str:
    proc = subprocess.run(
        ["pdftotext", "-layout", str(pdf_path), "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pdftotext failed on {pdf_path.name}: {proc.stderr.strip()}")
    return proc.stdout


def iter_pdf_text_chunks(pdf_bytes: bytes) -> list[str]:
    chunks: list[str] = [pdf_bytes.decode("latin-1", errors="ignore")]
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S):
        try:
            dec = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        chunks.append(dec.decode("latin-1", errors="ignore"))
    return chunks


def scan_hygiene_deep(path: Path, rel: str) -> list[str]:
    ext = path.suffix.lower()
    raw = path.read_bytes()
    if ext == ".png":
        return []
    if ext == ".pdf":
        findings: list[str] = []
        for idx, chunk in enumerate(iter_pdf_text_chunks(raw)):
            label = rel if idx == 0 else f"{rel}::stream[{idx}]"
            findings.extend(check_repo_hygiene.scan_text(label, chunk))
        return findings
    if ext == ".xlsx":
        findings = []
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for member in sorted(zf.namelist()):
                if member.endswith((".xml", ".rels")):
                    text = zf.read(member).decode("utf-8", errors="replace")
                    findings.extend(check_repo_hygiene.scan_text(f"{rel}::{member}", text))
        return findings
    return check_repo_hygiene.scan_text(rel, raw.decode("utf-8", errors="replace"))


def derive_carrier_dram() -> dict[str, Any]:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    truth = json.loads(DRAM_TRUTH_PATH.read_text(encoding="utf-8"))
    notes = str(truth.get("drivers", {}).get("notes", ""))
    m = re.search(r"(\d+)\s*Gb\s*\(\s*(\d+)\s*GB\s*\)", notes)
    if not m:
        raise AssertionError(f"Cannot parse DRAM density from {DRAM_TRUTH_PATH}")
    per_ic_gbit, per_ic_gb = int(m.group(1)), int(m.group(2))
    dram_line = next(l for l in bom_lock["lines"] if l["mpn"] == truth["mpn"])
    qty = int(dram_line["qty_per_board"])
    return {
        "mpn": truth["mpn"],
        "per_ic_gbit": per_ic_gbit,
        "per_ic_gb": per_ic_gb,
        "qty": qty,
        "total_gb": per_ic_gb * qty,
    }


def _ball_sort_key(pin_id: str) -> tuple[int, str, int]:
    m = re.match(r"^([A-Z]+)(\d+)$", pin_id)
    return (len(m.group(1)), m.group(1), int(m.group(2))) if m else (99, pin_id, 0)


def generate_index_markdown(pack_root: Path = PACK_ROOT) -> str:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    supply = json.loads((pack_root / "ee-pack" / "live-supply-refresh.json").read_text(encoding="utf-8"))
    solvers = json.loads((pack_root / "ee-pack" / "remote-solver-proofs.json").read_text(encoding="utf-8"))
    lsum = supply["summary"]
    dram = derive_carrier_dram()
    backends = solvers["backends"]
    carrier_pass = sorted(
        k for k, v in backends.items()
        if isinstance(v, dict) and v.get("ok") is True and str(v.get("fixture", "")).startswith("designs/phase4a-carrier/")
    )
    ref_live = sorted(
        k for k, v in backends.items()
        if isinstance(v, dict) and not str(v.get("fixture", "")).startswith("designs/phase4a-carrier/")
    )

    rows: list[str] = []
    for rel in REQUIRED_FILES:
        fp = pack_root / rel
        rows.append(f"| [`{rel}`]({rel}) | `{fp.stat().st_size:,}` | `{sha256_file(fp)}` | {FILE_DESCRIPTIONS.get(rel, '')} |")

    return "\n".join(
        [
            "# Phase 4 Exit / Gate 1 Review Package Index (`openphone-v1-phase4a`, Rev A.2)",
            "",
            "> **GOVERNANCE BOUNDARY — ZERO PHASE 5 POs PLACED:** This package completes all digital/automated deliverables on the **Phase 4 Exit / Gate 1 boundary** ([ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)). **No PCB fabrication, PCBA, silicon, or bench-equipment purchase orders have been placed.** Release requires blind human electrical-engineer sign-off on items **`#1`–`#5` and `#9`** plus Leadership Go/No-Go approval.",
            "",
            "## Quick Navigation by Reviewer Audience",
            "",
            "### 1. Electrical Engineering Review Pack (`ee-pack/`)",
            "- **Start here:** [`ee-pack/EE-SIGNOFF-CHECKLIST.md`](ee-pack/EE-SIGNOFF-CHECKLIST.md) — Blind-EE pre-fab sign-off sheet (`#1`–`#5`/`#9` strictly **`OPEN`**), full `170`-ball wired `U1` (`RK3588S`) audit (`26` `PRELIMINARY_PINOUT_PENDING_FULL_BSDL`, `AN37`/`AN38` = `GND`, `RK3588S2` blocked), `FU-016`–`FU-019` delta (incl. Rev B debug headers & populated `R35`/`R36` JEITA divider), `8L 1+N+1` stackup, `0.3.0` DC-IR proof.",
            "- **Schematic & PCB drawings:** [`schematic/openphone-v1-phase4a-schematic.pdf`](ee-pack/schematic/openphone-v1-phase4a-schematic.pdf), [`assembly-top.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf), [`assembly-bottom.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf), [`copper-layers.pdf`](ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf), [`board.step`](ee-pack/pcb/openphone-v1-phase4a-board.step), and 3D renders ([top](ee-pack/pcb/pcb-3d-top.png), [bottom](ee-pack/pcb/pcb-3d-bottom.png), [iso](ee-pack/pcb/pcb-3d-iso.png)).",
            "- **BOM & interactive placement:** [`BOM.xlsx`](ee-pack/bom/BOM.xlsx) (4 worksheets w/ `SUM` formulas), [`BOM.csv`](ee-pack/bom/BOM.csv), [`BOM.md`](ee-pack/bom/BOM.md), and offline [`ibom.html`](ee-pack/bom/ibom.html) (`0` external URLs).",
            "- **Bring-up & architecture plates:** [`BRINGUP.md`](ee-pack/BRINGUP.md) (explicitly marks `U3` SWD/UART and `J1`/`AY10`/`AY11` USB2 MaskROM as blocked on Rev A.2 netlist pending Rev B or off-board pre-programming), [`system-architecture.svg`](ee-pack/plates/system-architecture.svg), [`power-tree.svg`](ee-pack/plates/power-tree.svg), [`kill-switch-isolation.svg`](ee-pack/plates/kill-switch-isolation.svg).",
            f"- **Live supply & remote solver evidence:** [`live-supply-refresh.md`](ee-pack/live-supply-refresh.md) / [`.json`](ee-pack/live-supply-refresh.json) (`{supply['refreshed_at_utc']}`: `{lsum['western_digikey_in_stock_count']}/{lsum['total_critical_skus']}` DigiKey v4 live in stock, `{lsum['lcsc_only_verify_at_po_checkout_count']}` LCSC-only, Mouser key rotation needed; carrier DRAM = **`{dram['total_gb']} GB ({dram['qty']}× {dram['per_ic_gb']} GB)`**) and [`remote-solver-proofs.json`](ee-pack/remote-solver-proofs.json) (`{solvers['verified_at_utc']}`: **`{len(carrier_pass)}/{len(carrier_pass)}` carrier-fixture PASS** [`{', '.join(carrier_pass)}`]; `{', '.join(ref_live)}` liveness on reference sample, expected exit `3`, not a carrier RF proof).",
            "",
            "### 2. Leadership, Product Renders & Marketing Pack (`leadership-pack/`)",
            "- **Executive Brief (6 pages):** [`leadership-pack/DESIGN-BRIEF.pdf`](leadership-pack/DESIGN-BRIEF.pdf) & [`DESIGN-BRIEF.md`](leadership-pack/DESIGN-BRIEF.md) — CAD-grounded concept renders, 3D enclosure/PCB proofs, Tufte charts, 4 disclosed blobs (3 L2 exceptions + 1 allowed-by-tier), locked BOM vs. RFQ budget ask, and blank `[ ] GO / [ ] HOLD / [ ] NO-GO` Gate 1 sign-off record.",
            "- **Marketing Kit & One-Pager (1 page):** [`leadership-pack/ONE-PAGER.pdf`](leadership-pack/ONE-PAGER.pdf) & [`MARKETING-KIT.md`](leadership-pack/MARKETING-KIT.md) — evidence-grounded positioning, FAQ, and mandatory **Declined Claims & Unlock Evidence** section.",
            "- **Renders & charts:** 4 deterministic `sculta` MCAD renders + 2 CAD-grounded studio concept renders (explicitly labeled as *not photographs of built hardware*) in [`leadership-pack/renders/`](leadership-pack/renders/) and 3 Tufte vector SVGs in [`leadership-pack/charts/`](leadership-pack/charts/).",
            "",
            "## Locked Baseline Identifiers",
            "",
            "| Field | Value |",
            "| :--- | :--- |",
            f"| Project / Revision | `{bom_lock['project_name']}` (`{bom_lock['revision']}`) |",
            f"| `bom.lock.json` SHA-256 | `{sha256_file(BOM_LOCK_PATH)}` |",
            f"| `bom.yaml` SHA-256 (`bom_sha256`) | `{bom_lock['bom_sha256']}` |",
            f"| Carrier Installed RAM (`U21`/`U22`) | `{dram['total_gb']} GB` (`{dram['qty']}× {dram['per_ic_gbit']} Gbit / {dram['per_ic_gb']} GB` `{dram['mpn']}`; `16 GB` is Phase 6 EVT1 target) |",
            f"| BOM Totals (`@qty=5` / `@qty=100` partial) | `${Decimal(bom_lock['tier_totals_amortized']['5']):.5f}/bd` (`${Decimal(bom_lock['tier_totals_outlay']['5']):,.5f}` pack-min) / `${Decimal(bom_lock['tier_totals_amortized']['100']):.5f}/bd` *(partial)* |",
            f"| Live Supply Refresh UTC (`#9`) | `{supply['refreshed_at_utc']}` (`{lsum['qty5_bringup_readiness']}`) |",
            f"| Remote Solver Smoke Proofs UTC | `{solvers['verified_at_utc']}` (`{solvers['image_lock_digest']}`) |",
            f"| Packaged Deliverables | `{len(REQUIRED_FILES)}` files verified by `make phase4a-gate1-check` |",
            "",
            "## Complete Artifact SHA-256 Checksum Manifest",
            "",
            "| Relative Path | Bytes | SHA-256 | Description |",
            "| :--- | ---: | :--- | :--- |",
            *rows,
            "",
            "*Regenerate index via `python3 scripts/check_gate1_review_pack.py --write-index`; verify all gates via `make phase4a-gate1-check` (`--self-test` runs reindexed negative mutations).*",
            "",
        ]
    )


def verify_index_manifest(pack_root: Path, errors: list[str]) -> None:
    index_path = pack_root / "GATE1-INDEX.md"
    if not index_path.is_file():
        errors.append("missing GATE1-INDEX.md")
        return
    index_text = index_path.read_text(encoding="utf-8")
    if "ZERO PHASE 5 POs PLACED" not in index_text:
        errors.append("GATE1-INDEX.md missing explicit zero-PO governance banner")
    pattern = re.compile(r"^\|\s*\[`([^`]+)`\]\([^)]+\)\s*\|\s*`([0-9,]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|", re.M)
    recorded = {m.group(1): (int(m.group(2).replace(",", "")), m.group(3)) for m in pattern.finditer(index_text)}
    expected_set = set(REQUIRED_FILES)
    if set(recorded.keys()) != expected_set:
        errors.append(
            f"GATE1-INDEX.md manifest set mismatch: missing={sorted(expected_set - set(recorded))} "
            f"extra={sorted(set(recorded) - expected_set)}"
        )
    for rel in REQUIRED_FILES:
        fp = pack_root / rel
        if not fp.is_file() or rel not in recorded:
            continue
        actual = (fp.stat().st_size, sha256_file(fp))
        if recorded[rel] != actual:
            errors.append(f"GATE1-INDEX.md checksum mismatch for {rel}: index={recorded[rel]} actual={actual}")


def _read_xlsx_sheets(xlsx_path: Path) -> tuple[list[str], dict[str, dict[str, tuple[str, str | None]]], str]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx_path) as zf:
        names = zf.namelist()
        for member in names:
            if member.endswith((".xml", ".rels")):
                ET.fromstring(zf.read(member))
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [el.attrib.get("name", "") for el in wb.iter() if el.tag.endswith("}sheet")]
        ss: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss = ["".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")) for si in ET.fromstring(zf.read("xl/sharedStrings.xml"))]
        sheets: dict[str, dict[str, tuple[str, str | None]]] = {}
        for idx, sname in enumerate(sheet_names, 1):
            spath = f"xl/worksheets/sheet{idx}.xml"
            cells: dict[str, tuple[str, str | None]] = {}
            root = ET.fromstring(zf.read(spath))
            for row in root.findall(".//m:sheetData/m:row", ns):
                for c in row.findall("m:c", ns):
                    ref = c.attrib["r"]
                    t = c.attrib.get("t")
                    f_el = c.find("m:f", ns)
                    v_el = c.find("m:v", ns)
                    raw = v_el.text if v_el is not None else ""
                    val = ss[int(raw)] if t == "s" and raw != "" else raw
                    cells[ref] = (val, f_el.text if f_el is not None else None)
            sheets[sname] = cells
        core_xml = zf.read("docProps/core.xml").decode("utf-8", errors="replace")
        return sheet_names, sheets, core_xml


def verify_bom_suite(pack_root: Path, errors: list[str]) -> None:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    cpl_rows = json.loads(CPL_PATH.read_text(encoding="utf-8"))
    expected_lines = len(bom_lock["lines"])
    expected_placements = sum(int(l["qty_per_board"]) for l in bom_lock["lines"])
    a5 = Decimal(str(bom_lock["tier_totals_amortized"]["5"]))
    o5 = Decimal(str(bom_lock["tier_totals_outlay"]["5"]))
    a100 = Decimal(str(bom_lock["tier_totals_amortized"]["100"]))
    o100 = Decimal(str(bom_lock["tier_totals_outlay"]["100"]))

    lock_by_refs: dict[str, dict[str, Any]] = {}
    for line in bom_lock["lines"]:
        refs = ",".join(sorted(line["refdes"], key=lambda r: (re.match(r"^[A-Z]+", r).group(0), int(re.search(r"\d+", r).group(0)))))
        lock_by_refs[refs] = line

    # BOM.csv row-by-row parity
    csv_path = pack_root / "ee-pack" / "bom" / "BOM.csv"
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = list(csv.DictReader(fh))
        if len(reader) != expected_lines:
            errors.append(f"BOM.csv row count {len(reader)} != {expected_lines}")
        seen_refs: set[str] = set()
        for row in reader:
            ref_key = row.get("RefDes", "")
            seen_refs.add(ref_key)
            line = lock_by_refs.get(ref_key)
            if line is None:
                errors.append(f"BOM.csv unknown RefDes line: {ref_key}")
                continue
            t5 = line["tier_allocations"].get("5") or {}
            t100 = line["tier_allocations"].get("100") or {}
            if row.get("MPN") != line["mpn"]:
                errors.append(f"BOM.csv MPN mismatch for {ref_key}: {row.get('MPN')} != {line['mpn']}")
            if int(row.get("Qty") or 0) != int(line["qty_per_board"]):
                errors.append(f"BOM.csv Qty mismatch for {ref_key}")
            if not dec_eq(row.get("Unit Price @5 (USD)", ""), t5.get("unit_price", "")):
                errors.append(f"BOM.csv Unit Price @5 mismatch for {ref_key}: {row.get('Unit Price @5 (USD)')} != {t5.get('unit_price')}")
            if not dec_eq(row.get("Amortized/bd @5 (USD)", ""), line["tier_amortized_per_board"]["5"]):
                errors.append(f"BOM.csv Amortized @5 mismatch for {ref_key}")
            if not dec_eq(row.get("Cash Outlay @5 (USD)", ""), line["tier_cash_outlay"]["5"]):
                errors.append(f"BOM.csv Cash Outlay @5 mismatch for {ref_key}")
            if not dec_eq(row.get("Unit Price @100 (USD)", ""), t100.get("unit_price", "")):
                errors.append(f"BOM.csv Unit Price @100 mismatch for {ref_key}")
            if not dec_eq(row.get("Amortized/bd @100 (USD)", ""), line["tier_amortized_per_board"].get("100", "")):
                errors.append(f"BOM.csv Amortized @100 mismatch for {ref_key}")
            if not dec_eq(row.get("Cash Outlay @100 (USD)", ""), line["tier_cash_outlay"].get("100", "")):
                errors.append(f"BOM.csv Cash Outlay @100 mismatch for {ref_key}")
            p5, s5 = str(t5.get("provider", "")), str(t5.get("distributor_sku", ""))
            p100, s100 = str(t100.get("provider", "")), str(t100.get("distributor_sku", ""))
            exp_prov = f"{p5} (@5) / {p100} (@100)" if (p100 and p100 != p5) else p5
            exp_sku = f"{s5} (@5) / {s100} (@100)" if (s100 and s100 != s5) else s5
            if row.get("Provider", "") != exp_prov or row.get("SKU", "") != exp_sku:
                errors.append(f"BOM.csv Provider/SKU mismatch for {ref_key}: got=({row.get('Provider')}, {row.get('SKU')}) exp=({exp_prov}, {exp_sku})")
        if seen_refs != set(lock_by_refs.keys()):
            errors.append(f"BOM.csv RefDes key set mismatch: missing={sorted(set(lock_by_refs) - seen_refs)[:3]}")

    # BOM.xlsx row-by-row, formula, cached value & CPL parity
    xlsx_path = pack_root / "ee-pack" / "bom" / "BOM.xlsx"
    if xlsx_path.is_file():
        expected_sheets = ["Summary", "Procurement BOM (80)", "Placements CPL (213)", "Stock Cliffs & Risks"]
        try:
            sheet_names, sheets, core_xml = _read_xlsx_sheets(xlsx_path)
            if sheet_names != expected_sheets:
                errors.append(f"BOM.xlsx sheets {sheet_names} != {expected_sheets}")
            else:
                s1 = sheets["Summary"]
                expected_s1 = {
                    "B5": ("COUNTA('Procurement BOM (80)'!A2:A81)", Decimal(expected_lines)),
                    "B6": ("SUM('Procurement BOM (80)'!D2:D81)", Decimal(expected_placements)),
                    "B7": ("SUM('Procurement BOM (80)'!G2:G81)", a5),
                    "B8": ("SUM('Procurement BOM (80)'!I2:I81)", o5),
                    "B9": ("SUM('Procurement BOM (80)'!H2:H81)", a100),
                    "B10": ("SUM('Procurement BOM (80)'!J2:J81)", o100),
                }
                for cell, (exp_f, exp_v) in expected_s1.items():
                    got_v, got_f = s1.get(cell, ("", None))
                    if got_f != exp_f:
                        errors.append(f"BOM.xlsx Summary!{cell} formula {got_f!r} != {exp_f!r}")
                    if not dec_eq(got_v, exp_v):
                        errors.append(f"BOM.xlsx Summary!{cell} cached value {got_v!r} != {exp_v}")

                s2 = sheets["Procurement BOM (80)"]
                expected_s2_totals = {
                    "D82": ("SUM(D2:D81)", Decimal(expected_placements)),
                    "G82": ("SUM(G2:G81)", a5),
                    "H82": ("SUM(H2:H81)", a100),
                    "I82": ("SUM(I2:I81)", o5),
                    "J82": ("SUM(J2:J81)", o100),
                }
                for cell, (exp_f, exp_v) in expected_s2_totals.items():
                    got_v, got_f = s2.get(cell, ("", None))
                    if got_f != exp_f:
                        errors.append(f"BOM.xlsx Procurement!{cell} formula {got_f!r} != {exp_f!r}")
                    if not dec_eq(got_v, exp_v):
                        errors.append(f"BOM.xlsx Procurement!{cell} cached value {got_v!r} != {exp_v}")

                s2_refs: set[str] = set()
                for rnum in range(2, 2 + expected_lines):
                    mpn = s2.get(f"A{rnum}", ("", None))[0]
                    ref_key = s2.get(f"C{rnum}", ("", None))[0]
                    qty = s2.get(f"D{rnum}", ("", None))[0]
                    g_val = s2.get(f"G{rnum}", ("", None))[0]
                    i_val = s2.get(f"I{rnum}", ("", None))[0]
                    s2_refs.add(ref_key)
                    line = lock_by_refs.get(ref_key)
                    if line is None or mpn != line["mpn"] or not dec_eq(qty, line["qty_per_board"]) \
                       or not dec_eq(g_val, line["tier_amortized_per_board"]["5"]) \
                       or not dec_eq(i_val, line["tier_cash_outlay"]["5"]):
                        errors.append(f"BOM.xlsx Procurement row {rnum} ({ref_key}) mismatches bom.lock.json")
                if s2_refs != set(lock_by_refs.keys()):
                    errors.append("BOM.xlsx Procurement RefDes set mismatch vs bom.lock.json")

                # Verify CPL sheet row-by-row
                s3 = sheets["Placements CPL (213)"]
                cpl_by_ref = {r["refdes"]: r for r in cpl_rows}
                s3_refs: set[str] = set()
                for rnum in range(2, 2 + len(cpl_rows)):
                    ref = s3.get(f"A{rnum}", ("", None))[0]
                    mpn = s3.get(f"B{rnum}", ("", None))[0]
                    mx = s3.get(f"G{rnum}", ("", None))[0]
                    my = s3.get(f"H{rnum}", ("", None))[0]
                    side = s3.get(f"J{rnum}", ("", None))[0]
                    s3_refs.add(ref)
                    cr = cpl_by_ref.get(ref)
                    if cr is None or mpn != cr["mpn"] or side != cr["side"] \
                       or not dec_eq(mx, cr["mid_x_mm"], Decimal("0.01")) \
                       or not dec_eq(my, cr["mid_y_mm"], Decimal("0.01")):
                        errors.append(f"BOM.xlsx CPL row {rnum} ({ref}) mismatches cpl-manifest-rows.json")
                if s3_refs != set(cpl_by_ref.keys()):
                    errors.append("BOM.xlsx CPL RefDes set mismatch vs cpl-manifest-rows.json")

                # Verify Track A strings present in Summary / Stock Cliffs
                s1_blob = " ".join(v for v, _ in s1.values())
                s4_blob = " ".join(v for v, _ in sheets["Stock Cliffs & Risks"].values())
                for tok in ("2026-12-22T04:19:13Z", "2026-12-22T04:20:56Z"):
                    if tok not in s1_blob:
                        errors.append(f"BOM.xlsx Summary missing Track A timestamp {tok}")
                for tok in ("LCSC_ONLY_VERIFY_AT_PO_CHECKOUT", "DIGIKEY_IN_STOCK"):
                    if tok not in s4_blob:
                        errors.append(f"BOM.xlsx Stock Cliffs missing live status {tok}")

            if check_repo_hygiene.scan_text("BOM.xlsx::docProps/core.xml", core_xml):
                errors.append("BOM.xlsx docProps/core.xml contains hygiene hit")
        except Exception as exc:
            errors.append(f"BOM.xlsx parse/ZIP error: {exc}")

    # BOM.md exact totals
    bom_md_path = pack_root / "ee-pack" / "bom" / "BOM.md"
    if bom_md_path.is_file():
        bmd = bom_md_path.read_text(encoding="utf-8")
        for tok in (f"${a5:.5f}", f"${o5:,.5f}", f"${a100:.5f}", f"${o100:,.5f}", "partial", "80", "213", "live-supply-refresh.json"):
            if tok not in bmd:
                errors.append(f"BOM.md missing expected exact value: {tok}")

    # ibom.html offline + JSON payload parity vs CPL & bom.lock
    ibom_path = pack_root / "ee-pack" / "bom" / "ibom.html"
    if ibom_path.is_file():
        ibom = ibom_path.read_text(encoding="utf-8")
        ext_urls = re.findall(r"https?://[^\s\"'<>]+", ibom, re.I)
        if ext_urls:
            errors.append(f"ibom.html must be 100% offline; found {len(ext_urls)} external URLs: {ext_urls[:3]}")
        m_data = re.search(r"const\s+DATA\s*=\s*(\{.*?\});\s*\n", ibom, re.S)
        if not m_data:
            errors.append("ibom.html missing parseable 'const DATA = {...};' payload")
        else:
            data = json.loads(m_data.group(1))
            parts_list = data.get("parts") or data.get("placements") or data.get("components") or []
            cpl_by_ref = {r["refdes"]: r for r in cpl_rows}
            if len(parts_list) != len(cpl_rows):
                errors.append(f"ibom.html placement count {len(parts_list)} != {len(cpl_rows)}")
            seen_ibom: set[str] = set()
            for item in parts_list:
                ref = str(item.get("ref") or item.get("refdes") or "")
                seen_ibom.add(ref)
                cr = cpl_by_ref.get(ref)
                if cr is None:
                    errors.append(f"ibom.html unknown RefDes: {ref}")
                    continue
                ix = item.get("x") if "x" in item else item.get("mid_x_mm")
                iy = item.get("y") if "y" in item else item.get("mid_y_mm")
                if not dec_eq(ix, cr["mid_x_mm"], Decimal("0.01")) or not dec_eq(iy, cr["mid_y_mm"], Decimal("0.01")):
                    errors.append(f"ibom.html coordinate mismatch for {ref}")
                if item.get("mpn") and item["mpn"] != cr["mpn"]:
                    errors.append(f"ibom.html MPN mismatch for {ref}: {item['mpn']} != {cr['mpn']}")
                if item.get("side"):
                    norm_side = {"F": "top", "B": "bottom"}.get(item["side"], item["side"])
                    if norm_side != cr["side"]:
                        errors.append(f"ibom.html side mismatch for {ref}: {item['side']} != {cr['side']}")
            if seen_ibom != set(cpl_by_ref.keys()):
                errors.append("ibom.html RefDes set mismatch vs cpl-manifest-rows.json")


def verify_ee_checklist_and_bringup(pack_root: Path, errors: list[str]) -> None:
    netlist = json.loads(NETLIST_SPEC_PATH.read_text(encoding="utf-8"))
    ballmap = json.loads(BALLMAP_PATH.read_text(encoding="utf-8"))
    dc_ir = json.loads(DC_IR_PATH.read_text(encoding="utf-8"))
    bm_by_id = {b["ball_id"]: b for b in ballmap["balls"]}
    u1 = next(c for c in netlist["components"] if c["refdes"] == "U1")
    u1_pins = u1["pins"]
    prelim = [p for p in u1_pins if p.get("pin_status") == "PRELIMINARY_PINOUT_PENDING_FULL_BSDL"]
    if not prelim:
        errors.append("netlist-spec.json U1 has 0 PRELIMINARY_PINOUT_PENDING_FULL_BSDL pins")

    cl_path = pack_root / "ee-pack" / "EE-SIGNOFF-CHECKLIST.md"
    if cl_path.is_file():
        text = cl_path.read_text(encoding="utf-8")

        # Strict forgery resistance (P1-3): ZERO checked boxes anywhere in unsigned checklist
        if re.search(r"\[[xX]\]", text):
            errors.append("EE-SIGNOFF-CHECKLIST.md contains checked box [x]/[X] (forged approval/disposition)")

        # Require exact count == 1 for each Gate 1 row (#1-#5, #9) with blank reviewer/date/sig fields
        for num in (1, 2, 3, 4, 5, 9):
            matches = re.findall(rf"^\|\s*\*\*`#{num}`\*\*.*$", text, re.M)
            if len(matches) != 1:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md expected exactly 1 row for #{num}, got {len(matches)}")
                continue
            row = matches[0]
            if "[ ] OPEN" not in row:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md row #{num} must remain '[ ] OPEN'")
            cols = [c.strip() for c in row.strip("|").split("|")]
            if len(cols) < 6 or not re.fullmatch(r"`_+`", cols[3]) or not re.fullmatch(r"`_+-_+-_+`", cols[4]) or not re.fullmatch(r"`_+`", cols[5]):
                errors.append(f"EE-SIGNOFF-CHECKLIST.md row #{num} reviewer/date/signature fields not blank: {cols[3:6]}")

        # Final Fabrication Release Disposition fields must remain blank and unchecked
        for label in ("Lead Blind EE Reviewer", "Engineering License / Affiliation", "Review Date", "Signature"):
            m_disp = re.search(rf"^- \*\*{re.escape(label)}:\*\*\s*(.+)$", text, re.M)
            if not m_disp or not re.fullmatch(r"`[_-]+`", m_disp.group(1).strip()):
                errors.append(f"EE-SIGNOFF-CHECKLIST.md final disposition field '{label}' is missing or populated")
        m_dline = re.search(r"^- \*\*Disposition:\*\*\s*(.+)$", text, re.M)
        if not m_dline or m_dline.group(1).count("[ ]") != 3:
            errors.append("EE-SIGNOFF-CHECKLIST.md final Disposition line must have exactly 3 unchecked '[ ]' options")

        # Row-by-row parity on Section 2A (26 prelim) & Section 2B (170 wired)
        row_2a_re = re.compile(r"^\|\s*\d+\s*\|\s*\*\*`([^`]+)`\*\*\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`\[ \]`\s*\|$", re.M)
        got_2a = {m.group(1): (m.group(2), m.group(3), m.group(4)) for m in row_2a_re.finditer(text)}
        exp_2a = {p["pin_id"]: (bm_by_id[p["pin_id"]]["pin_name"], p["net"], p["pin_status"]) for p in prelim}
        if got_2a != exp_2a:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 2A mismatch vs netlist/ballmap (got={len(got_2a)}, exp={len(exp_2a)})")

        row_2b_re = re.compile(r"^\|\s*\d+\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|$", re.M)
        got_2b = {m.group(1): (m.group(2), m.group(3), m.group(4), m.group(5)) for m in row_2b_re.finditer(text)}
        exp_2b = {
            p["pin_id"]: (bm_by_id[p["pin_id"]]["pin_name"], bm_by_id[p["pin_id"]]["classification"], p["net"], p["pin_status"])
            for p in u1_pins
        }
        if got_2b != exp_2b:
            diffs = [k for k in set(got_2b) | set(exp_2b) if got_2b.get(k) != exp_2b.get(k)]
            errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 2B mismatch vs netlist/ballmap ({len(diffs)} diffs, e.g. {diffs[:3]})")

        # FU-009 & populated JEITA R35/R36 checks
        for tok in ("AN37", "AN38", "RK3588S2", "PERMANENTLY BLOCKED", "R35", "5.23 kΩ", "R36", "30.1 kΩ", "already populated"):
            if tok not in text:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md missing required token: {tok}")

        # Section 5 DC-IR row-by-row parity
        ir_re = re.compile(
            r"^\|\s*\*\*`(RS\d+)`\*\*\s*/\s*`([^`]+)`[^|]*\|\s*`([^`]+)`[^|]*\|\s*`([0-9.]+)\s*mΩ`\s*\|\s*`([0-9.]+)\s*mΩ`\s*\|\s*`([0-9.]+)\s*mΩ`\s*\|\s*\*\*`([0-9.]+)\s*mΩ`\*\*",
            re.M,
        )
        got_ir = {m.group(1): (m.group(2), m.group(3), Decimal(m.group(4)), Decimal(m.group(5)), Decimal(m.group(6)), Decimal(m.group(7))) for m in ir_re.finditer(text)}
        exp_ir = {
            p["shunt"]: (
                p["ina"],
                p["rail"],
                Decimal(str(p["leg_pre"]["r_mohm"])),
                Decimal(str(p["leg_post"]["r_mohm"])),
                Decimal(str(p["r_gnd_return_mohm"])),
                Decimal(str(p["r_pcb_total_mohm"])),
            )
            for p in dc_ir["paths"]
        }
        if got_ir != exp_ir:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 5 DC-IR table mismatch vs pcb-dc-ir-report.json: got={list(got_ir)} exp={list(exp_ir)}")

    # BRINGUP.md netlist accuracy checks (Codex P1-2, P2-1, P2-2)
    bu_path = pack_root / "ee-pack" / "BRINGUP.md"
    if bu_path.is_file():
        bu = bu_path.read_text(encoding="utf-8")
        for req in (
            "BLOCKED ON REV A.2 NETLIST",
            "AY10`/`AY11",
            "U37.3 direct on U36_RESET_N",
            "U13_ON_RC",
            "TP11` (`VDD_CAM_1V8` only)",
            "J4.15` (`VDD_CAM_2V8`)",
            "J4.16` (`VDD_CAM_1V8`",
            "J4.17` (`VDD_CAM_1V2`)",
            "8 GB total",
        ):
            if req not in bu:
                errors.append(f"BRINGUP.md missing required technical constraint/correction: {req}")
        for forbidden in ("U13.ON & U37./MR", "confirm `RK3588S` enumerates as Rockchip MaskROM", "to `U3` SWD header and flash"):
            if forbidden in bu:
                errors.append(f"BRINGUP.md contains stale/impossible Rev A.2 instruction: {forbidden!r}")


def verify_track_a_and_ram(pack_root: Path, errors: list[str]) -> None:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    dram = derive_carrier_dram()
    supply_path = pack_root / "ee-pack" / "live-supply-refresh.json"
    if supply_path.is_file():
        supply = json.loads(supply_path.read_text(encoding="utf-8"))
        if supply.get("source_bom_lock_sha256") != sha256_file(BOM_LOCK_PATH):
            errors.append("live-supply-refresh.json source_bom_lock_sha256 != bom.lock.json SHA-256")
        skus = supply.get("skus") or []
        if len(skus) != 15:
            errors.append(f"live-supply-refresh.json expected 15 SKUs, got {len(skus)}")
        if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", str(supply.get("refreshed_at_utc", ""))):
            errors.append(f"live-supply-refresh.json invalid refreshed_at_utc: {supply.get('refreshed_at_utc')!r}")
        if "upgrade_candidates" not in str(supply.get("lpddr4x_alternates_scope", "")):
            errors.append("live-supply-refresh.json missing lpddr4x_alternates_scope marking 64 Gbit parts as upgrade candidates")
        lock_by_mpn = {l["mpn"]: l for l in bom_lock["lines"]}
        for s in skus:
            line = lock_by_mpn.get(s.get("mpn", ""))
            if line is None:
                errors.append(f"live-supply-refresh.json unknown MPN: {s.get('mpn')}")
                continue
            snap = s.get("bom_lock_snapshot") or {}
            t5 = line["tier_allocations"]["5"]
            if snap.get("distributor_sku") != t5.get("distributor_sku") or snap.get("stock_qty") != t5.get("stock_qty"):
                errors.append(f"live-supply-refresh.json snapshot mismatch for {s.get('mpn')}")
            if s.get("mpn") == dram["mpn"]:
                if f"{dram['total_gb']} GB" not in str(s.get("role", "")) or "16 GB" in str(s.get("role", "")):
                    errors.append(f"live-supply-refresh.json U21/U22 role misstates carrier RAM: {s.get('role')!r}")

    solvers_path = pack_root / "ee-pack" / "remote-solver-proofs.json"
    if solvers_path.is_file():
        solvers = json.loads(solvers_path.read_text(encoding="utf-8"))
        img_lock = json.loads(IMAGE_LOCK_PATH.read_text(encoding="utf-8"))
        if solvers.get("smoke_remote_pass") is not True:
            errors.append("remote-solver-proofs.json smoke_remote_pass != True")
        if solvers.get("image_lock_digest") != img_lock.get("image_id_sha256"):
            errors.append("remote-solver-proofs.json image_lock_digest != solvers/IMAGE_LOCK.json")
        backends = solvers.get("backends") or {}
        expected_carrier = {"ngspice", "ElmerSolver", "dtc+qemu+renode"}
        if set(backends.keys()) != (expected_carrier | {"openEMS"}):
            errors.append(f"remote-solver-proofs.json unexpected backend keys: {sorted(backends.keys())}")
        for name in expected_carrier:
            b = backends.get(name) or {}
            if not str(b.get("fixture", "")).startswith("designs/phase4a-carrier/"):
                errors.append(f"remote-solver-proofs.json carrier backend {name} fixture not under designs/phase4a-carrier/")
            if b.get("exit_code") != 0 or b.get("ok") is not True or b.get("strict_failed") is not False or (b.get("summary") or {}).get("errors") != 0:
                errors.append(f"remote-solver-proofs.json carrier backend {name} did not cleanly PASS")
        oe = backends.get("openEMS") or {}
        if oe.get("fixture") != "examples/sample-electrical-intent.json" or oe.get("exit_code") != 3:
            errors.append("remote-solver-proofs.json openEMS must record reference fixture exit_code=3 exception")


def _check_no_16gb_carrier_claim(label: str, text: str, errors: list[str]) -> None:
    if re.search(r"x2\s*=\s*16\s*GB|2\s*[x×]\s*8\s*GB|16\s*GB\s+dual-?ch(?:annel)?\s+LPDDR4X\s*\(?\s*U21/U22", text, re.I):
        errors.append(f"{label} overstates carrier LPDDR4X capacity as 16 GB (actual: 8 GB = 2x 4 GB)")
    if re.search(r"pairs an 8-core Rockchip RK3588S and 16 GB\b", text, re.I):
        errors.append(f"{label} states 16 GB LPDDR4X unqualified (must distinguish 8 GB carrier vs 16 GB EVT1 target)")


def verify_leadership_and_pdfs(pack_root: Path, errors: list[str]) -> None:
    actual_bom_lock_sha = sha256_file(BOM_LOCK_PATH)

    # Check MARKETING-KIT.md
    mk_path = pack_root / "leadership-pack" / "MARKETING-KIT.md"
    if mk_path.is_file():
        mk = mk_path.read_text(encoding="utf-8")
        if "## Declined Claims & Unlock Evidence" not in mk:
            errors.append("MARKETING-KIT.md missing '## Declined Claims & Unlock Evidence'")
        if "concept render" not in mk.lower() or "not photograph" not in mk.lower():
            errors.append("MARKETING-KIT.md missing explicit CAD-grounded concept-render disclosure")
        if "Copywriting Diagnosis" in mk or "Situation A" in mk:
            errors.append("MARKETING-KIT.md retains internal authoring heading ('Copywriting Diagnosis' / 'Situation A')")
        for rule_id, pat in lead_gen.BANNED_COPY_PATTERNS:
            hits = list(pat.finditer(mk))
            if hits:
                errors.append(f"MARKETING-KIT.md AI-tell [{rule_id}]: {hits[0].group(0)!r}")
        _check_no_16gb_carrier_claim("MARKETING-KIT.md", mk, errors)
        if "8 GB" not in mk:
            errors.append("MARKETING-KIT.md missing 8 GB carrier RAM fact")

    # Check DESIGN-BRIEF.md + unsigned leadership sign-off
    brief_md_path = pack_root / "leadership-pack" / "DESIGN-BRIEF.md"
    if brief_md_path.is_file():
        bmd = brief_md_path.read_text(encoding="utf-8")
        for tok in ("concept render", "not photographs", "partial", "GO", "HOLD", "NO-GO", "2026-12-22T04:19:13Z", "2026-12-22T04:20:56Z", "pcb-3d-iso.png", "8 GB", "3/3 carrier-fixture"):
            if tok.lower() not in bmd.lower():
                errors.append(f"DESIGN-BRIEF.md missing required token: {tok}")
        if re.search(r"\[[xX]\]", bmd):
            errors.append("DESIGN-BRIEF.md contains checked box [x]/[X] (forged leadership sign-off)")
        for m in re.finditer(r"bom\.lock\.json`?\s+`?sha256:([0-9a-f]+)", bmd, re.I):
            if not actual_bom_lock_sha.startswith(m.group(1).lower()):
                errors.append(f"DESIGN-BRIEF.md bom.lock.json sha256:{m.group(1)} does not match actual {actual_bom_lock_sha[:12]}…")
        _check_no_16gb_carrier_claim("DESIGN-BRIEF.md", bmd, errors)

    # PDF page counts + extracted text checks
    pdf_expectations: tuple[tuple[str, int, int], ...] = (
        ("leadership-pack/DESIGN-BRIEF.pdf", 5, 6),
        ("leadership-pack/ONE-PAGER.pdf", 1, 1),
        ("ee-pack/schematic/openphone-v1-phase4a-schematic.pdf", 1, 50),
        ("ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf", 1, 1),
        ("ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf", 1, 1),
        ("ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf", 8, 8),
    )
    for rel, pmin, pmax in pdf_expectations:
        fp = pack_root / rel
        if not fp.is_file():
            continue
        try:
            pages = count_pdf_pages(fp.read_bytes())
        except ValueError as exc:
            errors.append(f"{rel}: invalid PDF ({exc})")
            continue
        if not (pmin <= pages <= pmax):
            errors.append(f"{rel}: page count {pages} outside expected [{pmin}, {pmax}]")

    # Extracted text verification on DESIGN-BRIEF.pdf & ONE-PAGER.pdf (Opus P1-1, P2-1, P2-2, Codex P1-1)
    for rel in ("leadership-pack/DESIGN-BRIEF.pdf", "leadership-pack/ONE-PAGER.pdf"):
        fp = pack_root / rel
        if not fp.is_file():
            continue
        txt = extract_pdf_text(fp)
        flat = re.sub(r"\s+", " ", txt)
        _check_no_16gb_carrier_claim(rel, flat, errors)
        if "8 GB" not in flat:
            errors.append(f"{rel} extracted text missing 8 GB carrier RAM")
        if re.search(r"\[[xX]\]", txt):
            errors.append(f"{rel} extracted text contains checked box [x]/[X]")
        if re.search(r"\bruns?\s+directly\s+on\s+bare\s+silicon\b", flat, re.I):
            errors.append(f"{rel} contains unbuilt present-tense runtime claim ('runs directly on bare silicon')")
        for m in re.finditer(r"\bat\s+(?:<=|≤)\s*\d+\s*[µu]A\b", flat, re.I):
            ctx = flat[max(0, m.start() - 40):m.end() + 40].lower()
            if not any(q in ctx for q in ("engineered", "target", "limit", "budget", "verify", "bench-verified")):
                errors.append(f"{rel} states leakage as measured fact without qualifier: {m.group(0)!r}")
        for m in re.finditer(r"bom\.lock\.json\s+sha256:([0-9a-f]+)", flat, re.I):
            if not actual_bom_lock_sha.startswith(m.group(1).lower()):
                errors.append(f"{rel} bom.lock.json sha256:{m.group(1)} does not match actual {actual_bom_lock_sha[:12]}…")
        if "DESIGN-BRIEF.pdf" in rel and re.search(r"PASS\s*[—-]\s*4\s+backend", flat, re.I):
            errors.append(f"{rel} falsely labels 4 backends including openEMS exit-3 as PASS")

    # Check chart SVG RAM label
    ladder = pack_root / "leadership-pack" / "charts" / "bom-cost-ladder.svg"
    if ladder.is_file():
        lsvg = ladder.read_text(encoding="utf-8")
        _check_no_16gb_carrier_claim("bom-cost-ladder.svg", lsvg, errors)
        if "8 GB LPDDR4X" not in lsvg:
            errors.append("bom-cost-ladder.svg missing '8 GB LPDDR4X' carrier label")


def run_all_checks(pack_root: Path) -> list[str]:
    errors: list[str] = []
    expected_set = set(REQUIRED_FILES) | {"GATE1-INDEX.md"}
    if not pack_root.is_dir():
        return [f"missing directory: {pack_root}"]
    actual_set = {fp.relative_to(pack_root).as_posix() for fp in pack_root.rglob("*") if fp.is_file()}
    for rel in sorted(expected_set - actual_set):
        errors.append(f"missing required file: {rel}")
    for rel in sorted(actual_set - expected_set):
        errors.append(f"unexpected unlisted file in gate1-review-pack: {rel}")
    for rel in sorted(actual_set):
        if (pack_root / rel).stat().st_size == 0:
            errors.append(f"empty file: {rel}")

    verify_index_manifest(pack_root, errors)
    verify_bom_suite(pack_root, errors)
    verify_ee_checklist_and_bringup(pack_root, errors)
    verify_track_a_and_ram(pack_root, errors)
    verify_leadership_and_pdfs(pack_root, errors)

    hygiene_hits: list[str] = []
    for rel in sorted(actual_set):
        hygiene_hits.extend(scan_hygiene_deep(pack_root / rel, rel))
    if hygiene_hits:
        errors.append(f"deep hygiene scan found {len(hygiene_hits)} hit(s): {hygiene_hits[:5]}")
    return errors


def _write_reindexed(tmp_pack: Path) -> None:
    (tmp_pack / "GATE1-INDEX.md").write_text(generate_index_markdown(tmp_pack), encoding="utf-8")


def _replace_xlsx_member_str(xlsx_path: Path, member: str, fn: Callable[[str], str]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(xlsx_path, "r") as zin, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == member:
                data = fn(data.decode("utf-8")).encode("utf-8")
            zout.writestr(item, data)
    xlsx_path.write_bytes(buf.getvalue())


def run_self_test() -> int:
    base_errs = run_all_checks(PACK_ROOT)
    if base_errs:
        print(f"[FAIL] --self-test aborted: live pack is not green: {base_errs}", file=sys.stderr)
        return 1

    mutations: list[tuple[str, Callable[[Path], None], str]] = []

    def m_csv_price(p: Path) -> None:
        fp = p / "ee-pack/bom/BOM.csv"
        fp.write_text(fp.read_text("utf-8").replace("54.7131", "99.9999", 1), "utf-8")
    mutations.append(("bom_csv_u1_price_tamper", m_csv_price, "BOM.csv"))

    def m_xlsx_sum(p: Path) -> None:
        _replace_xlsx_member_str(
            p / "ee-pack/bom/BOM.xlsx",
            "xl/worksheets/sheet1.xml",
            lambda s: s.replace("SUM('Procurement BOM (80)'!G2:G81)", "SUM('Procurement BOM (80)'!G2:G80)", 1),
        )
    mutations.append(("bom_xlsx_sum_range_tamper", m_xlsx_sum, "BOM.xlsx"))

    def m_bom_md_outlay(p: Path) -> None:
        fp = p / "ee-pack/bom/BOM.md"
        fp.write_text(fp.read_text("utf-8").replace("$12,050.68390", "$1,050.68390", 1), "utf-8")
    mutations.append(("bom_md_outlay_tamper", m_bom_md_outlay, "BOM.md"))

    def m_ibom_coord(p: Path) -> None:
        fp = p / "ee-pack/bom/ibom.html"
        txt = fp.read_text("utf-8")
        txt = re.sub(r'("ref":"U1"[^}]*"x":)-?[0-9.]+', r"\g<1>99.99", txt, count=1)
        fp.write_text(txt, "utf-8")
    mutations.append(("ibom_u1_coord_tamper", m_ibom_coord, "ibom.html"))

    def m_an37(p: Path) -> None:
        fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
        fp.write_text(fp.read_text("utf-8").replace("`AN37` | `VSS_498` | `ground` | `GND`", "`AN37` | `VSS_498` | `ground` | `MIPI_CLK`", 1), "utf-8")
    mutations.append(("checklist_an37_tamper", m_an37, "Section 2B mismatch"))

    def m_forge_disp(p: Path) -> None:
        fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
        fp.write_text(fp.read_text("utf-8").replace("[ ] APPROVED FOR REV A.2 FAB", "[x] APPROVED FOR REV A.2 FAB", 1), "utf-8")
    mutations.append(("checklist_forge_final_disposition", m_forge_disp, "checked box"))

    def m_dup_row1(p: Path) -> None:
        fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
        txt = fp.read_text("utf-8")
        m = re.search(r"^\|\s*\*\*`#1`\*\*.*$", txt, re.M)
        assert m
        fp.write_text(txt.replace(m.group(0), m.group(0) + "\n" + m.group(0), 1), "utf-8")
    mutations.append(("checklist_duplicate_row_1", m_dup_row1, "expected exactly 1 row for #1"))

    def m_sig_filled(p: Path) -> None:
        fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
        fp.write_text(fp.read_text("utf-8").replace("- **Lead Blind EE Reviewer:** `________________________________________`", "- **Lead Blind EE Reviewer:** `J. Doe`", 1), "utf-8")
    mutations.append(("checklist_populated_reviewer", m_sig_filled, "Lead Blind EE Reviewer"))

    def m_forge_lead(p: Path) -> None:
        fp = p / "leadership-pack/DESIGN-BRIEF.md"
        fp.write_text(fp.read_text("utf-8").replace("[ ] GO  [ ] HOLD  [ ] NO-GO", "[x] GO  [ ] HOLD  [ ] NO-GO", 1), "utf-8")
    mutations.append(("design_brief_forge_go", m_forge_lead, "checked box"))

    def m_16gb_supply(p: Path) -> None:
        fp = p / "ee-pack/live-supply-refresh.json"
        d = json.loads(fp.read_text("utf-8"))
        for s in d["skus"]:
            if s["mpn"] == "H9HCNNNCPMMLXR-NEE":
                s["role"] = "8 GB LPDDR4X-4266 RAM (x2 = 16 GB, 200-FBGA)"
        fp.write_text(json.dumps(d, indent=2), "utf-8")
    mutations.append(("supply_16gb_carrier_claim", m_16gb_supply, "misstates carrier RAM"))

    def m_16gb_brief(p: Path) -> None:
        fp = p / "leadership-pack/DESIGN-BRIEF.md"
        fp.write_text(fp.read_text("utf-8") + "\nCarrier uses 16 GB dual-channel LPDDR4X (U21/U22).\n", "utf-8")
    mutations.append(("brief_16gb_carrier_claim", m_16gb_brief, "overstates carrier LPDDR4X"))

    def m_ngspice_fail(p: Path) -> None:
        fp = p / "ee-pack/remote-solver-proofs.json"
        d = json.loads(fp.read_text("utf-8"))
        d["backends"]["ngspice"]["ok"] = False
        fp.write_text(json.dumps(d, indent=2), "utf-8")
    mutations.append(("solver_ngspice_ok_false", m_ngspice_fail, "ngspice did not cleanly PASS"))

    def m_cred_raw_pdf(p: Path) -> None:
        fp = p / "leadership-pack/ONE-PAGER.pdf"
        tok = "Authoriz" + "ation: Bear" + "er " + "SYNTH" + "ETICTESTTOKEN9999"
        fp.write_bytes(fp.read_bytes() + f"\n% {tok}\n".encode("ascii"))
    mutations.append(("pdf_raw_bearer_cred", m_cred_raw_pdf, "credential_pattern"))

    def m_cred_zlib_pdf(p: Path) -> None:
        fp = p / "leadership-pack/ONE-PAGER.pdf"
        tok = "api_" + "key=" + "SYNTH" + "ETICAPIKEY123456"
        comp = zlib.compress(f"{tok}\n".encode("ascii"))
        fp.write_bytes(fp.read_bytes() + b"\n999 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + comp + b"\nendstream\nendobj\n")
    mutations.append(("pdf_compressed_api_key_cred", m_cred_zlib_pdf, "credential_pattern"))

    def m_cred_xlsx(p: Path) -> None:
        tok = "client_" + "secret=" + "SYNTH" + "ETICSECRET12345"
        _replace_xlsx_member_str(
            p / "ee-pack/bom/BOM.xlsx",
            "docProps/app.xml",
            lambda s: s.replace("</Properties>", f"<Notes>{tok}</Notes></Properties>"),
        )
    mutations.append(("xlsx_xml_client_secret_cred", m_cred_xlsx, "credential_pattern"))

    def m_ai_tell_mk(p: Path) -> None:
        fp = p / "leadership-pack/MARKETING-KIT.md"
        fp.write_text(fp.read_text("utf-8") + "\nIt's not a phone, it's a platform!\n", "utf-8")
    mutations.append(("marketing_kit_ai_tell", m_ai_tell_mk, "AI-tell"))

    failures: list[str] = []
    for name, fn, expected_substr in mutations:
        with tempfile.TemporaryDirectory(prefix="gate1-selftest.") as tmp:
            tmp_pack = Path(tmp) / "gate1-review-pack"
            shutil.copytree(PACK_ROOT, tmp_pack)
            fn(tmp_pack)
            _write_reindexed(tmp_pack)  # Reindex so stale SHA-256 can NEVER mask missing parity checks!
            errs = run_all_checks(tmp_pack)
            if not errs:
                failures.append(f"{name}: unexpectedly PASSED after reindex")
            elif not any(expected_substr in e for e in errs):
                failures.append(f"{name}: failed for wrong reason (expected {expected_substr!r}): {errs}")
            elif "cred" in name and any("SYNTHETIC" in e for e in errs):
                failures.append(f"{name}: diagnostic failed to redact synthetic secret: {errs}")
            else:
                print(f"  [PASS negative] {name}: {errs[0][:110]}")

    if failures:
        print(f"[FAIL] Gate 1 --self-test failed ({len(failures)}):", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        return 1

    print(f"[PASS] check_gate1_review_pack.py --self-test ({len(mutations)}/{len(mutations)} reindexed mutations caught)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify (or index) Phase 4 Exit / Gate 1 Review Pack.")
    parser.add_argument("--write-index", action="store_true", help="Regenerate GATE1-INDEX.md before checking.")
    parser.add_argument("--self-test", action="store_true", help="Run reindexed negative mutation suite.")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    if args.write_index:
        INDEX_PATH.write_text(generate_index_markdown(PACK_ROOT), encoding="utf-8")
        print(f"[gate1-check] Wrote {INDEX_PATH.relative_to(REPO_ROOT)}")

    errors = run_all_checks(PACK_ROOT)
    if errors:
        print(f"[FAIL] Gate 1 Review Pack check failed ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Gate 1 Review Pack verified ({len(REQUIRED_FILES)} deliverables + GATE1-INDEX.md, "
        f"SHA-256 exact, full BOM/XLSX/iBOM/U1/DC-IR/BRINGUP parity, #1-#5/#9 strictly OPEN, "
        f"8 GB carrier RAM consistent, PDF claims & AI-tells clean, deep binary+text hygiene clean)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
