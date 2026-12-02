# F4: Evidence-Backed Recommendations

F4 suggests possible incident responses and ranks the options that pass its evidence checks. It **does not execute fixes**, change the checkout services, or approve a report.

## Input and processing

The `recommend` worker waits for F3's published correlation result. F4 uses the proposed cause, the incident's retained F1 evidence and optional approved F5 history to generate, validate and rank recommendations. Each option includes its intended action, evidence, verification idea and caveats. If the evidence is insufficient, the result can contain no validated remediation instead of inventing one.

The [recommendation pipeline](../services/f4-recommendations/recommendation_agent/agent/pipeline.py) implements the analysis; [docker/watch.py](../services/f4-recommendations/recommendation_agent/docker/watch.py) runs it automatically in the root stack.

## Output and where to look

F4 writes `f4/output.json` and `f4/output.md` beside F2 and F3 under `services/f3-correlation/correlation_agent/runs/<incident-id>/`. F7 later includes the recommendations and any limitations in its reviewable report. Watch `docker compose logs -f --tail 20 recommend` after F3 publishes a result.

The main F4 worker uses F2's `GROQ_API_KEY` by default. To give that worker a different key, create `services/f4-recommendations/recommendation_agent/.env`. Set `F4_USE_LLM=0` for rule-based generation without a model. The F4 pass triggered by an F6 reviewer follow-up currently inherits the F2 worker's key, regardless of the main F4 override.

See the [F4 component guide](../services/f4-recommendations/README.md) for stages and tests.
