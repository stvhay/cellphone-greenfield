use std::path::PathBuf;
use std::process::Command;

use phone_contract::intent::PowerRail;
use phone_contract::{
    BlobEntry, BlobExecutionStage, BlobSeverity, BusLink, BusType, ComponentRole, ComponentTruth,
    DiagnosticCode, ElectricalIntent, Instance, KillSwitch, KillSwitchDomain, LayerClass,
    OpennessTier, PhoneBudget, TrustDomain, TrustDomainClass, handle_jsonrpc_value, sha256_hex,
    validate_tool_suite,
};
use sec_arch_mcp::rules::{
    BootNorMuxSpec, EcOpcodeSpec, EcProtocolSpec, SecArchExtras, evaluate_security_with_extras,
    parse_input_json_with_extras,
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

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
}

fn sample_valid_boot_nor_mux() -> BootNorMuxSpec {
    BootNorMuxSpec {
        schema_version: String::from("0.1.0"),
        flash_ref: String::from("memory.boot_nor.U24"),
        mux_ref: String::from("security.nor_mux.U43"),
        mux_mpn: String::from("TMUX1574PWR"),
        io_voltage_v: 1.8,
        ec_owns_at_reset: true,
        ap_held_in_reset_until_verified: true,
        break_before_make: true,
        rot_verifies_before_handoff: true,
        mutual_exclusion_enforced: true,
        reset_pull_defaults_safe: true,
        ec_spi_bus: String::from("ec_spi3"),
        ap_fspi_bus: String::from("ap_fspi_m2"),
    }
}

fn mk_opcode(hex: &str, name: &str, direction: &str) -> EcOpcodeSpec {
    EcOpcodeSpec {
        opcode_hex: String::from(hex),
        name: String::from(name),
        direction: String::from(direction),
        actuates_kill_switch: false,
        relaxes_jeita_ovp: false,
        bypasses_rot_verify: false,
        mutates_boot_policy: false,
        description: Some(format!("{name} command")),
    }
}

fn load_revb_fixture_bundle() -> SecArchBundle {
    let mut bundle = load_baseline_bundle();
    bundle.intent.instances.push(Instance {
        hierarchical_id: String::from("memory.boot_nor.U24"),
        refdes: String::from("U24"),
        uuid: String::from("00000000-0000-5000-8000-000000000024"),
        mpn: String::from("W25Q256JWEIQ"),
        truth_sha256: None,
        trust_domain: String::from("dom_rot"),
        power_mw_sustained: Some(5.0),
        power_mw_burst: Some(35.0),
    });
    bundle.intent.instances.push(Instance {
        hierarchical_id: String::from("security.nor_mux.U43"),
        refdes: String::from("U43"),
        uuid: String::from("00000000-0000-5000-8000-000000000043"),
        mpn: String::from("TMUX1574PWR"),
        truth_sha256: None,
        trust_domain: String::from("dom_rot"),
        power_mw_sustained: Some(0.5),
        power_mw_burst: Some(4.0),
    });
    bundle.intent.instances.push(Instance {
        hierarchical_id: String::from("audio.bb_pcm_iso.U44"),
        refdes: String::from("U44"),
        uuid: String::from("00000000-0000-5000-8000-000000000044"),
        mpn: String::from("TXU0204PWR"),
        truth_sha256: None,
        trust_domain: String::from("dom_ec"),
        power_mw_sustained: Some(1.0),
        power_mw_burst: Some(5.0),
    });
    bundle.intent.instances.push(Instance {
        hierarchical_id: String::from("security.bb_ri_gate.U46"),
        refdes: String::from("U46"),
        uuid: String::from("00000000-0000-5000-8000-000000000046"),
        mpn: String::from("SN74LVC1G08DBVR"),
        truth_sha256: None,
        trust_domain: String::from("dom_ec"),
        power_mw_sustained: Some(0.1),
        power_mw_burst: Some(1.5),
    });

    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_ec_rot_spi"),
        from_domain: String::from("dom_ec"),
        to_domain: String::from("dom_rot"),
        bus_type: BusType::Spi,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::BuriedShielded),
        shared_bus_address: None,
    });
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_ec_nor_spi"),
        from_domain: String::from("dom_ec"),
        to_domain: String::from("dom_rot"),
        bus_type: BusType::Spi,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::BuriedShielded),
        shared_bus_address: None,
    });
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_ap_nor_fspi"),
        from_domain: String::from("dom_ap"),
        to_domain: String::from("dom_rot"),
        bus_type: BusType::Spi,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::BuriedShielded),
        shared_bus_address: None,
    });
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_ap_ec_i2c"),
        from_domain: String::from("dom_ap"),
        to_domain: String::from("dom_ec"),
        bus_type: BusType::I2c,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: Some(String::from("0x38")),
    });
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_bb_audio_pcm"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_av"),
        bus_type: BusType::I2s,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_bb_ec_ri"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_ec"),
        bus_type: BusType::Gpio,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });

    if let Some(cell_sw) = bundle
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
    {
        cell_sw.isolated_signals.extend([
            String::from("BB_PCM_CLK"),
            String::from("BB_PCM_SYNC"),
            String::from("BB_PCM_DIN"),
            String::from("BB_PCM_DOUT"),
            String::from("BB_RI_WAKE"),
        ]);
    }

    let add_pin = |pad_id: &str,
                   peripheral: &str,
                   signal: &str,
                   mux_mode: &str,
                   bus_id: Option<&str>,
                   i2c_addr: Option<&str>| {
        phone_contract::intent::PinmuxAssignment {
            pad_id: String::from(pad_id),
            peripheral: String::from(peripheral),
            signal: String::from(signal),
            bank_rail: String::from("1V8_AON"),
            peer_io_v: 1.8,
            mux_mode: String::from(mux_mode),
            bus_id: bus_id.map(String::from),
            i2c_addr_7bit: i2c_addr.map(String::from),
        }
    };
    bundle.intent.pinmux_assignments.extend([
        add_pin(
            "EC_PA15_SPI3_NSS",
            "security.nor_mux.U43",
            "S1A_CS_N",
            "AF6_SPI3",
            Some("ec_spi3"),
            None,
        ),
        add_pin(
            "EC_PC10_SPI3_SCK",
            "security.nor_mux.U43",
            "S2A_SCK",
            "AF6_SPI3",
            Some("ec_spi3"),
            None,
        ),
        add_pin(
            "EC_PC12_SPI3_MOSI",
            "security.nor_mux.U43",
            "S3A_MOSI",
            "AF6_SPI3",
            Some("ec_spi3"),
            None,
        ),
        add_pin(
            "EC_PC11_SPI3_MISO",
            "security.nor_mux.U43",
            "S4A_MISO",
            "AF6_SPI3",
            Some("ec_spi3"),
            None,
        ),
        add_pin(
            "AP_AU34_FSPI_CS0N_M2",
            "security.nor_mux.U43",
            "S1B_CS0N",
            "FSPI_M2",
            Some("ap_fspi_m2"),
            None,
        ),
        add_pin(
            "AP_AV38_FSPI_CLK_M2",
            "security.nor_mux.U43",
            "S2B_CLK",
            "FSPI_M2",
            Some("ap_fspi_m2"),
            None,
        ),
        add_pin(
            "AP_AR38_FSPI_D0_M2",
            "security.nor_mux.U43",
            "S3B_D0",
            "FSPI_M2",
            Some("ap_fspi_m2"),
            None,
        ),
        add_pin(
            "AP_AR37_FSPI_D1_M2",
            "security.nor_mux.U43",
            "S4B_D1",
            "FSPI_M2",
            Some("ap_fspi_m2"),
            None,
        ),
        add_pin(
            "EC_PB3_NOR_MUX_SEL",
            "security.nor_mux.U43",
            "SEL",
            "GPIO_PP",
            None,
            None,
        ),
        add_pin(
            "EC_PB4_NOR_MUX_EN_N",
            "security.nor_mux.U43",
            "EN_N",
            "GPIO_PP",
            None,
            None,
        ),
        add_pin(
            "EC_PB13_I2C2_SCL",
            "ec.ctrl.U3",
            "PB13",
            "AF4_I2C2",
            Some("ap_ec_i2c"),
            Some("0x38"),
        ),
        add_pin(
            "EC_PB14_I2C2_SDA",
            "ec.ctrl.U3",
            "PB14",
            "AF4_I2C2",
            Some("ap_ec_i2c"),
            Some("0x38"),
        ),
        add_pin(
            "EC_PC5_BB_RI_WAKE",
            "security.bb_ri_gate.U46",
            "Y",
            "WKUP5",
            None,
            None,
        ),
        add_pin(
            "BB_PCM_ISO_CLK",
            "audio.bb_pcm_iso.U44",
            "A1",
            "PCM_1V8",
            Some("bb_pcm_i2s"),
            None,
        ),
    ]);
    bundle
}

fn sample_valid_ec_protocol() -> EcProtocolSpec {
    EcProtocolSpec {
        schema_version: String::from("0.1.0"),
        bus_id: String::from("ap_ec_i2c"),
        target_addr_7bit: String::from("0x38"),
        io_voltage_v: 1.8,
        ec_i2c1_sda_hold_ns: 150,
        opcodes: vec![
            mk_opcode("0x01", "GET_SWITCH_STATE", "read"),
            mk_opcode("0x02", "GET_RAIL_TELEMETRY", "read"),
            mk_opcode("0x03", "GET_BATTERY_PD", "read"),
            mk_opcode("0x04", "GET_BOOT_STATUS", "read"),
            mk_opcode("0x05", "ACK_BOOT_OK", "write"),
            mk_opcode("0x06", "GET_WAKE_REASON", "read"),
            mk_opcode("0x07", "SET_RTC_ALARM", "write"),
            mk_opcode("0x08", "SET_CHARGE_LIMIT_CONSERVATIVE", "write"),
        ],
    }
}

#[test]
fn bus_link_isolation_audits_i2s_gpio_uart_sdio_usb_links() {
    // Unisolated I2S (PCM) and GPIO (RI) between baseband and SensorsAv/EC MUST fail.
    let mut uniso = load_baseline_bundle();
    uniso.intent.bus_links.push(BusLink {
        link_id: String::from("bb_codec_pcm"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_av"),
        bus_type: BusType::I2s,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    uniso.intent.bus_links.push(BusLink {
        link_id: String::from("bb_ec_ri"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_ec"),
        bus_type: BusType::Gpio,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    let (r_fail, p_fail) = evaluate_security(&uniso, true);
    assert!(r_fail.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.bb_codec_pcm")
    }));
    assert!(r_fail.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.bb_ec_ri")
    }));
    assert!(
        !p_fail
            .kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_cell")
            .expect("cell audit")
            .clean
    );

    // Partial PCM (missing BB_PCM_SYNC) and bare "PCM"/"RI" MUST still fail!
    let mut partial_pcm = uniso.clone();
    partial_pcm
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
        .expect("cell sw")
        .isolated_signals
        .extend([
            String::from("BB_PCM_CLK"),
            String::from("BB_PCM_DIN"),
            String::from("BB_PCM_DOUT"),
            String::from("PCM"),
            String::from("RI"),
        ]);
    let (r_partial, _) = evaluate_security(&partial_pcm, true);
    assert!(r_partial.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.bb_codec_pcm")
    }));
    assert!(r_partial.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.bb_ec_ri")
    }));

    // Adding all 4 SW1-isolated PCM wires + explicit RI signal clears those findings.
    let cell_sw = uniso
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
        .expect("cell sw");
    cell_sw.isolated_signals.extend([
        String::from("BB_PCM_CLK"),
        String::from("BB_PCM_SYNC"),
        String::from("BB_PCM_DIN"),
        String::from("BB_PCM_DOUT"),
        String::from("BB_RI_N"),
    ]);
    let (r_ok, p_ok) = evaluate_security(&uniso, true);
    assert!(r_ok.is_clean(), "unexpected diagnostics: {r_ok:#?}");
    assert!(
        p_ok.kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_cell")
            .expect("cell audit")
            .clean
    );

    struct BusGroupCase {
        link_id: &'static str,
        from_dom: &'static str,
        bus_type: BusType,
        partial_sigs: &'static [&'static str],
        complete_sigs: &'static [&'static str],
    }

    // Full signal-group checks for UART, SDIO, USB2, USB3 (including partial-group rejections).
    let cases = [
        BusGroupCase {
            link_id: "gnss_av_uart",
            from_dom: "dom_gnss",
            bus_type: BusType::Uart,
            partial_sigs: &["GNSS_UART_TX"],
            complete_sigs: &["GNSS_UART_TX", "GNSS_UART_RX"],
        },
        BusGroupCase {
            link_id: "wifi_ap_sdio",
            from_dom: "dom_wifi",
            bus_type: BusType::Sdio,
            partial_sigs: &[
                "WIFI_SDIO_CLK",
                "WIFI_SDIO_CMD",
                "WIFI_SDIO_D0",
                "WIFI_SDIO_D1",
                "WIFI_SDIO_D3",
            ],
            complete_sigs: &[
                "WIFI_SDIO_CLK",
                "WIFI_SDIO_CMD",
                "WIFI_SDIO_D0",
                "WIFI_SDIO_D1",
                "WIFI_SDIO_D2",
                "WIFI_SDIO_D3",
            ],
        },
        BusGroupCase {
            link_id: "bb_rot_usb2",
            from_dom: "dom_baseband",
            bus_type: BusType::Usb2,
            partial_sigs: &["BB_USB_DP"],
            complete_sigs: &["BB_USB_DP", "BB_USB_DM"],
        },
        BusGroupCase {
            link_id: "bb_ap_usb3",
            from_dom: "dom_baseband",
            bus_type: BusType::Usb3,
            partial_sigs: &["BB_USB3_TX_P", "BB_USB3_RX_P"],
            complete_sigs: &[
                "BB_USB3_TX_P",
                "BB_USB3_TX_N",
                "BB_USB3_RX_P",
                "BB_USB3_RX_N",
            ],
        },
    ];

    for case in cases {
        let BusGroupCase {
            link_id,
            from_dom,
            bus_type,
            partial_sigs,
            complete_sigs,
        } = case;
        let mut b = load_baseline_bundle();
        // Remove existing baseband USB2 link when testing baseband USB2/USB3 cleanly.
        if from_dom == "dom_baseband" {
            b.intent
                .bus_links
                .retain(|l| l.link_id != "link_ap_baseband_usb");
        }
        if let Some(sw) = b.intent.kill_switches.iter_mut().find(|s| {
            matches!(
                (from_dom, s.domain),
                ("dom_gnss", KillSwitchDomain::Gnss)
                    | ("dom_wifi", KillSwitchDomain::WifiBt)
                    | ("dom_baseband", KillSwitchDomain::Cellular)
            )
        }) {
            sw.isolated_signals = partial_sigs.iter().map(|s| String::from(*s)).collect();
        }
        b.intent.bus_links.push(BusLink {
            link_id: String::from(link_id),
            from_domain: String::from(from_dom),
            to_domain: String::from("dom_av"),
            bus_type,
            dma_capable: false,
            iommu_gated: false,
            layer_class: Some(LayerClass::Inner),
            shared_bus_address: None,
        });
        let (rep, _) = evaluate_security(&b, true);
        assert!(
            rep.errors.iter().any(|d| {
                d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                    && d.target.as_deref() == Some(&format!("security.bus.{link_id}"))
            }),
            "expected KILLSWITCH_BACKPOWER_PATH for partial {link_id}, got: {:#?}",
            rep.errors
        );

        // Completing the signal group clears this link's error.
        if let Some(sw) = b.intent.kill_switches.iter_mut().find(|s| {
            matches!(
                (from_dom, s.domain),
                ("dom_gnss", KillSwitchDomain::Gnss)
                    | ("dom_wifi", KillSwitchDomain::WifiBt)
                    | ("dom_baseband", KillSwitchDomain::Cellular)
            )
        }) {
            sw.isolated_signals = complete_sigs.iter().map(|s| String::from(*s)).collect();
        }
        let (rep2, _) = evaluate_security(&b, true);
        assert!(
            !rep2
                .errors
                .iter()
                .any(|d| d.target.as_deref() == Some(&format!("security.bus.{link_id}"))),
            "unexpected false positive for complete {link_id}: {rep2:#?}"
        );
    }
}

#[test]
fn f10_p3_1_strict_signal_groups_pinmux_reversed_and_multi_link() {
    // 1. BB_RI_WAKE replaced by BB_RESET_N -> MUST fail!
    let mut ri_reset = load_revb_fixture_bundle();
    let cell = ri_reset
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
        .expect("cell");
    cell.isolated_signals.retain(|s| s != "BB_RI_WAKE");
    cell.isolated_signals.push(String::from("BB_RESET_N"));
    let (r_reset, _) = evaluate_security(&ri_reset, true);
    assert!(r_reset.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.link_bb_ec_ri")
    }));

    // 2. Short link ID `ri` with PRIMARY_CLK and SPRING_CLK -> MUST fail!
    let mut short_ri = load_baseline_bundle();
    short_ri.intent.bus_links.push(BusLink {
        link_id: String::from("ri"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_ec"),
        bus_type: BusType::Gpio,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    short_ri
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
        .expect("cell")
        .isolated_signals
        .extend([String::from("PRIMARY_CLK"), String::from("SPRING_CLK")]);
    let (r_short, _) = evaluate_security(&short_ri, true);
    assert!(r_short.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.ri")
    }));

    // 3. B07: Dropping ONLY link_bb_audio_pcm (with pads & isolated_signals intact) -> FAIL!
    let mut dropped_pcm_only = load_revb_fixture_bundle();
    dropped_pcm_only
        .intent
        .bus_links
        .retain(|l| l.link_id != "link_bb_audio_pcm");
    let (r_pcm_only, p_pcm_only) = evaluate_security(&dropped_pcm_only, true);
    assert!(
        r_pcm_only.errors.iter().any(|d| {
            d.code == DiagnosticCode::ErcError
                && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                && d.target.as_deref() == Some("security.pinmux.bb_pcm")
        }),
        "dropping only link_bb_audio_pcm must fail even with isolated_signals intact: {:#?}",
        r_pcm_only.errors
    );
    assert!(
        !p_pcm_only
            .kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_cell")
            .expect("cell")
            .clean
    );

    // 3b. B07: Dropping ONLY link_bb_ec_ri (with pads & isolated_signals intact) -> FAIL!
    let mut dropped_ri_only = load_revb_fixture_bundle();
    dropped_ri_only
        .intent
        .bus_links
        .retain(|l| l.link_id != "link_bb_ec_ri");
    let (r_ri_only, p_ri_only) = evaluate_security(&dropped_ri_only, true);
    assert!(
        r_ri_only.errors.iter().any(|d| {
            d.code == DiagnosticCode::ErcError
                && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                && d.target.as_deref() == Some("security.pinmux.bb_ri")
        }),
        "dropping only link_bb_ec_ri must fail even with isolated_signals intact: {:#?}",
        r_ri_only.errors
    );
    assert!(
        !p_ri_only
            .kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_cell")
            .expect("cell")
            .clean
    );

    // 3c. B07: Usb3 differential legs (full 4-wire PASS, aggregate USB3_TX/RX PASS, missing TX_N or RX_N FAIL)
    for (label, sigs, should_pass) in [
        (
            "usb3_tx_p_rx_p_only",
            vec!["BB_USB3_TX_P", "BB_USB3_RX_P"],
            false,
        ),
        (
            "usb3_drop_only_tx_n",
            vec!["BB_USB3_TX_P", "BB_USB3_RX_P", "BB_USB3_RX_N"],
            false,
        ),
        (
            "usb3_drop_only_rx_n",
            vec!["BB_USB3_TX_P", "BB_USB3_TX_N", "BB_USB3_RX_P"],
            false,
        ),
        (
            "usb3_full_diff_legs",
            vec![
                "BB_USB3_TX_P",
                "BB_USB3_TX_N",
                "BB_USB3_RX_P",
                "BB_USB3_RX_N",
            ],
            true,
        ),
        (
            "usb3_aggregate_pair_aliases",
            vec!["USB3_TX", "USB3_RX"],
            true,
        ),
    ] {
        let mut usb3_b = load_baseline_bundle();
        usb3_b
            .intent
            .bus_links
            .retain(|l| l.link_id != "link_ap_baseband_usb");
        usb3_b.intent.bus_links.push(BusLink {
            link_id: String::from("link_bb_ap_usb3"),
            from_domain: String::from("dom_baseband"),
            to_domain: String::from("dom_ap"),
            bus_type: BusType::Usb3,
            dma_capable: false,
            iommu_gated: false,
            layer_class: Some(LayerClass::Inner),
            shared_bus_address: None,
        });
        usb3_b
            .intent
            .kill_switches
            .iter_mut()
            .find(|s| s.domain == KillSwitchDomain::Cellular)
            .expect("cell")
            .isolated_signals = sigs.into_iter().map(String::from).collect();
        let (rep, proof) = evaluate_security(&usb3_b, true);
        let cell_clean = proof
            .kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_cell")
            .expect("cell")
            .clean;
        if should_pass {
            assert!(
                rep.is_clean(),
                "case `{label}` expected clean PASS, got: {:#?}",
                rep.errors
            );
            assert!(cell_clean, "case `{label}` expected kill_sw_cell clean");
        } else {
            assert!(
                rep.errors.iter().any(|d| {
                    d.code == DiagnosticCode::ErcError
                        && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                        && d.target.as_deref() == Some("security.bus.link_bb_ap_usb3")
                }),
                "case `{label}` expected KILLSWITCH_BACKPOWER_PATH, got: {:#?}",
                rep.errors
            );
            assert!(
                !cell_clean,
                "case `{label}` expected kill_sw_cell dirty (clean=false)"
            );
        }
    }

    // 4. Reversed endpoints (dom_av -> dom_baseband, dom_ec -> dom_baseband) -> MUST enforce!
    let mut rev_ep = load_baseline_bundle();
    rev_ep.intent.bus_links.push(BusLink {
        link_id: String::from("link_av_bb_pcm_rev"),
        from_domain: String::from("dom_av"),
        to_domain: String::from("dom_baseband"),
        bus_type: BusType::I2s,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    rev_ep.intent.bus_links.push(BusLink {
        link_id: String::from("link_ec_bb_ri_rev"),
        from_domain: String::from("dom_ec"),
        to_domain: String::from("dom_baseband"),
        bus_type: BusType::Gpio,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    let (r_rev, _) = evaluate_security(&rev_ep, true);
    assert!(r_rev.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.link_av_bb_pcm_rev")
    }));
    assert!(r_rev.errors.iter().any(|d| {
        d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.target.as_deref() == Some("security.bus.link_ec_bb_ri_rev")
    }));

    // 5. Two links of the SAME type on the same kill-switched domain: one UART pair cannot cover both!
    let mut two_uarts = load_baseline_bundle();
    two_uarts.intent.bus_links.push(BusLink {
        link_id: String::from("link_ap_wlan_diag_uart"),
        from_domain: String::from("dom_ap"),
        to_domain: String::from("dom_wifi"),
        bus_type: BusType::Uart,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    two_uarts.intent.bus_links.push(BusLink {
        link_id: String::from("link_ap_bt_uart"),
        from_domain: String::from("dom_ap"),
        to_domain: String::from("dom_wifi"),
        bus_type: BusType::Uart,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });
    two_uarts
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::WifiBt)
        .expect("wifi")
        .isolated_signals = vec![String::from("BT_UART_TX"), String::from("BT_UART_RX")];
    let (r_two, _) = evaluate_security(&two_uarts, true);
    assert!(
        r_two.errors.iter().any(|d| {
            d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                && d.target.as_deref() == Some("security.bus.link_ap_wlan_diag_uart")
        }),
        "expected link_ap_wlan_diag_uart failure even when listed before link_ap_bt_uart: {:#?}",
        r_two.errors
    );
    assert!(
        !r_two
            .errors
            .iter()
            .any(|d| d.target.as_deref() == Some("security.bus.link_ap_bt_uart")),
        "link_ap_bt_uart should stay satisfied by BT_UART_TX/RX"
    );
}

#[test]
fn cut_rails_hardening_rejects_duplicate_shared_and_core_rails() {
    // Duplicate rail in single switch
    let mut dup = load_baseline_bundle();
    dup.intent.kill_switches[0]
        .cut_rails
        .push(String::from("VBAT_BB"));
    let (r_dup, _) = evaluate_security(&dup, true);
    assert!(r_dup.errors.iter().any(|d| {
        d.code == DiagnosticCode::ErcError
            && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.message.contains("duplicate rail")
    }));

    // Shared rail across two kill switches MUST mark BOTH switches clean=false!
    let mut shared = load_baseline_bundle();
    shared.intent.kill_switches[1]
        .cut_rails
        .push(String::from("VBAT_BB"));
    let (r_shared, p_shared) = evaluate_security(&shared, true);
    assert!(r_shared.errors.iter().any(|d| {
        d.code == DiagnosticCode::ErcError
            && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.message.contains("multiple kill switches")
    }));
    assert!(
        !p_shared.kill_switch_audit[0].clean,
        "earlier switch claiming shared rail MUST also be marked clean=false"
    );
    assert!(
        !p_shared.kill_switch_audit[1].clean,
        "later switch claiming shared rail MUST be marked clean=false"
    );

    // Duplicate switch_id MUST fail and mark ALL colliding switches clean=false!
    let mut dup_id = load_baseline_bundle();
    let cloned_sw = KillSwitch {
        switch_id: dup_id.intent.kill_switches[0].switch_id.clone(),
        domain: KillSwitchDomain::Camera,
        cut_rails: vec![String::from("VDD_CAM_2V8")],
        isolated_signals: Vec::new(),
        unisolated_signals: Vec::new(),
        ec_telemetry_readonly: Some(true),
    };
    dup_id.intent.kill_switches.push(cloned_sw);
    let (r_dupid, p_dupid) = evaluate_security(&dup_id, true);
    assert!(r_dupid.errors.iter().any(|d| {
        d.code == DiagnosticCode::ErcError
            && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.message.contains("Duplicate kill switch_id")
    }));
    assert!(!p_dupid.kill_switch_audit[0].clean);
    assert!(!p_dupid.kill_switch_audit.last().expect("last").clean);

    // Core rails forbidden in cut_rails[] by name (including VDD_DDR* and VDD_3V3_IO)
    for core_rail in [
        "1V8_AON",
        "VSYS_NVDC",
        "VDD_LOGIC_0V75",
        "VDD_CPU_BIG_0V85",
        "vdd_cpu_lit_0v8",
        "VDD_DDR_VDD2_1V1",
        "VDD_3V3_IO",
    ] {
        let mut core = load_baseline_bundle();
        core.intent.kill_switches[0]
            .cut_rails
            .push(String::from(core_rail));
        let (r_core, _) = evaluate_security(&core, true);
        assert!(
            r_core.errors.iter().any(|d| {
                d.code == DiagnosticCode::ErcError
                    && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                    && d.message.contains(core_rail)
            }),
            "expected core rail rejection for {core_rail}"
        );
    }

    // Structural core-sink rail detection: renamed rails sinking AP (U1), RoT (U2), or EC (U3)
    for (rail_name, sink_id) in [
        ("VDD_CUSTOM_AP_RAIL", "ap.core.U1"),
        ("VDD_CUSTOM_ROT_RAIL", "security.rot.U2"),
        ("VDD_CUSTOM_EC_RAIL", "ec.ctrl.U3"),
    ] {
        let mut renamed = load_baseline_bundle();
        renamed.intent.power_rails.push(PowerRail {
            rail_id: String::from(rail_name),
            source_ref: String::from("power.pmic.U5"),
            v_nom_v: 1.8,
            v_tol_pct: Some(3.0),
            i_rated_ma: 1000.0,
            load_ma_steady: 100.0,
            load_ma_burst: 300.0,
            max_ir_drop_pct: Some(2.0),
            switching_freq_mhz: Some(2.2),
            sinks: Some(vec![String::from(sink_id)]),
        });
        renamed.intent.kill_switches[0]
            .cut_rails
            .push(String::from(rail_name));
        let (r_ren, _) = evaluate_security(&renamed, true);
        assert!(
            r_ren.errors.iter().any(|d| {
                d.code == DiagnosticCode::ErcError
                    && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                    && d.message.contains(rail_name)
                    && d.message.contains(sink_id)
            }),
            "expected structural core-sink rejection for {rail_name} -> {sink_id}, got: {:#?}",
            r_ren.errors
        );
    }

    // Rev B / Rev A.2 guardrail: VDD_WIFI_VIO_1V8 sinking switched Wi-Fi isolators in dom_ec stays ALLOWED!
    let rev_a_path =
        repo_root().join("designs/phase4a-carrier/rev-a-release/electrical-intent.json");
    let rev_a_intent: ElectricalIntent =
        serde_json::from_str(&std::fs::read_to_string(rev_a_path).expect("rev a"))
            .expect("parse rev a");
    let (rev_a_rep, rev_a_proof) = evaluate_security(
        &SecArchBundle {
            intent: rev_a_intent,
            policy: None,
            component_truths: Vec::new(),
        },
        true,
    );
    assert!(
        rev_a_proof
            .kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_wifi")
            .expect("wifi audit")
            .clean,
        "VDD_WIFI_VIO_1V8 sinking switched Wi-Fi isolators must stay allowed: {:#?}",
        rev_a_rep.errors
    );
}

#[test]
fn zero_false_positives_on_sample_and_phase4a_intents() {
    let root = repo_root();
    let paths = [
        root.join("examples/sample-electrical-intent.json"),
        root.join("designs/phase4a-carrier/electrical-intent.json"),
        root.join("designs/phase4a-carrier/rev-a-release/electrical-intent.json"),
        root.join("designs/phase4a-carrier/rev-b-delta/electrical-intent-revb.json"),
    ];
    for path in paths {
        let raw = std::fs::read_to_string(&path).expect("read intent");
        let intent: ElectricalIntent = serde_json::from_str(&raw).expect("parse intent");
        let bundle = SecArchBundle {
            intent,
            policy: None,
            component_truths: Vec::new(),
        };
        let (report, _) = evaluate_security(&bundle, true);
        let ks_errors: Vec<_> = report
            .errors
            .iter()
            .filter(|d| {
                matches!(
                    d.subcode.as_deref(),
                    Some("KILLSWITCH_BACKPOWER_PATH" | "KILLSWITCH_BUS_HANG")
                )
            })
            .collect();
        assert!(
            ks_errors.is_empty(),
            "false positive kill-switch errors on {}: {ks_errors:#?}",
            path.display()
        );
        // Parity: optional Rev B fact keys must stay omitted when extras is None.
        assert!(report.facts.get("boot_nor_mux_verified").is_none());
        assert!(report.facts.get("ec_protocol_verified").is_none());
    }
}

#[test]
fn boot_nor_mux_validation_pass_and_all_failure_modes() {
    let bundle = load_revb_fixture_bundle();
    let valid_extras = SecArchExtras {
        boot_nor_mux: Some(sample_valid_boot_nor_mux()),
        ec_protocol: None,
    };
    let (ok_rep, ok_proof) = evaluate_security_with_extras(&bundle, Some(&valid_extras), true);
    assert!(ok_rep.is_clean(), "unexpected errors: {ok_rep:#?}");
    assert!(ok_proof.rot_chain_complete);
    assert_eq!(
        ok_rep.facts.get("boot_nor_mux_verified"),
        Some(&json!(true))
    );
    assert!(ok_rep.facts.get("ec_protocol_verified").is_none());

    // Spec-side failure modes (schema_version, voltage, non-canonical / substring FSPI trick, refs, MPN)
    let mut bad_ver = sample_valid_boot_nor_mux();
    bad_ver.schema_version = String::from("0.2.0");
    let mut bad_v = sample_valid_boot_nor_mux();
    bad_v.io_voltage_v = 3.3;
    let mut bad_bus = sample_valid_boot_nor_mux();
    bad_bus.ap_fspi_bus = String::from("ap_spi1");
    let mut bad_fake_fspi = sample_valid_boot_nor_mux();
    bad_fake_fspi.ap_fspi_bus = String::from("fake_fspi_spi1");
    let mut bad_nan = sample_valid_boot_nor_mux();
    bad_nan.io_voltage_v = f64::NAN;
    let mut bad_flash = sample_valid_boot_nor_mux();
    bad_flash.flash_ref = String::from("memory.boot_nor.MISSING");
    let mut bad_mux_ref = sample_valid_boot_nor_mux();
    bad_mux_ref.mux_ref = String::from("security.nor_mux.MISSING");
    let mut bad_mpn = sample_valid_boot_nor_mux();
    bad_mpn.mux_mpn = String::from("WRONG_MUX_MPN");
    let mut bad_ec_bus = sample_valid_boot_nor_mux();
    bad_ec_bus.ec_spi_bus = String::from("ec_spi99");

    for (label, mux) in [
        ("schema_version", bad_ver),
        ("voltage_3v3", bad_v),
        ("non_fspi_bus", bad_bus),
        ("fake_fspi_spi1", bad_fake_fspi),
        ("voltage_nan", bad_nan),
        ("wrong_flash_ref", bad_flash),
        ("wrong_mux_ref", bad_mux_ref),
        ("wrong_mux_mpn", bad_mpn),
        ("missing_ec_spi_bus", bad_ec_bus),
    ] {
        let ex = SecArchExtras {
            boot_nor_mux: Some(mux),
            ec_protocol: None,
        };
        let (rep, proof) = evaluate_security_with_extras(&bundle, Some(&ex), true);
        assert!(
            rep.errors.iter().any(|d| {
                d.code == DiagnosticCode::Unconnected
                    && d.subcode.as_deref() == Some("ROT_BOOTCHAIN_BROKEN")
            }),
            "expected ROT_BOOTCHAIN_BROKEN for {label}, got: {:#?}",
            rep.errors
        );
        assert!(!proof.rot_chain_complete, "case {label}");
        assert_eq!(
            rep.facts.get("boot_nor_mux_verified"),
            Some(&json!(false)),
            "case {label}"
        );
    }

    // Intent-side cross-check failures: missing NOR links, outer-layer NOR link, missing SEL/EN_N pinmux
    let mut no_ec_nor = load_revb_fixture_bundle();
    no_ec_nor
        .intent
        .bus_links
        .retain(|l| l.link_id != "link_ec_nor_spi");
    let mut no_ap_nor = load_revb_fixture_bundle();
    no_ap_nor
        .intent
        .bus_links
        .retain(|l| l.link_id != "link_ap_nor_fspi");
    let mut outer_nor = load_revb_fixture_bundle();
    outer_nor
        .intent
        .bus_links
        .iter_mut()
        .find(|l| l.link_id == "link_ap_nor_fspi")
        .expect("ap nor link")
        .layer_class = Some(LayerClass::Outer);
    let mut no_sel = load_revb_fixture_bundle();
    no_sel
        .intent
        .pinmux_assignments
        .retain(|p| !(p.peripheral == "security.nor_mux.U43" && p.signal == "SEL"));
    let mut no_en_n = load_revb_fixture_bundle();
    no_en_n
        .intent
        .pinmux_assignments
        .retain(|p| !(p.peripheral == "security.nor_mux.U43" && p.signal == "EN_N"));
    let mut ec_wrong_side = load_revb_fixture_bundle();
    ec_wrong_side
        .intent
        .pinmux_assignments
        .iter_mut()
        .find(|p| p.pad_id == "EC_PA15_SPI3_NSS")
        .expect("ec_spi3 cs pin")
        .signal = String::from("S1B_CS_N");
    let mut ap_wrong_side = load_revb_fixture_bundle();
    ap_wrong_side
        .intent
        .pinmux_assignments
        .iter_mut()
        .find(|p| p.pad_id == "AP_AU34_FSPI_CS0N_M2")
        .expect("ap_fspi_m2 cs pin")
        .signal = String::from("S1A_CS0N");

    // B08 single-mutation negatives:
    // (a) flash_ref pointing to storage.emmc.U23
    let mut emmc_bundle = load_revb_fixture_bundle();
    emmc_bundle.intent.instances.push(Instance {
        hierarchical_id: String::from("storage.emmc.U23"),
        refdes: String::from("U23"),
        uuid: String::from("00000000-0000-5000-8000-000000000023"),
        mpn: String::from("FEMDNN064G-C9A61"),
        truth_sha256: None,
        trust_domain: String::from("dom_ap"),
        power_mw_sustained: Some(70.0),
        power_mw_burst: Some(280.0),
    });
    let mut emmc_mux = sample_valid_boot_nor_mux();
    emmc_mux.flash_ref = String::from("storage.emmc.U23");
    let (emmc_rep, emmc_proof) = evaluate_security_with_extras(
        &emmc_bundle,
        Some(&SecArchExtras {
            boot_nor_mux: Some(emmc_mux),
            ec_protocol: None,
        }),
        true,
    );
    assert!(
        emmc_rep.errors.iter().any(|d| {
            d.code == DiagnosticCode::Unconnected
                && d.subcode.as_deref() == Some("ROT_BOOTCHAIN_BROKEN")
        }),
        "flash_ref=storage.emmc.U23 must fail with ROT_BOOTCHAIN_BROKEN: {:#?}",
        emmc_rep.errors
    );
    assert!(!emmc_proof.rot_chain_complete);
    assert_eq!(
        emmc_rep.facts.get("boot_nor_mux_verified"),
        Some(&json!(false))
    );

    // (b) removing ONLY S3A_MOSI
    let mut drop_s3a = load_revb_fixture_bundle();
    drop_s3a
        .intent
        .pinmux_assignments
        .retain(|p| p.signal != "S3A_MOSI");

    // (c) removing ONLY S4B_D1
    let mut drop_s4b = load_revb_fixture_bundle();
    drop_s4b
        .intent
        .pinmux_assignments
        .retain(|p| p.signal != "S4B_D1");

    // (d) changing SEL pad_id to EC_PB5_NOR_MUX_SEL (and EN_N pad_id to EC_PB6_NOR_MUX_EN_N)
    let mut bad_sel_pad = load_revb_fixture_bundle();
    bad_sel_pad
        .intent
        .pinmux_assignments
        .iter_mut()
        .find(|p| p.peripheral == "security.nor_mux.U43" && p.signal == "SEL")
        .expect("sel pin")
        .pad_id = String::from("EC_PB5_NOR_MUX_SEL");

    let mut bad_en_pad = load_revb_fixture_bundle();
    bad_en_pad
        .intent
        .pinmux_assignments
        .iter_mut()
        .find(|p| p.peripheral == "security.nor_mux.U43" && p.signal == "EN_N")
        .expect("en_n pin")
        .pad_id = String::from("EC_PB6_NOR_MUX_EN_N");

    for (label, b_bad) in [
        ("missing_ec_nor_link", no_ec_nor),
        ("missing_ap_nor_link", no_ap_nor),
        ("outer_layer_nor_link", outer_nor),
        ("missing_sel_pinmux", no_sel),
        ("missing_en_n_pinmux", no_en_n),
        ("ec_spi3_wrong_sel_side", ec_wrong_side),
        ("ap_fspi_m2_wrong_sel_side", ap_wrong_side),
        ("drop_only_s3a_mosi", drop_s3a),
        ("drop_only_s4b_d1", drop_s4b),
        ("sel_pad_ec_pb5_nor_mux_sel", bad_sel_pad),
        ("en_n_pad_ec_pb6_nor_mux_en_n", bad_en_pad),
    ] {
        let (rep, proof) = evaluate_security_with_extras(&b_bad, Some(&valid_extras), true);
        assert!(
            has_subcode(&rep, "ROT_BOOTCHAIN_BROKEN"),
            "expected ROT_BOOTCHAIN_BROKEN for {label}, got: {:#?}",
            rep.errors
        );
        assert!(!proof.rot_chain_complete, "case {label}");
        assert_eq!(
            rep.facts.get("boot_nor_mux_verified"),
            Some(&json!(false)),
            "case {label}"
        );
    }

    // All 6 boolean invariants
    for flag_idx in 0..6 {
        let mut mux = sample_valid_boot_nor_mux();
        match flag_idx {
            0 => mux.ec_owns_at_reset = false,
            1 => mux.ap_held_in_reset_until_verified = false,
            2 => mux.break_before_make = false,
            3 => mux.rot_verifies_before_handoff = false,
            4 => mux.mutual_exclusion_enforced = false,
            _ => mux.reset_pull_defaults_safe = false,
        }
        let ex = SecArchExtras {
            boot_nor_mux: Some(mux),
            ec_protocol: None,
        };
        let (rep, proof) = evaluate_security_with_extras(&bundle, Some(&ex), true);
        assert!(has_subcode(&rep, "ROT_BOOTCHAIN_BROKEN"));
        assert!(!proof.rot_chain_complete);
        assert_eq!(rep.facts.get("boot_nor_mux_verified"), Some(&json!(false)));
    }
}

#[test]
fn ec_protocol_validation_pass_and_all_failure_modes() {
    let bundle = load_revb_fixture_bundle();
    let valid_extras = SecArchExtras {
        boot_nor_mux: None,
        ec_protocol: Some(sample_valid_ec_protocol()),
    };
    let (ok_rep, _) = evaluate_security_with_extras(&bundle, Some(&valid_extras), true);
    assert!(ok_rep.is_clean(), "unexpected errors: {ok_rep:#?}");
    assert_eq!(ok_rep.facts.get("ec_protocol_verified"), Some(&json!(true)));
    assert!(ok_rep.facts.get("boot_nor_mux_verified").is_none());

    // Exact boundary: 100 ns + uppercase hex normalization (0X38) + reordered opcodes MUST pass cleanly
    let mut p_100 = sample_valid_ec_protocol();
    p_100.ec_i2c1_sda_hold_ns = 100;
    p_100.target_addr_7bit = String::from("0X38");
    p_100.opcodes.reverse();
    let (rep_100, _) = evaluate_security_with_extras(
        &bundle,
        Some(&SecArchExtras {
            boot_nor_mux: None,
            ec_protocol: Some(p_100),
        }),
        true,
    );
    assert!(
        rep_100.is_clean(),
        "100 ns hold time + 0X38 + reordered opcodes must pass: {rep_100:#?}"
    );

    // B12: Deleting ONLY link_ap_ec_i2c MUST fail with BUS_ADDR_COLLISION & ec_protocol_verified=false
    let mut deleted_link_bundle = load_revb_fixture_bundle();
    deleted_link_bundle
        .intent
        .bus_links
        .retain(|l| l.link_id != "link_ap_ec_i2c");
    let (del_rep, _) =
        evaluate_security_with_extras(&deleted_link_bundle, Some(&valid_extras), true);
    assert!(
        del_rep.errors.iter().any(|d| {
            d.code == DiagnosticCode::Collision
                && d.subcode.as_deref() == Some("BUS_ADDR_COLLISION")
                && d.target.as_deref() == Some("security.ec_protocol.ap_ec_i2c")
        }),
        "deleting link_ap_ec_i2c must fail with targeted BUS_ADDR_COLLISION: {:#?}",
        del_rep.errors
    );
    assert_eq!(
        del_rep.facts.get("ec_protocol_verified"),
        Some(&json!(false))
    );

    // B12: Coordinated drift of protocol + bus_link + pinmux PB13/PB14 all to 0x39 MUST fail
    let mut drifted_bundle = load_revb_fixture_bundle();
    for link in &mut drifted_bundle.intent.bus_links {
        if link.link_id == "link_ap_ec_i2c" {
            link.shared_bus_address = Some(String::from("0x39"));
        }
    }
    for pmx in &mut drifted_bundle.intent.pinmux_assignments {
        if pmx.bus_id.as_deref() == Some("ap_ec_i2c") && pmx.i2c_addr_7bit.is_some() {
            pmx.i2c_addr_7bit = Some(String::from("0x39"));
        }
    }
    let mut drifted_proto = sample_valid_ec_protocol();
    drifted_proto.target_addr_7bit = String::from("0x39");
    let (drift_rep, _) = evaluate_security_with_extras(
        &drifted_bundle,
        Some(&SecArchExtras {
            boot_nor_mux: None,
            ec_protocol: Some(drifted_proto.clone()),
        }),
        true,
    );
    assert!(
        drift_rep.errors.iter().any(|d| {
            d.code == DiagnosticCode::Collision
                && d.subcode.as_deref() == Some("BUS_ADDR_COLLISION")
                && d.target.as_deref() == Some("security.ec_protocol.ap_ec_i2c")
        }),
        "coordinated 0x39 drift must fail with targeted BUS_ADDR_COLLISION: {:#?}",
        drift_rep.errors
    );
    assert_eq!(
        drift_rep.facts.get("ec_protocol_verified"),
        Some(&json!(false))
    );

    // B12: Cycle-3 canonical link/bus/U3-target endpoint cases (unit + MCP)
    let mut bare_link_bundle = load_revb_fixture_bundle();
    for link in &mut bare_link_bundle.intent.bus_links {
        if link.link_id == "link_ap_ec_i2c" {
            link.link_id = String::from("ap_ec_i2c");
        }
    }
    let mut renamed_other_bundle = load_revb_fixture_bundle();
    for link in &mut renamed_other_bundle.intent.bus_links {
        if link.link_id == "link_ap_ec_i2c" {
            link.link_id = String::from("link_other_i2c");
        }
    }
    for pmx in &mut renamed_other_bundle.intent.pinmux_assignments {
        if pmx.bus_id.as_deref() == Some("ap_ec_i2c") {
            pmx.bus_id = Some(String::from("other_i2c"));
        }
    }
    let mut renamed_other_proto = sample_valid_ec_protocol();
    renamed_other_proto.bus_id = String::from("other_i2c");

    let mut u1_only_addr_bundle = load_revb_fixture_bundle();
    for pmx in &mut u1_only_addr_bundle.intent.pinmux_assignments {
        if pmx.bus_id.as_deref() == Some("ap_ec_i2c") {
            if pmx.peripheral == "ec.ctrl.U3" {
                pmx.i2c_addr_7bit = None;
            } else if pmx.peripheral == "ap.core.U1" {
                pmx.i2c_addr_7bit = Some(String::from("0x38"));
            }
        }
    }

    // Domain reversal on link_ap_ec_i2c MUST still pass cleanly
    let mut reversed_domain_bundle = load_revb_fixture_bundle();
    for link in &mut reversed_domain_bundle.intent.bus_links {
        if link.link_id == "link_ap_ec_i2c" {
            std::mem::swap(&mut link.from_domain, &mut link.to_domain);
        }
    }
    let (rev_rep, _) =
        evaluate_security_with_extras(&reversed_domain_bundle, Some(&valid_extras), true);
    assert!(
        rev_rep.is_clean(),
        "reversed domain direction on link_ap_ec_i2c must remain valid: {rev_rep:#?}"
    );

    // B12 via MCP JSON-RPC eval: deleted link, coordinated 0x39 drift, bare link_id, other_i2c rename, and U1-only 0x38 MUST all fail
    for (label, b_case, p_case) in [
        (
            "mcp_deleted_link_ap_ec_i2c",
            deleted_link_bundle,
            sample_valid_ec_protocol(),
        ),
        ("mcp_coordinated_0x39_drift", drifted_bundle, drifted_proto),
        (
            "mcp_bare_link_id_ap_ec_i2c",
            bare_link_bundle.clone(),
            sample_valid_ec_protocol(),
        ),
        (
            "mcp_renamed_other_i2c",
            renamed_other_bundle.clone(),
            renamed_other_proto.clone(),
        ),
        (
            "mcp_u1_only_0x38_target",
            u1_only_addr_bundle.clone(),
            sample_valid_ec_protocol(),
        ),
    ] {
        let mut session = SecArchSession::new();
        let mut payload = serde_json::to_value(&b_case).expect("bundle val");
        payload["ec_protocol"] = serde_json::to_value(&p_case).expect("proto val");
        let resp = handle_jsonrpc_value(
            &mut session,
            json!({
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {
                    "name": "eval",
                    "arguments": {
                        "code": serde_json::to_string(&payload).expect("json"),
                        "strict": true
                    }
                }
            }),
        )
        .expect("mcp eval resp");
        assert_eq!(
            resp["result"]["isError"], true,
            "case `{label}` must error in MCP"
        );
        let rep_text = resp["result"]["content"][0]["text"]
            .as_str()
            .expect("mcp report text");
        let rep_json: Value = serde_json::from_str(rep_text).expect("parse mcp report");
        assert_eq!(
            rep_json["facts"]["ec_protocol_verified"], false,
            "case `{label}` MCP facts: {rep_json}"
        );
        let errs = rep_json["errors"].as_array().expect("mcp errors array");
        assert!(
            errs.iter().any(|e| {
                e["code"] == "COLLISION"
                    && e["subcode"] == "BUS_ADDR_COLLISION"
                    && e["target"] == "security.ec_protocol.ap_ec_i2c"
            }),
            "case `{label}` expected targeted BUS_ADDR_COLLISION in MCP: {errs:#?}"
        );
    }

    // Helper closure for single-mutation checks
    let check =
        |label: &str, proto: EcProtocolSpec, expected_code: DiagnosticCode, expected_sub: &str| {
            let ex = SecArchExtras {
                boot_nor_mux: None,
                ec_protocol: Some(proto),
            };
            let (rep, _) = evaluate_security_with_extras(&bundle, Some(&ex), true);
            assert!(
                rep.errors
                    .iter()
                    .any(|d| d.code == expected_code && d.subcode.as_deref() == Some(expected_sub)),
                "case `{label}` expected {expected_code:?}/{expected_sub}, got: {:#?}",
                rep.errors
            );
            assert_eq!(rep.facts.get("ec_protocol_verified"), Some(&json!(false)));
            rep
        };

    // Errata SDA hold 99 ns -> ERRATA_UNMITIGATED citing TI INA232 (U30, 0x4a), NOT STM32U575
    let mut p_hold = sample_valid_ec_protocol();
    p_hold.ec_i2c1_sda_hold_ns = 99;
    let hold_rep = check(
        "sda_hold_99",
        p_hold,
        DiagnosticCode::EvidenceCompleteness,
        "ERRATA_UNMITIGATED",
    );
    let hold_diag = hold_rep
        .errors
        .iter()
        .find(|d| d.subcode.as_deref() == Some("ERRATA_UNMITIGATED"))
        .expect("hold diag");
    assert!(hold_diag.message.contains("INA232"));
    assert!(hold_diag.message.contains("U30"));
    assert!(hold_diag.message.contains("0x4a"));
    assert!(!hold_diag.message.contains("STM32U575"));
    assert!(
        !hold_diag
            .hint
            .as_deref()
            .unwrap_or("")
            .contains("STM32U575")
    );

    // Voltage out of range -> IO_BANK_VOLTAGE_CONFLICT / ErcError
    let mut p_v = sample_valid_ec_protocol();
    p_v.io_voltage_v = 3.3;
    check(
        "voltage_3v3",
        p_v,
        DiagnosticCode::ErcError,
        "IO_BANK_VOLTAGE_CONFLICT",
    );

    // Schema version mismatch, empty bus_id, wrong bus_id, wrong target_addr_7bit=0x39, >0x7F
    let mut p_ver = sample_valid_ec_protocol();
    p_ver.schema_version = String::from("0.2.0");
    check(
        "schema_version",
        p_ver,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    let mut p_empty_bus = sample_valid_ec_protocol();
    p_empty_bus.bus_id = String::new();
    check(
        "empty_bus_id",
        p_empty_bus,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    let mut p_wrong_bus = sample_valid_ec_protocol();
    p_wrong_bus.bus_id = String::from("wrong_i2c_bus");
    check(
        "wrong_bus_id",
        p_wrong_bus,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    let mut p_wrong_addr = sample_valid_ec_protocol();
    p_wrong_addr.target_addr_7bit = String::from("0x39");
    check(
        "wrong_target_addr_0x39",
        p_wrong_addr,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    let mut p_bad_addr = sample_valid_ec_protocol();
    p_bad_addr.target_addr_7bit = String::from("0x80");
    check(
        "invalid_target_addr_0x80",
        p_bad_addr,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    // Empty opcodes & partial (3/8) opcodes
    let mut p_empty = sample_valid_ec_protocol();
    p_empty.opcodes.clear();
    check(
        "empty_opcodes",
        p_empty,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    let mut p_partial = sample_valid_ec_protocol();
    p_partial.opcodes.truncate(3);
    check(
        "partial_3_of_8",
        p_partial,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    // ACK_BOOT_OK with wrong direction ("read") and wrong opcode hex ("0x10")
    let mut p_ack_read = sample_valid_ec_protocol();
    p_ack_read.opcodes[4].direction = String::from("read");
    check(
        "ack_boot_ok_as_read",
        p_ack_read,
        DiagnosticCode::ErcError,
        "KILLSWITCH_BACKPOWER_PATH",
    );

    let mut p_ack_hex = sample_valid_ec_protocol();
    p_ack_hex.opcodes[4].opcode_hex = String::from("0x10");
    check(
        "ack_boot_ok_0x10",
        p_ack_hex,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    // Danger-named opcode in READ direction (DISABLE_SW1 as read) -> MUST fail!
    let mut p_disable_read = sample_valid_ec_protocol();
    p_disable_read
        .opcodes
        .push(mk_opcode("0x09", "DISABLE_SW1", "read"));
    check(
        "disable_sw1_as_read",
        p_disable_read,
        DiagnosticCode::ErcError,
        "KILLSWITCH_BACKPOWER_PATH",
    );

    // Duplicate opcode hex (normalized 0x1 vs 0x01)
    let mut p_duph = sample_valid_ec_protocol();
    p_duph.opcodes.push(mk_opcode("0x1", "EXTRA_READ", "read"));
    check(
        "dup_opcode_hex",
        p_duph,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    // Duplicate name
    let mut p_dupn = sample_valid_ec_protocol();
    p_dupn
        .opcodes
        .push(mk_opcode("0x20", "get_wake_reason", "read"));
    check(
        "dup_opcode_name",
        p_dupn,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    // Invalid opcode hex
    let mut p_badh = sample_valid_ec_protocol();
    p_badh
        .opcodes
        .push(mk_opcode("0x1FF", "BAD_HEX_OP", "read"));
    check(
        "invalid_opcode_hex",
        p_badh,
        DiagnosticCode::Collision,
        "BUS_ADDR_COLLISION",
    );

    // Invalid direction
    let mut p_dir = sample_valid_ec_protocol();
    p_dir.opcodes.push(mk_opcode("0x21", "WEIRD_DIR_OP", "rw"));
    check(
        "invalid_direction",
        p_dir,
        DiagnosticCode::ErcError,
        "KILLSWITCH_BACKPOWER_PATH",
    );

    // actuates_kill_switch
    let mut p_ks = sample_valid_ec_protocol();
    p_ks.opcodes[0].actuates_kill_switch = true;
    check(
        "actuates_kill_switch",
        p_ks,
        DiagnosticCode::ErcError,
        "KILLSWITCH_BACKPOWER_PATH",
    );

    // relaxes_jeita_ovp
    let mut p_jeita = sample_valid_ec_protocol();
    p_jeita.opcodes[1].relaxes_jeita_ovp = true;
    check(
        "relaxes_jeita_ovp",
        p_jeita,
        DiagnosticCode::ErcError,
        "BATT_SAFETY_MISSING",
    );

    // bypasses_rot_verify
    let mut p_rot = sample_valid_ec_protocol();
    p_rot.opcodes[3].bypasses_rot_verify = true;
    check(
        "bypasses_rot_verify",
        p_rot,
        DiagnosticCode::Unconnected,
        "ROT_BOOTCHAIN_BROKEN",
    );

    // mutates_boot_policy
    let mut p_pol = sample_valid_ec_protocol();
    p_pol.opcodes[3].mutates_boot_policy = true;
    check(
        "mutates_boot_policy",
        p_pol,
        DiagnosticCode::Unconnected,
        "ROT_BOOTCHAIN_BROKEN",
    );

    // Disallowed write opcodes
    for bad_write in ["SET_KILL_OVERRIDE", "WRITE_FLASH"] {
        let mut p_w = sample_valid_ec_protocol();
        p_w.opcodes.push(mk_opcode("0x99", bad_write, "write"));
        check(
            bad_write,
            p_w,
            DiagnosticCode::ErcError,
            "KILLSWITCH_BACKPOWER_PATH",
        );
    }

    // Embedded JSON parsing round-trip preserves extras
    let mut embedded = serde_json::to_value(&bundle).expect("bundle value");
    embedded["boot_nor_mux"] = serde_json::to_value(sample_valid_boot_nor_mux()).expect("mux");
    embedded["ec_protocol"] = serde_json::to_value(sample_valid_ec_protocol()).expect("proto");
    let (parsed_bundle, parsed_extras) =
        parse_input_json_with_extras(&serde_json::to_string(&embedded).expect("json"))
            .expect("parse with extras");
    assert_eq!(parsed_bundle.intent.board_id, bundle.intent.board_id);
    assert!(parsed_extras.boot_nor_mux.is_some());
    assert!(parsed_extras.ec_protocol.is_some());
}

#[test]
fn cli_boot_nor_mux_and_ec_protocol_flags_round_trip() {
    let bin = env!("CARGO_BIN_EXE_sec-arch-mcp");
    let dir = examples_dir();
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("clock")
        .as_nanos();
    let tmp_dir = std::env::temp_dir().join(format!("sec-arch-fu026-test-{stamp}"));
    std::fs::create_dir_all(&tmp_dir).expect("mkdir");

    let revb_intent_path = tmp_dir.join("revb-intent.json");
    let mux_path = tmp_dir.join("boot-nor-mux.json");
    let proto_path = tmp_dir.join("ap_ec_i2c_protocol.json");
    std::fs::write(
        &revb_intent_path,
        serde_json::to_string_pretty(&load_revb_fixture_bundle().intent).expect("intent json"),
    )
    .expect("write intent");
    std::fs::write(
        &mux_path,
        serde_json::to_string_pretty(&sample_valid_boot_nor_mux()).expect("mux json"),
    )
    .expect("write mux");
    std::fs::write(
        &proto_path,
        serde_json::to_string_pretty(&sample_valid_ec_protocol()).expect("proto json"),
    )
    .expect("write proto");

    // Exit 0 on valid Rev B intent + extras
    let ok = Command::new(bin)
        .args([
            "eval",
            revb_intent_path.to_str().expect("intent path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
            "--boot-nor-mux",
            mux_path.to_str().expect("mux path"),
            "--ec-protocol",
            proto_path.to_str().expect("proto path"),
        ])
        .output()
        .expect("run ok");
    assert_eq!(
        ok.status.code(),
        Some(0),
        "stdout: {}\nstderr: {}",
        String::from_utf8_lossy(&ok.stdout),
        String::from_utf8_lossy(&ok.stderr)
    );
    let ok_val: Value = serde_json::from_slice(&ok.stdout).expect("ok json");
    assert_eq!(ok_val["facts"]["boot_nor_mux_verified"], true);
    assert_eq!(ok_val["facts"]["ec_protocol_verified"], true);

    // Exit 3 on failing extras
    let mut bad_mux = sample_valid_boot_nor_mux();
    bad_mux.ap_fspi_bus = String::from("ap_spi1");
    let mut bad_proto = sample_valid_ec_protocol();
    bad_proto.ec_i2c1_sda_hold_ns = 99;
    std::fs::write(
        &mux_path,
        serde_json::to_string_pretty(&bad_mux).expect("bad mux json"),
    )
    .expect("write bad mux");
    std::fs::write(
        &proto_path,
        serde_json::to_string_pretty(&bad_proto).expect("bad proto json"),
    )
    .expect("write bad proto");

    let fail = Command::new(bin)
        .args([
            "eval",
            revb_intent_path.to_str().expect("intent path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
            "--boot-nor-mux",
            mux_path.to_str().expect("mux path"),
            "--ec-protocol",
            proto_path.to_str().expect("proto path"),
        ])
        .output()
        .expect("run fail");
    assert_eq!(fail.status.code(), Some(3));
    let fail_val: Value = serde_json::from_slice(&fail.stdout).expect("fail json");
    assert_eq!(fail_val["facts"]["boot_nor_mux_verified"], false);
    assert_eq!(fail_val["facts"]["ec_protocol_verified"], false);

    // B12 CLI negatives: deleted link_ap_ec_i2c and coordinated 0x39 drift
    let mut del_link_intent = load_revb_fixture_bundle().intent;
    del_link_intent
        .bus_links
        .retain(|l| l.link_id != "link_ap_ec_i2c");
    let del_intent_path = tmp_dir.join("revb-no-ap-ec-link.json");
    let ok_proto_path = tmp_dir.join("proto-ok.json");
    std::fs::write(
        &del_intent_path,
        serde_json::to_string_pretty(&del_link_intent).expect("del intent json"),
    )
    .expect("write del intent");
    std::fs::write(
        &ok_proto_path,
        serde_json::to_string_pretty(&sample_valid_ec_protocol()).expect("ok proto json"),
    )
    .expect("write ok proto");
    let del_cli = Command::new(bin)
        .args([
            "eval",
            del_intent_path.to_str().expect("del intent path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
            "--ec-protocol",
            ok_proto_path.to_str().expect("ok proto path"),
        ])
        .output()
        .expect("run del cli");
    assert_eq!(del_cli.status.code(), Some(3));
    let del_cli_val: Value = serde_json::from_slice(&del_cli.stdout).expect("del cli json");
    assert_eq!(del_cli_val["facts"]["ec_protocol_verified"], false);
    assert!(
        del_cli_val["errors"]
            .as_array()
            .expect("errors")
            .iter()
            .any(|e| {
                e["subcode"] == "BUS_ADDR_COLLISION"
                    && e["target"] == "security.ec_protocol.ap_ec_i2c"
            })
    );

    let mut drift_intent = load_revb_fixture_bundle().intent;
    for link in &mut drift_intent.bus_links {
        if link.link_id == "link_ap_ec_i2c" {
            link.shared_bus_address = Some(String::from("0x39"));
        }
    }
    for pmx in &mut drift_intent.pinmux_assignments {
        if pmx.bus_id.as_deref() == Some("ap_ec_i2c") && pmx.i2c_addr_7bit.is_some() {
            pmx.i2c_addr_7bit = Some(String::from("0x39"));
        }
    }
    let mut drift_proto = sample_valid_ec_protocol();
    drift_proto.target_addr_7bit = String::from("0x39");
    let drift_intent_path = tmp_dir.join("revb-drift-0x39.json");
    let drift_proto_path = tmp_dir.join("proto-drift-0x39.json");
    std::fs::write(
        &drift_intent_path,
        serde_json::to_string_pretty(&drift_intent).expect("drift intent json"),
    )
    .expect("write drift intent");
    std::fs::write(
        &drift_proto_path,
        serde_json::to_string_pretty(&drift_proto).expect("drift proto json"),
    )
    .expect("write drift proto");
    let drift_cli = Command::new(bin)
        .args([
            "eval",
            drift_intent_path.to_str().expect("drift intent path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
            "--ec-protocol",
            drift_proto_path.to_str().expect("drift proto path"),
        ])
        .output()
        .expect("run drift cli");
    assert_eq!(drift_cli.status.code(), Some(3));
    let drift_cli_val: Value = serde_json::from_slice(&drift_cli.stdout).expect("drift cli json");
    assert_eq!(drift_cli_val["facts"]["ec_protocol_verified"], false);
    assert!(
        drift_cli_val["errors"]
            .as_array()
            .expect("errors")
            .iter()
            .any(|e| {
                e["subcode"] == "BUS_ADDR_COLLISION"
                    && e["target"] == "security.ec_protocol.ap_ec_i2c"
            })
    );

    // B12 Cycle-3 CLI negatives: bare link_id, renamed other_i2c/link_other_i2c, and U1-only 0x38 target
    for (label, mut_fn, p_override) in [
        (
            "bare_link_ap_ec_i2c",
            (|intent: &mut ElectricalIntent| {
                for l in &mut intent.bus_links {
                    if l.link_id == "link_ap_ec_i2c" {
                        l.link_id = String::from("ap_ec_i2c");
                    }
                }
            }) as fn(&mut ElectricalIntent),
            None,
        ),
        (
            "rename_other_i2c",
            (|intent: &mut ElectricalIntent| {
                for l in &mut intent.bus_links {
                    if l.link_id == "link_ap_ec_i2c" {
                        l.link_id = String::from("link_other_i2c");
                    }
                }
                for p in &mut intent.pinmux_assignments {
                    if p.bus_id.as_deref() == Some("ap_ec_i2c") {
                        p.bus_id = Some(String::from("other_i2c"));
                    }
                }
            }) as fn(&mut ElectricalIntent),
            Some({
                let mut p = sample_valid_ec_protocol();
                p.bus_id = String::from("other_i2c");
                p
            }),
        ),
        (
            "u1_only_0x38",
            (|intent: &mut ElectricalIntent| {
                for p in &mut intent.pinmux_assignments {
                    if p.bus_id.as_deref() == Some("ap_ec_i2c") {
                        if p.peripheral == "ec.ctrl.U3" {
                            p.i2c_addr_7bit = None;
                        } else if p.peripheral == "ap.core.U1" {
                            p.i2c_addr_7bit = Some(String::from("0x38"));
                        }
                    }
                }
            }) as fn(&mut ElectricalIntent),
            None,
        ),
    ] {
        let mut c_intent = load_revb_fixture_bundle().intent;
        mut_fn(&mut c_intent);
        let c_intent_path = tmp_dir.join(format!("revb-{label}.json"));
        let c_proto_path = tmp_dir.join(format!("proto-{label}.json"));
        std::fs::write(
            &c_intent_path,
            serde_json::to_string_pretty(&c_intent).expect("intent json"),
        )
        .expect("write intent");
        std::fs::write(
            &c_proto_path,
            serde_json::to_string_pretty(&p_override.unwrap_or_else(sample_valid_ec_protocol))
                .expect("proto json"),
        )
        .expect("write proto");
        let c_out = Command::new(bin)
            .args([
                "eval",
                c_intent_path.to_str().expect("intent path"),
                "--budget",
                dir.join("phone-v1.budget.json").to_str().expect("path"),
                "--truth",
                dir.join("sample-component-truth.json")
                    .to_str()
                    .expect("path"),
                "--ec-protocol",
                c_proto_path.to_str().expect("proto path"),
            ])
            .output()
            .expect("run b12 cli");
        assert_eq!(c_out.status.code(), Some(3), "case {label}");
        let c_val: Value = serde_json::from_slice(&c_out.stdout).expect("cli json");
        assert_eq!(
            c_val["facts"]["ec_protocol_verified"], false,
            "case {label}"
        );
        assert!(
            c_val["errors"].as_array().expect("errors").iter().any(|e| {
                e["subcode"] == "BUS_ADDR_COLLISION"
                    && e["target"] == "security.ec_protocol.ap_ec_i2c"
            }),
            "case {label}: {c_val}"
        );
    }

    let _ = std::fs::remove_dir_all(&tmp_dir);
}

#[test]
fn f19_export_source_sha256_covers_effective_extras_and_preserves_legacy_no_extras() {
    let bin = env!("CARGO_BIN_EXE_sec-arch-mcp");
    let dir = examples_dir();
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("clock")
        .as_nanos();
    let tmp_dir = std::env::temp_dir().join(format!("sec-arch-f19-test-{stamp}"));
    std::fs::create_dir_all(&tmp_dir).expect("mkdir");

    let revb_intent_path = tmp_dir.join("revb-intent.json");
    let mux_path = tmp_dir.join("boot-nor-mux.json");
    let proto_150_path = tmp_dir.join("proto-150.json");
    let proto_160_path = tmp_dir.join("proto-160.json");
    std::fs::write(
        &revb_intent_path,
        serde_json::to_string_pretty(&load_revb_fixture_bundle().intent).expect("intent json"),
    )
    .expect("write intent");
    std::fs::write(
        &mux_path,
        serde_json::to_string_pretty(&sample_valid_boot_nor_mux()).expect("mux json"),
    )
    .expect("write mux");
    let p150 = sample_valid_ec_protocol();
    let mut p160 = sample_valid_ec_protocol();
    p160.ec_i2c1_sda_hold_ns = 160;
    std::fs::write(
        &proto_150_path,
        serde_json::to_string_pretty(&p150).expect("p150"),
    )
    .expect("write p150");
    std::fs::write(
        &proto_160_path,
        serde_json::to_string_pretty(&p160).expect("p160"),
    )
    .expect("write p160");

    // 1. Exporting with --ec-protocol hold time 150 ns vs 160 ns MUST produce distinct source_sha256
    let out_150 = tmp_dir.join("rep-150.json");
    let out_160 = tmp_dir.join("rep-160.json");
    for (proto_p, out_p) in [(&proto_150_path, &out_150), (&proto_160_path, &out_160)] {
        let res = Command::new(bin)
            .args([
                "export",
                revb_intent_path.to_str().expect("intent"),
                "--boot-nor-mux",
                mux_path.to_str().expect("mux"),
                "--ec-protocol",
                proto_p.to_str().expect("proto"),
                "--out",
                out_p.to_str().expect("out"),
            ])
            .output()
            .expect("export");
        assert_eq!(res.status.code(), Some(0));
    }
    let meta_150: Value = serde_json::from_str(
        &std::fs::read_to_string(format!("{}.sculta-meta.json", out_150.display())).expect("m150"),
    )
    .expect("parse m150");
    let meta_160: Value = serde_json::from_str(
        &std::fs::read_to_string(format!("{}.sculta-meta.json", out_160.display())).expect("m160"),
    )
    .expect("parse m160");
    let sha_150 = meta_150["producer"]["source_sha256"].as_str().expect("sha");
    let sha_160 = meta_160["producer"]["source_sha256"].as_str().expect("sha");
    assert_ne!(
        sha_150, sha_160,
        "source_sha256 must change when --ec-protocol hold time changes"
    );

    // 2. Embedded extras MUST be preserved when merging --budget and --truth flags
    let mut embedded_val =
        serde_json::to_value(&load_revb_fixture_bundle().intent).expect("intent val");
    embedded_val["boot_nor_mux"] = serde_json::to_value(sample_valid_boot_nor_mux()).expect("mux");
    embedded_val["ec_protocol"] = serde_json::to_value(&p150).expect("proto");
    let embedded_path = tmp_dir.join("embedded-revb.json");
    std::fs::write(
        &embedded_path,
        serde_json::to_string_pretty(&embedded_val).expect("embedded json"),
    )
    .expect("write embedded");

    let out_merged_a = tmp_dir.join("rep-merged-a.json");
    let merged_export = Command::new(bin)
        .args([
            "export",
            embedded_path.to_str().expect("embedded"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("budget"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("truth"),
            "--out",
            out_merged_a.to_str().expect("out"),
        ])
        .output()
        .expect("merged export");
    assert_eq!(merged_export.status.code(), Some(0));
    let merged_rep: Value =
        serde_json::from_str(&std::fs::read_to_string(&out_merged_a).expect("read merged"))
            .expect("parse merged");
    assert_eq!(merged_rep["report"]["facts"]["boot_nor_mux_verified"], true);
    assert_eq!(merged_rep["report"]["facts"]["ec_protocol_verified"], true);

    // Same effective bundle + extras supplied via CLI flags MUST produce the EXACT same source_sha256
    let out_merged_b = tmp_dir.join("rep-merged-b.json");
    let cli_export = Command::new(bin)
        .args([
            "export",
            revb_intent_path.to_str().expect("intent"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("budget"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("truth"),
            "--boot-nor-mux",
            mux_path.to_str().expect("mux"),
            "--ec-protocol",
            proto_150_path.to_str().expect("proto"),
            "--out",
            out_merged_b.to_str().expect("out"),
        ])
        .output()
        .expect("cli export");
    assert_eq!(cli_export.status.code(), Some(0));
    let meta_ma: Value = serde_json::from_str(
        &std::fs::read_to_string(format!("{}.sculta-meta.json", out_merged_a.display()))
            .expect("ma"),
    )
    .expect("parse ma");
    let meta_mb: Value = serde_json::from_str(
        &std::fs::read_to_string(format!("{}.sculta-meta.json", out_merged_b.display()))
            .expect("mb"),
    )
    .expect("parse mb");
    assert_eq!(
        meta_ma["producer"]["source_sha256"],
        meta_mb["producer"]["source_sha256"]
    );

    // 3. Legacy no-extras export MUST preserve exact raw-byte source_sha256
    let sample_path = dir.join("sample-electrical-intent.json");
    let sample_raw = std::fs::read_to_string(&sample_path).expect("sample raw");
    let out_legacy = tmp_dir.join("rep-legacy.json");
    let legacy_res = Command::new(bin)
        .args([
            "export",
            sample_path.to_str().expect("sample"),
            "--out",
            out_legacy.to_str().expect("out"),
        ])
        .output()
        .expect("legacy export");
    assert_eq!(legacy_res.status.code(), Some(0));
    let meta_legacy: Value = serde_json::from_str(
        &std::fs::read_to_string(format!("{}.sculta-meta.json", out_legacy.display()))
            .expect("legacy meta"),
    )
    .expect("parse legacy meta");
    assert_eq!(
        meta_legacy["producer"]["source_sha256"].as_str(),
        Some(sha256_hex(sample_raw.as_bytes()).as_str())
    );

    let _ = std::fs::remove_dir_all(&tmp_dir);
}

#[test]
fn gpio_ri_matching_uses_token_boundary_not_substring() {
    let mut bundle = load_baseline_bundle();
    bundle.intent.bus_links.push(BusLink {
        link_id: String::from("link_bb_ec_ri"),
        from_domain: String::from("dom_baseband"),
        to_domain: String::from("dom_ec"),
        bus_type: BusType::Gpio,
        dma_capable: false,
        iommu_gated: false,
        layer_class: Some(LayerClass::Inner),
        shared_bus_address: None,
    });

    // Unrelated signal containing substring "ri" MUST be rejected
    let sw = bundle
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
        .expect("cellular switch");
    sw.isolated_signals = vec![String::from("PRIMARY_CLK"), String::from("SERIAL_DATA")];
    let (bad_rep, _) = evaluate_security(&bundle, true);
    assert!(
        bad_rep.errors.iter().any(|d| {
            d.code == DiagnosticCode::ErcError
                && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
                && d.target.as_deref() == Some("security.bus.link_bb_ec_ri")
        }),
        "expected KILLSWITCH_BACKPOWER_PATH for PRIMARY_CLK/SERIAL_DATA, got: {:#?}",
        bad_rep.errors
    );

    // Explicit RI tokens ("BB_RI_WAKE", "EG25_RI") MUST pass cleanly
    for valid_sig in ["BB_RI_WAKE", "EG25_RI"] {
        let mut ok_bundle = bundle.clone();
        ok_bundle
            .intent
            .kill_switches
            .iter_mut()
            .find(|s| s.domain == KillSwitchDomain::Cellular)
            .expect("cellular switch")
            .isolated_signals = vec![
            String::from("BB_USB_DP"),
            String::from("BB_USB_DM"),
            String::from("BB_UART_TX"),
            String::from("BB_UART_RX"),
            String::from(valid_sig),
        ];
        let (ok_rep, _) = evaluate_security(&ok_bundle, true);
        assert!(
            !ok_rep
                .errors
                .iter()
                .any(|d| d.target.as_deref() == Some("security.bus.link_bb_ec_ri")),
            "expected `{valid_sig}` to satisfy link_bb_ec_ri, got: {:#?}",
            ok_rep.errors
        );
    }
}
