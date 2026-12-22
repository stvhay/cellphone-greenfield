//! `sec-arch-mcp` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Parser, Subcommand};
use phone_contract::{ComponentTruth, ExitCode, PhoneBudget, serve_stdio};
use sec_arch_mcp::SecArchSession;
use sec_arch_mcp::rules::{
    BootNorMuxSpec, EcProtocolSpec, SecArchExtras, parse_input_json_with_extras,
};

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
        #[arg(long = "boot-nor-mux")]
        boot_nor_mux: Option<PathBuf>,
        #[arg(long = "ec-protocol")]
        ec_protocol: Option<PathBuf>,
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
        #[arg(long = "boot-nor-mux")]
        boot_nor_mux: Option<PathBuf>,
        #[arg(long = "ec-protocol")]
        ec_protocol: Option<PathBuf>,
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
        #[arg(long = "boot-nor-mux")]
        boot_nor_mux: Option<PathBuf>,
        #[arg(long = "ec-protocol")]
        ec_protocol: Option<PathBuf>,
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

fn load_bundle_and_extras(
    input: &str,
    budget_path: Option<&PathBuf>,
    truth_paths: &[PathBuf],
    boot_nor_mux_path: Option<&PathBuf>,
    ec_protocol_path: Option<&PathBuf>,
) -> Result<Result<(String, SecArchExtras), String>, String> {
    let raw = read_input(input)?;
    let mut extras = SecArchExtras::default();
    if let Some(mp) = boot_nor_mux_path {
        let m_raw = std::fs::read_to_string(mp)
            .map_err(|e| format!("failed reading boot_nor_mux `{}`: {e}", mp.display()))?;
        let spec: BootNorMuxSpec = match serde_json::from_str(&m_raw) {
            Ok(s) => s,
            Err(e) => return Ok(Err(format!("invalid BootNorMuxSpec: {e}"))),
        };
        extras.boot_nor_mux = Some(spec);
    }
    if let Some(ep) = ec_protocol_path {
        let e_raw = std::fs::read_to_string(ep)
            .map_err(|e| format!("failed reading ec_protocol `{}`: {e}", ep.display()))?;
        let spec: EcProtocolSpec = match serde_json::from_str(&e_raw) {
            Ok(s) => s,
            Err(e) => return Ok(Err(format!("invalid EcProtocolSpec: {e}"))),
        };
        extras.ec_protocol = Some(spec);
    }

    if budget_path.is_none() && truth_paths.is_empty() {
        return Ok(Ok((raw, extras)));
    }

    let (mut bundle, embedded_extras) = match parse_input_json_with_extras(&raw) {
        Ok(pair) => pair,
        Err(e) => return Ok(Err(e)),
    };
    if extras.boot_nor_mux.is_none() {
        extras.boot_nor_mux = embedded_extras.boot_nor_mux;
    }
    if extras.ec_protocol.is_none() {
        extras.ec_protocol = embedded_extras.ec_protocol;
    }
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
    Ok(Ok((merged, extras)))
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
            boot_nor_mux,
            ec_protocol,
            no_strict,
            out,
            json: _,
        } => {
            let (merged, extras) = match load_bundle_and_extras(
                &input,
                budget.as_ref(),
                &truths,
                boot_nor_mux.as_ref(),
                ec_protocol.as_ref(),
            ) {
                Ok(Ok(pair)) => pair,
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
            let (code, payload) = session.eval_json_with_extras(&merged, &extras, strict);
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
            boot_nor_mux,
            ec_protocol,
            lint,
            target,
            topic,
            json: _,
        } => {
            if let Some(spec) = input {
                let (merged, extras) = match load_bundle_and_extras(
                    &spec,
                    budget.as_ref(),
                    &truths,
                    boot_nor_mux.as_ref(),
                    ec_protocol.as_ref(),
                ) {
                    Ok(Ok(pair)) => pair,
                    Ok(Err(parse_err)) => {
                        println!("{}", serde_json::json!({ "ok": false, "error": parse_err }));
                        return ExitCode::EvalError.into();
                    }
                    Err(io_err) => {
                        eprintln!("error: {io_err}");
                        return ExitCode::CliIoError.into();
                    }
                };
                let _ = session.eval_json_with_extras(&merged, &extras, false);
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
            boot_nor_mux,
            ec_protocol,
            out,
            no_meta,
        } => {
            let (merged, extras) = match load_bundle_and_extras(
                &input,
                budget.as_ref(),
                &truths,
                boot_nor_mux.as_ref(),
                ec_protocol.as_ref(),
            ) {
                Ok(Ok(pair)) => pair,
                Ok(Err(parse_err)) => {
                    println!("{}", serde_json::json!({ "ok": false, "error": parse_err }));
                    return ExitCode::EvalError.into();
                }
                Err(io_err) => {
                    eprintln!("error: {io_err}");
                    return ExitCode::CliIoError.into();
                }
            };
            let (code, _) = session.eval_json_with_extras(&merged, &extras, false);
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
