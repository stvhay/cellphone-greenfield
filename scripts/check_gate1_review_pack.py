#!/usr/bin/env python3
"""Deterministic index generator, semantic parity verifier & negative self-test for Gate 1 Review Pack.

Pure Python 3 stdlib (+ system `pdftotext` for extracted PDF text verification). Supports:
  --write-index   Generate designs/phase4a-carrier/gate1-review-pack/GATE1-INDEX.md
                  with deterministic relative links, Phase 4/5 zero-PO governance
                  banner, and byte-exact SHA-256 checksums for every deliverable.
  --pack-root P   Verify an alternate gate1-review-pack directory (used by --self-test).
  --self-test     Copy gate1-review-pack to isolated temp dirs (in parallel), apply
                  reindexed negative mutations (each re-running index generation so
                  stale SHA-256 never masks missing semantic checks), and assert every
                  mutation fails independently — incl. full CLI stdout/stderr credential
                  redaction checks.
  (default)       Verify full file set, SHA-256 parity, complete typed BOM/XLSX/CPL/
                  BOM.md/iBOM parity vs. bom.lock.json & cpl-manifest-rows.json,
                  U1 170/26 summary + duplicate-free table parity, full 11-column
                  RS1-RS4 0.3.0 DC-IR parity, BRINGUP TP11/DC-IR/netlist constraints,
                  strictly unsigned governance (zero [x], canonical 4-row leadership
                  table, exact single EE disposition fields), normalized 8 GB (2x 4 GB)
                  carrier RAM consistency across JSON/MD/charts/PDFs, Track A live
                  supply MD+JSON reconciliation & backend-specific remote solver proofs,
                  bom.lock.json file SHA provenance, PDF claim/AI-tell checks, deep
                  binary+text hygiene, and centralized credential/URL redaction.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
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

EXPECTED_CARRIER_BACKENDS: tuple[str, ...] = ("ElmerSolver", "dtc+qemu+renode", "ngspice")
EXPECTED_SMOKE_CHECKS: tuple[str, ...] = (
    "openEMS + CSXCAD Python 3D FDTD solve",
    "scikit-rf 2.3.0",
    "gmsh 4.12.1 (.geo -> .msh2)",
    "ElmerSolver v26.2 steady-state heat solve",
    "CalculiX 2.21 (ccx)",
    "ngspice-42",
    "Renode v1.17.1",
    "freerouting-cli v2.6.0",
    "dtc 1.7.0",
    "qemu-system-aarch64 8.2.2",
)
EXPECTED_CRITICAL_MPNS: frozenset[str] = frozenset(
    {
        "RK3588S",
        "MIKROE-6559",
        "H9HCNNNCPMMLXR-NEE",
        "FEMDNN064G-C9A61",
        "STM32U575RIT6",
        "EG25GGB-MINIPCIE",
        "RK806S-5",
        "BQ25890RTWR",
        "TPS62A06DRLR",
        "LBEE5HY1MW-230",
        "MAX-M10S-00B",
        "W25Q256JWEIQ",
        "INA232BIDDFR",
        "TPS22918DBVR",
        "TPD4E05U06DQAR",
    }
)
EXPECTED_LEADERSHIP_ROLES: tuple[str, ...] = (
    "Blind Electrical Engineer (Pre-Fab `#1–#5`)",
    "Supply & Procurement Reviewer (`#9`)",
    "Security & Firmware Reviewer",
    "Program / Executive Sponsor (Budget & PO Release)",
)
EXPECTED_PDF_LEADERSHIP_ROLES: tuple[str, ...] = (
    "Blind Electrical Engineer",
    "Supply & Procurement",
    "Security & Firmware",
    "Program / Exec Sponsor",
)
EXPECTED_PDF_SIGNOFF_LINES: tuple[str, ...] = (
    "ROLE / REVIEWER NAME DECISION CONDITIONS / DATE SIGNATURE",
    "NOTES",
    "Blind Electrical Engineer",
    "Pre-Fab Items #1–#5 [ ] GO [ ] HOLD [ ] NO-GO",
    "Supply & Procurement",
    "Item #9 Live Refresh [ ] GO [ ] HOLD [ ] NO-GO",
    "Security & Firmware",
    "Blobs, RoT, Kill Switches [ ] GO [ ] HOLD [ ] NO-GO",
    "Program / Exec Sponsor",
    "Phase 5 Budget & Release [ ] GO [ ] HOLD [ ] NO-GO",
)
EXPECTED_DISPOSITION_LINE = (
    "- **Disposition:** `[ ] APPROVED FOR REV A.2 FAB`  "
    "`[ ] APPROVED WITH REV B DELTA (Section 3)`  "
    "`[ ] REJECTED — HOLD FAB`"
)
EXPECTED_INA_ADDRS: dict[str, str] = {
    "U27": "0x48",
    "U28": "0x49",
    "U30": "0x4a",
    "U31": "0x4b",
}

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
    "ee-pack/remote-solver-proofs.json": "Sanitized x86_64 solver proofs (carrier fixtures + openEMS ref liveness)",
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

_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)


def redact_diagnostic(msg: str) -> str:
    """Centralized output sanitizer: redact credentials and inline URLs from diagnostics."""
    out = check_repo_hygiene.CREDENTIAL_RE.sub("[REDACTED]", msg)
    out = _URL_RE.sub("[URL_REDACTED]", out)
    return out


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ref_sort_key(ref: str) -> tuple[str, int]:
    m_pref = re.match(r"^[A-Z]+", ref)
    m_num = re.search(r"\d+", ref)
    return (m_pref.group(0) if m_pref else ref, int(m_num.group(0)) if m_num else 0)


def _line_ref_key(line: dict[str, Any]) -> str:
    return ",".join(sorted(line["refdes"], key=_ref_sort_key))


def _expected_prov_sku(line: dict[str, Any]) -> tuple[str, str]:
    t5 = line["tier_allocations"].get("5") or {}
    t100 = line["tier_allocations"].get("100") or {}
    p5, s5 = str(t5.get("provider", "")), str(t5.get("distributor_sku", ""))
    p100, s100 = str(t100.get("provider", "")), str(t100.get("distributor_sku", ""))
    exp_prov = f"{p5} (@5) / {p100} (@100)" if (p100 and p100 != p5) else p5
    exp_sku = f"{s5} (@5) / {s100} (@100)" if (s100 and s100 != s5) else s5
    return exp_prov, exp_sku


def dec_eq(a: str | Decimal | int | float | None, b: str | Decimal | int | float | None, tol: Decimal = Decimal("0.00001")) -> bool:
    if a in ("", None) and b in ("", None):
        return True
    if a in ("", None) or b in ("", None):
        return False
    try:
        return abs(Decimal(str(a)) - Decimal(str(b))) <= tol
    except Exception:
        return False


def _normalize_md(text: str) -> str:
    """Strip inline markdown formatting (` * _), normalize × -> x, collapse horizontal spaces."""
    s = text.replace("×", "x").replace("`", "").replace("*", "")
    s = re.sub(r"(?<!\w)_+|_+(?!\w)", "", s)
    s = re.sub(r"[ \t]+", " ", s)
    return s


def _normalize_md_flat(text: str) -> str:
    return re.sub(r"\s+", " ", _normalize_md(text)).strip()


def _parse_md_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [c.strip() for c in stripped.split("|")]


def _extract_md_section_table(text: str, heading: str) -> list[list[str]] | None:
    """Return data rows (skipping header & separator) of the first table under `heading`."""
    idx = text.find(heading)
    if idx < 0:
        return None
    sub = text[idx + len(heading):]
    lines = sub.splitlines()
    table_lines: list[str] = []
    started = False
    for line in lines:
        s = line.strip()
        if started and (not s.startswith("|")):
            break
        if s.startswith("## ") or s.startswith("### "):
            if started:
                break
            continue
        if s.startswith("|"):
            started = True
            table_lines.append(s)
    if len(table_lines) < 2:
        return None
    return [_parse_md_row(ln) for ln in table_lines[2:]]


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
        raise RuntimeError(f"pdftotext failed on {pdf_path.name} (exit {proc.returncode})")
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
        raise AssertionError(f"Cannot parse DRAM density from {DRAM_TRUTH_PATH.name}")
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

    solver_desc = (
        f"Sanitized x86_64 solver proofs ({len(carrier_pass)}/{len(EXPECTED_CARRIER_BACKENDS)} "
        f"carrier PASS + {', '.join(ref_live)} ref liveness)"
        if ref_live
        else f"Sanitized x86_64 solver proofs ({len(carrier_pass)}/{len(EXPECTED_CARRIER_BACKENDS)} carrier PASS)"
    )
    rows: list[str] = []
    for rel in REQUIRED_FILES:
        fp = pack_root / rel
        desc = solver_desc if rel == "ee-pack/remote-solver-proofs.json" else FILE_DESCRIPTIONS.get(rel, "")
        rows.append(f"| [`{rel}`]({rel}) | `{fp.stat().st_size:,}` | `{sha256_file(fp)}` | {desc} |")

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
            f"- **Live supply & remote solver evidence:** [`live-supply-refresh.md`](ee-pack/live-supply-refresh.md) / [`.json`](ee-pack/live-supply-refresh.json) (`{supply['refreshed_at_utc']}`: `{lsum['western_digikey_in_stock_count']}/{lsum['total_critical_skus']}` DigiKey v4 live in stock, `{lsum['lcsc_only_verify_at_po_checkout_count']}` LCSC-only, Mouser key rotation needed; carrier DRAM = **`{dram['total_gb']} GB ({dram['qty']}× {dram['per_ic_gb']} GB)`**) and [`remote-solver-proofs.json`](ee-pack/remote-solver-proofs.json) (`{solvers['verified_at_utc']}`: **`{len(carrier_pass)}/{len(EXPECTED_CARRIER_BACKENDS)}` carrier-fixture PASS** [`{', '.join(carrier_pass)}`]; `{', '.join(ref_live)}` liveness on reference sample, expected exit `3`, not a carrier RF proof).",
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
    entries = list(pattern.finditer(index_text))
    recorded: dict[str, tuple[int, str]] = {}
    for m in entries:
        rel = m.group(1)
        if rel in recorded:
            errors.append(f"GATE1-INDEX.md duplicate manifest row for {rel}")
        recorded[rel] = (int(m.group(2).replace(",", "")), m.group(3))
    expected_set = set(REQUIRED_FILES)
    if set(recorded.keys()) != expected_set:
        errors.append(
            f"GATE1-INDEX.md manifest set mismatch (missing={len(expected_set - set(recorded))}, "
            f"extra={len(set(recorded) - expected_set)})"
        )
    for rel in REQUIRED_FILES:
        fp = pack_root / rel
        if not fp.is_file() or rel not in recorded:
            continue
        actual = (fp.stat().st_size, sha256_file(fp))
        if recorded[rel] != actual:
            errors.append(f"GATE1-INDEX.md checksum mismatch for {rel}")


def _read_xlsx_sheets(xlsx_path: Path) -> tuple[list[str], dict[str, dict[str, tuple[str, str | None]]], dict[str, int], str]:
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
        max_rows: dict[str, int] = {}
        for idx, sname in enumerate(sheet_names, 1):
            spath = f"xl/worksheets/sheet{idx}.xml"
            cells: dict[str, tuple[str, str | None]] = {}
            max_r = 0
            root = ET.fromstring(zf.read(spath))
            for row in root.findall(".//m:sheetData/m:row", ns):
                r_idx = int(row.attrib.get("r", "0"))
                row_has_data = False
                for c in row.findall("m:c", ns):
                    ref = c.attrib["r"]
                    t = c.attrib.get("t")
                    f_el = c.find("m:f", ns)
                    v_el = c.find("m:v", ns)
                    raw = v_el.text if v_el is not None else ""
                    val = ss[int(raw)] if t == "s" and raw != "" else raw
                    cells[ref] = (val, f_el.text if f_el is not None else None)
                    if val != "" or f_el is not None:
                        row_has_data = True
                if row_has_data and r_idx > max_r:
                    max_r = r_idx
            sheets[sname] = cells
            max_rows[sname] = max_r
        core_xml = zf.read("docProps/core.xml").decode("utf-8", errors="replace")
        return sheet_names, sheets, max_rows, core_xml


def _verify_bom_csv(pack_root: Path, lock_by_refs: dict[str, dict[str, Any]], expected_lines: int, errors: list[str]) -> None:
    csv_path = pack_root / "ee-pack" / "bom" / "BOM.csv"
    if not csv_path.is_file():
        return
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = list(csv.DictReader(fh))
    if len(reader) != expected_lines:
        errors.append(f"BOM.csv row count {len(reader)} != {expected_lines}")
    seen_refs: set[str] = set()
    for row_idx, row in enumerate(reader, 2):
        ref_key = row.get("RefDes", "")
        if ref_key in seen_refs:
            errors.append(f"BOM.csv row {row_idx} duplicate RefDes key")
        seen_refs.add(ref_key)
        line = lock_by_refs.get(ref_key)
        if line is None:
            errors.append(f"BOM.csv row {row_idx} unknown RefDes key")
            continue
        t5 = line["tier_allocations"].get("5") or {}
        t100 = line["tier_allocations"].get("100") or {}
        if row.get("MPN") != line["mpn"]:
            errors.append(f"BOM.csv row {row_idx} ({ref_key}) MPN mismatch (expected {line['mpn']})")
        try:
            qty_ok = int(row.get("Qty") or 0) == int(line["qty_per_board"])
        except ValueError:
            qty_ok = False
        if not qty_ok:
            errors.append(f"BOM.csv row {row_idx} ({ref_key}) Qty mismatch (expected {line['qty_per_board']})")
        checks = (
            ("Unit Price @5 (USD)", t5.get("unit_price", "")),
            ("Amortized/bd @5 (USD)", line["tier_amortized_per_board"]["5"]),
            ("Cash Outlay @5 (USD)", line["tier_cash_outlay"]["5"]),
            ("Unit Price @100 (USD)", t100.get("unit_price", "")),
            ("Amortized/bd @100 (USD)", line["tier_amortized_per_board"].get("100", "")),
            ("Cash Outlay @100 (USD)", line["tier_cash_outlay"].get("100", "")),
        )
        for col_name, exp_val in checks:
            if not dec_eq(row.get(col_name, ""), exp_val):
                errors.append(f"BOM.csv row {row_idx} ({ref_key}) {col_name} mismatch (expected {exp_val})")
        exp_prov, exp_sku = _expected_prov_sku(line)
        if row.get("Provider", "") != exp_prov or row.get("SKU", "") != exp_sku:
            errors.append(f"BOM.csv row {row_idx} ({ref_key}) Provider/SKU mismatch (expected {exp_prov} / {exp_sku})")
    if seen_refs != set(lock_by_refs.keys()):
        errors.append(f"BOM.csv RefDes key set mismatch (missing={len(set(lock_by_refs) - seen_refs)})")


def _verify_bom_xlsx(
    pack_root: Path,
    lock_by_refs: dict[str, dict[str, Any]],
    cpl_rows: list[dict[str, Any]],
    expected_lines: int,
    expected_placements: int,
    a5: Decimal,
    o5: Decimal,
    a100: Decimal,
    o100: Decimal,
    errors: list[str],
) -> None:
    xlsx_path = pack_root / "ee-pack" / "bom" / "BOM.xlsx"
    if not xlsx_path.is_file():
        return
    expected_sheets = ["Summary", "Procurement BOM (80)", "Placements CPL (213)", "Stock Cliffs & Risks"]
    try:
        sheet_names, sheets, max_rows, core_xml = _read_xlsx_sheets(xlsx_path)
        if sheet_names != expected_sheets:
            errors.append(f"BOM.xlsx sheet names mismatch (expected {expected_sheets})")
            return

        # Reject unauthorized formulas in ALL literal cells across every worksheet (P1-B)
        allowed_formulas: dict[str, set[str]] = {
            "Summary": {"B5", "B6", "B7", "B8", "B9", "B10"},
            "Procurement BOM (80)": {"D82", "G82", "H82", "I82", "J82"},
            "Placements CPL (213)": set(),
            "Stock Cliffs & Risks": set(),
        }
        for sname in expected_sheets:
            allowed = allowed_formulas[sname]
            for cell_ref, (_val, formula) in sorted(sheets[sname].items()):
                if formula is not None and cell_ref not in allowed:
                    errors.append(f"BOM.xlsx {sname}!{cell_ref} contains unauthorized formula in literal cell")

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
                errors.append(f"BOM.xlsx Summary!{cell} formula mismatch (expected {exp_f!r})")
            if not dec_eq(got_v, exp_v):
                errors.append(f"BOM.xlsx Summary!{cell} cached value mismatch (expected {exp_v})")

        s2 = sheets["Procurement BOM (80)"]
        if max_rows["Procurement BOM (80)"] != expected_lines + 2:
            errors.append(f"BOM.xlsx Procurement max row {max_rows['Procurement BOM (80)']} != {expected_lines + 2}")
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
                errors.append(f"BOM.xlsx Procurement!{cell} formula mismatch (expected {exp_f!r})")
            if not dec_eq(got_v, exp_v):
                errors.append(f"BOM.xlsx Procurement!{cell} cached value mismatch (expected {exp_v})")

        s2_refs: set[str] = set()
        for rnum in range(2, 2 + expected_lines):
            mpn = s2.get(f"A{rnum}", ("", None))[0]
            ref_key = s2.get(f"C{rnum}", ("", None))[0]
            if ref_key in s2_refs:
                errors.append(f"BOM.xlsx Procurement row {rnum} duplicate RefDes key")
            s2_refs.add(ref_key)
            line = lock_by_refs.get(ref_key)
            if line is None:
                errors.append(f"BOM.xlsx Procurement row {rnum} unknown RefDes key")
                continue
            t5 = line["tier_allocations"].get("5") or {}
            t100 = line["tier_allocations"].get("100") or {}
            exp_prov, exp_sku = _expected_prov_sku(line)
            if mpn != line["mpn"]:
                errors.append(f"BOM.xlsx Procurement!A{rnum} ({ref_key}) MPN mismatch (expected {line['mpn']})")
            if not dec_eq(s2.get(f"D{rnum}", ("", None))[0], line["qty_per_board"]):
                errors.append(f"BOM.xlsx Procurement!D{rnum} ({ref_key}) Qty mismatch")
            num_cols = (
                ("E", t5.get("unit_price", "")),
                ("F", t100.get("unit_price", "")),
                ("G", line["tier_amortized_per_board"]["5"]),
                ("H", line["tier_amortized_per_board"].get("100", "")),
                ("I", line["tier_cash_outlay"]["5"]),
                ("J", line["tier_cash_outlay"].get("100", "")),
                ("M", t5.get("stock_qty", "")),
            )
            for col, exp_val in num_cols:
                got_val = s2.get(f"{col}{rnum}", ("", None))[0]
                if not dec_eq(got_val, exp_val):
                    errors.append(f"BOM.xlsx Procurement!{col}{rnum} ({ref_key}) value mismatch (expected {exp_val!r})")
            if s2.get(f"K{rnum}", ("", None))[0] != exp_prov:
                errors.append(f"BOM.xlsx Procurement!K{rnum} ({ref_key}) Provider mismatch (expected {exp_prov!r})")
            if s2.get(f"L{rnum}", ("", None))[0] != exp_sku:
                errors.append(f"BOM.xlsx Procurement!L{rnum} ({ref_key}) SKU mismatch (expected {exp_sku!r})")
            got_flags = {f.strip() for f in s2.get(f"P{rnum}", ("", None))[0].split(";") if f.strip()}
            if got_flags != set(line.get("risk_flags", [])):
                errors.append(f"BOM.xlsx Procurement!P{rnum} ({ref_key}) Risk Flags mismatch")
            exp_unpriced = ",".join(line.get("unpriced_tiers", []))
            if s2.get(f"Q{rnum}", ("", None))[0] != exp_unpriced:
                errors.append(f"BOM.xlsx Procurement!Q{rnum} ({ref_key}) Unpriced Tiers mismatch (expected {exp_unpriced!r})")
        if s2_refs != set(lock_by_refs.keys()):
            errors.append("BOM.xlsx Procurement RefDes set mismatch vs bom.lock.json")

        # Verify CPL sheet row-by-row (incl. rotation_deg col I!)
        s3 = sheets["Placements CPL (213)"]
        if max_rows["Placements CPL (213)"] != len(cpl_rows) + 1:
            errors.append(f"BOM.xlsx CPL max row {max_rows['Placements CPL (213)']} != {len(cpl_rows) + 1}")
        cpl_by_ref = {r["refdes"]: r for r in cpl_rows}
        s3_refs: set[str] = set()
        for rnum in range(2, 2 + len(cpl_rows)):
            ref = s3.get(f"A{rnum}", ("", None))[0]
            if ref in s3_refs:
                errors.append(f"BOM.xlsx CPL row {rnum} duplicate RefDes")
            s3_refs.add(ref)
            cr = cpl_by_ref.get(ref)
            if cr is None:
                errors.append(f"BOM.xlsx CPL row {rnum} unknown RefDes")
                continue
            if s3.get(f"B{rnum}", ("", None))[0] != cr["mpn"]:
                errors.append(f"BOM.xlsx CPL!B{rnum} ({ref}) MPN mismatch (expected {cr['mpn']})")
            if not dec_eq(s3.get(f"G{rnum}", ("", None))[0], cr["mid_x_mm"], Decimal("0.01")):
                errors.append(f"BOM.xlsx CPL!G{rnum} ({ref}) Mid X mismatch (expected {cr['mid_x_mm']})")
            if not dec_eq(s3.get(f"H{rnum}", ("", None))[0], cr["mid_y_mm"], Decimal("0.01")):
                errors.append(f"BOM.xlsx CPL!H{rnum} ({ref}) Mid Y mismatch (expected {cr['mid_y_mm']})")
            if not dec_eq(s3.get(f"I{rnum}", ("", None))[0], cr["rotation_deg"], Decimal("0.01")):
                errors.append(f"BOM.xlsx CPL!I{rnum} ({ref}) Rotation mismatch (expected {cr['rotation_deg']})")
            if s3.get(f"J{rnum}", ("", None))[0] != cr["side"]:
                errors.append(f"BOM.xlsx CPL!J{rnum} ({ref}) Side mismatch (expected {cr['side']})")
        if s3_refs != set(cpl_by_ref.keys()):
            errors.append("BOM.xlsx CPL RefDes set mismatch vs cpl-manifest-rows.json")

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
        errors.append(f"BOM.xlsx parse/ZIP error: {type(exc).__name__}")


def _verify_bom_md(
    pack_root: Path,
    bom_lock: dict[str, Any],
    a5: Decimal,
    o5: Decimal,
    a100: Decimal,
    o100: Decimal,
    errors: list[str],
) -> None:
    bom_md_path = pack_root / "ee-pack" / "bom" / "BOM.md"
    if not bom_md_path.is_file():
        return
    bmd = bom_md_path.read_text(encoding="utf-8")
    for tok in (f"${a5:.5f}", f"${o5:,.5f}", f"${a100:.5f}", f"${o100:,.5f}", "80 / 80 Complete", "77 / 80 Partial", "live-supply-refresh.json"):
        if tok not in bmd:
            errors.append(f"BOM.md missing expected exact value: {tok}")

    # Section 2: Top-15 Cost Drivers full row parity
    sec2_rows = _extract_md_section_table(bmd, "## 2. Top-15 Cost Drivers")
    if sec2_rows is None or len(sec2_rows) != 15:
        errors.append(f"BOM.md Section 2 Top-15 table row count mismatch (got={0 if sec2_rows is None else len(sec2_rows)}, exp=15)")
    else:
        top15_exp = sorted(
            bom_lock["lines"],
            key=lambda l: Decimal(str(l["tier_amortized_per_board"]["5"])),
            reverse=True,
        )[:15]
        for idx, (row, line) in enumerate(zip(sec2_rows, top15_exp), 1):
            if len(row) != 9:
                errors.append(f"BOM.md Top-15 row {idx} column count {len(row)} != 9")
                continue
            ref_key = _line_ref_key(line)
            t5 = line["tier_allocations"]["5"]
            am5 = Decimal(str(line["tier_amortized_per_board"]["5"]))
            up5 = Decimal(str(t5["unit_price"]))
            share = (am5 / a5) * Decimal(100)
            exp_prov, exp_sku = _expected_prov_sku(line)
            if row[0] != str(idx):
                errors.append(f"BOM.md Top-15 row {idx} rank mismatch")
            if _normalize_md(row[1]) != ref_key:
                errors.append(f"BOM.md Top-15 row {idx} RefDes mismatch (expected {ref_key})")
            if _normalize_md(row[2]) != line["mpn"]:
                errors.append(f"BOM.md Top-15 row {idx} ({ref_key}) MPN mismatch (expected {line['mpn']})")
            if row[4] != str(int(line["qty_per_board"])):
                errors.append(f"BOM.md Top-15 row {idx} ({ref_key}) Qty mismatch")
            if _normalize_md(row[5]) != f"${up5:.5f}":
                errors.append(f"BOM.md Top-15 row {idx} ({ref_key}) Unit @5 mismatch (expected ${up5:.5f})")
            if _normalize_md(row[6]) != f"${am5:.5f}":
                errors.append(f"BOM.md Top-15 row {idx} ({ref_key}) Amortized/bd @5 mismatch (expected ${am5:.5f})")
            if row[7] != f"{share:.1f}%":
                errors.append(f"BOM.md Top-15 row {idx} ({ref_key}) Share @5 mismatch (expected {share:.1f}%)")
            if _normalize_md(row[8]) != f"{exp_prov} / {exp_sku}":
                errors.append(f"BOM.md Top-15 row {idx} ({ref_key}) Provider/SKU mismatch")

    # Section 3: Stock Cliffs full row parity
    cliffs_exp = [
        l for l in bom_lock["lines"]
        if ("STOCK_CLIFF" in l.get("risk_flags", []))
        or bool(l.get("unpriced_tiers"))
        or (l["tier_allocations"]["5"].get("stock_qty") is not None and int(l["tier_allocations"]["5"]["stock_qty"]) < 500)
    ]
    sec3_rows = _extract_md_section_table(bmd, "## 3. Stock Cliffs")
    if sec3_rows is None or len(sec3_rows) != len(cliffs_exp):
        errors.append(f"BOM.md Section 3 Stock Cliffs row count mismatch (exp={len(cliffs_exp)})")
    else:
        for idx, (row, line) in enumerate(zip(sec3_rows, cliffs_exp), 1):
            if len(row) != 9:
                errors.append(f"BOM.md Stock Cliffs row {idx} column count {len(row)} != 9")
                continue
            ref_key = _line_ref_key(line)
            exp_prov, exp_sku = _expected_prov_sku(line)
            exp_stock = str(line["tier_allocations"]["5"].get("stock_qty"))
            exp_unpriced = ",".join(line.get("unpriced_tiers", [])) or "none"
            got_flags = {f.strip() for f in _normalize_md(row[7]).split(",") if f.strip()}
            if (_normalize_md(row[0]) != ref_key or _normalize_md(row[1]) != line["mpn"]
                    or row[3] != str(int(line["qty_per_board"]))
                    or _normalize_md(row[4]) != f"{exp_prov} / {exp_sku}"
                    or _normalize_md(row[5]) != exp_stock
                    or _normalize_md(row[6]) != exp_unpriced
                    or got_flags != set(line.get("risk_flags", []))):
                errors.append(f"BOM.md Stock Cliffs row {idx} ({ref_key}) mismatch vs bom.lock.json")

    # Section 4: Risk distribution counts
    rf_counter = Counter(flag for l in bom_lock["lines"] for flag in l.get("risk_flags", []))
    sec4_rows = _extract_md_section_table(bmd, "## 4. Sourcing Risk Distribution")
    if sec4_rows is None or len(sec4_rows) != len(rf_counter):
        errors.append(f"BOM.md Section 4 Risk Distribution row count mismatch (exp={len(rf_counter)})")
    else:
        for row in sec4_rows:
            if len(row) < 2:
                errors.append("BOM.md Section 4 malformed row")
                continue
            flag = _normalize_md(row[0])
            cnt = _normalize_md(row[1])
            if flag not in rf_counter or cnt != str(rf_counter[flag]):
                errors.append(f"BOM.md Section 4 risk count mismatch for {flag}")


def _verify_ibom_html(
    pack_root: Path,
    bom_lock: dict[str, Any],
    cpl_rows: list[dict[str, Any]],
    a5: Decimal,
    a100: Decimal,
    errors: list[str],
) -> None:
    ibom_path = pack_root / "ee-pack" / "bom" / "ibom.html"
    if not ibom_path.is_file():
        return
    ibom = ibom_path.read_text(encoding="utf-8")
    ext_urls = _URL_RE.findall(ibom)
    if ext_urls:
        errors.append(f"ibom.html must be 100% offline; found {len(ext_urls)} external URL reference(s)")
    m_data = re.search(r"const\s+DATA\s*=\s*(\{.*?\});\s*\n", ibom, re.S)
    if not m_data:
        errors.append("ibom.html missing parseable 'const DATA = {...};' payload")
        return
    try:
        data = json.loads(m_data.group(1))
    except json.JSONDecodeError:
        errors.append("ibom.html DATA payload is invalid JSON")
        return
    meta = data.get("meta") or {}
    if (int(meta.get("bom_lines") or -1) != len(bom_lock["lines"])
            or int(meta.get("placements") or -1) != len(cpl_rows)
            or not dec_eq(meta.get("total_amort_5"), a5)
            or not dec_eq(meta.get("total_amort_100"), a100)):
        errors.append("ibom.html DATA.meta mismatch vs bom.lock.json / CPL")

    bom_by_ref: dict[str, dict[str, Any]] = {}
    for line in bom_lock["lines"]:
        for r in line["refdes"]:
            bom_by_ref[r] = line

    parts_list = data.get("components")
    if not isinstance(parts_list, list):
        errors.append("ibom.html DATA.components missing or not a list")
        return
    cpl_by_ref = {r["refdes"]: r for r in cpl_rows}
    if len(parts_list) != len(cpl_rows):
        errors.append(f"ibom.html placement count {len(parts_list)} != {len(cpl_rows)}")
    seen_ibom: set[str] = set()
    for item in parts_list:
        ref = str(item.get("ref") or "")
        if ref in seen_ibom:
            errors.append(f"ibom.html duplicate RefDes {ref}")
        seen_ibom.add(ref)
        cr = cpl_by_ref.get(ref)
        line = bom_by_ref.get(ref)
        if cr is None or line is None:
            errors.append("ibom.html contains unknown RefDes entry")
            continue
        if not dec_eq(item.get("x"), cr["mid_x_mm"], Decimal("0.01")) or not dec_eq(item.get("y"), cr["mid_y_mm"], Decimal("0.01")):
            errors.append(f"ibom.html coordinate mismatch for {ref}")
        if not dec_eq(item.get("rot"), cr["rotation_deg"], Decimal("0.01")):
            errors.append(f"ibom.html rotation mismatch for {ref} (expected {cr['rotation_deg']})")
        if item.get("mpn") != cr["mpn"]:
            errors.append(f"ibom.html MPN mismatch for {ref} (expected {cr['mpn']})")
        # Viewer runtime requires exact "F" / "B" side encoding (filters reject "top" / "bottom"!)
        exp_side = "B" if cr["side"] == "bottom" else "F"
        if item.get("side") != exp_side:
            errors.append(f"ibom.html side mismatch for {ref} (expected exact runtime code {exp_side!r})")
        _, exp_sku = _expected_prov_sku(line)
        if item.get("sku") != exp_sku:
            errors.append(f"ibom.html SKU mismatch for {ref} (expected {exp_sku})")
        if not dec_eq(item.get("up5"), line["tier_allocations"]["5"].get("unit_price", "")):
            errors.append(f"ibom.html unit price @5 mismatch for {ref}")
    if seen_ibom != set(cpl_by_ref.keys()):
        errors.append("ibom.html RefDes set mismatch vs cpl-manifest-rows.json")


def verify_bom_suite(pack_root: Path, errors: list[str]) -> None:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    cpl_rows = json.loads(CPL_PATH.read_text(encoding="utf-8"))
    expected_lines = len(bom_lock["lines"])
    expected_placements = sum(int(l["qty_per_board"]) for l in bom_lock["lines"])
    a5 = Decimal(str(bom_lock["tier_totals_amortized"]["5"]))
    o5 = Decimal(str(bom_lock["tier_totals_outlay"]["5"]))
    a100 = Decimal(str(bom_lock["tier_totals_amortized"]["100"]))
    o100 = Decimal(str(bom_lock["tier_totals_outlay"]["100"]))
    lock_by_refs = {_line_ref_key(line): line for line in bom_lock["lines"]}

    _verify_bom_csv(pack_root, lock_by_refs, expected_lines, errors)
    _verify_bom_xlsx(pack_root, lock_by_refs, cpl_rows, expected_lines, expected_placements, a5, o5, a100, o100, errors)
    _verify_bom_md(pack_root, bom_lock, a5, o5, a100, o100, errors)
    _verify_ibom_html(pack_root, bom_lock, cpl_rows, a5, a100, errors)


def verify_ee_checklist_and_bringup(pack_root: Path, errors: list[str]) -> None:
    netlist = json.loads(NETLIST_SPEC_PATH.read_text(encoding="utf-8"))
    ballmap = json.loads(BALLMAP_PATH.read_text(encoding="utf-8"))
    dc_ir = json.loads(DC_IR_PATH.read_text(encoding="utf-8"))
    bm_by_id = {b["ball_id"]: b for b in ballmap["balls"]}
    cls_counts = ballmap["classification_counts"]
    u1 = next(c for c in netlist["components"] if c["refdes"] == "U1")
    u1_pins = u1["pins"]
    status_counts = Counter(p["pin_status"] for p in u1_pins)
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
            cols = _parse_md_row(row)
            if len(cols) < 6 or not re.fullmatch(r"`_+`", cols[3]) or not re.fullmatch(r"`_+-_+-_+`", cols[4]) or not re.fullmatch(r"`_+`", cols[5]):
                errors.append(f"EE-SIGNOFF-CHECKLIST.md row #{num} reviewer/date/signature fields not blank")
            if num == 1 and (f"**`{len(prelim)}`**" not in row or f"`{len(u1_pins)}`-ball wired" not in row):
                errors.append("EE-SIGNOFF-CHECKLIST.md row #1 summary ball counts mismatch netlist")

        # Final Fabrication Release Disposition: unique heading, unique fields (colon inside/outside bold), exact unchecked line (P1-A)
        disp_headings = re.findall(r"^###\s+Final Fabrication Release Disposition\s*$", text, re.M)
        if len(disp_headings) != 1:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md expected exactly 1 'Final Fabrication Release Disposition' heading, got {len(disp_headings)}")
        text_norm_lines = [_normalize_md(ln) for ln in text.splitlines()]
        for label in ("Lead Blind EE Reviewer", "Engineering License / Affiliation", "Review Date", "Signature"):
            broad_hits = [ln for ln in text_norm_lines if re.match(rf"^\s*[-*]\s*{re.escape(label)}\s*:", ln, re.I)]
            if len(broad_hits) != 1:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md expected exactly 1 '{label}' field, got {len(broad_hits)}")
            disp_matches = re.findall(rf"^- \*\*{re.escape(label)}:\*\*\s*(.+)$", text, re.M)
            if len(disp_matches) != 1:
                if len(broad_hits) == 1:
                    errors.append(f"EE-SIGNOFF-CHECKLIST.md '{label}' field must use canonical bold label format")
            elif not re.fullmatch(r"`[_-]+`", disp_matches[0].strip()):
                errors.append(f"EE-SIGNOFF-CHECKLIST.md final disposition field '{label}' is populated")
        broad_disp = [ln for ln in text_norm_lines if re.match(r"^\s*[-*]\s*Disposition\s*:", ln, re.I)]
        if len(broad_disp) != 1:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md expected exactly 1 Disposition line, got {len(broad_disp)}")
        dline_raw = [ln for ln in text.splitlines() if ln.startswith("- **Disposition:**")]
        if len(dline_raw) != 1 or dline_raw[0].strip() != EXPECTED_DISPOSITION_LINE:
            errors.append("EE-SIGNOFF-CHECKLIST.md Disposition line must match exact canonical unchecked options")

        # U1 prose summary parity (restores fix-diff regression: 170 -> 171 caught!)
        expected_summary_tokens = (
            f"ground={cls_counts['ground']}",
            f"power={cls_counts['power']}",
            f"signal={cls_counts['signal']}",
            f"nc={cls_counts['nc']}",
            f"(`{len(u1_pins)}` total wired balls)",
            f"**`{status_counts['PRELIMINARY_PINOUT_PENDING_FULL_BSDL']}`** alternate-mux signal balls",
            f"**`{status_counts['REV11_TABLE21_VERIFIED']}`** balls",
            f"**`{status_counts['TRUTH_VERIFIED']}`** balls",
            f"**`{status_counts['TRUTH_VERIFIED_FU009_GUARD']}`** balls",
        )
        for tok in expected_summary_tokens:
            if tok not in text:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md U1 summary mismatch (missing expected {tok!r})")

        # Row-by-row parity on Section 2A & 2B — check duplicates BEFORE dict construction!
        row_2a_re = re.compile(r"^\|\s*\d+\s*\|\s*\*\*`([^`]+)`\*\*\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`\[ \]`\s*\|$", re.M)
        list_2a = list(row_2a_re.finditer(text))
        got_2a: dict[str, tuple[str, str, str]] = {}
        for m in list_2a:
            bid = m.group(1)
            if bid in got_2a:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 2A duplicate ball ID {bid}")
            got_2a[bid] = (m.group(2), m.group(3), m.group(4))
        exp_2a = {p["pin_id"]: (bm_by_id[p["pin_id"]]["pin_name"], p["net"], p["pin_status"]) for p in prelim}
        if got_2a != exp_2a:
            errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 2A mismatch vs netlist/ballmap (got={len(got_2a)}, exp={len(exp_2a)})")

        row_2b_re = re.compile(r"^\|\s*\d+\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|$", re.M)
        list_2b = list(row_2b_re.finditer(text))
        got_2b: dict[str, tuple[str, str, str, str]] = {}
        for m in list_2b:
            bid = m.group(1)
            if bid in got_2b:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 2B duplicate ball ID {bid}")
            got_2b[bid] = (m.group(2), m.group(3), m.group(4), m.group(5))
        exp_2b = {
            p["pin_id"]: (bm_by_id[p["pin_id"]]["pin_name"], bm_by_id[p["pin_id"]]["classification"], p["net"], p["pin_status"])
            for p in u1_pins
        }
        if got_2b != exp_2b:
            diffs = [k for k in set(got_2b) | set(exp_2b) if got_2b.get(k) != exp_2b.get(k)]
            errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 2B mismatch vs netlist/ballmap ({len(diffs)} diffs)")

        # FU-009 & populated JEITA R35/R36 checks
        for tok in ("AN37", "AN38", "RK3588S2", "PERMANENTLY BLOCKED", "R35", "5.23 kΩ", "R36", "30.1 kΩ", "already populated"):
            if tok not in text:
                errors.append(f"EE-SIGNOFF-CHECKLIST.md missing required token: {tok}")

        # Full 11-column Section 5 DC-IR row-by-row parity (incl. v_drop_mv, v_drop_pct, 0.5x refined, Kelvin!)
        kp_by_ina = {k["ina"]: k for k in dc_ir["kelvin_pairs"]}
        conv_by_shunt = {c["shunt"]: c for c in dc_ir["mesh_validation"]["mesh_convergence"]}
        sec5_rows = _extract_md_section_table(text, "## 5. `0.3.0` 2D-FD-Mesh")
        if sec5_rows is None or len(sec5_rows) != len(dc_ir["paths"]):
            errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 5 DC-IR row count mismatch (exp={len(dc_ir['paths'])})")
        else:
            seen_shunts: set[str] = set()
            exp_by_shunt = {p["shunt"]: p for p in dc_ir["paths"]}
            for row in sec5_rows:
                if len(row) != 11:
                    errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 5 row column count {len(row)} != 11")
                    continue
                m_s = re.fullmatch(r"\*\*`(RS\d+)`\*\*\s*/\s*`([^`]+)`\s*\(`(0x[0-9a-f]+)`\)", row[0])
                if not m_s:
                    errors.append("EE-SIGNOFF-CHECKLIST.md Section 5 malformed shunt/INA cell")
                    continue
                shunt, ina, addr = m_s.group(1), m_s.group(2), m_s.group(3)
                if shunt in seen_shunts:
                    errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 5 duplicate shunt {shunt}")
                seen_shunts.add(shunt)
                p = exp_by_shunt.get(shunt)
                kp = kp_by_ina.get(ina)
                if p is None or kp is None or ina != p["ina"] or addr != EXPECTED_INA_ADDRS.get(ina):
                    errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 5 identity mismatch for {shunt}")
                    continue
                exp_rail = f"{p['rail']} ({p['v_nom_v']} V / {p['i_max_a']} A)"
                conv = conv_by_shunt.get(shunt)
                exp_ref = f"{conv['r_0p5x_mohm']} mΩ ({conv['rel_delta_pct']}%)" if conv else "N/A"
                exp_kelvin = f"{kp['pre']['length_mm']} / {kp['post']['length_mm']} mm (Δ={kp['length_delta_mm']} mm)"
                col_checks = (
                    (1, exp_rail, "rail/V/I"),
                    (2, f"{p['leg_pre']['r_mohm']} mΩ", "R_pre"),
                    (3, f"{p['leg_post']['r_mohm']} mΩ", "R_post"),
                    (4, f"{p['r_gnd_return_mohm']} mΩ", "R_gnd"),
                    (5, f"{p['r_pcb_total_mohm']} mΩ", "R_pcb"),
                    (6, exp_ref, "0.5x refined"),
                    (7, f"{p['r_total_incl_shunt_mohm']} mΩ", "R_total"),
                    (8, f"{p['v_drop_mv']} mV ({p['v_drop_pct']}%)", "Drop @ I_max"),
                    (9, exp_kelvin, "Kelvin lengths"),
                    (10, "PASS" if p["pass"] else "FAIL", "status"),
                )
                for cidx, exp_str, cname in col_checks:
                    if _normalize_md(row[cidx]) != exp_str:
                        errors.append(f"EE-SIGNOFF-CHECKLIST.md Section 5 {shunt} {cname} mismatch (expected {exp_str!r})")
            if seen_shunts != set(exp_by_shunt.keys()):
                errors.append("EE-SIGNOFF-CHECKLIST.md Section 5 shunt set mismatch")

    # BRINGUP.md netlist accuracy checks (Codex P1-2, P2-1, P2-2 + DC-IR Section 4)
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
        for forbidden in ("U13.ON & U37./MR", "confirm `RK3588S` enumerates as Rockchip MaskROM", "to `U3` SWD header and flash", "VDD_CAM_2V8/1V2/1V8 probe"):
            if forbidden in bu:
                errors.append(f"BRINGUP.md contains stale/impossible Rev A.2 instruction: {forbidden!r}")

        # Section 2 TP11 row check
        tp_rows = _extract_md_section_table(bu, "## 2. Bench Test Point Map")
        tp11_rows = [r for r in (tp_rows or []) if len(r) == 6 and _normalize_md(r[0]) == "TP11"]
        if len(tp11_rows) != 1:
            errors.append(f"BRINGUP.md Section 2 expected exactly 1 TP11 row, got {len(tp11_rows)}")
        else:
            net_cell, note_cell = _normalize_md(tp11_rows[0][1]), _normalize_md(tp11_rows[0][5])
            if net_cell != "VDD_CAM_1V8" or "VDD_CAM_1V8 bench probe" not in note_cell or not all(j in note_cell for j in ("J4.15", "J4.16", "J4.17")):
                errors.append("BRINGUP.md Section 2 TP11 row must map solely to VDD_CAM_1V8 and cite J4.15/J4.16/J4.17")

        # Section 4 RS1-RS4 table parity
        kp_by_ina = {k["ina"]: k for k in dc_ir["kelvin_pairs"]}
        exp_by_shunt = {p["shunt"]: p for p in dc_ir["paths"]}
        bu_ir_rows = _extract_md_section_table(bu, "## 4. `RS1`–`RS4` / `INA232` Telemetry Bus Map")
        if bu_ir_rows is None or len(bu_ir_rows) != len(dc_ir["paths"]):
            errors.append("BRINGUP.md Section 4 DC-IR table row count mismatch")
        else:
            seen_bu_shunts: set[str] = set()
            for row in bu_ir_rows:
                if len(row) != 9:
                    errors.append("BRINGUP.md Section 4 malformed row")
                    continue
                ina = _normalize_md(row[0])
                shunt = _normalize_md(row[1]).split()[0]
                if shunt in seen_bu_shunts:
                    errors.append(f"BRINGUP.md Section 4 duplicate shunt {shunt}")
                seen_bu_shunts.add(shunt)
                p = exp_by_shunt.get(shunt)
                kp = kp_by_ina.get(ina)
                if p is None or kp is None or ina != p["ina"]:
                    errors.append(f"BRINGUP.md Section 4 identity mismatch for {shunt}")
                    continue
                if (_normalize_md(row[4]) != EXPECTED_INA_ADDRS.get(ina)
                        or _normalize_md(row[6]) != f"{p['r_pcb_total_mohm']} mΩ"
                        or _normalize_md(row[7]) != f"{p['v_drop_mv']} mV ({p['v_drop_pct']}%)"
                        or not _normalize_md(row[8]).startswith(f"{kp['length_delta_mm']} mm")):
                    errors.append(f"BRINGUP.md Section 4 DC-IR values mismatch for {shunt}")


def verify_track_a_and_ram(pack_root: Path, errors: list[str]) -> None:
    bom_lock = json.loads(BOM_LOCK_PATH.read_text(encoding="utf-8"))
    actual_bom_lock_sha = sha256_file(BOM_LOCK_PATH)
    dram = derive_carrier_dram()

    # Aggregate bom.lock.json lines by MPN (supports legitimate grouped SKUs like INA232BIDDFR x4)
    lock_grouped: dict[str, dict[str, Any]] = {}
    cliff_mpns: set[str] = set()
    for line in bom_lock["lines"]:
        mpn = line["mpn"]
        if "STOCK_CLIFF" in line.get("risk_flags", []):
            cliff_mpns.add(mpn)
        entry = lock_grouped.setdefault(mpn, {"lines": [], "refdes": [], "qty_per_board": 0})
        entry["lines"].append(line)
        entry["refdes"].extend(line["refdes"])
        entry["qty_per_board"] += int(line["qty_per_board"])

    supply_path = pack_root / "ee-pack" / "live-supply-refresh.json"
    supply_data: dict[str, Any] | None = None
    if supply_path.is_file():
        supply = json.loads(supply_path.read_text(encoding="utf-8"))
        supply_data = supply
        if supply.get("source_bom_lock_sha256") != actual_bom_lock_sha:
            errors.append("live-supply-refresh.json source_bom_lock_sha256 != bom.lock.json SHA-256")
        if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", str(supply.get("refreshed_at_utc", ""))):
            errors.append("live-supply-refresh.json invalid refreshed_at_utc format")
        if "upgrade_candidates" not in str(supply.get("lpddr4x_alternates_scope", "")):
            errors.append("live-supply-refresh.json missing lpddr4x_alternates_scope marking 64 Gbit parts as upgrade candidates")

        skus = supply.get("skus") or []
        if len(skus) != len(EXPECTED_CRITICAL_MPNS):
            errors.append(f"live-supply-refresh.json expected {len(EXPECTED_CRITICAL_MPNS)} SKUs, got {len(skus)}")
        seen_mpns: set[str] = set()
        status_counter: Counter[str] = Counter()
        for idx, s in enumerate(skus):
            mpn = str(s.get("mpn", ""))
            if mpn in seen_mpns:
                errors.append(f"live-supply-refresh.json skus[{idx}] duplicate MPN")
                continue
            seen_mpns.add(mpn)
            if mpn not in EXPECTED_CRITICAL_MPNS or mpn not in lock_grouped:
                errors.append(f"live-supply-refresh.json skus[{idx}] unexpected/unknown MPN")
                continue
            grp = lock_grouped[mpn]
            if sorted(s.get("refdes") or []) != sorted(grp["refdes"]):
                errors.append(f"live-supply-refresh.json skus[{idx}] ({mpn}) refdes mismatch vs bom.lock.json")
            if s.get("qty_per_board") != grp["qty_per_board"]:
                errors.append(f"live-supply-refresh.json skus[{idx}] ({mpn}) qty_per_board mismatch")
            line0 = grp["lines"][0]
            t5 = line0["tier_allocations"]["5"]
            t100 = line0["tier_allocations"].get("100") or {}
            snap = s.get("bom_lock_snapshot") or {}
            if (snap.get("provider") != t5.get("provider")
                    or snap.get("distributor_sku") != t5.get("distributor_sku")
                    or snap.get("stock_qty") != t5.get("stock_qty")
                    or not dec_eq(snap.get("unit_price_qty5_usd"), t5.get("unit_price"))
                    or not dec_eq(snap.get("unit_price_qty100_usd"), t100.get("unit_price"))
                    or snap.get("tier100_provider") != t100.get("provider")
                    or snap.get("tier100_distributor_sku") != t100.get("distributor_sku")
                    or snap.get("tier100_stock_qty") != t100.get("stock_qty")):
                errors.append(f"live-supply-refresh.json skus[{idx}] ({mpn}) bom_lock_snapshot mismatch")
            st = str(s.get("status", ""))
            status_counter[st] += 1
            dk_stock = (s.get("digikey_live") or {}).get("physical_stock_qty")
            if st.startswith("DIGIKEY_IN_STOCK") and not (isinstance(dk_stock, int) and dk_stock > 0):
                errors.append(f"live-supply-refresh.json skus[{idx}] ({mpn}) DIGIKEY_IN_STOCK requires physical_stock_qty > 0")
            if st == "LCSC_ONLY_VERIFY_AT_PO_CHECKOUT" and dk_stock != 0:
                errors.append(f"live-supply-refresh.json skus[{idx}] ({mpn}) LCSC_ONLY requires physical_stock_qty == 0")
            if mpn == dram["mpn"]:
                role_norm = _normalize_md(str(s.get("role", "")))
                if f"{dram['total_gb']} GB" not in role_norm or "16 GB" in role_norm:
                    errors.append(f"live-supply-refresh.json skus[{idx}] ({mpn}) role misstates carrier RAM (expected {dram['total_gb']} GB)")
        if seen_mpns != EXPECTED_CRITICAL_MPNS:
            errors.append(f"live-supply-refresh.json MPN set mismatch (missing={len(EXPECTED_CRITICAL_MPNS - seen_mpns)})")
        if not cliff_mpns.issubset(seen_mpns):
            errors.append("live-supply-refresh.json omits one or more STOCK_CLIFF MPNs from bom.lock.json")

        # Reconcile summary & sources_queried counts against SKUs
        lsum = supply.get("summary") or {}
        dk_src = (supply.get("sources_queried") or {}).get("digikey") or {}
        exp_dk = sum(v for k, v in status_counter.items() if k.startswith("DIGIKEY_IN_STOCK"))
        exp_lcsc = status_counter.get("LCSC_ONLY_VERIFY_AT_PO_CHECKOUT", 0)
        if lsum.get("total_critical_skus") != len(skus):
            errors.append(f"live-supply-refresh.json summary.total_critical_skus mismatch (expected {len(skus)})")
        if lsum.get("status_breakdown") != dict(status_counter):
            errors.append("live-supply-refresh.json summary.status_breakdown mismatch vs skus")
        if lsum.get("western_digikey_in_stock_count") != exp_dk:
            errors.append(f"live-supply-refresh.json summary.western_digikey_in_stock_count mismatch (expected {exp_dk})")
        if lsum.get("lcsc_only_verify_at_po_checkout_count") != exp_lcsc:
            errors.append(f"live-supply-refresh.json summary.lcsc_only_verify_at_po_checkout_count mismatch (expected {exp_lcsc})")
        if dk_src.get("skus_queried") != len(skus):
            errors.append(f"live-supply-refresh.json sources_queried.digikey.skus_queried mismatch (expected {len(skus)})")
        cliff_blob = " ".join(str(x) for x in (lsum.get("stock_cliff_skus") or []))
        for cm in sorted(cliff_mpns):
            if cm not in cliff_blob:
                errors.append(f"live-supply-refresh.json summary.stock_cliff_skus missing {cm}")

    # Validate live-supply-refresh.md (P1-1: catch restored 6fb96fd supply markdown!)
    smd_path = pack_root / "ee-pack" / "live-supply-refresh.md"
    if smd_path.is_file() and isinstance(supply_data, dict):
        smd = smd_path.read_text(encoding="utf-8")
        smd_norm = _normalize_md_flat(smd)
        lsum = supply_data.get("summary") or {}
        if supply_data["refreshed_at_utc"] not in smd:
            errors.append("live-supply-refresh.md missing refreshed_at_utc timestamp")
        if actual_bom_lock_sha not in smd:
            errors.append("live-supply-refresh.md missing bom.lock.json SHA-256")
        if f"{lsum['western_digikey_in_stock_count']} / {lsum['total_critical_skus']}" not in smd_norm:
            errors.append("live-supply-refresh.md DigiKey summary count mismatch vs JSON")
        if f"{lsum['lcsc_only_verify_at_po_checkout_count']} / {lsum['total_critical_skus']}" not in smd_norm:
            errors.append("live-supply-refresh.md LCSC-only summary count mismatch vs JSON")
        if "DigiKey v4 live queries only" not in smd_norm and "DigiKey v4 only" not in smd_norm:
            errors.append("live-supply-refresh.md missing DigiKey-only scope disclaimer")
        if "AUTH ERROR" not in smd:
            errors.append("live-supply-refresh.md missing Mouser AUTH ERROR disclosure")

        sku_rows = _extract_md_section_table(smd, "## Critical SKU Refresh Table")
        if sku_rows is None or len(sku_rows) != len(EXPECTED_CRITICAL_MPNS):
            errors.append("live-supply-refresh.md Critical SKU table row count mismatch (expected 15)")
        else:
            seen_smd_mpns: set[str] = set()
            json_by_mpn = {s["mpn"]: s for s in supply_data.get("skus", [])}
            for row in sku_rows:
                if len(row) < 6:
                    errors.append("live-supply-refresh.md Critical SKU row malformed")
                    continue
                mpn = _normalize_md(row[1])
                status = _normalize_md(row[2])
                if mpn in seen_smd_mpns:
                    errors.append(f"live-supply-refresh.md duplicate SKU row {mpn}")
                seen_smd_mpns.add(mpn)
                js = json_by_mpn.get(mpn)
                if js is None:
                    errors.append("live-supply-refresh.md unknown SKU row")
                    continue
                if status != js["status"]:
                    errors.append(f"live-supply-refresh.md status mismatch for {mpn}")
                snap_sku = str((js.get("bom_lock_snapshot") or {}).get("distributor_sku", ""))
                if snap_sku not in _normalize_md(row[3]):
                    errors.append(f"live-supply-refresh.md snapshot SKU mismatch for {mpn}")
                if mpn == dram["mpn"]:
                    rn = _normalize_md_flat(row[5])
                    if f"{dram['per_ic_gbit']} Gbit / {dram['per_ic_gb']} GB" not in rn or f"{dram['total_gb']} GB total" not in rn:
                        errors.append(f"live-supply-refresh.md {mpn} row missing 32 Gbit / 4 GB & 8 GB total")
            if seen_smd_mpns != EXPECTED_CRITICAL_MPNS:
                errors.append("live-supply-refresh.md Critical SKU MPN set mismatch")

        for req in (
            "2x 32 Gbit / 4 GB = 8 GB total",
            "32 Gbit (4 GB) per IC = 8 GB total (2x 4 GB)",
            "## LPDDR4X `64 Gbit` (`16 GB` EVT1 Upgrade Candidates",
            "NOT direct 32 Gbit drop-ins",
            "DigiKey v4 live queries only",
        ):
            if _normalize_md(req) not in smd_norm:
                errors.append(f"live-supply-refresh.md missing alternate upgrade-candidate qualifier: {req}")
        if re.search(r"64\s*Gbit\s*\(\s*8\s*GB\s*\)\s*per\s*IC[^.\n]{0,60}(?:16\s*GB\s*total|H9HCNNNCPMMLXR-NEE)", smd_norm, re.I):
            errors.append("live-supply-refresh.md misstates locked carrier DRAM density as 64 Gbit / 16 GB total")
        for forbidden in ("LPDDR4X 8 GB (200-FBGA) Western Alternate Search Results", "pin-compatible 64 Gbit", "drop-in 64 Gbit"):
            if forbidden.lower() in smd_norm.lower():
                errors.append(f"live-supply-refresh.md contains misleading R1 phrasing: {forbidden!r}")
        _check_no_16gb_carrier_claim("live-supply-refresh.md", smd, errors)

    # Validate remote-solver-proofs.json with backend-specific execution evidence
    solvers_path = pack_root / "ee-pack" / "remote-solver-proofs.json"
    if solvers_path.is_file():
        solvers = json.loads(solvers_path.read_text(encoding="utf-8"))
        img_lock = json.loads(IMAGE_LOCK_PATH.read_text(encoding="utf-8"))
        if solvers.get("smoke_remote_pass") is not True:
            errors.append("remote-solver-proofs.json smoke_remote_pass != True")
        if solvers.get("image_lock_digest") != img_lock.get("image_id_sha256"):
            errors.append("remote-solver-proofs.json image_lock_digest != solvers/IMAGE_LOCK.json")
        checks = set(solvers.get("smoke_remote_checks") or [])
        if not set(EXPECTED_SMOKE_CHECKS).issubset(checks):
            errors.append("remote-solver-proofs.json smoke_remote_checks missing required tool entry")
        backends = solvers.get("backends") or {}
        if set(backends.keys()) != (set(EXPECTED_CARRIER_BACKENDS) | {"openEMS"}):
            errors.append("remote-solver-proofs.json unexpected backend keys")
        for name in EXPECTED_CARRIER_BACKENDS:
            b = backends.get(name) or {}
            if not str(b.get("fixture", "")).startswith("designs/phase4a-carrier/"):
                errors.append(f"remote-solver-proofs.json carrier backend {name} fixture not under designs/phase4a-carrier/")
            if b.get("exit_code") != 0 or b.get("ok") is not True or b.get("strict_failed") is not False or (b.get("summary") or {}).get("errors") != 0:
                errors.append(f"remote-solver-proofs.json carrier backend {name} did not cleanly PASS")
            facts = b.get("facts") or {}
            metrics = b.get("metrics") or {}
            if facts.get("solver_backend") != name:
                errors.append(f"remote-solver-proofs.json backend {name} facts.solver_backend mismatch")
            if name == "ngspice":
                if b.get("tool") != "ee-verify-mcp" or not (int(metrics.get("ngspice_elapsed_ms") or 0) > 0 and int(metrics.get("rails_checked") or 0) > 0 and int(metrics.get("truths_matched") or 0) > 0):
                    errors.append("remote-solver-proofs.json ngspice missing execution evidence")
            elif name == "ElmerSolver":
                if b.get("tool") != "thermal-mec-mcp" or not (int(metrics.get("elmer_elapsed_ms") or 0) > 0 and int(metrics.get("elmer_mesh_nodes") or 0) > 0):
                    errors.append("remote-solver-proofs.json ElmerSolver missing execution evidence")
            elif name == "dtc+qemu+renode":
                dts_sha = str(facts.get("generated_dts_sha256") or "")
                if b.get("tool") != "fw-hil-mcp" or not re.fullmatch(r"[0-9a-f]{64}", dts_sha) or not (int(metrics.get("hil_elapsed_ms") or 0) > 0 and int(metrics.get("pinmux_checked") or 0) > 0):
                    errors.append("remote-solver-proofs.json dtc+qemu+renode missing execution evidence")
        oe = backends.get("openEMS") or {}
        oe_facts = oe.get("facts") or {}
        oe_metrics = oe.get("metrics") or {}
        oe_sum = oe.get("summary") or {}
        if (oe.get("tool") != "rf-mcp"
                or oe.get("make_target") != "rf-smoke-remote"
                or oe.get("fixture") != "examples/sample-electrical-intent.json"
                or oe.get("exit_code") != 3
                or oe.get("ok") is not False
                or not (isinstance(oe_sum.get("errors"), int) and oe_sum["errors"] > 0)
                or oe_facts.get("solver_backend") != "openEMS"
                or not (int(oe_metrics.get("openems_elapsed_ms") or 0) > 0
                        and int(oe_metrics.get("openems_mesh_cells") or 0) > 0
                        and int(oe_metrics.get("bands_evaluated") or 0) > 0
                        and int(oe_metrics.get("harmonics_checked") or 0) > 0)):
            errors.append("remote-solver-proofs.json openEMS missing expected exit-3 reference-sample execution evidence")


def _check_no_16gb_carrier_claim(label: str, text: str, errors: list[str]) -> None:
    """Detect carrier LPDDR4X 16 GB misstatements across normalized Markdown/PDF/SVG text."""
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        nl = _normalize_md(line)
        if re.search(r"x\s*2\s*=\s*16\s*GB|2\s*x\s*8\s*GB", nl, re.I):
            errors.append(f"{label} overstates carrier LPDDR4X capacity as 16 GB (actual: 8 GB = 2x 4 GB)")
            return
        if re.search(r"16\s*GB[^;\n|]{0,50}U21\s*/\s*U22|U21\s*/\s*U22[^;\n|]{0,40}16\s*GB", nl, re.I):
            errors.append(f"{label} overstates carrier LPDDR4X (U21/U22) capacity as 16 GB (actual: 8 GB = 2x 4 GB)")
            return
        if re.search(r"16\s*GB\s+dual-?ch(?:annel)?\s+LPDDR4X", nl, re.I):
            if not re.search(r"\b(?:EVT1|target|upgrade\s+candidate)\b", nl, re.I):
                errors.append(f"{label} overstates LPDDR4X as 16 GB dual-channel without EVT1 target qualifier")
                return
        # Clause-level check (P1-C): any sentence/clause citing 16 GB must be qualified as EVT1/Phase 6/target/upgrade
        # and must NEVER bind 16 GB to carrier-specific identifiers.
        for clause in re.split(r"[;|]|(?<=[.!?])\s+(?=[A-Z0-9])", nl):
            if not re.search(r"\b16\s*GB\b", clause, re.I):
                continue
            # Allow explicit parenthetical Phase 6 upgrade option alongside carrier MPN (e.g. live-supply-refresh.md:14).
            scrubbed = re.sub(r"\(\s*or\s+Phase\s*6\b[^)]*16\s*GB\b[^)]*upgrade\s+candidates?[^)]*\)", "", clause, flags=re.I)
            if re.search(r"\b16\s*GB\b", scrubbed, re.I):
                if re.search(r"\b(?:Phase\s*4a|bench\s+carrier|Rev\s*A\.2|H9HCNNNCPMMLXR-NEE|U21/U22|locked\s+carrier|carrier\s+RAM)\b", scrubbed, re.I):
                    errors.append(f"{label} binds 16 GB to Phase 4a carrier in clause (actual: 8 GB = 2x 4 GB)")
                    return
                wrapped_target = (
                    label.lower().endswith(".pdf")
                    and scrubbed.rstrip().endswith("LPDDR4X/5")
                    and idx + 1 < len(lines)
                    and re.search(r"\btarget\b", lines[idx + 1], re.I)
                )
                if not wrapped_target and not re.search(r"\b(?:EVT1|Phase\s*6|target|upgrade\s+candidate|Q6422XM3BDGVK-U)\b|\$755/board", scrubbed, re.I):
                    errors.append(f"{label} contains unqualified 16 GB claim (must explicitly mark EVT1/Phase 6 target)")
                    return
    flat = _normalize_md_flat(text)
    if re.search(r"pairs an 8-core Rockchip RK3588S and 16 GB\b", flat, re.I):
        errors.append(f"{label} states 16 GB LPDDR4X unqualified (must distinguish 8 GB carrier vs 16 GB EVT1 target)")


def verify_leadership_and_pdfs(pack_root: Path, errors: list[str]) -> None:
    actual_bom_lock_sha = sha256_file(BOM_LOCK_PATH)

    # Check MARKETING-KIT.md (incl. Compute & Memory table row!)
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
            if pat.search(mk):
                errors.append(f"MARKETING-KIT.md AI-tell [{rule_id}] matched")
        _check_no_16gb_carrier_claim("MARKETING-KIT.md", mk, errors)
        if "8 GB" not in mk:
            errors.append("MARKETING-KIT.md missing 8 GB carrier RAM fact")
        cm_rows = re.findall(r"^\|\s*\*\*Compute & Memory\*\*\s*\|.*$", mk, re.M)
        if len(cm_rows) != 1:
            errors.append(f"MARKETING-KIT.md expected exactly 1 'Compute & Memory' row, got {len(cm_rows)}")
        else:
            cols = _parse_md_row(cm_rows[0])
            spec_norm = _normalize_md(cols[1]) if len(cols) >= 2 else ""
            for req in ("8 GB", "2x 4 GB", "U21/U22", "64 GB eMMC", "Phase 4a carrier"):
                if req not in spec_norm:
                    errors.append(f"MARKETING-KIT.md Compute & Memory row missing required carrier spec: {req}")
            if "16 GB" in spec_norm:
                clauses = [c.strip() for c in spec_norm.split(";")]
                for cl in clauses:
                    if "16 GB" in cl and ("U21/U22" in cl or "Phase 4a carrier" in cl or "EVT1 target" not in cl):
                        errors.append("MARKETING-KIT.md Compute & Memory row mixes 16 GB EVT1 target with carrier RAM")

    # Check DESIGN-BRIEF.md + strict canonical 4-row unsigned leadership table
    brief_md_path = pack_root / "leadership-pack" / "DESIGN-BRIEF.md"
    if brief_md_path.is_file():
        bmd = brief_md_path.read_text(encoding="utf-8")
        for tok in ("concept render", "not photographs", "partial", "GO", "HOLD", "NO-GO", "2026-12-22T04:19:13Z", "2026-12-22T04:20:56Z", "pcb-3d-iso.png", "8 GB", "3/3 carrier-fixture"):
            if tok.lower() not in bmd.lower():
                errors.append(f"DESIGN-BRIEF.md missing required token: {tok}")
        if re.search(r"\[[xX]\]", bmd):
            errors.append("DESIGN-BRIEF.md contains checked box [x]/[X] (forged leadership sign-off)")
        if len(re.findall(r"Formal Gate 1 Sign-Off Record", bmd, re.I)) != 1:
            errors.append("DESIGN-BRIEF.md expected exactly 1 'Formal Gate 1 Sign-Off Record' section")
        signoff_header_hits = 0
        for ln in bmd.splitlines():
            s = ln.strip()
            if re.match(r"^\|\s*[^|]+(?:\|[^|]+)+\|$", s):
                low = s.lower()
                if "role / reviewer" in low or ("decision" in low and "signature" in low):
                    signoff_header_hits += 1
        if signoff_header_hits != 1:
            errors.append(f"DESIGN-BRIEF.md expected exactly 1 leadership sign-off table header, got {signoff_header_hits}")
        sign_rows = _extract_md_section_table(bmd, "### Formal Gate 1 Sign-Off Record")
        if sign_rows is None or len(sign_rows) != len(EXPECTED_LEADERSHIP_ROLES):
            errors.append(f"DESIGN-BRIEF.md sign-off table expected exactly {len(EXPECTED_LEADERSHIP_ROLES)} rows, got {0 if sign_rows is None else len(sign_rows)}")
        else:
            for idx, (row, exp_role) in enumerate(zip(sign_rows, EXPECTED_LEADERSHIP_ROLES), 1):
                if len(row) != 6:
                    errors.append(f"DESIGN-BRIEF.md sign-off row {idx} column count {len(row)} != 6")
                    continue
                if row[0] != exp_role:
                    errors.append(f"DESIGN-BRIEF.md sign-off row {idx} role mismatch (expected {exp_role})")
                if row[1] != "" or row[3] != "" or row[4] != "" or row[5] != "":
                    errors.append(f"DESIGN-BRIEF.md sign-off row {idx} identity/conditions/date/signature must remain blank")
                if row[2] != "`[ ] GO  [ ] HOLD  [ ] NO-GO`":
                    errors.append(f"DESIGN-BRIEF.md sign-off row {idx} decision cell must be canonical unchecked '[ ] GO  [ ] HOLD  [ ] NO-GO'")
        for m in re.finditer(r"bom\.lock\.json`?\s+`?sha256:([0-9a-f]+)", bmd, re.I):
            if not actual_bom_lock_sha.startswith(m.group(1).lower()):
                errors.append(f"DESIGN-BRIEF.md bom.lock.json sha256 mismatch (expected prefix of {actual_bom_lock_sha[:12]})")
        _check_no_16gb_carrier_claim("DESIGN-BRIEF.md", bmd, errors)

    # PDF page counts (pinned exact 6 for DESIGN-BRIEF.pdf, exact 1 for ONE-PAGER.pdf)
    pdf_expectations: tuple[tuple[str, int, int], ...] = (
        ("leadership-pack/DESIGN-BRIEF.pdf", 6, 6),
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

    # Extracted text verification on DESIGN-BRIEF.pdf & ONE-PAGER.pdf
    for rel in ("leadership-pack/DESIGN-BRIEF.pdf", "leadership-pack/ONE-PAGER.pdf"):
        fp = pack_root / rel
        if not fp.is_file():
            continue
        txt = extract_pdf_text(fp)
        flat = re.sub(r"\s+", " ", txt)
        _check_no_16gb_carrier_claim(rel, txt, errors)
        if "8 GB" not in flat:
            errors.append(f"{rel} extracted text missing 8 GB carrier RAM")
        if re.search(r"\[[xX]\]", txt):
            errors.append(f"{rel} extracted text contains checked box [x]/[X]")
        if re.search(r"\bruns?\s+directly\s+on\s+bare\s+silicon\b", flat, re.I):
            errors.append(f"{rel} contains unbuilt present-tense runtime claim ('runs directly on bare silicon')")
        for m in re.finditer(r"\bat\s+(?:<=|≤)\s*\d+\s*[µu]A\b", flat, re.I):
            ctx = flat[max(0, m.start() - 40):m.end() + 40].lower()
            if not any(q in ctx for q in ("engineered", "target", "limit", "budget", "verify", "bench-verified")):
                errors.append(f"{rel} states leakage as measured fact without qualifier")
        for m in re.finditer(r"bom\.lock\.json\s+sha256:([0-9a-f]+)", flat, re.I):
            if not actual_bom_lock_sha.startswith(m.group(1).lower()):
                errors.append(f"{rel} bom.lock.json sha256 mismatch (expected prefix of {actual_bom_lock_sha[:12]})")
        if "DESIGN-BRIEF.pdf" in rel:
            if re.search(r"PASS\s*[—-]\s*4\s+backend", flat, re.I):
                errors.append(f"{rel} falsely labels 4 backends including openEMS exit-3 as PASS")
            for role in EXPECTED_PDF_LEADERSHIP_ROLES:
                if role not in flat:
                    errors.append(f"{rel} missing leadership sign-off role: {role}")
            unchecked_cnt = len(re.findall(r"\[\s*\]\s*GO\s+\[\s*\]\s*HOLD\s+\[\s*\]\s*NO-GO", flat))
            if unchecked_cnt != len(EXPECTED_LEADERSHIP_ROLES):
                errors.append(f"{rel} expected {len(EXPECTED_LEADERSHIP_ROLES)} unchecked GO/HOLD/NO-GO decision rows, got {unchecked_cnt}")
            # Exact blank Page 6 sign-off region check (rejects injected initials/names/dates/notes!)
            p6_proc = subprocess.run(
                ["pdftotext", "-layout", "-f", "6", "-l", "6", str(fp), "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            if p6_proc.returncode != 0:
                errors.append(f"{rel} pdftotext page 6 failed")
            else:
                p6 = p6_proc.stdout
                marker = "Leadership & Blind-EE Gate 1 Sign-Off Record"
                footer = "OpenPhone v1"
                if p6.count(marker) != 1 or footer not in p6.split(marker, 1)[1]:
                    errors.append(f"{rel} page 6 sign-off region missing or duplicated")
                else:
                    region = p6.split(marker, 1)[1].split(footer, 1)[0]
                    got_lines = tuple(re.sub(r"\s+", " ", ln).strip() for ln in region.splitlines() if ln.strip())
                    if got_lines != EXPECTED_PDF_SIGNOFF_LINES:
                        errors.append(f"{rel} page 6 sign-off table does not match canonical blank unsigned layout (got {len(got_lines)} lines)")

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
        return [redact_diagnostic(f"missing directory: {pack_root}")]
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
    return [redact_diagnostic(e) for e in errors]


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


def _replace_xlsx_cell_val(xlsx_path: Path, member: str, cell_ref: str, new_val: str) -> None:
    def _edit(xml_txt: str) -> str:
        pat = re.compile(rf'(<c\b[^>]*\br="{re.escape(cell_ref)}"[^>]*>.*?<v>)([^<]*)(</v>)', re.S)
        new_txt, count = pat.subn(rf"\g<1>{new_val}\g<3>", xml_txt, count=1)
        if count != 1:
            raise AssertionError(f"Could not locate numeric cell {cell_ref} in {member}")
        return new_txt
    _replace_xlsx_member_str(xlsx_path, member, _edit)


def _inject_xlsx_cell_formula(xlsx_path: Path, member: str, cell_ref: str, formula: str) -> None:
    def _edit(xml_txt: str) -> str:
        pat = re.compile(rf'(<c\b[^>]*\br="{re.escape(cell_ref)}"[^>]*>)(<v>[^<]*</v>)(</c>)', re.S)
        new_txt, count = pat.subn(rf"\g<1><f>{formula}</f>\g<2>\g<3>", xml_txt, count=1)
        if count != 1:
            raise AssertionError(f"Could not inject formula into literal cell {cell_ref} in {member}")
        return new_txt
    _replace_xlsx_member_str(xlsx_path, member, _edit)


# --- Top-level picklable mutation helpers for ProcessPoolExecutor (macOS spawn) ---

def _m_csv_price(p: Path) -> None:
    fp = p / "ee-pack/bom/BOM.csv"
    fp.write_text(fp.read_text("utf-8").replace("54.7131", "99.9999", 1), "utf-8")


def _m_xlsx_sum(p: Path) -> None:
    _replace_xlsx_member_str(
        p / "ee-pack/bom/BOM.xlsx",
        "xl/worksheets/sheet1.xml",
        lambda s: s.replace("SUM('Procurement BOM (80)'!G2:G81)", "SUM('Procurement BOM (80)'!G2:G80)", 1),
    )


def _m_xlsx_cpl_u1_rot(p: Path) -> None:
    _replace_xlsx_cell_val(p / "ee-pack/bom/BOM.xlsx", "xl/worksheets/sheet3.xml", "I171", "180.0")


def _m_xlsx_u26_amort100(p: Path) -> None:
    _replace_xlsx_cell_val(p / "ee-pack/bom/BOM.xlsx", "xl/worksheets/sheet2.xml", "H68", "999.0")


def _m_xlsx_cpl_u1_formula(p: Path) -> None:
    _inject_xlsx_cell_formula(p / "ee-pack/bom/BOM.xlsx", "xl/worksheets/sheet3.xml", "I171", "180")


def _m_xlsx_u26_formula(p: Path) -> None:
    _inject_xlsx_cell_formula(p / "ee-pack/bom/BOM.xlsx", "xl/worksheets/sheet2.xml", "H68", "999")


def _m_bom_md_outlay(p: Path) -> None:
    fp = p / "ee-pack/bom/BOM.md"
    fp.write_text(fp.read_text("utf-8").replace("$12,050.68390", "$1,050.68390", 1), "utf-8")


def _m_bom_md_u1_unit_price(p: Path) -> None:
    fp = p / "ee-pack/bom/BOM.md"
    fp.write_text(fp.read_text("utf-8").replace("`$54.71310`", "`$99.99990`", 1), "utf-8")


def _m_ibom_coord(p: Path) -> None:
    fp = p / "ee-pack/bom/ibom.html"
    txt = fp.read_text("utf-8")
    txt = re.sub(r'("ref":"U1"[^}]*"x":)-?[0-9.]+', r"\g<1>99.99", txt, count=1)
    fp.write_text(txt, "utf-8")


def _m_ibom_side_top(p: Path) -> None:
    fp = p / "ee-pack/bom/ibom.html"
    txt = fp.read_text("utf-8")
    txt = re.sub(r'("ref":"U1"[^}]*"side":)"F"', r'\g<1>"top"', txt, count=1)
    fp.write_text(txt, "utf-8")


def _m_an37(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    fp.write_text(fp.read_text("utf-8").replace("`AN37` | `VSS_498` | `ground` | `GND`", "`AN37` | `VSS_498` | `ground` | `MIPI_CLK`", 1), "utf-8")


def _m_u1_wired_171(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    fp.write_text(fp.read_text("utf-8").replace("(`170` total wired balls)", "(`171` total wired balls)", 1), "utf-8")


def _m_rs1_vdrop(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    fp.write_text(fp.read_text("utf-8").replace("**`28.99 mV` (`0.763%`)**", "**`88.99 mV` (`0.763%`)**", 1), "utf-8")


def _m_tp11_stale(p: Path) -> None:
    fp = p / "ee-pack/BRINGUP.md"
    fp.write_text(
        fp.read_text("utf-8").replace(
            "VDD_CAM_1V8 bench probe (probe J4.15 for VDD_CAM_2V8, J4.16/TP11 for VDD_CAM_1V8, J4.17 for VDD_CAM_1V2)",
            "VDD_CAM_2V8/1V2/1V8 probe",
            1,
        ),
        "utf-8",
    )


def _m_forge_disp(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    fp.write_text(fp.read_text("utf-8").replace("[ ] APPROVED FOR REV A.2 FAB", "[x] APPROVED FOR REV A.2 FAB", 1), "utf-8")


def _m_dup_row1(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    txt = fp.read_text("utf-8")
    m = re.search(r"^\|\s*\*\*`#1`\*\*.*$", txt, re.M)
    assert m
    fp.write_text(txt.replace(m.group(0), m.group(0) + "\n" + m.group(0), 1), "utf-8")


def _m_sig_filled(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    fp.write_text(fp.read_text("utf-8").replace("- **Lead Blind EE Reviewer:** `________________________________________`", "- **Lead Blind EE Reviewer:** `J. Doe`", 1), "utf-8")


def _m_dup_pop_sig(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    target = "- **Signature:** `_____________________________________________________`"
    fp.write_text(fp.read_text("utf-8").replace(target, target + "\n- **Signature:** `J. Doe`", 1), "utf-8")


def _m_disp_trailing_approval(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    fp.write_text(
        fp.read_text("utf-8").replace("- **Disposition:**", "- **Disposition:** APPROVED FOR REV A.2 FAB", 1),
        "utf-8",
    )


def _m_sig_colon_outside_bold(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    target = "- **Signature:** `_____________________________________________________`"
    fp.write_text(fp.read_text("utf-8").replace(target, target + "\n- **Signature**: Sample Reviewer", 1), "utf-8")


def _m_forge_lead(p: Path) -> None:
    fp = p / "leadership-pack/DESIGN-BRIEF.md"
    fp.write_text(fp.read_text("utf-8").replace("[ ] GO  [ ] HOLD  [ ] NO-GO", "[x] GO  [ ] HOLD  [ ] NO-GO", 1), "utf-8")


def _m_plaintext_go(p: Path) -> None:
    fp = p / "leadership-pack/DESIGN-BRIEF.md"
    old = "| Blind Electrical Engineer (Pre-Fab `#1–#5`) | | `[ ] GO  [ ] HOLD  [ ] NO-GO` | | | |"
    new = "| Blind Electrical Engineer (Pre-Fab `#1–#5`) | J. Doe | GO | Approved | 2026-12-22 | /s/ JD |"
    fp.write_text(fp.read_text("utf-8").replace(old, new, 1), "utf-8")


def _m_missing_role(p: Path) -> None:
    fp = p / "leadership-pack/DESIGN-BRIEF.md"
    old = "\n| Program / Executive Sponsor (Budget & PO Release) | | `[ ] GO  [ ] HOLD  [ ] NO-GO` | | | |"
    fp.write_text(fp.read_text("utf-8").replace(old, "", 1), "utf-8")


def _m_second_signed_table(p: Path) -> None:
    fp = p / "leadership-pack/DESIGN-BRIEF.md"
    extra = (
        "\n\n| Role / Reviewer | Name | Decision | Conditions / Notes | Date | Signature |\n"
        "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
        "| Blind Electrical Engineer | J. Doe | GO | Approved | 2026-12-22 | /s/ JD |\n"
    )
    fp.write_text(fp.read_text("utf-8") + extra, "utf-8")


def _m_pdf_signed_initials(p: Path) -> None:
    fp = p / "leadership-pack/DESIGN-BRIEF.pdf"
    pdf = fp.read_bytes()
    m_xref = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", pdf)
    assert m_xref, "Could not locate startxref in DESIGN-BRIEF.pdf"
    prev_xref = int(m_xref.group(1))
    m_page = next(
        (
            m for m in re.finditer(rb"(\d+)\s+0\s+obj\s*(<</Type\s*/Page(?!s)\b(?:(?!endobj).)*?>>)\s*endobj", pdf, re.S)
            if b"/Contents 393 0 R" in m.group(2)
        ),
        None,
    )
    assert m_page is not None, "Could not locate page 6 object"
    page_num = int(m_page.group(1))
    page_dict = m_page.group(2)
    m_root = re.search(rb"/Root\s+(\d+\s+\d+\s+R)", pdf[prev_xref:])
    assert m_root, "Could not locate /Root in trailer"
    m_size = re.search(rb"/Size\s+(\d+)", pdf[prev_xref:])
    assert m_size, "Could not locate /Size in trailer"
    base_id = int(m_size.group(1))
    id_pref, id_font, id_stream = base_id, base_id + 1, base_id + 2
    page_dict_mod, n1 = re.subn(
        rb"(/Contents\s+)393 0 R",
        rf"\g<1>[{id_pref} 0 R 393 0 R {id_stream} 0 R]".encode("ascii"),
        page_dict,
        count=1,
    )
    assert n1 == 1
    page_dict_mod, n2 = re.subn(
        rb"(/F392\s+392\s+0\s+R)(>>>>)",
        rf"\g<1>\n/FTEST {id_font} 0 R\g<2>".encode("ascii"),
        page_dict_mod,
        count=1,
    )
    assert n2 == 1
    prefix = b"q\n"
    overlay = b"Q\nq\nBT /FTEST 8 Tf 515 184 Td (JD) Tj ET\nQ\n"
    buf = bytearray(pdf)
    buf.extend(b"\n")
    off_page = len(buf)
    buf.extend(f"{page_num} 0 obj\n".encode("ascii") + page_dict_mod + b"\nendobj\n")
    off_pref = len(buf)
    buf.extend(
        f"{id_pref} 0 obj\n<</Length {len(prefix)}>>\nstream\n".encode("ascii")
        + prefix
        + b"endstream\nendobj\n"
    )
    off_font = len(buf)
    buf.extend(f"{id_font} 0 obj\n<</Type /Font /Subtype /Type1 /BaseFont /Helvetica>>\nendobj\n".encode("ascii"))
    off_stream = len(buf)
    buf.extend(
        f"{id_stream} 0 obj\n<</Length {len(overlay)}>>\nstream\n".encode("ascii")
        + overlay
        + b"endstream\nendobj\n"
    )
    xref_pos = len(buf)
    buf.extend(
        (
            f"xref\n"
            f"{page_num} 1\n{off_page:010d} 00000 n \n"
            f"{id_pref} 3\n{off_pref:010d} 00000 n \n{off_font:010d} 00000 n \n{off_stream:010d} 00000 n \n"
            f"trailer\n<</Size {base_id + 3} /Root {m_root.group(1).decode('ascii')} /Prev {prev_xref}>>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    fp.write_bytes(bytes(buf))


def _m_16gb_supply(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.json"
    d = json.loads(fp.read_text("utf-8"))
    for s in d["skus"]:
        if s["mpn"] == "H9HCNNNCPMMLXR-NEE":
            s["role"] = "8 GB LPDDR4X-4266 RAM (x2 = 16 GB, 200-FBGA)"
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_16gb_brief(p: Path) -> None:
    fp = p / "leadership-pack/DESIGN-BRIEF.md"
    fp.write_text(fp.read_text("utf-8") + "\nCarrier uses 16 GB dual-channel LPDDR4X (U21/U22).\n", "utf-8")


def _m_mk_r1_16gb_row(p: Path) -> None:
    fp = p / "leadership-pack/MARKETING-KIT.md"
    txt = fp.read_text("utf-8")
    old_pat = r"^\|\s*\*\*Compute & Memory\*\*.*$"
    r1_row = (
        "| **Compute & Memory** | Rockchip `RK3588S` (`4×A76 + 4×A55`, 6 TOPS NPU), "
        "`16 GB` dual-channel LPDDR4X (`U21`/`U22`), `>= 128 GB` EVT1 storage + microSD | "
        "`ADR 0007`, `PRODUCT.md`, `designs/phase4a-carrier/bom.lock.json` |"
    )
    new_txt, n = re.subn(old_pat, r1_row, txt, count=1, flags=re.M)
    assert n == 1
    fp.write_text(new_txt, "utf-8")


def _m_supply_md_r1_alt(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.md"
    txt = fp.read_text("utf-8")
    txt = txt.replace(
        "## LPDDR4X `64 Gbit` (`16 GB` EVT1 Upgrade Candidates — DigiKey v4 Only)",
        "## LPDDR4X 8 GB (200-FBGA) Western Alternate Search Results",
        1,
    )
    txt = txt.replace("NOT direct `32 Gbit` drop-ins", "pin-compatible 64 Gbit alternates", 1)
    fp.write_text(txt, "utf-8")


def _m_supply_dram_replaced(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.json"
    d = json.loads(fp.read_text("utf-8"))
    rk = dict(next(s for s in d["skus"] if s["mpn"] == "RK3588S"))
    d["skus"] = [rk if s["mpn"] == "H9HCNNNCPMMLXR-NEE" else s for s in d["skus"]]
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_supply_summary_15(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.json"
    d = json.loads(fp.read_text("utf-8"))
    d["summary"]["western_digikey_in_stock_count"] = 15
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_ngspice_fail(p: Path) -> None:
    fp = p / "ee-pack/remote-solver-proofs.json"
    d = json.loads(fp.read_text("utf-8"))
    d["backends"]["ngspice"]["ok"] = False
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_openems_strip(p: Path) -> None:
    fp = p / "ee-pack/remote-solver-proofs.json"
    d = json.loads(fp.read_text("utf-8"))
    oe = d["backends"]["openEMS"]
    oe.pop("facts", None)
    oe.pop("metrics", None)
    oe.pop("summary", None)
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_cred_raw_pdf(p: Path) -> None:
    fp = p / "leadership-pack/ONE-PAGER.pdf"
    tok = "Authoriz" + "ation: Bear" + "er " + "SYNTH" + "ETICTESTTOKEN9999"
    fp.write_bytes(fp.read_bytes() + f"\n% {tok}\n".encode("ascii"))


def _m_cred_zlib_pdf(p: Path) -> None:
    fp = p / "leadership-pack/ONE-PAGER.pdf"
    tok = "api_" + "key=" + "SYNTH" + "ETICAPIKEY123456"
    comp = zlib.compress(f"{tok}\n".encode("ascii"))
    fp.write_bytes(fp.read_bytes() + b"\n999 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + comp + b"\nendstream\nendobj\n")


def _m_cred_xlsx(p: Path) -> None:
    tok = "client_" + "secret=" + "SYNTH" + "ETICSECRET12345"
    _replace_xlsx_member_str(
        p / "ee-pack/bom/BOM.xlsx",
        "docProps/app.xml",
        lambda s: s.replace("</Properties>", f"<Notes>{tok}</Notes></Properties>"),
    )


def _m_cred_dram_role(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.json"
    d = json.loads(fp.read_text("utf-8"))
    tok = "api_" + "key=" + "SYNTH" + "ETICDRAMROLE9876"
    for s in d["skus"]:
        if s["mpn"] == "H9HCNNNCPMMLXR-NEE":
            s["role"] = f"bad {tok}"
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_cred_supply_mpn(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.json"
    d = json.loads(fp.read_text("utf-8"))
    tok = "Authoriz" + "ation: Bear" + "er " + "SYNTH" + "ETICMPNTOK7777"
    d["skus"][0]["mpn"] = f"BAD_{tok}"
    fp.write_text(json.dumps(d, indent=2), "utf-8")


def _m_cred_ee_reviewer(p: Path) -> None:
    fp = p / "ee-pack/EE-SIGNOFF-CHECKLIST.md"
    tok = "client_" + "secret=" + "SYNTH" + "ETICREVSECRET42"
    fp.write_text(
        fp.read_text("utf-8").replace(
            "- **Lead Blind EE Reviewer:** `________________________________________`",
            f"- **Lead Blind EE Reviewer:** `{tok}`",
            1,
        ),
        "utf-8",
    )


def _m_cred_ibom_url(p: Path) -> None:
    fp = p / "ee-pack/bom/ibom.html"
    secret = "SYNTH" + "ETICURLKEY5555"
    url = "htt" + "ps://example.invalid/bom?api_" + f"key={secret}"
    fp.write_text(fp.read_text("utf-8").replace("</body>", f"<!-- {url} --></body>", 1), "utf-8")


def _m_mk_subhead_16gb_carrier(p: Path) -> None:
    fp = p / "leadership-pack/MARKETING-KIT.md"
    fp.write_text(
        fp.read_text("utf-8").replace(
            "(`8 GB` `2× 4 GB` LPDDR4X on the Phase 4a bench carrier; `16 GB` EVT1 target)",
            "(`16 GB` LPDDR4X on the Phase 4a bench carrier)",
            1,
        ),
        "utf-8",
    )


def _m_supply_md_summary_16gb_total(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.md"
    fp.write_text(
        fp.read_text("utf-8").replace("`2× 32 Gbit / 4 GB = 8 GB total`", "`2× 64 Gbit / 8 GB = 16 GB total`", 1),
        "utf-8",
    )


def _m_supply_md_callout_64gbit_carrier(p: Path) -> None:
    fp = p / "ee-pack/live-supply-refresh.md"
    fp.write_text(
        fp.read_text("utf-8").replace(
            "**`32 Gbit (4 GB)` per IC = `8 GB total (2× 4 GB)`**",
            "**`64 Gbit (8 GB)` per IC = `16 GB total (2× 8 GB)`**",
            1,
        ),
        "utf-8",
    )


def _m_ai_tell_mk(p: Path) -> None:
    fp = p / "leadership-pack/MARKETING-KIT.md"
    fp.write_text(fp.read_text("utf-8") + "\nIt's not a phone, it's a platform!\n", "utf-8")


MUTATIONS: tuple[tuple[str, Callable[[Path], None], str, bool], ...] = (
    ("bom_csv_u1_price_tamper", _m_csv_price, "BOM.csv", False),
    ("bom_xlsx_sum_range_tamper", _m_xlsx_sum, "BOM.xlsx", False),
    ("bom_xlsx_cpl_u1_rot_180", _m_xlsx_cpl_u1_rot, "CPL!I171", False),
    ("bom_xlsx_cpl_u1_formula_bypass", _m_xlsx_cpl_u1_formula, "Placements CPL (213)!I171 contains unauthorized formula", False),
    ("bom_xlsx_u26_amort100_999", _m_xlsx_u26_amort100, "Procurement!H68", False),
    ("bom_xlsx_u26_formula_bypass", _m_xlsx_u26_formula, "Procurement BOM (80)!H68 contains unauthorized formula", False),
    ("bom_md_outlay_tamper", _m_bom_md_outlay, "BOM.md", False),
    ("bom_md_u1_unit_price_tamper", _m_bom_md_u1_unit_price, "Unit @5 mismatch", False),
    ("ibom_u1_coord_tamper", _m_ibom_coord, "ibom.html coordinate mismatch", False),
    ("ibom_u1_side_top_tamper", _m_ibom_side_top, "ibom.html side mismatch", False),
    ("checklist_an37_tamper", _m_an37, "Section 2B mismatch", False),
    ("checklist_u1_wired_171_summary", _m_u1_wired_171, "U1 summary mismatch", False),
    ("checklist_rs1_vdrop_tamper", _m_rs1_vdrop, "RS1 Drop @ I_max mismatch", False),
    ("bringup_tp11_stale_three_rail", _m_tp11_stale, "TP11", False),
    ("checklist_forge_final_disposition", _m_forge_disp, "checked box", False),
    ("checklist_duplicate_row_1", _m_dup_row1, "expected exactly 1 row for #1", False),
    ("checklist_populated_reviewer", _m_sig_filled, "Lead Blind EE Reviewer", False),
    ("checklist_duplicate_populated_signature", _m_dup_pop_sig, "expected exactly 1 'Signature' field", False),
    ("checklist_disposition_trailing_approval", _m_disp_trailing_approval, "Disposition line must match exact canonical unchecked options", False),
    ("checklist_sig_colon_outside_bold", _m_sig_colon_outside_bold, "expected exactly 1 'Signature' field", False),
    ("design_brief_forge_go", _m_forge_lead, "checked box", False),
    ("design_brief_plaintext_go", _m_plaintext_go, "identity/conditions/date/signature must remain blank", False),
    ("design_brief_missing_role", _m_missing_role, "expected exactly 4 rows", False),
    ("design_brief_second_signed_table", _m_second_signed_table, "expected exactly 1 leadership sign-off table header", False),
    ("design_brief_pdf_signed_initials", _m_pdf_signed_initials, "page 6 sign-off table does not match canonical blank unsigned layout", False),
    ("supply_16gb_carrier_claim", _m_16gb_supply, "misstates carrier RAM", False),
    ("brief_16gb_carrier_claim", _m_16gb_brief, "overstates carrier LPDDR4X", False),
    ("marketing_kit_r1_16gb_row", _m_mk_r1_16gb_row, "16 GB", False),
    ("marketing_kit_subhead_16gb_carrier", _m_mk_subhead_16gb_carrier, "16 GB", False),
    ("supply_md_summary_16gb_total", _m_supply_md_summary_16gb_total, "live-supply-refresh.md", False),
    ("supply_md_callout_64gbit_carrier", _m_supply_md_callout_64gbit_carrier, "16 GB", False),
    ("supply_md_r1_dropin_64gbit", _m_supply_md_r1_alt, "live-supply-refresh.md", False),
    ("supply_dram_sku_replaced", _m_supply_dram_replaced, "duplicate MPN", False),
    ("supply_digikey_summary_15", _m_supply_summary_15, "western_digikey_in_stock_count mismatch", False),
    ("solver_ngspice_ok_false", _m_ngspice_fail, "ngspice did not cleanly PASS", False),
    ("solver_openems_strip_evidence", _m_openems_strip, "openEMS missing expected exit-3", False),
    ("pdf_raw_bearer_cred", _m_cred_raw_pdf, "credential_pattern", True),
    ("pdf_compressed_api_key_cred", _m_cred_zlib_pdf, "credential_pattern", True),
    ("xlsx_xml_client_secret_cred", _m_cred_xlsx, "credential_pattern", True),
    ("cred_in_dram_role", _m_cred_dram_role, "credential_pattern", True),
    ("cred_in_supply_mpn", _m_cred_supply_mpn, "credential_pattern", True),
    ("cred_in_ee_reviewer", _m_cred_ee_reviewer, "credential_pattern", True),
    ("cred_in_ibom_url", _m_cred_ibom_url, "credential_pattern", True),
    ("marketing_kit_ai_tell", _m_ai_tell_mk, "AI-tell", False),
)


def _run_one_mutation(spec: tuple[str, Callable[[Path], None], str, bool]) -> tuple[str, bool, str]:
    name, fn, expected_substr, check_cli_redaction = spec
    with tempfile.TemporaryDirectory(prefix="gate1-selftest.") as tmp:
        tmp_pack = Path(tmp) / "gate1-review-pack"
        shutil.copytree(PACK_ROOT, tmp_pack)
        fn(tmp_pack)
        _write_reindexed(tmp_pack)  # Reindex so stale SHA-256 can NEVER mask missing parity checks!
        if check_cli_redaction:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--pack-root", str(tmp_pack)],
                capture_output=True,
                text=True,
                check=False,
            )
            combined = proc.stdout + proc.stderr
            if proc.returncode == 0:
                return (name, False, "unexpectedly exited 0 after reindex")
            if expected_substr not in combined:
                return (name, False, f"failed for wrong reason (expected {expected_substr!r}): {combined[:220]}")
            if "SYNTH" + "ETIC" in combined:
                return (name, False, "CLI stdout/stderr leaked synthetic secret value!")
            first_err = next((ln.strip() for ln in combined.splitlines() if ln.strip().startswith("- ")), combined.splitlines()[0])
            return (name, True, first_err[:110])

        errs = run_all_checks(tmp_pack)
        if not errs:
            return (name, False, "unexpectedly PASSED after reindex")
        if not any(expected_substr in e for e in errs):
            return (name, False, f"failed for wrong reason (expected {expected_substr!r}): {errs}")
        return (name, True, errs[0][:110])


def run_self_test() -> int:
    base_errs = run_all_checks(PACK_ROOT)
    if base_errs:
        print(redact_diagnostic(f"[FAIL] --self-test aborted: live pack is not green: {base_errs}"), file=sys.stderr)
        return 1

    workers = min(8, max(2, os.cpu_count() or 2))
    failures: list[str] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_run_one_mutation, MUTATIONS))
    for name, ok, detail in results:
        if ok:
            print(f"  [PASS negative] {name}: {detail}")
        else:
            failures.append(f"{name}: {detail}")

    if failures:
        print(redact_diagnostic(f"[FAIL] Gate 1 --self-test failed ({len(failures)}):"), file=sys.stderr)
        for f in failures:
            print(redact_diagnostic(f"  - {f}"), file=sys.stderr)
        return 1

    print(f"[PASS] check_gate1_review_pack.py --self-test ({len(MUTATIONS)}/{len(MUTATIONS)} reindexed mutations caught)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify (or index) Phase 4 Exit / Gate 1 Review Pack.")
    parser.add_argument("--write-index", action="store_true", help="Regenerate GATE1-INDEX.md before checking.")
    parser.add_argument("--self-test", action="store_true", help="Run reindexed negative mutation suite.")
    parser.add_argument("--pack-root", type=Path, default=PACK_ROOT, help="Override review pack root path.")
    args = parser.parse_args()

    try:
        if args.self_test:
            return run_self_test()

        pack_root = args.pack_root.resolve()
        index_path = pack_root / "GATE1-INDEX.md"
        if args.write_index:
            index_path.write_text(generate_index_markdown(pack_root), encoding="utf-8")
            rel = index_path.relative_to(REPO_ROOT) if index_path.is_relative_to(REPO_ROOT) else index_path.name
            print(f"[gate1-check] Wrote {rel}")

        errors = run_all_checks(pack_root)
        if errors:
            print(f"[FAIL] Gate 1 Review Pack check failed ({len(errors)} error(s)):", file=sys.stderr)
            for err in errors:
                print(redact_diagnostic(f"  - {err}"), file=sys.stderr)
            return 1

        print(
            f"[PASS] Gate 1 Review Pack verified ({len(REQUIRED_FILES)} deliverables + GATE1-INDEX.md, "
            f"SHA-256 exact, full BOM/XLSX/CPL/BOM.md/iBOM/U1/DC-IR/BRINGUP parity, unsigned #1-#5/#9 + 4-role table, "
            f"8 GB carrier RAM consistent, supply MD+JSON & solver evidence verified, PDF claims & AI-tells clean, "
            f"deep binary+text hygiene & redaction clean)"
        )
        return 0
    except Exception as exc:
        print(redact_diagnostic(f"[FAIL] unhandled {type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
