"""结构化修复状态机：RepairState、预算、轮次规划与复审裁决（纯领域逻辑）。"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from penshot.core.domain.quality_loop.finding_codes import resolve_route
from penshot.core.domain.quality_loop.finding_normalization import (
    normalize_finding,
    spec_for_code,
)
from penshot.core.domain.quality_loop.models import ReviewSeverity, SemanticFinding

_SEVERITY_RANK = {
    ReviewSeverity.INFO: 0,
    ReviewSeverity.WARNING: 1,
    ReviewSeverity.BLOCKING: 2,
}
_HISTORY_LIMIT = 50
_STAGE_ORDER = ("parse_script", "segment_shot", "split_video", "convert_prompt")
_REBUILD_FROM_BY_STAGE = {
    "split_video": "convert_prompt",
    "segment_shot": "split_video",
    "parse_script": "segment_shot",
}


class RepairBudgetState(BaseModel):
    """修复周期预算（上限 + 已用）。"""

    max_rounds: int = 3
    max_actions: int = 12
    max_attempts_per_finding: int = 2
    max_elapsed_seconds: float = 300.0
    max_tokens: int = 20000
    used_rounds: int = 0
    used_actions: int = 0
    used_tokens: int = 0
    tokens_estimated: bool = False


class RepairState(BaseModel):
    """挂在 DomainState 上的结构化修复状态机。"""

    cycle_id: str = ""
    phase: Literal["idle", "planned", "applied", "rebuilding", "reauditing", "done"] = (
        "idle"
    )
    round_index: int = 0
    budget: RepairBudgetState = Field(default_factory=RepairBudgetState)
    started_at: float = Field(default_factory=time.time)
    open_findings: list[dict[str, Any]] = Field(default_factory=list)
    ledger: dict[str, dict[str, Any]] = Field(default_factory=dict)
    history: list[dict[str, Any]] = Field(default_factory=list)
    baseline_snapshot: dict[str, Any] | None = None
    pending_round: dict[str, Any] | None = None
    rebuild_pending: bool = False
    rebuild_from: str | None = None
    reaudit_pending: bool = False
    stop_reason: str | None = None
    human_continue_no_progress: int = 0


@dataclass
class RepairPlan:
    """规划结果：一轮动作或需要人工处理的说明。"""

    round: dict[str, Any] | None = None
    manual_findings: list[SemanticFinding] = field(default_factory=list)
    reason: str | None = None
    stage: str | None = None


def severity_rank(severity: ReviewSeverity | str) -> int:
    value = (
        severity
        if isinstance(severity, ReviewSeverity)
        else ReviewSeverity(str(severity))
    )
    return _SEVERITY_RANK[value]


def budget_exhausted_reason(
    repair_state: RepairState, *, now: float | None = None
) -> str | None:
    """返回首个超限预算项；未超限返回 None。"""
    budget = repair_state.budget
    current = time.time() if now is None else now
    if budget.max_rounds >= 0 and repair_state.round_index >= budget.max_rounds:
        return "max_rounds"
    if budget.max_actions >= 0 and budget.used_actions >= budget.max_actions:
        return "max_actions"
    if budget.max_tokens >= 0 and budget.used_tokens >= budget.max_tokens:
        return "max_tokens"
    if (
        budget.max_elapsed_seconds >= 0
        and current - repair_state.started_at >= budget.max_elapsed_seconds
    ):
        return "max_elapsed_seconds"
    return None


def rebuild_budget_exhausted_reason(
    repair_state: RepairState, *, now: float | None = None
) -> str | None:
    """返回重建已提交轮次时的运行时超限项；轮次/动作配额已被该轮消耗属正常终态。"""
    budget = repair_state.budget
    current = time.time() if now is None else now
    if budget.max_tokens >= 0 and budget.used_tokens >= budget.max_tokens:
        return "max_tokens"
    if (
        budget.max_elapsed_seconds >= 0
        and current - repair_state.started_at >= budget.max_elapsed_seconds
    ):
        return "max_elapsed_seconds"
    return None


def record_tokens(
    repair_state: RepairState, tokens: int, *, estimated: bool = False
) -> None:
    repair_state.budget.used_tokens += max(0, int(tokens))
    if estimated:
        repair_state.budget.tokens_estimated = True


def repair_elapsed_seconds(
    repair_state: RepairState, *, now: float | None = None
) -> float:
    current = time.time() if now is None else now
    return round(max(0.0, current - repair_state.started_at), 3)


def repair_state_summary(repair_state: RepairState) -> dict[str, Any]:
    """写入审计元数据的精简摘要（不含完整 patch 正文）。"""
    return {
        "cycle_id": repair_state.cycle_id,
        "phase": repair_state.phase,
        "round_index": repair_state.round_index,
        "budget": repair_state.budget.model_dump(),
        "elapsed_seconds": repair_elapsed_seconds(repair_state),
        "stop_reason": repair_state.stop_reason,
        "rebuild_pending": repair_state.rebuild_pending,
        "rebuild_from": repair_state.rebuild_from,
        "reaudit_pending": repair_state.reaudit_pending,
        "pending_round": (
            {
                "round_id": repair_state.pending_round.get("round_id"),
                "round_index": repair_state.pending_round.get("round_index"),
                "stage": repair_state.pending_round.get("stage"),
                "status": repair_state.pending_round.get("status"),
                "expected_revision": repair_state.pending_round.get(
                    "expected_revision"
                ),
                "rebuild_from": repair_state.pending_round.get("rebuild_from"),
                "actions": [
                    {
                        "action_id": action.get("action_id"),
                        "issue_code": action.get("issue_code"),
                        "executor_kind": action.get("executor_kind"),
                        "executor_ref": action.get("executor_ref"),
                        "target_refs": list(action.get("target_refs") or []),
                    }
                    for action in (repair_state.pending_round.get("actions") or [])
                ],
            }
            if repair_state.pending_round
            else None
        ),
        "ledger_count": len(repair_state.ledger),
        "history_count": len(repair_state.history),
    }


def _normalize_findings(findings: list[SemanticFinding]) -> list[SemanticFinding]:
    indexed: dict[str, SemanticFinding] = {}
    order: list[str] = []
    for finding in findings:
        item = normalize_finding(finding)
        key = item.fingerprint
        existing = indexed.get(key)
        if existing is None:
            indexed[key] = item
            order.append(key)
            continue
        new_rank = severity_rank(item.severity)
        old_rank = severity_rank(existing.severity)
        if new_rank > old_rank or (
            new_rank == old_rank and item.confidence > existing.confidence
        ):
            indexed[key] = item
    return [indexed[key] for key in order]


def _reset_for_new_cycle(
    repair_state: RepairState,
    *,
    now: float,
    budget_limits: Mapping[str, Any] | None,
) -> None:
    repair_state.cycle_id = f"repair_{uuid.uuid4().hex[:12]}"
    repair_state.phase = "idle"
    repair_state.round_index = 0
    repair_state.started_at = now
    repair_state.open_findings = []
    repair_state.ledger = {}
    repair_state.baseline_snapshot = None
    repair_state.pending_round = None
    repair_state.rebuild_pending = False
    repair_state.rebuild_from = None
    repair_state.reaudit_pending = False
    repair_state.stop_reason = None
    repair_state.human_continue_no_progress = 0
    if budget_limits:
        for key, value in budget_limits.items():
            if hasattr(repair_state.budget, key) and value is not None:
                setattr(repair_state.budget, key, value)
    repair_state.budget.used_rounds = 0
    repair_state.budget.used_actions = 0
    repair_state.budget.used_tokens = 0
    repair_state.budget.tokens_estimated = False


def _select_stage(semantic_findings: list[SemanticFinding]) -> str | None:
    stages = [
        spec_for_code(finding.code).stage
        for finding in semantic_findings
        if spec_for_code(finding.code).stage in _STAGE_ORDER
    ]
    if not stages:
        return None
    return min(stages, key=_STAGE_ORDER.index)


def _stage_targets(
    *,
    stage: str,
    stage_targets: Mapping[str, list[str]] | None,
    valid_targets: set[str] | None,
) -> tuple[set[str] | None, list[str]]:
    if stage_targets is not None:
        ordered = [str(item) for item in (stage_targets.get(stage) or [])]
        return set(ordered), ordered
    if valid_targets is not None:
        ordered = sorted(str(item) for item in valid_targets)
        return set(ordered), ordered
    return None, []


def _split_closure_refs(
    planned_actions: list[dict[str, Any]], ordered_targets: list[str]
) -> set[str]:
    index_by_id = {target_id: index for index, target_id in enumerate(ordered_targets)}
    closure: set[str] = set()
    for action in planned_actions:
        for ref in action.get("target_refs") or []:
            index = index_by_id.get(str(ref))
            if index is None:
                continue
            if index > 0:
                closure.add(ordered_targets[index - 1])
            if index + 1 < len(ordered_targets):
                closure.add(ordered_targets[index + 1])
    return closure


def plan_repair_round(
    findings: list[SemanticFinding],
    repair_state: RepairState,
    *,
    expected_revision: int,
    llm_enabled: bool,
    valid_targets: set[str] | None = None,
    stage_targets: Mapping[str, list[str]] | None = None,
    baseline_snapshot: dict[str, Any] | None = None,
    now: float | None = None,
    registry: Any | None = None,
    budget_limits: Mapping[str, Any] | None = None,
    stage: str | None = None,
    include_rule: bool = False,
) -> RepairPlan:
    """按最早可行动阶段与预算生成一轮受约束修复动作。"""
    current_time = time.time() if now is None else now
    normalized = _normalize_findings(findings)
    actionable_kinds = {"semantic"}
    if include_rule:
        actionable_kinds.update({"rule", "rebuild"})
    semantic_findings = [
        finding
        for finding in normalized
        if spec_for_code(finding.code).repair_kind in actionable_kinds
    ]
    if not semantic_findings:
        return RepairPlan(reason="no_actionable_findings")

    candidate_stages: list[str] = []
    if stage is not None:
        candidate_stages = [stage]
    else:
        stage_names: set[str] = set()
        for finding in semantic_findings:
            stage_name = spec_for_code(finding.code).stage
            if stage_name is not None and stage_name in _STAGE_ORDER:
                stage_names.add(stage_name)
        candidate_stages = sorted(stage_names, key=_STAGE_ORDER.index)
    if not candidate_stages:
        return RepairPlan(
            manual_findings=semantic_findings,
            reason="unsupported_stage",
        )
    first_stage = candidate_stages[0]
    first_stage_findings = [
        finding
        for finding in semantic_findings
        if spec_for_code(finding.code).stage == first_stage
    ]
    if not first_stage_findings:
        return RepairPlan(
            manual_findings=semantic_findings,
            reason="unsupported_stage",
            stage=first_stage,
        )

    # phase=reauditing 且 pending 已清空，表示复审裁决要求继续同一修复周期
    in_progress = repair_state.phase in {"planned", "applied", "rebuilding"} or (
        repair_state.phase == "reauditing" and repair_state.pending_round is not None
    )
    if in_progress:
        return RepairPlan(
            manual_findings=first_stage_findings,
            reason="round_in_progress",
            stage=first_stage,
        )
    if (
        repair_state.phase == "done"
        and repair_state.stop_reason
        and repair_state.stop_reason != "passed"
    ):
        return RepairPlan(
            manual_findings=first_stage_findings,
            reason=repair_state.stop_reason,
            stage=first_stage,
        )

    if repair_state.phase in {"idle", "done"}:
        _reset_for_new_cycle(
            repair_state, now=current_time, budget_limits=budget_limits
        )

    budget_reason = budget_exhausted_reason(repair_state, now=current_time)
    if budget_reason:
        return RepairPlan(
            manual_findings=first_stage_findings,
            reason=f"budget_exhausted:{budget_reason}",
            stage=first_stage,
        )

    manual_findings: list[SemanticFinding] = []
    manual_reason: str | None = None
    chosen_stage: str | None = None
    planned_actions: list[dict[str, Any]] = []
    planned_targets: list[dict[str, Any]] = []
    ordered_targets: list[str] = []
    next_round = repair_state.round_index + 1
    budget = repair_state.budget

    for candidate_stage in candidate_stages:
        stage_findings = [
            finding
            for finding in semantic_findings
            if spec_for_code(finding.code).stage == candidate_stage
        ]
        if not stage_findings:
            continue
        if include_rule:
            rebuild_findings = [
                finding
                for finding in stage_findings
                if spec_for_code(finding.code).repair_kind == "rebuild"
            ]
            rule_findings = [
                finding
                for finding in stage_findings
                if spec_for_code(finding.code).repair_kind == "rule"
            ]
            semantic_stage_findings = [
                finding
                for finding in stage_findings
                if spec_for_code(finding.code).repair_kind not in {"rule", "rebuild"}
            ]
            # 同阶段先规则后模型：规则/重建动作单独成轮，避免与 LLM patch 混用事务语义。
            groups: list[list[SemanticFinding]] = []
            if rebuild_findings:
                groups.append(rebuild_findings)
            if rule_findings:
                groups.append(rule_findings)
            if semantic_stage_findings:
                groups.append(semantic_stage_findings)
        else:
            groups = [stage_findings]

        allowed_targets, stage_ordered_targets = _stage_targets(
            stage=candidate_stage,
            stage_targets=stage_targets,
            valid_targets=valid_targets,
        )
        for group_findings in groups:
            group_actions: list[dict[str, Any]] = []
            group_targets: list[dict[str, Any]] = []
            group_manual: list[SemanticFinding] = []
            group_manual_reason: str | None = None
            for index, finding in enumerate(group_findings, start=1):
                spec = spec_for_code(finding.code)
                is_rule_channel = spec.repair_kind in {"rule", "rebuild"}
                if is_rule_channel:
                    if not include_rule:
                        group_manual.append(finding)
                        group_manual_reason = group_manual_reason or "not_routable"
                        continue
                    route = resolve_route(
                        finding, registry=registry, llm_enabled=llm_enabled
                    )
                    if route.executor_kind not in {"rule", "rebuild"}:
                        group_manual.append(finding)
                        group_manual_reason = group_manual_reason or (
                            route.manual_reason or "not_routable"
                        )
                        continue
                    action_refs = sorted(
                        {
                            ref
                            for ref in finding.target_refs + finding.source_refs
                            if ref
                        }
                    )
                    if not action_refs:
                        group_manual.append(finding)
                        group_manual_reason = (
                            group_manual_reason or "missing_target_refs"
                        )
                        continue
                    action_groups = [action_refs]
                    executor_ref = route.executor_ref or (
                        f"rebuild:{route.rebuild_from}"
                        if route.executor_kind == "rebuild"
                        else None
                    )
                else:
                    if not llm_enabled:
                        group_manual.append(finding)
                        group_manual_reason = (
                            group_manual_reason or "llm_repair_disabled"
                        )
                        continue
                    route = resolve_route(
                        finding, registry=registry, llm_enabled=llm_enabled
                    )
                    if route.executor_kind != "llm":
                        group_manual.append(finding)
                        group_manual_reason = group_manual_reason or (
                            route.manual_reason or "not_routable"
                        )
                        continue
                    if not finding.target_refs:
                        group_manual.append(finding)
                        group_manual_reason = (
                            group_manual_reason or "missing_target_refs"
                        )
                        continue
                    invalid_refs = [
                        ref
                        for ref in finding.target_refs
                        if allowed_targets is not None and ref not in allowed_targets
                    ]
                    if invalid_refs:
                        group_manual.append(finding)
                        group_manual_reason = (
                            group_manual_reason or "unresolved_target_refs"
                        )
                        continue
                    action_groups = [[target_ref] for target_ref in finding.target_refs]
                    executor_ref = route.executor_ref
                attempt = int(
                    (repair_state.ledger.get(finding.fingerprint) or {}).get(
                        "attempt", 0
                    )
                )
                if attempt >= budget.max_attempts_per_finding:
                    group_manual.append(finding)
                    group_manual_reason = (
                        group_manual_reason or "max_attempts_per_finding"
                    )
                    continue
                if budget.used_actions + len(group_actions) >= budget.max_actions:
                    group_manual.append(finding)
                    group_manual_reason = (
                        group_manual_reason or "budget_exhausted:max_actions"
                    )
                    continue

                finding_id = finding.finding_id or (
                    f"audit:{repair_state.cycle_id}:{next_round}:{index:03d}"
                )
                target_info = {
                    "fingerprint": finding.fingerprint,
                    "finding_id": finding_id,
                    "code": finding.code,
                    "severity": finding.severity.value,
                    "target_refs": list(finding.target_refs),
                    "source_refs": list(finding.source_refs),
                    "message": finding.message,
                    "expected": finding.expected or spec.description,
                    "evidence": dict(finding.evidence),
                    "source": finding.source,
                    "confidence": finding.confidence,
                }
                group_targets.append(target_info)
                for group_refs in action_groups:
                    if budget.used_actions + len(group_actions) >= budget.max_actions:
                        group_manual.append(finding)
                        group_manual_reason = (
                            group_manual_reason or "budget_exhausted:max_actions"
                        )
                        break
                    group_actions.append(
                        {
                            "action_id": (
                                f"repair:{repair_state.cycle_id}:{next_round}:"
                                f"{len(group_actions) + 1}"
                            ),
                            "issue_code": finding.code,
                            "executor_kind": route.executor_kind,
                            "executor_ref": executor_ref,
                            "target_stage": candidate_stage,
                            "target_refs": list(group_refs),
                            "finding_id": finding_id,
                            "fingerprint": finding.fingerprint,
                            "finding_ids": [finding_id],
                            "finding": finding.model_dump(mode="json"),
                            "instruction": finding.expected or spec.description,
                            "depends_on": [],
                        }
                    )
            if group_manual:
                manual_findings.extend(group_manual)
                manual_reason = manual_reason or group_manual_reason
            if group_actions:
                chosen_stage = candidate_stage
                planned_actions = group_actions
                planned_targets = group_targets
                ordered_targets = stage_ordered_targets
                break
        if chosen_stage is not None:
            break

    if chosen_stage is None:
        return RepairPlan(
            manual_findings=manual_findings or semantic_findings,
            reason=manual_reason or "no_actionable",
            stage=first_stage,
        )
    selected_stage = chosen_stage

    closure_refs = (
        _split_closure_refs(planned_actions, ordered_targets)
        if selected_stage == "split_video"
        else set()
    )
    authorized_refs = sorted(
        {ref for action in planned_actions for ref in (action.get("target_refs") or [])}
        | closure_refs
    )

    repair_state.round_index = next_round
    repair_state.budget.used_rounds = max(repair_state.budget.used_rounds, next_round)
    repair_state.phase = "planned"
    repair_state.stop_reason = None
    repair_state.open_findings = [
        finding.model_dump(mode="json") for finding in normalized
    ]
    if baseline_snapshot is not None:
        repair_state.baseline_snapshot = baseline_snapshot
    round_id = f"{repair_state.cycle_id}:{next_round}"
    rebuild_actions = [
        action for action in planned_actions if action.get("executor_kind") == "rebuild"
    ]
    rebuild_from = (
        str(
            rebuild_actions[0].get("target_stage")
            or str(rebuild_actions[0].get("executor_ref") or "").removeprefix(
                "rebuild:"
            )
        )
        if rebuild_actions
        else _REBUILD_FROM_BY_STAGE.get(selected_stage)
    )
    round_data: dict[str, Any] = {
        "round_id": round_id,
        "round_index": next_round,
        "stage": selected_stage,
        "expected_revision": int(expected_revision),
        "actions": planned_actions,
        "targets": planned_targets,
        "manual_findings": [
            finding.model_dump(mode="json") for finding in manual_findings
        ],
        "baseline_findings": [
            {
                "fingerprint": finding.fingerprint,
                "code": finding.code,
                "severity": finding.severity.value,
                "target_refs": list(finding.target_refs),
            }
            for finding in normalized
        ],
        "authorized_refs": authorized_refs,
        "closure_refs": sorted(closure_refs),
        "rebuild_from": rebuild_from,
        "rebuild_scope": [],
        "status": "planned",
        "created_at": current_time,
    }
    repair_state.pending_round = round_data
    return RepairPlan(
        round=round_data,
        manual_findings=manual_findings,
        reason=manual_reason if manual_findings else None,
        stage=selected_stage,
    )


def _index_findings(findings: list[SemanticFinding]) -> dict[str, SemanticFinding]:
    indexed: dict[str, SemanticFinding] = {}
    for finding in _normalize_findings(findings):
        indexed[finding.fingerprint] = finding
    return indexed


def evaluate_reaudit(
    pending_round: Mapping[str, Any],
    findings: list[SemanticFinding],
    *,
    deterministic_checks: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """按指纹对比旧目标与新审计结论，输出 resolved/persistent/introduced 分桶。"""
    old_targets = {
        str(target.get("fingerprint")): target
        for target in (pending_round.get("targets") or [])
        if target.get("fingerprint")
    }
    manual_targets = {
        str(target.get("fingerprint")): target
        for target in (pending_round.get("manual_findings") or [])
        if isinstance(target, Mapping) and target.get("fingerprint")
    }
    prior_targets = {
        str(target.get("fingerprint")): target
        for target in (pending_round.get("baseline_findings") or [])
        if isinstance(target, Mapping) and target.get("fingerprint")
    }
    baseline_targets = {**prior_targets, **manual_targets, **old_targets}
    assigned_targets = set(old_targets) | set(manual_targets)
    new_index = _index_findings(findings)
    checks = dict(
        deterministic_checks or pending_round.get("deterministic_checks") or {}
    )

    def _check_passed(fingerprint: str) -> tuple[bool, list[str]]:
        result = checks.get(fingerprint)
        if result is None:
            return True, []
        if isinstance(result, dict):
            failed = list(result.get("failed") or [])
            passed = bool(result.get("passed", not failed))
            return passed, failed
        return bool(result), [] if result else ["deterministic_check_failed"]

    resolved: list[str] = []
    persistent: list[str] = []
    severity_escalations: list[dict[str, Any]] = []
    failure_reasons: dict[str, str] = {}
    residual_warnings: list[str] = []

    for fingerprint, target in baseline_targets.items():
        check_passed, failed_checks = _check_passed(fingerprint)
        old_severity = str(target.get("severity") or "warning")
        new_finding = new_index.get(fingerprint)
        if new_finding is None:
            if check_passed:
                resolved.append(fingerprint)
            else:
                persistent.append(fingerprint)
                failure_reasons[fingerprint] = "deterministic_check_failed:" + ",".join(
                    failed_checks
                )
            continue
        old_rank = severity_rank(old_severity)
        new_rank = severity_rank(new_finding.severity)
        if new_rank < old_rank:
            if check_passed:
                resolved.append(fingerprint)
            else:
                persistent.append(fingerprint)
                failure_reasons[fingerprint] = "deterministic_check_failed:" + ",".join(
                    failed_checks
                )
        elif new_rank > old_rank:
            severity_escalations.append(
                {
                    "fingerprint": fingerprint,
                    "from": old_severity,
                    "to": new_finding.severity.value,
                }
            )
        elif (
            fingerprint in assigned_targets
            or new_finding.severity == ReviewSeverity.BLOCKING
        ):
            persistent.append(fingerprint)
        else:
            residual_warnings.append(fingerprint)

    authorized = set(pending_round.get("authorized_refs") or [])
    rebuild_from = pending_round.get("rebuild_from")
    rebuild_scope = set(pending_round.get("rebuild_scope") or [])
    introduced_in_target: list[str] = []
    introduced_in_rebuilt: list[str] = []
    introduced_outside: list[str] = []
    for fingerprint, finding in new_index.items():
        if fingerprint in baseline_targets:
            continue
        if finding.severity != ReviewSeverity.BLOCKING:
            residual_warnings.append(fingerprint)
            continue
        refs = set(finding.target_refs)
        finding_stage = spec_for_code(finding.code).stage
        in_rebuilt = bool(rebuild_scope and (refs & rebuild_scope or not refs))
        if rebuild_from and in_rebuilt and finding_stage == rebuild_from:
            introduced_in_rebuilt.append(fingerprint)
        elif (
            refs
            and refs.issubset(authorized)
            and not (rebuild_from and in_rebuilt and finding_stage == rebuild_from)
        ):
            introduced_in_target.append(fingerprint)
        elif in_rebuilt:
            introduced_in_rebuilt.append(fingerprint)
        else:
            introduced_outside.append(fingerprint)

    rollback_reasons: list[str] = []
    if introduced_in_target:
        rollback_reasons.append("introduced_in_target")
    if introduced_outside:
        rollback_reasons.append("introduced_outside")
    if severity_escalations:
        rollback_reasons.append("severity_escalated")

    if rollback_reasons:
        action = "rollback"
        reason = ",".join(rollback_reasons)
    elif not persistent and not introduced_in_rebuilt and not residual_warnings:
        action = "passed"
        reason = None
    else:
        action = "continue"
        if persistent:
            reason = "persistent_targets"
        elif introduced_in_rebuilt:
            reason = "rebuild_side_effect"
        else:
            reason = "residual_warning"

    return {
        "action": action,
        "reason": reason,
        "rollback_reasons": rollback_reasons,
        "resolved": resolved,
        "persistent": persistent,
        "introduced_in_target": introduced_in_target,
        "introduced_in_rebuilt": introduced_in_rebuilt,
        "introduced_outside": introduced_outside,
        "severity_escalations": severity_escalations,
        "residual_warnings": residual_warnings,
        "failure_reasons": failure_reasons,
        "open_findings": [
            finding.model_dump(mode="json") for finding in new_index.values()
        ],
    }


def apply_verdict_to_state(
    repair_state: RepairState,
    pending_round: Mapping[str, Any],
    verdict: Mapping[str, Any],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """把复审批复写入账本与历史，并返回历史条目。"""
    current_time = time.time() if now is None else now
    targets = pending_round.get("targets") or []
    resolved = set(verdict.get("resolved") or [])
    persistent = set(verdict.get("persistent") or [])
    failure_reasons = dict(verdict.get("failure_reasons") or {})
    rolled_back = verdict.get("action") == "rollback"
    for target in targets:
        fingerprint = str(target.get("fingerprint") or "")
        if not fingerprint:
            continue
        entry = dict(repair_state.ledger.get(fingerprint) or {})
        entry.setdefault("code", target.get("code"))
        entry.setdefault("target_refs", list(target.get("target_refs") or []))
        entry.setdefault("attempt", 1)
        if rolled_back:
            entry["outcome"] = "rolled_back"
            entry["failure_reason"] = verdict.get("reason")
        elif fingerprint in resolved:
            entry["outcome"] = "resolved"
            entry["failure_reason"] = None
        elif fingerprint in persistent:
            entry["outcome"] = "persistent"
            entry["failure_reason"] = failure_reasons.get(fingerprint)
        else:
            entry["outcome"] = "persistent"
        repair_state.ledger[fingerprint] = entry
    history_entry = {
        "round_index": pending_round.get("round_index"),
        "round_id": pending_round.get("round_id"),
        "outcome": verdict.get("action"),
        "reason": verdict.get("reason"),
        "resolved": list(verdict.get("resolved") or []),
        "persistent": list(verdict.get("persistent") or []),
        "introduced_in_target": list(verdict.get("introduced_in_target") or []),
        "introduced_in_rebuilt": list(verdict.get("introduced_in_rebuilt") or []),
        "introduced_outside": list(verdict.get("introduced_outside") or []),
        "severity_escalations": list(verdict.get("severity_escalations") or []),
        "failure_reasons": failure_reasons,
        "tokens": repair_state.budget.used_tokens,
        "elapsed_seconds": repair_elapsed_seconds(repair_state, now=current_time),
        "timestamp": current_time,
    }
    repair_state.history.append(history_entry)
    if len(repair_state.history) > _HISTORY_LIMIT:
        repair_state.history = repair_state.history[-_HISTORY_LIMIT:]
    return history_entry


__all__ = [
    "RepairBudgetState",
    "RepairPlan",
    "RepairState",
    "apply_verdict_to_state",
    "budget_exhausted_reason",
    "evaluate_reaudit",
    "plan_repair_round",
    "rebuild_budget_exhausted_reason",
    "record_tokens",
    "repair_elapsed_seconds",
    "repair_state_summary",
    "severity_rank",
]
