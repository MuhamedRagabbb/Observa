# Observa PR #35 review

**Recommendation:** Request changes before merging. The review identified three issues affecting repeated review requests, report accuracy, and standalone deployment.

**Reviewed commit:** [02aa99b in PR #35](https://github.com/MuhamedRagabbb/Observa/pull/35/commits/02aa99b468737b55a8a878c4433f54a2d4db0b4f).

## 1. A second change request cannot find the revised investigation

When a reviewer requests changes to version 1, the worker runs a new investigation and saves it in `f6/<request_id>/f2.json`. Version 2 references that investigation's new run ID. If the reviewer requests another change, the worker looks up that ID by searching only `f2/investigation.json` and `f2/investigation.initial.json`. The lookup fails, so the reviewer receives a failed revision instead of version 3. [Checkpoint writer](https://github.com/MuhamedRagabbb/Observa/blob/02aa99b468737b55a8a878c4433f54a2d4db0b4f/review_service/observa_review_service/adapters/f2_reinvestigator.py#L138-L146) · [Run lookup](https://github.com/MuhamedRagabbb/Observa/blob/02aa99b468737b55a8a878c4433f54a2d4db0b4f/review_service/observa_review_service/adapters/run_bundles.py#L99-L113)

**Suggested fix and test.** Make the lookup resolve revised investigation checkpoints by incident ID and run ID. Request changes on version 1 and again on version 2. Verify that the second request uses version 2's investigation as its parent and produces version 3.

## 2. A report can combine an old investigation with a newer incident snapshot

When the ingest worker processes a run folder, it loads the F1 incident document by incident ID and prefers the current `incident.json`. For example, an investigation may finish at 10:00 while the incident is open. If F1 records recovery at 11:00 and the watcher processes the old run again, the report can pair the 11:00 resolution time with the 10:00 findings. A reviewer could reasonably read that report as evidence that the investigation verified recovery. [Incident selection and report assembly](https://github.com/MuhamedRagabbb/Observa/blob/02aa99b468737b55a8a878c4433f54a2d4db0b4f/review_service/observa_review_service/adapters/run_bundles.py#L75-L97)

**Suggested fix and test.** Associate each investigation with its F1 snapshot ID and load that snapshot when assembling the report. Create an open snapshot, run the investigation, then publish a resolved snapshot. Reprocess the original run and verify that it still shows the open snapshot and does not generate a new version solely because F1 recorded the resolution.

## 3. Standalone F1 loses access to the dummy app's telemetry services

The F1 README instructs users to start the dummy app and then launch F1 as a separate Compose project. The dummy app's default network in that setup is `observa-dummy_observability`. The PR changes F1 to create or use `observa_observability` by default. With the documented commands, F1 and its telemetry services end up on different Docker networks. The detector can start but cannot reach Prometheus, Loki, or Jaeger by their service names. [Network change](https://github.com/MuhamedRagabbb/Observa/blob/02aa99b468737b55a8a878c4433f54a2d4db0b4f/alert-detection-grouping/docker-compose.yml#L20-L23) · [Standalone F1 instructions](https://github.com/MuhamedRagabbb/Observa/blob/02aa99b468737b55a8a878c4433f54a2d4db0b4f/alert-detection-grouping/README.md#run-with-docker)

**Suggested fix and test.** Preserve the external network for standalone F1 and configure the integrated deployment to use its own shared network. Run the documented standalone commands with default settings and verify that F1 can query the telemetry services. Repeat the connectivity check in the integrated deployment.

## Verification scope

The findings come from tracing the changed code, the integration tests, and the Compose configuration. A local Compose configuration check stopped because `review_service/.env` was absent. The full stack and test suite were not run during this review. The [PR description](https://github.com/MuhamedRagabbb/Observa/pull/35) reports 346 passing tests and 3 skipped.
