"""The outbox worker: approvals to F5 (memory), change requests to the feedback interpreter, and
interpreted requests to F2 for a targeted re-investigation.

    python -m observa_review_service.worker --once            # deliver everything due now, then exit
    python -m observa_review_service.worker --loop [--interval 2]
    python -m observa_review_service.worker --loop --events memory,interpret    # fast events only
    python -m observa_review_service.worker --loop --events reinvestigation     # slow F2/F3/F4 runs only

By default F5 and F2 are local mocks: approved records are written as JSON files (MEMORY_SINK_DIR)
and F2 answers from the fixture bundles (a revised bundle for the incident becomes vN+1 for review;
none fails the revision visibly). MEMORY_SINK=f5 and REINVESTIGATOR=f2 use the real features. The
reinvestigation events get their own relay with REINVESTIGATION_LEASE_SECONDS/_MAX_ATTEMPTS and one
event per claim. In a single process (--events all with REINVESTIGATOR=f2) the relays run one after
another, so a long F2 run does delay approvals and interpretation; deploy two workers instead
(--events memory,interpret and --events reinvestigation), as the integrated compose does. Several
workers may run at once: claims are leased and acknowledgements are fenced.
"""
import argparse
import json
import time
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import Engine, func, select

from observa_hitl.feedback import handle_revision_failed, interpret_handler, reinvestigation_handler
from observa_hitl.interpreter import FakeInterpreter, FeedbackInterpreter
from observa_hitl.outbox import INTERPRET_EVENT, MEMORY_EVENT, REINVESTIGATION_EVENT, Handler, Relay, \
    memory_handler
from observa_hitl.ports import MemorySink, Reinvestigator
from observa_hitl.tables import outbox_events, reinvestigations, review_cycles

from .db import make_engine, upgrade
from .mocks.memory_sink import FileMemorySink
from .mocks.reinvestigator import FixtureReinvestigator
from .seed import FIXTURES
from .settings import Settings

MAX_PASSES_PER_RUN = 20  # --once: one event can enqueue the next (interpret -> re-investigate)
EVENT_NAMES = {"memory": MEMORY_EVENT, "interpret": INTERPRET_EVENT, "reinvestigation": REINVESTIGATION_EVENT}
LEASE_MARGIN_SECONDS = 600


def build_interpreter(settings: Settings) -> FeedbackInterpreter:
    """INTERPRETER=fake (deterministic, the default and what tests use) or groq (needs GROQ_API_KEY)."""
    if settings.INTERPRETER == "groq":
        from observa_hitl.interpreter.groq import GroqInterpreter
        return GroqInterpreter.from_settings(api_key=settings.GROQ_API_KEY or "", base_url=settings.GROQ_BASE_URL,
                                             model=settings.GROQ_MODEL)
    return FakeInterpreter()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _terminal_failure(conn, payload: dict, error: str, *, clock: Callable[[], datetime] = _now) -> None:
    """Close a revision when its delivery permanently fails, in the same transaction as the outbox."""
    request_id = payload.get("request_id")
    state = conn.execute(select(reinvestigations.c.status, review_cycles.c.state).join(
        review_cycles, reinvestigations.c.review_cycle_id == review_cycles.c.review_cycle_id).where(
        reinvestigations.c.request_id == request_id)).one_or_none() if request_id else None
    if state == ("requested", "reinvestigating"):
        handle_revision_failed(conn, request_id, error, clock=clock)


def reconcile_failed_reinvestigations(engine: Engine, *, clock: Callable[[], datetime] = _now) -> int:
    """Repair terminal failures recorded before the terminal callback was installed."""
    count = 0
    with engine.begin() as conn:
        failed = conn.execute(select(outbox_events.c.payload, outbox_events.c.last_error).where(
            outbox_events.c.event_type == REINVESTIGATION_EVENT,
            outbox_events.c.status == "failed")).all()
        for payload, error in failed:
            request_id = json.loads(payload).get("request_id")
            state = conn.execute(select(reinvestigations.c.status, review_cycles.c.state).join(
                review_cycles, reinvestigations.c.review_cycle_id == review_cycles.c.review_cycle_id).where(
                reinvestigations.c.request_id == request_id)).one_or_none() if request_id else None
            if state == ("requested", "reinvestigating"):
                _terminal_failure(conn, {"request_id": request_id}, error or "Re-investigation failed.", clock=clock)
                count += 1
    return count


def _build_memory_sink(settings: Settings) -> MemorySink:
    if settings.MEMORY_SINK == "f5":
        from .adapters.f5_memory import F5MemorySink  # only here: the default path never imports F5
        return F5MemorySink.from_settings(settings)
    return FileMemorySink(settings.MEMORY_SINK_DIR)


def _build_reinvestigator(settings: Settings, engine: Engine, clock: Callable[[], datetime]) -> Reinvestigator:
    if settings.REINVESTIGATOR == "f2":
        # only here: the default path never imports the F2 adapter (its stages import F2/F3/F4 lazily)
        from .adapters.f2_reinvestigator import AgentsPipeline, F2Reinvestigator, f5_recommendation_lookup
        from .adapters.run_bundles import RunBundles
        pipeline = AgentsPipeline(settings.F1_REPORTS_DIR, f4_memory_lookup=f5_recommendation_lookup(
            settings.F5_MEMORY_DB))
        return F2Reinvestigator(engine, RunBundles(settings.F1_REPORTS_DIR, settings.F3_RUNS_DIR), pipeline,
                                max_review_cycles=settings.MAX_REVIEW_CYCLES, clock=clock)
    return FixtureReinvestigator(engine, FIXTURES, max_review_cycles=settings.MAX_REVIEW_CYCLES, clock=clock)


def required_reinvestigation_lease() -> int:
    """A claim must outlast F2's worst case (every agent times out, then is retried) plus F3/F4."""
    from observa_investigation.config import InvestigationConfig
    config = InvestigationConfig()
    return int(2 * config.agent_timeout_s * (config.max_retries + 1) + LEASE_MARGIN_SECONDS)


def check_reinvestigation_lease(settings: Settings) -> None:
    required = required_reinvestigation_lease()
    if settings.REINVESTIGATION_LEASE_SECONDS < required:
        raise ValueError(f"REINVESTIGATION_LEASE_SECONDS={settings.REINVESTIGATION_LEASE_SECONDS} is shorter than "
                         f"a re-investigation can take; it must be at least {required} (2 x F2 agent timeout x "
                         f"attempts + {LEASE_MARGIN_SECONDS}s for F3/F4)")


def parse_events(value: str) -> frozenset[str] | None:
    """`all` (None: every event) or a comma list of memory, interpret, reinvestigation."""
    names = [n.strip() for n in value.split(",") if n.strip()]
    if names == ["all"]:
        return None
    unknown = [n for n in names if n not in EVENT_NAMES]
    if unknown or not names:
        raise ValueError(f"unknown event name(s) {', '.join(unknown) or repr(value)}; valid: "
                         f"all, or a comma list of {', '.join(EVENT_NAMES)}")
    return frozenset(EVENT_NAMES[n] for n in names)


def build_handlers(settings: Settings, engine: Engine, *, memory_sink: MemorySink | None = None,
                   interpreter: FeedbackInterpreter | None = None, reinvestigator: Reinvestigator | None = None,
                   clock: Callable[[], datetime] = _now, events: frozenset[str] | None = None) -> dict[str, Handler]:
    """Handlers for the selected events only (None = all): a worker never builds an adapter it does not run
    (the reinvestigation worker has no Groq key and a read-only /memory)."""
    selected = set(EVENT_NAMES.values()) if events is None else set(events)
    handlers: dict[str, Handler] = {}
    if MEMORY_EVENT in selected:
        handlers[MEMORY_EVENT] = memory_handler(memory_sink or _build_memory_sink(settings))
    if INTERPRET_EVENT in selected:
        handlers[INTERPRET_EVENT] = interpret_handler(engine, interpreter or build_interpreter(settings), clock=clock)
    if REINVESTIGATION_EVENT in selected:
        handlers[REINVESTIGATION_EVENT] = reinvestigation_handler(
            engine, reinvestigator or _build_reinvestigator(settings, engine, clock), clock=clock)
    return handlers


def build_relay(settings: Settings, engine: Engine, *, clock: Callable[[], datetime] = _now, **kw) -> Relay:
    """One relay over every event with the outbox lease (the default fixture setup)."""
    return Relay(engine, build_handlers(settings, engine, clock=clock, **kw), max_attempts=settings.OUTBOX_MAX_ATTEMPTS,
                 lease_seconds=settings.OUTBOX_LEASE_SECONDS, clock=clock,
                 on_terminal_failure=lambda conn, payload, error: _terminal_failure(conn, payload, error, clock=clock))


def build_relays(settings: Settings, engine: Engine, *, events: frozenset[str] | None = None,
                 clock: Callable[[], datetime] = _now, **kw) -> list[Relay]:
    """Relays for the selected events. Reinvestigation gets its own relay with the long lease, except in
    the default `all` + fixture setup, which keeps today's single relay."""
    if events is None and settings.REINVESTIGATOR == "fixture":
        return [build_relay(settings, engine, clock=clock, **kw)]
    selected = set(EVENT_NAMES.values()) if events is None else set(events)
    handlers = build_handlers(settings, engine, clock=clock, events=frozenset(selected), **kw)
    fast = frozenset(selected - {REINVESTIGATION_EVENT})
    relays = []
    if fast:
        relays.append(Relay(engine, handlers, max_attempts=settings.OUTBOX_MAX_ATTEMPTS,
                            lease_seconds=settings.OUTBOX_LEASE_SECONDS, clock=clock, event_types=fast))
    if REINVESTIGATION_EVENT in selected:
        # batch=1: every row of one claim shares a claimed_until, and run_once delivers them in turn,
        # so a second queued run could start near the end of (or after) its lease and be claimed twice.
        relays.append(Relay(engine, handlers, max_attempts=settings.REINVESTIGATION_MAX_ATTEMPTS,
                            lease_seconds=settings.REINVESTIGATION_LEASE_SECONDS, clock=clock,
                            event_types=frozenset({REINVESTIGATION_EVENT}), batch=1,
                            on_terminal_failure=lambda conn, payload, error: _terminal_failure(
                                conn, payload, error, clock=clock)))
    return relays


def _status_line(engine: Engine) -> str:
    with engine.connect() as conn:
        counts = dict(conn.execute(select(outbox_events.c.status, func.count()).group_by(outbox_events.c.status)).all())
    return ", ".join(f"{s} {counts.get(s, 0)}" for s in ("delivered", "pending", "failed"))


def drain(relay: Relay | list[Relay]) -> int:
    """Run passes until nothing is due (bounded), so follow-on events are delivered in the same run."""
    relays = relay if isinstance(relay, list) else [relay]
    total = 0
    for _ in range(MAX_PASSES_PER_RUN):
        processed = sum(r.run_once() for r in relays)
        total += processed
        if not processed:
            break
    return total


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="deliver everything due now and exit")
    mode.add_argument("--loop", action="store_true", help="keep running until interrupted")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between passes in --loop mode")
    ap.add_argument("--database-url", default=None)
    ap.add_argument("--memory-dir", default=None, help="where the F5 mock writes approved records")
    ap.add_argument("--events", default="all",
                    help=f"all (default), or a comma list of {', '.join(EVENT_NAMES)}")
    args = ap.parse_args(argv)
    try:
        events = parse_events(args.events)
    except ValueError as exc:
        ap.error(str(exc))
    overrides = {k: v for k, v in (("DATABASE_URL", args.database_url), ("MEMORY_SINK_DIR", args.memory_dir)) if v}
    settings = Settings(**overrides)
    separate_reinvestigation = (events is None and settings.REINVESTIGATOR != "fixture") or \
        (events is not None and REINVESTIGATION_EVENT in events)
    if separate_reinvestigation:
        try:
            check_reinvestigation_lease(settings)
        except ValueError as exc:
            ap.error(str(exc))
    upgrade(settings.DATABASE_URL)
    engine = make_engine(settings.DATABASE_URL)
    relays = build_relays(settings, engine, events=events)
    try:
        repaired = reconcile_failed_reinvestigations(engine)
        if repaired:
            print(f"Reconciled {repaired} failed re-investigation(s).", flush=True)
        while True:
            processed = drain(relays)
            if args.once or processed:
                print(f"processed {processed}; outbox: {_status_line(engine)}", flush=True)
            if args.once:
                return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
