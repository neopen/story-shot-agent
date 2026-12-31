import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from penshot.core.domain.quality_loop.evaluation import EvaluationCase

FIXTURE = (
    Path(__file__).parents[2]
    / "fixtures"
    / "evaluation"
    / "community-short-script-cases.json"
)


def test_phase_d3_dataset_has_25_unique_annotatable_cases():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    parsed = [EvaluationCase.model_validate(item) for item in cases]
    assert len(parsed) == 25
    assert len({case.case_id for case in parsed}) == 25
    assert all(case.annotation.get("expected_events") is not None for case in parsed)
    assert all(case.metadata.get("status") == "draft" for case in parsed)


def test_reviewed_case_requires_two_reviewers_and_adjudication():
    with pytest.raises(ValidationError, match="至少两名标注者"):
        EvaluationCase(
            case_id="reviewed-1", script="剧本", metadata={"status": "reviewed"}
        )


def test_reviewed_case_accepts_double_annotation_with_adjudication():
    case = EvaluationCase(
        case_id="reviewed-1",
        script="剧本",
        metadata={
            "status": "reviewed",
            "reviewer_ids": ["r1", "r2"],
            "adjudication_note": "两名标注者完成复核并达成一致。",
        },
    )
    assert case.metadata["status"] == "reviewed"


def test_invalid_status_is_rejected():
    with pytest.raises(ValidationError, match="status"):
        EvaluationCase(case_id="bad", script="剧本", metadata={"status": "approved"})
