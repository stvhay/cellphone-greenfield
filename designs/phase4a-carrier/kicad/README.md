# OpenPhone v1 Phase 4a Bring-Up Carrier — KiCad 9 `8L 1+N+1` HDI Release Package (`Rev A.1`)

Deterministic, headless KiCad `9.0.9` schematic and `8`-layer `1+N+1` HDI PCB realization of the Phase 4a bring-up carrier (`150 × 100 × 1.60 mm`), synthesized strictly from the canonical Rev A.1 contract spine in [`../rev-a-release/`](../rev-a-release/) and [`../bom.yaml`](../bom.yaml), and verified remotely on `knuth` via [`scripts/run_knuth_kicad.sh`](../../../scripts/run_knuth_kicad.sh) under [ADR 0005](../../../docs/adr/0005-knuth-remote-solver-execution.md) and [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md).

> [!IMPORTANT]
> **Preliminary Pinout & Pre-Fab Human Sign-Off Disclosure:** `U1` (`RK3588S`, `FCCSP-1253L`, `17 × 17 mm`, `0.40 mm` ball pitch, `1,253` pads) places all `21` PDF-verified balls (`A1, H27, M24, AV6, AW6, V42, M37, M38, G39, M39, H31, N37, V37, N41, R38, Y39, W39, Y38, W40, AN37, AN38`) at their exact JEDEC coordinates, while `140` remaining routed signals (`50` bring-up/peripheral + `82` LPDDR4X CH0/CH1 + `8` eMMC DAT0..7) use unoccupied `0.40 mm` balls tagged **`PRELIMINARY_PINOUT_PENDING_FULL_BSDL`**. Copper fabrication ordering remains blocked on human EE completion of all 9 Layer 4 sign-off items in [ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md).

## Stackup & Geometry Summary

- **Outline:** `150.0 × 100.0 × 1.60 mm` (`Edge.Cuts`, `aux_axis_origin = (100, 75)` matching Z-up PCB center `(0, 0)`) + `4×` plated M3 mounting holes (`MH1`–`MH4` at `(±70, ±45) mm`, `3.2 / 6.0 mm` tied to `GND`).
- **8-Layer `1+N+1` HDI Build-Up (`jlcpcb_pcbway_eurocircuits_hdi`):**
  - `L1` (`F.Cu`, `35 µm`): `201` BOM component footprints (`40` verbatim official KiCad `9.0.9` footprints in `official_kicad9.pretty/` + `5` datasheet-exact footprints in `Custom_Phase4a.pretty/`).
  - `L1–L2` (`0.065 mm` prepreg): `0.10 / 0.20 mm` laser VIPPO microvias (`0.050 mm` ring, `0.65` aspect ratio) — `158` signal/power + `3` GND VIPPO microvias on `U1` (`1,135` total microvias board-wide).
  - `L2` (`In1.Cu`, `35 µm`): continuous poured `GND` reference plane (`13,895+ mm²`, filled by `pcbnew.ZONE_FILLER`) + short VIPPO-to-core-via escape dogbones.
  - `L2–L7` (`1.37 mm` core): `0.20 / 0.40 mm` mechanical buried core vias (`0.10 mm` ring, `1,960` total).
  - `L3` (`In2.Cu`, `35 µm`): high-speed LPDDR4X CH0/CH1, eMMC, MIPI CSI/DSI, USB routing.
  - `L4` (`In3.Cu`, `35 µm`) & `L5` (`In4.Cu`, `35 µm`): strictly shielded inner routing layers carrying `AP_GNSS_UART_RX/TX` and RoT SPI (`AP`/`EC` ↔ `U2`) with zero `F.Cu`/`B.Cu` runs on `AP_GNSS_UART_RX`.
  - `L6` (`In5.Cu`, `35 µm`): `9` non-overlapping poured copper power islands (`VDD_CPU_BIG_0V85`, `VDD_LOGIC_0V75`, `VDD_LOGIC_0V75_PRE`, `VSYS_NVDC`, `VBAT_PACK`, `VCC_3V3_BB`, `VDD_WIFI_VBAT_3V7`, `VDD_DDR_VDD2_1V1`, `VDD_DDR_VDDQ_0V6`).
  - `L7` (`In6.Cu`, `35 µm`): continuous poured `GND` reference plane (`14,053+ mm²`, filled by `pcbnew.ZONE_FILLER`).
  - `L8` (`B.Cu`, `35 µm`): `3` poured upstream `*_PRE` high-current copper islands (`VDD_CPU_BIG_0V85_PRE`, `VSYS_NVDC_PRE`, `VCC_3V3_BB_PRE`) + overflow routing via `0.10 / 0.20 mm` `L7–L8` laser microvias.

## Verification Status (Live KiCad `9.0.9` on `knuth`)

- **Pinned container digest:** `kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729` (`solvers/KICAD_IMAGE_LOCK.json`).
- **ERC (`erc-report.json`):** `0` errors, `0` warnings under full KiCad 9 default severity baseline (`power_pin_not_driven == "error"`, unmodified `12×12` pin matrix, empty exclusions, justified-only `PWR_FLAG`s on the `8` external/passive-isolated source nets).
- **DRC (`drc-report.json`):** `0` errors, `0` warnings, `0` unconnected items, `0` schematic parity issues (`--severity-all --all-track-errors --schematic-parity`).
- **DC IR Budget (`pcb-dc-ir-report.json`, `ρ = 1.7e-8 Ω·m`, `t = 35 µm`):**
  - `RS1` (`VSYS_NVDC`, `3.80 V @ 3.0 A`): `R_pcb = 3.345 mΩ`, total drop `16.04 mV` (`0.42% <= 3.0%`).
  - `RS2` (`VCC_3V3_BB`, `3.30 V @ 1.2 A`): `R_pcb = 1.857 mΩ`, total drop `4.63 mV` (`0.14% <= 3.0%`).
  - `RS3` (`VDD_CPU_BIG_0V85`, `0.85 V @ 3.0 A`): `R_pcb = 4.426 mΩ <= 4.50 mΩ`, total drop `19.28 mV` (`2.27% <= 3.0%`).
  - `RS4` (`VDD_LOGIC_0V75`, `0.75 V @ 3.0 A`): `R_pcb = 3.619 mΩ <= 4.50 mΩ`, total drop `16.86 mV` (`2.25% <= 3.0%`).
- **Fab Export Manifest (`fab-export-manifest.json`):** `15` Gerbers + `1` jobfile, `5` separated `1+N+1` Excellon drill files (`front-in1`, `in1-in6`, `in6-back`, `PTH`, `NPTH`) + `5` drill maps, `1` IPC-2581 XML, and `1` CPL CSV (`201/201` placements, `0.000000 mm` max position error vs `placement-plan.json`). Raw `out/` exports remain gitignored.

## Regeneration & Verification Commands

```sh
python3 scripts/generate_phase4a_kicad.py       # deterministic regeneration (incl. live knuth ZONE_FILLER)
python3 scripts/check_phase4a_kicad.py          # CI-safe offline validation gate
python3 scripts/check_phase4a_kicad.py --self-test  # 7 negative mutation self-tests
python3 scripts/check_phase4a_kicad.py --knuth  # live knuth ERC/DRC/fab/CPL/footprint-SHA verification
```
