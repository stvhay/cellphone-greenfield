# `device-openphone-v1` — postmarketOS Device Package Skeleton

Pre-fab Alpine/musl `postmarketOS` device package skeleton for **OpenPhone v1 (RK3588S Rev B)** aligned with [SOFTWARE.md](../../../SOFTWARE.md) §1–§5 and [ADR 0009](../../../docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md).

## Contents

| File | Purpose |
| :--- | :--- |
| `APKBUILD` | Alpine package recipe installing `deviceinfo`, the boot-ack OpenRC service, and the initramfs hook. Defaults to `Phosh`, `ModemManager` + `eg25-manager`, `PipeWire`, and `Flatpak`. |
| `deviceinfo` | `postmarketOS` target metadata: mainline `RK3588S`, `rockchip/rk3588s-openphone-revb` DTB, `ttyS2` (`UART2_M0` `1500000` baud), `panthor` GPU, `AP_EC_I2C` target `0x38`, `ACK_BOOT_OK` opcode `0x05`. |
| `openphone-boot-ack.initd` | OpenRC service that sends `ACK_BOOT_OK` (`0x05`) to `U3` (`STM32U575` EC) over `AP_EC_I2C` @ `0x38` **only after** `dm-verity` root verification (`V` state) and read-only `/` mount succeed. Refusal lets the EC 60 s watchdog trigger automatic A/B rollback. |
| `initfs-hook-verity-tropic.sh` | Initramfs hook opening read-only `dm-verity` root (`root_a`/`root_b`) with `--panic-on-corruption` and unsealing LUKS2 `userdata` with `TROPIC01` (`U2`) + interactive user PIN/passphrase (with break-glass recovery passphrase fallback). |

## App Ecosystem Policy (`Waydroid` Opt-In)

- **Default:** Native Linux FOSS via `Flatpak`/Flathub and Alpine/`postmarketOS` repositories.
- **Opt-in `Waydroid`:** Intentionally excluded from `APKBUILD` `depends`. Users who want isolated Android app compatibility may install `waydroid` on demand through the OpenPhone Hardware Companion (optional `microG` + F-Droid, zero mandatory Google Play Services).

## Related Artifacts

- [`software/ab-image/flash_layout.json`](../../ab-image/flash_layout.json) — `U24` (`32 MiB` `W25Q256JWEIQ`) and `U23` (`64 GB` / `>= 128 GB`) partition maps.
- [`software/ab-image/build_ab_images.py`](../../ab-image/build_ab_images.py) — Deterministic `U24` NOR + `dm-verity` + `FIT` manifest builder.
- [`software/ab-image/qemu/run_qemu_ab_proof.py`](../../ab-image/qemu/run_qemu_ab_proof.py) — Bare-metal AArch64 `QEMU -M virt` A/B boot-proof harness.

## Stage Disclosure

Zero physical silicon exists yet. `APKBUILD` `sha512sums` remain empty in this pre-fab skeleton until packaged with `pmbootstrap checksum` during Phase 5 bring-up.
