"""同步入口编排选择测试。"""

from __future__ import annotations

import pytest

from penshot.core.domain.planning import SceneRange
from penshot.engine.community import runtime as runtime_module
from penshot.engine.community.runtime import CommunityRuntime


class _FakeNativeEngine:
    def __init__(self, *args, **kwargs) -> None:
        pass


class _FakeLangGraphEngine:
    def __init__(self, *args, **kwargs) -> None:
        pass


class _FakeCreateShotPlan:
    """记录 CreateShotPlan 收到的引擎类型。"""

    def __init__(self, engine, executor) -> None:
        self.engine = engine

    def execute(self, request):
        return type(self.engine).__name__


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.setattr(runtime_module, "_NativePlanningEngine", _FakeNativeEngine)
    monkeypatch.setattr(
        runtime_module, "_LangGraphPlanningEngine", _FakeLangGraphEngine
    )
    monkeypatch.setattr(runtime_module, "CreateShotPlan", _FakeCreateShotPlan)

    instance = object.__new__(CommunityRuntime)
    instance._engine = None
    instance._executor = None
    instance._plugin_registry = None
    instance._knowledge = None
    instance._memory = None
    instance._pipeline = "auto"
    return instance


def test_default_uses_langgraph(runtime) -> None:
    """默认同步规划使用 LangGraph 完整编排。"""
    assert runtime.plan("剧本") == "_FakeLangGraphEngine"


def test_scene_range_uses_native(runtime) -> None:
    """窗口规划使用 Native 快速路径。"""
    assert runtime.plan("剧本", scene_range=SceneRange(0, 1)) == "_FakeNativeEngine"


def test_continuity_context_uses_native(runtime) -> None:
    """跨轮连续性上下文使用 Native 快速路径。"""
    assert (
        runtime.plan("剧本", continuity_context={"total_scenes": 3})
        == "_FakeNativeEngine"
    )


def test_explicit_pipeline_overrides_auto(runtime) -> None:
    """显式 pipeline 覆盖自动选择。"""
    assert runtime.plan("剧本", pipeline="native") == "_FakeNativeEngine"
    assert runtime.plan("剧本", pipeline="langgraph") == "_FakeLangGraphEngine"


def test_unknown_pipeline_is_rejected(runtime) -> None:
    """未知编排方式明确报错。"""
    with pytest.raises(ValueError, match="未知编排方式"):
        runtime.plan("剧本", pipeline="unknown")
