# Phase 4a Bring-Up Carrier Contract Bundle (`openphone-v1-phase4a-carrier`)

**Slice:** `4a-1` (6-layer standard FR-4 non-HDI bring-up devboard)  
**Plan:** [docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md](../../docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md)  
**Product Baseline:** [PRODUCT.md](../../PRODUCT.md) · [ADR 0006](../../docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](../../docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)

This directory holds the strictly validated `phone-contract` (`0.1.0`) JSON bundle for the **OpenPhone v1 Phase 4a 6L Bring-Up Carrier**, verified across all 6 native verifiers in `phone-orch` and opt-in live `knuth` physics/HIL solvers.

## Contents

- `phone-budget.json` — `160 × 110 × 24 mm` bench envelope, 6L `standard_4l_6l` FR-4 (`1.6 mm`, `0.10/0.10 mm` trace/space, through-hole, `vippo_allowed: false`), `320 g` max mass (`250 g` budgeted), `$260/$380` qty-5 core BOM target, `4,500 mAh` Li-Po (`2.5 A` max charge), and ADR 0006/0007 security policy.
- `mechanical-contract.json` — `150 × 100 mm` PCB outline, 4× plated M3 mounting holes (`3.2/6.0 mm`), 14 external datums (USB-C, power/vol, 5× kill switches, SIM, speaker/mic headers, 3× SMA edge slits), 7 `Keepout3D` boxes (exact 3-field `sculta-meta` v1.0 shape), 3 disjoint RF keepouts, 2 removable EMI shield frames, 3 FPC routes, and 5-step toolless/Torx assembly sequence (`pull_tab_no_glue` battery).
- `electrical-intent.json` — 10 instances (`U1`–`U8`, `D1`–`D2`), 6 power rails, acyclic 5-edge sequencing DAG, full battery/PD protection, 5 high-speed buses, 3 RF chains, zero baseband/USB-C DMA, 5 anti-back-powering kill switches (`microphone` isolates both `MIC_PDM_*` and `TRRS_MIC_IN`), `buried_shielded` RoT boot SPI, and conflict-free pinmux/I²C/SPI map.
- `parts/` — 9 sanitized `PartRecord` snapshots: 3 copied from `examples/phase0-sourcing/` (DigiKey v4) + 6 exported read-only from `electronics-part-finder` (`epf` offline JLCPCB/LCSC mirror via `scripts/export_phase4a_parts.py`).
- `truths/` — 8 preliminary `ComponentTruth` records (`revision: "phase4a-1-preliminary"`), each SHA-linked to its matching `parts/*.part-record.json` file.

## Power Rails & Sequencing DAG

| Rail | Nominal | Rated / Derated (85%) | Steady / Burst | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `VSYS_3V85` | `3.85 V` | `5,000 / 4,250 mA` | `900 / 3,200 mA` | `BQ25792RQMR` (`U6`) system bus; shunt `R_S1` |
| `1V8_AON` | `1.80 V` | `800 / 680 mA` | `120 / 320 mA` | Always-on EC (`U3`), RoT (`U2`), I²C/SPI bank |
| `VDD_LOGIC_0V75` | `0.75 V` | `4,000 / 3,400 mA` | `1,200 / 2,800 mA` | `RK806S-5` (`U5`) → `RK3588S` (`U1`) logic |
| `VDD_CPU_BIG_0V85` | `0.85 V` | `5,000 / 4,250 mA` | `1,100 / 3,600 mA` | `RK806S-5` (`U5`) → `RK3588S` (`U1`) big cores |
| `VDD_3V3_IO` | `3.30 V` | `1,500 / 1,275 mA` | `220 / 650 mA` | `U7` PD controller, `U8` audio codec, bench IO |
| `VBAT_BB` | `3.85 V` | `3,200 / 2,720 mA` | `180 / 1,900 mA` | `EG25GGB-MINIPCIE` (`U4`), gated by cellular kill switch |

Order: `VSYS_3V85` → `1V8_AON` (`5 ms`) → `VDD_LOGIC_0V75` (`5 ms`) → `VDD_CPU_BIG_0V85` (`5 ms`) → `VDD_3V3_IO` (`5 ms`); `1V8_AON` → `VBAT_BB` (`12 ms`).

## Bus & I²C / SPI Map (`bank_rail: 1V8_AON`)

| Bus | Address / CS | Peripheral | Signal Pair |
| :--- | :---: | :--- | :--- |
| `i2c1` | `0x6b` | `power.charger.U6` (`BQ25792RQMR`) | `CHG_I2C_SCL` / `CHG_I2C_SDA` |
| `i2c1` | `0x22` | `usb.pd.U7` (`FUSB302BMPX`) | `PD_I2C_SCL` / `PD_I2C_SDA` |
| `i2c1` | `0x11` | `audio.codec.U8` (`ES8316`) | `AUD_I2C_SCL` / `AUD_I2C_SDA` |
| `spi0` | `CS0` | `security.rot.U2` (`MIKROE-6559`) | `SPI_DEV_SCK` / `MOSI` / `MISO` / `CS_N` |
| `spi2` | `CS0` | `power.pmic.U5` (`RK806S-5`) | `SPI_PMIC_SCK` / `MOSI` / `CS_N` |

## Honest Layer 2 Disclosures (Expected Warnings, Exit `0`)

Slice `4a-1` never hides binary blobs or fabricates second distributors:
- **`BLOB_POLICY_VIOLATION` (Warning, ADR 0007):** `RK3588S:rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` (`B1`, boot-once, non-DMA) and `RK3588S:mali_csffw.bin` (`B2`, redistributable GPU coprocessor, non-DMA).
- **`BLOB_POLICY_VIOLATION` (Warning, ADR 0006):** `EG25GGB-MINIPCIE:eg25g_mdm9207_modem_fw` (`B2`, isolated USB2 radio module, non-DMA, behind cellular kill switch).
- **`SINGLE_SOURCE_CRITICAL` (Warning):** Each live Phase `4a` snapshot currently carries a single stocked distributor (LCSC offline mirror or DigiKey v4). Refresh live stock, verify `RK3588S2` / `RK806M-2` alternates, and add full PDF/BSDL pinout tables in **Slice `4a-2`**.

## Verification

```sh
make phase4a-check        # schema + SHA-link + 6/6 native phone-orch gate (exit 0)
make phase4a-smoke-knuth  # opt-in live ngspice + ElmerSolver + dtc+QEMU+Renode on knuth
```
