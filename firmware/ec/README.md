# OpenPhone Rev B Zephyr EC (`STM32U575RIT6`, `U3`)

Pure C11 core firmware (zero dynamic allocation) + Zephyr RTOS glue + host ASan/UBSan test suite + `Renode 1.17.1` pre-silicon machine model for the **OpenPhone Rev B** embedded controller (`ADR 0009`).

## Layout

- `protocol/ap_ec_i2c_protocol.json` — canonical 8-opcode `1.8 V` `AP_EC_I2C` (`0x38`) allowlist.
- `include/` — `ec_protocol.h`, `ec_hal.h`, `ec_core.h` (partition map, `OPBN`/`OPEM` binary specs, APIs).
- `src/` — zero-heap C11 core:
  - `ec_sha256.c` — FIPS 180-4 SHA-256, IEEE CRC-32, constant-time compare, mock `TROPIC01` test-key scheme.
  - `ec_i2c_timing.c` — STM32U575 `I2C_TIMINGR` calculator/validator enforcing TI `>= 100 ns` `t_HD;DAT` on `ec_i2c1` (`U30` `0x4a`) at `16/48/160 MHz`.
  - `ec_boot_verify.c` — `OPEM` redundant selection, `OPBN` header/hash/signature/anti-rollback check, strict break-before-make `TMUX1574` (`U43`) mux switching, `AP_NPOR` gating, Slot A ↔ B fallback, `60 s x try=3` rollback watchdog.
  - `ec_protocol.c` — exact `0x01`–`0x08` dispatcher; rejects all other 248 opcodes with `0xFE` and zero mutation; enforces `BQ25890` conservative charge cap ceilings (`<= 4208 mV`, `<= 2048 mA`).
  - `ec_wake.c` — `SW1`–`SW5`, `BTN_POWER_N`, `BTN_VOLUME_N`, `FUSB302B`, `SW1`-isolated `EG25-G` `RI` (`PC5`), and `RTC` wake latch + `EC_AP_INT_N` open-drain control.
  - `zephyr_main.c` — `#ifdef __ZEPHYR__` STM32U575 board integration.
- `tests/` — `test_ec_core.c` (ASan/UBSan suite) and `ec_verify_cli.c` (32 MiB `U24` NOR verifier CLI).
- `boards/openphone_ec_revb.overlay` — Rev B LQFP-64 devicetree overlay (`U24` partitions, `ec_i2c1..3`, `spi1/3`, `usart1`, GPIOs).
- `renode/` — `Renode 1.17.1` `.repl` platform description and smoke script.

## Host Verification

```sh
python3 scripts/test_firmware_ec.py
```

Compiles `test_ec_core` and `ec_verify_cli` with `-std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined`, verifies `ec_protocol.h` ↔ `ap_ec_i2c_protocol.json` opcode parity, runs a 32 MiB NOR image CLI smoke check (valid, fallback, tampered, wrong key), and optionally invokes remote `Renode` when `CG_SOLVER_HOST` is set (`--remote`).
