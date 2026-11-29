#!/usr/bin/env bash
# Install every OBSERVA Python package in editable mode into one environment (dummy-app excluded:
# it keeps its own environment). Usage, from anywhere:  scripts/dev-install.sh [path/to/python]
#
# Order matters for safety: pass 1 installs ALL local packages with --no-deps, so when pass 2
# resolves third-party dependencies, names such as "observa-alerts" are already satisfied locally
# and pip never looks them up on a package index (no dependency confusion).
set -euo pipefail
PY=${1:-python}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

# Dependency order: leaves first.
LOCAL=(
  libs/testkit                 # observa-testkit (test helpers)
  services/f1-alerts                          # observa-alerts            F1
  services/f2-investigation/agents/logs-agent    # observa-logs-agent     F2 / US01
  services/f2-investigation/agents/metrics-agent # observa-metrics-agent  F2 / US02
  services/f2-investigation/agents/traces-agent  # observa-traces-agent   F2 / US03
  services/f2-investigation                   # observa-investigation     F2
  services/f5-memory                          # observa-incident-memory   F5
  services/f3-correlation                     # observa-correlation       F3
  services/f4-recommendations                 # observa-recommendations   F4
  libs/f7-reports                             # observa-reports           F7
  libs/f6-hitl                                # observa-hitl              F6
  apps/review-service                         # observa-review-service    F6/F7 host
)

echo "== pass 1: local packages (editable, --no-deps)"
args=()
for p in "${LOCAL[@]}"; do args+=(-e "$p"); done
"$PY" -m pip install --no-deps "${args[@]}"

echo "== pass 2: third-party dependencies"
"$PY" -m pip install -r apps/review-service/requirements.lock          # exact pins shared with the images
"$PY" -m pip install "langchain>=1.5,<2" "langchain-openai>=1.1,<2"  # F3/F4 (requirements.txt ranges)

echo "== check"
"$PY" -m pip check
