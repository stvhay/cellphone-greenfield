#!/usr/bin/env python3
"""Pure-stdlib unit tests for scripts/run_remote_sw_builder.sh using a local mock ssh shim."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNNER = REPO_ROOT / "scripts" / "run_remote_sw_builder.sh"
LOCK_FILE = REPO_ROOT / "solvers" / "SW_BUILDER_IMAGE_LOCK.json"
DEFAULT_TAG = "cellphone-sw-builder:v0.1.0"

MOCK_SSH_SCRIPT = r"""#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

state_dir = Path(os.environ["MOCK_SSH_STATE"])
log_path = state_dir / "calls.jsonl"
stage_root = state_dir / "remote_root"
stage_root.mkdir(parents=True, exist_ok=True)

args = sys.argv[1:]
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

syn = subprocess.run(["bash", "-n", "-c", remote_cmd], capture_output=True, text=True)
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(
        json.dumps(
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

if remote_cmd.strip() == "mktemp -d /tmp/swbuild-work.XXXXXX":
    stage = tempfile.mkdtemp(prefix="swbuild-work.", dir=str(stage_root))
    print(f"/tmp/{Path(stage).name}")
    sys.exit(0)

def map_remote(cmd: str) -> str:
    return cmd.replace("/tmp/swbuild-work.", f"{stage_root}/swbuild-work.")

if remote_cmd.startswith("rm -rf -- "):
    proc = subprocess.run(["bash", "-c", map_remote(remote_cmd)], capture_output=True, text=True)
    sys.exit(proc.returncode)

if remote_cmd.startswith("tar -C ") or remote_cmd.startswith("if [ -d "):
    proc = subprocess.run(["bash", "-c", map_remote(remote_cmd)], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
    sys.exit(proc.returncode)

if remote_cmd.startswith("docker run "):
    fail_rc = int(os.environ.get("MOCK_DOCKER_RC", "0"))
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

work_dir = None
for idx, a in enumerate(args):
    if a == "-v" and idx + 1 < len(args):
        src = args[idx + 1].split(":", 1)[0]
        work_dir = Path(src)

if args[-1:] == ["/usr/local/bin/sw_builder_smoke_test.sh"]:
    print("=== ALL SW BUILDER SMOKE CHECKS PASSED ===")
    sys.exit(0)

create_out = os.environ.get("MOCK_CREATE_OUT")
if work_dir and create_out:
    out_path = work_dir / create_out
    if os.environ.get("MOCK_CREATE_AS_FILE") == "1":
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("ok-file\n", encoding="utf-8")
    else:
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "zephyr's image.elf").write_text("ok-dir\n", encoding="utf-8")

rc = int(os.environ.get("MOCK_DOCKER_RC", "0"))
sys.exit(rc)
"""


class TestRunRemoteSwBuilder(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="test-swbuild-runner-")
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
            "CG_SW_BUILDER_IMAGE",
            "CG_SW_BUILDER_HOST",
            "CG_SOLVER_HOST",
            "CG_SW_BUILDER_CPUS",
            "CG_SW_BUILDER_MEM",
            "CG_SW_BUILDER_PIDS_LIMIT",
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
        self.assertTrue(LOCK_FILE.is_file(), f"missing lockfile: {LOCK_FILE}")
        lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
        self.assertEqual(lock["image_tag"], DEFAULT_TAG)
        self.assertTrue(lock["image_id_sha256"].startswith("sha256:"))
        self.assertEqual(len(lock["image_id_sha256"]), len("sha256:") + 64)
        self.assertGreater(lock["size_bytes"], 0)
        self.assertEqual(lock["host_env"], "CG_SW_BUILDER_HOST")
        self.assertEqual(lock["fallback_host_env"], "CG_SOLVER_HOST")
        self.assertEqual(lock["arch"], "x86_64")
        self.assertFalse(lock["web_ui"])
        self.assertIs(lock["auto_update"], False)
        self.assertNotIn("host", lock)

    def test_unset_host_fails_exit_2_without_ssh(self) -> None:
        proc = self.run_runner(["--smoke"])
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("remote host not set", proc.stderr)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_host_resolution_cli_and_env_fallback(self) -> None:
        proc = self.run_runner(["--host", "builder-host", "--smoke"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read_ssh_calls()[-1]["host"], "builder-host")

        proc = self.run_runner(["--smoke"], extra_env={"CG_SW_BUILDER_HOST": "builder-host"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read_ssh_calls()[-1]["host"], "builder-host")

        proc = self.run_runner(["--smoke"], extra_env={"CG_SOLVER_HOST": "solver-host"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read_ssh_calls()[-1]["host"], "solver-host")

    def test_smoke_mode_and_ephemeral_guarantees(self) -> None:
        proc = self.run_runner(["--smoke"], extra_env={"CG_SW_BUILDER_HOST": "builder-host"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ALL SW BUILDER SMOKE CHECKS PASSED", proc.stdout)

        calls = self.read_ssh_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["bash_n_rc"], 0)
        self.assertIn("BatchMode=yes", calls[0]["opts"])
        cmd = calls[0]["cmd"]
        self.assertIn("docker run --rm", cmd)
        self.assertIn(f"'{DEFAULT_TAG}'", cmd)
        self.assertIn("-e HOME=/tmp", cmd)
        self.assertIn("--pids-limit=", cmd)
        self.assertNotIn(" -p ", cmd)
        self.assertNotIn("--publish", cmd)
        self.assertIn("'/usr/local/bin/sw_builder_smoke_test.sh'", cmd)

        docker_calls = self.read_docker_calls()
        self.assertEqual(len(docker_calls), 1)
        self.assertIn("-u", docker_calls[0])
        self.assertEqual(docker_calls[0][-1], "/usr/local/bin/sw_builder_smoke_test.sh")

    def test_pull_dir_without_workdir_fails_before_ssh(self) -> None:
        pull_dir = self.root / "out"
        proc = self.run_runner(
            ["--pull-dir", str(pull_dir), "--", "west", "--version"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("--pull-dir requires --workdir", proc.stderr)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_smoke_rejects_extra_args_and_workdir(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        proc = self.run_runner(
            ["--smoke", "--", "true"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertEqual(proc.returncode, 2)
        proc = self.run_runner(
            ["--smoke", "--workdir", str(workdir)],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_spaces_and_apostrophes_roundtrip(self) -> None:
        workdir = self.root / "fw's work dir"
        workdir.mkdir()
        (workdir / "app's prj.conf").write_text("CONFIG_GPIO=y\n", encoding="utf-8")
        pull_dir = self.root / "pulled's out"
        subpath = "fw's out"
        tricky_arg = "fw's $HOME $(id) `uname`; echo bad"

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                subpath,
                "--",
                "west",
                "build",
                tricky_arg,
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_CREATE_OUT": subpath},
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

        calls = self.read_ssh_calls()
        self.assertGreaterEqual(len(calls), 4)
        for c in calls:
            self.assertEqual(c["bash_n_rc"], 0, c)

        docker_calls = self.read_docker_calls()
        self.assertEqual(len(docker_calls), 1)
        self.assertEqual(docker_calls[0][-1], tricky_arg)

        pulled_file = pull_dir / "zephyr's image.elf"
        self.assertTrue(pulled_file.is_file(), list(pull_dir.rglob("*")))
        self.assertEqual(pulled_file.read_text(encoding="utf-8"), "ok-dir\n")

        self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
        self.assertEqual(list((self.state_dir / "remote_root").iterdir()), [])

    def test_single_file_pull_subpath_with_apostrophe(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "pulled"
        subpath = "ec's report.json"

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                subpath,
                "--",
                "west",
                "--version",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_CREATE_OUT": subpath, "MOCK_CREATE_AS_FILE": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        pulled = pull_dir / subpath
        self.assertTrue(pulled.is_file())
        self.assertEqual(pulled.read_text(encoding="utf-8"), "ok-file\n")

    def test_rejects_traversal_and_absolute_paths_before_ssh(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "out"

        for bad in ["../escape", "a/../b", "a/..", "/etc/passwd", ""]:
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
                        "west",
                        "--version",
                    ],
                    extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
                )
                self.assertNotEqual(proc.returncode, 0)

        proc = self.run_runner(
            ["--workdir", "../escape", "--", "west", "--version"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_rejects_injection_overrides_before_ssh(self) -> None:
        bad_cases = [
            (["--image", "img;id", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--image", "img latest", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--image", "-privileged", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--cpus", "0", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--cpus", "-2", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--cpus", "2;id", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--memory", "0g", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--memory", "16gb", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--memory", "16g;id", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--pids-limit", "0", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--pids-limit", "1.5", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--pids-limit", "100;id", "--smoke"], {"CG_SW_BUILDER_HOST": "builder-host"}),
            (["--host", "builder-host;id", "--smoke"], {}),
            (["--host", "-oProxyCommand=id", "--smoke"], {}),
            (["--smoke"], {"CG_SW_BUILDER_HOST": "builder-host", "CG_SW_BUILDER_IMAGE": "bad'$(id)"}),
            (["--smoke"], {"CG_SW_BUILDER_HOST": "builder-host", "CG_SW_BUILDER_CPUS": "abc"}),
            (["--smoke"], {"CG_SW_BUILDER_HOST": "builder-host", "CG_SW_BUILDER_MEM": "512t"}),
            (["--smoke"], {"CG_SW_BUILDER_HOST": "builder-host", "CG_SW_BUILDER_PIDS_LIMIT": "-5"}),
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
                "west",
                "--version",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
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
                "west",
                "build",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_DOCKER_RC": "42"},
        )
        self.assertEqual(proc.returncode, 42, proc.stderr)
        calls = self.read_ssh_calls()
        self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
        self.assertEqual(list((self.state_dir / "remote_root").iterdir()), [])

    def test_shell_quote_handles_valid_numeric_overrides(self) -> None:
        proc = self.run_runner(
            ["--host", "builder-host", "--cpus", "2.5", "--memory", "4096M", "--pids-limit", "512", "--smoke"],
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cmd = self.read_ssh_calls()[0]["cmd"]
        self.assertIn("--cpus='2.5'", cmd)
        self.assertIn("--memory='4096M'", cmd)
        self.assertIn("--pids-limit='512'", cmd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
