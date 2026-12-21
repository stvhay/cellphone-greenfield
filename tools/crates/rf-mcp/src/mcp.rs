//! 4-verb MCP server adapter for `rf-mcp` (`< 1,000` schema tokens total).

use std::path::Path;

use phone_contract::{McpBackend, ToolCallResult, ToolDef, TxAction};
use serde_json::{Value, json};

use crate::rules::TOOL_NAME;
use crate::session::RfSession;

/// Returns the exact 4 MCP tool definitions (`eval`, `inspect`, `tx`, `export`).
#[must_use]
pub fn rf_tools() -> Vec<ToolDef> {
    vec![
        ToolDef {
            name: "eval",
            description: String::from(
                "Check RF keepouts, harmonic desense, and optional remote openEMS/scikit-rf simulation.",
            ),
            input_schema: json!({
                "type": "object",
                "required": ["code"],
                "properties": {
                    "code": { "type": "string", "description": "JSON ElectricalIntent or RfBundle" },
                    "strict": { "type": "boolean", "default": true },
                    "run_openems": { "type": "boolean", "default": false }
                }
            }),
        },
        ToolDef {
            name: "inspect",
            description: String::from(
                "Read RF proof graph, lint report, band/chain target, or lazy reference topic.",
            ),
            input_schema: json!({
                "type": "object",
                "properties": {
                    "lint": { "type": "boolean" },
                    "target": { "type": "string" },
                    "topic": { "type": "string", "enum": ["rules", "openems", "input_schema", "matching"] }
                }
            }),
        },
        ToolDef {
            name: "tx",
            description: String::from("Manage CoW state snapshots."),
            input_schema: json!({
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": { "type": "string", "enum": ["checkpoint", "rollback", "undo", "reset"] },
                    "tag": { "type": "string" }
                }
            }),
        },
        ToolDef {
            name: "export",
            description: String::from(
                "Write RF report JSON, optional Touchstone .s1p, and .sculta-meta.json v1.0.",
            ),
            input_schema: json!({
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": { "type": "string" },
                    "emit_meta": { "type": "boolean", "default": true }
                }
            }),
        },
    ]
}

impl McpBackend for RfSession {
    fn server_name(&self) -> &str {
        TOOL_NAME
    }

    fn server_version(&self) -> &str {
        env!("CARGO_PKG_VERSION")
    }

    fn tools(&self) -> Vec<ToolDef> {
        rf_tools()
    }

    fn call_tool(&mut self, name: &str, args: Value) -> ToolCallResult {
        match name {
            "eval" => {
                let Some(code) = args.get("code").and_then(Value::as_str) else {
                    return ToolCallResult::err("missing string argument `code`");
                };
                let strict = args.get("strict").and_then(Value::as_bool).unwrap_or(true);
                let run_openems = args
                    .get("run_openems")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                let (exit_code, payload) = self.eval_json(code, strict, run_openems);
                let text = serde_json::to_string(&payload).unwrap_or_default();
                if exit_code == 0 {
                    ToolCallResult::ok(text)
                } else {
                    ToolCallResult::err(text)
                }
            }
            "inspect" => {
                let lint = args.get("lint").and_then(Value::as_bool).unwrap_or(false);
                let target = args.get("target").and_then(Value::as_str);
                let topic = args.get("topic").and_then(Value::as_str);
                let payload = self.inspect(topic, target, lint);
                ToolCallResult::ok(serde_json::to_string(&payload).unwrap_or_default())
            }
            "tx" => {
                let Some(act_val) = args.get("action").cloned() else {
                    return ToolCallResult::err("missing argument `action`");
                };
                let action: TxAction = match serde_json::from_value(act_val) {
                    Ok(a) => a,
                    Err(e) => return ToolCallResult::err(format!("invalid tx action: {e}")),
                };
                let tag = args.get("tag").and_then(Value::as_str).map(String::from);
                match self.tx(action, tag) {
                    Ok(status) => {
                        ToolCallResult::ok(serde_json::to_string(&status).unwrap_or_default())
                    }
                    Err(e) => ToolCallResult::err(e),
                }
            }
            "export" => {
                let Some(path_str) = args.get("path").and_then(Value::as_str) else {
                    return ToolCallResult::err("missing string argument `path`");
                };
                let emit_meta = args
                    .get("emit_meta")
                    .and_then(Value::as_bool)
                    .unwrap_or(true);
                match self.export_to_path(Path::new(path_str), emit_meta) {
                    Ok(res) => ToolCallResult::ok(serde_json::to_string(&res).unwrap_or_default()),
                    Err(e) => ToolCallResult::err(e),
                }
            }
            other => ToolCallResult::err(format!("unknown tool `{other}`")),
        }
    }
}
