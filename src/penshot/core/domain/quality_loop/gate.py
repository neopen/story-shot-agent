"""统一质量门禁：将各专项审查结果合并为可解释决策。"""

from collections.abc import Iterable

from penshot.core.domain.quality_loop.models import (
    DimensionScore,
    QualityGateReport,
    ReviewDimension,
    ReviewSeverity,
    SemanticFinding,
)

DEFAULT_WEIGHTS = {
    ReviewDimension.FIDELITY: 0.30,
    ReviewDimension.COMPLETENESS: 0.20,
    ReviewDimension.CONTINUITY: 0.18,
    ReviewDimension.VISUALIZABILITY: 0.12,
    ReviewDimension.PROMPT_ALIGNMENT: 0.12,
    ReviewDimension.PRODUCTION_READINESS: 0.08,
}


def build_quality_gate(
    findings: Iterable[SemanticFinding],
    *,
    scores: dict[ReviewDimension, float] | None = None,
    weights: dict[ReviewDimension, float] | None = None,
) -> QualityGateReport:
    items = list(findings)
    weights = weights or DEFAULT_WEIGHTS
    scores = scores or {}
    total_weight = sum(weights.values()) or 1.0
    dimensions = []
    for dimension, weight in weights.items():
        related = [f for f in items if f.dimension == dimension]
        blocking = sum(f.severity == ReviewSeverity.BLOCKING for f in related)
        warnings = sum(f.severity == ReviewSeverity.WARNING for f in related)
        # 无外部评分时采用透明的规则扣分，不伪装为模型评估分。
        score = scores.get(
            dimension, max(0.0, 100.0 - blocking * 35.0 - warnings * 8.0)
        )
        dimensions.append(
            DimensionScore(
                dimension=dimension,
                score=score,
                weight=weight / total_weight,
                blocking_count=blocking,
                warning_count=warnings,
                evidence=[f.code for f in related],
            )
        )
    weighted = round(sum(d.score * d.weight for d in dimensions), 2)
    blocking_items = [f for f in items if f.severity == ReviewSeverity.BLOCKING]
    warnings = [f for f in items if f.severity == ReviewSeverity.WARNING]
    reasons = []
    if blocking_items:
        reasons.append(f"存在 {len(blocking_items)} 个阻断问题")
    if weighted < 70:
        reasons.append("综合质量分低于 70 分")
    if blocking_items or weighted < 70:
        status = "blocked"
    elif warnings or weighted < 85:
        status = "review_required"
    else:
        status = "passed"
    if not reasons and status == "passed":
        reasons.append("无阻断问题且综合评分达到通过阈值")
    return QualityGateReport(
        status=status,
        score=weighted,
        dimensions=dimensions,
        blocking_findings=blocking_items,
        warnings=warnings,
        decision_reasons=reasons,
    )
