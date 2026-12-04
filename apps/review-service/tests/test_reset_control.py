"""The reset controller is tested with fake Docker calls, never real demo data."""
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from observa_review_service import reset_control as reset


def test_reset_requires_internal_token(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "internal-secret")
    client = TestClient(reset.app)
    assert client.post("/reset").status_code == 403
    assert client.get("/status").status_code == 403
    assert client.get("/status", headers={"X-Reset-Service-Token": "wrong"}).status_code == 403
    assert client.get("/status", headers={"X-Reset-Service-Token": "internal-secret"}).status_code == 200


def test_clear_directory_keeps_root_and_gitkeep(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    (root / ".gitkeep").touch()
    (root / "incident.txt").write_text("example")
    (root / "nested").mkdir()
    (root / "nested" / "run.json").write_text("example")
    reset.clear_directory(root)
    assert sorted(p.name for p in root.iterdir()) == [".gitkeep"]


def test_clear_directory_refuses_symlink(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(RuntimeError, match="unsafe"):
        reset.clear_directory(link)


def test_project_filter_excludes_other_containers(monkeypatch):
    rows = [{"Id": "review-id", "Labels": {"com.docker.compose.service": "review"}},
            {"Id": "alerts-id", "Labels": {"com.docker.compose.service": "alerts"}},
            {"Id": "control-id", "Labels": {"com.docker.compose.service": "reset-control"}}]
    seen = []

    def fake_docker(method, path, **_):
        seen.append(path)
        return rows

    monkeypatch.setattr(reset, "docker", fake_docker)
    assert reset.project_containers() == {"review": "review-id", "alerts": "alerts-id"}
    assert "com.docker.compose.project=observa" in unquote(seen[0])


def test_unknown_project_service_aborts(monkeypatch):
    rows = [{"Id": "review-id", "Labels": {"com.docker.compose.service": "review"}},
            {"Id": "alerts-id", "Labels": {"com.docker.compose.service": "alerts"}},
            {"Id": "other-id", "Labels": {"com.docker.compose.service": "other"}}]
    monkeypatch.setattr(reset, "docker", lambda *_args, **_kwargs: rows)
    with pytest.raises(RuntimeError, match="Unknown OBSERVA services"):
        reset.project_containers()


def test_reset_restarts_migration_before_application(monkeypatch, tmp_path):
    services = ("postgres", "db-migrate", "memory-init", "review", "alerts")
    containers = {service: service for service in services}
    running = {service: service not in {"db-migrate", "memory-init"} for service in services}
    actions = []
    monkeypatch.setattr(reset, "START_ORDER", services)
    monkeypatch.setattr(reset, "DATA_DIRS", (str(tmp_path),))
    monkeypatch.setattr(reset, "project_containers", lambda: containers)
    monkeypatch.setattr(reset.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(reset, "inspect", lambda cid: {"State": {"Running": running[cid]}})
    monkeypatch.setattr(reset, "wait_for", lambda cid, **kw: actions.append(("wait", cid, kw["success"])))
    monkeypatch.setattr(reset, "clear_directory", lambda path: actions.append(("clear", str(path))))

    def fake_docker(method, path, **_):
        service = path.split("/")[2]
        if path.endswith("/start"):
            running[service] = True
            actions.append(("start", service))
        elif "/stop?" in path:
            running[service] = False
            actions.append(("stop", service))

    monkeypatch.setattr(reset, "docker", fake_docker)
    reset.perform_reset()
    assert reset.state["phase"] == "complete"
    assert actions.index(("wait", "postgres", "healthy")) < actions.index(("start", "db-migrate"))
    assert actions.index(("wait", "db-migrate", "exited")) < actions.index(("start", "review"))
    assert actions.index(("wait", "memory-init", "exited")) < actions.index(("start", "review"))
