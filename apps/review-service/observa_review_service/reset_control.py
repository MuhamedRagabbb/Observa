"""Local demo reset controller. Never publish this service's port.

The Docker socket is confined to this service. Its API accepts one fixed operation,
requires the internal service token, and only acts on its own Compose project.
"""
from __future__ import annotations

import http.client
import json
import os
import secrets
import shutil
import socket
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Header, HTTPException

SOCKET = "/var/run/docker.sock"
DATA_DIRS = (
    "/reset/alert-state", "/reset/review-data", "/reset/postgres-data",
    "/reset/prometheus-data", "/reset/loki-data", "/reset/reports",
    "/reset/runs", "/reset/memory", "/reset/ground-truth",
)
START_ORDER = (
    "postgres", "loki", "prometheus", "jaeger", "collector", "db-migrate", "memory-init",
    "gateway", "inventory", "orders", "payments", "grafana",
    "fault-injector", "telemetry-health", "traffic-generator", "review",
    "alerts", "investigate", "recommend", "review-worker",
    "review-reinvestigate", "review-ingest",
)


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("localhost", timeout=60)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


def docker(method: str, path: str, *, expected=(200, 204, 304)):
    conn = UnixHTTPConnection()
    try:
        conn.request(method, path)
        response = conn.getresponse()
        body = response.read()
        if response.status not in expected:
            raise RuntimeError(f"Docker {method} {path}: HTTP {response.status}: {body[:300]!r}")
        return json.loads(body) if body else None
    finally:
        conn.close()


def compose_project():
    """Read this container's Compose project from its Docker label."""
    container = docker("GET", f"/containers/{quote(socket.gethostname(), safe='')}/json")
    labels = container.get("Config", {}).get("Labels") or {}
    if labels.get("com.docker.compose.service") != "reset-control":
        raise RuntimeError("Cannot identify the reset-control container")
    project = labels.get("com.docker.compose.project")
    if not project:
        raise RuntimeError("Reset-control container has no Compose project label")
    return project


def project_containers():
    filters = json.dumps({"label": [f"com.docker.compose.project={compose_project()}"]})
    rows = docker("GET", "/containers/json?" + urlencode({"all": "1", "filters": filters}))
    result = {}
    unexpected = set()
    for row in rows:
        labels = row.get("Labels", {})
        service = labels.get("com.docker.compose.service")
        if service not in START_ORDER and service != "reset-control":
            unexpected.add(service or "<unlabelled>")
        if service in START_ORDER:
            if service in result:
                raise RuntimeError(f"Multiple containers for {service}; reset aborted")
            result[service] = row["Id"]
    if unexpected:
        raise RuntimeError(f"Unknown OBSERVA services; reset aborted: {sorted(unexpected)}")
    if "review" not in result or "alerts" not in result:
        raise RuntimeError("Required OBSERVA containers are missing; reset aborted")
    return result


def clear_directory(path: Path):
    if not path.is_dir() or path.is_symlink():
        raise RuntimeError(f"Reset mount missing or unsafe: {path}")
    for child in path.iterdir():
        if child.name == ".gitkeep":
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def inspect(container_id: str):
    return docker("GET", f"/containers/{quote(container_id)}/json")


def wait_for(container_id: str, *, success: str, timeout: int = 120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = inspect(container_id)["State"]
        if success == "exited" and state.get("Status") == "exited":
            if state.get("ExitCode") == 0:
                return
            raise RuntimeError(f"Container exited with code {state.get('ExitCode')}")
        if success == "healthy" and state.get("Health", {}).get("Status") == "healthy":
            return
        time.sleep(2)
    raise RuntimeError(f"Timed out waiting for container {success}")


state = {"phase": "idle", "error": None}
lock = threading.Lock()


def _phase(value: str, error: str | None = None):
    with lock:
        state.update(phase=value, error=error)


def perform_reset():
    stopped = {}
    try:
        # Let the originating review request deliver the progress page first.
        time.sleep(2)
        containers = project_containers()
        for directory in DATA_DIRS:
            path = Path(directory)
            if not path.is_dir() or path.is_symlink():
                raise RuntimeError(f"Reset mount missing or unsafe: {path}")
        _phase("stopping")
        for service in reversed(START_ORDER):
            if service in containers:
                cid = containers[service]
                was_running = inspect(cid)["State"].get("Running", False)
                stopped[service] = was_running
                if was_running:
                    docker("POST", f"/containers/{quote(cid)}/stop?t=15")
        _phase("clearing")
        for directory in DATA_DIRS:
            clear_directory(Path(directory))
        _phase("starting")
        for service in START_ORDER:
            if service not in containers or (not stopped.get(service) and service not in {"db-migrate", "memory-init"}):
                continue
            cid = containers[service]
            docker("POST", f"/containers/{quote(cid)}/start", expected=(204, 304))
            if service == "postgres":
                wait_for(cid, success="healthy")
            elif service in {"db-migrate", "memory-init"}:
                wait_for(cid, success="exited")
            elif service == "review":
                wait_for(cid, success="healthy")
        _phase("complete")
    except Exception as exc:
        # A failed reset must not leave manually stopped demo services down.
        _phase("failed", str(exc))
        for service in START_ORDER:
            if stopped.get(service):
                try:
                    cid = containers[service]
                    if not inspect(cid)["State"].get("Running", False):
                        docker("POST", f"/containers/{quote(cid)}/start", expected=(204, 304))
                except Exception:
                    pass


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def authorize(token: str | None):
    expected = os.environ.get("SERVICE_TOKEN")
    if not expected or not token or not secrets.compare_digest(token, expected):
        raise HTTPException(403, "Not authorized")


@app.post("/reset", status_code=202)
def reset(x_reset_service_token: str | None = Header(None)):
    authorize(x_reset_service_token)
    with lock:
        if state["phase"] in {"stopping", "clearing", "starting", "queued"}:
            raise HTTPException(409, "Reset already in progress")
        state.update(phase="queued", error=None)
    threading.Thread(target=perform_reset, daemon=True).start()
    return {"phase": "queued"}


@app.get("/status")
def status(x_reset_service_token: str | None = Header(None)):
    authorize(x_reset_service_token)
    with lock:
        return dict(state)
