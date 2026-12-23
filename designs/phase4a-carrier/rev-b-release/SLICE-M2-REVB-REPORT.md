# M2 Wave 2c · Rev B release binding

**STOP. Rev B is blocked for fabrication and procurement.** Do not power or order this capture. All eight U5 buck inductors are missing. Neither RF launch implements the simulated coupon. Eight rails fail burst IR drop, U1.J36 misses its sense limit, all 32 differential sections exceed their uncoupled allowances, and the loop passives exceed their placement limits.

The final 0.3.0 locks dated 2026-12-23 bind the local verifier exports. The strict release gate also requires the solver proof to match the current Stage A audit. The integration-only `--allow-pending-solver-rebind` option permits that one digest mismatch while the solver owner refreshes the proof.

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

The [solver record](revb-solver-proofs.json) reports ngspice 42 passing 3/3 deck screens and openEMS 0.37.0 screening the 0.7–6 GHz launch coupon at −20.45 dB S11, 48.41–48.46 Ω Z0 and 0.163 dB insertion loss. Local rf-mcp replay exits 0. The solver hashes the Rev B PCB and reads its stackup. It simulates the ideal launch coupon. Both physical routes have zero L1 trace length. The LTE chain in intent describes the antenna requirement. The M.2 modem has no card-edge RF connection to J9. **Before fabrication, implement the tuned coupon at J10/J11** with 2.42 mm plane antipads, 0.95 mm L1 and 0.90 mm L8 round lands and a 0.54 mm taper. Use 0.120 mm L1 traces, 0.150 mm coplanar ground gaps and at least 12 stitched ground vias per launch. Verify the actual footprints and plane cutouts, then repeat layout and RF checks. The coupon alone cannot qualify the board launches.

## Why routing stopped

U9 pins 8 and 10 each sit between continuous 3.4 mm lands in the [RYQ footprint](../kicad-revb/Custom_Phase4a.pretty/TI_RYQ0021A.kicad_mod). See [TI SLVSH28A, p. 33](https://www.ti.com/lit/ds/symlink/tps552892.pdf#page=33). The flanking land centers are 1.04 mm apart. Subtract their half widths of 0.125 and 0.165 mm and the two 0.075 mm clearances. Each switch has at most 0.600 mm of F.Cu at each end. With no vias, even perfect use of both ends gives only 1.200 mm per leg. Moving the inductor cannot widen those exits. Centering L_BB at a 0.1 mm courtyard gap would bring both pad edges within 4.18 mm, so the distance rule itself is achievable.

At 35 µm copper and a 20 °C rise, the [IPC-2152 Figure 5-2 curve fit](https://www.smps.us/pcb-calculator.html) screens 1.200 mm at 3.108 A. The 5.14 A target needs 2.918 mm per leg before plane corrections. A synthetic two-ended sheet at 50, 25 and 12.5 µm mesh pitch gives the same 1.200 mm minimum cut. The existing IPC-2221 trace screen also limits two separate 0.600 mm branches to 4.480 A total, even assuming equal current division. Its sub-milliohm resistance illustrates why a low DC result alone cannot qualify this connection.

The same inductor current flows through both nearby switch legs. The [IPC parallel-conductor guidance](https://www.ipc.org/system/files/technical_resource/E7%26S22_03.pdf) calls for considering their heating together. The combined 10.28 A sizing case needs 9.931 mm before corrections, with 2.400 mm available. Even a favorable sensitivity case using 0.40 for plane proximity, 0.80 for thin copper and 0.96 for area, omitting thickness and FR4 penalties, needs 3.051 mm. See [Olson, pp. 5–7](https://blog.mbedded.ninja/pdfs/JackOlson-HowTo2152.pdf). These are trace-sizing screens. They do not predict a measured junction temperature or certify a short flared neck. Resolve the via-free constraint or qualify the local geometry with independent thermal evidence before rerouting.

## Measurement scope

- **U5.** SW1, SW2, SW4, SW5, SW6, SW7, SW8 and SW9 currently feed their rails directly. The table sizes eight candidate MWTC201610SR47MT inductors at 2.2 MHz, 4.5045 V maximum VSYS and 0.47 µH nominal. Peak current equals burst load plus half the ideal buck ripple. The largest peak is 3.333 A at nominal inductance and 3.417 A at −20%. The 4 A Isat requirement still needs bias and temperature qualification. Adding eight at the cached $0.0763 would add $0.6104 per board. The BOM and CPL describe the current capture.
- **Rails.** The lower bound shorts the sinks at declared burst. Distributed KCL splits the current by device and then by power pin, with ideal contacts and zero spreading resistance inside each filled polygon. The U9 switch-pour test uses a separate sheet mesh. Effective resistance divides the worst pad drop by declared burst. VSYS stresses U9.7 at 5.14 A, U5 at 2 A and U29.10 at 0.55 A simultaneously, totaling 7.69 A against a 7.20 A declared burst. U51 takes 155 mA on 1V8_AON. The remaining 617 mA is shared across the active devices. J3 and the U7 VBUS monitor are voltage observers.
- **Bindings.** U6 has no 1.8 V supply input. R42 and R43 pull its I²C signals up to 1V8_AON. U4 receives switched sideband pull-ups via R_WAKE_PU and R_WDIS_PU. The VDD_BB_1V8_SW check covers U44, U52 and U54. VDD_MIC_1V8 measures the U14.6 → TP12.1 breakout at 40 mA against 2%. The jack is a functional destination.
- **Timing.** The representative capture has 24/64 wired entries under the campaign convention. These comprise 16 DQ nets and eight DMI nets. There are 48/64 uncaptured DQ signals, specifically DQ1–6 and DQ9–14 in each half-channel. ADR 0008 §3 #1 remains open. Of the 24 wired entries, 19 miss the 15 ps DQS limit. The coupling test credits only parallel same-layer overlap at a pitch of at most 0.4 mm and gap of at least 0.075 mm.
- **Regulation and passives.** The U1.J36 feedback tap leaves about 195 mΩ of shared copper. The U3 VCAP path alone exceeds the complete 20 mΩ ESR budget. A dash in the passive table means no F.Cu-only result was established. Measured EE uses the extracted resistance. Its eleven phase-margin findings come from the verifier's analytical RLC defaults for unspecified parameters. The three live ngspice decks do not measure those loop margins.

<!-- copper-begin -->
## Measured copper

PCB SHA-256 `0e2a4cea1aa506ac09e67144793992768f95a7cbabf7f2c60a786e7b3bb892fb`. Maximum KCL residual 1.29e-11 A. The independent audit recorded 224 findings.

Measured `ee-verify-mcp eval` checked 22/22 rails and returned 25 errors. IR_DROP_EXCEEDED × 8, PDN_IMPEDANCE_EXCEEDED × 6, SPICE_INSTABILITY × 11

### Burst IR drop

| Rail | Shorted mΩ | Shorted % | Effective mΩ | Worst pad | Drop % | Limit % |
| --- | --- | --- | --- | --- | --- | --- |
| VBAT_PACK | 2.459 | 0.469 | 2.557 | U6.13 | 0.488 | 2.0 |
| VSYS_NVDC | 1.882 | 0.347 | 34.409 | U29.10 | 6.352 | 3.0 |
| 1V8_AON | 34.716 | 1.489 | 598.021 | U32.1 | 25.648 | 2.0 |
| VDD_LOGIC_0V75 | 0.987 | 0.342 | 1.050 | U1.W33 | 0.364 | 3.0 |
| VDD_CPU_BIG_0V85 | 0.734 | 0.259 | 0.741 | U1.M30 | 0.262 | 3.0 |
| VDD_DDR_VDD2_1V1 | 185.045 | 22.710 | 258.984 | U21.R1 | 31.784 | 3.0 |
| VDD_DDR_VDDQ_0V6 | 165.565 | 16.556 | 366.856 | U21.AA3 | 36.686 | 3.0 |
| VDD_3V3_IO | 123.611 | 2.847 | 346.822 | U19.5 | 7.987 | 3.0 |
| VCC_BB_3V7 | 1.252 | 0.132 | 1.400 | U4.72 | 0.148 | 3.0 |
| VDD_WIFI_VBAT_3V7 | 7.319 | 0.109 | 7.445 | U25.23 | 0.111 | 2.0 |
| VDD_WIFI_VIO_1V8 | 67.920 | 0.170 | 128.787 | U35.14 | 0.322 | 2.0 |
| VDD_MIC_1V8 | 51.804 | 0.115 | 51.804 | TP12.1 | 0.115 | 2.0 |
| VDD_CAM_2V8_PRE | 228.837 | 2.893 | 228.837 | U15.1 | 2.893 | 3.0 |
| VDD_CAM_1V2_PRE | 408.227 | 10.512 | 411.229 | U16.1 | 10.589 | 3.0 |
| VDD_CAM_2V8 | 114.587 | 1.432 | 114.587 | J4.15 | 1.432 | 3.0 |
| VDD_CAM_1V2 | 103.011 | 2.575 | 103.011 | J4.17 | 2.575 | 3.0 |
| VDD_CAM_1V8 | 74.455 | 0.331 | 74.455 | J4.16 | 0.331 | 2.0 |
| VDD_GNSS_3V3 | 90.637 | 0.330 | 207.808 | U32.14 | 0.756 | 3.0 |
| VDD_BB_1V8_SW | 30.862 | 0.034 | 43.799 | U54.5 | 0.049 | 2.0 |
| VDD_USB3_PHY_1V8 | 303.292 | 1.348 | 303.292 | U1.H34 | 1.348 | 2.0 |
| VDD_USB3_PHY_0V85 | 290.552 | 5.309 | 290.552 | U1.J36 | 5.309 | 0.45 |
| VBUS_USB_C | 45.647 | 2.282 | 324.809 | U6.1 | 16.240 | 3.0 |

U51.1 and U51.2 drop 447.207 and 446.348 mV against 35 mV. U1.J36 post-sense resistance is 194.997 mΩ against 25 mΩ, or 29.250 mV at 150 mA.

### High-current paths

| Feed | Worst mΩ | Overloaded sections |
| --- | --- | --- |
| VBUS_USB_C | 324.809 | 52 |
| U6_SW | 53.862 | 17 |
| BB_SW1 | 9.156 | 12 |
| BB_SW2 | 6.893 | 15 |
| VSYS_NVDC | 1.322 | 15 |
| VBAT_PACK | 5.005 | 12 |

### U5 buck inductors

| Position | Load rail | Peak at nominal L (A) | Peak at −20% L (A) | Required Isat (A) | SW topology |
| --- | --- | --- | --- | --- | --- |
| L_BUCK1 | VDD_CPU_BIG_0V85 | 3.333465 | 3.416831 | 4.0 | FAIL |
| L_BUCK2 | VDD_LOGIC_0V75 | 2.902285 | 2.977856 | 4.0 | FAIL |
| L_BUCK4 | VDD_3V3_IO | 1.186701 | 1.293376 | 4.0 | FAIL |
| L_BUCK5 | VDD_DDR_VDD2_1V1 | 1.752021 | 1.852526 | 4.0 | FAIL |
| L_BUCK6 | VDD_CAM_2V8_PRE | 0.86634 | 0.994424 | 4.0 | FAIL |
| L_BUCK7 | VDD_DDR_VDDQ_0V6 | 0.851489 | 0.914362 | 4.0 | FAIL |
| L_BUCK8 | 1V8_AON | 1.294592 | 1.425239 | 4.0 | FAIL |
| L_BUCK9 | VDD_CAM_1V2_PRE | 0.734686 | 0.841108 | 4.0 | FAIL |

openEMS 0.37.0 coupon S11 -20.45 dB and nominal Z0 48.45 Ω. The following measurements use the actual board.

### L1 GCPW launches

| Port | F.Cu mm | Other layers mm | Widths mm | In1 antipad mm | Fence vias matched | Taper | Gap |
| --- | --- | --- | --- | --- | --- | --- | --- |
| J10 | 0.000 | 14.026 | 0.075, 0.08 | 0.850 | 0 | FAIL | FAIL |
| J11 | 0.000 | 22.435 | 0.075, 0.08 | 0.850 | 0 | FAIL | FAIL |

### 32 differential sections

| Bus | Positive leg | Skew ps | Uncoupled mm | Limit mm | Via pairing | Missing returns | Target Ω | Estimated Ω |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| dram_lpddr4x_ch0 | DRAM_CH0_CK_P | 0.244 | 7.375 | 2.0 | FAIL | 9 | 80.0 | 103.9, 113.7 |
| dram_lpddr4x_ch0 | DRAM_CH0_CK_t_B | 0.447 | 13.569 | 2.0 | FAIL | 9 | 80.0 | no coupling |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS0_P | 0.412 | 12.281 | 2.0 | FAIL | 11 | 80.0 | 113.7 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS0_t_B | 0.514 | 25.867 | 2.0 | FAIL | 7 | 80.0 | 113.7 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS1_P | 0.539 | 20.697 | 2.0 | FAIL | 11 | 80.0 | 113.7 |
| dram_lpddr4x_ch0 | DRAM_CH0_DQS1_t_B | 0.854 | 16.907 | 2.0 | FAIL | 10 | 80.0 | 129.5 |
| dram_lpddr4x_ch1 | DRAM_CH1_CK_P | 0.908 | 24.074 | 2.0 | FAIL | 9 | 80.0 | 129.5, 151.1 |
| dram_lpddr4x_ch1 | DRAM_CH1_CK_t_B | 0.403 | 31.270 | 2.0 | FAIL | 10 | 80.0 | no coupling |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS0_P | 0.513 | 6.187 | 2.0 | FAIL | 8 | 80.0 | 129.5, 151.1 |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS0_t_B | 0.786 | 16.631 | 2.0 | FAIL | 10 | 80.0 | no coupling |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS1_P | 0.000 | 25.867 | 2.0 | FAIL | 7 | 80.0 | 129.5, 151.1 |
| dram_lpddr4x_ch1 | DRAM_CH1_DQS1_t_B | 0.636 | 22.551 | 2.0 | FAIL | 14 | 80.0 | 113.7, 151.1 |
| disp_dsi0 | DSI0_CLK_P | 0.000 | 55.809 | 1.5 | FAIL | 13 | 100.0 | 103.9, 113.7 |
| disp_dsi0 | DSI0_D0_P | 0.861 | 73.872 | 1.5 | FAIL | 15 | 100.0 | no coupling |
| disp_dsi0 | DSI0_D1_P | 0.663 | 75.067 | 1.5 | FAIL | 12 | 100.0 | no coupling |
| cam_csi0 | CSI0_CLK_P | 0.710 | 16.297 | 1.5 | FAIL | 11 | 100.0 | 113.7 |
| cam_csi0 | AP_CSI0_CLK_P | 0.749 | 62.449 | 1.5 | FAIL | 11 | 100.0 | no coupling |
| cam_csi0 | CSI0_D0_P | 0.205 | 7.073 | 1.5 | pass | 8 | 100.0 | 129.5, 151.1 |
| cam_csi0 | AP_CSI0_D0_P | 0.618 | 55.488 | 1.5 | FAIL | 13 | 100.0 | 151.1 |
| cam_csi0 | CSI0_D1_P | 0.871 | 10.031 | 1.5 | FAIL | 11 | 100.0 | 103.9, 113.7, 129.5, 151.1 |
| cam_csi0 | AP_CSI0_D1_P | 0.574 | 62.940 | 1.5 | FAIL | 12 | 100.0 | no coupling |
| bb_usb2 | BB_USB_DP | 0.465 | 57.716 | 3.0 | FAIL | 8 | 90.0 | no coupling |
| bb_usb2 | AP_BB_USB_DP | 0.034 | 42.829 | 3.0 | FAIL | 9 | 90.0 | 103.9, 113.7 |
| bb_usb2 | TYPEC0_USB20_OTG_DP | 0.554 | 54.228 | 3.0 | FAIL | 16 | 90.0 | 151.1 |
| usbc_usb3 | USBC_TX_P | 0.318 | 42.254 | 1.0 | FAIL | 11 | 90.0 | 129.5, 151.1 |
| usbc_usb3 | USBC_RX_P | 0.062 | 46.903 | 1.0 | FAIL | 15 | 90.0 | 151.1 |
| bb_usb3 | BB_USB3_TX_P | 0.875 | 30.402 | 1.0 | FAIL | 9 | 90.0 | no coupling |
| bb_usb3 | USB30_SSTXP | 0.682 | 35.854 | 1.0 | FAIL | 8 | 90.0 | no coupling |
| bb_usb3 | M2_SS_TX_P | 0.353 | 64.553 | 1.0 | FAIL | 10 | 90.0 | 151.1 |
| bb_usb3 | BB_USB3_RX_P | 0.279 | 44.340 | 1.0 | FAIL | 9 | 90.0 | 113.7, 129.5, 151.1 |
| bb_usb3 | USB30_SSRXP | 0.861 | 10.419 | 1.0 | FAIL | 6 | 90.0 | 103.9, 113.7 |
| bb_usb3 | M2_SS_RX_P | 0.569 | 13.996 | 1.0 | FAIL | 7 | 90.0 | no coupling |

### Wired DRAM byte lanes

| Signal | Length mm | DQS pair mm | Worst skew ps | Limit ps |
| --- | --- | --- | --- | --- |
| DRAM_CH0_DQ0_A | 49.782 | 21.813 / 21.881 | 167.813 | 15 |
| DRAM_CH0_DQ7_A | 38.052 | 21.813 / 21.881 | 97.436 | 15 |
| DRAM_CH0_DMI0_A | 22.987 | 21.813 / 21.881 | 7.046 | 15 |
| DRAM_CH0_DQ8_A | 24.587 | 20.767 / 20.857 | 22.920 | 15 |
| DRAM_CH0_DQ15_A | 28.587 | 20.767 / 20.857 | 46.920 | 15 |
| DRAM_CH0_DMI1_A | 17.805 | 20.767 / 20.857 | 18.312 | 15 |
| DRAM_CH0_DQ0_B | 24.942 | 26.741 / 26.827 | 11.308 | 15 |
| DRAM_CH0_DQ7_B | 22.702 | 26.741 / 26.827 | 24.748 | 15 |
| DRAM_CH0_DMI0_B | 41.973 | 26.741 / 26.827 | 91.387 | 15 |
| DRAM_CH0_DQ8_B | 21.102 | 16.925 / 17.067 | 25.066 | 15 |
| DRAM_CH0_DQ15_B | 37.262 | 16.925 / 17.067 | 122.026 | 15 |
| DRAM_CH0_DMI1_B | 43.253 | 16.925 / 17.067 | 157.967 | 15 |
| DRAM_CH1_DQ0_A | 25.645 | 25.142 / 25.227 | 3.020 | 15 |
| DRAM_CH1_DQ7_A | 25.140 | 25.142 / 25.227 | 0.524 | 15 |
| DRAM_CH1_DMI0_A | 54.206 | 25.142 / 25.227 | 174.386 | 15 |
| DRAM_CH1_DQ8_A | 36.980 | 33.547 / 33.547 | 20.596 | 15 |
| DRAM_CH1_DQ15_A | 42.254 | 33.547 / 33.547 | 52.242 | 15 |
| DRAM_CH1_DMI1_A | 35.646 | 33.547 / 33.547 | 12.593 | 15 |
| DRAM_CH1_DQ0_B | 29.387 | 16.631 / 16.500 | 77.324 | 15 |
| DRAM_CH1_DQ7_B | 76.452 | 16.631 / 16.500 | 359.713 | 15 |
| DRAM_CH1_DMI0_B | 27.627 | 16.631 / 16.500 | 66.764 | 15 |
| DRAM_CH1_DQ8_B | 35.426 | 23.831 / 23.725 | 70.210 | 15 |
| DRAM_CH1_DQ15_B | 27.978 | 23.831 / 23.725 | 25.518 | 15 |
| DRAM_CH1_DMI1_B | 37.165 | 23.831 / 23.725 | 80.641 | 15 |

### Loop-critical passives

| Pad centers | Distance mm | Limit mm | Path mΩ | F.Cu mΩ |
| --- | --- | --- | --- | --- |
| U3.30-C_U3_VCAP.1 | 15.152 | 2.5 | 130.158 | — |
| U9.18-C_U9_VCC1.1 | 18.901 | 3.5 | 231.192 | — |
| U9.20-C_U9_BOOT1.1 | 16.434 | 3.5 | 120.999 | — |
| U9.18-C_U9_VCC2.1 | 15.854 | 3.5 | 115.855 | — |
| U9.19-C_U9_BOOT2.1 | 17.011 | 3.5 | 141.987 | — |
| U9.7-C_U9_IN1.1 | 16.639 | 4.5 | 4.096 | — |
| U9.7-C_U9_IN2.1 | 18.384 | 4.5 | 4.055 | — |
| U9.7-C_U9_IN_HF.1 | 15.643 | 3.5 | 76.713 | — |
| U9.11-C_BB_OUT1.1 | 8.081 | 4.5 | 49.321 | — |
| U9.11-C_BB_OUT2.1 | 11.058 | 4.5 | 72.059 | — |
| U9.11-C_BB_OUT3.1 | 13.666 | 4.5 | 119.422 | — |
| U9.15-R_COMP_U9.1 | 12.333 | 4.5 | 114.390 | — |
| U9.15-C_HF_U9.1 | 21.855 | 4.5 | 270.078 | — |
| U9.17-C_COMP_U9.2 | 9.514 | 4.5 | 0.547 | — |
| U9.14-R_FB_UP.2 | 13.659 | 4.5 | 132.645 | — |
| U9.14-R_FB_BT.1 | 11.975 | 4.5 | 88.025 | — |
| U6.23-C72.1 | 7.871 | 3.5 | 82.886 | — |
| U6.19-L4.1 | 5.660 | 4.0 | 54.864 | — |
| U6.20-L4.1 | 5.974 | 4.0 | 62.053 | — |
| U51.10-C_U51_OUT.1 | 4.087 | 3.5 | 48.898 | — |
| U51.9-C_U51_FF.2 | 10.688 | 3.5 | 100.994 | — |
| U51.10-C_J36_100N.1 | 8.675 | 4.5 | 121.149 | — |
| U51.10-D6.2 | 7.826 | 4.5 | 244.243 | — |

U9 to L_BB courtyard gap 1.000 mm, permitted 0–1 mm. The switch legs require an uninterrupted F.Cu pour with zero vias, ≤5 mm land separation, ≤5 mΩ and ≥5.14 A at 20 °C rise.

### L_BB switch pours

| Net | Edge gap mm | Vias | Pour mΩ | Pour rating A | Two-end bound A |
| --- | --- | --- | --- | --- | --- |
| BB_SW1 | 6.786 | 9 | absent | absent | 3.108 |
| BB_SW2 | 4.550 | 8 | absent | absent | 3.108 |

<!-- copper-end -->

## Open gates

Local DFM and phone-orch lock evaluations pass with zero Layer 1 errors using the default PDN. The measured EE evaluation above blocks release. All six verifiers ran. The 124 orchestrator warnings comprise 121 single-source and three blob-policy warnings. Four disclosures include the ADR-0010 modem firmware allowed by exception and brcmfmac43455-sdio.bin allowed by tier. D17.1 compares all output bytes except phone-orch report durations.

[ADR 0008 §3](../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) requires blind human EE sign-off on Phase 4 Exit items #1–#5 and #9 plus Gate 1 leadership approval before ordering. Keep the four SoC A6 balls AM2, H1, B7 and A33 quarantined pending vendor disposition. The DRAM ODT_CA pins use separate pull-ups. Complete outstanding U1 supply and pad review. Phase 5 bench items #6–#8 remain open, including U9 stability and D6 direct 10 µs hard-short characterization. The simulated hard-short response is sensitivity evidence only.

Regenerate from the repository root with `python3 scripts/generate_phase4a_revb_stage_a.py --release-inputs` and `python3 scripts/extract_phase4a_revb_release_inputs.py`. Run `make phase4a-revb-check` for capture and self-tests. The strict `make phase4a-revb-release-check` and `make phase4a-revb-release-self-test` must reject this board until the measured failures are closed.
