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

from penshot.utils.redis_utils import get_redis_url


class MemoryLevel(str, Enum):
    """记忆级别"""
    EPHEMERAL = "ephemeral"  # 瞬时记忆（当前会话）
    SHORT_TERM = "short_term"  # 短期记忆（滑动窗口）
    MEDIUM_TERM = "medium_term"  # 中期记忆（摘要压缩）
    LONG_TERM = "long_term"  # 长期记忆（JSON 持久化与本地词法检索）


@dataclass
class MemoryConfig:
    """记忆配置。

    社区版默认只启用短期工作记忆（单次请求内的临时状态）；
    中期摘要与长期持久记忆属于 Pro/Enterprise 能力，需显式开启后才会生效。
    即便开启，也只是 Community 侧的可选适配，不构成默认运行时依赖。
    """
    term_persist_path: str | None = "data/memory/"  # 文件持久化路径

    # 短期记忆配置（单次请求工作上下文，可使用Redis）
    short_term_size: int = 20
    short_term_ttl: int = 3600  # 秒
    short_term_redis_url: str | None = get_redis_url()  # Redis URL（可选）

    # 中期记忆配置（动态摘要，默认关闭；属 Pro/Enterprise 能力）
    medium_term_enabled: bool = False
    medium_term_max_tokens: int = 500
    medium_term_summary_prompt: str | None = None

    # 长期记忆配置（跨运行持久化，默认关闭；属 Pro/Enterprise 能力）
    long_term_enabled: bool = False
    long_term_k: int = 3
    long_term_score_threshold: float = 0.7
    long_term_max_documents: int = 500  # 本地记录保留上限
