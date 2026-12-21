# ADR 0007: Target Rockchip RK3588S for v1 AP with NXP i.MX95 Open-BSP/LTS Watchlist

- **Status:** Accepted *(supersedes ADR 0006 §1 AP selection; retains ADR 0006's `EG25-G` baseband, staged `MIKROE-6559` → `TROPIC01`/OpenTitan RoT plan, `STM32U575` EC, and `B0–B4` severity disclosure ladder)*
- **Date:** `2026-12-20`
- **Deciders:** Project owner (explicit target pivot after confirming bare-IC LCSC/JLCPCB stock and 16 GB RAM / local AI goals)
- **References:** [ADR 0006](0006-v1-silicon-selection-and-blob-severity-policy.md), [ADR 0001](0001-v1-reference-baseline.md), [Phase 0 Live Silicon & RoT Shootout](../reports/2026-12-20-phase0-soc-and-rot-shootout.md), [CONTRACT.md](../../CONTRACT.md)

## Context

Two facts changed after [ADR 0006](0006-v1-silicon-selection-and-blob-severity-policy.md) locked NXP i.MX8M Plus:

1. **RK3588S bare-IC supply exists outside DigiKey:** Our Phase 0 automated probe queried DigiKey API v4 only, showing `0` bare-IC stock for Rockchip. Direct catalog verification confirmed bare **Rockchip RK3588S** (`FCCSP-1253L 17×17 mm`, LCSC/JLCPCB **`C7422743`**) is stocked (~90 units, `~$54.46` @1 / `~$51.72` @30 as a JLCPCB Extended SMT assembly part, plus broad SoM availability).
2. **16 GB RAM & usable on-device AI:** NXP i.MX8M Plus caps at **8 GB LPDDR4** (32-bit bus) and `4× Cortex-A53` cores. Targeting **RK3588S** unlocks **16 GB LPDDR4X/LPDDR5** (64-bit bus, up to 32 GB), **`4× Cortex-A76 + 4× A55`** daily-driver compute, and a **6 TOPS INT8 NPU** (with open-source mainline **`rocket`** NPU driver + Mesa `teflon`), alongside mainline `panthor` GPU, `rkcif`/`rkisp1`/`libcamera`, mainline `u-boot`, and open TF-A `BL31` (`PLAT=rk3588`).
3. **Why keep NXP i.MX95 closely watched:** NXP maintains one of the strongest reputations in embedded silicon for **official open mainline BSPs, public reference manuals, Western multi-distributor stock** (`630+` live DigiKey direct stock / `3,267` across top 6 `MIMX95*` SKUs), and **10–15 year industrial longevity/LTS**, plus 16 GB LPDDR5 support in a `15×15 mm` 548-FCBGA package. It stays our #1 strategic alternate pending upstream mainline `neoisp` and `EdgeLock Enclave (ELE)` / `SCMI` firmware auditability.

## Decision

### 1. Updated v1 AP Selection & Strategic Watchlist

- **Primary v1 AP:** **Rockchip RK3588S** (`FCCSP-1253L 17×17 mm`, LCSC/JLCPCB `C7422743`).
- **#1 Watchlist / Strategic Alternate (v1.5/v2):** **NXP i.MX95** (`MIMX9596*` / `MIMX9556`, `548-FCBGA 15×15 mm`). Track upstream Linux `neoisp` merge status, `ELE`/`SCMI` firmware openness/disclosure, and long-term industrial LTS BSP cadence for a possible pivot or v2 platform.
- **Minimal-Blob Fallback:** **NXP i.MX8M Plus** (`MIMX8ML8*`, `1,331` DigiKey direct stock, zero-blob `etnaviv` GPU, 8 GB max RAM) remains documented as fallback if RK3588S single-channel LCSC sourcing, community-mirrored TRM provenance, or `0.4 mm` 1,253-ball HDI bring-up hits a blocker.
- **Unchanged from ADR 0006:** Quectel **`EG25-G`** isolated cellular baseband, staged **`MIKROE-6559`** → bare **`TROPIC01 QFN-32`** / OpenTitan Earl Grey RoT (`FU-007`), and **`STM32U575`** Zephyr EC (`NRF54L15`/`RP2350A` trade options).

### 2. Core AP Blob Exception Boundary (Zero Silent Blobs)

`examples/phone-v1.budget.json` retains `max_openness_tier.application_processor: "O1"` (zero-NDA, mainline kernel/U-Boot/TF-A/Mesa/`libcamera`/`rocket`) and replaces ADR 0006's `lpddr4_pmu_train*` exception with **two explicit, surfaced `ADR-0007` exceptions** for `application_processor`:

| Pattern | Max Severity | Execution Stage | Redistributable? | DMA? | Justification |
| :--- | :---: | :--- | :---: | :---: | :--- |
| `rk3588_ddr_*` | **`B1`** | `boot_init_once` | `true` (`rockchip-linux/rkbin`) | `false` | Static boot-only DDR TPL initialization executed once in SPL before TF-A/U-Boot; zero runtime OS presence |
| `mali_csffw*` | **`B2`** | `runtime_isolated_coprocessor` | **`true`** *(required — `linux-firmware/WHENCE` `LicenseRef-LICENCE.mali-csffw-vpu`)* | `false` | Redistributable signed Mali-G610 CSF MCU firmware isolated behind the GPU MMU under mainline `panthor` |

**Hard ceilings preserved:**
- `root_of_trust` and `embedded_controller` stay **strictly capped at `<= B1`** (`boot_init_once` only; `B2+` blocked even if an exception is declared).
- `application_processor` **`B2` exceptions require `redistributable: true`, `execution_stage: "runtime_isolated_coprocessor"`, and `dma_capable != true`** — non-redistributable `B2` blobs, `runtime_host_privileged` blobs, `dma_capable: true`, and all `B3`/`B4` blobs (`TIFS`/`SYSFW`, `ELE`, `QSEE`, NDA SDKs) remain **strictly blocked (`BLOB_POLICY_VIOLATION`, exit `3`)**.
- Every allowed `B1` or AP `B2` exception **always emits a `Severity::Warning` diagnostic plus a structured entry in `facts.blob_disclosures[]`**.

### 3. Mechanical & HDI Stackup Implications

- `RK3588S` (`17×17 mm`) fits inside the existing `28.0×28.0×1.35 mm` `ap_pmic_shield_can` keepout in [`cad/phone-v1-enclosure.sculta`](../../cad/phone-v1-enclosure.sculta).
- Phase 4b pocket EVT1 updates `fab_profile` in [`examples/phone-v1.budget.json`](../../examples/phone-v1.budget.json) to **`10-layer 2+N+2` HDI** (`0.8 mm` nominal PCB thickness preserved, keeping Z-stackup at `9.05 + 0.65 = 9.70 mm <= 9.80 mm`) to cleanly fan out the 1,253-ball `0.4 mm`-pitch `FCCSP-1253L` package.

## Consequences

- Phase 4a/4b architecture unlocks **16 GB RAM, `4×A76+4×A55` performance, and 6 TOPS local AI** on mainline Linux/U-Boot with zero-NDA open drivers (`panthor`, `rkisp1`, `rocket`, TF-A `BL31`).
- Trade-offs explicitly accepted and tracked (`FU-009`): single-channel JLCPCB/LCSC bare-IC sourcing (`C7422743`, ~90 units), weaker official vendor TRM portal (verify pinout/BSDL/pinmux provenance carefully before Phase 4a schematic freeze), and one redistributable `B2` GPU CSF MCU firmware blob (`mali_csffw.bin`).
- **NXP i.MX95** remains the primary long-term industrial alternate because of NXP's open-BSP, documentation, Western stock, and 10–15 year LTS track record.
