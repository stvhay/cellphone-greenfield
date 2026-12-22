#!/usr/bin/env python3
"""Permanent repository hygiene gate for cellphone-greenfield (pure Python 3 stdlib).

Scans tracked UTF-8 text files (`git ls-files -z`) and rejects:
  (a) forbidden personal host/user tokens
  (b) concrete local user home paths (/Users/<name>, /home/<name>, C:\\Users\\<name>)
  (c) private/VPN IPv4 literals (10.x.x.x, 192.168.x.x, 172.16-31.x.x, 100.64-127.x.x)
  (d) internal homelab infrastructure tokens
  (e) file-scheme local home URLs
  (f) any tracked files under designs/phase4a-carrier/kicad/out/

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

PERSONAL_TOKEN_RE = re.compile(
    rf"(?:{re.escape(_PERSONAL_HOST)}|{re.escape(_PERSONAL_USER)})",
    re.IGNORECASE,
)

# Concrete user home paths (allows generic prefix literals like "/Users/" or '/home/' without username).
CONCRETE_HOME_PATH_RE = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9._-])/(?:Users|home)/[A-Za-z0-9._-]+"
    r"|"
    r"[A-Za-z]:\\+Users\\+[A-Za-z0-9._-]+"
    r")"
)

# Private / CGNAT / VPN IPv4 literals (RFC 1918 + RFC 6598).
# Negative lookbehind excludes section markers like `§10.2.2.3` and dotted versions/identifiers.
_OCT = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
PRIVATE_IPV4_RE = re.compile(
    rf"(?<![0-9A-Za-z._§-])"
    rf"(?:"
    rf"10\.{_OCT}\.{_OCT}\.{_OCT}"
    rf"|192\.168\.{_OCT}\.{_OCT}"
    rf"|172\.(?:1[6-9]|2\d|3[01])\.{_OCT}\.{_OCT}"
    rf"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.{_OCT}\.{_OCT}"
    rf")"
    rf"(?![0-9A-Za-z._-])"
)

HOMELAB_INFRA_RE = re.compile(
    "|".join(re.escape(tok) for tok in _HOMELAB_TOKENS),
    re.IGNORECASE,
)

# Local home file-scheme URLs (constructed so this file does not self-match).
FILE_HOME_URL_RE = re.compile(
    "file:" + "//" + r"/(?:Users|home)/",
    re.IGNORECASE,
)

LINE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal_host_or_user", PERSONAL_TOKEN_RE),
    ("concrete_home_path", CONCRETE_HOME_PATH_RE),
    ("private_ipv4", PRIVATE_IPV4_RE),
    ("homelab_infra", HOMELAB_INFRA_RE),
    ("file_home_url", FILE_HOME_URL_RE),
)


def scan_text(rel_path: str, text: str) -> list[str]:
    findings: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for rule_id, pattern in LINE_RULES:
            match = pattern.search(line)
            if match:
                findings.append(f"{rel_path}:{lineno}: [{rule_id}] matched {match.group(0)!r}")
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


def git_tracked_files(repo_root: Path) -> list[str]:
    out = subprocess.check_output(
        ["git", "ls-files", "-z"],
        cwd=repo_root,
    )
    return [entry.decode("utf-8", errors="surrogateescape") for entry in out.split(b"\x00") if entry]


def scan_repo(repo_root: Path, exclude_prefixes: list[str]) -> tuple[int, list[str]]:
    rel_paths = [p for p in git_tracked_files(repo_root) if not is_excluded(p, exclude_prefixes)]
    findings = scan_tracked_paths(rel_paths)
    scanned_text_files = 0

    for rel in rel_paths:
        path = repo_root / rel
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b"\x00" in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        scanned_text_files += 1
        findings.extend(scan_text(rel, text))

    return scanned_text_files, findings


def run_self_test() -> int:
    failures: list[str] = []

    negative_cases: list[tuple[str, str, str, str]] = [
        ("a_personal_host", "doc.md", f"ssh {_PERSONAL_HOST} docker run --rm\n", "personal_host_or_user"),
        ("a_personal_user", "doc.md", f"owner: {_PERSONAL_USER.upper()}\n", "personal_host_or_user"),
        ("b_macos_home", "script.py", 'P = "' + "/Users/" + 'alice/Projects/repo"\n', "concrete_home_path"),
        ("b_linux_home", "script.py", 'P = "' + "/home/" + 'bob/.local/bin"\n', "concrete_home_path"),
        ("b_windows_home", "script.py", 'P = "' + "C:\\\\" + "Users\\\\" + 'carol\\\\work"\n', "concrete_home_path"),
        ("c_rfc1918_10", "net.md", "private subnet " + ".".join(("10", "8", "0", "0")) + "/14\n", "private_ipv4"),
        ("c_rfc1918_192", "net.md", "host=" + ".".join(("192", "168", "1", "42")) + "\n", "private_ipv4"),
        ("c_rfc1918_172", "net.md", "proxy http://" + ".".join(("172", "16", "5", "9")) + ":8080\n", "private_ipv4"),
        ("c_cgnat_100", "net.md", "vpn " + ".".join(("100", "64", "12", "34")) + "\n", "private_ipv4"),
        ("d_srv_docker", "adr.md", f"path {_HOMELAB_TOKENS[0]}/proxy\n", "homelab_infra"),
        ("d_hw_solvers", "adr.md", f"service {_HOMELAB_TOKENS[1]}\n", "homelab_infra"),
        ("d_reverse_proxy", "adr.md", f"behind {_HOMELAB_TOKENS[2]}\n", "homelab_infra"),
        ("e_file_url_macos", "doc.md", "link " + "file:" + "//" + "/Users/" + "alice/foo.md\n", "file_home_url"),
        ("e_file_url_linux", "doc.md", "link " + "file:" + "//" + "/home/" + "bob/foo.md\n", "file_home_url"),
    ]

    for name, path, sample, expected_rule in negative_cases:
        hits = scan_text(path, sample)
        if not any(f"[{expected_rule}]" in h for h in hits):
            failures.append(f"negative {name} missed [{expected_rule}]: hits={hits}")

    # Class (f): tracked file under designs/phase4a-carrier/kicad/out/
    f_hits = scan_tracked_paths([_KICAD_OUT_PREFIX + "erc-report.json"])
    if not any("[tracked_kicad_out]" in h for h in f_hits):
        failures.append(f"negative f_tracked_kicad_out missed [tracked_kicad_out]: hits={f_hits}")

    # Positive clean cases that MUST NOT false-positive.
    positive_cases: list[tuple[str, str, str]] = [
        ("generic_prefix_detector_literals", "check.py", 'FORBIDDEN_PATH_TOKENS = ("/Users/", "/home/", "file://", "\\\\\\\\")\n'),
        ("placeholder_host", "test.py", 'HOST = "solver-host"\n'),
        ("datasheet_section_number", "bom.yaml", 'notes: "per TI SLVSEU9D §10.2.2.3 and SLUSC86D §10.2.2.1"\n'),
        ("portable_tilde_paths", "README.md", "installed in `~/.local/bin/` and `../sculta-variants/`\n"),
    ]
    for name, path, sample in positive_cases:
        hits = scan_text(path, sample)
        if hits:
            failures.append(f"positive {name} false-positived: {hits}")

    if failures:
        for f in failures:
            print(f"ERROR: {f}", file=sys.stderr)
        return 1

    print(
        f"[PASS] check_repo_hygiene.py --self-test "
        f"({len(negative_cases) + 1}/{len(negative_cases) + 1} leak classes caught, "
        f"{len(positive_cases)}/{len(positive_cases)} clean cases passed)"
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
        "--self-test",
        action="store_true",
        help="Run synthetic negative and positive self-tests covering all 6 leak classes.",
    )
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    scanned, findings = scan_repo(REPO_ROOT, args.exclude_prefix)
    if findings:
        for f in findings:
            print(f"ERROR: {f}", file=sys.stderr)
        print(f"FAIL: repository hygiene check found {len(findings)} violation(s)", file=sys.stderr)
        return 1

    excl_note = f" (excluded prefixes: {', '.join(args.exclude_prefix)})" if args.exclude_prefix else ""
    print(f"[PASS] Repository hygiene clean across {scanned} tracked UTF-8 text files{excl_note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
