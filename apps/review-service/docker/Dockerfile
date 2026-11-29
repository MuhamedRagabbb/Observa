FROM python:3.12-slim
# One image for the review UI/API and the outbox worker (compose.yaml picks the command).
# Build context is the repository root:  docker compose -f apps/review-service/compose.yaml build
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# Third-party dependencies first, from the exact versions the test suite ran against.
COPY apps/review-service/requirements.lock apps/review-service/requirements.lock
RUN python -m pip install -r apps/review-service/requirements.lock

# The local packages: F2 contracts, F7 reports, F6 review gate, the composition root and F5 (stdlib only).
COPY services/f5-memory/pyproject.toml services/f5-memory/pyproject.toml
COPY services/f5-memory/observa/ services/f5-memory/observa/
COPY services/f2-investigation/pyproject.toml services/f2-investigation/pyproject.toml
COPY services/f2-investigation/observa_investigation/ services/f2-investigation/observa_investigation/
COPY libs/f7-reports/pyproject.toml libs/f7-reports/pyproject.toml
COPY libs/f7-reports/observa_reports/ libs/f7-reports/observa_reports/
COPY libs/f6-hitl/pyproject.toml libs/f6-hitl/pyproject.toml
COPY libs/f6-hitl/observa_hitl/ libs/f6-hitl/observa_hitl/
COPY apps/review-service/ apps/review-service/
# Editable installs keep apps/review-service/fixtures next to the code: the seed command and the mock F2 read them.
RUN python -m pip install --no-deps -e ./services/f5-memory -e ./services/f2-investigation -e ./libs/f7-reports -e ./libs/f6-hitl -e ./apps/review-service \
 && useradd --system --uid 10001 --no-create-home observa \
 && mkdir -p /data && chown observa /data

USER observa
WORKDIR /app/apps/review-service
EXPOSE 8000
CMD ["python", "-m", "observa_review_service.worker", "--loop"]
