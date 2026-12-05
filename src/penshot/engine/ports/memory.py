"""记忆端口：定义 MemoryPort 协议与社区版空实现。

Community 默认使用 ``NoOpMemory``；单次请求的工作上下文由
``engine/community/retrieval/memory`` 内部的短期记忆维护。
中期摘要与长期持久化属于 Pro/Enterprise 能力，通过 ``Plugin.ports()``
注入 ``MemoryPort`` 实现，不进入社区默认依赖。
"""

from __future__ import annotations

from typing import Any, Protocol


class MemoryPort(Protocol):
    """记忆存取的最小公共契约。

    ``level`` 使用字符串（``short_term`` / ``medium_term`` / ``long_term``），
    实现内部可用 ``getattr(level, "value", level)`` 兼容社区 ``MemoryLevel`` 枚举。
    """

    def set_script(self, script_id: str) -> None:
        """切换当前脚本；实现可按脚本隔离存储。"""
        ...

    def add(
        self,
        input_text: str,
        output_text: Any,
        level: str = "short_term",
        metadata: dict[str, Any] | None = None,
        script_id: str | None = None,
    ) -> None:
        """写入一条记忆。"""
        ...

    def get(
        self,
        key: str,
        level: str = "short_term",
        default: Any = None,
        script_id: str | None = None,
    ) -> Any:
        """按 key 读取单条记忆。"""
        ...

    def get_list(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> list[Any]:
        """按 key 读取列表形态的记忆。"""
        ...

    def exists(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> bool:
        """判断指定 key 是否存在。"""
        ...

    def count(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> int:
        """返回指定 key 的记忆数量。"""
        ...

    def search(
        self,
        query: str,
        k: int = 3,
        level: str = "long_term",
        script_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """按查询文本召回相关记忆。"""
        ...

    def get_stats(self, script_id: str | None = None) -> dict[str, Any]:
        """返回记忆统计信息。"""
        ...

    def clear_script(self, script_id: str | None = None) -> None:
        """清空指定脚本的记忆。"""
        ...


class NoOpMemory:
    """社区版默认空记忆实现：永不存储、永不返回。"""

    is_noop = True

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = dict(config or {})

    def set_script(self, script_id: str) -> None:
        return None

    def add(
        self,
        input_text: str,
        output_text: Any,
        level: str = "short_term",
        metadata: dict[str, Any] | None = None,
        script_id: str | None = None,
    ) -> None:
        return None

    def get(
        self,
        key: str,
        level: str = "short_term",
        default: Any = None,
        script_id: str | None = None,
    ) -> Any:
        return default

    def get_list(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> list[Any]:
        return []

    def exists(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> bool:
        return False

    def count(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> int:
        return 0

    def search(
        self,
        query: str,
        k: int = 3,
        level: str = "long_term",
        script_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return []

    def get_stats(self, script_id: str | None = None) -> dict[str, Any]:
        return {
            "short_term": {"enabled": False},
            "medium_term": {"enabled": False},
            "long_term": {"enabled": False},
        }

    def clear_script(self, script_id: str | None = None) -> None:
        return None


__all__ = ["MemoryPort", "NoOpMemory"]
