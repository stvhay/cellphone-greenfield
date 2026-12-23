# M2 Rev B release review · D20

**Rev B is blocked for fabrication and procurement.** The DC-drop, nominal impedance and RF geometry screens pass for the captured nets. The ampacity review lists 35 sections on five rails. Human EE review, board qualification and Gate 1 approval remain open. Do not order this capture.

The final 0.3.0 locks dated 2026-12-23 bind the local verifier exports. The strict release gate also requires the solver proof to match the current Stage A audit. The integration-only `--allow-pending-solver-rebind` option permits that one digest mismatch while the solver owner refreshes the proof.

## Board and assembly

The [KiCad 9.0.9 manifest](../kicad-revb/fab-export-manifest.json) records 0 ERC errors, 0 DRC errors, 0 unconnected items and 0 schematic parity issues. Its 28 artifacts plus the generated BOM and an explicitly unavailable ODB++ entry give 30 manifest entries. The 150 × 100 × 1.60 mm board has 388 footprints, including four mechanical holes excluded from BOM and CPL. The 384 CPL coordinates match the board-centered plan with 0.0 mm maximum error. Six rows are DNP on the -AA build (four PCM straps, C_U51_NR and C_U51_FF).

**Assembly instruction.** Solder J_M2 (REQ-M2-KEY-B-3052) onto the M2_KeyB_3052 lands identified as U4 in the CPL. Mate U4 (Quectel RM520N-GL -AA) into J_M2 during final assembly. There is one location and two purchased items. Confirm the socket, retention geometry and thermal hardware before fab.

The offline lock covers 158 lines, 385 references and 122 PartRecords. The qty-5 estimate is **$542.49945 per board**. The orchestrator's separate PartRecord estimate of $527.9196 does not account for the full placement quantities. The budget includes PCBA as a planning constraint. The lock gives a materials estimate only. C_PLD02 and C26 share the REQ-2U2-0402 allowance at $0.0182 each. The cached CL10A225KO8NNNC is 0603. Select a compatible 0402 and resolve R33 (REQ-120K-0402) under FU-023. Refresh pricing and stock before ordering. **0 live distributor API calls, 0 POs placed.**

## Electrical and physical evidence

All four Kelvin pairs pass the [filled DC-IR check](../kicad-revb/pcb-dc-ir-report.json). FU-017 checks mesh edges against off-center voids. FU-018 restricts shielded UART/SPI routing to In3/In4 with bounded In1 escapes (<2 mm each). All seven [high-speed buses](../kicad-revb/hs-timing-report.json) have intra-pair skew ≤0.91 ps. These planar length screens exclude barrel and component delays. SI review remains open.

Layer-aware copper traversal verifies the nine exposed datums J1, J2 and SW1–SW7 through D1–D4 (TPD4E05U06DQAR, 12 kV contact and 15 kV air, FU-019), including the TVS returns to continuous In1/In6 ground fill. These are component ratings. System ESD, SAR and battery certification are outside this evidence. Both v1.0 metadata files carry the same 127 three-field planning keepouts. Verify provisional heights and courtyards against production drawings.

The release pins 35 distinct truths across 57 IC instances. D6 resolves to PMEG2020AEA. The U4 burst dissipation assumption is 5.0 W with a thermal pad and heatsink. The analytic junction estimate is 99.028 °C against 105.00 °C. VCC_BB_3V7 still allows the <1 s electrical peak of 4.0 A at 3.79 V (15.16 W). Confirm both limits on hardware.

The [solver record](revb-solver-proofs.json) reports ngspice 42 passing 3/3 deck screens and openEMS 0.37.0 screening the 0.7–6 GHz launch coupon at −20.45 dB S11, 48.41–48.46 Ω Z0 and 0.163 dB insertion loss. Local rf-mcp replay exits 0. The solver hashes the Rev B PCB and reads its stackup. It simulates the ideal launch coupon. J10 and J11 use the round 0.95 mm and 0.90 mm launch lands, a 0.54 mm matching section, a 0.120 mm F.Cu line and coplanar ground fences. The measured tables below check the physical geometry against the solver inputs. The coupon alone cannot qualify either board launch. The M.2 modem has no card-edge RF connection to J9.

## D20 reset and button controls

U5.40 RESETB is open-drain, as in the frozen RK806S-5 truth. The Rev A.2 and earlier Rev B captures lacked a pull-up. Rev A.2 remains frozen. Rev B fits R_PMIC_RESETB_PU (0402WGF1002TCE, 10 kΩ) to PMIC_VCCIO_1V8 per RK806S Rev 1.5 Fig. 1-4, p. 10. Only U5.20, C26.1 and the resistor's first pad share this rail. The second pad joins U5.40 and U56.1. There is no discrete RESETB capacitor. Check pin and routing parasitics against the 0.3 µF limit and confirm release timing through U56, U53 and U18. For each of the 12 connected open-drain pins the audit checks the fitted resistor and traces copper from the pin to the resistor and from the other pad to its supply. It also compares Rev B pin directions with their frozen records.

D_EC_BTN uses [Rectron BAS70WS](https://rt.rectron.com.tw/uploads/schottky_diodes/bas70ws.pdf) in the existing Custom_Phase4a:SOD323 lands. D_PWRON and D6 retain PMEG2020AEA. SW6.1 joins both button cathodes on the protected BTN_POWER_N net. R52 stays on the EC side. The BAS70WS allowance is $0.15 pending FU-023.

- Page 1 specifies a maximum of 100 nA at 50 V and 25 °C (pulsed). Page 2 Figs. 1–2 give **typical curves only**, about 0.4 µA at 5 V and 85 °C and about 0.38 V at 0.2 mA and −40 °C.
- D20 requires ≤10 µA at 4.5 V and 85 °C. With the nominal PMIC pull-up, 10 µA × 45 kΩ = 0.45 V, below the high-level drop budget of 0.3 × 4.2 V = 1.26 V. The cold requirement is ≤0.40 V at 0.2 mA and −40 °C, below the STM32 low-input limit of 0.54 V.
- **Temperature qualification remains open.** The audit checks part identity and these acceptance limits. Rectron gives no production maxima at either temperature corner. Verify leakage with the EC off, pull-up tolerances, the complete pressed voltage and operation across VCCA before fabrication.

## D19 power tree and pin coverage

The [RK806S-5 table](truths/rk806s-5.component-truth.json) records all 68 perimeter pins and the grounded ePAD at 69 from Rev 1.5 §2.7. The former capture had the wrong VCC5/FB5 assignment, missing post-inductor sense paths and no usable start input. The seven active U5 bucks use L_BUCK1/2/4/5/6/8/9. BUCK3, BUCK7 and BUCK10 are unused. Confirm unloaded POR behavior and master OTP selection on the actual part.

- Table 4-3 uses 1 ms slots. BUCK1, BUCK2 and BUCK5 start in slot 2. VOUT1 and VOUT2 sense locally before RS3 and RS4, respectively. The shunts and downstream copper drop are outside these loops. BUCK5 pin 44 receives VSYS_NVDC. Pin 45 drives L_BUCK5, pin 46 senses its output and pin 47 uses R31/R32 (464/100 kΩ) for 2.820 V ahead of U15. The external dividers use a 0.500 V reference.
- DDR starts with BUCK8 VDD1 in slot 3, BUCK9 VDD2 in slot 4 (120/100 kΩ, 1.100 V), BUCK6 VDDQ in slot 7 (20/100 kΩ, 0.600 V) and RESETB in slot 12. BUCK4 supplies 3.3 V and PLDO2 supplies the USB filter in slot 5. PLDO6 on U5.20 starts in slot 3. Its isolated PMIC_VCCIO_1V8 output has C26 = 2.2 µF and no tie to 1V8_AON.
- PWRON on U5.4 uses D_PWRON to SW6.1. D_EC_BTN isolates R52 and U3.17 from the VCCA pull-up. Separate 10 kΩ resistors pull VDC and EXT_EN low for button start in master mode. VCCA and VCC11 each have a 1 µF bypass.
- U57 uses the [TPS7A52 adjustable LDO](https://www.ti.com/lit/ds/symlink/tps7a52.pdf) with IN and EN on 1V8_AON and 22 µF each at input and output. The 0.800 V reference and 10/20 kΩ divider give 1.200 V at VDD_CAM_1V2_PRE ahead of U16. Budget 309/61 mA and 185/37 mW burst/steady. The 1V8_AON budget is now 1081/359 mA. The sequencing record uses pmic_internal with zero additional delay for a direct tie to the BUCK8 rail. Confirm real LDO settling and reverse-current behavior during 1V8_AON shutdown. The frozen M1 device tree retains its original rail graph. Regenerate and validate the D19 software handoff before bring-up.

The audit covers 941 connected lands, including 191 U1 balls and 59 U3 pins checked against the silicon audit, ball map and mux delta. Names include documented supply, guard and multiplexed aliases. This is a consistency check against the pinned records. It does not independently qualify every vendor pin table. U29.11 is BOARD_GND_LAND on the inherited WSON footprint. The DLA device has ten terminals. Resolve this footprint mismatch before fab. Under ADR 0010 the four PCM straps stay DNP, especially U4.24 (VDDIO_1V8). Confirm provisional USB and USIM output voltage limits with Quectel.

[ES8316 Rev 6.0 pin descriptions](https://www.part-elec.com/datasheet/everest-semiconductor-co--lt/ES8316.pdf#page=3) assign U8.19 ROUT to the jack ring and U8.20 LOUT to the tip. U8.8 DLRCK uses the LRCK net. Connected-pin coverage leaves uncaptured supplies and returns open for review, including U7.4/9 and U8.5/14/17/23. Complete the codec charge pump and grounding before ordering.

## Placement and routing decisions

U21 and U22 face the AP byte lanes. The camera switch and J4 moved east to clear the memory routing. Confirm the J4 flex reach and chassis opening with the mechanical team. D1 uses its two equivalent flow-through channel pairs in the opposite order from Rev A. RX crosses under the front connector row on B.Cu. The USB2 recovery connection runs from J13 through D5 to AY11 and AY10.

The AP launches use offset laser and buried vias or direct through vias where clearance permits. Require fabricator approval for filled and copper-capped via-in-pad lands, drill registration and solder mask on fine-pitch contacts. Review the nominal impedance geometry, return discontinuities, barrel delays, connector launches and inter-pair timing with the board vendor. The tightest USB3 section has about 1 µm of nominal uncoupled-length margin. Review the finished stackup and tolerances before releasing artwork.

## U9 switch paths

U9.8 and U9.10 use both ends of the 3.4 mm lands. The lower flares meet L_BB directly. Copper around the capacitor banks provides a second front-side path. Each end has six parallel plated barrels to In3. Review the switch-node area, field coupling and ringing on hardware.

The 25 µm mesh uses the filled polygons, including antipads. F.Cu sheet resistance bounds the parallel leg from above. The first millimetre uses axial conduction with isothermal ends, 5.14 A, 35 µm foil, 17.2 nΩ·m resistivity and 385 W/(m·K) conductivity. The remaining front copper, inner pours and equivalent barrel sections use the [IPC-2152 Figure 5-2 fit](https://www.smps.us/pcb-calculator.html) at 20 °C rise. This is a sizing screen. The model excludes switching loss, current crowding at individual barrels and mutual heating.

## Measurement scope

- **U5.** The fitted output banks below replace the missing bulk capacitance. Dedicated 2 × 47 µF CL21A476MQYNNNE banks exceed the 66 µF minimum on BUCK1/2/4. Each remaining active buck has 2 × 22 µF CL21A226MAQNNNE against 44 µF. Values are nominal. ADR 0008 §3 #2 remains open for effective capacitance after bias, ESR, ripple, input loop inductance and transient testing. Input distances measure the closest VCC pad center to the assigned 22 µF capacitor pad center. D20 limits each of the seven distances to 4.5 mm. BUCK1 is closest at 1.64 mm. The measurement does not bound routed loop length or inductance.
- **Inductors.** MWTC201610SR47MT uses 0.47 µH on all seven outputs. Check BUCK1/2/4 load steps and loop stability against the §3.3 recommendation of 0.22 µH. The sizing screen assumes 2.2 MHz and 4.5045 V maximum VSYS. Peak current equals burst load plus half the ideal buck ripple. Confirm the 4 A Isat requirement under bias and temperature.
- **Passive PDN.** The ee-verify-mcp screen assumes default decoupling. The CPU example uses 220 µF plus 44 µF, parts not fitted as modeled. The table cannot establish the response of the installed network. Repeat with measured capacitor and regulator models.
- **Ampacity.** U6.15 and U6.16 each use a 0.45 mm SYS exit and five parallel barrels in a common front tab. The D20 front-layer feed from BUCK8 to both output capacitors and U57 bypasses the slotted In2 plane. It clears the four previous 1V8_AON exceptions. Wider In1 connections at U1.M30 keep the CPU vias within their original review limits. The In5 VSYS_NVDC pour widens south of the logic shunt island. The screen uses 20 µm laser and 25 µm mechanical plating. Thermal coupling, duty cycle and spreading require separate verification. All flagged sections need widening or thermal qualification before release.
- **Rails.** The lower bound shorts the sinks at declared burst. Distributed KCL splits the current by device and then by power pin, with ideal contacts and zero spreading resistance inside each filled polygon. The U9 switch pours and four shunt paths have separate sheet meshes. The 22-rail screen excludes plane spreading, series parts and ground return. Effective resistance divides the worst pad drop by declared burst. VSYS stresses U9.7 at 5.14 A, U5 at 2 A and U29.10 at 0.55 A simultaneously, totaling 7.69 A against a 7.20 A declared burst. U51 and U57 take 155 and 309 mA on 1V8_AON. The remaining 617 mA is shared across the active devices. J3 and the U7 VBUS monitor are voltage observers.
- **Bindings.** U6 has no 1.8 V supply input. R42 and R43 pull its I²C signals up to 1V8_AON. U4 receives switched sideband pull-ups via R_WAKE_PU and R_WDIS_PU. The VDD_BB_1V8_SW check covers U44, U52 and U54. VDD_MIC_1V8 measures the U14.6 → TP12.1 breakout at 40 mA against 2%. The jack is a functional destination.
- **Timing.** All 32 differential sections across seven buses pass the routing screen. The representative capture has 24/64 wired entries under the campaign convention. These comprise 16 DQ nets and eight DMI nets. All 24 match both legs of the associated strobe to within 15 ps. There are 48/64 uncaptured DQ signals, specifically DQ1–6 and DQ9–14 in each half-channel. ADR 0008 §3 #1 remains open. The coupling test credits only parallel same-layer overlap at a pitch of at most 0.4 mm and gap of at least 0.075 mm. Coordinates round to 0.1 µm, with at most 0.25 µm normal displacement permitted for parallel overlap. ADR 0008 §3 #5 requires a 10 ps spread across CLK/D0/D1 on each MIPI link. The camera lengths include both sides of U40. Different DRAM byte groups, independent USB2 links and USB-C TX/RX have no shared inter-pair budget.
- **Impedance.** A SciPy sparse 2D Laplace solve compares odd-mode charge in the board dielectric and in vacuum. It uses the eight-layer thicknesses and relative permittivities, 35 µm copper and ideal In1/In6 planes. The model omits actual plane slots, neighboring pours, roughness, solder mask and launch discontinuities. Confirm stack tolerances and coupon impedance with the fabricator.
- **Regulation and passives.** The divider sense trace terminates at the U1.J36 escape. The VCAP result covers the copper portion of the 20 mΩ ESR budget. Check capacitor ESR under bias and temperature. A dash indicates that no separate F.Cu test applies.

<!-- copper-begin -->
## Measured copper

PCB SHA-256 `8b8f20c9669200184353a2e6f085fefb5e369b76c94ae3d990761e7f74c384dd`. Maximum KCL residual 2.29e-11 A. The independent audit recorded 0 findings.

Measured `ee-verify-mcp eval` checked 22/22 rails and returned 0 errors.

### Filled-plane shunt paths

| Shunt | Source | Load A | PCB mΩ | With shunt mΩ | Total drop % |
| --- | --- | --- | --- | --- | --- |
| RS1 | U6.15, U6.16 | 7.2 | 5.227 | 7.227 | 1.369 |
| RS2 | U9.11 | 4.0 | 4.074 | 6.074 | 0.641 |
| RS3 | L_BUCK1.2 | 3.0 | 4.154 | 6.154 | 2.172 |
| RS4 | L_BUCK2.2 | 3.0 | 3.403 | 5.403 | 2.161 |

### Burst IR drop

| Rail | Shorted mΩ | Shorted % | Effective mΩ | Worst pad | Drop % | Limit % |
| --- | --- | --- | --- | --- | --- | --- |
| VBAT_PACK | 0.112 | 0.021 | 0.112 | U6.13 | 0.021 | 2.0 |
| VSYS_NVDC | 0.608 | 0.112 | 0.674 | U9.7 | 0.124 | 3.0 |
| 1V8_AON | 2.704 | 0.162 | 4.245 | U55.5 | 0.255 | 2.0 |
| VDD_LOGIC_0V75 | 0.836 | 0.290 | 0.872 | U1.W33 | 0.302 | 3.0 |
| VDD_CPU_BIG_0V85 | 0.668 | 0.236 | 0.677 | U1.M30 | 0.239 | 3.0 |
| VDD_DDR_VDD2_1V1 | 1.189 | 0.146 | 4.312 | U1.J18 | 0.529 | 3.0 |
| VDD_DDR_VDDQ_0V6 | 0.000 | 0.000 | 10.244 | U1.H14 | 1.024 | 3.0 |
| VDD_3V3_IO | 0.442 | 0.010 | 33.736 | U10.10 | 0.777 | 3.0 |
| VCC_BB_3V7 | 1.029 | 0.109 | 1.200 | U4.2 | 0.127 | 3.0 |
| VDD_WIFI_VBAT_3V7 | 7.000 | 0.104 | 7.000 | U25.22 | 0.104 | 2.0 |
| VDD_WIFI_VIO_1V8 | 34.615 | 0.087 | 293.074 | U34.16 | 0.733 | 2.0 |
| VDD_MIC_1V8 | 58.408 | 0.130 | 58.408 | TP12.1 | 0.130 | 2.0 |
| VDD_CAM_2V8_PRE | 0.000 | 0.000 | 0.000 | U15.1 | 0.000 | 3.0 |
| VDD_CAM_1V2_PRE | 1.675 | 0.043 | 1.677 | U16.1 | 0.043 | 3.0 |
| VDD_CAM_2V8 | 149.804 | 1.873 | 149.804 | J4.15 | 1.873 | 3.0 |
| VDD_CAM_1V2 | 2.489 | 0.062 | 2.489 | J4.17 | 0.062 | 3.0 |
| VDD_CAM_1V8 | 76.398 | 0.340 | 76.398 | J4.16 | 0.340 | 2.0 |
| VDD_GNSS_3V3 | 91.175 | 0.332 | 102.029 | U32.14 | 0.371 | 3.0 |
| VDD_BB_1V8_SW | 67.264 | 0.075 | 175.093 | U52.5 | 0.195 | 2.0 |
| VDD_USB3_PHY_1V8 | 334.258 | 1.486 | 334.258 | U1.H34 | 1.486 | 2.0 |
| VDD_USB3_PHY_0V85 | 6.467 | 0.118 | 6.467 | U1.J36 | 0.118 | 0.45 |
| VBUS_USB_C | 0.520 | 0.026 | 0.534 | U6.1 | 0.027 | 3.0 |

U51.1 and U51.2 drop 3.535 and 4.377 mV against 35 mV. U1.J36 post-sense resistance is 2.738 mΩ against 25 mΩ, or 0.411 mV at 150 mA.

### Passive PDN screen

| Rail | Peak mΩ | Frequency kHz | Target mΩ |
| --- | --- | --- | --- |
| VBAT_PACK | 0.112 | 10.000 | 78.571 |
| VSYS_NVDC | 0.673 | 10.000 | 83.958 |
| 1V8_AON | 4.239 | 10.000 | 49.954 |
| VDD_LOGIC_0V75 | 0.871 | 10.000 | 8.654 |
| VDD_CPU_BIG_0V85 | 0.677 | 10.000 | 8.500 |
| VDD_DDR_VDD2_1V1 | 4.306 | 10.000 | 24.444 |
| VDD_DDR_VDDQ_0V6 | 10.195 | 10.000 | 50.000 |
| VDD_3V3_IO | 32.495 | 10.000 | 130.263 |
| VCC_BB_3V7 | 1.199 | 10.000 | 47.375 |
| VDD_WIFI_VBAT_3V7 | 6.982 | 10.000 | 148.000 |
| VDD_WIFI_VIO_1V8 | 200.908 | 10.000 | 1200.000 |
| VDD_MIC_1V8 | 57.028 | 10.000 | 2250.000 |
| VDD_CAM_2V8_PRE | 0.001 | 10.000 | 237.288 |
| VDD_CAM_1V2_PRE | 1.677 | 10.000 | 116.505 |
| VDD_CAM_2V8 | 131.324 | 10.000 | 400.000 |
| VDD_CAM_1V2 | 2.489 | 10.000 | 200.000 |
| VDD_CAM_1V8 | 73.456 | 10.000 | 1125.000 |
| VDD_GNSS_3V3 | 95.447 | 10.000 | 1375.000 |
| VDD_BB_1V8_SW | 147.512 | 10.000 | 4500.000 |
| VDD_USB3_PHY_1V8 | 212.985 | 10.000 | 675.000 |
| VDD_USB3_PHY_0V85 | 6.453 | 10.000 | 109.466 |
| VBUS_USB_C | 0.533 | 10.000 | 60.000 |

### High-current paths

| Feed | Worst mΩ | Overloaded sections |
| --- | --- | --- |
| VBUS_USB_C | 0.534 | 0 |
| U6_SW | 2.048 | 0 |
| VSYS_NVDC | 0.339 | 0 |
| VBAT_PACK | 0.112 | 0 |

The 20 °C IPC-2221 burst screen flags **35 sections on 5 rails**. These are open pre-fab items. The [review list](ampacity-review.json) limits each exception by leg, physical section and current in mA. New, changed or undisclosed overloads fail the check. VSYS_NVDC_PRE has zero overloads and allows no exceptions. The ratio compares worst flagged current to the guide. A dash means none exceeded it.

### Ampacity across all 22 rails

| Rail | Flagged sections | Worst ratio | Required before fabrication |
| --- | --- | --- | --- |
| VBAT_PACK | 0 | — | — |
| VSYS_NVDC | 0 | — | — |
| 1V8_AON | 0 | — | — |
| VDD_LOGIC_0V75 | 4 | 1.42× | Revisit U1 current sharing after full power-ball capture and qualify filled laser vias. |
| VDD_CPU_BIG_0V85 | 5 | 1.31× | Qualify AP laser-via plating and sharing at CPU burst after supply completion. |
| VDD_DDR_VDD2_1V1 | 0 | — | — |
| VDD_DDR_VDDQ_0V6 | 0 | — | — |
| VDD_3V3_IO | 0 | — | — |
| VCC_BB_3V7 | 8 | 2.12× | Verify short modem peaks at the U4 escapes and add parallel barrels at RS2 or qualify the hot spot. |
| VDD_WIFI_VBAT_3V7 | 4 | 2.22× | Widen short In1 escapes and qualify U29 and Wi-Fi via sharing. |
| VDD_WIFI_VIO_1V8 | 0 | — | — |
| VDD_MIC_1V8 | 0 | — | — |
| VDD_CAM_2V8_PRE | 0 | — | — |
| VDD_CAM_1V2_PRE | 0 | — | — |
| VDD_CAM_2V8 | 14 | 1.41× | Widen U15 to J4 including the long In2 span or validate the full camera duty cycle thermally. |
| VDD_CAM_1V2 | 0 | — | — |
| VDD_CAM_1V8 | 0 | — | — |
| VDD_GNSS_3V3 | 0 | — | — |
| VDD_BB_1V8_SW | 0 | — | — |
| VDD_USB3_PHY_1V8 | 0 | — | — |
| VDD_USB3_PHY_0V85 | 0 | — | — |
| VBUS_USB_C | 0 | — | — |

### U5 fitted output banks vs RK806S-5 §3.3

| Position | Output net | Input µF | VCC to input cap mm | Fitted µF | Minimum µF |
| --- | --- | --- | --- | --- | --- |
| L_BUCK1 | VDD_CPU_BIG_0V85_PRE | 22 | 1.64 | 2 × 47 = 94 | 66 |
| L_BUCK2 | VDD_LOGIC_0V75_PRE | 22 | 2.44 | 2 × 47 = 94 | 66 |
| L_BUCK4 | VDD_3V3_IO | 22 | 2.33 | 2 × 47 = 94 | 66 |
| L_BUCK5 | VDD_CAM_2V8_PRE | 22 | 4.43 | 2 × 22 = 44 | 44 |
| L_BUCK6 | VDD_DDR_VDDQ_0V6 | 22 | 4.35 | 2 × 22 = 44 | 44 |
| L_BUCK8 | 1V8_AON | 22 | 4.12 | 2 × 22 = 44 | 44 |
| L_BUCK9 | VDD_DDR_VDD2_1V1 | 22 | 2.33 | 2 × 22 = 44 | 44 |

### U5 buck inductors

| Position | Load rail | Peak at nominal L (A) | Peak at −20% L (A) | Required Isat (A) | SW topology |
| --- | --- | --- | --- | --- | --- |
| L_BUCK1 | VDD_CPU_BIG_0V85 | 3.333465 | 3.416831 | 4.0 | connected |
| L_BUCK2 | VDD_LOGIC_0V75 | 2.902285 | 2.977856 | 4.0 | connected |
| L_BUCK4 | VDD_3V3_IO | 1.186701 | 1.293376 | 4.0 | connected |
| L_BUCK5 | VDD_CAM_2V8_PRE | 0.86634 | 0.994424 | 4.0 | connected |
| L_BUCK6 | VDD_DDR_VDDQ_0V6 | 0.851489 | 0.914362 | 4.0 | connected |
| L_BUCK8 | 1V8_AON | 1.603592 | 1.734239 | 4.0 | connected |
| L_BUCK9 | VDD_DDR_VDD2_1V1 | 1.752021 | 1.852526 | 4.0 | connected |

openEMS 0.37.0 coupon S11 -20.45 dB and nominal Z0 48.45 Ω. The following measurements use the actual board.

### L1 GCPW launches

| Port | F.Cu mm | Other layers mm | Widths mm | In1 antipad mm | Fence vias matched | Taper | Gap |
| --- | --- | --- | --- | --- | --- | --- | --- |
| J10 | 5.980 | 0.000 | 0.12 | 2.420 | 12 | pass | pass |
| J11 | 5.930 | 0.000 | 0.12 | 2.420 | 12 | pass | pass |

2D finite-difference impedance passes 32/32 sections across seven buses within ±10%. At w/h = 2 the zero-thickness microstrip gives 49.921 Ω against Hammerstad–Jensen 50.253 Ω (0.66% deviation, 3% limit).

### MIPI inter-pair spread

| Link | CLK/D0/D1 spread ps | Limit ps |
| --- | --- | --- |
| disp_dsi0 | 9.4084 | 10.0 |
| cam_csi0 | 5.0413 | 10.0 |

### 32 differential sections

| Bus | Positive leg | Skew ps | Uncoupled mm | Limit mm | Via pairing | Missing returns | Target Ω | 2D FD Ω |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| dram_lpddr4x_ch0 | DRAM_CH0_CK_P | 0.265 | 1.054 | 2.0 | pass | 0 | 80.0 | 79.8 |
| dram_lpddr4x_ch0 | DRAM_CH0_CK_t_B | 0.020 | 1.050 | 2.0 | pass | 0 | 80.0 | 79.8 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS0_P | 0.012 | 0.960 | 2.0 | pass | 0 | 80.0 | 80.4 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS0_t_B | 0.031 | 1.146 | 2.0 | pass | 0 | 80.0 | 79.8 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS1_P | 0.031 | 1.011 | 2.0 | pass | 0 | 80.0 | 79.9 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS1_t_B | 0.275 | 1.018 | 2.0 | pass | 0 | 80.0 | 79.8 |
| dram_lpddr4x_ch1 | DRAM_CH1_CK_P | 0.849 | 1.619 | 2.0 | pass | 0 | 80.0 | 79.9 |
| dram_lpddr4x_ch1 | DRAM_CH1_CK_t_B | 0.597 | 1.962 | 2.0 | pass | 0 | 80.0 | 79.8 |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS0_P | 0.090 | 1.540 | 2.0 | pass | 0 | 80.0 | 80.3 |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS0_t_B | 0.294 | 1.808 | 2.0 | pass | 0 | 80.0 | 80.4 |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS1_P | 0.254 | 1.827 | 2.0 | pass | 0 | 80.0 | 79.8 |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS1_t_B | 0.180 | 1.361 | 2.0 | pass | 0 | 80.0 | 79.8 |
| disp_dsi0 | DSI0_CLK_P | 0.371 | 1.497 | 1.5 | pass | 0 | 100.0 | 100.2 |
| disp_dsi0 | DSI0_D0_P | 0.441 | 1.355 | 1.5 | pass | 0 | 100.0 | 100.3 |
| disp_dsi0 | DSI0_D1_P | 0.185 | 1.408 | 1.5 | pass | 0 | 100.0 | 100.3, 100.4, 97.7 |
| cam_csi0 | CSI0_CLK_P | 0.000 | 0.941 | 1.5 | pass | 0 | 100.0 | 100.6 |
| cam_csi0 | AP_CSI0_CLK_P | 0.299 | 1.393 | 1.5 | pass | 0 | 100.0 | 100.2 |
| cam_csi0 | CSI0_D0_P | 0.000 | 1.189 | 1.5 | pass | 0 | 100.0 | 100.6 |
| cam_csi0 | AP_CSI0_D0_P | 0.043 | 1.044 | 1.5 | pass | 0 | 100.0 | 100.2 |
| cam_csi0 | CSI0_D1_P | 0.000 | 0.941 | 1.5 | pass | 0 | 100.0 | 100.6 |
| cam_csi0 | AP_CSI0_D1_P | 0.151 | 1.412 | 1.5 | pass | 0 | 100.0 | 99.2, 99.3 |
| bb_usb2 | BB_USB_DP | 0.001 | 1.257 | 3.0 | pass | 0 | 90.0 | 89.8 |
| bb_usb2 | AP_BB_USB_DP | 0.379 | 2.394 | 3.0 | pass | 0 | 90.0 | 89.9 |
| bb_usb2 | TYPEC0_USB20_OTG_DP | 0.124 | 2.383 | 3.0 | pass | 0 | 90.0 | 90.0, 93.7 |
| usbc_usb3 | USBC_TX_P | 0.016 | 0.942 | 1.0 | pass | 0 | 90.0 | 88.4, 93.7 |
| usbc_usb3 | USBC_RX_P | 0.687 | 0.964 | 1.0 | pass | 0 | 90.0 | 89.6, 89.8, 93.7 |
| bb_usb3 | BB_USB3_TX_P | 0.000 | 0.885 | 1.0 | pass | 0 | 90.0 | 93.1, 93.2 |
| bb_usb3 | USB30_SSTXP | 0.564 | 0.999 | 1.0 | pass | 0 | 90.0 | 89.5, 89.6 |
| bb_usb3 | M2_SS_TX_P | 0.001 | 0.985 | 1.0 | pass | 0 | 90.0 | 92.6 |
| bb_usb3 | BB_USB3_RX_P | 0.000 | 0.885 | 1.0 | pass | 0 | 90.0 | 93.1, 93.2 |
| bb_usb3 | USB30_SSRXP | 0.102 | 0.957 | 1.0 | pass | 0 | 90.0 | 90.0, 93.7 |
| bb_usb3 | M2_SS_RX_P | 0.001 | 0.985 | 1.0 | pass | 0 | 90.0 | 92.6 |

### Wired DRAM byte lanes

| Signal | Length mm | DQS pair mm | Worst skew ps | Limit ps |
| --- | --- | --- | --- | --- |
| DRAM_CH0_DQ0_A | 8.890 | 6.996 / 6.998 | 11.367 | 15 |
| DRAM_CH0_DQ7_A | 8.888 | 6.996 / 6.998 | 11.356 | 15 |
| DRAM_CH0_DMI0_A | 8.259 | 6.996 / 6.998 | 7.579 | 15 |
| DRAM_CH0_DQ8_A | 15.019 | 13.473 / 13.478 | 9.280 | 15 |
| DRAM_CH0_DQ15_A | 14.022 | 13.473 / 13.478 | 3.294 | 15 |
| DRAM_CH0_DMI1_A | 14.426 | 13.473 / 13.478 | 5.721 | 15 |
| DRAM_CH0_DQ0_B | 10.159 | 8.020 / 8.025 | 12.837 | 15 |
| DRAM_CH0_DQ7_B | 9.116 | 8.020 / 8.025 | 6.576 | 15 |
| DRAM_CH0_DMI0_B | 8.709 | 8.020 / 8.025 | 4.132 | 15 |
| DRAM_CH0_DQ8_B | 14.218 | 12.733 / 12.779 | 8.914 | 15 |
| DRAM_CH0_DQ15_B | 13.108 | 12.733 / 12.779 | 2.251 | 15 |
| DRAM_CH0_DMI1_B | 12.485 | 12.733 / 12.779 | 1.761 | 15 |
| DRAM_CH1_DQ0_A | 7.036 | 6.301 / 6.316 | 4.414 | 15 |
| DRAM_CH1_DQ7_A | 7.987 | 6.301 / 6.316 | 10.118 | 15 |
| DRAM_CH1_DMI0_A | 7.543 | 6.301 / 6.316 | 7.454 | 15 |
| DRAM_CH1_DQ8_A | 12.718 | 11.579 / 11.621 | 6.832 | 15 |
| DRAM_CH1_DQ15_A | 13.010 | 11.579 / 11.621 | 8.583 | 15 |
| DRAM_CH1_DMI1_A | 11.704 | 11.579 / 11.621 | 0.748 | 15 |
| DRAM_CH1_DQ0_B | 7.210 | 6.704 / 6.753 | 3.041 | 15 |
| DRAM_CH1_DQ7_B | 7.406 | 6.704 / 6.753 | 4.212 | 15 |
| DRAM_CH1_DMI0_B | 8.860 | 6.704 / 6.753 | 12.936 | 15 |
| DRAM_CH1_DQ8_B | 14.174 | 12.025 / 11.995 | 13.076 | 15 |
| DRAM_CH1_DQ15_B | 13.926 | 12.025 / 11.995 | 11.587 | 15 |
| DRAM_CH1_DMI1_B | 11.605 | 12.025 / 11.995 | 2.521 | 15 |

### Loop-critical passives

| Pad centers | Distance mm | Limit mm | Path mΩ | F.Cu mΩ |
| --- | --- | --- | --- | --- |
| U3.30-C_U3_VCAP.1 | 1.985 | 2.5 | 3.252 | 3.252 |
| U9.18-C_U9_VCC1.1 | 3.469 | 3.5 | 45.400 | 45.400 |
| U9.20-C_U9_BOOT1.1 | 1.771 | 3.5 | 7.253 | 7.253 |
| U9.18-C_U9_VCC2.1 | 2.706 | 3.5 | 20.008 | 20.008 |
| U9.19-C_U9_BOOT2.1 | 1.199 | 3.5 | 4.909 | 4.909 |
| U9.7-C_U9_IN1.1 | 2.717 | 4.5 | 1.395 | 16.750 |
| U9.7-C_U9_IN2.1 | 3.985 | 4.5 | 1.827 | 19.193 |
| U9.7-C_U9_IN_HF.1 | 3.287 | 3.5 | 1.729 | 18.553 |
| U9.11-C_BB_OUT1.1 | 4.269 | 4.5 | 2.772 | 38.252 |
| U9.11-C_BB_OUT2.1 | 4.194 | 4.5 | 2.701 | 68.011 |
| U9.11-C_BB_OUT3.1 | 4.348 | 4.5 | 3.131 | 103.381 |
| U9.15-R_COMP_U9.1 | 1.729 | 4.5 | 10.072 | 10.072 |
| U9.15-C_HF_U9.1 | 1.313 | 4.5 | 7.429 | 7.429 |
| U9.17-C_COMP_U9.2 | 1.241 | 4.5 | 0.486 | 4.356 |
| U9.14-R_FB_UP.2 | 4.448 | 4.5 | 37.127 | 37.127 |
| U9.14-R_FB_BT.1 | 2.550 | 4.5 | 23.321 | 23.321 |
| U6.23-C72.1 | 1.625 | 3.5 | 3.194 | — |
| U6.19-L4.1 | 3.157 | 4.0 | 2.048 | — |
| U6.20-L4.1 | 3.266 | 4.0 | 2.048 | — |
| U5.50-L_BUCK1.1 | 1.445 | 4.5 | 0.000 | — |
| U5.51-L_BUCK1.1 | 1.240 | 4.5 | 0.000 | — |
| U5.35-L_BUCK2.1 | 1.298 | 4.5 | 0.596 | — |
| U5.36-L_BUCK2.1 | 1.520 | 4.5 | 0.596 | — |
| U5.23-L_BUCK4.1 | 1.278 | 4.5 | 2.513 | — |
| U5.45-L_BUCK5.1 | 1.190 | 4.5 | 2.503 | — |
| U5.29-L_BUCK6.1 | 1.281 | 4.5 | 2.517 | — |
| U5.6-L_BUCK8.1 | 1.779 | 4.5 | 4.447 | — |
| U5.68-L_BUCK9.1 | 2.300 | 4.5 | 3.861 | — |
| U57.1-C_U57_IN.1 | 3.852 | 4.5 | 6.571 | — |
| U57.10-C_U57_OUT.1 | 2.275 | 3.5 | 15.684 | — |
| U57.9-R_U57_FB_UP.2 | 2.698 | 4.5 | 183.170 | — |
| U57.9-R_U57_FB_DN.1 | 3.681 | 4.5 | 193.528 | — |
| U51.10-C_U51_OUT.1 | 2.514 | 3.5 | 3.681 | — |
| U51.9-C_U51_FF.2 | 1.470 | 3.5 | 6.215 | — |
| U51.10-C_J36_100N.1 | 2.880 | 4.5 | 2.072 | — |
| U51.10-D6.2 | 4.306 | 4.5 | 2.072 | — |

U9 to L_BB courtyard gap 0.840 mm, permitted 0–1 mm. Limits are 5 mm pad separation, 5 mΩ per leg and 5 °C axial rise in the first 1 mm. The F.Cu flare must span ≥3 mm and the parallel inner pour ≥2 mm. Each pour and stitching bank must carry 5.14 A at 20 °C rise.

### L_BB switch pours

| Net | Edge gap mm | F.Cu mΩ | Neck mm | Neck width mm | Rise °C | Flare mm | F.Cu A | Inner | Inner mm | Inner A | Vias per bank | Bank A |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BB_SW1 | 4.839 | 0.815 | 0.525 | 1.150 | 0.025 | 4.175 | 6.295 | In3.Cu | 3.250 | 5.463 | 6/6 | 6.178/6.178 |
| BB_SW2 | 4.839 | 0.897 | 0.875 | 1.150 | 0.070 | 3.250 | 5.463 | In3.Cu | 3.250 | 5.463 | 6/6 | 6.178/6.178 |

<!-- copper-end -->

## Open gates

Local DFM and phone-orch lock evaluations pass with zero Layer 1 errors using the default PDN. The separate measured EE evaluation uses the maximum pad drop and effective copper resistance, with the verifier’s default decoupling network at 241 frequencies from 10 kHz to 10 MHz. It makes no claim about compensated phase margin. All six verifiers ran. The 125 orchestrator warnings comprise 122 single-source and three blob-policy warnings. Four disclosures include the ADR-0010 modem firmware allowed by exception and brcmfmac43455-sdio.bin allowed by tier. D17.1 compares all output bytes except phone-orch report durations.

[ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) requires blind human EE sign-off on Phase 4 Exit items #1–#5 and #9 plus Gate 1 leadership approval before ordering. Keep the four SoC A6 balls AM2, H1, B7 and A33 quarantined pending vendor disposition. The DRAM ODT_CA pins use separate pull-ups. Complete outstanding U1 supply and pad review. Phase 5 bench items #6–#8 remain open, including U9 stability and D6 direct 10 µs hard-short characterization. The simulated hard-short response is sensitivity evidence only.

Regenerate from the repository root with `python3 scripts/generate_phase4a_revb_stage_a.py --release-inputs` and `python3 scripts/extract_phase4a_revb_release_inputs.py`. Run `make phase4a-revb-check` for capture and self-tests. Run `make phase4a-revb-release-check` and `make phase4a-revb-release-self-test` to verify the binding and rejection of isolated failures. Passing these gates does not authorize fabrication.
