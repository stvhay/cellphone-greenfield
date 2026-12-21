# Verification Matrix

Traceability matrix mapping concrete smartphone requirements (`REQ-*`) to quantitative limits, enforcing tools, canonical `sculta-lint::DiagnosticCode` + domain `subcode`, quality layer (`L1`/`L2`/`L4`), and independent external oracles.

## System, Catalog & Openness (`REQ-SYS`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-SYS-01` | Every IC symbol pin has citation-backed datasheet/BSDL/CSV provenance | `100%` of active pins verified | `electronics-part-finder` (`epf`) | `ASSET_INTEGRITY` / `PINOUT_UNVERIFIED` | L1 | Source PDF page + BSDL/vendor CSV cross-check |
| `REQ-SYS-02` | Active silicon errata affecting used peripherals are mitigated | `0` unmitigated errata | `electronics-part-finder` (`epf`) | `EVIDENCE_COMPLETENESS` / `ERRATA_UNMITIGATED` | L1 | Vendor errata sheet review (`L4`) |
| `REQ-SYS-03` | No NDA-locked AP/EC/RoT silicon or disallowed blobs | AP/EC/RoT `<= O1`; Radio `<= O2` | `sec-arch-mcp` / `electronics-part-finder` (`epf`) | `ASSET_INTEGRITY` / `SILICON_NDA_LOCKED`, `BLOB_POLICY_VIOLATION` | L1 | Public TRM/driver audit |
| `REQ-SYS-04` | Critical subsystems have mainline Linux/U-Boot/Zephyr drivers and stocked alternates | `0` missing critical drivers; `>= 2` distributors preferred | `electronics-part-finder` (`epf`) | `EVIDENCE_COMPLETENESS` / `DRIVER_MISSING_MAINLINE`, `REPRODUCIBILITY` / `SINGLE_SOURCE_CRITICAL` | L1 / L2 | Mainline kernel tree & distributor API snapshots |

## Power, Sequencing & Battery Safety (`REQ-PWR`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-PWR-01` | Steady & burst load current within regulator rated limits | `I_load <= I_rated * 0.85` (derated) | `ee-verify-mcp` | `ERC_ERROR` / `RAIL_OVERCURRENT` | L1 | Analytic DAG check + bench shunt measurement |
| `REQ-PWR-02` | Rail enable / `PGOOD` graph is acyclic and obeys IC ramp order/delays | `0` cycles; `0` order violations | `ee-verify-mcp` | `OVERCONSTRAINED` / `RAIL_SEQ_CYCLE`, `TIMING` / `RAIL_SEQ_ORDER_VIOLATION` | L1 | Scope power-up capture (`lab-mcp`) |
| `REQ-PWR-03` | Source nominal/max voltages sit inside sink operating & abs-max windows | `100%` rails compatible | `ee-verify-mcp` | `ERC_ERROR` / `RAIL_VOLTAGE_MISMATCH` | L1 | `kicad-cli` ERC + bench DMM |
| `REQ-PWR-04` | Li-Po pack includes primary + secondary OVP/UVP/OCP and NTC/JEITA cutoff | `100%` protections present | `ee-verify-mcp` | `ERC_ERROR` / `BATT_SAFETY_MISSING` | L1 | IEC 62133-2 / UN 38.3 review (`L4`) |
| `REQ-PWR-05` | Buck transient stability, ripple, DC IR-drop, and PDN impedance meet rail masks | `phase_margin >= 45°`, ripple `<= ±2%`, IR drop `<= 3%` | `ee-verify-mcp` | `PHASE` / `SPICE_INSTABILITY`, `CLIPPING` / `SPICE_RIPPLE_EXCEEDED`, `DRC_ERROR` / `IR_DROP_EXCEEDED`, `PDN_IMPEDANCE_EXCEEDED` | L1 | `ngspice` / `Xyce` + bench scope |

## PCB Signal Integrity & HDI Physics (`REQ-SI`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-SI-01` | High-speed signals keep continuous reference planes across routing & layer transitions | `0` un-stitched plane splits | `sculta-eda` | `DRC_ERROR` / `RETURN_PATH_SPLIT` | L1 | Blind EE layout review (`L4`) |
| `REQ-SI-02` | Switching hot-loops & decoupling paths stay within parasitic area/length budgets | Per-rail limits from `phone-budget.json` | `sculta-eda` | `DRC_ERROR` / `HOT_LOOP_AREA`, `DECOUPLING_IMPEDANCE` | L1 | EMI near-field probe (`lab-mcp`) |
| `REQ-SI-03` | Differential pair skew, uncoupled length, crosstalk run, and Kelvin sense pass | LPDDR/MIPI/USB limits per spec | `sculta-eda` | `DRC_ERROR` / `DIFF_PAIR_SKEW`, `DIFF_PAIR_UNCOUPLED_LEN`, `KELVIN_TOPOLOGY`; `CLEARANCE` / `CROSSTALK_RUN` | L1 | `kicad-cli` DRC + scope eye/jitter |
| `REQ-SI-04` | Parallel via arrays meet thermal current capacity | `<= 20°C` via rise at burst current | `sculta-eda` | `DRC_ERROR` / `VIA_AMPACITY` | L1 | Thermal camera soak (`lab-mcp`) |

## RF, Antenna & SAR (`REQ-RF`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-RF-01` | In-band antenna return loss across target cellular/Wi-Fi/GNSS bands | `S11 <= -6 dB` (LTE/5G), `<= -10 dB` (Wi-Fi/GNSS) | `rf-mcp` | `SCALE_INTEGRITY` / `RF_S11_OUT_OF_BAND` | L1 | `openEMS`/`Palace` + `LibreVNA` EVT1 |
| `REQ-RF-02` | Total radiated efficiency meets band minimum inside enclosure | Per-band limit in `phone-budget.json` | `rf-mcp` | `SCALE_INTEGRITY` / `RF_EFFICIENCY_LOW` | L1 | Anechoic chamber OTA test (`L4`) |
| `REQ-RF-03` | Antenna-to-antenna coupling stays isolated across co-located radios | `S21 <= -12 dB` (band-specific) | `rf-mcp` | `CLEARANCE` / `RF_ISOLATION_LOW` | L1 | Dual-port VNA (`LibreVNA`) |
| `REQ-RF-04` | Switching/DDR/MIPI/USB3 harmonics do not land unattenuated in GNSS/RX bands | Margin `>= 6 dB` over RX floor | `rf-mcp` | `COLLISION` / `RF_HARMONIC_DESENSE` | L1 | `scikit-rf` coexistence + conducted RX test |
| `REQ-RF-05` | Head/body phantom SAR within regulatory ceiling and zero copper in RF keepouts | `<= 1.6 W/kg` (1 g FCC) / `<= 2.0 W/kg` (10 g CE) | `rf-mcp` / `sculta-eda` | `CLIPPING` / `RF_SAR_LIMIT_EXCEEDED`, `CLEARANCE` / `ANTENNA_KEEPOUT_VIOLATION` | L1 | Accredited SAR lab (`L4`) |

## Mechanical, Assembly & Acoustic (`REQ-MEC`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-MEC-01` | Enclosure geometry watertight & clash-free against populated board keepouts | `WT=ok NM=0`; clearance `>= 0.15 mm` | `sculta` | `COLLISION` / `CLEARANCE` (canonical) | L1 | `sculta` kernel + physical EVT1 dry fit |
| `REQ-MEC-02` | Nominal Z-stackup + worst-case positive tolerance fits pocket envelope | `<= 9.8 mm` (`phone-v1.budget.json`) | `thermal-mec-mcp` | `OVERFLOW` / `Z_STACKUP_OVERFLOW` | L1 | RSS tolerance solver + calipers on EVT1 |
| `REQ-MEC-03` | FPC flex-cable routes respect minimum bend radius and assembly sequence | `R >= R_min`; all fasteners/plugs reachable | `thermal-mec-mcp` | `CLEARANCE` / `FPC_BEND_RADIUS_VIOLATION`, `OCCLUSION` / `ASSEMBLY_UNREACHABLE` | L1 | Physical assembly trial (`L4`) |
| `REQ-MEC-04` | Speaker-to-mic cavity sealed to prevent acoustic echo/feedback | Gasket compression `20–40%` | `thermal-mec-mcp` | `CLEARANCE` / `ACOUSTIC_FEEDBACK_LEAK` | L2 | Call audio loopback test (`L4`) |

## Thermal (`REQ-THM`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-THM-01` | Enclosure skin touch temperature under sustained load | `<= 43.0°C` at `25°C` ambient | `thermal-mec-mcp` | `OVERFLOW` / `THERMAL_SKIN_LIMIT` | L1 | `Elmer`/`CalculiX` + IR camera soak |
| `REQ-THM-02` | SoC/PMIC/PA junction temperature stays below silicon maximum | `<= 105.0°C` (burst) / `<= 90.0°C` (sustained) | `thermal-mec-mcp` | `OVERFLOW` / `THERMAL_JUNCTION_LIMIT` | L1 | On-die thermal sensor log (`lab-mcp`) |
| `REQ-THM-03` | Li-Po cell temperature during charging respects JEITA safe window | `<= 45.0°C` charge ceiling | `thermal-mec-mcp` | `OVERFLOW` / `THERMAL_BATT_CHARGE_LIMIT` | L1 | Pack NTC telemetry soak |

## Hardware Security & Privacy (`REQ-SEC`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-SEC-01` | Cellular baseband cannot perform un-gated DMA into AP RAM | `0` un-gated DMA paths | `sec-arch-mcp` | `ERC_ERROR` / `BASEBAND_DMA_EXPOSED` | L1 | Independent reachability proof + red-team (`L4`) |
| `REQ-SEC-02` | All 5 hardware kill switches block ESD-clamp back-powering | `0` leak paths (`I_leak < 50 µA`) | `sec-arch-mcp` | `ERC_ERROR` / `KILLSWITCH_BACKPOWER_PATH` | L1 | Bench µA meter per killed rail (`lab-mcp`) |
| `REQ-SEC-03` | Powering off any kill-switched IC does not hang shared I2C/SPI buses | `0` shared clamp nodes | `sec-arch-mcp` | `ERC_ERROR` / `KILLSWITCH_BUS_HANG` | L1 | Bench bus toggle test (`lab-mcp`) |
| `REQ-SEC-04` | Discrete RoT establishes measured boot, anti-rollback, and OTP/eFuse lock | `100%` boot-chain edges verified | `sec-arch-mcp` | `UNCONNECTED` / `ROT_BOOTCHAIN_BROKEN` | L1 | OpenTitan/Tropic01 attestation test |
| `REQ-SEC-05` | Production debug interfaces (JTAG/SWD/UART) fused/disabled; sensitive buses buried | `0` unfused ports; `0` outer-layer key traces | `sec-arch-mcp` | `ASSET_INTEGRITY` / `DEBUG_PORT_UNFUSED`, `CLEARANCE` / `SENSITIVE_TRACE_EXPOSED` | L1 | Gerber layer inspection + tamper review (`L4`) |
| `REQ-SEC-06` | External USB-C port enforces VBUS OVP/OCP, CC ESD, and BadUSB data-gate | `100%` external ports protected | `sec-arch-mcp` / `ee-verify-mcp` | `ERC_ERROR` / `USB_BADUSB_UNPROTECTED`, `PD_SINK_UNPROTECTED` | L1 | USB-PD fault-injection rig (`lab-mcp`) |

## Firmware Co-Design & Pre-Silicon Boot (`REQ-FW`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-FW-01` | Zero mutually exclusive SoC pinmux pad conflicts | `0` conflicts | `fw-hil-mcp` | `COLLISION` / `PINMUX_CONFLICT` | L1 | SoC vendor pinmux XML check |
| `REQ-FW-02` | Every peripheral I/O logic level matches its assigned SoC bank rail | `100%` rail match | `fw-hil-mcp` | `ERC_ERROR` / `IO_BANK_VOLTAGE_CONFLICT` | L1 | `component-truth.json` voltage cross-check |
| `REQ-FW-03` | Zero duplicate I2C 7-bit addresses or SPI CS collisions per bus segment | `0` collisions | `fw-hil-mcp` | `COLLISION` / `BUS_ADDR_COLLISION` | L1 | `dtc` compile + `i2cdetect` on `4a` |
| `REQ-FW-04` | Generated `.dts`/`.dtsi`/EC configs match netlist hash and boot in emulation | Hash equality + clean boot handshake | `fw-hil-mcp` | `REPRODUCIBILITY` / `DTS_NETLIST_DRIFT`, `TIMING` / `PRE_SILICON_BOOT_FAIL` | L1 | `Renode` / `QEMU` automated boot run |

## HDI DFM & Pre-Compliance (`REQ-DFM`)

| ID | Requirement | Target / Limit | Verifier Tool | `code` / `subcode` | Layer | External Oracle |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| `REQ-DFM-01` | All trace/space, microvia aspect ratio, annular ring, and VIPPO fit target fab | `100%` inside fab rulepack | `dfm-compliance-mcp` | `DRC_ERROR` / `HDI_FAB_CAPABILITY` | L1 | Fab vendor automated DRC upload |
| `REQ-DFM-02` | Every exposed port/button/SIM/USB has IEC 61000-4-2 ESD protection | `±8 kV` contact / `±15 kV` air class | `dfm-compliance-mcp` | `ERC_ERROR` / `PD_SINK_UNPROTECTED` | L1 | Accredited EMC lab (`L4`) |
| `REQ-DFM-03` | Output bundle includes reproducible IPC-2581/ODB++, BOM, CPL, and lockfile hashes | `100%` SHA-256 locked | `dfm-compliance-mcp` / `phone-orch` | `REPRODUCIBILITY` / `LOCKFILE_DRIFT` | L1 | `.sculta-lock.json` verification |
