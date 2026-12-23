//! Stateful copy-on-write evaluation session wrapping `TxStack` and per-verifier cache.

use std::collections::BTreeMap;
use std::path::Path;

use phone_contract::{
    Keepout3D, SCULTA_META_SCHEMA_VERSION, ScultaMeta, TxAction, TxStack, TxStatus, VerifierReport,
    VersionLockEntry, VersionLockFile, is_valid_iso_date, meta::ProducerMeta,
};
use serde_json::{Value, json};

use crate::rules::{OrchBundle, TOOL_NAME, parse_input_json};
use crate::runner::{
    CachedVerifierRun, OrchProofGraph, VerifierKind, evaluate_orch_with_cache, parse_only_filter,
};
use crate::topics::{TOPICS, lookup_topic};

/// Default deterministic lockfile date when `lock_date` is omitted on export.
pub const DEFAULT_LOCK_DATE: &str = "2026-12-20";

/// Immutable snapshot held inside `TxStack`.
#[derive(Debug, Clone, Default)]
pub struct OrchState {
    pub bundle: Option<OrchBundle>,
    pub raw_json: Option<String>,
    pub last_report: Option<VerifierReport>,
    pub last_proof: Option<OrchProofGraph>,
    pub cache: BTreeMap<String, CachedVerifierRun>,
}

/// Stateful `phone-orch` orchestrator session with atomic strict rollback and fingerprint cache.
#[derive(Debug, Clone)]
pub struct OrchSession {
    stack: TxStack<OrchState>,
}

impl Default for OrchSession {
    fn default() -> Self {
        Self::new()
    }
}

impl OrchSession {
    #[must_use]
    pub fn new() -> Self {
        Self {
            stack: TxStack::new(OrchState::default()),
        }
    }

    #[must_use]
    pub fn state(&self) -> &OrchState {
        self.stack.state()
    }

    /// Evaluates JSON payload against CoW state. Returns `(exit_code, json_payload)`.
    ///
    /// When `strict == true`, parse failures (`1`) and Layer 1 errors (`3`) roll state back
    /// atomically (including cache updates) while returning the full report JSON.
    pub fn eval_json(&mut self, raw: &str, strict: bool) -> (u8, Value) {
        let result: Result<(VerifierReport, OrchProofGraph), (u8, Value)> =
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
                if let Err(msg) = parse_only_filter(bundle.only_verifiers.as_deref()) {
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
                let prev_report = state.last_report.clone();
                let (report, proof) = evaluate_orch_with_cache(
                    &bundle,
                    strict,
                    &mut state.cache,
                    prev_report.as_ref(),
                );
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

    /// Read-only inspection over topics, proof graph, target verifier, or latest lint report.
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
                if let Some(kind) = VerifierKind::from_alias(t)
                    && let Some(entry) = proof.verifier_details.iter().find(|e| e.verifier == kind)
                {
                    return serde_json::to_value(entry).unwrap_or(Value::Null);
                }
                if let Some(entry) = proof.verifier_details.iter().find(|e| e.tool == t) {
                    return serde_json::to_value(entry).unwrap_or(Value::Null);
                }
                if t == "delta" {
                    return serde_json::to_value(&proof.delta).unwrap_or(Value::Null);
                }
            }
            if let Some(bundle) = &state.bundle
                && let Some(layer) = bundle.budget.z_stackup.iter().find(|l| l.layer_id == t)
            {
                return serde_json::to_value(layer).unwrap_or(Value::Null);
            }
            return json!({ "error": format!("target `{t}` not found") });
        }

        json!({
            "revision": self.stack.revision(),
            "checkpoints": self.stack.checkpoint_count(),
            "undo_depth": self.stack.undo_depth(),
            "cached_verifiers": state.cache.keys().cloned().collect::<Vec<_>>(),
            "topics": TOPICS,
            "proof": state.last_proof
        })
    }

    /// Executes a CoW transaction action.
    pub fn tx(&mut self, action: TxAction, tag: Option<String>) -> Result<TxStatus, String> {
        self.stack.execute(action, tag).map_err(|e| e.to_string())
    }

    /// Exports report + proof JSON, optional `<out>.sculta-meta.json` v1.0, and optional
    /// `<out>.sculta-lock.json` v1.0.
    pub fn export_to_path(
        &self,
        out_path: &Path,
        emit_meta: bool,
        emit_lock: bool,
    ) -> Result<Value, String> {
        let state = self.stack.state();
        let report = state
            .last_report
            .as_ref()
            .ok_or_else(|| String::from("no evaluation state to export; run `eval` first"))?;
        let proof = state
            .last_proof
            .as_ref()
            .ok_or_else(|| String::from("no proof graph available; run `eval` first"))?;
        let bundle = state
            .bundle
            .as_ref()
            .ok_or_else(|| String::from("no bundle available; run `eval` first"))?;

        let out_str = out_path.display().to_string();
        let meta_path = format!("{out_str}.sculta-meta.json");
        let lock_path = format!("{out_str}.sculta-lock.json");
        let stale_path = format!("{lock_path}.stale");
        if (emit_meta && (out_str.ends_with(".sculta-meta.json") || meta_path == out_str))
            || (emit_lock && (out_str.ends_with(".sculta-lock.json") || lock_path == out_str))
        {
            return Err(format!(
                "refusing to export: output path `{out_str}` collides with sidecar extension"
            ));
        }

        // Pre-validate and serialize every output before creating directories or writing files.
        let mut report_json = report.to_compact_json();
        let stale_lockfile_present = if emit_lock {
            None
        } else {
            let present = Path::new(&lock_path)
                .try_exists()
                .and_then(|active| {
                    if active {
                        Ok(true)
                    } else {
                        Path::new(&stale_path).try_exists()
                    }
                })
                .map_err(|e| format!("failed to check lockfile sidecars for `{out_str}`: {e}"))?;
            report_json["facts"]["stale_lockfile_present"] = json!(present);
            Some(present)
        };
        let payload = json!({
            "report": report_json,
            "proof": proof
        });
        let text = serde_json::to_string_pretty(&payload).map_err(|e| e.to_string())? + "\n";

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
                    .unwrap_or("phone-orch-report.json")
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
                    // Re-exporting a verified legacy entry preserves its finalized digest.
                    let locked_source = lock
                        .versions
                        .get(&proof.lock_version_checked)
                        .filter(|_| proof.lockfile_status == "verified")
                        .map(|entry| entry.source_sha256.clone())
                        .unwrap_or_else(|| proof.source_sha256.clone());
                    lock.record_finalized(
                        &proof.lock_version_checked,
                        VersionLockEntry {
                            date: lock_date,
                            source_sha256: locked_source,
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

        let mut stale_lockfile_removed = false;
        if lockfile_skipped_reason.is_some() {
            // Archive beside the report before writing the draft. A hard link reserves
            // the history path without overwriting an earlier archive.
            match std::fs::hard_link(&lock_path, &stale_path) {
                Ok(()) => {
                    std::fs::remove_file(&lock_path).map_err(|e| {
                        format!("failed to retire lockfile `{lock_path}` after archiving it: {e}")
                    })?;
                    stale_lockfile_removed = true;
                }
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                Err(e) => {
                    return Err(format!(
                        "failed to archive lockfile `{lock_path}` as `{stale_path}`: {e}"
                    ));
                }
            }
        }

        if let Some(parent) = out_path.parent().filter(|p| !p.as_os_str().is_empty()) {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        std::fs::write(out_path, &text).map_err(|e| e.to_string())?;

        let meta_written = if let Some(m_text) = meta_text {
            std::fs::write(&meta_path, m_text).map_err(|e| e.to_string())?;
            Some(meta_path)
        } else {
            None
        };
        let lock_written = if let Some(l_text) = lock_text {
            std::fs::write(&lock_path, l_text).map_err(|e| e.to_string())?;
            Some(lock_path.clone())
        } else {
            None
        };
        let mut result = json!({
            "exported": out_str,
            "sidecar": meta_written,
            "lockfile": lock_written
        });
        if let Some(reason) = lockfile_skipped_reason {
            result["lockfile_skipped_reason"] = json!(reason);
        }
        if stale_lockfile_removed {
            result["stale_lockfile_removed"] = json!(true);
            result["stale_lockfile"] = json!(stale_path);
        }
        if let Some(present) = stale_lockfile_present {
            result["facts"] = json!({ "stale_lockfile_present": present });
        }
        Ok(result)
    }
}
