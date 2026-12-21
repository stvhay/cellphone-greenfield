# ADR 0006: v1 Silicon Selection, Staged Open RoT Plan, and `B0–B4` Blob Severity Policy

- **Status:** Accepted *(AP selection superseded by [ADR 0007](0007-rk3588s-v1-target-and-imx95-watchlist.md); `EG25-G`, staged RoT, `STM32U575` EC, and `B0–B4` disclosure ladder remain active)*
- **Date:** `2026-12-20`
- **Deciders:** Project owner (explicit approval following Phase 0 live shootout)
- **References:** [Phase 0 Live Silicon & RoT Shootout](../reports/2026-12-20-phase0-soc-and-rot-shootout.md), [ADR 0001](0001-v1-reference-baseline.md), [ADR 0004](0004-epf-unification-and-contract-bridge.md), [CONTRACT.md](../../CONTRACT.md)

## Context

The Phase 0 live DigiKey API v4 + upstream Linux/`libcamera`/`linux-firmware`/`u-boot`/`zephyr` audit (`2026-12-21T02:40:15Z`, `12` validated `PartRecord` snapshots in [`examples/phase0-sourcing/`](../../examples/phase0-sourcing/)) revealed three concrete hardware realities:

1. **Application Processor supply & openness:** Only **NXP i.MX8M Plus** combines deep bare-IC Western direct stock (`1,331` `MIMX8ML8CVNKZAB`, `2,840` across 4 active SKUs), public NXP documentation, `15×15 mm` 548-LFBGA packaging, mainline Linux `imx8mp.dtsi`, `libcamera` (`imx8-isi` / `softisp`), mainline `u-boot` (`imx8mp_evk_defconfig`), and a **zero-blob open GPU (`etnaviv` / Mesa)**.
2. **Boot-time blob reality:** Every candidate ARM64 SoC family (NXP i.MX8MP/i.MX95, Rockchip RK3588S/RK3566, TI AM62P/AM67A) ships at least one closed boot-time binary not present in `linux-firmware/WHENCE` (`lpddr4_pmu_train_*`, `rkbin` DDR TPL, or `TIFS/SYSFW`/`ELE`). Silently flipping `application_processor` to `O2` would weaken the openness gate and hide closed runtime blobs (e.g., GPU/NPU/ISP/system-controller firmware).
3. **Discrete Open RoT supply cliff & cellular EOL:** Neither **OpenTitan Earl Grey** nor bare **Tropic Square TROPIC01 QFN-32** has shelf-purchasable loose IC stock on DigiKey, whereas **`MIKROE-6559`** (Secure Tropic Click with TROPIC01) has `49` units in direct stock at `$19.00`. Meanwhile, **`u-blox LARA-R6001D`** is `obsolete` on DigiKey, while **Quectel `EG25-G`** (`EG25GGB-MINIPCIE`, `EG25GGC-128-SGNS`) is active and stocked (`1,908` MiniPCIe / `500–634` LGA).

## Decision

### 1. v1 Silicon & Subsystem Selection

- **Primary v1 AP:** **NXP i.MX8M Plus** (`MIMX8ML8CVNKZAB` / `MIMX8ML8DVNLZ*`, `548-LFBGA 15×15 mm`). Keep **NXP i.MX95** on the v1.5/v2 watchlist pending upstream mainline `neoisp` merge (absent from `torvalds/linux @ 87b69755`).
- **Cellular Baseband Reference:** Replace obsolete `u-blox LARA-R6001D` with **Quectel `EG25-G`** (`EG25GGB-MINIPCIE` for Phase 4a bring-up devboard; `EG25GGC-128-SGNS` LGA for Phase 4b EVT1), wired via USB-only (zero AP DMA), `O2` isolated behind hardware boundaries and physical Cellular kill switch.
- **Staged Discrete Open RoT Plan:**
  - **Phase 4a (6L Bring-Up DevBoard):** Include a **mikroBUS socket** populated with stocked **`MIKROE-6559`** (TROPIC01 Click, `$19.00`) **plus** a `1.8 V` SPI expansion header for **OpenTitan Earl Grey** FPGA/breakout (CW310/CW340), behind a shared SPI + `AP_RST_L` hardware boundary.
  - **Phase 4b (8–10L HDI EVT1):** Primary target bare **`TROPIC01 QFN-32`** (`O0/O1`, public datasheet, SystemVerilog RTL, FW, and `libtropic`) via direct vendor allocation (`FU-007`); secondary **OpenTitan Earl Grey** via zeroRISC / Nuvoton direct engagement. **Prohibit** silent fallback to closed `SLB9672` (`O2/O3`) without a dedicated waiver ADR.
- **Zephyr EC Reference:** **STM32U575** primary (`3,740` stock; track 52-week factory lead time). Retain **`NRF54L15`** (lowest standby µA) and **`RP2350A`** (`$0.99`, `5,700` stock) for Phase 1 power/BOM trades.

### 2. Structured Blob Identification & Five-Level Severity Ladder (`B0–B4`)

Rather than weakening `max_openness_tier.application_processor` from `"O1"` to `"O2"`, every binary blob in `ComponentTruth.openness.blobs[]` carries optional structured identification fields (`severity`, `execution_stage`, `target_unit`, `dma_capable`, `sha256`, `license_spdx`, `source_url`) classified on a deterministic five-level ladder:

| Severity | Definition | Execution Stage / Privilege | Example | Core v1 Silicon (`AP`/`RoT`/`EC`) | Isolated Peripherals (`Baseband`/`Wi-Fi`/`GNSS`) |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **`B0`** | No binary blob (or reproducibly built from public source) | Any | `etnaviv` / Mesa, Zephyr EC firmware | Allowed | Allowed |
| **`B1`** | Boot-only static PHY/calibration binary executing once during early boot on an isolated PHY uC; zero runtime OS/network presence; `dma_capable: false` | `boot_init_once` | NXP `lpddr4_pmu_train_1d_2d.bin` (Synopsys DDR PHY uC) | **Allowed only via explicit `allowed_blob_exceptions[]` citing an ADR — ALWAYS surfaced as a warning + `facts.blob_disclosures[]`** | Allowed |
| **`B2`** | Redistributable signed peripheral runtime firmware behind hardware boundaries + physical kill switch | `runtime_isolated_coprocessor` | Quectel `EG25-G` modem FW, Wi-Fi/BT FW in `WHENCE` | **Blocked** (exit `3`) | Allowed when `redistributable: true` & role `<= O2` |
| **`B3`** | Host-privileged, DMA-capable, system-controller (`TIFS`/`SYSFW`, `ELE`/`SCMI`), or runtime GPU/ISP firmware | `runtime_host_privileged` or `dma_capable: true` | `mali_csffw.bin`, `rogue_*.fw`, `TIFS`/`SYSFW` | **Blocked** (`BLOB_POLICY_VIOLATION`, exit `3`) | **Blocked** unless explicitly waived |
| **`B4`** | NDA-locked, opaque, or unauditable black-box blob (`O3`/`O4`) | Any / `unknown` | Closed vendor BSP blob, NDA SDK | **Unconditionally blocked** (exit `3`) | **Unconditionally blocked** (exit `3`) |

### 3. Mandatory Surfacing & Non-Silent Exception Rules

- `examples/phone-v1.budget.json` retains `max_openness_tier.application_processor: "O1"` and records a single explicit exception inside `security_policy.allowed_blob_exceptions[]`:
  - `role: "application_processor"`, `blob_name_pattern: "lpddr4_pmu_train*"`, `max_severity: "B1"`, `allow_non_redistributable_eula: true`, `adr_ref: "ADR-0006"`.
- `scripts/validate_schemas.py` rejects any `allowed_blob_exceptions[]` entry granting `max_severity > B1` to core roles (`application_processor`, `root_of_trust`, `embedded_controller`) or omitting `adr_ref`.
- `sec-arch-mcp` **enforces and surfaces** every blob:
  - A valid core `B1` exception passes (`ok: true`, exit `0`) **only** when `severity` is explicit and `<= B1`, `execution_stage == "boot_init_once"`, `dma_capable != true`, and redistribution/EULA matches — **and always emits a `Severity::Warning` diagnostic** naming the MPN, blob, severity, execution stage, target unit, `adr_ref`, and justification, plus a structured entry in `facts.blob_disclosures[]`.
  - Any missing exception, missing explicit severity on a core blob, `dma_capable: true`, non-`boot_init_once` stage, or `severity >= B2` on core silicon fails deterministically with `BLOB_POLICY_VIOLATION` (exit `3`).
  - Zero-blob clean evaluations (`sample-component-truth.json`) omit `facts.blob_disclosures` to preserve strict silent-when-clean envelopes.

## Consequences

- Phase 1/2/4a authoring unlocks immediately on **i.MX8M Plus** + **`EG25-G`** + **`MIKROE-6559`** with zero blind spots around the single boot-time DDR PHY blob.
- Agents, reviewers, and CI cannot silently smuggle `B2`/`B3`/`B4` or DMA-capable blobs onto core silicon under an `"O1"` or `"O2"` label.
- Direct bare-IC allocation for `TROPIC01 QFN-32` / OpenTitan Earl Grey remains explicitly tracked as `FU-007` ahead of Phase 4b freeze.
