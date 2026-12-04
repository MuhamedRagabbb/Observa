"""Runtime configuration, read from the environment and apps/review-service/.env."""
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str = "sqlite:///./data/review.sqlite3"
    MAX_REVIEW_CYCLES: int = Field(default=3, ge=1)
    OUTBOX_MAX_ATTEMPTS: int = Field(default=8, ge=1)
    INTERPRETER: str = Field(default="fake", pattern="^(fake|groq)$")
    GROQ_API_KEY: str | None = None
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    SERVICE_TOKEN_SHA256: str | None = None
    SERVICE_TOKEN: str | None = None  # plain token the ingest watcher presents; its sha256 is SERVICE_TOKEN_SHA256
    INGEST_INTERVAL_SECONDS: float = Field(default=5, gt=0)
    SESSION_SECRET: str | None = None
    REVIEWERS_FILE: str = "reviewers.json"
    OUTBOX_LEASE_SECONDS: int = Field(default=60, ge=1)
    MEMORY_SINK_DIR: str = "./data/memory"
    MEMORY_SINK: Literal["file", "f5"] = "file"
    F5_MEMORY_DB: str = "/memory/incident-memory-v3.sqlite3"
    REVIEW_SERVICE_URL: str = "http://127.0.0.1:8095"
    F5_VIEWER_TOKEN: str | None = None
    RESET_CONTROL_URL: str | None = None
    # Re-investigation: "fixture" (answers from the fixture bundles) or "f2" (the real F2 -> F3 -> F4,
    # reading F1 incidents from F1_REPORTS_DIR and run folders from F3_RUNS_DIR).
    REINVESTIGATOR: Literal["fixture", "f2"] = "fixture"
    F1_REPORTS_DIR: str = "/reports"
    F3_RUNS_DIR: str = "/runs"
    # The reinvestigation relay runs F2/F3/F4 inside the delivery, so its lease must outlast a whole
    # run; the worker refuses to start with a shorter one.
    REINVESTIGATION_LEASE_SECONDS: int = Field(default=1800, ge=1)
    REINVESTIGATION_MAX_ATTEMPTS: int = Field(default=3, ge=1)

    @model_validator(mode="after")
    def _f5_needs_a_viewer_token(self):
        if self.MEMORY_SINK == "f5" and not self.F5_VIEWER_TOKEN:
            raise ValueError("F5_VIEWER_TOKEN is required when MEMORY_SINK=f5")
        return self
