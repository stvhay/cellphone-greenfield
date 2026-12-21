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

pub use budget::{BlobException, KillSwitchDomain, OpennessTier, PhoneBudget, SecurityPolicy};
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
pub use meta::{
    Keepout3D, SCULTA_LOCK_SCHEMA_VERSION, SCULTA_META_SCHEMA_VERSION, ScultaMeta,
    VersionLockEntry, VersionLockFile, is_valid_iso_date, sha256_hex,
};
pub use part::PartRecord;
pub use truth::{BlobEntry, BlobExecutionStage, BlobSeverity, ComponentRole, ComponentTruth};
pub use tx::{TxAction, TxError, TxStack, TxStatus};

#[cfg(test)]
mod phase0_conformance_tests {
    use super::PartRecord;
    use std::path::PathBuf;

    #[test]
    fn phase0_live_part_records_deserialize_strictly() {
        let dir =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../examples/phase0-sourcing");
        let mut count = 0usize;
        let mut entries: Vec<PathBuf> = std::fs::read_dir(&dir)
            .expect("read examples/phase0-sourcing")
            .filter_map(|e| e.ok().map(|x| x.path()))
            .filter(|p| {
                p.file_name()
                    .and_then(|n| n.to_str())
                    .is_some_and(|n| n.ends_with(".part-record.json"))
            })
            .collect();
        entries.sort();
        for path in entries {
            let raw = std::fs::read_to_string(&path).expect("read part-record snapshot");
            let rec: PartRecord = serde_json::from_str(&raw).unwrap_or_else(|e| {
                panic!("strict deserialize failed for {}: {e}", path.display())
            });
            assert_eq!(rec.schema_version, "0.1.0");
            assert!(!rec.offers.is_empty(), "{}", path.display());
            assert_eq!(rec.provenance.snapshot_sha256.len(), 64);
            count += 1;
        }
        assert!(
            count >= 1,
            "expected at least one Phase 0 PartRecord snapshot"
        );
    }
}
