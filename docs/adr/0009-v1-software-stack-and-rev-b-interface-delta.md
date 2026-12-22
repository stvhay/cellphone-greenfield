# ADR 0009: Lock v1 Software Stack, EC-Verified TROPIC01 Boot Chain, Hardware PCM Voice, and Rev B Pre-Fab Interface Delta

- **Status:** Accepted
- **Date:** `2026-12-22`
- **Deciders:** Hardware/software co-design review at Gate 1 (`cellphone-greenfield`)
- **References:** [SOFTWARE.md](../../SOFTWARE.md), [PRODUCT.md](../../PRODUCT.md), [ARCHITECTURE.md](../../ARCHITECTURE.md), [ROADMAP.md](../../ROADMAP.md), [ADR 0006](0006-v1-silicon-selection-and-blob-severity-policy.md), [ADR 0007](0007-rk3588s-v1-target-and-imx95-watchlist.md), [ADR 0008](0008-phase4a-8l-hdi-stackup-and-release-gate.md), [BRINGUP.md](../../designs/phase4a-carrier/gate1-review-pack/ee-pack/BRINGUP.md)

## Context

Completing the Phase 4a Rev A.2 Gate 1 review package ([ADR 0008](0008-phase4a-8l-hdi-stackup-and-release-gate.md)) before placing Phase 5 purchase orders created the right window to lock the v1 software stack (`PROD-SW-01`, `PROD-SW-02`, `PROD-AI-01`) and check every hardware/software seam against the actual Rev A.2 netlist (`designs/phase4a-carrier/rev-a-release/netlist-spec.json`). That cross-check surfaced concrete gaps on Rev A.2 that are far cheaper to fix in a Rev B pre-fab delta than to work around on physical silicon:

1. **Missing debug/recovery interfaces:** Rev A.2 omits a `U3` (`STM32U575`) SWD/EC UART header, `U1` (`RK3588S`) `AY10`/`AY11` USB2 OTG MaskROM routing to `J1`, and an AP `UART2` console header.
2. **Missing AP ↔ EC telemetry/wake bus and codec `I2S` link:** `U3` owns `SW1`–`SW5`, `BTN_*`, `BQ25890`, `FUSB302B`, and `RS1`–`RS4`, but has no wire to expose read-only state or wake events to Linux on `U1`; `U8` (`ES8316`) wires `AP_I2C3` control without `I2S` audio data lines.
3. **Pre-SPL evil-maid gap:** `RK3588S` BootROM boots directly from `U24` (`W25Q256JWEIQ` SPI NOR) and cannot natively verify signatures via `TROPIC01` (`U2`).
4. **AP-sleep voice & standby wake requirements:** Hardware PCM voice between `EG25-G` (`U4`) and single-AIF `ES8316` (`U8`) needs `SW1` isolation, a `2:1` digital audio mux, a continuous codec `MCLK` oscillator during `U1` `mem` suspend, and a `SW1`-isolated modem `RI` wake-on-ring line.

## Decision

Adopt the complete 11-point v1 software architecture specified in [SOFTWARE.md](../../SOFTWARE.md) and fold a **6-item Rev B pre-fab interface delta** into `FU-016` before placing Phase 5 copper POs (preserving the frozen Rev A.2 Gate 1 archive unchanged):

1. **OS Base & Shell:** `postmarketOS` (Alpine/musl) immutable A/B rootfs (`dm-verity`) with `Phosh` (Wayland) plus a custom OpenPhone Hardware Companion (real physical `SW1`–`SW5` HUD, `RS1`–`RS4`/battery telemetry, `TROPIC01` boot-integrity badge, opt-in `Waydroid` installer).
2. **User-Owned Verified Boot via EC-Verified SPI NOR:** `U3` (`STM32U575`, internal RDP-protected flash) holds `AP_NPOR` LOW, reads/hashes `U24` (`boot_idb` + `boot_nor_a`/`b`) via `U43` (`TMUX1574PWR`, `1.8 V` 4-channel break-before-make SPI mux with `A`-side `S1A–S4A` = `U3` `SPI3` selected by `SEL=0` `10 kΩ` PD on `PB3`, `B`-side `S1B–S4B` = `U1` `FSPI_M2` `CS0N`/`CLK`/`D0`/`D1`, `EN_N` on `PB4` with `10 kΩ` PU Hi-Z at reset, and `U24` `WP_N`/`HOLD_N` tied HIGH to `1V8_AON` via `10 kΩ` PUs for 1-bit/Dual SPI), verifies signature and monotonic rollback counter against the **user-enrolled root key in `TROPIC01` (`U2`)** with **zero permanent Rockchip OTP eFuse lock-in**, hands off SPI, and releases `AP_NPOR` only on valid verification. `U-Boot` then verifies signed `FIT` kernel/DTB + `dm-verity` rootfs and unseals LUKS2 `userdata` (slot 0: `TROPIC01` + user PIN; optional opt-in slot 1: 24-word offline break-glass recovery passphrase, never silent downgrade).
3. **Unbrickable NOR Recovery & EC Rollback:** `U24` (`32 MiB`) stores `boot_idb` (`0x00000000`, `512 KiB`, `OPBN` `flags=2` + `RKNS` idblock at `0x00008000`), `boot_nor_a`/`b` (`3.5 MiB` each), `recovery` (`23.5 MiB` minimal Alpine/initramfs), `env_meta_a`/`b` (`256 KiB` each), and `tropic01_nv_reserved` (`512 KiB`); `U23` eMMC/UFS stores `boot_a`/`b`, `root_a`/`b` (`dm-verity`), and LUKS2 `userdata`. `U3` enforces a 60 s boot-health watchdog (`try=3`) requiring `ACK_BOOT_OK` over `AP_EC_I2C`.
4. **AP ↔ EC Read-Only-for-Safety Protocol:** `3`-wire `1.8 V` `AP_EC_I2C` target (`0x38`) + `EC_AP_INT_N` wake hub (`U3` `< 50 µA` `STOP2`, `GET_WAKE_REASON` `0x06` read-to-clear). Zero opcodes may actuate `SW1`–`SW5`, relax JEITA/OVP/UVLO limits, or bypass `U24`/`TROPIC01` verification. `ec_i2c1` maps `INA232` monitors to `U27=0x48`, `U28=0x49`, `U30=0x4a`, `U31=0x4b` and enforces TI `>= 100 ns` `t_HD;DAT` on `U30` (`0x4a`).
5. **Direct Hardware `1.8 V` PCM Voice + AP-Sleep Clock & Wake:** Route `U4` (`EG25-G` MiniPCIe pins `45/47/49/51`, PCM slave) through **`U44` (`TXU0304PWR`)** — an `Ioff`-rated `3+1` fixed-direction translator/isolator (already in the Rev A.2 BOM as `U11`/`U20`) with `U44.OE` gated by `SW1` (`KILL_SW_CELL`) + external `10 kΩ` pull-down — into **`U45` (`TMUX1574PWR` `1.8 V` `2:1` mux: `D`-side = `U8` `ES8316` `D1=SCLK`/`D2=LRCK`/`D3=DSDIN`/`D4=ASDOUT`; `A`-side `S1A–S4A` `SEL=0` default via `10 kΩ` PD on `U3.PB5` = `U1` `I2S0` with `S3A=I2S0_SDO0` → `D3` and `S4A=I2S0_SDI0` ← `D4`; `B`-side `S1B–S4B` `SEL=1` = `U44` `EG25-G` PCM with `S1B=U44.A1 BB_PCM_CLK`, `S2B=U44.A2 BB_PCM_SYNC`, `S3B=U44.A4Y BB_PCM_DOUT` modem TX → `D3` `U8.DSDIN`, and `S4B=U44.A3 BB_PCM_DIN` modem RX ← `D4` `U8.ASDOUT`, strictly one driver per net in both modes)**. `U8` (`ES8316`, clocked by dedicated low-power `Y3` `12.288 MHz` local oscillator enabled by `U3.PB8` `EC_AUD_MCLK_EN`) acts as PCM clock master driving `BB_PCM_CLK` (`U44.A1 → B1Y`), `BB_PCM_SYNC` (`U44.A2 → B2Y`), and `BB_PCM_DIN` (`U44.A3 → B3Y`, codec TX → modem RX), while `U4` drives `BB_PCM_DOUT` (`U44.B4 → A4Y`, modem TX → codec RX). A `SW1`-isolated `EG25-G` `RI` wake wire (`U46` → `U3.PC5` `WKUP5`) wakes `U3`. (`SW3` `U12`/`U19` stays upstream of `U8.LIN1`.) Phase 6 EVT1 evaluates keeping this mux vs. a mainline dual-AIF codec.
6. **Apps & Deferred Local AI:** Native Linux first (`Flatpak`/Flathub + pmOS repos) with opt-in `Waydroid` (disabled by default, optional `microG` + F-Droid, zero mandatory GMS). Built-in local AI features are deferred until mainline `rocket` NPU supports transformers upstream (`PROD-AI-01` remains Layer 2 `SHOULD`).
7. **Rev B Pre-Fab Interface Delta (`6` items, `FU-016`):**
   - `U3` `1.8 V` 10-pin SWD + EC debug UART header.
   - `U1` `AY10`/`AY11` USB2 OTG → `J1` (MaskROM `2207:350b`) + AP `UART2` console header.
   - `U24` `1.8 V` 4-channel break-before-make EC-verify SPI mux (`U43` `TMUX1574PWR`: `A`-side = `U3` `SPI3`, `B`-side = `U1` `FSPI_M2` `CS0N`/`CLK`/`D0`/`D1`, `U24` `WP_N`/`HOLD_N` `10 kΩ` PU to `1V8_AON`, `U1` `AT38`/`AT40` `RESERVED_QUAD_SPI_PHASE6`).
   - `1.8 V` `AP_EC_I2C` + `EC_AP_INT_N` (`3` wires).
   - `U1` `I2S0` (`U45` `A`-side, `SEL=0`) ↔ `U8` `ES8316` (`U45` `D`-side `D1=SCLK`/`D2=LRCK`/`D3=DSDIN`/`D4=ASDOUT`) + `U44` (`TXU0304PWR` `3+1` `SW1`-gated `OE` + `10 kΩ` PD, `U8` master `A1/A2/A3 → B1Y/B2Y/B3Y`, `U4` slave `B4 → A4Y`) ↔ `U45` (`TMUX1574PWR` `B`-side, `SEL=1`: `S3B=U44.A4Y BB_PCM_DOUT` → `D3`, `S4B=U44.A3 BB_PCM_DIN` ← `D4`) + local `12.288 MHz` oscillator (`Y3`, `OE` `U3.PB8`).
   - `SW1`-isolated `EG25-G` `RI` wake wire (`U46` → `U3.PC5` `WKUP5`).

## Alternatives Considered

- **NixOS Mobile / Mobian / Custom Yocto:** NixOS Mobile offers strong reproducibility but a smaller mobile community; Mobian defaults to mutable `glibc` rootfs; custom Yocto/Buildroot puts full CVE maintenance on this project. `postmarketOS` gives the strongest upstream mainline phone ecosystem while supporting immutable `dm-verity` A/B.
- **Plasma Mobile / Bespoke Wayland Shell:** Phosh minimizes bring-up risk and telephony integration work so custom effort focuses on the OpenPhone Hardware Companion.
- **Rockchip OTP eFuses for SPL verification:** Rejected because eFuses are irreversible and violate user-owned key rotation / devboard repurposing.
- **U-Boot-only attestation (no pre-SPL check):** Rejected because an attacker with physical access to `U24` could flash a rogue SPL that spoofs `TROPIC01` measurements.
- **USB-only voice audio (`PipeWire`):** Cleanest isolation, rejected in favor of direct `SW1`-isolated hardware PCM so `RK3588S` can sleep during active voice calls.
- **CPU/Vulkan-first bundled LLM/STT (`llama.cpp`/`whisper.cpp`):** Deferred to keep v1 OS lean and thermal margin conservative until mainline `rocket` NPU supports transformers natively.

## Consequences & Verification Hooks

- **Hardware Gate (`FU-016`):** Complete the 6-item Rev B delta alongside existing `U6` bypass cap / silkscreen / SI-RF polish before ordering Phase 5 boards (Rev A.2 archive stays frozen and unmodified).
- **Security Verifier (`FU-026`):** Extend `sec-arch-mcp` to verify `SW1` isolation on baseband PCM and `RI` wake lines, plus break-before-make ownership on the `U24` EC-verify SPI mux.
- **Parallel Fab-Wait Track:** Execute `fw-hil-mcp` `.dts`/Zephyr overlay codegen, `Renode` EC simulation (`ec_i2c1` hold time, `AP_EC_I2C`, `U24` verify/rollback), and `QEMU` `postmarketOS` A/B image bring-up while waiting on Phase 5 fabrication.
