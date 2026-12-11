"""Scoped telemetry can answer a concrete pool-capacity question without model citations."""
from observa_investigation.agents.base import AgentTask
from observa_investigation.agents.follow_up import answer_questions
from observa_investigation.contracts import EvidenceLink


class PoolSample:
    def lookup(self, signal, task, question):
        return [{"id": "live-pool-1", "service": "orders-service", "indicator": "pool_pressure",
                 "claim": "orders-service used 4 of 4 database connections (100% sampled utilization)."}]


class MetricSample:
    def lookup(self, signal, task, question):
        return [{"id": "live-metric-1", "service": "orders-service", "indicator": "http_errors",
                 "claim": "orders-service: peak http_errors was 0.29 in the incident window."},
                {"id": "live-metric-2", "service": "orders-service", "indicator": "latency",
                 "claim": "orders-service: peak latency was 2.4 in the incident window."},
                {"id": "live-metric-3", "service": "api-gateway", "indicator": "latency",
                 "claim": "api-gateway: peak latency was 1.2 in the incident window."}]


class EventSample:
    def lookup(self, signal, task, question):
        return [{"id": "live-log-1", "service": "orders-service", "indicator": "order_persistence_failed",
                 "claim": "orders-service recorded 12 order_persistence_failed events."},
                {"id": "live-log-2", "service": "api-gateway", "indicator": "order_persistence_failed",
                 "claim": "api-gateway recorded 2 order_persistence_failed events."}]


def link(iid, sid, row_id, support):
    return EvidenceLink(evidence_id=f"{iid}/{sid}/metrics#{row_id}", relation="supports",
                        reference_valid=True, relevance_status="relevant", support_status=support)


def result_for(question):
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=[question], follow_up=True)
    return answer_questions("metrics", task, [], lambda row: row["claim"], link, "rule",
                            llm=None, client_error=RuntimeError, live=PoolSample())


def test_pool_capacity_sample_answers_exact_question_without_model():
    result = result_for("Active and maximum database pool connections for orders-service")
    assert result.status == "completed"
    assert len(result.findings) == 1
    assert result.findings[0].indicator == "pool_pressure"
    assert "4 of 4" in result.answers[0].answer
    assert result.answers[0].evidence_ids == ["INC-pool/r1/metrics#live-pool-1"]
    assert result.missing_evidence == []


def test_pool_sample_does_not_answer_an_unrelated_question():
    result = result_for("Explain payment provider failures for payments-service")
    assert result.status == "partial"
    assert not result.findings and not result.answers[0].evidence_ids


def test_ratio_does_not_replace_requested_active_and_maximum_counts():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=[
                         "Verify active and maximum database pool connections for orders-service"], follow_up=True)
    retained = [{"id": "M6", "service": "orders-service", "rule": "pool_pressure",
                 "claim": "orders-service breached pool_pressure with trigger value 1.0"}]
    result = answer_questions("metrics", task, retained, lambda row: row["claim"], link, "rule",
                              llm=None, client_error=RuntimeError, live=PoolSample())
    assert result.status == "completed"
    assert result.answers[0].evidence_ids == ["INC-pool/r1/metrics#live-pool-1"]
    assert "4 of 4" in result.answers[0].answer


def test_ratio_alone_leaves_active_and_maximum_counts_missing():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=[
                         "Verify active and maximum database pool connections for orders-service"], follow_up=True)
    retained = [{"id": "M6", "service": "orders-service", "rule": "pool_pressure",
                 "claim": "orders-service breached pool_pressure with trigger value 1.0"}]
    result = answer_questions("metrics", task, retained, lambda row: row["claim"], link, "rule",
                              llm=None, client_error=RuntimeError)
    assert result.status == "partial"
    assert not result.answers[0].evidence_ids


def test_named_event_selects_only_matching_service_without_model():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=["Find order persistence failed for orders-service"], follow_up=True)
    result = answer_questions("logs", task, [], lambda row: row["claim"], link, "event",
                              llm=None, client_error=RuntimeError, live=EventSample())
    assert result.status == "completed"
    assert [f.service for f in result.findings] == ["orders-service"]
    assert result.answers[0].evidence_ids == ["INC-pool/r1/metrics#live-log-1"]


def test_ambiguous_event_question_does_not_select_nearby_row():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=["Why did orders-service fail?"], follow_up=True)
    result = answer_questions("logs", task, [], lambda row: row["claim"], link, "event",
                              llm=None, client_error=RuntimeError, live=EventSample())
    assert result.status == "partial"
    assert not result.findings


def test_explicit_service_log_request_selects_only_that_service():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=[
                         "log records from orders-service: Opening investigation: no log records in the retained sample"],
                     follow_up=True)
    result = answer_questions("logs", task, [], lambda row: row["claim"], link, "event",
                              llm=None, client_error=RuntimeError, live=EventSample())
    assert result.status == "completed"
    assert [f.service for f in result.findings] == ["orders-service"]
    assert result.answers[0].evidence_ids == ["INC-pool/r1/metrics#live-log-1"]


def test_generic_metrics_recheck_uses_scoped_observations_without_model():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=[
                         "reinvestigate metrics: can you recheck the metrics agent for more evidence?",
                         "metric observations for the incident: Opening investigation: no metric evidence in this snapshot",
                         "metric observations from orders-service: Opening investigation: no metric observations"],
                     follow_up=True)
    result = answer_questions("metrics", task, [], lambda row: row["claim"], link, "rule",
                              llm=None, client_error=RuntimeError, live=MetricSample())
    assert result.status == "completed"
    assert len(result.findings) == 3
    assert [len(answer.evidence_ids) for answer in result.answers] == [3, 3, 2]
    assert result.missing_evidence == []


def test_generic_metrics_recheck_remains_missing_without_observations():
    task = AgentTask(incident={"id": "INC-pool", "snapshot_id": "r1"}, snapshot_id="r1",
                     run_id="RUN-1", objectives=["reinvestigate metrics: recheck the metrics agent"], follow_up=True)
    result = answer_questions("metrics", task, [], lambda row: row["claim"], link, "rule",
                              llm=None, client_error=RuntimeError)
    assert result.status == "partial"
    assert not result.findings and not result.answers[0].evidence_ids
