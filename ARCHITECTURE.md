# System Architecture & v1 Reference Phone Baseline

This document defines the closed-loop agentic pipeline, the **locked v1 reference smartphone architecture** (mainline-friendly open SoC + pre-certified isolated baseband), the security threat model, the silicon openness policy (`O0–O4`), and the build-vs-wrap solver split.

---

## 1. Closed-Loop Agentic Architecture

```mermaid
flowchart TD
  ORCH["phone-orch (phone-budget.json & System Deltas)"]
  EPF["electronics-part-finder / epf (part-record.json + component-truth.json)"]
  EDA["sculta-eda (electrical-intent.json + .kicad_pcb)"]
  MCAD["sculta 3D (mechanical-contract.json + .step/.glb)"]
  EE["ee-verify-mcp (Power DAG / SPICE / SI / PDN)"]
  SEC["sec-arch-mcp (DMA / Kill-Switch / RoT / Blobs)"]
  FW["fw-hil-mcp (Pinmux / .dts / Zephyr EC / Renode)"]
  RF["rf-mcp (openEMS / Palace / scikit-rf / SAR)"]
  THM["thermal-mec-mcp (Elmer / CalculiX / RSS / FPC)"]
  DFM["dfm-compliance-mcp (HDI Rulepacks / Pre-Compliance)"]
  FAB["Fab + PCBA + CNC (External Physical Wait)"]
  LAB["lab-mcp (PSU / JTAG / sigrok / LibreVNA)"]

  ORCH -->|"Target specs & policy"| EPF
  EPF -->|"Verified pinouts, stock, sequencing, errata, O0-O4"| EDA
  EPF -->|"Pinmux / voltage / drivers"| FW
  ORCH -->|"Envelope & budgets"| MCAD
  EDA <-->|"mechanical-contract.json + .sculta-meta.json v1.0"| MCAD

  EDA --> EE
  EDA --> SEC
  EDA --> FW
  EDA --> RF
  EDA --> DFM
  MCAD --> RF
  MCAD --> THM
  EE -->|"Heat map per rail/IC"| THM

  EE -->|"verifier-report.json"| ORCH
  SEC -->|"verifier-report.json"| ORCH
  FW -->|"verifier-report.json"| ORCH
  RF -->|"verifier-report.json"| ORCH
  THM -->|"verifier-report.json"| ORCH
  DFM -->|"verifier-report.json"| ORCH

  DFM -->|"IPC-2581 / ODB++ / BOM / CPL"| FAB
  MCAD -->|"STEP / CNC"| FAB
  FAB -->|"EVT1 Hardware"| LAB
  LAB -->|"Measured rails & VNA S11"| ORCH
```

Every loop iteration emits compact `verifier-report.json` deltas compatible with `sculta-lint::LintReport`. Layer 1 failures block downstream tape-out and roll back the offending synthesis step atomically.

---

## 2. Locked v1 Reference Phone Hardware Baseline

### 2.1 Why Mainline-Friendly Open SoC (and What Is Deferred)

- **Selected for v1:** Mainline-friendly industrial/embedded ARM64 SoCs with **public TRMs, zero-NDA datasheets, open Linux DRM/V4L2/ISP/PMIC drivers, and multi-distributor stock**.
- **Excluded from v1:** Flagship Qualcomm Snapdragon / MediaTek Dimensity silicon (unobtainable SDKs, NDA-gated pinouts/errata, massive signed firmware walls, BGA-0.35 mm PoP packaging requiring high-volume fab minimums).
- **Tracked for v2:** Open RISC-V application processors once mobile-class suspend power, mainline GPU/ISP support, and camera/display ecosystem maturity satisfy `REQ-PWR-*` and `REQ-SYS-*`.

### 2.2 Selected v1 Silicon & Candidate Rubric (Locked by [ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md))

Initially scored against DigiKey API v4 in Phase 0 ([report](docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md)) and updated by **[ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)** after confirming live LCSC/JLCPCB bare-IC stock and prioritizing 16 GB RAM + local AI, **Rockchip RK3588S** is the primary v1 AP, with **NXP i.MX95** tracked as the #1 open-BSP/LTS strategic watchlist:

| Candidate Family | Strengths | Key Risks / Trade-Offs | Mainline / Openness Notes |
| :--- | :--- | :--- | :--- |
| **Rockchip RK3588S** *(v1 Primary, ADR 0007)* | Live bare-IC stock on LCSC/JLCPCB (`C7422743`, ~90 units, `~$52–$54` SMT), **16 GB+ LPDDR4X/5**, `4×A76+4×A55`, **6 TOPS NPU** (`rocket`), mainline `panthor` GPU, `rkcif`/`rkisp1`/`libcamera`, TF-A `BL31` | Single-channel Shenzhen/JLCPCB sourcing; community-mirrored TRMs; denser `17×17 mm` 1,253-ball `0.4 mm` BGA (`10L 2+N+2` HDI) | `O1` runtime + explicit disclosed **`B1`** `rk3588_ddr_*` + redistributable **`B2`** `mali_csffw*` exceptions (`ADR-0007`) |
| **NXP i.MX95** *(#1 Watchlist / v1.5–v2 Alternate)* | Strong reputation for **official open mainline BSPs, public TRMs, Western direct stock** (`630+` `MIMX9596*`, `3,267` across top 6 SKUs), **10–15 yr industrial LTS**, 16 GB LPDDR5, `15×15 mm` 548-FCBGA | Mainline `neoisp` not yet merged in `torvalds/linux @ 87b69755`; `ELE` / `SCMI` firmware auditability still maturing | Tracked closely for pivot/v2 once `neoisp` lands mainline |
| **NXP i.MX8M Plus** *(Minimal-Blob Fallback)* | Deep DigiKey bare-IC stock (`1,331` `MIMX8ML8CVNKZAB`, `2,840` across 4 SKUs), public TRM/DS, `15×15 mm` 548-LFBGA, zero runtime GPU blob (`etnaviv`) | Caps at **8 GB LPDDR4** (32-bit bus) and `4×A53` cores; limited local AI headroom | `O1` runtime + boot-only `B1` `lpddr4_pmu_train*` (`ADR-0006`) |
| **TI AM62P / AM67A** *(Secondary Watchlist)* | Exhaustive public TRMs, industrial lifecycle, `ti_sci.c` + `pvr_drv.c` | **0 live bare-IC stock** on DigiKey; larger `17×17`/`18×18 mm` packages; closed `TIFS`/`SYSFW` (`B3`) | Deferred unless direct stock & `B3` system-controller policy revisited |

### 2.3 Subsystem Baseline

| Subsystem | v1 Choice | Key Architectural Constraints |
| :--- | :--- | :--- |
| **Cellular Baseband** | Pre-certified discrete `O2` module ([ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)): **Phase 4 Rev B** uses **`M.2 Key-B 3052`** (`Quectel RM520N-GL` full Sub-6 5G SA+NSA `4×4 MIMO` or `RM255C-GL` 5G SA RedCap, drop-in ready for 2027–2028 Rel-19 Sub-6 modules); frozen Rev A.2 archive retains `EG25GGB-MINIPCIE` (per [ADR 0006](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md)). Phase 6 EVT1 selects Sub-6 5G vs. RedCap after Phase 5 bench thermal/power/VoNR tests. | **Zero direct AP DMA:** `USB 3.0` (`5 Gbps`, `USB30_HOST2`) + `USB 2.0` (`USB20_HOST0`), `SW1`-gated `Ioff` Hi-Z switches, dedicated `3.7 V` load-switched rail, on-module MHF4 coax feeds, isolated `1.8 V` PCM audio (`U44`/`U45`) and `RI` wake (`U46`) |
| **Hardware Root of Trust (RoT)** | Staged open RoT ([ADR 0006](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md)): **Phase 4** mikroBUS **`MIKROE-6559`** (TROPIC01, `49` live stock) + SPI OpenTitan FPGA header; **Phase 6** bare **`TROPIC01 QFN-32`** (`FU-007`) or OpenTitan Earl Grey (zeroRISC/Nuvoton) | Hardware-rooted measured boot, anti-rollback counters, keystore & TRNG; SPI/I2C bus buried on inner layers between ground planes (`SENSITIVE_TRACE_EXPOSED`); no silent fallback to closed `SLB9672` |
| **Embedded Controller (EC)** | Open-firmware **Zephyr EC** MCU: **`STM32U575`** primary (watch 52-wk lead), **`NRF54L15`** / **`RP2350A`** trade candidates | Owns power-button & sequencing DAG, USB-PD 3.1 policy supervision, battery NTC/JEITA cutoff, watchdog recovery, and read-only kill-switch state telemetry; never bypassable by compromised AP OS |
| **Hardware Kill Switches (×5)** | Physical slide/DIP switches: **Cellular**, **Wi-Fi/BT**, **Microphone**, **Camera**, **GNSS** | Each cuts power via load switch **and** isolates I2C/UART/GPIO/MIPI/USB signal paths using active-off high-Z bus switches/buffers so ESD clamp diodes **cannot back-power** the killed IC or hang shared buses |
| **Display & Touch** | 6.1–6.5" mainline-DRM MIPI DSI OLED or LTPS LCD + open-driver touch controller | Init sequence must be documented and mainline-verified (`DRIVER_MISSING_MAINLINE`) |
| **Battery & Charging** | ≥4,200 mAh (target 4,500 mAh) user-replaceable Li-Po pack with dual-tier protection (primary fuel-gauge/protector + independent secondary OVP/OCP/thermal cutoff + NTC/JEITA) | USB-C PD 3.1 EPR-safe input clamped at sink (`PD_SINK_UNPROTECTED`), max 45°C charging cell ceiling |
| **Mainboard Stackup** | **Phase 4:** `8L 1+N+1` HDI bring-up carrier devboard (`150 × 100 × 1.60 mm`, laser `VIPPO`, [ADR 0008](docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)). **Phase 6:** `10L 2+N+2` HDI pocket EVT1 board (blind/buried microvias, VIPPO for `RK3588S` 0.4 mm 1,253-ball BGA) | Reference-plane continuity enforced across all GHz buses (LPDDR4X/5, UFS/eMMC, MIPI DSI/CSI-2, USB 3.x) |
| **Enclosure & Mechanics** | `152.0 × 73.0 × ≤9.8 mm` repairable candybar; CNC 6061-T6 aluminum midframe with RF antenna slits + RF-transparent back cover (glass/composite) + captive Torx fasteners | Zero glue-sealed battery; service order verified by `thermal-mec-mcp` (`ASSEMBLY_UNREACHABLE`); target mass ≤215 g |

---

## 3. Hardware Security Threat Model

| Adversary / Threat | Attack Vector | Hardware Mitigation | Automated `sec-arch-mcp` Check |
| :--- | :--- | :--- | :--- |
| **Compromised Cellular Baseband** | Rogue modem exploits DMA over PCIe or injects audio/power glitches | USB-only (or IOMMU-gated PCIe) link, independent load-switched rail, audio mux isolation, physical Cellular kill switch | `BASEBAND_DMA_EXPOSED`, `KILLSWITCH_BACKPOWER_PATH`, `KILLSWITCH_BUS_HANG` |
| **Malicious OS / Persistence** | Compromised AP overwrites bootloader or bypasses privacy indicators | Discrete open RoT (`O0–O1`) verifies bootloader/anti-rollback; physical kill switches act purely in hardware outside OS control | `ROT_BOOTCHAIN_BROKEN`, `BLOB_POLICY_VIOLATION` |
| **Evil-Maid / Physical Tamper** | Attacker probes exposed UART/JTAG/SPI boot flash or injects keys | Production debug fuse/disable gate, buried inner-layer RoT/boot-flash traces, no exposed production probe pads on sensitive nets | `DEBUG_PORT_UNFUSED`, `SENSITIVE_TRACE_EXPOSED` |
| **Hostile USB-C Host / Charger** | Overvoltage injection, BadUSB HID/DMA attack, PD negotiation fault | VBUS OVP/OCP/TVS clamp, CC ESD diodes, switchable data-line isolation gate (charge-only mode) controlled by EC/physical switch | `USB_BADUSB_UNPROTECTED`, `PD_SINK_UNPROTECTED` |
| **Supply-Chain / Counterfeit Silicon** | Silent substitution, unmitigated errata, unverified pinout/blob | Hash-locked `part-record` + `component-truth` provenance, multi-distributor sourcing, errata gate, openness ceiling | `PINOUT_UNVERIFIED`, `ERRATA_UNMITIGATED`, `SILICON_NDA_LOCKED`, `SINGLE_SOURCE_CRITICAL` |

---

## 4. Five-Tier Silicon Openness Policy (`O0–O4`)

| Tier | Definition | v1 Allowance |
| :---: | :--- | :--- |
| **`O0`** | Fully open RTL, documentation, schematics, and open-source firmware/boot chain | Preferred across all domains |
| **`O1`** | Open documentation/TRM, zero-NDA specs, and open-source drivers/boot firmware (e.g., mainline Linux, U-Boot, Zephyr) | Required floor for **AP boot/OS**, **Embedded Controller**, and **Root of Trust** |
| **`O2`** | Public datasheet/interface docs with **redistributable signed binary firmware blobs** (e.g., cellular baseband, Wi-Fi/BT radio, GPU/VPU microcode) | Permitted **only** for isolated peripherals behind hardware boundaries + kill switches (Baseband, Wi-Fi/BT, GNSS) |
| **`O3`** | Closed/NDA-only documentation or unobtainable proprietary SDK/drivers | **Blocked (`BLOB_POLICY_VIOLATION` / `SILICON_NDA_LOCKED`)** |
| **`O4`** | Opaque black-box silicon with undocumented control plane or non-redistributable mandatory blobs | **Blocked (`BLOB_POLICY_VIOLATION`)** |

### 4.1 Blob Identification & Severity Ladder (`B0–B4`, [ADR 0006](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md))

Every binary blob in `ComponentTruth.openness.blobs[]` carries optional identification metadata (`severity`, `execution_stage`, `target_unit`, `dma_capable`, `sha256`, `license_spdx`, `source_url`): **`B0`** (no blob / open source), **`B1`** (boot-only static PHY/DDR init, `boot_init_once`, `dma_capable: false` — allowed on core silicon only via explicit ADR-cited `allowed_blob_exceptions[]` and always surfaced as warning + `facts.blob_disclosures[]`), **`B2`** (redistributable signed isolated-coprocessor/peripheral runtime firmware — allowed on isolated peripherals behind kill switches, and on `application_processor` only via explicit ADR-cited exception requiring `redistributable: true`, `runtime_isolated_coprocessor`, `dma_capable: false`, and mandatory warning surfacing per [ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)), **`B3`** (host-privileged, DMA-capable, `TIFS`/`SYSFW`/`ELE`, or non-redistributable runtime firmware — blocked), and **`B4`** (NDA/opaque black-box — unconditionally blocked).

---

## 5. Build vs. Wrap Solver Strategy

Following `sculta`'s 80/20 principle, build **thin, fast, pure-Rust graph/policy verifiers** where semantics matter, and **wrap proven open-source physics kernels** where re-implementing PDE/FEM solvers would waste effort:

| Layer | Build Custom (Pure Rust / `sculta-core` MCP) | Wrap Open-Source External Kernel / Tool |
| :--- | :--- | :--- |
| **Sourcing & Truth** | Unified `electronics-part-finder` (`epf`) normalized cache, citation/pin/openness schema & validator ([ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md)) | Vendor BSDL/IBIS/pinmux CSV parsers, PDF table extractors, mainline kernel driver index |
| **ECAD / MCAD** | `Sculta-EDA` semantic IR, ERC, 2.5D placement, physics-proxy lints, `mechanical-contract` bridge | `kicad-cli` (oracle ERC/DRC, local), Specctra/Freerouting (`3A.1` seam, remote solver container), upstream 3D `sculta` (local) |
| **Electrical / SI / PI** | Power-tree DAG, sequencing cycle/delay solver, Li-Ion safety checker, HDI rulepack linter | `ngspice` (local) / `Xyce` (remote solver container), 2D BEM/field solver (stackup $Z_0$), static DC IR-drop |
| **RF / Antenna / SAR** | Coexistence/harmonic desense matrix, antenna keepout checker, compact invariant extractor | `openEMS` or `Palace` (remote `x86_64` Linux Docker host via `CG_SOLVER_HOST`, SSH `docker run --rm`, [ADR 0005](docs/adr/0005-remote-solver-execution.md)), `scikit-rf` (`.s2p` pi/T matching networks) |
| **Thermal / Mechanical** | Z-stackup RSS tolerance solver, FPC bend-radius & assembly-order checker | `Elmer` / `CalculiX` (remote `x86_64` Linux Docker host via `CG_SOLVER_HOST`, SSH `docker run --rm`, [ADR 0005](docs/adr/0005-remote-solver-execution.md)) |
| **Security** | Trust-domain/DMA reachability graph, kill-switch back-powering/bus-hang proof, trace-exposure linter | OpenTitan / Caliptra reference specs & boot-flow models |
| **Firmware & Lab** | Pinmux/I/O-bank SAT solver, netlist-to-`.dts`/Zephyr-EC codegen, bus-address collision check | `dtc` / `QEMU` (local), `Renode` (remote solver container), `probe-rs` / OpenOCD, `sigrok`, `LibreVNA` / `NanoVNA` |
