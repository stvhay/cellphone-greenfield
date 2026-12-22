# Phase 4a Gate 1 — Live Distributor Stock & Pricing Refresh (`ADR 0008 §3 #9`)

- **Refreshed (UTC):** `2026-12-22T04:19:13Z`
- **Baseline BOM Lock:** [`bom.lock.json`](../../bom.lock.json) (`sha256:627fca29c601ab53947e463de59b223834323b5c0f43643a4125f2363b4d71d1`)
- **DigiKey v4 API:** **LIVE OK** (15/15 critical SKUs + 5 `64 Gbit` LPDDR4X upgrade-candidate queries; CT/DKR shared inventory deduplicated). Availability conclusions below reflect **DigiKey v4 live queries only** because Mouser rejected the API key.
- **Mouser Search API:** **AUTH ERROR** (`Mouser API rejected API key.` — no Mouser data fabricated; rotate key in `dev-pass` before dual-distributor Western quoting)
- **China/LCSC-Only Silicon:** Marked `LCSC_ONLY_VERIFY_AT_PO_CHECKOUT` alongside locked `bom.lock.json` snapshot values (no fabricated live LCSC numbers)

## Executive Summary

- **11 / 15** critical SKUs are **live in stock on DigiKey v4** (`10` exact SKU matches + `1` Tape-and-Reel/Cut-Tape variant `W25Q256JWEIQ TR` with `7,989` CT in stock where exact TRAY `W25Q256JWEIQ` is `0` / MOQ `480`).
- **4 / 15** critical SKUs (`RK3588S`, `H9HCNNNCPMMLXR-NEE`, `FEMDNN064G-C9A61`, `RK806S-5`) have **0 bare-IC stock on DigiKey** and are marked `LCSC_ONLY_VERIFY_AT_PO_CHECKOUT`.
- **Qty-5 Bring-Up Feasibility:** **Feasible with LCSC checkout verification.** All 11 DigiKey-stocked SKUs cover qty-5 today (including `MIKROE-6559` at `49` live units). Verify live LCSC cart availability for `RK3588S` (`36` in snapshot), `H9HCNNNCPMMLXR-NEE` (`47` in snapshot, `2× 32 Gbit / 4 GB = 8 GB total` carrier RAM), `FEMDNN064G-C9A61` (`245`), and `RK806S-5` (`1,125`) immediately before releasing the Phase 5 PO.
- **Qty-100 / Phase 6 Risk:** Three `STOCK_CLIFF` items (`H9HCNNNCPMMLXR-NEE`, `RK3588S`, `MIKROE-6559`) cannot scale to qty-100 off spot distribution. `MIKROE-6559` transitions to bare `TROPIC01 QFN-32` in Phase 6 (`FU-007`), while `H9HCNNNCPMMLXR-NEE` (or Phase 6 `16 GB` `64 Gbit` LPDDR4X upgrade candidates) and `RK3588S` require APAC/factory allocation.

## Critical SKU Refresh Table (15 / 15)

| RefDes (Qty/Bd) | MPN | Status | `bom.lock.json` Snapshot (Prov / Stock / @5 / @100) | Live DigiKey v4 (SKU / Stock / @1–5 / @100 / Lead) | PO Action |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `U1` (1) | `RK3588S` | `LCSC_ONLY_VERIFY_AT_PO_CHECKOUT` | lcsc `C7422743` / 36 / $54.7131 / unpriced | 0 bare-IC stock (not stocked on DigiKey) | Verify live LCSC C7422743 / JLCPCB PCBA allocation (or Rockchip authorized APAC distributor) at PO checkout; qty-5 requires 5–7 ICs (36 in snapshot), qty-100 requires direct allocation. |
| `U2` (1) | `MIKROE-6559` | `DIGIKEY_IN_STOCK` | digikey `1471-MIKROE-6559-ND` / 49 / $19.0 / unpriced | `1471-MIKROE-6559-ND` / **49** / $19.0 / $19.0 / 4w | Order qty-5 + 2 spares (7 units) immediately upon Gate 1 approval while 49 units remain in DigiKey stock; do not scale MIKROE-6559 to qty-100 (bare TROPIC01 in Phase 6). |
| `U21,U22` (2) | `H9HCNNNCPMMLXR-NEE` | `LCSC_ONLY_VERIFY_AT_PO_CHECKOUT` | lcsc `C19192462` / 47 / $80.0487 / unpriced | 0 bare-IC stock (not stocked on DigiKey) | HIGHEST SUPPLY RISK: Verify live LCSC C19192462 (`32 Gbit / 4 GB` per IC, `8 GB total` on carrier) stock at PO checkout (qty-5 needs 10–12 ICs, 2/board); qualify `32 Gbit` direct drop-ins separately or secure `64 Gbit` (`16 GB` EVT1 target) Micron/SK Hynix allocation for Phase 6. |
| `U23` (1) | `FEMDNN064G-C9A61` | `LCSC_ONLY_VERIFY_AT_PO_CHECKOUT` | lcsc `C49284704` / 245 / $38.0419 / $36.0602 | 0 bare-IC stock (not stocked on DigiKey) | Verify live LCSC C49284704 stock at PO checkout (245 in snapshot covers qty-5 and qty-100); qualify JEDEC eMMC 5.1 153-FBGA Western second source (Kioxia/Micron/Kingston) for Phase 6. |
| `U3` (1) | `STM32U575RIT6` | `DIGIKEY_IN_STOCK` | digikey `497-STM32U575RIT6-ND` / 3,737 / $7.64875 / $7.64875 | `497-STM32U575RIT6-ND` / **3,737** / $11.81 / $7.835 / 52w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `U4` (1) | `EG25GGB-MINIPCIE` | `DIGIKEY_IN_STOCK` | digikey `2958-EG25GGB-MINIPCIE-ND` / 1,907 / $89.063 / $89.063 | `2958-EG25GGB-MINIPCIE-ND` / **1,907** / $113.87 / $89.063 / 24w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `U5` (1) | `RK806S-5` | `LCSC_ONLY_VERIFY_AT_PO_CHECKOUT` | lcsc `C49174044` / 1,125 / $2.5538 / $1.6588 | 0 bare-IC stock (not stocked on DigiKey) | Verify live LCSC C49174044 stock at PO checkout (1,125 in snapshot comfortably covers qty-5 and qty-100); bundle with RK3588S APAC procurement. |
| `U6` (1) | `BQ25890RTWR` | `DIGIKEY_IN_STOCK` | lcsc `C130451` / 7,868 / $2.2341 / $1.4736 | `296-46074-1-ND` / **211** / $4.33 / $2.7309 / 26w | Order qty-5 from DigiKey (211 CT) or LCSC C130451; monitor DigiKey stock before qty-100. |
| `U9` (1) | `TPS62A06DRLR` | `DIGIKEY_IN_STOCK` | lcsc `C22365365` / 7,607 / $0.5459 / $0.418 | `296-TPS62A06DRLRCT-ND` / **3,878** / $1.26 / $0.7309 / 26w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `U25` (1) | `LBEE5HY1MW-230` | `DIGIKEY_IN_STOCK` | digikey `490-18383-1-ND` / 9,282 / $18.93 / $14.4724 | `490-18383-1-ND` / **9,282** / $18.93 / $14.4724 / 41w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `U26` (1) | `MAX-M10S-00B` | `DIGIKEY_IN_STOCK` | digikey `672-MAX-M10S-00BCT-ND` / 16,776 / $11.15 / $10.5427 | `672-MAX-M10S-00BCT-ND` / **16,766** / $11.15 / $11.15 / 20w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `U24` (1) | `W25Q256JWEIQ` | `DIGIKEY_IN_STOCK_TR_VARIANT` | lcsc `C2980994` / 11,725 / $6.0549 / $3.9454 | `256-W25Q256JWEIQTRCT-ND` (`TR` CT; TRAY=0) / **7,989** / $11.02 / $9.4523 / 36w | Order DigiKey W25Q256JWEIQ TR (CT) or LCSC C2980994 for qty-5 bring-up; abundant stock on both. |
| `U27,U28,U30,U31` (4) | `INA232BIDDFR` | `DIGIKEY_IN_STOCK` | lcsc `C19189918` / 2,848 / $1.5441 / $1.1654 | `296-INA232BIDDFRCT-ND` / **3,140** / $2.3 / $1.3888 / 26w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `U13,U14,U15,U17,U41` (5) | `TPS22918DBVR` | `DIGIKEY_IN_STOCK` | lcsc `C131941` / 61,234 / $0.3511 / $0.1661 | `296-46278-1-ND` / **9,402** / $0.59 / $0.3221 / 26w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |
| `D1,D2,D3,D4` (4) | `TPD4E05U06DQAR` | `DIGIKEY_IN_STOCK` | lcsc `C138714` / 228,786 / $0.0836 / $0.0573 | `296-35765-1-ND` / **580,511** / $0.86 / $0.3432 / 26w | Ready for qty-5 and qty-100 PO on DigiKey (and LCSC PCBA where stocked). |

## LPDDR4X `64 Gbit` (`16 GB` EVT1 Upgrade Candidates — DigiKey v4 Only)

> **Density & Compatibility Distinction:** Locked Phase 4a carrier parts `U21`/`U22` (`H9HCNNNCPMMLXR-NEE`) are **`32 Gbit (4 GB)` per IC = `8 GB total (2× 4 GB)`** on the carrier (`rev-a-release/truths/h9hcnnncpmmlxr-nee.component-truth.json`, `bom.yaml`). The table below records **DigiKey v4 live queries only** (Mouser rejected API key) for **`64 Gbit (8 GB)` 200-FBGA upgrade candidates** supporting the Phase 6 EVT1 `16 GB` target (`PROD-MEM-01`). **These are NOT direct `32 Gbit` drop-ins** — qualify pin/timing/ZQ compatibility and `32 Gbit` direct carrier alternates separately prior to PO release.

| Family / Query | MPN | Manufacturer | Lifecycle | DigiKey SKU | Live Stock | Lead Time | Listed Price | Assessment |
| :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- | :--- |
| `MT53E2G32D4DE` | `MT53E2G32D4DE-046 AIT:A` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4DE-046AIT:A-ND` | 0 | 4w | $56.00625 (min) | Obsolete, 0 DigiKey stock. |
| `MT53E2G32D4DE` | `MT53E2G32D4DE-046 AIT:A TR` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4DE-046AIT:ATR-ND` | 0 | 4w | $56.00625 (min) | Obsolete, 0 DigiKey stock. |
| `MT53E2G32D4DE` | `MT53E2G32D4DE-046 WT:A` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4DE-046WT:A-ND` | 0 | 6w | $40.71075 (min) | Obsolete, 0 DigiKey stock. |
| `MT53E2G32D4DE` | `MT53E2G32D4DE-046 WT:A TR` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4DE-046WT:ATR-ND` | 0 | 6w | $40.71075 (min) | Obsolete, 0 DigiKey stock. |
| `MT53E2G32D4DE` | `MT53E2G32D4DE-046 WT:C` | Micron Technology Inc. | `active` | `557-MT53E2G32D4DE-046WT:C-ND` | 0 | 39w | $601.67 (@1) | Active Micron 200-TFBGA 8 GB LPDDR4X candidate, but 0 DigiKey stock, 39-week factory lead time, and $601.67 qty-1 spot quote; viable only via direct Micron distribution allocation. |
| `MT53E2G32D4NQ` | `MT53E2G32D4NQ-046HWT:C` | Micron Technology Inc. | `active` | `557-MT53E2G32D4NQ-046HWT:C-ND` | 0 | 39w | — | Active Micron 8 GB LPDDR4X variant, 0 DigiKey stock, unpriced on DigiKey. |
| `MT53E2G32D4NQ` | `MT53E2G32D4NQ-046HWT:C TR` | Micron Technology Inc. | `active` | `557-MT53E2G32D4NQ-046HWT:CTR-ND` | 0 | 11w | — | Active Micron 8 GB LPDDR4X variant, 0 DigiKey stock, unpriced on DigiKey. |
| `MT53E2G32D4NQ` | `MT53E2G32D4NQ-046 WT:A` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4NQ-046WT:A-ND` | 0 | 36w | — | Obsolete, 0 DigiKey stock. |
| `MT53E2G32D4NQ` | `MT53E2G32D4NQ-046 WT:A TR` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4NQ-046WT:ATR-ND` | 0 | 36w | — | Obsolete, 0 DigiKey stock. |
| `MT53E2G32D4NQ` | `MT53E2G32D4NQ-046 WT:C` | Micron Technology Inc. | `obsolete` | `557-MT53E2G32D4NQ-046WT:C-ND` | 0 | 39w | — | Obsolete, 0 DigiKey stock. |
| `LPDDR4X 64Gbit (in-stock filter)` | `Q6422XM3BDGVK-U` | Kingston Technology | `ltb` | `5625-Q6422XM3BDGVK-U-ND` | 23 | 24w | $377.45 (@1) | Sole in-stock 64 Gbit 200-FBGA LPDDR4X part found on DigiKey, but Last-Time-Buy (LTB), 23 units total, order multiple 50 on tray, and $377.45 qty-1 ($755/board for 16 GB) — NOT economically viable. |
| `MT53D2048M32D4` | `MT53D2048M32D4` | Micron | `—` | — | 0 | — | — | 0 matches returned on DigiKey v4 live query. |
| `K3LKBKB0BM` | `K3LKBKB0BM` | Samsung | `—` | — | 0 | — | — | 0 matches returned on DigiKey v4 live query. |

### Key Procurement Takeaways for Gate 1 Sign-Off

1. **LPDDR4X (`U21`/`U22`) is the #1 supply-chain risk:** Locked carrier DRAM is `2× 32 Gbit (4 GB) = 8 GB total` (`H9HCNNNCPMMLXR-NEE`). On DigiKey v4 only (Mouser auth error), no active listing held `64 Gbit` (`16 GB` EVT1 upgrade candidate) 200-FBGA LPDDR4X stock at viable pricing (Micron `MT53E2G32D4DE-046 WT:C` is active with 0 stock and 39-week lead; Kingston `Q6422XM3BDGVK-U` is LTB at `$377.45`/unit). Verify live LCSC `C19192462` stock and qualify `32 Gbit` direct carrier alternates separately before releasing Phase 5 PCB/PCBA POs; secure direct factory allocation for the Phase 6 `16 GB` EVT1 target.
2. **`W25Q256JWEIQ` (`U24`) packaging note:** Order Tape-and-Reel / Cut-Tape `W25Q256JWEIQ TR` (`256-W25Q256JWEIQTRCT-ND`, `7,989` CT in stock) rather than TRAY `W25Q256JWEIQ` (`0` stock / MOQ `480`), or use LCSC `C2980994` (`11,725` in snapshot).
3. **`MIKROE-6559` (`U2`) buffer:** Only `49` live units remain on DigiKey (`$19.00`, 4-week lead). Order qty-5 + 2 spares immediately upon Gate 1 approval.
4. **Mouser API remediation:** Rotate the Mouser Search API key in `dev-pass` (`projects/electronics-part-finder/mouser/api-key`) to restore dual-Western-distributor automated checks.
