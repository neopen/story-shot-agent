"""PenShot Community Engine。

Community Engine 负责社区版可独立运行的核心 Stage：
- 剧本解析
- 分镜生成
- 基础提示词转换

内部子模块（如 ``workflow``）会被 Agent 层引用，此处保持惰性导入以避免循环依赖。
"""

from typing import Any

__all__ = [
    "BreakdownOutcome",
    "CommunityEngine",
    "CommunityPlanningError",
    "CommunityRuntime",
    "NativeCommunityPipeline",
    "film_plan_to_breakdown_data",
    "plan_to_breakdown",
]

_LAZY_IMPORTS = {
    "CommunityEngine": (".engine", "CommunityEngine"),
    "CommunityPlanningError": (".pipeline", "CommunityPlanningError"),
    "NativeCommunityPipeline": (".pipeline", "NativeCommunityPipeline"),
    "BreakdownOutcome": (".response", "BreakdownOutcome"),
    "film_plan_to_breakdown_data": (".response", "film_plan_to_breakdown_data"),
    "plan_to_breakdown": (".response", "plan_to_breakdown"),
    "CommunityRuntime": (".runtime", "CommunityRuntime"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from importlib import import_module

    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value
