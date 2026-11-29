---
status: accepted
---

# Monorepo layout: apps, services, libs; folders move, Python packages keep their names

The repository grew one top-level folder per feature, each with its own way of being imported (some had no packaging and needed `PYTHONPATH`). We reorganise it into `apps/` (deployable products: `dummy-app`, `review-service`), `services/` (the investigation pipeline F1–F5, with the US01–US03 signal agents under `services/f2-investigation/agents/` because only F2 uses them) and `libs/` (F6 `f6-hitl`, F7 `f7-reports`, `testkit`), and every Python package installs with `pip install -e` (`scripts/dev-install`). Folder names change; **no import name changes** (`observa_alerts`, `correlation_agent`, `observa_review_service`, …), so a move touches paths, never imports. Test and tooling paths reach the repository root only through `observa_testkit.repo_root()`, never by counting `Path(__file__).parents[N]`.

## Considered options

- **`infra/` for compose files and Dockerfiles**: rejected. The root `compose.yaml` stays the single entry point and each Dockerfile stays beside the code it builds, so a feature's build lives with that feature.
- **US01–US03 under `libs/`**: rejected; they are F2's signal agents, not shared libraries.
- **A `uv` workspace**: rejected for now; plain `pip install -e` keeps the tooling the team already uses.
- **Empty `libs/shared-contracts` / `libs/shared-telemetry`**: not created. Contracts still live in `observa_investigation.contracts`; extracting them is a code change with its own decision.

## Consequences

- The move is phased (plan: `.superpowers/plans/monorepo-structure-plan.md`, local); `dummy-app` moved last (Phase 5, to `apps/dummy-app`) because the live stack runs from its folder: a checkout that takes this layout must recreate the live stack from `apps/dummy-app` (the Compose project name `observa-dummy` is explicit, so its volumes and network keep their names).
- `git mv` of a whole folder also moves its git-ignored local state (`.env`, `reviewers.json`, `data/`, `runs/`, `reports/`); Phases 2–3 checked each file's hash after the move. State outside a moved folder (the root `data/` that Compose mounts) stays where it is.
