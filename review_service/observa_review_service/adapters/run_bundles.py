"""Turns a teammate run folder (F1 doc plus F2/F3/F4 outputs) into F7's ReportInputs.

Layout written by the F2/F3/F4 containers (read-only here):
    <reports>/<INC>/incident.json                      F1 incident document
    <runs>/<INC>-<stamp>-<random>/f2/investigation[.initial].json
    <runs>/<folder>/f3/output[.initial].json            F3 public contract result
    <runs>/<folder>/f4/output[.initial].json            F4 recommendation result
The final file wins over the .initial one. Ingest and the F2 re-investigation adapter both go through here.
"""
import json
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


class RunBundles:
    def __init__(self, reports_dir: Path, runs_dir: Path):
        self.reports_dir, self.runs_dir = Path(reports_dir), Path(runs_dir)

    def folders(self) -> list[Path]:
        if not self.runs_dir.is_dir():
            return []
        return sorted((p for p in self.runs_dir.iterdir() if p.is_dir()), key=lambda p: p.name)

    def _incident_doc(self, incident_id: str) -> dict | None:
        base = self.reports_dir / incident_id
        if (base / "incident.json").is_file():
            return _read(base / "incident.json")
        snapshots = sorted((base / "snapshots").glob("*/incident.json")) if (base / "snapshots").is_dir() else []
        return _read(snapshots[-1]) if snapshots else None

    def latest(self, folder: Path) -> ReportInputs | None:
        """The newest outputs of a run; None while F2 is unfinished or the F1 document is missing."""
        f2 = _pick(folder / "f2", "investigation")
        if f2 is None:
            return None
        investigation = InvestigationResult.model_validate(_read(f2))
        doc = self._incident_doc(investigation.incident_id)
        if doc is None:
            return None
        f3, f4 = _pick(folder / "f3", "output"), _pick(folder / "f4", "output")
        correlation = _read(f3) if f3 else None
        recommendation = _read(f4) if f4 else None
        if recommendation is not None and (correlation is None or
                                           recommendation.get("correlation_run_id") != correlation.get("run_id")):
            recommendation = None  # F4 has not caught up with the newest F3 run
        return self.inputs_from(doc, investigation, correlation, recommendation)

    def locate(self, incident_id: str, investigation_run_id: str) -> RunContext:
        for folder in self.folders():
            if folder.name != incident_id and not folder.name.startswith(incident_id + "-"):
                continue
            for name in ("investigation.json", "investigation.initial.json"):
                path = folder / "f2" / name
                if not path.is_file():
                    continue
                prior = InvestigationResult.model_validate(_read(path))
                if prior.run_id == investigation_run_id and prior.incident_id == incident_id:
                    doc = self._incident_doc(incident_id)
                    if doc is None:
                        raise LookupError(f"no F1 incident document for {incident_id}")
                    return RunContext(folder=folder, incident_doc=doc, prior=prior)
        raise LookupError(f"no F2 run {investigation_run_id!r} for incident {incident_id!r}")

    def inputs_from(self, incident_doc: dict, investigation: InvestigationResult | None,
                    correlation_public: dict | None, recommendation: dict | None) -> ReportInputs:
        incident, alerts = incident_from_f1(incident_doc)
        return ReportInputs(incident=incident, alerts=alerts, investigation=investigation,
                            correlation=correlation_public, recommendations=recommendation)
