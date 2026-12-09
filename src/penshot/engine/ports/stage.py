"""Stage 扩展 SPI。

社区版先构造内置 Stage，再交给插件提供的 ``StageFactoryPort`` 包装或替换。
插件只依赖本模块，不需要 import ``penshot.agents.*`` 私有实现。

返回对象必须保持同名 Stage 的调用契约：

- ``SCRIPT_PARSER``: ``process(script)``
- ``SHOT_SEGMENTER``: ``process(parsed)``
- ``VIDEO_SPLITTER``: ``process(shots, parsed)``
- ``PROMPT_CONVERTER``: ``process(fragments, parsed)``
- ``QUALITY_AUDITOR``: ``qa_process(instructions)``

契约由 Stage SPI 测试保障；宿主只检查返回值非空且具备对应方法。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Protocol, runtime_checkable


class StageName(str, Enum):
    """社区核心 Stage 的稳定名称。"""

    SCRIPT_PARSER = "script_parser"
    SHOT_SEGMENTER = "shot_segmenter"
    VIDEO_SPLITTER = "video_splitter"
    PROMPT_CONVERTER = "prompt_converter"
    QUALITY_AUDITOR = "quality_auditor"


@runtime_checkable
class StageFactoryPort(Protocol):
    """Stage 装饰器工厂端口。

    宿主先构造社区内置 Stage，再调用 ``create`` 交给插件处理。
    插件可以返回包装对象，也可以直接返回 ``default`` 表示不改变行为。
    """

    def create(self, stage: StageName, default: Any) -> Any:
        """返回与 ``stage`` 调用契约一致的 Stage 实现。"""
        ...


__all__ = ["StageFactoryPort", "StageName"]
