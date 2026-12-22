#!/usr/bin/env bash
# Ephemeral SSH Docker runner for headless cellphone-sw-builder on a remote x86_64 Docker host (M1, ADR 0005).
# Zero daemon, zero web UI, zero reverse proxy, zero exposed ports, zero leaked host paths.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOCK_FILE="${REPO_ROOT}/solvers/SW_BUILDER_IMAGE_LOCK.json"

IMAGE="${CG_SW_BUILDER_IMAGE:-}"
IMAGE_EXPLICIT=0
if [[ -n "${CG_SW_BUILDER_IMAGE:-}" ]]; then
  IMAGE_EXPLICIT=1
fi
HOST="${CG_SW_BUILDER_HOST:-${CG_SOLVER_HOST:-}}"
CPUS="${CG_SW_BUILDER_CPUS:-8}"
MEM="${CG_SW_BUILDER_MEM:-16g}"
PIDS_LIMIT="${CG_SW_BUILDER_PIDS_LIMIT:-1024}"
PRINT_ID="${CG_SW_BUILDER_PRINT_ID:-0}"

usage() {
  cat <<'EOF'
Usage:
  scripts/run_remote_sw_builder.sh --print-locked-id
  scripts/run_remote_sw_builder.sh [options] --smoke
  scripts/run_remote_sw_builder.sh [options] --workdir <local_dir> [--pull-dir <local_out_dir>] [--pull-subpath <rel_path>] -- <command...>
  scripts/run_remote_sw_builder.sh [options] -- <command...>

Options:
  --workdir <dir>           Local directory staged to /work inside the ephemeral container
  --pull-dir <dir>          Local destination directory to copy outputs back into (fails if missing/unsafe on remote)
  --pull-subpath <rel>      Safe relative path inside /work to pull back (default: out)
  --image <ref>             Container image reference (must match lockfile unless --allow-unlocked-image)
  --allow-unlocked-image    Explicit developer override permitting custom --image or mismatched local image ID (emits warning, runs resolved sha256 ID)
  --print-locked-id         Print locked local Docker image ID (sha256:...) from solvers/SW_BUILDER_IMAGE_LOCK.json and exit
  --host <ssh_host>         SSH target host (default: $CG_SW_BUILDER_HOST or $CG_SOLVER_HOST)
  --cpus <num>              Positive numeric Docker --cpus limit (default: 8)
  --memory <limit>          Positive Docker --memory limit matching ^[0-9]+[kmgKMG]?$ (default: 16g)
  --pids-limit <int>        Positive integer Docker --pids-limit (default: 1024)
  --smoke                   Run /usr/local/bin/sw_builder_smoke_test.sh on remote host
  -h, --help                Show this help text

Environment overrides:
  CG_SW_BUILDER_IMAGE       (defaults to locked image_tag; custom value requires --allow-unlocked-image)
  CG_SW_BUILDER_HOST        (required unless --host or CG_SOLVER_HOST is set)
  CG_SOLVER_HOST            (fallback if CG_SW_BUILDER_HOST and --host are unset)
  CG_SW_BUILDER_CPUS        (default: 8)
  CG_SW_BUILDER_MEM         (default: 16g)
  CG_SW_BUILDER_PIDS_LIMIT  (default: 1024)
  CG_SW_BUILDER_PRINT_ID    (set to 1 to emit [sw-builder] locked=... image_id=sha256:... on stderr)
EOF
}

# POSIX single-quote escaping: wraps in '...' and replaces each ' with '\''.
sq() {
  local s="$1"
  local rep="'\\''"
  printf "'%s'" "${s//\'/$rep}"
}

validate_positive_numeric() {
  local name="$1"
  local val="$2"
  if [[ ! "$val" =~ ^[0-9]+(\.[0-9]+)?$ || ! "$val" =~ [1-9] ]]; then
    echo "ERROR: invalid ${name} (must be positive numeric): ${val}" >&2
    exit 2
  fi
}

validate_memory() {
  local val="$1"
  if [[ ! "$val" =~ ^[0-9]+[kmgKMG]?$ || ! "$val" =~ [1-9] ]]; then
    echo "ERROR: invalid --memory (must match ^[0-9]+[kmgKMG]?$ and be > 0): ${val}" >&2
    exit 2
  fi
}

validate_positive_int() {
  local name="$1"
  local val="$2"
  if [[ ! "$val" =~ ^[0-9]+$ || ! "$val" =~ [1-9] ]]; then
    echo "ERROR: invalid ${name} (must be positive integer): ${val}" >&2
    exit 2
  fi
}

validate_image() {
  local val="$1"
  if [[ -z "$val" || "$val" == -* || ! "$val" =~ ^[A-Za-z0-9._/:@-]+$ ]]; then
    echo "ERROR: invalid --image (must match ^[A-Za-z0-9._/:@-]+$ and not start with '-'): ${val}" >&2
    exit 2
  fi
}

validate_host() {
  local val="$1"
  if [[ -z "$val" || "$val" == -* || ! "$val" =~ ^[A-Za-z0-9._@-]+$ ]]; then
    echo "ERROR: invalid --host (must match ^[A-Za-z0-9._@-]+$ and not start with '-'): ${val}" >&2
    exit 2
  fi
}

normalize_and_validate_relpath() {
  local name="$1"
  local val="$2"
  if [[ -z "$val" ]]; then
    echo "ERROR: ${name} must not be empty" >&2
    exit 2
  fi
  if [[ "$val" == *$'\n'* || "$val" == *$'\r'* ]]; then
    echo "ERROR: ${name} must not contain newlines" >&2
    exit 2
  fi
  if [[ "$val" == /* ]]; then
    echo "ERROR: ${name} must be a relative path, got: ${val}" >&2
    exit 2
  fi
  python3 - "$name" "$val" <<'PY'
import sys

name = sys.argv[1]
val = sys.argv[2]
if "\x00" in val or "\n" in val or "\r" in val:
    print(f"ERROR: {name} must not contain NUL or newlines", file=sys.stderr)
    sys.exit(2)
if val.startswith("/"):
    print(f"ERROR: {name} must be a relative path, got: {val}", file=sys.stderr)
    sys.exit(2)
parts = []
for part in val.split("/"):
    if part == "" or part == ".":
        continue
    if part == "..":
        print(f"ERROR: {name} must not contain '..' traversal, got: {val}", file=sys.stderr)
        sys.exit(2)
    parts.append(part)
if not parts:
    print(f"ERROR: {name} must refer to a path strictly inside the staging dir, got: {val}", file=sys.stderr)
    sys.exit(2)
print("/".join(parts))
PY
}

LOCKED_IMAGE_TAG=""
LOCKED_IMAGE_ID=""
load_lockfile() {
  if [[ ! -f "$LOCK_FILE" ]]; then
    echo "ERROR: image lockfile missing: ${LOCK_FILE}" >&2
    exit 1
  fi
  local parsed
  if ! parsed="$(python3 - "$LOCK_FILE" <<'PY'
import json
import re
import sys

path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
except Exception as exc:
    print(f"ERROR: failed to parse image lockfile {path}: {exc}", file=sys.stderr)
    sys.exit(1)
if not isinstance(data, dict):
    print(f"ERROR: image lockfile must be a JSON object: {path}", file=sys.stderr)
    sys.exit(1)
tag = data.get("image_tag")
img_id = data.get("image_id_sha256")
if not isinstance(tag, str) or not tag or tag.startswith("-") or not re.fullmatch(r"[A-Za-z0-9._/:@-]+", tag):
    print(f"ERROR: invalid or missing image_tag in lockfile: {path}", file=sys.stderr)
    sys.exit(1)
if not isinstance(img_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", img_id):
    print(f"ERROR: invalid or missing image_id_sha256 in lockfile: {path}", file=sys.stderr)
    sys.exit(1)
print(tag)
print(img_id)
PY
)"; then
    exit 1
  fi
  LOCKED_IMAGE_TAG="$(printf '%s\n' "$parsed" | sed -n '1p')"
  LOCKED_IMAGE_ID="$(printf '%s\n' "$parsed" | sed -n '2p')"
  if [[ -z "$LOCKED_IMAGE_TAG" || -z "$LOCKED_IMAGE_ID" ]]; then
    echo "ERROR: lockfile did not yield image_tag and image_id_sha256" >&2
    exit 1
  fi
}

RESOLVED_IMAGE_ID=""
IS_LOCKED="false"
resolve_and_verify_remote_image() {
  local inspect_cmd inspect_out inspect_rc
  inspect_cmd="docker image inspect --format '{{.Id}}' $(sq "$IMAGE")"
  set +e
  inspect_out="$(ssh "${SSH_OPTS[@]}" -- "$HOST" "$inspect_cmd")"
  inspect_rc=$?
  set -e
  if [[ "$inspect_rc" -ne 0 ]]; then
    echo "ERROR: remote image inspect failed for '${IMAGE}' (exit ${inspect_rc}); image missing or unreachable" >&2
    exit 1
  fi
  if [[ ! "$inspect_out" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "ERROR: remote image inspect returned invalid image ID for '${IMAGE}': ${inspect_out}" >&2
    exit 1
  fi
  RESOLVED_IMAGE_ID="$inspect_out"

  if [[ "$ALLOW_UNLOCKED_IMAGE" -eq 1 ]]; then
    IS_LOCKED="false"
    echo "WARNING: unlocked image override active (requested=${IMAGE}, resolved=${RESOLVED_IMAGE_ID}, locked=${LOCKED_IMAGE_ID})" >&2
  else
    if [[ "$RESOLVED_IMAGE_ID" != "$LOCKED_IMAGE_ID" ]]; then
      echo "ERROR: remote image ID mismatch for '${IMAGE}' (resolved=${RESOLVED_IMAGE_ID}, locked=${LOCKED_IMAGE_ID}); pass --allow-unlocked-image for developer overrides" >&2
      exit 1
    fi
    IS_LOCKED="true"
  fi

  if [[ "$SMOKE_MODE" -eq 1 || "$PRINT_ID" == "1" ]]; then
    echo "[sw-builder] locked=${IS_LOCKED} image_id=${RESOLVED_IMAGE_ID}" >&2
  fi
}

build_remote_pull_cmd() {
  local stage="$1"
  local relpath="$2"
  local q_relpath
  q_relpath="$(sq "$relpath")"
  local comp_list=""
  local old_ifs="$IFS"
  IFS='/'
  local parts=()
  read -r -a parts <<< "$relpath"
  IFS="$old_ifs"
  local part
  for part in "${parts[@]}"; do
    if [[ -n "$comp_list" ]]; then
      comp_list+=" "
    fi
    comp_list+="$(sq "$part")"
  done

  cat <<EOF
stage=$(sq "$stage")
if [ ! -d "\$stage" ] || [ -L "\$stage" ]; then
  echo "ERROR: remote staging directory missing or is a symlink" >&2
  exit 11
fi
if realpath -e -- "\$stage" >/dev/null 2>&1; then
  stage_real="\$(realpath -e -- "\$stage")"
else
  stage_real="\$(readlink -f -- "\$stage")"
fi
cur="\$stage"
for comp in ${comp_list}; do
  cur="\${cur}/\${comp}"
  if [ -L "\$cur" ]; then
    printf 'ERROR: symlink detected in remote output path: %s\n' ${q_relpath} >&2
    exit 11
  fi
done
if [ ! -e "\$cur" ]; then
  printf 'ERROR: requested output path does not exist on remote: %s\n' ${q_relpath} >&2
  exit 10
fi
if realpath -e -- "\$cur" >/dev/null 2>&1; then
  pull_real="\$(realpath -e -- "\$cur")"
else
  pull_real="\$(readlink -f -- "\$cur")"
fi
case "\$pull_real" in
  "\${stage_real}/"*) ;;
  *)
    printf 'ERROR: remote output path escapes staging directory: %s\n' ${q_relpath} >&2
    exit 12
    ;;
esac
tar_noderef=""
if tar --help 2>&1 | grep -q -- '--no-dereference'; then
  tar_noderef="--no-dereference"
fi
if [ -d "\$cur" ]; then
  tar -C "\$cur" \$tar_noderef -cf - -- .
elif [ -f "\$cur" ]; then
  parent="\$(dirname -- "\$cur")"
  base="\$(basename -- "\$cur")"
  tar -C "\$parent" \$tar_noderef -cf - -- "\$base"
else
  printf 'ERROR: requested output path is not a regular file or directory: %s\n' ${q_relpath} >&2
  exit 13
fi
EOF
}

validate_and_extract_tar() {
  local tar_path="$1"
  local pull_dir="$2"
  local relpath="$3"
  python3 - "$tar_path" "$pull_dir" "$relpath" <<'PY'
import os
import posixpath
import shutil
import sys
import tarfile
from pathlib import Path

tar_path = Path(sys.argv[1])
pull_dir_raw = Path(sys.argv[2])
relpath = sys.argv[3]

if pull_dir_raw.is_symlink():
    print(f"ERROR: local pull directory must not be a symlink: {pull_dir_raw}", file=sys.stderr)
    sys.exit(1)

if pull_dir_raw.exists() and not pull_dir_raw.is_dir():
    print(f"ERROR: local pull destination exists and is not a directory: {pull_dir_raw}", file=sys.stderr)
    sys.exit(1)

pull_root = pull_dir_raw.resolve()
pull_root_str = str(pull_root)

def check_no_symlink_components(rel_parts: list[str]) -> None:
    cur = pull_root
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink():
            print(f"ERROR: refusing to extract through local symlink: {cur}", file=sys.stderr)
            sys.exit(1)

try:
    tf = tarfile.open(tar_path, mode="r:")
except Exception as exc:
    print(f"ERROR: failed to read pulled tar archive for '{relpath}': {exc}", file=sys.stderr)
    sys.exit(1)

with tf:
    members = tf.getmembers()
    if not members:
        print(f"ERROR: pulled tar archive is empty for '{relpath}'", file=sys.stderr)
        sys.exit(1)

    validated: list[tuple[tarfile.TarInfo, list[str]]] = []
    for m in members:
        name = m.name
        if not name or "\x00" in name:
            print(f"ERROR: invalid empty/NUL tar member name: {name!r}", file=sys.stderr)
            sys.exit(1)
        if m.issym():
            print(f"ERROR: refusing symlink tar member: {name!r}", file=sys.stderr)
            sys.exit(1)
        if m.islnk():
            print(f"ERROR: refusing hardlink tar member: {name!r}", file=sys.stderr)
            sys.exit(1)
        if m.isdev() or m.ischr() or m.isblk():
            print(f"ERROR: refusing device node tar member: {name!r}", file=sys.stderr)
            sys.exit(1)
        if m.isfifo():
            print(f"ERROR: refusing FIFO tar member: {name!r}", file=sys.stderr)
            sys.exit(1)
        if not (m.isfile() or m.isdir()):
            print(f"ERROR: refusing unsupported tar member type for: {name!r}", file=sys.stderr)
            sys.exit(1)
        if name.startswith("/") or posixpath.isabs(name):
            print(f"ERROR: refusing absolute tar member path: {name!r}", file=sys.stderr)
            sys.exit(1)

        parts: list[str] = []
        for part in name.split("/"):
            if part == "" or part == ".":
                continue
            if part == "..":
                print(f"ERROR: refusing parent-traversal tar member path: {name!r}", file=sys.stderr)
                sys.exit(1)
            parts.append(part)

        if not parts:
            if not m.isdir():
                print(f"ERROR: refusing empty non-directory tar member path: {name!r}", file=sys.stderr)
                sys.exit(1)
            continue

        dest = (pull_root / Path(*parts)).resolve()
        if os.path.commonpath([pull_root_str, str(dest)]) != pull_root_str or dest == pull_root:
            print(f"ERROR: tar member escapes pull directory: {name!r}", file=sys.stderr)
            sys.exit(1)

        if pull_root.exists():
            check_no_symlink_components(parts)

        validated.append((m, parts))

    pull_root.mkdir(parents=True, exist_ok=True)
    dir_modes: list[tuple[Path, int]] = []
    for m, parts in validated:
        check_no_symlink_components(parts)
        dest = pull_root / Path(*parts)
        if m.isdir():
            dest.mkdir(parents=True, exist_ok=True)
            os.chmod(dest, 0o700)
            dir_modes.append((dest, (m.mode & 0o777) or 0o755))
        elif m.isfile():
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_symlink():
                print(f"ERROR: refusing to overwrite local symlink: {dest}", file=sys.stderr)
                sys.exit(1)
            src = tf.extractfile(m)
            if src is None:
                print(f"ERROR: failed to extract regular file member: {m.name!r}", file=sys.stderr)
                sys.exit(1)
            with src, open(dest, "wb") as out_fh:
                shutil.copyfileobj(src, out_fh)
            os.chmod(dest, m.mode & 0o777)

    for dpath, mode in sorted(dir_modes, key=lambda item: len(item[0].parts), reverse=True):
        os.chmod(dpath, mode)
PY
}

require_value() {
  local opt="$1"
  local remaining="$2"
  if [[ "$remaining" -lt 2 ]]; then
    echo "ERROR: missing value after ${opt}" >&2
    exit 2
  fi
}

if [[ $# -eq 0 ]]; then
  usage >&2
  exit 2
fi

WORKDIR=""
PULL_DIR=""
PULL_SUBPATH="out"
PULL_SUBPATH_SET=0
SMOKE_MODE=0
ALLOW_UNLOCKED_IMAGE=0
PRINT_LOCKED_ID=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workdir)
      require_value "$1" "$#"
      WORKDIR="$2"
      shift 2
      ;;
    --pull-dir)
      require_value "$1" "$#"
      PULL_DIR="$2"
      shift 2
      ;;
    --pull-subpath)
      require_value "$1" "$#"
      PULL_SUBPATH="$2"
      PULL_SUBPATH_SET=1
      shift 2
      ;;
    --image)
      require_value "$1" "$#"
      IMAGE="$2"
      IMAGE_EXPLICIT=1
      shift 2
      ;;
    --allow-unlocked-image)
      ALLOW_UNLOCKED_IMAGE=1
      shift
      ;;
    --print-locked-id)
      PRINT_LOCKED_ID=1
      shift
      ;;
    --host)
      require_value "$1" "$#"
      HOST="$2"
      shift 2
      ;;
    --cpus)
      require_value "$1" "$#"
      CPUS="$2"
      shift 2
      ;;
    --memory)
      require_value "$1" "$#"
      MEM="$2"
      shift 2
      ;;
    --pids-limit)
      require_value "$1" "$#"
      PIDS_LIMIT="$2"
      shift 2
      ;;
    --smoke)
      SMOKE_MODE=1
      shift
      ;;
    --)
      shift
      break
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# Always load and validate the image lockfile before any SSH or execution.
load_lockfile

if [[ "$PRINT_LOCKED_ID" -eq 1 ]]; then
  if [[ "$SMOKE_MODE" -eq 1 || -n "$WORKDIR" || -n "$PULL_DIR" || $# -ne 0 ]]; then
    echo "ERROR: --print-locked-id cannot be combined with execution options or arguments" >&2
    exit 2
  fi
  echo "$LOCKED_IMAGE_ID"
  exit 0
fi

if [[ "$IMAGE_EXPLICIT" -eq 0 ]]; then
  IMAGE="$LOCKED_IMAGE_TAG"
fi

# Validate all overrides and paths before invoking SSH.
if [[ -z "$HOST" ]]; then
  echo "ERROR: remote host not set; pass --host or export CG_SW_BUILDER_HOST/CG_SOLVER_HOST" >&2
  exit 2
fi
validate_image "$IMAGE"
if [[ "$ALLOW_UNLOCKED_IMAGE" -eq 0 && "$IMAGE" != "$LOCKED_IMAGE_TAG" && "$IMAGE" != "$LOCKED_IMAGE_ID" ]]; then
  echo "ERROR: custom image ref '${IMAGE}' rejected in locked mode; pass --allow-unlocked-image for developer overrides" >&2
  exit 1
fi
validate_host "$HOST"
validate_positive_numeric "--cpus" "$CPUS"
validate_memory "$MEM"
validate_positive_int "--pids-limit" "$PIDS_LIMIT"

if [[ "$PULL_SUBPATH_SET" -eq 1 || -n "$PULL_DIR" ]]; then
  PULL_SUBPATH="$(normalize_and_validate_relpath "--pull-subpath" "$PULL_SUBPATH")"
fi

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  if [[ $# -ne 0 ]]; then
    echo "ERROR: unexpected arguments after --smoke" >&2
    exit 2
  fi
  if [[ -n "$WORKDIR" || -n "$PULL_DIR" ]]; then
    echo "ERROR: --smoke cannot be combined with --workdir or --pull-dir" >&2
    exit 2
  fi
else
  if [[ $# -eq 0 ]]; then
    echo "ERROR: missing command after --" >&2
    exit 2
  fi
  if [[ -n "$PULL_DIR" && -z "$WORKDIR" ]]; then
    echo "ERROR: --pull-dir requires --workdir" >&2
    exit 2
  fi
  if [[ -n "$WORKDIR" && "$WORKDIR" != /* ]]; then
    WORKDIR="$(normalize_and_validate_relpath "--workdir" "$WORKDIR")"
  fi
fi

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=5)
DOCKER_LIMITS="--cpus=$(sq "$CPUS") --memory=$(sq "$MEM") --pids-limit=$(sq "$PIDS_LIMIT")"

# Resolve and verify immutable remote Docker image ID before running or staging.
resolve_and_verify_remote_image

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  REMOTE_CMD="docker run --rm ${DOCKER_LIMITS} -u \"\$(id -u):\$(id -g)\" -e HOME=/tmp $(sq "$RESOLVED_IMAGE_ID") '/usr/local/bin/sw_builder_smoke_test.sh'"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" "$REMOTE_CMD"
fi

QUOTED_CMD=""
for arg in "$@"; do
  if [[ -n "$QUOTED_CMD" ]]; then
    QUOTED_CMD+=" "
  fi
  QUOTED_CMD+="$(sq "$arg")"
done

if [[ -z "$WORKDIR" ]]; then
  REMOTE_CMD="docker run --rm ${DOCKER_LIMITS} -u \"\$(id -u):\$(id -g)\" -e HOME=/tmp $(sq "$RESOLVED_IMAGE_ID") ${QUOTED_CMD}"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" "$REMOTE_CMD"
fi

if [[ ! -d "$WORKDIR" ]]; then
  echo "ERROR: workdir not found: ${WORKDIR}" >&2
  exit 2
fi

REMOTE_STAGE=""
LOCAL_TMP_TAR=""
cleanup() {
  if [[ -n "$LOCAL_TMP_TAR" ]]; then
    rm -f -- "$LOCAL_TMP_TAR" >/dev/null 2>&1 || true
  fi
  if [[ -n "$REMOTE_STAGE" ]]; then
    ssh "${SSH_OPTS[@]}" -- "$HOST" "rm -rf -- $(sq "$REMOTE_STAGE")" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

REMOTE_STAGE="$(ssh "${SSH_OPTS[@]}" -- "$HOST" 'mktemp -d /tmp/swbuild-work.XXXXXX')"
if [[ ! "$REMOTE_STAGE" =~ ^/tmp/swbuild-work\.[A-Za-z0-9._-]+$ ]]; then
  echo "ERROR: remote mktemp returned unexpected staging path: ${REMOTE_STAGE}" >&2
  REMOTE_STAGE=""
  exit 1
fi

TAR_EXTRA=()
if tar --help 2>&1 | grep -q -- '--no-xattrs'; then
  TAR_EXTRA+=(--no-xattrs)
fi
if [[ -n "$PULL_DIR" || "$PULL_SUBPATH_SET" -eq 1 || "$PULL_SUBPATH" == "out" ]]; then
  TAR_EXTRA+=(--exclude="./${PULL_SUBPATH}" --exclude="${PULL_SUBPATH}")
fi

COPYFILE_DISABLE=1 tar -C "$WORKDIR" "${TAR_EXTRA[@]}" -cf - . \
  | ssh "${SSH_OPTS[@]}" -- "$HOST" "tar -C $(sq "$REMOTE_STAGE") -xf -"

REMOTE_MOUNT="${REMOTE_STAGE}:/work"
set +e
ssh "${SSH_OPTS[@]}" -- "$HOST" \
  "docker run --rm ${DOCKER_LIMITS} -u \"\$(id -u):\$(id -g)\" -e HOME=/tmp -v $(sq "$REMOTE_MOUNT") -w /work $(sq "$RESOLVED_IMAGE_ID") ${QUOTED_CMD}"
CMD_RC=$?
set -e

if [[ -n "$PULL_DIR" ]]; then
  PULL_CMD="$(build_remote_pull_cmd "$REMOTE_STAGE" "$PULL_SUBPATH")"
  LOCAL_TMP_TAR="$(mktemp "${TMPDIR:-/tmp}/swbuild-pull.XXXXXX")"
  set +e
  ssh "${SSH_OPTS[@]}" -- "$HOST" "$PULL_CMD" >"$LOCAL_TMP_TAR"
  PULL_RC=$?
  set -e

  if [[ "$PULL_RC" -ne 0 ]]; then
    rm -f -- "$LOCAL_TMP_TAR"
    LOCAL_TMP_TAR=""
    if [[ "$CMD_RC" -eq 0 ]]; then
      CMD_RC=1
    fi
  else
    set +e
    validate_and_extract_tar "$LOCAL_TMP_TAR" "$PULL_DIR" "$PULL_SUBPATH"
    EXTRACT_RC=$?
    set -e
    rm -f -- "$LOCAL_TMP_TAR"
    LOCAL_TMP_TAR=""
    if [[ "$EXTRACT_RC" -ne 0 && "$CMD_RC" -eq 0 ]]; then
      CMD_RC=1
    fi
  fi
fi

exit "$CMD_RC"
