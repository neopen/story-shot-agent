"""审计节点内的结构化修复：Finding 收集、复审裁决、规划与人工上下文。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from penshot.core.domain.quality_loop.finding_codes import (
    UNCLASSIFIED_CODE,
    normalize_code,
)
from penshot.core.domain.quality_loop.finding_normalization import (
    finding_from_violation,
    normalize_finding,
    spec_for_code,
)
from penshot.core.domain.quality_loop.models import ReviewSeverity, SemanticFinding
from penshot.core.domain.quality_loop.repair_executors import (
    RepairExecutorRegistry,
    RepairStatus,
    execute_repair_plan,
)
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    apply_verdict_to_state,
    evaluate_reaudit,
    plan_repair_round,
    repair_elapsed_seconds,
    repair_state_summary,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import info, warning

_STAGE_LABEL = "提示词转换"
_SUGGESTED_ACTIONS = ["REPAIR", "RETRY", "APPROVE", "CONTINUE", "ABORT"]


def _is_untargeted_warning(finding: SemanticFinding) -> bool:
    """无可定位目标的非阻断提示属于残余告警，不进入自动修复基线。"""
    if finding.severity == ReviewSeverity.BLOCKING:
        return False
    if finding.target_refs or finding.source_refs:
        return False
    return spec_for_code(finding.code).repair_kind in {"semantic", "rule", "rebuild"}


def collect_audit_findings(result: Any) -> list[SemanticFinding]:
    """汇总本次审计的 Finding：LLM 归一化结果优先，规则违规补齐。"""
    metadata = getattr(result, "metadata", None) or {}
    ordered: list[str] = []
    by_fp: dict[str, SemanticFinding] = {}

    def _add(finding: SemanticFinding) -> None:
        if _is_untargeted_warning(finding):
            return
        if finding.severity == ReviewSeverity.INFO:
            return
        key = finding.fingerprint
        if key not in by_fp:
            by_fp[key] = finding
            ordered.append(key)

    for raw in metadata.get("llm_findings") or []:
        try:
            if isinstance(raw, dict):
                payload = dict(raw)
                payload.setdefault("source", "llm_audit")
                finding = normalize_finding(payload)
            elif isinstance(raw, SemanticFinding):
                finding = normalize_finding(raw, source=raw.source or "llm_audit")
            else:
                continue
        except Exception:
            continue
        _add(finding)

    for violation in getattr(result, "violations", None) or []:
        code = normalize_code(getattr(violation, "issue_code", ""))
        if code == UNCLASSIFIED_CODE:
            continue
        try:
            finding = finding_from_violation(violation)
        except Exception:
            continue
        _add(finding)
    return [by_fp[key] for key in ordered]


def sync_repair_expected_revision(state: WorkflowState) -> None:
    """审计报告写入会 bump revision；规划完成后同步 pending 的预期版本与基线快照。"""
    repair_state = state.domain.repair_state
    pending = repair_state.pending_round
    if not pending or pending.get("status") != "planned":
        return
    pending["expected_revision"] = state.domain.current_revision()
    snapshot = state.domain.snapshot_film_plan()
    if snapshot is not None:
        repair_state.baseline_snapshot = snapshot


def _serialize_findings(findings: list[SemanticFinding]) -> list[dict[str, Any]]:
    return [finding.model_dump(mode="json") for finding in findings]


def _budget_limits(state: WorkflowState) -> dict[str, Any] | None:
    config = state.input.user_config
    if config is None:
        return None
    return {
        "max_rounds": getattr(config, "repair_max_rounds", None),
        "max_actions": getattr(config, "repair_max_actions", None),
        "max_attempts_per_finding": getattr(
            config, "repair_max_attempts_per_finding", None
        ),
        "max_elapsed_seconds": getattr(config, "repair_max_elapsed_seconds", None),
        "max_tokens": getattr(config, "repair_max_tokens", None),
    }


def _manual_entries(
    findings: list[SemanticFinding], reason: str
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for finding in findings:
        fragment_id = next(
            (ref for ref in finding.target_refs if ref.startswith("frag_")),
            finding.target_refs[0] if finding.target_refs else "",
        )
        entries.append(
            {
                "stage": _STAGE_LABEL,
                "issue_code": finding.code,
                "fragment_id": fragment_id,
                "reason": reason,
            }
        )
    return entries


def _append_manual_entries(
    result: Any, findings: list[SemanticFinding], reason: str
) -> None:
    if not findings:
        return
    metadata = result.metadata if isinstance(result.metadata, dict) else None
    if metadata is None:
        return
    existing = list(metadata.get("requires_manual_fix") or [])
    known = {
        (item.get("issue_code"), item.get("fragment_id"), item.get("reason"))
        for item in existing
        if isinstance(item, dict)
    }
    for entry in _manual_entries(findings, reason):
        key = (entry["issue_code"], entry["fragment_id"], entry["reason"])
        if key not in known:
            existing.append(entry)
            known.add(key)
    metadata["requires_manual_fix"] = existing[:50]


def _attempted_patches(repair_state: RepairState) -> list[dict[str, Any]]:
    patches: list[dict[str, Any]] = []
    for fingerprint, entry in repair_state.ledger.items():
        if not isinstance(entry, dict):
            continue
        patches.append(
            {
                "fingerprint": fingerprint,
                "code": entry.get("code"),
                "target_refs": list(entry.get("target_refs") or []),
                "attempt": entry.get("attempt", 0),
                "outcome": entry.get("outcome"),
                "patch_digest": entry.get("patch_digest"),
                "patch_summary": entry.get("patch_summary"),
                "failure_reason": entry.get("failure_reason"),
            }
        )
    return patches


def _mark_manual(
    state: WorkflowState,
    result: Any,
    repair_state: RepairState,
    findings: list[SemanticFinding],
    *,
    reason: str,
    stop_reason: str,
    message: str,
) -> None:
    state.execution.needs_human_review = True
    state.execution.human_intervention_info = {
        **(state.execution.human_intervention_info or {}),
        "reason": reason,
        "stop_reason": stop_reason,
        "open_findings": [
            {
                "code": finding.code,
                "target_refs": list(finding.target_refs),
                "source_refs": list(finding.source_refs),
                "evidence": dict(finding.evidence),
                "expected": finding.expected,
                "severity": finding.severity.value,
                "fingerprint": finding.fingerprint,
            }
            for finding in findings
        ],
        "attempted_patches": _attempted_patches(repair_state),
        "suggested_actions": list(_SUGGESTED_ACTIONS),
        "tokens_used": repair_state.budget.used_tokens,
        "tokens_estimated": repair_state.budget.tokens_estimated,
        "elapsed_seconds": repair_elapsed_seconds(repair_state),
        "message": message,
    }
    _append_manual_entries(result, findings, stop_reason)
    if isinstance(getattr(result, "metadata", None), dict):
        result.metadata["repair_status"] = "manual_required"
    info(f"结构化修复转人工: reason={reason}, stop_reason={stop_reason}")


def _has_actionable_findings(findings: list[SemanticFinding]) -> bool:
    return any(
        spec_for_code(finding.code).repair_kind in {"semantic", "rule", "rebuild"}
        for finding in findings
    )


def _finalize_failed_round(
    state: WorkflowState,
    result: Any,
    repair_state: RepairState,
    pending: dict[str, Any],
    findings: list[SemanticFinding],
) -> None:
    reason = str(pending.get("failure_reason") or pending.get("status") or "failed")
    detail = pending.get("failure_detail")
    first_action = next(iter(pending.get("actions") or []), {})
    default_kind = str(first_action.get("executor_kind") or "llm")
    default_ref = str(first_action.get("executor_ref") or "llm:convert_prompt")
    for target in pending.get("targets") or []:
        fingerprint = str(target.get("fingerprint") or "")
        if not fingerprint:
            continue
        entry = dict(repair_state.ledger.get(fingerprint) or {})
        entry.setdefault("code", target.get("code"))
        entry.setdefault("target_refs", list(target.get("target_refs") or []))
        entry.setdefault("attempt", 0)
        entry.setdefault("executor_kind", default_kind)
        entry.setdefault("executor_ref", default_ref)
        entry["outcome"] = "failed"
        entry["failure_reason"] = reason
        repair_state.ledger[fingerprint] = entry
    repair_state.history.append(
        {
            "round_index": pending.get("round_index"),
            "round_id": pending.get("round_id"),
            "outcome": "failed",
            "reason": reason,
            "failure_detail": detail,
            "timestamp": time.time(),
        }
    )
    repair_state.history = repair_state.history[-50:]
    repair_state.pending_round = None
    repair_state.baseline_snapshot = None
    repair_state.rebuild_pending = False
    repair_state.rebuild_from = None
    repair_state.reaudit_pending = False
    repair_state.phase = "done"
    repair_state.stop_reason = reason
    repair_state.open_findings = _serialize_findings(findings)
    result.metadata["structured_repair_failure"] = {
        "round_id": pending.get("round_id"),
        "reason": reason,
        "detail": detail,
    }
    _mark_manual(
        state,
        result,
        repair_state,
        findings,
        reason="llm_repair_failed",
        stop_reason=reason,
        message=f"LLM 修复执行失败（{reason}），已停止自动重试并转人工确认。",
    )


def _stage_targets(state: WorkflowState) -> dict[str, list[str]]:
    instructions = state.domain.instructions
    fragment_sequence = state.domain.fragment_sequence
    shot_sequence = state.domain.shot_sequence
    parsed_script = state.domain.parsed_script
    element_ids: list[str] = []
    if parsed_script is not None:
        for scene in parsed_script.scenes:
            for element in sorted(scene.elements, key=lambda item: item.sequence):
                element_ids.append(element.id)
    return {
        "parse_script": element_ids,
        "segment_shot": (
            [shot.id for shot in shot_sequence.shots]
            if shot_sequence is not None
            else []
        ),
        "convert_prompt": (
            [fragment.fragment_id for fragment in instructions.fragments]
            if instructions is not None
            else []
        ),
        "split_video": (
            [fragment.id for fragment in fragment_sequence.fragments]
            if fragment_sequence is not None
            else []
        ),
    }


def _llm_rule_finding_repairable(
    state: WorkflowState, finding: SemanticFinding
) -> bool:
    """LLM 给出的规则码仅在确定性阶段确有修复路径时进入规则动作。"""
    spec = spec_for_code(finding.code)
    if finding.source != "llm_audit" or spec.repair_kind != "rule":
        return True
    if spec.stage != "convert_prompt":
        return True
    instructions = getattr(state.domain, "instructions", None)
    if instructions is None:
        return False
    target_ids = set(finding.target_refs)
    targets = [
        fragment
        for fragment in instructions.fragments
        if fragment.fragment_id in target_ids
    ]
    if not targets:
        return False
    code = finding.code
    if code == "PROMPT_SILHOUETTE_CONFLICT":
        from penshot.providers.model_adapter.quality_gate import (
            find_silhouette_detail_matches,
        )

        return any(
            find_silhouette_detail_matches(fragment.prompt or "")
            for fragment in targets
        )
    if code in {"PROMPT_CONTRADICTORY", "STYLE_LIGHTING_CONFLICT"}:
        return False
    if code in {"PROMPT_TOO_LONG", "PROMPT_TOO_SHORT"}:
        from penshot.core.domain.prompt_length import count_prompt_units

        config = state.input.user_config
        max_threshold = int(getattr(config, "prompt_length_max_threshold", 220))
        min_threshold = int(getattr(config, "prompt_length_min_threshold", 10))
        if code == "PROMPT_TOO_LONG":
            return any(
                count_prompt_units(fragment.prompt or "") > max_threshold
                for fragment in targets
            )
        return any(
            count_prompt_units(fragment.prompt or "") < min_threshold
            for fragment in targets
        )
    return code in {
        "SHOT_TYPE_PROMPT_MISMATCH",
        "AUDIO_DIALOGUE_RATE_EXCEEDED",
        "PROMPT_SHOT_PHRASE_CONFLICT",
    }


def _partition_repairable_findings(
    state: WorkflowState, findings: list[SemanticFinding]
) -> tuple[list[SemanticFinding], list[SemanticFinding]]:
    repairable: list[SemanticFinding] = []
    skipped: list[SemanticFinding] = []
    for finding in findings:
        if _llm_rule_finding_repairable(state, finding):
            repairable.append(finding)
        else:
            skipped.append(finding)
    return repairable, skipped


def _plan_next_round(
    state: WorkflowState,
    result: Any,
    repair_state: RepairState,
    findings: list[SemanticFinding],
    *,
    llm_enabled: bool,
    registry: RepairExecutorRegistry | None = None,
) -> None:
    repairable_findings, skipped_findings = _partition_repairable_findings(
        state, findings
    )
    if skipped_findings:
        _append_manual_entries(result, skipped_findings, "rule_repair_not_applicable")
    plan = plan_repair_round(
        repairable_findings,
        repair_state,
        expected_revision=state.domain.current_revision(),
        llm_enabled=llm_enabled,
        stage_targets=_stage_targets(state),
        baseline_snapshot=state.domain.snapshot_film_plan(),
        now=time.time(),
        registry=registry,
        budget_limits=_budget_limits(state),
        include_rule=True,
    )
    if plan.round is not None:
        if plan.manual_findings:
            _append_manual_entries(
                result,
                plan.manual_findings,
                plan.reason or "manual_required",
            )
        result.metadata["repair_state"] = repair_state_summary(repair_state)
        info(
            f"结构化修复规划完成: stage={plan.stage}, "
            f"round={plan.round['round_index']}, "
            f"actions={len(plan.round['actions'])}"
        )
        return

    repair_state.pending_round = None
    repair_state.open_findings = _serialize_findings(findings)
    if plan.reason == "no_actionable_findings":
        if repair_state.cycle_id:
            repair_state.phase = "done"
            repair_state.baseline_snapshot = None
            repair_state.stop_reason = (
                repair_state.stop_reason
                if repair_state.stop_reason == "passed"
                else None
            )
            result.metadata["repair_state"] = repair_state_summary(repair_state)
        return

    reason = plan.reason or "manual_required"
    repair_state.phase = "done"
    repair_state.baseline_snapshot = None
    repair_state.rebuild_pending = False
    repair_state.rebuild_from = None
    repair_state.reaudit_pending = False
    repair_state.stop_reason = reason
    repair_state.history.append(
        {
            "round_index": repair_state.round_index,
            "outcome": "manual_required",
            "reason": reason,
            "timestamp": time.time(),
        }
    )
    repair_state.history = repair_state.history[-50:]
    manual_findings = plan.manual_findings or findings
    _append_manual_entries(result, manual_findings, reason)
    _mark_manual(
        state,
        result,
        repair_state,
        manual_findings,
        reason="llm_repair_manual_required",
        stop_reason=reason,
        message=(
            "结构化修复无法继续自动执行（"
            f"{reason}），已保留 Finding 清单与尝试账本，等待人工决定。"
        ),
    )
    result.metadata["repair_state"] = repair_state_summary(repair_state)


def apply_fidelity_repair_cycle(
    state: WorkflowState,
    result: Any,
    findings: list[SemanticFinding],
    registry: RepairExecutorRegistry,
    *,
    audit_fn: Callable[[WorkflowState], list[SemanticFinding]],
) -> dict[str, Any]:
    """用统一 RepairState 账本执行忠实度确定性修复，替代节点内专用循环。"""
    del result
    repair_state = state.domain.repair_state
    baseline_snapshot = state.domain.snapshot_film_plan()
    plan = plan_repair_round(
        findings,
        repair_state,
        expected_revision=state.domain.current_revision(),
        llm_enabled=False,
        stage_targets={},
        baseline_snapshot=baseline_snapshot,
        now=time.time(),
        registry=registry,
        budget_limits=_budget_limits(state),
        include_rule=True,
    )
    if plan.round is None:
        reason = plan.reason or "no_safe_repair_action"
        repair_state.pending_round = None
        repair_state.baseline_snapshot = None
        repair_state.phase = "done"
        repair_state.stop_reason = reason
        repair_state.rebuild_pending = False
        repair_state.rebuild_from = None
        repair_state.reaudit_pending = False
        repair_state.open_findings = _serialize_findings(findings)
        repair_state.history.append(
            {
                "round_index": repair_state.round_index,
                "outcome": "human_review_required",
                "reason": reason,
                "timestamp": time.time(),
            }
        )
        repair_state.history = repair_state.history[-50:]
        unresolved = sorted(
            {
                finding.code
                for finding in (plan.manual_findings or findings)
                if finding.severity == ReviewSeverity.BLOCKING
            }
        )
        return {
            "status": "human_review_required",
            "stop_reason": reason,
            "actions_executed": 0,
            "execution_results": [],
            "unresolved_issue_codes": unresolved,
            "manual_findings": [
                finding.model_dump(mode="json")
                for finding in (plan.manual_findings or findings)
            ],
        }

    round_data = plan.round
    action_results = execute_repair_plan(
        {"rounds": [{"actions": round_data["actions"]}]},
        findings,
        state,
        registry,
        round_index=int(round_data["round_index"]),
    )
    repair_state.budget.used_actions += len(round_data["actions"])
    results_by_action = {item.action_id: item for item in action_results}
    round_data["status"] = "applied"
    round_data["applied_actions"] = [item.model_dump() for item in action_results]
    round_data["applied_revision"] = state.domain.current_revision()
    actions_by_fp: dict[str, list[dict[str, Any]]] = {}
    for action in round_data["actions"]:
        actions_by_fp.setdefault(str(action.get("fingerprint") or ""), []).append(
            action
        )
    failure_reasons: dict[str, str] = {}
    for target in round_data.get("targets") or []:
        fingerprint = str(target.get("fingerprint") or "")
        if not fingerprint:
            continue
        previous = dict(repair_state.ledger.get(fingerprint) or {})
        attempt = int(previous.get("attempt", 0)) + 1
        fp_actions = actions_by_fp.get(fingerprint) or []
        statuses = []
        for action in fp_actions:
            executed = results_by_action.get(str(action.get("action_id")))
            if executed is not None and executed.status != RepairStatus.REPAIRED:
                failure_reasons[fingerprint] = executed.status.value
            if executed is not None:
                statuses.append(executed.status.value)
        first_action = fp_actions[0] if fp_actions else {}
        repair_state.ledger[fingerprint] = {
            "code": target.get("code"),
            "target_refs": list(target.get("target_refs") or []),
            "source_refs": list(target.get("source_refs") or []),
            "attempt": attempt,
            "executor_kind": first_action.get("executor_kind"),
            "executor_ref": first_action.get("executor_ref"),
            "patch_summary": {"execution_statuses": statuses},
            "outcome": "applied",
            "failure_reason": None,
            "round_index": round_data.get("round_index"),
        }

    after_findings = list(audit_fn(state))
    verdict = evaluate_reaudit(round_data, after_findings)
    verdict["failure_reasons"] = {
        **(verdict.get("failure_reasons") or {}),
        **failure_reasons,
    }
    executed_count = sum(
        item.status == RepairStatus.REPAIRED for item in action_results
    )
    blocking_after = [
        finding
        for finding in after_findings
        if finding.severity == ReviewSeverity.BLOCKING
    ]
    passed = not (
        blocking_after
        or verdict["persistent"]
        or verdict["severity_escalations"]
        or verdict["introduced_in_target"]
        or verdict["introduced_outside"]
    )

    if passed:
        verdict["action"] = "passed"
        verdict["reason"] = "no_blocking_findings"
        apply_verdict_to_state(repair_state, round_data, verdict)
        repair_state.pending_round = None
        repair_state.baseline_snapshot = None
        repair_state.phase = "reauditing"
        repair_state.stop_reason = None
        repair_state.rebuild_pending = False
        repair_state.rebuild_from = None
        repair_state.reaudit_pending = True
        repair_state.open_findings = _serialize_findings(after_findings)
        return {
            "status": "passed",
            "stop_reason": "no_blocking_findings",
            "actions_executed": executed_count,
            "execution_results": round_data["applied_actions"],
            "unresolved_issue_codes": [],
            "round_index": round_data.get("round_index"),
        }

    restored_revision = None
    if verdict["rollback_reasons"]:
        stop_reason = ",".join(verdict["rollback_reasons"])
        verdict["action"] = "rollback"
        verdict["reason"] = stop_reason
        if baseline_snapshot:
            restored_revision = state.domain.restore_film_plan_snapshot(
                baseline_snapshot
            )
    else:
        stop_reason = "no_measurable_improvement"
        verdict["action"] = "manual_review"
        verdict["reason"] = stop_reason
    apply_verdict_to_state(repair_state, round_data, verdict)
    repair_state.pending_round = None
    repair_state.baseline_snapshot = None
    repair_state.phase = "done"
    repair_state.stop_reason = stop_reason
    repair_state.rebuild_pending = False
    repair_state.rebuild_from = None
    repair_state.reaudit_pending = False
    repair_state.open_findings = _serialize_findings(after_findings or findings)
    unresolved = sorted(
        {
            finding.code
            for finding in (after_findings or findings)
            if finding.severity == ReviewSeverity.BLOCKING
        }
    )
    return {
        "status": "human_review_required",
        "stop_reason": stop_reason,
        "actions_executed": executed_count,
        "execution_results": round_data["applied_actions"],
        "unresolved_issue_codes": unresolved,
        "round_index": round_data.get("round_index"),
        "restored_revision": restored_revision,
    }


def populate_quality_repair_metadata(result: Any, repair_state: RepairState) -> None:
    """把结构化修复账本汇总写入审计元数据，供质量/修复报告直接读取。"""
    metadata = getattr(result, "metadata", None)
    if not isinstance(metadata, dict):
        return
    ledger = repair_state.ledger or {}
    outcomes = [
        str(entry.get("outcome") or "")
        for entry in ledger.values()
        if isinstance(entry, dict) and entry.get("outcome")
    ]
    history_outcomes = [
        str(item.get("outcome") or "")
        for item in (repair_state.history or [])
        if isinstance(item, dict) and item.get("outcome")
    ]
    if not ledger and not history_outcomes and not repair_state.budget.used_actions:
        return
    issue_count = len(ledger) or len(repair_state.open_findings or [])
    attempts = sum(
        int(entry.get("attempt") or 0)
        for entry in ledger.values()
        if isinstance(entry, dict)
    )
    action_count = max(int(repair_state.budget.used_actions or 0), attempts)
    metadata["repair_issue_count"] = max(
        int(metadata.get("repair_issue_count") or 0), issue_count
    )
    metadata["repair_action_count"] = max(
        int(metadata.get("repair_action_count") or 0), action_count
    )
    if not metadata.get("repair_status"):
        stop_reason = repair_state.stop_reason
        if stop_reason == "passed":
            metadata["repair_status"] = "repaired"
        elif stop_reason or any(
            isinstance(entry, dict) and entry.get("failure_reason")
            for entry in ledger.values()
        ):
            metadata["repair_status"] = "manual_required"
        elif outcomes:
            metadata["repair_status"] = (
                "repaired"
                if all(item in {"resolved", "applied", "repaired"} for item in outcomes)
                else "partial"
            )
    if not metadata.get("stage_repair_statuses"):
        metadata["stage_repair_statuses"] = outcomes or history_outcomes


def apply_structured_repair_cycle(
    state: WorkflowState,
    result: Any,
    *,
    llm_enabled: bool,
    registry: RepairExecutorRegistry | None = None,
) -> dict[str, Any] | None:
    """审计节点入口：执行复审裁决、生成下一轮计划或转人工。"""
    repair_state = state.domain.repair_state
    findings = collect_audit_findings(result)
    pending = repair_state.pending_round

    if pending is None and (
        repair_state.rebuild_pending or repair_state.reaudit_pending
    ):
        result.metadata["repair_state"] = repair_state_summary(repair_state)
        return result.metadata["repair_state"]

    if pending and pending.get("status") == "planned":
        repair_state.open_findings = _serialize_findings(findings)
        result.metadata["repair_state"] = repair_state_summary(repair_state)
        return result.metadata["repair_state"]

    if pending and pending.get("status") in {"failed", "rejected"}:
        _finalize_failed_round(state, result, repair_state, pending, findings)
        result.metadata["repair_state"] = repair_state_summary(repair_state)
        return result.metadata["repair_state"]

    if pending and pending.get("status") == "applied":
        deterministic = pending.get("deterministic_checks") or {}
        verdict = evaluate_reaudit(
            pending, findings, deterministic_checks=deterministic
        )
        apply_verdict_to_state(repair_state, pending, verdict)
        reaudit_summary = {
            key: value for key, value in verdict.items() if key != "open_findings"
        }
        reaudit_summary.update(
            {
                "tokens_used": repair_state.budget.used_tokens,
                "tokens_estimated": repair_state.budget.tokens_estimated,
                "elapsed_seconds": repair_elapsed_seconds(repair_state),
                "stage": pending.get("stage"),
                "rebuild_from": pending.get("rebuild_from"),
            }
        )
        result.metadata["structured_repair_reaudit"] = reaudit_summary
        if verdict["action"] == "rollback":
            snapshot = repair_state.baseline_snapshot
            restored_revision = None
            if snapshot:
                restored_revision = state.domain.restore_film_plan_snapshot(snapshot)
            else:
                warning("回滚缺少基线快照，无法恢复产物")
            repair_state.pending_round = None
            repair_state.baseline_snapshot = None
            repair_state.rebuild_pending = False
            repair_state.rebuild_from = None
            repair_state.reaudit_pending = False
            repair_state.phase = "done"
            repair_state.stop_reason = verdict.get("reason") or "rollback"
            repair_state.open_findings = _serialize_findings(findings)
            result.metadata["structured_repair_rollback"] = {
                "reason": repair_state.stop_reason,
                "restored_revision": restored_revision,
            }
            _mark_manual(
                state,
                result,
                repair_state,
                findings or [],
                reason="llm_repair_rolled_back",
                stop_reason=repair_state.stop_reason,
                message=(
                    "LLM 修复后的复审出现越界新增或严重度升高，"
                    "已回滚到基线快照并转人工确认。"
                ),
            )
            result.metadata["repair_state"] = repair_state_summary(repair_state)
            return result.metadata["repair_state"]

        repair_state.pending_round = None
        repair_state.phase = "reauditing"
        repair_state.rebuild_pending = False
        repair_state.rebuild_from = None
        repair_state.reaudit_pending = False
        repair_state.baseline_snapshot = state.domain.snapshot_film_plan()
        repair_state.open_findings = _serialize_findings(findings)
        if verdict["action"] == "passed" and not _has_actionable_findings(findings):
            repair_state.phase = "done"
            repair_state.stop_reason = "passed"
            result.metadata["repair_state"] = repair_state_summary(repair_state)
            return result.metadata["repair_state"]
        _plan_next_round(
            state,
            result,
            repair_state,
            findings,
            llm_enabled=llm_enabled,
            registry=registry,
        )
        return repair_state_summary(repair_state)

    if state.execution.needs_human_review:
        return None
    if (
        repair_state.phase == "done"
        and repair_state.stop_reason
        and repair_state.stop_reason != "passed"
    ):
        return None

    if not _has_actionable_findings(findings):
        if repair_state.cycle_id:
            result.metadata["repair_state"] = repair_state_summary(repair_state)
        return None

    _plan_next_round(
        state,
        result,
        repair_state,
        findings,
        llm_enabled=llm_enabled,
        registry=registry,
    )
    return repair_state_summary(repair_state)


def llm_repair_enabled(state: WorkflowState, llm_client: Any) -> bool:
    """默认 auto：仅在配置了可用 LLM 且未显式关闭时启用。"""
    config = state.input.user_config
    mode_raw = str(getattr(config, "repair_llm_mode", "auto") or "auto").strip().lower()
    if mode_raw in {"off", "false", "disabled", "none", "never"}:
        return False
    if config is not None and not bool(getattr(config, "enable_llm", True)):
        return False
    if llm_client is None:
        return False
    if mode_raw in {"on", "true", "always", "enabled", "force"}:
        return True
    if config is None:
        return True
    has_config = getattr(config, "has_llm_config", None)
    if callable(has_config) and has_config():
        return True
    # 测试/注入场景可能直接提供 llm 客户端，此时以客户端存在为准。
    return True


__all__ = [
    "apply_fidelity_repair_cycle",
    "apply_structured_repair_cycle",
    "collect_audit_findings",
    "llm_repair_enabled",
    "populate_quality_repair_metadata",
    "sync_repair_expected_revision",
]
