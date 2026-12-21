//! `phone-orch` — Master system-level budget, lockfile, incremental cache, and
//! cross-verifier orchestrator for `cellphone-greenfield`.

pub mod mcp;
pub mod rules;
pub mod runner;
pub mod session;
pub mod topics;

pub use mcp::orch_tools;
pub use rules::{OrchBundle, TOOL_NAME, parse_input_json};
pub use runner::{
    CachedVerifierRun, DeltaSummary, OrchProofGraph, VerifierKind, evaluate_orch,
    evaluate_orch_with_cache,
};
pub use session::{OrchSession, OrchState};
