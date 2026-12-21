//! Strict `.sculta-meta.json` v1.0 sidecar compatibility types.

use std::collections::BTreeMap;
use std::fmt::Write as _;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

/// Current sidecar schema version string (strictly preserved at `"1.0"`).
pub const SCULTA_META_SCHEMA_VERSION: &str = "1.0";

/// Current version lockfile schema version string (strictly preserved at `"1.0"`).
pub const SCULTA_LOCK_SCHEMA_VERSION: &str = "1.0";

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

/// Validates an ISO-8601 calendar date (`YYYY-MM-DD`, year >= 1970) with Gregorian leap years.
#[must_use]
pub fn is_valid_iso_date(date: &str) -> bool {
    let bytes = date.as_bytes();
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return false;
    }
    let year_s = &date[0..4];
    let month_s = &date[5..7];
    let day_s = &date[8..10];
    if !(year_s.bytes().all(|b| b.is_ascii_digit())
        && month_s.bytes().all(|b| b.is_ascii_digit())
        && day_s.bytes().all(|b| b.is_ascii_digit()))
    {
        return false;
    }
    let (Ok(year), Ok(month), Ok(day)) = (
        year_s.parse::<u32>(),
        month_s.parse::<u32>(),
        day_s.parse::<u32>(),
    ) else {
        return false;
    };
    if year < 1970 || !(1..=12).contains(&month) || day == 0 {
        return false;
    }
    let is_leap = (year.is_multiple_of(4) && !year.is_multiple_of(100)) || year.is_multiple_of(400);
    let max_day = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if is_leap => 29,
        2 => 28,
        _ => return false,
    };
    day <= max_day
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

/// Locked entry inside [`VersionLockFile`] binding a finalized version to its date and hashes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct VersionLockEntry {
    /// Pinned ISO-8601 UTC date (`YYYY-MM-DD`).
    pub date: String,
    /// Hex SHA-256 of the primary source document at finalization.
    pub source_sha256: String,
    /// Optional hex SHA-256 digest of sorted referenced external assets and included files.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
}

/// Deterministic version lockfile (`<doc>.sculta-lock.json`) preventing silent mutation
/// of finalized artifacts and matching `sculta_meta::VersionLockFile` v1.0 wire format.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct VersionLockFile {
    /// Lockfile schema version (must equal [`SCULTA_LOCK_SCHEMA_VERSION`]).
    pub schema_version: String,
    /// Tool identifier that owns this lockfile (e.g., `"dfm-compliance-mcp"`, `"phone-orch"`).
    pub tool: String,
    /// Map of finalized version string -> locked date + provenance hashes.
    #[serde(default)]
    pub versions: BTreeMap<String, VersionLockEntry>,
}

impl VersionLockFile {
    /// Creates an empty version lockfile owned by `tool`.
    #[must_use]
    pub fn new(tool: impl Into<String>) -> Self {
        Self {
            schema_version: String::from(SCULTA_LOCK_SCHEMA_VERSION),
            tool: tool.into(),
            versions: BTreeMap::new(),
        }
    }

    /// Validates lockfile schema version, tool identity, and every locked version entry.
    pub fn validate(&self) -> Result<(), String> {
        if self.schema_version != SCULTA_LOCK_SCHEMA_VERSION {
            return Err(format!(
                "unsupported lock schema_version `{}`, expected `{SCULTA_LOCK_SCHEMA_VERSION}`",
                self.schema_version
            ));
        }
        if self.tool.trim().is_empty() {
            return Err(String::from("lockfile tool must not be empty"));
        }
        for (version, entry) in &self.versions {
            if version.trim().is_empty() {
                return Err(String::from("locked version key must not be empty"));
            }
            if entry.date.trim().is_empty() {
                return Err(format!(
                    "locked version `{version}` must specify a non-empty date"
                ));
            }
            if entry.source_sha256.trim().is_empty() {
                return Err(format!(
                    "locked version `{version}` must specify a non-empty source_sha256"
                ));
            }
        }
        Ok(())
    }

    /// Parses and validates a `.sculta-lock.json` payload from JSON text.
    pub fn from_json_str(raw: &str) -> Result<Self, String> {
        let parsed: Self = serde_json::from_str(raw).map_err(|e| e.to_string())?;
        parsed.validate()?;
        Ok(parsed)
    }

    /// Validates and serializes this lockfile as pretty JSON with a trailing newline.
    pub fn to_json_string(&self) -> Result<String, String> {
        self.validate()?;
        let mut json = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        json.push('\n');
        Ok(json)
    }

    /// Records `version` as finalized with `entry`.
    ///
    /// Idempotent when re-finalizing an identical `(date, source_sha256, assets_sha256)` entry,
    /// and rejects silently overwriting an existing finalized version with different content.
    pub fn record_finalized(
        &mut self,
        version: &str,
        entry: VersionLockEntry,
    ) -> Result<(), String> {
        let ver = version.trim();
        if ver.is_empty() {
            return Err(String::from("version must not be empty when finalizing"));
        }
        if entry.date.trim().is_empty() || entry.source_sha256.trim().is_empty() {
            return Err(format!(
                "finalized version `{ver}` requires non-empty date and source_sha256"
            ));
        }
        if let Some(existing) = self.versions.get(ver) {
            if existing == &entry {
                return Ok(());
            }
            return Err(format!(
                "Version `{ver}` is already finalized in lockfile (locked on {}); bump `version` for new edits.",
                existing.date
            ));
        }
        self.versions.insert(ver.to_owned(), entry);
        Ok(())
    }

    /// Verifies active artifact metadata and provenance hashes against any finalized entry for `version`.
    pub fn verify_against(
        &self,
        version: &str,
        status: &str,
        explicit_date: Option<&str>,
        source_sha256: &str,
        assets_sha256: Option<&str>,
    ) -> Result<Option<&VersionLockEntry>, String> {
        let Some(entry) = self.versions.get(version) else {
            return Ok(None);
        };

        if status != "final" {
            return Err(format!(
                "Version `{version}` is already finalized in lockfile (locked on {}); bump `version` for a new draft.",
                entry.date
            ));
        }

        if let Some(date) = explicit_date
            && date != entry.date
        {
            return Err(format!(
                "Version `{version}` is finalized with locked date `{}`, but source specifies `{date}`; bump `version` to change date.",
                entry.date
            ));
        }

        if entry.source_sha256 != source_sha256 || entry.assets_sha256.as_deref() != assets_sha256 {
            return Err(format!(
                "Version `{version}` is finalized (locked on {}) and its source or referenced assets changed; bump `version` and set status: \"draft\" to make edits.",
                entry.date
            ));
        }

        Ok(Some(entry))
    }
}
