"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_nodes.py
@Description: LangGraph工作流节点实现，包含所有工作流执行功能
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/10 - 2025/11
"""

import time
import traceback
from datetime import datetime
from typing import Any

from penshot.agents.base.repair_outcome import (
    REPAIR_STATUS_MANUAL,
    REPAIR_STATUS_NO_ACTION,
    REPAIR_STATUS_PARTIAL,
    REPAIR_STATUS_REPAIRED,
    manual_fix_entry,
)
from penshot.agents.common.tools.result_storage_tool import create_result_storage
from penshot.agents.quality_validator.continuity.anchor_recall import (
    build_fragment_anchor_query,
    build_issue_anchor_query,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssue,
    ContinuityIssueType,
)
from penshot.agents.quality_validator.continuity.continuity_repair_generator import (
    ContinuityRepairGenerator,
)
from penshot.agents.quality_validator.continuity.continuity_report import (
    MAX_REPORT_ROUNDS,
    build_repair_entries,
    build_round_record,
)
from penshot.agents.quality_validator.continuity.contract_repair import (
    build_contract_repair_params,
    group_violations_by_stage,
    merge_repair_params,
    merge_violations,
    resolve_script_character_violations,
)
from penshot.agents.quality_validator.continuity.contract_validator import (
    validate_fragment_sequence,
    validate_shot_sequence,
)
from penshot.agents.quality_validator.continuity.prompt_style_guardian import (
    PromptStyleGuardian,
)
from penshot.agents.quality_validator.quality_auditor_models import (
    AuditStatus,
    QualityAuditReport,
    QualityRepairParams,
    SeverityLevel,
)
from penshot.agents.shot_planner.shot_segmenter_models import ShotSequence
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.config import get_settings
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.tasks import TaskStatus
from penshot.core.validation import require_valid_film_plan
from penshot.engine.community.retrieval.ingestion_policy import (
    REASON_BELOW_THRESHOLD,
    decide_ingestion,
)
from penshot.engine.community.retrieval.memory.memory_manager import MemoryManager
from penshot.engine.community.retrieval.memory.memory_models import (
    MemoryConfig,
    MemoryLevel,
)
from penshot.engine.community.retrieval.prompt_template_manager import (
    PromptTemplateManager,
)
from penshot.engine.community.retrieval.recall_status import build_anchor_recall
from penshot.engine.community.workflow.human_decision_intervention import (
    HumanIntervention,
)
from penshot.engine.community.workflow.workflow_error_handler import (
    ErrorHandlerMiddleware,
    WorkflowErrorHandler,
)
from penshot.engine.community.workflow.workflow_memory import (
    WorkflowMemory,
    unwrap_stage_stats,
)
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode
from penshot.engine.community.workflow.workflow_output import WorkflowOutputWriter
from penshot.engine.community.workflow.workflow_plugin_host import apply_after_workflow
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.ports.human import HumanDecisionPort, normalize_human_response
from penshot.engine.ports.knowledge import (
    EmptyKnowledge,
    KnowledgePort,
    script_namespace,
)
from penshot.logger import debug, error, info, warning
from penshot.plugins import PluginError, PluginRegistry
from penshot.providers.assets import (
    AssetGeneratorAgent,
    backfill_outfits,
    backfill_usage,
)
from penshot.providers.model_adapter import (
    apply_image_to_video_routing,
    collect_plan_scene_violations,
    resolve_model_name,
)
from penshot.providers.model_adapter.default_adapter import DefaultModelAdapter
from penshot.providers.model_adapter.model_router import build_route_plan
from penshot.providers.model_adapter.quality_gate import (
    apply_asset_attention_constraints,
    apply_quality_gate,
)
from penshot.utils.log_utils import print_log_exception


class WorkflowNodes:
    """
    工作流节点集合，封装所有工作流执行功能

    职责：
    - 剧本解析节点：将原始剧本解析为结构化元素序列
    - 镜头拆分节点：将结构化剧本拆分为视觉镜头
    - 视频分割节点：将镜头按限制切分为AI可处理的片段
    - 提示词转换节点：为每个片段生成AI视频生成提示词
    - 质量审查节点：合并基本规则审查和LLM深度审查
    - 连续性检查节点：检查所有阶段的连续性
    - 错误处理节点：处理工作流中的错误和异常
    - 结果生成节点：组装最终输出结果
    - 人工干预节点：暂停流程等待人工输入
    - 循环检查节点：检查节点循环次数并记录状态
    """

    # 允许部分初始化场景（测试/恢复）在未调用 __init__ 时安全读取
    model_adapter: Any = None

    # 可由审计修复回路重算问题的产物阶段
    _STAGE_REPAIR_NODES = frozenset(
        {
            PipelineNode.PARSE_SCRIPT,
            PipelineNode.SEGMENT_SHOT,
            PipelineNode.SPLIT_VIDEO,
            PipelineNode.CONVERT_PROMPT,
        }
    )

    def __init__(
        self,
        script_id,
        script_parser,
        shot_segmenter,
        video_splitter,
        prompt_converter,
        quality_auditor,
        llm,
        progress_sink,
        plugin_registry: PluginRegistry | None = None,
        memory_port: Any = None,
        knowledge_port: KnowledgePort | None = None,
        model_adapter_port: Any = None,
        human_decision_port: HumanDecisionPort | None = None,
        workflow_logger: Any = None,
        community_engine: Any = None,
    ):
        """
        初始化工作流节点集合

        Args:
            script_id: 脚本ID
            script_parser: 剧本解析器实例
            shot_segmenter: 分镜生成器实例
            video_splitter: 视频分割器实例
            prompt_converter: 提示词转换器实例
            quality_auditor: 质量审查实例
            llm: 语言模型实例
            progress_sink: 任务进度接收器（由 NeoTask 适配器提供）
        """
        self.script_id = script_id
        self.llm = llm
        self.progress_sink = progress_sink
        self.plugin_registry = plugin_registry
        self.workflow_logger = workflow_logger

        # 初始化记忆实例：显式注入 > 插件 memory 端口 > 社区短期工作记忆
        self._memory = self._resolve_memory(memory_port, plugin_registry)
        if hasattr(self._memory, "set_script"):
            self._memory.set_script(self.script_id)

        # 初始化知识实例：显式注入 > 插件 knowledge 端口 > 空实现
        self.knowledge = self._resolve_knowledge(knowledge_port, plugin_registry)

        # 初始化模型适配器：显式注入 > 插件 model_adapter 端口 > 社区默认
        self.model_adapter = self._resolve_model_adapter(
            model_adapter_port, plugin_registry
        )

        # 初始化提示词模板管理器（召回参数统一取自配置，0.4.4 实测校准）
        runtime_settings = get_settings()
        prompt_template_config = runtime_settings.prompt_templates
        self.knowledge_manager = PromptTemplateManager(
            embedding_model=None,
            script_id=self.script_id,
            storage_dir=runtime_settings.get_data_paths().get("data_knowledge"),
            memory_manager=self._memory,
            min_similarity_score=prompt_template_config.min_similarity_score,
            top_k=prompt_template_config.top_k,
        )

        # 初始化工作流记忆管理器（统一记忆访问入口）：内部封装了三层记忆存储（短期、中期、长期）
        self.workflow_memory = WorkflowMemory(
            script_id, self._memory, self.knowledge_manager
        )

        # 初始化各智能体
        self.script_parser = script_parser
        self.shot_segmenter = shot_segmenter
        self.video_splitter = video_splitter
        self.prompt_converter = prompt_converter
        self.quality_auditor = quality_auditor

        # 初始化人工干预节点
        # 显式注入的端口用于暂停/恢复协议；未注入时保持控制台同步交互
        self.human_decision_port = human_decision_port
        self.human_intervention = HumanIntervention(timeout_seconds=180)
        self.storage = create_result_storage()

        # 初始化连续性、风格与资产组件：优先经 CommunityEngine 应用 stage_factory
        if community_engine is None:
            self.generator = ContinuityRepairGenerator()
            self.checker = ContinuityGuardianChecker()
            # 风格守护：知识库缺少风格召回能力时自动回退到契约锚点/默认风格
            self.style_guardian = PromptStyleGuardian(self.knowledge_manager)
            # M0.4.2：默认只产出声明式计划，不调用生图接口
            self.asset_generator = AssetGeneratorAgent()
        else:
            self.generator = community_engine.create_continuity_repair_generator()
            self.checker = community_engine.create_continuity_checker()
            self.style_guardian = community_engine.create_style_guardian(
                self.knowledge_manager
            )
            self.asset_generator = community_engine.create_asset_generator()

        # 初始化输出写入器
        self.output_writer = WorkflowOutputWriter(self.storage, self._memory)

        # 初始化统一错误处理器
        self.error_handler = WorkflowErrorHandler()
        self.error_middleware = ErrorHandlerMiddleware(self.error_handler)

        # 警告标记
        self._enhanced_warning_issued = False
        self._quality_warning_issued = False

    def _resolve_memory(
        self, memory_port: Any, plugin_registry: PluginRegistry | None
    ) -> Any:
        """解析记忆实例：显式注入 > 插件 memory 端口 > 社区短期工作上下文。"""
        if memory_port is not None:
            return memory_port
        if plugin_registry is not None:
            try:
                port = plugin_registry.resolve_port("memory")
                if port is not None:
                    return port
            except Exception as e:
                warning(f"解析 memory 端口失败，回退社区短期记忆: {e}")
        return MemoryManager(
            llm=self.llm,
            script_id=self.script_id,
            config=MemoryConfig(short_term_size=20, short_term_ttl=3600),
        )

    def _resolve_knowledge(
        self,
        knowledge_port: KnowledgePort | None,
        plugin_registry: PluginRegistry | None,
    ) -> KnowledgePort:
        """解析知识实例：显式注入 > 插件 knowledge 端口 > 空实现。"""
        if knowledge_port is not None:
            return knowledge_port
        if plugin_registry is not None:
            try:
                port = plugin_registry.resolve_port("knowledge")
                if port is not None:
                    return port
            except Exception as e:
                warning(f"解析 knowledge 端口失败，回退空知识实现: {e}")
        return EmptyKnowledge()

    def _resolve_model_adapter(
        self, model_adapter_port: Any, plugin_registry: PluginRegistry | None
    ) -> Any:
        """解析模型适配器：显式注入 > 插件 model_adapter 端口 > 默认实现。"""
        if model_adapter_port is not None:
            return model_adapter_port
        if plugin_registry is not None:
            try:
                port = plugin_registry.resolve_port("model_adapter")
                if port is not None:
                    return port
            except Exception as e:
                warning(f"解析 model_adapter 端口失败，回退社区默认适配器: {e}")
        return DefaultModelAdapter()

    def _adapt_instructions(
        self, instructions: Any, target_model: str | None
    ) -> list[Any]:
        """通过模型适配器端口把全部 Prompt 片段转换为目标模型提示词包。"""
        model_name = resolve_model_name(target_model)
        adapter = self.model_adapter or DefaultModelAdapter()
        return [
            adapter.adapt_prompt(
                fragment,
                model_name=model_name,
                shot_type=str(getattr(fragment, "shot_type", "")),
            )
            for fragment in instructions.fragments
        ]

    def _store_knowledge(
        self, items: list[dict[str, object]], *, namespace: str
    ) -> None:
        """安全写入 KnowledgePort；失败不阻断主流程。"""
        if not items:
            return
        try:
            self.knowledge.store(items, namespace=namespace)
        except Exception as e:
            warning(f"知识写入失败（{namespace}）: {e}")

    def _store_characters(self, parsed_script: Any) -> None:
        """把角色档案写入知识端口，与 Native 路径保持一致。"""
        self._store_knowledge(
            [
                {
                    "document_id": (
                        f"{self.script_id}_char_{getattr(c, 'character_id', i)}"
                    ),
                    "text": str(getattr(c, "name", "")),
                    "metadata": {
                        "kind": "character",
                        "script_id": self.script_id,
                        "role": str(getattr(c, "role_type", "")),
                        "desc": str(getattr(c, "description", ""))[:500],
                    },
                }
                for i, c in enumerate(getattr(parsed_script, "characters", []) or [])
            ],
            namespace=script_namespace(self.script_id, "characters"),
        )

    def _store_prompt_fragments(self, instructions: Any) -> None:
        """把生成的高质量 Prompt 片段写入知识端口。"""
        self._store_knowledge(
            [
                {
                    "document_id": (
                        f"{self.script_id}_prompt_{getattr(f, 'fragment_id', i)}"
                    ),
                    "text": str(getattr(f, "prompt", ""))[:2000],
                    "metadata": {
                        "kind": "prompt_fragment",
                        "script_id": self.script_id,
                        "shot_type": str(getattr(f, "shot_type", "")),
                        "duration": getattr(f, "duration", 0),
                    },
                }
                for i, f in enumerate(getattr(instructions, "fragments", []) or [])
                if getattr(f, "prompt", None)
            ],
            namespace=script_namespace(self.script_id, "prompt_fragments"),
        )

    # ======================== 剧本解析节点 ========================

    def parse_script_node(self, state: WorkflowState) -> WorkflowState:
        """
        剧本解析节点（增强版）

        功能：将原始剧本解析为结构化元素序列，支持修复参数

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        try:
            # 更新状态：开始解析
            self._update_task_status(state.input.task_id, TaskStatus.RUNNING)
            self._update_task_progress(state.input.task_id, PlanStage.PARSING_START, 0)

            # 1. 加载历史上下文（使用 workflow_memory）
            recent_strategy = self.workflow_memory.get_memory_dict(
                "parsing_strategy_recent", level=MemoryLevel.SHORT_TERM
            )
            historical_stats = unwrap_stage_stats(
                self.workflow_memory.get_memory_dict(
                    "stats_parse_script", level=MemoryLevel.MEDIUM_TERM
                )
            )
            common_issues = self.workflow_memory.get_memory_list(
                "common_parse_script_patterns",
                level=MemoryLevel.LONG_TERM,
                default=[],
            )

            historical_context = {
                "recent_strategy": recent_strategy,
                "historical_stats": historical_stats,
                "common_issues": common_issues,
            }

            # 只有存在有效内容时才应用历史上下文
            if historical_context and any(
                v is not None for v in historical_context.values()
            ):
                self.script_parser.apply_historical_context(historical_context)

            # 2. 加载修复参数
            repair_params = state.domain.repair_params.get(
                PipelineNode.PARSE_SCRIPT, None
            )
            if repair_params:
                self.script_parser.apply_repair_params(
                    PipelineNode.PARSE_SCRIPT, repair_params
                )

                info(f"剧本解析节点收到修复参数，问题类型: {repair_params.issue_types}")
                if repair_params.suggestions:
                    info(f"修复建议: {repair_params.suggestions}")
            else:
                debug("剧本解析节点执行（无修复参数）")

            # 更新状态：解析中
            self._update_task_progress(
                state.input.task_id, PlanStage.PARSING_SCRIPT, 30
            )

            # 3. 执行解析（同时构建全局一致性契约，供后续阶段消费）
            parsed_script, contract = self.script_parser.process_with_contract(
                state.input.raw_script,
                knowledge_manager=self.knowledge_manager,
                script_id=state.input.script_id,
            )
            if contract:
                state.domain.contract = contract

            debug(
                f"剧本解析完成，场景数: {len(parsed_script.scenes)}，角色数: {len(parsed_script.characters)}"
            )
            debug(f"完整性评分: {parsed_script.stats.get('completeness_score', 0)}")

            # 更新状态：解析完成
            self._update_task_progress(
                state.input.task_id, PlanStage.PARSING_COMPLETE, 100
            )
            self._complete_stage(
                state.input.task_id,
                PlanStage.PARSING_COMPLETE,
                {
                    "scene_count": len(parsed_script.scenes),
                    "character_count": len(parsed_script.characters),
                    "completeness_score": parsed_script.stats.get(
                        "completeness_score", 0
                    ),
                },
            )

            # 4. 保存结果
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                parsed_script,
                "script_parser_result.json",
            )

            # 5. 问题检测（使用 workflow_memory 存储问题列表）
            parse_issues = self.script_parser.detect_issues(
                parsed_script, state.input.raw_script
            )

            # 6. 保存阶段记忆（统一入口；问题列表随 metadata 写入 issues_* 键）
            self.workflow_memory.after_stage_completion(
                stage="parse_script",
                result=parsed_script,
                metadata={
                    "repair_applied": repair_params is not None,
                    "issue_count": len(parse_issues) if parse_issues else 0,
                    "issues": parse_issues or [],
                    "repair_params": repair_params.model_dump()
                    if repair_params
                    else None,
                },
            )

            # 7. 更新状态
            state.domain.parsed_script = parsed_script
            state.execution.current_stage = AgentStage.PARSER
            state.execution.current_node = PipelineNode.PARSE_SCRIPT

            # 与 Native 路径一致：角色档案写入 KnowledgePort
            self._store_characters(parsed_script)

            # 8. 清理临时状态
            self.script_parser.clear_repair_params()
            self.script_parser.clear_historical_context()

        except Exception as e:
            print_log_exception()
            error_msg = f"剧本解析失败: {e!s}"
            error(error_msg)
            state.errors.error = error_msg
            state.errors.error_messages.append(error_msg)
            debug(f"解析异常堆栈: {traceback.format_exc()}")

            state.execution.current_node = PipelineNode.PARSE_SCRIPT
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.errors.error_source = PipelineNode.PARSE_SCRIPT

        return state

    # ======================== 资产锚点生成节点 ========================

    def generate_assets_node(self, state: WorkflowState) -> WorkflowState:
        """
        资产锚点生成节点（M0.4.2）

        功能：基于剧本解析结果与全局一致性契约，产出角色三视图/关键道具/场景锚点的
        声明式资产计划。
        - 默认不调用任何生图接口，仅输出 ``asset_plan`` 供下游按需生成；
        - 输入携带 ``asset_manifest`` 时直接复用下游回填的真实 ``asset_ref``；
        - 显式启用生成执行器时才在本地生成并落盘，失败不阻断主工作流。

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        try:
            parsed_script = state.domain.parsed_script
            if parsed_script is None:
                raise ValueError("资产锚点生成前缺少剧本解析结果")

            # 始终产出声明式资产计划（默认不触发任何外部生成调用）
            plan = self.asset_generator.plan_assets(
                parsed_script,
                state.domain.contract,
                task_id=state.input.task_id,
                script_id=state.input.script_id,
            )
            report = self.asset_generator.generate_assets(
                parsed_script,
                state.domain.contract,
                task_id=state.input.task_id,
                plan=plan,
                manifest=state.input.asset_manifest,
                script_id=state.input.script_id,
                prompt_edits=state.execution.asset_prompt_edits,
            )
            # 人工编辑可能修改了资产提示词，保存最终生效的计划
            state.domain.asset_plan = plan.to_dict()
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                plan,
                "asset_plan.json",
            )
            state.domain.asset_report = report.to_dict()

            # 回填清单优先取本轮产出（输入带入或执行器产出），供后续路由解析
            if report.manifest is not None:
                state.domain.asset_manifest = report.manifest.to_dict()
            elif state.input.asset_manifest:
                state.domain.asset_manifest = state.input.asset_manifest

            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                report,
                "asset_generation_report.json",
            )

            if report.generated > 0:
                self._update_task_status(state.input.task_id, TaskStatus.RUNNING)
            debug(
                f"资产锚点处理完成: 模式={report.mode}, 已生成={report.generated}, "
                f"待生成={report.pending}, 失败={report.failed}, 跳过={report.skipped}"
            )

            state.execution.current_stage = AgentStage.ASSETS
            state.execution.current_node = PipelineNode.GENERATE_ASSETS
        except Exception as e:
            # 资产生成属于增强能力，失败不阻断主流程，仅记录警告
            warning(f"资产锚点生成异常（不影响主流程）: {e}")
            state.domain.asset_report = {
                "enabled": False,
                "mode": "plan",
                "total": 0,
                "generated": 0,
                "failed": 0,
                "pending": 0,
                "errors": [str(e)],
            }
            state.execution.current_stage = AgentStage.ASSETS
            state.execution.current_node = PipelineNode.GENERATE_ASSETS

        return state

    # ======================== 镜头拆分节点 ========================

    def split_shots_node(self, state: WorkflowState) -> WorkflowState:
        """
        镜头拆分节点（增强版）

        功能：将结构化剧本拆分为视觉镜头，支持修复参数

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        try:
            # 更新状态：开始拆分
            self._update_task_progress(state.input.task_id, PlanStage.SEGMENT_START, 0)

            # 1. 加载历史上下文（使用 workflow_memory）
            historical_shot_stats = unwrap_stage_stats(
                self.workflow_memory.get_memory_dict(
                    "stats_segment_shot", level=MemoryLevel.MEDIUM_TERM
                )
            )
            historical_shot_issues = self.workflow_memory.get_memory_list(
                "issues_segment_shot", level=MemoryLevel.SHORT_TERM, default=[]
            )
            common_shot_patterns = self.workflow_memory.get_memory_list(
                "common_segment_shot_patterns",
                level=MemoryLevel.LONG_TERM,
                default=[],
            )

            historical_context = {
                "historical_stats": historical_shot_stats,
                "historical_issues": historical_shot_issues,
                "common_patterns": common_shot_patterns,
            }

            if historical_context and any(
                v is not None for v in historical_context.values()
            ):
                self.shot_segmenter.apply_historical_context(historical_context)

            # 2. 加载修复参数
            repair_params = state.domain.repair_params.get(
                PipelineNode.SEGMENT_SHOT, None
            )

            if repair_params:
                self.shot_segmenter.apply_repair_params(
                    PipelineNode.SEGMENT_SHOT, repair_params
                )

                info(f"分镜生成节点收到修复参数，问题类型: {repair_params.issue_types}")
                if repair_params.suggestions:
                    info(f"修复建议: {repair_params.suggestions}")

                # 修复历史由 workflow_memory.after_stage_completion 统一处理
            else:
                debug("分镜生成节点执行（无修复参数）")

            # 更新状态：拆分中
            self._update_task_progress(state.input.task_id, PlanStage.SEGMENTING, 50)

            # 3. 执行分镜生成
            shot_sequence = self.shot_segmenter.process(state.domain.parsed_script)

            # 更新状态：拆分完成
            self._update_task_progress(
                state.input.task_id, PlanStage.SEGMENT_COMPLETE, 100
            )
            self._complete_stage(
                state.input.task_id,
                PlanStage.SEGMENT_COMPLETE,
                {
                    "shot_count": len(shot_sequence.shots),
                    "total_duration": sum(s.duration for s in shot_sequence.shots),
                },
            )

            if not shot_sequence:
                raise RuntimeError("分镜生成返回空结果")

            debug(f"分镜解析完成，镜头数: {len(shot_sequence.shots)}")
            debug(f"总时长: {sum(s.duration for s in shot_sequence.shots):.1f}秒")

            # 统计镜头类型分布
            shot_types = {}
            for shot in shot_sequence.shots:
                shot_types[shot.shot_type.value] = (
                    shot_types.get(shot.shot_type.value, 0) + 1
                )
            debug(f"镜头类型分布: {shot_types}")

            # 4. 保存结果
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                shot_sequence,
                "shot_segmenter_result.json",
            )

            # 5. 问题检测
            segment_issues = self.shot_segmenter.detect_issues(
                shot_sequence, state.domain.parsed_script
            )
            if segment_issues:
                debug(f"分镜过程发现问题: {len(segment_issues)}个")

            # 6. 保存阶段记忆（统一入口）
            self.workflow_memory.after_stage_completion(
                stage="segment_shot",
                result=shot_sequence,
                metadata={
                    "repair_applied": repair_params is not None,
                    "shot_count": len(shot_sequence.shots),
                    "shot_types": shot_types,
                    "issue_count": len(segment_issues) if segment_issues else 0,
                    "issues": segment_issues or [],
                },
            )

            # 7. 更新状态
            state.domain.shot_sequence = shot_sequence
            state.execution.current_stage = AgentStage.SEGMENTER
            state.execution.current_node = PipelineNode.SEGMENT_SHOT

            # 8. 清理临时状态
            self.shot_segmenter.clear_repair_params()
            self.shot_segmenter.clear_historical_context()

        except Exception as e:
            print_log_exception()
            error_msg = f"分镜解析节点异常: {e!s}"
            error(error_msg)
            state.errors.error = error_msg
            state.errors.error_messages.append(error_msg)

            state.execution.current_node = PipelineNode.SEGMENT_SHOT
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.errors.error_source = PipelineNode.SEGMENT_SHOT

        return state

    @staticmethod
    def _clamp_fragments_timeline(
        fragments: list[VideoFragment], max_duration: float
    ) -> bool:
        """收敛超长片段时长并按实际时长重建时间轴。

        只截断时长而不重排 start_time 会凭空产生时间间隙，导致连续性检查
        反复报 time_gap 且修复无效。

        Returns:
            是否发生了时长调整
        """
        adjusted = False
        for fragment in fragments:
            if fragment.duration > max_duration:
                fragment.duration = max_duration
                adjusted = True

        if adjusted:
            current_time = 0.0
            for fragment in fragments:
                fragment.start_time = round(current_time, 2)
                current_time += fragment.duration
        return adjusted

    # ======================== 视频分割节点 ========================

    def fragment_for_ai_node(self, state: WorkflowState) -> WorkflowState:
        """
        AI分段节点（增强版）

        功能：将镜头按限制切分为AI可处理的片段，支持修复参数

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        try:
            # 更新状态：开始分段
            self._update_task_progress(state.input.task_id, PlanStage.SPLIT_START, 0)

            # 1. 加载历史上下文（使用 workflow_memory）
            historical_split_stats = unwrap_stage_stats(
                self.workflow_memory.get_memory_dict(
                    "stats_split_video", level=MemoryLevel.MEDIUM_TERM
                )
            )
            historical_split_issues = self.workflow_memory.get_memory_list(
                "issues_split_video", level=MemoryLevel.SHORT_TERM, default=[]
            )
            common_split_patterns = self.workflow_memory.get_memory_list(
                "common_split_video_patterns",
                level=MemoryLevel.LONG_TERM,
                default=[],
            )

            historical_context = {
                "historical_stats": historical_split_stats,
                "historical_issues": historical_split_issues,
                "common_patterns": common_split_patterns,
            }

            if historical_context and any(
                v is not None for v in historical_context.values()
            ):
                self.video_splitter.apply_historical_context(historical_context)

            # 2. 加载修复参数
            repair_params = state.domain.repair_params.get(
                PipelineNode.SPLIT_VIDEO, None
            )

            if repair_params:
                self.video_splitter.apply_repair_params(
                    PipelineNode.SPLIT_VIDEO, repair_params
                )

                info(f"视频分割节点收到修复参数，问题类型: {repair_params.issue_types}")
                if repair_params.suggestions:
                    info(f"修复建议: {repair_params.suggestions}")
            else:
                debug("视频分割节点执行（无修复参数）")

            # 更新状态：分段中
            self._update_task_progress(state.input.task_id, PlanStage.SPLITTING, 50)

            # 3. 执行视频分割
            fragment_sequence = self.video_splitter.process(
                state.domain.shot_sequence,
                parsed_script=state.domain.parsed_script,
            )

            # 自动调整超长片段（软限制），并重建时间轴，避免截断后产生间隙
            if self._clamp_fragments_timeline(
                fragment_sequence.fragments, state.config.max_fragment_duration
            ):
                info("已自动调整超长片段时长")

            # 更新状态：分段完成
            self._update_task_progress(
                state.input.task_id, PlanStage.SPLIT_COMPLETE, 100
            )
            self._complete_stage(
                state.input.task_id,
                PlanStage.SPLIT_COMPLETE,
                {
                    "fragment_count": len(fragment_sequence.fragments),
                    "total_duration": sum(
                        f.duration for f in fragment_sequence.fragments
                    ),
                },
            )

            if not fragment_sequence:
                raise RuntimeError("视频分割返回空结果")

            debug(f"视频分段完成，视频片段数: {len(fragment_sequence.fragments)}")
            total_duration = sum(f.duration for f in fragment_sequence.fragments)
            debug(f"总时长: {total_duration:.1f}秒")

            # 统计片段时长分布
            durations = [f.duration for f in fragment_sequence.fragments]
            debug(
                f"时长分布: 最小={min(durations):.1f}s, 最大={max(durations):.1f}s, 平均={sum(durations) / len(durations):.1f}s"
            )

            # 4. 保存结果
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                fragment_sequence,
                "video_splitter_result.json",
            )

            # 5. 问题检测
            split_issues = self.video_splitter.detect_issues(
                fragment_sequence, state.domain.shot_sequence
            )
            if split_issues:
                debug(f"分割过程发现问题: {len(split_issues)}个")

            # 6. 保存阶段记忆（统一入口）
            self.workflow_memory.after_stage_completion(
                stage="split_video",
                result=fragment_sequence,
                metadata={
                    "repair_applied": repair_params is not None,
                    "fragment_count": len(fragment_sequence.fragments),
                    "issue_count": len(split_issues) if split_issues else 0,
                    "issues": split_issues or [],
                },
            )

            # 7. 更新状态
            state.domain.fragment_sequence = fragment_sequence
            state.execution.current_stage = AgentStage.SPLITTER
            state.execution.current_node = PipelineNode.SPLIT_VIDEO

            # 8. 清理临时状态
            self.video_splitter.clear_repair_params()
            self.video_splitter.clear_historical_context()

        except Exception as e:
            print_log_exception()
            error_msg = f"视频分段异常: {e!s}"
            error(error_msg)
            state.errors.error = error_msg
            state.errors.error_messages.append(error_msg)

            state.execution.current_node = PipelineNode.SPLIT_VIDEO
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.errors.error_source = PipelineNode.SPLIT_VIDEO

        return state

    # ======================== 提示词转换节点 ========================

    def generate_prompts_node(self, state: WorkflowState) -> WorkflowState:
        """
        Prompt生成节点（增强版）

        功能：为每个片段生成AI视频生成提示词，支持修复参数

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        try:
            # 更新状态：开始转换
            self._update_task_progress(state.input.task_id, PlanStage.CONVERT_START, 0)

            # 1. 回填片段主角色（从镜头继承），供锚点召回与契约外观锚点注入
            if state.domain.shot_sequence and state.domain.fragment_sequence:
                shot_by_id = {
                    shot.id: shot for shot in state.domain.shot_sequence.shots
                }
                for fragment in state.domain.fragment_sequence.fragments:
                    shot = shot_by_id.get(fragment.shot_id)
                    if shot and shot.main_character:
                        fragment.continuity_notes = fragment.continuity_notes or {}
                        fragment.continuity_notes.setdefault(
                            "main_character", shot.main_character
                        )

            # 2. 加载历史上下文（使用 workflow_memory）
            historical_convert_stats = unwrap_stage_stats(
                self.workflow_memory.get_memory_dict(
                    "stats_convert_prompt", level=MemoryLevel.MEDIUM_TERM
                )
            )
            historical_convert_issues = self.workflow_memory.get_memory_list(
                "issues_convert_prompt", level=MemoryLevel.SHORT_TERM, default=[]
            )
            successful_prompts = self.workflow_memory.get_memory_list(
                "successful_convert_prompt_patterns",
                level=MemoryLevel.LONG_TERM,
                default=[],
            )

            # 2.1 按角色/场景锚点召回历史成功提示词（本地词法检索）
            recalled_patterns, anchor_recall = self._recall_patterns_by_anchors(state)
            # 锚点命中的提示词与本片段最相关，优先作为历史成功模式参考
            merged_patterns = list(recalled_patterns)
            for pattern in successful_prompts or []:
                if pattern and pattern not in merged_patterns:
                    merged_patterns.append(pattern)
            if recalled_patterns:
                info(f"按角色/场景锚点召回 {len(recalled_patterns)} 条历史提示词")

            historical_context = {
                "historical_stats": historical_convert_stats,
                "historical_issues": historical_convert_issues,
                "successful_patterns": merged_patterns,
            }

            if historical_context and any(
                v is not None for v in historical_context.values()
            ):
                self.prompt_converter.apply_historical_context(historical_context)

            # 3. 加载修复参数
            repair_params = state.domain.repair_params.get(
                PipelineNode.CONVERT_PROMPT, None
            )

            if repair_params:
                self.prompt_converter.apply_repair_params(
                    PipelineNode.CONVERT_PROMPT, repair_params
                )

                info(
                    f"提示词转换节点收到修复参数，问题类型: {repair_params.issue_types}"
                )
                if repair_params.suggestions:
                    info(f"修复建议: {repair_params.suggestions}")
            else:
                debug("提示词转换节点执行（无修复参数）")

            # 更新状态：转换中
            self._update_task_progress(state.input.task_id, PlanStage.CONVERTING, 50)

            # 4. 执行提示词转换（契约存在时注入风格/角色一致性约束）
            if state.domain.contract:
                instructions = self.prompt_converter.process_with_style_consistency(
                    state.domain.fragment_sequence,
                    state.domain.parsed_script,
                    state.domain.contract,
                )
            else:
                instructions = self.prompt_converter.process(
                    state.domain.fragment_sequence,
                    parsed_script=state.domain.parsed_script,
                )

            # 更新状态：转换完成
            self._update_task_progress(
                state.input.task_id, PlanStage.CONVERT_COMPLETE, 100
            )
            self._complete_stage(
                state.input.task_id,
                PlanStage.CONVERT_COMPLETE,
                {
                    "prompt_count": len(instructions.fragments),
                    "audio_prompt_count": sum(
                        1 for f in instructions.fragments if f.audio
                    ),
                },
            )

            if not instructions:
                raise RuntimeError("提示词转换返回空结果")

            debug(f"片段指令转换完成，指令片段数: {len(instructions.fragments)}")

            # 记录锚点召回统计（供审计与"检索提升连续性"可量化验收）
            instructions.metadata["anchor_recall"] = anchor_recall

            # 风格溯源随指令落盘（FR-029）：与契约同源，供 AC-024/027 审计
            provenance = (
                state.domain.contract.style_anchor_provenance
                if state.domain.contract
                else {}
            )
            if provenance:
                instructions.metadata["style_anchor_provenance"] = dict(provenance)

            # 总时长报告（0.4.5 FR-078/079）：总时长以实际片段求和为准，
            # 解析元素推算值与目标时长取自镜头序列统计
            instructions.metadata["duration_report"] = self._build_duration_report(
                state.domain.fragment_sequence,
                state.domain.shot_sequence,
            )

            # 统计提示词信息
            prompt_lengths = [len(f.prompt) for f in instructions.fragments]
            debug(
                f"提示词长度统计: 平均={sum(prompt_lengths) / len(prompt_lengths):.0f}, "
                f"最小={min(prompt_lengths)}, 最大={max(prompt_lengths)}"
            )

            # 统计音频提示词
            audio_count = sum(1 for f in instructions.fragments if f.audio)
            debug(f"音频提示词: {audio_count}/{len(instructions.fragments)}个片段")

            # 统计风格分布
            styles = {}
            for f in instructions.fragments:
                if f.style:
                    styles[f.style] = styles.get(f.style, 0) + 1
            if styles:
                debug(f"风格分布: {styles}")

            # 4.5 目标模型路由（M0.4.3）：由独立 ROUTE_MODEL 节点执行，
            # 这里只清理上一轮路由结果，避免修复轮次复用过期计划
            instructions.route_plan = None
            instructions.asset_plan = state.domain.asset_plan
            instructions.asset_manifest = state.domain.asset_manifest

            # 5. 保存结果
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                instructions,
                "prompt_converter_result.json",
            )

            # 6. 问题检测
            convert_issues = self.prompt_converter.detect_issues(
                instructions, state.domain.fragment_sequence
            )
            if convert_issues:
                debug(f"转换过程发现问题: {len(convert_issues)}个")

            # 7. 保存阶段记忆（统一入口）
            self.workflow_memory.after_stage_completion(
                stage="convert_prompt",
                result=instructions,
                metadata={
                    "repair_applied": repair_params is not None,
                    "prompt_count": len(instructions.fragments),
                    "audio_prompt_count": audio_count,
                    "issue_count": len(convert_issues) if convert_issues else 0,
                    "issues": convert_issues or [],
                },
            )

            # 8. 更新状态
            state.domain.instructions = instructions
            state.execution.current_stage = AgentStage.CONVERTER
            state.execution.current_node = PipelineNode.CONVERT_PROMPT

            # 与 Native 路径一致：Prompt 片段写入 KnowledgePort
            self._store_prompt_fragments(instructions)

            # 9. 清理临时状态
            self.prompt_converter.clear_repair_params()
            self.prompt_converter.clear_historical_context()

        except Exception as e:
            print_log_exception()
            error_msg = f"片段指令转换异常: {e!s}"
            error(error_msg)
            state.errors.error = error_msg
            state.errors.error_messages.append(error_msg)

            state.execution.current_node = PipelineNode.CONVERT_PROMPT
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.errors.error_source = PipelineNode.CONVERT_PROMPT

        return state

    @staticmethod
    def _build_duration_report(
        fragment_sequence: FragmentSequence | None,
        shot_sequence: ShotSequence | None,
    ) -> dict[str, Any]:
        """构造总时长报告（FR-078/079）

        三个时长字段语义不同，报告内附 ``semantics`` 说明，避免被当成同一口径
        互相比对：``total_duration`` 是切片器按文本重算后的实际交付总时长，
        ``shot_duration`` 是切分前的镜头计划总时长，``element_duration`` 是
        切分前的解析元素推算总时长。目标时长缺失时为 None，且不产生
        “总时长不足”告警。

        Args:
            fragment_sequence: 分割后的片段序列
            shot_sequence: 镜头序列，携带 ``estimate_sequence`` 统计

        Returns:
            写入 ``metadata.duration_report`` 的字典
        """
        fragments = getattr(fragment_sequence, "fragments", None) or []
        stats = getattr(shot_sequence, "stats", None) or {}

        total_duration = round(sum(fragment.duration for fragment in fragments), 2)
        shot_duration = stats.get("total_duration")
        target_duration = stats.get("target_duration")
        duration_delta = (
            None
            if target_duration is None
            else round(target_duration - total_duration, 2)
        )
        delivery_deviation = (
            round(total_duration - shot_duration, 2)
            if isinstance(shot_duration, (int, float))
            else None
        )

        report = {
            "total_duration": total_duration,
            "shot_duration": shot_duration,
            "element_duration": stats.get("element_duration"),
            "target_duration": target_duration,
            "duration_delta": duration_delta,
            "delivery_deviation": delivery_deviation,
            "duration_source": stats.get("duration_source"),
            "semantics": {
                "total_duration": "实际交付：片段时长求和（切片器按文本重算）",
                "shot_duration": "切分前的镜头计划总时长",
                "element_duration": "切分前的解析元素推算总时长",
                "target_duration": "剧本声明的目标总时长",
                "duration_delta": "目标总时长 - 实际交付总时长",
                "delivery_deviation": "实际交付总时长 - 镜头计划总时长",
            },
        }

        if duration_delta is not None and duration_delta > 0:
            warning(
                f"总时长不足：目标 {target_duration}s，实际 {total_duration}s，"
                f"差 {duration_delta}s"
            )

        debug(f"总时长报告: {report}")
        return report

    def route_model_node(self, state: WorkflowState) -> WorkflowState:
        """目标模型路由节点（M0.4.3）

        在提示词生成之后独立执行「目标模型适配 -> 规则路由 -> 路由计划落盘」，
        使提示词重建与路由决策解耦；路由失败不阻断主流程。
        """
        instructions = state.domain.instructions
        try:
            if not instructions or not instructions.fragments:
                raise ValueError("提示词指令为空，无法执行目标模型路由")

            target_model = instructions.metadata.get("video_model")
            adapted_packages = self._adapt_instructions(instructions, target_model)

            fragments = getattr(state.domain.fragment_sequence, "fragments", None)
            shots = getattr(state.domain.shot_sequence, "shots", None)

            # 图生视频优先（M0.4.2）：先挂载资产引用，再由规则路由覆盖模型与生成模式
            two_stage_count = apply_image_to_video_routing(
                adapted_packages,
                instructions,
                state.domain.contract,
                state.domain.asset_manifest,
                fragments=fragments,
                shots=shots,
                parsed_script=state.domain.parsed_script,
            )

            plan = build_route_plan(
                adapted_packages, instructions, state.domain.contract
            )
            plan.adapted_packages = adapted_packages

            # FR-014/AC-017：路由后回填 usage，并用与 ASSETS 节点一致的序列化路径
            # 重写 asset_plan.json，再同步 instructions.asset_plan 落盘
            asset_plan = self._backfill_asset_plan(
                state, plan, fragments=fragments, shots=shots
            )

            # P0-4 Gate 1：结构/逻辑问题回写 warnings，避免生成层自评全绿
            # P0-6：服装关键信息不足的角色资产，引用片段必须带剪影/背影降级约束
            attention_warnings, degraded_assets = apply_asset_attention_constraints(
                adapted_packages, asset_plan
            )
            plan.warnings = (
                apply_quality_gate(
                    adapted_packages,
                    instructions,
                    asset_plan=asset_plan,
                    fragments=fragments,
                )
                + attention_warnings
            )
            package_warnings = {
                package.fragment_id: package.warnings for package in adapted_packages
            }
            package_status = {
                package.fragment_id: package.status for package in adapted_packages
            }
            asset_status = {
                str(asset.get("asset_id")): str(asset.get("status") or "pending")
                for asset in (asset_plan or {}).get("assets", [])
                if isinstance(asset, dict)
            }
            prompt_lookup = {
                fragment.fragment_id: fragment for fragment in instructions.fragments
            }
            pending_asset_decisions: list[str] = []
            package_by_id = {
                package.fragment_id: package for package in adapted_packages
            }
            for decision in plan.decisions:
                decision.warnings = list(package_warnings.get(decision.fragment_id, []))
                decision.status = package_status.get(decision.fragment_id, "ready")
                decision.degraded_assets = list(
                    degraded_assets.get(decision.fragment_id, [])
                )
                # 片段模型以路由决策为准，避免下游读到转换器默认模型
                prompt = prompt_lookup.get(decision.fragment_id)
                if prompt is not None and decision.target_model:
                    prompt.model = decision.target_model
                # 声明图生视频但计划内必需资产尚未就绪时，状态必须如实反映，不能标记 ready
                # 仅当资产被本计划追踪时才参与判定，无计划时不应凭空判定为缺失
                pending_required = [
                    str(ref.asset_id)
                    for ref in decision.references
                    if getattr(ref, "required", False)
                    and str(ref.asset_id) in asset_status
                    and asset_status[str(ref.asset_id)] not in {"ready", "generated"}
                ]
                if pending_required and decision.status == "ready":
                    decision.status = "pending_assets"
                    decision.warnings.append(
                        f"required_assets_pending: {', '.join(pending_required)}"
                    )
                    pending_asset_decisions.append(decision.fragment_id)
                # 三态拆分：提示词就绪、素材待生成、可执行互不混淆
                package = package_by_id.get(decision.fragment_id)
                prompt_ready = (
                    package.prompt_ready
                    if package is not None
                    else decision.status != "needs_manual_fix"
                )
                decision.prompt_ready = prompt_ready
                decision.assets_pending = pending_required
                decision.execution_ready = (
                    prompt_ready and not pending_required and decision.status == "ready"
                )
                if package is not None:
                    package.prompt_ready = prompt_ready
                    package.assets_pending = pending_required
                    package.execution_ready = decision.execution_ready
            if pending_asset_decisions:
                warning(
                    f"路由依赖资产尚未生成，已标记 pending_assets: "
                    f"{', '.join(pending_asset_decisions)}"
                )
            if degraded_assets:
                info(
                    f"服装关键信息不足，已要求降级为剪影/背影: "
                    f"{', '.join(degraded_assets)}"
                )
            # P0-1：场景锚定无法唯一匹配的片段必须阻断，不进入下游渲染队列；
            # 素材待生成（pending_assets）属于可执行前的等待状态，不记入人工阻断
            plan.blocked_fragments = [
                fragment_id
                for fragment_id, status in package_status.items()
                if status not in {"ready", "pending_assets"}
            ]
            if plan.blocked_fragments:
                warning(
                    f"场景锚定无法唯一匹配，已阻断 {len(plan.blocked_fragments)} 个片段: "
                    f"{', '.join(plan.blocked_fragments)}"
                )

            instructions.route_plan = plan.model_dump(mode="json")
            instructions.asset_plan = asset_plan
            instructions.asset_manifest = state.domain.asset_manifest
            state.domain.instructions = instructions

            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                instructions,
                "prompt_converter_result.json",
            )

            resolved_model = resolve_model_name(target_model)
            info(
                f"目标模型路由完成: 模型={resolved_model}, 路由片段数={len(plan.decisions)}, "
                f"图生视频优先片段数={two_stage_count}"
            )
        except Exception as e:
            # 路由失败不阻断主流程，route_plan 保持为空，由决策层记录告警
            warning(f"目标模型路由失败（不影响主流程）: {e}")
            if instructions is not None:
                instructions.route_plan = None
                state.domain.instructions = instructions
        finally:
            state.execution.current_node = PipelineNode.ROUTE_MODEL
            state.execution.current_stage = AgentStage.CONVERTER

        return state

    def _backfill_asset_plan(
        self,
        state: WorkflowState,
        route_plan: Any,
        fragments: list[Any] | None = None,
        shots: list[Any] | None = None,
    ) -> dict[str, Any] | None:
        """路由后回填资产使用范围并重写 asset_plan.json（FR-014/AC-017）

        两份资产计划共用同一份回填结果：``asset_plan.json`` 与
        ``prompt_converter_result.json.asset_plan`` 都来自
        ``state.domain.asset_plan``，保证 ``usage`` 完全一致。
        """
        if not state.domain.asset_plan:
            return state.domain.asset_plan

        plan = backfill_usage(
            state.domain.asset_plan,
            fragments=fragments,
            shots=shots,
            contract=state.domain.contract,
            route_plan=route_plan,
            parsed_script=state.domain.parsed_script,
            instructions=state.domain.instructions,
        )
        # 0.4.5 T-016：剧本结构化服装优先，其次用该角色片段标注补全服装缺失要素
        outfit_backfilled = backfill_outfits(
            plan,
            fragments=fragments,
            shots=shots,
            instructions=state.domain.instructions,
            parsed_script=state.domain.parsed_script,
            manifest=state.domain.asset_manifest,
        )
        if outfit_backfilled:
            debug(f"角色服装已从片段提示词回填: {', '.join(outfit_backfilled)}")
        state.domain.asset_plan = plan.to_dict()
        self.storage.save_obj_result(
            state.input.script_id,
            state.input.task_id,
            plan,
            "asset_plan.json",
        )
        return state.domain.asset_plan

    def _recall_patterns_by_anchors(
        self, state: WorkflowState
    ) -> tuple[list[str], dict[str, Any]]:
        """按角色/场景锚点召回历史成功提示词（本地词法检索）

        用一致性契约中的角色外观与场景地点/时间构建查询（而非整段 prompt 文本），
        从剧本级提示词模板知识库召回相似的历史成功提示词，作为提示词转换阶段
        的历史成功模式参考，强化跨片段一致性。

        Args:
            state: 工作流状态

        Returns:
            ``(注入的去重提示词列表, anchor_recall 统计)``；统计中的查询数、
            跳过数与检索次数均来自实际执行结果（FR-040/042/043）
        """
        config = get_settings().prompt_templates
        manager = self.knowledge_manager
        fragments = (
            state.domain.fragment_sequence.fragments
            if state.domain.fragment_sequence
            else []
        )
        contract = state.domain.contract
        if not contract or not fragments or manager is None:
            return [], build_anchor_recall(
                fragments=len(fragments),
                queries=0,
                queries_skipped=len(fragments),
                hits=0,
                injected=0,
                diagnostics=[],
                top_k=config.top_k,
            )

        patterns: list[str] = []
        diagnostics: list[dict[str, Any]] = []
        queries = 0
        queries_skipped = 0
        for fragment in fragments:
            query = build_fragment_anchor_query(
                fragment, state.domain.shot_sequence, contract
            )
            if not query:
                queries_skipped += 1
                continue
            queries += 1
            try:
                results, diagnostic = manager.search_similar_detailed(
                    query,
                    script_id=state.input.script_id,
                    top_k=config.top_k,
                    include_global=config.include_global,
                )
            except Exception as e:
                warning(f"锚点召回失败（fragment={fragment.id}）: {e}")
                diagnostics.append(
                    {"status": "retrieval_error", "error": str(e), "attempted": 1}
                )
                continue

            diagnostics.append(diagnostic)
            for result in results or []:
                if not isinstance(result, dict):
                    continue
                prompt_text = str(result.get("prompt") or "")
                if prompt_text and prompt_text not in patterns:
                    patterns.append(prompt_text)

        # 控制注入规模，避免历史提示词挤占转换上下文
        injected = patterns[: config.max_injected_patterns]
        # 所有片段都无锚点时仍给出真实知识库快照，便于区分“空库”与“无锚点”
        kb = (
            manager.get_recall_diagnostics(
                state.input.script_id, include_global=config.include_global
            )
            if not diagnostics
            else {}
        )
        anchor_recall = build_anchor_recall(
            fragments=len(fragments),
            queries=queries,
            queries_skipped=queries_skipped,
            hits=len(patterns),
            injected=len(injected),
            diagnostics=diagnostics,
            top_k=config.top_k,
            kb=kb,
        )
        debug(
            f"锚点召回: 片段数={len(fragments)}, 查询={queries}, "
            f"跳过={queries_skipped}, 命中={len(patterns)}, "
            f"注入={len(injected)}, 状态={anchor_recall['status']}"
        )
        return injected, anchor_recall

    # ======================== 质量审查节点 ========================

    def quality_audit_node(self, state: WorkflowState) -> WorkflowState:
        """
        质量审查节点（增强版）

        功能：合并基本规则审查和LLM深度审查，输出详细的审查报告

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        # 检查是否短时间内重复执行（使用 workflow_memory 获取历史）
        if state.domain.audit_executed and state.domain.audit_timestamp:
            last_time = datetime.fromisoformat(state.domain.audit_timestamp)
            current_time = datetime.now()
            time_diff = (current_time - last_time).total_seconds()

            # 只有在真正重复时才跳过（检查是否有新的修复参数需要应用）
            has_new_repair = (
                state.domain.repair_params
                and any(p.fix_needed for p in state.domain.repair_params.values())
                if state.domain.repair_params
                else False
            )

            if time_diff < 10 and not has_new_repair:
                info(
                    f"质量审查在 {time_diff:.1f} 秒内重复调用，"
                    f"使用上次结果 (修复参数: {has_new_repair})"
                )
                return state
            elif time_diff < 10:
                # 有新的修复参数说明产物已变化，必须重新审计，不能回放旧报告
                info(
                    f"质量审查重新执行 (有新的修复参数: {list(state.domain.repair_params.keys())})"
                )

        info(
            f"进入质量审查节点（增强版），当前阶段={state.execution.current_stage.value}"
        )
        info(
            f"审查前状态: 片段数={len(state.domain.fragment_sequence.fragments) if state.domain.fragment_sequence else 0}"
        )

        # 更新状态：开始审查
        self._update_task_progress(state.input.task_id, PlanStage.AUDIT_START, 0)

        # 从记忆模块获取各阶段问题（使用 workflow_memory）
        all_stage_issues = {
            PipelineNode.PARSE_SCRIPT: self.workflow_memory.get_memory_list(
                "issues_parse_script", level=MemoryLevel.SHORT_TERM, default=[]
            ),
            PipelineNode.SEGMENT_SHOT: self.workflow_memory.get_memory_list(
                "issues_segment_shot", level=MemoryLevel.SHORT_TERM, default=[]
            ),
            PipelineNode.SPLIT_VIDEO: self.workflow_memory.get_memory_list(
                "issues_split_video", level=MemoryLevel.SHORT_TERM, default=[]
            ),
            PipelineNode.CONVERT_PROMPT: self.workflow_memory.get_memory_list(
                "issues_convert_prompt", level=MemoryLevel.SHORT_TERM, default=[]
            ),
        }

        # 回忆历史审查经验（使用 workflow_memory）
        historical_audit_results = self.workflow_memory.get_memory_list(
            "audit_results_history", level=MemoryLevel.MEDIUM_TERM, default=[]
        )
        successful_repair_patterns = self.workflow_memory.get_memory_list(
            "successful_audit_patterns", level=MemoryLevel.LONG_TERM, default=[]
        )

        # 构建历史上下文
        historical_context = {
            "historical_audit_results": historical_audit_results,
            "successful_repair_patterns": successful_repair_patterns,
        }

        # 更新状态：审查中
        self._update_task_progress(state.input.task_id, PlanStage.AUDITING, 20)

        try:
            # 审计前对最终产物复检契约一致性（FR-060..FR-064 补强）：
            # 只采信当下复检结果——历史违规可能在后续修复或契约补登记中
            # 已收敛，继续合并会让已修复的镜头重复扣分
            fresh_contract_violations = validate_shot_sequence(
                state.domain.shot_sequence, state.domain.contract
            ) + validate_fragment_sequence(
                state.domain.fragment_sequence,
                state.domain.shot_sequence,
                state.domain.contract,
            )
            # T-103：路由阶段首帧资产与计划场景不一致同样计入契约违规
            plan_scene_violations = collect_plan_scene_violations(
                getattr(state.domain.instructions, "route_plan", None),
                getattr(state.domain.fragment_sequence, "fragments", None),
                getattr(state.domain.shot_sequence, "shots", None),
                state.domain.contract,
            )
            contract_violations = merge_violations(
                None, fresh_contract_violations + plan_scene_violations
            )
            # 审计列表与最终产物同步，后续修复/输出只反映未收敛的违规项
            state.domain.contract_violations = contract_violations

            # 执行质量审查
            result = self.quality_auditor.qa_process(
                state.domain.instructions,
                all_stage_issues,
                historical_context,
                contract=state.domain.contract,
                contract_violations=contract_violations,
            )

            debug("质量审查完成:")
            debug(f"  - 审查状态: {result.status.value}")
            debug(f"  - 质量分数: {result.score}%")
            debug(f"  - 总问题数: {len(result.violations)}")
            debug(f"  - 检查项数: {len(result.checks)}")

            # 更新状态：审查完成
            self._update_task_progress(
                state.input.task_id, PlanStage.AUDIT_COMPLETE, 100
            )
            self._complete_stage(
                state.input.task_id,
                PlanStage.AUDIT_COMPLETE,
                {
                    "status": result.status.value,
                    "score": result.score,
                    "violations_count": len(result.violations),
                },
            )

            # 更新执行标志
            state.domain.audit_executed = True
            state.domain.repair_params = result.repair_params
            state.domain.audit_timestamp = datetime.now().isoformat()

            # 存储最新审查结果（使用 workflow_memory 的统一键）
            audit_timestamp = datetime.now().isoformat()
            audit_snapshot = {
                "timestamp": audit_timestamp,
                "status": result.status.value,
                "score": result.score,
                "violations": [v.dict() for v in result.violations],
                "repair_params": {
                    k: v.model_dump() for k, v in result.repair_params.items()
                }
                if result.repair_params
                else None,
                "report": result.model_dump(),
            }
            self.workflow_memory.store_short_term_value(
                "latest_audit_result",
                audit_snapshot,
                metadata={"type": "audit_result"},
            )

            # 审查历史（中期）与成功修复模式（长期），供后续任务复用
            audit_history_entry = {
                "timestamp": audit_timestamp,
                "status": result.status.value,
                "score": result.score,
                "violation_count": len(result.violations),
                "repair_requested": bool(result.repair_params),
            }
            self.workflow_memory.append_memory_value(
                "audit_results_history",
                audit_history_entry,
                MemoryLevel.MEDIUM_TERM,
                limit=50,
            )
            if result.score >= 80:
                self.workflow_memory.append_memory_value(
                    "successful_audit_patterns",
                    audit_history_entry,
                    MemoryLevel.LONG_TERM,
                    limit=30,
                )

            info(
                f"审计结果汇总: 状态={result.status.value}, 分数={result.score}%, 问题统计={result.stats}"
            )

            # 入库策略与 WorkflowMemory 共用；按整批审计结果判定一次（FR-045）
            if state.domain.instructions:
                decision = decide_ingestion(
                    audit_status=result.status.value,
                    quality_score=result.score,
                    active_template_count=self.knowledge_manager.count_active_templates(
                        state.input.script_id
                    ),
                    severities=[v.severity for v in result.violations],
                )
                # P0-3：质量门结论写入审计元数据，最终输出据此标记 quality_gate
                result.metadata["quality_gate"] = {
                    "status": decision.reason,
                    "score": result.score,
                    "blocking": False,
                    "ingestion_allowed": decision.allowed,
                    "audit_status": decision.audit_status,
                }
                if decision.allowed:
                    for fragment in state.domain.instructions.fragments:
                        self.knowledge_manager.save_successful_prompt(
                            fragment_id=fragment.fragment_id,
                            prompt_text=fragment.prompt,
                            quality_score=result.score,
                            script_id=state.input.script_id,
                            additional_metadata={
                                "scene": getattr(fragment, "scene", ""),
                                "style": getattr(fragment, "style", ""),
                                "duration": getattr(fragment, "duration", 0),
                                "task_id": state.input.task_id,
                                "script_id": state.input.script_id,
                            },
                            source=decision.source,
                            audit_status=decision.audit_status,
                        )
                    info(
                        f"审计入库: source={decision.source}, "
                        f"audit_status={decision.audit_status}, "
                        f"片段数={len(state.domain.instructions.fragments)}"
                    )
                elif decision.reason == REASON_BELOW_THRESHOLD:
                    # 方案 B：不达标但放行，产物照常输出并携带 quality_gate 标记
                    info(
                        f"未达标但放行，已标记: reason={decision.reason}, "
                        f"score={result.score}, 产物仅供预览"
                    )
                else:
                    info(
                        f"审计结果不满足入库策略，跳过入库: "
                        f"reason={decision.reason}, "
                        f"audit_status={decision.audit_status}, "
                        f"score={result.score}"
                    )

            # 记录错误来源
            if result.status in [AuditStatus.FAILED, AuditStatus.CRITICAL_ISSUES]:
                state.errors.error_source = PipelineNode.AUDIT_QUALITY
                critical_issues = [
                    v
                    for v in result.violations
                    if v.severity in [SeverityLevel.CRITICAL, SeverityLevel.ERROR]
                ]
                if critical_issues:
                    state.errors.error = (
                        f"质量审查发现严重问题: {len(critical_issues)}个"
                    )
                    state.errors.error_messages.extend(
                        [
                            f"[{v.severity.value}] {v.description}"
                            for v in critical_issues[:3]
                        ]
                    )

            # 调用各阶段修复器
            repair_issue_count = 0
            repair_actions_total = 0
            repaired_nodes: list[PipelineNode] = []
            # 修复前快照：动作数与状态序列都只统计本轮新增，避免历史轮次重复聚合
            history_before = self._repair_history_sizes(state)
            status_history_before = self._repair_status_history_sizes(state)
            if result.repair_params:
                repair_issue_count = sum(
                    params.issue_count
                    for params in result.repair_params.values()
                    if getattr(params, "fix_needed", False)
                )
                for node, params in result.repair_params.items():
                    if not params.fix_needed:
                        continue

                    debug(f"开始修复阶段 {node.value}，问题类型: {params.issue_types}")

                    try:
                        if node == PipelineNode.PARSE_SCRIPT:
                            state.domain.parsed_script = (
                                self.script_parser.repair_result(
                                    state.domain.parsed_script,
                                    params.issues if hasattr(params, "issues") else [],
                                    state.input.raw_script,
                                )
                            )
                            info("剧本解析修复完成")

                        elif node == PipelineNode.SEGMENT_SHOT:
                            state.domain.shot_sequence = (
                                self.shot_segmenter.repair_result(
                                    state.domain.shot_sequence,
                                    params.issues if hasattr(params, "issues") else [],
                                    state.domain.parsed_script,
                                )
                            )
                            info("分镜生成修复完成")

                        elif node == PipelineNode.SPLIT_VIDEO:
                            state.domain.fragment_sequence = (
                                self.video_splitter.repair_result(
                                    state.domain.fragment_sequence,
                                    params.issues if hasattr(params, "issues") else [],
                                    state.domain.shot_sequence,
                                )
                            )
                            info("视频分割修复完成")

                        elif node == PipelineNode.CONVERT_PROMPT:
                            state.domain.instructions = (
                                self.prompt_converter.repair_result(
                                    state.domain.instructions,
                                    params.issues if hasattr(params, "issues") else [],
                                    state.domain.fragment_sequence,
                                )
                            )
                            debug("提示词转换修复完成")

                        if node in self._STAGE_REPAIR_NODES:
                            repaired_nodes.append(node)
                    except Exception as e:
                        error(f"修复阶段 {node.value} 时出错: {e!s}")
                        print_log_exception()
                        state.errors.error_messages.append(
                            f"修复{node.value}失败: {e!s}"
                        )

                # 修复后重算阶段问题，避免已修复问题残留在记忆中被下一轮审计反复消费
                if repaired_nodes:
                    self._refresh_stage_issues(state, repaired_nodes)

                repair_actions_total = self._count_new_repair_actions(
                    state, history_before
                )

            # P0-2：修复结论必须可核对——问题数与实际动作数分列，
            # 零动作不得提升分数，未覆盖问题进入最终输出的人工项
            round_statuses = self._collect_round_repair_statuses(
                state, history_before, status_history_before
            )
            manual_items = self._collect_manual_fix_items(state)
            if REPAIR_STATUS_MANUAL in round_statuses and not manual_items:
                # 状态与人工项同源：人工状态必须有对应人工项，缺失时从修复参数补全
                manual_items = self._collect_repair_param_manual_items(result)
                if manual_items:
                    warning(
                        f"repair_status={REPAIR_STATUS_MANUAL} 缺少人工处理项，"
                        f"已从修复参数补全{len(manual_items)}项"
                    )
            result.metadata["repair_issue_count"] = repair_issue_count
            result.metadata["repair_action_count"] = repair_actions_total
            result.metadata["stage_repair_statuses"] = round_statuses
            if manual_items:
                result.metadata["requires_manual_fix"] = manual_items

            # 聚合优先级：no_action_taken > manual_required > partial/repaired
            if REPAIR_STATUS_NO_ACTION in round_statuses:
                result.metadata["repair_status"] = REPAIR_STATUS_NO_ACTION
                error(
                    f"修复环节空转：发现{repair_issue_count}个问题，"
                    f"执行{repair_actions_total}个修复操作；存在具备自动策略却未执行的阶段，"
                    f"已标记 repair_status={REPAIR_STATUS_NO_ACTION}，"
                    f"post_repair_score 保持 detection_score={result.detection_score}"
                )
                result.post_repair_score = result.detection_score
            elif repair_issue_count > 0 and repair_actions_total == 0:
                if REPAIR_STATUS_MANUAL in round_statuses and manual_items:
                    result.metadata["repair_status"] = REPAIR_STATUS_MANUAL
                    warning(
                        f"修复环节无自动策略可用：发现{repair_issue_count}个问题，"
                        f"人工项={len(manual_items)}，"
                        f"已标记 repair_status={REPAIR_STATUS_MANUAL}，"
                        f"post_repair_score 保持 detection_score={result.detection_score}"
                    )
                else:
                    # 没有人工项就不能声明 manual_required，按空转如实暴露
                    result.metadata["repair_status"] = REPAIR_STATUS_NO_ACTION
                    error(
                        f"修复环节空转：发现{repair_issue_count}个问题，执行0个修复操作；"
                        f"repair_status={REPAIR_STATUS_MANUAL} 缺少人工处理项，"
                        f"已降级为 repair_status={REPAIR_STATUS_NO_ACTION}，"
                        f"post_repair_score 保持 detection_score={result.detection_score}"
                    )
                result.post_repair_score = result.detection_score
            elif repair_actions_total > 0:
                # 覆盖全部问题时为 repaired，仍有未覆盖问题则如实标记 partial
                result.metadata["repair_status"] = (
                    REPAIR_STATUS_PARTIAL
                    if self._has_uncovered_repairs(state)
                    else REPAIR_STATUS_REPAIRED
                )
                # 复检口径仅规则与契约维度，需与检测分分列展示
                result.metadata["post_repair_score_basis"] = "rule_recheck"
                result.post_repair_score = self._recheck_prompt_score(state, result)
            else:
                result.post_repair_score = result.detection_score

            info(
                f"修复结果汇总: 问题数={repair_issue_count}, "
                f"修复动作数={repair_actions_total}, 人工项={len(manual_items)}, "
                f"detection_score={result.detection_score}, "
                f"post_repair_score={result.post_repair_score}"
            )

            # 保存审查结果
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                result,
                "quality_auditor_result.json",
            )

            if hasattr(result, "detailed_analysis"):
                self.storage.save_obj_result(
                    state.input.script_id,
                    state.input.task_id,
                    result.detailed_analysis,
                    "quality_auditor_detailed_analysis.json",
                )

            state.domain.audit_report = result
            state.execution.current_stage = AgentStage.AUDITOR
            state.execution.current_node = PipelineNode.AUDIT_QUALITY

            # 根据审查状态决定后续流程
            if result.status == AuditStatus.PASSED:
                info("质量审查通过，继续执行后续流程")
            elif result.status == AuditStatus.MINOR_ISSUES:
                info("质量审查发现轻微问题，可以继续但建议关注")
            elif result.status in [
                AuditStatus.MODERATE_ISSUES,
                AuditStatus.MAJOR_ISSUES,
            ]:
                warning("质量审查发现中等问题，需要修复")
            elif result.status in [AuditStatus.CRITICAL_ISSUES, AuditStatus.FAILED]:
                error("质量审查发现严重问题，需要人工干预")
                state.execution.needs_human_review = True
                state.errors.error_source = PipelineNode.AUDIT_QUALITY

        except Exception as e:
            print_log_exception()
            error_msg = f"质量审查异常: {e!s}"
            error(error_msg)
            state.errors.error = error_msg
            state.errors.error_messages.append(error_msg)

            state.execution.current_node = PipelineNode.AUDIT_QUALITY
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.errors.error_source = PipelineNode.AUDIT_QUALITY

            state.domain.audit_report = self._create_fallback_audit_report(state)

        return state

    # ======================== 连续性检查节点 ========================

    def continuity_check_node(self, state: WorkflowState) -> WorkflowState:
        """
        连续性守护节点

        职责：
        1. 检查所有阶段的连续性（视觉、角色、场景、动作）
        2. 识别连续性问题的来源阶段
        3. 生成修复方案并触发重试

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        # 更新状态：开始检查
        self._update_task_progress(state.input.task_id, PlanStage.CONTINUITY_START, 0)

        try:
            # 初始化或获取重试计数
            if not hasattr(state.domain, "continuity_retry_count"):
                state.domain.continuity_retry_count = 0
            if not hasattr(state.domain, "max_continuity_retries"):
                state.domain.max_continuity_retries = 3

            # 重置上一轮修复标记，避免历史状态影响本次决策
            state.domain.needs_continuity_repair = False

            # 历史轮次作为本轮检查的上下文（State 为准，避免记忆层键值检索失效）
            previous_rounds = list(state.domain.continuity_rounds)[-5:]
            historical_context = {
                "previous_rounds": previous_rounds,
            }

            # 1. 收集所有阶段的输出
            continuity_context = {
                "parsed_script": state.domain.parsed_script,
                "shot_sequence": state.domain.shot_sequence,
                "fragment_sequence": state.domain.fragment_sequence,
                "instructions": state.domain.instructions,
                "historical_context": historical_context,
            }

            # 更新状态：检查中
            self._update_task_progress(
                state.input.task_id, PlanStage.CONTINUITY_CHECKING, 50
            )

            # 2. 执行连续性检查（快照 + 契约锚点 + 风格守护）
            style_anchor = (
                getattr(state.domain.contract, "style_anchor", None)
                if state.domain.contract
                else None
            )
            self.style_guardian.initialize_style(
                state.domain.parsed_script, style_anchor
            )
            snapshot = self.checker.take_snapshot(continuity_context)
            debug(
                f"连续性快照已记录: {snapshot.snapshot_id}, "
                f"累计={len(self.checker.timeline.snapshots)}"
            )
            check_result = self._check_continuity(
                continuity_context, state.domain.contract
            )
            self.checker.check_style_drift_with_guardian(
                continuity_context, self.style_guardian, check_result
            )
            check_result.metadata["snapshot"] = {
                "snapshot_id": snapshot.snapshot_id,
                "timestamp": snapshot.timestamp,
                "snapshot_count": len(self.checker.timeline.snapshots),
                "latest": self.checker.timeline.get_latest_snapshot() is not None,
            }

            # 更新状态：检查完成
            self._update_task_progress(
                state.input.task_id, PlanStage.CONTINUITY_COMPLETE, 100
            )
            self._complete_stage(
                state.input.task_id,
                PlanStage.CONTINUITY_COMPLETE,
                {
                    "passed": check_result.passed,
                    "total_issues": check_result.total_issues,
                    "retry_count": state.domain.continuity_retry_count,
                },
            )

            # 3. 分析问题来源（通过时问题列表为空）
            issues_by_stage = self._analyze_continuity_issues(
                check_result.issues, continuity_context
            )
            stage_counts = {
                stage.value: len(issues) for stage, issues in issues_by_stage.items()
            }

            # 4. 如果没有问题，记录本轮通过结果并清理历史状态
            if check_result.passed and check_result.total_issues == 0:
                debug("连续性检查通过")
                self._record_continuity_round(
                    state,
                    build_round_record(
                        check_result,
                        round_index=state.domain.continuity_retry_count + 1,
                        retry_count=state.domain.continuity_retry_count,
                        max_retries=state.domain.max_continuity_retries,
                        phase="passed",
                        issues_by_stage=stage_counts,
                        contract_violations=state.domain.contract_violations,
                    ),
                )
                state.domain.continuity_passed = True
                # 清理上一轮问题，避免决策误读历史结果触发重复修复
                state.domain.continuity_issues = []
                state.domain.needs_continuity_repair = False
                state.execution.current_stage = AgentStage.CONTINUITY
                state.domain.continuity_retry_count = 0
                return state

            # 5. 获取问题列表
            continuity_issues = check_result.issues
            state.domain.continuity_passed = False
            state.domain.continuity_issues = continuity_issues

            # 使用知识库检索历史解决方案
            if (
                self.knowledge_manager
                and self.knowledge_manager.is_script_kb_available()
            ):
                enhanced_issues = []
                for issue in continuity_issues:
                    # 按问题关联的角色/场景锚点召回历史解决方案
                    anchor_query = build_issue_anchor_query(
                        issue,
                        state.domain.fragment_sequence,
                        state.domain.shot_sequence,
                        state.domain.contract,
                    )
                    if not anchor_query:
                        anchor_query = getattr(issue, "description", str(issue))
                    similar_scenes = self.knowledge_manager.search_similar_scene(
                        anchor_query, script_id=state.input.script_id, top_k=2
                    )
                    if similar_scenes:
                        if hasattr(issue, "historical_solutions"):
                            issue.historical_solutions = similar_scenes
                    enhanced_issues.append(issue)
                state.domain.continuity_issues = enhanced_issues
                info("已使用知识库检索历史连续性解决方案")

            warning(
                f"发现 {len(continuity_issues)} 个连续性问题，分布在: {[s.name for s in issues_by_stage]}, "
                f"重试次数: {state.domain.continuity_retry_count}/{state.domain.max_continuity_retries}"
            )

            # 仅对声明可自动修复的问题生成修复参数，避免无解问题反复重试
            repairable_by_stage = {
                stage: [i for i in issues if getattr(i, "auto_fixable", True)]
                for stage, issues in issues_by_stage.items()
            }
            repairable_by_stage = {
                stage: stage_issues
                for stage, stage_issues in repairable_by_stage.items()
                if stage_issues
            }
            if not repairable_by_stage:
                # 记录本轮结论，避免报告误判为“未检查”
                warning("连续性问题均不支持自动修复，跳过自动重试")
                self._record_continuity_round(
                    state,
                    build_round_record(
                        check_result,
                        round_index=state.domain.continuity_retry_count + 1,
                        retry_count=state.domain.continuity_retry_count,
                        max_retries=state.domain.max_continuity_retries,
                        phase="unfixable_skipped",
                        issues_by_stage=stage_counts,
                        contract_violations=state.domain.contract_violations,
                    ),
                )
                state.domain.needs_continuity_repair = False
                state.execution.current_stage = AgentStage.CONTINUITY
                return state

            # 6. 检查重试限制
            if (
                state.domain.continuity_retry_count
                < state.domain.max_continuity_retries
            ):
                # 7. 生成修复参数并触发重试（契约锚点驱动）
                contract_violations_by_stage = group_violations_by_stage(
                    state.domain.contract_violations
                )
                repair_entries = []
                for stage, issues in repairable_by_stage.items():
                    repair_params = self._create_continuity_repair_params(
                        issues,
                        stage,
                        state.domain.contract,
                    )
                    # 契约违规项与连续性问题合并，保证 Repairer 按契约修复
                    violations = contract_violations_by_stage.get(stage) or []
                    if violations:
                        # T-114：剧本真实角色补登记后即收敛，只向修复器下发幻觉角色
                        remaining = resolve_script_character_violations(
                            violations,
                            state.domain.contract,
                            state.domain.parsed_script,
                        )
                        contract_violations_by_stage[stage] = remaining
                        violations = remaining
                    if violations:
                        contract_params = build_contract_repair_params(
                            violations,
                            stage,
                            state.domain.contract,
                            state.domain.shot_sequence,
                            state.domain.parsed_script,
                        )
                        repair_params = merge_repair_params(
                            repair_params, contract_params
                        )
                    if repair_params:
                        state.domain.repair_params[stage] = repair_params
                        repair_entries.extend(
                            build_repair_entries(
                                {stage: repair_params},
                                contract_violations_by_stage,
                            )
                        )
                    info(
                        f"为阶段 {stage.value} 生成连续性修复参数，共{len(issues)}个问题"
                    )

                # 记录本轮检查与修复动作，供连续性报告使用
                self._record_continuity_round(
                    state,
                    build_round_record(
                        check_result,
                        round_index=state.domain.continuity_retry_count + 1,
                        retry_count=state.domain.continuity_retry_count,
                        max_retries=state.domain.max_continuity_retries,
                        phase="needs_repair",
                        issues_by_stage=stage_counts,
                        repairs=repair_entries,
                        repair_stages=[stage.value for stage in repairable_by_stage],
                        contract_violations=state.domain.contract_violations,
                    ),
                )

                # 标记需要重试
                state.domain.continuity_retry_count += 1
                state.domain.needs_continuity_repair = True
                state.errors.error_source = PipelineNode.CONTINUITY_CHECK

                info(
                    f"连续性修复重试 ({state.domain.continuity_retry_count}/{state.domain.max_continuity_retries})"
                )

                return self._route_to_fix_stage(state, repairable_by_stage)
            else:
                error(
                    f"连续性修复重试次数超限: {state.domain.continuity_retry_count}/{state.domain.max_continuity_retries}"
                )
                self._record_continuity_round(
                    state,
                    build_round_record(
                        check_result,
                        round_index=state.domain.continuity_retry_count + 1,
                        retry_count=state.domain.continuity_retry_count,
                        max_retries=state.domain.max_continuity_retries,
                        phase="retry_exhausted",
                        issues_by_stage=stage_counts,
                        contract_violations=state.domain.contract_violations,
                    ),
                )
                state.execution.needs_human_review = True
                state.errors.error_source = PipelineNode.CONTINUITY_CHECK
                state.execution.current_stage = AgentStage.CONTINUITY

        except Exception as e:
            error(f"连续性守护节点异常: {e}")
            print_log_exception()
            error_msg = f"连续性检查失败: {e!s}"
            error(error_msg)
            state.errors.error = error_msg
            state.errors.error_messages.append(error_msg)

            state.execution.current_node = PipelineNode.CONTINUITY_CHECK
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.errors.error_source = PipelineNode.CONTINUITY_CHECK

            state.domain.audit_report = self._create_fallback_audit_report(state)

        return state

    # ======================== 错误处理节点 ========================

    def error_handler_node(self, graph_state: WorkflowState) -> WorkflowState:
        """
        错误处理节点 - 处理工作流中的错误和异常

        Args:
            graph_state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        error_time = time.time()

        if not graph_state.errors.error_messages:
            graph_state.errors.error_messages = [
                "未知错误：进入错误处理节点但没有错误信息"
            ]
            warning("错误处理节点没有接收到错误信息")

        recent_errors = (
            graph_state.errors.error_messages[-5:]
            if len(graph_state.errors.error_messages) > 5
            else graph_state.errors.error_messages
        )
        error_analysis = self._analyze_errors(recent_errors)

        info(f"进入错误处理节点，错误分析: {error_analysis}")

        recovery_action = self._determine_recovery_action(error_analysis, graph_state)

        error_details = {
            "timestamp": error_time,
            "recent_errors": recent_errors,
            "error_analysis": error_analysis,
            "recovery_action": recovery_action,
            "current_node": graph_state.execution.current_node,
            "global_loops": graph_state.execution.global_current_loops,
            "retry_count": getattr(graph_state, "total_retries", 0),
        }

        graph_state.errors.error_handling_history.append(error_details)

        if len(graph_state.errors.error_handling_history) > 10:
            graph_state.errors.error_handling_history = (
                graph_state.errors.error_handling_history[-10:]
            )

        self._execute_recovery_action(recovery_action, graph_state, error_analysis)

        graph_state.execution.current_node = PipelineNode.ERROR_HANDLER
        graph_state.execution.current_stage = AgentStage.ERROR_HANDLER

        processing_time = time.time() - error_time
        info(
            f"错误处理完成，采取行动: {recovery_action}，耗时: {processing_time:.2f}秒"
        )

        return graph_state

    # ======================== 结果生成节点 ========================

    def generate_output_node(self, state: WorkflowState) -> WorkflowState:
        """
        结果生成节点

        功能：组装最终输出结果

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        debug("进入生成输出节点")
        self._update_task_progress(state.input.task_id, PlanStage.OUTPUT_START, 0)

        try:
            registry = getattr(self, "plugin_registry", None)
            if registry is not None and registry.has_enhancers("after"):
                state.snapshot()
                apply_after_workflow(registry, state)
            snapshot = state.snapshot()
            domain = snapshot.domain
            quality_gate = None
            if domain.audit_report:
                quality_gate = domain.audit_report.metadata.get("quality_gate")
            warnings = self._build_output_warnings(snapshot)
            # 阻断片段在最终产物中显式声明，避免下游把“成功返回”理解成全部可执行
            blocked_fragments = [
                str(item.get("fragment_id"))
                for item in warnings
                if item.get("type") == "blocked_fragment" and item.get("fragment_id")
            ]
            blocked_set = set(blocked_fragments)
            executable_fragments = [
                fragment.fragment_id
                for fragment in domain.film_plan.fragments
                if fragment.fragment_id not in blocked_set
            ]
            # 最终输出必须通过共享契约校验，插件增强后的结果同样适用
            require_valid_film_plan(domain.film_plan)
            film_plan = domain.film_plan.model_dump(mode="json", by_alias=True)

            output_data = {
                "task_id": snapshot.input.task_id,
                "film_plan": film_plan,
                "script_analysis": domain.parsed_script.model_dump(mode="json")
                if domain.parsed_script
                else None,
                "shot_sequence": domain.shot_sequence.model_dump(mode="json")
                if domain.shot_sequence
                else None,
                "fragment_sequence": domain.fragment_sequence.model_dump(mode="json")
                if domain.fragment_sequence
                else None,
                "instructions": domain.instructions.model_dump(mode="json")
                if domain.instructions
                else None,
                "audit_report": domain.audit_report.model_dump(mode="json")
                if domain.audit_report
                else None,
                "continuity_issues": domain.continuity_issues,
                "consistency_contract": domain.contract.to_dict()
                if domain.contract
                else None,
                "asset_generation": domain.asset_report,
                "asset_plan": domain.asset_plan,
                "asset_manifest": domain.asset_manifest,
                "warnings": warnings,
                "metadata": {
                    "quality_gate": quality_gate,
                    "domain_schema": "film-plan-v1",
                    "film_plan_revision": domain.film_plan.revision,
                    "execution_readiness": {
                        "is_fully_executable": not blocked_fragments,
                        "executable_fragments": executable_fragments,
                        "blocked_fragments": blocked_fragments,
                    },
                },
                "created_at": datetime.now().isoformat(),
                "completed_at": datetime.now().isoformat(),
                "status": "completed",
            }

            state.output.final_output = output_data
            state.execution.current_stage = AgentStage.END
            state.execution.current_node = PipelineNode.GENERATE_OUTPUT

            self._update_task_progress(
                state.input.task_id, PlanStage.OUTPUT_GENERATING, 50
            )

            self.output_writer.save_all_reports(state)

            self._update_task_progress(state.input.task_id, PlanStage.COMPLETE, 100)
            self._complete_stage(
                state.input.task_id, PlanStage.COMPLETE, {"status": "completed"}
            )

            # 任务完成，清理该任务的记忆
            self._memory.clear_script(state.input.script_id)

            # 清理所有智能体状态
            self.script_parser.clear_all_state()
            self.shot_segmenter.clear_all_state()
            self.video_splitter.clear_all_state()
            self.prompt_converter.clear_all_state()

            state.domain.continuity_issues = []

            info(
                f"生成输出完成，数据大小: {len(str(output_data))} 字符，阶段更新为 END"
            )

        except PluginError as e:
            error(f"插件增强输出失败: {e!s}")
            state.output.set_failed(str(e))
            state.errors.error_messages.append(f"插件增强输出失败: {e!s}")
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.execution.current_node = PipelineNode.GENERATE_OUTPUT
            state.errors.error_source = PipelineNode.GENERATE_OUTPUT
            raise
        except Exception as e:
            error(f"生成输出时出错: {e!s}")
            print_log_exception()
            state.errors.error_messages.append(f"生成输出失败: {e!s}")
            state.execution.current_stage = AgentStage.ERROR_HANDLER
            state.execution.current_node = PipelineNode.GENERATE_OUTPUT
            state.errors.error_source = PipelineNode.GENERATE_OUTPUT

        return state

    # ======================== 人工干预节点 ========================

    def human_intervention_node(self, state: WorkflowState) -> WorkflowState:
        """
        人工干预节点

        功能：暂停流程等待人工输入

        Args:
            state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        state.execution.current_stage = AgentStage.HUMAN_INTERVENTION
        state.execution.current_node = PipelineNode.HUMAN_INTERVENTION

        if state.execution.needs_human_review:
            info(f"进入人工干预节点，任务ID: {state.input.task_id}")
            workflow_logger = getattr(self, "workflow_logger", None)
            if workflow_logger is not None:
                workflow_logger.log_human_intervention(
                    PipelineNode.HUMAN_INTERVENTION.value,
                    reason="workflow_requires_human_decision",
                )

            # 检查是否设置了自动继续标志（用于自动化测试）
            auto_continue = getattr(
                state.config, "auto_continue_on_human_intervention", False
            )

            if auto_continue:
                # 自动继续模式
                warning("人工干预自动继续模式已启用，跳过等待")
                state.execution.human_feedback = {
                    "decision": "CONTINUE",
                    "timeout": False,
                    "auto_decision": True,
                    "reason": "auto_continue_enabled",
                    "timestamp": time.time(),
                    "raw_input": "AUTO_CONTINUE",
                }
            elif self.human_decision_port is not None:
                # 暂停/恢复协议：端口无法立即决策时抛出 HumanApprovalRequired，
                # 由任务层把任务置为 waiting；恢复后节点重新执行并返回审批结果。
                payload = self.human_decision_port.request_decision(
                    self._build_human_approval_context(state)
                )
                state = self._apply_human_decision(state, payload)
            else:
                # 同步社区路径：使用控制台交互
                try:
                    # 调用 HumanIntervention 实例，它会显示控制台提示并等待输入
                    state = self.human_intervention(state)
                except Exception as e:
                    error(f"人工干预执行失败: {e}")
                    # 发生异常时使用默认继续
                    state.execution.human_feedback = {
                        "decision": "CONTINUE",
                        "timeout": True,
                        "auto_decision": True,
                        "reason": f"error: {e!s}",
                        "timestamp": time.time(),
                        "raw_input": "AUTO_CONTINUE",
                    }

            state.execution.needs_human_review = False
            decision = state.execution.human_feedback.get("decision", "CONTINUE")
            info(f"人工干预完成，决策: {decision}")
        else:
            warning("进入人工干预节点但不需要人工审查，使用默认继续")
            state.execution.human_feedback = {
                "decision": "CONTINUE",
                "timeout": False,
                "auto_decision": True,
                "timestamp": time.time(),
                "raw_input": "AUTO_CONTINUE",
            }

        return state

    def _build_human_approval_context(self, state: WorkflowState) -> dict[str, Any]:
        """构造可供外部审批的上下文摘要。"""
        audit = state.domain.audit_report
        audit_status = getattr(audit, "status", None)
        stage = state.execution.current_stage
        step_id = getattr(state.execution.current_node, "name", None) or str(
            state.execution.current_node or "HUMAN_INTERVENTION"
        )
        task_id = state.input.task_id
        asset_plan = state.domain.asset_plan or {}
        return {
            # 简化 HITL 协议：稳定标识用于阻止旧响应覆盖新的干预
            "intervention_id": f"{task_id}:{step_id}",
            "execution_id": task_id,
            "step_id": step_id,
            "request_type": "APPROVAL",
            "task_id": task_id,
            "script_id": state.input.script_id,
            "stage": getattr(stage, "name", str(stage) if stage else None),
            "error_messages": list(state.errors.error_messages[-3:]),
            "audit_status": getattr(audit_status, "value", audit_status),
            "continuity_issues": len(state.domain.continuity_issues or []),
            "assets": asset_plan.get("assets", []),
        }

    def _apply_human_decision(
        self, state: WorkflowState, payload: Any
    ) -> WorkflowState:
        """把外部审批结果标准化后写入工作流状态。"""
        if not isinstance(payload, dict):
            payload = {"decision": payload}
        payload = normalize_human_response(payload)

        decision = self.human_intervention.converter.normalize_input(
            payload.get("decision", "CONTINUE")
        )
        asset_edits = payload.get("asset_edits") or []
        if not isinstance(asset_edits, list):
            warning("人工审批返回的 asset_edits 不是列表，已忽略")
            asset_edits = []
        edits = [edit for edit in asset_edits if isinstance(edit, dict)]
        if decision == "EDIT_ASSET" and not edits:
            warning("人工选择编辑资产但未提供有效编辑，回退为继续流程")
            decision = "CONTINUE"

        state.execution.human_feedback = {
            "decision": decision,
            "timeout": False,
            "auto_decision": bool(payload.get("auto_decision", False)),
            "timestamp": time.time(),
            "raw_input": payload.get("raw_input") or decision,
            "asset_edits": edits,
            "intervention_id": payload.get("intervention_id"),
            "response_type": payload.get("response_type") or decision,
        }
        if edits:
            state.execution.asset_prompt_edits.extend(edits)
        return state

    # ======================== 循环检查节点 ========================

    def loop_check_node(self, graph_state: WorkflowState) -> WorkflowState:
        """
        循环检查节点 - 检查节点循环次数并记录状态

        Args:
            graph_state: 工作流状态

        Returns:
            更新后的工作流状态
        """
        current_node = graph_state.execution.current_node or None

        # 循环计数由各阶段决策函数统一维护，这里只读取快照，避免重复自增
        current_node_loops = graph_state.execution.node_current_loops.get(
            current_node, 0
        )

        node_max_loops = graph_state.execution.node_max_loops.get(current_node, 3)

        info(
            f"节点循环检查: 节点={current_node}, "
            f"节点循环={current_node_loops}/{node_max_loops}, "
            f"全局循环={graph_state.execution.global_current_loops}/{graph_state.execution.global_max_loops}"
        )

        if current_node_loops > node_max_loops:
            graph_state.execution.node_loop_exceeded[current_node] = True
            error(
                f"节点 '{current_node}' 循环次数超过限制: {current_node_loops}/{node_max_loops}"
            )

            graph_state.errors.error_messages.append(
                f"节点 '{current_node}' 循环次数超过限制 ({current_node_loops}/{node_max_loops})"
            )

        if (
            graph_state.execution.global_current_loops
            > graph_state.execution.global_max_loops
        ):
            graph_state.execution.global_loop_exceeded = True
            error(
                f"全局循环次数超过限制: {graph_state.execution.global_current_loops}/{graph_state.execution.global_max_loops}"
            )

            graph_state.errors.error_messages.append(
                f"全局循环次数超过限制 ({graph_state.execution.global_current_loops}/{graph_state.execution.global_max_loops})"
            )

        elif current_node_loops >= node_max_loops * 0.8:
            if not graph_state.execution.loop_warning_issued:
                graph_state.execution.loop_warning_issued = True
                warning(
                    f"节点 '{current_node}' 循环次数接近限制: {current_node_loops}/{node_max_loops}"
                )

        graph_state.execution.node_loop_details.append(
            {
                "node": current_node,
                "node_loop": current_node_loops,
                "global_loop": graph_state.execution.global_current_loops,
                "timestamp": time.time(),
            }
        )

        graph_state.execution.last_node = current_node

        return graph_state

    # =============================================== 私有方法 ===============================================

    async def _wait_for_human_with_timeout(self, timeout: int) -> dict | None:
        """
        等待人工输入（带超时）- 保留作为备用接口

        注意：当前版本中，人工干预通过 HumanIntervention 类的同步方法实现，
        此方法保留仅用于可能的未来扩展。

        Args:
            timeout: 超时时间（秒）

        Returns:
            人工输入结果，超时返回 None
        """
        # 此方法已废弃，实际人工干预由 human_intervention_node 中的
        # self.human_intervention(state) 处理
        debug(f"_wait_for_human_with_timeout 被调用但未实现，timeout={timeout}")
        return None

    def _create_fallback_audit_report(self, state: WorkflowState) -> QualityAuditReport:
        """
        创建回退报告（当审查异常时）

        Args:
            state: 工作流状态

        Returns:
            质量审查报告
        """
        return QualityAuditReport(
            project_info={
                "title": getattr(state.domain.instructions, "project_info", {}).get(
                    "title", "未知项目"
                ),
                "fragment_count": len(state.domain.instructions.fragments)
                if state.domain.instructions
                else 0,
                "total_duration": getattr(
                    state.domain.instructions, "project_info", {}
                ).get("total_duration", 0.0),
            },
            status=AuditStatus.FAILED,
            checks=[],
            violations=[],
            stats={"error": "audit_exception", "message": state.errors.error},
            score=0.0,
        )

    def _analyze_errors(self, error_list: list[str]) -> dict[str, Any]:
        """
        分析错误列表，分类错误类型

        Args:
            error_list: 错误信息列表

        Returns:
            错误分析结果字典
        """
        analysis = {
            "total_errors": len(error_list),
            "error_types": {},
            "most_common_error": "",
            "suggested_action": "unknown",
            "can_recover": True,
        }

        if not error_list:
            return analysis

        error_categories = {
            "network": [
                "network",
                "timeout",
                "connection",
                "socket",
                "http",
                "request",
            ],
            "validation": ["validation", "invalid", "format", "type", "value"],
            "resource": ["memory", "disk", "cpu", "resource", "out of"],
            "configuration": ["configuration", "config", "parameter", "setting"],
            "business": ["业务", "逻辑", "规则", "requirement", "business"],
            "external": ["api", "external", "third", "service", "dependency"],
            "system": ["system", "os", "kernel", "fatal", "critical", "segmentation"],
            "data": ["data", "corrupt", "missing", "empty", "null"],
            "loop": ["循环", "loop", "exceeded", "超过限制"],
            "auth": [
                "401",
                "unauthorized",
                "authentication",
                "api-key",
                "apikey",
                "invalid api",
            ],
            "unknown": ["unknown", "未定义", "不明"],
        }

        type_counts = {category: 0 for category in error_categories}

        for error_msg in error_list:
            error_msg_lower = error_msg.lower()
            matched = False

            for category, keywords in error_categories.items():
                for keyword in keywords:
                    if keyword in error_msg_lower:
                        type_counts[category] += 1
                        matched = True
                        break
                if matched:
                    break

            if not matched:
                type_counts["unknown"] += 1

        if type_counts:
            most_common = max(type_counts.items(), key=lambda x: x[1])
            analysis["most_common_error"] = most_common[0]
            analysis["error_types"] = {k: v for k, v in type_counts.items() if v > 0}

        if type_counts.get("system", 0) > 0 or type_counts.get("fatal", 0) > 0:
            analysis["suggested_action"] = "abort"
            analysis["can_recover"] = False
        elif type_counts.get("auth", 0) > 0 or type_counts.get("loop", 0) > 0:
            analysis["suggested_action"] = "human_intervention"
            analysis["can_recover"] = False
        elif type_counts.get("resource", 0) > 0:
            analysis["suggested_action"] = "retry_with_delay"
        elif type_counts.get("network", 0) > 0:
            analysis["suggested_action"] = "retry"
        elif type_counts.get("validation", 0) > 0 or type_counts.get("data", 0) > 0:
            analysis["suggested_action"] = "repair"
        else:
            analysis["suggested_action"] = "retry"

        return analysis

    def _determine_recovery_action(
        self, error_analysis: dict[str, Any], state: WorkflowState
    ) -> str:
        """
        根据错误分析和当前状态确定恢复行动

        Args:
            error_analysis: 错误分析结果
            state: 当前工作流状态

        Returns:
            恢复行动类型
        """
        if state.execution.workflow_start_time:
            elapsed_time = time.time() - state.execution.workflow_start_time
            if elapsed_time > 1800:
                warning(f"工作流执行超时: {elapsed_time:.1f}秒，超过30分钟限制")
                return "abort"

        if state.execution.global_loop_exceeded:
            return "abort"

        current_node = state.execution.current_node
        if current_node and state.execution.node_loop_exceeded.get(current_node, False):
            return "human_intervention"

        total_retries = len(state.errors.error_handling_history)
        max_allowed_retries = 3

        if total_retries >= max_allowed_retries:
            return "human_intervention"

        suggested_action = error_analysis.get("suggested_action", "retry")

        if suggested_action == "retry":
            recent_retries = sum(
                1
                for h in state.errors.error_handling_history[-3:]
                if h.get("recovery_action") == "retry"
            )
            if recent_retries >= 2:
                return "retry_with_delay"
            return "retry"

        elif suggested_action == "repair":
            return "repair_with_adjustment"

        elif suggested_action == "abort":
            return "abort"

        elif suggested_action == "human_intervention":
            return "human_intervention"

        else:
            return "retry_with_delay"

    def _execute_recovery_action(
        self, action: str, state: WorkflowState, error_analysis: dict[str, Any]
    ) -> None:
        """
        执行具体的恢复行动

        Args:
            action: 恢复行动类型
            state: 工作流状态（会被修改）
            error_analysis: 错误分析结果
        """
        info(f"执行恢复行动: {action}")

        if action == "retry":
            state.errors.error_messages = state.errors.error_messages[-3:]
            info("准备重试：清理错误信息，保持原状态")

        elif action == "retry_with_delay":
            state.errors.error_messages = state.errors.error_messages[-3:]

            if not hasattr(state.execution, "recovery_flags"):
                state.execution.recovery_flags = {}
            state.execution.recovery_flags["need_delay"] = True
            state.execution.recovery_flags["delay_seconds"] = 5

            warning("检测到连续错误，将在重试前延迟5秒")

        elif action == "repair":
            state.errors.error_messages = state.errors.error_messages[-3:]

            if not hasattr(state.execution, "recovery_flags"):
                state.execution.recovery_flags = {}

            state.execution.recovery_flags["need_repair"] = True
            state.execution.recovery_flags["repair_type"] = error_analysis.get(
                "most_common_error", "general"
            )

            if error_analysis.get("most_common_error") == "validation":
                state.execution.recovery_flags["adjust_validation"] = True
            elif error_analysis.get("most_common_error") == "configuration":
                state.execution.recovery_flags["adjust_config"] = True

            info(f"准备修复：错误类型={error_analysis.get('most_common_error')}")

        elif action == "repair_with_adjustment":
            state.errors.error_messages = state.errors.error_messages[-3:]

            if not hasattr(state.execution, "recovery_flags"):
                state.execution.recovery_flags = {}

            state.execution.recovery_flags["need_repair"] = True
            state.execution.recovery_flags["need_adjustment"] = True

            common_error = error_analysis.get("most_common_error", "")
            if common_error == "network":
                state.execution.recovery_flags["adjust_timeout"] = True
                state.execution.recovery_flags["timeout_multiplier"] = 1.5
            elif common_error == "resource":
                state.execution.recovery_flags["reduce_load"] = True
                state.execution.recovery_flags["batch_size"] = 0.5

            warning(f"准备修复并调整参数：{common_error}")

        elif action == "human_intervention":
            state.execution.needs_human_review = True

            if not hasattr(state.execution, "human_intervention_info"):
                state.execution.human_intervention_info = {}

            state.execution.human_intervention_info["reason"] = (
                "自动恢复失败，需要人工决策"
            )
            state.execution.human_intervention_info["error_summary"] = error_analysis
            state.execution.human_intervention_info["suggested_actions"] = [
                "retry_with_adjusted_params",
                "skip_current_stage",
                "abort_process",
            ]

            warning("错误需要人工干预：自动恢复失败")

        elif action == "abort":
            state.errors.error_messages.append("流程被中止：无法恢复的错误")

            if not hasattr(state.execution, "recovery_flags"):
                state.execution.recovery_flags = {}
            state.execution.recovery_flags["should_abort"] = True

            error("流程中止：无法恢复的错误")

        else:
            warning(f"未知恢复行动: {action}，使用默认重试")
            state.errors.error_messages = state.errors.error_messages[-3:]

    # ======================== 连续性节点私有方法 ========================

    def _check_continuity(
        self, context: dict[str, Any], contract: Any = None
    ) -> ContinuityCheckResult:
        """
        执行连续性检查

        Args:
            context: 包含各阶段输出的上下文
            contract: 全局一致性契约（存在时走契约校验主链）

        Returns:
            ContinuityCheckResult: 连续性检查结果对象
        """
        info("开始执行连续性检查...")

        result: ContinuityCheckResult
        if contract is not None:
            result = self.checker.check_with_contract(context, contract)
        else:
            result = self.checker.check_all_continuity(context)

        summary = result.get_summary()
        info(
            f"连续性检查完成: 通过={summary['passed']}, "
            f"问题总数={summary['total_issues']}, "
            f"严重={summary['critical']}, "
            f"主要={summary['major']}, "
            f"中度={summary['moderate']}, "
            f"轻微={summary['minor']}, "
            f"警告={summary['warning']}, "
            f"错误={summary['error']}"
        )

        for issue in result.issues:
            warning(
                f"连续性问题 [{issue.severity.value}]: {issue.type.value} - {issue.description}"
            )
            if issue.suggestion:
                debug(f"  修复建议: {issue.suggestion}")

        return result

    def _analyze_continuity_issues(
        self, issues: list[ContinuityIssue], context: dict
    ) -> dict[PipelineNode, list[ContinuityIssue]]:
        """
        分析连续性问题的来源阶段

        Args:
            issues: ContinuityIssue 列表
            context: 上下文信息

        Returns:
            按阶段分组的问题字典
        """
        issues_by_stage: dict[PipelineNode, list[ContinuityIssue]] = {
            PipelineNode.PARSE_SCRIPT: [],
            PipelineNode.SEGMENT_SHOT: [],
            PipelineNode.SPLIT_VIDEO: [],
            PipelineNode.CONVERT_PROMPT: [],
        }

        for issue in issues:
            if issue.source_stage:
                try:
                    stage = PipelineNode(issue.source_stage)
                    if stage in issues_by_stage:
                        issues_by_stage[stage].append(issue)
                        continue
                except ValueError:
                    pass

            source = self._infer_issue_source(issue.type)
            issues_by_stage[source].append(issue)

        return {k: v for k, v in issues_by_stage.items() if v}

    def _infer_issue_source(self, issue_type: ContinuityIssueType) -> PipelineNode:
        """
        根据问题类型推断来源阶段

        Args:
            issue_type: 问题类型

        Returns:
            来源阶段
        """
        source_mapping = {
            ContinuityIssueType.CHARACTER_MISSING: PipelineNode.SEGMENT_SHOT,
            ContinuityIssueType.CHARACTER_DISAPPEAR: PipelineNode.SEGMENT_SHOT,
            ContinuityIssueType.CHARACTER_APPEARANCE_CHANGE: PipelineNode.CONVERT_PROMPT,
            ContinuityIssueType.SCENE_JUMP: PipelineNode.SEGMENT_SHOT,
            ContinuityIssueType.SCENE_TOO_FREQUENT: PipelineNode.SEGMENT_SHOT,
            ContinuityIssueType.SCENE_INCONSISTENT: PipelineNode.SEGMENT_SHOT,
            ContinuityIssueType.ACTION_BREAK: PipelineNode.SEGMENT_SHOT,
            ContinuityIssueType.STYLE_INCONSISTENT: PipelineNode.CONVERT_PROMPT,
            ContinuityIssueType.STYLE_SUDDEN_CHANGE: PipelineNode.CONVERT_PROMPT,
            ContinuityIssueType.TIME_GAP: PipelineNode.SPLIT_VIDEO,
            ContinuityIssueType.TIME_OVERLAP: PipelineNode.SPLIT_VIDEO,
            ContinuityIssueType.TIME_REVERSE: PipelineNode.SPLIT_VIDEO,
            ContinuityIssueType.PROP_CHANGE: PipelineNode.PARSE_SCRIPT,
            ContinuityIssueType.PROP_DISAPPEAR: PipelineNode.PARSE_SCRIPT,
            ContinuityIssueType.PROP_APPEAR: PipelineNode.PARSE_SCRIPT,
            ContinuityIssueType.LIGHTING_CHANGE: PipelineNode.CONVERT_PROMPT,
            ContinuityIssueType.COLOR_INCONSISTENT: PipelineNode.CONVERT_PROMPT,
        }
        return source_mapping.get(issue_type, PipelineNode.CONVERT_PROMPT)

    def _create_continuity_repair_params(
        self,
        issues: list[ContinuityIssue],
        stage: PipelineNode,
        contract: Any = None,
    ) -> QualityRepairParams:
        """
        创建连续性修复参数

        Args:
            issues: 连续性问题列表
            stage: 目标阶段
            contract: 全局一致性契约（用于注入角色/场景/风格锚点）

        Returns:
            修复参数
        """
        return self.generator.generate_repair_params(issues, stage, contract=contract)

    def _record_continuity_round(
        self, state: WorkflowState, record: dict[str, Any]
    ) -> None:
        """记录单轮连续性检查结果

        报告以 State 为数据源：`continuity_issues` 会在通过后清空，
        而轮次记录需要跨阶段保留，供输出节点生成报告。
        """
        rounds = state.domain.continuity_rounds
        rounds.append(record)
        if len(rounds) > MAX_REPORT_ROUNDS:
            del rounds[:-MAX_REPORT_ROUNDS]

    def _route_to_fix_stage(
        self,
        state: WorkflowState,
        issues_by_stage: dict[PipelineNode, list[ContinuityIssue]],
    ) -> WorkflowState:
        """
        路由到需要修复的阶段

        Args:
            state: 工作流状态
            issues_by_stage: 按阶段分组的问题

        Returns:
            更新后的工作流状态
        """
        stage_priority = [
            PipelineNode.PARSE_SCRIPT,
            PipelineNode.SEGMENT_SHOT,
            PipelineNode.SPLIT_VIDEO,
            PipelineNode.CONVERT_PROMPT,
        ]

        for stage in stage_priority:
            if stage in issues_by_stage:
                info(f"路由到阶段 {stage.value} 进行连续性修复")
                state.execution.current_node = stage

                stage_mapping = {
                    PipelineNode.PARSE_SCRIPT: AgentStage.PARSER,
                    PipelineNode.SEGMENT_SHOT: AgentStage.SEGMENTER,
                    PipelineNode.SPLIT_VIDEO: AgentStage.SPLITTER,
                    PipelineNode.CONVERT_PROMPT: AgentStage.CONVERTER,
                }
                state.execution.current_stage = stage_mapping.get(
                    stage, AgentStage.CONVERTER
                )
                return state

        state.execution.current_node = PipelineNode.CONVERT_PROMPT
        state.execution.current_stage = AgentStage.CONVERTER
        return state

    # ============================= 修复结果核算 =============================

    @staticmethod
    def _artifact_metadata(state: WorkflowState) -> dict[str, dict[str, Any]]:
        """收集可修复产物的 metadata，按产物名索引"""
        artifacts = {
            "script": state.domain.parsed_script,
            "shots": state.domain.shot_sequence,
            "fragments": state.domain.fragment_sequence,
            "prompts": state.domain.instructions,
        }
        return {
            name: artifact.metadata
            for name, artifact in artifacts.items()
            if artifact is not None
            and isinstance(getattr(artifact, "metadata", None), dict)
        }

    def _repair_history_sizes(self, state: WorkflowState) -> dict[str, int]:
        """记录各产物 repair_history 的当前长度，用于统计本轮新增动作"""
        return {
            name: len(metadata.get("repair_history") or [])
            for name, metadata in self._artifact_metadata(state).items()
        }

    def _repair_status_history_sizes(self, state: WorkflowState) -> dict[str, int]:
        """记录各产物 repair_status_history 的当前长度，用于按轮切片"""
        return {
            name: len(metadata.get("repair_status_history") or [])
            for name, metadata in self._artifact_metadata(state).items()
        }

    def _refresh_stage_issues(
        self, state: WorkflowState, nodes: list[PipelineNode]
    ) -> None:
        """修复后对已重算产物重新检测问题并覆盖阶段问题记忆

        审计合并的是 ``issues_<stage>`` 记忆快照；若不重算，已修复的问题会
        在下一轮继续被消费，导致修复空转与审计循环超限。
        """
        detectors = {
            PipelineNode.PARSE_SCRIPT: (
                "parse_script",
                lambda: self.script_parser.detect_issues(
                    state.domain.parsed_script, state.input.raw_script
                ),
            ),
            PipelineNode.SEGMENT_SHOT: (
                "segment_shot",
                lambda: self.shot_segmenter.detect_issues(
                    state.domain.shot_sequence, state.domain.parsed_script
                ),
            ),
            PipelineNode.SPLIT_VIDEO: (
                "split_video",
                lambda: self.video_splitter.detect_issues(
                    state.domain.fragment_sequence, state.domain.shot_sequence
                ),
            ),
            PipelineNode.CONVERT_PROMPT: (
                "convert_prompt",
                lambda: self.prompt_converter.detect_issues(
                    state.domain.instructions, state.domain.fragment_sequence
                ),
            ),
        }
        for node in nodes:
            detector = detectors.get(node)
            if detector is None:
                continue
            stage_key, detect = detector
            try:
                issues = detect() or []
                self.workflow_memory.store_stage_issues(stage_key, issues)
                debug(f"修复后重算阶段问题: {stage_key}, 剩余{len(issues)}个")
            except Exception as e:
                warning(f"修复后重算阶段问题失败: {stage_key}, {e}")

    def _count_new_repair_actions(
        self, state: WorkflowState, history_before: dict[str, int]
    ) -> int:
        """统计本轮修复真实执行的动作数（仅新增 repair_history 的 fixed_issues）"""
        total = 0
        for name, metadata in self._artifact_metadata(state).items():
            history = metadata.get("repair_history") or []
            for entry in history[history_before.get(name, 0) :]:
                try:
                    total += int(entry.get("fixed_issues") or 0)
                except (AttributeError, TypeError, ValueError):
                    continue
        return total

    def _collect_round_repair_statuses(
        self,
        state: WorkflowState,
        history_before: dict[str, int],
        status_history_before: dict[str, int] | None = None,
    ) -> list[str]:
        """收集本轮新增的修复状态序列

        同轮多次记录时保留全部状态，交由聚合按优先级取最严重结论；
        兼容只写 ``repair_status`` 未写状态序列的旧路径。
        """
        status_history_before = status_history_before or {}
        statuses: list[str] = []
        for name, metadata in self._artifact_metadata(state).items():
            history_entries = metadata.get("repair_status_history") or []
            new_statuses = [
                str(entry.get("status") or "")
                for entry in history_entries[status_history_before.get(name, 0) :]
                if isinstance(entry, dict)
            ]
            if not new_statuses and len(
                metadata.get("repair_history") or []
            ) > history_before.get(name, 0):
                legacy_status = str(metadata.get("repair_status") or "")
                if legacy_status:
                    new_statuses = [legacy_status]
            statuses.extend(status for status in new_statuses if status)
        return statuses

    @staticmethod
    def _collect_repair_param_manual_items(report: Any) -> list[dict[str, Any]]:
        """从修复参数重建人工项，用于 manual_required 缺少人工项时兜底"""
        items: list[dict[str, Any]] = []
        for node, params in (report.repair_params or {}).items():
            if not getattr(params, "fix_needed", False):
                continue
            for issue in getattr(params, "issues", []) or []:
                entry = manual_fix_entry(node.value, issue)
                if entry not in items:
                    items.append(entry)
        return items

    def _collect_manual_fix_items(self, state: WorkflowState) -> list[dict[str, Any]]:
        """汇总各产物中不可自动修复、需人工处理的问题项"""
        items: list[dict[str, Any]] = []
        for metadata in self._artifact_metadata(state).values():
            for item in metadata.get("requires_manual_fix") or []:
                if item not in items:
                    items.append(item)
        return items

    def _has_uncovered_repairs(self, state: WorkflowState) -> bool:
        """本阶段产物是否仍有未自动覆盖、需人工处理的问题"""
        for metadata in self._artifact_metadata(state).values():
            if metadata.get("repair_status") == REPAIR_STATUS_PARTIAL:
                return True
            if metadata.get("requires_manual_fix"):
                return True
        return False

    def _build_output_warnings(self, state: WorkflowState) -> list[dict[str, Any]]:
        """组装最终输出 warnings：人工处理项、阻断片段与质量门声明"""
        warnings: list[dict[str, Any]] = list(self._collect_manual_fix_items(state))

        instructions = state.domain.instructions
        route_plan = getattr(instructions, "route_plan", None) if instructions else None
        if isinstance(route_plan, dict):
            blocked_reasons = self._blocked_fragment_reasons(route_plan)
            for fragment_id in route_plan.get("blocked_fragments") or []:
                warnings.append(
                    {
                        "type": "blocked_fragment",
                        "stage": "route_model",
                        "fragment_id": fragment_id,
                        "reason": blocked_reasons.get(
                            fragment_id,
                            "场景锚定无法唯一匹配，片段已阻断，不进入下游渲染队列",
                        ),
                    }
                )

        audit_report = state.domain.audit_report
        gate = (
            (audit_report.metadata or {}).get("quality_gate") if audit_report else None
        )
        if gate and gate.get("status") == REASON_BELOW_THRESHOLD:
            warnings.append(
                {
                    "type": "quality_gate",
                    "stage": "audit",
                    "status": REASON_BELOW_THRESHOLD,
                    "score": gate.get("score"),
                    "reason": "本结果未达入库标准，仅供预览",
                }
            )
        return warnings

    @staticmethod
    def _blocked_fragment_reasons(route_plan: dict[str, Any]) -> dict[str, str]:
        """从路由决策中取每个阻断片段的真实原因（地点冲突/场景锚定）

        阻断只发生在路由阶段，原因写在决策的 warnings 里；最终输出必须带上
        具体原因，避免下游只看到“已阻断”而无法人工修正。

        Args:
            route_plan: 序列化后的路由计划

        Returns:
            dict[str, str]: 片段ID -> 阻断原因
        """
        reasons: dict[str, str] = {}
        for decision in route_plan.get("decisions") or []:
            if not isinstance(decision, dict):
                continue
            fragment_id = str(decision.get("fragment_id") or "")
            warnings = [
                str(message) for message in (decision.get("warnings") or []) if message
            ]
            if fragment_id and warnings:
                reasons[fragment_id] = "；".join(warnings[:2])
        return reasons

    def _recheck_prompt_score(
        self, state: WorkflowState, result: QualityAuditReport
    ) -> float:
        """修复后规则复检评分；复检失败时回退检测分并告警"""
        try:
            fresh_violations = (
                validate_shot_sequence(
                    state.domain.shot_sequence, state.domain.contract
                )
                + validate_fragment_sequence(
                    state.domain.fragment_sequence,
                    state.domain.shot_sequence,
                    state.domain.contract,
                )
                + collect_plan_scene_violations(
                    getattr(state.domain.instructions, "route_plan", None),
                    getattr(state.domain.fragment_sequence, "fragments", None),
                    getattr(state.domain.shot_sequence, "shots", None),
                    state.domain.contract,
                )
            )
            # 与审计节点同口径：只保留修复后仍未收敛的违规项
            merged = merge_violations(None, fresh_violations)
            state.domain.contract_violations = merged
            return float(
                self.quality_auditor.recheck_rule_score(
                    state.domain.instructions,
                    contract=state.domain.contract,
                    contract_violations=merged,
                )
            )
        except Exception as e:
            warning(f"修复后规则复检失败，沿用检测分: {e}")
            return result.detection_score

    # ============================= 节点任务状态管理 =============================

    def _update_task_status(self, task_id: str, status: TaskStatus) -> None:
        """
        更新任务状态

        Args:
            task_id: 任务ID
            status: 任务状态
        """
        try:
            if self.progress_sink:
                self.progress_sink.update_task_status(task_id, status)
        except Exception as e:
            warning(f"更新任务状态失败: {e}")

    def _update_task_progress(
        self,
        task_id: str,
        stage: PlanStage,
        progress: float | None = None,
        details: dict | None = None,
    ) -> None:
        """
        更新任务进度

        Args:
            task_id: 任务ID
            stage: 任务阶段
            progress: 进度百分比
            details: 详细信息
        """
        try:
            if self.progress_sink:
                self.progress_sink.update_progress(task_id, stage, progress, details)
        except Exception as e:
            warning(f"更新任务进度失败: {e}")
            print_log_exception()

    def _complete_stage(
        self, task_id: str, stage: PlanStage, result: dict | None = None
    ) -> None:
        """
        完成阶段

        Args:
            task_id: 任务ID
            stage: 任务阶段
            result: 阶段结果
        """
        try:
            if self.progress_sink:
                self.progress_sink.complete_stage(task_id, stage, result)
        except Exception as e:
            warning(f"完成阶段失败: {e}")
            print_log_exception()
