"""Task 3.2: the reviewer dashboard (Jinja2 + Tailwind), read-only until F6 provides the review gate."""
import re
from fastapi.testclient import TestClient

from observa_reports.inputs import ReportInputs
from observa_reports.service import ReportService
from observa_review_service.app import create_app
from observa_review_service.settings import Settings

from review_helpers import load, monitoring_bundle
from run_fixtures import OPEN_ID, dump, f1_doc, f1_snapshot, f2_result, f3_public, f4_result, make_run, resolved
from observa_review_service.adapters.run_bundles import RunBundles


def page(client, record, version=None):
    path = f"/ui/reports/{record.report_id}" + (f"/v/{version}" if version else "")
    response = client.get(path)
    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-type"].startswith("text/html")
    return response.text


def test_page_shows_version_draft_banner_and_status(client, publish):
    html = page(client, publish("payments_v1"))
    assert 'data-testid="draft-banner"' in html and "pending human review" in html
    assert re.search(r'data-testid="version-label"[^>]*>\s*v1\s*<', html)
    pill = re.search(r'<span[^>]*data-testid="status-pill"[^>]*>', html).group(0)
    assert "bg-white/5" in pill and "text-slate-300" in pill
    assert "Pending review" in html
    assert "Observed payment symptoms in payments-service" in html


def test_report_snapshot_uses_recorded_facts_and_supported_findings(client, publish):
    html = page(client, publish("payments_v2_revised"))
    assert 'data-testid="snapshot"' in html
    assert 'data-testid="recorded-duration"' in html
    assert "3m 49s" in html and "F1 recorded the incident end" in html
    assert html.count('data-testid="signal-highlight"') == 3
    assert "payments-service logged 37 &#39;payment_failed&#39;" in html
    assert "First ranked action" in html and "conditional" in html
    assert html.index('data-testid="snapshot"') < html.index('id="root-cause"')


def test_ongoing_report_snapshot_does_not_show_recorded_end(client, publish):
    html = page(client, publish("payments_v1"))
    snapshot = html.split('data-testid="snapshot"', 1)[1].split('id="root-cause"', 1)[0]
    assert "Ongoing at this snapshot" in snapshot
    assert "F1 recorded the incident end" not in snapshot


def test_inconclusive_banner_rendered(client, publish):
    html = page(client, publish("inconclusive"))
    banner = re.search(r'<div[^>]*data-testid="inconclusive-banner"[^>]*>', html).group(0)
    assert "border-slate-500" in banner
    assert "Inconclusive: no leading cause" in html


def test_contradicting_evidence_chip_rendered(client, publish):
    data = {**load("bundles", "missing_f4"), "correlation": load("f3", "correlation_contradiction")}
    html = page(client, publish(ReportInputs.model_validate(data)))
    contradicts = re.search(r'<span[^>]*data-relation="contradicts"[^>]*>', html).group(0)
    assert "bg-rose-600" in contradicts
    unresolved = re.search(r'<span[^>]*data-reference="unresolved"[^>]*>', html).group(0)
    assert "border-dashed" in unresolved and "border-slate-500" in unresolved
    supports = re.search(r'<span[^>]*data-relation="supports"[^>]*data-reference="valid"[^>]*>', html).group(0)
    assert "bg-emerald-600" in supports
    context = re.search(r'<span[^>]*data-relation="context_only"[^>]*>', html).group(0)
    assert "border-slate-600" in context


def test_claim_html_is_escaped(client, publish):
    data = load("bundles", "payments_v1")
    data["investigation"]["logs_output"]["findings"][0]["claim"] = '<script>alert("x")</script> **bold**'
    data["correlation"]["root_cause_candidates"][0]["description"] = '<img src=x onerror=alert(1)> cause'
    html = page(client, publish(ReportInputs.model_validate(data)))
    assert '<script>alert("x")</script>' not in html and "<img src=x" not in html
    assert "&lt;script&gt;" in html and "&lt;img src=x onerror=alert(1)&gt;" in html


def test_action_bar_hidden_for_superseded_version(client, publish):
    v1 = publish("payments_v1")
    publish("payments_v2_revised", expected_previous=1)
    old, current = page(client, v1, 1), page(client, v1)
    assert 'data-testid="action-bar"' not in old and "superseded by v2" in old
    assert 'data-testid="action-bar"' in current


def test_review_actions_disabled_without_f6(client_f7_only, publish):
    html = page(client_f7_only, publish("payments_v1"))
    approve = re.search(r'<button[^>]*data-testid="approve-button"[^>]*>', html).group(0)
    change = re.search(r'<button[^>]*data-testid="request-changes-button"[^>]*>', html).group(0)
    assert 'aria-disabled="true"' in approve and 'aria-disabled="true"' in change
    assert "bg-emerald-600" in approve and "border-white/20" in change
    assert "Review actions are enabled when F6 is installed" in html


def test_design_tokens_follow_the_sre_dashboard_spec(client, publish):
    html = page(client, publish("db_exhaustion"))
    assert re.search(r'<body[^>]*class="[^"]*bg-slate-950', html)
    assert 'src="https://cdn.tailwindcss.com/3.4.17?plugins=typography"' in html
    assert "bg-slate-900" in html and "border-slate-800" in html and "rounded-xl" in html
    badges = {m.group(1): m.group(0) for m in re.finditer(r'<span[^>]*data-signal="(logs|metrics|traces)"[^>]*>', html)}
    assert "sky" in badges["logs"] and "violet" in badges["metrics"] and "teal" in badges["traces"]
    assert "JetBrains+Mono" in html and "Inter" in html


def test_timeline_is_chronological_utc(client, publish):
    html = page(client, publish("payments_v2_revised"))
    stamps = re.findall(r'data-testid="timeline-time"[^>]*>([^<]+)<', html)
    assert stamps == sorted(stamps) and all(s.strip().endswith("Z") for s in stamps)


def test_index_lists_reports_with_status(client, publish):
    publish("payments_v1")
    publish("bad_deployment")
    html = client.get("/ui").text
    assert html.count('data-testid="report-card"') == 2
    assert "Observed regression symptoms in orders-service" in html


def test_incident_is_visible_before_final_report_with_english_progress(engine, tmp_path):
    reports = tmp_path / "reports"
    runs = tmp_path / "runs"
    doc = f1_doc("open")
    dump(reports / OPEN_ID / "incident.json", doc)
    settings = Settings(F1_REPORTS_DIR=str(reports), F3_RUNS_DIR=str(runs),
                        REVIEWERS_FILE=str(tmp_path / "none.json"))
    with TestClient(create_app(settings=settings, engine=engine, f6=False)) as http:
        index = http.get("/ui").text
        assert 'data-testid="pending-incident-card"' in index
        assert "Preparing initial and final reports" in index and "F1 · Recovery confirmed" in index
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert 'data-testid="pipeline"' in page and 'data-testid="incident-progress"' not in page
        assert 'data-testid="live-activity"' in page
        assert "F1 is monitoring recovery" in page
        assert 'data-node="F1" data-node-state="live"' in page
        assert "Incident detected" in page
        run = runs / OPEN_ID
        dump(run / "f3" / ".state" / "activity.initial.json", [
            {"stage": "f2", "status": "running", "at": "2026-11-04T09:02:00Z", "error": "secret-value"},
            {"stage": "f2", "status": "completed", "at": "2026-11-04T09:03:00Z"},
            {"stage": "f3", "status": "running", "at": "2026-11-04T09:04:00Z"},
            {"stage": "f3", "status": "retrying", "reason": "rate_limit",
             "error": "secret-value", "at": "2026-11-04T09:05:00Z"}])
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert "F3 started correlating evidence (initial analysis)" in page
        assert "Provider rate limit; retry scheduled" in page
        assert "Technical details by service" in page and "secret-value" not in page
        index = http.get("/ui").text
        assert "Latest activity: F3 is waiting to retry (initial analysis)" in index
        closed = {**resolved(doc), "snapshot_id": "final-ui"}
        dump(reports / OPEN_ID / "incident.json", closed)
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert 'data-node="F2" data-node-state="live"' in page
        assert "Incident resolved" in page
        dump(run / "f3" / ".state" / "activity.final.json", [
            {"stage": "f2", "status": "completed", "at": "2026-11-04T11:01:00Z"},
            {"stage": "f3", "status": "running", "at": "2026-11-04T11:02:00Z"}])
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert "F3 started correlating evidence (final analysis)" in page
        dump(run / "f3" / ".state" / "correlation.json", {
            "report": {"history": {"phase": "final", "snapshot_id": "final-ui"}}})
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert 'data-node="F3" data-node-state="live"' in page
        dump(run / "f3" / "output.json", f3_public())
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert 'data-node="F4" data-node-state="live"' in page
        dump(run / "f4" / "output.json", f4_result())
        page = http.get(f"/ui/incidents/{OPEN_ID}").text
        assert 'data-node="F7" data-node-state="live"' in page
        assert http.get("/ui/incidents/INC-unknown").status_code == 404


def test_published_report_shows_human_review_as_current_step(client, publish):
    html = page(client, publish("payments_v1"))
    assert 'data-node="F7" data-node-state="done"' in html
    assert 'data-node="F6" data-node-state="human"' in html and 'data-testid="evidence-overview"' in html
    assert 'data-testid="live-activity"' in html
    assert 'data-testid="activity-drawer-toggle"' in html
    assert 'id="activity-drawer" role="dialog" aria-label="Live activity" hidden' in html
    assert html.index('data-testid="live-activity"') > html.index('Executive summary')
    assert 'href="#summary"' in html and 'id="summary"' in html
    assert 'href="#findings"' in html and 'id="findings"' in html
    assert "Final report is ready for human review" in html


def test_initial_preview_is_read_only_and_final_starts_at_v1(engine, tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result("opening"), f3=f3_public("corr-open"),
                                   f4=f4_result("corr-open"), stage="initial")
    opened = f1_snapshot(reports, f1_doc("open"), "r1-opening")
    dump(base / "f3" / ".state" / "correlation.initial.json", {
        "source_run_id": "opening", "report": {"history": {"phase": "initial", "snapshot_id": "r1-opening"}}})
    dump(base / "f3" / "output.initial.json", f3_public("corr-open"))
    dump(base / "f4" / "output.initial.json", f4_result("corr-open"))
    settings = Settings(F1_REPORTS_DIR=str(reports), F3_RUNS_DIR=str(runs),
                        REVIEWERS_FILE=str(tmp_path / "none.json"))
    with TestClient(create_app(settings=settings, engine=engine, f6=False)) as http:
        initial = http.get(f"/ui/incidents/{OPEN_ID}/initial")
        assert initial.status_code == 200
        assert "Initial report · preliminary" in initial.text
        assert "Observed database symptoms in orders-service" in initial.text
        assert 'data-testid="approve-button"' not in initial.text
        assert 'data-testid="initial-counter"' not in initial.text
        assert "Initial report ready · preparing final" in http.get("/ui").text
        assert initial.text.index('data-testid="progress-sidebar"') > initial.text.index('Executive summary')
        assert 'data-testid="activity-drawer-toggle"' in initial.text
        assert 'id="activity-drawer" role="dialog" aria-label="Live activity" hidden' in initial.text
        with engine.connect() as conn:
            assert ReportService().catalog(conn) == []

        f1_snapshot(reports, resolved(opened), "r2-final")
        dump(base / "f2" / "investigation.json", f2_result("final"))
        dump(base / "f3" / ".state" / "correlation.json", {
            "source_run_id": "final", "report": {"history": {"phase": "final", "snapshot_id": "r2-final"}}})
        dump(base / "f3" / "output.json", f3_public("corr-final"))
        dump(base / "f4" / "output.json", f4_result("corr-final"))
        final_inputs = RunBundles(reports, runs).final_ready(base)
        assert final_inputs is not None
        with engine.begin() as conn:
            record = ReportService().publish(conn, final_inputs)
        assert record.version == 1
        assert http.get(f"/ui/incidents/{OPEN_ID}/initial").status_code == 200
        final_page = http.get(f"/ui/reports/{record.report_id}").text
        assert 'data-testid="initial-report-link"' in final_page
        assert 'data-testid="final-counter"' not in final_page
        assert 'data-node="F7" data-node-state="done"' in final_page
        assert 'data-node="F6" data-node-state="human"' in final_page
        assert final_page.index('data-testid="progress-sidebar"') > final_page.index('Executive summary')
        assert final_page.index('data-testid="progress-sidebar"') < final_page.index('data-testid="evidence-overview"')


def test_show_all_activity_keeps_older_incident_events(engine, tmp_path):
    reports, runs = tmp_path / "reports", tmp_path / "runs"
    dump(reports / OPEN_ID / "incident.json", f1_doc("open"))
    rows = [{"stage": "f2", "status": "running", "at": f"2026-11-04T09:{i:02}:00Z"}
            for i in range(16)]
    dump(runs / OPEN_ID / "f3" / ".state" / "activity.initial.json", rows)
    settings = Settings(F1_REPORTS_DIR=str(reports), F3_RUNS_DIR=str(runs),
                        REVIEWERS_FILE=str(tmp_path / "none.json"))
    with TestClient(create_app(settings=settings, engine=engine, f6=False)) as http:
        html = http.get(f"/ui/incidents/{OPEN_ID}").text
    assert 'data-testid="show-all-activity"' in html
    assert "Show all activity (17 events)" in html
    assert html.count('data-activity-stage="F2"') == 16
    assert "F1 detected the incident" in html


def test_monitoring_only_report_is_hidden_from_review_ui(client, publish):
    publish("payments_v1")
    monitoring = publish(monitoring_bundle())
    html = client.get("/ui").text
    assert html.count('data-testid="report-card"') == 1
    assert "Telemetry source unavailable" not in html
    detail = client.get(f"/ui/reports/{monitoring.report_id}", follow_redirects=False)
    assert detail.status_code == 303 and detail.headers["location"] == "/ui"


def test_unknown_report_page_is_404_html(client, publish):
    publish("payments_v1")
    response = client.get("/ui/reports/RPT-missing")
    assert response.status_code == 404 and "text/html" in response.headers["content-type"]
    assert "does not exist" in response.text


def test_root_redirects_to_dashboard(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307) and response.headers["location"] == "/ui"
