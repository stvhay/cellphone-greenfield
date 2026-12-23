//! `rf-mcp` — Deterministic RF keepout, harmonic desense, and remote `openEMS`/`scikit-rf` verifier.

pub mod mcp;
pub mod openems;
pub mod rules;
pub mod session;
pub mod topics;

pub use mcp::rf_tools;
pub use openems::{
    BandSimMetric, LMatchSuggestion, OpenEmsConfig, RfSimResult, generate_openems_python_script,
    run_openems_remote, validate_openems_config,
};
pub use rules::{
    RfBundle, RfProofGraph, SmaLaunch, TOOL_NAME, evaluate_rf, parse_input_json, suggest_l_match,
};
pub use session::{RfSession, RfState};
