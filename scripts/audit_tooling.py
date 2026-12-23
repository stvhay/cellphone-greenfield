#!/usr/bin/env python3
"""Read-only live tooling readiness probe for cellphone-greenfield.

Pure Python 3 standard library. Never mutates files, never invokes `pass show`,
and never runs `sculta-mcp --version` (which blocks waiting on stdio JSON-RPC).
Always exits 0 so it can safely run in CI and local check-ins.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
IN_REPO_CRATES = REPO_ROOT / "tools" / "crates"

SEARCH_ROOTS = [
    REPO_ROOT.parent,
    Path.home() / ".t3" / "projects",
]

PRIMARY_REPOS = [
    ("sculta-variants", REPO_ROOT.parent / "sculta-variants"),
    ("sculta-core", REPO_ROOT.parent / "sculta-variants" / "sculta-core"),
    ("sculta-2d", REPO_ROOT.parent / "sculta-variants" / "sculta-2d"),
    ("sculta-doc", REPO_ROOT.parent / "sculta-variants" / "sculta-doc"),
    ("electronics-part-finder", Path.home() / ".t3" / "projects" / "electronics-part-finder"),
]

PLANNED_COMPANIONS = [
    "ee-verify-mcp",
    "sec-arch-mcp",
    "fw-hil-mcp",
    "rf-mcp",
    "thermal-mec-mcp",
    "dfm-compliance-mcp",
    "phone-orch",
    "lab-mcp",
]

HOST_TOOLS = [
    "nix",
    "direnv",
    "brew",
    "uv",
    "python3",
    "gh",
    "colima",
    "lima",
    "tart",
    "docker",
    "cargo",
    "rustc",
]

BINARIES_TO_PROBE = [
    ("sculta", "first_party", ["--version"]),
    ("sculta-mcp", "first_party", None),  # MUST NOT run --version (blocks on stdio)
    ("solidcraft-cli", "auxiliary", ["--version"]),
    ("kicad-cli", "external", ["--version"]),
    ("ngspice", "external", ["--version"]),
    ("xyce", "external", None),
    ("openEMS", "external", None),
    ("Palace", "external", None),
    ("ElmerSolver", "external", None),
    ("ccx", "external", None),
    ("dtc", "external", ["--version"]),
    ("renode", "external", None),
    ("qemu-system-aarch64", "external", ["--version"]),
    ("probe-rs", "external", ["--version"]),
    ("openocd", "external", ["--version"]),
    ("sigrok-cli", "external", ["--version"]),
]

EXTRA_BINARY_PATHS = {
    "kicad-cli": [Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")],
}

PYTHON_PACKAGES = ["skrf", "fitz", "pdfplumber", "pydantic", "jsonschema"]
DEV_PASS_DIR = Path.home() / ".local" / "share" / "dev-pass"
CREDENTIAL_KEYWORDS = ("digikey", "mouser", "partkb", "epf", "electronics-part-finder")


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: float = 3.0) -> str | None:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out = proc.stdout.strip().splitlines()
    if proc.returncode != 0 or not out:
        return None
    return out[0].strip()


def probe_host() -> dict[str, Any]:
    os_version = platform.platform()
    if platform.system() == "Darwin":
        mac_ver = run_cmd(["sw_vers", "-productVersion"])
        if mac_ver:
            os_version = f"macOS {mac_ver}"
    tools: dict[str, str | None] = {name: shutil.which(name) for name in HOST_TOOLS}
    return {
        "os": os_version,
        "arch": platform.machine(),
        "python": platform.python_version(),
        "tools": tools,
    }


def detect_has_code(repo_path: Path) -> bool:
    code_markers = ("Cargo.toml", "pyproject.toml", "package.json", "go.mod", "src", "crates")
    for marker in code_markers:
        if (repo_path / marker).exists():
            return True
    for ext in ("*.rs", "*.py", "*.go", "*.ts"):
        for match in repo_path.glob(ext):
            if match.is_file():
                return True
    return False


def probe_repo(name: str, path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {
            "name": name,
            "present": False,
            "path": None,
            "branch": None,
            "head": None,
            "dirty": None,
            "has_remote": None,
            "readiness": "missing",
        }
    is_git = (path / ".git").exists()
    branch = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=path) if is_git else None
    head = run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=path) if is_git else None
    dirty_out = None
    remote_out = None
    if is_git:
        try:
            dirty_proc = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(path),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3.0,
                check=False,
            )
            dirty_out = bool(dirty_proc.stdout.strip()) if dirty_proc.returncode == 0 else None
            remote_proc = subprocess.run(
                ["git", "remote"],
                cwd=str(path),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3.0,
                check=False,
            )
            remote_out = bool(remote_proc.stdout.strip()) if remote_proc.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            pass

    has_code = detect_has_code(path)
    has_spec = (path / "docs" / "SPEC.md").is_file() or (path / "docs").is_dir()
    if has_code:
        readiness = "code"
    elif has_spec:
        readiness = "spec_only"
    else:
        readiness = "stub"

    return {
        "name": name,
        "present": True,
        "path": str(path),
        "branch": branch,
        "head": head,
        "dirty": dirty_out,
        "has_remote": remote_out,
        "readiness": readiness,
    }


def probe_repos() -> list[dict[str, Any]]:
    results = [probe_repo(name, path) for name, path in PRIMARY_REPOS]
    for name in PLANNED_COMPANIONS:
        in_repo = IN_REPO_CRATES / name
        if in_repo.is_dir():
            results.append(
                {
                    "name": name,
                    "present": True,
                    "path": str(in_repo),
                    "branch": run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=REPO_ROOT),
                    "head": run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT),
                    "dirty": None,
                    "has_remote": True,
                    "readiness": "code" if detect_has_code(in_repo) else "stub",
                }
            )
            continue
        found: Path | None = None
        for root in SEARCH_ROOTS:
            candidate = root / name
            if candidate.exists():
                found = candidate
                break
        results.append(probe_repo(name, found))
    return results


def probe_binaries() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for name, category, ver_args in BINARIES_TO_PROBE:
        resolved = shutil.which(name)
        if not resolved:
            for extra in EXTRA_BINARY_PATHS.get(name, []):
                if extra.is_file():
                    resolved = str(extra)
                    break
        version: str | None = None
        if resolved:
            if ver_args is None:
                version = "present (version check skipped)"
            else:
                version = run_cmd([resolved, *ver_args]) or "present"
        results.append(
            {
                "name": name,
                "category": category,
                "present": bool(resolved),
                "path": resolved,
                "version": version,
            }
        )
    return results


def probe_python_packages() -> dict[str, bool]:
    venv_python = REPO_ROOT / ".venv" / "bin" / "python"
    if venv_python.is_file():
        probe_code = (
            "import importlib.util, json, sys; "
            "pkgs = json.loads(sys.argv[1]); "
            "print(json.dumps({p: importlib.util.find_spec(p) is not None for p in pkgs}))"
        )
        try:
            proc = subprocess.run(
                [str(venv_python), "-c", probe_code, json.dumps(PYTHON_PACKAGES)],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                if isinstance(parsed, dict) and set(parsed.keys()) == set(PYTHON_PACKAGES):
                    return {pkg: bool(parsed[pkg]) for pkg in PYTHON_PACKAGES}
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return {pkg: importlib.util.find_spec(pkg) is not None for pkg in PYTHON_PACKAGES}


def probe_credential_names() -> dict[str, Any]:
    """Inspect .gpg filenames only under dev-pass; NEVER reads secret contents."""
    if not DEV_PASS_DIR.is_dir():
        return {"store_present": False, "matched_entries": []}
    matched: list[str] = []
    for path in sorted(DEV_PASS_DIR.rglob("*.gpg")):
        rel = str(path.relative_to(DEV_PASS_DIR))[:-4]  # strip .gpg
        lower = rel.lower()
        if any(kw in lower for kw in CREDENTIAL_KEYWORDS):
            matched.append(rel)
    return {"store_present": True, "matched_entries": matched}


def probe_remote_solver_host(host: str | None = None) -> dict[str, Any]:
    """Opt-in read-only SSH probe of a remote x86_64 solver host."""
    target = (host if host is not None else os.environ.get("CG_SOLVER_HOST", "")).strip()
    if not target:
        return {"configured": False, "reachable": False}
    if target.startswith("-") or not re.fullmatch(r"[A-Za-z0-9._@-]+", target):
        return {"configured": True, "valid": False}

    remote_script = (
        "echo ARCH=$(uname -m);"
        "echo CPUS=$(nproc);"
        "echo MEM_AVAIL=$(free -h | awk '/^Mem:/ {print $7}');"
        "echo DISK_AVAIL=$(df -h / | awk 'NR==2 {print $4}');"
        "echo DOCKER=$(docker --version 2>/dev/null || echo MISSING);"
        "echo IMAGES=$(docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null "
        "| grep -iE 'cellphone-solvers|openems|elmer' | paste -sd, - || true)"
    )
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "--", target, remote_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=8.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"configured": True, "reachable": False}
    if proc.returncode != 0 or not proc.stdout.strip():
        return {"configured": True, "reachable": False}
    kv: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    raw_imgs = kv.get("IMAGES", "")
    solver_images = [img for img in raw_imgs.split(",") if img]
    return {
        "configured": True,
        "reachable": True,
        "arch": kv.get("ARCH"),
        "cpus": int(kv["CPUS"]) if re.fullmatch(r"\d+", kv.get("CPUS", "")) else kv.get("CPUS"),
        "mem_avail": kv.get("MEM_AVAIL"),
        "disk_avail": kv.get("DISK_AVAIL"),
        "docker_version": kv.get("DOCKER"),
        "solver_images": solver_images,
    }


def collect_report(include_remote: bool = False, remote_host: str | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": probe_host(),
        "repos": probe_repos(),
        "binaries": probe_binaries(),
        "python_packages": probe_python_packages(),
        "credentials": probe_credential_names(),
    }
    if include_remote:
        report["remote_solver_host"] = probe_remote_solver_host(host=remote_host)
    return report


def format_summary(report: dict[str, Any]) -> str:
    repos = report["repos"]
    repos_code = sum(1 for r in repos if r["readiness"] == "code")
    repos_spec = sum(1 for r in repos if r["readiness"] == "spec_only")
    repos_missing = sum(1 for r in repos if r["readiness"] == "missing")
    bins = report["binaries"]
    fp_ok = sum(1 for b in bins if b["category"] == "first_party" and b["present"])
    fp_total = sum(1 for b in bins if b["category"] == "first_party")
    ext_ok = sum(1 for b in bins if b["category"] == "external" and b["present"])
    ext_total = sum(1 for b in bins if b["category"] == "external")
    aux_ok = sum(1 for b in bins if b["category"] == "auxiliary" and b["present"])
    pkgs_ok = sum(1 for present in report["python_packages"].values() if present)
    pkgs_total = len(report["python_packages"])
    creds = len(report["credentials"]["matched_entries"])
    return (
        f"[AUDIT] {report['host']['os']} ({report['host']['arch']}) | "
        f"repos: {repos_code} code, {repos_spec} spec-only, {repos_missing} missing | "
        f"bins: {fp_ok}/{fp_total} first-party, {aux_ok} aux, {ext_ok}/{ext_total} external | "
        f"py-pkgs: {pkgs_ok}/{pkgs_total} | dev-pass part-api keys: {creds}"
    )


def format_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# Tooling Readiness Audit ({report['generated_at_utc']})")
    lines.append("")
    lines.append(format_summary(report))
    lines.append("")
    host = report["host"]
    present_host = [k for k, v in host["tools"].items() if v]
    missing_host = [k for k, v in host["tools"].items() if not v]
    lines.append(f"- **Host:** {host['os']} / `{host['arch']}` / Python `{host['python']}`")
    lines.append(f"- **Present runtimes:** {', '.join(f'`{t}`' for t in present_host) or 'none'}")
    lines.append(f"- **Missing runtimes:** {', '.join(f'`{t}`' for t in missing_host) or 'none'}")
    lines.append("")

    lines.append("## Repositories")
    lines.append("")
    lines.append("| Repo | Readiness | Branch / HEAD | Dirty | Remote | Path |")
    lines.append("| :--- | :--- | :--- | :---: | :---: | :--- |")
    for r in report["repos"]:
        bh = f"`{r['branch']}@{r['head']}`" if r["head"] else "—"
        dirty = "yes" if r["dirty"] else ("no" if r["dirty"] is False else "—")
        remote = "yes" if r["has_remote"] else ("no" if r["has_remote"] is False else "—")
        path_str = f"`{r['path']}`" if r["path"] else "—"
        lines.append(f"| `{r['name']}` | `{r['readiness']}` | {bh} | {dirty} | {remote} | {path_str} |")
    lines.append("")

    lines.append("## Binaries")
    lines.append("")
    lines.append("| Binary | Category | Status | Version / Note | Path |")
    lines.append("| :--- | :--- | :---: | :--- | :--- |")
    for b in report["binaries"]:
        status = "present" if b["present"] else "MISSING"
        ver = b["version"] or "—"
        path_str = f"`{b['path']}`" if b["path"] else "—"
        lines.append(f"| `{b['name']}` | {b['category']} | {status} | {ver} | {path_str} |")
    lines.append("")

    lines.append("## Python Packages & Credential Names")
    lines.append("")
    pkg_items = ", ".join(
        f"`{k}`={'ok' if v else 'MISSING'}" for k, v in report["python_packages"].items()
    )
    lines.append(f"- **Python packages:** {pkg_items}")
    creds = report["credentials"]
    if not creds["store_present"]:
        lines.append("- **dev-pass store:** not found")
    elif not creds["matched_entries"]:
        lines.append("- **dev-pass (`digikey`/`mouser`/`partkb`/`epf` names only):** none found")
    else:
        matched = ", ".join(f"`{m}`" for m in creds["matched_entries"])
        lines.append(f"- **dev-pass (`digikey`/`mouser`/`partkb`/`epf` names only):** {matched}")

    if "remote_solver_host" in report:
        lines.append("")
        lines.append("## Remote Solver Host")
        lines.append("")
        remote = report["remote_solver_host"]
        if not remote.get("configured"):
            lines.append("- **Status:** not configured (set `CG_SOLVER_HOST` or pass `--host <ssh_host>`)")
        elif remote.get("valid") is False:
            lines.append("- **Status:** invalid host (must match `^[A-Za-z0-9._@-]+$` and not start with `-`)")
        elif not remote.get("reachable"):
            lines.append("- **Status:** unreachable via SSH (`BatchMode=yes`, `ConnectTimeout=3`)")
        else:
            imgs = ", ".join(f"`{i}`" for i in remote.get("solver_images", [])) or "none built yet"
            lines.append(
                f"- **Host:** reachable | `{remote.get('arch')}` | `{remote.get('cpus')}` CPUs | "
                f"RAM avail `{remote.get('mem_avail')}` | Disk avail `{remote.get('disk_avail')}`"
            )
            lines.append(f"- **Docker:** `{remote.get('docker_version')}`")
            lines.append(f"- **Solver images:** {imgs}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only tooling readiness audit.")
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Opt-in read-only SSH probe of remote x86_64 solver host (via --host or CG_SOLVER_HOST).",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="SSH target host for --remote (default: $CG_SOLVER_HOST).",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    group.add_argument("--summary", action="store_true", help="Emit concise one-line summary.")
    args = parser.parse_args()

    report = collect_report(include_remote=args.remote, remote_host=args.host)
    if args.json:
        print(json.dumps(report, indent=2))
    elif args.summary:
        print(format_summary(report))
    else:
        print(format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
