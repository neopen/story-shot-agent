"""PenShot Community 公共入口。"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from penshot.version import __version__

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan
    from penshot.core.domain.planning import PlanningPolicy, SceneRange
    from penshot.plugins import PluginRegistry
    from penshot.engine.ports.execution import ExecutionPort
    from penshot.engine.ports.planning import PlanningEngine

__author__ = "neopen"

__all__ = [
    "HttpServer",
    "PenshotFunction",
    "PenshotMCPServer",
    "ShotConfig",
    "ShotLanguage",
    "__version__",
    "plan",
]

_LAZY_IMPORTS = {
    "HttpServer": ("penshot.http_server", "HttpServer"),
    "PenshotFunction": ("penshot.api", "PenshotFunction"),
    "PenshotMCPServer": ("penshot.mcp_server", "PenshotMCPServer"),
    "ShotConfig": ("penshot.neopen.shot_config", "ShotConfig"),
    "ShotLanguage": ("penshot.neopen.shot_language", "ShotLanguage"),
}


def plan(
    script: str,
    *,
    policy: "PlanningPolicy | Mapping[str, object] | None" = None,
    metadata: Mapping[str, object] | None = None,
    engine: "PlanningEngine | None" = None,
    executor: "ExecutionPort | None" = None,
    plugin_registry: "PluginRegistry | None" = None,
    scene_range: "SceneRange | Mapping[str, object] | None" = None,
    continuity_context: "Mapping[str, object] | None" = None,
    asset_manifest: "Mapping[str, object] | None" = None,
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
    )


def __getattr__(name: str) -> Any:
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from importlib import import_module

    module_name, attribute_name = target
    value = getattr(import_module(module_name), attribute_name)
    globals()[name] = value
    return value
