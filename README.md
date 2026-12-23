# OpenPhone v1 (`cellphone-greenfield`)

Open-hardware Linux smartphone designed with AI agents and deterministic engineering verifiers — five physical kill switches, a repairable chassis, and a published firmware blob list. Every schematic, PCB drawing, BOM, and brief below can be reviewed right in your browser with **no software installed**.

> **Current Stage: Gate 1 — Rev B Pre-Order Campaign (`M1` & `M2` Done, Paused Before `M3`, `ADR 0009` + `ADR 0010` 5G M.2 Key-B USB 3.0).** Milestones **`M1` and `M2` are complete**: `cellphone-sw-builder:v0.1.0`, Rev B silicon/BSDL & 5G M.2 Key-B USB 3.0 locks, live `dtc`/`west build`/`Renode`/`veritysetup`/QEMU runtime proofs, hardened Rust verifiers, pinned `uv` scientific environment, Rev B Stage A/BOM, `8L 1+N+1` HDI KiCad `9.0.9` (`0/0/0/0` ERC/DRC/unconnected/parity) with datasheet-exact 69-pin `RK806S-5` PMIC and `U57` `1.2 V` LDO, `22/22` rails, `32/32` 2D field-solved diff pairs, live `ngspice 42` (`3/3`) + `openEMS 0.37.0` (`-20.45 dB S11` / `48.41–48.46 Ω Z0`), independent `numpy`/`scipy` copper physics auditor (`88/88` self-tests), and bound `rev-b-release/` (`$542.50/board` @ qty-5). **Paused before `M3`** (Rev B Gate 1 review pack) awaiting go-ahead; `M4`–`M6` remain queued. **Rev B remains blocked for fabrication** pending `M3`, `FU-023` live quoting, thermal/bench qualification, blind human EE sign-off (`#1–#5, #9`), and Leadership Go/No-Go. The frozen **`Rev A.2`** archive below is **do-not-order** reference only. **Zero hardware purchase orders have been placed.**

<table>
  <tr>
    <td width="50%" align="center">
      <img src="designs/phase4a-carrier/gate1-review-pack/leadership-pack/renders/studio-hero-front-threequarter.png" alt="OpenPhone v1 EVT1 pocket concept render showing five red hardware kill switches" width="100%"><br>
      <sub><em>EVT1 pocket concept render (73 × 152 × 9.05 mm target) — CAD-grounded render, not a photograph of built hardware.</em></sub>
    </td>
    <td width="50%" align="center">
      <img src="designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/pcb-3d-iso.png" alt="Phase 4a Rev A.2 8-layer HDI bring-up carrier 3D render" width="100%"><br>
      <sub><em>Phase 4a Rev A.2 bring-up carrier (150 × 100 mm, 8L 1+N+1 HDI) — raytraced KiCad 9 render.</em></sub>
    </td>
  </tr>
</table>

## What We're Building

- **Five physical kill switches (`SW1`–`SW5`):** Hardware slide switches cut power and isolate data lines for cellular, Wi-Fi/BT, microphone, camera, and GNSS (engineered for `<= 50 µA` off-state leakage; bench-verified in Phase 5).
- **Open silicon & mainline software targets:** `RK3588S` AP (`8 GB` `2× 4 GB` LPDDR4X on the Phase 4a bench carrier; `16 GB` EVT1 target), `STM32U575` Zephyr EC, **Rev B `M.2 Key-B 3052` + zero-DMA `USB 3.0` (`5 Gbps`)** supporting `RM520N-GL` Sub-6 5G / `RM255C-GL` 5G RedCap and future 2027–2028 Rel-19 Sub-6 modules ([ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md); frozen Rev A.2 archive uses `EG25-G` LTE), and staged `MIKROE-6559` → bare `TROPIC01` / OpenTitan RoT — targeting mainline Linux, U-Boot, open TF-A, Mesa `panthor`, and `rocket` (first boot in Phase 5).
- **Published 4-blob disclosure:** One boot-only `B1` DDR init blob and three isolated `B2` peripheral/GPU blobs (`rk3588_ddr_*`, `mali_csffw.bin`, `RM520N-GL` factory modem firmware on Rev B `ADR 0010` / `eg25g_mdm9207_modem_fw` in the frozen Rev A.2 archive, and `brcmfmac43455-sdio.bin`), all four persisted and policy-checked by `sec-arch-mcp`/`phone-orch`.
- **Repairable chassis:** Four captive Torx screws open the removable rear cover to expose a user-replaceable `>= 4,500 mAh` battery bay; schemas, designs, and verifiers are `Apache-2.0`.
- **Pre-fab digital proof:** Rev B `M2` KiCad `9.0.9` ERC/DRC/unconnected/parity `0/0/0/0`, filled-plane DC-IR (`RS1–RS4` `5.23 / 4.07 / 4.15 / 3.40 mΩ`), `22/22` power rails & `32/32` 2D Laplace field-solved diff pairs (`0` copper audit findings, `88/88` self-tests), `57` ICs / `941` connected pins audited, layer-aware copper BFS ESD check (`9/9`), `6/6` native Rust verifiers (`0` L1 errors), live `ngspice 42` (`3/3`), `openEMS 0.37.0` (`-20.45 dB S11`, `48.41–48.46 Ω Z0`), `ElmerSolver`, and `dtc`/`west build`/`Renode`/`veritysetup`/`QEMU` runtime proofs.

## Review the Work (No Software Required)

**Start here — Executive & General Review (~5 minutes)**

- [1-Page Product Summary (PDF)](designs/phase4a-carrier/gate1-review-pack/leadership-pack/ONE-PAGER.pdf)
- [6-Page Executive Design Brief (PDF)](designs/phase4a-carrier/gate1-review-pack/leadership-pack/DESIGN-BRIEF.pdf) · [Markdown version](designs/phase4a-carrier/gate1-review-pack/leadership-pack/DESIGN-BRIEF.md)
- [Positioning, FAQ & Declined Claims](designs/phase4a-carrier/gate1-review-pack/leadership-pack/MARKETING-KIT.md)
- [Complete Gate 1 Index & SHA-256 Manifest](designs/phase4a-carrier/gate1-review-pack/GATE1-INDEX.md)

**Electrical & Hardware Engineering Review (no KiCad install needed)**

- **Checklists & runbook:** [Blind-EE Sign-Off Checklist (`#1–#5, #9` OPEN)](designs/phase4a-carrier/gate1-review-pack/ee-pack/EE-SIGNOFF-CHECKLIST.md) · [Phase 5 Bring-Up Runbook](designs/phase4a-carrier/gate1-review-pack/ee-pack/BRINGUP.md)
- **Drawings (PDF):** [Schematic](designs/phase4a-carrier/gate1-review-pack/ee-pack/schematic/openphone-v1-phase4a-schematic.pdf) · [Assembly Top](designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf) · [Assembly Bottom](designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf) · [8-Layer Copper Stack](designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf)
- **BOM & live supply:** [BOM Summary](designs/phase4a-carrier/gate1-review-pack/ee-pack/bom/BOM.md) · [Excel Workbook (`BOM.xlsx`)](designs/phase4a-carrier/gate1-review-pack/ee-pack/bom/BOM.xlsx) · [CSV](designs/phase4a-carrier/gate1-review-pack/ee-pack/bom/BOM.csv) · [Live Supply Refresh](designs/phase4a-carrier/gate1-review-pack/ee-pack/live-supply-refresh.md) · [Offline Interactive BOM/PCB Viewer (`ibom.html`)](designs/phase4a-carrier/gate1-review-pack/ee-pack/bom/ibom.html) *(download and open in any browser)*
- **Diagrams (SVG):** [System Architecture](designs/phase4a-carrier/gate1-review-pack/ee-pack/plates/system-architecture.svg) · [Power Tree](designs/phase4a-carrier/gate1-review-pack/ee-pack/plates/power-tree.svg) · [Kill-Switch Isolation](designs/phase4a-carrier/gate1-review-pack/ee-pack/plates/kill-switch-isolation.svg)

## Roadmap at a Glance

![OpenPhone v1 Program Sequence and Approval Gates](designs/phase4a-carrier/gate1-review-pack/leadership-pack/charts/program-phase-gate-timeline.svg)

**Pre-Order Campaign Status (`M1`–`M6`):** `M1` **Done** ([Silicon/BSDL Audit](designs/phase4a-carrier/rev-b-delta/SILICON-BSDL-AUDIT.md), [Runtime Proofs](designs/phase4a-carrier/rev-b-delta/m1-runtime-proofs.json), [ADR 0010](docs/adr/0010-5g-m2-key-b-usb3-and-rel19-upgrade-path.md)) · `M2` **Done** ([Rev B M2 Release Report](designs/phase4a-carrier/rev-b-release/SLICE-M2-REVB-REPORT.md), [Copper Physics Auditor](scripts/audit_revb_copper_physics.py), [Rev B BOM](designs/phase4a-carrier/rev-b-release/bom-revb.yaml)) · **`M3` Queued (Paused)** · `M4`–`M6` Queued — see [Campaign Plan](docs/plans/2026-12-22-revb-preorder-hw-sw-campaign-plan.md). Full milestones, Gate 1/2 exit criteria, and effort estimates live in [ROADMAP.md](ROADMAP.md).

---

<details>
<summary><strong>More Product Renders, 3D PCB Views &amp; Cost/Power Charts</strong></summary>

- **Enclosure CAD renders (`sculta`):** [4-View Orthographic](designs/phase4a-carrier/gate1-review-pack/leadership-pack/renders/enclosure-quad-cad.png) · [Isometric Hero](designs/phase4a-carrier/gate1-review-pack/leadership-pack/renders/enclosure-hero-cad.png) · [Open-Back Internal](designs/phase4a-carrier/gate1-review-pack/leadership-pack/renders/enclosure-internal-cad.png) · [Exploded Stackup](designs/phase4a-carrier/gate1-review-pack/leadership-pack/renders/enclosure-exploded-cad.png)
- **Studio concept render (not a photo):** [Open Rear Modular Concept](designs/phase4a-carrier/gate1-review-pack/leadership-pack/renders/studio-rear-modular-open.png)
- **Carrier PCB 3D views (KiCad 9):** [Top](designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/pcb-3d-top.png) · [Bottom](designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/pcb-3d-bottom.png) · [Isometric](designs/phase4a-carrier/gate1-review-pack/ee-pack/pcb/pcb-3d-iso.png)
- **Engineering charts (SVG):** [BOM Cost Ladder (`@qty=5`)](designs/phase4a-carrier/gate1-review-pack/leadership-pack/charts/bom-cost-ladder.svg) · [DC-IR &amp; Rail Drop Budget](designs/phase4a-carrier/gate1-review-pack/leadership-pack/charts/power-ir-budget.svg)

</details>

<details>
<summary><strong>Architecture, Requirements &amp; Decision Records (ADRs)</strong></summary>

| Document | Scope |
| :--- | :--- |
| [PRODUCT.md](PRODUCT.md) | Layer 1 `SHALL` vs Layer 2 `SHOULD`, Craft Defaults, deferred v2 non-goals |
| [SOFTWARE.md](SOFTWARE.md) | Locked v1 OS (`postmarketOS` A/B), `Phosh` + Companion, EC-verified `TROPIC01` boot, PCM voice & Rev B delta |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Pipeline diagram, v1 hardware baseline, threat model, `O0–O4` policy |
| [ROADMAP.md](ROADMAP.md) | Phases 0–7, Gate 1/2 exit criteria, calibrated effort tiers |
| [CONTRACT.md](CONTRACT.md) | Cross-tool protocol invariants, Z-up frame, `25+52` diagnostic registry |
| [docs/verification-matrix.md](docs/verification-matrix.md) | Requirement-to-verifier traceability (`REQ-*`) |
| [docs/adr/](docs/adr/) | Decision records `0001`–`0010` (baseline, `epf`, remote solvers, `RK3588S`, `8L` HDI gate, software stack, 5G M.2 Key-B USB 3.0) |

</details>

<details>
<summary><strong>Developers &amp; Local Verification (CLI, Make Targets &amp; Rust Verifiers)</strong></summary>

No third-party Python packages are required to run the schema and Gate 1 checks (`pdftotext` is used for PDF text verification). Rev B copper physics and release verification use the pinned `uv` environment (`make venv`):

```sh
make venv                      # uv sync --frozen (scientific/EDA venv for Rev B physics checks)
make check                     # Draft 2020-12 schemas, fixtures, parity & repo hygiene
make phase4a-revb-check        # Rev B Stage A, KiCad offline, 88 copper self-tests & solver dry-run
make phase4a-revb-release-check # Verify bound Rev B release manifests, BOM/CPL, copper & verifiers
make phase4a-gate1-check       # Verify Gate 1 SHA-256 manifest, parity, sign-offs & deep hygiene
make test-tools                # cargo fmt/clippy/test over 8 Rust crates + 7 Python oracles
```

Full sibling ecosystem status, all `Makefile` targets, scripts, schemas, Rust workspace crates, and ADR summaries live in **[docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md)** and [AGENTS.md](AGENTS.md).

</details>

## License

[Apache-2.0](LICENSE) (companion repositories may choose `AGPL-3.0-only`).
