"""文本向量化端口：定义 EmbeddingPort 协议。

Community 默认不实现（KnowledgePort 是空实现所以不需要），
Pro 版注入 LlamaIndex embedding 实例供 ProKnowledge 使用。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class EmbeddingPort(Protocol):
    """文本 → 向量的最小契约。

    ProKnowledge 通过此端口解耦 LlamaIndex 具体 embedding 实现。
    支持单条和批量向量化。
    """

    def embed(self, text: str) -> list[float]:
        """单条文本向量化。"""
        ...

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """批量向量化，保持输入顺序。"""
        ...

    def dimension(self) -> int:
        """返回向量维度，供调用方做一致性校验。"""
        ...


class NoOpEmbedding:
    """社区版空实现：永远返回零向量。

    Community 的 EmptyKnowledge 不需要 embedding 所以这个实现
    只在 ProKnowledge 没配置 embedding 时作为 fallback。
    """

    def embed(self, text: str) -> list[float]:
        del text
        return [0.0] * 768

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed(t) for t in texts]

    def dimension(self) -> int:
        return 768


__all__ = ["EmbeddingPort", "NoOpEmbedding"]
