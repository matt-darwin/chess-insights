#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

WORKERS="${1:-11}"

echo "Building worker image..."
docker compose --profile worker build worker

echo "Running worker with ANALYSIS_WORKERS=${WORKERS}..."
docker compose --profile worker run --rm -e ANALYSIS_WORKERS="${WORKERS}" worker
