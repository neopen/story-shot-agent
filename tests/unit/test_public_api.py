"""1.0 公共 API 冻结面测试。"""

from __future__ import annotations

import inspect

import penshot
import penshot.plugins
import penshot.sdk
from penshot.core import contracts as core_contracts
from penshot.core.domain.tasks import TaskPriority, TaskQueryStatus, TaskStatus
from penshot.engine import ports as engine_ports
from penshot.engine.ports.registry import PortName

TOP_LEVEL_EXPORTS = {
    "HttpServer",
    "PenshotFunction",
    "PenshotMCPServer",
    "ShotConfig",
    "ShotLanguage",
    "__version__",
    "create_community_model_adapter",
    "plan",
}

SDK_EXPORTS = {
    "PenshotFunction",
    "PenshotResult",
    "create_penshot_agent",
    "plan",
}

PLUGIN_EXPORTS = {
    "PLUGIN_API_VERSION",
    "Capability",
    "CapabilityRequest",
    "FilmPlanEnhancer",
    "Plugin",
    "PluginCompatibility",
    "PluginContext",
    "PluginManifest",
    "PluginRegistry",
    "PluginServices",
    "PortProvider",
    "conformance_errors",
    "discover_plugins",
    "validate_plugin",
}

CONTRACT_EXPORTS = {
    "CHARACTER_SCHEMA",
    "CONTRACT_COMMIT",
    "CONTRACT_REPOSITORY_VERSION",
    "FILM_PLAN_SCHEMA",
    "FRAGMENT_SCHEMA",
    "PROMPT_SCHEMA",
    "SCENE_SCHEMA",
    "SCHEMA_ROOT",
    "SCRIPT_SCHEMA",
    "SHOT_SCHEMA",
    "STORYBOARD_SCHEMA",
    "AudioPlan",
    "Character",
    "Continuity",
    "ContractValidationError",
    "FilmPlan",
    "Fragment",
    "FragmentProvenance",
    "ModelRoutePlan",
    "Prompt",
    "Provenance",
    "Provenance1",
    "QualityReport",
    "ResourceReference",
    "Scene",
    "Script",
    "Shot",
    "StoryAnalysis",
    "Storyboard",
    "StyleProfile",
    "load_schema",
    "require_valid_contract",
    "require_valid_film_plan",
    "schema_registry",
    "validate_character",
    "validate_contract",
    "validate_film_plan",
    "validate_fragment",
    "validate_prompt",
    "validate_scene",
    "validate_script",
    "validate_shot",
    "validate_storyboard",
    "validator_for",
}

PORT_EXPORTS = {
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
    "NoOpMemory",
    "NoOpObservabilityExporter",
    "ObservabilityExporterPort",
    "PlanningEngine",
    "PortName",
    "PortResolver",
    "PortSpec",
    "SPI_VERSION",
    "StageFactoryPort",
    "StageName",
    "TaskRuntimePort",
    "WorkflowFactoryPort",
    "coerce_port_name",
    "coerce_requirement",
    "is_known_port",
    "is_spi_compatible",
    "negotiate_capabilities",
    "normalize_requirement_label",
    "parse_requirement_label",
    "parse_requirements",
    "requirement_labels",
    "resolve_port",
    "script_namespace",
}

PLAN_PARAMETERS = {
    "script",
    "policy",
    "metadata",
    "engine",
    "executor",
    "plugin_registry",
    "scene_range",
    "continuity_context",
    "asset_manifest",
    "required_capabilities",
    "pipeline",
}

# 1.0 对外任务状态词表：运行态与查询语义都是公开契约，只能追加不能改名
TASK_STATUS_VALUES = {
    "PENDING",
    "SCHEDULED",
    "RUNNING",
    "WAITING",
    "PAUSED",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
}

TASK_QUERY_STATUS_VALUES = {
    "not_found",
    "timeout",
    "unknown",
}

# 1.0 优先级数值对齐 NeoTask，按数值传参的客户端依赖该映射
TASK_PRIORITY_VALUES = {
    "CRITICAL": 10,
    "HIGH": 35,
    "NORMAL": 50,
    "LOW": 85,
}

# 1.0 冻结端口名清单：新增端口必须走 SPI 次版本，不得改名或删除
FROZEN_PORTS = {
    "cache",
    "checkpoint_store",
    "human_decision",
    "knowledge",
    "memory",
    "model_adapter",
    "observability_exporter",
    "planning_engine",
    "stage_factory",
    "workflow_factory",
}


def test_top_level_public_exports_remain_available() -> None:
    """1.0 顶层导出只能追加，不能静默移除。"""
    assert TOP_LEVEL_EXPORTS <= set(penshot.__all__)
    for name in TOP_LEVEL_EXPORTS:
        assert getattr(penshot, name) is not None


def test_sdk_public_exports_remain_available() -> None:
    """SDK 导出面必须保持稳定。"""
    assert SDK_EXPORTS <= set(penshot.sdk.__all__)
    for name in SDK_EXPORTS:
        assert getattr(penshot.sdk, name) is not None


def test_plugin_public_exports_remain_available() -> None:
    """插件 SPI 导出面必须保持稳定。"""
    assert PLUGIN_EXPORTS <= set(penshot.plugins.__all__)
    for name in PLUGIN_EXPORTS:
        assert getattr(penshot.plugins, name) is not None


def test_contract_public_exports_remain_available() -> None:
    """共享契约公共导出只能追加，内部构造辅助不属于冻结面。"""
    assert CONTRACT_EXPORTS <= set(core_contracts.__all__)
    for name in CONTRACT_EXPORTS:
        assert getattr(core_contracts, name) is not None


def test_port_public_exports_remain_available() -> None:
    """端口公共导出只能追加，内部装配与弃用机制不属于冻结面。"""
    assert PORT_EXPORTS <= set(engine_ports.__all__)
    for name in PORT_EXPORTS:
        assert getattr(engine_ports, name) is not None


def test_plan_signature_remains_compatible() -> None:
    """``penshot.plan()`` 的关键参数不得在 1.x 中移除或改名。"""
    parameters = inspect.signature(penshot.plan).parameters
    assert PLAN_PARAMETERS <= set(parameters)


def test_task_status_vocabulary_is_frozen() -> None:
    """任务状态词表是外部契约，只能追加。"""
    assert {status.value for status in TaskStatus} == TASK_STATUS_VALUES
    assert {status.value for status in TaskQueryStatus} == TASK_QUERY_STATUS_VALUES


def test_task_priority_values_are_frozen() -> None:
    """优先级数值映射一旦发布不可回退，按数值传参的客户端依赖它。"""
    assert {member.name: member.value for member in TaskPriority} == (
        TASK_PRIORITY_VALUES
    )


def test_port_names_are_frozen() -> None:
    """冻结端口清单决定插件可声明的端口名，新增必须走 SPI 次版本。"""
    assert {port.value for port in PortName} == FROZEN_PORTS


def test_plugin_api_version_is_frozen() -> None:
    """SPI 主版本在 1.x 期间保持不变。"""
    assert penshot.plugins.PLUGIN_API_VERSION.split(".")[0] == "1"
