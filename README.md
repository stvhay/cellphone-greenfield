# cellphone-greenfield

Cross-tool interface contract, machine-validatable JSON Schemas, v1 reference baseline, verification matrix, and phased execution roadmap for **agent-native design of a modern, open, secure smartphone**.

## Charter

Designing a smartphone end-to-end with AI agents fails when schematics, PCB routing, mechanical enclosures, RF physics, thermals, security isolation, and firmware drift apart or rely on LLM memory for pinouts and physics margins. This repository freezes the **shared interoperability spine** connecting authoring engines, sourcing/truth databases, deterministic multi-physics and security verifiers, and post-fab hardware-in-the-loop (HIL) bring-up.

Every tool exchanging artifacts in this loop adheres to `sculta-core` protocol conventions (4-verb MCP where stateful, deterministic read-only queries for catalog lookups, CLI exit codes `0/1/2/3`, silent-when-clean `LintReport` envelopes, and Four-Layer quality separation) while preserving **strict backwards compatibility** with `.sculta-meta.json` v1.0.

## Sibling Ecosystem

| Tool / Repo | Status | Local Path / Binary | Role in the Phone Loop |
| :--- | :--- | :--- | :--- |
| **`sculta`** | Built (3D MCAD) | `/Users/hays/.local/bin/sculta`, `/Users/hays/.local/bin/sculta-mcp` | Watertight Z-up mm enclosure, midframe, internal brackets, `clearance()`, `section()`, `.step`/`.glb`/`.3mf`/`.svg`/`.png` exports |
| **`sculta-variants`** (`sculta-core`, `Sculta-EDA`) | Active (`610689f`; `Sculta-EDA` planned Stage 3A) | `/Users/hays/Projects/sculta-variants` | Shared `sculta-core` protocol (`sculta-lint`, `sculta-meta` v1.0, `sculta-tx`, `sculta-mcp`, `sculta-proof`); `Sculta-EDA` semantic netlist, placement, KiCad/Specctra bridge, physics-proxy audit |
| **`digikey-mcp`** | Stub (`7e0a264`) | `/Users/hays/.t3/projects/digikey-mcp` | Multi-distributor part search, lifecycle, pricing, stock, alternates, and datasheet/CAD URL discovery (`part-record.schema.json`) |
| **`datasheet-mcp`** | Planned (Phase 0) | Companion repo (`sculta-core`-aligned) | Citation-backed pinout/ballout extraction, power sequencing, errata, openness tier (`O0–O4`), mainline driver checks (`component-truth.schema.json`) |
| **`ee-verify-mcp`** | Planned (Phase 2) | Companion repo (Rust + `ngspice`/`Xyce`) | Power-tree DAG, sequencing, Li-Ion safety, transient SPICE, HDI stackup impedance, DC IR-drop/PDN impedance |
| **`sec-arch-mcp`** | Planned (Phase 2) | Companion repo (Rust graph solver) | Trust-domain/DMA isolation, anti-back-powering kill-switch proofs, RoT boot-chain audit, tamper/debug/BadUSB PCB lints |
| **`fw-hil-mcp`** | Planned (Phase 2) | Companion repo (Rust + `Renode`/`QEMU`) | SoC pinmux/clock solver, netlist-to-`.dts`/EC codegen, I2C/SPI address collision checks, pre-silicon virtual boot |
| **`rf-mcp`** | Planned (Phase 3) | Companion repo (`openEMS`/`Palace` + `scikit-rf`) | 3D full-wave EM antenna $S_{11}$/efficiency/isolation/SAR over `sculta` meshes, pi/T matching, harmonic desense matrix |
| **`thermal-mec-mcp`** | Planned (Phase 3) | Companion repo (`Elmer`/`CalculiX` + Rust stackup) | Skin/junction/battery passive thermal simulation, RSS tolerance stackup, FPC bend-radius and acoustic sealing checks |
| **`dfm-compliance-mcp`** | Planned (Phase 3) | Companion repo (Rust rulepacks) | HDI fab capability checks (microvias, VIPPO, annular rings), IPC-2581/ODB++/BOM/CPL export, ESD/battery/regulatory pre-compliance |
| **`phone-orch`** | Planned (Phase 3) | Companion repo (Rust coordinator) | Master budget/requirements evaluator (`phone-budget.schema.json`), incremental verifier dispatch, system-level delta reporting |
| **`lab-mcp`** | Planned (Phase 5) | Companion repo (`probe-rs`/`sigrok`/`LibreVNA`) | Bench PSU current-limited first power-on, USB-PD capture, JTAG/SWD flashing, UART/logic capture, VNA $S_{11}$ re-matching |

## v1 Reference Phone Decision (Locked)

The v1 greenfield baseline targets a **mainline-friendly open SoC** paired with a **pre-certified isolated cellular baseband module** (USB or IOMMU-gated PCIe, zero AP DMA), a **discrete open Hardware Root of Trust** (OpenTitan Earl Grey / Tropic01 class), an **open-firmware Zephyr Embedded Controller**, and **5 physical anti-back-powering hardware kill switches** (Cellular, Wi-Fi/BT, Mic, Camera, GNSS). Tape-out is de-risked through a 6-layer non-HDI bring-up devboard (`Phase 4a`) before committing to the 8–10L HDI pocket form-factor EVT1 board (`Phase 4b`). See [ARCHITECTURE.md](ARCHITECTURE.md) and [ADR 0001](docs/adr/0001-v1-reference-baseline.md).

## Quickstart & Validation

No third-party Python packages are required (`scripts/validate_schemas.py` uses Python 3 standard library only):

```sh
python3 scripts/validate_schemas.py
```

The validator checks all 6 Draft 2020-12 JSON Schemas in `schemas/`, validates all sample payloads in `examples/`, enforces physical/policy invariants on `examples/phone-v1.budget.json`, asserts exact 25/25 `DiagnosticCode` parity against upstream `sculta-lint/src/lib.rs`, and runs negative self-tests.

## Document Map

| Path | Purpose |
| :--- | :--- |
| [CONTRACT.md](CONTRACT.md) | Canonical protocol invariants, Z-up coordinate frame, IDs, sidecar topology, 25+53 diagnostic taxonomy, and tool I/O matrix |
| [ARCHITECTURE.md](ARCHITECTURE.md) | End-to-end pipeline diagram, v1 hardware baseline, SoC selection rubric, threat model, openness policy (`O0–O4`), build-vs-wrap matrix |
| [ROADMAP.md](ROADMAP.md) | Phased execution plan (Phase 0–5), entry/exit gates, re-plan triggers, and empirically calibrated agent effort table |
| [docs/verification-matrix.md](docs/verification-matrix.md) | Traceability table from quantitative requirements (`REQ-*`) to verifiers, codes, layers, and external oracles |
| [docs/adr/0001-v1-reference-baseline.md](docs/adr/0001-v1-reference-baseline.md) | ADR: Mainline open SoC, isolated cellular module, open RoT, Zephyr EC, and `4a` devboard-first tape-out |
| [docs/adr/0002-sculta-protocol-alignment.md](docs/adr/0002-sculta-protocol-alignment.md) | ADR: `sculta-core` parity and strict preservation of `.sculta-meta.json` v1.0 via sibling contracts |
| [docs/adr/0003-build-vs-wrap-solvers.md](docs/adr/0003-build-vs-wrap-solvers.md) | ADR: Custom Rust graph/policy verifiers vs. wrapped open-source physics/EM/SPICE/thermal/HIL kernels |
| [`schemas/`](schemas/) | Six JSON Schema Draft 2020-12 contracts (`part-record`, `component-truth`, `phone-budget`, `mechanical-contract`, `electrical-intent`, `verifier-report`) |
| [`examples/`](examples/) | Validated sample budget, grounded component truth record, and `sec-arch-mcp` verifier report |
| [scripts/validate_schemas.py](scripts/validate_schemas.py) | Pure-stdlib schema validator, physics/policy checker, `sculta-lint` parity check, and negative self-tests |
