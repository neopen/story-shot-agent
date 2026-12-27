"""Finding 归一化与 BasicViolation 投影。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from penshot.core.domain.quality_enums import IssueType, SeverityLevel
from penshot.core.domain.quality_loop.finding_codes import (
    FINDING_CODES,
    UNCLASSIFIED_CODE,
    FindingCodeSpec,
    derive_fingerprint,
    normalize_code,
)
from penshot.core.domain.quality_loop.models import (
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_models import BasicViolation
from penshot.core.domain.workflow_vocabulary import PipelineNode

_SEVERITY_ORDER: dict[ReviewSeverity, int] = {
    ReviewSeverity.INFO: 0,
    ReviewSeverity.WARNING: 1,
    ReviewSeverity.BLOCKING: 2,
}

_SEVERITY_INPUT: dict[str, ReviewSeverity] = {
    "info": ReviewSeverity.INFO,
    "warning": ReviewSeverity.WARNING,
    "moderate": ReviewSeverity.WARNING,
    "minor": ReviewSeverity.WARNING,
    "major": ReviewSeverity.BLOCKING,
    "critical": ReviewSeverity.BLOCKING,
    "error": ReviewSeverity.BLOCKING,
    "blocking": ReviewSeverity.BLOCKING,
}

_REPORT_SEVERITY: dict[ReviewSeverity, SeverityLevel] = {
    ReviewSeverity.BLOCKING: SeverityLevel.CRITICAL,
    ReviewSeverity.WARNING: SeverityLevel.WARNING,
    ReviewSeverity.INFO: SeverityLevel.INFO,
}

STAGE_TO_PIPELINE_NODE: dict[str, PipelineNode] = {
    "parse_script": PipelineNode.PARSE_SCRIPT,
    "segment_shot": PipelineNode.SEGMENT_SHOT,
    "split_video": PipelineNode.SPLIT_VIDEO,
    "convert_prompt": PipelineNode.CONVERT_PROMPT,
    "route_model": PipelineNode.ROUTE_MODEL,
}

_UNCLASSIFIED_SPEC = FINDING_CODES[UNCLASSIFIED_CODE]


def spec_for_code(code: str | None) -> FindingCodeSpec:
    return FINDING_CODES.get(normalize_code(code), _UNCLASSIFIED_SPEC)


def normalize_severity(raw: Any, spec: FindingCodeSpec) -> ReviewSeverity:
    """归一化严重度并保证不低于码 spec 的默认值（只允许上调）。"""
    key = getattr(raw, "value", raw)
    text = str(key or "").strip().lower()
    mapped = _SEVERITY_INPUT.get(text, spec.severity)
    if _SEVERITY_ORDER[mapped] < _SEVERITY_ORDER[spec.severity]:
        return spec.severity
    return mapped


def normalize_finding(
    value: SemanticFinding | Mapping[str, Any],
    *,
    finding_id: str | None = None,
    source: str | None = None,
) -> SemanticFinding:
    """把任意来源的 Finding 归一化为 canonical 码 + 派生字段版本。"""
    data: dict[str, Any] = (
        value.model_dump() if isinstance(value, SemanticFinding) else dict(value)
    )
    spec = spec_for_code(data.get("code"))
    target_refs = [str(ref) for ref in (data.get("target_refs") or [])]
    resolved_source = source or str(data.get("source") or "rule")
    stage = spec.stage if spec.stage is not None else data.get("stage")
    return SemanticFinding(
        finding_id=finding_id
        if finding_id is not None
        else str(data.get("finding_id") or ""),
        code=spec.code,
        dimension=spec.dimension,
        severity=normalize_severity(data.get("severity"), spec),
        stage=stage,
        message=str(data.get("message") or spec.description),
        source_refs=[str(ref) for ref in (data.get("source_refs") or [])],
        target_refs=target_refs,
        evidence=dict(data.get("evidence") or {}),
        expected=str(data.get("expected") or ""),
        fingerprint=derive_fingerprint(spec.code, target_refs),
        source=resolved_source,
        confidence=float(data.get("confidence", 0.5)),
    )


def finding_from_violation(
    violation: BasicViolation,
    *,
    finding_id: str = "",
    source_refs: Sequence[str] = (),
) -> SemanticFinding:
    """把规则审查器的 BasicViolation 适配为 Finding。"""
    spec = spec_for_code(violation.issue_code)
    target_refs: list[str] = []
    if violation.fragment_id:
        target_refs.append(str(violation.fragment_id))
    if violation.asset_id and violation.asset_id not in target_refs:
        target_refs.append(str(violation.asset_id))
    evidence: dict[str, Any] = {"rule": violation.issue_desc or spec.description}
    if violation.issue_value is not None:
        evidence["issue_value"] = violation.issue_value
    if violation.standard_value is not None:
        evidence["standard_value"] = violation.standard_value
    return normalize_finding(
        {
            "code": violation.issue_code or UNCLASSIFIED_CODE,
            "message": violation.issue_desc
            or violation.description
            or spec.description,
            "severity": violation.severity,
            "source_refs": list(source_refs),
            "target_refs": target_refs,
            "evidence": evidence,
            "expected": violation.suggestion or spec.description,
            "confidence": 1.0
            if violation.severity
            in (
                SeverityLevel.CRITICAL,
                SeverityLevel.ERROR,
                SeverityLevel.MAJOR,
            )
            else 0.75,
        },
        finding_id=finding_id,
        source="rule",
    )


def project_finding_to_violation(finding: SemanticFinding) -> BasicViolation:
    """把内部 Finding 单向投影为面向报告的 BasicViolation。"""
    spec = spec_for_code(finding.code)
    fragment_id = next(
        (ref for ref in finding.target_refs if ref.startswith("frag_")), None
    )
    return BasicViolation(
        issue_type=spec.report_issue_type
        if spec.code != UNCLASSIFIED_CODE
        else IssueType.OTHER,
        issue_code=finding.code,
        issue_desc=finding.message,
        description=finding.message,
        severity=_REPORT_SEVERITY[finding.severity],
        fragment_id=fragment_id,
        suggestion=finding.expected or None,
        source_node=STAGE_TO_PIPELINE_NODE.get(
            finding.stage or "", PipelineNode.AUDIT_QUALITY
        ),
    )


__all__ = [
    "STAGE_TO_PIPELINE_NODE",
    "finding_from_violation",
    "normalize_finding",
    "normalize_severity",
    "project_finding_to_violation",
    "spec_for_code",
]
