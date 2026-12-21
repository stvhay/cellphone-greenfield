//! `sec-arch-mcp` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Parser, Subcommand};
use phone_contract::{ComponentTruth, ExitCode, PhoneBudget, serve_stdio};
use sec_arch_mcp::{SecArchBundle, SecArchSession, parse_input_json};

#[derive(Debug, Parser)]
#[command(
    name = "sec-arch-mcp",
    about = "Deterministic hardware-security architecture verifier."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Evaluate security invariants over an ElectricalIntent or SecArchBundle JSON file (`-` for stdin).
    Eval {
        input: String,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        no_strict: bool,
        #[arg(long)]
        out: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Inspect proof graph, lint report, target entity, or lazy topic reference.
    Inspect {
        input: Option<String>,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        lint: bool,
        #[arg(long)]
        target: Option<String>,
        #[arg(long)]
        topic: Option<String>,
        #[arg(long)]
        json: bool,
    },
    /// Export report + proof graph JSON and optional `.sculta-meta.json` v1.0 sidecar.
    Export {
        input: String,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        out: PathBuf,
        #[arg(long)]
        no_meta: bool,
    },
    /// Run the 4-verb JSON-RPC 2.0 MCP server over stdio.
    Mcp {
        #[arg(long, default_value_t = true)]
        stdio: bool,
    },
}

fn read_input(spec: &str) -> Result<String, String> {
    if spec == "-" {
        let mut buf = String::new();
        io::stdin()
            .read_to_string(&mut buf)
            .map_err(|e| format!("failed reading stdin: {e}"))?;
        Ok(buf)
    } else {
        std::fs::read_to_string(spec).map_err(|e| format!("failed reading `{spec}`: {e}"))
    }
}

fn load_bundle_json(
    input: &str,
    budget_path: Option<&PathBuf>,
    truth_paths: &[PathBuf],
) -> Result<Result<String, String>, String> {
    let raw = read_input(input)?;
    if budget_path.is_none() && truth_paths.is_empty() {
        return Ok(Ok(raw));
    }
    let mut bundle: SecArchBundle = match parse_input_json(&raw) {
        Ok(b) => b,
        Err(e) => return Ok(Err(e)),
    };
    if let Some(bp) = budget_path {
        let b_raw = std::fs::read_to_string(bp)
            .map_err(|e| format!("failed reading budget `{}`: {e}", bp.display()))?;
        let budget: PhoneBudget = match serde_json::from_str(&b_raw) {
            Ok(b) => b,
            Err(e) => return Ok(Err(format!("invalid PhoneBudget: {e}"))),
        };
        bundle.policy = Some(budget.security_policy);
    }
    for tp in truth_paths {
        let t_raw = std::fs::read_to_string(tp)
            .map_err(|e| format!("failed reading truth `{}`: {e}", tp.display()))?;
        let truth: ComponentTruth = match serde_json::from_str(&t_raw) {
            Ok(t) => t,
            Err(e) => {
                return Ok(Err(format!(
                    "invalid ComponentTruth `{}`: {e}",
                    tp.display()
                )));
            }
        };
        bundle.component_truths.push(truth);
    }
    let merged = serde_json::to_string(&bundle).map_err(|e| e.to_string())?;
    Ok(Ok(merged))
}

fn main() -> StdExitCode {
    let cli = match Cli::try_parse() {
        Ok(c) => c,
        Err(err) => {
            let _ = err.print();
            return if err.exit_code() == 0 {
                ExitCode::Success.into()
            } else {
                ExitCode::CliIoError.into()
            };
        }
    };

    let mut session = SecArchSession::new();
    match cli.command {
        Command::Eval {
            input,
            budget,
            truths,
            no_strict,
            out,
            json: _,
        } => {
            let merged = match load_bundle_json(&input, budget.as_ref(), &truths) {
                Ok(Ok(s)) => s,
                Ok(Err(parse_err)) => {
                    println!("{}", serde_json::json!({ "ok": false, "error": parse_err }));
                    return ExitCode::EvalError.into();
                }
                Err(io_err) => {
                    eprintln!("error: {io_err}");
                    return ExitCode::CliIoError.into();
                }
            };
            let strict = !no_strict;
            let (code, payload) = session.eval_json(&merged, strict);
            let rendered = serde_json::to_string_pretty(&payload).unwrap_or_default();
            if let Some(out_path) = out
                && let Err(e) = std::fs::write(&out_path, format!("{rendered}\n"))
            {
                eprintln!("error: failed writing `{}`: {e}", out_path.display());
                return ExitCode::CliIoError.into();
            }
            println!("{rendered}");
            match code {
                0 => ExitCode::Success.into(),
                1 => ExitCode::EvalError.into(),
                _ => ExitCode::StrictLintFailure.into(),
            }
        }
        Command::Inspect {
            input,
            budget,
            truths,
            lint,
            target,
            topic,
            json: _,
        } => {
            if let Some(spec) = input {
                let merged = match load_bundle_json(&spec, budget.as_ref(), &truths) {
                    Ok(Ok(s)) => s,
                    Ok(Err(parse_err)) => {
                        println!("{}", serde_json::json!({ "ok": false, "error": parse_err }));
                        return ExitCode::EvalError.into();
                    }
                    Err(io_err) => {
                        eprintln!("error: {io_err}");
                        return ExitCode::CliIoError.into();
                    }
                };
                let _ = session.eval_json(&merged, false);
            }
            let payload = session.inspect(topic.as_deref(), target.as_deref(), lint);
            println!(
                "{}",
                serde_json::to_string_pretty(&payload).unwrap_or_default()
            );
            if payload.get("error").is_some() {
                ExitCode::CliIoError.into()
            } else {
                ExitCode::Success.into()
            }
        }
        Command::Export {
            input,
            budget,
            truths,
            out,
            no_meta,
        } => {
            let merged = match load_bundle_json(&input, budget.as_ref(), &truths) {
                Ok(Ok(s)) => s,
                Ok(Err(parse_err)) => {
                    println!("{}", serde_json::json!({ "ok": false, "error": parse_err }));
                    return ExitCode::EvalError.into();
                }
                Err(io_err) => {
                    eprintln!("error: {io_err}");
                    return ExitCode::CliIoError.into();
                }
            };
            let (code, _) = session.eval_json(&merged, false);
            if code == 1 {
                return ExitCode::EvalError.into();
            }
            match session.export_to_path(&out, !no_meta) {
                Ok(res) => {
                    println!("{}", serde_json::to_string_pretty(&res).unwrap_or_default());
                    ExitCode::Success.into()
                }
                Err(e) => {
                    eprintln!("error: {e}");
                    ExitCode::CliIoError.into()
                }
            }
        }
        Command::Mcp { stdio: _ } => {
            if let Err(e) = serve_stdio(&mut session) {
                eprintln!("error: MCP stdio failed: {e}");
                return ExitCode::CliIoError.into();
            }
            ExitCode::Success.into()
        }
    }
}
