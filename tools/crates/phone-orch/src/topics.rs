//! Lazy reference topics returned by `phone-orch inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "phone-orch master rules (CONTRACT.md §4):\n\
             - Z_STACKUP_OVERFLOW (OVERFLOW, L1): sum(nominal_mm + tol_plus_mm) > envelope.z_max_mm.\n\
             - Mass overflow (OVERFLOW, no subcode, L1): sum(mass_budget.subsystems[].mass_g) > mass_budget.max_g.\n\
             - BOM budget (OVERFLOW, no subcode): target > max (L1); est > max (L1); target < est <= max (L2 warning).\n\
             - Battery energy (OVERFLOW, no subcode, L1): avg_power_mw * min_runtime_hours > min_capacity_mah * nominal_v.\n\
             - LOCKFILE_DRIFT (REPRODUCIBILITY, L1): VersionLockFile validation or source/assets/date/status mismatch.",
        ),
        "verifiers" => Some(
            "Orchestrated verifiers (all 6 slots):\n\
             - sec-arch-mcp (alias: sec-arch): native in-process; needs intent.\n\
             - ee-verify-mcp (alias: ee-verify): native in-process; needs intent.\n\
             - fw-hil-mcp (alias: fw-hil): native in-process; needs intent.\n\
             - rf-mcp (alias: rf): native in-process; needs intent (+ optional mechanical).\n\
             - thermal-mec-mcp (alias: thermal-mec): native in-process; needs intent or mechanical.\n\
             - dfm-compliance-mcp (alias: dfm): native in-process; runs on budget (+ optional intent/mechanical/part_records/DFM-owned lockfile).",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Bare PhoneBudget (schemas/phone-budget.schema.json; auto-wrapped into OrchBundle),\n\
             - Or OrchBundle: { budget, intent?, mechanical?, truths[], part_records[], external_reports[], lockfile?, lock_version?, lock_status?, lock_date?, assets_sha256?, only_verifiers?, force_all? }.",
        ),
        "lockfile" => Some(
            "Deterministic VersionLockFile (.sculta-lock.json v1.0):\n\
             - source_sha256: SHA-256 of canonical JSON for (budget, intent, mechanical, truths, part_records), with truths and part_records sorted by content digest.\n\
             - assets_sha256: explicit bundle.assets_sha256 or SHA-256 of sorted truth/part/external_report hashes.\n\
             - Excludes lockfile metadata, only_verifiers, force_all, and cache state.\n\
             - `export` emits <out>.sculta-meta.json v1.0 and emits <out>.sculta-lock.json only when lock_status=\"final\", zero L1 errors exist, and an explicit valid ISO YYYY-MM-DD lock_date is provided.",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "verifiers", "input_schema", "lockfile"];
