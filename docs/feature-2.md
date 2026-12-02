# F2: Multi-Signal Investigation

F2 investigates an F1 incident through **three signal agents**: logs, metrics and traces. It produces supported observations, signal status and explicit missing-evidence entries for F3. It does not approve reports or decide the final cause.

## Input and processing

The `investigate` worker reads an F1 incident and its retained evidence. The logs agent reviews abnormal events, the metrics agent reviews measured changes, and the traces agent reviews failed or slow spans. Each finding points back to evidence. A signal may be `partial` or `inconclusive` when the captured data cannot establish an answer.

F3 can ask F2 a focused follow-up question. A reviewer change request through F6 can also trigger F2's [follow-up method](../services/f2-investigation/observa_investigation/orchestrator.py), followed by new F3 and F4 passes. This is a follow-up on the existing incident, not a new fault injection. Follow-ups may query live Loki or Prometheus for the incident window when retained evidence is insufficient; old telemetry can expire.

The three agents live under [services/f2-investigation/agents](../services/f2-investigation/agents/) and are coordinated by [observa_investigation](../services/f2-investigation/observa_investigation/).

## Output and where to look

The integrated worker saves investigation JSON under `services/f3-correlation/correlation_agent/runs/<incident-id>/f2/`. The result has `logs_output`, `metrics_output`, `traces_output`, `missing_evidence` and a run ID. A final incident can also have a separate peak-impact investigation.

Set `GROQ_API_KEY` in `services/f2-investigation/.env` for the model-backed agents, then use the root Compose command in the [README](../README.md). Watch `docker compose logs -f --tail 20 investigate` and open the new incident's `f2/` folder. [Completed and partial examples](../services/f2-investigation/fixtures/) show the output shape; they are test data, not your live result.

See the [F2 component guide](../services/f2-investigation/README.md) for a standalone investigation command.
