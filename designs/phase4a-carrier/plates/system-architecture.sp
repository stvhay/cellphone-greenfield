# Phase 4a Bring-Up Carrier — System Architecture Block Diagram (rev-a, Slice 4a-2 truth)
pack("figure")
units("px")
theme("clean-light")
canvas(w=1840, h=860, pad=30)

# Column 1: External Ports & Protection
ports_zone = zone("External Ports & ESD", sublabel="USB-C / SIM / AV / RF") {
    j3 = box("J3 MIPI-DSI", sublabel="XF2M-3015-1A -> U1 DSI0", w=196, h=60)
    j4 = box("J4 MIPI-CSI2", sublabel="FH34SRJ-22S -> U1/SW4", w=196, h=60) | south_of(j3, gap=30) | align_x(j3)
    j1 = box("J1 USB-C 3.2", sublabel="1054500101 / D1 D2 ESD", w=196, h=60) | south_of(j4, gap=30) | align_x(j4)
    j8 = box("J8 3.5mm TRRS", sublabel="PJ-320D -> U8/SW3 mic", w=196, h=60) | south_of(j1, gap=30) | align_x(j1)
    j2 = box("J2 Nano-SIM", sublabel="SMN-303 -> U4 SIM", w=196, h=60) | south_of(j8, gap=30) | align_x(j8)
    rf_sma = box("J9-J11 SMA (50R)", sublabel="BWSMA-KE -> U4/U25/U26", w=196, h=60) | south_of(j2, gap=30) | align_x(j2)
}

# Column 2: Power, USB-C PD, Telemetry & Clocks (aligned to minimize crossings)
pwr_zone = zone("Power, PD & Clocks", sublabel="dom_ec / VSYS_NVDC / ec_i2c1") | east_of(ports_zone, gap=92) | align_top(ports_zone) {
    y2 = node("Y2 32.768 kHz", sublabel="Q13FC13500004 RTC/EC", w=206, h=60)
    ina = box("U27/28/30/31 INA232", sublabel="ec_i2c1 0x48-4b / RS1-4", w=206, h=60) | south_of(y2, gap=30) | align_x(y2)
    u7 = box("U7 FUSB302BMPX", sublabel="PD TCPC ec_i2c3 0x22", w=206, h=60) | south_of(ina, gap=30) | align_x(ina)
    u6 = box("U6 BQ25890RTWR", sublabel="NVDC 0x6a / VSYS 3.9V", w=206, h=60) | south_of(u7, gap=30) | align_x(u7)
    u5 = box("U5 RK806S-5", sublabel="PMIC QFN-68 (6 rails)", w=206, h=60) | south_of(u6, gap=30) | align_x(u6)
    y1 = node("Y1 24 MHz", sublabel="X322524MOB4SI AP ref", w=206, h=60) | south_of(u5, gap=30) | align_x(u5)
}

# Column 3: Compute, EC, Memory & Boot Storage
core_zone = zone("Core Compute, EC & Memory", sublabel="dom_ap / dom_ec / <= O1") | east_of(pwr_zone, gap=104) | align_top(pwr_zone) {
    u3 = box("U3 STM32U575RIT6", sublabel="Zephyr EC (<= O1) LQFP-64", w=216, h=64)
    u18 = node("U18 SN74LVC1G08", sublabel="AND reset gate (NPOR)", w=216, h=60) | south_of(u3, gap=36) | align_x(u3)
    u1 = box("U1 RK3588S", sublabel="AP SoC FCCSP-1253 (B1/B2)", w=216, h=76) | south_of(u18, gap=36) | align_x(u18)
    dram = box("U21/U22 LPDDR4X", sublabel="2x4GB H9HCNNN VDDQ=0.6V", w=216, h=60) | south_of(u1, gap=36) | align_x(u1)
    emmc = box("U23 64GB eMMC 5.1", sublabel="FEMDNN064G-C9A61 OS", w=216, h=60) | south_of(dram, gap=32) | align_x(dram)
    nor = box("U24 32MB SPI NOR", sublabel="W25Q256JWEIQ U-Boot 1.8V", w=216, h=60) | south_of(emmc, gap=32) | align_x(emmc)
}

# Column 4: Hardware Root of Trust & Audio
rot_zone = zone("RoT & Audio", sublabel="dom_rot (O0) / dom_av") | east_of(core_zone, gap=110) | align_top(core_zone) {
    u11 = box("U11 TXU0304PWR", sublabel="EC->RoT 1.8<->3.3V SPI", w=206, h=60)
    u2 = box("U2 MIKROE-6559", sublabel="TROPIC01 RoT (O0, 3.3V)", w=206, h=64) | south_of(u11, gap=34) | align_x(u11)
    u20 = box("U20 TXU0304PWR", sublabel="AP->RoT 1.8<->3.3V SPI", w=206, h=60) | south_of(u2, gap=34) | align_x(u2)
    u8 = box("U8 ES8316 Codec", sublabel="ap_i2c3 0x11 (I2S/1.8V)", w=206, h=60) | south_of(u20, gap=46) | align_x(u20)
    sw_note = callout("5x SW1-SW5 MSK12C02\nZero-DMA kill isolation") | south_of(u8, gap=48) | align_x(u8)
}

# Column 5: Isolated Untrusted Radios (SW1-SW5 fan out directly to U4, U25, U26)
radio_zone = zone("Isolated Radios (Zero-DMA)", sublabel="Untrusted / SW1, SW2, SW5") | east_of(rot_zone, gap=104) | align_top(rot_zone) {
    u4 = box("U4 EG25GGB-MINIPCIE", sublabel="LTE (O2) USB2 / SW1", w=292, h=62)
    sw_grp = box("SW1-SW5 Kill Switches", sublabel="U9,U10,U12-U17,U19,U29,U32-U38", w=292, h=64) | south_of(u4, gap=46) | align_x(u4)
    u25 = box("U25 LBEE5HY1MW-230", sublabel="Wi-Fi/BT SDIO+UART / SW2", w=292, h=62) | south_of(sw_grp, gap=46) | align_x(sw_grp)
    u26 = box("U26 MAX-M10S-00B", sublabel="GNSS 3.3V UART / SW5", w=292, h=62) | south_of(u25, gap=46) | align_x(u25)
    rev_note = callout("Slice 4a-2 BOM rev-a\n44 lines / 77 placements") | south_of(u26, gap=46) | align_x(u26)
}

# External -> Power
arrow(j1.east -> u7.west, role="flow", label="CC/VBUS")
arrow(u7.south -> u6.north, role="causal", label="PD I2C")
arrow(u6.south -> u5.north, role="flow", label="VSYS 3.9V")

# Power / Clocks / Telemetry -> Core (crossing-free ordering)
arrow(y2.east -> u3.west, role="causal", label="32.768 kHz")
arrow(ina.east -> u3.south, role="assoc", label="ec_i2c1")
arrow(u5.east -> u1.west, role="flow", label="6 rails")
arrow(y1.east -> u1.south, role="causal", label="24 MHz")

# Core internal buses
arrow(u3.south -> u18.north, role="causal", label="PB0")
arrow(u18.south -> u1.north, role="causal", label="NPOR")
arrow(u1.south -> dram.north, role="flow", label="LPDDR4X")
arrow(dram.south -> emmc.north, role="assoc", label="HS400")
arrow(emmc.south -> nor.north, role="assoc", label="FSPI")

# Break-before-make RoT SPI & Audio
arrow(u3.east -> u11.west, role="flow", label="EC SPI1")
arrow(u11.south -> u2.north, role="flow", label="3.3V SPI")
arrow(u1.east -> u20.west, role="flow", label="AP SPI0")
arrow(u20.north -> u2.south, role="flow", label="3.3V SPI")
arrow(u1.east -> u8.west, role="flow", label="I2S/I2C3")

# Direct kill-switch fan-out (no radio-to-radio serial edges)
arrow(u3.north -> sw_grp.west, role="causal", label="sense RO")
arrow(sw_grp.north -> u4.south, role="causal", label="SW1 cut")
arrow(sw_grp.south -> u25.north, role="causal", label="SW2 cut")
arrow(sw_grp.east -> u26.east, role="causal", label="SW5 cut")
