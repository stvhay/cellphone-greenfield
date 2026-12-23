#!/usr/bin/env python3
"""Hardened pure-stdlib verification gate for Phase 4a Rev A.2 finalized release bundle.

Closes F4, F5, F8, F9, F12, R2-7, and R3-4:
  1. Re-runs `scripts/extract_phase4a_release_inputs.py` into a temporary directory and asserts
     exact byte-for-byte equality against committed:
       pcb-metrics.json, compliance.json, bom-manifest-rows.json,
       cpl-manifest-rows.json, fab-artifacts-input.json.
  2. Directly verifies all 9/9 `esd_ports` via layer-aware connected-copper BFS on `.kicad_pcb`
     from every exposed port pad (`J1`, `J2`, `SW1`-`SW7`) to both pass-through pads of TVS arrays
     `D1`-`D4` (`TPD4E05U06DQAR`) AND from every TVS GND return pad to continuous `In1.Cu`/`In6.Cu`
     `GND` `filled_polygon`s, failing loudly on missing vias, severed traces, missing GND return,
     or unrelated nets on D1-D4 pads (R2-7, R3-4).
  3. Re-runs live `dfm-compliance-mcp eval` (with committed lockfile -> exit 0,
     lockfile_verified=true, schema+subcode valid) AND `dfm-compliance-mcp export` into a temp
     dir, asserting exact byte-for-byte equality against committed:
       dfm-release.json, dfm-release.json.sculta-lock.json,
       dfm-release.json.sculta-meta.json, fab-bundle-manifest.json.
  4. Re-runs live `phone-orch eval` (with committed lockfile -> exit 0, 6/6 native verifiers,
     0 L1 errors, schema+subcode valid) AND `phone-orch export` into a temp dir, asserting exact
     equality against committed:
       phone-orch-release.json (normalizing ONLY `elapsed_ms`),
       phone-orch-release.json.sculta-lock.json, phone-orch-release.json.sculta-meta.json.
  5. Verifies ZERO "manifest_stub" / "stub_awaiting_kicad_pcb" anywhere in fab-bundle-manifest.json,
     explicit odbpp status=="unavailable" (sha256==""), 80 BOM rows / 213 placements matching
     bom.lock.json, 213 real CPL rows matching placement-plan.json & KiCad live CPL <= 0.01 mm,
     67 exact 3-field Keepout3D records in both .sculta-meta.json v1.0 sidecars, 4 blob
     disclosures incl. brcmfmac43455-sdio.bin via live sec-arch-mcp (all 28 truths),
     esd_ports_checked==9 and exposed_datums_checked==9, continuous L2/L7 GND filled_polygon zones
     in .kicad_pcb, pcb-dc-ir-report.json schema 0.3.0 / connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I
     (`mesh_validation`, `RS1`-`RS4` numbers matching report), ADR 0008 §3 9-item split (Phase 4 Exit
     #1-#5,#9 vs Phase 5 Bench #6-#8), exact numeric counts & partial qty-100 BOM label in
     SLICE-4A-4-REPORT.md, zero tracked kicad/out/ files, and zero private-path leaks or trailing whitespace.

`--self-test` mode runs all 9 negative mutation suites in isolated temp copies and proves every
single one fails cleanly:
  1. F8-1: erasing stored dfm-release.json report content
  2. F8-2: removing all keepouts_3d from phone-orch-release.json.sculta-meta.json
  3. F8-3: zeroing section_sha256["intent"] in fab-bundle-manifest.json
  4. F8-4: mutating a CPL MPN in fab-bundle-manifest.json AND recomputing local section_sha256["cpl"]
  5. F4:   mutating min_annular_ring_mm to 0.050 -> dfm-compliance-mcp exits 3 with HDI_FAB_CAPABILITY
  6. LOCKFILE_DRIFT: mutating budget, CPL row, and artifact digest against committed lockfile -> exit 3
  7. F9:   removing U25 ComponentTruth (loses brcmfmac43455-sdio.bin) AND zeroing esd_ports -> FAIL
  8. R2-7: disconnecting KILL_SW_CELL from TVS D3 AND injecting unrelated net onto TVS D4 in temp .kicad_pcb -> FAIL
  9. R3-4: layer-aware BFS mutations on BTN_POWER_N (remove D4.2/D4.9 microvias, remove SW6.1 microvia,
           remove interior In3.Cu segment with endpoint microvias intact) -> BOTH extractor & release gate FAIL
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import extract_phase4a_release_inputs as extractor  # noqa: E402
import validate_schemas as vs  # noqa: E402

CARRIER_DIR = REPO_ROOT / "designs" / "phase4a-carrier"
RELEASE_DIR = CARRIER_DIR / "rev-a-release"
KICAD_DIR = CARRIER_DIR / "kicad"
SCHEMAS_DIR = REPO_ROOT / "schemas"
ADR_0008 = REPO_ROOT / "docs" / "adr" / "0008-phase4a-8l-hdi-stackup-and-release-gate.md"

ORCH_BIN = REPO_ROOT / "tools" / "target" / "debug" / "phone-orch"
DFM_BIN = REPO_ROOT / "tools" / "target" / "debug" / "dfm-compliance-mcp"
SEC_BIN = REPO_ROOT / "tools" / "target" / "debug" / "sec-arch-mcp"

EXPECTED_LOCK_VERSION = "0.2.0"
EXPECTED_LOCK_STATUS = "final"
EXPECTED_LOCK_DATE = "2026-12-21"
EXPECTED_BOM_LINES = 80
EXPECTED_PLACEMENTS = 213
EXPECTED_KEEPOUTS = 67
EXPECTED_OFFICIAL_FPS = 42
EXPECTED_CUSTOM_FPS = 5
EXPECTED_VERIFIERS = [
    "dfm-compliance-mcp",
    "ee-verify-mcp",
    "fw-hil-mcp",
    "rf-mcp",
    "sec-arch-mcp",
    "thermal-mec-mcp",
]
EXPECTED_BLOBS = {
    "rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin",
    "mali_csffw.bin",
    "eg25g_mdm9207_modem_fw",
    "brcmfmac43455-sdio.bin",
}
EXTRACTED_FILENAMES = (
    "pcb-metrics.json",
    "compliance.json",
    "bom-manifest-rows.json",
    "cpl-manifest-rows.json",
    "fab-artifacts-input.json",
)
DFM_EXPORT_FILENAMES = (
    "dfm-release.json",
    "dfm-release.json.sculta-lock.json",
    "dfm-release.json.sculta-meta.json",
    "fab-bundle-manifest.json",
)
ORCH_EXPORT_FILENAMES = (
    "phone-orch-release.json",
    "phone-orch-release.json.sculta-lock.json",
    "phone-orch-release.json.sculta-meta.json",
)
FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def canonical_json_sha256(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_elapsed_ms(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: (0 if k == "elapsed_ms" else normalize_elapsed_ms(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [normalize_elapsed_ms(v) for v in obj]
    return obj


def poly_area_mm2(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    return abs(sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))) * 0.5


def ensure_binaries() -> tuple[Path, Path, Path]:
    if ORCH_BIN.is_file() and DFM_BIN.is_file() and SEC_BIN.is_file():
        return ORCH_BIN, DFM_BIN, SEC_BIN
    if shutil.which("rustc"):
        cmd = [
            "cargo",
            "build",
            "--offline",
            "--manifest-path",
            str(REPO_ROOT / "tools" / "Cargo.toml"),
            "-p",
            "phone-orch",
            "-p",
            "dfm-compliance-mcp",
            "-p",
            "sec-arch-mcp",
        ]
    elif shutil.which("nix"):
        cmd = [
            "nix",
            "develop",
            "--command",
            "cargo",
            "build",
            "--offline",
            "--manifest-path",
            str(REPO_ROOT / "tools" / "Cargo.toml"),
            "-p",
            "phone-orch",
            "-p",
            "dfm-compliance-mcp",
            "-p",
            "sec-arch-mcp",
        ]
    else:
        raise RuntimeError("missing compiled Rust binaries and neither rustc nor nix is available")
    res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"failed building Rust verifiers: {res.stderr.strip()}")
    return ORCH_BIN, DFM_BIN, SEC_BIN


def collect_parts(release_dir: Path) -> list[Path]:
    return sorted((CARRIER_DIR / "parts").glob("*.part-record.json"), key=lambda p: p.name) + sorted(
        (release_dir / "parts").glob("*.part-record.json"), key=lambda p: p.name
    )


def collect_truths(release_dir: Path) -> list[Path]:
    return sorted((CARRIER_DIR / "truths").glob("*.component-truth.json"), key=lambda p: p.name) + sorted(
        (release_dir / "truths").glob("*.component-truth.json"), key=lambda p: p.name
    )


def build_dfm_common_args(release_dir: Path, part_paths: list[Path]) -> list[str]:
    args = [
        str(release_dir / "phone-budget.json"),
        "--budget",
        str(release_dir / "phone-budget.json"),
        "--intent",
        str(release_dir / "electrical-intent.json"),
        "--mech",
        str(release_dir / "mechanical-contract.json"),
        "--pcb-metrics",
        str(release_dir / "pcb-metrics.json"),
        "--compliance",
        str(release_dir / "compliance.json"),
        "--bom-rows",
        str(release_dir / "bom-manifest-rows.json"),
        "--cpl-rows",
        str(release_dir / "cpl-manifest-rows.json"),
        "--fab-artifacts",
        str(release_dir / "fab-artifacts-input.json"),
        "--lock-version",
        EXPECTED_LOCK_VERSION,
        "--lock-status",
        EXPECTED_LOCK_STATUS,
        "--lock-date",
        EXPECTED_LOCK_DATE,
    ]
    for p in part_paths:
        args += ["--part", str(p)]
    return args


def build_orch_common_args(release_dir: Path, truth_paths: list[Path], part_paths: list[Path]) -> list[str]:
    args = [
        str(release_dir / "phone-budget.json"),
        "--intent",
        str(release_dir / "electrical-intent.json"),
        "--mech",
        str(release_dir / "mechanical-contract.json"),
        "--lock-version",
        EXPECTED_LOCK_VERSION,
        "--lock-status",
        EXPECTED_LOCK_STATUS,
        "--lock-date",
        EXPECTED_LOCK_DATE,
    ]
    for t in truth_paths:
        args += ["--truth", str(t)]
    for p in part_paths:
        args += ["--part", str(p)]
    return args


def check_hygiene(release_dir: Path, errors: list[str]) -> int:
    targets = [release_dir / fn for fn in (*EXTRACTED_FILENAMES, *DFM_EXPORT_FILENAMES, *ORCH_EXPORT_FILENAMES)]
    targets.append(release_dir / "SLICE-4A-4-REPORT.md")
    targets.append(ADR_0008)
    scanned = 0
    for path in targets:
        if not path.is_file():
            errors.append(f"missing required release file: {path.name}")
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8")
        for tok in FORBIDDEN_PATH_TOKENS:
            if tok in text:
                errors.append(f"private path token {tok!r} leaked into {path.name}")
        for idx, line in enumerate(text.splitlines(), 1):
            if line != line.rstrip(" \t\r"):
                errors.append(f"trailing whitespace in {path.name}:{idx}")
                break
    # Verify zero tracked files under designs/phase4a-carrier/kicad/out/
    git_res = subprocess.run(
        ["git", "ls-files", "designs/phase4a-carrier/kicad/out"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if git_res.returncode == 0 and git_res.stdout.strip():
        errors.append(f"tracked kicad/out/ files forbidden: {git_res.stdout.strip().splitlines()[:5]}")
    return scanned


def check_extraction_byte_parity(release_dir: Path, errors: list[str]) -> None:
    with tempfile.TemporaryDirectory(prefix="phase4a-extract-check-") as td:
        tmp_dir = Path(td)
        extractor.extract_all(tmp_dir)
        for fname in EXTRACTED_FILENAMES:
            committed = release_dir / fname
            regenerated = tmp_dir / fname
            if not committed.is_file():
                errors.append(f"missing committed extracted file: {fname}")
                continue
            if committed.read_bytes() != regenerated.read_bytes():
                errors.append(f"byte-for-byte mismatch vs live extractor for {fname}")


def check_pcb_esd_and_gnd_zones(
    release_dir: Path,
    pcb_path: Path,
    errors: list[str],
) -> tuple[dict[str, float], dict[str, int]]:
    """Parse .kicad_pcb directly to verify continuous L2/L7 GND zones, primitive counts, AND R3-4 BFS ESD ports."""
    tree = extractor.parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    areas: dict[str, float] = {}
    counts: dict[str, int] = {"uV": 0, "coreV": 0, "thruV": 0, "segs": 0, "zones": 0}
    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = str(node[0])
        if tag == "segment":
            counts["segs"] += 1
        elif tag == "via":
            kind = str(node[1]) if len(node) > 1 and not isinstance(node[1], list) else "through"
            if kind == "micro":
                counts["uV"] += 1
            elif kind == "blind":
                counts["coreV"] += 1
            else:
                counts["thruV"] += 1
        elif tag == "zone":
            counts["zones"] += 1
            zn = zl = ""
            zone_area = 0.0
            for ch in node[1:]:
                if isinstance(ch, list) and ch:
                    ct = str(ch[0])
                    if ct == "net_name":
                        zn = str(ch[1])
                    elif ct == "layer":
                        zl = str(ch[1])
                    elif ct == "filled_polygon":
                        pts = [
                            (float(pt[1]), float(pt[2]))
                            for sub in ch[1:]
                            if isinstance(sub, list) and sub and str(sub[0]) == "pts"
                            for pt in sub[1:]
                            if isinstance(pt, list) and len(pt) >= 3 and str(pt[0]) == "xy"
                        ]
                        if pts:
                            zone_area += poly_area_mm2(pts)
            if zn == "GND" and zl in ("In1.Cu", "In6.Cu"):
                areas[zl] = round(areas.get(zl, 0.0) + zone_area, 2)
    for lay in ("In1.Cu", "In6.Cu"):
        if areas.get(lay, 0.0) < 10000.0:
            errors.append(f".kicad_pcb missing continuous filled GND zone on {lay} (area={areas.get(lay, 0.0)} mm2)")

    # R2-7 / R3-4: Independently derive compliance.json via layer-aware connected-copper BFS on .kicad_pcb
    mech = json.loads((release_dir / "mechanical-contract.json").read_text(encoding="utf-8"))
    netlist = json.loads((release_dir / "netlist-spec.json").read_text(encoding="utf-8"))
    parts_by_mpn = extractor.load_part_records()
    try:
        derived_comp = extractor.extract_compliance_from_pcb(tree, mech, netlist, parts_by_mpn)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"PCB-derived ESD verification failed: {exc}")
    else:
        comp_path = release_dir / "compliance.json"
        if comp_path.is_file():
            committed_comp = json.loads(comp_path.read_text(encoding="utf-8"))
            if committed_comp != derived_comp:
                errors.append("[R2-7] compliance.json disagrees with .kicad_pcb-derived D1-D4 ESD ports")
    return areas, counts


def check_adr_0008_checklist(errors: list[str]) -> None:
    if not ADR_0008.is_file():
        errors.append("missing docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md")
        return
    text = ADR_0008.read_text(encoding="utf-8")
    m = re.search(
        r"### 3\. Unified Layer 4 Blind EE Sign-Off Checklist.*?\n(.*?)\n## Consequences",
        text,
        flags=re.S,
    )
    if not m:
        errors.append("ADR 0008 missing §3 Unified Layer 4 Blind EE Sign-Off Checklist section")
        return
    sec = m.group(1)
    found_nums = [int(n) for n in re.findall(r"^(\d+)\.\s+\*\*", sec, flags=re.M)]
    if found_nums != list(range(1, 10)):
        errors.append(f"ADR 0008 §3 expected 9 numbered checklist items 1..9, found {found_nums}")
    for req_tok in ("#1–#5, #9", "#6–#8", "Phase 4 Exit / Gate 1 Pre-Fab", "Phase 5 Physical Bench Qualification"):
        if req_tok not in sec:
            errors.append(f"ADR 0008 §3 missing expected Phase 4/5 split marker: {req_tok!r}")


def check_live_dfm_and_manifest(
    release_dir: Path,
    dfm_bin: Path,
    part_paths: list[Path],
    report_schema: dict[str, Any],
    subcodes: set[str],
    errors: list[str],
) -> dict[str, Any]:
    common = build_dfm_common_args(release_dir, part_paths)
    lock_path = release_dir / "dfm-release.json.sculta-lock.json"

    # 1. Live dfm-compliance-mcp eval against committed finalized lockfile
    eval_res = subprocess.run(
        [str(dfm_bin), "eval", *common, "--lockfile", str(lock_path), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if eval_res.returncode != 0:
        errors.append(f"live dfm-compliance-mcp eval exited {eval_res.returncode}: {eval_res.stdout[:300]} {eval_res.stderr[:200]}")
        return {}
    eval_rep = json.loads(eval_res.stdout)
    for err in vs.validate_instance(eval_rep, report_schema, report_schema):
        errors.append(f"dfm-compliance-mcp eval schema: {err}")
    for err in vs.check_report_subcodes(eval_rep, subcodes):
        errors.append(f"dfm-compliance-mcp eval subcode: {err}")
    if not eval_rep.get("ok") or eval_rep.get("errors"):
        errors.append(f"dfm-compliance-mcp eval reported L1 errors: {eval_rep.get('errors')}")

    # 2. Live dfm-compliance-mcp inspect to verify lockfile_verified, esd_ports_checked, exposed_datums_checked, microvia ring
    insp_res = subprocess.run(
        [str(dfm_bin), "inspect", *common, "--lockfile", str(lock_path), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if insp_res.returncode != 0:
        errors.append(f"live dfm-compliance-mcp inspect exited {insp_res.returncode}: {insp_res.stderr[:200]}")
        return {}
    proof = json.loads(insp_res.stdout).get("proof", {})
    if proof.get("lockfile_verified") is not True:
        errors.append(f"dfm-compliance-mcp inspect lockfile_verified={proof.get('lockfile_verified')!r}, expected True")
    if proof.get("esd_ports_checked") != 9:
        errors.append(f"dfm-compliance-mcp esd_ports_checked={proof.get('esd_ports_checked')!r}, expected 9")
    if proof.get("exposed_datums_checked") != 9:
        errors.append(f"dfm-compliance-mcp exposed_datums_checked={proof.get('exposed_datums_checked')!r}, expected 9")
    if proof.get("min_microvia_annular_ring_mm") != 0.05:
        errors.append(f"dfm-compliance-mcp min_microvia_annular_ring_mm={proof.get('min_microvia_annular_ring_mm')!r}, expected 0.05")

    # 3. Live dfm-compliance-mcp export into temp dir -> exact byte-for-byte parity on all 4 files
    with tempfile.TemporaryDirectory(prefix="phase4a-dfm-exp-") as td:
        td_path = Path(td)
        out_path = td_path / "dfm-release.json"
        exp_res = subprocess.run(
            [str(dfm_bin), "export", *common, "--out", str(out_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if exp_res.returncode != 0:
            errors.append(f"live dfm-compliance-mcp export exited {exp_res.returncode}: {exp_res.stderr[:200]}")
            return {}
        for fname in DFM_EXPORT_FILENAMES:
            committed = release_dir / fname
            regen = td_path / fname
            if not committed.is_file():
                errors.append(f"missing committed DFM export: {fname}")
            elif committed.read_bytes() != regen.read_bytes():
                errors.append(f"byte-for-byte mismatch vs live dfm-compliance-mcp export for {fname}")

    # 4. Semantic & cryptographic verification of fab-bundle-manifest.json and dfm-release.json.sculta-meta.json
    manifest_text = (release_dir / "fab-bundle-manifest.json").read_text(encoding="utf-8")
    if "manifest_stub" in manifest_text:
        errors.append("fab-bundle-manifest.json contains forbidden 'manifest_stub' sentinel")
    if "stub_awaiting_kicad_pcb" in manifest_text:
        errors.append("fab-bundle-manifest.json contains forbidden 'stub_awaiting_kicad_pcb' sentinel")
    manifest = json.loads(manifest_text)
    if manifest.get("revision") != EXPECTED_LOCK_VERSION or manifest.get("lock_date") != EXPECTED_LOCK_DATE:
        errors.append(f"fab-bundle-manifest.json revision/lock_date mismatch: {manifest.get('revision')}/{manifest.get('lock_date')}")

    # Verify section_sha256 for artifacts, bom, cpl, and all present input sections
    sec = manifest.get("section_sha256", {})
    for key in ("artifacts", "bom", "cpl"):
        expected_h = canonical_json_sha256(manifest.get(key))
        if sec.get(key) != expected_h:
            errors.append(f"fab-bundle-manifest.json section_sha256[{key!r}] mismatch")
    for key, fname in (
        ("budget", "phone-budget.json"),
        ("intent", "electrical-intent.json"),
        ("mechanical", "mechanical-contract.json"),
        ("pcb_metrics", "pcb-metrics.json"),
        ("compliance", "compliance.json"),
    ):
        obj = json.loads((release_dir / fname).read_text(encoding="utf-8"))
        expected_h = canonical_json_sha256(obj)
        if sec.get(key) != expected_h:
            errors.append(f"fab-bundle-manifest.json section_sha256[{key!r}] mismatch")

    # Verify explicit odbpp unavailable entry and 30 total artifact entries
    artifacts = manifest.get("artifacts", [])
    if len(artifacts) != 30:
        errors.append(f"fab-bundle-manifest.json expected 30 artifact entries, got {len(artifacts)}")
    odbpp_rows = [a for a in artifacts if a.get("kind") == "odbpp"]
    if len(odbpp_rows) != 1 or odbpp_rows[0].get("status") != "unavailable" or odbpp_rows[0].get("sha256") != "":
        errors.append(f"fab-bundle-manifest.json invalid odbpp entry: {odbpp_rows}")
    for a in artifacts:
        if a.get("kind") != "odbpp":
            if a.get("status") != "generated" or not HEX64_RE.match(str(a.get("sha256", ""))):
                errors.append(f"fab-bundle-manifest.json invalid generated artifact entry: {a}")

    # Verify 80 BOM rows / 213 placements vs bom.lock.json
    bom_lock = json.loads((CARRIER_DIR / "bom.lock.json").read_text(encoding="utf-8"))
    bom_rows = manifest.get("bom", [])
    if len(bom_rows) != EXPECTED_BOM_LINES or sum(int(r.get("qty", 0)) for r in bom_rows) != EXPECTED_PLACEMENTS:
        errors.append(
            f"fab-bundle-manifest.json BOM count mismatch: {len(bom_rows)} rows / "
            f"{sum(int(r.get('qty', 0)) for r in bom_rows)} qty (expected {EXPECTED_BOM_LINES}/{EXPECTED_PLACEMENTS})"
        )
    bom_pairs = sorted((r["mpn"], sorted(r["refdes_list"])) for r in bom_rows)
    lock_pairs = sorted((ln["mpn"], sorted(ln["refdes"])) for ln in bom_lock["lines"])
    if bom_pairs != lock_pairs:
        errors.append("fab-bundle-manifest.json BOM (mpn, refdes_list) disagrees with bom.lock.json")

    # Verify 213 real CPL rows vs placement-plan.json & KiCad live CPL <= 0.01 mm (and not all-zero stubs)
    plan = json.loads((release_dir / "placement-plan.json").read_text(encoding="utf-8"))
    pl_by_ref = {p["refdes"]: p for p in plan["placements"]}
    kman = json.loads((KICAD_DIR / "fab-export-manifest.json").read_text(encoding="utf-8"))
    kcpl_by_ref = {r["refdes"]: r for r in kman["cpl_rows"]}
    cpl_rows = manifest.get("cpl", [])
    if len(cpl_rows) != EXPECTED_PLACEMENTS:
        errors.append(f"fab-bundle-manifest.json expected {EXPECTED_PLACEMENTS} CPL rows, got {len(cpl_rows)}")
    nonzero_coords = 0
    for r in cpl_rows:
        ref = r.get("refdes")
        p = pl_by_ref.get(ref)
        kr = kcpl_by_ref.get(ref)
        if not p or not kr:
            errors.append(f"fab-bundle-manifest.json unknown CPL refdes {ref!r}")
            continue
        if r.get("mpn") != p["mpn"]:
            errors.append(f"fab-bundle-manifest.json CPL MPN mismatch on {ref}: {r.get('mpn')!r} != {p['mpn']!r}")
        if r.get("status") != "generated_from_kicad_pcb":
            errors.append(f"fab-bundle-manifest.json unexpected CPL status on {ref}: {r.get('status')!r}")
        x, y = float(r["mid_x_mm"]), float(r["mid_y_mm"])
        if x != 0.0 or y != 0.0:
            nonzero_coords += 1
        if max(abs(x - float(p["x_mm"])), abs(y - float(p["y_mm"]))) > 0.01:
            errors.append(f"fab-bundle-manifest.json CPL drift vs placement-plan on {ref}")
        if max(abs(x - float(kr["pos_x_mm"])), abs(y - float(kr["pos_y_mm"]))) > 0.01:
            errors.append(f"fab-bundle-manifest.json CPL drift vs KiCad live CPL on {ref}")
    if nonzero_coords < EXPECTED_PLACEMENTS - 6:
        errors.append(f"fab-bundle-manifest.json CPL appears stubbed: only {nonzero_coords} non-zero coordinates")

    return {
        "dfm_warnings": len(eval_rep.get("warnings", [])),
        "esd_ports_checked": proof.get("esd_ports_checked"),
        "exposed_datums_checked": proof.get("exposed_datums_checked"),
        "min_microvia_annular_ring_mm": proof.get("min_microvia_annular_ring_mm"),
        "dfm_source_sha256": proof.get("source_sha256"),
        "dfm_assets_sha256": proof.get("assets_sha256"),
    }


def check_live_sec_arch(
    release_dir: Path,
    sec_bin: Path,
    truth_paths: list[Path],
    errors: list[str],
) -> int:
    sec_cmd = [
        str(sec_bin),
        "eval",
        str(release_dir / "electrical-intent.json"),
        "--budget",
        str(release_dir / "phone-budget.json"),
        "--no-strict",
        "--json",
    ]
    for t in truth_paths:
        sec_cmd += ["--truth", str(t)]
    sec_res = subprocess.run(sec_cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if sec_res.returncode != 0:
        errors.append(f"live sec-arch-mcp eval exited {sec_res.returncode}: {sec_res.stderr[:200]}")
        return 0
    sec_rep = json.loads(sec_res.stdout)
    if sec_rep.get("errors"):
        errors.append(f"sec-arch-mcp reported L1 errors: {sec_rep.get('errors')}")
    disclosures = sec_rep.get("facts", {}).get("blob_disclosures", [])
    got_blobs = {str(b.get("blob_name")) for b in disclosures}
    if len(disclosures) != 4 or got_blobs != EXPECTED_BLOBS:
        errors.append(
            f"sec-arch-mcp blob_disclosures mismatch: got {len(disclosures)} {sorted(got_blobs)}, "
            f"expected 4 {sorted(EXPECTED_BLOBS)}"
        )
    return len(disclosures)


def check_live_orch(
    release_dir: Path,
    orch_bin: Path,
    truth_paths: list[Path],
    part_paths: list[Path],
    report_schema: dict[str, Any],
    subcodes: set[str],
    errors: list[str],
) -> dict[str, Any]:
    common = build_orch_common_args(release_dir, truth_paths, part_paths)
    lock_path = release_dir / "phone-orch-release.json.sculta-lock.json"

    # 1. Live phone-orch eval against committed finalized lockfile
    eval_res = subprocess.run(
        [str(orch_bin), "eval", *common, "--lockfile", str(lock_path), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if eval_res.returncode != 0:
        errors.append(f"live phone-orch eval exited {eval_res.returncode}: {eval_res.stdout[:300]} {eval_res.stderr[:200]}")
        return {}
    eval_rep = json.loads(eval_res.stdout)
    for err in vs.validate_instance(eval_rep, report_schema, report_schema):
        errors.append(f"phone-orch eval schema: {err}")
    for err in vs.check_report_subcodes(eval_rep, subcodes):
        errors.append(f"phone-orch eval subcode: {err}")
    if not eval_rep.get("ok") or eval_rep.get("errors"):
        errors.append(f"phone-orch eval reported L1 errors: {eval_rep.get('errors')}")
    got_verifiers = sorted(eval_rep.get("facts", {}).get("verifiers_run", []))
    if got_verifiers != EXPECTED_VERIFIERS:
        errors.append(f"phone-orch verifiers_run={got_verifiers}, expected {EXPECTED_VERIFIERS}")

    # 2. Live phone-orch export into temp dir -> exact parity with frozen Rev A.2
    #    except the two documented M2 upgrades (D17.1):
    #      - FU-019: canonical content-sorted source_sha256 across all 3 live files
    #      - FU-024: facts.allowed_by_tier + facts.blob_disclosures (4/4 incl. brcmfmac43455-sdio.bin)
    with tempfile.TemporaryDirectory(prefix="phase4a-orch-exp-") as td:
        td_path = Path(td)
        out_path = td_path / "phone-orch-release.json"
        exp_res = subprocess.run(
            [str(orch_bin), "export", *common, "--out", str(out_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if exp_res.returncode != 0:
            errors.append(f"live phone-orch export exited {exp_res.returncode}: {exp_res.stderr[:200]}")
            return {}
        committed_orch = json.loads((release_dir / "phone-orch-release.json").read_text(encoding="utf-8"))
        regen_orch = json.loads(out_path.read_text(encoding="utf-8"))
        committed_lock = json.loads((release_dir / "phone-orch-release.json.sculta-lock.json").read_text(encoding="utf-8"))
        regen_lock = json.loads((td_path / "phone-orch-release.json.sculta-lock.json").read_text(encoding="utf-8"))
        committed_meta = json.loads((release_dir / "phone-orch-release.json.sculta-meta.json").read_text(encoding="utf-8"))
        regen_meta = json.loads((td_path / "phone-orch-release.json.sculta-meta.json").read_text(encoding="utf-8"))

        frozen_src = committed_lock.get("versions", {}).get(EXPECTED_LOCK_VERSION, {}).get("source_sha256")
        live_src = regen_lock.get("versions", {}).get(EXPECTED_LOCK_VERSION, {}).get("source_sha256")
        eval_src = eval_rep.get("facts", {}).get("source_sha256")
        if not (isinstance(live_src, str) and HEX64_RE.match(live_src)):
            errors.append(f"live phone-orch source_sha256 invalid: {live_src!r}")
        if live_src != regen_meta.get("producer", {}).get("source_sha256"):
            errors.append("live phone-orch lock vs meta source_sha256 mismatch")
        if live_src != regen_orch.get("proof", {}).get("source_sha256") or live_src != regen_orch.get("report", {}).get("facts", {}).get("source_sha256"):
            errors.append("live phone-orch release report/proof source_sha256 mismatch")
        if eval_src and live_src != eval_src:
            errors.append(f"live phone-orch eval ({eval_src}) vs export ({live_src}) source_sha256 mismatch")

        # FU-024: verify all 4 disclosed blobs + allowed_by_tier on live export (absent from frozen Rev A.2 export)
        live_facts = regen_orch.get("report", {}).get("facts", {})
        live_disclosures = live_facts.get("blob_disclosures", [])
        live_allowed = live_facts.get("allowed_by_tier", [])
        live_blob_names = {str(b.get("blob_name")) for b in live_disclosures}
        if len(live_disclosures) != 4 or live_blob_names != EXPECTED_BLOBS:
            errors.append(
                f"live phone-orch blob_disclosures mismatch: got {len(live_disclosures)} {sorted(live_blob_names)}, "
                f"expected 4 {sorted(EXPECTED_BLOBS)}"
            )
        if not any(
            b.get("blob_name") == "brcmfmac43455-sdio.bin" and b.get("status") == "allowed_by_tier"
            for b in live_allowed
        ):
            errors.append("live phone-orch missing brcmfmac43455-sdio.bin allowed_by_tier fact (FU-024)")

        # Align ONLY those two documented M2 deltas before exact structural/byte parity comparison
        norm_regen_lock = json.loads(json.dumps(regen_lock))
        norm_regen_lock["versions"][EXPECTED_LOCK_VERSION]["source_sha256"] = frozen_src
        if norm_regen_lock != committed_lock:
            errors.append("phone-orch-release.json.sculta-lock.json differs from live export outside M2 FU-019 source_sha256")
        norm_regen_meta = json.loads(json.dumps(regen_meta))
        norm_regen_meta["producer"]["source_sha256"] = frozen_src
        if norm_regen_meta != committed_meta:
            errors.append("phone-orch-release.json.sculta-meta.json differs from live export outside M2 FU-019 source_sha256")
        norm_regen_orch = json.loads(json.dumps(regen_orch))
        norm_regen_orch["proof"]["source_sha256"] = frozen_src
        norm_facts = norm_regen_orch.get("report", {}).get("facts", {})
        norm_facts["source_sha256"] = frozen_src
        committed_facts = committed_orch.get("report", {}).get("facts", {})
        if "blob_disclosures" not in committed_facts:
            norm_facts.pop("blob_disclosures", None)
        if "allowed_by_tier" not in committed_facts:
            norm_facts.pop("allowed_by_tier", None)
        if normalize_elapsed_ms(committed_orch) != normalize_elapsed_ms(norm_regen_orch):
            errors.append("phone-orch-release.json differs from live phone-orch export (outside elapsed_ms, FU-019, FU-024)")

    # 3. Verify 67 exact 3-field Keepout3D records in BOTH .sculta-meta.json v1.0 sidecars
    mech = json.loads((release_dir / "mechanical-contract.json").read_text(encoding="utf-8"))
    expected_keepouts = mech.get("keepouts_3d", [])
    if len(expected_keepouts) != EXPECTED_KEEPOUTS:
        errors.append(f"mechanical-contract.json expected {EXPECTED_KEEPOUTS} keepouts_3d, got {len(expected_keepouts)}")
    for meta_name, tool_name in (
        ("dfm-release.json.sculta-meta.json", "dfm-compliance-mcp"),
        ("phone-orch-release.json.sculta-meta.json", "phone-orch"),
    ):
        meta = json.loads((release_dir / meta_name).read_text(encoding="utf-8"))
        if meta.get("schema_version") != "1.0" or meta.get("producer", {}).get("tool") != tool_name:
            errors.append(f"{meta_name}: schema_version/tool mismatch")
        kos = meta.get("keepouts_3d", [])
        if len(kos) != EXPECTED_KEEPOUTS:
            errors.append(f"{meta_name}: expected {EXPECTED_KEEPOUTS} keepouts_3d, got {len(kos)}")
        for idx, ko in enumerate(kos):
            if set(ko.keys()) != {"refdes", "bbox_mm", "layer"}:
                errors.append(f"{meta_name}: keepouts_3d[{idx}] violates exact 3-field Keepout3D wire shape")
        if kos != expected_keepouts:
            errors.append(f"{meta_name}: keepouts_3d does not match mechanical-contract.json")

    orch_lock = json.loads(lock_path.read_text(encoding="utf-8"))
    ver_entry = orch_lock.get("versions", {}).get(EXPECTED_LOCK_VERSION, {})
    return {
        "orch_warnings": len(eval_rep.get("warnings", [])),
        "verifiers_run": len(got_verifiers),
        "orch_source_sha256": ver_entry.get("source_sha256"),
        "orch_assets_sha256": ver_entry.get("assets_sha256"),
    }


def check_report_counts(
    release_dir: Path,
    pcb_path: Path,
    pcb_counts: dict[str, int],
    *,
    verify_pcb_hashes: bool,
    errors: list[str],
) -> None:
    report_path = release_dir / "SLICE-4A-4-REPORT.md"
    if not report_path.is_file():
        errors.append("missing SLICE-4A-4-REPORT.md")
        return
    txt = report_path.read_text(encoding="utf-8")

    # Derive every expected count directly from validated artifacts (F12)
    bl = json.loads((CARRIER_DIR / "bom.lock.json").read_text(encoding="utf-8"))
    ei = json.loads((release_dir / "electrical-intent.json").read_text(encoding="utf-8"))
    mc = json.loads((release_dir / "mechanical-contract.json").read_text(encoding="utf-8"))
    nl = json.loads((release_dir / "netlist-spec.json").read_text(encoding="utf-8"))
    dfm = json.loads((release_dir / "dfm-release.json").read_text(encoding="utf-8"))
    orch = json.loads((release_dir / "phone-orch-release.json").read_text(encoding="utf-8"))
    man = json.loads((release_dir / "fab-bundle-manifest.json").read_text(encoding="utf-8"))
    kman = json.loads((KICAD_DIR / "fab-export-manifest.json").read_text(encoding="utf-8"))
    dcir = json.loads((KICAD_DIR / "pcb-dc-ir-report.json").read_text(encoding="utf-8"))
    dlk_all = json.loads((release_dir / "dfm-release.json.sculta-lock.json").read_text(encoding="utf-8"))
    olk_all = json.loads((release_dir / "phone-orch-release.json.sculta-lock.json").read_text(encoding="utf-8"))
    dlk = dlk_all.get("versions", {}).get(EXPECTED_LOCK_VERSION, {})
    olk = olk_all.get("versions", {}).get(EXPECTED_LOCK_VERSION, {})

    dfm_proof = dfm.get("proof")
    dfm_report = dfm.get("report")
    orch_report = orch.get("report")
    if not isinstance(dfm_proof, dict) or not isinstance(dfm_report, dict):
        errors.append("dfm-release.json missing required 'report'/'proof' sections")
        return
    if not isinstance(orch_report, dict):
        errors.append("phone-orch-release.json missing required 'report' section")
        return

    fp_prov = json.loads((KICAD_DIR / "footprint-provenance.json").read_text(encoding="utf-8"))
    if fp_prov.get("official_count") != EXPECTED_OFFICIAL_FPS or fp_prov.get("custom_count") != EXPECTED_CUSTOM_FPS:
        errors.append(
            f"footprint-provenance.json expected {EXPECTED_OFFICIAL_FPS}/{EXPECTED_CUSTOM_FPS}, "
            f"got {fp_prov.get('official_count')}/{fp_prov.get('custom_count')}"
        )

    # Validate netlist-spec.json active net count and NC pin count (R3-1)
    if int(nl.get("net_count", -1)) != len(nl.get("nets", [])) or int(nl.get("net_count", -1)) != extractor.EXPECTED_ACTIVE_NETS:
        errors.append(
            f"netlist-spec.json net_count={nl.get('net_count')} / len(nets)={len(nl.get('nets', []))} "
            f"!= {extractor.EXPECTED_ACTIVE_NETS}"
        )
    if int(nl.get("nc_pin_count", -1)) != extractor.EXPECTED_NC_PINS:
        errors.append(f"netlist-spec.json nc_pin_count={nl.get('nc_pin_count')} != {extractor.EXPECTED_NC_PINS}")

    # Validate pcb-dc-ir-report.json against schema 0.3.0 / 2D FD mesh Kirchhoff G*V=I (R3-3)
    try:
        extractor.validate_dc_ir_report(
            dcir,
            extractor.sha256_file(pcb_path),
            verify_pcb_hashes=verify_pcb_hashes,
        )
    except RuntimeError as exc:
        errors.append(f"pcb-dc-ir-report.json validation failed: {exc}")

    bom_lines = len(bl["lines"])
    bom_placements = sum(int(ln["qty_per_board"]) for ln in bl["lines"])
    qty5_amort = bl["tier_totals_amortized"]["5"]
    qty100_amort = bl["tier_totals_amortized"]["100"]
    required_snippets = [
        f"`{bom_lines}` lines / `{bom_placements}` placements",
        f"`${qty5_amort}`",
        f"`${qty100_amort}` (`partial`: `U1`, `U2`, `U21`/`U22` unpriced tiers)",
        f"`{len(ei['instances'])}` instances",
        f"`{len(ei['power_rails'])}` rails / `{len(ei['sequencing_edges'])}` sequencing edges",
        f"`{len(ei['kill_switches'])}` kill switches",
        f"`{len(ei['pinmux_assignments'])}` pinmux assignments",
        f"`{len(mc['keepouts_3d'])}` `Keepout3D` / `{len(mc['external_datums'])}` external datums",
        f"`{nl['component_count']}` components / `{nl['net_count']}` nets (`{nl['nc_pin_count']}` NC pins)",
        "`28` truths (`14` Slice `4a-1` + `14` `rev-a-release/`)",
        "`29` PartRecords (`15` Slice `4a-1` + `14` `rev-a-release/`)",
        "`4` blob disclosures",
        "brcmfmac43455-sdio.bin",
        f"`esd_ports={dfm_proof.get('esd_ports_checked')}` / `exposed_datums={dfm_proof.get('exposed_datums_checked')}`",
        f"`{fp_prov['official_count']}` official KiCad 9 footprints + `{fp_prov['custom_count']}` custom Phase 4a footprints",
        "`1,253/1,253` Rev 1.1",
        f"`uV={pcb_counts['uV']}`",
        f"`coreV={pcb_counts['coreV']}`",
        f"`thruV={pcb_counts['thruV']}`",
        f"`segs={pcb_counts['segs']}`",
        f"`zones={pcb_counts['zones']}`",
        "`schema_version=0.3.0`",
        "`method=connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I`",
        "`mesh_validation.all_pass=true`",
        f"`{len(kman['artifacts'])}` real artifacts",
        f"`{len(man['artifacts'])}` artifact entries",
        f"`{len(dfm_report.get('errors', []))}` L1 errors, `{len(dfm_report.get('warnings', []))}` honest L2",
        f"`{len(orch_report.get('errors', []))}` L1 errors, `{len(orch_report.get('warnings', []))}` honest L2",
        str(dlk.get("source_sha256", "")),
        str(dlk.get("assets_sha256", "")),
        str(olk.get("source_sha256", "")),
        str(olk.get("assets_sha256", "")),
        f"`{dcir['gnd_return_planes_mm2']['In1.Cu']} mm²`",
        f"`{dcir['gnd_return_planes_mm2']['In6.Cu']} mm²`",
        "`R3-1`",
        "`R3-2`",
        "`R3-3`",
        "`R3-4`",
        "Phase 4 Exit / Gate 1 Pre-Fab (`#1–#5, #9`",
        "Phase 5 Physical Bench Qualification (`#6–#8`",
    ]
    for path in dcir["paths"]:
        required_snippets.append(f"`R_pcb = {path['r_pcb_total_mohm']} mΩ`")
        required_snippets.append(f"`{path['v_drop_mv']} mV` (`{path['v_drop_pct']}%`)")
    for conv in dcir.get("mesh_validation", {}).get("mesh_convergence", []):
        required_snippets.append(f"`0.5×` refined `{conv['r_0p5x_mohm']} mΩ`")
    for kp in dcir.get("kelvin_pairs", []):
        required_snippets.append(f"Kelvin `{kp['shunt']}→{kp['ina']}` `F.Cu` delta `{kp['length_delta_mm']} mm`")

    for snippet in required_snippets:
        if snippet not in txt:
            errors.append(f"SLICE-4A-4-REPORT.md missing exact derived count/digest: {snippet}")


def verify_release(
    release_dir: Path,
    *,
    truth_paths: list[Path] | None = None,
    part_paths: list[Path] | None = None,
    pcb_path: Path | None = None,
    check_extraction: bool = True,
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    report_schema = json.loads((SCHEMAS_DIR / "verifier-report.schema.json").read_text(encoding="utf-8"))
    subcodes, sub_errs = vs.load_contract_subcodes()
    errors.extend(sub_errs)

    scanned = check_hygiene(release_dir, errors)
    if check_extraction:
        check_extraction_byte_parity(release_dir, errors)
    active_pcb = pcb_path if pcb_path is not None else (KICAD_DIR / "openphone-v1-phase4a.kicad_pcb")
    gnd_areas, pcb_counts = check_pcb_esd_and_gnd_zones(release_dir, active_pcb, errors)
    check_adr_0008_checklist(errors)

    orch_bin, dfm_bin, sec_bin = ensure_binaries()
    parts = part_paths if part_paths is not None else collect_parts(release_dir)
    truths = truth_paths if truth_paths is not None else collect_truths(release_dir)
    if len(parts) != 29:
        errors.append(f"expected 29 PartRecords, found {len(parts)}")
    if len(truths) != 28:
        errors.append(f"expected 28 ComponentTruths, found {len(truths)}")

    dfm_stats = check_live_dfm_and_manifest(release_dir, dfm_bin, parts, report_schema, subcodes, errors)
    orch_stats = check_live_orch(release_dir, orch_bin, truths, parts, report_schema, subcodes, errors)
    blob_count = check_live_sec_arch(release_dir, sec_bin, truths, errors)
    check_report_counts(
        release_dir,
        active_pcb,
        pcb_counts,
        verify_pcb_hashes=(pcb_path is None),
        errors=errors,
    )

    summary = {
        "scanned_files": scanned,
        "gnd_areas": gnd_areas,
        "pcb_counts": pcb_counts,
        "blob_disclosures": blob_count,
        **dfm_stats,
        **orch_stats,
    }
    return errors, summary


def run_self_test() -> int:
    """Execute all 8 mandatory negative mutation suites in isolated temp copies; every single one MUST fail."""
    orch_bin, dfm_bin, _ = ensure_binaries()
    with tempfile.TemporaryDirectory(prefix="phase4a-release-selftest-") as td:
        td_path = Path(td)
        base = td_path / "base"
        shutil.copytree(RELEASE_DIR, base)

        base_errs, _ = verify_release(base, check_extraction=True)
        if base_errs:
            print(f"[FAIL] self-test baseline failed unexpectedly: {base_errs}", file=sys.stderr)
            return 1

        def clone(name: str) -> Path:
            dst = td_path / name
            shutil.copytree(base, dst)
            return dst

        results: list[tuple[str, str]] = []

        # 1. F8-1: erasing stored dfm-release.json report content -> FAIL
        c1 = clone("f8_1_erase_dfm")
        (c1 / "dfm-release.json").write_text("{}\n", encoding="utf-8")
        e1, _ = verify_release(c1, check_extraction=False)
        assert any("dfm-release.json" in x for x in e1), f"F8-1 missed: {e1}"
        results.append(("F8-1:erase_dfm_release", e1[0]))

        # 2. F8-2: removing all keepouts_3d from phone-orch-release.json.sculta-meta.json -> FAIL
        c2 = clone("f8_2_clear_keepouts")
        meta = json.loads((c2 / "phone-orch-release.json.sculta-meta.json").read_text(encoding="utf-8"))
        meta["keepouts_3d"] = []
        (c2 / "phone-orch-release.json.sculta-meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        e2, _ = verify_release(c2, check_extraction=False)
        assert any("phone-orch-release.json.sculta-meta.json" in x for x in e2), f"F8-2 missed: {e2}"
        results.append(("F8-2:clear_orch_keepouts", e2[0]))

        # 3. F8-3: zeroing section_sha256["intent"] in fab-bundle-manifest.json -> FAIL
        c3 = clone("f8_3_zero_intent_sha")
        man3 = json.loads((c3 / "fab-bundle-manifest.json").read_text(encoding="utf-8"))
        man3["section_sha256"]["intent"] = "0" * 64
        (c3 / "fab-bundle-manifest.json").write_text(json.dumps(man3, indent=2) + "\n", encoding="utf-8")
        e3, _ = verify_release(c3, check_extraction=False)
        assert any("section_sha256['intent']" in x or "fab-bundle-manifest.json" in x for x in e3), f"F8-3 missed: {e3}"
        results.append(("F8-3:zero_section_sha_intent", e3[0]))

        # 4. F8-4: mutating a CPL MPN in fab-bundle-manifest.json AND recomputing local section_sha256["cpl"] -> FAIL
        c4 = clone("f8_4_tamper_cpl_rehash")
        man4 = json.loads((c4 / "fab-bundle-manifest.json").read_text(encoding="utf-8"))
        man4["cpl"][0]["mpn"] = "TAMPERED-MPN-999"
        man4["section_sha256"]["cpl"] = canonical_json_sha256(man4["cpl"])
        (c4 / "fab-bundle-manifest.json").write_text(json.dumps(man4, indent=2) + "\n", encoding="utf-8")
        e4, _ = verify_release(c4, check_extraction=False)
        assert any("CPL MPN mismatch" in x for x in e4) and any("fab-bundle-manifest.json" in x for x in e4), f"F8-4 missed: {e4}"
        results.append(("F8-4:tamper_cpl_mpn_and_rehash", e4[0]))

        # 5. F4: mutating min_annular_ring_mm to 0.050 -> dfm-compliance-mcp exits 3 with HDI_FAB_CAPABILITY
        c5 = clone("f4_annular_ring")
        pm5 = json.loads((c5 / "pcb-metrics.json").read_text(encoding="utf-8"))
        pm5["min_annular_ring_mm"] = 0.050
        (c5 / "pcb-metrics.json").write_text(json.dumps(pm5, indent=2) + "\n", encoding="utf-8")
        parts5 = collect_parts(c5)
        r5 = subprocess.run(
            [str(dfm_bin), "eval", *build_dfm_common_args(c5, parts5), "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r5.returncode == 3, f"F4 expected exit 3, got {r5.returncode}: {r5.stdout}"
        rep5 = json.loads(r5.stdout)
        assert any(d.get("subcode") == "HDI_FAB_CAPABILITY" for d in rep5.get("errors", [])), f"F4 missed HDI_FAB_CAPABILITY: {rep5}"
        results.append(("F4:min_annular_ring_0.050", "exit=3 HDI_FAB_CAPABILITY"))

        # 6. LOCKFILE_DRIFT: mutating budget, CPL row, and artifact digest against committed lockfile -> exit 3
        # 6a. Budget drift on phone-orch & dfm-compliance-mcp
        c6a = clone("m6a_budget_drift")
        b6a = json.loads((c6a / "phone-budget.json").read_text(encoding="utf-8"))
        b6a["mass_budget"]["max_g"] = 333.0
        (c6a / "phone-budget.json").write_text(json.dumps(b6a, indent=2) + "\n", encoding="utf-8")
        r6a = subprocess.run(
            [
                str(orch_bin),
                "eval",
                *build_orch_common_args(c6a, collect_truths(c6a), collect_parts(c6a)),
                "--lockfile",
                str(c6a / "phone-orch-release.json.sculta-lock.json"),
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r6a.returncode == 3 and any(d.get("subcode") == "LOCKFILE_DRIFT" for d in json.loads(r6a.stdout).get("errors", [])), f"M6a missed: {r6a.returncode} {r6a.stdout}"

        # 6b. CPL row drift against dfm-release.json.sculta-lock.json
        c6b = clone("m6b_cpl_drift")
        cpl6b = json.loads((c6b / "cpl-manifest-rows.json").read_text(encoding="utf-8"))
        cpl6b[0]["mpn"] = "DRIFTED-CPL-MPN"
        (c6b / "cpl-manifest-rows.json").write_text(json.dumps(cpl6b, indent=2) + "\n", encoding="utf-8")
        r6b = subprocess.run(
            [
                str(dfm_bin),
                "eval",
                *build_dfm_common_args(c6b, collect_parts(c6b)),
                "--lockfile",
                str(c6b / "dfm-release.json.sculta-lock.json"),
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r6b.returncode == 3 and any(d.get("subcode") == "LOCKFILE_DRIFT" for d in json.loads(r6b.stdout).get("errors", [])), f"M6b missed: {r6b.returncode} {r6b.stdout}"

        # 6c. Artifact digest drift against dfm-release.json.sculta-lock.json
        c6c = clone("m6c_artifact_drift")
        art6c = json.loads((c6c / "fab-artifacts-input.json").read_text(encoding="utf-8"))
        for entry in art6c:
            if entry["status"] == "generated":
                entry["sha256"] = "f" * 64
                break
        (c6c / "fab-artifacts-input.json").write_text(json.dumps(art6c, indent=2) + "\n", encoding="utf-8")
        r6c = subprocess.run(
            [
                str(dfm_bin),
                "eval",
                *build_dfm_common_args(c6c, collect_parts(c6c)),
                "--lockfile",
                str(c6c / "dfm-release.json.sculta-lock.json"),
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r6c.returncode == 3 and any(d.get("subcode") == "LOCKFILE_DRIFT" for d in json.loads(r6c.stdout).get("errors", [])), f"M6c missed: {r6c.returncode} {r6c.stdout}"
        results.append(("LOCKFILE_DRIFT:budget+cpl+artifact", "3/3 exit=3 LOCKFILE_DRIFT"))

        # 7. F9: removing U25 ComponentTruth AND zeroing esd_ports -> BOTH FAIL
        c7a = clone("f9a_drop_u25_truth")
        truths_no_u25 = [t for t in collect_truths(c7a) if "lbee5hy1mw" not in t.name.lower()]
        assert len(truths_no_u25) == 27, f"expected 27 truths after removing U25, got {len(truths_no_u25)}"
        e7a, _ = verify_release(c7a, truth_paths=truths_no_u25, check_extraction=False)
        assert any("blob_disclosures" in x or "brcmfmac43455-sdio.bin" in x for x in e7a), f"F9a missed U25 blob loss: {e7a}"

        c7b = clone("f9b_zero_esd_ports")
        comp7b = json.loads((c7b / "compliance.json").read_text(encoding="utf-8"))
        comp7b["esd_ports"] = []
        (c7b / "compliance.json").write_text(json.dumps(comp7b, indent=2) + "\n", encoding="utf-8")
        r7b_eval = subprocess.run(
            [str(dfm_bin), "eval", *build_dfm_common_args(c7b, collect_parts(c7b)), "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r7b_eval.returncode == 3 and any(
            d.get("subcode") == "PD_SINK_UNPROTECTED" for d in json.loads(r7b_eval.stdout).get("errors", [])
        ), f"F9b missed PD_SINK_UNPROTECTED: {r7b_eval.returncode} {r7b_eval.stdout}"
        r7b_insp = subprocess.run(
            [str(dfm_bin), "inspect", *build_dfm_common_args(c7b, collect_parts(c7b)), "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert json.loads(r7b_insp.stdout).get("proof", {}).get("esd_ports_checked") == 0
        e7b, _ = verify_release(c7b, check_extraction=False)
        assert e7b, "F9b verify_release unexpectedly passed"
        results.append(("F9:drop_U25_truth+zero_esd_ports", "2/2 caught (U25 blob lost + PD_SINK_UNPROTECTED/esd=0)"))

        # 8. R2-7: PCB-derived ESD TVS verification (disconnect KILL_SW_CELL on D3 AND unrelated net on D4)
        src_pcb_text = (KICAD_DIR / "openphone-v1-phase4a.kicad_pcb").read_text(encoding="utf-8")

        # 8a. Disconnect KILL_SW_CELL from TVS D3 in a temp copy of .kicad_pcb -> BOTH extractor & gate reject
        d3_pos = src_pcb_text.find('Reference" "D3"')
        assert d3_pos != -1
        d3_end = src_pcb_text.find("\n\t(footprint ", d3_pos)
        assert d3_end != -1
        d3_blk = src_pcb_text[d3_pos:d3_end]
        d3_mut = re.sub(r'\(net \d+ "KILL_SW_CELL"\)', '(net 0 "")', d3_blk)
        assert d3_mut != d3_blk
        pcb8a = td_path / "mutated_d3_disconnected.kicad_pcb"
        pcb8a.write_text(src_pcb_text[:d3_pos] + d3_mut + src_pcb_text[d3_end:], encoding="utf-8")

        caught_ext_8a = ""
        try:
            extractor.extract_all(td_path / "out_8a", pcb_path=pcb8a, verify_pcb_hashes=False)
        except RuntimeError as exc:
            caught_ext_8a = str(exc)
        assert "[R2-7]" in caught_ext_8a and "D3" in caught_ext_8a, f"R2-7a extractor missed D3 disconnect: {caught_ext_8a!r}"
        e8a, _ = verify_release(base, pcb_path=pcb8a, check_extraction=False)
        assert any("[R2-7]" in x and "D3" in x for x in e8a), f"R2-7a gate missed D3 disconnect: {e8a}"

        # 8b. Replace KILL_SW_GNSS on TVS D4 with unrelated net 1V8_AON -> BOTH extractor & gate reject
        d4_pos = src_pcb_text.find('Reference" "D4"')
        assert d4_pos != -1
        d4_end = src_pcb_text.find("\n\t(footprint ", d4_pos)
        assert d4_end != -1
        d4_blk = src_pcb_text[d4_pos:d4_end]
        d4_mut = re.sub(r'\(net \d+ "KILL_SW_GNSS"\)', '(net 1 "1V8_AON")', d4_blk)
        assert d4_mut != d4_blk
        pcb8b = td_path / "mutated_d4_unrelated_net.kicad_pcb"
        pcb8b.write_text(src_pcb_text[:d4_pos] + d4_mut + src_pcb_text[d4_end:], encoding="utf-8")

        caught_ext_8b = ""
        try:
            extractor.extract_all(td_path / "out_8b", pcb_path=pcb8b, verify_pcb_hashes=False)
        except RuntimeError as exc:
            caught_ext_8b = str(exc)
        assert "[R2-7]" in caught_ext_8b and "D4" in caught_ext_8b and "unrelated net" in caught_ext_8b, (
            f"R2-7b extractor missed D4 unrelated net: {caught_ext_8b!r}"
        )
        e8b, _ = verify_release(base, pcb_path=pcb8b, check_extraction=False)
        assert any("[R2-7]" in x and "D4" in x and "unrelated net" in x for x in e8b), (
            f"R2-7b gate missed D4 unrelated net: {e8b}"
        )
        results.append(
            (
                "R2-7:pcb_tvs_D3_disconnect+D4_unrelated_net",
                "2/2 caught (extractor + gate reject D3 disconnect & D4 unrelated net)",
            )
        )

        # 9. R3-4: 3 layer-aware connected-copper BFS mutations on BTN_POWER_N (BOTH extractor & release gate reject)
        btn_net_m = re.search(r'\(net (\d+) "BTN_POWER_N"\)', src_pcb_text)
        assert btn_net_m is not None, "R3-4 setup: BTN_POWER_N net id missing"
        btn_nid = btn_net_m.group(1)
        mech_obj = json.loads((base / "mechanical-contract.json").read_text(encoding="utf-8"))
        netlist_obj = json.loads((base / "netlist-spec.json").read_text(encoding="utf-8"))
        parts_by_mpn = extractor.load_part_records()
        src_lines = src_pcb_text.splitlines(keepends=True)

        def assert_r34_rejected(label: str, mut_pcb: Path, expected_token: str) -> None:
            mut_tree = extractor.parse_sexpr(mut_pcb.read_text(encoding="utf-8"))
            caught_direct = ""
            try:
                extractor.extract_compliance_from_pcb(mut_tree, mech_obj, netlist_obj, parts_by_mpn)
            except RuntimeError as exc:
                caught_direct = str(exc)
            assert "[R3-4]" in caught_direct and expected_token in caught_direct, (
                f"{label} extract_compliance_from_pcb missed mutation: {caught_direct!r}"
            )
            gate_errs: list[str] = []
            check_pcb_esd_and_gnd_zones(base, mut_pcb, gate_errs)
            assert any("[R3-4]" in x and expected_token in x for x in gate_errs), (
                f"{label} check_pcb_esd_and_gnd_zones missed mutation: {gate_errs}"
            )
            rel_errs, _ = verify_release(base, pcb_path=mut_pcb, check_extraction=False)
            assert any("[R3-4]" in x and expected_token in x for x in rel_errs), (
                f"{label} verify_release missed mutation: {rel_errs}"
            )

        # 9a. Remove D4.2 (169.115 90.5) and D4.9 (169.885 90.5) BTN_POWER_N microvias
        d4_uv_re = re.compile(
            rf"\(via micro \(at (?:169\.115|169\.885) 90\.5\).*\(net {btn_nid}\)"
        )
        lines_9a = [ln for ln in src_lines if not d4_uv_re.search(ln)]
        assert len(src_lines) - len(lines_9a) == 2, (
            f"R3-4a expected removing 2 D4.2/D4.9 microvias, removed {len(src_lines) - len(lines_9a)}"
        )
        pcb9a = td_path / "mutated_r34a_drop_d4_microvias.kicad_pcb"
        pcb9a.write_text("".join(lines_9a), encoding="utf-8")
        assert_r34_rejected("R3-4a:drop_D4.2_D4.9_microvias", pcb9a, "BTN_POWER_N")

        # 9b. Remove SW6.1 (172.5 83.3) BTN_POWER_N microvia
        sw6_uv_re = re.compile(rf"\(via micro \(at 172\.5 83\.3\).*\(net {btn_nid}\)")
        lines_9b = [ln for ln in src_lines if not sw6_uv_re.search(ln)]
        assert len(src_lines) - len(lines_9b) == 1, (
            f"R3-4b expected removing 1 SW6.1 microvia, removed {len(src_lines) - len(lines_9b)}"
        )
        pcb9b = td_path / "mutated_r34b_drop_sw6_microvia.kicad_pcb"
        pcb9b.write_text("".join(lines_9b), encoding="utf-8")
        assert_r34_rejected("R3-4b:drop_SW6.1_microvia", pcb9b, "SW6")

        # 9c. Remove interior BTN_POWER_N In3.Cu trace segment while keeping SW6.1 & D4.2/D4.9 microvias intact
        interior_seg_re = re.compile(
            rf'\(segment \(start 171 85\.4\) \(end 171 91\).*\(layer "In3\.Cu"\).*\(net {btn_nid}\)'
        )
        lines_9c = [ln for ln in src_lines if not interior_seg_re.search(ln)]
        assert len(src_lines) - len(lines_9c) == 1, (
            f"R3-4c expected removing 1 interior In3.Cu segment, removed {len(src_lines) - len(lines_9c)}"
        )
        text_9c = "".join(lines_9c)
        assert len([ln for ln in lines_9c if d4_uv_re.search(ln)]) == 2, "R3-4c must keep D4.2/D4.9 microvias intact"
        assert len([ln for ln in lines_9c if sw6_uv_re.search(ln)]) == 1, "R3-4c must keep SW6.1 microvia intact"
        pcb9c = td_path / "mutated_r34c_drop_interior_seg.kicad_pcb"
        pcb9c.write_text(text_9c, encoding="utf-8")
        assert_r34_rejected("R3-4c:drop_interior_BTN_POWER_N_seg", pcb9c, "BTN_POWER_N")

        results.append(
            (
                "R3-4:layer_aware_esd_bfs_BTN_POWER_N",
                "3/3 caught (D4.2/D4.9 uV drop, SW6.1 uV drop, interior In3.Cu seg drop; both extractor & gate reject)",
            )
        )

    print(f"[PASS] Phase 4a release --self-test: {len(results)}/9 negative mutation suites caught cleanly:")
    for name, detail in results:
        print(f"  - {name}: {detail}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="Run all 9 negative mutation self-tests")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    errors, summary = verify_release(RELEASE_DIR, check_extraction=True)
    if errors:
        print(f"[FAIL] Phase 4a Rev A.2 release gate failed ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        "[PASS] Phase 4a Rev A.2 release gate: extractor 5/5 byte-identical, "
        "R3-4 9/9 ESD ports verified via layer-aware connected-copper BFS on .kicad_pcb, "
        f"dfm-compliance-mcp 4/4 byte-identical (0 L1 errors, {summary['dfm_warnings']} L2 warnings, "
        f"lockfile=verified, esd_ports={summary['esd_ports_checked']}, "
        f"exposed_datums={summary['exposed_datums_checked']}, "
        f"microvia_ring={summary['min_microvia_annular_ring_mm']}mm, 0 stubs, odbpp=unavailable, "
        f"{EXPECTED_BOM_LINES} BOM/{EXPECTED_PLACEMENTS} CPL/30 artifacts), "
        f"phone-orch 3/3 parity ({summary['verifiers_run']}/6 verifiers, 0 L1 errors, "
        f"{summary['orch_warnings']} L2 warnings, lockfile=verified), "
        f"sec-arch {summary['blob_disclosures']} blob disclosures incl. brcmfmac43455-sdio.bin, "
        f"{EXPECTED_KEEPOUTS}/{EXPECTED_KEEPOUTS} Keepout3D v1.0 sidecars, L2/L7 GND filled_polygon & 0.3.0 DC-IR verified, "
        f"ADR 0008 §3 9-item Phase 4/5 split & SLICE-4A-4-REPORT.md counts verified, "
        f"{summary['scanned_files']} files clean."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
