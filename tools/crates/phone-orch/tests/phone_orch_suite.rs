//! Comprehensive integration tests for `phone-orch`.

use std::path::PathBuf;

use phone_contract::{
    ComponentTruth, Diagnostic, DiagnosticCode, ElectricalIntent, MAX_SCHEMA_TOKENS_PER_TOOL,
    MechanicalContract, PartRecord, PhoneBudget, SCULTA_LOCK_SCHEMA_VERSION,
    SCULTA_META_SCHEMA_VERSION, ScultaMeta, Severity, TxAction, VerifierReport, VersionLockEntry,
    VersionLockFile, estimate_schema_tokens, handle_jsonrpc_value, validate_tool_suite,
};
use phone_orch::{
    OrchBundle, OrchSession, TOOL_NAME, VerifierKind, evaluate_orch, evaluate_orch_with_cache,
    orch_tools, parse_input_json,
};
use serde_json::{Value, json};
use std::collections::BTreeMap;

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../examples")
}

fn load_baseline_bundle() -> OrchBundle {
    let dir = examples_dir();
    let budget: PhoneBudget = serde_json::from_str(
        &std::fs::read_to_string(dir.join("phone-v1.budget.json")).expect("read fixture"),
    )
    .expect("parse phone-v1.budget.json");
    let intent: ElectricalIntent = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-electrical-intent.json")).expect("read fixture"),
    )
    .expect("parse sample-electrical-intent.json");
    let mechanical: MechanicalContract = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-mechanical-contract.json"))
            .expect("read fixture"),
    )
    .expect("parse sample-mechanical-contract.json");
    let truth: ComponentTruth = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-component-truth.json")).expect("read fixture"),
    )
    .expect("parse sample-component-truth.json");

    OrchBundle {
        budget,
        intent: Some(intent),
        mechanical: Some(mechanical),
        truths: vec![truth],
        part_records: Vec::new(),
        external_reports: Vec::new(),
        lockfile: None,
        lock_version: None,
        lock_status: None,
        lock_date: None,
        assets_sha256: None,
        only_verifiers: None,
        force_all: false,
    }
}

fn load_sample_part() -> PartRecord {
    let path = examples_dir().join("sample-part-record.json");
    serde_json::from_str(&std::fs::read_to_string(path).expect("read fixture"))
        .expect("parse sample-part-record")
}

#[test]
fn baseline_runs_all_six_native_verifiers_silent_clean() {
    let bundle = load_baseline_bundle();
    let (report, proof) = evaluate_orch(&bundle, true);
    assert!(
        report.is_clean(),
        "expected clean baseline, got errors={:?} warnings={:?}",
        report.errors,
        report.warnings
    );

    let compact = report.to_compact_json();
    assert_eq!(compact["ok"], json!(true));
    assert_eq!(compact["strict_failed"], json!(false));
    assert_eq!(compact["summary"], json!({ "errors": 0, "warnings": 0 }));
    assert!(compact.get("tool").is_none());
    assert!(compact.get("errors").is_none());
    assert!(compact.get("warnings").is_none());
    assert!(compact.get("metrics").is_some());
    assert!(compact.get("facts").is_some());

    for expected in [
        "sec-arch-mcp",
        "ee-verify-mcp",
        "fw-hil-mcp",
        "rf-mcp",
        "thermal-mec-mcp",
        "dfm-compliance-mcp",
    ] {
        assert!(
            proof.verifiers_run.iter().any(|v| v == expected),
            "expected {expected} to run, got {:?}",
            proof.verifiers_run
        );
    }
    assert_eq!(proof.verifiers_run.len(), 6);
    assert!(proof.verifiers_skipped.is_empty());
    let dfm = proof
        .verifier_details
        .iter()
        .find(|d| d.verifier == VerifierKind::DfmCompliance)
        .expect("dfm detail entry");
    assert_eq!(dfm.status, "ran");
    assert_eq!(proof.lockfile_status, "none");
}

#[test]
fn bare_phone_budget_auto_wraps_and_runs_dfm_only() {
    let raw =
        std::fs::read_to_string(examples_dir().join("phone-v1.budget.json")).expect("read fixture");
    let bundle = parse_input_json(&raw).expect("bare PhoneBudget parses");
    assert!(bundle.intent.is_none());
    assert!(bundle.mechanical.is_none());
    let (report, proof) = evaluate_orch(&bundle, true);
    assert!(report.is_clean());
    assert_eq!(proof.verifiers_run, vec!["dfm-compliance-mcp"]);
    assert_eq!(proof.verifiers_skipped.len(), 5);
}

#[test]
fn master_rules_catch_z_mass_bom_battery_and_deduplicate_z_overflow() {
    let mut bundle = load_baseline_bundle();
    bundle.budget.envelope.z_max_mm = 8.5;
    bundle.budget.mass_budget.max_g = 150.0;
    bundle.budget.bom_budget.target_unit_usd = 400.0;
    bundle.budget.bom_budget.max_unit_usd = 300.0;
    bundle.budget.battery.min_capacity_mah = 1000.0;

    let (report, _proof) = evaluate_orch(&bundle, true);
    assert!(report.has_errors());
    assert!(report.strict_failed);

    let z_errors: Vec<_> = report
        .errors
        .iter()
        .filter(|d| d.subcode.as_deref() == Some("Z_STACKUP_OVERFLOW"))
        .collect();
    assert_eq!(
        z_errors.len(),
        1,
        "expected Z_STACKUP_OVERFLOW to be deduplicated across master + thermal-mec-mcp"
    );
    assert_eq!(z_errors[0].code, DiagnosticCode::Overflow);

    assert!(
        report
            .errors
            .iter()
            .any(|d| d.subcode.is_none() && d.target.as_deref() == Some("mass_budget.max_g"))
    );
    assert!(
        report
            .errors
            .iter()
            .any(|d| d.subcode.is_none()
                && d.target.as_deref() == Some("bom_budget.target_unit_usd"))
    );
    assert!(report.errors.iter().any(|d| {
        d.subcode.is_none()
            && d.target
                .as_deref()
                .is_some_and(|t| t.starts_with("power_profiles."))
    }));
}

#[test]
fn bom_estimate_from_part_records_warns_and_errors_properly() {
    let part = load_sample_part(); // stocked DigiKey at qty=100 -> $6.18
    let mut bundle = load_baseline_bundle();
    bundle.part_records = vec![part.clone()];
    bundle.budget.bom_budget.volume_tier = 100;

    // Between target ($5.00) and max ($10.00) -> L2 warning only.
    bundle.budget.bom_budget.target_unit_usd = 5.0;
    bundle.budget.bom_budget.max_unit_usd = 10.0;
    let (warn_report, warn_proof) = evaluate_orch(&bundle, true);
    assert!(warn_report.ok);
    assert_eq!(warn_report.warnings.len(), 1);
    assert_eq!(warn_report.warnings[0].code, DiagnosticCode::Overflow);
    assert!(warn_report.warnings[0].subcode.is_none());
    assert_eq!(warn_proof.bom_est_usd, Some(6.18));

    // Above max ($6.00) -> L1 error.
    bundle.budget.bom_budget.target_unit_usd = 4.0;
    bundle.budget.bom_budget.max_unit_usd = 6.0;
    let (err_report, _) = evaluate_orch(&bundle, true);
    assert!(err_report.has_errors());
    assert!(
        err_report
            .errors
            .iter()
            .any(|d| d.target.as_deref() == Some("bom_budget.max_unit_usd"))
    );
}

#[test]
fn lockfile_verification_and_drift_detection() {
    let mut bundle = load_baseline_bundle();
    let (_rep, proof) = evaluate_orch(&bundle, true);

    let mut lock = VersionLockFile::new(TOOL_NAME);
    lock.record_finalized(
        &bundle.budget.revision,
        VersionLockEntry {
            date: String::from("2026-12-20"),
            source_sha256: proof.source_sha256.clone(),
            assets_sha256: proof.assets_sha256.clone(),
        },
    )
    .expect("record finalized");

    bundle.lockfile = Some(lock.clone());
    bundle.lock_date = Some(String::from("2026-12-20"));
    let (ok_report, ok_proof) = evaluate_orch(&bundle, true);
    assert!(ok_report.is_clean());
    assert_eq!(ok_proof.lockfile_status, "verified");

    // Mutate source -> LOCKFILE_DRIFT.
    bundle.budget.mass_budget.max_g = 220.0;
    let (drift_report, drift_proof) = evaluate_orch(&bundle, true);
    assert_eq!(drift_proof.lockfile_status, "drift");
    assert!(drift_report.errors.iter().any(|d| {
        d.code == DiagnosticCode::Reproducibility && d.subcode.as_deref() == Some("LOCKFILE_DRIFT")
    }));

    // Wrong date with original bundle -> LOCKFILE_DRIFT.
    let mut date_drift = load_baseline_bundle();
    date_drift.lockfile = Some(lock.clone());
    date_drift.lock_date = Some(String::from("2026-12-21"));
    let (date_rep, _) = evaluate_orch(&date_drift, true);
    assert!(
        date_rep
            .errors
            .iter()
            .any(|d| d.subcode.as_deref() == Some("LOCKFILE_DRIFT"))
    );

    // Invalid lockfile schema_version -> LOCKFILE_DRIFT.
    let mut bad_lock = lock;
    bad_lock.schema_version = String::from("9.9");
    let mut bad_bundle = load_baseline_bundle();
    bad_bundle.lockfile = Some(bad_lock);
    let (bad_rep, bad_proof) = evaluate_orch(&bad_bundle, true);
    assert_eq!(bad_proof.lockfile_status, "invalid");
    assert!(
        bad_rep
            .errors
            .iter()
            .any(|d| d.subcode.as_deref() == Some("LOCKFILE_DRIFT"))
    );
}

#[test]
fn fingerprint_cache_selective_invalidation_and_force_all() {
    let mut bundle = load_baseline_bundle();
    let mut cache = BTreeMap::new();

    let (r1, p1) = evaluate_orch_with_cache(&bundle, true, &mut cache, None);
    assert!(r1.is_clean());
    assert_eq!(p1.verifiers_run.len(), 6);
    assert!(p1.verifiers_cached.is_empty());

    // Second run with identical bundle hits cache for all 6 verifiers.
    let (_r2, p2) = evaluate_orch_with_cache(&bundle, true, &mut cache, Some(&r1));
    assert!(p2.verifiers_run.is_empty());
    assert_eq!(p2.verifiers_cached.len(), 6);

    // Mutate only part_records -> only dfm-compliance-mcp re-runs (other 5 stay cached).
    bundle.part_records = vec![load_sample_part()];
    let (_r3, p3) = evaluate_orch_with_cache(&bundle, true, &mut cache, Some(&r1));
    assert_eq!(p3.verifiers_run, vec!["dfm-compliance-mcp"]);
    assert_eq!(p3.verifiers_cached.len(), 5);

    // Mutate security_policy -> sec-arch-mcp + full-budget verifiers re-run; fw-hil-mcp stays cached.
    bundle.budget.security_policy.max_killswitch_leak_ua = Some(25.0);
    let (_r4, p4) = evaluate_orch_with_cache(&bundle, true, &mut cache, Some(&r1));
    assert!(p4.verifiers_run.iter().any(|v| v == "sec-arch-mcp"));
    assert_eq!(p4.verifiers_cached, vec!["fw-hil-mcp"]);

    // P1-1 regression: mutating budget.battery.max_charge_a MUST invalidate thermal-mec-mcp
    // (and catch THERMAL_BATT_CHARGE_LIMIT) while keeping sec-arch-mcp and fw-hil-mcp cached.
    bundle.budget.battery.max_charge_a = Some(12.0);
    let (r5, p5) = evaluate_orch_with_cache(&bundle, false, &mut cache, Some(&r1));
    assert!(
        p5.verifiers_run.iter().any(|v| v == "thermal-mec-mcp"),
        "expected thermal-mec-mcp to re-run, got run={:?} cached={:?}",
        p5.verifiers_run,
        p5.verifiers_cached
    );
    assert!(p5.verifiers_cached.iter().any(|v| v == "sec-arch-mcp"));
    assert!(p5.verifiers_cached.iter().any(|v| v == "fw-hil-mcp"));
    assert!(
        r5.errors
            .iter()
            .any(|d| d.subcode.as_deref() == Some("THERMAL_BATT_CHARGE_LIMIT")),
        "expected THERMAL_BATT_CHARGE_LIMIT, got {:?}",
        r5.errors
    );

    // force_all re-runs all 6 even without changes.
    bundle.force_all = true;
    let (_r6, p6) = evaluate_orch_with_cache(&bundle, false, &mut cache, Some(&r5));
    assert_eq!(p6.verifiers_run.len(), 6);
    assert!(p6.verifiers_cached.is_empty());
}

#[test]
fn dfm_owned_lockfile_delegates_without_false_master_drift() {
    let mut bundle = load_baseline_bundle();
    bundle.part_records = vec![load_sample_part()];
    bundle.lock_status = Some(String::from("final"));
    bundle.lock_date = Some(String::from("2026-12-20"));

    // Produce a genuine DFM-owned lockfile.
    let mut dfm_sess = dfm_compliance_mcp::DfmSession::new();
    let dfm_bundle = dfm_compliance_mcp::DfmBundle {
        budget: Some(bundle.budget.clone()),
        intent: bundle.intent.clone(),
        mechanical: bundle.mechanical.clone(),
        part_records: bundle.part_records.clone(),
        lock_status: Some(String::from("final")),
        lock_date: Some(String::from("2026-12-20")),
        ..Default::default()
    };
    let (dc, _) = dfm_sess.eval_json(&serde_json::to_string(&dfm_bundle).expect("ser"), true);
    assert_eq!(dc, 0);
    let tmp_dir = std::env::temp_dir().join(format!("phone-orch-dfm-lock-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp_dir);
    let dfm_out = tmp_dir.join("dfm.json");
    dfm_sess
        .export_to_path(&dfm_out, false, true)
        .expect("dfm export");
    let dfm_lock = VersionLockFile::from_json_str(
        &std::fs::read_to_string(format!("{}.sculta-lock.json", dfm_out.display()))
            .expect("read dfm lock"),
    )
    .expect("parse dfm lock");

    // phone-orch delegates cleanly -> exit 0, no false LOCKFILE_DRIFT.
    bundle.lockfile = Some(dfm_lock);
    let (ok_rep, ok_proof) = evaluate_orch(&bundle, true);
    assert!(ok_rep.is_clean(), "unexpected errors: {:?}", ok_rep.errors);
    assert_eq!(ok_proof.lockfile_status, "delegated:dfm-compliance-mcp");

    // Mutating fab_profile triggers real LOCKFILE_DRIFT via native DFM child.
    let mut drifted = bundle.clone();
    drifted.budget.fab_profile.min_trace_mm = 0.08;
    let (drift_rep, _) = evaluate_orch(&drifted, true);
    assert!(
        drift_rep
            .errors
            .iter()
            .any(|d| d.subcode.as_deref() == Some("LOCKFILE_DRIFT"))
    );

    // Exporting via phone-orch while holding a foreign DFM lockfile fails atomically.
    let mut orch_sess = OrchSession::new();
    let (ec, _) = orch_sess.eval_json(&serde_json::to_string(&bundle).expect("ser"), true);
    assert_eq!(ec, 0);
    let blocked_dir = tmp_dir.join("blocked");
    assert!(
        orch_sess
            .export_to_path(&blocked_dir.join("o.json"), true, true)
            .is_err()
    );
    assert!(!blocked_dir.exists());

    // Unsupported foreign tool fails master rule with LOCKFILE_DRIFT.
    let mut alien = load_baseline_bundle();
    alien.lockfile = Some(VersionLockFile::new("unknown-tool"));
    let (alien_rep, alien_proof) = evaluate_orch(&alien, true);
    assert_eq!(alien_proof.lockfile_status, "foreign_tool");
    assert!(
        alien_rep
            .errors
            .iter()
            .any(|d| d.subcode.as_deref() == Some("LOCKFILE_DRIFT"))
    );

    let _ = std::fs::remove_dir_all(&tmp_dir);
}

#[test]
fn export_lockfile_policy_rejects_draft_errors_and_bad_dates_atomically() {
    let tmp_dir = std::env::temp_dir().join(format!("phone-orch-lockpol-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp_dir);

    // Draft skips lockfile without locking revision.
    let mut draft = load_baseline_bundle();
    draft.lock_status = Some(String::from("draft"));
    draft.lock_date = Some(String::from("2026-12-20"));
    let mut s_draft = OrchSession::new();
    assert_eq!(
        s_draft
            .eval_json(&serde_json::to_string(&draft).expect("ser"), false)
            .0,
        0
    );
    let draft_out = tmp_dir.join("draft.json");
    let draft_res = s_draft
        .export_to_path(&draft_out, false, true)
        .expect("draft export");
    assert!(draft_res["lockfile"].is_null());
    assert!(!tmp_dir.join("draft.json.sculta-lock.json").exists());

    // L1 errors block finalized lockfile atomically.
    let mut bad = load_baseline_bundle();
    bad.budget.envelope.z_max_mm = 7.0;
    bad.lock_status = Some(String::from("final"));
    bad.lock_date = Some(String::from("2026-12-20"));
    let mut s_bad = OrchSession::new();
    assert_eq!(
        s_bad
            .eval_json(&serde_json::to_string(&bad).expect("ser"), false)
            .0,
        3
    );
    let err_dir = tmp_dir.join("no-err");
    assert!(
        s_bad
            .export_to_path(&err_dir.join("r.json"), true, true)
            .is_err()
    );
    assert!(!err_dir.exists());

    // Missing or invalid ISO date blocks finalized lockfile atomically.
    let mut bad_date = load_baseline_bundle();
    bad_date.lock_status = Some(String::from("final"));
    bad_date.lock_date = Some(String::from("2026-13-01"));
    let mut s_date = OrchSession::new();
    assert_eq!(
        s_date
            .eval_json(&serde_json::to_string(&bad_date).expect("ser"), false)
            .0,
        0
    );
    let date_dir = tmp_dir.join("no-date");
    assert!(
        s_date
            .export_to_path(&date_dir.join("r.json"), true, true)
            .is_err()
    );
    assert!(!date_dir.exists());

    let _ = std::fs::remove_dir_all(&tmp_dir);
}

#[test]
fn cross_verifier_dedup_prevents_double_counted_battery_and_pd_errors() {
    let mut bundle = load_baseline_bundle();
    let intent = bundle.intent.as_mut().expect("intent");
    intent.battery_protection.ovp = false;
    intent.battery_protection.usb_pd_ovp_clamp = false;

    let (report, _) = evaluate_orch(&bundle, true);
    assert_eq!(
        report.summary.errors, 3,
        "expected exactly 3 deduplicated errors, got {:?}",
        report.errors
    );
    assert_eq!(
        report
            .errors
            .iter()
            .filter(|d| d.subcode.as_deref() == Some("BATT_SAFETY_MISSING"))
            .count(),
        1
    );
    assert_eq!(
        report
            .errors
            .iter()
            .filter(|d| d.subcode.as_deref() == Some("PD_SINK_UNPROTECTED"))
            .count(),
        1
    );
    assert_eq!(
        report
            .errors
            .iter()
            .filter(|d| d.subcode.as_deref() == Some("USB_BADUSB_UNPROTECTED"))
            .count(),
        1
    );
}

#[test]
fn rejects_unknown_orch_bundle_fields_and_multiplies_bom_by_instance_qty() {
    let mut val = serde_json::to_value(load_baseline_bundle()).expect("to value");
    val["only_verifier"] = json!(["rf"]);
    assert!(parse_input_json(&val.to_string()).is_err());

    let mut bundle = load_baseline_bundle();
    let ec_inst = bundle
        .intent
        .as_ref()
        .expect("intent")
        .instances
        .iter()
        .find(|i| i.mpn == "STM32U575RIT6")
        .cloned()
        .expect("U3");
    let mut second = ec_inst;
    second.hierarchical_id = String::from("ec.ctrl.U3B");
    second.refdes = String::from("U3B");
    second.uuid = String::from("00000000-0000-5000-8000-000000000099");
    bundle
        .intent
        .as_mut()
        .expect("intent")
        .instances
        .push(second);
    let part = load_sample_part(); // $6.18 @ qty 100
    bundle.part_records = vec![part.clone(), part];
    bundle.budget.bom_budget.volume_tier = 100;
    let (_rep, proof) = evaluate_orch(&bundle, false);
    assert_eq!(proof.bom_est_usd, Some(12.36));
}

#[test]
fn native_dfm_catches_fab_capability_and_part_warnings() {
    let mut bundle = load_baseline_bundle();
    bundle.budget.fab_profile.vendor_class = String::from("nonexistent_fab_rulepack");

    let mut part = load_sample_part();
    part.lifecycle = phone_contract::part::LifecycleStatus::Nrnd;
    part.offers.truncate(1);
    part.pin_compatible_alternates = Some(Vec::new());
    bundle.part_records = vec![part];

    let (report, proof) = evaluate_orch(&bundle, true);
    assert!(report.has_errors());
    assert!(
        proof
            .verifiers_run
            .iter()
            .any(|v| v == "dfm-compliance-mcp")
    );
    assert!(report.errors.iter().any(|d| {
        d.code == DiagnosticCode::DrcError && d.subcode.as_deref() == Some("HDI_FAB_CAPABILITY")
    }));
    assert!(
        report
            .warnings
            .iter()
            .any(|d| d.subcode.as_deref() == Some("PART_EOL_NRND"))
    );
    assert!(
        report
            .warnings
            .iter()
            .any(|d| d.subcode.as_deref() == Some("SINGLE_SOURCE_CRITICAL"))
    );
}

#[test]
fn external_reports_ingest_uniformly_alongside_native_dfm() {
    let mut bundle = load_baseline_bundle();
    let dfm_diag = Diagnostic {
        code: DiagnosticCode::DrcError,
        subcode: Some(String::from("HDI_FAB_CAPABILITY")),
        severity: Severity::Error,
        target: Some(String::from("fab_profile.min_trace_mm")),
        location: None,
        message: String::from("Mock DFM violation"),
        measured: Some(0.05),
        limit: Some(0.075),
        hint: None,
        suggested_fix: None,
    };
    let dfm_report =
        VerifierReport::from_diagnostics("dfm-compliance-mcp", false, Some(7), vec![dfm_diag]);

    let custom_diag = Diagnostic {
        code: DiagnosticCode::EvidenceCompleteness,
        subcode: Some(String::from("DRIVER_MISSING_MAINLINE")),
        severity: Severity::Warning,
        target: Some(String::from("camera_sensor")),
        location: None,
        message: String::from("Mock non-DFM warning"),
        measured: None,
        limit: None,
        hint: None,
        suggested_fix: None,
    };
    let other_report =
        VerifierReport::from_diagnostics("custom-audit", false, None, vec![custom_diag]);

    bundle.external_reports = vec![dfm_report, other_report];
    let (report, proof) = evaluate_orch(&bundle, true);
    assert_eq!(proof.external_reports_ingested, 2);
    assert_eq!(report.errors.len(), 1);
    assert_eq!(
        report.errors[0].subcode.as_deref(),
        Some("HDI_FAB_CAPABILITY")
    );
    assert_eq!(report.warnings.len(), 1);
    assert_eq!(
        report.warnings[0].subcode.as_deref(),
        Some("DRIVER_MISSING_MAINLINE")
    );
    let dfm = proof
        .verifier_details
        .iter()
        .find(|d| d.verifier == VerifierKind::DfmCompliance)
        .expect("dfm detail");
    assert_eq!(dfm.status, "ran");
    assert_eq!(dfm.errors, 0);
}

#[test]
fn only_verifiers_aliases_and_deltas_and_strict_cow_rollback() {
    let mut session = OrchSession::new();
    let mut bundle = load_baseline_bundle();
    bundle.only_verifiers = Some(vec![String::from("sec-arch"), String::from("rf")]);

    let (code, _) = session.eval_json(&serde_json::to_string(&bundle).expect("read fixture"), true);
    assert_eq!(code, 0);
    let proof = session.state().last_proof.clone().expect("proof stored");
    assert_eq!(proof.verifiers_run, vec!["sec-arch-mcp", "rf-mcp"]);
    assert_eq!(proof.delta.delta_errors, 0);
    assert!(proof.delta.newly_introduced_subcodes.is_empty());

    // Strict L1 failure must roll back OrchState (revision stays 1, cache unchanged).
    let mut bad = bundle.clone();
    bad.budget.envelope.z_max_mm = 7.0;
    let (fail_code, fail_payload) =
        session.eval_json(&serde_json::to_string(&bad).expect("read fixture"), true);
    assert_eq!(fail_code, 3);
    assert_eq!(fail_payload["strict_failed"], json!(true));
    assert_eq!(
        session
            .state()
            .last_proof
            .as_ref()
            .expect("read fixture")
            .z_worst_case_max_mm,
        proof.z_worst_case_max_mm
    );

    // Non-strict evaluation commits and populates delta.
    let (ns_code, _) =
        session.eval_json(&serde_json::to_string(&bad).expect("read fixture"), false);
    assert_eq!(ns_code, 3);
    let fail_proof = session.state().last_proof.clone().expect("read fixture");
    assert_eq!(fail_proof.delta.delta_errors, 1);
    assert_eq!(
        fail_proof.delta.newly_introduced_subcodes,
        vec!["Z_STACKUP_OVERFLOW"]
    );

    // Fixing error produces resolved_subcodes delta.
    let (fix_code, _) =
        session.eval_json(&serde_json::to_string(&bundle).expect("read fixture"), true);
    assert_eq!(fix_code, 0);
    let fix_proof = session.state().last_proof.clone().expect("read fixture");
    assert_eq!(fix_proof.delta.delta_errors, -1);
    assert_eq!(
        fix_proof.delta.resolved_subcodes,
        vec!["Z_STACKUP_OVERFLOW"]
    );

    // Unknown verifier alias returns exit 1.
    let mut unknown = bundle;
    unknown.only_verifiers = Some(vec![String::from("nonexistent-verifier")]);
    let (bad_code, _) = session.eval_json(
        &serde_json::to_string(&unknown).expect("read fixture"),
        true,
    );
    assert_eq!(bad_code, 1);
}

#[test]
fn mcp_four_verb_contract_token_budget_and_export_sidecars() {
    let tools = orch_tools();
    let est_tokens =
        validate_tool_suite(&tools, MAX_SCHEMA_TOKENS_PER_TOOL).expect("valid 4-verb MCP suite");
    let raw_tools = serde_json::to_string(&tools).expect("read fixture");
    assert!(
        est_tokens <= MAX_SCHEMA_TOKENS_PER_TOOL,
        "tools/list tokens {est_tokens} (chars {}) exceed 1000",
        raw_tools.len()
    );
    assert_eq!(estimate_schema_tokens(&tools), est_tokens);

    let mut session = OrchSession::new();
    let init = handle_jsonrpc_value(
        &mut session,
        json!({"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}),
    )
    .expect("init response");
    assert_eq!(init["result"]["serverInfo"]["name"], json!(TOOL_NAME));

    let mut bundle = load_baseline_bundle();
    bundle.lock_status = Some(String::from("final"));
    bundle.lock_date = Some(String::from("2026-12-20"));
    let eval_resp = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "eval",
                "arguments": { "code": serde_json::to_string(&bundle).expect("read fixture"), "strict": true }
            }
        }),
    )
    .expect("eval resp");
    assert_eq!(eval_resp["result"]["isError"], json!(false));

    let inspect_topic = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": { "name": "inspect", "arguments": { "topic": "lockfile" } }
        }),
    )
    .expect("topic resp");
    assert_eq!(inspect_topic["result"]["isError"], json!(false));

    let _ = session
        .tx(TxAction::Checkpoint, Some(String::from("v1")))
        .expect("read fixture");

    let tmp_dir = std::env::temp_dir().join(format!("phone-orch-test-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp_dir);
    let out_file = tmp_dir.join("bundle-report.json");

    let export_resp = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "export",
                "arguments": { "path": out_file.display().to_string(), "emit_meta": true, "emit_lock": true }
            }
        }),
    )
    .expect("export resp");
    assert_eq!(export_resp["result"]["isError"], json!(false));

    let meta_path = format!("{}.sculta-meta.json", out_file.display());
    let lock_path = format!("{}.sculta-lock.json", out_file.display());
    let meta: ScultaMeta =
        serde_json::from_str(&std::fs::read_to_string(&meta_path).expect("read fixture"))
            .expect("read fixture");
    assert_eq!(meta.schema_version, SCULTA_META_SCHEMA_VERSION);
    assert_eq!(
        meta.keepouts_3d.len(),
        bundle
            .mechanical
            .as_ref()
            .expect("read fixture")
            .keepouts_3d
            .len()
    );
    let meta_val: Value =
        serde_json::from_str(&std::fs::read_to_string(&meta_path).expect("read fixture"))
            .expect("read fixture");
    if let Some(first) = meta_val["keepouts_3d"].as_array().and_then(|a| a.first()) {
        assert_eq!(first.as_object().expect("read fixture").len(), 3);
    }

    let lock =
        VersionLockFile::from_json_str(&std::fs::read_to_string(&lock_path).expect("read fixture"))
            .expect("valid exported lockfile");
    assert_eq!(lock.schema_version, SCULTA_LOCK_SCHEMA_VERSION);
    assert_eq!(lock.tool, TOOL_NAME);
    assert_eq!(lock.versions[&bundle.budget.revision].date, "2026-12-20");

    // Sidecar extension collision guard.
    assert!(
        session
            .export_to_path(&PathBuf::from(&lock_path), false, true)
            .is_err()
    );

    let _ = std::fs::remove_dir_all(&tmp_dir);
}

#[test]
fn registered_subcodes_match_contract_md_exact_52() {
    use std::collections::BTreeSet;

    let contract_path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../CONTRACT.md");
    let contract = std::fs::read_to_string(&contract_path).expect("read CONTRACT.md");

    let (_, section) = contract.split_once("## 4. ").expect("diagnostic registry");
    let (section, _) = section.split_once("## 5. ").expect("end of registry");
    let mut from_contract = BTreeSet::new();
    for line in section.lines() {
        if let Some(row) = line.strip_prefix("| `")
            && let Some((subcode, rest)) = row.split_once("` | `")
            && let Some((code, _)) = rest.split_once('`')
        {
            assert!(
                from_contract.insert((subcode, code)),
                "duplicate subcode `{subcode}`"
            );
        }
    }
    assert_eq!(from_contract.len(), 52);

    let from_rust: BTreeSet<_> = phone_orch::runner::REGISTERED_SUBCODES
        .iter()
        .map(|&(sub, code)| (sub, code.as_str()))
        .collect();
    assert_eq!(
        from_rust.len(),
        phone_orch::runner::REGISTERED_SUBCODES.len()
    );
    assert_eq!(from_rust, from_contract);
}

#[test]
fn same_verifier_distinct_messages_preserved_and_cross_verifier_deduped() {
    // Same verifier (`dfm-compliance-mcp`) emitting width AND height overrun on the same target
    // (`mechanical.board_outline_mm`) must preserve BOTH diagnostics.
    let mut bundle = load_baseline_bundle();
    if let Some(mech) = bundle.mechanical.as_mut() {
        mech.board_outline_mm.outer_polygon =
            vec![[-45.0, 0.0], [45.0, 0.0], [45.0, 175.0], [-45.0, 175.0]];
    }
    let (outline_report, _) = evaluate_orch(&bundle, false);
    let outline_errs: Vec<_> = outline_report
        .errors
        .iter()
        .filter(|d| {
            d.subcode.as_deref() == Some("HDI_FAB_CAPABILITY")
                && d.target.as_deref() == Some("mechanical.board_outline_mm")
        })
        .collect();
    assert_eq!(
        outline_errs.len(),
        2,
        "expected both width and height outline errors preserved, got {:?}",
        outline_errs
    );
    assert_ne!(outline_errs[0].message, outline_errs[1].message);

    // Different sources (`external:0` vs `external:1`) sharing `(code, subcode, target)` must dedup
    // and keep the first diagnostic.
    let mut cross = load_baseline_bundle();
    let d1 = Diagnostic {
        code: DiagnosticCode::DrcError,
        subcode: Some(String::from("HDI_FAB_CAPABILITY")),
        severity: Severity::Error,
        target: Some(String::from("shared.target")),
        location: None,
        message: String::from("first external message"),
        measured: None,
        limit: None,
        hint: None,
        suggested_fix: None,
    };
    let mut d2 = d1.clone();
    d2.message = String::from("second external message");
    cross.external_reports = vec![
        VerifierReport::from_diagnostics("ext-a", false, None, vec![d1]),
        VerifierReport::from_diagnostics("ext-b", false, None, vec![d2]),
    ];
    let (cross_rep, _) = evaluate_orch(&cross, false);
    let shared_errs: Vec<_> = cross_rep
        .errors
        .iter()
        .filter(|d| d.target.as_deref() == Some("shared.target"))
        .collect();
    assert_eq!(shared_errs.len(), 1);
    assert_eq!(shared_errs[0].message, "first external message");

    let mut error = shared_errs[0].clone();
    error.message = String::from("definitive error");
    let mut warning = error.clone();
    warning.severity = Severity::Warning;
    warning.message = String::from("early warning");
    for pair in [[&warning, &error], [&error, &warning]] {
        cross.external_reports = pair
            .into_iter()
            .enumerate()
            .map(|(index, diag)| {
                VerifierReport::from_diagnostics(
                    format!("ext-{index}"),
                    false,
                    None,
                    vec![diag.clone()],
                )
            })
            .collect();
        let (report, _) = evaluate_orch(&cross, true);
        let found: Vec<_> = report
            .errors
            .iter()
            .chain(&report.warnings)
            .filter(|diag| diag.target == error.target)
            .collect();
        assert_eq!(found, vec![&error]);
        assert!(report.strict_failed);
    }
}

#[test]
fn delta_summary_tracks_none_subcodes() {
    let mut session = OrchSession::new();
    let clean = load_baseline_bundle();
    assert_eq!(
        session
            .eval_json(&serde_json::to_string(&clean).expect("ser"), false)
            .0,
        0
    );

    let mut mass_fail = clean.clone();
    mass_fail.budget.mass_budget.max_g = 100.0;
    assert_eq!(
        session
            .eval_json(&serde_json::to_string(&mass_fail).expect("ser"), false)
            .0,
        3
    );
    let fail_proof = session.state().last_proof.clone().expect("proof");
    assert_eq!(fail_proof.delta.delta_errors, 1);
    assert_eq!(
        fail_proof.delta.newly_introduced_subcodes,
        vec!["code:OVERFLOW"]
    );

    assert_eq!(
        session
            .eval_json(&serde_json::to_string(&clean).expect("ser"), true)
            .0,
        0
    );
    let fix_proof = session.state().last_proof.clone().expect("proof");
    assert_eq!(fix_proof.delta.delta_errors, -1);
    assert_eq!(fix_proof.delta.resolved_subcodes, vec!["code:OVERFLOW"]);
}

#[test]
fn external_reports_strip_invalid_subcodes_and_preserve_original_findings() {
    let mut bundle = load_baseline_bundle();
    let bogus_a = Diagnostic {
        code: DiagnosticCode::ErcError,
        subcode: Some(String::from("TOTALLY_FAKE_SUBCODE")),
        severity: Severity::Warning,
        target: Some(String::from("net.foo")),
        location: None,
        message: String::from("unregistered subcode A"),
        measured: None,
        limit: None,
        hint: None,
        suggested_fix: None,
    };
    let bogus_b = Diagnostic {
        code: DiagnosticCode::DrcError,
        subcode: Some(String::from("KILLSWITCH_BACKPOWER_PATH")),
        severity: Severity::Error,
        target: Some(String::from("kill_sw_cell")),
        location: None,
        message: String::from("wrong code family"),
        measured: None,
        limit: None,
        hint: None,
        suggested_fix: None,
    };
    let valid = Diagnostic {
        code: DiagnosticCode::ErcError,
        subcode: Some(String::from("KILLSWITCH_BACKPOWER_PATH")),
        target: Some(String::from("valid.switch")),
        message: String::from("valid code family"),
        ..bogus_b.clone()
    };
    bundle.external_reports = vec![VerifierReport::from_diagnostics(
        "third-party",
        false,
        None,
        vec![bogus_a, bogus_b, valid],
    )];

    let (report, _) = evaluate_orch(&bundle, true);
    assert!(report.has_errors());
    assert!(report.strict_failed);
    let ev_errs: Vec<_> = report
        .errors
        .iter()
        .filter(|d| d.code == DiagnosticCode::EvidenceCompleteness)
        .collect();
    assert_eq!(
        ev_errs.len(),
        2,
        "expected 2 EvidenceCompleteness errors, got {:?}",
        ev_errs
    );
    assert!(ev_errs.iter().all(|d| d.subcode.is_none()));
    assert!(
        ev_errs
            .iter()
            .any(|d| d.message.contains("TOTALLY_FAKE_SUBCODE") && d.message.contains("net.foo"))
    );
    assert!(
        ev_errs
            .iter()
            .any(|d| d.message.contains("KILLSWITCH_BACKPOWER_PATH")
                && d.message.contains("kill_sw_cell"))
    );
    for (message, subcode) in [
        ("unregistered subcode A", None),
        ("wrong code family", None),
        ("valid code family", Some("KILLSWITCH_BACKPOWER_PATH")),
    ] {
        let original = report
            .errors
            .iter()
            .chain(&report.warnings)
            .find(|d| d.message == message)
            .expect("original diagnostic");
        assert_eq!(original.subcode.as_deref(), subcode);
    }
}

#[test]
fn draft_reexport_archives_final_lockfile_and_no_lock_reports_presence() {
    let tmp_dir =
        std::env::temp_dir().join(format!("phone-orch-stale-lock-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp_dir);
    let out_path = tmp_dir.join("report.json");
    let lock_path = tmp_dir.join("report.json.sculta-lock.json");

    // 1. Final export writes lockfile.
    let mut final_b = load_baseline_bundle();
    final_b.lock_status = Some(String::from("final"));
    final_b.lock_date = Some(String::from("2026-12-20"));
    let mut s_final = OrchSession::new();
    assert_eq!(
        s_final
            .eval_json(&serde_json::to_string(&final_b).expect("ser"), true)
            .0,
        0
    );
    s_final
        .export_to_path(&out_path, false, true)
        .expect("final export");
    let finalized = std::fs::read(&lock_path).expect("finalized lockfile");
    let stale_path = tmp_dir.join("report.json.sculta-lock.json.stale");

    // Draft archives the active lockfile and keeps reporting its removal from the active path.
    let mut draft_b = load_baseline_bundle();
    draft_b.lock_status = Some(String::from("draft"));
    draft_b.lock_date = Some(String::from("2026-12-20"));
    let mut s_draft = OrchSession::new();
    assert_eq!(
        s_draft
            .eval_json(&serde_json::to_string(&draft_b).expect("ser"), false)
            .0,
        0
    );
    for (path, present) in [
        (out_path.clone(), true),
        (tmp_dir.join("fresh.json"), false),
    ] {
        let result = s_draft
            .export_to_path(&path, false, false)
            .expect("no-lock export");
        assert_eq!(result["facts"]["stale_lockfile_present"], present);
        let report: Value = serde_json::from_slice(&std::fs::read(path).expect("export output"))
            .expect("parse fixture");
        assert_eq!(report["report"]["facts"]["stale_lockfile_present"], present);
    }
    assert_eq!(
        std::fs::read(&lock_path).expect("read active lockfile"),
        finalized
    );
    let res1 = s_draft
        .export_to_path(&out_path, false, true)
        .expect("draft re-export");
    assert!(!lock_path.exists());
    assert!(res1["lockfile"].is_null());
    assert_eq!(res1["stale_lockfile_removed"], json!(true));

    assert_eq!(
        std::fs::read(&stale_path).expect("read archived lockfile"),
        finalized
    );

    // Repeating a draft export leaves the archive intact.
    let res2 = s_draft
        .export_to_path(&out_path, false, true)
        .expect("second draft export");
    assert!(res2.get("stale_lockfile_removed").is_none());
    let result = s_draft
        .export_to_path(&out_path, false, false)
        .expect("no-lock with archive");
    assert_eq!(result["facts"]["stale_lockfile_present"], true);

    s_final
        .export_to_path(&out_path, false, true)
        .expect("new final export");
    let before = std::fs::read(&out_path).expect("read report");
    assert!(s_draft.export_to_path(&out_path, false, true).is_err());
    assert_eq!(std::fs::read(&out_path).expect("read report"), before);
    assert_eq!(
        std::fs::read(&lock_path).expect("read active lockfile"),
        finalized
    );
    assert_eq!(
        std::fs::read(&stale_path).expect("read archived lockfile"),
        finalized
    );

    let _ = std::fs::remove_dir_all(&tmp_dir);
}

#[test]
fn source_digest_is_invariant_under_input_permutations() {
    use phone_orch::rules::compute_source_sha256;

    let mut bundle = load_baseline_bundle();
    let truth = bundle.truths[0].clone();
    let part = load_sample_part();
    for suffix in ["Z", "A", "M"] {
        let mut entry = truth.clone();
        entry.manufacturer = format!("{}-{suffix}", truth.manufacturer);
        bundle.truths.push(entry);
        let mut entry = part.clone();
        entry.manufacturer = format!("{}-{suffix}", part.manufacturer);
        bundle.part_records.push(entry);
    }
    let digest = compute_source_sha256(&bundle);
    bundle.truths.reverse();
    assert_eq!(compute_source_sha256(&bundle), digest);
    bundle.part_records.rotate_left(1);
    assert_eq!(compute_source_sha256(&bundle), digest);
    bundle.part_records[0].manufacturer.push('x');
    assert_ne!(compute_source_sha256(&bundle), digest);
}

#[test]
fn rev_a_blob_disclosures_survive_native_orchestration_and_cache() {
    let carrier = examples_dir().join("../designs/phase4a-carrier");
    let release = carrier.join("rev-a-release");
    let mut bundle = load_baseline_bundle();
    bundle.budget = serde_json::from_slice(
        &std::fs::read(release.join("phone-budget.json")).expect("read release budget"),
    )
    .expect("parse fixture");
    bundle.intent = serde_json::from_slice(
        &std::fs::read(release.join("electrical-intent.json")).expect("read release intent"),
    )
    .expect("parse fixture");
    bundle.truths = [
        carrier.join("truths/rk3588s.component-truth.json"),
        carrier.join("truths/eg25ggb-minipcie.component-truth.json"),
        release.join("truths/lbee5hy1mw-230.component-truth.json"),
    ]
    .iter()
    .map(|p| {
        serde_json::from_slice(&std::fs::read(p).expect("read component truth"))
            .expect("parse component truth")
    })
    .collect();
    bundle.only_verifiers = Some(vec![String::from("sec-arch")]);
    let mut cache = BTreeMap::new();
    let (report, _) = evaluate_orch_with_cache(&bundle, false, &mut cache, None);
    let disclosures = report.facts["blob_disclosures"]
        .as_array()
        .expect("security facts");
    let names: std::collections::BTreeSet<_> = disclosures
        .iter()
        .map(|d| d["blob_name"].as_str().expect("blob name"))
        .collect();
    assert_eq!(
        names,
        [
            "brcmfmac43455-sdio.bin",
            "eg25g_mdm9207_modem_fw",
            "mali_csffw.bin",
            "rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.16.bin",
        ]
        .into_iter()
        .collect()
    );
    assert_eq!(disclosures.len(), 4);
    let tier = report.facts["allowed_by_tier"]
        .as_array()
        .expect("tier disclosures");
    assert_eq!(tier.len(), 1);
    assert_eq!(tier[0]["blob_name"], "brcmfmac43455-sdio.bin");
    assert_eq!(tier[0]["status"], "allowed_by_tier");
    assert_eq!(
        report.facts["blob_disclosures"],
        cache["sec-arch-mcp"].report.facts["blob_disclosures"]
    );
    let (cached, _) = evaluate_orch_with_cache(&bundle, false, &mut cache, None);
    assert_eq!(
        cached.facts["blob_disclosures"],
        report.facts["blob_disclosures"]
    );
    assert_eq!(
        cached.facts["allowed_by_tier"],
        report.facts["allowed_by_tier"]
    );

    bundle.only_verifiers = Some(vec![String::from("dfm")]);
    let (skipped, _) = evaluate_orch_with_cache(&bundle, false, &mut cache, None);
    assert!(!skipped.facts.contains_key("blob_disclosures"));
    assert!(!skipped.facts.contains_key("allowed_by_tier"));
}
