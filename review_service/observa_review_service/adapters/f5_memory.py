"""F5 (Incident Knowledge Memory) behind F6's MemorySink port.

Only imported when MEMORY_SINK=f5, so the default install never needs observa.f5_memory.
F5 re-reads the decision and the report version from this service with a viewer-only token.
"""
from observa.f5_memory.f6_handoff import HttpReviewServiceClient, IncidentMemorySink
from observa.f5_memory.validation import MemoryOperationError
from observa_hitl.outbox import PermanentFailure
from observa_hitl.ports import ApprovedReportHandoff

from ..settings import Settings


class F5MemorySink:
    def __init__(self, sink: IncidentMemorySink):
        self._sink = sink

    @classmethod
    def from_settings(cls, settings: Settings) -> "F5MemorySink":
        client = HttpReviewServiceClient(settings.REVIEW_SERVICE_URL, settings.F5_VIEWER_TOKEN, 10.0)
        return cls(IncidentMemorySink.connect(settings.F5_MEMORY_DB, client))

    def store(self, handoff: ApprovedReportHandoff) -> None:
        try:
            self._sink.store(handoff)
        except MemoryOperationError as exc:
            if exc.retryable:
                raise  # the outbox backs off and retries
            raise PermanentFailure(f"{exc.code}: {exc}") from exc
