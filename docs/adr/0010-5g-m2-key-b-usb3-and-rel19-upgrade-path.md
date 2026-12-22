# ADR 0010: Upgrade Rev B Cellular Architecture to `M.2 Key-B 3052` + `USB 3.0` (`5 Gbps`, Zero-DMA) and 3GPP Release 19 Sub-6 Upgrade Path

- **Status:** Accepted *(supersedes cellular module socket choice in [ADR 0006](0006-v1-silicon-selection-and-blob-severity-policy.md) for Phase 4 Rev B and Phase 6 EVT1 evaluation; retains `EG25-G` on frozen Rev A.2 archive and preserves `O2` zero-DMA isolation + `SW1` kill-switch policy)*
- **Date:** `2026-12-22`
- **Deciders:** Project owner (explicit approval prior to Rev B copper spin and `M1`–`M6` pre-order campaign)
- **References:** [PRODUCT.md](../../PRODUCT.md), [ARCHITECTURE.md](../../ARCHITECTURE.md), [SOFTWARE.md](../../SOFTWARE.md), [ADR 0006](0006-v1-silicon-selection-and-blob-severity-policy.md), [ADR 0007](0007-rk3588s-v1-target-and-imx95-watchlist.md), [ADR 0008](0008-phase4a-8l-hdi-stackup-and-release-gate.md), [ADR 0009](0009-v1-software-stack-and-rev-b-interface-delta.md), [Rev B Pre-Order Plan](../plans/2026-12-22-revb-preorder-hw-sw-campaign-plan.md)

## Context

The Rev A.2 bring-up carrier (`designs/phase4a-carrier/rev-a-release/`, frozen at Gate 1) selected a **Mini-PCIe 4G LTE Cat 4** module (`Quectel EG25GGB-MINIPCIE`, `$89.06` cached DigiKey unit cost, `150/50 Mbps`, no carrier aggregation, `USB 2.0`). Three factors surfaced before placing Phase 5 copper purchase orders:

1. **Product longevity vs. BOM value:** Paying `~$89` for a single-carrier LTE Cat 4 modem leaves no headroom for 5G SA/NSA networks as carriers refarm LTE spectrum.
2. **3GPP Release 19 availability:** 3GPP froze Release 19 specs in December 2025; commercial zero-NDA (`O2`) discrete Release 19 modules are projected for external market availability in `2027–2028`, while current Release 17/18/19-ready engineering samples (`RM550V-GL`, `RM551E-GL`, `FN990D`, `FG200`) remain NDA-gated (`O3`, blocked under [ARCHITECTURE.md](../../ARCHITECTURE.md) §4).
3. **Unused `RK3588S` SuperSpeed port:** Auditing [rk3588s-ballmap-rev1.1.json](../../designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json) confirmed `RK3588S` exposes an unused dedicated **`USB30_HOST2`** port (`C42` `USB30_SSRXN`, `D42` `USB30_SSRXP`, `D41` `USB30_SSTXN`, `E41` `USB30_SSTXP`; PHY rails `H34` `1V8`, `J36` `0V85`), completely independent of USB-C `TYPEC0` (`AY10`/`AY11`).

## Decision

Upgrade the **Phase 4 Rev B bring-up carrier** (`designs/phase4a-carrier/rev-b-release/`, `kicad-revb/`) from legacy Mini-PCIe (`USB 2.0`) to a standardized **`M.2 Key-B 3052` (75-pin) cellular socket** (`U4`) with **zero-DMA `USB 3.0` (`5 Gbps`) + `USB 2.0` (`480 Mbps`)** hardware kill-switch isolation, keeping frozen Rev A.2 untouched:

1. **Socket & Module Compatibility (`O2`, zero NDA):**
   - Primary full-speed bring-up module: **`Quectel RM520N-GL`** (3GPP Rel-16 Sub-6 GHz 5G SA+NSA, `2.4–3.4 Gbps` class, `4×4 MIMO` via 4× on-module MHF4 ports, `qmi_wwan`/`cdc_mbim` Linux `ModemManager` support; note `-AA` universal USB/PCIe variant required, not PCIe-only `-AP`).
   - Low-power / cost-optimized alternate in the exact same socket: **`Quectel RM255C-GL`** (3GPP Rel-17 5G SA RedCap, `223/123 Mbps`, `1T2R`, lower active/standby power, LTE Cat 4 fallback) and `EM060K-GL` (4G LTE-A).
   - **Forward compatibility:** Standard `M.2 Key-B 3052` mechanical/electrical footprint with `USB 3.0` + `USB 2.0` + `1.8 V` PCM + `RI` + `USIM` + `3.7 V` power accepts **future commercial 3GPP Release 19 Sub-6 M.2 Key-B modules (`2027–2028`)** with zero carrier redesign.
2. **Zero-DMA `USB 3.0` + `USB 2.0` Isolation Under `SW1` (`KILL_SW_CELL`):**
   - **`USB30_HOST2` (`5 Gbps`):** Route `C42/D42/D41/E41` with `2× 100 nF` AC coupling capacitors on `U1` TX through **`U47`** (`TI TMUXHS4212IRKSR`, 20-pin VQFN, `TI SLASEP7A`, single `1.8 V` supply from `1V8_AON`, mandatory reserved pins `1` and `10` tied to `1V8_AON`, `SEL` pin `9` tied LOW, `OEn` pin `2` driven push-pull by `U39A` `KILL_CELL_ACTIVE_H` = active-supply shutdown `ISTDN <= 5 µA` / `IHIZ,HS <= 5 µA` when `SW1=OFF`; note `HD3SS3212IRKSR` is **not** a `1.8 V` drop-in alternate because it requires `2.7–3.6 V` and level-shifted `OEn`). Power `U1` Combo PHY rails `H34` (`RK806S-5 PLDO2` `VDD_USB3_PHY_1V8` + ferrite) and `J36` (`RK806S-5 PLDO1` `VDD_USB3_PHY_0V85` + ferrite, independent of CPU DVFS).
   - **`USB20_HOST0` (`480 Mbps`):** Route `AW6` (`DP`) / `AV6` (`DM`) through `U10` (`TS3USB221ARSER`, `OE` pin `6` driven by `U39A` `KILL_CELL_ACTIVE_H`), preserving mandatory AT/diagnostic/firmware/EDL access and compatibility with USB 2.0-only RedCap cards. Note split companion topology (`xHCI` `USB30_HOST2` for SS vs `EHCI` `USB20_HOST0` for HS/EDL).
   - **Zero PCIe exposure:** Do **not** route PCIe lanes to `U4`; cellular traffic remains strictly USB-only (`BASEBAND_DMA_EXPOSED` stays blocked).
3. **Power Delivery (`VCC_BB_3V7` & `VDD_BB_1V8_SW`):**
   - Supply M.2 `VCC` (`3.135–4.40 V`, `3.7 V` nominal, `>= 3.0 A` continuous / `4.0 A` peak on `RM255C-GL`, `< 100 mV` ripple, `2× 220 µF` low-ESR polymer bulk + MLCC array) through **`U9` (`TI TPS259470ARPWR`, `TI SLVSFC9C`, `>= 5.5 A` continuous true reverse-current blocking ideal-diode eFuse)** derived from `VSYS_NVDC`: `RON = 28.2 mΩ` typ / `45 mΩ` max (`-40..+125 °C`), `EN/UVLO` hardware-gated by `SW1`, adjustable hardware **`OVLO = 4.30 V` nom (`4.229–4.385 V` max `< 4.40 V`, `1.2 µs` typ)** protecting `U4` against `BQ25890` `REG06` POR/watchdog/pre-charged `4.35 V` pack overvoltage, adjustable `dV/dt` soft-start into `440 µF` bulk, and `ILIM = 5.0 A` (`RILM = 665 Ω 1%`). Mandatory `M4` EC policy caps `BQ25890 REG06 <= 4.192 V` (`4.144 V` recommended) and enforces low-battery TX back-off (`VBAT_SENSE < 3.65 V`) / cellular inhibit (`VBAT_SENSE < 3.55 V`). Rev B bench bring-up uses USB-PD `9 V/3 A` (`27 W`) or `12 V/3 A` (`36 W`) input to absorb `~6 W` typical / `~10 W` peak Sub-6 bursts alongside `U5`/`U29` coexistence de-rating.
   - Generate `SW1`-gated **`VDD_BB_1V8_SW`** via **`U48` (`TPS22918DBVR`, already in BOM)** off `1V8_AON` (`0 µA` back-powering when `SW1=OFF`) to source all `U4`-side `1.8 V` pull-ups (`FULL_CARD_POWER_OFF#` pin `6`, `W_DISABLE1#` pin `8`, `WAKE_ON_WAN#` pin `23`).
4. **Audio PCM, Control Sidebands & Wake-on-Ring Isolation:**
   - Retain [ADR 0009](0009-v1-software-stack-and-rev-b-interface-delta.md) `U44` (`TXU0304PWR` `3+1`, `SW1`-gated `OE` + `10 kΩ` PD) → `U45` (`TMUX1574PWR` `2:1` mux) → `U8` (`ES8316`) for `1.8 V` PCM voice, behind **`4× 0 Ω` DNP straps (`R_PCM_CLK/DIN/DOUT/SYNC`)** kept **DNP** on `RM520N-GL` and default/unverified `RM255C-GL` builds because M.2 pin `24` defaults to `VDDIO_1V8` (`50 mA` power output) on both SKUs.
   - Replace `U46` with **`SN74LVC1G32DBVR` (2-input positive-OR gate, `TI SCES219W`, `Ioff`-rated, `1V8_AON` in `dom_ec`)**: `Y = BB_WAKE_ON_WAN_N OR KILL_CELL_ACTIVE_H` → `U3.PC5` (`WKUP5`/`EXTI5`, `GPIO_ACTIVE_LOW`), with pin `23` `10 kΩ` PU on **`VDD_BB_1V8_SW`** so `SW1=OFF` holds `PC5=1` (de-asserted HIGH, zero phantom wake edge, `0 µA` back-powering).
   - Terminate M.2 control inputs with zero off-state back-powering: pin `6` (`FULL_CARD_POWER_OFF#`, internal `100 kΩ` PD) `10 kΩ` PU to `VDD_BB_1V8_SW` + open-drain NFET from `U3.PB15` (pin `36`, sequenced `>= 20 ms` after `VCC_BB_3V7`); pin `8` (`W_DISABLE1#`) `10 kΩ` PU to `VDD_BB_1V8_SW` + open-drain NFET from `U3.PB10` (pin `29`); pin `67` (`RESET#`, internal `1.8 V` PU) open-drain NFET from `U3.PA1` (pin `15`).
   - **Verified `M1` 75-pin disposition:** All 75 positions (`1..75`, including notch `12–19`, `USIM1`/`USIM2`, `CONFIG_0..3`, PCIe NC, PCM, RF connectors) are cross-checked per SKU (`RM520N-GL` V1.0 released & `RM255C-GL` V1.0.0 preliminary) in `designs/phase4a-carrier/rev-b-delta/silicon-bsdl-audit.json`; final `ComponentTruth` JSON pinning (`U4`/`U9`/`U46`/`U47`) executes in `M2` Stage A.
5. **Phase 6 EVT1 Selection & Explicit mmWave Non-Goal:**
   - **Phase 6 pocket EVT1 (`73×152×9.8 mm`)** keeps full optionality between **full Sub-6 5G (`4×4 MIMO`, revised `~$450+` BOM target)** and **5G RedCap (`1T2R`, near `$295` `PROD-BOM-01` target)** until Phase 5 bench thermal, battery, SAR, and VoLTE/VoNR measurements quantify the exact trade-off.
   - **mmWave (`24–40 GHz`) remains explicitly out of scope for v1:** Requires NDA-locked phased-array `QTM` antenna modules (`O3`), `> 10 W` peak bursts, and PCIe Gen3/4 lanes beyond zero-DMA `USB 3.0`.

## Alternatives Considered

- **Keep Mini-PCIe `EG25-G` (4G LTE Cat 4 only):** Lowest immediate delta, rejected because `$89` buys a dated non-CA LTE radio with no 5G upgrade path.
- **Dual-qualify Mini-PCIe for `EG25-G` + `RG255C-GL` (RedCap only):** Low power and 2 antennas, rejected because it permanently caps the carrier at `223/123 Mbps` RedCap with no full-speed Sub-6 or Rel-19 eMBB path.
- **Wait for NDA-gated `RM550V-GL` / `RM551E-GL` / `FN990D`:** Rejected because full pinouts/integration manuals currently require corporate NDAs (`O3` violation) and stall pre-order design.
- **Route PCIe Gen3 to `U4` for >5 Gbps / mmWave:** Rejected because direct PCIe violates `PROD-SEC-02` zero-DMA isolation (unless wrapped in strict IOMMU policies) and exceeds pocket thermal/battery budgets.

## Consequences & Verification Hooks

- **Hardware (`M1`–`M2`):** Requires `M1` pin-level verification of `RM520N-GL`/`RM255C-GL` M.2 Key-B specs, `U47` selection & datasheet truth pinning, `90 Ω` differential `USB 3.0` routing + `100 nF` AC caps in `kicad-revb/`, and `sec-arch-mcp` verification covering `Usb3`, `Usb2`, `I2s`, and `Gpio` under `SW1`.
- **Software (`M5`):** `openphone-killswitchd` and `ModemManager` configs expand to cover `qmi_wwan`/`cdc_mbim` USB 3.0 + USB 2.0 teardown and 5G SA/NSA + VoNR/VoLTE profiles alongside `EG25-G` compatibility.
- **Cost & Supply (`M3`):** Rev B BOM ladder (`bom-cost-ladder.svg` and `DESIGN-BRIEF.pdf`) explicitly reports **both** full Sub-6 5G (`RM520N-GL`, higher proto/volume unit cost) and 5G RedCap (`RM255C-GL`) tiers against the historical `$295` `PROD-BOM-01` target.
- **Frozen Archive:** Rev A.2 (`rev-a-release/`, `kicad/`, `gate1-review-pack/`) remains unchanged as the verified `EG25-G` Mini-PCIe baseline.
