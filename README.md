# OBSERVA

OBSERVA is a local incident investigation demo. A checkout application produces traffic, logs, metrics, and traces. OBSERVA detects failures, investigates the evidence, suggests a likely cause and possible remedies, and creates a report for a human reviewer. The reviewer can approve a report or request another investigation. Approved reports become searchable incident memory.

## Quick start (Windows PowerShell)

Install and start Docker Desktop with Compose v2. Run commands from this repository root (the folder containing `compose.yaml`). Keep ports `8000`, `8090`, `8095`, and `5433` free.

### 1. Add Groq keys

Create the following `.env` files yourself. Put one line in each file, using the key you want for that feature:

```dotenv
GROQ_API_KEY=your_key_here
```

| Feature | File | Required? |
| --- | --- | --- |
| F2 investigation | `services/f2-investigation/.env` | Yes |
| F3 correlation | `services/f3-correlation/correlation_agent/.env` | Yes |
| F4 recommendations | `services/f4-recommendations/recommendation_agent/.env` | Optional; uses F2's key if absent |
| F6 feedback interpretation | `apps/review-service/.env` | Optional; set `INTERPRETER=groq` and `GROQ_API_KEY=...` only if you want Groq to interpret written feedback. The default `INTERPRETER=fake` needs no key. |

Using separate keys for F2, F3, and F4 is recommended so you can manage their usage separately. F6 can also have its own key when enabled. If you configure **only F2 and F3**, the main F4 worker and F4 in reviewer follow-ups use **F2's key as a fallback**; no key is copied to F4's file. F1, F5, and F7 do not need Groq keys for their main work.

### 2. Set up review credentials once

```powershell
powershell -ep Bypass -File .\scripts\setup-local.ps1
```

This creates the reviewer sign-in token and the internal service credentials locally. It prints the reviewer token for the Review UI and saves it in `apps/review-service/.env.local-reviewer` on a fresh clone. It **does not read, create, copy, or change Groq keys**. If you want Groq-based F6 interpretation, add its settings to `apps/review-service/.env` after this step.

### 3. Start the full demo

```powershell
docker compose up --build -d
docker compose ps
```

The first build can take a while. Wait for the checkout services and `review` to become healthy. `db-migrate` and `memory-init` are one-time jobs, so `Exited (0)` is expected.

### Open the apps

| Page | Address |
| --- | --- |
| Dummy app (storefront) | [http://127.0.0.1:8000/](http://127.0.0.1:8000/) |
| Operator | [http://127.0.0.1:8090/](http://127.0.0.1:8090/) |
| Review UI | [http://127.0.0.1:8095/ui](http://127.0.0.1:8095/ui) |
| Review API docs | [http://127.0.0.1:8095/docs](http://127.0.0.1:8095/docs) |
| Grafana | [http://127.0.0.1:3000/](http://127.0.0.1:3000/) |
| Jaeger | [http://127.0.0.1:16686/](http://127.0.0.1:16686/) |

Sign in to the Review UI with the reviewer token from step 2.

**Already set up?** Use `docker compose up -d`. To stop without deleting data, use `docker compose down`. If a service fails, run `docker compose ps` and `docker compose logs --tail 80 SERVICE_NAME`.

Keep `.env` files and tokens private. For component-specific setup, see the [review service guide](apps/review-service/README.md#integrated-run-root-compose).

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
docs/                 Feature guides (feature-1.md … feature-7.md) and architecture decisions (adr/)
scripts/              Local setup and development-install helpers
```

## Walk through F1–F7

1. **Check the application.** Open the storefront and the operator. Wait until the checkout services show **Healthy** in the operator.
2. **Create a failure.** In the operator, choose **Manual fault injection → Payment Errors**, set the status to **503 Service Unavailable**, set the duration to **120 seconds**, and click **Inject fault**. The traffic generator sends checkout requests automatically.
3. **F1 detects and groups alerts.** Follow its logs with `docker compose -f compose.yaml logs -f --tail 20 alerts`. A new `INC-...` incident should appear under `services/f1-alerts/reports/`. Detection takes time; the report may have an initial and a final phase after the fault ends.
4. **F2 investigates three signals.** Read `docker compose -f compose.yaml logs -f --tail 20 investigate`. Its results are in `services/f3-correlation/correlation_agent/runs/<incident-id>/f2/`. Check the status and missing-evidence fields: `partial` means some evidence was unavailable, not that the whole run was fabricated.
5. **F3 and F4 analyze the result.** The same `investigate` worker runs F3; the `recommend` worker runs F4. Their output is in the adjacent `f3/` and `f4/` folders. F3 can report uncertainty, and F4 can return no validated recommendation when the evidence is insufficient.
6. **F7 publishes a report.** `review-ingest` sends the run to the review service. Open the review UI and find the new incident. Sign in with the token printed by `setup-local.ps1` (also saved in `.env.local-reviewer` on a fresh clone). The report shows the incident timeline, signal findings, likely cause or uncertainty, recommendations, and evidence gaps. A new version remains a draft until a reviewer decides.
7. **F6 records a human decision.** Open that report and choose **Approve** after reading it. `review-worker` then writes the approved version to **F5 incident memory**. Watch `docker compose -f compose.yaml logs -f --tail 20 review-worker` and check that the review page shows the memory sync as stored. F5 can later supply similar approved incidents as context to F3/F4; it does not automatically approve future reports.

To test the other F6 path, use a **different pending report** and choose **Request changes**. With `INTERPRETER=fake`, write a specific English request that names a signal or service, for example: `Reinvestigate traces for payments-service and verify failed spans.` The interpreter must identify a target before the real follow-up can start. If it cannot, the cycle shows `clarification_needed`. If it can, `review-reinvestigate` runs F2 follow-up, F3, and F4, and F7 should publish a new draft version if all stages succeed. Review that new version separately.

## Where the data goes

| Data | Location |
| --- | --- |
| F1 incidents and retained evidence | `services/f1-alerts/reports/` |
| F2/F3/F4 run files | `services/f3-correlation/correlation_agent/runs/<incident-id>/f2/`, `f3/`, and `f4/` |
| Review reports, versions, decisions, and outbox | Docker volume `observa_review-data`, SQLite file `review.sqlite3` |
| Approved F5 memory | `data/incident-memory-v3.sqlite3` |
| Storefront orders, inventory, and payments | Three databases in the Docker PostgreSQL service |

The cards on the review page are generated from the review database using the templates in `apps/review-service/observa_review_service/ui/templates/`; they are not separate HTML files in the repository. `apps/review-service/fixtures/` contains sample data for the standalone review demo.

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

For deeper component instructions, see [F1](services/f1-alerts/README.md), [F2](services/f2-investigation/README.md), [F3](services/f3-correlation/README.md), [F4](services/f4-recommendations/README.md), [F5](services/f5-memory/README.md), and [review service/F6/F7](apps/review-service/README.md).
