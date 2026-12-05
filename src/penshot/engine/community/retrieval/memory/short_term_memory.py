"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: short_term_memory.py
@Description: 短期工作记忆 - 单次请求内的消息缓冲与按 key 存取，纯 Python 实现
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/4/1
"""

from collections import deque
from typing import Any

from penshot.engine.community.retrieval.memory.base_memory_layer import BaseMemoryLayer
from penshot.engine.community.retrieval.memory.memory_models import MemoryConfig
from penshot.logger import debug


class ShortTermMemory(BaseMemoryLayer):
    """短期工作记忆。

    社区版只保留单次请求内的临时状态：滑动消息缓冲 + 按 key 的 KV。
    不做文件或 Redis 持久化；跨运行记忆由 Pro 的 ``MemoryPort`` 承担。
    """

    backend_type = "short_term"

    def __init__(self, config: MemoryConfig, script_id: str):
        """
        初始化短期记忆

        Args:
            config: 记忆配置
            script_id: 剧本ID，用于统计与隔离标识
        """
        super().__init__(config, script_id)
        self.max_size = config.short_term_size
        self._message_buffer: deque[dict[str, Any]] = deque(maxlen=self.max_size)
        debug(
            f"初始化短期记忆: script={script_id}, size={self.max_size}, "
            f"ttl={config.short_term_ttl}"
        )

    def add(
        self, input_text: str, output_text: str, metadata: dict | None = None
    ) -> None:
        """
        添加交互记忆

        Args:
            input_text: 输入文本（同时作为 KV 的 key）
            output_text: 输出文本
            metadata: 元数据
        """
        # 按 input_text 作为 key 写入 KV，保证 MemoryManager.get 可按 key 命中
        self.set_value(input_text, output_text)

        entry_metadata = dict(metadata or {})
        entry_metadata.setdefault("key", input_text)
        self._message_buffer.append(
            {
                "input": input_text,
                "output": output_text,
                "metadata": entry_metadata,
                "timestamp": None,
            }
        )
        debug(f"短期记忆当前大小: {len(self._message_buffer)}")

    def get_recent(self, n: int | None = None) -> list[dict]:
        """
        获取最近的 N 条记忆

        Args:
            n: 返回数量，默认使用 max_size

        Returns:
            记忆列表
        """
        count = self.max_size if n is None else n
        recent = list(self._message_buffer)[-count:]
        return [
            {
                "role": "user",
                "content": msg["input"],
                "output": msg["output"],
                "metadata": msg.get("metadata", {}),
                "timestamp": msg.get("timestamp"),
            }
            for msg in recent
        ]

    def get_all_messages(self) -> list[dict]:
        """获取全部消息（用户/助手成对展开）。"""
        messages: list[dict] = []
        for msg in self._message_buffer:
            messages.append({"role": "user", "content": msg["input"]})
            if msg["output"]:
                messages.append({"role": "assistant", "content": msg["output"]})
        return messages

    def iter_key_values(self) -> dict[str, Any]:
        """返回 KV 快照，供本地词法检索使用。"""
        return dict(self._key_values)

    def _clear_backend(self) -> None:
        """清空短期记忆的消息缓冲。"""
        self._message_buffer.clear()
        debug(f"清空短期记忆: script={self.script_id}")

    def _extra_stats(self) -> dict[str, Any]:
        return {
            "message_count": len(self._message_buffer),
            "max_size": self.max_size,
            "ttl": self.config.short_term_ttl,
        }
