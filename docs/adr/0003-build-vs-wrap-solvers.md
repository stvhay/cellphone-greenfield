# ADR 0003: Build Custom Rust Verifiers vs. Wrap Open-Source Physics Kernels

- **Status:** Accepted
- **Date:** `2026-12-20`

## Context

`Sculta-EDA` explicitly excludes full SPICE analog transient simulation, 3D full-wave RF EM/SAR modeling, and thermal FEM. Re-implementing PDE/FEM/SPICE/EM solvers or JTAG hardware debuggers from scratch in Rust would stall the project for massive engineering cost with lower numerical fidelity than mature open-source engines. Conversely, dumping raw `ngspice`, `openEMS`, `Elmer`, or `sigrok` output straight into an LLM context window floods tokens and lacks domain invariants.

## Decision

Split every companion tool cleanly at the **semantic wrapper seam**:

- **Build Custom (thin pure-Rust `sculta-core` MCP servers):**
  - Data normalization, provenance validation, and closed-world JSON schema enforcement (`electronics-part-finder` / `epf`, `phone-orch`; see [ADR 0004](0004-epf-unification-and-contract-bridge.md)).
  - Discrete graph, constraint, and policy solvers where custom smartphone semantics are compact and exact: power-tree/sequencing DAG, Li-Ion safety checks, HDI fab rulepacks, trust-domain/DMA reachability, kill-switch back-powering/bus-hang proofs, sensitive-trace exposure, SoC pinmux/I/O-bank SAT, netlist-to-`.dts`/Zephyr-EC codegen, Z-stackup RSS tolerances, and harmonic desense matrices.
  - Compact invariant extraction translating raw physics solver outputs into structured `verifier-report.json` metrics (`v_ripple_mv`, `phase_margin_deg`, `s11_db`, `sar_w_per_kg`, `skin_max_degc`) instead of waveform or mesh dumps.
- **Wrap Proven Open-Source Kernels (stateless subprocesses behind strict adapters):**
  - ECAD oracle: `kicad-cli` (and Specctra/Freerouting in `Sculta-EDA` `3A.1`).
  - Analog/SI/PI: `ngspice` / `Xyce`, 2D BEM/field solver for stackup impedance.
  - RF/EM: `openEMS` / `Palace` (3D full-wave EM & SAR), `scikit-rf` (`.s2p` matching networks).
  - Thermal: `Elmer` / `CalculiX` (3D passive heat conduction + convection).
  - Firmware emulation: `dtc`, `Renode` / `QEMU`.
  - HIL bench: `probe-rs` / OpenOCD, `sigrok`, `LibreVNA` / `NanoVNA`.

## Alternatives Considered

- **All-in-one pure-Rust physics engine:** Rejected; disproportionate effort and high numerical validation risk compared to battle-tested open-source solvers.
- **Let agents invoke raw `ngspice`/`openEMS`/`Elmer` CLI scripts ad-hoc:** Rejected; produces inconsistent units, unvalidated assumptions, massive context dumps, and no atomic CoW rollback or standardized `LintReport` gating.

## Consequences

- Each verifier stays small, fast, auditable, and strictly bounded to `sculta-core` contracts.
- External physics engines remain swappable behind each MCP adapter (e.g., `openEMS` → `Palace` without changing `phone-orch` or `CONTRACT.md`).
- CI and local developer setup must track pinned versions of wrapped external binaries (heavy Linux-only EM/FEM/Renode/Xyce/Freerouting kernels run on a remote `x86_64` Linux Docker host configured via `CG_SOLVER_HOST` using ephemeral SSH `docker run --rm` per [ADR 0005](0005-remote-solver-execution.md)).
