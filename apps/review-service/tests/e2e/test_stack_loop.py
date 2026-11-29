"""Opt-in end to end against the root compose stack (real F1-F4, real Groq, real F5 database).

Skipped unless RUN_STACK_E2E=1: it needs the stack running and spends Groq quota. Configuration comes
from the environment, never from the repository:

    RUN_STACK_E2E=1
    STACK_REVIEW_URL       default http://127.0.0.1:8095
    STACK_REVIEWER_TOKEN   a token with the reviewer role (a REVIEWERS_FILE entry)

Flow: wait for an ingested report -> approve it -> memory_sync_status == "stored"; request changes on a
second report -> wait for v2 or a visible revision_failed -> no failed delivery other than that.
"""
import os
import time
import uuid

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("RUN_STACK_E2E") != "1",
                                reason="opt-in: set RUN_STACK_E2E=1 with the root compose stack running")

BASE_URL = os.environ.get("STACK_REVIEW_URL", "http://127.0.0.1:8095").rstrip("/")
REPORT_WAIT_SECONDS = 15 * 60
REVISION_WAIT_SECONDS = 30 * 60
POLL_SECONDS = 5


@pytest.fixture(scope="module")
def http():
    token = os.environ.get("STACK_REVIEWER_TOKEN")
    if not token:
        pytest.fail("STACK_REVIEWER_TOKEN must hold a reviewer token for the stack")
    with httpx.Client(base_url=BASE_URL, headers={"Authorization": f"Bearer {token}"}, timeout=30.0) as client:
        yield client


def wait_for(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = condition()
        if found:
            return found
        time.sleep(POLL_SECONDS)
    pytest.fail(f"timed out after {seconds}s waiting for {what}")


def pending_reports(http):
    response = http.get("/api/v1/reports")
    assert response.status_code == 200, response.text
    return [r for r in response.json() if r.get("review_status") == "pending_review"]


def review(http, report_id):
    response = http.get(f"/api/v1/reports/{report_id}/review")
    assert response.status_code == 200, response.text
    return response.json()


def decide(http, report_id, version, decision, feedback=None):
    response = http.post(f"/api/v1/reports/{report_id}/versions/{version}/decisions",
                         json={"decision": decision, "feedback": feedback},
                         headers={"Idempotency-Key": f"stack-e2e-{uuid.uuid4()}"})
    assert response.status_code == 201, response.text
    return response.json()


def test_stack_approve_then_request_changes(http):
    assert http.get("/ui/login").status_code == 200
    reports = wait_for(lambda: len(pending_reports(http)) >= 1 and pending_reports(http), REPORT_WAIT_SECONDS,
                       "an ingested report")
    approve_id = reports[0]["report_id"]
    decide(http, approve_id, reports[0]["version"], "approve")
    wait_for(lambda: [d["memory_sync_status"] for d in review(http, approve_id)["decisions"]] == ["stored"],
             5 * 60, "memory_sync_status == stored")

    others = [r for r in pending_reports(http) if r["report_id"] != approve_id]
    if not others:
        others = wait_for(lambda: [r for r in pending_reports(http) if r["report_id"] != approve_id],
                          REPORT_WAIT_SECONDS, "a second ingested report")
    change_id = others[0]["report_id"]
    decide(http, change_id, others[0]["version"], "request_changes",
           "Re-check the traces for the services named in the report before blaming the first suspect.")

    def settled():
        summary = review(http, change_id)
        revised = summary["current_version"] > others[0]["version"]
        failed = [r for r in summary["reinvestigations"] if r["status"] == "failed"]
        return summary if revised or failed else None

    summary = wait_for(settled, REVISION_WAIT_SECONDS, "v2 or a visible revision_failed")
    for reinvestigation in summary["reinvestigations"]:
        if reinvestigation["status"] == "failed":
            assert reinvestigation["last_error"], "a failed revision must say why"
    expected = {"revision_failed"} if any(r["status"] == "failed" for r in summary["reinvestigations"]) else set()
    unexpected = [f for f in summary["failed_deliveries"] if f.get("event_type") not in expected]
    assert not unexpected, f"unexpected failed outbox events: {unexpected}"
    assert not [f for f in review(http, approve_id)["failed_deliveries"]], "the approval's memory event failed"
