# Phase 4a Bring-Up Carrier — `sculta-2d` Technical Plates (Slice `4a-3a`)

2D engineering plates generated with `sculta-2d` (`pack("figure")`, `theme("clean-light")`, strict mode, `.sculta-meta.json` v1.0 sidecars) from Slice `4a-2` carrier truth ([`../bom.yaml`](../bom.yaml) and [`../SLICE-4A-2-REPORT.md`](../SLICE-4A-2-REPORT.md); intentionally supersedes the pre-`FU-012` Slice `4a-1` rails and `J5`–`J7` headers in `../electrical-intent.json`).

## Plate Index

| Plate | Source | Exported SVG & Sidecar | Coverage | Lint Status |
| :--- | :--- | :--- | :--- | :---: |
| **System Architecture** | [`system-architecture.sp`](system-architecture.sp) | [`system-architecture.svg`](system-architecture.svg) · [`.sculta-meta.json`](system-architecture.svg.sculta-meta.json) | `U1` `RK3588S`, `U5` `RK806S-5`, `U3` `STM32U575RIT6`, `U2` `MIKROE-6559` RoT (`U11`/`U20` `TXU0304PWR` break-before-make SPI, `U18` `SN74LVC1G08DBVR` reset gate), `U4` `EG25GGB-MINIPCIE`, `U25` `LBEE5HY1MW-230`, `U26` `MAX-M10S-00B`, `U8` `ES8316`, `U7` `FUSB302BMPX`, `U6` `BQ25890RTWR`, `U21`/`U22` `2× H9HCNNNCPMMLXR-NEE` LPDDR4X (`VDDQ=0.6V`), `U23` eMMC, `U24` SPI NOR, `U27`/`U28`/`U30`/`U31` `INA232BIDDFR` (`0x48`–`0x4b`), `Y1`/`Y2`, ports `J1`–`J4`, `J8`, `J9`–`J11`, `D1`/`D2` ESD, direct `SW1`–`SW5` fan-out (`U9,U10,U12-U17,U19,U29,U32-U38`) to `U4`, `U25`, `U26` | `0` err / `0` warn |
| **Power Tree & Sequencing** | [`power-tree.sp`](power-tree.sp) | [`power-tree.svg`](power-tree.svg) · [`.sculta-meta.json`](power-tree.svg.sculta-meta.json) | `J1` VBUS → `U6` `BQ25890RTWR` → `RS1` (`2 mΩ`, `U27` `0x48`) → `VSYS_NVDC` → `U5` `RK806S-5` 6 rails (`VDD_LOGIC_0V75` / `RS4` `U31` `0x4b`, `VDD_CPU_BIG_0V85` / `RS3` `U30` `0x4a`, `VDD_CAM_1V2_PRE`, `VDD_CAM_2V8_PRE`, `VDD_3V3_IO`, `1V8_AON`) + `U9` `TPS62A06DRLR` (`VCC_3V3_BB` / `RS2` `U28` `0x49`) + `U29` `TPS63802DLAR` (`VDD_WIFI_VBAT_3V7` `3.70 V ±2.2%` → `U25.VBAT`, `EN` RC `8.77–19.4 ms`, `10 kΩ` bleeder `~1.71 s`) + `U36`/`U37` `TPS3808G01`/`G18` (`12–28 ms`) + `U13`–`U17` load switches (`1V8_AON` → `U13` `CT=1000 pF`, `C_VIO<=4.7 µF`; `U16` `TPS22975DSGR` `27 mΩ`) | `0` err / `0` warn |
| **Kill-Switch Isolation** | [`kill-switch-isolation.sp`](kill-switch-isolation.sp) | [`kill-switch-isolation.svg`](kill-switch-isolation.svg) · [`.sculta-meta.json`](kill-switch-isolation.svg.sculta-meta.json) | All 5 physical SPDT anti-back-powering switches (`MSK12C02`) with parallel fan-out: `SW1` Cellular (`U9` `TPS62A06DRLR`, `U10` `TS3USB221ARSER`), `SW2` Wi-Fi/BT (`U29` `TPS63802DLAR` / `U29.PG` interlock wired-AND via `10 kΩ` to `U36./MR`, `U36`/`U37` `TPS3808`, `U38` `SN74AUP2G14DCKR` dual Schmitt, `U13` `TPS22918DBVR`, `U33`/`U34` `TMUX1574PWR`, `U35` `TXU0204PWR`, `10 kΩ` `REG_ON` pull-downs `<=1 µs`), `SW3` Mic (`U14` `TPS22918DBVR` `1.8 V`, `U12`/`U19` `TS5A3159ADBVR` powered by `VDD_3V3_IO`), `SW4` Camera (`U15` `TPS22918DBVR`, `U16` `TPS22975DSGR`), `SW5` GNSS (`U17` `TPS22918DBVR`, `U32` `TXU0204PWR` `3.3 V`-only) | `0` err / `0` warn |

## Verification & Parity Checks

`sculta-2d 0.1.0` exhibits minor run-to-run `HashMap` float/tie-break jitter (`~1e-13` in sidecar floats, `<= 0.01 px` on non-label nodes, occasional `<= 21.5 px` slot flips inside `<g data-sculta-id="lbl_edge_*">` edge labels, and occasional equal-cost orthogonal Hanan A* Z-bend swaps on `<path data-sculta-id="edge_*">`). Accordingly, `build_phase4a_plates.py --check` enforces:

- **Exact** XML tree/tag structure, **exact** text & `<tspan>` content (no digit masking), **exact** `data-*` and non-numeric attributes, and **exact** `producer.source_sha256` / sidecar keys.
- **`<= 0.02 px`** numeric geometry tolerance on all non-edge-label nodes/rects/zones/groups/callouts and sidecar floats.
- **Equal-cost orthogonal path equivalence** on `<path data-sculta-id="edge_*">`: identical start & end endpoints (`<= 0.02 px`) and identical Manhattan path length (`<= 0.05 px`).
- **`<= 25.0 px`** numeric coordinate allowance **only** inside `<g data-sculta-id="lbl_edge_*">` groups (or bounded within the owning edge's bbox expanded by `<= 32.0 px` when that edge swapped equal-cost Z-bend channels), with `--strict-bytes` ready once upstream `sculta-2d` uses deterministic map ordering.

```sh
# Export SVG + .sculta-meta.json sidecars (requires sculta-2d via SCULTA_2D_BIN, PATH, or sibling checkout)
python3 scripts/build_phase4a_plates.py

# Optional uncommitted PNG proofs (written to designs/phase4a-carrier/plates/out/)
python3 scripts/build_phase4a_plates.py --png

# Canonical XML/meta parity + 0-lint check (falls back to --offline if sculta-2d is absent)
python3 scripts/build_phase4a_plates.py --check

# CI-safe offline check (schema v1.0, keepouts_3d=[], XML data-sculta-id parity, SHA-256, zero path leaks)
python3 scripts/build_phase4a_plates.py --offline

# Negative mutation self-tests + 20 consecutive live sculta-2d re-exports (temp dir only)
python3 scripts/build_phase4a_plates.py --self-test
```
