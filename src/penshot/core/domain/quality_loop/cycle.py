"""反思闭环编排：规划、执行记录、复审判定与循环保护。

该模块不自行调用 LLM 或修改业务产物；实际修改必须由已注册的阶段修复器完成。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from penshot.core.domain.quality_loop.models import (
    ReflectionPlan,
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.reflection import plan_reflection


def finding_fingerprint(findings: list[SemanticFinding]) -> str:
    payload = [
        {
            "code": f.code,
            "source_refs": sorted(f.source_refs),
            "output_refs": sorted(f.output_refs),
            "message": f.message,
        }
        for f in findings
        if f.severity == ReviewSeverity.BLOCKING
    ]
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def prepare_reflection_cycle(
    findings: list[SemanticFinding],
    history: list[dict[str, Any]] | None = None,
    *,
    max_rounds: int = 3,
) -> tuple[ReflectionPlan, dict[str, Any]]:
    """生成本轮计划，并检测相同阻断问题是否重复出现。"""
    history = history or []
    round_index = len(history) + 1
    attempted = {
        str(code) for item in history for code in item.get("attempted_issue_codes", [])
    }
    fingerprint = finding_fingerprint(findings)
    repeated = any(item.get("finding_fingerprint") == fingerprint for item in history)
    plan = plan_reflection(
        findings,
        max_rounds=max_rounds,
        round_index=round_index,
        previously_attempted=attempted if repeated else set(),
    )
    # 同一组问题再次出现，禁止再次发起相同修复，升级人工复核。
    if repeated and plan.status == "repair_planned":
        plan.status = "human_review_required"
        plan.requires_human_review = True
        plan.unresolved_issue_codes = sorted(
            {f.code for f in findings if f.severity == ReviewSeverity.BLOCKING}
        )
        plan.rounds[-1].status = plan.status
        plan.rounds[-1].actions = []
        plan.rounds[-1].unresolved_issue_codes = list(plan.unresolved_issue_codes)
    ledger = {
        "round_index": round_index,
        "finding_fingerprint": fingerprint,
        "attempted_issue_codes": sorted(
            {a.issue_code for r in plan.rounds for a in r.actions}
        ),
        "planned_action_ids": [a.action_id for r in plan.rounds for a in r.actions],
        "unresolved_issue_codes": list(plan.unresolved_issue_codes),
        "status": plan.status,
        "execution_status": "not_executed",
    }
    return plan, ledger


def mark_reflection_execution(
    ledger: dict[str, Any],
    *,
    executed_action_ids: list[str],
    failed_action_ids: list[str] | None = None,
) -> dict[str, Any]:
    """记录修复执行器结果；未执行/失败动作必须保持未解决。"""
    result = dict(ledger)
    planned = set(result.get("planned_action_ids", []))
    executed = sorted(planned.intersection(executed_action_ids))
    failed = sorted(planned.intersection(failed_action_ids or []))
    result["executed_action_ids"] = executed
    result["failed_action_ids"] = failed
    result["execution_status"] = (
        "executed"
        if executed and not (planned - set(executed))
        else "partial"
        if executed
        else "not_executed"
    )
    if planned - set(executed):
        result["status"] = "human_review_required"
    return result
