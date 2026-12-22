# Phase 4a Slice `4a-4` Rev A.2 Manufacturing Release Report

- **Project:** `openphone-v1-phase4a` (`openphone-v1-phase4a-carrier`, Rev `rev-a.2`)
- **Release Lock Version / Status / Date:** `0.2.0` / `final` / `2026-12-21`
- **Stackup & Fab Rulepack:** `8L 1+N+1` HDI (`150 × 100 × 1.60 mm`, `jlcpcb_pcbway_eurocircuits_hdi`, [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md))
- **Pinned KiCad Toolchain:** `kicad-cli 9.0.9` (`kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729`)
- **Governance Status:** Automated Layer 1–3 contracts, KiCad 9 ERC/DRC/2D-FD-mesh Kirchhoff DC-IR/fab exports, layer-aware BFS PCB-derived ESD TVS verification, `dfm-compliance-mcp`, and `phone-orch` (`6/6` native verifiers) are **PASS / LOCKED**. Physical copper tape-out remains gated on human electrical-engineer sign-off of the **9** Layer 4 blind-EE items in [ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md), split into **Phase 4 Exit / Gate 1 Pre-Fab (`#1–#5, #9`)** and **Phase 5 Physical Bench Qualification (`#6–#8`)**.

## 1. Canonical Contract & Sourcing Summary

All numeric counts below are derived directly from the validated Rev A.2 release artifacts and asserted verbatim by `scripts/check_phase4a_release.py`:

| Metric | Value | Source Artifact |
| :--- | :---: | :--- |
| BOM lines / total board placements | `80` lines / `213` placements | `designs/phase4a-carrier/bom.lock.json` (`epf.bom.lock.v1`, `pcba: jlcpcb`) |
| BOM amortized unit cost (`qty=5` / `qty=100` partial) | `$442.37725` (`$442.38/bd`) / `$188.36745` (`partial`: `U1`, `U2`, `U21`/`U22` unpriced tiers) | `designs/phase4a-carrier/bom.lock.json` (target `$442.38`, cap `$520.00`) |
| BOM pack-min cash outlay (`qty=5` / `qty=100` partial) | `$12,050.68390` (`$2,548.98` MOQ-1 `BULK`/`TRAY`) / `$19,485.41880` (`partial`: `U1`, `U2`, `U21`/`U22` unpriced tiers) | `designs/phase4a-carrier/bom.lock.json` |
| Placed BOM components + M3 mounting holes | `213` placements + `4` mounting holes | `placement-plan.json` (`0` 2D courtyard overlaps) |
| Netlist components / nets | `213` components / `277` nets (`54` NC pins) | `netlist-spec.json` (`net_count == len(nets) == 277`) |
| Electrical-intent active instances | `57` instances | `electrical-intent.json` |
| Power rails / sequencing edges | `18` rails / `17` sequencing edges | `electrical-intent.json` |
| Hardware kill switches | `5` kill switches (`SW1`–`SW5`) | `electrical-intent.json` (`cellular`, `wifi_bt`, `microphone`, `camera`, `gnss`) |
| Pinmux assignments | `47` pinmux assignments | `electrical-intent.json` |
| High-speed buses / RF chains / trust domains / bus links | `6` / `3` / `8` / `16` | `electrical-intent.json` |
| 3D mechanical keepouts / external datums | `67` `Keepout3D` / `13` external datums | `mechanical-contract.json` (exact 3-field `.sculta-meta.json` v1.0 shape) |
| PDF-verified `ComponentTruth` records | `28` truths (`14` Slice `4a-1` + `14` `rev-a-release/`) | `designs/phase4a-carrier/{truths/,rev-a-release/truths/}` |
| Dated `PartRecord` sourcing snapshots | `29` PartRecords (`15` Slice `4a-1` + `14` `rev-a-release/`) | `designs/phase4a-carrier/{parts/,rev-a-release/parts/}` |
| Disclosed binary blobs (`sec-arch-mcp`) | `4` blob disclosures | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` (`B1`), `mali_csffw.bin` (`B2`), `eg25g_mdm9207_modem_fw` (`B2`), `brcmfmac43455-sdio.bin` (`B2`) |
| ESD ports / exposed datums checked (PCB-derived) | `esd_ports=9` / `exposed_datums=9` | `compliance.json` derived from `.kicad_pcb` TVS `D1`–`D4` (`TPD4E05U06DQAR`, `12.0 kV` contact / `15.0 kV` air) |

## 2. Extracted KiCad 9 PCB Geometry & DFM Proof

`scripts/extract_phase4a_release_inputs.py` extracts `pcb-metrics.json` and `compliance.json` directly from `designs/phase4a-carrier/kicad/openphone-v1-phase4a.kicad_pcb` and `.kicad_pro`:

- **Copper layers & finished thickness:** `8` copper layers (`F.Cu`, `In1.Cu`–`In6.Cu`, `B.Cu`), `1.6 mm` total stackup thickness.
- **Trace / clearance floor:** `min_trace_mm=0.075`, `min_space_mm=0.075` (Rulepack floor: `0.075 mm`).
- **Laser `VIPPO` microvia geometry:** `min_microvia_drill_mm=0.1`, `min_microvia_annular_ring_mm=0.05`, `microvia_depth_mm=0.065`, `microvia_aspect_ratio_max=0.65`, `has_vippo=true` (Rulepack floor: `0.050 mm` laser ring, `<= 1.0` aspect ratio).
- **Mechanical core / through via geometry:** `min_annular_ring_mm=0.1` (`0.20 / 0.40 mm`, `+0.025 mm` margin above `0.075 mm` mechanical floor).
- **`U1` (`RK3588S`) manufacturer ballmap:** `1,253/1,253` Rev 1.1 datasheet §2.4 balls (`rk3588s-ballmap-rev1.1.json`, `0` missing/nonexistent balls, `0` signals on `ground`/`power` balls, `AN37`/`AN38` = `GND` per `FU-009`).
- **Footprint provenance:** `42` official KiCad 9 footprints + `5` custom Phase 4a footprints (`designs/phase4a-carrier/kicad/footprint-provenance.json`).
- **Routed copper primitives:** `uV=1112` laser microvias, `coreV=2005` buried core vias, `thruV=73` plated through-vias, `segs=6915` copper segments, `zones=17` poured zones.
- **Continuous GND reference planes:** `In1.Cu` (`L2`) = `13806.27 mm²`, `In6.Cu` (`L7`) = `13969.31 mm²` with verified `(filled_polygon ...)` copper pours.

## 3. KiCad 9 ERC, DRC, & 2D FD Mesh Kirchhoff DC IR Verification

- **ERC (`erc-report.json`):** `0` errors, `0` warnings (`power_pin_not_driven=error`, unmodified KiCad 9 default 12×12 pin matrix, empty exclusions).
- **DRC (`drc-report.json`):** `0` errors, `0` warnings, `0` unconnected items, `0` schematic parity issues (`track_dangling=warning`, empty exclusions).
- **Live CPL Parity (`fab-export-manifest.json`):** `213` placements, `0.0 mm` maximum position error vs. `placement-plan.json` (`<= 0.01 mm` gate).
- **4-Path Connected-Conductor 2D FD Mesh Kirchhoff `G*V=I` DC IR & Kelvin Sense (`pcb-dc-ir-report.json`, `schema_version=0.3.0`, `method=connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I`, `all_pass=true`, `mesh_validation.all_pass=true`, budget `<= 3.0%`):**
  - `RS1` (`VSYS_NVDC`, `3.80 V`, `3.0 A`): `R_pcb = 7.663 mΩ` (`leg_pre = 3.096 mΩ`, `leg_post = 3.9 mΩ`, `R_gnd = 0.667 mΩ`), total drop `28.99 mV` (`0.763%`); Kelvin `RS1→U27` `F.Cu` delta `0.374 mm`
  - `RS2` (`VCC_3V3_BB`, `3.30 V`, `1.2 A`): `R_pcb = 4.501 mΩ` (`leg_pre = 1.537 mΩ`, `leg_post = 2.621 mΩ`, `R_gnd = 0.343 mΩ`), total drop `7.8 mV` (`0.236%`); Kelvin `RS2→U28` `F.Cu` delta `0.55 mm`
  - `RS3` (`VDD_CPU_BIG_0V85`, `0.85 V`, `3.0 A`): `R_pcb = 3.947 mΩ` (`<= 4.5 mΩ`, `0.5×` refined `3.887 mΩ`, `1.544%` delta, `leg_pre = 1.994 mΩ`, `leg_post = 1.56 mΩ`, `R_gnd = 0.393 mΩ`), total drop `17.84 mV` (`2.099%`); Kelvin `RS3→U30` `F.Cu` delta `1.1 mm`
  - `RS4` (`VDD_LOGIC_0V75`, `0.75 V`, `3.0 A`): `R_pcb = 3.845 mΩ` (`<= 4.5 mΩ`, `0.5×` refined `3.72 mΩ`, `3.36%` delta, `leg_pre = 1.329 mΩ`, `leg_post = 2.222 mΩ`, `R_gnd = 0.294 mΩ`), total drop `17.54 mV` (`2.338%`); Kelvin `RS4→U31` `F.Cu` delta `0.4 mm`

## 4. Finalized Verifier Locks & Manufacturing Bundle Manifest

- **KiCad Fab Artifacts (`28` real artifacts):** `15` Gerbers (`RS-274X`), `1` Gerber jobfile (`Gerber-Job`), `5` Excellon drills (`Excellon`), `5` drill maps (`RS-274X`), `1` IPC-2581C XML (`IPC-2581C`), `1` live CPL CSV (`CSV`).
- **Bound `fab-bundle-manifest.json` (`30` artifact entries, `80` BOM rows / `213` placements, `213` real CPL rows):**
  - Includes all `28` real KiCad artifacts (`status="generated"`, canonical SHA-256 digests), `1` generated BOM (`bom-manifest-rows.json`, SHA-256 matching `section_sha256["bom"]`), and `1` explicit `odbpp` entry (`status="unavailable"`, `sha256=""` — KiCad 9 CLI does not natively export ODB++).
  - Contains **zero** `"manifest_stub"` and **zero** `"stub_awaiting_kicad_pcb"` entries.
- **`dfm-compliance-mcp` Finalized Release (`dfm-release.json`):**
  - `0` L1 errors, `28` honest L2 `SINGLE_SOURCE_CRITICAL` warnings, `esd_ports_checked=9`, `exposed_datums_checked=9`, `min_microvia_annular_ring_mm=0.05`.
  - Lockfile `0.2.0` (`2026-12-21`): `source_sha256 = 22e8ab46287171a69dba8477fe9138febf99a874862a27e2226c6694bed6b421`, `assets_sha256 = 58c80c345c13831901752b6db8c60f579de93125a3f6ae7965f01adccadd22e2`.
- **`phone-orch` Finalized Release (`phone-orch-release.json`):**
  - `6/6` native verifiers (`dfm-compliance-mcp`, `ee-verify-mcp`, `fw-hil-mcp`, `rf-mcp`, `sec-arch-mcp`, `thermal-mec-mcp`), `0` L1 errors, `32` honest L2 warnings (`28` `SINGLE_SOURCE_CRITICAL`, `3` `BLOB_POLICY_VIOLATION` disclosures, `1` `OVERFLOW` notice `$451.35` vs. `$442.38` target within `$520.00` cap).
  - System budget proof: `mass_total_g = 264.0 g` (`<= 320.0 g`), `z_nominal_sum_mm = 20.6 mm`, `z_worst_case_max_mm = 21.76 mm` (`<= 24.0 mm`).
  - Lockfile `0.2.0` (`2026-12-21`): `source_sha256 = d3913aa0bcd7091f76479700bd825eea0001828265a6202fa4b3aaa585aa4e50`, `assets_sha256 = c092f2099a2b87bbf78ab415bc59aedc9a46c56310d0bea1b617074194dabb02`.

## 5. Rev A.2 R3 & R4 Closure Summary (`R2-1`–`R2-7`, `R3-1`–`R3-4`)

- **`R2-1` (`r3A`, `f4f2fb5`):** Replaced synthetic `U1` pin placeholders with exact `1,253/1,253` Rev 1.1 `RK3588S` §2.4 manufacturer ball coordinates (`rk3588s-ballmap-rev1.1.json`), `0` missing/nonexistent balls, `0` signals on `ground`/`power` balls, `AN37`/`AN38` = `GND` (`FU-009`), and signal laser VIPPO microvias verified.
- **`R2-2` (`r3A`, `f4f2fb5`):** Added `U42` (`SN74LVC1G08DBVR`) gating `EC_LSCO_32K` + `WIFI_UART_OE` → `WIFI_LPO_32K` → `U25.30` (zero always-on ties on `U25` when `SW2` is KILLED); downsized `C7` to `2.2 µF` (`C23630`), giving `C_VIO = 2.50 µF` nominal (`0.645 ms <= 1.02 ms` `60 Ω` discharge).
- **`R2-3` (`r3A`, `f4f2fb5`):** Added `R50` (`45.3 kΩ`) / `R51` (`10.0 kΩ`) setting `U9` `VOUT = 3.318 V`, wired all `13/13` mandatory `U6` (`BQ25890RTWR`) power/control terminals with `L4` (`1.0 µH`), `C71` (`47 nF`), and `C72` (`10 µF 25 V`), and enforced strict no-silent-NC checks across all mandatory IC pads.
- **`R2-4` (`r3A`, `f4f2fb5`):** Replaced parallel-sum IR heuristic with connected-conductor Kirchhoff `G*V=I` nodal solver plus verified symmetric `F.Cu` `0.15 mm` Kelvin sense pairs on `RS1`–`RS4`.
- **`R2-5` (`r3A`, `f4f2fb5`):** Expanded `mechanical-contract.json` & `.sculta-meta.json` v1.0 sidecars to `67/67` `Keepout3D` boxes containing `100%` of real embedded `.kicad_pcb` `F.CrtYd` footprints (incl. `J9`–`J11` `y_max = 57.50 mm`, `rf_keepout` at `y ∈ [58.0, 66.0] mm`).
- **`R2-6` (`r3A`, `f4f2fb5`):** Enforced `100%` shielded inner-layer (`In3.Cu`/`In4.Cu`) routing of `AP_GNSS_UART_RX` with negative self-tests rejecting `In1.Cu` and `B.Cu` segments.
- **`R2-7` (`r3A` `f4f2fb5` + `r3B` `deeda2d`):** Populated physical TVS arrays `D3`–`D4` (`TPD4E05U06DQAR`) + tactile side buttons `SW6`/`SW7` + `R52`/`R53`, deriving all `9/9` `esd_ports` from `.kicad_pcb` `D1`–`D4` copper connectivity.
- **`R3-1` (`r4A`, `69dc185`):** Synchronized `netlist-spec.json` (`net_count == len(nets) == 277`, `nc_pin_count == 54`) with live KiCad 9 schematic/PCB netlist truth and enforced exact Stage-A parity.
- **`R3-2` (`r4A`, `69dc185`):** Hardened mandatory IC pad/power/control guards across `check_phase4a_kicad.py` and `check_phase4a_stage_a.py` with negative mutation self-tests.
- **`R3-3` (`r4A`, `69dc185`):** Upgraded DC IR verification to a true 2D polygon finite-difference resistor-mesh Kirchhoff `G*V=I` solver (`pcb-dc-ir-report.json` `schema_version=0.3.0`, `0.0%` analytical uniform-rectangle error, `0.5×` mesh-refinement convergence on `RS3` `3.947 → 3.887 mΩ` and `RS4` `3.845 → 3.72 mΩ`, both `<= 4.5 mΩ`).
- **`R3-4` (`r4B`):** Replaced 2D proximity checks in `scripts/extract_phase4a_release_inputs.py` with a true layer-aware connected-copper BFS graph retaining pad/segment/via-span/zone `filled_polygon` layers per net, proving continuous connected copper from every exposed port pad (`J1`, `J2`, `SW1`–`SW7`) to both pass-through pads `(p_in, p_out)` of `D1`–`D4` and from every TVS GND return pad to continuous `In1.Cu`/`In6.Cu` `GND` `filled_polygon`s; hardened `scripts/check_phase4a_release.py --self-test` with all 3 `BTN_POWER_N` layer/continuity mutations (removing `D4.2`/`D4.9` microvias, removing `SW6.1` microvia, and severing an interior `In3.Cu` segment while keeping endpoint microvias intact) and re-bound finalized Rev A.2 release artifacts.

## 6. Layer 4 Blind-EE Sign-Off Gate

Before ordering physical PCBs/PCBA or signing off bring-up hardware, all **9** mandatory engineering sign-off items documented in [ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) remain **OPEN** under the two-phase gate split:

- **Phase 4 Exit / Gate 1 Pre-Fab (`#1–#5, #9` — blocks copper fabrication PO):** Full `1,253`-ball `RK3588S` BSDL/alternate-mux verification (keeping `AN37`/`AN38` = `VSS` and `RK3588S2` permanently blocked per `FU-009`), full PMIC/SoC support passives & per-rail decoupling completion, solid copper plane/shield-can grounding sign-off, Kelvin 4-wire & `U30` `100 ns` I²C hold-time compliance, high-speed impedance/skew sign-off, and live distributor PO stock/pricing refresh (`#9`).
- **Phase 5 Physical Bench Qualification (`#6–#8` — blocks assembled carrier bring-up sign-off):** `U29` low-battery burst transient qualification down to `3.40 V`, `U36./MR`/`U29.PG` `56 ms` residual-`VBAT` corner & `SW1`–`SW5` leakage sign-off, and `EG25-G` `1,200 mA` LTE burst & `U9` loop stability qualification via `RS2`.
