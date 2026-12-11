"""Incident-scoped, read-only activity assembled from fixed worker states and F1 snapshots."""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from .progress import INCIDENT_ID

STALE_SECONDS = 300


LABELS = {
    ("f2", "running"): "F2 started collecting evidence",
    ("f2", "completed"): "F2 finished collecting evidence",
    ("f2", "retrying"): "F2 is waiting to retry",
    ("f2", "failed"): "F2 investigation failed",
    ("f3", "running"): "F3 started correlating evidence",
    ("f3", "completed"): "F3 finished correlating evidence",
    ("f3", "retrying"): "F3 is waiting to retry",
    ("f3", "failed"): "F3 correlation failed",
    ("f4", "running"): "F4 started preparing recommendations",
    ("f4", "completed"): "F4 finished preparing recommendations",
    ("f4", "retrying"): "F4 is waiting to retry",
}
STAGES = ("f2", "f3", "f4")
REASONS = {"daily_quota": "Waiting for provider quota",
           "rate_limit": "Provider rate limit; retry scheduled",
           "request_too_large": "Provider request too large",
           "authentication": "Provider authentication failed",
           "temporary_error": "Temporary processing error"}


def _time(value) -> datetime | None:
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def _event(at, stage: str, status: str, label: str, phase: str = "") -> dict | None:
    stamp = _time(at)
    return {"at": stamp, "stage": stage, "status": status, "label": label, "phase": phase} if stamp else None


def _worker_events(path: Path, stage: str, phase: str) -> list[dict]:
    try:
        if path.stat().st_size > 1_048_576:
            return []
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    events = []
    for row in rows:
        if not isinstance(row, dict) or row.get("stage") not in STAGES:
            continue
        actual_stage, status = row["stage"], row.get("status")
        if (actual_stage, status) not in LABELS or (stage == "f4") != (actual_stage == "f4"):
            continue
        label = f"{LABELS[(actual_stage, status)]} ({'initial' if phase == 'initial' else 'final'} analysis)"
        if status in ("retrying", "failed") and row.get("reason") in REASONS:
            label += f" · {REASONS[row['reason']]}"
        event = _event(row.get("at"), actual_stage.upper(), status, label, phase)
        if event:
            if status == "retrying" and row.get("reason") in REASONS:
                event["reason"], event["retry_at"] = row["reason"], _time(row.get("retry_at"))
            events.append(event)
    return events


def _quota_wait(latest: dict | None, now: datetime) -> str | None:
    """A retry scheduled behind a daily provider quota, until five minutes past its scheduled time."""
    if not latest or latest["status"] != "retrying" or latest.get("reason") != "daily_quota":
        return None
    retry_at = latest.get("retry_at")
    if retry_at is None or (now - retry_at).total_seconds() > STALE_SECONDS:
        return None
    minutes = math.ceil((retry_at - now).total_seconds() / 60)
    return ("Waiting for provider quota (retry in "
            f"{minutes} min)" if minutes > 0 else "Waiting for provider quota (retrying now)")


def activity_for(doc: dict, runs_dir: Path, *, published: bool = False,
                 published_at: datetime | None = None) -> dict:
    """Show only allowlisted status labels; never render raw exception or provider messages."""
    incident_id = doc.get("id", "")
    if not INCIDENT_ID.fullmatch(incident_id):
        return {"events": [], "services": [], "summary": "Activity unavailable", "updated": None,
                "active_alerts": 0, "stale": False, "quota_wait": None}
    alerts = doc.get("alerts") or {}
    active = sum(a.get("status") == "firing" for a in alerts.values() if isinstance(a, dict)) if isinstance(alerts, dict) else 0
    events = []
    detected = _event(doc.get("created_at"), "F1", "completed", "F1 detected the incident")
    if detected:
        events.append(detected)
    resolved = _event(doc.get("resolved_at"), "F1", "completed", "F1 confirmed recovery")
    if resolved:
        events.append(resolved)
    if runs_dir.is_dir():
        for folder in runs_dir.glob(f"{incident_id}*"):
            if not folder.is_dir() or (folder.name != incident_id and not folder.name.startswith(incident_id + "-")):
                continue
            for phase in ("initial", "final"):
                events.extend(_worker_events(folder / "f3" / ".state" / f"activity.{phase}.json", "f3", phase))
                events.extend(_worker_events(folder / "f4" / f"activity.{phase}.json", "f4", phase))
            ingest = folder / "f6" / "ingested.json"
            try:
                if json.loads(ingest.read_text(encoding="utf-8")).get("outcome") == "posted":
                    event = _event(datetime.fromtimestamp(ingest.stat().st_mtime, timezone.utc),
                                   "F7", "completed", "Final report published")
                    if event:
                        events.append(event)
            except (OSError, ValueError):
                pass
    if published and not any(e["stage"] == "F7" for e in events):
        event = _event(published_at, "F7", "completed", "Final report published")
        if event:
            events.append(event)
    events.sort(key=lambda e: e["at"])
    latest = events[-1] if events else None
    now = datetime.now(timezone.utc)
    quota_wait = None if published else _quota_wait(latest, now)
    if quota_wait:
        latest["label"] = f"{latest['label'].split(' · ')[0]} · {quota_wait}"
    doc_updated = _time(doc.get("updated_at"))
    updated = max((t for t in (doc_updated, latest["at"] if latest else None) if t), default=None)
    if published:
        summary = "Final report is ready for human review"
    elif doc.get("status") == "open":
        summary = (f"F1 is monitoring recovery · {active} alert{'s' if active != 1 else ''} still active"
                   if active else "F1 is confirming recovery · waiting for healthy readings")
    elif latest and latest["stage"] in ("F2", "F3", "F4"):
        summary = latest["label"]
    else:
        summary = "Incident resolved · waiting for final analysis"
    by_stage = {stage: None for stage in ("F1", "F2", "F3", "F4", "F7")}
    for event in events:
        by_stage[event["stage"]] = event
    services = [{"name": stage, "event": by_stage[stage]} for stage in by_stage]
    # A terminal failure is an answer, not silence, and a quota wait has a known end:
    # neither must read as "Stalled".
    stale = bool(updated and not published and not quota_wait
                 and not (latest and latest["status"] == "failed")
                 and (now - updated).total_seconds() > STALE_SECONDS)
    return {"events": list(reversed(events)), "services": services, "summary": summary,
            "updated": updated, "active_alerts": active, "stale": stale, "quota_wait": quota_wait}
