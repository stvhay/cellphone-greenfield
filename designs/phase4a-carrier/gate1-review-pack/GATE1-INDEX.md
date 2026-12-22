# Phase 4 Exit / Gate 1 Review Package Index (`openphone-v1-phase4a`, Rev A.2)

> **GOVERNANCE BOUNDARY — ZERO PHASE 5 POs PLACED:** This package completes all digital/automated deliverables on the **Phase 4 Exit / Gate 1 boundary** ([ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md)). **No PCB fabrication, PCBA, silicon, or bench-equipment purchase orders have been placed.** Release requires blind human electrical-engineer sign-off on items **`#1`–`#5` and `#9`** plus Leadership Go/No-Go approval.

## Quick Navigation by Reviewer Audience

### 1. Electrical Engineering Review Pack (`ee-pack/`)
- **Start here:** [`ee-pack/EE-SIGNOFF-CHECKLIST.md`](ee-pack/EE-SIGNOFF-CHECKLIST.md) — Blind-EE pre-fab sign-off sheet (`#1`–`#5`/`#9` strictly **`OPEN`**), full `170`-ball wired `U1` (`RK3588S`) audit (`26` `PRELIMINARY_PINOUT_PENDING_FULL_BSDL`, `AN37`/`AN38` = `GND`, `RK3588S2` blocked), `FU-016`–`FU-019` delta (incl. Rev B debug headers & populated `R35`/`R36` JEITA divider), `8L 1+N+1` stackup, `0.3.0` DC-IR proof.
- **Schematic & PCB drawings:** [`schematic/openphone-v1-phase4a-schematic.pdf`](ee-pack/schematic/openphone-v1-phase4a-schematic.pdf), [`assembly-top.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf), [`assembly-bottom.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf), [`copper-layers.pdf`](ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf), [`board.step`](ee-pack/pcb/openphone-v1-phase4a-board.step), and 3D renders ([top](ee-pack/pcb/pcb-3d-top.png), [bottom](ee-pack/pcb/pcb-3d-bottom.png), [iso](ee-pack/pcb/pcb-3d-iso.png)).
- **BOM & interactive placement:** [`BOM.xlsx`](ee-pack/bom/BOM.xlsx) (4 worksheets w/ `SUM` formulas), [`BOM.csv`](ee-pack/bom/BOM.csv), [`BOM.md`](ee-pack/bom/BOM.md), and offline [`ibom.html`](ee-pack/bom/ibom.html) (`0` external URLs).
- **Bring-up & architecture plates:** [`BRINGUP.md`](ee-pack/BRINGUP.md) (explicitly marks `U3` SWD/UART and `J1`/`AY10`/`AY11` USB2 MaskROM as blocked on Rev A.2 netlist pending Rev B or off-board pre-programming), [`system-architecture.svg`](ee-pack/plates/system-architecture.svg), [`power-tree.svg`](ee-pack/plates/power-tree.svg), [`kill-switch-isolation.svg`](ee-pack/plates/kill-switch-isolation.svg).
- **Live supply & remote solver evidence:** [`live-supply-refresh.md`](ee-pack/live-supply-refresh.md) / [`.json`](ee-pack/live-supply-refresh.json) (`2026-12-22T04:19:13Z`: `11/15` DigiKey v4 live in stock, `4` LCSC-only, Mouser key rotation needed; carrier DRAM = **`8 GB (2× 4 GB)`**) and [`remote-solver-proofs.json`](ee-pack/remote-solver-proofs.json) (`2026-12-22T04:20:56Z`: **`3/3` carrier-fixture PASS** [`ElmerSolver, dtc+qemu+renode, ngspice`]; `openEMS` liveness on reference sample, expected exit `3`, not a carrier RF proof).

### 2. Leadership, Product Renders & Marketing Pack (`leadership-pack/`)
- **Executive Brief (6 pages):** [`leadership-pack/DESIGN-BRIEF.pdf`](leadership-pack/DESIGN-BRIEF.pdf) & [`DESIGN-BRIEF.md`](leadership-pack/DESIGN-BRIEF.md) — CAD-grounded concept renders, 3D enclosure/PCB proofs, Tufte charts, 4 disclosed blobs (3 L2 exceptions + 1 allowed-by-tier), locked BOM vs. RFQ budget ask, and blank `[ ] GO / [ ] HOLD / [ ] NO-GO` Gate 1 sign-off record.
- **Marketing Kit & One-Pager (1 page):** [`leadership-pack/ONE-PAGER.pdf`](leadership-pack/ONE-PAGER.pdf) & [`MARKETING-KIT.md`](leadership-pack/MARKETING-KIT.md) — evidence-grounded positioning, FAQ, and mandatory **Declined Claims & Unlock Evidence** section.
- **Renders & charts:** 4 deterministic `sculta` MCAD renders + 2 CAD-grounded studio concept renders (explicitly labeled as *not photographs of built hardware*) in [`leadership-pack/renders/`](leadership-pack/renders/) and 3 Tufte vector SVGs in [`leadership-pack/charts/`](leadership-pack/charts/).

## Locked Baseline Identifiers

| Field | Value |
| :--- | :--- |
| Project / Revision | `openphone-v1-phase4a-carrier` (`rev-a.2`) |
| `bom.lock.json` SHA-256 | `627fca29c601ab53947e463de59b223834323b5c0f43643a4125f2363b4d71d1` |
| `bom.yaml` SHA-256 (`bom_sha256`) | `c7bf4af1aeda10d582988a321ff9baab4f39186f401bad0ad8a51d9cb009f574` |
| Carrier Installed RAM (`U21`/`U22`) | `8 GB` (`2× 32 Gbit / 4 GB` `H9HCNNNCPMMLXR-NEE`; `16 GB` is Phase 6 EVT1 target) |
| BOM Totals (`@qty=5` / `@qty=100` partial) | `$442.37725/bd` (`$12,050.68390` pack-min) / `$188.36745/bd` *(partial)* |
| Live Supply Refresh UTC (`#9`) | `2026-12-22T04:19:13Z` (`READY_WITH_LCSC_CART_CHECK`) |
| Remote Solver Smoke Proofs UTC | `2026-12-22T04:20:56Z` (`sha256:48c2c21ff336f7d154eaa2895c521b1adfc89bccae6e0ff4b9081f843c30697d`) |
| Packaged Deliverables | `33` files verified by `make phase4a-gate1-check` |

## Complete Artifact SHA-256 Checksum Manifest

| Relative Path | Bytes | SHA-256 | Description |
| :--- | ---: | :--- | :--- |
| [`ee-pack/BRINGUP.md`](ee-pack/BRINGUP.md) | `22,560` | `9fa7419e31aba036f6580553079ef95771f84d573562e9a8986511acfc208bd5` | Phase 5 lab bring-up runbook (incl. Rev A.2 debug-header constraints) |
| [`ee-pack/EE-SIGNOFF-CHECKLIST.md`](ee-pack/EE-SIGNOFF-CHECKLIST.md) | `36,896` | `d1bd629ac67df6f9aebd056cd340c19a55c5ab36dc9f0383fe84374280cfa1ac` | Blind human EE pre-fab checklist (#1–#5/#9 OPEN) & U1 ballmap audit |
| [`ee-pack/bom/BOM.csv`](ee-pack/bom/BOM.csv) | `29,860` | `93c9b8dbc9f0f19cf80e8fc5c3c32ad1b6792123a789c75d9de3a99f7e593ca0` | 80-line / 213-placement procurement CSV |
| [`ee-pack/bom/BOM.md`](ee-pack/bom/BOM.md) | `5,816` | `c9f0eb908d96d11f86dcf458977f557924ef38637ea105857d8b556cb120cad7` | Procurement summary, top-15 & stock-cliff tables |
| [`ee-pack/bom/BOM.xlsx`](ee-pack/bom/BOM.xlsx) | `40,597` | `cffb3cb8b7f3b96d3ba338b9b9236b777d2152a3c0e9ae9dce8a7d5aa35a3598` | 4-sheet OpenXML workbook w/ SUM formulas |
| [`ee-pack/bom/ibom.html`](ee-pack/bom/ibom.html) | `243,390` | `52216189e05611b4f5a8070ae687c0b62bf596404206efc744b5893ba9d9d24b` | Offline self-contained interactive BOM & PCB viewer |
| [`ee-pack/live-supply-refresh.json`](ee-pack/live-supply-refresh.json) | `43,804` | `0a42c6938da99cd551c7642a0c86e19b6070d0b765fbcfb9656bb4117a594fb9` | Live DigiKey v4 supply & 64 Gbit upgrade-candidate JSON (ADR 0008 #9) |
| [`ee-pack/live-supply-refresh.md`](ee-pack/live-supply-refresh.md) | `11,241` | `f90383aa64dcb08e1811b281d16f17957147094acd99f3987a5da0b263e0fd93` | Human-readable live supply refresh report |
| [`ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-bottom.pdf) | `164,633` | `8fe21a9d3bd984104806ff7fc3f924abbf528b87a2eac5fbea25ea790b0ab901` | Bottom assembly drawing (mirrored) |
| [`ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf`](ee-pack/pcb/openphone-v1-phase4a-assembly-top.pdf) | `718,224` | `a699296f85f5d6a6959b25f7a4cba408f6d09bdbbe3066f12894e9b55c712978` | Top assembly drawing (SilkS/Fab/CrtYd/Cu) |
| [`ee-pack/pcb/openphone-v1-phase4a-board.step`](ee-pack/pcb/openphone-v1-phase4a-board.step) | `292,295` | `7bf2a1fca50e2e38fafad52066e9b64a327ee588c5e7f6b32416e900265779f7` | Board-only STEP 3D model (ISO-10303-21) |
| [`ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf`](ee-pack/pcb/openphone-v1-phase4a-copper-layers.pdf) | `3,944,557` | `3529701797154df1f0fa26658bd16f867445ae3e76f8cea835dbdbe0a7774a0f` | 8-page multipage copper stack (F.Cu–B.Cu) |
| [`ee-pack/pcb/pcb-3d-bottom.png`](ee-pack/pcb/pcb-3d-bottom.png) | `697,366` | `17d65558c3cac84e7d63dd0d8dde30daf4f506e60da2ce01bd25f9380da61a08` | KiCad 9 raytraced 3D PCB bottom render |
| [`ee-pack/pcb/pcb-3d-iso.png`](ee-pack/pcb/pcb-3d-iso.png) | `714,949` | `5ded7c9aa4fe5395c48da5bbdbd130fb5babef0824d99bc4033a123e220c8db0` | KiCad 9 raytraced 3D PCB isometric render |
| [`ee-pack/pcb/pcb-3d-top.png`](ee-pack/pcb/pcb-3d-top.png) | `803,297` | `72f27e3e0e70566db5bf7bc473c98b07b29dac2919588fd8d689d5357d1f97ba` | KiCad 9 raytraced 3D PCB top render |
| [`ee-pack/plates/kill-switch-isolation.svg`](ee-pack/plates/kill-switch-isolation.svg) | `35,455` | `9197252a745de49e91e1135193c56d643e2cf312ae52b8652fcbbbecaa6bdbda` | Verified sculta-2d kill-switch isolation plate |
| [`ee-pack/plates/power-tree.svg`](ee-pack/plates/power-tree.svg) | `40,742` | `552206e2b941ada6c6f2ff40bd282f523b46e5933d2cb38a9f6ad3bc5a9cefc4` | Verified sculta-2d power-tree plate |
| [`ee-pack/plates/system-architecture.svg`](ee-pack/plates/system-architecture.svg) | `32,623` | `031388193b1cbebac557d233f6ec0c9dd8914daf7833c514451bf7764abbf0ae` | Verified sculta-2d system-architecture plate |
| [`ee-pack/remote-solver-proofs.json`](ee-pack/remote-solver-proofs.json) | `3,961` | `9f7a84bf92bd93a0c17f79979cf9be1c3f996efb394a08c53a1b9b99569da412` | Sanitized x86_64 solver proofs (3/3 carrier PASS + openEMS ref liveness) |
| [`ee-pack/schematic/openphone-v1-phase4a-schematic.pdf`](ee-pack/schematic/openphone-v1-phase4a-schematic.pdf) | `3,237,364` | `c9b7e7a45e59612f09e7c0407e73846f4a85206455bdc1574ae7fd59cb9abe21` | KiCad 9.0.9 vector schematic PDF |
| [`leadership-pack/DESIGN-BRIEF.md`](leadership-pack/DESIGN-BRIEF.md) | `13,087` | `cc29e8dfdf87424dead6db4f58a9db357880a20a8cfd0d76fd4fd824684c3a36` | Executive design brief Markdown companion |
| [`leadership-pack/DESIGN-BRIEF.pdf`](leadership-pack/DESIGN-BRIEF.pdf) | `5,922,130` | `eeed52e6cf9037252b978abf69c0215598ab1515e9bf8d912ce93e0ebda12764` | 6-page Letter Executive Design Brief PDF |
| [`leadership-pack/MARKETING-KIT.md`](leadership-pack/MARKETING-KIT.md) | `10,376` | `b1294c5c27ec222b1e63d8c07ce4a7b669aefb474b13e59c9dc20bbc686f7bb2` | Grounded marketing kit + Declined Claims & Unlock Evidence |
| [`leadership-pack/ONE-PAGER.pdf`](leadership-pack/ONE-PAGER.pdf) | `1,187,169` | `41a1a0d15ec778ea2105b3bb9d664544503b258fbd0348064adf2886dd09b98e` | 1-page Letter product summary & EVT1 targets PDF |
| [`leadership-pack/charts/bom-cost-ladder.svg`](leadership-pack/charts/bom-cost-ladder.svg) | `13,033` | `7907de3a950e3b58e648781c6c44486b6e82bc43f996f71d3d26958b47f07d12` | Tufte SVG: @qty=5 carrier BOM cost ladder vs 4a cap |
| [`leadership-pack/charts/power-ir-budget.svg`](leadership-pack/charts/power-ir-budget.svg) | `15,465` | `29143b567248187a50e67fdc6db3f6084d0b2f11b75726d277b743c62b00755d` | Tufte SVG: 4-path 0.3.0 DC-IR & rail drop proof |
| [`leadership-pack/charts/program-phase-gate-timeline.svg`](leadership-pack/charts/program-phase-gate-timeline.svg) | `17,835` | `df32d5b2c655565438c1f0594a3fdbeb2884f5b11ffeb7602e27bfc4d3a7ee38` | Tufte SVG: Phases 0–7 gate roadmap |
| [`leadership-pack/renders/enclosure-exploded-cad.png`](leadership-pack/renders/enclosure-exploded-cad.png) | `159,166` | `4958ab8ed4ff6aab04d94cffb622b4d422b34a27de72ac7ac7f63816cc054353` | Parametric sculta MCAD 15-part Z-exploded stackup |
| [`leadership-pack/renders/enclosure-hero-cad.png`](leadership-pack/renders/enclosure-hero-cad.png) | `184,433` | `6c163ad716d18202f95143dfd731d5cdade2feaf7e097c873ef6da3a5ea1f07b` | Parametric sculta MCAD isometric hero render |
| [`leadership-pack/renders/enclosure-internal-cad.png`](leadership-pack/renders/enclosure-internal-cad.png) | `190,845` | `739f313c683611944c8827c46749885a35d8e5fefb3888d5985f75ecb5a764cb` | Parametric sculta MCAD open-back internal view |
| [`leadership-pack/renders/enclosure-quad-cad.png`](leadership-pack/renders/enclosure-quad-cad.png) | `228,487` | `7292dae9c1a8f28a8d19e9b344c761a02c58bad35cbb451d24b3559acd39a43d` | Parametric sculta MCAD 4-view enclosure render |
| [`leadership-pack/renders/studio-hero-front-threequarter.png`](leadership-pack/renders/studio-hero-front-threequarter.png) | `972,318` | `a35fcd9811ca9427dbccfdf684cac2f40e66aaa4666bfff703d358091af73dff` | CAD-grounded studio concept render (not a photo) |
| [`leadership-pack/renders/studio-rear-modular-open.png`](leadership-pack/renders/studio-rear-modular-open.png) | `1,232,111` | `b0447d04c54a1dc3fbb39fe72cbdbc97f8795be338140569f0f61d446cf04287` | CAD-grounded open-rear concept render (not a photo) |

*Regenerate index via `python3 scripts/check_gate1_review_pack.py --write-index`; verify all gates via `make phase4a-gate1-check` (`--self-test` runs reindexed negative mutations).*
