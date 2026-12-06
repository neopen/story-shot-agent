"""SDK 门面：对外统一入口。"""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from .client import create_penshot_agent

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan
    from penshot.core.domain.planning import PlanningPolicy, SceneRange
    from penshot.engine.ports.execution import ExecutionPort
    from penshot.engine.ports.planning import PlanningEngine
    from penshot.plugins import PluginRegistry


def plan(
    script: str,
    *,
    policy: "PlanningPolicy | Mapping[str, object] | None" = None,
    metadata: Mapping[str, object] | None = None,
    engine: "PlanningEngine | None" = None,
    executor: "ExecutionPort | None" = None,
    plugin_registry: "PluginRegistry | None" = None,
    scene_range: "SceneRange | Mapping[str, object] | None" = None,
    continuity_context: Mapping[str, object] | None = None,
    asset_manifest: Mapping[str, object] | None = None,
    pipeline: str | None = None,
) -> "FilmPlan":
    """执行一次社区版同步分镜规划。"""
    from penshot.engine.community.runtime import CommunityRuntime

    return CommunityRuntime(
        engine=engine,
        executor=executor,
        plugin_registry=plugin_registry,
    ).plan(
        script,
        policy=policy,
        metadata=metadata,
        scene_range=scene_range,
        continuity_context=continuity_context,
        asset_manifest=asset_manifest,
        pipeline=pipeline,
    )


__all__ = ["create_penshot_agent", "plan"]
