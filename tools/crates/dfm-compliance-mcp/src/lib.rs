//! `dfm-compliance-mcp` library entrypoints.

pub mod manifest;
pub mod mcp;
pub mod rules;
pub mod session;
pub mod topics;

pub use manifest::{FabBundleManifest, build_fab_manifest};
pub use mcp::dfm_tools;
pub use rules::{
    ComplianceChecks, DfmBundle, DfmProofGraph, EsdPort, PcbDfmMetrics, TOOL_NAME, evaluate_dfm,
    parse_input_json,
};
pub use session::{DfmSession, DfmState};
