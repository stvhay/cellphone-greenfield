//! Deterministic Devicetree (`.dts`) and Zephyr EC overlay code generation.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;

use phone_contract::intent::PinmuxAssignment;
use phone_contract::{ElectricalIntent, sha256_hex};
use serde::{Deserialize, Serialize};

/// Deterministic firmware artifacts derived from an [`ElectricalIntent`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GeneratedArtifacts {
    pub dts: String,
    pub dts_sha256: String,
    pub ec_overlay: String,
    pub ec_overlay_sha256: String,
}

/// Sanitizes an arbitrary identifier into a valid DTS node/label name (`[a-z0-9,-_]`).
#[must_use]
pub fn sanitize_dts_ident(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut prev_dash = false;
    for ch in raw.chars() {
        let lower = ch.to_ascii_lowercase();
        if lower.is_ascii_alphanumeric() || lower == '_' || lower == '-' || lower == ',' {
            out.push(lower);
            prev_dash = lower == '-';
        } else if !prev_dash && !out.is_empty() {
            out.push('-');
            prev_dash = true;
        }
    }
    while out.ends_with('-') {
        out.pop();
    }
    if out.is_empty() {
        return String::from("node");
    }
    out
}

/// Escapes a string for safe inclusion inside a DTS double-quoted string literal.
#[must_use]
pub fn escape_dts_string(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for ch in raw.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c.is_control() => {}
            c => out.push(c),
        }
    }
    out
}

/// Parses a 7-bit I2C address string (`0x25`, `0X25`, `37`) into `(numeric_value, "0x25")`.
#[must_use]
pub fn normalize_i2c_addr(raw: &str) -> Option<(u32, String)> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    let val = if let Some(hex) = trimmed
        .strip_prefix("0x")
        .or_else(|| trimmed.strip_prefix("0X"))
    {
        u32::from_str_radix(hex, 16).ok()?
    } else {
        trimmed.parse::<u32>().ok()?
    };
    Some((val, format!("0x{val:x}")))
}

fn dts_node_prefix(raw: &str) -> String {
    let s = sanitize_dts_ident(raw);
    if s.chars()
        .next()
        .is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
    {
        s
    } else {
        format!("n-{s}")
    }
}

fn bool_cell(v: bool) -> u8 {
    u8::from(v)
}

#[derive(Debug, Clone)]
struct BusDevice {
    peripheral: String,
    node_name: String,
    signals: BTreeSet<String>,
    mux_modes: BTreeSet<String>,
    bank_rails: BTreeSet<String>,
    addr: Option<(u32, String)>,
}

fn bus_compatible(bus_id: &str) -> &'static str {
    let lower = bus_id.to_ascii_lowercase();
    let has_prefix = |pfx: &str| {
        lower.starts_with(pfx) || lower.split(['_', '-']).any(|tok| tok.starts_with(pfx))
    };
    if has_prefix("i2c") {
        "openphone,i2c-bus"
    } else if has_prefix("fspi") {
        "openphone,fspi-bus"
    } else if has_prefix("spi") {
        "openphone,spi-bus"
    } else if has_prefix("i2s") {
        "openphone,i2s-bus"
    } else if has_prefix("uart") {
        "openphone,uart-bus"
    } else if has_prefix("sdmmc") || has_prefix("sdio") {
        "openphone,sdmmc-bus"
    } else if has_prefix("usb") {
        "openphone,usb-bus"
    } else {
        "openphone,pinmux-bus"
    }
}

fn is_ec_bus(bus_id: &str) -> bool {
    let lower = bus_id.to_ascii_lowercase();
    lower.starts_with("ec_i2c")
        || lower.starts_with("ec_spi")
        || lower.starts_with("ec_uart")
        || lower == "ap_ec_i2c"
}

fn is_ec_gpio(p: &PinmuxAssignment) -> bool {
    let no_bus = p
        .bus_id
        .as_deref()
        .map(|s| s.trim().is_empty() || s.eq_ignore_ascii_case("gpio"))
        .unwrap_or(true);
    if !no_bus {
        return false;
    }
    p.pad_id.to_ascii_uppercase().starts_with("EC_")
        || p.peripheral.to_ascii_lowercase().starts_with("ec.")
}

fn write_bus_device_nodes(
    out: &mut String,
    bus_id: &str,
    dev_map: BTreeMap<String, BusDevice>,
    indent: &str,
    extra_bus_props: &[&str],
) {
    let bus_node = dts_node_prefix(bus_id);
    let bus_esc = escape_dts_string(bus_id);
    let compat = bus_compatible(bus_id);

    let mut devices: Vec<BusDevice> = dev_map.into_values().collect();
    devices.sort_by(|a, b| {
        a.addr
            .as_ref()
            .map(|x| x.0)
            .cmp(&b.addr.as_ref().map(|x| x.0))
            .then_with(|| a.peripheral.cmp(&b.peripheral))
    });

    let has_any_addr = devices.iter().any(|d| d.addr.is_some());
    let is_i2c_with_targets = compat == "openphone,i2c-bus" && has_any_addr;
    let (controllers, child_devices): (Vec<BusDevice>, Vec<BusDevice>) = if is_i2c_with_targets {
        devices.into_iter().partition(|d| d.addr.is_none())
    } else {
        (Vec::new(), devices)
    };
    let assign_synthetic_reg = !has_any_addr && !child_devices.is_empty();

    let _ = writeln!(out);
    let _ = writeln!(out, "{indent}{bus_node} {{");
    let _ = writeln!(out, "{indent}\tcompatible = \"{compat}\";");
    let _ = writeln!(out, "{indent}\topenphone,bus-id = \"{bus_esc}\";");
    for prop in extra_bus_props {
        let _ = writeln!(out, "{indent}\t{prop}");
    }
    if !controllers.is_empty() {
        let ctrl_peripherals = controllers
            .iter()
            .map(|c| format!("\"{}\"", escape_dts_string(&c.peripheral)))
            .collect::<Vec<_>>()
            .join(", ");
        let mut ctrl_signals = BTreeSet::new();
        let mut ctrl_mux_modes = BTreeSet::new();
        let mut ctrl_bank_rails = BTreeSet::new();
        for c in &controllers {
            ctrl_signals.extend(c.signals.iter().cloned());
            ctrl_mux_modes.extend(c.mux_modes.iter().cloned());
            ctrl_bank_rails.extend(c.bank_rails.iter().cloned());
        }
        let _ = writeln!(
            out,
            "{indent}\topenphone,controller-peripheral = {ctrl_peripherals};"
        );
        if !ctrl_signals.is_empty() {
            let joined = ctrl_signals
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "{indent}\topenphone,controller-signals = {joined};");
        }
        if !ctrl_mux_modes.is_empty() {
            let joined = ctrl_mux_modes
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "{indent}\topenphone,controller-mux-modes = {joined};");
        }
        if !ctrl_bank_rails.is_empty() {
            let joined = ctrl_bank_rails
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "{indent}\topenphone,controller-bank-rails = {joined};");
        }
    }
    if has_any_addr || assign_synthetic_reg {
        let _ = writeln!(out, "{indent}\t#address-cells = <1>;");
        let _ = writeln!(out, "{indent}\t#size-cells = <0>;");
    }

    let mut used_addrs: BTreeSet<u32> = child_devices
        .iter()
        .filter_map(|d| d.addr.as_ref().map(|x| x.0))
        .collect();
    let mut next_synth: u32 = 0;

    for dev in child_devices {
        let reg_val = if let Some((addr, _)) = dev.addr {
            Some(addr)
        } else if has_any_addr || assign_synthetic_reg {
            while used_addrs.contains(&next_synth) {
                next_synth = next_synth.saturating_add(1);
            }
            let chosen = next_synth;
            used_addrs.insert(chosen);
            next_synth = next_synth.saturating_add(1);
            Some(chosen)
        } else {
            None
        };

        let _ = writeln!(out);
        if let Some(rv) = reg_val {
            let _ = writeln!(out, "{indent}\t{}@{rv:x} {{", dev.node_name);
            let _ = writeln!(out, "{indent}\t\treg = <0x{rv:x}>;");
        } else {
            let _ = writeln!(out, "{indent}\t{} {{", dev.node_name);
        }
        let _ = writeln!(
            out,
            "{indent}\t\topenphone,peripheral = \"{}\";",
            escape_dts_string(&dev.peripheral)
        );
        if !dev.signals.is_empty() {
            let joined = dev
                .signals
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "{indent}\t\topenphone,signals = {joined};");
        }
        if !dev.mux_modes.is_empty() {
            let joined = dev
                .mux_modes
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "{indent}\t\topenphone,mux-modes = {joined};");
        }
        if !dev.bank_rails.is_empty() {
            let joined = dev
                .bank_rails
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "{indent}\t\topenphone,bank-rails = {joined};");
        }
        let _ = writeln!(out, "{indent}\t}};");
    }
    let _ = writeln!(out, "{indent}}};");
}

/// Generates a valid `/dts-v1/;` Devicetree source that compiles cleanly with
/// `dtc -I dts -O dtb -Werror`.
#[must_use]
pub fn generate_dts(intent: &ElectricalIntent) -> String {
    let mut out = String::new();
    let board_id_esc = escape_dts_string(&intent.board_id);
    let board_compat = sanitize_dts_ident(&intent.board_id);
    let sha_esc = escape_dts_string(&intent.source_sha256);

    let _ = writeln!(out, "/dts-v1/;");
    let _ = writeln!(out);
    let _ = writeln!(out, "/ {{");
    let _ = writeln!(out, "\t#address-cells = <1>;");
    let _ = writeln!(out, "\t#size-cells = <1>;");
    let _ = writeln!(out, "\tmodel = \"OpenPhone v1 ({board_id_esc})\";");
    let _ = writeln!(out, "\tcompatible = \"openphone,{board_compat}\";");
    let _ = writeln!(out, "\topenphone,board-id = \"{board_id_esc}\";");
    let _ = writeln!(out, "\topenphone,source-sha256 = \"{sha_esc}\";");
    let _ = writeln!(out);

    // 1. Sorted /regulators node
    let mut rails: Vec<_> = intent.power_rails.iter().collect();
    rails.sort_by(|a, b| a.rail_id.cmp(&b.rail_id));
    let _ = writeln!(out, "\tregulators {{");
    let _ = writeln!(out, "\t\tcompatible = \"openphone,regulators\";");
    for rail in rails {
        let node = format!("reg-{}", sanitize_dts_ident(&rail.rail_id));
        let name_esc = escape_dts_string(&rail.rail_id);
        let src_esc = escape_dts_string(&rail.source_ref);
        let v_nom_uv = (rail.v_nom_v * 1_000_000.0).round().max(0.0) as u64;
        let tol = rail.v_tol_pct.unwrap_or(3.0).clamp(0.0, 50.0);
        let v_min_uv = ((v_nom_uv as f64) * (1.0 - tol / 100.0)).round().max(0.0) as u64;
        let v_max_uv = ((v_nom_uv as f64) * (1.0 + tol / 100.0)).round().max(0.0) as u64;
        let i_rated_ma = rail.i_rated_ma.round().max(0.0) as u64;
        let _ = writeln!(out);
        let _ = writeln!(out, "\t\t{node} {{");
        let _ = writeln!(out, "\t\t\tcompatible = \"regulator-fixed\";");
        let _ = writeln!(out, "\t\t\tregulator-name = \"{name_esc}\";");
        let _ = writeln!(out, "\t\t\tregulator-min-microvolt = <{v_min_uv}>;");
        let _ = writeln!(out, "\t\t\tregulator-max-microvolt = <{v_max_uv}>;");
        let _ = writeln!(out, "\t\t\topenphone,nominal-microvolt = <{v_nom_uv}>;");
        let _ = writeln!(out, "\t\t\topenphone,i-rated-ma = <{i_rated_ma}>;");
        let _ = writeln!(out, "\t\t\topenphone,source-ref = \"{src_esc}\";");
        let _ = writeln!(out, "\t\t}};");
    }
    let _ = writeln!(out, "\t}};");

    // 2. Sorted bus nodes deduplicated per (bus_id, peripheral)
    let mut buses: BTreeMap<String, BTreeMap<String, BusDevice>> = BTreeMap::new();
    for p in &intent.pinmux_assignments {
        emit_pinmux_into_bus_map(&mut buses, p);
    }
    for (bus_id, dev_map) in buses {
        write_bus_device_nodes(&mut out, &bus_id, dev_map, "\t", &[]);
    }

    // 3. /rot-boot-chain node
    let rot = &intent.rot_boot_chain;
    let _ = writeln!(out);
    let _ = writeln!(out, "\trot-boot-chain {{");
    let _ = writeln!(out, "\t\tcompatible = \"openphone,rot-boot-chain\";");
    let _ = writeln!(
        out,
        "\t\topenphone,rot-ref = \"{}\";",
        escape_dts_string(&rot.rot_ref)
    );
    let _ = writeln!(
        out,
        "\t\topenphone,ap-ref = \"{}\";",
        escape_dts_string(&rot.ap_ref)
    );
    let _ = writeln!(
        out,
        "\t\topenphone,measured-boot = <{}>;",
        bool_cell(rot.measured_boot)
    );
    let _ = writeln!(
        out,
        "\t\topenphone,anti-rollback-counters = <{}>;",
        bool_cell(rot.anti_rollback_counters)
    );
    let _ = writeln!(
        out,
        "\t\topenphone,debug-fuse-locked = <{}>;",
        bool_cell(rot.debug_fuse_locked)
    );
    if let Some(layer) = rot.boot_flash_layer {
        let layer_str = match layer {
            phone_contract::LayerClass::BuriedShielded => "buried_shielded",
            phone_contract::LayerClass::Inner => "inner",
            phone_contract::LayerClass::Outer => "outer",
        };
        let _ = writeln!(out, "\t\topenphone,boot-flash-layer = \"{layer_str}\";");
    }
    let _ = writeln!(out, "\t}};");

    // 4. /kill-switches node
    let mut switches: Vec<_> = intent.kill_switches.iter().collect();
    switches.sort_by(|a, b| a.switch_id.cmp(&b.switch_id));
    let _ = writeln!(out);
    let _ = writeln!(out, "\tkill-switches {{");
    let _ = writeln!(out, "\t\tcompatible = \"openphone,kill-switches\";");
    for sw in switches {
        let node = dts_node_prefix(&sw.switch_id);
        let domain_str = serde_json::to_value(sw.domain)
            .ok()
            .and_then(|v| v.as_str().map(String::from))
            .unwrap_or_else(|| String::from("unknown"));
        let mut cut = sw.cut_rails.clone();
        cut.sort();
        let mut iso = sw.isolated_signals.clone();
        iso.sort();
        let mut uniso = sw.unisolated_signals.clone();
        uniso.sort();

        let _ = writeln!(out);
        let _ = writeln!(out, "\t\t{node} {{");
        let _ = writeln!(
            out,
            "\t\t\topenphone,switch-id = \"{}\";",
            escape_dts_string(&sw.switch_id)
        );
        let _ = writeln!(
            out,
            "\t\t\topenphone,domain = \"{}\";",
            escape_dts_string(&domain_str)
        );
        if !cut.is_empty() {
            let joined = cut
                .iter()
                .map(|r| format!("\"{}\"", escape_dts_string(r)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "\t\t\topenphone,cut-rails = {joined};");
        }
        if !iso.is_empty() {
            let joined = iso
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "\t\t\topenphone,isolated-signals = {joined};");
        }
        if !uniso.is_empty() {
            let joined = uniso
                .iter()
                .map(|s| format!("\"{}\"", escape_dts_string(s)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "\t\t\topenphone,unisolated-signals = {joined};");
        }
        if let Some(ro) = sw.ec_telemetry_readonly {
            let _ = writeln!(
                out,
                "\t\t\topenphone,ec-telemetry-readonly = <{}>;",
                bool_cell(ro)
            );
        }
        let _ = writeln!(out, "\t\t}};");
    }
    let _ = writeln!(out, "\t}};");

    let _ = writeln!(out, "}};");
    out
}

fn emit_pinmux_into_bus_map(
    buses: &mut BTreeMap<String, BTreeMap<String, BusDevice>>,
    p: &PinmuxAssignment,
) {
    let bus_id = p
        .bus_id
        .as_deref()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or("gpio");
    let dev_map = buses.entry(bus_id.to_string()).or_default();
    let entry = dev_map
        .entry(p.peripheral.clone())
        .or_insert_with(|| BusDevice {
            peripheral: p.peripheral.clone(),
            node_name: dts_node_prefix(&p.peripheral),
            signals: BTreeSet::new(),
            mux_modes: BTreeSet::new(),
            bank_rails: BTreeSet::new(),
            addr: None,
        });
    entry.signals.insert(p.signal.clone());
    entry.mux_modes.insert(p.mux_mode.clone());
    entry.bank_rails.insert(p.bank_rail.clone());
    if entry.addr.is_none()
        && let Some(raw_addr) = p.i2c_addr_7bit.as_deref()
    {
        entry.addr = normalize_i2c_addr(raw_addr);
    }
}

/// Canonical hardware kill-switch sense index matching SW1..SW5 and `ec_protocol.h`.
fn canonical_sense_index(domain: &str) -> Option<usize> {
    match domain {
        "cellular" => Some(0),
        "wifi_bt" => Some(1),
        "microphone" => Some(2),
        "camera" => Some(3),
        "gnss" => Some(4),
        _ => None,
    }
}

/// Generates a deterministic Zephyr EC devicetree overlay (`ec-zephyr.overlay`)
/// covering kill-switch GPIOs/rails and read-only EC telemetry bindings.
#[must_use]
pub fn generate_ec_overlay(intent: &ElectricalIntent) -> String {
    let mut out = String::new();
    let _ = writeln!(out, "/* Generated deterministically by fw-hil-mcp */");
    let _ = writeln!(
        out,
        "/* board-id: {} | source-sha256: {} */",
        intent.board_id, intent.source_sha256
    );
    let _ = writeln!(out);
    let _ = writeln!(out, "/ {{");
    let _ = writeln!(out, "\topenphone_ec_killswitches {{");
    let _ = writeln!(out, "\t\tcompatible = \"gpio-keys\";");

    let mut switches: Vec<_> = intent
        .kill_switches
        .iter()
        .map(|sw| {
            let domain_str = serde_json::to_value(sw.domain)
                .ok()
                .and_then(|v| v.as_str().map(String::from))
                .unwrap_or_else(|| String::from("unknown"));
            let base = canonical_sense_index(&domain_str);
            (sw, domain_str, base)
        })
        .collect();
    switches.sort_by(|a, b| {
        a.2.unwrap_or(usize::MAX)
            .cmp(&b.2.unwrap_or(usize::MAX))
            .then_with(|| a.0.switch_id.cmp(&b.0.switch_id))
    });
    let mut used_indices = BTreeSet::new();
    let mut next_fallback = 5usize;
    for (sw, domain_str, base_idx) in switches {
        let idx = match base_idx {
            Some(i) if used_indices.insert(i) => i,
            _ => {
                while !used_indices.insert(next_fallback) {
                    next_fallback += 1;
                }
                let chosen = next_fallback;
                next_fallback += 1;
                chosen
            }
        };
        let node = dts_node_prefix(&sw.switch_id);
        let mut cut = sw.cut_rails.clone();
        cut.sort();
        let ro = sw.ec_telemetry_readonly.unwrap_or(true);
        let _ = writeln!(out);
        let _ = writeln!(out, "\t\t{node} {{");
        let _ = writeln!(
            out,
            "\t\t\tlabel = \"{}\";",
            escape_dts_string(&sw.switch_id)
        );
        let _ = writeln!(
            out,
            "\t\t\topenphone,domain = \"{}\";",
            escape_dts_string(&domain_str)
        );
        let _ = writeln!(out, "\t\t\topenphone,sense-index = <{idx}>;");
        let _ = writeln!(
            out,
            "\t\t\topenphone,telemetry-readonly = <{}>;",
            bool_cell(ro)
        );
        if !cut.is_empty() {
            let joined = cut
                .iter()
                .map(|r| format!("\"{}\"", escape_dts_string(r)))
                .collect::<Vec<_>>()
                .join(", ");
            let _ = writeln!(out, "\t\t\topenphone,cut-rails = {joined};");
        }
        let _ = writeln!(out, "\t\t}};");
    }
    let _ = writeln!(out, "\t}};");
    // Sorted EC bus/peripheral bindings (ec_i2c*, ec_spi*, ec_uart*, ap_ec_i2c)
    let mut ec_buses: BTreeMap<String, BTreeMap<String, BusDevice>> = BTreeMap::new();
    let mut ec_i2c1_has_0x4a = false;
    for p in &intent.pinmux_assignments {
        if let Some(bus_id) = p.bus_id.as_deref().filter(|s| is_ec_bus(s)) {
            emit_pinmux_into_bus_map(&mut ec_buses, p);
            if bus_id.eq_ignore_ascii_case("ec_i2c1")
                && p.i2c_addr_7bit
                    .as_deref()
                    .and_then(normalize_i2c_addr)
                    .is_some_and(|(val, _)| val == 0x4a)
            {
                ec_i2c1_has_0x4a = true;
            }
        }
    }
    if !ec_buses.is_empty() {
        let _ = writeln!(out);
        let _ = writeln!(out, "\topenphone_ec_buses {{");
        let _ = writeln!(out, "\t\tcompatible = \"openphone,ec-buses\";");
        for (bus_id, dev_map) in ec_buses {
            let extra: &[&str] = if bus_id.eq_ignore_ascii_case("ec_i2c1") && ec_i2c1_has_0x4a {
                // TI INA232 (A0=SDA @ 0x4a) requires >= 100 ns t_HD;DAT hold time.
                &["openphone,min-sda-hold-ns = <100>;"]
            } else {
                &[]
            };
            write_bus_device_nodes(&mut out, &bus_id, dev_map, "\t\t", extra);
        }
        let _ = writeln!(out, "\t}};");
    }

    // Sorted EC wake/control GPIOs when present
    let mut ec_gpios: Vec<&PinmuxAssignment> = intent
        .pinmux_assignments
        .iter()
        .filter(|p| is_ec_gpio(p))
        .collect();
    ec_gpios.sort_by(|a, b| a.pad_id.cmp(&b.pad_id));
    if !ec_gpios.is_empty() {
        let _ = writeln!(out);
        let _ = writeln!(out, "\topenphone_ec_gpios {{");
        let _ = writeln!(out, "\t\tcompatible = \"openphone,ec-gpios\";");
        for p in ec_gpios {
            let node = dts_node_prefix(&p.pad_id);
            let _ = writeln!(out);
            let _ = writeln!(out, "\t\t{node} {{");
            let _ = writeln!(
                out,
                "\t\t\topenphone,pad-id = \"{}\";",
                escape_dts_string(&p.pad_id)
            );
            let _ = writeln!(
                out,
                "\t\t\topenphone,peripheral = \"{}\";",
                escape_dts_string(&p.peripheral)
            );
            let _ = writeln!(
                out,
                "\t\t\topenphone,signal = \"{}\";",
                escape_dts_string(&p.signal)
            );
            let _ = writeln!(
                out,
                "\t\t\topenphone,mux-mode = \"{}\";",
                escape_dts_string(&p.mux_mode)
            );
            let _ = writeln!(
                out,
                "\t\t\topenphone,bank-rail = \"{}\";",
                escape_dts_string(&p.bank_rail)
            );
            let _ = writeln!(out, "\t\t}};");
        }
        let _ = writeln!(out, "\t}};");
    }

    let _ = writeln!(out);
    let _ = writeln!(out, "\topenphone_ec_telemetry {{");
    let _ = writeln!(out, "\t\tcompatible = \"openphone,ec-telemetry\";");
    let _ = writeln!(
        out,
        "\t\topenphone,source-sha256 = \"{}\";",
        escape_dts_string(&intent.source_sha256)
    );
    let _ = writeln!(
        out,
        "\t\topenphone,rot-measured-boot = <{}>;",
        bool_cell(intent.rot_boot_chain.measured_boot)
    );
    let _ = writeln!(out, "\t}};");
    let _ = writeln!(out, "}};");
    out
}

/// Generates both `.dts` and `ec-zephyr.overlay` along with their lowercase 64-hex SHA-256 hashes.
#[must_use]
pub fn generate_artifacts(intent: &ElectricalIntent) -> GeneratedArtifacts {
    let dts = generate_dts(intent);
    let dts_sha256 = sha256_hex(dts.as_bytes());
    let ec_overlay = generate_ec_overlay(intent);
    let ec_overlay_sha256 = sha256_hex(ec_overlay.as_bytes());
    GeneratedArtifacts {
        dts,
        dts_sha256,
        ec_overlay,
        ec_overlay_sha256,
    }
}
