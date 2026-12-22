# OpenPhone v1 — Product & Architecture Marketing Copy Kit (Gate 1 Pre-Fab)

Every specification below cites a locked repository artifact (`PRODUCT.md`, `ROADMAP.md`, `ADR 0007`, `ADR 0008`, `bom.lock.json`, `pcb-dc-ir-report.json`, `phone-orch-release.json`). Claims requiring physical silicon bring-up, chamber testing, or volume quotes are explicitly declined in `## Declined Claims & Unlock Evidence`.

---

## 1. Positioning Statement

**Headline:** A Linux smartphone with five physical kill switches, a screw-fastened battery, and a published blob list.

**Subheadline:** OpenPhone v1 pairs an 8-core Rockchip RK3588S (`8 GB` `2× 4 GB` LPDDR4X on the Phase 4a bench carrier; `16 GB` EVT1 target) with an isolated USB cellular modem, a discrete open Root of Trust, and a CNC aluminum chassis you can open with a standard Torx driver.

**Context & Stage Disclosure:** OpenPhone v1 is currently at **Gate 1 (Pre-Fab Review)** following locked digital verification of its Phase 4a `8L 1+N+1` HDI bring-up carrier (`Rev A.2`). Studio product visuals are CAD-grounded industrial design concept renders of the `73.0 × 152.0 × 9.05 mm` EVT1 target envelope, not photographs of manufactured hardware.

---

## 2. Core Audience Value Propositions

### Privacy-Conscious Users
Software toggles rely on the same operating system and radio firmware you want to disable. Five physical slide switches on the left rail (`SW1`–`SW5`) sever power and isolate data lines for cellular, Wi-Fi/Bluetooth, microphone, camera, and GNSS. Each switch circuit is engineered for `<= 50 µA` off-state leakage (bench-verified in Phase 5, `ADR 0008 #7`) and blocks back-powering sneak paths through shared clocks and logic buses (`U42` gates the 32 kHz Wi-Fi clock; `U40` isolates 12-channel MIPI CSI-2 and camera I²C; `U10` isolates baseband USB 2.0). The `Quectel EG25-G` cellular modem connects over USB 2.0 with zero DMA access to main memory, and a discrete open Root of Trust (`MIKROE-6559` on the Phase 4a carrier, bare `TROPIC01 QFN-32` or OpenTitan target on Phase 6 EVT1) anchors measured boot without proprietary Google Play Services.

### Repair-Focused Builders
Four captive standard Torx screws retain the removable RF-transparent rear cover on the parametric EVT1 enclosure (`cad/phone-v1-enclosure.sculta`), exposing a user-replaceable `>= 4,500 mAh` Li-Po pack without permanent adhesive. Modular FPC connectors link the display, camera, battery, and USB-C daughterboard (mechanical bend-radius qualification scheduled for Phase 6), and all schematics, PCB sources, 3D enclosure scripts, and verifier rules ship under `Apache-2.0`.

### Linux Mobile Engineers
Mainline Linux, U-Boot, open TF-A `BL31`, Zephyr RTOS on the `STM32U575` embedded controller, Mesa `panthor`, `rkisp1`/`libcamera`, and the open `rocket` 6 TOPS NPU driver are targeted from the start rather than forked into an NDA vendor tree (first boot on Rev A.2 silicon in Phase 5; `rocket` coverage tracked as a Layer 2 target in `PRODUCT.md`). Phase 4a builds a spacious `150 × 100 mm` bench bring-up carrier with SMA RF launches, four 2 mΩ Kelvin current-sense shunts (`RS1`–`RS4` with `INA232` monitors), and exposed test points for direct bench power and leakage measurement.

---

## 3. Architecture Targets & Verified Phase 4a Digital Proof

| Area | Specification & Stage | Source Artifact |
| :--- | :--- | :--- |
| **Compute & Memory** | Rockchip `RK3588S` (`4×A76 + 4×A55`, 6 TOPS NPU target); **`8 GB` (`2× 4 GB` `U21`/`U22`) + `64 GB` eMMC on Phase 4a carrier**; `16 GB` RAM / `>= 128 GB` storage + microSD **(EVT1 target)** | `ADR 0007`, `PRODUCT.md`, `h9hcnnncpmmlxr-nee.component-truth.json`, `examples/phone-v1.budget.json` |
| **Openness & Security** | `O0` discrete open RoT, `O1` AP & Zephyr EC (`STM32U575`), `O2` isolated radios (`EG25-G`, `LBEE5HY1MW`, `MAX-M10S`); `O3`/`O4` blocked | `examples/phone-v1.budget.json`, `designs/phase4a-carrier/rev-a-release/phone-budget.json` |
| **Hardware Kill Switches** | `5` physical switches (`SW1`–`SW5`: cellular, Wi-Fi/BT, mic, camera, GNSS), `<= 50 µA` off-state leakage target (Phase 5 bench-verified) | `ADR 0008`, `designs/phase4a-carrier/rev-a-release/SLICE-4A-4-REPORT.md` |
| **EVT1 Pocket Target** | `73.0 × 152.0 × 9.05 mm` nominal (`9.70 mm` worst-case `<= 9.80 mm`), `208.0 g` budgeted (`<= 215.0 g` max) **(EVT1 target)** | `examples/phone-v1.budget.json`, `cad/phone-v1-enclosure.sculta` (`WT=ok NM=0`) |
| **Phase 4a Digital Proof** | `8L 1+N+1` HDI (`150 × 100 × 1.60 mm`), `213` placements, KiCad 9 ERC `0/0` & DRC `0/0`, `phone-orch` `6/6` (`0` L1 errors), 2D-FD-Mesh DC-IR `4/4` PASS (`2.34%` max drop `<= 3.0%`) | `designs/phase4a-carrier/kicad/pcb-dc-ir-report.json`, `phone-orch-release.json` |
| **ESD Protection Proof** | `9/9` exposed external datums (`J1`, `J2`, `SW1`–`SW7`) routed through physical TVS arrays `D1`–`D4` (`TPD4E05U06DQAR`, `12 kV` contact / `15 kV` air), proven by layer-aware copper BFS | `designs/phase4a-carrier/rev-a-release/SLICE-4A-4-REPORT.md` |

---

## 4. Honest Technical FAQ

### Why does v1 use a 4G LTE modem (`EG25-G`) instead of 5G?
An isolated 4G LTE Cat-4 module over USB 2.0 keeps baseband power draw, antenna keepout volume, thermal dissipation, and regulatory certification costs inside a first-generation open-hardware budget. Current 5G M.2 modules demand substantially larger board area, multi-antenna MIMO volume, higher peak currents, and steeper carrier certification hurdles. 5G is explicitly deferred to v2+ in `PRODUCT.md`.

### Which binary firmware blobs remain on the device?
Four binary blobs are required on Rev A.2 (`phone-orch-release.json` persists 3 L2 `BLOB_POLICY_VIOLATION` disclosures; `brcmfmac43455-sdio.bin` is emitted by `sec-arch-mcp` as an `O2` isolated-radio `allowed_by_tier` disclosure):
1. `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin` (`B1`, boot-only DDR initialization run once in SPL before open TF-A/U-Boot; zero runtime OS presence, `dma_capable=false`).
2. `mali_csffw.bin` (`B2`, redistributable Mali-G610 GPU CSF coprocessor firmware isolated behind the GPU MMU under mainline `panthor`; `dma_capable=false`).
3. `eg25g_mdm9207_modem_fw` (`B2`, factory-flashed Quectel `EG25-G` cellular baseband firmware isolated behind USB 2.0 and hardware kill switch `SW1`; `dma_capable=false`).
4. `brcmfmac43455-sdio.bin` (`B2`, redistributable CYW43455 Wi-Fi/BT firmware isolated behind zero-DMA SDIO 3.0, HCI UART, `U42` clock gating, and hardware kill switch `SW2`; `dma_capable=false`).

### How repairable is the battery and enclosure?
The EVT1 enclosure is designed around four captive Torx screws holding a removable RF-transparent rear cover, with a `>= 4,500 mAh` Li-Po cell retained by pull-tab adhesive or mechanical brackets rather than permanent glue or ultrasonic welds. Physical assembly and drop/seal verification happen during Phase 6 and Phase 7.

### Why is the Root of Trust staged (`MIKROE-6559` now, bare `TROPIC01` later)?
Bare `TROPIC01 QFN-32` silicon does not yet have broad catalog distributor stock at prototype quantities (`FU-007`). Putting the stocked `MIKROE-6559` Click board on the Phase 4a bench carrier lets firmware engineers write and test real measured-boot SPI flows on Phase 5 bring-up hardware once Rev A.2 boards arrive, while Phase 6 EVT1 transitions to bare `TROPIC01 QFN-32` (or OpenTitan Earl Grey) once direct allocation is secured.

### Why does the Phase 4a carrier BOM cost `$442.38` when EVT1 targets `$295.00`?
Those are two different boards at two different order volumes. `$442.38/bd` is the amortized component BOM at `qty=5` for the oversized `150 × 100 mm` Rev A.2 bench bring-up carrier (including lab shunts, SMA launches, `MIKROE-6559` carrier module, and prototype pricing), where MOQ-1 cash outlay is `$2,548.98` (`$12,050.68` at full tray/bulk minimums). The `$295.00` target (`$360.00` cap) applies to the Phase 6 compact pocket EVT1 mainboard at `qty=100`, and the current Rev A.2 `@qty=100` number (`$188.37/bd`) is partial because `U1`, `U2`, and `U21`/`U22` lack `@qty=100` stock tiers.

---

## Declined Claims & Unlock Evidence

The claims below are **intentionally withheld** from external marketing until the named engineering or regulatory evidence exists:

| Declined Claim | Why It Is Declined Today | Closest Supportable Claim Today | Unlock Evidence Required |
| :--- | :--- | :--- | :--- |
| **FCC / CE / PTCRB / SAR Certified** | Zero physical EVT1 units have been built or tested in an accredited RF/SAR chamber. | Target RF band S11/efficiency and `1.6 W/kg` (1g FCC) SAR limits are defined in `examples/phone-v1.budget.json`. | Phase 6 full-wave `openEMS` EM/SAR closure + Phase 7 accredited FCC/CE/PTCRB/SAR lab reports. |
| **Measured Battery Runtime ("All-Day / 5-Day Standby")** | Power profiles (`45 mW` deep sleep to `4,500 mW` burst) are analytical budget targets, not bench measurements. | Targets a user-replaceable `>= 4,500 mAh` Li-Po cell with modeled `45 mW` modem-killed sleep and `190 mW` cellular standby budgets. | Phase 5 `RS1`–`RS4` bench power logs on Rev A.2 + Phase 7 EVT1 soak tests running mainline Linux. |
| **IP54 Dust/Splash & Drop Certified** | Perimeter elastomer gasket and ePTFE vents exist in CAD/requirements only; no physical enclosure samples have undergone ingress or drop testing. | EVT1 enclosure targets IP54 sealing via perimeter gasket, ePTFE acoustic membranes, and sealed USB-C boot (`PRODUCT.md`). | Phase 6 CNC/elastomer tooling + Phase 7 IEC 60529 IP54 ingress and mechanical drop qualification reports. |
| **Camera Image Quality / Low-Light Performance** | No physical sensor module has been tuned on `rkisp1` / `libcamera` with EVT1 optics yet. | Phase 4a routes MIPI CSI-2 through hardware kill switch `SW4` (`U40`) targeting mainline `rkisp1`/`libcamera` support. | Phase 5/7 physical sensor bring-up, `libcamera` tuning profile, and unedited sample captures. |
| **Bare `TROPIC01` Volume Pricing & Retail MSRP** | Bare `TROPIC01 QFN-32` lacks confirmed catalog volume quotes (`FU-007`), and `@qty=100` BOM is partial on `U1`/`U2`/`U21`/`U22`. | Phase 4a uses stocked `MIKROE-6559` Click at `$19.00/bd`; EVT1 targets `$295.00` BOM (`$360.00` cap) at `qty=100`. | Direct Tropic Square / distributor volume quote (`FU-007`) + live 100-unit quotes for `U1`, `U21`/`U22`, PCBA, and CNC enclosure. |
