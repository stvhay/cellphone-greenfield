use std::path::PathBuf;

use phone_contract::{
    ComponentTruth, DiagnosticCode, ElectricalIntent, MechanicalContract, PartRecord, PhoneBudget,
    SCULTA_LOCK_SCHEMA_VERSION, VerifierReport, VersionLockEntry, VersionLockFile,
    is_valid_iso_date, sha256_hex,
};

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("examples")
}

fn read_example(name: &str) -> String {
    std::fs::read_to_string(examples_dir().join(name))
        .unwrap_or_else(|e| panic!("failed reading {name}: {e}"))
}

#[test]
fn all_six_repo_examples_deserialize_strictly() {
    let budget: PhoneBudget =
        serde_json::from_str(&read_example("phone-v1.budget.json")).expect("PhoneBudget");
    assert_eq!(budget.device_id, "openphone-v1-evt1");
    assert_eq!(budget.security_policy.required_kill_switches.len(), 5);

    let part: PartRecord =
        serde_json::from_str(&read_example("sample-part-record.json")).expect("PartRecord");
    assert_eq!(part.mpn, "STM32U575RIT6");
    assert_eq!(part.offers.len(), 2);

    let truth: ComponentTruth =
        serde_json::from_str(&read_example("sample-component-truth.json")).expect("ComponentTruth");
    assert_eq!(truth.mpn, "OPENTITAN-EARL-GREY-REF");
    assert_eq!(truth.pins.len(), 6);

    let mech: MechanicalContract =
        serde_json::from_str(&read_example("sample-mechanical-contract.json"))
            .expect("MechanicalContract");
    assert_eq!(mech.coord_frame, "right_handed_z_up_pcb_top_center");
    assert_eq!(mech.keepouts_3d.len(), 7);

    let intent: ElectricalIntent =
        serde_json::from_str(&read_example("sample-electrical-intent.json"))
            .expect("ElectricalIntent");
    assert_eq!(intent.kill_switches.len(), 5);

    let report: VerifierReport =
        serde_json::from_str(&read_example("sample-verifier-report.json")).expect("VerifierReport");
    assert!(!report.ok);
    assert_eq!(report.errors[0].code, DiagnosticCode::ErcError);
    assert_eq!(
        report.errors[0].subcode.as_deref(),
        Some("KILLSWITCH_BACKPOWER_PATH")
    );
}

#[test]
fn diagnostic_code_count_and_silent_when_clean() {
    assert_eq!(DiagnosticCode::ALL.len(), 25);
    let clean = VerifierReport::clean("sec-arch-mcp");
    let json = clean.to_compact_json();
    assert_eq!(json["ok"], true);
    assert_eq!(json["strict_failed"], false);
    assert!(json.get("tool").is_none());
    assert!(json.get("errors").is_none());
    assert!(json.get("warnings").is_none());
}

#[test]
fn version_lockfile_roundtrip_and_drift_rejection() {
    let mut lock = VersionLockFile::new("phone-orch");
    assert_eq!(lock.schema_version, SCULTA_LOCK_SCHEMA_VERSION);
    let src_hash = sha256_hex(b"budget-v1");
    let assets_hash = sha256_hex(b"assets-v1");
    let entry = VersionLockEntry {
        date: String::from("2026-12-20"),
        source_sha256: src_hash.clone(),
        assets_sha256: Some(assets_hash.clone()),
    };

    lock.record_finalized("0.1.0", entry.clone())
        .expect("record finalized");
    // Idempotent re-finalize with identical content.
    lock.record_finalized("0.1.0", entry.clone())
        .expect("idempotent finalize");

    // Reject mutating an existing finalized version.
    let mut changed = entry.clone();
    changed.source_sha256 = sha256_hex(b"budget-v1-mutated");
    assert!(lock.record_finalized("0.1.0", changed).is_err());

    // Roundtrip JSON and confirm wire-format field parity with sculta-core.
    let json = lock.to_json_string().expect("serialize lockfile");
    let reparsed = VersionLockFile::from_json_str(&json).expect("reparse lockfile");
    assert_eq!(reparsed, lock);
    assert!(json.contains("\"schema_version\": \"1.0\""));
    assert!(json.contains("\"assets_sha256\":"));

    // Omitting assets_sha256 skips the field during serialization.
    let mut minimal = VersionLockFile::new("dfm-compliance-mcp");
    minimal
        .record_finalized(
            "1.0.0",
            VersionLockEntry {
                date: String::from("2026-12-20"),
                source_sha256: src_hash.clone(),
                assets_sha256: None,
            },
        )
        .expect("record minimal");
    let minimal_json = minimal.to_json_string().expect("serialize minimal");
    assert!(!minimal_json.contains("assets_sha256"));

    // Verify clean match, unlocked version, and all drift rejection paths.
    assert_eq!(
        reparsed
            .verify_against(
                "0.1.0",
                "final",
                Some("2026-12-20"),
                &src_hash,
                Some(&assets_hash)
            )
            .expect("clean verify"),
        Some(&entry)
    );
    assert_eq!(
        reparsed
            .verify_against("0.2.0", "draft", None, "other", None)
            .expect("unlocked version"),
        None
    );
    assert!(
        reparsed
            .verify_against(
                "0.1.0",
                "draft",
                Some("2026-12-20"),
                &src_hash,
                Some(&assets_hash)
            )
            .is_err()
    );
    assert!(
        reparsed
            .verify_against(
                "0.1.0",
                "final",
                Some("2026-12-21"),
                &src_hash,
                Some(&assets_hash)
            )
            .is_err()
    );
    assert!(
        reparsed
            .verify_against(
                "0.1.0",
                "final",
                Some("2026-12-20"),
                &sha256_hex(b"tampered"),
                Some(&assets_hash)
            )
            .is_err()
    );
    assert!(
        reparsed
            .verify_against("0.1.0", "final", Some("2026-12-20"), &src_hash, None)
            .is_err()
    );

    // Reject unsupported schema version.
    let bad = json.replace("\"1.0\"", "\"2.0\"");
    assert!(VersionLockFile::from_json_str(&bad).is_err());
}

#[test]
fn iso_date_validation_checks_calendar_and_leap_years() {
    assert!(is_valid_iso_date("2026-12-20"));
    assert!(is_valid_iso_date("2024-02-29"));
    assert!(is_valid_iso_date("2000-02-29"));
    assert!(is_valid_iso_date("1970-01-01"));

    assert!(!is_valid_iso_date("2026-02-29"));
    assert!(!is_valid_iso_date("1900-02-29"));
    assert!(!is_valid_iso_date("2026-13-01"));
    assert!(!is_valid_iso_date("2026-12-32"));
    assert!(!is_valid_iso_date("2026-00-10"));
    assert!(!is_valid_iso_date("2026-12-00"));
    assert!(!is_valid_iso_date("1969-12-31"));
    assert!(!is_valid_iso_date("not-a-date"));
    assert!(!is_valid_iso_date("2026-1-1"));
}
