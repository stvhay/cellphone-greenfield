use std::path::PathBuf;
use std::process::Command;

use phone_contract::{
    BlobEntry, BlobExecutionStage, BlobSeverity, BusLink, BusType, ComponentRole, ComponentTruth,
    DiagnosticCode, ElectricalIntent, KillSwitchDomain, LayerClass, OpennessTier, PhoneBudget,
    TrustDomain, TrustDomainClass, handle_jsonrpc_value, validate_tool_suite,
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

fn sample_valid_ec_protocol() -> EcProtocolSpec {
    EcProtocolSpec {
        schema_version: String::from("0.1.0"),
        bus_id: String::from("ap_ec_i2c"),
        target_addr_7bit: String::from("0x38"),
        io_voltage_v: 1.8,
        ec_i2c1_sda_hold_ns: 150,
        opcodes: vec![
            mk_opcode("0x01", "GET_SWITCH_STATE", "read"),
            mk_opcode("0x02", "GET_BATTERY_TELEMETRY", "read"),
            mk_opcode("0x03", "GET_THERMAL_ZONES", "read"),
            mk_opcode("0x04", "GET_BOOT_MEASUREMENT", "read"),
            mk_opcode("0x05", "GET_FW_VERSION", "read"),
            mk_opcode("0x10", "ACK_BOOT_OK", "write"),
            mk_opcode("0x11", "SET_RTC_ALARM", "write"),
            mk_opcode("0x12", "SET_CHARGE_LIMIT_CONSERVATIVE", "write"),
        ],
    }
}

#[test]
fn bus_link_isolation_audits_i2s_gpio_uart_sdio_usb_links() {
    // Unisolated I2S (PCM) and GPIO (RI) between baseband and SensorsAv/AP MUST fail.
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

    // Adding SW1-isolated PCM and RI signals clears those findings.
    let cell_sw = uniso
        .intent
        .kill_switches
        .iter_mut()
        .find(|s| s.domain == KillSwitchDomain::Cellular)
        .expect("cell sw");
    cell_sw.isolated_signals.push(String::from("BB_PCM_CLK"));
    cell_sw.isolated_signals.push(String::from("BB_RI_N"));
    let (r_ok, p_ok) = evaluate_security(&uniso, true);
    assert!(r_ok.is_clean(), "unexpected diagnostics: {r_ok:#?}");
    assert!(
        p_ok.kill_switch_audit
            .iter()
            .find(|a| a.switch_id == "kill_sw_cell")
            .expect("cell audit")
            .clean
    );

    // Also test unisolated UART, SDIO, USB2, USB3 links crossing killed <-> non-killed domains.
    for (link_id, from_dom, bus_type, iso_sig) in [
        ("gnss_av_uart", "dom_gnss", BusType::Uart, "GNSS_UART_TX"),
        ("wifi_ap_sdio", "dom_wifi", BusType::Sdio, "WIFI_SDIO_CLK"),
        ("bb_rot_usb2", "dom_baseband", BusType::Usb2, "BB_USB_DP"),
        ("bb_ap_usb3", "dom_baseband", BusType::Usb3, "BB_USB3_TX_P"),
    ] {
        let mut b = load_baseline_bundle();
        // Clear matching signals on the affected domain switch to trigger failure.
        if let Some(sw) = b.intent.kill_switches.iter_mut().find(|s| {
            matches!(
                (from_dom, s.domain),
                ("dom_gnss", KillSwitchDomain::Gnss)
                    | ("dom_wifi", KillSwitchDomain::WifiBt)
                    | ("dom_baseband", KillSwitchDomain::Cellular)
            )
        }) {
            sw.isolated_signals.clear();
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
            "expected KILLSWITCH_BACKPOWER_PATH for {link_id}"
        );
        // Restoring matching signal clears this link's error.
        if let Some(sw) = b.intent.kill_switches.iter_mut().find(|s| {
            matches!(
                (from_dom, s.domain),
                ("dom_gnss", KillSwitchDomain::Gnss)
                    | ("dom_wifi", KillSwitchDomain::WifiBt)
                    | ("dom_baseband", KillSwitchDomain::Cellular)
            )
        }) {
            sw.isolated_signals.push(String::from(iso_sig));
        }
        let (rep2, _) = evaluate_security(&b, true);
        assert!(
            !rep2
                .errors
                .iter()
                .any(|d| d.target.as_deref() == Some(&format!("security.bus.{link_id}"))),
            "unexpected false positive for isolated {link_id}: {rep2:#?}"
        );
    }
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

    // Shared rail across two kill switches
    let mut shared = load_baseline_bundle();
    shared.intent.kill_switches[1]
        .cut_rails
        .push(String::from("VBAT_BB"));
    let (r_shared, _) = evaluate_security(&shared, true);
    assert!(r_shared.errors.iter().any(|d| {
        d.code == DiagnosticCode::ErcError
            && d.subcode.as_deref() == Some("KILLSWITCH_BACKPOWER_PATH")
            && d.message.contains("multiple kill switches")
    }));

    // Core rails forbidden in cut_rails[] (case-insensitive)
    for core_rail in [
        "1V8_AON",
        "VSYS_NVDC",
        "VDD_LOGIC_0V75",
        "VDD_CPU_BIG_0V85",
        "vdd_cpu_lit_0v8",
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
}

#[test]
fn zero_false_positives_on_sample_and_phase4a_intents() {
    let root = repo_root();
    let paths = [
        root.join("examples/sample-electrical-intent.json"),
        root.join("designs/phase4a-carrier/electrical-intent.json"),
        root.join("designs/phase4a-carrier/rev-a-release/electrical-intent.json"),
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
    let bundle = load_baseline_bundle();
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

    // Out-of-range voltage & non-FSPI bus
    let mut bad_v = sample_valid_boot_nor_mux();
    bad_v.io_voltage_v = 3.3;
    let mut bad_bus = sample_valid_boot_nor_mux();
    bad_bus.ap_fspi_bus = String::from("ap_spi1");
    let mut bad_nan = sample_valid_boot_nor_mux();
    bad_nan.io_voltage_v = f64::NAN;

    for (label, mux) in [
        ("voltage_3v3", bad_v),
        ("non_fspi_bus", bad_bus),
        ("voltage_nan", bad_nan),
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
            "expected ROT_BOOTCHAIN_BROKEN for {label}"
        );
        assert!(!proof.rot_chain_complete);
        assert_eq!(rep.facts.get("boot_nor_mux_verified"), Some(&json!(false)));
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
    let bundle = load_baseline_bundle();
    let valid_extras = SecArchExtras {
        boot_nor_mux: None,
        ec_protocol: Some(sample_valid_ec_protocol()),
    };
    let (ok_rep, _) = evaluate_security_with_extras(&bundle, Some(&valid_extras), true);
    assert!(ok_rep.is_clean(), "unexpected errors: {ok_rep:#?}");
    assert_eq!(ok_rep.facts.get("ec_protocol_verified"), Some(&json!(true)));
    assert!(ok_rep.facts.get("boot_nor_mux_verified").is_none());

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
        };

    // Errata SDA hold < 100 ns -> ERRATA_UNMITIGATED / EvidenceCompleteness
    let mut p_hold = sample_valid_ec_protocol();
    p_hold.ec_i2c1_sda_hold_ns = 99;
    check(
        "sda_hold_99",
        p_hold,
        DiagnosticCode::EvidenceCompleteness,
        "ERRATA_UNMITIGATED",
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
        .push(mk_opcode("0x20", "get_fw_version", "read"));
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

    let mux_path = tmp_dir.join("boot-nor-mux.json");
    let proto_path = tmp_dir.join("ap_ec_i2c_protocol.json");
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

    // Exit 0 on valid extras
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
            dir.join("sample-electrical-intent.json")
                .to_str()
                .expect("path"),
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
