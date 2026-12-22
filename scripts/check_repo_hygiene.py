#!/usr/bin/env python3
"""Permanent repository hygiene gate for cellphone-greenfield (pure Python 3 stdlib).

Scans tracked UTF-8 text files (`git ls-files -z`, or the git index via `--staged`) and rejects:
  (a) forbidden personal host/user tokens
  (b) concrete local user home paths (/Users/<name>, /home/<name>, /var/home/<name>, root home dir, C:\\Users\\<name>)
  (c) private/VPN IPv4 literals (10.x.x.x, 192.168.x.x, 172.16-31.x.x, 100.64-127.x.x)
  (d) internal homelab infrastructure tokens
  (e) file-scheme local home URLs (including file://localhost/...)
  (f) any tracked files under designs/phase4a-carrier/kicad/out/
  (g) remote host hardware/OS/network fingerprint literals (*.ts.net, private IPv6, CPU/GPU/kernel/RAM/disk fingerprints)
  (h) unexpected non-UTF-8 / binary tracked files outside the known binary extension allowlist

Use `--staged` to scan blob contents from the git index instead of the working tree.
Use `--self-test` to run synthetic negative & positive verification checks.
Use `--exclude-prefix <prefix>` (repeatable) for scoped pre-merge worktree checks.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Construct sensitive literals programmatically so the repo contains zero direct hits.
_PERSONAL_HOST = "".join(("k", "n", "u", "t", "h"))
_PERSONAL_USER = "".join(("h", "a", "y", "s"))
_HOMELAB_TOKENS = (
    "".join(("/", "s", "r", "v", "/", "d", "o", "c", "k", "e", "r")),
    "".join(("h", "w", "-", "s", "o", "l", "v", "e", "r", "s")),
    "".join(("c", "a", "d", "d", "y", "-", "e", "x", "t", "e", "r", "n", "a", "l", "-", "p", "r", "o", "x", "y")),
)
_KICAD_OUT_PREFIX = "designs/phase4a-carrier/kicad/out/"

# Host hardware/OS/network fingerprints constructed from split tuples so this file never self-matches.
_HOST_FINGERPRINT_TOKENS = (
    "".join(("watch", "tower")),
    "".join(("i9", "-", "14900")),
    "".join(("188", " ", "GiB")),
    "".join(("RTX", " ", "4070", " ", "Ti")),
    "".join(("706", " ", "GB")),
    "".join(("Debian", " ", "13")),
    ".".join(("6", "12", "118")),
    ".".join(("29", "10", "1")),
)
_TS_NET_DOMAIN = r"(?:[A-Za-z0-9-]+\.)+" + "".join(("t", "s")) + r"\." + "".join(("n", "e", "t")) + r"\b"
_PRIVATE_IPV6_ULA = r"(?<![0-9A-Za-z:])" + "".join(("f", "d")) + r"[0-9a-f]{2}:[0-9a-f:]+"

# Narrowly scoped credential/secret patterns constructed programmatically (diagnostics redact matched value).
# Case-sensitive lowercase prefixes require a word boundary and >=1 digit to avoid matching font/image byte runs in PDFs.
_CRED_PREFIX = (
    r"(?<![A-Za-z0-9_])(?:"
    + "|".join(
        (
            "".join(("d", "k", "_")),
            "".join(("s", "k", "-")),
            "".join(("g", "h", "p", "_")),
            "".join(("g", "i", "t", "h", "u", "b", "_", "p", "a", "t", "_")),
        )
    )
    + r")(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{16,}"
)
_CRED_BEARER = r"(?i:Authorization\s*:\s*Bearer\s+)[A-Za-z0-9._~+/=-]{12,}"
_CRED_ASSIGN = (
    r"(?i:(?:api[_-]?key|client[_-]?secret|access[_-]?token|mouser[_-]?api[_-]?key|digikey[_-]?client[_-]?secret)"
    r"[\"']?\s*[:=]\s*)(?:\"([A-Za-z0-9._~+/=-]{12,})\"|'([A-Za-z0-9._~+/=-]{12,})'|(?!([a-z_]+)(?![A-Za-z0-9._~+/=-]))[A-Za-z0-9._~+/=-]{12,}(?![A-Za-z0-9._~+/=-]|\s*\())"
)
CREDENTIAL_RE = re.compile(
    "|".join((_CRED_BEARER, _CRED_ASSIGN, _CRED_PREFIX))
)

KNOWN_BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".glb",
        ".pdf",
        ".xlsx",
        ".ttf",
        ".woff2",
        ".ico",
    }
)

PERSONAL_TOKEN_RE = re.compile(
    rf"(?:{re.escape(_PERSONAL_HOST)}|{re.escape(_PERSONAL_USER)})",
    re.IGNORECASE,
)

# Concrete user home paths (allows generic prefix literals like "/Users/" or '/home/' without username).
# Windows paths are matched case-insensitively (e.g. c:\users\<name>); also catches /var/home/<name> and root home.
_ROOT_HOME_PREFIX = "/" + "root" + "/"
CONCRETE_HOME_PATH_RE = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9._-])/(?:(?:var/)?home|Users)/[A-Za-z0-9._-]+"
    r"|"
    rf"(?<![A-Za-z0-9._-]){re.escape(_ROOT_HOME_PREFIX)}"
    r"|"
    r"(?i:[A-Za-z]:\\+Users\\+[A-Za-z0-9._-]+)"
    r")"
)

# Private / CGNAT / VPN IPv4 literals (RFC 1918 + RFC 6598).
# Flags trailing sentence periods and _/- delimiters (192.168.x.x., HOST_10.x.x.x, 10.x.x.x-10.x.x.y)
# while excluding section markers (§10.x.x.x), prefixed versions (v10.x.x.x), and 5-part dotted strings (1.10.x.x.x).
_OCT = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
PRIVATE_IPV4_RE = re.compile(
    rf"(?<![0-9A-Za-z.§])"
    rf"(?:"
    rf"10\.{_OCT}\.{_OCT}\.{_OCT}"
    rf"|192\.168\.{_OCT}\.{_OCT}"
    rf"|172\.(?:1[6-9]|2\d|3[01])\.{_OCT}\.{_OCT}"
    rf"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.{_OCT}\.{_OCT}"
    rf")"
    rf"(?![0-9A-Za-z]|\.\d)"
)

HOMELAB_INFRA_RE = re.compile(
    "|".join(re.escape(tok) for tok in _HOMELAB_TOKENS),
    re.IGNORECASE,
)

# Local home file-scheme URLs including file://localhost/(Users|home)/ (constructed so this file does not self-match).
FILE_HOME_URL_RE = re.compile(
    "file:" + "//" + r"(?:localhost)?/(?:(?:var/)?home|Users|root)/",
    re.IGNORECASE,
)

HOST_FINGERPRINT_RE = re.compile(
    "|".join([*(re.escape(tok) for tok in _HOST_FINGERPRINT_TOKENS), _TS_NET_DOMAIN, _PRIVATE_IPV6_ULA]),
    re.IGNORECASE,
)

LINE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal_host_or_user", PERSONAL_TOKEN_RE),
    ("concrete_home_path", CONCRETE_HOME_PATH_RE),
    ("private_ipv4", PRIVATE_IPV4_RE),
    ("homelab_infra", HOMELAB_INFRA_RE),
    ("file_home_url", FILE_HOME_URL_RE),
    ("host_fingerprint", HOST_FINGERPRINT_RE),
    ("credential_pattern", CREDENTIAL_RE),
)


def scan_text(rel_path: str, text: str) -> list[str]:
    findings: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for rule_id, pattern in LINE_RULES:
            match = pattern.search(line)
            if match:
                detail = "[REDACTED]" if rule_id == "credential_pattern" else repr(match.group(0))
                findings.append(f"{rel_path}:{lineno}: [{rule_id}] matched {detail}")
    return findings


def scan_tracked_paths(rel_paths: list[str]) -> list[str]:
    findings: list[str] = []
    for rel in rel_paths:
        if rel.startswith(_KICAD_OUT_PREFIX):
            findings.append(f"{rel}: [tracked_kicad_out] tracked file under {_KICAD_OUT_PREFIX}")
    return findings


def is_excluded(rel_path: str, exclude_prefixes: list[str]) -> bool:
    for raw_pref in exclude_prefixes:
        pref = raw_pref.strip()
        if not pref:
            continue
        if rel_path == pref or rel_path.startswith(pref):
            return True
    return False


def is_known_binary_path(rel_path: str) -> bool:
    return Path(rel_path).suffix.lower() in KNOWN_BINARY_EXTENSIONS


def scan_bytes(rel_path: str, raw: bytes) -> tuple[bool, list[str]]:
    """Scan file bytes. Returns (counted_as_text, findings)."""
    if is_known_binary_path(rel_path):
        return False, []
    if b"\x00" in raw:
        return False, [f"{rel_path}: [non_utf8_text_file] unexpected NUL/binary bytes in tracked non-binary file"]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return False, [f"{rel_path}: [non_utf8_text_file] invalid UTF-8 in tracked non-binary file ({exc.reason})"]
    return True, scan_text(rel_path, text)


def git_tracked_files(repo_root: Path) -> list[str]:
    out = subprocess.check_output(
        ["git", "ls-files", "-z"],
        cwd=repo_root,
    )
    return [entry.decode("utf-8", errors="surrogateescape") for entry in out.split(b"\x00") if entry]


def git_index_entries(repo_root: Path) -> list[tuple[str, str]]:
    """Return (rel_path, blob_oid) pairs from the git index (stage 0 / first stage per path)."""
    out = subprocess.check_output(
        ["git", "ls-files", "--stage", "-z"],
        cwd=repo_root,
    )
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for rec in out.split(b"\x00"):
        if not rec:
            continue
        meta_b, _, path_b = rec.partition(b"\t")
        if not path_b:
            continue
        parts = meta_b.decode("ascii").split()
        if len(parts) < 2:
            continue
        mode, oid = parts[0], parts[1]
        if mode == "160000":  # gitlink/submodule
            continue
        rel = path_b.decode("utf-8", errors="surrogateescape")
        if rel not in seen:
            seen.add(rel)
            entries.append((rel, oid))
    return entries


def read_git_blobs(repo_root: Path, oids: list[str]) -> dict[str, bytes]:
    """Batch-read blob contents from the git object database via `git cat-file --batch`."""
    if not oids:
        return {}
    unique_oids = list(dict.fromkeys(oids))
    proc = subprocess.Popen(
        ["git", "cat-file", "--batch"],
        cwd=repo_root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    proc.stdin.write(("\n".join(unique_oids) + "\n").encode("ascii"))
    proc.stdin.close()
    blobs: dict[str, bytes] = {}
    for oid in unique_oids:
        header = proc.stdout.readline()
        if not header:
            break
        parts = header.decode("ascii", errors="replace").strip().split()
        if len(parts) >= 3 and parts[1] != "missing":
            size = int(parts[2])
            data = proc.stdout.read(size)
            proc.stdout.read(1)  # trailing LF
            blobs[oid] = data
    err_out = proc.stderr.read().decode("utf-8", errors="replace")
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"git cat-file --batch failed (rc={rc}): {err_out.strip()}")
    return blobs


def scan_repo(repo_root: Path, exclude_prefixes: list[str], staged: bool = False) -> tuple[int, list[str]]:
    if staged:
        entries = [(rel, oid) for rel, oid in git_index_entries(repo_root) if not is_excluded(rel, exclude_prefixes)]
        rel_paths = [rel for rel, _ in entries]
        findings = scan_tracked_paths(rel_paths)
        to_read = [(rel, oid) for rel, oid in entries if not is_known_binary_path(rel)]
        blobs = read_git_blobs(repo_root, [oid for _, oid in to_read])
        scanned_text_files = 0
        for rel, oid in to_read:
            raw = blobs.get(oid)
            if raw is None:
                continue
            counted, file_findings = scan_bytes(rel, raw)
            if counted:
                scanned_text_files += 1
            findings.extend(file_findings)
        return scanned_text_files, findings

    rel_paths = [p for p in git_tracked_files(repo_root) if not is_excluded(p, exclude_prefixes)]
    findings = scan_tracked_paths(rel_paths)
    scanned_text_files = 0

    for rel in rel_paths:
        path = repo_root / rel
        if not path.is_file():
            continue
        if is_known_binary_path(rel):
            continue
        raw = path.read_bytes()
        counted, file_findings = scan_bytes(rel, raw)
        if counted:
            scanned_text_files += 1
        findings.extend(file_findings)

    return scanned_text_files, findings


def run_self_test() -> int:
    failures: list[str] = []

    negative_cases: list[tuple[str, str, str, str]] = [
        ("a_personal_host", "doc.md", f"ssh {_PERSONAL_HOST} docker run --rm\n", "personal_host_or_user"),
        ("a_personal_user", "doc.md", f"owner: {_PERSONAL_USER.upper()}\n", "personal_host_or_user"),
        ("b_macos_home", "script.py", 'P = "' + "/Users/" + 'alice/Projects/repo"\n', "concrete_home_path"),
        ("b_linux_home", "script.py", 'P = "' + "/home/" + 'bob/.local/bin"\n', "concrete_home_path"),
        ("b_var_home", "script.py", 'P = "' + "/var/home/" + 'dave/work"\n', "concrete_home_path"),
        ("b_root_home", "script.py", 'P = "' + _ROOT_HOME_PREFIX + '.ssh/config"\n', "concrete_home_path"),
        ("b_windows_home", "script.py", 'P = "' + "C:\\\\" + "Users\\\\" + 'carol\\\\work"\n', "concrete_home_path"),
        ("b_windows_home_lower", "script.py", 'P = "' + "c:\\" + "users\\" + 'alice"\n', "concrete_home_path"),
        ("c_rfc1918_10", "net.md", "private subnet " + ".".join(("10", "8", "0", "0")) + "/14\n", "private_ipv4"),
        ("c_rfc1918_192", "net.md", "host=" + ".".join(("192", "168", "1", "42")) + "\n", "private_ipv4"),
        ("c_rfc1918_192_period", "net.md", "connected to " + ".".join(("192", "168", "1", "42")) + ".\n", "private_ipv4"),
        ("c_rfc1918_10_underscore", "net.md", "HOST_" + ".".join(("10", "0", "0", "5")) + "\n", "private_ipv4"),
        ("c_rfc1918_10_hyphen_range", "net.md", ".".join(("10", "0", "0", "1")) + "-" + ".".join(("10", "0", "0", "9")) + "\n", "private_ipv4"),
        ("c_rfc1918_172", "net.md", "proxy http://" + ".".join(("172", "16", "5", "9")) + ":8080\n", "private_ipv4"),
        ("c_cgnat_100", "net.md", "vpn " + ".".join(("100", "64", "12", "34")) + "\n", "private_ipv4"),
        ("d_srv_docker", "adr.md", f"path {_HOMELAB_TOKENS[0]}/proxy\n", "homelab_infra"),
        ("d_hw_solvers", "adr.md", f"service {_HOMELAB_TOKENS[1]}\n", "homelab_infra"),
        ("d_reverse_proxy", "adr.md", f"behind {_HOMELAB_TOKENS[2]}\n", "homelab_infra"),
        ("e_file_url_macos", "doc.md", "link " + "file:" + "//" + "/Users/" + "alice/foo.md\n", "file_home_url"),
        ("e_file_url_linux", "doc.md", "link " + "file:" + "//" + "/home/" + "bob/foo.md\n", "file_home_url"),
        ("e_file_url_localhost_users", "doc.md", "link " + "file:" + "//" + "localhost/Users/" + "alice/foo.md\n", "file_home_url"),
        ("e_file_url_localhost_home", "doc.md", "link " + "file:" + "//" + "localhost/home/" + "bob/foo.md\n", "file_home_url"),
        ("g_fp_auto_updater", "ops.md", f"updater: {_HOST_FINGERPRINT_TOKENS[0]}\n", "host_fingerprint"),
        ("g_fp_cpu", "ops.md", f"cpu: {_HOST_FINGERPRINT_TOKENS[1]}K\n", "host_fingerprint"),
        ("g_fp_ram", "ops.md", f"ram: {_HOST_FINGERPRINT_TOKENS[2]}\n", "host_fingerprint"),
        ("g_fp_gpu", "ops.md", f"gpu: {_HOST_FINGERPRINT_TOKENS[3]}\n", "host_fingerprint"),
        ("g_fp_disk", "ops.md", f"disk: {_HOST_FINGERPRINT_TOKENS[4]} free\n", "host_fingerprint"),
        ("g_fp_os", "ops.md", f"os: {_HOST_FINGERPRINT_TOKENS[5]}\n", "host_fingerprint"),
        ("g_fp_kernel", "ops.md", f"kernel {_HOST_FINGERPRINT_TOKENS[6]}-amd64\n", "host_fingerprint"),
        ("g_fp_docker", "ops.md", f"Docker {_HOST_FINGERPRINT_TOKENS[7]}\n", "host_fingerprint"),
        ("g_fp_ts_net", "ops.md", "host box.tail1234." + ".".join(("ts", "net")) + "\n", "host_fingerprint"),
        ("g_fp_private_ipv6", "ops.md", "addr " + "".join(("f", "d")) + "7a:115c:a1e0::42\n", "host_fingerprint"),
        ("i_cred_bearer", "req.txt", "Authorization: Bearer " + "AbCdEf1234567890" + "\n", "credential_pattern"),
        ("i_cred_api_key", "cfg.env", "api_key=" + "SYNTHETICTESTKEY1234" + "\n", "credential_pattern"),
        ("i_cred_client_secret", "cfg.json", '{"client_secret": "' + "SYNTHETICSECRET12345" + '"}\n', "credential_pattern"),
        ("i_cred_mouser", "cfg.env", "mouser_api_key: " + "12345678-abcd-ef01" + "\n", "credential_pattern"),
        ("i_cred_dk_prefix", "tok.txt", "token " + "".join(("d", "k", "_")) + "1234567890abcdef1234\n", "credential_pattern"),
        ("i_cred_ghp_prefix", "tok.txt", "token " + "".join(("g", "h", "p", "_")) + "1234567890abcdef1234\n", "credential_pattern"),
    ]

    for name, path, sample, expected_rule in negative_cases:
        hits = scan_text(path, sample)
        if not any(f"[{expected_rule}]" in h for h in hits):
            failures.append(f"negative {name} missed [{expected_rule}]: hits={hits}")
        if expected_rule == "credential_pattern" and not all("[REDACTED]" in h for h in hits):
            failures.append(f"negative {name} failed to redact credential diagnostic: hits={hits}")

    # Class (f): tracked file under designs/phase4a-carrier/kicad/out/
    f_hits = scan_tracked_paths([_KICAD_OUT_PREFIX + "erc-report.json"])
    if not any("[tracked_kicad_out]" in h for h in f_hits):
        failures.append(f"negative f_tracked_kicad_out missed [tracked_kicad_out]: hits={f_hits}")

    # Class (h): unexpected non-UTF-8 / binary tracked text file flagged, known binary extensions skipped cleanly.
    counted_bad, h_hits = scan_bytes("docs/corrupt.md", b"hello\xff\xfeworld")
    if counted_bad or not any("[non_utf8_text_file]" in h for h in h_hits):
        failures.append(f"negative h_non_utf8_text missed [non_utf8_text_file]: hits={h_hits}")
    counted_nul, h_nul_hits = scan_bytes("scripts/blob.txt", b"abc\x00def")
    if counted_nul or not any("[non_utf8_text_file]" in h for h in h_nul_hits):
        failures.append(f"negative h_nul_text missed [non_utf8_text_file]: hits={h_nul_hits}")

    # Positive clean cases that MUST NOT false-positive.
    positive_cases: list[tuple[str, str, str]] = [
        ("generic_prefix_detector_literals", "check.py", 'FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\\\\\")\n'),
        ("placeholder_host", "test.py", 'HOST = "solver-host"\n'),
        ("datasheet_section_number", "bom.yaml", 'notes: "per TI SLVSEU9D §10.2.2.3 and SLUSC86D §10.2.2.1"\n'),
        ("version_prefixed_v10", "CHANGELOG.md", "upgraded tool v10.0.0.1 cleanly\n"),
        ("dotted_five_octet_oid", "oid.txt", "oid=1.10.0.0.1\n"),
        ("portable_tilde_paths", "README.md", "installed in `~/.local/bin/` and `../sculta-variants/`\n"),
        ("public_ipv6", "net.md", "addr 2001:db8::1\n"),
        ("benign_mouser_auth_prose", "supply.md", "Mouser API rejected API key. Rotate projects/electronics-part-finder/mouser/api-key in dev-pass.\n"),
        ("benign_audit_key_count", "audit.txt", "dev-pass part-api keys: 3\n"),
        ("benign_code_read_call", "probe.py", "client_" + "secret = read_dev_pass(CLIENT_SECRET_PATH)\n"),
        ("benign_dict_var_passthrough", "probe.py", '{"client_' + 'secret": client_' + 'secret}\n'),
    ]
    for name, path, sample in positive_cases:
        hits = scan_text(path, sample)
        if hits:
            failures.append(f"positive {name} false-positived: {hits}")

    # Known binary extensions must skip cleanly even with NUL/non-UTF-8 bytes.
    for ext in sorted(KNOWN_BINARY_EXTENSIONS):
        counted_bin, bin_hits = scan_bytes(f"assets/sample{ext}", b"\x89PNG\r\n\x1a\n\x00\xff\xfe")
        if counted_bin or bin_hits:
            failures.append(f"positive binary_ext {ext} false-positived: counted={counted_bin}, hits={bin_hits}")

    if failures:
        for f in failures:
            print(f"ERROR: {f}", file=sys.stderr)
        return 1

    total_neg = len(negative_cases) + 3
    total_pos = len(positive_cases) + len(KNOWN_BINARY_EXTENSIONS)
    print(
        f"[PASS] check_repo_hygiene.py --self-test "
        f"({total_neg}/{total_neg} leak classes caught, "
        f"{total_pos}/{total_pos} clean cases passed)"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Repository hygiene gate for cellphone-greenfield.")
    ap.add_argument(
        "--exclude-prefix",
        action="append",
        default=[],
        help="Skip tracked paths equal to or starting with this repo-relative prefix (repeatable).",
    )
    ap.add_argument(
        "--staged",
        action="store_true",
        help="Scan tracked blob contents from the git index instead of the working tree.",
    )
    ap.add_argument(
        "--self-test",
        action="store_true",
        help="Run synthetic negative and positive self-tests covering all leak classes.",
    )
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    scanned, findings = scan_repo(REPO_ROOT, args.exclude_prefix, staged=args.staged)
    if findings:
        for f in findings:
            print(f"ERROR: {f}", file=sys.stderr)
        print(f"FAIL: repository hygiene check found {len(findings)} violation(s)", file=sys.stderr)
        return 1

    scope_note = "staged git-index" if args.staged else "tracked"
    excl_note = f" (excluded prefixes: {', '.join(args.exclude_prefix)})" if args.exclude_prefix else ""
    print(f"[PASS] Repository hygiene clean across {scanned} {scope_note} UTF-8 text files{excl_note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
