"""engine.ports 子包：社区版定义的所有公共端口协议。

Pro 版可以通过 Plugin.ports() 注入这些端口的增强实现，
Community 端总是提供可运行的默认实现（EmptyKnowledge / InMemoryCache 等）。
"""

from penshot.engine.ports.cache import CachePort, InMemoryCache
from penshot.engine.ports.capabilities import (
    COMMUNITY_CAPABILITIES,
    COMMUNITY_CAPABILITY_IDS,
    CapabilityNegotiationError,
    CapabilityRequirement,
    CapabilityResolution,
    CapabilityResolver,
    CapabilitySource,
    CapabilitySpec,
    coerce_requirement,
    negotiate_capabilities,
    normalize_requirement_label,
    parse_requirement_label,
    parse_requirements,
    requirement_labels,
)
from penshot.engine.ports.embedding import EmbeddingPort, NoOpEmbedding
from penshot.engine.ports.execution import ExecutionPort
from penshot.engine.ports.harness import (
    CheckpointPort,
    CheckpointStorePort,
    NoOpObservabilityExporter,
    ObservabilityExporterPort,
)
from penshot.engine.ports.human import (
    HumanApprovalRequired,
    HumanDecisionPort,
    normalize_human_response,
)
from penshot.engine.ports.knowledge import (
    EmptyKnowledge,
    KnowledgePort,
    script_namespace,
)
from penshot.engine.ports.llm import LLMMessage, LLMPort, LLMRequest, LLMResponse
from penshot.engine.ports.memory import MemoryPort, NoOpMemory
from penshot.engine.ports.model_adapter import DefaultModelAdapter, ModelAdapterPort
from penshot.engine.ports.planning import PlanningEngine
from penshot.engine.ports.registry import (
    KNOWN_PORT_NAMES,
    PORT_SPECS,
    SPI_DEPRECATIONS,
    SPI_VERSION,
    DeprecationKind,
    PortName,
    PortResolver,
    PortSpec,
    SpiDeprecation,
    coerce_port_name,
    deprecation_warning,
    find_deprecation,
    is_known_port,
    is_spi_compatible,
    resolve_port,
)
from penshot.engine.ports.repository import FilmPlanRepository
from penshot.engine.ports.stage import (
    STAGE_SPECS,
    StageFactoryPort,
    StageName,
    StageSpec,
)
from penshot.engine.ports.task import (
    DEFAULT_TASK_TTL_SECONDS,
    TaskRuntimePort,
    WorkflowFactoryPort,
)

__all__ = [
    "COMMUNITY_CAPABILITIES",
    "COMMUNITY_CAPABILITY_IDS",
    "CachePort",
    "CapabilityNegotiationError",
    "CapabilityRequirement",
    "CapabilityResolution",
    "CapabilityResolver",
    "CapabilitySource",
    "CapabilitySpec",
    "CheckpointPort",
    "CheckpointStorePort",
    "DEFAULT_TASK_TTL_SECONDS",
    "DefaultModelAdapter",
    "EmbeddingPort",
    "EmptyKnowledge",
    "ExecutionPort",
    "FilmPlanRepository",
    "HumanApprovalRequired",
    "HumanDecisionPort",
    "InMemoryCache",
    "KNOWN_PORT_NAMES",
    "KnowledgePort",
    "LLMMessage",
    "LLMPort",
    "LLMRequest",
    "LLMResponse",
    "MemoryPort",
    "ModelAdapterPort",
    "NoOpEmbedding",
    "NoOpMemory",
    "NoOpObservabilityExporter",
    "ObservabilityExporterPort",
    "PORT_SPECS",
    "SPI_DEPRECATIONS",
    "SPI_VERSION",
    "DeprecationKind",
    "PlanningEngine",
    "PortName",
    "PortResolver",
    "PortSpec",
    "STAGE_SPECS",
    "SpiDeprecation",
    "StageFactoryPort",
    "StageName",
    "StageSpec",
    "TaskRuntimePort",
    "WorkflowFactoryPort",
    "coerce_port_name",
    "coerce_requirement",
    "deprecation_warning",
    "find_deprecation",
    "is_known_port",
    "is_spi_compatible",
    "negotiate_capabilities",
    "normalize_human_response",
    "normalize_requirement_label",
    "parse_requirement_label",
    "parse_requirements",
    "requirement_labels",
    "resolve_port",
    "script_namespace",
]
