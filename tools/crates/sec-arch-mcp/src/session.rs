//! Stateful copy-on-write evaluation session wrapping `TxStack`.

use std::collections::BTreeMap;
use std::path::Path;

use phone_contract::{
    Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, TxAction, TxStack, TxStatus, VerifierReport,
    meta::ProducerMeta, sha256_hex,
};
use serde_json::{Value, json};

use crate::rules::{
    SecArchBundle, SecArchExtras, SecurityProofGraph, TOOL_NAME, evaluate_security_with_extras,
    parse_input_json_with_extras,
};
use crate::topics::{TOPICS, lookup_topic};

/// Recursively renders a JSON value in deterministic canonical form (sorted object keys, compact).
fn write_canonical_json(val: &Value, out: &mut String) -> Result<(), String> {
    match val {
        Value::Object(map) => {
            let sorted: BTreeMap<&str, &Value> = map.iter().map(|(k, v)| (k.as_str(), v)).collect();
            out.push('{');
            for (idx, (k, v)) in sorted.into_iter().enumerate() {
                if idx > 0 {
                    out.push(',');
                }
                let encoded_k = serde_json::to_string(k).map_err(|e| e.to_string())?;
                out.push_str(&encoded_k);
                out.push(':');
                write_canonical_json(v, out)?;
            }
            out.push('}');
        }
        Value::Array(items) => {
            out.push('[');
            for (idx, item) in items.iter().enumerate() {
                if idx > 0 {
                    out.push(',');
                }
                write_canonical_json(item, out)?;
            }
            out.push(']');
        }
        primitive => {
            let encoded = serde_json::to_string(primitive).map_err(|e| e.to_string())?;
            out.push_str(&encoded);
        }
    }
    Ok(())
}

fn canonical_effective_source_sha256(state: &SecArchState) -> Result<String, String> {
    if state.extras.is_empty() {
        return Ok(state
            .raw_json
            .as_deref()
            .map(|s| sha256_hex(s.as_bytes()))
            .unwrap_or_else(|| sha256_hex(b"")));
    }
    let effective = json!({
        "bundle": state.bundle,
        "extras": state.extras
    });
    let mut canonical = String::new();
    write_canonical_json(&effective, &mut canonical)?;
    Ok(sha256_hex(canonical.as_bytes()))
}

/// Immutable snapshot held inside `TxStack`.
#[derive(Debug, Clone, Default)]
pub struct SecArchState {
    pub bundle: Option<SecArchBundle>,
    pub extras: SecArchExtras,
    pub raw_json: Option<String>,
    pub last_report: Option<VerifierReport>,
    pub last_proof: Option<SecurityProofGraph>,
}

/// Stateful `sec-arch-mcp` verifier session with atomic strict rollback.
#[derive(Debug, Clone)]
pub struct SecArchSession {
    stack: TxStack<SecArchState>,
}

impl Default for SecArchSession {
    fn default() -> Self {
        Self::new()
    }
}

impl SecArchSession {
    #[must_use]
    pub fn new() -> Self {
        Self {
            stack: TxStack::new(SecArchState::default()),
        }
    }

    #[must_use]
    pub fn state(&self) -> &SecArchState {
        self.stack.state()
    }

    /// Evaluates JSON payload against CoW state. Returns `(exit_code, json_payload)`.
    ///
    /// When `strict == true`, parse failures (`1`) and Layer 1 errors (`3`) roll state back atomically.
    pub fn eval_json(&mut self, raw: &str, strict: bool) -> (u8, Value) {
        self.eval_json_with_extras(raw, &SecArchExtras::default(), strict)
    }

    /// Evaluates JSON payload with optional CLI/override [`SecArchExtras`] against CoW state.
    ///
    /// Embedded `boot_nor_mux` / `ec_protocol` keys in `raw` are honored and overridden by any
    /// `Some(...)` fields in `extras_override`. When `strict == true`, parse failures (`1`) and
    /// Layer 1 errors (`3`) roll state back atomically.
    pub fn eval_json_with_extras(
        &mut self,
        raw: &str,
        extras_override: &SecArchExtras,
        strict: bool,
    ) -> (u8, Value) {
        let result: Result<(VerifierReport, SecurityProofGraph), (u8, Value)> =
            self.stack.apply(strict, |state| {
                let (bundle, mut extras) = match parse_input_json_with_extras(raw) {
                    Ok(pair) => pair,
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
                if extras_override.boot_nor_mux.is_some() {
                    extras.boot_nor_mux = extras_override.boot_nor_mux.clone();
                }
                if extras_override.ec_protocol.is_some() {
                    extras.ec_protocol = extras_override.ec_protocol.clone();
                }
                let extras_ref = if extras.is_empty() {
                    None
                } else {
                    Some(&extras)
                };
                let (report, proof) = evaluate_security_with_extras(&bundle, extras_ref, strict);
                state.bundle = Some(bundle);
                state.extras = extras;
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
            if let Some(proof) = &state.last_proof {
                if let Some(sw) = proof.kill_switch_audit.iter().find(|k| k.switch_id == t) {
                    return serde_json::to_value(sw).unwrap_or(Value::Null);
                }
                if let Some(bundle) = &state.bundle
                    && let Some(inst) = bundle
                        .intent
                        .instances
                        .iter()
                        .find(|i| i.hierarchical_id == t || i.refdes == t)
                {
                    return serde_json::to_value(inst).unwrap_or(Value::Null);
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

    /// Exports the latest report (plus proof graph) and optional `.sculta-meta.json` v1.0 sidecar.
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
            let source_sha = canonical_effective_source_sha256(state)?;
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
                    .unwrap_or("sec-arch-report.json")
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
            "sidecar": meta_written
        }))
    }
}
