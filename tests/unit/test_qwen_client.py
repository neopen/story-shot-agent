"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: test_qwen_client.py
@Description: Qwen 客户端连接方式分流与参数传递回归测试
@Author: neopen
"""

from langchain_community.chat_models import ChatTongyi
from langchain_community.embeddings import DashScopeEmbeddings
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from penshot.config.ai_config import AIConfig
from penshot.config.config_models import EmbeddingBaseConfig, LLMBaseConfig
from penshot.providers.embedding_compat import DimensionFallbackEmbeddings
from penshot.providers.llm.qwen_client import QwenClient

MAAS_API_URL = "https://llm-demo.cn-beijing.maas.aliyuncs.com/api/v1"
MAAS_COMPAT_URL = "https://llm-demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
PUBLIC_NATIVE_URL = "https://dashscope.aliyuncs.com/api/v1"


def _build_client(
    llm_base_url: str, embed_base_url: str = "", **llm_overrides
) -> QwenClient:
    """构造使用假密钥的 QwenClient，仅用于分支选择校验（不发起网络请求）"""
    config = AIConfig(
        llm=LLMBaseConfig(
            base_url=llm_base_url,
            api_key="sk-test",
            model_name="qwen-test",
            timeout=30,
            max_tokens=128,
            **llm_overrides,
        ),
        embed=EmbeddingBaseConfig(
            base_url=embed_base_url or llm_base_url,
            api_key="sk-test",
            model_name="qwen-test-embed",
            dimensions=1536,
        ),
    )
    return QwenClient(config)


def test_private_maas_api_path_uses_openai_compatible_route():
    """私有 MaaS 的 /api/v1 应自动规范到 compatible-mode 并走 ChatOpenAI"""
    llm = _build_client(MAAS_API_URL).create_chat_model()

    assert isinstance(llm, ChatOpenAI)
    assert llm.openai_api_base == MAAS_COMPAT_URL


def test_public_dashscope_native_path_uses_tongyi():
    """公共 DashScope 的 /api/v1 才使用原生 ChatTongyi"""
    llm = _build_client(PUBLIC_NATIVE_URL).create_chat_model()

    assert isinstance(llm, ChatTongyi)


def test_public_dashscope_compatible_path_uses_openai():
    """公共 DashScope 的 compatible-mode 地址应走 ChatOpenAI"""
    url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm = _build_client(url).create_chat_model()

    assert isinstance(llm, ChatOpenAI)
    assert llm.openai_api_base == url


def test_model_kwargs_excludes_timeout():
    """timeout 不能作为 DashScope 生成参数下发"""
    client = _build_client(PUBLIC_NATIVE_URL)

    assert "timeout" not in client._get_model_kwargs()


def test_embedding_uses_openai_compatible_route_for_private_maas():
    """私有 MaaS 嵌入应走 OpenAIEmbeddings，并关闭上下文长度预检"""
    embeddings = _build_client(MAAS_API_URL).llm_embed()

    assert isinstance(embeddings, DimensionFallbackEmbeddings)
    primary = embeddings.primary
    assert isinstance(primary, OpenAIEmbeddings)
    assert primary.openai_api_base == MAAS_COMPAT_URL
    assert primary.check_embedding_ctx_length is False
    assert primary.dimensions == 1536


def test_embedding_uses_dashscope_for_public_endpoint():
    """公共 DashScope 嵌入继续使用原生 DashScopeEmbeddings"""
    embeddings = _build_client(PUBLIC_NATIVE_URL).llm_embed()

    assert isinstance(embeddings, DashScopeEmbeddings)


def test_enable_thinking_false_passed_via_extra_body():
    """关闭思考模式时应通过 extra_body 下发 enable_thinking 与 legacy max_tokens"""
    llm = _build_client(MAAS_API_URL, enable_thinking=False).create_chat_model()

    assert llm.extra_body == {"max_tokens": 128, "enable_thinking": False}


def test_enable_thinking_defaults_to_false():
    """默认关闭思考模式（LLMBaseConfig.enable_thinking=False），避免思考内容占满 max_tokens"""
    llm = _build_client(MAAS_API_URL).create_chat_model()

    assert llm.extra_body == {"max_tokens": 128, "enable_thinking": False}


def test_enable_thinking_none_still_sends_legacy_max_tokens():
    """显式配置思考模式为 None 时仍下发 legacy max_tokens，避免网关回退 4096"""
    llm = _build_client(MAAS_API_URL, enable_thinking=None).create_chat_model()

    assert llm.extra_body == {"max_tokens": 128}


def test_openai_compatible_payload_contains_legacy_max_tokens():
    """OpenAI 兼容请求需携带 legacy max_tokens，兼容只识别旧字段的网关"""
    from langchain_core.messages import HumanMessage

    llm = _build_client(MAAS_API_URL, enable_thinking=False).create_chat_model()
    payload = llm._get_request_payload([HumanMessage(content="你好")])

    assert payload["max_completion_tokens"] == 128
    assert payload["extra_body"]["max_tokens"] == 128


def test_openai_compatible_path_forces_json_object_output():
    """OpenAI 兼容路径应下发 response_format=json_object，强制严格 JSON 输出"""
    llm = _build_client(MAAS_API_URL).create_chat_model()

    assert llm.model_kwargs == {"response_format": {"type": "json_object"}}


def test_dashscope_native_path_keeps_model_kwargs_without_response_format():
    """DashScope 原生接口不支持 response_format，不应下发该参数"""
    client = _build_client(PUBLIC_NATIVE_URL)

    assert "response_format" not in client._get_model_kwargs()
