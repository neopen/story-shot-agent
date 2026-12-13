"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: script_memory.py
@Description: 剧本级工作记忆 - 社区版仅保留单次请求的短期层
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/30 13:10
"""

from datetime import datetime
from typing import Any

from penshot.engine.community.retrieval.lexical import lexical_score
from penshot.engine.community.retrieval.memory.memory_context import MemoryContext
from penshot.engine.community.retrieval.memory.memory_models import (
    MemoryConfig,
    MemoryLevel,
)
from penshot.engine.community.retrieval.memory.short_term_memory import ShortTermMemory
from penshot.logger import debug, info


class ScriptMemory:
    """剧本级单次请求工作记忆（社区版只保留短期层）。"""

    def __init__(
        self, script_id: str, llm: Any = None, config: MemoryConfig | None = None
    ):
        self.script_id = script_id
        self.config = config or MemoryConfig()
        # 中期/长期能力已迁至 Pro；此处 llm 仅保留参数兼容，不再参与摘要
        self._llm = llm

        self.short_term = ShortTermMemory(self.config, script_id)
        # 兼容旧读取方：未启用层统一返回 disabled 统计
        self.medium_term = None
        self.long_term = None

        self.metadata: dict[str, Any] = {
            "created_at": datetime.now().isoformat(),
            "last_accessed": datetime.now().isoformat(),
        }

        info(f"初始化任务记忆: script_id={script_id}")

    def add(
        self,
        input_text: str,
        output_text: str,
        level: MemoryLevel | str = MemoryLevel.SHORT_TERM,
        metadata: dict | None = None,
    ):
        """添加记忆；所有级别均落到单次请求的短期工作上下文。"""
        self.metadata["last_accessed"] = datetime.now().isoformat()
        self.short_term.add(input_text, output_text, metadata)
        debug(f"写入工作记忆: script={self.script_id}, level={_level_value(level)}")

    def add_stage(self, stage_name: str, content: str, metadata: dict | None = None):
        """添加阶段记忆；社区版仅保留在短期层。"""
        self.metadata["last_accessed"] = datetime.now().isoformat()
        self.short_term.add(stage_name, content, metadata)

    def recall(
        self, query: str, level: MemoryLevel | str | None = None, k: int = 3
    ) -> MemoryContext:
        """回忆短期工作记忆；中期/长期层不再存在。"""
        context = MemoryContext()
        recent = self.short_term.get_recent(k)
        if query:
            matched = [
                item
                for item in recent
                if query in str(item.get("content", ""))
                or query in str(item.get("output", ""))
                or query == item.get("metadata", {}).get("key")
            ]
            if matched:
                recent = matched
        context.short_term = recent
        return context

    def search(
        self,
        query: str,
        k: int = 3,
        level: MemoryLevel | str = MemoryLevel.LONG_TERM,
    ) -> list[dict]:
        """在当前脚本的短期 KV 上做本地词法检索。"""
        scored = [
            {
                "content": f"{key}: {value}",
                "score": lexical_score(query, f"{key}: {value}", None),
                "metadata": {"memory_key": key},
            }
            for key, value in self.short_term.iter_key_values().items()
        ]
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[:k]

    def get_stats(self) -> dict[str, Any]:
        """获取统计信息；中期/长期层固定为未启用。"""
        return {
            "script_id": self.script_id,
            "short_term": self.short_term.get_stats(),
            "medium_term": {"enabled": False},
            "long_term": {"enabled": False},
            "metadata": self.metadata,
        }

    def clear(self):
        """清空工作记忆。"""
        self.short_term.clear()
        self.metadata["cleared_at"] = datetime.now().isoformat()


def _level_value(level: MemoryLevel | str | None) -> str:
    """把记忆级别归一为字符串，便于日志与端口实现共用。"""
    return str(getattr(level, "value", level) or "short_term")
