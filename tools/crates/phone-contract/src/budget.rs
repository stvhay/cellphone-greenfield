//! Strongly typed `schemas/phone-budget.schema.json` contract (`0.1.0`).

use serde::{Deserialize, Serialize};

use crate::truth::{BlobSeverity, ComponentRole};

/// Five-tier silicon openness policy (`O0` most open → `O4` opaque black-box).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum OpennessTier {
    O0,
    O1,
    O2,
    O3,
    O4,
}

impl OpennessTier {
    #[must_use]
    pub const fn rank(self) -> u8 {
        match self {
            Self::O0 => 0,
            Self::O1 => 1,
            Self::O2 => 2,
            Self::O3 => 3,
            Self::O4 => 4,
        }
    }

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::O0 => "O0",
            Self::O1 => "O1",
            Self::O2 => "O2",
            Self::O3 => "O3",
            Self::O4 => "O4",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum KillSwitchDomain {
    Cellular,
    WifiBt,
    Microphone,
    Camera,
    Gnss,
}

impl KillSwitchDomain {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Cellular => "cellular",
            Self::WifiBt => "wifi_bt",
            Self::Microphone => "microphone",
            Self::Camera => "camera",
            Self::Gnss => "gnss",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MaxOpennessTier {
    pub application_processor: OpennessTier,
    pub root_of_trust: OpennessTier,
    pub embedded_controller: OpennessTier,
    pub cellular_baseband: OpennessTier,
    pub wifi_bt_radio: OpennessTier,
}

/// Explicit ADR-backed exception allowing a bounded binary blob (ADR 0006).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BlobException {
    pub role: ComponentRole,
    pub blob_name_pattern: String,
    pub max_severity: BlobSeverity,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub allow_non_redistributable_eula: Option<bool>,
    pub adr_ref: String,
    pub justification: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SecurityPolicy {
    pub max_openness_tier: MaxOpennessTier,
    pub require_baseband_isolation: bool,
    pub required_kill_switches: Vec<KillSwitchDomain>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_killswitch_leak_ua: Option<f64>,
    pub require_discrete_open_rot: bool,
    pub require_production_debug_lock: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub allowed_blob_exceptions: Option<Vec<BlobException>>,
}

impl SecurityPolicy {
    /// Locked v1 reference phone policy matching `examples/phone-v1.budget.json`.
    #[must_use]
    pub fn v1_default() -> Self {
        Self {
            max_openness_tier: MaxOpennessTier {
                application_processor: OpennessTier::O1,
                root_of_trust: OpennessTier::O0,
                embedded_controller: OpennessTier::O1,
                cellular_baseband: OpennessTier::O2,
                wifi_bt_radio: OpennessTier::O2,
            },
            require_baseband_isolation: true,
            required_kill_switches: vec![
                KillSwitchDomain::Cellular,
                KillSwitchDomain::WifiBt,
                KillSwitchDomain::Microphone,
                KillSwitchDomain::Camera,
                KillSwitchDomain::Gnss,
            ],
            max_killswitch_leak_ua: Some(50.0),
            require_discrete_open_rot: true,
            require_production_debug_lock: true,
            allowed_blob_exceptions: None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Envelope {
    pub x_max_mm: f64,
    pub y_max_mm: f64,
    pub z_max_mm: f64,
    pub min_clearance_mm: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ZStackupLayer {
    pub layer_id: String,
    pub nominal_mm: f64,
    pub tol_plus_mm: f64,
    pub tol_minus_mm: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MassSubsystem {
    pub name: String,
    pub mass_g: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MassBudget {
    pub max_g: f64,
    pub subsystems: Vec<MassSubsystem>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BomBudget {
    pub target_unit_usd: f64,
    pub max_unit_usd: f64,
    pub volume_tier: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub includes_pcba: Option<bool>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BatteryChemistry {
    LiPo,
    LiIon,
    LiFv,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BatterySpec {
    pub chemistry: BatteryChemistry,
    pub min_capacity_mah: f64,
    pub nominal_v: f64,
    pub max_charge_v: f64,
    pub replaceable: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_charge_a: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PowerProfile {
    pub state: String,
    pub avg_power_mw: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub peak_power_mw: Option<f64>,
    pub min_runtime_hours: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ThermalLimits {
    pub ambient_ref_degc: f64,
    pub skin_max_degc: f64,
    pub batt_charge_max_degc: f64,
    pub junction_sustained_max_degc: f64,
    pub junction_burst_max_degc: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum SarAveraging {
    #[serde(rename = "1g_fcc")]
    OneGramFcc,
    #[serde(rename = "10g_ce")]
    TenGramCe,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RfBand {
    pub band_id: String,
    pub freq_low_mhz: f64,
    pub freq_high_mhz: f64,
    pub s11_max_db: f64,
    pub min_efficiency_db: f64,
    pub min_isolation_db: f64,
    pub sar_max_w_per_kg: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sar_averaging: Option<SarAveraging>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum StackupType {
    #[serde(rename = "through_hole")]
    ThroughHole,
    #[serde(rename = "1+N+1")]
    OnePlusNPlusOne,
    #[serde(rename = "2+N+2")]
    TwoPlusNPlusTwo,
    #[serde(rename = "any_layer_hdi")]
    AnyLayerHdi,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FabProfile {
    pub vendor_class: String,
    pub layer_count: u32,
    pub stackup_type: StackupType,
    pub board_thickness_mm: f64,
    pub min_trace_mm: f64,
    pub min_space_mm: f64,
    pub min_microvia_drill_mm: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub min_annular_ring_mm: Option<f64>,
    pub vippo_allowed: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PhoneBudget {
    pub schema_version: String,
    pub device_id: String,
    pub revision: String,
    pub units: String,
    pub envelope: Envelope,
    pub z_stackup: Vec<ZStackupLayer>,
    pub mass_budget: MassBudget,
    pub bom_budget: BomBudget,
    pub battery: BatterySpec,
    pub power_profiles: Vec<PowerProfile>,
    pub thermal_limits: ThermalLimits,
    pub rf_bands: Vec<RfBand>,
    pub security_policy: SecurityPolicy,
    pub fab_profile: FabProfile,
}
