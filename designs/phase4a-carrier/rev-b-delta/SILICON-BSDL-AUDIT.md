# Rev B Silicon, BSDL & `ADR 0010` M.2 Key-B Audit (`M1` Round-6 Final Micro-Closures — `D14`)

- **Base Commit:** `7a009e6` (`revb-preorder-campaign`, Round-6 final micro-closures per `D14`)
- **ADRs:** [ADR 0008](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](../../../docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)
- **Machine-Readable Companions:** [silicon-bsdl-audit.json](silicon-bsdl-audit.json) · [rev-b-pinmux-delta.json](rev-b-pinmux-delta.json) · [electrical-intent-revb.json](electrical-intent-revb.json)
- **Stackup Feasibility (`FU-009` Honest Scope):** **`PRELIMINARY_PENDING_M2_ROUTING`** — no extra layer is indicated by the `M1` ball/rail inventory, but `8L 1+N+1` HDI feasibility closes only after `M2` KiCad `0/0` DRC copper fanout of all `666` GND + `184` power balls and `90 Ω` `USB30_HOST2` routing.

---

## 1. `datasheet_checks_closed` Status Summary

| ID | Status | Finding | Primary Citation |
| :--- | :---: | :--- | :--- |
| `check_1_ar37_fspi_d1_m2` | **CLOSED** | `U1.AR37` (`GPIO3_A1`) confirmed as **`FSPI_D1_M2`** (AF5). Rockchip `RK3588S` Datasheet Rev 1.1 Table 2-1 duplicates `FSPI_D2_M2` on `AR37` as a vendor documentation typo (true `FSPI_D2_M2` = `AT38`/`GPIO3_A2`, `FSPI_D3_M2` = `AT40`/`GPIO3_A3`). | Upstream Linux `arch/arm64/boot/dts/rockchip/rk3588-base-pinctrl.dtsi` (`fspim2_pins`) |
| `check_2_bootrom_spi_nor_offset` | **CLOSED** | `RK3588S` BootROM SPI-NOR `idbloader` (`RKNS` V2 little-endian magic) offset confirmed at **`0x00008000`** (`32 KiB`) inside `boot_idb` (`0x00000000..0x00080000`, `512 KiB`). Mainline U-Boot uses the RK3588S-specific `rksd` image layout at `0x8000` inside unified `u-boot-rockchip-spi.bin` flashed at `0x0` (never manually split-flash `dd seek=64`). | Mainline U-Boot `arch/arm/dts/rk3588s-u-boot.dtsi` (`rksd` @ `0x8000`), `tools/rkcommon.c` (`RKNS` V2 magic), `doc/board/rockchip/rockchip.rst` |
| `check_3_ap_reset_sense_warm_reset` | **CLOSED** | **Explicitly split by `PB3` ownership window (`D14`):** **(A) Window 3 runtime userspace (`PB3=0`, `PC2=0`, `AU34` hardware trap ARMED):** structurally closed across ALL `6` reset vectors (`PMIC_RESETB`, `EC_PB0`, `FST`, root-reachable `CRU_GLB_SRST_SND` `0xECA8`, WDT, TSHUT) × `4` flash states with zero ISR race via `0x09 RELEASE_NOR_TO_EC` (Linux FSPI unbound before `switch_root`) + pure-hardware 4-stage **`U55` (`1G32`, `7.2 ns`) + `U56` (`1G08`, `7.2 ns`) → `U53` (`1G74 CLR_N`, `12.9 ns`) → `U18` (`1G08`, `7.2 ns`)** latching `AP_NPOR=LOW` in **`<= 34.5 ns`** (`27.3 ns` to `U53.Q` / `PMIC_RESETB` @ `1.8 V, 15 pF, -40..+85 °C`, even in `STOP2`; `U3.PC4` `EXTI4` wakes `U3`). **(B) Windows 1 & 2 (`PB3=1`, `AU34` hardware trap explicitly UNARMED so legitimate FSPI transfers succeed):** Window 1 (`< 3 s`, `PC2=0`) stays hardware read-only (`/WP=LOW` on active `W25Q256JWEIM` via `U3.PC2` + `SRL=0, SRP=1, WPS=0, CMP=1, TB=0, BP[3:0]=0100b` locking SR-1/2/3 & `0x00000000..0x01F7FFFF`) with EC-verified images + `PMIC_RESETB` + `60 s × 3` EC WDT; Window 2 (`<= 240 s`, `PC2=1`, `196.80 s < 240 s` @ `tPP max = 5 ms`) runs common **`boot_entry_recover_and_relock()`** at `0x0A` entry (`PB0=0` before AP reset, fail-closed `REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED`) BEFORE verifying `boot_idb` + immutable `recovery` against `MC1`, plainly discloses that an AP-internal CRU reset mid-erase does NOT assert `AP_NPOR`/`PC4` until `0x0B` or the `240 s` EC WDT, and enforces the mandatory **5-part updater safe reset policy** (`RAM`-stage/unmount eMMC before first erase; orderly resets via `0x0B`; `panic=-1` halt; AP WDT disabled; `TSADC TSHUT` strictly `hw-tshut-mode = <1>` PMIC path clearing `U53` even while `PB3=1`) + `M2`/`M4`–`M5`/`M6` gates. BL31 programs `CRU_GLB_RST_CON` (`0x0C10`) WDT bits `11/6` & TSADC bits `0/1` to `FST` (TRM v1.1 pp. 202–203; SGRF lock claim dropped); `ec_nor_write_env_meta()` (`PB3=0`) & boot-entry relock wait `tW <= 30 ms` & `tSHWL >= 100 ns` before `PC2=LOW` with centralized SR readback across all release paths incl. `allow_recovery=True`. | Winbond `W25Q256JW SPI Rev J` (`2021-03-10`) §7.1.1 p. 17, §7.1.4 p. 18, §7.1.10–11 pp. 21–22, §8.1.1 p. 25, §8.2.5 p. 33, §8.2.35 p. 63, §8.2.50 p. 77, AC pp. 84–85, §10.6–10.7 pp. 94–96; TI `SCES219W` / `SCES217AA` §5.6–5.7 p. 6 / `SCES794G` §6.6–6.7 p. 7; RK3588 TRM Part 1 v1.1 pp. 202–203 (`0x0C08`/`0x0C0C`/`0x0C10`); ST `DS13737 Rev 10` Table 26 pp. 107, 110, 126 |
| `check_4_stm32u575rit6_ds13737_lqfp64` | **CLOSED** | **All `64/64` pins** of `U3` `STM32U575RIT6` LQFP-64 non-SMPS reconciled directly against `ST DS13737 Rev 10` Table 26 (pp. 104–127) and Fig. 24 (p. 151): `23` Rev A.2 + `24` Rev B `u3_delta` (`47` wired; `PD2` pin `54` restored to `spare_gpio`) + `11` system/power/GND **including `VCAP` pin `30`** (`4.7 µF`, `ESR < 20 mΩ @ 3 MHz`, `>= 10 V`) + `6` verified spare GPIOs = **`64/64`**, **`0` pin conflicts**, **`0` EXTI collisions** (`9` unique IRQ EXTI lines: `0, 3, 4, 5, 6, 7, 8, 9, 11`; `PA8` polled). | ST `DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 pp. 104–127, Fig. 12 p. 93, Fig. 24 p. 151 |
| `check_5_rk3588s_1253_ball_and_fu009_bsdl` | **CLOSED INVENTORY / PARTIAL `FU-009` (`M2`-GATED)** | `ball_inventory`: **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts); `preliminary_26_reconciliation`: **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`AM2`/`H1`/`B7`/`A33` OPEN pending `M2` LPDDR4X channel truth); `supply_rail_mapping`: **`PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2`** (`H34` = `RK806S-5 PLDO2` `1.80 V` Slot 5 @ `1.92 ms`; `J36` = dedicated **`U51` `TI TPS7A5201RPSR`** `0.853 V` LDO off `1V8_AON` Slot 3, `CNR/SS = DNP` `<= 0.65 ms` [`>= 1.27 ms` lead before `H34` & `>= 1.35 ms` before `VDD_3V3_IO`], Kelvin remote sense after `120 Ω` ferrite → `0.8430–0.8599 V` at ball, **`D6 = SCHOTTKY_CLAMP_TBD_M2_QUAL`** [`OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE`]); `stackup_8l_feasibility`: **`PRELIMINARY_PENDING_M2_ROUTING`**. | `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (`sha256: 349512664de053b2...`); `RK806S Rev 1.5 Table 4-3 p. 31 & BUCK8_SET_SST p. 108`; TI `SBVS295A` |

---

## 2. Structural Closure of `check_3` (`W25Q256JWEIM`, Runtime `U43` Reclaim, Pure-Hardware `FSPI_CS0N` `CLR_N` Trap & Trusted EC Maintenance Window)

### 2.1 Active Rev B `U24 = W25Q256JWEIM` (Primary Winbond `W25Q256JW SPI Rev J` Verification)
- **Active Rev B Switch:** Active Rev B `memory.boot_nor.U24` in `electrical-intent-revb.json` is **`W25Q256JWEIM`** (`O0` openness, `PENDING_M2_TRUTH_PIN`; frozen Rev A.2 `w25q256jweiq.component-truth.json` untouched).
- **Verified Primary Citations (`Winbond W25Q256JW SPI Rev J`, Publication Release Date March 10, 2021):**
  1. **Ordering & JEDEC ID (§7.1.4 p. 18, §8.1.1 p. 25, §10.6 p. 94, §10.7 p. 96):** `W25Q256JWEIM` (`E` = 8-pad WSON `8×6 mm`, `I` = `-40..+85 °C`, `M` = **`QE = 0` programmable factory default**, top marking `25Q256JWEM`, `/WP` & `/HOLD` active in Standard/Dual SPI; JEDEC `9Fh` ID = **`EFh 80h 19h`** vs `EFh 60h 19h` on `-IQ`).
  2. **Status Register Protection (§7.1.1 p. 17 & §8.2.5 p. 33):** All three Status and Configuration Registers — **SR-1 (`01h`: `SRP, TB, BP[3:0]`), SR-2 (`31h`: `CMP, LB[3:1], QE, SRL`), AND SR-3 (`11h`: `DRV1, DRV0, WPS, ADP`)** — are governed by the hardware protection table. With **`SRL=0, SRP=1, /WP=0`**, ALL Status Register writes (`01h`, `31h`, `11h`, including volatile `50h` writes attempting to flip `WPS` or `ADP`) are **Hardware Protected** and ignored while `U3.PC2 = LOW`.
  3. **Memory Protection Row (§7.1.11 p. 22, `WPS = 0, CMP = 1`):** Exact row **`TB=0, BP3=0, BP2=1, BP1=0, BP0=0`** (`BP[3:0] = 0100b`) protects **Blocks `0 thru 503` = `00000000h–01F7FFFFh` (`32,256 KB`, Lower `63/64`)**, leaving **only `0x01F80000..0x01FFFFFF`** (`512 KiB`, Blocks `504..511`, `tropic01_nv_reserved`) unprotected.
  4. **Flash Recovery AC Timings (§8.2.35 p. 63, §8.2.50 p. 77, AC Table pp. 84–85):** `ABh` Release Power-Down `tRES1 <= 30 µs`; `D8h` 64 KB Block Erase `tBE2 = 200 ms typ / 2,000 ms max` (EC polls `RDSR1.BUSY` up to **`2,500 ms`**); `66h`/`99h` Software Reset `tRST <= 30 µs` (exits volatile `B7h` 4-byte `ADS=1` back to `ADP=0` 3-byte mode); `tWHSL >= 20 ns` before `/CS` falls; **`tSHWL >= 100 ns` from `/CS` rising to `/WP` (`PC2`) falling**; `tW <= 30 ms`; **`tPP max = 5 ms` (Rev J p. 85)**.

### 2.2 Three `U43` Ownership Windows (`PB3=0` vs. `PB3=1` Split), Exact 4-Stage `34.5 ns` Hardware Trap (`U55`/`U56`/`U53`/`U18`) & BL31 Bits
- **Three Explicitly Covered `U43` Ownership Windows (`D14` — Explicit `PB3=0` vs. `PB3=1` Split):** `U55.Y = PB3 OR AU34` remains unchanged so legitimate AP FSPI transfers succeed while `PB3=1`.
  1. **Window 1 — Early verified boot (`< 3 s`, `PB3=1`, `PC2=0`, `au34_trap_armed = false`):** `AU34` hardware trap is explicitly **unarmed** (`U55.Y = 1`). Only immutable `boot_idb` + EC-verified TPL/SPL/U-Boot/kernel/initramfs execute; `PC2=LOW` keeps SR-1/2/3 and `0x00000000..0x01F7FFFF` hardware read-only; `PMIC_RESETB` clears `U53` even while `PB3=1`, and the `60 s × 3` EC watchdog bounds failures. Before `switch_root`, the **Linux FSPI controller is disabled/unbound** so suspend/resume never probes `AU34` and causes a self-reset.
  2. **Window 2 — EC-attested `recovery` Updater Mode (`<= 240 s`, `PB3=1`, `PC2=1`, `au34_trap_armed = false`):** `AU34` hardware trap is explicitly **unarmed** (`U55.Y = 1`). Entered strictly after `0x0A REQUEST_UPDATER_MODE` pulls **`PB0=0` BEFORE the AP resets**, refuses any latched `AU34` trap fault, and runs common **`boot_entry_recover_and_relock()`** BEFORE verifying `boot_idb` + immutable `recovery` against `MC1` (`recovery_floor`). **Plain disclosure:** during Window 2, an AP-internal CRU reset (`FST`/`SND`/`WDT`/CRU-`TSHUT`) during an active NOR erase does **NOT** assert `AP_NPOR` or a `PC4` edge until `0x0B` or the `240 s` EC watchdog expires. Mitigated by the **mandatory 5-part updater safe reset policy**: (1) recovery stages and verifies the entire update bundle in RAM and unmounts eMMC before the first NOR erase; (2) orderly resets route through `0x0B` so the EC drops `PB0=0` first; (3) kernel `panic=-1` (halt instead of rebooting); (4) AP watchdog reset disabled in updater mode (EC's `240 s` WDT covers hangs); (5) `TSADC TSHUT` routed strictly to the PMIC path (`hw-tshut-mode = <1>`) so `PMIC_RESETB` clears `U53` even while `PB3=1`. Tracked by explicit **`M2`** (`SARADC_IN0_BOOT` no-fallback strap evaluation), **`M4`/`M5`** (updater reset policy enforcement), and **`M6`** (mid-erase `FST`/`SND`/`WDT`/`TSHUT` bench tests) gates; EC re-verifies all of `U24` and runs boot-entry relock at grant end.
  3. **Window 3 — Runtime userspace (`PB3=0`, `PC2=0`, `au34_trap_armed = true`):** EC-verified `initramfs` sends **`0x09 RELEASE_NOR_TO_EC`** over `AP_EC_I2C` (`0x38`) after unbinding Linux FSPI; `U3` reclaims `U43` to `A`-side (`PB4=1 → PB3=0 → PB4=0`). Untrusted Linux userspace NEVER has physical SPI access to `U24`, and the pure-hardware `AU34` trap is **armed** even in `STOP2`.
- **Exact 4-Stage `FSPI_CS0N` `CLR_N` Trap Timing (`1.8 V, CL = 15 pF, -40..+85 °C`, before PCB routing & AP acceptance):**
  - **`U55` (`TI SN74LVC1G32DBVR`, `TI SCES219W`, `1V8_AON`, `Ioff`, `t_pd <= 7.2 ns @ 15 pF 85 °C` / `8.0 ns @ 30 pF 85 °C` / `9.0 ns @ 30 pF 125 °C`):** `A = NOR_MUX_SEL` (`U3.PB3`), `B = U1_FSPI_CS0N_M2` (`U1.AU34` `GPIO3_C4_u` in `1.8 V` `1V8_AON`-fed `VCCIO` [exact domain verified in `M2`] + ext `10 kΩ` PU to `1V8_AON`) → `Y = FSPI_TRAP_CLR_N`.
  - **`U56` (`TI SN74LVC1G08DBVR`, `TI SCES217AA §5.6–5.7 p. 6`, `1V8_AON`, `Ioff`, `t_pd <= 7.2 ns @ 15 pF 85 °C` / `8.0 ns @ 30 pF 85 °C` / `10.0 ns @ 30 pF 125 °C`):** `A = PMIC_RESETB` (`U5.40`), `B = FSPI_TRAP_CLR_N` (`U55.Y`) → `Y = AP_RST_LATCH_CLR_N` → **`U53.CLR_N` (pin `6`)**.
  - **`U53` (`TI SN74LVC1G74DCUR`, `TI SCES794G §6.6–6.7 p. 7`, `1V8_AON`, `Ioff`, `t_w >= 6.2 ns`, `t_pd <= 12.9 ns @ 1.8 V -40..+85 °C` [note: `SCES794G` specifies `1.8 V` ONLY over `-40..+85 °C`; `125 °C` columns cover `3.3 V`/`5 V` only]):** `PRE_N=D=1V8_AON`, `CLK = U3.PB9` (pin `62`, ext `10 kΩ` PD), `Q → U18.1`.
  - **`U18` (`TI SN74LVC1G08DBVR`, `TI SCES217AA §5.6 p. 6`, `1V8_AON`, `t_pd <= 7.2 ns @ 15 pF 85 °C`):** `AP_NPOR = U53.Q AND U3.PB0`.
  - **Exact 4-stage sums (`1.8 V, 15 pF, -40..+85 °C`):** **`U55 (7.2) + U56 (7.2) + U53 (12.9) = 27.3 ns` to `U53.Q`**; **`+ U18 (7.2) = 34.5 ns` to `AP_NPOR`** (`36.9 ns` @ `CL = 30 pF`; `PMIC_RESETB` via `U56 + U53 + U18 = 27.3 ns`). Well inside a 32-clock SPI command+address phase while `U43` physically isolates `U24` data, with `0 µs` ISR latency even in deepest `STOP2`!
  - **`mem` suspend/resume:** `1V8_AON` stays UP, `AU34` stays HIGH (`10 kΩ` PU), Linux FSPI controller is disabled/unbound before `switch_root`, and DDR self-refresh resume does not invoke BootROM → zero false trips (`M5` suspend/resume gate).
- **BL31 (EL3) Defense-in-Depth & Honest Disclosures:** EC-verified TF-A BL31 programs **`CRU_GLB_RST_CON` (`0x0C10`)** per **RK3588 TRM Part 1 v1.1 pp. 202–203**: **`WDT` select = bit `11`, enable = bit `6`; `TSADC` select = bit `0`, enable = bit `1`** (matching stock TF-A `0xffdf`). **Unsupported SGRF per-register lock claim for `0x0C0C`/`0x0C10` is dropped** — `CRU_GLB_SRST_SND` (`0x0C0C`) is treated as root-reachable and caught unconditionally in hardware by the `AU34` trap (`34.5 ns`). Exact `SARADC_IN0_BOOT` (`AW15`) resistor strap values & BootROM FSPI-first boot-order table close in **`M2`**, backed by an **`M6` bench scope check** on `AU34` after direct `SND` with altered IOC settings.

### 2.3 Complete `6`-Vector × `4`-Flash-State Reset Matrix (`D14` — Explicit `PB3=0` vs. `PB3=1` Split)

> [!IMPORTANT]
> **`PB3=0` vs. `PB3=1` Scope Separation:** Pure-hardware `AU34` trapping (`U55→U56→U53→U18 <= 34.5 ns`) applies **strictly to Window 3 (`PB3=0`, `au34_trap_armed = true`)**. In Windows 1 & 2 (`PB3=1`, `au34_trap_armed = false`), `U55.Y = 1` so legitimate FSPI transfers succeed; `PMIC_RESETB` (including `TSADC TSHUT` `hw-tshut-mode = <1>`) still clears `U53` unconditionally in `<= 27.3 ns` in all windows, while AP-internal CRU resets during Window 2 are governed by the 5-part updater safe reset policy + `240 s` EC WDT + `M2`/`M4`–`M5`/`M6` gates.

| Reset Vector | Window 3 (`PB3=0`, `AU34` Trap ARMED) vs. Windows 1–2 (`PB3=1`, `AU34` Trap UNARMED) | `normal` Flash | `B9h` Deep Power-Down | `D8h` Erase-Busy (`0x01F80000` / Window 2 Erase) | `B7h` Volatile 4B Mode | Primary Citation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`PMIC_RESETB`** (`U5.40`) | **All windows (`PB3=0` & `PB3=1`):** `U56→U53→U18` latches `AP_NPOR=0` (`<= 27.3 ns`); `PC4` `EXTI4` wakes `U3` | Holds `AP_NPOR=0`; `U3` runs boot-entry relock + verifies `U24` vs `U2`, clocks `PB9`, releases `PB0=1` | Blocked post-`0x09`; pre-reclaim: `ABh` + `tRES1` (`30 µs`) → zero fallback | Blocked post-`0x09`; Window 2/pre-reclaim: `U53` latches `AP_NPOR=0`, `U3` polls `RDSR1.BUSY` (`<= 2.5 s`) + `66h`/`99h` | Blocked post-`0x09`; pre-reclaim: `66h`/`99h` (`30 µs`) restores 3B mode | `RK806S §4.1.4 p. 28`; `SCES217AA`/`SCES794G`; Winbond Rev J |
| **`EC_PB0` Reset Hold** | **All windows:** `U3.PB0` (ext `10 kΩ` PD) gates `U18.2=0` | Deterministic `AP_NPOR=0` hold for POR, rollback, `0x0A` pre-reset entry, `0x0B` finish, `ec_nor_write_env_meta()`, & boot-entry relock | `ABh` + `tRES1` (`30 µs`) on `U43` `A`-side | `RDSR1.BUSY` poll `<= 2.5 s` before `66h`/`99h` | `66h`/`99h` (`30 µs`) restores 3B mode | `DS13737 p. 110`; `SCES217AA`; Winbond Rev J |
| **PSCI `CRU_GLB_SRST_FST`** (`0x0C08=0xFDB9`) | **W3 (`PB3=0`):** `AU34` trap ARMED (`<= 34.5 ns`, `STOP2`-safe). **W1–W2 (`PB3=1`):** trap UNARMED; W1 `/WP=0` read-only + `60 s` WDT; W2 5-part policy (orderly via `0x0B`, `panic=-1`) + `240 s` EC WDT | **W3:** `AP_NPOR=0` `<= 34.5 ns` → `PC4` wakes `U3`. **W2 (`PB3=1`):** orderly resets route via `0x0B` (`PB0=0` first); unexpected FST bounded by `240 s` EC WDT | **W3:** Zero Linux SPI access + `<= 34.5 ns` trap → `ABh` + `tRES1` | **W3:** `<= 34.5 ns` trap → `BUSY` poll + `66h`/`99h`. **W2 (`PB3=1`):** untrapped until `0x0B`/`240 s` WDT → 5-part policy (RAM-stage & unmount eMMC before erase) + `M2`/`M6` gate | **W3:** `<= 34.5 ns` trap → `66h`/`99h` clears `ADS=1` | `RK3588 TRM v1.1 pp. 202–203 (0x0C08)`; `SCES219W`/`SCES217AA`/`SCES794G`; Winbond Rev J |
| **`CRU_GLB_SRST_SND` Direct** (`0x0C0C=0xECA8`) | **W3 (`PB3=0`):** root-reachable (SGRF dropped), `AU34` trap ARMED (`<= 34.5 ns`, zero GPIO-retention bypass!). **W1–W2 (`PB3=1`):** trap UNARMED; EC-verified code only + W2 5-part policy + `240 s` EC WDT | **W3:** `AP_NPOR=0` `<= 34.5 ns` even with GPIO retention & `STOP2` → `PC4` wakes `U3`. **W2 (`PB3=1`):** untrapped until `0x0B`/`240 s` EC WDT + full `U24` re-verify | **W3:** Zero Linux SPI access + `<= 34.5 ns` trap → `ABh` + `tRES1` | **W3:** `<= 34.5 ns` trap → `BUSY` poll + `66h`/`99h`. **W2 (`PB3=1`):** untrapped until `0x0B`/`240 s` WDT → EC-verified immutable recovery + 5-part policy + `M2`/`M6` gate | **W3:** `<= 34.5 ns` trap → `66h`/`99h` restores 3B mode | `RK3588 TRM v1.1 pp. 202–203 (0x0C0C, 0x0C10)`; `SCES219W`/`SCES217AA`/`SCES794G`; Winbond Rev J |
| **AP Internal WDT** (`soc_wdt_rstn`, default `SND` & BL31 `FST`) | **W3 (`PB3=0`):** `AU34` trap ARMED (`<= 34.5 ns`); BL31 `0x0C10` bits `11/6` → `FST`. **W1–W2 (`PB3=1`):** trap UNARMED; **W2 DISABLES AP WDT reset** (EC `240 s` WDT covers hangs!) | **W3:** `AP_NPOR=0` `<= 34.5 ns` → re-verify. **W2 (`PB3=1`):** AP WDT disabled (5-part policy #4); EC `240 s` WDT drops `PB0=0` & relocks | **W3:** Zero Linux SPI access + `<= 34.5 ns` trap → `ABh` + `tRES1` | **W3:** `<= 34.5 ns` trap → `BUSY` poll + `66h`/`99h`. **W2 (`PB3=1`):** AP WDT disabled; EC `240 s` WDT recovers (`M4`/`M5`/`M6` gate) | **W3:** `<= 34.5 ns` trap → `66h`/`99h` restores 3B mode | `RK3588 TRM v1.1 pp. 202–203 (0x0C10 bits 11,6)` & Ch. 16 WDT; `SCES219W`/`SCES217AA`/`SCES794G` |
| **TSADC `TSHUT`** (`soc_tsadc_rstn` & PMIC `hw-tshut-mode=<1>`) | **W3 (`PB3=0`):** CRU `<= 34.5 ns` (`AU34` trap) & PMIC `<= 27.3 ns` (`U56→U53→U18`); BL31 `0x0C10` bits `0/1` → `FST`. **W2 (`PB3=1`):** routed **strictly to PMIC (`hw-tshut-mode = <1>`)**, clearing `U53` in `<= 27.3 ns` even while `PB3=1`! | **W3:** CRU & PMIC both latch `AP_NPOR=0`. **W2 (`PB3=1`):** `hw-tshut-mode = <1>` asserts `PMIC_RESETB` → `U53` latches `AP_NPOR=0` in `<= 27.3 ns`! | **W3:** `<= 34.5 ns` trap → `ABh` + `tRES1`. **W2:** PMIC `U53` latch → `ABh` + `tRES1` | **W3:** `<= 34.5 ns` trap → `BUSY` poll. **W2 (`PB3=1`):** `hw-tshut-mode = <1>` clears `U53` mid-erase (`<= 27.3 ns`) → `PC4` wakes `U3` → boot-entry relock + `BUSY` poll (`M6` bench test) | **W3 & W2:** `U53` latch → `66h`/`99h` restores 3B mode | `RK3588 TRM v1.1 pp. 202–203 (0x0C10 bits 0,1)` & Ch. 21 TSADC; `SCES219W`/`SCES217AA`/`SCES794G` |

### 2.4 Boot-Entry Relock, `0x0A` Common SR Recovery Gate, `ec_nor_write_env_meta()` & `240 s` Updater Mode (`Codex R5-1` + `Opus R5-1` Closure)
- **Boot-Entry Recovery & Relock (every boot-gate entry AND `0x0A` updater entry, `AP_NPOR=0`, `PB3=0`):** Run `ABh` + `RDSR1.BUSY` poll (`<= 2.5 s`) + `66h`/`99h` → read SR-1/2/3 (`QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b`); if mismatched/unlocked (e.g., power loss mid-update or `WPS`/`ADP` drift), raise `PC2=HIGH` (`tWHSL >= 20 ns`), restore canonical locks, wait **`tW <= 30 ms` AND `tSHWL >= 100 ns` after `/CS` rising BEFORE lowering `PC2=LOW`**, then read back SR-1/2/3. Halt / refuse (`sr_relock_readback_failed` / `REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED`) **only** if the relock readback itself fails. Final SR-1/2/3 verification is **centralized across ALL release paths including `allow_recovery=True`**.
- **Trusted EC Maintenance Window (`ec_nor_write_env_meta()`):** Legal **ONLY** while `U3` owns `U43` `A`-side (`PB3=0`, AP physically disconnected — either `AP_NPOR=LOW` during boot/attempt-increment/fallback OR runtime after `0x09 RELEASE_NOR_TO_EC`):
  1. Verify `PB3=0, PB4=0` (`U43` `A`-side owned by `U3`, AP disconnected).
  2. Drive `PC2=HIGH` → wait `tWHSL >= 20 ns` before `/CS` falls → clear `BP`/`CMP` in SR-1/SR-2.
  3. Erase, program, and verify ONLY the single alternating `env_meta_a`/`env_meta_b` sector.
  4. Restore `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b` (`0x00000000..0x01F7FFFF`) → wait **`tW <= 30 ms` (`RDSR1.BUSY=0`) AND `tSHWL >= 100 ns` after `/CS` rising BEFORE driving `PC2=LOW`**.
  5. **Mandatory centralized SR-1/SR-2/SR-3 readback verification** before ever handing `U43` to `B`-side or releasing `AP_NPOR=1` — **fail closed holding `AP_NPOR=0` on any mismatch!**
- **EC-Attested `recovery` Updater Mode (`0x0A` / `0x0B`, `240 s` WDT, `MC1` Recovery Floor & Mandatory 5-Part Safe Reset Policy):**
  1. **Stage & Pre-Reset `PB0=0` (Normal OS, Window 3 `PB3=0`, Linux FSPI unbound, `PC2=LOW`):** `openphone-ota` stages the signed bundle on eMMC and sends `0x0A REQUEST_UPDATER_MODE` over `AP_EC_I2C` (`0x38`). Upon accepting `0x0A` (when no prior `FSPI_CS0N` trap fault is latched), **`U3` pulls `PB0=0` (`AP_NPOR=LOW`) BEFORE the AP resets** so rebooting never self-trips `AU34`.
  2. **Strict 5-Step `0x0A` EC Entry Gate (`U3`, `Codex R5-1`):**
     - Require `PB0=0` hold (`AP_NPOR=0`), `u43_owner="ec_a"` (`PB3=0`), and `PC2=LOW`.
     - Refuse any latched `U55`/`U56`/`U53` `AU34` hardware trap fault (`REFUSED_FSPI_CS0N_TRAP_FAULT`).
     - Execute common **`boot_entry_recover_and_relock()`** (`ABh` + `RDSR1.BUSY` + `66h`/`99h` + SR-1/2/3 check/self-heal + `tW <= 30 ms` + `tSHWL >= 100 ns` before `PC2=LOW` + mandatory SR-1/2/3 readback). Fail closed on persistent mismatch with **`REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED`** keeping `AP_NPOR=0`, `u43_owner="ec_a"`, `PC2=LOW`, `granted=False`, and zero AP handoff.
     - Only after clean/repaired canonical lock readback, verify **`boot_idb` + immutable `recovery`** FIT in `U24` against `TROPIC01` + **`MC1` (`recovery_floor`, separate from `MC0` `normal_floor`)**.
     - Only then raise `PC2=HIGH`, clear `BP`/`CMP` solely for this single verified `recovery` boot (**`240 s` EC updater WDT** `> 196.80 s` worst-case at Winbond Rev J p. 85 `tPP max = 5 ms`), and hand `U43` to `ap_b` (Window 2: `PB3=1`, `au34_trap_armed = false`).
  3. **Attested Write & Mandatory 5-Part Updater Safe Reset Policy (`recovery`, `Opus R5-1`):** Because `U55.Y = PB3 OR AU34 = 1` during Window 2 (`PB3=1`), an AP-internal CRU reset during an active erase does NOT assert `AP_NPOR`/`PC4` until `0x0B` or the `240 s` EC WDT. Updater mode therefore enforces: (1) recovery stages and verifies the entire update bundle in RAM and **unmounts eMMC before the first NOR erase**; (2) orderly resets route via **`0x0B FINISH_UPDATER_REBOOT`** so the EC drops `PB0=0` first; (3) kernel **`panic=-1`** (halt instead of rebooting); (4) **AP watchdog reset disabled** (EC `240 s` WDT covers hangs); (5) **`TSADC TSHUT` routed strictly to PMIC path (`hw-tshut-mode = <1>`)** so `PMIC_RESETB` clears `U53` even while `PB3=1`. Updates **ONLY** inactive `boot_nor` + paired alternating `env_meta` (`boot_idb`/`recovery` immutable to v1 OTA). Tracked by **`M2`** (`SARADC_IN0_BOOT` no-fallback strap evaluation), **`M4`/`M5`** (policy enforcement), and **`M6`** (mid-erase `FST`/`SND`/`WDT`/`TSHUT` bench tests).
  4. **EC Relock & Mandatory Readback (`U3`):** Drops `PB0=0`, reclaims `U43` `A`-side, runs `ABh` + `BUSY` poll + `66h`/`99h`, restores `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b`, waits `tW <= 30 ms` and `tSHWL >= 100 ns` after `/CS` rising **before** driving `PC2=LOW`, performs **mandatory SR-1/2/3 readback verification** (fail closed on mismatch), re-verifies vs `TROPIC01`, and boots the new slot (`60 s × 3` rollback watchdog). Any abrupt reset/power loss mid-grant self-heals on next boot via boot-entry relock.

---

## 3. Complete `64/64` `U3` (`STM32U575RIT6`, LQFP-64 Non-SMPS) `DS13737 Rev 10` Audit

Verified directly against `ST DS13737 Rev 10` (`sha256: f3de0b5e62ad45ed...`) Table 26 (pp. 104–127), Fig. 12 (p. 93), and Fig. 24 (p. 151): **`23` Rev A.2 wired + `24` Rev B `u3_delta` (`47` wired; `PD2` pin `54` restored to `spare_gpio` after D12 hardware `FSPI_CS0N` trap replaced `AP_ALIVE_EC`) + `11` system/power/GND (incl. `VCAP` pin `30`) + `6` verified spare GPIOs = `64/64`**, **`0` pin conflicts**, **`0` EXTI collisions** (`9` unique IRQ EXTI lines: `0, 3, 4, 5, 6, 7, 8, 9, 11`; `PA8` polled).

- **`VCAP` Pin `30` Requirement (`DS13737 Rev 10 Fig. 24 p. 151`):** `COUT = 4.7 µF ± 20%` (or `2× 2.2 µF`), `ESR < 20 mΩ @ 3 MHz`, rated voltage `>= 10 V`, placed directly at pin `30` to `GND`.
- **Mandatory `M4` EXTI & UCPD Guards:**
  1. Never configure `PB4` (pin `56`, `NOR_MUX_EN_N`) as `EXTI4` (`PC4` owns `EXTI4`), `PC2` (pin `10`, `U24_WP_N`) as `EXTI2`, or `PB9` (pin `62`, `EC_AP_RST_LATCH_CLK`) as `EXTI9` (`PC9` owns `EXTI9`).
  2. Set `PWR_UCPDR.UCPD_DBDIS = 1` in early EC init so UCPD dead-battery `5.1 kΩ` `Rd` pull-downs on `PA15` (pin `50`) and `PB15` (pin `36`) are disabled after boot (`DS13737 Rev 10 p. 130 fn. 4`; during EC reset, `Rd` + `100 kΩ` PD beneficially reinforce `PB15=0` → `U52.A=0` → pin `6 = 0 V`).
  3. Hardware `U54` (`>= 180 ms`, `MR_N ← U49.Y`) + Schmitt `U50` (`SN74LVC1G98DBVR`) eliminates both `1→0` (`<= 28.8 ns @ 85 °C`) and `0→1` (`>= 180 ms`) `PC5` glitches in hardware; on unexpected `PA11` (`EXTI11`) fall, EC holds `W_DISABLE1#=LOW` & `PB15=0` and executes one qualified retry only once idle `INA232 VSYS_SENSE >= 3.55 V`.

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
| **`25`** | **`PC5`** | `I/O` | **`FT_at`** | `110` | **`rev_b_delta`** | **`BB_RI_WAKE_WKUP5` (`EXTI5`/`WKUP5` active-LOW ← `U46` OR gate w/ Schmitt `U50` `1G98` NAND)** |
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
| **`36`** | **`PB15`** | `I/O` | **`FT_c`** | `115` | **`rev_b_delta`** | **`BB_FULL_CARD_PWR_OFF_N` (`100 kΩ` PD → Schmitt `U52.A` `1G97` AND `U54` `>= 180 ms` `Tpr` [`MR_N←U49.Y`] → M.2 pin `6`; `UCPD_DBDIS=1`)** |
| `37` | `PC6` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_CELL` (`EXTI6`) |
| `38` | `PC7` | `I/O` | `FT_a` | `118` | `rev_a_wired` | `KILL_SW_WIFI` (`EXTI7`) |
| `39` | `PC8` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `EC_KILL_SW_MIC_N` (`EXTI8`) |
| `40` | `PC9` | `I/O` | `FT_a` | `119` | `rev_a_wired` | `KILL_SW_CAM` (`EXTI9`) |
| `41` | `PA8` | `I/O` | `FT_hv` | `119` | `rev_a_wired` | `KILL_SW_GNSS` (polled `<= 250 ms`) |
| `42` | `PA9` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_TX` (`AF7_USART1`) |
| `43` | `PA10` | `I/O` | `FT_u` | `119` | `rev_b_delta` | `USART1_RX` (`AF7_USART1`) |
| **`44`** | **`PA11`** | `I/O` | **`FT_u`** | `120` | **`rev_b_delta`** | **`BB_PWR_GOOD_SW` (`EXTI11` ← Schmitt `U49` `1G97` `SW1 AND U9.PG`; on fall holds `W_DISABLE1#=LOW`/`PB15=0`, one retry once idle `VSYS >= 3.55 V`)** |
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

- **`U9.PG` Bias (`SLVSH28A §6.1 p. 5`):** Always-on `1V8_AON` pull-up REMOVED from `U9.PG` (pin `3`)! Biased strictly from **`U9.VCC` (pin `18`)** via **`R_PG_PU = 47 kΩ` to `U9.VCC` + `R_PG_PD = 100 kΩ` to `GND`**: `V_PG = 0.680 × U9.VCC` (`0.00 V` steady-state off [residual `20 µF × 147 kΩ` decays over `τ ≈ 2.94 s`, so `PG <= 10 mV` during collapse is not guaranteed instantaneously — `SW1` gating in Schmitt `U49` + `U54.MR_N` keeps decay harmless; M2/Phase 5 bench item], `2.04–3.71 V` when `U9` ON & `PG` Hi-Z, `<= 0.01 V` when `PG` asserts low; strictly `<= U9.VCC < U9.VCC + 0.3 V`, satisfies Schmitt `SN74LVC1G97` `SCES416O` `VT+ <= 1.16 V @ 1.65 V / <= 1.56 V @ 2.3 V`, `VT- >= 0.35 V`, `VI_max = 5.5 V`, `0 µA` `1V8_AON` leakage).
- **Schmitt `U49` (`SN74LVC1G97DBVR`, `TI SCES416O`, `B` pin 1 = `GND`, `A` pin 3 = `SW1`, `C` pin 6 = `U9.PG`, `Y` pin 4 = `A AND C`) → `U48` (`TPS22918DBVR`, `TI SLVSD76C`, `45/60 Ω` QOD) → `U54` (`TPS3808G15DBVR`, `TI SBVS050N`, `MR_N` pin 3 ← `U49.Y`, `t_d = 180–420 ms`):** `U49.Y` (`BB_PWR_GOOD_SW`) gates `U48.ON`, `U3.PA11`, and **`U54.MR_N` pin `3` directly** (`t_w(MR) = 1 ns` typ capturing `>= 1 µs` glitches, `MR → RESET = 150 ns` typ, discharging `CT` for a fresh `180/300/420 ms` hold on every qualifying fault regardless of `U48` capacitor discharge time!). Off-state `SW1=OFF` `1V8_AON` quiescent accounting (`ADR 0008 #7 <= 50 µA`): `U54` `I_MR = 1.80 V / 90 kΩ = 20.0 µA` typ (`1.854 V / 70 kΩ = 26.5 µA` max) + `I_DD = 2.4 µA` typ (`5.0 µA` max) = `22.4 µA` typ (`31.5 µA` max); Rev B `SW1=OFF` delta `~24.2 µA` typ (`~29.2 µA` typ total `SW1–SW5 <= 50 µA`); worst-case `-40..+125 °C` datasheet-max stack (`71.5 µA > 50 µA`) disclosed honestly for Phase 5 bench check.
- **Control Terminations (`{6, 8, 23, 67}`):**
  - **Pin `6` (`FULL_CARD_POWER_OFF#`, int `100 kΩ` PD, `VIHmin = 1.19 V`, LOW=OFF):** Driven push-pull `1.8 V` by Schmitt **`U52` (`SN74LVC1G97DBVR`, `TI SCES416O`, DBV-6 `B` pin 1 = `GND`, powered from `VDD_BB_1V8_SW`, `Ioff`: `A` pin 3 = `U3.PB15` [`100 kΩ` PD + UCPD `Rd`], `C` pin 6 = `BB_TPR_ELAPSED_H` [`U54.RESET_N`, slow `100 kΩ` PU cleanly conditioned by Schmitt input] → `Y` pin 4 = `M.2 pin 6`)**, guaranteeing `0 V` for `>= 180 ms` (`+80 ms` above `RM520N-GL` `100 ms` `Tpr`) on every `SW1` toggle, `U9.PG` drop, or short PG glitch even if `U3` is completely frozen with `PB15=HIGH`!
  - **Pin `8` (`W_DISABLE1#`, active-LOW Airplane):** `10 kΩ` PU to `VDD_BB_1V8_SW` + open-drain NFET from `U3.PB10` (pin `29`, `FT_fhv`; `0 µA` on `SW1=OFF` or `U9` fault).
  - **Pin `23` (`WAKE_ON_WAN#`, OD active-LOW `1 s` pulse):** `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46.A` (`SN74LVC1G32DBVR` OR gate, `B` = Schmitt **`U50` `SN74LVC1G98DBVR`** [`TI SCES417M`, DBV-6 `B` pin 1 = `GND`, `A` pin 3 = `U49.Y`, `C` pin 6 = `U54.RESET_N` → `Y = NOT(A AND C)`] → zero `1→0` [`U49 + U50 <= 28.8 ns @ 85 °C` / `32.8 ns @ 125 °C`] and zero `0→1` [`>= 180 ms`] glitches in hardware).
  - **Pin `67` (`RESET#`, int `1.8 V` PU, active-LOW):** Open-drain NFET from `U3.PA1` (pin `15`, `FT_hat`; `200–400 ms` pulse per `RM520N` Table 12; `0 µA` on `SW1=OFF` or `U9` fault).

| Pins | Signal / Group | `RM520N-GL` (`V1.0` Released) | `RM255C-GL` (`V1.0.0` Prelim) | Rev B Carrier Disposition |
| :--- | :--- | :--- | :--- | :--- |
| `1, 21` | `CONFIG_3, CONFIG_0` | NC internally | NC internally | `NM-0R` / NC |
| `69` | `CONFIG_1` | **GND internally** | **GND internally** | `M2_CONFIG_1_0R` / NC |
| `75` | `CONFIG_2` | NC internally | **GND internally (Table 26)** | `M2_CONFIG_2_DNP` (`NM-0R` / NC — safe for both) |
| `2, 4, 70, 72, 74` | `VCC` | `3.135–4.40 V` (`3 A` cont) | `3.135–4.40 V` (`3 A` cont / `4 A` peak) | **`VCC_BB_3V7`** (`U9` `TPS552892RYQR` regulated `3.79 V`) |
| `3, 5, 11, 27, 33, 39, 45, 51, 57, 71, 73` | `GND` (11 pins) | Ground | Ground | `GND` |
| `12–19` | Mechanical Notch (8 pos) | Key-B Notch | Key-B Notch | No contacts |
| **`6`** | **`FULL_CARD_POWER_OFF#`** | DI, int `100 kΩ` PD (`Tpr >= 100 ms`) | DI, int `100 kΩ` PD (`Tpr` TBD — gated) | **`U3.PB15` (`100 kΩ` PD) → `U52.A` (`1G97` on `VDD_BB_1V8_SW`, `B=GND`) AND `U54.RESET_N` (`TPS3808G15` `>= 180 ms` HW `Tpr`, `MR_N←U49.Y`)** |
| `7, 9` | `USB_DP, USB_DM` | USB 2.0 `D+`/`D-` | USB 2.0 `D+`/`D-` | `U10` (`TS3USB221ARSER`) ↔ `U1.AW6`/`AV6` |
| `8` | `W_DISABLE1#` | DI, int `100 kΩ` PU `1.8 V` | DI `1.8 V` RF disable | `10 kΩ` PU to `VDD_BB_1V8_SW` + OD NFET (`U3.PB10`) |
| `10` | `LED_WWAN#` | OD `VCC` | OD `VCC` | TP / optional LED to `VCC_BB_3V7` only |
| `20, 22, 28` | `PCM_CLK/DIN/SYNC` | `RESERVED` (NC) | Optional `PCM_*` (`1.8 V`) | `0 Ω` **DNP** straps `R_PCM_CLK/DIN/SYNC` |
| `23` | `WAKE_ON_WAN#` | OD active-LOW `1 s` | OD active-LOW `1 s` | `10 kΩ` PU to `VDD_BB_1V8_SW` → `U46` (`1G32` w/ Schmitt `U50` `1G98` NAND) → `U3.PC5` |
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

## 5. `U49`/`U54`/`U50`/`U46`/`U48`/`U52` Startup & Fault Interlock, `U47`/`U10` & `U51` (`J36`) (`R4-2` + `R4-3`)

### 5.1 Complete `SW1 × 1V8_AON × U9.VCC/PG × U54 × U3` Power-Startup & Fault Truth Table
(`U39` already uses both channels in Rev A: `U39A = CELL_USB_nOE`, `U39B = EC_KILL_SW_MIC_N`. Schmitt `U49 = SN74LVC1G97DBVR` [`B=GND`, `<= 14.4 ns`], `U54 = TPS3808G15DBVR` [`MR_N ← U49.Y`, `t_d = 180–420 ms`], Schmitt `U50 = SN74LVC1G98DBVR` [`B=GND`, `<= 14.4 ns`], `U46 = SN74LVC1G32DBVR` OR, `U48 = TPS22918DBVR` [`TI SLVSD76C` `45/60 Ω` QOD], Schmitt `U52 = SN74LVC1G97DBVR` [`B=GND`] on `VDD_BB_1V8_SW`.)

| Scenario | `SW1` | `1V8_AON` | `U9.VCC / PG` | `U54` (`RESET_N`) | `U3` State | `VCC_BB_3V7` | `VDD_BB_1V8_SW` (`U48`) | M.2 Pin `6` (`U52`) | Pins `8/23/67` Inj. | `U3.PC5` (`U46.Y`) |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `SW1=OFF`, `1V8_AON=1.8 V`, EC running | `0` | `1` | `0 V / 0.00 V` | `0` | `running` | `0 V` (`Q_BB_DISCHG`) | `0 V` (`45/60 Ω` QOD) | **`0 V`** (`U52` off `Ioff`) | **`0 µA`** | **`1` (HIGH, `U50=1`)** |
| `SW1=ON`, `1V8_AON=0 V` (cold/off) | `1` | `0` | `0 V / 0.00 V` | `0` | `off` | `0 V` | `0 V` | **`0 V`** | **`0 µA`** | `0 V` (all off) |
| `SW1=ON`, `1V8_AON=1.8 V`, `U3` reset | `1` | `1` | `ON / 2.04–3.71 V` | `1` | `reset` | `3.79 V` | `1.8 V` | **`0 V`** (`100 kΩ` PD + `Rd` → `U52.A=0`) | Normal powered | `1` (idle HIGH) |
| `SW1=ON`, `1V8_AON=1.8 V`, `U3` stalled LOW | `1` | `1` | `ON / 2.04–3.71 V` | `1` | `stalled_LOW` | `3.79 V` | `1.8 V` | **`0 V`** (`U52.A=0`) | Normal powered | `1` (idle HIGH) |
| `SW1=ON`, `U9` soft-start / `VCC` collapsing | `1` | `1` | `ramping / <= 0.01 V` | `0` | `running` | Ramping / `0 V` | **`0 V`** (`U49=0`) | **`0 V`** (`U52` off & `U54=0`) | **`0 µA`** | **`1` (HIGH, `U50=1`)** |
| `SW1=ON`, `U9.PG=1`, `Tpr` wait (`0..180 ms` min) | `1` | `1` | `ON / 2.04–3.71 V` | `0` | `running` | `3.79 V` | `1.8 V` | **`0 V`** (`U52.C/U54=0` & `PB15=0`) | Normal powered | **`1` (HIGH, `U50=1`, ZERO `0→1` glitch!)** |
| `SW1=ON`, `U9.PG 0→1` retry, **`U3` STALLED HIGH** | `1` | `1` | `ON / 2.04–3.71 V` | `0` | `stalled_HIGH` | `3.79 V` | `1.8 V` | **`0 V >= 180 ms` (`U54` HW interlock!)** | Normal powered | **`1` (HIGH, `U50=1`, ZERO glitch; `IWDG` resets hung EC)** |
| `SW1=ON`, **short PG glitch (`>= 1 µs`)**, **`U3` STALLED HIGH** | `1` | `1` | `glitch / <= 0.01 V` | `0` | `stalled_HIGH` | Dip / recovering | Dipping / recovering | **`0 V` fresh `>= 180 ms` (`U49.Y→U54.MR_N` async reset!)** | `0 µA` / normal | **`1` (HIGH, `U49+U50 <= 28.8 ns`, ZERO glitch!)** |
| `SW1=ON`, `U9.PG=1`, `U54=1` (`t >= 180 ms`), active | `1` | `1` | `ON / 2.04–3.71 V` | `1` | `running` | `3.79 V` | `1.8 V` | **`1.8 V`** (`PB15=1 AND U54=1`) | Normal powered | `1` idle / `0` on `WAKE#` |
| `SW1=ON`, `U9` UVLO/OCP/thermal fault (`PG 1→0`) | `1` | `1` | `fault / <= 0.01 V` | `0` | `running` | `0 V` | **`0 V`** (`U49=0` → QOD) | **`0 V`** (`U52` off + `U54=0` + `PB15=0`) | **`0 µA`** | **`1` (HIGH `<= 28.8 ns @ 85 °C`, ZERO `1→0` glitch!)** |

### 5.2 `U47` (`TMUXHS4212IRKSR`), `U10` (`TS3USB221ARSER`) & `U51` (`TPS7A5201RPSR` Slot-3 Kelvin Sense + `D6` Qualification Gate for `J36`)
- **`U47` (`TI SLASEP7A`):** Powered from `1V8_AON` (`1.71–1.98 V`); mandatory pins `1` & `10` tied to `1V8_AON`; `SEL` pin `9` = `GND`; `OEn` pin `2` push-pull from `U39A` `CELL_USB_nOE` (`ISTDN <= 5 µA`, `IHIZ,HS <= 5 µA`). `HD3SS3212IRKSR` excluded.
- **`U10` Symmetry:** `AP_AW6/AV6` → `U10.8/7` ↔ `U10.1/2` → `U4.7/9`; `U10.6` (`OE`) driven push-pull by `U39A`.
- **`U1` USB3 PHY Rails (`H34` & `J36`, Closing `Critic R3-3`, `Challenger R3-3`, `Codex R4-3` & `Codex R5-2`):**
  - **`H34` (`PCIE20_SATA30_USB30_2_AVDD_1V8`):** `VDD_USB3_PHY_1V8` from `RK806S-5 U5` **`PLDO2`** (`1.80 V ± 3%`, `300 mA` max, POR default `1.8 V` in **Slot 5** = `Slot 3 + 2` → **`delay_ms = 1.92 ms`** min from `1V8_AON` [`2 × 0.96 ms`] per `RK806S Rev 1.5 Table 4-3 p. 31`) + ferrite + `4.7 µF + 1 µF + 100 nF`.
  - **`J36` (`PCIE20_SATA30_USB30_2_AVDD_0V85`):** Dedicated **`U51 = TI TPS7A5201RPSR`** (`TI SBVS295A`, Mar 2020; 12-pin `2.2×2.5 mm` VQFN `RPS`, `2.0 A`, `VIN = 1.4–6.5 V`, `VDO_max = 125 mV @ 2 A`, `VFB = 0.800 V ± 0.75%` MAX over full line `1.4–6.5 V`, load `5 mA–2 A`, temp `-40..+125 °C`, `IFB <= 100 nA`, active discharge `SBVS295A §7.3.2.2.3`, `PENDING_M2_TRUTH_PIN`):
    - **`IN` (pins `1, 2`) & `EN` (pin `3`) = `1V8_AON` (`RK806S-5 BUCK8`, Slot 3, `1.746–1.854 V`, `3.0 A` max, `400 µs` soft-start reaching `1.39 V` UVLO at `~309 µs`)**; `VBIAS` (pin `5`) open; `CIN = 22 µF`, `COUT = 47 µF` (`>= 25 µF` eff), **`CNR/SS = DNP / 0 nF` (startup budget `delay_ms <= 0.65 ms`, leaving `>= 1.27 ms >= 1.00 ms` lead BEFORE `H34` [`1.92 ms`] and `>= 1.35 ms` BEFORE `VDD_3V3_IO` [`2.00 ms`]!** *Honest `SBVS295A` note: no max `t_STR` is tabulated at `0 nF` and `10 nF–1 µF` is recommended for `4.4 µVRMS` AC noise, so startup & USB3 PHY jitter are explicit `M2` SPICE / Phase 5 bench gates*), `CFF = DNP`, **`R_PRELOAD = 160 Ω`** (`5.33 mA`, strictly inside `5 mA–2 A` guaranteed `±0.75%` spec; `~9.5 mW` standby draw noted for `M4`/`M5` sleep review).
    - **Power-Down Reverse-Current Clamp Qualification Gate (`D6 = SCHOTTKY_CLAMP_TBD_M2_QUAL`, `OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE`, `Codex R5-2` + `Opus P2`):** Anode = **`VDD_USB3_PHY_0V85` (`U1.J36 / U51.OUT`)**, Cathode = **`1V8_AON` (`U51.IN`)** per `TI SBVS295A §§6.1 & 8.1.12 Fig. 33 p. 24`. Generic **`BAT54` is removed** and the unconditional `VOUT <= VIN + 0.30 V` guarantee is **dropped** because `Diodes BAT54` (p. 2) and `onsemi BAT54` (p. 3) allow `V_F max = 320 mV @ 1 mA`, `400 mV @ 10 mA`, and `500 mV @ 30 mA @ 25 °C` (exceeding `300 mV` even at `1 mA`), while `25–47 µF` `C_OUT` vs the `160 Ω` preload (`~5.4 mA @ 0.86 V`) leaves an unbounded fast-collapse diode current. **Explicit gate:** `M2` SPICE derives worst-case fast-collapse reverse current and `1V8_AON` slew rate and selects a qualified ultra-low-`V_F` Schottky clamp (or controlled `1V8_AON` discharge) binding `V_F + interconnect <= 0.30 V`, verified by **Phase 5 bench oscilloscope qualification across `-40..+85 °C`** at minimum load and capacitance extremes.
    - **Kelvin Remote Sense & Ball-Level Corners (`R1 = 1.00 kΩ ±0.1%`, `R2 = 15.0 kΩ ±0.1%`, `I_div = 53.3 µA >> 5 µA`):** Remote FB sense routed directly to **`J36` load side of the `120 Ω` ferrite bead** (ferrite DCR inside regulation loop); post-sense ball-escape trace **`<= 25 mΩ`** → **`<= 3.75 mV` / `<= 0.44%` IR drop @ `150 mA`** (`max_ir_drop_pct: 0.45`, `v_tol_pct: 2.0`).
    - **`V_sense_nom = 0.85333 V`**, **`V_sense_hi = 0.85994 V`** (`+15.6 mV` below `0.8755 V`), **`V_sense_lo = 0.84673 V`**, **`V_J36_ball_lo = 0.84298 V`** (**`+18.5 mV` above `0.8245 V`**!). Headroom `= 886 mV >> 125 mV` max `VDO`; thermal `PD = 0.147 W` nom / `0.156 W` max @ `150 mA`.
    - **Sequencing Table (POR / PMIC Restart / Sleep / Power-Down):**
      - *Cold POR:* `VDD_LOGIC_0V75` (Slot 1) → `1V8_AON` (`BUCK8`, Slot 3, `309 µs` to `1.39 V` UVLO) → `U51` `J36` (`CNR/SS=DNP`, settled `<= 0.65 ms`, `>= 1.27 ms` BEFORE `H34` @ `1.92 ms` and `>= 1.35 ms` BEFORE `VDD_3V3_IO` @ `2.00 ms`) → `H34` (`PLDO2` `1.8 V`, Slot 5) & `VDD_3V3_IO` (`BUCK4`, Slot 5) → `AP_NPOR` release (`Slot 12`, `>= 12 ms`; PHY held in reset through settling).
      - *PMIC `RESETB` Restart:* `AP_NPOR=LOW` immediately via `U56→U53→U18` (`<= 27.3 ns`); if rails cycle, `D6` (`SCHOTTKY_CLAMP_TBD_M2_QUAL`, `OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE`) + `U51` active discharge target `VOUT <= VIN + 0.30 V` (qualified in `M2` SPICE / Phase 5 bench) and re-ramp in Slot 3 `>= 1.27 ms` ahead of Slot 5.
      - *`mem` Sleep / Resume:* `1V8_AON` stays UP → `J36` stays regulated (`~9.5 mW` preload draw flagged for `M4`/`M5` sleep review); PHY power-gated internally by RK3588S PMU.
      - *Power-Down:* `AP_NPOR=LOW` first → Slot 5 (`VDD_3V3_IO`, `H34`) ramps down before Slot 3 `1V8_AON` → **`D6` (`SCHOTTKY_CLAMP_TBD_M2_QUAL`, `J36 → 1V8_AON`, `OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE`)** + `U51` active discharge pull `J36` to `0 V` in exact reverse of POR (unconditional `<= 0.30 V` claim deferred to `M2` SPICE / Phase 5 scope qualification across `-40..+85 °C`).

---

## 6. `U9` (`TI TPS552892RYQR`) Regulated `3.79 V` Buck-Boost, Split EC Policy & `30`-Row `R_cell` Matrix (`R4-1`)

- **Selected Part (`U9`):** **`TI TPS552892RYQR`** (`TI SLVSH28A`, Apr 2023; 4-MOSFET synchronous buck-boost, 21-pin `RYQ` VQFN-HR `3.0×5.0 mm`, `VIN = 3.0–36 V`, `ILIM_AVG = 7.0 A min / 8.0 A typ`, `VREF = 1.188/1.200/1.212 V` ±1% `-40..+125 °C`, NO I²C required, `PENDING_M2_TRUTH_PIN`).
- **Pin `18` (`VCC`) Cap (`SLVSH28A Table 5-1 p. 4`):** Upgraded to **`2× 10 µF 0603 X5R 10 V`** (`>= 10 µF` effective after DC bias, strictly `> 4.7 µF` minimum).
- **`M2` SPICE / Phase 5 Low-`VIN` Verification Gates:** Explicitly gates conservative `η = 90%`, low-`VIN` (`3.1–3.4 V`) `ILIM_AVG` / `RDS(on)` (`7.0 A` tabulated at `8 V / 20 V / 5.2 V`), `VCC` LDO supply switchover (`~5.9/6.2 V`, `EXTVCC` floating) & `BOOT1`/`BOOT2` near-unity refresh, `U9.VCC` residual decay (`20 µF × 147 kΩ`), and USB-PD adapter input-current (`IINLIM`/`VINDPM`) / thermal (`TREG`) limiting.
- **FB Divider (`R_FB_UP = 100 kΩ ±0.1%`, `R_FB_BT = 46.4 kΩ ±0.1%`):** `VOUT_nom = 3.7862 V`, `VOUT_lo = 3.7332 V` (`3.6732 V` @ `4 A` across `15 mΩ` copper, `+538 mV` above `3.135 V`), `VOUT_hi = 3.8693 V` (`+531 mV` below `4.40 V`).
- **Shutdown Blocking & Bleed:** `ISD = 0.8/3 µA` (`VIN`), `IVOUT_LKG = 1/20 µA` (`VOUT=20 V, SW2=0 V`, `SLVSH28A §6.5 p. 6` — separate datasheet test conditions, do not alone prove zero injection at arbitrary bias) + `Q_BB_DISCHG` (`DMN2058U`, gate = `KILL_CELL_ACTIVE_H`) + `100 Ω / 0.25 W` bleed (`τ = 50.6 ms`).
- **Lower `SW1`-Gated `EN/UVLO` (`Q_UV_P = DMG2301L` + `R_UV_P_GS = 100 kΩ` to `VSYS_NVDC` + `Q_UV_N = DMN2058U` [gate = `SW1`]):**
  - **`R_UV1 = 24.9 kΩ ±0.1%`, `R_UV2 = 15.0 kΩ ±0.1%`** (`VUVLO = 1.20/1.23/1.26 V`, `VUVLO_HYS = 5/10/15 mV`, `IUVLO = 4.4/5.0/5.6 µA`):
  - **`V_IN(ON) = 3.1880 / 3.2718 / 3.3558 V`**
  - **`V_IN(OFF) = 3.0086 / 3.1207 / 3.2330 V`** (exact single-resistor correlated: `3.0089 / 3.1207 / 3.2328 V`; **`> 3.000 V` `VIN_min` at EVERY corner!**)
  - **Split `M4` EC Policy (ZERO conflict across all permitted rows):**
    - **Running loaded inhibit:** **`VSYS_SENSE < 3.265 V`** (`+32.0 mV` above `V_IN(OFF)max = 3.233 V`) → immediately assert `W_DISABLE1#=LOW`.
    - **Running cutback:** **`VSYS_SENSE < 3.280 V`** → step down one TX power tier.
    - **Matrix design floor & SYS cap:** Every permitted row maintains **`VSYS_hi >= 3.283 V`** (tightest permitted row = `3.2860 V > 3.280 V > 3.265 V`), **`I_SYS_total <= 7.200 A`** (full `0.5 A` Wi-Fi `U29` allowance preserved), and **`I_BAT <= 6.00 A` cont / `<= 7.65 A` peak (`<= 1 s`)**.
    - **Idle admission / single qualified retry:** **`VSYS_SENSE >= 3.55 V`** (eliminates cycling on `3.532 V` unload recovery at `3.72 V` OCV / `2.0 A` co-load; on unexpected `PA11` fall, `U54.MR_N` also rearms `>= 180 ms` hardware `Tpr`).

### Re-Derived `30`-Row `R_cell` + Both-FB-Corners Battery, USB-PD & Adapter-Removal Matrix (`η = 90%`, `R_path = 34 mΩ`, Full `0.5 A` Wi-Fi `U29` Co-Load)

| Case (`R_cell` per Temp, Full `0.5 A` Wi-Fi Included) | `V_OCV` | `I_sys` | `I_out` | `V_SYS` (`VOUT_lo`) | `V_SYS` (`VOUT_hi`) | Margin vs `3.233 V` | `I_BAT`/`I_sup` & `I_SYS_tot` (`VOUT_hi`) | Permitted / EC Policy Disposition |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `25 °C` (`60 mΩ`) `4.35 V` / `4.0 A` peak (`<= 1 s`) | `4.35 V` | `2.5 A` | `4.0 A` | `3.6926 V` | **`3.6751 V`** | `+442.1 mV` | `7.179 A` (`tot 7.179 A <= 7.200 A`) | **PASS** (`>= 4.00 V` OCV peak tier) |
| `25 °C` (`60 mΩ`) `4.35 V` / `3.0 A` cont | `4.35 V` | `2.5 A` | `3.0 A` | `3.8078 V` | **`3.7956 V`** | `+562.6 mV` | `5.898 A` (`tot 5.898 A`) | **PASS** (`>= 3.85 V` OCV cont tier) |
| `25 °C` (`60 mΩ`) **`4.00 V` / `4.0 A` peak floor** | `4.00 V` | `2.0 A` | `4.0 A` | `3.3459 V` | **`3.3260 V`** | `+93.0 mV` | `7.171 A` (`tot 7.171 A <= 7.200 A`) | **PASS** (`4.0 A` peak permitted `>= 4.00 V`) |
| `25 °C` (`60 mΩ`) **`3.85 V` / `3.0 A` cont floor** | `3.85 V` | `2.0 A` | `3.0 A` | `3.3084 V` | **`3.2939 V`** | `+60.9 mV` | `5.916 A` (`tot 5.916 A <= 6.000 A`) | **PASS** (`3.0 A` cont permitted `>= 3.85 V`) |
| `25 °C` (`60 mΩ`) `3.85 V` / `4.0 A` peak | `3.85 V` | `2.0 A` | `4.0 A` | `3.1700 V` | `3.1486 V` | `-84.4 mV` | `7.462 A` (`tot 7.462 A`) | **EC BLOCKED** (`< 4.00 V` OCV & `> 7.200 A`) |
| `25 °C` (`60 mΩ`) **`3.72 V` / `2.0 A` back-off** | `3.72 V` | `2.0 A` | `2.0 A` | `3.2954 V` | **`3.2860 V`** | `+53.0 mV` | `4.617 A` (`tot 4.617 A`) | **PASS** (`>= 3.72 V`, `> 3.280 V` cutback) |
| `25 °C` (`60 mΩ`) **`3.62 V` / `1.5 A` back-off** | `3.62 V` | `1.5 A` | `1.5 A` | `3.3019 V` | **`3.2950 V`** | `+62.0 mV` | `3.457 A` (`tot 3.457 A`) | **PASS** (`>= 3.62 V`, `> 3.280 V` cutback) |
| `25 °C` (`60 mΩ`) `3.55 V` / `1.5 A` | `3.55 V` | `1.5 A` | `1.5 A` | `3.2278 V` | `3.2208 V` | `-12.2 mV` | `3.502 A` (`tot 3.502 A`) | **EC INHIBIT** (`< 3.62 V` & `< 3.265 V` running inhibit) |
| `25 °C` (`60 mΩ`) `3.45 V` / `2.0 A` | `3.45 V` | `2.0 A` | `2.0 A` | `3.0023 V` | `2.9918 V` | `-241.2 mV` | `4.874 A` (`tot 4.874 A`) | **EC INHIBIT** (TX blocked; idle `0 A` `3.3090 V` OK) |
| `25 °C` (`60 mΩ`) `3.2725 V` / `0.0 A` | `3.2725 V` | `1.5 A` | `0.0 A` | `3.1315 V` | `3.1315 V` | `-101.5 mV` | `1.500 A` (`tot 1.500 A`) | **`UVLO_TRANSITION_BAND_EC_INHIBITED`** (`3.1315 V ∈ [3.0086, 3.2330] V`) |
| `0 °C` EOL (`150 mΩ`) **`4.20 V` / `2.0 A` cont** | `4.20 V` | `1.5 A` | `2.0 A` | `3.4861 V` | **`3.4678 V`** | `+234.8 mV` | `3.980 A` (`tot 3.980 A`) | **PASS** (`0 °C` `2.0 A` cap `>= 4.20 V`) |
| `0 °C` EOL (`150 mΩ`) **`4.00 V` / `1.5 A` cont** | `4.00 V` | `1.5 A` | `1.5 A` | `3.3859 V` | **`3.3721 V`** | `+139.1 mV` | `3.412 A` (`tot 3.412 A`) | **PASS** (`0 °C` `1.5 A` cap `>= 4.00 V`) |
| `0 °C` EOL (`150 mΩ`) **`3.85 V` / `1.0 A` floor** | `3.85 V` | `1.5 A` | `1.0 A` | `3.3459 V` | **`3.3369 V`** | `+103.9 mV` | `2.788 A` (`tot 2.788 A`) | **PASS** (`0 °C` `1.0 A` floor `>= 3.85 V`; inhibit `< 3.85 V`) |
| `0 °C` EOL (`150 mΩ`) `3.65 V` / `1.0 A` | `3.65 V` | `1.2 A` | `1.0 A` | `3.1899 V` | `3.1805 V` | `-52.5 mV` | `2.552 A` (`tot 2.552 A`) | **EC INHIBIT** (`0 °C` `< 3.85 V` & `< 3.265 V` inhibit) |
| USB-PD `3.2725 V` (`POR 3.5 V` / `M4 3.7 V`) | `3.2725 V` | `2.5 A` | `1.5 A` | `3.5000 / 3.7000 V` | **`3.5000 / 3.7000 V`** | `+267.0 / +467.0 mV` | `I_sup = 0.000 A` (`tot 4.343 / 4.243 A < 5.0 A`) | **PASS** (buck-only cap `<= 1.5 A`; Phase 5 gate) |
| USB-PD `3.55 V` Supp (`25 °C`) `3 A` (`I_sys=2.5 A`) | `3.55 V` | `2.5 A` | `3.0 A` | `3.4455 V` | **`3.4317 V`** | `+198.7 mV` | `I_sup = 1.258 A` (`tot 6.258 A <= 7.200 A`) | **PASS** (`25 °C` supplement `3 A`; Phase 5 gate) |
| USB-PD `3.55 V` Supp (`25 °C`) **`4 A` (`I_sys=1.9 A`)** | `3.55 V` | **`1.9 A`** | `4.0 A` | `3.3800 V` | **`3.3603 V`** | **`+127.3 mV`** | `I_sup = 2.018 A` (**`tot 7.018 A <= 7.200 A`**) | **PASS** (`1.4 A U5 + 0.5 A U29` Wi-Fi preserved; Phase 5 gate) |
| USB-PD `3.55 V` Supp (`0 °C`) `3 A` / `4 A` | `3.55 V` | `2.5 A` | `3 A / 4 A` | `3.3204 / 2.9884 V` | **`3.2883 V`** / `2.9301 V` | `+55.3 / -302.9 mV` | `I_sup = 1.422 A` (`tot 6.422 A`) / `3.369 A` (`8.369 A`) | **`3 A` PASS / `4 A` BLOCKED** at `0 °C` (`<= 3.0 A` cap) |
| USB-PD `VREG = 4.144 V` `4 A` peak | `4.144 V` | `2.5 A` | `4.0 A` | `3.9879 V` | **`3.9720 V`** | **`+739.0 mV`** | **`I_sup = 1.830 A`** (`tot 6.830 A <= 7.200 A`) | **Buck PASS (`3.673–3.869 V`, ZERO OVLO, ZERO latch-off)** |
| USB-PD `VREG = 4.208 V` (POR) / `4.352 V` `4 A` peak | `4.208 / 4.352 V` | `2.5 A` | `4.0 A` | `4.0587 / 4.2172 V` | **`4.0432 / 4.2023 V`** | `+810.2 / +969.3 mV` | `I_sup = 1.753 / 1.592 A` (`tot 6.753 / 6.592 A`) | **Buck PASS (`3.673–3.869 V`, ZERO OVLO, ZERO latch-off)** |
| Adapter-Removal `25 °C` `3.55 V` `4 A` unmanaged / `0 A` inhibited | `3.55 V` | `1.9 A` | `4 A / 0 A` | `2.8179 / 3.3714 V` | `2.7925 V` / **`3.3714 V`** | `-440.5 / +138.4 mV` | `8.058 A` / `1.900 A` | **Unmanaged UNSUPPORTED / EC adapter-loss IRQ inhibit PASS** |
| Adapter-Removal `25 °C` `3.2725 V` `1.5 A` unmanaged | `3.2725 V` | `2.5 A` | `1.5 A` | `2.8309 V` | `2.8227 V` | `-410.3 mV` | `4.785 A` | **Unmanaged UNSUPPORTED** (EC inhibit + HW UVLO) |
| Adapter-Removal `0 °C` `3.55 V` `3 A` unmanaged / `0 A` (`1.4 A`) | `3.55 V` | `2.5 / 1.4 A` | `3 A / 0 A` | `1.8569 / 3.2924 V` | `1.6626 V` / **`3.2924 V`** | `-1570.4 / +59.4 mV` | `10.258 A` / `1.400 A` | **Unmanaged UNSUPPORTED / EC inhibit + load shed PASS** |

---

## 7. `U1` (`RK3588S`) `1,253`-Ball Inventory, Honest `FU-009` Scope & `M2` Truth Queue

- **`ball_inventory`:** **`CLOSED_1253_OF_1253`** (`666` GND, `184` power across `69` groups, `402` signal, `1` NC `AK9`, `0` conflicts; extracted from `RK3588S` Datasheet Rev 1.1, no independent BSDL file cited).
- **`preliminary_26_reconciliation`:** **`PARTIAL_22_OF_26_4_OPEN_M2_DRAM_ODT_CA`** (`22/26` closed; **`AM2`, `H1`, `B7`, `A33`** explicitly OPEN pending `M2` LPDDR4X channel truth vs `H9HCNNNCPMMLXR-NEE`).
- **`supply_rail_mapping`:** **`PARTIAL_2_OF_69_REV_B_ACTIVE_USB3_RAILS_MAPPED_67_DEFERRED_TO_M2`** (only the `2` active Rev B USB3 PHY groups `H34` = `RK806S-5 PLDO2` `1.80 V` Slot 5 @ `1.92 ms` and `J36` = dedicated `U51` `TPS7A5201RPSR` `0.853 V` LDO off `1V8_AON` Slot 3 [`CNR/SS=DNP`, Kelvin sense, `D6 SCHOTTKY_CLAMP_TBD_M2_QUAL` (`OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE`)] carry `regulated_source` assignments here; the remaining `67` groups are deferred to `M2` schematic capture).
- **`stackup_8l_feasibility`:** **`PRELIMINARY_PENDING_M2_ROUTING`** (closes only at `M2` `0/0` DRC).
- **`M2` Stage A `ComponentTruth` Pinning Queue (`PENDING_M2_TRUTH_PIN`):** `U4` (`RM520N-GL -AA` + production `RM255C-GL`), `U9` (`TPS552892RYQR`, `TI SLVSH28A` + low-`VIN`/decay bench gate), `U24` (`W25Q256JWEIM`, Winbond Rev J `tPP max = 5 ms`), `U46`/`U55` (`SN74LVC1G32DBVR`, `TI SCES219W`), `U47` (`TMUXHS4212IRKSR`, `TI SLASEP7A`), `U49`/`U52` (`SN74LVC1G97DBVR`, `TI SCES416O`), `U50` (`SN74LVC1G98DBVR`, `TI SCES417M`), `U51` (`TPS7A5201RPSR`, `TI SBVS295A`), `D6` (`SCHOTTKY_CLAMP_TBD_M2_QUAL`, `OPEN_M2_POWERDOWN_CLAMP_QUAL_AND_SPICE_GATE`), `U53` (`SN74LVC1G74DCUR`, `TI SCES794G`), `U54` (`TPS3808G15DBVR`, `TI SBVS050N`, `MR_N ← U49.Y`).
