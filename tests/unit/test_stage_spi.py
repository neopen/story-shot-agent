"""Stage SPI 装饰器装配测试。"""

from __future__ import annotations

from typing import Any

import pytest

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.agent import QualityAuditorAgent
from penshot.agents.script_parser.agent import ScriptParserAgent
from penshot.agents.shot_planner.agent import ShotSegmenterAgent
from penshot.agents.storyboard_generator.agent import VideoSplitterAgent
from penshot.config.shot_config import ShotConfig
from penshot.engine.community.engine import CommunityEngine
from penshot.engine.community.pipeline import NativeCommunityPipeline
from penshot.engine.community.workflow.workflow_pipeline import MultiAgentPipeline
from penshot.engine.ports.stage import StageName
from penshot.plugins import (
    Plugin,
    PluginConfigurationError,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PortProvider,
)


def _manifest(
    plugin_id: str = "example.stage", permissions: tuple[str, ...] = ()
) -> PluginManifest:
    """创建符合公共清单结构的最小插件清单。"""
    return PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id=plugin_id,
            plugin_version="1.0.0",
            edition="professional",
            capabilities=[],
        ),
        entrypoint="example.stage:Plugin",
        permissions=list(permissions),
        configuration={},
    )


class _StageWrapper:
    """保留 Stage 调用契约的包装对象。"""

    def __init__(self, stage: StageName, default: Any) -> None:
        self.stage = stage
        self.default = default

    def process(self, *args: Any, **kwargs: Any) -> Any:
        return self.default.process(*args, **kwargs)

    def qa_process(self, *args: Any, **kwargs: Any) -> Any:
        return self.default.qa_process(*args, **kwargs)


class _RecordingFactory:
    """记录宿主传入的 Stage 并返回包装对象。"""

    def __init__(self) -> None:
        self.calls: list[tuple[StageName, Any]] = []

    def create(self, stage: StageName, default: Any) -> _StageWrapper:
        self.calls.append((stage, default))
        return _StageWrapper(stage, default)


class _StagePlugin(Plugin):
    """提供 stage_factory 端口的测试插件。"""

    def __init__(
        self,
        factory: Any = None,
        *,
        port_name: str = "stage_factory",
    ) -> None:
        self.manifest = _manifest()
        self.factory = factory or _RecordingFactory()
        self.port_name = port_name

    def ports(self) -> tuple[PortProvider, ...]:
        return (PortProvider(self.port_name, lambda: self.factory),)


def _engine_with_plugin(factory: Any) -> CommunityEngine:
    registry = PluginRegistry().register(_StagePlugin(factory))
    return CommunityEngine(
        config=ShotConfig(enable_llm=False), plugin_registry=registry
    )


def test_default_engine_returns_builtin_stages() -> None:
    """未配置插件时返回社区内置 Stage。"""
    engine = CommunityEngine(config=ShotConfig(enable_llm=False))

    assert isinstance(engine.create_script_parser(), ScriptParserAgent)
    assert isinstance(engine.create_shot_segmenter(), ShotSegmenterAgent)
    assert isinstance(engine.create_video_splitter(), VideoSplitterAgent)
    assert isinstance(engine.create_prompt_converter(), PromptConverterAgent)
    assert isinstance(engine.create_quality_auditor(), QualityAuditorAgent)


def test_stage_factory_wraps_all_builtin_stages() -> None:
    """插件工厂按 StageName 逐个装饰内置 Stage。"""
    factory = _RecordingFactory()
    engine = _engine_with_plugin(factory)

    produced = [
        engine.create_script_parser(),
        engine.create_shot_segmenter(),
        engine.create_video_splitter(),
        engine.create_prompt_converter(),
        engine.create_quality_auditor(),
    ]

    assert [call[0] for call in factory.calls] == list(StageName)
    assert [item.stage for item in produced] == list(StageName)
    assert isinstance(factory.calls[0][1], ScriptParserAgent)
    assert isinstance(factory.calls[4][1], QualityAuditorAgent)


def test_native_pipeline_uses_stage_factory() -> None:
    """Native 快速路径通过 CommunityEngine 获得被装饰的 Stage。"""
    factory = _RecordingFactory()
    pipeline = NativeCommunityPipeline("script_1", engine=_engine_with_plugin(factory))

    assert isinstance(pipeline.script_parser, _StageWrapper)
    assert isinstance(pipeline.quality_auditor, _StageWrapper)
    assert len(factory.calls) == len(StageName)


def test_langgraph_pipeline_uses_stage_factory() -> None:
    """LangGraph 路径与 Native 共用同一 Stage 装配入口。"""
    factory = _RecordingFactory()
    registry = PluginRegistry().register(_StagePlugin(factory))
    pipeline = object.__new__(MultiAgentPipeline)
    pipeline.script_id = "script_1"
    pipeline.task_id = "task_1"
    pipeline.config = ShotConfig(enable_llm=False)
    pipeline.llm = None
    pipeline.plugin_registry = registry
    pipeline.progress_sink = None
    pipeline.human_decision_port = None
    pipeline.workflow_logger = object()

    pipeline._init_agents()

    assert isinstance(pipeline.script_parser, _StageWrapper)
    assert isinstance(pipeline.video_splitter, _StageWrapper)
    assert len(factory.calls) == len(StageName)


def test_stage_factory_must_return_usable_stage() -> None:
    """返回空值或缺少调用契约时立即失败。"""

    class _NoneFactory:
        def create(self, stage: StageName, default: Any) -> None:
            return None

    class _BrokenFactory:
        def create(self, stage: StageName, default: Any) -> object:
            return object()

    with pytest.raises(TypeError, match="未返回"):
        _engine_with_plugin(_NoneFactory()).create_script_parser()
    with pytest.raises(TypeError, match="process"):
        _engine_with_plugin(_BrokenFactory()).create_script_parser()
    with pytest.raises(TypeError, match="qa_process"):
        _engine_with_plugin(_BrokenFactory()).create_quality_auditor()


def test_plugin_registry_rejects_unknown_port() -> None:
    """插件只能声明冻结清单内的端口名。"""
    with pytest.raises(PluginConfigurationError, match="未知端口"):
        PluginRegistry().register(_StagePlugin(port_name="llm"))
