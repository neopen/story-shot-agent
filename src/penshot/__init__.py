"""PenShot Community 公共入口。

官网：https://shot.helpenx.com
"""

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from penshot.version import __version__

if TYPE_CHECKING:
    from penshot.core.contracts.shared.generated import FilmPlan
    from penshot.core.domain.planning import PlanningPolicy, SceneRange
    from penshot.engine.ports.capabilities import CapabilityRequirement
    from penshot.engine.ports.execution import ExecutionPort
    from penshot.engine.ports.planning import PlanningEngine
    from penshot.plugins import PluginRegistry

__author__ = "neopen"

__all__ = [
    "HttpServer",
    "PenshotFunction",
    "PenshotMCPServer",
    "ShotConfig",
    "ShotLanguage",
    "__version__",
    "create_community_model_adapter",
    "plan",
]

_LAZY_IMPORTS = {
    "HttpServer": ("penshot.adapters.rest.server", "HttpServer"),
    "PenshotFunction": ("penshot.sdk", "PenshotFunction"),
    "PenshotMCPServer": ("penshot.adapters.mcp.server", "PenshotMCPServer"),
    "ShotConfig": ("penshot.config.shot_config", "ShotConfig"),
    "ShotLanguage": ("penshot.core.domain.shot_language", "ShotLanguage"),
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
    required_capabilities: "Iterable[CapabilityRequirement | str] | None" = None,
    pipeline: str | None = None,
) -> "FilmPlan":
    """执行一次社区版同步分镜规划。"""
    from penshot.sdk.facade import plan as _plan

    return _plan(
        script,
        policy=policy,
        metadata=metadata,
        engine=engine,
        executor=executor,
        plugin_registry=plugin_registry,
        scene_range=scene_range,
        continuity_context=continuity_context,
        asset_manifest=asset_manifest,
        required_capabilities=required_capabilities,
        pipeline=pipeline,
    )


def create_community_model_adapter() -> Any:
    """返回社区版默认模型适配器实例（实现 ``ModelAdapterPort``）。

    Pro 版等外部调用方通过本公共入口获取社区默认适配器，用于在社区
    基础模型之上叠加扩展模型，无需直接 import ``penshot.providers``。
    """
    from penshot.providers.model_adapter.default_adapter import DefaultModelAdapter

    return DefaultModelAdapter()


def __getattr__(name: str) -> Any:
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from importlib import import_module

    module_name, attribute_name = target
    value = getattr(import_module(module_name), attribute_name)
    globals()[name] = value
    return value
