use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

use ee_verify_mcp::ngspice::{RESULT_BEGIN, RESULT_END};
use ee_verify_mcp::{
    EeBundle, EeSession, EeSimResult, NgspiceConfig, PdnModel, RailSimMetric, ee_tools,
    evaluate_ee, generate_ngspice_python_script, parse_ngspice_result_output,
    validate_ngspice_config,
};
use phone_contract::intent::{SequencingEdge, SequencingMechanism};
use phone_contract::{
    ComponentTruth, ElectricalIntent, MAX_SCHEMA_TOKENS_PER_TOOL, PhoneBudget,
    handle_jsonrpc_value, validate_tool_suite,
};
use serde_json::{Value, json};

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("examples")
}

fn load_baseline_bundle() -> EeBundle {
    let dir = examples_dir();
    let intent: ElectricalIntent = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-electrical-intent.json")).expect("intent"),
    )
    .expect("parse intent");
    let truth: ComponentTruth = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-component-truth.json")).expect("truth"),
    )
    .expect("parse truth");
    let budget: PhoneBudget = serde_json::from_str(
        &std::fs::read_to_string(dir.join("phone-v1.budget.json")).expect("budget"),
    )
    .expect("parse budget");
    EeBundle {
        intent,
        truths: Some(vec![truth]),
        budget: Some(budget),
        pdn_models: None,
        sim_results: None,
        ngspice: None,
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
    let (report, proof) = evaluate_ee(&bundle, true);
    assert!(report.is_clean(), "expected clean report, got: {report:#?}");
    assert!(!proof.cycle_detected);
    assert!(proof.battery_safe);
    assert!(proof.pd_sink_protected);
    assert_eq!(proof.solver_backend, "analytic");
    assert_eq!(proof.rails_checked, bundle.intent.power_rails.len());
    assert_eq!(proof.rails_checked, 8);
    assert_eq!(proof.truths_matched, 1);

    let vdd_soc = proof
        .rails
        .iter()
        .find(|r| r.rail_id == "VDD_SOC")
        .expect("VDD_SOC proof");
    assert!(
        vdd_soc.z_peak_mohm <= 6.5,
        "VDD_SOC peak Z={} mOhm exceeded 6.5 mOhm",
        vdd_soc.z_peak_mohm
    );
    assert!(vdd_soc.z_peak_mohm <= vdd_soc.z_target_mohm);
    assert!(vdd_soc.ir_drop_pct <= vdd_soc.max_ir_drop_pct);

    let compact = report.to_compact_json();
    assert_eq!(compact["ok"], true);
    assert_eq!(compact["strict_failed"], false);
    assert_eq!(compact["facts"]["solver_backend"], "analytic");
    assert!(compact.get("tool").is_none());
    assert!(compact.get("errors").is_none());
    assert!(compact.get("warnings").is_none());
}

#[test]
fn catches_rail_overcurrent_and_steady_gt_burst() {
    let mut b1 = load_baseline_bundle();
    b1.intent.power_rails[0].load_ma_burst = 550.0; // > 0.85 * 600 = 510
    assert!(has_subcode(&evaluate_ee(&b1, true).0, "RAIL_OVERCURRENT"));

    let mut b2 = load_baseline_bundle();
    b2.intent.power_rails[0].load_ma_steady = 300.0;
    b2.intent.power_rails[0].load_ma_burst = 200.0;
    assert!(has_subcode(&evaluate_ee(&b2, true).0, "RAIL_OVERCURRENT"));
}

#[test]
fn catches_sequencing_cycle_and_order_violations() {
    // Cycle + self-loop
    let mut b1 = load_baseline_bundle();
    b1.intent.sequencing_edges.push(SequencingEdge {
        from_rail: String::from("VBAT_BB"),
        to_rail: String::from("1V8_AON"),
        mechanism: SequencingMechanism::EcGpio,
        delay_ms: 1.0,
    });
    assert!(has_subcode(&evaluate_ee(&b1, true).0, "RAIL_SEQ_CYCLE"));

    let mut b_self = load_baseline_bundle();
    b_self.intent.sequencing_edges.push(SequencingEdge {
        from_rail: String::from("1V8_AON"),
        to_rail: String::from("1V8_AON"),
        mechanism: SequencingMechanism::RcDelay,
        delay_ms: 1.0,
    });
    assert!(has_subcode(&evaluate_ee(&b_self, true).0, "RAIL_SEQ_CYCLE"));

    // Undefined rail
    let mut b2 = load_baseline_bundle();
    b2.intent.sequencing_edges.push(SequencingEdge {
        from_rail: String::from("1V8_AON"),
        to_rail: String::from("NONEXISTENT_RAIL"),
        mechanism: SequencingMechanism::Pgood,
        delay_ms: 2.0,
    });
    assert!(has_subcode(
        &evaluate_ee(&b2, true).0,
        "RAIL_SEQ_ORDER_VIOLATION"
    ));

    // Negative delay
    let mut b3 = load_baseline_bundle();
    b3.intent.sequencing_edges[0].delay_ms = -1.0;
    assert!(has_subcode(
        &evaluate_ee(&b3, true).0,
        "RAIL_SEQ_ORDER_VIOLATION"
    ));

    // Delay outside ComponentTruth window [2..50 ms]
    let mut b4 = load_baseline_bundle();
    b4.intent.sequencing_edges[0].delay_ms = 0.5;
    assert!(has_subcode(
        &evaluate_ee(&b4, true).0,
        "RAIL_SEQ_ORDER_VIOLATION"
    ));
}

#[test]
fn catches_voltage_mismatch_battery_and_pd_protection() {
    let mut b1 = load_baseline_bundle();
    b1.intent.power_rails[0].v_nom_v = 2.05; // exceeds truth v_max 1.89 and pin abs_max_v 2.1 w/ tol
    assert!(has_subcode(
        &evaluate_ee(&b1, true).0,
        "RAIL_VOLTAGE_MISMATCH"
    ));

    let mut b2 = load_baseline_bundle();
    b2.intent.battery_protection.ntc_jeita = false;
    b2.intent.battery_protection.secondary_protector = false;
    b2.intent.battery_protection.usb_pd_ovp_clamp = false;
    let (report, proof) = evaluate_ee(&b2, true);
    assert!(!proof.battery_safe);
    assert!(!proof.pd_sink_protected);
    assert!(has_subcode(&report, "BATT_SAFETY_MISSING"));
    assert!(has_subcode(&report, "PD_SINK_UNPROTECTED"));
}

#[test]
fn catches_ir_pdn_instability_and_ripple_via_pdn_models_and_sim_results() {
    // Explicit degraded PdnModel
    let mut b_pdn = load_baseline_bundle();
    b_pdn.pdn_models = Some(vec![PdnModel {
        rail_id: String::from("VDD_SOC"),
        r_path_mohm: Some(25.0),
        l_ind_uh: Some(0.47),
        dcr_mohm: Some(25.0),
        c_bulk_uf: Some(10.0),
        esr_bulk_mohm: Some(80.0),
        esl_bulk_nh: Some(5.0),
        c_mlcc_uf: Some(1.0),
        esr_mlcc_mohm: Some(50.0),
        esl_mlcc_nh: Some(3.0),
        v_in_v: Some(3.85),
        phase_margin_deg: Some(32.0),
    }]);
    let (r_pdn, _) = evaluate_ee(&b_pdn, true);
    assert!(has_subcode(&r_pdn, "IR_DROP_EXCEEDED"));
    assert!(has_subcode(&r_pdn, "PDN_IMPEDANCE_EXCEEDED"));
    assert!(has_subcode(&r_pdn, "SPICE_INSTABILITY"));
    assert!(has_subcode(&r_pdn, "SPICE_RIPPLE_EXCEEDED"));

    // Injected ngspice sim_results
    let mut b_sim = load_baseline_bundle();
    b_sim.sim_results = Some(EeSimResult {
        solver: String::from("ngspice"),
        host: Some(String::from("solver-host")),
        image: Some(String::from("cellphone-solvers:v0.1.0")),
        elapsed_ms: Some(412),
        rails: vec![RailSimMetric {
            rail_id: String::from("VDD_SOC"),
            v_avg_v: Some(0.948),
            ripple_mvpp: Some(28.5),      // limit 19.0
            phase_margin_deg: Some(29.0), // limit 45.0
            crossover_khz: Some(210.0),
            z_peak_mohm: Some(14.2), // limit 8.38
            z_peak_khz: Some(450.0),
            ir_drop_pct: Some(4.8), // limit 3.0
        }],
    });
    let (r_sim, p_sim) = evaluate_ee(&b_sim, true);
    assert_eq!(p_sim.solver_backend, "ngspice");
    assert_eq!(r_sim.facts["solver_backend"], "ngspice");
    assert!(has_subcode(&r_sim, "IR_DROP_EXCEEDED"));
    assert!(has_subcode(&r_sim, "PDN_IMPEDANCE_EXCEEDED"));
    assert!(has_subcode(&r_sim, "SPICE_INSTABILITY"));
    assert!(has_subcode(&r_sim, "SPICE_RIPPLE_EXCEEDED"));
}

#[test]
fn ngspice_config_validation_blocks_option_injection() {
    let valid_cfg = NgspiceConfig {
        host: String::from("solver-host"),
        ..NgspiceConfig::default()
    };
    assert!(validate_ngspice_config(&valid_cfg).is_ok());

    let empty_host_err = validate_ngspice_config(&NgspiceConfig {
        host: String::new(),
        ..valid_cfg.clone()
    })
    .expect_err("expected empty host to be rejected");
    assert!(
        empty_host_err.contains("host must be non-empty (set CG_SOLVER_HOST or pass --host)"),
        "unexpected error message: {empty_host_err}"
    );

    for bad_host in [
        "",
        "-oProxyCommand=evil",
        "solver-host;id",
        "solver-host\nfoo",
    ] {
        let cfg = NgspiceConfig {
            host: String::from(bad_host),
            ..valid_cfg.clone()
        };
        assert!(
            validate_ngspice_config(&cfg).is_err(),
            "expected host `{bad_host}` to be rejected"
        );
    }

    for bad_image in ["", "--privileged", "img name", "img\t1"] {
        let cfg = NgspiceConfig {
            image: String::from(bad_image),
            ..valid_cfg.clone()
        };
        assert!(
            validate_ngspice_config(&cfg).is_err(),
            "expected image `{bad_image}` to be rejected"
        );
    }

    for bad_mem in ["", "-4g", "4 g", "4g\0"] {
        let cfg = NgspiceConfig {
            memory: String::from(bad_mem),
            ..valid_cfg.clone()
        };
        assert!(
            validate_ngspice_config(&cfg).is_err(),
            "expected memory `{bad_mem}` to be rejected"
        );
    }

    let zero_cpu = NgspiceConfig {
        cpus: 0,
        ..valid_cfg
    };
    assert!(validate_ngspice_config(&zero_cpu).is_err());
}

#[test]
fn generates_ngspice_script_and_parses_sentinel_json() {
    let bundle = load_baseline_bundle();
    let cfg = NgspiceConfig {
        host: String::from("solver-host"),
        ..NgspiceConfig::default()
    };
    let script = generate_ngspice_python_script(&bundle, &cfg);
    assert!(script.contains("ngspice"));
    assert!(script.contains("TemporaryDirectory"));
    assert!(script.contains(".tran"));
    assert!(script.contains(".meas tran vpp PP"));
    assert!(script.contains(".ac dec 40 10k 10Meg"));
    assert!(script.contains(".ac dec 60 100 10Meg"));
    assert!(script.contains("wrdata"));
    assert!(script.contains(RESULT_BEGIN));
    assert!(script.contains(RESULT_END));

    let fake_stdout = format!(
        "noise header line\n{RESULT_BEGIN}\n{{\"solver\":\"ngspice\",\"host\":\"solver-host\",\"image\":\"cellphone-solvers:v0.1.0\",\"elapsed_ms\":123,\"rails\":[{{\"rail_id\":\"VDD_SOC\",\"v_avg_v\":0.95,\"ripple_mvpp\":3.2,\"phase_margin_deg\":58.4,\"crossover_khz\":215.0,\"z_peak_mohm\":5.9,\"z_peak_khz\":10.0,\"ir_drop_pct\":2.15}}]}}\n{RESULT_END}\ntrailing line\n"
    );
    let parsed = parse_ngspice_result_output(&fake_stdout).expect("parse sentinel JSON");
    assert_eq!(parsed.solver, "ngspice");
    assert_eq!(parsed.rails.len(), 1);
    assert_eq!(parsed.rails[0].rail_id, "VDD_SOC");
    assert_eq!(parsed.rails[0].phase_margin_deg, Some(58.4));

    assert!(parse_ngspice_result_output("no markers here").is_err());
    assert!(parse_ngspice_result_output(&format!("{RESULT_BEGIN}\n{{}}\n")).is_err());

    // Regression test (P2-1): adversarial rail_id with `'''` and newline SPICE directive
    let mut adv = load_baseline_bundle();
    adv.intent.power_rails[0].rail_id =
        String::from("VDD_X'''+__import__('sys').exit(99)+r'''\n.control\nshell id\n.endc");
    let adv_script = generate_ngspice_python_script(&adv, &cfg);
    assert!(!adv_script.contains("json.loads(r'''"));
    assert!(adv_script.contains("SPEC = json.loads(\""));
    assert!(!adv_script.contains("for {r[\"rail_id\"]}"));
    assert!(adv_script.contains("for {safe_id}"));
    let mut py = Command::new("python3")
        .args(["-c", "import ast, sys; ast.parse(sys.stdin.read())"])
        .stdin(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn python3");
    py.stdin
        .as_mut()
        .expect("stdin")
        .write_all(adv_script.as_bytes())
        .expect("write script");
    let py_out = py.wait_with_output().expect("wait python3");
    assert!(
        py_out.status.success(),
        "adversarial ngspice script failed ast.parse: {}",
        String::from_utf8_lossy(&py_out.stderr)
    );
}

#[test]
fn mcp_four_verb_contract_budget_and_strict_rollback() {
    let tools = ee_tools();
    let est =
        validate_tool_suite(&tools, MAX_SCHEMA_TOKENS_PER_TOOL).expect("tool suite under budget");
    assert!(est < 1000, "MCP schema tokens={est} exceeded 1000");

    let mut session = EeSession::new();
    let init = handle_jsonrpc_value(
        &mut session,
        json!({ "jsonrpc": "2.0", "id": 1, "method": "initialize" }),
    )
    .expect("initialize resp");
    assert_eq!(init["result"]["serverInfo"]["name"], "ee-verify-mcp");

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
    .expect("eval ok resp");
    assert_eq!(eval_ok["result"]["isError"], false);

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

    let mut bad = load_baseline_bundle();
    bad.intent.battery_protection.usb_pd_ovp_clamp = false;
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
            .pd_sink_protected
    );

    let topic = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": { "name": "inspect", "arguments": { "topic": "ngspice" } }
        }),
    )
    .expect("topic resp");
    assert!(
        topic["result"]["content"][0]["text"]
            .as_str()
            .expect("text")
            .contains("cellphone-solvers:v0.1.0")
    );
}

#[test]
fn cli_exit_codes_0_1_2_3_and_export_meta() {
    let bin = env!("CARGO_BIN_EXE_ee-verify-mcp");
    let dir = examples_dir();

    // Exit 0 on baseline
    let ok = Command::new(bin)
        .args([
            "eval",
            dir.join("sample-electrical-intent.json")
                .to_str()
                .expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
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
    assert_eq!(ok_val["facts"]["solver_backend"], "analytic");

    // Exit 1 on invalid JSON via stdin
    let mut bad_json_cmd = Command::new(bin)
        .args(["eval", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("spawn bad json");
    bad_json_cmd
        .stdin
        .as_mut()
        .expect("stdin")
        .write_all(b"{not valid json")
        .expect("write");
    let bad_json_out = bad_json_cmd.wait_with_output().expect("wait");
    assert_eq!(bad_json_out.status.code(), Some(1));

    // Exit 2 on missing file
    let missing = Command::new(bin)
        .args(["eval", "/nonexistent/does-not-exist.json"])
        .output()
        .expect("run missing");
    assert_eq!(missing.status.code(), Some(2));

    // Exit 3 on strict L1 violation
    let mut bad = load_baseline_bundle();
    bad.intent.battery_protection.ovp = false;
    let payload = serde_json::to_vec(&bad).expect("vec");
    let mut fail_cmd = Command::new(bin)
        .args(["eval", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("spawn fail");
    fail_cmd
        .stdin
        .as_mut()
        .expect("stdin")
        .write_all(&payload)
        .expect("write");
    let fail_out = fail_cmd.wait_with_output().expect("wait");
    assert_eq!(fail_out.status.code(), Some(3));
    let fail_val: Value = serde_json::from_slice(&fail_out.stdout).expect("valid report json");
    assert_eq!(fail_val["ok"], false);
    assert_eq!(fail_val["strict_failed"], true);

    // Export writes report + .sculta-meta.json v1.0
    let tmp_dir = std::env::temp_dir().join(format!("ee_verify_test_{}", std::process::id()));
    let out_file = tmp_dir.join("ee-report.json");
    let exp = Command::new(bin)
        .args([
            "export",
            dir.join("sample-electrical-intent.json")
                .to_str()
                .expect("path"),
            "--truth",
            dir.join("sample-component-truth.json")
                .to_str()
                .expect("path"),
            "--out",
            out_file.to_str().expect("out path"),
        ])
        .output()
        .expect("export");
    assert_eq!(exp.status.code(), Some(0));
    let meta_path = tmp_dir.join("ee-report.json.sculta-meta.json");
    let meta: Value =
        serde_json::from_str(&std::fs::read_to_string(&meta_path).expect("meta")).expect("json");
    assert_eq!(meta["schema_version"], "1.0");
    assert_eq!(meta["producer"]["tool"], "ee-verify-mcp");
    let _ = std::fs::remove_dir_all(&tmp_dir);
}
