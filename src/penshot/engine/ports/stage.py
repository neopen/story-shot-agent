"""Stage 扩展 SPI。

社区版先构造内置 Stage，再交给插件提供的 ``StageFactoryPort`` 包装或替换。
插件只依赖本模块，不需要 import ``penshot.agents.*`` 私有实现。

每个 Stage 的最小调用契约由 ``STAGE_SPECS`` 声明：

- ``SCRIPT_PARSER``: ``process(script)``
- ``SHOT_SEGMENTER``: ``process(parsed)``
- ``VIDEO_SPLITTER``: ``process(shots, parsed)``
- ``PROMPT_CONVERTER``: ``process(fragments, parsed)``
- ``QUALITY_AUDITOR``: ``qa_process(instructions)``
- ``CONTINUITY_CHECKER``: ``check_with_contract`` / ``check_all_continuity``
  / ``take_snapshot`` / ``check_style_drift_with_guardian``
- ``CONTINUITY_REPAIR_GENERATOR``: ``generate_repair_params``
- ``STYLE_GUARDIAN``: ``initialize_style``
- ``ASSET_GENERATOR``: ``plan_assets`` / ``generate_assets``

契约由 Stage SPI 测试保障；宿主检查返回值非空且具备全部必需方法。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol, runtime_checkable


class StageName(str, Enum):
    """社区核心 Stage 的稳定名称。"""

    SCRIPT_PARSER = "script_parser"
    SHOT_SEGMENTER = "shot_segmenter"
    VIDEO_SPLITTER = "video_splitter"
    PROMPT_CONVERTER = "prompt_converter"
    QUALITY_AUDITOR = "quality_auditor"
    CONTINUITY_CHECKER = "continuity_checker"
    CONTINUITY_REPAIR_GENERATOR = "continuity_repair_generator"
    STYLE_GUARDIAN = "style_guardian"
    ASSET_GENERATOR = "asset_generator"


@dataclass(frozen=True)
class StageSpec:
    """单个 Stage 的公共调用契约。"""

    name: StageName
    required_methods: tuple[str, ...]
    description: str


STAGE_SPECS: Mapping[StageName, StageSpec] = {
    StageName.SCRIPT_PARSER: StageSpec(
        StageName.SCRIPT_PARSER, ("process",), "剧本解析"
    ),
    StageName.SHOT_SEGMENTER: StageSpec(
        StageName.SHOT_SEGMENTER, ("process",), "分镜规划"
    ),
    StageName.VIDEO_SPLITTER: StageSpec(
        StageName.VIDEO_SPLITTER, ("process",), "视频片段分割"
    ),
    StageName.PROMPT_CONVERTER: StageSpec(
        StageName.PROMPT_CONVERTER, ("process",), "提示词转换"
    ),
    StageName.QUALITY_AUDITOR: StageSpec(
        StageName.QUALITY_AUDITOR, ("qa_process",), "规则质量审查"
    ),
    StageName.CONTINUITY_CHECKER: StageSpec(
        StageName.CONTINUITY_CHECKER,
        (
            "check_with_contract",
            "check_all_continuity",
            "take_snapshot",
            "check_style_drift_with_guardian",
        ),
        "连续性检查",
    ),
    StageName.CONTINUITY_REPAIR_GENERATOR: StageSpec(
        StageName.CONTINUITY_REPAIR_GENERATOR,
        ("generate_repair_params",),
        "连续性修复参数生成",
    ),
    StageName.STYLE_GUARDIAN: StageSpec(
        StageName.STYLE_GUARDIAN,
        ("initialize_style",),
        "风格一致性守护",
    ),
    StageName.ASSET_GENERATOR: StageSpec(
        StageName.ASSET_GENERATOR,
        ("plan_assets", "generate_assets"),
        "资产锚点计划与生成",
    ),
}


@runtime_checkable
class StageFactoryPort(Protocol):
    """Stage 装饰器工厂端口。

    宿主先构造社区内置 Stage，再调用 ``create`` 交给插件处理。
    插件可以返回包装对象，也可以直接返回 ``default`` 表示不改变行为。
    """

    def create(self, stage: StageName, default: Any) -> Any:
        """返回与 ``stage`` 调用契约一致的 Stage 实现。"""
        ...


__all__ = ["STAGE_SPECS", "StageFactoryPort", "StageName", "StageSpec"]
