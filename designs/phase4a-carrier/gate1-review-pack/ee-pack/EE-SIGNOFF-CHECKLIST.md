# Phase 4 Exit / Gate 1 — Blind Human EE Pre-Fab Sign-Off Checklist

- **Project / Board:** `openphone-v1-phase4a` (`openphone-v1-phase4a-carrier`, Rev `rev-a.2`)
- **Governance Basis:** [ADR 0008 §3](../../../../docs/adr/0008-phase4a-8l-hdi-stackup-and-release-gate.md) — **Phase 4 Exit / Gate 1 Pre-Fab (`#1–#5, #9`)** blocks copper fabrication & PCBA purchase orders. **Phase 5 Bench Qualification (`#6–#8`)** is strictly separated below and gates post-PCBA bring-up sign-off.
- **Automated Layer 1–3 Baseline:** KiCad 9.0.9 ERC `0/0`, DRC `0/0` (`0` unconnected, `0` parity), `dfm-compliance-mcp` `0` L1 errors, `phone-orch` `6/6` native verifiers PASS, 2D-FD-mesh Kirchhoff `G*V=I` DC-IR (`schema_version=0.3.0`) PASS, `v2-verify-4a4-r4` PASS (`23/23` findings closed).
- **Track A Live Supply Refresh (`#9`):** Loaded ([`live-supply-refresh.json`](live-supply-refresh.json) / [`live-supply-refresh.md`](live-supply-refresh.md), `2026-12-22T04:19:13Z`: `11/15` DigiKey v4 live in stock, `4` LCSC-only checkout verify; Mouser API key rejected — rotate before dual-Western PO quoting)
- **Track A Remote Solver Proofs:** Loaded ([`remote-solver-proofs.json`](remote-solver-proofs.json), `2026-12-22T04:20:56Z`: `3/3` carrier-fixture backends PASS [`ElmerSolver, dtc+qemu+renode, ngspice`]; `openEMS` liveness on reference sample [expected exit `3`, not a carrier RF proof])

> **HARD GATE RULE:** Items **`#1`–`#5`** MUST remain **`[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF`** until an independent human electrical engineer reviews the schematic PDF, assembly/copper PDFs, 3D renders, BOM/iBOM, and `U1` ballmap audit table and signs below.

## 1. Gate 1 Pre-Fab Sign-Off Matrix (`ADR 0008 §3 #1–#5, #9`)

| Gate Item | Status | Summary of Required Blind-EE Verification | Reviewer Name | Date | Signature / Initials |
| :--- | :--- | :--- | :---: | :---: | :---: |
| **`#1`** Full `1,253`-ball `RK3588S` BSDL & Alternate-Mux Sign-Off (`FU-009`) | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Verify all **`26`** `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` alternate-mux balls (Section 2A) + full `170`-ball wired audit (Section 2B) against official Rockchip `RK3588S` BSDL/pinmux tables; verify `AN37`/`AN38` = `GND` (`VSS`) and `RK3588S2` permanently blocked. | `________________` | `____-__-__` | `________` |
| **`#2`** Full Support Passives & Per-Rail Decoupling Completion | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Review Rev B delta (`FU-016`: `U6` `10 µF` `BAT`, `20 µF` `SYS`, `4.7 µF` `REGN` bypass caps; note JEITA divider `R35` `5.23 kΩ` / `R36` `30.1 kΩ` to `J12` is **already populated** in Rev A.2), `RK806S-5` (`U5`) `BUCK1`–`BUCK10` inductors/output banks, `U1` per-ball decoupling matrix, and `50 Ω` RF matching pads (`J9`–`J11`). | `________________` | `____-__-__` | `________` |
| **`#3`** Solid Copper Planes, Return-Path Stitching & EMI Shield Grounding | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Inspect `pcb/openphone-v1-phase4a-copper-layers.pdf`: unbroken `In1.Cu` (`13,806.27 mm²`) / `In6.Cu` (`13,969.31 mm²`) GND planes, `<= 2.0 mm` shield perimeter stitching vias, `rf_keepout_{lte,wifi,gnss}` (`y ∈ [58.0, 66.0] mm`) clearance, and `In3.Cu`/`In4.Cu` shielding (`FU-018`). | `________________` | `____-__-__` | `________` |
| **`#4`** Kelvin 4-Wire Sensing & `U30` `100 ns` I²C Hold-Time Compliance | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Inspect `RS1`–`RS4` symmetric `F.Cu` `0.15 mm` Kelvin sense pairs (`ΔL <= 1.10 mm`, Section 5) and confirm Zephyr `ec_i2c1` driver enforces TI `>= 100 ns` address-MSB hold time on `U30` (`0x4a`, `A0 = SDA`). | `________________` | `____-__-__` | `________` |
| **`#5`** High-Speed Impedance & Length-Matching Sign-Off | `[ ] OPEN — AWAITING BLIND HUMAN EE SIGN-OFF` | Verify `8L 1+N+1` stackup impedance targets (Section 4) and intra-/inter-pair skew budgets across dual-channel LPDDR4X (`U21`/`U22`, `80 Ω`/`40 Ω`, `<= 15 ps`), MIPI CSI-2/DSI (`100 Ω`, `<= 10 ps`), USB 3.2/USB2 (`90 Ω`, `<= 5 ps`), and `50 Ω` GCPW SMA launches (`J9`–`J11`, `FU-016`). | `________________` | `____-__-__` | `________` |
| **`#9`** Live Distributor PO Stock & Pricing Refresh | `[ ] OPEN — LIVE REFRESH LOADED (`2026-12-22T04:19:13Z`: `11/15` DigiKey live, `4` LCSC-only), AWAITING FINAL PRE-PO SIGN-OFF` | Confirm live stock & single-unit `BULK`/`TRAY` checkout for `STOCK_CLIFF` SKUs (`U1` `C7422743`, `U2` `MIKROE-6559`, `U21`/`U22` `C19192462`, `U23` `C49284704`) and `U3`/`U4` before releasing POs. | `________________` | `____-__-__` | `________` |

### Final Fabrication Release Disposition

- **Lead Blind EE Reviewer:** `________________________________________`
- **Engineering License / Affiliation:** `_______________________________`
- **Review Date:** `____-__-__`
- **Signature:** `_____________________________________________________`
- **Disposition:** `[ ] APPROVED FOR REV A.2 FAB`  `[ ] APPROVED WITH REV B DELTA (Section 3)`  `[ ] REJECTED — HOLD FAB`

---

## 2. `U1` (`RK3588S`) Ballmap & `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` Audit (`FU-009`)

- **Pinned Manufacturer Ballmap:** `designs/phase4a-carrier/rev-a-release/rk3588s-ballmap-rev1.1.json` (Rockchip `RK3588S` Datasheet Rev 1.1 §2.4, `datasheet_sha256=349512664de053b23d5fd1c6c30e5bd2643107f2f4f7b8dfe29ae5ef32021e44`)
- **Exact `1,253`-Ball Package Breakdown (`FCCSP-1253L`, `17 × 17 mm`, `0.40 mm` pitch):** `ground=666`, `power=184`, `signal=402`, `nc=1` (`0` nonexistent balls, `0` signals placed on ground/power balls).
- **Wired `U1` Pins in `netlist-spec.json` (`170` total wired balls):**
  - **`PRELIMINARY_PINOUT_PENDING_FULL_BSDL`:** **`26`** alternate-mux signal balls *(mandatory Gate 1 `#1` BSDL review — Table 2A)*
  - **`REV11_TABLE21_VERIFIED`:** **`123`** balls (`112` signal + `11` power directly matched to Rev 1.1 Table 2-1)
  - **`TRUTH_VERIFIED`:** **`19`** balls (`13` signal + `5` power + `1` ground `A1`)
  - **`TRUTH_VERIFIED_FU009_GUARD`:** **`2`** balls (`AN37` = `VSS_498` → `GND`, `AN38` = `VSS_499` → `GND`)

> **`FU-009` PERMANENT SILICON BLOCK VERIFIED:** Ball **`AN37`** (`VSS_498`) = **`GND`** and ball **`AN38`** (`VSS_499`) = **`GND`** are explicitly locked and guarded. **`RK3588S2` is PERMANENTLY BLOCKED** in BOM/PCBA sourcing (`AN37`/`AN38` are repurposed as `MIPI_CSI0_CLK1P/N` on `RK3588S2` and would dead-short MIPI clock rails to `GND`).

### 2A. Priority Gate 1 Audit — All `26` `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` Alternate-Mux Balls

| # | Ball | Rev 1.1 Datasheet Name | Assigned Net | Status | EE Check |
| :---: | :---: | :--- | :--- | :--- | :---: |
| 1 | **`A33`** | `DDR_CH1_A6_D` | `DRAM_CH1_ODT_CA_B` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 2 | **`B7`** | `DDR_CH1_A6_C` | `DRAM_CH1_ODT_CA_A` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 3 | **`D38`** | `VOP_POST_EMPTY/I2C4_SDA_M3/UART6_RTSN_M1/PWM0_M2/SPI4_CLK_M2/GPIO1_A2_d` | `AP_BT_UART_RTS_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 4 | **`G40`** | `PCIE20X1_1_CLKREQN_M2/DP0_HPDIN_M2/I2C2_SDA_M4/UART6_RX_M1/SPI4_MISO_M2/GPIO1_A0_d` | `AP_BT_UART_RX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 5 | **`H1`** | `DDR_CH0_A6_B` | `DRAM_CH0_ODT_CA_B` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 6 | **`L39`** | `I2C4_SCL_M3/UART6_CTSN_M1/PWM1_M2/SPI4_CS0_M2/GPIO1_A3_d` | `AP_BT_UART_CTS_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 7 | **`L40`** | `PCIE20X1_1_WAKEN_M2/I2C2_SCL_M4/UART6_TX_M1/SPI4_MOSI_M2/GPIO1_A1_d` | `AP_BT_UART_TX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 8 | **`P40`** | `I2S0_SDO3/I2S0_SDI2/PDM0_SDI2_M0/I2C1_SCL_M4/UART4_TX_M0/PWM0_M1/SPI1_CLK_M2/GPIO1_D2_d` | `NOR_SPI_CLK` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 9 | **`R39`** | `I2S0_SDI1/PDM0_SDI3_M0/I2C1_SDA_M4/UART4_RX_M0/PWM1_M1/SPI1_CS0_M2/GPIO1_D3_d` | `NOR_SPI_CS_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 10 | **`U37`** | `I2S0_SDO1/I2C7_SCL_M0/UART6_TX_M2/SPI1_MISO_M2/GPIO1_D0_d` | `NOR_SPI_IO1` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 11 | **`U38`** | `I2S0_SDO2/I2S0_SDI3/PDM0_SDI1_M0/I2C7_SDA_M0/UART6_RX_M2/SPI1_MOSI_M2/GPIO1_D1_d` | `NOR_SPI_IO0` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 12 | **`AG37`** | `LITCPU_AVS/SPI3_CLK_M2/GPIO0_D3_u` | `AP_WL_REG_ON` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 13 | **`AG38`** | `I2S1_SDI0_M1/GPU_AVS/UART0_TX_M0/I2C4_SCL_M2/PWM4_M0/GPIO0_C5_u` | `AP_GNSS_UART_TX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 14 | **`AH39`** | `I2S1_MCLK_M1/JTAG_TCK_M2/I2C1_SCL_M0/UART2_TX_M0/PCIE20X1_1_CLKREQN_M0/GPIO0_B5_d` | `AP_CAM_I2C_SCL` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 15 | **`AH40`** | `I2S1_SCLK_TX_M1/JTAG_TMS_M2/I2C1_SDA_M0/UART2_RX_M0/PCIE20X1_1_WAKEN_M0/GPIO0_B6_d` | `AP_CAM_I2C_SDA` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 16 | **`AL38`** | `I2S1_LRCK_RX_M1/PDM0_CLK1_M1/PWM2_M0/UART0_RX_M0/I2C4_SDA_M2/DP0_HPDIN_M1/GPIO0_C4_d` | `AP_GNSS_UART_RX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 17 | **`AM2`** | `DDR_CH0_A6_A` | `DRAM_CH0_ODT_CA_A` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 18 | **`AR37`** | `GMAC1_TXD3/SDIO_D1_M1/I2S3_SCLK/AUDDSM_LN/FSPI_D2_M2/I2C6_SCL_M4/PWM11_IR_M0/SPI4_MOSI_M1/GPIO3_A1_u` | `AP_WIFI_SDIO_D1` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 19 | **`AR38`** | `GMAC1_TXD2/SDIO_D0_M1/I2S3_MCLK/FSPI_D0_M2/I2C6_SDA_M4/PWM10_M0/SPI4_MISO_M1/GPIO3_A0_u` | `AP_WIFI_SDIO_D0` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 20 | **`AT38`** | `GMAC1_RXD2/SDIO_D2_M1/I2S3_LRCK/AUDDSM_LP/FSPI_D2_M2/UART8_TX_M1/SPI4_CLK_M1/GPIO3_A2_u` | `AP_WIFI_SDIO_D2` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 21 | **`AT39`** | `GMAC1_TXCLK/SDIO_CMD_M1/I2S3_SDI/AUDDSM_RP/UART8_RTSN_M1/SPI4_CS1_M1/GPIO3_A4_d` | `AP_WIFI_SDIO_CMD` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 22 | **`AT40`** | `GMAC1_RXD3/SDIO_D3_M1/I2S3_SDO/AUDDSM_RN/FSPI_D3_M2/UART8_RX_M1/SPI4_CS0_M1/GPIO3_A3_u` | `AP_WIFI_SDIO_D3` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 23 | **`AU23`** | `BT1120_D11/UART9_RX_M1/PWM12_M1/SPI3_MISO_M1/GPIO4_B5_d` | `AP_GNSS_1PPS` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 24 | **`AV22`** | `BT1120_D13/PCIE20X1_2_CLKREQN_M1/HDMI_TX0_SCL_M0/I2C5_SDA_M1/SPI3_CLK_M1/GPIO4_B7_u` | `AP_BT_REG_ON` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 25 | **`AV38`** | `GMAC1_RXCLK/SDIO_CLK_M1/MIPI_CAMERA0_CLK_M1/FSPI_CLK_M2/I2C4_SDA_M0/UART8_CTSN_M1/GPIO3_A5_d` | `AP_WIFI_SDIO_CLK` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |
| 26 | **`AW22`** | `BT1120_D12/SATA0_ACT_LED_M0/I2C5_SCL_M1/PWM13_M1/SPI3_MOSI_M1/GPIO4_B6_d` | `AP_GNSS_RESET_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` | `[ ]` |

### 2B. Complete Wired `U1` (`RK3588S`) Ball Audit Table (All `170` Wired Balls: `26` Preliminary + `123` Rev 1.1 Verified + `19` Truth Verified + `2` `FU-009` Guard)

| # | Ball | Rev 1.1 Datasheet Name | Class | Assigned Net | Status |
| :---: | :---: | :--- | :---: | :--- | :--- |
| 1 | `A1` | `VSS_1` | `ground` | `GND` | `TRUTH_VERIFIED` |
| 2 | `A3` | `DDR_CH1_DQS1P_C` | `signal` | `DRAM_CH1_DQS1_P` | `REV11_TABLE21_VERIFIED` |
| 3 | `A4` | `DDR_CH1_DQS1N_C` | `signal` | `DRAM_CH1_DQS1_N` | `REV11_TABLE21_VERIFIED` |
| 4 | `A7` | `DDR_CH1_A3_C` | `signal` | `DRAM_CH1_CA3_A` | `REV11_TABLE21_VERIFIED` |
| 5 | `A9` | `DDR_CH1_DQS0P_C` | `signal` | `DRAM_CH1_DQS0_P` | `REV11_TABLE21_VERIFIED` |
| 6 | `A10` | `DDR_CH1_A4_C` | `signal` | `DRAM_CH1_CA4_A` | `REV11_TABLE21_VERIFIED` |
| 7 | `A15` | `DDR_CH1_A5_C` | `signal` | `DRAM_CH1_CA5_A` | `REV11_TABLE21_VERIFIED` |
| 8 | `A18` | `DDR_CH1_LP4/4X_CKE0/LP5_CS0_C` | `signal` | `DRAM_CH1_CKE0_A` | `REV11_TABLE21_VERIFIED` |
| 9 | `A21` | `DDR_CH1_A1_C` | `signal` | `DRAM_CH1_CA1_A` | `REV11_TABLE21_VERIFIED` |
| 10 | `A24` | `DDR_CH1_DQ0_D` | `signal` | `DRAM_CH1_DQ0_B` | `REV11_TABLE21_VERIFIED` |
| 11 | `A26` | `DDR_CH1_A0_D` | `signal` | `DRAM_CH1_CA0_B` | `REV11_TABLE21_VERIFIED` |
| 12 | `A27` | `DDR_CH1_A1_D` | `signal` | `DRAM_CH1_CA1_B` | `REV11_TABLE21_VERIFIED` |
| 13 | `A30` | `DDR_CH1_A2_D` | `signal` | `DRAM_CH1_CA2_B` | `REV11_TABLE21_VERIFIED` |
| 14 | `A32` | `DDR_CH1_DQ15_D` | `signal` | `DRAM_CH1_DQ15_B` | `REV11_TABLE21_VERIFIED` |
| 15 | `A33` | `DDR_CH1_A6_D` | `signal` | `DRAM_CH1_ODT_CA_B` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 16 | `A35` | `DDR_CH1_LP4/4X_CKE0/LP5_CS0_D` | `signal` | `DRAM_CH1_CKE0_B` | `REV11_TABLE21_VERIFIED` |
| 17 | `A36` | `DDR_CH1_A3_D` | `signal` | `DRAM_CH1_CA3_B` | `REV11_TABLE21_VERIFIED` |
| 18 | `A38` | `DDR_CH1_A5_D` | `signal` | `DRAM_CH1_CA5_B` | `REV11_TABLE21_VERIFIED` |
| 19 | `A41` | `DDR_CH1_DQS0N_D` | `signal` | `DRAM_CH1_DQS0_c_B` | `REV11_TABLE21_VERIFIED` |
| 20 | `B1` | `DDR_CH0_DQS0N_B` | `signal` | `DRAM_CH0_DQS0_c_B` | `REV11_TABLE21_VERIFIED` |
| 21 | `B2` | `DDR_CH0_DQS0P_B` | `signal` | `DRAM_CH0_DQS0_t_B` | `REV11_TABLE21_VERIFIED` |
| 22 | `B7` | `DDR_CH1_A6_C` | `signal` | `DRAM_CH1_ODT_CA_A` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 23 | `B9` | `DDR_CH1_DQS0N_C` | `signal` | `DRAM_CH1_DQS0_N` | `REV11_TABLE21_VERIFIED` |
| 24 | `B13` | `DDR_CH1_RESET_C` | `signal` | `DRAM_CH1_RESET_n` | `REV11_TABLE21_VERIFIED` |
| 25 | `B15` | `DDR_CH1_LP4/4X_CS0_C` | `signal` | `DRAM_CH1_CS0_A` | `REV11_TABLE21_VERIFIED` |
| 26 | `B16` | `DDR_CH1_DQ15_C` | `signal` | `DRAM_CH1_DQ15_A` | `REV11_TABLE21_VERIFIED` |
| 27 | `B18` | `DDR_CH1_A0_C` | `signal` | `DRAM_CH1_CA0_A` | `REV11_TABLE21_VERIFIED` |
| 28 | `B20` | `DDR_CH1_DQ0_C` | `signal` | `DRAM_CH1_DQ0_A` | `REV11_TABLE21_VERIFIED` |
| 29 | `B22` | `DDR_CH1_A2_C` | `signal` | `DRAM_CH1_CA2_A` | `REV11_TABLE21_VERIFIED` |
| 30 | `B30` | `DDR_CH1_LP4/4X_CS0_D` | `signal` | `DRAM_CH1_CS0_B` | `REV11_TABLE21_VERIFIED` |
| 31 | `B33` | `DDR_CH1_A4_D` | `signal` | `DRAM_CH1_CA4_B` | `REV11_TABLE21_VERIFIED` |
| 32 | `B41` | `DDR_CH1_DQS0P_D` | `signal` | `DRAM_CH1_DQS0_t_B` | `REV11_TABLE21_VERIFIED` |
| 33 | `C21` | `DDR_CH1_CK_C` | `signal` | `DRAM_CH1_CK_P` | `REV11_TABLE21_VERIFIED` |
| 34 | `C23` | `DDR_CH1_CK_D` | `signal` | `DRAM_CH1_CK_t_B` | `REV11_TABLE21_VERIFIED` |
| 35 | `C29` | `DDR_CH1_DQ7_D` | `signal` | `DRAM_CH1_DQ7_B` | `REV11_TABLE21_VERIFIED` |
| 36 | `C33` | `DDR_CH1_DM1_D` | `signal` | `DRAM_CH1_DMI1_B` | `REV11_TABLE21_VERIFIED` |
| 37 | `C36` | `DDR_CH1_DQS1N_D` | `signal` | `DRAM_CH1_DQS1_c_B` | `REV11_TABLE21_VERIFIED` |
| 38 | `D2` | `DDR_CH0_A3_B` | `signal` | `DRAM_CH0_CA3_B` | `REV11_TABLE21_VERIFIED` |
| 39 | `D10` | `DDR_CH1_DQ8_C` | `signal` | `DRAM_CH1_DQ8_A` | `REV11_TABLE21_VERIFIED` |
| 40 | `D13` | `DDR_CH1_DM1_C` | `signal` | `DRAM_CH1_DMI1_A` | `REV11_TABLE21_VERIFIED` |
| 41 | `D16` | `DDR_CH1_DQ7_C` | `signal` | `DRAM_CH1_DQ7_A` | `REV11_TABLE21_VERIFIED` |
| 42 | `D21` | `DDR_CH1_CKB_C` | `signal` | `DRAM_CH1_CK_N` | `REV11_TABLE21_VERIFIED` |
| 43 | `D23` | `DDR_CH1_CKB_D` | `signal` | `DRAM_CH1_CK_c_B` | `REV11_TABLE21_VERIFIED` |
| 44 | `D27` | `DDR_CH1_DM0_D` | `signal` | `DRAM_CH1_DMI0_B` | `REV11_TABLE21_VERIFIED` |
| 45 | `D34` | `DDR_CH1_DQ8_D` | `signal` | `DRAM_CH1_DQ8_B` | `REV11_TABLE21_VERIFIED` |
| 46 | `D36` | `DDR_CH1_DQS1P_D` | `signal` | `DRAM_CH1_DQS1_t_B` | `REV11_TABLE21_VERIFIED` |
| 47 | `D38` | `VOP_POST_EMPTY/I2C4_SDA_M3/UART6_RTSN_M1/PWM0_M2/SPI4_CLK_M2/GPIO1_A2_d` | `signal` | `AP_BT_UART_RTS_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 48 | `E1` | `DDR_CH0_A4_B` | `signal` | `DRAM_CH0_CA4_B` | `REV11_TABLE21_VERIFIED` |
| 49 | `E17` | `DDR_CH1_DM0_C` | `signal` | `DRAM_CH1_DMI0_A` | `REV11_TABLE21_VERIFIED` |
| 50 | `G2` | `DDR_CH0_DM1_B` | `signal` | `DRAM_CH0_DMI1_B` | `REV11_TABLE21_VERIFIED` |
| 51 | `G5` | `DDR_CH0_DQ8_B` | `signal` | `DRAM_CH0_DQ8_B` | `REV11_TABLE21_VERIFIED` |
| 52 | `G39` | `PDM1_SDI2_M1/SPI0_MISO_M2/GPIO1_B1_d` | `signal` | `AP_ROT_SPI_MISO` | `TRUTH_VERIFIED` |
| 53 | `G40` | `PCIE20X1_1_CLKREQN_M2/DP0_HPDIN_M2/I2C2_SDA_M4/UART6_RX_M1/SPI4_MISO_M2/GPIO1_A0_d` | `signal` | `AP_BT_UART_RX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 54 | `H1` | `DDR_CH0_A6_B` | `signal` | `DRAM_CH0_ODT_CA_B` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 55 | `H2` | `DDR_CH0_LP4/4X_CKE0/LP5_CS0_B` | `signal` | `DRAM_CH0_CKE0_B` | `REV11_TABLE21_VERIFIED` |
| 56 | `H14` | `DDR_CH1_VDDQ_1` | `power` | `VDD_DDR_VDDQ_0V6` | `REV11_TABLE21_VERIFIED` |
| 57 | `H27` | `VDD_LOGIC_1` | `power` | `VDD_LOGIC_0V75` | `TRUTH_VERIFIED` |
| 58 | `H31` | `VCCIO1_1V8` | `power` | `1V8_AON` | `TRUTH_VERIFIED` |
| 59 | `J1` | `DDR_CH0_LP4/4X_CS0_B` | `signal` | `DRAM_CH0_CS0_B` | `REV11_TABLE21_VERIFIED` |
| 60 | `J18` | `DDR_CH1_VDD_1` | `power` | `VDD_DDR_VDD2_1V1` | `REV11_TABLE21_VERIFIED` |
| 61 | `J27` | `VDD_LOGIC_2` | `power` | `VDD_LOGIC_0V75` | `REV11_TABLE21_VERIFIED` |
| 62 | `K1` | `DDR_CH0_DQS1P_B` | `signal` | `DRAM_CH0_DQS1_t_B` | `REV11_TABLE21_VERIFIED` |
| 63 | `K2` | `DDR_CH0_DQS1N_B` | `signal` | `DRAM_CH0_DQS1_c_B` | `REV11_TABLE21_VERIFIED` |
| 64 | `L1` | `DDR_CH0_A5_B` | `signal` | `DRAM_CH0_CA5_B` | `REV11_TABLE21_VERIFIED` |
| 65 | `L39` | `I2C4_SCL_M3/UART6_CTSN_M1/PWM1_M2/SPI4_CS0_M2/GPIO1_A3_d` | `signal` | `AP_BT_UART_CTS_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 66 | `L40` | `PCIE20X1_1_WAKEN_M2/I2C2_SCL_M4/UART6_TX_M1/SPI4_MOSI_M2/GPIO1_A1_d` | `signal` | `AP_BT_UART_TX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 67 | `M24` | `VDD_CPU_BIG0_1` | `power` | `VDD_CPU_BIG_0V85` | `TRUTH_VERIFIED` |
| 68 | `M25` | `VDD_CPU_BIG0_2` | `power` | `VDD_CPU_BIG_0V85` | `REV11_TABLE21_VERIFIED` |
| 69 | `M28` | `VDD_CPU_BIG0_3` | `power` | `VDD_CPU_BIG_0V85` | `REV11_TABLE21_VERIFIED` |
| 70 | `M29` | `VDD_CPU_BIG0_4` | `power` | `VDD_CPU_BIG_0V85` | `REV11_TABLE21_VERIFIED` |
| 71 | `M30` | `VDD_CPU_BIG0_5` | `power` | `VDD_CPU_BIG_0V85` | `REV11_TABLE21_VERIFIED` |
| 72 | `M37` | `PDM1_CLK1_M1/SATA0_ACT_LED_M1/UART4_TX_M2/SPI0_CLK_M2/GPIO1_B3_d` | `signal` | `AP_ROT_SPI_CLK` | `TRUTH_VERIFIED` |
| 73 | `M38` | `PDM1_SDI3_M1/UART4_RX_M2/SPI0_MOSI_M2/GPIO1_B2_d` | `signal` | `AP_ROT_SPI_MOSI` | `TRUTH_VERIFIED` |
| 74 | `M39` | `PDM1_CLK0_M1/UART7_RX_M2/SPI0_CS0_M2/GPIO1_B4_u` | `signal` | `AP_ROT_SPI_CS_N` | `TRUTH_VERIFIED` |
| 75 | `N6` | `DDR_CH0_DQ15_B` | `signal` | `DRAM_CH0_DQ15_B` | `REV11_TABLE21_VERIFIED` |
| 76 | `N37` | `PMUIO1_1V8_1` | `power` | `1V8_AON` | `TRUTH_VERIFIED` |
| 77 | `N41` | `I2C3_SCL_M0/UART3_TX_M0/SPI4_MOSI_M0/GPIO1_C1_z` | `signal` | `AP_I2C3_SCL` | `TRUTH_VERIFIED` |
| 78 | `P5` | `DDR_CH0_DQ7_B` | `signal` | `DRAM_CH0_DQ7_B` | `REV11_TABLE21_VERIFIED` |
| 79 | `P10` | `DDR_CH0_VDDQ_1` | `power` | `VDD_DDR_VDDQ_0V6` | `REV11_TABLE21_VERIFIED` |
| 80 | `P40` | `I2S0_SDO3/I2S0_SDI2/PDM0_SDI2_M0/I2C1_SCL_M4/UART4_TX_M0/PWM0_M1/SPI1_CLK_M2/GPIO1_D2_d` | `signal` | `NOR_SPI_CLK` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 81 | `R1` | `DDR_CH0_A2_B` | `signal` | `DRAM_CH0_CA2_B` | `REV11_TABLE21_VERIFIED` |
| 82 | `R2` | `DDR_CH0_A1_B` | `signal` | `DRAM_CH0_CA1_B` | `REV11_TABLE21_VERIFIED` |
| 83 | `R38` | `I2C3_SDA_M0/UART3_RX_M0/SPI4_MISO_M0/GPIO1_C0_z` | `signal` | `AP_I2C3_SDA` | `TRUTH_VERIFIED` |
| 84 | `R39` | `I2S0_SDI1/PDM0_SDI3_M0/I2C1_SDA_M4/UART4_RX_M0/PWM1_M1/SPI1_CS0_M2/GPIO1_D3_d` | `signal` | `NOR_SPI_CS_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 85 | `T12` | `DDR_CH0_VDD_1` | `power` | `VDD_DDR_VDD2_1V1` | `REV11_TABLE21_VERIFIED` |
| 86 | `T41` | `XIN_24M` | `signal` | `XTAL_24M_IN` | `REV11_TABLE21_VERIFIED` |
| 87 | `T42` | `XOUT_24M` | `signal` | `XTAL_24M_OUT` | `REV11_TABLE21_VERIFIED` |
| 88 | `U1` | `DDR_CH0_A0_A` | `signal` | `DRAM_CH0_CA0_A` | `REV11_TABLE21_VERIFIED` |
| 89 | `U2` | `DDR_CH0_A0_B` | `signal` | `DRAM_CH0_CA0_B` | `REV11_TABLE21_VERIFIED` |
| 90 | `U3` | `DDR_CH0_DQ0_B` | `signal` | `DRAM_CH0_DQ0_B` | `REV11_TABLE21_VERIFIED` |
| 91 | `U37` | `I2S0_SDO1/I2C7_SCL_M0/UART6_TX_M2/SPI1_MISO_M2/GPIO1_D0_d` | `signal` | `NOR_SPI_IO1` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 92 | `U38` | `I2S0_SDO2/I2S0_SDI3/PDM0_SDI1_M0/I2C7_SDA_M0/UART6_RX_M2/SPI1_MOSI_M2/GPIO1_D1_d` | `signal` | `NOR_SPI_IO0` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 93 | `V1` | `DDR_CH0_CKB_B` | `signal` | `DRAM_CH0_CK_c_B` | `REV11_TABLE21_VERIFIED` |
| 94 | `V2` | `DDR_CH0_CK_B` | `signal` | `DRAM_CH0_CK_t_B` | `REV11_TABLE21_VERIFIED` |
| 95 | `V5` | `DDR_CH0_DM0_B` | `signal` | `DRAM_CH0_DMI0_B` | `REV11_TABLE21_VERIFIED` |
| 96 | `V37` | `PMUIO2_1V8_1` | `power` | `1V8_AON` | `TRUTH_VERIFIED` |
| 97 | `V42` | `NPOR` | `signal` | `AP_NPOR` | `TRUTH_VERIFIED` |
| 98 | `W33` | `VDD_LOGIC_3` | `power` | `VDD_LOGIC_0V75` | `REV11_TABLE21_VERIFIED` |
| 99 | `W39` | `SPI2_MOSI_M2/I2C0_SDA_M0/GPIO0_A6_z` | `signal` | `PMIC_SPI_MOSI` | `TRUTH_VERIFIED` |
| 100 | `W40` | `SPI2_CS0_M2/I2C1_SDA_M1/PWM5_M0/UART0_TX_M1/GPIO0_B1_z` | `signal` | `PMIC_SPI_CS_N` | `TRUTH_VERIFIED` |
| 101 | `Y1` | `DDR_CH0_A4_A` | `signal` | `DRAM_CH0_CA4_A` | `REV11_TABLE21_VERIFIED` |
| 102 | `Y2` | `DDR_CH0_LP4/4X_CS0_A` | `signal` | `DRAM_CH0_CS0_A` | `REV11_TABLE21_VERIFIED` |
| 103 | `Y33` | `VDD_LOGIC_4` | `power` | `VDD_LOGIC_0V75` | `REV11_TABLE21_VERIFIED` |
| 104 | `Y38` | `SPI2_MISO_M2/I2C0_SCL_M0/GPIO0_B3_z` | `signal` | `PMIC_SPI_MISO` | `TRUTH_VERIFIED` |
| 105 | `Y39` | `SPI2_CLK_M2/SDMMC_PWREN/PMU_DEBUG/GPIO0_A5_d` | `signal` | `PMIC_SPI_CLK` | `TRUTH_VERIFIED` |
| 106 | `Y40` | `EMMC_D1/FSPI_D1_M0/GPIO2_D1_u` | `signal` | `EMMC_DAT1` | `REV11_TABLE21_VERIFIED` |
| 107 | `Y41` | `EMMC_D0/FSPI_D0_M0/GPIO2_D0_u` | `signal` | `EMMC_DAT0` | `REV11_TABLE21_VERIFIED` |
| 108 | `AA1` | `DDR_CH0_CKB_A` | `signal` | `DRAM_CH0_CK_N` | `REV11_TABLE21_VERIFIED` |
| 109 | `AA2` | `DDR_CH0_CK_A` | `signal` | `DRAM_CH0_CK_P` | `REV11_TABLE21_VERIFIED` |
| 110 | `AA41` | `EMMC_D2/FSPI_D2_M0/GPIO2_D2_u` | `signal` | `EMMC_DAT2` | `REV11_TABLE21_VERIFIED` |
| 111 | `AA42` | `EMMC_D3/FSPI_D3_M0/GPIO2_D3_u` | `signal` | `EMMC_DAT3` | `REV11_TABLE21_VERIFIED` |
| 112 | `AB41` | `EMMC_CLKOUT/GPIO2_A1_d` | `signal` | `EMMC_CLK` | `REV11_TABLE21_VERIFIED` |
| 113 | `AB42` | `EMMC_D4/I2C1_SCL_M3/UART5_RX_M2/GPIO2_D4_u` | `signal` | `EMMC_DAT4` | `REV11_TABLE21_VERIFIED` |
| 114 | `AC2` | `DDR_CH0_A1_A` | `signal` | `DRAM_CH0_CA1_A` | `REV11_TABLE21_VERIFIED` |
| 115 | `AC40` | `EMMC_DATA_STROBE/I2C2_SDA_M2/UART5_CTSN_M1/GPIO2_A2_d` | `signal` | `EMMC_DS` | `REV11_TABLE21_VERIFIED` |
| 116 | `AD40` | `EMMC_RSTN/I2C2_SCL_M2/UART5_RTSN_M1/GPIO2_A3_d` | `signal` | `EMMC_RSTN` | `REV11_TABLE21_VERIFIED` |
| 117 | `AD41` | `EMMC_D6/FSPI_CS0N_M0/GPIO2_D6_u` | `signal` | `EMMC_DAT6` | `REV11_TABLE21_VERIFIED` |
| 118 | `AD42` | `EMMC_D5/I2C1_SDA_M3/UART5_TX_M2/GPIO2_D5_u` | `signal` | `EMMC_DAT5` | `REV11_TABLE21_VERIFIED` |
| 119 | `AE1` | `DDR_CH0_DM0_A` | `signal` | `DRAM_CH0_DMI0_A` | `REV11_TABLE21_VERIFIED` |
| 120 | `AE41` | `EMMC_D7/FSPI_CS1N_M0/GPIO2_D7_u` | `signal` | `EMMC_DAT7` | `REV11_TABLE21_VERIFIED` |
| 121 | `AE42` | `EMMC_CMD/FSPI_CLK_M0/GPIO2_A0_u` | `signal` | `EMMC_CMD` | `REV11_TABLE21_VERIFIED` |
| 122 | `AF1` | `DDR_CH0_A2_A` | `signal` | `DRAM_CH0_CA2_A` | `REV11_TABLE21_VERIFIED` |
| 123 | `AF3` | `DDR_CH0_DQ7_A` | `signal` | `DRAM_CH0_DQ7_A` | `REV11_TABLE21_VERIFIED` |
| 124 | `AF5` | `DDR_CH0_DQ15_A` | `signal` | `DRAM_CH0_DQ15_A` | `REV11_TABLE21_VERIFIED` |
| 125 | `AG1` | `DDR_CH0_RESET_A` | `signal` | `DRAM_CH0_RESET_n` | `REV11_TABLE21_VERIFIED` |
| 126 | `AG2` | `DDR_CH0_A5_A` | `signal` | `DRAM_CH0_CA5_A` | `REV11_TABLE21_VERIFIED` |
| 127 | `AG37` | `LITCPU_AVS/SPI3_CLK_M2/GPIO0_D3_u` | `signal` | `AP_WL_REG_ON` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 128 | `AG38` | `I2S1_SDI0_M1/GPU_AVS/UART0_TX_M0/I2C4_SCL_M2/PWM4_M0/GPIO0_C5_u` | `signal` | `AP_GNSS_UART_TX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 129 | `AH39` | `I2S1_MCLK_M1/JTAG_TCK_M2/I2C1_SCL_M0/UART2_TX_M0/PCIE20X1_1_CLKREQN_M0/GPIO0_B5_d` | `signal` | `AP_CAM_I2C_SCL` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 130 | `AH40` | `I2S1_SCLK_TX_M1/JTAG_TMS_M2/I2C1_SDA_M0/UART2_RX_M0/PCIE20X1_1_WAKEN_M0/GPIO0_B6_d` | `signal` | `AP_CAM_I2C_SDA` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 131 | `AJ2` | `DDR_CH0_DQ0_A` | `signal` | `DRAM_CH0_DQ0_A` | `REV11_TABLE21_VERIFIED` |
| 132 | `AK1` | `DDR_CH0_LP4/4X_CKE0/LP5_CS0_A` | `signal` | `DRAM_CH0_CKE0_A` | `REV11_TABLE21_VERIFIED` |
| 133 | `AK4` | `DDR_CH0_DM1_A` | `signal` | `DRAM_CH0_DMI1_A` | `REV11_TABLE21_VERIFIED` |
| 134 | `AK5` | `DDR_CH0_DQ8_A` | `signal` | `DRAM_CH0_DQ8_A` | `REV11_TABLE21_VERIFIED` |
| 135 | `AL2` | `DDR_CH0_A3_A` | `signal` | `DRAM_CH0_CA3_A` | `REV11_TABLE21_VERIFIED` |
| 136 | `AL38` | `I2S1_LRCK_RX_M1/PDM0_CLK1_M1/PWM2_M0/UART0_RX_M0/I2C4_SDA_M2/DP0_HPDIN_M1/GPIO0_C4_d` | `signal` | `AP_GNSS_UART_RX` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 137 | `AM2` | `DDR_CH0_A6_A` | `signal` | `DRAM_CH0_ODT_CA_A` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 138 | `AN1` | `DDR_CH0_DQS0P_A` | `signal` | `DRAM_CH0_DQS0_P` | `REV11_TABLE21_VERIFIED` |
| 139 | `AN2` | `DDR_CH0_DQS0N_A` | `signal` | `DRAM_CH0_DQS0_N` | `REV11_TABLE21_VERIFIED` |
| 140 | `AN37` | `VSS_498` | `ground` | `GND` | `TRUTH_VERIFIED_FU009_GUARD` |
| 141 | `AN38` | `VSS_499` | `ground` | `GND` | `TRUTH_VERIFIED_FU009_GUARD` |
| 142 | `AR37` | `GMAC1_TXD3/SDIO_D1_M1/I2S3_SCLK/AUDDSM_LN/FSPI_D2_M2/I2C6_SCL_M4/PWM11_IR_M0/SPI4_MOSI_M1/GPIO3_A1_u` | `signal` | `AP_WIFI_SDIO_D1` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 143 | `AR38` | `GMAC1_TXD2/SDIO_D0_M1/I2S3_MCLK/FSPI_D0_M2/I2C6_SDA_M4/PWM10_M0/SPI4_MISO_M1/GPIO3_A0_u` | `signal` | `AP_WIFI_SDIO_D0` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 144 | `AT38` | `GMAC1_RXD2/SDIO_D2_M1/I2S3_LRCK/AUDDSM_LP/FSPI_D2_M2/UART8_TX_M1/SPI4_CLK_M1/GPIO3_A2_u` | `signal` | `AP_WIFI_SDIO_D2` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 145 | `AT39` | `GMAC1_TXCLK/SDIO_CMD_M1/I2S3_SDI/AUDDSM_RP/UART8_RTSN_M1/SPI4_CS1_M1/GPIO3_A4_d` | `signal` | `AP_WIFI_SDIO_CMD` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 146 | `AT40` | `GMAC1_RXD3/SDIO_D3_M1/I2S3_SDO/AUDDSM_RN/FSPI_D3_M2/UART8_RX_M1/SPI4_CS0_M1/GPIO3_A3_u` | `signal` | `AP_WIFI_SDIO_D3` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 147 | `AU23` | `BT1120_D11/UART9_RX_M1/PWM12_M1/SPI3_MISO_M1/GPIO4_B5_d` | `signal` | `AP_GNSS_1PPS` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 148 | `AV3` | `DDR_CH0_DQS1N_A` | `signal` | `DRAM_CH0_DQS1_N` | `REV11_TABLE21_VERIFIED` |
| 149 | `AV4` | `DDR_CH0_DQS1P_A` | `signal` | `DRAM_CH0_DQS1_P` | `REV11_TABLE21_VERIFIED` |
| 150 | `AV6` | `USB20_HOST0_DM` | `signal` | `AP_BB_USB_DM` | `TRUTH_VERIFIED` |
| 151 | `AV22` | `BT1120_D13/PCIE20X1_2_CLKREQN_M1/HDMI_TX0_SCL_M0/I2C5_SDA_M1/SPI3_CLK_M1/GPIO4_B7_u` | `signal` | `AP_BT_REG_ON` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 152 | `AV38` | `GMAC1_RXCLK/SDIO_CLK_M1/MIPI_CAMERA0_CLK_M1/FSPI_CLK_M2/I2C4_SDA_M0/UART8_CTSN_M1/GPIO3_A5_d` | `signal` | `AP_WIFI_SDIO_CLK` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 153 | `AW6` | `USB20_HOST0_DP` | `signal` | `AP_BB_USB_DP` | `TRUTH_VERIFIED` |
| 154 | `AW22` | `BT1120_D12/SATA0_ACT_LED_M0/I2C5_SCL_M1/PWM13_M1/SPI3_MOSI_M1/GPIO4_B6_d` | `signal` | `AP_GNSS_RESET_N` | `PRELIMINARY_PINOUT_PENDING_FULL_BSDL` |
| 155 | `AY40` | `MIPI_DPHY0_RX_D1N/MIPI_CPHY0_RX_TRIO0_C` | `signal` | `AP_CSI0_D1_N` | `REV11_TABLE21_VERIFIED` |
| 156 | `BA10` | `TYPEC0_SSRX1N/DP0_TX0N` | `signal` | `USBC_RX_N` | `REV11_TABLE21_VERIFIED` |
| 157 | `BA11` | `TYPEC0_SSTX1N/DP0_TX1N` | `signal` | `USBC_TX_N` | `REV11_TABLE21_VERIFIED` |
| 158 | `BA31` | `MIPI_DPHY0_TX_D0N/MIPI_CPHY0_TX_TRIO0_A` | `signal` | `DSI0_D0_N` | `REV11_TABLE21_VERIFIED` |
| 159 | `BA32` | `MIPI_DPHY0_TX_D1P/MIPI_CPHY0_TX_TRIO1_A` | `signal` | `DSI0_D1_P` | `REV11_TABLE21_VERIFIED` |
| 160 | `BA34` | `MIPI_DPHY0_TX_CLKN/MIPI_CPHY0_TX_TRIO1_B` | `signal` | `DSI0_CLK_N` | `REV11_TABLE21_VERIFIED` |
| 161 | `BA38` | `MIPI_DPHY0_RX_D0P/MIPI_CPHY0_RX_TRIO0_B` | `signal` | `AP_CSI0_D0_P` | `REV11_TABLE21_VERIFIED` |
| 162 | `BA40` | `MIPI_DPHY0_RX_D1P/MIPI_CPHY0_RX_TRIO1_A` | `signal` | `AP_CSI0_D1_P` | `REV11_TABLE21_VERIFIED` |
| 163 | `BA41` | `MIPI_DPHY0_RX_CLKN/MIPI_CPHY0_RX_TRIO1_B` | `signal` | `AP_CSI0_CLK_N` | `REV11_TABLE21_VERIFIED` |
| 164 | `BB10` | `TYPEC0_SSRX1P/DP0_TX0P` | `signal` | `USBC_RX_P` | `REV11_TABLE21_VERIFIED` |
| 165 | `BB11` | `TYPEC0_SSTX1P/DP0_TX1P` | `signal` | `USBC_TX_P` | `REV11_TABLE21_VERIFIED` |
| 166 | `BB31` | `MIPI_DPHY0_TX_D0P/MIPI_CPHY0_TX_TRIO0_B` | `signal` | `DSI0_D0_P` | `REV11_TABLE21_VERIFIED` |
| 167 | `BB32` | `MIPI_DPHY0_TX_D1N/MIPI_CPHY0_TX_TRIO0_C` | `signal` | `DSI0_D1_N` | `REV11_TABLE21_VERIFIED` |
| 168 | `BB34` | `MIPI_DPHY0_TX_CLKP/MIPI_CPHY0_TX_TRIO1_C` | `signal` | `DSI0_CLK_P` | `REV11_TABLE21_VERIFIED` |
| 169 | `BB38` | `MIPI_DPHY0_RX_D0N/MIPI_CPHY0_RX_TRIO0_A` | `signal` | `AP_CSI0_D0_N` | `REV11_TABLE21_VERIFIED` |
| 170 | `BB41` | `MIPI_DPHY0_RX_CLKP/MIPI_CPHY0_RX_TRIO1_C` | `signal` | `AP_CSI0_CLK_P` | `REV11_TABLE21_VERIFIED` |

---

## 3. Rev B Pre-Fab Polish Delta Table (`FU-016`–`FU-019`)

Tracked engineering polish items identified during Rev A.2 verification (`v2-verify-4a4-r3`/`r4`) for blind-EE disposition before final copper release or Rev B spin:

| ID | Priority / Scope | Description & Exact Engineering Delta | Gate Disposition |
| :---: | :--- | :--- | :--- |
| **`FU-016`** | Pre-Fab Hardware Polish (`ADR 0008 #2, #5`) | Add `U6` (`BQ25890RTWR`) `10 µF` `BAT`, `20 µF` `SYS`, and `4.7 µF` `REGN` (currently `C66 = 1 µF`) bypass caps; note JEITA NTC divider **`R35` (`5.23 kΩ`, `CHG_REGN ↔ BAT_NTC_TS`) / `R36` (`30.1 kΩ`, `BAT_NTC_TS ↔ GND`) connected to `J12`** (`bom.yaml:708-729`) is **already populated** — require explicit EE disposition before substituting or supplementing with a fixed `10 kΩ / 10 kΩ` bench bypass. Also add **Rev B debug headers** absent on Rev A.2 (`U3` `1.8 V` SWD + EC UART header; `U1` `AY10`/`AY11` USB2 OTG routed to `J1` for MaskROM + `UART2` console header); restore selective `F.SilkS` reference designators; run formal LPDDR4X/MIPI/USB-C skew tuning and exact-geometry `openEMS` `50 Ω` GCPW launch S-parameter verification (`J9`–`J11`). | `[ ] Fold into Rev B pre-fab spin` / `[ ] Waive for Rev A.2 bench` |
| **`FU-017`** | DC-IR Solver Precision (`P2`) | Replace 3-point (`0.25/0.50/0.75`) edge sampling with continuous segment-in-polygon interval containment in `build_zone_fd_mesh` (`scripts/generate_phase4a_kicad.py`) + off-center small-void regression fixture (`RS1` 6 edges / `RS2` 2 edges `< 0.004 mΩ` delta, zero acceptance impact, `RS3`/`RS4` unchanged). | `[ ] Non-blocking tool polish` |
| **`FU-018`** | Inner-Layer Shielding Polish (`P2`, `ADR 0008 #3`) | `AP_GNSS_UART_RX` already routes `100%` strictly on `In3.Cu`/`In4.Cu` (`R2-6` closed); evaluate moving `AP_GNSS_UART_TX` and AP↔RoT SPI short `In1.Cu` escape stubs onto `In3.Cu`/`In4.Cu` alongside `FU-011` `50 Ω` CPWG cutouts during Gate 1 polish. | `[ ] Evaluate during Gate 1 #3` |
| **`FU-019`** | Release Tooling & Metadata Reconciliation (`P2`/`P3`) | Canonicalize `truths`/`part_records` hashing order inside `phone-orch` `compute_source_sha256`; reconcile `PartRecord` unit price breaks with `bom.lock.json` @ `qty=5` (`$451.35` vs `$442.38` honest L2 `OVERFLOW` notice); sync `netlist-spec.json["compliance_dfm_block"]["esd_ports"]` `contact_kv` from `8.0` to `12.0` (`TPD4E05U06DQAR` actual rating already derived from `.kicad_pcb` in `compliance.json`). | `[ ] Non-blocking metadata sync` |

---

## 4. `8L 1+N+1` HDI Controlled-Impedance Stackup Table

Extracted directly from `designs/phase4a-carrier/kicad/openphone-v1-phase4a.kicad_pcb` `(stackup ...)` (`jlcpcb_pcbway_eurocircuits_hdi`, finish **`ENIG`**, finished board thickness **`1.60 mm`**):

| Layer | Type | Material / Finish | Thickness (mm) | `ε_r` | `tan δ` | Functional Role / Impedance Target |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `F.Mask` | `Top Solder Mask` | `Green` | `0.015` | `-` | `-` | Top soldermask (Green) |
| `F.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L1 Outer signal + BGA escape + 50 Ω GCPW RF (`J9`–`J11`) + Kelvin `RS1`–`RS4` |
| `dielectric 1` | `prepreg` | `FR4` | `0.065` | `4.1` | `0.02` | L1–L2 laser prepreg (VIPPO aspect ratio `0.065 / 0.10 = 0.65 <= 0.80`) |
| `In1.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L2 Solid GND reference plane (`13,806.27 mm²` poured copper) |
| `dielectric 2` | `core` | `FR4` | `0.175` | `4.4` | `0.02` | L2–L3 core |
| `In2.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L3 High-speed routing (LPDDR4X `80 Ω` diff / `40 Ω` SE, MIPI `100 Ω`, USB `90 Ω`) |
| `dielectric 3` | `prepreg` | `FR4` | `0.215` | `4.3` | `0.02` | L3–L4 prepreg |
| `In3.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L4 Shielded inner signal (`100%` `AP_GNSS_UART_RX`, RoT SPI, high-speed) |
| `dielectric 4` | `core` | `FR4` | `0.38` | `4.4` | `0.02` | L4–L5 central core |
| `In4.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L5 Shielded inner signal (`AP_GNSS_UART_RX/TX`, MIPI/LPDDR4X) |
| `dielectric 5` | `prepreg` | `FR4` | `0.215` | `4.3` | `0.02` | L5–L6 prepreg |
| `In5.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L6 Power planes (`VSYS_NVDC`, `VCC_3V3_BB`, `VDD_CPU_BIG_0V85`, `VDD_LOGIC_0V75`, etc.) |
| `dielectric 6` | `core` | `FR4` | `0.175` | `4.4` | `0.02` | L6–L7 core |
| `In6.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L7 Solid GND reference plane (`13,969.31 mm²` poured copper) |
| `dielectric 7` | `prepreg` | `FR4` | `0.065` | `4.1` | `0.02` | L7–L8 laser prepreg (VIPPO `0.10 / 0.20 mm`) |
| `B.Cu` | `copper` | `Copper (1 oz)` | `0.035` | `-` | `-` | L8 Bottom power islands (`VSYS_NVDC_PRE`, core/BB pre-shunt pours) & through-vias |
| `B.Mask` | `Bottom Solder Mask` | `Green` | `0.015` | `-` | `-` | Bottom soldermask (Green) |

- **DFM Via Geometry Floors:** Laser `VIPPO` microvias **`0.10 / 0.20 mm`** (`0.050 mm` ring, `0.65` aspect ratio); mechanical core/through vias **`0.20 / 0.40 mm`** (`0.100 mm` ring, `+0.025 mm` above `0.075 mm` rulepack floor); min trace/space **`0.075 / 0.075 mm`**.

---

## 5. `0.3.0` 2D-FD-Mesh Kirchhoff `G*V=I` DC-IR & Kelvin Sense Proof Table

Extracted directly from `designs/phase4a-carrier/kicad/pcb-dc-ir-report.json` (`schema_version=0.3.0`, `method=connected_conductor_2d_fd_mesh_kirchhoff_G_V_eq_I`, `all_pass=True`, analytical uniform-rectangle error `0.0%`, `R_shunt = 2.0 mΩ`, IR drop budget `<= 3.0%`):

| Shunt / INA (Addr) | Rail (`V_nom` / `I_max`) | `R_pre` | `R_post` | `R_gnd` | `R_pcb` | `0.5×` Refined | `R_total` (incl. `2 mΩ`) | Drop @ `I_max` | Kelvin `F.Cu` `0.15 mm` (`ΔL`) | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`RS1`** / `U27` (`0x48`) | `VSYS_NVDC` (`3.8 V` / `3.0 A`) | `3.096 mΩ` | `3.9 mΩ` | `0.667 mΩ` | **`7.663 mΩ`** | N/A | `9.663 mΩ` | **`28.99 mV` (`0.763%`)** | `5.893 / 5.519 mm` (`Δ=0.374 mm`) | **PASS** |
| **`RS2`** / `U28` (`0x49`) | `VCC_3V3_BB` (`3.3 V` / `1.2 A`) | `1.537 mΩ` | `2.621 mΩ` | `0.343 mΩ` | **`4.501 mΩ`** | N/A | `6.501 mΩ` | **`7.8 mV` (`0.236%`)** | `4.456 / 5.006 mm` (`Δ=0.55 mm`) | **PASS** |
| **`RS3`** / `U30` (`0x4a`) | `VDD_CPU_BIG_0V85` (`0.85 V` / `3.0 A`) | `1.994 mΩ` | `1.56 mΩ` | `0.393 mΩ` | **`3.947 mΩ`** | `3.887 mΩ` (`1.544%`) | `5.947 mΩ` | **`17.84 mV` (`2.099%`)** | `8.975 / 10.075 mm` (`Δ=1.1 mm`) | **PASS** |
| **`RS4`** / `U31` (`0x4b`) | `VDD_LOGIC_0V75` (`0.75 V` / `3.0 A`) | `1.329 mΩ` | `2.222 mΩ` | `0.294 mΩ` | **`3.845 mΩ`** | `3.72 mΩ` (`3.36%`) | `5.845 mΩ` | **`17.54 mV` (`2.338%`)** | `6.325 / 5.925 mm` (`Δ=0.4 mm`) | **PASS** |

---

## 6. Phase 5 Physical Bench Gate Preview (`ADR 0008 §3 #6–#8` — Post-PCBA Only)

*Strictly separated from Phase 4 Exit / Gate 1 Pre-Fab. Do **not** sign off prior to physical Rev A.2 PCBA arrival; see [`BRINGUP.md`](BRINGUP.md) Section 8 for full test procedures:*

| Phase 5 Item | Status | Bench Qualification Requirement |
| :--- | :--- | :--- |
| **`#6`** `U29` (`TPS63802DLAR`) Low-Battery Burst Transient (`3.40 V` UVLO) | `[ ] DEFERRED TO PHASE 5 BENCH BRING-UP` | `550 mA` Wi-Fi TX bursts down to `3.40 V` UVLO (`>= 3.20 V` Murata Table 5 min, zero `L2`/`L3` saturation, `>= 40 µs` monotonic ramp). |
| **`#7`** `U36./MR` / `U29.PG` `56 ms` Residual-`VBAT` Corner & Leakage | `[ ] DEFERRED TO PHASE 5 BENCH BRING-UP` | Verify `U29.PG` clamps `U36./MR <= 0.40 V` across `19.4 ms–1.71 s` (`56 ms` corner), `C_VIO = 2.50 µF` `<= 1.02 ms` discharge, `U38` Schmitt margins, `SW1`–`SW5` `<= 50 µA` off-state leakage. |
| **`#8`** `EG25-G` (`U4`) LTE `1,200 mA` Burst & `U9` Loop Stability | `[ ] DEFERRED TO PHASE 5 BENCH BRING-UP` | Measure worst-case LTE TX burst via `RS2` + `U28` (`0x49`) across B1–B28 at `3:1` VSWR & elevated ambient; verify `U9` (`3.318 V`) soft-start inrush (no `HICCUP`) and loop phase margin into `3× 47 µF` + `470 µF`. |
