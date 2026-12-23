# Rev B Stage A engineering baseline

**Blocked for fabrication and procurement.** The offline lock estimates materials for five boards. Its total excludes minimum order quantities, waste, fees and shipping. No live availability is implied. Requote under FU-023 before ordering.

Run `python3 scripts/generate_phase4a_revb_stage_a.py` then `python3 -O scripts/check_phase4a_revb_stage_a.py` at repository root. The three local Rust binaries can be supplied via `REVB_BIN_DIR`. The generator hashes the authored SPICE decks and RF model. It does not run a solver. File paths in the truth index start at the carrier directory. Artifact paths start here.

## Reading the data

- The audit indexes 18 Rev B truths and 17 byte-preserved references. Existing truth hashes point to their original PartRecords. Rev B purchasing snapshots are a separate view keyed by MPN. Each has one normalized build-five price from the cached allocation or an engineering allowance. The JSON form of the BOM is YAML 1.2 compatible.
- A synthetic OFFLINE offer means stock unknown. Zero stock, MOQ one and the Unix epoch are required schema placeholders. REQ codes, TBD packages and the generic Y3 oscillator are selection requirements. Shared cached parts use historical counts only. The engineering extraction timestamp is a fixed revision epoch.
- Primary PDF hashes and pin tables are embedded. Scalar supply-relative ceilings use nominal bias or the documented fixed ceiling. Always apply the dynamic constraints in the notes. Ground is the 0 V reference. Courtyards and heights reserve planning space. Confirm production drawings, tolerances and exposed pads before footprints.
- Current budgets include 1 mA per logic gate, 5.6 A for U9 input (4 A output stress at 3.1 V and assumed 90% efficiency), 165 mA for U51 (150 mA PHY plus preload and bias), and 32 µA for U54 including MR. They do not establish peak silicon limits. U49 and U52 share a truth but use different VCC rails. Never bridge these rails.
- The U4 companion map retains all 75 positions. Table 43 gives no analog USB/PCIe or power-output absolute limits. The Rev B truth carries provisional interface limits for connected contacts. Check absolute ratings with Quectel. Resolve digital exceptions for 3 V USIM and mixed-voltage interfaces with Quectel. Require the -AA SKU. Do not populate the four PCM straps. RedCap also omits all four SuperSpeed links. Check production RedCap documentation before enabling an alternate.
- The policy overlay replaces only the retired EG25 firmware match under ADR 0010. It assumes no firmware redistribution, no AP DMA and physical SW1 isolation. The signature is unverified. The checker requires explicit disclosure and verifies rejection with the unchanged Rev A policy.

## Wave 2b handoff

- **U9 loop design.** L_BB is specified as shielded 4.7 µH, with ≥12 A Isat, ≤15 mΩ DCR and ≥3.5 µH effective inductance at worst DC bias. TI requires >3.0 µH at 400 kHz. The Type-II network has a series 10 kΩ and 4.7 nF branch in parallel with 100 pF. Route it from U9 pin 15 (COMP) to pin 17 (AGND) per Table 5-1. Stage A carries an inductor selection requirement and awaits a real switching/loop model and bench measurements. [TI SLVSH28A](https://www.ti.com/lit/ds/symlink/tps552892.pdf)
- **U51 and D6.** U3.PD2 drives the open drain to disable U51 for at least 12 ms before orderly BUCK8 shutdown. The worst RC estimate is 0.177 V at the end of the hold. PMEG2020AEA is populated as secondary protection. A direct 10 µs short at 1V8_AON remains a Phase 5 bench fault case. The frozen intent still carries the earlier D6 placeholder. [Analog checks](spice/README.md)
- **Routing.** Apply the AW15 and ODT_CA locks, leave the four A6 balls quarantined and keep AC39/W41 unwired in CRU mode. Complete U1 power coverage and qualify the D19 U5 output banks and U57 camera LDO. Verify effective U6 capacitance after bias at BAT, pre-shunt SYS and REGN. C68 is downstream of the shunt. [Silicon addendum](silicon-closure-addendum.md)
- **RF.** The 0.7–6.0 GHz coupon uses the frozen nominal HDI stack with idealized SMA mechanics, assumed taper and via fence, and a plane antipad. It does not cover the full 6 GHz Wi-Fi band. Confirm the released launch dimensions, vendor material properties and mesh convergence before sign-off. The six fields in `rf-gcpw-openems.json` are the exact SMA input accepted by rf-mcp. The details sidecar carries band-wide impedance extrema, median Z0 and input digests. [Coupon model](rf/openems_gcpw_sma_launch.py)

Run `python3 scripts/run_phase4a_revb_solvers.py --dry-run` to verify inputs offline and `--self-test` to exercise parsers and the local verifier. Sentinel runs the live screening after integration.

```sh
CG_SOLVER_HOST=<host> python3 scripts/run_phase4a_revb_solvers.py --remote
```

The runner publishes `revb-solver-proofs.json` only after all simulation screen checks pass. Repeat ERC/DRC after changes. Close the [open ampacity items](ampacity-review.json), human sign-off and bench qualification before release.
