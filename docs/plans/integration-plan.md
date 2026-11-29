# F6/F7 ↔ F1–F5 Integration Implementation Plan

> **Historical record.** Written and executed before the monorepo move, so its paths are the old layout (`review_service/`, `f6_hitl/`, `correlation_agent/`, …). Current locations: [ADR 0001](../adr/0001-monorepo-layout.md) and [CONTEXT.md](../../CONTEXT.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Deliverable location:** after Ahmed approves, this file is copied verbatim to `D:\Observa-f6f7\plans\integration-plan.md` (plan mode allowed only this path). No code is written before that review.

**Goal:** Replace F6's local stand-ins (`FileMemorySink`/`FakeMemorySink`, `FixtureReinvestigator`/`FakeReinvestigator`, hand-built fixture bundles) with adapters over the teammates' real F1–F5 code now on `origin/main`, and run the whole loop from the root `compose.yaml`.

**Architecture:** F6's ports (`MemorySink`, `Reinvestigator` in `f6_hitl/observa_hitl/ports.py`) stay unchanged; new adapters live in `review_service/observa_review_service/adapters/`. One deep module, `RunBundles`, turns a F1–F4 run folder into `ReportInputs`; both the ingest watcher (new reports) and the F2 adapter (revisions) use it. Slow LLM work runs in its own worker container, so its long lease never delays approvals or interpretation.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, pydantic 2, LangGraph (F2), langchain/Groq (F3/F4), SQLite (F6/F7 and F5), Docker Compose ≥ 2.24.

**Spec:** user request of 2026-11-29 (this conversation) + `D:\Observa-f6f7\handoff.md` §6 + `D:\Observa\docs\project-reference\OBSERVA_Implementation_Package\contracts\OBSERVA_SHARED_CONTRACTS_v1.md` + Phase 0–7 plan 

## Context

- **Done in this session:** `git fetch origin` + `git merge origin/main` (`d798fcd`) into `F6_HTL-Feedback` → merge commit **`50dd4f9`** (author Ahmed Essam, no trailers, not pushed). One conflict, `.gitignore`, both sides additive, kept both. Suite after merge: **256 passed, 1 skipped** (unchanged).
- **What the real code looks like (verified, read-only):**
  - **F5** `observa/f5_memory/f6_handoff.py`: `IncidentMemorySink.connect(database, client)` already implements our `MemorySink`; it re-reads the decision (`GET /api/v1/reports/{id}/review`) and the exact version (`GET /api/v1/reports/{id}/versions/{v}`) through `HttpReviewServiceClient(base_url, token)` and raises `MemoryOperationError(code, msg, retryable)`. Its store is a **SQLite file** (`./data/incident-memory-v3.sqlite3`, created by root-compose `memory-init`; `investigate`/`recommend` mount `./data` read-only). Stdlib only.
  - **F2** `investigation/observa_investigation/orchestrator.py`: `Orchestrator(agents, config).follow_up(request, incident_doc, prior_result, *, reinvestigation_count)` is synchronous; raises `ValueError` (wrong incident, invalid `target_agents`, `RETRY_LIMIT_REACHED`). `InvestigationConfig`: `agent_timeout_s=180`, `max_retries=1`, `max_reinvestigations=2`, `max_review_cycles=3`. The agents (`LogsSignalAgent` etc.) take a F1 reports dir and `use_llm`. The production builder is `correlation_agent/docker/run.py:make_orchestrator(reports, evidence_dir)`.
  - **F3** `correlation_agent/agent/graph.py:correlate(investigation, memory_lookup, *, history, additional_investigations)` → `CorrelationResult` (always Groq, no LLM-free mode); public form via `correlation_agent/agent/contract.py:to_contract_result`.
  - **F4** `recommendation_agent/agent/pipeline.py:recommend_with_state(correlation, *, f3_state, resolver, memory_lookup, use_llm)` → `(RecommendationResult, RecommendationState)`; the watcher `recommendation_agent/docker/watch.py` writes `/runs/<folder>/f4/output.json`.
  - **Run layout** (written by `correlation_agent/docker/run.py`): `/runs/<INC-…-stamp-x>/f2/investigation[.initial].json`, `f3/output[.initial].json` (+ `.state/`), `f4/output[.initial].json`; F1 incidents at `/reports/<INC>/incident.json` and `/reports/<INC>/snapshots/<sid>/incident.json` (F1-native: `id`, `summary`, `alerts{id→{family,rule,service,severity,…}}`, `first_observed_at`, `resolved_at`, `status`, `snapshot_id`).
- **Corrections to the brief (decided here, flag if you disagree):**
  1. *"F5 and F6 share the database network"*: F5 has no database server. They share the **memory volume** (`./data` mounted read-write only into the F6 worker that runs `IncidentMemorySink`), plus the compose network so that worker can reach `review:8000`.
  2. *"Update F6's auth to accept F5's viewer token"*: `ReviewerDirectory` already accepts a `viewer`-only entry, and `/review` already requires one. **Correction (found in Task 2):** the report read endpoints were already guarded: `app.py` includes the reports router with `dependencies=[Depends(session.read_access)]`. Task 2 therefore only adds the F5 viewer identity, regression tests that pin the guard for a viewer-only token, and the docs.
  3. *"Update F7's `ReportService` to ingest F4 JSON"*: `ReportService` stays pure (publish/get/history). F7's only change is to accept F4's real `error` field (`RecommendationResultIn`). Ingest is a separate adapter module (Task 4).

## Global Constraints

- Commits: author `Ahmed Essam <cr7ahmedessam@gmail.com>` only; **no AI attribution / `Co-authored-by` anywhere**; check `git log -1 --format=%B | grep -ciE "co-authored|claude|anthropic|codex"` = 0.
- Stage with explicit paths (`git add f6_hitl/ f7_reports/ review_service/ compose.yaml plans/`), **never `git add .`** (`.venv-review/`, `.pt/`). Commit only when Ahmed asks; never push to `main`, never force-push.
- One task (stage) at a time; stop for Ahmed after each.
- pytest always: `.venv-review/Scripts/python -m pytest -q -p no:cacheprovider --rootdir=D:/Observa-f6f7 --basetemp=D:/Observa-f6f7/.superpowers/pt/<name>` with `PYTHONDONTWRITEBYTECODE=1`.
- Defaults keep today's behaviour: `MEMORY_SINK=file`, `REINVESTIGATOR=fixture`. The existing 256 tests must stay green without the agents' dependencies installed.
- F6's ports and contracts in `observa_hitl/ports.py` / `observa_investigation/contracts.py` are not changed (cross-team contracts).
- F2's `max_reinvestigations` and F6's `MAX_REVIEW_CYCLES` stay separate bounds (F6-US-03).
- Never delete backups; back up `review_service/reviewers.json` before editing it.

## Review Focus

1. **Worker dies after F2/F3/F4 finished but before the ack:** the redelivery must not re-run the LLM calls or publish twice → per-request checkpoints (Task 5) + `handle_revision_ready` already returns the existing vN+1 for a superseded cycle. Test: `test_redelivery_after_crash_reuses_checkpoints`.
2. **Wrong or missing F5 viewer token:** F5 raises `NOT_AUTHORIZED` (non-retryable) → the event must go `failed` on the first attempt and show "delivery failed" in the UI, not retry 8 times over ~20 minutes. Test: `test_non_retryable_memory_error_fails_at_once` (Task 1/3).
3. **F2 refuses (`RETRY_LIMIT_REACHED`, invalid targets):** the cycle must reach `revision_failed` with F2's message and the event must be acked, not retried. Test: `test_f2_value_error_marks_revision_failed`.
4. **F4 failed (`status: failed` + `error`) or F3 failed:** ingest must still publish a report (missing sections shown), not reject the bundle. Test: `test_failed_f4_output_is_ingested`.
5. **Lease shorter than a real run:** a second relay pass would claim the same event while F2 still runs. The reinvestigation worker refuses to start if `REINVESTIGATION_LEASE_SECONDS < 2 × agent_timeout_s × (max_retries + 1) + 600`. Test: `test_reinvestigate_worker_rejects_short_lease`.

---

## File Structure

| Path | Responsibility |
|---|---|
| `f6_hitl/observa_hitl/outbox.py` (modify) | `PermanentFailure`; `Relay(event_types=…)` filter |
| `f7_reports/observa_reports/inputs.py` (modify) | `RecommendationResultIn.error` |
| `review_service/observa_review_service/settings.py` (modify) | adapter selection + new paths/tokens/leases |
| `review_service/observa_review_service/api/reports.py` (modify) | `read_access` on report reads |
| `review_service/observa_review_service/adapters/__init__.py` (new) | package |
| `…/adapters/f5_memory.py` (new) | `F5MemorySink` (wraps `IncidentMemorySink`, maps errors) |
| `…/adapters/run_bundles.py` (new) | `RunBundles`: run folder → `ReportInputs`; F1-native → `IncidentIn`/`AlertIn` |
| `…/adapters/f2_reinvestigator.py` (new) | `F2Reinvestigator` + `RevisionPipeline` (F2 follow-up → F3 → F4 → bundle) |
| `review_service/observa_review_service/ingest.py` (new) | watcher CLI: new/updated F4 outputs → `POST /internal/v1/reports` |
| `review_service/observa_review_service/worker.py` (modify) | wire adapters by settings; `--events` filter |
| `review_service/docker/Dockerfile.agents` (new) | review code on top of `observa-agents:local` |
| `review_service/compose.integrated.yaml` (new) + root `compose.yaml` (modify: `include`) | integrated services |
| `review_service/reviewers.example.json`, `.env.example`, `README.md` (modify) | F5 viewer entry, new vars, run book |
| `review_service/tests/adapters/…`, `review_service/tests/e2e/test_integrated_loop.py`, `review_service/tests/e2e/test_stack_loop.py` (new) | tests |

---

### Task 1: Outbox — permanent failures and event filtering

**Files:** Modify `f6_hitl/observa_hitl/outbox.py`; Test `f6_hitl/tests/test_outbox.py`.

**Interfaces — Produces:**
- `class PermanentFailure(Exception)` — raised by a handler/adapter when retrying cannot help; message is stored as `last_error`.
- `Relay(engine, handlers, *, max_attempts=8, clock=…, lease_seconds=60, batch=20, event_types: frozenset[str] | None = None)` — `None` = all events in `handlers`; otherwise `_claim` selects only those `event_type`s.

- [ ] **Step 1: Failing tests** — `test_permanent_failure_is_terminal_on_first_attempt` (handler raises `PermanentFailure("NOT_AUTHORIZED: …")` → row `status == "failed"`, `attempts == 1`, `last_error` starts with `"PermanentFailure: NOT_AUTHORIZED"`); `test_relay_claims_only_its_event_types` (two events of different types, `event_types={MEMORY_EVENT}` → only that one delivered, the other still `pending` with `attempts == 0`).
- [ ] **Step 2:** run `…pytest f6_hitl/tests/test_outbox.py -k "permanent or event_types"` → FAIL (`ImportError: PermanentFailure`).
- [ ] **Step 3:** In `_deliver`, catch `PermanentFailure` before the generic `Exception` and call `_record_failure(event, msg, terminal=True)`; add the `event_types` filter to `_claim`'s `where`.
- [ ] **Step 4:** run the whole `f6_hitl/tests` → PASS.
- [ ] **Step 5:** stop for Ahmed; commit on his go-ahead: `feat(F6): outbox permanent failures and per-worker event filter`.

### Task 2: Auth — F5 viewer token and guarded report reads

**Files:** Modify `review_service/observa_review_service/api/reports.py`, `review_service/reviewers.example.json`, `review_service/README.md`; Test `review_service/tests/api/test_reports_api.py` (or the existing reports API test file).

**Interfaces — Consumes:** `session.read_access(request) -> Reviewer | None` (exists). **Produces:** every `GET /api/v1/reports…` route depends on `read_access` (open when no reviewers file, a viewer otherwise — same rule as `/review`).

- [ ] **Step 1: Failing tests** — with a reviewers file containing `{"reviewer_id": "svc-f5-memory", "roles": ["viewer"]}`: `test_report_reads_require_viewer_when_reviewers_configured` (no header → 401 ErrorEnvelope on `/api/v1/reports`, `/{id}`, `/{id}/versions`, `/{id}/versions/{v}`, `report.md`); `test_f5_viewer_token_reads_version_and_review` (Bearer F5 token → 200 on `/versions/1` and `/review`); `test_f5_viewer_cannot_decide` (POST decision → 403).
- [ ] **Step 2:** run → the 401 test FAILS (reads are open today).
- [ ] **Step 3:** add `_viewer=Depends(session.read_access)` to the five routes. Add the `svc-f5-memory` viewer entry to `reviewers.example.json`; README: how to hash F5's token and that the plain token goes into `F5_VIEWER_TOKEN` (Task 3).
- [ ] **Step 4:** full `review_service/tests` → PASS (fix any existing test that read without a token by sending the viewer header — never by loosening the guard).
- [ ] **Step 5:** back up and update Ahmed's local `reviewers.json` only on his go-ahead; stop for review; commit: `feat(F6): require a viewer for report reads; F5 viewer identity`.

### Task 3: F5 adapter — real `IncidentMemorySink` behind `MemorySink`

**Files:** Create `review_service/observa_review_service/adapters/{__init__,f5_memory}.py`; Modify `settings.py`, `worker.py`, `.env.example`; Test `review_service/tests/adapters/test_f5_memory.py`.

**Interfaces — Consumes:** `IncidentMemorySink.connect(database: str, client: ReviewServiceClient)`, `HttpReviewServiceClient(base_url, token, timeout)`, `MemoryOperationError.code/.retryable` (F5); `PermanentFailure` (Task 1).
**Produces:**
- `class F5MemorySink` (satisfies `MemorySink`): `F5MemorySink(sink: IncidentMemorySink)`, `@classmethod from_settings(settings) -> F5MemorySink`, `store(handoff: ApprovedReportHandoff) -> None`. `MemoryOperationError` with `retryable=False` → `PermanentFailure(f"{code}: {msg}")`; `retryable=True` → re-raised (outbox backoff).
- `Settings`: `MEMORY_SINK: Literal["file","f5"] = "file"`, `F5_MEMORY_DB: str = "/memory/incident-memory-v3.sqlite3"`, `REVIEW_SERVICE_URL: str = "http://127.0.0.1:8095"`, `F5_VIEWER_TOKEN: str | None = None` (required when `MEMORY_SINK=f5`; validator).
- `worker.build_handlers`: `sink = memory_sink or (F5MemorySink.from_settings(s) if s.MEMORY_SINK == "f5" else FileMemorySink(…))`. Import of `observa.f5_memory` happens only in the `f5` branch.

- [ ] **Step 1: Failing tests** — use F5's own `FakeReviewService` (`observa/f5_memory/f6_handoff.py`) and a tmp SQLite file: `test_store_saves_approved_report_once` (store twice → one record via `IncidentMemory.list_approved_versions`); `test_non_retryable_memory_error_fails_at_once` (FakeReviewService with `review_status="changes_requested"` → `PermanentFailure` starting `"NOT_APPROVED"`); `test_outage_is_retryable` (`fail_next=1` → re-raises `MemoryOperationError`, second call stores); `test_settings_require_token_for_f5`.
- [ ] **Step 2:** run → FAIL (module missing).
- [ ] **Step 3:** implement as specified.
- [ ] **Step 4:** adapter tests + full suite → PASS.
- [ ] **Step 5:** stop; commit: `feat(F6): F5 incident-memory adapter behind MemorySink`.

### Task 4: `RunBundles` + ingest watcher (F1–F4 real JSON → F7)

**Files:** Modify `f7_reports/observa_reports/inputs.py`, `review_service/observa_review_service/settings.py` (`SERVICE_TOKEN: str | None`, `INGEST_INTERVAL_SECONDS: float = 5`); Create `review_service/observa_review_service/adapters/run_bundles.py`, `review_service/observa_review_service/ingest.py`; Test `f7_reports/tests/test_inputs_f4_error.py`, `review_service/tests/adapters/test_run_bundles.py`, `review_service/tests/test_ingest.py`, test data under `review_service/tests/data/runs/` (copied from `fixtures/f1_incident_sample.json` and real F2/F3/F4 model dumps built in the test from the teammates' pydantic models).

**Interfaces — Produces:**
- `RecommendationResultIn.error: ErrorEnvelope | None = None` with the rule "required iff `status == "failed"`" (same as `CorrelationResultIn`).
- `incident_from_f1(doc: dict) -> tuple[IncidentIn, list[AlertIn]]` — `incident_id←id`, `title←summary`, `alerts←sorted(alerts)`, `start_time←first_observed_at`, `end_time←resolved_at`, `affected_services`, `severity`; `AlertIn.signal_type` from `family` (mapping table pinned by test against the sample; an unknown family → `ValueError`), `timestamp←first_observed_at` of the incident unless the alert has its own.
- `class RunBundles(reports_dir: Path, runs_dir: Path)`:
  - `latest(folder: Path) -> ReportInputs | None` — final (`output.json`) files of F2/F3/F4 if present, else `.initial`; any missing stage → `None` in that slot; `None` overall while F2 has not finished.
  - `folders() -> list[Path]` — run folders sorted by name.
  - `locate(incident_id: str, investigation_run_id: str) -> RunContext` where `RunContext(folder: Path, incident_doc: dict, prior: InvestigationResult)`; `LookupError` when not found.
  - `inputs_from(incident_doc, investigation, correlation_public: dict | None, recommendation: dict | None) -> ReportInputs` — the single assembly point both ingest and Task 5 use.
- `ingest.main(argv)` — `--once | --loop [--interval 5]`; for each folder whose `ReportInputs` digest changed since the last post (state file `<runs>/<folder>/f6/ingested.json`), `POST {REVIEW_SERVICE_URL}/internal/v1/reports` with the service token (`SERVICE_TOKEN` setting, plain; hash already in `SERVICE_TOKEN_SHA256`). 2xx → write state; 4xx → log and write `rejected` state (no hot loop); 5xx/unreachable → retry next pass.

- [ ] **Step 1: Failing tests** — `test_failed_f4_output_is_ingested` (F4 `failed`+`error` validates; `failed` without `error` rejected); `test_incident_from_f1_sample` (exact field values from `fixtures/f1_incident_sample.json`); `test_latest_prefers_final_over_initial`; `test_latest_none_until_f2_done`; `test_locate_finds_prior_by_run_id`; `test_ingest_posts_once_per_change` (fake HTTP via `httpx.MockTransport`: two passes, one POST; change F4 output → second POST); `test_ingest_4xx_is_not_retried_forever`. Contract tests: build F2 `InvestigationResult`, F3 `to_contract_result(...)`, F4 `RecommendationResult` with the teammates' models and assert `ReportInputs.model_validate` accepts their `model_dump(mode="json")` (skip the F3 one with `pytest.importorskip("langchain")`, as today).
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement; the open F1 mapping questions (`family` values, alert timestamp) are pinned by the sample test, not guessed.
- [ ] **Step 4:** full suite → PASS.
- [ ] **Step 5:** stop; commit: `feat(F7): ingest real F1-F4 run outputs; accept F4 error envelopes`.

### Task 5: F2 adapter — `F2Reinvestigator` (synchronous follow-up → F3 → F4 → vN+1)

**Files:** Create `review_service/observa_review_service/adapters/f2_reinvestigator.py`; Modify `settings.py`, `worker.py`; Test `review_service/tests/adapters/test_f2_reinvestigator.py`.

**Interfaces — Consumes:** `RunBundles.locate/inputs_from` (Task 4); `handle_revision_ready`, `handle_revision_failed`, `ReviewGate`, `ReportService` (exist); `Orchestrator.follow_up` (F2); `PermanentFailure` (Task 1).
**Produces:**
- `class RevisionPipeline(Protocol)`: `run(follow_up: FollowUpRequest, ctx: RunContext, checkpoints: Path) -> ReportInputs` — the internal seam (two adapters: `AgentsPipeline` for production, a scripted one in tests).
- `class AgentsPipeline` — `AgentsPipeline(reports_dir: Path, *, orchestrator_factory=make_orchestrator_like, use_llm=True)`. Steps, each checkpointed under `checkpoints/` (`f2.json`, `f3.json`, `f3.state.json`, `f4.json`) and reused when present: (1) `orchestrator.follow_up(follow_up, ctx.incident_doc, ctx.prior, reinvestigation_count=0)`; (2) F3 `correlate(result.model_dump(), memory_lookup=…, history=…)` built the way `correlation_agent/docker/run.py:process_incident` builds them, then `to_contract_result`; (3) `recommend_with_state(public_f3, f3_state=…, resolver=F1ReportEvidenceResolver(...), use_llm=…)`; (4) `RunBundles.inputs_from(...)`.
- `class F2Reinvestigator` (satisfies `Reinvestigator`): `F2Reinvestigator(engine, bundles: RunBundles, pipeline: RevisionPipeline, *, max_review_cycles, clock)`; `request(follow_up, intent) -> None`:
  1. if the `reinvestigations` row for `follow_up.request_id` is not `requested` → return (idempotent);
  2. `ctx = bundles.locate(intent.incident_id, follow_up.source_run_id)`; `LookupError` → `handle_revision_failed(…, "F2 run not found: …")`;
  3. `inputs = pipeline.run(follow_up, ctx, ctx.folder / "f6" / follow_up.request_id)`;
  4. F2 `ValueError` (refusal) → `handle_revision_failed(conn, request_id, str(exc))`; provider/network errors re-raise (outbox retry);
  5. `handle_revision_ready(conn, intent.report_id, inputs, follow_up.review_cycle_id, …)` in one transaction; non-retryable `F6Error`/`ReportError` handled as `FixtureReinvestigator` does today (identical revision → `handle_revision_failed` with "F2 found nothing new").
- `Settings`: `REINVESTIGATOR: Literal["fixture","f2"] = "fixture"`, `F1_REPORTS_DIR="/reports"`, `F3_RUNS_DIR="/runs"`, `REINVESTIGATION_LEASE_SECONDS: int = 1800`, `REINVESTIGATION_MAX_ATTEMPTS: int = 3`.
- `worker.main(--events memory,interpret | reinvestigation | all)` → `Relay(event_types=…)`; the reinvestigation relay uses the reinvestigation lease/attempts; startup check of Review Focus #5.

- [ ] **Step 1: Failing tests** (scripted pipeline, real SQLite, real gate): `test_revision_publishes_v2_for_review`; `test_f2_value_error_marks_revision_failed` (pipeline raises `ValueError("RETRY_LIMIT_REACHED: …")` → cycle `revision_failed`, `last_error` contains it, no exception escapes); `test_provider_outage_is_retried` (raises `ConnectionError` → propagates); `test_redelivery_after_crash_reuses_checkpoints` (first call writes checkpoints then the DB step is forced to fail; second call → pipeline stages not re-invoked, exactly one v2); `test_request_is_idempotent_on_request_id`; `test_identical_revision_fails_visibly`; `test_reinvestigate_worker_rejects_short_lease`. Plus one test with the **real** `Orchestrator` (stub `SignalAgent`s returning fixed `AgentResult`s) and **real** F4 `use_llm=False`, F3 scripted — skipped unless `langgraph` is importable.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement; imports of F2/F3/F4 only inside `AgentsPipeline` (lazy), so the default image/tests need no agent deps.
- [ ] **Step 4:** full suite → PASS (and the agents-dep tests in the Task 6 image).
- [ ] **Step 5:** stop; commit: `feat(F6): real F2 re-investigation adapter with F3/F4 re-run and checkpoints`.

### Task 6: Images and compose

**Files:** Create `review_service/docker/Dockerfile.agents`, `review_service/compose.integrated.yaml`; Modify root `compose.yaml` (`include: - review_service/compose.integrated.yaml`), `review_service/docker/Dockerfile` (`COPY observa/` — stdlib-only F5), `review_service/.env.example`, `review_service/README.md`; Test `review_service/tests/test_deployment_files.py` (extend the existing deployment-file tests).

**Decisions:**
- `review` — `observa-review-service:local` (+F5 package), `127.0.0.1:8095:8000`, volume `review-data`.
- `review-worker` — same image, `--events memory,interpret`, `MEMORY_SINK=f5`, `REVIEW_SERVICE_URL=http://review:8000`, bind `../data:/memory` **read-write** (the only writer of the F5 DB; `investigate`/`recommend` keep `:ro`), `depends_on: memory-init (completed), review (healthy)`.
- `review-reinvestigate` — `observa-review-agents:local` (`FROM observa-agents:local` + `f6_hitl`, `f7_reports`, `review_service`, `pip install -r review_service/requirements.lock --no-deps` then `pip check`), `--events reinvestigation`, `REINVESTIGATOR=f2`, `env_file: ../investigation/.env` (Groq key, same as `investigate`), binds `../alert-detection-grouping/reports:/reports:ro`, `../correlation_agent/runs:/runs` (rw: checkpoints under `f6/`), `../data:/memory:ro`, networks `default` + `telemetry` (live evidence like `investigate`).
- `review-ingest` — review image, `python -m observa_review_service.ingest --loop`, binds `/reports:ro`, `/runs` rw (state files only).
- `review_service/compose.yaml` stays the standalone mock demo (unchanged). Both use port 8095 → run one at a time; README says to `docker compose -f review_service/compose.yaml down` (no `-v`) first. The integrated project gets a new volume `observa_review-data`; the demo data in `observa-review_review-data` is left alone.

- [ ] **Step 1: Failing tests** in `test_deployment_files.py`: root compose includes the file; `review-worker` mounts `/memory` rw and nobody else does; `review-reinvestigate` has `REINVESTIGATOR=f2` and a lease ≥ 1800; only `review` publishes a port, on `127.0.0.1`; no service uses `network_mode: host`.
- [ ] **Step 2:** run → FAIL. **Step 3:** write the files. **Step 4:** tests PASS; `docker compose config -q` from the root (read-only) succeeds.
- [ ] **Step 5 (needs Ahmed's go-ahead: Docker build):** `docker compose build review review-reinvestigate`; inside the agents image run `pip check` and the Task 5 agents-dep tests → PASS. Stop; commit: `feat(F6/F7): integrated compose services and agents image`.

### Task 7: E2E on the real F2/F4/F5

**Files:** Create `review_service/tests/e2e/test_integrated_loop.py`, `review_service/tests/e2e/test_stack_loop.py`; keep `test_review_loop.py` (mock loop) as is.

- [ ] **Step 1: `test_integrated_loop.py` (in-process, default suite where deps exist):** real app via `TestClient`; ingest from a tmp run folder (Task 4 data) → v1; approve → real `F5MemorySink` with an `HttpReviewServiceClient`-compatible client that calls the `TestClient` with the F5 viewer token → exactly one F5 record, F5 `check_memory` finds it; request changes → fake interpreter → `F2Reinvestigator` with real `Orchestrator` (stub agents) + scripted F3 + real F4 (`use_llm=False`) → v2 `pending_review`; approve v2 → second F5 version. Skipped when `langgraph`/F4 deps are missing.
- [ ] **Step 2: `test_stack_loop.py` (opt-in `RUN_STACK_E2E=1`, Docker, real Groq):** against the root compose stack on `127.0.0.1:8095`: wait (≤ 15 min) for an ingested report; approve via `POST /api/v1/reports/{id}/versions/{v}/decisions` (Bearer reviewer, `Idempotency-Key`) → `memory_sync_status == "stored"`; request changes on another report → wait (≤ 30 min) for v2 or `revision_failed` with a message; assert no outbox event `failed` except an expected `revision_failed`.
- [ ] **Step 3:** run the in-process E2E → PASS; the stack E2E only with Ahmed's go-ahead (it spends Groq quota and starts the F1–F4 stack).
- [ ] **Step 4:** README "Integrated run" section; update `handoff.md`; stop; commit: `test(F6/F7): end-to-end loop over the real F2/F4/F5`.

---

## Verification (whole plan)

1. `…pytest … f7_reports/tests f6_hitl/tests review_service/tests` → all pass (≥ 256 + new), with and without the agents' deps installed.
2. Teammates' suites still pass in the merged tree: root `tests/` (F5), `investigation/` (F2), `recommendation_agent/tests` (F4).
3. `docker compose config -q` (root) OK; after approval, `docker compose up -d` (root) → `review` healthy at http://127.0.0.1:8095/ui, ingest creates reports from real F4 outputs, approve → F5 record, request changes → v2 or a visible `revision_failed`; `test_stack_loop.py` passes once.
4. Browser check of the UI states (Playwright MCP, screenshots under `D:\Observa\.playwright-mcp\`).

## Execution

Recommend **subagent-driven**: Tasks 4→5→7 depend on each other's interfaces and a wrong idempotency or lease choice would double-spend LLM calls or publish duplicate versions, so a reviewer gate per task is worth its cost. Each task stops for Ahmed before the next.
