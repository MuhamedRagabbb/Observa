"""Activity checkpoints are bounded and expose only fixed states."""
import json

import pytest

from correlation_agent.docker.activity import active_stage, reason_for, record


def test_activity_records_stage_transitions_without_duplicate_poll_entries(tmp_path):
    record(tmp_path, "initial", "f2", "running")
    record(tmp_path, "initial", "f2", "running")
    record(tmp_path, "initial", "f2", "completed")
    record(tmp_path, "initial", "f3", "running")
    assert active_stage(tmp_path, "initial") == "f3"
    rows = json.loads((tmp_path / "f3" / ".state" / "activity.initial.json").read_text())
    assert [(row["stage"], row["status"]) for row in rows] == [
        ("f2", "running"), ("f2", "completed"), ("f3", "running")]
    assert all(row["at"].endswith("+00:00") for row in rows)
    with pytest.raises(ValueError):
        record(tmp_path, "initial", "f3", "provider-key=secret")
    assert reason_for("Groq HTTP 429: private token") == "rate_limit"
    record(tmp_path, "initial", "f3", "retrying", reason="rate_limit")
    row = json.loads((tmp_path / "f3" / ".state" / "activity.initial.json").read_text())[-1]
    assert row["reason"] == "rate_limit" and "private token" not in str(row)


def test_activity_history_is_not_truncated_after_twelve_events(tmp_path):
    for i in range(36):
        record(tmp_path, "initial", "f2", "running" if i % 2 == 0 else "completed")
    rows = json.loads((tmp_path / "f3" / ".state" / "activity.initial.json").read_text())
    assert len(rows) == 36
