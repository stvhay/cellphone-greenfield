//! `thermal-mec-mcp` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Parser, Subcommand};
use phone_contract::{ComponentTruth, ElectricalIntent, ExitCode, PhoneBudget, serve_stdio};
use thermal_mec_mcp::{ThermalMecBundle, ThermalMecSession, ThermalSimResult, parse_input_json};

#[derive(Debug, Parser)]
#[command(
    name = "thermal-mec-mcp",
    about = "Deterministic mechanical stackup, FPC bend, assembly, acoustic, and ElmerSolver/CalculiX thermal verifier."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Evaluate mechanical, acoustic, and thermal invariants over a JSON bundle or contract (`-` for stdin).
    Eval {
        input: String,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long)]
        intent: Option<PathBuf>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        #[arg(long)]
        run_elmer: bool,
        #[arg(long)]
        no_strict: bool,
        #[arg(long)]
        out: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Inspect proof graph, lint report, target element, or lazy topic reference.
    Inspect {
        input: Option<String>,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long)]
        intent: Option<PathBuf>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        #[arg(long)]
        run_elmer: bool,
        #[arg(long)]
        lint: bool,
        #[arg(long)]
        target: Option<String>,
        #[arg(long)]
        topic: Option<String>,
        #[arg(long)]
        json: bool,
    },
    /// Export thermal/mechanical report JSON and optional `.sculta-meta.json` v1.0 sidecar.
    Export {
        input: String,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long)]
        intent: Option<PathBuf>,
        #[arg(long = "truth")]
        truths: Vec<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        #[arg(long)]
        run_elmer: bool,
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
    intent_path: Option<&PathBuf>,
    truth_paths: &[PathBuf],
    sim_path: Option<&PathBuf>,
) -> Result<Result<String, String>, String> {
    let raw = read_input(input)?;
    if budget_path.is_none()
        && intent_path.is_none()
        && truth_paths.is_empty()
        && sim_path.is_none()
    {
        return Ok(Ok(raw));
    }

    let mut bundle: ThermalMecBundle = match parse_input_json(&raw) {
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
        bundle.budget = Some(budget);
    }
    if let Some(ip) = intent_path {
        let i_raw = std::fs::read_to_string(ip)
            .map_err(|e| format!("failed reading intent `{}`: {e}", ip.display()))?;
        let intent: ElectricalIntent = match serde_json::from_str(&i_raw) {
            Ok(i) => i,
            Err(e) => return Ok(Err(format!("invalid ElectricalIntent: {e}"))),
        };
        bundle.intent = Some(intent);
    }
    if !truth_paths.is_empty() {
        let mut list = bundle.truths.take().unwrap_or_default();
        for tp in truth_paths {
            let t_raw = std::fs::read_to_string(tp)
                .map_err(|e| format!("failed reading truth `{}`: {e}", tp.display()))?;
            let truth: ComponentTruth = match serde_json::from_str(&t_raw) {
                Ok(t) => t,
                Err(e) => return Ok(Err(format!("invalid ComponentTruth: {e}"))),
            };
            list.push(truth);
        }
        bundle.truths = Some(list);
    }
    if let Some(sp) = sim_path {
        let s_raw = std::fs::read_to_string(sp)
            .map_err(|e| format!("failed reading sim results `{}`: {e}", sp.display()))?;
        let sim: ThermalSimResult = match serde_json::from_str(&s_raw) {
            Ok(s) => s,
            Err(e) => return Ok(Err(format!("invalid ThermalSimResult: {e}"))),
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

    let mut session = ThermalMecSession::new();
    match cli.command {
        Command::Eval {
            input,
            budget,
            intent,
            truths,
            sim,
            run_elmer,
            no_strict,
            out,
            json: _,
        } => {
            let merged = match load_bundle_json(
                &input,
                budget.as_ref(),
                intent.as_ref(),
                &truths,
                sim.as_ref(),
            ) {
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
            let (code, payload) = session.eval_json(&merged, strict, run_elmer);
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
            intent,
            truths,
            sim,
            run_elmer,
            lint,
            target,
            topic,
            json: _,
        } => {
            if let Some(spec) = input {
                let merged = match load_bundle_json(
                    &spec,
                    budget.as_ref(),
                    intent.as_ref(),
                    &truths,
                    sim.as_ref(),
                ) {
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
                let _ = session.eval_json(&merged, false, run_elmer);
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
            intent,
            truths,
            sim,
            run_elmer,
            out,
            no_meta,
        } => {
            let merged = match load_bundle_json(
                &input,
                budget.as_ref(),
                intent.as_ref(),
                &truths,
                sim.as_ref(),
            ) {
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
            let (code, _) = session.eval_json(&merged, false, run_elmer);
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
