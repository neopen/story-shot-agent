"""插件增强在 LangGraph 调用边界内的状态同步。"""

from __future__ import annotations

import asyncio
from typing import Any

from penshot.core.contracts import FilmPlan
from penshot.plugins import (
    FilmPlanPhase,
    PluginConfigurationError,
    PluginRegistry,
)
from penshot.utils.async_utils import run_coroutine_sync

from .workflow_output_fixer import fix_canonical_fragment_stats
from .workflow_state_types import WorkflowState


def bind_enhanced_plan(state: WorkflowState, plan: FilmPlan) -> None:
    """同步规范计划与旧解析入口使用的剧本文本。"""
    state.input.raw_script = plan.script.content
    state.domain.film_plan = plan


async def apply_before_workflow(
    registry: PluginRegistry | None,
    initial_state: WorkflowState,
    workflow: Any,
    workflow_config: dict[str, Any] | None,
    resume: bool,
) -> None:
    """在调用前增强新任务输入或续跑任务的实际检查点。"""
    if registry is None or not registry.has_enhancers("before"):
        return

    if resume:
        if workflow_config is None:
            raise PluginConfigurationError("续跑插件增强缺少检查点配置")
        snapshot = await asyncio.to_thread(workflow.get_state, workflow_config)
        if snapshot is None or not snapshot.values:
            raise PluginConfigurationError("续跑插件增强找不到有效检查点")
        checkpoint_state = WorkflowState.model_validate(snapshot.values)
        plan = checkpoint_state.domain.film_plan
        if plan is None:
            raise PluginConfigurationError("续跑检查点缺少 FilmPlan")
        enhanced = await registry.enhance_film_plan(
            plan,
            "before",
            task_id=checkpoint_state.input.task_id,
            script_id=checkpoint_state.input.script_id,
        )
        if enhanced is not plan:
            bind_enhanced_plan(checkpoint_state, enhanced)
            update = checkpoint_state.model_dump(mode="json", by_alias=True)
            await asyncio.to_thread(workflow.update_state, workflow_config, update)
        return

    plan = initial_state.domain.film_plan
    if plan is None:
        raise PluginConfigurationError("工作流初始状态缺少 FilmPlan")
    enhanced = await registry.enhance_film_plan(
        plan,
        "before",
        task_id=initial_state.input.task_id,
        script_id=initial_state.input.script_id,
    )
    bind_enhanced_plan(initial_state, enhanced)


def _run_enhancement(
    registry: PluginRegistry,
    plan: FilmPlan,
    phase: FilmPlanPhase,
    task_id: str | None,
    script_id: str | None,
) -> FilmPlan:
    """在同步 LangGraph 节点中桥接异步插件 API。"""
    coroutine = registry.enhance_film_plan(
        plan,
        phase,
        task_id=task_id,
        script_id=script_id,
    )
    return run_coroutine_sync(coroutine)


def apply_after_workflow(
    registry: PluginRegistry | None,
    state: WorkflowState,
) -> None:
    """在输出组装前增强计划，使 DTO、报告与检查点使用同一修订。"""
    if registry is None or not registry.has_enhancers("after"):
        return
    plan = state.domain.film_plan
    if plan is None:
        raise PluginConfigurationError("输出阶段缺少 FilmPlan")
    plan = fix_canonical_fragment_stats(plan)
    enhanced = _run_enhancement(
        registry,
        plan,
        "after",
        state.input.task_id,
        state.input.script_id,
    )
    bind_enhanced_plan(state, enhanced)
