"""语义审查适配协议；不绑定具体 LLM 厂商或提示词实现。"""

from typing import Any, Protocol

from penshot.core.domain.quality_loop.finding_codes import derive_fingerprint
from penshot.core.domain.quality_loop.finding_normalization import normalize_finding
from penshot.core.domain.quality_loop.models import (
    ReviewSeverity,
    SemanticFinding,
    SemanticReviewResult,
)


class SemanticReviewer(Protocol):
    def review(
        self, *, source_script: str, intent: dict[str, Any], shots: dict[str, Any]
    ) -> SemanticReviewResult:
        """比较原剧本与镜头计划，返回带来源证据和置信度的问题。"""


def normalize_semantic_result(
    value: Any, *, provider: str = "custom"
) -> SemanticReviewResult:
    """将插件结果安全归一化；不接受自由文本直接成为阻断项。"""
    if isinstance(value, SemanticReviewResult):
        result = value
    elif isinstance(value, dict):
        result = SemanticReviewResult.model_validate(
            {**value, "provider": value.get("provider", provider)}
        )
    else:
        raise TypeError("语义审查器必须返回 SemanticReviewResult 或兼容字典")
    normalized: list[SemanticFinding] = []
    for index, finding in enumerate(result.findings):
        item = normalize_finding(
            finding,
            finding_id=finding.finding_id or f"{result.provider}:{index}",
        )
        # 无证据、低置信度的问题只能提示复核，不能自动触发破坏性修复。
        if item.confidence < 0.85 or not (item.source_refs or item.target_refs):
            item.severity = (
                ReviewSeverity.WARNING
                if item.severity == ReviewSeverity.BLOCKING
                else item.severity
            )
        normalized.append(item)
    result.findings = normalized
    return result


def merge_semantic_reviews(
    results: list[SemanticReviewResult], *, minimum_blocking_votes: int = 2
) -> SemanticReviewResult:
    """合并多个独立审查器的结论；分歧采取保守策略，不把单票升级为自动阻断。"""
    from collections import defaultdict

    if minimum_blocking_votes < 1:
        raise ValueError("minimum_blocking_votes 必须至少为 1")
    grouped: dict[
        tuple[str, tuple[str, ...], tuple[str, ...]], list[tuple[str, Any]]
    ] = defaultdict(list)
    providers = set()
    limitations = []
    for result in results:
        providers.add(result.provider)
        limitations.extend(result.limitations)
        for finding in result.findings:
            key = (
                finding.code,
                tuple(sorted(finding.source_refs)),
                tuple(sorted(finding.target_refs)),
            )
            grouped[key].append((result.provider, finding))

    merged = []
    for (code, source_refs, target_refs), votes in grouped.items():
        blocking_votes = [
            item for item in votes if item[1].severity == ReviewSeverity.BLOCKING
        ]
        warning_votes = [
            item for item in votes if item[1].severity == ReviewSeverity.WARNING
        ]
        best = max(votes, key=lambda item: item[1].confidence)[1].model_copy(deep=True)
        if len(blocking_votes) >= minimum_blocking_votes:
            best.severity = ReviewSeverity.BLOCKING
        elif blocking_votes or warning_votes:
            # 有审查器判定阻断但未达共识，降为 warning 并保留人工复核。
            best.severity = ReviewSeverity.WARNING
        best.source_refs = list(source_refs)
        best.target_refs = list(target_refs)
        best.fingerprint = derive_fingerprint(best.code, best.target_refs)
        best.confidence = round(
            sum(item[1].confidence for item in votes) / len(votes), 4
        )
        best.evidence = {
            **best.evidence,
            "reviewer_votes": len(votes),
            "blocking_votes": len(blocking_votes),
            "reviewers": sorted({provider for provider, _ in votes}),
            "consensus_required": minimum_blocking_votes,
        }
        merged.append(best)
    return SemanticReviewResult(
        provider="consensus:" + ",".join(sorted(providers)),
        status="completed" if results else "not_configured",
        findings=merged,
        limitations=sorted(set(limitations)),
    )
