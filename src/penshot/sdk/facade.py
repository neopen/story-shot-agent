"""SDK 门面：对外统一入口。"""

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from .client import create_penshot_agent

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan
    from penshot.core.domain.planning import PlanningPolicy, SceneRange
    from penshot.engine.ports.capabilities import CapabilityRequirement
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
    required_capabilities: "Iterable[CapabilityRequirement | str] | None" = None,
    pipeline: str | None = None,
) -> "FilmPlan":
    """执行一次社区版同步分镜规划。

    显式 ``engine`` 优先；未提供时尝试插件 ``planning_engine`` 端口，
    最后由运行时按 ``pipeline`` 选择社区默认引擎。
    """
    from penshot.engine.community.runtime import CommunityRuntime
    from penshot.engine.ports.registry import PortName, resolve_port

    return CommunityRuntime(
        engine=resolve_port(engine, PortName.PLANNING_ENGINE, plugin_registry, None),
        executor=executor,
        plugin_registry=plugin_registry,
        required_capabilities=required_capabilities,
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
