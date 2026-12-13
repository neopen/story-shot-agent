"""把原生 FilmPlan 映射为历史 breakdown 响应结构。

社区版同步入口统一产出 FilmPlan，但 CLI / REST / MCP 的历史调用方仍按
``shot_sequence`` / ``fragment_sequence`` / ``instructions`` 等字段取数。
本模块集中完成这层映射，避免三个入口各自复制转换逻辑。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from penshot.core.contracts import FilmPlan
from penshot.core.domain.planning import PlanningPolicy
from penshot.engine.community.workflow.workflow_film_plan import (
    fragment_sequence_from_film_plan,
    instructions_from_film_plan,
    parsed_script_from_film_plan,
    quality_report_from_film_plan,
    shot_sequence_from_film_plan,
    slim_film_plan_payload,
)

from .runtime import CommunityRuntime

if TYPE_CHECKING:
    from penshot.core.domain.planning import SceneRange
    from penshot.engine.ports.execution import ExecutionPort
    from penshot.engine.ports.planning import PlanningEngine
    from penshot.plugins import PluginRegistry


@dataclass(frozen=True)
class BreakdownOutcome:
    """一次同步分镜规划的结果封装。"""

    task_id: str
    script_id: str
    data: dict[str, Any]
    processing_time_ms: int


def _dump(value: Any) -> Any:
    """把 Pydantic 模型转换为可 JSON 序列化的字典。"""
    if value is None:
        return None
    return value.model_dump(mode="json")


def film_plan_to_breakdown_data(
    plan: FilmPlan,
    *,
    task_id: str,
    processing_time_ms: int | None = None,
) -> dict[str, Any]:
    """把 FilmPlan 映射为与旧工作流一致的 breakdown 数据字典。"""
    parsed = parsed_script_from_film_plan(plan)
    shot_sequence = shot_sequence_from_film_plan(plan)
    fragment_sequence = fragment_sequence_from_film_plan(plan)
    instructions = instructions_from_film_plan(plan)
    audit_report = quality_report_from_film_plan(plan)

    now = datetime.now(timezone.utc).isoformat()
    return {
        "task_id": task_id,
        "script_id": str(plan.script.script_id),
        "film_plan": slim_film_plan_payload(plan),
        "script_analysis": _dump(parsed),
        "shot_sequence": _dump(shot_sequence),
        "fragment_sequence": _dump(fragment_sequence),
        "instructions": _dump(instructions),
        "audit_report": _dump(audit_report),
        "continuity_issues": [
            issue.model_dump(mode="json") for issue in plan.continuity.issues
        ],
        "consistency_contract": None,
        "asset_generation": None,
        "asset_plan": instructions.asset_plan if instructions else None,
        "asset_manifest": instructions.asset_manifest if instructions else None,
        "warnings": [],
        "metadata": {
            "quality_gate": None,
            "domain_schema": "film-plan-v1",
            "film_plan_revision": plan.revision,
            "processing_time_ms": processing_time_ms,
        },
        "created_at": now,
        "completed_at": now,
        "status": "completed",
    }


def plan_to_breakdown(
    script: str,
    *,
    language: str | None = None,
    asset_manifest: Mapping[str, Any] | None = None,
    script_id: str | None = None,
    task_id: str | None = None,
    policy: PlanningPolicy | Mapping[str, object] | None = None,
    engine: PlanningEngine | None = None,
    executor: ExecutionPort | None = None,
    plugin_registry: PluginRegistry | None = None,
    scene_range: SceneRange | Mapping[str, object] | None = None,
    continuity_context: Mapping[str, object] | None = None,
) -> BreakdownOutcome:
    """执行一次原生同步规划，并返回兼容旧调用方的结构。"""
    if language is not None:
        if policy is None:
            policy = PlanningPolicy(language=language)
        elif isinstance(policy, PlanningPolicy):
            policy = replace(policy, language=language)
        else:
            policy = {**dict(policy), "language": language}
    resolved_task_id = task_id or f"task_{uuid.uuid4().hex[:12]}"

    started = time.perf_counter()
    plan = CommunityRuntime(
        engine=engine,
        executor=executor,
        plugin_registry=plugin_registry,
    ).plan(
        script,
        policy=policy,
        metadata={"script_id": script_id, "task_id": resolved_task_id},
        scene_range=scene_range,
        continuity_context=continuity_context,
        asset_manifest=asset_manifest,
    )
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    data = film_plan_to_breakdown_data(
        plan,
        task_id=resolved_task_id,
        processing_time_ms=elapsed_ms,
    )
    return BreakdownOutcome(
        task_id=resolved_task_id,
        script_id=str(plan.script.script_id),
        data=data,
        processing_time_ms=elapsed_ms,
    )


__all__ = [
    "BreakdownOutcome",
    "film_plan_to_breakdown_data",
    "plan_to_breakdown",
]
