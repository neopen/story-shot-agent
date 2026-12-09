"""社区版同步规划运行时。"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING
from uuid import uuid4

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.planning import PlanningPolicy, PlanningRequest, SceneRange
from penshot.core.domain.shot_language import ShotLanguage, set_language
from penshot.engine.execution import CreateShotPlan, InlineExecutionAdapter
from penshot.engine.ports.cache import CachePort, InMemoryCache
from penshot.engine.ports.capabilities import (
    CapabilityRequirement,
    CapabilityResolution,
    negotiate_capabilities,
)
from penshot.engine.ports.embedding import EmbeddingPort, NoOpEmbedding
from penshot.engine.ports.execution import ExecutionPort
from penshot.engine.ports.knowledge import EmptyKnowledge, KnowledgePort
from penshot.engine.ports.memory import MemoryPort, NoOpMemory
from penshot.engine.ports.model_adapter import DefaultModelAdapter, ModelAdapterPort
from penshot.engine.ports.planning import PlanningEngine
from penshot.providers.client_factory import set_llm_cache

from .engine import CommunityEngine
from .pipeline import NativeCommunityPipeline

if TYPE_CHECKING:
    from penshot.core.contracts import FilmPlan
    from penshot.plugins import PluginRegistry


def _coerce_policy(
    policy: PlanningPolicy | Mapping[str, object] | None,
) -> PlanningPolicy:
    """把外部传入的字典策略转换为领域策略。"""
    if policy is None:
        return PlanningPolicy()
    if isinstance(policy, PlanningPolicy):
        return policy
    return PlanningPolicy(**dict(policy))


def _coerce_scene_range(
    scene_range: SceneRange | Mapping[str, object] | None,
) -> SceneRange | None:
    """把外部传入的字典窗口转换为领域值对象。"""
    if scene_range is None or isinstance(scene_range, SceneRange):
        return scene_range
    return SceneRange(**dict(scene_range))


def _shot_config(policy: PlanningPolicy) -> ShotConfig:
    """只在引擎边界把公共策略映射为遗留 ShotConfig。"""
    return ShotConfig(
        enable_llm=False,
        max_fragment_duration=policy.max_fragment_duration,
        min_fragment_duration=policy.min_fragment_duration,
        duration_split_threshold=policy.duration_split_threshold,
        min_prompt_length=policy.prompt_length_min,
        max_prompt_length=policy.prompt_length_max,
        max_total_loops=policy.max_total_loops,
        workflow_timeout=policy.workflow_timeout,
    )


class _NativePlanningEngine:
    """把原生顺序流水线适配为 PlanningEngine。"""

    def __init__(
        self,
        policy: PlanningPolicy,
        plugin_registry: PluginRegistry | None = None,
        knowledge_port: KnowledgePort | None = None,
        memory_port: MemoryPort | None = None,
    ) -> None:
        self._policy = policy
        self._plugin_registry = plugin_registry
        self._knowledge = knowledge_port
        self._memory = memory_port

    def plan(self, request: PlanningRequest) -> FilmPlan:
        script = request.script
        script_id = str(
            request.metadata.get("script_id")
            or f"script_{hashlib.sha256(script.encode('utf-8')).hexdigest()[:12]}"
        )
        task_id = request.metadata.get("task_id")
        if self._policy.language:
            # 语言在遗留 Stage 内通过全局状态读取，规划入口统一设置一次
            set_language(ShotLanguage.from_string(self._policy.language))
        engine = CommunityEngine(
            config=_shot_config(self._policy),
            plugin_registry=self._plugin_registry,
        )
        pipeline = NativeCommunityPipeline(
            script_id=script_id,
            task_id=str(task_id) if task_id is not None else None,
            engine=engine,
            plugin_registry=self._plugin_registry,
            knowledge_port=self._knowledge,
            memory_port=self._memory,
        )
        return pipeline.run(
            script,
            request.scene_range,
            request.continuity_context,
            language=self._policy.language,
            asset_manifest=request.asset_manifest,
        )


def _run_sync(coroutine):
    """在同步入口执行协程；已有事件循环时切换到独立线程。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


class _LangGraphPlanningEngine:
    """把 LangGraph 工作流适配为 PlanningEngine。

    LangGraph 是默认编排引擎，负责节点回滚、质量审计循环、人工介入与
    检查点恢复。窗口规划与跨轮连续性上下文仍由 Native 快速路径处理。
    """

    def __init__(
        self,
        policy: PlanningPolicy,
        plugin_registry: PluginRegistry | None = None,
        knowledge_port: KnowledgePort | None = None,
        memory_port: MemoryPort | None = None,
        model_adapter_port: ModelAdapterPort | None = None,
    ) -> None:
        self._policy = policy
        self._plugin_registry = plugin_registry
        self._knowledge = knowledge_port
        self._memory = memory_port
        self._model_adapter = model_adapter_port

    def plan(self, request: PlanningRequest) -> FilmPlan:
        from penshot.core.contracts import FilmPlan
        from penshot.engine.community.workflow.workflow_pipeline import (
            MultiAgentPipeline,
        )

        script = request.script
        script_id = str(
            request.metadata.get("script_id")
            or f"script_{hashlib.sha256(script.encode('utf-8')).hexdigest()[:12]}"
        )
        task_id = str(request.metadata.get("task_id") or f"sync_{uuid4().hex[:12]}")
        if self._policy.language:
            set_language(ShotLanguage.from_string(self._policy.language))

        config = _shot_config(self._policy)
        pipeline = MultiAgentPipeline(
            script_id,
            task_id,
            config,
            None,
            plugin_registry=self._plugin_registry,
            knowledge_port=self._knowledge,
            memory_port=self._memory,
            model_adapter_port=self._model_adapter,
        )
        try:
            result = _run_sync(
                pipeline.run_process(
                    script,
                    config,
                    asset_manifest=dict(request.asset_manifest)
                    if request.asset_manifest
                    else None,
                )
            )
        finally:
            pipeline.close()

        if not result.get("success"):
            raise RuntimeError(result.get("error") or "LangGraph 工作流执行失败")
        data = result.get("data") or {}
        film_plan = data.get("film_plan") if isinstance(data, Mapping) else None
        if film_plan is None and isinstance(data, Mapping):
            if data.get("schema") == "penshot.film_plan":
                film_plan = data
        if not isinstance(film_plan, Mapping):
            raise TypeError("LangGraph 工作流未返回 FilmPlan")
        plan = FilmPlan.model_validate(dict(film_plan))
        if self._policy.language:
            plan = plan.model_copy(
                update={
                    "script": plan.script.model_copy(
                        update={"language": self._policy.language}
                    )
                }
            )
        if request.asset_manifest:
            from penshot.engine.community.workflow.workflow_film_plan import (
                instructions_from_film_plan,
                upsert_instructions,
            )

            instructions = instructions_from_film_plan(plan)
            if instructions is not None:
                instructions.asset_manifest = dict(request.asset_manifest)
                plan = upsert_instructions(plan, instructions)
        return plan


class CommunityRuntime:
    """组装社区版同步规划用例。

    默认使用 LangGraph 编排；窗口规划或跨轮连续性上下文使用 Native
    快速路径。运行时持有端口的装配结果，外部可通过只读属性访问当前
    实际使用的端口实例，便于日志和调试。
    """

    # 允许测试或部分初始化场景在未调用 __init__ 时仍能安全读取
    _knowledge_explicit: KnowledgePort | None = None
    _memory_explicit: MemoryPort | None = None
    _model_adapter: ModelAdapterPort | None = None

    def __init__(
        self,
        engine: PlanningEngine | None = None,
        executor: ExecutionPort | None = None,
        plugin_registry: PluginRegistry | None = None,
        knowledge_port: KnowledgePort | None = None,
        memory_port: MemoryPort | None = None,
        cache_port: CachePort | None = None,
        model_adapter_port: ModelAdapterPort | None = None,
        embedding_port: EmbeddingPort | None = None,
        required_capabilities: Iterable[CapabilityRequirement | str] | None = None,
        pipeline: str = "auto",
    ) -> None:
        self._engine = engine
        self._pipeline = pipeline
        self._executor = executor or InlineExecutionAdapter()
        self._plugin_registry = plugin_registry
        # 保留调用方显式注入，LangGraph 路径交由 WorkflowNodes 选择社区默认
        self._knowledge_explicit = knowledge_port
        self._memory_explicit = memory_port
        # 能力协商：启动时失败优于执行中失败
        self._capability_resolution: tuple[CapabilityResolution, ...] = (
            negotiate_capabilities(required_capabilities, plugin_registry)
            if required_capabilities is not None
            else ()
        )

        # KnowledgePort: 显式 > PluginRegistry > EmptyKnowledge
        if knowledge_port is not None:
            self._knowledge = knowledge_port
        elif plugin_registry is not None:
            self._knowledge = (
                plugin_registry.resolve_port("knowledge") or EmptyKnowledge()
            )
        else:
            self._knowledge = EmptyKnowledge()

        # MemoryPort: 显式 > PluginRegistry > NoOpMemory
        if memory_port is not None:
            self._memory = memory_port
        elif plugin_registry is not None:
            self._memory = plugin_registry.resolve_port("memory") or NoOpMemory()
        else:
            self._memory = NoOpMemory()

        # CachePort: 显式 > PluginRegistry > InMemoryCache
        if cache_port is not None:
            self._cache = cache_port
        elif plugin_registry is not None:
            self._cache = plugin_registry.resolve_port("cache") or InMemoryCache()
        else:
            self._cache = InMemoryCache()

        # ModelAdapterPort: 显式 > PluginRegistry > DefaultModelAdapter
        if model_adapter_port is not None:
            self._model_adapter = model_adapter_port
        elif plugin_registry is not None:
            self._model_adapter = (
                plugin_registry.resolve_port("model_adapter") or DefaultModelAdapter()
            )
        else:
            self._model_adapter = DefaultModelAdapter()

        # EmbeddingPort: 显式 > PluginRegistry > NoOpEmbedding
        if embedding_port is not None:
            self._embedding = embedding_port
        elif plugin_registry is not None:
            self._embedding = (
                plugin_registry.resolve_port("embedding") or NoOpEmbedding()
            )
        else:
            self._embedding = NoOpEmbedding()

        # 将 CachePort 注册到 LLM 客户端全局 hook
        set_llm_cache(self._cache)

    # ------------------------------------------------------------------
    # 公共端口属性（只读，供 Pipeline / Engine / LLM 客户端使用）
    # ------------------------------------------------------------------

    @property
    def knowledge(self) -> KnowledgePort:
        """当前装配的 KnowledgePort 实例。"""
        return self._knowledge

    @property
    def memory(self) -> MemoryPort:
        """当前装配的 MemoryPort 实例。"""
        return self._memory

    @property
    def cache(self) -> CachePort:
        """当前装配的 CachePort 实例。"""
        return self._cache

    @property
    def model_adapter(self) -> ModelAdapterPort:
        """当前装配的 ModelAdapterPort 实例。"""
        return self._model_adapter

    @property
    def embedding(self) -> EmbeddingPort:
        """当前装配的 EmbeddingPort 实例。"""
        return self._embedding

    @property
    def capability_resolution(self) -> tuple[CapabilityResolution, ...]:
        """本次运行时协商出的能力提供者。"""
        return self._capability_resolution

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------

    def plan(
        self,
        script: str,
        *,
        policy: PlanningPolicy | Mapping[str, object] | None = None,
        metadata: Mapping[str, object] | None = None,
        scene_range: SceneRange | Mapping[str, object] | None = None,
        continuity_context: Mapping[str, object] | None = None,
        asset_manifest: Mapping[str, object] | None = None,
        pipeline: str | None = None,
    ) -> FilmPlan:
        """执行一次社区版同步规划。

        ``pipeline`` 可选 ``auto`` / ``langgraph`` / ``native``。默认
        ``auto``：完整编排使用 LangGraph；窗口规划或跨轮连续性上下文使用
        Native 快速路径。
        """
        resolved = _coerce_policy(policy)
        request = PlanningRequest(
            script=script,
            policy=resolved,
            metadata=dict(metadata or {}),
            scene_range=_coerce_scene_range(scene_range),
            continuity_context=dict(continuity_context or {}) or None,
            asset_manifest=dict(asset_manifest) if asset_manifest else None,
        )
        requested = pipeline or self._pipeline
        if self._engine is not None:
            engine = self._engine
        elif requested == "native":
            engine = _NativePlanningEngine(
                resolved,
                self._plugin_registry,
                knowledge_port=self._knowledge,
                memory_port=self._memory,
            )
        elif requested == "langgraph":
            engine = _LangGraphPlanningEngine(
                resolved,
                self._plugin_registry,
                knowledge_port=self._knowledge_explicit,
                memory_port=self._memory_explicit,
                model_adapter_port=self._model_adapter,
            )
        elif requested == "auto":
            if request.scene_range is not None or request.continuity_context:
                engine = _NativePlanningEngine(
                    resolved,
                    self._plugin_registry,
                    knowledge_port=self._knowledge,
                    memory_port=self._memory,
                )
            else:
                engine = _LangGraphPlanningEngine(
                    resolved,
                    self._plugin_registry,
                    knowledge_port=self._knowledge_explicit,
                    memory_port=self._memory_explicit,
                    model_adapter_port=self._model_adapter,
                )
        else:
            raise ValueError(f"未知编排方式: {requested}")
        return CreateShotPlan(engine, self._executor).execute(request)


__all__ = ["CommunityRuntime"]
