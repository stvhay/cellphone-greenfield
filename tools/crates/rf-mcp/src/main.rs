//! `rf-mcp` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Parser, Subcommand};
use phone_contract::{ExitCode, MechanicalContract, PhoneBudget, serve_stdio};
use rf_mcp::{RfBundle, RfSession, RfSimResult, SmaLaunch, parse_input_json};

#[derive(Debug, Parser)]
#[command(
    name = "rf-mcp",
    about = "Deterministic RF keepout, harmonic desense, and remote openEMS/scikit-rf verifier."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Evaluate RF invariants over an ElectricalIntent or RfBundle JSON file (`-` for stdin).
    Eval {
        input: String,
        #[arg(long)]
        mech: Option<PathBuf>,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        /// JSON file describing the optional on-board 50 Ω GCPW SMA launch.
        #[arg(long)]
        sma_launch: Option<PathBuf>,
        #[arg(long)]
        run_openems: bool,
        #[arg(long)]
        openems_resolution: Option<String>,
        #[arg(long)]
        no_strict: bool,
        #[arg(long)]
        out: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Inspect RF proof graph, lint report, band/chain target, or lazy topic reference.
    Inspect {
        input: Option<String>,
        #[arg(long)]
        mech: Option<PathBuf>,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        /// JSON file describing the optional on-board 50 Ω GCPW SMA launch.
        #[arg(long)]
        sma_launch: Option<PathBuf>,
        #[arg(long)]
        run_openems: bool,
        #[arg(long)]
        lint: bool,
        #[arg(long)]
        target: Option<String>,
        #[arg(long)]
        topic: Option<String>,
        #[arg(long)]
        json: bool,
    },
    /// Export RF report JSON, optional Touchstone `.s1p`, and `.sculta-meta.json` v1.0 sidecar.
    Export {
        input: String,
        #[arg(long)]
        mech: Option<PathBuf>,
        #[arg(long)]
        budget: Option<PathBuf>,
        #[arg(long)]
        sim: Option<PathBuf>,
        /// JSON file describing the optional on-board 50 Ω GCPW SMA launch.
        #[arg(long)]
        sma_launch: Option<PathBuf>,
        #[arg(long)]
        run_openems: bool,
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
    mech_path: Option<&PathBuf>,
    budget_path: Option<&PathBuf>,
    sim_path: Option<&PathBuf>,
    launch_path: Option<&PathBuf>,
    resolution: Option<&str>,
) -> Result<Result<String, String>, String> {
    let raw = read_input(input)?;
    if mech_path.is_none()
        && budget_path.is_none()
        && sim_path.is_none()
        && launch_path.is_none()
        && resolution.is_none()
    {
        return Ok(Ok(raw));
    }
    let mut bundle: RfBundle = match parse_input_json(&raw) {
        Ok(b) => b,
        Err(e) => return Ok(Err(e)),
    };
    if let Some(mp) = mech_path {
        let m_raw = std::fs::read_to_string(mp)
            .map_err(|e| format!("failed reading mechanical contract `{}`: {e}", mp.display()))?;
        let mech: MechanicalContract = match serde_json::from_str(&m_raw) {
            Ok(m) => m,
            Err(e) => return Ok(Err(format!("invalid MechanicalContract: {e}"))),
        };
        bundle.mechanical = Some(mech);
    }
    if let Some(bp) = budget_path {
        let b_raw = std::fs::read_to_string(bp)
            .map_err(|e| format!("failed reading budget `{}`: {e}", bp.display()))?;
        let budget: PhoneBudget = match serde_json::from_str(&b_raw) {
            Ok(b) => b,
            Err(e) => return Ok(Err(format!("invalid PhoneBudget: {e}"))),
        };
        bundle.budget = Some(budget);
    }
    if let Some(sp) = sim_path {
        let s_raw = std::fs::read_to_string(sp)
            .map_err(|e| format!("failed reading sim results `{}`: {e}", sp.display()))?;
        let sim: RfSimResult = match serde_json::from_str(&s_raw) {
            Ok(s) => s,
            Err(e) => return Ok(Err(format!("invalid RfSimResult: {e}"))),
        };
        bundle.sim_results = Some(sim);
    }
    if let Some(path) = launch_path {
        let raw = std::fs::read_to_string(path)
            .map_err(|e| format!("failed reading SMA launch `{}`: {e}", path.display()))?;
        let launch = match serde_json::from_str::<SmaLaunch>(&raw) {
            Ok(launch) => launch,
            Err(e) => return Ok(Err(format!("invalid SmaLaunch: {e}"))),
        };
        bundle.sma_launch = Some(launch);
    }
    if let Some(res) = resolution {
        let mut cfg = bundle.openems.unwrap_or_default();
        cfg.resolution = res.to_string();
        bundle.openems = Some(cfg);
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

    let mut session = RfSession::new();
    match cli.command {
        Command::Eval {
            input,
            mech,
            budget,
            sim,
            sma_launch,
            run_openems,
            openems_resolution,
            no_strict,
            out,
            json: _,
        } => {
            let merged = match load_bundle_json(
                &input,
                mech.as_ref(),
                budget.as_ref(),
                sim.as_ref(),
                sma_launch.as_ref(),
                openems_resolution.as_deref(),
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
            let (code, payload) = session.eval_json(&merged, strict, run_openems);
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
            mech,
            budget,
            sim,
            sma_launch,
            run_openems,
            lint,
            target,
            topic,
            json: _,
        } => {
            if let Some(spec) = input {
                let merged = match load_bundle_json(
                    &spec,
                    mech.as_ref(),
                    budget.as_ref(),
                    sim.as_ref(),
                    sma_launch.as_ref(),
                    None,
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
                let _ = session.eval_json(&merged, false, run_openems);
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
            mech,
            budget,
            sim,
            sma_launch,
            run_openems,
            out,
            no_meta,
        } => {
            let merged = match load_bundle_json(
                &input,
                mech.as_ref(),
                budget.as_ref(),
                sim.as_ref(),
                sma_launch.as_ref(),
                None,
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
            let (code, _) = session.eval_json(&merged, false, run_openems);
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
