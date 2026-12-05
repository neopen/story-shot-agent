"""LLM 调用缓存端口：定义 CachePort 协议与社区版默认实现。

Community 默认用 ``InMemoryCache``（进程内 dict + TTL），
Pro 版可注入 Redis 实现做持久化跨进程缓存。
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol


class CachePort(Protocol):
    """LLM 调用结果缓存的最小契约。

    缓存键统一由调用方计算并传入，协议层不负责键推导。
    支持按 ``namespace`` 分区，便于不同 agent 隔离。
    """

    def get(self, key: str, *, namespace: str = "default") -> Any | None:
        """获取缓存值，不存在或过期返回 None。"""
        ...

    def set(
        self,
        key: str,
        value: Any,
        *,
        namespace: str = "default",
        ttl_seconds: int | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        """写入缓存，可选 TTL 和元数据。"""
        ...

    def has(self, key: str, *, namespace: str = "default") -> bool:
        """判断缓存键是否存在（不考虑过期）。"""
        ...

    def delete(self, key: str, *, namespace: str = "default") -> None:
        """删除指定键。"""
        ...

    def clear(self, *, namespace: str = "default") -> None:
        """清空指定命名空间（默认清空全部）。"""
        ...


class InMemoryCache:
    """社区版默认的进程内缓存。

    线程安全（``threading.Lock``），TTL 过期检查在 ``get`` 时懒执行。
    每个 namespace 独立一个 dict。
    """

    def __init__(
        self, default_ttl: int = 3600, max_entries_per_namespace: int = 1024
    ) -> None:
        self._default_ttl = default_ttl
        self._max = max_entries_per_namespace
        self._store: dict[str, dict[str, tuple[Any, datetime]]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _ns(self, namespace: str) -> dict[str, tuple[Any, datetime]]:
        store = self._store.get(namespace)
        if store is None:
            store = {}
            self._store[namespace] = store
        return store

    @staticmethod
    def _now() -> datetime:
        return datetime.now()

    # ------------------------------------------------------------------
    # CachePort 实现
    # ------------------------------------------------------------------

    def get(self, key: str, *, namespace: str = "default") -> Any | None:
        with self._lock:
            store = self._ns(namespace)
            entry = store.get(key)
            if entry is None:
                return None
            value, expire_at = entry
            if expire_at <= self._now():
                store.pop(key, None)
                return None
            return value

    def set(
        self,
        key: str,
        value: Any,
        *,
        namespace: str = "default",
        ttl_seconds: int | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        del metadata  # Community 实现不存元数据，Pro 版可扩展
        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl
        expire_at = self._now().timestamp() + ttl
        # 为了能比较 expire_at 和 _now()，存 datetime
        expire_dt = datetime.fromtimestamp(expire_at)
        with self._lock:
            store = self._ns(namespace)
            # 淘汰：超过 max 时删最早过期的
            if len(store) >= self._max and key not in store:
                # 按 expire_at 排序，删最早的
                sorted_keys = sorted(store.keys(), key=lambda k: store[k][1])
                for k in sorted_keys[: max(1, len(store) - self._max + 1)]:
                    store.pop(k, None)
            store[key] = (value, expire_dt)

    def has(self, key: str, *, namespace: str = "default") -> bool:
        with self._lock:
            store = self._ns(namespace)
            entry = store.get(key)
            if entry is None:
                return False
            _, expire_at = entry
            if expire_at <= self._now():
                store.pop(key, None)
                return False
            return True

    def delete(self, key: str, *, namespace: str = "default") -> None:
        with self._lock:
            self._ns(namespace).pop(key, None)

    def clear(self, *, namespace: str = "default") -> None:
        with self._lock:
            if namespace == "default" and "default" not in self._store:
                return
            self._store.pop(namespace, None)


def make_cache_key(*parts: str) -> str:
    """将多段字符串拼成 MD5 缓存键，供调用方复用。"""
    raw = "||".join(parts)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


__all__ = ["CachePort", "InMemoryCache", "make_cache_key"]
