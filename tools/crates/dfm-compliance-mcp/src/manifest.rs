//! Deterministic fabrication bundle manifest generator (IPC-2581/ODB++/Gerber/BOM/CPL).

use std::collections::BTreeMap;

use phone_contract::sha256_hex;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::rules::{
    DfmBundle, TOOL_NAME, canonical_json_sha256, compute_assets_sha256, compute_source_sha256,
    resolve_lock_version,
};

/// Single fabrication package entry inside [`FabBundleManifest`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FabArtifactEntry {
    pub kind: String,
    pub filename: String,
    pub format: String,
    pub status: String,
    pub sha256: String,
}

/// Consolidated bill-of-materials row derived from `part_records` and/or `intent.instances`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BomRow {
    pub mpn: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub manufacturer: Option<String>,
    pub refdes_list: Vec<String>,
    pub qty: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub package: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lifecycle: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub snapshot_sha256: Option<String>,
}

/// Pick-and-place (CPL) stub row awaiting final KiCad `.kicad_pcb` centroid export.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CplStubRow {
    pub refdes: String,
    pub mpn: String,
    pub mid_x_mm: f64,
    pub mid_y_mm: f64,
    pub rotation_deg: f64,
    pub side: String,
    pub status: String,
}

/// Deterministic fabrication bundle manifest emitted alongside `export`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FabBundleManifest {
    pub schema_version: String,
    pub tool: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub device_id: Option<String>,
    pub revision: String,
    pub lock_date: String,
    pub source_sha256: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub assets_sha256: Option<String>,
    pub artifacts: Vec<FabArtifactEntry>,
    pub bom: Vec<BomRow>,
    pub cpl: Vec<CplStubRow>,
    pub section_sha256: BTreeMap<String, String>,
}

/// Builds a deterministic [`FabBundleManifest`] with zero wall-clock dependencies.
#[must_use]
pub fn build_fab_manifest(bundle: &DfmBundle) -> FabBundleManifest {
    let source_sha256 = compute_source_sha256(bundle);
    let assets_sha256 = compute_assets_sha256(bundle);
    let revision = resolve_lock_version(bundle);
    let lock_date = if bundle.lock_status.as_deref() == Some("final") {
        bundle
            .lock_date
            .as_deref()
            .unwrap_or("unfinalized")
            .to_string()
    } else {
        String::from("unfinalized")
    };
    let device_id = bundle
        .budget
        .as_ref()
        .map(|b| b.device_id.clone())
        .or_else(|| bundle.intent.as_ref().map(|i| i.board_id.clone()))
        .or_else(|| bundle.mechanical.as_ref().map(|m| m.contract_id.clone()));

    let bom = build_bom_rows(bundle);
    let cpl = build_cpl_rows(bundle);
    let artifacts = build_artifact_entries(bundle, &revision, &source_sha256, &bom, &cpl);

    let mut section_sha256 = BTreeMap::new();
    section_sha256.insert(
        String::from("artifacts"),
        canonical_json_sha256(&serde_json::to_value(&artifacts).unwrap_or(Value::Null)),
    );
    section_sha256.insert(
        String::from("bom"),
        canonical_json_sha256(&serde_json::to_value(&bom).unwrap_or(Value::Null)),
    );
    section_sha256.insert(
        String::from("cpl"),
        canonical_json_sha256(&serde_json::to_value(&cpl).unwrap_or(Value::Null)),
    );
    if let Some(budget) = &bundle.budget {
        section_sha256.insert(
            String::from("budget"),
            canonical_json_sha256(&serde_json::to_value(budget).unwrap_or(Value::Null)),
        );
    }
    if let Some(intent) = &bundle.intent {
        section_sha256.insert(
            String::from("intent"),
            canonical_json_sha256(&serde_json::to_value(intent).unwrap_or(Value::Null)),
        );
    }
    if let Some(mech) = &bundle.mechanical {
        section_sha256.insert(
            String::from("mechanical"),
            canonical_json_sha256(&serde_json::to_value(mech).unwrap_or(Value::Null)),
        );
    }
    if let Some(metrics) = &bundle.pcb_metrics {
        section_sha256.insert(
            String::from("pcb_metrics"),
            canonical_json_sha256(&serde_json::to_value(metrics).unwrap_or(Value::Null)),
        );
    }
    if let Some(compliance) = &bundle.compliance {
        section_sha256.insert(
            String::from("compliance"),
            canonical_json_sha256(&serde_json::to_value(compliance).unwrap_or(Value::Null)),
        );
    }
    if !bundle.part_records.is_empty() {
        section_sha256.insert(
            String::from("part_records"),
            canonical_json_sha256(
                &serde_json::to_value(&bundle.part_records).unwrap_or(Value::Null),
            ),
        );
    }

    FabBundleManifest {
        schema_version: String::from("0.1.0"),
        tool: String::from(TOOL_NAME),
        device_id,
        revision,
        lock_date,
        source_sha256,
        assets_sha256,
        artifacts,
        bom,
        cpl,
        section_sha256,
    }
}

fn build_bom_rows(bundle: &DfmBundle) -> Vec<BomRow> {
    if let Some(provided) = &bundle.bom_rows {
        let mut rows: Vec<BomRow> = provided
            .iter()
            .cloned()
            .map(|mut row| {
                row.refdes_list.sort();
                row
            })
            .collect();
        rows.sort_by(|a, b| {
            a.mpn
                .cmp(&b.mpn)
                .then_with(|| a.refdes_list.cmp(&b.refdes_list))
        });
        return rows;
    }

    let mut refdes_by_mpn: BTreeMap<String, Vec<String>> = BTreeMap::new();
    if let Some(intent) = &bundle.intent {
        for inst in &intent.instances {
            refdes_by_mpn
                .entry(inst.mpn.clone())
                .or_default()
                .push(inst.refdes.clone());
        }
    }

    let mut rows_by_mpn: BTreeMap<String, BomRow> = BTreeMap::new();

    for part in &bundle.part_records {
        let lifecycle = serde_json::to_value(part.lifecycle)
            .ok()
            .and_then(|v| v.as_str().map(String::from));
        if let Some(existing) = rows_by_mpn.get_mut(&part.mpn) {
            if existing.manufacturer.is_none() {
                existing.manufacturer = Some(part.manufacturer.clone());
            }
            if existing.package.is_none() {
                existing.package = Some(part.package.name.clone());
            }
            if existing.lifecycle.is_none() {
                existing.lifecycle = lifecycle;
            }
            if existing.snapshot_sha256.is_none() {
                existing.snapshot_sha256 = Some(part.provenance.snapshot_sha256.clone());
            }
            continue;
        }
        let mut refs = refdes_by_mpn.remove(&part.mpn).unwrap_or_default();
        refs.sort();
        let qty = refs.len().max(1);
        rows_by_mpn.insert(
            part.mpn.clone(),
            BomRow {
                mpn: part.mpn.clone(),
                manufacturer: Some(part.manufacturer.clone()),
                refdes_list: refs,
                qty,
                package: Some(part.package.name.clone()),
                lifecycle,
                snapshot_sha256: Some(part.provenance.snapshot_sha256.clone()),
            },
        );
    }

    for (mpn, mut refs) in refdes_by_mpn {
        refs.sort();
        let qty = refs.len();
        rows_by_mpn.insert(
            mpn.clone(),
            BomRow {
                mpn,
                manufacturer: None,
                refdes_list: refs,
                qty,
                package: None,
                lifecycle: None,
                snapshot_sha256: None,
            },
        );
    }

    rows_by_mpn.into_values().collect()
}

fn build_cpl_rows(bundle: &DfmBundle) -> Vec<CplStubRow> {
    if let Some(provided) = &bundle.cpl_rows {
        let mut rows = provided.clone();
        rows.sort_by(|a, b| a.refdes.cmp(&b.refdes).then_with(|| a.mpn.cmp(&b.mpn)));
        return rows;
    }

    let mut rows = Vec::new();
    if let Some(intent) = &bundle.intent {
        for inst in &intent.instances {
            rows.push(CplStubRow {
                refdes: inst.refdes.clone(),
                mpn: inst.mpn.clone(),
                mid_x_mm: 0.0,
                mid_y_mm: 0.0,
                rotation_deg: 0.0,
                side: String::from("top"),
                status: String::from("stub_awaiting_kicad_pcb"),
            });
        }
    }
    rows.sort_by(|a, b| a.refdes.cmp(&b.refdes).then_with(|| a.mpn.cmp(&b.mpn)));
    rows
}

fn build_artifact_entries(
    bundle: &DfmBundle,
    revision: &str,
    source_sha256: &str,
    bom: &[BomRow],
    cpl: &[CplStubRow],
) -> Vec<FabArtifactEntry> {
    if let Some(provided) = &bundle.fab_artifacts {
        let mut entries = provided.clone();
        entries.sort_by(|a, b| {
            a.kind
                .cmp(&b.kind)
                .then_with(|| a.filename.cmp(&b.filename))
        });
        return entries;
    }

    let stub_digest = |kind: &str| -> String {
        let seed = json!({
            "kind": kind,
            "revision": revision,
            "source_sha256": source_sha256,
        });
        sha256_hex(serde_json::to_vec(&seed).unwrap_or_default().as_slice())
    };
    let bom_sha = canonical_json_sha256(&serde_json::to_value(bom).unwrap_or(Value::Null));
    let cpl_sha = canonical_json_sha256(&serde_json::to_value(cpl).unwrap_or(Value::Null));

    vec![
        FabArtifactEntry {
            kind: String::from("ipc2581"),
            filename: format!("board-{revision}.ipc2581.xml"),
            format: String::from("IPC-2581C"),
            status: String::from("manifest_stub"),
            sha256: stub_digest("ipc2581"),
        },
        FabArtifactEntry {
            kind: String::from("odbpp"),
            filename: format!("board-{revision}.odb.tgz"),
            format: String::from("ODB++"),
            status: String::from("manifest_stub"),
            sha256: stub_digest("odbpp"),
        },
        FabArtifactEntry {
            kind: String::from("gerber"),
            filename: format!("board-{revision}-gerbers.zip"),
            format: String::from("RS-274X"),
            status: String::from("manifest_stub"),
            sha256: stub_digest("gerber"),
        },
        FabArtifactEntry {
            kind: String::from("drill"),
            filename: format!("board-{revision}-drill.drl"),
            format: String::from("Excellon"),
            status: String::from("manifest_stub"),
            sha256: stub_digest("drill"),
        },
        FabArtifactEntry {
            kind: String::from("bom"),
            filename: format!("board-{revision}-bom.json"),
            format: String::from("json"),
            status: if bom.is_empty() {
                String::from("manifest_stub")
            } else {
                String::from("generated")
            },
            sha256: bom_sha,
        },
        FabArtifactEntry {
            kind: String::from("cpl"),
            filename: format!("board-{revision}-cpl.json"),
            format: String::from("json"),
            status: String::from("stub_awaiting_kicad_pcb"),
            sha256: cpl_sha,
        },
    ]
}
