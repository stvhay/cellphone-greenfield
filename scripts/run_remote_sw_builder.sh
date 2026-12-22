#!/usr/bin/env bash
# Ephemeral SSH Docker runner for headless cellphone-sw-builder on a remote x86_64 Docker host (M1, ADR 0005).
# Zero daemon, zero web UI, zero reverse proxy, zero exposed ports, zero leaked host paths.
set -euo pipefail

DEFAULT_IMAGE="cellphone-sw-builder:v0.1.0"
IMAGE="${CG_SW_BUILDER_IMAGE:-$DEFAULT_IMAGE}"
HOST="${CG_SW_BUILDER_HOST:-${CG_SOLVER_HOST:-}}"
CPUS="${CG_SW_BUILDER_CPUS:-8}"
MEM="${CG_SW_BUILDER_MEM:-16g}"
PIDS_LIMIT="${CG_SW_BUILDER_PIDS_LIMIT:-1024}"

usage() {
  cat <<'EOF'
Usage:
  scripts/run_remote_sw_builder.sh [options] --smoke
  scripts/run_remote_sw_builder.sh [options] --workdir <local_dir> [--pull-dir <local_out_dir>] [--pull-subpath <rel_path>] -- <command...>
  scripts/run_remote_sw_builder.sh [options] -- <command...>

Options:
  --workdir <dir>         Local directory staged to /work inside the ephemeral container
  --pull-dir <dir>        Local destination directory to copy outputs back into (fails if missing on remote)
  --pull-subpath <rel>    Safe relative path inside /work to pull back (default: out)
  --image <ref>           Container image reference (default: cellphone-sw-builder:v0.1.0)
  --host <ssh_host>       SSH target host (default: $CG_SW_BUILDER_HOST or $CG_SOLVER_HOST)
  --cpus <num>            Positive numeric Docker --cpus limit (default: 8)
  --memory <limit>        Positive Docker --memory limit matching ^[0-9]+[kmgKMG]?$ (default: 16g)
  --pids-limit <int>      Positive integer Docker --pids-limit (default: 1024)
  --smoke                 Run /usr/local/bin/sw_builder_smoke_test.sh on remote host
  -h, --help              Show this help text

Environment overrides:
  CG_SW_BUILDER_IMAGE       (default: cellphone-sw-builder:v0.1.0)
  CG_SW_BUILDER_HOST        (required unless --host or CG_SOLVER_HOST is set)
  CG_SOLVER_HOST            (fallback if CG_SW_BUILDER_HOST and --host are unset)
  CG_SW_BUILDER_CPUS        (default: 8)
  CG_SW_BUILDER_MEM         (default: 16g)
  CG_SW_BUILDER_PIDS_LIMIT  (default: 1024)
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

validate_safe_relpath() {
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
  if [[ "$val" == ".." || "$val" == ../* || "$val" == */.. || "$val" == */../* ]]; then
    echo "ERROR: ${name} must not contain '..' traversal, got: ${val}" >&2
    exit 2
  fi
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
      shift 2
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

# Validate all overrides and paths before invoking SSH.
if [[ -z "$HOST" ]]; then
  echo "ERROR: remote host not set; pass --host or export CG_SW_BUILDER_HOST/CG_SOLVER_HOST" >&2
  exit 2
fi
validate_image "$IMAGE"
validate_host "$HOST"
validate_positive_numeric "--cpus" "$CPUS"
validate_memory "$MEM"
validate_positive_int "--pids-limit" "$PIDS_LIMIT"

if [[ "$PULL_SUBPATH_SET" -eq 1 || -n "$PULL_DIR" ]]; then
  validate_safe_relpath "--pull-subpath" "$PULL_SUBPATH"
fi

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=5)

DOCKER_LIMITS="--cpus=$(sq "$CPUS") --memory=$(sq "$MEM") --pids-limit=$(sq "$PIDS_LIMIT")"

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  if [[ $# -ne 0 ]]; then
    echo "ERROR: unexpected arguments after --smoke" >&2
    exit 2
  fi
  if [[ -n "$WORKDIR" || -n "$PULL_DIR" ]]; then
    echo "ERROR: --smoke cannot be combined with --workdir or --pull-dir" >&2
    exit 2
  fi
  REMOTE_CMD="docker run --rm ${DOCKER_LIMITS} -u \"\$(id -u):\$(id -g)\" -e HOME=/tmp $(sq "$IMAGE") '/usr/local/bin/sw_builder_smoke_test.sh'"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" "$REMOTE_CMD"
fi

if [[ $# -eq 0 ]]; then
  echo "ERROR: missing command after --" >&2
  exit 2
fi

if [[ -n "$PULL_DIR" && -z "$WORKDIR" ]]; then
  echo "ERROR: --pull-dir requires --workdir" >&2
  exit 2
fi

# Reject traversal in relative --workdir paths while permitting absolute local paths.
if [[ -n "$WORKDIR" && "$WORKDIR" != /* ]]; then
  validate_safe_relpath "--workdir" "$WORKDIR"
fi

QUOTED_CMD=""
for arg in "$@"; do
  if [[ -n "$QUOTED_CMD" ]]; then
    QUOTED_CMD+=" "
  fi
  QUOTED_CMD+="$(sq "$arg")"
done

if [[ -z "$WORKDIR" ]]; then
  REMOTE_CMD="docker run --rm ${DOCKER_LIMITS} -u \"\$(id -u):\$(id -g)\" -e HOME=/tmp $(sq "$IMAGE") ${QUOTED_CMD}"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" "$REMOTE_CMD"
fi

if [[ ! -d "$WORKDIR" ]]; then
  echo "ERROR: workdir not found: ${WORKDIR}" >&2
  exit 2
fi

REMOTE_STAGE="$(ssh "${SSH_OPTS[@]}" -- "$HOST" 'mktemp -d /tmp/swbuild-work.XXXXXX')"
if [[ ! "$REMOTE_STAGE" =~ ^/tmp/swbuild-work\.[A-Za-z0-9._-]+$ ]]; then
  echo "ERROR: remote mktemp returned unexpected staging path: ${REMOTE_STAGE}" >&2
  exit 1
fi

cleanup() {
  ssh "${SSH_OPTS[@]}" -- "$HOST" "rm -rf -- $(sq "$REMOTE_STAGE")" >/dev/null 2>&1 || true
}
trap cleanup EXIT

TAR_EXTRA=()
if tar --help 2>&1 | grep -q -- '--no-xattrs'; then
  TAR_EXTRA+=(--no-xattrs)
fi
if [[ "$PULL_SUBPATH" == "out" ]]; then
  TAR_EXTRA+=(--exclude='./out' --exclude='out')
fi

COPYFILE_DISABLE=1 tar -C "$WORKDIR" "${TAR_EXTRA[@]}" -cf - . \
  | ssh "${SSH_OPTS[@]}" -- "$HOST" "tar -C $(sq "$REMOTE_STAGE") -xf -"

REMOTE_MOUNT="${REMOTE_STAGE}:/work"
set +e
ssh "${SSH_OPTS[@]}" -- "$HOST" \
  "docker run --rm ${DOCKER_LIMITS} -u \"\$(id -u):\$(id -g)\" -e HOME=/tmp -v $(sq "$REMOTE_MOUNT") -w /work $(sq "$IMAGE") ${QUOTED_CMD}"
CMD_RC=$?
set -e

if [[ -n "$PULL_DIR" ]]; then
  REMOTE_PULL="${REMOTE_STAGE}/${PULL_SUBPATH}"
  PULL_CHECK_CMD="if [ -d $(sq "$REMOTE_PULL") ]; then echo dir; elif [ -f $(sq "$REMOTE_PULL") ]; then echo file; else echo missing; fi"
  set +e
  PULL_TYPE="$(ssh "${SSH_OPTS[@]}" -- "$HOST" "$PULL_CHECK_CMD")"
  PULL_CHECK_RC=$?
  set -e

  if [[ "$PULL_CHECK_RC" -ne 0 ]]; then
    echo "ERROR: failed to inspect requested remote output path: ${PULL_SUBPATH}" >&2
    if [[ "$CMD_RC" -eq 0 ]]; then
      CMD_RC=1
    fi
  elif [[ "$PULL_TYPE" == "dir" ]]; then
    mkdir -p -- "$PULL_DIR"
    ssh "${SSH_OPTS[@]}" -- "$HOST" "tar -C $(sq "$REMOTE_PULL") -cf - ." | tar -C "$PULL_DIR" -xf -
  elif [[ "$PULL_TYPE" == "file" ]]; then
    mkdir -p -- "$PULL_DIR"
    REMOTE_PARENT="$(dirname -- "$REMOTE_PULL")"
    REMOTE_BASE="$(basename -- "$REMOTE_PULL")"
    ssh "${SSH_OPTS[@]}" -- "$HOST" "tar -C $(sq "$REMOTE_PARENT") -cf - $(sq "$REMOTE_BASE")" | tar -C "$PULL_DIR" -xf -
  else
    echo "ERROR: requested output path does not exist on remote: ${PULL_SUBPATH}" >&2
    if [[ "$CMD_RC" -eq 0 ]]; then
      CMD_RC=1
    fi
  fi
fi

exit "$CMD_RC"
