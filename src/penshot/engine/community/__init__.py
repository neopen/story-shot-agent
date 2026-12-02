"""PenShot Community Engine。

Community Engine 负责社区版可独立运行的核心 Stage：
- 剧本解析
- 分镜生成
- 基础提示词转换
"""

from .engine import CommunityEngine
from .pipeline import CommunityPlanningError, NativeCommunityPipeline
from .response import BreakdownOutcome, film_plan_to_breakdown_data, plan_to_breakdown
from .runtime import CommunityRuntime

__all__ = [
    "BreakdownOutcome",
    "CommunityEngine",
    "CommunityPlanningError",
    "CommunityRuntime",
    "NativeCommunityPipeline",
    "film_plan_to_breakdown_data",
    "plan_to_breakdown",
]
