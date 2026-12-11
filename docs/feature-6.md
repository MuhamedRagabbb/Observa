# F6: Human Review and Feedback

F6 is the **human decision gate** for an F7 report version. A reviewer signs in, reads the evidence, then either approves that exact version or requests changes. The system does not approve a report automatically.

## Input and decisions

F7 publishes a draft report. F6 records the reviewer identity, version and decision in the review database. **Approve** queues a handoff to F5, which stores the approved version. **Request changes** records written feedback and sends it to an interpreter. Clear feedback produces a targeted F2 follow-up, then F3 and F4 run again; F7 can publish a new draft version. Unclear feedback can lead to `clarification_needed` instead.

The default `INTERPRETER=fake` is a deterministic local keyword parser. Optional `INTERPRETER=groq` in `apps/review-service/.env` uses its own `GROQ_API_KEY` to interpret natural-language feedback. In both modes a person still decides whether to approve. A live follow-up previously reached the real pipeline but failed with Groq HTTP 413, so a new version is not guaranteed for every request yet.

F6's [review gate](../libs/f6-hitl/observa_hitl/gate.py), [feedback flow](../libs/f6-hitl/observa_hitl/feedback.py) and [outbox](../libs/f6-hitl/observa_hitl/outbox.py) keep decisions and follow-up work separate. The [review worker](../apps/review-service/observa_review_service/worker.py) delivers the queued work.

## Where to look

Open `http://127.0.0.1:8095/ui` and sign in with the reviewer token created by `scripts/setup-local.ps1` during local setup. Open a pending report to see its decision controls and later its review state. The review service stores decisions in `review.sqlite3` inside the Docker `observa_review-data` volume; they are not individual HTML files in Git.

See the [review service guide](../apps/review-service/README.md) for setup, API routes and the possible states.
