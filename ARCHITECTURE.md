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

### 2.2 Candidate SoC Selection Rubric (Scored Live by `electronics-part-finder` / `epf`)

Final part selection is **not hardcoded**—`phone-orch` scores these three families live using stock, price, errata, and mainline driver coverage:

| Candidate Family | Strengths | Key Risks / Trade-Offs | Mainline / Openness Notes |
| :--- | :--- | :--- | :--- |
| **NXP i.MX8M Plus / i.MX95** | Public TRM, strong industrial lifecycle, mature mainline Linux DRM/V4L2/libcamera pathways, low-power M7/M33 helper domains, multi-source DigiKey/Mouser availability | Larger package footprint and higher idle draw than flagship phone PoPs; camera/display bridge choices need careful MIPI DSI/CSI check | Very strong documentation openness (`O0–O1` boot/kernel stack; confirm GPU/VPU firmware redistribution terms) |
| **Rockchip RK3588S / RK3566** | Strong compute-per-watt & multimedia performance (especially RK3588S), active community mainline Linux work (Pine64 / Radxa / Collabora ecosystem), competitive BOM cost | Fast-changing stock/distributor parity outside Asian channels; certain ISP/VPU/NPU features lag vendor BSP in mainline; DRAM blob (`TPL`/`DDR init`) licensing must be checked | Requires live `epf` audit for `O1` vs `O2` DRAM/ATF blob status and full MIPI panel driver coverage |
| **TI AM62P / AM67A** | Exhaustive public TRMs, industrial reliability, long lifecycle guarantees, crisp power-sequencing docs, strong DigiKey/Mouser stock | Smaller smartphone community footprint; modem/camera/OLED reference integration needs more bespoke DTS/driver glue | Excellent documentation transparency; verify mainline GPU/ISP readiness against v1 camera/display targets |

### 2.3 Subsystem Baseline

| Subsystem | v1 Choice | Key Architectural Constraints |
| :--- | :--- | :--- |
| **Cellular Baseband** | Pre-certified discrete LTE/5G module (e.g., Quectel EG25-G / RM520N-GL or u-blox LARA-R6 class, M.2 or LGA) | **Zero direct AP DMA:** USB 2.0/3.0 primary interface (or IOMMU-gated PCIe only if verified by `sec-arch-mcp`), dedicated load-switched power rail, external MHF4 coax feeds, isolated audio routing (no shared un-gated analog path into mic/speaker when killed) |
| **Hardware Root of Trust (RoT)** | Discrete open RoT (**OpenTitan Earl Grey** or **Tropic01** auditable SE class) | Hardware-rooted measured boot, anti-rollback counters, keystore & TRNG; SPI/I2C bus buried on inner layers between ground planes (`SENSITIVE_TRACE_EXPOSED`) |
| **Embedded Controller (EC)** | Open-firmware **Zephyr EC** MCU (STM32U5 / nRF / RP2350-class evaluated for standby µA and `O0–O1` tooling) | Owns power-button & sequencing DAG, USB-PD 3.1 policy supervision, battery NTC/JEITA cutoff, watchdog recovery, and read-only kill-switch state telemetry; never bypassable by compromised AP OS |
| **Hardware Kill Switches (×5)** | Physical slide/DIP switches: **Cellular**, **Wi-Fi/BT**, **Microphone**, **Camera**, **GNSS** | Each cuts power via load switch **and** isolates I2C/UART/GPIO/MIPI/USB signal paths using active-off high-Z bus switches/buffers so ESD clamp diodes **cannot back-power** the killed IC or hang shared buses |
| **Display & Touch** | 6.1–6.5" mainline-DRM MIPI DSI OLED or LTPS LCD + open-driver touch controller | Init sequence must be documented and mainline-verified (`DRIVER_MISSING_MAINLINE`) |
| **Battery & Charging** | ≥4,200 mAh (target 4,500 mAh) user-replaceable Li-Po pack with dual-tier protection (primary fuel-gauge/protector + independent secondary OVP/OCP/thermal cutoff + NTC/JEITA) | USB-C PD 3.1 EPR-safe input clamped at sink (`PD_SINK_UNPROTECTED`), max 45°C charging cell ceiling |
| **Mainboard Stackup** | **Phase 4a:** 6L standard non-HDI carrier bring-up devboard. **Phase 4b:** 8–10L `1+N+1` or `2+N+2` HDI pocket board (blind/buried microvias, VIPPO where justified by 0.4 mm BGA) | Reference-plane continuity enforced across all GHz buses (LPDDR4X/5, UFS/eMMC, MIPI DSI/CSI-2, USB 3.x) |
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

---

## 5. Build vs. Wrap Solver Strategy

Following `sculta`'s 80/20 principle, build **thin, fast, pure-Rust graph/policy verifiers** where semantics matter, and **wrap proven open-source physics kernels** where re-implementing PDE/FEM solvers would waste effort:

| Layer | Build Custom (Pure Rust / `sculta-core` MCP) | Wrap Open-Source External Kernel / Tool |
| :--- | :--- | :--- |
| **Sourcing & Truth** | Unified `electronics-part-finder` (`epf`) normalized cache, citation/pin/openness schema & validator ([ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md)) | Vendor BSDL/IBIS/pinmux CSV parsers, PDF table extractors, mainline kernel driver index |
| **ECAD / MCAD** | `Sculta-EDA` semantic IR, ERC, 2.5D placement, physics-proxy lints, `mechanical-contract` bridge | `kicad-cli` (oracle ERC/DRC, local), Specctra/Freerouting (`3A.1` seam, `knuth` container), upstream 3D `sculta` (local) |
| **Electrical / SI / PI** | Power-tree DAG, sequencing cycle/delay solver, Li-Ion safety checker, HDI rulepack linter | `ngspice` (local) / `Xyce` (`knuth` container), 2D BEM/field solver (stackup $Z_0$), static DC IR-drop |
| **RF / Antenna / SAR** | Coexistence/harmonic desense matrix, antenna keepout checker, compact invariant extractor | `openEMS` or `Palace` (`knuth` `x86_64` SSH `docker run --rm`, [ADR 0005](docs/adr/0005-knuth-remote-solver-execution.md)), `scikit-rf` (`.s2p` pi/T matching networks) |
| **Thermal / Mechanical** | Z-stackup RSS tolerance solver, FPC bend-radius & assembly-order checker | `Elmer` / `CalculiX` (`knuth` `x86_64` SSH `docker run --rm`, [ADR 0005](docs/adr/0005-knuth-remote-solver-execution.md)) |
| **Security** | Trust-domain/DMA reachability graph, kill-switch back-powering/bus-hang proof, trace-exposure linter | OpenTitan / Caliptra reference specs & boot-flow models |
| **Firmware & Lab** | Pinmux/I/O-bank SAT solver, netlist-to-`.dts`/Zephyr-EC codegen, bus-address collision check | `dtc` / `QEMU` (local), `Renode` (`knuth` container), `probe-rs` / OpenOCD, `sigrok`, `LibreVNA` / `NanoVNA` |
