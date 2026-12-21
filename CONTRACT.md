# Cross-Tool Interface Contract

- **Contract Version:** `0.1.0`
- **Upstream Sidecar Compatibility:** `.sculta-meta.json` `schema_version: "1.0"` (`sculta-core/crates/sculta-meta`)
- **Upstream Diagnostic Compatibility:** `sculta-lint::LintReport` & 25 `DiagnosticCode` variants (`sculta-core/crates/sculta-lint`)
- **JSON Schema Dialect:** Draft 2020-12 (`https://json-schema.org/draft/2020-12/schema`)

---

## 1. Protocol Invariants (`sculta-core` Parity)

Every tool participating in the `cellphone-greenfield` loop adopts `sculta-core` conventions so agents share one mental model across MCAD, ECAD, physics, RF, security, firmware, and lab automation.

### 1.1 MCP Surface

- **Stateful synthesis and verifier tools** (`sculta`, `sculta-eda`, `ee-verify-mcp`, `rf-mcp`, `thermal-mec-mcp`, `sec-arch-mcp`, `fw-hil-mcp`, `dfm-compliance-mcp`, `phone-orch`) expose the **4-verb MCP surface** (`< 1,000` schema tokens per tool):
  1. `eval` — Evaluate/verify input spec or artifacts against in-memory copy-on-write state; when `strict: true` (default), any syntax/kernel failure **or** Layer 1 diagnostic (`severity: "error"`) atomically rolls state back.
  2. `inspect` — Read-only query over invariants, component facts, contact/power/trust graphs, or lazy reference docs via `topic`.
  3. `tx` — State snapshot control (`checkpoint`, `rollback`, `undo`, `reset`).
  4. `export` — Emit typed JSON contracts, interchange files (`.kicad_pcb`, `.step`, `.dts`, Gerber/IPC-2581), inline PNG proofs, and `.sculta-meta.json` v1.0 sidecars.
- **External lookup and grounding tools** (`electronics-part-finder` / `epf`, unifying sourcing and silicon truth per [ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md)) expose compact, deterministic, **read-only provenance-tagged queries** returning schema-valid `part-record` / `component-truth` JSON with SHA-256 source digests and fetch timestamps. They never mutate design state.
- **Physical bench automation** (`lab-mcp`) wraps hardware I/O explicitly behind dry-run / current-limit safety guards, never claiming CoW rollback over irreversible physical actions (e.g., power-on, eFuse blowing, flash erase).

### 1.2 Process Exit Codes & Envelopes

| Exit Code | Meaning | Session / MCP Effect |
| :---: | :--- | :--- |
| `0` | Success (zero errors; warnings allowed) | State committed |
| `1` | Syntax, schema, type, evaluation, or solver kernel failure | Auto-rolled back if `strict: true` |
| `2` | CLI usage, missing file, or filesystem/network I/O error | No state transition |
| `3` | Layer 1 deterministic lint failure (execution succeeded; invariant violated) | Auto-rolled back if `strict: true` |

**Silent-When-Clean Rule:** When `errors` and `warnings` are both empty, `eval` emits compact JSON omitting `tool`, `errors`, and `warnings` (`{ "ok": true, "strict_failed": false, "summary": { "errors": 0, "warnings": 0 } }`) plus optional `metrics`/`facts`.

### 1.3 Four-Layer Quality Separation

| Layer | Role | Severity & Exit | Admission Rule |
| :--- | :--- | :--- | :--- |
| **Layer 1 · Hard Structural Invariants** | Mathematically decidable / safety / physical failures (ERC shorts, DRC clearance, back-powering kill-switch path, exposed baseband DMA, Z-stackup overflow, invalid pinout provenance) | `error`, exit `3`, CoW rollback | Must supply a failing counterexample and valid passing neighbor |
| **Layer 2 · Declared Policy & Soft Hygiene** | Explicit budget/policy thresholds (BOM target, openness warning, single-source part) or non-blocking hygiene heuristics (margin warnings, alignment jitter) | `error` only when policy-declared; otherwise `warning` | Never roll back on undeclared style preferences |
| **Layer 3 · Encoded Defaults & Stdlib** | Reference subcircuits, curated stackups, decoupling templates, verified library symbols, solver objective weights | Baked into defaults / `inspect(topic=...)` | Primary lever for lifting first-pass design quality |
| **Layer 4 · Holistic Audit & External Oracles** | Non-author EE/RF/security blind review, headless `kicad-cli`, external EM/SPICE benchmarks, physical HIL bench measurements | Out-of-loop gate signal | Route rubric shortfalls to Layer 3 defaults rather than dogmatic Layer 1 errors |

---

## 2. Canonical Units, Coordinate Frame & Deterministic IDs

All cross-tool geometry, clearances, keepouts, thermal meshes, and EM solver inputs share **one unambiguous frame** matching upstream 3D `sculta`:

- **Length unit:** millimeters (`mm`). Every 3D numeric field carries `_mm` or sits inside an object declaring `"units": "mm"`.
- **Frequency / RF / Electrical units:** explicit field suffixes (`_v`, `_a`, `_ma`, `_mv`, `_w`, `_mw`, `_ohm`, `_mhz`, `_ghz`, `_db`, `_dbm`, `_degc`, `_ps`, `_ns`, `_g`, `_usd`, `_w_per_kg`).
- **Coordinate frame (`right_handed_z_up_pcb_top_center`):**
  - **Origin `(0, 0, 0)`:** Geometric center of the **main PCB top copper plane**.
  - **`+X`:** Right edge when viewing the front display upright.
  - **`+Y`:** Top edge (earpiece / front & rear camera bar).
  - **`+Z`:** Toward the front OLED display and cover glass (`z = 0` is PCB top copper surface; component height on top is `+Z`).
  - **`-Z`:** Toward the rear cover and battery cavity (PCB bottom copper is at `z = -pcb_thickness_mm`).
- **Deterministic Hierarchical IDs:**
  - Format: `<subsystem>.<block>.<element>` (lowercase ASCII `[a-z0-9_]`, refdes segment matching `[A-Z]+[0-9]+` where physical, e.g., `power.buck_vdd_soc.C14`, `security.kill_sw_cam.U3`).
  - Derived KiCad UUIDs are deterministic UUIDv5 / `Sculta-EDA` `hash(hierarchical_id)` values so incremental re-generation never churns unchanged layout objects.
- **Content-Addressed Provenance Locks:**
  - Every cross-tool artifact carries `source_sha256` (lowercase 64-hex SHA-256).
  - Releases and tape-out bundles freeze versions via `.sculta-lock.json` (`sculta_meta::VersionLockFile`), rejecting silent edits to finalized inputs.

---

## 3. Cross-Tool Artifact & Sidecar Topology

Upstream `sculta-core/crates/sculta-meta/src/lib.rs` parses `.sculta-meta.json` into a strict Rust struct enforcing `schema_version == "1.0"` and `Keepout3D { refdes: String, bbox_mm: [f64; 6], layer: String }`.

**Compatibility Rule:** Never add incompatible fields to or bump `.sculta-meta.json` v1.0. Tools emit standard `.sculta-meta.json` v1.0 alongside rendered/exported artifacts (for `sculta` / `Sculta-Doc` / `Sculta-2D` anchor/keepout interoperability) and pass rich smartphone-domain payloads in **sibling typed JSON artifacts** validated by the 6 Draft 2020-12 schemas below, linked by SHA-256:

| Artifact Schema | Producer → Consumers | Primary Contents |
| :--- | :--- | :--- |
| [schemas/part-record.schema.json](schemas/part-record.schema.json) | `electronics-part-finder` (`epf`) → `sculta-eda`, `phone-orch` | MPN, manufacturer, package, lifecycle, RoHS/REACH, parametric specs with units, multi-distributor offers (SKU/stock/MOQ/lead-time/price breaks), datasheet/STEP/KiCad URLs, pin-compatible alternates, provenance |
| [schemas/component-truth.schema.json](schemas/component-truth.schema.json) | `electronics-part-finder` (`epf`) → `sculta-eda`, `ee-verify-mcp`, `sec-arch-mcp`, `fw-hil-mcp` | Verified pin/ball map (incl. `diff_pair_group` / `diff_polarity`) with PDF page/table provenance, power rails & sequencing edges, decoupling rules, silicon errata, openness tier (`O0–O4`) + blob inventory, mainline Linux/U-Boot/Zephyr driver matrix, 3D courtyard & height |
| [schemas/phone-budget.schema.json](schemas/phone-budget.schema.json) | `phone-orch` → all synthesis & verification tools | Envelope (`x/y/z_max_mm`), Z-stackup slices + tolerances, mass & BOM targets, battery capacity & power runtime profiles, thermal limits, RF band specs & SAR ceilings, openness/security policy, HDI fab capability profile |
| [schemas/mechanical-contract.schema.json](schemas/mechanical-contract.schema.json) | `sculta` ↔ `sculta-eda` → `rf-mcp`, `thermal-mec-mcp`, `dfm-compliance-mcp` | Board outline polygon & cutouts, mounting holes, external port/button/camera/acoustic datums, `keepouts_3d` (exact `sculta_meta::Keepout3D` shape), antenna keepouts, EMI shield cans, FPC bend routes, assembly sequence, `.sculta-meta.json` SHA-256 links |
| [schemas/electrical-intent.schema.json](schemas/electrical-intent.schema.json) | `sculta-eda` (Stages 1–3) → `ee-verify-mcp`, `sec-arch-mcp`, `rf-mcp`, `fw-hil-mcp`, `dfm-compliance-mcp` | Hierarchical instances with deterministic UUIDs & `truth_sha256`, power rails & sequencing DAG, battery protection, high-speed buses & diff pairs, clock harmonics, RF chains, trust domains/DMA flags, kill switches & signal isolation, RoT boot chain, pinmux assignments |
| [schemas/verifier-report.schema.json](schemas/verifier-report.schema.json) | All verifiers → `phone-orch`, agent loop | Strictly compatible with `sculta-lint::LintReport` (25 canonical `DiagnosticCode` values) plus optional domain `subcode`, extended hardware `location` (`layer`, `net`, `refdes`, `bbox_mm`), and machine-applicable `suggested_fix` |

### 3.1 `electronics-part-finder` (`epf`) Bridge & Openness Mapping

Per [ADR 0004](docs/adr/0004-epf-unification-and-contract-bridge.md), `epf` unifies sourcing and silicon truth in one MPN-centric repository (retiring separate `datasheet-mcp`). It stores canonical base SI units internally (`m`, `A`, `s`, `F`) and exposes read-only `{ok, data, warnings, meta}` / exit `0/2/3/4/5` discovery envelopes, converting losslessly at `epf export --schema part-record|component-truth` (suffixed units `_mm`, `_ma`, `_ms`, `_uf`) and emitting `sculta-core`-compatible `verifier-report.json` (`0/1/2/3`) at `phone-orch` and `verify-symbol` gates. Ground-truth openness states map deterministically on export: `open_no_blob` → `O0` (open RTL) or `O1` (closed RTL, public TRM + mainline open driver); `open_driver_redistributable_blob` → `O2`; `open_driver_vendor_blob` / `out_of_tree_vendor_sdk` / `nda_locked` → `O3` (blocked); `unobtainable` → `O4` (blocked); `unknown` → Layer 1 `UNKNOWN_OPENNESS` gate failure until audited.

---

## 4. Canonical Diagnostic Code & Domain Subcode Registry

Every diagnostic emitted by any tool MUST set `code` to one of the **25 canonical `sculta-lint::DiagnosticCode` strings** verbatim so upstream `sculta-core` parsers deserialize every report without loss:

`OVERFLOW`, `COLLISION`, `CONTRAST`, `CLEARANCE`, `NEAR_GAP`, `UNCONNECTED`, `ERC_ERROR`, `DRC_ERROR`, `CLIPPING`, `TIMING`, `OCCLUSION`, `PHASE`, `LOUDNESS`, `SEAM_DISCONTINUITY`, `TYPOGRAPHY`, `ALIGNMENT`, `ASSET_INTEGRITY`, `OVERCONSTRAINED`, `CROSSING`, `LEGIBILITY`, `REPRODUCIBILITY`, `SCALE_INTEGRITY`, `EVIDENCE_COMPLETENESS`, `PERCEPTUAL_ENCODING`, `DATA_INK_HYGIENE`.

Phone-specific semantics travel in the optional `subcode` field (52 defined subcodes across 7 domains). Adding new top-level `DiagnosticCode` variants upstream is intentionally deferred until verified across consumers; subcodes provide full specificity with zero breakage today.

### 4.1 Catalog, Silicon Truth & Provenance (7)

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `PINOUT_UNVERIFIED` | `ASSET_INTEGRITY` | L1 | Symbol pin lacks verified datasheet/BSDL/pinmux provenance (`source_sha256` + page/table) |
| `ERRATA_UNMITIGATED` | `EVIDENCE_COMPLETENESS` | L1 | Active silicon erratum affecting a used peripheral has no declared hardware/software mitigation |
| `SILICON_NDA_LOCKED` | `ASSET_INTEGRITY` | L1 | Component requires NDA-locked docs/SDK violating the openness policy |
| `DRIVER_MISSING_MAINLINE` | `EVIDENCE_COMPLETENESS` | L1 / L2 | Critical subsystem lacks mainline Linux, U-Boot, or Zephyr driver support |
| `PART_EOL_NRND` | `ASSET_INTEGRITY` | L2 | Lifecycle status is `NRND`, `LTB`, `EOL`, or `Obsolete` |
| `SINGLE_SOURCE_CRITICAL` | `REPRODUCIBILITY` | L2 | Critical part has zero stocked alternates or <2 distributors |
| `LOCKFILE_DRIFT` | `REPRODUCIBILITY` | L1 | Release/fab bundle or `.sculta-lock.json` digest disagrees with finalized input artifact SHA-256 |

### 4.2 Power, Sequencing & Battery (10)

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `RAIL_OVERCURRENT` | `ERC_ERROR` | L1 | Summed steady or burst sink current exceeds regulator rated limit |
| `RAIL_SEQ_CYCLE` | `OVERCONSTRAINED` | L1 | Power-rail enable / `PGOOD` dependency graph contains a cycle |
| `RAIL_SEQ_ORDER_VIOLATION` | `TIMING` | L1 | Rail ramp-up/down order or delay violates IC sequencing datasheet spec |
| `RAIL_VOLTAGE_MISMATCH` | `ERC_ERROR` | L1 | Source nominal/max voltage falls outside sink operating/abs-max window |
| `BATT_SAFETY_MISSING` | `ERC_ERROR` | L1 | Li-Ion pack lacks OVP, UVP, OCP, NTC/JEITA cutoff, or secondary protector |
| `PD_SINK_UNPROTECTED` | `ERC_ERROR` | L1 | USB-C/PD input lacks surge/OVP/reverse-current or CC ESD protection |
| `IR_DROP_EXCEEDED` | `DRC_ERROR` | L1 | DC IR drop across copper/vias exceeds rail tolerance under burst load |
| `PDN_IMPEDANCE_EXCEEDED` | `DRC_ERROR` | L1 | Simulated PDN $Z(f)$ exceeds target impedance mask over band |
| `SPICE_INSTABILITY` | `PHASE` | L1 | Regulator/analog transient loop phase margin below limit (e.g., `< 45°`) |
| `SPICE_RIPPLE_EXCEEDED` | `CLIPPING` | L1 / L2 | Steady-state peak-to-peak rail ripple exceeds sink tolerance |

### 4.3 PCB Signal Integrity & HDI Physics (9)

*(Includes all 8 `Sculta-EDA` Stage 4 physics-proxy subcodes from `sculta-variants/docs/12-sculta-eda-architecture-notes.md`.)*

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `RETURN_PATH_SPLIT` | `DRC_ERROR` | L1 | High-speed trace crosses a reference-plane void/split or changes layer without stitching via |
| `HOT_LOOP_AREA` | `DRC_ERROR` | L1 | Switching regulator AC hot-loop enclosed 2D area exceeds limit |
| `DECOUPLING_IMPEDANCE` | `DRC_ERROR` | L1 | Decoupling cap trace length / via inductance exceeds budget |
| `DIFF_PAIR_SKEW` | `DRC_ERROR` | L1 | Intra-pair or lane-to-lane electrical delay skew exceeds bus budget |
| `DIFF_PAIR_UNCOUPLED_LEN` | `DRC_ERROR` | L1 | Differential pair runs uncoupled beyond allowable segment length |
| `CROSSTALK_RUN` | `CLEARANCE` | L1 | Parallel aggressor/victim run length at tight spacing exceeds limit |
| `KELVIN_TOPOLOGY` | `DRC_ERROR` | L1 | Feedback/current sense trace taps high-current trunk rather than target pad |
| `VIA_AMPACITY` | `DRC_ERROR` | L1 | Parallel via count/drill below current-carrying thermal limit |
| `HDI_FAB_CAPABILITY` | `DRC_ERROR` | L1 | Trace/space, microvia aspect ratio, annular ring, or VIPPO exceeds selected fab rulepack |

### 4.4 RF, Antenna & SAR (6)

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `RF_S11_OUT_OF_BAND` | `SCALE_INTEGRITY` | L1 | In-band return loss worse than target (e.g., `S11 > -6 dB` LTE/5G, `> -10 dB` Wi-Fi) |
| `RF_EFFICIENCY_LOW` | `SCALE_INTEGRITY` | L1 | Total radiated efficiency below band minimum |
| `RF_ISOLATION_LOW` | `CLEARANCE` | L1 | Antenna-to-antenna coupling `S21` exceeds isolation limit |
| `RF_HARMONIC_DESENSE` | `COLLISION` | L1 | DDR/MIPI/USB3/buck harmonic overlaps a receiver band (e.g., GNSS L1 `1575.42 MHz`) |
| `RF_SAR_LIMIT_EXCEEDED` | `CLIPPING` | L1 | Simulated head/body phantom SAR exceeds FCC/CE ceiling |
| `ANTENNA_KEEPOUT_VIOLATION` | `CLEARANCE` | L1 | Copper, fastener, shield, or conductive frame enters declared RF keepout |

### 4.5 Mechanical, Assembly & Thermal (7)

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `Z_STACKUP_OVERFLOW` | `OVERFLOW` | L1 | Nominal Z-stackup + worst-case tolerance exceeds `envelope.z_max_mm` |
| `FPC_BEND_RADIUS_VIOLATION` | `CLEARANCE` | L1 | Flex-cable route bends tighter than manufacturer minimum radius |
| `ASSEMBLY_UNREACHABLE` | `OCCLUSION` | L1 | Fastener, connector, or battery cannot be inserted/serviced in declared assembly order |
| `THERMAL_SKIN_LIMIT` | `OVERFLOW` | L1 | External enclosure touch temperature exceeds comfort/safety limit under sustained load |
| `THERMAL_JUNCTION_LIMIT` | `OVERFLOW` | L1 | SoC/PMIC/PA junction temperature exceeds rated maximum |
| `THERMAL_BATT_CHARGE_LIMIT` | `OVERFLOW` | L1 | Battery cell exceeds JEITA fast-charge temperature threshold during charging |
| `ACOUSTIC_FEEDBACK_LEAK` | `CLEARANCE` | L2 | Speaker cavity and microphone acoustic path lack required isolation/gasket seal |

### 4.6 Hardware Security & Openness (8)

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `BASEBAND_DMA_EXPOSED` | `ERC_ERROR` | L1 | Cellular baseband connects to AP memory via direct DMA without IOMMU/USB isolation |
| `KILLSWITCH_BACKPOWER_PATH` | `ERC_ERROR` | L1 | Disabled peripheral stays back-powered through un-isolated GPIO/I2C/UART ESD clamp diodes |
| `KILLSWITCH_BUS_HANG` | `ERC_ERROR` | L1 | Powered-off slave clamps a shared I2C/SPI bus low and hangs active peripherals |
| `ROT_BOOTCHAIN_BROKEN` | `UNCONNECTED` | L1 | Missing verified-boot attestation, OTP/eFuse lock, or anti-rollback path from RoT to AP |
| `DEBUG_PORT_UNFUSED` | `ASSET_INTEGRITY` | L1 | JTAG/SWD/UART lacks production fuse/disable or physical lock path |
| `SENSITIVE_TRACE_EXPOSED` | `CLEARANCE` | L1 | Boot flash / RoT / key bus routes on outer layers or unshielded test pads |
| `USB_BADUSB_UNPROTECTED` | `ERC_ERROR` | L1 | External USB-C lacks VBUS OVP/OCP, CC protection, or untrusted-host data-gate controls |
| `BLOB_POLICY_VIOLATION` | `ASSET_INTEGRITY` | L1 | Component openness tier (`O0–O4`) violates declared trust-domain ceiling |

### 4.7 Firmware & Pinmux (5)

| `subcode` | Canonical `code` | Default Layer | Condition |
| :--- | :--- | :---: | :--- |
| `PINMUX_CONFLICT` | `COLLISION` | L1 | Two peripherals assigned to mutually exclusive SoC mux pads |
| `IO_BANK_VOLTAGE_CONFLICT` | `ERC_ERROR` | L1 | Peripheral I/O voltage disagrees with assigned SoC pad bank rail |
| `BUS_ADDR_COLLISION` | `COLLISION` | L1 | Duplicate I2C 7-bit address (or SPI CS conflict) on the same bus segment |
| `DTS_NETLIST_DRIFT` | `REPRODUCIBILITY` | L1 | Generated `.dts`/`.dtsi` or EC config hash disagrees with `electrical-intent` source hash |
| `PRE_SILICON_BOOT_FAIL` | `TIMING` | L1 | `Renode`/`QEMU` boot/RoT handshake smoke test fails or times out |

---

## 5. Tool-by-Tool Contract Matrix

| Tool | Inputs | Outputs | External Oracle | Strictness Boundary |
| :--- | :--- | :--- | :--- | :--- |
| `electronics-part-finder` (`epf`) | MPN / parametric query, PDF/BSDL/IBIS/pinmux CSV | `part-record.json`, `component-truth.json` | Live distributor API snapshots (cached, hash-locked) + citation page / BSDL / upstream repo SHA cross-checks | Read-only lookup; flags stale/EOL (`L2`), blocks unverified pinouts and policy-violating blobs (`L1`) |
| `sculta` | Sculta-Pipe 3D script + `mechanical-contract.json` | `.step`, `.glb`, `.3mf`, `.svg`, `.png`, `.sculta-meta.json` v1.0 | Watertight manifold & `clearance()` kernel | `WT!=ok` / `NM>0` / approximate boolean (`L1` rollback) |
| `sculta-eda` | EDA DSL, `component-truth.json`, `mechanical-contract.json`, `layout.lock.json` | `electrical-intent.json`, `.kicad_sch`/`.kicad_pcb`, Specctra `.dsn`/`.ses`, Gerber, `.sculta-meta.json` v1.0 | `kicad-cli` headless ERC/DRC (`L1`) + blind EE rubric (`L4`) | ERC/DRC/physics-proxy violations (`L1` rollback) |
| `ee-verify-mcp` | `electrical-intent.json`, `component-truth.json`, `phone-budget.json`, `.kicad_pcb` | `verifier-report.json` + SPICE/PDN metrics | `ngspice` / `Xyce` + analytic power-tree solver | Overcurrent, cycles, sequencing, battery safety, IR/PDN (`L1`) |
| `sec-arch-mcp` | `electrical-intent.json`, `component-truth.json`, `phone-budget.json`, `.kicad_pcb` | `verifier-report.json` + trust/DMA/kill-switch proof graph | Independent formal reachability checker & manual red-team review (`L4`) | Baseband DMA, back-powering, bus hang, RoT/debug/blob policy (`L1`) |
| `fw-hil-mcp` | `electrical-intent.json`, `component-truth.json`, SoC pinmux XML | `.dts`/`.dtsi`, Zephyr EC config, `verifier-report.json` | `dtc` compile + `Renode`/`QEMU` boot test | Pinmux/bank/addr collisions, DTS drift, boot fail (`L1`) |
| `rf-mcp` | `sculta` `.glb`/`.step`, `mechanical-contract.json`, `electrical-intent.json`, `.s2p` vendor models | `verifier-report.json` + $S_{11}$/$S_{21}$/efficiency/SAR/match recommendations | `openEMS`/`Palace` + `scikit-rf` + physical VNA/chamber (`L4`) | Band $S_{11}$, efficiency, isolation, harmonic desense, SAR (`L1`) |
| `thermal-mec-mcp` | `sculta` `.step`/`.glb`, `mechanical-contract.json`, `phone-budget.json`, power map | `verifier-report.json` + skin/junction/batt maps & RSS stackup | `Elmer`/`CalculiX` + physical thermocouple soak test (`L4`) | Z-overflow, FPC bend, assembly reach, thermal limits (`L1`) |
| `dfm-compliance-mcp` | `.kicad_pcb`, `electrical-intent.json`, `phone-budget.json`, fab rulepack | Fabrication zip (IPC-2581/ODB++/Gerber/BOM/CPL) + `verifier-report.json` | Fab vendor DRC upload + accredited lab compliance (`L4`) | HDI capability, missing ESD/battery/regulatory checks (`L1`) |
| `phone-orch` | `phone-budget.json`, all artifacts & `verifier-report.json` files | System delta summary, aggregated gate status, lockfile manifest | Deterministic schema + hash + budget validator | Any L1 failure or unmet declared budget fails gate |
| `lab-mcp` | Flashed EVT1 hardware, `electrical-intent.json`, expected rails/waveforms | Measured rail/timing/logic/VNA logs + `verifier-report.json` | Physical bench instruments (PSU, scope, `sigrok`, `LibreVNA`) | Current-limit trips stop bring-up immediately; no CoW rollback |
