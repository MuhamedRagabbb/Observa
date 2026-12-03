# F7: Versioned Incident Reports

F7 turns the F1 incident and F2–F4 results into a report that a person can review. It assembles the timeline, signal findings, probable cause or uncertainty, recommendations, evidence links and known gaps. F7 does not call Groq itself and does not approve the report.

## Input and publication

The `review-ingest` worker watches completed run folders and sends structured inputs to the review API. F7 validates and [assembles](../libs/f7-reports/observa_reports/assemble.py) them into report content. A report has a stable ID for its incident and immutable numbered versions. New content after reviewer feedback becomes a new version; earlier versions remain readable. Incomplete or failed upstream results are shown as limitations rather than silently presented as confirmed findings.

The report domain code is under [libs/f7-reports](../libs/f7-reports/), the ingest watcher is [ingest.py](../apps/review-service/observa_review_service/ingest.py), and the API and pages are in [apps/review-service](../apps/review-service/observa_review_service/). The F3 `output.md` file is F3's analysis; the F7 report is the assembled version shown in the review service.

## Output and where to look

Open `http://127.0.0.1:8095/ui` after a new incident has been processed. Each card is rendered from the current report version stored in the review SQLite database in Docker's `observa_review-data` volume. The [UI templates](../apps/review-service/observa_review_service/ui/templates/) define the layout; there is no separate HTML file per incident in the repository. Open a card to see version history and F6 review controls.

The JSON files in [review fixtures](../apps/review-service/fixtures/) are sample report inputs for tests and the standalone demo. The integrated root stack does not load them automatically. See the [review service guide](../apps/review-service/README.md) for the API and standalone seed command.
