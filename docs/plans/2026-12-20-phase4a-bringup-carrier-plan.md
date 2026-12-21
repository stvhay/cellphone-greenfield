# Phase 4a Plan — 6-Layer Non-HDI Bring-Up Carrier DevBoard

**Status:** Committed execution plan (`2026-12-20`)  
**Parent Roadmap:** [ROADMAP.md](../../ROADMAP.md) (`Phase 4a`)  
**Product Baseline:** [PRODUCT.md](../../PRODUCT.md) · [ADR 0006](../adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](../adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)  
**Sibling Anchors (Read-Only):** `electronics-part-finder` (`epf @ bcf7f41`, M3 offline `611,138`-part JLCPCB/LCSC SQLite mirror + M5 active) · `sculta-variants` (`38d9860`, `sculta-2d @ 8bfdd23` Phase 2.2 Hanan A\* / Sugiyama / `rstar` labeler)

---

## 1. Goal & Explicit Non-Goals

**Goal:** Design, verify across all 6 native `cellphone-greenfield` verifiers (`phone-orch`) and live `knuth` solvers (`ngspice`, `ElmerSolver`, `dtc+QEMU+Renode`), and prepare for fabrication a **6-layer FR-4 non-HDI bring-up carrier devboard** validating the real OpenPhone v1 chipset (`RK3588S` + `RK806S-5` + `STM32U575` + staged `MIKROE-6559` RoT + `EG25-G` + `FUSB302BMPX` + `BQ25792RQMR` + `ES8316`), all 5 physical anti-back-powering kill switches, power sequencing, USB-C PD + battery charger, and test points / current-sense shunts before committing to Phase `4b`'s 10-layer `2+N+2` HDI pocket mainboard.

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
| **Battery Charger (JEITA)** | `BQ25792RQMR` | `QFN-29(4x4)` | JLCPCB: `6,555` pcs @ `$1.26` | Mainline Linux `bq257xx`, 1–4S buck-boost, NTC/JEITA, I²C |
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
| **`4a-1` Carrier Contract Bundle** | `M` | `12–19m` | Create `designs/phase4a-carrier/` (`phone-budget.json` using `standard_4l_6l` 6L rulepack, `electrical-intent.json` wired with real `RK3588S`/`RK806S-5`/`STM32U575`/`MIKROE-6559`/`EG25-G`/`FUSB302BMPX`/`BQ25792RQMR`/`ES8316` rails, sequencing DAG, I²C/SPI bus map, 5 kill switches + test points/shunts, sanitized `PartRecord` + `ComponentTruth` packs). | `phone-orch eval` passes `6/6` native verifiers (exit `0`, silent-clean); live `knuth` `ngspice`, `ElmerSolver`, and `dtc+QEMU+Renode` checks pass against the `4a` bundle. |
| **`4a-2` Pinout, Openness & M5 BOM Closure** | `L` | `28–58m` | Populate `epf` openness DB (`epf openness sync`), source missing Wi-Fi/BT, LPDDR4X/5, UFS/eMMC, GNSS, camera, and display parts, run quote-verified datasheet/pinmap checks for `RK3588S`/`RK806S-5`/`BQ25792`/`FUSB302`/`ES8316`/`STM32U575`, and lock `5/100` BOM build ladder via `epf` M5 `bom.yaml`/`bom.lock.json` (plus `FU-001` bridge post-M5). | Zero `PINOUT_UNVERIFIED`, zero `UNKNOWN_OPENNESS`, zero unmitigated `ERRATA_UNMITIGATED`; `epf verify-symbol` & `phone-orch` both exit `0`; `RK3588S` pinout provenance verified (`FU-009`). |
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
| `FU-010` | Non-blocking P3 polish from Phase 3 Opus PASS review | **Incorporate** | Close in `4a-3` alongside architecture plates |
| `FU-007` | Bare-IC `TROPIC01 QFN-32` / OpenTitan supply allocation | **Defer** | Phase `4a` uses stocked `MIKROE-6559`; re-trigger before Phase `4b` HDI freeze |

---

## 6. Assumptions, Residual Risks & Re-Plan Triggers

- **Assumptions:** `RK3588S2` is pin-compatible with `RK3588S` (`FCCSP-1253L(17x17)`) — verify explicitly in `4a-2` before ordering. JLCPCB offline mirror row timestamps for `RK3588S` (`2026-09-21`) and `RK806S-5` (`2026-10-11`) are marked `is_stale=true` — refresh live distributor stock before committing purchase orders.
- **Residual Risks:** `RK3588S` 0.4 mm BGA escape fanout on a 6L FR-4 board can be tight (mitigate by validating fanout rules in `4a-4`; allow upgrading `4a` carrier to 8L through-hole/1+N+1 only if needed). `AP6256` and `EG25-G` are absent from the JLCPCB mirror and must be sourced via DigiKey/Mouser/direct distributors.
- **Re-Plan Triggers:**
  1. `RK3588S` public pinout/BSDL proves incomplete or `RK3588S` + `RK3588S2` stock disappears → pivot to fallback `i.MX8M Plus` (`ADR 0007`) or watchlist `i.MX95` if `neoisp` lands.
  2. `6L` FR-4 non-HDI escape routing fails DRC for `FCCSP-1253L` → re-plan `4a` stackup to `8L` `1+N+1` or use a carrier-on-SOM interim bring-up adapter.
  3. `Sculta-EDA 3A.1` remains behind Gate 2 when `4a-4` starts → proceed with direct KiCad schematic/PCB generation + `kicad-cli` / `knuth` `freerouting-cli` without stalling Phase `4a`.
