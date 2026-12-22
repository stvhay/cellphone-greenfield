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

if [[ -z "$HOST" ]]; then
  echo "ERROR: remote host not set; pass --host or export CG_SOLVER_HOST" >&2
  exit 2
fi

if [[ "$HOST" == -* || ! "$HOST" =~ ^[A-Za-z0-9._@-]+$ ]]; then
  echo "ERROR: invalid --host (must match ^[A-Za-z0-9._@-]+$ and not start with '-'): ${HOST}" >&2
  exit 2
fi

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=5)

if [[ "$SMOKE_MODE" -eq 1 ]]; then
  if [[ $# -ne 0 ]]; then
    echo "ERROR: unexpected arguments after --smoke" >&2
    exit 2
  fi
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" \
    docker run --rm --cpus="$CPUS" --memory="$MEM" "$IMAGE" /usr/local/bin/smoke_test.sh
fi

if [[ $# -eq 0 ]]; then
  echo "ERROR: missing command after --" >&2
  exit 2
fi

if [[ -z "$WORKDIR" ]]; then
  # Quote remote command arguments safely.
  QUOTED_CMD="$(printf '%q ' "$@")"
  exec ssh "${SSH_OPTS[@]}" -- "$HOST" \
    "docker run --rm --cpus=${CPUS} --memory=${MEM} ${IMAGE} ${QUOTED_CMD}"
fi

if [[ ! -d "$WORKDIR" ]]; then
  echo "ERROR: workdir not found: $WORKDIR" >&2
  exit 2
fi

REMOTE_STAGE="/tmp/cg-run-$(date +%s)-$$"
QUOTED_CMD="$(printf '%q ' "$@")"
cleanup() {
  ssh "${SSH_OPTS[@]}" -- "$HOST" "rm -rf '$REMOTE_STAGE'" >/dev/null 2>&1 || true
}
trap cleanup EXIT

tar -C "$WORKDIR" -cf - . | ssh "${SSH_OPTS[@]}" -- "$HOST" \
  "mkdir -p '$REMOTE_STAGE' && tar -C '$REMOTE_STAGE' -xf - && docker run --rm --cpus=${CPUS} --memory=${MEM} -v '${REMOTE_STAGE}:/work' '${IMAGE}' ${QUOTED_CMD}"
