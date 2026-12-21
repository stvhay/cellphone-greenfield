use std::path::PathBuf;
use std::process::Command;

use phone_contract::{
    BlobEntry, BlobExecutionStage, BlobSeverity, BusLink, BusType, ComponentRole, ComponentTruth,
    ElectricalIntent, KillSwitchDomain, LayerClass, OpennessTier, PhoneBudget, TrustDomain,
    TrustDomainClass, handle_jsonrpc_value, validate_tool_suite,
};
use sec_arch_mcp::{SecArchBundle, SecArchSession, evaluate_security, sec_arch_tools};
use serde_json::{Value, json};

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("examples")
}

fn load_baseline_bundle() -> SecArchBundle {
    let dir = examples_dir();
    let intent: ElectricalIntent = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-electrical-intent.json")).expect("intent"),
    )
    .expect("parse intent");
    let budget: PhoneBudget = serde_json::from_str(
        &std::fs::read_to_string(dir.join("phone-v1.budget.json")).expect("budget"),
    )
    .expect("parse budget");
    let truth: ComponentTruth = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-component-truth.json")).expect("truth"),
    )
    .expect("parse truth");
    SecArchBundle {
        intent,
        policy: Some(budget.security_policy),
        component_truths: vec![truth],
    }
}

fn has_subcode(report: &phone_contract::VerifierReport, subcode: &str) -> bool {
    report
        .errors
        .iter()
        .any(|d| d.subcode.as_deref() == Some(subcode))
}

#[test]
fn positive_baseline_passes_clean_and_silent() {
    let bundle = load_baseline_bundle();
    let (report, proof) = evaluate_security(&bundle, true);
    assert!(report.is_clean(), "expected clean report, got: {report:#?}");
    assert!(proof.rot_chain_complete);
    assert!(proof.debug_fuse_locked);
    assert!(proof.openness_policy_pass);
    assert!(proof.dma_exposed_paths.is_empty());

    let compact = report.to_compact_json();
    assert_eq!(compact["ok"], true);
    assert_eq!(compact["strict_failed"], false);
    assert!(compact.get("tool").is_none());
    assert!(compact.get("errors").is_none());
    assert!(compact.get("warnings").is_none());
}

#[test]
fn catches_direct_and_transitive_baseband_dma() {
    let mut bundle = load_baseline_bundle();
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("bb_to_av_dma"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_av"),
        bus_type: BusType::Pcie,
        dma_capable: true,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("av_to_ap_dma"),
        from_domain: String::from("dom_av"),
        to_domain: String::from("dom_ap"),
        bus_type: BusType::Pcie,
        dma_capable: true,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    let (report, proof) = evaluate_security(&bundle, true);
    assert!(has_subcode(&report, "BASEBAND_DMA_EXPOSED"));
    assert_eq!(proof.dma_exposed_paths.len(), 1);
    assert_eq!(proof.dma_exposed_paths[0].domain_path.len(), 3);
}

#[test]
fn catches_killswitch_backpower_missing_and_esd_pin() {
    let mut bundle = load_baseline_bundle();
    bundle
        .intent
        .kill_switches
        .retain(|s| s.domain != KillSwitchDomain::Gnss);
    bundle.intent.kill_switches[0]
        .unisolated_signals
        .push(String::from("BB_GPIO_WAKE"));
    bundle.intent.kill_switches[1].ec_telemetry_readonly = Some(false);
    let (report, _) = evaluate_security(&bundle, true);
    assert!(has_subcode(&report, "KILLSWITCH_BACKPOWER_PATH"));
    assert!(report.errors.len() >= 3);

    // ESD clamp pin cross-check
    let mut esd_bundle = load_baseline_bundle();
    let mut bb_truth = esd_bundle.component_truths[0].clone();
    bb_truth.mpn = String::from("LTE-MOD-ISOLATED-REF");
    bb_truth.role = ComponentRole::CellularBaseband;
    bb_truth.openness.tier = OpennessTier::O2;
    bb_truth.pins[1].name = String::from("BB_UNISOLATED_PIN");
    bb_truth.pins[1].esd_clamp_to_rail = Some(true);
    esd_bundle.component_truths.push(bb_truth);
    esd_bundle
        .intent
        .pinmux_assignments
        .push(phone_contract::intent::PinmuxAssignment {
            pad_id: String::from("PAD_BB_GPIO"),
            peripheral: String::from("radio.baseband.U4"),
            signal: String::from("BB_UNISOLATED_PIN"),
            bank_rail: String::from("1V8_AON"),
            peer_io_v: 1.8,
            mux_mode: String::from("GPIO"),
            bus_id: None,
            i2c_addr_7bit: None,
        });
    let (esd_report, _) = evaluate_security(&esd_bundle, true);
    assert!(has_subcode(&esd_report, "KILLSWITCH_BACKPOWER_PATH"));
}

#[test]
fn catches_killswitch_shared_i2c_bus_hang() {
    let mut bundle = load_baseline_bundle();
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("shared_i2c_gnss"),
        from_domain: String::from("dom_gnss"),
        to_domain: String::from("dom_ec"),
        bus_type: BusType::I2c,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: Some(String::from("0x42")),
    });
    let (report, _) = evaluate_security(&bundle, true);
    assert!(has_subcode(&report, "KILLSWITCH_BUS_HANG"));
}

#[test]
fn catches_rot_broken_debug_unfused_trace_exposed_badusb_and_blobs() {
    // Broken RoT boot chain
    let mut b1 = load_baseline_bundle();
    b1.intent.rot_boot_chain.anti_rollback_counters = false;
    assert!(has_subcode(
        &evaluate_security(&b1, true).0,
        "ROT_BOOTCHAIN_BROKEN"
    ));

    // Unfused debug port
    let mut b2 = load_baseline_bundle();
    b2.intent.rot_boot_chain.debug_fuse_locked = false;
    b2.intent.trust_domains.push(TrustDomain {
        domain_id: String::from("dom_dbg"),
        class: TrustDomainClass::Debug,
        untrusted: true,
    });
    b2.intent.bus_links.push(BusLink {
        link_id: String::from("ap_jtag"),
        from_domain: String::from("dom_dbg"),
        to_domain: String::from("dom_ap"),
        bus_type: BusType::Jtag,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Outer),
        shared_bus_address: None,
    });
    let (r2, _) = evaluate_security(&b2, true);
    assert!(has_subcode(&r2, "DEBUG_PORT_UNFUSED"));
    assert!(has_subcode(&r2, "SENSITIVE_TRACE_EXPOSED"));

    // Outer-layer boot flash
    let mut b3 = load_baseline_bundle();
    b3.intent.rot_boot_chain.boot_flash_layer = Some(LayerClass::Outer);
    assert!(has_subcode(
        &evaluate_security(&b3, true).0,
        "SENSITIVE_TRACE_EXPOSED"
    ));

    // BadUSB / PD clamp missing
    let mut b4 = load_baseline_bundle();
    b4.intent.battery_protection.usb_pd_ovp_clamp = false;
    b4.intent.trust_domains.push(TrustDomain {
        domain_id: String::from("dom_ext"),
        class: TrustDomainClass::ExternalIo,
        untrusted: true,
    });
    b4.intent.bus_links.push(BusLink {
        link_id: String::from("ext_usb4_dma"),
        from_domain: String::from("dom_ext"),
        to_domain: String::from("dom_ap"),
        bus_type: BusType::Usb3,
        dma_capable: true,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    let (r4, _) = evaluate_security(&b4, true);
    assert!(has_subcode(&r4, "USB_BADUSB_UNPROTECTED"));
    assert!(r4.errors.len() >= 2);

    // Openness policy & NDA violations
    let mut b5 = load_baseline_bundle();
    b5.component_truths[0].openness.tier = OpennessTier::O2; // RoT allows max O0
    b5.component_truths[0].openness.nda_required = true;
    b5.component_truths[0].openness.blobs.push(BlobEntry {
        name: String::from("closed.bin"),
        redistributable: false,
        signed: true,
        purpose: String::from("test"),
        severity: None,
        execution_stage: None,
        target_unit: None,
        dma_capable: None,
        sha256: None,
        license_spdx: None,
        source_url: None,
    });
    let (r5, proof5) = evaluate_security(&b5, true);
    assert!(!proof5.openness_policy_pass);
    assert!(has_subcode(&r5, "BLOB_POLICY_VIOLATION"));
    assert!(has_subcode(&r5, "SILICON_NDA_LOCKED"));
}

#[test]
fn mcp_four_verb_contract_budget_and_strict_rollback() {
    let tools = sec_arch_tools();
    let est = validate_tool_suite(&tools, 950).expect("tool suite under budget");
    assert!(est < 1000, "MCP schema tokens={est} exceeded 1000");

    let mut session = SecArchSession::new();
    let init = handle_jsonrpc_value(
        &mut session,
        json!({ "jsonrpc": "2.0", "id": 1, "method": "initialize" }),
    )
    .expect("initialize resp");
    assert_eq!(init["result"]["serverInfo"]["name"], "sec-arch-mcp");

    let valid_json = serde_json::to_string(&load_baseline_bundle()).expect("serialize");
    let eval_ok = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": { "name": "eval", "arguments": { "code": valid_json, "strict": true } }
        }),
    )
    .expect("eval resp");
    assert_eq!(eval_ok["result"]["isError"], false);

    // Checkpoint clean state
    let cp = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": { "name": "tx", "arguments": { "action": "checkpoint", "tag": "clean" } }
        }),
    )
    .expect("tx resp");
    assert_eq!(cp["result"]["isError"], false);

    // Inject strict L1 failure — must roll back automatically
    let mut bad = load_baseline_bundle();
    bad.intent.rot_boot_chain.debug_fuse_locked = false;
    let bad_json = serde_json::to_string(&bad).expect("serialize bad");
    let eval_fail = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": { "name": "eval", "arguments": { "code": bad_json, "strict": true } }
        }),
    )
    .expect("eval fail resp");
    assert_eq!(eval_fail["result"]["isError"], true);
    assert!(
        session
            .state()
            .last_proof
            .as_ref()
            .expect("proof")
            .debug_fuse_locked
    );

    // Lazy topic lookup
    let topic = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": { "name": "inspect", "arguments": { "topic": "rules" } }
        }),
    )
    .expect("topic resp");
    assert!(
        topic["result"]["content"][0]["text"]
            .as_str()
            .expect("text")
            .contains("BASEBAND_DMA_EXPOSED")
    );
}

#[test]
fn cli_exit_codes_0_1_2_3() {
    let bin = env!("CARGO_BIN_EXE_sec-arch-mcp");
    let dir = examples_dir();

    // Exit 0 on baseline
    let ok = Command::new(bin)
        .args([
            "eval",
            dir.join("sample-electrical-intent.json")
                .to_str()
                .expect("path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
        ])
        .output()
        .expect("run ok");
    assert_eq!(
        ok.status.code(),
        Some(0),
        "stderr: {}",
        String::from_utf8_lossy(&ok.stderr)
    );
    let ok_val: Value = serde_json::from_slice(&ok.stdout).expect("valid json");
    assert_eq!(ok_val["ok"], true);

    // Exit 1 on invalid JSON via stdin
    let mut bad_json_cmd = Command::new(bin)
        .args(["eval", "-"])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn()
        .expect("spawn bad json");
    {
        use std::io::Write;
        bad_json_cmd
            .stdin
            .as_mut()
            .expect("stdin")
            .write_all(b"{not valid json")
            .expect("write");
    }
    let bad_json_out = bad_json_cmd.wait_with_output().expect("wait");
    assert_eq!(bad_json_out.status.code(), Some(1));

    // Exit 2 on missing file
    let missing = Command::new(bin)
        .args(["eval", "/nonexistent/does-not-exist.json"])
        .output()
        .expect("run missing");
    assert_eq!(missing.status.code(), Some(2));

    // Exit 3 on strict L1 security violation
    let mut bad = load_baseline_bundle();
    bad.intent.rot_boot_chain.debug_fuse_locked = false;
    bad.intent.battery_protection.usb_pd_ovp_clamp = false;
    let payload = serde_json::to_vec(&bad).expect("vec");
    let mut fail_cmd = Command::new(bin)
        .args(["eval", "-"])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn()
        .expect("spawn fail");
    {
        use std::io::Write;
        fail_cmd
            .stdin
            .as_mut()
            .expect("stdin")
            .write_all(&payload)
            .expect("write");
    }
    let fail_out = fail_cmd.wait_with_output().expect("wait");
    assert_eq!(fail_out.status.code(), Some(3));
    let fail_val: Value = serde_json::from_slice(&fail_out.stdout).expect("valid report json");
    assert_eq!(fail_val["ok"], false);
    assert_eq!(fail_val["strict_failed"], true);
}

#[test]
fn surfaces_rk3588s_b1_b2_ap_blob_exceptions_and_blocks_b3_dma_or_rot_b2() {
    let mut bundle = load_baseline_bundle();
    let mut ap_truth = bundle.component_truths[0].clone();
    ap_truth.mpn = String::from("RK3588S");
    ap_truth.role = ComponentRole::ApplicationProcessor;
    ap_truth.openness.tier = OpennessTier::O1;
    ap_truth.openness.nda_required = false;
    ap_truth.openness.blobs = vec![
        BlobEntry {
            name: String::from("rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.18.bin"),
            redistributable: true,
            signed: true,
            purpose: String::from("Static boot-only Rockchip DDR TPL initialization"),
            severity: Some(BlobSeverity::B1),
            execution_stage: Some(BlobExecutionStage::BootInitOnce),
            target_unit: Some(String::from("ddr_phy_tpl")),
            dma_capable: Some(false),
            sha256: None,
            license_spdx: Some(String::from("BSD-3-Clause")),
            source_url: None,
        },
        BlobEntry {
            name: String::from("mali_csffw.bin"),
            redistributable: true,
            signed: true,
            purpose: String::from("Redistributable Mali-G610 CSF MCU firmware behind GPU MMU"),
            severity: Some(BlobSeverity::B2),
            execution_stage: Some(BlobExecutionStage::RuntimeIsolatedCoprocessor),
            target_unit: Some(String::from("mali_g610_csf_mcu")),
            dma_capable: Some(false),
            sha256: None,
            license_spdx: Some(String::from("LicenseRef-LICENCE.mali-csffw-vpu")),
            source_url: None,
        },
    ];
    bundle.component_truths.push(ap_truth);

    // Allowed via ADR-0007 B1 + B2 AP exceptions, MUST surface 2 warnings + 2 facts.blob_disclosures
    let (ok_rep, ok_proof) = evaluate_security(&bundle, true);
    assert!(
        ok_rep.ok,
        "expected ok=true, got errors: {:#?}",
        ok_rep.errors
    );
    assert!(ok_rep.errors.is_empty());
    assert!(ok_proof.openness_policy_pass);
    assert_eq!(ok_rep.warnings.len(), 2);
    assert!(ok_rep.warnings[0].message.contains("rk3588_ddr_lp4"));
    assert!(ok_rep.warnings[0].message.contains("B1"));
    assert!(ok_rep.warnings[0].message.contains("ADR-0007"));
    assert!(ok_rep.warnings[1].message.contains("mali_csffw.bin"));
    assert!(ok_rep.warnings[1].message.contains("B2"));
    assert!(ok_rep.warnings[1].message.contains("ADR-0007"));
    let disclosures = ok_rep.facts["blob_disclosures"]
        .as_array()
        .expect("disclosures array");
    assert_eq!(disclosures.len(), 2);
    assert_eq!(disclosures[0]["status"], "allowed_by_exception");
    assert_eq!(disclosures[1]["status"], "allowed_by_exception");
    assert_eq!(disclosures[0]["adr_ref"], "ADR-0007");
    assert_eq!(disclosures[1]["adr_ref"], "ADR-0007");

    // Mutate mali_csffw.bin to dma_capable=true -> MUST fail with BLOB_POLICY_VIOLATION
    let mut dma_bundle = bundle.clone();
    dma_bundle.component_truths[1].openness.blobs[1].dma_capable = Some(true);
    let (dma_rep, dma_proof) = evaluate_security(&dma_bundle, true);
    assert!(dma_rep.strict_failed);
    assert!(!dma_proof.openness_policy_pass);
    assert!(has_subcode(&dma_rep, "BLOB_POLICY_VIOLATION"));

    // Mutate mali_csffw.bin to redistributable=false -> MUST fail
    let mut non_redist = bundle.clone();
    non_redist.component_truths[1].openness.blobs[1].redistributable = false;
    assert!(evaluate_security(&non_redist, true).0.strict_failed);

    // Mutate mali_csffw.bin to runtime_host_privileged -> MUST fail
    let mut priv_bundle = bundle.clone();
    priv_bundle.component_truths[1].openness.blobs[1].execution_stage =
        Some(BlobExecutionStage::RuntimeHostPrivileged);
    assert!(evaluate_security(&priv_bundle, true).0.strict_failed);

    // Mutate mali_csffw.bin to severity=B3 -> MUST fail even though exception matches blob name
    let mut b3_bundle = bundle.clone();
    b3_bundle.component_truths[1].openness.blobs[1].severity = Some(BlobSeverity::B3);
    let (b3_rep, b3_proof) = evaluate_security(&b3_bundle, true);
    assert!(b3_rep.strict_failed);
    assert!(!b3_proof.openness_policy_pass);
    assert!(has_subcode(&b3_rep, "BLOB_POLICY_VIOLATION"));

    // Remove allowed_blob_exceptions -> MUST fail with BLOB_POLICY_VIOLATION
    let mut no_exc_bundle = bundle.clone();
    if let Some(ref mut p) = no_exc_bundle.policy {
        p.allowed_blob_exceptions = None;
    }
    let (no_exc_rep, no_exc_proof) = evaluate_security(&no_exc_bundle, true);
    assert!(no_exc_rep.strict_failed);
    assert!(!no_exc_proof.openness_policy_pass);
    assert!(has_subcode(&no_exc_rep, "BLOB_POLICY_VIOLATION"));

    // RootOfTrust with B2 blob MUST fail even if an exception grants B2
    let mut rot_b2 = load_baseline_bundle();
    rot_b2.component_truths[0].openness.blobs = vec![BlobEntry {
        name: String::from("rot_runtime.bin"),
        redistributable: true,
        signed: true,
        purpose: String::from("Disallowed B2 on RoT"),
        severity: Some(BlobSeverity::B2),
        execution_stage: Some(BlobExecutionStage::RuntimeIsolatedCoprocessor),
        target_unit: None,
        dma_capable: Some(false),
        sha256: None,
        license_spdx: None,
        source_url: None,
    }];
    if let Some(ref mut p) = rot_b2.policy {
        p.allowed_blob_exceptions = Some(vec![phone_contract::BlobException {
            role: ComponentRole::RootOfTrust,
            blob_name_pattern: String::from("rot_runtime*"),
            max_severity: BlobSeverity::B2,
            allow_non_redistributable_eula: Some(false),
            adr_ref: String::from("ADR-TEST"),
            justification: String::from("Should still be rejected by <=B1 RoT ceiling"),
        }]);
    }
    let (rot_rep, rot_proof) = evaluate_security(&rot_b2, true);
    assert!(rot_rep.strict_failed);
    assert!(!rot_proof.openness_policy_pass);
    assert!(has_subcode(&rot_rep, "BLOB_POLICY_VIOLATION"));
}

#[test]
fn catches_killswitch_undefined_cut_rail() {
    let mut bundle = load_baseline_bundle();
    let wifi_sw = bundle
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::WifiBt)
        .expect("wifi kill switch");
    wifi_sw.cut_rails.push(String::from("VDD_DOES_NOT_EXIST"));

    let (report, proof) = evaluate_security(&bundle, true);
    assert!(report.has_errors());
    assert!(report.strict_failed);
    assert!(report.errors.iter().any(|d| {
        d.code == phone_contract::DiagnosticCode::ErcError
            && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.kill_sw_wifi")
            && d.message.contains("VDD_DOES_NOT_EXIST")
    }));
    let audit = proof
        .kill_switch_audit
        .iter()
        .find(|a| a.switch_id == "kill_sw_wifi")
        .expect("wifi audit entry");
    assert!(!audit.clean);
}
