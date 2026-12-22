# Software, Firmware & Verified-Boot Architecture — OpenPhone v1

**Status:** Locked v1 software baseline (**[ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md)**)  
**Date:** `2026-12-22`  
**Stage Disclosure:** **Zero physical silicon has been manufactured yet.** All boot, OS, shell, telephony, and recovery behaviors below are locked design targets; first execution on real hardware is scheduled for **Phase 5** (after Gate 1 sign-off and Rev B pre-fab closure).  
**Related Docs:** [PRODUCT.md](PRODUCT.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [ROADMAP.md](ROADMAP.md) · [CONTRACT.md](CONTRACT.md) · [ADR 0006](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) · [ADR 0008](docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md)

---

## 1. Locked v1 Decision Matrix (`11/11` Choices)

| # | Area | Locked Decision | Hardware / Verifier Tie-In |
| :---: | :--- | :--- | :--- |
| 1 | **OS Base & Updates** | **`postmarketOS` (Alpine/musl) + immutable A/B rootfs** (`dm-verity`, atomic rollback, upstream-first `RK3588S` kernel/DTS) | `U23` eMMC/UFS + `fw-hil-mcp` |
| 2 | **Mobile Shell & UI** | **`Phosh` (Wayland) + custom OpenPhone Hardware Companion** (live `SW1`–`SW5` HUD, `RS1`–`RS4` power/battery telemetry, `TROPIC01` boot status) | `AP_EC_I2C` + `EC_AP_INT_N` |
| 3 | **Verified Boot & RoT** | **User-owned Verified Boot + `TROPIC01` measured boot & anti-rollback** (user-enrollable keys, never vendor-locked, optional LUKS2 unseal) | `U2` (`MIKROE-6559` → bare `TROPIC01`) |
| 4 | **Rev B Debug Headers** | **Pre-fab debug headers folded before Phase 5 copper:** `U3` `1.8 V` 10-pin SWD + EC UART; `U1` `AY10`/`AY11` USB2 OTG → `J1` (MaskROM `2207:350b`) + AP `UART2` console | `FU-016` (closes Rev A.2 blocker) |
| 5 | **AP ↔ EC & Audio Bus** | **`1.8 V` `AP_EC_I2C` target + `EC_AP_INT_N` (`3` wires) + `U1`↔`U8` `I2S0`** (read-only-for-safety Zephyr host-command protocol) | `U3` ↔ `U1`, `U1` ↔ `U8` |
| 6 | **Cellular Voice Path** | **Direct hardware `1.8 V` PCM/I2S voice link** (`EG25-G` ↔ `ES8316`) behind `Ioff`-rated `SW1`-gated isolator + `2:1` mux | `TXU0204PWR` + `TMUX1574PWR` (`FU-026`) |
| 7 | **Apps & Android Compat** | **Native Linux first (`Flatpak`/Flathub + pmOS repos) + opt-in `Waydroid`** via OpenPhone Companion (isolated namespaces, optional `microG` + F-Droid, zero mandatory GMS) | `PROD-SW-01` / `PROD-SW-02` |
| 8 | **Local On-Device AI** | **Defer built-in AI features until mainline `rocket` NPU supports transformers upstream** (optional community Flatpaks inside `<= 43 °C` skin budget) | `PROD-AI-01` (Layer 2 `SHOULD`) |
| 9 | **Pre-SPL Evil-Maid Anchor** | **EC-verified SPI NOR boot:** `U3` hashes/verifies `U24` via `TROPIC01` before releasing `AP_NPOR` (zero permanent Rockchip OTP eFuse lock-in) | `1.8 V` break-before-make `U24` SPI mux |
| 10 | **AP-Sleep Voice Clock & Wake** | **Dedicated low-power `12.288 MHz` local `ES8316` oscillator + `SW1`-isolated `EG25-G` `RI` wake wire** to `U3` | Keeps calls alive while `U1` sleeps; wake-on-ring |
| 11 | **A/B Storage & Rollback** | **Boot + minimal Recovery in `32 MB` SPI NOR (`U24`)**, A/B `dm-verity` rootfs + LUKS2 `userdata` on eMMC/UFS (`U23`), **EC 60 s watchdog auto-rollback** | Unbrickable recovery + `try=3` auto-revert |

---

## 2. EC-Verified SPI NOR Boot & `TROPIC01` Measured Boot Chain

Because Rockchip `RK3588S` BootROM cannot natively speak SPI to `TROPIC01` (`U2`), **`U3` (`STM32U575`, running from its own RDP-protected internal flash) anchors boot before `U1` ever executes external code from `U24` (`W25Q256JWEIQ`).** This closes the SOIC-clip evil-maid gap without burning irreversible Rockchip OTP eFuses, so users retain full key ownership and re-enrollment via physical presence.

```mermaid
sequenceDiagram
  participant U3 as "U3 STM32U575 EC (Internal Flash)"
  participant U24 as "U24 W25Q256 SPI NOR (32 MB)"
  participant U2 as "U2 TROPIC01 RoT (SPI)"
  participant U1 as "U1 RK3588S AP"
  participant OS as "postmarketOS (dm-verity + LUKS2)"

  Note over U3,U1: AP_NPOR held LOW; U20 disabled; U24 mux owned by U3
  U3->>U24: Read boot_nor slot (SPL + TF-A BL31 + U-Boot)
  U3->>U2: Verify SHA-256 signature & rollback counter (user root key)
  alt Verification fails
    U3-->>U3: Try alternate NOR slot (or stay in safe recovery / halt)
  else Verification passes
    U3->>U2: Extend boot measurement & hand off SPI (U11 OFF, mux->U1, U20 ON)
    U3->>U1: Release AP_NPOR HIGH; arm 60 s boot-health watchdog (try=3)
    U1->>U24: BootROM loads rk3588_ddr_* (B1) + TF-A BL31 + U-Boot
    U1->>U2: U-Boot verifies FIT kernel/DTB + dm-verity root hash & extends RoT
    U1->>OS: Mount read-only root_a/b; unseal LUKS2 userdata (TROPIC01 + PIN)
    OS->>U3: ACK_BOOT_OK over AP_EC_I2C (disarms watchdog)
  end
```

---

## 3. Immutable A/B Flash Map, Recovery & Watchdog Rollback

| Chip | Capacity (Phase 4a / Phase 6) | Partition / Region | Contents & Security Property |
| :--- | :--- | :--- | :--- |
| **`U24` (`W25Q256JWEIQ`)** | `32 MB` SPI NOR | `boot_nor_a` / `boot_nor_b` | `rk3588_ddr_*` (`B1`), open `TF-A BL31`, `U-Boot` (`A/B` slots verified by `U3` + `TROPIC01` before `AP_NPOR` release) |
| **`U24` (`W25Q256JWEIQ`)** | `32 MB` SPI NOR | `recovery` | Minimal always-bootable Alpine/initramfs + USB/serial recovery tools (survives corrupt eMMC/UFS updates) |
| **`U24` (`W25Q256JWEIQ`)** | `32 MB` SPI NOR | `env_meta` | Active slot flag, boot-attempt counter, signed rollback metadata |
| **`U23` (`FEMDNN064G-C9A61`)** | `64 GB` eMMC (Phase 4a) / `>= 128 GB` UFS/eMMC (Phase 6 EVT1) | `boot_a` / `boot_b` | Signed `FIT` image (mainline Linux kernel + DTB + initramfs) |
| **`U23`** | (same) | `root_a` / `root_b` | Immutable `dm-verity` read-only `postmarketOS` (Alpine/musl) SquashFS/EROFS image |
| **`U23`** | (same) | `userdata` | Persistent user home, Flatpaks, optional `Waydroid` image; encrypted with **LUKS2** sealed to `TROPIC01` + user PIN/passphrase |

- **Auto-rollback rule:** On an OTA slot switch, `U3` tracks remaining boot attempts (`try=3`) with a **60 s boot-health watchdog**. If userspace fails to send `ACK_BOOT_OK` over `AP_EC_I2C`, `U3` resets `U1` and `U-Boot` reverts automatically to the previously known-good slot.

---

## 4. Zephyr EC (`STM32U575` `U3`) & `1.8 V` `AP_EC_I2C` Protocol

Running Zephyr RTOS on `U3` keeps standby draw in `< 50 µA` `STOP2` mode while acting as the single audited wake-source and telemetry hub for `U1`.

- **Wake triggers (asserting `EC_AP_INT_N` to wake `U1` from `mem` suspend):** `BTN_POWER_N`, `BTN_VOLUME_N`, any `SW1`–`SW5` physical switch transition, `FUSB302B` (`U7`) USB-C attach/PD event, `SW1`-isolated `EG25-G` `RI` (incoming call/SMS), and `XTAL_32K` RTC alarm.
- **`ec_i2c1` hold-time invariant (`ADR 0008 §3 #4`):** The Zephyr `ec_i2c1` driver **SHALL** enforce TI `>= 100 ns` `t_HD;DAT` SDA hold time after falling `SCL` for `U30` (`INA232BIDDFR` @ `0x4a`, `A0 = EC_I2C1_SDA`).
- **Auditable Host-Command Table (`AP_EC_I2C`, `1.8 V` I²C-target on `U3`):**

| Opcode | Direction | Payload / Effect |
| :--- | :---: | :--- |
| `GET_SWITCH_STATE` | Read | Exact physical hardware states of `SW1`–`SW5` (and `BTN_*` events) |
| `GET_RAIL_TELEMETRY` | Read | `RS1`–`RS4` / `U27`,`U28`,`U30`,`U31` (`INA232`) voltage, current, and mW readings |
| `GET_BATTERY_PD` | Read | `U6` (`BQ25890`) charge/JEITA/fault status + `U7` (`FUSB302B`) USB-PD contract |
| `GET_BOOT_STATUS` | Read | Active slot (`A`/`B`), remaining `try` count, `TROPIC01` verification result & measurement digest |
| `ACK_BOOT_OK` | Write | Marks active slot healthy and disarms `U3`'s 60 s rollback watchdog |
| `GET_WAKE_REASON` | Read | Bitmask of trigger(s) that asserted `EC_AP_INT_N` |
| `SET_RTC_ALARM` | Write | Programs wake alarm on `U3` `XTAL_32K` RTC |
| `SET_CHARGE_LIMIT_CONSERVATIVE` | Write | Optional user charge-cap tightening (e.g., 80% / slower current); **cannot exceed** `BQ25890` JEITA/OVP hardware ceilings |

> **Hard Security Invariant (enforced in Zephyr EC + `sec-arch-mcp`):** `AP_EC_I2C` exposes **zero opcodes** that actuate `SW1`–`SW5`, relax JEITA/OVP/UVLO limits, or bypass `U24`/`TROPIC01` boot verification.

---

## 5. OS, `Phosh` + OpenPhone Companion & Kill-Switch UX

- **Userland:** `postmarketOS` (Alpine/musl) with mainline Linux targeting `panthor` (Mali-G610 GPU), `rkcif`/`rkisp1`/`libcamera`, `brcmfmac` (CYW43455 Wi-Fi/BT), `ModemManager` + `eg25-manager`, and `PipeWire`.
- **Shell:** `Phosh` (Wayland) paired with a lightweight **OpenPhone Hardware Companion** providing:
  1. Persistent top-bar HUD reflecting exact physical `SW1`–`SW5` states from `GET_SWITCH_STATE` (never software-faked toggles).
  2. Live battery/charging/USB-PD and `RS1`–`RS4` rail power dashboard (`hwmon`/`power_supply`).
  3. `TROPIC01` verified-boot / anti-rollback / active-slot badge and key-enrollment UI (requiring physical presence).
  4. One-tap opt-in `Waydroid` setup and management.
- **Mid-Session Kill-Switch Teardown Matrix:**

| Switch | Domain | Userspace / Driver Action on Physical `KILLED` Interrupt (`EC_AP_INT_N`) |
| :---: | :--- | :--- |
| `SW1` | Cellular | Tear down `ModemManager` / `eg25-manager` cleanly; revert `TMUX1574PWR` audio mux to `U1` (`I2S0`); show hardware-off status |
| `SW2` | Wi-Fi / BT | Cleanly detach `brcmfmac` SDIO & BlueZ interfaces; show radios physically off |
| `SW3` | Microphone | Detach/mute `PipeWire` capture source; surface active mic-severed badge |
| `SW4` | Camera | Notify `libcamera` / active app of graceful device removal |
| `SW5` | GNSS | Stop `gpsd` / `geoclue` fixes; show GNSS physically off |

---

## 6. Cellular Voice Audio (`EG25-G` + `ES8316`)

`EG25-G` (`U4`) handles carrier VoLTE/IMS internally on its isolated baseband (zero direct AP DMA; control/data remain on USB 2.0 behind `U10`).

- **Why a mux + isolator + local oscillator:** `ES8316` (`U8`) provides a single digital `I2S/PCM` port (`SCLK`/`LRCK`/`DSDIN`/`ASDOUT`), while `EG25-G` exposes a separate `1.8 V` PCM voice port (`MiniPCIe` pins `45/47/49/51`).
  1. `U4` PCM routes through an **`Ioff`-rated `SW1`-gated `TXU0204PWR` isolator** (zero parasitic back-powering when `SW1` is killed).
  2. A `1.8 V` **`2:1` `TMUX1574PWR` mux** switches `U8`'s digital audio port between `U1` (`I2S0`, normal OS media/audio) and `U4` PCM (active voice call).
  3. A dedicated low-power **`12.288 MHz` local codec oscillator** clocks `U8` independently of `U1`, keeping voice calls uninterrupted when `RK3588S` enters `mem` suspend.
  4. A **`SW1`-isolated `EG25-G` `RI` (Ring Indicator)** wake wire alerts `U3` → `EC_AP_INT_N` on incoming calls/SMS during standby.
  5. `SW3` (`U12`/`U19`) remains upstream of `U8.LIN1`, so flipping the microphone kill switch still physically severs voice-call mic audio.
- **Phase 6 EVT1 evaluation:** Compare keeping this `SW1`-isolated `2:1` mux against upgrading to a mainline dual-AIF codec (hardware-mixing `U1` notifications with `U4` voice while `U1` sleeps).

---

## 7. App Ecosystem & Deferred Local AI Policy

- **Apps (`PROD-SW-01`, `PROD-SW-02`):** Native Linux FOSS first via `Flatpak`/Flathub and `postmarketOS`/Alpine repositories. `Waydroid` is **opt-in** (disabled by default, installed on demand via OpenPhone Companion, isolated namespaces, optional user-installed `microG` + F-Droid, zero mandatory Google Play Services).
- **Local AI (`PROD-AI-01`, Layer 2 `SHOULD`):** Built-in local AI features are **deferred** until mainline `rocket` NPU supports transformer workloads upstream. Keeping v1 lean protects the passive `<= 43 °C` skin budget (`3.35 W` sustained); users may optionally install community `llama.cpp`/`whisper.cpp` Flatpaks at their discretion.

---

## 8. Rev B Pre-Fab Delta (`6` Items, Feeds `FU-016`) & Fab-Wait Software Track

Before releasing Phase 5 copper POs, fold these **6 hardware/software interface items** into the Rev B carrier spin (leaving frozen Rev A.2 intact as archive):

1. **`U3` debug headers:** `1.8 V` 10-pin SWD (`PA13`/`PA14`) + EC debug UART header.
2. **`U1` recovery & console:** Route `AY10`/`AY11` USB2 OTG → `J1` (Rockchip `2207:350b` MaskROM) + AP `UART2` console header.
3. **`U24` EC-verified SPI mux:** `1.8 V` break-before-make SPI mux allowing `U3` to read/verify `U24` via `TROPIC01` before releasing `AP_NPOR`.
4. **`AP_EC_I2C` + `EC_AP_INT_N`:** `3`-wire `1.8 V` telemetry, wake, and boot-health bus (`U1` ↔ `U3`).
5. **Voice audio & local clock:** `U1` ↔ `U8` `I2S0` + `SW1`-gated `TXU0204PWR` isolating `U4` `1.8 V` PCM + `TMUX1574PWR` `2:1` mux + dedicated low-power `12.288 MHz` `ES8316` oscillator.
6. **Modem wake-on-ring:** `SW1`-isolated `EG25-G` `RI` line routed to `U3` wake GPIO.

*(Parallel verifier task tracked as `FU-026`: extend `sec-arch-mcp` to assert `SW1` isolation on baseband PCM and `RI`, and break-before-make ownership on the `U24` EC-verify SPI mux.)*

**Phase 5 Fab-Wait Parallel Track (runs while PCBs are manufactured):**
- Generate `RK3588S` `.dts`/`.dtsi` + Zephyr `STM32U575` board overlay via `fw-hil-mcp`.
- Virtual-boot Zephyr EC (`Renode`) with simulated `ec_i2c1` (`>= 100 ns` hold), `AP_EC_I2C` host commands, `U24` verify failure/fallback, and 60 s rollback watchdog.
- Build and virtual-boot `postmarketOS` A/B `dm-verity` image + `U-Boot` FIT verification flow in `QEMU`.
