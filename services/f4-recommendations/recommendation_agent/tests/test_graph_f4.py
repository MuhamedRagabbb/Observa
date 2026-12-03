"""Tests for the F4 LangChain tool-calling graph path."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import unittest
from unittest.mock import patch

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from recommendation_agent import CatalogEvidenceResolver, EvidenceRef, recommend_with_state
from recommendation_agent.agent.contracts import ApprovedKnowledge, MemorySearchResult, build_correlation_context
from recommendation_agent.agent.graph import SYSTEM_PROMPT_F4, _memory_payload, generate_options


def _ts(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 25, hour, minute, 0, tzinfo=timezone.utc)


def _ref(eid: str, signal: str, service: str, hour: int = 10) -> EvidenceRef:
    return EvidenceRef(
        evidence_id=eid,
        signal_type=signal,
        service=service,
        source_record_ref=f"/reports/{eid}",
        query_ref=eid,
        start_time=_ts(hour, 1),
        end_time=_ts(hour, 5),
        availability_status="available",
    )


def _link(eid: str) -> dict[str, Any]:
    return {
        "evidence_id": eid,
        "relation": "supports",
        "reference_valid": True,
        "relevance_status": "relevant",
        "support_status": "supported",
    }


class _FakeToolChatModel(BaseChatModel):
    """Minimal chat model stub supporting bind_tools for create_agent tests."""

    responses: list[AIMessage]
    model_name: str = "fake-groq-model"
    call_index: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake-tool-chat"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_FakeToolChatModel":
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        idx = min(self.call_index, len(self.responses) - 1)
        self.call_index += 1
        return ChatResult(generations=[ChatGeneration(message=self.responses[idx])])


class _FakeClient:
    def __init__(self, chat: BaseChatModel) -> None:
        self._chat = chat


class GraphPathTests(unittest.TestCase):
    def test_historical_memory_is_bounded_for_model_input(self):
        item = ApprovedKnowledge(
            knowledge_id="K-1", source_incident_id="INC-old", approved_report_id="RPT-old",
            approved_version=1, approval_decision_id="DEC-old", approved_at=_ts(10),
            reviewed_assessment="A" * 20000, verified_root_cause="B" * 20000,
            findings=[{"private_detail": "C" * 20000}],
            accepted_recommendations=[{"action": "D" * 20000}],
        )
        payload = _memory_payload(MemorySearchResult(status="ok", items=[item] * 10))
        self.assertEqual(len(payload["items"]), 1)
        self.assertLess(len(str(payload)), 4000)
        self.assertNotIn("private_detail", str(payload))
        self.assertEqual(payload["items"][0]["knowledge_id"], "K-1")

    def test_inconclusive_f3_discards_remediation_from_published_result(self):
        eid = "INC-inc/r1/logs#timeout"
        corr = {
            "incident_id": "INC-inc",
            "run_id": "RUN-inc",
            "root_cause_candidates": [],
            "leading_candidate_id": None,
            "missing_evidence": [
                {
                    "required": "DB pool metrics for payments-service",
                    "reason": "Pool saturation unverified",
                    "requested_from": "metrics",
                    "status": "unavailable",
                }
            ],
            "status": "inconclusive",
            "follow_up_requests": [],
        }
        fake_chat = _FakeToolChatModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_1",
                            "name": "SubmitRecommendations",
                            "args": {
                                "options": [
                                    {
                                        "action": "Restart payments-service",
                                        "action_type": "remediation",
                                        "target_service": "payments-service",
                                        "candidate_id": None,
                                        "expected_impact": "Clears transient hang",
                                        "risk_or_caveat": "Brief downtime",
                                        "urgency": "high",
                                        "risk_level": "medium",
                                        "cited_evidence_ids": [eid],
                                        "rationale": "Guessed fix",
                                        "historical_reference_ids": [],
                                    },
                                    {
                                        "action": "Collect DB pool metrics for payments-service",
                                        "action_type": "investigation",
                                        "target_service": "payments-service",
                                        "candidate_id": None,
                                        "expected_impact": "Confirms pool saturation",
                                        "risk_or_caveat": None,
                                        "urgency": "medium",
                                        "risk_level": "low",
                                        "cited_evidence_ids": [],
                                        "rationale": "Missing evidence gap",
                                        "historical_reference_ids": [],
                                    },
                                ]
                            },
                        }
                    ],
                )
            ]
        )

        with patch("recommendation_agent.agent.pipeline.LLMClient.from_env", return_value=_FakeClient(fake_chat)):
            result, _ = recommend_with_state(
                corr,
                resolver=CatalogEvidenceResolver([_ref(eid, "logs", "payments-service")]),
                use_llm=True,
            )

        self.assertFalse(
            any(opt.action_type == "remediation" for opt in result.recommendation_options)
        )
        self.assertTrue(
            any(opt.action_type == "investigation" for opt in result.recommendation_options)
        )

    def test_conclusive_f3_submits_remediation_validated_and_ranked(self):
        eids = ["INC-db/r1/logs#db_pool_timeout", "INC-db/r1/metrics#pool_pressure"]
        refs = [_ref(eid, eid.split("/")[2].split("#")[0], "orders-service") for eid in eids]
        corr = {
            "incident_id": "INC-db",
            "run_id": "RUN-db",
            "root_cause_candidates": [
                {
                    "candidate_id": "CAUSE-db",
                    "description": "orders-service: Database connection pool exhausted",
                    "evidence_links": [_link(eid) for eid in eids],
                    "uncertainty": None,
                }
            ],
            "leading_candidate_id": "CAUSE-db",
            "missing_evidence": [],
            "status": "completed",
            "follow_up_requests": [],
        }
        fake_chat = _FakeToolChatModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_1",
                            "name": "SubmitRecommendations",
                            "args": {
                                "options": [
                                    {
                                        "action": "Increase DB connection pool max size for orders-service",
                                        "action_type": "remediation",
                                        "target_service": "orders-service",
                                        "candidate_id": "CAUSE-db",
                                        "expected_impact": "Relieves connection pool exhaustion",
                                        "risk_or_caveat": "Monitor DB CPU",
                                        "urgency": "high",
                                        "risk_level": "low",
                                        "cited_evidence_ids": eids,
                                        "rationale": "Pool exhaustion directly supported by F3 logs and metrics",
                                        "historical_reference_ids": [],
                                    },
                                    {
                                        "action": "Verify orders-service pool wait time returns to baseline",
                                        "action_type": "verification",
                                        "target_service": "orders-service",
                                        "candidate_id": "CAUSE-db",
                                        "expected_impact": "Confirms remediation effectiveness",
                                        "risk_or_caveat": None,
                                        "urgency": "medium",
                                        "risk_level": "low",
                                        "cited_evidence_ids": eids,
                                        "rationale": "Post-change verification",
                                        "historical_reference_ids": [],
                                    },
                                ]
                            },
                        }
                    ],
                )
            ]
        )

        with patch("recommendation_agent.agent.pipeline.LLMClient.from_env", return_value=_FakeClient(fake_chat)):
            result, _ = recommend_with_state(
                corr,
                resolver=CatalogEvidenceResolver(refs),
                use_llm=True,
            )

        self.assertEqual(result.status, "completed")
        remediations = [o for o in result.recommendation_options if o.action_type == "remediation"]
        self.assertEqual(len(remediations), 1)
        self.assertEqual(remediations[0].validation, "supported")
        self.assertTrue(result.ranked_recommendation_ids)
        self.assertEqual(result.top_recommendation_id, remediations[0].recommendation_id)

    def test_missing_submission_raises_clear_failure(self):
        corr = {
            "incident_id": "INC-fail",
            "run_id": "RUN-fail",
            "root_cause_candidates": [],
            "leading_candidate_id": None,
            "missing_evidence": [],
            "status": "inconclusive",
            "follow_up_requests": [],
        }
        context = build_correlation_context(corr)
        fake_chat = _FakeToolChatModel(
            responses=[AIMessage(content="I cannot call tools right now.")]
        )

        with self.assertRaisesRegex(RuntimeError, "did not submit recommendations"):
            generate_options(context, MemorySearchResult(status="ok"), model=fake_chat)

    def test_live_prompt_has_no_json_output_instruction(self):
        self.assertNotIn("json", SYSTEM_PROMPT_F4.lower())
        self.assertIn("SubmitRecommendations", SYSTEM_PROMPT_F4)
        self.assertIn("inconclusive", SYSTEM_PROMPT_F4)


if __name__ == "__main__":
    unittest.main()
