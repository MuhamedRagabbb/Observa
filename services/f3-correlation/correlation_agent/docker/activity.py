"""Small, bounded incident activity records for the review UI; no provider output or secrets."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile


REASONS = ("daily_quota", "rate_limit", "request_too_large", "authentication", "temporary_error")


def reason_for(error: object) -> str:
    message = str(error).lower()
    if ("429" in message or "rate limit" in message) and (
            "per day" in message or "(tpd)" in message or "(rpd)" in message):
        return "daily_quota"
    if "429" in message or "rate limit" in message:
        return "rate_limit"
    if "413" in message or "too large" in message:
        return "request_too_large"
    if "401" in message or "unauthorized" in message:
        return "authentication"
    return "temporary_error"


def record(folder: Path, phase: str, stage: str, status: str, *, reason: str | None = None,
           retry_at: datetime | None = None) -> None:
    if phase not in ("initial", "final") or stage not in ("f2", "f3") or status not in (
            "running", "completed", "retrying", "failed"):
        raise ValueError("Invalid activity state")
    if reason is not None and reason not in REASONS:
        raise ValueError("Invalid activity reason")
    path = folder / "f3" / ".state" / f"activity.{phase}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return  # Activity is observational and must not fail an investigation.
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            entries = []
    except (OSError, ValueError):
        entries = []
    if entries and entries[-1].get("stage") == stage and entries[-1].get("status") == status:
        return
    entry = {"stage": stage, "status": status, "at": datetime.now(timezone.utc).isoformat()}
    if reason is not None and status in ("retrying", "failed"):
        entry["reason"] = reason
    if retry_at is not None and status == "retrying":
        entry["retry_at"] = retry_at.astimezone(timezone.utc).isoformat()
    entries.append(entry)
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            json.dump(entries, stream)
        os.chmod(stream.name, 0o644)
        Path(stream.name).replace(path)
    except OSError:
        pass


def active_stage(folder: Path, phase: str) -> str:
    try:
        entries = json.loads((folder / "f3" / ".state" / f"activity.{phase}.json").read_text(encoding="utf-8"))
        if entries and entries[-1].get("stage") in ("f2", "f3"):
            return entries[-1]["stage"]
    except (OSError, ValueError, TypeError):
        pass
    return "f2"
