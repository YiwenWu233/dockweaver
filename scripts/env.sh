#!/usr/bin/env bash
# Source this file before running experiments: `source scripts/env.sh`.
# It never stores a secret itself; it reads .secrets/deepseek.key if present.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="$ROOT/bin:$PATH"
# Keep buildx client state inside the workspace so builds work under restrictive
# file sandboxes and never depend on ~/.docker being writable.
if [ -z "${DOCKER_CONFIG:-}" ]; then
  export DOCKER_CONFIG="$ROOT/work/.docker"
fi
mkdir -p "$DOCKER_CONFIG" 2>/dev/null || true
if [ ! -e "$DOCKER_CONFIG/cli-plugins" ] && [ -d "${HOME:-}/.docker/cli-plugins" ]; then
  ln -s "${HOME}/.docker/cli-plugins" "$DOCKER_CONFIG/cli-plugins" 2>/dev/null || true
fi
if [ -f "$ROOT/.secrets/deepseek.key" ] && [ -z "${DOCKWEAVER_LLM_API_KEY:-}" ]; then
  export DOCKWEAVER_LLM_API_KEY="$(cat "$ROOT/.secrets/deepseek.key")"
fi
export DOCKWEAVER_LLM_BASE_URL="${DOCKWEAVER_LLM_BASE_URL:-https://api.deepseek.com}"
export DOCKWEAVER_LLM_MODEL="${DOCKWEAVER_LLM_MODEL:-deepseek-flash}"
export DOCKWEAVER_LLM_REASONING_EFFORT="${DOCKWEAVER_LLM_REASONING_EFFORT:-low}"
export DOCKWEAVER_LLM_MAX_TOKENS="${DOCKWEAVER_LLM_MAX_TOKENS:-16384}"
