#!/usr/bin/env python3
"""Pure-stdlib unit tests for scripts/run_remote_sw_builder.sh using a local mock ssh shim."""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNNER = REPO_ROOT / "scripts" / "run_remote_sw_builder.sh"
LOCK_FILE = REPO_ROOT / "solvers" / "SW_BUILDER_IMAGE_LOCK.json"
DEFAULT_TAG = "cellphone-sw-builder:v0.1.0"
LOCKED_ID = json.loads(LOCK_FILE.read_text(encoding="utf-8"))["image_id_sha256"]
ALT_ID = "sha256:" + ("a" * 64)

MOCK_SSH_SCRIPT = r"""#!/usr/bin/env python3
import io
import json
import os
import subprocess
import sys
import tarfile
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

if remote_cmd.startswith("stage="):
    malicious = os.environ.get("MOCK_MALICIOUS_TAR_KIND", "")
    if malicious:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            ok_data = b"should-not-write"
            ok = tarfile.TarInfo("good.txt")
            ok.size = len(ok_data)
            tf.addfile(ok, io.BytesIO(ok_data))
            if malicious == "symlink":
                ti = tarfile.TarInfo("evil_link")
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            elif malicious == "hardlink":
                ti = tarfile.TarInfo("evil_hlink")
                ti.type = tarfile.LNKTYPE
                ti.linkname = "good.txt"
                tf.addfile(ti)
            elif malicious == "abs":
                data = b"pwn"
                ti = tarfile.TarInfo("/tmp/escape_abs.txt")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            elif malicious == "dotdot":
                data = b"pwn"
                ti = tarfile.TarInfo("../escape_dotdot.txt")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            elif malicious == "fifo":
                ti = tarfile.TarInfo("evil_fifo")
                ti.type = tarfile.FIFOTYPE
                tf.addfile(ti)
            elif malicious == "char":
                ti = tarfile.TarInfo("evil_char")
                ti.type = tarfile.CHRTYPE
                ti.devmajor = 1
                ti.devminor = 3
                tf.addfile(ti)
        sys.stdout.buffer.write(buf.getvalue())
        sys.stdout.buffer.flush()
        sys.exit(0)
    proc = subprocess.run(["bash", "-c", map_remote(remote_cmd)], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
    sys.exit(proc.returncode)

if remote_cmd.startswith("tar -C "):
    proc = subprocess.run(["bash", "-c", map_remote(remote_cmd)], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
    sys.exit(proc.returncode)

if remote_cmd.startswith("docker image inspect "):
    proc = subprocess.run(["bash", "-c", remote_cmd], stdout=sys.stdout, stderr=sys.stderr)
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

if args[:2] == ["image", "inspect"]:
    inspect_rc = int(os.environ.get("MOCK_INSPECT_RC", "0"))
    if inspect_rc != 0:
        sys.stderr.write("Error response from daemon: No such image\n")
        sys.exit(inspect_rc)
    print(os.environ.get("MOCK_IMAGE_ID", os.environ["MOCK_DEFAULT_IMAGE_ID"]))
    sys.exit(0)

work_dir = None
for idx, a in enumerate(args):
    if a == "-v" and idx + 1 < len(args):
        src = args[idx + 1].split(":", 1)[0]
        work_dir = Path(src)

if args[-1:] == ["/usr/local/bin/sw_builder_smoke_test.sh"]:
    print("=== ALL SW BUILDER SMOKE CHECKS PASSED ===")
    sys.exit(0)

if work_dir:
    symlink_setup = os.environ.get("MOCK_CREATE_SYMLINK_MODE")
    target = os.environ.get("MOCK_SYMLINK_TARGET", "")
    sub = os.environ.get("MOCK_CREATE_OUT", "")
    if symlink_setup == "dir" and sub:
        out_path = work_dir / sub
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.symlink_to(target)
    elif symlink_setup == "file" and sub:
        out_path = work_dir / sub
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.symlink_to(target)
    elif symlink_setup == "ancestor" and sub:
        first = sub.split("/", 1)[0]
        anc = work_dir / first
        anc.symlink_to(target)
    elif symlink_setup == "broken" and sub:
        out_path = work_dir / sub
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.symlink_to(work_dir / "definitely_missing_target")
    elif symlink_setup == "inner_symlink" and sub:
        out_path = work_dir / sub
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "good.txt").write_text("should-not-extract\n", encoding="utf-8")
        (out_path / "evil_link").symlink_to(target)
    elif sub:
        out_path = work_dir / sub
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
        self.base_env["MOCK_DEFAULT_IMAGE_ID"] = LOCKED_ID
        for key in (
            "CG_SW_BUILDER_IMAGE",
            "CG_SW_BUILDER_HOST",
            "CG_SOLVER_HOST",
            "CG_SW_BUILDER_CPUS",
            "CG_SW_BUILDER_MEM",
            "CG_SW_BUILDER_PIDS_LIMIT",
            "CG_SW_BUILDER_PRINT_ID",
            "MOCK_IMAGE_ID",
            "MOCK_INSPECT_RC",
            "MOCK_DOCKER_RC",
            "MOCK_CREATE_OUT",
            "MOCK_CREATE_AS_FILE",
            "MOCK_CREATE_SYMLINK_MODE",
            "MOCK_SYMLINK_TARGET",
            "MOCK_MALICIOUS_TAR_KIND",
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

    def reset_logs(self) -> None:
        for name in ("calls.jsonl", "docker_calls.jsonl"):
            p = self.state_dir / name
            if p.exists():
                p.unlink()

    def run_runner(
        self,
        args: list[str],
        extra_env: dict[str, str] | None = None,
        runner_path: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = self.base_env.copy()
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [str(runner_path or RUNNER), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _make_isolated_runner(self, lock_content: str | None) -> Path:
        repo = self.root / f"iso-{len(list(self.root.glob('iso-*')))}"
        (repo / "scripts").mkdir(parents=True)
        (repo / "solvers").mkdir(parents=True)
        runner_copy = repo / "scripts" / "run_remote_sw_builder.sh"
        shutil.copy2(RUNNER, runner_copy)
        runner_copy.chmod(runner_copy.stat().st_mode | stat.S_IXUSR)
        if lock_content is not None:
            (repo / "solvers" / "SW_BUILDER_IMAGE_LOCK.json").write_text(lock_content, encoding="utf-8")
        return runner_copy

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

    def test_print_locked_id_no_ssh(self) -> None:
        proc = self.run_runner(["--print-locked-id"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), LOCKED_ID)
        self.assertEqual(self.read_ssh_calls(), [])

    def test_missing_and_malformed_lockfile_fail_closed_before_ssh(self) -> None:
        cases = [
            ("missing", None),
            ("invalid_json", "{not-json"),
            ("non_object", "[]"),
            ("missing_id", json.dumps({"image_tag": DEFAULT_TAG})),
            ("bad_id_short", json.dumps({"image_tag": DEFAULT_TAG, "image_id_sha256": "sha256:abcd"})),
            ("bad_id_upper", json.dumps({"image_tag": DEFAULT_TAG, "image_id_sha256": "sha256:" + "A" * 64})),
            ("missing_tag", json.dumps({"image_id_sha256": LOCKED_ID})),
            ("bad_tag_dash", json.dumps({"image_tag": "-bad", "image_id_sha256": LOCKED_ID})),
        ]
        for label, content in cases:
            with self.subTest(case=label):
                runner_copy = self._make_isolated_runner(content)
                proc = self.run_runner(
                    ["--smoke"],
                    extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
                    runner_path=runner_copy,
                )
                self.assertEqual(proc.returncode, 1, f"{label}: stderr={proc.stderr}")
        self.assertEqual(self.read_ssh_calls(), [])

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

    def test_smoke_mode_runs_immutable_image_id_and_ephemeral_guarantees(self) -> None:
        proc = self.run_runner(["--smoke"], extra_env={"CG_SW_BUILDER_HOST": "builder-host"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ALL SW BUILDER SMOKE CHECKS PASSED", proc.stdout)
        self.assertIn(f"[sw-builder] locked=true image_id={LOCKED_ID}", proc.stderr)

        calls = self.read_ssh_calls()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0]["cmd"].startswith("docker image inspect "))
        self.assertEqual(calls[1]["bash_n_rc"], 0)
        self.assertIn("BatchMode=yes", calls[1]["opts"])
        cmd = calls[1]["cmd"]
        self.assertIn("docker run --rm", cmd)
        self.assertIn(f"'{LOCKED_ID}'", cmd)
        self.assertNotIn(f"'{DEFAULT_TAG}'", cmd)
        self.assertIn("-e HOME=/tmp", cmd)
        self.assertIn("--pids-limit=", cmd)
        self.assertNotIn(" -p ", cmd)
        self.assertNotIn("--publish", cmd)
        self.assertIn("'/usr/local/bin/sw_builder_smoke_test.sh'", cmd)

        docker_calls = self.read_docker_calls()
        self.assertEqual(len(docker_calls), 2)
        self.assertEqual(docker_calls[0][:2], ["image", "inspect"])
        self.assertIn("-u", docker_calls[1])
        self.assertIn(LOCKED_ID, docker_calls[1])
        self.assertNotIn(DEFAULT_TAG, docker_calls[1])
        self.assertEqual(docker_calls[1][-1], "/usr/local/bin/sw_builder_smoke_test.sh")

    def test_image_id_enforced_across_all_three_paths(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "out"

        paths = [
            ("smoke", ["--smoke"]),
            ("unstaged", ["--", "west", "--version"]),
            ("staged", ["--workdir", str(workdir), "--pull-dir", str(pull_dir), "--", "west", "--version"]),
        ]
        for mode, args in paths:
            with self.subTest(mode=mode, outcome="match"):
                self.reset_logs()
                env = {"CG_SW_BUILDER_HOST": "builder-host", "MOCK_IMAGE_ID": LOCKED_ID}
                if mode == "staged":
                    env["MOCK_CREATE_OUT"] = "out"
                proc = self.run_runner(args, extra_env=env)
                self.assertEqual(proc.returncode, 0, f"{mode}: {proc.stderr}")
                run_calls = [c for c in self.read_docker_calls() if c[:1] == ["run"]]
                self.assertEqual(len(run_calls), 1)
                self.assertIn(LOCKED_ID, run_calls[0])
                self.assertNotIn(DEFAULT_TAG, run_calls[0])

            with self.subTest(mode=mode, outcome="missing"):
                self.reset_logs()
                proc = self.run_runner(args, extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_INSPECT_RC": "1"})
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn("inspect failed", proc.stderr)
                run_calls = [c for c in self.read_docker_calls() if c[:1] == ["run"]]
                self.assertEqual(run_calls, [])

            with self.subTest(mode=mode, outcome="mismatch"):
                self.reset_logs()
                proc = self.run_runner(args, extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_IMAGE_ID": ALT_ID})
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn("mismatch", proc.stderr)
                run_calls = [c for c in self.read_docker_calls() if c[:1] == ["run"]]
                self.assertEqual(run_calls, [])

            with self.subTest(mode=mode, outcome="bad_inspect_output"):
                self.reset_logs()
                proc = self.run_runner(
                    args,
                    extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_IMAGE_ID": "not-a-digest"},
                )
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn("invalid image ID", proc.stderr)
                run_calls = [c for c in self.read_docker_calls() if c[:1] == ["run"]]
                self.assertEqual(run_calls, [])

    def test_custom_image_rejected_without_override_and_allowed_with_warning(self) -> None:
        proc = self.run_runner(
            ["--image", "custom-builder:dev", "--smoke"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("--allow-unlocked-image", proc.stderr)
        self.assertEqual(self.read_ssh_calls(), [])

        proc = self.run_runner(
            ["--smoke"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "CG_SW_BUILDER_IMAGE": "custom-builder:dev"},
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("--allow-unlocked-image", proc.stderr)
        self.assertEqual(self.read_ssh_calls(), [])

        proc = self.run_runner(
            ["--allow-unlocked-image", "--image", "custom-builder:dev", "--smoke"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_IMAGE_ID": ALT_ID},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("WARNING: unlocked image override active", proc.stderr)
        self.assertIn(f"[sw-builder] locked=false image_id={ALT_ID}", proc.stderr)
        run_calls = [c for c in self.read_docker_calls() if c[:1] == ["run"]]
        self.assertEqual(len(run_calls), 1)
        self.assertIn(ALT_ID, run_calls[0])
        self.assertNotIn("custom-builder:dev", run_calls[0])

    def test_print_id_env_emits_on_stderr_only(self) -> None:
        proc = self.run_runner(
            ["--", "west", "--version"],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "CG_SW_BUILDER_PRINT_ID": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(f"[sw-builder] locked=true image_id={LOCKED_ID}", proc.stderr)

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
        self.assertGreaterEqual(len(calls), 5)
        for c in calls:
            self.assertEqual(c["bash_n_rc"], 0, c)

        run_calls = [c for c in self.read_docker_calls() if c[:1] == ["run"]]
        self.assertEqual(len(run_calls), 1)
        self.assertEqual(run_calls[0][-1], tricky_arg)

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

    def test_custom_pull_subpath_excluded_from_upload_prevents_stale_artifact(self) -> None:
        workdir = self.root / "work"
        stale_dir = workdir / "custom_out"
        stale_dir.mkdir(parents=True)
        (stale_dir / "stale.bin").write_text("stale\n", encoding="utf-8")
        pull_dir = self.root / "pulled"

        # Build creates nothing -> stale local custom_out must NOT bounce back.
        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                "custom_out/",
                "--",
                "west",
                "build",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("does not exist on remote", proc.stderr)
        self.assertFalse(pull_dir.exists())

        # Same stale local dir, but build creates fresh output -> succeeds with fresh output only.
        self.reset_logs()
        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                "./custom_out/",
                "--",
                "west",
                "build",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_CREATE_OUT": "custom_out"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((pull_dir / "stale.bin").exists())
        self.assertTrue((pull_dir / "zephyr's image.elf").is_file())

    def test_leading_dash_filename_safe_upload_and_pull(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        (workdir / "-weird.bin").write_text("stale-dash\n", encoding="utf-8")
        pull_dir = self.root / "pulled"

        # Stale leading-dash file excluded from upload.
        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                "-weird.bin",
                "--",
                "west",
                "--version",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host"},
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("does not exist on remote", proc.stderr)

        # Fresh leading-dash file pulled literally without tar option injection.
        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(pull_dir),
                "--pull-subpath",
                "-weird.bin",
                "--",
                "west",
                "--version",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_CREATE_OUT": "-weird.bin", "MOCK_CREATE_AS_FILE": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        pulled = pull_dir / "-weird.bin"
        self.assertTrue(pulled.is_file())
        self.assertEqual(pulled.read_text(encoding="utf-8"), "ok-file\n")

    def test_remote_symlinks_rejected_and_cleaned_up(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        outside_dir = self.root / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "secret.txt").write_text("secret\n", encoding="utf-8")
        outside_file = self.root / "outside_file.txt"
        outside_file.write_text("secret-file\n", encoding="utf-8")

        cases = [
            ("dir", "out", str(outside_dir), "symlink detected"),
            ("file", "report.json", str(outside_file), "symlink detected"),
            ("ancestor", "sub/out", str(outside_dir), "symlink detected"),
            ("broken", "out", "", "symlink detected"),
            ("inner_symlink", "out", str(outside_file), "refusing symlink tar member"),
        ]
        for mode, sub, target, expected_err in cases:
            with self.subTest(mode=mode):
                self.reset_logs()
                pull_dir = self.root / f"pulled-{mode}"
                proc = self.run_runner(
                    [
                        "--workdir",
                        str(workdir),
                        "--pull-dir",
                        str(pull_dir),
                        "--pull-subpath",
                        sub,
                        "--",
                        "west",
                        "build",
                    ],
                    extra_env={
                        "CG_SW_BUILDER_HOST": "builder-host",
                        "MOCK_CREATE_OUT": sub,
                        "MOCK_CREATE_SYMLINK_MODE": mode,
                        "MOCK_SYMLINK_TARGET": target,
                    },
                )
                self.assertNotEqual(proc.returncode, 0, f"{mode}: unexpectedly succeeded")
                self.assertIn(expected_err, proc.stderr, f"{mode}: stderr={proc.stderr}")
                self.assertFalse(pull_dir.exists(), f"{mode}: pull_dir should not be created")
                calls = self.read_ssh_calls()
                self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
                self.assertEqual(list((self.state_dir / "remote_root").iterdir()), [])

    def test_malicious_tar_members_rejected_before_extraction(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        for kind in ("symlink", "hardlink", "abs", "dotdot", "fifo", "char"):
            with self.subTest(kind=kind):
                self.reset_logs()
                pull_dir = self.root / f"pulled-tar-{kind}"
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
                    extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_MALICIOUS_TAR_KIND": kind},
                )
                self.assertNotEqual(proc.returncode, 0, f"{kind}: unexpectedly succeeded")
                self.assertIn("refusing", proc.stderr, f"{kind}: stderr={proc.stderr}")
                self.assertFalse(pull_dir.exists(), f"{kind}: pull_dir must not be created")
                self.assertFalse((self.root / "escape_dotdot.txt").exists())
                self.assertFalse(Path("/tmp/escape_abs.txt").exists())
                calls = self.read_ssh_calls()
                self.assertTrue(calls[-1]["cmd"].startswith("rm -rf -- "))
                self.assertEqual(list((self.state_dir / "remote_root").iterdir()), [])

    def test_local_symlink_pull_dir_rejected(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        outside = self.root / "outside_pull"
        outside.mkdir()
        link_pull = self.root / "link_pull"
        link_pull.symlink_to(outside)

        proc = self.run_runner(
            [
                "--workdir",
                str(workdir),
                "--pull-dir",
                str(link_pull),
                "--",
                "west",
                "build",
            ],
            extra_env={"CG_SW_BUILDER_HOST": "builder-host", "MOCK_CREATE_OUT": "out"},
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("must not be a symlink", proc.stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_rejects_traversal_and_absolute_paths_before_ssh(self) -> None:
        workdir = self.root / "work"
        workdir.mkdir()
        pull_dir = self.root / "out"

        for bad in ["../escape", "a/../b", "a/..", "/etc/passwd", "", ".", "./"]:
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
        cmd = self.read_ssh_calls()[-1]["cmd"]
        self.assertIn("--cpus='2.5'", cmd)
        self.assertIn("--memory='4096M'", cmd)
        self.assertIn("--pids-limit='512'", cmd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
