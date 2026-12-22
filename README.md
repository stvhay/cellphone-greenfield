# cellphone-greenfield

Cross-tool interface contract, machine-validatable JSON Schemas, v1 reference baseline, verification matrix, and phased execution roadmap for **agent-native design of a modern, open, secure smartphone**.

## Charter

Designing a smartphone end-to-end with AI agents fails when schematics, PCB routing, mechanical enclosures, RF physics, thermals, security isolation, and firmware drift apart or rely on LLM memory for pinouts and physics margins. This repository freezes the **shared interoperability spine** connecting authoring engines, sourcing/truth databases, deterministic multi-physics and security verifiers, and post-fab hardware-in-the-loop (HIL) bring-up.

Every tool exchanging artifacts in this loop adheres to `sculta-core` protocol conventions (4-verb MCP where stateful, deterministic read-only queries for catalog lookups, CLI exit codes `0/1/2/3`, silent-when-clean `LintReport` envelopes, and Four-Layer quality separation) while preserving **strict backwards compatibility** with `.sculta-meta.json` v1.0.

## Sibling Ecosystem

| Tool / Repo | Status | Local Path / Binary | Role in the Phone Loop |
| :--- | :--- | :--- | :--- |
| **`sculta`** | Built (3D MCAD) | `~/.local/bin/sculta`, `~/.local/bin/sculta-mcp` | Watertight Z-up mm enclosure, midframe, internal brackets, `clearance()`, `section()`, `.step`/`.glb`/`.3mf`/`.svg`/`.png` exports |
| **`sculta-variants`** (`sculta-core`, `Sculta-2D`, `Sculta-EDA`) | Active (`sculta-variants @ 38d9860`, `sculta-core @ 5d025df`, `sculta-doc @ 1fd1b32` Stage 1.6, `sculta-2d @ 8bfdd23` Phase 2.2 Hanan A\* + Sugiyama + `rstar` labeler ahead of umbrella pin; `Sculta-EDA` `3A.1` queued behind Gate 2) | `../sculta-variants` | Shared `sculta-core` protocol (`sculta-lint`, `sculta-meta` v1.0, `sculta-tx`, `sculta-mcp`, `sculta-proof`); `sculta-2d` architecture/power-tree plates now; `Sculta-EDA` semantic netlist, placement, KiCad/Specctra bridge, physics-proxy audit post-Gate 2 |
| **`electronics-part-finder`** (`epf` / `epf-mcp`, formerly `digikey-mcp` / `partkb`) | Active (`bcf7f41`, M1–M4 + M3 offline `611,138`-part JLCPCB/LCSC SQLite mirror, Mouser v1 adapter, ECAD `.kicad_mod`/STEP parser; 3 `dev-pass` keys live; M5 BOM/pricing/lockfile active in 3 worktrees) — unifies sourcing, datasheet/pinmap truth, and silicon openness ([ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md), [handoff contract](docs/epf-handoff-contract.md)) | `../electronics-part-finder` | Multi-distributor search, offline JLCPCB mirror, BOM/build-ladder pricing, citation-backed pinouts/power sequencing/errata, openness/driver gating (`part-record.json` + `component-truth.json`) |
| **`ee-verify-mcp`** | Built (Phase 2, `tools/crates/ee-verify-mcp`, Apache-2.0) | `tools/crates/ee-verify-mcp` (wraps remote `ngspice`) | Power-tree DAG, sequencing, Li-Ion safety, transient SPICE ripple/loop stability, DC IR-drop/PDN impedance |
| **`sec-arch-mcp`** | Built (Phase 2, `tools/crates/sec-arch-mcp`, Apache-2.0) | `tools/crates/sec-arch-mcp` (in-repo workspace) | Trust-domain/DMA isolation, anti-back-powering kill-switch proofs, RoT boot-chain audit, tamper/debug/BadUSB lints, `O0–O4` policy |
| **`fw-hil-mcp`** | Built (Phase 2, `tools/crates/fw-hil-mcp`, Apache-2.0) | `tools/crates/fw-hil-mcp` (wraps remote `dtc`/`QEMU`/`Renode`) | SoC pinmux/bank/address checks, deterministic `.dts`/Zephyr EC codegen, pre-silicon virtual boot |
| **`rf-mcp`** | Built (Phase 3, `tools/crates/rf-mcp`, Apache-2.0) | `tools/crates/rf-mcp` (wraps remote `openEMS` + `scikit-rf`) | Antenna keepouts, harmonic desense, remote 3D FDTD `openEMS` $S_{11}$/efficiency/isolation/SAR, `scikit-rf` L-section matching |
| **`thermal-mec-mcp`** | Built (Phase 3, `tools/crates/thermal-mec-mcp`, Apache-2.0) | `tools/crates/thermal-mec-mcp` (wraps remote `ElmerSolver`/`CalculiX`) | Skin/junction/battery passive thermal simulation, RSS tolerance stackup, FPC bend-radius, assembly reach, and acoustic sealing checks |
| **`dfm-compliance-mcp`** | Built (Phase 3, `tools/crates/dfm-compliance-mcp`, Apache-2.0) | `tools/crates/dfm-compliance-mcp` | HDI fab capability checks (microvias, VIPPO, annular rings), IPC-2581/ODB++/BOM/CPL manifest export, ESD/battery/regulatory pre-compliance, sourcing-risk warnings, `.sculta-lock.json` v1.0 |
| **`phone-orch`** | Built (Phase 3, `tools/crates/phone-orch`, Apache-2.0) | `tools/crates/phone-orch` | Master budget/requirements evaluator (`phone-budget.schema.json`), native in-process execution of all 6 verifiers, SHA-256 fingerprint cache, system-level delta reporting, `.sculta-lock.json` v1.0 |
| **`lab-mcp`** | Planned (Phase 5) | Companion repo (`probe-rs`/`sigrok`/`LibreVNA`) | Bench PSU current-limited first power-on, USB-PD capture, JTAG/SWD flashing, UART/logic capture, VNA $S_{11}$ re-matching |

## v1 Reference Phone Decision (Locked)

The v1 greenfield baseline targets a **mainline-friendly open SoC** paired with a **pre-certified isolated cellular baseband module** (USB or IOMMU-gated PCIe, zero AP DMA), a **discrete open Hardware Root of Trust** (OpenTitan Earl Grey / Tropic01 class), an **open-firmware Zephyr Embedded Controller**, and **5 physical anti-back-powering hardware kill switches** (Cellular, Wi-Fi/BT, Mic, Camera, GNSS). Tape-out is de-risked through an `8L 1+N+1` HDI bring-up devboard (`Phase 4`, [ADR 0008](docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)) gated by **Gate 1** (Phase 4 Exit) before Phase 5 hardware procurement/bench bring-up and **Gate 2** (Phase 6 Exit) before pocket form-factor EVT1 tape-out (`Phase 7`). See [ARCHITECTURE.md](ARCHITECTURE.md), [ROADMAP.md](ROADMAP.md), and [ADR 0001](docs/adr/0001-v1-reference-baseline.md).

## Quickstart & Validation

No third-party Python packages are required (`scripts/validate_schemas.py` and `scripts/audit_tooling.py` use Python 3 standard library only):

```sh
make check       # schema/fixture/parity + repo hygiene validation + concise tooling summary (CI-safe)
make validate    # python3 scripts/validate_schemas.py
make hygiene     # python3 scripts/check_repo_hygiene.py
make hygiene-self-test # python3 scripts/check_repo_hygiene.py --self-test
make cad         # build & verify 3D phone enclosure in sculta (writes gitignored cad/out/)
make test-tools  # cargo fmt/clippy/test over tools/ (8 crates) + 7 Python schema oracles
make phase3-dry-run # end-to-end phone-orch dry-run across all 6 native verifiers (exit 0, silent)
make phase4a-check  # Phase 4a carrier schema/SHA-link/phone-orch/BOM/offline-plates gate (exit 0, honest L2 warnings)
make phase4a-bom-check # Phase 4a epf.bom.lock.v1 (80/213) & FU-009 RK3588S2 guard check
make phase4a-stage-a-check # Phase 4a Rev A.2 canonical contract, bidirectional netlist, & mandatory-IC gate
make phase4a-kicad-check # Phase 4a Rev A.2 KiCad 9 8L HDI offline ERC/DRC/ballmap/IR/keepout check
make phase4a-kicad-self-test # 20/20 KiCad negative mutations + 2D FD mesh analytical/convergence/corridor proofs
make phase4a-kicad-remote # opt-in live remote SHA verification of 42 official FPs + 28 fab artifacts + CPL
make phase4a-release-check # Rev A.2 release parity, layer-aware ESD BFS, finalized locks, & report gate
make phase4a-release-self-test # 9/9 release negative mutation suites (incl. F4/F8/F9/LOCKFILE_DRIFT/R2-7/R3-4)
make phase4a-gate1-check # Gate 1 review-pack SHA-256, full parity, OPEN #1-#5/#9, PDF claims & deep hygiene
make phase4a-gate1-self-test # reindexed negative mutation suite covering BOM/U1/signoff/RAM/solver/creds
make phase4a-plates # live sculta-2d XML/meta verification of the 3 Phase 4a technical plates
make phase4a-plates-offline # offline structural check of the 3 Phase 4a technical plates
make phase4a-plates-self-test # negative mutation checks + 20/20 live sculta-2d re-exports
make phase4a-smoke-remote # opt-in live ngspice+ElmerSolver+dtc/QEMU/Renode checks on Phase 4a carrier
make audit       # live read-only readiness probe across host, sibling repos, and binaries
make audit-remote # opt-in read-only SSH probe of remote x86_64 solver host (CG_SOLVER_HOST)
make smoke-remote       # opt-in 10-solver functional smoke test on remote host (ADR 0005, CG_SOLVER_HOST)
make rf-smoke-remote    # opt-in live openEMS + scikit-rf RF smoke run on remote host via rf-mcp
make thermal-smoke-remote # opt-in live ElmerSolver thermal smoke run on remote host via thermal-mec-mcp
make ee-smoke-remote    # opt-in live ngspice power/PDN smoke run on remote host via ee-verify-mcp
make fw-smoke-remote    # opt-in live dtc+QEMU+Renode HIL smoke run on remote host via fw-hil-mcp
make audit-json  # structured JSON readiness snapshot
```

The validator checks all 6 Draft 2020-12 JSON Schemas in `schemas/`, validates all 6 sample payloads in `examples/`, enforces physical/policy invariants (Z-stackup, mass, BOM, RF bands, battery energy vs. runtime profiles, `O0–O1` floor) on `examples/phone-v1.budget.json` and differential-pair completeness on `examples/sample-component-truth.json`, asserts exact 25/25 `DiagnosticCode` parity against upstream `sculta-lint/src/lib.rs` and 52/52 unique `CONTRACT.md` subcodes, and runs 8/8 negative self-tests.

## Document Map

| Path | Purpose |
| :--- | :--- |
| [LICENSE](LICENSE) | Apache License 2.0 (schemas, contracts, and reference docs; companion tools may use `AGPL-3.0-only`) |
| [AGENTS.md](AGENTS.md) | Repository instructions, status snapshot, contract invariants, and check-in commands (`CLAUDE.md` imports `@AGENTS.md`) |
| [Makefile](Makefile) | Top-level entrypoints (`check`, `validate`, `hygiene`, `cad`, `audit`, `audit-remote`, `audit-json`) |
| [CONTRACT.md](CONTRACT.md) | Canonical protocol invariants, Z-up coordinate frame, IDs, sidecar topology, `epf` bridge, 25+52 diagnostic taxonomy, and tool I/O matrix |
| [ARCHITECTURE.md](ARCHITECTURE.md) | End-to-end pipeline diagram, v1 hardware baseline, SoC selection rubric, threat model, openness policy (`O0–O4`), build-vs-wrap matrix |
| [ROADMAP.md](ROADMAP.md) | Phased execution plan (Phases 0–7; Gate 1 = Phase 4 Exit, Gate 2 = Phase 6 Exit), re-plan triggers, and empirically calibrated agent effort table |
| [docs/verification-matrix.md](docs/verification-matrix.md) | Traceability table from quantitative requirements (`REQ-*`) to verifiers, codes, layers, and external oracles |
| [docs/reports/2026-12-20-execution-and-tooling-readiness.md](docs/reports/2026-12-20-execution-and-tooling-readiness.md) | Initial 5-track execution plan, live tool-by-tool readiness matrix, ranked gaps, and follow-up resolution addendum |
| [docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md](docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md) | Phase 0 live DigiKey v4 + upstream Linux/`libcamera`/`WHENCE` SoC shootout, open RoT supply audit, EC/baseband sanity check, and `sec-arch-mcp` proof |
| [PRODUCT.md](PRODUCT.md) | Formal v1 product requirements separating Layer 1 `SHALL` vs Layer 2 `SHOULD`, Craft Defaults, and deferred v2 non-goals (`FU-008`) |
| [`designs/phase4a-carrier/`](designs/phase4a-carrier/) | Phase 4a Slices `4a-1`–`4a-5` bring-up carrier bundle (preserved `4a-1` baseline, Rev A.2 `bom.{yaml,lock.json}`, `plates/`, `kicad/` `8L 1+N+1` HDI project + 28 fab artifacts, `rev-a-release/` finalized `0.2.0` locks, and `gate1-review-pack/` EE + Leadership review pack) |
| [scripts/check_gate1_review_pack.py](scripts/check_gate1_review_pack.py) | Generates `GATE1-INDEX.md` (`--write-index`) and verifies Gate 1 SHA-256 parity, BOM/XLSX/iBOM, `U1` ballmap & `0.3.0` DC-IR checklist (`#1–#5` `OPEN`), AI-tell/declined-claims checks, PDF page counts, and deep binary+text hygiene |
| [scripts/check_phase4a_carrier.py](scripts/check_phase4a_carrier.py) | Validates Phase 4a bundle schemas, exact MPN/instance/rail/switch/pinmux sets, manifest primary + companion PDF provenance, locked UUIDs, cross-layer overlap/containment, load-switch/shared-rail/PWM/thermal balance, physical pin backing, 119/119 negative self-tests, and `phone-orch` 6/6 gate |
| [scripts/check_phase4a_bom.py](scripts/check_phase4a_bom.py) | Validates Rev A.2 `epf.bom.lock.v1` (`80` lines / `213` placements, `0` unpriced `@qty=5`, `0` bus collisions, zero private path leaks) and `FU-009` `RK3588S2` non-drop-in guard |
| [scripts/check_phase4a_stage_a.py](scripts/check_phase4a_stage_a.py) | Validates canonical Rev A.2 placement/keepouts (`67/67`), bidirectional `netlist-spec.json` (`277` nets / `54` NC pins), mandatory IC guards, `28/28` truths, `5/5` kill switches, and `phone-orch` `6/6` |
| [scripts/generate_phase4a_kicad.py](scripts/generate_phase4a_kicad.py) | Deterministic KiCad 9 `8L 1+N+1` HDI schematic/PCB generator (`1,253/1,253` Rev 1.1 `RK3588S` ballmap, `33`-IC guards, 2D rectilinear FD mesh DC IR solver, live `pcbnew.ZONE_FILLER`) |
| [scripts/check_phase4a_kicad.py](scripts/check_phase4a_kicad.py) | Verifies KiCad 9 ERC/DRC (`0/0/0/0`), ballmap, `U42`/`C_VIO`, `U9`/`U6`, `67/67` `Keepout3D`, `In3.Cu`/`In4.Cu` `AP_GNSS_UART_RX`, 2D FD mesh DC IR, live `--remote` SHAs, and `20/20` `--self-test` proofs |
| [scripts/extract_phase4a_release_inputs.py](scripts/extract_phase4a_release_inputs.py) | Deterministically extracts PCB metrics, layer-aware BFS `9/9` ESD TVS compliance (`D1`–`D4`), BOM/CPL rows, and fab artifact digests from `.kicad_pcb` + `fab-export-manifest.json` |
| [scripts/check_phase4a_release.py](scripts/check_phase4a_release.py) | Verifies finalized `dfm-compliance-mcp` & `phone-orch` `0.2.0` lockfile parity, `0` stubs, `odbpp: "unavailable"`, `0.3.0` DC-IR report, `ADR 0008 §3` split, `SLICE-4A-4-REPORT.md`, and `9/9` `--self-test` suites |
| [scripts/run_remote_kicad.sh](scripts/run_remote_kicad.sh) | Hardened digest-pinned remote KiCad 9 (`kicad-cli 9.0.9`) runner matching `solvers/KICAD_IMAGE_LOCK.json` (`test_run_remote_kicad.py`, `11/11`) |
| [`solvers/KICAD_IMAGE_LOCK.json`](solvers/KICAD_IMAGE_LOCK.json) | Digest-pinned `kicad/kicad` container lock for headless KiCad 9 ERC, DRC, `ZONE_FILLER`, and Gerber/drill/IPC-2581/CPL export |
| [`designs/phase4a-carrier/plates/`](designs/phase4a-carrier/plates/) | Phase 4a Slice `4a-3` `sculta-2d` technical plates (`system-architecture`, `power-tree`, `kill-switch-isolation` `.sp`/`.svg`/`.svg.sculta-meta.json` v1.0, grounded in `bom.yaml` + `SLICE-4A-2-REPORT.md`) |
| [scripts/build_phase4a_plates.py](scripts/build_phase4a_plates.py) | Builds and verifies the 3 Phase 4a `sculta-2d` plates (`--offline`, `--check` strict `ElementTree` XML comparator, `--self-test` negative mutations + 20/20 live re-exports) |
| [docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md](docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md) | Phase 4a 6L non-HDI bring-up carrier devboard plan grounded in live `epf` JLCPCB stock and `sculta-2d` Phase 2.2 capabilities |
| [docs/epf-handoff-contract.md](docs/epf-handoff-contract.md) | Reciprocal ADR 0004 handoff spec for `epf` (`FU-001`, Migration v4, `esd_clamp_to_rail`, `ground`/`rf`, `7-state → O0–O4`, `epf export`, `--format sculta-lint`, M5 `epf.bom.lock.v1` alignment) |
| [`examples/phase0-sourcing/`](examples/phase0-sourcing/) | 12 sanitized live DigiKey v4 `PartRecord` snapshots validated by Python & strict Rust serde |
| [docs/adr/0001-v1-reference-baseline.md](docs/adr/0001-v1-reference-baseline.md) | ADR: Mainline open SoC, isolated cellular module, open RoT, Zephyr EC, and `4a` devboard-first tape-out |
| [docs/adr/0002-sculta-protocol-alignment.md](docs/adr/0002-sculta-protocol-alignment.md) | ADR: `sculta-core` parity and strict preservation of `.sculta-meta.json` v1.0 via sibling contracts |
| [docs/adr/0003-build-vs-wrap-solvers.md](docs/adr/0003-build-vs-wrap-solvers.md) | ADR: Custom Rust graph/policy verifiers vs. wrapped open-source physics/EM/SPICE/thermal/HIL kernels |
| [docs/adr/0004-epf-unification-and-contract-bridge.md](docs/adr/0004-epf-unification-and-contract-bridge.md) | ADR: Unified `electronics-part-finder` (`epf`), `7-state → O0–O4` mapping, unit/envelope bridge, and `PinRecord` union |
| [docs/adr/0005-remote-solver-execution.md](docs/adr/0005-remote-solver-execution.md) | ADR: Remote `x86_64` solver image on a Docker host (`CG_SOLVER_HOST`) via ephemeral SSH `docker run --rm` (no web UI / no reverse proxy) |
| [docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) | ADR: `EG25-G` cellular, staged `MIKROE-6559` → `TROPIC01` RoT, and `B0–B4` blob severity disclosure ladder (AP superseded by ADR 0007) |
| [docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) | ADR: Rockchip `RK3588S` primary v1 AP (16 GB RAM, 6 TOPS NPU, disclosed `B1`/`B2` exceptions), NXP `i.MX95` open-BSP/LTS watchlist, `i.MX8M Plus` fallback |
| [docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md](docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) | ADR: Phase 4a `8L 1+N+1` HDI upgrade (`150 × 100 × 1.60 mm`, `VIPPO`) and 9-item Layer 4 blind-EE gate split (Phase 4 Exit `#1–#5, #9` vs Phase 5 Bench `#6–#8`) |
| [`schemas/`](schemas/) | Six JSON Schema Draft 2020-12 contracts (`part-record`, `component-truth`, `phone-budget`, `mechanical-contract`, `electrical-intent`, `verifier-report`) |
| [`examples/`](examples/) | Six validated conformance fixtures (`phone-v1.budget`, `sample-part-record`, `sample-component-truth`, `sample-mechanical-contract`, `sample-electrical-intent`, `sample-verifier-report`) |
| [scripts/validate_schemas.py](scripts/validate_schemas.py) | Pure-stdlib schema validator, physics/policy/diff-pair checker, `sculta-lint` + `CONTRACT.md` parity checks, and 8/8 negative self-tests |
| [scripts/audit_tooling.py](scripts/audit_tooling.py) | Pure-stdlib read-only readiness probe across host runtime, sibling repos, binaries, Python packages, `dev-pass` key names, and opt-in `--remote` |
| [scripts/check_repo_hygiene.py](scripts/check_repo_hygiene.py) | Pure-stdlib repository hygiene gate blocking personal hosts/paths, private IPv4 literals, homelab tokens, and tracked `kicad/out/` exports (`make hygiene`) |
| [`tools/`](tools/) | Apache-2.0 Rust workspace (`phone-contract`, `sec-arch-mcp`, `rf-mcp`, `thermal-mec-mcp`, `ee-verify-mcp`, `fw-hil-mcp`, `dfm-compliance-mcp`, and `phone-orch`) |
| [scripts/check_rf_mcp_oracle.py](scripts/check_rf_mcp_oracle.py) | Cross-language oracle validating live `rf-mcp` stdout JSON (exit `0` & exit `3`) against `verifier-report.schema.json` + 52-subcode registry |
| [scripts/check_thermal_mec_oracle.py](scripts/check_thermal_mec_oracle.py) | Cross-language oracle validating live `thermal-mec-mcp` stdout JSON (exit `0` & exit `3`) against `verifier-report.schema.json` + 52-subcode registry |
| [scripts/check_ee_verify_oracle.py](scripts/check_ee_verify_oracle.py) | Cross-language oracle validating live `ee-verify-mcp` stdout JSON (exit `0` & exit `3`) against `verifier-report.schema.json` + 52-subcode registry |
| [scripts/check_fw_hil_oracle.py](scripts/check_fw_hil_oracle.py) | Cross-language oracle validating live `fw-hil-mcp` stdout JSON (exit `0` & exit `3`) against `verifier-report.schema.json` + 52-subcode registry |
| [scripts/check_dfm_compliance_oracle.py](scripts/check_dfm_compliance_oracle.py) | Cross-language oracle validating live `dfm-compliance-mcp` stdout JSON (exit `0` & exit `3`, all 6 §4 subcodes) against `verifier-report.schema.json` + 52-subcode registry |
| [scripts/check_phone_orch_oracle.py](scripts/check_phone_orch_oracle.py) | Cross-language oracle validating live `phone-orch` stdout JSON (exit `0` 6/6 native verifiers & exit `3`), lockfile drift, and MCP token budget |
| [`solvers/`](solvers/) | Digest-pinned `x86_64` batch solver image recipe (`Dockerfile`, `smoke_test.sh`, `IMAGE_LOCK.json`) for remote Docker execution ([ADR 0005](docs/adr/0005-remote-solver-execution.md)) |
| [scripts/run_remote_solver.sh](scripts/run_remote_solver.sh) | Ephemeral SSH `docker run --rm` wrapper for `cellphone-solvers:v0.1.0` (`CG_SOLVER_HOST`, `make smoke-remote`) |
| [`cad/phone-v1-enclosure.sculta`](cad/phone-v1-enclosure.sculta) | Parametric `sculta` 3D enclosure & split-cavity internal packaging model (`73.0 × 152.0 × 9.05 mm`, `4,530 mAh` battery bay, 5 kill switches, 4 RF slits) |
| [scripts/check_sec_arch_oracle.py](scripts/check_sec_arch_oracle.py) | Cross-language oracle validating live `sec-arch-mcp` stdout JSON (exit `0` & exit `3`) against `verifier-report.schema.json` + 52-subcode registry |
| [scripts/build_mcad_proof.py](scripts/build_mcad_proof.py) | Runs `sculta` strict mechanical critique, exports `.glb`/`.step`/`.svg`/PNG proofs, strict `.sculta-meta.json` v1.0 sidecar, and validated `mechanical-contract.json` (`--sync-example`) |
