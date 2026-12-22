# Rev B Silicon, BSDL & `ADR 0010` M.2 Key-B Audit (`M1` Round-2 Hardware Lock)

- **Base Commit:** `5d9ec88` (`revb-preorder-campaign`, Round-2 convergence)
- **ADRs:** [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](../../../docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)
- **Machine-Readable Companions:** [silicon-bsdl-audit.json](silicon-bsdl-audit.json) · [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) · [electrical-intent-revb.json](electrical-intent-revb.json)
- **Stackup Feasibility (`FU-009` Honest Scope):** **`PRELIMINARY_PENDING_M2_ROUTING`** — no extra layer is indicated by the `M1` ball/rail inventory, but `8L 1+N+1` HDI feasibility closes only after `M2` KiCad `0/0` DRC copper fanout of all `663` GND + `168` power balls and `90 Ω` `USB30_HOST2` routing.

---

## 1. `datasheet_checks_closed` Status Summary

| ID | Status | Finding | Primary Citation |
| :--- | :---: | :--- | :--- |
| `check_1_ar37_fspi_d1_m2` | **CLOSED** | `U1.AR37` (`GPIO3_A1`) confirmed as **`FSPI_D1_M2`** (AF5). Rockchip `RK3588S` Datasheet Rev 1.1 Table 2-1 duplicates `FSPI_D2_M2` on `AR37` as a vendor documentation typo (true `FSPI_D2_M2` = `AT38`/`GPIO3_A2`, `FSPI_D3_M2` = `AT40`/`GPIO3_A3`). | Upstream Linux `arch/arm64/boot/dts/rockchip/rk3588-base-pinctrl.dtsi` (`fspim2_pins`) |
| `check_2_bootrom_spi_nor_offset` | **CLOSED** | `RK3588S` BootROM SPI-NOR `idbloader` (`RKNS` V2 little-endian magic) offset confirmed at **`0x00008000`** (`32 KiB`) inside `boot_idb` (`0x00000000..0x00080000`, `512 KiB`). Mainline U-Boot uses the RK3588S-specific `rksd` image layout at `0x8000` inside unified `u-boot-rockchip-spi.bin` flashed at `0x0` (never manually split-flash `dd seek=64`). | Mainline U-Boot `arch/arm/dts/rk3588s-u-boot.dtsi` (`rksd` @ `0x8000`), `tools/rkcommon.c` (`RKNS` V2 magic), `doc/board/rockchip/rockchip.rst` |
| `check_3_ap_reset_sense_warm_reset` | **CLOSED** | **Structurally closed across all 5 reset vectors:** **`U3.PC2`** (LQFP-64 pin **`10`**, `FT_ha`, ext `10 kΩ` PD to `GND`) controls **`U24.WP_N` (pin 3)** fail-closed LOW with `SRP0=1` + Block Protect locking `0x00000000..0x01F80000` before `AP_NPOR` release (requires `QE=0` **`W25Q256JWEIM`** in `M2` BOM), blocking AP-side NOR tampering prior to any internal CRU warm reset. **`U3.PC4`** (pin **`24`**, `EXTI4`, `FT_ha`) monitors post-`U18` **`AP_NPOR`** (`U18.4 → U1.V42`, distinct from pre-`U18` `PMIC_RESETB` `U5.40 → U18.1`) as external-reset defense-in-depth. | Rockchip RK3588 TRM CRU/WDT/TSADC; ARM TF-A `plat/rockchip/rk3588`; Winbond `W25Q256JW` Rev J; ST `DS13737 Rev 10` Table 26 pp. 107, 110 |
| `check_4_stm32u575rit6_ds13737_lqfp64` | **CLOSED** | **All `64/64` pins** of `U3` `STM32U575RIT6` LQFP-64 non-SMPS reconciled directly against `ST DS13737 Rev 10` Table 26 (pp. 104–127) and Fig. 24 (p. 151): `23` Rev A.2 + `22` Rev B `u3_delta` (`45` wired) + `11` system/power/GND **including `VCAP` pin `30`** (`4.7 µF`, `ESR < 20 mΩ @ 3 MHz`, `>= 10 V`) + `8` verified spare GPIOs, full ST I/O structures, **`0` pin conflicts**, **`0` EXTI collisions**. | ST `DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 pp. 104–127, Fig. 12 p. 93, Fig. 24 p. 151 |
| `check_5_rk3588s_1253_ball_and_fu009_bsdl` | **CLOSED INVENTORY / PARTIAL `FU-009` (`M2`-GATED)** | `ball_inventory`: **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts); `preliminary_26_reconciliation`: **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`AM2`/`H1`/`B7`/`A33` explicitly OPEN pending `M2` LPDDR4X channel truth); `supply_rail_mapping`: **`MAPPED`** (`H34`=`PLDO2`, `J36`=`PLDO1`); `stackup_8l_feasibility`: **`PRELIMINARY_PENDING_M2_ROUTING`**. | `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (`sha256: 349512664de053b2...`) |

---

## 2. Structural Closure of `check_3` (All 5 Reset Vectors + `U24.WP_N`)

Because `RK3588S` `NPOR` (`V42`) is strictly an input, internal SoC resets (`PSCI SYSTEM_RESET` → `CRU_GLB_SRST_FST`, internal AP WDT, TSADC `TSHUT`) do **not** toggle `AP_NPOR` (`U18.4 → U1.V42`). Relying on `PC4` (`EXTI4`) alone leaves a TOCTOU window if a compromised AP rewrites `U24` before invoking `CRU_GLB_SRST_FST`.

- **Primary Structural Hardware Lock (`U3.PC2` → `U24.WP_N`):**
  - **`U3.PC2`** (LQFP-64 pin **`10`**, `FT_ha`, `DS13737 Rev 10 Table 26 p. 107` — chosen over `PC0`/`PC1` pins `8`/`9`, which are occupied by Rev A.2 `EC_I2C3` `FUSB302B @ 0x22`) drives **`U24.WP_N` (pin 3)** with an external **`10 kΩ` pull-down to `GND`** (fail-closed write-protected at reset).
  - **Winbond Silicon Requirement (`M2` BOM Lock):** Frozen Rev A.2 `W25Q256JWEIQ` (`'Q'` suffix) has factory-fixed `QE=1` (pin 3 permanently `IO2`, disabling `/WP`). Rev B `M2` Stage A **MUST** switch `U24` to pin-compatible **`W25Q256JWEIM`** (`'M'` suffix, `QE=0` default, identical `WSON-8 8×6 mm` footprint & `O0` openness).
  - **Protocol:** Before releasing `AP_NPOR` (`PB0=1`), `U3` configures `QE=0`, `SRP0=1`, `SRP1=0`, and Block Protect locking `boot_idb`/`boot_nor_a`/`boot_nor_b`/`recovery`/`env_meta_a`/`env_meta_b` (`0x00000000..0x01F80000`) and drives `PC2=LOW`. OTA writes to `U24` occur **only** while `U3` holds `AP_NPOR=LOW` (`PB0=0`), owns `U43` `A`-side (`SEL=0, EN_N=0`), raises `PC2=HIGH`, writes/verifies against `TROPIC01` (`U2`), and restores `PC2=LOW` prior to releasing `PB0=1`.
- **Distinct Reset Nets & External-Reset Defense-in-Depth (`U3.PC4` / `EXTI4`):**
  - Pre-`U18` net: **`PMIC_RESETB`** (`U5.40 → U18.1`, bidirectional RK806S reset isolated upstream of `U18` per `RK806S §4.1.4 p. 28`).
  - Post-`U18` net: **`AP_NPOR`** (`U18.4 → U1.V42`, sensed by `U3.PC4` pin `24`, `EXTI4`, `FT_ha`, ext `10 kΩ` PD).

| Reset Vector | Reaches `AP_NPOR` / `PC4`? | Hardware / Security Mitigation | Primary Citation |
| :--- | :---: | :--- | :--- |
| `PMIC_RESETB` (`U5.40 → U18.1`) | **Yes** | `U18.4` (`AP_NPOR`) falls → `PC4`/`EXTI4` ISR immediately deasserts `PB0=0` (latches hold across short pulses), re-acquires `U43`, re-verifies `U24` vs `U2`. | `RK806S Rev 1.5 §4.1.4 p. 28`; `netlist-spec.json` |
| EC `PB0` reset hold (`U3.26 → U18.2`) | **Yes** | Ext `10 kΩ` PD holds `AP_NPOR=0` fail-closed at POR, watchdog recovery, and EC-mediated OTA until `U24` attestation passes. | `ST DS13737 Rev 10 p. 110`; `TI SCES217AA` |
| PSCI `SYSTEM_RESET` (`CRU_GLB_SRST_FST`) | No | **Structurally closed by `U3.PC2 → U24.WP_N=LOW` + `SRP0=1` + `BP`:** AP cannot modify verified boot partitions; BootROM re-executes immutable attested NOR image. | `RK3588 TRM Ch.2 CRU`; TF-A `plat/rockchip/rk3588` |
| AP internal WDT (`wdt_glb_srst`) | No | Structurally closed by `U24.WP_N=LOW` immutable NOR + EC 60 s `ACK_BOOT_OK` rollback watchdog. | `RK3588 TRM Ch.2 CRU` & `Ch.16 WDT` |
| TSADC thermal shutdown (`TSHUT`) | CRU: No / PMIC: Yes | CRU path structurally closed by `U24.WP_N=LOW`; PMIC shutdown path additionally caught by `PC4`/`EXTI4` on restart. | `RK3588 TRM Ch.2 CRU` & `Ch.21 TSADC` |

---

## 3. Complete `64/64` `U3` (`STM32U575RIT6`, LQFP-64 Non-SMPS) `DS13737 Rev 10` Audit

Verified directly against `ST DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 (pp. 104–127), Fig. 12 (p. 93), and Fig. 24 (p. 151): **`23` Rev A.2 wired + `22` Rev B `u3_delta` (`45` wired) + `11` remaining system/power/GND (incl. `VCAP` pin `30`) + `8` verified spare GPIOs = `64/64`**, **`0` pin conflicts**, **`0` EXTI collisions**.

- **`VCAP` Pin `30` Requirement (`DS13737 Rev 10 Fig. 24 p. 151`):** `COUT = 4.7 µF ± 20%` (or `2× 2.2 µF`), `ESR < 20 mΩ @ 3 MHz`, rated voltage `>= 10 V`, placed directly at pin `30` to `GND`.
- **Mandatory `M4` Guards:**
  1. Never configure `PB4` (pin `56`, `NOR_MUX_EN_N`) as an `EXTI4` interrupt source (shares `EXTI4` mux with `PC4` `AP_RESET_SENSE`).
  2. Set `PWR_UCPDR.UCPD_DBDIS = 1` in early EC init so UCPD dead-battery `5.1 kΩ` `Rd` pull-downs on `PA15` (pin `50`, activated by `PB5`) and `PB15` (pin `36`, activated by `PB14`) are disabled (`DS13737 Rev 10 p. 130 fn. 4`).
  3. Mask `EXTI5` during `SW1` rising-edge debounce (`20 ms`) and clear `PWR_WUSR.WUF5` after enabling `WKUP5` active-LOW.

| Pin | Name | Type | ST I/O Struct | T26 Page | Disposition | Rev B Signal / Role |
| :---: | :--- | :---: | :---: | :---: | :--- | :--- |
| `1` | `VBAT` | `S` | `-` | `104` | `system_power` | `1V8_AON` + `100 nF` |
| `2` | `PC13` | `I/O` | `FT` | `105` | `spare_gpio` | Spare (backup-domain low-drive caveat fn. 3) |
| `3` | `PC14-OSC32_IN` | `I/O` | `FT_o` | `105` | `rev_a_wired` | `XTAL_32K_IN` (`Y2`) |
| `4` | `PC15-OSC32_OUT` | `I/O` | `FT_o` | `105` | `rev_a_wired` | `XTAL_32K_OUT` (`Y2`) |
| `5` | `PH0-OSC_IN` | `I/O` | `FT` | `107` | `spare_gpio` | Spare (no HSE) |
| `6` | `PH1-OSC_OUT` | `I/O` | `FT` | `107` | `spare_gpio` | Spare (no HSE) |
| `7` | `NRST` | `I/O` | `RST` | `107` | `rev_b_delta` | `EC_NRST` (SWD header + `100 nF`) |
| `8` | `PC0` | `I/O` | `FT_fha` | `107` | `rev_a_wired` | `EC_I2C3_SCL` (`FUSB302B 0x22`) |
| `9` | `PC1` | `I/O` | `FT_fhav` | `107` | `rev_a_wired` | `EC_I2C3_SDA` (`FUSB302B 0x22`) |
| **`10`** | **`PC2`** | `I/O` | **`FT_ha`** | `107` | **`rev_b_delta`** | **`U24_WP_N` (`O2`: `10 kΩ` PD → `U24.3` `/WP`)** |
| `11` | `PC3` | `I/O` | `FT_ha` | `107` | `spare_gpio` | Spare GPIO |
| `12` | `VSSA` | `S` | `-` | `107` | `system_power` | `GND` |
| `13` | `VDDA` | `S` | `-` | `108` | `system_power` | `1V8_AON` (ferrite + `100 nF` + `1 µF`) |
| `14` | `PA0` | `I/O` | `FT_hat` | `108` | `rev_a_wired` | `BTN_VOLUME_N` (`EXTI0`) |
| **`15`** | **`PA1`** | `I/O` | **`FT_hat`** | `108` | **`rev_b_delta`** | **`BB_RESET_N_DRV` (`O3`: OD NFET → M.2 pin `67` `RESET#`)** |
| `16` | `PA2` | `I/O` | `FT_ha` | `108` | `rev_a_wired` | `EC_LSCO_32K` (`U42`) |
| `17` | `PA3` | `I/O` | `TT_hav` | `109` | `rev_a_wired` | `BTN_POWER_N` (`EXTI3`) |
| `18` | `VSS` | `S` | `-` | `109` | `system_power` | `GND` |
| `19` | `VDD` | `S` | `-` | `109` | `system_power` | `1V8_AON` + `100 nF` |
| `20` | `PA4` | `I/O` | `TT_ha` | `109` | `rev_a_wired` | `EC_ROT_SPI_CS_N` (`AF5_SPI1`) |
| `21` | `PA5` | `I/O` | `TT_a` | `109` | `rev_a_wired` | `EC_ROT_SPI_SCK` (`AF5_SPI1`) |
| `22` | `PA6` | `I/O` | `FT_ha` | `109` | `rev_a_wired` | `EC_ROT_SPI_MISO` (`AF5_SPI1`) |
| `23` | `PA7` | `I/O` | `FT_fha` | `110` | `rev_a_wired` | `EC_ROT_SPI_MOSI` (`AF5_SPI1`) |
| **`24`** | **`PC4`** | `I/O` | **`FT_ha`** | `110` | **`rev_b_delta`** | **`AP_RESET_SENSE` (`EXTI4`, ext `10 kΩ` PD, post-`U18` `AP_NPOR`)** |
| **`25`** | **`PC5`** | `I/O` | **`FT_at`** | `110` | **`rev_b_delta`** | **`BB_RI_WAKE_WKUP5` (`EXTI5`/`WKUP5` active-LOW ← `U46` OR gate)** |
| `26` | `PB0` | `I/O` | `TT_ha` | `110` | `rev_a_wired` | `EC_AP_RST_REL_H` (`10 kΩ` PD → `U18.B`) |
| `27` | `PB1` | `I/O` | `FT_ha` | `111` | `rev_a_wired` | `EC_ROT_EC_OE` (`10 kΩ` PD → `U11.OE`) |
| `28` | `PB2` | `I/O` | `FT_hat` | `111` | `rev_a_wired` | `EC_ROT_AP_OE` (`10 kΩ` PD → `U20.OE`) |
| **`29`** | **`PB10`** | `I/O` | **`FT_fhv`** | `114` | **`rev_b_delta`** | **`BB_W_DISABLE1_N_DRV` (`O3`: OD NFET → M.2 pin `8` `W_DISABLE1#`)** |
| **`30`** | **`VCAP`** | `S` | `-` | `114` | **`system_power`** | **`C4`: `4.7 µF ±20%`, `ESR < 20 mΩ @ 3 MHz`, `>= 10 V` to `GND` (Fig. 24)** |
| `31` | `VSS` | `S` | `-` | `114` | `system_power` | `GND` |
| `32` | `VDD` | `S` | `-` | `114` | `system_power` | `1V8_AON` + `100 nF` |
| `33` | `PB12` | `I/O` | `FT_hav` | `115` | `rev_b_delta` | `EC_AP_INT_N` (`GPIO_OD`, `10 kΩ` PU to `1V8_AON`) |
| `34` | `PB13` | `I/O` | `FT_fa` | `115` | `rev_b_delta` | `I2C2_SCL` (`AF4_I2C2` `AP_EC_I2C @ 0x38`) |
| `35` | `PB14` | `I/O` | `FT_fda` | `115` | `rev_b_delta` | `I2C2_SDA` (`AF4_I2C2` `AP_EC_I2C @ 0x38`) |
| **`36`** | **`PB15`** | `I/O` | **`FT_c`** | `115` | **`rev_b_delta`** | **`BB_FULL_CARD_PWR_OFF_N_DRV` (`O3`: OD NFET → M.2 pin `6`; `UCPD_DBDIS=1`)** |
| `37` | `PC6` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_CELL` (`EXTI6`) |
| `38` | `PC7` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_WIFI` (`EXTI7`) |
| `39` | `PC8` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `EC_KILL_SW_MIC_N` (`EXTI8`) |
| `40` | `PC9` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `KILL_SW_CAM` (`EXTI9`) |
| `41` | `PA8` | `I/O` | `FT_hv` | `119` | `rev_a_wired` | `KILL_SW_GNSS` (polled `<= 250 ms`) |
| `42` | `PA9` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_TX` (`AF7_USART1`) |
| `43` | `PA10` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_RX` (`AF7_USART1`) |
| `44` | `PA11` | `I/O` | `FT_u` | `120` | `spare_gpio` | Spare GPIO |
| `45` | `PA12` | `I/O` | `FT_u` | `120` | `spare_gpio` | Spare GPIO |
| `46` | `PA13` | `I/O` | `FT` | `120` | `rev_b_delta` | `SWDIO` (`AF0_SWJ`) |
| `47` | `VSS` | `S` | `-` | `120` | `system_power` | `GND` |
| `48` | `VDDUSB` | `S` | `-` | `120` | `system_power` | `1V8_AON` + `100 nF` |
| `49` | `PA14` | `I/O` | `FT` | `120` | `rev_b_delta` | `SWCLK` (`AF0_SWJ`) |
| `50` | `PA15` | `I/O` | `FT_c` | `120` | `rev_b_delta` | `SPI3_NSS` (`AF6_SPI3` `U43.S1A`; `UCPD_DBDIS=1`) |
| `51` | `PC10` | `I/O` | `FT_a` | `121` | `rev_b_delta` | `SPI3_SCK` (`AF6_SPI3` `U43.S2A`) |
| `52` | `PC11` | `I/O` | `FT_ha` | `121` | `rev_b_delta` | `SPI3_MISO` (`AF6_SPI3` `U43.S4A`) |
| `53` | `PC12` | `I/O` | `FT_hav` | `121` | `rev_b_delta` | `SPI3_MOSI` (`AF6_SPI3` `U43.S3A`) |
| `54` | `PD2` | `I/O` | `FT` | `122` | `spare_gpio` | Spare GPIO |
| `55` | `PB3` | `I/O` | `FT_fa` | `124` | `rev_b_delta` | `NOR_MUX_SEL` (`10 kΩ` PD → `U43.SEL`) |
| `56` | `PB4` | `I/O` | `FT_fa` | `125` | `rev_b_delta` | `NOR_MUX_EN_N` (`10 kΩ` PU → `U43.EN_N`; never EXTI4!) |
| `57` | `PB5` | `I/O` | `FT_havd` | `125` | `rev_b_delta` | `PCM_MUX_SEL` (`10 kΩ` PD → `U45.SEL`) |
| `58` | `PB6` | `I/O` | `FT_fa` | `125` | `rev_a_wired` | `EC_I2C1_SCL` (`BQ25890`, `INA232×4`) |
| `59` | `PB7` | `I/O` | `FT_fhav` | `126` | `rev_a_wired` | `EC_I2C1_SDA` (`BQ25890`, `INA232×4`) |
| `60` | `PH3-BOOT0` | `I/O` | `FT` | `126` | `system_power` | `10 kΩ` PD to `GND` |
| `61` | `PB8` | `I/O` | `FT_f` | `126` | `rev_b_delta` | `MCLK_OSC_EN` (`10 kΩ` PD → `Y3.OE`) |
| `62` | `PB9` | `I/O` | `FT_f` | `126` | `spare_gpio` | Spare GPIO |
| `63` | `VSS` | `S` | `-` | `127` | `rev_a_wired` | `GND` |
| `64` | `VDD` | `S` | `-` | `127` | `rev_a_wired` | `1V8_AON` |

---

## 4. Complete `75/75` `M.2 Key-B 3052` Per-SKU Disposition (`C2` + `O3`)

> [!WARNING]
> **Pin `24` Defaults to `VDDIO_1V8` (Power Output) on BOTH SKUs:**
> Both **`RM520N-GL`** (`Hardware Design V1.0`, Table 5 p. 20: `VDDIO_1V8`, `50 mA` PO) **and** **`RM255C-GL`** (`Hardware Design V1.0.0 Prelim`, Table 27 p. 48: *"This pin is defined as VDDIO_1V8 by default and can also be used as PCM_DOUT"*) drive pin `24` as a **`1.8 V` power output by default**. All **`4× 0 Ω` `R_PCM_*` straps MUST remain DNP** on `RM520N-GL` **and** default/unverified `RM255C-GL` builds; populate only after verifying voice firmware mode, electrical direction, and startup behavior. Also note **`CONFIG_2` (pin `75`)** is **internally grounded** on `RM255C-GL` (Table 26 p. 47) vs NC on `RM520N-GL` — keeping host `NM-0R` / NC is safe for both.

- **`U48` (`TPS22918DBVR`, already in BOM) → `VDD_BB_1V8_SW`:** `SW1`-gated `1.8 V` switch off `1V8_AON` (`150 Ω` QOD discharges to `0 V` when `SW1=OFF`). Sources ALL `U4`-side `1.8 V` pull-ups (`pin 6`, `pin 8`, `pin 23`) with **`0 µA` back-powering** when `SW1=OFF`.
- **Control Terminations (`{6, 8, 23, 67}`):**
  - **Pin `6` (`FULL_CARD_POWER_OFF#`, int `100 kΩ` PD, `VIHmin = 1.19 V`, LOW=OFF):** `10 kΩ` PU to **`VDD_BB_1V8_SW`** (`1.636 V > 1.19 V` when `SW1=ON`; `0 V` when `SW1=OFF`) + open-drain NFET from **`U3.PB15` (pin `36`, `FT_c`)** holding pin `6` LOW for `>= 20 ms` after `VCC_BB_3V7` settles.
  - **Pin `8` (`W_DISABLE1#`, active-LOW Airplane):** `10 kΩ` PU to **`VDD_BB_1V8_SW`** + open-drain NFET from **`U3.PB10` (pin `29`, `FT_fhv`)** (`0 µA` when `SW1=OFF`).
  - **Pin `23` (`WAKE_ON_WAN#`, OD active-LOW `1 s` pulse):** `10 kΩ` PU to **`VDD_BB_1V8_SW`** → `U46.A` (`SN74LVC1G32DBVR` OR gate).
  - **Pin `67` (`RESET#`, int `1.8 V` PU, active-LOW):** Open-drain NFET from **`U3.PA1` (pin `15`, `FT_hat`)** (`200–400 ms` pulse per `RM520N` Table 12; `0 µA` when `SW1=OFF`).
- **Full `75/75` Pin Map (`1..75` exact per-SKU rows stored in `rev-b-pinmux-delta.json` & `silicon-bsdl-audit.json`):**

| Pins | Signal / Group | `RM520N-GL` (`V1.0` Released) | `RM255C-GL` (`V1.0.0` Prelim) | Rev B Carrier Disposition |
| :--- | :--- | :--- | :--- | :--- |
| `1, 21` | `CONFIG_3, CONFIG_0` | NC internally | NC internally | `NM-0R` / NC |
| `69` | `CONFIG_1` | **GND internally** | **GND internally** | `M2_CONFIG_1_0R` / NC |
| `75` | `CONFIG_2` | NC internally | **GND internally (Table 26)** | `M2_CONFIG_2_DNP` (`NM-0R` / NC — safe for both) |
| `2, 4, 70, 72, 74` | `VCC` | `3.135–4.40 V` (`3 A` cont) | `3.135–4.40 V` (`3 A` cont / `4 A` peak) | **`VCC_BB_3V7`** (`U9` `TPS259470ARPWR`) |
| `3, 5, 11, 27, 33, 39, 45, 51, 57, 71, 73` | `GND` (11 pins) | Ground | Ground | `GND` |
| `12–19` | Mechanical Notch (8 pos) | Key-B Notch | Key-B Notch | No contacts |
| `6` | `FULL_CARD_POWER_OFF#` | DI, int `100 kΩ` PD | DI, int `100 kΩ` PD | `10 kΩ` PU to `VDD_BB_1V8_SW` + OD NFET (`U3.PB15`) |
| `7, 9` | `USB_DP, USB_DM` | USB 2.0 `D+`/`D-` | USB 2.0 `D+`/`D-` | `U10` (`TS3USB221ARSER`) ↔ `U1.AW6`/`AV6` |
| `8` | `W_DISABLE1#` | DI, int `100 kΩ` PU `1.8 V` | DI `1.8 V` RF disable | `10 kΩ` PU to `VDD_BB_1V8_SW` + OD NFET (`U3.PB10`) |
| `10` | `LED_WWAN#` | OD `VCC` | OD `VCC` | TP / optional LED to `VCC_BB_3V7` only |
| `20, 22, 28` | `PCM_CLK/DIN/SYNC` | `RESERVED` (NC) | Optional `PCM_*` (`1.8 V`) | `0 Ω` **DNP** straps `R_PCM_CLK/DIN/SYNC` |
| `23` | `WAKE_ON_WAN#` | OD active-LOW `1 s` | OD active-LOW `1 s` | `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46` (`1G32`) → `U3.PC5` |
| **`24`** | **`VDDIO_1V8` / `PCM_DOUT`** | **`VDDIO_1V8` (`50 mA` PO default!)** | **`VDDIO_1V8` default** (optional `PCM_DOUT`) | `0 Ω` **DNP** strap `R_PCM_DOUT` (**DNP on both!**) |
| `25` | `DPR*` | DI `1.8 V` SAR DPR | DI `1.8 V` SAR DPR | NC / TP `BB_DPR_TP` |
| `26` | `W_DISABLE2#*` | DI, int `100 kΩ` PU GNSS disable | DI `1.8 V` GNSS disable (Table 19) | NC / TP `BB_W_DISABLE2_N_TP` |
| `29, 31, 35, 37` | `USB_SS_TX/RX` | USB 3.1 Gen 1 (int TX AC caps) | `RESERVED` (USB 2.0 only) | `U47` (`TMUXHS4212IRKSR`) ↔ `U1.C42/D42/D41/E41` |
| `30, 32, 34, 36, 66` | `USIM1_*` (5 pins) | `1.8/3.0 V` ISO 7816-3 | `1.8/3.0 V` ISO 7816-3 | `USIM1_*` → `J2` (`22 Ω` + TVS) |
| `40, 42, 44, 46, 48` | `USIM2_*` (5 pins) | Secondary SIM2 | Secondary SIM2 | NC (single-SIM Rev B carrier) |
| `41, 43, 47, 49, 50, 52, 53, 54, 55` | PCIe Lanes/Sidebands/Refclk (9 pins) | PCIe | PCIe Gen 2 | **INTENTIONALLY NC** (`PROD-SEC-02` zero-DMA) |
| `38, 60, 62, 64` | `WLAN_TX_EN`, `N79_TX_EN`, `COEX_*` | `1.8 V` coex | `1.8 V` coex | NC (zero cross-domain radio bridge) |
| `56, 58` | `RFFE_CLK, RFFE_DATA` | `1.8 V` MIPI RFFE | `1.8 V` MIPI RFFE | NC |
| `59, 61, 63, 65, 68` | `RESERVED` (5 pins) | `RESERVED` | `RESERVED` | NC (Quectel Table 5 Note 1) |
| `67` | `RESET#` | DI, int `1.8 V` PU | DI, int `1.8 V` PU | OD NFET (`U3.PA1` pin `15`; `0 µA` when `SW1=OFF`) |
| MHF4 | RF Connectors | `ANT0`–`ANT3` (Table 29: `ANT1`+L5, `ANT3`+L1) | 2023 Prelim Table 28: `ANT0_MAIN`/`ANT2_DRX`/`ANT1_GNSS` *(2024 copy: `ANT1_MAIN`/`ANT4_DRX`/`ANT5_GNSS` — reconcile against production SKU PDF in `M2`)* | On-module MHF4 pigtails |

---

## 5. `U46` (`SN74LVC1G32DBVR`), `U47` (`TMUXHS4212IRKSR`), `U10` Symmetry & `H34`/`J36` (`C3` + `O1`)

### `U46` Wake Gate: **`SN74LVC1G32DBVR` (2-Input Positive-OR, `TI SCES219W`, `Ioff`-Rated)**
- Replaces inverted `SN74LVC1G08DBVR` AND gate. Powered from `1V8_AON` (`dom_ec`).
- `A` (pin `1`) = `BB_WAKE_ON_WAN_N` (`U4.23` with `10 kΩ` PU to **`VDD_BB_1V8_SW`**, `0 µA` back-powering when `SW1=OFF`).
- `B` (pin `2`) = `KILL_CELL_ACTIVE_H` (`U39A` `SN74AUP2G14DCKR` inverted `SW1`: `1` when killed, `0` when enabled).
- `Y` (pin `4`) = `A OR B` → `U3.PC5` (`WKUP5`/`EXTI5`, configured **`GPIO_ACTIVE_LOW`** in `firmware/ec/boards/openphone_ec_revb.overlay`).

| `SW1` | `KILL_CELL_ACTIVE_H` (`B`) | `VDD_BB_1V8_SW` | `WAKE_ON_WAN#` (`U4.23`) | `U46.A` | `PC5` (`Y = A OR B`) | Result |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `0` (OFF) | `1` | `0.0 V` | `0` | `0` | **`1` (HIGH)** | De-asserted HIGH (zero wake, `0 µA` back-power) |
| `0` (OFF) | `1` | `0.0 V` | `1` | `1` | **`1` (HIGH)** | De-asserted HIGH |
| `0` (OFF) | `1` | `0.0 V` | `float` | `0` | **`1` (HIGH)** | De-asserted HIGH |
| `1` (ON) | `0` | `1.8 V` | `1` | `1` | **`1` (HIGH)** | Idle HIGH |
| `1` (ON) | `0` | `1.8 V` | `float` (OD released) | `1` | **`1` (HIGH)** | Idle HIGH |
| `1` (ON) | `0` | `1.8 V` | `0` (`1 s` pulse) | `0` | **`0` (LOW)** | Valid falling-edge `EXTI5`/`WKUP5` wake |

- **Transition timing:** On `SW1: 1 → 0` while idle, `U39A` drives `B` HIGH in `< 10 ns` before `VDD_BB_1V8_SW` decays, keeping `PC5` monotonically `1 → 1` (zero phantom falling edge). On `SW1: 0 → 1`, `M4` masks `EXTI5` during `20 ms` `SW1` debounce and clears `WUF5`.

### `U47` (`TMUXHS4212IRKSR`), `U10` (`TS3USB221ARSER`) & `U1` PHY Rails (`H34`/`J36`)
- **`U47` (`TI SLASEP7A`):** Explicitly listed in `1V8_AON.sinks` (`1.71–1.98 V` `1.8 V` mode); mandatory reserved pins **`1` (`RSVD1`) and `10` (`RSVD2`) tied to `1V8_AON`** (§5); `SEL` (pin `9`) tied LOW (`A ↔ B`); **`OEn` (pin `2`) driven push-pull (`GPIO_PP`) by `U39A` `CELL_USB_nOE` (`KILL_CELL_ACTIVE_H`)** with `10 kΩ` PU `R20` to `1V8_AON`. Relies strictly on **active-supply shutdown (`VCC=1V8_AON, OEn=VCC`: `ISTDN <= 5 µA`, `IHIZ,HS <= 5 µA`, §6.5)** — never claims `VCC=0 Ioff`. **`HD3SS3212IRKSR` removed as `1.8 V` drop-in** (requires `2.7–3.6 V` + level-shifted `OEn`).
- **`U10` Symmetry:** `AP_AW6/AV6` (`VDD_3V3_IO` USB2 PHY rail) → `U10.8/7` ↔ `U10.1/2` (`U10_1DP/1DN_BB_USB_DP/DM`) → `U4.7/9`; `U10.6` (`OE`) driven push-pull by `U39A` `CELL_USB_nOE` (`SW1_BB_USB2_ISO_OEN`). Split companion USB (`xHCI` `USB30_HOST2` for SS vs `EHCI` `USB20_HOST0` for HS/EDL/RedCap) documented for `M5`.
- **`U1` USB3 PHY Rails (Zero Conflict with Rev A.2 `RK806S-5`):**
  - **`H34` (`PCIE20_SATA30_USB30_2_AVDD_1V8`)** → **`VDD_USB3_PHY_1V8`** from `RK806S-5 U5` **`PLDO2`** (`1.8 V ± 3%`, `300 mA` max, free in Rev A.2) + ferrite (`120 Ω @ 100 MHz`) + `4.7 µF + 1 µF + 100 nF`.
  - **`J36` (`PCIE20_SATA30_USB30_2_AVDD_0V85`)** → **`VDD_USB3_PHY_0V85`** from `RK806S-5 U5` **`PLDO1`** (`0.85 V ± 3%`, `500 mA` max, free in Rev A.2, **independent of `VDD_CPU_BIG_0V85` CPU DVFS**) + ferrite + `4.7 µF + 1 µF + 100 nF`.

---

## 6. `U9` (`TI TPS259470ARPWR`) True RCB eFuse & Re-Derived `VSYS_NVDC` Envelope (`C1` + `O4`)

- **Selected Part (`U9`):** **`TI TPS259470ARPWR`** (`TI SLVSFC9C`, May 2026; `VQFN-HR 10-pin RPW 2.0×2.0 mm`, Active Production, `-40..+125 °C`, `5.5 A` cont, **True Reverse-Current Blocking** integrated back-to-back ideal-diode FETs, `VREVTH = -29.3 mV` typ, `IREVLKG(OFF) = 4.86 µA` typ). Replaces non-RCB `TPS22975DSGR`.
- **Exact Resistances:** `BQ25890` `BATFET` `RON = 11 mΩ` typ / **`19.0 mΩ` max** (`-40..+125 °C`, `TI SLUSC86D §8.5 p. 11`) + `15.0 mΩ` shunt/connector/PCB = **`34.0 mΩ` max** (`VBAT_PACK → VSYS_NVDC`). `TPS259470ARPWR` `RON = 28.2 mΩ` typ (`25 °C`) / **`45.0 mΩ` max** (`2.7–23 V, 3 A, -40..+125 °C`, `TI SLVSFC9C §6.5 p. 9`) + `15.0 mΩ` `>= 3 mm` VCC copper = **`60.0 mΩ` max** (`VSYS_NVDC → U4 VCC`).
- **Hardware Overvoltage Lockout (`OVLO`, pin `2`):** `R_OV1 = 258 kΩ 0.1%` / `R_OV2 = 100 kΩ 0.1%` (`ratio 3.580 ± 0.0052`), `VOV(R) = 1.183 / 1.200 / 1.223 V` → **`V_OVLO(R) = 4.229 V` min / `4.296 V` typ / `4.385 V` max (`+15 mV` min / `+104 mV` typ below `4.40 V` M.2 limit, `1.2 µs` typ)**.
- **Declared `electrical-intent-revb.json` & DTS Bounds:** `VCC_BB_3V7` = **`3.76 V ± 16.5%`** → **`3.1396–4.3804 V`** (`>= 3.135 V` and `<= 4.385 V < 4.40 V`), `i_rated_ma = 5500 mA`, `load_ma_steady = 450 mA`, `load_ma_burst = 4000 mA` (`72.7% < 85%`).
- **`VSYS_NVDC` & `VBAT_PACK` Burst Reconciliation:** Algebraic `Σ sinks` = `3.40 A` (`U5`) + `4.00 A` (`U9` peak) + `0.65 A` (`U29`) = **`8.05 A`**. Under the explicit coexistence de-rating policy (`U5 <= 2.5 A` + `U29 <= 0.5 A` during `<= 1 s` `4.0 A` cellular peak), coincident burst = **`7.00 A`** (`<= 7.65 A` = `85%` of `BQ25890` `9.0 A <= 1 s` `IBAT(FET_OCP)` per `SLUSC86D §8.3`; steady `1.75 A <= 5.0 A` buck / `6.0 A` cont BATFET). Bench bring-up **requires USB-PD `9 V/3 A` (`27 W`) or `12 V/3 A` (`36 W`)**.
- **Mandatory `M4` EC Low-Battery & `VREG` Policy:**
  - Cap `BQ25890 REG06 <= 4.192 V` (`4.144 V` recommended for `>= 85 mV` zero-load margin below `V_OVLO(R)min = 4.229 V`; never `4.352 V`).
  - Battery-only `VBAT_SENSE < 3.65 V` → EC signals AP TX back-off (`<= 1.5 A` cap, `+213 mV` margin at `3.55 V`).
  - Battery-only `VBAT_SENSE < 3.55 V` → EC deliberately inhibits cellular (`BB_W_DISABLE1_N=LOW` / `BB_FULL_CARD_PWR_OFF_N=LOW`). Backup hardware `U9.EN/UVLO` falling cutoff at `VSYS = 3.25 V` (rising `3.58 V`).

### Complete Worst-Case Dropout & OVP Matrix (`R_VBAT_VSYS = 34 mΩ`, `R_U9_PCB = 60 mΩ` @ `125 °C`)

| Case (`VBAT_PACK`, Mode) | `0.0 A` | `1.5 A` | `3.0 A` (`RM520N` cont) | `4.0 A` (`RM255C` peak) | Policy / Hardware Action |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `3.2725 V` batt-only (`I_sys=1.8 A`) | `3.211 V` | `3.070 V` (`-65 mV`) | `2.929 V` (`-206 mV`) | `2.835 V` (`-300 mV`) | **EC INHIBIT (`< 3.55 V`)** + HW UVLO |
| `3.55 V` batt-only (`I_sys=1.8 A`) | `3.489 V` | **`3.348 V` (`+213 mV`)** | `3.207 V` (`+72 mV`) | `3.113 V` (`-22 mV`) | **EC TX back-off `<= 1.5 A`** (`< 3.65 V`) |
| `3.60 V` batt-only (`I_sys=1.8 A`) | `3.539 V` | `3.398 V` (`+263 mV`) | `3.257 V` (`+122 mV`) | `3.163 V` (`+28 mV`) | **EC TX back-off `<= 1.5 A`** (`< 3.65 V`) |
| **`3.65 V` batt-only (`I_sys=1.8 A`)** | **`3.589 V`** | **`3.448 V` (`+313 mV`)** | **`3.307 V` (`+172 mV`)** | **`3.213 V` (`+78 mV`)** | **Full 5G/RedCap operating floor (`>= 3.135 V`)** |
| `3.65 V` batt-only (`I_sys=2.5 A` heavy) | `3.565 V` | `3.424 V` (`+289 mV`) | `3.283 V` (`+148 mV`) | `3.189 V` (`+54 mV`) | Operating PASS (`>= 3.135 V`) |
| `3.70 V` batt-only (`I_sys=1.8 A`) | `3.639 V` | `3.498 V` (`+363 mV`) | `3.357 V` (`+222 mV`) | `3.263 V` (`+128 mV`) | Operating PASS (`>= 3.135 V`) |
| `4.35 V` batt-only (`I_sys=1.8 A`) | **`4.289 V` (OVLO)** | `4.148 V` | `4.007 V` | `3.913 V` | Unloaded protected by `OVLO <= 4.385 V` |
| `3.2725 V` adapter (`SYS_MIN=3.7 V`) | `3.700 V` | `3.610 V` (`+475 mV`) | `3.520 V` (`+385 mV`) | `3.460 V` (`+325 mV`) | Operating PASS (USB-PD `9 V/3 A`) |
| `4.144 V` adapter (`EC VREG rec`, `0 A`) | **`4.214 V` max** | `4.124 V` | `4.034 V` | `3.974 V` | Zero nuisance OVLO (`< 4.229 V` min) |
| `4.208 V` adapter (`POR/WDT`, `0 A`) | **`4.299 V` max** | `4.209 V` | `4.119 V` | `4.059 V` | Bounded `<= 4.385 V < 4.40 V` by `U9` OVLO |
| `4.35 V` adapter (`SLUSC86D` `4.42 V`) | **OVLO OFF (`1.2 µs`)** | `<= 4.330 V` | `<= 4.240 V` | `<= 4.180 V` | **Protected `< 4.40 V` by `U9` OVLO** |

- **Ripple Budget (`< 100 mV` limit, `RM520N` Table 36 & `RM255C` Table 35):** `2× 220 µF` low-ESR polymer (`<= 25 mΩ` each = `12.5 mΩ` parallel) + `3× 22 µF` X5R + Quectel MLCC array (`100 nF..4.7 pF`) + `5 V` TVS: `< 10 mVpp` steady + `37.5–50 mV` ESR step (`3–4 A`) + `~25–35 mV` loop droop = `< 85 mVpp` (`< 100 mV`).
- **Edge Cases Covered:** Hot insertion (`dV/dt` `4.7 nF` → `~0.51 A` inrush into `506 µF`), charger watchdog/POR (`4.208 V` bounded by `OVLO <= 4.385 V`), forbidden `VREG = 4.352 V` / `4.35 V` pack (blocked in `1.2 µs`), source collapse with charged `440 µF` bulk (true RCB `VREVTH = -29.3 mV`, `4.86 µA` typ off-leakage), and `SW1=OFF` (`EN/UVLO=0 V`, `ISD = 4.4 µA` typ).

---

## 7. `U1` (`RK3588S`) `1,253`-Ball Inventory, `FU-009` Scope & `M2` Truth Queue (`C5`)

- **`ball_inventory`:** **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts; extracted from `RK3588S` Datasheet Rev 1.1, no independent BSDL file cited).
- **`preliminary_26_reconciliation`:** **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`22/26` closed; **`AM2`, `H1`, `B7`, `A33`** remain explicitly **OPEN** pending `M2` LPDDR4X channel truth vs `H9HCNNNCPMMLXR-NEE` — never resolved via cosmetic rename).
- **`supply_rail_mapping`:** **`MAPPED`** (incl. `H34` = `RK806S-5 PLDO2` `VDD_USB3_PHY_1V8` and `J36` = `RK806S-5 PLDO1` `VDD_USB3_PHY_0V85`).
- **`stackup_8l_feasibility`:** **`PRELIMINARY_PENDING_M2_ROUTING`** (closes only at `M2` `0/0` DRC).
- **`M2` Stage A `ComponentTruth` Pinning Queue (`PENDING_M2_TRUTH_PIN`):** `U4` (`RM520N-GL -AA` + production `RM255C-GL`), `U9` (`TPS259470ARPWR`, `TI SLVSFC9C`), `U24` (`W25Q256JWEIM` `QE=0` upgrade), `U46` (`SN74LVC1G32DBVR`, `TI SCES219W`), `U47` (`TMUXHS4212IRKSR`, `TI SLASEP7A`).
