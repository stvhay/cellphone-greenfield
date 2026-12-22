#!/usr/bin/env python3
"""Pure-stdlib unit tests for scripts/run_remote_kicad.sh using a local mock ssh shim."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNNER = REPO_ROOT / "scripts" / "run_remote_kicad.sh"
LOCK_FILE = REPO_ROOT / "solvers" / "KICAD_IMAGE_LOCK.json"
PINNED_DIGEST = "kicad/kicad@sha256:e638b79b0321f29395a5b783e94bb9f3c73303e8da15da27b8f5cb4b67a37729"

MOCK_SSH_SCRIPT = r"""#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

state_dir = Path(os.environ["MOCK_SSH_STATE"])
log_path = state_dir / "calls.jsonl"
stage_root = state_dir / "remote_root"
stage_root.mkdir(parents=True, exist_ok=True)

args = sys.argv[1:]
# Strip ssh options (-o key=val) and optional "--"
i = 0
opts = []
while i < len(args):
    if args[i] == "--":
        i += 1
        break
    if args[i] == "-o":
        opts.extend(args[i : i + 2])
        i += 2
    else:
        break

host = args[i] if i < len(args) else ""
remote_cmd = args[i + 1] if i + 1 < len(args) else ""

# Every remote command must pass bash -n syntax validation.
syn = subprocess.run(["bash", "-n", "-c", remote_cmd], capture_output=True, text=True)
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(
        __import__("json").dumps(
            {
                "opts": opts,
                "host": host,
                "cmd": remote_cmd,
                "bash_n_rc": syn.returncode,
                "bash_n_err": syn.stderr,
            }
        )
        + "\n"
    )
if syn.returncode != 0:
    sys.stderr.write(f"MOCK_SSH_SYNTAX_ERROR: {syn.stderr}\n")
    sys.exit(99)

# Handle mktemp -d /tmp/kicad-work.XXXXXX
if remote_cmd.strip() == "mktemp -d /tmp/kicad-work.XXXXXX":
    stage = tempfile.mkdtemp(prefix="kicad-work.", dir=str(stage_root))
    print(f"/tmp/{Path(stage).name}")
    sys.exit(0)

def map_remote(cmd: str) -> str:
    # Map /tmp/kicad-work.<id> to our local stage_root/kicad-work.<id>
    return cmd.replace("/tmp/kicad-work.", f"{stage_root}/kicad-work.")

# Handle cleanup rm -rf -- '/tmp/kicad-work.XXXXXX'
if remote_cmd.startswith("rm -rf -- "):
    mapped = map_remote(remote_cmd)
    proc = subprocess.run(["bash", "-c", mapped], capture_output=True, text=True)
    sys.exit(proc.returncode)

# Handle tar upload / download and existence check directly inside mapped remote_root
if remote_cmd.startswith("tar -C ") or remote_cmd.startswith("if [ -d "):
    mapped = map_remote(remote_cmd)
    proc = subprocess.run(["bash", "-c", mapped], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
    sys.exit(proc.returncode)

# Handle docker run ...
if remote_cmd.startswith("docker run "):
    # Record parsed argv via bash printing NUL-separated tokens for the mock docker binary.
    if os.environ.get("MOCK_DOCKER_VERSION") == "1":
        print("9.0.9")
        sys.exit(0)

    # Optionally fail with a specified exit code.
    fail_rc = int(os.environ.get("MOCK_DOCKER_RC", "0"))
    # Execute a mock docker shim placed in PATH that records argv and creates requested outputs.
    proc = subprocess.run(["bash", "-c", map_remote(remote_cmd)], stdout=sys.stdout, stderr=sys.stderr)
    if fail_rc != 0:
        sys.exit(fail_rc)
    sys.exit(proc.returncode)

sys.stderr.write(f"MOCK_SSH_UNHANDLED: {remote_cmd}\n")
sys.exit(97)
"""

MOCK_DOCKER_SCRIPT = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

state_dir = Path(os.environ["MOCK_SSH_STATE"])
docker_log = state_dir / "docker_calls.jsonl"
args = sys.argv[1:]

with docker_log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")

# Extract -v mount if present
work_dir = None
for idx, a in enumerate(args):
    if a == "-v" and idx + 1 < len(args):
        src = args[idx + 1].split(":", 1)[0]
        work_dir = Path(src)

# Handle version check
if args[-2:] == ["kicad-cli", "--version"]:
    print("9.0.9")
    sys.exit(0)

create_out = os.environ.get("MOCK_CREATE_OUT")
if work_dir and create_out:
    out_path = work_dir / create_out
    if os.environ.get("MOCK_CREATE_AS_FILE") == "1":
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("ok-file\n", encoding="utf-8")
    else:
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "artifact's result.txt").write_text("ok-dir\n", encoding="utf-8")

rc = int(os.environ.get("MOCK_DOCKER_RC", "0"))
sys.exit(rc)
"""


class TestRunRemoteKicad(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="test-kicad-runner-")
        self.root = Path(self.tmp.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()

        ssh_bin = self.bin_dir / "ssh"
        ssh_bin.write_text(MOCK_SSH_SCRIPT, encoding="utf-8")
        ssh_bin.chmod(ssh_bin.stat().st_mode | stat.S_IXUSR)

        docker_bin = self.bin_dir / "docker"
        docker_bin.write_text(MOCK_DOCKER_SCRIPT, encoding="utf-8")
        docker_bin.chmod(docker_bin.stat().st_mode | stat.S_IXUSR)

        self.base_env = os.environ.copy()
        self.base_env["PATH"] = f"{self.bin_dir}:{self.base_env['PATH']}"
        self.base_env["MOCK_SSH_STATE"] = str(self.state_dir)
        for key in (
            "CG_KICAD_IMAGE",
            "CG_KICAD_HOST",
            "CG_SOLVER_HOST",
            "CG_KICAD_CPUS",
            "CG_KICAD_MEM",
            "CG_KICAD_PIDS_LIMIT",
        ):
            self.base_env.pop(key, None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def read_ssh_calls(self) -> list[dict]:
        p = self.state_dir / "calls.jsonl"
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]

    def read_docker_calls(self) -> list[list[str]]:
        p = self.state_dir / "docker_calls.jsonl"
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]

    def run_runner(self, args: list[str], extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = self.base_env.copy()
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [str(RUNNER), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_lockfile_pinning(self) -> None:
        lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
        self.assertEqual(lock["repo_digest"], PINNED_DIGEST)
        self.assertEqual(lock["kicad_cli_version"], "9.0.9")
        self.assertEqual(lock["execution_mode"], "ephemeral_ssh_docker_rm")
        self.assertEqual(lock["adr"], "ADR 0005")
        self.assertFalse(lock["web_ui"])
        self.assertTrue(
            lock.get("auto_update") is False or lock.get("watchtower_enabled") is False,
            f"expected auto_update or watchtower_enabled to be False: {lock}",
        )
        self.assertTrue(
            bool(lock.get("host_env") or lock.get("host")),
            f"expected host_env or host in lockfile: {lock}",
        )

    def test_unset_host_fails_exit_2_without_ssh(self) -> None:
        proc = self.run_runner(["--version"], extra_env={"MOCK_DOCKER_VERSION": "1"})
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("remote host not set", proc.stderr)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_host_resolution_cli_and_env_fallback(self) -> None:
        # 1. Explicit --host flag
        proc = self.run_runner(
            ["--host", "solver-host", "--version"],
            extra_env={"MOCK_DOCKER_VERSION": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read_ssh_calls()[-1]["host"], "solver-host")

        # 2. CG_KICAD_HOST env var
        proc = self.run_runner(
            ["--version"],
            extra_env={"CG_KICAD_HOST": "solver-host", "MOCK_DOCKER_VERSION": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read_ssh_calls()[-1]["host"], "solver-host")

        # 3. CG_SOLVER_HOST fallback when CG_KICAD_HOST is unset
        proc = self.run_runner(
            ["--version"],
            extra_env={"CG_SOLVER_HOST": "solver-host", "MOCK_DOCKER_VERSION": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read_ssh_calls()[-1]["host"], "solver-host")

    def test_version_mode_and_adr0005_guarantees(self) -> None:
        proc = self.run_runner(
            ["--version"],
            extra_env={"CG_KICAD_HOST": "solver-host", "MOCK_DOCKER_VERSION": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "9.0.9")

        calls = self.read_ssh_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["bash_n_rc"], 0)
        self.assertIn("BatchMode=yes", calls[0]["opts"])
        cmd = calls[0]["cmd"]
        self.assertIn("docker run --rm", cmd)
        self.assertIn(f"'{PINNED_DIGEST}'", cmd)
        self.assertIn("--pids-limit=", cmd)
        self.assertNotIn(" -p ", cmd)
        self.assertNotIn("--publish", cmd)
        self.assertIn("'kicad-cli' '--version'", cmd)

    def test_spaces_and_apostrophes_roundtrip(self) -> None:
        workdir = self.root / "fab's work dir"
        workdir.mkdir()
        (workdir / "board's file.kicad_pcb").write_text("(kicad_pcb)\n", encoding="utf-8")
        pull_dir = self.root / "pulled's out"
        subpath = "fab's out"
        tricky_arg = "fab's $HOME $(id) `uname`; echo bad"

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                subpath,
                "--",
                "kicad-cli",
                "pcb",
                "export",
                tricky_arg,
            ],
            extra_env={"CG_KICAD_HOST": "solver-host", "MOCK_CREATE_OUT": subpath},
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

        calls = self.read_ssh_calls()
        self.assertTrue(len(calls) >= 4)
        for c in calls:
            self.assertEqual(c["bash_n_rc"], 0, c)

        # Ensure exact tricky argument reached docker unmangled.
        docker_calls = self.read_docker_calls()
        self.assertEqual(len(docker_calls), 1)
        self.assertEqual(docker_calls[0][-1], tricky_arg)

        # Ensure pulled artifact arrived locally.
        pulled_file = pull_dir / "artifact's result.txt"
        self.assertTrue(pulled_file.is_file(), list(pull_dir.rglob("*")))
        self.assertEqual(pulled_file.read_text(encoding="utf-8"), "ok-dir\n")

        # Ensure cleanup ran and removed the mktemp directory.
        self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
        remaining = list((self.state_dir / "remote_root").iterdir())
        self.assertEqual(remaining, [])

    def test_single_file_pull_subpath_with_apostrophe(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "pulled"
        subpath = "fab's report.json"

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                subpath,
                "--",
                "kicad-cli",
                "pcb",
                "drc",
            ],
            extra_env={"CG_KICAD_HOST": "solver-host", "MOCK_CREATE_OUT": subpath, "MOCK_CREATE_AS_FILE": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        pulled = pull_dir / subpath
        self.assertTrue(pulled.is_file())
        self.assertEqual(pulled.read_text(encoding="utf-8"), "ok-file\n")

    def test_rejects_traversal_and_absolute_pull_subpaths_before_ssh(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "out"

        bad_subpaths = ["../escape", "a/../b", "a/..", "/etc/passwd", ""]
        for bad in bad_subpaths:
            with self.subTest(pull_subpath=bad):
                proc = self.run_runner(
                    [
                        "--workdir",
                        str(workdir),
                        "--pull-dir",
                        str(pull_dir),
                        "--pull-subpath",
                        bad,
                        "--",
                        "kicad-cli",
                        "--version",
                    ],
                    extra_env={"CG_KICAD_HOST": "solver-host"},
                )
                self.assertNotEqual(proc.returncode, 0)
        # Also reject relative --workdir with .. traversal.
        proc = self.run_runner(
            ["--workdir", "../escape", "--", "kicad-cli", "--version"],
            extra_env={"CG_KICAD_HOST": "solver-host"},
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_rejects_injection_overrides_before_ssh(self) -> None:
        bad_cases = [
            (["--image", "kicad;id", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--image", "kicad/kicad latest", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--image", "-privileged", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--cpus", "0", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--cpus", "-2", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--cpus", "2;id", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--cpus", "0.0", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--memory", "0g", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--memory", "16gb", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--memory", "16g;id", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--memory", "-1g", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--pids-limit", "0", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--pids-limit", "1.5", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--pids-limit", "100;id", "--version"], {"CG_KICAD_HOST": "solver-host"}),
            (["--host", "solver-host;id", "--version"], {}),
            (["--host", "-oProxyCommand=id", "--version"], {}),
            (["--version"], {"CG_KICAD_HOST": "solver-host", "CG_KICAD_IMAGE": "bad'$(id)"}),
            (["--version"], {"CG_KICAD_HOST": "solver-host", "CG_KICAD_CPUS": "abc"}),
            (["--version"], {"CG_KICAD_HOST": "solver-host", "CG_KICAD_MEM": "512t"}),
            (["--version"], {"CG_KICAD_HOST": "solver-host", "CG_KICAD_PIDS_LIMIT": "-5"}),
        ]
        for args, env in bad_cases:
            with self.subTest(args=args, env=env):
                proc = self.run_runner(args, extra_env=env)
                self.assertNotEqual(proc.returncode, 0, f"should reject args={args} env={env}")
        self.assertEqual(self.read_ssh_calls(), [])

    def test_missing_pull_output_fails_nonzero_and_cleans_up(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "out"

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                "does_not_exist",
                "--",
                "kicad-cli",
                "pcb",
                "drc",
            ],
            extra_env={"CG_KICAD_HOST": "solver-host"},
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("does not exist on remote", proc.stderr)
        calls = self.read_ssh_calls()
        self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
        self.assertEqual(list((self.state_dir / "remote_root").iterdir()), [])
        self.assertFalse(pull_dir.exists())

    def test_failed_remote_command_preserves_rc_and_runs_cleanup(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "out"

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--",
                "kicad-cli",
                "pcb",
                "drc",
            ],
            extra_env={"CG_KICAD_HOST": "solver-host", "MOCK_DOCKER_RC": "42"},
        )
        self.assertEqual(proc.returncode, 42, proc.stderr)
        calls = self.read_ssh_calls()
        self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
        self.assertEqual(list((self.state_dir / "remote_root").iterdir()), [])

    def test_shell_quote_handles_valid_numeric_overrides(self) -> None:
        proc = self.run_runner(
            ["--host", "solver-host", "--cpus", "2.5", "--memory", "4096M", "--pids-limit", "256", "--version"],
            extra_env={"MOCK_DOCKER_VERSION": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cmd = self.read_ssh_calls()[0]["cmd"]
        self.assertIn("--cpus='2.5'", cmd)
        self.assertIn("--memory='4096M'", cmd)
        self.assertIn("--pids-limit='256'", cmd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
