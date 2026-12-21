//! Strongly typed `schemas/electrical-intent.schema.json` contract (`0.1.0`).

use serde::{Deserialize, Serialize};

use crate::budget::KillSwitchDomain;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Instance {
    pub hierarchical_id: String,
    pub refdes: String,
    pub uuid: String,
    pub mpn: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub truth_sha256: Option<String>,
    pub trust_domain: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub power_mw_sustained: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub power_mw_burst: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PowerRail {
    pub rail_id: String,
    pub source_ref: String,
    pub v_nom_v: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub v_tol_pct: Option<f64>,
    pub i_rated_ma: f64,
    pub load_ma_steady: f64,
    pub load_ma_burst: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_ir_drop_pct: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub switching_freq_mhz: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sinks: Option<Vec<String>>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SequencingMechanism {
    Pgood,
    EcGpio,
    RcDelay,
    PmicInternal,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SequencingEdge {
    pub from_rail: String,
    pub to_rail: String,
    pub mechanism: SequencingMechanism,
    pub delay_ms: f64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BatteryProtection {
    pub ovp: bool,
    pub uvp: bool,
    pub ocp: bool,
    pub ntc_jeita: bool,
    pub secondary_protector: bool,
    pub usb_pd_ovp_clamp: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HighSpeedProtocol {
    Lpddr4x,
    Lpddr5,
    Ufs,
    Emmc,
    MipiDsi,
    MipiCsi2,
    Usb2,
    Usb3,
    Pcie,
    Sdio,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DiffPair {
    pub net_p: String,
    pub net_n: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HighSpeedBus {
    pub bus_id: String,
    pub protocol: HighSpeedProtocol,
    pub z0_ohm: f64,
    pub max_skew_ps: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max_uncoupled_mm: Option<f64>,
    pub diff_pairs: Vec<DiffPair>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ClockHarmonic {
    pub source_id: String,
    pub fundamental_mhz: f64,
    pub max_order: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MatchingTopology {
    Pi,
    T,
    L,
    Direct,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RfChain {
    pub chain_id: String,
    pub antenna_id: String,
    pub radio_ref: String,
    pub z0_ohm: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub matching_topology: Option<MatchingTopology>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sparam_ref: Option<String>,
    pub bands: Vec<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TrustDomainClass {
    ApRichOs,
    RootOfTrust,
    EmbeddedController,
    Baseband,
    WifiBt,
    Gnss,
    SensorsAv,
    ExternalIo,
    Debug,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrustDomain {
    pub domain_id: String,
    pub class: TrustDomainClass,
    pub untrusted: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BusType {
    Usb2,
    Usb3,
    Pcie,
    Spi,
    I2c,
    Uart,
    I2s,
    MipiCsi2,
    MipiDsi,
    Gpio,
    Sdio,
    Jtag,
    Swd,
}

impl BusType {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Usb2 => "usb2",
            Self::Usb3 => "usb3",
            Self::Pcie => "pcie",
            Self::Spi => "spi",
            Self::I2c => "i2c",
            Self::Uart => "uart",
            Self::I2s => "i2s",
            Self::MipiCsi2 => "mipi_csi2",
            Self::MipiDsi => "mipi_dsi",
            Self::Gpio => "gpio",
            Self::Sdio => "sdio",
            Self::Jtag => "jtag",
            Self::Swd => "swd",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LayerClass {
    BuriedShielded,
    Inner,
    Outer,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BusLink {
    pub link_id: String,
    pub from_domain: String,
    pub to_domain: String,
    pub bus_type: BusType,
    pub dma_capable: bool,
    pub iommu_gated: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub layer_class: Option<LayerClass>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub shared_bus_address: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KillSwitch {
    pub switch_id: String,
    pub domain: KillSwitchDomain,
    pub cut_rails: Vec<String>,
    pub isolated_signals: Vec<String>,
    pub unisolated_signals: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ec_telemetry_readonly: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RotBootChain {
    pub rot_ref: String,
    pub ap_ref: String,
    pub measured_boot: bool,
    pub anti_rollback_counters: bool,
    pub debug_fuse_locked: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub boot_flash_layer: Option<LayerClass>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PinmuxAssignment {
    pub pad_id: String,
    pub peripheral: String,
    pub signal: String,
    pub bank_rail: String,
    pub peer_io_v: f64,
    pub mux_mode: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bus_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub i2c_addr_7bit: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ElectricalIntent {
    pub schema_version: String,
    pub board_id: String,
    pub source_sha256: String,
    pub instances: Vec<Instance>,
    pub power_rails: Vec<PowerRail>,
    pub sequencing_edges: Vec<SequencingEdge>,
    pub battery_protection: BatteryProtection,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub high_speed_buses: Option<Vec<HighSpeedBus>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub clock_harmonics_mhz: Option<Vec<ClockHarmonic>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rf_chains: Option<Vec<RfChain>>,
    pub trust_domains: Vec<TrustDomain>,
    pub bus_links: Vec<BusLink>,
    pub kill_switches: Vec<KillSwitch>,
    pub rot_boot_chain: RotBootChain,
    pub pinmux_assignments: Vec<PinmuxAssignment>,
}
