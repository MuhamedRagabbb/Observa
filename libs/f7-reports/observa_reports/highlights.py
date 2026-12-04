"""Small, evidence-backed reading guide for an existing report version.

This is presentation only. It selects recorded fields and cited observations from
ReportContent, so old stored versions and their content digests remain unchanged.
"""
from dataclasses import dataclass

from .content import FindingItem, RecommendationItem, ReportContent

SIGNALS = ("logs", "metrics", "traces")


@dataclass(frozen=True)
class SignalHighlight:
    name: str
    status: str
    finding: FindingItem | None
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ReportHighlights:
    duration: str | None
    incident_state: str
    recorded_alerts: int
    grouped_alerts: int
    signals: tuple[SignalHighlight, ...]
    first_action: RecommendationItem | None


def _duration(content: ReportContent) -> str | None:
    overview = content.overview
    if overview.end_time is None:
        return None
    seconds = int((overview.end_time - overview.start_time).total_seconds())
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    if minutes:
        return f"{minutes}m {seconds}s" if seconds else f"{minutes}m"
    return f"{seconds}s"


def report_highlights(content: ReportContent) -> ReportHighlights:
    signals = []
    for name in SIGNALS:
        section = getattr(content.findings, name)
        selected = None
        citations: tuple[str, ...] = ()
        for finding in section.findings:
            valid = tuple(link.evidence_id for link in finding.evidence_links
                          if link.relation == "supports" and link.support_status == "supported"
                          and link.reference_valid is True)
            if finding.claim_kind == "observation" and valid:
                selected, citations = finding, valid
                break
        signals.append(SignalHighlight(name=name, status=section.status, finding=selected,
                                       evidence_ids=citations))
    return ReportHighlights(
        duration=_duration(content),
        incident_state="F1 recorded the incident end" if content.overview.end_time else "Ongoing at this snapshot",
        recorded_alerts=len(content.alerts.items),
        grouped_alerts=len(content.alerts.items) + len(content.alerts.missing_alert_ids),
        signals=tuple(signals),
        first_action=content.recommendations.ranked[0] if content.recommendations.ranked else None,
    )
