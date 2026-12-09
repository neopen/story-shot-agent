"""冻结的扩展端口清单与装配解析。

端口是社区版与专业版之间唯一的替换点。本模块集中声明：

- 允许插件提供的端口名（``PortName``）；
- 每个端口对应的公共协议及其消费者；
- 统一解析优先级：显式参数 > 插件提供 > 社区默认。

未登记的端口名必须被拒绝，避免插件依赖宿主未承诺的内部扩展点。
本模块不得 import ``penshot.plugins``，插件注册表通过 ``PortResolver`` 协议接入。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from penshot.engine.ports.cache import CachePort
from penshot.engine.ports.embedding import EmbeddingPort
from penshot.engine.ports.harness import (
    CheckpointStorePort,
    ObservabilityExporterPort,
)
from penshot.engine.ports.human import HumanDecisionPort
from penshot.engine.ports.knowledge import KnowledgePort
from penshot.engine.ports.memory import MemoryPort
from penshot.engine.ports.model_adapter import ModelAdapterPort
from penshot.engine.ports.planning import PlanningEngine
from penshot.engine.ports.stage import StageFactoryPort
from penshot.engine.ports.task import WorkflowFactoryPort


class PortName(str, Enum):
    """社区承诺给插件的冻结端口集合。

    只登记已有消费者的端口；新增端口必须先有真实装配点和默认实现。
    """

    KNOWLEDGE = "knowledge"
    MEMORY = "memory"
    CACHE = "cache"
    MODEL_ADAPTER = "model_adapter"
    EMBEDDING = "embedding"
    PLANNING_ENGINE = "planning_engine"
    WORKFLOW_FACTORY = "workflow_factory"
    HUMAN_DECISION = "human_decision"
    STAGE_FACTORY = "stage_factory"
    CHECKPOINT_STORE = "checkpoint_store"
    OBSERVABILITY_EXPORTER = "observability_exporter"


@dataclass(frozen=True)
class PortSpec:
    """单个端口的协议与消费者声明。"""

    name: PortName
    protocol: type
    consumer: str


PORT_SPECS: Mapping[PortName, PortSpec] = {
    PortName.KNOWLEDGE: PortSpec(
        PortName.KNOWLEDGE, KnowledgePort, "CommunityRuntime / NativeCommunityPipeline"
    ),
    PortName.MEMORY: PortSpec(
        PortName.MEMORY, MemoryPort, "CommunityRuntime / WorkflowNodes"
    ),
    PortName.CACHE: PortSpec(PortName.CACHE, CachePort, "CommunityRuntime / LLM cache"),
    PortName.MODEL_ADAPTER: PortSpec(
        PortName.MODEL_ADAPTER, ModelAdapterPort, "CommunityRuntime"
    ),
    PortName.EMBEDDING: PortSpec(PortName.EMBEDDING, EmbeddingPort, "CommunityRuntime"),
    PortName.PLANNING_ENGINE: PortSpec(
        PortName.PLANNING_ENGINE, PlanningEngine, "sdk.facade.plan"
    ),
    PortName.WORKFLOW_FACTORY: PortSpec(
        PortName.WORKFLOW_FACTORY, WorkflowFactoryPort, "adapters.neotask.TaskFactory"
    ),
    PortName.HUMAN_DECISION: PortSpec(
        PortName.HUMAN_DECISION, HumanDecisionPort, "adapters.neotask.TaskFactory"
    ),
    PortName.STAGE_FACTORY: PortSpec(
        PortName.STAGE_FACTORY, StageFactoryPort, "engine.community.CommunityEngine"
    ),
    PortName.CHECKPOINT_STORE: PortSpec(
        PortName.CHECKPOINT_STORE,
        CheckpointStorePort,
        "engine.community.workflow.MultiAgentPipeline",
    ),
    PortName.OBSERVABILITY_EXPORTER: PortSpec(
        PortName.OBSERVABILITY_EXPORTER,
        ObservabilityExporterPort,
        "engine.community.workflow.MultiAgentPipeline",
    ),
}

KNOWN_PORT_NAMES: frozenset[str] = frozenset(item.value for item in PortName)


@runtime_checkable
class PortResolver(Protocol):
    """插件端口解析协议，由 ``PluginRegistry`` 实现。"""

    def resolve_port(self, port_name: str) -> Any | None:
        """按名字返回端口实例；未提供时返回 None。"""
        ...


def is_known_port(name: str) -> bool:
    """判断端口名是否在冻结清单内。"""
    return name in KNOWN_PORT_NAMES


def coerce_port_name(name: PortName | str) -> PortName:
    """把外部端口名规范化为 ``PortName``；未知名直接拒绝。"""
    if isinstance(name, PortName):
        return name
    try:
        return PortName(name)
    except ValueError as exc:
        known = ", ".join(sorted(KNOWN_PORT_NAMES))
        raise ValueError(f"未知端口: {name}；可用端口: {known}") from exc


def resolve_port(
    explicit: Any | None,
    name: PortName | str,
    resolver: PortResolver | None = None,
    default_factory: Callable[[], Any] | None = None,
) -> Any | None:
    """按“显式 > 插件 > 默认”解析端口实例。

    Args:
        explicit: 调用方显式传入的端口实例，优先级最高。
        name: 冻结清单中的端口名。
        resolver: 插件端口解析器；未提供时跳过插件层。
        default_factory: 社区默认实例工厂；未提供时返回 None。

    Raises:
        ValueError: 端口名不在冻结清单内。
    """
    if explicit is not None:
        return explicit
    spec = coerce_port_name(name)
    if resolver is not None:
        provided = resolver.resolve_port(spec.value)
        if provided is not None:
            return provided
    return default_factory() if default_factory is not None else None


__all__ = [
    "KNOWN_PORT_NAMES",
    "PORT_SPECS",
    "PortName",
    "PortResolver",
    "PortSpec",
    "coerce_port_name",
    "is_known_port",
    "resolve_port",
]
