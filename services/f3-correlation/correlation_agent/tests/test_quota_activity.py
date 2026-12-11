"""A daily provider quota is recorded as its own reason, with the time of the scheduled retry."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time

from correlation_agent.docker.activity import reason_for, record
from correlation_agent.docker.watch import discover, process_next

DAILY = ("Groq openai/gpt-oss-120b: OpenAIRateLimitError (HTTP 429): Rate limit reached for model "
         "`openai/gpt-oss-120b` on tokens per day (TPD): Limit 200000, Used 200000, Requested 4152. "
         "Please try again in 29m53.664s.")
MINUTE = ("Groq openai/gpt-oss-120b: OpenAIRateLimitError (HTTP 429): Rate limit reached for model "
          "`openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, Used 7000, Requested 3000. "
          "Please try again in 15.2s.")


def test_daily_quota_is_told_apart_from_a_per_minute_limit():
    assert reason_for(DAILY) == "daily_quota"
    assert reason_for(MINUTE) == "rate_limit"


def test_retrying_entry_records_when_the_retry_is_scheduled(tmp_path):
    retry_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    record(tmp_path, "final", "f3", "retrying", reason="daily_quota", retry_at=retry_at)
    entry, = json.loads((tmp_path / "f3" / ".state" / "activity.final.json").read_text(encoding="utf-8"))
    assert entry["reason"] == "daily_quota"
    assert datetime.fromisoformat(entry["retry_at"]) == retry_at


def test_watcher_passes_the_scheduled_retry_time_to_the_retry_hook(tmp_path):
    reports, output = tmp_path / "reports", tmp_path / "runs"
    reports.mkdir()
    seen = []

    def process(*args):
        raise RuntimeError(DAILY)

    process.on_retry = lambda folder, phase, error, retry_at: seen.append(retry_at)
    with closing(sqlite3.connect(":memory:")) as db:
        discover(db, reports)
        db.execute("INSERT INTO report_jobs(incident, phase, snapshot) VALUES ('INC-a', 'final', 'r2')")
        db.commit()
        before = time.time()
        assert process_next(db, reports, output, process)
    retry_at, = seen
    # Groq asked for 29m53.664s; the watcher waits that long plus its 5 s margin.
    assert abs(retry_at.timestamp() - (before + 1799)) < 5
    assert retry_at.tzinfo is not None
