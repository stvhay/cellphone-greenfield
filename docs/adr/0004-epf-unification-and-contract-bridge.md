# ADR 0004: Unify Sourcing & Silicon Truth in `electronics-part-finder` (`epf`) and Lock Contract Bridge

- **Status:** Accepted
- **Date:** `2026-12-20`
- **Deciders:** Project owner (explicit approval)
- **References:** `/Users/hays/.t3/projects/electronics-part-finder/docs/SPEC.md`, [CONTRACT.md](../../CONTRACT.md), [ADR 0002](0002-sculta-protocol-alignment.md)

## Context

`cellphone-greenfield` `0.1.0` originally split component sourcing (`digikey-mcp` → `part-record.json`) and silicon truth/openness (`datasheet-mcp` → `component-truth.json`) into two separate companion repositories. Meanwhile, `/Users/hays/.t3/projects/electronics-part-finder` (renamed from `digikey-mcp` / `partkb @ 3c9f1b4` to `epf` / `epf-mcp` at `53e60ac`) converged on a single MPN-centric local-first knowledge base covering sourcing, BOM economics, datasheet PDF slicing, quote-verified `SpecClaim`s, `PinMap`/`PowerSequencing`, BSDL/IBIS/pinmux importers, `verify-symbol`, and upstream Linux/`libcamera`/U-Boot/Coreboot/Zephyr/`linux-firmware` openness indexing.

Maintaining two separate repositories would duplicate MPN normalization, content-addressed PDF blob storage, and conflict tracking. Six concrete contract differences also existed between `cellphone-greenfield` `0.1.0` and `epf` `v1.0` (`53e60ac`).

## Decision

1. **Adopt one unified companion repository (`electronics-part-finder` / `epf` / `epf-mcp`) and retire planned `datasheet-mcp`.**
2. **Lock the 6-point cross-repo reconciliation contract:**
   1. **Repo topology:** `electronics-part-finder` owns both `part-record.json` and `component-truth.json` production; no separate `datasheet-mcp` repo is planned.
   2. **Deterministic `7-state → O0–O4` openness mapping** (applied on export from `epf`'s ground-truth taxonomy into `component-truth.schema.json`):

      | `epf` Ground-Truth Classification | `cellphone-greenfield` Tier | v1 Gate Outcome |
      | :--- | :---: | :--- |
      | `open_no_blob` (open RTL/hardware) | `O0` | Allowed across all domains |
      | `open_no_blob` (closed RTL, public TRM, mainline open driver, zero blobs) | `O1` | Allowed for AP/RoT/EC & all peripherals |
      | `open_driver_redistributable_blob` | `O2` | Allowed only for isolated peripherals (`baseband`, `wifi_bt`, `gnss`) |
      | `open_driver_vendor_blob` | `O3` | **Blocked** under v1 strict policy |
      | `out_of_tree_vendor_sdk` | `O3` | **Blocked** |
      | `nda_locked` | `O3` | **Blocked** |
      | `unobtainable` | `O4` | **Blocked** |
      | `unknown` | *(unmapped)* | Layer 1 gate failure (`UNKNOWN_OPENNESS`) until audited |

   3. **CLI/MCP envelope boundary:** `epf` retains `{ok, data, warnings, meta}` and exit codes `0/2/3/4/5` for read-only discovery/lookup commands, while emitting schema-valid `part-record.json` / `component-truth.json` artifacts and `sculta-core`-compatible `verifier-report.json` envelopes (`0/1/2/3`) at `phone-orch` and `verify-symbol` gates.
   4. **Unit conversion boundary:** `epf` stores canonical base SI internally (`m`, `A`, `s`, `F`) and converts losslessly at `epf export --schema part-record|component-truth` into `cellphone-greenfield`'s explicit suffixed fields (`_mm`, `_ma`, `_ms`, `_uf`).
   5. **`PinRecord` union:** `schemas/component-truth.schema.json` adds optional `diff_pair_group` (`string`) and `diff_polarity` (`"P" | "N" | "na"`) immediately (backwards-compatible within `schema_version: "0.1.0"`). Reciprocal `epf` M2b/M6 updates (`esd_clamp_to_rail`, `ground`/`rf` pin directions, and `epf export --schema part-record|component-truth`) are queued in `FU-001` once `epf`'s active `20261220-spikes-m0` swarm completes.
   6. **Contract ownership:** `cellphone-greenfield` remains the canonical schema/contract source of truth; `epf` conformance-tests its exported JSON against `schemas/*.schema.json`.

## Alternatives Considered

- **Keep two separate repos (`digikey-mcp` + `datasheet-mcp`):** Rejected; duplicates MPN identity, SQLite/blob storage, and provenance/conflict logic.
- **Force `epf` to drop its base-SI internal model or read-only `{ok, data, meta}` envelope:** Rejected; `epf`'s internal model serves general PCB design cleanly outside `cellphone-greenfield`. A thin export adapter keeps both repos clean.

## Consequences

- `CONTRACT.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `docs/verification-matrix.md`, `README.md`, `AGENTS.md`, schemas, fixtures, and `scripts/audit_tooling.py` now track unified `electronics-part-finder` (`epf`) and omit retired `datasheet-mcp`.
- `scripts/validate_schemas.py` enforces differential-pair polarity completeness (`diff_pair_group` pairs must contain both `"P"` and `"N"` halves) on `component-truth` payloads.
- `electronics-part-finder` is intentionally untouched by this ADR commit while its `20261220-spikes-m0` swarm completes.
