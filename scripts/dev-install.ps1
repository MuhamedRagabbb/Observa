# Install every OBSERVA Python package in editable mode into one environment (dummy-app excluded:
# it keeps its own environment). Usage:  scripts\dev-install.ps1 [-Python path\to\python.exe]
#
# Order matters for safety: pass 1 installs ALL local packages with --no-deps, so when pass 2
# resolves third-party dependencies, names such as "observa-alerts" are already satisfied locally
# and pip never looks them up on a package index (no dependency confusion).
param([string]$Python = "python")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

# Dependency order: leaves first.
$local = @(
  "libs/testkit",               # observa-testkit (test helpers)
  "services/f1-alerts",                            # observa-alerts            F1
  "services/f2-investigation/agents/logs-agent",    # observa-logs-agent     F2 / US01
  "services/f2-investigation/agents/metrics-agent", # observa-metrics-agent  F2 / US02
  "services/f2-investigation/agents/traces-agent",  # observa-traces-agent   F2 / US03
  "services/f2-investigation",                     # observa-investigation     F2
  "services/f5-memory",                            # observa-incident-memory   F5
  "services/f3-correlation",                       # observa-correlation       F3
  "services/f4-recommendations",                   # observa-recommendations   F4
  "libs/f7-reports",                 # observa-reports           F7
  "libs/f6-hitl",                    # observa-hitl              F6
  "apps/review-service"              # observa-review-service    F6/F7 host
)

function Invoke-Pip { & $Python -m pip @args; if ($LASTEXITCODE -ne 0) { throw "pip $args failed ($LASTEXITCODE)" } }

Write-Host "== pass 1: local packages (editable, --no-deps)"
$editable = foreach ($p in $local) { "-e"; $p }
Invoke-Pip install --no-deps @editable

Write-Host "== pass 2: third-party dependencies"
Invoke-Pip install -r apps/review-service/requirements.lock
Invoke-Pip install "langchain>=1.5,<2" "langchain-openai>=1.1,<2"

Write-Host "== check"
Invoke-Pip check
