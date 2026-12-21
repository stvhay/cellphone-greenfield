//! Strict `.sculta-meta.json` v1.0 sidecar compatibility types.

use std::collections::BTreeMap;
use std::fmt::Write as _;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

/// Current sidecar schema version string (strictly preserved at `"1.0"`).
pub const SCULTA_META_SCHEMA_VERSION: &str = "1.0";

/// Computes lowercase 64-hex SHA-256 of raw bytes.
#[must_use]
pub fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut hex = String::with_capacity(digest.len() * 2);
    for byte in digest {
        let _ = write!(hex, "{byte:02x}");
    }
    hex
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProducerMeta {
    pub tool: String,
    pub version: String,
    pub source_sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BoundsMeta {
    pub width: f64,
    pub height: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub intrinsic_px: Option<[u32; 2]>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SemanticAnchor {
    pub bbox: [f64; 4],
    #[serde(skip_serializing_if = "Option::is_none")]
    pub center: Option<[f64; 2]>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub ports: BTreeMap<String, [f64; 2]>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SafeZone {
    pub name: String,
    pub bbox: [f64; 4],
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimingCue {
    pub id: String,
    pub t_sec: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub label: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rms_db: Option<f64>,
}

/// Exact `sculta_meta::Keepout3D` structure (`{refdes, bbox_mm, layer}` only).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Keepout3D {
    pub refdes: String,
    pub bbox_mm: [f64; 6],
    pub layer: String,
}

/// Canonical `.sculta-meta.json` v1.0 sidecar.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ScultaMeta {
    pub schema_version: String,
    pub producer: ProducerMeta,
    pub artifact_path: String,
    pub format: String,
    pub units: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bounds: Option<BoundsMeta>,
    #[serde(default)]
    pub semantic_anchors: BTreeMap<String, SemanticAnchor>,
    #[serde(default)]
    pub palette_tokens: BTreeMap<String, String>,
    #[serde(default)]
    pub safe_zones: Vec<SafeZone>,
    #[serde(default)]
    pub timing_cues: Vec<TimingCue>,
    #[serde(default)]
    pub keepouts_3d: Vec<Keepout3D>,
}

impl ScultaMeta {
    /// Validates `schema_version == "1.0"` and required non-empty fields.
    pub fn validate(&self) -> Result<(), String> {
        if self.schema_version != SCULTA_META_SCHEMA_VERSION {
            return Err(format!(
                "unsupported schema_version `{}`, expected `{SCULTA_META_SCHEMA_VERSION}`",
                self.schema_version
            ));
        }
        if self.producer.tool.trim().is_empty()
            || self.producer.version.trim().is_empty()
            || self.producer.source_sha256.trim().is_empty()
            || self.artifact_path.trim().is_empty()
            || self.format.trim().is_empty()
            || self.units.trim().is_empty()
        {
            return Err(String::from("required .sculta-meta.json field is empty"));
        }
        Ok(())
    }

    /// Serializes validated sidecar as pretty JSON with trailing newline.
    pub fn to_json_string(&self) -> Result<String, String> {
        self.validate()?;
        let mut json = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        json.push('\n');
        Ok(json)
    }
}
