//! 4-verb MCP server adapter for `fw-hil-mcp` (`< 1,000` schema tokens total).

use std::path::Path;

use phone_contract::{McpBackend, ToolCallResult, ToolDef, TxAction};
use serde_json::{Value, json};

use crate::rules::TOOL_NAME;
use crate::session::FwHilSession;

/// Returns the exact 4 MCP tool definitions (`eval`, `inspect`, `tx`, `export`).
#[must_use]
pub fn fw_hil_tools() -> Vec<ToolDef> {
    vec![
        ToolDef {
            name: "eval",
            description: String::from(
                "Verify pinmux, IO bank voltage, bus addresses, DTS drift, and optional remote dtc/QEMU/Renode HIL.",
            ),
            input_schema: json!({
                "type": "object",
                "required": ["code"],
                "properties": {
                    "code": { "type": "string", "description": "JSON ElectricalIntent or FwHilBundle" },
                    "strict": { "type": "boolean", "default": true },
                    "run_hil": { "type": "boolean", "default": false }
                }
            }),
        },
        ToolDef {
            name: "inspect",
            description: String::from(
                "Read firmware proof graph, lint report, pad/rail/switch target, or lazy topic.",
            ),
            input_schema: json!({
                "type": "object",
                "properties": {
                    "lint": { "type": "boolean" },
                    "target": { "type": "string" },
                    "topic": { "type": "string", "enum": ["rules", "hil", "input_schema", "codegen"] }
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
                "Write report JSON, board .dts, ec-zephyr.overlay, and .sculta-meta.json v1.0.",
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

impl McpBackend for FwHilSession {
    fn server_name(&self) -> &str {
        TOOL_NAME
    }

    fn server_version(&self) -> &str {
        env!("CARGO_PKG_VERSION")
    }

    fn tools(&self) -> Vec<ToolDef> {
        fw_hil_tools()
    }

    fn call_tool(&mut self, name: &str, args: Value) -> ToolCallResult {
        match name {
            "eval" => {
                let Some(code) = args.get("code").and_then(Value::as_str) else {
                    return ToolCallResult::err("missing string argument `code`");
                };
                let strict = args.get("strict").and_then(Value::as_bool).unwrap_or(true);
                let run_hil = args
                    .get("run_hil")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                let (exit_code, payload) = self.eval_json(code, strict, run_hil);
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
