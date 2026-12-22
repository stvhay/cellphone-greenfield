# Rev B Silicon, BSDL & `ADR 0010` M.2 Key-B Audit (`M1-W2`)

- **Base Commit:** `c16b833` (`revb-preorder-campaign`)
- **ADRs:** [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](../../../docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)
- **Machine-Readable Companion:** [silicon-bsdl-audit.json](silicon-bsdl-audit.json) · [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) · [electrical-intent-revb.json](electrical-intent-revb.json)
- **Stackup Impact:** **NONE** — all Rev B interfaces, `USB30_HOST2`, `USB20_HOST0`, and `RK3588S` power/GND domains fit within the existing **`8L 1+N+1` HDI** stackup.

---

## 1. Closed `datasheet_checks_required` (`5/5` Closed)

| ID | Status | Finding | Primary Citation |
| :--- | :---: | :--- | :--- |
| `check_1_ar37_fspi_d1_m2` | **CLOSED** | `U1.AR37` (`GPIO3_A1`) confirmed as **`FSPI_D1_M2`** (AF5). Rockchip `RK3588S` Datasheet Rev 1.1 Table 2-1 duplicates `FSPI_D2_M2` on `AR37` as a vendor documentation typo (true `FSPI_D2_M2` is `AT38`/`GPIO3_A2`, true `FSPI_D3_M2` is `AT40`/`GPIO3_A3`). | Upstream Linux `arch/arm64/boot/dts/rockchip/rk3588-base-pinctrl.dtsi` (`fspim2_pins`: `/* fspi_d1_m2 */ <3 RK_PA1 5 &pcfg_pull_up_drv_level_2>`) |
| `check_2_bootrom_spi_nor_offset` | **CLOSED** | `RK3588S` BootROM SPI-NOR `idbloader` (`RKNS` magic) offset confirmed at **`0x00008000`** (`32 KiB`, sector `64` equivalent) inside `boot_idb` (`0x00000000..0x00080000`, `512 KiB`). **Warning:** mainline U-Boot flashes unified `u-boot-rockchip-spi.bin` at offset `0x0`; never manually split-flash `dd seek=64` over a mainline build. | Mainline U-Boot `doc/board/rockchip/rockchip.rst`, `arch/arm/dts/rockchip-u-boot.dtsi` (binman `rkspi` padding), `tools/rkcommon.c` |
| `check_3_ap_reset_sense_warm_reset` | **CLOSED** | **`AP_RESET_SENSE`** assigned to **`U3.PC4`** (LQFP-64 pin **`24`**, **`EXTI4`**, `FT_a`, ext `10 kΩ` PD) monitoring post-`U18` `AP_NPOR` (`U1.V42` / `U5` `RESETB`). Distinct from all 7 existing IRQ lines (`0, 3, 5, 6, 7, 8, 9`) and polled `PA8` (`EXTI8`). | ST `DS13737 Rev 10` LQFP-64 pinout; `firmware/ec/src/zephyr_main.c` `irq_inputs[]` |
| `check_4_stm32u575rit6_ds13737_lqfp64` | **CLOSED** | All **`41`** used `U3` `STM32U575RIT6` LQFP-64 non-SMPS pins (`23` Rev A.2 + `18` `u3_delta`) audited: **`0` pin conflicts**, **`0` EXTI collisions**, exact `AF4`/`AF5`/`AF6`/`AF7`/`SWD`, power/GND/VBAT/VDDA/VSSA/VDDUSB/BOOT0 accounted for. *(Note: verbatim Table 26 page refs for added `u3_delta` rows will be extracted from the pinned local PDF in `M2` Stage A.)* | ST `DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`), `stm32u575rit6.component-truth.json`, Zephyr STM32U5 pinctrl |
| `check_5_rk3588s_1253_ball_and_fu009_bsdl` | **CLOSED** | All **`1,253`** `RK3588S` balls audited programmatically (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`), **`0` GND/power/signal conflicts**, **`26/26` `FU-009` balls reconciled**. `4` LPDDR4X `CA6`/`ODT_CA` net names flagged for `M2` schematic check. | `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (`sha256: 349512664de053b2...`) |

---

## 2. `U3` (`STM32U575RIT6`, LQFP-64 Non-SMPS) Audit & `AP_RESET_SENSE`

- **Power / Ground / System Pins:** `VBAT` = `1`, `NRST` = `7`, `VSSA/VREF-` = `12`, `VDDA/VREF+` = `13`, `VSS` = `18, 31, 47, 63`, `VDD` = `19, 32, 64` (`1V8_AON`), `VDDUSB` = `48`, `PH3-BOOT0` = `60` (`10 kΩ` PD).
- **EXTI Line Allocation (Zero Collisions):**
  - Existing 7 IRQ lines: `PA0` (`EXTI0`), `PA3` (`EXTI3`), `PC5` (`EXTI5`, `WKUP5`), `PC6` (`EXTI6`), `PC7` (`EXTI7`), `PC8` (`EXTI8`), `PC9` (`EXTI9`).
  - Existing polled input (avoids `PC8`/`EXTI8` collision): `PA8` (`EXTI8`).
  - **NEW `AP_RESET_SENSE`:** **`U3.PC4`** (pin **`24`**, **`EXTI4`**, `FT_a`, ext `10 kΩ` PD). Falling edge triggers immediate EC re-hold of `PB0=0`, re-acquisition of `U43` `SPI3` (`SEL=0`, `EN_N=0`), and re-verification of `U24` against `TROPIC01` (`U2`) so no AP warm reset can bypass attestation.
  - Spare EXTI pins retained: `PA1` (`15`, `EXTI1`), `PC13` (`2`, `EXTI13`), `PB10` (`29`, `EXTI10`), `PB15` (`36`, `EXTI15`).
- **`u3_delta` (`18` pins, zero overlap with `23` Rev A.2 pins):** `NRST` (`7`), **`PC4` (`24`, `AP_RESET_SENSE`)**, `PC5` (`25`, `WKUP5` M.2 pin `23` `WAKE_ON_WAN#`), `PB12` (`33`, OD `EC_AP_INT_N`), `PB13`/`PB14` (`34`/`35`, `AF4_I2C2` @ `0x38`), `PA9`/`PA10` (`42`/`43`, `AF7_USART1`), `PA13`/`PA14` (`46`/`49`, `SWD`), `PA15`/`PC10`/`PC11`/`PC12` (`50`/`51`/`52`/`53`, `AF6_SPI3`), `PB3` (`55`, `NOR_MUX_SEL` `10 kΩ` PD), `PB4` (`56`, `NOR_MUX_EN_N` `10 kΩ` PU), `PB5` (`57`, `PCM_MUX_SEL` `10 kΩ` PD), `PB8` (`61`, `MCLK_OSC_EN` `10 kΩ` PD).

---

## 3. `ADR 0010` — `M.2 Key-B 3052` (75-Pin) Cross-Comparison

> [!WARNING]
> **Critical Hardware Catch — `RM520N-GL` Pin `24` (`VDDIO_1V8`) vs. Voice SKU `PCM_DOUT`:**
> On the global data-only **`RM520N-GL`** SKU, pin **`24`** is a **`VDDIO_1V8` (`50 mA` power output)** and pins `20/22/28` are `RESERVED`, whereas on voice/PCM SKUs (**`RM520N-EU`**, **`EM060K-GL`**) pins `20/22/24/28` are `1.8 V` `PCM_CLK`/`PCM_DIN`/`PCM_DOUT`/`PCM_SYNC`. **Rev B MUST place 4× `0 Ω` jumper straps (`R_PCM_CLK`, `R_PCM_DIN`, `R_PCM_DOUT`, `R_PCM_SYNC`)**: keep **DNP** for `RM520N-GL`, populate **only** for verified PCM-capable voice SKUs! Also verify **`RM255C-GL`** Table 27 PCM pin assignments directly against the Quectel Download Zone PDF before populating `R_PCM_*` on RedCap builds (NDA/account-gated download).

> [!IMPORTANT]
> **Wake Polarity (`Pin 23` `WAKE_ON_WAN#`) & SKU Selection:**
> M.2 Key-B replaces Mini-PCIe `MAIN_RI` with **Pin `23` `WAKE_ON_WAN#`** (open-drain, active-LOW `1 s` pulse, ext `10 kΩ` PU to `1V8_AON` on `U4` side). Through `U46` (`SN74LVC1G08DBVR` AND gate): `SW1=OFF` forces `U46.Y=0` (zero wake/back-power); `SW1=ON` passes active-LOW pulse to `U3.PC5` (`WKUP5`) — **`M4` EC firmware must configure `EXTI5` falling-edge active-LOW wake.** For `RM520N-GL`, order **`-AA` universal USB/PCIe SKU**, **never** PCIe-only `-AP`. Note also that standard **`RM520N-GL`** is officially **data-only** (no native VoLTE/VoNR PCM audio); voice-on-5G Pocket EVT1 (`Phase 6`) should evaluate `RM520N-EU`, `RM255C-GL` (optional VoNR/VoLTE), or future Rel-19 voice SKUs.

| M.2 Pin | Signal Name | `Quectel RM520N-GL` (`-AA`) | `Quectel RM255C-GL` (RedCap) | Voltage / Notes | Rev B Carrier Net |
| :---: | :--- | :--- | :--- | :--- | :--- |
| `1, 21, 75` | `CONFIG_3/0/2` | NC (`NM-0Ω` host) | NC (`NM-0Ω` host) | OD / `1.8 V` | `M2_CONFIG_*_DNP` |
| `69` | `CONFIG_1` | GND internally | GND internally | `0 V` | `M2_CONFIG_1_0R` |
| `2, 4, 70, 72, 74` | `VCC` | `3.135–4.40 V` (`3.7 V` nom) | `3.135–4.40 V` (`3.7 V` nom) | `>= 3.0 A` peak (`RM520N-GL`) | **`VCC_BB_3V7`** |
| `3, 5, 11, 27, 33, 39, 45, 51, 57, 71, 73` | `GND` | Ground | Ground | PCI-SIG Key-B ref | `GND` |
| `6` | `FULL_CARD_POWER_OFF#` | DI (int `100 kΩ` PD, LOW=OFF) | DI (LOW=OFF) | `1.8 V`/`3.3 V` | `BB_FULL_CARD_PWR_OFF_N` |
| `7` | `USB_DP` | USB 2.0 `D+` | USB 2.0 `D+` | `90 Ω` diff | `BB_USB_DP` (via `U10` ← `U1.AW6`) |
| `8` | `W_DISABLE1#` | DI (int `100 kΩ` PU, LOW=RF off) | DI (LOW=RF off) | `1.8 V`/`3.3 V` | `BB_W_DISABLE1_N` |
| `9` | `USB_DM` | USB 2.0 `D-` | USB 2.0 `D-` | `90 Ω` diff | `BB_USB_DM` (via `U10` ← `U1.AV6`) |
| `20` | `PCM_CLK` / `RES` | **RESERVED (NC)** | `PCM_CLK` *(verify PDF)* | `1.8 V` (`RM520N-EU`/`EM060K-GL`: `PCM_CLK`) | `BB_PCM_CLK` via **`0 Ω` DNP** `R_PCM_CLK` |
| `22` | `PCM_DIN` / `RES` | **RESERVED (NC)** | `PCM_DIN` *(verify PDF)* | `1.8 V` (`RM520N-EU`/`EM060K-GL`: `PCM_DIN`) | `BB_PCM_DIN` via **`0 Ω` DNP** `R_PCM_DIN` |
| `23` | `WAKE_ON_WAN#` | OD active-LOW `1 s` pulse | OD active-LOW `1 s` pulse | Ext `10 kΩ` PU to `1V8_AON` | `BB_RI_WAKE` (via `U46` → `U3.PC5`) |
| `24` | `PCM_DOUT` / **`VDDIO_1V8`** | **`VDDIO_1V8` (`50 mA` PO!)** | `PCM_DOUT` *(verify PDF)* | `1.8 V` (**DNP on `RM520N-GL`!**) | `BB_PCM_DOUT` via **`0 Ω` DNP** `R_PCM_DOUT` |
| `26` | `W_DISABLE2#` | DI GNSS disable | Optional / Reserved | `1.8 V`/`3.3 V` | `BB_W_DISABLE2_N_TP` |
| `28` | `PCM_SYNC` / `RES` | **RESERVED (NC)** | `PCM_SYNC` *(verify PDF)* | `1.8 V` (`RM520N-EU`/`EM060K-GL`: `PCM_SYNC`) | `BB_PCM_SYNC` via **`0 Ω` DNP** `R_PCM_SYNC` |
| `29` | `USB_SS_TX_M` | AO USB3 `TX-` (int AC cap) | NC (USB 2.0 only) | `90 Ω` diff | `BB_USB3_RX_N` (via `U47.B0n` → `U1.C42`) |
| `31` | `USB_SS_TX_P` | AO USB3 `TX+` (int AC cap) | NC (USB 2.0 only) | `90 Ω` diff | `BB_USB3_RX_P` (via `U47.B0p` → `U1.D42`) |
| `35` | `USB_SS_RX_M` | AI USB3 `RX-` | NC (USB 2.0 only) | `90 Ω` diff | `BB_USB3_TX_N` (via `U47.B1n` ← `100 nF` ← `U1.D41`) |
| `37` | `USB_SS_RX_P` | AI USB3 `RX+` | NC (USB 2.0 only) | `90 Ω` diff | `BB_USB3_TX_P` (via `U47.B1p` ← `100 nF` ← `U1.E41`) |
| `30, 32, 34, 36, 66` | `USIM1_RST/CLK/DATA/VDD/DET` | `1.8 V`/`3.0 V` ISO 7816-3 | `1.8 V`/`3.0 V` ISO 7816-3 | `~22 Ω` series + TVS | `USIM1_*` → `J2` |
| `67` | `RESET#` | DI (int PU `1.8 V`, LOW=reset) | DI (LOW=reset) | `1.8 V` | `BB_RESET_N` |
| `41, 43, 47, 49, 53, 55` | PCIe `PER`/`PET`/`REFCLK` | **INTENTIONALLY NC** | **INTENTIONALLY NC** | Zero-DMA policy | Unconnected (`PROD-SEC-02`) |
| On-module MHF4 | Antennas | `ANT0`–`ANT3` (`4×4 MIMO`, `ANT3`+GNSS) | `ANT0`/`MAIN`, `ANT1`/`DIV`, `GNSS` (`1T2R`) | `50 Ω` coax | On-module MHF4 pigtails |

---

## 4. `U47` Zero-DMA `USB 3.0` Switch & `VCC_BB_3V7` Power Path

### `U47` Selection: **`TI TMUXHS4212IRKSR`** *(Preferred over `HD3SS3212IRKSR`)*
- **Part:** `TMUXHS4212IRKSR` (`TI SLASEP7`, VQFN-20 `RKS` `2.5×4.5 mm`), `13 GHz` `-3 dB` BW, `5 Ω` typ / `8.4 Ω` max `RON`, `180 µA` active / `< 2 µA` shutdown, single **`1.8 V` or `3.3 V`** supply (powered from **`1V8_AON`** — avoids `3.3 V` level-shift for `SW1`; vs `HD3SS3212IRKSR` which requires `2.7–3.6 V` and caps at `10 Gbps`).
- **Control & Isolation:** `SEL` (pin `9`) tied LOW (`A ↔ B`, Port C NC). `OEn` (pin `2`, active-LOW) pulled HIGH to `1V8_AON` via `10 kΩ` PU (shutdown/Hi-Z on reset or `SW1=OFF`), driven LOW via open-drain N-FET when `SW1=ON`. Power-off isolation prevents back-powering when `VCC=0 V`, with internal `1 MΩ` weak PD on A-port.
- **AC-Coupling Placement:** Place `2× 100 nF` `0402`/`0201` X7R AC caps on **`U1` TX (`E41`/`D41` → `U47.A1p/n` → `U4.37/35`)**. **Do NOT** place redundant series caps on **`RM520N-GL` TX (`U4.31/29` → `U47.B0p/n` → `U1.D42/C42`)** because `RM520N-GL` integrates internal TX AC caps (leave `0 Ω`/`100 nF` dual-footprint for Rel-19 forward compatibility).
- **Companion `USB 2.0` (`U10` `TS3USB221ARSER`):** `U1.AW6`/`AV6` (`USB20_HOST0_DP`/`DM`) → `U10` (gated by `SW1`) → `U4.7`/`U4.9`.

### `VCC_BB_3V7` Topology Lock: **`TPS22975DSGR`** *(Over `TPS62A06DRLR`)*
- **Derived `VBAT_SENSE → VSYS_NVDC` impedance:** `34.0 mΩ` (`0.1632 V` @ `4.80 A` from Rev A.2 budget).
- **`TPS22975DSGR` (`U9` Rev B, `TI SLVSDD0B`, `6 A` load switch directly off `VSYS_NVDC`):** `RON = 16 mΩ` typ (`27 mΩ` max proxy) + `15 mΩ` PCB = **`42.0 mΩ` max**, **`VBIAS` tied to `VSYS_NVDC`**, `ON` gated by `SW1` + `10 kΩ` PD, **`2× 220 µF` low-ESR polymer/tantalum (`<= 25 mΩ` ESR each) + `3× 22 µF` + `4× 100 nF` MLCCs** at `U4` pins `2/4/70/72/74`.
- **`TPS62A06DRLR` (rejected):** Synchronous buck-only (cannot boost above `VIN`); `37.5 mΩ` proxy + `15 mΩ` DCR + `15 mΩ` PCB = **`67.5 mΩ` max**, adding inductor cost/area and `2.2 MHz` switching ripple.

| Operating Point | `VSYS_NVDC` | `TPS22975DSGR` Min (Margin vs `3.135 V`) | `TPS62A06DRLR` Min (Margin vs `3.135 V`) |
| :--- | :---: | :---: | :---: |
| `VBAT=3.55 V`, `3.0 A` 5G burst + `1.8 A` sys | `3.387 V` | **`3.261 V` (`+126 mV`)** | `3.184 V` (`+49 mV`) |
| `VBAT=3.55 V`, `1.5 A` RedCap burst + `1.8 A` sys | `3.438 V` | **`3.375 V` (`+240 mV`)** | `3.337 V` (`+202 mV`) |
| `VBAT=3.70 V`, `3.0 A` 5G burst + `1.8 A` sys | `3.537 V` | **`3.411 V` (`+276 mV`)** | `3.334 V` (`+199 mV`) |
| Full charge `VREG=4.208 V` (light load) | `<= 4.36 V` | **`4.36 V` (`-40 mV` below `4.40 V` max)** | `3.70 V` |

> [!CAUTION]
> **Mandatory `M4` Charger Constraint:** When powering `U4` directly off `VSYS_NVDC` via `TPS22975DSGR`, **`BQ25890` `REG06` `VREG` MUST be capped at `<= 4.208 V` (`4.192 V` recommended)** so `VSYS_NVDC` stays `<= 4.36 V` (`< 4.40 V` M.2 abs max). Programming `VREG = 4.352 V` pushes `VSYS` to `~4.50 V` and **violates** the modem's upper rail rating!
> **Reverse-current note:** `TPS22975DSGR` lacks True Reverse Current Blocking (safe here because `U4` has zero independent power source; internal `230 Ω` QOD discharges `440 µF` with `τ = 101 ms` on `SW1` turn-off). Consider `TPS22976` (RCB) if a backup cell ever shares `VCC_BB_3V7`.

---

## 5. `U1` (`RK3588S`) `1,253`-Ball Audit & `26`-Ball `FU-009` Reconciliation

Programmatically verified from [rk3588s-ballmap-rev1.1.json](../rev-a-release/rk3588s-ballmap-rev1.1.json):
- **Total:** **`1,253`** balls — **`666` GND**, **`184` power** (`69` normalized rail groups), **`402` signal**, **`1` NC (`AK9`)**.
- **Rev A.2 Netlist Audit:** `170` wired (`151` signal, `16` power, `3` GND), **`0` nonexistent balls**, **`0` GND/power/signal conflicts**.
- **Added `M2` Copper Fanout Required:** All remaining `663` GND balls and `168` power balls (full per-rail MLCC + bulk targets in [silicon-bsdl-audit.json](silicon-bsdl-audit.json)), explicitly including:
  - **`USB30_HOST2` PHY rails:** `H34` (`PCIE20_SATA30_USB30_2_AVDD_1V8`), `J36` (`PCIE20_SATA30_USB30_2_AVDD_0V85`) — each `100 nF + 1 µF 0201/0402 X5R` + ferrite bead (`120 Ω @ 100 MHz`) + `4.7 µF`.
  - **`USB20` PHY rails:** `AT10` (`USB20_AVDD_3V3`), `AT11`/`AT12` (`USB20_DVDD_0V75`), `AT13`/`AT14` (`USB20_AVDD_1V8`).
  - **`USB30_HOST2` signals (all free in Rev A.2):** `C42` (`USB30_SSRXN`), `D42` (`USB30_SSRXP`), `D41` (`USB30_SSTXN`), `E41` (`USB30_SSTXP`).
- **`26/26` `FU-009` `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` Reconciliation:**
  - `5` freed in Rev B: `P40`, `R39`, `U37`, `U38` (old `SPI1_M2`), `AT39` (old `SDIO_M1`).
  - `3` moved to BootROM `FSPI_M2`: `AV38` (`CLK`), `AR38` (`D0`), **`AR37` (`D1`, Rev 1.1 typo closed)**.
  - `2` reserved Quad-SPI Phase 6 (NC across 4-ch `U43`): `AT38` (`D2`), `AT40` (`D3`).
  - `2` reassigned to `UART2_M0` (`1.5 Mbps` DDR blob console): `AH39`, `AH40`.
  - `10` retained AF-verified: `L40`/`G40`/`D38`/`L39` (`UART6_M1`), `AG38`/`AL38` (`UART0_M0`, shield per `FU-018` in `M2`), `AG37`/`AV22`/`AW22`/`AU23` (GPIOs).
  - **`4` flagged for `M2` schematic net-rename verification:** `AM2` (`DDR_CH0_A6_A`), `H1` (`DDR_CH0_A6_B`), `B7` (`DDR_CH1_A6_C`), `A33` (`DDR_CH1_A6_D`) — Rev A.2 netlist labels these `DRAM_CH*_ODT_CA_*`; confirm JEDEC LPDDR4X `CA6` vs `ODT_CA` ball mapping in `M2` KiCad schematic.
