# Pre-Order Rev B Hardware (`ADR 0009` + `ADR 0010`) & Fab-Wait Software Campaign Plan (`M1`–`M6`)

**Status:** Committed execution plan (`2026-12-22`, Integrity Mode: `development`, Checkpoint Cadence: `autonomous`)  
**Parent Roadmap:** [ROADMAP.md](../../ROADMAP.md) · **Product Baseline:** [PRODUCT.md](../../PRODUCT.md) · **Architecture:** [ARCHITECTURE.md](../../ARCHITECTURE.md) · **Software Stack:** [SOFTWARE.md](../../SOFTWARE.md)  
**Decision Records:** [ADR 0006](../adr/0006-v1-silicon-selection-and-blob-severity-policy.md) · [ADR 0007](../adr/0007-rk3588s-v1-target-and-imx95-watchlist.md) · [ADR 0008](../adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) · [ADR 0009](../adr/0009-v1-software-stack-and-rev-b-interface-delta.md) · [ADR 0010](../adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)  
**Prior Phase 4 Plan:** [2026-12-20-phase4a-bringup-carrier-plan.md](2026-12-20-phase4a-bringup-carrier-plan.md)

---

## 1. Goal, Hard Budget Guardrail & Explicit Non-Goals

**Goal:** Sequence and execute **all `$0` pre-order Rev B hardware, pre-silicon verification, Gate 1 refresh/RFQ packaging, and fab-wait software work (`L1`–`L6`)** up to the exact point where blind human EE sign-off and Leadership Go/No-Go authorize Phase 5 board ordering.

- **Hard Budget Guardrail:** **`$0`** — **ZERO** PCB, PCBA, silicon, or bench equipment purchase orders placed; **ZERO** live distributor API calls (rely on cached repo snapshots plus RFQ/vendor inquiry templates only); **ZERO** unrequested `git push`.
- **Explicit Non-Goals (Phase 5–7 & Deferred):**
  - Physical Rev B fabrication, SMT assembly, bench power-on, or `ADR 0008 §3 #6–#8` physical lab tests (`Phase 5`).
  - Pocket EVT1 `10L 2+N+2` HDI layout (`73×152×9.8 mm`), CNC midframe RF slit tuning, IP54/IP55 closure, or SAR chamber testing (`Phase 6`/`7`).
  - `mmWave` (`24–40 GHz`) cellular phased-array modules ([ADR 0010](../adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)).
  - Live Mouser/DigiKey/LCSC API refresh (`FU-023` deferred; pre-PO live refresh required before ordering).
  - Sibling-repo changes (`FU-001` in `electronics-part-finder`, `FU-015` in `sculta-variants`) and pre-public git history rewrite (`FU-022`).

---

## 2. Locked Architecture Decisions

1. **5G `M.2 Key-B 3052` + Zero-DMA `USB 3.0` ([ADR 0010](../adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)):**
   - Replace legacy Mini-PCIe (`EG25-G`) on Rev B with a 75-pin `M.2 Key-B 3052` socket (`U4`) fed by **`RK3588S` `USB30_HOST2`** (`C42`/`D42`/`D41`/`E41`, `5 Gbps`, PHY rails `H34`/`J36`) through `SW1`-gated `U47` (`TI TMUXHS4212IRKSR` or `HD3SS3212IRKSR`, `Ioff`/Hi-Z) plus **`USB20_HOST0`** (`AW6`/`AV6`) through `SW1`-gated `U10` (`TS3USB221ARSER`), `6 A` `SW1`-gated `VCC_BB_3V7` (`3.135–4.40 V`, `2× 220 µF` bulk bypass), `U44`/`U45` `1.8 V` PCM audio, and `U46` `RI` wake.
   - Supports `Quectel RM520N-GL` (full Sub-6 5G SA+NSA, `4×4 MIMO`, `-AA` USB/PCIe SKU) and `RM255C-GL` (Rel-17 5G SA RedCap) today without NDA, and is drop-in ready for `2027–2028` 3GPP Release 19 Sub-6 M.2 Key-B modules.
2. **Runtime Container Split (`D1`):**
   - Keep `solvers/Dockerfile` (`cellphone-solvers:v0.1.0`) and `solvers/KICAD_IMAGE_LOCK.json` (`kicad/kicad:9.0`) untouched so existing smoke targets remain green.
   - Build and digest-lock dedicated companion image **`cellphone-sw-builder:v0.1.0`** (`solvers/Dockerfile.sw-builder`, `solvers/SW_BUILDER_IMAGE_LOCK.json`, `scripts/run_remote_sw_builder.sh`) containing `west` + pinned Zephyr `v4.2.0` + minimal `zephyr-sdk-0.17.0` (`arm-zephyr-eabi` only), `cryptsetup-bin` (`veritysetup`+`cryptsetup`), `u-boot-tools` (`mkimage`), `device-tree-compiler` (`dtc`), `gcc-aarch64-linux-gnu`, `bison`, `flex`, `libssl-dev`, `bc`, `e2fsprogs`, `dosfstools`, `gdisk`, `squashfs-tools`, `cpio`, `kmod`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `xvfb`, `dbus-x11`, `alsa-utils`, `pytest`, and `qemu-system-arm` (`qemu-system-aarch64`).
   - Pass remote SSH hostnames **only via runtime environment variables** (`CG_SOLVER_HOST`, `CG_KICAD_HOST`, `CG_SW_BUILDER_HOST`); never commit hostnames, private IPs, or local home paths.
3. **Frozen Rev A.2 Preservation vs. Rev B Peer Directories (`D2`):**
   - **Strictly frozen (zero edits):** `designs/phase4a-carrier/rev-a-release/**`, `designs/phase4a-carrier/kicad/**`, `designs/phase4a-carrier/gate1-review-pack/**`, Slice `4a-1` root files (`electrical-intent.json`, `mechanical-contract.json`, `phone-budget.json`, `datasheet-manifest.json`, `parts/*`, `truths/*`), `schemas/**`, `CONTRACT.md`, `examples/**`.
   - All Rev B hardware artifacts emit into dedicated peer directories: `designs/phase4a-carrier/kicad-revb/`, `designs/phase4a-carrier/rev-b-release/`, and `designs/phase4a-carrier/gate1-review-pack-revb/`.
   - All existing Rev A.2 verification targets (`make check`, `make test-tools`, `make phase4a-check`, `make phase4a-kicad-check`, `make phase4a-release-check`, `make phase4a-gate1-check`, `make prefab-sw-check`) must remain `PASS` on every milestone.

---

## 3. Follow-Up Triage (All 18 Open / In-Progress Items from `.agents/FOLLOWUPS.md`)

| ID | Summary | Disposition | Plan Target / Revisit Trigger |
| :--- | :--- | :---: | :--- |
| `FU-007` | Bare-IC `TROPIC01 QFN-32` / OpenTitan allocation | **Incorporate** | `M3` vendor inquiry drafts (`procurement-pack/TROPIC01-VENDOR-INQUIRY.md`) |
| `FU-009` | `RK3588S` 26-ball BSDL audit & pre-PO stock gate | **Incorporate** | `M1` 26-ball BSDL reconciliation + `M3` cached snapshot/pre-PO gate |
| `FU-011` | Real-copper `50 Ω` GCPW SMA launch verification | **Incorporate** | `M2` `rf-mcp` optional input + live `openEMS 0.37.0` on Rev B copper |
| `FU-014` | `phone-orch` hardening (`W2-1`/`W2-3`/`W2-5`) | **Incorporate** | `M2` Wave 2a verifier hardening (`W2-2` already closed at `245dd4f`) |
| `FU-016` | Rev B 6-item delta + `U6`/`U5`/`U1` caps + `F.SilkS` + SI/RF | **Incorporate** | `M1` silicon lock + `M2` copper spin + `M3` Gate 1 refresh |
| `FU-017` | Continuous interval containment in `build_zone_fd_mesh` | **Incorporate** | `M2` Wave 2b + off-center small-void regression fixture |
| `FU-018` | `AP_GNSS_UART_TX` & AP↔RoT SPI `In3.Cu`/`In4.Cu` shielding | **Incorporate** | `M2` Wave 2b stripline routing |
| `FU-019` | `phone-orch` hash canonicalization, qty-5 price & `12.0 kV` ESD sync | **Incorporate** | `M2` Waves 2a & 2b |
| `FU-024` | Persist 4th `allowed_by_tier` blob in `phone-orch` | **Incorporate** | `M2` Wave 2a (`brcmfmac43455-sdio.bin`) |
| `FU-027` | Remote `dtc`/`west build`/`Renode`/`QEMU`/`veritysetup` proofs | **Incorporate** | `M1` Wave 1b via `cellphone-sw-builder:v0.1.0` + `cellphone-solvers:v0.1.0` |
| `FU-028` | EC BKPSRAM/TAMP, `TROPIC01` SPI1, `I2C1` drivers, `AP_RESET_SENSE`, `P3-g`/`h`/`i`, `N11` | **Incorporate** | `M4` Wave 4a (EC firmware + U-Boot SPL `P3-h`) |
| `FU-029` | pmOS `switch_root` `/run/openphone/verified-root.env`, BusyBox `stat`, `set -eu` | **Incorporate** | `M1` QEMU proof + `M5` bootable image proof |
| `FU-001` | Reciprocal `epf` bridge in sibling repo | **Defer** | Trigger: after sibling `epf` M5 merges; outside this repo |
| `FU-013` | Slice `4a-1` Python validator/exporter polish | **Defer** | Trigger: before retiring legacy Slice `4a-1` Python gate |
| `FU-015` | Upstream `sculta-2d` determinism in sibling repo | **Defer** | Trigger: next `sculta-variants` release cycle |
| `FU-022` | Scrub pre-`4a-Sanitize` git history | **Defer** | Trigger: prior to creating any public repository mirror |
| `FU-023` | Rotate Mouser API key in `dev-pass` | **Defer** | Trigger: prior to placing Phase 5 live POs (skipped per `$0`/cached decision) |
| `FU-025` | Low-priority Gate 1 visual/copy/historical-ADR polish | **Defer** | Trigger: optional post-Rev B presentation polish pass |

---

## 4. Sequenced Milestones (`M1`–`M6`) & Objective Verification Gates

| Milestone | Scope & Deliverables | Objective Verification Gate | Cross-Provider Audit |
| :--- | :--- | :--- | :--- |
| **`M1`** | `cellphone-sw-builder:v0.1.0` + `run_remote_sw_builder.sh`; close 5 `rev-b-pinmux-delta.json` checks + `AP_RESET_SENSE` + `26`-ball BSDL (`FU-009`); verify `RM520N-GL`/`RM255C-GL` M.2 Key-B 75-pin map & wire `USB30_HOST2` + `U47` + `VCC_BB_3V7` ([ADR 0010](../adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)); live `dtc`, Zephyr `west build`, `Renode 1.17.1`, `veritysetup`, QEMU `switch_root` proofs (`FU-027`, `FU-029`). | `make check && make test-tools && make prefab-sw-check && python3 scripts/test_run_remote_sw_builder.py` + `m1-runtime-proofs.json` | Codex Critic + Claude Challenger |
| **`M2`** | `phone-orch`/`rf-mcp` hardening (`FU-014 W2-1/3/5`, `FU-019`, `FU-024`, `FU-011`); Rev B Stage A contracts + BOM (`U4` M.2 Key-B, `U47` USB3 mux, `U43`–`U46`, `D5`, `Y3`, `J13`–`J14`, `U6`/`U5`/`U1` caps); Rev B KiCad 9 `8L 1+N+1` HDI PCB/schematic (`kicad-revb/`) + `USB 3.0`/LPDDR4X/MIPI skew (`hs-timing-report.json`) + `FU-017` + `FU-018` + live `kicad-cli 9.0.9` `0/0` ERC/DRC + live **`openEMS 0.37.0`** `50 Ω` GCPW launch (`\|S11\| <= -15 dB`, `Z0 = 50 Ω ± 10%`); bound `rev-b-release/` manifests (`make phase4a-revb-check`, `make phase4a-revb-release-check`). | `make check && make test-tools && make phase4a-release-check && make phase4a-gate1-check && make phase4a-revb-check && make phase4a-revb-release-check` | Codex Critic + Claude Challenger |
| **`M3`** | Refreshed Rev B Gate 1 pack (`gate1-review-pack-revb/`): `ee-pack/` (PDFs, 3D renders, `BOM.xlsx`/`ibom.html`, `BRINGUP.md`, `openEMS` plots, `remote-solver-proofs.json`, unsigned `EE-SIGNOFF-CHECKLIST.md`), `leadership-pack/` (Tufte SVGs w/ Sub-6 5G + RedCap cost tiers, 6-page `DESIGN-BRIEF.pdf`, `MARKETING-KIT.md`, 1-page `ONE-PAGER.pdf`), `procurement-pack/` (HDI RFQ, `FU-007` `TROPIC01`/OpenTitan inquiry drafts, cached supply snapshot flagging `FU-023`). | `make check && make phase4a-gate1-check && make phase4a-revb-gate1-check && python3 scripts/check_gate1_revb_review_pack.py --self-test` | Codex Critic + Claude Challenger |
| **`M4`** | Production STM32U575 EC drivers (`FU-028`: BKPSRAM/TAMP atomic `OPAJ`, `P3-g`, `N11`, `AP_RESET_SENSE`, `I2C1` `BQ25890`/`INA232`/`FUSB302B` -> `0x07`/`0x08`, `P3-i`, `TROPIC01` SPI1 client + Renode mocks, `U45`/`Y3` audio mux) + `U-Boot` `openphone_v1_rk3588s_defconfig`/SPL `OPEM`+`0x04` fail-closed (`P3-h`) + real `mkimage` signed `.itb` FIT + `< 23.5 MiB` Alpine recovery initramfs booted in `qemu-system-aarch64`. | `make check && make prefab-sw-check && python3 scripts/test_firmware_ec.py && python3 scripts/test_uboot_recovery.py` + live `west build` & `Renode` | Codex Critic + Claude Challenger |
| **`M5`** | Out-of-tree mainline-style `openphone-ec` Linux MFD/I2C driver (`arm64` cross-compiled + host unit tests) + bootable `dm-verity` A/B `postmarketOS`/Alpine QEMU image (`FU-029`); `/usr/libexec/openphone-tropic-unseal` (real `cryptsetup` LUKS2 proof), `openphone-ota`, `openphone-keygen`; `openphone-killswitchd` (incl. `USB 3.0` + `USB 2.0` 5G M.2 teardown), 5G `ModemManager` + ALSA UCM2 (`alsaucm`), and **OpenPhone Hardware Companion** (`360×720` GTK4/libadwaita + `xvfb-run pytest` + screenshot). | `make check && python3 scripts/test_kernel_pmos.py && python3 scripts/test_security_ota.py && python3 scripts/test_userspace_companion.py` | Codex Critic + Claude Challenger |
| **`M6`** | Coupled virtual HIL CI inside `cellphone-solvers:v0.1.0` (`Renode 1.17.1` EC `.elf` ↔ `qemu-system-aarch64 8.2.2` A/B Linux) proving 6 end-to-end scenarios (cold verified boot+unseal+ACK, tampered NOR reject, tampered `root_a` rollback, un-ACKed OTA rollback, `SW1`/`SW3` IRQ teardown, `AP_RESET_SENSE` warm-reboot re-verification); repo doc sync to Rev B Gate 1 RC (`gate1-review-pack-revb/GATE1-INDEX.md`). | Full suite incl. `make sw-hil-check` + clean frozen-file diff + hygiene `0` leaks | Codex + Claude Final Success Audit |

---

## 5. Calibrated Effort Baseline (`effort-calibration`, `cellphone-greenfield` `n=81` traces)

Empirical tiers measured via `self-improve calibrate --repo cellphone-greenfield` (`2026-12-21T01:24Z`–`2026-12-22T21:47Z`):

| Tier | Samples (`n`) | Active Min (`P50–P85`) | LLM Calls (`P50–P85`) | Output Tokens (`P50–P85`) | Peak Context (`P50–P85`) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `XS` | `3` | `2.1–2.4m` | `9–9` | `9.7k–32.8k` | `64k–81k` |
| `S` | `46` | `3.8–5.6m` | `22–27` | `14.0k–52.4k` | `117k–177k` |
| `M` | `28` | `8.1–11.4m` | `36–50` | `43.4k–102.7k` | `188k–238k` |
| `L` | `2` | `61.1–66.5m` | `148–149` | `361k–366k` | `520k–523k` |
| `XL` | `2` | `333–372m` | `717–816` | `1.94M–2.31M` | `548k–566k` |

Sharded wave mapping (single worker slice sizes, excluding external container image pull/build bandwidth and upstream repo downloads): `M1` (`2×M + 1×L`), `M2` (`1×M + 1×M + 1×L + 1×M`), `M3` (`3×M`), `M4` (`2×L`), `M5` (`3×L/M`), `M6` (`1×L + 1×S`), plus `M`–tier cross-provider Critic/Challenger audit waves per milestone.

---

## 6. Residual Risks & Re-Plan Triggers

1. **Remote host / upstream mirror failure:** Stop and re-plan if the remote `x86_64` host is unreachable or Zephyr/U-Boot/Alpine mirror fetches fail without a pinned fallback.
2. **Silicon/BSDL or M.2 Key-B pin contradiction (`M1`):** Stop and re-plan if `RK3588S USB30_HOST2` + `USB20_HOST0` conflict, `RM520N-GL` vs `RM255C-GL` PCM/RI pins cannot be bridged cleanly (`0 Ω` strap), `AR37` cannot serve `FSPI_D1_M2`, or `U1` 1,253-ball audit requires adding rails/layers beyond `8L 1+N+1`.
3. **Copper / EM non-convergence (`M2`):** Stop and re-plan if `8L 1+N+1` HDI + `USB 3.0` + `openEMS` `50 Ω` GCPW (`|S11| <= -15 dB`) cannot converge without outline/stackup revision.
4. **Quota or provider exhaustion:** Pause cleanly with self-sufficient `.t3/teamwork/revb-preorder-campaign/PROGRESS.md` if lead Gemini weekly quota drops `< 5%` (`RED`) or either diversity provider (`codex`/`claudeAgent`) becomes unavailable.
5. **Audit convergence circuit breaker:** Stop patching and reframe/escalate on recoil/ping-pong, `>= 2` consecutive rounds of same-surface churn, or unresolved `P0`/`P1` after 3 refine cycles.
