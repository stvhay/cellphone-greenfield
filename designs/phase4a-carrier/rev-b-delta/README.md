# Phase 4a Rev B Interface Delta (`ADR 0009`)

This directory captures the **pre-fab Rev B interface delta** derived read-only from the frozen Rev A.2 Gate 1 baseline (`../rev-a-release/electrical-intent.json`) without modifying any frozen Rev A.2 artifacts.

## Contents

- [electrical-intent-revb.json](electrical-intent-revb.json) — Schema-valid `ElectricalIntent` (`0.1.0`) incorporating all `ADR 0009` & `ADR 0010` (`D11`) hardware/software seams, active `memory.boot_nor.U24` (`W25Q256JWEIM`), `U9` (`TPS552892RYQR`), `U43`–`U53`, `Y3`, `D5`, updated `kill_sw_cell.isolated_signals[]`, and `bus_links[]`.
- [boot-nor-mux.json](boot-nor-mux.json) — Break-before-make `1.8 V` `TMUX1574PWR` (`U43`) ownership contract for `U24` (active Rev B `W25Q256JWEIM`).
- [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) — Machine-readable table of every moved/added `U1` (`RK3588S`) ball and `U3` (`STM32U575RIT6` LQFP-64 non-SMPS) pin, including silicon/datasheet verification flags.
- [rk3588s-openphone-revb.dts](rk3588s-openphone-revb.dts) — Deterministically exported by `fw-hil-mcp export` from `electrical-intent-revb.json` (byte-for-byte parity checked by `scripts/check_revb_dts_contract.py`).
- [stm32u575_openphone_revb.overlay](stm32u575_openphone_revb.overlay) — Deterministically exported Zephyr EC overlay including `openphone_ec_buses` (`ec_i2c1` with TI `INA232` `openphone,min-sda-hold-ns = <100>;`, `ec_spi3`, `ec_uart1`, `ap_ec_i2c`) and `openphone_ec_gpios`.

## The 6 `ADR 0009` Delta Items

1. **`U3` debug headers:** `1.8 V` 10-pin SWD (`PA13`/`PA14`/`NRST`) + EC debug UART (`USART1`: `PA9`/`PA10`).
2. **`U1` MaskROM USB2 OTG0 + AP console:** `AY11`/`AY10` (`DP`/`DM`), `AU7` (`REXT` `200 Ω`), `AV10` (`VBUSDET`), `AW15` (`SARADC_IN0_BOOT`), `D5` (`TPD4E05U06DQAR` ESD), and freed `UART2_M0` (`AH39`/`AH40`, `1.5 Mbps` stock `rk3588_ddr_*` console) after moving `AP_CAM_I2C` to `I2C6_M0` (`AG39`/`AL40`).
3. **`U24` (`W25Q256JWEIM`) BootROM `FSPI_M2` + EC-verify mux (`U43` `TMUX1574PWR`), `U53` latch & `AP_ALIVE_EC`:** Move `U24` (active Rev B **`W25Q256JWEIM`**, `QE=0` default, JEDEC `EFh 80h 19h`; frozen Rev A.2 `W25Q256JWEIQ` untouched) from non-BootROM `SPI1_M2` to BootROM `FSPI_M2` behind `U43` (`TMUX1574PWR`, `1.8 V` break-before-make, TI Table 1: `SEL=0` selects `A`, `SEL=1` selects `B`, `EN_N=1` Hi-Z):
   - **`A`-side (`S1A–S4A`, `SEL=0` via ext `10 kΩ` PD on `U3.PB3` → EC owns at reset):** `U3` `SPI3` (`PA15` `CS_N`, `PC10` `SCK`, `PC12` `MOSI`, `PC11` `MISO`).
   - **`B`-side (`S1B–S4B`, `SEL=1` → AP owns after handoff):** `U1` `FSPI_M2` (`AU34` `CS0N`, `AV38` `CLK`, `AR38` `D0`, `AR37` `D1`).
   - **`D`-side (`D1–D4`):** `U24` (`CS_N`, `CLK`, `DI_IO0`, `DO_IO1`). **`U24.3` `/WP` (`IO2`) is driven fail-closed LOW by `U3.PC2` (pin `10`, ext `10 kΩ` PD)** locking SR-1/SR-2/SR-3 and `0x00000000..0x01F7FFFF` during normal OS (HIGH only during EC-attested `recovery` Updater Mode); `HOLD_N` (`IO3`) is tied HIGH to `1V8_AON` via `10 kΩ` PU; `U1` `AT38`/`AT40` (`D2`/`D3`) are marked `RESERVED_QUAD_SPI_PHASE6` and NOT connected across `U43`. `EN_N` (`U3.PB4`) has ext `10 kΩ` PU (Hi-Z isolated at reset). **`U53` (`SN74LVC1G74DCUR`, `CLK = U3.PB9`)** hardware-latches `PMIC_RESETB`, and **`AP_ALIVE_EC` (`U1.D39` → `U3.PD2` `EXTI2`)** catches all internal CRU/WDT/TSHUT resets in `< 10 µs`.
4. **`AP_EC_I2C` + `EC_AP_INT_N` (`3` wires):** `U1` `I2C2_M0` (`AK39`/`AM40`) ↔ `U3` `I2C2` (`PB13`/`PB14` @ `0x38`, `1.8 V`) and `U3` `PB12` OD → `U1` `AC37` (`GPIO0_B0_z`, wake-capable).
5. **Hardware `1.8 V` PCM voice + AP-sleep clock:** `U44` (**`TXU0304PWR`**, `3+1` fixed-direction `Ioff` isolator, already in Rev A.2 BOM as `U11`/`U20`, `OE` gated by `SW1` `KILL_SW_CELL` + ext `10 kΩ` PD) isolates `U4` (`EG25-G` MiniPCIe pins `45/47/49/51`, PCM slave) from `U45` (`TMUX1574PWR` `2:1` audio mux). `U8` (`ES8316`, clocked by `Y3` `12.288 MHz` local osc enabled by `U3.PB8` `EC_AUD_MCLK_EN`) is PCM clock master driving `BB_PCM_CLK` (`U44.A1 → B1Y`), `BB_PCM_SYNC` (`U44.A2 → B2Y`), and `BB_PCM_DIN` (`U44.A3 → B3Y`, codec TX → modem RX), while `U4` drives `BB_PCM_DOUT` (`U44.B4 → A4Y`, modem TX → codec RX). `U45` routes `D`-side (`D1–D4` = `U8` `SCLK`/`LRCK`/`DSDIN`/`ASDOUT`) to `A`-side (`SEL=0` default via `10 kΩ` PD on `U3.PB5`: `S1A`/`S2A` = `U1.M42`/`P39` `I2S0_SCLK`/`LRCK`, `S3A` = `U1.P41` `I2S0_SDO0` → `D3` `U8.DSDIN`, `S4A` = `U1.N42` `I2S0_SDI0` ← `D4` `U8.ASDOUT`) or `B`-side (`SEL=1` voice call: `S1B`/`S2B` = `U44.A1`/`A2` `BB_PCM_CLK`/`SYNC`, `S3B` = `U44.A4Y` `BB_PCM_DOUT` modem TX → `D3` `U8.DSDIN` codec RX, `S4B` = `U44.A3` `BB_PCM_DIN` modem RX ← `D4` `U8.ASDOUT` codec TX), preserving strictly one driver per net in both modes. `SW3` (`U12`/`U19`) stays upstream of `U8.LIN1`.
6. **`SW1`-and-`U9.PG`-isolated modem wake, `M.2 Key-B` `USB 3.0` (`U47`), regulated `3.79 V` `U9` (`TPS552892RYQR`) & `U51` `J36` `0.85 V` LDO:** `U49` (`SN74LVC1G08DBVR`, `KILL_SW_CELL AND U9.PG` → `BB_PWR_GOOD_SW`) gates `U48` (`TPS22918DBVR`, `45/60 Ω` QOD → `VDD_BB_1V8_SW`), `U3.PA11` (`EXTI11`, `Tpr >= 120 ms`), and `U50` (`SN74LVC1G14DBVR`) → `U46` (`SN74LVC1G32DBVR` positive-OR gate) → `U3.PC5` (`WKUP5`, active-LOW); `U52` (`SN74LVC1G17DBVR` on `VDD_BB_1V8_SW`) drives M.2 pin `6` non-inverting from `U3.PB15`. See [SILICON-BSDL-AUDIT.md](SILICON-BSDL-AUDIT.md) and [ADR 0010](../../../docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md).

## 4 Pre-Fab Silicon / Datasheet Catches

1. **`FSPI_M2` boot relocation & `AR37` label check:** Rev A.2 wired `U24` to non-BootROM `SPI1_M2` (`P40`/`R39`/`U37`/`U38`) and occupied `SDIO_M1` (`AR38`/`AR37`/`AT38`/`AT39`/`AT40`/`AV38`). Moving `U25` (`LBEE5HY1MW`) to `SDMMC` (`AR1`/`AU1`/`AV2`/`AR2`/`AV1`/`AT1`) frees BootROM `FSPI_M2`. **Action for Rev B schematic review:** verify datasheet §2.4 label on ball `AR37` (`FSPI_D2_M2` vs `FSPI_D1_M2`, since the extracted `rk3588s-ballmap-rev1.1.json` carries `FSPI_D2_M2` on both `AR37` and `AT38`).
2. **Full `U1` power/ground/BSDL audit still required in Rev B copper spin:** This JSON delta locks functional interface pinmux only; the full `RK3588S` 1253-ball power/ground/decoupling fanout and `DS13737_REV10_CHECK_AT_REVB_BSDL` (`STM32U575RIT6` LQFP-64 non-SMPS) must still be verified during Rev B KiCad schematic/PCB spin.
3. **`UART2_M0` stock DDR blob console:** Moving `AP_CAM_I2C` off `AH39`/`AH40` to `I2C6_M0` (`AG39`/`AL40`) restores Rockchip's default `1.5 Mbps` `UART2_M0` debug output for `rk3588_ddr_*` SPL bring-up.
4. **MaskROM USB2 OTG0 recovery strap:** Routing `AY11`/`AY10` alone is insufficient; `AU7` (`REXT` `200 Ω`), `AV10` (`VBUSDET`), and `AW15` (`SARADC_IN0_BOOT`) plus `D5` (`TPD4E05U06DQAR` ESD) are required for reliable `2207:350b` MaskROM recovery.

## Verification

```sh
python3 scripts/check_revb_dts_contract.py
# Optional when CG_SOLVER_HOST is configured:
python3 scripts/check_revb_dts_contract.py --remote
```
