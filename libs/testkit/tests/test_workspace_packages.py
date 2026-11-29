"""Every OBSERVA package installs with `pip install -e` and imports with no PYTHONPATH.

Phase 1 of the monorepo plan adds packaging to the folders that had none (F1, F3, F4 and the three
F2 signal agents). These tests pin that, so a folder move cannot silently fall back to PYTHONPATH.
"""
import json
import os
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

from observa_testkit import repo_root

# distribution, import name, folder (relative to the repo root) that must hold the imported module,
# local OBSERVA distributions it must declare.
PACKAGES = [
    ("observa-alerts", "observa_alerts", "services/f1-alerts/observa_alerts", set()),
    ("observa-logs-agent", "logs_agent", "services/f2-investigation/agents/logs-agent/logs_agent", {"observa-alerts"}),
    ("observa-metrics-agent", "metrics_agent", "services/f2-investigation/agents/metrics-agent/metrics_agent", {"observa-alerts"}),
    ("observa-traces-agent", "traces_agent", "services/f2-investigation/agents/traces-agent/traces_agent", {"observa-alerts"}),
    ("observa-correlation", "correlation_agent", "services/f3-correlation/correlation_agent",
     {"observa-alerts", "observa-investigation", "observa-incident-memory"}),
    ("observa-recommendations", "recommendation_agent", "services/f4-recommendations/recommendation_agent",
     {"observa-alerts", "observa-incident-memory"}),
]
IDS = [p[0] for p in PACKAGES]


def _requirement_names(dist):
    return {r.split(";")[0].split("==")[0].split(">=")[0].split("<")[0].split("[")[0].strip().lower()
            for r in (dist.requires or [])}


@pytest.mark.parametrize(("dist_name", "module", "folder", "local_deps"), PACKAGES, ids=IDS)
def test_installed_editable_from_this_repo(dist_name, module, folder, local_deps):
    dist = metadata.distribution(dist_name)
    direct_url = json.loads(dist.read_text("direct_url.json"))
    assert direct_url.get("dir_info", {}).get("editable") is True
    source = Path(unquote(urlparse(direct_url["url"]).path).lstrip("/")).resolve()
    assert source.is_relative_to(repo_root())


@pytest.mark.parametrize(("dist_name", "module", "folder", "local_deps"), PACKAGES, ids=IDS)
def test_declares_its_local_dependencies(dist_name, module, folder, local_deps):
    assert local_deps <= _requirement_names(metadata.distribution(dist_name))


@pytest.mark.parametrize(("dist_name", "module", "folder", "local_deps"), PACKAGES, ids=IDS)
def test_imports_without_pythonpath_from_outside_the_repo(dist_name, module, folder, local_deps):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    with tempfile.TemporaryDirectory() as outside:
        done = subprocess.run([sys.executable, "-c", f"import {module}; print({module}.__file__)"],
                              cwd=outside, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert Path(done.stdout.strip()).resolve().is_relative_to(repo_root() / folder)


def test_installed_requirements_are_consistent():
    done = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr
