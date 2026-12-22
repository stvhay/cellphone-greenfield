//! Lazy reference topics returned by `thermal-mec-mcp inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "thermal-mec-mcp rules (CONTRACT.md §4.5):\n\
             - Z_STACKUP_OVERFLOW (OVERFLOW, L1): sum(nominal + tol_plus) > envelope.z_max_mm, or nominal <= 0, or negative tolerance.\n\
             - FPC_BEND_RADIUS_VIOLATION (CLEARANCE, L1): fpc_routes[].actual_min_radius_mm <= 0 or < min_bend_radius_mm.\n\
             - ASSEMBLY_UNREACHABLE (OCCLUSION, L1): non-increasing/non-positive step, unserviceable battery when replaceable, non-serviceable step blocking later serviceable parts, or permanent_adhesive/epoxy/weld tool.\n\
             - ACOUSTIC_FEEDBACK_LEAK (CLEARANCE, L2 warning): speaker/earpiece vs mic same-axis < 20 mm, 3D Euclidean < 12 mm, or gasket compression outside [20%, 40%].\n\
             - THERMAL_SKIN_LIMIT (OVERFLOW, L1): peak skin temp > thermal_limits.skin_max_degc.\n\
             - THERMAL_JUNCTION_LIMIT (OVERFLOW, L1): sustained/burst junction temp > junction limits or ComponentTruth.tj_max_degc.\n\
             - THERMAL_BATT_CHARGE_LIMIT (OVERFLOW, L1): battery charge temp > thermal_limits.batt_charge_max_degc.",
        ),
        "elmer" => Some(
            "Remote ElmerSolver + Gmsh + CalculiX execution (ADR 0005):\n\
             - Host: remote x86_64 Linux Docker host configured via CG_SOLVER_HOST (ephemeral Docker via BatchMode SSH).\n\
             - Image: cellphone-solvers:v0.1.0 (zero temp files left on host, no web UI).\n\
             - Units: meters (lx x ly x lz), Density = 1.0, Heat Conductivity = k_eff, Heat Source = P_sustained / V (W/m^3), Robin BC h_eff.\n\
             - Post-processing: SaveScalars (max, min, mean) -> scalars.dat -> localized hotspot, junction, and battery charge temperatures.\n\
             - Optional run_ccx=true runs a minimal CalculiX ccx chassis deflection sanity check.",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Bare MechanicalContract (schemas/mechanical-contract.schema.json),\n\
             - Bare PhoneBudget (schemas/phone-budget.schema.json),\n\
             - Or ThermalMecBundle: { \"mechanical\"?, \"budget\"?, \"intent\"?, \"truths\"?, \"sim_results\"?, \"elmer\"?, \"acoustic_seal\"? }.",
        ),
        "stackup" => Some(
            "Z-stackup tolerance analysis:\n\
             - nominal_sum_mm = sum(nominal_mm)\n\
             - worst_case_max_mm = sum(nominal_mm + tol_plus_mm) (L1 hard gate vs envelope.z_max_mm)\n\
             - rss_max_mm = nominal_sum_mm + sqrt(sum(tol_plus_mm^2)) (statistical metric)",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "elmer", "input_schema", "stackup"];
