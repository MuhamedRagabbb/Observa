"""Ingest watcher: posts one final ReportInputs bundle per incident after F1 resolves.

    python -m observa_review_service.ingest --once | --loop [--interval 5] --reports-dir DIR --runs-dir DIR

State per run is <runs>/<folder>/f6/ingested.json: {"digest", "outcome": "posted" | "rejected", "status"}.
2xx records "posted"; 4xx records "rejected" (the same content is not sent again); 5xx and outages leave no
state, so the next pass retries.
"""
import argparse
import hashlib
import json
import logging
import time
from pathlib import Path

import httpx

from .adapters.run_bundles import RunBundles
from .settings import Settings
from observa_reports.assemble import assemble
from observa_reports.content import digest as report_digest

log = logging.getLogger("observa.ingest")
# Configuration or load problems, not a verdict on the content: never recorded, always retried.
RETRYABLE_4XX = frozenset({401, 403, 408, 425, 429})


def make_client(base_url: str) -> httpx.Client:
    return httpx.Client(base_url=base_url, timeout=30)


def _state_path(folder: Path) -> Path:
    return folder / "f6" / "ingested.json"


def _recorded_state(folder: Path) -> dict:
    try:
        return json.loads(_state_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _record(folder: Path, digest: str, outcome: str, status: int) -> None:
    path = _state_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"digest": digest, "outcome": outcome, "status": status}), encoding="utf-8")
    tmp.replace(path)


def ingest_once(bundles: RunBundles, client: httpx.Client, token: str) -> int:
    """One pass over all run folders; returns how many POSTs were made."""
    posts = 0
    for folder in bundles.folders():
        try:
            inputs = bundles.final_ready(folder)
            if inputs is None:
                continue
            services = inputs.incident.affected_services
            if services and all(service.startswith("observability:") for service in services):
                continue  # Monitoring health belongs in F1, not the application review queue.
            body = json.dumps(inputs.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
            # Include assembled content in the digest for safe retries before the first publish.
            digest = hashlib.sha256(body.encode() + report_digest(assemble(inputs)).encode()).hexdigest()
            previous = _recorded_state(folder)
            if previous.get("outcome") == "posted" or previous.get("digest") == digest:
                # Final content is immutable once handed to human review. A later change needs
                # an explicit reviewer request, never another automatic upstream version.
                continue
            response = client.post("/internal/v1/reports", content=body,
                                   headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            log.warning("review service unreachable for %s: %s; retrying next pass", folder.name, exc)
            continue
        except Exception as exc:  # unreadable or half-written output: try again next pass
            log.warning("skipping %s: %s", folder.name, exc)
            continue
        posts += 1
        code = response.status_code
        try:
            if response.is_success:
                _record(folder, digest, "posted", code)
            elif code in RETRYABLE_4XX:
                if code in (401, 403):
                    log.error("review service refused the service token for %s (%s); check SERVICE_TOKEN "
                              "and SERVICE_TOKEN_SHA256; retrying next pass", folder.name, code)
                else:
                    log.warning("review service answered %s for %s; retrying next pass", code, folder.name)
            elif 400 <= code < 500:
                log.error("review service rejected %s with %s: %s", folder.name, code, response.text[:500])
                _record(folder, digest, "rejected", code)
            else:
                log.warning("review service answered %s for %s; retrying next pass", code, folder.name)
        except OSError as exc:  # state not saved: the next pass re-posts, which the service treats as idempotent
            log.error("could not write ingest state for %s: %s", folder.name, exc)
    return posts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--loop", action="store_true")
    parser.add_argument("--interval", type=float, default=None, help="seconds between passes (default INGEST_INTERVAL_SECONDS)")
    parser.add_argument("--reports-dir", type=Path, required=True)
    parser.add_argument("--runs-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    settings = Settings()
    if not settings.SERVICE_TOKEN:
        parser.error("SERVICE_TOKEN is required")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    bundles = RunBundles(args.reports_dir, args.runs_dir)
    interval = args.interval if args.interval is not None else settings.INGEST_INTERVAL_SECONDS
    with make_client(settings.REVIEW_SERVICE_URL) as client:
        while True:
            posted = ingest_once(bundles, client, settings.SERVICE_TOKEN)
            if posted:
                log.info("posted %d run(s)", posted)
            if args.once:
                return 0
            time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
