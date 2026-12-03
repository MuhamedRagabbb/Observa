# F5: Incident Knowledge Memory

F5 stores incident reports **after a human approves a specific report version**. Later F3 and F4 runs can look up similar approved incidents as historical context. A past incident is not proof of the current cause, and F5 does not approve reports or execute recommendations.

## Where it fits

```text
F1–F4 investigation → F7 report → F6 human review
                                      ├─ Approve → F5 stores that version
                                      └─ Request changes → no F5 write

F5 approved history → F3 correlation and F4 recommendations for later incidents
```

In the root Compose stack, `memory-init` creates the F5 database and `review-worker` writes approved records. The worker receives an approval event, uses a viewer-only token to read the decision and exact report version back from the review service, validates the content digest, then stores the approved snapshot. Re-delivery of the same approval does not create a duplicate. See [the F5 handoff](../services/f5-memory/observa/f5_memory/f6_handoff.py) and [review worker](../apps/review-service/observa_review_service/worker.py).

F3 and F4 read F5 through their own adapters. F3's [worker memory lookup](../services/f3-correlation/correlation_agent/docker/memory.py) includes matching history in correlation context; F4's [recommendation watcher](../services/f4-recommendations/recommendation_agent/docker/watch.py) can use it when ranking options. Historical matches are labelled as such and remain separate from current evidence.

## Storage and contents

The integrated stack stores F5 data in the local SQLite file `data/incident-memory-v3.sqlite3`. This is **separate** from the review service's `review.sqlite3` in the Docker `observa_review-data` volume. The F5 file is local runtime data, ignored by Git, and `docker compose down` keeps it.

Each approved record retains the report ID and version, approval decision and reviewer, incident context, signal findings, cause assessment, recommendation options, evidence register, missing evidence and limitations. F5 also exposes the latest approved version for search while older approved versions remain readable. The executable shape is in [validation.py](../services/f5-memory/observa/f5_memory/validation.py) and the read view in [service.py](../services/f5-memory/observa/f5_memory/service.py).

F5 labels recommendations' execution and resolution outcomes `unknown`: OBSERVA does not verify that a proposed fix was applied or worked. It also leaves `verified_root_cause` empty because approval of a report is not proof of causality.

## Inspect it locally

After the package is installed (`python -m pip install -e services/f5-memory`), run these commands from the repository root:

```powershell
python -m observa.f5_memory --db data/incident-memory-v3.sqlite3 search "payment failure" --service payments-service
python -m observa.f5_memory --db data/incident-memory-v3.sqlite3 history INC-your-incident-id
```

`search` returns relevant approved incidents, or an empty list when none match. `history` shows approved versions for one incident. For an offline sample instead of your live database, use `python -m observa.f5_memory --db data/f5-demo.sqlite3 seed-demo`; this loads synthetic approvals from `fixtures/approval_snapshots.json` into a separate demo file.

Search uses keyword overlap and shared service names, not semantic understanding. A match is a lead to inspect, not a confirmed diagnosis. See [the root README](../README.md) for the full Docker walkthrough and review-token setup.
