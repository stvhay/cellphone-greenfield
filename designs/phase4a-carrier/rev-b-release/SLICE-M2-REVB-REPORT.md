# M2 Wave 2c · Rev B release binding

**Engineering review only. Fabrication and procurement remain blocked.** The final 0.3.0 locks dated 2026-12-23 bind the local verifier exports. The strict release gate also requires the solver proof to match the current Stage A audit. The integration-only `--allow-pending-solver-rebind` option permits that one digest mismatch while the solver owner refreshes the proof.

## Board and assembly

The [KiCad 9.0.9 manifest](../kicad-revb/fab-export-manifest.json) records 0 ERC errors, 0 DRC errors, 0 unconnected items and 0 schematic parity issues. Its 28 artifacts plus the generated BOM and an explicitly unavailable ODB++ entry give 30 manifest entries. The 150 × 100 × 1.60 mm board has 346 footprints, including four mechanical holes excluded from BOM and CPL. The 342 CPL coordinates match the board-centered plan with 0.0 mm maximum error. Six rows are DNP on the -AA build (four PCM straps, C_U51_NR and C_U51_FF).

**Assembly instruction.** Solder J_M2 (REQ-M2-KEY-B-3052) onto the M2_KeyB_3052 lands identified as U4 in the CPL. Mate U4 (Quectel RM520N-GL -AA) into J_M2 during final assembly. There is one location and two purchased items. Confirm the socket, retention geometry and thermal hardware before fab.

The offline lock covers 149 lines, 343 references and 121 PartRecords. The qty-5 estimate is **$534.00405 per board**. The orchestrator's separate PartRecord estimate of $524.7628 does not account for the full placement quantities. The budget includes PCBA as a planning constraint. The lock gives a materials estimate only. Nine added 0402 parts use matching cached SKUs. For C_PLD02 the only cached 2.2 µF SKU (CL10A225KO8NNNC) is 0603. Its $0.0182 price is an allowance only. Select a compatible 0402 under FU-023 and refresh pricing and stock before ordering. **0 live distributor API calls, 0 POs placed.**

## Electrical and physical evidence

| Shunt | Filled PCB resistance | Drop |
| --- | ---: | ---: |
| RS1 | 8.294 mΩ | 1.950% |
| RS2 | 3.938 mΩ | 0.627% |
| RS3 | 3.865 mΩ | 2.070% |
| RS4 | 3.604 mΩ | 2.242% |

All four Kelvin pairs pass the [filled DC-IR check](../kicad-revb/pcb-dc-ir-report.json). FU-017 checks mesh edges against off-center voids. FU-018 restricts shielded UART/SPI routing to In3/In4 with bounded In1 escapes (maximum 1.886 mm). All seven [high-speed buses](../kicad-revb/hs-timing-report.json) have intra-pair skew ≤0.91 ps. Inter-pair spread reaches 282.73 ps. These planar length screens exclude barrel and component delays. SI review remains open.

Layer-aware copper traversal verifies the nine exposed datums J1, J2 and SW1–SW7 through D1–D4 (TPD4E05U06DQAR, 12 kV contact and 15 kV air, FU-019), including the TVS returns to continuous In1/In6 ground fill. These are component ratings. System ESD, SAR and battery certification are outside this evidence. Both v1.0 metadata files carry the same 94 three-field planning keepouts. Verify provisional heights and courtyards against production drawings.

D11 pins 35 distinct truths across 56 instances. D6 resolves to PMEG2020AEA. The U4 burst dissipation assumption is 5.0 W with a thermal pad and heatsink. The analytic junction estimate is 98.924 °C against 105.00 °C. VCC_BB_3V7 still allows the <1 s electrical peak of 4.0 A at 3.79 V (15.16 W). Confirm both limits on hardware.

The [solver record](revb-solver-proofs.json) reports ngspice 42 passing 3/3 deck screens and openEMS 0.37.0 screening the 0.7–6 GHz launch coupon at −20.45 dB S11, 48.41–48.46 Ω Z0 and 0.163 dB insertion loss. Local rf-mcp replay exits 0. The simulation uses the frozen stackup. **Before fabrication, implement the tuned coupon at J10/J11** with 2.42 mm plane antipads, 0.95 mm L1 and 0.90 mm L8 round lands and a 0.54 mm taper. Verify the actual footprints and plane cutouts, then repeat layout and RF checks. The coupon alone cannot qualify the board launches.

## Open gates

Local DFM and phone-orch lock evaluations pass with zero Layer 1 errors. All six verifiers ran. The 124 orchestrator warnings comprise 121 single-source and three blob-policy warnings. Four disclosures include the ADR-0010 modem firmware allowed by exception and brcmfmac43455-sdio.bin allowed by tier. D17.1 compares all output bytes except phone-orch report durations.

[ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) requires blind human EE sign-off on Phase 4 Exit items #1–#5 and #9 plus Gate 1 leadership approval before ordering. Keep the four SoC A6 balls AM2, H1, B7 and A33 quarantined pending vendor disposition. The DRAM ODT_CA pins use separate pull-ups. Complete outstanding U1 supply and pad review. Phase 5 bench items #6–#8 remain open, including U9 stability and D6 direct 10 µs hard-short characterization. The simulated hard-short response is sensitivity evidence only.

Regenerate from the repository root with `python3 scripts/generate_phase4a_revb_stage_a.py --release-inputs` and `python3 scripts/extract_phase4a_revb_release_inputs.py`. Run `make phase4a-revb-check` and `make phase4a-revb-release-self-test` for strict verification after solver rebinding.
