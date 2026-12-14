"""Native 与 LangGraph 路径的端口装配一致性测试。"""

from __future__ import annotations

from dataclasses import fields
from types import SimpleNamespace
from typing import Any

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.planning import PlanningPolicy, PlanningRequest
from penshot.engine.community import runtime as runtime_module
from penshot.engine.community.runtime import CommunityRuntime
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.ports.knowledge import EmptyKnowledge, script_namespace
from penshot.providers.model_adapter.default_adapter import DefaultModelAdapter


class _FakePipeline:
    """替代 Native 流水线，仅记录构造参数。"""

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs

    def run(self, *args: Any, **kwargs: Any) -> object:
        return object()


def test_native_path_forwards_plugin_registry_to_engine(monkeypatch) -> None:
    """Native 路径必须把 plugin_registry 传给 CommunityEngine。"""
    captured: dict[str, Any] = {}

    class _FakeCommunityEngine:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(runtime_module, "CommunityEngine", _FakeCommunityEngine)
    monkeypatch.setattr(runtime_module, "NativeCommunityPipeline", _FakePipeline)

    registry = object()
    engine = runtime_module._NativePlanningEngine(PlanningPolicy(), registry)
    engine.plan(PlanningRequest(script="剧本", policy=PlanningPolicy()))

    assert captured["plugin_registry"] is registry


class _FakeCreateShotPlan:
    """跳过实际执行，仅返回引擎类型名。"""

    def __init__(self, engine: Any, executor: Any) -> None:
        self.engine = engine

    def execute(self, request: Any) -> str:
        return type(self.engine).__name__


def _bare_runtime() -> CommunityRuntime:
    instance = object.__new__(CommunityRuntime)
    instance._engine = None
    instance._executor = None
    instance._plugin_registry = None
    instance._knowledge = "knowledge-port"
    instance._memory = "memory-port"
    instance._model_adapter = "model-adapter-port"
    instance._knowledge_explicit = "knowledge-port"
    instance._memory_explicit = "memory-port"
    instance._pipeline = "auto"
    return instance


def _patch_runtime(monkeypatch, engine_cls: type) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    class _RecordingEngine:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            captured["args"] = args
            captured.update(kwargs)

    monkeypatch.setattr(runtime_module, engine_cls.__name__, _RecordingEngine)
    monkeypatch.setattr(runtime_module, "CreateShotPlan", _FakeCreateShotPlan)
    return captured


def test_langgraph_engine_receives_explicit_ports(monkeypatch) -> None:
    """默认 LangGraph 路径必须接收显式 knowledge/memory 端口。"""
    captured = _patch_runtime(monkeypatch, runtime_module._LangGraphPlanningEngine)

    _bare_runtime().plan("剧本")

    assert captured["knowledge_port"] == "knowledge-port"
    assert captured["memory_port"] == "memory-port"
    assert captured["model_adapter_port"] == "model-adapter-port"


def test_native_engine_receives_explicit_ports(monkeypatch) -> None:
    """Native 路径同样接收显式 knowledge/memory 端口。"""
    captured = _patch_runtime(monkeypatch, runtime_module._NativePlanningEngine)

    _bare_runtime().plan("剧本", pipeline="native")

    assert captured["knowledge_port"] == "knowledge-port"
    assert captured["memory_port"] == "memory-port"


def test_langgraph_pipeline_applies_plugin_cache(monkeypatch) -> None:
    """异步任务路径必须把插件 cache 端口接入 LLM 缓存。"""
    from penshot.engine.community.workflow import workflow_pipeline as pipeline_module

    cache = object()
    captured: list[object] = []

    class _CacheRegistry:
        def resolve_port(self, name: str) -> Any:
            return cache if name == "cache" else None

    class _CheckpointStore:
        def create(self, *args: Any, **kwargs: Any) -> None:
            return None

    monkeypatch.setattr(
        pipeline_module, "set_llm_cache", lambda value: captured.append(value)
    )
    monkeypatch.setattr(
        pipeline_module.MultiAgentPipeline,
        "_resolve_checkpoint_store",
        lambda self, explicit: _CheckpointStore(),
    )
    monkeypatch.setattr(
        pipeline_module.MultiAgentPipeline, "_init_agents", lambda self: None
    )
    monkeypatch.setattr(
        pipeline_module.MultiAgentPipeline, "_build_workflow", lambda self: None
    )

    pipeline_module.MultiAgentPipeline(
        "S1",
        "T1",
        ShotConfig(enable_llm=False),
        None,
        plugin_registry=_CacheRegistry(),
    )

    assert captured == [cache]


class _FakeKnowledge:
    """记录知识写入调用。"""

    def __init__(self) -> None:
        self.stored: list[tuple[str, list[dict[str, Any]]]] = []

    def store(self, items, *, namespace: str = "default") -> None:
        self.stored.append((namespace, list(items)))

    def query(self, query: str, **kwargs: Any):
        return ()

    def has(self, *, namespace: str = "default") -> bool:
        return bool(self.stored)


class _FakeRegistry:
    def __init__(self, port: Any) -> None:
        self.port = port

    def resolve_port(self, name: str) -> Any:
        return self.port


def _bare_nodes() -> WorkflowNodes:
    nodes = object.__new__(WorkflowNodes)
    nodes.script_id = "S1"
    nodes.knowledge = _FakeKnowledge()
    return nodes


def test_knowledge_resolution_priority() -> None:
    """知识解析遵循显式 > 插件 > 空实现。"""
    nodes = _bare_nodes()
    explicit = _FakeKnowledge()

    assert nodes._resolve_knowledge(explicit, None) is explicit
    plugin_port = _FakeKnowledge()
    assert nodes._resolve_knowledge(None, _FakeRegistry(plugin_port)) is plugin_port
    assert isinstance(nodes._resolve_knowledge(None, None), EmptyKnowledge)


def test_langgraph_stores_characters_and_prompts() -> None:
    """LangGraph 路径与 Native 一样把角色和 Prompt 写入知识端口。"""
    nodes = _bare_nodes()
    parsed = SimpleNamespace(
        characters=[
            SimpleNamespace(
                character_id="C1",
                name="Alice",
                role_type="lead",
                description="主角",
            )
        ]
    )
    instructions = SimpleNamespace(
        fragments=[
            SimpleNamespace(
                fragment_id="F1",
                prompt="a rainy street",
                shot_type="wide",
                duration=3,
            )
        ]
    )

    nodes._store_characters(parsed)
    nodes._store_prompt_fragments(instructions)

    assert nodes.knowledge.stored[0][0] == script_namespace("S1", "characters")
    assert nodes.knowledge.stored[0][1] == [
        {
            "document_id": "S1_char_C1",
            "text": "Alice",
            "metadata": {
                "kind": "character",
                "script_id": "S1",
                "role": "lead",
                "desc": "主角",
            },
        }
    ]
    assert nodes.knowledge.stored[1][0] == script_namespace("S1", "prompt_fragments")
    assert nodes.knowledge.stored[1][1][0]["document_id"] == "S1_prompt_F1"
    assert nodes.knowledge.stored[1][1][0]["text"] == "a rainy street"


class _FakeModelAdapter:
    """记录提示词适配调用。"""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, str, str | None]] = []

    def adapt_prompt(self, prompt: Any, *, model_name: str, shot_type=None) -> Any:
        self.calls.append((prompt, model_name, shot_type))
        return {"model": model_name, "prompt": prompt}

    def supports(self, model_name: str) -> bool:
        return True

    def available_models(self) -> tuple[str, ...]:
        return ("fake",)


def test_model_adapter_resolution_priority() -> None:
    """模型适配器遵循显式 > 插件 > 默认。"""
    nodes = _bare_nodes()
    explicit = _FakeModelAdapter()
    plugin_port = _FakeModelAdapter()

    assert nodes._resolve_model_adapter(explicit, None) is explicit
    assert nodes._resolve_model_adapter(None, _FakeRegistry(plugin_port)) is plugin_port
    assert isinstance(nodes._resolve_model_adapter(None, None), DefaultModelAdapter)


def test_adapt_instructions_uses_model_adapter_port() -> None:
    """提示词路由必须经过模型适配器端口，而不是内部工厂。"""
    nodes = _bare_nodes()
    adapter = _FakeModelAdapter()
    nodes.model_adapter = adapter
    instructions = SimpleNamespace(
        fragments=[
            SimpleNamespace(fragment_id="F1", shot_type="wide"),
            SimpleNamespace(fragment_id="F2", shot_type="close"),
        ]
    )

    packages = nodes._adapt_instructions(instructions, "runway")

    assert packages == [
        {"model": "runway_gen4", "prompt": instructions.fragments[0]},
        {"model": "runway_gen4", "prompt": instructions.fragments[1]},
    ]
    assert [call[1] for call in adapter.calls] == ["runway_gen4", "runway_gen4"]
    assert [call[2] for call in adapter.calls] == ["wide", "close"]


def test_policy_fields_are_mapped_or_exempt() -> None:
    """PlanningPolicy 的每个字段必须显式映射或明确豁免，否则会静默丢失。"""
    mapped = {source for source, _ in runtime_module.POLICY_TO_SHOT_FIELDS}
    exempt = runtime_module.POLICY_FIELDS_CONSUMED_BY_BOUNDARY

    assert mapped.isdisjoint(exempt)
    assert {field.name for field in fields(PlanningPolicy)} == mapped | exempt


def test_policy_values_reach_shot_config() -> None:
    """映射表必须真正落到遗留配置字段上（含改名别名）。"""
    policy = PlanningPolicy(
        max_fragment_duration=4.0,
        min_fragment_duration=1.5,
        duration_split_threshold=4.5,
        prompt_length_min=30,
        prompt_length_max=180,
        max_total_loops=7,
        workflow_timeout=600,
        language="zh",
    )

    config = runtime_module._shot_config(policy)

    assert config.max_fragment_duration == 4.0
    assert config.min_fragment_duration == 1.5
    assert config.duration_split_threshold == 4.5
    assert config.min_prompt_length == 30
    assert config.max_prompt_length == 180
    assert config.max_total_loops == 7
    assert config.workflow_timeout == 600
    # 社区同步路径固定不启用 LLM，与策略无关
    assert config.enable_llm is False
