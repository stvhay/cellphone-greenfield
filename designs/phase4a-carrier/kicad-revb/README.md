# Rev B carrier layout candidate

This project is for electrical review. Fabrication, procurement and Gate 1 approval remain open. Regenerate from the repository root with Python 3.12 or newer.

```sh
python3 scripts/generate_phase4a_revb_kicad.py --no-remote
python3 -O scripts/check_phase4a_revb_kicad.py --offline --self-test
```

The offline generation step writes unfilled KiCad zones. The connectivity graph and four RS1–RS4 finite-difference solves use their outlines until KiCad supplies the filled contours. Results before refill can underestimate the drop because antipads and routed slots reduce conducting area. Mesh edges use scanline intersections in both directions, with an even–odd test on every intervening interval. The checks include a narrow off-center void that defeats three-point sampling.

The integration owner can run the live gate on the existing layout.

```sh
python3 -O scripts/check_phase4a_revb_kicad.py --remote --self-test
```

The pinned runner fills the board and executes KiCad 9.0.9 ERC, DRC, schematic parity and manufacturing exports. Inspect diagnostics and exports under ignored `out/live-*/`. After clean KiCad checks the validator copies the filled board and recomputed reports into this directory and checks them again. Re-running offline generation removes the fill. The generator's `--remote` option regenerates the design before invoking the same live checks.

## Electrical handoff

- `netlist-revb.json` contains every numbered physical contact and its disposition, placement and population. D17.2 supersedes the Stage A L1, COMP, AW15 and clamp entries. Reconcile the extra bias and bypass parts with the release BOM before ordering.
- TI SLVSH28A Table 5-1 and the release component truth put COMP on U9.15 and AGND on U9.17. The earlier decision text misnumbers COMP. L_BB needs at least 12 A saturation current and 3.5 µH effective inductance under bias. Confirm switch loops, decoupling distance, heat and stability on the final package.
- U4 includes the J_M2 socket lands. Positions 12–19 are the physical key. The primary build uses RM520N-GL -AA with four populated SS links. Use the `redcap_dnp` flags to omit those links on RedCap. PCM links stay DNP on both builds. J9 has no RF signal on the card edge. Use the modem's coax ports.
- J13 exposes recovery USB D+, D−, VBUS detect and ground. J14 exposes the 1.8 V reference, ground, AP UART2, SWD, EC reset and EC UART. Verify connector land patterns, USB protection and VBUS levels before attachment.
- A6 and external thermal shutdown balls remain quarantined. Existing unmodeled Rev A device pads are explicitly marked `unmodeled_carryover`. Physical pad parity does not establish full chip power or functional pin coverage. An EE must close the remaining U1 supplies and signal dispositions.
- `footprint-provenance.json` distinguishes cached library copies and provisional local patterns. Check the socket retention, exposed pads, mask and stencil, oscillator, headers, inductor, clamp and TVS against selected manufacturer drawings.
- `hs-timing-report.json` sums planar copper, including branches. It groups mux and series-device sections by lane and uses 6 ps/mm for screening. Check `within_target` on each bus. The offline test enforces both MIPI lane spreads. The copper audit solves nominal differential impedance for all 32 sections. Via delays, reference-plane interruptions, impedance under fabrication tolerances, crosstalk and timing at the receiver require separate SI review. Inspect the In6 escape routes and the ground returns after refill.
