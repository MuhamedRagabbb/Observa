"""RunBundles: real F1-F4 run folders become F7 ReportInputs."""
import pytest
from observa_investigation.contracts import MissingEvidence, SignalFinding
from observa_reports.assemble import assemble

from observa_review_service.adapters.run_bundles import RunBundles, RunContext, incident_from_f1

from run_fixtures import (OPEN_ID, dump, f1_doc, f1_snapshot, f2_result, f3_public, f3_state, f4_result,
                          make_run, resolved)


def test_incident_from_f1_sample():
    incident, alerts = incident_from_f1(f1_doc("open"))
    assert incident.incident_id == "INC-F1-SAMPLE-OPEN"
    assert incident.title == "Observed database symptoms in orders-service"
    assert incident.alerts == ["f1alert-a1", "f1alert-b2"]
    assert incident.start_time.isoformat() == "2026-11-04T09:00:00.250000+00:00"
    assert incident.end_time is None
    assert incident.affected_services == ["orders-service", "api-gateway"]
    assert incident.severity == "critical" and incident.scenario_run_id is None
    assert [(a.alert_id, a.signal_type, a.service, a.severity, a.description) for a in alerts] == [
        ("f1alert-a1", "metrics", "orders-service", "critical", "Database pool wait time"),
        ("f1alert-b2", "metrics", "api-gateway", "critical", "HTTP 5xx ratio")]
    assert all(a.timestamp == incident.start_time for a in alerts)

    resolved, [payment] = incident_from_f1(f1_doc("resolved"))
    assert resolved.severity == "medium" and resolved.end_time.isoformat() == "2026-11-04T10:05:00+00:00"
    assert (payment.alert_id, payment.severity, payment.signal_type) == ("f1alert-c3", "medium", "metrics")


@pytest.mark.parametrize("raw,mapped", [("critical", "critical"), ("high", "high"), ("warning", "medium"),
                                        ("medium", "medium"), ("low", "low"), ("info", "low")])
def test_f1_severity_map(raw, mapped):
    doc = f1_doc("open")
    doc["severity"] = raw
    assert incident_from_f1(doc)[0].severity == mapped


def test_f1_unknown_severity_or_schema_version_is_an_error():
    doc = f1_doc("open")
    doc["severity"] = "catastrophic"
    with pytest.raises(ValueError):
        incident_from_f1(doc)
    doc = f1_doc("open")
    doc["schema_version"] = "9.9"
    with pytest.raises(ValueError):
        incident_from_f1(doc)


def test_real_f2_f3_f4_models_validate_as_report_inputs(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result())
    inputs = RunBundles(reports, runs).latest(base)
    assert inputs.investigation.run_id == "inv-1" and inputs.correlation.run_id == "corr-1"
    assert inputs.recommendations.top_recommendation_id == "REC-1"


def test_real_f3_model_output_validates():
    pytest.importorskip("langchain")
    pytest.importorskip("correlation_agent.agent.contract")
    from observa_reports.inputs import CorrelationResultIn
    from correlation_agent.agent.contract import ContractCorrelationResult
    public = ContractCorrelationResult.model_validate(f3_public()).model_dump(mode="json")
    CorrelationResultIn.model_validate(public)


def test_latest_prefers_final_over_initial(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result("inv-0"), f3=f3_public("corr-0"),
                                   f4=f4_result("corr-0", action="Initial action"), stage="initial")
    dump(base / "f2" / "investigation.json", f2_result("inv-1"))
    dump(base / "f3" / "output.json", f3_public("corr-1"))
    dump(base / "f4" / "output.json", f4_result("corr-1", action="Final action"))
    inputs = RunBundles(reports, runs).latest(base)
    assert inputs.investigation.run_id == "inv-1" and inputs.correlation.run_id == "corr-1"
    assert inputs.recommendations.recommendation_options[0].action == "Final action"


def test_final_ready_waits_for_resolved_f1_and_all_final_outputs(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result("opening"), f3=f3_public("corr-open"),
                                   f4=f4_result("corr-open"), stage="initial")
    f1_snapshot(reports, f1_doc("open"), "r3-open")
    bundles = RunBundles(reports, runs)
    assert bundles.final_ready(base) is None

    closed = f1_snapshot(reports, resolved(f1_doc("open")), "r4-final")
    assert closed["status"] == "resolved" and bundles.final_ready(base) is None
    dump(base / "f2" / "investigation.json", f2_result("final"))
    dump(base / "f3" / ".state" / "correlation.json", {
        "source_run_id": "final", "report": {"history": {"phase": "final", "snapshot_id": "r4-final"}}})
    assert bundles.final_ready(base) is None  # F3 and F4 still mirror the opening pass
    dump(base / "f3" / "output.json", f3_public("corr-final"))
    assert bundles.final_ready(base) is None
    dump(base / "f4" / "output.json", f4_result("corr-final"))
    ready = bundles.final_ready(base)
    assert ready is not None and ready.incident.end_time is not None
    assert ready.investigation.run_id == "final"
    assert ready.correlation.run_id == "corr-final"


def test_initial_ready_uses_opening_snapshot_even_after_recovery(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result("opening"), f3=f3_public("corr-open"),
                                   f4=f4_result("corr-open"), stage="initial")
    opened = f1_snapshot(reports, f1_doc("open"), "r1-opening")
    bundles = RunBundles(reports, runs)
    assert bundles.initial_ready(base) is None
    dump(base / "f3" / ".state" / "correlation.initial.json", {
        "source_run_id": "opening", "report": {"history": {"phase": "initial", "snapshot_id": "r1-opening"}}})
    dump(base / "f3" / "output.initial.json", f3_public("corr-open"))
    dump(base / "f4" / "output.initial.json", f4_result("corr-open"))
    preview = bundles.initial_ready(base)
    assert preview is not None and preview.incident.end_time is None
    f1_snapshot(reports, resolved(opened), "r2-recovered")
    assert bundles.initial_ready(base).incident.end_time is None
    assert bundles.final_ready(base) is None


def test_final_report_uses_peak_metrics_when_opening_snapshot_had_none(tmp_path):
    opening = f2_result("opening")
    opening.metrics_output.status = "inconclusive"
    opening.missing_evidence = [MissingEvidence(required="metric observations", requested_from="metrics",
                                                reason="no metric evidence in this snapshot", status="unavailable")]
    opening.status = "partial"
    reports, runs, base = make_run(tmp_path, f2=opening, f3=f3_public(), f4=f4_result())
    peak = f2_result("peak")
    peak.metrics_output.findings = [SignalFinding(
        finding_id="peak:metrics:F1", signal_type="metrics", service="orders-service",
        claim="orders-service breached the latency rule", claim_kind="observation", indicator="latency",
        evidence_links=[{"evidence_id": "INC-F1-SAMPLE-OPEN/r6-peak/metrics#M1", "relation": "supports",
                         "reference_valid": True, "relevance_status": "relevant", "support_status": "supported"}],
        execution_status="completed", uncertainty=None)]
    dump(base / "f2" / "investigation.impact.json", peak)

    inputs = RunBundles(reports, runs).latest(base)
    report = assemble(inputs)
    assert inputs.investigation.run_id == "opening"  # review follow-ups still locate the source run
    assert report.findings.metrics.status == "completed"
    assert len(report.findings.metrics.findings) == 1
    assert any(entry.snapshot_id == "r6-peak" for entry in report.evidence_register)
    assert not any(gap.required == "metric observations" for gap in report.missing_evidence)
    assert opening.metrics_output.findings == []  # report assembly must not mutate F2's checkpoint


def test_latest_falls_back_to_initial_and_leaves_missing_stages_null(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result(), stage="initial")
    inputs = RunBundles(reports, runs).latest(base)
    assert inputs.investigation.run_id == "inv-1"
    assert inputs.correlation is None and inputs.recommendations is None


def test_latest_drops_recommendations_for_a_stale_correlation_run(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public("corr-2"), f4=f4_result("corr-1"))
    inputs = RunBundles(reports, runs).latest(base)
    assert inputs.correlation.run_id == "corr-2" and inputs.recommendations is None


def test_latest_none_until_f2_done(tmp_path):
    reports, runs, base = make_run(tmp_path, f3=f3_public(), f4=f4_result())
    assert RunBundles(reports, runs).latest(base) is None


def test_folders_sorted_by_name(tmp_path):
    reports, runs, _ = make_run(tmp_path, f2=f2_result(), folder="INC-F1-SAMPLE-OPEN-2")
    (runs / "INC-F1-SAMPLE-OPEN-1").mkdir()
    (runs / "stray.txt").write_text("x")
    assert [p.name for p in RunBundles(reports, runs).folders()] == ["INC-F1-SAMPLE-OPEN-1", "INC-F1-SAMPLE-OPEN-2"]


def test_locate_finds_prior_by_run_id(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result("inv-0"), stage="initial")
    dump(base / "f2" / "investigation.json", f2_result("inv-1"))
    b = RunBundles(reports, runs)
    for run_id in ("inv-0", "inv-1"):
        ctx = b.locate(OPEN_ID, run_id)
        assert isinstance(ctx, RunContext) and ctx.folder == base
        assert ctx.prior.run_id == run_id and ctx.incident_doc["id"] == OPEN_ID
    with pytest.raises(LookupError):
        b.locate(OPEN_ID, "nope")
    with pytest.raises(LookupError):
        b.locate("INC-OTHER", "inv-1")


# ---- PR #35 review, issue 2: a run reports the F1 snapshot it was pinned to, not the live document ----

def pinned_run(tmp_path, stage="initial"):
    """A run F3 pinned to the open snapshot r3; F1 has since published the recovery as r4 (now live)."""
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result(), stage=stage)
    opened = f1_snapshot(reports, f1_doc("open"), "r3-synthetic")
    suffix = ".initial" if stage == "initial" else ""
    f3_state(base / "f3" / ".state" / f"correlation{suffix}.json", "r3-synthetic", stage)
    f1_snapshot(reports, resolved(opened), "r4-synthetic")
    return reports, runs, base


@pytest.mark.parametrize("stage", ["initial", "final"])
def test_latest_reports_the_snapshot_f3_pinned_not_the_live_document(tmp_path, stage):
    reports, runs, base = pinned_run(tmp_path, stage)
    inputs = RunBundles(reports, runs).latest(base)
    assert inputs.incident.end_time is None  # r3 (open), although the live incident.json is resolved


def test_locate_gives_f2_the_pinned_snapshot(tmp_path):
    reports, runs, _ = pinned_run(tmp_path)
    ctx = RunBundles(reports, runs).locate(OPEN_ID, "inv-1")
    assert ctx.incident_doc["snapshot_id"] == "r3-synthetic" and ctx.incident_doc["status"] == "open"


def test_a_revision_keeps_the_snapshot_its_own_f3_pass_was_pinned_to(tmp_path):
    reports, runs, base = pinned_run(tmp_path)
    dump(base / "f6" / "REQ-1" / "f2.json", f2_result("inv-2", parent_run_id="inv-1"))
    ctx = RunBundles(reports, runs).locate(OPEN_ID, "inv-2")
    assert ctx.incident_doc["snapshot_id"] == "r3-synthetic"  # the root run's pin: F3 state not written yet
    f3_state(base / "f6" / "REQ-1" / "f3.state.json", "r4-synthetic")
    assert RunBundles(reports, runs).locate(OPEN_ID, "inv-2").incident_doc["snapshot_id"] == "r4-synthetic"


def test_a_missing_pinned_snapshot_is_not_replaced_by_the_live_document(tmp_path):
    reports, runs, base = pinned_run(tmp_path)
    for path in (reports / OPEN_ID / "snapshots" / "r3-synthetic").iterdir():
        path.unlink()
    bundles = RunBundles(reports, runs)
    assert bundles.latest(base) is None  # not ready (or pruned): skip, never pair with another snapshot
    with pytest.raises(LookupError, match="r3-synthetic"):
        bundles.locate(OPEN_ID, "inv-1")


def test_f3_decision_files_pin_the_run_before_its_state_is_published(tmp_path):
    """F3 writes <snapshot>.<phase>.<round>.decision.json while it works and correlation.json last."""
    reports, runs, base = pinned_run(tmp_path)
    state_dir = base / "f3" / ".state"
    (state_dir / "correlation.initial.json").unlink()
    dump(state_dir / "r3-synthetic.initial.0.decision.json", {})
    dump(state_dir / "r9-synthetic.final.0.decision.json", {})  # another phase: not this run's pin
    assert RunBundles(reports, runs).latest(base).incident.end_time is None


def test_an_unsafe_pinned_snapshot_id_is_refused(tmp_path):
    reports, runs, base = pinned_run(tmp_path)
    f3_state(base / "f3" / ".state" / "correlation.initial.json", "../../elsewhere")
    with pytest.raises(ValueError, match="snapshot"):
        RunBundles(reports, runs).latest(base)


def test_a_run_without_f3_pinning_still_uses_the_live_document(tmp_path):
    """Folders written before F3 recorded its pin (and the plain fixtures) keep the old behaviour."""
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f1_key="open")
    assert RunBundles(reports, runs).latest(base).incident.incident_id == OPEN_ID


def test_run_context_is_frozen(tmp_path):
    reports, runs, _ = make_run(tmp_path, f2=f2_result())
    ctx = RunBundles(reports, runs).locate(OPEN_ID, "inv-1")
    with pytest.raises(Exception):
        ctx.folder = tmp_path
