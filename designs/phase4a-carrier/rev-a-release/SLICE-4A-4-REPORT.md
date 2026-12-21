# Phase 4a Slice `4a-4` Rev A.1 Manufacturing Release Report

- **Project:** `openphone-v1-phase4a` (`openphone-v1-phase4a-carrier`, Rev `rev-a.1`)
- **Release Lock Version / Status / Date:** `0.2.0` / `final` / `2026-12-21`
- **Stackup & Fab Rulepack:** `8L 1+N+1` HDI (`150 × 100 × 1.60 mm`, `jlcpcb_pcbway_eurocircuits_hdi`, [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md))
- **Pinned KiCad Toolchain:** `kicad-cli 9.0.9` (`kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729`)
- **Governance Status:** Automated Layer 1–3 contracts, KiCad 9 ERC/DRC/DC-IR/fab exports, `dfm-compliance-mcp`, and `phone-orch` (`6/6` native verifiers) are **PASS / LOCKED**. Physical copper tape-out remains gated on human electrical-engineer sign-off of all **9** Layer 4 blind-EE items in [ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md).

## 1. Canonical Contract & Sourcing Summary

All numeric counts below are derived directly from the validated Rev A.1 release artifacts and asserted verbatim by `scripts/check_phase4a_release.py`:

| Metric | Value | Source Artifact |
| :--- | :---: | :--- |
| BOM lines / total board placements | `74` lines / `201` placements | `designs/phase4a-carrier/bom.lock.json` (`epf.bom.lock.v1`, `pcba: jlcpcb`) |
| BOM amortized unit cost (`qty=5` / `qty=100`) | `$441.06615` / `$187.36235` | `designs/phase4a-carrier/bom.lock.json` (target `$441.07`, cap `$520.00`) |
| BOM pack-min cash outlay (`qty=5` / `qty=100`) | `$12,031.40540` / `$19,372.07460` | `designs/phase4a-carrier/bom.lock.json` |
| Placed BOM components + M3 mounting holes | `201` placements + `4` mounting holes | `placement-plan.json` (`0` 2D courtyard overlaps) |
| Netlist components / nets | `201` components / `323` nets | `netlist-spec.json` |
| Electrical-intent active instances | `52` instances | `electrical-intent.json` |
| Power rails / sequencing edges | `18` rails / `17` sequencing edges | `electrical-intent.json` |
| Hardware kill switches | `5` kill switches (`SW1`–`SW5`) | `electrical-intent.json` (`cellular`, `wifi_bt`, `microphone`, `camera`, `gnss`) |
| Pinmux assignments | `44` pinmux assignments | `electrical-intent.json` |
| High-speed buses / RF chains / trust domains / bus links | `6` / `3` / `8` / `16` | `electrical-intent.json` |
| 3D mechanical keepouts / external datums | `61` `Keepout3D` / `13` external datums | `mechanical-contract.json` (exact 3-field `.sculta-meta.json` v1.0 shape) |
| PDF-verified `ComponentTruth` records | `28` truths (`14` Slice `4a-1` + `14` `rev-a-release/`) | `designs/phase4a-carrier/{truths/,rev-a-release/truths/}` |
| Dated `PartRecord` sourcing snapshots | `29` PartRecords (`15` Slice `4a-1` + `14` `rev-a-release/`) | `designs/phase4a-carrier/{parts/,rev-a-release/parts/}` |
| Disclosed binary blobs (`sec-arch-mcp`) | `4` blob disclosures | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` (`B1`), `mali_csffw.bin` (`B2`), `eg25g_mdm9207_modem_fw` (`B2`), `brcmfmac43455-sdio.bin` (`B2`) |
| ESD ports / exposed datums checked | `esd_ports=9` / `exposed_datums=9` | `compliance.json` & `dfm-release.json` (`>= 8.0 kV` contact / `>= 15.0 kV` air) |

## 2. Extracted KiCad 9 PCB Geometry & DFM Proof

`scripts/extract_phase4a_release_inputs.py` extracts `pcb-metrics.json` directly from `designs/phase4a-carrier/kicad/openphone-v1-phase4a.kicad_pcb` and `.kicad_pro`:

- **Copper layers & finished thickness:** `8` copper layers (`F.Cu`, `In1.Cu`–`In6.Cu`, `B.Cu`), `1.6 mm` total stackup thickness.
- **Trace / clearance floor:** `min_trace_mm=0.075`, `min_space_mm=0.075` (Rulepack floor: `0.075 mm`).
- **Laser `VIPPO` microvia geometry:** `min_microvia_drill_mm=0.1`, `min_microvia_annular_ring_mm=0.05`, `microvia_depth_mm=0.065`, `microvia_aspect_ratio_max=0.65`, `has_vippo=true` (Rulepack floor: `0.050 mm` laser ring, `<= 1.0` aspect ratio).
- **Mechanical core / through via geometry:** `min_annular_ring_mm=0.1` (`0.20 / 0.40 mm`, `+0.025 mm` margin above `0.075 mm` mechanical floor).
- **Footprint provenance:** `40` official KiCad 9 footprints + `5` custom Phase 4a footprints (`designs/phase4a-carrier/kicad/footprint-provenance.json`).
- **Continuous GND reference planes:** `In1.Cu` (`L2`) = `13847.56 mm²`, `In6.Cu` (`L7`) = `14004.41 mm²` with verified `(filled_polygon ...)` copper pours.

## 3. KiCad 9 ERC, DRC, & 4-Path DC IR Verification

- **ERC (`erc-report.json`):** `0` errors, `0` warnings (`power_pin_not_driven=error`, unmodified KiCad 9 default 12×12 pin matrix, empty exclusions).
- **DRC (`drc-report.json`):** `0` errors, `0` warnings, `0` unconnected items, `0` schematic parity issues (`track_dangling=warning`, empty exclusions).
- **Live CPL Parity (`fab-export-manifest.json`):** `201` placements, `0.0 mm` maximum position error vs. `placement-plan.json` (`<= 0.01 mm` gate).
- **4-Path DC IR (`pcb-dc-ir-report.json`, `all_pass=true`, budget `<= 3.0%`):**
  - `RS1` (`VSYS_NVDC`, `3.80 V`, `3.0 A`): `R_pcb = 3.345 mΩ`, total drop `16.035 mV` (`0.422%`)
  - `RS2` (`VCC_3V3_BB`, `3.30 V`, `1.2 A`): `R_pcb = 1.857 mΩ`, total drop `4.628 mV` (`0.14%`)
  - `RS3` (`VDD_CPU_BIG_0V85`, `0.85 V`, `3.0 A`): `R_pcb = 4.426 mΩ` (`<= 4.5 mΩ`), total drop `19.278 mV` (`2.268%`)
  - `RS4` (`VDD_LOGIC_0V75`, `0.75 V`, `3.0 A`): `R_pcb = 3.619 mΩ` (`<= 4.5 mΩ`), total drop `16.857 mV` (`2.248%`)

## 4. Finalized Verifier Locks & Manufacturing Bundle Manifest

- **KiCad Fab Artifacts (`28` real artifacts):** `15` Gerbers (`RS-274X`), `1` Gerber jobfile (`Gerber-Job`), `5` Excellon drills (`Excellon`), `5` drill maps (`RS-274X`), `1` IPC-2581C XML (`IPC-2581C`), `1` live CPL CSV (`CSV`).
- **Bound `fab-bundle-manifest.json` (`30` artifact entries, `74` BOM rows / `201` placements, `201` real CPL rows):**
  - Includes all `28` real KiCad artifacts (`status="generated"`, canonical SHA-256 digests), `1` generated BOM (`bom-manifest-rows.json`, SHA-256 matching `section_sha256["bom"]`), and `1` explicit `odbpp` entry (`status="unavailable"`, `sha256=""` — KiCad 9 CLI does not natively export ODB++).
  - Contains **zero** `"manifest_stub"` and **zero** `"stub_awaiting_kicad_pcb"` entries.
- **`dfm-compliance-mcp` Finalized Release (`dfm-release.json`):**
  - `0` L1 errors, `28` honest L2 `SINGLE_SOURCE_CRITICAL` warnings, `esd_ports_checked=9`, `exposed_datums_checked=9`, `min_microvia_annular_ring_mm=0.05`.
  - Lockfile `0.2.0` (`2026-12-21`): `source_sha256 = 81f28442a31fdcce29e6399b57ad3ca15865ca75c78b85a43d592d7ffb340d98`, `assets_sha256 = 58c80c345c13831901752b6db8c60f579de93125a3f6ae7965f01adccadd22e2`.
- **`phone-orch` Finalized Release (`phone-orch-release.json`):**
  - `6/6` native verifiers (`dfm-compliance-mcp`, `ee-verify-mcp`, `fw-hil-mcp`, `rf-mcp`, `sec-arch-mcp`, `thermal-mec-mcp`), `0` L1 errors, `32` honest L2 warnings (`28` `SINGLE_SOURCE_CRITICAL`, `3` `BLOB_POLICY_VIOLATION` disclosures, `1` `OVERFLOW` notice `$451.14` vs. `$441.07` target within `$520.00` cap).
  - System budget proof: `mass_total_g = 264.0 g` (`<= 320.0 g`), `z_nominal_sum_mm = 20.6 mm`, `z_worst_case_max_mm = 21.76 mm` (`<= 24.0 mm`).
  - Lockfile `0.2.0` (`2026-12-21`): `source_sha256 = 030da7a492506ff87d50a5773e14acfc4d36dbbd6eb34c359c19bbfddbea42fc`, `assets_sha256 = c092f2099a2b87bbf78ab415bc59aedc9a46c56310d0bea1b617074194dabb02`.

## 5. Layer 4 Blind-EE Pre-Fab Sign-Off Gate

Before ordering physical PCBs or PCBA from a fabrication vendor, all **9** mandatory engineering sign-off items documented in [ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) remain **OPEN** (including replacing `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` on `U1` with full 1,253-ball `RK3588S` BSDL verification while keeping `AN37`/`AN38` = `VSS` and `RK3588S2` permanently blocked per `FU-009`).
