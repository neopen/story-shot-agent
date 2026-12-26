"""离线评估样本与指标汇总。

指标定义：
- source_coverage：被镜头覆盖的预期剧本来源引用数 / 全部预期来源引用数。
- invention_rate：被评估输出事实中，标记为新增剧情的事实数 / 输出事实总数。
- blocking_case_rate：至少包含一个阻断问题的有效评估案例数 / 案例总数。

本模块只汇总人工或评估器提供的 observation，不自行推断剧情语义。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from pydantic import BaseModel, Field, model_validator


class EvaluationCase(BaseModel):
    case_id: str
    script: str
    expected_source_refs: list[str] = Field(default_factory=list)
    forbidden_plot_facts: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    annotation: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_case(self) -> EvaluationCase:
        if not self.case_id.strip():
            raise ValueError("case_id 不能为空")
        if not self.script.strip():
            raise ValueError(f"评估案例 {self.case_id} 的 script 不能为空")
        status = self.metadata.get("status", "draft")
        if status not in {"draft", "reviewed"}:
            raise ValueError(
                f"评估案例 {self.case_id} 的 metadata.status 必须为 draft 或 reviewed"
            )
        if status == "reviewed":
            reviewers = self.metadata.get("reviewer_ids", [])
            if (
                len(set(reviewers)) < 2
                or not self.metadata.get("adjudication_note", "").strip()
            ):
                raise ValueError(
                    f"正式样本 {self.case_id} 必须包含至少两名标注者和裁决说明"
                )
        duplicates = [
            key
            for key, count in Counter(self.expected_source_refs).items()
            if count > 1
        ]
        if duplicates:
            raise ValueError(
                f"评估案例 {self.case_id} 存在重复 expected_source_refs: {duplicates}"
            )
        return self


class EvaluationObservation(BaseModel):
    case_id: str
    covered_source_refs: list[str] = Field(default_factory=list)
    invented_plot_facts: list[str] = Field(default_factory=list)
    output_fact_count: int | None = Field(default=None, ge=0)
    blocking_issues: int = Field(default=0, ge=0)
    review_score: float = Field(default=0, ge=0, le=100)

    @model_validator(mode="after")
    def validate_observation(self) -> EvaluationObservation:
        if not self.case_id.strip():
            raise ValueError("observation.case_id 不能为空")
        duplicates = [
            key for key, count in Counter(self.covered_source_refs).items() if count > 1
        ]
        if duplicates:
            raise ValueError(
                f"案例 {self.case_id} 存在重复 covered_source_refs: {duplicates}"
            )
        if self.output_fact_count is not None and self.output_fact_count < len(
            self.invented_plot_facts
        ):
            raise ValueError("output_fact_count 不能小于 invented_plot_facts 数量")
        return self


class EvaluationSummary(BaseModel):
    case_count: int
    observed_case_count: int = 0
    missing_observation_case_ids: list[str] = Field(default_factory=list)
    source_coverage: float
    invention_rate: float
    invention_rate_available: bool = False
    missing_output_fact_count_case_ids: list[str] = Field(default_factory=list)
    blocking_case_rate: float
    mean_review_score: float
    failed_case_ids: list[str] = Field(default_factory=list)


def summarize_evaluation(
    cases: list[EvaluationCase], observations: list[EvaluationObservation]
) -> EvaluationSummary:
    """汇总评估结果；重复案例/观测及未知 case_id 一律显式报错。"""
    case_ids = [item.case_id for item in cases]
    duplicate_cases = [key for key, count in Counter(case_ids).items() if count > 1]
    if duplicate_cases:
        raise ValueError(f"存在重复评估案例 ID: {duplicate_cases}")

    observation_ids = [item.case_id for item in observations]
    duplicate_observations = [
        key for key, count in Counter(observation_ids).items() if count > 1
    ]
    if duplicate_observations:
        raise ValueError(f"存在重复评估观测 ID: {duplicate_observations}")

    known_ids = set(case_ids)
    unknown_ids = sorted(set(observation_ids) - known_ids)
    if unknown_ids:
        raise ValueError(f"观测引用了未知案例 ID: {unknown_ids}")

    by_id = {item.case_id: item for item in observations}
    coverage_total = expected_total = invented_total = output_fact_total = (
        blocking_cases
    ) = 0
    missing_output_counts: list[str] = []
    scores: list[float] = []
    failed: list[str] = []
    missing: list[str] = []

    for case in cases:
        obs = by_id.get(case.case_id)
        expected = set(case.expected_source_refs)
        expected_total += len(expected)
        if obs is None:
            missing.append(case.case_id)
            failed.append(case.case_id)
            continue

        covered = expected & set(obs.covered_source_refs)
        coverage_total += len(covered)
        # 不属于当前案例预期来源的引用也不能计为覆盖。
        unexpected_refs = set(obs.covered_source_refs) - expected
        invented_total += len(obs.invented_plot_facts)
        if obs.output_fact_count is None:
            missing_output_counts.append(case.case_id)
        else:
            output_fact_total += obs.output_fact_count
        has_blocker = obs.blocking_issues > 0
        blocking_cases += int(has_blocker)
        scores.append(obs.review_score)
        if (
            has_blocker
            or (expected and covered != expected)
            or obs.invented_plot_facts
            or unexpected_refs
        ):
            failed.append(case.case_id)

    case_count = len(cases)
    return EvaluationSummary(
        case_count=case_count,
        observed_case_count=len(observations),
        missing_observation_case_ids=missing,
        source_coverage=round(coverage_total / expected_total, 4)
        if expected_total
        else 1.0,
        invention_rate=(
            round(invented_total / output_fact_total, 4)
            if not missing_output_counts and output_fact_total
            else 0.0
        ),
        invention_rate_available=not missing_output_counts and output_fact_total > 0,
        missing_output_fact_count_case_ids=missing_output_counts,
        blocking_case_rate=round(blocking_cases / case_count, 4) if case_count else 0.0,
        mean_review_score=round(sum(scores) / len(scores), 2) if scores else 0.0,
        failed_case_ids=failed,
    )
