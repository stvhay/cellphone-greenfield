# `cellphone-greenfield` Repository Instructions

Canonical cross-tool interface contract, Draft 2020-12 JSON Schemas, v1 reference baseline, verification matrix, live tooling-readiness audit, and phased roadmap for **agent-native design of a modern, open, secure smartphone**.

## Current Status Snapshot (`2026-12-20`)

- **Phase 0 contract spine:** Complete in this repository (`6/6` Draft 2020-12 schemas, `6/6` example fixtures, pure-stdlib validator, `25/25` `sculta-lint::DiagnosticCode` parity, `52/52` `CONTRACT.md` subcodes incl. `LOCKFILE_DRIFT`, `8/8` negative self-tests).
- **3D MCAD enclosure prototype (`#2`):** Complete in [`cad/phone-v1-enclosure.sculta`](cad/phone-v1-enclosure.sculta) + [scripts/build_mcad_proof.py](scripts/build_mcad_proof.py) (`make cad`: 15 watertight manifold parts in ~17 ms, `boolean_approximate=false`, `73.0 × 152.0 × 9.05 mm` body, `25.84 cm³` / ~4,530 mAh split-cavity battery bay, 9/9 clearances `>= 0.15 mm`, synced to [examples/sample-mechanical-contract.json](examples/sample-mechanical-contract.json)).
- **Phase 4a Slice `4a-1` bring-up carrier contract bundle:** Complete in [`designs/phase4a-carrier/`](designs/phase4a-carrier/) (`6L` `standard_4l_6l` FR-4 non-HDI, `RK3588S` + `RK806S-5` + `STM32U575RIT6` + staged `MIKROE-6559` + `EG25GGB-MINIPCIE` + `BQ25890RTWR` + `FUSB302BMPX` + `ES8316` + `TPS62A06DRLR` + `TS3USB221ARSER` + `TXU0304PWR` ×2 + `TS5A3159ADBVR` ×2 + `TPS22918DBVR` ×5 + `SN74LVC1G08DBVR` + `TPD4E05U06DQAR` ×2, 15 dated `PartRecord` snapshots [read-only JLCPCB SQLite mirror + DigiKey v4] + 14 manifest-pinned PDF-verified `ComponentTruth` records, 26 instances, 13 rails, verified via `make phase4a-check` [incl. 119/119 negative self-tests, 18 honest L2 warnings] and opt-in `make phase4a-smoke-knuth`).
- **Phase 4a Slice `4a-2` openness, `FU-009`/`FU-012`, & `epf` M5 BOM lock:** Complete in [`designs/phase4a-carrier/SLICE-4A-2-REPORT.md`](designs/phase4a-carrier/SLICE-4A-2-REPORT.md), [`bom.yaml`](designs/phase4a-carrier/bom.yaml) (`44` lines / `77` placements), [`constraints.yaml`](designs/phase4a-carrier/constraints.yaml), and deterministic [`bom.lock.json`](designs/phase4a-carrier/bom.lock.json) (`epf.bom.lock.v1`, `44/44` priced @ `qty=5`, `$437.02/bd` amortized / `$2,460.72` MOQ-1 `BULK`/`TRAY`, `0` bus collisions, `STOCK_CLIFF` on `U1`/`U2`/`U21,U22` @ `qty=100`); `epf openness sync` populated (`51,168` driver + `277` `WHENCE` entries across 6 pinned SHAs), selecting `LBEE5HY1MW-230` (generic FW in `WHENCE[89]`, `U29` `TPS63802DLAR` `3.70 V` buck-boost + `EN` hold-off + cascaded `U36`/`U37` `TPS3808` supervisors + `U38` `SN74AUP2G14DCKR` Schmitt + `U13`/`U33`/`U34`/`U35` sequencing & isolation) & dual-sourced `MAX-M10S-00B` GNSS (`3.3 V`-only w/ `U17` + `U32`), `U16` `TPS22975DSGR`, `4× INA232BIDDFR` (`1.8 V` I²C) + `2 mΩ` shunts (`<= 3%` IR drop), `0.6 V` `VDDQ` LPDDR4X metadata, and `J9–J11` SMA jacks; **`FU-009` closed** (`RK3588S2` removed from `pin_compatible_alternates` due to `AN37`/`AN38` `VSS` vs `MIPI_CSI0_CLK1P/N` short hazard, guarded by `scripts/check_phase4a_bom.py`); **`FU-012` resolved** for Slice `4a-4` schematic wiring.
- **Phase 4a Slice `4a-3` technical plates & verifier polish:** Complete in [`designs/phase4a-carrier/plates/`](designs/phase4a-carrier/plates/) (`system-architecture`, `power-tree`, and `kill-switch-isolation` `sculta-2d` plates w/ strict `.sculta-meta.json` v1.0, `0` errors/warnings/crossings, grounded in `bom.yaml` + `SLICE-4A-2-REPORT.md`) + [scripts/build_phase4a_plates.py](scripts/build_phase4a_plates.py) (strict `ElementTree` XML comparator, `--offline`, `--check`, `--self-test` incl. 20/20 live re-exports); **`FU-010` closed** (`phone-orch` `DiagDeduper` preserves same-verifier distinct messages, tracks `subcode: None`, validates `external_reports[]` against 52/52 subcodes, draft stale-lockfile/unfinalized manifest handling) and **`FU-011` `sec-arch-mcp` `cut_rails[]` referential check closed** (canonical `KILLSWITCH_BACKPOWER_PATH`, 5 switched rails added to `examples/sample-electrical-intent.json`). Slice `4a-4` (KiCad HDI layout & fab release) awaits architectural reframing.
- **Apache-2.0 Rust tools workspace (8 crates, 6 live verifiers + master orchestrator; Phase 3 closed):** [`tools/`](tools/) houses `phone-contract` (serde structs for all 6 schemas + `sculta-core` wire-compatible `DiagnosticCode`/CoW `TxStack`/4-verb MCP/`ExitCode` `0/1/2/3`/`.sculta-lock.json` v1.0 `VersionLockFile`), `sec-arch-mcp` (all 8 §4.6 security subcodes + `SILICON_NDA_LOCKED`), `rf-mcp` (all 6 §4.4 RF subcodes, analytic L-match, `knuth` `openEMS`/`scikit-rf` wrapper), `thermal-mec-mcp` (all 7 §4.5 mechanical/thermal/acoustic subcodes, `knuth` `ElmerSolver`/`CalculiX` wrapper), `ee-verify-mcp` (all 10 §4.2 power/sequencing/battery/IR/PDN/SPICE subcodes, `knuth` `ngspice` wrapper), `fw-hil-mcp` (all 5 §4.7 pinmux/bank/addr/DTS/boot subcodes, `.dts`/Zephyr EC codegen, `knuth` `dtc`/`QEMU`/`Renode` wrapper), `dfm-compliance-mcp` (HDI fab rulepacks, ESD/battery/regulatory compliance, EOL/single-source warnings, `LOCKFILE_DRIFT`, deterministic `fab-bundle-manifest.json`), and `phone-orch` (master budget/energy/BOM/lockfile evaluator, native in-process execution of all 6 verifiers, SHA-256 fingerprint cache, system delta reporting). Nix devShell in `flake.nix`, `make test-tools` (all 8 crates + 7 Python schema oracles), `make phase3-dry-run`, opt-in `make {rf,thermal,ee,fw}-smoke-knuth`. Smartphone-specific verifiers live here rather than inside `sculta-variants`. Audit reports **`11 code, 1 spec-only, 1 missing [lab-mcp]`**.
- **Live sibling status:**
  - `sculta` (`0.4.8-dev`) and `sculta-mcp` installed at `/Users/hays/.local/bin/`. `solidcraft-cli` (`0.68.0`) available as auxiliary CAD.
  - `/Users/hays/Projects/sculta-variants` (`5b2639f`): `sculta-core @ 5d025df`, `sculta-doc @ 1fd1b32` (Stage 1.6 Tufte micro-visuals + scale-integrity guards), `sculta-2d @ 368b850` (Phase 2.2 Hanan A\* router + hierarchical Sugiyama seeder + `rstar` multi-slot labeler + `layout()` directive); Gate 2 Phases 2.3–2.4 remain open — `Sculta-EDA` Stage `3A.1` is queued behind Gate 2.
  - `/Users/hays/.t3/projects/electronics-part-finder` (`8f4f43d`, **`epf` / `epf-mcp`**; same inode as `/Users/hays/Projects/electronics-part-finder`): unified sourcing + datasheet/pinmap truth + silicon openness repo (retires separate `datasheet-mcp`, [ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md)); M1–M6 merged (incl. M3 offline `611,138`-part JLCPCB/LCSC SQLite mirror, M4 `upstream.sqlite` synced with `51,168` drivers + `277` `WHENCE` entries, M5 `epf bom {check,price,risk,lock,diff}`, M6 MCP parity); 3 `dev-pass` part-API keys live. Reciprocal bridge handoff ready in [docs/epf-handoff-contract.md](docs/epf-handoff-contract.md) (Migration v4, unblocked post-M6).
- **Phase 0 live silicon & RoT shootout (`#4`) + ADR 0007 pivot:** Complete in [docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md](docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md) + `scripts/probe_phase0_silicon.py` + `12` live sanitized DigiKey v4 `PartRecord` snapshots in `examples/phase0-sourcing/` (validated by Python & Rust `phone-contract`). Locked by [ADR 0006](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) and **[ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)**: **Rockchip `RK3588S`** primary v1 AP (LCSC/JLCPCB `C7422743`, 16 GB LPDDR4X/5, `4×A76+4×A55`, 6 TOPS `rocket` NPU, `10L 2+N+2` HDI, disclosed `B1` `rk3588_ddr_*` + redistributable `B2` `mali_csffw*`), **NXP `i.MX95`** #1 open-BSP/LTS strategic watchlist (`630+` DigiKey stock, awaiting `neoisp`), **NXP `i.MX8M Plus`** minimal-blob fallback (`1,331` DigiKey stock, `etnaviv`), `EG25-G` replacing obsolete `LARA-R6001D`, staged `MIKROE-6559` (`49` units, `$19.00`) → bare `TROPIC01 QFN-32` / OpenTitan RoT (`FU-007`), and `B0–B4` blob severity disclosure enforced & surfaced by `sec-arch-mcp`.
  - Heavy `x86_64` physics/emulation solvers (`openEMS`, `ElmerSolver`, `ccx`, `ngspice`, `gmsh`, `scikit-rf`, `Renode`, `freerouting-cli`, `dtc`, `qemu-system-aarch64`) are built & locked on `knuth` as `cellphone-solvers:v0.1.0` (`solvers/IMAGE_LOCK.json`, `1.85 GB`, `10/10` smoke checks passing via `make smoke-knuth`, ephemeral `ssh knuth docker run --rm`, no web UI / no Caddy proxy, [ADR 0005](docs/adr/0005-knuth-remote-solver-execution.md); optional `Palace`/`Xyce` deferred to v0.2.0).
  - Remaining planned companion repo (`lab-mcp`, Phase 5): not yet created (pure-domain smartphone verifiers live in `tools/crates/`, not `sculta-variants`).
- **Run `make audit` (or `make audit-knuth`) at every check-in** to refresh live binary, repo SHA, Python package, credential-name, and remote solver-host readiness.

## Canonical Document Map

1. [README.md](README.md) — Charter, ecosystem table, quickstart, and document index
2. [CONTRACT.md](CONTRACT.md) — Protocol invariants, Z-up mm frame, IDs, sidecars, `epf` bridge, `25+52` diagnostic registry, and tool I/O matrix
3. [ARCHITECTURE.md](ARCHITECTURE.md) — Closed-loop pipeline, locked v1 hardware baseline, threat model, `O0–O4` policy, build-vs-wrap matrix
4. [ROADMAP.md](ROADMAP.md) — Phases 0–5, entry/exit gates, re-plan triggers, and `effort-calibration` estimates
5. [docs/verification-matrix.md](docs/verification-matrix.md) — `REQ-*` traceability table to verifiers, codes, layers, and oracles
6. [docs/adr/0001-v1-reference-baseline.md](docs/adr/0001-v1-reference-baseline.md) — Mainline open SoC, isolated baseband, open RoT, Zephyr EC, `4a → 4b` tape-out
7. [docs/adr/0002-sculta-protocol-alignment.md](docs/adr/0002-sculta-protocol-alignment.md) — `sculta-core` alignment and `.sculta-meta.json` v1.0 preservation
8. [docs/adr/0003-build-vs-wrap-solvers.md](docs/adr/0003-build-vs-wrap-solvers.md) — Custom Rust verifiers vs. wrapped open-source physics kernels
9. [docs/adr/0004-epf-unification-and-contract-bridge.md](docs/adr/0004-epf-unification-and-contract-bridge.md) — Unified `electronics-part-finder` (`epf`), `7-state → O0–O4` mapping, unit/envelope bridge, and `PinRecord` union
10. [docs/adr/0005-knuth-remote-solver-execution.md](docs/adr/0005-knuth-remote-solver-execution.md) — Remote `x86_64` solver image on `knuth` via ephemeral SSH `docker run --rm` (no web UI / no Caddy proxy)
11. [docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md](docs/adr/0006-v1-silicon-selection-and-blob-severity-policy.md) — `EG25-G`, staged `MIKROE-6559` → `TROPIC01` RoT, and `B0–B4` blob severity disclosure ladder (AP superseded by ADR 0007)
12. [docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) — Rockchip `RK3588S` primary v1 AP (`C7422743`), NXP `i.MX95` open-BSP/LTS watchlist, `i.MX8M Plus` minimal-blob fallback, and `B1`/`B2` AP blob disclosure exceptions
13. [docs/reports/2026-12-20-execution-and-tooling-readiness.md](docs/reports/2026-12-20-execution-and-tooling-readiness.md) — Initial 5-track execution report, readiness matrix, ranked gaps, and follow-up addendum
14. [docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md](docs/reports/2026-12-20-phase0-soc-and-rot-shootout.md) — Phase 0 live DigiKey v4 + upstream openness SoC shootout and open RoT supply audit
15. [PRODUCT.md](PRODUCT.md) — Formal v1 product requirements separating Layer 1 `SHALL` vs Layer 2 `SHOULD`, Craft Defaults, and deferred v2 non-goals (`FU-008`)
16. [docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md](docs/plans/2026-12-20-phase4a-bringup-carrier-plan.md) — Phase 4a 6-layer non-HDI bring-up carrier devboard plan grounded in live `epf` JLCPCB stock and `sculta-2d` Phase 2.2 capabilities
17. [docs/epf-handoff-contract.md](docs/epf-handoff-contract.md) — Reciprocal ADR 0004 handoff spec for `epf` (`FU-001`, Migration v4, post-M5 bridge)
18. [`schemas/`](schemas/) & [`examples/`](examples/) — Draft 2020-12 contracts, validated conformance fixtures, and 12 live Phase 0 `PartRecord` snapshots

## Non-Negotiable Contract Invariants

- **`sculta-core` 4-verb MCP & exit codes:** Stateful synthesis/verifier tools expose `eval`, `inspect`, `tx`, `export` (`< 1,000` schema tokens/tool), exit codes `0/1/2/3`, silent-when-clean `LintReport`, and atomic CoW rollback on Layer 1 errors.
- **`.sculta-meta.json` v1.0 untouched:** Never inject incompatible fields or bump `schema_version` from `"1.0"`. Keep `keepouts_3d` in exact `sculta_meta::Keepout3D` shape (`{refdes, bbox_mm, layer}` only).
- **Exact diagnostic parity:** Preserve exact `25/25` `sculta-lint::DiagnosticCode` variants in `schemas/verifier-report.schema.json` and `52/52` unique registered subcodes in `CONTRACT.md` §4 (zero duplicates).
- **Coordinate frame & units:** `right_handed_z_up_pcb_top_center` with explicit unit suffixes (`_mm`, `_ma`, `_ms`, etc.) and lowercase 64-hex `sha256` provenance links.
- **Openness & NDA boundaries:** AP boot/OS, RoT, and EC must stay `<= O1` (`O0` preferred); `O2` permitted only for isolated peripherals behind hardware boundaries + kill switches; `O3`/`O4` blocked. Never commit or leak project-scoped NDA artifacts or credentials.
- **Safe probing:** Never run `sculta-mcp --version` (blocks on stdio JSON-RPC) and never call `pass show` in audit scripts.

## Verification & Reassessment Commands

```sh
make check       # validate_schemas.py + concise tooling summary (CI-safe)
make validate    # pure-stdlib JSON Schema, fixture, physics/policy, diff-pair, and parity checks
make cad         # build & verify 3D phone enclosure via sculta (writes gitignored cad/out/)
make test-tools  # cargo fmt/clippy/test over tools/ (8 crates) + 7 Python schema oracles
make phase3-dry-run # end-to-end phone-orch dry-run across all 6 native verifiers (exit 0, silent)
make phase4a-check  # Phase 4a carrier schema/SHA-link/phone-orch/BOM/offline-plates gate (exit 0, honest L2 warnings)
make phase4a-plates # live sculta-2d XML/meta verification of the 3 Phase 4a technical plates
make phase4a-plates-self-test # negative mutation checks + 20/20 live sculta-2d re-exports
make phase4a-smoke-knuth # opt-in live ngspice+ElmerSolver+dtc/QEMU/Renode checks on Phase 4a carrier
make audit       # read-only live Markdown report of host, sibling repos, binaries, and dev-pass key names
make audit-knuth # opt-in read-only SSH probe of remote x86_64 solver host knuth
make smoke-knuth       # opt-in 10-solver functional smoke test on knuth (ADR 0005)
make rf-smoke-knuth    # opt-in live openEMS + scikit-rf RF smoke run on knuth via rf-mcp
make thermal-smoke-knuth # opt-in live ElmerSolver thermal smoke run on knuth via thermal-mec-mcp
make ee-smoke-knuth    # opt-in live ngspice power/PDN smoke run on knuth via ee-verify-mcp
make fw-smoke-knuth    # opt-in live dtc+QEMU+Renode HIL smoke run on knuth via fw-hil-mcp
make audit-json  # structured JSON output from audit_tooling.py
```

## Git, License & Workspace Conventions

- Licensed under [Apache-2.0](LICENSE) (companion tools may choose `AGPL-3.0-only`). Private remote: `origin` (`stvhay/cellphone-greenfield`).
- Use Conventional Commits (`docs:`, `feat:`, `fix:`, `chore:`, `docs,feat:`).
- Global git config enforces signed commits (`commit.gpgsign = true`, `format.signoff = true`). In non-interactive shells, prefix `git commit` / `git push` with `SSH_AUTH_SOCK="$HOME/.1password/agent.sock"`. Never bypass signing.
- Keep `.agents/FOLLOWUPS.md` and `.t3/` untracked (gitignored).
- Never push to a remote without explicit user request.
