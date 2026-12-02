---
status: accepted
---

# Monorepo layout: apps, services and libs

The repository grew one top-level folder per feature, each with its own way of being imported (some had no packaging and needed `PYTHONPATH`). We reorganised it into `apps/` (deployable products: `dummy-app`, `review-service`), `services/` (the investigation pipeline F1–F5, with the signal agents under `services/f2-investigation/agents/`) and `libs/` (F6 `f6-hitl`, F7 `f7-reports`, `testkit`). Python packages install with `pip install -e` through `scripts/dev-install`. Their import names (`observa_alerts`, `correlation_agent`, `observa_review_service`, …) stayed the same. Test and tooling paths find the repository root through `observa_testkit.repo_root()`.

## Considered options

- **`infra/` for compose files and Dockerfiles**: rejected. The root `compose.yaml` stays the single entry point and each Dockerfile stays beside the code it builds, so a feature's build lives with that feature.
- **US01–US03 under `libs/`**: rejected; they are F2's signal agents, not shared libraries.
- **A `uv` workspace**: rejected for now; plain `pip install -e` keeps the tooling the team already uses.
- **Empty `libs/shared-contracts` / `libs/shared-telemetry`**: not created. Contracts still live in `observa_investigation.contracts`; extracting them is a code change with its own decision.

## Consequences

- The root `compose.yaml` is the entry point for the integrated stack; component Dockerfiles stay beside the code they build.
- Local state such as `.env`, `reviewers.json`, run outputs and SQLite files is ignored by Git. A new clone needs its own local configuration; see the root [README](../../README.md).
