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
| 6 | **Cellular Voice Path** | **Direct hardware `1.8 V` PCM/I2S voice link** (`EG25-G` ↔ `ES8316`, `U8` clock master) behind `Ioff`-rated `SW1`-gated `3+1` isolator + `2:1` mux | `U44` (`TXU0304PWR`) + `U45` (`TMUX1574PWR`) (`FU-026`) |
| 7 | **Apps & Android Compat** | **Native Linux first (`Flatpak`/Flathub + pmOS repos) + opt-in `Waydroid`** via OpenPhone Companion (isolated namespaces, optional `microG` + F-Droid, zero mandatory GMS) | `PROD-SW-01` / `PROD-SW-02` |
| 8 | **Local On-Device AI** | **Defer built-in AI features until mainline `rocket` NPU supports transformers upstream** (optional community Flatpaks inside `<= 43 °C` skin budget) | `PROD-AI-01` (Layer 2 `SHOULD`) |
| 9 | **Pre-SPL Evil-Maid Anchor** | **EC-verified SPI NOR boot:** `U3` hashes/verifies `U24` via `TROPIC01` before releasing `AP_NPOR` (zero permanent Rockchip OTP eFuse lock-in) | `U43` (`TMUX1574PWR`, `1.8 V` 4-ch break-before-make: `A`-side=`U3 SPI3`, `B`-side=`U1 FSPI_M2`) |
| 10 | **AP-Sleep Voice Clock & Wake** | **Dedicated low-power `12.288 MHz` local `ES8316` oscillator (`Y3`, `U3.PB8` `EC_AUD_MCLK_EN`) + `SW1`-isolated `EG25-G` `RI` wake wire** to `U3` | Keeps calls alive while `U1` sleeps; wake-on-ring |
| 11 | **A/B Storage & Rollback** | **Boot + minimal Recovery in `32 MiB` SPI NOR (`U24`)**, A/B `dm-verity` rootfs + LUKS2 `userdata` on eMMC/UFS (`U23`), **EC 60 s watchdog auto-rollback** | Unbrickable recovery + `try=3` auto-revert |

---

## 2. EC-Verified SPI NOR Boot & `TROPIC01` Measured Boot Chain

Because Rockchip `RK3588S` BootROM cannot natively speak SPI to `TROPIC01` (`U2`), **`U3` (`STM32U575`, running from its own RDP-protected internal flash) anchors boot before `U1` ever executes external code from active Rev B `U24` (`W25Q256JWEIM`, `QE=0` default, JEDEC `EFh 80h 19h`; frozen Rev A.2 `W25Q256JWEIQ` archive untouched).** This closes both the SOIC-clip evil-maid gap and AP-internal warm-reset TOCTOU/BootROM-fallback vectors without burning irreversible Rockchip OTP eFuses, so users retain full key ownership and re-enrollment via physical presence.

```mermaid
sequenceDiagram
  participant U3 as "U3 STM32U575 EC (Internal Flash)"
  participant U24 as "U24 W25Q256JWEIM SPI NOR (32 MiB)"
  participant U2 as "U2 TROPIC01 RoT (SPI)"
  participant U1 as "U1 RK3588S AP"
  participant OS as "postmarketOS (dm-verity + LUKS2)"

  Note over U3,U1: AP_NPOR held LOW (PB0=0 & U53 latch); U43 SEL=0 (A-side=U3 SPI3), PC2=LOW (/WP locked)
  U3->>U24: ABh + tRES1 + RDSR1.BUSY poll (<=2.5 s) + 66h/99h; boot-entry relock if unlocked/mismatched (tW<=30ms & tSHWL>=100ns before PC2=LOW) + SR-1/2/3 readback
  U3->>U24: Read boot_idb (0x00000000) + active boot_nor_a/b slot (via U43 A-side)
  U3->>U2: Verify SHA-256 signature & rollback counter (user root key)
  alt Verification fails
    U3-->>U3: Try alternate NOR slot (or stay in safe recovery [MC1] / halt)
  else Verification passes
    U3->>U2: Extend boot measurement & hand off SPI (U11 OFF, PC2=LOW + centralized SR readback, U43 EN_N=1->SEL=1 B-side->EN_N=0, U20 ON)
    U3->>U1: Clock U53 (PB9) & release AP_NPOR HIGH (PB0=1); arm 60 s boot-health watchdog (try=3)
    U1->>U24: BootROM loads RKNS idblock @ 0x00008000 (rk3588_ddr_* B1) + TF-A BL31 + U-Boot
    U1->>U2: U-Boot verifies FIT kernel/DTB + dm-verity root hash & extends RoT
    U1->>U3: Verified initramfs disables/unbinds Linux FSPI & sends 0x09 RELEASE_NOR_TO_EC before switch_root -> U3 reclaims U43 (PB3=0, arming <=34.5 ns U55/U56/U53/U18 FSPI_CS0N trap!)
    U1->>OS: Mount read-only root_a/b; unseal LUKS2 userdata (slot 0: TROPIC01 + PIN)
    OS->>U3: ACK_BOOT_OK over AP_EC_I2C (disarms watchdog)
  end
```

- **Explicit `PB3=0` vs. `PB3=1` warm-reset & BootROM-fallback split across all `3` `U43` ownership windows (`D15`):** `U55.Y = PB3 OR AU34` stays unchanged so legitimate FSPI transfers succeed while `PB3=1`.
  - **Window 1 — Early verified boot (`< 3 s`, `PB3=1`, `PC2=0`, `au34_trap_armed = false`):** `AU34` hardware trap is explicitly **unarmed** (`U55.Y = 1`). Only immutable `boot_idb` + EC-verified TPL/SPL/U-Boot/kernel/initramfs execute; `PC2=LOW` keeps SR-1/2/3 and `0x00000000..0x01F7FFFF` hardware read-only; `PMIC_RESETB` (incl. RK806S-5 PMIC-internal die over-temperature `TSHUT`) clears `U53` even while `PB3=1`, and the `60 s × 3` EC watchdog bounds failures. Before `switch_root`, the **Linux FSPI controller is disabled/unbound** so suspend/resume never touches `AU34` and triggers a self-reset.
  - **Window 2 — EC-attested `recovery` Updater Mode (`<= 240 s`, `PB3=1`, `PC2=1`, `au34_trap_armed = false`):** `AU34` hardware trap is explicitly **unarmed** (`U55.Y = 1`). Entered strictly after `0x0A REQUEST_UPDATER_MODE` pulls **`PB0=0` BEFORE the AP resets**, refuses any latched `AU34` trap fault, and runs common **`boot_entry_recover_and_relock()`** BEFORE verifying `boot_idb` + immutable `recovery` against `MC1` (`recovery_floor`). **Plain disclosure:** an AP-internal CRU reset (`FST`/`SND`/`WDT`/SoC `TSADC TSHUT` `hw-tshut-mode = <0>`) during an active NOR erase does **NOT** assert `AP_NPOR` or a `PC4` edge until `0x0B` or the `240 s` EC watchdog expires; mitigated by the **mandatory 5-part updater safe reset policy** (`D15`): (1) RAM-stage/verify bundle & unmount eMMC before first erase; (2) orderly resets via `0x0B`; (3) kernel **`panic=0`** (`CONFIG_PANIC_TIMEOUT=0`, effective `kernel.panic=0`, halting indefinitely until the `240 s` EC WDT pulls `PB0=0` — NEVER `panic=-1`, which calls `emergency_restart()` immediately per Linux `kernel/panic.c`); (4) AP WDT disabled; (5) SoC `TSADC TSHUT` MUST stay **`hw-tshut-mode = <0>` (CRU)** because `U1.AC39` (`TSADC_SHUT`/`TSADC_SHUT_ORG`) and `U1.W41` (`tsadcm1_shut`) are unwired no-connects in Rev A.2/Rev B (NEVER `hw-tshut-mode = <1>`, which disables CRU without resetting the SoC) — Window 2 SoC `TSADC TSHUT` is an untrapped CRU reset bounded by the `240 s` EC WDT + full `U24` re-verification, while **RK806S-5 PMIC-internal die over-temperature `TSHUT`** independently drives `U5.40 PMIC_RESETB -> U56 -> U53 -> U18` (`<= 27.3 ns`) even while `PB3=1`. Tracked by `M2` (`SARADC_IN0_BOOT` no-fallback strap + optional open-drain `U1.AC39 -> PMIC_RESETB` evaluation), `M4`/`M5` (policy enforcement), and `M6` (mid-erase `FST`/`SND`/`WDT`/`TSHUT` bench tests) gates.
  - **Window 3 — Runtime userspace (`PB3=0`, `PC2=0`, `au34_trap_armed = true`) + Pure-hardware `FSPI_CS0N` `CLR_N` trap (`U55` + `U56` + `U53` + `U18`, `<= 34.5 ns` even in `STOP2`):** EC-verified `initramfs` sends **`0x09 RELEASE_NOR_TO_EC`** over `AP_EC_I2C` (`0x38`), and `U3` reclaims `U43` to `A`-side (`PB4=1 → PB3=0 → PB4=0`). Untrusted Linux userspace **never** has physical SPI access to `U24`. `U55` (`SN74LVC1G32DBVR`, `7.2 ns`: `A = PB3`, `B = U1.AU34` `10 kΩ` PU to `1V8_AON`) + `U56` (`SN74LVC1G08DBVR`, `7.2 ns`: `A = PMIC_RESETB`, `B = U55.Y`) → **`U53.CLR_N` (`SN74LVC1G74DCUR`, `12.9 ns`, `CLK = U3.PB9`)** → **`U18` (`SN74LVC1G08DBVR`, `7.2 ns`)** latches `AP_NPOR=LOW` in **`<= 34.5 ns` pure hardware** (`27.3 ns` to `U53.Q` and `27.3 ns` on `PMIC_RESETB` @ `1.8 V, 15 pF, -40..+85 °C`, `0 µs` ISR latency, immune to `STOP2` wake time and `SND` GPIO retention!) on ANY AP warm reset (`CRU_GLB_SRST_FST` `0x0C08=0xFDB9`, root-reachable `CRU_GLB_SRST_SND` `0x0C0C=0xECA8`, WDT, TSHUT) or `PMIC_RESETB` pulse; `U3.PC4` (`EXTI4`) wakes `U3` for boot-entry relock and `U24` re-verify. In `mem` suspend, `1V8_AON` stays UP, `AU34` stays HIGH (`10 kΩ` PU), and Linux FSPI is unbound → zero false trips.
  - **BL31 (EL3) defense-in-depth:** EC-verified TF-A BL31 programs `CRU_GLB_RST_CON` (`0x0C10`) per RK3588 TRM Part 1 v1.1 pp. 202–203 (**`WDT` select = bit `11`, enable = bit `6`; `TSADC` select = bit `0`, enable = bit `1`**, matching stock TF-A `0xffdf`) so WDT/TSADC trigger `FST`. *(Honest disclosure: unsupported SGRF per-register lock claim for `0x0C0C`/`0x0C10` is dropped; `SND` is treated as root-reachable and caught unconditionally by the `AU34` hardware trap. Exact `SARADC_IN0_BOOT` resistor straps & BootROM FSPI-first ordering close in `M2` + `M6` bench scope check.)*

---

## 3. Immutable A/B Flash Map, Recovery & Watchdog Rollback

| Chip | Offset / Capacity | Partition / Region | Contents & Security Property |
| :--- | :--- | :--- | :--- |
| **`U24` (`W25Q256JWEIM`, `32 MiB` SPI NOR, `QE=0` default, JEDEC `EFh 80h 19h`)** | `0x00000000` (`512 KiB`) | `boot_idb` | `OPBN` header (`flags=2`) + `RKNS` BootROM `idblock` (`rk3588_ddr_*` `B1`) at `0x00008000`; hardware-locked by `U3.PC2=/WP=LOW` + `SRL=0, SRP=1, WPS=0, CMP=1, TB=0, BP[3:0]=0100b` (`0x00000000..0x01F7FFFF`) during normal OS |
| **`U24` (`W25Q256JWEIM`)** | `0x00080000` (`3.5 MiB`) | `boot_nor_a` | Open `TF-A BL31` + `U-Boot` Slot A (EC-verified via `U43` `A`-side; hardware BP-locked during normal OS) |
| **`U24` (`W25Q256JWEIM`)** | `0x00400000` (`3.5 MiB`) | `boot_nor_b` | Open `TF-A BL31` + `U-Boot` Slot B (EC-verified via `U43` `A`-side; hardware BP-locked during normal OS) |
| **`U24` (`W25Q256JWEIM`)** | `0x00780000` (`23.5 MiB`) | `recovery` | Minimal always-bootable Alpine/initramfs + EC-attested OTA updater + USB/serial recovery tools (hardware BP-locked during normal OS) |
| **`U24` (`W25Q256JWEIM`)** | `0x01F00000` (`256 KiB`) | `env_meta_a` | Primary A/B active slot flag, boot-attempt counter, signed rollback metadata (hardware BP-locked during normal OS; updated by EC or EC-attested `recovery` Updater Mode) |
| **`U24` (`W25Q256JWEIM`)** | `0x01F40000` (`256 KiB`) | `env_meta_b` | Redundant A/B rollback metadata copy (power-loss-safe ping-pong update; hardware BP-locked during normal OS) |
| **`U24` (`W25Q256JWEIM`)** | `0x01F80000` (`512 KiB`) | `tropic01_nv_reserved` | Reserved non-volatile staging / attestation log area (Blocks `504..511`, sole area outside lower `63/64` BP lock per Winbond Rev J §7.1.11 p. 22) |
| **`U23` (`FEMDNN064G-C9A61`)** | `64 GB` eMMC (Phase 4a) / `>= 128 GB` UFS/eMMC (Phase 6 EVT1) | `boot_a` / `boot_b` | Signed `FIT` image (mainline Linux kernel + DTB + initramfs) |
| **`U23`** | (same) | `root_a` / `root_b` | Immutable `dm-verity` v1 read-only `postmarketOS` (Alpine/musl) SquashFS/EROFS image with unified GPT-backed appended hash layout (`[4096-aligned root data] \|\| [4096 B verity superblock @ --hash-offset] \|\| [top-down Merkle tree]`, `<= 4 GiB` combined; no detached `*_verity` partition) |
| **`U23`** | (same) | `userdata` | Persistent user home, Flatpaks, optional `Waydroid` image; encrypted with **LUKS2** (slot 0: `TROPIC01` + user PIN; optional slot 1: 24-word offline break-glass recovery passphrase) |

- **SPL slot-selection contract (`boot_idb` → `boot_nor_{a,b}` / `recovery`):** For normal boots, SPL inside `boot_idb` **MUST** select strictly the highest-sequence valid `OPEM` `active_slot` (`env_meta_a`/`env_meta_b`) and **MUST never** silently fall back to the alternate slot on its own. For explicit recovery boots (`allow_recovery=true` after both normal slots fail), EC `U3` signals recovery over `AP_EC_I2C` `GET_BOOT_STATUS` (`0x04`): `resp[0] == 2` (`EC_BOOT_SLOT_RECOVERY`) and `resp[15]` bit `1` (`0x02`) set. EC holds `AP_NPOR=0` if the `AP_EC_I2C` target cannot be registered, SPL boots `U24` `recovery` @ `0x00780000` **only** when signaled by `0x04`, and `ACK_BOOT_OK` (`0x05`) is refused in recovery. EC `U3` owns all slot verification, fallback selection, and `60 s × 3` rollback before releasing `AP_NPOR`.
- **Independent `TROPIC01` anti-rollback counters (`MC0` / `MC1`):** `TROPIC01` (`U2`) maintains independent monotonic counters — **`MC0`** (`normal_floor`) for A/B `boot_nor_{a,b}` slots and **`MC1`** (`recovery_floor`) for immutable `boot_idb` and `recovery` — so advancing `MC0` on a `boot_nor`-only OTA never locks out immutable `boot_idb` or `recovery` (`M4` `ec_boot_verify.c` must align explicit recovery validation to `MC1`). Both `MC0` and `MC1` advance **strictly after confirmed `ACK_BOOT_OK`** (replayed deterministically via EC's recoverable 2-phase ACK journal while `U3` owns `U2` and `U24`).
- **LUKS2 key-slot policy (`userdata`):** Normal boot unseals **LUKS2 slot 0 (`TROPIC01` hardware secret + user PIN)**. **LUKS2 slot 1 (24-word offline break-glass recovery passphrase)** is provisioned **only on explicit user opt-in** for emergency data recovery if `TROPIC01` is physically damaged or replaced — firmware and initramfs **never** silently downgrade from slot 0 to a weaker fallback when `TROPIC01` is unavailable.
- **Boot-Entry Relock & Trusted EC Maintenance Window (`ec_nor_write_env_meta()`) (`D13`):** At **every** boot-gate entry (`AP_NPOR=0`, `PB3=0`), `U3` executes `ABh` + `RDSR1.BUSY` poll + `66h`/`99h` and reads SR-1/2/3 (`QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b`); if mismatched/unlocked (e.g., power loss mid-update), `U3` raises `PC2=HIGH`, restores canonical locks, waits `tW <= 30 ms` **and `tSHWL >= 100 ns` after `/CS` rising BEFORE lowering `PC2=LOW`**, then reads back SR-1/2/3 — halting (`sr_relock_readback_failed`) **only** if the relock readback itself fails. Because BP locks (`0x00000000..0x01F7FFFF`) also apply when `U3` owns `U43` `A`-side, EC writes to `env_meta_a`/`env_meta_b` execute **strictly** inside `ec_nor_write_env_meta()`, legal **ONLY** while `U3` owns `U43` `A`-side (`PB3=0`, AP physically disconnected): `PC2=HIGH` → `tWHSL >= 20 ns` before `/CS` falls → clear `BP` → erase/program/verify single alternating `env_meta` sector → restore canonical locks → wait `tW <= 30 ms` **and `tSHWL >= 100 ns` after `/CS` rising BEFORE lowering `PC2=LOW`** → **mandatory centralized SR-1/2/3 readback verification** across **every** release path (active slot, fallback slot, AND `allow_recovery=True`, fail-closed on mismatch).
- **EC-attested `recovery` Updater Mode (signed NOR OTA with `PC2=LOW` during normal OS):** Normal OS **never** receives `PC2=HIGH` (and has zero SPI access once `0x09 RELEASE_NOR_TO_EC` reclaims `U43`). Instead:
  1. Normal OS (`openphone-ota`) stages the signed update bundle on eMMC (`userdata`/staging) and sends **`0x0A REQUEST_UPDATER_MODE`** over `AP_EC_I2C` (`0x38`). Upon accepting `0x0A` (with no prior `FSPI_CS0N` trap fault latched), **`U3` pulls `PB0=0` (`AP_NPOR=LOW`) BEFORE the AP resets** so rebooting into Updater Mode never self-trips `AU34`.
  2. With `PB0=0` (`AP_NPOR=0`), `U43=ec_a` (`PB3=0`), and `PC2=LOW`, `U3` enforces the strict 5-step `0x0A` entry gate (`Codex R5-1`): refuse any latched `U55`/`U56`/`U53` `AU34` trap fault (`REFUSED_FSPI_CS0N_TRAP_FAULT`), then execute common **`boot_entry_recover_and_relock()`** (`ABh` + `RDSR1.BUSY` + `66h`/`99h` + SR-1/2/3 check/self-heal + `tW <= 30 ms` + `tSHWL >= 100 ns` before `PC2=LOW` + mandatory SR-1/2/3 readback — failing closed on persistent mismatch with **`REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED`** keeping `AP_NPOR=0`, `U43=ec_a`, `PC2=LOW`, `granted=False`, and zero AP handoff), then verify **`boot_idb` + immutable `recovery`** FIT in `U24` against `TROPIC01` (`U2`) + `MC1` (`recovery_floor`), and only then mark `OTA_UPDATER_GRANTED` in `GET_BOOT_STATUS`, raise `PC2=HIGH`, clear `BP`/`CMP` solely for this single verified `recovery` boot (**`240 s` updater watchdog** `> 196.80 s` worst-case at Winbond Rev J p. 85 `tPP max = 5 ms`), and hand `U43` to `B`-side (`Window 2`, `PB3=1`, `au34_trap_armed = false`).
  3. EC-attested `recovery` enforces the **mandatory 5-part updater safe reset policy** (`D15`, mitigating the `PB3=1` unarmed-trap window where an AP-internal CRU reset mid-erase does not assert `AP_NPOR`/`PC4` until `0x0B` or the `240 s` EC WDT): (1) stage and verify the entire update bundle in RAM and **unmount eMMC before the first NOR erase**; (2) route orderly resets via **`0x0B FINISH_UPDATER_REBOOT`** so the EC drops `PB0=0` first; (3) run with kernel **`panic=0`** (`CONFIG_PANIC_TIMEOUT=0`, effective `kernel.panic=0`, halting indefinitely until the `240 s` EC WDT pulls `PB0=0` — NEVER `panic=-1`, which calls `emergency_restart()` immediately per Linux `kernel/panic.c`); (4) **disable AP watchdog reset** (EC `240 s` WDT covers hangs); (5) keep SoC **`TSADC TSHUT` strictly in CRU mode (`hw-tshut-mode = <0>`)** because `U1.AC39` (`TSADC_SHUT`/`TSADC_SHUT_ORG`) and `U1.W41` (`tsadcm1_shut`) are unwired no-connects in Rev A.2/Rev B (NEVER `hw-tshut-mode = <1>`, which disables CRU without resetting the SoC) — Window 2 SoC `TSADC TSHUT` is an untrapped CRU reset bounded by the `240 s` EC WDT + full `U24` re-verification (caught by the armed `AU34` hardware trap in Window 3 `PB3=0`), while **RK806S-5 PMIC-internal die over-temperature `TSHUT`** independently drives `U5.40 PMIC_RESETB -> U56 -> U53 -> U18` (`<= 27.3 ns`) even while `PB3=1`. Updates **only** the inactive `boot_nor` slot + paired alternating `env_meta` (preserving *"never clobber a newer OTA record"*; `boot_idb` and `recovery` are **immutable to v1 OTA**, updated via offline SWD/bench only or Phase 6), and sends **`0x0B FINISH_UPDATER_REBOOT`**. Tracked by `M2` (`SARADC_IN0_BOOT` no-fallback strap + optional open-drain `U1.AC39 -> PMIC_RESETB` net evaluation), `M4`/`M5` (policy enforcement), and `M6` (mid-erase `FST`/`SND`/`WDT`/`TSHUT` bench tests).
  4. `U3` immediately drives `PB0=0`, reclaims `U43` `A`-side, runs `ABh` + `RDSR1.BUSY` poll + `66h`/`99h`, re-applies `QE=0, WPS=0, ADP=0, SRL=0, SRP=1, CMP=1, TB=0, BP[3:0]=0100b` (`0x00000000..0x01F7FFFF`), waits `tW <= 30 ms` and `tSHWL >= 100 ns` after `/CS` rising **before** driving `PC2=LOW`, performs **mandatory SR-1/2/3 readback verification** (fail closed on mismatch), re-verifies against `TROPIC01`, and boots the new slot under the `60 s × 3` rollback watchdog. Any abrupt reset/power loss mid-grant self-heals on next boot via boot-entry relock.
- **Auto-rollback rule:** On an OTA slot switch, `U3` tracks remaining boot attempts (`try=3`) with a **60 s boot-health watchdog**. If userspace fails to send `ACK_BOOT_OK` over `AP_EC_I2C`, `U3` resets `U1` and reverts automatically to the previously known-good slot (re-verifying `boot_idb` and the target slot before releasing `AP_NPOR`).

---

## 4. Zephyr EC (`STM32U575` `U3`) & `1.8 V` `AP_EC_I2C` Protocol

Running Zephyr RTOS on `U3` keeps standby draw in `< 50 µA` `STOP2` mode while acting as the single audited wake-source and telemetry hub for `U1`.

- **Wake triggers (asserting `EC_AP_INT_N` to wake `U1` from `mem` suspend):** `BTN_POWER_N`, `BTN_VOLUME_N`, any `SW1`–`SW5` physical switch transition, `FUSB302B` (`U7`) USB-C attach/PD event, `SW1`-isolated `EG25-G` `RI` (incoming call/SMS), and `XTAL_32K` RTC alarm.
- **`ec_i2c1` `INA232` address map & hold-time invariant (`ADR 0008 §3 #4`):** The four TI `INA232BIDDFR` rail monitors on `ec_i2c1` use exact 7-bit addresses **`U27=0x48` (`VSYS`), `U28=0x49` (`BB`), `U30=0x4a` (`CPU`, `A0 = EC_I2C1_SDA`), and `U31=0x4b` (`LOGIC`)** (alongside `U6` `BQ25890` @ `0x6a`). The Zephyr `ec_i2c1` driver **SHALL** enforce TI `>= 100 ns` `t_HD;DAT` SDA hold time after falling `SCL` for `U30` (`0x4a`).
- **Auditable Host-Command Table (`AP_EC_I2C`, `1.8 V` I²C-target on `U3` @ `0x38`):**

| Opcode | Name | Direction | Payload / Effect |
| :---: | :--- | :---: | :--- |
| `0x01` | `GET_SWITCH_STATE` | Read | Exact physical hardware states of `SW1`–`SW5` (bitmask `0..4`: `cell`/`wifi_bt`/`mic`/`cam`/`gnss`) and `BTN_*` events |
| `0x02` | `GET_RAIL_TELEMETRY` | Read | `RS1`–`RS4` / `U27` (`0x48`), `U28` (`0x49`), `U30` (`0x4a`), `U31` (`0x4b`) (`INA232`) voltage, current, and mW readings |
| `0x03` | `GET_BATTERY_PD` | Read | `U6` (`BQ25890`) charge/JEITA/fault status + `U7` (`FUSB302B` @ `0x22`) USB-PD contract |
| `0x04` | `GET_BOOT_STATUS` | Read | Active slot (`A`/`B`), remaining `try` count, `TROPIC01` verification result & measurement digest |
| `0x05` | `ACK_BOOT_OK` | Write | Marks active slot healthy and disarms `U3`'s 60 s rollback watchdog |
| `0x06` | `GET_WAKE_REASON` | Read (read-to-clear) | Returns latched bitmask of trigger(s) that asserted `EC_AP_INT_N` and **atomically clears** latched wake bits on read |
| `0x07` | `SET_RTC_ALARM` | Write | Programs wake alarm on `U3` `XTAL_32K` RTC |
| `0x08` | `SET_CHARGE_LIMIT_CONSERVATIVE` | Write | Optional user charge-cap tightening (e.g., 80% / slower current); **cannot exceed** `BQ25890` JEITA/OVP hardware ceilings |
| `0x09` | `RELEASE_NOR_TO_EC` *(Rev B `M4`)* | Write | Sent by EC-verified `initramfs` (after disabling/unbinding Linux FSPI) before `switch_root`; `U3` reclaims `U43` to `A`-side (`PB3=0`), revoking Linux SPI access and arming the `<= 34.5 ns` `U55`/`U56`/`U53`/`U18` `FSPI_CS0N` warm-reset trap |
| `0x0A` | `REQUEST_UPDATER_MODE` *(Rev B `M4`)* | Write | Requests a single `240 s` EC-attested `recovery` Updater Mode boot for staged signed NOR OTA (`U3` pulls `PB0=0` BEFORE AP resets, refuses latched `AU34` trap faults, runs common `boot_entry_recover_and_relock()` [fail-closed `REFUSED_BOOT_ENTRY_SR_RECOVERY_FAILED`], verifies `boot_idb` + immutable `recovery` vs `MC1`, and enforces the 5-part updater safe reset policy while `PB3=1`) |
| `0x0B` | `FINISH_UPDATER_REBOOT` *(Rev B `M4`)* | Write | Sent by attested `recovery` on completion; `U3` drops `PB0=0`, reclaims `U43`, relocks `BP`, waits `tW <= 30 ms` & `tSHWL >= 100 ns` after `/CS` rising before `PC2=LOW`, verifies SR-1/2/3 readback, and re-verifies `U24` vs `TROPIC01` |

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

- **Why a mux + `3+1` isolator + local oscillator:** `ES8316` (`U8`) provides a single digital `I2S/PCM` port (`SCLK`/`LRCK`/`DSDIN`/`ASDOUT`), while `EG25-G` (`U4`) exposes a separate `1.8 V` PCM voice port (`MiniPCIe` pins `45/47/49/51`).
  1. `U4` PCM routes through **`U44` (`TXU0304PWR`)**, an `Ioff`-rated `3+1` fixed-direction voltage translator/isolator (already in the Rev A.2 BOM as `U11`/`U20`), with **`U44.OE` gated by `SW1` (`KILL_SW_CELL`)** plus an external `10 kΩ` pull-down (Hi-Z off-state, zero parasitic back-powering when `SW1` is killed).
  2. **Clock-master directionality (`3` forward + `1` reverse):** `U8` (`ES8316`, clocked by `Y3` `12.288 MHz` local oscillator enabled by `U3.PB8` `EC_AUD_MCLK_EN`) operates as PCM clock master, driving `BB_PCM_CLK` (`U44.A1 → B1Y`), `BB_PCM_SYNC` (`U44.A2 → B2Y`), and `BB_PCM_DIN` (`U44.A3 → B3Y`, codec TX → modem RX). `U4` (`EG25-G` slave, `MiniPCIe` pins `45/47/49/51`) drives `BB_PCM_DOUT` (`U44.B4 → A4Y`, modem TX → codec RX).
  3. A `1.8 V` **`2:1` `TMUX1574PWR` mux (`U45`)** switches `U8`'s digital audio port (`D`-side: `D1=SCLK`, `D2=LRCK`, `D3=DSDIN` codec RX input, `D4=ASDOUT` codec TX output) between **`A`-side (`SEL=0` default via external `10 kΩ` PD on `U3.PB5`) = `U1` `I2S0`** (`S1A=U1.M42 SCLK`, `S2A=U1.P39 LRCK`, `S3A=U1.P41 I2S0_SDO0` → `D3`, `S4A=U1.N42 I2S0_SDI0` ← `D4`, normal OS media/audio) and **`B`-side (`SEL=1`) = `U44` `EG25-G` PCM** (`S1B=U44.A1 BB_PCM_CLK`, `S2B=U44.A2 BB_PCM_SYNC`, `S3B=U44.A4Y BB_PCM_DOUT` modem TX → `D3` `U8.DSDIN`, `S4B=U44.A3 BB_PCM_DIN` modem RX ← `D4` `U8.ASDOUT`, active voice call), preserving strictly one driver per net in both modes.
  4. A dedicated low-power **`12.288 MHz` local codec oscillator (`Y3`, `OE` driven by `U3.PB8` `EC_AUD_MCLK_EN`)** clocks `U8` independently of `U1`, keeping voice calls uninterrupted when `RK3588S` enters `mem` suspend.
  5. A **`SW1`-and-`U9.PG`-isolated modem `WAKE_ON_WAN#` (`RI`)** wake wire (Schmitt `U49` `SN74LVC1G97DBVR` + `U54` `TPS3808G15DBVR` `>= 180 ms` `Tpr` with `MR_N` pin 3 ← `U49.Y` → Schmitt `U50` `SN74LVC1G98DBVR` NAND → `U46` `SN74LVC1G32DBVR` positive-OR gate → `U3.PC5` `WKUP5`, active-LOW; see [ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)) alerts `U3` → `EC_AP_INT_N` on incoming calls/SMS during standby while holding `PC5=1` (HIGH) with zero `1→0` (`<= 28.8 ns @ 85 °C`) and zero `0→1` (`>= 180 ms`) hardware glitches on `SW1=OFF`, `U9` fault, short PG glitches, or `Tpr` startup.
  6. `SW3` (`U12`/`U19`) remains upstream of `U8.LIN1`, so flipping the microphone kill switch still physically severs voice-call mic audio.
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
3. **`U24` (`W25Q256JWEIM`) EC-verified SPI mux (`U43` `TMUX1574PWR`), `U3.PC2` `/WP`, boot-entry relock, runtime `U43` reclaim (`0x09`) & pure-hardware `FSPI_CS0N` `CLR_N` trap (`U55`/`U56`/`U53`/`U18`):** `1.8 V` 4-channel break-before-make SPI mux (`A`-side `S1A–S4A` = `U3` `SPI3` at `SEL=0` default via `10 kΩ` PD on `PB3`, reclaimed before `switch_root` via `0x09` with Linux FSPI disabled/unbound; `B`-side `S1B–S4B` = `U1` `FSPI_M2` `CS0N`/`CLK`/`D0`/`D1` at `SEL=1`; `EN_N` on `PB4` with `10 kΩ` PU Hi-Z at reset; **`U24.3` `/WP` driven fail-closed LOW by `U3.PC2` + `10 kΩ` PD** with `W25Q256JWEIM` `QE=0` default, `HOLD_N` tied HIGH to `1V8_AON` via `10 kΩ` PU, `U1` `AT38`/`AT40` reserved for Phase 6 Quad SPI), **`U55` (`SN74LVC1G32DBVR`) + `U56` (`SN74LVC1G08DBVR`) + `U53` (`SN74LVC1G74DCUR`, `CLK = U3.PB9`) + `U18` (`SN74LVC1G08DBVR`)** latching `AP_NPOR=LOW` in `<= 34.5 ns` (`27.3 ns` to `U53.Q` / `PMIC_RESETB` @ `1.8 V, 15 pF, -40..+85 °C`) pure hardware even in `STOP2` across all `6` reset vectors in Window 3 (`PB3=0`, `AU34` trap armed; while `PB3=1` in Windows 1–2 leaves the `AU34` trap unarmed and Window 2 enforces the 5-part updater safe reset policy [`D15`: `panic=0`, AP WDT disabled, mandatory SoC `TSADC` `hw-tshut-mode = <0>` CRU since `U1.AC39`/`W41` are unwired — bounded by `240 s` EC WDT + full `U24` re-verify, while RK806S-5 PMIC-internal die `TSHUT` independently drives `PMIC_RESETB -> U56 -> U53 -> U18` in `<= 27.3 ns` even while `PB3=1`]), plus `U3.PC4` (`EXTI4`) and BL31 `CRU_GLB_RST_CON` (`0x0C10`, WDT bits `11/6` & TSADC bits `0/1` per TRM pp. 202–203).
4. **`AP_EC_I2C` + `EC_AP_INT_N`:** `3`-wire `1.8 V` telemetry, wake, and boot-health bus (`U1` ↔ `U3`).
5. **Voice audio & local clock:** `U1` `I2S0` (`U45` `A`-side `S1A–S4A`, `SEL=0` default) ↔ `U8` `ES8316` (`U45` `D`-side `D1=SCLK`/`D2=LRCK`/`D3=DSDIN`/`D4=ASDOUT`) + `U44` (`TXU0304PWR` `3+1` `Ioff` isolator, `SW1`-gated `OE` + `10 kΩ` PD, `U8` master `A1/A2/A3 → B1Y/B2Y/B3Y`, `U4` slave `B4 → A4Y`) ↔ `U45` (`TMUX1574PWR` `B`-side, `SEL=1`: `S1B=U44.A1 CLK`, `S2B=U44.A2 SYNC`, `S3B=U44.A4Y BB_PCM_DOUT` → `D3` `U8.DSDIN`, `S4B=U44.A3 BB_PCM_DIN` ← `D4` `U8.ASDOUT`) + dedicated low-power `12.288 MHz` `ES8316` oscillator (`Y3`, `OE` on `U3.PB8`). (`SW3` `U12`/`U19` stays upstream of `U8.LIN1`.)
6. **Modem wake-on-ring:** `SW1`-isolated `EG25-G` `RI` line routed to `U3` wake GPIO.

*(Parallel verifier task tracked as `FU-026`: extend `sec-arch-mcp` to assert `SW1` isolation on baseband PCM and `RI`, and break-before-make ownership on the `U24` EC-verify SPI mux.)*

**Phase 5 Fab-Wait Parallel Track (runs while PCBs are manufactured):**
- Generate `RK3588S` `.dts`/`.dtsi` + Zephyr `STM32U575` board overlay via `fw-hil-mcp`.
- Virtual-boot Zephyr EC (`Renode`) with simulated `ec_i2c1` (`>= 100 ns` hold), `AP_EC_I2C` host commands, `U24` verify failure/fallback, and 60 s rollback watchdog.
- Build and virtual-boot `postmarketOS` A/B `dm-verity` image + `U-Boot` FIT verification flow in `QEMU`.
