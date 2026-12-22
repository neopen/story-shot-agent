"""剧本分镜质量闭环的稳定领域模型。"""

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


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
    code: str
    dimension: ReviewDimension = ReviewDimension.FIDELITY
    severity: ReviewSeverity = ReviewSeverity.WARNING
    message: str
    source_refs: list[str] = Field(default_factory=list)
    output_refs: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(default=0.5, ge=0, le=1)
    repair_hint: str | None = None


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
