//! Lazy reference topics returned by `fw-hil-mcp inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "fw-hil-mcp L1 rules (CONTRACT.md §4.7):\n\
             - PINMUX_CONFLICT (COLLISION): duplicate pad_id assignment, or ComponentTruth pin mux_functions excludes assigned signal/mux_mode.\n\
             - IO_BANK_VOLTAGE_CONFLICT (ERC_ERROR): bank_rail missing from power_rails[], peer_io_v outside rail tolerance (max 5%), or rail peak exceeds ComponentTruth pin abs_max_v.\n\
             - BUS_ADDR_COLLISION (COLLISION): >=2 distinct peripherals share (bus_id, normalized i2c_addr_7bit) or SPI chip-select (CS/SS/NSS) signal on the same bus.\n\
             - DTS_NETLIST_DRIFT (REPRODUCIBILITY): existing_dts lacks source_sha256 or its SHA-256 differs from generated DTS, or expected_dts_sha256 mismatches.\n\
             - PRE_SILICON_BOOT_FAIL (TIMING): dtc, qemu-system-aarch64, or Renode smoke check failed in sim_results or live HIL run.",
        ),
        "hil" => Some(
            "Remote dtc + QEMU + Renode HIL execution (ADR 0005):\n\
             - Host: remote x86_64 Linux Docker host configured via CG_SOLVER_HOST. Image: cellphone-solvers:v0.1.0.\n\
             - Transport: ephemeral `ssh -o BatchMode=yes -o ConnectTimeout=5 <host> docker run --rm -i --cpus <n> --memory <mem> <image> python3 -`.\n\
             - Stages: (1) dtc 1.7.0 `-I dts -O dtb` (fails on any stderr warning) + round-trip source_sha256 check;\n\
                       (2) qemu-system-aarch64 8.2.2 virt/cortex-a53 bare-metal FDT magic check @ 0x44000000 -> PL011 UART + PSCI SYSTEM_OFF;\n\
                       (3) Renode v1.17.1 headless stm32f4.repl EC platform smoke check.",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Bare ElectricalIntent (schemas/electrical-intent.schema.json),\n\
             - Or FwHilBundle: { \"intent\": ElectricalIntent, \"truths\"?: ComponentTruth[], \"existing_dts\"?: string, \"expected_dts_sha256\"?: string, \"sim_results\"?: FwHilSimResult, \"hil\"?: HilConfig }.",
        ),
        "codegen" => Some(
            "Deterministic codegen outputs:\n\
             - `.dts` (/dts-v1/;): sorted /regulators, sorted bus/peripheral nodes with matching @addr & reg = <0x..>, /rot-boot-chain, /kill-switches; compiles warning-free with `dtc`.\n\
             - `ec-zephyr.overlay`: Zephyr EC devicetree overlay for kill-switch rails/GPIOs and read-only telemetry bindings.\n\
             - `generated_dts_sha256`: lowercase 64-hex SHA-256 recorded in report.facts.",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "hil", "input_schema", "codegen"];
