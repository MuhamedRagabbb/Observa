"""Stand-ins for F2's signal agents and F3 shared by the F2 adapter test and the integrated E2E."""
from run_fixtures import OPEN_ID, f3_public


class StubAgent:
    def __init__(self, signal):
        self.signal, self.tasks = signal, []

    def run(self, task):
        from observa_investigation.agents.base import AgentResult
        from observa_investigation.contracts import EvidenceLink, SignalFinding
        self.tasks.append(task)
        link = EvidenceLink(evidence_id=f"{OPEN_ID}/r3-synthetic/{self.signal}#1", relation="supports",
                            reference_valid=True, relevance_status="relevant", support_status="supported")
        return AgentResult(status="completed", findings=[SignalFinding(
            finding_id=f"{self.signal}-follow-up", signal_type=self.signal, service="orders-service",
            claim=f"{self.signal}: retries pile up on orders-service", claim_kind="observation",
            evidence_links=[link], execution_status="completed", uncertainty=None)])


class ScriptedF3:
    def __init__(self):
        self.calls = []

    def __call__(self, reports_dir, updated, ctx, others):
        self.calls.append((updated, [o.run_id for o in others]))
        state = {"correlated_findings": [],
                 "report": {"history": {"affected_services": ["orders-service", "api-gateway"]}}}
        return f3_public("corr-2"), state
