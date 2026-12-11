"""A provider retry resumes F3 from its last completed turn instead of resending earlier turns."""
from observa_testkit import repo_root
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from correlation_agent import correlate

FIXTURE = repo_root() / "services" / "f2-investigation" / "fixtures" / "investigation_result_completed.json"
FINDING = "INC-5ea3c95c57204f69b5c9:logs:F1"
INSPECT = ("InspectFinding", {"finding_id": FINDING})
REQUEST = ("RequestEvidence", {"requests": [
    {"signal": "logs", "required": "HTTP 503 in payments-service", "reason": "Confirm the failure."}],
    "candidates": []})
FAIL = "fail"


class Scripted(BaseChatModel):
    """Plays one step per model call and records the conversation each call received."""
    steps: list
    _calls: list = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        self._calls.append([m for m in messages if not isinstance(m, SystemMessage)])
        step = self.steps[len(self._calls) - 1]
        if step == FAIL:
            raise RuntimeError("HTTP 429: tokens per day")
        name, args = step
        message = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{len(self._calls)}"}])
        return ChatResult(generations=[ChatGeneration(message=message)])


def conversation(messages):
    return [(m.type, m.content, [c["name"] for c in getattr(m, "tool_calls", [])]) for m in messages]


class TurnResumeTests(unittest.TestCase):
    def setUp(self):
        self.investigation = json.loads(FIXTURE.read_bytes())
        self.tmp = tempfile.TemporaryDirectory()
        self.transcript = Path(self.tmp.name) / "r1.initial.0.transcript.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, model, investigation=None):
        with patch("correlation_agent.agent.graph.groq_model", return_value=model):
            return correlate(investigation or self.investigation, transcript=self.transcript)

    def test_retry_resends_only_the_failed_turn(self):
        first = Scripted(steps=[INSPECT, FAIL])
        with self.assertRaisesRegex(RuntimeError, "429"):
            self.run_with(first)
        retry = Scripted(steps=[REQUEST])
        result = self.run_with(retry)
        self.assertEqual(result.agent_status, "needs_more_analysis")
        self.assertEqual(len(retry._calls), 1, "the completed InspectFinding turn must not be sent again")
        # The retry continues the exact conversation the failed call was given.
        self.assertEqual(conversation(retry._calls[0]), conversation(first._calls[1]))

    def test_saved_turns_for_other_inputs_are_not_reused(self):
        with self.assertRaisesRegex(RuntimeError, "429"):
            self.run_with(Scripted(steps=[INSPECT, FAIL]))
        changed = json.loads(FIXTURE.read_bytes())
        changed["logs_output"]["findings"][0]["claim"] += " (re-analysed)"
        retry = Scripted(steps=[REQUEST])
        self.run_with(retry, changed)
        self.assertEqual([m.type for m in retry._calls[0]], ["human"], "a stale transcript must start over")

    def test_worker_retry_resumes_the_interrupted_correlation(self):
        from observa_alerts.config import settings
        from observa_alerts.demo import snapshot
        from observa_alerts.engine import Engine
        from observa_alerts.report import export
        from observa_investigation.agents.logs import LogsSignalAgent
        from observa_investigation.agents.metrics import MetricsSignalAgent
        from observa_investigation.agents.traces import TracesSignalAgent
        from observa_investigation.orchestrator import Orchestrator
        from correlation_agent.docker import run

        root = Path(self.tmp.name)
        config = settings()
        engine = Engine(root / "data", config)
        try:
            for t in (1000, 1010, 1020):
                incidents = engine.tick(snapshot(config, t, "payments"))
            doc, = export(incidents, root / "reports")
        finally:
            engine.close()
        orch = Orchestrator({name: cls(root / "reports", use_llm=False) for name, cls in (
            ("logs", LogsSignalAgent), ("metrics", MetricsSignalAgent), ("traces", TracesSignalAgent))})
        args = (root / "reports", doc["id"], root / "runs", doc["snapshot_id"])
        first, retry = Scripted(steps=[INSPECT, FAIL]), Scripted(steps=[REQUEST, REQUEST])
        with patch.object(run, "make_orchestrator", return_value=orch), patch.dict(
                "os.environ", OBSERVA_MEMORY_DB=str(root / "memory.sqlite3")):
            with patch("correlation_agent.agent.graph.groq_model", return_value=first):
                with self.assertRaisesRegex(RuntimeError, "429"):
                    run.process_incident(*args)
            with patch("correlation_agent.agent.graph.groq_model", return_value=retry):
                run.process_incident(*args)
        self.assertEqual(conversation(retry._calls[0]), conversation(first._calls[1]))

    def test_saved_turns_count_toward_the_five_turn_limit(self):
        with self.assertRaisesRegex(RuntimeError, "429"):
            self.run_with(Scripted(steps=[INSPECT, INSPECT, INSPECT, INSPECT, FAIL]))
        retry = Scripted(steps=[INSPECT, INSPECT, REQUEST])
        with self.assertRaisesRegex(RuntimeError, "five turns"):
            self.run_with(retry)
        self.assertEqual(len(retry._calls), 1, "only the fifth turn remains after four saved turns")


if __name__ == "__main__":
    unittest.main()
