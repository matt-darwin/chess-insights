#!/usr/bin/env bash
# Start Colima with the settings the local SingleStore dev container needs on Apple Silicon.
#
#   ./scripts/colima-singlestore.sh                     # start / verify Colima
#   ./scripts/colima-singlestore.sh --with-singlestore  # ...and start SingleStore, wait until healthy
#   ./scripts/colima-singlestore.sh --check             # report only, change nothing
#   CPUS=6 MEMORY=12 ./scripts/colima-singlestore.sh    # override resources (GiB for MEMORY)
#   ./scripts/colima-singlestore.sh --yes               # don't ask before restarting Colima
#
# Why these settings:
#   - SingleStore only ships x86-64 images, so Colima needs fast x86 emulation: the macOS
#     Virtualization framework (--vm-type vz) with Rosetta (--vz-rosetta).
#   - Even with Rosetta, singlestoredb-dev images newer than 0.2.62 need x86-64-v3 (AVX2)
#     and crash, so .env must pin SINGLESTORE_IMAGE_TAG=0.2.62.
#   - SingleStore wants ~4 GiB on its own; Stockfish analysis needs more on top.
set -euo pipefail

CPUS="${CPUS:-8}"
MEMORY="${MEMORY:-8}"          # GiB
MIN_MEMORY=6                  # GiB: SingleStore (~4) + API/worker headroom
PROFILE="${COLIMA_PROFILE:-default}"
REQUIRED_TAG="0.2.62"

WITH_S2=false
CHECK_ONLY=false
ASSUME_YES=false
for arg in "$@"; do
  case "$arg" in
    --with-singlestore) WITH_S2=true ;;
    --check) CHECK_ONLY=true ;;
    --yes|-y) ASSUME_YES=true ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg (see --help)"; exit 2 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$HOME/.colima/$PROFILE/colima.yaml"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$*"; exit 1; }

yaml_value() {  # top-level key from colima.yaml
  [[ -f "$CONFIG" ]] && awk -F': *' -v k="$1" '$1 == k {print $2; exit}' "$CONFIG" | tr -d '"' || true
}

echo "==> Prerequisites"
[[ "$(uname -s)" == "Darwin" ]] || fail "This script is for macOS (Colima on Apple Silicon)."
[[ "$(uname -m)" == "arm64" ]] || fail "Rosetta emulation is only needed on Apple Silicon; on Intel just run Colima normally."
command -v colima >/dev/null || fail "Colima not found: brew install colima docker docker-compose"
command -v docker >/dev/null || fail "Docker CLI not found: brew install docker docker-compose"
ok "colima $(colima version 2>/dev/null | awk 'NR==1{print $3}'), docker $(docker --version | awk '{print $3}' | tr -d ',')"
if /usr/bin/pgrep -q oahd; then
  ok "Rosetta 2 is installed"
else
  fail "Rosetta 2 is not installed: softwareupdate --install-rosetta --agree-to-license"
fi
(( MEMORY >= MIN_MEMORY )) || warn "MEMORY=${MEMORY} GiB is low; SingleStore plus analysis wants at least ${MIN_MEMORY} GiB."

echo "==> Colima profile '$PROFILE'"
running=false
if colima status --profile "$PROFILE" >/dev/null 2>&1; then
  running=true
fi
vm_type="$(yaml_value vmType)"
rosetta="$(yaml_value rosetta)"
cur_cpu="$(yaml_value cpu)"
cur_mem="$(yaml_value memory)"

if [[ -f "$CONFIG" && -n "$vm_type" && "$vm_type" != "vz" ]]; then
  echo "  This profile uses vmType '$vm_type'. Rosetta needs 'vz', and the VM type can't be changed"
  echo "  in place: it requires 'colima delete', which removes all containers and Docker volumes"
  echo "  (including the chess_pgdata / chess_s2data databases). Back up first, then run:"
  echo "    colima delete --profile $PROFILE && $0"
  fail "Not changing the VM type automatically."
fi

needs_start=false
if $running; then
  reasons=()
  [[ "$rosetta" == "true" ]] || reasons+=("Rosetta is off")
  [[ -n "$cur_mem" ]] && (( ${cur_mem%.*} < MIN_MEMORY )) && reasons+=("memory ${cur_mem} GiB < ${MIN_MEMORY} GiB")
  if (( ${#reasons[@]} == 0 )); then
    ok "Running: vz + Rosetta, ${cur_cpu} CPUs, ${cur_mem} GiB (no restart needed)"
  else
    warn "Running, but $(IFS=', '; echo "${reasons[*]}")"
    if $CHECK_ONLY; then
      echo "  (--check: not restarting)"
    else
      if ! $ASSUME_YES; then
        read -r -p "  Restart Colima now? Running containers will stop (data in volumes is kept). [y/N] " reply
        [[ "$reply" =~ ^[Yy]$ ]] || fail "Aborted; Colima left unchanged."
      fi
      colima stop --profile "$PROFILE"
      needs_start=true
    fi
  fi
else
  if $CHECK_ONLY; then
    warn "Not running (--check: not starting)"
  else
    needs_start=true
  fi
fi

if $needs_start; then
  echo "==> Starting Colima (vz + Rosetta, ${CPUS} CPUs, ${MEMORY} GiB)"
  colima start --profile "$PROFILE" --arch aarch64 --vm-type vz --vz-rosetta \
    --cpu "$CPUS" --memory "$MEMORY"
  ok "Colima started"
fi

if ! $CHECK_ONLY || $running; then
  echo "==> x86-64 emulation"
  if arch_out="$(docker run --rm --platform linux/amd64 alpine:3.20 uname -m 2>/dev/null)" && [[ "$arch_out" == "x86_64" ]]; then
    ok "linux/amd64 containers run (via Rosetta)"
  else
    fail "Could not run a linux/amd64 container; check 'colima status' and 'docker context ls'."
  fi
fi

echo "==> Project settings"
if [[ -f "$REPO_ROOT/.env" ]] && grep -qE "^SINGLESTORE_IMAGE_TAG=${REQUIRED_TAG}\s*$" "$REPO_ROOT/.env"; then
  ok ".env pins SINGLESTORE_IMAGE_TAG=${REQUIRED_TAG}"
else
  warn "Add SINGLESTORE_IMAGE_TAG=${REQUIRED_TAG} to .env (newer singlestoredb-dev images crash under emulation)."
fi

if $WITH_S2 && ! $CHECK_ONLY; then
  echo "==> SingleStore container"
  cd "$REPO_ROOT"
  docker compose --profile singlestore up -d singlestore
  printf '  waiting for healthy'
  for _ in $(seq 1 60); do
    status="$(docker inspect chess_insights_s2 --format '{{.State.Health.Status}}' 2>/dev/null || echo missing)"
    [[ "$status" == "healthy" ]] && break
    printf '.'; sleep 5
  done
  echo
  [[ "$status" == "healthy" ]] || fail "SingleStore is '$status' after 5 minutes: docker logs chess_insights_s2"
  ok "SingleStore is healthy: SQL on localhost:3306, Studio at http://localhost:8080"
fi

echo "Done."
