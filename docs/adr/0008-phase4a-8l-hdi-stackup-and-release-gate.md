# ADR 0008: Upgrade Phase 4a Bring-Up Carrier to 8-Layer 1+N+1 HDI Stackup, Rev A.1 Canonical Contracts, and Pre-Fab Release Gate

- **Status:** Accepted *(triggers Re-Plan Trigger #2 of `docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md`; preserves Slice `4a-1`'s `6L` baseline contract archive untouched while graduating `designs/phase4a-carrier/rev-a-release/` to `8L 1+N+1` HDI Rev A.1)*
- **Date:** `2026-12-21`
- **Deciders:** Phase 4a hardware/EDA release workflow (executing Re-Plan Trigger #2 after geometric BGA escape verification of `RK3588S` `FCCSP-1253L` and Stage A1–A3 canonical contract consolidation)
- **References:** [Phase 4a Bring-Up Carrier Plan](../plans/2026-12-20-phase4a-bringup-carrier-plan.md), [ADR 0007](0007-rk3588s-v1-target-and-imx95-watchlist.md), [ADR 0006](0006-v1-silicon-selection-and-blob-severity-policy.md), [Slice 4a-2 Report](../../designs/phase4a-carrier/SLICE-4A-2-REPORT.md), [CONTRACT.md](../../CONTRACT.md)

## Context

The initial [Phase 4a Bring-Up Carrier Plan](../plans/2026-12-20-phase4a-bringup-carrier-plan.md) targeted a `6`-layer standard FR-4 non-HDI (`standard_4l_6l`) carrier board, while explicitly recording **Re-Plan Trigger #2** (§6):

> `6L` FR-4 non-HDI escape routing fails DRC for `FCCSP-1253L` → re-plan `4a` stackup to `8L` `1+N+1` or use a carrier-on-SOM interim bring-up adapter.

Physical BGA escape geometry for the locked primary v1 application processor (**Rockchip `RK3588S`**, `FCCSP-1253L`, `17 × 17 mm`, `0.40 mm` ball pitch; [ADR 0007](0007-rk3588s-v1-target-and-imx95-watchlist.md)) directly triggers Re-Plan Trigger #2:

1. **Exact diagonal interstitial channel trigger:** On a `0.40 mm` BGA grid, the center-to-center diagonal pitch minus a nominal `0.22 mm` BGA land pad leaves exactly:
   $$c_{\max} = 0.40\sqrt{2} - 0.22 = 0.5657 - 0.22 = 0.3457\text{ mm}$$
   of clear diagonal interstitial space between adjacent solder pads.
2. **Geometric impossibility on `standard_4l_6l` non-HDI:** Under the `standard_4l_6l` rulepack (`min_trace_mm: 0.10`, `min_space_mm: 0.10`, `min_microvia_drill_mm: 0.20`, `min_annular_ring_mm: 0.125`, `vippo_allowed: false`), a mechanical through-hole dogbone via requires a `0.45 mm` capture pad (`0.20 + 2 × 0.125 mm`), which exceeds the entire `0.3457 mm` interstitial channel before even adding mandatory `0.10 mm` copper-to-pad clearance on both sides (`>= 0.65 mm` required diagonal span). Dogbone through-hole breakout of `FCCSP-1253L` on `standard_4l_6l` is geometrically impossible.
3. **Why `8L 1+N+1` HDI instead of an interim SOM adapter:** Graduating the Phase `4a` carrier directly to `8L 1+N+1` HDI (`jlcpcb_pcbway_eurocircuits_hdi`) preserves bare-IC bring-up fidelity for `RK3588S` + `RK806S-5` + dual-channel `H9HCNNNCPMMLXR-NEE` LPDDR4X (`0.6 V` `VDDQ`), validates the laser-microvia + `VIPPO` BGA escape before Phase `4b`'s `10L 2+N+2` pocket mainboard, and retains the spacious `150 × 100 × 1.60 mm` bench-probeable form factor.

## Decision

### 1. Graduate `rev-a-release/` Stackup to `8L 1+N+1` HDI (`jlcpcb_pcbway_eurocircuits_hdi`)

The Rev A.1 canonical release bundle in [`designs/phase4a-carrier/rev-a-release/`](../../designs/phase4a-carrier/rev-a-release/) adopts an **`8L 1+N+1` HDI** build-up (`1.60 mm` total finished thickness):

| Parameter | Slice `4a-1` Archive (`6L`) | Graduated `rev-a-release/` (`8L 1+N+1` HDI) | Rulepack / Process Basis |
| :--- | :---: | :---: | :--- |
| `vendor_class` | `standard_4l_6l` | **`jlcpcb_pcbway_eurocircuits_hdi`** | JLCPCB / PCBWay / Eurocircuits Tier-1 HDI |
| `layer_count` / `stackup_type` | `6` / `through_hole` | **`8` / `1+N+1`** | `L1–L2` / `L7–L8` laser build-up + `L2–L7` 6-layer core |
| Board outline & finished thickness | `150 × 100 × 1.60 mm` | **`150 × 100 × 1.60 mm`** | Bench carrier outline & M3 plated mounting holes `(±70, ±45) mm` (`3.2 / 6.0 mm`) |
| Outer laser prepreg thickness | N/A | **`0.065 mm`** | `L1–L2` and `L7–L8` RCC / 1067 laser prepreg |
| Laser microvia + `VIPPO` | Disallowed (`vippo_allowed: false`) | **`0.10 / 0.20 mm`** (`0.050 mm` ring, `vippo_allowed: true`) | Aspect ratio `0.065 / 0.10 = 0.65` (`<= 0.80` IPC-2226 limit); fits inside `0.22 mm` BGA land pad |
| Mechanical core / through vias | `0.20 / 0.45 mm` (`0.125 mm` ring) | **`0.20 / 0.40 mm`** (`0.10 mm` ring) | `L2–L7` buried core / `L1–L8` through vias |
| Trace / space (`min_trace_mm` / `min_space_mm`) | `0.10 / 0.10 mm` | **`0.075 / 0.075 mm`** | Inner BGA escape & controlled-impedance differential pairs |
| Shielded inner signal layers | `In2.Cu` / `In3.Cu` | **`In3.Cu` / `In4.Cu`** (`L2`/`L7` solid GND, `L5` power) | Routes `AP_GNSS_UART_RX/TX`, RoT SPI (`EC`/`AP` ↔ `U2`), and high-speed buses cleanly shielded |

**Separate `dfm-compliance-mcp` Annular-Ring Enforcement (Stage A2):** `dfm-compliance-mcp` (`tools/crates/dfm-compliance-mcp/src/rules.rs`) enforces **separate annular-ring floors** under `jlcpcb_pcbway_eurocircuits_hdi`:
- **`min_microvia_annular_ring_mm: 0.050`** for laser `VIPPO` microvias (`0.10 mm` drill / `0.20 mm` pad → `0.050 mm` ring, `0.65` aspect ratio at `0.065 mm` prepreg), and
- **`min_annular_ring_mm: 0.075`** for mechanical core/through vias (`0.20 mm` drill / `0.40 mm` pad → `0.10 mm` ring, `+0.025 mm` margin above the `0.075 mm` rulepack floor).

### 2. Rev A.1 BOM Expansion, Canonical Single Source of Truth, & `U25` `B2` Blob Exception

- **Rev A.1 BOM expansion (`74` lines / `201` placements in `designs/phase4a-carrier/bom.yaml` & `bom.lock.json`):**
  - **Active hardware additions (`F2`):** `U39` (`SN74AUP2G14DCKR`, `U39A` inverting `SW1` → `U10.OE_N` active-LOW with `R20` fail-safe pull-up; `U39B` shifting `3.3 V` `SW3` → `1.8 V` `EC_KILL_SW_MIC_N`), `U40` (`TS3DV642A0RUAR` 12-ch `7.5 GHz` MIPI CSI-2 + `CAM_I2C` switch gated by `SW4`), `U41` (`TPS22918DBVR` switched `VDD_CAM_1V8` eliminating always-on `1V8_AON` feed to `J4`), and `J12` (`B3P-VH(LF)(SN)` `10 A` battery pack connector feeding `VBAT_PACK` → `U6.BAT`).
  - **Murata `U25` internal CBUCK & discrete passives (`F3` + Stage A3):** `L3` (`DFE201612E-2R2M=P2`, `C337893`, `2.2 µH` `1.8 A / 2.4 A` `0806` shielded metal-alloy inductor connecting `U25.SR_VLX` pin 28 → `U25.VIN_LDO` pin 25 per Murata `SP-HY1MW-N` §13 Reference Circuit), `C70` (`4.7 µF` `0603` `VIN_LDO` bypass cap appended to `C7,C70` `C19666`), plus full discrete resistor/capacitor population `R1`–`R49` (`49` pcs) and `C1`–`C70` (`70` pcs).
  - **Pricing calibration (`epf.bom.lock.v1`, `pcba: jlcpcb`):** `74/74` lines priced `@qty=5` (`0` unpriced, `0` bus collisions), `$441.07` (`$441.06615`) amortized/board, `$2,529.71` (`$505.94/bd`) MOQ-1 `BULK`/`TRAY` cash outlay (`$12,031.41` pack-min). `rev-a-release/phone-budget.json` sets `target_unit_usd: 441.07` and `max_unit_usd: 520.0`, with `require_production_debug_lock: false` for Phase `4a` bring-up.
- **Single canonical source of truth (`designs/phase4a-carrier/rev-a-release/`):**
  - `placement-plan.json` places all `201` BOM refdes + `4` plated M3 mounting holes (`MH1`–`MH4`) with real package footprints/courtyards, verified KiCad 9 footprint references (or explicit datasheet land-pattern specs), zero 2D overlaps, `RS1`–`RS4` Kelvin shunts `<= 8 mm` pad-to-pad from `U6`/`U9`/`U5`/`U1` and `U27`/`U28`/`U30`/`U31`, and exact external datum alignment (including `J2` Nano-SIM ↔ `sim_tray` at `(+75.0, +18.0)` closing `F5`).
  - `mechanical-contract.json` is derived directly from `placement-plan.json` (`61` `Keepout3D` boxes in exact 3-field `sculta_meta` v1.0 shape; zero `F5` keepout/CPL divergence).
  - `electrical-intent.json` and `netlist-spec.json` bind all `201` parts using `100%` exact pin numbers/names from all `28` PDF-verified `ComponentTruth` JSONs (`14` Slice `4a-1` + `14` `rev-a-release/`), with unextracted non-bring-up `U1` balls honestly tagged `PRELIMINARY_PINOUT_PENDING_FULL_BSDL`, coherent 2-state isolation across all 5 kill switches (`SW1`–`SW5`), accurate sequencing mechanisms (no false `ec_gpio` on hardware switches), and full `esd_ports` + `exposed_datums` for `dfm-compliance-mcp` (`F9`).
- **Explicit `U25` `brcmfmac43455*` `B2` blob disclosure exception (`ADR-0008`):**
  - `LBEE5HY1MW-230` (`U25`, `tier: O2`, `role: wifi_bt_radio`) requires redistributable CYW43455 firmware (`brcmfmac43455-sdio.bin` + `.clm_blob` in `linux-firmware WHENCE[89]` + Murata/Infineon NVRAM `.txt` / BT `.hcd`). This ADR formally authorizes `brcmfmac43455*` (`max_severity: B2`, `allow_non_redistributable_eula: false`, `dma_capable: false`) strictly isolated over zero-DMA SDIO 3.0 + HCI UART behind physical kill switch `SW2` (`U29`/`U36`/`U37`/`U38`/`U13`/`U33`/`U34`/`U35`). Together with `rk3588_ddr_*` (`B1`, `ADR-0007`), `mali_csffw*` (`B2`, `ADR-0007`), and `eg25g_mdm9207*` (`B2`, `ADR-0006`), `sec-arch-mcp` surfaces all **4** binary blob disclosures with `0` L1 policy errors.
- **Slice `4a-1` archive preserved:** `designs/phase4a-carrier/{phone-budget,mechanical-contract,electrical-intent,datasheet-manifest}.json` and `scripts/check_phase4a_carrier.py` remain untouched (`make phase4a-check` `119/119` passing).

### 3. Unified Layer 4 Blind EE Pre-Fab Sign-Off Checklist (Mandatory Gate Before Copper Release)

Automated Layer 1–3 verification (`scripts/check_phase4a_stage_a.py`, `phone-orch` 6/6 native verifiers, `dfm-compliance-mcp`, KiCad ERC/DRC) is **necessary but not sufficient** to release fabrication gerbers. Ordering physical Phase `4a` Rev A.1 boards is blocked until a human electrical engineer completes and signs off on **every** prerequisite below (merging all `w3` schematic/layout and `w4` bench/silicon prerequisites):

1. **Full 1,253-ball `RK3588S` BSDL / pinmux verification (`FU-009`):** Replace every `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` hookup on `U1` with official Rockchip `RK3588S` BSDL/pinmux ball assignments, verify every power/ground/strapping/boot-mode ball, explicitly confirm **`AN37`/`AN38` = `VSS` (GND)**, and keep `RK3588S2` permanently blocked in BOM/PCBA sourcing.
2. **Full support passives & per-rail decoupling completion:** Populate remaining switching inductors and per-rail bulk/HF decoupling networks not modeled in bring-up control passives — specifically `RK806S-5` (`U5`) `BUCK1`–`BUCK10` inductors/output banks, `BQ25890RTWR` (`U6`) switching inductor + `BTST`/`PMID` capacitors, `RK3588S` (`U1`) per-ball BGA decoupling matrix, `50 Ω` RF matching pads (`pi`/`T`/`L`) on `J9`–`J11`, and any additional USB-C/FPC ESD/common-mode chokes required by final schematic capture.
3. **Solid copper planes, return-path stitching, & EMI shield-can grounding:** Verify unbroken ground reference planes on `L2` (`In1.Cu`) and `L7` (`In6.Cu`), low-impedance power islands on `L5`, `<= 2.0 mm` perimeter stitching via fences around `shield_pmic_power` and `shield_baseband_zone`, strict copper/shield keepout clearance inside `rf_keepout_{lte,wifi,gnss}` (`y ∈ [50.5, 58.5] mm`), and shielded inner-layer routing (`In3.Cu`/`In4.Cu`) for `AP_GNSS_UART_RX/TX` and RoT SPI nets.
4. **Kelvin 4-wire sensing & `U30` `100 ns` I²C hold-time compliance:** Verify symmetric Kelvin differential sense traces (`IN+`/`IN−`) from inner pads of `RS1`–`RS4` (`2 mΩ`, placed `<= 8 mm` pad-to-pad to `U6`/`U9`/`U5`/`U1`) directly to `U27`/`U28`/`U30`/`U31` (`INA232BIDDFR`), and confirm Zephyr `ec_i2c1` driver timing enforces TI's **`>= 100 ns` address-MSB hold time** on **`U30` (`0x4a`, `A0 = SDA`)** per the `INA232` datasheet.
5. **High-speed impedance & length-matching sign-off:** Verify controlled-impedance stackup calculations and intra-/inter-pair skew budgets across both independent LPDDR4X channels (`DRAM_CH0_*` → `U21`, `DRAM_CH1_*` → `U22`: `80 Ω` diff / `40 Ω` SE, `<= 15 ps` skew, `R38`–`R41` `240 Ω ±1%` `ZQ0`/`ZQ1` to `VDD_DDR_VDDQ_0V6`), `100 Ω` MIPI CSI-2 (`U1` ↔ `U40` ↔ `J4`, `<= 10 ps`), `100 Ω` MIPI DSI (`U1` ↔ `J3`, `<= 10 ps`), `90 Ω` USB 3.2 (`U1` ↔ `D1` ↔ `J1`, `<= 5 ps`), `90 Ω` `BB_USB2` (`U1` ↔ `U10` ↔ `U4`), and `50 Ω` coplanar RF launches (`U4`→`J9`, `U25`→`J10`, `U26`→`J11`).
6. **`U29` (`TPS63802DLAR`) low-battery burst transient qualification down to `3.40 V`:** Bench-qualify `VDD_WIFI_VBAT_3V7` (`3.70 V ±2.2%`, `R1 = 301 kΩ` / `R2 = 47 kΩ`, `C2`/`C3 = 2× 22 µF`) under `550 mA` TX bursts down to the `3.40 V` cellular-shed UVLO (`VSYS_NVDC` sagged `~3.23–3.29 V`), confirming `>= 3.20 V` Murata Table 5 minimum, no saturation on `L2` (`0.47 µH`) or `L3` (`2.2 µH` CBUCK inductor on `U25.SR_VLX` → `VIN_LDO` + `C70` `4.7 µF`), and clean `>= 40 µs` monotonic `VBAT` ramp.
7. **`U36./MR` / `U29.PG` `56 ms` residual-`VBAT` corner & kill-switch leakage sign-off:** Verify on-bench that `U29.PG` holds `U36./MR <= 0.40 V` across the `19.4 ms–1.71 s` residual-`VBAT` decay window (specifically testing the `56 ms` rapid kill/re-enable corner with AP `REG_ON` held HIGH), that `U38` (`SN74AUP2G14DCKR`) maintains `>= +70 mV` LOW / `+290 mV` HIGH Schmitt noise margins, and that all 5 kill switches (`SW1`–`SW5`) exhibit `<= 50 µA` total off-state leakage with zero back-powering across `U10`, `U12`/`U19`, `U32`, `U33`/`U34`/`U35`, `U39`, and `U40`.
8. **`EG25-G` (`U4`) LTE `1,200 mA` burst qualification via `RS2` & `U9` loop stability:** Measure worst-case LTE TX burst current across bands B1–B28 at `3:1` VSWR and elevated ambient temperature via `RS2` (`2 mΩ`) + `U28` (`INA232BIDDFR` @ `0x49`), and verify `U9` (`TPS62A06DRLR` + `L1` `0.22 µH`) soft-start inrush (no `HICCUP` trip) and loop phase margin driving `C8`–`C10` (`3× 47 µF`) + `C11` (`470 µF`).
9. **Live distributor PO stock & pricing refresh:** Re-query live distributor availability and pricing before placing purchase orders for `STOCK_CLIFF` and stale offline-mirror SKUs (`U1` `RK3588S` `C7422743` [`36` pcs mirror], `U2` `MIKROE-6559` [`49` pcs], `U21`/`U22` `H9HCNNNCPMMLXR-NEE` [`47` pcs], and single-unit `BULK`/`TRAY` checkout confirmation on `U3` `STM32U575RIT6` and `U4` `EG25GGB-MINIPCIE`).

## Consequences

- **Positive:** Resolves the `FCCSP-1253L` `0.3457 mm` diagonal BGA fanout blocker without sacrificing bare-IC bring-up fidelity; establishes a single canonical Rev A.1 contract spine (`placement-plan.json` → `mechanical-contract.json`, `phone-budget.json`, `electrical-intent.json`, `netlist-spec.json`) verified against all 28 PDF-verified `ComponentTruth` records and 6/6 native Rust verifiers; keeps Slice `4a-1`'s `6L` baseline archive 100% green.
- **Trade-offs:** Bare-PCB prototype unit cost and turnaround increase relative to `6L` standard FR-4 due to `1+N+1` laser drilling and resin-filled copper-capped `VIPPO` (reflected in `rev-a-release/phone-budget.json`'s `$520.00/bd` qty-5 cap).
- **Governance:** Copper fabrication release remains strictly blocked on human EE sign-off of all 9 items in §3; production debug fuse locking (`require_production_debug_lock: true`) and bare `TROPIC01 QFN-32` / OpenTitan IC migration (`FU-007`) remain Phase `4b` gates.
