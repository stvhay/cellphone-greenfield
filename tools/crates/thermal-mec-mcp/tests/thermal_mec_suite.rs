use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

use phone_contract::mech::{AssemblyStep, AxisDir, DatumKind};
use phone_contract::{
    ComponentTruth, ElectricalIntent, MAX_SCHEMA_TOKENS_PER_TOOL, MechanicalContract, PhoneBudget,
    handle_jsonrpc_value, validate_tool_suite,
};
use serde_json::{Value, json};
use thermal_mec_mcp::{
    AcousticSeal, ElmerConfig, ThermalMecBundle, ThermalMecSession, ThermalSimResult,
    evaluate_thermal_mec, generate_elmer_python_script, parse_elmer_stdout, parse_input_json,
    thermal_mec_tools, validate_elmer_config,
};

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("examples")
}

fn load_baseline_bundle() -> ThermalMecBundle {
    let dir = examples_dir();
    let mechanical: MechanicalContract = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-mechanical-contract.json")).expect("mech"),
    )
    .expect("parse mech");
    let budget: PhoneBudget = serde_json::from_str(
        &std::fs::read_to_string(dir.join("phone-v1.budget.json")).expect("budget"),
    )
    .expect("parse budget");
    let intent: ElectricalIntent = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-electrical-intent.json")).expect("intent"),
    )
    .expect("parse intent");
    ThermalMecBundle {
        mechanical: Some(mechanical),
        budget: Some(budget),
        intent: Some(intent),
        truths: None,
        sim_results: None,
        elmer: None,
        acoustic_seal: None,
    }
}

fn has_error_subcode(report: &phone_contract::VerifierReport, subcode: &str) -> bool {
    report
        .errors
        .iter()
        .any(|d| d.subcode.as_deref() == Some(subcode))
}

fn has_warning_subcode(report: &phone_contract::VerifierReport, subcode: &str) -> bool {
    report
        .warnings
        .iter()
        .any(|d| d.subcode.as_deref() == Some(subcode))
}

#[test]
fn positive_baseline_passes_clean_and_silent() {
    let bundle = load_baseline_bundle();
    let (report, proof) = evaluate_thermal_mec(&bundle, true);
    assert!(report.is_clean(), "expected clean report, got: {report:#?}");

    let stack = proof.stackup.as_ref().expect("stackup");
    assert!(stack.clean);
    assert!((stack.nominal_sum_mm - 9.05).abs() < 1e-3);
    assert!((stack.worst_case_max_mm - 9.70).abs() < 1e-3);
    assert!((stack.rss_max_mm - 9.312).abs() < 2e-3);

    assert!(proof.fpc.clean);
    assert_eq!(proof.fpc.routes_checked, 3);
    assert!(proof.assembly.clean);
    assert_eq!(proof.assembly.steps_checked, 5);
    assert!(proof.acoustic_clean);
    let thermal = proof.thermal.as_ref().expect("thermal");
    assert!(thermal.clean);
    assert_eq!(thermal.solver_backend, "analytic");

    let compact = report.to_compact_json();
    assert_eq!(compact["ok"], true);
    assert_eq!(compact["strict_failed"], false);
    assert_eq!(compact["facts"]["solver_backend"], "analytic");
    assert!(compact.get("tool").is_none());
    assert!(compact.get("errors").is_none());
    assert!(compact.get("warnings").is_none());
}

#[test]
fn accepts_bare_mechanical_contract_and_bare_phone_budget() {
    let dir = examples_dir();
    let mech_raw =
        std::fs::read_to_string(dir.join("sample-mechanical-contract.json")).expect("mech");
    let mech_bundle = parse_input_json(&mech_raw).expect("parse bare mech");
    assert!(mech_bundle.mechanical.is_some());
    assert!(mech_bundle.budget.is_none());

    let budget_raw = std::fs::read_to_string(dir.join("phone-v1.budget.json")).expect("budget");
    let budget_bundle = parse_input_json(&budget_raw).expect("parse bare budget");
    assert!(budget_bundle.budget.is_some());
    assert!(budget_bundle.mechanical.is_none());
    let (report, _) = evaluate_thermal_mec(&budget_bundle, true);
    assert!(report.is_clean(), "expected clean budget: {report:#?}");

    assert!(parse_input_json(r#"{"unknown": 123}"#).is_err());
}

#[test]
fn catches_z_stackup_overflow_and_invalid_layers() {
    let mut b1 = load_baseline_bundle();
    b1.budget.as_mut().expect("budget").envelope.z_max_mm = 9.5;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b1, true).0,
        "Z_STACKUP_OVERFLOW"
    ));

    let mut b2 = load_baseline_bundle();
    b2.budget.as_mut().expect("budget").z_stackup[0].nominal_mm = 0.0;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b2, true).0,
        "Z_STACKUP_OVERFLOW"
    ));

    let mut b3 = load_baseline_bundle();
    b3.budget.as_mut().expect("budget").z_stackup[0].tol_plus_mm = -0.05;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b3, true).0,
        "Z_STACKUP_OVERFLOW"
    ));
}

#[test]
fn catches_fpc_bend_radius_violations() {
    let mut b1 = load_baseline_bundle();
    b1.mechanical
        .as_mut()
        .expect("mech")
        .fpc_routes
        .as_mut()
        .expect("fpc")[0]
        .actual_min_radius_mm = 0.4;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b1, true).0,
        "FPC_BEND_RADIUS_VIOLATION"
    ));

    let mut b2 = load_baseline_bundle();
    b2.mechanical
        .as_mut()
        .expect("mech")
        .fpc_routes
        .as_mut()
        .expect("fpc")[1]
        .actual_min_radius_mm = 0.0;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b2, true).0,
        "FPC_BEND_RADIUS_VIOLATION"
    ));
}

#[test]
fn catches_assembly_unreachable_and_allows_pull_tab_no_glue() {
    // Baseline uses tool = "pull_tab_no_glue" and must pass.
    let base = load_baseline_bundle();
    assert!(evaluate_thermal_mec(&base, true).0.is_clean());

    // Duplicate/non-increasing step
    let mut b1 = load_baseline_bundle();
    b1.mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence
        .as_mut()
        .expect("seq")[2]
        .step = 2;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b1, true).0,
        "ASSEMBLY_UNREACHABLE"
    ));

    // Negated tool names like `no_weld` must not false-positive
    let mut b_no_weld = load_baseline_bundle();
    b_no_weld
        .mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence
        .as_mut()
        .expect("seq")[3]
        .tool = Some(String::from("no_weld"));
    assert!(evaluate_thermal_mec(&b_no_weld, true).0.is_clean());

    // Permanent adhesive / epoxy / weld tool (including inflections)
    for bad_tool in [
        "permanent_adhesive",
        "two_part_epoxy",
        "laser_weld",
        "ultrasonic_welding",
        "welded_bracket",
        "spotweld",
    ] {
        let mut bt = load_baseline_bundle();
        bt.mechanical
            .as_mut()
            .expect("mech")
            .assembly_sequence
            .as_mut()
            .expect("seq")[3]
            .tool = Some(String::from(bad_tool));
        assert!(
            has_error_subcode(&evaluate_thermal_mec(&bt, true).0, "ASSEMBLY_UNREACHABLE"),
            "expected failure for tool `{bad_tool}`"
        );
    }

    // Non-serviceable cover after battery
    let mut b2 = load_baseline_bundle();
    b2.mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence
        .as_mut()
        .expect("seq")[4]
        .serviceable = false;
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b2, true).0,
        "ASSEMBLY_UNREACHABLE"
    ));

    // Verifier P2-2 repro: non-serviceable midframe installed after +z display_module does NOT
    // block later -z serviceable parts or the earlier +z display along a different axis.
    let mut b3_valid = load_baseline_bundle();
    b3_valid
        .mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence = Some(vec![
        AssemblyStep {
            step: 1,
            part_id: String::from("display_module"),
            insertion_axis: AxisDir::PosZ,
            serviceable: true,
            tool: Some(String::from("T4_torx")),
        },
        AssemblyStep {
            step: 2,
            part_id: String::from("midframe"),
            insertion_axis: AxisDir::NegZ,
            serviceable: false,
            tool: None,
        },
        AssemblyStep {
            step: 3,
            part_id: String::from("mainboard_pcb"),
            insertion_axis: AxisDir::NegZ,
            serviceable: true,
            tool: Some(String::from("T4_torx")),
        },
        AssemblyStep {
            step: 4,
            part_id: String::from("battery_pack"),
            insertion_axis: AxisDir::NegZ,
            serviceable: true,
            tool: Some(String::from("pull_tab_no_glue")),
        },
        AssemblyStep {
            step: 5,
            part_id: String::from("rear_cover"),
            insertion_axis: AxisDir::NegZ,
            serviceable: true,
            tool: Some(String::from("T4_torx")),
        },
    ]);
    assert!(evaluate_thermal_mec(&b3_valid, true).0.is_clean());

    // Non-serviceable cover installed AFTER an earlier serviceable part on the SAME axis blocks it.
    let mut b3_blocked = load_baseline_bundle();
    b3_blocked
        .budget
        .as_mut()
        .expect("budget")
        .battery
        .replaceable = false;
    b3_blocked
        .mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence = Some(vec![
        AssemblyStep {
            step: 1,
            part_id: String::from("midframe"),
            insertion_axis: AxisDir::NegZ,
            serviceable: false,
            tool: None,
        },
        AssemblyStep {
            step: 2,
            part_id: String::from("mainboard_pcb"),
            insertion_axis: AxisDir::NegZ,
            serviceable: true,
            tool: Some(String::from("T4_torx")),
        },
        AssemblyStep {
            step: 3,
            part_id: String::from("sealed_rear_cover"),
            insertion_axis: AxisDir::NegZ,
            serviceable: false,
            tool: None,
        },
    ]);
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b3_blocked, true).0,
        "ASSEMBLY_UNREACHABLE"
    ));

    // Missing battery step when replaceable=true
    let mut b4 = load_baseline_bundle();
    b4.mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence
        .as_mut()
        .expect("seq")
        .retain(|s| !s.part_id.contains("battery"));
    b4.mechanical
        .as_mut()
        .expect("mech")
        .assembly_sequence
        .as_mut()
        .expect("seq")
        .push(AssemblyStep {
            step: 6,
            part_id: String::from("antenna_cap"),
            insertion_axis: AxisDir::NegZ,
            serviceable: true,
            tool: None,
        });
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&b4, true).0,
        "ASSEMBLY_UNREACHABLE"
    ));
}

#[test]
fn acoustic_feedback_leak_is_warning_only_exit_0() {
    let mut b1 = load_baseline_bundle();
    if let Some(mic) = b1
        .mechanical
        .as_mut()
        .expect("mech")
        .external_datums
        .iter_mut()
        .find(|d| d.id == "mic_primary")
    {
        mic.center_mm = [5.0, -76.0, -1.6]; // 12 mm same-axis from spk_main [17, -76, -1.6]
    }
    let (r1, p1) = evaluate_thermal_mec(&b1, true);
    assert!(r1.ok, "warning must not fail ok");
    assert!(!r1.has_errors());
    assert!(has_warning_subcode(&r1, "ACOUSTIC_FEEDBACK_LEAK"));
    assert!(!p1.acoustic_clean);

    // 3D Euclidean < 12 mm on different axis
    let mut b2 = load_baseline_bundle();
    if let Some(mic) = b2
        .mechanical
        .as_mut()
        .expect("mech")
        .external_datums
        .iter_mut()
        .find(|d| d.kind == DatumKind::Microphone && d.id == "mic_primary")
    {
        mic.axis = AxisDir::PosX;
        mic.center_mm = [12.0, -76.0, -1.6]; // 5 mm Euclidean
    }
    assert!(has_warning_subcode(
        &evaluate_thermal_mec(&b2, true).0,
        "ACOUSTIC_FEEDBACK_LEAK"
    ));

    // Gasket compression outside [20, 40]
    let mut b3 = load_baseline_bundle();
    b3.acoustic_seal = Some(AcousticSeal {
        gasket_compression_pct: Some(15.0),
        notes: Some(String::from("under-compressed")),
    });
    assert!(has_warning_subcode(
        &evaluate_thermal_mec(&b3, true).0,
        "ACOUSTIC_FEEDBACK_LEAK"
    ));

    let mut b4 = load_baseline_bundle();
    b4.acoustic_seal = Some(AcousticSeal {
        gasket_compression_pct: Some(30.0),
        notes: None,
    });
    assert!(evaluate_thermal_mec(&b4, true).0.is_clean());
}

#[test]
fn catches_thermal_limits_via_injected_sim_and_component_truth() {
    let mut bundle = load_baseline_bundle();
    bundle.sim_results = Some(ThermalSimResult {
        solver: String::from("ElmerSolver"),
        host: Some(String::from("solver-host")),
        image: Some(String::from("cellphone-solvers:v0.1.0")),
        elapsed_ms: Some(420),
        mesh_nodes: Some(1250),
        skin_avg_degc: Some(40.0),
        skin_max_degc: 47.5,
        junction_sustained_degc: 94.0,
        junction_burst_degc: 112.0,
        batt_charge_degc: 48.2,
        ccx_max_deflection_mm: Some(0.041),
        notes: None,
    });
    let (report, proof) = evaluate_thermal_mec(&bundle, true);
    assert!(has_error_subcode(&report, "THERMAL_SKIN_LIMIT"));
    assert!(has_error_subcode(&report, "THERMAL_JUNCTION_LIMIT"));
    assert!(has_error_subcode(&report, "THERMAL_BATT_CHARGE_LIMIT"));
    assert_eq!(
        proof.thermal.as_ref().expect("th").solver_backend,
        "ElmerSolver"
    );
    assert_eq!(report.facts["solver_backend"], "ElmerSolver");

    // ComponentTruth.body_bounds_mm.tj_max_degc check
    let mut bt = load_baseline_bundle();
    let truth_raw =
        std::fs::read_to_string(examples_dir().join("sample-component-truth.json")).expect("truth");
    let mut truth: ComponentTruth = serde_json::from_str(&truth_raw).expect("parse truth");
    truth.mpn = String::from("SOC-MAINLINE-REF");
    truth.body_bounds_mm.tj_max_degc = Some(50.0); // baseline sustained Tj is ~54.8 C
    bt.truths = Some(vec![truth]);
    assert!(has_error_subcode(
        &evaluate_thermal_mec(&bt, true).0,
        "THERMAL_JUNCTION_LIMIT"
    ));
}

#[test]
fn elmer_config_validation_script_and_sentinel_parsing() {
    let valid_cfg = ElmerConfig {
        host: String::from("solver-host"),
        ..ElmerConfig::default()
    };
    assert!(validate_elmer_config(&valid_cfg).is_ok());

    let empty_host_err = validate_elmer_config(&ElmerConfig {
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
        "-oProxyCommand=id",
        "solver-host bad",
        "solver-host\nfoo",
        "solver-host;id",
        "solver-host|sh",
        "solver-host$(id)",
        "solver-host`id`",
    ] {
        let cfg = ElmerConfig {
            host: String::from(bad_host),
            ..valid_cfg.clone()
        };
        assert!(
            validate_elmer_config(&cfg).is_err(),
            "expected rejection for host `{bad_host}`"
        );
    }
    for bad_image in [
        "",
        "--privileged",
        "img name",
        "img:v1;touch/tmp/x;#",
        "img|sh",
        "img$(id)",
        "img`id`",
    ] {
        let cfg = ElmerConfig {
            image: String::from(bad_image),
            ..valid_cfg.clone()
        };
        assert!(validate_elmer_config(&cfg).is_err());
    }
    for bad_mem in ["", "-1g", "16 g", "16g\t", "16g$(id)", "16g;id", "16g|sh"] {
        let cfg = ElmerConfig {
            memory: String::from(bad_mem),
            ..valid_cfg.clone()
        };
        assert!(validate_elmer_config(&cfg).is_err());
    }
    for bad_r in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        assert!(
            validate_elmer_config(&ElmerConfig {
                r_jc_cs_sust_k_w: bad_r,
                ..valid_cfg.clone()
            })
            .is_err()
        );
        assert!(
            validate_elmer_config(&ElmerConfig {
                r_jc_cs_burst_k_w: bad_r,
                ..valid_cfg.clone()
            })
            .is_err()
        );
    }

    let bundle = load_baseline_bundle();
    let cfg = ElmerConfig {
        run_ccx: true,
        ..valid_cfg
    };
    let script = generate_elmer_python_script(&bundle, &cfg);
    assert!(script.contains("gmsh"));
    assert!(script.contains("ElmerGrid"));
    assert!(script.contains("ElmerSolver"));
    assert!(script.contains("SaveScalars"));
    assert!(script.contains("Density = Real 1.0"));
    assert!(script.contains("Heat Conductivity = Real {k_eff:.6f}"));
    assert!(!script.contains("json.loads(r'''"));
    assert!(script.contains("\\\"k_eff_w_mk\\\": 15.0"));
    assert!(script.contains("ccx"));
    assert!(script.contains("THERMAL_SIM_RESULT_JSON_BEGIN"));
    assert!(script.contains("THERMAL_SIM_RESULT_JSON_END"));
    assert!(script.contains("shutil.rmtree"));

    // Verify generated Python script parses cleanly with python3 ast.parse.
    let mut py = Command::new("python3")
        .args(["-c", "import ast, sys; ast.parse(sys.stdin.read())"])
        .stdin(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn python3");
    py.stdin
        .as_mut()
        .expect("stdin")
        .write_all(script.as_bytes())
        .expect("write script");
    let py_out = py.wait_with_output().expect("wait python3");
    assert!(
        py_out.status.success(),
        "generated python script failed ast.parse: {}",
        String::from_utf8_lossy(&py_out.stderr)
    );

    let fake_stdout = "\
ElmerSolver noise line
THERMAL_SIM_RESULT_JSON_BEGIN
{\"solver\":\"ElmerSolver\",\"host\":\"solver-host\",\"image\":\"cellphone-solvers:v0.1.0\",\"elapsed_ms\":512,\"mesh_nodes\":980,\"skin_avg_degc\":33.0,\"skin_max_degc\":37.0,\"junction_sustained_degc\":55.0,\"junction_burst_degc\":87.4,\"batt_charge_degc\":34.5,\"ccx_max_deflection_mm\":0.012}
THERMAL_SIM_RESULT_JSON_END
trailing line
";
    let parsed = parse_elmer_stdout(fake_stdout).expect("parse sentinel");
    assert_eq!(parsed.solver, "ElmerSolver");
    assert_eq!(parsed.mesh_nodes, Some(980));
    assert!((parsed.skin_max_degc - 37.0).abs() < 1e-6);
    assert!(parse_elmer_stdout("no markers here").is_err());
}

#[test]
fn mcp_four_verb_contract_budget_and_strict_rollback() {
    let tools = thermal_mec_tools();
    let est =
        validate_tool_suite(&tools, MAX_SCHEMA_TOKENS_PER_TOOL).expect("tool suite under budget");
    assert!(
        est < MAX_SCHEMA_TOKENS_PER_TOOL,
        "MCP schema tokens={est} exceeded {MAX_SCHEMA_TOKENS_PER_TOOL}"
    );

    let mut session = ThermalMecSession::new();
    let init = handle_jsonrpc_value(
        &mut session,
        json!({ "jsonrpc": "2.0", "id": 1, "method": "initialize" }),
    )
    .expect("initialize resp");
    assert_eq!(init["result"]["serverInfo"]["name"], "thermal-mec-mcp");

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
    bad.budget.as_mut().expect("budget").envelope.z_max_mm = 8.0;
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
            .stackup
            .as_ref()
            .expect("stackup")
            .clean
    );

    let topic = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": { "name": "inspect", "arguments": { "topic": "elmer" } }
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
    let bin = env!("CARGO_BIN_EXE_thermal-mec-mcp");
    let dir = examples_dir();

    // Exit 0 on baseline
    let ok = Command::new(bin)
        .args([
            "eval",
            dir.join("sample-mechanical-contract.json")
                .to_str()
                .expect("path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--intent",
            dir.join("sample-electrical-intent.json")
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
    bad.budget.as_mut().expect("budget").envelope.z_max_mm = 9.0;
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

    // Export writes report + .sculta-meta.json v1.0 with exact 3-field Keepout3D
    let tmp_dir = std::env::temp_dir().join(format!("thermal_mec_test_{}", std::process::id()));
    let out_file = tmp_dir.join("report.json");
    let exp = Command::new(bin)
        .args([
            "export",
            dir.join("sample-mechanical-contract.json")
                .to_str()
                .expect("path"),
            "--budget",
            dir.join("phone-v1.budget.json").to_str().expect("path"),
            "--intent",
            dir.join("sample-electrical-intent.json")
                .to_str()
                .expect("path"),
            "--out",
            out_file.to_str().expect("out"),
        ])
        .output()
        .expect("run export");
    assert_eq!(exp.status.code(), Some(0));
    let meta_path = format!("{}.sculta-meta.json", out_file.display());
    let meta: Value =
        serde_json::from_str(&std::fs::read_to_string(&meta_path).expect("read meta"))
            .expect("parse meta");
    assert_eq!(meta["schema_version"], "1.0");
    let k0 = meta["keepouts_3d"][0].as_object().expect("keepout obj");
    assert_eq!(k0.len(), 3);
    assert!(k0.contains_key("refdes") && k0.contains_key("bbox_mm") && k0.contains_key("layer"));
    let _ = std::fs::remove_dir_all(&tmp_dir);
}
