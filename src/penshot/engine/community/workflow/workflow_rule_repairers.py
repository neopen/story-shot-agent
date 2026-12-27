"""工作流层阶段规则码执行器：把规则码路由到既有阶段修复能力。"""

from __future__ import annotations

from typing import Any

from penshot.core.domain.quality_enums import SeverityLevel
from penshot.core.domain.quality_loop.domain_repairers import (
    build_default_domain_repair_registry,
)
from penshot.core.domain.quality_loop.finding_codes import FINDING_CODES
from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
from penshot.core.domain.quality_loop.models import ReviewSeverity, SemanticFinding
from penshot.core.domain.quality_loop.repair_executors import (
    RepairContext,
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
)
from penshot.core.domain.quality_models import BasicViolation

_DOMAIN_EXECUTOR_CODES = {
    "SCRIPT_EVENT_NOT_COVERED",
    "SCRIPT_DIALOGUE_NOT_COVERED",
    "UNSUPPORTED_PLOT_ADDITION",
}
_STAGE_AGENTS = {
    "parse_script": "script_parser",
    "segment_shot": "shot_segmenter",
    "split_video": "video_splitter",
    "convert_prompt": "prompt_converter",
}
_STAGE_PRODUCTS = {
    "parse_script": "parsed_script",
    "segment_shot": "shot_sequence",
    "split_video": "fragment_sequence",
    "convert_prompt": "instructions",
}


def _violation_for(finding: SemanticFinding) -> BasicViolation:
    severity = {
        ReviewSeverity.BLOCKING: SeverityLevel.CRITICAL,
        ReviewSeverity.WARNING: SeverityLevel.WARNING,
        ReviewSeverity.INFO: SeverityLevel.INFO,
    }[finding.severity]
    target = next(iter(finding.target_refs), None) or next(
        iter(finding.source_refs), None
    )
    return BasicViolation(
        issue_type=spec_for_code(finding.code).report_issue_type,
        issue_code=finding.code,
        issue_desc=finding.message,
        description=finding.message,
        severity=severity,
        fragment_id=target,
        suggestion=finding.expected or None,
        issue_value=dict(finding.evidence or {}) or None,
    )


class StageRuleRepairExecutor:
    """调用阶段 Agent 的 repair_result 执行规则码修复。"""

    def __init__(self, nodes: Any, stage: str) -> None:
        self._nodes = nodes
        self._stage = stage
        self.name = f"stage_rule:{stage}"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        domain = getattr(context.state, "domain", None)
        product_name = _STAGE_PRODUCTS[self._stage]
        product = getattr(domain, product_name, None) if domain is not None else None
        if domain is None or product is None:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.MANUAL,
                message=f"缺少 {product_name}，无法执行阶段规则修复。",
                target_refs=list(context.action.target_refs),
            )
        agent = getattr(self._nodes, _STAGE_AGENTS[self._stage], None)
        repair_result = getattr(agent, "repair_result", None)
        if not callable(repair_result):
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.MANUAL,
                message=f"阶段 {self._stage} 缺少可用修复器。",
                target_refs=list(context.action.target_refs),
            )
        violation = _violation_for(context.finding)
        before = product.model_dump(mode="json")
        try:
            if self._stage == "parse_script":
                raw_script = getattr(
                    getattr(context.state, "input", None), "raw_script", ""
                )
                updated = repair_result(product, [violation], raw_script)
            elif self._stage == "segment_shot":
                updated = repair_result(
                    product, [violation], getattr(domain, "parsed_script", None)
                )
            elif self._stage == "split_video":
                updated = repair_result(
                    product, [violation], getattr(domain, "shot_sequence", None)
                )
            else:
                updated = repair_result(
                    product, [violation], getattr(domain, "fragment_sequence", None)
                )
        except Exception as exc:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.FAILED,
                message=f"阶段规则修复失败：{type(exc).__name__}: {exc}",
                target_refs=list(context.action.target_refs),
            )
        if updated is None:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复器未返回产物。",
                target_refs=list(context.action.target_refs),
            )
        setattr(domain, product_name, updated)
        after = getattr(domain, product_name).model_dump(mode="json")
        if after == before:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复未改变目标产物。",
                target_refs=list(context.action.target_refs),
            )
        allowed = set(context.action.target_refs)
        modified = [
            ref
            for ref in dict.fromkeys(
                [*context.finding.target_refs, *context.finding.source_refs]
            )
            if ref in allowed
        ]
        if not modified:
            modified = list(context.action.target_refs)
        return RepairExecutionResult(
            action_id=context.action.action_id,
            issue_code=context.action.issue_code,
            executor=self.name,
            status=RepairStatus.REPAIRED,
            message=f"已通过 {self._stage} 阶段修复器应用规则修复。",
            target_refs=list(context.action.target_refs),
            modified_refs=modified,
            evidence={"stage": self._stage, "product": product_name},
        )


def build_workflow_repair_registry(nodes: Any) -> RepairExecutorRegistry:
    """构建工作流默认规则修复注册表：保留领域修复器，其余规则码走阶段修复器。"""
    registry = build_default_domain_repair_registry()
    for code, spec in FINDING_CODES.items():
        if (
            spec.repair_kind != "rule"
            or spec.stage not in _STAGE_AGENTS
            or code in _DOMAIN_EXECUTOR_CODES
        ):
            continue
        registry.register(
            code,
            StageRuleRepairExecutor(nodes, spec.stage or ""),
            replace=True,
        )
    return registry


__all__ = ["StageRuleRepairExecutor", "build_workflow_repair_registry"]
