"""F4's own key is optional in both the watcher and review follow-up worker."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from recommendation_agent.agent.llm import LLMClient


class LLMConfigTests(TestCase):
    def test_review_worker_prefers_f4_file_and_falls_back_to_f2(self):
        with TemporaryDirectory() as directory:
            f4_file = Path(directory) / ".env"
            environment = {"F4_ENV_FILE": str(f4_file), "LLM_API_KEY": "f2-key"}
            with patch.dict(os.environ, environment, clear=True), patch.object(LLMClient, "__init__", return_value=None) as configure:
                LLMClient.from_env()
                self.assertTrue(configure.call_args.kwargs["api_key"] == "f2-key")

                f4_file.write_text("GROQ_API_KEY=f4-key\n", encoding="utf-8")
                LLMClient.from_env()
                self.assertTrue(configure.call_args.kwargs["api_key"] == "f4-key")

    def test_watcher_prefers_f4_environment_over_f2_fallback(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "f4-key", "LLM_API_KEY": "f2-key"}, clear=True):
            with patch.object(LLMClient, "__init__", return_value=None) as configure:
                LLMClient.from_env()
                self.assertTrue(configure.call_args.kwargs["api_key"] == "f4-key")
