//! Native multi-verifier orchestrator, per-verifier fingerprint cache, delta computation,
//! and aggregated silent-when-clean report assembly.

use std::collections::{BTreeMap, BTreeSet};
use std::time::Instant;

use dfm_compliance_mcp::{DfmBundle, evaluate_dfm};
use ee_verify_mcp::{EeBundle, evaluate_ee};
use fw_hil_mcp::{FwHilBundle, evaluate_fw_hil};
use phone_contract::{Diagnostic, DiagnosticCode, Severity, VerifierReport};
use rf_mcp::{RfBundle, evaluate_rf};
use sec_arch_mcp::{SecArchBundle, evaluate_security};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use thermal_mec_mcp::{ThermalMecBundle, evaluate_thermal_mec};

use crate::rules::{OrchBundle, TOOL_NAME, canonical_sha256, evaluate_master_rules};

/// Canonical verifier slots managed by `phone-orch`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum VerifierKind {
    SecArch,
    EeVerify,
    FwHil,
    Rf,
    ThermalMec,
    DfmCompliance,
}

impl VerifierKind {
    /// All 6 verifiers in deterministic execution order.
    pub const ALL: [Self; 6] = [
        Self::SecArch,
        Self::EeVerify,
        Self::FwHil,
        Self::Rf,
        Self::ThermalMec,
        Self::DfmCompliance,
    ];

    /// Canonical MCP tool name for this verifier.
    #[must_use]
    pub const fn tool_name(self) -> &'static str {
        match self {
            Self::SecArch => "sec-arch-mcp",
            Self::EeVerify => "ee-verify-mcp",
            Self::FwHil => "fw-hil-mcp",
            Self::Rf => "rf-mcp",
            Self::ThermalMec => "thermal-mec-mcp",
            Self::DfmCompliance => "dfm-compliance-mcp",
        }
    }

    /// Parses canonical tool names and short aliases accepted by `only_verifiers` / `--only`.
    #[must_use]
    pub fn from_alias(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "sec-arch-mcp" | "sec-arch" | "sec_arch" | "secarch" => Some(Self::SecArch),
            "ee-verify-mcp" | "ee-verify" | "ee_verify" | "ee" => Some(Self::EeVerify),
            "fw-hil-mcp" | "fw-hil" | "fw_hil" | "fw" => Some(Self::FwHil),
            "rf-mcp" | "rf" => Some(Self::Rf),
            "thermal-mec-mcp" | "thermal-mec" | "thermal_mec" | "thermal" | "mec" => {
                Some(Self::ThermalMec)
            }
            "dfm-compliance-mcp" | "dfm-compliance" | "dfm_compliance" | "dfm" => {
                Some(Self::DfmCompliance)
            }
            _ => None,
        }
    }
}

/// Cached result of one verifier invocation keyed by canonical input fingerprint SHA-256.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CachedVerifierRun {
    pub verifier: VerifierKind,
    pub fingerprint_sha256: String,
    pub report: VerifierReport,
    pub status: String,
    pub elapsed_ms: u64,
}

/// Per-verifier execution record exposed inside [`OrchProofGraph`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct VerifierExecutionEntry {
    pub verifier: VerifierKind,
    pub tool: String,
    pub status: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fingerprint_sha256: Option<String>,
    pub cached: bool,
    pub errors: usize,
    pub warnings: usize,
    pub elapsed_ms: u64,
}

/// Delta metrics comparing current run against previous committed session report.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeltaSummary {
    pub delta_errors: i64,
    pub delta_warnings: i64,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub newly_introduced_subcodes: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved_subcodes: Vec<String>,
}

/// Summary proof graph returned alongside the aggregated `VerifierReport`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OrchProofGraph {
    pub device_id: String,
    pub revision: String,
    pub source_sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
    pub lockfile_status: String,
    pub lock_version_checked: String,
    pub z_nominal_sum_mm: f64,
    pub z_worst_case_max_mm: f64,
    pub z_rss_max_mm: f64,
    pub mass_total_g: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bom_est_usd: Option<f64>,
    pub battery_energy_mwh: f64,
    pub verifiers_run: Vec<String>,
    pub verifiers_cached: Vec<String>,
    pub verifiers_skipped: Vec<String>,
    pub verifier_details: Vec<VerifierExecutionEntry>,
    pub external_reports_ingested: usize,
    pub delta: DeltaSummary,
}

/// Parses optional `only_verifiers` filter into a `BTreeSet<VerifierKind>`.
pub fn parse_only_filter(
    only: Option<&[String]>,
) -> Result<Option<BTreeSet<VerifierKind>>, String> {
    let Some(list) = only else {
        return Ok(None);
    };
    let mut set = BTreeSet::new();
    for item in list {
        if item.trim().is_empty() {
            continue;
        }
        let kind = VerifierKind::from_alias(item).ok_or_else(|| {
            format!(
                "unknown verifier `{item}`; expected one of: sec-arch-mcp, ee-verify-mcp, fw-hil-mcp, rf-mcp, thermal-mec-mcp, dfm-compliance-mcp (or short aliases)"
            )
        })?;
        set.insert(kind);
    }
    Ok(Some(set))
}

/// Isolated native DFM compliance runner.
///
/// Only forwards `lockfile` when explicitly owned by `dfm-compliance-mcp`; `phone-orch`'s own
/// lockfile hashes include `truths` and are verified in master rules.
fn run_dfm_compliance(bundle: &OrchBundle, strict: bool) -> VerifierReport {
    let dfm_lockfile = bundle
        .lockfile
        .as_ref()
        .filter(|lf| lf.tool == dfm_compliance_mcp::TOOL_NAME)
        .cloned();
    let dfm_bundle = DfmBundle {
        budget: Some(bundle.budget.clone()),
        intent: bundle.intent.clone(),
        mechanical: bundle.mechanical.clone(),
        pcb_metrics: None,
        compliance: None,
        part_records: bundle.part_records.clone(),
        lockfile: dfm_lockfile.clone(),
        lock_version: dfm_lockfile
            .as_ref()
            .and_then(|_| bundle.lock_version.clone()),
        lock_status: dfm_lockfile
            .as_ref()
            .and_then(|_| bundle.lock_status.clone()),
        lock_date: dfm_lockfile.as_ref().and_then(|_| bundle.lock_date.clone()),
        assets_sha256: dfm_lockfile
            .as_ref()
            .and_then(|_| bundle.assets_sha256.clone()),
        bom_rows: None,
        cpl_rows: None,
        fab_artifacts: None,
    };
    let (report, _proof) = evaluate_dfm(&dfm_bundle, strict);
    report
}

fn verifier_fingerprint(kind: VerifierKind, bundle: &OrchBundle) -> String {
    let budget = &bundle.budget;
    let payload: Value = match kind {
        VerifierKind::SecArch => json!({
            "security_policy": &budget.security_policy,
            "intent": &bundle.intent,
            "truths": &bundle.truths,
        }),
        VerifierKind::EeVerify => json!({
            "budget": budget,
            "intent": &bundle.intent,
            "truths": &bundle.truths,
        }),
        VerifierKind::FwHil => json!({
            "intent": &bundle.intent,
            "truths": &bundle.truths,
        }),
        VerifierKind::Rf => json!({
            "budget": budget,
            "intent": &bundle.intent,
            "mechanical": &bundle.mechanical,
        }),
        VerifierKind::ThermalMec => json!({
            "budget": budget,
            "intent": &bundle.intent,
            "mechanical": &bundle.mechanical,
            "truths": &bundle.truths,
        }),
        VerifierKind::DfmCompliance => {
            let dfm_lockfile = bundle
                .lockfile
                .as_ref()
                .filter(|lf| lf.tool == dfm_compliance_mcp::TOOL_NAME);
            json!({
                "budget": budget,
                "intent": &bundle.intent,
                "mechanical": &bundle.mechanical,
                "part_records": &bundle.part_records,
                "lockfile": dfm_lockfile,
                "lock_version": dfm_lockfile.and(bundle.lock_version.as_deref()),
                "lock_status": dfm_lockfile.and(bundle.lock_status.as_deref()),
                "lock_date": dfm_lockfile.and(bundle.lock_date.as_deref()),
                "assets_sha256": dfm_lockfile.and(bundle.assets_sha256.as_deref()),
            })
        }
    };
    canonical_sha256(&payload)
}

fn missing_input_reason(kind: VerifierKind, bundle: &OrchBundle) -> Option<&'static str> {
    match kind {
        VerifierKind::SecArch | VerifierKind::EeVerify | VerifierKind::FwHil | VerifierKind::Rf => {
            bundle
                .intent
                .is_none()
                .then_some("missing required input: intent")
        }
        VerifierKind::ThermalMec => (bundle.intent.is_none() && bundle.mechanical.is_none())
            .then_some("missing required input: intent or mechanical"),
        VerifierKind::DfmCompliance => None,
    }
}

fn run_single_verifier(
    kind: VerifierKind,
    bundle: &OrchBundle,
) -> (String, Option<VerifierReport>) {
    match kind {
        VerifierKind::SecArch => {
            let Some(intent) = bundle.intent.clone() else {
                return (String::from("skipped"), None);
            };
            let sec_bundle = SecArchBundle {
                intent,
                policy: Some(bundle.budget.security_policy.clone()),
                component_truths: bundle.truths.clone(),
            };
            let (report, _proof) = evaluate_security(&sec_bundle, false);
            (String::from("ran"), Some(report))
        }
        VerifierKind::EeVerify => {
            let Some(intent) = bundle.intent.clone() else {
                return (String::from("skipped"), None);
            };
            let ee_bundle = EeBundle {
                intent,
                truths: (!bundle.truths.is_empty()).then(|| bundle.truths.clone()),
                budget: Some(bundle.budget.clone()),
                pdn_models: None,
                sim_results: None,
                ngspice: None,
            };
            let (report, _proof) = evaluate_ee(&ee_bundle, false);
            (String::from("ran"), Some(report))
        }
        VerifierKind::FwHil => {
            let Some(intent) = bundle.intent.clone() else {
                return (String::from("skipped"), None);
            };
            let fw_bundle = FwHilBundle {
                intent,
                truths: bundle.truths.clone(),
                existing_dts: None,
                expected_dts_sha256: None,
                sim_results: None,
                hil: None,
            };
            let (report, _proof, _artifacts) = evaluate_fw_hil(&fw_bundle, false);
            (String::from("ran"), Some(report))
        }
        VerifierKind::Rf => {
            let Some(intent) = bundle.intent.clone() else {
                return (String::from("skipped"), None);
            };
            let rf_bundle = RfBundle {
                intent,
                mechanical: bundle.mechanical.clone(),
                budget: Some(bundle.budget.clone()),
                sim_results: None,
                openems: None,
                sma_launch: None,
            };
            let (report, _proof) = evaluate_rf(&rf_bundle, false);
            (String::from("ran"), Some(report))
        }
        VerifierKind::ThermalMec => {
            let tm_bundle = ThermalMecBundle {
                mechanical: bundle.mechanical.clone(),
                budget: Some(bundle.budget.clone()),
                intent: bundle.intent.clone(),
                truths: (!bundle.truths.is_empty()).then(|| bundle.truths.clone()),
                sim_results: None,
                elmer: None,
                acoustic_seal: None,
            };
            let (report, _proof) = evaluate_thermal_mec(&tm_bundle, false);
            (String::from("ran"), Some(report))
        }
        VerifierKind::DfmCompliance => {
            let report = run_dfm_compliance(bundle, false);
            (String::from("ran"), Some(report))
        }
    }
}

/// Exact 52 canonical domain subcodes registered in `CONTRACT.md` §4.
pub const REGISTERED_SUBCODES: &[(&str, DiagnosticCode)] = &[
    // §4.1 Catalog, Silicon Truth & Provenance (7)
    ("PINOUT_UNVERIFIED", DiagnosticCode::AssetIntegrity),
    ("ERRATA_UNMITIGATED", DiagnosticCode::EvidenceCompleteness),
    ("SILICON_NDA_LOCKED", DiagnosticCode::AssetIntegrity),
    (
        "DRIVER_MISSING_MAINLINE",
        DiagnosticCode::EvidenceCompleteness,
    ),
    ("PART_EOL_NRND", DiagnosticCode::AssetIntegrity),
    ("SINGLE_SOURCE_CRITICAL", DiagnosticCode::Reproducibility),
    ("LOCKFILE_DRIFT", DiagnosticCode::Reproducibility),
    // §4.2 Power, Sequencing & Battery (10)
    ("RAIL_OVERCURRENT", DiagnosticCode::ErcError),
    ("RAIL_SEQ_CYCLE", DiagnosticCode::Overconstrained),
    ("RAIL_SEQ_ORDER_VIOLATION", DiagnosticCode::Timing),
    ("RAIL_VOLTAGE_MISMATCH", DiagnosticCode::ErcError),
    ("BATT_SAFETY_MISSING", DiagnosticCode::ErcError),
    ("PD_SINK_UNPROTECTED", DiagnosticCode::ErcError),
    ("IR_DROP_EXCEEDED", DiagnosticCode::DrcError),
    ("PDN_IMPEDANCE_EXCEEDED", DiagnosticCode::DrcError),
    ("SPICE_INSTABILITY", DiagnosticCode::Phase),
    ("SPICE_RIPPLE_EXCEEDED", DiagnosticCode::Clipping),
    // §4.3 PCB Signal Integrity & HDI Physics (9)
    ("RETURN_PATH_SPLIT", DiagnosticCode::DrcError),
    ("HOT_LOOP_AREA", DiagnosticCode::DrcError),
    ("DECOUPLING_IMPEDANCE", DiagnosticCode::DrcError),
    ("DIFF_PAIR_SKEW", DiagnosticCode::DrcError),
    ("DIFF_PAIR_UNCOUPLED_LEN", DiagnosticCode::DrcError),
    ("CROSSTALK_RUN", DiagnosticCode::Clearance),
    ("KELVIN_TOPOLOGY", DiagnosticCode::DrcError),
    ("VIA_AMPACITY", DiagnosticCode::DrcError),
    ("HDI_FAB_CAPABILITY", DiagnosticCode::DrcError),
    // §4.4 RF, Antenna & SAR (6)
    ("RF_S11_OUT_OF_BAND", DiagnosticCode::ScaleIntegrity),
    ("RF_EFFICIENCY_LOW", DiagnosticCode::ScaleIntegrity),
    ("RF_ISOLATION_LOW", DiagnosticCode::Clearance),
    ("RF_HARMONIC_DESENSE", DiagnosticCode::Collision),
    ("RF_SAR_LIMIT_EXCEEDED", DiagnosticCode::Clipping),
    ("ANTENNA_KEEPOUT_VIOLATION", DiagnosticCode::Clearance),
    // §4.5 Mechanical, Assembly & Thermal (7)
    ("Z_STACKUP_OVERFLOW", DiagnosticCode::Overflow),
    ("FPC_BEND_RADIUS_VIOLATION", DiagnosticCode::Clearance),
    ("ASSEMBLY_UNREACHABLE", DiagnosticCode::Occlusion),
    ("THERMAL_SKIN_LIMIT", DiagnosticCode::Overflow),
    ("THERMAL_JUNCTION_LIMIT", DiagnosticCode::Overflow),
    ("THERMAL_BATT_CHARGE_LIMIT", DiagnosticCode::Overflow),
    ("ACOUSTIC_FEEDBACK_LEAK", DiagnosticCode::Clearance),
    // §4.6 Hardware Security & Openness (8)
    ("BASEBAND_DMA_EXPOSED", DiagnosticCode::ErcError),
    ("KILLSWITCH_BACKPOWER_PATH", DiagnosticCode::ErcError),
    ("KILLSWITCH_BUS_HANG", DiagnosticCode::ErcError),
    ("ROT_BOOTCHAIN_BROKEN", DiagnosticCode::Unconnected),
    ("DEBUG_PORT_UNFUSED", DiagnosticCode::AssetIntegrity),
    ("SENSITIVE_TRACE_EXPOSED", DiagnosticCode::Clearance),
    ("USB_BADUSB_UNPROTECTED", DiagnosticCode::ErcError),
    ("BLOB_POLICY_VIOLATION", DiagnosticCode::AssetIntegrity),
    // §4.7 Firmware & Pinmux (5)
    ("PINMUX_CONFLICT", DiagnosticCode::Collision),
    ("IO_BANK_VOLTAGE_CONFLICT", DiagnosticCode::ErcError),
    ("BUS_ADDR_COLLISION", DiagnosticCode::Collision),
    ("DTS_NETLIST_DRIFT", DiagnosticCode::Reproducibility),
    ("PRE_SILICON_BOOT_FAIL", DiagnosticCode::Timing),
];

/// Returns `true` when `subcode` matches one of the 52 registered `CONTRACT.md` §4 subcodes.
#[must_use]
pub fn is_registered_subcode(subcode: &str) -> bool {
    registered_code(subcode).is_some()
}

fn registered_code(subcode: &str) -> Option<DiagnosticCode> {
    REGISTERED_SUBCODES
        .iter()
        .find_map(|&(name, code)| (name == subcode).then_some(code))
}

fn collect_subcodes(report: &VerifierReport) -> BTreeSet<String> {
    report
        .errors
        .iter()
        .chain(report.warnings.iter())
        .map(|d| match &d.subcode {
            Some(sub) => sub.clone(),
            None => format!("code:{}", d.code.as_str()),
        })
        .collect()
}

fn compute_delta(prev: Option<&VerifierReport>, current: &VerifierReport) -> DeltaSummary {
    let Some(prev_rep) = prev else {
        return DeltaSummary::default();
    };
    let prev_subs = collect_subcodes(prev_rep);
    let curr_subs = collect_subcodes(current);
    let newly_introduced_subcodes: Vec<String> =
        curr_subs.difference(&prev_subs).cloned().collect();
    let resolved_subcodes: Vec<String> = prev_subs.difference(&curr_subs).cloned().collect();
    DeltaSummary {
        delta_errors: current.summary.errors as i64 - prev_rep.summary.errors as i64,
        delta_warnings: current.summary.warnings as i64 - prev_rep.summary.warnings as i64,
        newly_introduced_subcodes,
        resolved_subcodes,
    }
}

type FindingKey = (String, Option<String>, Option<String>);

#[derive(Default)]
struct DiagDeduper {
    diagnostics: Vec<(usize, Diagnostic)>,
    owners: BTreeMap<FindingKey, (usize, bool)>,
}

impl DiagDeduper {
    fn push(&mut self, source: usize, mut diag: Diagnostic) {
        if diag
            .subcode
            .as_deref()
            .is_some_and(|sub| registered_code(sub) != Some(diag.code))
        {
            diag.subcode = None;
        }
        if diag.subcode.is_some() && diag.target.is_some() {
            let is_error = diag.severity == Severity::Error;
            let owner = self
                .owners
                .entry(Self::key(&diag))
                .or_insert((source, is_error));
            if is_error && !owner.1 {
                *owner = (source, true);
            }
        }
        self.diagnostics.push((source, diag));
    }

    fn key(diag: &Diagnostic) -> FindingKey {
        (
            String::from(diag.code.as_str()),
            diag.subcode.clone(),
            diag.target.clone(),
        )
    }

    fn finish(self) -> Vec<Diagnostic> {
        let mut out: Vec<Diagnostic> = Vec::new();
        let mut exact = BTreeMap::new();
        // The first source at the strongest severity owns the finding. Within that
        // source preserve distinct messages. Findings without a subcode or target
        // deduplicate only when the message matches too.
        for (source, diag) in self.diagnostics {
            let key = Self::key(&diag);
            if self
                .owners
                .get(&key)
                .is_some_and(|&(owner, _)| owner != source)
            {
                continue;
            }
            let index = exact
                .entry((key, diag.message.clone()))
                .or_insert(out.len());
            if *index == out.len() {
                out.push(diag);
            } else if diag.severity == Severity::Error && out[*index].severity != Severity::Error {
                out[*index] = diag;
            }
        }
        out
    }
}

/// Evaluates master rules plus all enabled verifiers without cache reuse.
#[must_use]
pub fn evaluate_orch(bundle: &OrchBundle, strict: bool) -> (VerifierReport, OrchProofGraph) {
    let mut cache = BTreeMap::new();
    evaluate_orch_with_cache(bundle, strict, &mut cache, None)
}

/// Evaluates master rules plus all enabled verifiers using `cache` and optional `prev_report` deltas.
pub fn evaluate_orch_with_cache(
    bundle: &OrchBundle,
    strict: bool,
    cache: &mut BTreeMap<String, CachedVerifierRun>,
    prev_report: Option<&VerifierReport>,
) -> (VerifierReport, OrchProofGraph) {
    let total_start = Instant::now();
    let master = evaluate_master_rules(bundle);
    let only_filter = match parse_only_filter(bundle.only_verifiers.as_deref()) {
        Ok(filter) => filter,
        Err(_) => Some(BTreeSet::new()),
    };

    let mut deduper = DiagDeduper::default();

    for diag in master.diagnostics {
        deduper.push(0, diag);
    }

    let mut verifiers_run = Vec::new();
    let mut verifiers_cached = Vec::new();
    let mut verifiers_skipped = Vec::new();
    let mut verifier_details = Vec::new();

    for (slot, kind) in VerifierKind::ALL.into_iter().enumerate() {
        let source = slot + 1;
        let tool = kind.tool_name();

        if let Some(ref allowed) = only_filter
            && !allowed.contains(&kind)
        {
            verifiers_skipped.push(String::from(tool));
            verifier_details.push(VerifierExecutionEntry {
                verifier: kind,
                tool: String::from(tool),
                status: String::from("skipped"),
                reason: Some(String::from("excluded by only_verifiers filter")),
                fingerprint_sha256: None,
                cached: false,
                errors: 0,
                warnings: 0,
                elapsed_ms: 0,
            });
            continue;
        }

        if let Some(reason) = missing_input_reason(kind, bundle) {
            verifiers_skipped.push(String::from(tool));
            verifier_details.push(VerifierExecutionEntry {
                verifier: kind,
                tool: String::from(tool),
                status: String::from("skipped"),
                reason: Some(String::from(reason)),
                fingerprint_sha256: None,
                cached: false,
                errors: 0,
                warnings: 0,
                elapsed_ms: 0,
            });
            continue;
        }

        let fp = verifier_fingerprint(kind, bundle);
        if !bundle.force_all
            && let Some(cached) = cache.get(tool)
            && cached.fingerprint_sha256 == fp
        {
            for diag in cached
                .report
                .errors
                .iter()
                .chain(cached.report.warnings.iter())
            {
                deduper.push(source, diag.clone());
            }
            verifiers_cached.push(String::from(tool));
            verifier_details.push(VerifierExecutionEntry {
                verifier: kind,
                tool: String::from(tool),
                status: cached.status.clone(),
                reason: Some(String::from("cache hit")),
                fingerprint_sha256: Some(fp),
                cached: true,
                errors: cached.report.summary.errors,
                warnings: cached.report.summary.warnings,
                elapsed_ms: cached.elapsed_ms,
            });
            continue;
        }

        let v_start = Instant::now();
        let (status, maybe_report) = run_single_verifier(kind, bundle);
        let elapsed_ms = v_start.elapsed().as_millis() as u64;

        match maybe_report {
            Some(rep) => {
                let err_cnt = rep.summary.errors;
                let warn_cnt = rep.summary.warnings;
                for diag in rep.errors.iter().chain(rep.warnings.iter()) {
                    deduper.push(source, diag.clone());
                }
                cache.insert(
                    String::from(tool),
                    CachedVerifierRun {
                        verifier: kind,
                        fingerprint_sha256: fp.clone(),
                        report: rep,
                        status: status.clone(),
                        elapsed_ms,
                    },
                );
                verifiers_run.push(String::from(tool));
                verifier_details.push(VerifierExecutionEntry {
                    verifier: kind,
                    tool: String::from(tool),
                    status,
                    reason: None,
                    fingerprint_sha256: Some(fp),
                    cached: false,
                    errors: err_cnt,
                    warnings: warn_cnt,
                    elapsed_ms,
                });
            }
            None => {
                verifiers_skipped.push(String::from(tool));
                verifier_details.push(VerifierExecutionEntry {
                    verifier: kind,
                    tool: String::from(tool),
                    status,
                    reason: Some(String::from(
                        "no external dfm-compliance-mcp report supplied",
                    )),
                    fingerprint_sha256: Some(fp),
                    cached: false,
                    errors: 0,
                    warnings: 0,
                    elapsed_ms,
                });
            }
        }
    }

    // Ingest all external reports uniformly (e.g., pre-computed PCB metrics or third-party audits).
    let mut external_reports_ingested = 0_usize;
    for (idx, ext) in bundle.external_reports.iter().enumerate() {
        external_reports_ingested += 1;
        let source = VerifierKind::ALL.len() + 1 + idx;
        let ext_tool = ext.tool.as_deref().unwrap_or("unknown");
        for diag in ext.errors.iter().chain(ext.warnings.iter()) {
            if let Some(sub) = diag.subcode.as_deref() {
                let issue = match registered_code(sub) {
                    None => Some(format!("unregistered subcode `{sub}`")),
                    Some(expected) if expected != diag.code => Some(format!(
                        "subcode `{sub}` under `{}` (expected `{}`)",
                        diag.code.as_str(),
                        expected.as_str(),
                    )),
                    _ => None,
                };
                if let Some(issue) = issue {
                    let orig_target = diag.target.as_deref().unwrap_or("unspecified");
                    deduper.push(
                        source,
                        Diagnostic {
                            code: DiagnosticCode::EvidenceCompleteness,
                            subcode: None,
                            severity: Severity::Error,
                            target: Some(format!("external_reports[{idx}]")),
                            location: None,
                            message: format!(
                                "External report #{idx} (`{ext_tool}`) carries {issue} for target `{orig_target}`."
                            ),
                            measured: None,
                            limit: None,
                            hint: Some(String::from(
                                "Use the canonical code and subcode pairing from CONTRACT.md §4 or omit `subcode`.",
                            )),
                            suggested_fix: None,
                        },
                    );
                }
            }
            deduper.push(source, diag.clone());
        }
    }

    let elapsed_total_ms = total_start.elapsed().as_millis() as u64;
    let mut report = VerifierReport::from_diagnostics(
        TOOL_NAME,
        strict,
        Some(elapsed_total_ms),
        deduper.finish(),
    );

    let delta = compute_delta(prev_report, &report);

    report
        .metrics
        .insert(String::from("verifiers_run"), json!(verifiers_run.len()));
    report.metrics.insert(
        String::from("verifiers_cached"),
        json!(verifiers_cached.len()),
    );
    report.metrics.insert(
        String::from("verifiers_skipped"),
        json!(verifiers_skipped.len()),
    );
    report
        .metrics
        .insert(String::from("delta_errors"), json!(delta.delta_errors));
    report
        .metrics
        .insert(String::from("delta_warnings"), json!(delta.delta_warnings));
    report.metrics.insert(
        String::from("z_nominal_sum_mm"),
        json!(master.z_nominal_sum_mm),
    );
    report.metrics.insert(
        String::from("z_worst_case_max_mm"),
        json!(master.z_worst_case_max_mm),
    );
    report
        .metrics
        .insert(String::from("z_rss_max_mm"), json!(master.z_rss_max_mm));
    report
        .metrics
        .insert(String::from("mass_total_g"), json!(master.mass_total_g));
    report.metrics.insert(
        String::from("battery_energy_mwh"),
        json!(master.battery_energy_mwh),
    );
    if let Some(bom) = master.bom_est_usd {
        report
            .metrics
            .insert(String::from("bom_est_usd"), json!(bom));
    }

    report
        .facts
        .insert(String::from("verifiers_run"), json!(verifiers_run));
    report
        .facts
        .insert(String::from("verifiers_cached"), json!(verifiers_cached));
    report
        .facts
        .insert(String::from("source_sha256"), json!(master.source_sha256));
    if let Some(sec) = cache.get(VerifierKind::SecArch.tool_name())
        && verifier_details
            .iter()
            .any(|entry| entry.verifier == VerifierKind::SecArch && entry.status == "ran")
    {
        for key in ["blob_disclosures", "allowed_by_tier"] {
            if let Some(fact) = sec.report.facts.get(key) {
                report.facts.insert(String::from(key), fact.clone());
            }
        }
    }
    report.facts.insert(
        String::from("lockfile_status"),
        json!(master.lockfile_status),
    );
    if let Some(ref assets_sha) = master.assets_sha256 {
        report
            .facts
            .insert(String::from("assets_sha256"), json!(assets_sha));
    }

    let proof = OrchProofGraph {
        device_id: bundle.budget.device_id.clone(),
        revision: bundle.budget.revision.clone(),
        source_sha256: master.source_sha256,
        assets_sha256: master.assets_sha256,
        lockfile_status: master.lockfile_status,
        lock_version_checked: master.lock_version_checked,
        z_nominal_sum_mm: master.z_nominal_sum_mm,
        z_worst_case_max_mm: master.z_worst_case_max_mm,
        z_rss_max_mm: master.z_rss_max_mm,
        mass_total_g: master.mass_total_g,
        bom_est_usd: master.bom_est_usd,
        battery_energy_mwh: master.battery_energy_mwh,
        verifiers_run,
        verifiers_cached,
        verifiers_skipped,
        verifier_details,
        external_reports_ingested,
        delta,
    };

    (report, proof)
}
