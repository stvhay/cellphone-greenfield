# Phase 4a Slice `4a-2` Report — Pinout, Openness, `FU-009`/`FU-012` & `epf` M5 BOM Lock

**Date:** `2026-12-21`
**Carrier Bundle:** [`designs/phase4a-carrier/`](./) (`openphone-v1-phase4a-carrier`, `rev-a`)
**Sibling Tool Anchor:** `electronics-part-finder` (`epf @ 8f4f43d`, M5 + M6 merged; read-only) · `sculta-variants @ 5b2639f` (`sculta-2d @ 368b850`)

---

## 1. Upstream Openness Audit (`epf openness sync`, 6 Pinned Repos)

Synced locally via `epf openness sync` into `upstream.sqlite` (`17 MB`, `51,168` driver entries + `277` `linux-firmware` `WHENCE` entries):

| Upstream Repo | Pinned Commit SHA | Indexed Entries |
| :--- | :--- | :---: |
| `linux` | `a3e4404bbb721136a8b0ba045562e1288db9ecf3` | `36,625` |
| `zephyr` | `69b0171c0427674907680d92fcfbca3603b885f9` | `7,502` |
| `u-boot` | `901903cd41243df6d3c0a724cfe50d504e87ec3b` | `3,873` |
| `coreboot` | `9723bb546f0a2bf4a94805b3b2feb87d04895cb4` | `3,096` |
| `linux-firmware` (`WHENCE`) | `69bc1ab24120d05e10f9a223f7ef49a517d0cbf1` | `277` |
| `libcamera` | `9b18b4427c28a51ceb895f92847adc5f60cfbdfd` | `72` |

### Exact `epf openness check --policy open-phone-pragmatic` Query Results

Exact-MPN lookups return `UNKNOWN_OPENNESS` for `9` parts because upstream DT bindings index family/compatible strings rather than orderable package suffixes. Both exact-MPN and family/compatible queries are recorded below verbatim:

| Part / Subsystem | Exact-MPN Query → Verdict | Family / Compatible Query → Verdict (`class`) | Evidence & Policy Notes |
| :--- | :--- | :--- | :--- |
| **`RK3588S`** (`U1`) | `RK3588S` → `PASS` | `rk3588s` → `PASS` (`open_no_blob`) | `linux` `rockchip.yaml` (`3` hits). `ComponentTruth` + `sec-arch-mcp` (`ADR 0007`) explicitly disclose `B1` `rk3588_ddr_*` and `B2` `mali_csffw.bin` (`WHENCE[261]`, `panthor`, `LicenseRef-LICENCE.mali-csffw-vpu`). |
| **`RK806S-5`** (`U5`) | `RK806S-5` → `UNKNOWN_OPENNESS` | `rk806` → `PASS` (`open_no_blob`) | `linux` + `u-boot` (`5` hits: `rockchip,rk806.yaml`, `rk8xx-i2c.c`, `rk8xx-spi.c`, `rk8xx.c`). |
| **`STM32U575RIT6`** (`U3`) | `STM32U575RIT6` → `UNKNOWN_OPENNESS` | `stm32u5` → `FAIL` (`open_no_blob`) | Expected Linux-policy miss: `zephyr@69b0171c` has `10` hits (`st_stm32u5_dma`, `st,stm32u5-rcc`, `st,stm32u5-dma`; `<= O1`). |
| **`BQ25890RTWR`** (`U6`) | `BQ25890RTWR` → `UNKNOWN_OPENNESS` | `bq25890` → `PASS` (`open_no_blob`) | `linux` (`2` hits: `ti,bq25890`, `bq25890_charger.c`); Zephyr `charger_bq2589x.c` needs `bq25890` port. |
| **`FUSB302BMPX`** (`U7`) | `FUSB302BMPX` → `UNKNOWN_OPENNESS` | `fusb302` → `PASS` (`open_no_blob`) | `linux` + `u-boot` (`3` hits: `fcs,fusb302`, `typec_fusb302`). |
| **`ES8316`** (`U8`) | `ES8316` → `PASS` | `es8316` → `PASS` (`open_no_blob`) | `linux` (`3` hits: `everest,es8316.yaml`, `sound/soc/codecs/es8316.c`). |
| **`LBEE5HY1MW-230`** (`U25`, **selected Wi-Fi/BT**) | `LBEE5HY1MW-230` → `UNKNOWN_OPENNESS` | `brcmfmac43455` → `FAIL` (`open_driver_redistributable_blob`) | `brcmfmac` matches SDIO IDs (`0` DT hits). **`WHENCE[89]`** (`lines 3217–3369`) ships generic `brcm/brcmfmac43455-sdio.bin` + `.clm_blob` (`LicenseRef-LICENCE.broadcom-bcm43xx`, `LicenseRef-LICENCE.cypress`, `GPL-2.0-only`); Murata Type 1MW board-specific NVRAM `.txt` calibration and BT `.hcd` firmware come from Murata/Infineon redistributable packages, **not** `WHENCE[89]`. Active, `9,282` pcs DigiKey (`$18.93@1` / `$12.70@1k`). Zero-DMA SDIO+UART behind `kill_sw_wifi`. |
| **`WL1837MODGIMOCT`** *(alt Wi-Fi/BT)* | `WL1837MODGIMOCT` → `UNKNOWN_OPENNESS` | `wl1837` → `PASS` (`open_no_blob`) | `linux` (`5` hits: `ti,wl1837`, `ti,wl1837-st`, `wlcore/sdio.c`, `hci_ll.c`) + `WHENCE[93]` (`468` pcs DigiKey `$51.21@1`; different footprint). |
| *Ruled out:* `AP6275S` / `LBEE5KL1DX-883` | Rejected | — | `AP6275S` (`bcm43752`) has `0` hits in `WHENCE` and `0` DigiKey stock; `LBEE5KL1DX-883` is `obsolete` on DigiKey. |
| **`MAX-M10S-00B`** (`U26`, **selected GNSS**) | `MAX-M10S-00B` → `UNKNOWN_OPENNESS` | `u-blox,neo-8` → `PASS` (`open_no_blob`); `u-blox,m10` → `FAIL` (`open_no_blob`) | Pinned Linux binding `Documentation/devicetree/bindings/gnss/u-blox,neo-6m.yaml` covers `u-blox,neo-6m`/`neo-8`/`neo-m8`/`neo-m9` (`u-blox,m10` is **not** in Linux YAML, though `zephyr` has `dts/bindings/gnss/u-blox,m10.yaml`). `MAX-M10S-00B` uses standard NMEA/UBX UART (`<= O1`). True dual-source (`16,776` DigiKey + `205` JLCPCB `C4153167`). Alt: `LC76GABMD` (`4,481` DigiKey + `363` JLCPCB). |
| **`INA232BIDDFR`** (`U27`, `U28`, `U30`, `U31`) | `INA232BIDDFR` → `UNKNOWN_OPENNESS` | `ina232` / `ti,ina232` → `PASS` (`open_no_blob`) | `linux` + `zephyr` (`3` hits: `Documentation/devicetree/bindings/hwmon/ti,ina2xx.yaml`, `dts/bindings/sensor/ti,ina232.yaml`, `drivers/sensor/ti/ina2xx/ina230.c`). Native `1.8 V` I²C (`VS = 1.7–5.5 V`, `VIH_min = 0.9 V`). |
| **`IMX219`** *(camera module on `J4`)* | `IMX219` → `PASS` | `imx219` → `PASS` (`open_no_blob`) | `linux` + `libcamera` + `zephyr` (`6` hits: `sony,imx219.yaml`, `drivers/media/i2c/imx219.c`, `ipa/rkisp1/data/imx219.yaml`). |

---

## 2. `FU-009` Resolution — `RK3588S` vs `RK3588S2` Hardware Short Hazard Removed

- **Finding:** Although both `RK3588S` (`C7422743`, `36` pcs JLCPCB mirror) and `RK3588S2` (`C55160500`, `157` pcs) share `FCCSP-1253L(17x17)`, **they are NOT drop-in pin-compatible**:
  - `RK3588S` has `2×` MIPI D/C-PHY + `1×` D-PHY CSI RX; balls **`AN37`/`AN38` are `VSS` (GND)**.
  - `RK3588S2` has `1×` MIPI D/C-PHY + `2×` D-PHY CSI RX; balls **`AN37`/`AN38` are reassigned to `MIPI_CSI0_CLK1P` / `MIPI_CSI0_CLK1N`** (confirmed by Rockchip `RKAN18058`). Dropping `RK3588S2` onto an `RK3588S` layout shorts camera clock lines directly to ground.
- **Action taken:** Removed `RK3588S2` from `RK3588S` `pin_compatible_alternates` in [`scripts/export_phase4a_parts.py`](../../scripts/export_phase4a_parts.py), regenerated [`parts/rk3588s.part-record.json`](parts/rk3588s.part-record.json) (`c7640b57...`), updated [`truths/rk3588s.component-truth.json`](truths/rk3588s.component-truth.json) (`d17d8b60...`) and `electrical-intent.json`, and enforced a permanent guard in [`scripts/check_phase4a_bom.py`](../../scripts/check_phase4a_bom.py).
- **Remaining:** Refresh live stock pre-PO (mirror rows are stale) and continue monitoring `NXP i.MX95` `neoisp` (`ADR 0007`). Full 1,253-ball `RK3588S` BSDL/pinmux CSV export remains tied to Slice `4a-4` schematic symbol generation.

---

## 3. `FU-012` & Hardware Review Resolutions (Voltage Corners, Isolation, Shunts, Metadata)

All five P1 hardware defects found during the independent Slice `4a-2` review are fixed directly in [`bom.yaml`](bom.yaml) for Slice `4a-4` schematic capture:

### 3.1 Wi-Fi/BT (`U25` `LBEE5HY1MW-230`) — Buck-Boost `VBAT`, Cascaded `TPS3808` + Schmitt Sequencing, & Bounded Shutdown Order

Murata Type 1MW Table 5 & §10 specify **`VBAT` operating range `3.2–4.2 V`** (4.8 V is absolute max), `>= 40 µs` `VBAT` rise time, prohibit `VIO` preceding `VBAT`, and require `WL_REG_ON`/`BT_REG_ON` to remain LOW for at least **two sleep-clock cycles (`~61 µs`)** after both supplies reach `90%`.

- **Buck-boost `U29` (`TPS63802DLAR` + `L2` `MWTC201610SR47MT` `0.47 µH`):** Regulates `VSYS_NVDC` (`1.3–5.5 V` operating, `> 1.8 V` startup per `SLVSEU9D §8.3`, `Tramp = 224 µs` typ `>> 40 µs`, pre-biased startup supported per `§9.3.5`) → **`VDD_WIFI_VBAT_3V7 = 3.70 V ±2.2%`** (`3.619–3.781 V`; `MODE = 1V8_AON` forced-PWM for `VFB = 500 mV ±1%` per `SLVSEU9D §8.5`, `±0.5%` FB divider, `C_VBAT <= 47 µF`, `10 kΩ` output bleeder → `τ = 470 ms`, **`~1.71 s`** [`1.707 s`] to `< 0.10 V` after True Shutdown). `U29.EN` uses its Precise Device Enable RC network (`SLVSEU9D §9.3.2`: **`49.9 kΩ ±1%`** + **`470 nF` `25 V` X7R `±10%`**, bounded **`C_eff ∈ [340 nF, 595 nF]`**, `Ilkg <= 0.2 µA`), holding `U29` actively regulating for **`8.77–19.4 ms`** after `kill_sw_wifi` goes LOW (`t_on(max) = 31.6 ms` from `0 V` at `1.746 V`).
  - **High adapter corner (`VSYS = 4.50 V`):** `VOUT <= 3.781 V <= 4.20 V` (**`+419 mV` margin** below Murata Table 5 max).
  - **Loaded low corner (`550 mA` burst, `15 mV` PCB):** `3.619 − 0.015 = 3.604 V >= 3.20 V` (**`+404 mV` margin**).
  - **Low-battery qualification note:** TI's `2 A @ 2.3 V` figure is specified for `3.3 V` output; bench-qualify `3.7 V / 550 mA` load transient down to `3.40 V` UVLO (`I_L_avg ~ 0.72 A << 4.0 A IPK_min`) in Phase `4a`.
  - **Net `U5`/`VSYS_NVDC` impact:** Keeps `U25.VBAT` off `U5` `BUCK4` (`VDD_3V3_IO`), removing `150 / 550 mA` (`0.495 / 1.815 W`) from `RK806S-5` and freeing `VDD_3V3_IO` headroom for `U17` (`MAX-M10S` `3.3 V`).
- **Cascaded supervisors (`U36` + `U37`, `SBVS050N Fig. 7-3`) + `U29.PG` restart interlock + dual Schmitt inverter (`U38`) + staggered `U13` (`C_VIO <= 4.7 µF`):**
  - **`U36` (`TPS3808G01DBVR`):** `VDD = 1V8_AON` (`1.746–1.854 V` inside `1.70–6.5 V` over `-40..+125 °C`), `CT = OPEN` (**guaranteed `t_d1 = 12–28 ms`**), **`/MR` wired-AND interlock:** `kill_sw_wifi` drives `U36./MR` through a **`10 kΩ ±1%` series resistor** tied directly to open-drain **`U29.PG`** (`SLVSEU9D §9.3.10` & `Table 9-1 p.13`: guaranteed `LOW <= 0.40 V @ 1 mA` whenever `EN = LOW` and `VI > UVLO_F = 1.29 V`, regardless of residual `VBAT`; releases `HIGH Z` only when `EN = HIGH` and `VO > 0.95 × target-VO`). Against `SBVS050N §6.5` (`R_MR >= 70 kΩ` min, `VIL = 0.524 V`, `VIH = 1.298 V`): killed (`0 V`) gives `V_MR(max) = 0.234 V` (`+290 mV` margin); `SW2 = HIGH` with `U29.PG = LOW` sinks `<= 0.214 mA << 1.0 mA` → `V_MR(max) <= 0.40 V` (`+124 mV` margin); both high (`Ilkg <= 0.2 µA`) gives `V_MR(min) = 1.744 V` (`+446 mV` margin). `SENSE` independently monitors `VDD_WIFI_VBAT_3V7` via `±0.5%` divider (`VIT_nom = 3.330 V`: `VIT-(min) = 3.235 V > 3.20 V`, `VIT+(max) = 3.529 V < 3.604 V`). Open-drain `/RESET` uses a **`20 kΩ ±1%`** pull-up to `1V8_AON` (`IOL_peak <= 0.306 mA < 0.40 mA` incl. `R_MR`), driving `U37./MR` directly and **`U13.ON` via a `10 kΩ / 1 nF` RC** (`~12.8 µs` turn-off stagger).
  - **`U13` (`TPS22918DBVR`):** `CT = 1000 pF` (`0.96 ms` typ per Table 2 / `1.04 ms` per Eq. 3), **`RPD <= 60 Ω` max** at `1.8 V / -40..+105 °C` (`SLVSD76C §6.5`), and **bounded `C_VIO <= 4.7 µF` max** (`τ_max = 282 µs` → `< 0.10 V` in `<= 0.82 ms` and **`< 0.05 V` in `<= 1.02 ms`** even at `0 mA` load) gating `1V8_AON` → `VDD_WIFI_VIO_1V8` (`U25.VIO`).
  - **`U37` (`TPS3808G18DBVR`):** `VDD = 1V8_AON`, `/MR = U36./RESET`, `CT = OPEN` (**guaranteed `t_d2 = 12–28 ms`**, `>= 196×` Murata's `~61 µs` two-sleep-clock delay), `SENSE` monitors `VDD_WIFI_VIO_1V8` directly (`VIT_nom = 1.67 V`: `VIT-(min) = 1.645 V > 1.620 V`; `VIT+(max) = 1.733 V @85 °C / 1.737 V @125 °C < 1.7394 V`). Open-drain `/RESET` uses a **`20 kΩ ±1%`** pull-up to `1V8_AON` and drives **only `U38A.A`** (`I_leak <= 0.3 µA TPS3808 + 0.5 µA U38 = 0.8 µA`; `VOH_min = 1.730 V`, `IOL_max = 0.094 mA`).
  - **`U38` (`SN74AUP2G14DCKR`, dual Schmitt-trigger inverter, `VCC = 1V8_AON`):** Eliminates all slow-CMOS `dt/dv` hazards (`0.8–3.6 V`, `Ioff`, zero `dt/dv` limit, `VT-(min) = 0.47 V > 0.40 V` `TPS3808 VOL_max` with `>= +70 mV` LOW margin, `VOH_min = 1.730 V >> 1.44 V VT+` with `+290 mV` HIGH margin). **`U38A.Y`** (`WIFI_ISO_nEN`) drives `U33/U34./EN` (`TMUX1574PWR`, Fail-Safe Logic, powered from `VDD_WIFI_VIO_1V8`); **`U38B.Y`** (`WIFI_UART_OE`) drives **`U35.OE`** (`TXU0204PWR`, `VCCB = VDD_WIFI_VIO_1V8`) with sharp push-pull edges. SDIO pull-ups tie to `VDD_WIFI_VIO_1V8`, and **module-side `10 kΩ` pull-downs** discharge `U25.WL_REG_ON`/`BT_REG_ON` to `< 0.2 V` in `<= 1 µs`.
- **Four verified operating cases (incl. residual-`VBAT` rapid re-enable):**
  1. **Cold start (`kill LOW > 2 s`):** While `1V8_AON` rises or `kill_sw_wifi = LOW`, `U36./MR <= 0.234 V`, `U13 = OFF`, `U37./RESET = LOW`, `U38A.Y = HIGH` (`U33/U34` OPEN), `U38B.Y = LOW` (`U35` Hi-Z), and `10 kΩ` pull-downs hold `WL_REG_ON`/`BT_REG_ON = 0 V`. On enable, `U29.EN` recharges (`<= 31.6 ms`), `U29` ramps `VBAT` (`Tramp = 224 µs` typ `>= 40 µs`), `U29.PG` releases at `> 95%`, `U36` verifies `VBAT >= 3.529 V` + `t_d1 = 12–28 ms` before enabling `U13`; `VIO` ramps (`0.96 ms` typ); only after `VIO >= 1.737 V` + `t_d2 = 12–28 ms` do `U38A.Y` and `U38B.Y` snap cleanly to release `U33/U34` and `U35`.
  2. **Burst-load & zero-load shutdown (`REG_ON <= 1 µs → U13 OFF ~13 µs → VIO < 0.05 V <= 1.02 ms → U29 OFF >= 8.77 ms`):** Pulling `kill_sw_wifi` LOW asserts `U36./MR` (`150 ns` typ), immediately driving `U37./RESET` LOW → `U38A/B` open `U33/U34` and tri-state `U35` while `10 kΩ` pull-downs drop `REG_ON` in `<= 1 µs`. `U13` turns off `~12.8 µs` later (`+ t_OFF = 2 µs` typ), discharging `C_VIO <= 4.7 µF` through `RPD <= 60 Ω` to `< 0.05 V` in `<= 1.02 ms` at `0 mA` (even faster under load). Meanwhile `U29.EN` RC hold-off keeps `VDD_WIFI_VBAT_3V7 >= 3.604 V` actively regulated for **`8.77–19.4 ms`** (`> 8×` `VIO` discharge, independent of `0–550 mA` burst load); after `t_hold`, `U29` enters True Shutdown (`ISD <= 600 nA`) and the `10 kΩ` bleeder decays `C_VBAT <= 47 µF` (`τ = 470 ms`) to `< 0.10 V` in **`~1.71 s`**.
  3. **Rapid kill / re-enable with AP `REG_ON` held HIGH (both `1 µs–8.77 ms` AND `19.4 ms–1.71 s` residual-`VBAT` windows, incl. `56 ms` kill corner):** For `kill LOW < 8.77 ms`, `U29` never stops regulating and `U36`/`U37` still enforce full isolation plus `t_d1`/`t_d2`. In the **`56 ms` residual-`VBAT` corner** (where `U29` entered shutdown at `15–19.4 ms`, `VBAT` remains at `3.432 V`, and `EN` sits at `0.243 V`), **`U29.PG` stays actively `LOW <= 0.40 V` (`Table 9-1`), holding `U36./MR` asserted** until `U29.EN` crosses `VTHR;EN`, `U29` restarts into pre-biased `VBAT` (`§9.3.5`), and `VO` passes `95%` (`> 3.44–3.52 V`). Only *then* do `U36` (`t_d1 = 12–28 ms`) → `U13` (`0.96 ms`) → `U37` (`t_d2 = 12–28 ms`) → `U38A/B` release `REG_ON` — eliminating the `25.1 ms` vs `25.35 ms` race completely.
  4. **Low-battery down to `3.40 V` cellular-shed UVLO:** At `VBAT_SENSE = 3.40 V` (`VSYS` sagged to `~3.23–3.29 V`), `TPS63802` operates in buck-boost/boost mode (`UVLO_fall = 1.29 V` max), maintaining `VDD_WIFI_VBAT_3V7 >= 3.604 V` loaded (`+404 mV` above `3.20 V`, `+75 mV` above `U36` `VIT+(max) = 3.529 V`).

### 3.2 All Five Load Switches Rebudgeted at Worst-Case `-40..+85 °C` `RON`

TI `TPS22918` Rev C specifies **`RON_max = 71 mΩ` @ `3.3 V`, `75 mΩ` @ `2.5 V` (conservatively applied at `2.8 V`), and `79 mΩ` @ `1.8 V`** through `85 °C`. `U16` (`1.2 V`, `300 mA`) is upgraded to **`TPS22975DSGR`** (`VBIAS = VDD_3V3_IO`; `RON_max = 27 mΩ` @ `1.2 V / -40..+85 °C` uses datasheet `VBIAS = 2.5 V` as a conservative proxy, `29 mΩ` @ `105 °C`). The failing GNSS `1.8 V ±2%` option is **removed**; `U26` is **`3.3 V`-only** with `U32` isolation.

| Switch | Part | Rail / Load | Upstream `V_min` | Worst-Case `RON` (`85 °C`) | `I × RON` + PCB Drop | `V_out(min)` vs Target | Margin |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`U13`** | `TPS22918DBVR` | `VDD_WIFI_VIO_1V8` (`20 mA`) | `1.746 V` (`1V8_AON ±3%`) | `79 mΩ` | `1.6 mV` + `5.0 mV` | `1.7394 V >= 1.620 V` | **`+119.4 mV`** |
| **`U14`** | `TPS22918DBVR` | `VDD_MIC_1V8` (`40 mA`) | `1.746 V` (`1V8_AON ±3%`) | `79 mΩ` | `3.2 mV` + `5.0 mV` | `1.7378 V >= 1.710 V` (`±5%`) | **`+27.8 mV`** |
| **`U15`** | `TPS22918DBVR` | `VDD_CAM_2V8` (`350 mA`) | `2.716 V` (`2.8 V ±3%`) | `75 mΩ` *(2.5 V cons.)* | `26.3 mV` + `10.0 mV` | `2.6798 V >= 2.660 V` (`±5%`) | **`+19.8 mV`** |
| **`U16`** | **`TPS22975DSGR`** | `VDD_CAM_1V2` (`300 mA`) | `1.164 V` (`1.2 V ±3%`) | **`27 mΩ`** *(VBIAS=2.5 V proxy; 29 mΩ @105 °C)* | `8.1 mV` + `10.0 mV` | **`1.1459 V >= 1.140 V`** (`±5%`) | **`+5.9 mV`** *(+5.3 mV @105 °C)* |
| **`U17`** | `TPS22918DBVR` | `VDD_GNSS_3V3` (`120 mA`) | `3.201 V` (`VDD_3V3_IO ±3%`) | `71 mΩ` | `8.5 mV` + `10.0 mV` | **`3.1825 V >= 2.700 V`** (`3.3 V` mode) | **`+482.5 mV`** |

On `U26` (`MAX-M10S-00B`), `VIO_SEL = OPEN` (`3.3 V` I/O range `2.70–3.60 V`), tying both `VCC` and `V_IO` to `VDD_GNSS_3V3` so `V_IO <= VCC + 0.3 V` holds by construction; **`U32`** (`TXU0204PWR`, `OE = kill_sw_gnss`) translates `3.3 V ↔ 1.8 V` AP UART/nRST/1PPS with zero back-powering.

### 3.3 Native `1.8 V` Telemetry (`4× INA232BIDDFR`) & `2 mΩ` Shunt IR-Drop Budget (`<= 3%`)

Replacing `INA3221AIRGVR` + `INA226AIDGSR` (`VS >= 2.7 V`, `VIH >= 0.7 × VS >= 1.89 V`, incompatible with `1.8 V` `ec_i2c1`) with **`4× INA232BIDDFR`** (`VS = 1.7–5.5 V` on `1V8_AON`, `VIH_min = 0.9 V`, unique addresses `0x48` [`A0=GND`], `0x49` [`VS`], `0x4a` [`SDA` — note TI datasheet requires an additional **`100 ns`** address-MSB hold time when `A0` is strapped to `SDA`], `0x4b` [`SCL`], alongside `U6` at `0x6a`) gives native `1.8 V` I²C compatibility and mainline Linux/Zephyr `ti,ina232` drivers.

Replacing `10 mΩ` shunts with **`RS1–RS4` = `RLM12FTCMR002`** (`2 mΩ ±1% 1 W 1206`, alt `HoLLR2512-3W-2mR-1%` `3 W 2512`) keeps every monitored rail comfortably under the `3%` IR-drop contract. With `INA232` `ADCRANGE=1` (`±20.48 mV`, `0.625 µV/LSB`), telemetry resolution is **`0.3125 mA/LSB`** (`±10.24 A` full-scale).

| Shunt / Monitor | Rail (`V_nom`, `I_burst`) | Shunt Drop (`2 mΩ`) | Allowed PCB `R` (Drop) | Total Drop (`%` vs `<= 3%`) | Power (`<< 1 W`) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `RS1` / `U27` (`0x48`) | `VSYS_NVDC` (`3.90 V`, `4.8 A`) | `9.6 mV` (`0.25%`) | `13.0 mΩ` (`62.4 mV`) | `72.0 mV` (`1.85%`) | `46.1 mW` |
| `RS2` / `U28` (`0x49`) | `VCC_3V3_BB` (`3.30 V`, `1.2 A`) | `2.4 mV` (`0.07%`) | `13.0 mΩ` (`15.6 mV`) | `18.0 mV` (`0.55%`, `58.5 mΩ <= 67.5 mΩ` path) | `2.9 mW` |
| `RS3` / `U30` (`0x4a`) | `VDD_CPU_BIG_0V85` (`0.85 V`, `3.0 A`) | `6.0 mV` (`0.71%`) | `4.5 mΩ` (`13.5 mV`) | `19.5 mV` (`2.29%`) | `18.0 mW` |
| `RS4` / `U31` (`0x4b`) | `VDD_LOGIC_0V75` (`0.75 V`, `2.6 A`) | `5.2 mV` (`0.69%`) | `4.5 mΩ` (`11.7 mV`) | `16.9 mV` (`2.25%`) | `13.5 mW` |

### 3.4 Metadata & Connector Reconciliation

- **`U21, U22` (`H9HCNNNCPMMLXR-NEE`, LPDDR4X):** `io_voltage_v` corrected from `1.8` to **`0.6`** (`VDDQ = 0.6 V`, `VDD2 = 1.1 V`, `VDD1 = 1.8 V`). Both Hynix `H9HCNNNCPMMLXR-NEE` and CXMT `CXDB5CCBM-MA-A` are confirmed `4 GB` `200-ball FBGA`.
- **SMA jacks refdes:** Renamed `J5, J6, J7` → **`J9, J10, J11`** (`BWSMA-KE-Z001`, `C496549`) to eliminate collision with Slice `4a-1` `electrical-intent.json` bench headers (`J5` Wi-Fi, `J6` mic, `J7` GNSS). Guarded in [`scripts/check_phase4a_bom.py`](../../scripts/check_phase4a_bom.py).

---

## 4. `epf` M5 BOM & `5 / 100` Build Ladder (`bom.yaml` / `bom.lock.json`)

- **Files:** [`bom.yaml`](bom.yaml) (`44` lines / **`77` placements/board**), [`constraints.yaml`](constraints.yaml) (`ec_i2c1`, `ec_i2c3`, `ap_i2c3` @ `1.8 V ±10%`), [`bom.lock.json`](bom.lock.json) (`epf.bom.lock.v1`, deterministic diff `has_changes: false`, zero concrete local-home path leaks).
- **Bus checks:** `0` `I2C_ADDRESS_COLLISION` (`0x6a`, `0x48`, `0x49`, `0x4a`, `0x4b`, `0x22`, `0x11`), `0` `IO_VOLTAGE_DOMAIN_MISMATCH`.
- **Pricing summary (`pcba: jlcpcb`):**

| Build Qty | Priced Lines | Amortized / Board | `epf` Cash Outlay (pack-min) | Feeder Fees | Notes |
| :---: | :---: | :---: | :---: | :---: | :--- |
| **`5`** | **`44 / 44`** | **`$437.02`** | `$11,962.42` *(pack-min)* / **`$2,460.72` (`$492.14/bd`) MOQ-1 (`BULK`/`TRAY`)** | `$114.00` *(line-counted; `35` unique extended SKUs = `$105.00`)* | `MOQ_PENALTY` on `U3` (`ord=160` `BULK`, `155` excess) & `U4` (`ord=100` `TRAY`, `95` excess) inflate `epf` pack-min outlay; cached DigiKey offers for `U3` (`497-STM32U575RIT6-ND`, `BULK`, `moq=1`, `order_multiple=160`, `$11.81@5` = `$59.05`) and `U4` (`2958-EG25GGB-MINIPCIE-ND`, `TRAY`, `moq=1`, `order_multiple=100`, `$113.87@5` = `$569.35`) yield `$2,460.72` (`$2,451.72` / `$490.34/bd` deduplicating the `$9.00` repeated `INA232BIDDFR` line feeder fee), conditional on single-unit checkout confirmation. |
| **`100`** | `41 / 44` | `$184.74` *(partial)* | `$19,059.32` *(excl. 3 cliffs)* | `$111.00` *(34 unique SKUs = `$102.00`)* | **`STOCK_CLIFF` flagged on `U1`** (`RK3588S`: `36` pcs), **`U2`** (`MIKROE-6559`: `49` pcs, `FU-007`), and **`U21,U22`** (`H9HCNNNCPMMLXR-NEE`: `47` pcs vs `200` needed). |

- **Honest `epf` flags (`bom.lock.json`):** `MISSING_ECAD: 44` (symbols/footprints arrive in Slice `4a-4`), `SINGLE_SOURCE: 38`, `STALE_COMMERCIAL_DATA: 40` (offline JLCPCB mirror snapshot), `LONG_LEAD_TIME: 4`, `MOQ_PENALTY: 2`, `STOCK_CLIFF: 3`, `UNKNOWN_OPENNESS: 42` (expected until `FU-001` bridge links `ComponentTruth` / manual overrides into `epf`'s KB).
- **`FU-001` status:** `electronics-part-finder` merged M5 and M6 at `8f4f43d`; reciprocal bridge (`docs/epf-handoff-contract.md`, Migration v4) is now unblocked as a standalone follow-up change in `epf`.

---

## 5. Rev A.1 Expansion Addendum (Phase 4a Stage A1: `F2`/`F3` Parts & `rev-a-release/` Truth Pack)

**Revision:** `rev-a` → **`rev-a.1`** (`bom.yaml` SHA-256 `71a7e303c906...`, `bom.lock.json` `epf.bom.lock.v1`)
**Line / Placement Delta:** `44` lines / `77` placements → **`74` lines / `201` placements** (`+30` lines, `+124` placements; Stage A1 added `+29` lines / `+122` placements, Stage A3 added `+1` line / `+2` placements for `U25` internal CBUCK `L3` + `C70`), preserving all 44 original Slice `4a-2` lines and the `FU-009` `RK3588S2` hardware exclusion.

### 5.1 User-Approved `F2` Hardware Additions (`+4` placements, `+2` new lines)

| RefDes | MPN (LCSC) | Package | Purpose |
| :--- | :--- | :--- | :--- |
| **`U39`** *(joined with `U38`)* | `SN74AUP2G14DCKR` (`C139318`) | `SC-70-6` | **`U39A`** inverts `SW1` (`kill_sw_cell`) → `CELL_USB_nOE` (`U10.OE_N`, active-LOW, `R20 = 10 kΩ` pull-up to `1V8_AON` for fail-safe Hi-Z) for coherent `U9.EN` / `U10.OE_N` polarity. **`U39B`** receives `SW3` (`kill_sw_mic_3v3` `3.3 V`, safe via `3.6 V`-tolerant `Ioff` input at `VCC = 1V8_AON`) → `1.8 V` `EC_KILL_SW_MIC_N` to `U3` EC. |
| **`U40`** | `TS3DV642A0RUAR` (`C157482`) | `WFQFN-42-EP(3.5x9)` | 12-ch `7.5 GHz` bidirectional MIPI CSI-2 + `CAM_I2C` switch (`VCC = VDD_3V3_IO`, `EN` active-HIGH `VIH >= 1.4 V` driven by `SW4` `kill_sw_cam`, `SEL1/SEL2` tied LOW via `R29/R30 = 10 kΩ` for Port A, Hi-Z `ICC_PD <= 6 µA` when `EN = LOW`, `Ioff` powered-off protection). |
| **`U41`** *(joined with `U13/14/15/17`)* | `TPS22918DBVR` (`C131941`) | `SOT-23-6` | Dedicated `VDD_CAM_1V8` load switch (`1V8_AON` → `VDD_CAM_1V8` for `J4`, `ON = kill_sw_cam`), eliminating always-on `1V8_AON` feed to `J4`. |
| **`J12`** | `B3P-VH(LF)(SN)` (`C160316`) | `Through-Hole,P=3.96mm` | JST 3-pin `3.96 mm` `10 A` battery header (`VBAT`, `BAT_NTC`, `GND`) for `U6` (`BQ25890RTWR`), `> 2×` margin above `4.8 A` simultaneous burst. |

### 5.2 Stocked JLCPCB Discrete Passives (`F3`: `+28` lines, `+120` placements — `L3`, `R1..R49`, `C1..C70`)

Every discrete inductor (`L3`), resistor (`16` lines / `49` placements), and capacitor (`11` lines / `70` placements) was queried read-only from `jlcpcb.sqlite` with `stock_qty > 500` (prioritizing JLCPCB `basic` parts to minimize feeder fees):

- **`U25` (`LBEE5HY1MW-230`, Murata `SP-HY1MW-N` §13 Reference Circuit internal CBUCK):**
  - **`L3 = 2.2 µH ±20%`** (`DFE201612E-2R2M=P2`, Murata Electronics, `C337893`, `0806` shielded metal-alloy, `1.8 A` RMS / `2.4 A` sat, `116 mΩ` DCR, `35,609` pcs mirror stock; alt `WPN201610H2R2MT` `C97005`) connecting `U25.SR_VLX` (pin 28) → `U25.VIN_LDO` (pin 25).
  - **`C70 = 4.7 µF 16 V X5R ±10%`** (`CL10A475KO8NNNC`, `C19666`, `0603` JLCPCB basic, appended to `C7,C70` line) bypassing `U25.VIN_LDO` (pin 25) to `GND`.

- **`U29` (`TPS63802DLAR`, `SLVSEU9D` `VFB = 0.500 V ±1%` forced-PWM, `IFB <= 100 nA`, `R2 <= 100 kΩ`):**
  - **`R1 = 301 kΩ ±0.1%`** (`RE0402BRE07301KL`, `C2936623`, 0402) / **`R2 = 47 kΩ ±0.1%`** (`RT0402BRD0747KL`, `C728561`, 0402):
    - `VOUT_nom = 0.500 × (1 + 301 / 47) = 3.7021 V` (**`+0.057%`** vs `3.700 V`, well inside `3.70 V ±0.5%`).
    - Worst-case DC corners (`±1%` `VFB`, `±0.1%` resistors, `+100 nA × 301 kΩ = +30.1 mV` `IFB`): **`VOUT_min = 3.6588 V`** (`>= 3.619 V` with `+39.8 mV` ripple/load headroom) and **`VOUT_max = 3.7757 V`** (`<= 3.781 V` inside `±2.2%`, `424 mV` below Murata's `4.20 V` ceiling).
  - **`R3 = 49.9 kΩ ±1%`** (`C137969`) + **`C1 = 470 nF 25 V X7R ±10%`** (`C1623`, basic): `U29.EN` hold-off RC (`t_hold = 8.77–19.4 ms`, `t_on(max) = 31.6 ms`).
  - **`R4 = 10 kΩ ±1%`** (`C25744`, basic): `VDD_WIFI_VBAT_3V7` bleeder (`τ = 470 ms` → `~1.71 s` to `< 0.10 V`); **`C2, C3 = 2× 22 µF 25 V X5R`** (`C45783`, basic, `C_VBAT = 44 µF <= 47 µF` per `SLVSEU9D §10.2.2.3`); **`C4 = 10 µF 10 V X5R`** (`C19702`, basic) `VIN` input bypass.
- **`U36` (`TPS3808G01DBVR`, `SBVS050N` `VIT = 0.405 V ±2%` `-40..+125 °C`, `VHYS <= 3%`, `ISENSE = ±25 nA`):**
  - **`R7 = 130 kΩ ±0.1%`** (`RT0402BRD07130KL`, `C852515`, 0402) / **`R8 = 18 kΩ ±0.1%`** (`RT0402BRD0718KL`, `C852579`, 0402):
    - **`VIT_nom = 0.405 × (1 + 130 / 18) = 3.3300 V` exact** (`ISENSE` error `±3.25 mV`).
    - Worst-case corners: **`VIT-(min) = 3.2544 V > 3.200 V`** (`+54.4 mV` margin) and **`VIT+(max) = 3.5079 V < 3.604 V`** (`+96.1 mV` margin below loaded `U29` low corner).
  - **`R5 = 10 kΩ`** (`C25744`) `SW2 → U36./MR` wired-AND series resistor; **`R6, R9 = 2× 20 kΩ`** (`C25765`, basic) open-drain `/RESET` pull-ups for `U36` and `U37`.
- **`U13` (`TPS22918DBVR`) & Wi-Fi/Isolator/Kill-Switch Passives:** `R10 = 10 kΩ` + `C5 = 1 nF C0G` (`C76947`) stagger RC, `C6 = 1 nF C0G` `CT`, `C7 = 4.7 µF` (`C19666`, basic) `C_VIO <= 4.7 µF`; `R11–R12 = 2× 10 kΩ` `WL_REG_ON`/`BT_REG_ON` pull-downs, `R13–R17 = 5× 10 kΩ` SDIO pull-ups, `R18–R19 = 2× 10 kΩ` `U33/U34.SEL` pull-downs; `R20 = 10 kΩ` `U10.OE_N` fail-safe pull-up, `R21–R23 = 3× 10 kΩ` `U11.OE`/`U20.OE`/`U18.B` pull-downs, `R24–R28 = 5× 10 kΩ` `SW1–SW5` pull-downs, `R29–R30 = 2× 10 kΩ` `U40.SEL1`/`SEL2` pull-downs.
- **PMIC, Charger, DRAM, I²C, Clocks & Decoupling:**
  - `U5` (`RK806S-5`, `0.500 V` ref): `FB6` `R31 = 464 kΩ` (`C25789`) / `R32 = 100 kΩ` (`C25741`, basic) → `2.820 V` (`+0.71%` inside `2.80 V ±3%`, `+20 mV` extra `U15` headroom); `FB9` `R33 = 140 kΩ` (`C114151`) / `R34 = 100 kΩ` → `1.200 V` exact.
  - `U9`/`U4`: `C8–C10 = 3× 47 µF` (`C16780`, basic) + `C11 = 470 µF 10 V` (`C335982`).
  - `U6` (`BQ25890RTWR`): `TS` JEITA bias divider `R35 = 5.23 kΩ` (`C2933105`) / `R36 = 30.1 kΩ` (`C2998131`) for `10 kΩ` `103AT` NTC on `J12`, `ILIM` `R37 = 120 Ω` (`C25079`, basic; `355 / 120 = 2.96 A <= 3.0 A`), `C68–C69 = 2× 10 µF` (`C19702`).
  - `U21`/`U22` LPDDR4X: `R38–R41 = 4× 240 Ω ±1%` (`C114755`) `ZQ0`/`ZQ1` calibration resistors to `VDDQ` (`0.6 V`).
  - I²C pull-ups: `R42–R47 = 6× 2.2 kΩ` (`C25879`, basic) for `ec_i2c1`/`ec_i2c3`/`ap_i2c3`; `R48–R49 = 2× 4.7 kΩ` (`C25900`, basic) for `CAM_I2C`.
  - Crystals: `C12–C13 = 2× 18 pF C0G` (`C1549`, basic) for `Y1` (`24 MHz`, `12 pF`); `C14–C15 = 2× 22 pF C0G` (`C1555`, basic) for `Y2` (`32.768 kHz`, `12.5 pF`).
  - Decoupling: `C16–C63 = 48× 100 nF 50 V X7R` 0402 (`C307331`, basic) across every active IC (`U1`, `U3–U41`) + `C64–C67 = 4× 1 µF 25 V X5R` 0402 (`C52923`, basic) for `U23.VDDi`, `U16.VIN`, `U6.REGN`, and `U26.VCC`.

### 5.3 Rev A.1 Pricing Delta (`bom.lock.json`, `pcba: jlcpcb`)

| Metric (`qty=5`) | Slice `4a-2` (`rev-a`, `44` lines / `77` parts) | Stage A3 (`rev-a.1`, `74` lines / `201` parts) | Delta |
| :--- | :---: | :---: | :---: |
| **Priced lines `@qty=5`** | `44 / 44` (`0` unpriced, `0` bus collisions) | **`74 / 74`** (`0` unpriced, `0` bus collisions) | **`+30` lines (`+124` parts)** |
| **Amortized / Board (`@qty=5`)** | `$437.02` | **`$441.07`** (`$441.06615`) | **`+$4.05 / bd`** |
| **Amortized / Board (`@qty=100`, partial `71/74`)** | `$184.74` (`41/44`) | **`$187.36`** (`$187.36235`, `71/74`) | **`+$2.62 / bd`** |
| **`epf` Pack-Min Cash Outlay (`@qty=5`)** | `$11,962.42` | **`$12,031.41`** (`$12,031.40540`) | **`+$68.99`** |
| **MOQ-1 (`BULK`/`TRAY`) Outlay (`@qty=5`)** | `$2,460.72` (`$492.14/bd`) | **`$2,529.71`** (`$505.94/bd`; `$2,520.71` deduped feeder) | **`+$68.99` (`+$13.80/bd`)** |
| **PCBA Extended Feeder Fees (`@qty=5`)** | `$114.00` (`35` unique ext SKUs = `$105.00`) | **`$159.00`** (`50` unique ext SKUs = `$150.00`) | **`+$45.00`** (`+15` ext SKUs) |

### 5.4 PDF-Verified `rev-a-release/` Truth Pack (`14` Active ICs, Closing `F1`/`F9`)

Added [`rev-a-release/parts/`](rev-a-release/parts/) (`14` sanitized `PartRecord` JSONs), [`rev-a-release/truths/`](rev-a-release/truths/) (`14` PDF-verified `ComponentTruth` JSONs), and [`rev-a-release/datasheet-manifest.json`](rev-a-release/datasheet-manifest.json) covering `TPS22975DSGR`, `H9HCNNNCPMMLXR-NEE`, `FEMDNN064G-C9A61`, `W25Q256JWEIQ`, `LBEE5HY1MW-230` (with explicit `B2` blob disclosure for `brcmfmac43455-sdio.bin` / `WHENCE[89]`, closing `F9`), `MAX-M10S-00B` (dual-sourced LCSC + DigiKey, all 18 pins, closing `F9`), `INA232BIDDFR`, `TPS63802DLAR`, `TXU0204PWR`, `TMUX1574PWR`, `TPS3808G01DBVR`, `TPS3808G18DBVR`, `SN74AUP2G14DCKR`, and `TS3DV642A0RUAR` (all 42 pins + PowerPad). Slice `4a-1` baseline files remain untouched (`make phase4a-check` `119/119` passing).

---

## 6. Rev A.2 Hardware Blocker Closure Addendum (`R2-2`, `R2-3`, `R2-7`)

**Revision:** `rev-a.1` → **`rev-a.2`** (`bom.yaml` SHA-256 `c7bf4af1aeda...`, `bom.lock.json` `epf.bom.lock.v1`)
**Line / Placement Delta:** `74` lines / `201` placements → **`80` lines / `213` placements** (`+6` lines, `+12` placements):

- **`R2-2` (Wi-Fi `LPO_IN` Isolation & `C_VIO <= 4.7 µF`):**
  - Added **`U42`** (`SN74LVC1G08DBVR`, `C7666`, appended to `U18,U42`) gating buffered STM32 `PA2` `LSCO` (`EC_LSCO_32K`) with `WIFI_UART_OE` (`U38B`, LOW in `SW2` KILLED state) → `WIFI_LPO_32K` feeding `U25.30` (`LPO_IN`) with zero back-powering.
  - Downsized **`C7`** on `VDD_WIFI_VIO_1V8` to stocked JLCPCB basic **`2.2 µF ±10%` `0603` `16 V` X5R** (`CL10A225KO8NNNC`, `C23630`, split from `C70 = 4.7 µF` `C19666` on `WIFI_VIN_LDO`): total `C_VIO_nom = 2.2 + 3 × 0.1 = 2.5 µF` (`<= 2.75 µF` at `+10%`, `<= 3.0 µF` at `+20%` `<< 4.7 µF`; `60 Ω` discharge to `50 mV` in **`0.645 ms << 1.02 ms`**).
- **`R2-3` (`U9` Feedback Divider & `U6` Mandatory Power Stage):**
  - Added **`R50`** (`45.3 kΩ ±1%` `0402`, `RC0402FR-0745K3L`, `C137977`) + **`R51`** (`10.0 kΩ ±1%`, `C25744`) on `U9` (`TPS62A06DRLR` `FB`): `VOUT = 0.600 × (1 + 45.3 / 10.0) = 3.318 V` (`+0.55%`, inside `[3.25, 3.35] V`).
  - Added **`L4`** (`1.0 µH` `6 A` RMS / `7 A` sat molded shielded inductor, `FXL0420-1R0-M`, `C167203`), **`C71`** (`47 nF 50 V X7R` `0402`, `CC0402KRX7R9BB473`, `C272875` `U6_BTST ↔ U6_SW`), and **`C72`** (`10 µF 25 V X5R` `0603` JLCPCB basic, `CL10A106MA8NRNC`, `C96446` `U6_PMID ↔ GND`, `25 V` rated for `14 V` USB-PD VBUS OVP).
- **`R2-7` (Dedicated TVS Copper on All 9/9 Exposed ESD Ports):**
  - Added **`D3`, `D4`** (`TPD4E05U06DQAR`, `C138714`, appended to `D1,D2,D3,D4`), right-angle SMD tactile switches **`SW6`, `SW7`** (`B3U-3000P`, Omron Electronics, `C963349`, aligned to `btn_power` `(75, -10)` and `btn_volume` `(75, -22)`), and pull-ups **`R52`, `R53`** (`10.0 kΩ`, `C25744`).
- **Rev A.2 Pricing (`bom.lock.json`, `pcba: jlcpcb`):** `80/80` lines priced `@qty=5` (`0` unpriced, `0` bus collisions), **`$442.38`** (`$442.37725`) amortized/board (`+$1.31/bd` vs Rev A.1), `$188.37` (`$188.36745`) partial `@qty=100` (`77/80`, same 3 stock cliffs `U1`/`U2`/`U21,U22`), `$12,050.68` (`$12,050.68390`) pack-min outlay, **`$2,548.98` (`$509.80/bd`; `$2,539.98` deduped feeder)** MOQ-1 (`BULK`/`TRAY`), `$171.00` line-counted feeder fees (`54` unique extended SKUs = `$162.00`).
