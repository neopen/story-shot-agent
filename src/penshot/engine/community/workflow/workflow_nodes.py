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

import traceback
from typing import Any

from penshot.agents.common.tools.result_storage_tool import create_result_storage
from penshot.agents.quality_validator.continuity.anchor_recall import (
    build_fragment_anchor_query,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.agents.quality_validator.continuity.continuity_repair_generator import (
    ContinuityRepairGenerator,
)
from penshot.agents.quality_validator.continuity.prompt_style_guardian import (
    PromptStyleGuardian,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.config import get_settings
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.shot_models import ShotSequence
from penshot.core.domain.tasks import TaskStatus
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
from penshot.engine.community.workflow.workflow_audit_nodes import (
    WorkflowAuditNodesMixin,
)
from penshot.engine.community.workflow.workflow_continuity_nodes import (
    WorkflowContinuityNodesMixin,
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
from penshot.engine.community.workflow.workflow_repair_nodes import (
    WorkflowRepairNodesMixin,
)
from penshot.engine.community.workflow.workflow_runtime_nodes import (
    WorkflowRuntimeNodesMixin,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.ports.human import HumanDecisionPort
from penshot.engine.ports.knowledge import (
    EmptyKnowledge,
    KnowledgePort,
    script_namespace,
)
from penshot.logger import debug, error, info, warning
from penshot.plugins import PluginRegistry
from penshot.providers.assets import (
    AssetGeneratorAgent,
    backfill_outfits,
    backfill_usage,
)
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.providers.model_adapter import (
    apply_image_to_video_routing,
    resolve_model_name,
)
from penshot.providers.model_adapter.default_adapter import DefaultModelAdapter
from penshot.providers.model_adapter.model_router import build_route_plan
from penshot.providers.model_adapter.quality_gate import (
    apply_asset_attention_constraints,
    apply_quality_gate,
)
from penshot.utils.log_utils import print_log_exception


class WorkflowNodes(
    WorkflowAuditNodesMixin,
    WorkflowContinuityNodesMixin,
    WorkflowRuntimeNodesMixin,
    WorkflowRepairNodesMixin,
):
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

    def _record_stage_memory(
        self,
        state: WorkflowState,
        *,
        stage: str,
        result: Any,
        metadata: dict[str, Any],
    ) -> None:
        """保存阶段记忆，并同步到领域状态以跨人工审批恢复保留报告数据。"""
        self.workflow_memory.after_stage_completion(
            stage=stage,
            result=result,
            metadata=metadata,
        )
        stats = self.workflow_memory.get_memory_dict(
            f"stats_{stage}", level=MemoryLevel.MEDIUM_TERM, default={}
        )
        issues = self.workflow_memory.get_memory_list(
            f"issues_{stage}", level=MemoryLevel.SHORT_TERM, default=[]
        )
        if stats:
            state.domain.stage_stats[stage] = stats
        state.domain.stage_issues[stage] = list(issues)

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
            self._record_stage_memory(
                state,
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

        except LLMBudgetExceeded:
            raise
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
            self._record_stage_memory(
                state,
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

        except LLMBudgetExceeded:
            raise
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
            self._record_stage_memory(
                state,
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

        except LLMBudgetExceeded:
            raise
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
            # 结构化修复的局部重建：只重新生成 rebuild_scope 命中的片段提示词，
            # 未受影响片段直接沿用旧产物，避免全量 LLM 转换。
            existing_instructions = state.domain.instructions
            repair_state = state.domain.repair_state
            pending_round = repair_state.pending_round or {}
            rebuild_scope = [
                str(ref)
                for ref in (pending_round.get("rebuild_scope") or [])
                if str(ref).startswith("frag_")
            ]
            local_scope = (
                set(rebuild_scope)
                if (
                    pending_round.get("status") == "applied"
                    and rebuild_scope
                    and existing_instructions is not None
                    and getattr(existing_instructions, "fragments", None)
                    and state.domain.fragment_sequence is not None
                )
                else set()
            )
            scoped_sequence = None
            if local_scope:
                scoped_fragments = [
                    fragment
                    for fragment in state.domain.fragment_sequence.fragments
                    if fragment.id in local_scope
                ]
                if scoped_fragments:
                    scoped_sequence = state.domain.fragment_sequence.model_copy(
                        update={
                            "fragments": scoped_fragments,
                            "stats": {},
                        }
                    )

            worked_instructions = None
            if scoped_sequence is not None:
                try:
                    if state.domain.contract:
                        regenerated = (
                            self.prompt_converter.process_with_style_consistency(
                                scoped_sequence,
                                state.domain.parsed_script,
                                state.domain.contract,
                            )
                        )
                    else:
                        regenerated = self.prompt_converter.process(
                            scoped_sequence,
                            parsed_script=state.domain.parsed_script,
                        )
                    if regenerated is not None and getattr(
                        regenerated, "fragments", None
                    ):
                        regenerated_by_id = {
                            item.fragment_id: item for item in regenerated.fragments
                        }
                        merged = existing_instructions.model_copy(deep=True)
                        merged_fragments = []
                        for old in merged.fragments:
                            replacement = regenerated_by_id.get(old.fragment_id)
                            if (
                                replacement is not None
                                and old.fragment_id in local_scope
                            ):
                                merged_fragments.append(
                                    replacement.model_copy(deep=True)
                                )
                            else:
                                merged_fragments.append(old)
                        merged.fragments = merged_fragments
                        worked_instructions = merged
                        info(
                            f"结构化修复局部重建提示词: "
                            f"scope={sorted(local_scope)}, "
                            f"regenerated={len(regenerated_by_id)}"
                        )
                except LLMBudgetExceeded:
                    raise
                except Exception as exc:
                    warning(f"局部重建提示词失败，回退全量转换: {exc}")
                    worked_instructions = None

            if worked_instructions is not None:
                instructions = worked_instructions
            elif state.domain.contract:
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

            if not instructions:
                raise RuntimeError("提示词转换返回空结果")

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
            self._record_stage_memory(
                state,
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

        except LLMBudgetExceeded:
            raise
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
                adapted_packages, asset_plan, instructions=instructions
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
