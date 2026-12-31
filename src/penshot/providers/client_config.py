"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: client_config.py
@Description: LLM 客户端厂商识别与配置类型
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/11 16:31
"""

from enum import Enum, unique
from urllib.parse import urlparse


@unique
class ClientType(Enum):
    """支持的 LLM 客户端类型。"""

    OPENAI = "openai"
    OLLAMA = "ollama"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"
    HUGGINGFACE = "huggingface"


def get_client_type(client_type_str: str) -> ClientType:
    """按名称解析客户端类型，未知名称抛出 ValueError。"""
    normalized = client_type_str.lower()
    for client_type in ClientType:
        if client_type.value == normalized:
            return client_type

    raise ValueError(f"Invalid client_type: {client_type_str}")


def detect_ai_provider_by_url(base_url: str) -> ClientType:
    """根据 ``base_url`` 识别 AI 服务厂商。

    支持厂商：
        - openai:      api.openai.com（含子域）
        - qwen:        dashscope.aliyuncs.com（阿里云 DashScope，含子域）
        - deepseek:    api.deepseek.com（含子域）
        - huggingface: huggingface.co（含子域）
        - 其他自建/兼容端点：回落到 Ollama 兼容客户端

    Raises:
        ValueError: ``base_url`` 为空或不是字符串。
    """
    if not base_url or not isinstance(base_url, str):
        raise ValueError(f"无效的 base_url: {base_url!r}")

    parsed = urlparse(base_url)
    host = parsed.hostname.lower() if parsed.hostname else ""

    def _host_matches(domain: str) -> bool:
        return host == domain or host.endswith(f".{domain}")

    if _host_matches("openai.com"):
        return ClientType.OPENAI
    if _host_matches("aliyuncs.com"):
        return ClientType.QWEN
    if _host_matches("deepseek.com"):
        return ClientType.DEEPSEEK
    if _host_matches("huggingface.co"):
        return ClientType.HUGGINGFACE
    return ClientType.OLLAMA


__all__ = [
    "ClientType",
    "detect_ai_provider_by_url",
    "get_client_type",
]
