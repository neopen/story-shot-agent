"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: memory_manager.py
@Description: 统一记忆管理器 - 支持剧本级隔离
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/30 13:10
"""
from datetime import datetime
from typing import Any

from penshot.engine.community.retrieval.memory.long_term_memory import LongTermMemory
from penshot.engine.community.retrieval.memory.memory_context import MemoryContext
from penshot.engine.community.retrieval.memory.memory_models import (
    MemoryConfig,
    MemoryLevel,
)
from penshot.engine.community.retrieval.memory.short_term_memory import ShortTermMemory
from penshot.logger import debug, info


class ScriptMemory:
    """剧本级记忆（组合三种记忆）"""

    def __init__(self, script_id: str, llm: Any = None, config: MemoryConfig | None = None):
        self.script_id = script_id
        self.config = config or MemoryConfig()

        # 短期记忆：单次请求内的临时工作状态，社区版默认唯一启用的层
        self.short_term = ShortTermMemory(self.config, script_id)

        # 中期记忆：动态摘要属于 Pro/Enterprise 能力，需显式开启并提供 LLM
        self.medium_term = None
        if self.config.medium_term_enabled and llm is not None:
            # 延迟导入，避免默认路径加载 LangChain
            from penshot.engine.community.retrieval.memory.medium_term_memory import (
                MediumTermMemory,
            )

            self.medium_term = MediumTermMemory(llm, self.config, script_id)
        else:
            debug(f"中期记忆未启用: {script_id}")

        # 长期记忆：跨运行持久化属于 Pro/Enterprise 能力，需显式开启
        self.long_term = None
        if self.config.long_term_enabled:
            self.long_term = LongTermMemory(self.config, script_id)
        else:
            debug(f"长期记忆未启用: {script_id}")

        # 元数据
        self.metadata: dict[str, Any] = {
            "created_at": datetime.now().isoformat(),
            "last_accessed": datetime.now().isoformat()
        }

        info(f"初始化任务记忆: script_id={script_id}")

    def add(self, input_text: str, output_text: str, level: MemoryLevel = MemoryLevel.SHORT_TERM,
            metadata: dict | None = None):
        """添加记忆"""
        self.metadata["last_accessed"] = datetime.now().isoformat()

        # 始终添加到短期记忆
        self.short_term.add(input_text, output_text, metadata)

        # 根据级别或重要性决定是否流转到中期/长期；未启用的层直接跳过
        if level == MemoryLevel.MEDIUM_TERM:
            if self.medium_term is not None:
                self.medium_term.add(input_text, output_text, metadata)
        elif level == MemoryLevel.LONG_TERM and self.long_term:
            # KV 精确读取与本地词法检索互为补充
            self.long_term.set_value(input_text, output_text)
            combined = f"问题: {input_text}\n回答: {output_text}"
            self.long_term.add(combined, {**(metadata or {}), "memory_key": input_text})
        else:
            # 自动流转：重要的短期记忆提升到中期
            if metadata and metadata.get("important", False) and self.medium_term is not None:
                self.medium_term.add(input_text, output_text, metadata)

            # 达到一定数量后，压缩到中期记忆
            short_term_stats = self.short_term.get_stats()
            if (
                self.medium_term is not None
                and short_term_stats.get("message_count", 0) >= self.short_term.max_size * 0.8
            ):
                # 将短期记忆摘要添加到中期
                recent = self.short_term.get_recent(5)
                summary_content = "\n".join([f"Q: {m['content']}\nA: {m.get('output', '')}" for m in recent])
                self.medium_term.add("short_term_summary", summary_content, {"auto_summary": True})

    def add_stage(self, stage_name: str, content: str, metadata: dict | None = None):
        """添加阶段记忆（特殊处理）"""
        self.metadata["last_accessed"] = datetime.now().isoformat()

        # 添加到中期记忆；未启用时仅保留在短期层
        if self.medium_term is not None:
            self.medium_term.add(stage_name, content, metadata)

        # 如果内容重要，也添加到长期记忆
        if metadata and metadata.get("important") and self.long_term:
            self.long_term.set_value(stage_name, content)
            self.long_term.add(
                f"阶段: {stage_name}\n{content}",
                {**metadata, "memory_key": stage_name},
            )

    def recall(self, query: str, level: MemoryLevel | None = None,
               k: int = 3) -> MemoryContext:
        """回忆记忆，返回融合上下文"""
        context = MemoryContext()

        if level is None or level == MemoryLevel.SHORT_TERM:
            # 获取短期记忆；query 命中内容/元数据时优先返回相关条目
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

        if (level is None or level == MemoryLevel.MEDIUM_TERM) and self.medium_term is not None:
            # 优先按 key 精确取值，否则返回整体摘要
            if self.medium_term.has_value(query):
                context.medium_term = self.medium_term.get_value(query)
            else:
                context.medium_term = self.medium_term.get_summary()

        if (level is None or level == MemoryLevel.LONG_TERM) and self.long_term:
            # 按 key 精确命中优先，再补充本地词法检索结果
            memories = []
            if self.long_term.has_value(query):
                memories.append(
                    {
                        "content": self.long_term.get_value(query),
                        "score": 1.0,
                        "metadata": {"memory_key": query, "exact": True},
                    }
                )
            for item in self.long_term.search(query, k):
                if item.get("metadata", {}).get("memory_key") == query:
                    continue
                memories.append(item)
            context.long_term = memories[:k]

        return context

    def search(self, query: str, k: int = 3, level: MemoryLevel = MemoryLevel.LONG_TERM) -> list[dict]:
        """本地词法搜索"""
        if level == MemoryLevel.LONG_TERM and self.long_term:
            results = []
            if self.long_term.has_value(query):
                results.append(
                    {
                        "content": self.long_term.get_value(query),
                        "score": 1.0,
                        "metadata": {"memory_key": query, "exact": True},
                    }
                )
            results.extend(self.long_term.search(query, k))
            return results[:k]
        elif level == MemoryLevel.SHORT_TERM:
            # 短期记忆的简单关键词搜索
            recent = self.short_term.get_recent(k * 2)
            return [
                       item for item in recent
                       if query.lower() in item.get("content", "").lower()
                   ][:k]
        return []

    def get_stats(self) -> dict[str, Any]:
        """获取统计信息"""
        return {
            "script_id": self.script_id,
            "short_term": self.short_term.get_stats(),
            "medium_term": self.medium_term.get_stats() if self.medium_term else {"enabled": False},
            "long_term": self.long_term.get_stats() if self.long_term else {"enabled": False},
            "metadata": self.metadata
        }

    def clear(self):
        """清空所有记忆"""
        self.short_term.clear()
        if self.medium_term:
            self.medium_term.clear()
        if self.long_term:
            self.long_term.clear()
        self.metadata["cleared_at"] = datetime.now().isoformat()
