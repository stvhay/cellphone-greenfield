//! `phone-orch` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Args, Parser, Subcommand};
use phone_contract::{
    ComponentTruth, ElectricalIntent, ExitCode, MechanicalContract, PartRecord, VerifierReport,
    VersionLockFile, serve_stdio,
};
use phone_orch::{OrchBundle, OrchSession, parse_input_json};

#[derive(Debug, Parser)]
#[command(
    name = "phone-orch",
    about = "Master system-level budget, lockfile, incremental cache, and cross-verifier orchestrator."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Args)]
struct BundleOverrides {
    #[arg(long)]
    intent: Option<PathBuf>,
    #[arg(long)]
    mech: Option<PathBuf>,
    #[arg(long = "truth")]
    truths: Vec<PathBuf>,
    #[arg(long = "part", visible_alias = "part-record")]
    parts: Vec<PathBuf>,
    #[arg(long = "report")]
    reports: Vec<PathBuf>,
    #[arg(long)]
    lockfile: Option<PathBuf>,
    #[arg(long)]
    lock_version: Option<String>,
    #[arg(long)]
    lock_status: Option<String>,
    #[arg(long)]
    lock_date: Option<String>,
    #[arg(long)]
    only: Option<String>,
    #[arg(long)]
    force_all: bool,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Evaluate master budgets, lockfile, and verifiers over an OrchBundle or PhoneBudget (`-` for stdin).
    Eval {
        input: String,
        #[command(flatten)]
        overrides: BundleOverrides,
        #[arg(long)]
        no_strict: bool,
        #[arg(long)]
        out: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// Inspect proof graph, lint report, verifier/delta target, or lazy reference topic.
    Inspect {
        input: Option<String>,
        #[command(flatten)]
        overrides: BundleOverrides,
        #[arg(long)]
        lint: bool,
        #[arg(long)]
        target: Option<String>,
        #[arg(long)]
        topic: Option<String>,
        #[arg(long)]
        json: bool,
    },
    /// Export report + proof JSON and optional `.sculta-meta.json` / `.sculta-lock.json` v1.0 sidecars.
    Export {
        input: String,
        #[command(flatten)]
        overrides: BundleOverrides,
        #[arg(long)]
        out: PathBuf,
        #[arg(long)]
        no_meta: bool,
        #[arg(long)]
        no_lock: bool,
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

fn load_json_file<T: serde::de::DeserializeOwned>(
    path: &PathBuf,
    label: &str,
) -> Result<Result<T, String>, String> {
    let raw = std::fs::read_to_string(path)
        .map_err(|e| format!("failed reading {label} `{}`: {e}", path.display()))?;
    match serde_json::from_str::<T>(&raw) {
        Ok(val) => Ok(Ok(val)),
        Err(err) => Ok(Err(format!("invalid {label} `{}`: {err}", path.display()))),
    }
}

fn has_overrides(ov: &BundleOverrides) -> bool {
    ov.intent.is_some()
        || ov.mech.is_some()
        || !ov.truths.is_empty()
        || !ov.parts.is_empty()
        || !ov.reports.is_empty()
        || ov.lockfile.is_some()
        || ov.lock_version.is_some()
        || ov.lock_status.is_some()
        || ov.lock_date.is_some()
        || ov.only.is_some()
        || ov.force_all
}

fn load_bundle_json(input: &str, ov: &BundleOverrides) -> Result<Result<String, String>, String> {
    let raw = read_input(input)?;
    if !has_overrides(ov) {
        return Ok(Ok(raw));
    }
    let mut bundle: OrchBundle = match parse_input_json(&raw) {
        Ok(b) => b,
        Err(e) => return Ok(Err(e)),
    };
    if let Some(ref p) = ov.intent {
        match load_json_file::<ElectricalIntent>(p, "ElectricalIntent")? {
            Ok(v) => bundle.intent = Some(v),
            Err(e) => return Ok(Err(e)),
        }
    }
    if let Some(ref p) = ov.mech {
        match load_json_file::<MechanicalContract>(p, "MechanicalContract")? {
            Ok(v) => bundle.mechanical = Some(v),
            Err(e) => return Ok(Err(e)),
        }
    }
    for p in &ov.truths {
        match load_json_file::<ComponentTruth>(p, "ComponentTruth")? {
            Ok(v) => bundle.truths.push(v),
            Err(e) => return Ok(Err(e)),
        }
    }
    for p in &ov.parts {
        match load_json_file::<PartRecord>(p, "PartRecord")? {
            Ok(v) => bundle.part_records.push(v),
            Err(e) => return Ok(Err(e)),
        }
    }
    for p in &ov.reports {
        match load_json_file::<VerifierReport>(p, "VerifierReport")? {
            Ok(v) => bundle.external_reports.push(v),
            Err(e) => return Ok(Err(e)),
        }
    }
    if let Some(ref p) = ov.lockfile {
        match load_json_file::<VersionLockFile>(p, "VersionLockFile")? {
            Ok(v) => bundle.lockfile = Some(v),
            Err(e) => return Ok(Err(e)),
        }
    }
    if ov.lock_version.is_some() {
        bundle.lock_version.clone_from(&ov.lock_version);
    }
    if ov.lock_status.is_some() {
        bundle.lock_status.clone_from(&ov.lock_status);
    }
    if ov.lock_date.is_some() {
        bundle.lock_date.clone_from(&ov.lock_date);
    }
    if let Some(ref csv) = ov.only {
        let items: Vec<String> = csv
            .split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        bundle.only_verifiers = Some(items);
    }
    if ov.force_all {
        bundle.force_all = true;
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

    let mut session = OrchSession::new();
    match cli.command {
        Command::Eval {
            input,
            overrides,
            no_strict,
            out,
            json: _,
        } => {
            let merged = match load_bundle_json(&input, &overrides) {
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
            overrides,
            lint,
            target,
            topic,
            json: _,
        } => {
            if let Some(spec) = input {
                let merged = match load_bundle_json(&spec, &overrides) {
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
                let (code, payload) = session.eval_json(&merged, false);
                if code == 1 {
                    println!(
                        "{}",
                        serde_json::to_string_pretty(&payload).unwrap_or_default()
                    );
                    return ExitCode::EvalError.into();
                }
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
            overrides,
            out,
            no_meta,
            no_lock,
        } => {
            let merged = match load_bundle_json(&input, &overrides) {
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
            let (code, payload) = session.eval_json(&merged, false);
            if code == 1 {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&payload).unwrap_or_default()
                );
                return ExitCode::EvalError.into();
            }
            match session.export_to_path(&out, !no_meta, !no_lock) {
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
