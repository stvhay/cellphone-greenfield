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

## Firmware / OS / Userspace Builder Image (`cellphone-sw-builder:v0.1.0`)

Companion headless `x86_64` builder image (`solvers/Dockerfile.sw-builder`) for Zephyr `v4.2.0` (`STM32U575`), U-Boot/kernel cross-compilation, `dm-verity`/LUKS2 image tooling, `qemu-system-aarch64`, ALSA UCM, and headless GTK4/libadwaita testing under `xvfb-run` (`M1`).

- **Ephemeral CLI execution only:** runs as caller UID/GID with `HOME=/tmp`, no daemon, no web UI, no exposed ports (`auto_update: false`).
- **Locked local image ID & tool versions:** see [SW_BUILDER_IMAGE_LOCK.json](SW_BUILDER_IMAGE_LOCK.json). `image_id_sha256` records the **local Docker image ID** (`docker image inspect --format '{{.Id}}'`, a hash of the image config on the Docker host) — **not** a registry manifest digest (which identifies a manifest pushed to a remote registry).
- **Immutable enforcement:** `scripts/run_remote_sw_builder.sh` loads and validates `SW_BUILDER_IMAGE_LOCK.json` before SSH, verifies the remote image ID matches `image_id_sha256` across all three execution paths (`--smoke`, unstaged, and staged `--workdir`), fails closed on missing/malformed lockfiles or missing/mismatched images, and always passes the verified immutable `sha256:...` ID to `docker run` (never a mutable tag).
- **Developer override:** `--allow-unlocked-image` allows custom `--image` / `CG_SW_BUILDER_IMAGE` or a mismatched local image ID; it emits a `WARNING: unlocked image override ...` line on stderr, marks `locked=false`, and still passes the resolved immutable `sha256:...` ID to `docker run`.
- **Safe artifact pull-back:** `--workdir` staging excludes the normalized `--pull-subpath` (both `./<subpath>` and `<subpath>`) so stale local outputs cannot bounce back as fresh results. Remote pull-back rejects any symlink along the path, verifies strict realpath containment inside the staging dir, passes `--no-dereference` (when supported) and `--` before tar operands, and validates the archive before extracting locally (rejecting symlinks, hardlinks, device nodes, FIFOs, absolute paths, and `..` traversal).
- **Minimal Zephyr SDK & modules:** `zephyr-sdk-0.17.0` (`arm-zephyr-eabi` only, SHA-256 verified) plus `cmsis`, `cmsis_6`, and `hal_stm32`.
- **Host override:** `CG_SW_BUILDER_HOST` (falls back to `CG_SOLVER_HOST`).

```sh
export CG_SW_BUILDER_HOST=<your-x86_64-docker-host>

# Print the locked local Docker image ID (no SSH)
scripts/run_remote_sw_builder.sh --print-locked-id

# Functional smoke test (includes live Zephyr nucleo_u575zi_q hello_world build)
scripts/run_remote_sw_builder.sh --smoke

# Ad-hoc remote build with staged workdir and artifact pull-back
scripts/run_remote_sw_builder.sh --workdir ./firmware/ec --pull-dir ./build-out -- west build -b nucleo_u575zi_q -d out

# Explicit developer override for testing a local rebuilt image (not for release proofs)
scripts/run_remote_sw_builder.sh --allow-unlocked-image --image cellphone-sw-builder:dev --smoke
```
