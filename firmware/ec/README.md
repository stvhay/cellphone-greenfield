# OpenPhone Rev B Zephyr EC (`STM32U575RIT6`, `U3`)

Pure C11 core firmware (zero dynamic allocation) + Zephyr RTOS glue + host ASan/UBSan test suite + `Renode 1.17.1` pre-silicon peripheral-bus model for the **OpenPhone Rev B** embedded controller (`ADR 0009`).

## Layout

- `protocol/ap_ec_i2c_protocol.json` — canonical 8-opcode `1.8 V` `AP_EC_I2C` (`0x38`) allowlist.
- `include/` — `ec_protocol.h`, `ec_hal.h`, `ec_core.h` (`D1-R2` 32 MiB partition map, `D2-R2`/`D3-R2` `OPBN`/`OPEM` binary specs, 4-byte W25Q256 wire APIs, single boot-gate API).
- `src/` — zero-heap C11 core:
  - `ec_sha256.c` — FIPS 180-4 SHA-256, IEEE CRC-32, constant-time compare, mock `TROPIC01` test-key scheme.
  - `ec_i2c_timing.c` — STM32U575 `I2C_TIMINGR` calculator/validator + readback-verified configurator & post-resume/clock-change `ec_i2c1_revalidate_timing()` enforcing TI `>= 100 ns` `t_HD;DAT` on `ec_i2c1` (`U30` `0x4a`) at `16/48/160 MHz` (rejecting unknown `0 Hz` clock and withholding telemetry on error).
  - `ec_w25q256_wire.c` — active Rev B `W25Q256JWEIM` (`QE=0` default, JEDEC `EFh 80h 19h`; Winbond Rev J) 4-byte SPI wire framing (`0x13` READ, `0x06` WREN, `0x21` 4 KiB Sector Erase, `0x12` Page Program, `0x05` SR1 WIP poll) keeping the flash in default 3-byte mode (`ADP=0`) for RK3588S BootROM; `M4` adds `ABh` + `RDSR1.BUSY` poll (up to `2.5 s`) + `66h`/`99h` recovery and `SRL=0, SRP=1, WPS=0, CMP=1, TB=0, BP[3:0]=0100b` lock verification with `PC2=LOW`.
  - `ec_boot_verify.c` — single `ec_boot_gate_release_ex()` / `ec_boot_gate_release()` gate (sole `AP_NPOR=1` caller), `boot_idb` (`>= 32,644 B` + `"RKNS"` @ `0x00008000`) + `boot_nor_{a,b}` + explicit `allow_recovery` (`recovery` `flags=1`) verification, independent `TROPIC01` `MC0`/`MC1` monotonic floors, 2-phase `OPAJ` deferred ACK journal, durable alternating `OPEM` commits (never clobbering a newer OTA record; signed Rev B NOR OTA executes via **EC-attested `recovery` Updater Mode** where `PC2=HIGH` is granted solely for one verified recovery boot and refused if an unobserved `AP_ALIVE_EC` fault is latched), break-before-make `U43` (`TMUX1574PWR`) & `PB1`/`PB2` RoT `TXU0304` OE switching, Slot A ↔ B fallback, and `60 s x try=3` re-verifying rollback watchdog.
  - `ec_protocol.c` — exact `0x01`–`0x08` dispatcher (atomic read-to-clear `GET_WAKE_REASON`, fail-closed NULL HAL rejection on `0x07`/`0x08`, 248 unassigned opcodes -> `0xFE` zero mutation) + combined write→repeated-START→read I²C target framing.
  - `ec_wake.c` — `SW1`–`SW5`, `BTN_POWER_N`, `BTN_VOLUME_N`, `FUSB302B`, `SW1`-isolated `EG25-G` `RI` (`PC5`), and `RTC` wake latch + atomic `ec_wake_pop_all()` + error-propagating `EC_AP_INT_N` open-drain control.
  - `zephyr_main.c` — `#ifdef __ZEPHYR__` STM32U575 board integration (`zephyr,user` physical `GPIO_ACTIVE_HIGH` outputs, non-fatal auxiliary init ensuring boot gate always runs once output GPIOs guarantee `AP_NPOR=0` / `U43` Hi-Z, pairwise-unique EXTI lines with `PA8` `kill_sw_gnss` polled every `250 ms`, `st_stm32u5_rcc` clock query, `defer_rot_commit_to_gate = true` ISR-safe `OPAJ` journal, `g_boot_gate_in_progress` guard).
- `tests/` — `test_ec_core.c` (ASan/UBSan closure suite) and `ec_verify_cli.c` (32 MiB `U24` NOR verifier CLI supporting `--floor`, `--idb-floor`, `--allow-recovery`, and `--expect-slot`).
- `boards/openphone_ec_revb.overlay` — Rev B LQFP-64 devicetree overlay (`D1-R2` partitions, `D4-R2` `INA232` `0x48`–`0x4b`, `TIMINGR` `0x30962939`, `D6-R2` physical output polarity).
- `renode/` — `Renode 1.17.1` `.repl` peripheral-bus scaffold and bring-up script verifying all 7 declared children (`bq25890`, `ina232_rs1..4`, `fusb302b`, `u24_nor`).

## Phase 5 Bring-Up Stubs & Hardware Constraints

- **`.bss` RAM journal & monotonic counters (`N2`):** In `zephyr_main.c`, `g_nv_journal_buf` (`OPAJ` 128 B 2-phase deferred ACK journal) and `g_rot_monotonic_floor` (`MC0`) / `g_rot_idb_monotonic_floor` (`MC1`) are currently `.bss` RAM bring-up doubles. They survive AP reboots and watchdog resets, but do not survive an EC power loss/brownout until Phase 5 wires STM32U575 BKPSRAM/internal-flash persistence and SPI1 `TROPIC01` L2 monotonic-counter APDUs.
- **Mock `TROPIC01` verification key:** `zephyr_rot_verify_sig()` currently uses the shared `openphone-revb-test-rot-key-v1` HMAC/SHA-256 test scheme; production replaces this with `TROPIC01` L2 Ed25519 verify APDUs over `SPI1`.
- **`PA8` (`SW5` `kill_sw_gnss`) polling cadence (`D2-R3` / `B11`):** Because STM32U575 `EXTI` lines are shared across ports by pin number and locked Rev A.2/Rev B pads place `SW3` (`kill_sw_mic_n`) on `PC8` and `SW5` (`kill_sw_gnss`) on `PA8`, `PC8` owns `EXTI8` while `PA8` is configured as plain `GPIO_INPUT` and polled every `250 ms` (`<= 250 ms` switch-transition latency) in the `main()` loop.
- **Hardware Rev B (`D11` / `M4`) bring-up hooks wired in `openphone_ec_revb.overlay`:** `PC2` (`U24.3 /WP`, fail-closed LOW; HIGH only in EC-attested `recovery` Updater Mode), `PD2` (`AP_ALIVE_EC` `EXTI2` NVIC prio `0` from `U1.D39`), `PB9` (`U53 SN74LVC1G74DCUR` `PMIC_RESETB` latch `CLK`), `PA11` (`BB_PWR_GOOD_SW` `EXTI11` from `U49 = SW1 AND U9.PG`, clearing `PB15=0` on fall and enforcing `Tpr >= 120 ms` on rise), and `PB15` (`bb-full-card-pwr-off-gpios`, non-inverting push-pull via `U52 SN74LVC1G17DBVR` on `VDD_BB_1V8_SW`, `UCPD_DBDIS=1` at init). `M4` also manages `BQ25890` (`REG06 = 4.208 V`, `REG03 SYS_MIN = 3.7 V`, watchdog kick, `VBAT < 3.65 V` TX back-off `<= 2.0 A`, `VBAT < 3.45 V` cellular inhibit).
- **Boot-gate liveness policy (`NEW-1`):** Only failed `configure_output_gpios()` (cannot guarantee `AP_NPOR=0` / `U43` Hi-Z) halts before `ec_boot_gate_release()`. Failures in auxiliary subsystems (`i2c1` / `TIMINGR`, input GPIOs/IRQs, initial switch sampling, `i2c2` target registration) log errors and withhold telemetry (`ec_i2c1_sda_hold_ns = 0`, `switch_mask_valid = false`) rather than bricking the boot gate.

## Host Verification

```sh
python3 -O scripts/test_firmware_ec.py
```

Compiles `test_ec_core` and `ec_verify_cli` with `-std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined`, verifies `ec_protocol.h` ↔ `ap_ec_i2c_protocol.json` opcode + direction parity, checks `openphone_ec_revb.overlay` `TIMINGR`, EXTI-line uniqueness, and `INA232` `0x48`–`0x4b` + 7-child parity with `.repl`/`.resc`, runs a 32 MiB NOR image CLI smoke check (`--floor`, `--idb-floor`, `--allow-recovery`, `--expect-slot`, `boot_idb` extent/`"RKNS"`/tamper, fallback, wrong key), and optionally invokes remote `Renode` when `CG_SOLVER_HOST` is set (`--remote`).
