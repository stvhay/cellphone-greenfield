//! Deterministic RF keepout, harmonic desense, and `openEMS`/`scikit-rf` lint rules.
//!
//! Covers all 6 registered RF subcodes in `CONTRACT.md` §4.4:
//!   - `ANTENNA_KEEPOUT_VIOLATION` (`CLEARANCE`, L1)
//!   - `RF_HARMONIC_DESENSE`       (`COLLISION`, L1)
//!   - `RF_S11_OUT_OF_BAND`        (`SCALE_INTEGRITY`, L1)
//!   - `RF_EFFICIENCY_LOW`         (`SCALE_INTEGRITY`, L1)
//!   - `RF_ISOLATION_LOW`          (`CLEARANCE`, L1)
//!   - `RF_SAR_LIMIT_EXCEEDED`     (`CLIPPING`, L1)

use std::time::Instant;

use phone_contract::mech::BannedMaterial;
use phone_contract::{
    Diagnostic, DiagnosticCode, ElectricalIntent, HardwareLocation, MechanicalContract,
    PhoneBudget, Severity, SuggestedFix, VerifierReport,
};
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::openems::{BandSimMetric, LMatchSuggestion, OpenEmsConfig, RfSimResult};

/// Tool identifier emitted in `VerifierReport::tool` and MCP `serverInfo`.
pub const TOOL_NAME: &str = "rf-mcp";

const EPS: f64 = 1e-6;

/// Geometry and worst-case measured or simulated metrics for an on-board 50 Ω GCPW SMA launch.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SmaLaunch {
    pub trace_width_mm: f64,
    pub gap_mm: f64,
    /// 20 log10(|S11|), in dB.
    pub s11_db: f64,
    pub z0_ohm: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub insertion_loss_db: Option<f64>,
    /// Minimum signed clearance to the cutout. A negative value indicates overlap.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cutout_clearance_mm: Option<f64>,
}

/// Combined input bundle accepted by `rf-mcp eval` / `inspect` / `export`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RfBundle {
    pub intent: ElectricalIntent,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mechanical: Option<MechanicalContract>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub budget: Option<PhoneBudget>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sim_results: Option<RfSimResult>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub openems: Option<OpenEmsConfig>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sma_launch: Option<SmaLaunch>,
}

/// Parses either a full [`RfBundle`] JSON payload or a bare [`ElectricalIntent`].
pub fn parse_input_json(raw: &str) -> Result<RfBundle, String> {
    let val: serde_json::Value =
        serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    if val.get("intent").is_some() {
        serde_json::from_value::<RfBundle>(val).map_err(|e| format!("invalid RfBundle: {e}"))
    } else {
        let intent: ElectricalIntent =
            serde_json::from_value(val).map_err(|e| format!("invalid ElectricalIntent: {e}"))?;
        Ok(RfBundle {
            intent,
            mechanical: None,
            budget: None,
            sim_results: None,
            openems: None,
            sma_launch: None,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HarmonicHit {
    pub source_id: String,
    pub fundamental_mhz: f64,
    pub order: u32,
    pub harmonic_mhz: f64,
    pub band_id: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct KeepoutHit {
    pub keepout_id: String,
    pub offender_id: String,
    pub material: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RfProofGraph {
    pub board_id: String,
    pub keepouts_checked: usize,
    pub keepout_hits: Vec<KeepoutHit>,
    pub harmonics_checked: usize,
    pub harmonic_hits: Vec<HarmonicHit>,
    pub bands_evaluated: usize,
    pub keepout_clean: bool,
    pub coexistence_clean: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub solver_backend: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub sim_bands: Vec<BandSimMetric>,
}

fn make_error(
    code: DiagnosticCode,
    subcode: impl Into<Option<&'static str>>,
    target: impl Into<String>,
    message: impl Into<String>,
    hint: impl Into<String>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: subcode.into().map(String::from),
        severity: Severity::Error,
        target: Some(target.into()),
        location: None,
        message: message.into(),
        measured: None,
        limit: None,
        hint: Some(hint.into()),
        suggested_fix: None,
    }
}

fn with_details(
    mut diag: Diagnostic,
    location: Option<HardwareLocation>,
    measured: Option<f64>,
    limit: Option<f64>,
    suggested_fix: Option<SuggestedFix>,
) -> Diagnostic {
    diag.location = location;
    diag.measured = measured;
    diag.limit = limit;
    diag.suggested_fix = suggested_fix;
    diag
}

fn aabb_strict_overlap(a: &[f64; 6], b: &[f64; 6]) -> bool {
    a[0] < b[3] - EPS
        && a[3] > b[0] + EPS
        && a[1] < b[4] - EPS
        && a[4] > b[1] + EPS
        && a[2] < b[5] - EPS
        && a[5] > b[2] + EPS
}

fn classify_keepout_material(refdes: &str) -> BannedMaterial {
    let up = refdes.to_ascii_uppercase();
    if up.starts_with("BAT") {
        BannedMaterial::Battery
    } else if up.starts_with("SHIELD") {
        BannedMaterial::EmiShield
    } else {
        BannedMaterial::Copper
    }
}

fn material_label(mat: BannedMaterial) -> &'static str {
    match mat {
        BannedMaterial::Copper => "copper",
        BannedMaterial::Aluminum => "aluminum",
        BannedMaterial::SteelFastener => "steel_fastener",
        BannedMaterial::EmiShield => "emi_shield",
        BannedMaterial::Battery => "battery",
    }
}

fn polygon_aabb_3d(poly: &[[f64; 2]], pcb_t: f64) -> Option<[f64; 6]> {
    if poly.is_empty() {
        return None;
    }
    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    for &[x, y] in poly {
        min_x = min_x.min(x);
        min_y = min_y.min(y);
        max_x = max_x.max(x);
        max_y = max_y.max(y);
    }
    Some([min_x, min_y, -pcb_t, max_x, max_y, 0.0])
}

/// Pure-Rust analytic L-section matching network suggestion (`Z_in -> Z0` at `freq_mhz`).
#[must_use]
pub fn suggest_l_match(z_re: f64, z_im: f64, z0: f64, freq_mhz: f64) -> LMatchSuggestion {
    let r = z_re.max(0.5);
    let denom = r * r + z_im * z_im;
    let g_l = r / denom;
    let b_l = -z_im / denom;
    let w = 2.0 * std::f64::consts::PI * freq_mhz.max(1.0) * 1e6;
    let (topology, b_shunt, x_ser) = if g_l <= (1.0 / z0) + 1e-12 {
        let b_p = (g_l / z0 - g_l * g_l).max(0.0).sqrt();
        let b_s = b_p - b_l;
        let x_par = -b_p / (g_l * g_l + b_p * b_p);
        ("shunt_then_series", b_s, -x_par)
    } else {
        let x_p = (r * z0 - r * r).max(0.0).sqrt();
        let x_s = x_p - z_im;
        let b_ser = -x_p / (r * r + x_p * x_p);
        ("series_then_shunt", -b_ser, x_s)
    };
    let mut l_nh = 0.0;
    let mut c_pf = 0.0;
    if x_ser > 0.0 {
        l_nh = (x_ser / w) * 1e9;
    } else if x_ser < 0.0 {
        c_pf = (-1.0 / (w * x_ser)) * 1e12;
    }
    if b_shunt > 0.0 && c_pf == 0.0 {
        c_pf = (b_shunt / w) * 1e12;
    } else if b_shunt < 0.0 && l_nh == 0.0 {
        l_nh = (-1.0 / (w * b_shunt)) * 1e9;
    }
    LMatchSuggestion {
        topology: String::from(topology),
        freq_mhz,
        z_in_ohm: [r, z_im],
        l_nh: (l_nh * 1000.0).round() / 1000.0,
        c_pf: (c_pf * 1000.0).round() / 1000.0,
        matched_s11_db: None,
    }
}

/// Evaluates all deterministic RF keepout, harmonic desense, and `openEMS`/`scikit-rf` checks.
#[must_use]
pub fn evaluate_rf(bundle: &RfBundle, strict: bool) -> (VerifierReport, RfProofGraph) {
    let start = Instant::now();
    let mut diags = Vec::new();
    let mut keepout_hits = Vec::new();
    let mut harmonic_hits = Vec::new();
    let mut keepouts_checked = 0usize;
    let mut harmonics_checked = 0usize;
    let mut bands_evaluated = 0usize;

    // 1. ANTENNA_KEEPOUT_VIOLATION (CLEARANCE, L1)
    if let Some(mech) = &bundle.mechanical {
        let board_box =
            polygon_aabb_3d(&mech.board_outline_mm.outer_polygon, mech.pcb_thickness_mm);
        for ko in mech.antenna_keepouts.as_deref().unwrap_or(&[]) {
            keepouts_checked += 1;

            // keepouts_3d
            for k3 in &mech.keepouts_3d {
                let mat = classify_keepout_material(&k3.refdes);
                if ko.banned_materials.contains(&mat)
                    && aabb_strict_overlap(&ko.bbox_mm, &k3.bbox_mm)
                {
                    keepout_hits.push(KeepoutHit {
                        keepout_id: ko.id.clone(),
                        offender_id: k3.refdes.clone(),
                        material: String::from(material_label(mat)),
                    });
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::Clearance,
                            "ANTENNA_KEEPOUT_VIOLATION",
                            format!("{}:{}", ko.id, k3.refdes),
                            format!(
                                "Keepout `{}` bans `{}` but component `{}` overlaps its 3D volume.",
                                ko.id,
                                material_label(mat),
                                k3.refdes
                            ),
                            "Relocate the offending part outside the antenna keepout or narrow its envelope.",
                        ),
                        Some(HardwareLocation {
                            refdes: Some(k3.refdes.clone()),
                            layer: Some(k3.layer.clone()),
                            bbox_mm: Some(k3.bbox_mm),
                            ..HardwareLocation::default()
                        }),
                        None,
                        None,
                        Some(SuggestedFix {
                            action: String::from("move_outside_antenna_keepout"),
                            params: json!({ "keepout_id": ko.id, "offender": k3.refdes }),
                            target_file: None,
                        }),
                    ));
                }
            }

            // emi_shield_cans
            if ko.banned_materials.contains(&BannedMaterial::EmiShield) {
                for can in mech.emi_shield_cans.as_deref().unwrap_or(&[]) {
                    if aabb_strict_overlap(&ko.bbox_mm, &can.bbox_mm) {
                        keepout_hits.push(KeepoutHit {
                            keepout_id: ko.id.clone(),
                            offender_id: can.id.clone(),
                            material: String::from("emi_shield"),
                        });
                        diags.push(with_details(
                            make_error(
                                DiagnosticCode::Clearance,
                                "ANTENNA_KEEPOUT_VIOLATION",
                                format!("{}:{}", ko.id, can.id),
                                format!(
                                    "Keepout `{}` bans `emi_shield` but shield can `{}` overlaps it.",
                                    ko.id, can.id
                                ),
                                "Trim or shift the EMI shield can clear of the antenna keepout.",
                            ),
                            Some(HardwareLocation {
                                bbox_mm: Some(can.bbox_mm),
                                ..HardwareLocation::default()
                            }),
                            None,
                            None,
                            None,
                        ));
                    }
                }
            }

            // mounting_holes (steel fasteners)
            if ko.banned_materials.contains(&BannedMaterial::SteelFastener) {
                for hole in &mech.mounting_holes {
                    let r = hole.keepout_d_mm * 0.5;
                    let hole_box = [
                        hole.center_mm[0] - r,
                        hole.center_mm[1] - r,
                        -mech.pcb_thickness_mm,
                        hole.center_mm[0] + r,
                        hole.center_mm[1] + r,
                        0.0,
                    ];
                    if aabb_strict_overlap(&ko.bbox_mm, &hole_box) {
                        keepout_hits.push(KeepoutHit {
                            keepout_id: ko.id.clone(),
                            offender_id: hole.id.clone(),
                            material: String::from("steel_fastener"),
                        });
                        diags.push(with_details(
                            make_error(
                                DiagnosticCode::Clearance,
                                "ANTENNA_KEEPOUT_VIOLATION",
                                format!("{}:{}", ko.id, hole.id),
                                format!(
                                    "Keepout `{}` bans `steel_fastener` but mounting hole `{}` enters it.",
                                    ko.id, hole.id
                                ),
                                "Move mounting fastener outside the RF keepout or switch to a non-conductive standoff.",
                            ),
                            Some(HardwareLocation {
                                bbox_mm: Some(hole_box),
                                ..HardwareLocation::default()
                            }),
                            None,
                            None,
                            None,
                        ));
                    }
                }
            }

            // PCB copper outline
            if ko.banned_materials.contains(&BannedMaterial::Copper)
                && let Some(pcb_box) = board_box
                && aabb_strict_overlap(&ko.bbox_mm, &pcb_box)
            {
                keepout_hits.push(KeepoutHit {
                    keepout_id: ko.id.clone(),
                    offender_id: String::from("board_outline_mm"),
                    material: String::from("copper"),
                });
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::Clearance,
                        "ANTENNA_KEEPOUT_VIOLATION",
                        format!("{}:board_outline_mm", ko.id),
                        format!(
                            "Keepout `{}` bans `copper` but PCB outline overlaps its 3D volume.",
                            ko.id
                        ),
                        "Pull back PCB copper/ground planes behind the antenna keepout boundary.",
                    ),
                    Some(HardwareLocation {
                        bbox_mm: Some(pcb_box),
                        ..HardwareLocation::default()
                    }),
                    None,
                    None,
                    None,
                ));
            }
        }
    }

    // 2. RF_HARMONIC_DESENSE (COLLISION, L1)
    if let Some(budget) = &bundle.budget {
        for clk in bundle.intent.clock_harmonics_mhz.as_deref().unwrap_or(&[]) {
            for order in 1..=clk.max_order {
                harmonics_checked += 1;
                let f_harm = clk.fundamental_mhz * f64::from(order);
                for band in &budget.rf_bands {
                    if f_harm >= band.freq_low_mhz && f_harm <= band.freq_high_mhz {
                        harmonic_hits.push(HarmonicHit {
                            source_id: clk.source_id.clone(),
                            fundamental_mhz: clk.fundamental_mhz,
                            order,
                            harmonic_mhz: f_harm,
                            band_id: band.band_id.clone(),
                        });
                        diags.push(with_details(
                            make_error(
                                DiagnosticCode::Collision,
                                "RF_HARMONIC_DESENSE",
                                format!("{}:{}", clk.source_id, band.band_id),
                                format!(
                                    "Clock `{}` harmonic #{order} ({f_harm:.2} MHz) lands inside RF band `{}` ({:.2}-{:.2} MHz).",
                                    clk.source_id, band.band_id, band.freq_low_mhz, band.freq_high_mhz
                                ),
                                "Shift fundamental frequency, enable spread-spectrum clocking, or add RF shield/filtering.",
                            ),
                            None,
                            Some(f_harm),
                            Some(band.freq_low_mhz),
                            Some(SuggestedFix {
                                action: String::from("mitigate_harmonic_desense"),
                                params: json!({
                                    "source_id": clk.source_id,
                                    "order": order,
                                    "harmonic_mhz": f_harm,
                                    "band_id": band.band_id
                                }),
                                target_file: None,
                            }),
                        ));
                    }
                }
            }
        }

        for rail in &bundle.intent.power_rails {
            if let Some(f_sw) = rail.switching_freq_mhz {
                for order in 1..=5_u32 {
                    harmonics_checked += 1;
                    let f_harm = f_sw * f64::from(order);
                    for band in &budget.rf_bands {
                        if f_harm >= band.freq_low_mhz && f_harm <= band.freq_high_mhz {
                            harmonic_hits.push(HarmonicHit {
                                source_id: rail.rail_id.clone(),
                                fundamental_mhz: f_sw,
                                order,
                                harmonic_mhz: f_harm,
                                band_id: band.band_id.clone(),
                            });
                            diags.push(with_details(
                                make_error(
                                    DiagnosticCode::Collision,
                                    "RF_HARMONIC_DESENSE",
                                    format!("{}:{}", rail.rail_id, band.band_id),
                                    format!(
                                        "Switching rail `{}` harmonic #{order} ({f_harm:.2} MHz) lands inside RF band `{}`.",
                                        rail.rail_id, band.band_id
                                    ),
                                    "Change buck switching frequency or add shielded inductor + pi filter.",
                                ),
                                None,
                                Some(f_harm),
                                Some(band.freq_low_mhz),
                                None,
                            ));
                        }
                    }
                }
            }
        }

        // 3–6. Simulation result checks against PhoneBudget.rf_bands[]
        if let Some(sim) = &bundle.sim_results {
            for metric in &sim.bands {
                let Some(band) = budget.rf_bands.iter().find(|b| b.band_id == metric.band_id)
                else {
                    continue;
                };
                bands_evaluated += 1;

                // 3. RF_S11_OUT_OF_BAND
                if metric.s11_max_db > band.s11_max_db {
                    let match_sug = metric.suggested_match.clone().or_else(|| {
                        let z = metric.z_in_mid_ohm?;
                        let f_mid = 0.5 * (band.freq_low_mhz + band.freq_high_mhz);
                        Some(suggest_l_match(z[0], z[1], 50.0, f_mid))
                    });
                    let fix_params = serde_json::to_value(&match_sug).unwrap_or_else(|_| json!({}));
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::ScaleIntegrity,
                            "RF_S11_OUT_OF_BAND",
                            format!("rf.{}.s11", band.band_id),
                            format!(
                                "Band `{}` worst-case S11 ({:.2} dB) exceeds limit ({:.2} dB).",
                                band.band_id, metric.s11_max_db, band.s11_max_db
                            ),
                            "Tune antenna length/slit or insert the suggested L-section matching network.",
                        ),
                        None,
                        Some(metric.s11_max_db),
                        Some(band.s11_max_db),
                        Some(SuggestedFix {
                            action: String::from("apply_rf_match"),
                            params: fix_params,
                            target_file: None,
                        }),
                    ));
                }

                // 4. RF_EFFICIENCY_LOW
                if metric.efficiency_db < band.min_efficiency_db {
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::ScaleIntegrity,
                            "RF_EFFICIENCY_LOW",
                            format!("rf.{}.efficiency", band.band_id),
                            format!(
                                "Band `{}` radiated efficiency ({:.2} dB) is below minimum ({:.2} dB).",
                                band.band_id, metric.efficiency_db, band.min_efficiency_db
                            ),
                            "Increase ground clearance, widen RF slit, or reduce lossy components near feed.",
                        ),
                        None,
                        Some(metric.efficiency_db),
                        Some(band.min_efficiency_db),
                        None,
                    ));
                }

                // 5. RF_ISOLATION_LOW
                if let Some(iso_db) = metric.isolation_db
                    && iso_db < band.min_isolation_db
                {
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::Clearance,
                            "RF_ISOLATION_LOW",
                            format!("rf.{}.isolation", band.band_id),
                            format!(
                                "Band `{}` antenna isolation ({:.2} dB) is below minimum ({:.2} dB).",
                                band.band_id, iso_db, band.min_isolation_db
                            ),
                            "Increase antenna spacing, rotate polarization, or add decoupling stub/ground fence.",
                        ),
                        None,
                        Some(iso_db),
                        Some(band.min_isolation_db),
                        None,
                    ));
                }

                // 6. RF_SAR_LIMIT_EXCEEDED
                if let Some(sar) = metric.sar_w_per_kg
                    && sar > band.sar_max_w_per_kg
                {
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::Clipping,
                            "RF_SAR_LIMIT_EXCEEDED",
                            format!("rf.{}.sar", band.band_id),
                            format!(
                                "Band `{}` SAR ({:.3} W/kg) exceeds regulatory limit ({:.3} W/kg).",
                                band.band_id, sar, band.sar_max_w_per_kg
                            ),
                            "Back off TX power, move feed away from head/ear region, or adjust antenna pattern.",
                        ),
                        None,
                        Some(sar),
                        Some(band.sar_max_w_per_kg),
                        None,
                    ));
                }
            }
        }
    }

    if let Some(launch) = &bundle.sma_launch {
        for (field, measured) in [
            ("trace_width_mm", launch.trace_width_mm),
            ("gap_mm", launch.gap_mm),
        ] {
            if !measured.is_finite() || measured <= 0.0 {
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ScaleIntegrity,
                        None,
                        format!("sma_launch.{field}"),
                        "GCPW launch width and gap must be positive.",
                        "Supply the fabricated center-trace width and coplanar gap in mm.",
                    ),
                    None,
                    Some(measured),
                    Some(0.0),
                    None,
                ));
            }
        }
        if !launch.s11_db.is_finite() || launch.s11_db > -15.0 {
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ScaleIntegrity,
                    "RF_S11_OUT_OF_BAND",
                    "sma_launch.s11_db",
                    "GCPW SMA launch S11 must be at most -15 dB across the checked band.",
                    "Retune the launch and remeasure its worst-case S11.",
                ),
                None,
                Some(launch.s11_db),
                Some(-15.0),
                None,
            ));
        }
        if !(45.0..=55.0).contains(&launch.z0_ohm) {
            diags.push(with_details(
                make_error(DiagnosticCode::ScaleIntegrity, None, "sma_launch.z0_ohm",
                    "GCPW SMA launch Z0 must be 45–55 Ω (50 Ω ±10%).",
                    "Verify the trace width, coplanar gap, and dielectric stackup against the target impedance."),
                None, Some(launch.z0_ohm), Some(if launch.z0_ohm < 45.0 { 45.0 } else { 55.0 }), None,
            ));
        }
        if let Some(clearance) = launch.cutout_clearance_mm
            && (!clearance.is_finite() || clearance < 0.0)
        {
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Clearance,
                    None,
                    "sma_launch.cutout_clearance_mm",
                    "GCPW SMA launch must clear the cutout without overlap.",
                    "Adjust the cutout or the launch position and measure the closest clearance.",
                ),
                None,
                Some(clearance),
                Some(0.0),
                None,
            ));
        }
    }

    let keepout_clean = keepout_hits.is_empty();
    let coexistence_clean = harmonic_hits.is_empty();
    let elapsed_ms = u64::try_from(start.elapsed().as_millis()).unwrap_or(u64::MAX);
    let mut report = VerifierReport::from_diagnostics(TOOL_NAME, strict, Some(elapsed_ms), diags);
    report
        .metrics
        .insert(String::from("keepouts_checked"), json!(keepouts_checked));
    report
        .metrics
        .insert(String::from("harmonics_checked"), json!(harmonics_checked));
    report
        .metrics
        .insert(String::from("bands_evaluated"), json!(bands_evaluated));
    report
        .facts
        .insert(String::from("keepout_clean"), json!(keepout_clean));
    report
        .facts
        .insert(String::from("coexistence_clean"), json!(coexistence_clean));

    if let Some(launch) = &bundle.sma_launch {
        report
            .facts
            .insert(String::from("sma_launch"), json!(launch));
    }
    let solver_backend = bundle.sim_results.as_ref().map(|s| {
        if let Some(ms) = s.elapsed_ms {
            report
                .metrics
                .insert(String::from("openems_elapsed_ms"), json!(ms));
        }
        if let Some(cells) = s.mesh_cells {
            report
                .metrics
                .insert(String::from("openems_mesh_cells"), json!(cells));
        }
        report
            .facts
            .insert(String::from("solver_backend"), json!(s.solver));
        s.solver.clone()
    });

    let proof = RfProofGraph {
        board_id: bundle.intent.board_id.clone(),
        keepouts_checked,
        keepout_hits,
        harmonics_checked,
        harmonic_hits,
        bands_evaluated,
        keepout_clean,
        coexistence_clean,
        solver_backend,
        sim_bands: bundle
            .sim_results
            .as_ref()
            .map(|s| s.bands.clone())
            .unwrap_or_default(),
    };

    (report, proof)
}
