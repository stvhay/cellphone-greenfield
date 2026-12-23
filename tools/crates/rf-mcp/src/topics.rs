//! Lazy reference topics returned by `rf-mcp inspect(topic=...)`.

/// Returns a concise reference document for the requested `topic`.
#[must_use]
pub fn lookup_topic(topic: &str) -> Option<&'static str> {
    match topic {
        "rules" => Some(
            "rf-mcp L1 rules (CONTRACT.md §4.4):\n\
             - ANTENNA_KEEPOUT_VIOLATION (CLEARANCE): strict interior 3D overlap between antenna_keepouts[] and banned material (keepouts_3d, emi_shield_cans, mounting_holes, or PCB outline).\n\
             - RF_HARMONIC_DESENSE (COLLISION): clock or switching-regulator harmonic (1..max_order) lands inside a PhoneBudget rf_bands[] RX/TX window.\n\
             - RF_S11_OUT_OF_BAND (SCALE_INTEGRITY): worst-case in-band S11 > band.s11_max_db (e.g., > -6 dB LTE, > -10 dB Wi-Fi/GNSS).\n\
             - RF_EFFICIENCY_LOW (SCALE_INTEGRITY): total radiated efficiency < band.min_efficiency_db.\n\
             - RF_ISOLATION_LOW (CLEARANCE): antenna-to-antenna isolation < band.min_isolation_db.\n\
             - RF_SAR_LIMIT_EXCEEDED (CLIPPING): simulated SAR > band.sar_max_w_per_kg (1.6 W/kg 1g FCC / 2.0 W/kg 10g CE).",
        ),
        "openems" => Some(
            "Remote openEMS + CSXCAD + scikit-rf execution (ADR 0005):\n\
             - Host: remote x86_64 Linux Docker host configured via CG_SOLVER_HOST.\n\
             - Image: cellphone-solvers:v0.1.0 (solvers/IMAGE_LOCK.json, openEMS 0.37.0, scikit-rf 2.3.0).\n\
             - Transport: ephemeral `ssh -o BatchMode=yes <host> docker run --rm -i --cpus=16 --memory=64g ... python3 -` (zero temp files on host, zero web UI, zero reverse proxy).\n\
             - Resolutions: coarse (MUR, fast smoke), standard (PML_8), fine (PML_8, tighter mesh).",
        ),
        "input_schema" => Some(
            "Accepted JSON input for eval/inspect/export:\n\
             - Either bare ElectricalIntent (schemas/electrical-intent.schema.json),\n\
             - Or RfBundle: { \"intent\": ElectricalIntent, \"mechanical\": MechanicalContract?, \"budget\": PhoneBudget?, \"sim_results\": RfSimResult?, \"openems\": OpenEmsConfig?, \"sma_launch\": SmaLaunch? }.\n\
             - SmaLaunch: { trace_width_mm, gap_mm, s11_db, z0_ohm, insertion_loss_db?, cutout_clearance_mm? }. S11 is the worst-case 20 log10(|S11|) over the checked band; cutout clearance is signed.",
        ),
        "matching" => Some(
            "Impedance matching guidance (L-section / pi / T):\n\
             - rf-mcp computes analytic series/shunt L (nH) + C (pF) L-section networks from Z_in(f0) -> Z0 (50 Ohm).\n\
             - Live openEMS runs verify matched S11 using scikit-rf two-port cascade arithmetic before reporting suggested_match.",
        ),
        _ => None,
    }
}

/// Canonical list of supported `inspect(topic=...)` names.
pub const TOPICS: [&str; 4] = ["rules", "openems", "input_schema", "matching"];
