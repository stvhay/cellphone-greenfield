# Initial Execution Plan & Tooling Readiness Report

- **Date:** `2026-12-20`
- **Repository Baseline:** `cellphone-greenfield` (contract `0.1.0`, `main`, parent `b8a369e`)
- **Host Snapshot:** `macOS 27.2.1` (`arm64` Apple Silicon), Python `3.15`, `nix` / `direnv` / `brew` / `uv` / `gh` (`stvhay`) / `colima` / `lima` / `tart` present
- **Scope:** Initial report assessing how to execute the greenfield open smartphone plan and live readiness of every first-party, companion, external solver, and credential dependency.

---

## 1. Executive Readiness Scorecard

| Layer | Ready Now | Active / In Dev | Spec Only (0 Code) | Not Created / Missing | Key Takeaway |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **First-party & companion tools (12)** | **2** (`sculta`, `sculta-core` + aux `solidcraft-cli`) | **1** (`sculta-2d` Phase 2.1) | **2** (`electronics-part-finder`/`epf`, `Sculta-EDA`) | **7**–**8** (`ee-verify`, `sec-arch`, `fw-hil`, `rf`, `thermal-mec`, `dfm-compliance`, `phone-orch`, `lab-mcp` + `datasheet-mcp` merge decision) | Protocol spine & 3D MCAD are ready today; sourcing/verifiers/ECAD are next |
| **External physics / ECAD / FW / HIL kernels (13)** | **0** | — | — | **13** (`kicad-cli`, `ngspice`, `xyce`, `openEMS`, `Palace`, `ElmerSolver`, `ccx`, `dtc`, `renode`, `qemu-system-aarch64`, `probe-rs`, `openocd`, `sigrok-cli`) | **6** install natively on macOS ARM64 (`brew`/Cargo); **7** need a pinned Linux container (`colima`/`lima`) or custom build |
| **Python physics / datasheet libs (5)** | **0** in global Python | — | — | **5** (`skrf`, `fitz`, `pdfplumber`, `pydantic`, `jsonschema`) | Manage per-repo with `uv` (keeps `cellphone-greenfield` pure stdlib) |
| **Distributor API credentials (`dev-pass`)** | **0** | — | — | **2** (DigiKey v4, Mouser) | Names-only scan found no `digikey`/`mouser`/`partkb`/`epf` entries yet |
| **Contract & schema spine** | **6/6** schemas, **6/6** fixtures, `25/25` `DiagnosticCode`, `51/51` subcodes | — | — | 6-point drift vs. `electronics-part-finder` (`53e60ac`) | `cellphone-greenfield` validator is green; reconcile `epf` before M0 |

> **Bottom line:** You do **not** need to wait for `Sculta-EDA` or full EM/thermal solvers to start real forward progress. **Track A** (`electronics-part-finder`/`epf` + live SoC/RoT sourcing + `sculta` 3D enclosure prototype) and **Track B** (fixture-driven `sec-arch-mcp`, `ee-verify-mcp`, `fw-hil-mcp`, `phone-orch`) can execute in parallel starting today while `sculta-2d` closes Gate 2 on the critical path to `Sculta-EDA` `3A.1`.

---

## 2. End-to-End Execution Strategy (5-Track Parallel Blueprint)

```mermaid
flowchart LR
  subgraph A["Track A: Executable Today"]
    A1["Reconcile epf vs. contract"] --> A2["epf S1-S4 & M0-M6"]
    A2 --> A3["Live v1 SoC & RoT shootout"]
    A4["sculta 3D enclosure prototype"]
  end

  subgraph B["Track B: Decoupled Verifiers"]
    B1["sec-arch-mcp (fixture-driven)"]
    B2["ee-verify-mcp (power DAG + ngspice)"]
    B3["fw-hil-mcp (pinmux + dts + QEMU/Renode)"]
    B4["phone-orch (budget + incremental gate)"]
  end

  subgraph C["Track C: Critical Path ECAD"]
    C1["sculta-2d Gate 2"] --> C2["Sculta-EDA 3A.1 (Stages 1+2+4)"]
    C3["Fallback: KiCad-direct + epf verify-symbol"]
  end

  subgraph D["Track D: Physics & DFM Wrappers"]
    D1["Pinned Linux solver container (colima/lima)"]
    D1 --> D2["rf-mcp (openEMS/Palace + skrf)"]
    D1 --> D3["thermal-mec-mcp (Elmer/ccx + RSS)"]
    D4["dfm-compliance-mcp (HDI rulepacks)"]
  end

  subgraph E["Track E: Tape-Out & Bring-Up"]
    E1["Phase 4a: 6L non-HDI devboard"] --> E2["Phase 4b: 8-10L HDI EVT1 + CNC"]
    E2 --> E3["Phase 5: lab-mcp HIL & VNA loop"]
  end

  A3 --> E1
  A4 --> D2
  A4 --> D3
  B1 --> E1
  B2 --> E1
  B3 --> E1
  B4 --> E1
  C2 --> E1
  C3 -. "Escape hatch if 3A.1 lags" .-> E1
  D2 --> E2
  D3 --> E2
  D4 --> E1
```

### Wave-by-Wave Plan

1. **Track A — Sourcing, Silicon Truth & 3D Enclosure *(Ready Now)*:**
   - Decide whether `electronics-part-finder` (formerly `digikey-mcp` / `partkb`, renamed at `53e60ac` to `epf` / `epf-mcp`) absorbs planned `datasheet-mcp` as one repo and lock the 6-point contract mapping (Section 4, **P0-1**).
   - Provision DigiKey v4 + Mouser credentials into `~/.local/share/dev-pass` (`projects/epf/...`).
   - Run `epf` Spikes `S1–S4`, build `M0–M6` with a `cellphone-greenfield` contract emitter (`part-record.json` / `component-truth.json`), and execute the live v1 SoC shootout (**NXP i.MX8M Plus / i.MX95** vs. **Rockchip RK3588S / RK3566** vs. **TI AM62P / AM67A**) plus discrete open RoT availability (**OpenTitan Earl Grey** vs. **Tropic01**).
   - In parallel, prototype the parametric candybar enclosure (`152.0 × 73.0 × ≤9.8 mm`, CNC 6061-T6 midframe web, RF slits, replaceable battery bay, 5 kill-switch apertures) in `sculta 0.4.8-dev` emitting `.sculta-meta.json` v1.0 + `mechanical-contract.json`.
2. **Track B — Decoupled Pure-Rust Verifiers *(Does Not Wait for `Sculta-EDA`)*:**
   - Build `sec-arch-mcp`, `ee-verify-mcp`, `fw-hil-mcp`, and `phone-orch` as thin `sculta-core` (`5d025df`) MCP tools directly against canonical `electrical-intent.json` + `component-truth.json` + `phone-budget.json` fixtures and synthetic negative-test suites.
   - Install native macOS ARM64 binaries (`ngspice`, `dtc`, `qemu`, `kicad`) when ready for `ee-verify-mcp` and `fw-hil-mcp` oracle tests.
3. **Track C — ECAD Authoring Loop *(Critical Path + Escape Hatch)*:**
   - Primary path: Finish `sculta-variants` Stage 2 (`sculta-2d` Gate 2) → ship `Sculta-EDA` `3A.1` (Stages `1 + 2 + 4`, Specctra `.dsn`/`.ses`, deterministic-UUID `.kicad_pcb`, `mechanical-contract.json` bridge).
   - **Phase `4a` escape hatch:** If Phase `4a` hardware design starts before `Sculta-EDA` `3A.1` closes, author the 6L non-HDI bring-up devboard directly in **KiCad 10**, validate symbols/pinouts with `epf verify-symbol` (`.kicad_sym`), export `electrical-intent.json`, and run all Track B verifiers + `kicad-cli` ERC/DRC identically.
4. **Track D — Multi-Physics & DFM Wrappers *(Phase 3)*:**
   - Create a pinned ARM64 Linux solver container image run via `colima` / `lima` packaging `openEMS`/`Palace`, `Elmer`/`CalculiX`, `Renode`, `Xyce`, and `Freerouting` (JVM `.jar`).
   - Build `rf-mcp`, `thermal-mec-mcp`, and `dfm-compliance-mcp` wrapping those kernels behind `sculta-core` 4-verb envelopes.
5. **Track E — Two-Step Tape-Out & HIL Bring-Up *(Phases 4a → 4b → 5)*:**
   - **Phase `4a`:** 6L standard non-HDI bring-up carrier devboard (test points, current shunts, accessible RoT/EC/kill-switch verification). Must pass bench bring-up before committing HDI spend.
   - **Phase `4b`:** 8–10L `1+N+1` / `2+N+2` HDI pocket board inside CNC 6061-T6 midframe + RF-transparent back cover, passing `rf-mcp` ($S_{11}$/efficiency/SAR), `thermal-mec-mcp` (skin/junction/JEITA), and `dfm-compliance-mcp` rulepacks.
   - **Phase `5`:** `lab-mcp` (`probe-rs`/`openocd`, `sigrok-cli`, `LibreVNA`) feeding measured bench rails and `.s2p` curves back into `rf-mcp` and `thermal-mec-mcp`.

### Empirical Agent Effort Rollup (`effort-calibration` Baseline)

Estimates cite `ROADMAP.md` and `electronics-part-finder/docs/ROADMAP.md` (`P50–P85` **active agent minutes**, strictly separated from external/physical waits; no human calendar units):

| Workstream | Active Agent Min (`P50–P85`) | Parallel Wall Estimate | External / Physical Waits (Separate) |
| :--- | :---: | :---: | :--- |
| **`electronics-part-finder` (`S1–S4` + `M0–M6`)** | `226.8–400.3m` | `~90–160m` (parallel lanes) | DigiKey/Mouser key setup, PDF/mirror/git fetches, reviews |
| **`electronics-part-finder` optional (`M7a–M7c`)** | `45.9–76.1m` | `~25–40m` (3 parallel slices) | Optional LLM/VLM/Arrow/Nexar/Farnell keys |
| **`Sculta-EDA` `3A.1` + MCAD bridge** | `140–250m` sum | `55–95m` (4-shard) | `sculta-2d` Gate 2 dependency, `kicad-cli` install, L4 EE review |
| **Phase 2 verifiers (`ee`, `sec`, `fw`)** | `100–175m` sum | `35–60m` (3 parallel) | `ngspice`/`dtc`/`Renode` setup, negative-fixture review |
| **Phase 3 (`rf`, `thermal`, `dfm`, `orch`)** | `115–200m` sum | `35–65m` (3 `L` + 1 `M`) | Linux solver container image, fab rulepack confirmation |
| **Phase `4a` (6L Bring-Up DevBoard)** | `98–240m` | multi-wave | **Part shipping, PCB/PCBA fab, bench solder/probe, L4 EE sign-off** |
| **Phase `4b` (8–10L HDI EVT1 + CNC)** | `120–360m` | multi-wave | **HDI/VIPPO fab, CNC machining, battery sourcing, RF chamber** |
| **Phase `5` (`lab-mcp` + bring-up loops)** | `30–60m` + `12–20m`/loop | iterative | **Fixture wiring, manual probing, FCC/CE/SAR lab testing** |

---

## 3. Live Tool-by-Tool Readiness Matrix (`2026-12-20`)

### Table A — First-Party & Companion Tools

| Tool / Repo | Status | Local Path | Git HEAD | Readiness (0–5) | Blockers / Notes | Immediate Action |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| **`sculta` / `sculta-mcp`** | Ready (`0.4.8-dev`) | `/Users/hays/.local/bin/` | installed bin | **5 / 5** | None for 3D enclosure prototyping (`sculta-mcp` skips `--version` safely) | Prototype v1 enclosure + midframe |
| **`solidcraft-cli`** | Ready (`0.68.0`, aux) | `/Users/hays/.local/bin/` | installed bin | **4 / 5** | Auxiliary CAD (`.sc`, KiCad PCB import, sheet metal, GD&T) | Optional secondary check alongside `sculta` |
| **`sculta-core`** | Ready (protocol crates) | `/Users/hays/Projects/sculta-variants/sculta-core` | `5d025df` | **5 / 5** | Upstream dirty submodule pointer in `sculta-variants` | Reuse as workspace dep for Track B verifiers |
| **`sculta-doc`** | Ready (Stage 1.5.4 closed) | `/Users/hays/Projects/sculta-variants/sculta-doc` | `80eb661` | **5 / 5** | Optional doc/BOM report rendering | Reuse for EVT review packets |
| **`sculta-2d`** | Active dev (Phase 2.1) | `/Users/hays/Projects/sculta-variants/sculta-2d` | `246dc5b` | **2 / 5** | Gate 2 not closed; untracked inside `sculta-variants` | Close Gate 2 to unblock `Sculta-EDA` |
| **`electronics-part-finder` (`epf`)** | Spec only (0 code) | `/Users/hays/.t3/projects/electronics-part-finder` | `53e60ac` | **1 / 5** | Renamed from `digikey-mcp` (`partkb @ 3c9f1b4`) during session; no code, no remote, no keys, 6-pt contract drift | Reconcile contract & kick off Spikes `S1–S4` |
| **`datasheet-mcp`** | Uncreated (overlap) | — | — | **0 / 5** | Scope fully absorbed inside `electronics-part-finder` (`53e60ac`) | Decide merge vs. thin shim (P0-1) |
| **`Sculta-EDA`** | Spec only (Stage 3A) | `sculta-variants/docs/12-sculta-eda-architecture-notes.md` | — | **1 / 5** | Queued behind `sculta-2d` Gate 2 | Keep KiCad-direct Phase `4a` escape hatch |
| **`ee-verify-mcp`** | Uncreated | — | — | **0 / 5** | Needs repo scaffold + `ngspice` | Start Track B against JSON fixtures |
| **`sec-arch-mcp`** | Uncreated | — | — | **0 / 5** | Pure graph solver; zero external binaries needed | Highest-ROI first Track B verifier |
| **`fw-hil-mcp`** | Uncreated | — | — | **0 / 5** | Needs `dtc` + `qemu`/`Renode` | Start pinmux/DTS codegen against fixtures |
| **`rf-mcp`** | Uncreated | — | — | **0 / 5** | Needs `openEMS`/`Palace` container + `skrf` | Defer until Track D container spike |
| **`thermal-mec-mcp`** | Uncreated | — | — | **0 / 5** | Needs `Elmer`/`ccx` container (RSS stackup is pure Rust) | Pure-Rust RSS checker can start early |
| **`dfm-compliance-mcp`** | Uncreated | — | — | **0 / 5** | Needs target fab HDI rulepack selection | Confirm JLCPCB/PCBWay/Eurocircuits profile |
| **`phone-orch`** | Uncreated | — | — | **0 / 5** | Pure Rust coordinator over all 6 schemas | Start minimal budget + report aggregator |
| **`lab-mcp`** | Uncreated | — | — | **0 / 5** | Deferred to Phase 5 (needs physical `4a`/EVT1 hardware) | Install `openocd`/`sigrok-cli` at bring-up |

### Table B — External Open-Source Kernels & Host Environment (`macOS 27.2.1 arm64`)

| Tool / Package | Local Status | Packaging Path on Apple Silicon | Category |
| :--- | :---: | :--- | :--- |
| `nix`, `direnv`, `brew`, `uv`, `python3`, `gh`, `colima`, `lima`, `tart` | **Installed** | Ready (`cargo`/`rustc` supplied by repo `flake.nix` devShells; `docker` CLI absent, use `colima`/`lima`) | Host runtime |
| `kicad-cli` (`KiCad` 10.0.9) | MISSING | `brew install --cask kicad` (native ARM64) | Native macOS |
| `ngspice` (`47`) | MISSING | `brew install ngspice` (native ARM64) | Native macOS |
| `dtc` (`1.8.1`) | MISSING | `brew install dtc` (native ARM64) | Native macOS |
| `qemu-system-aarch64` (`11.2.0`) | MISSING | `brew install qemu` (native ARM64) | Native macOS |
| `openocd` (`0.12.0`) | MISSING | `brew install open-ocd` (native ARM64) | Native macOS |
| `sigrok-cli` (`0.7.2`) | MISSING | `brew install sigrok-cli` (native ARM64) | Native macOS |
| `probe-rs` | MISSING | `cargo install probe-rs-tools` or Nix flake (not bottled in Homebrew) | Cargo / Nix |
| `openEMS`, `Palace` | MISSING | **Not in Homebrew** — pinned ARM64 Linux container (`colima`/`lima`) or Nix/source build | Linux container |
| `ElmerSolver`, `CalculiX` (`ccx`) | MISSING | **Not in Homebrew** — pinned ARM64 Linux container (`colima`/`lima`) | Linux container |
| `Renode`, `Xyce`, `Freerouting` | MISSING | **Not in Homebrew** — pinned Linux container (`colima`/`lima`) / JVM `.jar` for `Freerouting` | Linux container |
| `skrf`, `fitz`, `pdfplumber`, `pydantic`, `jsonschema` | MISSING (global) | Install per companion repo venv via `uv` | Python (`uv`) |

### Table C — Accounts, Credentials & Remotes

| Item | Status | Notes |
| :--- | :---: | :--- |
| GitHub CLI (`gh`) | **Authenticated** | Logged in as `stvhay` via SSH protocol |
| `cellphone-greenfield` git remote | Missing | No `stvhay/cellphone-greenfield` repo on GitHub yet |
| `electronics-part-finder` (`epf`) git remote | Missing | Local-only at `/Users/hays/.t3/projects/electronics-part-finder` (`53e60ac`) |
| `sculta-variants` git remote | Present | `git@github.com:sculta-variants/sculta-variants.git` |
| `~/.local/share/dev-pass` API keys | Missing | Names-only scan found **0** `digikey`, `mouser`, `partkb`, or `epf` entries |

---

## 4. Top 6 Ranked Gaps, Contract Drifts & Concrete Mitigations

### P0-1 — `electronics-part-finder` (`epf @ 53e60ac`, formerly `digikey-mcp` / `partkb`) vs. `cellphone-greenfield` (`b8a369e`) Overlap & 6-Point Drift
`electronics-part-finder/docs/SPEC.md` (renamed from `digikey-mcp` / `partkb @ 3c9f1b4` to `epf` / `epf-mcp` at `53e60ac`) specifies a unified Python engine covering **both** `digikey-mcp` (sourcing/BOM) **and** planned `datasheet-mcp` (PDF slicing, quote-verified claims, `PinMap`, `PowerSequencing`, `verify-symbol`, and upstream Linux/`libcamera`/`WHENCE` openness gating). Six concrete mismatches must be reconciled before `epf` M0/M2b begins:

| # | Dimension | `cellphone-greenfield` (`CONTRACT.md` `0.1.0`) | `electronics-part-finder` (`docs/SPEC.md` `v1.0`) | Recommended Reconciliation |
| :---: | :--- | :--- | :--- | :--- |
| 1 | **Repo topology** | 2 repos (`digikey-mcp` + `datasheet-mcp`) | 1 unified MPN-centric repo (`epf`) | Adopt **1 repo** (`electronics-part-finder`) and retire separate `datasheet-mcp` repo (avoids duplicated MPN normalization & PDF blob store) |
| 2 | **Openness taxonomy** | 5-tier silicon policy (`O0–O4`) | 7-state driver/blob enum (`open_no_blob` … `unknown`) | Keep **7-state** as ground-truth fact in `epf`; add deterministic mapper `openness_enum -> O0..O4` on export to `component-truth.schema.json` |
| 3 | **CLI/MCP envelope & exit codes** | `sculta-core` `0/1/2/3` + `LintReport` | `0/2/3/4/5` + `{ok, data, warnings, meta}` | Read-only catalog queries may keep `{ok, data, meta}`, OR add a thin `--format sculta-lint` adapter for `phone-orch` / `verify-symbol` gates |
| 4 | **Units** | Explicit convenience suffixes (`_mm`, `_ma`, `_ms`) | Base SI (`m`, `A`, `s`) | Standardize lossless SI conversion inside `epf`'s exporter adapter targeting `cellphone-greenfield` JSON Schemas |
| 5 | **`PinRecord` fields** | Has `esd_clamp_to_rail` & `ground`/`rf` directions; lacks `diff_pair_group`/`diff_polarity` | Has `diff_pair_group`/`diff_polarity`; lacks `esd_clamp_to_rail` & `ground`/`rf` directions | **Merge union in contract `0.2.0`** (add `diff_pair_group`/`diff_polarity` to `component-truth`, add `esd_clamp_to_rail` + `ground`/`rf` to `epf`) |
| 6 | **Contract emission** | Expects `part-record.json` & `component-truth.json` | Defines internal SQLite/Pydantic models + symbol JSON contract | Add `epf export --schema part-record\|component-truth` milestone gate before `epf` M6 |

### P0-2 — `Sculta-EDA` `3A.1` Gated on `sculta-2d` Gate 2
`sculta-2d` (`246dc5b`) is actively in Phase 2.1, and `sculta-variants/AGENTS.md` gates Stage 3A behind Gate 2. **Mitigation:** run Track A + Track B immediately against schema fixtures, and preserve the **KiCad-direct Phase `4a` escape hatch** so hardware bring-up is never blocked by diagram-router polish.

### P1-3 — Apple Silicon macOS Packaging Gap for Physics Solvers
`openEMS`, `Palace`, `ElmerSolver`, `CalculiX` (`ccx`), `Renode`, `Xyce`, and `Freerouting` are not bottled in Homebrew on `arm64`. **Mitigation:** time-box a spike (`FU-004`) to build one pinned Linux container run via already-installed `colima` / `lima` rather than maintaining fragile ad-hoc macOS source builds.

### P1-4 — Live Phase 0 Silicon Sourcing & Credential Gaps
No DigiKey or Mouser API credentials exist in `~/.local/share/dev-pass` yet (`FU-003`). Critically, **discrete open Root of Trust off-the-shelf distributor availability** (OpenTitan Earl Grey vs. Tropic01 production silicon vs. eval parts), candidate SoC multi-distributor stock, and mainline display/camera driver parity remain unverified until live API + datasheet snapshots run.

### P1-5 — Contract Coverage & Subcode Drift
- *Resolved in this update:* Fixed `53` → `51` unique subcodes across `README.md`, `CONTRACT.md`, and `ADR 0002`; added the 3 missing example fixtures (`6/6` schemas covered); added battery-energy runtime validation and `CONTRACT.md` subcode registry parity to `scripts/validate_schemas.py` (`6/6` negative self-tests).
- *Deferred minor cleanup (`FU-005`):* `docs/verification-matrix.md` (`REQ-DFM-03`) currently reuses `DTS_NETLIST_DRIFT` for lockfile hash drift; introduce a dedicated `LOCKFILE_DRIFT` subcode during `CONTRACT.md` `0.2.0`.

### P2-6 — Repository Governance (`LICENSE`, Remote, CI)
`cellphone-greenfield` has no `LICENSE` file and no GitHub remote yet (`FU-002`). Choose license (`AGPL-3.0-only` to match `sculta-variants` vs. permissive `Apache-2.0` for schemas/contracts) and create the remote (private vs. public) so `.github/workflows/ci.yml` activates automatically on push.

---

## 5. Check-In Reassessment Protocol

Whenever you pop back in to reassess tooling and gaps, run:

```sh
make check && make audit
```

Or inspect machine-readable drift via `make audit-json`. Decisions ready whenever you want to advance:
1. **Approve `electronics-part-finder` (`epf`) unification** (merge `datasheet-mcp` into `electronics-part-finder` and apply the P0-1 mapping table).
2. **Choose `LICENSE` + GitHub remote visibility** for `cellphone-greenfield` (and optionally `electronics-part-finder`).
3. **Pick the first active build track:** (a) provision DigiKey/Mouser keys and start `epf` Spikes `S1–S4`, (b) start Track B `sec-arch-mcp` against fixtures, or (c) prototype the `sculta` 3D phone enclosure.

---

## 6. Follow-Up Resolution Addendum (`2026-12-20`)

### Live Audit Deltas Since Initial Snapshot (`8e552ec`)
- **`dev-pass` part-API credentials:** `0` → **`2`** (`projects/electronics-part-finder/digikey/client-id`, `projects/electronics-part-finder/digikey/client-secret`). Optional Mouser key remains tracked in `epf` M3.
- **`electronics-part-finder` (`epf`):** Active swarm `20261220-spikes-m0` on `main @ 53e60ac` (`m0-core @ 794d022` with 127 passing tests, `s1-digikey @ 83c6efc` GO, `s4-openness @ 0c92372` GO; `s2`/`s3` running).
- **`sculta-variants`:** `610689f` → **`3c692f6`** (clean tree; `sculta-2d` Phase 2.1 submodule attached).
- **`sculta-2d`:** `246dc5b` → **`60fd8b4`** (4-tool MCP server, CLI `0/1/2/3`, CoW `tx`, Phase 2.1 integration tests).

### Decisions Locked & Follow-Ups Closed
1. **`FU-001` (`epf` unification & 6-point drift — contract side locked):** Added [ADR 0004](../adr/0004-epf-unification-and-contract-bridge.md) retiring separate `datasheet-mcp`, recording the `7-state → O0–O4` openness mapping, unit/envelope bridge, and adding optional `diff_pair_group` / `diff_polarity` to [component-truth.schema.json](../../schemas/component-truth.schema.json) (enforced by `scripts/validate_schemas.py` Negative Test 7). Reciprocal `epf` M2b/M6 updates remain queued after swarm `20261220-spikes-m0`.
2. **`FU-002` (License & private GitHub remote — resolved):** Added **Apache-2.0** [LICENSE](../../LICENSE) (permissive for schemas/contracts; companion tools may use `AGPL-3.0-only`). Created **private** remote `stvhay/cellphone-greenfield` and pushed `main` to activate `.github/workflows/ci.yml`.
3. **`FU-003` (Distributor API credentials — resolved):** DigiKey v4 credentials live in `dev-pass` via `electronics-part-finder` (`s1-digikey` GO).
4. **`FU-004` (Solver container — re-targeted to `knuth` `x86_64`):** Added [ADR 0005](../adr/0005-knuth-remote-solver-execution.md). Read-only check confirmed `knuth` runs Debian 13 `x86_64` (i9-14900 24C/32T, 188 GiB RAM, ~144 GiB available, RTX 4070 Ti 12 GiB, 706 GB free, Docker `29.10.1`). Heavy/Linux-only solvers (`openEMS`, `Palace`, `ElmerSolver`, `ccx`, `Xyce`, `Renode`, `Freerouting`) target a digest-pinned `amd64` image invoked via ephemeral `ssh knuth docker run --rm` — **no web UI** and **no Caddy reverse proxy** for v1 (avoids idle RAM, auth surface, and `/srv/docker/proxy` host-wide Watchtower interrupting long solves). Fast tools stay local on macOS. Added opt-in `make audit-knuth` (`scripts/audit_tooling.py --knuth`).
5. **`FU-005` (`LOCKFILE_DRIFT` — resolved):** Added `LOCKFILE_DRIFT` (`REPRODUCIBILITY`, Layer 1) to [CONTRACT.md](../../CONTRACT.md) §4.1 (`51` → `52` unique subcodes) and updated `REQ-DFM-03` in [docs/verification-matrix.md](../verification-matrix.md).

---

## 7. Track A Milestone: 3D Enclosure Prototype (`#2`, `2026-12-20`)

Built [cad/phone-v1-enclosure.sculta](../../cad/phone-v1-enclosure.sculta) + [scripts/build_mcad_proof.py](../../scripts/build_mcad_proof.py) (`make cad`) in `sculta 0.4.8-dev`:
- **Packaging defect caught immediately:** Early fixture `examples/sample-mechanical-contract.json` sized the battery cutout at `56 × 48 × 3.2 mm` (`8.6 cm³`, `~1,450 mAh`) — physically unable to fit the locked `4,500 mAh @ 3.85 V` pack. Replaced with a split-cavity layout (upper 8L HDI mainboard `65.0 × 42.0 mm`, central `63.5 × 79.0 × 5.15 mm` battery bay = **`25,835 mm³` / `~4,530 mAh`**, lower `56.0 × 10.5 mm` USB-C/audio sub-PCB).
- **Verified geometry:** `15/15` watertight manifold parts in `16.71 ms`, `boolean_approximate=false`, body envelope `73.00 × 152.00 × 9.05 mm` (`<= 9.80 mm`), `9/9` explicit `clearance()` checks `>= 0.15 mm`, `11/11` `FlushContact` seams, zero `INTERSECTION`/`COLLISION`/`OVERLAP`/`NEAR_GAP` findings, zero camera bump, `rear_camera_module` welded to `1` solid shell after initial visual+lint review.
- **Contract outputs:** Emits `.sculta-meta.json` v1.0 (exact `Keepout3D` shape) and validated `mechanical-contract.json`, synced to [examples/sample-mechanical-contract.json](../../examples/sample-mechanical-contract.json).

---

## 8. Track B Milestone: `tools/` Workspace & `sec-arch-mcp` (`#1`, `2026-12-20`)

Decided per `sculta-variants/docs/00-suite-charter.md` that smartphone-specific verifiers do **not** belong inside `sculta-variants` (no artifact synthesis, no DSL, no proof renderer). Built a pure **Apache-2.0** Rust workspace inside [`tools/`](../../tools/) (`flake.nix` pinned to cached nixpkgs `1e69be93`, `rustc 1.99.1` locally, MSRV `1.88` for CI):
- **`tools/crates/phone-contract`:** `#[serde(deny_unknown_fields)]` structs for all 6 Draft 2020-12 schemas (verified directly against all 6 `examples/*.json` fixtures) plus wire-compatible `sculta-core` primitives (`DiagnosticCode` 25/25, silent-when-clean `VerifierReport`, `TxStack`, 4-verb JSON-RPC 2.0 MCP server `< 1,000` token guard, `ExitCode` `0/1/2/3`, `.sculta-meta.json` v1.0).
- **`tools/crates/sec-arch-mcp`:** Deterministic security verifier implementing all 8 registered §4.6 security subcodes + `SILICON_NDA_LOCKED` (multi-hop BFS DMA reachability, kill-switch back-powering & `ComponentTruth` ESD-pin cross-check, shared I2C/SPI bus-hang detection, RoT boot-chain completeness, debug-fuse lock, outer-layer trace exposure, BadUSB/PD clamp, `O0–O4` openness/blob policy), lazy `inspect(topic=...)` reference docs, atomic CoW rollback, CLI (`0/1/2/3`), and 4-verb stdio MCP server.
- **Cross-language verification:** Added [scripts/check_sec_arch_oracle.py](../../scripts/check_sec_arch_oracle.py), `make test-tools`, `rust-tools` CI job, and in-repo crate detection in [scripts/audit_tooling.py](../../scripts/audit_tooling.py).
