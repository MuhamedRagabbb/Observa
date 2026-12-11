"""A retry scheduled behind a daily provider quota reads as a calm wait, not as a stalled analysis."""
import json
from datetime import datetime, timedelta, timezone

from observa_review_service.ui.activity import activity_for
from observa_review_service.ui.routes import templates

INC = "INC-0123456789abcdef0123"


def resolved_doc():
    return {"id": INC, "status": "resolved", "snapshot_id": "r9-" + "b" * 64,
            "created_at": "2026-11-30T02:00:00Z", "resolved_at": "2026-11-30T02:10:00Z",
            "updated_at": "2026-11-30T02:10:00Z"}


def write_retry(runs, reason, *, ago, retry_in):
    state = runs / INC / "f3" / ".state"
    state.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    (state / "activity.final.json").write_text(json.dumps([
        {"at": (now - ago - timedelta(seconds=30)).isoformat(), "stage": "f3", "status": "running"},
        {"at": (now - ago).isoformat(), "stage": "f3", "status": "retrying", "reason": reason,
         "retry_at": (now + retry_in).isoformat()}]), encoding="utf-8")


def test_a_daily_quota_wait_is_not_stalled(tmp_path):
    write_retry(tmp_path, "daily_quota", ago=timedelta(minutes=10), retry_in=timedelta(minutes=29, seconds=10))
    activity = activity_for(resolved_doc(), tmp_path)
    assert activity["stale"] is False
    assert activity["quota_wait"] == "Waiting for provider quota (retry in 30 min)"
    assert "Waiting for provider quota (retry in 30 min)" in activity["summary"]
    # The dashboard card shows the latest event's label.
    assert activity["events"][0]["label"] == (
        "F3 is waiting to retry (final analysis) · Waiting for provider quota (retry in 30 min)")


def test_a_daily_quota_wait_renders_calmly(tmp_path):
    write_retry(tmp_path, "daily_quota", ago=timedelta(minutes=10), retry_in=timedelta(minutes=4, seconds=1))
    html = templates.env.get_template("_activity.html.j2").render(activity=activity_for(resolved_doc(), tmp_path))
    assert "Waiting for provider quota (retry in 5 min)" in html
    assert "Stalled" not in html
    assert "No new activity for over 5 minutes" not in html
    assert "border-rose-500/20" not in html, "the quota wait must not use the red alert style"


def test_silence_after_a_missed_quota_retry_is_stalled_again(tmp_path):
    write_retry(tmp_path, "daily_quota", ago=timedelta(minutes=40), retry_in=-timedelta(minutes=6))
    activity = activity_for(resolved_doc(), tmp_path)
    assert activity["stale"] is True
    assert activity["quota_wait"] is None


def test_a_per_minute_rate_limit_keeps_the_stalled_rule(tmp_path):
    write_retry(tmp_path, "rate_limit", ago=timedelta(minutes=10), retry_in=timedelta(minutes=2))
    activity = activity_for(resolved_doc(), tmp_path)
    assert activity["stale"] is True
    assert activity["quota_wait"] is None
