"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: client_factory.py
@Description:
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/10 23:13
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from penshot.engine.ports.cache import CachePort, make_cache_key
from penshot.providers.llm_budget import (
    ensure_llm_budget_available,
    record_llm_usage,
)

if TYPE_CHECKING:
    from langchain_core.embeddings import Embeddings
    from langchain_core.language_models import BaseLanguageModel

from penshot.config.ai_config import AIConfig
from penshot.config.config import get_settings
from penshot.config.config_models import EmbeddingBaseConfig, LLMBaseConfig
from penshot.logger import debug, error, info, warning
from penshot.providers.base_client import BaseClient
from penshot.providers.client_config import (
    ClientType,
    detect_ai_provider_by_url,
)
from penshot.utils.log_utils import print_log_exception


def _client_registry() -> dict[ClientType, type[BaseClient]]:
    """按需导入具体客户端，避免最小安装被迫加载 LangChain。"""
    from penshot.providers.llm.deepseek_client import DeepSeekClient
    from penshot.providers.llm.ollama_client import OllamaClient
    from penshot.providers.llm.openai_client import OpenAIClient
    from penshot.providers.llm.qwen_client import QwenClient

    return {
        ClientType.OPENAI: OpenAIClient,
        ClientType.OLLAMA: OllamaClient,
        ClientType.DEEPSEEK: DeepSeekClient,
        ClientType.QWEN: QwenClient,
    }


# 进程级嵌入模型缓存：同一配置只初始化一次，避免重建 pipeline 时重复创建客户端
_EMBEDDING_CACHE: dict[tuple[Any, ...], Embeddings] = {}
_EMBEDDING_CACHE_LOCK = threading.Lock()


def _resolve_provider_name(base_url: str) -> str:
    """安全解析厂商名：base_url 为空时返回空串，避免缓存键计算抛异常。"""
    try:
        return str(detect_ai_provider_by_url(base_url))
    except Exception:
        return ""


def _embedding_cache_key(
    ai_config: EmbeddingBaseConfig, overrides: dict[str, Any] | None = None
) -> tuple[Any, ...]:
    """生成嵌入模型缓存键（provider、端点、模型、维度、密钥指纹与覆盖参数）。"""
    api_key = getattr(ai_config, "api_key", "") or ""
    if hasattr(api_key, "get_secret_value"):
        api_key = api_key.get_secret_value()
    # 缓存是进程级字典，只需区分不同密钥即可，不做口令校验，因此用内置 hash
    # 而非密码学哈希，避免把密钥当作需要加密保护的口令处理
    api_key_fingerprint = hash(str(api_key)) if api_key else ""

    overrides_key = tuple(
        sorted((str(k), str(v)) for k, v in (overrides or {}).items())
    )
    return (
        _resolve_provider_name(ai_config.base_url),
        ai_config.base_url or "",
        ai_config.model_name or "",
        getattr(ai_config, "device", ""),
        getattr(ai_config, "dimensions", ""),
        getattr(ai_config, "normalize_embeddings", ""),
        api_key_fingerprint,
        overrides_key,
    )


def _get_cached_embedding(
    key: tuple[Any, ...], factory: Callable[[], Embeddings | None]
) -> Embeddings | None:
    """按缓存键复用嵌入模型实例（线程安全；初始化失败不写入缓存）。"""
    cached = _EMBEDDING_CACHE.get(key)
    if cached is not None:
        return cached

    with _EMBEDDING_CACHE_LOCK:
        cached = _EMBEDDING_CACHE.get(key)
        if cached is not None:
            return cached

        embedding = factory()
        if embedding is not None:
            _EMBEDDING_CACHE[key] = embedding
            debug(f"嵌入模型已初始化并缓存: {type(embedding).__name__}")
        return embedding


def clear_embedding_cache() -> None:
    """清空嵌入模型缓存（配置热更新或测试时使用）。"""
    with _EMBEDDING_CACHE_LOCK:
        _EMBEDDING_CACHE.clear()


def get_supported_clients() -> dict[ClientType, type[BaseClient]]:
    """
    获取支持的客户端类型

    Returns:
        支持的客户端类型字典
    """
    return _client_registry()


################################ 获取 LLM 客户端实例 #################################
def get_client(provider: ClientType, config: AIConfig) -> BaseClient:
    """
    创建指定 LLM 客户端

    Args:
        provider: 支持 'openai', 'ollama', 'deepseek', 'qwen'
        **config: 传递给具体客户端的参数（如 model, temperature, api_key 等）

    Returns:
        BaseClient 实例
    """
    registry = _client_registry()
    if provider not in registry:
        raise ValueError(
            f"Unsupported provider: {provider}. Choose from {list(registry.keys())}"
        )

    client_class = registry[provider]
    return client_class(config)


def get_llm_client(config: AIConfig, **kwargs) -> BaseLanguageModel:
    return get_llm_client_by_provider(
        detect_ai_provider_by_url(config.llm.base_url), config, **kwargs
    )


def get_llm_client_by_provider(
    provider: ClientType, config: AIConfig = None, **kwargs
) -> BaseLanguageModel:
    """
    获取指定 LLM 客户端的语言模型实例

    Args:
        provider: 支持 'openai', 'ollama', 'deepseek', 'qwen'
        **kwargs: 传递给具体客户端的参数（如 model, temperature, api_key 等）
    Returns:
        BaseClient 实例
    """
    fin_config = _fill_default_config(config, **kwargs)

    return get_client(provider, fin_config).llm_model()


def get_default_llm(**kwargs) -> BaseLanguageModel | None:
    # 获取配置
    try:
        return _get_default_llm(get_settings().get_llm_config(), **kwargs)
    except Exception as e:
        warning(f"默认LLM模型初始化失败: {e!s}，尝试使用备用配置")
        try:
            return _get_default_llm(get_settings().get_llm_config("fallback"), **kwargs)
        except Exception as e:
            # print_log_exception()
            error(
                f"LLM模型初始化失败（错误: {e!s}），系统将自动使用规则引擎模式继续工作"
            )
            raise ValueError("LLM 不可用，请检查配置及依赖")


def _get_default_llm(ai_config: LLMBaseConfig, **kwargs) -> BaseLanguageModel:
    """
    获取默认的 LLM 客户端的语言模型实例（默认为 OpenAI）

    Returns:
        语言模型实例
    """
    # 获取配置
    provider = detect_ai_provider_by_url(ai_config.base_url)
    info(f"使用AI提供商: {provider}, 大语言模型: {ai_config.model_name}")

    config = AIConfig(llm=ai_config)

    fin_config = _fill_default_config(config, **kwargs)

    # 使用client_factory获取对应的LangChain LLM实例
    # client = get_client(get_client_type(provider), fin_config)
    client = get_client(provider, fin_config)

    if not client:
        warning(
            f"AI模型初始化失败（未能获取 {provider} 的LLM实例），系统将自动使用规则引擎模式继续工作"
        )
        raise ConnectionError(
            f"LLM client initialization failed for provider: {provider}"
        )

    return client.llm_model()


def _fill_default_config(config: AIConfig, **kwargs) -> AIConfig:
    """填充默认配置"""
    if not kwargs:
        return config

    llm_config = config.llm or LLMBaseConfig()
    llm_config.model_name = kwargs.get("model_name", llm_config.model_name)
    llm_config.base_url = kwargs.get("base_url", llm_config.base_url)
    llm_config.api_key = kwargs.get("api_key", llm_config.api_key)
    llm_config.temperature = kwargs.get("temperature", llm_config.temperature)
    llm_config.max_tokens = kwargs.get("max_tokens", llm_config.max_tokens)

    embed_config = config.embed or EmbeddingBaseConfig()
    embed_config.model_name = kwargs.get("embed_model_name", embed_config.model_name)
    embed_config.base_url = kwargs.get("embed_base_url", embed_config.base_url)
    embed_config.api_key = kwargs.get("embed_api_key", embed_config.api_key)

    config.llm = llm_config
    config.embed = embed_config

    return config


# 按执行上下文绑定缓存端口，避免多个并发任务/运行时互相覆盖进程级全局状态
_LLM_CACHE_PORT: ContextVar[CachePort | None] = ContextVar(
    "penshot_llm_cache", default=None
)


def set_llm_cache(port: CachePort | None) -> None:
    """在当前执行上下文设置 LLM 调用的缓存端口；传 None 则关闭缓存。"""
    _LLM_CACHE_PORT.set(port)


@contextmanager
def use_llm_cache(port: CachePort | None) -> Iterator[None]:
    """在上下文内临时绑定 LLM 缓存端口，退出后恢复原绑定。"""
    token = _LLM_CACHE_PORT.set(port)
    try:
        yield
    finally:
        _LLM_CACHE_PORT.reset(token)


def clear_llm_cache() -> None:
    """清空当前 LLM 缓存端口的 llm 命名空间。"""
    port = _LLM_CACHE_PORT.get()
    if port is not None:
        try:
            port.clear(namespace="llm")
        except Exception:
            pass


def _compute_llm_cache_key(
    llm: Any, messages: list[dict[str, str]], **kwargs: Any
) -> str:
    """基于模型、消息和覆盖参数生成确定性 MD5 缓存键。"""
    model_name = getattr(llm, "model_name", None) or getattr(llm, "model", "unknown")
    messages_json = json.dumps(
        messages, ensure_ascii=False, sort_keys=True, default=str
    )
    kwargs_json = json.dumps(
        {k: str(v) for k, v in sorted(kwargs.items())}, ensure_ascii=False
    )
    return make_cache_key(str(model_name), messages_json, kwargs_json)


def _llm_agent_label(llm: Any) -> str:
    return str(getattr(llm, "model_name", None) or type(llm).__name__)


def _extract_token_usage(response: Any) -> dict[str, int]:
    """从 LangChain 响应中提取统一的 token 用量字段。"""
    usage_metadata = getattr(response, "usage_metadata", None)
    metadata = getattr(response, "response_metadata", None) or {}
    candidates = [
        usage_metadata if isinstance(usage_metadata, Mapping) else {},
        metadata.get("token_usage") if isinstance(metadata, Mapping) else {},
        metadata.get("usage") if isinstance(metadata, Mapping) else {},
    ]
    mappings = (
        ("tokens_in", ("input_tokens", "prompt_tokens")),
        ("tokens_out", ("output_tokens", "completion_tokens")),
        ("tokens_total", ("total_tokens",)),
    )
    usage: dict[str, int] = {}
    for target, keys in mappings:
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            for key in keys:
                value = candidate.get(key)
                if isinstance(value, bool) or not isinstance(value, int):
                    continue
                usage[target] = max(0, value)
                break
            if target in usage:
                break
    if "tokens_total" not in usage and ("tokens_in" in usage or "tokens_out" in usage):
        usage["tokens_total"] = usage.get("tokens_in", 0) + usage.get("tokens_out", 0)
    return usage


def _prepare_invoke_kwargs(llm: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """把单次调用的 max_tokens 覆盖同步到 ChatOpenAI/Qwen 请求体。"""
    prepared = dict(kwargs)
    override = prepared.get("max_tokens")
    if override is None and "max_completion_tokens" in prepared:
        override = prepared.get("max_completion_tokens")
    if override is None:
        return prepared
    extra_body = getattr(llm, "extra_body", None)
    if isinstance(extra_body, Mapping) and "max_tokens" in extra_body:
        prepared["extra_body"] = {**extra_body, "max_tokens": override}
    if hasattr(llm, "_default_params"):
        prepared.pop("max_tokens", None)
        prepared["max_completion_tokens"] = override
    return prepared


def llm_chat_complete(
    llm: BaseLanguageModel,
    messages: list[dict[str, str]],
    *,
    agent_name: str = "",
    **kwargs,
) -> str:
    """LLM 聊天接口封装"""
    content, _ = llm_chat_complete_with_metadata(
        llm, messages, agent_name=agent_name, **kwargs
    )
    return content


def llm_chat_complete_with_metadata(
    llm: BaseLanguageModel,
    messages: list[dict[str, str]],
    *,
    agent_name: str = "",
    **kwargs,
) -> tuple[str, dict[str, Any]]:
    """LLM 聊天接口封装，同时返回响应元数据（含 finish_reason / token 用量）

    若已通过 ``set_llm_cache`` 注册 CachePort，先查缓存。命中直接返回，
    未命中时调 LLM.invoke，成功后写入缓存（TTL 来自 kwargs.cache_ttl_seconds）。
    每次真实调用前后会检查并登记任务级 token 预算（本地账本 + NeoTask）。
    """
    cache_ttl = kwargs.pop("cache_ttl_seconds", None)
    effective_agent = agent_name or _llm_agent_label(llm)
    cache_key: str | None = None
    port = _LLM_CACHE_PORT.get()
    if port is not None:
        cache_key = _compute_llm_cache_key(llm, messages, **kwargs)
        cached = port.get(cache_key, namespace="llm")
        if cached is not None and isinstance(cached, dict):
            metadata = dict(cached.get("metadata", {}))
            metadata["cache_hit"] = True
            record_llm_usage(effective_agent, cache_hit=True)
            return str(cached.get("content", "")), metadata

    requested_max = kwargs.get("max_tokens")
    if requested_max is not None:
        try:
            requested_max = int(requested_max)
        except (TypeError, ValueError):
            requested_max = None
    effective_max = ensure_llm_budget_available(effective_agent, requested_max)
    adjusted = dict(kwargs)
    if (
        effective_max is not None
        and requested_max is not None
        and effective_max != requested_max
    ):
        adjusted["max_tokens"] = effective_max
    invoke_kwargs = _prepare_invoke_kwargs(llm, adjusted)
    response = llm.invoke(_convert_messages(messages), **invoke_kwargs)
    metadata = dict(getattr(response, "response_metadata", {}) or {})
    usage = _extract_token_usage(response)
    if usage:
        metadata["usage"] = usage
        metadata["tokens_in"] = usage.get("tokens_in", 0)
        metadata["tokens_out"] = usage.get("tokens_out", 0)
    truncated = metadata.get("finish_reason") == "length"
    if truncated:
        warning(
            "LLM 响应被截断（finish_reason=length），JSON 可能不完整；"
            "请增大 max_tokens 或在配置中设置 enable_thinking=false"
        )
    record_llm_usage(
        effective_agent,
        tokens_in=usage.get("tokens_in", 0),
        tokens_out=usage.get("tokens_out", 0),
        api_calls=1,
    )

    # 写入缓存（仅当缓存可用且非流式 / 非截断响应时）
    if port is not None and cache_key is not None and not truncated:
        try:
            port.set(
                cache_key,
                {"content": response.content, "metadata": metadata.copy()},
                namespace="llm",
                ttl_seconds=int(cache_ttl) if cache_ttl is not None else None,
            )
        except Exception:
            # 缓存写入失败不影响主流程
            pass

    return response.content, metadata


def _convert_messages(messages: list[dict[str, str]]):
    """Convert dict messages to LangChain message objects"""
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    lc_messages = []
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        if role == "system":
            lc_messages.append(SystemMessage(content=content))
        elif role == "user":
            lc_messages.append(HumanMessage(content=content))
        elif role == "assistant":
            # lc_messages.append(AIMessage(content=content, additional_kwargs={"tool_calls": []}))
            lc_messages.append(AIMessage(content=content))
        else:
            raise ValueError(f"Unsupported role: {role}")
    return lc_messages


################################# 获取嵌入模型实例 #################################
def get_embedding_client(config: AIConfig) -> Embeddings:
    """
    获取指定 LLM 客户端的嵌入模型实例

    Args:
        支持 'openai', 'ollama', 'deepseek', 'qwen'
        config: 传递给具体客户端的参数（如 model, temperature, api_key 等）
    Returns:
        嵌入模型实例（相同配置复用同一实例）
    """
    embed_config = config.embed or EmbeddingBaseConfig()
    key = _embedding_cache_key(embed_config)

    def _factory() -> Embeddings:
        client = get_client(detect_ai_provider_by_url(embed_config.base_url), config)
        return client.llm_embed()

    return _get_cached_embedding(key, _factory)


def get_default_embedding(**kwargs) -> Embeddings | None:
    # 获取配置
    try:
        ai_config = get_settings().get_embedding_config()
        return _get_cached_default_embedding(ai_config, kwargs)
    except Exception:
        warning("默认AI嵌入模型初始化失败，尝试使用备用配置")
        try:
            ai_config = get_settings().get_embedding_config("fallback")
            return _get_cached_default_embedding(ai_config, kwargs)
        except Exception as e:
            print_log_exception()
            error(
                f"AI嵌入模型初始化失败（错误: {e!s}），系统将自动使用规则引擎模式继续工作"
            )
            return None


def _get_cached_default_embedding(
    ai_config: EmbeddingBaseConfig, kwargs: dict[str, Any]
) -> Embeddings | None:
    """按配置与覆盖参数缓存默认嵌入模型，避免重复初始化。"""
    key = _embedding_cache_key(ai_config, kwargs)
    return _get_cached_embedding(
        key, lambda: _get_default_embedding_client(ai_config, **kwargs)
    )


def _get_default_embedding_client(ai_config: EmbeddingBaseConfig, **kwargs):
    """
    获取默认的 LLM 客户端的嵌入模型实例（默认为 OpenAI）

    Returns:
        嵌入模型实例
    """
    provider = detect_ai_provider_by_url(ai_config.base_url)
    info(f"使用AI提供商: {provider}, 嵌入模型: {ai_config.model_name}")

    config = AIConfig(embed=ai_config)

    fin_config = _fill_default_config(config, **kwargs)

    # 使用client_factory获取对应的嵌入模型实例
    client = get_client(provider, fin_config)

    if not client:
        warning(
            f"AI嵌入模型初始化失败（未能获取 {provider} 的嵌入实例），系统将自动使用规则引擎模式继续工作"
        )
        raise ConnectionError(
            f"LLM Embedding client initialization failed for provider: {provider}"
        )

    return client.llm_embed()


def embed_client_query(text: str, config: AIConfig, **kwargs) -> list[float]:
    """
    获取指定 LLM 客户端的文本嵌入向量

    Args:
        支持 'openai', 'ollama', 'deepseek', 'qwen'
        config: 传递给具体客户端的参数（如 model, temperature, api_key 等）
        text: 需要嵌入的文本
    Returns:
        文本嵌入向量
    """
    fin_config = _fill_default_config(config, **kwargs)
    client = get_embedding_client(fin_config)
    return client.embed_query(text)


if __name__ == "__main__":
    # 创建 OpenAI 客户端
    # llm = get_llm_client(ClientType.OPENAI, model="gpt-4o", api_key=os.getenv("OPENAI_API_KEY"))
    # response = llm.invoke("Hello, how are you?")
    # print(response.content)

    ###############################################
    # 创建 Ollama 客户端（假设本地运行 llama3.1）
    llm2 = get_llm_client_by_provider(
        ClientType.OLLAMA, model="qwen3:4b", temperature=0.2
    )

    messages = [
        {
            "role": "system",
            "content": "你是一个专业的影视剧本解析分镜师，精通标准剧本格式，输出严格的JSON格式。",
        },
        {
            "role": "user",
            "content": "深夜11点，城市公寓客厅，窗外大雨滂沱。林然裹着旧羊毛毯蜷在沙发里，电视静音播放着黑白老电影。茶几上半杯凉茶已凝出水雾，旁边摊开一本旧相册。手机突然震动，屏幕亮起“未知号码”。她盯着看了三秒，指尖悬停在接听键上方，喉头轻轻滚动。终于，她按下接听，将手机贴到耳边。电话那头沉默两秒，传来一个沙哑的男声：“是我。”  林然的手指瞬间收紧，指节泛白，呼吸停滞了一瞬。  她声音微颤：“……陈默？你还好吗？”  对方停顿片刻，低声说：“我回来了。” 林然猛地坐直，瞳孔收缩，泪水在眼眶中打转。她张了张嘴，却发不出声音，只有毛毯从肩头滑落。”",
        },
    ]

    print(llm_chat_complete(llm2, messages))
