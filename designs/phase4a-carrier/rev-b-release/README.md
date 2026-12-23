# Rev B Stage A engineering baseline

**Blocked for fabrication and procurement.** The offline lock estimates materials for five boards. Its total excludes minimum order quantities, waste, fees and shipping. No live availability is implied. Requote under FU-023 before ordering.

Run `python3 scripts/generate_phase4a_revb_stage_a.py` then `python3 -O scripts/check_phase4a_revb_stage_a.py` at repository root. The three local Rust binaries can be supplied via `REVB_BIN_DIR`. The generator hashes the authored SPICE decks. It does not run a solver. File paths in the truth index start at the carrier directory. Artifact paths start here.

## Reading the data

- The audit indexes ten new truths and 25 byte-preserved references. Existing truth hashes point to their original PartRecords. Rev B purchasing snapshots are a separate view keyed by MPN. Each has one normalized build-five price from the cached allocation or an engineering allowance. The JSON form of the BOM is YAML 1.2 compatible.
- A synthetic OFFLINE offer means stock unknown. Zero stock, MOQ one and the Unix epoch are required schema placeholders. REQ codes, TBD packages and the generic Y3 oscillator are selection requirements. Shared cached parts use historical counts only. The engineering extraction timestamp is a fixed revision epoch.
- Primary PDF hashes and pin tables are embedded. Scalar supply-relative ceilings use nominal bias or the documented fixed ceiling. Always apply the dynamic constraints in the notes. Ground is the 0 V reference. Courtyards and heights reserve planning space. Confirm production drawings, tolerances and exposed pads before footprints.
- Current budgets include 1 mA per logic gate, 5.6 A for U9 input (4 A output stress at 3.1 V and assumed 90% efficiency), 165 mA for U51 (150 mA PHY plus preload and bias), and 32 µA for U54 including MR. They do not establish peak silicon limits. U49 and U52 share a truth but use different VCC rails. Never bridge these rails.
- The U4 companion map retains all 75 positions. Table 43 gives no analog USB/PCIe or power-output absolute limits. Those pins, reserved contacts and notches are excluded from the numeric truth. Resolve digital exceptions for 3 V USIM and mixed-voltage interfaces with Quectel. Require the -AA SKU. Do not populate the four PCM straps. RedCap also omits all four SuperSpeed links. Check production RedCap documentation before enabling an alternate.
- The policy overlay replaces only the retired EG25 firmware match under ADR 0010. It assumes no firmware redistribution, no AP DMA and physical SW1 isolation. The signature is unverified. The checker requires explicit disclosure and verifies rejection with the unchanged Rev A policy.

## Wave 2b handoff

1. **U9 loop stability** — M1 specifies 2.2 µH and 49.9 kΩ at 400 kHz. [TI SLVSH28A](https://www.ti.com/lit/ds/symlink/tps552892.pdf) §8.2.2.7 requires L > 1.2/fSW, or >3 µH at nominal frequency. The wider §6.3 range alone is insufficient. Retain L1 for traceability only. Evaluate 4.7 µH subject to minimum effective L at worst bias, tolerance and frequency, Isat ≥12 A, and DCR ≤15 mΩ. Recompute ripple, transients and compensation with actual ESR and COUT, then verify buck and boost loop margins. The COMP placeholders have no selected values.
2. **U51 shutdown** — D6 is a DNP reservation. Implement the independent shutdown and hold-up controls in [the analog checks](spice/README.md) or qualify another protection path. Recheck startup and preload power. No diode qualification or simulation pass is claimed.
3. **Routing** — apply the [silicon addendum](silicon-closure-addendum.md), resolve the four A6 dispositions, finish remaining U1/U5 rail groups and local decoupling, and check J13 recovery, J14 console and the separate M.2 socket as proposed connector assignments. Validate U6 capacitors at BAT, pre-shunt SYS and REGN against TI SLUSC86D pin functions. C68 remains downstream of the shunt. Verify effective capacitance after bias.
4. Bind the actual schematic and PCB, run ERC/DRC, ngspice and openEMS, and retain the human sign-off and bench gates.
