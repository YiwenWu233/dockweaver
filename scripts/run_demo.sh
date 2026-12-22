#!/usr/bin/env bash
# Reproduce the DockWeaver tool demonstration scenarios in one command:
#   * user_existing: default user mode (existing Dockerfile -> validate/repair)
#   * success/repair/leakage: --ignore-existing evaluation/from-scratch mode
# The two no-Dockerfile runs use separate pinned commands; see
# demos/no_dockerfile/README.md in the public artifact.
#
# Usage:
#   scripts/run_demo.sh [OUT_DIR]        # default OUT_DIR=demos
#   FORCE=1 scripts/run_demo.sh demos    # overwrite an existing output root
#
# Requires: .venv with the package installed, Docker, and .secrets/deepseek.key.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -x ".venv/bin/dweaver" ]; then
  echo "[demo] installing package into .venv (editable) ..." >&2
  .venv/bin/python -m pip install -e . --no-deps >&2
fi
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source scripts/env.sh

OUT="${1:-demos}"
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null || true)" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "[demo] output directory '$OUT' is not empty; set FORCE=1 to overwrite or pass a new directory." >&2
  exit 2
fi

KG="${KG:-data/kg/docs_kg.json}"
FORCE_ARGS=()
if [ "${FORCE:-0}" = "1" ]; then
  FORCE_ARGS=(--force)
fi
MODEL_ARGS=()
if [ -n "${DWEAVER_MODEL:-}" ]; then
  MODEL_ARGS=(--model "$DWEAVER_MODEL")
fi

echo "[demo] (user) default user mode: existing Dockerfile -> validate/repair: benjaminoakes/moment-strftime"
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out "$OUT/user_existing" \
  --kg "$KG" \
  --functional-probe "npm test" \
  --max-rounds 5 \
  ${FORCE_ARGS[@]+"${FORCE_ARGS[@]}"} ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"}

echo "[demo] (a) success + functional validation (--ignore-existing from-scratch/evaluation): benjaminoakes/moment-strftime"
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out "$OUT/success" \
  --kg "$KG" \
  --functional-probe "npm test" \
  --max-rounds 5 \
  --ignore-existing \
  ${FORCE_ARGS[@]+"${FORCE_ARGS[@]}"} ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"}

echo "[demo] (b) build failure -> KG repair -> build success (--ignore-existing): busgo/pink"
dweaver generate https://github.com/busgo/pink \
  --commit 60c0c32b61b2641c2a2cff25d424c28085d2d548 \
  --out "$OUT/repair" \
  --kg "$KG" \
  --max-rounds 5 \
  --no-repair-on-validation \
  --ignore-existing \
  ${FORCE_ARGS[@]+"${FORCE_ARGS[@]}"} ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"}

echo "[demo] (c) leakage guard + provenance audit (--ignore-existing): nodeSolidServer/node-solid-server"
dweaver generate https://github.com/nodeSolidServer/node-solid-server \
  --commit e023755cf8793ced757d1693bf871639aacc06d7 \
  --out "$OUT/leakage" \
  --kg "$KG" \
  --max-rounds 2 \
  --no-repair-on-validation \
  --build-timeout 600 \
  --ignore-existing \
  ${FORCE_ARGS[@]+"${FORCE_ARGS[@]}"} ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"}

echo "[demo] KG provenance & overlap audit"
dweaver audit --kg "$KG" | tee "$OUT/audit.txt"

echo "[demo] done; reports:"
for scene in user_existing success repair leakage; do
  echo "  $OUT/$scene/report.html"
done
