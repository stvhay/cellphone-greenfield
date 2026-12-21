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
  1. `rf-mcp`: `openEMS`/`Palace` 3D EM runner (digest-pinned `x86_64` Docker image on `knuth` via `ssh knuth docker run --rm`, [ADR 0005](docs/adr/0005-knuth-remote-solver-execution.md)) consuming `sculta` enclosure meshes + PCB ground + battery + head/hand phantom; `scikit-rf` `.s2p` pi/T matching; harmonic desense matrix.
  2. `thermal-mec-mcp`: `Elmer`/`CalculiX` passive thermal wrapper (`knuth` `x86_64` SSH Docker batch image, [ADR 0005](docs/adr/0005-knuth-remote-solver-execution.md)) for skin, junction, battery charge; RSS tolerance stackup, FPC bend-radius, assembly-order, and acoustic-leak checks.
  3. `dfm-compliance-mcp`: HDI fab rulepacks (JLCPCB / PCBWay / Eurocircuits / AT&S class), IPC-2581/ODB++/Gerber/BOM/CPL export, ESD/battery/regulatory pre-compliance checklist.
  4. `phone-orch`: master `phone-budget.json` evaluator, incremental affected-verifier runner, lockfile gatekeeper, compact system-delta reporting.
- **Exit Gate:** Full closed-loop dry run over a multi-radio reference board executes end-to-end under `phone-orch`, emitting unified `verifier-report.json` aggregates with zero uncaught schema or unit mismatches.

### Phase 4 — Greenfield Phone v1 Tape-Out (`4a` → `4b`)
- **Phase 4a — 6L Non-HDI Bring-Up Carrier DevBoard:**
  - Validate SoC power sequencing, LPDDR/eMMC, USB-C PD + battery charger, open RoT handshake, Zephyr EC, display/camera FPCs, cellular module USB isolation, and all 5 physical kill switches on accessible 6-layer FR-4 with generous test points and current-sense shunts.
  - **Exit Gate:** All Layer 1 verifiers (`ee-verify`, `sec-arch`, `fw-hil`, `dfm`) pass; `kicad-cli` ERC/DRC clean; `Renode` smoke boot clean; physical `4a` boards ordered and verified alive on bench before Phase 4b tape-out.
- **Phase 4b — 8–10L HDI EVT1 Pocket Form-Factor + CNC Enclosure:**
  - Compress validated `4a` schematics onto pocket mainboard (`152.0 × 73.0 × ≤9.8 mm` total phone envelope), tune antennas inside actual CNC 6061-T6 aluminum midframe + RF-transparent rear cover, run full passive thermal + SAR simulation, pass fab DFM & pre-compliance lints.
  - **Exit Gate:** Zero Layer 1 errors across all 10 tools under `phone-orch`; Layer 4 blind EE/RF/security review signed off; `.sculta-lock.json` finalized; Gerber/IPC-2581/BOM/CPL + `.step` CNC package exported.

### Phase 5 — Physical EVT1 HIL Bring-Up & v2 Evolution
- **Deliverables:**
  1. `lab-mcp` wrapping bench PSU (current-limited ramp), USB-PD analyzer, `probe-rs`/OpenOCD, UART/`sigrok`, oscilloscope, and `LibreVNA`/`NanoVNA`.
  2. Real-world $S_{11}$ re-matching loop feeding measured `.s2p` curves back into `rf-mcp` for EVT2 tuning; thermocouple soak comparison against `thermal-mec-mcp`.
  3. v2 targets: `Sculta-EDA` `3A.2` pure-Rust Pathfinder router & pours, tighter HDI integration, and re-evaluation of open RISC-V SoCs once mainline GPU/ISP/suspend maturity closes.
- **Exit Gate:** EVT1 boots mainline Linux + Zephyr EC + measured RoT boot chain, establishes cellular data/voice with verified baseband isolation, passes physical kill-switch current-draw zero-back-power checks, and stays within skin/battery thermal limits.

---

## 2. Calibrated Agent Effort Table (Empirical Baseline)

Anchored to the local `effort-calibration` static baseline (506 sessions; `M`: `8.3–18.9m`, `L`: `27.9–57.7m`, `XL`: `97.9–367.4m` — decomposed into parallel `M`/`L` worker slices where applicable).

| Phase | Slice / Tool | Tier & Parallelism | Active Agent Min (`P50–P85`) | LLM Calls / Peak Ctx | Output+Think (`P50–P85`) | Cache Reads (`P50–P85`) | External / Physical Waits (Separate) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Phase 0** | `cellphone-greenfield` contract & schemas | `M` (single) | `12–19m` | `35–55` / `180k` | `45–85k` | `5–11M` | Human review of locked baseline |
| **Phase 0** | `electronics-part-finder` (`epf` unified) | `L` × 2 parallel (`XL` combined) | `30–58m` wall (`~60–115m` sum) | `100–145` / `340k` per slice | `180–340k` total | `37–70M` total | API credential provisioning, datasheet downloads |
| **Phase 1** | `Sculta-EDA` `3A.1` + MCAD bridge | `XL` (shard: Frontend, Place, Audit, Bridge × 4 `L`/`M`) | `55–95m` wall (`~140–250m` sum) | `~400` / `340k` max slice | `400–800k` total | `80–180M` total | `kicad-cli` install, seed symbol/footprint check, L4 EE review |
| **Phase 2** | `ee-verify-mcp`, `sec-arch-mcp`, `fw-hil-mcp` | `L` × 3 parallel (`XL` combined) | `35–60m` wall (`~100–175m` sum) | `100–145` / `340k` per slice | `270–510k` total | `56–106M` total | `ngspice`/`Renode`/`dtc` binary installs, negative-fixture review |
| **Phase 3** | `rf-mcp`, `thermal-mec-mcp`, `dfm-compliance-mcp`, `phone-orch` | `L` × 3 + `M` × 1 parallel | `35–65m` wall (`~115–200m` sum) | `40–145` / `340k` per slice | `315–600k` total | `62–120M` total | `knuth` `x86_64` solver image build, fab rulepack confirmation |
| **Phase 4a** | 6L Bring-Up DevBoard synthesis & verification | `XL` (sharded by subsystem + verifier rounds) | `98–240m` wall (split into `M`/`L` iterations) | `300–650` / `500k` | `350–730k` total | `75–190M` total | **Part shipping, PCB/PCBA fab, manual soldering/inspection, L4 EE sign-off** |
| **Phase 4b** | 8–10L HDI EVT1 + CNC Enclosure + RF/Thermal closure | `XL` (sharded ECAD/MCAD/RF/Thermal iterations) | `120–360m` wall (multi-wave) | `350–760` / `520k` | `400–800k` total | `90–210M` total | **HDI fab + VIPPO, CNC machining, battery pack sourcing, pre-compliance chamber** |
| **Phase 5** | `lab-mcp` tooling + EVT1 HIL bring-up loop | `L` (tooling) + iterative `M` bench loops | `30–60m` + `12–20m`/loop | `40–140` / `340k` | `90–260k` + per loop | `18–45M` + per loop | **Bench fixture wiring, manual probe attachment, RF chamber/SAR testing** |

**Top Variance Drivers (`P50 → P85`):**
1. **EM/thermal mesh convergence and solver runtime** inside `openEMS`/`Palace`/`Elmer` (mitigate with coarse-to-fine sweep gating).
2. **Datasheet/errata parsing ambiguity** across vendor PDFs lacking machine-readable BSDL or pinmux XML.
3. **Unresolved coupling between antenna clearance, battery volume, and Z-stackup** forcing extra `phone-orch` rework waves.

---

## 3. Re-Plan Triggers

Stop and re-plan immediately if any of these occur:
1. None of the three candidate mainline SoC families can meet **zero-NDA docs + mainline DRM/camera drivers + multi-distributor stock** simultaneously.
2. `Sculta-EDA` `3A.1` cannot pass `kicad-cli` ERC/DRC on 15 reference boards without modifying the `sculta-meta` v1.0 contract.
3. Phase `4a` bench bring-up discovers a silicon erratum or kill-switch leakage bug requiring a SoC/EC/power-domain architecture change.
4. `rf-mcp` full-wave EM simulations show the aluminum midframe slits cannot meet LTE/5G band efficiency/SAR targets within `152.0 × 73.0 × 9.8 mm`.
5. Any `sculta-core` upstream update changes the canonical 25 `DiagnosticCode` set or `ScultaMeta` schema version.
