//! Integration test suite for `dfm-compliance-mcp`.

use std::path::PathBuf;

use dfm_compliance_mcp::manifest::{BomRow, CplStubRow, FabArtifactEntry};
use dfm_compliance_mcp::rules::compute_source_sha256;
use dfm_compliance_mcp::{
    ComplianceChecks, DfmBundle, DfmSession, EsdPort, PcbDfmMetrics, TOOL_NAME, build_fab_manifest,
    dfm_tools, evaluate_dfm, parse_input_json,
};
use phone_contract::budget::StackupType;
use phone_contract::part::LifecycleStatus;
use phone_contract::{
    DiagnosticCode, ElectricalIntent, MAX_SCHEMA_TOKENS_PER_TOOL, MechanicalContract, PartRecord,
    PhoneBudget, ScultaMeta, TxAction, VersionLockEntry, VersionLockFile, handle_jsonrpc_value,
    validate_tool_suite,
};
use serde_json::{Value, json};

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../examples")
}

fn load_budget() -> PhoneBudget {
    let raw =
        std::fs::read_to_string(examples_dir().join("phone-v1.budget.json")).expect("read budget");
    serde_json::from_str(&raw).expect("parse budget")
}

fn load_intent() -> ElectricalIntent {
    let raw = std::fs::read_to_string(examples_dir().join("sample-electrical-intent.json"))
        .expect("read intent");
    serde_json::from_str(&raw).expect("parse intent")
}

fn load_mech() -> MechanicalContract {
    let raw = std::fs::read_to_string(examples_dir().join("sample-mechanical-contract.json"))
        .expect("read mech");
    serde_json::from_str(&raw).expect("parse mech")
}

fn load_part() -> PartRecord {
    let raw =
        std::fs::read_to_string(examples_dir().join("sample-part-record.json")).expect("read part");
    serde_json::from_str(&raw).expect("parse part")
}

fn baseline_bundle() -> DfmBundle {
    DfmBundle {
        budget: Some(load_budget()),
        intent: Some(load_intent()),
        mechanical: Some(load_mech()),
        part_records: vec![load_part()],
        ..Default::default()
    }
}

fn temp_test_dir(name: &str) -> PathBuf {
    let dir =
        std::env::temp_dir().join(format!("dfm-compliance-mcp-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).expect("create temp dir");
    dir
}

#[test]
fn clean_v1_baseline_is_silent_when_clean() {
    let bundle = baseline_bundle();
    let (report, proof) = evaluate_dfm(&bundle, true);
    assert!(report.ok, "errors: {:?}", report.errors);
    assert!(report.is_clean(), "warnings: {:?}", report.warnings);
    assert!(proof.rulepack_known);
    assert_eq!(proof.vendor_class, "jlcpcb_pcbway_eurocircuits_hdi");

    let compact = report.to_compact_json();
    assert_eq!(compact["ok"], true);
    assert_eq!(compact["strict_failed"], false);
    assert!(compact.get("tool").is_none());
    assert!(compact.get("errors").is_none());
    assert!(compact.get("warnings").is_none());
}

#[test]
fn parse_accepts_bare_budget_and_intent_and_rejects_empty() {
    let raw_budget =
        std::fs::read_to_string(examples_dir().join("phone-v1.budget.json")).expect("read budget");
    let b = parse_input_json(&raw_budget).expect("bare budget parses");
    assert!(b.budget.is_some());
    assert!(b.intent.is_none());

    let raw_intent = std::fs::read_to_string(examples_dir().join("sample-electrical-intent.json"))
        .expect("read intent");
    let i = parse_input_json(&raw_intent).expect("bare intent parses");
    assert!(i.intent.is_some());
    assert!(i.budget.is_none());

    assert!(parse_input_json("{}").is_err());
    assert!(parse_input_json("[]").is_err());
}

#[test]
fn rulepack_and_pcb_metrics_violations_emit_hdi_fab_capability() {
    // Unknown vendor class
    let mut b = baseline_bundle();
    if let Some(budget) = b.budget.as_mut() {
        budget.fab_profile.vendor_class = String::from("mystery_fab");
    }
    let (r, p) = evaluate_dfm(&b, true);
    assert!(!r.ok);
    assert!(!p.rulepack_known);
    assert!(r.errors.iter().any(|d| d.code == DiagnosticCode::DrcError
        && d.subcode.as_deref() == Some("HDI_FAB_CAPABILITY")));

    // standard_4l_6l rejects 10L 2+N+2 + vippo + tight trace/space
    let mut b2 = baseline_bundle();
    if let Some(budget) = b2.budget.as_mut() {
        budget.fab_profile.vendor_class = String::from("standard_4l_6l");
        budget.fab_profile.stackup_type = StackupType::TwoPlusNPlusTwo;
        budget.fab_profile.vippo_allowed = true;
    }
    b2.pcb_metrics = Some(PcbDfmMetrics {
        min_trace_mm: Some(0.06),
        min_space_mm: Some(0.06),
        min_microvia_drill_mm: Some(0.08),
        min_annular_ring_mm: Some(0.05),
        min_microvia_annular_ring_mm: None,
        microvia_depth_mm: Some(0.12),
        microvia_aspect_ratio_max: Some(1.3),
        has_vippo: Some(true),
        layer_count: Some(12),
        board_thickness_mm: Some(1.2),
    });
    let (r2, _) = evaluate_dfm(&b2, true);
    assert!(r2.errors.len() >= 10, "got {} errors", r2.errors.len());
    assert!(
        r2.errors
            .iter()
            .all(|d| d.subcode.as_deref() == Some("HDI_FAB_CAPABILITY"))
    );

    // Mechanical outline overflow & thin mounting hole ring
    let mut b3 = baseline_bundle();
    if let Some(mech) = b3.mechanical.as_mut() {
        mech.pcb_thickness_mm = 1.6;
        mech.board_outline_mm.outer_polygon =
            vec![[-40.0, 0.0], [40.0, 0.0], [40.0, 160.0], [-40.0, 160.0]];
        mech.mounting_holes[0].drill_d_mm = 0.15;
        mech.mounting_holes[0].keepout_d_mm = 0.20;
    }
    let (r3, _) = evaluate_dfm(&b3, true);
    assert!(
        r3.errors.len() >= 5,
        "expected thickness + x + y + drill + ring errors, got {:?}",
        r3.errors
    );
}

#[test]
fn any_layer_hdi_tier1_accepts_aggressive_geometry() {
    let mut b = baseline_bundle();
    if let Some(budget) = b.budget.as_mut() {
        budget.fab_profile.vendor_class = String::from("any_layer_hdi_tier1");
        budget.fab_profile.layer_count = 14;
        budget.fab_profile.stackup_type = StackupType::AnyLayerHdi;
        budget.fab_profile.board_thickness_mm = 0.6;
        budget.fab_profile.min_trace_mm = 0.05;
        budget.fab_profile.min_space_mm = 0.05;
        budget.fab_profile.min_microvia_drill_mm = 0.075;
        budget.fab_profile.min_annular_ring_mm = Some(0.05);
        budget.fab_profile.vippo_allowed = true;
    }
    if let Some(mech) = b.mechanical.as_mut() {
        mech.pcb_thickness_mm = 0.6;
    }
    b.pcb_metrics = Some(PcbDfmMetrics {
        min_trace_mm: Some(0.05),
        min_space_mm: Some(0.05),
        min_microvia_drill_mm: Some(0.075),
        min_annular_ring_mm: Some(0.05),
        min_microvia_annular_ring_mm: None,
        microvia_depth_mm: Some(0.075),
        microvia_aspect_ratio_max: Some(1.0),
        has_vippo: Some(true),
        layer_count: Some(14),
        board_thickness_mm: Some(0.6),
    });
    let (r, p) = evaluate_dfm(&b, true);
    assert!(r.is_clean(), "errors: {:?}", r.errors);
    assert!(p.rulepack_known);
}

#[test]
fn esd_and_exposed_datum_coverage_emit_pd_sink_unprotected() {
    let mut b = baseline_bundle();
    if let Some(intent) = b.intent.as_mut() {
        intent.battery_protection.usb_pd_ovp_clamp = false;
    }
    b.compliance = Some(ComplianceChecks {
        esd_ports: Some(vec![EsdPort {
            port_id: String::from("port_usb_c"),
            kind: Some(String::from("usb_c")),
            has_tvs: false,
            contact_kv: 4.0,
            air_kv: 8.0,
        }]),
        require_all_exposed_datums: Some(true),
        iec_62133_2: Some(true),
        un_38_3: Some(true),
        fcc_ce_sar_tested: Some(true),
        min_esd_contact_kv: Some(8.0),
        min_esd_air_kv: Some(15.0),
    });
    let (r, p) = evaluate_dfm(&b, true);
    assert!(!r.ok);
    assert_eq!(p.esd_ports_checked, 1);
    assert!(p.exposed_datums_checked >= 5);
    assert!(
        r.errors
            .iter()
            .filter(|d| d.subcode.as_deref() == Some("PD_SINK_UNPROTECTED"))
            .count()
            >= 5
    );
    assert!(r.errors.iter().all(|d| d.code == DiagnosticCode::ErcError));
}

#[test]
fn battery_safety_emits_one_error_per_missing_flag_plus_certs() {
    let mut b = baseline_bundle();
    if let Some(intent) = b.intent.as_mut() {
        intent.battery_protection.ovp = false;
        intent.battery_protection.uvp = false;
        intent.battery_protection.ocp = false;
        intent.battery_protection.ntc_jeita = false;
        intent.battery_protection.secondary_protector = false;
    }
    b.compliance = Some(ComplianceChecks {
        iec_62133_2: Some(false),
        un_38_3: Some(false),
        ..Default::default()
    });
    let (r, _) = evaluate_dfm(&b, true);
    let batt_errs: Vec<_> = r
        .errors
        .iter()
        .filter(|d| d.subcode.as_deref() == Some("BATT_SAFETY_MISSING"))
        .collect();
    assert_eq!(batt_errs.len(), 7);
}

#[test]
fn lockfile_roundtrip_passes_and_drift_fails() {
    let mut b = baseline_bundle();
    b.lock_date = Some(String::from("2026-12-20"));
    let (clean_r, clean_p) = evaluate_dfm(&b, true);
    assert!(clean_r.is_clean());

    let mut lock = VersionLockFile::new(TOOL_NAME);
    lock.record_finalized(
        &clean_p.lock_version,
        VersionLockEntry {
            date: String::from("2026-12-20"),
            source_sha256: clean_p.source_sha256.clone(),
            assets_sha256: clean_p.assets_sha256.clone(),
        },
    )
    .expect("record finalized");
    b.lockfile = Some(lock);

    let (ok_r, ok_p) = evaluate_dfm(&b, true);
    assert!(ok_r.is_clean(), "errors: {:?}", ok_r.errors);
    assert!(ok_p.lockfile_verified);

    // Mutate input without bumping version -> LOCKFILE_DRIFT
    if let Some(budget) = b.budget.as_mut() {
        budget.mass_budget.max_g = 220.0;
    }
    let (drift_r, drift_p) = evaluate_dfm(&b, true);
    assert!(!drift_r.ok);
    assert!(!drift_p.lockfile_verified);
    assert!(
        drift_r
            .errors
            .iter()
            .any(|d| d.code == DiagnosticCode::Reproducibility
                && d.subcode.as_deref() == Some("LOCKFILE_DRIFT"))
    );
}

#[test]
fn part_lifecycle_and_single_source_emit_l2_warnings_only() {
    let mut b = baseline_bundle();
    b.part_records[0].lifecycle = LifecycleStatus::Nrnd;
    b.part_records[0].offers.truncate(1);
    let (r, _) = evaluate_dfm(&b, true);
    assert!(r.ok, "warnings must not fail ok");
    assert!(!r.strict_failed);
    assert_eq!(r.warnings.len(), 2);
    let subs: Vec<_> = r
        .warnings
        .iter()
        .filter_map(|w| w.subcode.as_deref())
        .collect();
    assert!(subs.contains(&"PART_EOL_NRND"));
    assert!(subs.contains(&"SINGLE_SOURCE_CRITICAL"));

    // Verified pin-compatible alternate clears SINGLE_SOURCE_CRITICAL
    let mut b2 = b.clone();
    if let Some(alts) = b2.part_records[0].pin_compatible_alternates.as_mut() {
        alts[0].verified = true;
    }
    let (r2, _) = evaluate_dfm(&b2, true);
    assert!(r2.ok);
    assert_eq!(r2.warnings.len(), 1);
    assert_eq!(r2.warnings[0].subcode.as_deref(), Some("PART_EOL_NRND"));
}

#[test]
fn cow_rollback_and_export_artifacts_work_end_to_end() {
    let mut session = DfmSession::new();
    let mut clean = baseline_bundle();
    clean.lock_status = Some(String::from("final"));
    clean.lock_date = Some(String::from("2026-12-20"));
    let clean_raw = serde_json::to_string(&clean).expect("serialize clean");

    let (code, _) = session.eval_json(&clean_raw, true);
    assert_eq!(code, 0);
    session
        .tx(TxAction::Checkpoint, Some(String::from("good")))
        .expect("checkpoint");
    let good_sha = session
        .state()
        .last_proof
        .as_ref()
        .expect("proof")
        .source_sha256
        .clone();

    let mut bad = clean.clone();
    if let Some(intent) = bad.intent.as_mut() {
        intent.battery_protection.ovp = false;
    }
    let bad_raw = serde_json::to_string(&bad).expect("serialize bad");
    let (bad_code, _) = session.eval_json(&bad_raw, true);
    assert_eq!(bad_code, 3);
    assert_eq!(
        session
            .state()
            .last_proof
            .as_ref()
            .expect("proof")
            .source_sha256,
        good_sha,
        "strict L1 failure must roll back CoW state"
    );

    // Export normal filename -> fab-bundle-manifest.json
    let dir = temp_test_dir("export");
    let out = dir.join("report.json");
    let res = session
        .export_to_path(&out, true, true)
        .expect("export bundle");
    let manifest_path = dir.join("fab-bundle-manifest.json");
    assert!(out.is_file());
    assert!(manifest_path.is_file());
    assert!(dir.join("report.json.sculta-lock.json").is_file());
    assert!(dir.join("report.json.sculta-meta.json").is_file());
    assert_eq!(
        res["manifest"].as_str(),
        Some(manifest_path.display().to_string().as_str())
    );

    // Verify ScultaMeta v1.0 preserves exact Keepout3D records
    let meta_raw =
        std::fs::read_to_string(dir.join("report.json.sculta-meta.json")).expect("read meta");
    let meta: ScultaMeta = serde_json::from_str(&meta_raw).expect("parse meta");
    meta.validate().expect("meta valid");
    assert_eq!(meta.keepouts_3d.len(), 7);

    // Verify Lockfile v1.0 validates
    let lock_raw =
        std::fs::read_to_string(dir.join("report.json.sculta-lock.json")).expect("read lock");
    let lock = VersionLockFile::from_json_str(&lock_raw).expect("lock valid");
    assert_eq!(lock.tool, TOOL_NAME);

    // Exporting directly to fab-bundle-manifest.json writes sibling *.fab-manifest.json
    let out_collide = dir.join("fab-bundle-manifest.json");
    session
        .export_to_path(&out_collide, false, false)
        .expect("export non-colliding");
    assert!(dir.join("fab-bundle-manifest.fab-manifest.json").is_file());

    // Determinism check for manifest
    let mut unfinalized = baseline_bundle();
    unfinalized.lock_date = None;
    let m1 = build_fab_manifest(&unfinalized);
    let m2 = build_fab_manifest(&unfinalized);
    assert_eq!(m1, m2);
    assert_eq!(m1.lock_date, "unfinalized");

    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn export_lockfile_policy_and_foreign_tool_isolation() {
    let dir = temp_test_dir("lock-policy");

    // 1. Draft export skips lockfile without locking revision.
    let mut draft = baseline_bundle();
    draft.lock_status = Some(String::from("draft"));
    draft.lock_date = Some(String::from("2026-12-20"));
    let mut s = DfmSession::new();
    assert_eq!(
        s.eval_json(&serde_json::to_string(&draft).expect("ser"), false)
            .0,
        0
    );
    let draft_out = dir.join("draft.json");
    let draft_res = s.export_to_path(&draft_out, false, true).expect("draft ok");
    assert!(draft_res["lockfile"].is_null());
    assert!(draft_res["lockfile_skipped_reason"].is_string());
    assert!(!dir.join("draft.json.sculta-lock.json").exists());

    // 2. Final export with L1 errors fails atomically (zero files written).
    let mut failing = baseline_bundle();
    failing.lock_status = Some(String::from("final"));
    failing.lock_date = Some(String::from("2026-12-20"));
    if let Some(intent) = failing.intent.as_mut() {
        intent.battery_protection.ovp = false;
    }
    let mut s_fail = DfmSession::new();
    assert_eq!(
        s_fail
            .eval_json(&serde_json::to_string(&failing).expect("ser"), false)
            .0,
        3
    );
    let fail_dir = dir.join("must-not-exist-err");
    let fail_out = fail_dir.join("r.json");
    assert!(s_fail.export_to_path(&fail_out, true, true).is_err());
    assert!(!fail_dir.exists());

    // 3. Final export with missing/invalid ISO lock_date fails atomically.
    let mut bad_date = baseline_bundle();
    bad_date.lock_status = Some(String::from("final"));
    bad_date.lock_date = Some(String::from("2026-02-29"));
    let mut s_date = DfmSession::new();
    assert_eq!(
        s_date
            .eval_json(&serde_json::to_string(&bad_date).expect("ser"), false)
            .0,
        0
    );
    let date_dir = dir.join("must-not-exist-date");
    assert!(
        s_date
            .export_to_path(&date_dir.join("r.json"), true, true)
            .is_err()
    );
    assert!(!date_dir.exists());

    // 4. Foreign lockfile (`tool: "phone-orch"`) emits LOCKFILE_DRIFT and blocks export.
    let mut foreign = baseline_bundle();
    let mut foreign_lock = VersionLockFile::new("phone-orch");
    let (_cr, cp) = evaluate_dfm(&foreign, true);
    foreign_lock
        .record_finalized(
            &cp.lock_version,
            VersionLockEntry {
                date: String::from("2026-12-20"),
                source_sha256: cp.source_sha256,
                assets_sha256: cp.assets_sha256,
            },
        )
        .expect("record foreign");
    foreign.lockfile = Some(foreign_lock);
    foreign.lock_status = Some(String::from("final"));
    foreign.lock_date = Some(String::from("2026-12-20"));
    let (fr, _) = evaluate_dfm(&foreign, true);
    assert!(fr.errors.iter().any(|d| {
        d.code == DiagnosticCode::Reproducibility && d.subcode.as_deref() == Some("LOCKFILE_DRIFT")
    }));
    let mut s_for = DfmSession::new();
    assert_eq!(
        s_for
            .eval_json(&serde_json::to_string(&foreign).expect("ser"), false)
            .0,
        3
    );
    let for_dir = dir.join("must-not-exist-foreign");
    assert!(
        s_for
            .export_to_path(&for_dir.join("r.json"), true, true)
            .is_err()
    );
    assert!(!for_dir.exists());

    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn p3_unplated_hole_unique_esd_port_match_and_duplicate_mpn_bom() {
    let mut b = baseline_bundle();
    // Unplated hole with tight keepout (>= drill_d_mm) must pass cleanly.
    if let Some(mech) = b.mechanical.as_mut() {
        mech.mounting_holes
            .push(phone_contract::mech::MountingHole {
                id: String::from("npth_align"),
                center_mm: [0.0, 0.0],
                drill_d_mm: 1.0,
                keepout_d_mm: 1.02,
                plated: false,
            });
    }
    let (r_hole, _) = evaluate_dfm(&b, true);
    assert!(r_hole.is_clean(), "unexpected errors: {:?}", r_hole.errors);

    // One generic `kind: "kill_switch"` ESD port must NOT cover multiple kill-switch datums.
    let mut esd_b = baseline_bundle();
    esd_b.compliance = Some(ComplianceChecks {
        esd_ports: Some(vec![EsdPort {
            port_id: String::from("generic_kill"),
            kind: Some(String::from("kill_switch")),
            has_tvs: true,
            contact_kv: 8.0,
            air_kv: 15.0,
        }]),
        require_all_exposed_datums: Some(true),
        ..Default::default()
    });
    let kill_count = esd_b
        .mechanical
        .as_ref()
        .expect("mech")
        .external_datums
        .iter()
        .filter(|d| d.kind == phone_contract::mech::DatumKind::KillSwitch)
        .count();
    let (r_esd, _) = evaluate_dfm(&esd_b, true);
    if kill_count > 1 {
        let missing_kills = r_esd
            .errors
            .iter()
            .filter(|d| {
                d.subcode.as_deref() == Some("PD_SINK_UNPROTECTED")
                    && d.message.contains("kind `kill_switch`")
            })
            .count();
        assert_eq!(missing_kills, kill_count - 1);
    }

    // Duplicate PartRecords for the same MPN must keep refdes_list and qty from intent.
    let mut dup_b = baseline_bundle();
    let part_raw =
        std::fs::read_to_string(examples_dir().join("sample-part-record.json")).expect("read part");
    let part: phone_contract::PartRecord = serde_json::from_str(&part_raw).expect("parse part");
    dup_b.part_records = vec![part.clone(), part];
    let manifest = build_fab_manifest(&dup_b);
    let ec_row = manifest
        .bom
        .iter()
        .find(|row| row.mpn == "STM32U575RIT6")
        .expect("EC row");
    assert_eq!(ec_row.refdes_list, vec!["U3"]);
    assert_eq!(ec_row.qty, 1);
}

#[test]
fn mcp_4verb_surface_fits_token_budget_and_handles_jsonrpc() {
    let tools = dfm_tools();
    let tokens = validate_tool_suite(&tools, MAX_SCHEMA_TOKENS_PER_TOOL)
        .expect("4-verb MCP tool suite valid and within token budget");
    assert!(
        tokens <= MAX_SCHEMA_TOKENS_PER_TOOL,
        "tools/list estimated tokens {tokens} > {MAX_SCHEMA_TOKENS_PER_TOOL}"
    );

    let mut session = DfmSession::new();
    let list_resp = handle_jsonrpc_value(
        &mut session,
        json!({ "jsonrpc": "2.0", "id": 1, "method": "tools/list" }),
    )
    .expect("tools/list response");
    assert_eq!(
        list_resp["result"]["tools"].as_array().map(Vec::len),
        Some(4)
    );

    let topic_resp = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": { "name": "inspect", "arguments": { "topic": "fab_rulepacks" } }
        }),
    )
    .expect("inspect topic response");
    let text = topic_resp["result"]["content"][0]["text"]
        .as_str()
        .expect("text");
    let parsed: Value = serde_json::from_str(text).expect("parse topic payload");
    assert!(
        parsed["content"]
            .as_str()
            .expect("content")
            .contains("microvia_ring >= 0.050 mm")
    );
    assert_eq!(parsed["topic"], "fab_rulepacks");
}

#[test]
fn microvia_annular_ring_is_separated_from_mechanical_ring_limit() {
    // 1. Mechanical min_annular_ring_mm = 0.050 still fails HDI_FAB_CAPABILITY under default HDI rulepack.
    let mut mech_fail = baseline_bundle();
    mech_fail.pcb_metrics = Some(PcbDfmMetrics {
        min_annular_ring_mm: Some(0.050),
        ..Default::default()
    });
    let (r_mech, p_mech) = evaluate_dfm(&mech_fail, true);
    assert!(!r_mech.ok);
    assert_eq!(p_mech.min_microvia_annular_ring_mm, Some(0.050));
    assert!(r_mech.errors.iter().any(|d| {
        d.code == DiagnosticCode::DrcError
            && d.subcode.as_deref() == Some("HDI_FAB_CAPABILITY")
            && d.target.as_deref() == Some("pcb_metrics.min_annular_ring_mm")
    }));

    // 2. Mechanical 0.10 + laser microvia 0.050 passes under jlcpcb_pcbway_eurocircuits_hdi.
    let mut hdi_pass = baseline_bundle();
    hdi_pass.pcb_metrics = Some(PcbDfmMetrics {
        min_annular_ring_mm: Some(0.10),
        min_microvia_annular_ring_mm: Some(0.050),
        ..Default::default()
    });
    let (r_pass, p_pass) = evaluate_dfm(&hdi_pass, true);
    assert!(r_pass.is_clean(), "errors: {:?}", r_pass.errors);
    assert_eq!(p_pass.min_microvia_annular_ring_mm, Some(0.050));

    // 3. Laser microvia 0.040 fails under jlcpcb_pcbway_eurocircuits_hdi...
    let mut laser_fail = baseline_bundle();
    laser_fail.pcb_metrics = Some(PcbDfmMetrics {
        min_annular_ring_mm: Some(0.10),
        min_microvia_annular_ring_mm: Some(0.040),
        ..Default::default()
    });
    let (r_lfail, _) = evaluate_dfm(&laser_fail, true);
    assert!(!r_lfail.ok);
    assert!(r_lfail.errors.iter().any(|d| {
        d.code == DiagnosticCode::DrcError
            && d.subcode.as_deref() == Some("HDI_FAB_CAPABILITY")
            && d.target.as_deref() == Some("pcb_metrics.min_microvia_annular_ring_mm")
    }));

    // ...and passes under any_layer_hdi_tier1.
    let mut tier1_pass = laser_fail;
    if let Some(budget) = tier1_pass.budget.as_mut() {
        budget.fab_profile.vendor_class = String::from("any_layer_hdi_tier1");
    }
    let (r_tier1, p_tier1) = evaluate_dfm(&tier1_pass, true);
    assert!(r_tier1.is_clean(), "errors: {:?}", r_tier1.errors);
    assert_eq!(p_tier1.min_microvia_annular_ring_mm, Some(0.040));

    // 4. Omitting min_microvia_annular_ring_mm in JSON remains backwards-compatible.
    let legacy_json = json!({
        "budget": load_budget(),
        "intent": load_intent(),
        "mechanical": load_mech(),
        "part_records": [load_part()],
        "pcb_metrics": { "min_annular_ring_mm": 0.075 }
    });
    let legacy = parse_input_json(&legacy_json.to_string()).expect("legacy bundle parses");
    assert_eq!(
        legacy
            .pcb_metrics
            .as_ref()
            .expect("metrics")
            .min_microvia_annular_ring_mm,
        None
    );
    let (r_legacy, _) = evaluate_dfm(&legacy, true);
    assert!(r_legacy.is_clean(), "errors: {:?}", r_legacy.errors);

    // 5. Non-finite min_microvia_annular_ring_mm fails with HDI_FAB_CAPABILITY and null measured.
    let mut nan_case = baseline_bundle();
    nan_case.pcb_metrics = Some(PcbDfmMetrics {
        min_microvia_annular_ring_mm: Some(f64::NAN),
        ..Default::default()
    });
    let (r_nan, _) = evaluate_dfm(&nan_case, true);
    assert!(!r_nan.ok);
    let nan_diag = r_nan
        .errors
        .iter()
        .find(|d| d.target.as_deref() == Some("pcb_metrics.min_microvia_annular_ring_mm"))
        .expect("nan diag");
    assert_eq!(nan_diag.subcode.as_deref(), Some("HDI_FAB_CAPABILITY"));
    assert_eq!(nan_diag.measured, None);
    assert_eq!(nan_diag.limit, Some(0.050));
}

#[test]
fn draft_reexport_removes_stale_lockfile_and_forces_unfinalized_manifest_lock_date() {
    let dir = temp_test_dir("stale-lock-and-draft-date");
    let out_path = dir.join("dfm.json");
    let lock_path = dir.join("dfm.json.sculta-lock.json");
    let manifest_path = dir.join("fab-bundle-manifest.json");

    // Manifest lock_date must be "unfinalized" unless lock_status == Some("final").
    let mut draft_with_date = baseline_bundle();
    draft_with_date.lock_status = Some(String::from("draft"));
    draft_with_date.lock_date = Some(String::from("2026-12-20"));
    assert_eq!(
        build_fab_manifest(&draft_with_date).lock_date,
        "unfinalized"
    );

    let mut none_with_date = baseline_bundle();
    none_with_date.lock_status = None;
    none_with_date.lock_date = Some(String::from("2026-12-20"));
    assert_eq!(build_fab_manifest(&none_with_date).lock_date, "unfinalized");

    let mut final_with_date = baseline_bundle();
    final_with_date.lock_status = Some(String::from("final"));
    final_with_date.lock_date = Some(String::from("2026-12-20"));
    assert_eq!(build_fab_manifest(&final_with_date).lock_date, "2026-12-20");

    // 1. Final export creates lockfile and records lock_date in manifest.
    let mut s_final = DfmSession::new();
    assert_eq!(
        s_final
            .eval_json(&serde_json::to_string(&final_with_date).expect("ser"), true)
            .0,
        0
    );
    s_final
        .export_to_path(&out_path, false, true)
        .expect("final export");
    assert!(lock_path.is_file());

    // 2. Draft re-export removes stale lockfile, reports flag, and writes unfinalized manifest date.
    let mut s_draft = DfmSession::new();
    assert_eq!(
        s_draft
            .eval_json(
                &serde_json::to_string(&draft_with_date).expect("ser"),
                false
            )
            .0,
        0
    );
    let res1 = s_draft
        .export_to_path(&out_path, false, true)
        .expect("draft re-export");
    assert!(!lock_path.exists());
    assert!(res1["lockfile"].is_null());
    assert_eq!(res1["stale_lockfile_removed"], json!(true));
    let manifest_val: Value =
        serde_json::from_str(&std::fs::read_to_string(&manifest_path).expect("read manifest"))
            .expect("parse manifest");
    assert_eq!(manifest_val["lock_date"], json!("unfinalized"));

    // 3. Second draft export omits stale_lockfile_removed.
    let res2 = s_draft
        .export_to_path(&out_path, false, true)
        .expect("second draft export");
    assert!(res2.get("stale_lockfile_removed").is_none());

    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn manufacturing_bound_manifest_preserves_legacy_hash_emits_real_rows_and_locks_drift() {
    // (a) Legacy bundle without bom_rows/cpl_rows/fab_artifacts produces exact legacy source_sha256
    //     and legacy 6-entry stub manifest structure.
    let legacy = baseline_bundle();
    let legacy_payload = json!({
        "budget": legacy.budget,
        "intent": legacy.intent,
        "mechanical": legacy.mechanical,
        "pcb_metrics": legacy.pcb_metrics,
        "compliance": legacy.compliance,
        "part_records": legacy.part_records,
    });
    let expected_legacy_sha = dfm_compliance_mcp::rules::canonical_json_sha256(&legacy_payload);
    assert_eq!(compute_source_sha256(&legacy), expected_legacy_sha);

    let legacy_manifest = build_fab_manifest(&legacy);
    assert_eq!(legacy_manifest.artifacts.len(), 6);
    assert!(
        legacy_manifest
            .artifacts
            .iter()
            .any(|a| a.status == "manifest_stub")
    );
    assert!(
        legacy_manifest
            .cpl
            .iter()
            .any(|c| c.status == "stub_awaiting_kicad_pcb")
    );

    // (b) Bound bundle emits real non-zero CPL rows + real artifact digests + odbpp unavailable (zero stubs).
    let mut bound = baseline_bundle();
    bound.lock_version = Some(String::from("0.2.0"));
    bound.lock_status = Some(String::from("final"));
    bound.lock_date = Some(String::from("2026-12-21"));
    bound.bom_rows = Some(vec![
        BomRow {
            mpn: String::from("STM32U575RIT6"),
            manufacturer: Some(String::from("STMicroelectronics")),
            refdes_list: vec![String::from("U3")],
            qty: 1,
            package: Some(String::from("LQFP-64")),
            lifecycle: Some(String::from("active")),
            snapshot_sha256: Some("a".repeat(64)),
        },
        BomRow {
            mpn: String::from("INA232BIDDFR"),
            manufacturer: Some(String::from("Texas Instruments")),
            refdes_list: vec![String::from("U28")],
            qty: 1,
            package: Some(String::from("SOT-23-8")),
            lifecycle: Some(String::from("active")),
            snapshot_sha256: Some("b".repeat(64)),
        },
        BomRow {
            mpn: String::from("INA232BIDDFR"),
            manufacturer: Some(String::from("Texas Instruments")),
            refdes_list: vec![String::from("U27")],
            qty: 1,
            package: Some(String::from("SOT-23-8")),
            lifecycle: Some(String::from("active")),
            snapshot_sha256: Some("b".repeat(64)),
        },
    ]);
    bound.cpl_rows = Some(vec![
        CplStubRow {
            refdes: String::from("U3"),
            mpn: String::from("STM32U575RIT6"),
            mid_x_mm: 12.5,
            mid_y_mm: -8.25,
            rotation_deg: 90.0,
            side: String::from("top"),
            status: String::from("generated_from_kicad_pcb"),
        },
        CplStubRow {
            refdes: String::from("U27"),
            mpn: String::from("INA232BIDDFR"),
            mid_x_mm: -14.0,
            mid_y_mm: 21.5,
            rotation_deg: 0.0,
            side: String::from("top"),
            status: String::from("generated_from_kicad_pcb"),
        },
    ]);
    bound.fab_artifacts = Some(vec![
        FabArtifactEntry {
            kind: String::from("gerber"),
            filename: String::from("gerbers/board-F_Cu.gtl"),
            format: String::from("RS-274X"),
            status: String::from("generated"),
            sha256: "c".repeat(64),
        },
        FabArtifactEntry {
            kind: String::from("odbpp"),
            filename: String::from("board.odb.tgz"),
            format: String::from("ODB++"),
            status: String::from("unavailable"),
            sha256: String::new(),
        },
    ]);

    let bound_sha = compute_source_sha256(&bound);
    assert_ne!(bound_sha, expected_legacy_sha);

    let bound_manifest = build_fab_manifest(&bound);
    assert_eq!(bound_manifest.bom.len(), 3);
    assert_eq!(bound_manifest.bom[0].refdes_list, vec!["U27"]);
    assert_eq!(bound_manifest.bom[1].refdes_list, vec!["U28"]);
    assert_eq!(bound_manifest.cpl.len(), 2);
    assert_eq!(bound_manifest.cpl[0].refdes, "U27");
    assert!((bound_manifest.cpl[0].mid_x_mm - (-14.0)).abs() < 1e-9);
    assert_eq!(bound_manifest.artifacts.len(), 2);
    let odbpp = bound_manifest
        .artifacts
        .iter()
        .find(|a| a.kind == "odbpp")
        .expect("odbpp entry");
    assert_eq!(odbpp.status, "unavailable");
    assert_eq!(odbpp.sha256, "");
    let manifest_json = serde_json::to_string(&bound_manifest).expect("ser manifest");
    assert!(!manifest_json.contains("manifest_stub"));
    assert!(!manifest_json.contains("stub_awaiting_kicad_pcb"));

    // (c) Finalized lockfile passes cleanly; tampering CPL MPN or artifact digest triggers LOCKFILE_DRIFT (exit 3).
    let (ok_r, ok_p) = evaluate_dfm(&bound, true);
    assert!(ok_r.is_clean(), "errors: {:?}", ok_r.errors);
    let mut lock = VersionLockFile::new(TOOL_NAME);
    lock.record_finalized(
        &ok_p.lock_version,
        VersionLockEntry {
            date: String::from("2026-12-21"),
            source_sha256: ok_p.source_sha256.clone(),
            assets_sha256: ok_p.assets_sha256.clone(),
        },
    )
    .expect("record finalized");
    bound.lockfile = Some(lock);

    let mut s_ok = DfmSession::new();
    let (ok_code, _) = s_ok.eval_json(&serde_json::to_string(&bound).expect("ser"), true);
    assert_eq!(ok_code, 0);

    // Tamper CPL MPN -> exit 3 with LOCKFILE_DRIFT
    let mut bad_cpl = bound.clone();
    bad_cpl.cpl_rows.as_mut().expect("cpl")[0].mpn = String::from("TAMPERED-MPN");
    let mut s_cpl = DfmSession::new();
    let (cpl_code, cpl_payload) =
        s_cpl.eval_json(&serde_json::to_string(&bad_cpl).expect("ser"), true);
    assert_eq!(cpl_code, 3);
    assert!(
        cpl_payload["errors"]
            .as_array()
            .expect("errors")
            .iter()
            .any(|e| e["subcode"] == "LOCKFILE_DRIFT")
    );

    // Tamper artifact digest -> exit 3 with LOCKFILE_DRIFT
    let mut bad_art = bound.clone();
    bad_art.fab_artifacts.as_mut().expect("art")[0].sha256 = "d".repeat(64);
    let mut s_art = DfmSession::new();
    let (art_code, art_payload) =
        s_art.eval_json(&serde_json::to_string(&bad_art).expect("ser"), true);
    assert_eq!(art_code, 3);
    assert!(
        art_payload["errors"]
            .as_array()
            .expect("errors")
            .iter()
            .any(|e| e["subcode"] == "LOCKFILE_DRIFT")
    );
}
