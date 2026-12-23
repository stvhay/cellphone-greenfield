# Rev B silicon closure addendum

## FU-009

Rockchip RK3588S Datasheet Rev 1.1 Table 2-1 identifies the SoC balls. SK hynix H9HCNNNCPMMLXR-NEE §3.3 p.8 identifies the DRAM ends. Rev A.2 paired these endpoints. **Do not copy these four direct nets.**

| U1 ball | SoC signal | Old DRAM end | DRAM function | New pull-up |
|---|---|---|---|---|
| AM2 | DDR_CH0_A6_A | U21.G2 | ODT_CA_A | R_ODT_21A |
| H1 | DDR_CH0_A6_B | U21.T2 | ODT_CA_B | R_ODT_21B |
| B7 | DDR_CH1_A6_C | U22.G2 | ODT_CA_A | R_ODT_22A |
| A33 | DDR_CH1_A6_D | U22.T2 | ODT_CA_B | R_ODT_22B |

The [Rockchip guide](https://dl.xkwy2018.com/downloads/RK3588S/01_Common%20Document/RK3588S%C2%A0Hardware%C2%A0Design%C2%A0Guide-V1.1-20221103.pdf) §2.1.7.3 p.18 requires a separate 10 kΩ ±5% pull-up to VDD2_DDR_S3 (1.1 V) per ODT_CA. Verify retention on VDD_DDR_VDD2_1V1. The DRAM has CA0..5 per half and no CA6. Table 2-4 lists A6 even in the LPDDR4x column but gives no corresponding DRAM pad or NC instruction. Quarantine all four A6 balls pending a Rockchip LPDDR4X reference schematic or vendor pin disposition. A boundary-scan inventory alone would not prove operating mode. The preliminary reconciliation remains 22/26.

## AW15 SARADC_IN0_BOOT

Guide §2.3.2 p.63 and Fig. 2-6 p.9. ADC values are printed nominal codes, not acceptance thresholds. The guide groups eMMC and SD at level 7. Their internal precedence and level 5 behavior remain unconfirmed.

| Level | Rup (Ω) | Rdown (Ω) | ADC | ROM priority |
|---|---|---|---|---|
| 1 | DNP | 100000 | 0 | USB MaskROM |
| 2 | 100000 | 20000 | 682 | SD card → USB |
| 3 | 100000 | 51000 | 1365 | eMMC → USB |
| 4 | 100000 | 100000 | 2047 | FSPI_M0 → USB |
| 5 | 100000 | 200000 | 2730 | Unspecified (/) |
| 6 | 100000 | 499000 | 3412 | FSPI_M2 → USB |
| 7 | 100000 | DNP | 4095 | FSPI_M2 → FSPI_M1 → FSPI_M0 → EMMC_SD Card → USB |

Level 6 selects FSPI_M2 then USB without eMMC or SD fallback. R_BOOT_UP (100 kΩ) connects AW15 to 1V8_AON. R_BOOT_DN (499 kΩ) connects it to ground. Short TP_BOOT_MASKROM to ground for Level 1 service recovery. Confirm divider leakage, reset sampling and USB recovery on hardware.

## AC39 thermal shutdown

Keep AC39 and W41 unwired and hw-tshut-mode = <0> (CRU), with no BOM change. An external low assertion of PMIC_RESETB could force the hardware reset latch even while PB3 is high. Risks include externally asserting the open-drain PMIC reset line, incorrect polarity, reset-loop lockout and startup glitches. Do not directly tie the pads. A candidate option adds one open-drain buffer with confirmed inactive reset state, a bias resistor and a series isolation link. Verify rail compatibility, PMIC pulse limits, boot defaults and recovery from overtemperature before changing the DTS.
