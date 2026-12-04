"""Read-only opening report preview; never enters F7 versions, F6 review or F5 memory."""
from pathlib import Path

from observa_reports.assemble import assemble

from ..adapters.run_bundles import RunBundles
from .progress import INCIDENT_ID


def initial_content(reports_dir: Path, runs_dir: Path, incident_id: str):
    if not INCIDENT_ID.fullmatch(incident_id):
        return None
    bundles = RunBundles(reports_dir, runs_dir)
    candidates = []
    for folder in bundles.folders():
        if folder.name != incident_id and not folder.name.startswith(incident_id + "-"):
            continue
        try:
            inputs = bundles.initial_ready(folder)
            if inputs is not None:
                content = assemble(inputs)
                candidates.append((folder.joinpath("f4", "output.initial.json").stat().st_mtime_ns, content))
        except (OSError, ValueError):
            continue  # A worker may still be publishing this run.
    return max(candidates, key=lambda item: item[0])[1] if candidates else None
