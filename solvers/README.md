# Remote `x86_64` Solver Image (`cellphone-solvers:v0.1.0`)

Digest-pinned headless batch physics, routing, and emulation image built and executed on a remote `x86_64` Linux Docker host configured via `CG_SOLVER_HOST` (ephemeral `ssh "$CG_SOLVER_HOST" docker run --rm`) per [ADR 0005](../docs/adr/0005-remote-solver-execution.md).

- **Ephemeral CLI execution only:** no web UI, no reverse proxy, no background daemon or auto-restart (`auto_update: false`).
- **Locked image digest & versions:** see [IMAGE_LOCK.json](IMAGE_LOCK.json).
- **v0.1.0 included solvers (10):** `openEMS` (+ `CSXCAD` Python bindings), `scikit-rf`, `ElmerSolver` (+ `ElmerGrid`), `CalculiX` (`ccx`), `ngspice`, `gmsh`, `Renode`, `freerouting-cli`, `dtc`, `qemu-system-aarch64`.
- **Deferred to v0.2.0 (optional layers):** `Palace` (PETSc/MFEM/libCEED build) and `Xyce` (Trilinos build); v1 EM/thermal/SPICE flows are fully covered by `openEMS`, `ElmerSolver`, `ccx`, and `ngspice`.

## Commands

```sh
export CG_SOLVER_HOST=<your-x86_64-docker-host>

# Read-only readiness probe (checks remote host reachability & installed solver image)
make audit-remote

# Full 10-solver functional smoke test over ephemeral SSH docker run --rm
make smoke-remote

# Ad-hoc remote run with optional local workdir staging
scripts/run_remote_solver.sh --workdir ./path/to/case -- ElmerSolver case.sif
```
