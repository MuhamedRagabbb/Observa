# OBSERVA review service (F7 reports + F6 human review)

This service shows a read-only **Initial report** after the opening F2/F3/F4 analysis, even while F1 is still monitoring the incident. It is assembled from the pinned opening snapshot and is never a version, review decision, or F5 memory record. After F1 resolves the incident and the final F2/F3/F4 analysis finishes, F7 publishes the **Final report** as v1 for an SRE reviewer (F6). The reviewer either approves that exact version or requests changes in writing. An approved version is handed to incident memory (F5). A change request is interpreted into structured revision requests, sent to F2 for a targeted re-investigation, and the revised final report comes back as the next version. Nothing is approved automatically. Subsequent automatic upstream changes do not create versions; only the review revision flow does. Reports and versions published before this change remain in the database.

The pending incident, initial report and final report pages show independent initial/final progress counters and an incident-scoped Live activity feed. F2/F3 opening analysis can be visible while F1 is still monitoring recovery. Workers write fixed status codes under the run folder; the UI never serves raw Docker logs, provider responses, or exception text. The pending page refreshes every 10 seconds and warns when no event or F1 update has been recorded for five minutes. The latest 12 events are visible by default; **Show all activity** expands the older recorded events.

The root integrated Compose stack uses real F2-F5 services. The standalone review Compose file is a smaller UI demo: it can seed reports from fixtures, write approved decisions to a local file sink, and use a fixture-based re-investigator.

## Packages

| Folder | What it owns |
| --- | --- |
| `libs/f7-reports/` (`observa_reports`) | Assembly, immutable content-addressed versions, compare-and-swap version numbers, Markdown export |
| `libs/f6-hitl/` (`observa_hitl`) | Reviewer identities, the review gate, the transactional outbox, feedback interpretation (fake or Groq), the re-investigation loop |
| `apps/review-service/` (`observa_review_service`) | The FastAPI app, dashboard, worker, migrations, mocks and fixtures |

F6 is optional. Without it (`pip install -e ./apps/review-service` instead of `[f6]`), the reports are read-only and every version shows as pending review.

## Reviewer token helper on Windows

From the repository root, run `powershell -ep Bypass -File .\scripts\create-reviewer-token.ps1` in a PowerShell terminal. The temporary `Bypass` setting allows the script to run when direct `.ps1` execution is blocked; it does not change the system policy. One command prints the reviewer sign-in token. On a fresh clone it creates the reviewer entry in `reviewers.json` and saves the plain token in `.env.local-reviewer`. On a configured machine it shows a matching locally saved token without changing the reviewer identity. It does not read or write Groq API keys, internal service tokens, or session settings.

Configure the separate internal service and F5 viewer credentials using the steps below. To start the integrated stack, run `docker compose up --build -d` from the repository root. The root README gives the short walkthrough.

## Run with Docker

Run these commands from the repository root. Docker Desktop must be running.

1. Create the local `.env` file. For `reviewers.json`, use the reviewer-token helper above on a fresh Windows clone, or copy the example and configure it manually. Do not copy the example over a file created by the helper. Both files are git-ignored.

   ```sh
   cp apps/review-service/.env.example apps/review-service/.env
   ```

2. If you did not use the helper, pick a reviewer token and store only its hash in `apps/review-service/reviewers.json` (see [Reviewer tokens](#reviewer-tokens)). Set `SESSION_SECRET` in `apps/review-service/.env`. Set `SERVICE_TOKEN_SHA256` too if F7 or F2 will call `/internal/v1/*`.

3. Start the UI and the worker, then load the demo reports:

   ```sh
   docker compose -f apps/review-service/compose.yaml up --build -d
   docker compose -f apps/review-service/compose.yaml exec review python -m observa_review_service.seed --database-url sqlite:////data/review.sqlite3 --bundles payments_v1 db_exhaustion bad_deployment
   ```

4. Open http://127.0.0.1:8095/ui and sign in with your reviewer token.

The UI listens on 127.0.0.1:8095 only. The compose project is called `observa-review`, and the database and the F5 records live in its `review-data` volume. Stop it with `docker compose -f apps/review-service/compose.yaml down`. Add `-v` only if you want to delete the reviews.

## Integrated run (root compose)

`compose.yaml` in the repository root includes `apps/review-service/compose.integrated.yaml`. In the `observa` project the review service then runs next to F1-F4 and F5:

| Service | Image | Role |
| --- | --- | --- |
| `review` | `observa-review-service:local` | UI and API on `127.0.0.1:8095`, database in the `review-data` volume (`observa_review-data`); reads F1 reports and run artifacts for per-incident progress |
| `review-worker` | `observa-review-service:local` | `--events memory,interpret` with `MEMORY_SINK=f5`; the only service that writes the F5 database (`../data` mounted read-write at `/memory`) |
| `review-reinvestigate` | `observa-review-agents:local` | `--events reinvestigation` with `REINVESTIGATOR=f2`; runs F2/F3/F4 for reviewer follow-ups, reads `/memory` read-only and writes checkpoints under `/runs` |
| `review-ingest` | `observa-review-service:local` | `python -m observa_review_service.ingest --loop`; posts finished run folders to `review` |
| `reset-control` | `observa-review-service:local` | Local-only demo reset controller. It has no published port and is the only service with Docker socket access. |

Prerequisites:

1. `apps/review-service/.env` (from `.env.example`) with `SESSION_SECRET`, `SERVICE_TOKEN_SHA256` and the plain service token in `SERVICE_TOKEN`. Set `MEMORY_SINK=f5` there as well if you also run the worker outside Docker; compose sets it for `review-worker` itself.
2. `apps/review-service/reviewers.json` with the reviewer entries and a viewer-only entry for `svc-f5-memory` (see [F5 memory adapter](#f5-memory-adapter-read-only-service-identity)). Put that entry's plain token in `F5_VIEWER_TOKEN` in `apps/review-service/.env`.
3. `services/f2-investigation/.env` (Groq key, the same file `investigate` uses) and `services/f3-correlation/correlation_agent/.env`.
4. The agents base image `observa-agents:local`, which the root compose builds for `investigate`.

The standalone demo uses port 8095 as well. Stop it first, without `-v`, so its data survives:

```sh
docker compose -f apps/review-service/compose.yaml down
```

Then, from the repository root:

```sh
docker compose up --build -d review review-worker review-reinvestigate review-ingest reset-control
```

WARNING: this command starts the review services, reset controller and what they depend on (`memory-init`). A plain `docker compose up` in the root starts the whole `observa` project, including the dummy-app stack (ports 8000-8003, 8090, ...) and the F1-F4 services, which call Groq. Do not run it while a separate dummy-app demo is live.

Known issues and host notes:

- **The telemetry network.** In the `observa` project, `alerts`, `investigate` and `review-reinvestigate` join the included dummy app's `observability` network key (`observa_observability`, where its Loki, Prometheus and Jaeger live). No other key may use that Docker name. An earlier layout defined a second key, `telemetry`, with the same name: `docker compose config` accepted it, but `up` failed with `network observa_observability was found but has incorrect label com.docker.compose.network`. Before that, F1's own `telemetry` network was external, which made `docker compose config` fail with `networks.telemetry conflicts with imported resource`. F1 run on its own (`docker compose -f services/f1-alerts/docker-compose.yml up`) still uses its external `telemetry` network, `observa-dummy_observability`; `services/f1-alerts/compose.integrated.yaml` moves it onto `observability` only in the root project.
- **Image versions.** `observa-review-agents:local` moves three packages of the agents base image: `httpx` 0.29.0 to 0.28.1, `openai` 3.60.0 to 3.3.0 and `jiter` 0.19.0 to 0.14.0. `instructor` 1.17.0 (the F6 interpreter) needs `jiter<0.15`, while `openai` 3.60.0 needs `jiter>=0.16`, so they cannot coexist and `pip check` would fail. LangChain stays on the base image version; LangGraph is pinned to 1.2.24 for the F7 reports lock. Compose builds the investigate base before review-reinvestigate through agents_base, preventing use of an older agents image. A live F6 smoke test reached F2, but Groq returned HTTP 413 for the selected incident context.
- **File ownership (all hosts).** The review services, `investigate`, `recommend` and `memory-init` run as uid 10001, so the run folders under `/runs` and the F5 database under `/memory` stay writable for every service that writes them; the pipeline publishes its run files with mode 0644. Docker Desktop on Windows and macOS does not hide this: it keeps the Linux owner and mode that a container sets on a bind-mounted file (root-run workers once left 0600 run files, 0755 run folders and a 0644 F5 database that uid 10001 could not read or write: `Permission denied` in `review-ingest`, `attempt to write a readonly database` for F5). Before the first start, and after upgrading from a layout where `investigate` or `memory-init` ran as root, make the two bind mounts that uid 10001 writes owned by it. Run this from the repository root, the directory that holds the root `compose.yaml` (the paths are relative to it): `sudo chown -R 10001 data services/f3-correlation/correlation_agent/runs`. `data` is bind-mounted at `/memory` and written by `review-worker`; `services/f3-correlation/correlation_agent/runs` is bind-mounted at `/runs` and written by `review-reinvestigate` and `review-ingest`. Root-owned files already created there are covered by the same command. The named volume `review-data` (at `/data`) is Docker-managed and already owned by 10001, so it needs no chown.

The integrated project keeps its reviews in the new `observa_review-data` volume. The demo data in `observa-review_review-data` is left alone.

Testing the integrated run:

- **In-process E2E (default suite).** `apps/review-service/tests/e2e/test_integrated_loop.py` runs the loop on the real teammate code without Docker or network: ingest from a temporary run folder, approve into the real F5 memory (read back through the app with the `svc-f5-memory` viewer token, then `check_memory`), and request changes through the fake interpreter and the real F2 `Orchestrator` (stub signal agents, scripted F3, F4 with `use_llm=False`) to v2 and its approval. It skips itself when `langgraph`, `recommendation_agent` or `observa.f5_memory` cannot be imported. Run `pytest apps/review-service/tests/e2e` from the repository root, or inside `observa-review-agents:local` where every dependency is present.
- **Stack E2E (opt-in).** `apps/review-service/tests/e2e/test_stack_loop.py` drives the running root compose stack with real Groq calls, so it is skipped unless `RUN_STACK_E2E=1`. Set `STACK_REVIEWER_TOKEN` to a reviewer token (never committed) and, if the review service is not on the default, `STACK_REVIEW_URL` (default `http://127.0.0.1:8095`). It waits up to 15 minutes for an ingested report, approves it and expects `memory_sync_status == "stored"`, then requests changes on a second report and waits up to 30 minutes for v2 or a visible `revision_failed`, failing on any other failed delivery. It spends Groq quota: run it deliberately.

## Run without Docker

Use Python 3.12. Run these from the repository root.

```sh
python -m venv .venv-review
.venv-review/Scripts/python -m pip install -r apps/review-service/requirements.lock      # bin/python on Linux/macOS
.venv-review/Scripts/python -m pip install --no-deps -e ./services/f2-investigation -e ./libs/f7-reports -e ./libs/f6-hitl -e "./apps/review-service[test,f6]"
cd apps/review-service
../.venv-review/Scripts/python -m observa_review_service.seed --bundles payments_v1 db_exhaustion bad_deployment
../.venv-review/Scripts/uvicorn observa_review_service.app:create_app --factory --host 127.0.0.1 --port 8095
../.venv-review/Scripts/python -m observa_review_service.worker --loop      # in a second terminal
```

Use `python -m observa_review_service.worker --once` to deliver everything that is due and exit.

## Reviewer tokens

`reviewers.json` holds sha256 hashes, never tokens. Generate a token, keep it somewhere safe, and store its hash:

```sh
python -c "import secrets; print(secrets.token_urlsafe(24))"                                   # the token you sign in with
python -c "import hashlib, sys; print(hashlib.sha256(sys.argv[1].encode()).hexdigest())" <token>  # goes into reviewers.json
```

```json
{"reviewers": [{"reviewer_id": "rev-ahmed", "display_name": "Ahmed (SRE)", "roles": ["reviewer", "viewer"],
                "token_sha256": "<64 hex characters>"}]}
```

- **`viewer`** can read reports.
- **`reviewer`** can also approve or request changes. In the root integrated demo, a reviewer sees **Reset** in the fixed top navigation; a viewer does not.

API clients send `Authorization: Bearer <token>`. The dashboard signs you in with the same token and keeps a signed, HttpOnly session cookie. Every form also carries a CSRF token. Without a `reviewers.json` file, reads stay open on localhost and nobody can decide.

### Reset the integrated demo from the dashboard

The **Reset** button appears in the fixed top navigation throughout the report dashboard when signed in with a reviewer token and running the root integrated Compose stack with `reset-control`. It is not available in the standalone review demo. The form asks for the same reviewer's token again and the exact phrase `RESET ALL DEMO DATA`; opening the dialog does not erase anything. Once submitted, a progress page follows the stop, clear and restart stages. Do not submit a reset while you need any existing demo data.

This reset removes F1 incident state and reports, F2/F3/F4 run files, F6/F7 reports and decisions, F5 approved memory, checkout PostgreSQL data, saved Prometheus/Loki telemetry and generated ground-truth files. It restarts the integrated project with empty data. It keeps source code, `.env` files, API keys and reviewer tokens. All holders of a reviewer token can reset the shared demo; if they use the same token, the service treats them as the same reviewer identity.

The reset restarts existing containers, so old `docker compose logs` entries and Docker image caches can remain. They are not used to rebuild incident reports or memory.

`reset-control` needs Docker socket access to coordinate the containers. Use this feature only in a trusted local demo environment; the service has no host port. The web service itself does not mount the Docker socket. Restarting with `docker compose down` keeps saved data; `down -v` removes named volumes but does not clear bind-mounted incident reports, run files or F5 memory.

### F5 memory adapter (read-only service identity)

F5 reads `/api/v1/reports/{id}/versions/{v}` and `/api/v1/reports/{id}/review` with its own viewer-only token. Generate a token, hash it with the same command as above, and add an entry with only the `viewer` role (see `reviewers.example.json`):

```json
{"reviewer_id": "svc-f5-memory", "display_name": "F5 memory adapter (read-only)", "roles": ["viewer"],
 "token_sha256": "<sha256 of the F5 token>"}
```

The plain token (not the hash) goes into F5's `F5_VIEWER_TOKEN` setting. This identity can read every report route but gets 403 on a decision.

F5 errors that retrying cannot fix (a wrong or revoked token, a missing or unapproved version) mark the approval delivery `failed` at once. After you correct the cause, for example `F5_VIEWER_TOKEN`, requeue the event with `POST /internal/v1/outbox/{event_id}/retry` and the service token.

## How a review goes

1. A version arrives through `POST /internal/v1/reports` or the seed command, and waits in **pending review**.
2. **Approve** records the decision for exactly that version. The worker hands it to F5, and the badge goes from `pending` to `stored`. If F5 is down, it shows `failed` and can be retried with `POST /internal/v1/outbox/{event_id}/retry`.
3. **Request changes** needs written feedback. The worker interprets it:
   - **Unclear feedback** → *clarification needed*. Nothing is re-investigated, and the reviewer decides again.
   - **Clear feedback** → a targeted F2 follow-up. Its revision becomes **vN+1**, pending review, and the older version is marked *superseded*.
   - **Failed revision** → *revision failed*. vN stays current, and the reviewer can still approve it explicitly.
4. After `MAX_REVIEW_CYCLES` rounds, a further change request is still recorded, but the cycle stops in *limit reached* and nothing is dispatched.

Two features are reviewable now: decisions use an `Idempotency-Key`, and a stale version or a competing decision gets `409 VERSION_CONFLICT`. Every error body is the contract `ErrorEnvelope`.

## API

| Method and path | Auth | Purpose |
| --- | --- | --- |
| `GET /api/v1/reports[/{id}[/versions[/{v}[/report.md]]]]` | viewer | Reports, history, exact versions, Markdown export |
| `POST /api/v1/reports/{id}/versions/{v}/decisions` | reviewer + `Idempotency-Key` | `{"decision": "approve" \| "request_changes", "feedback": ...}`: 201 new, 200 replay |
| `GET /api/v1/reports/{id}/review` | viewer | Cycles, decisions, interpreted feedback, re-investigations, memory sync, limit |
| `POST /internal/v1/reports` | service token | Publish F1–F4 inputs (`ReportInputs`) as the next version |
| `POST /internal/v1/reports/{id}/revisions` | service token | F2's revised inputs for a re-investigating cycle |
| `POST /internal/v1/reinvestigations/{request_id}/failed` | service token | F2 could not revise |
| `POST /internal/v1/outbox/{event_id}/retry` | service token | Requeue a failed event |

The interactive schema is at http://127.0.0.1:8095/docs.

## Groq interpretation

The default `INTERPRETER=fake` is a deterministic keyword mapper, and the tests use it.

For real interpretation, set `INTERPRETER=groq` and `GROQ_API_KEY` in `.env`. Groq output must validate against the `InterpretedFeedback` schema and may only name findings, causes, recommendations, signals or services of the reviewed version. instructor feeds validation errors back up to 2 times. If the output is still invalid, the feedback is marked inconclusive and the raw output is kept. Groq outages and rate limits are retried by the outbox. Reviewer text is treated as data: it can never approve a report or call a tool.

## Tests

From the repository root:

```sh
.venv-review/Scripts/python -m pytest -q -p no:cacheprovider --rootdir=. libs/f7-reports/tests libs/f6-hitl/tests apps/review-service/tests
```

`--rootdir` matters: each package has its own pytest settings. The end-to-end loop is `apps/review-service/tests/e2e/`. On Windows, add `--basetemp=<a folder you own>` if pytest can't use the default temp folder.
