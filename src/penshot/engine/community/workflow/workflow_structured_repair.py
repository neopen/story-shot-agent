"""审计节点内的结构化修复：Finding 收集、复审裁决、规划与人工上下文。"""

from __future__ import annotations

import time
from typing import Any

from penshot.core.domain.quality_loop.finding_codes import (
    FINDING_CODES,
    UNCLASSIFIED_CODE,
    normalize_code,
)
from penshot.core.domain.quality_loop.finding_normalization import (
    finding_from_violation,
    normalize_finding,
    spec_for_code,
)
from penshot.core.domain.quality_loop.models import SemanticFinding
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    apply_verdict_to_state,
    evaluate_reaudit,
    plan_repair_round,
    repair_elapsed_seconds,
    repair_state_summary,
)
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import info, warning

_SEMANTIC_CODES = {
    code for code, spec in FINDING_CODES.items() if spec.repair_kind == "semantic"
}
_STAGE_LABEL = "提示词转换"
_SUGGESTED_ACTIONS = ["REPAIR", "RETRY", "APPROVE", "CONTINUE", "ABORT"]


def collect_audit_findings(result: Any) -> list[SemanticFinding]:
    """汇总本次审计的 Finding：LLM 归一化结果优先，规则违规补齐。"""
    metadata = getattr(result, "metadata", None) or {}
    ordered: list[str] = []
    by_fp: dict[str, SemanticFinding] = {}

    def _add(finding: SemanticFinding) -> None:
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


def filter_semantic_repair_params(
    params_by_node: dict[PipelineNode, Any] | None,
) -> dict[PipelineNode, Any]:
    """从 legacy repair_params 中剥离 semantic 码，避免被阶段修复分支空转消费。"""
    if not params_by_node:
        return {}
    filtered: dict[PipelineNode, Any] = {}
    for node, params in params_by_node.items():
        if not getattr(params, "fix_needed", False):
            continue
        codes = list(getattr(params, "issue_codes", None) or [])
        issues = list(getattr(params, "issues", None) or [])
        hit_semantic = any(
            normalize_code(code) in _SEMANTIC_CODES for code in codes
        ) or any(
            normalize_code(getattr(issue, "issue_code", "")) in _SEMANTIC_CODES
            for issue in issues
        )
        if not hit_semantic:
            filtered[node] = params
            continue
        kept_codes = [
            code for code in codes if normalize_code(code) not in _SEMANTIC_CODES
        ]
        kept_issues = [
            issue
            for issue in issues
            if normalize_code(getattr(issue, "issue_code", "")) not in _SEMANTIC_CODES
        ]
        if not kept_codes and not kept_issues:
            continue
        updated = params.model_copy(
            update={
                "issue_codes": kept_codes,
                "issues": kept_issues,
                "issue_count": len(kept_issues) or len(kept_codes),
            }
        )
        filtered[node] = updated
    return filtered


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


def _has_semantic_findings(findings: list[SemanticFinding]) -> bool:
    return any(
        spec_for_code(finding.code).repair_kind == "semantic" for finding in findings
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
    for target in pending.get("targets") or []:
        fingerprint = str(target.get("fingerprint") or "")
        if not fingerprint:
            continue
        entry = dict(repair_state.ledger.get(fingerprint) or {})
        entry.setdefault("code", target.get("code"))
        entry.setdefault("target_refs", list(target.get("target_refs") or []))
        entry.setdefault("attempt", 0)
        entry.setdefault("executor_kind", "llm")
        entry.setdefault("executor_ref", "llm:convert_prompt")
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
    return {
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


def _plan_next_round(
    state: WorkflowState,
    result: Any,
    repair_state: RepairState,
    findings: list[SemanticFinding],
    *,
    llm_enabled: bool,
) -> None:
    plan = plan_repair_round(
        findings,
        repair_state,
        expected_revision=state.domain.current_revision(),
        llm_enabled=llm_enabled,
        stage_targets=_stage_targets(state),
        baseline_snapshot=state.domain.snapshot_film_plan(),
        now=time.time(),
        budget_limits=_budget_limits(state),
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
    if plan.reason == "no_semantic_findings":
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


def apply_structured_repair_cycle(
    state: WorkflowState, result: Any, *, llm_enabled: bool
) -> dict[str, Any] | None:
    """审计节点入口：执行复审裁决、生成下一轮计划或转人工。"""
    repair_state = state.domain.repair_state
    findings = collect_audit_findings(result)
    pending = repair_state.pending_round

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
        if verdict["action"] == "passed" and not _has_semantic_findings(findings):
            repair_state.phase = "done"
            repair_state.stop_reason = "passed"
            result.metadata["repair_state"] = repair_state_summary(repair_state)
            return result.metadata["repair_state"]
        _plan_next_round(state, result, repair_state, findings, llm_enabled=llm_enabled)
        return repair_state_summary(repair_state)

    if state.execution.needs_human_review:
        return None
    if (
        repair_state.phase == "done"
        and repair_state.stop_reason
        and repair_state.stop_reason != "passed"
    ):
        return None

    if not _has_semantic_findings(findings):
        if repair_state.cycle_id:
            result.metadata["repair_state"] = repair_state_summary(repair_state)
        return None

    _plan_next_round(state, result, repair_state, findings, llm_enabled=llm_enabled)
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
    "apply_structured_repair_cycle",
    "collect_audit_findings",
    "filter_semantic_repair_params",
    "llm_repair_enabled",
    "sync_repair_expected_revision",
]
