"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: memory_models.py
@Description: 记忆系统配置模型
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/4/1
"""

from dataclasses import dataclass
from enum import Enum


class MemoryLevel(str, Enum):
    """记忆级别"""

    EPHEMERAL = "ephemeral"  # 瞬时记忆（当前会话）
    SHORT_TERM = "short_term"  # 短期记忆（滑动窗口）
    MEDIUM_TERM = "medium_term"  # 中期记忆（摘要压缩）
    LONG_TERM = "long_term"  # 长期记忆（JSON 持久化与本地词法检索）


@dataclass
class MemoryConfig:
    """记忆配置。

    社区版只保留单次请求的短期工作上下文；中期摘要与长期持久化
    已迁至 Pro/Enterprise，通过 ``MemoryPort`` 注入。
    """

    short_term_size: int = 20
    short_term_ttl: int = 3600  # 秒
