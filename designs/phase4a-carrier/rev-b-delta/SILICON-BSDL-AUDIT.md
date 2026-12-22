# Rev B Silicon, BSDL & `ADR 0010` M.2 Key-B Audit (`M1` Round-3 Hardware Lock — `D11`)

- **Base Commit:** `d937190` (`revb-preorder-campaign`, Round-3 architectural reframe per `D11`)
- **ADRs:** [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](../../../docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)
- **Machine-Readable Companions:** [silicon-bsdl-audit.json](silicon-bsdl-audit.json) · [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) · [electrical-intent-revb.json](electrical-intent-revb.json)
- **Stackup Feasibility (`FU-009` Honest Scope):** **`PRELIMINARY_PENDING_M2_ROUTING`** — no extra layer is indicated by the `M1` ball/rail inventory, but `8L 1+N+1` HDI feasibility closes only after `M2` KiCad `0/0` DRC copper fanout of all `666` GND + `184` power balls and `90 Ω` `USB30_HOST2` routing.

---

## 1. `datasheet_checks_closed` Status Summary

| ID | Status | Finding | Primary Citation |
| :--- | :---: | :--- | :--- |
| `check_1_ar37_fspi_d1_m2` | **CLOSED** | `U1.AR37` (`GPIO3_A1`) confirmed as **`FSPI_D1_M2`** (AF5). Rockchip `RK3588S` Datasheet Rev 1.1 Table 2-1 duplicates `FSPI_D2_M2` on `AR37` as a vendor documentation typo (true `FSPI_D2_M2` = `AT38`/`GPIO3_A2`, `FSPI_D3_M2` = `AT40`/`GPIO3_A3`). | Upstream Linux `arch/arm64/boot/dts/rockchip/rk3588-base-pinctrl.dtsi` (`fspim2_pins`) |
| `check_2_bootrom_spi_nor_offset` | **CLOSED** | `RK3588S` BootROM SPI-NOR `idbloader` (`RKNS` V2 little-endian magic) offset confirmed at **`0x00008000`** (`32 KiB`) inside `boot_idb` (`0x00000000..0x00080000`, `512 KiB`). Mainline U-Boot uses the RK3588S-specific `rksd` image layout at `0x8000` inside unified `u-boot-rockchip-spi.bin` flashed at `0x0` (never manually split-flash `dd seek=64`). | Mainline U-Boot `arch/arm/dts/rk3588s-u-boot.dtsi` (`rksd` @ `0x8000`), `tools/rkcommon.c` (`RKNS` V2 magic), `doc/board/rockchip/rockchip.rst` |
| `check_3_ap_reset_sense_warm_reset` | **CLOSED** | **Structurally closed across ALL `5` reset vectors × `4` flash states:** Active Rev B `U24` switched to **`W25Q256JWEIM`** (`QE=0` default, JEDEC `EFh 80h 19h`) with `U3.PC2` (pin `10`, ext `10 kΩ` PD) holding `/WP=LOW` + `SRL=0, SRP=1, WPS=0, CMP=1, TB=0, BP[3:0]=0100b` locking SR-1/SR-2/SR-3 (`01h`/`31h`/`11h`) and Blocks `0..503` (`0x00000000..0x01F7FFFF`, lower `63/64`); **`U53` (`SN74LVC1G74DCUR`)** latches `PMIC_RESETB` pulses `>= 6.2 ns` until `U3.PB9` clocks release; **`AP_ALIVE_EC` (`U1.D39` → `U3.PD2` `EXTI2` prio `0`)** catches internal CRU/WDT/TSHUT resets in `< 10 µs` before BootROM probes FSPI or falls back to eMMC/SD, runs `ABh` + `RDSR1.BUSY` poll (up to `2.5 s`) + `66h`/`99h`, verifies SR locks & `U24` vs `U2`; `U3.PC4` (`EXTI4`) retains external defense-in-depth; signed OTA uses **EC-attested `recovery` Updater Mode**. | Winbond `W25Q256JW SPI Rev J` (`2021-03-10`) §7.1.1 p. 17, §7.1.4 p. 18, §7.1.11 p. 22, §8.1.1 p. 25, §8.2.5 p. 33, §8.2.35 p. 63, §8.2.50 p. 77, AC p. 84, §10.6–10.7 pp. 94–96; TI `SCES794G` §6.6–6.7 p. 7; RK3588 TRM Ch. 2–3; ST `DS13737 Rev 10` Table 26 pp. 107, 110, 122, 126 |
| `check_4_stm32u575rit6_ds13737_lqfp64` | **CLOSED** | **All `64/64` pins** of `U3` `STM32U575RIT6` LQFP-64 non-SMPS reconciled directly against `ST DS13737 Rev 10` Table 26 (pp. 104–127) and Fig. 24 (p. 151): `23` Rev A.2 + `25` Rev B `u3_delta` (`48` wired, adding `PA11` pin `44` `BB_PWR_GOOD_SW` `EXTI11`, `PD2` pin `54` `AP_ALIVE_EC` `EXTI2`, `PB9` pin `62` `EC_AP_RST_LATCH_CLK`) + `11` system/power/GND **including `VCAP` pin `30`** (`4.7 µF`, `ESR < 20 mΩ @ 3 MHz`, `>= 10 V`) + `5` verified spare GPIOs = **`64/64`**, **`0` pin conflicts**, **`0` EXTI collisions** (`10` unique IRQ EXTI lines: `0, 2, 3, 4, 5, 6, 7, 8, 9, 11`; `PA8` polled). | ST `DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 pp. 104–127, Fig. 12 p. 93, Fig. 24 p. 151 |
| `check_5_rk3588s_1253_ball_and_fu009_bsdl` | **CLOSED INVENTORY / PARTIAL `FU-009` (`M2`-GATED)** | `ball_inventory`: **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts); `preliminary_26_reconciliation`: **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`AM2`/`H1`/`B7`/`A33` OPEN pending `M2` LPDDR4X channel truth); `supply_rail_mapping`: **`PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2`** (`H34` = `RK806S-5 PLDO2` `1.80 V` Slot 5; `J36` = dedicated **`U51` `TI TPS74601PDRVR`** `0.85 V` LDO off `VDD_3V3_IO` Slot 5; `PLDO1` removed); `stackup_8l_feasibility`: **`PRELIMINARY_PENDING_M2_ROUTING`**. | `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (`sha256: 349512664de053b2...`); `RK806S Rev 1.5 Table 4-3 p. 31`; TI `SBVS337A` |

---

## 2. Structural Closure of `check_3` (`W25Q256JWEIM`, `U53` Latch, `AP_ALIVE_EC` & EC-Attested Updater Mode)

### 2.1 Active Rev B `U24 = W25Q256JWEIM` (Primary Winbond `W25Q256JW SPI Rev J` Verification)
- **Active Rev B Switch:** Active Rev B `memory.boot_nor.U24` in `electrical-intent-revb.json` is switched immediately to **`W25Q256JWEIM`** (`O0` openness, `PENDING_M2_TRUTH_PIN`; frozen Rev A.2 `w25q256jweiq.component-truth.json` untouched).
- **Verified Primary Citations (`Winbond W25Q256JW SPI Rev J`, Publication Release Date March 10, 2021):**
  1. **Ordering & JEDEC ID (§7.1.4 p. 18, §8.1.1 p. 25, §10.6 p. 94, §10.7 p. 96):** `W25Q256JWEIM` (`E` = 8-pad WSON `8×6 mm`, `I` = `-40..+85 °C`, `M` = **`QE = 0` programmable factory default**, top marking `25Q256JWEM`, `/WP` & `/HOLD` active in Standard/Dual SPI; JEDEC `9Fh` ID = **`EFh 80h 19h`** vs `EFh 60h 19h` on `-IQ`, which has factory-fixed `QE=1` disabling `/WP`; upstream Linux `spi-nor/winbond.c` & mainline U-Boot `spi-nor-ids.c` distinguish `w25q256jwm` `EFh 80h 19h`).
  2. **Status Register Protection (§7.1.1 p. 17 & §8.2.5 p. 33):** All three Status and Configuration Registers — **SR-1 (`01h`: `SRP, TB, BP[3:0]`), SR-2 (`31h`: `CMP, LB[3:1], QE, SRL`), AND SR-3 (`11h`: `DRV1, DRV0, WPS, ADP`)** — are governed by the hardware protection table. With **`SRL=0, SRP=1, /WP=0`**, ALL Status Register writes (`01h`, `31h`, `11h`, including volatile `50h` writes attempting to flip `WPS` or `ADP`) are **Hardware Protected** and ignored while `U3.PC2 = LOW`.
  3. **Memory Protection Row (§7.1.11 p. 22, `WPS = 0, CMP = 1`):** Exact row **`TB=0, BP3=0, BP2=1, BP1=0, BP0=0`** (`BP[3:0] = 0100b`) protects **Blocks `0 thru 503` = `00000000h–01F7FFFFh` (`32,256 KB`, Lower `63/64`)**, leaving **only `0x01F80000..0x01FFFFFF`** (`512 KiB`, Blocks `504..511`, `tropic01_nv_reserved`) unprotected.
  4. **Flash Recovery AC Timings (§8.2.35 p. 63, §8.2.50 p. 77, AC Table p. 84):** `ABh` Release Power-Down `tRES1 <= 30 µs`; `D8h` 64 KB Block Erase `tBE2 = 200 ms typ / 2,000 ms max` (EC polls `RDSR1.BUSY` up to **`2,500 ms`**); `66h`/`99h` Software Reset `tRST <= 30 µs` (exits volatile `B7h` 4-byte `ADS=1` back to `ADP=0` 3-byte mode); `tWHSL >= 20 ns`, `tSHWL >= 100 ns`, `tW <= 30 ms`.

### 2.2 Hardware `PMIC_RESETB` Latch (`U53`) & Internal-Reset Detector (`AP_ALIVE_EC`)
- **`U53` (`TI SN74LVC1G74DCUR`, `TI SCES794G` Sep 2021, 8-pin VSSOP `DCU`, `1V8_AON`, `Ioff`, `PENDING_M2_TRUTH_PIN`):**
  - `PRE_N` (pin `7`) = `1V8_AON`, `D` (pin `2`) = `1V8_AON`, **`CLR_N` (pin `6`) = `PMIC_RESETB` (`U5.40`)**, **`CLK` (pin `1`) = `U3.PB9` (`EC_AP_RST_LATCH_CLK`, pin `62`, `FT_f`, ext `10 kΩ` PD)**, **`Q` (pin `5`) → `U18.1`** (`AP_NPOR = U53.Q AND U3.PB0`).
  - Latches LOW on ANY `PMIC_RESETB` pulse **`>= 6.2 ns @ 1.8 V`** (`t_pd <= 12.9 ns`, `SCES794G §6.6–6.7 p. 7`) vs `RK806S-5` `RESETB >= 5 ms` (`> 800,000×` margin) — immune to EC ISR latency. `U3.PC4` (`EXTI4`) remains external post-`U18` `AP_NPOR` monitor.
- **`AP_ALIVE_EC` (`U1.D39` → `U3.PD2`):**
  - **`U1.D39`** (`SPI2_CLK_M0/GPIO1_A6_d`, fixed `1.8 V` **`VCCIO1_1V8`** already wired on `H31` to `1V8_AON` in Rev A.2, hardware `_d` reset pull-down, resets to input-PD on `CRU_GLB_SRST_FST`, `CRU_GLB_SRST_SND`, `soc_wdt_rstn`, `soc_tsadc_rstn` per `RK3588 TRM Ch. 2–3`) + ext `10 kΩ` PD to `GND` (`τ ≈ 150 ns`) → **`U3.PD2` (LQFP-64 pin `54`, `FT`, `EXTI2`, NVIC prio `0`)**.
  - Verified SPL/U-Boot drives HIGH (Linux `gpio-hog` holds HIGH). Once armed, ANY falling edge fires `EXTI2` in `< 10 µs` → `PB0=0` (`AP_NPOR=LOW` before BootROM probes FSPI or falls back to eMMC/SD), reclaims `U43`, runs **`ABh` + `tRES1` (`30 µs`) + `RDSR1.BUSY` poll (up to `2.5 s`) + `66h`/`99h` (`30 µs`)**, verifies `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b`, re-verifies `U24` vs `TROPIC01`, and re-releases `AP_NPOR`.

### 2.3 Complete `5`-Vector × `4`-Flash-State Reset Matrix (with `M4`/`M6` Virtual-HIL Closure Cases)

| Reset Vector | Detection / Latch | `normal` Flash | `B9h` Deep Power-Down | `D8h` Erase-Busy (`0x01F80000`) | `B7h` Volatile 4B Mode | Primary Citation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`PMIC_RESETB`** (`U5.40`) | `U53.CLR_N` latches `Q=0` (`>= 6.2 ns`); `PC4` `EXTI4` + `PD2` `EXTI2` | Holds `AP_NPOR=0`; `U3` reclaims `U43`, verifies SR & `U24` vs `U2`, clocks `PB9`, releases `PB0=1` | `U3` runs `ABh` + `tRES1` (`30 µs`) before verify → zero eMMC fallback | `U3` polls `RDSR1.BUSY` up to `2.5 s` (`> tBE2 2.0 s`), then `66h`/`99h` & verify | `U3` runs `66h`/`99h` (`30 µs`) restoring `ADP=0` 3B mode before handoff | `RK806S §4.1.4 p. 28`; `SCES794G p. 7`; Winbond Rev J p. 63/77/84 |
| **`EC_PB0` Reset Hold** | `U3.PB0` (ext `10 kΩ` PD) gates `U18.2=0` | Deterministic `AP_NPOR=0` hold for POR, rollback, OTA relock | `ABh` + `tRES1` (`30 µs`) on `U43` `A`-side | `RDSR1.BUSY` poll up to `2.5 s` before `66h`/`99h` | `66h`/`99h` (`30 µs`) restores 3B mode | `DS13737 p. 110`; `SCES217AA`; Winbond Rev J |
| **PSCI `CRU_GLB_SRST_FST`** | `AP_ALIVE_EC` (`U1.D39` → `U3.PD2` `EXTI2` prio `0`, `< 10 µs` → `PB0=0`) | `PB0=0` before BootROM FSPI probe; `PC2=LOW` blocked tampering; full re-verify | `PD2` drops `PB0=0` `< 10 µs`; `U3` sends `ABh` + `tRES1` → zero eMMC/SD fallback | `PD2` drops `PB0=0` `< 10 µs`; `U3` polls `BUSY` `<= 2.5 s` + `66h`/`99h` → zero fallback | `PD2` drops `PB0=0` `< 10 µs`; `U3` runs `66h`/`99h` clearing `ADS=1` | `RK3588 TRM Ch. 2–3`; TF-A `pmu.c`; Winbond Rev J §7.1.1/§7.1.11 |
| **AP Internal WDT** (`soc_wdt_rstn`) | `AP_ALIVE_EC` (`U1.D39` → `U3.PD2` `EXTI2` prio `0`, `< 10 µs` → `PB0=0`) | `PB0=0` `< 10 µs`; full `U24` re-verify + `60 s × 3` rollback watchdog | `ABh` + `tRES1` (`30 µs`) before verify → zero fallback | `BUSY` poll `<= 2.5 s` + `66h`/`99h` → zero fallback | `66h`/`99h` (`30 µs`) restores 3B mode | `RK3588 TRM Ch. 2 & 16`; Winbond Rev J |
| **TSADC `TSHUT`** (`soc_tsadc_rstn` / PMIC) | CRU: `AP_ALIVE_EC` (`PD2` `< 10 µs`); PMIC: `U53` latch + `PC4` | Both CRU & PMIC paths hold `AP_NPOR=0` for full `U24` re-verify | `ABh` + `tRES1` (`30 µs`) before verify → zero fallback | `BUSY` poll `<= 2.5 s` + `66h`/`99h` → zero fallback | `66h`/`99h` (`30 µs`) restores 3B mode | `RK3588 TRM Ch. 2 & 21`; `SCES794G`; Winbond Rev J |

### 2.4 EC-Attested `recovery` Updater Mode (`Challenger R2-3` Closure)
1. **Stage (Normal OS, `PC2=LOW`):** Normal OS (`openphone-ota`) cannot write `0x00000000..0x01F7FFFF` (hardware BP-locked). It stages the signed update bundle on eMMC, sends `REQUEST_UPDATER_MODE` over `AP_EC_I2C` (`0x38`), and reboots.
2. **EC Verify & Grant (`U3`):** `U3` holds `AP_NPOR=0`, **refuses updater mode if any unobserved `AP_ALIVE_EC` reset fault is latched**, verifies immutable `recovery` FIT in `U24` against `TROPIC01` + monotonic floor, marks `OTA_UPDATER_GRANTED` in `GET_BOOT_STATUS`, raises **`PC2=HIGH` solely for this single verified `recovery` boot** (`120 s` updater WDT), hands `U43` to `B`-side, and boots `recovery`.
3. **Attested Write (`recovery`):** EC-attested `recovery` verifies the staged bundle signature, writes **only** the inactive `boot_nor` slot + paired alternating `env_meta` (preserving *"never clobber a newer OTA record"*), and sends `FINISH_UPDATER_REBOOT`.
4. **EC Relock & Re-Verify (`U3`):** `U3` immediately drives `PB0=0`, reclaims `U43` `A`-side, runs `ABh` + `BUSY` poll + `66h`/`99h`, re-applies `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b` (`0x00000000..0x01F7FFFF`), drives `PC2=LOW`, re-verifies vs `TROPIC01`, and boots the new slot (rolling back on failure).

---

## 3. Complete `64/64` `U3` (`STM32U575RIT6`, LQFP-64 Non-SMPS) `DS13737 Rev 10` Audit

Verified directly against `ST DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 (pp. 104–127), Fig. 12 (p. 93), and Fig. 24 (p. 151): **`23` Rev A.2 wired + `25` Rev B `u3_delta` (`48` wired) + `11` system/power/GND (incl. `VCAP` pin `30`) + `5` verified spare GPIOs = `64/64`**, **`0` pin conflicts**, **`0` EXTI collisions** (`10` unique IRQ EXTI lines: `0, 2, 3, 4, 5, 6, 7, 8, 9, 11`; `PA8` polled).

- **`VCAP` Pin `30` Requirement (`DS13737 Rev 10 Fig. 24 p. 151`):** `COUT = 4.7 µF ± 20%` (or `2× 2.2 µF`), `ESR < 20 mΩ @ 3 MHz`, rated voltage `>= 10 V`, placed directly at pin `30` to `GND`.
- **Mandatory `M4` EXTI & UCPD Guards:**
  1. Never configure `PB4` (pin `56`, `NOR_MUX_EN_N`) as `EXTI4` (`PC4` owns `EXTI4`), `PC2` (pin `10`, `U24_WP_N`) as `EXTI2` (`PD2` owns `EXTI2`), or `PB9` (pin `62`, `EC_AP_RST_LATCH_CLK`) as `EXTI9` (`PC9` owns `EXTI9`).
  2. Set `PWR_UCPDR.UCPD_DBDIS = 1` in early EC init so UCPD dead-battery `5.1 kΩ` `Rd` pull-downs on `PA15` (pin `50`) and `PB15` (pin `36`) are disabled after boot (`DS13737 Rev 10 p. 130 fn. 4`; during EC reset, `Rd` + `100 kΩ` PD beneficially reinforce `PB15=0` → `U52=0` → pin `6 = 0 V`).
  3. Mask `EXTI5` during `BB_PWR_GOOD_SW` rising-edge debounce (`20 ms`), clear `PWR_WUSR.WUF5`, and enforce `Tpr >= 120 ms` on `PA11` `EXTI11` rising edge before asserting `PB15=1`.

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
| **`10`** | **`PC2`** | `I/O` | **`FT_ha`** | `107` | **`rev_b_delta`** | **`U24_WP_N` (`10 kΩ` PD → `U24.3` `/WP` on `W25Q256JWEIM`; output-only, never `EXTI2`)** |
| `11` | `PC3` | `I/O` | `FT_ha` | `107` | `spare_gpio` | Spare GPIO |
| `12` | `VSSA` | `S` | `-` | `107` | `system_power` | `GND` |
| `13` | `VDDA` | `S` | `-` | `108` | `system_power` | `1V8_AON` (ferrite + `100 nF` + `1 µF`) |
| `14` | `PA0` | `I/O` | `FT_hat` | `108` | `rev_a_wired` | `BTN_VOLUME_N` (`EXTI0`) |
| **`15`** | **`PA1`** | `I/O` | **`FT_hat`** | `108` | **`rev_b_delta`** | **`BB_RESET_N_DRV` (OD NFET → M.2 pin `67` `RESET#`)** |
| `16` | `PA2` | `I/O` | `FT_ha` | `108` | `rev_a_wired` | `EC_LSCO_32K` (`U42`) |
| `17` | `PA3` | `I/O` | `TT_hav` | `109` | `rev_a_wired` | `BTN_POWER_N` (`EXTI3`) |
| `18` | `VSS` | `S` | `-` | `109` | `system_power` | `GND` |
| `19` | `VDD` | `S` | `-` | `109` | `system_power` | `1V8_AON` + `100 nF` |
| `20` | `PA4` | `I/O` | `TT_ha` | `109` | `rev_a_wired` | `EC_ROT_SPI_CS_N` (`AF5_SPI1`) |
| `21` | `PA5` | `I/O` | `TT_a` | `109` | `rev_a_wired` | `EC_ROT_SPI_SCK` (`AF5_SPI1`) |
| `22` | `PA6` | `I/O` | `FT_ha` | `109` | `rev_a_wired` | `EC_ROT_SPI_MISO` (`AF5_SPI1`) |
| `23` | `PA7` | `I/O` | `FT_fha` | `110` | `rev_a_wired` | `EC_ROT_SPI_MOSI` (`AF5_SPI1`) |
| **`24`** | **`PC4`** | `I/O` | **`FT_ha`** | `110` | **`rev_b_delta`** | **`AP_RESET_SENSE` (`EXTI4`, ext `10 kΩ` PD, post-`U18` `AP_NPOR`)** |
| **`25`** | **`PC5`** | `I/O` | **`FT_at`** | `110` | **`rev_b_delta`** | **`BB_RI_WAKE_WKUP5` (`EXTI5`/`WKUP5` active-LOW ← `U46` OR gate w/ `U50`)** |
| `26` | `PB0` | `I/O` | `TT_ha` | `110` | `rev_a_wired` | `EC_AP_RST_REL_H` (`10 kΩ` PD → `U18.B`) |
| `27` | `PB1` | `I/O` | `FT_ha` | `111` | `rev_a_wired` | `EC_ROT_EC_OE` (`10 kΩ` PD → `U11.OE`) |
| `28` | `PB2` | `I/O` | `FT_hat` | `111` | `rev_a_wired` | `EC_ROT_AP_OE` (`10 kΩ` PD → `U20.OE`) |
| **`29`** | **`PB10`** | `I/O` | **`FT_fhv`** | `114` | **`rev_b_delta`** | **`BB_W_DISABLE1_N_DRV` (OD NFET → M.2 pin `8` `W_DISABLE1#`)** |
| **`30`** | **`VCAP`** | `S` | `-` | `114` | **`system_power`** | **`C4`: `4.7 µF ±20%`, `ESR < 20 mΩ @ 3 MHz`, `>= 10 V` to `GND` (Fig. 24)** |
| `31` | `VSS` | `S` | `-` | `114` | `system_power` | `GND` |
| `32` | `VDD` | `S` | `-` | `114` | `system_power` | `1V8_AON` + `100 nF` |
| `33` | `PB12` | `I/O` | `FT_hav` | `115` | `rev_b_delta` | `EC_AP_INT_N` (`GPIO_OD`, `10 kΩ` PU to `1V8_AON`) |
| `34` | `PB13` | `I/O` | `FT_fa` | `115` | `rev_b_delta` | `I2C2_SCL` (`AF4_I2C2` `AP_EC_I2C @ 0x38`) |
| `35` | `PB14` | `I/O` | `FT_fda` | `115` | `rev_b_delta` | `I2C2_SDA` (`AF4_I2C2` `AP_EC_I2C @ 0x38`) |
| **`36`** | **`PB15`** | `I/O` | **`FT_c`** | `115` | **`rev_b_delta`** | **`BB_FULL_CARD_PWR_OFF_N` (non-inv push-pull via `U52` `SN74LVC1G17` → M.2 pin `6`; `100 kΩ` PD; `UCPD_DBDIS=1`; `Tpr >= 120 ms`)** |
| `37` | `PC6` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_CELL` (`EXTI6`) |
| `38` | `PC7` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_WIFI` (`EXTI7`) |
| `39` | `PC8` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `EC_KILL_SW_MIC_N` (`EXTI8`) |
| `40` | `PC9` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `KILL_SW_CAM` (`EXTI9`) |
| `41` | `PA8` | `I/O` | `FT_hv` | `119` | `rev_a_wired` | `KILL_SW_GNSS` (polled `<= 250 ms`) |
| `42` | `PA9` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_TX` (`AF7_USART1`) |
| `43` | `PA10` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_RX` (`AF7_USART1`) |
| **`44`** | **`PA11`** | `I/O` | **`FT_u`** | `120` | **`rev_b_delta`** | **`BB_PWR_GOOD_SW` (`EXTI11` ← `U49` `SW1 AND U9.PG`; clears `PB15=0` on fall, `Tpr >= 120 ms` on rise)** |
| `45` | `PA12` | `I/O` | `FT_u` | `120` | `spare_gpio` | Spare GPIO |
| `46` | `PA13` | `I/O` | `FT` | `120` | `rev_b_delta` | `SWDIO` (`AF0_SWJ`) |
| `47` | `VSS` | `S` | `-` | `120` | `system_power` | `GND` |
| `48` | `VDDUSB` | `S` | `-` | `120` | `system_power` | `1V8_AON` + `100 nF` |
| `49` | `PA14` | `I/O` | `FT` | `120` | `rev_b_delta` | `SWCLK` (`AF0_SWJ`) |
| `50` | `PA15` | `I/O` | `FT_c` | `120` | `rev_b_delta` | `SPI3_NSS` (`AF6_SPI3` `U43.S1A`; `UCPD_DBDIS=1`) |
| `51` | `PC10` | `I/O` | `FT_a` | `121` | `rev_b_delta` | `SPI3_SCK` (`AF6_SPI3` `U43.S2A`) |
| `52` | `PC11` | `I/O` | `FT_ha` | `121` | `rev_b_delta` | `SPI3_MISO` (`AF6_SPI3` `U43.S4A`) |
| `53` | `PC12` | `I/O` | `FT_hav` | `121` | `rev_b_delta` | `SPI3_MOSI` (`AF6_SPI3` `U43.S3A`) |
| **`54`** | **`PD2`** | `I/O` | **`FT`** | `122` | **`rev_b_delta`** | **`AP_ALIVE_EC` (`EXTI2` NVIC prio `0` ← `U1.D39` `GPIO1_A6_d`, ext `10 kΩ` PD)** |
| `55` | `PB3` | `I/O` | `FT_fa` | `124` | `rev_b_delta` | `NOR_MUX_SEL` (`10 kΩ` PD → `U43.SEL`) |
| `56` | `PB4` | `I/O` | `FT_fa` | `125` | `rev_b_delta` | `NOR_MUX_EN_N` (`10 kΩ` PU → `U43.EN_N`; never `EXTI4`!) |
| `57` | `PB5` | `I/O` | `FT_havd` | `125` | `rev_b_delta` | `PCM_MUX_SEL` (`10 kΩ` PD → `U45.SEL`) |
| `58` | `PB6` | `I/O` | `FT_fa` | `125` | `rev_a_wired` | `EC_I2C1_SCL` (`BQ25890`, `INA232×4`) |
| `59` | `PB7` | `I/O` | `FT_fhav` | `126` | `rev_a_wired` | `EC_I2C1_SDA` (`BQ25890`, `INA232×4`) |
| `60` | `PH3-BOOT0` | `I/O` | `FT` | `126` | `system_power` | `10 kΩ` PD to `GND` |
| `61` | `PB8` | `I/O` | `FT_f` | `126` | `rev_b_delta` | `MCLK_OSC_EN` (`10 kΩ` PD → `Y3.OE`) |
| **`62`** | **`PB9`** | `I/O` | **`FT_f`** | `126` | **`rev_b_delta`** | **`EC_AP_RST_LATCH_CLK` (`10 kΩ` PD → `U53.CLK`; output-only, never `EXTI9`)** |
| `63` | `VSS` | `S` | `-` | `127` | `rev_a_wired` | `GND` |
| `64` | `VDD` | `S` | `-` | `127` | `rev_a_wired` | `1V8_AON` |

---

## 4. Complete `75/75` `M.2 Key-B 3052` Per-SKU Disposition (`C2` + `R2-4` + `R2-5`)

> [!WARNING]
> **Pin `24` Defaults to `VDDIO_1V8` (Power Output) on BOTH SKUs & RedCap Reserved Pins `29/31/35/37`:**
> Both **`RM520N-GL`** (`Hardware Design V1.0`, Table 5 p. 20) **and** **`RM255C-GL`** (`Hardware Design V1.0.0 Prelim`, Table 27 p. 48) drive pin `24` as **`VDDIO_1V8`** by default — all **`4× 0 Ω` `R_PCM_*` straps stay DNP** on both default builds. Furthermore, `RM255C-GL` Table 5 marks SuperSpeed pins **`29, 31, 35, 37` `RESERVED` (unconnected)**: Rev B places **`4×` explicit `0201` stuffing links** (**`R_BB_SS_RX_N/P`** `0 Ω` on pins `29/31`; **`C_BB_SS_TX_N/P`** `100 nF` on pins `35/37`) — **POPULATED on `RM520N-GL -AA`, DNP on `RM255C-GL` RedCap**.

- **`U49` (`SN74LVC1G08DBVR`, `1V8_AON`) → `BB_PWR_GOOD_SW = KILL_SW_CELL AND U9.PG`:** Drives **`U48.ON` (`TPS22918DBVR`, `QOD` tied directly to `VOUT`, `RPD = 45 Ω typ / 60 Ω max @ 1.8 V`, `TI SLVSDE2 p. 5 & §8.3.2`)**, **`U50.A` (`SN74LVC1G14DBVR`)**, and **`U3.PA11` (`EXTI11`)**. Guarantees `VDD_BB_1V8_SW = 0 V` (`0 µA` back-powering) on **both** `SW1=OFF` and any `U9` fault!
- **Control Terminations (`{6, 8, 23, 67}`):**
  - **Pin `6` (`FULL_CARD_POWER_OFF#`, int `100 kΩ` PD, `VIHmin = 1.19 V`, LOW=OFF):** Driven push-pull `1.8 V` by non-inverting Schmitt buffer **`U52` (`SN74LVC1G17DBVR`, `TI SCES351Y`, powered from `VDD_BB_1V8_SW`, `Ioff`)** from `U3.PB15` (`100 kΩ` ext PD + UCPD `Rd` at reset → `0 V` through EC reset, stalled EC, `SW1=OFF`, `U9` fault, and **`Tpr >= 120 ms`** enforced by `U3.PA11` on every `BB_PWR_GOOD_SW` rising edge per `RM520N-GL V1.0 Fig. 9 & Table 9` `Tpr >= 100 ms`; production `RM255C-GL` `Tpr` gated before enabling RedCap SKU).
  - **Pin `8` (`W_DISABLE1#`, active-LOW Airplane):** `10 kΩ` PU to `VDD_BB_1V8_SW` + open-drain NFET from `U3.PB10` (pin `29`, `FT_fhv`; `0 µA` on `SW1=OFF` or `U9` fault).
  - **Pin `23` (`WAKE_ON_WAN#`, OD active-LOW `1 s` pulse):** `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46.A` (`SN74LVC1G32DBVR` OR gate).
  - **Pin `67` (`RESET#`, int `1.8 V` PU, active-LOW):** Open-drain NFET from `U3.PA1` (pin `15`, `FT_hat`; `200–400 ms` pulse per `RM520N` Table 12; `0 µA` on `SW1=OFF` or `U9` fault).

| Pins | Signal / Group | `RM520N-GL` (`V1.0` Released) | `RM255C-GL` (`V1.0.0` Prelim) | Rev B Carrier Disposition |
| :--- | :--- | :--- | :--- | :--- |
| `1, 21` | `CONFIG_3, CONFIG_0` | NC internally | NC internally | `NM-0R` / NC |
| `69` | `CONFIG_1` | **GND internally** | **GND internally** | `M2_CONFIG_1_0R` / NC |
| `75` | `CONFIG_2` | NC internally | **GND internally (Table 26)** | `M2_CONFIG_2_DNP` (`NM-0R` / NC — safe for both) |
| `2, 4, 70, 72, 74` | `VCC` | `3.135–4.40 V` (`3 A` cont) | `3.135–4.40 V` (`3 A` cont / `4 A` peak) | **`VCC_BB_3V7`** (`U9` `TPS552892RYQR` regulated `3.79 V`) |
| `3, 5, 11, 27, 33, 39, 45, 51, 57, 71, 73` | `GND` (11 pins) | Ground | Ground | `GND` |
| `12–19` | Mechanical Notch (8 pos) | Key-B Notch | Key-B Notch | No contacts |
| **`6`** | **`FULL_CARD_POWER_OFF#`** | DI, int `100 kΩ` PD (`Tpr >= 100 ms`) | DI, int `100 kΩ` PD (`Tpr` TBD — gated) | **`U3.PB15` (`100 kΩ` PD) → `U52` (`SN74LVC1G17DBVR` on `VDD_BB_1V8_SW`) push-pull; `Tpr >= 120 ms`** |
| `7, 9` | `USB_DP, USB_DM` | USB 2.0 `D+`/`D-` | USB 2.0 `D+`/`D-` | `U10` (`TS3USB221ARSER`) ↔ `U1.AW6`/`AV6` |
| `8` | `W_DISABLE1#` | DI, int `100 kΩ` PU `1.8 V` | DI `1.8 V` RF disable | `10 kΩ` PU to `VDD_BB_1V8_SW` + OD NFET (`U3.PB10`) |
| `10` | `LED_WWAN#` | OD `VCC` | OD `VCC` | TP / optional LED to `VCC_BB_3V7` only |
| `20, 22, 28` | `PCM_CLK/DIN/SYNC` | `RESERVED` (NC) | Optional `PCM_*` (`1.8 V`) | `0 Ω` **DNP** straps `R_PCM_CLK/DIN/SYNC` |
| `23` | `WAKE_ON_WAN#` | OD active-LOW `1 s` | OD active-LOW `1 s` | `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46` (`1G32` w/ `U50`) → `U3.PC5` |
| **`24`** | **`VDDIO_1V8` / `PCM_DOUT`** | **`VDDIO_1V8` (`50 mA` PO default!)** | **`VDDIO_1V8` default** (optional `PCM_DOUT`) | `0 Ω` **DNP** strap `R_PCM_DOUT` (**DNP on both!**) |
| `25` | `DPR*` | DI `1.8 V` SAR DPR | DI `1.8 V` SAR DPR | NC / TP `BB_DPR_TP` |
| `26` | `W_DISABLE2#*` | DI, int `100 kΩ` PU GNSS disable | DI `1.8 V` GNSS disable (Table 19) | NC / TP `BB_W_DISABLE2_N_TP` |
| **`29, 31`** | **`USB_SS_TX_M/P`** | USB 3.1 Gen 1 TX (int AC caps) | **`RESERVED` (unconnected!)** | **`R_BB_SS_RX_N/P` (`0 Ω 0201`: POPULATED on `-AA`, DNP on RedCap!) ↔ `U47.B0n/p` ↔ `U1.C42/D42`** |
| **`35, 37`** | **`USB_SS_RX_M/P`** | USB 3.1 Gen 1 RX | **`RESERVED` (unconnected!)** | **`C_BB_SS_TX_N/P` (`100 nF 0201`: POPULATED on `-AA`, DNP on RedCap!) ← `U47.B1n/p` ← `U1.D41/E41`** |
| `30, 32, 34, 36, 66` | `USIM1_*` (5 pins) | `1.8/3.0 V` ISO 7816-3 | `1.8/3.0 V` ISO 7816-3 | `USIM1_*` → `J2` (`22 Ω` + TVS) |
| `40, 42, 44, 46, 48` | `USIM2_*` (5 pins) | Secondary SIM2 | Secondary SIM2 | NC (single-SIM Rev B carrier) |
| `41, 43, 47, 49, 50, 52, 53, 54, 55` | PCIe Lanes/Sidebands/Refclk (9 pins) | PCIe | PCIe Gen 2 | **INTENTIONALLY NC** (`PROD-SEC-02` zero-DMA) |
| `38, 60, 62, 64` | `WLAN_TX_EN`, `N79_TX_EN`, `COEX_*` | `1.8 V` coex | `1.8 V` coex | NC (zero cross-domain radio bridge) |
| `56, 58` | `RFFE_CLK, RFFE_DATA` | `1.8 V` MIPI RFFE | `1.8 V` MIPI RFFE | NC |
| `59, 61, 63, 65, 68` | `RESERVED` (5 pins) | `RESERVED` | `RESERVED` | NC (Quectel Table 5 Note 1) |
| `67` | `RESET#` | DI, int `1.8 V` PU | DI, int `1.8 V` PU | OD NFET (`U3.PA1` pin `15`; `0 µA` when `SW1=OFF` or `U9` fault) |
| MHF4 | RF Connectors | `ANT0`–`ANT3` (Table 29) | 2023 Prelim Table 28: `ANT0_MAIN`/`ANT2_DRX`/`ANT1_GNSS` *(reconcile production SKU PDF in `M2`)* | On-module MHF4 pigtails |

---

## 5. `U49`/`U50`/`U46`/`U48`/`U52` Startup & Fault Interlock, `U47`/`U10` & `U51` (`J36`) (`R2-2` + `R2-4`)

### 5.1 Complete `SW1 × 1V8_AON × U9.PG × U3` Power-Startup & Fault Truth Table
(`U39` already uses both channels in Rev A: `U39A = CELL_USB_nOE` driving `U10.OE`/`U47.OEn`, `U39B = EC_KILL_SW_MIC_N`. `U49 = SN74LVC1G08DBVR`, `U50 = SN74LVC1G14DBVR`, `U46 = SN74LVC1G32DBVR`, `U48 = TPS22918DBVR` `45/60 Ω` QOD, `U52 = SN74LVC1G17DBVR` on `VDD_BB_1V8_SW`.)

| Scenario | `SW1` | `1V8_AON` | `U9.PG` | `U3` State | `VCC_BB_3V7` | `VDD_BB_1V8_SW` (`U48`) | M.2 Pin `6` (`U52`) | Pins `8/23/67` Inj. | `U3.PC5` (`U46.Y`) |
| :--- | :---: | :---: | :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `SW1=OFF`, `1V8_AON=1.8 V`, EC running | `0` | `1` | `0` | Running | `0 V` (`Q_BB_DISCHG`) | `0 V` (`45/60 Ω` QOD) | **`0 V`** (`U52` `Ioff`) | **`0 µA`** | **`1` (HIGH, `U50=1`)** |
| `SW1=ON`, `1V8_AON=0 V` (cold/off) | `1` | `0` | `0` | Off | `0 V` | `0 V` | **`0 V`** | **`0 µA`** | `0 V` (all off) |
| `SW1=ON`, `1V8_AON=1.8 V`, **EC reset/stalled** | `1` | `1` | `1` | Reset/Stalled | `3.79 V` | `1.8 V` | **`0 V`** (`100 kΩ` PD + `Rd` → `U52=0`) | Normal powered | `1` (idle HIGH) |
| `SW1=ON`, `U9` soft-start (`t < 3.6 ms`) | `1` | `1` | `0` | Running | Ramping | **`0 V`** (`U49=0`) | **`0 V`** (`U52=0`) | **`0 µA`** | **`1` (HIGH, `U50=1`)** |
| `SW1=ON`, `U9.PG=1`, **`Tpr` wait (`0..120 ms`)** | `1` | `1` | `1` | `Tpr` timer | `3.79 V` | `1.8 V` | **`0 V`** (`PB15=0 >= 120 ms`) | Normal powered | `1` (masked `20 ms`) |
| `SW1=ON`, `U9.PG=1`, `t >= 120 ms` (active) | `1` | `1` | `1` | Active | `3.79 V` | `1.8 V` | **`1.8 V`** (`PB15=1`) | Normal powered | `1` idle / `0` on `WAKE#` |
| `SW1=ON`, **`U9` UVLO/OCP/thermal fault** | `1` | `1` | `0` | `EXTI11` ISR | `0 V` / hiccup | **`0 V`** (`U49=0` → QOD) | **`0 V`** (`U52` off + `PB15=0`) | **`0 µA`** | **`1` (HIGH, zero glitch)** |
| `SW1=ON`, **`U9` recovery retry (`PG 0→1`)** | `1` | `1` | `1` | `EXTI11` re-time | `3.79 V` | `1.8 V` | **`0 V >= 120 ms` → `1.8 V`** | Normal powered | `1` (masked `20 ms`) |

### 5.2 `U47` (`TMUXHS4212IRKSR`), `U10` (`TS3USB221ARSER`) & `U51` (`TPS74601PDRVR` for `J36`)
- **`U47` (`TI SLASEP7A`):** Powered from `1V8_AON` (`1.71–1.98 V`); mandatory pins `1` & `10` tied to `1V8_AON`; `SEL` pin `9` = `GND`; `OEn` pin `2` push-pull from `U39A` `CELL_USB_nOE` (`ISTDN <= 5 µA`, `IHIZ,HS <= 5 µA` active-supply shutdown). `HD3SS3212IRKSR` excluded.
- **`U10` Symmetry:** `AP_AW6/AV6` → `U10.8/7` ↔ `U10.1/2` → `U4.7/9`; `U10.6` (`OE`) driven push-pull by `U39A`.
- **`U1` USB3 PHY Rails (`H34` & `J36`, Closing `Critic R2-2`):**
  - **`H34` (`PCIE20_SATA30_USB30_2_AVDD_1V8`):** `VDD_USB3_PHY_1V8` from `RK806S-5 U5` **`PLDO2`** (`1.80 V ± 3%`, `300 mA` max, POR default `1.8 V` in **Slot 5** per `RK806S Rev 1.5 Table 4-3 p. 31`) + ferrite + `4.7 µF + 1 µF + 100 nF`.
  - **`J36` (`PCIE20_SATA30_USB30_2_AVDD_0V85`):** Stock `RK806S-5 PLDO1` **REMOVED** (`1.8 V` POR default in Slot 3 would over-voltage `J36` on cold start). Powered by dedicated **`U51 = TI TPS74601PDRVR`** (`TI SBVS337A`, Dec 2018; 6-pin WSON `DRV 2.0×2.0 mm`, `1.0 A`, `VIN = 1.5–6.0 V`, `VFB = 0.55 V ± 1.0%` `-40..+85 °C` / `± 1.5%` `-40..+125 °C`, `IFB <= 0.1 µA`, `RPULLDOWN = 95 Ω`, `tSTR = 500 µs`, `PENDING_M2_TRUTH_PIN`):
    - `U51.IN` (pin `6`) + `U51.EN` (pin `4`) tied to **`VDD_3V3_IO` (`RK806S-5 BUCK4`, `3.30 V ± 3%`, `5.0 A`, Slot 5)** → co-rises in Slot 5 with `H34` (`PLDO2`).
    - Feedback divider (`SBVS337A §8.1.1 Eq. 2–3 p. 18`): **`R1 = 10.0 kΩ ± 0.1%`**, **`R2 = 18.2 kΩ ± 0.1%`** → **`VOUT_nom = 0.8522 V`**, `-40..+85 °C` = **`0.8421–0.8623 V`**, `-40..+125 °C` (incl. `IFB = ±0.1 µA`) = **`0.8378–0.8666 V`** (`+13.3 mV` above `0.8245 V` min, `+8.9 mV` below `0.8755 V` max — strictly inside `[0.8245, 0.8755] V` from microsecond zero of POR!). Eq. 3: `R1 + R2 = 28.2 kΩ << 852.2 kΩ`. Headroom `>= 2.334 V >> 0.920 V` max `VDO @ 1 A`; thermal `PD = 0.367 W` nom / `0.384 W` max @ `150 mA`.

---

## 6. `U9` (`TI TPS552892RYQR`) Regulated `3.79 V` Buck-Boost & Re-Derived `VSYS_NVDC` Matrix (`R2-1`)

- **Selected Part (`U9`):** **`TI TPS552892RYQR`** (`TI SLVSH28A`, Apr 2023; fully integrated 4-MOSFET synchronous buck-boost, 21-pin `RYQ` VQFN-HR `3.0×5.0 mm`, `VIN = 3.0–36 V` [`VVIN_UVLO` rising `2.8/2.9/3.0 V`, falling `2.6/2.65/2.7 V`], `ILIM_AVG = 7.0 A min / 8.0 A typ`, `VREF = 1.188/1.200/1.212 V` ±1% `-40..+125 °C`, NO I²C required, `source_ref = "power.bb_sw.U9"`, `PENDING_M2_TRUTH_PIN`). Replaces direct-`VSYS` `TPS259470ARPWR` eFuse, eliminating OVLO-vs-charging overlap and `3.90 V` latch-off permanently.
- **Pin Configuration (`SLVSH28A §5, §6.5, §7.3.1, §7.3.11, §7.4.2`):** `ISP` (pin `12`) & `ISN` (pin `13`) tied to `VOUT`, `CDC` (pin `16`) floating, `MODE` (pin `2`) LOW (Auto PFM zero-reverse-current), `EXTVCC` (pin `21`) floating, `4.7 µF` on `VCC` (pin `18`), `0.1 µF` on `BOOT1`/`BOOT2`, `R_FSW = 49.9 kΩ` (`400 kHz`), **`L = 2.2 µH >= 12 A Isat` (`<= 15 mΩ` DCR)**: at `3.65 V` `4 A` burst (`boost`), `D = 0.186`, `I_L_DC = 4.91 A`, `ΔI_L = 0.71 A (14%)`, `I_pk = 5.27 A`, `f_RHPZ = 45.4 kHz`; even at `VIN = 3.133 V` `4 A`, `I_L_DC = 5.37 A < 7.0 A min ILIM_AVG` (`+1.63 A` margin), `I_pk = 5.83 A << 12 A Isat`.
- **FB Divider (`R_FB_UP = 100 kΩ ± 0.1%`, `R_FB_BT = 46.4 kΩ ± 0.1%`):**
  - `VOUT_nom = 3.7862 V`
  - `VOUT_max` (`VREF = 1.212 V`, `+0.1%/-0.1%`, `IFB_LKG + IFB_CDC = +0.4 µA` sink) = **`3.8693 V`** (**`+530.7 mV` below `4.40 V`**)
  - `VOUT_min` (`VREF = 1.188 V`, `-0.1%/+0.1%`, `IFB_LKG = -0.1 µA` source) = **`3.7332 V`** (**`+598.2 mV` above `3.135 V`**; **`3.6882 V` @ `3 A`**, **`3.6732 V` @ `4 A`** across `15 mΩ` copper = **`+538.2 mV` above `3.135 V`**)
  - Declared `electrical-intent-revb.json` & DTS rail `VCC_BB_3V7`: **`3.79 V ± 5.0%`** (`3.6005–3.9795 V`), `i_rated_ma = 5000` (`4000/5000 = 80.0% < 85%`), `load_ma_steady = 450`, `load_ma_burst = 4000`.
- **Shutdown Reverse Blocking & Bleed:** `ISD = 0.8 µA typ / 3 µA max` (`VIN`), `IVOUT_LKG = 1 µA typ / 20 µA max` (`SLVSH28A §6.5 p. 6`) + **`Q_BB_DISCHG` (`DMN2058U`, gate = `KILL_CELL_ACTIVE_H`) + `100 Ω / 0.25 W`** bleed (`τ = 50.6 ms` on `506 µF`, `5τ = 253 ms`, `P_pk = 0.150 W < 0.25 W`, `< 1 µA` while `SW1=ON`).
- **`SW1`-Gated `EN/UVLO` (`R_UV1 = 30.1 kΩ ± 0.1%`, `R_UV2 = 16.9 kΩ ± 0.1%`, `SLVSH28A §7.3.4 Eq. 1–2 p. 14`):** High-side PFET `Q_UV_P` + NFET `Q_UV_N` (gate = `SW1`) pulls `EN/UVLO = 0.0 V < 0.4 V` when `SW1=OFF` (`< 1 µA` leakage from `VSYS_NVDC`). Exact `0.1%` corners (`VUVLO = 1.20/1.23/1.26 V`, `VUVLO_HYS = 10 mV`, `IUVLO = 4.4/5.0/5.6 µA`):
  - **`V_IN(ON)` = `3.333 / 3.421 / 3.509 V`** (min/typ/max)
  - **`V_IN(OFF)` = `3.137 / 3.242 / 3.348 V`** (min/typ/max; **`+136.8 mV` above `3.00 V` `VIN_min`** at every corner; `> 3.133 V` even with `±0.2%` life drift; `178.3 mV` typ hysteresis)
- **`VSYS_NVDC` Burst Reconciliation & `M4` EC Policy:** `R_VBAT_VSYS = 34 mΩ` (`19 mΩ` max `BQ25890` `BATFET` + `15 mΩ` shunt/conn/PCB), `η = 92%`:
  - `M4` standard Li-ion **`VREG = 4.208 V`** (watchdog managed, `REG03 SYS_MIN = 3.7 V`).
  - Battery-only `VBAT < 3.65 V` (and low-pack USB-PD `VBAT < 3.55 V`) → EC TX back-off `<= 2.0 A`; battery-only `VBAT < 3.45 V` → EC inhibits cellular (`BB_W_DISABLE1_N = LOW`).
  - Coexistence de-rating (includes **FULL `0.5 A` Wi-Fi `U29` co-load** in every row): `I_sys <= 2.5 A` (`2.0 A U5 + 0.5 A U29`) during `4.0 A <= 1 s` RedCap burst → `I_BAT = 2.50 + 4.84 = 7.34 A <= 7.65 A` (`85%` of `9.0 A <= 1 s` `IBAT(FET_OCP)`); `I_sys <= 2.4 A` (`1.9 A U5 + 0.5 A U29`) during `3.0 A` continuous `RM520N` on battery (`3.65 V`) → `I_BAT = 5.98 A <= 6.0 A` cont BATFET (on USB-PD, `I_sys = 3.0 A` [`2.5 A U5 + 0.5 A U29`] splits `5.0 A` buck + `<= 1.53 A` battery supplement).

### Complete Self-Consistent Operating, Charging, Co-Load & Supplement-Mode Matrix (`η = 92%`, `R_VBAT_VSYS = 34 mΩ`)

| Case (All Rows Include Full `0.5 A` Wi-Fi `U29` Co-Load) | `0.0 A` | `1.5 A` | `2.0 A` | `3.0 A` (`RM520N`) | `4.0 A` (`RM255C`) | `U4 VCC` / Hardware & EC Disposition |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `3.2725 V` batt-only (`I_sys=2.5 A`) | `VSYS=3.188 V` | `3.120 V` (`I_BAT=4.48 A`) | `3.097 V` (`5.16 A`) | `3.050 V` (`6.55 A`) | `3.001 V` (`7.99 A`) | **EC INHIBIT (`< 3.45 V`) + HW `U9` UVLO OFF** → `U49` cuts `U48` |
| `3.45 V` batt-only (`I_sys=2.5 A`) | `3.365 V` (`2.50 A`) | `3.301 V` (`4.37 A`) | `3.280 V` (`5.01 A`) | `3.235 V` (`6.32 A`) | `3.190 V` (`7.66 A`) | **EC inhibit floor (`< 3.45 V` inhibits)**; idle `3.365 V > UVLO_max 3.348 V` |
| `3.55 V` batt-only (`I_sys=2.5 A`) | `3.465 V` (`2.50 A`) | `3.403 V` (`4.31 A`) | **`3.382 V` (`4.93 A`)** | Blocked (`<= 2 A`) | Blocked (`<= 2 A`) | **PASS @ `<= 2.0 A` back-off** (`+34 mV > UVLO_max`, `U4 = 3.70–3.87 V`) |
| **`3.65 V` batt-only (`I_sys=2.5 A`)** | `3.565 V` (`2.50 A`) | `3.505 V` (`4.26 A`) | `3.485 V` (`4.86 A`) | `3.443 V` (`6.09 A`) | **`3.400 V` (`7.34 A`)** | **Full `4 A` RedCap burst PASS** (`+52 mV > UVLO_max`, `I_BAT <= 7.65 A`, `U4 = 3.67–3.87 V`) |
| `3.65 V` batt-only (`I_sys=2.4 A` cont) | `3.568 V` (`2.40 A`) | `3.509 V` (`4.16 A`) | `3.489 V` (`4.76 A`) | **`3.447 V` (`5.98 A`)** | `3.404 V` (`7.24 A`) | **Continuous `3 A` `RM520N` PASS** (`I_BAT = 5.98 A <= 6.0 A` cont) |
| `3.2725 V` USB-PD (`POR 3.5 V` / `M4 3.7 V`, `I_sys=2.5 A`) | `3.50/3.70 V` | Buck-only | **`3.50/3.70 V` (`I_tot=4.85/4.72 A`)** | Blocked (`<= 2 A`) | Supp `3.182 V` (Blocked) | **PASS @ `<= 2.0 A` low-pack back-off** (buck-only `<= 5.0 A`, zero supplement droop!) |
| `3.55 V` USB-PD Supplement (`3.5/3.7 V`, `I_sys=2.5/3.0 A`) | `3.55/3.70 V` | Buck-only | Buck-only | **`3.498 V` (`I_sup=1.53 A` @ `3 A` sys)** | **`3.474 V` (`I_sup=2.24 A` @ `2.5 A` sys)** | **Supplement Mode PASS** (`SLUSC86D §8.3.4`, `+126 mV > UVLO_max`, `U4 = 3.67–3.87 V`) |
| Adapter `VREG = 4.144 V` (steady & `4→0 A` release) | `4.235 V` max | `4.144 V` (`I_in=1.49 A`) | `4.144 V` | `4.144 V` (`2.98 A`) | `4.092 V` / `4.31 V` rel | **Buck PASS (`U4 = 3.67–3.87 V`, ZERO OVLO, ZERO latch-off)** |
| Adapter `VREG = 4.208 V` POR (steady & `4→0 A` release) | `4.299 V` max | `4.208 V` (`I_in=1.47 A`) | `4.208 V` | `4.208 V` (`2.93 A`) | `4.158 V` / `4.38 V` rel | **Buck PASS (`U4 = 3.67–3.87 V`, ZERO OVLO, ZERO latch-off)** |
| Adapter `VREG = 4.352 V` (steady & `4→0 A` release) | `4.444 V` max | `4.352 V` (`I_in=1.42 A`) | `4.352 V` | `4.352 V` (`2.84 A`) | `4.307 V` / `4.52 V` rel | **Buck PASS (`VIN` rated `36 V`, `U4 <= 3.869 V << 4.40 V`, ZERO OVLO)** |

- **Dynamic Ripple & Load-Step Target (`M2` SPICE / Phase 5 Bench — NOT Stacked DC):** Quectel `< 100 mVpp` ripple limit (`RM520N` Table 36 / `RM255C` Table 35), `TPS552892` soft-start `tSS = 2.5 / 3.6 / 5.0 ms` (`SLVSH28A §6.5 p. 7`), output bank `2× 220 µF` low-ESR polymer + `3× 22 µF` X5R + Quectel MLCC array (`506 µF`) + `5 V` TVS. Exact time-domain `0→4 A` / `4→0 A` load-step droop/overshoot and boost-mode RHPZ phase margin are explicitly gated as `M2` SPICE and Phase 5 bench targets.

---

## 7. `U1` (`RK3588S`) `1,253`-Ball Inventory, Honest `FU-009` Scope & `M2` Truth Queue

- **`ball_inventory`:** **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts; extracted from `RK3588S` Datasheet Rev 1.1, no independent BSDL file cited).
- **`preliminary_26_reconciliation`:** **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`22/26` closed; **`AM2`, `H1`, `B7`, `A33`** explicitly OPEN pending `M2` LPDDR4X channel truth vs `H9HCNNNCPMMLXR-NEE`).
- **`supply_rail_mapping`:** **`PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2`** (only the `2` active Rev B USB3 PHY groups `H34` = `RK806S-5 PLDO2` `1.80 V` Slot 5 and `J36` = dedicated `U51` `TPS74601PDRVR` `0.85 V` LDO off `VDD_3V3_IO` Slot 5 carry `regulated_source` assignments here; the remaining `67` groups are deferred to `M2` schematic capture).
- **`stackup_8l_feasibility`:** **`PRELIMINARY_PENDING_M2_ROUTING`** (closes only at `M2` `0/0` DRC).
- **`M2` Stage A `ComponentTruth` Pinning Queue (`PENDING_M2_TRUTH_PIN`):** `U4` (`RM520N-GL -AA` + production `RM255C-GL`), `U9` (`TPS552892RYQR`, `TI SLVSH28A`), `U24` (`W25Q256JWEIM`, Winbond Rev J), `U46` (`SN74LVC1G32DBVR`, `TI SCES219W`), `U47` (`TMUXHS4212IRKSR`, `TI SLASEP7A`), `U50` (`SN74LVC1G14DBVR`, `TI SCES218`), `U51` (`TPS74601PDRVR`, `TI SBVS337A`), `U52` (`SN74LVC1G17DBVR`, `TI SCES351Y`), `U53` (`SN74LVC1G74DCUR`, `TI SCES794G`).
