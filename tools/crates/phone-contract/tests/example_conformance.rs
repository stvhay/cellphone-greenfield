use std::path::PathBuf;

use phone_contract::{
    ComponentTruth, DiagnosticCode, ElectricalIntent, MechanicalContract, PartRecord, PhoneBudget,
    VerifierReport,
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
