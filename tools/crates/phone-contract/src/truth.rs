//! Strongly typed `schemas/component-truth.schema.json` contract (`0.1.0`).

use serde::{Deserialize, Serialize};

use crate::budget::OpennessTier;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ComponentRole {
    ApplicationProcessor,
    CellularBaseband,
    WifiBtRadio,
    GnssReceiver,
    RootOfTrust,
    EmbeddedController,
    Pmic,
    ChargerFuelGauge,
    PowerSwitch,
    BusIsolator,
    DisplayPanel,
    CameraSensor,
    AudioCodec,
    Memory,
    Storage,
    Sensor,
    Connector,
    Passive,
    Other,
}

/// Five-level binary blob severity ladder (ADR 0006).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum BlobSeverity {
    B0,
    B1,
    B2,
    B3,
    B4,
}

impl BlobSeverity {
    #[must_use]
    pub const fn rank(self) -> u8 {
        match self {
            Self::B0 => 0,
            Self::B1 => 1,
            Self::B2 => 2,
            Self::B3 => 3,
            Self::B4 => 4,
        }
    }

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::B0 => "B0",
            Self::B1 => "B1",
            Self::B2 => "B2",
            Self::B3 => "B3",
            Self::B4 => "B4",
        }
    }
}

/// Execution stage & privilege boundary of a binary blob (ADR 0006).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BlobExecutionStage {
    BootInitOnce,
    RuntimeIsolatedCoprocessor,
    RuntimeHostPrivileged,
    Unknown,
}

impl BlobExecutionStage {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::BootInitOnce => "boot_init_once",
            Self::RuntimeIsolatedCoprocessor => "runtime_isolated_coprocessor",
            Self::RuntimeHostPrivileged => "runtime_host_privileged",
            Self::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BlobEntry {
    pub name: String,
    pub redistributable: bool,
    pub signed: bool,
    pub purpose: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub severity: Option<BlobSeverity>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub execution_stage: Option<BlobExecutionStage>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target_unit: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub dma_capable: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sha256: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub license_spdx: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_url: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpennessInfo {
    pub tier: OpennessTier,
    pub nda_required: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub trm_public: Option<bool>,
    pub blobs: Vec<BlobEntry>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DriverState {
    Mainline,
    Partial,
    OutOfTree,
    Missing,
    NotApplicable,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DriverStatus {
    pub status: DriverState,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub since_version: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub driver_path: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DriversMatrix {
    pub linux_mainline: DriverStatus,
    pub uboot_mainline: DriverStatus,
    pub zephyr_mainline: DriverStatus,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub libcamera_supported: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PinDirection {
    Input,
    Output,
    Bidir,
    OpenDrain,
    PowerIn,
    PowerOut,
    Ground,
    Rf,
    Nc,
    Passive,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum DiffPolarity {
    P,
    N,
    #[serde(rename = "na")]
    Na,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CrossCheckSource {
    DatasheetPdf,
    Bsdl,
    Ibis,
    VendorPinmuxCsv,
    KicadOfficial,
    ManualVerified,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PinProvenance {
    pub source_sha256: String,
    pub page: u32,
    pub table_ref: String,
    pub cross_checked_via: Vec<CrossCheckSource>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PinEntry {
    pub pin_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ball_coord: Option<String>,
    pub name: String,
    pub direction: PinDirection,
    pub power_domain: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub abs_min_v: Option<f64>,
    pub abs_max_v: f64,
    pub active_low: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub esd_clamp_to_rail: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub diff_pair_group: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub diff_polarity: Option<DiffPolarity>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub strapping_role: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mux_functions: Option<Vec<String>>,
    pub provenance: PinProvenance,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RailRequirement {
    pub name: String,
    pub v_nom_v: f64,
    pub v_min_v: f64,
    pub v_max_v: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub i_typ_ma: Option<f64>,
    pub i_max_ma: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_ripple_mvpp: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SequencingDirection {
    PowerUp,
    PowerDown,
    Both,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ComponentSequencingEdge {
    pub before_rail: String,
    pub after_rail: String,
    pub min_delay_ms: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_delay_ms: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub direction: Option<SequencingDirection>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecouplingRule {
    pub pin_id: String,
    pub min_capacitance_uf: f64,
    pub max_distance_mm: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub dielectric: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ErratumSeverity {
    Critical,
    Major,
    Minor,
    Info,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ErratumEntry {
    pub erratum_id: String,
    pub severity: ErratumSeverity,
    pub summary: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub affected_peripherals: Option<Vec<String>>,
    pub mitigated: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mitigation: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BodyBoundsMm {
    pub courtyard_x_mm: f64,
    pub courtyard_y_mm: f64,
    pub max_height_mm: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub thermal_theta_ja_degc_per_w: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tj_max_degc: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TruthProvenance {
    pub source_tool: String,
    pub datasheet_sha256: String,
    pub revision: String,
    pub extracted_at_utc: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ComponentTruth {
    pub schema_version: String,
    pub mpn: String,
    pub manufacturer: String,
    pub role: ComponentRole,
    pub package: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub part_record_sha256: Option<String>,
    pub openness: OpennessInfo,
    pub drivers: DriversMatrix,
    pub pins: Vec<PinEntry>,
    pub power_rails: Vec<RailRequirement>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sequencing_edges: Option<Vec<ComponentSequencingEdge>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub decoupling_rules: Option<Vec<DecouplingRule>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub errata: Option<Vec<ErratumEntry>>,
    pub body_bounds_mm: BodyBoundsMm,
    pub provenance: TruthProvenance,
}
