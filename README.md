# OBSERVA

OBSERVA is a local incident investigation demo. A checkout application produces traffic, logs, metrics, and traces. OBSERVA detects failures, investigates the evidence, suggests a likely cause and possible remedies, and creates a report for a human reviewer. The reviewer can approve a report or request another investigation. Approved reports become searchable incident memory.

## What runs

```text
Storefront + traffic generator + fault injector
                 │
                 ▼
        Prometheus / Loki / Jaeger
                 │
                 ▼
F1 alerts and incident grouping
                 │
                 ▼
F2 logs + metrics + traces investigation
                 │
                 ▼
F3 correlation ──► F4 recommendations
                           │
                           ▼
                   F7 versioned report
                           │
                           ▼
                     F6 human review
                      │           │
                 Approve      Request changes
                      │           │
                 F5 memory     F2 follow-up → F3 → F4 → new F7 version
```

F4 proposes actions; it does not change the checkout application. F6's **Request changes** runs a targeted F2 follow-up against an existing incident, followed by F3 and F4. It is not a fresh fault injection or a full restart of the original investigation.

The root [compose.yaml](compose.yaml) starts the complete demo. The Compose files inside components are for running those components separately; you do not need them for the full demo.

## Repository layout

The repository is a monorepo: runnable applications in `apps/`, the pipeline's agent services in `services/`, and shared Python libraries in `libs/`. The root `compose.yaml` includes the component Compose files and wires them into one stack.

```text
apps/
  dummy-app/          Storefront, checkout services, traffic generator, fault injector and operator page
  review-service/     Review UI and API: F7 report pages, F6 human review, sign-in, demo reset
services/
  f1-alerts/          F1 alert detection and incident grouping
  f2-investigation/   F2 logs, metrics and traces agents, and the reviewer-requested follow-up worker
  f3-correlation/     F3 cross-signal correlation (its runs/ folder holds every incident's F2/F3/F4 files)
  f4-recommendations/ F4 evidence-backed recommendations
  f5-memory/          F5 incident knowledge memory
libs/
  f6-hitl/            F6 review gate: reviewers, decisions, feedback cycles
  f7-reports/         F7 report assembly and versioned report storage
  testkit/            Shared test helpers
docs/                 Feature guides (feature-1.md … feature-7.md) and architecture decisions (adr/)
fixtures/             Sample incident and evidence data for tests
scripts/              Reviewer-token and development-install helpers
```

## Before you start

- Install and start Docker Desktop with Docker Compose v2.
- Have a Groq API key for the LLM-backed F2 and F3 steps. You can use different keys for different services.
- Open PowerShell in the repository root (the folder containing this README and `compose.yaml`).
- Make sure ports `8000`, `8090`, `8095` and `5433` are available. The checkout database is published on `5433` (set by `POSTGRES_PORT` in the start command) so it does not clash with a local PostgreSQL on `5432`.

Keep all tokens and API keys on your own machine. The `.env` files and `reviewers.json` are ignored by Git. Do not paste secrets into an issue, commit, or chat.

## 1. Configure the Groq keys

Create these two files, each containing a line with your key:

| File | Used by |
| --- | --- |
| `services/f2-investigation/.env` | F2's logs, metrics, and traces agents; also the F2 follow-up worker |
| `services/f3-correlation/correlation_agent/.env` | F3's correlation agent |

```dotenv
GROQ_API_KEY=your_real_key_here
```

F4's main recommendation worker uses the F2 key by default. If you want it to use its own key, create `services/f4-recommendations/recommendation_agent/.env` with the same `GROQ_API_KEY=...` line. The F4 pass inside a reviewer-requested follow-up currently uses the F2 worker's environment, even if you set a separate F4 key for the main worker. F1, F5, and F7 do not need Groq keys for their main work.

## 2. Create your reviewer token

Run **one command** in PowerShell from the repository root:

```powershell
powershell -ep Bypass -File .\scripts\create-reviewer-token.ps1
```

The `-ep Bypass` option applies only to this PowerShell process, so it works when Windows blocks direct `.ps1` execution without changing your permanent execution policy. The script prints the token you enter on the review sign-in page. On a fresh clone it also stores the token in `apps/review-service/.env.local-reviewer` and its hash in `apps/review-service/reviewers.json`. If those files already exist, it shows the matching saved token without rotating it. This script handles **only the human reviewer token**; it does not touch Groq keys or internal service credentials. Keep the token private.

## 3. Configure internal review credentials

The full stack also uses separate machine-to-machine credentials. These are not the reviewer token. Copy `apps/review-service/.env.example` to `apps/review-service/.env`, then set `SESSION_SECRET`, `SERVICE_TOKEN`, its matching `SERVICE_TOKEN_SHA256`, and `F5_VIEWER_TOKEN`. Add a viewer-only `svc-f5-memory` entry to `apps/review-service/reviewers.json` with the hash of `F5_VIEWER_TOKEN`. The [review service setup](apps/review-service/README.md#integrated-run-root-compose) has the exact example and hash command. You do this once; keep any existing valid values on a machine that is already configured.

The review service starts with `INTERPRETER=fake`, a predictable keyword parser. For optional Groq-based interpretation of written feedback, set `INTERPRETER=groq` and your own `GROQ_API_KEY=...` in `apps/review-service/.env`. This key is only for F6's interpreter. The root Compose stack selects the real F5 sink and F2 follow-up worker automatically.

## 4. Start the complete project

After configuring the keys and review access, start Docker Desktop and run this command in PowerShell from the repository root:

```powershell
$env:POSTGRES_PORT=5433; docker compose up -d --build
```

This command checks the Compose configuration, builds the images, and starts the stack in the background. To see service status afterward, run `docker compose ps` if needed. Wait for the checkout services and `review` to become healthy. `db-migrate` and `memory-init` are one-time jobs, so `Exited (0)` is expected for them. If a service exits with an error, read its logs:

```powershell
docker compose -f compose.yaml logs --tail 80 SERVICE_NAME
```

Replace `SERVICE_NAME` with the name shown by `docker compose ps`, for example `review`, `review-worker`, `investigate`, or `alerts`.

| Page | Address | What you see |
| --- | --- | --- |
| Dummy app (storefront) | http://127.0.0.1:8000/ | The checkout application |
| Operator | http://127.0.0.1:8090/ | Service health and fault injection |
| Review UI | http://127.0.0.1:8095/ui | Incident reports and review decisions |
| Review API docs | http://127.0.0.1:8095/docs | API endpoints |
| Grafana | http://127.0.0.1:3000/ | Metrics and dashboards |
| Jaeger | http://127.0.0.1:16686/ | Traces |

### Sign in to the Review UI

1. Open http://127.0.0.1:8095/ui. Without a session you are sent to the sign-in page.
2. Enter your reviewer token, `<your-reviewer-token>`: the value `create-reviewer-token.ps1` printed in step 2 (on a fresh clone it is also saved in `apps/review-service/.env.local-reviewer`).
3. Click **Sign in**. A reviewer can approve reports, request changes and use **Reset**; a viewer-only token can read but not decide.

The token is checked against the SHA-256 hashes in `apps/review-service/reviewers.json`; the plain token is never stored there. Never commit a real token, and run the script again on each machine rather than sharing one.

On a narrow screen the navigation (Reports, API, Reset, Sign out) is behind the menu button at the top right.

The root stack starts a traffic generator automatically. Some reports might already be present from previous runs; find your new report by its incident ID and creation time. If you previously started the dummy app or F1/F2 in separate Compose projects, stop those projects first to avoid port conflicts or duplicate processing.

## 5. Walk through F1–F7

1. **Check the application.** Open the storefront and the operator. Wait until the checkout services show **Healthy** in the operator.
2. **Create a failure.** In the operator, choose **Manual fault injection → Payment Errors**, set the status to **503 Service Unavailable**, set the duration to **120 seconds**, and click **Inject fault**. The traffic generator sends checkout requests automatically.
3. **F1 detects and groups alerts.** Follow its logs with `docker compose -f compose.yaml logs -f --tail 20 alerts`. A new `INC-...` incident should appear under `services/f1-alerts/reports/`. Detection takes time; the report may have an initial and a final phase after the fault ends.
4. **F2 investigates three signals.** Read `docker compose -f compose.yaml logs -f --tail 20 investigate`. Its results are in `services/f3-correlation/correlation_agent/runs/<incident-id>/f2/`. Check the status and missing-evidence fields: `partial` means some evidence was unavailable, not that the whole run was fabricated.
5. **F3 and F4 analyze the result.** The same `investigate` worker runs F3; the `recommend` worker runs F4. Their output is in the adjacent `f3/` and `f4/` folders. F3 can report uncertainty, and F4 can return no validated recommendation when the evidence is insufficient.
6. **F7 publishes a report.** `review-ingest` sends the run to the review service. Open the review UI and find the new incident. Sign in with the token printed by `create-reviewer-token.ps1` (also saved in `.env.local-reviewer` on a fresh clone). The report shows the incident timeline, signal findings, likely cause or uncertainty, recommendations, and evidence gaps. A new version remains a draft until a reviewer decides.
7. **F6 records a human decision.** Open that report and choose **Approve** after reading it. `review-worker` then writes the approved version to **F5 incident memory**. Watch `docker compose -f compose.yaml logs -f --tail 20 review-worker` and check that the review page shows the memory sync as stored. F5 can later supply similar approved incidents as context to F3/F4; it does not automatically approve future reports.

To test the other F6 path, use a **different pending report** and choose **Request changes**. With `INTERPRETER=fake`, write a specific English request that names a signal or service, for example: `Reinvestigate traces for payments-service and verify failed spans.` The interpreter must identify a target before the real follow-up can start. If it cannot, the cycle shows `clarification_needed`. If it can, `review-reinvestigate` runs F2 follow-up, F3, and F4, and F7 should publish a new draft version if all stages succeed. Review that new version separately. This path currently has live LLM failures described below, so a new version is **not guaranteed** yet.

## Where the data goes

| Data | Location |
| --- | --- |
| F1 incidents and retained evidence | `services/f1-alerts/reports/` |
| F2/F3/F4 run files | `services/f3-correlation/correlation_agent/runs/<incident-id>/f2/`, `f3/`, and `f4/` |
| Review reports, versions, decisions, and outbox | Docker volume `observa_review-data`, SQLite file `review.sqlite3` |
| Approved F5 memory | `data/incident-memory-v3.sqlite3` |
| Storefront orders, inventory, and payments | Three databases in the Docker PostgreSQL service |

The cards on the review page are generated from the review database using the templates in `apps/review-service/observa_review_service/ui/templates/`; they are not separate HTML files in the repository. `apps/review-service/fixtures/` contains sample data for tests and the standalone review demo.

## Known issues and limits

- A previous live end-to-end run confirmed fault injection → F1 → F2/F3/F4 → F7 → F6 approval → F5 storage. The F2 result was `partial` because some evidence was missing.
- A live **Request changes** follow-up reached the real investigation pipeline but Groq returned HTTP 413 (request too large), so it did not publish a new report version. The LLM input needs a size limit and a regression test.
- A separate live F3 run received Groq HTTP 400 for an invalid tool call. The F3 decision path needs more robust validation or recovery.
- `INTERPRETER=fake` matches explicit targets and keywords; it cannot understand arbitrary natural-language feedback. `INTERPRETER=groq` is optional and needs its own key.

## Run the tests

Install every package into one virtual environment, then run the suites from the **repository root**:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
powershell -ep Bypass -File .\scripts\dev-install.ps1 -Python .\.venv\Scripts\python.exe
.\.venv\Scripts\python.exe -m pytest apps/review-service/tests -q
.\.venv\Scripts\python.exe -m pytest libs/f7-reports/tests -q
```

Run the review-service tests from the root, not from `apps/review-service/`: there, a local `reviewers.json` turns sign-in on and UI tests fail for the wrong reason.

## Stop without deleting your data

```powershell
docker compose -f compose.yaml down
```

This stops the containers and keeps the named volumes and incident files. `down -v` also deletes the named volumes, including review decisions and the checkout database.

For a complete fresh demo, sign in to the integrated report dashboard at `http://127.0.0.1:8095/ui` with a reviewer token and choose **Reset** in the fixed top navigation. Re-enter your token and type `RESET ALL DEMO DATA` to confirm. The button clears incidents, reports, reviews, F5 memory, demo app data and saved telemetry, then restarts the services. It keeps the code, `.env` files and tokens. A viewer-only token cannot reset. The local `reset-control` service needs Docker socket access and is not part of the standalone review demo. Unlike `down -v`, the button also clears bind-mounted reports, run files and F5 memory.

## Feature explanations

Start with these short English guides for each feature. The component READMEs contain implementation and standalone-run details.

| Feature | Guide |
| --- | --- |
| F1 · Alert detection and grouping | [F1 explanation](docs/feature-1.md) |
| F2 · Multi-signal investigation | [F2 explanation](docs/feature-2.md) |
| F3 · Cross-signal correlation | [F3 explanation](docs/feature-3.md) |
| F4 · Evidence-backed recommendations | [F4 explanation](docs/feature-4.md) |
| F5 · Incident knowledge memory | [F5 explanation](docs/feature-5.md) |
| F6 · Human review and feedback | [F6 explanation](docs/feature-6.md) |
| F7 · Versioned incident reports | [F7 explanation](docs/feature-7.md) |

For deeper component instructions, see [F1](services/f1-alerts/README.md), [F2](services/f2-investigation/README.md), [F3](services/f3-correlation/README.md), [F4](services/f4-recommendations/README.md), and [review service/F6/F7](apps/review-service/README.md).
