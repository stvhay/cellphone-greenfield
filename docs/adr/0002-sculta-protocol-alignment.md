# ADR 0002: `sculta-core` Protocol Alignment & `.sculta-meta.json` v1.0 Preservation

- **Status:** Accepted
- **Date:** `2026-12-20`
- **References:** `sculta-variants/docs/00-suite-charter.md`, `sculta-core/crates/sculta-meta/src/lib.rs`, `sculta-core/crates/sculta-lint/src/lib.rs`

## Context

`sculta` and `sculta-variants` already implement a verified agent-native protocol (`sculta-core`): 4-verb MCP (`eval`, `inspect`, `tx`, `export`), exit codes `0/1/2/3`, silent-when-clean `LintReport`, Four-Layer quality separation, and `.sculta-meta.json` v1.0. Upstream `sculta_meta::ScultaMeta` strictly enforces `schema_version == "1.0"` and defines `Keepout3D { refdes: String, bbox_mm: [f64; 6], layer: String }`. Similarly, `sculta_lint::DiagnosticCode` defines exactly 25 canonical variants serialized in `SCREAMING_SNAKE_CASE`.

Smartphone verification requires much richer data (ballout provenance, power DAGs, trust domains, kill-switch isolation proofs, RF band limits, Z-stackup tolerances) and 52 phone-specific diagnostic conditions.

## Decision

1. **Preserve `.sculta-meta.json` v1.0 untouched.** Never inject breaking fields into `ScultaMeta` or bump its schema version from `"1.0"`. Keep `keepouts_3d` in exact `sculta_meta::Keepout3D` shape.
2. **Place rich domain handoffs in 6 sibling Draft 2020-12 JSON Schemas** (`schemas/*.schema.json`), cross-referenced to source specs and `.sculta-meta.json` sidecars via lowercase 64-hex `sha256` digests.
3. **Preserve exact 25/25 `DiagnosticCode` parity** in `schemas/verifier-report.schema.json`. Every phone verifier emits a canonical `code` from `sculta_lint::DiagnosticCode` and attaches domain precision via an optional `subcode` field (52 documented values across 7 domains), optional extended hardware `location` fields (`layer`, `net`, `refdes`, `bbox_mm`), and optional `suggested_fix`.
4. **Match `sculta-core` process/MCP contracts across all stateful verifiers** (4-verb MCP `< 1,000` tokens/tool, exit codes `0/1/2/3`, silent-when-clean compact JSON, atomic CoW rollback on Layer 1 errors).

## Alternatives Considered

- **Bump `.sculta-meta.json` to v2.0 with embedded phone objects:** Rejected because it breaks existing `sculta-doc`, `sculta-2d`, and `sculta-core` Rust parsers and couples unrelated publishing tools to hardware schemas.
- **Add 52 new top-level `DiagnosticCode` enum variants upstream:** Rejected because it forces synchronized churn across `sculta-core` before verifiers even ship; `subcode` delivers full precision with zero breaking changes.
- **Invent an unrelated RPC protocol per verifier:** Rejected because agents would pay schema/prompt tax switching mental models between every tool.

## Consequences

- Existing `sculta-core` tooling parses every `verifier-report.json` and `.sculta-meta.json` cleanly on day one.
- `scripts/validate_schemas.py` actively checks exact 25/25 `DiagnosticCode` parity against `../sculta-variants/sculta-core/crates/sculta-lint/src/lib.rs` (overridable via `SCULTA_LINT_RS`) whenever the sibling repo is present.
- Optional upstream addition of `subcode` or hardware `Location` fields in `sculta-lint` remains a non-blocking future enhancement.
