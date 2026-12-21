# `electronics-part-finder` (`epf`) Reciprocal Handoff Contract (ADR 0004 / `FU-001`)

- **Target repo:** `/Users/hays/Projects/electronics-part-finder` (same inode as `/Users/hays/.t3/projects/electronics-part-finder`)
- **Anchored baseline:** `main @ bcf7f41` (`feat(bom): add M5 shared BOM/constraints/lockfile models and FU-014 lazy secret resolution`; M1–M4 + M3 offline `611,138`-part JLCPCB/LCSC SQLite mirror, Mouser v1 adapter, and ECAD `.kicad_mod`/STEP parser landed)
- **Canonical schema owner:** `/Users/hays/Projects/cellphone-greenfield` (`0.1.0`)
- **Decision record:** [ADR 0004](adr/0004-epf-unification-and-contract-bridge.md)
- **Concurrency rule:** Do **not** apply these edits until `epf`'s active M5 parallel wave off `bcf7f41` (`t3/m5-pricing-lockfile`, `t3/m5-bom-audit-alternates`, `t3/m5-bom-io-adapters`) merges cleanly back into `main`. Apply as part of M6 or a dedicated post-M5 bridge commit.

---

## 1. Scope of Reciprocal Changes in `epf`

This document specifies the exact additive schema, mapper, CLI export, gate envelope, and conformance-test changes required in `epf` so it can emit schema-valid artifacts consumed directly by `cellphone-greenfield` (`sculta-eda`, `ee-verify-mcp`, `sec-arch-mcp`, `fw-hil-mcp`, `phone-orch`).

All internal `epf` invariants remain untouched:
- Canonical internal base-SI storage (`m`, `A`, `s`, `F`, `V`, `s`, `°C/W`).
- Read-only discovery envelope `{ok, data, warnings, meta}` with exit codes `0/2/3/4/5`.
- Strict NDA/project isolation (`.epf/local.sqlite` never leaks into `~/.local/share/epf/` or exports without explicit opt-in).

---

## 2. Additive SQLite Migration v4 (`src/epf/core/db.py`) + `PinRecord` Field

`sec-arch-mcp` (`tools/crates/sec-arch-mcp/src/rules.rs`) cross-checks `ComponentTruth.pins[].esd_clamp_to_rail` when proving anti-back-powering kill-switch isolation (`KILLSWITCH_BACKPOWER_PATH`). Because `epf @ 0567b05` already shipped Migration v3 (`m3_ecad_refs_and_mpn_aliases`), this column must be appended as **Migration v4**.

### Exact SQL Migration v4

Append to `MIGRATIONS` in `src/epf/core/db.py` (never rewrite migrations v1, v2, or v3):

```sql
-- Migration v4: cellphone-greenfield ADR 0004 back-powering ESD clamp metadata
ALTER TABLE pin_records ADD COLUMN esd_clamp_to_rail INTEGER;
```

- Column semantics: nullable integer (`NULL` = unknown / unverified, `0` = false, `1` = true).
- Pydantic model field on `PinRecord`: `esd_clamp_to_rail: bool | None = None`.
- Gate export rule: `schemas/component-truth.schema.json` defines `esd_clamp_to_rail` as an optional boolean (`type: "boolean"`). Omit the field when `None` (never emit `null`), and treat `None` as a warning or conservative "assume clamp present" signal only inside downstream verifiers when unverified.

---

## 3. Pin Direction Alignment (`PinRecord.direction`)

`epf` `docs/SPEC.md §7.1` defines 9 pin directions (`in`, `out`, `bidir`, `power_in`, `power_out`, `open_drain`, `passive`, `nc`, `dnc`). `schemas/component-truth.schema.json` adds `ground` and `rf` (which cannot be losslessly inferred from `passive` or `power_in`).

### Required `epf` Change

Add `"ground"` and `"rf"` to `epf`'s `PinDirection` enum (total 11 internal directions).

### Deterministic Export Map (`epf` -> `component-truth.schema.json`)

| `epf` `PinRecord.direction` | Exported `pin_entry.direction` | Notes |
| :--- | :--- | :--- |
| `in` | `input` | Renamed |
| `out` | `output` | Renamed |
| `dnc` | `nc` | Do-not-connect folds to `nc` |
| `bidir` | `bidir` | 1:1 |
| `open_drain` | `open_drain` | 1:1 |
| `power_in` | `power_in` | 1:1 |
| `power_out` | `power_out` | 1:1 |
| `ground` | `ground` | 1:1 *(new in `epf`)* |
| `rf` | `rf` | 1:1 *(new in `epf`)* |
| `passive` | `passive` | 1:1 |
| `nc` | `nc` | 1:1 |

---

## 4. Deterministic `7-state -> O0-O4` Openness Export Mapper (`src/epf/openness/`)

Map `epf`'s `OpennessClass` (`src/epf/core/models.py`) plus boolean metadata `open_rtl` (default `False` unless proven by public RTL/HDL repo provenance) into `component-truth.schema.json`'s `openness.tier`:

| `epf` `OpennessClass` | Condition | Exported `openness.tier` | `nda_required` | v1 Policy Outcome |
| :--- | :--- | :---: | :---: | :--- |
| `open_no_blob` | `open_rtl == True` | `O0` | `false` | Allowed across all domains |
| `open_no_blob` | `open_rtl == False` | `O1` | `false` | Allowed for AP/RoT/EC & peripherals |
| `open_driver_redistributable_blob` | — | `O2` | `false` | Allowed only for isolated peripherals (`cellular_baseband`, `wifi_bt_radio`, `gnss_receiver`) |
| `open_driver_vendor_blob` | — | `O3` | `false` | **Blocked** under v1 strict policy |
| `out_of_tree_vendor_sdk` | — | `O3` | `false` | **Blocked** |
| `nda_locked` | — | `O3` | `true` | **Blocked** |
| `unobtainable` | — | `O4` | `true` | **Blocked** |
| `unknown` | — | *(error — refuse valid export)* | — | Layer 1 gate failure (`UNKNOWN_OPENNESS`, exit `3`) |

Export invariant: Every entry in `openness.blobs[]` must include `{name, redistributable, signed, purpose}` with zero extra fields. Do not fabricate `O0` without verified open-RTL evidence. When known from upstream `WHENCE`/vendor docs, also populate ADR 0006's optional blob identification fields (`severity`: `B0–B4`, `execution_stage`: `boot_init_once | runtime_isolated_coprocessor | runtime_host_privileged | unknown`, `target_unit`, `dma_capable`, `sha256`, `license_spdx`, `source_url`) so `sec-arch-mcp` can surface exact blob risk rather than collapsing everything to an opaque boolean.

---

## 5. Unit Conversion & Export CLI (`epf export --schema part-record|component-truth`)

Add CLI subcommand:

```sh
epf export <mpn> --schema part-record [--out <path>] [--strip-private]
epf export <mpn> --package <pkg> --schema component-truth [--part-record-sha256 <hex>] [--out <path>]
```

### Lossless Unit Conversion Table (Internal Base SI -> Exported Suffixed Fields)

| `epf` Internal Field (Unit) | Scale Factor | Exported Field (Schema) |
| :--- | :---: | :--- |
| `length_m`, `width_m`, `max_height_m` (`m`) | `× 1_000` | `package.body_mm: [length, width, height]` (`part-record`) |
| `pkg_ball_pitch_m` / `pitch_m` (`m`) | `× 1_000` | `package.pitch_mm` (`part-record`) |
| `length_m`, `width_m`, `max_height_m` (`m`) | `× 1_000` | `body_bounds_mm.{courtyard_x_mm, courtyard_y_mm, max_height_mm}` (`component-truth`) |
| `max_distance_m` (`m`) | `× 1_000` | `decoupling_rules[].max_distance_mm` (`component-truth`) |
| `i_typ_a`, `i_max_a` (`A`) | `× 1_000` | `power_rails[].{i_typ_ma, i_max_ma}` (`component-truth`) |
| `min_delay_s`, `max_delay_s` (`s`) | `× 1_000` | `sequencing_edges[].{min_delay_ms, max_delay_ms}` (`component-truth`) |
| `min_capacitance_f` (`F`) | `× 1_000_000` | `decoupling_rules[].min_capacitance_uf` (`component-truth`) |
| `nominal_v`, `min_v`, `max_v`, `abs_max_*_v` (`V`) | `× 1` | `power_rails[].{v_nom_v, v_min_v, v_max_v}`, `pins[].{abs_min_v, abs_max_v}` (`component-truth`) |
| `r_theta_ja_c_per_w` (`°C/W`) | `× 1` | `body_bounds_mm.thermal_theta_ja_degc_per_w` (`component-truth`) |
| `lead_time_weeks` (weeks) | `round(× 7)` | `offers[].lead_time_days` (`int >= 0`, `part-record`) |

### Strict `additionalProperties: false` & Privacy Rules

1. **Sanitize before hashing or exporting:** Strip `AccountIdUsed`, `CustomerIdUsed`, `MyPricing`, `access_token`, cookies, `x-digikey-request-id`, and any project-scoped NDA flags before computing `provenance.snapshot_sha256` (lowercase 64-hex) or writing JSON.
2. **Exact timestamp format:** `YYYY-MM-DDTHH:MM:SSZ` (UTC, whole seconds, trailing `Z`).
3. **`part-record.schema.json` required keys:** `schema_version` (`"0.1.0"`), `mpn`, `manufacturer`, `category`, `package` (`{name, ...}`), `lifecycle`, `offers` (`minItems: 1`, `currency: "USD"`, `price_breaks` with `qty >= 1` and `unit_price_usd >= 0` float), `provenance` (`{source_tool, snapshot_sha256, fetched_at_utc}`).
4. **`component-truth.schema.json` required keys:** `schema_version` (`"0.1.0"`), `mpn`, `manufacturer`, `role`, `package`, `openness`, `drivers` (`linux_mainline`, `uboot_mainline`, `zephyr_mainline`), `pins` (`minItems: 1`), `power_rails`, `body_bounds_mm`, `provenance` (`{source_tool, datasheet_sha256, revision, extracted_at_utc}`).
5. **Diff-pair integrity:** Every `pin_entry` declaring `diff_pair_group` must set `diff_polarity` to `"P"` or `"N"`, and every group must contain exactly one `"P"` and one `"N"` pin.
6. **Cross-link:** Populate optional `part_record_sha256` with the lowercase 64-hex SHA-256 of the matching exported `part-record.json`.
7. **Pin provenance:** Each `pin_entry.provenance` requires `{source_sha256, page, table_ref, cross_checked_via}` where `cross_checked_via` uses only `["datasheet_pdf", "bsdl", "ibis", "vendor_pinmux_csv", "kicad_official", "manual_verified"]`. Map `epf`'s `source_tier` cleanly and reject export with exit `3` if a pin lacks verified provenance under `--strict`.
8. **Protocol-relative DigiKey URL normalization:** In `src/epf/sourcing/digikey.py` (`:990` `DatasheetUrl` and `:1747` `ProductUrl`), normalize `startswith("//")` to `f"https:{raw_url}"` **before** checking `startswith("/")` so protocol-relative `//mm.digikey.com/...` URLs are not mangled into `https://www.digikey.com//mm.digikey.com/...` on export.

---

## 6. Optional `sculta-lint` Gate Envelope Adapter (`--format sculta-lint`)

On gate commands (`epf verify-symbol` and `epf openness check`), support `--format sculta-lint` emitting `schemas/verifier-report.schema.json` (`sculta-lint::LintReport` compatible, silent-when-clean, exit codes `0/1/2/3`).

### Exit Code Mapping (`epf` -> `sculta-core`)

| Condition | `epf` default | `--format sculta-lint` |
| :--- | :---: | :---: |
| Pass (zero errors; warnings allowed) | `0` | `0` |
| Schema / parse / kernel failure | `2` or `5` | `1` |
| CLI usage / missing file / I/O error | `2` or `4` | `2` |
| Deterministic gate violation (pin mismatch, NDA, missing driver, `UNKNOWN_OPENNESS`) | `3` | `3` |

### Defect Code Mapping (`epf` -> Canonical `DiagnosticCode` + `CONTRACT.md` Subcode)

| `epf` Defect / Gate Code | Canonical `code` (`DiagnosticCode`) | `CONTRACT.md` `subcode` | Default Layer |
| :--- | :--- | :--- | :---: |
| `UNVERIFIED_PINMAP_GROUND_TRUTH` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `UNKNOWN_PIN_OR_BALL` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `MISSING_PIN_OR_BALL` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `PIN_COUNT_MISMATCH` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `PIN_NAME_MISMATCH` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `DIFF_PAIR_POLARITY_SWAP` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `POWER_DOMAIN_MISMATCH` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `DIRECTION_CONFLICT` | `ASSET_INTEGRITY` | `PINOUT_UNVERIFIED` | L1 |
| `NDA_LOCKED_SILICON` | `ASSET_INTEGRITY` | `SILICON_NDA_LOCKED` | L1 |
| `BLOB_POLICY_VIOLATION` | `ASSET_INTEGRITY` | `BLOB_POLICY_VIOLATION` | L1 |
| `NO_MAINLINE_DRIVER` | `EVIDENCE_COMPLETENESS` | `DRIVER_MISSING_MAINLINE` | L1 / L2 |
| `UNKNOWN_OPENNESS` | `EVIDENCE_COMPLETENESS` | `DRIVER_MISSING_MAINLINE` | L1 |
| `ACTIVE_ERRATA_ON_PIN` | `EVIDENCE_COMPLETENESS` | `ERRATA_UNMITIGATED` | L1 |

*(Note: Preserve the exact `epf` defect code inside `message` or `suggested_fix` so zero specificity is lost; do **not** invent unregistered `subcode` strings.)*

### 6.1 M5 BOM Lockfile Alignment (`epf.bom.lock.v1` ↔ `.sculta-lock.json` v1.0)

Maintain a clean, non-overlapping division of ownership between `epf` and `cellphone-greenfield` lockfiles:

| Artifact | Owner | What It Locks |
| :--- | :--- | :--- |
| **`bom.lock.json`** (`epf.bom.lock.v1`) | `electronics-part-finder` (`epf bom lock`) | Packaging-aware `5 / 100 / 1,000 / 10,000` build-ladder pricing, SMT attrition, MOQ/reel/JLCPCB feeder fees, offer allocations, and `PinMap`-diffed drop-in alternates (`drop_in_pin_compatible` > `footprint_compatible_repin` > `re_layout`). |
| **`.sculta-lock.json`** (`1.0`, `VersionLockFile`) | `dfm-compliance-mcp` & `phone-orch` | System-level physics, security, firmware, RF, thermal, HDI DFM, and release hash locking (`source_sha256` + `assets_sha256` + explicit ISO-8601 `lock_date`, finalized only when `lock_status == "final"` and zero L1 errors remain). |

Integration seam: `epf bom export` and `epf export --schema part-record` feed verified, sanitized `PartRecord` snapshots directly into `phone-orch` and `dfm-compliance-mcp` — neither tool tries to re-implement the other's lockfile format.

---

## 7. Cross-Repo Conformance Verification Commands

After implementing the bridge in `epf`, run both validators against exported fixtures:

```sh
# 1. Pure-stdlib JSON Schema + physics + diff-pair + subcode parity check
python3 /Users/hays/Projects/cellphone-greenfield/scripts/validate_schemas.py

# 2. Strict Rust serde deserialization (#[serde(deny_unknown_fields)])
cd /Users/hays/Projects/cellphone-greenfield && make test-tools
```

Additionally, add a pytest conformance test in `epf` (`tests/integration/test_cellphone_contract_export.py`) that validates `epf export --schema part-record`, `epf export --schema component-truth`, and `epf verify-symbol --format sculta-lint` outputs directly against `/Users/hays/Projects/cellphone-greenfield/schemas/*.schema.json`.
