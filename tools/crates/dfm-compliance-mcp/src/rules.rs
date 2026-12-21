//! Deterministic HDI DFM, ESD/battery/regulatory compliance, lockfile reproducibility,
//! and sourcing-risk rules for `dfm-compliance-mcp`.
//!
//! Emits strictly the 6 registered `CONTRACT.md` §4 subcodes:
//! - `HDI_FAB_CAPABILITY` (`DRC_ERROR`, L1 error)
//! - `PD_SINK_UNPROTECTED` (`ERC_ERROR`, L1 error)
//! - `BATT_SAFETY_MISSING` (`ERC_ERROR`, L1 error)
//! - `LOCKFILE_DRIFT` (`REPRODUCIBILITY`, L1 error)
//! - `PART_EOL_NRND` (`ASSET_INTEGRITY`, L2 warning)
//! - `SINGLE_SOURCE_CRITICAL` (`REPRODUCIBILITY`, L2 warning)

use std::collections::{BTreeMap, BTreeSet};

use crate::manifest::{BomRow, CplStubRow, FabArtifactEntry};
use phone_contract::budget::{FabProfile, StackupType};
use phone_contract::mech::DatumKind;
use phone_contract::part::LifecycleStatus;
use phone_contract::{
    Diagnostic, DiagnosticCode, ElectricalIntent, MechanicalContract, PartRecord, PhoneBudget,
    Severity, SuggestedFix, VerifierReport, VersionLockFile, sha256_hex,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

/// Canonical tool identifier.
pub const TOOL_NAME: &str = "dfm-compliance-mcp";

/// Default deterministic lock date when none is supplied (zero wall-clock `now()`).
pub const DEFAULT_LOCK_DATE: &str = "2026-12-20";

/// Default fab rulepack used when no `PhoneBudget` is supplied.
pub const DEFAULT_FAB_RULEPACK: &str = "jlcpcb_pcbway_eurocircuits_hdi";

const EPS: f64 = 1e-9;
const DEFAULT_MIN_ESD_CONTACT_KV: f64 = 8.0;
const DEFAULT_MIN_ESD_AIR_KV: f64 = 15.0;
const MIN_MOUNTING_HOLE_DRILL_MM: f64 = 0.20;
const MAX_BOARD_THICKNESS_DELTA_MM: f64 = 0.01;
const MAX_MICROVIA_ASPECT_RATIO: f64 = 1.0;

/// Built-in HDI fabrication rulepack envelope.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FabRulepack {
    pub id: &'static str,
    pub min_layers: u32,
    pub max_layers: u32,
    pub allowed_stackups: &'static [StackupType],
    pub min_thickness_mm: f64,
    pub max_thickness_mm: f64,
    pub min_trace_mm: f64,
    pub min_space_mm: f64,
    pub min_microvia_drill_mm: f64,
    pub min_annular_ring_mm: f64,
    pub min_microvia_annular_ring_mm: f64,
    pub vippo_allowed: bool,
}

/// Registered built-in fabrication rulepacks.
pub const FAB_RULEPACKS: [FabRulepack; 3] = [
    FabRulepack {
        id: "jlcpcb_pcbway_eurocircuits_hdi",
        min_layers: 4,
        max_layers: 12,
        allowed_stackups: &[
            StackupType::ThroughHole,
            StackupType::OnePlusNPlusOne,
            StackupType::TwoPlusNPlusTwo,
        ],
        min_thickness_mm: 0.6,
        max_thickness_mm: 2.0,
        min_trace_mm: 0.075,
        min_space_mm: 0.075,
        min_microvia_drill_mm: 0.10,
        min_annular_ring_mm: 0.075,
        min_microvia_annular_ring_mm: 0.050,
        vippo_allowed: true,
    },
    FabRulepack {
        id: "standard_4l_6l",
        min_layers: 2,
        max_layers: 6,
        allowed_stackups: &[StackupType::ThroughHole],
        min_thickness_mm: 0.8,
        max_thickness_mm: 2.0,
        min_trace_mm: 0.10,
        min_space_mm: 0.10,
        min_microvia_drill_mm: 0.20,
        min_annular_ring_mm: 0.125,
        min_microvia_annular_ring_mm: 0.125,
        vippo_allowed: false,
    },
    FabRulepack {
        id: "any_layer_hdi_tier1",
        min_layers: 4,
        max_layers: 16,
        allowed_stackups: &[
            StackupType::ThroughHole,
            StackupType::OnePlusNPlusOne,
            StackupType::TwoPlusNPlusTwo,
            StackupType::AnyLayerHdi,
        ],
        min_thickness_mm: 0.4,
        max_thickness_mm: 2.0,
        min_trace_mm: 0.05,
        min_space_mm: 0.05,
        min_microvia_drill_mm: 0.075,
        min_annular_ring_mm: 0.050,
        min_microvia_annular_ring_mm: 0.040,
        vippo_allowed: true,
    },
];

/// Looks up a built-in fabrication rulepack by `vendor_class`.
#[must_use]
pub fn lookup_fab_rulepack(vendor_class: &str) -> Option<&'static FabRulepack> {
    FAB_RULEPACKS.iter().find(|rp| rp.id == vendor_class)
}

/// Optional board-level PCB DFM geometry metrics extracted from layout/Gerbers.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PcbDfmMetrics {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_trace_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_space_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_microvia_drill_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_annular_ring_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_microvia_annular_ring_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub microvia_depth_mm: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub microvia_aspect_ratio_max: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub has_vippo: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub layer_count: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub board_thickness_mm: Option<f64>,
}

/// ESD protection attestation for an exposed external port or actuator.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EsdPort {
    pub port_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub kind: Option<String>,
    pub has_tvs: bool,
    pub contact_kv: f64,
    pub air_kv: f64,
}

/// ESD, battery-safety certification, and regulatory test checklist.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ComplianceChecks {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub esd_ports: Option<Vec<EsdPort>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub require_all_exposed_datums: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub iec_62133_2: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub un_38_3: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fcc_ce_sar_tested: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_esd_contact_kv: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_esd_air_kv: Option<f64>,
}

/// Composite input bundle evaluated by `dfm-compliance-mcp`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DfmBundle {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub budget: Option<PhoneBudget>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub intent: Option<ElectricalIntent>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mechanical: Option<MechanicalContract>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pcb_metrics: Option<PcbDfmMetrics>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub compliance: Option<ComplianceChecks>,
    #[serde(default)]
    pub part_records: Vec<PartRecord>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lockfile: Option<VersionLockFile>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock_status: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock_date: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bom_rows: Option<Vec<BomRow>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cpl_rows: Option<Vec<CplStubRow>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fab_artifacts: Option<Vec<FabArtifactEntry>>,
}

impl DfmBundle {
    /// Returns `true` when at least one verifiable input payload is present.
    #[must_use]
    pub fn has_payload(&self) -> bool {
        self.budget.is_some()
            || self.intent.is_some()
            || self.mechanical.is_some()
            || self.pcb_metrics.is_some()
            || self.compliance.is_some()
            || !self.part_records.is_empty()
            || self.lockfile.is_some()
            || self.bom_rows.is_some()
            || self.cpl_rows.is_some()
            || self.fab_artifacts.is_some()
    }
}

/// Machine-readable sourcing risk record in [`DfmProofGraph`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SourcingRiskEntry {
    pub mpn: String,
    pub lifecycle: String,
    pub stocked_distributors: usize,
    pub verified_alternates: usize,
    pub eol_or_nrnd: bool,
    pub single_source: bool,
}

/// Deterministic proof/audit summary produced alongside every `VerifierReport`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DfmProofGraph {
    pub vendor_class: String,
    pub rulepack_known: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_microvia_annular_ring_mm: Option<f64>,
    pub source_sha256: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
    pub lock_version: String,
    pub lock_status: String,
    pub lockfile_verified: bool,
    pub esd_ports_checked: usize,
    pub exposed_datums_checked: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fcc_ce_sar_tested: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub iec_62133_2: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub un_38_3: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pcb_bbox_mm: Option<[f64; 2]>,
    pub mounting_holes_checked: usize,
    pub sourcing_audit: Vec<SourcingRiskEntry>,
}

/// Parses either a `DfmBundle`, a bare `PhoneBudget`, or a bare `ElectricalIntent`.
pub fn parse_input_json(raw: &str) -> Result<DfmBundle, String> {
    let val: Value = serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    let Some(obj) = val.as_object() else {
        return Err(String::from("input JSON must be an object"));
    };

    if obj.contains_key("envelope") && obj.contains_key("fab_profile") {
        let budget: PhoneBudget =
            serde_json::from_value(val).map_err(|e| format!("invalid PhoneBudget: {e}"))?;
        return Ok(DfmBundle {
            budget: Some(budget),
            ..Default::default()
        });
    }

    if obj.contains_key("power_rails") && obj.contains_key("battery_protection") {
        let intent: ElectricalIntent =
            serde_json::from_value(val).map_err(|e| format!("invalid ElectricalIntent: {e}"))?;
        return Ok(DfmBundle {
            intent: Some(intent),
            ..Default::default()
        });
    }

    let bundle: DfmBundle =
        serde_json::from_value(val).map_err(|e| format!("invalid DfmBundle: {e}"))?;
    if !bundle.has_payload() {
        return Err(String::from(
            "empty DfmBundle: supply at least one of budget, intent, mechanical, pcb_metrics, compliance, part_records, or lockfile",
        ));
    }
    Ok(bundle)
}

/// Recursively sorts all JSON object keys so serialized hashes are deterministic.
#[must_use]
pub fn canonicalize_json(value: Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut sorted = BTreeMap::new();
            for (k, v) in map {
                sorted.insert(k, canonicalize_json(v));
            }
            let out = sorted.into_iter().collect();
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(items.into_iter().map(canonicalize_json).collect()),
        other => other,
    }
}

/// Computes SHA-256 hex digest of a canonically key-sorted JSON value.
#[must_use]
pub fn canonical_json_sha256(value: &Value) -> String {
    let canonical = canonicalize_json(value.clone());
    let bytes = serde_json::to_vec(&canonical).unwrap_or_default();
    sha256_hex(&bytes)
}

/// Computes deterministic `source_sha256` excluding lockfile metadata fields.
#[must_use]
pub fn compute_source_sha256(bundle: &DfmBundle) -> String {
    let mut map = serde_json::Map::new();
    map.insert(
        String::from("budget"),
        serde_json::to_value(&bundle.budget).unwrap_or(Value::Null),
    );
    map.insert(
        String::from("intent"),
        serde_json::to_value(&bundle.intent).unwrap_or(Value::Null),
    );
    map.insert(
        String::from("mechanical"),
        serde_json::to_value(&bundle.mechanical).unwrap_or(Value::Null),
    );
    map.insert(
        String::from("pcb_metrics"),
        serde_json::to_value(&bundle.pcb_metrics).unwrap_or(Value::Null),
    );
    map.insert(
        String::from("compliance"),
        serde_json::to_value(&bundle.compliance).unwrap_or(Value::Null),
    );
    map.insert(
        String::from("part_records"),
        serde_json::to_value(&bundle.part_records).unwrap_or(Value::Null),
    );
    if let Some(bom_rows) = &bundle.bom_rows {
        map.insert(
            String::from("bom_rows"),
            serde_json::to_value(bom_rows).unwrap_or(Value::Null),
        );
    }
    if let Some(cpl_rows) = &bundle.cpl_rows {
        map.insert(
            String::from("cpl_rows"),
            serde_json::to_value(cpl_rows).unwrap_or(Value::Null),
        );
    }
    if let Some(fab_artifacts) = &bundle.fab_artifacts {
        map.insert(
            String::from("fab_artifacts"),
            serde_json::to_value(fab_artifacts).unwrap_or(Value::Null),
        );
    }
    canonical_json_sha256(&Value::Object(map))
}

/// Computes deterministic `assets_sha256` over explicit value or sorted snapshot/intent hashes.
#[must_use]
pub fn compute_assets_sha256(bundle: &DfmBundle) -> Option<String> {
    if let Some(explicit) = &bundle.assets_sha256 {
        return Some(explicit.clone());
    }
    if bundle.part_records.is_empty() && bundle.intent.is_none() {
        return None;
    }
    let mut part_hashes: Vec<String> = bundle
        .part_records
        .iter()
        .map(|p| p.provenance.snapshot_sha256.clone())
        .collect();
    part_hashes.sort();
    let payload = json!({
        "intent_source_sha256": bundle.intent.as_ref().map(|i| i.source_sha256.as_str()),
        "part_snapshot_sha256": part_hashes,
    });
    Some(canonical_json_sha256(&payload))
}

/// Resolves the effective lock version string.
#[must_use]
pub fn resolve_lock_version(bundle: &DfmBundle) -> String {
    bundle
        .lock_version
        .as_deref()
        .or_else(|| bundle.budget.as_ref().map(|b| b.revision.as_str()))
        .unwrap_or("0.1.0")
        .to_string()
}

/// Resolves the effective lock status string.
#[must_use]
pub fn resolve_lock_status(bundle: &DfmBundle) -> String {
    bundle.lock_status.as_deref().unwrap_or("final").to_string()
}

/// Evaluates all 6 DFM, compliance, reproducibility, and sourcing-risk rules.
#[must_use]
pub fn evaluate_dfm(bundle: &DfmBundle, strict: bool) -> (VerifierReport, DfmProofGraph) {
    let mut diagnostics = Vec::new();

    let vendor_class = bundle.budget.as_ref().map_or(DEFAULT_FAB_RULEPACK, |b| {
        b.fab_profile.vendor_class.as_str()
    });
    let rulepack = lookup_fab_rulepack(vendor_class);
    let default_rp = &FAB_RULEPACKS[0];

    check_hdi_fab_capability(bundle, vendor_class, rulepack, default_rp, &mut diagnostics);
    let (esd_ports_checked, exposed_datums_checked) =
        check_pd_and_esd_protection(bundle, &mut diagnostics);
    check_battery_safety(bundle, &mut diagnostics);

    let source_sha256 = compute_source_sha256(bundle);
    let assets_sha256 = compute_assets_sha256(bundle);
    let lock_version = resolve_lock_version(bundle);
    let lock_status = resolve_lock_status(bundle);
    let lockfile_verified = check_lockfile_drift(
        bundle,
        &lock_version,
        &lock_status,
        &source_sha256,
        assets_sha256.as_deref(),
        &mut diagnostics,
    );

    let sourcing_audit = check_part_risks(&bundle.part_records, &mut diagnostics);
    let pcb_bbox_mm = bundle
        .mechanical
        .as_ref()
        .and_then(|m| polygon_bbox_size(&m.board_outline_mm.outer_polygon));
    let mounting_holes_checked = bundle
        .mechanical
        .as_ref()
        .map_or(0, |m| m.mounting_holes.len());

    let proof = DfmProofGraph {
        vendor_class: vendor_class.to_string(),
        rulepack_known: rulepack.is_some(),
        min_microvia_annular_ring_mm: rulepack.map(|rp| rp.min_microvia_annular_ring_mm),
        source_sha256: source_sha256.clone(),
        assets_sha256: assets_sha256.clone(),
        lock_version,
        lock_status,
        lockfile_verified,
        esd_ports_checked,
        exposed_datums_checked,
        fcc_ce_sar_tested: bundle.compliance.as_ref().and_then(|c| c.fcc_ce_sar_tested),
        iec_62133_2: bundle.compliance.as_ref().and_then(|c| c.iec_62133_2),
        un_38_3: bundle.compliance.as_ref().and_then(|c| c.un_38_3),
        pcb_bbox_mm,
        mounting_holes_checked,
        sourcing_audit,
    };

    let mut report = VerifierReport::from_diagnostics(TOOL_NAME, strict, None, diagnostics);
    if !report.is_clean() {
        report
            .facts
            .insert(String::from("source_sha256"), Value::String(source_sha256));
        if let Some(a_sha) = assets_sha256 {
            report
                .facts
                .insert(String::from("assets_sha256"), Value::String(a_sha));
        }
        report
            .facts
            .insert(String::from("vendor_class"), json!(vendor_class));
    }

    (report, proof)
}

fn stackup_label(s: StackupType) -> &'static str {
    match s {
        StackupType::ThroughHole => "through_hole",
        StackupType::OnePlusNPlusOne => "1+N+1",
        StackupType::TwoPlusNPlusTwo => "2+N+2",
        StackupType::AnyLayerHdi => "any_layer_hdi",
    }
}

fn lifecycle_label(status: LifecycleStatus) -> &'static str {
    match status {
        LifecycleStatus::Active => "active",
        LifecycleStatus::Nrnd => "nrnd",
        LifecycleStatus::Ltb => "ltb",
        LifecycleStatus::Eol => "eol",
        LifecycleStatus::Obsolete => "obsolete",
        LifecycleStatus::Preview => "preview",
        LifecycleStatus::Unknown => "unknown",
    }
}

fn exposed_datum_kind_str(kind: DatumKind) -> Option<&'static str> {
    match kind {
        DatumKind::UsbC => Some("usb_c"),
        DatumKind::PowerButton => Some("power_button"),
        DatumKind::VolumeButton => Some("volume_button"),
        DatumKind::KillSwitch => Some("kill_switch"),
        DatumKind::SimTray => Some("sim_tray"),
        DatumKind::RearCamera
        | DatumKind::FrontCamera
        | DatumKind::Microphone
        | DatumKind::Speaker
        | DatumKind::Earpiece
        | DatumKind::AntennaSlit => None,
    }
}

fn polygon_bbox_size(poly: &[[f64; 2]]) -> Option<[f64; 2]> {
    let first = poly.first()?;
    let (mut min_x, mut max_x) = (first[0], first[0]);
    let (mut min_y, mut max_y) = (first[1], first[1]);
    for pt in &poly[1..] {
        min_x = min_x.min(pt[0]);
        max_x = max_x.max(pt[0]);
        min_y = min_y.min(pt[1]);
        max_y = max_y.max(pt[1]);
    }
    Some([max_x - min_x, max_y - min_y])
}

fn diag_error(
    code: DiagnosticCode,
    subcode: &'static str,
    target: impl Into<String>,
    message: String,
    measured: Option<f64>,
    limit: Option<f64>,
    hint: Option<String>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: Some(String::from(subcode)),
        severity: Severity::Error,
        target: Some(target.into()),
        location: None,
        message,
        measured,
        limit,
        hint,
        suggested_fix: None,
    }
}

fn with_suggested_fix(mut diag: Diagnostic, fix: SuggestedFix) -> Diagnostic {
    diag.suggested_fix = Some(fix);
    diag
}

fn check_hdi_fab_capability(
    bundle: &DfmBundle,
    vendor_class: &str,
    rulepack: Option<&FabRulepack>,
    default_rp: &FabRulepack,
    out: &mut Vec<Diagnostic>,
) {
    let fp: Option<&FabProfile> = bundle.budget.as_ref().map(|b| &b.fab_profile);

    if fp.is_some() && rulepack.is_none() {
        out.push(diag_error(
            DiagnosticCode::DrcError,
            "HDI_FAB_CAPABILITY",
            "fab_profile.vendor_class",
            format!("unknown fab_profile.vendor_class `{vendor_class}`"),
            None,
            None,
            Some(format!(
                "Use one of: {}",
                FAB_RULEPACKS
                    .iter()
                    .map(|r| r.id)
                    .collect::<Vec<_>>()
                    .join(", ")
            )),
        ));
    }

    if let (Some(profile), Some(rp)) = (fp, rulepack) {
        if profile.layer_count < rp.min_layers || profile.layer_count > rp.max_layers {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.layer_count",
                format!(
                    "layer_count {} outside rulepack `{}` range {}..={}",
                    profile.layer_count, rp.id, rp.min_layers, rp.max_layers
                ),
                Some(f64::from(profile.layer_count)),
                Some(f64::from(rp.max_layers)),
                Some(String::from(
                    "Adjust layer_count or select a matching fab vendor_class.",
                )),
            ));
        }

        if !rp.allowed_stackups.contains(&profile.stackup_type) {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.stackup_type",
                format!(
                    "stackup_type `{}` not supported by rulepack `{}`",
                    stackup_label(profile.stackup_type),
                    rp.id
                ),
                None,
                None,
                Some(String::from(
                    "Switch stackup_type or upgrade vendor_class rulepack.",
                )),
            ));
        }

        if profile.board_thickness_mm < rp.min_thickness_mm - EPS
            || profile.board_thickness_mm > rp.max_thickness_mm + EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.board_thickness_mm",
                format!(
                    "board_thickness_mm {} outside rulepack `{}` range {:.2}..={:.2} mm",
                    profile.board_thickness_mm, rp.id, rp.min_thickness_mm, rp.max_thickness_mm
                ),
                Some(profile.board_thickness_mm),
                Some(rp.max_thickness_mm),
                None,
            ));
        }

        if profile.min_trace_mm < rp.min_trace_mm - EPS {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.min_trace_mm",
                format!(
                    "min_trace_mm {} below rulepack `{}` floor {} mm",
                    profile.min_trace_mm, rp.id, rp.min_trace_mm
                ),
                Some(profile.min_trace_mm),
                Some(rp.min_trace_mm),
                None,
            ));
        }

        if profile.min_space_mm < rp.min_space_mm - EPS {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.min_space_mm",
                format!(
                    "min_space_mm {} below rulepack `{}` floor {} mm",
                    profile.min_space_mm, rp.id, rp.min_space_mm
                ),
                Some(profile.min_space_mm),
                Some(rp.min_space_mm),
                None,
            ));
        }

        if profile.min_microvia_drill_mm < rp.min_microvia_drill_mm - EPS {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.min_microvia_drill_mm",
                format!(
                    "min_microvia_drill_mm {} below rulepack `{}` floor {} mm",
                    profile.min_microvia_drill_mm, rp.id, rp.min_microvia_drill_mm
                ),
                Some(profile.min_microvia_drill_mm),
                Some(rp.min_microvia_drill_mm),
                None,
            ));
        }

        if let Some(ring) = profile.min_annular_ring_mm
            && ring < rp.min_annular_ring_mm - EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.min_annular_ring_mm",
                format!(
                    "min_annular_ring_mm {ring} below rulepack `{}` floor {} mm",
                    rp.id, rp.min_annular_ring_mm
                ),
                Some(ring),
                Some(rp.min_annular_ring_mm),
                None,
            ));
        }

        if profile.vippo_allowed && !rp.vippo_allowed {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "fab_profile.vippo_allowed",
                format!(
                    "vippo_allowed=true is not supported by rulepack `{}`",
                    rp.id
                ),
                None,
                None,
                None,
            ));
        }
    }

    let eff_min_trace = fp.map_or(default_rp.min_trace_mm, |f| f.min_trace_mm);
    let eff_min_space = fp.map_or(default_rp.min_space_mm, |f| f.min_space_mm);
    let eff_min_drill = fp.map_or(default_rp.min_microvia_drill_mm, |f| {
        f.min_microvia_drill_mm
    });
    let eff_rp = rulepack.unwrap_or(default_rp);
    let eff_min_ring = fp
        .and_then(|f| f.min_annular_ring_mm)
        .unwrap_or(eff_rp.min_annular_ring_mm);
    let eff_min_microvia_ring = eff_rp.min_microvia_annular_ring_mm;
    let eff_vippo = fp.map_or(default_rp.vippo_allowed, |f| f.vippo_allowed);

    if let Some(m) = &bundle.pcb_metrics {
        if let Some(trace) = m.min_trace_mm
            && trace < eff_min_trace - EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.min_trace_mm",
                format!("routed min_trace_mm {trace} below fab limit {eff_min_trace} mm"),
                Some(trace),
                Some(eff_min_trace),
                None,
            ));
        }
        if let Some(space) = m.min_space_mm
            && space < eff_min_space - EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.min_space_mm",
                format!("routed min_space_mm {space} below fab limit {eff_min_space} mm"),
                Some(space),
                Some(eff_min_space),
                None,
            ));
        }
        if let Some(drill) = m.min_microvia_drill_mm
            && drill < eff_min_drill - EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.min_microvia_drill_mm",
                format!("min_microvia_drill_mm {drill} below fab limit {eff_min_drill} mm"),
                Some(drill),
                Some(eff_min_drill),
                None,
            ));
        }
        if let Some(ring) = m.min_annular_ring_mm
            && ring < eff_min_ring - EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.min_annular_ring_mm",
                format!("min_annular_ring_mm {ring} below fab limit {eff_min_ring} mm"),
                Some(ring),
                Some(eff_min_ring),
                None,
            ));
        }
        if let Some(microvia_ring) = m.min_microvia_annular_ring_mm
            && (!microvia_ring.is_finite() || microvia_ring < eff_min_microvia_ring - EPS)
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.min_microvia_annular_ring_mm",
                if !microvia_ring.is_finite() {
                    format!(
                        "min_microvia_annular_ring_mm {microvia_ring} must be a finite number (limit {eff_min_microvia_ring} mm)"
                    )
                } else {
                    format!(
                        "min_microvia_annular_ring_mm {microvia_ring} below rulepack `{}` floor {eff_min_microvia_ring} mm",
                        eff_rp.id
                    )
                },
                microvia_ring.is_finite().then_some(microvia_ring),
                Some(eff_min_microvia_ring),
                None,
            ));
        }
        if let Some(ar) = m.microvia_aspect_ratio_max
            && ar > MAX_MICROVIA_ASPECT_RATIO + EPS
        {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.microvia_aspect_ratio_max",
                format!(
                    "microvia_aspect_ratio_max {ar} exceeds HDI ceiling {MAX_MICROVIA_ASPECT_RATIO}"
                ),
                Some(ar),
                Some(MAX_MICROVIA_ASPECT_RATIO),
                Some(String::from(
                    "Reduce dielectric depth or enlarge microvia drill diameter.",
                )),
            ));
        }
        if let (Some(depth), Some(drill)) = (m.microvia_depth_mm, m.min_microvia_drill_mm) {
            if drill <= 0.0 {
                out.push(diag_error(
                    DiagnosticCode::DrcError,
                    "HDI_FAB_CAPABILITY",
                    "pcb_metrics.min_microvia_drill_mm",
                    format!("min_microvia_drill_mm {drill} must be positive"),
                    Some(drill),
                    Some(eff_min_drill),
                    None,
                ));
            } else {
                let ratio = depth / drill;
                if ratio > MAX_MICROVIA_ASPECT_RATIO + EPS {
                    out.push(diag_error(
                        DiagnosticCode::DrcError,
                        "HDI_FAB_CAPABILITY",
                        "pcb_metrics.microvia_depth_mm",
                        format!(
                            "computed microvia aspect ratio {ratio:.3} ({depth}/{drill}) exceeds {MAX_MICROVIA_ASPECT_RATIO}"
                        ),
                        Some(ratio),
                        Some(MAX_MICROVIA_ASPECT_RATIO),
                        Some(String::from(
                            "Reduce microvia depth or increase laser drill diameter.",
                        )),
                    ));
                }
            }
        }
        if m.has_vippo == Some(true) && !eff_vippo {
            out.push(diag_error(
                DiagnosticCode::DrcError,
                "HDI_FAB_CAPABILITY",
                "pcb_metrics.has_vippo",
                String::from("layout uses VIPPO but active fab profile disallows VIPPO"),
                None,
                None,
                Some(String::from(
                    "Disable VIPPO or switch to an HDI vendor_class.",
                )),
            ));
        }
        if let Some(layers) = m.layer_count {
            if let Some(profile) = fp {
                if layers > profile.layer_count {
                    out.push(diag_error(
                        DiagnosticCode::DrcError,
                        "HDI_FAB_CAPABILITY",
                        "pcb_metrics.layer_count",
                        format!(
                            "layout layer_count {layers} exceeds fab_profile.layer_count {}",
                            profile.layer_count
                        ),
                        Some(f64::from(layers)),
                        Some(f64::from(profile.layer_count)),
                        None,
                    ));
                }
            } else if layers < default_rp.min_layers || layers > default_rp.max_layers {
                out.push(diag_error(
                    DiagnosticCode::DrcError,
                    "HDI_FAB_CAPABILITY",
                    "pcb_metrics.layer_count",
                    format!(
                        "layout layer_count {layers} outside default rulepack `{}` range {}..={}",
                        default_rp.id, default_rp.min_layers, default_rp.max_layers
                    ),
                    Some(f64::from(layers)),
                    Some(f64::from(default_rp.max_layers)),
                    None,
                ));
            }
        }
        if let Some(thickness) = m.board_thickness_mm {
            if let Some(profile) = fp {
                let delta = (thickness - profile.board_thickness_mm).abs();
                if delta > MAX_BOARD_THICKNESS_DELTA_MM + EPS {
                    out.push(diag_error(
                        DiagnosticCode::DrcError,
                        "HDI_FAB_CAPABILITY",
                        "pcb_metrics.board_thickness_mm",
                        format!(
                            "layout board_thickness_mm {thickness} differs from fab_profile {} mm by {delta:.3} mm (max {MAX_BOARD_THICKNESS_DELTA_MM} mm)",
                            profile.board_thickness_mm
                        ),
                        Some(thickness),
                        Some(profile.board_thickness_mm),
                        None,
                    ));
                }
            } else if thickness < default_rp.min_thickness_mm - EPS
                || thickness > default_rp.max_thickness_mm + EPS
            {
                out.push(diag_error(
                    DiagnosticCode::DrcError,
                    "HDI_FAB_CAPABILITY",
                    "pcb_metrics.board_thickness_mm",
                    format!(
                        "layout board_thickness_mm {thickness} outside default rulepack `{}` range {:.2}..={:.2} mm",
                        default_rp.id, default_rp.min_thickness_mm, default_rp.max_thickness_mm
                    ),
                    Some(thickness),
                    Some(default_rp.max_thickness_mm),
                    None,
                ));
            }
        }
    }

    if let Some(mech) = &bundle.mechanical {
        if let Some(budget) = &bundle.budget {
            let delta = (mech.pcb_thickness_mm - budget.fab_profile.board_thickness_mm).abs();
            if delta > MAX_BOARD_THICKNESS_DELTA_MM + EPS {
                out.push(diag_error(
                    DiagnosticCode::DrcError,
                    "HDI_FAB_CAPABILITY",
                    "mechanical.pcb_thickness_mm",
                    format!(
                        "mechanical pcb_thickness_mm {} differs from budget fab_profile {} mm by {delta:.3} mm (max {MAX_BOARD_THICKNESS_DELTA_MM} mm)",
                        mech.pcb_thickness_mm, budget.fab_profile.board_thickness_mm
                    ),
                    Some(mech.pcb_thickness_mm),
                    Some(budget.fab_profile.board_thickness_mm),
                    None,
                ));
            }
            if let Some([width, height]) = polygon_bbox_size(&mech.board_outline_mm.outer_polygon) {
                if width > budget.envelope.x_max_mm + EPS {
                    out.push(diag_error(
                        DiagnosticCode::DrcError,
                        "HDI_FAB_CAPABILITY",
                        "mechanical.board_outline_mm",
                        format!(
                            "board outline width {width:.2} mm exceeds envelope.x_max_mm {} mm",
                            budget.envelope.x_max_mm
                        ),
                        Some(width),
                        Some(budget.envelope.x_max_mm),
                        None,
                    ));
                }
                if height > budget.envelope.y_max_mm + EPS {
                    out.push(diag_error(
                        DiagnosticCode::DrcError,
                        "HDI_FAB_CAPABILITY",
                        "mechanical.board_outline_mm",
                        format!(
                            "board outline height {height:.2} mm exceeds envelope.y_max_mm {} mm",
                            budget.envelope.y_max_mm
                        ),
                        Some(height),
                        Some(budget.envelope.y_max_mm),
                        None,
                    ));
                }
            }
        }

        for hole in &mech.mounting_holes {
            if hole.drill_d_mm < MIN_MOUNTING_HOLE_DRILL_MM - EPS {
                out.push(diag_error(
                    DiagnosticCode::DrcError,
                    "HDI_FAB_CAPABILITY",
                    format!("mechanical.mounting_holes.{}", hole.id),
                    format!(
                        "mounting hole `{}` drill_d_mm {} below minimum {MIN_MOUNTING_HOLE_DRILL_MM} mm",
                        hole.id, hole.drill_d_mm
                    ),
                    Some(hole.drill_d_mm),
                    Some(MIN_MOUNTING_HOLE_DRILL_MM),
                    None,
                ));
            }
            let annular_ring = (hole.keepout_d_mm - hole.drill_d_mm) / 2.0;
            if hole.plated {
                if annular_ring < eff_min_ring - EPS {
                    out.push(diag_error(
                        DiagnosticCode::DrcError,
                        "HDI_FAB_CAPABILITY",
                        format!("mechanical.mounting_holes.{}", hole.id),
                        format!(
                            "plated mounting hole `{}` annular ring {annular_ring:.4} mm below minimum {eff_min_ring} mm",
                            hole.id
                        ),
                        Some(annular_ring),
                        Some(eff_min_ring),
                        None,
                    ));
                }
            } else if hole.keepout_d_mm < hole.drill_d_mm - EPS {
                out.push(diag_error(
                    DiagnosticCode::DrcError,
                    "HDI_FAB_CAPABILITY",
                    format!("mechanical.mounting_holes.{}", hole.id),
                    format!(
                        "unplated mounting hole `{}` keepout_d_mm {} smaller than drill_d_mm {}",
                        hole.id, hole.keepout_d_mm, hole.drill_d_mm
                    ),
                    Some(hole.keepout_d_mm),
                    Some(hole.drill_d_mm),
                    None,
                ));
            }
        }
    }
}

fn check_pd_and_esd_protection(bundle: &DfmBundle, out: &mut Vec<Diagnostic>) -> (usize, usize) {
    if let Some(intent) = &bundle.intent
        && !intent.battery_protection.usb_pd_ovp_clamp
    {
        out.push(with_suggested_fix(
            diag_error(
                DiagnosticCode::ErcError,
                "PD_SINK_UNPROTECTED",
                "battery_protection.usb_pd_ovp_clamp",
                String::from("USB-C/PD sink input lacks OVP clamp (usb_pd_ovp_clamp=false)"),
                None,
                None,
                Some(String::from(
                    "Enable USB-C VBUS OVP/surge clamp and CC ESD protection.",
                )),
            ),
            SuggestedFix {
                action: String::from("set_bool"),
                params: json!({ "path": "battery_protection.usb_pd_ovp_clamp", "value": true }),
                target_file: None,
            },
        ));
    }

    let mut ports_checked = 0_usize;
    let mut datums_checked = 0_usize;

    if let Some(compliance) = &bundle.compliance {
        let min_contact = compliance
            .min_esd_contact_kv
            .unwrap_or(DEFAULT_MIN_ESD_CONTACT_KV);
        let min_air = compliance.min_esd_air_kv.unwrap_or(DEFAULT_MIN_ESD_AIR_KV);
        let ports = compliance.esd_ports.as_deref().unwrap_or(&[]);

        for port in ports {
            ports_checked += 1;
            if !port.has_tvs {
                out.push(diag_error(
                    DiagnosticCode::ErcError,
                    "PD_SINK_UNPROTECTED",
                    port.port_id.clone(),
                    format!("external port `{}` lacks TVS ESD protection", port.port_id),
                    None,
                    None,
                    Some(String::from(
                        "Add bidirectional TVS clamp rated >= 8 kV contact / 15 kV air.",
                    )),
                ));
            }
            if port.contact_kv < min_contact - EPS {
                out.push(diag_error(
                    DiagnosticCode::ErcError,
                    "PD_SINK_UNPROTECTED",
                    port.port_id.clone(),
                    format!(
                        "external port `{}` ESD contact rating {} kV below minimum {min_contact} kV",
                        port.port_id, port.contact_kv
                    ),
                    Some(port.contact_kv),
                    Some(min_contact),
                    None,
                ));
            }
            if port.air_kv < min_air - EPS {
                out.push(diag_error(
                    DiagnosticCode::ErcError,
                    "PD_SINK_UNPROTECTED",
                    port.port_id.clone(),
                    format!(
                        "external port `{}` ESD air rating {} kV below minimum {min_air} kV",
                        port.port_id, port.air_kv
                    ),
                    Some(port.air_kv),
                    Some(min_air),
                    None,
                ));
            }
        }

        if compliance.require_all_exposed_datums == Some(true)
            && let Some(mech) = &bundle.mechanical
        {
            let mut used_ports = vec![false; ports.len()];
            for datum in &mech.external_datums {
                let Some(kind_str) = exposed_datum_kind_str(datum.kind) else {
                    continue;
                };
                datums_checked += 1;
                let exact_match = ports
                    .iter()
                    .enumerate()
                    .find(|(idx, p)| !used_ports[*idx] && p.port_id.eq_ignore_ascii_case(&datum.id))
                    .map(|(idx, _)| idx);
                let matched_idx = exact_match.or_else(|| {
                    ports
                        .iter()
                        .enumerate()
                        .find(|(idx, p)| {
                            !used_ports[*idx]
                                && p.kind
                                    .as_deref()
                                    .is_some_and(|k| k.eq_ignore_ascii_case(kind_str))
                        })
                        .map(|(idx, _)| idx)
                });
                if let Some(idx) = matched_idx {
                    used_ports[idx] = true;
                } else {
                    out.push(diag_error(
                        DiagnosticCode::ErcError,
                        "PD_SINK_UNPROTECTED",
                        datum.id.clone(),
                        format!(
                            "exposed datum `{}` (kind `{kind_str}`) has no matching ESD port entry",
                            datum.id
                        ),
                        None,
                        None,
                        Some(format!(
                            "Add an entry for `{}` (or kind `{kind_str}`) to compliance.esd_ports.",
                            datum.id
                        )),
                    ));
                }
            }
        }
    }

    (ports_checked, datums_checked)
}

fn check_battery_safety(bundle: &DfmBundle, out: &mut Vec<Diagnostic>) {
    if let Some(intent) = &bundle.intent {
        let bp = &intent.battery_protection;
        let checks = [
            ("ovp", bp.ovp, "over-voltage protection"),
            ("uvp", bp.uvp, "under-voltage protection"),
            ("ocp", bp.ocp, "over-current protection"),
            ("ntc_jeita", bp.ntc_jeita, "NTC/JEITA thermal cutoff"),
            (
                "secondary_protector",
                bp.secondary_protector,
                "secondary hardware protector IC",
            ),
        ];
        for (field, present, label) in checks {
            if !present {
                out.push(with_suggested_fix(
                    diag_error(
                        DiagnosticCode::ErcError,
                        "BATT_SAFETY_MISSING",
                        format!("battery_protection.{field}"),
                        format!("battery pack missing required {label} ({field}=false)"),
                        None,
                        None,
                        Some(format!(
                            "Enable `{field}` protection circuitry for IEC 62133-2 compliance."
                        )),
                    ),
                    SuggestedFix {
                        action: String::from("set_bool"),
                        params: json!({ "path": format!("battery_protection.{field}"), "value": true }),
                        target_file: None,
                    },
                ));
            }
        }
    }

    if let Some(compliance) = &bundle.compliance {
        if compliance.iec_62133_2 == Some(false) {
            out.push(diag_error(
                DiagnosticCode::ErcError,
                "BATT_SAFETY_MISSING",
                "compliance.iec_62133_2",
                String::from("IEC 62133-2 battery cell/pack safety compliance is false"),
                None,
                None,
                Some(String::from(
                    "Complete IEC 62133-2 certification or supply compliant pack documentation.",
                )),
            ));
        }
        if compliance.un_38_3 == Some(false) {
            out.push(diag_error(
                DiagnosticCode::ErcError,
                "BATT_SAFETY_MISSING",
                "compliance.un_38_3",
                String::from("UN 38.3 lithium battery transport test compliance is false"),
                None,
                None,
                Some(String::from(
                    "Complete UN 38.3 transport safety testing before shipment.",
                )),
            ));
        }
    }
}

fn check_lockfile_drift(
    bundle: &DfmBundle,
    version: &str,
    status: &str,
    source_sha256: &str,
    assets_sha256: Option<&str>,
    out: &mut Vec<Diagnostic>,
) -> bool {
    let Some(lock) = &bundle.lockfile else {
        return false;
    };
    if let Err(err) = lock.validate() {
        out.push(diag_error(
            DiagnosticCode::Reproducibility,
            "LOCKFILE_DRIFT",
            "lockfile",
            format!("invalid .sculta-lock.json: {err}"),
            None,
            None,
            Some(String::from(
                "Regenerate lockfile with schema_version \"1.0\" and valid hashes.",
            )),
        ));
        return false;
    }
    if lock.tool != TOOL_NAME {
        out.push(diag_error(
            DiagnosticCode::Reproducibility,
            "LOCKFILE_DRIFT",
            "lockfile.tool",
            format!("lockfile tool `{}` does not match `{TOOL_NAME}`", lock.tool),
            None,
            None,
            Some(format!(
                "Pass a lockfile owned by `{TOOL_NAME}` or omit --lockfile."
            )),
        ));
        return false;
    }
    match lock.verify_against(
        version,
        status,
        bundle.lock_date.as_deref(),
        source_sha256,
        assets_sha256,
    ) {
        Ok(Some(_)) => true,
        Ok(None) => false,
        Err(err) => {
            out.push(diag_error(
                DiagnosticCode::Reproducibility,
                "LOCKFILE_DRIFT",
                format!("lockfile.versions.{version}"),
                err,
                None,
                None,
                Some(String::from(
                    "Bump lock_version or restore finalized inputs matching locked SHA-256 digests.",
                )),
            ));
            false
        }
    }
}

fn check_part_risks(parts: &[PartRecord], out: &mut Vec<Diagnostic>) -> Vec<SourcingRiskEntry> {
    let mut audit = Vec::with_capacity(parts.len());

    for part in parts {
        let eol_or_nrnd = matches!(
            part.lifecycle,
            LifecycleStatus::Nrnd
                | LifecycleStatus::Ltb
                | LifecycleStatus::Eol
                | LifecycleStatus::Obsolete
        );
        if eol_or_nrnd {
            let status_str = lifecycle_label(part.lifecycle);
            out.push(Diagnostic {
                code: DiagnosticCode::AssetIntegrity,
                subcode: Some(String::from("PART_EOL_NRND")),
                severity: Severity::Warning,
                target: Some(part.mpn.clone()),
                location: None,
                message: format!(
                    "part `{}` has non-active lifecycle status `{status_str}`",
                    part.mpn
                ),
                measured: None,
                limit: None,
                hint: Some(String::from(
                    "Qualify an active pin-compatible replacement before tape-out.",
                )),
                suggested_fix: None,
            });
        }

        let stocked_distributors: BTreeSet<String> = part
            .offers
            .iter()
            .filter(|o| o.in_stock_qty > 0)
            .map(|o| o.distributor.trim().to_ascii_lowercase())
            .collect();
        let stocked_count = stocked_distributors.len();
        let verified_alternates = part
            .pin_compatible_alternates
            .as_deref()
            .unwrap_or(&[])
            .iter()
            .filter(|a| a.verified)
            .count();

        let single_source = stocked_count < 2 && verified_alternates == 0;
        if single_source {
            out.push(Diagnostic {
                code: DiagnosticCode::Reproducibility,
                subcode: Some(String::from("SINGLE_SOURCE_CRITICAL")),
                severity: Severity::Warning,
                target: Some(part.mpn.clone()),
                location: None,
                message: format!(
                    "part `{}` has {stocked_count} stocked distributor(s) and {verified_alternates} verified pin-compatible alternate(s)",
                    part.mpn
                ),
                measured: Some(stocked_count as f64),
                limit: Some(2.0),
                hint: Some(String::from(
                    "Source from >= 2 stocked distributors or verify a pin-compatible alternate.",
                )),
                suggested_fix: None,
            });
        }

        audit.push(SourcingRiskEntry {
            mpn: part.mpn.clone(),
            lifecycle: String::from(lifecycle_label(part.lifecycle)),
            stocked_distributors: stocked_count,
            verified_alternates,
            eol_or_nrnd,
            single_source,
        });
    }

    audit
}
