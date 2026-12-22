# Renode 1.17.1 Simulation Model — OpenPhone Rev B EC (`STM32U575RIT6`)

- `openphone_ec_stm32u575.repl` — platform model extending Renode's built-in `platforms/cpus/stm32u575.repl` with Rev B `I2C1` (`BQ25890` `0x6A`, `INA232` `0x40/0x41/0x44/0x4A`), `I2C3` (`FUSB302B` `0x22`), and `32 MiB` `U24` NOR backing memory (`0x90000000`).
- `test_ec_bringup.resc` — headless bring-up script for `Renode 1.17.1` (pinned in `solvers/IMAGE_LOCK.json`).

## Running Remotely (`CG_SOLVER_HOST`)

```sh
scripts/run_remote_solver.sh --workdir firmware/ec/renode -- \
  renode --disable-xwt -e 'include @/work/test_ec_bringup.resc; quit'
```

Or via the test runner:

```sh
python3 scripts/test_firmware_ec.py --remote
```
