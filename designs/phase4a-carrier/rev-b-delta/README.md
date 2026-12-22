# Phase 4a Rev B Interface Delta (`ADR 0009`)

This directory captures the **pre-fab Rev B interface delta** derived read-only from the frozen Rev A.2 Gate 1 baseline (`../rev-a-release/electrical-intent.json`) without modifying any frozen Rev A.2 artifacts.

## Contents

- [electrical-intent-revb.json](electrical-intent-revb.json) — Schema-valid `ElectricalIntent` (`0.1.0`) incorporating all 6 `ADR 0009` hardware/software seams, `memory.boot_nor.U24`, `U43`–`U46`, `Y3`, `D5`, updated `kill_sw_cell.isolated_signals[]`, and `bus_links[]`.
- [boot-nor-mux.json](boot-nor-mux.json) — Break-before-make `1.8 V` `TMUX1574PWR` (`U43`) ownership contract for `W25Q256JWEIQ` (`U24`).
- [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) — Machine-readable table of every moved/added `U1` (`RK3588S`) ball and `U3` (`STM32U575RIT6` LQFP-64 non-SMPS) pin, including silicon/datasheet verification flags.
- [rk3588s-openphone-revb.dts](rk3588s-openphone-revb.dts) — Deterministically exported by `fw-hil-mcp export` from `electrical-intent-revb.json` (byte-for-byte parity checked by `scripts/check_revb_dts_contract.py`).
- [stm32u575_openphone_revb.overlay](stm32u575_openphone_revb.overlay) — Deterministically exported Zephyr EC overlay including `openphone_ec_buses` (`ec_i2c1` with TI `INA232` `openphone,min-sda-hold-ns = <100>;`, `ec_spi3`, `ec_uart1`, `ap_ec_i2c`) and `openphone_ec_gpios`.

## The 6 `ADR 0009` Delta Items

1. **`U3` debug headers:** `1.8 V` 10-pin SWD (`PA13`/`PA14`/`NRST`) + EC debug UART (`USART1`: `PA9`/`PA10`).
2. **`U1` MaskROM USB2 OTG0 + AP console:** `AY11`/`AY10` (`DP`/`DM`), `AU7` (`REXT` `200 Ω`), `AV10` (`VBUSDET`), `AW15` (`SARADC_IN0_BOOT`), `D5` (`TPD4E05U06DQAR` ESD), and freed `UART2_M0` (`AH39`/`AH40`, `1.5 Mbps` stock `rk3588_ddr_*` console) after moving `AP_CAM_I2C` to `I2C6_M0` (`AG39`/`AL40`).
3. **`U24` BootROM `FSPI_M2` + EC-verify mux:** Move `W25Q256JWEIQ` (`U24`) from non-BootROM `SPI1_M2` to `FSPI_M2` (`AR38`, `AR37`, `AT38`, `AT40`, `AV38`, `AU34`) behind `U43` (`TMUX1574PWR`, `1.8 V` break-before-make) arbitrated by `U3` (`SPI3`: `PA15`/`PC10`–`PC12`, `SEL` `PB3` ext `10 kΩ` PD, `EN_N` `PB4` ext `10 kΩ` PU).
4. **`AP_EC_I2C` + `EC_AP_INT_N` (`3` wires):** `U1` `I2C2_M0` (`AK39`/`AM40`) ↔ `U3` `I2C2` (`PB13`/`PB14` @ `0x38`, `1.8 V`) and `U3` `PB12` OD → `U1` `AC37` (`GPIO0_B0_z`, wake-capable).
5. **Hardware `1.8 V` PCM voice + AP-sleep clock:** `U1` `I2S0` (`M42`/`P39`/`P41`/`N42`) ↔ `U8` (`ES8316`), `U44` (`TXU0204PWR`, `SW1`-gated `Ioff` isolator for `U4` PCM), `U45` (`TMUX1574PWR` `2:1` audio mux, `SEL` `PB5` ext `10 kΩ` PD), and `Y3` (`12.288 MHz` local osc, `OE` `PB8` ext `10 kΩ` PD).
6. **`SW1`-isolated modem `RI` wake-on-ring:** `U4` `RI` gated by `U46` (`SN74LVC1G08DBVR`) into `U3` `PC5` (pin `25`, `WKUP5`).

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
