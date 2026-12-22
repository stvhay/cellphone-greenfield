#!/usr/bin/env bash
# Ephemeral SSH Docker runner for remote x86_64 solvers (ADR 0005).
# Zero daemon, zero web UI, zero reverse proxy, zero auto-updater exposure.
set -euo pipefail

IMAGE="${CG_SOLVER_IMAGE:-cellphone-solvers:v0.1.0}"
HOST="${CG_SOLVER_HOST:-}"
CPUS="${CG_SOLVER_CPUS:-16}"
MEM="${CG_SOLVER_MEM:-64g}"

usage() {
  cat <<'EOF'
Usage:
  scripts/run_remote_solver.sh [--host <ssh_host>] --smoke
  scripts/run_remote_solver.sh [--host <ssh_host>] [--workdir <local_dir>] -- <command...>

Options:
  --host <ssh_host>   SSH target host (default: $CG_SOLVER_HOST)
  --workdir <dir>     Local directory staged to /work inside the ephemeral container
  --smoke             Run built-in solver container smoke test
  -h, --help          Show this help text

Environment overrides:
  CG_SOLVER_IMAGE  (default: cellphone-solvers:v0.1.0)
  CG_SOLVER_HOST   (required unless --host is passed)
  CG_SOLVER_CPUS   (default: 16)
  CG_SOLVER_MEM    (default: 64g)
EOF
}

if [[ $# -eq 0 ]]; then
  usage >&2
  exit 2
fi

WORKDIR=""
SMOKE_MODE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host)
      if [[ $# -lt 2 ]]; then
        echo "ERROR: missing value after --host" >&2
        exit 2
      fi
      HOST="$2"
      shift 2
      ;;
    --workdir)
      if [[ $# -lt 2 ]]; then
        echo "ERROR: missing path after --workdir" >&2
        exit 2
      fi
      WORKDIR="$2"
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
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# POSIX single-quote escaping: wraps in '...' and replaces each ' with '\''.
sq() {
  local s="$1"
  local rep="'\\''"
  printf "'%s'" "${s//\'/$rep}"
}

validate_cpus() {
  local val="$1"
  if [[ ! "$val" =~ ^[0-9]+(\.[0-9]+)?$ || ! "$val" =~ [1-9] ]]; then
    echo "ERROR: invalid --cpus (must be positive numeric): ${val}" >&2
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

validate_image() {
  local val="$1"
  if [[ -z "$val" || "$val" == -* || ! "$val" =~ ^[A-Za-z0-9._/:@-]+$ ]]; then
    echo "ERROR: invalid --image (must match ^[A-Za-z0-9._/:@-]+$ and not start with '-'): ${val}" >&2
    exit 2
  fi
}

if [[ -z "$HOST" ]]; then
  echo "ERROR: remote host not set; pass --host or export CG_SOLVER_HOST" >&2
  exit 2
fi

if [[ "$HOST" == -* || ! "$HOST" =~ ^[A-Za-z0-9._@-]+$ ]]; then
  echo "ERROR: invalid --host (must match ^[A-Za-z0-9._@-]+$ and not start with '-'): ${HOST}" >&2
  exit 2
fi

validate_image "$IMAGE"
validate_cpus "$CPUS"
validate_memory "$MEM"

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=5)
DOCKER_LIMITS="--cpus=$(sq "$CPUS") --memory=$(sq "$MEM")"

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  if [[ $# -ne 0 ]]; then
    echo "ERROR: unexpected arguments after --smoke" >&2
    exit 2
  fi
  REMOTE_CMD="docker run --rm ${DOCKER_LIMITS} $(sq "$IMAGE") '/usr/local/bin/smoke_test.sh'"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" "$REMOTE_CMD"
fi

if [[ $# -eq 0 ]]; then
  echo "ERROR: missing command after --" >&2
  exit 2
fi

QUOTED_CMD=""
for arg in "$@"; do
  if [[ -n "$QUOTED_CMD" ]]; then
    QUOTED_CMD+=" "
  fi
  QUOTED_CMD+="$(sq "$arg")"
done

if [[ -z "$WORKDIR" ]]; then
  REMOTE_CMD="docker run --rm ${DOCKER_LIMITS} $(sq "$IMAGE") ${QUOTED_CMD}"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" "$REMOTE_CMD"
fi

if [[ ! -d "$WORKDIR" ]]; then
  echo "ERROR: workdir not found: $WORKDIR" >&2
  exit 2
fi

REMOTE_STAGE="/tmp/cg-run-$(date +%s)-$$"
REMOTE_MOUNT="${REMOTE_STAGE}:/work"
cleanup() {
  ssh "${SSH_OPTS[@]}" -- "$HOST" "rm -rf -- $(sq "$REMOTE_STAGE")" >/dev/null 2>&1 || true
}
trap cleanup EXIT

tar -C "$WORKDIR" -cf - . | ssh "${SSH_OPTS[@]}" -- "$HOST" \
  "mkdir -p -- $(sq "$REMOTE_STAGE") && tar -C $(sq "$REMOTE_STAGE") -xf - && docker run --rm ${DOCKER_LIMITS} -v $(sq "$REMOTE_MOUNT") $(sq "$IMAGE") ${QUOTED_CMD}"
