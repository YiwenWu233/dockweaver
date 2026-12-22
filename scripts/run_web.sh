#!/usr/bin/env bash
# Launch the local DockWeaver Web UI (thin wrapper around `dweaver web`).
#
# Usage:
#   scripts/run_web.sh [--host 127.0.0.1] [--port 8000] [--out-root web_runs] [--no-browser]
#
# The offline demo browser works immediately. Running a new repository needs
# Docker, network access, and an LLM API key (scripts/env.sh reads it from
# .secrets/deepseek.key when present).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck disable=SC1091
source scripts/env.sh

if [ -x ".venv/bin/dweaver" ]; then
  exec .venv/bin/dweaver web "$@"
fi
exec dweaver web "$@"
