# Renode 1.17.1 Simulation Model — OpenPhone Rev B EC (`STM32U575RIT6`)

- `openphone_ec_stm32u575.repl` — pre-silicon peripheral-bus platform model for `Renode 1.17.1`. Because Renode 1.17.1 does not ship a native `platforms/cpus/stm32u575.repl`, the model extends the loadable `platforms/cpus/stm32f4.repl` peripheral scaffold and attaches real Renode 1.17.1 classes:
  - `I2C1`: `Mocks.DummyI2CSlave` for `BQ25890` (`0x6A`) and `INA232` (`U27=0x48`, `U28=0x49`, `U30=0x4A`, `U31=0x4B`, `D4-R2`)
  - `I2C3`: `Mocks.DummyI2CSlave` for `FUSB302B` (`0x22`)
  - `SPI3`: `SPI.Micron_MT25Q` backed by `32 MiB` (`0x02000000`) `Memory.MappedMemory` (attached to `spi3`, not a bare `sysbus` memory alias)
- `test_ec_bringup.resc` — headless bring-up script for `Renode 1.17.1` (pinned in `solvers/IMAGE_LOCK.json`) that executes `runMacro $verify_platform` and emits the deterministic sentinel `OPENPHONE_EC_RENODE_BRINGUP_OK`.

## Running Remotely (`CG_SOLVER_HOST`)

```sh
scripts/run_remote_solver.sh --workdir firmware/ec/renode -- \
  renode --disable-xwt -e 'include @/work/test_ec_bringup.resc; quit'
```

Or via the test runner:

```sh
python3 -O scripts/test_firmware_ec.py --remote
```
