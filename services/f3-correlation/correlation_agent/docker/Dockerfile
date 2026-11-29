FROM python:3.12-slim
WORKDIR /app
# /app mirrors the repository layout (services/<feature>/...), so requirement paths resolve as they do in the repo.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/f1-alerts:/app/services/f2-investigation:/app/services/f2-investigation/agents/logs-agent:/app/services/f2-investigation/agents/metrics-agent:/app/services/f2-investigation/agents/traces-agent:/app/services/f3-correlation:/app/services/f4-recommendations:/app/services/f5-memory
COPY services/f2-investigation/requirements.txt services/f2-investigation/
COPY services/f2-investigation/pyproject.toml services/f2-investigation/
COPY services/f2-investigation/observa_investigation/ services/f2-investigation/observa_investigation/
COPY services/f3-correlation/requirements.txt services/f3-correlation/
COPY services/f4-recommendations/requirements.txt services/f4-recommendations/
RUN python -m pip install --no-cache-dir -r services/f3-correlation/requirements.txt -r services/f4-recommendations/requirements.txt
COPY services/f1-alerts/observa_alerts/ services/f1-alerts/observa_alerts/
COPY services/f2-investigation/agents/logs-agent/logs_agent/ services/f2-investigation/agents/logs-agent/logs_agent/
COPY services/f2-investigation/agents/metrics-agent/metrics_agent/ services/f2-investigation/agents/metrics-agent/metrics_agent/
COPY services/f2-investigation/agents/traces-agent/traces_agent/ services/f2-investigation/agents/traces-agent/traces_agent/
COPY services/f5-memory/observa/ services/f5-memory/observa/
COPY services/f3-correlation/correlation_agent/ services/f3-correlation/correlation_agent/
COPY services/f4-recommendations/recommendation_agent/ services/f4-recommendations/recommendation_agent/
ENTRYPOINT ["python", "-m", "correlation_agent.docker.run"]
