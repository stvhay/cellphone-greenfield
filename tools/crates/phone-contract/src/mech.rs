//! Strongly typed `schemas/mechanical-contract.schema.json` contract (`0.1.0`).

use serde::{Deserialize, Serialize};

use crate::meta::Keepout3D;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BoardOutlineMm {
    pub outer_polygon: Vec<[f64; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cutouts: Option<Vec<Vec<[f64; 2]>>>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MountingHole {
    pub id: String,
    pub center_mm: [f64; 2],
    pub drill_d_mm: f64,
    pub keepout_d_mm: f64,
    pub plated: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DatumKind {
    UsbC,
    PowerButton,
    VolumeButton,
    KillSwitch,
    SimTray,
    RearCamera,
    FrontCamera,
    Microphone,
    Speaker,
    Earpiece,
    AntennaSlit,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum AxisDir {
    #[serde(rename = "+x")]
    PosX,
    #[serde(rename = "-x")]
    NegX,
    #[serde(rename = "+y")]
    PosY,
    #[serde(rename = "-y")]
    NegY,
    #[serde(rename = "+z")]
    PosZ,
    #[serde(rename = "-z")]
    NegZ,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExternalDatum {
    pub id: String,
    pub kind: DatumKind,
    pub center_mm: [f64; 3],
    pub axis: AxisDir,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub aperture_mm: Option<[f64; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tolerance_mm: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BannedMaterial {
    Copper,
    Aluminum,
    SteelFastener,
    EmiShield,
    Battery,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AntennaKeepout {
    pub id: String,
    pub bbox_mm: [f64; 6],
    pub banned_materials: Vec<BannedMaterial>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BoardLayerSide {
    Top,
    Bottom,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EmiShieldCan {
    pub id: String,
    pub bbox_mm: [f64; 6],
    pub layer: BoardLayerSide,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub grounded_fence_pitch_mm: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FpcRoute {
    pub id: String,
    pub from_ref: String,
    pub to_ref: String,
    pub min_bend_radius_mm: f64,
    pub actual_min_radius_mm: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub waypoints_mm: Option<Vec<[f64; 3]>>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AssemblyStep {
    pub step: u32,
    pub part_id: String,
    pub insertion_axis: AxisDir,
    pub serviceable: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tool: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UpstreamMetaSha256 {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mcad_sculta_meta: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ecad_sculta_meta: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MechanicalContract {
    pub schema_version: String,
    pub contract_id: String,
    pub units: String,
    pub coord_frame: String,
    pub pcb_thickness_mm: f64,
    pub board_outline_mm: BoardOutlineMm,
    pub mounting_holes: Vec<MountingHole>,
    pub external_datums: Vec<ExternalDatum>,
    pub keepouts_3d: Vec<Keepout3D>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub antenna_keepouts: Option<Vec<AntennaKeepout>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub emi_shield_cans: Option<Vec<EmiShieldCan>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fpc_routes: Option<Vec<FpcRoute>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub assembly_sequence: Option<Vec<AssemblyStep>>,
    pub upstream_meta_sha256: UpstreamMetaSha256,
}
