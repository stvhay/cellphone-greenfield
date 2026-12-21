//! Apache-2.0 contract types and `sculta-core` wire-compatible protocol primitives
//! for `cellphone-greenfield` tools.

pub mod budget;
pub mod diagnostic;
pub mod intent;
pub mod mcp;
pub mod mech;
pub mod meta;
pub mod part;
pub mod truth;
pub mod tx;

pub use budget::{KillSwitchDomain, OpennessTier, PhoneBudget, SecurityPolicy};
pub use diagnostic::{
    Diagnostic, DiagnosticCode, HardwareLocation, LintSummary, Severity, SuggestedFix,
    VerifierReport,
};
pub use intent::{
    BusLink, BusType, ElectricalIntent, Instance, KillSwitch, LayerClass, RotBootChain,
    TrustDomain, TrustDomainClass,
};
pub use mcp::{
    ExitCode, MAX_SCHEMA_TOKENS_PER_TOOL, McpBackend, REQUIRED_TOOLS, ToolCallResult, ToolDef,
    estimate_schema_tokens, handle_jsonrpc_value, serve_stdio, validate_tool_suite,
};
pub use mech::MechanicalContract;
pub use meta::{Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, sha256_hex};
pub use part::PartRecord;
pub use truth::{ComponentRole, ComponentTruth};
pub use tx::{TxAction, TxError, TxStack, TxStatus};
