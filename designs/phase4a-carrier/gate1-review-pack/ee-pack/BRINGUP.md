# Phase 4a Carrier Rev A.2 — Hardware Bring-Up & Bench Qualification Runbook

- **Board:** `openphone-v1-phase4a-carrier` Rev `rev-a.2` (`150 × 100 × 1.60 mm`, `8L 1+N+1` HDI, [ADR 0008](../../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md))
- **Precondition:** Do **not** energize or order PCBA until **Gate 1 Pre-Fab (`ADR 0008 §3 #1–#5, #9`)** is signed off in [`EE-SIGNOFF-CHECKLIST.md`](EE-SIGNOFF-CHECKLIST.md).
- **Scope:** Bench pre-power safety checks, `TP1`–`TP16` probe map, 18-rail sequencing, `INA232` telemetry + `U30` `100 ns` hold-time verification, `SW1`–`SW5` kill-switch / `U42` 32 kHz gate / `<= 50 µA` leakage checks, `STM32U575` EC + `TROPIC01` SPI smoke test, `RK3588S` LPDDR4X / U-Boot bring-up, Phase 5 bench qualification (`#6`–`#8`), and explicit 4-blob disclosure.

## 1. Pre-Power Resistance / Continuity Checks & Bench Current Limits

Before applying power to a newly assembled Rev A.2 board:

1. **Visual & X-Ray Inspection:** Verify `U1` (`RK3588S` `FCCSP-1253L` `0.40 mm` VIPPO), `U21`/`U22` (`H9HCNNNCPMMLXR-NEE`), `U23` (`FEMDNN064G-C9A61`), `U5` (`RK806S-5`), `U6` (`BQ25890RTWR`), and `D1`–`D4` (`TPD4E05U06DQAR`) orientation and solder-ball uniformity. Confirm **`U1` marking is `RK3588S` (NEVER `RK3588S2`, `FU-009`)**.
2. **Kill-Switch Initial State:** Set all five physical slide switches **`SW1`–`SW5` to `KILLED` (`GND`)** before first power-on.
3. **Unpowered Rail-to-GND Resistance Check (DMM clipped to `TP16` `GND`):**
   - Verify **no dead shorts** (`R_to_GND > 10 Ω` on core buck rails `TP5` `VDD_CPU_BIG_0V85` / `TP6` `VDD_LOGIC_0V75`; `R_to_GND > 100 Ω` on `TP1` `VSYS_NVDC`, `TP2` `VBAT_PACK`, `TP3` `1V8_AON`, `TP4` `VDD_3V3_IO`, `TP7`–`TP12`).
   - Verify continuity across `RS1`–`RS4` (`2 mΩ ±1%`) and non-short across `J1` `VBUS` to `GND`.
4. **Staged Bench Power Current Limits:**
   - **Stage 0 (EC + PMIC dry bring-up, `SW1`–`SW5` = `KILLED`):** Apply `3.80 V` to `J12` (`VBAT_PACK`, `B3P-VH(LF)(SN)`) with bench current limit **`I_lim = 250 mA`**. Verify `VSYS_NVDC` (`TP1`), `1V8_AON` (`TP3`), and `VDD_3V3_IO` (`TP4`) come up cleanly without hitting current limit.
   - **Stage 1 (AP + LPDDR4X bring-up):** Raise `J12` bench limit to **`1.50 A`** (then **`3.00 A`** once U-Boot is running). For USB-C (`J1`) charger testing via `U6` (`BQ25890RTWR`) + `U7` (`FUSB302BMPX`), start with **`5.0 V / 500 mA`** before enabling USB-PD contracts.
   - **Stage 2 (Peripheral / Radio enablement):** Raise `J12` limit to **`3.50 A`** (`>= 4.0 A` peak transient capability) before toggling `SW1` (`EG25-G` `1.2 A` LTE TX burst) or `SW2` (`LBEE5HY1MW-230` `550 mA` TX burst).

## 2. Bench Test Point Map (`TP1`–`TP16`)

Extracted verbatim from `rev-a-release/netlist-spec.json` and `rev-a-release/placement-plan.json` (`right_handed_z_up_pcb_top_center`, origin at PCB center):

| Test Point | Net Name | X (mm) | Y (mm) | Side | Purpose / Notes |
| :---: | :--- | :---: | :---: | :---: | :--- |
| **`TP1`** | `VSYS_NVDC` | `52.0` | `-45.0` | `top` | VSYS_NVDC bench probe |
| **`TP2`** | `VBAT_PACK` | `46.0` | `-45.0` | `top` | VBAT_PACK bench probe |
| **`TP3`** | `1V8_AON` | `-11.0` | `-24.0` | `top` | 1V8_AON bench probe |
| **`TP4`** | `VDD_3V3_IO` | `10.5` | `-20.0` | `top` | VDD_3V3_IO bench probe |
| **`TP5`** | `VDD_CPU_BIG_0V85` | `-18.5` | `-6.5` | `top` | VDD_CPU_BIG_0V85 bench probe |
| **`TP6`** | `VDD_LOGIC_0V75` | `10.0` | `-3.5` | `top` | VDD_LOGIC_0V75 bench probe |
| **`TP7`** | `VCC_3V3_BB` | `-23.0` | `-32.0` | `top` | VCC_3V3_BB bench probe |
| **`TP8`** | `VDD_WIFI_VBAT_3V7` | `-7.5` | `42.0` | `top` | VDD_WIFI_VBAT_3V7 bench probe |
| **`TP9`** | `VDD_WIFI_VIO_1V8` | `11.5` | `36.5` | `top` | VDD_WIFI_VIO_1V8 bench probe |
| **`TP10`** | `VDD_GNSS_3V3` | `56.5` | `38.5` | `top` | VDD_GNSS_3V3 bench probe |
| **`TP11`** | `VDD_CAM_1V8` | `38.5` | `-48.0` | `top` | VDD_CAM_1V8 bench probe (probe J4.15 for VDD_CAM_2V8, J4.16/TP11 for VDD_CAM_1V8, J4.17 for VDD_CAM_1V2) |
| **`TP12`** | `VDD_MIC_1V8` | `-45.0` | `-39.0` | `top` | VDD_MIC_1V8 bench probe |
| **`TP13`** | `AP_NPOR` | `10.5` | `-15.0` | `top` | AP_NPOR reset probe |
| **`TP14`** | `ROT_SPI_SCK_3V3` | `20.0` | `-3.5` | `top` | ROT_SPI_SCK probe |
| **`TP15`** | `EC_I2C1_SCL` | `13.5` | `-31.0` | `top` | EC_I2C1_SCL probe |
| **`TP16`** | `GND` | `-15.0` | `-39.0` | `top` | GND bench reference clip |

## 3. 18-Rail Power-Up Sequence & `C_VIO` Discharge Verification

### 3.1 Power Rail Inventory (`18` Rails)

| Rail ID | Source | `V_nom` | Tol | `I_rated` | Steady / Burst | Max IR | `f_sw` | Sinks |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `VBAT_PACK` | `J12` | `3.85 V` | `±15.0%` | `10000 mA` | `1500 / 4800 mA` | `<= 2.0%` | `LDO / Switch` | `U6` |
| `VSYS_NVDC` | `U6` | `3.9 V` | `±15.5%` | `6000 mA` | `1550 / 4800 mA` | `<= 3.0%` | `1.5 MHz` | `U5, U9, U29` |
| `1V8_AON` | `U5` | `1.8 V` | `±3.0%` | `1500 mA` | `240 / 580 mA` | `<= 2.0%` | `2.3 MHz` | `U1, U3, U6, U8, U11, U13, U14, U18, U20, U21, U22, U23, U24, U27, U28, U30, U31, U32, U35, U36, U37, U38, U39, U41, U42` |
| `VDD_LOGIC_0V75` | `U5` | `0.75 V` | `±3.0%` | `4000 mA` | `1200 / 2600 mA` | `<= 3.0%` | `2.3 MHz` | `U1` |
| `VDD_CPU_BIG_0V85` | `U5` | `0.85 V` | `±3.0%` | `5000 mA` | `1240 / 3000 mA` | `<= 3.0%` | `2.3 MHz` | `U1` |
| `VDD_DDR_VDD2_1V1` | `U5` | `1.1 V` | `±3.0%` | `2500 mA` | `420 / 1350 mA` | `<= 3.0%` | `2.3 MHz` | `U1, U21, U22` |
| `VDD_DDR_VDDQ_0V6` | `U5` | `0.6 V` | `±5.0%` | `1500 mA` | `160 / 600 mA` | `<= 3.0%` | `2.3 MHz` | `U1, U21, U22` |
| `VDD_3V3_IO` | `U5` | `3.3 V` | `±3.0%` | `2000 mA` | `260 / 760 mA` | `<= 3.0%` | `2.3 MHz` | `U2, U7, U8, U10, U11, U12, U16, U17, U19, U20, U23, U40` |
| `VCC_3V3_BB` | `U9` | `3.3 V` | `±5.0%` | `6000 mA` | `220 / 1200 mA` | `<= 3.0%` | `2.2 MHz` | `U4` |
| `VDD_WIFI_VBAT_3V7` | `U29` | `3.7 V` | `±2.2%` | `2000 mA` | `150 / 550 mA` | `<= 2.0%` | `2.4 MHz` | `U25` |
| `VDD_WIFI_VIO_1V8` | `U13` | `1.8 V` | `±3.0%` | `300 mA` | `20 / 45 mA` | `<= 2.0%` | `LDO / Switch` | `U25, U33, U34, U35` |
| `VDD_MIC_1V8` | `U14` | `1.8 V` | `±5.0%` | `300 mA` | `10 / 40 mA` | `<= 2.0%` | `LDO / Switch` | `J8` |
| `VDD_CAM_2V8_PRE` | `U5` | `2.8 V` | `±3.0%` | `500 mA` | `81 / 354 mA` | `<= 3.0%` | `2.3 MHz` | `U15` |
| `VDD_CAM_1V2_PRE` | `U5` | `1.2 V` | `±3.0%` | `500 mA` | `61 / 309 mA` | `<= 3.0%` | `2.3 MHz` | `U16` |
| `VDD_CAM_2V8` | `U15` | `2.8 V` | `±5.0%` | `500 mA` | `80 / 350 mA` | `<= 3.0%` | `LDO / Switch` | `J4` |
| `VDD_CAM_1V2` | `U16` | `1.2 V` | `±5.0%` | `500 mA` | `60 / 300 mA` | `<= 3.0%` | `LDO / Switch` | `J4` |
| `VDD_CAM_1V8` | `U41` | `1.8 V` | `±5.0%` | `300 mA` | `25 / 80 mA` | `<= 2.0%` | `LDO / Switch` | `J4` |
| `VDD_GNSS_3V3` | `U17` | `3.3 V` | `±5.0%` | `400 mA` | `35 / 120 mA` | `<= 3.0%` | `LDO / Switch` | `U26, U32` |

### 3.2 Power-Up Sequencing Edges (`17` Edges)

| Step | Upstream Rail | Downstream Rail | Mechanism | Nominal Delay |
| :---: | :--- | :--- | :---: | :---: |
| 1 | `VBAT_PACK` | `VSYS_NVDC` | `pmic_internal` | `1.0 ms` |
| 2 | `VSYS_NVDC` | `VDD_LOGIC_0V75` | `pmic_internal` | `2.0 ms` |
| 3 | `VDD_LOGIC_0V75` | `VDD_CPU_BIG_0V85` | `pmic_internal` | `0.0 ms` |
| 4 | `VDD_LOGIC_0V75` | `1V8_AON` | `pmic_internal` | `1.0 ms` |
| 5 | `1V8_AON` | `VDD_DDR_VDD2_1V1` | `pmic_internal` | `1.0 ms` |
| 6 | `VDD_DDR_VDD2_1V1` | `VDD_DDR_VDDQ_0V6` | `pmic_internal` | `1.0 ms` |
| 7 | `1V8_AON` | `VDD_CAM_1V2_PRE` | `pmic_internal` | `1.0 ms` |
| 8 | `VDD_CAM_1V2_PRE` | `VDD_3V3_IO` | `pmic_internal` | `1.0 ms` |
| 9 | `VDD_3V3_IO` | `VDD_CAM_2V8_PRE` | `pmic_internal` | `2.0 ms` |
| 10 | `VSYS_NVDC` | `VCC_3V3_BB` | `rc_delay` | `2.0 ms` |
| 11 | `VSYS_NVDC` | `VDD_WIFI_VBAT_3V7` | `rc_delay` | `10.0 ms` |
| 12 | `VDD_WIFI_VBAT_3V7` | `VDD_WIFI_VIO_1V8` | `pgood` | `12.0 ms` |
| 13 | `1V8_AON` | `VDD_MIC_1V8` | `rc_delay` | `1.0 ms` |
| 14 | `VDD_CAM_2V8_PRE` | `VDD_CAM_2V8` | `rc_delay` | `1.0 ms` |
| 15 | `VDD_CAM_1V2_PRE` | `VDD_CAM_1V2` | `rc_delay` | `1.0 ms` |
| 16 | `1V8_AON` | `VDD_CAM_1V8` | `rc_delay` | `1.0 ms` |
| 17 | `VDD_3V3_IO` | `VDD_GNSS_3V3` | `rc_delay` | `1.0 ms` |

### 3.3 `VDD_WIFI_VIO_1V8` Active Discharge Check (`C_VIO = 2.50 µF`, `<= 1.02 ms`)

- **Hardware configuration (Rev A.2 `R2-2`):** `C7 = 2.2 µF ±10%` `0603` (`CL10A225KO8NNNC`, `C23630`, separated from `C70 = 4.7 µF` on `VIN_LDO`) plus `3× 0.1 µF` local bypass (`C48`, `U33`–`U35` decouplers) yields **`C_VIO = 2.50 µF` nominal** (`3.00 µF` worst-case `+20%` `<< 4.7 µF` Murata 1MW limit).
- **Oscilloscope check:** Trigger falling edge on `SW2` (`KILL_SW_WIFI` HIGH → LOW) while probing `TP9` (`VDD_WIFI_VIO_1V8`) and `TP8` (`VDD_WIFI_VBAT_3V7`). Confirm `U13` (`TPS22918DBVR`, `60 Ω` integrated quick output discharge) pulls `VDD_WIFI_VIO_1V8` to **`<= 50 mV` within `0.645 ms` nominal (`<= 1.02 ms` max)**, strictly before `VDD_WIFI_VBAT_3V7` decays below `3.20 V`.

## 4. `RS1`–`RS4` / `INA232` Telemetry Bus Map & `U30` `100 ns` Hold-Time Verification

All four `INA232BIDDFR` monitors (`VS = 1V8_AON`, `1.8 V` native I²C, `RLM12FTCMR002` `2 mΩ ±1% 1 W` Kelvin shunts, `0.3125 mA/LSB` @ `ADCRANGE=1` `±10.24 A FS`) share `ec_i2c1` (`EC_I2C1_SCL` probed at `TP15`, `EC_I2C1_SDA`) alongside `U6` (`BQ25890RTWR` @ **`0x6a`**). Other I²C buses: `ec_i2c3` (`U7` `FUSB302BMPX` @ **`0x22`**), `ap_i2c3` (`U8` `ES8316` @ **`0x11`**, `CE` pin 31 strapped HIGH).

| Monitor IC | Shunt | Monitored Rail | `A0` Strap Net | 7-Bit I²C Addr | Bus | `R_pcb` (2D-FD) | Total Drop @ `I_max` | Kelvin `F.Cu` ΔL |
| :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`U27`** | `RS1` (`2 mΩ`) | `VSYS_NVDC` (`3.8 V` / `3.0 A`) | `GND` | **`0x48`** | `ec_i2c1` | `7.663 mΩ` | `28.99 mV` (`0.763%`) | `0.374 mm` (`0.15 mm` `F.Cu`) |
| **`U28`** | `RS2` (`2 mΩ`) | `VCC_3V3_BB` (`3.3 V` / `1.2 A`) | `1V8_AON` | **`0x49`** | `ec_i2c1` | `4.501 mΩ` | `7.8 mV` (`0.236%`) | `0.55 mm` (`0.15 mm` `F.Cu`) |
| **`U30`** | `RS3` (`2 mΩ`) | `VDD_CPU_BIG_0V85` (`0.85 V` / `3.0 A`) | `EC_I2C1_SDA` | **`0x4a`** | `ec_i2c1` | `3.947 mΩ` | `17.84 mV` (`2.099%`) | `1.1 mm` (`0.15 mm` `F.Cu`) |
| **`U31`** | `RS4` (`2 mΩ`) | `VDD_LOGIC_0V75` (`0.75 V` / `3.0 A`) | `EC_I2C1_SCL` | **`0x4b`** | `ec_i2c1` | `3.845 mΩ` | `17.54 mV` (`2.338%`) | `0.4 mm` (`0.15 mm` `F.Cu`) |

- **Mandatory `U30` (`0x4a`, `A0 = SDA`) `>= 100 ns` Hold-Time Verification:** Because `U30.7 (A0)` is tied to `EC_I2C1_SDA` (`0x4a`), the TI `INA232` datasheet mandates a **`>= 100 ns` address-MSB hold time (`t_HD;DAT`)** after the falling edge of `SCL` during address decode. Capture `TP15` (`EC_I2C1_SCL`) + `EC_I2C1_SDA` on a `>= 200 MHz` oscilloscope during Zephyr `ec_i2c1` boot scan (`400 kHz` Fast-Mode or `100 kHz` Standard-Mode) and confirm **`t_HD;DAT >= 100 ns`** and deterministic ACK at `0x48`, `0x49`, **`0x4a`**, `0x4b`, and `0x6a`.

## 5. `SW1`–`SW5` Physical Kill-Switch Truth Table, `U42` 32 kHz Gate & `<= 50 µA` Leakage Protocol

Derived directly from `rev-a-release/netlist-spec.json["kill_switch_truth_tables"]`:

| Switch | Domain | Control Net | Cut Rails | Rail & Signal Actors | `ON` State | `KILLED` State |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| **`SW1`** | `cellular` | `KILL_SW_CELL` | `VCC_3V3_BB` | Rail: U9.EN (TPS62A06DRLR pin 4, active-HIGH); Signal: U10.OE (TS3USB221ARSER pin 6, active-LOW); Inv: U39A (SN74AUP2G14DCKR pin 1 -> pin 6, R20 10k pull-up to 1V8_AON) | `SW1_COM`=1V8_AON (HIGH); `U9_EN`=HIGH (ENABLED); `U39A_1Y_CELL_USB_nOE`=LOW; `U10_OE`=LOW (USB2 CONNECTED); `VCC_3V3_BB`=3.3V | `SW1_COM`=GND (LOW via R24); `U9_EN`=LOW (DISABLED); `U39A_1Y_CELL_USB_nOE`=HIGH; `U10_OE`=HIGH (USB2 HI-Z); `VCC_3V3_BB`=0V |
| **`SW2`** | `wifi_bt` | `KILL_SW_WIFI` | `VDD_WIFI_VBAT_3V7`, `VDD_WIFI_VIO_1V8` | R3(49.9k)/C1(470nF) -> U29.EN (8.77-19.4ms hold-off); R5(10k) wired-AND U29.PG -> U36./MR; U36 (TPS3808G01DBVR, R7=130k/R8=18k, R6=20k, t_d1=12-28ms) -> U37./MR (U37.3 direct on U36_RESET_N) and separately -> R10(10k)/C5(1nF) -> U13.ON (U13.3 delayed U13_ON_RC); U13 (TPS22918DBVR, C6=1nF CT, C7=2.2uF +/-10% -> C_VIO=2.5uF nom <=3.0uF) -> VDD_WIFI_VIO_1V8 (<=0.645ms discharge) (+5 stages incl. `U42` 32 kHz gate) | `SW2_COM`=1V8_AON (HIGH); `U29_EN`=HIGH (3.70V); `U36_RESET_N`=HIGH (after t_d1); `U13_ON`=HIGH (1.8V VIO); `U37_RESET_N`=HIGH (after t_d2); `U38A_WIFI_ISO_nEN`=LOW (U33/U34 CLOSED); `U38B_WIFI_UART_OE`=HIGH (U35 ENABLED); `U42_WIFI_LPO_32K`=32.768kHz BUFFERED CLOCK (ENABLED) | `SW2_COM`=GND (LOW via R25); `U36_RESET_N`=LOW (<=150ns); `U37_RESET_N`=LOW; `U38A_WIFI_ISO_nEN`=HIGH (U33/U34 OPEN); `U38B_WIFI_UART_OE`=LOW (U35 HI-Z); `U13_ON`=LOW (~12.8us stagger, C_VIO=2.5uF nom <=3.0uF, VIO<0.05V <=0.645ms); `U29_EN`=LOW (after 8.77-19.4ms hold-off, R4 bleeder ~1.71s); `U42_WIFI_LPO_32K`=0V LOW (ISOLATED FROM U25.30 LPO_IN) |
| **`SW3`** | `microphone` | `KILL_SW_MIC_3V3` | `VDD_MIC_1V8` | Rail: U14.ON (TPS22918DBVR pin 3, active-HIGH); Signal: U12.IN (TS5A3159ADBVR pin 6, 3.3V VIH>=2.4V), U19.IN (TS5A3159ADBVR pin 6, 3.3V VIH>=2.4V); Inv: U39B (SN74AUP2G14DCKR VCC=1V8_AON, 3.6V-tolerant Ioff pin 3 -> 1.8V pin 4) | `SW3_COM`=VDD_3V3_IO (3.3V); `U14_ON`=HIGH (VDD_MIC_1V8=1.8V); `U12_U19_IN`=3.3V (NO->COM CLOSED); `U39B_EC_KILL_SW_MIC_N`=0V (1.8V domain LOW = ON) | `SW3_COM`=GND (LOW via R26); `U14_ON`=LOW (VDD_MIC_1V8=0V); `U12_U19_IN`=0V (NO OPEN); `U39B_EC_KILL_SW_MIC_N`=1.8V (1.8V domain HIGH = KILLED) |
| **`SW4`** | `camera` | `KILL_SW_CAM` | `VDD_CAM_2V8`, `VDD_CAM_1V2`, `VDD_CAM_1V8` | Rail: U15.ON (VDD_CAM_2V8), U16.ON (VDD_CAM_1V2), U41.ON (VDD_CAM_1V8); Signal: U40.EN (TS3DV642A0RUAR pin 2 active-HIGH, SEL1/SEL2 LOW via R29/R30 -> Port A) | `SW4_COM`=1V8_AON (HIGH); `U15_U16_U41_ON`=HIGH (2.8V/1.2V/1.8V ON); `U40_EN`=HIGH (MIPI CSI-2 + CAM_I2C Port A CONNECTED) | `SW4_COM`=GND (LOW via R27); `U15_U16_U41_ON`=LOW (all 3 camera rails 0V); `U40_EN`=LOW (MIPI CSI-2 + CAM_I2C HI-Z <=6uA) |
| **`SW5`** | `gnss` | `KILL_SW_GNSS` | `VDD_GNSS_3V3` | Rail: U17.ON (TPS22918DBVR pin 3 -> VDD_GNSS_3V3 feeding U26 VCC+V_IO); Signal: U32.OE (TXU0204PWR pin 8 active-HIGH, 3.3V<->1.8V UART/nRST/1PPS) | `SW5_COM`=1V8_AON (HIGH); `U17_ON`=HIGH (VDD_GNSS_3V3=3.3V); `U32_OE`=HIGH (UART/nRST/1PPS ACTIVE) | `SW5_COM`=GND (LOW via R28); `U17_ON`=LOW (VDD_GNSS_3V3=0V); `U32_OE`=LOW (U32 Ioff HI-Z) |

### 5.1 `U42` (`SN74LVC1G08DBVR`) 32 kHz Sleep-Clock Gate Verification

- `U42` (`VCC = 1V8_AON`, `Ioff`-rated) gates `A = EC_LSCO_32K` (`U3.16 PA2`) with `B = WIFI_UART_OE` (`U38B.2Y`) to drive `Y = WIFI_LPO_32K` → `U25.30 (LPO_IN)`.
- **Verification:** With `SW2 = ON`, verify clean `32.768 kHz` `1.8 V` square wave on `U25.30`. Toggle `SW2 = KILLED`: confirm `WIFI_UART_OE` drops to `0 V` and `U25.30` drops immediately to **`<= 20 mV` DC (zero `32.768 kHz` clock bleed / back-powering)**.

### 5.2 `<= 50 µA` Off-State Leakage Bench Protocol

1. Power the board in Stage 1 with AP (`U1`) and EC (`U3`) actively driving all peripheral interfaces (holding `AP_WL_REG_ON` / `AP_BT_REG_ON` HIGH, `EC_LSCO_32K` toggling, `AP_I2C`/UART/SDIO/CSI lines idle-HIGH).
2. Flip each switch `SW1`–`SW5` individually to **`KILLED`** and measure:
   - Switched rail residual voltage at `TP7` (`VCC_3V3_BB`), `TP8` (`VDD_WIFI_VBAT_3V7`), `TP9` (`VDD_WIFI_VIO_1V8`), `TP10` (`VDD_GNSS_3V3`), **`TP11` (`VDD_CAM_1V8` only)**, **`J4.15` (`VDD_CAM_2V8`)**, **`J4.16` (`VDD_CAM_1V8`, also on `TP11`)**, **`J4.17` (`VDD_CAM_1V2`)**, and `TP12` (`VDD_MIC_1V8`) — all must settle to **`<= 50 mV`** (confirming zero parasitic diode back-powering through `U10`, `U12`/`U19`, `U32`, `U33`/`U34`/`U35`, `U39`, `U40`, or `U42`).
   - Series micro-ammeter / differential shunt drop across each cut domain: **total aggregate off-state leakage `<= 50 µA`** across all 5 killed domains.
3. Confirm EC readback GPIOs (`EC_KILL_SW_*`, including `U39B`-shifted `1.8 V` `EC_KILL_SW_MIC_N`) accurately report `KILLED` while read-only telemetry stays isolated from actuation.

## 6. `STM32U575` EC (`U3`) + `MIKROE-6559` TROPIC01 (`U2`) Bring-Up & Programming Constraints

> **BLOCKED ON REV A.2 NETLIST — PROGRAMMING & CONSOLE HEADERS ABSENT:** Rev A.2 `netlist-spec.json` wires **no `U3` SWD (`PA13`/`PA14`) header and no EC debug UART header**. Before running executable bench flashing steps below, either (a) pre-program `U3` (`STM32U575RIT6`) off-board via socket/pogo fixture prior to reflow, or (b) add a `1.8 V` 10-pin SWD + EC UART header in Rev B (`EE-SIGNOFF-CHECKLIST.md` Section 3).

1. **EC Firmware Load (Blocked on Rev A.2 — requires pre-programming or Rev B SWD header):** Once `U3` holds bring-up firmware (via pre-programmed IC, bare-pad fixture, or Rev B `1.8 V` SWD header with `VREF = TP3 1V8_AON`), verify `ec_i2c1` (`0x48`, `0x49`, `0x4a`, `0x4b`, `0x6a`) and `ec_i2c3` (`0x22`) probe cleanly with zero NACKs.
2. **Break-Before-Make RoT SPI Arbitration:** Hold `AP_NPOR` (`TP13`) LOW via `U18` (`SN74LVC1G08DBVR`), disable `U20` (`TXU0304PWR` AP↔RoT translator), and enable `U11` (`TXU0304PWR` EC↔RoT `1.8 V ↔ 3.3 V` translator).
3. **TROPIC01 Smoke Transaction:** Execute `TROPIC01` (`U2` `MIKROE-6559`) `GET_INFO` / `CHIP_ID` command over SPI (`<= 1 MHz` initial clock); verify clean `3.3 V` clock edges on `TP14` (`ROT_SPI_SCK_3V3`) and valid `TROPIC01` response frame before handing off bus ownership to `U1`.

## 7. `RK3588S` (`U1`) LPDDR4X (`U21`/`U22`, `8 GB = 2× 4 GB`) & Boot Bring-Up Constraints

> **BLOCKED ON REV A.2 NETLIST — `J1` USB2 OTG MASKROM & `UART2` CONSOLE ABSENT:** In Rev A.2 `netlist-spec.json`, `J1` (`1054500101` USB-C) wires `VBUS_USB_C`, `USB_CC1`/`USB_CC2`, and SuperSpeed TX/RX pairs only — **`U1` USB2 OTG MaskROM balls `AY10`/`AY11` and the AP `UART2` debug console are NOT wired**. (The wired `U1` USB2 host pair routes exclusively to `U4` `EG25-G` via `U10`.) Executable MaskROM / serial-console recovery requires either a **Rev B hardware revision** routing `AY10`/`AY11` → `J1` plus `UART2` header, or **off-board pre-programming** of `U24` (SPI NOR) and `U23` (eMMC) prior to reflow.

1. **PMIC SPI Initialization:** Verify `U5` (`RK806S-5`) 4-wire SPI defaults (`0xE8[2]=1`, `0xE9[5]=1`) and confirm `VDD_LOGIC_0V75` (`TP6`), `VDD_CPU_BIG_0V85` (`TP5`), `1V8_AON` (`TP3`), `VDD_DDR_VDD2_1V1`, and `VDD_DDR_VDDQ_0V6` (`R38`–`R41` `240 Ω ±1%` `ZQ0`/`ZQ1` to `VDD_DDR_VDDQ_0V6`) settle within `±3%` before `AP_NPOR` (`TP13`) releases HIGH.
2. **MaskROM Recovery & Serial Console (Blocked on Rev A.2 — requires Rev B `AY10`/`AY11` + `UART2` routing):** Do **not** expect `2207:350b` MaskROM enumeration over `J1` on Rev A.2 silicon without Rev B USB2 OTG wiring.
3. **Pre-Programmed SPI NOR & eMMC Boot Path:** For Rev A.2 without Rev B debug headers, pre-program `U24` (`W25Q256JWEIQ` SPI NOR) with `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` + mainline TF-A/U-Boot and `U23` (`FEMDNN064G-C9A61` 64 GB eMMC) with Linux kernel/rootfs off-board prior to assembly; verify dual-channel (`CH0` `U21` + `CH1` `U22`, `2× 32 Gbit / 4 GB = 8 GB total` carrier RAM) training passes once console access is provided, plus `ap_i2c3` probe of `U8` (`ES8316` @ `0x11`).

## 8. Phase 5 Bench Qualification Procedures (`ADR 0008 §3 #6–#8`)

These three tests execute **after** Rev A.2 PCBA arrival and gate Phase 5 bring-up sign-off (they do **not** block Gate 1 copper fabrication):

- **`#6` — `U29` (`TPS63802DLAR`) Low-Battery Burst Transient Qualification (`3.40 V` UVLO):** Set `J12` bench supply to `3.40 V` (simulating cellular-shed UVLO with `VSYS_NVDC ~3.23–3.29 V`). Inject `550 mA` Wi-Fi TX bursts on `U25` (`LBEE5HY1MW-230`). Probe `TP8` (`VDD_WIFI_VBAT_3V7`, nominal `3.702 V ±2.2%`, `R1 = 301 kΩ` / `R2 = 47 kΩ`, `C2`/`C3 = 2× 22 µF`): confirm droop stays **`>= 3.20 V`** (Murata Table 5 min), zero inductor saturation on `L2` (`0.47 µH`) and `L3` (`2.2 µH` CBUCK on `U25.SR_VLX` → `VIN_LDO` + `C70` `4.7 µF`), and monotonic `>= 40 µs` `VBAT` ramp.
- **`#7` — `U36./MR` / `U29.PG` `56 ms` Residual-`VBAT` Corner & Kill-Switch Leakage Sign-Off:** With AP holding `WL_REG_ON` HIGH, cycle `SW2` OFF for **`56 ms`** (inside the `19.4 ms–1.71 s` residual-`VBAT` decay window) and back ON. Confirm open-drain `U29.PG` clamps `U36./MR <= 0.40 V`, `VDD_WIFI_VIO_1V8` (`TP9`, `C_VIO = 2.50 µF`) discharges to `<= 50 mV` in **`<= 1.02 ms`**, `U38` (`SN74AUP2G14DCKR`) retains `>= +70 mV` LOW / `+290 mV` HIGH Schmitt margins, and total `SW1`–`SW5` off-state leakage is **`<= 50 µA`**.
- **`#8` — `EG25-G` (`U4`) LTE `1,200 mA` Burst & `U9` Loop Stability Qualification:** Connect `J9` (SMA `50 Ω`) through an RF attenuator/circulator configured for `3:1` VSWR across LTE bands B1–B28 at elevated ambient temperature (`55 °C`). Log worst-case TX burst current via `RS2` (`2 mΩ`) + `U28` (`INA232BIDDFR` @ `0x49`). Probe `TP7` (`VCC_3V3_BB`, `U9` `TPS62A06DRLR`, `R50 = 45.3 kΩ` / `R51 = 10.0 kΩ` → `3.318 V`, `L1 = 0.22 µH`) to confirm clean soft-start inrush (zero `HICCUP` trip) and stable phase margin driving `C8`–`C10` (`3× 47 µF`) + `C11` (`470 µF`).

## 9. Explicit Binary Firmware Blob Disclosure (`4` Blobs, `sec-arch-mcp` Clean)

All four non-source firmware blobs required on the Phase 4a v1 reference baseline are explicitly disclosed and policy-authorized (`0` L1 `sec-arch-mcp` errors; `3` `B2` L2 disclosures surfaced honestly):

| # | Binary Artifact | Component | Severity | Role & Hardware Isolation Boundary | Authorization |
| :---: | :--- | :---: | :---: | :--- | :---: |
| 1 | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` | `U1` (`RK3588S`) | `B1` | Early DRAM TPL training blob (executes prior to OS; redistributable Rockchip binary) | [ADR 0007](../../../../docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) |
| 2 | `mali_csffw.bin` | `U1` (`RK3588S`) | `B2` | Mali-G610 CSF GPU microcontroller firmware (`linux-firmware`, mainline Panthor driver) | [ADR 0007](../../../../docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) |
| 3 | `eg25g_mdm9207_modem_fw` | `U4` (`EG25-G`) | `B2` | Quectel LTE baseband firmware; isolated on zero-DMA USB2 (`U10`) behind physical kill switch `SW1` (`O2`) | [ADR 0006](../../../../docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) |
| 4 | `brcmfmac43455-sdio.bin` *(+ `.clm_blob`, NVRAM `.txt`, BT `.hcd`)* | `U25` (`LBEE5HY1MW-230`) | `B2` | CYW43455 Wi-Fi/BT firmware (`linux-firmware WHENCE[89]`); isolated on zero-DMA SDIO 3.0 + HCI UART + `U42`-gated 32 kHz behind physical kill switch `SW2` (`O2`) | [ADR 0008](../../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) |
