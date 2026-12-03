"""Small read-only view of final-report progress from F1 and run artifacts."""
import json
import re
from pathlib import Path


INCIDENT_ID = re.compile(r"INC-[A-Za-z0-9_-]+\Z")
STEPS = ("F1 · Recovery confirmed", "F2 · Final evidence", "F3 · Final correlation",
         "F4 · Final recommendations", "Final report published")
INITIAL_STEPS = ("F1 · Incident detected", "F2 · Initial evidence", "F3 · Initial correlation",
                 "F4 · Initial recommendations")


def initial_progress_for(doc: dict, runs_dir: Path) -> dict:
    """Count completed opening stages independently from the final report."""
    completed = 1
    incident_id = doc["id"]
    for folder in runs_dir.glob(f"{incident_id}*") if runs_dir.is_dir() else []:
        if not folder.is_dir() or (folder.name != incident_id and not folder.name.startswith(incident_id + "-")):
            continue
        f2 = folder / "f2" / "investigation.initial.json"
        state = folder / "f3" / ".state" / "correlation.initial.json"
        f3 = folder / "f3" / "output.initial.json"
        f4 = folder / "f4" / "output.initial.json"
        if f2.is_file():
            completed = max(completed, 2)
        try:
            if state.is_file() and f3.is_file() and f3.stat().st_mtime_ns >= state.stat().st_mtime_ns:
                completed = max(completed, 3)
                if f4.is_file() and f4.stat().st_mtime_ns >= f3.stat().st_mtime_ns:
                    completed = 4
        except OSError:
            pass
    return {"completed": completed, "steps": INITIAL_STEPS,
            "label": "Initial report ready" if completed == 4 else INITIAL_STEPS[completed]}


def incident_doc(reports_dir: Path, incident_id: str) -> dict | None:
    if not INCIDENT_ID.fullmatch(incident_id):
        return None
    path = reports_dir / incident_id / "incident.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if doc.get("id") != incident_id or doc.get("status") not in ("open", "resolved"):
        return None
    services = doc.get("affected_services") or []
    if services and all(str(service).startswith("observability:") for service in services):
        return None
    return doc


def pending_incidents(reports_dir: Path, runs_dir: Path, reported_ids: set[str]) -> list[dict]:
    if not reports_dir.is_dir():
        return []
    pending = []
    for path in reports_dir.glob("INC-*/incident.json"):
        doc = incident_doc(reports_dir, path.parent.name)
        if doc and doc["id"] not in reported_ids:
            pending.append({"doc": doc, "progress": progress_for(doc, runs_dir)})
    return sorted(pending, key=lambda item: item["doc"].get("updated_at") or "", reverse=True)


def progress_for(doc: dict, runs_dir: Path, *, published: bool = False) -> dict:
    """The active final-report phase. Opening analyses do not count as a published report."""
    if published:
        active = 5
    elif doc.get("status") != "resolved":
        active = 0
    else:
        active = 1
        incident_id, snapshot = doc["id"], doc.get("snapshot_id")
        for folder in runs_dir.glob(f"{incident_id}*") if runs_dir.is_dir() else []:
            if not folder.is_dir() or (folder.name != incident_id and not folder.name.startswith(incident_id + "-")):
                continue
            state = folder / "f3" / ".state" / "correlation.json"
            f3, f4 = folder / "f3" / "output.json", folder / "f4" / "output.json"
            decisions = folder / "f3" / ".state"
            if any(decisions.glob(f"{snapshot}.final.*.decision.json")):
                active = max(active, 2)
            try:
                history = (json.loads(state.read_text(encoding="utf-8")).get("report") or {}).get("history") or {}
                if history.get("phase") == "final" and history.get("snapshot_id") == snapshot:
                    active = max(active, 2)
                    if f3.is_file() and f3.stat().st_mtime_ns >= state.stat().st_mtime_ns:
                        active = max(active, 3)
                        if f4.is_file() and f4.stat().st_mtime_ns >= f3.stat().st_mtime_ns:
                            active = max(active, 4)
            except (OSError, ValueError):
                pass
    return {"active": active, "steps": STEPS,
            "label": "Final report published" if active == 5 else STEPS[active]}
