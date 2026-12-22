//! Stateful copy-on-write evaluation session wrapping `TxStack`.

use std::path::Path;

use phone_contract::meta::ProducerMeta;
use phone_contract::{
    Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, TxAction, TxStack, TxStatus, VerifierReport,
    sha256_hex,
};
use serde_json::{Value, json};

use crate::elmer::run_elmer_remote;
use crate::rules::{
    TOOL_NAME, ThermalMecBundle, ThermalMecProofGraph, evaluate_thermal_mec, parse_input_json,
};
use crate::topics::{TOPICS, lookup_topic};

/// Immutable snapshot held inside `TxStack`.
#[derive(Debug, Clone, Default)]
pub struct ThermalMecState {
    pub bundle: Option<ThermalMecBundle>,
    pub raw_json: Option<String>,
    pub last_report: Option<VerifierReport>,
    pub last_proof: Option<ThermalMecProofGraph>,
}

/// Stateful `thermal-mec-mcp` verifier session with atomic strict rollback.
#[derive(Debug, Clone)]
pub struct ThermalMecSession {
    stack: TxStack<ThermalMecState>,
}

impl Default for ThermalMecSession {
    fn default() -> Self {
        Self::new()
    }
}

impl ThermalMecSession {
    #[must_use]
    pub fn new() -> Self {
        Self {
            stack: TxStack::new(ThermalMecState::default()),
        }
    }

    #[must_use]
    pub fn state(&self) -> &ThermalMecState {
        self.stack.state()
    }

    /// Evaluates JSON payload against CoW state. When `run_elmer == true`, invokes remote
    /// `gmsh` + `ElmerSolver` (+ optional `ccx`) on the configured remote Docker host
    /// (`CG_SOLVER_HOST`) before checking thermal limits.
    pub fn eval_json(&mut self, raw: &str, strict: bool, run_elmer: bool) -> (u8, Value) {
        let result: Result<(VerifierReport, ThermalMecProofGraph), (u8, Value)> =
            self.stack.apply(strict, |state| {
                let mut bundle = match parse_input_json(raw) {
                    Ok(b) => b,
                    Err(msg) => {
                        return Err((
                            1_u8,
                            json!({
                                "ok": false,
                                "strict_failed": strict,
                                "tool": TOOL_NAME,
                                "error": msg
                            }),
                        ));
                    }
                };
                if run_elmer {
                    let cfg = bundle.elmer.clone().unwrap_or_default();
                    match run_elmer_remote(&bundle, &cfg) {
                        Ok(sim) => {
                            bundle.sim_results = Some(sim);
                        }
                        Err(err) => {
                            return Err((
                                1_u8,
                                json!({
                                    "ok": false,
                                    "strict_failed": strict,
                                    "tool": TOOL_NAME,
                                    "error": err
                                }),
                            ));
                        }
                    }
                }
                let (report, proof) = evaluate_thermal_mec(&bundle, strict);
                state.bundle = Some(bundle);
                state.raw_json = Some(raw.to_string());
                state.last_report = Some(report.clone());
                state.last_proof = Some(proof.clone());
                if strict && report.has_errors() {
                    Err((3_u8, report.to_compact_json()))
                } else {
                    Ok((report, proof))
                }
            });

        match result {
            Ok((report, _proof)) => {
                let code = if report.has_errors() { 3 } else { 0 };
                (code, report.to_compact_json())
            }
            Err((code, payload)) => (code, payload),
        }
    }

    /// Read-only inspection over topics, proof graph, target element, or latest lint report.
    #[must_use]
    pub fn inspect(&self, topic: Option<&str>, target: Option<&str>, lint: bool) -> Value {
        if let Some(topic_name) = topic {
            return match lookup_topic(topic_name) {
                Some(text) => json!({ "topic": topic_name, "content": text }),
                None => {
                    json!({ "error": format!("unknown topic `{topic_name}`"), "available": TOPICS })
                }
            };
        }

        let state = self.stack.state();
        if lint {
            return match &state.last_report {
                Some(report) => report.to_compact_json(),
                None => json!({ "error": "no evaluation run yet; call `eval` first" }),
            };
        }

        if let Some(t) = target {
            if t == "stackup"
                && let Some(proof) = &state.last_proof
                && let Some(st) = &proof.stackup
            {
                return serde_json::to_value(st).unwrap_or(Value::Null);
            }
            if t == "thermal"
                && let Some(proof) = &state.last_proof
                && let Some(th) = &proof.thermal
            {
                return serde_json::to_value(th).unwrap_or(Value::Null);
            }
            if let Some(bundle) = &state.bundle {
                if let Some(mech) = &bundle.mechanical {
                    if let Some(fpc) = mech
                        .fpc_routes
                        .as_deref()
                        .and_then(|r| r.iter().find(|f| f.id == t))
                    {
                        return serde_json::to_value(fpc).unwrap_or(Value::Null);
                    }
                    if let Some(step) = mech
                        .assembly_sequence
                        .as_deref()
                        .and_then(|s| s.iter().find(|a| a.part_id == t))
                    {
                        return serde_json::to_value(step).unwrap_or(Value::Null);
                    }
                    if let Some(datum) = mech.external_datums.iter().find(|d| d.id == t) {
                        return serde_json::to_value(datum).unwrap_or(Value::Null);
                    }
                }
                if let Some(budget) = &bundle.budget
                    && let Some(layer) = budget.z_stackup.iter().find(|l| l.layer_id == t)
                {
                    return serde_json::to_value(layer).unwrap_or(Value::Null);
                }
            }
            return json!({ "error": format!("target `{t}` not found") });
        }

        json!({
            "revision": self.stack.revision(),
            "checkpoints": self.stack.checkpoint_count(),
            "undo_depth": self.stack.undo_depth(),
            "topics": TOPICS,
            "proof": state.last_proof
        })
    }

    /// Executes a CoW transaction action.
    pub fn tx(&mut self, action: TxAction, tag: Option<String>) -> Result<TxStatus, String> {
        self.stack.execute(action, tag).map_err(|e| e.to_string())
    }

    /// Exports report + proof graph JSON and optional `.sculta-meta.json` v1.0 sidecar.
    pub fn export_to_path(&self, out_path: &Path, emit_meta: bool) -> Result<Value, String> {
        let state = self.stack.state();
        let report = state
            .last_report
            .as_ref()
            .ok_or_else(|| String::from("no evaluation state to export; run `eval` first"))?;
        let proof = state.last_proof.as_ref();
        let payload = json!({
            "report": report.to_compact_json(),
            "proof": proof
        });
        let text = serde_json::to_string_pretty(&payload).map_err(|e| e.to_string())? + "\n";
        if let Some(parent) = out_path.parent().filter(|p| !p.as_os_str().is_empty()) {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        std::fs::write(out_path, &text).map_err(|e| e.to_string())?;

        let mut meta_written: Option<String> = None;
        if emit_meta {
            let source_sha = state
                .raw_json
                .as_deref()
                .map(|s| sha256_hex(s.as_bytes()))
                .unwrap_or_else(|| sha256_hex(b""));
            let keepouts_3d = state
                .bundle
                .as_ref()
                .and_then(|b| b.mechanical.as_ref())
                .map(|m| {
                    m.keepouts_3d
                        .iter()
                        .map(|k| Keepout3D {
                            refdes: k.refdes.clone(),
                            bbox_mm: k.bbox_mm,
                            layer: k.layer.clone(),
                        })
                        .collect::<Vec<_>>()
                })
                .unwrap_or_default();
            let meta = ScultaMeta {
                schema_version: String::from(SCULTA_META_SCHEMA_VERSION),
                producer: ProducerMeta {
                    tool: String::from(TOOL_NAME),
                    version: String::from(env!("CARGO_PKG_VERSION")),
                    source_sha256: source_sha,
                },
                artifact_path: out_path
                    .file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or("thermal-mec-report.json")
                    .to_string(),
                format: String::from("json"),
                units: String::from("mm"),
                bounds: None,
                semantic_anchors: Default::default(),
                palette_tokens: Default::default(),
                safe_zones: Vec::new(),
                timing_cues: Vec::new(),
                keepouts_3d,
            };
            let sidecar_path = format!("{}.sculta-meta.json", out_path.display());
            std::fs::write(&sidecar_path, meta.to_json_string()?).map_err(|e| e.to_string())?;
            meta_written = Some(sidecar_path);
        }

        Ok(json!({
            "exported": out_path.display().to_string(),
            "sidecar": meta_written
        }))
    }
}
