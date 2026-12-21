# Remote `x86_64` Solver Image (`cellphone-solvers:v0.1.0`)

Digest-pinned headless batch physics, routing, and emulation image built and executed on LAN host `knuth` (`x86_64`, Debian 13, 24C/32T, 188 GiB RAM, Docker `29.10.1`) via ephemeral `ssh knuth docker run --rm` per [ADR 0005](../docs/adr/0005-knuth-remote-solver-execution.md).

- **No web UI, no Caddy reverse proxy, no Watchtower auto-restart** (`com.centurylinklabs.watchtower.enable="false"`).
- **Locked image digest & versions:** see [IMAGE_LOCK.json](IMAGE_LOCK.json).
- **v0.1.0 included solvers (10):** `openEMS` (+ `CSXCAD` Python bindings), `scikit-rf`, `ElmerSolver` (+ `ElmerGrid`), `CalculiX` (`ccx`), `ngspice`, `gmsh`, `Renode`, `freerouting-cli`, `dtc`, `qemu-system-aarch64`.
- **Deferred to v0.2.0 (optional layers):** `Palace` (PETSc/MFEM/libCEED build) and `Xyce` (Trilinos build); v1 EM/thermal/SPICE flows are fully covered by `openEMS`, `ElmerSolver`, `ccx`, and `ngspice`.

## Commands

```sh
# Read-only readiness probe (checks knuth reachability & installed solver image)
make audit-knuth

# Full 10-solver functional smoke test over ephemeral SSH docker run --rm
make smoke-knuth

# Ad-hoc remote run with optional local workdir staging
scripts/run_knuth_solver.sh --workdir ./path/to/case -- ElmerSolver case.sif
```
