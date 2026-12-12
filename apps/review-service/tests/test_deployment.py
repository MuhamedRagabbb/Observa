"""The container setup must keep the service local, keep secrets out of the image and match Settings."""
from observa_testkit import repo_root
import re
from pathlib import Path

import pytest
import yaml

from observa_review_service.settings import Settings

SERVICE = Path(__file__).resolve().parents[1]
REPO = repo_root()


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load((SERVICE / "compose.yaml").read_text(encoding="utf-8"))


def test_compose_runs_the_ui_and_the_worker_from_one_image(compose):
    services = compose["services"]
    assert set(services) == {"review", "review-worker"}
    for name in services:
        build = services[name]["build"]
        assert build["context"] == "../.." and build["dockerfile"] == "apps/review-service/docker/Dockerfile"
        assert services[name]["image"] == "observa-review-service:local"
    assert "--loop" in " ".join(services["review-worker"]["command"])
    assert services["review-worker"]["depends_on"]["review"]["condition"] == "service_healthy"
    assert "healthcheck" in services["review"]


def test_ui_is_bound_to_loopback_on_8095_only(compose):
    assert compose["services"]["review"]["ports"] == ["127.0.0.1:8095:8000"]
    assert "ports" not in compose["services"]["review-worker"]  # the worker serves nothing


def test_database_and_memory_live_on_a_volume_and_reviewers_are_read_only(compose):
    assert "review-data" in compose["volumes"]
    for name, service in compose["services"].items():
        env = service["environment"]
        assert env["DATABASE_URL"] == "sqlite:////data/review.sqlite3", name
        assert env["MEMORY_SINK_DIR"] == "/data/memory" and env["REVIEWERS_FILE"] == "/run/config/reviewers.json"
        volumes = service["volumes"]
        assert {"type": "volume", "source": "review-data", "target": "/data"} in volumes
        [reviewers] = [v for v in volumes if v.get("target") == "/run/config/reviewers.json"]
        assert reviewers["type"] == "bind" and reviewers["read_only"] is True
        assert reviewers["bind"]["create_host_path"] is False  # a missing file fails loudly, never a directory
        assert service["env_file"] == [{"path": ".env", "required": True}]


def test_dockerfile_is_pinned_non_root_and_has_no_secrets():
    dockerfile = (SERVICE / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.startswith("FROM python:3.12-slim")
    assert "requirements.lock" in dockerfile and "USER " in dockerfile
    for name in ("GROQ_API_KEY", "SESSION_SECRET", "SERVICE_TOKEN", "reviewers.json", ".env"):
        assert name not in dockerfile, name
    ignore = (SERVICE / "docker" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
    for pattern in ("**/.env", "**/reviewers.json", "**/data", "**/*.sqlite3"):
        assert pattern in ignore, pattern


def test_env_example_documents_every_setting_without_real_values():
    example = (SERVICE / ".env.example").read_text(encoding="utf-8")
    keys = dict(re.findall(r"^([A-Z_][A-Z0-9_]*)=(.*)$", example, flags=re.MULTILINE))
    assert set(keys) == set(Settings.model_fields)
    for secret in ("GROQ_API_KEY", "SESSION_SECRET", "SERVICE_TOKEN_SHA256", "SERVICE_TOKEN"):
        assert keys[secret] == "", secret  # placeholders only
    assert keys["INTERPRETER"] == "fake"


def test_local_secrets_are_git_ignored():
    import shutil
    import subprocess
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    paths = ["apps/review-service/reviewers.json", "apps/review-service/.env", "apps/review-service/data/review.sqlite3",
             "apps/review-service/data/memory/DEC-1.json"]
    result = subprocess.run(["git", "check-ignore", *paths], cwd=REPO, capture_output=True, text=True)
    assert sorted(result.stdout.split()) == sorted(paths)
    kept = subprocess.run(["git", "check-ignore", "apps/review-service/.env.example",
                           "apps/review-service/reviewers.example.json"], cwd=REPO, capture_output=True, text=True)
    assert kept.stdout.strip() == ""  # the examples are committed


def test_migrate_command_creates_the_schema_before_the_ui_starts(tmp_path, capsys):
    from sqlalchemy import inspect

    from observa_review_service.db import make_engine
    from observa_review_service.migrate import main
    url = f"sqlite:///{(tmp_path / 'fresh' / 'review.sqlite3').as_posix()}"  # parent folder does not exist yet
    main(["--database-url", url])
    main(["--database-url", url])  # idempotent: a restart re-runs it
    engine = make_engine(url)
    try:
        assert {"report_versions", "review_cycles", "outbox_events"} <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert "schema is up to date" in capsys.readouterr().out


def test_compose_migrates_before_serving(compose):
    command = " ".join(compose["services"]["review"]["command"])
    assert command.index("observa_review_service.migrate") < command.index("uvicorn")
    assert "--host 0.0.0.0 --port 8000" in command


def test_readme_covers_running_tokens_worker_and_tests():
    readme = (SERVICE / "README.md").read_text(encoding="utf-8")
    for must in ("docker compose -f apps/review-service/compose.yaml up", "python -m observa_review_service.seed",
                 "-m observa_review_service.worker --loop", "reviewers.json", "hashlib.sha256",
                 "--rootdir", "setup-local.ps1", "INTERPRETER=groq", "http://127.0.0.1:8095/ui"):
        assert must in readme, must


# --- integrated run: root compose + compose.integrated.yaml + the agents image -------------------------------

INTEGRATED = {"review", "review-worker", "review-reinvestigate", "review-ingest", "reset-control"}


@pytest.fixture(scope="module")
def integrated():
    return yaml.safe_load((SERVICE / "compose.integrated.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def root_compose():
    return yaml.safe_load((REPO / "compose.yaml").read_text(encoding="utf-8"))


def _mounts(service):
    """Every volume of a service as {target: read_only}, for both the short and the long syntax."""
    result = {}
    for volume in service.get("volumes", []):
        if isinstance(volume, str):
            parts = volume.split(":")
            result[parts[1]] = len(parts) > 2 and parts[2] == "ro"
        else:
            result[volume["target"]] = bool(volume.get("read_only"))
    return result


def _env(service):
    env = service.get("environment", {})
    return dict(item.split("=", 1) for item in env) if isinstance(env, list) else dict(env)


def _env_files(service):
    return [e if isinstance(e, str) else e["path"] for e in service.get("env_file", [])]


def _included_files(root_compose):
    """Every compose file the root includes, for both the short (path) and the long ({path: [...]}) syntax."""
    files = []
    for entry in root_compose["include"]:
        paths = entry if isinstance(entry, str) else entry["path"]
        files.extend([paths] if isinstance(paths, str) else paths)
    return files


def test_root_compose_includes_the_integrated_file_and_keeps_its_other_includes(root_compose):
    included = _included_files(root_compose)
    assert "apps/review-service/compose.integrated.yaml" in included
    assert {"apps/dummy-app/docker-compose.yml", "services/f1-alerts/docker-compose.yml"} <= set(included)


# ---- PR #35 review, issue 3: F1's telemetry network, standalone and integrated -------------------------

F1_COMPOSE = "services/f1-alerts/docker-compose.yml"
F1_INTEGRATED = "services/f1-alerts/compose.integrated.yaml"


class _ComposeLoader(yaml.SafeLoader):
    """safe_load plus Compose's merge tags (`!override`, `!reset`), which keep the tagged value."""


def _compose_tag(loader, _suffix, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


_ComposeLoader.add_multi_constructor("!", _compose_tag)


def _load(rel):
    return yaml.load((REPO / rel).read_text(encoding="utf-8"), Loader=_ComposeLoader)


def test_standalone_f1_joins_the_dummy_apps_own_observability_network():
    """The README's standalone run (dummy app up, then F1 as its own project) must land F1 on the network
    where prometheus, loki and jaeger live: the dummy app project's `observability` network."""
    dummy = _load("apps/dummy-app/docker-compose.yml")
    for service in ("prometheus", "loki", "jaeger"):
        assert "observability" in dummy["services"][service]["networks"], service
    expected = f"{dummy['name']}_observability"  # observa-dummy_observability
    assert _load(F1_COMPOSE)["networks"]["telemetry"] == {
        "external": True, "name": "${OBSERVABILITY_NETWORK:-" + expected + "}"}


def test_integrated_root_project_overrides_f1_onto_the_dummy_apps_network(root_compose):
    """In the root project F1 joins the dummy app's own `observability` network key. A second key with the same
    Docker name (the old `telemetry: name: observa_observability`) makes `docker compose up` fail: Compose labels
    each network with its key, so the second key finds the first key's label."""
    [entry] = [e for e in root_compose["include"] if isinstance(e, dict) and F1_COMPOSE in e["path"]]
    assert entry["path"] == [F1_COMPOSE, F1_INTEGRATED]  # the override is applied after F1's own file
    override = _load(F1_INTEGRATED)
    assert override["services"]["alerts"]["networks"] == ["observability"]
    assert "networks" not in override  # it references the dummy app's key; it never defines a second one
    assert "telemetry" not in root_compose.get("networks", {})


def _resolved(*args, cwd):
    import json
    import os
    import shutil
    import subprocess
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    env = {k: v for k, v in os.environ.items() if k != "OBSERVABILITY_NETWORK"}  # test the defaults
    done = subprocess.run(["docker", "compose", *args, "config", "--format", "json", "--no-env-resolution"],
                          cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    if done.returncode != 0 and "docker: 'compose' is not a docker command" in done.stderr:
        pytest.skip("docker compose plugin not installed")
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_compose_resolves_f1_to_the_right_network_standalone_and_integrated():
    """What Docker Compose itself makes of both setups with default settings (read-only: config only)."""
    standalone = _resolved(cwd=REPO / "services" / "f1-alerts")
    assert standalone["networks"]["telemetry"]["name"] == "observa-dummy_observability"
    assert standalone["networks"]["telemetry"]["external"] is True
    assert "telemetry" in standalone["services"]["alerts"]["networks"]
    integrated = _resolved("-f", "compose.yaml", cwd=REPO)
    names = [n["name"] for n in integrated["networks"].values()]
    assert len(names) == len(set(names)), names  # one key per Docker network, or `up` fails on the label check
    assert integrated["networks"]["observability"]["name"] == "observa_observability"
    assert not integrated["networks"]["observability"].get("external", False)
    for service in ("alerts", "investigate", "review-reinvestigate", "prometheus", "loki", "jaeger"):
        assert "observability" in integrated["services"][service]["networks"], service


def test_integrated_file_defines_the_review_services(integrated):
    assert set(integrated["services"]) == INTEGRATED
    assert "name" not in integrated  # the including project names it (observa), so the volume is observa_review-data


def test_only_the_review_ui_publishes_a_port_and_only_on_loopback(integrated):
    assert integrated["services"]["review"]["ports"] == ["127.0.0.1:8095:8000"]
    for name in INTEGRATED - {"review"}:
        assert "ports" not in integrated["services"][name], name


def test_no_service_uses_host_networking(integrated, root_compose):
    for compose in (integrated, root_compose):
        for name, service in compose["services"].items():
            assert service.get("network_mode") != "host", name


def test_images_and_build_contexts(integrated):
    services = integrated["services"]
    for name in ("review", "review-worker", "review-ingest"):
        assert services[name]["image"] == "observa-review-service:local", name
        assert services[name]["build"] == {"context": "../..", "dockerfile": "apps/review-service/docker/Dockerfile"}, name
    reinvestigate = services["review-reinvestigate"]
    assert reinvestigate["image"] == "observa-review-agents:local"
    assert reinvestigate["build"] == {"context": "../..", "dockerfile": "apps/review-service/docker/Dockerfile.agents", "additional_contexts": {"agents_base": "service:investigate"}}


def test_review_data_volume_is_shared_by_the_database_users(integrated):
    assert "review-data" in integrated["volumes"]
    for name in ("review", "review-worker", "review-reinvestigate"):
        assert {"type": "volume", "source": "review-data", "target": "/data"} in integrated["services"][name]["volumes"], name
    assert _env(integrated["services"]["review"])["DATABASE_URL"] == "sqlite:////data/review.sqlite3"


def test_every_writer_of_the_shared_runs_folder_runs_as_the_review_uid(integrated, root_compose):
    """investigate/recommend create the run folders; review-ingest and review-reinvestigate write their state
    and revisions into the same folders as uid 10001. A root-run writer leaves root-owned 0755 folders that
    uid 10001 cannot write into (review-ingest: `Permission denied: '/runs/INC-.../f6'`)."""
    for dockerfile in ("Dockerfile", "Dockerfile.agents"):
        assert "--uid 10001" in (SERVICE / "docker" / dockerfile).read_text(encoding="utf-8"), dockerfile
    writers = {name: s for name, s in {**root_compose["services"], **integrated["services"]}.items()
               if _mounts(s).get("/runs") is False}
    assert set(writers) == {"investigate", "recommend", "review-ingest", "review-reinvestigate"}
    for name in ("investigate", "recommend"):
        assert writers[name].get("user") == "10001", name  # the review images already run as uid 10001


def test_every_writer_of_the_f5_memory_runs_as_the_review_uid(integrated, root_compose):
    """memory-init creates the F5 database; review-worker (uid 10001) is its only writer afterwards. A root-run
    memory-init leaves a root-owned 0644 file: `sqlite3.OperationalError: attempt to write a readonly database`."""
    writers = {name: s for name, s in {**root_compose["services"], **integrated["services"]}.items()
               if _mounts(s).get("/memory") is False}
    assert set(writers) == {"memory-init", "review-worker"}
    assert writers["memory-init"].get("user") == "10001"  # review-worker's image already runs as uid 10001


def test_review_worker_is_the_only_writer_of_the_f5_memory(integrated, root_compose):
    services = integrated["services"]
    for name, service in services.items():
        mounts = _mounts(service)
        if name == "review-worker":
            assert mounts["/memory"] is False  # read-write
        elif "/memory" in mounts:
            assert mounts["/memory"] is True, name  # everybody else is read-only
    assert _mounts(services["review-reinvestigate"])["/memory"] is True
    for name in ("investigate", "recommend"):
        assert _mounts(root_compose["services"][name])["/memory"] is True, name  # unchanged by this feature
    worker = services["review-worker"]
    assert _env(worker)["MEMORY_SINK"] == "f5"
    assert _env(worker)["F5_MEMORY_DB"] == "/memory/incident-memory-v3.sqlite3"
    assert _env(worker)["REVIEW_SERVICE_URL"] == "http://review:8000"
    command = " ".join(worker["command"])
    assert "--events memory,interpret" in command and "--loop" in command
    assert worker["depends_on"]["memory-init"]["condition"] == "service_completed_successfully"
    assert worker["depends_on"]["review"]["condition"] == "service_healthy"


def test_reinvestigate_service_runs_f2_with_a_long_enough_lease(integrated):
    service = integrated["services"]["review-reinvestigate"]
    env = _env(service)
    assert env["REINVESTIGATOR"] == "f2"
    assert int(env["REINVESTIGATION_LEASE_SECONDS"]) >= 1800
    assert env["OBSERVA_MEMORY_DB"] == "/memory/incident-memory-v3.sqlite3"
    assert env["F5_MEMORY_DB"] == "/memory/incident-memory-v3.sqlite3"
    assert env["LOKI_URL"] == "http://loki:3100" and env["PROMETHEUS_URL"] == "http://prometheus:9090"
    assert "--events reinvestigation" in " ".join(service["entrypoint"] + service.get("command", []))
    assert "../../services/f2-investigation/.env" in _env_files(service)
    # F3 reads GROQ_API_KEY (unset by the entrypoint) or this file, so it must be mounted like `investigate`
    [f3_env] = [v for v in service["volumes"] if isinstance(v, dict) and v["target"] == "/app/services/f3-correlation/correlation_agent/.env"]
    assert f3_env["source"] == "../../services/f3-correlation/correlation_agent/.env" and f3_env["type"] == "bind"
    assert f3_env["read_only"] is True and f3_env["bind"]["create_host_path"] is False
    assert set(service["networks"]) == {"default", "observability"}
    mounts = _mounts(service)
    assert mounts["/reports"] is True and mounts["/runs"] is False and mounts["/memory"] is True
    assert service["depends_on"]["memory-init"]["condition"] == "service_completed_successfully"
    assert service["depends_on"]["review"]["condition"] == "service_healthy"


def test_ingest_service_watches_reports_and_runs(integrated):
    service = integrated["services"]["review-ingest"]
    command = " ".join(service["command"])
    assert "observa_review_service.ingest --loop" in command
    assert "--reports-dir /reports" in command and "--runs-dir /runs" in command
    mounts = _mounts(service)
    assert mounts["/reports"] is True and mounts["/runs"] is False
    assert _env(service)["REVIEW_SERVICE_URL"] == "http://review:8000"
    assert service["depends_on"]["review"]["condition"] == "service_healthy"


def test_integrated_services_keep_secrets_in_env_files(integrated):
    for name, service in integrated["services"].items():
        env = _env(service)
        for secret in ("F5_VIEWER_TOKEN", "SERVICE_TOKEN", "SERVICE_TOKEN_SHA256", "GROQ_API_KEY", "SESSION_SECRET",
                       "LLM_API_KEY"):
            assert secret not in env, (name, secret)
        assert ".env" in _env_files(service), name


def test_agents_image_extends_the_agents_base_and_runs_unprivileged():
    dockerfile = (SERVICE / "docker" / "Dockerfile.agents").read_text(encoding="utf-8")
    assert [l for l in dockerfile.splitlines() if l.startswith("FROM ")] == ["FROM agents_base"]
    for needle in ("libs/f6-hitl", "libs/f7-reports", "apps/review-service", "requirements.lock", "--no-deps", "pip check", "USER "):
        assert needle in dockerfile, needle
    for name in ("GROQ_API_KEY", "SESSION_SECRET", "SERVICE_TOKEN", "reviewers.json"):
        assert name not in dockerfile, name
    ignore = (SERVICE / "docker" / "Dockerfile.agents.dockerignore").read_text(encoding="utf-8")
    for pattern in ("**/.env", "**/reviewers.json", "**/data", "**/*.sqlite3"):
        assert pattern in ignore, pattern


def test_review_image_carries_the_stdlib_only_f5_package():
    dockerfile = (SERVICE / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY services/f5-memory/observa/ services/f5-memory/observa/" in dockerfile
    ignore = (SERVICE / "docker" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
    assert "!services/f5-memory/observa/**/*.py" in ignore


def test_readme_documents_the_integrated_run():
    readme = (SERVICE / "README.md").read_text(encoding="utf-8")
    for must in ("Integrated run (root compose)", "docker compose -f apps/review-service/compose.yaml down",
                 "svc-f5-memory", "F5_VIEWER_TOKEN", "setup-local.ps1", "WARNING", "dummy-app",
                 "networks.telemetry conflicts", "chown -R 10001", "jiter", "smoke test",
                 "docker compose up --build -d review review-worker review-reinvestigate review-ingest reset-control"):
        assert must in readme, must
