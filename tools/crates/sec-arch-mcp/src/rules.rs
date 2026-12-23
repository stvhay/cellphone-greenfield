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

use phone_contract::intent::PowerRail;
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

fn is_core_power_rail_name(rail_id: &str) -> bool {
    let upper = rail_id.to_ascii_uppercase();
    upper == "1V8_AON"
        || upper == "VSYS_NVDC"
        || upper == "VDD_3V3_IO"
        || upper.starts_with("VDD_LOGIC")
        || upper.starts_with("VDD_CPU")
        || upper.starts_with("VDD_DDR")
}

fn is_core_sink_instance(
    inst: &Instance,
    domain_classes: &BTreeMap<&str, TrustDomainClass>,
    truths_by_mpn: &BTreeMap<&str, &ComponentTruth>,
) -> bool {
    if let Some(truth) = truths_by_mpn.get(inst.mpn.as_str()) {
        if matches!(
            truth.role,
            ComponentRole::ApplicationProcessor
                | ComponentRole::RootOfTrust
                | ComponentRole::EmbeddedController
        ) {
            return true;
        }
        // Explicitly allow helper ICs (load switches, isolators, PMIC, charger, telemetry)
        // whose ComponentTruth role is non-core even when placed in `dom_ec`.
        if domain_classes.get(inst.trust_domain.as_str())
            == Some(&TrustDomainClass::EmbeddedController)
        {
            return false;
        }
    }
    match domain_classes.get(inst.trust_domain.as_str()).copied() {
        Some(TrustDomainClass::ApRichOs | TrustDomainClass::RootOfTrust) => true,
        Some(TrustDomainClass::EmbeddedController) => {
            let hid = inst.hierarchical_id.to_ascii_lowercase();
            hid.starts_with("ec.") || hid.starts_with("mcu.")
        }
        _ => false,
    }
}

fn core_sinks_for_rail<'a>(
    rail: &'a PowerRail,
    instances_by_id: &BTreeMap<&str, &Instance>,
    instances_by_refdes: &BTreeMap<&str, &Instance>,
    domain_classes: &BTreeMap<&str, TrustDomainClass>,
    truths_by_mpn: &BTreeMap<&str, &ComponentTruth>,
) -> Vec<&'a str> {
    let mut hits = Vec::new();
    let Some(sinks) = rail.sinks.as_deref() else {
        return hits;
    };
    for sink in sinks {
        let inst = instances_by_id
            .get(sink.as_str())
            .or_else(|| instances_by_refdes.get(sink.as_str()))
            .copied();
        if let Some(i) = inst
            && is_core_sink_instance(i, domain_classes, truths_by_mpn)
        {
            hits.push(sink.as_str());
        }
    }
    hits
}

fn ident_tokens(raw: &str) -> Vec<String> {
    raw.split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|tok| !tok.is_empty())
        .map(|tok| tok.to_ascii_lowercase())
        .collect()
}

fn has_token(tokens: &[String], target: &str) -> bool {
    tokens.iter().any(|t| t == target)
}

fn has_any_token(tokens: &[String], targets: &[&str]) -> bool {
    targets.iter().any(|target| has_token(tokens, target))
}

fn is_valid_ri_signal(tokens: &[String]) -> bool {
    // Reject bare "RI"/"RING" (single-token stubs) and substring matches like PRIMARY/SPRING.
    tokens.len() >= 2 && has_any_token(tokens, &["ri", "ring"])
}

fn is_pcm_clk_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["pcm", "i2s"]) && has_any_token(tokens, &["clk", "sclk", "bclk"])
}

fn is_pcm_sync_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["pcm", "i2s"]) && has_any_token(tokens, &["sync", "lrck", "fs", "ws"])
}

fn is_pcm_din_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["pcm", "i2s"])
        && has_any_token(tokens, &["din", "sdi", "sdi0", "dsdin"])
}

fn is_pcm_dout_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["pcm", "i2s"])
        && has_any_token(tokens, &["dout", "sdo", "sdo0", "asdout"])
}

fn is_uart_tx_signal(tokens: &[String]) -> bool {
    if has_any_token(tokens, &["usb", "usb2", "usb3", "pcie"]) {
        return false;
    }
    (has_token(tokens, "uart") && has_any_token(tokens, &["tx", "txd"]))
        || (tokens.len() >= 2 && has_token(tokens, "txd"))
}

fn is_uart_rx_signal(tokens: &[String]) -> bool {
    if has_any_token(tokens, &["usb", "usb2", "usb3", "pcie"]) {
        return false;
    }
    (has_token(tokens, "uart") && has_any_token(tokens, &["rx", "rxd"]))
        || (tokens.len() >= 2 && has_token(tokens, "rxd"))
}

fn is_sdio_role_signal(tokens: &[String], role_tokens: &[&str]) -> bool {
    has_any_token(tokens, &["sdio", "sdmmc"]) && has_any_token(tokens, role_tokens)
}

fn is_usb2_dp_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["usb", "usb2"])
        && !has_token(tokens, "usb3")
        && has_any_token(tokens, &["dp", "dplus"])
}

fn is_usb2_dm_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["usb", "usb2"])
        && !has_token(tokens, "usb3")
        && has_any_token(tokens, &["dm", "dminus"])
}

fn is_usb3_pos_leg_token(tokens: &[String]) -> bool {
    has_any_token(tokens, &["p", "pos", "plus", "dp"])
}

fn is_usb3_neg_leg_token(tokens: &[String]) -> bool {
    has_any_token(tokens, &["n", "neg", "minus", "dn"])
}

fn is_usb3_tx_p_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["usb", "usb3"])
        && (has_any_token(tokens, &["txp", "sstxp"])
            || (has_any_token(tokens, &["tx", "sstx"])
                && is_usb3_pos_leg_token(tokens)
                && !is_usb3_neg_leg_token(tokens)))
}

fn is_usb3_tx_n_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["usb", "usb3"])
        && (has_any_token(tokens, &["txn", "sstxn"])
            || (has_any_token(tokens, &["tx", "sstx"])
                && is_usb3_neg_leg_token(tokens)
                && !is_usb3_pos_leg_token(tokens)))
}

fn is_usb3_rx_p_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["usb", "usb3"])
        && (has_any_token(tokens, &["rxp", "ssrxp"])
            || (has_any_token(tokens, &["rx", "ssrx"])
                && is_usb3_pos_leg_token(tokens)
                && !is_usb3_neg_leg_token(tokens)))
}

fn is_usb3_rx_n_signal(tokens: &[String]) -> bool {
    has_any_token(tokens, &["usb", "usb3"])
        && (has_any_token(tokens, &["rxn", "ssrxn"])
            || (has_any_token(tokens, &["rx", "ssrx"])
                && is_usb3_neg_leg_token(tokens)
                && !is_usb3_pos_leg_token(tokens)))
}

fn is_usb3_tx_pair_alias(tokens: &[String]) -> bool {
    has_token(tokens, "usb3")
        && has_any_token(tokens, &["tx", "sstx"])
        && !is_usb3_pos_leg_token(tokens)
        && !is_usb3_neg_leg_token(tokens)
        && !has_any_token(tokens, &["txp", "txn", "sstxp", "sstxn"])
}

fn is_usb3_rx_pair_alias(tokens: &[String]) -> bool {
    has_token(tokens, "usb3")
        && has_any_token(tokens, &["rx", "ssrx"])
        && !is_usb3_pos_leg_token(tokens)
        && !is_usb3_neg_leg_token(tokens)
        && !has_any_token(tokens, &["rxp", "rxn", "ssrxp", "ssrxn"])
}

/// Attempts to pick one distinct signal index per required predicate from `sig_tokens`,
/// respecting already-used indices and multi-link distinguishing tokens.
fn match_signal_roles(
    sig_tokens: &[Vec<String>],
    used_indices: &BTreeSet<usize>,
    own_distinct: &BTreeSet<String>,
    other_distinct: &BTreeSet<String>,
    predicates: &[fn(&[String]) -> bool],
) -> Option<Vec<usize>> {
    let is_eligible = |idx: usize| -> bool {
        if used_indices.contains(&idx) {
            return false;
        }
        let toks = &sig_tokens[idx];
        let matches_own = toks.iter().any(|t| own_distinct.contains(t));
        let matches_other = toks.iter().any(|t| other_distinct.contains(t));
        !(matches_other && !matches_own)
    };

    // Build candidate lists, preferring signals that carry an own distinguishing token.
    let mut candidates: Vec<Vec<usize>> = Vec::with_capacity(predicates.len());
    for pred in predicates {
        let mut preferred = Vec::new();
        let mut fallback = Vec::new();
        for (idx, toks) in sig_tokens.iter().enumerate() {
            if !is_eligible(idx) || !pred(toks) {
                continue;
            }
            if !own_distinct.is_empty() && toks.iter().any(|t| own_distinct.contains(t)) {
                preferred.push(idx);
            } else {
                fallback.push(idx);
            }
        }
        preferred.extend(fallback);
        if preferred.is_empty() {
            return None;
        }
        candidates.push(preferred);
    }

    // Greedy distinct selection (roles are mutually disjoint in practice, with backtracking for safety).
    fn backtrack(role_idx: usize, candidates: &[Vec<usize>], chosen: &mut Vec<usize>) -> bool {
        if role_idx == candidates.len() {
            return true;
        }
        for &sig_idx in &candidates[role_idx] {
            if chosen.contains(&sig_idx) {
                continue;
            }
            chosen.push(sig_idx);
            if backtrack(role_idx + 1, candidates, chosen) {
                return true;
            }
            chosen.pop();
        }
        false
    }

    let mut chosen = Vec::with_capacity(predicates.len());
    if backtrack(0, &candidates, &mut chosen) {
        Some(chosen)
    } else {
        None
    }
}

fn match_gpio_link_signal(
    link: &BusLink,
    sig_tokens: &[Vec<String>],
    used_indices: &BTreeSet<usize>,
    own_distinct: &BTreeSet<String>,
    other_distinct: &BTreeSet<String>,
) -> Option<Vec<usize>> {
    let link_toks = ident_tokens(&link.link_id);
    let stripped_link_toks: Vec<String> =
        if link_toks.first().is_some_and(|t| t == "link") && link_toks.len() >= 2 {
            link_toks[1..].to_vec()
        } else {
            link_toks.clone()
        };

    let matches_role = |toks: &[String]| -> bool {
        if has_any_token(&link_toks, &["ri", "ring"]) {
            is_valid_ri_signal(toks)
        } else if has_any_token(&link_toks, &["reset", "rst"]) {
            toks.len() >= 2 && has_any_token(toks, &["reset", "rst"])
        } else if (has_token(&link_toks, "reg") && has_token(&link_toks, "on"))
            || has_token(&link_toks, "regon")
        {
            (has_token(toks, "reg") && has_token(toks, "on")) || has_token(toks, "regon")
        } else if has_any_token(&link_toks, &["1pps", "pps"]) {
            has_any_token(toks, &["1pps", "pps"])
        } else if has_token(&link_toks, "lpo") {
            has_token(toks, "lpo")
        } else {
            toks.len() >= 2
                && (toks == link_toks.as_slice() || toks == stripped_link_toks.as_slice())
        }
    };

    let mut preferred = Vec::new();
    let mut fallback = Vec::new();
    for (idx, toks) in sig_tokens.iter().enumerate() {
        if used_indices.contains(&idx) {
            continue;
        }
        let matches_own = toks.iter().any(|t| own_distinct.contains(t));
        let matches_other = toks.iter().any(|t| other_distinct.contains(t));
        if matches_other && !matches_own {
            continue;
        }
        if !matches_role(toks) {
            continue;
        }
        if !own_distinct.is_empty() && matches_own {
            preferred.push(idx);
        } else {
            fallback.push(idx);
        }
    }
    preferred
        .into_iter()
        .chain(fallback)
        .next()
        .map(|idx| vec![idx])
}

fn match_bus_link_signals(
    link: &BusLink,
    sig_tokens: &[Vec<String>],
    used_indices: &BTreeSet<usize>,
    own_distinct: &BTreeSet<String>,
    other_distinct: &BTreeSet<String>,
) -> Option<Vec<usize>> {
    match link.bus_type {
        BusType::I2s => match_signal_roles(
            sig_tokens,
            used_indices,
            own_distinct,
            other_distinct,
            &[
                is_pcm_clk_signal,
                is_pcm_sync_signal,
                is_pcm_din_signal,
                is_pcm_dout_signal,
            ],
        ),
        BusType::Gpio => {
            match_gpio_link_signal(link, sig_tokens, used_indices, own_distinct, other_distinct)
        }
        BusType::Uart => match_signal_roles(
            sig_tokens,
            used_indices,
            own_distinct,
            other_distinct,
            &[is_uart_tx_signal, is_uart_rx_signal],
        ),
        BusType::Sdio => match_signal_roles(
            sig_tokens,
            used_indices,
            own_distinct,
            other_distinct,
            &[
                |t| is_sdio_role_signal(t, &["clk"]),
                |t| is_sdio_role_signal(t, &["cmd"]),
                |t| is_sdio_role_signal(t, &["d0", "data0"]),
                |t| is_sdio_role_signal(t, &["d1", "data1"]),
                |t| is_sdio_role_signal(t, &["d2", "data2"]),
                |t| is_sdio_role_signal(t, &["d3", "data3"]),
            ],
        ),
        BusType::Usb2 => match_signal_roles(
            sig_tokens,
            used_indices,
            own_distinct,
            other_distinct,
            &[is_usb2_dp_signal, is_usb2_dm_signal],
        ),
        BusType::Usb3 => match_signal_roles(
            sig_tokens,
            used_indices,
            own_distinct,
            other_distinct,
            &[
                is_usb3_tx_p_signal,
                is_usb3_tx_n_signal,
                is_usb3_rx_p_signal,
                is_usb3_rx_n_signal,
            ],
        )
        .or_else(|| {
            match_signal_roles(
                sig_tokens,
                used_indices,
                own_distinct,
                other_distinct,
                &[is_usb3_tx_pair_alias, is_usb3_rx_pair_alias],
            )
        }),
        _ => None,
    }
}

const CANONICAL_AP_FSPI_BUSES: [&str; 6] = [
    "ap_fspi_m2",
    "ap_fspi_m0",
    "ap_fspi",
    "fspi_m2",
    "fspi_m0",
    "fspi",
];

const CANONICAL_EC_OPCODES: [(u8, &str, &str); 8] = [
    (0x01, "GET_SWITCH_STATE", "read"),
    (0x02, "GET_RAIL_TELEMETRY", "read"),
    (0x03, "GET_BATTERY_PD", "read"),
    (0x04, "GET_BOOT_STATUS", "read"),
    (0x05, "ACK_BOOT_OK", "write"),
    (0x06, "GET_WAKE_REASON", "read"),
    (0x07, "SET_RTC_ALARM", "write"),
    (0x08, "SET_CHARGE_LIMIT_CONSERVATIVE", "write"),
];

const FORBIDDEN_EC_OPCODE_SUBSTRINGS: [&str; 9] = [
    "KILL", "DISABLE", "BYPASS", "OVERRIDE", "SW1", "SW2", "SW3", "SW4", "SW5",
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

fn parse_i2c_addr_7bit(raw: &str) -> Option<u8> {
    parse_opcode_hex(raw).filter(|&addr| addr <= 0x7F)
}

const CANONICAL_EC_TARGET_ADDR_7BIT: u8 = 0x38;

fn is_nor_spi_link_id(link_id: &str) -> bool {
    let toks = ident_tokens(link_id);
    has_any_token(&toks, &["nor", "flash", "fspi", "boot", "mux"])
}

fn is_spi_nor_flash_instance(inst: &Instance) -> bool {
    let hid_toks = ident_tokens(&inst.hierarchical_id);
    let mpn_upper = inst.mpn.trim().to_ascii_uppercase();
    let is_non_nor_storage = has_any_token(
        &hid_toks,
        &[
            "emmc", "ufs", "lpddr", "lpddr4", "lpddr4x", "lpddr5", "ddr", "dram", "sd", "sdcard",
        ],
    ) || mpn_upper.contains("EMMC")
        || mpn_upper.contains("UFS");
    if is_non_nor_storage {
        return false;
    }
    let hid_is_nor = has_any_token(&hid_toks, &["nor", "flash", "spiflash", "fspi"]);
    let mpn_is_nor = [
        "W25Q", "GD25", "MX25", "MT25Q", "IS25", "S25FL", "AT25", "SST26",
    ]
    .iter()
    .any(|pfx| mpn_upper.starts_with(pfx));
    hid_is_nor || mpn_is_nor
}

fn tmux1574_channel(signal: &str) -> Option<(u8, char)> {
    let s = signal.trim().to_ascii_uppercase();
    let bytes = s.as_bytes();
    if bytes.len() < 3 || bytes[0] != b'S' || !(b'1'..=b'4').contains(&bytes[1]) {
        return None;
    }
    if bytes[2] != b'A' && bytes[2] != b'B' {
        return None;
    }
    if bytes.len() > 3 && bytes[3].is_ascii_alphanumeric() {
        return None;
    }
    Some((bytes[1] - b'0', bytes[2] as char))
}

fn tmux1574_ec_role_matches(channel: u8, signal: &str) -> bool {
    let toks = ident_tokens(signal);
    match channel {
        1 => has_any_token(&toks, &["cs", "csn", "cs0n", "nss"]),
        2 => has_any_token(&toks, &["sck", "clk", "sclk"]),
        3 => has_any_token(&toks, &["mosi", "di", "io0", "d0"]),
        4 => has_any_token(&toks, &["miso", "do", "io1", "d1"]),
        _ => false,
    }
}

fn tmux1574_ap_role_matches(channel: u8, signal: &str) -> bool {
    let toks = ident_tokens(signal);
    match channel {
        1 => has_any_token(&toks, &["cs", "csn", "cs0n", "nss"]),
        2 => has_any_token(&toks, &["clk", "sck", "sclk"]),
        3 => has_any_token(&toks, &["d0", "io0", "di", "mosi"]),
        4 => has_any_token(&toks, &["d1", "io1", "do", "miso"]),
        _ => false,
    }
}

fn audit_boot_nor_mux(
    mux: &BootNorMuxSpec,
    intent: &ElectricalIntent,
    instances_by_id: &BTreeMap<&str, &Instance>,
    domain_classes: &BTreeMap<&str, TrustDomainClass>,
    diags: &mut Vec<Diagnostic>,
) -> bool {
    let mut ok = true;
    if mux.schema_version != "0.1.0" {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` declares unsupported schema_version `{}` (expected `0.1.0`).",
                    mux.mux_ref, mux.schema_version
                ),
                "Set `boot_nor_mux.schema_version` to `\"0.1.0\"`.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }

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

    // Cross-check flash_ref and mux_ref against intent.instances
    let flash_inst = instances_by_id.get(mux.flash_ref.as_str()).copied();
    match flash_inst {
        None => {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.flash_ref.clone(),
                    format!(
                        "Boot NOR flash_ref `{}` does not resolve to any instance in `intent.instances`.",
                        mux.flash_ref
                    ),
                    "Declare the shared boot SPI-NOR instance in `intent.instances` matching `boot_nor_mux.flash_ref`.",
                ),
                None,
                Some(0.0),
                Some(1.0),
                None,
            ));
        }
        Some(inst) => {
            let in_rot_domain = domain_classes.get(inst.trust_domain.as_str())
                == Some(&TrustDomainClass::RootOfTrust);
            if !in_rot_domain || !is_spi_nor_flash_instance(inst) {
                ok = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::Unconnected,
                        "ROT_BOOTCHAIN_BROKEN",
                        mux.flash_ref.clone(),
                        format!(
                            "Boot NOR flash_ref `{}` (`{}`, domain `{}`) must identify a SPI-NOR flash in a `root_of_trust` domain (not eMMC/UFS/non-NOR storage).",
                            mux.flash_ref, inst.mpn, inst.trust_domain
                        ),
                        "Point `boot_nor_mux.flash_ref` to the discrete SPI-NOR boot flash (e.g., `memory.boot_nor.U24` / `W25Q256JWEIQ`) placed in a `root_of_trust` domain.",
                    ),
                    None,
                    Some(0.0),
                    Some(1.0),
                    None,
                ));
            }
        }
    }

    let mux_inst = instances_by_id.get(mux.mux_ref.as_str()).copied();
    match mux_inst {
        None => {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.mux_ref.clone(),
                    format!(
                        "Boot NOR mux_ref `{}` does not resolve to any instance in `intent.instances`.",
                        mux.mux_ref
                    ),
                    "Declare the boot NOR mux instance (e.g., `security.nor_mux.U43`) in `intent.instances`.",
                ),
                None,
                Some(0.0),
                Some(1.0),
                None,
            ));
        }
        Some(inst) => {
            if inst.mpn != mux.mux_mpn {
                ok = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::Unconnected,
                        "ROT_BOOTCHAIN_BROKEN",
                        mux.mux_ref.clone(),
                        format!(
                            "Boot NOR mux `{}` instance MPN `{}` disagrees with `mux_mpn` `{}`.",
                            mux.mux_ref, inst.mpn, mux.mux_mpn
                        ),
                        "Keep `boot_nor_mux.mux_mpn` identical to the `intent.instances` MPN for `mux_ref`.",
                    ),
                    None,
                    Some(0.0),
                    Some(1.0),
                    None,
                ));
            }
        }
    }

    if mux.flash_ref == mux.mux_ref {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR `flash_ref` and `mux_ref` cannot reference the same instance `{}`.",
                    mux.mux_ref
                ),
                "Use distinct instances for the boot SPI-NOR flash and its hardware bus mux.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }

    // Cross-check ec_spi_bus in pinmux_assignments
    let ec_bus = mux.ec_spi_bus.trim();
    let ec_bus_in_pinmux = !ec_bus.is_empty()
        && intent
            .pinmux_assignments
            .iter()
            .any(|p| p.bus_id.as_deref() == Some(ec_bus));
    if !ec_bus_in_pinmux {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` EC SPI bus `{}` is missing from `intent.pinmux_assignments`.",
                    mux.mux_ref, mux.ec_spi_bus
                ),
                "Assign the EC SPI bus pins (e.g., `ec_spi3`) to `intent.pinmux_assignments`.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }

    // Validate canonical AP FSPI bus name and presence in pinmux_assignments
    let ap_bus = mux.ap_fspi_bus.trim();
    let ap_bus_lower = ap_bus.to_ascii_lowercase();
    if !CANONICAL_AP_FSPI_BUSES.contains(&ap_bus_lower.as_str()) {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` routes AP side to non-canonical FSPI bus `{}`; expected one of {:?}.",
                    mux.mux_ref, mux.ap_fspi_bus, CANONICAL_AP_FSPI_BUSES
                ),
                "Wire the AP side of the boot NOR mux to a canonical RK3588S FSPI bus (e.g., `ap_fspi_m2`).",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    } else if !intent
        .pinmux_assignments
        .iter()
        .any(|p| p.bus_id.as_deref() == Some(ap_bus))
    {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` AP FSPI bus `{}` is missing from `intent.pinmux_assignments`.",
                    mux.mux_ref, mux.ap_fspi_bus
                ),
                "Assign the AP FSPI bus pins (e.g., `ap_fspi_m2`) to `intent.pinmux_assignments`.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }

    let is_tmux1574 = mux
        .mux_mpn
        .trim()
        .to_ascii_uppercase()
        .starts_with("TMUX1574");

    // Require SEL and EN_N control pinmux assignments for mux_ref
    let sel_pins: Vec<_> = intent
        .pinmux_assignments
        .iter()
        .filter(|p| p.peripheral == mux.mux_ref && p.signal.eq_ignore_ascii_case("SEL"))
        .collect();
    let en_n_pins: Vec<_> = intent
        .pinmux_assignments
        .iter()
        .filter(|p| p.peripheral == mux.mux_ref && p.signal.eq_ignore_ascii_case("EN_N"))
        .collect();
    if sel_pins.is_empty() || en_n_pins.is_empty() {
        ok = false;
        let mut missing_ctrl = Vec::new();
        if sel_pins.is_empty() {
            missing_ctrl.push("SEL");
        }
        if en_n_pins.is_empty() {
            missing_ctrl.push("EN_N");
        }
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` is missing required EC control pinmux assignment(s): [{}].",
                    mux.mux_ref,
                    missing_ctrl.join(", ")
                ),
                "Bind both `SEL` and `EN_N` control pins for `mux_ref` in `intent.pinmux_assignments`.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }

    if is_tmux1574 {
        if !sel_pins.is_empty()
            && !sel_pins
                .iter()
                .all(|p| has_token(&ident_tokens(&p.pad_id), "pb3"))
        {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.mux_ref.clone(),
                    format!(
                        "Boot NOR mux `{}` (`{}`) `SEL` control pinmux must bind to EC pad `PB3` (got [{}]).",
                        mux.mux_ref,
                        mux.mux_mpn,
                        sel_pins
                            .iter()
                            .map(|p| p.pad_id.as_str())
                            .collect::<Vec<_>>()
                            .join(", ")
                    ),
                    "Bind `SEL` on `mux_ref` to EC pad `PB3` (e.g., `EC_PB3_NOR_MUX_SEL` with ext 10 kOhm pull-down).",
                ),
                None,
                Some(0.0),
                Some(1.0),
                None,
            ));
        }
        if !en_n_pins.is_empty()
            && !en_n_pins
                .iter()
                .all(|p| has_token(&ident_tokens(&p.pad_id), "pb4"))
        {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.mux_ref.clone(),
                    format!(
                        "Boot NOR mux `{}` (`{}`) `EN_N` control pinmux must bind to EC pad `PB4` (got [{}]).",
                        mux.mux_ref,
                        mux.mux_mpn,
                        en_n_pins
                            .iter()
                            .map(|p| p.pad_id.as_str())
                            .collect::<Vec<_>>()
                            .join(", ")
                    ),
                    "Bind `EN_N` on `mux_ref` to EC pad `PB4` (e.g., `EC_PB4_NOR_MUX_EN_N` with ext 10 kOhm pull-up).",
                ),
                None,
                Some(0.0),
                Some(1.0),
                None,
            ));
        }
    }

    // Enforce TI TMUX1574 Table 1 SEL polarity & complete 4-channel wiring:
    // SEL=0 selects A-side (all 4 distinct S1A..S4A -> EC SPI), SEL=1 selects B-side (all 4 distinct S1B..S4B -> AP FSPI).
    if is_tmux1574 && mux.ec_owns_at_reset {
        let ec_mux_pins: Vec<_> = intent
            .pinmux_assignments
            .iter()
            .filter(|p| p.peripheral == mux.mux_ref && p.bus_id.as_deref() == Some(ec_bus))
            .collect();
        let ap_mux_pins: Vec<_> = intent
            .pinmux_assignments
            .iter()
            .filter(|p| p.peripheral == mux.mux_ref && p.bus_id.as_deref() == Some(ap_bus))
            .collect();

        let mut ec_channels: BTreeSet<u8> = BTreeSet::new();
        let mut ec_valid = !ec_mux_pins.is_empty();
        for pin in &ec_mux_pins {
            match tmux1574_channel(&pin.signal) {
                Some((ch, 'A')) if tmux1574_ec_role_matches(ch, &pin.signal) => {
                    if !ec_channels.insert(ch) {
                        ec_valid = false;
                    }
                }
                _ => {
                    ec_valid = false;
                }
            }
        }
        if !ec_valid || ec_channels.len() != 4 {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.mux_ref.clone(),
                    format!(
                        "Boot NOR mux `{}` (`{}`) must route all 4 distinct EC SPI `{}` channels `S1A` (CS/NSS), `S2A` (SCK/CLK), `S3A` (MOSI/DI), and `S4A` (MISO/DO) through A-side (TI TMUX1574 selects A when `SEL=0` at reset).",
                        mux.mux_ref, mux.mux_mpn, mux.ec_spi_bus
                    ),
                    "Wire all 4 `ec_spi_bus` pins on `mux_ref` strictly to `S1A_CS_N`, `S2A_SCK`, `S3A_MOSI`, and `S4A_MISO`.",
                ),
                None,
                Some(ec_channels.len() as f64),
                Some(4.0),
                None,
            ));
        }

        let mut ap_channels: BTreeSet<u8> = BTreeSet::new();
        let mut ap_valid = !ap_mux_pins.is_empty();
        for pin in &ap_mux_pins {
            match tmux1574_channel(&pin.signal) {
                Some((ch, 'B')) if tmux1574_ap_role_matches(ch, &pin.signal) => {
                    if !ap_channels.insert(ch) {
                        ap_valid = false;
                    }
                }
                _ => {
                    ap_valid = false;
                }
            }
        }
        if !ap_valid || ap_channels.len() != 4 {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Unconnected,
                    "ROT_BOOTCHAIN_BROKEN",
                    mux.mux_ref.clone(),
                    format!(
                        "Boot NOR mux `{}` (`{}`) must route all 4 distinct AP FSPI `{}` channels `S1B` (CS/CS0N), `S2B` (CLK), `S3B` (D0), and `S4B` (D1) through B-side (TI TMUX1574 selects B when `SEL=1`).",
                        mux.mux_ref, mux.mux_mpn, mux.ap_fspi_bus
                    ),
                    "Wire all 4 `ap_fspi_bus` pins on `mux_ref` strictly to `S1B_CS0N`, `S2B_CLK`, `S3B_D0`, and `S4B_D1`.",
                ),
                None,
                Some(ap_channels.len() as f64),
                Some(4.0),
                None,
            ));
        }
    }

    // Require BOTH EC->flash_inst.trust_domain and AP->flash_inst.trust_domain SPI links on non-outer layers
    let flash_rot_dom = flash_inst.and_then(|i| {
        (domain_classes.get(i.trust_domain.as_str()) == Some(&TrustDomainClass::RootOfTrust))
            .then_some(i.trust_domain.as_str())
    });
    let is_nor_target_dom = |dom: &str| -> bool { flash_rot_dom == Some(dom) };
    let has_ec_nor_spi = intent.bus_links.iter().any(|l| {
        if l.bus_type != BusType::Spi
            || !matches!(
                l.layer_class,
                Some(LayerClass::BuriedShielded | LayerClass::Inner)
            )
            || !is_nor_spi_link_id(&l.link_id)
        {
            return false;
        }
        let from_ec = domain_classes.get(l.from_domain.as_str())
            == Some(&TrustDomainClass::EmbeddedController);
        let to_ec =
            domain_classes.get(l.to_domain.as_str()) == Some(&TrustDomainClass::EmbeddedController);
        (from_ec && is_nor_target_dom(&l.to_domain)) || (to_ec && is_nor_target_dom(&l.from_domain))
    });
    let has_ap_nor_spi = intent.bus_links.iter().any(|l| {
        if l.bus_type != BusType::Spi
            || !matches!(
                l.layer_class,
                Some(LayerClass::BuriedShielded | LayerClass::Inner)
            )
            || !is_nor_spi_link_id(&l.link_id)
        {
            return false;
        }
        let from_ap =
            domain_classes.get(l.from_domain.as_str()) == Some(&TrustDomainClass::ApRichOs);
        let to_ap = domain_classes.get(l.to_domain.as_str()) == Some(&TrustDomainClass::ApRichOs);
        (from_ap && is_nor_target_dom(&l.to_domain)) || (to_ap && is_nor_target_dom(&l.from_domain))
    });
    if !has_ec_nor_spi {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` lacks a non-outer (`buried_shielded`/`inner`) EC<->RoT/NOR SPI link in `intent.bus_links`.",
                    mux.mux_ref
                ),
                "Add the EC->NOR SPI bus_link (e.g., `link_ec_nor_spi`) on `buried_shielded` or `inner` layer.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }
    if !has_ap_nor_spi {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Unconnected,
                "ROT_BOOTCHAIN_BROKEN",
                mux.mux_ref.clone(),
                format!(
                    "Boot NOR mux `{}` lacks a non-outer (`buried_shielded`/`inner`) AP<->RoT/NOR SPI link in `intent.bus_links`.",
                    mux.mux_ref
                ),
                "Add the AP->NOR FSPI bus_link (e.g., `link_ap_nor_fspi`) on `buried_shielded` or `inner` layer.",
            ),
            None,
            Some(0.0),
            Some(1.0),
            None,
        ));
    }

    ok
}

fn audit_ec_protocol(
    proto: &EcProtocolSpec,
    intent: &ElectricalIntent,
    instances_by_id: &BTreeMap<&str, &Instance>,
    domain_classes: &BTreeMap<&str, TrustDomainClass>,
    diags: &mut Vec<Diagnostic>,
) -> bool {
    let mut ok = true;
    let bus_id = proto.bus_id.trim();
    let canonical_target = String::from("security.ec_protocol.ap_ec_i2c");
    let target_base = if bus_id.is_empty() || !bus_id.eq_ignore_ascii_case("ap_ec_i2c") {
        canonical_target.clone()
    } else {
        format!("security.ec_protocol.{bus_id}")
    };

    if proto.schema_version != "0.1.0" {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                target_base.clone(),
                format!(
                    "AP<->EC I2C protocol declares unsupported schema_version `{}` (expected `0.1.0`).",
                    proto.schema_version
                ),
                "Set `ec_protocol.schema_version` to `\"0.1.0\"`.",
            ),
            None,
            None,
            None,
            None,
        ));
    }

    if bus_id.is_empty() {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                target_base.clone(),
                "AP<->EC I2C protocol `bus_id` must be non-empty.",
                "Set `ec_protocol.bus_id` to canonical Rev B D4 `\"ap_ec_i2c\"`.",
            ),
            None,
            None,
            None,
            None,
        ));
    } else if !bus_id.eq_ignore_ascii_case("ap_ec_i2c") {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                target_base.clone(),
                format!(
                    "AP<->EC I2C protocol `bus_id` `{bus_id}` violates canonical Rev B D4 bus identifier `ap_ec_i2c`."
                ),
                "Set `ec_protocol.bus_id` to canonical Rev B D4 `\"ap_ec_i2c\"`.",
            ),
            None,
            None,
            None,
            None,
        ));
    }

    let parsed_target_addr = parse_i2c_addr_7bit(&proto.target_addr_7bit);
    match parsed_target_addr {
        None => {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Collision,
                    "BUS_ADDR_COLLISION",
                    target_base.clone(),
                    format!(
                        "AP<->EC I2C protocol `target_addr_7bit` `{}` is not a valid 7-bit I2C hex address (`0x00`..=`0x7F`).",
                        proto.target_addr_7bit
                    ),
                    "Set `target_addr_7bit` to canonical Rev B D4 7-bit I2C address `\"0x38\"`.",
                ),
                None,
                None,
                None,
                None,
            ));
        }
        Some(addr) if addr != CANONICAL_EC_TARGET_ADDR_7BIT => {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Collision,
                    "BUS_ADDR_COLLISION",
                    target_base.clone(),
                    format!(
                        "AP<->EC I2C protocol `target_addr_7bit` `0x{addr:02x}` violates canonical Rev B D4 EC target address `0x38`."
                    ),
                    "Set `ec_protocol.target_addr_7bit` to canonical Rev B D4 address `\"0x38\"`.",
                ),
                None,
                Some(f64::from(addr)),
                Some(f64::from(CANONICAL_EC_TARGET_ADDR_7BIT)),
                None,
            ));
        }
        Some(_) => {}
    }

    // Cross-check canonical D3-R3 `link_ap_ec_i2c` and EC target pinmux `PB13`/`PB14` at `0x38`
    let ap_ec_i2c_links: Vec<&BusLink> = intent
        .bus_links
        .iter()
        .filter(|l| {
            if l.bus_type != BusType::I2c {
                return false;
            }
            let fc = domain_classes.get(l.from_domain.as_str()).copied();
            let tc = domain_classes.get(l.to_domain.as_str()).copied();
            matches!(
                (fc, tc),
                (
                    Some(TrustDomainClass::ApRichOs),
                    Some(TrustDomainClass::EmbeddedController)
                ) | (
                    Some(TrustDomainClass::EmbeddedController),
                    Some(TrustDomainClass::ApRichOs)
                )
            )
        })
        .collect();

    let matching_ap_ec_links: Vec<&BusLink> = ap_ec_i2c_links
        .iter()
        .copied()
        .filter(|l| l.link_id.eq_ignore_ascii_case("link_ap_ec_i2c"))
        .collect();

    if matching_ap_ec_links.is_empty() {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                target_base.clone(),
                "Canonical AP<->EC I2C link `link_ap_ec_i2c` is missing from `intent.bus_links`."
                    .to_string(),
                "Declare `link_ap_ec_i2c` (AP<->EC I2C, `shared_bus_address: \"0x38\"`) in `intent.bus_links`.",
            ),
            None,
            None,
            None,
            None,
        ));
    }

    for link in &matching_ap_ec_links {
        let link_addr = link
            .shared_bus_address
            .as_deref()
            .and_then(parse_i2c_addr_7bit);
        if link_addr != Some(CANONICAL_EC_TARGET_ADDR_7BIT)
            || (parsed_target_addr.is_some() && link_addr != parsed_target_addr)
        {
            ok = false;
            let actual_str = link.shared_bus_address.as_deref().unwrap_or("<missing>");
            diags.push(with_details(
                make_error(
                    DiagnosticCode::Collision,
                    "BUS_ADDR_COLLISION",
                    target_base.clone(),
                    format!(
                        "AP<->EC I2C link `{}` `shared_bus_address` `{actual_str}` must match canonical Rev B D4 EC target address `0x38` (protocol declares `{}`).",
                        link.link_id, proto.target_addr_7bit
                    ),
                    "Set `shared_bus_address` on `link_ap_ec_i2c` and `ec_protocol.target_addr_7bit` to `\"0x38\"`.",
                ),
                None,
                None,
                None,
                None,
            ));
        }
    }

    let bus_pinmux: Vec<_> = intent
        .pinmux_assignments
        .iter()
        .filter(|p| {
            p.bus_id
                .as_deref()
                .is_some_and(|b| b.eq_ignore_ascii_case("ap_ec_i2c"))
        })
        .collect();
    let bus_pinmux_addrs: Vec<&str> = bus_pinmux
        .iter()
        .filter_map(|p| p.i2c_addr_7bit.as_deref())
        .collect();
    let all_declared_addrs_canonical = bus_pinmux_addrs.iter().all(|addr_str| {
        let parsed = parse_i2c_addr_7bit(addr_str);
        parsed == Some(CANONICAL_EC_TARGET_ADDR_7BIT)
            && (parsed_target_addr.is_none() || parsed == parsed_target_addr)
    });
    let has_ec_pad_0x38 = |pin_tok: &str| -> bool {
        bus_pinmux.iter().any(|p| {
            let is_ec = instances_by_id
                .get(p.peripheral.as_str())
                .and_then(|inst| domain_classes.get(inst.trust_domain.as_str()).copied())
                == Some(TrustDomainClass::EmbeddedController);
            if !is_ec {
                return false;
            }
            let pad_match = ident_tokens(&p.pad_id).iter().any(|t| t == pin_tok)
                || ident_tokens(&p.signal).iter().any(|t| t == pin_tok);
            if !pad_match {
                return false;
            }
            let parsed = p.i2c_addr_7bit.as_deref().and_then(parse_i2c_addr_7bit);
            parsed == Some(CANONICAL_EC_TARGET_ADDR_7BIT)
                && (parsed_target_addr.is_none() || parsed == parsed_target_addr)
        })
    };
    let ec_pb13_ok = has_ec_pad_0x38("pb13");
    let ec_pb14_ok = has_ec_pad_0x38("pb14");
    if !all_declared_addrs_canonical || !ec_pb13_ok || !ec_pb14_ok {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                target_base.clone(),
                format!(
                    "Pinmux assignments on canonical `ap_ec_i2c` must bind EC target pads `PB13` (found={ec_pb13_ok}) and `PB14` (found={ec_pb14_ok}) to `0x38` with zero non-canonical addresses (got [{}]).",
                    bus_pinmux_addrs.join(", ")
                ),
                "Bind EC (`EmbeddedController` domain) target pins `PB13` and `PB14` on `ap_ec_i2c` to `i2c_addr_7bit: \"0x38\"`.",
            ),
            None,
            None,
            None,
            None,
        ));
    }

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
                    "EC I2C1 SDA hold time `ec_i2c1_sda_hold_ns={}` ns is below the required TI INA232 (`U30`, `0x4a`) >= 100 ns `t_HD;DAT` hold time.",
                    proto.ec_i2c1_sda_hold_ns
                ),
                "Configure `SDAHOLD` / `ec_i2c1_sda_hold_ns >= 100` ns to satisfy TI INA232 (`U30`, `0x4a`) >= 100 ns `t_HD;DAT` hold time.",
            ),
            None,
            Some(proto.ec_i2c1_sda_hold_ns as f64),
            Some(100.0),
            None,
        ));
    }

    if proto.opcodes.is_empty() {
        ok = false;
        diags.push(with_details(
            make_error(
                DiagnosticCode::Collision,
                "BUS_ADDR_COLLISION",
                target_base.clone(),
                format!(
                    "AP<->EC I2C protocol `{}` declares zero opcodes; expected all 8 canonical D4 opcodes.",
                    proto.bus_id
                ),
                "Populate all 8 canonical D4 AP<->EC opcodes (`0x01`..=`0x08`).",
            ),
            None,
            Some(0.0),
            Some(CANONICAL_EC_OPCODES.len() as f64),
            None,
        ));
    }

    let mut seen_opcodes: BTreeMap<u8, String> = BTreeMap::new();
    let mut seen_names: BTreeSet<String> = BTreeSet::new();
    let mut matched_canonical: BTreeSet<u8> = BTreeSet::new();

    for op in &proto.opcodes {
        let op_target = format!("{target_base}.{}", op.name);
        let upper_name = op.name.trim().to_ascii_uppercase();
        let parsed_code = parse_opcode_hex(&op.opcode_hex);

        match parsed_code {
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

        let has_forbidden_name = FORBIDDEN_EC_OPCODE_SUBSTRINGS
            .iter()
            .any(|tok| upper_name.contains(tok))
            || (is_write && upper_name.contains("SWITCH"));

        if op.actuates_kill_switch || has_forbidden_name {
            ok = false;
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    op_target.clone(),
                    format!(
                        "EC opcode `{}` (`{}`) is forbidden (kill-switch actuation/override/bypass naming is prohibited in any direction).",
                        op.name, op.direction
                    ),
                    "Keep kill-switch state strictly read-only via canonical `0x01 GET_SWITCH_STATE`; remove forbidden opcodes.",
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
                    op_target.clone(),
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

        // Enforce exact canonical D4 8-opcode contract (opcode_u8, name, direction)
        if let Some(code) = parsed_code {
            let exact_match = CANONICAL_EC_OPCODES
                .iter()
                .any(|&(c, n, d)| c == code && n == upper_name && d == dir);
            if exact_match {
                matched_canonical.insert(code);
            } else {
                ok = false;
                let canon_by_name = CANONICAL_EC_OPCODES
                    .iter()
                    .find(|&&(_, n, _)| n == upper_name);
                if let Some(&(exp_code, exp_name, exp_dir)) = canon_by_name {
                    let (diag_code, diag_sub) = if exp_dir != dir {
                        (DiagnosticCode::ErcError, "KILLSWITCH_BACKPOWER_PATH")
                    } else {
                        (DiagnosticCode::Collision, "BUS_ADDR_COLLISION")
                    };
                    diags.push(with_details(
                        make_error(
                            diag_code,
                            diag_sub,
                            op_target.clone(),
                            format!(
                                "EC opcode `{}` has `(0x{code:02X}, {dir})`, violating canonical D4 binding `(0x{exp_code:02X}, {exp_name}, {exp_dir})`.",
                                op.name
                            ),
                            format!(
                                "Bind `{exp_name}` strictly to opcode `0x{exp_code:02X}` with direction `\"{exp_dir}\"`."
                            ),
                        ),
                        None,
                        None,
                        None,
                        None,
                    ));
                } else if is_write {
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::ErcError,
                            "KILLSWITCH_BACKPOWER_PATH",
                            op_target.clone(),
                            format!(
                                "EC write opcode `{}` (`0x{code:02X}`) is not in the canonical D4 AP->EC opcode contract.",
                                op.name
                            ),
                            "Restrict AP<->EC commands strictly to the 8 canonical D4 opcodes (`0x01`..=`0x08`).",
                        ),
                        None,
                        Some(1.0),
                        Some(0.0),
                        None,
                    ));
                } else {
                    diags.push(with_details(
                        make_error(
                            DiagnosticCode::Collision,
                            "BUS_ADDR_COLLISION",
                            op_target,
                            format!(
                                "Extra non-canonical EC opcode `{}` (`0x{code:02X}`, `{dir}`) is not in the D4 8-opcode contract.",
                                op.name
                            ),
                            "Restrict AP<->EC commands strictly to the 8 canonical D4 opcodes (`0x01`..=`0x08`).",
                        ),
                        None,
                        None,
                        None,
                        None,
                    ));
                }
            }
        }
    }

    // Reject partial opcode tables missing any of the 8 canonical D4 tuples
    if !proto.opcodes.is_empty() {
        for &(exp_code, exp_name, exp_dir) in &CANONICAL_EC_OPCODES {
            if !matched_canonical.contains(&exp_code) {
                ok = false;
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::Collision,
                        "BUS_ADDR_COLLISION",
                        format!("{target_base}.{exp_name}"),
                        format!(
                            "EC protocol `{}` is missing canonical D4 opcode `(0x{exp_code:02X}, {exp_name}, {exp_dir})`.",
                            proto.bus_id
                        ),
                        format!(
                            "Include canonical opcode `(0x{exp_code:02X}, {exp_name}, {exp_dir})` in `ec_protocol.opcodes`."
                        ),
                    ),
                    None,
                    None,
                    None,
                    None,
                ));
            }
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

    let instances_by_refdes: BTreeMap<&str, &Instance> = intent
        .instances
        .iter()
        .map(|i| (i.refdes.as_str(), i))
        .collect();

    let rails_by_id: BTreeMap<&str, &PowerRail> = intent
        .power_rails
        .iter()
        .map(|r| (r.rail_id.as_str(), r))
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

    let mut seen_switch_ids: BTreeMap<String, usize> = BTreeMap::new();
    let mut claimed_rails: BTreeMap<String, Vec<(usize, String)>> = BTreeMap::new();
    let mut dirty_switch_indices: BTreeSet<usize> = BTreeSet::new();
    let mut dirty_switch_domains: BTreeSet<KillSwitchDomain> = BTreeSet::new();
    for (sw_idx, sw) in intent.kill_switches.iter().enumerate() {
        let mut clean = true;
        let norm_sw_id = sw.switch_id.trim().to_ascii_lowercase();
        if let Some(&prev_idx) = seen_switch_ids.get(&norm_sw_id) {
            clean = false;
            dirty_switch_indices.insert(prev_idx);
            dirty_switch_indices.insert(sw_idx);
            diags.push(with_details(
                make_error(
                    DiagnosticCode::ErcError,
                    "KILLSWITCH_BACKPOWER_PATH",
                    format!("security.{}", sw.switch_id),
                    format!(
                        "Duplicate kill switch_id `{}` declared multiple times in `intent.kill_switches`.",
                        sw.switch_id
                    ),
                    "Assign a unique `switch_id` to each physical kill switch.",
                ),
                None,
                Some(2.0),
                Some(1.0),
                None,
            ));
        } else {
            seen_switch_ids.insert(norm_sw_id, sw_idx);
        }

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
            } else {
                let claimers = claimed_rails.entry(norm_rail).or_default();
                if !claimers.is_empty() {
                    clean = false;
                    dirty_switch_indices.insert(sw_idx);
                    for &(prev_idx, _) in claimers.iter() {
                        dirty_switch_indices.insert(prev_idx);
                    }
                    let prev_sw = &claimers[0].1;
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
                        Some((claimers.len() + 1) as f64),
                        Some(1.0),
                        None,
                    ));
                }
                claimers.push((sw_idx, sw.switch_id.clone()));
            }

            let core_sinks = rails_by_id
                .get(rail_id.as_str())
                .map(|r| {
                    core_sinks_for_rail(
                        r,
                        &instances_by_id,
                        &instances_by_refdes,
                        &domain_classes,
                        &truths_by_mpn,
                    )
                })
                .unwrap_or_default();
            if is_core_power_rail_name(rail_id) || !core_sinks.is_empty() {
                clean = false;
                let sink_detail = if core_sinks.is_empty() {
                    String::new()
                } else {
                    format!(" (sinks core instance(s): [{}])", core_sinks.join(", "))
                };
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        format!("security.{}", sw.switch_id),
                        format!(
                            "Kill switch `{}` ({}) places core AP/RoT/EC rail `{rail_id}` in `cut_rails`{sink_detail}.",
                            sw.switch_id,
                            sw.domain.as_str()
                        ),
                        "Never gate core always-on/SoC/RoT/EC rails with peripheral kill switches.",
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

    // 2b. KILLSWITCH_BACKPOWER_PATH — strict signal-group audit for I2S/GPIO/UART/SDIO/USB2/USB3 bus_links
    let mut crossing_groups: BTreeMap<(KillSwitchDomain, &'static str), Vec<(&BusLink, &str)>> =
        BTreeMap::new();
    let mut has_bb_i2s_link = false;
    let mut has_bb_ri_link = false;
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
            (Some(k), None) if is_non_killed_system_domain(to_c) => {
                Some((k, link.to_domain.as_str()))
            }
            (None, Some(k)) if is_non_killed_system_domain(from_c) => {
                Some((k, link.from_domain.as_str()))
            }
            _ => None,
        };
        if let Some((ks_dom, active_dom)) = ks_pair {
            if ks_dom == KillSwitchDomain::Cellular && link.bus_type == BusType::I2s {
                has_bb_i2s_link = true;
            }
            if ks_dom == KillSwitchDomain::Cellular
                && link.bus_type == BusType::Gpio
                && has_any_token(&ident_tokens(&link.link_id), &["ri", "ring"])
            {
                has_bb_ri_link = true;
            }
            crossing_groups
                .entry((ks_dom, link.bus_type.as_str()))
                .or_default()
                .push((link, active_dom));
        }
    }

    for ((ks_dom, _bus_tag), group) in crossing_groups {
        let sig_tokens: Vec<Vec<String>> = switches_by_domain
            .get(&ks_dom)
            .map(|sw| {
                sw.isolated_signals
                    .iter()
                    .map(|s| ident_tokens(s))
                    .collect()
            })
            .unwrap_or_default();

        let group_token_sets: Vec<BTreeSet<String>> = group
            .iter()
            .map(|(l, _)| ident_tokens(&l.link_id).into_iter().collect())
            .collect();

        let common_tokens: BTreeSet<String> = if group_token_sets.len() >= 2 {
            let mut iter = group_token_sets.iter();
            let mut acc = iter.next().cloned().unwrap_or_default();
            for s in iter {
                acc = acc.intersection(s).cloned().collect();
            }
            acc
        } else {
            BTreeSet::new()
        };

        let per_link_distinct: Vec<BTreeSet<String>> = if group.len() >= 2 {
            group_token_sets
                .iter()
                .map(|s| {
                    s.difference(&common_tokens)
                        .filter(|t| !matches!(t.as_str(), "link" | "to" | "from" | "dom" | "bus"))
                        .cloned()
                        .collect()
                })
                .collect()
        } else {
            vec![BTreeSet::new(); group.len()]
        };

        let mut used_indices: BTreeSet<usize> = BTreeSet::new();
        for (idx, (link, active_dom)) in group.iter().enumerate() {
            let own_distinct = &per_link_distinct[idx];
            let mut other_distinct: BTreeSet<String> = BTreeSet::new();
            if group.len() >= 2 {
                for (j, other) in per_link_distinct.iter().enumerate() {
                    if j != idx {
                        for tok in other {
                            if !own_distinct.contains(tok) {
                                other_distinct.insert(tok.clone());
                            }
                        }
                    }
                }
            }

            let matched = match_bus_link_signals(
                link,
                &sig_tokens,
                &used_indices,
                own_distinct,
                &other_distinct,
            );
            if let Some(consumed) = matched {
                for c in consumed {
                    used_indices.insert(c);
                }
            } else {
                dirty_switch_domains.insert(ks_dom);
                let bus_tag = link.bus_type.as_str();
                diags.push(with_details(
                    make_error(
                        DiagnosticCode::ErcError,
                        "KILLSWITCH_BACKPOWER_PATH",
                        format!("security.bus.{}", link.link_id),
                        format!(
                            "`{bus_tag}` link `{}` connects kill-switched domain `{}` to non-killed domain `{active_dom}` without complete signal-group isolation in `isolated_signals`, creating a back-power/leak path.",
                            link.link_id,
                            ks_dom.as_str()
                        ),
                        format!(
                            "Insert active-off high-Z isolators gated by the `{}` kill switch covering every required `{bus_tag}` signal on `{}` in `isolated_signals`.",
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

    // 2c. Pinmux fallback for baseband / U44 PCM / U46 RI signals even if bus_links omitted them
    let mut has_bb_pcm_pinmux = false;
    let mut has_bb_ri_pinmux = false;
    for pmx in &intent.pinmux_assignments {
        let inst = instances_by_id.get(pmx.peripheral.as_str()).copied();
        let is_bb_domain = inst.and_then(|i| domain_classes.get(i.trust_domain.as_str()).copied())
            == Some(TrustDomainClass::Baseband);
        let periph_toks = ident_tokens(&pmx.peripheral);
        let is_u44_pcm = inst.is_some_and(|i| i.refdes.eq_ignore_ascii_case("U44"))
            || (has_token(&periph_toks, "bb") && has_any_token(&periph_toks, &["pcm", "i2s"]));
        let is_u46_ri = inst.is_some_and(|i| i.refdes.eq_ignore_ascii_case("U46"))
            || (has_token(&periph_toks, "bb") && has_any_token(&periph_toks, &["ri", "ring"]));

        if !(is_bb_domain || is_u44_pcm || is_u46_ri) {
            continue;
        }
        let mut combined_toks = ident_tokens(&pmx.pad_id);
        combined_toks.extend(ident_tokens(&pmx.signal));
        combined_toks.extend(ident_tokens(&pmx.mux_mode));
        if let Some(ref bid) = pmx.bus_id {
            combined_toks.extend(ident_tokens(bid));
        }

        if (is_bb_domain || is_u44_pcm) && has_any_token(&combined_toks, &["pcm", "i2s"]) {
            has_bb_pcm_pinmux = true;
        }
        if (is_bb_domain || is_u46_ri) && has_any_token(&combined_toks, &["ri", "ring"]) {
            has_bb_ri_pinmux = true;
        }
    }

    if has_bb_pcm_pinmux && !has_bb_i2s_link {
        dirty_switch_domains.insert(KillSwitchDomain::Cellular);
        diags.push(with_details(
            make_error(
                DiagnosticCode::ErcError,
                "KILLSWITCH_BACKPOWER_PATH",
                "security.pinmux.bb_pcm",
                "Baseband PCM/I2S pinmux assignments are present without an identifiable crossing `i2s` `bus_link` between `dom_baseband` and a non-killed domain (e.g., `link_bb_audio_pcm`).",
                "Declare the crossing baseband PCM `i2s` `bus_link` (e.g., `link_bb_audio_pcm`) and isolate all 4 wires (`BB_PCM_CLK`, `BB_PCM_SYNC`, `BB_PCM_DIN`, `BB_PCM_DOUT`) under `kill_sw_cell`.",
            ),
            None,
            Some(1.0),
            Some(0.0),
            None,
        ));
    }

    if has_bb_ri_pinmux && !has_bb_ri_link {
        dirty_switch_domains.insert(KillSwitchDomain::Cellular);
        diags.push(with_details(
            make_error(
                DiagnosticCode::ErcError,
                "KILLSWITCH_BACKPOWER_PATH",
                "security.pinmux.bb_ri",
                "Baseband Ring-Indicator (`RI`) pinmux assignment is present without an identifiable crossing `gpio` RI `bus_link` between `dom_baseband` and a non-killed domain (e.g., `link_bb_ec_ri`).",
                "Declare the crossing baseband RI `gpio` `bus_link` (e.g., `link_bb_ec_ri`), gate it with SW1 (`U46`), and list an explicit RI net (e.g., `BB_RI_WAKE`) in `kill_sw_cell.isolated_signals`.",
            ),
            None,
            Some(1.0),
            Some(0.0),
            None,
        ));
    }

    for (idx, entry) in kill_audit.iter_mut().enumerate() {
        if dirty_switch_indices.contains(&idx) || dirty_switch_domains.contains(&entry.domain) {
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
        let ok = audit_boot_nor_mux(mux, intent, &instances_by_id, &domain_classes, &mut diags);
        if !ok {
            rot_chain_complete = false;
        }
        ok
    });
    let ec_protocol_verified = extras.and_then(|e| e.ec_protocol.as_ref()).map(|proto| {
        audit_ec_protocol(proto, intent, &instances_by_id, &domain_classes, &mut diags)
    });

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
        report
            .facts
            .insert(String::from("blob_disclosures"), json!(blob_disclosures));
        let allowed_by_tier: Vec<_> = blob_disclosures
            .iter()
            .filter(|blob| blob.status == "allowed_by_tier")
            .collect();
        if !allowed_by_tier.is_empty() {
            report
                .facts
                .insert(String::from("allowed_by_tier"), json!(allowed_by_tier));
        }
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
