"""Turns a teammate run folder (F1 doc plus F2/F3/F4 outputs) into F7's ReportInputs.

Layout written by the F2/F3/F4 containers (read-only here):
    <reports>/<INC>/incident.json                      F1 incident document (live: the newest snapshot)
    <reports>/<INC>/snapshots/<snapshot_id>/incident.json   every F1 snapshot, kept
    <runs>/<INC>-<stamp>-<random>/f2/investigation[.initial].json
    <runs>/<folder>/f3/output[.initial].json            F3 public contract result
    <runs>/<folder>/f3/.state/correlation[.initial].json F3 state; report.history.snapshot_id = the pin
    <runs>/<folder>/f4/output[.initial].json            F4 recommendation result
    <runs>/<folder>/f6/<request_id>/f2.json, f3.state.json   a human revision (F2 re-investigation adapter)
The final file wins over the .initial one. Ingest and the F2 re-investigation adapter both go through here.

Snapshot pinning: F3 processes a run at one F1 snapshot ("a newer F1 publication cannot move this run
forward"). A report pairs an investigation with THAT snapshot, never with whatever incident.json says
now; otherwise a recovery F1 recorded later would read as something the investigation verified.
"""
import json
import re
from dataclasses import dataclass
from pathlib import Path

from observa.f5_memory.f1_adapter import SUPPORTED_F1_SCHEMA_VERSIONS
from observa_investigation.contracts import InvestigationResult
from observa_reports.inputs import AlertIn, IncidentIn, ReportInputs

SEVERITY = {"critical": "critical", "high": "high", "warning": "medium", "medium": "medium",
            "low": "low", "info": "low"}


def _severity(raw) -> str:
    try:
        return SEVERITY[raw]
    except (KeyError, TypeError):
        raise ValueError(f"unknown F1 severity {raw!r}; known: {', '.join(SEVERITY)}") from None


def incident_from_f1(doc: dict) -> tuple[IncidentIn, list[AlertIn]]:
    """Map an F1 incident.json. F1 alert `family` is a symptom family, not a signal type; F1 rules query
    Prometheus, so every alert is a metrics alert. Alerts carry no timestamp: they take the incident's."""
    version = doc.get("schema_version")
    if version not in SUPPORTED_F1_SCHEMA_VERSIONS:
        raise ValueError(f"unsupported F1 schema_version {version!r}; supported: "
                         f"{', '.join(SUPPORTED_F1_SCHEMA_VERSIONS)}")
    raw_alerts = doc.get("alerts") or {}
    started = doc["first_observed_at"]
    incident = IncidentIn(
        incident_id=doc["id"], title=doc["summary"], alerts=sorted(raw_alerts), start_time=started,
        end_time=doc.get("resolved_at"), affected_services=list(doc.get("affected_services") or []),
        severity=_severity(doc.get("severity")))
    alerts = [AlertIn(alert_id=a["id"], signal_type="metrics", service=a["service"],
                      severity=_severity(a.get("severity")), timestamp=started, description=a.get("title", ""))
              for _, a in sorted(raw_alerts.items())]
    return incident, alerts


@dataclass(frozen=True)
class RunContext:
    folder: Path
    incident_doc: dict
    prior: InvestigationResult


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _pick(directory: Path, stem: str) -> Path | None:
    for name in (f"{stem}.json", f"{stem}.initial.json"):
        if (directory / name).is_file():
            return directory / name
    return None


# F1 writes r<revision>-<sha256>; anything with a path separator or ".." can never be a snapshot id.
_SNAPSHOT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")


def _state_pin(path: Path) -> str | None:
    """report.history.snapshot_id of a saved F3 CorrelationResult, if the file records one."""
    if not path.is_file():
        return None
    history = ((_read(path) or {}).get("report") or {}).get("history") or {}
    return history.get("snapshot_id") or None


def _revision_number(snapshot_id: str) -> int:
    head = snapshot_id.split("-", 1)[0]
    return int(head[1:]) if head[:1] == "r" and head[1:].isdigit() else -1


def _decision_pin(state_dir: Path, phase: str) -> str | None:
    """F3 names its round checkpoints <snapshot>.<phase>.<round>.decision.json before it publishes its
    state: the newest snapshot among this phase's decisions is the one it is processing."""
    if not state_dir.is_dir():
        return None
    pins = {p.name.split(".", 1)[0] for p in state_dir.glob(f"*.{phase}.*.decision.json")}
    return max(pins, key=lambda s: (_revision_number(s), s)) if pins else None


def own_investigations(folder: Path) -> dict[str, Path]:
    """run_id -> path of the run's own F2 outputs (final first, then initial)."""
    found = {}
    for name in ("investigation.json", "investigation.initial.json"):
        path = folder / "f2" / name
        if path.is_file():
            found.setdefault(InvestigationResult.model_validate(_read(path)).run_id, path)
    return found


def origin(folder: Path, run_id: str) -> Path | None:
    """The run's own F2 output that `run_id` is, or descends from through human revisions
    (f6/<request_id>/f2.json, linked by parent_run_id). None when it descends from neither."""
    mains = own_investigations(folder)
    parents = {}
    for path in sorted((folder / "f6").glob("*/f2.json")) if (folder / "f6").is_dir() else []:
        revised = InvestigationResult.model_validate(_read(path))
        parents[revised.run_id] = revised.parent_run_id
    seen = set()
    while run_id is not None and run_id not in mains and run_id not in seen:
        seen.add(run_id)
        run_id = parents.get(run_id)
    return mains.get(run_id)


def with_impact_findings(main: InvestigationResult, impact: InvestigationResult | None) -> InvestigationResult:
    """Include evidence F2 found at peak impact when the opening sample had none for a signal.

    F3 uses both investigations, while F7 accepts one. Keep the opening run identity so review
    follow-ups can locate it, and retain every finding's original snapshot evidence link.
    """
    if impact is None or impact.incident_id != main.incident_id:
        return main
    combined = main.model_copy(deep=True)
    used_peak = False
    for signal in ("logs", "metrics", "traces"):
        opening = getattr(combined, f"{signal}_output")
        peak = getattr(impact, f"{signal}_output")
        if opening.findings or not peak.findings:
            continue
        used_peak = True
        setattr(combined, f"{signal}_output", peak.model_copy(deep=True))
        combined.missing_evidence = [gap for gap in combined.missing_evidence if gap.requested_from != signal]
        combined.missing_evidence.extend(
            gap.model_copy(deep=True) for gap in impact.missing_evidence if gap.requested_from == signal)
    if not used_peak:
        return main
    outputs = [getattr(combined, f"{signal}_output") for signal in ("logs", "metrics", "traces")]
    if all(output.status == "completed" for output in outputs) and not combined.missing_evidence:
        combined.status = "completed"
    elif any(output.findings for output in outputs):
        combined.status = "partial"
    else:
        combined.status = "inconclusive"
    return combined


class RunBundles:
    def __init__(self, reports_dir: Path, runs_dir: Path):
        self.reports_dir, self.runs_dir = Path(reports_dir), Path(runs_dir)

    def folders(self) -> list[Path]:
        if not self.runs_dir.is_dir():
            return []
        return sorted((p for p in self.runs_dir.iterdir() if p.is_dir()), key=lambda p: p.name)

    def _incident_doc(self, incident_id: str) -> dict | None:
        """The live F1 document: only for runs F3 never pinned to a snapshot (older folders)."""
        base = self.reports_dir / incident_id
        if (base / "incident.json").is_file():
            return _read(base / "incident.json")
        snapshots = sorted((base / "snapshots").glob("*/incident.json")) if (base / "snapshots").is_dir() else []
        return _read(snapshots[-1]) if snapshots else None

    def pinned_snapshot(self, path: Path, investigation: InvestigationResult) -> str | None:
        """The F1 snapshot the investigation at `path` belongs to; None when F3 recorded no pin."""
        if path.parent.parent.name == "f6":  # a human revision: its own F3 pass, else the run it came from
            pin = _state_pin(path.parent / "f3.state.json")
            if pin is None:
                root = origin(path.parent.parent.parent, investigation.run_id)
                if root is not None and root != path:
                    pin = self.pinned_snapshot(root, InvestigationResult.model_validate(_read(root)))
        else:
            folder, initial = path.parent.parent, path.name.endswith(".initial.json")
            state_dir = folder / "f3" / ".state"
            pin = (_state_pin(state_dir / ("correlation.initial.json" if initial else "correlation.json"))
                   or _decision_pin(state_dir, "initial" if initial else "final"))
        if pin is not None and not _SNAPSHOT_ID.fullmatch(pin):
            raise ValueError(f"F3 recorded an unusable F1 snapshot id {pin!r}")
        return pin

    def incident_doc_for(self, path: Path, investigation: InvestigationResult) -> tuple[dict | None, str | None]:
        """(F1 document, pin) for an investigation: the pinned snapshot when F3 recorded one (None if that
        snapshot is not on disk), else the live document."""
        pin = self.pinned_snapshot(path, investigation)
        if pin is None:
            return self._incident_doc(investigation.incident_id), None
        snapshot = self.reports_dir / investigation.incident_id / "snapshots" / pin / "incident.json"
        return (_read(snapshot) if snapshot.is_file() else None), pin

    def latest(self, folder: Path) -> ReportInputs | None:
        """The newest outputs of a run; None while F2 is unfinished or its F1 snapshot is missing."""
        f2 = _pick(folder / "f2", "investigation")
        if f2 is None:
            return None
        investigation = InvestigationResult.model_validate(_read(f2))
        doc, _ = self.incident_doc_for(f2, investigation)
        if doc is None:
            return None
        f3, f4 = _pick(folder / "f3", "output"), _pick(folder / "f4", "output")
        correlation = _read(f3) if f3 else None
        recommendation = _read(f4) if f4 else None
        if recommendation is not None and (correlation is None or
                                           recommendation.get("correlation_run_id") != correlation.get("run_id")):
            recommendation = None  # F4 has not caught up with the newest F3 run
        impact_path = f2.with_name("investigation.impact.json") if f2.name == "investigation.json" else None
        impact = InvestigationResult.model_validate(_read(impact_path)) if impact_path and impact_path.is_file() else None
        return self.inputs_from(doc, investigation, correlation, recommendation, impact=impact)

    def initial_ready(self, folder: Path) -> ReportInputs | None:
        """A pinned opening preview, separate from immutable final report versions and F6 review."""
        f2 = folder / "f2" / "investigation.initial.json"
        state = folder / "f3" / ".state" / "correlation.initial.json"
        f3 = folder / "f3" / "output.initial.json"
        f4 = folder / "f4" / "output.initial.json"
        if not all(path.is_file() for path in (f2, state, f3, f4)):
            return None
        saved = _read(state)
        history = (saved.get("report") or {}).get("history") or {}
        if history.get("phase") != "initial":
            return None
        investigation = InvestigationResult.model_validate(_read(f2))
        if saved.get("source_run_id") != investigation.run_id:
            return None
        doc, pin = self.incident_doc_for(f2, investigation)
        if doc is None or doc.get("status") != "open" or pin != history.get("snapshot_id"):
            return None
        if f3.stat().st_mtime_ns < state.stat().st_mtime_ns or f4.stat().st_mtime_ns < f3.stat().st_mtime_ns:
            return None
        correlation, recommendation = _read(f3), _read(f4)
        if recommendation.get("correlation_run_id") != correlation.get("run_id"):
            return None
        return self.inputs_from(doc, investigation, correlation, recommendation)

    def final_ready(self, folder: Path) -> ReportInputs | None:
        """Return a complete, pinned final bundle; opening and half-published stages stay private."""
        f2 = folder / "f2" / "investigation.json"
        state = folder / "f3" / ".state" / "correlation.json"
        f3 = folder / "f3" / "output.json"
        f4 = folder / "f4" / "output.json"
        if not all(path.is_file() for path in (f2, state, f3, f4)):
            return None
        history = (_read(state).get("report") or {}).get("history") or {}
        if history.get("phase") != "final":
            return None
        investigation = InvestigationResult.model_validate(_read(f2))
        if _read(state).get("source_run_id") != investigation.run_id:
            return None
        doc, pin = self.incident_doc_for(f2, investigation)
        if doc is None or doc.get("status") != "resolved" or pin != history.get("snapshot_id"):
            return None
        current = self._incident_doc(investigation.incident_id)
        if current is None or current.get("snapshot_id") != pin:
            return None  # F1 moved again while F3/F4 were finishing.
        if f3.stat().st_mtime_ns < state.stat().st_mtime_ns or f4.stat().st_mtime_ns < f3.stat().st_mtime_ns:
            return None  # The unsuffixed F3/F4 files still mirror the opening run.
        inputs = self.latest(folder)
        return inputs if inputs and inputs.correlation and inputs.recommendations else None

    @staticmethod
    def _investigations(folder: Path) -> list[Path]:
        """Every F2 investigation a version can cite: F2's own outputs, then each human revision's
        checkpoint (<run>/f6/<request_id>/f2.json, written by the F2 re-investigation adapter)."""
        own = [folder / "f2" / name for name in ("investigation.json", "investigation.initial.json")]
        revised = sorted((folder / "f6").glob("*/f2.json")) if (folder / "f6").is_dir() else []
        return [path for path in (*own, *revised) if path.is_file()]

    def locate(self, incident_id: str, investigation_run_id: str) -> RunContext:
        for folder in self.folders():
            if folder.name != incident_id and not folder.name.startswith(incident_id + "-"):
                continue
            for path in self._investigations(folder):
                prior = InvestigationResult.model_validate(_read(path))
                if prior.run_id == investigation_run_id and prior.incident_id == incident_id:
                    doc, pin = self.incident_doc_for(path, prior)
                    if doc is None:
                        raise LookupError(f"no F1 incident document for {incident_id}"
                                          + (f" at its pinned snapshot {pin}" if pin else ""))
                    return RunContext(folder=folder, incident_doc=doc, prior=prior)
        raise LookupError(f"no F2 run {investigation_run_id!r} for incident {incident_id!r}")

    def inputs_from(self, incident_doc: dict, investigation: InvestigationResult | None,
                    correlation_public: dict | None, recommendation: dict | None,
                    *, impact: InvestigationResult | None = None) -> ReportInputs:
        incident, alerts = incident_from_f1(incident_doc)
        report_investigation = with_impact_findings(investigation, impact) if investigation else None
        return ReportInputs(incident=incident, alerts=alerts, investigation=report_investigation,
                            correlation=correlation_public, recommendations=recommendation)
