# OBSERVA

OBSERVA investigates incidents in a running system: it detects and groups alerts, gathers evidence from logs, metrics and traces, correlates a root cause, recommends remediation, and keeps a human in the loop before anything becomes approved knowledge.

## Language

### Features

**F1 Alerts**:
Alert detection and incident grouping: turns raw signals into incidents.
_Avoid_: alert-detection-grouping (old folder name), detector

**F2 Investigation**:
Multi-signal investigation of one incident, orchestrating the signal agents.
_Avoid_: orchestrator (as a feature name), F2 agent

**Signal agent**:
An F2 agent that gathers findings from one signal: the **logs agent** (US01), **metrics agent** (US02) and **traces agent** (US03).
_Avoid_: us01/us02/us03 agent (old folder names), sub-agent

**F3 Correlation**:
Cross-signal root-cause correlation over an F2 investigation.
_Avoid_: correlation agent (as a feature name), RCA agent

**F4 Recommendations**:
Evidence-backed remediation recommendations for a correlated incident.
_Avoid_: recommendation agent (as a feature name), fixer

**F5 Memory**:
Approved incident knowledge that later investigations can consult.
_Avoid_: incident memory DB, knowledge base

**F6 Review**:
The human-in-the-loop decision on a report version: approve, or request changes with feedback.
_Avoid_: HITL feedback (as a name), sign-off

**F7 Report**:
The versioned incident report a reviewer reads and decides on.
_Avoid_: F7 output, summary

### Products and pieces

**Review service**:
The product that hosts F6 and F7: the reviewer UI and API.
_Avoid_: review_service (as a name), F6/F7 service

**Dummy app**:
The telemetry-generating test bed whose faults OBSERVA investigates.
_Avoid_: demo shop, test app

**App**:
A deployable product people use directly (the review service, the dummy app).

**Service**:
One stage of the investigation pipeline (F1–F5).
_Avoid_: microservice, component

**Lib**:
A package other code imports and that is not deployed on its own (F6, F7, the testkit).
_Avoid_: shared module, util
