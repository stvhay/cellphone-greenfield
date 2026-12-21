//! `sec-arch-mcp` library entrypoints.

pub mod mcp;
pub mod rules;
pub mod session;
pub mod topics;

pub use mcp::sec_arch_tools;
pub use rules::{
    DmaExposurePath, KillSwitchAuditEntry, SecArchBundle, SecurityProofGraph, TOOL_NAME,
    evaluate_security, parse_input_json,
};
pub use session::{SecArchSession, SecArchState};
