FROM python:3.12-slim
# One image for the review UI/API and the outbox worker (compose.yaml picks the command).
# Build context is the repository root:  docker compose -f review_service/compose.yaml build
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# Third-party dependencies first, from the exact versions the test suite ran against.
COPY review_service/requirements.lock review_service/requirements.lock
RUN python -m pip install -r review_service/requirements.lock

# The local packages: F2 contracts, F7 reports, F6 review gate, the composition root and F5 (stdlib only).
COPY services/f5-memory/pyproject.toml services/f5-memory/pyproject.toml
COPY services/f5-memory/observa/ services/f5-memory/observa/
COPY services/f2-investigation/pyproject.toml services/f2-investigation/pyproject.toml
COPY services/f2-investigation/observa_investigation/ services/f2-investigation/observa_investigation/
COPY f7_reports/pyproject.toml f7_reports/pyproject.toml
COPY f7_reports/observa_reports/ f7_reports/observa_reports/
COPY f6_hitl/pyproject.toml f6_hitl/pyproject.toml
COPY f6_hitl/observa_hitl/ f6_hitl/observa_hitl/
COPY review_service/ review_service/
# Editable installs keep review_service/fixtures next to the code: the seed command and the mock F2 read them.
RUN python -m pip install --no-deps -e ./services/f5-memory -e ./services/f2-investigation -e ./f7_reports -e ./f6_hitl -e ./review_service \
 && useradd --system --uid 10001 --no-create-home observa \
 && mkdir -p /data && chown observa /data

USER observa
WORKDIR /app/review_service
EXPOSE 8000
CMD ["python", "-m", "observa_review_service.worker", "--loop"]
