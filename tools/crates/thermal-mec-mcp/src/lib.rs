//! `thermal-mec-mcp` — Deterministic mechanical stackup, FPC bend, assembly, acoustic,
//! and remote `ElmerSolver`/`CalculiX` thermal verifier.

pub mod elmer;
pub mod mcp;
pub mod rules;
pub mod session;
pub mod topics;

pub use elmer::{
    ElmerConfig, ThermalSimResult, generate_elmer_python_script, parse_elmer_stdout,
    run_elmer_on_knuth, validate_elmer_config,
};
pub use mcp::thermal_mec_tools;
pub use rules::{
    AcousticSeal, AssemblyCheckSummary, FpcCheckSummary, StackupSummary, TOOL_NAME,
    ThermalMecBundle, ThermalMecProofGraph, ThermalSummary, evaluate_thermal_mec, parse_input_json,
};
pub use session::{ThermalMecSession, ThermalMecState};
