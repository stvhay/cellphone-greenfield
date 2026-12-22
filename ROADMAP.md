# Phased Execution Roadmap

Effort estimates follow the empirical `effort-calibration` baseline (`XS`–`XL` tiers, `P50–P85` active agent minutes, LLM/tool turns, peak context, output+think and cache-read tokens). **Agent execution time** and **external/physical waits** are strictly separated; no human calendar durations are used.

---

## 1. Phase Sequence & Milestones

### Phase 0 — Contract & Silicon Truth Spine
- **Deliverables:**
  1. `cellphone-greenfield` contract, Draft 2020-12 schemas, examples, and pure-stdlib validator *(completed in this repository)*.
  2. `electronics-part-finder` (`epf` / `epf-mcp`, unified per [ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md)): multi-distributor search, normalized caching, lifecycle/alternates, CAD/datasheet URLs, PDF/BSDL/pinmux CSV extraction, citation-backed `part-record.json` & `component-truth.json` exporters, openness/mainline driver checker, and live SoC rubric scorer across i.MX8M Plus/i.MX95, RK3588S/RK3566, and TI AM62P/AM67A.
- **Exit Gate:** `make validate` green; `electronics-part-finder` (`epf`) emits schema-valid, cross-checked records for the selected v1 SoC, PMIC, cellular module, open RoT, and Zephyr EC with zero `PINOUT_UNVERIFIED` errors.

### Phase 1 — ECAD/MCAD Authoring Loop
- **Deliverables:**
  1. `Sculta-EDA` `3A.1` (Stages 1 + 2 + 4 from `sculta-variants/docs/12-sculta-eda-architecture-notes.md`): typed part-catalog loader consuming `component-truth.json`, `Semantic Netlist IR` ERC, readable schematic projection, 2.5D constrained placement, deterministic-UUID `.kicad_pcb` + Specctra `.dsn`/`.ses` export, and Stage 4 physics-proxy audit.
  2. Bidirectional `mechanical-contract.json` ↔ `.sculta-meta.json` v1.0 bridge between `Sculta-EDA` and 3D `sculta`.
- **Exit Gate:** `kicad-cli` headless ERC/DRC passes 100% across `Sculta-EDA` reference boards; a parametric smartphone enclosure + dummy mainboard round-trips `keepouts_3d` and `board_outline_mm` cleanly with zero `sculta` manifold failures (`WT=ok NM=0`).

### Phase 2 — Electrical, Security & Firmware Verifiers
- **Deliverables:**
  1. `ee-verify-mcp`: power-tree/sequencing/Li-Ion safety DAG solver, `ngspice`/`Xyce` transient wrapper, HDI stackup impedance calculator, DC IR-drop/PDN checker.
  2. `sec-arch-mcp`: trust-domain/DMA isolation checker, anti-back-powering kill-switch ESD/bus-hang proof, RoT boot-chain & debug-fuse audit, sensitive-trace & BadUSB linter, `O0–O4` blob-policy gate.
  3. `fw-hil-mcp`: SoC pinmux/bank/clock constraint solver, deterministic netlist → `.dts`/`.dtsi` + Zephyr EC config codegen, `dtc` compile gate, `Renode`/`QEMU` boot smoke test.
- **Exit Gate:** Synthetic negative-test suites catch 100% of injected bugs (`RAIL_SEQ_CYCLE`, `BATT_SAFETY_MISSING`, `BASEBAND_DMA_EXPOSED`, `KILLSWITCH_BACKPOWER_PATH`, `KILLSWITCH_BUS_HANG`, `PINMUX_CONFLICT`, `BUS_ADDR_COLLISION`); positive fixtures pass with exit `0`.

### Phase 3 — RF, Thermal, DFM & System Orchestrator
- **Deliverables:**
  1. `rf-mcp`: `openEMS`/`Palace` 3D EM runner (digest-pinned `x86_64` Docker image on a remote `x86_64` Linux Docker host configured via `CG_SOLVER_HOST` via ephemeral SSH `docker run --rm`, [ADR 0005](docs/adr/0005-remote-solver-execution.md)) consuming `sculta` enclosure meshes + PCB ground + battery + head/hand phantom; `scikit-rf` `.s2p` pi/T matching; harmonic desense matrix.
  2. `thermal-mec-mcp`: `Elmer`/`CalculiX` passive thermal wrapper (remote `x86_64` Linux Docker host configured via `CG_SOLVER_HOST`, ephemeral SSH Docker batch image, [ADR 0005](docs/adr/0005-remote-solver-execution.md)) for skin, junction, battery charge; RSS tolerance stackup, FPC bend-radius, assembly-order, and acoustic-leak checks.
  3. `dfm-compliance-mcp`: HDI fab rulepacks (JLCPCB / PCBWay / Eurocircuits / AT&S class), IPC-2581/ODB++/Gerber/BOM/CPL export, ESD/battery/regulatory pre-compliance checklist.
  4. `phone-orch`: master `phone-budget.json` evaluator, incremental affected-verifier runner, lockfile gatekeeper, compact system-delta reporting.
- **Exit Gate:** Full closed-loop dry run over a multi-radio reference board executes end-to-end under `phone-orch`, emitting unified `verifier-report.json` aggregates with zero uncaught schema or unit mismatches.

### Phase 4 — Bring-Up DevBoard Digital Design & Gate 1 Review Package
- **Deliverables:**
  1. Complete `8L 1+N+1` HDI bring-up carrier devboard (`4a-1`..`4a-4` + pre-fab closure per `ADR 0008`, upgraded from `6L` FR-4 due to `FCCSP-1253L` `0.40 mm` BGA escape geometry): official 1,253-ball `RK3588S` pinout/ballmap (`FU-009`), complete support passives/decoupling (`Rev A.2`), high-speed impedance/skew & RF CPWG launch closure, symmetric Kelvin sensing & `U30` `>= 100 ns` I²C hold-time lock, and repo sanitization (removing hardcoded local paths, machine hostnames, and private LAN CIDRs with a permanent hygiene check in `make check`).
  2. **EE Review Package:** multi-page hierarchical schematic PDF (`kicad-cli sch export pdf`), procurement & engineering BOM tables (`BOM.csv`/`BOM.xlsx`/`BOM.md` + interactive `ibom.html` with LCSC/DigiKey SKUs, qty-5/100 pricing, stock cliffs, alternates, datasheet links), PCB fab & assembly drawing PDFs (`F.Fab`/`B.Fab`, 8-layer copper/drill plots, stackup/impedance spec, 3D `.step`/PNG renders), 3 `sculta-2d` architecture/power/kill-switch plates, DC IR/Kelvin report, 5-switch truth tables, 4-blob security summary, and `BRINGUP.md`.
  3. **Leadership & Marketing Package:** studio product renders of the `73.0 × 152.0 × 9.05 mm` CNC 6061-T6 aluminum enclosure (`cad/phone-v1-enclosure.sculta`, front/rear/3-quarter hero + exploded 15-part stackup showing `~4,530 mAh` replaceable battery & 5 physical kill switches + `kicad-cli pcb render` of the bring-up devboard), Executive Design & Program Brief (`DESIGN-BRIEF.pdf` covering verified specs, openness/security posture, qty-5 vs `$295` @ 100-unit economics, supply-chain risks, and itemized Phase 5 PO/equipment budget ask), and verified Marketing Copy Kit (`MARKETING-KIT.md` / one-pager).
- **Exit Gate (Gate 1 — Pre-Order Approval):** Zero Layer 1 errors across all 6 native verifiers (`ee-verify`, `sec-arch`, `fw-hil`, `rf`, `thermal-mec`, `dfm`), `kicad-cli` ERC/DRC clean (`0` errors / `0` unconnected / `0` parity), `.sculta-lock.json` finalized, sanitized repo, live distributor stock & pricing refresh (`ADR 0008` item `#9`), blind human EE sign-off on the EE Review Package (`ADR 0008` items `#1–#5`), and Leadership Go/No-Go sign-off on the Leadership/Renders/Marketing Package & PO/equipment budget. **Zero Phase 5 PCB/PCBA, silicon, or bench-equipment POs until Phase 4 exits.**

### Phase 5 — Bring-Up DevBoard Fabrication, Rev B Pre-Fab Delta & Physical Bench Qualification
- **Deliverables:**
  1. **Rev B Pre-Fab Interface Delta (`ADR 0009`, `FU-016` — before copper POs):** Fold the 6 software-coupled hardware hooks onto the carrier (leaving Rev A.2 archived): `U3` `1.8 V` SWD/EC UART, `U1` `AY10`/`AY11` USB2 OTG MaskROM → `J1` + `UART2` console, `U24` break-before-make EC-verify SPI mux, `1.8 V` `AP_EC_I2C` + `EC_AP_INT_N`, `U1`↔`U8` `I2S0` + `SW1`-gated `TXU0204PWR` isolating `U4` PCM + `TMUX1574PWR` `2:1` mux + `12.288 MHz` local oscillator, and `SW1`-isolated `EG25-G` `RI` wake wire to `U3`.
  2. **Parallel Fab-Wait Software Track (`SOFTWARE.md`):** Execute `fw-hil-mcp` `.dts`/Zephyr overlay codegen, `Renode` EC simulation (`ec_i2c1` `>= 100 ns` hold, `AP_EC_I2C` read-only safety protocol, `U24` verify & 60 s rollback watchdog), and `QEMU` `postmarketOS` immutable A/B `dm-verity` image bring-up while PCBs are fabricated.
  3. Order and assemble physical `8L 1+N+1` HDI bring-up devboards, silicon, and required bench lab gear.
  4. Execute physical bench qualification (`ADR 0008` Bench Tests `#6–#8`): `U29` (`TPS63802DLAR`) low-battery `550 mA` burst transient down to `3.40 V`, `U36./MR`/`U29.PG` `56 ms` residual-`VBAT` rapid kill/re-enable corner + `<= 50 µA` off-state leakage across all 5 physical kill switches, and `EG25-G` `1,200 mA` LTE TX burst qualification via `RS2`/`U28` + `U9` soft-start (`HICCUP`) and loop stability with `470 µF` bulk cap.
  5. Boot `postmarketOS` (mainline Linux + `Phosh` + OpenPhone Companion) + Zephyr EC + EC-verified `U24` / staged `MIKROE-6559` (`TROPIC01`) RoT + `EG25-G` PCM voice & wake-on-ring on real silicon; capture bring-up errata for Phase 6.
- **Exit Gate (Bench Proof):** All physical power, thermal, kill-switch leakage, and bring-up tests pass on real silicon; errata logged and resolved before committing to Phase 6 pocket EVT1 design.

### Phase 6 — Pocket EVT1 Digital Design & Gate 2 Review Package
- **Deliverables:**
  1. Compress validated devboard schematics onto the `10L 2+N+2` HDI pocket mainboard (`152.0 × 73.0 × <= 9.8 mm` total phone envelope) with CNC 6061-T6 aluminum midframe + RF-transparent rear cover.
  2. Integrate real display/touch panel, camera modules (mainline drivers), stereo speakers/earpiece/MEMS mics, haptics, and `>= 4,500 mAh` user-replaceable Li-Po pack; secure bare-IC open RoT supply (`TROPIC01 QFN-32` / OpenTitan, `FU-007`).
  3. Tune multi-band LTE + Wi-Fi/BT + GNSS antennas inside actual midframe slits (`openEMS`), close passive thermal + SAR simulations (`ElmerSolver`), and close IP54 elastomer gasket & ePTFE acoustic sealing.
  4. Generate the **EVT1 EE Review Package** and **EVT1 Leadership, Product Renders & Marketing Package** (refreshed studio renders, `$295` target @ 100-unit economics, itemized Phase 7 tooling/fab/chamber budget ask, and launch marketing copy kit).
- **Exit Gate (Gate 2 — Pre-EVT1 Tooling & Fab Approval):** Zero Layer 1 errors across all verifiers under `phone-orch`; live distributor stock & bare-IC RoT allocation confirmed; `.sculta-lock.json` finalized; Gerber/IPC-2581/BOM/CPL + `.step` CNC package exported; blind human EE/RF/security sign-off; and Leadership Go/No-Go sign-off on EVT1 renders, brief, marketing kit & tooling/fab/chamber budget. **Zero EVT1 PCB, CNC, tooling, or RF/SAR chamber POs until Phase 6 exits.**

### Phase 7 — Physical EVT1 HIL Bring-Up, OS/Firmware & v2 Evolution
- **Deliverables:**
  1. `lab-mcp` wrapping bench PSU (current-limited ramp), USB-PD analyzer, `probe-rs`/OpenOCD, UART/`sigrok`, oscilloscope, and `LibreVNA`/`NanoVNA`.
  2. Real-world $S_{11}$ re-matching loop feeding measured `.s2p` curves back into `rf-mcp` for EVT2 tuning; thermocouple soak comparison against `thermal-mec-mcp`.
  3. Mainline Linux + Zephyr EC + measured RoT boot + isolated cellular data/voice integration; EVT1 → EVT2 hardware respins.
  4. v2 targets: `Sculta-EDA` `3A.2` pure-Rust Pathfinder router & pours, tighter HDI integration, and re-evaluation of open RISC-V SoCs once mainline GPU/ISP/suspend maturity closes.
- **Exit Gate (Functional Pocket Phone):** EVT1/EVT2 boots mainline Linux + Zephyr EC + measured RoT boot chain, establishes cellular data/voice with verified baseband isolation, passes physical kill-switch current-draw zero-back-power checks, and stays within skin/battery thermal limits.

---

## 2. Calibrated Agent Effort Table (Empirical Baseline)

Anchored to the local `effort-calibration` static baseline (506 sessions; `M`: `8.3–18.9m`, `L`: `27.9–57.7m`, `XL`: `97.9–367.4m` — decomposed into parallel `M`/`L` worker slices where applicable).

| Phase | Slice / Tool | Tier & Parallelism | Active Agent Min (`P50–P85`) | LLM Calls / Peak Ctx | Output+Think (`P50–P85`) | Cache Reads (`P50–P85`) | External / Physical Waits (Separate) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Phase 0** | `cellphone-greenfield` contract & schemas | `M` (single) | `12–19m` | `35–55` / `180k` | `45–85k` | `5–11M` | Human review of locked baseline |
| **Phase 0** | `electronics-part-finder` (`epf` unified) | `L` × 2 parallel (`XL` combined) | `30–58m` wall (`~60–115m` sum) | `100–145` / `340k` per slice | `180–340k` total | `37–70M` total | API credential provisioning, datasheet downloads |
| **Phase 1** | `Sculta-EDA` `3A.1` + MCAD bridge | `XL` (shard: Frontend, Place, Audit, Bridge × 4 `L`/`M`) | `55–95m` wall (`~140–250m` sum) | `~400` / `340k` max slice | `400–800k` total | `80–180M` total | `kicad-cli` install, seed symbol/footprint check, L4 EE review |
| **Phase 2** | `ee-verify-mcp`, `sec-arch-mcp`, `fw-hil-mcp` | `L` × 3 parallel (`XL` combined) | `35–60m` wall (`~100–175m` sum) | `100–145` / `340k` per slice | `270–510k` total | `56–106M` total | `ngspice`/`Renode`/`dtc` binary installs, negative-fixture review |
| **Phase 3** | `rf-mcp`, `thermal-mec-mcp`, `dfm-compliance-mcp`, `phone-orch` | `L` × 3 + `M` × 1 parallel | `35–65m` wall (`~115–200m` sum) | `40–145` / `340k` per slice | `315–600k` total | `62–120M` total | remote `x86_64` solver image build, fab rulepack confirmation |
| **Phase 4** | Bring-up devboard digital design, pre-fab closure, sanitization & Gate 1 EE/Leadership package | `XL` (sharded by subsystem + review docs/renders) | `98–240m` wall (split into `M`/`L` iterations) | `300–650` / `500k` | `350–730k` total | `75–190M` total | **Live stock refresh, blind human EE sign-off, Leadership Go/No-Go** |
| **Phase 5** | Bring-up devboard fabrication, bench bring-up & `ADR 0008` `#6–#8` tests | `L` (test scripts & errata capture) | `30–60m` + `12–20m`/loop | `40–140` / `340k` | `90–260k` + per loop | `18–45M` + per loop | **Part shipping, PCB/PCBA fab, bench PSU/scope gear, manual soldering & testing** |
| **Phase 6** | `10L 2+N+2` HDI EVT1 digital design, CNC/RF/thermal & Gate 2 EE/Leadership package | `XL` (sharded ECAD/MCAD/RF/Thermal + review docs/renders) | `120–360m` wall (multi-wave) | `350–760` / `520k` | `400–800k` total | `90–210M` total | **Bare-IC RoT allocation (`FU-007`), blind EE/RF/sec sign-off, Leadership Go/No-Go** |
| **Phase 7** | `lab-mcp` tooling + EVT1 HIL bring-up, VNA/thermal loop & EVT2 spins | `L` (tooling) + iterative `M` bench loops | `30–60m` + `12–20m`/loop | `40–140` / `340k` | `90–260k` + per loop | `18–45M` + per loop | **HDI fab + VIPPO, CNC machining, battery sourcing, bench wiring, RF chamber/SAR testing** |

**Top Variance Drivers (`P50 → P85`):**
1. **EM/thermal mesh convergence and solver runtime** inside `openEMS`/`Palace`/`Elmer` (mitigate with coarse-to-fine sweep gating).
2. **Datasheet/errata parsing ambiguity** across vendor PDFs lacking machine-readable BSDL or pinmux XML.
3. **Unresolved coupling between antenna clearance, battery volume, and Z-stackup** forcing extra `phone-orch` rework waves.

---

## 3. Re-Plan Triggers

Stop and re-plan immediately if any of these occur:
1. None of the three candidate mainline SoC families can meet **zero-NDA docs + mainline DRM/camera drivers + multi-distributor stock** simultaneously.
2. `Sculta-EDA` `3A.1` cannot pass `kicad-cli` ERC/DRC on 15 reference boards without modifying the `sculta-meta` v1.0 contract.
3. Phase 5 bench bring-up discovers a silicon erratum or kill-switch leakage bug requiring a SoC/EC/power-domain architecture change.
4. `rf-mcp` full-wave EM simulations show the aluminum midframe slits cannot meet LTE/5G band efficiency/SAR targets within `152.0 × 73.0 × 9.8 mm`.
5. Any `sculta-core` upstream update changes the canonical 25 `DiagnosticCode` set or `ScultaMeta` schema version.
