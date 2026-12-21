# Phase 4a Bring-Up Carrier — Power Tree & Sequencing DAG (Slice 4a-2 / FU-012)
pack("figure")
units("px")
theme("clean-light")
canvas(w=1780, h=1060, pad=30)

# Stage 1: Charger & Primary Bus
src_zone = zone("Input & Primary Bus", sublabel="NVDC / RS1 shunt") {
    vbus = node("J1 USB-C VBUS", sublabel="PD <= 21V clamp", w=188, h=58)
    u6 = box("U6 BQ25890RTWR", sublabel="JEITA NVDC charger 0x6a", w=188, h=62) | south_of(vbus, gap=46) | align_x(vbus)
    rs1 = node("RS1 2mOhm (U27)", sublabel="VSYS 0x48 / 9.6mV", w=188, h=58) | south_of(u6, gap=46) | align_x(u6)
    vsys = box("VSYS_NVDC", sublabel="3.9V nom / 4.8A burst", w=188, h=62) | south_of(rs1, gap=46) | align_x(rs1)
}

# Stage 2: Primary Regulators (U5 grouped into two 3-rail banks for zero crossings)
reg_zone = zone("Primary Regulators", sublabel="U5 PMIC / U9 / U29") | east_of(src_zone, gap=92) | align_top(src_zone) {
    u5_grp = group("U5 RK806S-5 PMIC", sublabel="QFN-68 (POR + SPI init)") {
        u5_a = box("U5 Bank A Bucks", sublabel="LOGIC / CPU_BIG / CAM 1V2", w=210, h=68)
        u5_b = box("U5 Bank B Rails", sublabel="CAM 2V8 / 3V3_IO / 1V8_AON", w=210, h=68) | south_of(u5_a, gap=132) | align_x(u5_a)
    }
    u29 = box("U29 TPS63802DLAR", sublabel="L2 0.47uH / EN RC 8.8-19.4ms", w=210, h=66) | south_of(u5_grp, gap=58) | align_x(u5_a)
    u9 = box("U9 TPS62A06DRLR", sublabel="L1 0.22uH / EN=SW1", w=210, h=62) | south_of(u29, gap=58) | align_x(u29)
    bleed = callout("10k bleeder ~1.71s to <0.1V\nC_VBAT <= 47uF / MODE=1V8") | south_of(u9, gap=28) | align_x(u9)
}

# Stage 3: Regulated Rails & Shunts (1V8_AON adjacent to U13; VBAT adjacent to U36 & U25)
rail_zone = zone("Regulated Rails & Shunts", sublabel="RS2-RS4 2mOhm <= 3% IR") | east_of(reg_zone, gap=104) | align_top(reg_zone) {
    r_logic = box("VDD_LOGIC_0V75", sublabel="0.75V 4A / RS4 U31 0x4b", w=212, h=58)
    r_cpu = box("VDD_CPU_BIG_0V85", sublabel="0.85V 5A / RS3 U30 0x4a", w=212, h=58) | south_of(r_logic, gap=20) | align_x(r_logic)
    r_c1v2 = box("VDD_CAM_1V2_PRE", sublabel="1.2V 500mA / +/-3%", w=212, h=58) | south_of(r_cpu, gap=20) | align_x(r_cpu)
    r_c2v8 = box("VDD_CAM_2V8_PRE", sublabel="2.8V 500mA / +/-3%", w=212, h=58) | south_of(r_c1v2, gap=26) | align_x(r_c1v2)
    r_3v3 = box("VDD_3V3_IO", sublabel="3.3V 2A / RoT + IO", w=212, h=58) | south_of(r_c2v8, gap=20) | align_x(r_c2v8)
    r_1v8 = box("1V8_AON", sublabel="1.8V 1.5A / core + EC", w=212, h=58) | south_of(r_3v3, gap=20) | align_x(r_3v3)
    r_wvbat = box("VDD_WIFI_VBAT_3V7", sublabel="3.70V +/-2.2% / PG interlock", w=212, h=62) | south_of(r_1v8, gap=38) | align_x(r_1v8)
    r_bb = box("VCC_3V3_BB", sublabel="3.3V 6A / RS2 U28 0x49", w=212, h=60) | south_of(r_wvbat, gap=128.2) | align_x(r_wvbat)
}

# Stage 4: Load Switches, Cascaded Supervisors & LTE Pass-Through
sw_zone = zone("Load Switches & Supervisors", sublabel="U13-U17 + U36-U38") | east_of(rail_zone, gap=104) | align_top(rail_zone) {
    s_core = callout("U1 AP core: 0.75V + 0.85V\nIR drop <= 2.3% (shunts)")
    u16 = box("U16 TPS22975DSGR", sublabel="27mOhm -> CAM 1.2V 300mA", w=218, h=58) | south_of(s_core, gap=46) | align_x(s_core)
    u15 = box("U15 TPS22918DBVR", sublabel="75mOhm -> CAM 2.8V 350mA", w=218, h=58) | south_of(u16, gap=20) | align_x(u16)
    u17 = box("U17 TPS22918DBVR", sublabel="71mOhm -> GNSS 3.3V 120mA", w=218, h=58) | south_of(u15, gap=20) | align_x(u15)
    u14 = box("U14 TPS22918DBVR", sublabel="79mOhm -> MIC 1.8V 40mA", w=218, h=58) | south_of(u17, gap=20) | align_x(u17)
    u13 = box("U13 TPS22918DBVR", sublabel="CT=1000pF C_VIO<=4.7uF", w=218, h=58) | south_of(u14, gap=24) | align_x(u14)
    u36 = box("U36 TPS3808G01", sublabel="t_d1=12-28ms / /MR=SW2&PG", w=218, h=62) | south_of(u13, gap=24) | align_x(u13)
    u37 = box("U37 TPS3808G18", sublabel="t_d2=12-28ms -> U38 Schmitt", w=218, h=60) | south_of(u36, gap=24) | align_x(u36)
    u4_pass = box("RS2 Shunt Path", sublabel="58.5mOhm <= 67.5mOhm (0.07%)", w=218, h=58) | south_of(u37, gap=38) | align_x(u37)
}

# Stage 5: Switched Load Domains (aligned strictly row-for-row with Stage 4)
sink_zone = zone("Switched Load Domains", sublabel="Kill-switch gated") | east_of(sw_zone, gap=92) | align_top(sw_zone) {
    s_cam = node("J4 CSI2 IMX219", sublabel="1.15V + 2.68V (SW4)", w=198, h=66) | align_y(u16)
    s_gnss = node("U26 MAX-M10S", sublabel="3.3V-only 3.18V (SW5)", w=198, h=58) | align_y(u17) | align_x(s_cam)
    s_mic = node("J8 / U8 Mic Bias", sublabel="VDD_MIC_1V8 1.74V (SW3)", w=198, h=58) | align_y(u14) | align_x(s_gnss)
    s_wifi = node("U25 LBEE5HY1MW", sublabel="VBAT 3.7V + VIO 1.8V (SW2)", w=198, h=68) | align_y(u37) | align_x(s_mic)
    s_bb = node("U4 EG25GGB LTE", sublabel="VCC_3V3_BB 1.2A (SW1)", w=198, h=60) | align_y(u4_pass) | align_x(s_wifi)
}

# Stage 1 chain
arrow(vbus.south -> u6.north, role="flow", label="5-20V")
arrow(u6.south -> rs1.north, role="flow", label="NVDC")
arrow(rs1.south -> vsys.north, role="flow", label="0.25% drop")

# VSYS -> Regulators
arrow(vsys.east -> u5_grp.west, role="flow", label="VIN")
arrow(vsys.east -> u29.west, role="flow", label="VIN")
arrow(vsys.south -> u9.west, role="flow", label="VIN")

# U5 Bank A -> top 3 rails (north, east, south)
arrow(u5_a.north -> r_logic.west, role="flow", label="2ms")
arrow(u5_a.east -> r_cpu.west, role="flow", label="0ms")
arrow(u5_a.south -> r_c1v2.west, role="flow", label="1ms")

# U5 Bank B -> next 3 rails (north, east, south)
arrow(u5_b.north -> r_c2v8.west, role="flow", label="2ms")
arrow(u5_b.east -> r_3v3.west, role="flow", label="1ms")
arrow(u5_b.south -> r_1v8.west, role="flow", label="1ms")

# U29 / U9 -> Rails
arrow(u29.east -> r_wvbat.west, role="flow", label="3.70V")
arrow(u9.east -> r_bb.west, role="flow", label="2.2MHz")

# Rails -> Switches / Supervisors / LTE
arrow(r_c1v2.east -> u16.west, role="flow", label="SW4")
arrow(r_c2v8.east -> u15.west, role="flow", label="SW4")
arrow(r_3v3.east -> u17.west, role="flow", label="SW5")
arrow(r_1v8.east -> u14.west, role="flow", label="SW3")
arrow(r_1v8.south -> u13.west, role="flow", label="1V8_AON")
arrow(r_wvbat.east -> u36.west, role="causal", label="SENSE")
arrow(r_bb.east -> u4_pass.west, role="flow", label="SW1")

# Wi-Fi cascaded supervisor chain
arrow(u36.north -> u13.south, role="causal", label="12.8us RC")
arrow(u13.east -> u37.north, role="flow", label="VIO 1.8V")

# Switches / VBAT -> Sinks
arrow(u16.east -> s_cam.west, role="flow", label="1.15V")
arrow(u15.east -> s_cam.south, role="flow", label="2.68V")
arrow(u17.east -> s_gnss.west, role="flow", label="3.18V")
arrow(u14.east -> s_mic.west, role="flow", label="1.74V")
arrow(u37.east -> s_wifi.west, role="causal", label="U38 EN")
arrow(r_wvbat.south -> s_wifi.south, role="flow", label="3.70V VBAT")
arrow(u4_pass.east -> s_bb.west, role="flow", label="1.2A")
