//! Wire-compatible `sculta-mcp` JSON-RPC 2.0 stdio server, 4-tool budget enforcement,
//! and standardized process exit codes (`0/1/2/3`).

use std::io::{self, BufRead, Write};

use serde::Serialize;
use serde_json::{Value, json};

/// Maximum allowed MCP schema token budget per tool.
pub const MAX_SCHEMA_TOKENS_PER_TOOL: usize = 1000;

/// Mandatory four tools in canonical order.
pub const REQUIRED_TOOLS: [&str; 4] = ["eval", "inspect", "tx", "export"];

/// Standardized exit codes across `sculta-core`-aligned tools.
#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExitCode {
    Success = 0,
    EvalError = 1,
    CliIoError = 2,
    StrictLintFailure = 3,
}

impl ExitCode {
    #[must_use]
    pub const fn code(self) -> u8 {
        self as u8
    }
}

impl From<ExitCode> for std::process::ExitCode {
    fn from(value: ExitCode) -> Self {
        Self::from(value.code())
    }
}

/// JSON Schema definition for one MCP tool.
#[derive(Debug, Clone, Serialize)]
pub struct ToolDef {
    pub name: &'static str,
    pub description: String,
    #[serde(rename = "inputSchema")]
    pub input_schema: Value,
}

/// Conservative schema token estimator (`max(bytes/3, lexical_tokens)`).
#[must_use]
pub fn estimate_schema_tokens(tools: &[ToolDef]) -> usize {
    let serialized = serde_json::to_string(tools).unwrap_or_default();
    let byte_est = serialized.len().div_ceil(3);
    let lexical_est = count_lexical_tokens(&serialized);
    byte_est.max(lexical_est)
}

fn count_lexical_tokens(s: &str) -> usize {
    let mut count = 0_usize;
    let mut in_word = false;
    for ch in s.chars() {
        if ch.is_ascii_alphanumeric() || ch == '_' {
            if !in_word {
                count += 1;
                in_word = true;
            }
        } else {
            in_word = false;
            if !ch.is_whitespace() {
                count += 1;
            }
        }
    }
    count
}

/// Ensures exactly `["eval", "inspect", "tx", "export"]` within `max_total_tokens`.
pub fn validate_tool_suite(tools: &[ToolDef], max_total_tokens: usize) -> Result<usize, String> {
    if tools.len() != REQUIRED_TOOLS.len() {
        return Err(format!(
            "expected exactly {} tools ({REQUIRED_TOOLS:?}), got {}",
            REQUIRED_TOOLS.len(),
            tools.len()
        ));
    }
    for (tool, expected) in tools.iter().zip(REQUIRED_TOOLS.iter()) {
        if tool.name != *expected {
            return Err(format!(
                "expected tool `{expected}` at this position, got `{}`",
                tool.name
            ));
        }
    }
    let tokens = estimate_schema_tokens(tools);
    if tokens > max_total_tokens {
        return Err(format!(
            "MCP tool suite schema uses ~{tokens} tokens, exceeding budget of {max_total_tokens}"
        ));
    }
    Ok(tokens)
}

/// Result returned by a backend MCP tool call.
#[derive(Debug, Clone)]
pub struct ToolCallResult {
    pub is_error: bool,
    pub text: String,
    pub png_blocks: Vec<Vec<u8>>,
}

impl ToolCallResult {
    #[must_use]
    pub fn ok(text: impl Into<String>) -> Self {
        Self {
            is_error: false,
            text: text.into(),
            png_blocks: Vec::new(),
        }
    }

    #[must_use]
    pub fn err(text: impl Into<String>) -> Self {
        Self {
            is_error: true,
            text: text.into(),
            png_blocks: Vec::new(),
        }
    }
}

/// Domain backend driven by the generic JSON-RPC 2.0 stdio MCP server.
pub trait McpBackend {
    fn server_name(&self) -> &str;
    fn server_version(&self) -> &str;
    fn tools(&self) -> Vec<ToolDef>;
    fn call_tool(&mut self, name: &str, args: Value) -> ToolCallResult;
}

/// Dispatches a single JSON-RPC 2.0 request value against `backend`.
pub fn handle_jsonrpc_value<B: McpBackend>(backend: &mut B, req: Value) -> Option<Value> {
    let method = req.get("method").and_then(Value::as_str).unwrap_or("");
    let id = req.get("id").cloned();

    if method == "notifications/initialized" || id.is_none() {
        return None;
    }

    let req_id = id.unwrap_or(Value::Null);
    match method {
        "initialize" => Some(json!({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": { "tools": {} },
                "serverInfo": {
                    "name": backend.server_name(),
                    "version": backend.server_version(),
                }
            }
        })),
        "ping" => Some(json!({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {}
        })),
        "tools/list" => Some(json!({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": { "tools": backend.tools() }
        })),
        "tools/call" => {
            let params = req.get("params").cloned().unwrap_or_else(|| json!({}));
            let Some(name) = params.get("name").and_then(Value::as_str) else {
                return Some(jsonrpc_error(req_id, -32602, "missing tool name"));
            };
            let args = params
                .get("arguments")
                .cloned()
                .unwrap_or_else(|| json!({}));
            let outcome = backend.call_tool(name, args);

            let mut content = vec![json!({
                "type": "text",
                "text": outcome.text,
            })];
            for png in &outcome.png_blocks {
                content.push(json!({
                    "type": "image",
                    "data": base64_encode(png),
                    "mimeType": "image/png",
                }));
            }
            Some(json!({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": content,
                    "isError": outcome.is_error,
                }
            }))
        }
        other => Some(jsonrpc_error(
            req_id,
            -32601,
            &format!("method not found: {other}"),
        )),
    }
}

fn jsonrpc_error(id: Value, code: i32, message: &str) -> Value {
    json!({
        "jsonrpc": "2.0",
        "id": id,
        "error": { "code": code, "message": message }
    })
}

/// Runs a newline-delimited JSON-RPC 2.0 MCP server over stdin/stdout.
pub fn serve_stdio<B: McpBackend>(backend: &mut B) -> io::Result<()> {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());

    for line in stdin.lock().lines() {
        let line = line?;
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let response = match serde_json::from_str::<Value>(trimmed) {
            Ok(req) => handle_jsonrpc_value(backend, req),
            Err(err) => Some(jsonrpc_error(
                Value::Null,
                -32700,
                &format!("parse error: {err}"),
            )),
        };
        if let Some(resp) = response {
            serde_json::to_writer(&mut out, &resp).map_err(io::Error::other)?;
            out.write_all(b"\n")?;
            out.flush()?;
        }
    }
    Ok(())
}

/// Minimal RFC-4648 base64 encoder for inline PNG attachments.
#[must_use]
pub fn base64_encode(bytes: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b0 = u32::from(chunk[0]);
        let b1 = if chunk.len() > 1 {
            u32::from(chunk[1])
        } else {
            0
        };
        let b2 = if chunk.len() > 2 {
            u32::from(chunk[2])
        } else {
            0
        };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((n >> 18) & 0x3f) as usize] as char);
        out.push(TABLE[((n >> 12) & 0x3f) as usize] as char);
        if chunk.len() > 1 {
            out.push(TABLE[((n >> 6) & 0x3f) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(TABLE[(n & 0x3f) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}
