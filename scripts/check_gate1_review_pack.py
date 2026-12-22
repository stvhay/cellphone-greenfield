#!/usr/bin/env python3
"""Deterministic index generator & verifier for Phase 4 Exit / Gate 1 Review Pack.

Pure Python 3 stdlib only. Supports:
  --write-index   Generate designs/phase4a-carrier/gate1-review-pack/GATE1-INDEX.md
                  with deterministic relative links, Phase 4/5 zero-PO governance
                  banner, and byte-exact SHA-256 checksums for every deliverable.
  (default)       Verify structure, SHA-256 parity, BOM/XLSX/iBOM agreement with
                  bom.lock.json, U1 ballmap & 0.3.0 DC-IR checklist parity,
                  strictly OPEN #1-#5 sign-off checkboxes, Track A supply/solver
                  provenance, marketing AI-tell/declined-claims checks, PDF page
                  counts, and deep binary+text hygiene across every artifact.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import check_repo_hygiene  # noqa: E402
import build_gate1_leadership_pack as lead_gen  # noqa: E402

CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
PACK_ROOT = CARRIER_DIR / "gate1-review-pack"
INDEX_PATH = PACK_ROOT / "GATE1-INDEX.md"

BOM_LOCK_PATH = CARRIER_DIR / "bom.lock.json"
NETLIST_SPEC_PATH = CARRIER_DIR / "rev-a-release" / "netlist-spec.json"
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
    "ee-pack/live-supply-refresh.json": "Live DigiKey v4 supply & LPDDR4X alternate JSON (ADR 0008 #9)",
    "ee-pack/live-supply-refresh.md": "Human-readable live supply refresh report",
    "ee-pack/remote-solver-proofs.json": "Sanitized x86_64 remote solver proofs (4 backends)",
    "ee-pack/BRINGUP.md": "Step-by-step Phase 5 lab bring-up runbook",
    "ee-pack/EE-SIGNOFF-CHECKLIST.md": "Blind human EE pre-fab checklist (#1–#5 OPEN) & U1 ballmap audit",
    "leadership-pack/DESIGN-BRIEF.md": "Executive design brief Markdown companion",
    "leadership-pack/DESIGN-BRIEF.pdf": "6-page Letter Executive Design Brief PDF",
    "leadership-pack/MARKETING-KIT.md": "Grounded marketing kit + Declined Claims & Unlock Evidence",
    "leadership-pack/ONE-PAGER.pdf": "1-page Letter executive product one-pager PDF",
    "leadership-pack/charts/bom-cost-ladder.svg": "Tufte SVG: @qty=5 BOM cost ladder vs EVT1 targets",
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


def count_pdf_pages(pdf_bytes: bytes) -> int:
    """Count pages in a PDF using pure stdlib (prefers /Type /Pages /Count, falls back to /Type /Page)."""
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("missing %PDF- header")
    # Collect /Type /Page (not /Pages) objects across raw and decompressed streams
    page_leaves = len(re.findall(rb"/Type\s*/Page(?!s)\b", pdf_bytes))
    counts = [int(m.group(1)) for m in re.finditer(rb"/Type\s*/Pages\b[^>]{0,400}?/Count\s+(\d+)", pdf_bytes, re.S)]
    counts += [int(m.group(1)) for m in re.finditer(rb"/Count\s+(\d+)[^>]{0,400}?/Type\s*/Pages\b", pdf_bytes, re.S)]
    if counts:
        return max(counts)
    return page_leaves


def iter_pdf_text_chunks(pdf_bytes: bytes) -> list[str]:
    """Return raw latin-1 view plus all zlib-decompressed stream payloads for hygiene checks."""
    chunks: list[str] = [pdf_bytes.decode("latin-1", errors="ignore")]
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S):
        raw = match.group(1)
        try:
            dec = zlib.decompress(raw)
        except zlib.error:
            continue
        chunks.append(dec.decode("latin-1", errors="ignore"))
    return chunks


def scan_hygiene_deep(path: Path, rel: str) -> list[str]:
    """Run check_repo_hygiene.LINE_RULES across text, STEP, SVG, HTML, PDF streams, and XLSX XML."""
    ext = path.suffix.lower()
    raw = path.read_bytes()
    findings: list[str] = []

    if ext == ".png":
        return findings

    if ext == ".pdf":
        for idx, chunk in enumerate(iter_pdf_text_chunks(raw)):
            label = rel if idx == 0 else f"{rel}::stream[{idx}]"
            findings.extend(check_repo_hygiene.scan_text(label, chunk))
        return findings

    if ext == ".xlsx":
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for member in sorted(zf.namelist()):
                if member.endswith((".xml", ".rels")):
                    text = zf.read(member).decode("utf-8", errors="replace")
                    findings.extend(check_repo_hygiene.scan_text(f"{rel}::{member}", text))
        return findings

    # Text-like formats (.md, .json, .csv, .html, .svg, .step)
    text = raw.decode("utf-8", errors="replace")
    findings.extend(check_repo_hygiene.scan_text(rel, text))
    return findings


def generate_index_markdown() -> str:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    supply = json.loads((PACK_ROOT / "ee-pack" / "live-supply-refresh.json").read_text(encoding="utf-8"))
    solvers = json.loads((PACK_ROOT / "ee-pack" / "remote-solver-proofs.json").read_text(encoding="utf-8"))
    lsum = supply["summary"]

    rows: list[str] = []
    for rel in REQUIRED_FILES:
        fp = PACK_ROOT / rel
        digest = sha256_file(fp)
        size = fp.stat().st_size
        desc = FILE_DESCRIPTIONS.get(rel, "")
        rows.append(f"| [`{rel}`]({rel}) | `{size:,}` | `{digest}` | {desc} |")

    return "\n".join(
        [
            "# Phase 4 Exit / Gate 1 Review Package Index (`openphone-v1-phase4a`, Rev A.2)",
            "",
            "> **GOVERNANCE BOUNDARY — ZERO PHASE 5 POs PLACED:** This package completes all digital/automated deliverables on the **Phase 4 Exit / Gate 1 boundary** ([ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)). **No PCB fabrication, PCBA, silicon, or bench-equipment purchase orders have been placed.** Release requires blind human electrical-engineer sign-off on items **`#1`–`#5` and `#9`** plus Leadership Go/No-Go approval.",
            "",
            "## Quick Navigation by Reviewer Audience",
            "",
            "### 1. Electrical Engineering Review Pack (`ee-pack/`)",
            "- **Start here:** [`ee-pack/EE-SIGNOFF-CHECKLIST.md`](ee-pack/EE-SIGNOFF-CHECKLIST.md) — Blind-EE pre-fab sign-off sheet (`#1`–`#5` strictly **`OPEN`**), full `170`-ball wired `U1` (`RK3588S`) audit (`26` `PRELIMINARY_PINOUT_PENDING_FULL_BSDL`, `AN37`/`AN38` = `GND`, `RK3588S2` blocked), `FU-016`–`FU-019` delta, `8L 1+N+1` stackup, `0.3.0` DC-IR proof.",
            "- **Schematic & PCB drawings:** [`schematic/openphone-v1-phase4a-schematic.pdf`](ee-pack/schematic/openphone-v1-phase4a-schematic.pdf), [`assembly-top.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf), [`assembly-bottom.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf), [`copper-layers.pdf`](ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf), [`board.step`](ee-pack/pcb/openphone-v1-phase4a-board.step), and 3D renders ([top](ee-pack/pcb/pcb-3d-top.png), [bottom](ee-pack/pcb/pcb-3d-bottom.png), [iso](ee-pack/pcb/pcb-3d-iso.png)).",
            "- **BOM & interactive placement:** [`BOM.xlsx`](ee-pack/bom/BOM.xlsx) (4 worksheets w/ `SUM` formulas), [`BOM.csv`](ee-pack/bom/BOM.csv), [`BOM.md`](ee-pack/bom/BOM.md), and offline [`ibom.html`](ee-pack/bom/ibom.html) (`0` external URLs).",
            "- **Bring-up & architecture plates:** [`BRINGUP.md`](ee-pack/BRINGUP.md), [`system-architecture.svg`](ee-pack/plates/system-architecture.svg), [`power-tree.svg`](ee-pack/plates/power-tree.svg), [`kill-switch-isolation.svg`](ee-pack/plates/kill-switch-isolation.svg).",
            f"- **Live supply & remote solver evidence:** [`live-supply-refresh.md`](ee-pack/live-supply-refresh.md) / [`.json`](ee-pack/live-supply-refresh.json) (`{supply['refreshed_at_utc']}`: `{lsum['western_digikey_in_stock_count']}/{lsum['total_critical_skus']}` DigiKey v4 live in stock, `{lsum['lcsc_only_verify_at_po_checkout_count']}` LCSC-only, Mouser key rotation needed) and [`remote-solver-proofs.json`](ee-pack/remote-solver-proofs.json) (`{solvers['verified_at_utc']}`: `smoke_remote_pass={solvers['smoke_remote_pass']}`, 4 backends).",
            "",
            "### 2. Leadership, Product Renders & Marketing Pack (`leadership-pack/`)",
            "- **Executive Brief (6 pages):** [`leadership-pack/DESIGN-BRIEF.pdf`](leadership-pack/DESIGN-BRIEF.pdf) & [`DESIGN-BRIEF.md`](leadership-pack/DESIGN-BRIEF.md) — CAD-grounded concept renders, 3D enclosure/PCB proofs, Tufte charts, 4-blob disclosure, locked BOM vs. RFQ budget ask, and blank `[ ] GO / [ ] HOLD / [ ] NO-GO` Gate 1 sign-off record.",
            "- **Marketing Kit & One-Pager (1 page):** [`leadership-pack/ONE-PAGER.pdf`](leadership-pack/ONE-PAGER.pdf) & [`MARKETING-KIT.md`](leadership-pack/MARKETING-KIT.md) — evidence-grounded positioning, FAQ, and mandatory **Declined Claims & Unlock Evidence** section.",
            "- **Renders & charts:** 4 deterministic `sculta` MCAD renders + 2 CAD-grounded studio concept renders (explicitly labeled as *not photographs of built hardware*) in [`leadership-pack/renders/`](leadership-pack/renders/) and 3 Tufte vector SVGs in [`leadership-pack/charts/`](leadership-pack/charts/).",
            "",
            "## Locked Baseline Identifiers",
            "",
            "| Field | Value |",
            "| :--- | :--- |",
            f"| Project / Revision | `{bom_lock['project_name']}` (`{bom_lock['revision']}`) |",
            f"| `bom.lock.json` SHA-256 | `{sha256_file(BOM_LOCK_PATH)}` |",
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
            "*Regenerate index via `python3 scripts/check_gate1_review_pack.py --write-index`; verify all gates via `make phase4a-gate1-check`.*",
            "",
        ]
    )


def verify_index_manifest(errors: list[str]) -> None:
    if not INDEX_PATH.is_file():
        errors.append("missing GATE1-INDEX.md")
        return

    index_text = INDEX_PATH.read_text(encoding="utf-8")
    if "ZERO PHASE 5 POs PLACED" not in index_text:
        errors.append("GATE1-INDEX.md missing explicit zero-PO governance banner")

    # Parse manifest table lines: | [`rel`](rel) | `bytes` | `sha256` | desc |
    pattern = re.compile(r"^\|\s*\[`([^`]+)`\]\([^)]+\)\s*\|\s*`([0-9,]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|", re.M)
    recorded: dict[str, tuple[int, str]] = {}
    for m in pattern.finditer(index_text):
        rel, size_s, digest = m.group(1), m.group(2), m.group(3)
        recorded[rel] = (int(size_s.replace(",", "")), digest)

    expected_set = set(REQUIRED_FILES)
    if set(recorded.keys()) != expected_set:
        missing = sorted(expected_set - set(recorded.keys()))
        extra = sorted(set(recorded.keys()) - expected_set)
        errors.append(f"GATE1-INDEX.md manifest set mismatch: missing={missing} extra={extra}")

    for rel in REQUIRED_FILES:
        fp = PACK_ROOT / rel
        if not fp.is_file():
            continue
        actual_size = fp.stat().st_size
        actual_sha = sha256_file(fp)
        if rel in recorded:
            rec_size, rec_sha = recorded[rel]
            if rec_size != actual_size or rec_sha != actual_sha:
                errors.append(
                    f"GATE1-INDEX.md checksum mismatch for {rel}: "
                    f"index=({rec_size}, {rec_sha}) actual=({actual_size}, {actual_sha})"
                )


def verify_bom_suite(errors: list[str]) -> None:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    expected_lines = len(bom_lock["lines"])
    expected_placements = sum(int(l["qty_per_board"]) for l in bom_lock["lines"])
    a5 = Decimal(str(bom_lock["tier_totals_amortized"]["5"]))
    o5 = Decimal(str(bom_lock["tier_totals_outlay"]["5"]))
    a100 = Decimal(str(bom_lock["tier_totals_amortized"]["100"]))

    # BOM.csv
    csv_path = PACK_ROOT / "ee-pack" / "bom" / "BOM.csv"
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = list(csv.DictReader(fh))
        if len(reader) != expected_lines:
            errors.append(f"BOM.csv row count {len(reader)} != {expected_lines}")
        qty_sum = sum(int(r.get("Qty") or r.get("qty_per_board") or 0) for r in reader)
        if qty_sum != expected_placements:
            errors.append(f"BOM.csv placement sum {qty_sum} != {expected_placements}")

    # BOM.xlsx
    xlsx_path = PACK_ROOT / "ee-pack" / "bom" / "BOM.xlsx"
    if xlsx_path.is_file():
        expected_sheets = [
            "Summary",
            "Procurement BOM (80)",
            "Placements CPL (213)",
            "Stock Cliffs & Risks",
        ]
        try:
            with zipfile.ZipFile(xlsx_path) as zf:
                names = zf.namelist()
                for member in names:
                    if member.endswith((".xml", ".rels")):
                        ET.fromstring(zf.read(member))
                wb = ET.fromstring(zf.read("xl/workbook.xml"))
                sheet_names = [
                    el.attrib.get("name", "")
                    for el in wb.iter()
                    if el.tag.endswith("}sheet")
                ]
                if sheet_names != expected_sheets:
                    errors.append(f"BOM.xlsx sheets {sheet_names} != {expected_sheets}")
                all_xml = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in names if n.endswith(".xml"))
                for tok in ("2026-12-22T04:19:13Z", "2026-12-22T04:20:56Z", "LCSC_ONLY_VERIFY_AT_PO_CHECKOUT", "DIGIKEY_IN_STOCK"):
                    if tok not in all_xml:
                        errors.append(f"BOM.xlsx missing integrated Track A marker: {tok}")
                core_xml = zf.read("docProps/core.xml").decode("utf-8", errors="replace")
                if check_repo_hygiene.scan_text("BOM.xlsx::docProps/core.xml", core_xml):
                    errors.append("BOM.xlsx docProps/core.xml contains hygiene hit")
        except Exception as exc:
            errors.append(f"BOM.xlsx parse/ZIP error: {exc}")

    # BOM.md
    bom_md_path = PACK_ROOT / "ee-pack" / "bom" / "BOM.md"
    if bom_md_path.is_file():
        bmd = bom_md_path.read_text(encoding="utf-8")
        for tok in (f"{a5:.5f}", f"{o5:,.5f}", f"{a100:.5f}", "partial", "80", "213", "live-supply-refresh.json"):
            if tok not in bmd:
                errors.append(f"BOM.md missing expected token: {tok}")

    # ibom.html
    ibom_path = PACK_ROOT / "ee-pack" / "bom" / "ibom.html"
    if ibom_path.is_file():
        ibom = ibom_path.read_text(encoding="utf-8")
        ext_urls = re.findall(r"https?://[^\s\"'<>]+", ibom, re.I)
        if ext_urls:
            errors.append(f"ibom.html must be 100% offline; found {len(ext_urls)} external URLs: {ext_urls[:3]}")
        if str(expected_placements) not in ibom or "U1" not in ibom:
            errors.append("ibom.html missing expected PCB placement payload")


def verify_ee_checklist(errors: list[str]) -> None:
    cl_path = PACK_ROOT / "ee-pack" / "EE-SIGNOFF-CHECKLIST.md"
    if not cl_path.is_file():
        return
    text = cl_path.read_text(encoding="utf-8")
    netlist = json.loads(NETLIST_SPEC_PATH.read_text(encoding="utf-8"))
    dc_ir = json.loads(DC_IR_PATH.read_text(encoding="utf-8"))

    u1 = next(c for c in netlist["components"] if c["refdes"] == "U1")
    u1_pins = u1["pins"]
    prelim = [p for p in u1_pins if p.get("pin_status") == "PRELIMINARY_PINOUT_PENDING_FULL_BSDL"]
    if not prelim:
        errors.append("netlist-spec.json U1 has 0 PRELIMINARY_PINOUT_PENDING_FULL_BSDL pins (unexpected schema drift)")
    if f"`{len(u1_pins)}` total wired balls" not in text:
        errors.append(f"EE-SIGNOFF-CHECKLIST.md missing exact U1 wired ball count {len(u1_pins)}")
    if f"**`{len(prelim)}`**" not in text:
        errors.append(f"EE-SIGNOFF-CHECKLIST.md missing exact U1 preliminary count {len(prelim)}")
    for p in prelim:
        bid = str(p.get("pin_id") or p.get("ball") or "")
        if f"**`{bid}`**" not in text:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md missing preliminary U1 ball {bid}")

    for guard in ("AN37", "AN38", "RK3588S2", "PERMANENTLY BLOCKED"):
        if guard not in text:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md missing FU-009 guard token {guard}")

    # Verify #1-#5 and #9 rows remain strictly [ ] OPEN (zero [x]/[X] forged sign-offs)
    for num in (1, 2, 3, 4, 5, 9):
        pat = re.compile(rf"^\|\s*\*\*`#{num}`\*\*.*$", re.M)
        m = pat.search(text)
        if not m:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md missing Gate 1 row #{num}")
            continue
        row = m.group(0)
        if "[ ] OPEN" not in row:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md row #{num} must remain '[ ] OPEN': {row[:120]}")
        if re.search(r"\[[xX]\]", row):
            errors.append(f"EE-SIGNOFF-CHECKLIST.md row #{num} has checked box (forged sign-off)")

    # Verify exact RS1-RS4 0.3.0 DC-IR values appear
    for p in dc_ir["paths"]:
        val_str = f"{p['r_pcb_total_mohm']:.3f}"
        if p["shunt"] not in text or val_str not in text:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md missing DC-IR value {p['shunt']}={val_str}")


def verify_track_a_evidence(errors: list[str]) -> None:
    supply_path = PACK_ROOT / "ee-pack" / "live-supply-refresh.json"
    if supply_path.is_file():
        supply = json.loads(supply_path.read_text(encoding="utf-8"))
        actual_bom_sha = sha256_file(BOM_LOCK_PATH)
        if supply.get("source_bom_lock_sha256") != actual_bom_sha:
            errors.append("live-supply-refresh.json source_bom_lock_sha256 != bom.lock.json SHA-256")
        if len(supply.get("skus") or []) != 15:
            errors.append(f"live-supply-refresh.json expected 15 SKUs, got {len(supply.get('skus') or [])}")
        if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", str(supply.get("refreshed_at_utc", ""))):
            errors.append(f"live-supply-refresh.json invalid refreshed_at_utc: {supply.get('refreshed_at_utc')!r}")

    solvers_path = PACK_ROOT / "ee-pack" / "remote-solver-proofs.json"
    if solvers_path.is_file():
        solvers = json.loads(solvers_path.read_text(encoding="utf-8"))
        img_lock = json.loads(IMAGE_LOCK_PATH.read_text(encoding="utf-8"))
        if solvers.get("smoke_remote_pass") is not True:
            errors.append("remote-solver-proofs.json smoke_remote_pass != True")
        if solvers.get("image_lock_digest") != img_lock.get("image_id_sha256"):
            errors.append("remote-solver-proofs.json image_lock_digest != solvers/IMAGE_LOCK.json")
        expected_backends = {"ngspice", "ElmerSolver", "dtc+qemu+renode", "openEMS"}
        actual_backends = set((solvers.get("backends") or {}).keys())
        if actual_backends != expected_backends:
            errors.append(f"remote-solver-proofs.json backends {sorted(actual_backends)} != {sorted(expected_backends)}")


def verify_leadership_and_pdfs(errors: list[str]) -> None:
    mk_path = PACK_ROOT / "leadership-pack" / "MARKETING-KIT.md"
    if mk_path.is_file():
        mk = mk_path.read_text(encoding="utf-8")
        if "## Declined Claims & Unlock Evidence" not in mk:
            errors.append("MARKETING-KIT.md missing '## Declined Claims & Unlock Evidence'")
        if "concept render" not in mk.lower() or "not photograph" not in mk.lower():
            errors.append("MARKETING-KIT.md missing explicit CAD-grounded concept-render disclosure")
        ai_hits = lead_gen.check_banned_copy(mk) if hasattr(lead_gen, "check_banned_copy") else []
        if not hasattr(lead_gen, "check_banned_copy"):
            for rule_id, pat in lead_gen.BANNED_COPY_PATTERNS:
                for m in pat.finditer(mk):
                    ai_hits.append(f"{rule_id}: {m.group(0)!r}")
        if ai_hits:
            errors.append(f"MARKETING-KIT.md AI-tell hits: {ai_hits[:5]}")

    brief_md_path = PACK_ROOT / "leadership-pack" / "DESIGN-BRIEF.md"
    if brief_md_path.is_file():
        bmd = brief_md_path.read_text(encoding="utf-8")
        for tok in ("concept render", "not photographs", "partial", "GO", "HOLD", "NO-GO", "2026-12-22T04:19:13Z", "2026-12-22T04:20:56Z", "pcb-3d-iso.png"):
            if tok.lower() not in bmd.lower():
                errors.append(f"DESIGN-BRIEF.md missing required token: {tok}")

    pdf_expectations: tuple[tuple[str, int, int], ...] = (
        ("leadership-pack/DESIGN-BRIEF.pdf", 5, 6),
        ("leadership-pack/ONE-PAGER.pdf", 1, 1),
        ("ee-pack/schematic/openphone-v1-phase4a-schematic.pdf", 1, 50),
        ("ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf", 1, 1),
        ("ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf", 1, 1),
        ("ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf", 8, 8),
    )
    for rel, pmin, pmax in pdf_expectations:
        fp = PACK_ROOT / rel
        if not fp.is_file():
            continue
        try:
            pages = count_pdf_pages(fp.read_bytes())
        except ValueError as exc:
            errors.append(f"{rel}: invalid PDF ({exc})")
            continue
        if not (pmin <= pages <= pmax):
            errors.append(f"{rel}: page count {pages} outside expected [{pmin}, {pmax}]")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify (or index) Phase 4 Exit / Gate 1 Review Pack.")
    parser.add_argument(
        "--write-index",
        action="store_true",
        help="Regenerate designs/phase4a-carrier/gate1-review-pack/GATE1-INDEX.md before checking.",
    )
    args = parser.parse_args()

    if args.write_index:
        INDEX_PATH.write_text(generate_index_markdown(), encoding="utf-8")
        print(f"[gate1-check] Wrote {INDEX_PATH.relative_to(REPO_ROOT)}")

    errors: list[str] = []

    # 1. File presence, non-empty, zero stray unlisted files
    expected_set = set(REQUIRED_FILES) | {"GATE1-INDEX.md"}
    actual_set: set[str] = set()
    if not PACK_ROOT.is_dir():
        print(f"[FAIL] Missing directory: {PACK_ROOT.relative_to(REPO_ROOT)}", file=sys.stderr)
        return 1
    for fp in sorted(PACK_ROOT.rglob("*")):
        if fp.is_file():
            actual_set.add(fp.relative_to(PACK_ROOT).as_posix())
    for rel in sorted(expected_set - actual_set):
        errors.append(f"missing required file: {rel}")
    for rel in sorted(actual_set - expected_set):
        errors.append(f"unexpected unlisted file in gate1-review-pack: {rel}")
    for rel in sorted(actual_set):
        fp = PACK_ROOT / rel
        if fp.stat().st_size == 0:
            errors.append(f"empty file: {rel}")

    # 2. Index SHA-256 parity
    verify_index_manifest(errors)

    # 3. BOM suite parity
    verify_bom_suite(errors)

    # 4. EE checklist U1 ballmap, DC-IR & OPEN sign-off parity
    verify_ee_checklist(errors)

    # 5. Track A supply & solver provenance
    verify_track_a_evidence(errors)

    # 6. Leadership copy, AI-tell & PDF page counts
    verify_leadership_and_pdfs(errors)

    # 7. Deep binary + text hygiene scan across every file in gate1-review-pack/
    hygiene_hits: list[str] = []
    for rel in sorted(actual_set):
        hygiene_hits.extend(scan_hygiene_deep(PACK_ROOT / rel, rel))
    if hygiene_hits:
        errors.append(f"deep hygiene scan found {len(hygiene_hits)} hit(s): {hygiene_hits[:5]}")

    if errors:
        print(f"[FAIL] Gate 1 Review Pack check failed ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Gate 1 Review Pack verified ({len(REQUIRED_FILES)} deliverables + GATE1-INDEX.md, "
        f"SHA-256 exact, BOM/U1/DC-IR parity, #1-#5 OPEN, AI-tells=0, deep binary+text hygiene clean)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
