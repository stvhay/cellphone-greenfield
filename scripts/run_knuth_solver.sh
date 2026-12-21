#!/usr/bin/env bash
# Ephemeral SSH Docker runner for knuth x86_64 solvers (ADR 0005).
# Zero daemon, zero web UI, zero Caddy proxy, zero Watchtower exposure.
set -euo pipefail

IMAGE="${CG_SOLVER_IMAGE:-cellphone-solvers:v0.1.0}"
HOST="${CG_SOLVER_HOST:-knuth}"
CPUS="${CG_SOLVER_CPUS:-16}"
MEM="${CG_SOLVER_MEM:-64g}"

usage() {
  cat <<'EOF'
Usage:
  scripts/run_knuth_solver.sh --smoke
  scripts/run_knuth_solver.sh [--workdir <local_dir>] [--pull-back <glob_or_relpath>] -- <command...>

Environment overrides:
  CG_SOLVER_IMAGE  (default: cellphone-solvers:v0.1.0)
  CG_SOLVER_HOST   (default: knuth)
  CG_SOLVER_CPUS   (default: 16)
  CG_SOLVER_MEM    (default: 64g)
EOF
}

if [[ $# -eq 0 ]]; then
  usage >&2
  exit 2
fi

if [[ "$1" == "--smoke" ]]; then
  exec ssh -o BatchMode=yes -o ConnectTimeout=5 "$HOST" \
    docker run --rm --cpus="$CPUS" --memory="$MEM" "$IMAGE" /usr/local/bin/smoke_test.sh
fi

WORKDIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --workdir)
      WORKDIR="${2:?missing path after --workdir}"
      shift 2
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

if [[ $# -eq 0 ]]; then
  echo "ERROR: missing command after --" >&2
  exit 2
fi

if [[ -z "$WORKDIR" ]]; then
  # Quote remote command arguments safely.
  QUOTED_CMD="$(printf '%q ' "$@")"
  exec ssh -o BatchMode=yes -o ConnectTimeout=5 "$HOST" \
    "docker run --rm --cpus=${CPUS} --memory=${MEM} ${IMAGE} ${QUOTED_CMD}"
fi

if [[ ! -d "$WORKDIR" ]]; then
  echo "ERROR: workdir not found: $WORKDIR" >&2
  exit 2
fi

REMOTE_STAGE="/tmp/cg-run-$(date +%s)-$$"
QUOTED_CMD="$(printf '%q ' "$@")"
cleanup() {
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$HOST" "rm -rf '$REMOTE_STAGE'" >/dev/null 2>&1 || true
}
trap cleanup EXIT

tar -C "$WORKDIR" -cf - . | ssh -o BatchMode=yes -o ConnectTimeout=5 "$HOST" \
  "mkdir -p '$REMOTE_STAGE' && tar -C '$REMOTE_STAGE' -xf - && docker run --rm --cpus=${CPUS} --memory=${MEM} -v '${REMOTE_STAGE}:/work' '${IMAGE}' ${QUOTED_CMD}"
