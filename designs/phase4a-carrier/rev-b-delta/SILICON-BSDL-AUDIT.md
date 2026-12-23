# Rev B Silicon, BSDL & `ADR 0010` M.2 Key-B Audit (`M1` Round-4 Final Closure — `D12`)

- **Base Commit:** `cd62457` (`revb-preorder-campaign`, Round-4 final structural closures per `D12`)
- **ADRs:** [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](../../../docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)
- **Machine-Readable Companions:** [silicon-bsdl-audit.json](silicon-bsdl-audit.json) · [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) · [electrical-intent-revb.json](electrical-intent-revb.json)
- **Stackup Feasibility (`FU-009` Honest Scope):** **`PRELIMINARY_PENDING_M2_ROUTING`** — no extra layer is indicated by the `M1` ball/rail inventory, but `8L 1+N+1` HDI feasibility closes only after `M2` KiCad `0/0` DRC copper fanout of all `666` GND + `184` power balls and `90 Ω` `USB30_HOST2` routing.

---

## 1. `datasheet_checks_closed` Status Summary

| ID | Status | Finding | Primary Citation |
| :--- | :---: | :--- | :--- |
| `check_1_ar37_fspi_d1_m2` | **CLOSED** | `U1.AR37` (`GPIO3_A1`) confirmed as **`FSPI_D1_M2`** (AF5). Rockchip `RK3588S` Datasheet Rev 1.1 Table 2-1 duplicates `FSPI_D2_M2` on `AR37` as a vendor documentation typo (true `FSPI_D2_M2` = `AT38`/`GPIO3_A2`, `FSPI_D3_M2` = `AT40`/`GPIO3_A3`). | Upstream Linux `arch/arm64/boot/dts/rockchip/rk3588-base-pinctrl.dtsi` (`fspim2_pins`) |
| `check_2_bootrom_spi_nor_offset` | **CLOSED** | `RK3588S` BootROM SPI-NOR `idbloader` (`RKNS` V2 little-endian magic) offset confirmed at **`0x00008000`** (`32 KiB`) inside `boot_idb` (`0x00000000..0x00080000`, `512 KiB`). Mainline U-Boot uses the RK3588S-specific `rksd` image layout at `0x8000` inside unified `u-boot-rockchip-spi.bin` flashed at `0x0` (never manually split-flash `dd seek=64`). | Mainline U-Boot `arch/arm/dts/rk3588s-u-boot.dtsi` (`rksd` @ `0x8000`), `tools/rkcommon.c` (`RKNS` V2 magic), `doc/board/rockchip/rockchip.rst` |
| `check_3_ap_reset_sense_warm_reset` | **CLOSED** | **Structurally closed across ALL `6` reset vectors (incl. `CRU_GLB_SRST_SND` `0xECA8` & default-`SND` WDT/TSHUT) × `4` flash states with zero ISR race:** Active Rev B `U24` = **`W25Q256JWEIM`** (`QE=0` default, JEDEC `EFh 80h 19h`) with `U3.PC2` (pin `10`, ext `10 kΩ` PD) holding `/WP=LOW` + `SRL=0, SRP=1, WPS=0, CMP=1, TB=0, BP[3:0]=0100b` locking SR-1/SR-2/SR-3 (`01h`/`31h`/`11h`) and Blocks `0..503` (`0x00000000..0x01F7FFFF`, lower `63/64`); runtime **`0x09 RELEASE_NOR_TO_EC`** reclaims `U43` to `A`-side (`PB3=0`) before `switch_root`; pure-hardware **`U55` (`SN74LVC1G32DBVR`: `PB3 OR U1.AU34`) + `U56` (`SN74LVC1G08DBVR`: `PMIC_RESETB AND U55.Y`) → `U53` (`SN74LVC1G74DCUR` `CLR_N`)** latches `AP_NPOR=LOW` in **`<= 23 ns` even in `STOP2` sleep** (`U1.D39`/`U3.PD2` `AP_ALIVE_EC` removed; `U3.PC4` `EXTI4` wakes `U3`); BL31 programs `CRU_GLB_RST_CON` (`0x0C10`) bits `[5:2]` to `FST` + SGRF firewall as EL3 defense-in-depth; EC-only `env_meta` commits use **`ec_nor_write_env_meta()`** (while `PB3=0`, mandatory SR-1/2/3 readback) and signed OTA uses **`240 s` EC-attested `recovery` Updater Mode (`0x0A`/`0x0B`)**. | Winbond `W25Q256JW SPI Rev J` (`2021-03-10`) §7.1.1 p. 17, §7.1.4 p. 18, §7.1.11 p. 22, §8.1.1 p. 25, §8.2.5 p. 33, §8.2.35 p. 63, §8.2.50 p. 77, AC p. 84, §10.6–10.7 pp. 94–96; TI `SCES219W` / `SCES217AA` / `SCES794G` §6.6–6.7 p. 7; RK3588 TRM Ch. 2 CRU (`0x0C08`/`0x0C0C`/`0x0C10`) & SGRF; ST `DS13737 Rev 10` Table 26 pp. 107, 110, 126 |
| `check_4_stm32u575rit6_ds13737_lqfp64` | **CLOSED** | **All `64/64` pins** of `U3` `STM32U575RIT6` LQFP-64 non-SMPS reconciled directly against `ST DS13737 Rev 10` Table 26 (pp. 104–127) and Fig. 24 (p. 151): `23` Rev A.2 + `24` Rev B `u3_delta` (`47` wired; `PD2` pin `54` restored to `spare_gpio` after D12 hardware `FSPI_CS0N` trap replaced `AP_ALIVE_EC`) + `11` system/power/GND **including `VCAP` pin `30`** (`4.7 µF`, `ESR < 20 mΩ @ 3 MHz`, `>= 10 V`) + `6` verified spare GPIOs = **`64/64`**, **`0` pin conflicts**, **`0` EXTI collisions** (`9` unique IRQ EXTI lines: `0, 3, 4, 5, 6, 7, 8, 9, 11`; `PA8` polled). | ST `DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 pp. 104–127, Fig. 12 p. 93, Fig. 24 p. 151 |
| `check_5_rk3588s_1253_ball_and_fu009_bsdl` | **CLOSED INVENTORY / PARTIAL `FU-009` (`M2`-GATED)** | `ball_inventory`: **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts); `preliminary_26_reconciliation`: **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`AM2`/`H1`/`B7`/`A33` OPEN pending `M2` LPDDR4X channel truth); `supply_rail_mapping`: **`PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2`** (`H34` = `RK806S-5 PLDO2` `1.80 V` Slot 5; `J36` = dedicated **`U51` `TI TPS7A5201RPSR`** `0.853 V` LDO off `1V8_AON` Slot 3 with Kelvin remote sense after `120 Ω` ferrite → `0.8430–0.8599 V` at ball, settled `>= 1.0 ms` BEFORE Slot 5); `stackup_8l_feasibility`: **`PRELIMINARY_PENDING_M2_ROUTING`**. | `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (`sha256: 349512664de053b2...`); `RK806S Rev 1.5 Table 4-3 p. 31`; TI `SBVS295A` |

---

## 2. Structural Closure of `check_3` (`W25Q256JWEIM`, Runtime `U43` Reclaim, Pure-Hardware `FSPI_CS0N` `CLR_N` Trap & Trusted EC Maintenance Window)

### 2.1 Active Rev B `U24 = W25Q256JWEIM` (Primary Winbond `W25Q256JW SPI Rev J` Verification)
- **Active Rev B Switch:** Active Rev B `memory.boot_nor.U24` in `electrical-intent-revb.json` is **`W25Q256JWEIM`** (`O0` openness, `PENDING_M2_TRUTH_PIN`; frozen Rev A.2 `w25q256jweiq.component-truth.json` untouched).
- **Verified Primary Citations (`Winbond W25Q256JW SPI Rev J`, Publication Release Date March 10, 2021):**
  1. **Ordering & JEDEC ID (§7.1.4 p. 18, §8.1.1 p. 25, §10.6 p. 94, §10.7 p. 96):** `W25Q256JWEIM` (`E` = 8-pad WSON `8×6 mm`, `I` = `-40..+85 °C`, `M` = **`QE = 0` programmable factory default**, top marking `25Q256JWEM`, `/WP` & `/HOLD` active in Standard/Dual SPI; JEDEC `9Fh` ID = **`EFh 80h 19h`** vs `EFh 60h 19h` on `-IQ`).
  2. **Status Register Protection (§7.1.1 p. 17 & §8.2.5 p. 33):** All three Status and Configuration Registers — **SR-1 (`01h`: `SRP, TB, BP[3:0]`), SR-2 (`31h`: `CMP, LB[3:1], QE, SRL`), AND SR-3 (`11h`: `DRV1, DRV0, WPS, ADP`)** — are governed by the hardware protection table. With **`SRL=0, SRP=1, /WP=0`**, ALL Status Register writes (`01h`, `31h`, `11h`, including volatile `50h` writes attempting to flip `WPS` or `ADP`) are **Hardware Protected** and ignored while `U3.PC2 = LOW`.
  3. **Memory Protection Row (§7.1.11 p. 22, `WPS = 0, CMP = 1`):** Exact row **`TB=0, BP3=0, BP2=1, BP1=0, BP0=0`** (`BP[3:0] = 0100b`) protects **Blocks `0 thru 503` = `00000000h–01F7FFFFh` (`32,256 KB`, Lower `63/64`)**, leaving **only `0x01F80000..0x01FFFFFF`** (`512 KiB`, Blocks `504..511`, `tropic01_nv_reserved`) unprotected.
  4. **Flash Recovery AC Timings (§8.2.35 p. 63, §8.2.50 p. 77, AC Table p. 84):** `ABh` Release Power-Down `tRES1 <= 30 µs`; `D8h` 64 KB Block Erase `tBE2 = 200 ms typ / 2,000 ms max` (EC polls `RDSR1.BUSY` up to **`2,500 ms`**); `66h`/`99h` Software Reset `tRST <= 30 µs` (exits volatile `B7h` 4-byte `ADS=1` back to `ADP=0` 3-byte mode); `tWHSL >= 20 ns`, `tSHWL >= 100 ns`, `tW <= 30 ms`, `tPP <= 3 ms`.

### 2.2 Runtime `U43` Reclaim + Pure-Hardware `FSPI_CS0N` `CLR_N` Trap (`U55`/`U56`/`U53`) + BL31 Defense-in-Depth
- **Removed `AP_ALIVE_EC` (`U1.D39 → U3.PD2`):** Eliminates `CRU_GLB_SRST_SND` GPIO retention bypass (`Challenger R3-2`), `STOP2` `19–23 µs` wake latency (`Critic R3-4`), and `mem` suspend false trips.
- **Layer 1 — Runtime `U43` Reclaim (`0x09 RELEASE_NOR_TO_EC`):** Before `switch_root` launches any untrusted Linux userspace, EC-verified `initramfs` sends **`0x09 RELEASE_NOR_TO_EC`** over `AP_EC_I2C` (`0x38`); `U3` reclaims `U43` to `A`-side (`PB4=1 → PB3=0 → PB4=0`). Untrusted Linux userspace NEVER has physical SPI access to `U24` (`0` `B9h`, `0` `D8h`, `0` `B7h` attacks). *(Pre-reclaim disclosure: only EC-verified SPL/U-Boot/initramfs executes during the `< 3 s` window while `PB3=1`.)*
- **Layer 2 — Pure-Hardware `FSPI_CS0N` `CLR_N` Trap (`U55` + `U56` → `U53.CLR_N`, `<= 23 ns` even in `STOP2`):**
  - **`U55` (`TI SN74LVC1G32DBVR`, `TI SCES219W`, `1V8_AON`, `Ioff`, `t_pd <= 5.4 ns @ 1.8 V`):** `A = NOR_MUX_SEL` (`U3.PB3`), `B = U1_FSPI_CS0N_M2` (`U1.AU34` `GPIO3_C4_u` in `1.8 V` `1V8_AON`-fed `VCCIO4`/`VCCIO5` [exact domain verified in `M2` schematic capture] + ext `10 kΩ` PU to `1V8_AON`) → `Y = FSPI_TRAP_CLR_N`.
  - **`U56` (`TI SN74LVC1G08DBVR`, `TI SCES217AA`, `1V8_AON`, `Ioff`, `t_pd <= 4.7 ns @ 1.8 V`):** `A = PMIC_RESETB` (`U5.40`), `B = FSPI_TRAP_CLR_N` (`U55.Y`) → `Y = AP_RST_LATCH_CLR_N` → **`U53.CLR_N` (pin `6`)**.
  - **`U53` (`TI SN74LVC1G74DCUR`, `TI SCES794G`, `1V8_AON`, `Ioff`, `t_w >= 6.2 ns`, `t_pd <= 12.9 ns @ 1.8 V`):** `PRE_N=D=1V8_AON`, `CLK = U3.PB9` (pin `62`, ext `10 kΩ` PD), `Q → U18.1` (`AP_NPOR = U53.Q AND U3.PB0`).
  - **Timing guarantee:** While `PB3=0` (entire normal Linux lifetime), ANY AP warm reset (`CRU_GLB_SRST_FST` `0x0C08=0xFDB9`, `CRU_GLB_SRST_SND` `0x0C0C=0xECA8`, WDT, TSHUT, or manual `AU34` drive LOW) causes RK3588S BootROM's first FSPI probe (`SARADC_IN0_BOOT` FSPI-first boot order, driving `AU34` LOW) to clear **`U53.Q → 0` → `AP_NPOR = LOW` in `<= 23.0 ns` PURE HARDWARE (`0 µs` ISR latency, even in deepest `STOP2`!)** BEFORE BootROM reads Byte 1 of NOR or falls back to eMMC/SD! `U3.PC4` (`EXTI4`) wakes `U3` to run `ABh` + `RDSR1.BUSY` poll (`<= 2.5 s`) + `66h`/`99h` and re-verify `U24` vs `U2`.
  - **`mem` suspend/resume:** `1V8_AON` stays UP, `AU34` stays HIGH via ext `10 kΩ` PU, and DDR self-refresh resume does not invoke BootROM → zero false trips.
- **Layer 3 — BL31 (EL3) Defense-in-Depth:** EC-verified TF-A BL31 programs **`CRU_GLB_RST_CON` (`0x0C10`, bits `[5:2]`)** so WDT/TSADC route to first global reset (`CRU_GLB_SRST_FST_VALUE 0x0C08 = 0xFDB9`) and configures the RK3588S SGRF secure firewall to block non-secure EL1 writes to `CRU_GLB_RST_CON` (`0x0C10`) and `CRU_GLB_SRST_SND_VALUE` (`0x0C0C = 0xECA8`).

### 2.3 Complete `6`-Vector × `4`-Flash-State Reset Matrix (Closing `Challenger R3-2` & `Critic R3-4`)

| Reset Vector | Hardware Latch / Defense | `normal` Flash | `B9h` Deep Power-Down | `D8h` Erase-Busy (`0x01F80000`) | `B7h` Volatile 4B Mode | Primary Citation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`PMIC_RESETB`** (`U5.40`) | `U56→U53.CLR_N` latches `Q=0` (`<= 18 ns`); `PC4` `EXTI4` wakes `U3` | Holds `AP_NPOR=0`; `U3` verifies SR & `U24` vs `U2`, clocks `PB9`, releases `PB0=1` | Blocked post-`0x09`; pre-reclaim: `ABh` + `tRES1` (`30 µs`) → zero fallback | Blocked post-`0x09`; pre-reclaim: `RDSR1.BUSY` poll (`<= 2.5 s`) + `66h`/`99h` | Blocked post-`0x09`; pre-reclaim: `66h`/`99h` (`30 µs`) restores 3B mode | `RK806S §4.1.4 p. 28`; `SCES217AA`/`SCES794G`; Winbond Rev J |
| **`EC_PB0` Reset Hold** | `U3.PB0` (ext `10 kΩ` PD) gates `U18.2=0` | Deterministic `AP_NPOR=0` hold for POR, rollback, `ec_nor_write_env_meta()`, OTA relock | `ABh` + `tRES1` (`30 µs`) on `U43` `A`-side | `RDSR1.BUSY` poll `<= 2.5 s` before `66h`/`99h` | `66h`/`99h` (`30 µs`) restores 3B mode | `DS13737 p. 110`; `SCES217AA`; Winbond Rev J |
| **PSCI `CRU_GLB_SRST_FST`** (`0x0C08=0xFDB9`) | `0x09` `U43` reclaim + `U55/U56/U53` `AU34` trap (`<= 23 ns` even in `STOP2`) | `AP_NPOR=0` in `<= 23 ns` before Byte 1; `PC4` wakes `U3` for full re-verify | Zero Linux SPI access + `<= 23 ns` trap → `ABh` + `tRES1` → zero eMMC fallback | Zero Linux SPI access + `<= 23 ns` trap → `BUSY` poll `<= 2.5 s` + `66h`/`99h` | Zero Linux SPI access + `<= 23 ns` trap → `66h`/`99h` clears `ADS=1` | `RK3588 TRM Ch. 2 (0x0C08)`; `SCES219W`/`SCES217AA`/`SCES794G`; Winbond Rev J |
| **`CRU_GLB_SRST_SND` Direct** (`0x0C0C=0xECA8`) | BL31 SGRF blocks NS writes to `0x0C0C`; EVEN IF fired, `U55/U56/U53` traps BootROM `AU34` LOW in `<= 23 ns` (zero GPIO-retention bypass!) | `AP_NPOR=0` in `<= 23 ns` even with GPIO retention & `STOP2` → `PC4` wakes `U3` | Zero Linux SPI access + `<= 23 ns` trap → `ABh` + `tRES1` → zero eMMC fallback | Zero Linux SPI access + `<= 23 ns` trap → `BUSY` poll `<= 2.5 s` + `66h`/`99h` | Zero Linux SPI access + `<= 23 ns` trap → `66h`/`99h` restores 3B mode | `RK3588 TRM Ch. 2 (0x0C0C, 0x0C10)` & SGRF; `SCES219W`/`SCES217AA`/`SCES794G`; Winbond Rev J |
| **AP Internal WDT** (`soc_wdt_rstn`, default `SND` & BL31 `FST`) | `U55/U56/U53` traps BOTH default `SND` & BL31 `FST` in `<= 23 ns`; BL31 routes `CRU_GLB_RST_CON` (`0x0C10`) bits `[5:2]` to `FST` | `AP_NPOR=0` in `<= 23 ns` even in `STOP2`; full `U24` re-verify + `60 s × 3` watchdog | Zero Linux SPI access + `<= 23 ns` trap → `ABh` + `tRES1` → zero fallback | Zero Linux SPI access + `<= 23 ns` trap → `BUSY` poll `<= 2.5 s` + `66h`/`99h` | Zero Linux SPI access + `<= 23 ns` trap → `66h`/`99h` restores 3B mode | `RK3588 TRM Ch. 2 (0x0C10)` & Ch. 16 WDT; `SCES219W`/`SCES217AA`/`SCES794G` |
| **TSADC `TSHUT`** (`soc_tsadc_rstn` default `SND`/BL31 `FST` & PMIC) | CRU (default `SND` & `FST`): `U55/U56/U53` `<= 23 ns`; PMIC: `U56→U53` `<= 18 ns`; BL31 `0x0C10` → `FST` | Both CRU & PMIC paths latch `AP_NPOR=0` in pure hardware for full `U24` re-verify | Zero Linux SPI access + `<= 23 ns` trap → `ABh` + `tRES1` → zero fallback | Zero Linux SPI access + `<= 23 ns` trap → `BUSY` poll `<= 2.5 s` + `66h`/`99h` | Zero Linux SPI access + `<= 23 ns` trap → `66h`/`99h` restores 3B mode | `RK3588 TRM Ch. 2 (0x0C10)` & Ch. 21 TSADC; `SCES219W`/`SCES217AA`/`SCES794G` |

### 2.4 Trusted EC Maintenance Window (`ec_nor_write_env_meta()`) & `240 s` EC-Attested `recovery` Updater Mode (`Critic R3-5` Closure)
- **Trusted EC Maintenance Window (`ec_nor_write_env_meta()`):** Legal **ONLY** while `U3` owns `U43` `A`-side (`PB3=0`, AP physically disconnected — either `AP_NPOR=LOW` during boot/attempt-increment/fallback OR runtime after `0x09 RELEASE_NOR_TO_EC`):
  1. Verify `PB3=0, PB4=0` (`U43` `A`-side owned by `U3`, AP disconnected).
  2. Drive `PC2=HIGH` → wait `tWHSL >= 20 ns` → clear `BP`/`CMP` in SR-1/SR-2.
  3. Erase, program, and verify ONLY the single alternating `env_meta_a`/`env_meta_b` sector.
  4. Restore `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b` (`0x00000000..0x01F7FFFF`) → drive `PC2=LOW` → wait `tSHWL >= 100 ns`.
  5. **Mandatory SR-1/SR-2/SR-3 readback verification** before ever handing `U43` to `B`-side or releasing `AP_NPOR=1` — **fail closed holding `AP_NPOR=0` on any mismatch!**
- **EC-Attested `recovery` Updater Mode (`0x0A` / `0x0B`, `240 s` WDT):**
  1. **Stage (Normal OS, `U43` reclaimed `PB3=0`, `PC2=LOW`):** `openphone-ota` stages the signed bundle on eMMC, sends `0x0A REQUEST_UPDATER_MODE` over `AP_EC_I2C` (`0x38`), and reboots.
  2. **EC Verify & Grant (`U3`):** `U3` holds `AP_NPOR=0`, **refuses updater mode if any `U55`/`U56`/`U53` `FSPI_CS0N` hardware-trap fault is latched**, verifies immutable `recovery` FIT in `U24` against `TROPIC01` + monotonic floor, raises `PC2=HIGH` solely for this single verified `recovery` boot with **`240 s` updater WDT** (`> 155 s` worst-case `56×2.0 s tBE2_max + 14,336×3 ms tPP_max` per Winbond Rev J), hands `U43` to `B`-side, and boots `recovery`.
  3. **Attested Write (`recovery`):** Updates **ONLY** inactive `boot_nor` + paired alternating `env_meta` (preserving newer OTA records; `boot_idb` and `recovery` are **immutable to v1 OTA**, updated via offline SWD/bench only or Phase 6), and sends `0x0B FINISH_UPDATER_REBOOT`.
  4. **EC Relock & Mandatory Readback (`U3`):** Drops `PB0=0`, reclaims `U43` `A`-side, runs `ABh` + `BUSY` poll + `66h`/`99h`, restores `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b`, drives `PC2=LOW`, performs **mandatory SR-1/2/3 readback verification** (fail closed on mismatch), re-verifies vs `TROPIC01`, and boots the new slot (`60 s × 3` rollback watchdog).

---

## 3. Complete `64/64` `U3` (`STM32U575RIT6`, LQFP-64 Non-SMPS) `DS13737 Rev 10` Audit

Verified directly against `ST DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 (pp. 104–127), Fig. 12 (p. 93), and Fig. 24 (p. 151): **`23` Rev A.2 wired + `24` Rev B `u3_delta` (`47` wired; `PD2` pin `54` restored to `spare_gpio` after D12 hardware `FSPI_CS0N` trap replaced `AP_ALIVE_EC`) + `11` system/power/GND (incl. `VCAP` pin `30`) + `6` verified spare GPIOs = `64/64`**, **`0` pin conflicts**, **`0` EXTI collisions** (`9` unique IRQ EXTI lines: `0, 3, 4, 5, 6, 7, 8, 9, 11`; `PA8` polled).

- **`VCAP` Pin `30` Requirement (`DS13737 Rev 10 Fig. 24 p. 151`):** `COUT = 4.7 µF ± 20%` (or `2× 2.2 µF`), `ESR < 20 mΩ @ 3 MHz`, rated voltage `>= 10 V`, placed directly at pin `30` to `GND`.
- **Mandatory `M4` EXTI & UCPD Guards:**
  1. Never configure `PB4` (pin `56`, `NOR_MUX_EN_N`) as `EXTI4` (`PC4` owns `EXTI4`), `PC2` (pin `10`, `U24_WP_N`) as `EXTI2`, or `PB9` (pin `62`, `EC_AP_RST_LATCH_CLK`) as `EXTI9` (`PC9` owns `EXTI9`).
  2. Set `PWR_UCPDR.UCPD_DBDIS = 1` in early EC init so UCPD dead-battery `5.1 kΩ` `Rd` pull-downs on `PA15` (pin `50`) and `PB15` (pin `36`) are disabled after boot (`DS13737 Rev 10 p. 130 fn. 4`; during EC reset, `Rd` + `100 kΩ` PD beneficially reinforce `PB15=0` → `U52.A=0` → pin `6 = 0 V`).
  3. Hardware `U54` (`>= 180 ms`) + `U50` (`SN74LVC1G00DBVR`) eliminates both `1→0` and `0→1` `PC5` glitches in hardware; on unexpected `PA11` (`EXTI11`) fall, EC holds `W_DISABLE1#=LOW` & `PB15=0` and executes one clean restart only once `INA232 VSYS >= 3.51 V`.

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
| **`10`** | **`PC2`** | `I/O` | **`FT_ha`** | `107` | **`rev_b_delta`** | **`U24_WP_N` (`10 kΩ` PD → `U24.3` `/WP` on `W25Q256JWEIM`; HIGH only in `ec_nor_write_env_meta()` or `240 s` recovery Updater Mode)** |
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
| **`24`** | **`PC4`** | `I/O` | **`FT_ha`** | `110` | **`rev_b_delta`** | **`AP_RESET_SENSE` (`EXTI4`, ext `10 kΩ` PD, post-`U18` `AP_NPOR`; wakes `U3` after `U55/U56/U53` latch)** |
| **`25`** | **`PC5`** | `I/O` | **`FT_at`** | `110` | **`rev_b_delta`** | **`BB_RI_WAKE_WKUP5` (`EXTI5`/`WKUP5` active-LOW ← `U46` OR gate w/ `U50` `1G00` NAND)** |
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
| **`36`** | **`PB15`** | `I/O` | **`FT_c`** | `115` | **`rev_b_delta`** | **`BB_FULL_CARD_PWR_OFF_N` (`100 kΩ` PD → `U52.A` `1G08` AND `U54` `>= 180 ms` `Tpr` → M.2 pin `6`; `UCPD_DBDIS=1`)** |
| `37` | `PC6` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_CELL` (`EXTI6`) |
| `38` | `PC7` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_WIFI` (`EXTI7`) |
| `39` | `PC8` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `EC_KILL_SW_MIC_N` (`EXTI8`) |
| `40` | `PC9` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `KILL_SW_CAM` (`EXTI9`) |
| `41` | `PA8` | `I/O` | `FT_hv` | `119` | `rev_a_wired` | `KILL_SW_GNSS` (polled `<= 250 ms`) |
| `42` | `PA9` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_TX` (`AF7_USART1`) |
| `43` | `PA10` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_RX` (`AF7_USART1`) |
| **`44`** | **`PA11`** | `I/O` | **`FT_u`** | `120` | **`rev_b_delta`** | **`BB_PWR_GOOD_SW` (`EXTI11` ← `U49` `SW1 AND U9.PG`; on fall holds `W_DISABLE1#=LOW`/`PB15=0`, restarts once `VSYS >= 3.51 V`)** |
| `45` | `PA12` | `I/O` | `FT_u` | `120` | `spare_gpio` | Spare GPIO |
| `46` | `PA13` | `I/O` | `FT` | `120` | `rev_b_delta` | `SWDIO` (`AF0_SWJ`) |
| `47` | `VSS` | `S` | `-` | `120` | `system_power` | `GND` |
| `48` | `VDDUSB` | `S` | `-` | `120` | `system_power` | `1V8_AON` + `100 nF` |
| `49` | `PA14` | `I/O` | `FT` | `120` | `rev_b_delta` | `SWCLK` (`AF0_SWJ`) |
| `50` | `PA15` | `I/O` | `FT_c` | `120` | `rev_b_delta` | `SPI3_NSS` (`AF6_SPI3` `U43.S1A`; `UCPD_DBDIS=1`) |
| `51` | `PC10` | `I/O` | `FT_a` | `121` | `rev_b_delta` | `SPI3_SCK` (`AF6_SPI3` `U43.S2A`) |
| `52` | `PC11` | `I/O` | `FT_ha` | `121` | `rev_b_delta` | `SPI3_MISO` (`AF6_SPI3` `U43.S4A`) |
| `53` | `PC12` | `I/O` | `FT_hav` | `121` | `rev_b_delta` | `SPI3_MOSI` (`AF6_SPI3` `U43.S3A`) |
| **`54`** | **`PD2`** | `I/O` | **`FT`** | `122` | **`spare_gpio`** | **Spare GPIO (freed in D12 after pure-hardware `U55/U56/U53` `FSPI_CS0N` trap replaced `AP_ALIVE_EC`)** |
| `55` | `PB3` | `I/O` | `FT_fa` | `124` | `rev_b_delta` | `NOR_MUX_SEL` (`10 kΩ` PD → `U43.SEL` & `U55.A`; reclaimed via `0x09`) |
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

## 4. Complete `75/75` `M.2 Key-B 3052` Per-SKU Disposition (`C2` + `R2-5` + `R3-2`)

> [!WARNING]
> **Pin `24` Defaults to `VDDIO_1V8` (Power Output) on BOTH SKUs & RedCap Reserved Pins `29/31/35/37`:**
> Both **`RM520N-GL`** (`Hardware Design V1.0`, Table 5 p. 20) **and** **`RM255C-GL`** (`Hardware Design V1.0.0 Prelim`, Table 27 p. 48) drive pin `24` as **`VDDIO_1V8`** by default — all **`4× 0 Ω` `R_PCM_*` straps stay DNP** on both default builds. Furthermore, `RM255C-GL` Table 5 marks SuperSpeed pins **`29, 31, 35, 37` `RESERVED` (unconnected)**: Rev B places **`4×` explicit `0201` stuffing links** (**`R_BB_SS_RX_N/P`** `0 Ω` on pins `29/31`; **`C_BB_SS_TX_N/P`** `100 nF` on pins `35/37`) — **POPULATED on `RM520N-GL -AA`, DNP on `RM255C-GL` RedCap**.

- **`U9.PG` Bias (`SLVSH28A §6.1 p. 5`):** Always-on `1V8_AON` pull-up REMOVED from `U9.PG` (pin `3`)! Biased strictly from **`U9.VCC` (pin `18`)** via **`R_PG_PU = 47 kΩ` to `U9.VCC` + `R_PG_PD = 100 kΩ` to `GND`**: `V_PG = 0.680 × U9.VCC` (`0.00 V` when `U9` disabled/collapsing, `2.04–3.71 V` when `U9` ON & `PG` Hi-Z, `<= 0.01 V` when `PG` asserts low; strictly `<= U9.VCC < U9.VCC + 0.3 V`, satisfies `SN74LVC1G08` `SCES217AA` `VIH >= 1.27 V` / `VIL <= 0.58 V` / `VI_max = 5.5 V`, `0 µA` `1V8_AON` leakage).
- **`U49` (`SN74LVC1G08DBVR`) → `U48` (`TPS22918DBVR`, `TI SLVSD76C`, `45/60 Ω` QOD) → `U54` (`TPS3808G15DBVR`, `TI SBVS050N`, `t_d = 180–420 ms`):** `U49` (`KILL_SW_CELL AND U9.PG` → `BB_PWR_GOOD_SW`) gates `U48.ON` and `U3.PA11`. `U54` (`VDD = 1V8_AON`, `SENSE = VDD_BB_1V8_SW`, `VIT = 1.40 V ± 1.5%`, `CT` via `100 kΩ` to `1V8_AON` per `SBVS050N §7.3.2 Fig. 7-2(a) p. 11`) drives `BB_TPR_ELAPSED_H` (`RESET_N`, `100 kΩ` PU to `VDD_BB_1V8_SW`) → `U52.B` and `U50.B`.
- **Control Terminations (`{6, 8, 23, 67}`):**
  - **Pin `6` (`FULL_CARD_POWER_OFF#`, int `100 kΩ` PD, `VIHmin = 1.19 V`, LOW=OFF):** Driven push-pull `1.8 V` by **`U52` (`SN74LVC1G08DBVR` 2-input AND, `TI SCES217AA`, powered from `VDD_BB_1V8_SW`, `Ioff`: `A = U3.PB15` [`100 kΩ` PD + UCPD `Rd`], `B = BB_TPR_ELAPSED_H` [`U54.RESET_N`] → `Y = M.2 pin 6`)**, guaranteeing `0 V` for `>= 180 ms` (`+80 ms` above `RM520N-GL` `100 ms` `Tpr`) on every `SW1` or `U9.PG` rail cycle even if `U3` is completely frozen with `PB15=HIGH`! (`IWDG` covers permanently hung EC outside a rail cycle; production `RM255C-GL` `Tpr` gated before enabling RedCap SKU.)
  - **Pin `8` (`W_DISABLE1#`, active-LOW Airplane):** `10 kΩ` PU to `VDD_BB_1V8_SW` + open-drain NFET from `U3.PB10` (pin `29`, `FT_fhv`; `0 µA` on `SW1=OFF` or `U9` fault).
  - **Pin `23` (`WAKE_ON_WAN#`, OD active-LOW `1 s` pulse):** `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46.A` (`SN74LVC1G32DBVR` OR gate, `B = U50` `SN74LVC1G00DBVR` NAND → zero `1→0` and zero `0→1` glitches in hardware).
  - **Pin `67` (`RESET#`, int `1.8 V` PU, active-LOW):** Open-drain NFET from `U3.PA1` (pin `15`, `FT_hat`; `200–400 ms` pulse per `RM520N` Table 12; `0 µA` on `SW1=OFF` or `U9` fault).

| Pins | Signal / Group | `RM520N-GL` (`V1.0` Released) | `RM255C-GL` (`V1.0.0` Prelim) | Rev B Carrier Disposition |
| :--- | :--- | :--- | :--- | :--- |
| `1, 21` | `CONFIG_3, CONFIG_0` | NC internally | NC internally | `NM-0R` / NC |
| `69` | `CONFIG_1` | **GND internally** | **GND internally** | `M2_CONFIG_1_0R` / NC |
| `75` | `CONFIG_2` | NC internally | **GND internally (Table 26)** | `M2_CONFIG_2_DNP` (`NM-0R` / NC — safe for both) |
| `2, 4, 70, 72, 74` | `VCC` | `3.135–4.40 V` (`3 A` cont) | `3.135–4.40 V` (`3 A` cont / `4 A` peak) | **`VCC_BB_3V7`** (`U9` `TPS552892RYQR` regulated `3.79 V`) |
| `3, 5, 11, 27, 33, 39, 45, 51, 57, 71, 73` | `GND` (11 pins) | Ground | Ground | `GND` |
| `12–19` | Mechanical Notch (8 pos) | Key-B Notch | Key-B Notch | No contacts |
| **`6`** | **`FULL_CARD_POWER_OFF#`** | DI, int `100 kΩ` PD (`Tpr >= 100 ms`) | DI, int `100 kΩ` PD (`Tpr` TBD — gated) | **`U3.PB15` (`100 kΩ` PD) → `U52.A` (`1G08` on `VDD_BB_1V8_SW`) AND `U54.RESET_N` (`TPS3808G15` `>= 180 ms` HW `Tpr`)** |
| `7, 9` | `USB_DP, USB_DM` | USB 2.0 `D+`/`D-` | USB 2.0 `D+`/`D-` | `U10` (`TS3USB221ARSER`) ↔ `U1.AW6`/`AV6` |
| `8` | `W_DISABLE1#` | DI, int `100 kΩ` PU `1.8 V` | DI `1.8 V` RF disable | `10 kΩ` PU to `VDD_BB_1V8_SW` + OD NFET (`U3.PB10`) |
| `10` | `LED_WWAN#` | OD `VCC` | OD `VCC` | TP / optional LED to `VCC_BB_3V7` only |
| `20, 22, 28` | `PCM_CLK/DIN/SYNC` | `RESERVED` (NC) | Optional `PCM_*` (`1.8 V`) | `0 Ω` **DNP** straps `R_PCM_CLK/DIN/SYNC` |
| `23` | `WAKE_ON_WAN#` | OD active-LOW `1 s` | OD active-LOW `1 s` | `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46` (`1G32` w/ `U50` `1G00` NAND) → `U3.PC5` |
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

## 5. `U49`/`U54`/`U50`/`U46`/`U48`/`U52` Startup & Fault Interlock, `U47`/`U10` & `U51` (`J36`) (`R3-2` + `R3-3`)

### 5.1 Complete `SW1 × 1V8_AON × U9.VCC/PG × U54 × U3` Power-Startup & Fault Truth Table
(`U39` already uses both channels in Rev A: `U39A = CELL_USB_nOE`, `U39B = EC_KILL_SW_MIC_N`. `U49 = SN74LVC1G08DBVR`, `U54 = TPS3808G15DBVR` [`t_d = 180–420 ms`], `U50 = SN74LVC1G00DBVR` NAND, `U46 = SN74LVC1G32DBVR` OR, `U48 = TPS22918DBVR` [`TI SLVSD76C` `45/60 Ω` QOD], `U52 = SN74LVC1G08DBVR` AND on `VDD_BB_1V8_SW`.)

| Scenario | `SW1` | `1V8_AON` | `U9.VCC / PG` | `U54` (`RESET_N`) | `U3` State | `VCC_BB_3V7` | `VDD_BB_1V8_SW` (`U48`) | M.2 Pin `6` (`U52`) | Pins `8/23/67` Inj. | `U3.PC5` (`U46.Y`) |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `SW1=OFF`, `1V8_AON=1.8 V`, EC running | `0` | `1` | `0 V / 0.00 V` | `0` | `running` | `0 V` (`Q_BB_DISCHG`) | `0 V` (`45/60 Ω` QOD) | **`0 V`** (`U52` off `Ioff`) | **`0 µA`** | **`1` (HIGH, `U50=1`)** |
| `SW1=ON`, `1V8_AON=0 V` (cold/off) | `1` | `0` | `0 V / 0.00 V` | `0` | `off` | `0 V` | `0 V` | **`0 V`** | **`0 µA`** | `0 V` (all off) |
| `SW1=ON`, `1V8_AON=1.8 V`, `U3` reset | `1` | `1` | `ON / 2.04–3.71 V` | `1` | `reset` | `3.79 V` | `1.8 V` | **`0 V`** (`100 kΩ` PD + `Rd` → `U52.A=0`) | Normal powered | `1` (idle HIGH) |
| `SW1=ON`, `1V8_AON=1.8 V`, `U3` stalled LOW | `1` | `1` | `ON / 2.04–3.71 V` | `1` | `stalled_LOW` | `3.79 V` | `1.8 V` | **`0 V`** (`U52.A=0`) | Normal powered | `1` (idle HIGH) |
| `SW1=ON`, `U9` soft-start / `VCC` collapsing | `1` | `1` | `ramping / <= 0.01 V` | `0` | `running` | Ramping / `0 V` | **`0 V`** (`U49=0`) | **`0 V`** (`U52` off & `U54=0`) | **`0 µA`** | **`1` (HIGH, `U50=1`)** |
| `SW1=ON`, `U9.PG=1`, `Tpr` wait (`0..180 ms` min) | `1` | `1` | `ON / 2.04–3.71 V` | `0` | `running` | `3.79 V` | `1.8 V` | **`0 V`** (`U54.B=0` & `PB15=0`) | Normal powered | **`1` (HIGH, `U50=1`, ZERO `0→1` glitch!)** |
| `SW1=ON`, `U9.PG 0→1` retry, **`U3` STALLED HIGH** | `1` | `1` | `ON / 2.04–3.71 V` | `0` | `stalled_HIGH` | `3.79 V` | `1.8 V` | **`0 V >= 180 ms` (`U54` HW interlock!)** | Normal powered | **`1` (HIGH, `U50=1`, ZERO glitch; `IWDG` resets hung EC)** |
| `SW1=ON`, `U9.PG=1`, `U54=1` (`t >= 180 ms`), active | `1` | `1` | `ON / 2.04–3.71 V` | `1` | `running` | `3.79 V` | `1.8 V` | **`1.8 V`** (`PB15=1 AND U54=1`) | Normal powered | `1` idle / `0` on `WAKE#` |
| `SW1=ON`, `U9` UVLO/OCP/thermal fault (`PG 1→0`) | `1` | `1` | `fault / <= 0.01 V` | `0` | `running` | `0 V` | **`0 V`** (`U49=0` → QOD) | **`0 V`** (`U52` off + `U54=0` + `PB15=0`) | **`0 µA`** | **`1` (HIGH `< 10 ns`, ZERO `1→0` glitch!)** |

### 5.2 `U47` (`TMUXHS4212IRKSR`), `U10` (`TS3USB221ARSER`) & `U51` (`TPS7A5201RPSR` Slot-3 Kelvin Sense for `J36`)
- **`U47` (`TI SLASEP7A`):** Powered from `1V8_AON` (`1.71–1.98 V`); mandatory pins `1` & `10` tied to `1V8_AON`; `SEL` pin `9` = `GND`; `OEn` pin `2` push-pull from `U39A` `CELL_USB_nOE` (`ISTDN <= 5 µA`, `IHIZ,HS <= 5 µA`). `HD3SS3212IRKSR` excluded.
- **`U10` Symmetry:** `AP_AW6/AV6` → `U10.8/7` ↔ `U10.1/2` → `U4.7/9`; `U10.6` (`OE`) driven push-pull by `U39A`.
- **`U1` USB3 PHY Rails (`H34` & `J36`, Closing `Critic R3-3` & `Challenger R3-3`):**
  - **`H34` (`PCIE20_SATA30_USB30_2_AVDD_1V8`):** `VDD_USB3_PHY_1V8` from `RK806S-5 U5` **`PLDO2`** (`1.80 V ± 3%`, `300 mA` max, POR default `1.8 V` in **Slot 5** per `RK806S Rev 1.5 Table 4-3 p. 31`) + ferrite + `4.7 µF + 1 µF + 100 nF`.
  - **`J36` (`PCIE20_SATA30_USB30_2_AVDD_0V85`):** Dedicated **`U51 = TI TPS7A5201RPSR`** (`TI SBVS295A`, Mar 2020; 12-pin `2.2×2.5 mm` VQFN `RPS`, `2.0 A`, `VIN = 1.4–6.5 V`, `VDO_max = 125 mV @ 2 A`, `VFB = 0.800 V ± 0.75%` MAX over full line `1.4–6.5 V`, load `5 mA–2 A`, temp `-40..+125 °C`, `IFB <= 100 nA`, active discharge `SBVS295A §7.3.2.2.3`, `PENDING_M2_TRUTH_PIN`):
    - **`IN` (pins `1, 2`) & `EN` (pin `3`) = `1V8_AON` (`RK806S-5 BUCK8`, Slot 3, `1.746–1.854 V`, `3.0 A` max)**; `VBIAS` (pin `5`) open; `CIN = 22 µF`, `COUT = 47 µF` (`>= 25 µF` eff), **`CNR/SS = 4.7 nF` (`t_SS = 0.42–0.94 ms`, settling `>= 1.0 ms` BEFORE Slot 5 `H34` & `VDD_3V3_IO`!)**, `CFF = DNP`, **`R_PRELOAD = 160 Ω`** (`5.33 mA`, strictly inside `5 mA–2 A` guaranteed `±0.75%` spec; `~9.5 mW` standby draw noted for `M4`/`M5` sleep review).
    - **Kelvin Remote Sense & Ball-Level Corners (`R1 = 1.00 kΩ ±0.1%`, `R2 = 15.0 kΩ ±0.1%`, `I_div = 53.3 µA >> 5 µA`):** Remote FB sense routed directly to **`J36` load side of the `120 Ω` ferrite bead** (ferrite DCR inside regulation loop); post-sense ball-escape trace **`<= 25 mΩ`** → **`<= 3.75 mV` / `<= 0.44%` IR drop @ `150 mA`** (`max_ir_drop_pct: 0.45`, `v_tol_pct: 2.0`).
    - **`V_sense_nom = 0.85333 V`**, **`V_sense_hi = 0.85994 V`** (`+15.6 mV` below `0.8755 V`), **`V_sense_lo = 0.84673 V`**, **`V_J36_ball_lo = 0.84298 V`** (**`+18.5 mV` above `0.8245 V`**!). Headroom `= 886 mV >> 125 mV` max `VDO`; thermal `PD = 0.147 W` nom / `0.156 W` max @ `150 mA`.
    - **Sequencing Table (POR / PMIC Restart / Sleep / Power-Down):**
      - *Cold POR:* `VDD_LOGIC_0V75` (Slot 1) → `1V8_AON` (`BUCK8`, Slot 3) → `U51` `J36` (`Slot 3 + 0.42..0.94 ms`, settled `>= 1.0 ms` before Slot 5) → `H34` (`PLDO2` `1.8 V`, Slot 5) & `VDD_3V3_IO` (`BUCK4`, Slot 5) → `AP_NPOR` release (`Slot 12`, `>= 12 ms`; PHY held in reset through settling).
      - *PMIC `RESETB` Restart:* `AP_NPOR=LOW` immediately via `U56→U53→U18`; if rails cycle, `U51` active discharge collapses `J36` with `1V8_AON` and re-ramps in Slot 3 ahead of Slot 5.
      - *`mem` Sleep / Resume:* `1V8_AON` stays UP → `J36` stays regulated (`~9.5 mW` preload draw flagged for `M4`/`M5` sleep review); PHY power-gated internally by RK3588S PMU.
      - *Power-Down:* `AP_NPOR=LOW` first → Slot 5 (`VDD_3V3_IO`, `H34`) ramps down before Slot 3 `1V8_AON` → `U51` active discharge pulls `J36` cleanly to `0 V` (exact reverse of POR).

---

## 6. `U9` (`TI TPS552892RYQR`) Regulated `3.79 V` Buck-Boost, Lower `EN/UVLO` & `R_cell`-Modeled Matrix (`R3-1`)

- **Selected Part (`U9`):** **`TI TPS552892RYQR`** (`TI SLVSH28A`, Apr 2023; 4-MOSFET synchronous buck-boost, 21-pin `RYQ` VQFN-HR `3.0×5.0 mm`, `VIN = 3.0–36 V`, `ILIM_AVG = 7.0 A min / 8.0 A typ`, `VREF = 1.188/1.200/1.212 V` ±1% `-40..+125 °C`, NO I²C required, `PENDING_M2_TRUTH_PIN`).
- **Pin `18` (`VCC`) Cap (`SLVSH28A Table 5-1 p. 4`):** Upgraded to **`2× 10 µF 0603 X5R 10 V`** (`>= 10 µF` effective after DC bias, strictly `> 4.7 µF` minimum).
- **`M2` SPICE / Phase 5 Low-`VIN` Verification Gates:** Explicitly gates conservative `η = 90%`, low-`VIN` (`3.1–3.4 V`) `ILIM_AVG` / `RDS(on)` (`7.0 A` tabulated at `8 V / 20 V / 5.2 V`), `VCC` LDO supply switchover (`~5.9/6.2 V`, `EXTVCC` floating) & `BOOT1`/`BOOT2` near-unity refresh, and USB-PD adapter input-current (`IINLIM`/`VINDPM`) / thermal (`TREG`) limiting.
- **FB Divider (`R_FB_UP = 100 kΩ ±0.1%`, `R_FB_BT = 46.4 kΩ ±0.1%`):** `VOUT_nom = 3.7862 V`, `VOUT_lo = 3.7332 V` (`3.6732 V` @ `4 A` across `15 mΩ` copper, `+538 mV` above `3.135 V`), `VOUT_hi = 3.8693 V` (`+531 mV` below `4.40 V`).
- **Shutdown Blocking & Bleed:** `ISD = 0.8/3 µA` (`VIN`), `IVOUT_LKG = 1/20 µA` (`VOUT=20 V, SW2=0 V`, `SLVSH28A §6.5 p. 6` — separate datasheet test conditions, do not alone prove zero injection at arbitrary bias) + `Q_BB_DISCHG` (`DMN2058U`, gate = `KILL_CELL_ACTIVE_H`) + `100 Ω / 0.25 W` bleed (`τ = 50.6 ms`).
- **Lower `SW1`-Gated `EN/UVLO` (`Q_UV_P = DMG2301L` + `R_UV_P_GS = 100 kΩ` to `VSYS_NVDC` + `Q_UV_N = DMN2058U` [gate = `SW1`]):**
  - **`R_UV1 = 24.9 kΩ ±0.1%`, `R_UV2 = 15.0 kΩ ±0.1%`** (`VUVLO = 1.20/1.23/1.26 V`, `VUVLO_HYS = 5/10/15 mV`, `IUVLO = 4.4/5.0/5.6 µA`):
  - **`V_IN(ON) = 3.1880 / 3.2718 / 3.3558 V`**
  - **`V_IN(OFF) = 3.0086 / 3.1207 / 3.2330 V`** (exact single-resistor correlated: `3.0089 / 3.1207 / 3.2328 V`; **`> 3.000 V` `VIN_min` at EVERY corner!**)
  - **Mandatory permitted floor:** **`VSYS >= V_IN(OFF)max + 0.050 V = 3.283 V`** AND **`I_BAT <= 6.00 A` cont / `<= 7.65 A` peak (`<= 1 s`)** at `VOUT_hi = 3.8693 V`, `η = 90%`, full `0.5 A` Wi-Fi `U29` co-load!
  - **Graceful UVLO-trip recovery (`M4`, NO hiccup loop):** On unexpected `PA11` falling edge, EC holds `W_DISABLE1#=LOW` & `PB15=0`, checks `INA232 VSYS`, and executes one clean re-timed restart (`U54 >= 180 ms`) only once `VSYS >= V_IN(ON)max + 0.15 V = 3.51 V`.

### Re-Derived `R_cell` + Both-FB-Corners Battery & USB-PD Matrix (`η = 90%`, `R_path = 34 mΩ`, Full `0.5 A` Wi-Fi `U29` Co-Load)

| Case (`R_cell` per Temp, Full `0.5 A` Wi-Fi Included) | `V_OCV` | `I_sys` | `I_out` | `V_SYS` (`VOUT_lo`) | `V_SYS` (`VOUT_hi`) | Margin vs `3.233 V` | `I_BAT` / `I_sup` (`VOUT_hi`) | Permitted / EC Policy Disposition |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `25 °C` (`60 mΩ`) `4.35 V` / `4.0 A` peak (`<= 1 s`) | `4.35 V` | `2.5 A` | `4.0 A` | `3.6926 V` | **`3.6751 V`** | `+442.1 mV` | `7.179 A <= 7.65 A` | **PASS** (`>= 4.00 V` OCV peak tier) |
| `25 °C` (`60 mΩ`) `4.35 V` / `3.0 A` cont | `4.35 V` | `2.5 A` | `3.0 A` | `3.8078 V` | **`3.7956 V`** | `+562.6 mV` | `5.898 A <= 6.00 A` | **PASS** (`>= 3.85 V` OCV cont tier) |
| `25 °C` (`60 mΩ`) **`4.00 V` / `4.0 A` peak floor** | `4.00 V` | `2.0 A` | `4.0 A` | `3.3459 V` | **`3.3260 V`** | `+92.9 mV` | `7.171 A <= 7.65 A` | **PASS** (`4.0 A` peak permitted `>= 4.00 V`) |
| `25 °C` (`60 mΩ`) **`3.85 V` / `3.0 A` cont floor** | `3.85 V` | `2.0 A` | `3.0 A` | `3.3084 V` | **`3.2939 V`** | `+60.9 mV` | `5.916 A <= 6.00 A` | **PASS** (`3.0 A` cont permitted `>= 3.85 V`) |
| `25 °C` (`60 mΩ`) `3.85 V` / `4.0 A` peak | `3.85 V` | `2.0 A` | `4.0 A` | `3.1700 V` | `3.1486 V` | `-84.4 mV` | `7.462 A` | **EC BLOCKED** (`< 4.00 V` OCV) |
| `25 °C` (`60 mΩ`) **`3.72 V` / `2.0 A` back-off** | `3.72 V` | `2.0 A` | `2.0 A` | `3.2954 V` | **`3.2860 V`** | `+53.0 mV` | `4.617 A <= 6.00 A` | **PASS** (`2.0 A` back-off `>= 3.72 V`) |
| `25 °C` (`60 mΩ`) **`3.62 V` / `1.5 A` back-off** | `3.62 V` | `1.5 A` | `1.5 A` | `3.3019 V` | **`3.2950 V`** | `+62.0 mV` | `3.457 A <= 6.00 A` | **PASS** (`1.5 A` floor `>= 3.62 V`) |
| `25 °C` (`60 mΩ`) `3.55 V` / `1.5 A` | `3.55 V` | `1.5 A` | `1.5 A` | `3.2278 V` | `3.2208 V` | `-12.2 mV` | `3.502 A` | **EC INHIBIT** (`< 3.62 V` or `VSYS < 3.35 V`) |
| `25 °C` (`60 mΩ`) `3.45 V` / `2.0 A` | `3.45 V` | `2.0 A` | `2.0 A` | `3.0023 V` | `2.9918 V` | `-241.2 mV` | `4.874 A` | **EC INHIBIT** (cellular TX blocked; idle `0 A` `3.309 V` OK) |
| `25 °C` (`60 mΩ`) `3.2725 V` / `0.0 A` | `3.2725 V` | `1.5 A` | `0.0 A` | `3.1315 V` | `3.1315 V` | `-101.5 mV` | `1.500 A` | **EC INHIBIT + HW `U9` UVLO OFF** |
| `0 °C` EOL (`150 mΩ`) **`4.20 V` / `2.0 A` cont** | `4.20 V` | `1.5 A` | `2.0 A` | `3.4861 V` | **`3.4678 V`** | `+234.7 mV` | `3.980 A <= 6.00 A` | **PASS** (`0 °C` `2.0 A` cap `>= 4.20 V`) |
| `0 °C` EOL (`150 mΩ`) **`4.00 V` / `1.5 A` cont** | `4.00 V` | `1.5 A` | `1.5 A` | `3.3859 V` | **`3.3721 V`** | `+139.1 mV` | `3.412 A <= 6.00 A` | **PASS** (`0 °C` `1.5 A` cap `>= 4.00 V`) |
| `0 °C` EOL (`150 mΩ`) **`3.85 V` / `1.0 A` floor** | `3.85 V` | `1.5 A` | `1.0 A` | `3.3459 V` | **`3.3369 V`** | `+103.9 mV` | `2.788 A <= 6.00 A` | **PASS** (`0 °C` `1.0 A` floor `>= 3.85 V`; inhibit `< 3.85 V`) |
| `0 °C` EOL (`150 mΩ`) `3.65 V` / `1.0 A` | `3.65 V` | `1.2 A` | `1.0 A` | `3.1899 V` | `3.1805 V` | `-52.5 mV` | `2.552 A` | **EC INHIBIT** (`0 °C` `< 3.85 V` or `VSYS < 3.35 V`) |
| USB-PD `3.2725 V` (`POR 3.5 V` / `M4 3.7 V`) | `3.2725 V` | `2.5 A` | `1.5 A` | `3.50/3.70 V` | **`3.50/3.70 V`** | `>= +267 mV` | `I_sup = 0.00 A` (`I_tot <= 4.34 A < 5 A`) | **PASS** (buck-only cap `<= 1.5 A`; Phase 5 adapter/thermal gate) |
| USB-PD `3.55 V` Supp (`25 °C` `60 mΩ`) `3 A` / `4 A` | `3.55 V` | `2.5 A` | `3 A / 4 A` | `3.440 / 3.314 V` | **`3.432 / 3.294 V`** | `+199 / +61 mV` | `I_sup = 1.26 / 2.72 A` | **PASS** (`25 °C` supplement; Phase 5 adapter/thermal gate) |
| USB-PD `3.55 V` Supp (`0 °C` `150 mΩ`) `3 A` / `4 A` | `3.55 V` | `2.5 A` | `3 A / 4 A` | `3.306 / 2.976 V` | **`3.288 V`** / `2.930 V` | `+55 / -303 mV` | `I_sup = 1.42 A` (`4 A` blocked) | **`3 A` PASS / `4 A` BLOCKED** at `0 °C` (`<= 3.0 A` cap) |
| USB-PD `VREG ∈ {4.144, 4.208 POR, 4.352 V}` `4 A` | `4.14–4.35 V` | `2.5 A` | `4.0 A` | `3.99–4.21 V` | **`3.97–4.20 V`** | `>= +741 mV` | `I_sup <= 1.80 A <= 1 s` | **Buck PASS (`3.673–3.869 V`, ZERO OVLO, ZERO latch-off)** |

---

## 7. `U1` (`RK3588S`) `1,253`-Ball Inventory, Honest `FU-009` Scope & `M2` Truth Queue

- **`ball_inventory`:** **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts; extracted from `RK3588S` Datasheet Rev 1.1, no independent BSDL file cited).
- **`preliminary_26_reconciliation`:** **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`22/26` closed; **`AM2`, `H1`, `B7`, `A33`** explicitly OPEN pending `M2` LPDDR4X channel truth vs `H9HCNNNCPMMLXR-NEE`).
- **`supply_rail_mapping`:** **`PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2`** (only the `2` active Rev B USB3 PHY groups `H34` = `RK806S-5 PLDO2` `1.80 V` Slot 5 and `J36` = dedicated `U51` `TPS7A5201RPSR` `0.853 V` LDO off `1V8_AON` Slot 3 carry `regulated_source` assignments here; the remaining `67` groups are deferred to `M2` schematic capture).
- **`stackup_8l_feasibility`:** **`PRELIMINARY_PENDING_M2_ROUTING`** (closes only at `M2` `0/0` DRC).
- **`M2` Stage A `ComponentTruth` Pinning Queue (`PENDING_M2_TRUTH_PIN`):** `U4` (`RM520N-GL -AA` + production `RM255C-GL`), `U9` (`TPS552892RYQR`, `TI SLVSH28A` + low-`VIN` bench gate), `U24` (`W25Q256JWEIM`, Winbond Rev J), `U46`/`U55` (`SN74LVC1G32DBVR`, `TI SCES219W`), `U47` (`TMUXHS4212IRKSR`, `TI SLASEP7A`), `U50` (`SN74LVC1G00DBVR`, `TI SCES212AC`), `U51` (`TPS7A5201RPSR`, `TI SBVS295A`), `U53` (`SN74LVC1G74DCUR`, `TI SCES794G`), `U54` (`TPS3808G15DBVR`, `TI SBVS050N`).
