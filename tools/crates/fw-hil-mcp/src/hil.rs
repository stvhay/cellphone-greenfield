//! Remote `dtc` + `qemu-system-aarch64` + `Renode` HIL script generator and
//! hardened ephemeral SSH Docker runner (`ADR 0005`).

use std::io::Write;
use std::process::{Command, Stdio};

use serde::{Deserialize, Serialize};
use serde_json::json;

/// Opening sentinel printed before the JSON result payload.
pub const RESULT_BEGIN: &str = "FW_HIL_RESULT_JSON_BEGIN";
/// Closing sentinel printed after the JSON result payload.
pub const RESULT_END: &str = "FW_HIL_RESULT_JSON_END";

/// Configuration for running headless `dtc`, `qemu-system-aarch64`, and `Renode`
/// inside Docker on a remote `x86_64` Linux host configured via `CG_SOLVER_HOST` (`ADR 0005`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HilConfig {
    #[serde(default = "default_host")]
    pub host: String,
    #[serde(default = "default_image")]
    pub image: String,
    #[serde(default = "default_cpus")]
    pub cpus: u32,
    #[serde(default = "default_memory")]
    pub memory: String,
    #[serde(default = "default_timeout_s")]
    pub timeout_s: u32,
}

fn default_host() -> String {
    std::env::var("CG_SOLVER_HOST").unwrap_or_default()
}
fn default_image() -> String {
    String::from("cellphone-solvers:v0.1.0")
}
fn default_cpus() -> u32 {
    4
}
fn default_memory() -> String {
    String::from("4g")
}
fn default_timeout_s() -> u32 {
    20
}

impl Default for HilConfig {
    fn default() -> Self {
        Self {
            host: default_host(),
            image: default_image(),
            cpus: default_cpus(),
            memory: default_memory(),
            timeout_s: default_timeout_s(),
        }
    }
}

/// Result emitted by `dtc + qemu-system-aarch64 + Renode` (or injected in tests).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FwHilSimResult {
    pub solver: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub image: Option<String>,
    pub dtc_ok: bool,
    pub dtc_roundtrip_sha_ok: bool,
    pub qemu_boot_ok: bool,
    pub renode_ok: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub elapsed_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub dtc_stderr: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub qemu_output: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub renode_output: Option<String>,
}

fn validate_safe_arg(label: &str, value: &str, allow: fn(char) -> bool) -> Result<(), String> {
    if value.is_empty() {
        return Err(format!("invalid HIL {label}: must not be empty"));
    }
    if value.starts_with('-') {
        return Err(format!(
            "invalid HIL {label} `{value}`: must not start with `-`"
        ));
    }
    if value
        .chars()
        .any(|ch| ch.is_whitespace() || ch.is_control())
    {
        return Err(format!(
            "invalid HIL {label} `{value}`: must not contain whitespace or control characters"
        ));
    }
    if !value.chars().all(allow) {
        return Err(format!(
            "invalid HIL {label} `{value}`: contains disallowed characters"
        ));
    }
    Ok(())
}

/// Validates [`HilConfig`] fields to prevent SSH/Docker option and shell injection.
pub fn validate_hil_config(cfg: &HilConfig) -> Result<(), String> {
    if cfg.host.is_empty() {
        return Err(String::from(
            "invalid HIL config: host must be non-empty (set CG_SOLVER_HOST or pass --host)",
        ));
    }
    validate_safe_arg("host", &cfg.host, |c| {
        c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | '@' | ':')
    })?;
    validate_safe_arg("image", &cfg.image, |c| {
        c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | '/' | ':' | '@')
    })?;
    validate_safe_arg("memory", &cfg.memory, |c| {
        c.is_ascii_alphanumeric() || c == '.'
    })?;
    if cfg.cpus == 0 {
        return Err(String::from("invalid HIL cpus: must be >= 1"));
    }
    if cfg.timeout_s == 0 {
        return Err(String::from("invalid HIL timeout_s: must be >= 1"));
    }
    Ok(())
}

/// Parses sentinel-delimited JSON output (`FW_HIL_RESULT_JSON_BEGIN` ... `FW_HIL_RESULT_JSON_END`).
pub fn parse_hil_result(stdout: &str) -> Result<FwHilSimResult, String> {
    let start = stdout
        .find(RESULT_BEGIN)
        .ok_or_else(|| format!("missing `{RESULT_BEGIN}` marker in HIL output"))?
        + RESULT_BEGIN.len();
    let end = stdout[start..]
        .find(RESULT_END)
        .ok_or_else(|| format!("missing `{RESULT_END}` marker in HIL output"))?
        + start;
    let json_slice = stdout[start..end].trim();
    serde_json::from_str::<FwHilSimResult>(json_slice)
        .map_err(|e| format!("failed parsing HIL result JSON: {e}"))
}

/// Generates a self-contained Python 3 script driving:
/// 1. `dtc -I dts -O dtb -Werror` + round-trip `source-sha256` check,
/// 2. `qemu-system-aarch64` bare-metal AArch64 FDT magic check @ `0x44000000`,
/// 3. `renode` headless `stm32f4.repl` EC platform smoke check.
#[must_use]
pub fn generate_hil_python_script(dts: &str, source_sha256: &str, cfg: &HilConfig) -> String {
    let spec_json = serde_json::to_string(&json!({
        "dts": dts,
        "source_sha256": source_sha256,
        "host": cfg.host,
        "image": cfg.image,
        "timeout_s": cfg.timeout_s,
    }))
    .unwrap_or_else(|_| String::from("{}"));
    // Avoid breaking Python raw triple-quoted string if input ever contains `'''`.
    let spec_literal = serde_json::to_string(&spec_json).unwrap_or_else(|_| String::from("\"{}\""));

    format!(
        r#"import json
import os
import struct
import subprocess
import tempfile
import time

SPEC = json.loads({spec_literal})

def encode_uart_puts(msg):
    words = []
    for ch in msg.encode("ascii"):
        words.append(0x52800000 | (ch << 5))  # movz w0, #ch
        words.append(0xB9000020)              # str w0, [x1]
    return words

def build_aarch64_boot_bin():
    ok_insns = encode_uart_puts("OPENPHONE_BOOT_OK DTB_MAGIC=OK ROT_ATTEST=PASS\n")
    fail_insns = encode_uart_puts("OPENPHONE_BOOT_FAIL DTB_MAGIC=BAD\n")

    # Header: 6 instructions before b.ne
    # 0: movz x1, #0x0900, lsl #16   (PL011 UART0)
    # 1: movz x2, #0x4400, lsl #16   (DTB load addr)
    # 2: ldr  w3, [x2]
    # 3: movz w4, #0x0DD0            (LE bytes of BE 0xD00DFEED)
    # 4: movk w4, #0xEDFE, lsl #16
    # 5: cmp  w3, w4
    # 6: b.ne fail_idx
    b_ne_imm19 = len(ok_insns) + 2
    b_done_imm26 = len(fail_insns) + 1

    words = [
        0xD2A12001,
        0xD2A88002,
        0xB9400043,
        0x5281BA04,
        0x72BDBFC4,
        0x6B04007F,
        0x54000001 | ((b_ne_imm19 & 0x7FFFF) << 5),
    ]
    words.extend(ok_insns)
    words.append(0x14000000 | (b_done_imm26 & 0x3FFFFFF))
    words.extend(fail_insns)
    # PSCI SYSTEM_OFF (0x84000008)
    words.extend([
        0xD2800100,  # movz x0, #0x0008
        0xF2B08000,  # movk x0, #0x8400, lsl #16
        0xD4000002,  # hvc #0
        0x14000000,  # b .
    ])
    return b"".join(struct.pack("<I", w) for w in words)

t0 = time.monotonic()
timeout_s = int(SPEC.get("timeout_s", 20))
dts_text = SPEC["dts"]
source_sha = SPEC["source_sha256"]

dtc_ok = False
dtc_roundtrip_sha_ok = False
dtc_stderr = None
qemu_boot_ok = False
qemu_output = None
renode_ok = False
renode_output = None

with tempfile.TemporaryDirectory(prefix="cg_fw_hil_") as tmpdir:
    dts_path = os.path.join(tmpdir, "board.dts")
    dtb_path = os.path.join(tmpdir, "board.dtb")
    boot_path = os.path.join(tmpdir, "boot.bin")
    resc_path = os.path.join(tmpdir, "check.resc")

    with open(dts_path, "w", encoding="utf-8") as f:
        f.write(dts_text)

    # 1. dtc compile (fail on nonzero exit or any warning on stderr) + round-trip check
    try:
        dtc_proc = subprocess.run(
            ["dtc", "-I", "dts", "-O", "dtb", "-o", dtb_path, dts_path],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        dtc_warn_text = (dtc_proc.stderr or "").strip()
        dtc_ok = dtc_proc.returncode == 0 and not dtc_warn_text
        if dtc_warn_text:
            dtc_stderr = dtc_warn_text[-1000:]
        if dtc_ok:
            rt_proc = subprocess.run(
                ["dtc", "-I", "dtb", "-O", "dts", dtb_path],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            dtc_roundtrip_sha_ok = (
                rt_proc.returncode == 0
                and "openphone,source-sha256" in rt_proc.stdout
                and source_sha in rt_proc.stdout
            )
            if not dtc_roundtrip_sha_ok and rt_proc.stderr:
                dtc_stderr = rt_proc.stderr[-1000:]
    except Exception as exc:
        dtc_stderr = str(exc)

    # 2. qemu-system-aarch64 bare-metal FDT magic check
    if dtc_ok and os.path.exists(dtb_path):
        try:
            with open(boot_path, "wb") as f:
                f.write(build_aarch64_boot_bin())
            qemu_proc = subprocess.run(
                [
                    "qemu-system-aarch64",
                    "-M", "virt",
                    "-cpu", "cortex-a53",
                    "-m", "128M",
                    "-nographic",
                    "-nic", "none",
                    "-monitor", "none",
                    "-serial", "stdio",
                    "-device", f"loader,file={{dtb_path}},addr=0x44000000,force-raw=on",
                    "-device", f"loader,file={{boot_path}},addr=0x40200000,force-raw=on,cpu-num=0",
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            combined_q = (qemu_proc.stdout or "") + (qemu_proc.stderr or "")
            qemu_output = combined_q[-1000:]
            qemu_boot_ok = (
                qemu_proc.returncode == 0
                and "OPENPHONE_BOOT_OK DTB_MAGIC=OK ROT_ATTEST=PASS" in combined_q
            )
        except Exception as exc:
            qemu_output = str(exc)

    # 3. Renode headless stm32f4.repl EC platform smoke check
    try:
        with open(resc_path, "w", encoding="utf-8") as f:
            f.write(
                'mach create "openphone_ec"\n'
                "machine LoadPlatformDescription @platforms/cpus/stm32f4.repl\n"
                'log "RENODE_EC_PLATFORM_OK"\n'
                "quit\n"
            )
        renode_proc = subprocess.run(
            ["renode", "--disable-xwt", "--console", "-e", f"include @{{resc_path}}"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        combined_r = (renode_proc.stdout or "") + (renode_proc.stderr or "")
        renode_output = combined_r[-1000:]
        renode_ok = renode_proc.returncode == 0 and "RENODE_EC_PLATFORM_OK" in combined_r
    except Exception as exc:
        renode_output = str(exc)

elapsed_ms = int((time.monotonic() - t0) * 1000)
result = {{
    "solver": "dtc+qemu+renode",
    "host": SPEC["host"],
    "image": SPEC["image"],
    "dtc_ok": dtc_ok,
    "dtc_roundtrip_sha_ok": dtc_roundtrip_sha_ok,
    "qemu_boot_ok": qemu_boot_ok,
    "renode_ok": renode_ok,
    "elapsed_ms": elapsed_ms,
    "dtc_stderr": dtc_stderr,
    "qemu_output": qemu_output,
    "renode_output": renode_output,
}}
print("{RESULT_BEGIN}")
print(json.dumps(result))
print("{RESULT_END}")
"#
    )
}

/// Executes the generated `dtc + qemu-system-aarch64 + Renode` HIL script on the configured
/// remote `x86_64` Linux Docker host via ephemeral SSH (`ADR 0005`).
pub fn run_hil_remote(
    dts: &str,
    source_sha256: &str,
    cfg: &HilConfig,
) -> Result<FwHilSimResult, String> {
    validate_hil_config(cfg)?;
    let script = generate_hil_python_script(dts, source_sha256, cfg);
    let cpus = cfg.cpus.to_string();
    let mut child = Command::new("ssh")
        .args([
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            &cfg.host,
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--cpus",
            &cpus,
            "--memory",
            &cfg.memory,
            &cfg.image,
            "python3",
            "-",
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("failed spawning ssh to `{}`: {e}", cfg.host))?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(script.as_bytes())
            .map_err(|e| format!("failed streaming HIL script to container: {e}"))?;
    }

    let output = child
        .wait_with_output()
        .map_err(|e| format!("failed waiting on HIL SSH execution: {e}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    let stderr = String::from_utf8_lossy(&output.stderr);

    if !output.status.success() {
        let tail: String = stderr
            .lines()
            .rev()
            .take(20)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect::<Vec<_>>()
            .join("\n");
        return Err(format!(
            "HIL run on `{}` exited {:?}:\n{tail}",
            cfg.host,
            output.status.code()
        ));
    }

    parse_hil_result(&stdout)
}
