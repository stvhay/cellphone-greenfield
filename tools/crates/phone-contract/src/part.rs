//! Strongly typed `schemas/part-record.schema.json` contract (`0.1.0`).

use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MountingKind {
    Smd,
    Bga,
    Lga,
    Qfn,
    M2,
    ThroughHole,
    Fpc,
    Module,
    Other,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackageInfo {
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pin_count: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pitch_mm: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub body_mm: Option<[f64; 3]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mounting: Option<MountingKind>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LifecycleStatus {
    Active,
    Nrnd,
    Ltb,
    Eol,
    Obsolete,
    Preview,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ComplianceInfo {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rohs: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reach: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub aec_q: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ParametricSpec {
    pub key: String,
    pub value: Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PriceBreak {
    pub qty: u64,
    pub unit_price_usd: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DistributorOffer {
    pub distributor: String,
    pub sku: String,
    pub in_stock_qty: u64,
    pub moq: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lead_time_days: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub currency: Option<String>,
    pub price_breaks: Vec<PriceBreak>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PartAssets {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub datasheet_url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub step_url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub symbol_url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub footprint_url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sparam_url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bsdl_url: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AlternatePart {
    pub mpn: String,
    pub manufacturer: String,
    pub verified: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PartProvenance {
    pub source_tool: String,
    pub snapshot_sha256: String,
    pub fetched_at_utc: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PartRecord {
    pub schema_version: String,
    pub mpn: String,
    pub manufacturer: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub description: Option<String>,
    pub category: String,
    pub package: PackageInfo,
    pub lifecycle: LifecycleStatus,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub compliance: Option<ComplianceInfo>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub parametric_specs: Option<Vec<ParametricSpec>>,
    pub offers: Vec<DistributorOffer>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub assets: Option<PartAssets>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pin_compatible_alternates: Option<Vec<AlternatePart>>,
    pub provenance: PartProvenance,
}
