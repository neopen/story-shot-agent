"""Community Engine 装配点。

将社区核心 Stage 的构造从 MultiAgentPipeline 收敛到本类。
Professional 插件通过 plugin_registry 注入，不直接修改本类实现。

装配顺序：先构造社区内置 Stage，再交给 ``stage_factory`` 端口装饰。
插件可以包装或替换 Stage，但必须保持 ``STAGE_SPECS`` 声明的调用契约。
"""

from __future__ import annotations

from typing import Any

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
from penshot.engine.ports.capabilities import COMMUNITY_CAPABILITIES, CapabilitySpec
from penshot.engine.ports.registry import (
    PortName,
    deprecation_warning,
    find_deprecation,
    resolve_port,
)
from penshot.engine.ports.stage import STAGE_SPECS, StageName
from penshot.logger import warning
from penshot.providers.assets import AssetGeneratorAgent

# 进程内已告警的 Stage 弃用项，避免每次构造都重复刷屏
_WARNED_STAGE_DEPRECATIONS: set[str] = set()


def _warn_stage_deprecation(stage: StageName) -> None:
    """同一 Stage 弃用项在一个进程内只告警一次。"""
    if stage.value in _WARNED_STAGE_DEPRECATIONS:
        return
    item = find_deprecation("stage", stage.value)
    if item is None:
        return
    _WARNED_STAGE_DEPRECATIONS.add(stage.value)
    warning(deprecation_warning(item))


class CommunityEngine:
    """社区版核心 Stage 工厂。"""

    DEFAULT_CAPABILITIES = tuple(spec.capability_id for spec in COMMUNITY_CAPABILITIES)

    def __init__(
        self,
        llm: Any = None,
        config: ShotConfig | None = None,
        plugin_registry: Any = None,
    ) -> None:
        self.llm = llm
        self.config = config or ShotConfig()
        self.plugin_registry = plugin_registry
        # 插件未提供时为空，内置 Stage 原样返回
        self._stage_factory = resolve_port(
            None, PortName.STAGE_FACTORY, plugin_registry, None
        )

    @classmethod
    def capabilities(cls) -> tuple[CapabilitySpec, ...]:
        """返回社区版能力矩阵（含版本与对应 Stage）。"""
        return COMMUNITY_CAPABILITIES

    @classmethod
    def default_capabilities(cls) -> tuple[str, ...]:
        """返回社区版默认提供的基础能力 ID。"""
        return cls.DEFAULT_CAPABILITIES

    def create_script_parser(self) -> Any:
        """构造剧本解析 Stage。"""
        return self._apply_stage_factory(
            StageName.SCRIPT_PARSER,
            ScriptParserAgent(llm=self.llm, config=self.config),
        )

    def create_shot_segmenter(self) -> Any:
        """构造分镜生成 Stage。"""
        return self._apply_stage_factory(
            StageName.SHOT_SEGMENTER,
            ShotSegmenterAgent(llm=self.llm, config=self.config),
        )

    def create_video_splitter(self) -> Any:
        """构造视频片段分割 Stage。"""
        return self._apply_stage_factory(
            StageName.VIDEO_SPLITTER,
            VideoSplitterAgent(llm=self.llm, config=self.config),
        )

    def create_prompt_converter(self) -> Any:
        """构造提示词转换 Stage。"""
        return self._apply_stage_factory(
            StageName.PROMPT_CONVERTER,
            PromptConverterAgent(llm=self.llm, config=self.config),
        )

    def create_quality_auditor(self) -> Any:
        """构造规则质量审查 Stage。"""
        return self._apply_stage_factory(
            StageName.QUALITY_AUDITOR,
            QualityAuditorAgent(llm=self.llm, config=self.config),
        )

    def create_continuity_checker(self) -> Any:
        """构造连续性检查 Stage。"""
        return self._apply_stage_factory(
            StageName.CONTINUITY_CHECKER,
            ContinuityGuardianChecker(),
        )

    def create_continuity_repair_generator(self) -> Any:
        """构造连续性修复参数生成 Stage。"""
        return self._apply_stage_factory(
            StageName.CONTINUITY_REPAIR_GENERATOR,
            ContinuityRepairGenerator(),
        )

    def create_style_guardian(self, knowledge_manager: Any) -> Any:
        """构造风格一致性守护 Stage。"""
        return self._apply_stage_factory(
            StageName.STYLE_GUARDIAN,
            PromptStyleGuardian(knowledge_manager),
        )

    def create_asset_generator(self) -> Any:
        """构造资产锚点 Stage。"""
        return self._apply_stage_factory(
            StageName.ASSET_GENERATOR,
            AssetGeneratorAgent(),
        )

    def _apply_stage_factory(self, stage: StageName, default: Any) -> Any:
        """把内置 Stage 交给插件工厂装饰，并校验声明的调用契约。"""
        _warn_stage_deprecation(stage)
        factory = self._stage_factory
        if factory is None:
            return default
        produced = factory.create(stage, default)
        if produced is None:
            raise TypeError(f"stage_factory 未返回 {stage.value} 实现")
        missing = [
            method
            for method in STAGE_SPECS[stage].required_methods
            if not callable(getattr(produced, method, None))
        ]
        if missing:
            raise TypeError(f"{stage.value} 实现缺少 {', '.join(missing)}() 调用契约")
        return produced

    def plugin_available(self, capability_id: str) -> bool:
        """判断已激活插件是否提供指定能力。"""
        registry = self.plugin_registry
        if registry is None:
            return False
        return capability_id in registry.capabilities
