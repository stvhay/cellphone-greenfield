# OpenPhone Rev B Zephyr EC (`STM32U575RIT6`, `U3`)

Pure C11 core firmware (zero dynamic allocation) + Zephyr RTOS glue + host ASan/UBSan test suite + `Renode 1.17.1` pre-silicon peripheral-bus model for the **OpenPhone Rev B** embedded controller (`ADR 0009`).

## Layout

- `protocol/ap_ec_i2c_protocol.json` — canonical 8-opcode `1.8 V` `AP_EC_I2C` (`0x38`) allowlist.
- `include/` — `ec_protocol.h`, `ec_hal.h`, `ec_core.h` (`D1-R2` 32 MiB partition map, `D2-R2`/`D3-R2` `OPBN`/`OPEM` binary specs, 4-byte W25Q256 wire APIs, single boot-gate API).
- `src/` — zero-heap C11 core:
  - `ec_sha256.c` — FIPS 180-4 SHA-256, IEEE CRC-32, constant-time compare, mock `TROPIC01` test-key scheme.
  - `ec_i2c_timing.c` — STM32U575 `I2C_TIMINGR` calculator/validator + readback-verified configurator enforcing TI `>= 100 ns` `t_HD;DAT` on `ec_i2c1` (`U30` `0x4a`) at `16/48/160 MHz`.
  - `ec_w25q256_wire.c` — W25Q256JWEIQ 4-byte SPI wire framing (`0x13` READ, `0x06` WREN, `0x21` 4 KiB Sector Erase, `0x12` Page Program, `0x05` SR1 WIP poll) keeping the flash in default 3-byte mode for RK3588S BootROM.
  - `ec_boot_verify.c` — single `ec_boot_gate_release()` gate (sole `AP_NPOR=1` caller), `boot_idb` + `boot_nor_{a,b}` verification, authoritative TROPIC01 monotonic floor, durable alternating `OPEM` commits, break-before-make `U43` (`TMUX1574PWR`) & `PB1`/`PB2` RoT `TXU0304` OE switching, Slot A ↔ B fallback, and `60 s x try=3` re-verifying rollback watchdog.
  - `ec_protocol.c` — exact `0x01`–`0x08` dispatcher (atomic read-to-clear `GET_WAKE_REASON`, fail-closed NULL HAL rejection on `0x07`/`0x08`, 248 unassigned opcodes -> `0xFE` zero mutation) + combined write→repeated-START→read I²C target framing.
  - `ec_wake.c` — `SW1`–`SW5`, `BTN_POWER_N`, `BTN_VOLUME_N`, `FUSB302B`, `SW1`-isolated `EG25-G` `RI` (`PC5`), and `RTC` wake latch + atomic `ec_wake_pop_all()` + `EC_AP_INT_N` open-drain control.
  - `zephyr_main.c` — `#ifdef __ZEPHYR__` STM32U575 board integration (`zephyr,user` physical `GPIO_ACTIVE_HIGH` outputs, `gpio-keys` ISRs + spinlock/workqueue, 4-byte SPI3 W25Q256 wiring, `I2C1->TIMINGR` readback check).
- `tests/` — `test_ec_core.c` (ASan/UBSan closure suite) and `ec_verify_cli.c` (32 MiB `U24` NOR verifier CLI supporting `--floor` and `--expect-slot`).
- `boards/openphone_ec_revb.overlay` — Rev B LQFP-64 devicetree overlay (`D1-R2` partitions, `D4-R2` `INA232` `0x48`–`0x4b`, `TIMINGR` `0x30962939`, `D6-R2` physical output polarity).
- `renode/` — `Renode 1.17.1` `.repl` peripheral-bus scaffold and bring-up script.

## Host Verification

```sh
python3 -O scripts/test_firmware_ec.py
```

Compiles `test_ec_core` and `ec_verify_cli` with `-std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined`, verifies `ec_protocol.h` ↔ `ap_ec_i2c_protocol.json` opcode + direction parity, checks `openphone_ec_revb.overlay` `TIMINGR` and `INA232` `0x48`–`0x4b` parity with `.repl`, runs a 32 MiB NOR image CLI smoke check (`--floor`, `--expect-slot`, `boot_idb` tamper, fallback, wrong key), and optionally invokes remote `Renode` when `CG_SOLVER_HOST` is set (`--remote`).
