//! Lazy reference topics returned by `sec-arch-mcp inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "sec-arch-mcp L1 rules (CONTRACT.md §4.6):\n\
             - BASEBAND_DMA_EXPOSED (ERC_ERROR): multi-hop un-gated DMA/PCIe path from baseband/untrusted radio to AP.\n\
             - KILLSWITCH_BACKPOWER_PATH (ERC_ERROR): missing switch, duplicate switch_id, empty/duplicate/shared/core-sink cut_rails, unisolated_signals, unisolated I2S/GPIO/UART/SDIO/USB bus_links or baseband PCM/RI pinmux crossing killed <-> non-killed domains, writable EC state, disallowed/danger-named AP<->EC opcode, or un-isolated ESD-clamp pin.\n\
             - KILLSWITCH_BUS_HANG (ERC_ERROR): shared I2C/SPI link or pinmux bus_id crossing killed <-> active domain without isolator.\n\
             - ROT_BOOTCHAIN_BROKEN (UNCONNECTED): missing discrete open RoT, AP link, measured_boot, anti_rollback_counters, invalid boot_nor_mux handoff/FSPI/instance/pinmux/bus_link contract, or EC opcode bypassing RoT/boot policy.\n\
             - ERRATA_UNMITIGATED (EVIDENCE_COMPLETENESS): ec_i2c1_sda_hold_ns < 100 ns violating TI INA232 (U30, 0x4a) t_HD;DAT hold time.\n\
             - IO_BANK_VOLTAGE_CONFLICT (ERC_ERROR): AP<->EC I2C io_voltage_v outside [1.7, 1.9] V.\n\
             - BUS_ADDR_COLLISION (COLLISION): invalid, duplicate, missing, or non-canonical D4 EC opcode or AP<->EC bus_id/target_addr_7bit mismatch.\n\
             - BATT_SAFETY_MISSING (ERC_ERROR): EC opcode relaxing JEITA/OVP limits.\n\
             - DEBUG_PORT_UNFUSED (ASSET_INTEGRITY): debug_fuse_locked=false or unfused JTAG/SWD/debug link.\n\
             - SENSITIVE_TRACE_EXPOSED (CLEARANCE): boot_flash_layer or RoT/debug bus_link routed on outer PCB layer.\n\
             - USB_BADUSB_UNPROTECTED (ERC_ERROR): usb_pd_ovp_clamp=false or un-gated DMA on external_io link.\n\
             - BLOB_POLICY_VIOLATION / SILICON_NDA_LOCKED (ASSET_INTEGRITY): tier exceeds role ceiling (core<=O1, radio<=O2), NDA required, or non-redistributable blob.",
        ),
        "openness" => Some(
            "O0-O4 openness policy (ADR 0004) & B0-B4 blob severity ladder (ADR 0006, ADR 0007):\n\
             - O0: open RTL + docs + open firmware (preferred; RoT default).\n\
             - O1: closed RTL + public TRM + zero-NDA mainline open driver (AP/EC floor).\n\
             - O2: public docs + redistributable signed blobs (isolated baseband/Wi-Fi/GNSS only).\n\
             - O3/O4: vendor non-redistributable blobs, out-of-tree SDK, NDA, or black-box (BLOCKED).\n\
             - B0: no binary blob (or reproducible open build).\n\
             - B1: boot-only static PHY/DDR init (boot_init_once, dma_capable=false); core exception requires allowed_blob_exceptions[] + adr_ref and ALWAYS emits warning + facts.blob_disclosures[].\n\
             - B2: redistributable signed isolated-coprocessor/peripheral runtime firmware; allowed on isolated peripherals behind kill switch, and on AP only via explicit ADR exception requiring redistributable=true, runtime_isolated_coprocessor, dma_capable=false, and warning surfacing.\n\
             - B3: host-privileged, DMA-capable, system-controller (TIFS/SYSFW/ELE), or non-redistributable runtime blob (BLOCKED).\n\
             - B4: NDA-locked / opaque / unauditable black-box blob (UNCONDITIONALLY BLOCKED).",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Either bare ElectricalIntent (schemas/electrical-intent.schema.json; uses v1 default SecurityPolicy),\n\
             - Or SecArchBundle: { \"intent\": ElectricalIntent, \"policy\": SecurityPolicy?, \"component_truths\": ComponentTruth[] }.\n\
             - Optional supplemental Rev B keys (or CLI flags --boot-nor-mux / --ec-protocol): \"boot_nor_mux\" (BootNorMuxSpec), \"ec_protocol\" (EcProtocolSpec).",
        ),
        "threat_model" => Some(
            "v1 threats enforced: (1) compromised cellular baseband DMA, (2) malicious OS bypassing kill switches,\n\
             (3) evil-maid probing outer-layer RoT/boot traces or unfused JTAG/SWD, (4) hostile USB-C OVP/BadUSB,\n\
             (5) supply-chain NDA/proprietary blobs violating O0-O2 policy.",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "openness", "input_schema", "threat_model"];
