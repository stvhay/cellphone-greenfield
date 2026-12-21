//! `fw-hil-mcp` — Deterministic pinmux, IO bank voltage, bus address, DTS/EC codegen,
//! and remote `dtc`/`QEMU`/`Renode` HIL verifier.

pub mod codegen;
pub mod hil;
pub mod mcp;
pub mod rules;
pub mod session;
pub mod topics;

pub use codegen::{
    GeneratedArtifacts, escape_dts_string, generate_dts, generate_ec_overlay, normalize_i2c_addr,
    sanitize_dts_ident,
};
pub use hil::{
    FwHilSimResult, HilConfig, RESULT_BEGIN, RESULT_END, generate_hil_python_script,
    parse_hil_result, run_hil_on_knuth, validate_hil_config,
};
pub use mcp::fw_hil_tools;
pub use rules::{FwHilBundle, FwHilProofGraph, TOOL_NAME, evaluate_fw_hil, parse_input_json};
pub use session::{FwHilSession, FwHilState};
