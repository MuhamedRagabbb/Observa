# F5 · Incident memory

F5 stores a report **only after a reviewer approves that exact version**. F3 and F4 can then search approved reports for context on later incidents. A historical match is a lead to inspect, not proof of the current cause.

## Run in the full demo

Follow the [root quick start](../../README.md#quick-start-windows-powershell). The root Compose stack starts `memory-init` to create `data/incident-memory-v3.sqlite3`, and `review-worker` saves approved reports there. F5 does not need a Groq key. `docker compose down` keeps the database.

To add an incident to memory, open the [Review UI](http://127.0.0.1:8095/ui), sign in with your reviewer token, open a pending final report, and choose **Approve**. The review page shows whether the memory sync was stored or failed.

## Inspect saved incidents

After installing the package with `python -m pip install -e services/f5-memory`, run from the repository root:

```powershell
python -m observa.f5_memory --db data/incident-memory-v3.sqlite3 search "payment failure" --service payments-service
python -m observa.f5_memory --db data/incident-memory-v3.sqlite3 history INC-your-incident-id
```

`search` returns similar approved incidents; `history` lists approved versions for one incident. For the data F5 stores and how it is used, see the [F5 feature guide](../../docs/feature-5.md).
