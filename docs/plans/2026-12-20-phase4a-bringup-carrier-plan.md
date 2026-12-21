# Phase 4a Plan — 6-Layer Non-HDI Bring-Up Carrier DevBoard

**Status:** Committed execution plan (`2026-12-20`)  
**Parent Roadmap:** [ROADMAP.md](../../ROADMAP.md) (`Phase 4a`)  
**Product Baseline:** [PRODUCT.md](../../PRODUCT.md) · [ADR 0006](../adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](../adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)  
**Sibling Anchors (Read-Only):** `electronics-part-finder` (`epf @ bcf7f41`, M3 offline `611,138`-part JLCPCB/LCSC SQLite mirror + M5 active) · `sculta-variants` (`38d9860`, `sculta-2d @ 8bfdd23` Phase 2.2 Hanan A\* / Sugiyama / `rstar` labeler)

---

## 1. Goal & Explicit Non-Goals

**Goal:** Design, verify across all 6 native `cellphone-greenfield` verifiers (`phone-orch`) and live `knuth` solvers (`ngspice`, `ElmerSolver`, `dtc+QEMU+Renode`), and prepare for fabrication a **6-layer FR-4 non-HDI bring-up carrier devboard** validating the real OpenPhone v1 chipset (`RK3588S` + `RK806S-5` + `STM32U575` + staged `MIKROE-6559` RoT + `EG25-G` + `FUSB302BMPX` + `BQ25890RTWR` [superseded `BQ25792RQMR`] + `ES8316`), all 5 physical anti-back-powering kill switches, power sequencing, USB-C PD + battery charger, and test points / current-sense shunts before committing to Phase `4b`'s 10-layer `2+N+2` HDI pocket mainboard.

**Explicit Non-Goals (Phase `4b` Scope):**
- Pocket form-factor enclosure compression (`73.0 × 152.0 × 9.8 mm`), CNC aluminum midframe RF slit tuning, or SAR chamber testing.
- Bare `TROPIC01 QFN-32` / OpenTitan IC soldering on `4a` (use stocked `MIKROE-6559` click socket + OpenTitan FPGA SPI header; bare-IC allocation stays tracked in `FU-007`).
- IP54/IP55 gasket and acoustic membrane closure.
- `lab-mcp` physical bench automation (`Phase 5`).

---

## 2. Live-Verified Phase 4a Chipset & Sourcing Baseline

Queried read-only from `epf @ bcf7f41` offline JLCPCB/LCSC SQLite mirror (`611,138` parts, synced `2026-12-21T04:31Z`) plus Phase 0 sanitized DigiKey v4 snapshots (`examples/phase0-sourcing/`):

| Subsystem | Selected Part | Package | Live Stock & Price | Mainline / Openness Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Application Processor** | `RK3588S` (`C7422743`) / alt `RK3588S2` | `FCCSP-1253L(17x17)` | JLCPCB: `36` pcs @ `$51.88` + `157` pcs (`RK3588S2`) @ `$54.31` (**`193` combined**) | `ADR 0007`: `B1` `rk3588_ddr_*` + `B2` `mali_csffw*` disclosed; `panthor`, `rocket` NPU |
| **Companion PMIC** | `RK806S-5` (`C49174044`) *(alt: `RK806M-2`, `108` pcs)* | `QFN-68(7x7)` | JLCPCB: `1,125` pcs @ `$1.66` (`@100`) / `$1.49` (`@1k`) | Replaces placeholder `PMIC-MAIN-REF`; mainline Linux `rk806`/`rk808` |
| **Embedded Controller** | `STM32U575RIT6` *(alt: `STM32U575CGU3`)* | `LQFP-64` *(or `UFQFPN-48`)* | DigiKey/Mouser stocked (`RIT6`); JLCPCB `17` pcs (`CGU3`) @ `$13.36` | Zephyr mainline (`<= O1`), manages kill switches & power sequencing |
| **Open Root of Trust (staged)** | `MIKROE-6559` + OpenTitan FPGA SPI header | Click module socket + 0.1" header | DigiKey: `49` pcs @ `$19.00` *(Phase 0 snapshot)* | `O0`; bare `TROPIC01 QFN-32` tracked in `FU-007` prior to Phase `4b` |
| **Cellular Baseband** | Quectel `EG25-G` | Mini-PCIe / LGA carrier socket | Phase 0 verified replacement for obsolete `LARA-R6001D` | `O2`, USB-isolated (zero AP DMA), hardware kill switch |
| **USB-C PD Controller** | `FUSB302BMPX` | `WFQFN-14(2.5x2.5)` | JLCPCB: `6,809` pcs @ `$0.45` | Mainline Linux `fusb302` driver |
| **Battery Charger (JEITA)** | ~~`BQ25792RQMR`~~ → **`BQ25890RTWR`** *(superseded in Slice `4a-1`, §7)* | `QFN-29(4x4)` → `WQFN-24-EP(4x4)` | JLCPCB: `6,555` (`BQ25792`) / `7,868` pcs (`BQ25890RTWR`, `C130451`) | Public TI `SLUSC86D`; Linux mainline `bq25890_charger.c` (v4.3+); Zephyr `charger_bq2589x.c` needs `bq25890` port |
| **USB-C / I/O ESD Array** | `TPD4E05U06DQAR` | `USON-10(1x2.5)` | JLCPCB: `228,786` pcs @ `$0.046` | IEC 61000-4-2 TVS protection |
| **Audio Codec** | `ES8316` | `QFN-32-EP(4x4)` | JLCPCB: `5,078` pcs @ `$0.47` | Mainline `snd-soc-es8316`; drives speaker/mic + kill-switch-gated `SHOULD` 3.5 mm TRRS jack |

*Open gaps to source in Slice `4a-2`:* Wi-Fi/BT module (`AP6256` returned `0` hits on JLCPCB mirror — check DigiKey/Mouser/mainline `brcmfmac` or `rtw88`/`mt7921` options), 16 GB LPDDR4X/5 IC, UFS/eMMC IC, GNSS module, camera sensor, and MIPI-DSI panel connector.

---

## 3. Sibling Toolchain Strategy (Zero Blocking Wait)

1. **`electronics-part-finder` (`epf @ bcf7f41`):**
   - **Usable immediately:** M3 offline `611k`-part JLCPCB SQLite mirror (`< 10 ms` local lookup), live DigiKey/Mouser adapters (`3` `dev-pass` keys live), M2a quote-verified PDF datasheet slicing, M2b BSDL/IBIS/pinmux parsers & `epf verify-symbol`, and M4 openness engine (run `epf openness sync` to populate `~/.local/share/epf/openness/upstream.sqlite`).
   - **Merging soon:** M5 BOM/pricing/lockfile (`epf.bom.lock.v1`) and `PinMap`-diffed alternates across 3 active worktrees (`t3/m5-pricing-lockfile`, `t3/m5-bom-audit-alternates`, `t3/m5-bom-io-adapters`).
   - **Reciprocal bridge (`FU-001`):** Tracked in [docs/epf-handoff-contract.md](../epf-handoff-contract.md) (Migration v4 `esd_clamp_to_rail`, `ground`/`rf` pin directions, DigiKey `//` URL fix, `epf export`, `--format sculta-lint`). Apply in `epf` after M5 merges — does **not** block authoring `4a-1`.

2. **`sculta-variants` (`38d9860` / `sculta-2d @ 8bfdd23`):**
   - **Usable immediately:** `sculta-2d` Phase 2.2 shipped `HananAStarRouter`, `LayeredSugiyamaSeeder`, `rstar` multi-slot labeler, and `layout(mode="layered")` — ideal for generating Phase `4a` block diagrams, power-tree sequencing graphs, and kill-switch isolation plates with `.sculta-meta.json` v1.0.
   - **Queued behind Gate 2:** `Sculta-EDA` `3A.1` (`sculta-variants/docs/12-sculta-eda-architecture-notes.md`) waits on `sculta-2d` Phases 2.3–2.4. Keep Phase `4a` design truth in strictly validated `phone-contract` JSON (`designs/phase4a-carrier/`) so it feeds either `Sculta-EDA 3A.1` (once ready) or direct KiCad + `kicad-cli` / `freerouting-cli` on `knuth` with zero rework.

---

## 4. Ordered Phase 4a Execution Slices (`effort-calibration` Baseline)

| Slice | Tier | Active Min (`P50–P85`) | Deliverables | Objective Verification Gate |
| :--- | :---: | :---: | :--- | :--- |
| **`4a-1` Carrier Contract Bundle** | `M` | `12–19m` | Create `designs/phase4a-carrier/` (`phone-budget.json` using `standard_4l_6l` 6L rulepack, `electrical-intent.json` wired with real `RK3588S`/`RK806S-5`/`STM32U575`/`MIKROE-6559`/`EG25-G`/`FUSB302BMPX`/`BQ25890RTWR`/`ES8316` plus `TPS62A06DRLR`/`TS3USB221ARSER`/`TXU0304PWR`/`TS5A3159ADBVR`/`TPS22918DBVR`/`SN74LVC1G08DBVR` rails, sequencing DAG, I²C/SPI bus map, 5 kill switches, sanitized `PartRecord` + manifest-pinned `ComponentTruth` packs; bench shunts/test points deferred to `4a-2`). | `phone-orch eval` passes `6/6` native verifiers (exit `0`, `0` errors, exact `18` honest L2 warnings + `119/119` negative self-tests); live `knuth` `ngspice`, `ElmerSolver`, and `dtc+QEMU+Renode` checks pass against the `4a` bundle. |
| **`4a-2` Pinout, Openness & M5 BOM Closure** | `L` | `28–58m` | Populate `epf` openness DB (`epf openness sync`), source missing Wi-Fi/BT, LPDDR4X/5, UFS/eMMC, GNSS, camera, and display parts, add bench current-sense shunts and test points during schematic capture, run quote-verified datasheet/pinmap checks for `RK3588S`/`RK806S-5`/`BQ25890RTWR`/`FUSB302`/`ES8316`/`STM32U575`, and lock `5/100` BOM build ladder via `epf` M5 `bom.yaml`/`bom.lock.json` (plus `FU-001` bridge post-M5). | Zero `PINOUT_UNVERIFIED`, zero `UNKNOWN_OPENNESS`, zero unmitigated `ERRATA_UNMITIGATED`; `epf verify-symbol` & `phone-orch` both exit `0`; `RK3588S` pinout provenance verified (`FU-009`). |
| **`4a-3` Architecture Plates & Verifier Polish** | `M` | `12–19m` | Render Phase `4a` system block, power-tree, and kill-switch isolation plates using `sculta-2d @ 8bfdd23` (`figure` pack + `layout("layered")` + `.sculta-meta.json` v1.0) and close non-blocking `FU-010` P3 verifier polish (`phone-orch` dedup key, draft stale-lockfile/manifest date handling, `subcode: None` delta entries). | Plates export with `0` collisions/errors and clean `.sculta-meta.json` v1.0; `make check && make test-tools && make phase3-dry-run` green. |
| **`4a-4` Schematic, 6L Layout & Fab Release** | `XL` *(split `M`/`L`)* | `98–240m` *(+ external fab/shipping wait)* | Synthesize schematic & 6L non-HDI PCB layout via `Sculta-EDA 3A.1` (if Gate 2 cleared) or KiCad + `freerouting-cli` on `knuth`; finalize `.sculta-lock.json` (`lock_status="final"`, explicit ISO date); export Gerber/IPC-2581/BOM/CPL package. | `kicad-cli` headless ERC/DRC `100%` pass; `phone-orch` `0` L1 errors across all 6 native verifiers; Layer 4 blind EE sign-off; 5–10 physical `4a` devboards ordered. |

*External / physical waits (separate from agent minutes):* datasheet downloads, `epf openness sync` git clone bandwidth, bare `TROPIC01` vendor inquiries (`FU-007`), PCB/PCBA fab, shipping, and bench bring-up inspection.

---

## 5. Follow-Up Triage (`.agents/FOLLOWUPS.md`)

| ID | Summary | Disposition | Target / Trigger |
| :--- | :--- | :--- | :--- |
| `FU-008` | Formalize `PRODUCT.md` (`SHALL` vs `SHOULD`) | **Resolved** | Completed in [PRODUCT.md](../../PRODUCT.md) |
| `FU-009` | Verify `RK3588S` (`C7422743`) stock/pinout; monitor `NXP i.MX95` | **Incorporate** | JLCPCB stock verified (`36` `RK3588S` + `157` `RK3588S2` + `1,125` `RK806S-5`); complete pinout/BSDL provenance in `4a-2` |
| `FU-001` | Reciprocal `epf` bridge (Migration v4, `epf export`, `--format sculta-lint`) | **Incorporate** | Updated [epf-handoff-contract.md](../epf-handoff-contract.md); apply in `epf` after M5 merges (`4a-2`) |
| `FU-010` | Non-blocking P3 polish from Phase 3 Opus PASS review | **Resolved** | Closed in Slice `4a-3b` (`bf53461`) alongside `sculta-2d` plates (`4a-3a`) |
| `FU-007` | Bare-IC `TROPIC01 QFN-32` / OpenTitan supply allocation | **Defer** | Phase `4a` uses stocked `MIKROE-6559`; re-trigger before Phase `4b` HDI freeze |

---

## 6. Assumptions, Residual Risks & Re-Plan Triggers

- **Assumptions:** ~~`RK3588S2` is pin-compatible with `RK3588S`~~ — **DISPROVEN in Slice `4a-2` (`FU-009`):** `AN37`/`AN38` are `VSS` on `RK3588S` vs `MIPI_CSI0_CLK1P/N` on `RK3588S2` (`SLICE-4A-2-REPORT.md`); removed from `pin_compatible_alternates` and guarded in `scripts/check_phase4a_bom.py`. JLCPCB offline mirror row timestamps for `RK3588S` (`2026-09-21`) and `RK806S-5` (`2026-10-11`) are marked `is_stale=true` — refresh live distributor stock before committing purchase orders.
- **Residual Risks:** `RK3588S` 0.4 mm BGA escape fanout on a 6L FR-4 board can be tight (mitigate by validating fanout rules in `4a-4`; allow upgrading `4a` carrier to 8L through-hole/1+N+1 only if needed). `AP6256` and `EG25-G` are absent from the JLCPCB mirror and must be sourced via DigiKey/Mouser/direct distributors.
- **Re-Plan Triggers:**
  1. `RK3588S` public pinout/BSDL proves incomplete or `RK3588S` + `RK3588S2` stock disappears → pivot to fallback `i.MX8M Plus` (`ADR 0007`) or watchlist `i.MX95` if `neoisp` lands.
  2. `6L` FR-4 non-HDI escape routing fails DRC for `FCCSP-1253L` → re-plan `4a` stackup to `8L` `1+N+1` or use a carrier-on-SOM interim bring-up adapter.
  3. `Sculta-EDA 3A.1` remains behind Gate 2 when `4a-4` starts → proceed with direct KiCad schematic/PCB generation + `kicad-cli` / `knuth` `freerouting-cli` without stalling Phase `4a`.

---

## 7. Slice `4a-1` Engineering Review Addendum (`2026-12-21`)

Following four independent `codex / gpt-6.3-astra` reviews (pass 1 on `8650fe5`, passes 2–4 on staged updates), Slice `4a-1` (`designs/phase4a-carrier/`) was upgraded to manifest-pinned, datasheet-verified engineering truth:

- **Charger upgrade (`BQ25792RQMR` → `BQ25890RTWR`, `C130451`, `7,868` pcs):** Public TI datasheet `SLUSC86D`, higher stock, and mainline Linux `drivers/power/supply/bq25890_charger.c` (v4.3+; upstream Zephyr `charger_bq2589x.c` registers `bq25896`/`sy6970` and requires a `bq25890` port — marked `partial`). Ratings (`§8.3 p.9`, `§8.5 p.11`): `5 A` converter max, `6 A` continuous / `9 A <= 1 s` BATFET, `RON(BATFET) = 19 mΩ` max across `-40..+125 °C` (`11 mΩ` typ / `13 mΩ` max at `25 °C`). Unloaded adapter regulation (`ISYS = 0 A`): `3.50–4.42 V`; loaded bench adapter sets `SYS_MIN = 3.7 V` (`REG03[3:1]=111`, `Table 9-12 p.39`) assuming USB-PD `>= 5 V/3 A` (`15 W+`) or `9 V/3 A` (`27 W`) with `IINLIM`/`VINDPM` above steady demand for loaded `VSYS >= 3.55 V` (supplement mode per `§9.2.6.3` regulates `30 mV` minimum `VDS` at low current, transitioning to `IBAT × RON(BATFET)` full conduction). Cutoff measurement point: `VBAT_SENSE` Kelvin-sensed at `U6` `BAT` pins `13/14` (`3.55 V` LTE TX cutoff → `VSYS >= 3.387 V` at `4.80 A` burst across `19 mΩ` max BATFET + `15 mΩ` PCB; `3.40 V` system UVLO with cellular shed). `U6` thermal burst loss raised to `480 mW` (`4.8² × 0.019 = 438 mW`). `REGN` isolated to `REGN_LDO`, I²C `0x6a`.
- **Added 12 support IC instances across 6 additional MPNs (`U9`–`U20`) plus 4 bench headers (`J4`–`J7`) = 26 total instances (15 total dated snapshots, 14 manifest-pinned PDF-verified `ComponentTruth` records, 13 rails, 29 pinmux entries, original `8650fe5` `D1`/`D2` UUIDs preserved):**
  - `TPS62A06DRLR` (`C22365365`, 6 A `2.2 MHz` buck, `137.5 °C/W` DRL, **`0.22 µH`** shielded inductor per `SLUSET0A Table 9-3 p.11` [`<= 15 mΩ` DCR and `>= 8 A` are engineering selections]) powering `EG25GGB-MINIPCIE` `VCC_3V3_BB` (`3.3 V ± 5%`). `Table 9-3` validates up to `3 × 47 µF` ceramic `COUT`, whereas Quectel `§3.5` requires `>= 470 µF` bulk bypass — Phase `4a` must qualify soft-start inrush (`HICCUP`) and loop stability across `3 × 47 µF` local MLCC + `470 µF` modem bulk cap. `SLUSET0A` p.5 lists `RDSON(HS) = 15 mΩ` typical at `VIN = 5 V, TJ = 25 °C` with **no guaranteed low-VIN max**; applying a `2.5×` allowance (`37.5 mΩ`) + `15 mΩ` DCR + `15 mΩ` PCB (`67.5 mΩ` budget) under OpenPhone's LTE-only policy (`AT+QCFG="nwscanmode",3`; Quectel `Table 25 p.48 / PDF p.49` labels `1,114 mA` LTE-FDD B7 as **`Typ.`**, so **`1,200 mA` is an assumed cap** pending Phase `4a` bench qualification across B1–B28, 3:1 VSWR, and max temp via the Slice `4a-2` shunt with EC TX throttle fallback) leaves `3.306 V` at `VBAT_SENSE = 3.55 V` (`+171 mV` above `3.135 V`; at `VSYS = 3.387 V`, `U9` may remain in PWM mode [`VIN(MIN)=3.363 V` per `§8.3.2 Eq. 1`], drawing **`4,525 mA`** combined under the declared-loss-reconciled `15.326 W` conservative budget [`15.263 W` / `4,507 mA` modeled efficiency floor] with **`+275 mA` electrical `VSYS_NVDC` headroom only** vs `4,800 mA` [equivalent to `~1.46 A` short-pulse total modem current if `U9` alone consumes the remaining bus budget; modem burst current remains capped at the assumed `1.20 A / 3.96 W` OpenPhone LTE-only design cap (`Quectel V1.3 p.15` specifies `+75 °C` operating / `+80 °C` extended module temperature, not a silicon `Tj_max`; `thermal-mec-mcp` uses an assumed `85 °C` proxy pending Phase `4a` bench thermal verification)] — **`+421 mA`** electrical headroom [`4,379 mA`] applies only if `U9` enters `100%` duty mode). `U9` thermal updated to `100 / 600 mW`; `6 A` + `>= 470 µF` sizing retained for `3.5 A` 2G bench bursts (`>= 3.60 V` or adapter).
  - `TS3USB221ARSER` (`C128396`, `SCDS277C`, `OE` abs max `7 V`, `S` pin 9 strapped low for port 1) high-Z USB 2.0 switch isolating baseband USB under `kill_sw_cell`.
  - `TXU0304PWR` (`C4364118`, `SCES935A`, **×2**: `U11` EC `SPI1` ↔ `U2`, `U20` AP `SPI0_M2` [`M37`/`M38`/`G39`/`M39` on `VCCIO1_1V8`] ↔ `U2`) dual break-before-make fixed-direction 4-bit SPI translators bridging 1.8 V ↔ 3.3 V `MIKROE-6559` (3.3 V Click, `42.9 × 25.4 mm`, primary provenance pinned to `Secure Tropic Click Schematic v101` + companion `ODD_TR01 Rev A.11`). Both `OE` pins (`U11.OE` ← `STM32 PB1` pin `27`, `U20.OE` ← `STM32 PB2` pin `28`) carry external 10 kΩ pull-downs (fail-closed Hi-Z); EC firmware enforces break-before-make handoff (de-assert `U11.OE` LOW → 10 µs → assert `U20.OE` HIGH before releasing AP `PB0`).
  - `TS5A3159ADBVR` (`C128405`, **`TI SCDS200F Rev F, Jan. 2018`**, ×2: `U12` for `TRRS_MIC_IN` → `LIN1`, `U19` for `MICBIAS` → `TRRS_MIC_BIAS`), both driven at `3.3 V >= 2.4 V VIH` by `kill_sw_mic`.
  - `TPS22918DBVR` (`C131941`, ×5) pass switches fed by voltage-matched upstream rails (`VDD_3V3_IO` → `U13`, `1V8_AON` → `U14`/`U17`, `RK806S-5` `BUCK6` `VDD_CAM_2V8_PRE` → `U15`, `RK806S-5` `BUCK9` `VDD_CAM_1V2_PRE` → `U16`).
  - `SN74LVC1G08DBVR` (`C7666`, `SCES217AA`, `U18`) unidirectional 2-input AND reset gate isolating `RK806S-5` bidirectional `RESETB` (avoids `§4.1.4` PMIC restart) from `STM32U575RIT6 PB0` (`EC_PB0_AP_RST_REL_H`, 10 kΩ pull-down fail-closed LOW) before driving `RK3588S NPOR`.
- **`RK806S-5` Rev 1.5 channel bindings, timing/frequency qualification, & simultaneous power balance:** Re-pinned `RK806S-5` to official `Rockchip RK806S Datasheet Rev 1.5 (Jul. 2024)` (`a76cfc84...`): `§2.1` p.12 orderable `RK806S-5`, partial verified bring-up subset of the 68-pin QFN incl. parallel `VCC1_B`/`VCC2_B`/`SW1_B`/`SW2_B` and `VOUT6`/`FB6`/`VOUT9`/`FB9`, `Table 4-3` p.31 hardware POR defaults & `0.96–1.04 ms`/slot order (`§3.3` p.19; `RK3588S` `min_delay_ms = 0.9` for 1-slot edges), `2.07 / 2.30 / 2.53 MHz` CCM (`§3.3` pp.19–22; modeled at `2.3 MHz` typ), `PLDO6`/`VCCIO` pin `20` (`300 mA` `§3.3` p.24) strictly separated onto internal `PMIC_VCCIO_1V8`, `4-wire SPI` init (`0xE8[2]=1`, `0xE9[5]=1`, + 2 dummy bytes). Assumed `84%` steady / `82%` burst aggregate efficiencies reconcile `U1` (`1,954 / 4,500 mW` core + `36 / 108 mW` `1V8_AON` I/O = `1,990 / 4,608 mW >= 1,986 / 4,608 mW` demand) + `U5` (modeled `8.826 W / 0.82 = 10.763 W`, `P_loss = 1.937 W < 2.0 W` `§3.2` p.17 max; declared thermal `620 / 1,940 mW` → `10.766 W` conservative) + `U9` (modeled `3.960 W / 0.88 = 4.500 W`; declared thermal `100 / 600 mW` → `4.560 W` conservative) = **`15.326 W`** conservative (`3.930 A` @ `3.90 V`; **`4.525 A <= 4.800 A`** [`+275 mA` headroom] in 88% PWM / **`4.379 A`** [`+421 mA` headroom] in 100% duty @ `3.387 V` min loaded `VSYS`; modeled efficiency floor `15.263 W` / `4.507 A`). Bench shunts/test points deferred to `4a-2`; `require_production_debug_lock: false` / `debug_fuse_locked: false` for bench bring-up.
- **Deterministic read-only exporter & hardened oracle (`119/119` negative self-tests):** `scripts/export_phase4a_parts.py` queries `jlcpcb.sqlite?mode=ro` directly without invoking `epf` CLI or `uuid4()` claim IDs and rejects non-finite prices (`parse_constant` + `math.isfinite` + `allow_nan=False`); `scripts/check_phase4a_carrier.py` enforces exact `EXPECTED_MANIFEST_DOCS`/`EXPECTED_TRUTH_REVISIONS`/`EXPECTED_COMPANION_DOCUMENTS`, per-truth pin/rail uniqueness, `PartRecord.package.name` & `pin_count` reconciliation, crash-proof ASCII-decimal `pin_id` validation, `body_bounds_mm` thermal limits (`tj_max_degc`/`thermal_theta_ja_degc_per_w`), truth `decoupling_rules`/`sequencing_edges`/unmitigated `errata` checks, exact 22 required `RK806S-5` pins & `VCCIO` pin `20` separation, `RK3588S` `1V8_AON` I/O power pins, all 28 supply/ground/special pins (incl. `FUSB302BMPX` `VBUS_USB_C`/`USB_CC` pin domains), all 10 `strapping_role` locks, switching-node `VSYS_NVDC` and `TPS62A06DRLR` `FB` `0.63 V` voltage ceilings, `VIN_SW` upstream+downstream pass-switch envelopes, exact 26 instances & locked `8650fe5` UUIDs, exact rectangular `board_outline_mm.outer_polygon`, exact 11 keepouts inside `board_outline_mm`, layer/Z consistency, unconditional 3D overlap checks, mounting-hole intersections, XY+Z shield containment + non-member exclusion + pairwise shield-to-shield overlap, exact 13-rail `source_ref`/`sinks[]` topology, pass-switch `v_tol_pct` continuity, exact 12 sequencing edges, independent `U1` core check + unified per-sink shared-rail demand conservation (`max(declared, truth i_typ_ma)` per sink), `U5`/`U6`/`U9` thermal loss + `LTE` `1,200 mA` burst floor + dynamic loaded `VSYS_NVDC` sag balance (both 88% PWM and 100% duty), exact 5 kill switches & exact `isolated_signals`, exact 5 high-speed bus pair sets & global net uniqueness, exact 29 pinmux entries with full controller+peer physical pin backing (plus reset/USB2/mic isolation chains), total-order warning field validation (`summary.warnings == len(warnings) == 18`), and **`119/119` negative self-tests**.
