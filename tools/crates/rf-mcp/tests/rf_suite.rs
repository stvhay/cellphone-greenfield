use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

use phone_contract::intent::ClockHarmonic;
use phone_contract::{
    ElectricalIntent, MechanicalContract, PhoneBudget, handle_jsonrpc_value, validate_tool_suite,
};
use rf_mcp::{
    BandSimMetric, OpenEmsConfig, RfBundle, RfSession, RfSimResult, evaluate_rf,
    generate_openems_python_script, rf_tools, validate_openems_config,
};
use serde_json::{Value, json};

fn examples_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("..")
        .join("examples")
}

fn load_baseline_bundle() -> RfBundle {
    let dir = examples_dir();
    let intent: ElectricalIntent = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-electrical-intent.json")).expect("intent"),
    )
    .expect("parse intent");
    let mechanical: MechanicalContract = serde_json::from_str(
        &std::fs::read_to_string(dir.join("sample-mechanical-contract.json")).expect("mech"),
    )
    .expect("parse mech");
    let budget: PhoneBudget = serde_json::from_str(
        &std::fs::read_to_string(dir.join("phone-v1.budget.json")).expect("budget"),
    )
    .expect("parse budget");
    RfBundle {
        intent,
        mechanical: Some(mechanical),
        budget: Some(budget),
        sim_results: None,
        openems: None,
        sma_launch: None,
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
    let (report, proof) = evaluate_rf(&bundle, true);
    assert!(report.is_clean(), "expected clean report, got: {report:#?}");
    assert!(proof.keepout_clean);
    assert!(proof.coexistence_clean);
    assert_eq!(proof.keepouts_checked, 2);

    let compact = report.to_compact_json();
    assert_eq!(compact["ok"], true);
    assert_eq!(compact["strict_failed"], false);
    assert!(compact.get("tool").is_none());
    assert!(compact.get("errors").is_none());
    assert!(compact.get("warnings").is_none());
}

#[test]
fn catches_antenna_keepout_violations() {
    // 1. Battery overlapping bottom diversity keepout
    let mut b1 = load_baseline_bundle();
    if let Some(mech) = b1.mechanical.as_mut() {
        let bat = mech
            .keepouts_3d
            .iter_mut()
            .find(|k| k.refdes == "BAT1")
            .expect("BAT1");
        bat.bbox_mm[1] = -65.0; // enters ant_keepout_bottom_div (y <= -61.0)
    }
    assert!(has_subcode(
        &evaluate_rf(&b1, true).0,
        "ANTENNA_KEEPOUT_VIOLATION"
    ));

    // 2. EMI shield can overlapping top LTE keepout
    let mut b2 = load_baseline_bundle();
    if let Some(mech) = b2.mechanical.as_mut() {
        mech.emi_shield_cans.as_mut().expect("shields")[0].bbox_mm[4] = 66.0;
    }
    assert!(has_subcode(
        &evaluate_rf(&b2, true).0,
        "ANTENNA_KEEPOUT_VIOLATION"
    ));

    // 3. PCB copper extending into top LTE keepout (y > 64.0)
    let mut b3 = load_baseline_bundle();
    if let Some(mech) = b3.mechanical.as_mut() {
        mech.board_outline_mm.outer_polygon[2][1] = 66.0;
        mech.board_outline_mm.outer_polygon[3][1] = 66.0;
    }
    assert!(has_subcode(
        &evaluate_rf(&b3, true).0,
        "ANTENNA_KEEPOUT_VIOLATION"
    ));

    // 4. Steel mounting hole entering top LTE keepout
    let mut b4 = load_baseline_bundle();
    if let Some(mech) = b4.mechanical.as_mut() {
        mech.mounting_holes[2].center_mm = [-29.5, 65.0];
    }
    assert!(has_subcode(
        &evaluate_rf(&b4, true).0,
        "ANTENNA_KEEPOUT_VIOLATION"
    ));
}

#[test]
fn catches_harmonic_desense_in_gnss_and_wifi() {
    let mut bundle = load_baseline_bundle();
    bundle
        .intent
        .clock_harmonics_mhz
        .as_mut()
        .expect("clocks")
        .push(ClockHarmonic {
            source_id: String::from("clk_disp_525m"),
            fundamental_mhz: 525.14,
            max_order: 4, // 3rd harmonic = 1575.42 MHz -> gnss_l1
        });
    bundle
        .intent
        .clock_harmonics_mhz
        .as_mut()
        .expect("clocks")
        .push(ClockHarmonic {
            source_id: String::from("clk_usb_610m"),
            fundamental_mhz: 610.0,
            max_order: 4, // 4th harmonic = 2440.0 MHz -> wifi_2g4
        });
    let (report, proof) = evaluate_rf(&bundle, true);
    assert!(!proof.coexistence_clean);
    assert!(has_subcode(&report, "RF_HARMONIC_DESENSE"));
    assert!(proof.harmonic_hits.iter().any(|h| h.band_id == "gnss_l1"));
    assert!(proof.harmonic_hits.iter().any(|h| h.band_id == "wifi_2g4"));
}

#[test]
fn catches_s11_efficiency_isolation_and_sar_violations() {
    let mut bundle = load_baseline_bundle();
    bundle.sim_results = Some(RfSimResult {
        solver: String::from("openEMS"),
        host: Some(String::from("solver-host")),
        image: Some(String::from("cellphone-solvers:v0.1.0")),
        resolution: Some(String::from("coarse")),
        elapsed_ms: Some(1234),
        mesh_cells: Some(45000),
        bands: vec![BandSimMetric {
            band_id: String::from("wifi_2g4"),
            s11_max_db: -4.2, // limit -10.0
            s11_min_db: Some(-6.8),
            f0_mhz: Some(2320.0),
            z_in_mid_ohm: Some([28.5, -19.2]),
            efficiency_db: -7.5,     // limit -3.5
            isolation_db: Some(8.5), // limit 15.0
            sar_w_per_kg: Some(2.1), // limit 1.6
            suggested_match: None,
        }],
        touchstone_s1p: None,
    });
    let (report, proof) = evaluate_rf(&bundle, true);
    assert_eq!(proof.bands_evaluated, 1);
    assert!(has_subcode(&report, "RF_S11_OUT_OF_BAND"));
    assert!(has_subcode(&report, "RF_EFFICIENCY_LOW"));
    assert!(has_subcode(&report, "RF_ISOLATION_LOW"));
    assert!(has_subcode(&report, "RF_SAR_LIMIT_EXCEEDED"));
    let s11_diag = report
        .errors
        .iter()
        .find(|d| d.subcode.as_deref() == Some("RF_S11_OUT_OF_BAND"))
        .expect("s11 diag");
    let fix = s11_diag.suggested_fix.as_ref().expect("suggested_fix");
    assert_eq!(fix.action, "apply_rf_match");
    assert!(fix.params.get("l_nh").is_some() || fix.params.get("c_pf").is_some());
}

#[test]
fn generates_valid_openems_python_script() {
    let bundle = load_baseline_bundle();
    let cfg = OpenEmsConfig {
        host: String::from("solver-host"),
        ..OpenEmsConfig::default()
    };
    let script = generate_openems_python_script(&bundle, &cfg);
    assert!(script.contains("import CSXCAD"));
    assert!(script.contains("from openEMS import openEMS"));
    assert!(script.contains("import skrf as rf"));
    assert!(script.contains("rf_slit_tl"));
    assert!(script.contains("battery_pack"));
    assert!(script.contains("CreateNF2FFBox"));
    assert!(script.contains("RF_SIM_RESULT_JSON_BEGIN"));
    assert!(!script.contains("r'''"));

    // Config validation blocks empty host and SSH/Docker metacharacters
    assert!(validate_openems_config(&cfg).is_ok());
    let empty_host_err = validate_openems_config(&OpenEmsConfig {
        host: String::new(),
        ..cfg.clone()
    })
    .expect_err("expected empty host to be rejected");
    assert!(
        empty_host_err.contains("host must be non-empty (set CG_SOLVER_HOST or pass --host)"),
        "unexpected error message: {empty_host_err}"
    );
    for bad in [
        "solver-host;id",
        "solver-host|sh",
        "solver-host$(id)",
        "solver-host`id`",
        "-oProxy=x",
    ] {
        assert!(
            validate_openems_config(&OpenEmsConfig {
                host: String::from(bad),
                ..cfg.clone()
            })
            .is_err()
        );
        assert!(
            validate_openems_config(&OpenEmsConfig {
                image: String::from(bad),
                ..cfg.clone()
            })
            .is_err()
        );
        assert!(
            validate_openems_config(&OpenEmsConfig {
                memory: String::from(bad),
                ..cfg.clone()
            })
            .is_err()
        );
    }

    // Adversarial board_id with `'''` must remain valid Python syntax
    let mut adv = load_baseline_bundle();
    adv.intent.board_id = String::from("bad'''+__import__('sys').exit(99)+r'''");
    let adv_script = generate_openems_python_script(&adv, &cfg);
    assert!(!adv_script.contains("json.loads(r'''"));
    assert!(adv_script.contains("SPEC = json.loads(\""));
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
        "adversarial openEMS script failed ast.parse: {}",
        String::from_utf8_lossy(&py_out.stderr)
    );
}

#[test]
fn mcp_four_verb_contract_budget_and_strict_rollback() {
    let tools = rf_tools();
    let est = validate_tool_suite(&tools, 950).expect("tool suite under budget");
    assert!(est < 1000, "MCP schema tokens={est} exceeded 1000");

    let mut session = RfSession::new();
    let init = handle_jsonrpc_value(
        &mut session,
        json!({ "jsonrpc": "2.0", "id": 1, "method": "initialize" }),
    )
    .expect("initialize resp");
    assert_eq!(init["result"]["serverInfo"]["name"], "rf-mcp");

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

    // Inject strict L1 violation -> must roll back automatically
    let mut bad = load_baseline_bundle();
    bad.intent
        .clock_harmonics_mhz
        .as_mut()
        .expect("clocks")
        .push(ClockHarmonic {
            source_id: String::from("clk_bad_gnss"),
            fundamental_mhz: 1575.42,
            max_order: 1,
        });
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
            .coexistence_clean
    );

    let topic = handle_jsonrpc_value(
        &mut session,
        json!({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": { "name": "inspect", "arguments": { "topic": "openems" } }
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
fn cli_exit_codes_0_1_2_3() {
    let bin = env!("CARGO_BIN_EXE_rf-mcp");
    let dir = examples_dir();

    // Exit 0 on baseline
    let ok = Command::new(bin)
        .args([
            "eval",
            dir.join("sample-electrical-intent.json")
                .to_str()
                .expect("path"),
            "--mech",
            dir.join("sample-mechanical-contract.json")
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

    // Exit 3 on strict L1 harmonic violation
    let mut bad = load_baseline_bundle();
    bad.intent
        .clock_harmonics_mhz
        .as_mut()
        .expect("clocks")
        .push(ClockHarmonic {
            source_id: String::from("clk_bad_gnss"),
            fundamental_mhz: 1575.42,
            max_order: 1,
        });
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
}

#[test]
fn optional_gcpw_sma_launch_enforces_inclusive_limits() {
    let mut bundle = load_baseline_bundle();
    let (absent, _) = evaluate_rf(&bundle, true);
    assert!(absent.is_clean());
    assert!(!absent.facts.contains_key("sma_launch"));

    for z0_ohm in [45.0, 50.0, 55.0] {
        bundle.sma_launch = Some(rf_mcp::SmaLaunch {
            trace_width_mm: 0.25,
            gap_mm: 0.15,
            s11_db: -15.0,
            z0_ohm,
            insertion_loss_db: Some(0.4),
            cutout_clearance_mm: Some(0.25),
        });
        let (passing, _) = evaluate_rf(&bundle, true);
        assert!(passing.is_clean());
        assert_eq!(passing.facts["sma_launch"]["insertion_loss_db"], 0.4);
        assert!(passing.to_compact_json().get("errors").is_none());
    }

    let launch = bundle.sma_launch.as_mut().expect("launch fixture");
    launch.s11_db = -14.9;
    launch.z0_ohm = 55.1;
    launch.cutout_clearance_mm = Some(-0.1);
    let (failing, _) = evaluate_rf(&bundle, true);
    assert!(failing.strict_failed);
    assert_eq!(failing.errors.len(), 3);
    assert!(has_subcode(&failing, "RF_S11_OUT_OF_BAND"));
    assert!(
        failing
            .errors
            .iter()
            .any(|d| { d.target.as_deref() == Some("sma_launch.z0_ohm") && d.limit == Some(55.0) })
    );
    assert!(failing.errors.iter().any(|d| {
        d.target.as_deref() == Some("sma_launch.cutout_clearance_mm") && d.limit == Some(0.0)
    }));
}
