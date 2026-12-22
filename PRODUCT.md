# Product Requirements — OpenPhone v1 (`openphone-v1-evt1`)

**Status:** Locked v1 baseline (resolves `FU-008`)  
**Decision Records:** [ADR 0001](docs/adr/0001-v1-reference-baseline.md) · [ADR 0002](docs/adr/0002-sculta-protocol-alignment.md) · [ADR 0003](docs/adr/0003-build-vs-wrap-solvers.md) · [ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md) · [ADR 0005](docs/adr/0005-remote-solver-execution.md) · [ADR 0006](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) · [ADR 0008](docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)
**Machine Budget & Verification:** [SOFTWARE.md](SOFTWARE.md) · [examples/phone-v1.budget.json](examples/phone-v1.budget.json) · [docs/verification-matrix.md](docs/verification-matrix.md) · [CONTRACT.md](CONTRACT.md)

This document separates enforceable **Layer 1 `SHALL`** requirements (hard gate, exit `3` rollback when violated) from **Layer 2 `SHOULD`** targets (warnings / optimization goals), **Layer 3 Craft Defaults**, and **Deferred v2 Non-Goals**.

---

## 1. Layer 1 `SHALL` Requirements (Hard Gates)

| Domain | ID | Requirement (`SHALL`) | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Compute & Memory** | `PROD-AP-01` | Primary v1 AP **SHALL** be Rockchip `RK3588S` / `RK3588S2` (`FCCSP-1253L`, `4×A76+4×A55`, `ADR 0007`), with NXP `i.MX95` tracked as open-BSP/LTS watchlist and NXP `i.MX8M Plus` retained as minimal-blob fallback. | `ADR 0007`, `epf` sourcing & pinout gate |
| **Compute & Memory** | `PROD-MEM-01` | System **SHALL** ship with **16 GB LPDDR4X/5** RAM, **`>= 128 GB`** UFS/eMMC internal storage, and a user-accessible microSD slot. | Phase `4`/`6` BOM + `electrical-intent` |
| **Security & Openness** | `PROD-SEC-01` | Architecture **SHALL** include a discrete open Root of Trust (`O0`, staged `MIKROE-6559` on Phase `4` → bare `TROPIC01 QFN-32` / OpenTitan target on Phase `6`, `FU-007`), an open-firmware Zephyr EC (`STM32U575`, `<= O1`), and production debug lock (JTAG/SWD/UART fuse/disable). | `sec-arch-mcp` (`ROT_BOOTCHAIN_BROKEN`, `DEBUG_PORT_UNFUSED`) |
| **Security & Openness** | `PROD-SEC-02` | Cellular baseband (`O2`: frozen Rev A.2 `EG25-G` Mini-PCIe; **Rev B `M.2 Key-B 3052`** supporting `RM520N-GL` Sub-6 5G / `RM255C-GL` 5G RedCap / future Rel-19 Sub-6 per [ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)) **SHALL** be isolated strictly over USB (`USB 3.0` `5 Gbps` + `USB 2.0`, zero AP DMA, hardware kill-switch gated). | `sec-arch-mcp` (`BASEBAND_DMA_EXPOSED`) |
| **Security & Openness** | `PROD-SEC-03` | Five physical anti-back-powering hardware kill switches **SHALL** isolate `cellular`, `wifi_bt`, `microphone`, `camera`, and `gnss` with `<= 50 µA` off-state leakage and zero shared-bus clamping hangs. | `sec-arch-mcp` (`KILLSWITCH_BACKPOWER_PATH`, `KILLSWITCH_BUS_HANG`) |
| **Security & Openness** | `PROD-SEC-04` | Openness tiers **SHALL** remain `<= O1` for AP/EC (`O0` for RoT) and `<= O2` for isolated radios; `O3`/`O4` components are blocked. Only ADR 0007 disclosed AP exceptions (`rk3588_ddr_*` `B1` boot-only, `mali_csffw*` `B2` redistributable GPU coprocessor) are permitted. | `sec-arch-mcp` (`BLOB_POLICY_VIOLATION`, `SILICON_NDA_LOCKED`) |
| **Connectivity & Power** | `PROD-PWR-01` | USB-C sink **SHALL** provide USB-PD, VBUS OVP/OCP/reverse-current protection, and IEC 61000-4-2 ESD protection (`>= 8 kV` contact / `15 kV` air), plus Li-Po pack safety (`ovp`, `uvp`, `ocp`, `ntc_jeita`, `secondary_protector`). | `ee-verify-mcp`, `sec-arch-mcp`, `dfm-compliance-mcp` |
| **Connectivity & Audio** | `PROD-IO-01` | System **SHALL** include Wi-Fi + Bluetooth (`O2`, hardware kill switch), GNSS (`O2`, hardware kill switch), stereo speakers, earpiece, and microphone. | `electrical-intent`, `mechanical-contract`, `rf-mcp` |
| **Mechanical & Repair** | `PROD-MEC-01` | EVT1 pocket envelope **SHALL** fit within `73.0 × 152.0 × 9.8 mm` (`9.05 mm` nominal / `9.70 mm` worst-case prototype) and `<= 215.0 g` mass (`208.0 g` budgeted). | `phone-orch`, `thermal-mec-mcp`, `sculta` |
| **Mechanical & Repair** | `PROD-MEC-02` | Battery **SHALL** be a user-replaceable `>= 4,500 mAh` Li-Po cell retained by pull-tab adhesive/screws (zero permanent glue or welds). | `thermal-mec-mcp` (`ASSEMBLY_UNREACHABLE`), `phone-orch` |
| **Ingress Protection** | `PROD-IP-01` | EVT1 enclosure **SHALL** target **IP54** dust and splash resistance via perimeter elastomer gasket, ePTFE acoustic membranes, and sealed USB-C boot. | `mechanical-contract`, `thermal-mec-mcp` (`ACOUSTIC_FEEDBACK_LEAK`), EVT1 test |
| **Thermal Safety** | `PROD-THM-01` | Under sustained reference load (`25 °C` ambient), enclosure skin **SHALL** stay `<= 43 °C`, battery charging `<= 45 °C`, and silicon junctions `<= 90 °C` sustained / `<= 105 °C` burst. | `thermal-mec-mcp` (`THERMAL_*_LIMIT`) |
| **Software Ecosystem** | `PROD-SW-01` | OS **SHALL** run mainline Linux + U-Boot/TF-A + Zephyr EC + immutable `dm-verity` A/B **`postmarketOS` (Alpine/musl)** with **`Phosh`** (+ OpenPhone Hardware Companion), EC-verified `U24` SPI NOR + user-owned `TROPIC01` Verified Boot/rollback, FOSS app catalogs (Flathub/pmOS repos), and zero mandatory GMS ([SOFTWARE.md](SOFTWARE.md), [ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md)). | `fw-hil-mcp`, `epf` openness gate, `ADR 0009` |
| **Tape-Out Staging** | `PROD-ENG-01` | Hardware bring-up **SHALL** pass through the Phase `4` 8-layer `1+N+1` HDI bring-up carrier devboard (`ADR 0008`) before committing to Phase `6` 10-layer `2+N+2` HDI EVT1 fabrication. | Phase `4` exit gate (`ROADMAP.md`, `ADR 0008`) |

---

## 2. Layer 2 `SHOULD` Targets (Non-Blocking Goals & Warnings)

| Domain | ID | Target (`SHOULD`) | Notes / Trade-Off |
| :--- | :--- | :--- | :--- |
| **On-Device AI** | `PROD-AI-01` | Support offline local AI workloads using the `RK3588S` mainline `rocket` 6 TOPS NPU plus CPU quantized 3B–7B LLMs and Whisper STT within the sustained thermal envelope (zero mandatory cloud APIs). | **Deferred in v1** until mainline `rocket` NPU supports transformers natively ([ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md)); optional community Flatpaks only. |
| **Audio** | `PROD-AUD-01` | Include a **3.5 mm TRRS audio jack** (stereo headphone out + mic input) driven by `ES8316` (or equivalent mainline codec), with the **TRRS mic pin physically gated behind the hardware microphone kill switch**. | Trade-off against perimeter waterproofing and lower-bezel Z-stackup clearance on EVT1. |
| **USB / Display** | `PROD-IO-02` | Expose USB 3.x data and DisplayPort Alt-Mode over USB-C for docked desktop mode. | Verify mux/retimer BOM impact and RF harmonic desense against GNSS L1 (`1575.42 MHz`). |
| **Ingress Protection** | `PROD-IP-02` | Upgrade perimeter and port seals to **IP55** (low-pressure water jets) if TRRS jack sealing and acoustic vent geometry allow without degrading speaker SPL. | Evaluated during Phase `6` mechanical/acoustic closure. |
| **App Compatibility** | `PROD-SW-02` | Support optional, opt-in sandboxed Android app compatibility via `Waydroid` managed through the OpenPhone Hardware Companion (and optional user-installed `microG` + F-Droid, [ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md)). | Strictly opt-in (disabled by default); never required for core phone functions. |
| **BOM Target** | `PROD-BOM-01` | Meet `bom_budget.target_unit_usd = $295` at 100-unit tier (`$360` hard max) for LTE/RedCap baseline; Phase 6 EVT1 full Sub-6 5G (`RM520N-GL`, `4×4 MIMO`) carries a revised `~$450+` target pending Phase 5 bench qualification ([ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)). | Tracked via `epf` M5 `bom.lock.json` (`5/100/1k/10k` build ladders) and `phone-orch`. |

---

## 3. Layer 3 Craft Defaults

- Matte anodized CNC 6061-T6 aluminum midframe with chamfered RF slits and removable RF-transparent composite/glass rear cover.
- Captive standard Torx screws (no proprietary pentalobe/tri-point fasteners) and labeled test points / current shunts on Phase `4a`.
- Accessible modular FPCs for display, cameras, battery, and USB-C daughterboard with conservative bend radii.
- High-contrast physical kill-switch positions with tactile detents clearly readable without power.

---

## 4. Explicit Non-Goals (Deferred to v2+)

- **No 5G mmWave (`24–40 GHz`)** on v1 (requires NDA-locked phased-array `QTM` modules, `> 10 W` bursts, and PCIe Gen3/4; Sub-6 GHz 5G SA/NSA and 5G RedCap are enabled via `M.2 Key-B 3052` + zero-DMA `USB 3.0` per [ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)).
- **No proprietary Google Play Store / GMS certification** (CTS/Play Integrity conflicts with unlocked verified boot and user-owned keys).
- **No permanent ultrasonic-welded or epoxy-potted battery/enclosure** (violates repairability and `thermal-mec-mcp` checks).
- **No NDA-locked camera ISP/GPU SDKs** (`O3`/`O4` remains blocked unless explicitly amended by a future ADR).
- **No custom ASIC / FPGA-based cellular baseband** (tracked as long-term research only).
