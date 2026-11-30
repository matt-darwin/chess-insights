#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

WORKERS="${1:-11}"
# Env file to use, e.g. ENV_FILE=.env.cloud ./run-worker.sh 4 (default: .env)
ENV_FILE="${ENV_FILE:-.env}"

echo "Building worker image..."
docker compose --env-file "$ENV_FILE" --profile worker build worker

echo "Running worker with ANALYSIS_WORKERS=${WORKERS}..."
docker compose --env-file "$ENV_FILE" --profile worker run --rm -e ANALYSIS_WORKERS="${WORKERS}" worker
