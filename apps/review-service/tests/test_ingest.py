"""The ingest watcher: posts changed run bundles to the review service, once per change."""
import json
from types import SimpleNamespace

import httpx

from observa_review_service import ingest
from observa_review_service.adapters.run_bundles import RunBundles

from run_fixtures import dump, f1_doc, f1_snapshot, f2_result, f3_public, f3_state, f4_result, make_run, resolved

TOKEN = "service-token"


class FakeService:
    def __init__(self, status=201):
        self.status, self.posts = status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.posts.append((request.url.path, request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(self.status, json={"ok": True})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self), base_url="http://review.test")


def test_ingest_skips_monitoring_only_incident(tmp_path):
    folder = tmp_path / "INC-monitoring"
    folder.mkdir()
    bundles = SimpleNamespace(
        folders=lambda: [folder],
        latest=lambda _folder: SimpleNamespace(
            incident=SimpleNamespace(affected_services=["observability:loki"])))
    service = FakeService()
    with service.client() as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 0
    assert service.posts == []


def state(base):
    return json.loads((base / "f6" / "ingested.json").read_text(encoding="utf-8"))


def test_ingest_posts_once_per_change(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result())
    bundles, service = RunBundles(reports, runs), FakeService()
    with service.client() as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert ingest.ingest_once(bundles, client, TOKEN) == 0
        assert len(service.posts) == 1
        path, auth, body = service.posts[0]
        assert path == "/internal/v1/reports" and auth == f"Bearer {TOKEN}"
        assert body["incident"]["incident_id"] == "INC-F1-SAMPLE-OPEN"
        assert state(base)["outcome"] == "posted"

        dump(base / "f4" / "output.json", f4_result(action="Restart the pool"))
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert len(service.posts) == 2
        assert service.posts[1][2]["recommendations"]["recommendation_options"][0]["action"] == "Restart the pool"


def test_ingest_reposts_when_assembly_changes_but_inputs_do_not(tmp_path, monkeypatch):
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result())
    bundles, service = RunBundles(reports, runs), FakeService()
    with service.client() as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert ingest.ingest_once(bundles, client, TOKEN) == 0
        monkeypatch.setattr(ingest, "report_digest", lambda _content: "new-assembly")
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert ingest.ingest_once(bundles, client, TOKEN) == 0
    assert len(service.posts) == 2
    assert service.posts[0][2] == service.posts[1][2]


def test_a_later_f1_resolution_does_not_rewrite_an_earlier_run(tmp_path):
    """PR #35 review, issue 2: an investigation finished while the incident was open must keep reporting
    the open snapshot it was pinned to. F1 recording the recovery later must neither change that report
    nor post a new version (a reviewer would read it as the investigation verifying the recovery)."""
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result(), stage="initial")
    opened = f1_snapshot(reports, f1_doc("open"), "r3-synthetic")
    f3_state(base / "f3" / ".state" / "correlation.initial.json", "r3-synthetic", "initial")
    bundles, service = RunBundles(reports, runs), FakeService()
    with service.client() as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        f1_snapshot(reports, resolved(opened), "r4-synthetic")  # F1 publishes the recovery at 11:00
        assert ingest.ingest_once(bundles, client, TOKEN) == 0  # the old run is reprocessed: nothing new
    [(_, _, body)] = service.posts
    assert body["incident"]["end_time"] is None


def test_ingest_skips_runs_without_a_finished_f2(tmp_path):
    reports, runs, _ = make_run(tmp_path, f3=f3_public())
    service = FakeService()
    with service.client() as client:
        assert ingest.ingest_once(RunBundles(reports, runs), client, TOKEN) == 0
    assert service.posts == []


def test_ingest_4xx_is_not_retried_forever(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result())
    bundles, service = RunBundles(reports, runs), FakeService(status=422)
    with service.client() as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert ingest.ingest_once(bundles, client, TOKEN) == 0
        assert len(service.posts) == 1
        assert state(base)["outcome"] == "rejected"
        dump(base / "f3" / "output.json", f3_public())  # new content gets a fresh attempt
        assert ingest.ingest_once(bundles, client, TOKEN) == 1


def test_ingest_5xx_and_outage_are_retried(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result())
    bundles, service = RunBundles(reports, runs), FakeService(status=503)
    with service.client() as client:
        ingest.ingest_once(bundles, client, TOKEN)
        ingest.ingest_once(bundles, client, TOKEN)
    assert len(service.posts) == 2 and not (base / "f6" / "ingested.json").exists()

    def down(request):
        raise httpx.ConnectError("refused")
    with httpx.Client(transport=httpx.MockTransport(down), base_url="http://review.test") as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 0
    assert not (base / "f6" / "ingested.json").exists()


def test_ingest_survives_a_half_written_output(tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result())
    (base / "f3").mkdir()
    (base / "f3" / "output.json").write_text("{not json", encoding="utf-8")
    service = FakeService()
    with service.client() as client:
        assert ingest.ingest_once(RunBundles(reports, runs), client, TOKEN) == 0
    assert service.posts == []


def test_main_once_uses_settings(tmp_path, monkeypatch):
    reports, runs, base = make_run(tmp_path, f2=f2_result())
    service = FakeService()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("REVIEW_SERVICE_URL", "http://review.test")
    monkeypatch.setattr(ingest, "make_client", lambda url: httpx.Client(transport=httpx.MockTransport(service),
                                                                        base_url=url))
    assert ingest.main(["--once", "--reports-dir", str(reports), "--runs-dir", str(runs)]) == 0
    assert len(service.posts) == 1


import pytest


@pytest.mark.parametrize("status", [401, 403, 408, 425, 429])
def test_ingest_transient_4xx_writes_no_state_and_is_retried(tmp_path, status, caplog):
    reports, runs, base = make_run(tmp_path, f2=f2_result())
    bundles, service = RunBundles(reports, runs), FakeService(status=status)
    with service.client() as client:
        ingest.ingest_once(bundles, client, TOKEN)
        assert not (base / "f6" / "ingested.json").exists()
        ingest.ingest_once(bundles, client, TOKEN)
        assert len(service.posts) == 2
        service.status = 201  # token fixed: the unchanged run is re-sent
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert state(base)["outcome"] == "posted"
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("status", [400, 404, 409, 422])
def test_ingest_other_4xx_stays_rejected(tmp_path, status):
    reports, runs, base = make_run(tmp_path, f2=f2_result())
    service = FakeService(status=status)
    with service.client() as client:
        ingest.ingest_once(RunBundles(reports, runs), client, TOKEN)
    assert state(base)["outcome"] == "rejected"


def test_ingest_state_write_failure_does_not_crash(tmp_path, monkeypatch):
    reports, runs, base = make_run(tmp_path, f2=f2_result())

    def boom(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(ingest, "_record", boom)
    service = FakeService()
    with service.client() as client:
        bundles = RunBundles(reports, runs)
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
        assert ingest.ingest_once(bundles, client, TOKEN) == 1  # no state: re-posted, which is idempotent


def test_failed_f3_and_f4_outputs_are_published_and_the_report_assembles(tmp_path):
    """Review Focus 4: an agent that ends `failed` with its error envelope is still a reviewable run."""
    envelope = {"code": "PROVIDER_ERROR", "message": "model unavailable", "retryable": True, "operation_id": "op-9"}
    f3 = dict(f3_public(), status="failed", error=envelope, root_cause_candidates=[],
              leading_candidate_id=None)
    f4 = f4_result().model_dump(mode="json")
    f4.update(status="failed", error=envelope, recommendation_options=[], ranked_recommendation_ids=[],
              top_recommendation_id=None)
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3, f4=f4)
    bundles, service = RunBundles(reports, runs), FakeService()
    with service.client() as client:
        assert ingest.ingest_once(bundles, client, TOKEN) == 1
    [(path, _, body)] = service.posts
    assert path == "/internal/v1/reports" and state(base)["outcome"] == "posted"
    assert body["recommendations"]["status"] == "failed" and body["correlation"]["status"] == "failed"
    from observa_reports.assemble import assemble
    assert assemble(bundles.latest(base)) is not None
