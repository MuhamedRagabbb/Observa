"""Scoped telemetry can answer a concrete pool-capacity question without model citations."""
from observa_investigation.agents.base import AgentTask
from observa_investigation.agents.follow_up import answer_questions
from observa_investigation.contracts import EvidenceLink


class PoolSample:
    def lookup(self, signal, task, question):
        return [{"id": "live-pool-1", "service": "orders-service", "indicator": "pool_pressure",
                 "claim": "orders-service used 4 of 4 database connections (100% sampled utilization)."}]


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
