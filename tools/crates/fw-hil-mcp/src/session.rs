//! Stateful copy-on-write evaluation session wrapping `TxStack`.

use std::path::Path;

use phone_contract::meta::ProducerMeta;
use phone_contract::{
    Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, TxAction, TxStack, TxStatus, VerifierReport,
    sha256_hex,
};
use serde_json::{Value, json};

use crate::codegen::{GeneratedArtifacts, generate_artifacts};
use crate::hil::run_hil_remote;
use crate::rules::{FwHilBundle, FwHilProofGraph, TOOL_NAME, evaluate_fw_hil, parse_input_json};
use crate::topics::{TOPICS, lookup_topic};

/// Immutable snapshot held inside `TxStack`.
#[derive(Debug, Clone, Default)]
pub struct FwHilState {
    pub bundle: Option<FwHilBundle>,
    pub raw_json: Option<String>,
    pub last_report: Option<VerifierReport>,
    pub last_proof: Option<FwHilProofGraph>,
    pub last_artifacts: Option<GeneratedArtifacts>,
}

/// Stateful `fw-hil-mcp` verifier session with atomic strict rollback.
#[derive(Debug, Clone)]
pub struct FwHilSession {
    stack: TxStack<FwHilState>,
}

impl Default for FwHilSession {
    fn default() -> Self {
        Self::new()
    }
}

impl FwHilSession {
    #[must_use]
    pub fn new() -> Self {
        Self {
            stack: TxStack::new(FwHilState::default()),
        }
    }

    #[must_use]
    pub fn state(&self) -> &FwHilState {
        self.stack.state()
    }

    /// Evaluates JSON payload against CoW state. When `run_hil == true`, invokes remote
    /// `dtc + qemu-system-aarch64 + Renode` on the configured remote Docker host (`CG_SOLVER_HOST`)
    /// before scoring rules.
    pub fn eval_json(&mut self, raw: &str, strict: bool, run_hil: bool) -> (u8, Value) {
        let result: Result<(VerifierReport, FwHilProofGraph), (u8, Value)> =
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
                if run_hil {
                    let pre_artifacts = generate_artifacts(&bundle.intent);
                    let cfg = bundle.hil.clone().unwrap_or_default();
                    match run_hil_remote(&pre_artifacts.dts, &bundle.intent.source_sha256, &cfg) {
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
                let (report, proof, artifacts) = evaluate_fw_hil(&bundle, strict);
                state.bundle = Some(bundle);
                state.raw_json = Some(raw.to_string());
                state.last_report = Some(report.clone());
                state.last_proof = Some(proof.clone());
                state.last_artifacts = Some(artifacts);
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

    /// Read-only inspection over topics, proof graph, pinmux/rail target, or latest lint report.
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
            if let Some(bundle) = &state.bundle {
                if let Some(pin) = bundle
                    .intent
                    .pinmux_assignments
                    .iter()
                    .find(|p| p.pad_id == t || p.signal == t || p.peripheral == t)
                {
                    return serde_json::to_value(pin).unwrap_or(Value::Null);
                }
                if let Some(rail) = bundle.intent.power_rails.iter().find(|r| r.rail_id == t) {
                    return serde_json::to_value(rail).unwrap_or(Value::Null);
                }
                if let Some(sw) = bundle
                    .intent
                    .kill_switches
                    .iter()
                    .find(|s| s.switch_id == t)
                {
                    return serde_json::to_value(sw).unwrap_or(Value::Null);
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

    /// Exports report + proof JSON, generated `.dts`, `ec-zephyr.overlay`, and optional
    /// `.sculta-meta.json` v1.0 sidecar.
    pub fn export_to_path(&self, out_path: &Path, emit_meta: bool) -> Result<Value, String> {
        let state = self.stack.state();
        let report = state
            .last_report
            .as_ref()
            .ok_or_else(|| String::from("no evaluation state to export; run `eval` first"))?;
        let artifacts = state
            .last_artifacts
            .as_ref()
            .ok_or_else(|| String::from("no generated artifacts to export; run `eval` first"))?;
        let proof = state.last_proof.as_ref();

        let payload = json!({
            "report": report.to_compact_json(),
            "proof": proof,
            "dts_sha256": artifacts.dts_sha256,
            "ec_overlay_sha256": artifacts.ec_overlay_sha256,
        });
        let text = serde_json::to_string_pretty(&payload).map_err(|e| e.to_string())? + "\n";

        let parent = out_path.parent().filter(|p| !p.as_os_str().is_empty());
        if let Some(dir) = parent {
            std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        }
        std::fs::write(out_path, &text).map_err(|e| e.to_string())?;

        let dts_path = if out_path.extension().and_then(|e| e.to_str()) == Some("dts") {
            out_path.with_extension("generated.dts")
        } else {
            out_path.with_extension("dts")
        };
        std::fs::write(&dts_path, &artifacts.dts).map_err(|e| e.to_string())?;

        let overlay_path = match parent {
            Some(dir) => dir.join("ec-zephyr.overlay"),
            None => Path::new("ec-zephyr.overlay").to_path_buf(),
        };
        std::fs::write(&overlay_path, &artifacts.ec_overlay).map_err(|e| e.to_string())?;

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
                    .unwrap_or("fw-hil-report.json")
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
            "dts": dts_path.display().to_string(),
            "dts_sha256": artifacts.dts_sha256,
            "ec_overlay": overlay_path.display().to_string(),
            "ec_overlay_sha256": artifacts.ec_overlay_sha256,
            "sidecar": meta_written
        }))
    }
}
