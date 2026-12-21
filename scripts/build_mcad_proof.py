#!/usr/bin/env python3
"""Build & verify parametric v1 phone 3D enclosure proofs via sculta 0.4.8-dev.

Generates (under gitignored cad/out/):
  - phone-v1-enclosure.glb, phone-v1-enclosure.step
  - phone-v1-enclosure-quad.png, phone-v1-enclosure.svg
  - phone-v1-internal-back.png, phone-v1-internal-iso.png (with rear_cover hidden)
  - phone-v1-enclosure.glb.sculta-meta.json (strict .sculta-meta.json v1.0)
  - phone-v1.mechanical-contract.json (validated against schemas/mechanical-contract.schema.json)

Pass --sync-example to also update examples/sample-mechanical-contract.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CAD_SCRIPT = REPO_ROOT / "cad" / "phone-v1-enclosure.sculta"
OUT_DIR = REPO_ROOT / "cad" / "out"
BUDGET_PATH = REPO_ROOT / "examples" / "phone-v1.budget.json"
MECH_SCHEMA_PATH = REPO_ROOT / "schemas" / "mechanical-contract.schema.json"
EXAMPLE_MECH_PATH = REPO_ROOT / "examples" / "sample-mechanical-contract.json"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import validate_schemas  # noqa: E402


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_sculta(args: list[str], stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    sculta_bin = shutil.which("sculta")
    if not sculta_bin:
        raise RuntimeError("`sculta` binary not found on PATH")
    proc = subprocess.run(
        [sculta_bin, *args],
        input=stdin_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"sculta failed (exit {proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def bbox6(part: dict[str, Any]) -> list[float]:
    return [round(float(v), 4) for v in (*part["bbox_min"], *part["bbox_max"])]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and verify v1 phone MCAD proof.")
    parser.add_argument(
        "--sync-example",
        action="store_true",
        help="Write validated mechanical-contract JSON to examples/sample-mechanical-contract.json.",
    )
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    budget = json.loads(BUDGET_PATH.read_text(encoding="utf-8"))
    mech_schema = json.loads(MECH_SCHEMA_PATH.read_text(encoding="utf-8"))

    glb_path = OUT_DIR / "phone-v1-enclosure.glb"
    step_path = OUT_DIR / "phone-v1-enclosure.step"
    quad_png = OUT_DIR / "phone-v1-enclosure-quad.png"
    svg_path = OUT_DIR / "phone-v1-enclosure.svg"
    internal_back_png = OUT_DIR / "phone-v1-internal-back.png"
    internal_iso_png = OUT_DIR / "phone-v1-internal-iso.png"
    meta_path = OUT_DIR / "phone-v1-enclosure.glb.sculta-meta.json"
    contract_path = OUT_DIR / "phone-v1.mechanical-contract.json"

    sculta_ver_out = run_sculta(["--version"]).stdout.strip()
    sculta_ver = sculta_ver_out.split()[-1] if sculta_ver_out else "unknown"

    # 1. Full assembly build, strict mechanical critique, exports, and quad studio preview
    eval_proc = run_sculta(
        [
            "eval",
            "--unit",
            "mm",
            "--strict",
            "--critique",
            "--profile",
            "mechanical",
            "--scene",
            "--json",
            "--out",
            f"{glb_path},{step_path}",
            "--render",
            str(quad_png),
            "--draw",
            str(svg_path),
            "--size",
            "1024",
            "--view",
            "quad",
            str(CAD_SCRIPT),
        ]
    )
    data = json.loads(eval_proc.stdout)

    # 2. Open-back internal packaging renders (rear_cover removed; camera aimed at -Z cavity)
    open_back_script = CAD_SCRIPT.read_text(encoding="utf-8") + '\ndel("rear_cover")\n'
    cam_back_path = OUT_DIR / "cam-internal-back.json"
    cam_iso_path = OUT_DIR / "cam-internal-iso.json"
    cam_back_path.write_text(
        json.dumps(
            {
                "eye": [0.0, 0.0, -240.0],
                "target": [0.0, 0.0, -1.0],
                "up": [0.0, 1.0, 0.0],
                "width": 1024,
                "height": 1024,
                "ortho_height": 170.0,
            }
        ),
        encoding="utf-8",
    )
    cam_iso_path.write_text(
        json.dumps(
            {
                "eye": [125.0, -145.0, -145.0],
                "target": [0.0, 0.0, -1.0],
                "up": [0.0, 0.0, -1.0],
                "width": 1024,
                "height": 1024,
                "fov_y_degrees": 38.0,
            }
        ),
        encoding="utf-8",
    )
    run_sculta(
        [
            "render",
            "--unit",
            "mm",
            "--strict",
            "--scene",
            "--camera",
            str(cam_back_path),
            "--out",
            str(internal_back_png),
            "-",
        ],
        stdin_text=open_back_script,
    )
    run_sculta(
        [
            "render",
            "--unit",
            "mm",
            "--strict",
            "--scene",
            "--camera",
            str(cam_iso_path),
            "--out",
            str(internal_iso_png),
            "-",
        ],
        stdin_text=open_back_script,
    )

    # 3. Deterministic geometry, manifold, lint, envelope, battery & clearance gates
    failures: list[str] = []
    if not data.get("ok"):
        failures.append("sculta eval returned ok=false")
    if data.get("boolean_approximate"):
        failures.append("sculta boolean_approximate=true (exact manifold required)")

    parts: dict[str, dict[str, Any]] = data.get("parts", {})
    if len(parts) < 10:
        failures.append(f"expected >= 10 parts, got {len(parts)}")

    for name, p in sorted(parts.items()):
        if not p.get("watertight"):
            failures.append(f"{name}: not watertight")
        if p.get("non_manifold_edges", 0) != 0:
            failures.append(f"{name}: non_manifold_edges={p['non_manifold_edges']}")
        if p.get("non_manifold_verts", 0) != 0:
            failures.append(f"{name}: non_manifold_verts={p['non_manifold_verts']}")
        if p.get("boundary_edges", 0) != 0:
            failures.append(f"{name}: boundary_edges={p['boundary_edges']}")
        if p.get("degenerate_faces", 0) != 0:
            failures.append(f"{name}: degenerate_faces={p['degenerate_faces']}")

    findings = data.get("lint", {}).get("findings", [])
    bad_codes = {"INTERSECTION", "COLLISION", "OVERLAP", "NEAR_GAP"}
    blocking = [f for f in findings if f.get("code") in bad_codes]
    if blocking:
        failures.append(f"blocking lint findings: {json.dumps(blocking, indent=2)}")

    # Structural body envelope (midframe + cover_glass + rear_cover)
    body_parts = [parts[k] for k in ("midframe", "cover_glass", "rear_cover")]
    body_min = [min(p["bbox_min"][i] for p in body_parts) for i in range(3)]
    body_max = [max(p["bbox_max"][i] for p in body_parts) for i in range(3)]
    body_size = [round(body_max[i] - body_min[i], 3) for i in range(3)]

    all_min = [min(p["bbox_min"][i] for p in parts.values()) for i in range(3)]
    all_max = [max(p["bbox_max"][i] for p in parts.values()) for i in range(3)]
    all_size = [round(all_max[i] - all_min[i], 3) for i in range(3)]

    env = budget["envelope"]
    if body_size[0] > env["x_max_mm"] + 1e-6:
        failures.append(f"body X {body_size[0]} mm > x_max_mm {env['x_max_mm']}")
    if body_size[1] > env["y_max_mm"] + 1e-6:
        failures.append(f"body Y {body_size[1]} mm > y_max_mm {env['y_max_mm']}")
    if body_size[2] > env["z_max_mm"] + 1e-6:
        failures.append(f"body Z {body_size[2]} mm > z_max_mm {env['z_max_mm']}")

    bat_vol_mm3 = float(parts["battery_pack"]["volume"])
    implied_mah = (bat_vol_mm3 / 1000.0) * 675.0 / float(budget["battery"]["nominal_v"])
    if bat_vol_mm3 < 25000.0:
        failures.append(f"battery_pack volume {bat_vol_mm3:.1f} mm^3 < 25000 mm^3")

    min_req_gap = float(env["min_clearance_mm"])
    clearances: list[tuple[str, str, float]] = []
    for match in re.finditer(
        r"query:\s+clearance\(([^,]+),\s*([^)]+)\):\s+(\w+)\s+min_dist=([0-9.]+)",
        data.get("text", ""),
    ):
        a, b, state, dist_s = match.group(1), match.group(2), match.group(3), match.group(4)
        dist = float(dist_s)
        clearances.append((a.strip(), b.strip(), dist))
        if state != "CLEAR" or dist < min_req_gap - 1e-6:
            failures.append(
                f"clearance({a}, {b}) = {dist:.4f} mm ({state}) < min_clearance_mm {min_req_gap}"
            )

    if len(clearances) < 8:
        failures.append(f"expected >= 8 clearance queries parsed, got {len(clearances)}")

    if failures:
        print("MCAD VERIFICATION FAILED:", file=sys.stderr)
        for msg in failures:
            print(f"  - {msg}", file=sys.stderr)
        if findings:
            print("All lint findings:", json.dumps(findings, indent=2), file=sys.stderr)
        print("sculta text output:\n" + data.get("text", ""), file=sys.stderr)
        return 1

    # 4. Emit strictly compliant .sculta-meta.json v1.0 sidecar
    keepouts_3d = [
        {"refdes": "U1", "bbox_mm": bbox6(parts["ap_pmic_shield_can"]), "layer": "top"},
        {"refdes": "U2_U3", "bbox_mm": bbox6(parts["rot_ec_block"]), "layer": "top"},
        {"refdes": "U4", "bbox_mm": bbox6(parts["baseband_module"]), "layer": "bottom"},
        {"refdes": "CAM1", "bbox_mm": bbox6(parts["rear_camera_module"]), "layer": "bottom"},
        {"refdes": "J1", "bbox_mm": bbox6(parts["usb_c_receptacle"]), "layer": "bottom"},
        {"refdes": "SW_KILL", "bbox_mm": bbox6(parts["kill_switch_bank"]), "layer": "edge"},
        {"refdes": "BAT1", "bbox_mm": bbox6(parts["battery_pack"]), "layer": "internal"},
    ]
    source_sha = sha256_file(CAD_SCRIPT)
    sculta_meta = {
        "schema_version": "1.0",
        "producer": {
            "tool": "sculta",
            "version": sculta_ver,
            "source_sha256": source_sha,
        },
        "artifact_path": glb_path.name,
        "format": "glb",
        "units": "mm",
        "bounds": {
            "width": body_size[0],
            "height": body_size[1],
        },
        "semantic_anchors": {
            "midframe": {
                "bbox": [body_min[0], body_min[1], body_max[0], body_max[1]],
                "center": [0.0, 0.0],
                "ports": {
                    "usb_c": [0.0, -76.0],
                    "rear_camera": [16.0, 50.0],
                    "front_camera": [0.0, 68.0],
                    "kill_switch_center": [-36.5, 40.0],
                },
            }
        },
        "palette_tokens": {
            "al_6061_t6": "#b8bfc9",
            "rear_composite": "#2b3642",
            "kill_switch_red": "#c22924",
            "pcb_soldermask": "#145730",
        },
        "safe_zones": [
            {
                "name": "battery_bay",
                "bbox": [-31.75, -59.0, 31.75, 20.0],
            },
            {
                "name": "mainboard_upper",
                "bbox": [-32.5, 22.0, 32.5, 64.0],
            },
        ],
        "timing_cues": [],
        "keepouts_3d": keepouts_3d,
    }
    meta_path.write_text(json.dumps(sculta_meta, indent=2) + "\n", encoding="utf-8")
    meta_sha = sha256_file(meta_path)

    # 5. Emit & validate mechanical-contract.json linked to live sculta-meta SHA-256
    mech_contract: dict[str, Any] = {
        "schema_version": "0.1.0",
        "contract_id": "openphone-v1-evt1-mech-sculta",
        "units": "mm",
        "coord_frame": "right_handed_z_up_pcb_top_center",
        "pcb_thickness_mm": 0.8,
        "board_outline_mm": {
            "outer_polygon": [
                [-32.5, 22.0],
                [32.5, 22.0],
                [32.5, 64.0],
                [-32.5, 64.0],
            ]
        },
        "mounting_holes": [
            {"id": "mh_bl", "center_mm": [-29.5, 25.0], "drill_d_mm": 1.6, "keepout_d_mm": 3.4, "plated": True},
            {"id": "mh_br", "center_mm": [29.5, 25.0], "drill_d_mm": 1.6, "keepout_d_mm": 3.4, "plated": True},
            {"id": "mh_tl", "center_mm": [-29.5, 61.0], "drill_d_mm": 1.6, "keepout_d_mm": 3.4, "plated": True},
            {"id": "mh_tr", "center_mm": [29.5, 61.0], "drill_d_mm": 1.6, "keepout_d_mm": 3.4, "plated": True},
        ],
        "external_datums": [
            {"id": "port_usb_c", "kind": "usb_c", "center_mm": [0.0, -76.0, -2.05], "axis": "-y", "aperture_mm": [9.4, 3.6], "tolerance_mm": 0.15},
            {"id": "btn_power", "kind": "power_button", "center_mm": [36.5, 30.0, -0.4], "axis": "+x", "aperture_mm": [9.5, 2.2], "tolerance_mm": 0.15},
            {"id": "btn_volume", "kind": "volume_button", "center_mm": [36.5, 48.0, -0.4], "axis": "+x", "aperture_mm": [18.0, 2.2], "tolerance_mm": 0.15},
            {"id": "sw_kill_cellular", "kind": "kill_switch", "center_mm": [-36.5, 28.0, -0.4], "axis": "-x", "aperture_mm": [3.6, 2.0], "tolerance_mm": 0.15},
            {"id": "sw_kill_wifi_bt", "kind": "kill_switch", "center_mm": [-36.5, 34.0, -0.4], "axis": "-x", "aperture_mm": [3.6, 2.0], "tolerance_mm": 0.15},
            {"id": "sw_kill_mic", "kind": "kill_switch", "center_mm": [-36.5, 40.0, -0.4], "axis": "-x", "aperture_mm": [3.6, 2.0], "tolerance_mm": 0.15},
            {"id": "sw_kill_camera", "kind": "kill_switch", "center_mm": [-36.5, 46.0, -0.4], "axis": "-x", "aperture_mm": [3.6, 2.0], "tolerance_mm": 0.15},
            {"id": "sw_kill_gnss", "kind": "kill_switch", "center_mm": [-36.5, 52.0, -0.4], "axis": "-x", "aperture_mm": [3.6, 2.0], "tolerance_mm": 0.15},
            {"id": "cam_rear_main", "kind": "rear_camera", "center_mm": [16.0, 50.0, -4.8], "axis": "-z", "aperture_mm": [17.0, 17.0], "tolerance_mm": 0.2},
            {"id": "cam_front", "kind": "front_camera", "center_mm": [0.0, 68.0, 2.3], "axis": "+z", "aperture_mm": [6.0, 6.0], "tolerance_mm": 0.15},
            {"id": "mic_primary", "kind": "microphone", "center_mm": [-16.0, -76.0, -1.6], "axis": "-y", "aperture_mm": [1.8, 1.8], "tolerance_mm": 0.15},
            {"id": "mic_secondary", "kind": "microphone", "center_mm": [14.0, 76.0, -1.2], "axis": "+y", "aperture_mm": [1.5, 1.5], "tolerance_mm": 0.15},
            {"id": "spk_main", "kind": "speaker", "center_mm": [17.0, -76.0, -1.6], "axis": "-y", "aperture_mm": [12.0, 2.2], "tolerance_mm": 0.2},
            {"id": "rf_slit_tl", "kind": "antenna_slit", "center_mm": [-36.5, 62.0, -0.2], "axis": "-x", "aperture_mm": [1.5, 7.6], "tolerance_mm": 0.1},
            {"id": "rf_slit_tr", "kind": "antenna_slit", "center_mm": [36.5, 62.0, -0.2], "axis": "+x", "aperture_mm": [1.5, 7.6], "tolerance_mm": 0.1},
            {"id": "rf_slit_bl", "kind": "antenna_slit", "center_mm": [-36.5, -62.0, -0.2], "axis": "-x", "aperture_mm": [1.5, 7.6], "tolerance_mm": 0.1},
            {"id": "rf_slit_br", "kind": "antenna_slit", "center_mm": [36.5, -62.0, -0.2], "axis": "+x", "aperture_mm": [1.5, 7.6], "tolerance_mm": 0.1},
        ],
        "keepouts_3d": keepouts_3d,
        "antenna_keepouts": [
            {
                "id": "ant_keepout_top_lte",
                "bbox_mm": [-33.0, 64.0, -4.0, 33.0, 73.5, 1.5],
                "banned_materials": ["copper", "aluminum", "steel_fastener", "emi_shield", "battery"],
            },
            {
                "id": "ant_keepout_bottom_div",
                "bbox_mm": [-33.0, -73.5, -4.0, 33.0, -61.0, 1.5],
                "banned_materials": ["emi_shield", "battery"],
            },
        ],
        "emi_shield_cans": [
            {
                "id": "shield_ap_pmic",
                "bbox_mm": bbox6(parts["ap_pmic_shield_can"]),
                "layer": "top",
                "grounded_fence_pitch_mm": 1.2,
            },
            {
                "id": "shield_baseband",
                "bbox_mm": bbox6(parts["baseband_module"]),
                "layer": "bottom",
                "grounded_fence_pitch_mm": 1.0,
            },
        ],
        "fpc_routes": [
            {
                "id": "fpc_display_dsi",
                "from_ref": "J2",
                "to_ref": "DISP1",
                "min_bend_radius_mm": 0.6,
                "actual_min_radius_mm": 0.85,
                "waypoints_mm": [
                    [22.0, 26.0, 0.0],
                    [22.0, 26.0, 1.9],
                    [22.0, 26.0, 2.45],
                ],
            },
            {
                "id": "fpc_battery",
                "from_ref": "J3",
                "to_ref": "BAT1",
                "min_bend_radius_mm": 0.5,
                "actual_min_radius_mm": 0.75,
                "waypoints_mm": [
                    [0.0, 22.0, -0.8],
                    [0.0, 21.0, -1.0],
                    [0.0, 20.0, -1.0],
                ],
            },
            {
                "id": "fpc_usb_sub",
                "from_ref": "J4",
                "to_ref": "J1_SUB",
                "min_bend_radius_mm": 0.6,
                "actual_min_radius_mm": 0.9,
                "waypoints_mm": [
                    [28.0, 22.0, -0.8],
                    [32.5, 0.0, -0.8],
                    [28.0, -61.0, -0.8],
                ],
            },
        ],
        "assembly_sequence": [
            {"step": 1, "part_id": "midframe", "insertion_axis": "-z", "serviceable": False},
            {"step": 2, "part_id": "mainboard_pcb", "insertion_axis": "-z", "serviceable": True, "tool": "T4_torx"},
            {"step": 3, "part_id": "usb_sub_pcb", "insertion_axis": "-z", "serviceable": True, "tool": "T4_torx"},
            {"step": 4, "part_id": "battery_pack", "insertion_axis": "-z", "serviceable": True, "tool": "pull_tab_no_glue"},
            {"step": 5, "part_id": "rear_cover", "insertion_axis": "-z", "serviceable": True, "tool": "T4_torx"},
        ],
        "upstream_meta_sha256": {
            "mcad_sculta_meta": meta_sha,
        },
    }

    errs = validate_schemas.validate_instance(mech_contract, mech_schema, mech_schema)
    if errs:
        print("ERROR: Generated mechanical-contract failed schema validation:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1

    contract_text = json.dumps(mech_contract, indent=2) + "\n"
    contract_path.write_text(contract_text, encoding="utf-8")
    if args.sync_example:
        EXAMPLE_MECH_PATH.write_text(contract_text, encoding="utf-8")

    print(f"[PASS] sculta {sculta_ver} built {len(parts)} watertight manifold parts in {data['elapsed_ms']:.2f} ms (boolean_approximate=false)")
    print(f"[PASS] Body envelope: {body_size[0]:.2f} x {body_size[1]:.2f} x {body_size[2]:.2f} mm (limit {env['x_max_mm']} x {env['y_max_mm']} x {env['z_max_mm']} mm)")
    print(f"[PASS] With proud buttons/switches: {all_size[0]:.2f} x {all_size[1]:.2f} x {all_size[2]:.2f} mm")
    print(f"[PASS] Battery bay volume: {bat_vol_mm3:.1f} mm^3 ({bat_vol_mm3 / 1000.0:.2f} cm^3, ~{implied_mah:.0f} mAh @ 3.85 V, 675 Wh/L)")
    print(f"[PASS] Mechanical lint: clean={data['lint']['clean']}, findings={len(findings)}")
    print(f"[PASS] Clearances verified ({len(clearances)}/{len(clearances)} >= {min_req_gap:.2f} mm):")
    for a, b, dist in clearances:
        print(f"       - clearance({a}, {b}) = {dist:.4f} mm")
    print(f"[PASS] Wrote {glb_path.relative_to(REPO_ROOT)}, {step_path.relative_to(REPO_ROOT)}, {svg_path.relative_to(REPO_ROOT)}")
    print(f"[PASS] Wrote {quad_png.relative_to(REPO_ROOT)}, {internal_back_png.relative_to(REPO_ROOT)}, {internal_iso_png.relative_to(REPO_ROOT)}")
    print(f"[PASS] Wrote {meta_path.relative_to(REPO_ROOT)} (v1.0, sha256={meta_sha[:12]}...)")
    print(f"[PASS] Validated {contract_path.relative_to(REPO_ROOT)}" + (f" + synced {EXAMPLE_MECH_PATH.relative_to(REPO_ROOT)}" if args.sync_example else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
