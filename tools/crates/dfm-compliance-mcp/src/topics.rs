//! Lazy reference topics returned by `dfm-compliance-mcp inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "dfm-compliance-mcp rules (CONTRACT.md §4 — 6 registered subcodes):\n\
             - HDI_FAB_CAPABILITY (DRC_ERROR, L1): vendor rulepack bounds, trace/space/drill/annular ring, microvia aspect ratio <= 1.0, VIPPO, mechanical envelope/thickness/mounting holes.\n\
             - PD_SINK_UNPROTECTED (ERC_ERROR, L1): usb_pd_ovp_clamp=true, ESD TVS + contact>=8 kV / air>=15 kV, optional exposed datum coverage.\n\
             - BATT_SAFETY_MISSING (ERC_ERROR, L1): ovp/uvp/ocp/ntc_jeita/secondary_protector flags, IEC 62133-2, UN 38.3.\n\
             - LOCKFILE_DRIFT (REPRODUCIBILITY, L1): .sculta-lock.json v1.0 schema, tool ownership, and finalized source_sha256/assets_sha256 verification (export finalizes only with lock_status=\"final\", zero L1 errors, and explicit ISO YYYY-MM-DD lock_date).\n\
             - PART_EOL_NRND (ASSET_INTEGRITY, L2 warning): PartRecord lifecycle in {nrnd, ltb, eol, obsolete}.\n\
             - SINGLE_SOURCE_CRITICAL (REPRODUCIBILITY, L2 warning): <2 distinct stocked distributors and 0 verified pin-compatible alternates.",
        ),
        "fab_rulepacks" => Some(
            "Built-in HDI fab rulepacks:\n\
             - jlcpcb_pcbway_eurocircuits_hdi (default): 4..=12L, through_hole|1+N+1|2+N+2, 0.6..=2.0 mm, trace/space >= 0.075 mm, drill >= 0.10 mm, ring >= 0.075 mm (mechanical), microvia_ring >= 0.050 mm (laser VIPPO), VIPPO allowed.\n\
             - standard_4l_6l: 2..=6L, through_hole, 0.8..=2.0 mm, trace/space >= 0.10 mm, drill >= 0.20 mm, ring >= 0.125 mm, microvia_ring >= 0.125 mm, VIPPO disallowed.\n\
             - any_layer_hdi_tier1: 4..=16L, through_hole|1+N+1|2+N+2|any_layer_hdi, 0.4..=2.0 mm, trace/space >= 0.05 mm, drill >= 0.075 mm, ring >= 0.050 mm (mechanical), microvia_ring >= 0.040 mm (laser), VIPPO allowed.",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Bare PhoneBudget (schemas/phone-budget.schema.json),\n\
             - Bare ElectricalIntent (schemas/electrical-intent.schema.json),\n\
             - Or DfmBundle: { budget?, intent?, mechanical?, pcb_metrics?, compliance?, part_records?, lockfile?, lock_version?, lock_status?, lock_date?, assets_sha256?, bom_rows?, cpl_rows?, fab_artifacts? }.",
        ),
        "compliance" => Some(
            "Safety & regulatory attestation fields (ComplianceChecks):\n\
             - esd_ports: [{ port_id, kind?, has_tvs, contact_kv, air_kv }] (defaults >= 8 kV contact / 15 kV air).\n\
             - require_all_exposed_datums: checks usb_c, power_button, volume_button, kill_switch, sim_tray in mechanical.external_datums.\n\
             - iec_62133_2: Li-ion pack safety certification.\n\
             - un_38_3: Lithium battery transport test.\n\
             - fcc_ce_sar_tested: Recorded in proof graph for Phase 4b certification tracking.",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "fab_rulepacks", "input_schema", "compliance"];
