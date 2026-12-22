# Phase 4a Bring-Up Carrier Bundle (`openphone-v1-phase4a-carrier`)

**Current Release:** Rev A.2 (`8L 1+N+1` HDI, `150 × 100 × 1.60 mm`, `VIPPO`, [ADR 0008](../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)) in `rev-a-release/`, `kicad/`, and Gate 1 Review Pack in `gate1-review-pack/` (preserved Slice `4a-1` `6L` baseline archive remains intact at the directory root).
**Plan:** [docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md](../../docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md)
**Product Baseline:** [PRODUCT.md](../../PRODUCT.md) · [ADR 0006](../../docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](../../docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) · [ADR 0008](../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)

This directory holds the preserved Slice `4a-1` baseline archive, Rev A.2 `8L 1+N+1` HDI KiCad 9 release (`rev-a-release/`, `kicad/`), and the Phase 4 Exit / Gate 1 Review Package (`gate1-review-pack/GATE1-INDEX.md`).

## Contents

- `phone-budget.json` — Preserved Slice `4a-1` baseline archive (`160 × 110 × 24 mm` bench envelope, `standard_4l_6l` FR-4 `1.6 mm`, `0.10/0.10 mm` trace/space, through-hole, `vippo_allowed: false`, `320 g` max mass / `250 g` budgeted, `$260/$380` qty-5 core BOM target, `4,500 mAh` Li-Po, `require_production_debug_lock: false` for bench bring-up; Phase `6` EVT1 keeps `true`). Superseded for fabrication by `rev-a-release/phone-budget.json` (`8L 1+N+1` HDI, `$520.00/bd` cap).
- `mechanical-contract.json` — `150 × 100 mm` PCB outline, 4× plated M3 mounting holes (`3.2/6.0 mm`), 14 external datums (USB-C, power/vol, 5× kill switches, SIM, speaker/mic headers, 3× SMA edge slits), 11 `Keepout3D` boxes (exact 3-field `sculta-meta` v1.0 shape enclosing verified IC/module courtyards, incl. `U2` `45 × 28 × 14 mm`, `U4` `36 × 58 × 10.5 mm`, `U18` `4 × 4 × 2 mm`, and `U20` `8 × 8 × 2 mm`), 3 external SMA RF keepouts, 2 removable EMI shield frames (`shield_pmic_power` `3.5 mm` fully enclosing `U5`/`U6`/`U9`/`U11`/`U18`/`U20`; `shield_baseband_zone` `11.0 mm` enclosing `U4`), 3 FPC routes (`fpc_csi0` → `camera.csi_hdr.J4`; off-board bench FPC endpoints `display.conn.J3` and `battery.pack.BT1` deferred to Slice `4a-2` connector BOM), and 5-step toolless/Torx assembly sequence (`pull_tab_no_glue` battery).
- `electrical-intent.json` — 26 instances (`U1`–`U20`, `D1`–`D2`, bench headers `J4`–`J7`, preserving original `8650fe5` `D1`/`D2` UUIDs), 13 power rails (matching pass-switch input/output voltages across all 5 `TPS22918DBVR` load switches + pre-regulated `VDD_CAM_2V8_PRE`/`VDD_CAM_1V2_PRE`), acyclic 12-edge sequencing DAG, full battery/PD protection, 5 high-speed buses, 3 RF chains (`rf_wifi_dual` → `J5`, `rf_gnss_rx` → `J7`), zero baseband/USB-C DMA, 5 anti-back-powering kill switches (`kill_sw_cell` gates `U9` `EN` + `U10` `TS3USB221ARSER`; `kill_sw_mic` gates `U14` + dual `TS5A3159ADBVR` switches `U12` [`TRRS_MIC_IN` → `LIN1`] and `U19` [`MICBIAS` → `TRRS_MIC_BIAS`] driven at `3.3 V >= 2.4 V VIH`; `kill_sw_cam` covers exact `CSI0_*` nets), `buried_shielded` RoT boot SPI (dual break-before-make translators `U11` EC `SPI1` / `U20` AP `SPI0_M2` gated by `STM32 PB1`/`PB2`), `debug_fuse_locked: false` (bench bring-up), isolated AP reset gate `U18` (`SN74LVC1G08DBVR`), and 29 dedicated per-controller pinmux/I²C/SPI/GPIO assignments.
- `parts/` — 15 sanitized, deterministically exported `PartRecord` snapshots: 3 dated DigiKey v4 copies from `examples/phase0-sourcing/` + 12 read-only dated offline JLCPCB/LCSC SQLite mirror rows (`scripts/export_phase4a_parts.py`, zero `uuid4()` IDs, `offline_mirror_stale=true` flagged honestly).
- `truths/` — 14 datasheet-verified `ComponentTruth` records, each carrying its matching `part_record_sha256` and verified against `datasheet-manifest.json` (`cross_checked_via: ["datasheet_pdf"]` with real page/table references; `MIKROE-6559` anchors directly to `Secure Tropic Click Schematic v101` with `ODD_TR01 Rev A.11` as companion).
- `datasheet-manifest.json` — Independently maintained SHA-256 manifest pinning all 14 official primary PDFs plus `MIKROE-6559`'s companion `ODD_TR01 Rev A.11` PDF.
- `plates/` — Slice `4a-3` `sculta-2d` technical plates (`system-architecture`, `power-tree`, `kill-switch-isolation` `.sp`/`.svg`/`.svg.sculta-meta.json` v1.0; `0` errors, `0` warnings, `0` crossings) grounded in `bom.yaml` and `SLICE-4A-2-REPORT.md` (parallel kill-switch fan-out, `U29.PG` → `U36./MR` restart interlock, `U38` dual Schmitt, `U17` + `U32` `3.3 V`-only GNSS, `4× INA232` `0x48–0x4b`).

*Deferred to Slice `4a-2` schematic capture:* Bench current-sense shunts and test points are intentionally deferred until netlist/schematic capture (no phantom shunt instances appear in `electrical-intent.json`). Full 1,253-ball `RK3588S` BSDL/pinmux export and bare `TROPIC01` transition stay tracked for Slice `4a-2` / `FU-007`.

## Power Rails & Sequencing DAG

| Rail | Source | Nominal (`tol`) | Rated / Derated (85%) | Steady / Burst | Notes |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `VSYS_NVDC` | `U6` (`BQ25890RTWR`) | `3.90 V` (`±15.5%`) | `6,000 / 5,100 mA` | `1,450 / 4,800 mA` | `5 A` conv max, `6 A` cont / `9 A <= 1 s` BATFET (`19 mΩ` max `-40..+125 °C`); unloaded adapter `3.50–4.42 V`, loaded bench `SYS_MIN=3.7 V` (`REG03[3:1]=111`, USB-PD `>=15 W`); `§9.2.6.3` `30 mV` low-I supplement → `IBAT×RON` full conduction; `3.55 V` Kelvin `VBAT_SENSE` LTE TX cutoff (`VSYS >= 3.387 V`) |
| `1V8_AON` | `U5` (`RK806S-5` `BUCK8`, pin `6`) | `1.80 V` (`±3%`) | `1,500 / 1,275 mA` | `170 / 400 mA` | `Table 4-3` `BUCK8` (`3 A`, Slot `3`, `2.3 MHz` typ / `2.07–2.53 MHz` CCM); strictly separate from internal `VCCIO`/`PLDO6` (`PMIC_VCCIO_1V8`, `300 mA` `§3.3 p.24`, pin `20`); feeds `U1` (`VCCIO1_1V8`, `PMUIO1/2_1V8` I/O banks `20 / 60 mA`), `U3`, `U6`/`U8`, `U11`/`U20` A-side, `U14`/`U17`, `U18` |
| `VDD_LOGIC_0V75` | `U5` (`RK806S-5` `BUCK2`, pins `35`/`36`) | `0.75 V` (`±3%`) | `4,000 / 3,400 mA` | `1,200 / 2,600 mA` | `Table 4-3` `BUCK2` (`5 A`, Slot `2`, `2.3 MHz` typ); `RK3588S` (`U1`) logic domain (`0.675–0.825 V`, `i_typ=1,200 mA`) |
| `VDD_CPU_BIG_0V85` | `U5` (`RK806S-5` `BUCK1`, pins `50`/`51`) | `0.85 V` (`±3%`) | `5,000 / 4,250 mA` | `1,240 / 3,000 mA` | `Table 4-3` `BUCK1` (`6.5 A`, Slot `2`, `2.3 MHz` typ); `RK3588S` (`U1`) big-core cluster (`0.55–1.05 V`; `U1` core supplied `1,954 / 4,500 mW` + `1V8_AON` I/O `36 / 108 mW` = `1,990 / 4,608 mW >= 1,986 / 4,608 mW` demand) |
| `VDD_3V3_IO` | `U5` (`RK806S-5` `BUCK4`, pin `23`) | `3.30 V` (`±3%`) | `2,000 / 1,700 mA` | `200 / 680 mA` | `Table 4-3` `BUCK4` (`5 A`, Slot `5`, `2.3 MHz` typ); `U2`, `U7`, `U8` AVDD, `U10`–`U12`/`U19`/`U20`, `U13` input (3.3 V loads only) |
| `VCC_3V3_BB` | `U9` (`TPS62A06DRLR`) | `3.30 V` (`±5%`) | `6,000 / 5,100 mA` | `220 / 1,200 mA` | `2.2 MHz` buck (`137.5 °C/W` DRL, `0.22 µH` inductor per `Table 9-3 p.11` [`<=15 mΩ` DCR and `>=8 A` are engineering selections]; qualify `3×47 µF` + `470 µF` stability/HICCUP); `1,114 mA` LTE-FDD B7 is **`Typ.`** (Quectel `Table 25 p.48 / PDF p.49`), **`1,200 mA` is an assumed cap** pending Phase `4a` bench qualification; `67.5 mΩ` budget leaves `3.306 V` @ `3.55 V` `VBAT_SENSE` (`2G` `3.5 A` bench bursts require `>= 3.60 V` or adapter) |
| `VDD_CAM_2V8_PRE` | `U5` (`RK806S-5` `BUCK6`, pin `29`) | `2.80 V` (`±3%`) | `500 / 425 mA` | `81 / 354 mA` | `Table 4-3` `BUCK6` (`3 A`, Slot `7`, `2.3 MHz` typ, `FB6` ext divider `460 kΩ / 100 kΩ` on `0.5 V` ref) → `U15` (incl. pass-switch loss) |
| `VDD_CAM_1V2_PRE` | `U5` (`RK806S-5` `BUCK9`, pin `68`) | `1.20 V` (`±3%`) | `500 / 425 mA` | `61 / 309 mA` | `Table 4-3` `BUCK9` (`3 A`, Slot `4`, `2.3 MHz` typ, `FB9` ext divider `140 kΩ / 100 kΩ` on `0.5 V` ref) → `U16` (incl. pass-switch loss) |
| `VDD_WIFI_3V3` | `U13` (`TPS22918DBVR`) | `3.30 V` (`±3%`) | `1,500 / 1,275 mA` | `150 / 550 mA` | Pass switch from `VDD_3V3_IO` → Wi-Fi/BT header (`J5`) |
| `VDD_MIC_1V8` | `U14` (`TPS22918DBVR`) | `1.80 V` (`±3%`) | `300 / 255 mA` | `10 / 40 mA` | Pass switch from `1V8_AON` → mic header (`J6`) |
| `VDD_CAM_2V8` | `U15` (`TPS22918DBVR`) | `2.80 V` (`±3%`) | `500 / 425 mA` | `80 / 350 mA` | Pass switch from `VDD_CAM_2V8_PRE` → camera analog (`J4`) |
| `VDD_CAM_1V2` | `U16` (`TPS22918DBVR`) | `1.20 V` (`±3%`) | `500 / 425 mA` | `60 / 300 mA` | Pass switch from `VDD_CAM_1V2_PRE` → camera digital (`J4`) |
| `VDD_GNSS_1V8` | `U17` (`TPS22918DBVR`) | `1.80 V` (`±3%`) | `400 / 340 mA` | `35 / 120 mA` | Pass switch from `1V8_AON` → GNSS header (`J7`) |

Order (`RK806S-5` `Table 4-3`, `0.96–1.04 ms`/slot per `§3.3 p.19`; `RK3588S` `min_delay_ms = 0.9`): `VSYS_NVDC` → `VDD_LOGIC_0V75` (`2 ms`, Slot `2`) → `VDD_CPU_BIG_0V85` (`0 ms`, Slot `2`); `VDD_LOGIC_0V75` → `1V8_AON` (`1 ms`, Slot `3`) → `VDD_CAM_1V2_PRE` (`1 ms`, Slot `4`) → `VDD_3V3_IO` (`1 ms`, Slot `5`) → `VDD_CAM_2V8_PRE` (`2 ms`, Slot `7`); EC-gated branches: `1V8_AON` → `VCC_3V3_BB` (`12 ms`), `VDD_MIC_1V8` (`5 ms`), `VDD_GNSS_1V8` (`5 ms`); `VDD_3V3_IO` → `VDD_WIFI_3V3` (`5 ms`); `VDD_CAM_2V8_PRE` → `VDD_CAM_2V8` (`2 ms`); `VDD_CAM_1V2_PRE` → `VDD_CAM_1V2` (`2 ms`).

Simultaneous worst-case `VSYS_NVDC` balance (assuming `84%` steady / `82%` burst `RK806S-5` aggregate efficiencies, pending Phase `4a` characterization): modeled converter-efficiency floor is `U5` `8.826 / 0.82 = 10.763 W` (`P_loss = 1.937 W < 2.0 W` `RK806S-5` `§3.2` max) + `U9` `3.960 / 0.88 = 4.500 W` = `15.263 W` (`3.914 A` @ `3.90 V`; `4,507 mA` PWM / `4,378 mA` 100% @ `3.387 V`; steady `4.658 W`, `1,375 / 1,352 mA`). Reconciling against declared thermal losses (`U5` `620 / 1,940 mW`, `U9` `100 / 600 mW`), the conservative budget enforced by `check_phase4a_carrier.py` is `U5` `10.766 W` + `U9` `4.560 W` = **`15.326 W`** (`3.930 A` @ `3.90 V`). At `3.387 V` min loaded `VSYS` (`VIN(MIN)=3.363 V` per `SLUSET0A §8.3.2 Eq. 1`), **88% PWM** draws **`4,525 mA <= 4,800 mA`** (**`+275 mA`** electrical `VSYS_NVDC` headroom only — equivalent to `~1.46 A` short-pulse total modem current if `U9` alone consumes the remaining bus budget; modem burst current remains capped at the assumed `1.20 A / 3.96 W` OpenPhone LTE-only design cap (`Quectel V1.3 p.15` specifies `+75 °C` operating / `+80 °C` extended module temperature, not a silicon `Tj_max`; `thermal-mec-mcp` uses an assumed `85 °C` proxy pending Phase `4a` bench thermal verification)) and **100% duty** draws **`4,379 mA <= 4,800 mA`** (**`+421 mA`** electrical headroom). Steady (declared-loss-reconciled): `3.840 + 0.826 = 4.666 W` (`1.196 A` @ `3.90 V`; **`1,378 mA <= 1,450 mA`** in 88% PWM / **`1,354 mA`** in 100% duty @ `3.387 V`).

## Bus, Reset & Translation Map

| Bus / Signal | Controller → Peer | Voltage | Address / Mode | Notes |
| :--- | :--- | :---: | :---: | :--- |
| `ec_i2c1` | `U3` (`PB6`/`PB7`, `Table 27`) → `U6` (`BQ25890RTWR`) | `1.8 V` | `0x6a` (`AF4_I2C1`) | Linux mainline `bq25890_charger.c` (v4.3+); Zephyr `charger_bq2589x.c` registers `bq25896`/`sy6970` and needs a `bq25890` port |
| `ec_i2c3` | `U3` (`PC0`/`PC1`, `Table 27`) → `U7` (`FUSB302BMPX`) | `1.8 V` | `0x22` (`AF4_I2C3`) | USB-C PD TCPC |
| `ap_i2c3` | `U1` (`N41`/`R38`, `Table 2-1`) → `U8` (`ES8316`) | `1.8 V` | `0x11` (`I2C3_M0`) | `CE` pin 31 strapped high (`001000x`) |
| `ec_spi1` | `U3` (`PA5`/`PA7`/`PA6`/`PA4`) → `U11` (`TXU0304PWR` A-port) | `1.8 V` | `AF5_SPI1` | Fixed-dir 4-bit translator A→B (`SCK`/`MOSI`/`CSN`), B→A (`MISO`), `OE` ← `EC_PB1_ROT_EC_OE` (pin `27`, 10 kΩ pull-down) |
| `rot_spi_3v3` | `U11` (B-port) → `U2` (`MIKROE-6559` pins `4`/`6`/`5`/`3`) | `3.3 V` | `SPI_3V3` | `TROPIC01` 3.3 V SPI (EC path); GPO pin 15 unavailable in TR01-B2/C2 Start-up |
| `ap_spi0` | `U1` (`M37`/`M38`/`G39`/`M39`, `Table 2-1`) → `U20` (`TXU0304PWR` A-port) | `1.8 V` | `SPI0_M2` | Fixed-dir 4-bit translator (`VCCIO1_1V8`), `OE` ← `EC_PB2_ROT_AP_OE` (pin `28`, 10 kΩ pull-down); break-before-make handoff (10 µs guard) |
| `ap_rot_spi_3v3` | `U20` (B-port) → `U2` (`MIKROE-6559` pins `4`/`6`/`5`/`3`) | `3.3 V` | `SPI_3V3` | `TROPIC01` 3.3 V SPI (AP path, `link_ap_rot_spi`) |
| `ap_spi2` | `U1` (`Y39`/`W39`/`Y38`/`W40`, `Table 2-1`) → `U5` (`RK806S-5` `17`/`15`/`16`/`18`) | `1.8 V` | `SPI2_M2` | 3-wire POR default; write **`0xE8[2]=1`**, **`0xE9[5]=1`** (`MISO_PAD_OE`), + **2 trailing dummy bytes** |
| `EC_PB0_AP_RST_REL_H` | `U3` (`PB0`, 10 kΩ pull-down) → `U18` `B` (`SN74LVC1G08DBVR`); `U5` `RESETB` → `U18` `A`; `U18` `Y` → `U1` `NPOR` | `1.8 V` | `GPIO_PP` | Unidirectional AND gate isolates PMIC `RESETB` (avoids `§4.1.4` restart); fail-closed LOW at POR |
| `EC_PB1/PB2_ROT_*_OE` | `U3` (`PB1` pin `27`, `PB2` pin `28`, 10 kΩ pull-downs) → `U11.OE` / `U20.OE` | `1.8 V` | `GPIO_PP` | Break-before-make RoT SPI bus arbitration (Hi-Z default per `SCES935A` `§9.1 (p.20)`, `§9.3.1.1/§9.3.2 (p.21)`, `Table 6-1 (p.4)`) |

## RF Keepout Scope

The three `antenna_keepouts` (`rf_keepout_lte`, `rf_keepout_wifi`, `rf_keepout_gnss`) sit at `y ∈ [50.5, 58.5] mm`, aligned with the `+y = 50.0 mm` SMA launch datums (`x = −45, 0, +45 mm`). Because `rf-mcp` checks the full PCB outline bounding box as a conservative copper proxy, these boxes validate **external SMA antenna clearance only**. On-board 50 Ω CPWG launch copper cutouts and stitching fences require actual KiCad/Gerber geometry in Slice `4a-2` / `4a-4`.

## Honest Layer 2 Disclosures (Expected Warnings, Exit `0`)

Slice `4a-1` never hides binary blobs or fabricates second distributors:
- **`BLOB_POLICY_VIOLATION` (Warning, ADR 0007):** `RK3588S:rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` (`B1`, boot-once, non-DMA) and `RK3588S:mali_csffw.bin` (`B2`, redistributable GPU coprocessor, non-DMA).
- **`BLOB_POLICY_VIOLATION` (Warning, ADR 0006):** `EG25GGB-MINIPCIE:eg25g_mdm9207_modem_fw` (`B2`, isolated USB2 radio module, non-DMA, behind cellular kill switch).
- **`SINGLE_SOURCE_CRITICAL` (Warning ×15):** Each dated Phase `4a-1` snapshot currently carries a single stocked distributor (offline LCSC SQLite mirror or DigiKey v4). Slice `4a-2` ([`SLICE-4A-2-REPORT.md`](SLICE-4A-2-REPORT.md)) verified dual-source GNSS (`MAX-M10S-00B`, `3.3 V`-only w/ `U32`), selected redistributable Wi-Fi/BT (`LBEE5HY1MW-230`, `U29` `TPS63802DLAR` `3.70 V` buck-boost + `L2` + `EN` hold-off + cascaded `U36`/`U37` `TPS3808` supervisors + `U38` `SN74AUP2G14DCKR` dual Schmitt + `U13`/`U33`/`U34`/`U35` fail-safe isolation), upgraded `U16` to `TPS22975DSGR`, replaced telemetry with `4× INA232BIDDFR` (`1.8 V` I²C) + `2 mΩ` shunts, removed the unsafe `RK3588S2` drop-in alternate (`FU-009`), resolved `FU-012` pass-switch wiring for Slice `4a-4`, and locked the 44-line / 77-placement `5 / 100` BOM ladder in [`bom.lock.json`](bom.lock.json).

## Verification

```sh
make phase4a-check            # Slice 4a-1 contract/119-test gate + Slice 4a-2 BOM/FU-009 + offline plates (exit 0)
make phase4a-bom-check        # Slice 4a-2 pure-stdlib BOM lockfile & FU-009 RK3588S2 guard
make phase4a-plates           # Slice 4a-3 live sculta-2d XML/meta verification of all 3 plates
make phase4a-plates-self-test # Slice 4a-3 negative mutation checks + 20/20 live sculta-2d re-exports
make phase4a-smoke-remote     # opt-in live ngspice + ElmerSolver + dtc+QEMU+Renode via CG_SOLVER_HOST
```
