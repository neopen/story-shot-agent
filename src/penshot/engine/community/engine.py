"""Community Engine 装配点。

将社区核心 Stage 的构造从 MultiAgentPipeline 收敛到本类。
Professional 插件通过 plugin_registry 注入，不直接修改本类实现。
"""

from __future__ import annotations

from typing import Any

from penshot.neopen.agent.prompt_converter_agent import PromptConverterAgent
from penshot.neopen.agent.quality_auditor_agent import QualityAuditorAgent
from penshot.neopen.agent.script_parser_agent import ScriptParserAgent
from penshot.neopen.agent.shot_segmenter_agent import ShotSegmenterAgent
from penshot.neopen.agent.video_splitter_agent import VideoSplitterAgent
from penshot.neopen.shot_config import ShotConfig


class CommunityEngine:
    """社区版核心 Stage 工厂。"""

    DEFAULT_CAPABILITIES = (
        "script.parse.basic",
        "story.analyze.basic",
        "storyboard.generate.basic",
        "prompt.optimize.basic",
    )

    def __init__(
        self,
        llm: Any = None,
        config: ShotConfig | None = None,
        plugin_registry: Any = None,
    ) -> None:
        self.llm = llm
        self.config = config or ShotConfig()
        self.plugin_registry = plugin_registry

    @classmethod
    def default_capabilities(cls) -> tuple[str, ...]:
        """返回社区版默认提供的基础能力。"""
        return cls.DEFAULT_CAPABILITIES

    def create_script_parser(self) -> ScriptParserAgent:
        """构造剧本解析 Stage。"""
        return ScriptParserAgent(llm=self.llm, config=self.config)

    def create_shot_segmenter(self) -> ShotSegmenterAgent:
        """构造分镜生成 Stage。"""
        return ShotSegmenterAgent(llm=self.llm, config=self.config)

    def create_video_splitter(self) -> VideoSplitterAgent:
        """构造视频片段分割 Stage。"""
        return VideoSplitterAgent(llm=self.llm, config=self.config)

    def create_prompt_converter(self) -> PromptConverterAgent:
        """构造提示词转换 Stage。"""
        return PromptConverterAgent(llm=self.llm, config=self.config)

    def create_quality_auditor(self) -> QualityAuditorAgent:
        """构造规则质量审查 Stage。"""
        return QualityAuditorAgent(llm=self.llm, config=self.config)

    def plugin_available(self, capability_id: str) -> bool:
        """判断已激活插件是否提供指定能力。"""
        registry = self.plugin_registry
        if registry is None:
            return False
        return capability_id in registry.capabilities
