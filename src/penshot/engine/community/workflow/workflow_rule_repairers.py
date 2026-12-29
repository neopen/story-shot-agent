"""工作流层阶段规则码执行器：把规则码路由到既有阶段修复能力。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from penshot.agents.base.repair_outcome import (
    REPAIR_STATUS_MANUAL,
    REPAIR_STATUS_NO_ACTION,
)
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
    spec = spec_for_code(finding.code)
    message = str(finding.message or "").strip()
    # 阶段修复器部分分支通过中文描述词判断过短/过长，码表描述必须一并带入。
    issue_desc = spec.description if not message else f"{spec.description}：{message}"
    return BasicViolation(
        issue_type=spec.report_issue_type,
        issue_code=finding.code,
        issue_desc=issue_desc,
        description=message or spec.description,
        severity=severity,
        fragment_id=target,
        suggestion=finding.expected or None,
        issue_value=dict(finding.evidence or {}) or None,
    )


def _meaningful_payload(product: Any) -> dict[str, Any]:
    """忽略修复簿记 metadata/stats，只比较真实产物字段。"""
    payload = product.model_dump(mode="json")
    for key in ("metadata", "stats"):
        payload.pop(key, None)
    return payload


def _repair_status_history(product: Any) -> list[Any]:
    metadata = getattr(product, "metadata", None)
    if not isinstance(metadata, dict):
        return []
    history = metadata.get("repair_status_history")
    return list(history) if isinstance(history, list) else []


class StageRuleRepairExecutor:
    """调用阶段 Agent 的 repair_result 执行规则码修复。"""

    def __init__(
        self,
        nodes: Any,
        stage: str,
        *,
        fallback: Callable[[RepairContext], RepairExecutionResult] | None = None,
    ) -> None:
        self._nodes = nodes
        self._stage = stage
        self._fallback = fallback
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
        before = _meaningful_payload(product)
        history_before = _repair_status_history(product)
        working_product = product.model_copy(deep=True)
        try:
            if self._stage == "parse_script":
                raw_script = getattr(
                    getattr(context.state, "input", None), "raw_script", ""
                )
                updated = repair_result(working_product, [violation], raw_script)
            elif self._stage == "segment_shot":
                updated = repair_result(
                    working_product, [violation], getattr(domain, "parsed_script", None)
                )
            elif self._stage == "split_video":
                updated = repair_result(
                    working_product, [violation], getattr(domain, "shot_sequence", None)
                )
            else:
                updated = repair_result(
                    working_product,
                    [violation],
                    getattr(domain, "fragment_sequence", None),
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
        new_history = _repair_status_history(updated)
        last_status = None
        if len(new_history) > len(history_before) and isinstance(new_history[-1], dict):
            last_status = str(new_history[-1].get("status") or "")
        after = _meaningful_payload(updated)
        # 阶段修复器显式声明的 no_action_taken 是权威结论：不得再落到
        # 通用领域修复器把无效变更包装成 repaired。
        if last_status == REPAIR_STATUS_NO_ACTION:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复器未执行任何有效修复动作（no_action_taken）。",
                target_refs=list(context.action.target_refs),
            )
        repaired = after != before and last_status != REPAIR_STATUS_MANUAL
        if not repaired:
            if self._fallback is not None:
                fallback_result = self._fallback(context)
                if (
                    isinstance(fallback_result, RepairExecutionResult)
                    and fallback_result.status == RepairStatus.REPAIRED
                ):
                    return fallback_result
            if last_status == REPAIR_STATUS_MANUAL:
                return RepairExecutionResult(
                    action_id=context.action.action_id,
                    issue_code=context.action.issue_code,
                    executor=self.name,
                    status=RepairStatus.MANUAL,
                    message="阶段修复器无自动策略可用，转人工审核。",
                    target_refs=list(context.action.target_refs),
                )
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复未对目标产物产生有效变更。",
                target_refs=list(context.action.target_refs),
            )
        setattr(domain, product_name, updated)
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
    fallback_registry = build_default_domain_repair_registry()
    for code, spec in FINDING_CODES.items():
        if (
            spec.repair_kind != "rule"
            or spec.stage not in _STAGE_AGENTS
            or code in _DOMAIN_EXECUTOR_CODES
        ):
            continue
        registry.register(
            code,
            StageRuleRepairExecutor(
                nodes,
                spec.stage or "",
                fallback=fallback_registry.get_executor(code),
            ),
            replace=True,
        )
    return registry


__all__ = ["StageRuleRepairExecutor", "build_workflow_repair_registry"]
