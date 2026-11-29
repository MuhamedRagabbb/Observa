"""F4 may hand F7 a failed result carrying its error envelope (same rule as F3)."""
import pytest
from pydantic import ValidationError

from observa_reports.inputs import RecommendationResultIn

ERROR = {"code": "F4_LLM_FAILED", "message": "model unavailable", "retryable": True, "operation_id": "f4-recommend"}


def failed(**extra):
    return {"incident_id": "INC-1", "correlation_run_id": "run-1", "recommendation_options": [],
            "ranked_recommendation_ids": [], "top_recommendation_id": None, "status": "failed", **extra}


def test_failed_f4_output_is_ingested():
    parsed = RecommendationResultIn.model_validate(failed(error=ERROR))
    assert parsed.error is not None and parsed.error.code == "F4_LLM_FAILED"


def test_failed_without_error_is_rejected():
    with pytest.raises(ValidationError):
        RecommendationResultIn.model_validate(failed())


def test_error_on_a_non_failed_result_is_rejected():
    with pytest.raises(ValidationError):
        RecommendationResultIn.model_validate({**failed(error=ERROR), "status": "completed"})
