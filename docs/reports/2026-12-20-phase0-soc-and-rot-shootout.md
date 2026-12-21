# Phase 0 Live Silicon Shootout & Discrete Open RoT Sourcing Audit

- **Date:** `2026-12-20` (UTC snapshot: `2026-12-21T02:40:15Z`)
- **Live distributor probe:** [scripts/probe_phase0_silicon.py](../../scripts/probe_phase0_silicon.py) (DigiKey API v4, `17` HTTP calls used, quota remaining `974/1000`, leak scan clean)
- **Live `PartRecord` snapshots:** [`examples/phase0-sourcing/`](../../examples/phase0-sourcing/) (`12` schema-valid JSON files, strict Python + Rust serde conformance verified)
- **Pinned upstream openness SHAs (full 40-hex):**
  - `torvalds/linux`: `87b69755cfd30f028f8f8822a7f1ea88036f7d88`
  - `libcamera`: `9b18b4427c28a51ceb895f92847adc5f60cfbdfd`
  - `linux-firmware` (`WHENCE`): `8ac1360fee2a2144c9ece5a629fc868562ac5985`
  - `u-boot`: `901903cd41243df6d3c0a724cfe50d504e87ec3b`
  - `zephyr`: `0b2eef3fa26e079cbc33f09088ba6bdafaa8abfd`
- **Reciprocal `epf` handoff:** [docs/epf-handoff-contract.md](../epf-handoff-contract.md) (`FU-001`, anchored to `electronics-part-finder @ 6459760`, zero writes made inside `epf` while its 4-worker wave is active)

---

## 1. Executive Summary & Re-Plan Trigger #1 Verdict

**Re-Plan Trigger #1 (`ROADMAP.md §3`):** *"None of the three candidate mainline SoC families can meet zero-NDA docs + mainline DRM/camera drivers + multi-distributor stock simultaneously."*

- **Verdict: PARTIAL PASS — Do NOT auto-lock ADR 0006 without two explicit policy decisions from the project owner.**
  1. **Sourcing & mainline Linux/DRM winner — NXP i.MX8M Plus (`MIMX8ML8CVNKZAB` / `MIMX8ML8DVNLZ*`):** Only candidate family with **deep live bare-IC DigiKey direct stock** (`1,331` units on `CVNKZAB`; `2,840` across 4 active SKUs), **15×15 mm 548-LFBGA** package fitting our pocket PCB envelope, **fully open upstream GPU (`etnaviv` / Mesa, zero runtime GPU blob)**, mainline `fsl,imx8mp-isi` + `libcamera` (`imx8-isi` / `softisp`), mainline `imx8mp_evk_defconfig` U-Boot, and official public NXP datasheets.
  2. **Boot-time blob reality check (affects ALL 3 ARM64 SoC families):** None of NXP, Rockchip, or TI ships a 100% blob-free DDR PHY training sequence. `linux-firmware/WHENCE` has **zero** entries for `lpddr4`, `rk3588`, `rk3566`, `rkbin`, `am62p`, `j722s`, `tifs`, or `sysfw`. Under our current `phone-v1.budget.json` rule (`application_processor: "O1"`), strict `sec-arch-mcp` correctly **rejects** an `O2`-tagged AP with `BLOB_POLICY_VIOLATION` (exit `3`, verified live in §5).
  3. **Highest supply-chain risk confirmed — Discrete Open Hardware RoT:** Neither **OpenTitan Earl Grey** (`0` DigiKey results) nor bare **Tropic Square TROPIC01 QFN-32** (`0` bare-IC results) is currently purchasable off-the-shelf as a loose production IC on DigiKey. However, **`MIKROE-6559`** (Secure Tropic Click carrying TROPIC01) has **`49` units in live DigiKey direct stock at `$19.00`**, giving an immediate Phase 4a devboard path while direct bare-IC allocation is arranged ahead of Phase 4b.
  4. **BOM budget caution (`phone-v1.budget.json` target `$295` / max `$360` @ 100u):** Live DigiKey single-unit/100u prices for active cellular modules (`EG25GGB-MINIPCIE` `$89.06` @100; `EG25GGC-128-SGNS` `$90.23` @100; `RM520N-GL` `$270.02` MOQ 100) + AP (`MIMX8ML8DVNLZCB` `$41.65` @100) + EC (`STM32U575RIT6` `$7.84` @100) consume **`~$140` of BOM before display, cameras, memory, PMIC, PCB, battery, and CNC midframe**. Multi-source pricing (Mouser/direct/Quectel distributor quotes) and lower-cost EC (`RP2350A` `$0.99` / `NRF54L15` `$3.47` @100) should be revisited in Phase 1 BOM modeling.

---

## 2. Live v1 Application Processor Shootout

### 2.1 Live DigiKey API v4 Sourcing Matrix (`2026-12-21T02:40:15Z`)

| SoC Family | Top Bare-IC MPN | Lifecycle | Package | Live Direct Stock | MOQ / Lead | Unit Price (USD) | DigiKey Datasheet Status |
| :--- | :--- | :---: | :--- | ---: | :--- | :--- | :--- |
| **NXP i.MX8M Plus** | `MIMX8ML8CVNKZAB` *(also `DVNLZCB`/`DB`/`AB`)* | `active` | `548-LFBGA (15×15)` | **1,331** *(2,840 total across 4 SKUs)* | 1 / 26 wk | `$59.33` @1 · `$48.88` @10 · `$43.03` @126 *(`DVNLZCB`: `$41.65` @100)* | Protocol-relative `//mm.digikey.com/...` (`i.MX 8M Plus.pdf`) |
| **NXP i.MX95** | `MIMX9596XVTXNBC` *(also `CVTXNAC`/`DVTXNAC`/`MIMX9556`)* | `active` | `548-FCBGA (15×15)` *(716 19×19 also stocked)* | **630** *(3,267 across top 6 SKUs)* | 1 / 28 wk | `$78.71` @1 · `$65.38` @10 · `$57.91` @126 *(`MIMX9556`: `$54.57` @100)* | `IMX95IEC.pdf` / `MIMX9596DVZXNAC.PDF` |
| **Rockchip RK3588S** | *(None — SoMs/SBCs only on DigiKey)* | `active` | Modules only (`KEG2-B-001`, Forlinx) | **0 bare IC** *(4 Khadas direct; 10–48 marketplace)* | 1 / 5 wk (Khadas) | `$443.29` (Khadas SBC); `$398–$550` (Forlinx NCNR) | Missing on `KEG2-B-001` |
| **Rockchip RK3566** | *(None — industrial boxes only)* | `active` / `obsolete` | Modules only (`USM-110C-BD112/113`) | **0 bare IC / 0 total** | 1 / 30 wk | `$419.96` (`BD112` non-stocking) | Missing |
| **TI AM62P** | `AM62P54CVMHIAMHR` *(Q1 variants non-stocking)* | `active` | `466-FCBGA (17×17)` | **0** *(normally stocking)* | CT 1 / TR 250 · 26 wk | CT `$51.81` @1 · `$39.38` @100 · TR `$36.47` @250 | `ti.com/lit/ds/symlink/am62p-q1.pdf` |
| **TI AM67A** | `AM67A74AKGHIAMWR` *(Ezurio OSM stocked)* | `active` | `594-FCBGA (18×18)` | **0 bare IC** *(5–10 Ezurio OSM modules)* | TR 500 / 26 wk *(OSM: 44 wk)* | TR `$81.68` @500 *(OSM `$462–$864`)* | `ti.com/lit/gpn/am67` *(DigiKey param quirk: says `"Graphics Acceleration: No"` despite `"Co-Processors: GPU"`)* |

### 2.2 Mainline Upstream Openness & Firmware Blob Matrix

Checked read-only against pinned HEADs (`torvalds/linux @ 87b69755`, `libcamera @ 9b18b442`, `linux-firmware/WHENCE @ 8ac1360f`, `u-boot @ 901903cd`):

| SoC Family | Linux DTS & GPU Driver | Camera / ISP / `libcamera` | U-Boot Defconfig | `WHENCE` Runtime Blobs | Boot-Time Closed Blobs (NOT in `WHENCE`) | Official Public TRM? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **i.MX8M Plus** | `imx8mp.dtsi`; `vivante,gc` -> **`etnaviv_drv.c`** (open Mesa, **zero runtime GPU blob**); `fsl,imx8mp-lcdif` | `fsl,imx8mp-isi` (`imx8-isi-core.c`) + `libcamera` **`pipeline/imx8-isi`** & `simple`/`softisp` *(HW ISP `fsl,imx8mp-isp` historically `isp-vvcam`)* | `imx8mp_evk_defconfig` | `amphion/vpu/vpu_fw_imx8_{dec,enc}.bin` (`LicenseRef-LICENSE.amphion-vpu`, optional VPU) | **Synopsys LPDDR4 PHY training bin** (`lpddr4_pmu_train_*` via NXP `firmware-imx` EULA into `imx-mkimage`/SPL) | Yes (NXP public RM + DS) |
| **i.MX95** | `imx95.dtsi`; `nxp,imx95-mali` / `arm,mali-valhall-csf` -> `panthor_drv.c` | `fsl,imx95-csi-formatter.yaml`; **no `neoisp` driver in `torvalds/linux @ 87b69755` yet** | `imx95_19x19_evk_defconfig`, `frdm_pro` | `arm/mali/arch10.{8,10,12}/mali_csffw.bin` (`LicenseRef-LICENCE.mali-csffw-vpu`) + `cnm/wave633c_imx9_codec_fw.bin` (`LicenseRef-LICENCE.cnm`) | **LPDDR5 PHY + EdgeLock Enclave (ELE) + SCMI system controller firmware** | Partial / evolving (new silicon) |
| **RK3588S** | `rk3588s.dtsi` / `rk3588-base.dtsi`; `rockchip,rk3588-mali` -> `panthor_drv.c`; `vop` + `mipi-dsi2` | `rkcif` + `rkisp1` + `libcamera` `pipeline/rkisp1`, `src/ipa/rkisp1` *(active upstream `rkisp2` work)* | `khadas-edge2-rk3588s_defconfig`, `orangepi-5-rk3588s_defconfig`, etc. | `mali_csffw.bin` (`LicenseRef-LICENCE.mali-csffw-vpu`); **0 hits** for `rk3588`/`rkbin` | **Closed `rkbin` DDR TPL init blob** + BL31/ATF options | Community mirrors / leaks (weak official portal) |
| **RK3566** | `rk3566.dtsi` / `rk356x-base.dtsi`; `rockchip,rk3568-mali` (`arm,mali-bifrost`) -> `panfrost_drv.c`; `snps,dw-mipi-dsi` | `rkcif` + `rkisp1` + `libcamera` `pipeline/rkisp1` | `odroid-m1s-rk3566_defconfig`, `pinetab2-rk3566_defconfig`, etc. | **0 hits** for `rk3566`/`rkbin` | **Closed `rkbin` DDR TPL init blob** | Community mirrors / leaks |
| **TI AM62P** | `k3-am62p5.dtsi` / `k3-am62p-main.dtsi`; `ti_sci.c`; `pvr_drv.c` (`img,img-rogue`) | Limited smartphone ISP/libcamera ecosystem | `am62px_evm_{a53,r5}_defconfig` | `powervr/rogue_*.fw` (`LicenseRef-LICENSE.powervr`); **0 hits** for `am62p`/`tifs`/`sysfw` | **Closed `SYSFW` / `TIFS`** on Cortex-R5F system controller | Yes (TI public TRM + DS) |
| **TI AM67A** | `k3-j722s.dtsi` / `k3-j722s-main.dtsi`; `ti,j721e-csi2rx`, `img,e5010-jpeg-enc`, `ti_sci.c`, `pvr_drv.c` | Limited smartphone `libcamera` pipeline (TI DCC/OpenVX tuning blobs) | `j722s_evm_{a53,r5}_defconfig` | `powervr/rogue_*.fw` (`LicenseRef-LICENSE.powervr`); **0 hits** for `j722s`/`tifs`/`sysfw` | **Closed `SYSFW` / `TIFS`** on Cortex-R5F system controller | Yes (TI public TRM + DS) |

### 2.3 Weighted Phase 0 Rubric Score (Max `100`)

Weights: Live bare-IC Western stock (`25`), Zero-NDA public TRM/DS (`20`), Mainline GPU + Display (`20`), Mainline Camera + `libcamera` (`15`), Boot/runtime blob minimality (`10`), Package fit for `73×152×9.8 mm` (`10`).

| Rank | SoC | Stock (25) | Docs (20) | GPU/DRM (20) | Cam/ISP (15) | Blobs (10) | Pkg (10) | Total | Recommendation |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **1** | **NXP i.MX8M Plus** | **24** | **20** | **19** (`etnaviv`) | **11** (`imx8-isi` + `softisp`) | **6** (DDR PHY only; 0 GPU blob) | **9** (`15×15 mm`) | **89** | **Primary v1 candidate (`Phase 4a → 4b`)** |
| **2** | **NXP i.MX95** | 20 | 15 | 15 (`panthor` + fw) | 6 (no mainline `neoisp` yet) | 4 (DDR+ELE+SCMI+CSF) | **9** (`15×15 mm`) | **69** | Watch for v1.5/v2 once `neoisp` lands mainline |
| **3** | **TI AM62P** | 6 | **20** | 12 (`pvr` + fw) | 6 | 4 (TIFS/SYSFW+PVR) | 7 (`17×17 mm`) | **55** | Viable industrial backup once Mouser/TI direct stock verified |
| **4** | **Rockchip RK3588S** | 3 | 9 | 16 (`panthor` + fw) | 11 (`rkcif`/`rkisp1`) | 5 (DDR TPL+CSF) | 7 | **51** | High compute, blocked on bare-IC Western supply & official TRM |
| **5** | **TI AM67A** | 2 | **20** | 12 (`pvr` + fw) | 7 | 4 (TIFS/SYSFW+PVR) | 5 (`18×18 mm`) | **50** | Larger footprint, MOQ 500, 0 stock |
| **6** | **Rockchip RK3566** | 0 | 9 | 16 (`panfrost`) | 9 | 6 (DDR TPL) | 7 | **47** | No DigiKey bare-IC stock |

### 2.4 Policy Decision Needed Before ADR 0006 (Do NOT Auto-Relax)

To lock **i.MX8M Plus** as the v1 AP, choose one policy stance explicitly:
- **Option A (Recommended):** Add an explicit ADR 0006 **boot-time static-PHY carve-out** (`O1` AP requirement applies to **all runtime OS/kernel/GPU/userspace drivers** with `etnaviv` zero-blob graphics, while allowing a **non-runtime, auditable, hash-pinned DDR PHY training binary** executed strictly inside SPL/bootloader, with optional VPU firmware disabled/deferred). Preserve `O2` blocked for closed runtime GPU/NPU/ISP blobs and keep `O3`/`O4` blocked.
- **Option B (Strict zero-blob AP):** Reject all 3 ARM64 families and hold Phase 4a AP selection until an `O0–O1` blob-free DDR-init SoC (e.g., open RISC-V / older ARM) meets display/camera requirements.

---

## 3. Discrete Open Hardware Root of Trust (RoT) Supply-Chain Audit

| Candidate | Openness Class | Bare-IC DigiKey Stock | Eval / Module DigiKey Stock | Mainline Driver / Toolchain | Supply Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **OpenTitan Earl Grey** | `O0` (Apache-2.0 RTL + ROM) | **0 results** (`count=None`) — partner-gated via zeroRISC / Nuvoton | 0 on DigiKey (FPGA CW310/CW340 / Verilator) | `drivers/char/tpm/tpm_tis_spi_main.c` + OpenTitan host tools | **Not shelf-purchasable** — direct zeroRISC/Nuvoton engagement required |
| **Tropic Square TROPIC01** | `O0`/`O1` (public DS, SystemVerilog RTL, FW, `libtropic`; small 3rd-party boot-ROM caveat) | **0 bare QFN-32 IC** on DigiKey | **`MIKROE-6559` (Secure Tropic Click): `49` direct stock, MOQ 1, `$19.00`, 4 wk lead** | Public `libtropic` SDK + SPI interface | **Best v1 open RoT path** — buy `MIKROE-6559` now; request bare QFN-32 direct allocation |
| **Infineon `SLB9672`** *(benchmark only)* | `O2`/`O3` (closed silicon + signed FW; public DS) | **`4,909` CT** (`XU20FW1524`, `$4.57` @1 / `$2.88` @100 / `$2.45` @5k TR); `3,009` (`VU20`); `828` (`AU20`) | `TPM9672FW1625RPIEBTOBO1` (`7` stock, `$67.20`) | `drivers/char/tpm/tpm_tis_spi_main.c` | **Closed fallback only** — violates `root_of_trust: "O0"` policy; do NOT use as v1 RoT without explicit policy waiver |

### Actionable Phase 4a → 4b De-Risking Plan
1. On the **6L Phase 4a bring-up devboard**, place a **mikroBUS socket** (drops in stocked `MIKROE-6559` TROPIC01 Click immediately for `$19.00`) **plus** an SPI expansion header for an OpenTitan FPGA board, and optionally an unpopulated (DNP) `PG-UQFN-32` footprint for layout continuity.
2. In parallel with Phases 1–3, initiate **direct bare-IC sample/MOQ inquiries** to **Tropic Square** (`TROPIC01 QFN-32`) and **zeroRISC / Nuvoton** (OpenTitan Earl Grey discrete silicon) before freezing the Phase 4b 8–10L HDI mainboard (`FU-007`).

---

## 4. Zephyr EC & Isolated Cellular Baseband Sanity Check

### 4.1 Zephyr Embedded Controller Candidates

| MPN | Mfr | Pkg | Lifecycle | Direct Stock | MOQ / Lead | Unit Price (USD) | Zephyr Mainline (`0b2eef3f`) | Notes |
| :--- | :--- | :--- | :---: | ---: | :--- | :--- | :--- | :--- |
| **`STM32U575RIT6`** | STMicro | `64-LQFP (10×10)` | `active` | **3,740** | 1 / **52 wk** | `$11.81` @1 · `$7.84` @100 · `$7.22` @640 | `dts/arm/st/u5/stm32u575.dtsi`, `boards/st/nucleo_u575zi_q/` | Very mature, matches current fixture; **watch 52-wk lead time** |
| **`RP2350A` (`SC1509-A4`)** | Raspberry Pi | `60-QFN (7×7)` | `active` | **5,700** *(TR 5,500)* | CT 1 / 22 wk *(13" reel: 10 wk)* | `$0.99` @1 · `$0.90` @500 *(`SC1509(13)`: `$1.11` @100)* | `boards/raspberrypi/rpi_pico2/rpi_pico2_rp2350a_{m33_0,hazard3_0}.dts` | Cheapest & compact; verify standby µA budget vs. STM32U5 |
| **`NRF54L15-CAAA-R`** *(also `QFAA-R7` QFN-48)* | Nordic | `47-WLCSP (2.45×2.25)` | `active` | **6,230** *(`QFAA-R7`: 547)* | CT 1 / 20 wk *(QFN: 16 wk)* | `$4.60` @1 · `$3.47` @100 · `$2.29` @7k TR | `boards/nordic/nrf54l15dk/nrf54l15dk_nrf54l15_cpuapp.dts` | Ultra-tiny standby draw; check I/O count for kill-switch + PMIC + PD |

### 4.2 Isolated Cellular Baseband Modules (`O2` Allowed Behind Hardware Isolation)

| MPN | Mfr | Form Factor | Lifecycle | Direct Stock | MOQ / Lead | Unit Price (USD) | Notes |
| :--- | :--- | :--- | :---: | ---: | :--- | :--- | :--- |
| **`EG25GGB-MINIPCIE`** *(also `EG25GGC-128-SGNS` LGA)* | Quectel | MiniPCIe / LGA (`EG25-G`) | `active` | **1,908** *(LGA: 500–634)* | 1 / 24 wk | `$113.87` @1 · **`$89.06` @100** *(LGA `$90.23` @100 / `$68.38` @250 TR)* | **Best live-stocked Phase 4a LTE Cat-4 module** (USB-only path supported) |
| **`RM520NGLAA-M20-SGASA`** | Quectel | M.2 (5G Sub-6) | `active` | **0** *(normally stocking)* | 100 / 24 wk | `$270.02` @100 | High BOM cost & MOQ 100; defer 5G until direct distributor quote |
| **`LARA-R6001D-00B`** *(and `-01B`)* | u-blox | `100-SMD` LTE Cat-1 | **`obsolete`** | **0** | 1 / 12 wk | `$106.26` | **Remove from baseline** — discontinued at DigiKey (`MIKROE-5236` click also 0 stock) |

*(Note: `epf` M1 should normalize protocol-relative `//mm.digikey.com/...` `DatasheetUrl` values to `https://mm.digikey.com/...` — encountered live on `MIMX8ML8*`, `MIMX95*`, and `EG25-G*`. Our probe retained unmodified raw URLs in provenance hashes and omitted them from `assets.datasheet_url` where not `http*`-prefixed.)*

---

## 5. Live `sec-arch-mcp` Openness Gate Enforcement Proof

To verify that our Rust verifier blocks silent openness drift, we injected an `O2` `ComponentTruth` record for `SOC-MAINLINE-REF` (`lpddr4_pmu_train_1d_2d.bin`, `redistributable: true`, `signed: true`) alongside `examples/sample-electrical-intent.json` and `examples/phone-v1.budget.json` (`application_processor: "O1"`):

```json
// sec-arch-mcp eval <ephemeral-bundle.json> --json  (exit code: 3)
{
  "errors": [
    {
      "code": "ASSET_INTEGRITY",
      "hint": "Replace with silicon meeting the trust-domain openness ceiling (`O0–O1` core, `O2` isolated radio only).",
      "limit": 1.0,
      "measured": 2.0,
      "message": "Component `SOC-MAINLINE-REF` openness tier `O2` exceeds policy ceiling `O1` for role `ApplicationProcessor`.",
      "severity": "error",
      "subcode": "BLOB_POLICY_VIOLATION",
      "target": "SOC-MAINLINE-REF"
    }
  ],
  "facts": {
    "debug_fuse_locked": true,
    "openness_policy_pass": false
  },
  "metrics": {
    "dma_paths_exposed": 0,
    "kill_switches_checked": 5,
    "rot_chain_complete": true
  },
  "ok": false,
  "strict_failed": true,
  "summary": { "elapsed_ms": 0, "errors": 1, "warnings": 0 },
  "tool": "sec-arch-mcp"
}
```

Result: **Deterministic exit `3` (`BLOB_POLICY_VIOLATION`)** — `phone-v1.budget.json` cannot silently accept an `O2` SoC until the owner explicitly ratifies Option A (or Option B) in ADR 0006.

---

## 6. Validated Live `PartRecord` Snapshots (`examples/phase0-sourcing/`)

All 12 snapshots below are sanitized, leak-scanned, schema-validated by `scripts/validate_schemas.py`, and strictly deserialized into `phone_contract::PartRecord` (`#[serde(deny_unknown_fields)]`):

| File | MPN | Lifecycle | Best Live Stock | `snapshot_sha256` Prefix |
| :--- | :--- | :---: | ---: | :--- |
| [`nxp-imx8mp.part-record.json`](../../examples/phase0-sourcing/nxp-imx8mp.part-record.json) | `MIMX8ML8CVNKZAB` | `active` | 1,331 | `62d298100d1b7238` |
| [`nxp-imx95.part-record.json`](../../examples/phase0-sourcing/nxp-imx95.part-record.json) | `MIMX9596XVTXNBC` | `active` | 630 | `d6a835cd163bb020` |
| [`ti-am62p.part-record.json`](../../examples/phase0-sourcing/ti-am62p.part-record.json) | `AM62P54CVMHIAMHR` | `active` | 0 | `4c4c72504882988d` |
| [`ti-am67a.part-record.json`](../../examples/phase0-sourcing/ti-am67a.part-record.json) | `AM67A74AKGHIAMWR` | `active` | 0 | `aa9b8dd3c632949f` |
| [`mikroe-6559-tropic01.part-record.json`](../../examples/phase0-sourcing/mikroe-6559-tropic01.part-record.json) | `MIKROE-6559` | `active` | 49 | `e26fddc892116202` |
| [`infineon-slb9672.part-record.json`](../../examples/phase0-sourcing/infineon-slb9672.part-record.json) | `SLB9672XU20FW1524XTMA1` | `active` | 4,909 *(CT)* | `ff8779aa3a61087c` |
| [`st-stm32u575rit6.part-record.json`](../../examples/phase0-sourcing/st-stm32u575rit6.part-record.json) | `STM32U575RIT6` | `active` | 3,740 | `ab305065026ee724` |
| [`rpi-rp2350a.part-record.json`](../../examples/phase0-sourcing/rpi-rp2350a.part-record.json) | `SC1509-A4` | `active` | 5,700 | `027e649fcd949aa7` |
| [`nordic-nrf54l15.part-record.json`](../../examples/phase0-sourcing/nordic-nrf54l15.part-record.json) | `NRF54L15-CAAA-R` | `active` | 6,230 | `0eed1d4df4882168` |
| [`quectel-eg25g.part-record.json`](../../examples/phase0-sourcing/quectel-eg25g.part-record.json) | `EG25GGB-MINIPCIE` | `active` | 1,908 | `13021872031ed4c2` |
| [`quectel-rm520ngl.part-record.json`](../../examples/phase0-sourcing/quectel-rm520ngl.part-record.json) | `RM520NGLAA-M20-SGASA` | `active` | 0 | `4931cfbbd9d59793` |
| [`ublox-lara-r6001d.part-record.json`](../../examples/phase0-sourcing/ublox-lara-r6001d.part-record.json) | `LARA-R6001D-00B` | `obsolete` | 0 | `1c95b0d8a58acf64` |

*(No `part-record.json` emitted for `RK3588S`, `RK3566`, `OpenTitan`, or bare `TROPIC01`, because DigiKey returned zero bare-IC SKUs for them.)*

---

## 7. Open Next Decisions (`FU-006`, `FU-007`)

1. **`FU-006` (ADR 0006):** Lock **i.MX8M Plus** as v1 AP + ratify boot-time DDR PHY firmware carve-out (**Option A** vs. **Option B**), and confirm replacing obsolete `LARA-R6001D` reference with `EG25-G` (MiniPCIe/LGA) for Phase 4a.
2. **`FU-007` (Bare-IC RoT Allocation):** Order `MIKROE-6559` for Phase 4a devboard evaluation and contact **Tropic Square** (`TROPIC01 QFN-32`) + **zeroRISC / Nuvoton** (OpenTitan Earl Grey) for bare-IC allocation before Phase 4b freeze.
3. **`FU-001` (`epf` Reciprocal Handoff):** Apply [docs/epf-handoff-contract.md](../epf-handoff-contract.md) inside `electronics-part-finder` once its active 4-worker wave off `6459760` merges to `main` (plus add `//mm.digikey.com/...` URL normalization).
