# OpenPhone v1 — Gate 1 Executive Design & Program Brief

- **Review Gate:** Phase 4 Exit / Gate 1 Pre-PO Sign-Off (`ADR 0008 §3` items `#1–#5, #9`)
- **Release Baseline:** `openphone-v1-phase4a-carrier` Rev A.2 (`bom.lock.json` `sha256:627fca29c601ab53947e463de59b223834323b5c0f43643a4125f2363b4d71d1`; `bom.yaml` `sha256:c7bf4af1aeda10d582988a321ff9baab4f39186f401bad0ad8a51d9cb009f574`)
- **Procurement Status:** **Zero Phase 5 PCB/PCBA, silicon, or bench-equipment POs have been placed.**
- **Automated Gate Status:** KiCad 9.0.9 ERC `0/0`, DRC `0/0` (`0` unconnected, `0` parity), `phone-orch` `6/6` native verifiers (`0` L1 errors, `32` honest L2 warnings), 2D-FD-Mesh Kirchhoff DC-IR `4/4` PASS.

---

## 1. Executive Decision Summary

OpenPhone v1 has completed digital design and automated verification for its **Phase 4a bench bring-up carrier** (`150 × 100 × 1.60 mm`, `8L 1+N+1` laser-VIPPO HDI, `80` BOM lines / `213` placements) alongside the parametric **Phase 6 EVT1 pocket enclosure** (`73.0 × 152.0 × 9.05 mm` nominal / `<= 9.80 mm` worst-case, `208.0 g` budgeted / `<= 215.0 g` max).

Gate 1 approves transition from digital verification into **Phase 5 bench fabrication and physical silicon qualification (`ADR 0008 #6–#8`)**. Copper release remains strictly contingent on human blind-EE closure of Gate 1 items `#1–#5` and live distributor verification (`#9`).

### Industrial Design Concept Renders (EVT1 Target Envelope)

![Studio Hero Front Three-Quarter](renders/studio-hero-front-threequarter.png)
![Studio Rear Modular Open](renders/studio-rear-modular-open.png)

*CAD-grounded industrial design concept renders (`73.0 × 152.0 × 9.05 mm` EVT1 target envelope — not photographs of manufactured hardware).*

---

## 2. Scope Separation: Phase 4a Bench Carrier vs. Phase 6 Pocket EVT1

Leadership review must keep the **two distinct physical boards** separate in cost, stackup, and schedule expectations:

| Attribute | Phase 4a Bench Bring-Up Carrier (Gate 1 — Now) | Phase 6 Pocket EVT1 Mainboard (Gate 2 — Next) |
| :--- | :--- | :--- |
| **Board / Enclosure Dimensions** | `150 × 100 × 1.60 mm` open bench carrier (`20.6 mm` nominal Z incl. standoffs/heatsink) | `73.0 × 152.0 × 9.05 mm` nominal (`9.70 mm` worst-case `<= 9.80 mm`) |
| **PCB Stackup & Fab Profile** | `8L 1+N+1` laser-VIPPO HDI (`0.075/0.075 mm`, `ADR 0008`) | `10L 2+N+2` HDI (`0.80 mm` nominal PCB, `examples/phone-v1.budget.json`) |
| **Mass Budget** | `264.0 g` budgeted (`<= 320.0 g` bench max) | `208.0 g` budgeted (`<= 215.0 g` pocket max) |
| **BOM Structure & Pricing Tier** | `80` lines / `213` placements; `$442.38/bd` amortized `@qty=5` (cap `$520.00`) | Target `$295.00/unit` (`<= $360.00` cap) at `qty=100` incl. PCBA |
| **Root of Trust Staging** | Staged `MIKROE-6559` Click module (`U2`, `O0`) on socket headers | Bare `TROPIC01 QFN-32` / OpenTitan Earl Grey IC (`FU-007`) |
| **Primary Verification Purpose** | Bare-IC `RK3588S` + `RK806S-5` + LPDDR4X bring-up, kill-switch leakage (`<= 50 µA`), LTE burst & PMIC bench qual (`#6–#8`) | Compact pocket integration, display/cameras/acoustics, CNC midframe RF tuning, IP54 sealing, SAR/regulatory prep |

### Parametric MCAD Proof (`cad/phone-v1-enclosure.sculta`, `WT=ok NM=0`)

![Parametric Enclosure Quad View](renders/enclosure-quad-cad.png)
![Parametric Enclosure Exploded 15-Part Stackup](renders/enclosure-exploded-cad.png)

### Phase 4a 8L HDI Carrier PCB Visual

![Phase 4a 8L HDI Carrier PCB 3D Render](../ee-pack/pcb/pcb-3d-iso.png)
*Phase 4a Rev A.2 8-layer 1+N+1 HDI bring-up carrier (`150 × 100 × 1.60 mm`, `213` placements).*

- **Rev A.2 Board Proof:** `1,253/1,253` manufacturer `RK3588S` Rev 1.1 §2.4 balls (`0` nonexistent, `AN37`/`AN38` = `GND`), `1,112` laser microvias (`0.10/0.20 mm`, `0.65` aspect ratio), `2,005` buried core vias (`0.20/0.40 mm`), `73` through vias, `6,915` copper segments, `67/67` `.sculta-meta.json` v1.0 `Keepout3D` boxes, and `9/9` layer-aware connected-copper BFS ESD TVS ports (`D1`–`D4`).

---

## 3. Electrical Integrity & Automated Verification Proof

![4-Path 2D-FD-Mesh Kirchhoff DC-IR and Rail Drop](charts/power-ir-budget.svg)

| Shunt (INA) | Rail | Nominal / Peak | `R_pre` (mΩ) | `R_post` (mΩ) | `R_gnd` (mΩ) | `R_pcb` Total | Total Drop | Gate |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `RS1` (`U27`) | `VSYS_NVDC` | `3.80 V` / `3.0 A` | `3.096` | `3.900` | `0.667` | **`7.663 mΩ`** | `28.99 mV` (`0.763%`) | 3.0% drop · **PASS** |
| `RS2` (`U28`) | `VCC_3V3_BB` | `3.30 V` / `1.2 A` | `1.537` | `2.621` | `0.343` | **`4.501 mΩ`** | `7.80 mV` (`0.236%`) | 3.0% drop · **PASS** |
| `RS3` (`U30`) | `VDD_CPU_BIG_0V85` | `0.85 V` / `3.0 A` | `1.994` | `1.560` | `0.393` | **`3.947 mΩ`** | `17.84 mV` (`2.099%`) | <= 4.5 mΩ · **PASS** |
| `RS4` (`U31`) | `VDD_LOGIC_0V75` | `0.75 V` / `3.0 A` | `1.329` | `2.222` | `0.294` | **`3.845 mΩ`** | `17.54 mV` (`2.338%`) | <= 4.5 mΩ · **PASS** |

- **KiCad 9.0.9 Release Verification:** ERC `0` errors / `0` warnings; DRC `0` errors / `0` warnings / `0` unconnected / `0` parity; live CPL `213` placements with `0.0 mm` max position error vs. `placement-plan.json`.
- **`phone-orch` & `dfm-compliance-mcp`:** `6/6` native verifiers PASS (`0` L1 errors, `32` honest L2 warnings: `28` `SINGLE_SOURCE_CRITICAL`, `3` `BLOB_POLICY_VIOLATION` disclosures, `1` `OVERFLOW` notice `$451.35` vs. `$442.38` within `$520.00` cap).
- **Remote Solver Proofs:** Integrated from `ee-pack/remote-solver-proofs.json` (`2026-12-22T04:20:56Z`): **3/3 carrier-fixture backends PASS** (`ElmerSolver, dtc+qemu+renode, ngspice`); `openEMS` liveness on reference sample (expected exit `3`, not a carrier RF proof), image `sha256:48c2c21ff336…`.

---

## 4. Security Architecture, Openness Policy & Complete 4-Blob Disclosure

OpenPhone v1 enforces hard openness ceilings via `sec-arch-mcp`: `O0` for discrete Root of Trust, `<= O1` for Application Processor (`RK3588S`) and Embedded Controller (`STM32U575` running Zephyr), and `<= O2` strictly for isolated peripherals behind hardware boundaries and physical kill switches (`O3`/`O4` blocked).

### Disclosed Binary Blobs (4 Disclosed: 3 L2 Exceptions + 1 Allowed-by-Tier)

*Disclosure backing note: `phone-orch-release.json` persists 3 `BLOB_POLICY_VIOLATION` L2 exceptions (`mali_csffw.bin`, `eg25g_mdm9207_modem_fw`, `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin`); the 4th blob (`brcmfmac43455-sdio.bin`) is emitted by `sec-arch-mcp` as an `O2` isolated-radio `allowed_by_tier` disclosure.*

| Binary Blob | Severity | Role & Stage | Isolation & Redistributability | ADR Basis |
| :--- | :---: | :--- | :--- | :---: |
| `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` | **`B1`** | AP (`U1`) · `boot_init_once` | Static DDR TPL init run once in SPL before open TF-A/U-Boot; `dma_capable=false`, zero runtime OS presence, redistributable (`rkbin`) | `ADR 0007` |
| `mali_csffw.bin` | **`B2`** | AP GPU (`U1`) · `runtime_isolated_coprocessor` | Signed Mali-G610 CSF MCU firmware behind GPU MMU under mainline `panthor`; `dma_capable=false`, redistributable (`linux-firmware`) | `ADR 0007` |
| `eg25g_mdm9207_modem_fw` | **`B2`** | Cellular (`U4`) · isolated module | Factory-flashed Quectel `EG25-G` baseband isolated over USB 2.0 behind `SW1`; zero AP DMA (`dma_capable=false`) | `ADR 0006` |
| `brcmfmac43455-sdio.bin` | **`B2`** | Wi-Fi/BT (`U25`) · isolated coprocessor | CYW43455 WLAN/BT firmware isolated over zero-DMA SDIO 3.0 + HCI UART + `U42`-gated 32 kHz clock behind `SW2`; redistributable (`linux-firmware`) | `ADR 0008` |

- **Five Physical Hardware Kill Switches (`SW1`–`SW5`):** Independently sever power and bus sneak paths for `cellular`, `wifi_bt`, `microphone`, `camera`, and `gnss` (`<= 50 µA` off-state leakage target, zero shared-bus clamping hangs, Rev A.2 `U42` 32 kHz clock gate and `C7 = 2.2 µF` fast discharge).
- **Silicon Continuity Plan:** Primary AP is `RK3588S` (`RK3588S2` permanently blocked per `FU-009`). **NXP `i.MX95`** remains the #1 open-BSP/LTS strategic watchlist alternate; **NXP `i.MX8M Plus`** remains the minimal-blob fallback.

---

## 5. BOM Economics, Supply Risk & Phase 5 Budget Ask

![Rev A.2 Amortized BOM Cost Ladder](charts/bom-cost-ladder.svg)

### Partial `@qty=100` Pricing Disclosure & `STOCK_CLIFF` SKUs

The Rev A.2 `@qty=100` total (`$188.37/bd` amortized / `$19,485.42` cash outlay) is **`partial`** (`77/80` lines) because the three `STOCK_CLIFF` lines below have fewer than 50 pieces in the locked distributor snapshot and therefore carry unpriced `@qty=100` tiers:

| Line | MPN | Role | Distributor SKU | Snapshot Stock | `@qty=5` Amortized | `@qty=100` Status |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `U21,U22` | `H9HCNNNCPMMLXR-NEE` | 8 GB LPDDR4X (2x 4 GB) | `lcsc` `C19192462` | `47` pcs | `$160.10/bd` | Unpriced `@qty=100` |
| `U1` | `RK3588S` | RK3588S Application SoC | `lcsc` `C7422743` | `36` pcs | `$54.71/bd` | Unpriced `@qty=100` |
| `U2` | `MIKROE-6559` | MIKROE-6559 Open RoT Click | `digikey` `1471-MIKROE-6559-ND` | `49` pcs | `$19.00/bd` | Unpriced `@qty=100` |

- **Live Supply Refresh Status (`ADR 0008 §3 #9`):** Integrated from `ee-pack/live-supply-refresh.json` (`2026-12-22T04:19:13Z`, `READY_WITH_LCSC_CART_CHECK`): 11/15 live in stock on DigiKey v4; 4/15 China/LCSC-only (verify at PO checkout). Mouser API rejected API key during live refresh; DigiKey v4 live data and bom.lock.json LCSC snapshots cover all 15 SKUs.

### Phase 5 PO & Bench Equipment Budget Ask (Zero POs Placed)

#### A. Locked BOM Component Costs (Derived Directly from `bom.lock.json` & `parts/`)

| Scenario (5-Board Phase 5 Build) | Total Outlay | Per-Board Equivalent | Basis & Caveat |
| :--- | :---: | :---: | :--- |
| **Amortized Component BOM (`@qty=5`)** | `$2,211.89` | **`$442.38/bd`** | Exact `bom.lock.json` sum across `80` lines / `213` placements (`$442.37725/bd`) |
| **MOQ-1 `BULK`/`TRAY` Cash Outlay (`@qty=5`)** | **`$2,548.98`** | `$509.80/bd` | Uses DigiKey qty-1 pricing on `U3` (`STM32U575`) & `U4` (`EG25-G`); `$2,539.98` with deduped JLCPCB extended feeder fees (`54` unique SKUs). Requires `ADR 0008 #9` single-unit checkout confirmation. |
| **Pack-Min Cash Outlay (`@qty=5`, worst-case)** | `$12,050.68` | `$2,410.14/bd` | Exact `bom.lock.json` full-pack outlay (`$12,050.68390`), driven by 100-pc `EG25-G` tray (`$8,906.30`) and 160-pc `STM32U575` bulk (`$1,223.80`). |

#### B. Estimated Quote Ranges — Verify via Vendor RFQ Before PO (Non-Binding Planning Estimates)

| Category | Estimated Range (USD) | Verification Prerequisite |
| :--- | :---: | :--- |
| `8L 1+N+1` laser-VIPPO HDI bare PCB fab + SMT/BGA PCBA (5–10 boards), stencils, X-ray | `$1,800 – $3,600` | Verify via JLCPCB / PCBWay / Eurocircuits RFQ |
| Bring-up fixtures, SMA RF cables/attenuators, bench Li-Po packs, heatsinks, harnesses | `$400 – $850` | Verify BOM accessories before order |
| Bench lab equipment delta (dual-ch PSU, 4-ch `>= 200 MHz` scope + current probe, USB-PD analyzer, SWD/JTAG, thermal cam, LibreVNA) | `$1,500 – $4,500` | Net against existing lab inventory before PO |

---

## 6. Program Roadmap, Layer 4 Checklist & Gate 1 Sign-Off

![Program Phase and Gate Timeline](charts/program-phase-gate-timeline.svg)

### Layer 4 Blind-EE Gate Split (`ADR 0008 §3`, 9 Items Total)

- **Gate 1 Pre-Fab Blocking Items (`#1–#5, #9` — OPEN, blocks copper/PCBA PO):**
  1. `#1` Full `1,253`-ball `RK3588S` BSDL/alternate-mux audit (`AN37`/`AN38` = `GND`, `RK3588S2` permanently blocked).
  2. `#2` Remaining PMIC `BUCK1`–`BUCK10` inductors, per-ball SoC decoupling matrix, and `50 Ω` RF matching pads (`J9`–`J11`).
  3. `#3` Solid `L2`/`L7` GND return planes, `<= 2.0 mm` EMI shield-can stitching fences, and `rf_keepout` clearance.
  4. `#4` Symmetric `F.Cu` Kelvin 4-wire sense verification (`RS1`–`RS4`) and Zephyr `>= 100 ns` I²C hold-time compliance on `U30` (`0x4a`).
  5. `#5` High-speed controlled impedance and skew sign-off (dual-ch LPDDR4X, MIPI CSI/DSI, USB 3.2, `BB_USB2`, `50 Ω` CPWG RF launches).
  6. `#9` Live distributor PO stock & pricing refresh for `U1`, `U2`, `U21`/`U22` and MOQ-1 confirmation on `U3`/`U4`.
- **Phase 5 Physical Bench Qualification Items (`#6–#8` — blocks bring-up sign-off after PCBA arrival):**
  - `#6` `U29` low-battery `550 mA` burst transient down to `3.40 V`; `#7` `U36./MR`/`U29.PG` `56 ms` residual-`VBAT` corner & `<= 50 µA` kill-switch leakage across `SW1`–`SW5`; `#8` `EG25-G` `1,200 mA` LTE burst via `RS2` & `U9` soft-start/loop stability.

### Formal Gate 1 Sign-Off Record

| Role / Reviewer | Name | Decision | Conditions / Notes | Date | Signature |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Blind Electrical Engineer (Pre-Fab `#1–#5`) | | `[ ] GO  [ ] HOLD  [ ] NO-GO` | | | |
| Supply & Procurement Reviewer (`#9`) | | `[ ] GO  [ ] HOLD  [ ] NO-GO` | | | |
| Security & Firmware Reviewer | | `[ ] GO  [ ] HOLD  [ ] NO-GO` | | | |
| Program / Executive Sponsor (Budget & PO Release) | | `[ ] GO  [ ] HOLD  [ ] NO-GO` | | | |
