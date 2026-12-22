//! Lazy reference topics returned by `ee-verify-mcp inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "ee-verify-mcp L1 rules (CONTRACT.md §4.2):\n\
             - RAIL_OVERCURRENT (ERC_ERROR): steady/burst load > 0.85 * i_rated_ma, or steady > burst.\n\
             - RAIL_SEQ_CYCLE (OVERCONSTRAINED): power-rail sequencing_edges[] graph contains a cycle or self-loop.\n\
             - RAIL_SEQ_ORDER_VIOLATION (TIMING): undefined rail/negative delay or ComponentTruth sequencing window violated.\n\
             - RAIL_VOLTAGE_MISMATCH (ERC_ERROR): source [v_min, v_max] outside sink truth operating window or pin abs_max_v.\n\
             - BATT_SAFETY_MISSING (ERC_ERROR): missing any of ovp, uvp, ocp, ntc_jeita, secondary_protector.\n\
             - PD_SINK_UNPROTECTED (ERC_ERROR): battery_protection.usb_pd_ovp_clamp is false.\n\
             - IR_DROP_EXCEEDED (DRC_ERROR): DC IR drop % exceeds max_ir_drop_pct (default 3.0%).\n\
             - PDN_IMPEDANCE_EXCEEDED (DRC_ERROR): peak |Z(f)| (10 kHz..10 MHz) exceeds target impedance.\n\
             - SPICE_INSTABILITY (PHASE): regulator loop phase_margin_deg < 45.0 deg.\n\
             - SPICE_RIPPLE_EXCEEDED (CLIPPING): steady-state peak-to-peak ripple exceeds min(2% v_nom, truth.max_ripple_mvpp).",
        ),
        "ngspice" => Some(
            "Remote ngspice execution (ADR 0005):\n\
             - Host: remote x86_64 Linux Docker host configured via CG_SOLVER_HOST. Image: cellphone-solvers:v0.1.0 (ngspice-42).\n\
             - Transport: ephemeral `ssh -o BatchMode=yes -o ConnectTimeout=5 <host> docker run --rm -i --network none --cpus <n> --memory <mem> <image> python3 -`.\n\
             - Decks (batch `ngspice -b`, no X11): switching transient (.tran + .meas PP/AVG), AC PDN |Z(f)| (wrdata), AC Type-III loop-gain phase margin (wrdata). Note: ir_drop_pct is computed analytically as (I_burst * R_path / V_nom) * 100.\n\
             - Output framed by EE_SIM_RESULT_JSON_BEGIN .. EE_SIM_RESULT_JSON_END with solver=\"ngspice\".",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Either bare ElectricalIntent (schemas/electrical-intent.schema.json),\n\
             - Or EeBundle: { \"intent\": ElectricalIntent, \"truths\"?: ComponentTruth[], \"budget\"?: PhoneBudget, \"pdn_models\"?: PdnModel[], \"sim_results\"?: EeSimResult, \"ngspice\"?: NgspiceConfig }.",
        ),
        "pdn" => Some(
            "PDN target impedance and analytic defaults:\n\
             - Z_target (mOhm) = (v_nom_v * (v_tol_pct/100)) / (load_ma_burst/1000) * 1000.\n\
             - Default R_path: 6.0 mOhm (i_rated >= 4000 mA), 15.0 mOhm (>= 1500 mA), 30.0 mOhm otherwise.\n\
             - Parallel model: Z(f) = R_path || (C_bulk + ESR_bulk + ESL_bulk) || (C_mlcc + ESR_mlcc + ESL_mlcc) across 10 kHz..10 MHz.\n\
             - Analytic buck ripple: dI_L * (ESR_eff + 1/(8 * f_sw * C_out)).",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "ngspice", "input_schema", "pdn"];
