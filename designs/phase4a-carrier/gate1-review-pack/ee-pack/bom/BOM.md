# Phase 4a Carrier Rev A.2 — Procurement & Assembly BOM Summary

- **Project / Revision:** `openphone-v1-phase4a-carrier` (`rev-a.2`)
- **Lockfile Schema / PCBA Profile:** `epf.bom.lock.v1` (`pcba=jlcpcb`, `bom_sha256=c7bf4af1aeda10d582988a321ff9baab4f39186f401bad0ad8a51d9cb009f574`)
- **Line / Placement Count:** **`80` unique BOM lines / `213` placements** (+ `4` plated M3 mounting holes `MH1`–`MH4`)
- **Live Supply Refresh (`ADR 0008 §3 #9`):** Loaded from [`../live-supply-refresh.json`](../live-supply-refresh.json) (`2026-12-22T04:19:13Z`): `11/15` critical SKUs live in stock on DigiKey v4; `4/15` China/LCSC-only (`LCSC_ONLY_VERIFY_AT_PO_CHECKOUT`); Mouser API key rejected (`dev-pass` rotation required before dual-Western PO quoting).
- **Companion Files:** [`BOM.csv`](BOM.csv), [`BOM.xlsx`](BOM.xlsx) (4 worksheets with live `SUM` formulas), [`ibom.html`](ibom.html) (offline interactive placement viewer)

## 1. Exact Locked Cost Summary

| Build Tier | Amortized / Board (USD) | Pack-Min Cash Outlay (USD) | Coverage Status | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **`qty = 5` (Bring-Up Lot)** | **`$442.37725`** (`$442.38`) | **`$12,050.68390`** (`$2,548.98` MOQ-1 `BULK`/`TRAY`) | **80 / 80 Complete** | Target `$442.38/bd`, Gate Cap `$520.00/bd` (PASS) |
| **`qty = 100` (Reference)** | **`$188.36745`** *(partial)* | **`$19,485.41880`** *(partial)* | **77 / 80 Partial** | Unpriced tiers at `qty=100`: `U1` (`RK3588S`), `U2` (`MIKROE-6559`), `U21`/`U22` (`H9HCNNNCPMMLXR-NEE`) |

## 2. Top-15 Cost Drivers (`@qty=5` Amortized / Board)

| Rank | RefDes | MPN | Manufacturer | Qty | Unit @5 (USD) | Amortized/bd @5 (USD) | Share @5 | Provider / SKU |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | `U21,U22` | `H9HCNNNCPMMLXR-NEE` | SK hynix | 2 | `$80.04870` | **`$160.09740`** | 36.2% | `lcsc` / `C19192462` |
| 2 | `U4` | `EG25GGB-MINIPCIE` | Quectel | 1 | `$89.06300` | **`$89.06300`** | 20.1% | `digikey` / `2958-EG25GGB-MINIPCIE-ND` |
| 3 | `U1` | `RK3588S` | Rockchip | 1 | `$54.71310` | **`$54.71310`** | 12.4% | `lcsc` / `C7422743` |
| 4 | `U23` | `FEMDNN064G-C9A61` | FORESEE | 1 | `$38.04190` | **`$38.04190`** | 8.6% | `lcsc` / `C49284704` |
| 5 | `U2` | `MIKROE-6559` | MikroElektronika | 1 | `$19.00000` | **`$19.00000`** | 4.3% | `digikey` / `1471-MIKROE-6559-ND` |
| 6 | `U25` | `LBEE5HY1MW-230` | Murata Electronics | 1 | `$18.93000` | **`$18.93000`** | 4.3% | `digikey` / `490-18383-1-ND` |
| 7 | `U26` | `MAX-M10S-00B` | u-blox | 1 | `$11.15000` | **`$11.15000`** | 2.5% | `digikey (@5) / lcsc (@100)` / `672-MAX-M10S-00BCT-ND (@5) / C4153167 (@100)` |
| 8 | `U3` | `STM32U575RIT6` | STMicroelectronics | 1 | `$7.64875` | **`$7.64875`** | 1.7% | `digikey` / `497-STM32U575RIT6-ND` |
| 9 | `U24` | `W25Q256JWEIQ` | Winbond Elec | 1 | `$6.05490` | **`$6.05490`** | 1.4% | `lcsc` / `C2980994` |
| 10 | `TP1,TP2,TP3,TP4,TP5,TP6,TP7,TP8,TP9,TP10,TP11,TP12,TP13,TP14,TP15,TP16` | `5001` | Keystone | 16 | `$0.26280` | **`$4.20480`** | 1.0% | `lcsc` / `C238122` |
| 11 | `U5` | `RK806S-5` | Rockchip | 1 | `$2.55380` | **`$2.55380`** | 0.6% | `lcsc` / `C49174044` |
| 12 | `U6` | `BQ25890RTWR` | Texas Instruments | 1 | `$2.23410` | **`$2.23410`** | 0.5% | `lcsc` / `C130451` |
| 13 | `U13,U14,U15,U17,U41` | `TPS22918DBVR` | Texas Instruments | 5 | `$0.35110` | **`$1.75550`** | 0.4% | `lcsc` / `C131941` |
| 14 | `U32,U35` | `TXU0204PWR` | Texas Instruments | 2 | `$0.87040` | **`$1.74080`** | 0.4% | `lcsc` / `C4363888` |
| 15 | `U27` | `INA232BIDDFR` | Texas Instruments | 1 | `$1.54410` | **`$1.54410`** | 0.3% | `lcsc` / `C19189918` |

*Top-15 lines account for **`$418.73215` (94.7%)** of the `$442.37725` `@qty=5` board BOM.*

## 3. Stock Cliffs, Unpriced Tiers & Low-Stock Watchlist (`< 500` pcs)

| RefDes | MPN | Manufacturer | Qty/bd | Provider / SKU | Mirror Stock | Unpriced Tiers | Risk Flags | Gate 1 Action |
| :--- | :--- | :--- | :---: | :--- | :---: | :---: | :--- | :--- |
| `U1` | `RK3588S` | Rockchip | 1 | `lcsc` / `C7422743` | `36` | `100` | `MISSING_ECAD, SINGLE_SOURCE, STALE_COMMERCIAL_DATA, STOCK_CLIFF` | `FU-009`: `RK3588S2` permanently blocked; confirm live stock pre-PO |
| `U2` | `MIKROE-6559` | MikroElektronika | 1 | `digikey` / `1471-MIKROE-6559-ND` | `49` | `100` | `MISSING_ECAD, SINGLE_SOURCE, STALE_COMMERCIAL_DATA, STOCK_CLIFF, UNKNOWN_OPENNESS` | Refresh live distributor stock & quote before PO (`ADR 0008 #9`) |
| `U21,U22` | `H9HCNNNCPMMLXR-NEE` | SK hynix | 2 | `lcsc` / `C19192462` | `47` | `100` | `MISSING_ECAD, STALE_COMMERCIAL_DATA, STOCK_CLIFF, UNKNOWN_OPENNESS` | Refresh live distributor stock & quote before PO (`ADR 0008 #9`) |
| `U23` | `FEMDNN064G-C9A61` | FORESEE | 1 | `lcsc` / `C49284704` | `245` | `none` | `MISSING_ECAD, STALE_COMMERCIAL_DATA, UNKNOWN_OPENNESS` | Refresh live distributor stock & quote before PO (`ADR 0008 #9`) |

## 4. Sourcing Risk Distribution (All 80 Lines)

| Risk Flag | Affected Lines | Engineering Disposition |
| :--- | :---: | :--- |
| `STOCK_CLIFF` | `3` | Gated by `ADR 0008 §3 #9` live distributor refresh (`U1`, `U2`, `U21`/`U22`) |
| `SINGLE_SOURCE` | `72` | `28` active/critical single-source lines tracked as L2 `SINGLE_SOURCE_CRITICAL` in `dfm-release.json` |
| `UNKNOWN_OPENNESS` | `78` | Passive/support components; core silicon/radios governed by `O0`–`O2` policy (`ADR 0006`–`0008`) |
| `LONG_LEAD_TIME` | `4` | Confirm in-stock distributor lots prior to PO |
| `MOQ_PENALTY` | `2` | Confirm MOQ-1 `BULK`/`TRAY` checkout on `U3` (`STM32U575RIT6`) & `U4` (`EG25GGB-MINIPCIE`) |
| `STALE_COMMERCIAL_DATA` | `80` | Offline mirror dated `2026-10-15`; refreshed at Gate 1 `#9` |
| `MISSING_ECAD` | `80` | Catalog-mirror flag only; all `47` footprints (`42` official KiCad 9 + `5` custom) verified in `kicad/footprint-provenance.json` |
