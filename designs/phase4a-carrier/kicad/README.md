# OpenPhone v1 Phase 4a Bring-Up Carrier — KiCad 9 `8L 1+N+1` HDI Release Package (`Rev A.2`)

Deterministic, headless KiCad `9.0.9` schematic and `8`-layer `1+N+1` HDI PCB realization of the Phase 4a bring-up carrier (`150 × 100 × 1.60 mm`), synthesized strictly from the canonical Rev A.2 contract spine in [`../rev-a-release/`](../rev-a-release/) and [`../bom.yaml`](../bom.yaml), and verified remotely via [`scripts/run_remote_kicad.sh`](../../../scripts/run_remote_kicad.sh) (`CG_KICAD_HOST` / `CG_SOLVER_HOST`) under [ADR 0005](../../../docs/adr/0005-remote-solver-execution.md) and [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md).

> [!IMPORTANT]
> **Manufacturer 1,253-Ball Pinout & Pre-Fab Human Sign-Off Disclosure:** `U1` (`RK3588S`, `FCCSP-1253L`, `17 × 17 mm`, `0.40 mm` ball pitch, exact `1,253` pads) is generated strictly from all `1,253` manufacturer `(ball_id, pin_name)` assignments extracted from pinned `RK3588S` Rev 1.1 datasheet §2.4 (`sha256: 349512664de053b23d5fd1c6c30e5bd2643107f2f4f7b8dfe29ae5ef32021e44`, recorded in [`../rev-a-release/rk3588s-ballmap-rev1.1.json`](../rev-a-release/rk3588s-ballmap-rev1.1.json)) — `0` missing balls, `0` nonexistent balls, `0` signals on `ground`/`power` balls, `AN37`/`AN38` = `GND` (`FU-009`), and `M24/M25/M28/M29/M30` = `VDD_CPU_BIG_0V85`. Unverified alternate mux choices remain explicitly tagged **`PRELIMINARY_PINOUT_PENDING_FULL_BSDL`**. Copper fabrication ordering remains blocked on human EE sign-off of Phase 4 Exit / Gate 1 items `#1–#5, #9` (and Phase 5 bench items `#6–#8` post-PCBA) in [ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md).

## Rev A.2 Hardware & Stackup Summary

- **Outline:** `150.0 × 100.0 × 1.60 mm` (`Edge.Cuts`, `aux_axis_origin = (100, 75)` matching Z-up PCB center `(0, 0)`) + `4×` plated M3 mounting holes (`MH1`–`MH4` at `(±70, ±45) mm`, `3.2 / 6.0 mm` tied to `GND`).
- **Rev A.2 Circuit Completions (`80` BOM lines / `213` placements, `$442.38/bd` amortized `@qty=5`):**
  - **Wi-Fi `SW2` Isolation & `VIO` Discharge (`R2-2`):** `U42` (`SN74LVC1G08DBVR`, `Ioff`-rated) gates buffered `STM32U575` `LSCO` (`U3.16` `EC_LSCO_32K`) with `U38B` `WIFI_UART_OE` to drive `WIFI_LPO_32K` → `U25.30` (zero always-on ties on `U25`); `C7` downsized to `2.2 µF ±10%` `0603` (`C23630`, separate from `C70 = 4.7 µF` on `WIFI_VIN_LDO`), yielding `C_VIO = 2.50 µF` nom / `3.00 µF` worst-case (`60 Ω` discharge `0.645 ms <= 1.02 ms`).
  - **`U9` Feedback & `U6` Mandatory Power Terminals (`R2-3`):** `R50` (`45.3 kΩ ±1%`, `C137977`) + `R51` (`10.0 kΩ`, `C25744`) set `U9` (`TPS62A06DRLR`) `VOUT = 3.318 V`; all `13/13` mandatory `U6` (`BQ25890RTWR`, TI `SLUSC86D`) power/control pins wired with `L4` (`FXL0420-1R0-M`, `1.0 µH`, `6 A RMS / 7 A sat`), `C71` (`47 nF` `0402`), and `C72` (`10 µF 25 V` `0603`).
  - **Full `9/9` Physical ESD TVS Protection (`R2-7`):** `D1`–`D4` (`TPD4E05U06DQAR`) protect USB-C SS/CC/VBUS (`D1`, `D2`), Nano-SIM (`D2`), all 5 kill switches (`D3`, `D4`), and tactile side buttons `SW6` (`btn_power`) / `SW7` (`btn_volume`) (`B3U-3000P` + `R52`/`R53` pull-ups, `D4`).
- **8-Layer `1+N+1` HDI Build-Up (`jlcpcb_pcbway_eurocircuits_hdi`):**
  - `L1` (`F.Cu`, `35 µm`): `213` BOM component footprints (`42` verbatim official KiCad `9.0.9` footprints in `official_kicad9.pretty/` + `5` datasheet-exact footprints in `Custom_Phase4a.pretty/`), plus `4/4` symmetric `0.15 mm` same-layer Kelvin sense pairs (`RS1→U27`, `RS2→U28`, `RS3→U30`, `RS4→U31`) and `67/67` full `F.CrtYd`-contained `Keepout3D` boxes (incl. `J9`–`J11` `y_max = 57.50 mm`, `rf_keepout` at `y ∈ [58.0, 66.0] mm`).
  - `L1–L2` (`0.065 mm` prepreg): `0.10 / 0.20 mm` laser VIPPO microvias (`0.050 mm` ring, `0.65` aspect ratio) — `166` signal/power + `3` GND VIPPO microvias on `U1` (`1,112` total microvias board-wide: `1,072` `F.Cu–In1.Cu` + `40` `In6.Cu–B.Cu`).
  - `L2` (`In1.Cu`, `35 µm`): continuous poured `GND` reference plane (`13,806.27 mm²`, filled by `pcbnew.ZONE_FILLER`) + short VIPPO-to-core-via escape dogbones & `U1`/`U5` high-current copper straps.
  - `L2–L7` (`1.37 mm` core): `0.20 / 0.40 mm` mechanical buried core vias (`0.10 mm` ring, `2,005` total) + plated through-vias (`73` total: `28×` `0.20 / 0.40 mm` for `RS1`/`RS2`/`L1`/`L4`/`U6`/`AP_GNSS_UART_RX` + `45×` `0.30 / 0.50 mm` [`0.10 mm` ring] for `RS3`/`RS4`/`U5` high-current busbars).
  - `L3` (`In2.Cu`, `35 µm`): high-speed LPDDR4X CH0/CH1, eMMC, MIPI CSI/DSI, USB routing.
  - `L4` (`In3.Cu`, `35 µm`) & `L5` (`In4.Cu`, `35 µm`): strictly shielded inner routing layers carrying `100%` of `AP_GNSS_UART_RX` segments (zero segments on `F.Cu`/`B.Cu`/`In1.Cu`/`In2.Cu`/`In5.Cu`/`In6.Cu`), `AP_GNSS_UART_TX`, and RoT SPI (`AP`/`EC` ↔ `U2`).
  - `L6` (`In5.Cu`, `35 µm`): `9` non-overlapping poured copper power islands (`VDD_CPU_BIG_0V85`, `VDD_LOGIC_0V75`, `VDD_LOGIC_0V75_PRE`, `VSYS_NVDC`, `VBAT_PACK`, `VCC_3V3_BB`, `VDD_WIFI_VBAT_3V7`, `VDD_DDR_VDD2_1V1`, `VDD_DDR_VDDQ_0V6`).
  - `L7` (`In6.Cu`, `35 µm`): continuous poured `GND` reference plane (`13,969.31 mm²`, filled by `pcbnew.ZONE_FILLER`).
  - `L8` (`B.Cu`, `35 µm`): `6` non-overlapping poured high-current power copper islands (`VDD_CPU_BIG_0V85_PRE`, `VDD_CPU_BIG_0V85`, `VDD_LOGIC_0V75_PRE`, `VDD_LOGIC_0V75`, `VSYS_NVDC_PRE`, `VCC_3V3_BB_PRE`) + overflow routing via `0.10 / 0.20 mm` `L7–L8` laser microvias (`6,915` total copper segments, `17` poured zones, `277` active nets / `54` NC pins).

## Verification Status (Live KiCad `9.0.9` Container)

- **Pinned container digest:** `kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729` (`solvers/KICAD_IMAGE_LOCK.json`).
- **ERC (`erc-report.json`):** `0` errors, `0` warnings under full KiCad 9 default severity baseline (`power_pin_not_driven == "error"`, unmodified `12×12` pin matrix, empty exclusions, justified-only `PWR_FLAG`s on the `8` external/passive-isolated source nets).
- **DRC (`drc-report.json`):** `0` errors, `0` warnings, `0` unconnected items, `0` schematic parity issues (`--severity-all --all-track-errors --schematic-parity`).
- **True 2D Polygon Finite-Difference Resistor Mesh Kirchhoff `G*V=I` DC IR & Kelvin Sense (`pcb-dc-ir-report.json`, `method: "connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I"`, `ρ = 1.7e-8 Ω·m`, `t = 35 µm`, layer-specific via barrels, zero bypassed series necks, `0.0000%` analytical uniform-rectangle error):**
  - `RS1` (`VSYS_NVDC`, `3.80 V @ 3.0 A`): `R_pcb = 7.663 mΩ`, total drop `28.99 mV` (`0.763% <= 3.0%`); Kelvin `RS1→U27` `F.Cu` `0.15 mm` delta `0.374 mm`.
  - `RS2` (`VCC_3V3_BB`, `3.30 V @ 1.2 A`): `R_pcb = 4.501 mΩ`, total drop `7.80 mV` (`0.236% <= 3.0%`); Kelvin `RS2→U28` `F.Cu` `0.15 mm` delta `0.550 mm`.
  - `RS3` (`VDD_CPU_BIG_0V85`, `0.85 V @ 3.0 A`): **`R_pcb = 3.947 mΩ` (`1.0×` mesh) / `3.887 mΩ` (`0.5×` refined mesh, `1.544%` delta) `<= 4.50 mΩ`**, total drop `17.84 mV` (`2.099% <= 3.0%`); Kelvin `RS3→U30` `F.Cu` `0.15 mm` delta `1.100 mm`.
  - `RS4` (`VDD_LOGIC_0V75`, `0.75 V @ 3.0 A`): **`R_pcb = 3.845 mΩ` (`1.0×` mesh) / `3.720 mΩ` (`0.5×` refined mesh, `3.360%` delta) `<= 4.50 mΩ`**, total drop `17.54 mV` (`2.338% <= 3.0%`); Kelvin `RS4→U31` `F.Cu` `0.15 mm` delta `0.400 mm`.
- **Fab Export Manifest (`fab-export-manifest.json`):** `15` Gerbers + `1` jobfile, `5` separated `1+N+1` Excellon drill files (`front-in1`, `in1-in6`, `in6-back`, `PTH`, `NPTH`) + `5` drill maps, `1` IPC-2581 XML, and `1` CPL CSV (`213/213` placements, `0.000000 mm` max position error vs `placement-plan.json`). Raw `out/` exports remain gitignored.

## Regeneration & Verification Commands

```sh
python3 scripts/generate_phase4a_kicad.py           # deterministic regeneration (incl. live remote ZONE_FILLER)
python3 scripts/check_phase4a_kicad.py              # CI-safe offline validation gate (R2-1..R2-7, R3-1..R3-3)
python3 scripts/check_phase4a_kicad.py --self-test  # 20 self-tests (18 negative mutations + 2 R3-3 mesh proofs)
python3 scripts/check_phase4a_kicad.py --remote     # live remote ERC/DRC/fab/CPL/42-official-FP-SHA verification
```
