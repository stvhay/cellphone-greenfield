# ADR 0001: v1 Reference Phone Baseline (Mainline Open SoC + Isolated Baseband)

- **Status:** Accepted
- **Date:** `2026-12-20`
- **Deciders:** Project owner (confirmed explicit scope decision)

## Context

Designing a greenfield modern, open, secure smartphone with AI agents spans three independent failure cliffs: (1) NDA-locked flagship mobile silicon with undocumented pinouts and binary-only drivers, (2) raw RF cellular baseband design and carrier certification, and (3) first-spin HDI manufacturing bring-up where hidden schematic/firmware bugs brick an expensive tightly packed PCB.

## Decision

1. **Application Processor (AP):** Select a **mainline-friendly industrial/embedded ARM64 SoC** scored live by unified `electronics-part-finder` (`epf`, see [ADR 0004](0004-epf-unification-and-contract-bridge.md)) across three candidate families (**NXP i.MX8M Plus / i.MX95**, **Rockchip RK3588S / RK3566**, **TI AM62P / AM67A**) requiring zero-NDA datasheets/TRMs, multi-distributor stock, and mainline Linux DRM/V4L2/ISP readiness.
2. **Cellular Baseband:** Use a **pre-certified discrete LTE/5G module** (M.2 or LGA) connected via **DMA-free USB** (or IOMMU-gated PCIe only if formally proven isolated), powered via an independent load switch with external MHF4 coax antenna feeds.
3. **Root of Trust & EC:** Pair the AP with a **discrete open Hardware Root of Trust** (OpenTitan Earl Grey / Tropic01 class, `O0–O1`) and an **open-firmware Zephyr Embedded Controller** owning power sequencing, USB-PD 3.1 policy, JEITA battery supervision, and read-only kill-switch telemetry.
4. **Hardware Privacy Switches:** Implement **5 physical anti-back-powering kill switches** (Cellular, Wi-Fi/BT, Mic, Camera, GNSS) that cut supply rails **and** isolate signal/I2C/UART/MIPI lines to block ESD-clamp back-powering and bus hangs.
5. **De-Risked Two-Step Tape-Out:** Fabricate a **6-layer non-HDI carrier bring-up devboard (`Phase 4a`)** with accessible test points before committing to the **8–10L HDI pocket form-factor EVT1 board (`Phase 4b`)** inside the CNC 6061-T6 midframe.

## Alternatives Considered

- **Flagship Qualcomm / MediaTek PoP SoC:** Rejected for v1 due to NDA-locked TRMs, unobtainable SDKs, mandatory proprietary signed blobs (`O3`/`O4`), and 0.35 mm PoP HDI minimums.
- **Open RISC-V AP for v1:** Deferred to v2 pending mobile-class suspend power, mainline GPU/ISP support, and camera/display ecosystem parity.
- **Raw Discrete Cellular Baseband IC:** Rejected for v1 due to carrier/FCC/PTCRB RF certification barriers and massive proprietary DSP firmware requirements.
- **Single-Spin Direct-to-HDI Tape-Out:** Rejected because debugging power-sequencing or kill-switch leakage bugs buried inside an `1+N+1` / `2+N+2` HDI microvia board carries high rework cost and opaque probe access.

## Consequences

- Agents can verify **100% of AP pinouts, sequencing, errata, and driver bindings** from public documentation.
- Physical size (`152.0 × 73.0 × ≤9.8 mm`) and idle power will be modestly larger/higher than flagship PoP consumer phones, which is an explicit v1 trade-off for openness, auditability, repairability, and fast bring-up.
- Raw baseband trust risk is contained architecturally rather than eliminated inside the modem firmware (`O2` allowed strictly behind hardware isolation + kill switch).
