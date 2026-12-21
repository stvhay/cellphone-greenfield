use std::path::PathBuf;
use std::process::Command;

use phone_contract::{
    BusLink, BusType, ComponentRole, ComponentTruth, ElectricalIntent, KillSwitchDomain,
    LayerClass, OpennessTier, PhoneBudget, TrustDomain, TrustDomainClass, handle_jsonrpc_value,
    validate_tool_suite,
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
    b5.component_truths[0]
        .openness
        .blobs
        .push(phone_contract::truth::BlobEntry {
            name: String::from("closed.bin"),
            redistributable: false,
            signed: true,
            purpose: String::from("test"),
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
