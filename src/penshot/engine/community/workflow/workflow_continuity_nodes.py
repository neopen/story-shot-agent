"""连续性检查节点及跨阶段连续性修复路由方法，由 WorkflowNodes 组合复用。"""

from typing import Any

from penshot.agents.quality_validator.continuity.anchor_recall import (
    build_issue_anchor_query,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssue,
    ContinuityIssueType,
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
    resolve_script_character_violations,
)
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_models import (
    QualityRepairParams,
)
from penshot.engine.community.workflow.workflow_base_nodes import (
    WorkflowBaseNodesMixin,
)
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import debug, error, info, warning
from penshot.utils.log_utils import print_log_exception


class WorkflowContinuityNodesMixin(WorkflowBaseNodesMixin):
    """连续性检查节点及跨阶段连续性修复路由方法，由 WorkflowNodes 组合复用。"""

    # 依赖由 WorkflowNodes.__init__ 注入；提供默认值以支持测试/恢复的部分初始化场景
    checker: Any = None
    generator: Any = None
    style_guardian: Any = None
    knowledge_manager: Any = None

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

            # 5. 获取问题列表，并按问题锚点召回跨场景来源证据。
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
