# F1: Alert Detection and Grouping

F1 watches the checkout demo's telemetry and turns sustained abnormal readings into an **incident**. It groups alerts that have evidence of a relationship. It does not decide the root cause; that is F3's job.

## Input and processing

- Prometheus supplies metrics such as error rates, latency and database pool usage.
- Loki supplies application logs; Jaeger supplies traces that can connect failed calls across services.
- The `alerts` worker polls these sources, applies thresholds and confirmation periods, and records telemetry gaps instead of treating missing data as healthy.
- Related alerts receive one stable `INC-...` incident ID. The incident starts `open` and becomes `resolved` after the attached alerts recover.

The detector's rules and grouping logic are in [engine.py](../services/f1-alerts/observa_alerts/engine.py), its source queries in [collect.py](../services/f1-alerts/observa_alerts/collect.py), and thresholds in [config.json](../services/f1-alerts/config.json).

## Output and where to look

F1 writes `services/f1-alerts/reports/index.md` and a directory per incident. The incident's `incident.json` contains the summary, affected services, alerts, evidence references and current state. The `snapshots/` directory preserves incident revisions; `evidence/` holds retained logs, metrics and traces. F2 reads these saved files rather than the operator's fault labels.

With the full stack running, inject **Payment Errors / 503 / 120 seconds** at `http://127.0.0.1:8090/`, then run `docker compose logs -f --tail 20 alerts` from the repository root. Find the new `INC-...` in the report index. Detection and recovery take time because F1 waits for sustained readings. F1 needs no Groq key.

See the [F1 component guide](../services/f1-alerts/README.md) for the exact rules and evidence format.
