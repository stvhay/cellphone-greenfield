//! Deterministic hardware-security policy & reachability rules for `sec-arch-mcp`.
//!
//! Covers all 8 registered security subcodes in `CONTRACT.md` §4.6 plus
//! `SILICON_NDA_LOCKED` (§4.1):
//!   - `BASEBAND_DMA_EXPOSED`      (`ERC_ERROR`, L1)
//!   - `KILLSWITCH_BACKPOWER_PATH` (`ERC_ERROR`, L1)
//!   - `KILLSWITCH_BUS_HANG`       (`ERC_ERROR`, L1)
//!   - `ROT_BOOTCHAIN_BROKEN`      (`UNCONNECTED`, L1)
//!   - `DEBUG_PORT_UNFUSED`        (`ASSET_INTEGRITY`, L1)
//!   - `SENSITIVE_TRACE_EXPOSED`   (`CLEARANCE`, L1)
//!   - `USB_BADUSB_UNPROTECTED`    (`ERC_ERROR`, L1)
//!   - `BLOB_POLICY_VIOLATION`     (`ASSET_INTEGRITY`, L1)
//!   - `SILICON_NDA_LOCKED`        (`ASSET_INTEGRITY`, L1)

use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::time::Instant;

use phone_contract::{
    BlobEntry, BlobException, BlobExecutionStage, BlobSeverity, BusLink, BusType, ComponentRole,
    ComponentTruth, Diagnostic, DiagnosticCode, ElectricalIntent, HardwareLocation, Instance,
    KillSwitch, KillSwitchDomain, LayerClass, OpennessTier, SecurityPolicy, Severity, SuggestedFix,
    TrustDomainClass, VerifierReport,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

/// Tool identifier emitted in `VerifierReport::tool` and MCP `serverInfo`.
pub const TOOL_NAME: &str = "sec-arch-mcp";

/// Combined input bundle accepted by `sec-arch-mcp eval` / `inspect` / `export`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SecArchBundle {
    pub intent: ElectricalIntent,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub policy: Option<SecurityPolicy>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub component_truths: Vec<ComponentTruth>,
}

/// Optional Rev B boot SPI-NOR mux contract (`boot-nor-mux.json`, FU-026).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BootNorMuxSpec {
    pub schema_version: String,
    pub flash_ref: String,
    pub mux_ref: String,
    pub mux_mpn: String,
    pub io_voltage_v: f64,
    pub ec_owns_at_reset: bool,
    pub ap_held_in_reset_until_verified: bool,
    pub break_before_make: bool,
    pub rot_verifies_before_handoff: bool,
    pub mutual_exclusion_enforced: bool,
    pub reset_pull_defaults_safe: bool,
    pub ec_spi_bus: String,
    pub ap_fspi_bus: String,
}

/// Single opcode entry in [`EcProtocolSpec`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct EcOpcodeSpec {
    pub opcode_hex: String,
    pub name: String,
    pub direction: String,
    pub actuates_kill_switch: bool,
    pub relaxes_jeita_ovp: bool,
    pub bypasses_rot_verify: bool,
    pub mutates_boot_policy: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub description: Option<String>,
}

/// Optional Rev B AP<->EC I2C protocol contract (`ap_ec_i2c_protocol.json`, FU-026).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EcProtocolSpec {
    pub schema_version: String,
    pub bus_id: String,
    pub target_addr_7bit: String,
    pub io_voltage_v: f64,
    pub ec_i2c1_sda_hold_ns: u64,
    pub opcodes: Vec<EcOpcodeSpec>,
}

/// Optional supplemental Rev B verification specs passed alongside [`SecArchBundle`].
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct SecArchExtras {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub boot_nor_mux: Option<BootNorMuxSpec>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ec_protocol: Option<EcProtocolSpec>,
}

impl SecArchExtras {
    /// Returns `true` if no supplemental spec is present.
    #[must_use]
    pub fn is_empty(&self) -> bool {
        self.boot_nor_mux.is_none() && self.ec_protocol.is_none()
    }
}

/// Parses either a full [`SecArchBundle`] JSON payload or a bare [`ElectricalIntent`],
/// plus optional `"boot_nor_mux"` and `"ec_protocol"` keys.
pub fn parse_input_json_with_extras(raw: &str) -> Result<(SecArchBundle, SecArchExtras), String> {
    let mut val: Value = serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    let extras = if let Some(obj) = val.as_object_mut() {
        let boot_nor_mux = obj
            .remove("boot_nor_mux")
            .filter(|v| !v.is_null())
            .map(|v| {
                serde_json::from_value::<BootNorMuxSpec>(v)
                    .map_err(|e| format!("invalid boot_nor_mux: {e}"))
            })
            .transpose()?;
        let ec_protocol = obj
            .remove("ec_protocol")
            .filter(|v| !v.is_null())
            .map(|v| {
                serde_json::from_value::<EcProtocolSpec>(v)
                    .map_err(|e| format!("invalid ec_protocol: {e}"))
            })
            .transpose()?;
        SecArchExtras {
            boot_nor_mux,
            ec_protocol,
        }
    } else {
        SecArchExtras::default()
    };
    let bundle = if val.get("intent").is_some() {
        serde_json::from_value::<SecArchBundle>(val)
            .map_err(|e| format!("invalid SecArchBundle: {e}"))?
    } else {
        let intent: ElectricalIntent =
            serde_json::from_value(val).map_err(|e| format!("invalid ElectricalIntent: {e}"))?;
        SecArchBundle {
            intent,
            policy: None,
            component_truths: Vec::new(),
        }
    };
    Ok((bundle, extras))
}

/// Parses either a full [`SecArchBundle`] JSON payload or a bare [`ElectricalIntent`].
pub fn parse_input_json(raw: &str) -> Result<SecArchBundle, String> {
    let val: Value = serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    if val.get("intent").is_some() {
        serde_json::from_value::<SecArchBundle>(val)
            .map_err(|e| format!("invalid SecArchBundle: {e}"))
    } else {
        let intent: ElectricalIntent =
            serde_json::from_value(val).map_err(|e| format!("invalid ElectricalIntent: {e}"))?;
        Ok(SecArchBundle {
            intent,
            policy: None,
            component_truths: Vec::new(),
        })
    }
}

/// Summarized proof graph produced alongside the `VerifierReport`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DmaExposurePath {
    pub source_domain: String,
    pub target_domain: String,
    pub domain_path: Vec<String>,
    pub link_ids: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct KillSwitchAuditEntry {
    pub switch_id: String,
    pub domain: KillSwitchDomain,
    pub rail_count: usize,
    pub isolated_count: usize,
    pub unisolated_count: usize,
    pub ec_readonly: bool,
    pub clean: bool,
}

/// Disclosed binary blob inventory entry emitted whenever a component carries blobs (ADR 0006).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BlobDisclosure {
    pub mpn: String,
    pub role: ComponentRole,
    pub blob_name: String,
    pub severity: BlobSeverity,
    pub severity_explicit: bool,
    pub execution_stage: BlobExecutionStage,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub target_unit: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub dma_capable: Option<bool>,
    pub redistributable: bool,
    pub signed: bool,
    pub purpose: String,
    pub status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub adr_ref: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub justification: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SecurityProofGraph {
    pub board_id: String,
    pub trust_domain_count: usize,
    pub bus_link_count: usize,
    pub dma_exposed_paths: Vec<DmaExposurePath>,
    pub kill_switch_audit: Vec<KillSwitchAuditEntry>,
    pub rot_chain_complete: bool,
    pub debug_fuse_locked: bool,
    pub openness_policy_pass: bool,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub blob_disclosures: Vec<BlobDisclosure>,
}

fn kill_domain_for_class(class: TrustDomainClass) -> Option<KillSwitchDomain> {
    match class {
        TrustDomainClass::Baseband => Some(KillSwitchDomain::Cellular),
        TrustDomainClass::WifiBt => Some(KillSwitchDomain::WifiBt),
        TrustDomainClass::Gnss => Some(KillSwitchDomain::Gnss),
        _ => None,
    }
}

fn is_active_trusted_domain(class: TrustDomainClass) -> bool {
    matches!(
        class,
        TrustDomainClass::ApRichOs
            | TrustDomainClass::EmbeddedController
            | TrustDomainClass::RootOfTrust
    )
}

fn is_non_killed_system_domain(class: TrustDomainClass) -> bool {
    matches!(
        class,
        TrustDomainClass::ApRichOs
            | TrustDomainClass::EmbeddedController
            | TrustDomainClass::RootOfTrust
            | TrustDomainClass::SensorsAv
    )
}

fn is_core_power_rail(rail_id: &str) -> bool {
    let upper = rail_id.to_ascii_uppercase();
    upper == "1V8_AON"
        || upper == "VSYS_NVDC"
        || upper.starts_with("VDD_LOGIC")
        || upper.starts_with("VDD_CPU")
}

fn signal_matches_bus_link(sig: &str, link: &BusLink) -> bool {
    let lower = sig.to_ascii_lowercase();
    let link_lower = link.link_id.to_ascii_lowercase();
    if lower.contains(&link_lower) {
        return true;
    }
    match link.bus_type {
        BusType::I2s => lower.contains("pcm") || lower.contains("i2s"),
        BusType::Gpio => {
            lower
                .split(|c: char| !c.is_ascii_alphanumeric())
                .any(|tok| tok == "ri" || tok == "ring")
                || lower.contains("wake")
                || lower.contains("reset")
                || lower.contains("reg_on")
                || lower.contains("1pps")
                || lower.contains("lpo")
                || lower.contains("gpio")
        }
        BusType::Uart => lower.contains("uart") || lower.contains("tx") || lower.contains("rx"),
        BusType::Sdio => lower.contains("sdio"),
        BusType::Usb2 | BusType::Usb3 => lower.contains("usb"),
        _ => false,
    }
}

const ALLOWED_EC_WRITE_OPCODES: [&str; 3] = [
    "ACK_BOOT_OK",
    "SET_RTC_ALARM",
    "SET_CHARGE_LIMIT_CONSERVATIVE",
];

fn parse_opcode_hex(raw: &str) -> Option<u8> {
    let trimmed = raw.trim();
    let hex = trimmed
        .strip_prefix("0x")
        .or_else(|| trimmed.strip_prefix("0X"))?;
    if hex.is_empty() || hex.len() > 2 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    u8::from_str_radix(hex, 16).ok()
}

fn audit_boot_nor_mux(mux: &BootNorMuxSpec, diags: &mut Vec<Diagnostic>) -> bool {
    let mut ok = true;
    if !(mux.io_voltage_v.is_finite() && (1.7..=1.9).contains(&mux.io_voltage_v)) {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` io_voltage_v={} V is outside allowed 1.8 V window [1.7, 1.9] V.",
                    mux.mux_ref, mux.io_voltage_v
                ),
                "Power the boot NOR mux and shared SPI-NOR at 1.8 V nominal (`1.7..=1.9 V`).",
            ),
            None,
            Some(mux.io_voltage_v),
            Some(1.8),
            None,
        ));
    }
    let flags = [
        ("ec_owns_at_reset", mux.ec_owns_at_reset),
        (
            "ap_held_in_reset_until_verified",
            mux.ap_held_in_reset_until_verified,
        ),
        ("break_before_make", mux.break_before_make),
        (
            "rot_verifies_before_handoff",
            mux.rot_verifies_before_handoff,
        ),
        ("mutual_exclusion_enforced", mux.mutual_exclusion_enforced),
        ("reset_pull_defaults_safe", mux.reset_pull_defaults_safe),
    ];
    for (flag_name, enabled) in flags {
        if !enabled {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.mux_ref.clone(),
                    format!(
                        "Boot NOR mux `{}` (`{}`) violates verified handoff invariant `{flag_name}=false`.",
                        mux.mux_ref, mux.flash_ref
                    ),
                    format!("Enforce `{flag_name}=true` in hardware and EC reset sequencing."),
                ),
                None,
                Some(0.0),
                Some(1.0),
                None,
            ));
        }
    }
    if !mux.ap_fspi_bus.to_ascii_lowercase().contains("fspi") {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` routes AP side to non-FSPI bus `{}`; BootROM requires an FSPI controller.",
                    mux.mux_ref, mux.ap_fspi_bus
                ),
                "Wire the AP side of the boot NOR mux to an RK3588S FSPI bus (e.g., `ap_fspi_m2`).",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }
    ok
}

fn audit_ec_protocol(proto: &EcProtocolSpec, diags: &mut Vec<Diagnostic>) -> bool {
    let mut ok = true;
    let target_base = format!("security.ec_protocol.{}", proto.bus_id);

    if !(proto.io_voltage_v.is_finite() && (1.7..=1.9).contains(&proto.io_voltage_v)) {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::ErcError,
                "IO_BANK_VOLTAGE_CONFLICT",
                target_base.clone(),
                format!(
                    "AP<->EC I2C bus `{}` io_voltage_v={} V is outside allowed 1.8 V window [1.7, 1.9] V.",
                    proto.bus_id, proto.io_voltage_v
                ),
                "Run AP<->EC I2C at 1.8 V (`1V8_AON`) to match SoC/EC pad bank rails.",
            ),
            None,
            Some(proto.io_voltage_v),
            Some(1.8),
            None,
        ));
    }

    if proto.ec_i2c1_sda_hold_ns < 100 {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::EvidenceCompleteness,
                "ERRATA_UNMITIGATED",
                target_base.clone(),
                format!(
                    "EC I2C1 SDA hold time `ec_i2c1_sda_hold_ns={}` ns is below required 100 ns erratum mitigation floor.",
                    proto.ec_i2c1_sda_hold_ns
                ),
                "Configure `SDAHOLD` / `ec_i2c1_sda_hold_ns >= 100` ns to mitigate the STM32U575 I2C erratum.",
            ),
            None,
            Some(proto.ec_i2c1_sda_hold_ns as f64),
            Some(100.0),
            None,
        ));
    }

    let mut seen_opcodes: BTreeMap<u8, String> = BTreeMap::new();
    let mut seen_names: BTreeSet<String> = BTreeSet::new();

    for op in &proto.opcodes {
        let op_target = format!("{target_base}.{}", op.name);
        let upper_name = op.name.trim().to_ascii_uppercase();

        match parse_opcode_hex(&op.opcode_hex) {
            Some(val) => {
                if let Some(prev_name) = seen_opcodes.insert(val, op.name.clone()) {
                    ok = false;
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::Collision,
                            "BUS_ADDR_COLLISION",
                            op_target.clone(),
                            format!(
                                "Duplicate EC opcode value `0x{val:02X}` shared by `{prev_name}` and `{}` on bus `{}`.",
                                op.name, proto.bus_id
                            ),
                            "Assign a unique 8-bit opcode hex value to every EC protocol command.",
                        ),
                        None,
                        None,
                        None,
                        None,
                    ));
                }
            }
            None => {
                ok = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::Collision,
                        "BUS_ADDR_COLLISION",
                        op_target.clone(),
                        format!(
                            "Invalid EC opcode hex `{}` for `{}` on bus `{}` (expected `0x00`..=`0xFF`).",
                            op.opcode_hex, op.name, proto.bus_id
                        ),
                        "Format every opcode as a valid 8-bit hex literal (`0x00`..=`0xFF`).",
                    ),
                    None,
                    None,
                    None,
                    None,
                ));
            }
        }

        if !seen_names.insert(upper_name.clone()) {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Collision,
                    "BUS_ADDR_COLLISION",
                    op_target.clone(),
                    format!(
                        "Duplicate EC opcode name `{}` on bus `{}`.",
                        op.name, proto.bus_id
                    ),
                    "Ensure every EC protocol opcode has a unique name.",
                ),
                None,
                None,
                None,
                None,
            ));
        }

        let dir = op.direction.trim().to_ascii_lowercase();
        let is_write = dir == "write";
        let is_read = dir == "read";
        if !is_read && !is_write {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    op_target.clone(),
                    format!(
                        "EC opcode `{}` has invalid direction `{}` (must be `read` or `write`).",
                        op.name, op.direction
                    ),
                    "Set opcode `direction` strictly to `\"read\"` or `\"write\"`.",
                ),
                None,
                None,
                None,
                None,
            ));
        }

        if op.actuates_kill_switch
            || (is_write && (upper_name.contains("KILL") || upper_name.contains("SWITCH")))
        {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    op_target.clone(),
                    format!(
                        "EC opcode `{}` allows AP software to actuate or mutate physical kill switches.",
                        op.name
                    ),
                    "Keep kill-switch state strictly read-only from the AP; remove software actuation opcodes.",
                ),
                None,
                Some(1.0),
                Some(0.0),
                None,
            ));
        } else if is_write && !ALLOWED_EC_WRITE_OPCODES.contains(&upper_name.as_str()) {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    op_target.clone(),
                    format!(
                        "EC write opcode `{}` is not in the explicit safe AP->EC allowlist {:?}.",
                        op.name, ALLOWED_EC_WRITE_OPCODES
                    ),
                    "Restrict AP->EC write opcodes to the minimal audited allowlist.",
                ),
                None,
                Some(1.0),
                Some(0.0),
                None,
            ));
        }

        if op.relaxes_jeita_ovp {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "BATT_SAFETY_MISSING",
                    op_target.clone(),
                    format!(
                        "EC opcode `{}` allows AP software to relax JEITA/OVP battery safety limits.",
                        op.name
                    ),
                    "Enforce JEITA/OVP ceilings strictly in EC firmware; forbid relaxation from AP.",
                ),
                None,
                Some(1.0),
                Some(0.0),
                None,
            ));
        }

        if op.bypasses_rot_verify || op.mutates_boot_policy {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    op_target,
                    format!(
                        "EC opcode `{}` allows bypassing RoT verification or mutating boot policy from AP.",
                        op.name
                    ),
                    "Never expose RoT bypass or boot-policy mutation commands over the AP<->EC bus.",
                ),
                None,
                Some(1.0),
                Some(0.0),
                None,
            ));
        }
    }

    ok
}

fn is_dma_exposed_link(link: &BusLink) -> bool {
    (link.dma_capable && !link.iommu_gated) || (link.bus_type == BusType::Pcie && !link.iommu_gated)
}

fn make_error(
    code: DiagnosticCode,
    subcode: &str,
    target: impl Into<String>,
    message: impl Into<String>,
    hint: impl Into<String>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: Some(String::from(subcode)),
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

fn make_warning(
    code: DiagnosticCode,
    subcode: &str,
    target: impl Into<String>,
    message: impl Into<String>,
    hint: impl Into<String>,
) -> Diagnostic {
    Diagnostic {
        code,
        subcode: Some(String::from(subcode)),
        severity: Severity::Warning,
        target: Some(target.into()),
        location: None,
        message: message.into(),
        measured: None,
        limit: None,
        hint: Some(hint.into()),
        suggested_fix: None,
    }
}

fn glob_matches(pattern: &str, name: &str) -> bool {
    if pattern == "*" {
        return true;
    }
    if let Some(rest) = pattern.strip_prefix('*') {
        if let Some(mid) = rest.strip_suffix('*') {
            return name.contains(mid);
        }
        return name.ends_with(rest);
    }
    if let Some(prefix) = pattern.strip_suffix('*') {
        return name.starts_with(prefix);
    }
    pattern == name
}

fn is_core_role(role: ComponentRole) -> bool {
    matches!(
        role,
        ComponentRole::ApplicationProcessor
            | ComponentRole::RootOfTrust
            | ComponentRole::EmbeddedController
    )
}

fn infer_blob_severity(blob: &BlobEntry, truth: &ComponentTruth) -> (BlobSeverity, bool) {
    if let Some(explicit) = blob.severity {
        return (explicit, true);
    }
    let inferred = if truth.openness.nda_required {
        BlobSeverity::B4
    } else if !blob.redistributable {
        BlobSeverity::B3
    } else if !is_core_role(truth.role) && truth.openness.tier == OpennessTier::O2 {
        BlobSeverity::B2
    } else {
        BlobSeverity::B3
    };
    (inferred, false)
}

fn find_matching_exception<'a>(
    policy: &'a SecurityPolicy,
    role: ComponentRole,
    blob_name: &str,
) -> Option<&'a BlobException> {
    policy
        .allowed_blob_exceptions
        .as_deref()?
        .iter()
        .find(|exc| exc.role == role && glob_matches(&exc.blob_name_pattern, blob_name))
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

/// Evaluates all deterministic security invariants over `bundle` without optional extras.
#[must_use]
pub fn evaluate_security(
    bundle: &SecArchBundle,
    strict: bool,
) -> (VerifierReport, SecurityProofGraph) {
    evaluate_security_with_extras(bundle, None, strict)
}

/// Evaluates all deterministic security invariants over `bundle` and optional [`SecArchExtras`].
#[must_use]
pub fn evaluate_security_with_extras(
    bundle: &SecArchBundle,
    extras: Option<&SecArchExtras>,
    strict: bool,
) -> (VerifierReport, SecurityProofGraph) {
    let start = Instant::now();
    let intent = &bundle.intent;
    let default_policy = SecurityPolicy::v1_default();
    let policy = bundle.policy.as_ref().unwrap_or(&default_policy);

    let mut diags = Vec::new();

    let domain_classes: BTreeMap<&str, TrustDomainClass> = intent
        .trust_domains
        .iter()
        .map(|d| (d.domain_id.as_str(), d.class))
        .collect();

    let instances_by_id: BTreeMap<&str, &Instance> = intent
        .instances
        .iter()
        .map(|i| (i.hierarchical_id.as_str(), i))
        .collect();

    let truths_by_mpn: BTreeMap<&str, &ComponentTruth> = bundle
        .component_truths
        .iter()
        .map(|t| (t.mpn.as_str(), t))
        .collect();

    let switches_by_domain: BTreeMap<KillSwitchDomain, &KillSwitch> =
        intent.kill_switches.iter().map(|s| (s.domain, s)).collect();

    // 1. BASEBAND_DMA_EXPOSED — multi-hop BFS over un-gated DMA edges
    let mut dma_paths = Vec::new();
    if policy.require_baseband_isolation {
        dma_paths = find_dma_exposure_paths(intent, &domain_classes);
        for path in &dma_paths {
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "BASEBAND_DMA_EXPOSED",
                    format!("security.dma.{}", path.source_domain),
                    format!(
                        "Untrusted radio domain `{}` reaches AP domain `{}` via un-gated DMA path [{}] (links: [{}]).",
                        path.source_domain,
                        path.target_domain,
                        path.domain_path.join(" -> "),
                        path.link_ids.join(", ")
                    ),
                    "Route cellular baseband over USB 2.0/3.0 or enforce IOMMU isolation on every intermediate DMA link.",
                ),
                None,
                Some(path.link_ids.len() as f64),
                Some(0.0),
                Some(SuggestedFix {
                    action: String::from("isolate_dma_link"),
                    params: json!({
                        "source_domain": path.source_domain,
                        "target_domain": path.target_domain,
                        "links": path.link_ids,
                        "recommended_bus": "usb2_or_iommu_gated_pcie"
                    }),
                    target_file: None,
                }),
            ));
        }
    }

    // 2. KILLSWITCH_BACKPOWER_PATH — required switches, cut rails, unisolated signals, EC readonly, ESD pins
    let mut kill_audit = Vec::new();
    for req in &policy.required_kill_switches {
        if !switches_by_domain.contains_key(req) {
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    format!("security.kill_sw.{}", req.as_str()),
                    format!(
                        "Required physical hardware kill switch for domain `{}` is missing.",
                        req.as_str()
                    ),
                    "Add a physical slide/DIP kill switch cutting power rails and isolating all signal lines.",
                ),
                None,
                Some(0.0),
                Some(1.0),
                Some(SuggestedFix {
                    action: String::from("add_kill_switch"),
                    params: json!({ "domain": req.as_str() }),
                    target_file: None,
                }),
            ));
        }
    }

    let defined_rails: BTreeSet<&str> = intent
        .power_rails
        .iter()
        .map(|r| r.rail_id.as_str())
        .collect();

    let mut claimed_rails: BTreeMap<String, String> = BTreeMap::new();
    let mut dirty_switch_domains: BTreeSet<KillSwitchDomain> = BTreeSet::new();
    for sw in &intent.kill_switches {
        let mut clean = true;
        if sw.cut_rails.is_empty() {
            clean = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    format!("security.{}", sw.switch_id),
                    format!(
                        "Kill switch `{}` ({}) declares zero cut power rails.",
                        sw.switch_id,
                        sw.domain.as_str()
                    ),
                    "Assign at least one load-switched supply rail to `cut_rails`.",
                ),
                None,
                Some(0.0),
                Some(1.0),
                None,
            ));
        }
        let mut seen_in_switch: BTreeSet<String> = BTreeSet::new();
        for rail_id in &sw.cut_rails {
            let norm_rail = rail_id.to_ascii_uppercase();
            if !seen_in_switch.insert(norm_rail.clone()) {
                clean = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        format!("security.{}", sw.switch_id),
                        format!(
                            "Kill switch `{}` ({}) lists duplicate rail `{rail_id}` in `cut_rails`.",
                            sw.switch_id,
                            sw.domain.as_str()
                        ),
                        format!("Remove duplicate `{rail_id}` entries from `{}` `cut_rails`.", sw.switch_id),
                    ),
                    None,
                    Some(2.0),
                    Some(1.0),
                    None,
                ));
            } else if let Some(prev_sw) = claimed_rails.get(&norm_rail) {
                if prev_sw != &sw.switch_id {
                    clean = false;
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::ErcError,
                            "KILLSWITCH_BACKPOWER_PATH",
                            format!("security.{}", sw.switch_id),
                            format!(
                                "Rail `{rail_id}` is claimed by multiple kill switches (`{prev_sw}` and `{}`).",
                                sw.switch_id
                            ),
                            "Assign each switched power rail to at most one physical kill switch.",
                        ),
                        None,
                        Some(2.0),
                        Some(1.0),
                        None,
                    ));
                }
            } else {
                claimed_rails.insert(norm_rail, sw.switch_id.clone());
            }

            if is_core_power_rail(rail_id) {
                clean = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        format!("security.{}", sw.switch_id),
                        format!(
                            "Kill switch `{}` ({}) places core AP/RoT/EC rail `{rail_id}` in `cut_rails`.",
                            sw.switch_id,
                            sw.domain.as_str()
                        ),
                        "Never gate core always-on/SoC rails (`1V8_AON`, `VSYS_NVDC`, `VDD_LOGIC*`, `VDD_CPU*`) with peripheral kill switches.",
                    ),
                    None,
                    Some(1.0),
                    Some(0.0),
                    None,
                ));
            }

            if !defined_rails.contains(rail_id.as_str()) {
                clean = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        format!("security.{}", sw.switch_id),
                        format!(
                            "Kill switch `{}` ({}) references undefined rail `{rail_id}` not declared in `power_rails`.",
                            sw.switch_id,
                            sw.domain.as_str()
                        ),
                        format!(
                            "Declare `{rail_id}` in `power_rails` with its load-switch source, or update `cut_rails` on `{}` to reference an existing switched rail.",
                            sw.switch_id
                        ),
                    ),
                    None,
                    Some(0.0),
                    Some(1.0),
                    Some(SuggestedFix {
                        action: String::from("declare_kill_switch_rail"),
                        params: json!({
                            "switch_id": sw.switch_id,
                            "domain": sw.domain.as_str(),
                            "missing_rail_id": rail_id
                        }),
                        target_file: None,
                    }),
                ));
            }
        }
        for sig in &sw.unisolated_signals {
            clean = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    format!("security.{}", sw.switch_id),
                    format!(
                        "Kill switch `{}` ({}) leaves signal `{sig}` un-isolated, creating an ESD-clamp back-powering path.",
                        sw.switch_id,
                        sw.domain.as_str()
                    ),
                    format!("Insert an active-off high-Z bus isolator gated by `{}` on net `{sig}`.", sw.switch_id),
                ),
                Some(HardwareLocation {
                    net: Some(sig.clone()),
                    ..HardwareLocation::default()
                }),
                Some(1.0),
                Some(0.0),
                Some(SuggestedFix {
                    action: String::from("insert_bus_isolator"),
                    params: json!({
                        "switch_id": sw.switch_id,
                        "signal_net": sig,
                        "recommended_class": "high_z_bus_switch"
                    }),
                    target_file: None,
                }),
            ));
        }
        let ec_readonly = sw.ec_telemetry_readonly.unwrap_or(true);
        if !ec_readonly {
            clean = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    format!("security.{}", sw.switch_id),
                    format!(
                        "Kill switch `{}` sets `ec_telemetry_readonly=false`, allowing firmware to override hardware privacy state.",
                        sw.switch_id
                    ),
                    "Make kill-switch state telemetry strictly read-only to the EC/AP.",
                ),
                None,
                None,
                None,
                Some(SuggestedFix {
                    action: String::from("set_readonly_telemetry"),
                    params: json!({ "switch_id": sw.switch_id, "ec_telemetry_readonly": true }),
                    target_file: None,
                }),
            ));
        }
        kill_audit.push(KillSwitchAuditEntry {
            switch_id: sw.switch_id.clone(),
            domain: sw.domain,
            rail_count: sw.cut_rails.len(),
            isolated_count: sw.isolated_signals.len(),
            unisolated_count: sw.unisolated_signals.len(),
            ec_readonly,
            clean,
        });
    }

    // 2b. KILLSWITCH_BACKPOWER_PATH — I2S/GPIO/UART/SDIO/USB2/USB3 bus_links crossing killed <-> non-killed domains
    for link in &intent.bus_links {
        if !matches!(
            link.bus_type,
            BusType::I2s
                | BusType::Gpio
                | BusType::Uart
                | BusType::Sdio
                | BusType::Usb2
                | BusType::Usb3
        ) {
            continue;
        }
        let Some(&from_c) = domain_classes.get(link.from_domain.as_str()) else {
            continue;
        };
        let Some(&to_c) = domain_classes.get(link.to_domain.as_str()) else {
            continue;
        };
        let ks_pair = match (kill_domain_for_class(from_c), kill_domain_for_class(to_c)) {
            (Some(k), None) if is_non_killed_system_domain(to_c) => Some((k, &link.to_domain)),
            (None, Some(k)) if is_non_killed_system_domain(from_c) => Some((k, &link.from_domain)),
            _ => None,
        };
        if let Some((ks_dom, active_dom)) = ks_pair {
            let isolated = switches_by_domain.get(&ks_dom).is_some_and(|sw| {
                sw.isolated_signals
                    .iter()
                    .any(|s| signal_matches_bus_link(s, link))
            });
            if !isolated {
                dirty_switch_domains.insert(ks_dom);
                let bus_tag = link.bus_type.as_str();
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        format!("security.bus.{}", link.link_id),
                        format!(
                            "`{bus_tag}` link `{}` connects kill-switched domain `{}` to non-killed domain `{active_dom}` without matching isolation in `isolated_signals`, creating a back-power/leak path.",
                            link.link_id,
                            ks_dom.as_str()
                        ),
                        format!(
                            "Insert an active-off high-Z isolator gated by the `{}` kill switch on `{}` and list matching signals in `isolated_signals`.",
                            ks_dom.as_str(),
                            link.link_id
                        ),
                    ),
                    Some(HardwareLocation {
                        net: Some(link.link_id.clone()),
                        ..HardwareLocation::default()
                    }),
                    Some(1.0),
                    Some(0.0),
                    Some(SuggestedFix {
                        action: String::from("insert_bus_isolator"),
                        params: json!({
                            "link_id": link.link_id,
                            "bus_type": bus_tag,
                            "kill_switch_domain": ks_dom.as_str()
                        }),
                        target_file: None,
                    }),
                ));
            }
        }
    }
    for entry in &mut kill_audit {
        if dirty_switch_domains.contains(&entry.domain) {
            entry.clean = false;
        }
    }

    // Cross-check pinmux signals attached to killed-domain instances with ESD clamp diodes in ComponentTruth
    for pmx in &intent.pinmux_assignments {
        let Some(inst) = instances_by_id.get(pmx.peripheral.as_str()) else {
            continue;
        };
        let Some(&dom_class) = domain_classes.get(inst.trust_domain.as_str()) else {
            continue;
        };
        let Some(ks_dom) = kill_domain_for_class(dom_class) else {
            continue;
        };
        let Some(truth) = truths_by_mpn.get(inst.mpn.as_str()) else {
            continue;
        };
        let has_esd_pin = truth
            .pins
            .iter()
            .any(|p| p.esd_clamp_to_rail == Some(true) && p.name.eq_ignore_ascii_case(&pmx.signal));
        if has_esd_pin {
            let isolated = switches_by_domain
                .get(&ks_dom)
                .is_some_and(|sw| sw.isolated_signals.iter().any(|s| s == &pmx.signal));
            if !isolated {
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        pmx.peripheral.clone(),
                        format!(
                            "Component `{}` pin `{}` has `esd_clamp_to_rail=true` inside kill-switched domain `{}` without signal isolation.",
                            inst.mpn,
                            pmx.signal,
                            ks_dom.as_str()
                        ),
                        "Add an active-off high-Z isolator on this net and list it in `isolated_signals`.",
                    ),
                    Some(HardwareLocation {
                        net: Some(pmx.signal.clone()),
                        refdes: Some(inst.refdes.clone()),
                        ..HardwareLocation::default()
                    }),
                    Some(1.0),
                    Some(0.0),
                    Some(SuggestedFix {
                        action: String::from("insert_bus_isolator"),
                        params: json!({
                            "domain": ks_dom.as_str(),
                            "signal_net": pmx.signal,
                            "refdes": inst.refdes
                        }),
                        target_file: None,
                    }),
                ));
            }
        }
    }

    // 3. KILLSWITCH_BUS_HANG — shared I2C/SPI links crossing kill-switched <-> active domain without isolation
    for link in &intent.bus_links {
        if !matches!(link.bus_type, BusType::I2c | BusType::Spi) {
            continue;
        }
        let Some(&from_c) = domain_classes.get(link.from_domain.as_str()) else {
            continue;
        };
        let Some(&to_c) = domain_classes.get(link.to_domain.as_str()) else {
            continue;
        };
        let ks_pair = match (kill_domain_for_class(from_c), kill_domain_for_class(to_c)) {
            (Some(k), None) if is_active_trusted_domain(to_c) => Some((k, &link.to_domain)),
            (None, Some(k)) if is_active_trusted_domain(from_c) => Some((k, &link.from_domain)),
            _ => None,
        };
        if let Some((ks_dom, active_dom)) = ks_pair {
            let bus_tag = link.bus_type.as_str();
            let isolated = switches_by_domain.get(&ks_dom).is_some_and(|sw| {
                sw.isolated_signals.iter().any(|sig| {
                    let lower = sig.to_ascii_lowercase();
                    lower.contains(bus_tag) || lower.contains(&link.link_id.to_ascii_lowercase())
                })
            });
            if !isolated {
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BUS_HANG",
                        format!("security.bus.{}", link.link_id),
                        format!(
                            "Shared `{bus_tag}` link `{}` connects kill-switched domain `{}` to active domain `{active_dom}` without bus isolation; a powered-off slave can clamp the bus low.",
                            link.link_id,
                            ks_dom.as_str()
                        ),
                        format!("Insert a high-Z `{bus_tag}` bus isolator (e.g., TCA4311/PI4ULS class) gated by the `{}` kill switch.", ks_dom.as_str()),
                    ),
                    Some(HardwareLocation {
                        net: Some(link.link_id.clone()),
                        ..HardwareLocation::default()
                    }),
                    Some(1.0),
                    Some(0.0),
                    Some(SuggestedFix {
                        action: String::from("insert_bus_isolator"),
                        params: json!({
                            "link_id": link.link_id,
                            "bus_type": bus_tag,
                            "kill_switch_domain": ks_dom.as_str()
                        }),
                        target_file: None,
                    }),
                ));
            }
        }
    }

    // Also catch shared pinmux bus_id segments spanning kill-switched + active instances
    let mut bus_groups: BTreeMap<&str, Vec<(&str, TrustDomainClass, &str)>> = BTreeMap::new();
    for pmx in &intent.pinmux_assignments {
        let Some(bus_id) = pmx.bus_id.as_deref() else {
            continue;
        };
        let Some(inst) = instances_by_id.get(pmx.peripheral.as_str()) else {
            continue;
        };
        let Some(&dom_class) = domain_classes.get(inst.trust_domain.as_str()) else {
            continue;
        };
        bus_groups.entry(bus_id).or_default().push((
            pmx.signal.as_str(),
            dom_class,
            inst.hierarchical_id.as_str(),
        ));
    }
    for (bus_id, members) in bus_groups {
        let has_active = members.iter().any(|(_, c, _)| is_active_trusted_domain(*c));
        if !has_active {
            continue;
        }
        let mut reported = BTreeSet::new();
        for (signal, class, periph) in members {
            let Some(ks_dom) = kill_domain_for_class(class) else {
                continue;
            };
            if !reported.insert((ks_dom, bus_id)) {
                continue;
            }
            let bus_lower = bus_id.to_ascii_lowercase();
            let sig_lower = signal.to_ascii_lowercase();
            let isolated = switches_by_domain.get(&ks_dom).is_some_and(|sw| {
                sw.isolated_signals.iter().any(|s| {
                    let sl = s.to_ascii_lowercase();
                    sl.contains(&bus_lower) || sl == sig_lower
                })
            });
            if !isolated {
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BUS_HANG",
                        periph.to_string(),
                        format!(
                            "Shared pinmux bus `{bus_id}` connects kill-switched domain `{}` (`{periph}`) to an active trusted domain without isolation.",
                            ks_dom.as_str()
                        ),
                        "Isolate the peripheral's shared bus stub with an active-off high-Z bus switch.",
                    ),
                    Some(HardwareLocation {
                        net: Some(bus_id.to_string()),
                        ..HardwareLocation::default()
                    }),
                    Some(1.0),
                    Some(0.0),
                    Some(SuggestedFix {
                        action: String::from("insert_bus_isolator"),
                        params: json!({ "bus_id": bus_id, "domain": ks_dom.as_str() }),
                        target_file: None,
                    }),
                ));
            }
        }
    }

    // 4. ROT_BOOTCHAIN_BROKEN
    let mut rot_chain_complete = true;
    if policy.require_discrete_open_rot {
        let rot = &intent.rot_boot_chain;
        let rot_inst = instances_by_id.get(rot.rot_ref.as_str()).copied();
        let ap_inst = instances_by_id.get(rot.ap_ref.as_str()).copied();
        let rot_dom = rot_inst.map(|i| i.trust_domain.as_str());
        let ap_dom = ap_inst.map(|i| i.trust_domain.as_str());
        let rot_class_ok = rot_dom
            .and_then(|d| domain_classes.get(d).copied())
            .is_some_and(|c| c == TrustDomainClass::RootOfTrust);
        let ap_class_ok = ap_dom
            .and_then(|d| domain_classes.get(d).copied())
            .is_some_and(|c| c == TrustDomainClass::ApRichOs);
        let distinct = rot.rot_ref != rot.ap_ref;
        let linked = match (rot_dom, ap_dom) {
            (Some(rd), Some(ad)) => intent.bus_links.iter().any(|l| {
                (l.from_domain == rd && l.to_domain == ad)
                    || (l.from_domain == ad && l.to_domain == rd)
            }),
            _ => false,
        };

        if !rot_class_ok
            || !ap_class_ok
            || !distinct
            || !linked
            || !rot.measured_boot
            || !rot.anti_rollback_counters
        {
            rot_chain_complete = false;
            let mut reasons = Vec::new();
            if !rot_class_ok {
                reasons.push("rot_ref missing or not in root_of_trust domain");
            }
            if !ap_class_ok {
                reasons.push("ap_ref missing or not in ap_rich_os domain");
            }
            if !distinct {
                reasons.push("rot_ref equals ap_ref (not discrete)");
            }
            if !linked {
                reasons.push("no bus_link connects RoT domain to AP domain");
            }
            if !rot.measured_boot {
                reasons.push("measured_boot=false");
            }
            if !rot.anti_rollback_counters {
                reasons.push("anti_rollback_counters=false");
            }
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    rot.rot_ref.clone(),
                    format!("Hardware Root-of-Trust boot chain incomplete: {}.", reasons.join("; ")),
                    "Wire discrete open RoT to AP with measured boot and hardware anti-rollback counters enabled.",
                ),
                None,
                Some(0.0),
                Some(1.0),
                Some(SuggestedFix {
                    action: String::from("repair_rot_boot_chain"),
                    params: json!({
                        "rot_ref": rot.rot_ref,
                        "ap_ref": rot.ap_ref,
                        "missing": reasons
                    }),
                    target_file: None,
                }),
            ));
        }
    }

    // 5. DEBUG_PORT_UNFUSED
    let debug_fuse_locked = intent.rot_boot_chain.debug_fuse_locked;
    if policy.require_production_debug_lock && !debug_fuse_locked {
        diags.push(with_details(
            make_error(
                DiagnosticCode::AssetIntegrity,
                "DEBUG_PORT_UNFUSED",
                intent.rot_boot_chain.rot_ref.clone(),
                "Production debug lock is disabled (`rot_boot_chain.debug_fuse_locked=false`).",
                "Enable OTP/eFuse debug disablement or physical production lock gate before Phase 4b tape-out.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            Some(SuggestedFix {
                action: String::from("lock_debug_fuse"),
                params: json!({ "debug_fuse_locked": true }),
                target_file: None,
            }),
        ));
        for link in &intent.bus_links {
            let from_dbg =
                domain_classes.get(link.from_domain.as_str()) == Some(&TrustDomainClass::Debug);
            let to_dbg =
                domain_classes.get(link.to_domain.as_str()) == Some(&TrustDomainClass::Debug);
            if matches!(link.bus_type, BusType::Jtag | BusType::Swd) || from_dbg || to_dbg {
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::AssetIntegrity,
                        "DEBUG_PORT_UNFUSED",
                        format!("security.debug.{}", link.link_id),
                        format!(
                            "Debug link `{}` (`{}`) lacks a locked production debug fuse.",
                            link.link_id,
                            link.bus_type.as_str()
                        ),
                        "Gate JTAG/SWD behind a blown production eFuse or authenticated RoT unlock.",
                    ),
                    Some(HardwareLocation {
                        net: Some(link.link_id.clone()),
                        ..HardwareLocation::default()
                    }),
                    Some(1.0),
                    Some(0.0),
                    None,
                ));
            }
        }
    }

    // 6. SENSITIVE_TRACE_EXPOSED
    if intent.rot_boot_chain.boot_flash_layer == Some(LayerClass::Outer) {
        diags.push(with_details(
            make_error(
                DiagnosticCode::Clearance,
                "SENSITIVE_TRACE_EXPOSED",
                intent.rot_boot_chain.rot_ref.clone(),
                "Boot flash interface is routed on an outer PCB layer (`boot_flash_layer=outer`), exposing it to physical probing.",
                "Bury boot flash traces on inner shielded stripline layers between ground planes.",
            ),
            Some(HardwareLocation {
                layer: Some(String::from("outer")),
                ..HardwareLocation::default()
            }),
            None,
            None,
            Some(SuggestedFix {
                action: String::from("bury_sensitive_trace"),
                params: json!({ "target": "boot_flash", "recommended_layer": "buried_shielded" }),
                target_file: None,
            }),
        ));
    }
    for link in &intent.bus_links {
        if link.layer_class != Some(LayerClass::Outer) {
            continue;
        }
        let touches_rot = domain_classes.get(link.from_domain.as_str())
            == Some(&TrustDomainClass::RootOfTrust)
            || domain_classes.get(link.to_domain.as_str()) == Some(&TrustDomainClass::RootOfTrust);
        let is_debug = matches!(link.bus_type, BusType::Jtag | BusType::Swd);
        if touches_rot || is_debug {
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Clearance,
                    "SENSITIVE_TRACE_EXPOSED",
                    format!("security.trace.{}", link.link_id),
                    format!(
                        "Sensitive link `{}` (`{}`) is routed on an outer PCB layer.",
                        link.link_id,
                        link.bus_type.as_str()
                    ),
                    "Route RoT and debug signals on `buried_shielded` or `inner` copper layers.",
                ),
                Some(HardwareLocation {
                    layer: Some(String::from("outer")),
                    net: Some(link.link_id.clone()),
                    ..HardwareLocation::default()
                }),
                None,
                None,
                Some(SuggestedFix {
                    action: String::from("bury_sensitive_trace"),
                    params: json!({ "link_id": link.link_id, "recommended_layer": "buried_shielded" }),
                    target_file: None,
                }),
            ));
        }
    }

    // 7. USB_BADUSB_UNPROTECTED
    if !intent.battery_protection.usb_pd_ovp_clamp {
        diags.push(with_details(
            make_error(
                DiagnosticCode::ErcError,
                "USB_BADUSB_UNPROTECTED",
                "io.usb_c.pd_clamp",
                "External USB-C port lacks VBUS OVP/OCP/TVS clamp (`battery_protection.usb_pd_ovp_clamp=false`).",
                "Add USB-C VBUS OVP/OCP protection, CC ESD diodes, and EC-gated data-line isolation.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            Some(SuggestedFix {
                action: String::from("add_usb_protection"),
                params: json!({ "usb_pd_ovp_clamp": true }),
                target_file: None,
            }),
        ));
    }
    for link in &intent.bus_links {
        let touches_ext = domain_classes.get(link.from_domain.as_str())
            == Some(&TrustDomainClass::ExternalIo)
            || domain_classes.get(link.to_domain.as_str()) == Some(&TrustDomainClass::ExternalIo);
        if touches_ext && is_dma_exposed_link(link) {
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "USB_BADUSB_UNPROTECTED",
                    format!("io.external.{}", link.link_id),
                    format!(
                        "External I/O link `{}` (`{}`) exposes un-gated DMA to the system.",
                        link.link_id,
                        link.bus_type.as_str()
                    ),
                    "Disable DMA on external USB-C/I/O links or gate them strictly behind an IOMMU + charge-only data switch.",
                ),
                Some(HardwareLocation {
                    net: Some(link.link_id.clone()),
                    ..HardwareLocation::default()
                }),
                Some(1.0),
                Some(0.0),
                None,
            ));
        }
    }

    // 8. BLOB_POLICY_VIOLATION & SILICON_NDA_LOCKED (with ADR 0006 B0-B4 surfacing)
    let mut openness_policy_pass = true;
    let mut blob_disclosures: Vec<BlobDisclosure> = Vec::new();
    let mut blob_exceptions_used: usize = 0;

    for truth in &bundle.component_truths {
        if truth.openness.nda_required {
            openness_policy_pass = false;
            diags.push(make_error(
                DiagnosticCode::AssetIntegrity,
                "SILICON_NDA_LOCKED",
                truth.mpn.clone(),
                format!(
                    "Component `{}` requires NDA-locked documentation or SDK.",
                    truth.mpn
                ),
                "Select a public-TRM, zero-NDA alternative verified via `electronics-part-finder` (`epf`).",
            ));
        }
        let max_allowed = max_tier_for_role(truth.role, policy);
        if truth.openness.tier.rank() > max_allowed.rank() {
            openness_policy_pass = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::AssetIntegrity,
                    "BLOB_POLICY_VIOLATION",
                    truth.mpn.clone(),
                    format!(
                        "Component `{}` openness tier `{}` exceeds policy ceiling `{}` for role `{:?}`.",
                        truth.mpn,
                        truth.openness.tier.as_str(),
                        max_allowed.as_str(),
                        truth.role
                    ),
                    "Replace with silicon meeting the trust-domain openness ceiling (`O0–O1` core, `O2` isolated radio only).",
                ),
                None,
                Some(f64::from(truth.openness.tier.rank())),
                Some(f64::from(max_allowed.rank())),
                None,
            ));
        }

        let core_role = is_core_role(truth.role);
        for blob in &truth.openness.blobs {
            let (sev, sev_explicit) = infer_blob_severity(blob, truth);
            let exec_stage = blob.execution_stage.unwrap_or(BlobExecutionStage::Unknown);
            let target_unit_label = blob.target_unit.as_deref().unwrap_or("unspecified");
            let exc = find_matching_exception(policy, truth.role, &blob.name);

            if core_role {
                let mut block_reasons: Vec<String> = Vec::new();
                if let Some(matched) = exc {
                    if !sev_explicit {
                        block_reasons.push(String::from("missing explicit blob severity"));
                    }
                    let role_ceiling = if truth.role == ComponentRole::ApplicationProcessor {
                        BlobSeverity::B2
                    } else {
                        BlobSeverity::B1
                    };
                    if sev > matched.max_severity || sev > role_ceiling {
                        block_reasons.push(format!(
                            "severity `{}` exceeds core waiver ceiling (`<= min({}, {})`)",
                            sev.as_str(),
                            matched.max_severity.as_str(),
                            role_ceiling.as_str()
                        ));
                    }
                    if sev <= BlobSeverity::B1 {
                        if exec_stage != BlobExecutionStage::BootInitOnce {
                            block_reasons.push(format!(
                                "execution_stage `{}` is not `boot_init_once`",
                                exec_stage.as_str()
                            ));
                        }
                        if !blob.redistributable
                            && !matched.allow_non_redistributable_eula.unwrap_or(false)
                        {
                            block_reasons.push(String::from(
                                "non-redistributable blob without allow_non_redistributable_eula=true",
                            ));
                        }
                    } else {
                        // ADR 0007: only AP may carry an explicit B2 exception, and only for
                        // redistributable isolated-coprocessor firmware (never host-privileged/EULA-locked).
                        if exec_stage != BlobExecutionStage::RuntimeIsolatedCoprocessor {
                            block_reasons.push(format!(
                                "B2 AP exception requires execution_stage `runtime_isolated_coprocessor`, got `{}`",
                                exec_stage.as_str()
                            ));
                        }
                        if !blob.redistributable {
                            block_reasons.push(String::from(
                                "B2 AP exception requires redistributable=true",
                            ));
                        }
                    }
                    if blob.dma_capable == Some(true) {
                        block_reasons.push(String::from(
                            "dma_capable=true is forbidden on core silicon",
                        ));
                    }
                    if block_reasons.is_empty() {
                        blob_exceptions_used += 1;
                        diags.push(with_details(
                            make_warning(
                                DiagnosticCode::AssetIntegrity,
                                "BLOB_POLICY_VIOLATION",
                                format!("{}:{}", truth.mpn, blob.name),
                                format!(
                                    "DISCLOSED CORE BLOB EXCEPTION [{}]: `{}` on `{}` ({}) — severity={}, stage={}, target_unit={}, dma_capable={:?}, redistributable={}, purpose=\"{}\". Justification: {}",
                                    matched.adr_ref,
                                    blob.name,
                                    truth.mpn,
                                    "core",
                                    sev.as_str(),
                                    exec_stage.as_str(),
                                    target_unit_label,
                                    blob.dma_capable,
                                    blob.redistributable,
                                    blob.purpose,
                                    matched.justification,
                                ),
                                "Keep exception pinned to ADR and verify no host-privileged or un-gated DMA access exists.",
                            ),
                            None,
                            Some(f64::from(sev.rank())),
                            Some(f64::from(role_ceiling.rank())),
                            None,
                        ));
                        blob_disclosures.push(BlobDisclosure {
                            mpn: truth.mpn.clone(),
                            role: truth.role,
                            blob_name: blob.name.clone(),
                            severity: sev,
                            severity_explicit: sev_explicit,
                            execution_stage: exec_stage,
                            target_unit: blob.target_unit.clone(),
                            dma_capable: blob.dma_capable,
                            redistributable: blob.redistributable,
                            signed: blob.signed,
                            purpose: blob.purpose.clone(),
                            status: String::from("allowed_by_exception"),
                            adr_ref: Some(matched.adr_ref.clone()),
                            justification: Some(matched.justification.clone()),
                        });
                    } else {
                        openness_policy_pass = false;
                        diags.push(with_details(
                            make_error(
                                DiagnosticCode::AssetIntegrity,
                                "BLOB_POLICY_VIOLATION",
                                format!("{}:{}", truth.mpn, blob.name),
                                format!(
                                    "Component `{}` blob `{}` (severity={}, stage={}, target_unit={}) violates `{}` exception: {}.",
                                    truth.mpn,
                                    blob.name,
                                    sev.as_str(),
                                    exec_stage.as_str(),
                                    target_unit_label,
                                    matched.adr_ref,
                                    block_reasons.join("; ")
                                ),
                                "RoT/EC permit only explicit B1 boot_init_once non-DMA blobs; AP additionally permits explicit redistributable B2 runtime_isolated_coprocessor non-DMA blobs backed by an ADR exception.",
                            ),
                            None,
                            Some(f64::from(sev.rank())),
                            Some(f64::from(role_ceiling.rank())),
                            None,
                        ));
                        blob_disclosures.push(BlobDisclosure {
                            mpn: truth.mpn.clone(),
                            role: truth.role,
                            blob_name: blob.name.clone(),
                            severity: sev,
                            severity_explicit: sev_explicit,
                            execution_stage: exec_stage,
                            target_unit: blob.target_unit.clone(),
                            dma_capable: blob.dma_capable,
                            redistributable: blob.redistributable,
                            signed: blob.signed,
                            purpose: blob.purpose.clone(),
                            status: String::from("blocked"),
                            adr_ref: Some(matched.adr_ref.clone()),
                            justification: Some(block_reasons.join("; ")),
                        });
                    }
                } else {
                    openness_policy_pass = false;
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::AssetIntegrity,
                            "BLOB_POLICY_VIOLATION",
                            format!("{}:{}", truth.mpn, blob.name),
                            format!(
                                "Component `{}` requires unwaived core binary blob `{}` (severity={}, stage={}, target_unit={}, redistributable={}, {}).",
                                truth.mpn,
                                blob.name,
                                sev.as_str(),
                                exec_stage.as_str(),
                                target_unit_label,
                                blob.redistributable,
                                blob.purpose
                            ),
                            "Replace with open firmware or add an explicit ADR-cited entry (<=B1 RoT/EC, <=B2 redistributable isolated-coprocessor AP) to `security_policy.allowed_blob_exceptions`.",
                        ),
                        None,
                        Some(f64::from(sev.rank())),
                        Some(f64::from(BlobSeverity::B0.rank())),
                        None,
                    ));
                    blob_disclosures.push(BlobDisclosure {
                        mpn: truth.mpn.clone(),
                        role: truth.role,
                        blob_name: blob.name.clone(),
                        severity: sev,
                        severity_explicit: sev_explicit,
                        execution_stage: exec_stage,
                        target_unit: blob.target_unit.clone(),
                        dma_capable: blob.dma_capable,
                        redistributable: blob.redistributable,
                        signed: blob.signed,
                        purpose: blob.purpose.clone(),
                        status: String::from("blocked"),
                        adr_ref: None,
                        justification: None,
                    });
                }
            } else {
                // Isolated peripheral: allow B0-B2 when redistributable and tier <= max_allowed.
                let peripheral_ok = blob.redistributable
                    && sev <= BlobSeverity::B2
                    && truth.openness.tier.rank() <= max_allowed.rank();
                if peripheral_ok {
                    blob_disclosures.push(BlobDisclosure {
                        mpn: truth.mpn.clone(),
                        role: truth.role,
                        blob_name: blob.name.clone(),
                        severity: sev,
                        severity_explicit: sev_explicit,
                        execution_stage: exec_stage,
                        target_unit: blob.target_unit.clone(),
                        dma_capable: blob.dma_capable,
                        redistributable: blob.redistributable,
                        signed: blob.signed,
                        purpose: blob.purpose.clone(),
                        status: String::from("allowed_by_tier"),
                        adr_ref: None,
                        justification: None,
                    });
                } else if let Some(matched) = exc
                    && sev <= matched.max_severity
                    && sev <= BlobSeverity::B2
                    && (blob.redistributable
                        || matched.allow_non_redistributable_eula.unwrap_or(false))
                {
                    blob_exceptions_used += 1;
                    diags.push(with_details(
                        make_warning(
                            DiagnosticCode::AssetIntegrity,
                            "BLOB_POLICY_VIOLATION",
                            format!("{}:{}", truth.mpn, blob.name),
                            format!(
                                "DISCLOSED PERIPHERAL BLOB EXCEPTION [{}]: `{}` on `{}` — severity={}, stage={}, redistributable={}. Justification: {}",
                                matched.adr_ref,
                                blob.name,
                                truth.mpn,
                                sev.as_str(),
                                exec_stage.as_str(),
                                blob.redistributable,
                                matched.justification,
                            ),
                            "Confirm isolated peripheral stays behind hardware kill switch.",
                        ),
                        None,
                        Some(f64::from(sev.rank())),
                        Some(f64::from(BlobSeverity::B2.rank())),
                        None,
                    ));
                    blob_disclosures.push(BlobDisclosure {
                        mpn: truth.mpn.clone(),
                        role: truth.role,
                        blob_name: blob.name.clone(),
                        severity: sev,
                        severity_explicit: sev_explicit,
                        execution_stage: exec_stage,
                        target_unit: blob.target_unit.clone(),
                        dma_capable: blob.dma_capable,
                        redistributable: blob.redistributable,
                        signed: blob.signed,
                        purpose: blob.purpose.clone(),
                        status: String::from("allowed_by_exception"),
                        adr_ref: Some(matched.adr_ref.clone()),
                        justification: Some(matched.justification.clone()),
                    });
                } else {
                    openness_policy_pass = false;
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::AssetIntegrity,
                            "BLOB_POLICY_VIOLATION",
                            format!("{}:{}", truth.mpn, blob.name),
                            format!(
                                "Component `{}` requires disallowed binary blob `{}` (severity={}, stage={}, redistributable={}, {}).",
                                truth.mpn,
                                blob.name,
                                sev.as_str(),
                                exec_stage.as_str(),
                                blob.redistributable,
                                blob.purpose
                            ),
                            "Replace with silicon using open firmware or redistributable signed B2 blobs.",
                        ),
                        None,
                        Some(f64::from(sev.rank())),
                        Some(f64::from(BlobSeverity::B2.rank())),
                        None,
                    ));
                    blob_disclosures.push(BlobDisclosure {
                        mpn: truth.mpn.clone(),
                        role: truth.role,
                        blob_name: blob.name.clone(),
                        severity: sev,
                        severity_explicit: sev_explicit,
                        execution_stage: exec_stage,
                        target_unit: blob.target_unit.clone(),
                        dma_capable: blob.dma_capable,
                        redistributable: blob.redistributable,
                        signed: blob.signed,
                        purpose: blob.purpose.clone(),
                        status: String::from("blocked"),
                        adr_ref: None,
                        justification: None,
                    });
                }
            }
        }
    }

    let boot_nor_mux_verified = extras.and_then(|e| e.boot_nor_mux.as_ref()).map(|mux| {
        let ok = audit_boot_nor_mux(mux, &mut diags);
        if !ok {
            rot_chain_complete = false;
        }
        ok
    });
    let ec_protocol_verified = extras
        .and_then(|e| e.ec_protocol.as_ref())
        .map(|proto| audit_ec_protocol(proto, &mut diags));

    let elapsed_ms = u64::try_from(start.elapsed().as_millis()).unwrap_or(u64::MAX);
    let mut report = VerifierReport::from_diagnostics(TOOL_NAME, strict, Some(elapsed_ms), diags);
    report.metrics.insert(
        String::from("kill_switches_checked"),
        json!(intent.kill_switches.len()),
    );
    report
        .metrics
        .insert(String::from("dma_paths_exposed"), json!(dma_paths.len()));
    report.metrics.insert(
        String::from("rot_chain_complete"),
        json!(rot_chain_complete),
    );
    report.facts.insert(
        String::from("openness_policy_pass"),
        json!(openness_policy_pass),
    );
    report
        .facts
        .insert(String::from("debug_fuse_locked"), json!(debug_fuse_locked));
    if let Some(mux_ok) = boot_nor_mux_verified {
        report
            .facts
            .insert(String::from("boot_nor_mux_verified"), json!(mux_ok));
    }
    if let Some(proto_ok) = ec_protocol_verified {
        report
            .facts
            .insert(String::from("ec_protocol_verified"), json!(proto_ok));
    }
    if !blob_disclosures.is_empty() {
        report.metrics.insert(
            String::from("blobs_disclosed"),
            json!(blob_disclosures.len()),
        );
        report.metrics.insert(
            String::from("blob_exceptions_used"),
            json!(blob_exceptions_used),
        );
        report.facts.insert(
            String::from("blob_disclosures"),
            serde_json::to_value(&blob_disclosures).unwrap_or_else(|_| json!([])),
        );
    }

    let proof = SecurityProofGraph {
        board_id: intent.board_id.clone(),
        trust_domain_count: intent.trust_domains.len(),
        bus_link_count: intent.bus_links.len(),
        dma_exposed_paths: dma_paths,
        kill_switch_audit: kill_audit,
        rot_chain_complete,
        debug_fuse_locked,
        openness_policy_pass,
        blob_disclosures,
    };

    (report, proof)
}

fn max_tier_for_role(role: ComponentRole, policy: &SecurityPolicy) -> OpennessTier {
    match role {
        ComponentRole::ApplicationProcessor => policy
            .max_openness_tier
            .application_processor
            .min(OpennessTier::O1),
        ComponentRole::RootOfTrust => policy.max_openness_tier.root_of_trust.min(OpennessTier::O1),
        ComponentRole::EmbeddedController => policy
            .max_openness_tier
            .embedded_controller
            .min(OpennessTier::O1),
        ComponentRole::CellularBaseband => policy
            .max_openness_tier
            .cellular_baseband
            .min(OpennessTier::O2),
        ComponentRole::WifiBtRadio => policy.max_openness_tier.wifi_bt_radio.min(OpennessTier::O2),
        _ => OpennessTier::O2,
    }
}

fn find_dma_exposure_paths(
    intent: &ElectricalIntent,
    domain_classes: &BTreeMap<&str, TrustDomainClass>,
) -> Vec<DmaExposurePath> {
    let mut adj: BTreeMap<&str, Vec<(&str, &str)>> = BTreeMap::new();
    for link in &intent.bus_links {
        if is_dma_exposed_link(link) {
            adj.entry(link.from_domain.as_str())
                .or_default()
                .push((link.to_domain.as_str(), link.link_id.as_str()));
            adj.entry(link.to_domain.as_str())
                .or_default()
                .push((link.from_domain.as_str(), link.link_id.as_str()));
        }
    }

    let mut exposed = Vec::new();
    for dom in &intent.trust_domains {
        let is_untrusted_radio = matches!(dom.class, TrustDomainClass::Baseband)
            || (dom.untrusted
                && matches!(dom.class, TrustDomainClass::WifiBt | TrustDomainClass::Gnss));
        if !is_untrusted_radio {
            continue;
        }
        let mut queue: VecDeque<(String, Vec<String>, Vec<String>)> = VecDeque::new();
        let mut visited: BTreeSet<String> = BTreeSet::new();
        queue.push_back((
            dom.domain_id.clone(),
            vec![dom.domain_id.clone()],
            Vec::new(),
        ));
        visited.insert(dom.domain_id.clone());

        while let Some((curr, dom_path, link_path)) = queue.pop_front() {
            if let Some(neighbors) = adj.get(curr.as_str()) {
                for &(next_dom, link_id) in neighbors {
                    if !visited.insert(next_dom.to_string()) {
                        continue;
                    }
                    let mut next_doms = dom_path.clone();
                    next_doms.push(next_dom.to_string());
                    let mut next_links = link_path.clone();
                    next_links.push(link_id.to_string());
                    if domain_classes.get(next_dom) == Some(&TrustDomainClass::ApRichOs) {
                        exposed.push(DmaExposurePath {
                            source_domain: dom.domain_id.clone(),
                            target_domain: next_dom.to_string(),
                            domain_path: next_doms,
                            link_ids: next_links,
                        });
                    } else {
                        queue.push_back((next_dom.to_string(), next_doms, next_links));
                    }
                }
            }
        }
    }

    exposed
}
