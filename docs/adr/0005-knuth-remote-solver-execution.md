# ADR 0005: Remote `x86_64` Solver Execution on `knuth` (Ephemeral SSH Docker)

- **Status:** Accepted
- **Date:** `2026-12-20`
- **Deciders:** Project owner (explicit approval)
- **References:** [ADR 0003](0003-build-vs-wrap-solvers.md), `knuth:/srv/docker/docs/DESIGN.md`, `knuth:/srv/docker/CLAUDE.md`

## Context

`scripts/audit_tooling.py` and the initial readiness report (`2026-12-20`) identified an Apple Silicon macOS packaging gap: `openEMS`, `Palace`, `ElmerSolver`, `CalculiX` (`ccx`), `Xyce`, `Renode`, and `Freerouting` (JVM `.jar`) are not bottled in Homebrew on `arm64`. Running them locally would require fragile custom macOS source builds or emulating `amd64` inside local `colima`/`lima` VMs with constrained memory and thermals.

Live read-only inspection confirmed the LAN host `knuth` provides:
- **OS / Arch:** Debian 13 (`Linux 6.12.118+deb13-amd64`), **`x86_64`**
- **CPU / RAM / GPU:** Intel Core **i9-14900** (24 cores / 32 threads), **188 GiB RAM** (~144 GiB available), **NVIDIA GeForce RTX 4070 Ti** (12 GiB)
- **Storage / Runtime:** **706 GB free** on `/`, **Docker `29.10.1`**
- **Existing `/srv/docker` convention:** Hosts long-running web services behind `caddy-external-proxy` and a sole host-wide **Watchtower** auto-updater.

## Decision

1. **Split solver execution cleanly by weight and packaging:**
   - **Local macOS `arm64` (sub-second inner loop):** `sculta`, `sculta-mcp`, `solidcraft-cli`, `electronics-part-finder` (`epf`), `kicad-cli`, `ngspice`, `dtc`, `qemu-system-aarch64`, and pure-Rust graph/policy verifiers (`sec-arch-mcp`, `ee-verify-mcp` DAG, `fw-hil-mcp` pinmux/DTS, `phone-orch`).
   - **Remote `knuth` (`x86_64` Docker image):** heavy and Linux-oriented batch physics/emulation kernels (`openEMS`, `Palace`, `ElmerSolver`, `CalculiX`/`ccx`, `Xyce`, `Renode`, `Freerouting`) packaged inside a **digest-pinned `amd64` solver image**.
2. **Invocation model for v1:** Ephemeral batch execution via **`ssh knuth docker run --rm --cpus=16 --memory=64g ...`** (or `DOCKER_HOST=ssh://knuth`), orchestrated directly by local `rf-mcp`, `thermal-mec-mcp`, `fw-hil-mcp`, and `Sculta-EDA` adapters. Work directories are staged and results returned as compact `verifier-report.json` metrics plus static PNG proofs.
3. **Explicit v1 non-goals:**
   - **No custom web UI:** Agents and reviewers consume structured `verifier-report.json` deltas and static PNG proofs (`.vtu` meshes open locally in ParaView if ad-hoc inspection is ever needed).
   - **No Caddy reverse proxy / `/srv/docker/networks/` daemon:** Ephemeral `docker run --rm` consumes zero idle RAM, exposes no new HTTP/auth surface, adds zero Caddyfile routes, and avoids `/srv/docker/proxy`'s host-wide Watchtower restarting a multi-minute EM/FEM solve mid-run.
4. **Opt-in probing:** `scripts/audit_tooling.py --knuth` (via `make audit-knuth`) probes `knuth` read-only over SSH (`BatchMode=yes`, `ConnectTimeout=3`). Default `make check` / `make audit` and GitHub Actions CI never SSH to `knuth`.

## Alternatives Considered

- **Local ARM64 Linux VM (`colima`/`lima`) on MacBook:** Rejected for heavy EM/FEM sweeps; loses `x86_64` native packaging parity and competes with workstation RAM/thermals.
- **Always-on HTTP service under `knuth:/srv/docker/networks/hw-solvers/` behind Caddy `(private)`:** Deferred; unnecessary complexity until multi-machine job queuing or persistent Streamable-HTTP MCP endpoints are genuinely needed.

## Consequences & Graduation Trigger

- Heavy physics solves gain 24C/32T + ~144 GiB free RAM + native `x86_64` Linux solver packaging with zero impact on existing `/srv/docker` services.
- **Revisit / graduate** to `knuth:/srv/docker/networks/hw-solvers/` behind Caddy `(private)` (`10.8.0.0/14`, explicitly labeled `com.centurylinklabs.watchtower.enable=false`) only if always-on remote Streamable-HTTP MCP servers or a shared multi-client async job queue are required.

## Implementation Status (`2026-12-20`)

- **Built & locked (`FU-004`):** `cellphone-solvers:v0.1.0` (`sha256:48c2c21ff336f7d154eaa2895c521b1adfc89bccae6e0ff4b9081f843c30697d`, `1.85 GB`, `ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09`) via [solvers/Dockerfile](../../solvers/Dockerfile), [solvers/IMAGE_LOCK.json](../../solvers/IMAGE_LOCK.json), [solvers/smoke_test.sh](../../solvers/smoke_test.sh), and [scripts/run_knuth_solver.sh](../../scripts/run_knuth_solver.sh) (`make smoke-knuth`, `10/10` headless solver checks passing: `openEMS`/`CSXCAD`, `scikit-rf`, `ElmerSolver` `release-26.2`, `CalculiX` `2.21`, `ngspice-42`, `gmsh 4.12.1`, `Renode v1.17.1`, `freerouting-cli v2.6.0`, `dtc 1.7.0`, `qemu-system-aarch64 8.2.2`).
- **Deferred optional v0.2.0 layers:** `Palace` (PETSc/MFEM/libCEED) and `Xyce` (Trilinos); v1 EM/thermal/SPICE flows are fully covered by `openEMS`, `ElmerSolver`, `ccx`, and `ngspice`.
