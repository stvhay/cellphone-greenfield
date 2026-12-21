# Phase 4a Bring-Up Carrier — 5 Physical Anti-Back-Powering Kill Switches (Slice 4a-2 / FU-012)
pack("figure")
units("px")
theme("clean-light")
canvas(w=1560, h=1720, pad=30)

# Row 1: SW1 Cellular (parallel fan-out from SW1 to U9 and U10)
sw1_zone = zone("SW1 Cellular Kill Switch", sublabel="kill_sw_cell / MSK12C02 / dom_baseband") {
    sw1 = node("SW1 MSK12C02", sublabel="SPDT hardware cut", w=176, h=62)
    u9 = box("U9 TPS62A06DRLR", sublabel="EN cut -> VCC_3V3_BB 0V", w=234, h=58) | east_of(sw1, gap=78) | north_of(sw1, gap=6)
    u10 = box("U10 TS3USB221ARSER", sublabel="High-Z USB2 D+/D- iso", w=234, h=58) | south_of(u9, gap=22) | align_x(u9)
    u4 = box("U4 EG25GGB-MINIPCIE", sublabel="Isolated O2 LTE (USB2, no DMA)", w=248, h=62) | east_of(u9, gap=86) | align_y(sw1)
    ec1 = callout("EC U3 telemetry\nread-only sense") | east_of(u4, gap=68) | align_y(u4)
}

# Row 2: SW2 Wi-Fi / BT (detailed sequencing + PG interlock)
sw2_zone = zone("SW2 Wi-Fi/BT Kill Switch & PG Interlock", sublabel="kill_sw_wifi / MSK12C02 / dom_wifi (Zero-DMA)") | south_of(sw1_zone, gap=28) | align_left(sw1_zone) {
    sw2 = node("SW2 MSK12C02", sublabel="10k to U36./MR", w=170, h=58)
    u29 = box("U29 TPS63802DLAR", sublabel="EN RC 49.9k/470nF (8.8-19.4ms)", w=234, h=60) | east_of(sw2, gap=64) | align_y(sw2)
    u36 = box("U36 TPS3808G01", sublabel="/MR wired-AND U29.PG | t_d1 12-28ms", w=268, h=60) | east_of(u29, gap=60) | align_y(u29)
    u37 = box("U37 TPS3808G18", sublabel="t_d2 12-28ms (>=196x 61us)", w=222, h=60) | east_of(u36, gap=60) | align_y(u36)
    u38 = box("U38 SN74AUP2G14", sublabel="Dual Schmitt (zero dt/dv)", w=210, h=60) | east_of(u37, gap=60) | align_y(u37)

    u13 = box("U13 TPS22918DBVR", sublabel="10k/1nF RC 12.8us | C_VIO<=4.7uF", w=234, h=60) | south_of(u29, gap=46) | align_x(u29)
    u33 = box("U33/U34 TMUX1574", sublabel="SDIO + WL/BT_REG_ON (nEN=U38A)", w=268, h=60) | east_of(u13, gap=60) | align_y(u13)
    u35 = box("U35 TXU0204PWR", sublabel="BT HCI UART Ioff (OE=U38B)", w=222, h=60) | east_of(u33, gap=60) | align_y(u33)
    u25 = box("U25 LBEE5HY1MW", sublabel="10k REG_ON PD (<=1us)", w=210, h=60) | east_of(u35, gap=60) | align_y(u35)
    bnote = callout("10k bleeder ~1.71s\nRPD<=60R -> VIO <0.05V 1.02ms") | west_of(u13, gap=36) | align_y(u13)
}

# Row 3: SW3 Microphone (parallel fan-out: U14=1.8V rail, U12/U19=3.3V-powered sig/bias)
sw3_zone = zone("SW3 Microphone Kill Switch", sublabel="kill_sw_mic / MSK12C02 / dom_av") | south_of(sw2_zone, gap=28) | align_left(sw2_zone) {
    sw3 = node("SW3 MSK12C02", sublabel="SPDT hardware cut", w=176, h=62)
    u14 = box("U14 TPS22918DBVR", sublabel="79mOhm -> VDD_MIC_1V8", w=234, h=58) | east_of(sw3, gap=78) | north_of(sw3, gap=6)
    u12 = box("U12/U19 TS5A3159A", sublabel="VDD_3V3_IO sig + MICBIAS iso", w=234, h=58) | south_of(u14, gap=22) | align_x(u14)
    j8 = box("J8 TRRS / U8 ES8316", sublabel="Mic sig + bias disconnected", w=248, h=62) | east_of(u14, gap=86) | align_y(sw3)
    ec3 = callout("0 unisolated\nmic paths") | east_of(j8, gap=68) | align_y(j8)
}

# Row 4: SW4 Camera (parallel fan-out to U15 and U16)
sw4_zone = zone("SW4 Camera Kill Switch", sublabel="kill_sw_cam / MSK12C02 / dom_av") | south_of(sw3_zone, gap=28) | align_left(sw3_zone) {
    sw4 = node("SW4 MSK12C02", sublabel="SPDT hardware cut", w=176, h=62)
    u15 = box("U15 TPS22918DBVR", sublabel="75mOhm -> VDD_CAM_2V8", w=234, h=58) | east_of(sw4, gap=78) | north_of(sw4, gap=6)
    u16 = box("U16 TPS22975DSGR", sublabel="27mOhm -> VDD_CAM_1V2", w=234, h=58) | south_of(u15, gap=22) | align_x(u15)
    j4 = box("J4 CSI2 (IMX219)", sublabel="CSI0 + CAM_I2C isolated", w=248, h=62) | east_of(u15, gap=86) | align_y(sw4)
    ec4 = callout("1.1459V min\n(+5.9mV margin)") | east_of(j4, gap=68) | align_y(j4)
}

# Row 5: SW5 GNSS (parallel fan-out to U17 and U32)
sw5_zone = zone("SW5 GNSS Kill Switch", sublabel="kill_sw_gnss / MSK12C02 / dom_gnss (3.3V-only)") | south_of(sw4_zone, gap=28) | align_left(sw4_zone) {
    sw5 = node("SW5 MSK12C02", sublabel="SPDT hardware cut", w=176, h=62)
    u17 = box("U17 TPS22918DBVR", sublabel="71mOhm -> VDD_GNSS_3V3", w=234, h=58) | east_of(sw5, gap=78) | north_of(sw5, gap=6)
    u32 = box("U32 TXU0204PWR", sublabel="3.3<->1.8V UART/nRST/1PPS", w=234, h=58) | south_of(u17, gap=22) | align_x(u17)
    u26 = box("U26 MAX-M10S-00B", sublabel="VIO_SEL=OPEN / 3.1825V min", w=248, h=62) | east_of(u17, gap=86) | align_y(sw5)
    ec5 = callout("Zero back-power\nOE=kill_sw_gnss") | east_of(u26, gap=68) | align_y(u26)
}

# SW1 parallel edges
arrow(sw1.north -> u9.west, role="causal", label="EN cut")
arrow(sw1.south -> u10.west, role="causal", label="OE cut")
arrow(u9.east -> u4.north, role="flow", label="3.3V BB")
arrow(u10.east -> u4.south, role="flow", label="BB USB2")

# SW2 edges
arrow(sw2.east -> u29.west, role="causal", label="EN RC")
arrow(u29.east -> u36.west, role="causal", label="PG LOW")
arrow(u36.east -> u37.west, role="causal", label="/RESET")
arrow(u37.east -> u38.west, role="causal", label="/RESET")
arrow(u36.south -> u13.north, role="causal", label="12.8us")
arrow(u13.east -> u33.west, role="flow", label="1.8V")
arrow(u33.east -> u35.west, role="assoc", label="VIO")
arrow(u35.east -> u25.west, role="flow", label="IO")

# SW3 parallel edges (U14 outputs 1.8V VDD_MIC_1V8; U12/U19 powered by VDD_3V3_IO)
arrow(sw3.north -> u14.west, role="causal", label="ON cut")
arrow(sw3.south -> u12.west, role="causal", label="IN cut")
arrow(u14.east -> j8.north, role="flow", label="1.8V")
arrow(u12.east -> j8.south, role="flow", label="mic/bias")

# SW4 parallel edges
arrow(sw4.north -> u15.west, role="causal", label="ON cut")
arrow(sw4.south -> u16.west, role="causal", label="ON cut")
arrow(u15.east -> j4.north, role="flow", label="2.8V")
arrow(u16.east -> j4.south, role="flow", label="1.2V")

# SW5 parallel edges
arrow(sw5.north -> u17.west, role="causal", label="ON cut")
arrow(sw5.south -> u32.west, role="causal", label="OE cut")
arrow(u17.east -> u26.north, role="flow", label="3.3V")
arrow(u32.east -> u26.south, role="flow", label="3.3V IO")
