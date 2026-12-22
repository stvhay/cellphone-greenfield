# `device-openphone-v1` — postmarketOS Device Package Skeleton

Pre-fab Alpine/musl `postmarketOS` device package skeleton for **OpenPhone v1 (RK3588S Rev B)** aligned with [SOFTWARE.md](../../../SOFTWARE.md) §1–§5 and [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md).

## Contents

| File | Purpose |
| :--- | :--- |
| `APKBUILD` | Alpine package recipe installing `deviceinfo`, `/etc/openphone/verity-roots.env` (pre-build placeholder), the enabled `openphone-boot-ack` OpenRC service, and the initramfs hook. Defaults to `Phosh`, `ModemManager` + `eg25-manager`, `PipeWire`, and `Flatpak`. |
| `deviceinfo` | `postmarketOS` target metadata: mainline `RK3588S`, `rockchip/rk3588s-openphone-revb` DTB, `ttyS2` (`UART2_M0` `1500000` baud), `panthor` GPU, signed FIT policy (`CONFIG_FIT_SIGNATURE=y`, `CONFIG_LEGACY_IMAGE_FORMAT=n`, `deviceinfo_generate_extlinux_config="false"`), `AP_EC_I2C` on `I2C2_M0` (`i2c@feaa0000`, default `/dev/i2c-2`) -> `0x38`. |
| `verity-roots.env` | Pre-build placeholder config installed to `/etc/openphone/verity-roots.env`; replaced with release `dm-verity` root hashes when baking the signed FIT initramfs. |
| `openphone-boot-ack.initd` | OpenRC service (`need localmount dbus`, `after bootmisc display-manager phosh ModemManager`) that resolves `AP_EC_I2C` from sysfs OF nodes (default `/dev/i2c-2`), verifies live `/` `major:minor` against `/dev/mapper/openphone-root`, strict `ro` mount, and `dmsetup status` `verity ... V` (fail closed), and sends `i2ctransfer -y <bus> w1@0x38 0x05 r5@0x38` validating `status == 0x00`, `boot_ok == 0x01`, and `watchdog_armed == 0x00`. |
| `initfs-hook-verity-tropic.sh` | Initramfs hook sourcing authenticated `/etc/openphone/verity-roots.env`, actively aborting on any `/proc/cmdline` `verity_root_hash` override, opening superblock-bearing `dm-verity` root (`--panic-on-corruption --hash-offset=0`), and unsealing LUKS2 `userdata` via `/usr/libexec/openphone-tropic-unseal` (failing closed on absence/failure; 24-word recovery passphrase requires explicit opt-in). |

## App Ecosystem Policy (`Waydroid` Opt-In)

- **Default:** Native Linux FOSS via `Flatpak`/Flathub and Alpine/`postmarketOS` repositories.
- **Opt-in `Waydroid`:** Intentionally excluded from `APKBUILD` `depends`. Users who want isolated Android app compatibility may install `waydroid` on demand through the OpenPhone Hardware Companion (optional `microG` + F-Droid, zero mandatory Google Play Services).

## Related Artifacts

- [`software/ab-image/flash_layout.json`](../../ab-image/flash_layout.json) — `D1-R2` `U24` (`32 MiB` `W25Q256JWEIQ` with `boot_idb` @ `0x00000000`) and `U23` (`64 GB` / `>= 128 GB`) partition maps.
- [`software/ab-image/build_ab_images.py`](../../ab-image/build_ab_images.py) — Deterministic `U24` NOR + Linux `dm-verity` v1 superblock + dual signed Slot A/B `FIT` manifest builder.
- [`software/ab-image/qemu/run_qemu_ab_proof.py`](../../ab-image/qemu/run_qemu_ab_proof.py) — Bare-metal AArch64 boot-selection smoke harness with built-in AArch64 instruction interpreter.

## Stage Disclosure

Zero physical silicon exists yet. `APKBUILD` `sha512sums` remain empty in this pre-fab skeleton until packaged with `pmbootstrap checksum` during Phase 5 bring-up.
