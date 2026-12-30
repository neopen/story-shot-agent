"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: multi_agent_pipeline.py
@Description: 多智能体协作流程，负责协调各个智能体完成端到端的分镜生成
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/10 - 至今
"""

import asyncio
import time
from collections.abc import Callable
from typing import Any, cast

from langgraph.graph import END

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.shot_language import reset_language, set_language
from penshot.engine.community.engine import CommunityEngine
from penshot.engine.ports.cache import CachePort, InMemoryCache
from penshot.engine.ports.harness import (
    CheckpointStorePort,
    NoOpObservabilityExporter,
    ObservabilityExporterPort,
)
from penshot.engine.ports.human import HumanApprovalRequired
from penshot.engine.ports.registry import PortName, resolve_port
from penshot.logger import debug, error, info, warning
from penshot.plugins import PluginRegistry
from penshot.providers.client_factory import (
    get_default_llm,
    get_llm_client,
    set_llm_cache,
    use_llm_cache,
)
from penshot.providers.llm_budget import (
    LLMBudgetExceeded,
    get_llm_budget_summary,
    use_llm_budget,
)
from penshot.utils.log_utils import print_log_exception
from penshot.utils.obj_utils import to_dict

from .workflow_checkpointer import CommunityCheckpointStore
from .workflow_decision import PipelineDecision
from .workflow_film_plan import (
    PARSER_NAMESPACE,
    PROMPT_NAMESPACE,
    QUALITY_NAMESPACE,
    SEGMENTER_NAMESPACE,
    SPLITTER_NAMESPACE,
)
from .workflow_logger import get_workflow_logger
from .workflow_models import AgentStage, PipelineNode, PipelineState
from .workflow_nodes import WorkflowNodes
from .workflow_orchestrator import WorkflowOrchestrator
from .workflow_output_fixer import (
    WorkflowOutputFixer,
    _film_plan_data,
    _get_canonical_film_plan,
    _get_canonical_view,
    _get_domain_value,
    fix_canonical_fragment_stats,
    is_workflow_completed,
)
from .workflow_plugin_host import apply_before_workflow
from .workflow_state_types import ConfigState, InputState, WorkflowState

# 工作流总超时默认值（秒）：未在输入级或用户配置中显式指定时使用
DEFAULT_WORKFLOW_TIMEOUT = 1800


def resolve_workflow_timeout(state: WorkflowState) -> int:
    """解析工作流总超时（秒），优先级：输入级 > 用户配置 > 默认值。

    ``InputState.timeout`` 仅供调用方显式覆盖；否则使用本次任务的
    ``ShotConfig.workflow_timeout``，避免状态模型里的旧默认值覆盖用户配置。
    """
    if state.input.timeout is not None:
        return state.input.timeout
    user_config = state.input.user_config
    configured = getattr(user_config, "workflow_timeout", None)
    if configured:
        return int(configured)
    return DEFAULT_WORKFLOW_TIMEOUT


class MultiAgentPipeline:
    """多智能体协作流程"""

    # 允许测试或部分初始化场景在未调用 __init__ 时仍能安全读取
    knowledge_port: Any = None
    memory_port: Any = None
    model_adapter_port: Any = None

    def __init__(
        self,
        script_id: str,
        task_id: str,
        config: ShotConfig,
        progress_sink: Any,
        plugin_registry: PluginRegistry | None = None,
        human_decision_port: Any = None,
        checkpoint_store: CheckpointStorePort | None = None,
        observability_exporter: ObservabilityExporterPort | None = None,
        knowledge_port: Any = None,
        memory_port: Any = None,
        model_adapter_port: Any = None,
        cache_port: CachePort | None = None,
    ) -> None:
        """
        初始化多智能体流程

        Args:
            script_id: 剧本ID
            config: 用户配置（LLM）
            checkpoint_store: 检查点存储；显式 > 插件 > 社区默认
            observability_exporter: 可观测性导出；显式 > 插件 > 空实现
        """
        self.script_id = script_id
        self.task_id = task_id
        self.config = config or ShotConfig()
        self.progress_sink = progress_sink
        self.plugin_registry = plugin_registry
        self.human_decision_port = human_decision_port
        self.knowledge_port = knowledge_port
        self.memory_port = memory_port
        self.model_adapter_port = model_adapter_port
        self.cache_port = cache_port

        # 任务级语言先于 Agent 构建生效：工作线程不会继承请求上下文，
        # 因此由任务配置携带语言，在本线程设置一次即可覆盖后续所有 Agent 构建
        if self.config.language:
            set_language(self.config.language)
        else:
            reset_language()

        # Harness 端口：先解析存储再创建检查点，确保插件实现可接管持久化
        self._checkpoint_store = self._resolve_checkpoint_store(checkpoint_store)
        self.checkpointer = self._checkpoint_store.create(
            self.script_id, self.task_id, self.config
        )
        self._observability_exporter = self._resolve_observability_exporter(
            observability_exporter
        )

        # CachePort：显式 > 插件 > 内存缓存；异步任务路径也统一接入 LLM 缓存
        self._cache = cast(
            CachePort,
            resolve_port(
                cache_port,
                PortName.CACHE,
                self.plugin_registry,
                InMemoryCache,
            ),
        )
        set_llm_cache(self._cache)

        self.llm = (
            get_llm_client(self.config)
            if self.config.has_llm_config()
            else get_default_llm()
        )
        # 统一观测入口：节点耗时、重试、审计指标都写入同一任务日志
        self.workflow_logger = get_workflow_logger(self.task_id, self.script_id)
        # 所有结构化日志同时转发给插件可观测性导出器
        self.workflow_logger.set_exporter(self._observability_exporter)
        self._init_agents()
        self.workflow = self._build_workflow()

    def _resolve_checkpoint_store(
        self, explicit: CheckpointStorePort | None
    ) -> CheckpointStorePort:
        """按“显式 > 插件 > 社区默认”解析检查点存储。"""
        return cast(
            CheckpointStorePort,
            resolve_port(
                explicit,
                PortName.CHECKPOINT_STORE,
                self.plugin_registry,
                CommunityCheckpointStore,
            ),
        )

    def _resolve_observability_exporter(
        self, explicit: ObservabilityExporterPort | None
    ) -> ObservabilityExporterPort:
        """按“显式 > 插件 > 空实现”解析可观测性导出器。"""
        return cast(
            ObservabilityExporterPort,
            resolve_port(
                explicit,
                PortName.OBSERVABILITY_EXPORTER,
                self.plugin_registry,
                NoOpObservabilityExporter,
            ),
        )

    def _init_agents(self) -> None:
        """初始化各个智能体"""
        debug("初始化智能体组件")

        # Native 与 LangGraph 共用 CommunityEngine，确保 stage_factory 端口一致生效
        engine = CommunityEngine(
            llm=self.llm,
            config=self.config,
            plugin_registry=self.plugin_registry,
        )
        self.script_parser = engine.create_script_parser()
        self.shot_segmenter = engine.create_shot_segmenter()
        self.video_splitter = engine.create_video_splitter()
        self.prompt_converter = engine.create_prompt_converter()
        self.quality_auditor = engine.create_quality_auditor()

        # 初始化工作流节点集合
        self.workflow_nodes = WorkflowNodes(
            script_id=self.script_id,
            script_parser=self.script_parser,
            shot_segmenter=self.shot_segmenter,
            video_splitter=self.video_splitter,
            prompt_converter=self.prompt_converter,
            quality_auditor=self.quality_auditor,
            llm=self.llm,
            progress_sink=self.progress_sink,
            plugin_registry=self.plugin_registry,
            human_decision_port=self.human_decision_port,
            workflow_logger=self.workflow_logger,
            knowledge_port=self.knowledge_port,
            memory_port=self.memory_port,
            model_adapter_port=self.model_adapter_port,
            community_engine=engine,
        )
        # 工作流决策函数
        self.decision_funcs = PipelineDecision(self.workflow_logger)
        # 初始化修复器
        self.output_fixer = WorkflowOutputFixer()

    def _wrap_node(
        self,
        node_name: str,
        node_func: Callable[[WorkflowState], WorkflowState],
    ) -> Callable[[WorkflowState], WorkflowState]:
        """包装节点执行，统一记录进入、耗时与异常退出。

        未在这里捕获异常并吞掉，仅补充观测信息后原样抛出，保持工作流
        原有的错误路由行为不变。
        """

        def wrapped(graph_state: WorkflowState) -> WorkflowState:
            started_at = time.time()
            self.workflow_logger.log_node_enter(node_name)
            try:
                result = node_func(graph_state)
            except Exception as exc:
                self.workflow_logger.log_node_exit(
                    node_name, success=False, error=str(exc)
                )
                raise
            self.workflow_logger.log_node_exit(node_name, success=True)
            self.workflow_logger.log_performance(node_name, time.time() - started_at)
            return result

        return wrapped

    def _wrap_decision(
        self,
        node_name: str,
        decision_func: Callable[[WorkflowState], Any],
    ) -> Callable[[WorkflowState], Any]:
        """包装条件边决策，统一记录决策结果。"""

        def decide(graph_state: WorkflowState) -> Any:
            result = decision_func(graph_state)
            value = getattr(result, "value", result)
            self.workflow_logger.log_decision(node_name, str(value))
            return result

        return decide

    def _build_workflow(self) -> Any:
        """使用 WorkflowOrchestrator 初始化基于LangGraph的工作流"""
        debug("使用 WorkflowOrchestrator 初始化LangGraph工作流")

        # 创建编排器
        orchestrator = WorkflowOrchestrator()

        # ========== 注册所有工作流节点 ==========
        orchestrator.add_node(
            PipelineNode.PARSE_SCRIPT.value,
            self._wrap_node(
                PipelineNode.PARSE_SCRIPT.value,
                lambda graph_state: self.workflow_nodes.parse_script_node(graph_state),
            ),
        )

        orchestrator.add_node(
            PipelineNode.GENERATE_ASSETS.value,
            self._wrap_node(
                PipelineNode.GENERATE_ASSETS.value,
                lambda graph_state: self.workflow_nodes.generate_assets_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.SEGMENT_SHOT.value,
            self._wrap_node(
                PipelineNode.SEGMENT_SHOT.value,
                lambda graph_state: self.workflow_nodes.split_shots_node(graph_state),
            ),
        )

        orchestrator.add_node(
            PipelineNode.SPLIT_VIDEO.value,
            self._wrap_node(
                PipelineNode.SPLIT_VIDEO.value,
                lambda graph_state: self.workflow_nodes.fragment_for_ai_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.CONVERT_PROMPT.value,
            self._wrap_node(
                PipelineNode.CONVERT_PROMPT.value,
                lambda graph_state: self.workflow_nodes.generate_prompts_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.ROUTE_MODEL.value,
            self._wrap_node(
                PipelineNode.ROUTE_MODEL.value,
                lambda graph_state: self.workflow_nodes.route_model_node(graph_state),
            ),
        )

        orchestrator.add_node(
            PipelineNode.AUDIT_QUALITY.value,
            self._wrap_node(
                PipelineNode.AUDIT_QUALITY.value,
                lambda graph_state: self.workflow_nodes.quality_audit_node(graph_state),
            ),
        )

        orchestrator.add_node(
            PipelineNode.REPAIR_EXECUTE.value,
            self._wrap_node(
                PipelineNode.REPAIR_EXECUTE.value,
                lambda graph_state: self.workflow_nodes.repair_execute_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.CONTINUITY_CHECK.value,
            self._wrap_node(
                PipelineNode.CONTINUITY_CHECK.value,
                lambda graph_state: self.workflow_nodes.continuity_check_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.ERROR_HANDLER.value,
            self._wrap_node(
                PipelineNode.ERROR_HANDLER.value,
                lambda graph_state: self.workflow_nodes.error_handler_node(graph_state),
            ),
        )

        orchestrator.add_node(
            PipelineNode.GENERATE_OUTPUT.value,
            self._wrap_node(
                PipelineNode.GENERATE_OUTPUT.value,
                lambda graph_state: self.workflow_nodes.generate_output_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.HUMAN_INTERVENTION.value,
            self._wrap_node(
                PipelineNode.HUMAN_INTERVENTION.value,
                lambda graph_state: self.workflow_nodes.human_intervention_node(
                    graph_state
                ),
            ),
        )

        orchestrator.add_node(
            PipelineNode.LOOP_CHECK.value,
            self._wrap_node(
                PipelineNode.LOOP_CHECK.value,
                lambda graph_state: self.workflow_nodes.loop_check_node(graph_state),
            ),
        )

        # ========== 添加条件边（决策路由） ==========

        # 剧本解析后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.PARSE_SCRIPT.value,
            self._wrap_decision(
                PipelineNode.PARSE_SCRIPT.value,
                self.decision_funcs.decide_after_parsing,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.GENERATE_ASSETS.value,
                PipelineState.NEEDS_RETRY: PipelineNode.PARSE_SCRIPT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
            },
        )

        # 资产锚点生成后的分支（M0.4.2）
        orchestrator.add_conditional_edge(
            PipelineNode.GENERATE_ASSETS.value,
            self._wrap_decision(
                PipelineNode.GENERATE_ASSETS.value,
                self.decision_funcs.decide_after_assets,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.SEGMENT_SHOT.value,
                PipelineState.VALID: PipelineNode.SEGMENT_SHOT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
            },
        )

        # 镜头拆分后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.SEGMENT_SHOT.value,
            self._wrap_decision(
                PipelineNode.SEGMENT_SHOT.value,
                self.decision_funcs.decide_after_splitting,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.LOOP_CHECK.value,
                PipelineState.NEEDS_RETRY: PipelineNode.SEGMENT_SHOT.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.SEGMENT_SHOT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
            },
        )

        # AI分段后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.SPLIT_VIDEO.value,
            self._wrap_decision(
                PipelineNode.SPLIT_VIDEO.value,
                self.decision_funcs.decide_after_fragmenting,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.LOOP_CHECK.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.SPLIT_VIDEO.value,
                PipelineState.NEEDS_RETRY: PipelineNode.SPLIT_VIDEO.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
            },
        )

        # Prompt生成后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.CONVERT_PROMPT.value,
            self._wrap_decision(
                PipelineNode.CONVERT_PROMPT.value,
                self.decision_funcs.decide_after_prompts,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.ROUTE_MODEL.value,
                PipelineState.VALID: PipelineNode.ROUTE_MODEL.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.CONVERT_PROMPT.value,
                PipelineState.NEEDS_RETRY: PipelineNode.CONVERT_PROMPT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
            },
        )

        # 目标模型路由后的分支（M0.4.3）
        orchestrator.add_conditional_edge(
            PipelineNode.ROUTE_MODEL.value,
            self._wrap_decision(
                PipelineNode.ROUTE_MODEL.value,
                self.decision_funcs.decide_after_routing,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.LOOP_CHECK.value,
                PipelineState.VALID: PipelineNode.LOOP_CHECK.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.ROUTE_MODEL.value,
                PipelineState.NEEDS_RETRY: PipelineNode.ROUTE_MODEL.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
            },
        )

        # 循环检查节点的分支
        orchestrator.add_conditional_edge(
            PipelineNode.LOOP_CHECK.value,
            self._wrap_decision(
                PipelineNode.LOOP_CHECK.value,
                self.decision_funcs.decide_after_loop_check,
            ),
            {
                PipelineNode.SEGMENT_SHOT: PipelineNode.SEGMENT_SHOT.value,
                PipelineNode.SPLIT_VIDEO: PipelineNode.SPLIT_VIDEO.value,
                PipelineNode.CONVERT_PROMPT: PipelineNode.CONVERT_PROMPT.value,
                PipelineNode.AUDIT_QUALITY: PipelineNode.AUDIT_QUALITY.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
            },
        )

        # 质量审查后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.AUDIT_QUALITY.value,
            self._wrap_decision(
                PipelineNode.AUDIT_QUALITY.value,
                self.decision_funcs.decide_after_audit,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.CONTINUITY_CHECK.value,
                PipelineState.VALID: PipelineNode.CONTINUITY_CHECK.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.CONVERT_PROMPT.value,
                PipelineState.NEEDS_RETRY: PipelineNode.CONVERT_PROMPT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
                PipelineState.ABORT: END,
                # 上游产物变化后按最早失效阶段重建，再复审
                PipelineNode.SEGMENT_SHOT.value: PipelineNode.SEGMENT_SHOT.value,
                PipelineNode.SPLIT_VIDEO.value: PipelineNode.SPLIT_VIDEO.value,
                PipelineNode.CONVERT_PROMPT.value: PipelineNode.CONVERT_PROMPT.value,
                PipelineNode.REPAIR_EXECUTE.value: PipelineNode.REPAIR_EXECUTE.value,
            },
        )

        # 结构化修复执行后：仅 convert_prompt 直接复审，上游阶段先重建下游再复审
        orchestrator.add_conditional_edge(
            PipelineNode.REPAIR_EXECUTE.value,
            self._wrap_decision(
                PipelineNode.REPAIR_EXECUTE.value,
                self.decision_funcs.decide_after_repair_execute,
            ),
            {
                PipelineNode.AUDIT_QUALITY.value: PipelineNode.AUDIT_QUALITY.value,
                PipelineNode.CONVERT_PROMPT.value: PipelineNode.CONVERT_PROMPT.value,
                PipelineNode.SPLIT_VIDEO.value: PipelineNode.SPLIT_VIDEO.value,
                PipelineNode.SEGMENT_SHOT.value: PipelineNode.SEGMENT_SHOT.value,
                PipelineNode.PARSE_SCRIPT.value: PipelineNode.PARSE_SCRIPT.value,
            },
        )

        # 连续性检查后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.CONTINUITY_CHECK.value,
            self._wrap_decision(
                PipelineNode.CONTINUITY_CHECK.value,
                self.decision_funcs.decide_after_continuity,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.GENERATE_OUTPUT.value,
                PipelineState.VALID: PipelineNode.GENERATE_OUTPUT.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.CONVERT_PROMPT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
                # 连续性修复按问题来源阶段动态路由（决策返回节点名）
                PipelineNode.PARSE_SCRIPT.value: PipelineNode.PARSE_SCRIPT.value,
                PipelineNode.SEGMENT_SHOT.value: PipelineNode.SEGMENT_SHOT.value,
                PipelineNode.SPLIT_VIDEO.value: PipelineNode.SPLIT_VIDEO.value,
                PipelineNode.CONVERT_PROMPT.value: PipelineNode.CONVERT_PROMPT.value,
            },
        )

        # 错误处理后的分支（直接返回节点名称）
        orchestrator.add_conditional_edge(
            PipelineNode.ERROR_HANDLER.value,
            self._wrap_decision(
                PipelineNode.ERROR_HANDLER.value,
                self.decision_funcs.decide_next_after_error,
            ),
            {},
        )

        # 人工干预后的分支
        orchestrator.add_conditional_edge(
            PipelineNode.HUMAN_INTERVENTION.value,
            self._wrap_decision(
                PipelineNode.HUMAN_INTERVENTION.value,
                self.decision_funcs.decide_after_human,
            ),
            {
                PipelineState.SUCCESS: PipelineNode.GENERATE_OUTPUT.value,
                PipelineState.VALID: PipelineNode.GENERATE_OUTPUT.value,
                PipelineState.NEEDS_RETRY: PipelineNode.PARSE_SCRIPT.value,
                PipelineState.NEEDS_REPAIR: PipelineNode.CONVERT_PROMPT.value,
                PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
                PipelineState.NEEDS_ASSET_EDIT: PipelineNode.GENERATE_ASSETS.value,
                PipelineState.ABORT: END,
                PipelineState.FAILED: PipelineNode.ERROR_HANDLER.value,
                # 忠实度人工批准后回到质量审计，重新执行有界修复/复审
                PipelineNode.AUDIT_QUALITY.value: PipelineNode.AUDIT_QUALITY.value,
                # 质量审查转人工放行后先补跑连续性检查，再生成输出
                PipelineNode.CONTINUITY_CHECK.value: PipelineNode.CONTINUITY_CHECK.value,
            },
        )

        # 结果生成后结束
        orchestrator.add_edge(PipelineNode.GENERATE_OUTPUT.value, END)

        # 构建工作流图
        orchestrator.build(state_schema=WorkflowState)

        # 验证工作流
        orchestrator.validate()

        # 编译工作流（添加记忆器）
        saver = self.checkpointer.get_saver()
        graph = orchestrator.graph
        if graph is None:
            raise RuntimeError("工作流图尚未构建")
        compiled_graph = graph.compile(checkpointer=saver)
        debug("工作流构建完成")

        return compiled_graph

    async def run_process(
        self,
        raw_script: str,
        config: ShotConfig,
        asset_manifest: dict[str, Any] | None = None,
    ) -> dict:
        """在任务级 LLM 缓存与 token 预算上下文中执行完整工作流。"""
        max_tokens = getattr(config, "llm_task_max_tokens", None)
        with use_llm_cache(self._cache), use_llm_budget(max_tokens):
            result = await self._run_process(
                raw_script, config, asset_manifest=asset_manifest
            )
            try:
                summary = get_llm_budget_summary()
                stats = result.get("processing_stats")
                if isinstance(stats, dict):
                    stats["llm_budget"] = summary
                result["llm_budget"] = summary
            except Exception:
                pass
            return result

    async def _run_process(
        self,
        raw_script: str,
        config: ShotConfig,
        asset_manifest: dict[str, Any] | None = None,
    ) -> dict:
        """执行完整的工作流

        Args:
            raw_script: 原始剧本
            config: 运行时配置
            asset_manifest: 可选的下游资产回填清单（asset_id -> asset_ref）
        """
        process_started_at = time.time()
        # 恢复执行时同样以任务配置为准，避免沿用其他请求残留的语言
        if config.language:
            set_language(config.language)
        else:
            reset_language()
        self.workflow_logger.log_workflow_start(
            {"task_id": self.task_id, "script_id": self.script_id}
        )

        # 计算全局循环限制：所有节点最大循环次数之和
        total_node_max_loops = config.max_total_loops
        default_global_max_loops = total_node_max_loops * 2  # 2倍安全系数

        # 使用新的状态结构（组合方式）
        initial_state = WorkflowState(
            input=InputState(
                raw_script=raw_script,
                user_config=config,
                task_id=self.task_id,
                script_id=self.script_id,
                asset_manifest=asset_manifest,
            ),
            config=ConfigState(
                max_shot_duration=config.max_shot_duration,
                min_shot_duration=config.min_shot_duration,
                max_fragment_duration=config.max_fragment_duration,
                min_fragment_duration=config.min_fragment_duration,
                max_prompt_length=config.max_prompt_length,
                min_prompt_length=config.min_prompt_length,
            ),
        )

        # 设置执行状态
        initial_state.execution.current_stage = AgentStage.INIT
        # initial_state.execution.current_node = PipelineNode.PARSE_SCRIPT
        initial_state.execution.workflow_start_time = time.time()

        # 全局循环限制
        initial_state.execution.global_max_loops = getattr(
            config, "global_max_loops", default_global_max_loops
        )
        initial_state.execution.global_loop_exceeded = config.global_loop_exceeded
        initial_state.execution.loop_warning_issued = config.loop_warning_issued

        # 同一任务使用稳定的 thread_id，避免每次运行写入全新时间线
        workflow_config = self.checkpointer.get_config()
        resume = self._has_resumable_state(workflow_config)
        if resume:
            info(f"检测到未完成的检查点，任务 {self.task_id} 将从最近快照继续执行")

        try:
            await apply_before_workflow(
                self.plugin_registry,
                initial_state,
                self.workflow,
                workflow_config,
                resume,
            )

            # 执行工作流
            debug(f"调用 workflow invoke()，任务ID: {self.task_id}")

            final_result = await self._enhanced_workflow_execution(
                initial_state, workflow_config, resume
            )

            # 处理返回结果
            success = final_result.get("success", False)
            data = final_result.get("data")
            info(
                f"工作流执行完成，结果: success={success}, has_data={data is not None}"
            )

            # 如果需要，可以添加额外的验证
            if success and data:
                self._validate_final_output(data)

            self._log_workflow_metrics(final_result)
            self.workflow_logger.log_workflow_end(
                bool(success),
                time.time()
                - self._resolve_started_at(final_result, process_started_at),
            )

            return final_result

        except HumanApprovalRequired:
            # 人工审批暂停：保留当前检查点，交由任务层进入等待状态
            raise
        except LLMBudgetExceeded:
            # 预算耗尽必须让任务失败，不能静默降级继续消耗 token
            raise
        except Exception as e:
            error(f"执行工作流时出错: {e!s}")
            self.workflow_logger.log_workflow_end(
                False,
                time.time() - process_started_at,
                result={"error": str(e)},
            )
            import traceback

            traceback.print_exc()

            return {
                "success": False,
                "error": str(e),
                "data": None,
                "processing_stats": {
                    "error": "workflow_exception",
                    "exception_type": type(e).__name__,
                },
                "task_id": self.task_id,
                "workflow_status": "exception",
            }

        finally:
            # 任务收尾时按配置清理旧检查点文件（跳过仍在使用的实例）
            await self._cleanup_checkpoints(config)

    def _has_resumable_state(self, workflow_config: dict[str, Any]) -> bool:
        """判断当前任务是否存在可续跑的检查点（最近快照仍有未执行的 next 节点）"""
        try:
            snapshot = self.workflow.get_state(workflow_config)
        except Exception as e:
            debug(f"读取检查点状态失败: {e}")
            return False

        return bool(getattr(snapshot, "next", None))

    async def _cleanup_checkpoints(self, config: ShotConfig) -> None:
        """清理超出保留数量的旧检查点文件"""
        try:
            keep_count = getattr(config, "max_checkpoints_per_script", 10)
            await asyncio.to_thread(
                self.checkpointer.cleanup_old_checkpoints, keep_count
            )
        except Exception as e:
            warning(f"清理旧检查点失败: {e}")

    def close(self) -> None:
        """释放管线持有的检查点连接（缓存淘汰或服务关闭时调用）"""
        try:
            self._checkpoint_store.release(self.script_id, self.task_id)
        except Exception as e:
            warning(f"关闭检查点失败: {e}")

    def _get_completed_stages(self, state: Any) -> dict[str, Any]:
        """获取已完成的阶段列表和统计信息（支持字典和对象输入）"""
        try:
            if isinstance(state, dict):
                state_dict = state
            elif hasattr(state, "model_dump"):
                state_dict = state.model_dump()
            elif hasattr(state, "dict"):
                state_dict = state.dict()
            elif hasattr(state, "__dict__"):
                state_dict = state.__dict__
            else:
                return {
                    "error": "unknown_state_type",
                    "completed_stages": [],
                    "stage_count": 0,
                }

            # 新状态结构：各数据分别位于 domain / execution / output / errors 子状态
            domain = to_dict(state_dict.get("domain"))
            execution = to_dict(state_dict.get("execution"))
            output = to_dict(state_dict.get("output"))
            errors = to_dict(state_dict.get("errors"))

            stages = []
            plan_data = _film_plan_data(_get_canonical_film_plan(state_dict))

            if plan_data is not None:
                extensions = plan_data.get("extensions") or {}
                if extensions.get(PARSER_NAMESPACE) or plan_data.get("scenes"):
                    stages.append("PARSER")
                if extensions.get(SEGMENTER_NAMESPACE) or plan_data.get("shots"):
                    stages.append("SEGMENTER")
                if extensions.get(SPLITTER_NAMESPACE) or plan_data.get("fragments"):
                    stages.append("SPLITTER")
                if extensions.get(PROMPT_NAMESPACE) or plan_data.get("prompts"):
                    stages.append("CONVERTER")
                if extensions.get(QUALITY_NAMESPACE):
                    stages.append("AUDITOR")
                continuity = plan_data.get("continuity") or {}
                if continuity.get("issues") or domain.get("continuity_passed"):
                    stages.append("CONTINUITY")
            else:
                if domain.get("parsed_script"):
                    stages.append("PARSER")
                if domain.get("shot_sequence"):
                    stages.append("SEGMENTER")
                if domain.get("fragment_sequence"):
                    stages.append("SPLITTER")
                if domain.get("instructions"):
                    stages.append("CONVERTER")
                if domain.get("audit_report"):
                    stages.append("AUDITOR")
                if domain.get("continuity_issues") is not None:
                    stages.append("CONTINUITY")

            current_node = execution.get("current_node")
            current_stage = execution.get("current_stage")

            if hasattr(current_node, "value"):
                current_node = current_node.value
            if hasattr(current_stage, "value"):
                current_stage = current_stage.value

            stats = {
                "completed_stages": stages,
                "stage_count": len(stages),
                "has_final_output": output.get("final_output") is not None,
                "current_node": current_node,
                "current_stage": current_stage,
                "global_loops": execution.get("global_current_loops", 0),
                "global_max_loops": execution.get("global_max_loops", 0),
                "error_count": len(errors.get("error_messages") or []),
            }

            quality_report = (plan_data or {}).get("quality_report") or {}
            quality_details = (plan_data or {}).get("extensions", {}).get(
                QUALITY_NAMESPACE
            ) or {}
            quality_stats = quality_details.get("stats") or {}
            last_audit_result = to_dict(domain.get("last_audit_result"))
            has_canonical_audit = bool(
                quality_details
                or quality_report.get("findings")
                or domain.get("audit_executed")
            )
            if has_canonical_audit:
                audit_status = quality_details.get("status") or quality_report.get(
                    "verdict"
                )
                stats["audit"] = {
                    "score": quality_report.get("overall_score", 0),
                    "status": getattr(audit_status, "value", audit_status),
                    "passed_checks": quality_stats.get("passed_checks", 0),
                    "total_checks": quality_stats.get("total_checks", 0),
                }
            elif last_audit_result:
                stats["audit"] = {
                    "score": last_audit_result.get("score", 0),
                    "status": last_audit_result.get("status"),
                    "passed_checks": last_audit_result.get("passed_checks", 0),
                    "total_checks": last_audit_result.get("total_checks", 0),
                }

            node_current_loops = execution.get("node_current_loops", {}) or {}
            if node_current_loops:
                loops_summary = {}
                for node, count in node_current_loops.items():
                    if hasattr(node, "value"):
                        loops_summary[node.value] = count
                    else:
                        loops_summary[str(node)] = count
                stats["node_loops"] = loops_summary

            return stats

        except Exception as e:
            error(f"获取完成阶段时出错: {e!s}")
            return {
                "error": f"无法获取阶段信息: {e!s}",
                "completed_stages": [],
                "stage_count": 0,
            }

    def _validate_fixed_result(self, result: dict[str, Any]) -> bool:
        """验证修复后的结果"""
        try:
            if not result.get("success", False):
                warning("结果标记为不成功")
                return False

            data = result.get("data", {})
            if not isinstance(data, dict):
                warning(f"data字段不是字典: {type(data)}")
                return False

            instructions = data.get("instructions")
            if not instructions:
                instructions = _get_canonical_view(data, "instructions")
            if not instructions:
                warning("结果中没有 instructions")
                return False

            # 处理instructions可能是字典或对象的情况
            if isinstance(instructions, dict):
                fragments = instructions.get("fragments", [])
                metadata = instructions.get("metadata", {})
            else:
                fragments = getattr(instructions, "fragments", [])
                metadata = getattr(instructions, "metadata", {})

            if not isinstance(fragments, list):
                warning(f"fragments不是列表: {type(fragments)}")
                return False

            if len(fragments) == 0:
                warning("fragments列表为空")
                return False

            if metadata.get("fixed_by_output_fixer"):
                debug("结果已被修复器修复")

            # 处理片段可能是字典或对象的情况
            fragment_ids = []
            for f in fragments:
                if isinstance(f, dict):
                    fragment_ids.append(f.get("fragment_id", f.get("id", "")))
                else:
                    fragment_ids.append(getattr(f, "fragment_id", getattr(f, "id", "")))

            unique_ids = set(fragment_ids)
            if len(fragment_ids) != len(unique_ids):
                warning(
                    f"片段ID不唯一: {len(fragment_ids)}个片段, {len(unique_ids)}个唯一ID"
                )

            # 处理片段可能是字典或对象的情况
            fragments_with_prompts = []
            fragments_with_audio_prompts = []
            for f in fragments:
                if isinstance(f, dict):
                    if f.get("prompt"):
                        fragments_with_prompts.append(f)
                    if f.get("audio"):
                        fragments_with_audio_prompts.append(f)
                else:
                    if getattr(f, "prompt", None):
                        fragments_with_prompts.append(f)
                    if getattr(f, "audio", None):
                        fragments_with_audio_prompts.append(f)

            if len(fragments_with_prompts) < len(fragments) * 0.8:
                warning(
                    f"片段中提示词缺失较多: {len(fragments_with_prompts)}/{len(fragments)}个片段有提示词"
                )

            if len(fragments_with_audio_prompts) < len(fragments) * 0.5:
                warning(
                    f"片段中音频提示词缺失较多: {len(fragments_with_audio_prompts)}/{len(fragments)}个片段有音频提示词"
                )

            info(f"工作流输出修复验证通过: {len(fragments)}个片段")
            return True

        except Exception as e:
            error(f"验证结果时出错: {e!s}")
            print_log_exception()
            return False

    def _validate_final_output(self, data: dict[str, Any]) -> None:
        """验证最终输出"""
        try:
            if not isinstance(data, dict):
                return

            fragment_sequence = data.get("fragment_sequence")
            plan_data = _film_plan_data(data.get("film_plan"))
            if plan_data is not None:
                fragments = plan_data.get("fragments") or []
                shot_count = len(plan_data.get("shots") or [])
            elif fragment_sequence:
                fragments = fragment_sequence.get("fragments", [])
                shot_count = fragment_sequence.get("source_info", {}).get(
                    "shot_count", 0
                )
            else:
                return

            info(f"最终输出验证: {shot_count}个镜头 -> {len(fragments)}个片段")

            if len(fragments) == shot_count and shot_count > 0:
                info(f"片段数({len(fragments)})等于镜头数({shot_count})，没有分割记录")
        except Exception as e:
            error(f"验证最终输出时出错: {e!s}")

    @staticmethod
    def _resolve_started_at(result: dict[str, Any], fallback: float) -> float:
        """解析工作流真实开始时间

        人工审批恢复执行时会新建处理流程，直接用本次进程的开始时间会把
        ``workflow_end`` 的 duration 压缩成最后一次 resume 的耗时；检查点里
        保留了原始 ``workflow_start_time``，优先使用它。

        Args:
            result: 工作流结果，可能带 ``workflow_started_at``
            fallback: 本次执行开始时间

        Returns:
            float: 用于计算耗时的开始时间
        """
        started_at = result.get("workflow_started_at")
        if isinstance(started_at, (int, float)) and 0 < started_at <= fallback:
            return float(started_at)
        return fallback

    def _log_workflow_metrics(self, result: dict[str, Any]) -> None:
        """导出结果级指标：审计得分与状态。

        节点耗时由 ``_wrap_node`` 记录，重试由决策层记录；这里只补充
        只能在工作流结束时获得的审计结果。
        """
        stats = result.get("processing_stats") or {}
        audit = stats.get("audit") or {}
        if not isinstance(audit, dict) or not audit:
            return

        score = audit.get("score")
        value = float(score) if isinstance(score, (int, float)) else 0.0
        labels = {"status": str(audit.get("status") or "")}
        self.workflow_logger.log_metric(
            "audit_score",
            value,
            unit="score",
            labels=labels,
        )

    def _convert_raw_state_to_result(
        self, raw_state: Any, initial_state: WorkflowState
    ) -> dict[str, Any]:
        """将原始状态转换为结果格式"""
        try:
            if isinstance(raw_state, dict):
                state_dict = raw_state
            elif hasattr(raw_state, "model_dump"):
                state_dict = raw_state.model_dump()
            elif hasattr(raw_state, "dict"):
                state_dict = raw_state.dict()
            elif hasattr(raw_state, "__dict__"):
                state_dict = raw_state.__dict__
            else:
                return {"success": False, "error": "无法解析状态"}

            # 从新状态结构中提取信息（处理嵌套对象）
            output = to_dict(state_dict.get("output"))
            execution = to_dict(state_dict.get("execution"))
            errors = to_dict(state_dict.get("errors"))
            input_data = to_dict(state_dict.get("input"))

            success = False
            workflow_completed = is_workflow_completed(output, execution)
            data = output.get("final_output")
            film_plan = _get_canonical_film_plan(state_dict)
            instructions = _get_domain_value(state_dict, "instructions")
            if isinstance(data, dict):
                data = dict(data)
                if film_plan is not None:
                    data["film_plan"] = film_plan
                if instructions is not None:
                    data["instructions"] = instructions
            if not workflow_completed:
                data = None

            if data is not None and workflow_completed:
                success = True
            elif workflow_completed:
                current_stage = execution.get("current_stage")
                current_node = execution.get("current_node")

                # 兼容枚举/字符串：AgentStage.END 的值为 "completed"
                stage_value = getattr(current_stage, "value", current_stage)
                node_value = getattr(current_node, "value", current_node)

                if (
                    stage_value in ("END", "end", "completed")
                    or node_value == "generate_output"
                ):
                    success = True
                    data = {
                        "task_id": input_data.get(
                            "task_id", initial_state.input.task_id
                        ),
                        "instructions": instructions,
                        "fragment_sequence": _get_domain_value(
                            state_dict, "fragment_sequence"
                        ),
                        "audit_report": _get_domain_value(state_dict, "audit_report"),
                        "status": "completed",
                    }
                    if film_plan is not None:
                        data["film_plan"] = film_plan

            processing_stats = self._get_completed_stages(state_dict)

            return {
                "success": success,
                "data": data,
                "errors": errors.get("error_messages", []),
                "processing_stats": processing_stats,
                "task_id": initial_state.input.task_id,
                "workflow_status": "completed" if success else "failed",
                "workflow_started_at": execution.get("workflow_start_time"),
            }

        except Exception as e:
            error(f"转换原始状态时出错: {e!s}")
            return {
                "success": False,
                "error": str(e),
                "task_id": initial_state.input.task_id,
            }

    def _validate_and_fix_fragment_stats(self, data: dict[str, Any]) -> dict[str, Any]:
        """验证并修复片段统计"""
        try:
            film_plan = data.get("film_plan")
            if film_plan is not None:
                fixed_plan = fix_canonical_fragment_stats(film_plan)
                data["film_plan"] = fixed_plan
                plan_data = _film_plan_data(fixed_plan) or {}
                splitter = (plan_data.get("extensions") or {}).get(
                    SPLITTER_NAMESPACE
                ) or {}
                split_stats = splitter.get("stats") or {}
                fragment_sequence = data.get("fragment_sequence")
                corrected_stats = {
                    key: split_stats[key]
                    for key in ("fragments_split", "split_ratio")
                    if key in split_stats
                }
                if isinstance(fragment_sequence, dict):
                    fragment_sequence.setdefault("stats", {}).update(corrected_stats)
                elif hasattr(fragment_sequence, "stats"):
                    fragment_sequence.stats.update(corrected_stats)
                return data

            fragment_sequence = data.get("fragment_sequence", {})
            if not fragment_sequence:
                return data

            fragments = fragment_sequence.get("fragments", [])
            source_info = fragment_sequence.get("source_info", {})
            shot_count = source_info.get("shot_count", 0)

            # 检查统计是否正确
            current_stats = fragment_sequence.get("stats", {})

            # 统一提取片段 metadata（兼容字典与对象两种形态）
            split_shots = set()
            has_split_metadata = False
            for f in fragments:
                metadata = (
                    f.get("metadata")
                    if isinstance(f, dict)
                    else getattr(f, "metadata", None)
                )
                if not isinstance(metadata, dict):
                    continue

                if "is_split" in metadata:
                    has_split_metadata = True

                if metadata.get("is_split", False):
                    original_shot = metadata.get("original_shot")
                    if original_shot:
                        split_shots.add(original_shot)

            # 仅在片段确实带有分割标记时校正统计，避免把正确统计误清零
            if has_split_metadata and shot_count > 0:
                actual_split_count = len(split_shots)
                if current_stats.get("fragments_split", 0) != actual_split_count:
                    previous_count = current_stats.get("fragments_split", 0)
                    current_stats["fragments_split"] = actual_split_count
                    current_stats["split_ratio"] = round(
                        actual_split_count / shot_count, 2
                    )

                    fragment_sequence["stats"] = current_stats
                    data["fragment_sequence"] = fragment_sequence

                    warning(
                        f"修复统计: fragments_split从{previous_count}改为{actual_split_count}"
                    )

            return data

        except Exception as e:
            error(f"验证片段统计时出错: {e!s}")
            return data

    async def _enhanced_workflow_execution(
        self,
        initial_state: WorkflowState,
        workflow_config: dict[str, Any] | None = None,
        resume: bool = False,
    ) -> dict[str, Any]:
        """增强的工作流执行方法（添加统计修复）"""
        debug("开始增强的工作流执行...")

        # 超时解析：输入级显式覆盖 > 用户配置 > 默认值
        timeout = resolve_workflow_timeout(initial_state)
        debug(f"工作流超时设置: {timeout}秒")

        try:
            # 添加超时时间检测
            final_result = await asyncio.wait_for(
                self.output_fixer.enhanced_workflow_invoke(
                    self.workflow,
                    initial_state,
                    config=workflow_config,
                    resume=resume,
                ),
                timeout=timeout,
            )

            # 添加统计修复
            if final_result.get("success", False) and final_result.get("data"):
                final_result["data"] = self._validate_and_fix_fragment_stats(
                    final_result["data"]
                )

            if not self._validate_fixed_result(final_result):
                warning("工作流输出修复验证有问题，但继续返回结果")

            parsed_result = self.output_fixer.parse_result_to_dict(final_result)
            return parsed_result if parsed_result is not None else final_result

        except asyncio.TimeoutError:
            error(f"工作流执行超时: {timeout}秒")
            return {
                "success": False,
                "error": f"工作流执行超时 ({timeout}秒)",
                "data": None,
                "processing_stats": {"error": "timeout", "timeout_seconds": timeout},
                "task_id": initial_state.input.task_id,
                "workflow_status": "timeout",
            }
        except HumanApprovalRequired:
            # 人工审批暂停：不能回退到原始同步调用，否则会丢失等待语义
            raise
        except LLMBudgetExceeded:
            # 预算耗尽不能触发原始 invoke 回退重跑
            raise
        except Exception as e:
            error(f"增强工作流执行失败: {e!s}")

            warning("尝试原始workflow调用作为回退...")
            try:
                # 同步 SqliteSaver 不支持 ainvoke，放到线程池执行
                raw_input = None if resume else initial_state
                raw_state = await asyncio.to_thread(
                    self.workflow.invoke, raw_input, workflow_config
                )

                result = self._convert_raw_state_to_result(raw_state, initial_state)
                # 修复回退结果中的统计
                if result.get("success", False) and result.get("data"):
                    result["data"] = self._validate_and_fix_fragment_stats(
                        result["data"]
                    )
                return result

            except Exception as e2:
                error(f"原始调用也失败: {e2!s}")
                raise e

    def health_check(self) -> dict[str, Any]:
        """检查工作流健康状态"""
        return {
            "status": "healthy",
            "agents": {
                "script_parser": self.script_parser is not None,
                "shot_segmenter": self.shot_segmenter is not None,
                "video_splitter": self.video_splitter is not None,
                "prompt_converter": self.prompt_converter is not None,
                "quality_auditor": self.quality_auditor is not None,
            },
            "workflow_built": self.workflow is not None,
            "memory_available": self.checkpointer is not None,
        }
