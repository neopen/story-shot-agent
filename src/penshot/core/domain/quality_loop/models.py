"""剧本分镜质量闭环的稳定领域模型。"""

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class ReviewDimension(str, Enum):
    FIDELITY = "fidelity"
    COMPLETENESS = "completeness"
    CONTINUITY = "continuity"
    VISUALIZABILITY = "visualizability"
    PROMPT_ALIGNMENT = "prompt_alignment"
    PRODUCTION_READINESS = "production_readiness"


class ReviewSeverity(str, Enum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


class SemanticFinding(BaseModel):
    """结构化 Finding：码决定阶段与修复类型，目标对象只放在 target_refs。"""

    finding_id: str = ""
    code: str
    dimension: ReviewDimension = ReviewDimension.FIDELITY
    severity: ReviewSeverity = ReviewSeverity.WARNING
    stage: str | None = None
    message: str
    source_refs: list[str] = Field(default_factory=list)
    target_refs: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    expected: str = ""
    fingerprint: str = ""
    source: str = "rule"
    confidence: float = Field(default=0.5, ge=0, le=1)

    @model_validator(mode="after")
    def _fill_fingerprint(self) -> "SemanticFinding":
        # 指纹只由 canonical 码与目标引用派生，改写措辞不会改变指纹。
        if not self.fingerprint:
            from penshot.core.domain.quality_loop.finding_codes import (
                derive_fingerprint,
            )

            self.fingerprint = derive_fingerprint(self.code, self.target_refs)
        return self


class SemanticReviewResult(BaseModel):
    provider: str = "none"
    status: str = "not_configured"
    findings: list[SemanticFinding] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class DimensionScore(BaseModel):
    dimension: ReviewDimension
    score: float = Field(ge=0, le=100)
    weight: float = Field(ge=0, le=1)
    blocking_count: int = 0
    warning_count: int = 0
    evidence: list[str] = Field(default_factory=list)


class QualityGateReport(BaseModel):
    status: str
    score: float = Field(ge=0, le=100)
    dimensions: list[DimensionScore]
    blocking_findings: list[SemanticFinding] = Field(default_factory=list)
    warnings: list[SemanticFinding] = Field(default_factory=list)
    decision_reasons: list[str] = Field(default_factory=list)


class RepairAction(BaseModel):
    action_id: str
    issue_code: str
    target_refs: list[str] = Field(default_factory=list)
    instruction: str
    expected_invariants: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)


class ReflectionRound(BaseModel):
    round_index: int
    detected_issue_codes: list[str]
    actions: list[RepairAction] = Field(default_factory=list)
    unresolved_issue_codes: list[str] = Field(default_factory=list)
    status: str


class ReflectionPlan(BaseModel):
    status: str
    max_rounds: int
    rounds: list[ReflectionRound] = Field(default_factory=list)
    unresolved_issue_codes: list[str] = Field(default_factory=list)
    requires_human_review: bool = False
