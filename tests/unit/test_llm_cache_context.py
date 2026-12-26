"""LLM 缓存端口的执行上下文隔离测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from penshot.providers.client_factory import (
    llm_chat_complete,
    set_llm_cache,
    use_llm_cache,
)


class _FakeLLM:
    """记录调用次数并返回固定回复的 LLM 替身。"""

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.invocations = 0

    def invoke(self, messages: list[Any], **kwargs: Any) -> Any:
        self.invocations += 1
        return SimpleNamespace(
            content=self.reply,
            response_metadata={"finish_reason": "stop"},
        )


class _RecordingCache:
    """只保存键值的内存缓存替身。"""

    def __init__(self) -> None:
        self.data: dict[tuple[str, str], Any] = {}

    def get(self, key: str, *, namespace: str = "default") -> Any | None:
        return self.data.get((namespace, key))

    def set(
        self,
        key: str,
        value: Any,
        *,
        namespace: str = "default",
        ttl_seconds: int | None = None,
        metadata: Any = None,
    ) -> None:
        self.data[(namespace, key)] = value

    def clear(self, *, namespace: str = "default") -> None:
        self.data = {
            item_key: value
            for item_key, value in self.data.items()
            if item_key[0] != namespace
        }


async def test_llm_cache_is_isolated_between_concurrent_contexts() -> None:
    """并发任务各自绑定缓存端口，不得串写或互相覆盖。"""
    cache_a = _RecordingCache()
    cache_b = _RecordingCache()
    llm_a = _FakeLLM("A")
    llm_b = _FakeLLM("B")
    ready = 0
    both_ready = asyncio.Event()

    async def run(cache: _RecordingCache, llm: _FakeLLM, text: str) -> str:
        nonlocal ready
        set_llm_cache(cache)
        ready += 1
        if ready == 2:
            both_ready.set()
        await both_ready.wait()
        return llm_chat_complete(llm, [{"role": "user", "content": text}])

    try:
        results = await asyncio.gather(
            run(cache_a, llm_a, "a"),
            run(cache_b, llm_b, "b"),
        )

        assert results == ["A", "B"]
        assert llm_a.invocations == 1
        assert llm_b.invocations == 1
        assert len(cache_a.data) == 1
        assert len(cache_b.data) == 1
    finally:
        set_llm_cache(None)


def test_use_llm_cache_restores_previous_binding() -> None:
    """临时绑定退出后恢复外层缓存端口，外层缓存仍可命中。"""
    outer = _RecordingCache()
    inner = _RecordingCache()
    llm_outer = _FakeLLM("outer")
    llm_inner = _FakeLLM("inner")
    messages = [{"role": "user", "content": "same"}]

    set_llm_cache(outer)
    try:
        assert llm_chat_complete(llm_outer, messages) == "outer"
        with use_llm_cache(inner):
            assert llm_chat_complete(llm_inner, messages) == "inner"

        assert len(outer.data) == 1
        assert len(inner.data) == 1

        # 退出作用域后应回到 outer：相同请求直接命中缓存，不再调用模型
        assert llm_chat_complete(llm_outer, messages) == "outer"
        assert llm_outer.invocations == 1
    finally:
        set_llm_cache(None)
