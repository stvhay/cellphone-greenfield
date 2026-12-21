//! `ee-verify-mcp` — Deterministic power, sequencing, battery safety, IR/PDN, and `ngspice` verifier.

pub mod mcp;
pub mod ngspice;
pub mod rules;
pub mod session;
pub mod topics;

pub use mcp::ee_tools;
pub use ngspice::{
    EeSimResult, NgspiceConfig, PdnModel, RailSimMetric, generate_ngspice_python_script,
    parse_ngspice_result_output, run_ngspice_on_knuth, validate_ngspice_config,
};
pub use rules::{EeBundle, EeProofGraph, RailProof, TOOL_NAME, evaluate_ee, parse_input_json};
pub use session::{EeSession, EeState};
