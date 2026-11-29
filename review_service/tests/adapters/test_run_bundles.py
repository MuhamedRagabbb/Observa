"""RunBundles: real F1-F4 run folders become F7 ReportInputs."""
import pytest

from observa_review_service.adapters.run_bundles import RunBundles, RunContext, incident_from_f1

from run_fixtures import OPEN_ID, dump, f1_doc, f2_result, f3_public, f4_result, make_run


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


def test_run_context_is_frozen(tmp_path):
    reports, runs, _ = make_run(tmp_path, f2=f2_result())
    ctx = RunBundles(reports, runs).locate(OPEN_ID, "inv-1")
    with pytest.raises(Exception):
        ctx.folder = tmp_path
