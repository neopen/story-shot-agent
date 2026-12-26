"""配置分层与厂商识别契约测试。"""

from __future__ import annotations

import pytest

from penshot.config.ai_config import AIConfig
from penshot.providers.client_config import ClientType, detect_ai_provider_by_url


def test_detect_ai_provider_rejects_empty_base_url() -> None:
    """非法 base_url 使用 ValueError 表示参数错误而非导入错误。"""
    with pytest.raises(ValueError):
        detect_ai_provider_by_url("")

    assert detect_ai_provider_by_url("https://api.openai.com/v1") is ClientType.OPENAI
    assert detect_ai_provider_by_url("http://localhost:11434") is ClientType.OLLAMA


def test_ai_config_is_provider_independent() -> None:
    """配置层不依赖 providers 实现，且不暴露跨层构建方法。"""
    config = AIConfig()

    assert config.has_llm_config() is False
    assert config.has_embed_config() is False
    assert not hasattr(config, "get_llm_by_config")
    assert not hasattr(config, "get_embed_by_config")
