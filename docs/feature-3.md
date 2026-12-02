# F3: Cross-Signal Correlation

F3 combines F2's log, metric and trace findings with F1's incident history to propose a **probable origin** and explain observed effects. It can report uncertainty or request more evidence. Its assessment is a reasoned hypothesis, not proof that a fix worked.

## Input and processing

The same `investigate` worker runs F3 after F2. F3 receives the current investigations, alert and dependency history, and any matching approved F5 incidents. Historical matches provide context but cannot replace current evidence. A probable cause requires direct support from two distinct signal types on the named service and snapshot. If that standard is not met, F3 can ask F2 a targeted question; the normal worker bounds this loop.

The model and decision logic are in [agent](../services/f3-correlation/correlation_agent/agent/), and the integrated worker is [docker/run.py](../services/f3-correlation/correlation_agent/docker/run.py). F3 uses a Groq key from `services/f3-correlation/correlation_agent/.env`; it can differ from F2's key.

## Output and where to look

F3 writes `f3/output.json` and the readable `f3/output.md` inside `services/f3-correlation/correlation_agent/runs/<incident-id>/`. An `.initial` copy preserves the opening assessment while the ordinary `output` files can advance to the final assessment after F1 records recovery. Internal retry checkpoints live in `f3/.state/`.

After injecting a fault, watch `docker compose logs -f --tail 20 investigate`, then open `f3/output.md` for the new incident. Check its cited evidence and missing-evidence section. A live telemetry incident previously received a Groq HTTP 400 invalid tool-call response; F3 can therefore finish inconclusively even when other parts of the pipeline are running.

See the [F3 component guide](../services/f3-correlation/README.md) for report details and manual use.
