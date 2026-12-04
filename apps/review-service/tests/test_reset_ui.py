"""The reset button is available to reviewers, while destructive calls stay mocked."""
import hashlib
import json
import re

from fastapi.testclient import TestClient

from observa_hitl.auth import ReviewerDirectory
from observa_review_service.app import create_app
from observa_review_service.db import upgrade
from observa_review_service.settings import Settings
from observa_review_service.ui import routes


def _client(tmp_path):
    path = tmp_path / "reviewers.json"
    entries = []
    for ident, roles, token in (("alice", ["reviewer", "viewer"], "alice-token"),
                                ("victor", ["viewer"], "victor-token")):
        entries.append({"reviewer_id": ident, "display_name": ident, "roles": roles,
                        "token_sha256": hashlib.sha256(token.encode()).hexdigest()})
    path.write_text(json.dumps({"reviewers": entries}))
    database_url = f"sqlite:///{(tmp_path / 'review.sqlite3').as_posix()}"
    upgrade(database_url)
    reports = tmp_path / "reports"
    runs = tmp_path / "runs"
    reports.mkdir()
    runs.mkdir()
    settings = Settings(DATABASE_URL=database_url, F1_REPORTS_DIR=str(reports), F3_RUNS_DIR=str(runs),
                        RESET_CONTROL_URL="http://reset-control:8001", SERVICE_TOKEN="internal-token")
    directory = ReviewerDirectory.from_file(path)
    return TestClient(create_app(settings=settings, reviewers=directory, session_secret="test-secret"))


def test_reviewer_sees_button_and_must_reenter_own_token(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(routes, "_reset_request", lambda *_args: calls.append(_args) or {"phase": "queued"})
    with _client(tmp_path) as client:
        client.post("/ui/login", data={"token": "alice-token"})
        page = client.get("/ui")
        assert 'data-testid="reset-trigger"' in page.text
        assert 'id="reset-dialog"' in page.text
        assert 'data-testid="reset-trigger"' in client.get("/ui/resetting").text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        payload = {"csrf_token": csrf, "confirmation": "RESET ALL DEMO DATA"}
        assert client.post("/ui/reset", data={**payload, "reviewer_token": "victor-token"}).status_code == 403
        assert client.post("/ui/reset", data={**payload, "reviewer_token": "alice-token"},
                           follow_redirects=False).status_code == 303
    assert len(calls) == 1


def test_viewer_cannot_reset(tmp_path):
    with _client(tmp_path) as client:
        client.post("/ui/login", data={"token": "victor-token"})
        assert 'data-testid="reset-trigger"' not in client.get("/ui").text
        assert client.post("/ui/reset", data={"confirmation": "RESET ALL DEMO DATA"}).status_code == 403
