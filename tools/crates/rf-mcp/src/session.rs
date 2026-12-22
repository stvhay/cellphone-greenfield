//! Stateful copy-on-write evaluation session wrapping `TxStack`.

use std::path::Path;

use phone_contract::{
    Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, TxAction, TxStack, TxStatus, VerifierReport,
    meta::ProducerMeta, sha256_hex,
};
use serde_json::{Value, json};

use crate::openems::run_openems_remote;
use crate::rules::{RfBundle, RfProofGraph, TOOL_NAME, evaluate_rf, parse_input_json};
use crate::topics::{TOPICS, lookup_topic};

/// Immutable snapshot held inside `TxStack`.
#[derive(Debug, Clone, Default)]
pub struct RfState {
    pub bundle: Option<RfBundle>,
    pub raw_json: Option<String>,
    pub last_report: Option<VerifierReport>,
    pub last_proof: Option<RfProofGraph>,
}

/// Stateful `rf-mcp` verifier session with atomic strict rollback.
#[derive(Debug, Clone)]
pub struct RfSession {
    stack: TxStack<RfState>,
}

impl Default for RfSession {
    fn default() -> Self {
        Self::new()
    }
}

impl RfSession {
    #[must_use]
    pub fn new() -> Self {
        Self {
            stack: TxStack::new(RfState::default()),
        }
    }

    #[must_use]
    pub fn state(&self) -> &RfState {
        self.stack.state()
    }

    /// Evaluates JSON payload against CoW state. When `run_openems == true`, invokes remote
    /// `openEMS` + `scikit-rf` on the configured remote Docker host (`CG_SOLVER_HOST`) before
    /// scoring band metrics.
    pub fn eval_json(&mut self, raw: &str, strict: bool, run_openems: bool) -> (u8, Value) {
        let result: Result<(VerifierReport, RfProofGraph), (u8, Value)> =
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
                if run_openems {
                    let cfg = bundle.openems.clone().unwrap_or_default();
                    match run_openems_remote(&bundle, &cfg) {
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
                let (report, proof) = evaluate_rf(&bundle, strict);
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

    /// Read-only inspection over topics, proof graph, or latest lint report.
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
            if let Some(proof) = &state.last_proof
                && let Some(band) = proof.sim_bands.iter().find(|b| b.band_id == t)
            {
                return serde_json::to_value(band).unwrap_or(Value::Null);
            }
            if let Some(bundle) = &state.bundle
                && let Some(chain) = bundle
                    .intent
                    .rf_chains
                    .as_deref()
                    .and_then(|c| c.iter().find(|ch| ch.chain_id == t || ch.antenna_id == t))
            {
                return serde_json::to_value(chain).unwrap_or(Value::Null);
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

    /// Exports report + proof graph JSON, optional `.s1p` Touchstone, and optional `.sculta-meta.json` v1.0.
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

        let mut s1p_written: Option<String> = None;
        if let Some(s1p_text) = state
            .bundle
            .as_ref()
            .and_then(|b| b.sim_results.as_ref())
            .and_then(|s| s.touchstone_s1p.as_deref())
        {
            let s1p_path = format!("{}.s1p", out_path.display());
            std::fs::write(&s1p_path, s1p_text).map_err(|e| e.to_string())?;
            s1p_written = Some(s1p_path);
        }

        let mut meta_written: Option<String> = None;
        if emit_meta {
            let source_sha = state
                .raw_json
                .as_deref()
                .map(|s| sha256_hex(s.as_bytes()))
                .unwrap_or_else(|| sha256_hex(b""));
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
                    .unwrap_or("rf-report.json")
                    .to_string(),
                format: String::from("json"),
                units: String::from("mm"),
                bounds: None,
                semantic_anchors: Default::default(),
                palette_tokens: Default::default(),
                safe_zones: Vec::new(),
                timing_cues: Vec::new(),
                keepouts_3d: Vec::<Keepout3D>::new(),
            };
            let sidecar_path = format!("{}.sculta-meta.json", out_path.display());
            std::fs::write(&sidecar_path, meta.to_json_string()?).map_err(|e| e.to_string())?;
            meta_written = Some(sidecar_path);
        }

        Ok(json!({
            "exported": out_path.display().to_string(),
            "touchstone_s1p": s1p_written,
            "sidecar": meta_written
        }))
    }
}
