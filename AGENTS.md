# `cellphone-greenfield` Repository Instructions

Canonical cross-tool interface contract, Draft 2020-12 JSON Schemas, v1 reference baseline, verification matrix, live tooling-readiness audit, and phased roadmap for **agent-native design of a modern, open, secure smartphone** (`tools/` houses the 8-crate Apache-2.0 Rust verifier workspace + `phone-orch`).

## ONE-TIME PRE-WORK GATE: Structural Audit & Ratchet Setup *(remove this section once complete)*

> **Before proceeding with new feature work** (unless the user explicitly asks to skip/defer this gate for an urgent task), run this one-time structural audit and guardrail setup:
>
> 1. **Read-only structural audit (`docs/plans/structural-audit.md`):** Consult `~/.agents/knowledge/skills/vendor/community/codebase-design/SKILL.md` and produce a concise architecture map ranking hotspots by `LOC × churn`, separating:
>    - **Pass A (deduplication / mechanical):** Resolve the active copy-and-diverge KiCad generator pair (`scripts/generate_phase4a_kicad.py` 4.5kL vs `scripts/generate_phase4a_revb_kicad.py` 6.0kL — 58% exact substantive line overlap, both actively edited: either factor out the shared core or freeze Rev A as archival) and split/consolidate oversized test suites (`software/ab-image/test_ab_rollback.py` 3.9kL, `tools/crates/sec-arch-mcp/tests/security_suite.rs` 2.8kL).
>    - **Pass B (production seams, 1 hotspot per slice):** Proposed deep-module splits for high-churn production/verifier monoliths (`scripts/check_phase4a_carrier.py` 6.0kL, `scripts/check_revb_dts_contract.py` 3.5kL, `tools/crates/sec-arch-mcp/src/rules.rs` 3.5kL, `scripts/build_gate1_leadership_pack.py` 2.8kL).
>    - **Test consolidation / deletion:** Flag overfitted (internal-pinned) or redundant tests to merge or delete.
> 2. **Zero-Day-1-error size ratchet:** Add a lightweight ratchet baseline (e.g., `.size-ratchet.json` + check wired into `make check`) enforcing `new files <= 800 LOC` and `existing allowlisted files cannot grow past recorded LOC` (ratcheting down automatically as files shrink).
> 3. **Confirm scope & execute cleanly:** Present the audit map and proposed Pass A / Pass B slices to the user for go-ahead (never mix structural refactors with feature work).
> 4. **Self-removal (mandatory):** Once the audit map and ratchet baseline are committed to `main` (and any approved one-time cleanup passes are finished or scheduled as follow-ups), **delete this entire `## ONE-TIME PRE-WORK GATE` section** from `AGENTS.md` in the completion commit.

## Current Status (2026-12-22)

- **Phases 0–3 complete:** Draft 2020-12 contract spine (`25/25` `DiagnosticCode` + `52/52` subcodes), 3D MCAD enclosure (`#2`), live `RK3588S` + `EG25-G` + staged `TROPIC01` RoT selection ([ADR 0007](docs/adr/0007-rk3588s-v1-target-and-imx95-watchlist.md)), remote `x86_64` solver container (`cellphone-solvers:v0.1.0`), and 8-crate Rust workspace.
- **Phase 4 (`4a-1`..`4a-5` Rev A.2 + `4a-Sanitize`) ready for Gate 1:** `8L 1+N+1` HDI KiCad 9 release (`designs/phase4a-carrier/rev-a-release/`, `ADR 0008`, `v2-verify-4a4-r4` PASS `23/23`), portability/hygiene gate (`4a-Sanitize`, `FU-021`), and complete **Gate 1 Review Pack** (`designs/phase4a-carrier/gate1-review-pack/GATE1-INDEX.md`: `ee-pack/` + `leadership-pack/`, `0` Phase 5 POs placed).
- **Next:** Fold the 6-item Rev B pre-fab delta ([ADR 0009](docs/adr/0009-v1-software-stack-and-rev-b-interface-delta.md), `FU-016`), complete blind human EE sign-off (`ADR 0008 §3` `#1–#5, #9`), and Leadership Go/No-Go at Gate 1 before any Phase 5 POs.
- **Check-in:** Run `make audit` (or `make audit-remote`) to refresh live binary, sibling-repo SHA, and solver-host readiness.
- Full milestone metrics, 21-doc index, and all 29 `make` targets live in [docs/AGENT_REFERENCE.md](docs/AGENT_REFERENCE.md).

## Canonical Documents

- [docs/AGENT_REFERENCE.md](docs/AGENT_REFERENCE.md) — full status snapshot, ADR/report map, and complete verification commands
- [CONTRACT.md](CONTRACT.md) — protocol invariants, Z-up mm frame, `25+52` diagnostic registry, and tool I/O matrix
- [ARCHITECTURE.md](ARCHITECTURE.md) — closed-loop pipeline, v1 hardware baseline, threat model, `O0–O4` policy
- [SOFTWARE.md](SOFTWARE.md) — locked v1 software stack (`postmarketOS` A/B, `Phosh`, EC-verified `TROPIC01` boot, PCM voice, Rev B delta)
- [ROADMAP.md](ROADMAP.md) — Phases 0–7, Gate 1/2 exit criteria, and `effort-calibration` estimates
- [PRODUCT.md](PRODUCT.md) — Layer 1 `SHALL` vs Layer 2 `SHOULD`, Craft Defaults, and deferred v2 non-goals

## Non-Negotiable Contract Invariants

- **`sculta-core` 4-verb MCP & exit codes:** Expose `eval`, `inspect`, `tx`, `export` (`< 1,000` schema tokens/tool), exit codes `0/1/2/3`, silent-when-clean `LintReport`, and atomic CoW rollback on Layer 1 errors.
- **`.sculta-meta.json` v1.0 untouched:** Never inject incompatible fields or bump `schema_version` from `"1.0"`. Keep `keepouts_3d` in exact `sculta_meta::Keepout3D` shape (`{refdes, bbox_mm, layer}` only).
- **Exact diagnostic parity:** Preserve exact `25/25` `sculta-lint::DiagnosticCode` variants in `schemas/verifier-report.schema.json` and `52/52` unique registered subcodes in `CONTRACT.md` §4 (zero duplicates).
- **Coordinate frame & units:** `right_handed_z_up_pcb_top_center` with explicit unit suffixes (`_mm`, `_ma`, `_ms`, etc.) and lowercase 64-hex `sha256` provenance links.
- **Openness & NDA boundaries:** AP boot/OS, RoT, and EC must stay `<= O1` (`O0` preferred); `O2` permitted only for isolated peripherals behind hardware boundaries + kill switches; `O3`/`O4` blocked. Never commit or leak project-scoped NDA artifacts or credentials.
- **Safe probing:** Never run `sculta-mcp --version` (blocks on stdio JSON-RPC) and never call `pass show` in audit scripts.

## Core Verification Commands

```sh
make venv               # uv sync --frozen (creates gitignored .venv/ for numpy/scipy/skrf/pymupdf)
make check              # validate_schemas.py + hygiene gate + concise tooling summary (CI-safe)
make validate           # JSON Schema, fixture, physics/policy, diff-pair, and parity checks
make test-tools         # cargo fmt/clippy/test over tools/ (8 crates) + 7 Python schema oracles
make phase4a-check      # Phase 4a carrier schema/SHA-link/phone-orch/BOM/offline-plates gate
make phase4a-gate1-check # Gate 1 EE + leadership review-pack SHA-256, parity, OPEN & hygiene gate
make audit              # read-only live readiness report (siblings, binaries, dev-pass key names)
```

Use `uv run --frozen python ...` for scientific/EDA scripts (`numpy`/`scipy`/`skrf`/`pymupdf`) and `uv add <pkg>` when new Python dependencies are needed; never hand-roll numeric solvers or commit `.venv/`.

## Git, License & Workspace Conventions

- Licensed under [Apache-2.0](LICENSE) (companion tools may choose `AGPL-3.0-only`). Private remote: `origin` (`stvhay/cellphone-greenfield`).
- Use Conventional Commits (`docs:`, `feat:`, `fix:`, `chore:`, `docs,feat:`).
- Global git config enforces signed commits (`commit.gpgsign = true`, `format.signoff = true`). In non-interactive shells, prefix `git commit` / `git push` with `SSH_AUTH_SOCK="$HOME/.1password/agent.sock"`. Never bypass signing.
- Keep `.agents/FOLLOWUPS.md` and `.t3/` untracked (gitignored). Never push without explicit user request.
