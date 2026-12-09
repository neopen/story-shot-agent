"""知识检索端口：定义 KnowledgePort 协议与社区版空实现。

Pro 版可提供基于 LlamaIndex 的完整 RAG 实现，
Community 默认使用 EmptyKnowledge 作为无操作占位。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol


def script_namespace(script_id: str, kind: str) -> str:
    """返回社区与专业版共用的脚本知识命名空间。

    约定为 ``script:<script_id>:<kind>``；Community 写入与 Pro 召回必须
    使用同一函数，避免跨项目命名空间漂移导致知识不可见。
    """
    if not script_id:
        raise ValueError("script_id 不得为空")
    if not kind:
        raise ValueError("kind 不得为空")
    return f"script:{script_id}:{kind}"


class KnowledgePort(Protocol):
    """知识检索的最小契约。

    Community 用 EmptyKnowledge 作为空实现；
    Professional 可注入基于 LlamaIndex 的 RAG 实现。
    所有三个方法都支持 namespace 分区，保证命名空间对称。
    """

    def query(
        self,
        query: str,
        *,
        limit: int = 5,
        metadata_filter: Mapping[str, Any] | None = None,
        namespace: str = "default",
    ) -> Sequence[Mapping[str, Any]]:
        """在指定命名空间检索知识条目。

        每个返回条目至少包含 ``text`` 字段，Pro 版实现可能额外返回
        ``score``、``metadata``、``source``。
        """
        ...

    def store(
        self, items: Sequence[Mapping[str, Any]], *, namespace: str = "default"
    ) -> None:
        """将知识条目持久化到指定命名空间。

        每个条目至少应包含 ``text`` 字段。社区版空实现为 no-op。
        """
        ...

    def has(self, *, namespace: str = "default") -> bool:
        """判断指定命名空间是否已有持久化知识。"""
        ...


class EmptyKnowledge:
    """社区版默认的空知识实现：永不存储、永不返回。

    Pro 版通过插件机制替换此实现。构造时接受可选配置 dict 供 Pro 子类复用。
    """

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        self._config = dict(config or {})

    def query(
        self,
        query: str,
        *,
        limit: int = 5,
        metadata_filter: Mapping[str, Any] | None = None,
        namespace: str = "default",
    ) -> tuple[Mapping[str, Any], ...]:
        return ()

    def store(
        self, items: Sequence[Mapping[str, Any]], *, namespace: str = "default"
    ) -> None:
        return None

    def has(self, *, namespace: str = "default") -> bool:
        return False


__all__ = ["EmptyKnowledge", "KnowledgePort", "script_namespace"]
