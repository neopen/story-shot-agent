"""Phase B 修复闭环调度：预算、排序、冲突隔离、复审差异与停止策略。"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .cycle import (
    finding_fingerprint,
    mark_reflection_execution,
    prepare_reflection_cycle,
)
from .models import ReviewSeverity, SemanticFinding
from .repair_executors import RepairExecutorRegistry, RepairStatus, execute_repair_plan


@dataclass(frozen=True)
class RepairBudget:
    max_rounds: int = 3
    max_actions: int = 12
    max_elapsed_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.max_rounds < 1 or self.max_actions < 1 or self.max_elapsed_seconds <= 0:
            raise ValueError("修复预算必须为正数")


@dataclass
class RepairLoopReport:
    status: str
    rounds: int = 0
    actions_planned: int = 0
    actions_executed: int = 0
    resolved_issue_codes: list[str] = field(default_factory=list)
    unresolved_issue_codes: list[str] = field(default_factory=list)
    introduced_issue_codes: list[str] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    execution_results: list[dict[str, Any]] = field(default_factory=list)
    reflection_plan: dict[str, Any] | None = None
    requires_human_review: bool = False
    stop_reason: str | None = None

    def model_dump(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "rounds": self.rounds,
            "actions_planned": self.actions_planned,
            "actions_executed": self.actions_executed,
            "resolved_issue_codes": list(self.resolved_issue_codes),
            "unresolved_issue_codes": list(self.unresolved_issue_codes),
            "introduced_issue_codes": list(self.introduced_issue_codes),
            "history": list(self.history),
            "execution_results": list(self.execution_results),
            "reflection_plan": self.reflection_plan,
            "requires_human_review": self.requires_human_review,
            "stop_reason": self.stop_reason,
        }


ROOT_CAUSE_BY_ISSUE = {
    "SCRIPT_EVENT_NOT_COVERED": "source_coverage",
    "SCRIPT_DIALOGUE_NOT_COVERED": "source_coverage",
    "UNKNOWN_SOURCE_ELEMENT_REFERENCE": "traceability",
    "SOURCE_EVENT_ORDER_INVERSION": "narrative_order",
    "UNSUPPORTED_PLOT_ADDITION": "unsupported_generation",
    "DIALOGUE_MEANING_DRIFT": "semantic_drift",
    "CONTINUITY_CONFLICT": "continuity",
}


def group_findings_by_root_cause(
    findings: list[SemanticFinding],
) -> dict[str, list[SemanticFinding]]:
    grouped: dict[str, list[SemanticFinding]] = {}
    for finding in prioritize_findings(findings):
        root = ROOT_CAUSE_BY_ISSUE.get(finding.code, "unclassified")
        grouped.setdefault(root, []).append(finding)
    return grouped


@dataclass
class HumanReviewRecord:
    review_id: str
    status: str = "pending"
    reviewer: str | None = None
    decision: str | None = None
    comment: str | None = None
    approved_action_ids: list[str] = field(default_factory=list)
    rejected_action_ids: list[str] = field(default_factory=list)
    requires_reaudit: bool = True

    def resolve(
        self,
        *,
        reviewer: str,
        decision: str,
        comment: str = "",
        approved_action_ids: list[str] | None = None,
        rejected_action_ids: list[str] | None = None,
    ) -> None:
        if self.status != "pending":
            raise ValueError("人工审核记录已经处理，不允许重复审批")
        if decision not in {"approve", "reject", "partial"}:
            raise ValueError("decision 必须为 approve/reject/partial")
        approved = list(approved_action_ids or [])
        rejected = list(rejected_action_ids or [])
        if set(approved) & set(rejected):
            raise ValueError("同一修复动作不能同时批准和拒绝")
        self.reviewer = reviewer
        self.decision = decision
        self.comment = comment
        self.approved_action_ids = approved
        self.rejected_action_ids = rejected
        self.status = "resolved"
        # 人工批准只授权执行/继续，不等同于质量通过。
        self.requires_reaudit = True


def _priority(finding: SemanticFinding) -> tuple[int, int, float, str]:
    severity = {
        ReviewSeverity.BLOCKING: 0,
        ReviewSeverity.WARNING: 1,
        ReviewSeverity.INFO: 2,
    }[finding.severity]
    dimension_order = {
        "fidelity": 0,
        "completeness": 1,
        "continuity": 2,
        "prompt_alignment": 3,
        "visualizability": 4,
        "production_readiness": 5,
    }
    return (
        severity,
        dimension_order.get(finding.dimension.value, 9),
        -finding.confidence,
        finding.code,
    )


def prioritize_findings(findings: list[SemanticFinding]) -> list[SemanticFinding]:
    """先处理阻断级忠实度/完整性，再处理连续性等问题，结果稳定可复现。"""
    return sorted(findings, key=_priority)


def order_actions_by_dependencies(
    actions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """穩定拓撲排序；依賴缺失或存在循環時拒絕自動執行。"""
    by_id = {str(action.get("action_id")): action for action in actions}
    indegree = {action_id: 0 for action_id in by_id}
    children: dict[str, list[str]] = {action_id: [] for action_id in by_id}
    for action_id, action in by_id.items():
        for dependency in action.get("depends_on") or []:
            if dependency not in by_id:
                raise ValueError(f"修复动作依赖不存在：{dependency}")
            indegree[action_id] += 1
            children[dependency].append(action_id)
    ready = sorted(action_id for action_id, degree in indegree.items() if degree == 0)
    ordered = []
    while ready:
        action_id = ready.pop(0)
        ordered.append(by_id[action_id])
        for child in sorted(children[action_id]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    if len(ordered) != len(actions):
        raise ValueError("修复动作依赖存在循环，禁止自动执行")
    return ordered


def build_non_conflicting_batches(
    actions: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """同一输出目标的动作不得并行；依赖动作必须进入后续批次。"""
    ordered = order_actions_by_dependencies(actions)
    batches: list[list[dict[str, Any]]] = []
    occupied: list[set[str]] = []
    batch_by_id: dict[str, int] = {}
    for action in ordered:
        action_id = str(action.get("action_id"))
        refs = set(action.get("target_refs") or [])
        dependencies = action.get("depends_on") or []
        min_batch = max((batch_by_id[d] + 1 for d in dependencies), default=0)
        placed = False
        for index in range(min_batch, len(batches)):
            if not refs.intersection(occupied[index]):
                batches[index].append(action)
                occupied[index].update(refs)
                batch_by_id[action_id] = index
                placed = True
                break
        if not placed:
            batches.append([action])
            occupied.append(set(refs))
            batch_by_id[action_id] = len(batches) - 1
    return batches


def compare_findings(
    before: list[SemanticFinding], after: list[SemanticFinding]
) -> dict[str, Any]:
    """按问题指纹比较修复前后审查结果，识别解决、残留和新引入问题。"""

    def key(f: SemanticFinding) -> str:
        payload = {
            "code": f.code,
            "source": sorted(f.source_refs),
            "output": sorted(f.output_refs),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    old = {key(f): f for f in before if f.severity == ReviewSeverity.BLOCKING}
    new = {key(f): f for f in after if f.severity == ReviewSeverity.BLOCKING}
    resolved = [old[k] for k in old.keys() - new.keys()]
    persistent = [new[k] for k in old.keys() & new.keys()]
    introduced = [new[k] for k in new.keys() - old.keys()]
    return {
        "resolved_issue_codes": sorted({f.code for f in resolved}),
        "persistent_issue_codes": sorted({f.code for f in persistent}),
        "introduced_issue_codes": sorted({f.code for f in introduced}),
        "resolved_count": len(resolved),
        "persistent_count": len(persistent),
        "introduced_count": len(introduced),
        "improved": bool(resolved) and not introduced,
        "clean": not new,
    }


def decide_cycle(
    *,
    diff: dict[str, Any],
    round_index: int,
    budget: RepairBudget,
    elapsed_seconds: float,
    previous_fingerprints: set[str],
) -> tuple[str, str]:
    """返回 continue / passed / human_review 与停止原因。"""
    if diff["clean"]:
        return "passed", "no_blocking_findings"
    if diff["introduced_count"]:
        return "human_review", "repair_introduced_new_blocking_findings"
    if round_index >= budget.max_rounds:
        return "human_review", "round_budget_exhausted"
    if elapsed_seconds >= budget.max_elapsed_seconds:
        return "human_review", "time_budget_exhausted"
    if not diff["improved"]:
        return "human_review", "no_measurable_improvement"
    return "continue", "remaining_budget_and_improvement"


def run_repair_loop(
    state: Any,
    findings: list[SemanticFinding],
    registry: RepairExecutorRegistry,
    audit_fn: Callable[[Any], list[SemanticFinding]],
    *,
    budget: RepairBudget | None = None,
    history: list[dict[str, Any]] | None = None,
) -> RepairLoopReport:
    """执行有界修复循环；每批修复后复审，只有复审无阻断才通过。"""
    budget = budget or RepairBudget()
    report = RepairLoopReport(status="running")
    started = time.monotonic()
    previous = list(history or [])
    fingerprints = {str(item.get("finding_fingerprint")) for item in previous}
    current = prioritize_findings(findings)
    for _local_round in range(1, budget.max_rounds + 1):
        # 预算按当前修复周期计算，历史账本只用于重复指纹/审计追溯，不占用新周期预算。
        round_index = report.rounds + 1
        if not any(f.severity == ReviewSeverity.BLOCKING for f in current):
            report.status = "passed"
            report.stop_reason = "no_blocking_findings"
            break
        if round_index > budget.max_rounds:
            report.status = "human_review_required"
            report.requires_human_review = True
            report.stop_reason = "round_budget_exhausted"
            report.unresolved_issue_codes = sorted(
                {f.code for f in current if f.severity == ReviewSeverity.BLOCKING}
            )
            break
        fingerprint = finding_fingerprint(current)
        if fingerprint in fingerprints:
            report.status = "human_review_required"
            report.requires_human_review = True
            report.stop_reason = "repeated_finding_fingerprint"
            report.unresolved_issue_codes = sorted(
                {f.code for f in current if f.severity == ReviewSeverity.BLOCKING}
            )
            break
        fingerprints.add(fingerprint)
        plan, ledger = prepare_reflection_cycle(
            current, report.history, max_rounds=budget.max_rounds + 1
        )
        report.reflection_plan = plan.model_dump(mode="json")
        actions = [a.model_dump() for r in plan.rounds for a in r.actions]
        remaining_actions = budget.max_actions - report.actions_planned
        if remaining_actions <= 0:
            report.status = "human_review_required"
            report.requires_human_review = True
            report.stop_reason = "action_budget_exhausted"
            report.unresolved_issue_codes = sorted(
                {f.code for f in current if f.severity == ReviewSeverity.BLOCKING}
            )
            break
        actions = actions[:remaining_actions]
        report.actions_planned += len(actions)
        if not actions:
            report.status = "human_review_required"
            report.requires_human_review = True
            report.stop_reason = "no_safe_repair_action"
            report.unresolved_issue_codes = sorted(
                {f.code for f in current if f.severity == ReviewSeverity.BLOCKING}
            )
            break
        # 动作预算截断后同步账本，避免未计划执行的尾部动作拖累执行状态。
        ledger["planned_action_ids"] = [str(a.get("action_id")) for a in actions]
        ledger["attempted_issue_codes"] = sorted(
            {str(a.get("issue_code")) for a in actions}
        )
        # 计划按冲突批次执行；同一批次内动作目标不重叠。
        execution_results = []
        try:
            action_batches = build_non_conflicting_batches(actions)
        except ValueError as exc:
            report.status = "human_review_required"
            report.requires_human_review = True
            report.stop_reason = f"invalid_repair_dependency_graph: {exc}"
            report.unresolved_issue_codes = sorted(
                {f.code for f in current if f.severity == ReviewSeverity.BLOCKING}
            )
            break
        action_plan = {"rounds": [{"actions": batch} for batch in action_batches]}
        for batch in action_plan["rounds"]:
            if time.monotonic() - started >= budget.max_elapsed_seconds:
                break
            execution_results.extend(
                execute_repair_plan(
                    {"rounds": [batch]},
                    current,
                    state,
                    registry,
                    round_index=round_index,
                )
            )
        report.execution_results.extend(
            result.model_dump() for result in execution_results
        )
        report.actions_executed += sum(
            r.status == RepairStatus.REPAIRED for r in execution_results
        )
        executed_ids = [
            r.action_id for r in execution_results if r.status == RepairStatus.REPAIRED
        ]
        failed_ids = [
            r.action_id
            for r in execution_results
            if r.status
            in (RepairStatus.FAILED, RepairStatus.REJECTED, RepairStatus.MANUAL)
        ]
        ledger = mark_reflection_execution(
            ledger, executed_action_ids=executed_ids, failed_action_ids=failed_ids
        )
        after = audit_fn(state)
        diff = compare_findings(current, after)
        ledger.update(
            {
                "review_diff": diff,
                "execution_results": [r.model_dump() for r in execution_results],
            }
        )
        report.history.append(ledger)
        report.rounds = round_index
        report.resolved_issue_codes = sorted(
            set(report.resolved_issue_codes) | set(diff["resolved_issue_codes"])
        )
        report.introduced_issue_codes = sorted(
            set(report.introduced_issue_codes) | set(diff["introduced_issue_codes"])
        )
        decision, reason = decide_cycle(
            diff=diff,
            round_index=round_index,
            budget=budget,
            elapsed_seconds=time.monotonic() - started,
            previous_fingerprints=fingerprints,
        )
        if decision == "passed":
            report.status = "passed"
            report.stop_reason = reason
            report.unresolved_issue_codes = []
            break
        if decision == "human_review":
            report.status = "human_review_required"
            report.requires_human_review = True
            report.stop_reason = reason
            report.unresolved_issue_codes = sorted(
                {f.code for f in after if f.severity == ReviewSeverity.BLOCKING}
            )
            break
        current = prioritize_findings(after)
    else:
        report.status = "human_review_required"
        report.requires_human_review = True
        report.stop_reason = "round_budget_exhausted"
        report.unresolved_issue_codes = sorted(
            {f.code for f in current if f.severity == ReviewSeverity.BLOCKING}
        )
    if report.status == "running":
        report.status = "human_review_required"
        report.requires_human_review = True
    if report.status == "passed":
        report.reflection_plan = None
    return report
