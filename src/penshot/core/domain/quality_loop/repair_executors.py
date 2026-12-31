"""可插拔、范围受限的质量问题修复执行器。"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from .models import RepairAction, SemanticFinding


class RepairStatus(str, Enum):
    REPAIRED = "repaired"
    NO_CHANGE = "no_change"
    REJECTED = "rejected"
    FAILED = "failed"
    MANUAL = "manual_review_required"


@dataclass
class RepairContext:
    action: RepairAction
    finding: SemanticFinding
    state: Any
    round_index: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RepairExecutionResult:
    action_id: str
    issue_code: str
    executor: str
    status: RepairStatus
    message: str
    target_refs: list[str] = field(default_factory=list)
    modified_refs: list[str] = field(default_factory=list)
    before_digest: str | None = None
    after_digest: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def model_dump(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "issue_code": self.issue_code,
            "executor": self.executor,
            "status": self.status.value,
            "message": self.message,
            "target_refs": list(self.target_refs),
            "modified_refs": list(self.modified_refs),
            "before_digest": self.before_digest,
            "after_digest": self.after_digest,
            "evidence": self.evidence,
        }


class RepairExecutor(Protocol):
    name: str

    def __call__(self, context: RepairContext) -> RepairExecutionResult: ...


def _digest(value: Any) -> str:
    try:
        raw = json.dumps(
            value, ensure_ascii=False, sort_keys=True, default=str
        ).encode()
    except Exception:
        raw = repr(value).encode()
    return hashlib.sha256(raw).hexdigest()


def _within_repair_scope(ref: str, allowed: set[str]) -> bool:
    """允许目标自身及其拆分子片段（如 frag_009_2），拒绝无关范围修改。"""
    if ref in allowed:
        return True
    return any(
        base and re.fullmatch(rf"{re.escape(base)}_\d+(?:_\d+)?", ref)
        for base in allowed
    )


class RepairExecutorRegistry:
    """按 issue_code 精确路由；执行器必须报告实际修改的来源/输出引用。"""

    def __init__(self) -> None:
        self._executors: dict[
            str, tuple[str, Callable[[RepairContext], RepairExecutionResult]]
        ] = {}

    def register(
        self,
        issue_code: str,
        executor: Callable[[RepairContext], RepairExecutionResult],
        *,
        name: str | None = None,
        replace: bool = False,
    ) -> None:
        code = issue_code.strip().upper()
        if not code:
            raise ValueError("issue_code 不能为空")
        if code in self._executors and not replace:
            raise ValueError(f"修复执行器已注册：{code}")
        self._executors[code] = (
            name or getattr(executor, "name", executor.__class__.__name__),
            executor,
        )

    def has_executor(self, issue_code: str) -> bool:
        return issue_code.strip().upper() in self._executors

    def unregister(self, issue_code: str) -> None:
        self._executors.pop(issue_code.strip().upper(), None)

    def get_executor(
        self, issue_code: str
    ) -> Callable[[RepairContext], RepairExecutionResult] | None:
        entry = self._executors.get(issue_code.strip().upper())
        return entry[1] if entry is not None else None

    def execute(self, context: RepairContext) -> RepairExecutionResult:
        lookup_key = (
            (context.action.executor_ref or context.action.issue_code).strip().upper()
        )
        entry = self._executors.get(lookup_key)
        if entry is None:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor="unregistered",
                status=RepairStatus.MANUAL,
                message="没有注册该问题类型的安全修复执行器。",
                target_refs=list(context.action.target_refs),
            )
        name, executor = entry
        before = _digest(context.state)
        # 在隔离副本上执行。只有回执、授权范围和状态均通过验证后才提交，
        # 避免执行器越权或异常时留下半写入状态。
        working_state = copy.deepcopy(context.state)
        working_context = RepairContext(
            action=context.action,
            finding=context.finding,
            state=working_state,
            round_index=context.round_index,
            metadata=dict(context.metadata),
        )
        try:
            result = executor(working_context)
            if not isinstance(result, RepairExecutionResult):
                raise TypeError("执行器必须返回 RepairExecutionResult")
            # 不允许执行器伪造 action/code 或越权修改目标范围。
            if (
                result.action_id != context.action.action_id
                or result.issue_code != context.action.issue_code
            ):
                raise ValueError("执行回执与计划动作不匹配")
            allowed = set(context.action.target_refs)
            modified = set(result.modified_refs)
            if not all(_within_repair_scope(ref, allowed) for ref in modified):
                result.status = RepairStatus.REJECTED
                result.message = "修复越过授权目标范围，已拒绝该回执。"
                result.modified_refs = sorted(modified)
            result.executor = name
            result.target_refs = list(context.action.target_refs)
            result.before_digest = result.before_digest or before
            if result.status == RepairStatus.REPAIRED and not result.modified_refs:
                result.status = RepairStatus.NO_CHANGE
                result.message = "执行器未报告任何目标范围内的实际修改。"
            if result.status == RepairStatus.REPAIRED:
                original_domain = getattr(context.state, "domain", None)
                working_domain = getattr(working_state, "domain", None)
                if original_domain is None or working_domain is None:
                    raise ValueError("无法提交修复：工作流状态缺少 domain")
                committed = False
                for field_name in (
                    "parsed_script",
                    "shot_sequence",
                    "fragment_sequence",
                    "instructions",
                ):
                    if not (
                        hasattr(original_domain, field_name)
                        and hasattr(working_domain, field_name)
                    ):
                        continue
                    original_value = getattr(original_domain, field_name)
                    working_value = getattr(working_domain, field_name)
                    if working_value != original_value:
                        # 优先走 DomainState 的视图 setter，使 FilmPlan 与缓存视图保持同步。
                        setattr(original_domain, field_name, working_value)
                        committed = True
                if not committed:
                    raise ValueError("无法提交修复：domain 不支持产物写回")
            result.after_digest = _digest(context.state)
            return result
        except Exception as exc:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=name,
                status=RepairStatus.FAILED,
                message=f"修复执行失败：{type(exc).__name__}: {exc}",
                target_refs=list(context.action.target_refs),
                before_digest=before,
                after_digest=_digest(context.state),
            )


def _resolve_action_finding(
    action: RepairAction, findings_by_code: dict[str, list[SemanticFinding]]
) -> SemanticFinding | None:
    """按 issue_code 与目标引用精确匹配审查证据，避免同码多问题只修最后一条。"""
    candidates = findings_by_code.get(action.issue_code, [])
    if not candidates:
        return None
    action_refs = set(action.target_refs)
    for finding in candidates:
        finding_refs = set(finding.source_refs) | set(finding.target_refs)
        if finding_refs == action_refs:
            return finding
    if len(candidates) == 1:
        return candidates[0]
    for finding in candidates:
        finding_refs = set(finding.source_refs) | set(finding.target_refs)
        if finding_refs and finding_refs.issubset(action_refs):
            return finding
    return None


def execute_repair_plan(
    plan: dict[str, Any],
    findings: list[SemanticFinding],
    state: Any,
    registry: RepairExecutorRegistry,
    *,
    round_index: int,
) -> list[RepairExecutionResult]:
    findings_by_code: dict[str, list[SemanticFinding]] = {}
    for finding in findings:
        findings_by_code.setdefault(finding.code, []).append(finding)
    results: list[RepairExecutionResult] = []
    for round_data in plan.get("rounds", []):
        for action_data in round_data.get("actions", []):
            action = RepairAction.model_validate(action_data)
            finding = _resolve_action_finding(action, findings_by_code)
            if finding is None:
                results.append(
                    RepairExecutionResult(
                        action_id=action.action_id,
                        issue_code=action.issue_code,
                        executor="registry",
                        status=RepairStatus.REJECTED,
                        message="反思动作找不到对应审查证据，拒绝执行。",
                        target_refs=list(action.target_refs),
                    )
                )
                continue
            results.append(
                registry.execute(RepairContext(action, finding, state, round_index))
            )
    return results
