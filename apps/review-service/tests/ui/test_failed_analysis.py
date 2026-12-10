"""A terminally failed F2/F3 run must read as failed, never as an analysis still in progress or stalled."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from observa_review_service.ui.activity import activity_for
from observa_review_service.ui.progress import initial_progress_for, progress_for

INC = "INC-0123456789abcdef0123"
SNAP = "r9-" + "b" * 64


def failed_run_id(phase, snapshot):
    # F3's failed_contract_result: a stable id per (incident, phase, snapshot).
    return "RUN-" + hashlib.sha256(f"{INC}|{phase}|{snapshot}|failed".encode()).hexdigest()[:16]


def write_failed_output(runs, phase, snapshot):
    f3 = runs / INC / "f3"
    f3.mkdir(parents=True, exist_ok=True)
    suffix = ".initial" if phase == "initial" else ""
    (f3 / f"output{suffix}.json").write_text(json.dumps({
        "incident_id": INC, "run_id": failed_run_id(phase, snapshot), "status": "failed",
        "error": {"code": "INVESTIGATION_FAILED", "message": "provider limit", "retryable": True}}),
        encoding="utf-8")


def resolved_doc(snapshot=SNAP):
    return {"id": INC, "status": "resolved", "snapshot_id": snapshot,
            "created_at": "2026-11-30T02:00:00Z", "resolved_at": "2026-11-30T02:10:00Z",
            "updated_at": "2026-11-30T02:10:00Z"}


def test_final_progress_reports_a_terminal_failure_for_the_current_snapshot(tmp_path):
    write_failed_output(tmp_path, "final", SNAP)
    progress = progress_for(resolved_doc(), tmp_path)
    assert progress["failed"] is True
    assert progress["label"] == "Final analysis failed"


def test_failure_of_an_older_snapshot_does_not_mark_the_current_one_failed(tmp_path):
    write_failed_output(tmp_path, "final", "r8-" + "a" * 64)
    progress = progress_for(resolved_doc(), tmp_path)
    assert progress["failed"] is False
    assert progress["label"] == "F2 · Final evidence"


def test_initial_progress_reports_a_terminal_failure_from_an_earlier_snapshot(tmp_path):
    # The watcher runs one opening job per incident, pinned to the snapshot open at the time; F1 has
    # moved on since (here it resolved at r9), so the opening failure cannot be matched to the current one.
    write_failed_output(tmp_path, "initial", "r5-" + "c" * 64)
    progress = initial_progress_for(resolved_doc(), tmp_path)
    assert progress["failed"] is True
    assert progress["label"] == "Initial analysis failed"


def test_a_failed_worker_event_is_not_reported_as_stalled(tmp_path):
    state = tmp_path / INC / "f3" / ".state"
    state.mkdir(parents=True)
    at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    (state / "activity.final.json").write_text(json.dumps(
        [{"at": at, "stage": "f2", "status": "failed", "reason": "rate_limit"}]), encoding="utf-8")
    activity = activity_for(resolved_doc(), tmp_path)
    assert activity["events"][0]["status"] == "failed"
    assert activity["stale"] is False


def test_silence_without_a_failure_is_still_stalled(tmp_path):
    state = tmp_path / INC / "f3" / ".state"
    state.mkdir(parents=True)
    at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    (state / "activity.final.json").write_text(json.dumps(
        [{"at": at, "stage": "f2", "status": "running"}]), encoding="utf-8")
    assert activity_for(resolved_doc(), tmp_path)["stale"] is True
