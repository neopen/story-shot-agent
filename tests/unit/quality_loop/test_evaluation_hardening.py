import pytest
from pydantic import ValidationError

from penshot.core.domain.quality_loop.evaluation import (
    EvaluationCase,
    EvaluationObservation,
    summarize_evaluation,
)


def case(case_id="case-1", refs=None):
    return EvaluationCase(
        case_id=case_id, script="一段短剧本", expected_source_refs=refs or ["e1", "e2"]
    )


def test_invention_rate_uses_output_fact_denominator():
    summary = summarize_evaluation(
        [case(refs=["e1"])],
        [
            EvaluationObservation(
                case_id="case-1",
                covered_source_refs=["e1"],
                invented_plot_facts=["新增枪击"],
                output_fact_count=4,
            )
        ],
    )
    assert summary.invention_rate == 0.25


def test_unexpected_source_refs_fail_case_and_do_not_inflate_coverage():
    summary = summarize_evaluation(
        [case(refs=["e1"])],
        [
            EvaluationObservation(
                case_id="case-1",
                covered_source_refs=["e1", "unknown"],
                output_fact_count=2,
            )
        ],
    )
    assert summary.source_coverage == 1.0
    assert summary.failed_case_ids == ["case-1"]


def test_missing_observation_is_explicit_and_fails_case():
    summary = summarize_evaluation([case()], [])
    assert summary.missing_observation_case_ids == ["case-1"]
    assert summary.failed_case_ids == ["case-1"]
    assert summary.observed_case_count == 0


def test_duplicate_case_ids_are_rejected():
    with pytest.raises(ValueError, match="重复评估案例 ID"):
        summarize_evaluation([case(), case()], [])


def test_duplicate_observation_ids_are_rejected():
    obs = EvaluationObservation(case_id="case-1")
    with pytest.raises(ValueError, match="重复评估观测 ID"):
        summarize_evaluation([case()], [obs, obs])


def test_unknown_observation_ids_are_rejected():
    with pytest.raises(ValueError, match="未知案例 ID"):
        summarize_evaluation([case()], [EvaluationObservation(case_id="unknown")])


def test_duplicate_source_refs_are_rejected():
    with pytest.raises(ValidationError, match="重复 expected_source_refs"):
        EvaluationCase(
            case_id="case-1", script="剧本", expected_source_refs=["e1", "e1"]
        )


def test_output_fact_count_cannot_be_less_than_inventions():
    with pytest.raises(ValidationError, match="output_fact_count"):
        EvaluationObservation(
            case_id="case-1", invented_plot_facts=["新剧情"], output_fact_count=0
        )


def test_invention_rate_is_unavailable_without_output_fact_annotation():
    summary = summarize_evaluation(
        [case(refs=["e1"])],
        [
            EvaluationObservation(
                case_id="case-1",
                covered_source_refs=["e1"],
                invented_plot_facts=["新增人物"],
            )
        ],
    )
    assert summary.invention_rate_available is False
    assert summary.missing_output_fact_count_case_ids == ["case-1"]


def test_short_script_benchmark_fixture_is_valid():
    import json
    from pathlib import Path

    fixture = (
        Path(__file__).parents[2]
        / "fixtures"
        / "evaluation"
        / "community-short-script-cases.json"
    )
    raw_cases = json.loads(fixture.read_text(encoding="utf-8"))
    parsed = [EvaluationCase.model_validate(item) for item in raw_cases]
    assert len(parsed) >= 5
    assert len({item.case_id for item in parsed}) == len(parsed)
    assert all(item.metadata.get("status") == "draft" for item in parsed)
