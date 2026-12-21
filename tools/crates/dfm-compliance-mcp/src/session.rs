//! Stateful copy-on-write evaluation session wrapping `TxStack`.

use std::path::{Path, PathBuf};

use phone_contract::{
    Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, TxAction, TxStack, TxStatus, VerifierReport,
    VersionLockEntry, VersionLockFile, is_valid_iso_date, meta::ProducerMeta,
};
use serde_json::{Value, json};

use crate::manifest::build_fab_manifest;
use crate::rules::{
    DfmBundle, DfmProofGraph, TOOL_NAME, evaluate_dfm, parse_input_json, resolve_lock_version,
};
use crate::topics::{TOPICS, lookup_topic};

/// Immutable snapshot held inside `TxStack`.
#[derive(Debug, Clone, Default)]
pub struct DfmState {
    pub bundle: Option<DfmBundle>,
    pub raw_json: Option<String>,
    pub last_report: Option<VerifierReport>,
    pub last_proof: Option<DfmProofGraph>,
}

/// Stateful `dfm-compliance-mcp` verifier session with atomic strict rollback.
#[derive(Debug, Clone)]
pub struct DfmSession {
    stack: TxStack<DfmState>,
}

impl Default for DfmSession {
    fn default() -> Self {
        Self::new()
    }
}

impl DfmSession {
    #[must_use]
    pub fn new() -> Self {
        Self {
            stack: TxStack::new(DfmState::default()),
        }
    }

    #[must_use]
    pub fn state(&self) -> &DfmState {
        self.stack.state()
    }

    /// Evaluates JSON payload against CoW state. Returns `(exit_code, json_payload)`.
    ///
    /// When `strict == true`, parse failures (`1`) and Layer 1 errors (`3`) roll state back atomically.
    pub fn eval_json(&mut self, raw: &str, strict: bool) -> (u8, Value) {
        let result: Result<(VerifierReport, DfmProofGraph), (u8, Value)> =
            self.stack.apply(strict, |state| {
                let bundle = match parse_input_json(raw) {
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
                let (report, proof) = evaluate_dfm(&bundle, strict);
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

    /// Read-only inspection over topics, proof graph, target entity, or latest lint report.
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
                && let Some(entry) = proof.sourcing_audit.iter().find(|p| p.mpn == t)
            {
                return serde_json::to_value(entry).unwrap_or(Value::Null);
            }
            if let Some(bundle) = &state.bundle {
                if let Some(mech) = &bundle.mechanical {
                    if let Some(hole) = mech.mounting_holes.iter().find(|h| h.id == t) {
                        return serde_json::to_value(hole).unwrap_or(Value::Null);
                    }
                    if let Some(datum) = mech.external_datums.iter().find(|d| d.id == t) {
                        return serde_json::to_value(datum).unwrap_or(Value::Null);
                    }
                }
                if let Some(compliance) = &bundle.compliance
                    && let Some(ports) = &compliance.esd_ports
                    && let Some(port) = ports.iter().find(|p| p.port_id == t)
                {
                    return serde_json::to_value(port).unwrap_or(Value::Null);
                }
                if let Some(intent) = &bundle.intent
                    && let Some(inst) = intent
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

    /// Exports the report + proof JSON, deterministic `fab-bundle-manifest.json`,
    /// optional `.sculta-lock.json`, and optional `.sculta-meta.json` v1.0 sidecar.
    pub fn export_to_path(
        &self,
        out_path: &Path,
        emit_meta: bool,
        emit_lock: bool,
    ) -> Result<Value, String> {
        let state = self.stack.state();
        let bundle = state
            .bundle
            .as_ref()
            .ok_or_else(|| String::from("no evaluation state to export; run `eval` first"))?;
        let report = state
            .last_report
            .as_ref()
            .ok_or_else(|| String::from("no evaluation report to export; run `eval` first"))?;
        let proof = state
            .last_proof
            .as_ref()
            .ok_or_else(|| String::from("no proof graph to export; run `eval` first"))?;

        let out_str = out_path.display().to_string();
        let lock_path = format!("{out_str}.sculta-lock.json");
        let sidecar_path = format!("{out_str}.sculta-meta.json");
        if (emit_meta && (out_str.ends_with(".sculta-meta.json") || sidecar_path == out_str))
            || (emit_lock && (out_str.ends_with(".sculta-lock.json") || lock_path == out_str))
        {
            return Err(format!(
                "refusing to export: output path `{out_str}` collides with sidecar extension"
            ));
        }

        // Pre-validate and serialize every output before creating directories or writing files.
        let payload = json!({
            "report": report.to_compact_json(),
            "proof": proof
        });
        let report_text = serde_json::to_string_pretty(&payload).map_err(|e| e.to_string())? + "\n";

        let manifest = build_fab_manifest(bundle);
        let manifest_path = resolve_manifest_path(out_path);
        let manifest_text =
            serde_json::to_string_pretty(&manifest).map_err(|e| e.to_string())? + "\n";

        let meta_text: Option<String> = if emit_meta {
            let keepouts_3d: Vec<Keepout3D> = bundle
                .mechanical
                .as_ref()
                .map(|m| m.keepouts_3d.clone())
                .unwrap_or_default();
            let meta = ScultaMeta {
                schema_version: String::from(SCULTA_META_SCHEMA_VERSION),
                producer: ProducerMeta {
                    tool: String::from(TOOL_NAME),
                    version: String::from(env!("CARGO_PKG_VERSION")),
                    source_sha256: proof.source_sha256.clone(),
                },
                artifact_path: out_path
                    .file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or("dfm-report.json")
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
            Some(meta.to_json_string()?)
        } else {
            None
        };

        let mut lock_text: Option<String> = None;
        let mut lockfile_skipped_reason: Option<&'static str> = None;
        if emit_lock {
            match bundle.lock_status.as_deref() {
                None | Some("draft") => {
                    lockfile_skipped_reason = Some("lock_status is not \"final\"");
                }
                Some("final") => {
                    if report.has_errors() {
                        return Err(String::from(
                            "cannot finalize .sculta-lock.json while L1 errors are present; fix errors or export with --no-lock / lock_status=\"draft\"",
                        ));
                    }
                    let lock_date = bundle
                        .lock_date
                        .as_deref()
                        .filter(|d| is_valid_iso_date(d))
                        .ok_or_else(|| {
                            String::from(
                                "finalized lockfile export requires an explicit valid ISO-8601 lock_date (YYYY-MM-DD)",
                            )
                        })?
                        .to_owned();
                    let mut lock = match &bundle.lockfile {
                        Some(existing) if existing.tool != TOOL_NAME => {
                            return Err(format!(
                                "refusing to finalize foreign lockfile owned by `{}` into `{TOOL_NAME}` lockfile; omit `--lockfile` or pass `--no-lock`",
                                existing.tool
                            ));
                        }
                        Some(existing) => existing.clone(),
                        None => VersionLockFile::new(TOOL_NAME),
                    };
                    let revision = resolve_lock_version(bundle);
                    lock.record_finalized(
                        &revision,
                        VersionLockEntry {
                            date: lock_date,
                            source_sha256: proof.source_sha256.clone(),
                            assets_sha256: proof.assets_sha256.clone(),
                        },
                    )?;
                    lock_text = Some(lock.to_json_string()?);
                }
                Some(other) => {
                    return Err(format!(
                        "unsupported lock_status `{other}`; expected \"draft\" or \"final\""
                    ));
                }
            }
        }

        let parent = out_path.parent().filter(|p| !p.as_os_str().is_empty());
        if let Some(dir) = parent {
            std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        }
        std::fs::write(out_path, &report_text).map_err(|e| e.to_string())?;
        std::fs::write(&manifest_path, &manifest_text).map_err(|e| e.to_string())?;

        let meta_written = if let Some(text) = meta_text {
            std::fs::write(&sidecar_path, text).map_err(|e| e.to_string())?;
            Some(sidecar_path)
        } else {
            None
        };
        let lock_written = if let Some(text) = lock_text {
            std::fs::write(&lock_path, text).map_err(|e| e.to_string())?;
            Some(lock_path.clone())
        } else {
            None
        };
        let mut stale_lockfile_removed = false;
        if lockfile_skipped_reason.is_some() {
            match std::fs::remove_file(&lock_path) {
                Ok(()) => stale_lockfile_removed = true,
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                Err(e) => {
                    return Err(format!(
                        "failed to remove stale lockfile `{lock_path}`: {e}"
                    ));
                }
            }
        }

        let mut result = json!({
            "exported": out_str,
            "manifest": manifest_path.display().to_string(),
            "lockfile": lock_written,
            "sidecar": meta_written
        });
        if let Some(reason) = lockfile_skipped_reason {
            result["lockfile_skipped_reason"] = json!(reason);
        }
        if stale_lockfile_removed {
            result["stale_lockfile_removed"] = json!(true);
        }
        Ok(result)
    }
}

fn resolve_manifest_path(out_path: &Path) -> PathBuf {
    let dir = out_path.parent().unwrap_or_else(|| Path::new(""));
    let file_name = out_path.file_name().and_then(|n| n.to_str()).unwrap_or("");
    let manifest_name = if file_name == "fab-bundle-manifest.json" {
        let stem = out_path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("fab-bundle-manifest");
        format!("{stem}.fab-manifest.json")
    } else {
        String::from("fab-bundle-manifest.json")
    };
    if dir.as_os_str().is_empty() {
        PathBuf::from(manifest_name)
    } else {
        dir.join(manifest_name)
    }
}
