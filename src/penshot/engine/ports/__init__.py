"""engine.ports 子包：社区版定义的所有公共端口协议。

Pro 版可以通过 Plugin.ports() 注入这些端口的增强实现，
Community 端总是提供可运行的默认实现（EmptyKnowledge / InMemoryCache 等）。
"""

from penshot.engine.ports.cache import CachePort, InMemoryCache
from penshot.engine.ports.embedding import EmbeddingPort, NoOpEmbedding
from penshot.engine.ports.execution import ExecutionPort
from penshot.engine.ports.human import (
    HumanApprovalRequired,
    HumanDecisionPort,
    normalize_human_response,
)
from penshot.engine.ports.knowledge import EmptyKnowledge, KnowledgePort
from penshot.engine.ports.llm import LLMMessage, LLMPort, LLMRequest, LLMResponse
from penshot.engine.ports.memory import MemoryPort, NoOpMemory
from penshot.engine.ports.model_adapter import DefaultModelAdapter, ModelAdapterPort
from penshot.engine.ports.planning import PlanningEngine
from penshot.engine.ports.repository import FilmPlanRepository
from penshot.engine.ports.task import WorkflowFactoryPort

__all__ = [
    "CachePort",
    "DefaultModelAdapter",
    "EmbeddingPort",
    "EmptyKnowledge",
    "ExecutionPort",
    "FilmPlanRepository",
    "HumanApprovalRequired",
    "HumanDecisionPort",
    "InMemoryCache",
    "KnowledgePort",
    "LLMMessage",
    "LLMPort",
    "LLMRequest",
    "LLMResponse",
    "MemoryPort",
    "ModelAdapterPort",
    "NoOpEmbedding",
    "NoOpMemory",
    "PlanningEngine",
    "WorkflowFactoryPort",
    "normalize_human_response",
]
