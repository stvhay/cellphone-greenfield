//! Standardized `sculta-lint`-compatible diagnostic envelope and registry.
//!
//! Matches `schemas/verifier-report.schema.json` and preserves exact 25/25
//! `sculta-lint::DiagnosticCode` parity plus optional domain `subcode`,
//! extended hardware `location`, and machine-applicable `suggested_fix`.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

/// Diagnostic severity level within the standardized lint envelope.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Severity {
    /// Structural invariant failure; triggers CoW rollback when `strict=true`.
    Error,
    /// Non-fatal policy or hygiene warning.
    Warning,
}

/// Canonical 25 `sculta-lint::DiagnosticCode` variants (`SCREAMING_SNAKE_CASE`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum DiagnosticCode {
    Overflow,
    Collision,
    Contrast,
    Clearance,
    NearGap,
    Unconnected,
    ErcError,
    DrcError,
    Clipping,
    Timing,
    Occlusion,
    Phase,
    Loudness,
    SeamDiscontinuity,
    Typography,
    Alignment,
    AssetIntegrity,
    Overconstrained,
    Crossing,
    Legibility,
    Reproducibility,
    ScaleIntegrity,
    EvidenceCompleteness,
    PerceptualEncoding,
    DataInkHygiene,
}

impl DiagnosticCode {
    /// Exact ordered list of all 25 canonical codes.
    pub const ALL: [Self; 25] = [
        Self::Overflow,
        Self::Collision,
        Self::Contrast,
        Self::Clearance,
        Self::NearGap,
        Self::Unconnected,
        Self::ErcError,
        Self::DrcError,
        Self::Clipping,
        Self::Timing,
        Self::Occlusion,
        Self::Phase,
        Self::Loudness,
        Self::SeamDiscontinuity,
        Self::Typography,
        Self::Alignment,
        Self::AssetIntegrity,
        Self::Overconstrained,
        Self::Crossing,
        Self::Legibility,
        Self::Reproducibility,
        Self::ScaleIntegrity,
        Self::EvidenceCompleteness,
        Self::PerceptualEncoding,
        Self::DataInkHygiene,
    ];

    /// Canonical `SCREAMING_SNAKE_CASE` string representation.
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Overflow => "OVERFLOW",
            Self::Collision => "COLLISION",
            Self::Contrast => "CONTRAST",
            Self::Clearance => "CLEARANCE",
            Self::NearGap => "NEAR_GAP",
            Self::Unconnected => "UNCONNECTED",
            Self::ErcError => "ERC_ERROR",
            Self::DrcError => "DRC_ERROR",
            Self::Clipping => "CLIPPING",
            Self::Timing => "TIMING",
            Self::Occlusion => "OCCLUSION",
            Self::Phase => "PHASE",
            Self::Loudness => "LOUDNESS",
            Self::SeamDiscontinuity => "SEAM_DISCONTINUITY",
            Self::Typography => "TYPOGRAPHY",
            Self::Alignment => "ALIGNMENT",
            Self::AssetIntegrity => "ASSET_INTEGRITY",
            Self::Overconstrained => "OVERCONSTRAINED",
            Self::Crossing => "CROSSING",
            Self::Legibility => "LEGIBILITY",
            Self::Reproducibility => "REPRODUCIBILITY",
            Self::ScaleIntegrity => "SCALE_INTEGRITY",
            Self::EvidenceCompleteness => "EVIDENCE_COMPLETENESS",
            Self::PerceptualEncoding => "PERCEPTUAL_ENCODING",
            Self::DataInkHygiene => "DATA_INK_HYGIENE",
        }
    }
}

/// Optional source, 2D, and 3D hardware coordinates for a diagnostic.
#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HardwareLocation {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub page: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub line: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bbox: Option<[f64; 4]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub layer: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub net: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub refdes: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bbox_mm: Option<[f64; 6]>,
}

/// Machine-applicable remediation suggestion attached to a diagnostic.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SuggestedFix {
    pub action: String,
    pub params: Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target_file: Option<String>,
}

/// Single deterministic structural or policy diagnostic entry.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Diagnostic {
    pub code: DiagnosticCode,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub subcode: Option<String>,
    pub severity: Severity,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub location: Option<HardwareLocation>,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub measured: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub limit: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub hint: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub suggested_fix: Option<SuggestedFix>,
}

/// Diagnostic counts and optional timing summary.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LintSummary {
    pub errors: usize,
    pub warnings: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub elapsed_ms: Option<u64>,
}

/// Wire-compatible `sculta-lint::LintReport` / `verifier-report.schema.json` envelope.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VerifierReport {
    pub ok: bool,
    pub strict_failed: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tool: Option<String>,
    pub summary: LintSummary,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub errors: Vec<Diagnostic>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub warnings: Vec<Diagnostic>,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub metrics: Map<String, Value>,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub facts: Map<String, Value>,
}

impl VerifierReport {
    /// Creates a clean report with zero errors and zero warnings.
    #[must_use]
    pub fn clean(tool: impl Into<String>) -> Self {
        Self {
            ok: true,
            strict_failed: false,
            tool: Some(tool.into()),
            summary: LintSummary {
                errors: 0,
                warnings: 0,
                elapsed_ms: None,
            },
            errors: Vec::new(),
            warnings: Vec::new(),
            metrics: Map::new(),
            facts: Map::new(),
        }
    }

    /// Partitions diagnostics into errors and warnings.
    #[must_use]
    pub fn from_diagnostics(
        tool: impl Into<String>,
        strict: bool,
        elapsed_ms: Option<u64>,
        diagnostics: Vec<Diagnostic>,
    ) -> Self {
        let mut errors = Vec::new();
        let mut warnings = Vec::new();
        for diag in diagnostics {
            match diag.severity {
                Severity::Error => errors.push(diag),
                Severity::Warning => warnings.push(diag),
            }
        }
        let ok = errors.is_empty();
        let strict_failed = !ok && strict;
        let summary = LintSummary {
            errors: errors.len(),
            warnings: warnings.len(),
            elapsed_ms,
        };
        Self {
            ok,
            strict_failed,
            tool: Some(tool.into()),
            summary,
            errors,
            warnings,
            metrics: Map::new(),
            facts: Map::new(),
        }
    }

    #[must_use]
    pub fn has_errors(&self) -> bool {
        !self.errors.is_empty()
    }

    #[must_use]
    pub fn is_clean(&self) -> bool {
        self.errors.is_empty() && self.warnings.is_empty()
    }

    /// Serializes according to the silent-when-clean rule (`CONTRACT.md` §1.2).
    #[must_use]
    pub fn to_compact_json(&self) -> Value {
        if self.is_clean() {
            let mut obj = Map::new();
            obj.insert(String::from("ok"), Value::Bool(true));
            obj.insert(String::from("strict_failed"), Value::Bool(false));
            obj.insert(
                String::from("summary"),
                json!({ "errors": 0, "warnings": 0 }),
            );
            if !self.metrics.is_empty() {
                obj.insert(String::from("metrics"), Value::Object(self.metrics.clone()));
            }
            if !self.facts.is_empty() {
                obj.insert(String::from("facts"), Value::Object(self.facts.clone()));
            }
            Value::Object(obj)
        } else {
            serde_json::to_value(self).unwrap_or_else(|_| {
                json!({
                    "ok": self.ok,
                    "strict_failed": self.strict_failed,
                    "summary": {
                        "errors": self.errors.len(),
                        "warnings": self.warnings.len(),
                    }
                })
            })
        }
    }
}
