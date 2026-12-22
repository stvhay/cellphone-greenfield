//! `dfm-compliance-mcp` CLI & 4-verb stdio MCP server (`exit 0/1/2/3`).

use std::io::{self, Read};
use std::path::PathBuf;
use std::process::ExitCode as StdExitCode;

use clap::{Parser, Subcommand};
use dfm_compliance_mcp::manifest::{BomRow, CplStubRow, FabArtifactEntry};
use dfm_compliance_mcp::{
    ComplianceChecks, DfmBundle, DfmSession, PcbDfmMetrics, parse_input_json,
};
use phone_contract::{
    ElectricalIntent, ExitCode, MechanicalContract, PartRecord, PhoneBudget, VersionLockFile,
    serve_stdio,
};

#[derive(Debug, Parser)]
#[command(
    name = "dfm-compliance-mcp",
    about = "Deterministic HDI DFM, ESD/battery compliance, sourcing risk, and fab bundle verifier."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Clone, clap::Args)]
struct BundleOverrides {
    #[arg(long)]
    budget: Option<PathBuf>,
    #[arg(long)]
    intent: Option<PathBuf>,
    #[arg(long)]
    mech: Option<PathBuf>,
    #[arg(long = "part")]
    parts: Vec<PathBuf>,
    #[arg(long = "pcb-metrics")]
    pcb_metrics: Option<PathBuf>,
    #[arg(long)]
    compliance: Option<PathBuf>,
    #[arg(long)]
    lockfile: Option<PathBuf>,
    #[arg(long = "lock-version")]
    lock_version: Option<String>,
    #[arg(long = "lock-status")]
    lock_status: Option<String>,
    #[arg(long = "lock-date")]
    lock_date: Option<String>,
    #[arg(long = "bom-rows")]
    bom_rows: Option<PathBuf>,
    #[arg(long = "cpl-rows")]
    cpl_rows: Option<PathBuf>,
    #[arg(long = "fab-artifacts")]
    fab_artifacts: Option<PathBuf>,
}

impl BundleOverrides {
    fn is_empty(&self) -> bool {
        self.budget.is_none()
            && self.intent.is_none()
            && self.mech.is_none()
            && self.parts.is_empty()
            && self.pcb_metrics.is_none()
            && self.compliance.is_none()
            && self.lockfile.is_none()
            && self.lock_version.is_none()
            && self.lock_status.is_none()
            && self.lock_date.is_none()
            && self.bom_rows.is_none()
            && self.cpl_rows.is_none()
            && self.fab_artifacts.is_none()
    }
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Evaluate DFM/compliance/reproducibility rules over a DfmBundle, PhoneBudget, or ElectricalIntent (`-` for stdin).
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
    /// Inspect proof graph, lint report, target entity, or lazy topic reference.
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
    /// Export report + proof JSON, fab-bundle-manifest.json, .sculta-lock.json, and optional .sculta-meta.json v1.0.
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
        Ok(v) => Ok(Ok(v)),
        Err(e) => Ok(Err(format!("invalid {label} `{}`: {e}", path.display()))),
    }
}

fn load_bundle_json(input: &str, ov: &BundleOverrides) -> Result<Result<String, String>, String> {
    let raw = read_input(input)?;
    if ov.is_empty() {
        return Ok(Ok(raw));
    }

    let mut bundle: DfmBundle = match parse_input_json(&raw) {
        Ok(b) => b,
        Err(e) => return Ok(Err(e)),
    };

    if let Some(p) = &ov.budget {
        let b: PhoneBudget = match load_json_file(p, "PhoneBudget")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.budget = Some(b);
    }
    if let Some(p) = &ov.intent {
        let i: ElectricalIntent = match load_json_file(p, "ElectricalIntent")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.intent = Some(i);
    }
    if let Some(p) = &ov.mech {
        let m: MechanicalContract = match load_json_file(p, "MechanicalContract")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.mechanical = Some(m);
    }
    for p in &ov.parts {
        let part: PartRecord = match load_json_file(p, "PartRecord")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.part_records.push(part);
    }
    if let Some(p) = &ov.pcb_metrics {
        let m: PcbDfmMetrics = match load_json_file(p, "PcbDfmMetrics")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.pcb_metrics = Some(m);
    }
    if let Some(p) = &ov.compliance {
        let c: ComplianceChecks = match load_json_file(p, "ComplianceChecks")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.compliance = Some(c);
    }
    if let Some(p) = &ov.lockfile {
        let raw_lock = std::fs::read_to_string(p)
            .map_err(|e| format!("failed reading lockfile `{}`: {e}", p.display()))?;
        let lock: VersionLockFile = match serde_json::from_str(&raw_lock) {
            Ok(v) => v,
            Err(e) => {
                return Ok(Err(format!(
                    "invalid VersionLockFile `{}`: {e}",
                    p.display()
                )));
            }
        };
        bundle.lockfile = Some(lock);
    }
    if let Some(v) = &ov.lock_version {
        bundle.lock_version = Some(v.clone());
    }
    if let Some(s) = &ov.lock_status {
        bundle.lock_status = Some(s.clone());
    }
    if let Some(d) = &ov.lock_date {
        bundle.lock_date = Some(d.clone());
    }
    if let Some(p) = &ov.bom_rows {
        let rows: Vec<BomRow> = match load_json_file(p, "BomRow[]")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.bom_rows = Some(rows);
    }
    if let Some(p) = &ov.cpl_rows {
        let rows: Vec<CplStubRow> = match load_json_file(p, "CplStubRow[]")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.cpl_rows = Some(rows);
    }
    if let Some(p) = &ov.fab_artifacts {
        let entries: Vec<FabArtifactEntry> = match load_json_file(p, "FabArtifactEntry[]")? {
            Ok(v) => v,
            Err(e) => return Ok(Err(e)),
        };
        bundle.fab_artifacts = Some(entries);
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

    let mut session = DfmSession::new();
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
            let (code, _) = session.eval_json(&merged, false);
            if code == 1 {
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
