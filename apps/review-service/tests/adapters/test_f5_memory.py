"""The F5 adapter: the real IncidentMemorySink behind F6's MemorySink port (fake F6/F7 data only)."""
from observa_testkit import repo_root
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from observa_hitl.outbox import PermanentFailure
from observa_hitl.ports import ApprovedReportHandoff
from observa_review_service.adapters.f5_memory import F5MemorySink
from observa_review_service.settings import Settings

from observa.f5_memory import MemoryOperationError
from observa.f5_memory.f6_handoff import FakeReviewService, IncidentMemorySink, handoff_for

SNAPSHOTS = json.loads((repo_root() / "fixtures" / "approval_snapshots.json")
                       .read_text(encoding="utf-8"))
SNAPSHOT = next(s for s in SNAPSHOTS if s["decision"]["decision_id"] == "DEC-201-v2")
HANDOFF = ApprovedReportHandoff.model_validate(handoff_for(SNAPSHOT))


def make_sink(tmp_path, **fake_kw):
    fake = FakeReviewService(SNAPSHOTS, **fake_kw)
    inner = IncidentMemorySink.connect(str(tmp_path / "memory.sqlite3"), fake)
    return F5MemorySink(inner), inner, fake


def test_store_saves_approved_report_once(tmp_path):
    sink, inner, _ = make_sink(tmp_path)
    assert sink.store(HANDOFF) is None
    assert sink.store(HANDOFF) is None
    [item] = inner.memory.list_approved_versions(HANDOFF.incident_id)
    assert (item["approval_decision_id"], item["approved_version"]) == ("DEC-201-v2", 2)


def test_non_retryable_memory_error_fails_at_once(tmp_path):
    sink, inner, _ = make_sink(tmp_path, review_status="changes_requested")
    with pytest.raises(PermanentFailure) as caught:
        sink.store(HANDOFF)
    assert str(caught.value).startswith("NOT_APPROVED")
    assert inner.memory.list_approved_versions(HANDOFF.incident_id) == []


def test_outage_is_retryable(tmp_path):
    sink, inner, fake = make_sink(tmp_path)
    fake.fail_next = 1
    with pytest.raises(MemoryOperationError) as caught:
        sink.store(HANDOFF)
    assert caught.value.retryable is True
    assert sink.store(HANDOFF) is None
    assert len(inner.memory.list_approved_versions(HANDOFF.incident_id)) == 1


def test_settings_require_token_for_f5(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # never read a developer's local .env
    for name in ("MEMORY_SINK", "F5_VIEWER_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        Settings(MEMORY_SINK="f5")
    assert Settings(MEMORY_SINK="f5", F5_VIEWER_TOKEN="f5-viewer-token").MEMORY_SINK == "f5"
    assert Settings().MEMORY_SINK == "file"


def test_from_settings_builds_an_http_backed_sink(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Settings(MEMORY_SINK="f5", F5_VIEWER_TOKEN="t", F5_MEMORY_DB=str(tmp_path / "m.sqlite3"),
                 REVIEW_SERVICE_URL="http://127.0.0.1:1")
    sink = F5MemorySink.from_settings(s)
    with pytest.raises(MemoryOperationError) as caught:  # nothing listens: unreachable is retryable
        sink.store(HANDOFF)
    assert caught.value.retryable is True
