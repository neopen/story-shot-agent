"""Stage SPI 装饰器装配测试。"""

from __future__ import annotations

from typing import Any

import pytest

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.agent import QualityAuditorAgent
from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.agents.quality_validator.continuity.continuity_repair_generator import (
    ContinuityRepairGenerator,
)
from penshot.agents.quality_validator.continuity.prompt_style_guardian import (
    PromptStyleGuardian,
)
from penshot.agents.script_parser.agent import ScriptParserAgent
from penshot.agents.shot_planner.agent import ShotSegmenterAgent
from penshot.agents.storyboard_generator.agent import VideoSplitterAgent
from penshot.config.shot_config import ShotConfig
from penshot.engine.community.engine import CommunityEngine
from penshot.engine.community.pipeline import NativeCommunityPipeline
from penshot.engine.community.workflow.workflow_pipeline import MultiAgentPipeline
from penshot.engine.ports import SpiDeprecation
from penshot.engine.ports.stage import STAGE_SPECS, StageName
from penshot.plugins import (
    Plugin,
    PluginCompatibilityError,
    PluginConfigurationError,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PortProvider,
)
from penshot.providers.assets import AssetGeneratorAgent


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

    def __getattr__(self, name: str) -> Any:
        """未显式包装的调用与属性统一委托给内置 Stage。"""
        return getattr(self.default, name)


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
        version: str = "1.0",
    ) -> None:
        self.manifest = _manifest()
        self.factory = factory or _RecordingFactory()
        self.port_name = port_name
        self.version = version

    def ports(self) -> tuple[PortProvider, ...]:
        return (
            PortProvider(self.port_name, lambda: self.factory, version=self.version),
        )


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
    assert isinstance(engine.create_continuity_checker(), ContinuityGuardianChecker)
    assert isinstance(
        engine.create_continuity_repair_generator(), ContinuityRepairGenerator
    )
    assert isinstance(engine.create_style_guardian(object()), PromptStyleGuardian)
    assert isinstance(engine.create_asset_generator(), AssetGeneratorAgent)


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
        engine.create_continuity_checker(),
        engine.create_continuity_repair_generator(),
        engine.create_style_guardian(object()),
        engine.create_asset_generator(),
    ]

    assert [call[0] for call in factory.calls] == list(StageName)
    assert [item.stage for item in produced] == list(StageName)
    assert isinstance(factory.calls[0][1], ScriptParserAgent)
    assert isinstance(factory.calls[4][1], QualityAuditorAgent)
    assert isinstance(factory.calls[5][1], ContinuityGuardianChecker)
    assert isinstance(factory.calls[8][1], AssetGeneratorAgent)


def test_native_pipeline_uses_stage_factory() -> None:
    """Native 快速路径通过 CommunityEngine 获得被装饰的 Stage。"""
    factory = _RecordingFactory()
    pipeline = NativeCommunityPipeline("script_1", engine=_engine_with_plugin(factory))

    assert isinstance(pipeline.script_parser, _StageWrapper)
    assert isinstance(pipeline.quality_auditor, _StageWrapper)
    assert isinstance(pipeline.continuity_checker, _StageWrapper)
    assert {call[0] for call in factory.calls} == {
        StageName.SCRIPT_PARSER,
        StageName.SHOT_SEGMENTER,
        StageName.VIDEO_SPLITTER,
        StageName.PROMPT_CONVERTER,
        StageName.QUALITY_AUDITOR,
        StageName.CONTINUITY_CHECKER,
    }


def test_native_pipeline_forwards_registry_to_default_engine(monkeypatch) -> None:
    """未显式传 engine 时，plugin_registry 仍需传给 CommunityEngine。"""
    captured: dict[str, Any] = {}

    class _Engine:
        def __init__(self, *, plugin_registry: Any = None) -> None:
            captured["plugin_registry"] = plugin_registry

        def create_script_parser(self) -> object:
            return object()

        def create_shot_segmenter(self) -> object:
            return object()

        def create_video_splitter(self) -> object:
            return object()

        def create_prompt_converter(self) -> object:
            return object()

        def create_quality_auditor(self) -> object:
            return object()

        def create_continuity_checker(self) -> object:
            return object()

    monkeypatch.setattr("penshot.engine.community.pipeline.CommunityEngine", _Engine)
    registry = PluginRegistry().register(_StagePlugin())
    NativeCommunityPipeline("script_1", plugin_registry=registry)

    assert captured["plugin_registry"] is registry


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
    assert isinstance(pipeline.workflow_nodes.checker, _StageWrapper)
    assert isinstance(pipeline.workflow_nodes.style_guardian, _StageWrapper)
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
    with pytest.raises(TypeError, match="check_with_contract"):
        _engine_with_plugin(_BrokenFactory()).create_continuity_checker()


def test_stage_specs_cover_all_stage_names() -> None:
    """每个 Stage 都必须声明可执行的调用契约。"""
    assert set(STAGE_SPECS) == set(StageName)
    assert all(spec.name is stage for stage, spec in STAGE_SPECS.items())
    assert all(spec.required_methods for spec in STAGE_SPECS.values())


def test_deprecated_stage_warns_once_per_process(monkeypatch) -> None:
    """Stage 弃用项在构造时告警，同一进程只告警一次。"""
    item = SpiDeprecation(
        kind="stage",
        name=StageName.ASSET_GENERATOR.value,
        deprecated_since="0.4.9",
        removal_version="1.0.0",
        replacement="asset_generator_v2",
    )
    messages: list[str] = []
    monkeypatch.setattr("penshot.engine.ports.registry.SPI_DEPRECATIONS", (item,))
    monkeypatch.setattr(
        "penshot.engine.community.engine._WARNED_STAGE_DEPRECATIONS", set()
    )
    monkeypatch.setattr(
        "penshot.engine.community.engine.warning",
        lambda message: messages.append(message),
    )

    engine = CommunityEngine(config=ShotConfig(enable_llm=False))
    engine.create_asset_generator()
    engine.create_asset_generator()

    assert len(messages) == 1
    assert StageName.ASSET_GENERATOR.value in messages[0]


def test_plugin_registry_rejects_incompatible_port_version() -> None:
    """端口实现版本必须与宿主 SPI 版本兼容。"""
    with pytest.raises(PluginCompatibilityError, match="stage_factory"):
        PluginRegistry().register(_StagePlugin(version="2.0"))


def test_plugin_registry_rejects_unknown_port() -> None:
    """插件只能声明冻结清单内的端口名。"""
    with pytest.raises(PluginConfigurationError, match="未知端口"):
        PluginRegistry().register(_StagePlugin(port_name="llm"))
