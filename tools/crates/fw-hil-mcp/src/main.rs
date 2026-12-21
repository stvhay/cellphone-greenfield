//! `fw-hil-mcp` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Parser, Subcommand};
use fw_hil_mcp::{FwHilBundle, FwHilSession, FwHilSimResult, parse_input_json};
use phone_contract::{ComponentTruth, ExitCode, serve_stdio};

#[derive(Debug, Parser)]
#[command(
    name = "fw-hil-mcp",
    about = "Deterministic pinmux, IO bank voltage, bus address, DTS/EC codegen, and dtc/QEMU/Renode HIL verifier."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Evaluate firmware/pinmux/DTS/HIL invariants over an ElectricalIntent or FwHilBundle (`-` for stdin).
    Eval {
        input: String,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        dts: Option<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        #[arg(long)]
        run_hil: bool,
        #[arg(long)]
        no_strict: bool,
        #[arg(long)]
        out: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Inspect proof graph, lint report, pad/rail/switch target, or lazy reference topic.
    Inspect {
        input: Option<String>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        dts: Option<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        #[arg(long)]
        run_hil: bool,
        #[arg(long)]
        lint: bool,
        #[arg(long)]
        target: Option<String>,
        #[arg(long)]
        topic: Option<String>,
        #[arg(long)]
        json: bool,
    },
    /// Export report JSON, board `.dts`, `ec-zephyr.overlay`, and `.sculta-meta.json` v1.0 sidecar.
    Export {
        input: String,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        dts: Option<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        #[arg(long)]
        run_hil: bool,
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
    truth_paths: &[PathBuf],
    dts_path: Option<&PathBuf>,
    sim_path: Option<&PathBuf>,
) -> Result<Result<String, String>, String> {
    let raw = read_input(input)?;
    if truth_paths.is_empty() && dts_path.is_none() && sim_path.is_none() {
        return Ok(Ok(raw));
    }
    let mut bundle: FwHilBundle = match parse_input_json(&raw) {
        Ok(b) => b,
        Err(e) => return Ok(Err(e)),
    };
    for tp in truth_paths {
        let t_raw = std::fs::read_to_string(tp)
            .map_err(|e| format!("failed reading ComponentTruth `{}`: {e}", tp.display()))?;
        let truth: ComponentTruth = match serde_json::from_str(&t_raw) {
            Ok(t) => t,
            Err(e) => return Ok(Err(format!("invalid ComponentTruth: {e}"))),
        };
        bundle.truths.push(truth);
    }
    if let Some(dp) = dts_path {
        let d_raw = std::fs::read_to_string(dp)
            .map_err(|e| format!("failed reading DTS `{}`: {e}", dp.display()))?;
        bundle.existing_dts = Some(d_raw);
    }
    if let Some(sp) = sim_path {
        let s_raw = std::fs::read_to_string(sp)
            .map_err(|e| format!("failed reading HIL sim results `{}`: {e}", sp.display()))?;
        let sim: FwHilSimResult = match serde_json::from_str(&s_raw) {
            Ok(s) => s,
            Err(e) => return Ok(Err(format!("invalid FwHilSimResult: {e}"))),
        };
        bundle.sim_results = Some(sim);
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

    let mut session = FwHilSession::new();
    match cli.command {
        Command::Eval {
            input,
            truths,
            dts,
            sim,
            run_hil,
            no_strict,
            out,
            json: _,
        } => {
            let merged = match load_bundle_json(&input, &truths, dts.as_ref(), sim.as_ref()) {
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
            let (code, payload) = session.eval_json(&merged, strict, run_hil);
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
            truths,
            dts,
            sim,
            run_hil,
            lint,
            target,
            topic,
            json: _,
        } => {
            if let Some(spec) = input {
                let merged = match load_bundle_json(&spec, &truths, dts.as_ref(), sim.as_ref()) {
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
                let _ = session.eval_json(&merged, false, run_hil);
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
            truths,
            dts,
            sim,
            run_hil,
            out,
            no_meta,
        } => {
            let merged = match load_bundle_json(&input, &truths, dts.as_ref(), sim.as_ref()) {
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
            let (code, _) = session.eval_json(&merged, false, run_hil);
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
