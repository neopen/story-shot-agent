"""质量审查节点及审计修复簿记方法，由 WorkflowNodes 组合复用。"""

import json
import time
from datetime import datetime
from typing import Any

from penshot.agents.base.repair_outcome import (
    REPAIR_STATUS_MANUAL,
    REPAIR_STATUS_NO_ACTION,
    REPAIR_STATUS_PARTIAL,
    REPAIR_STATUS_REPAIRED,
    manual_fix_entry,
)
from penshot.agents.quality_validator.continuity.contract_repair import (
    merge_violations,
)
from penshot.agents.quality_validator.continuity.contract_validator import (
    validate_fragment_sequence,
    validate_shot_sequence,
)
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_models import (
    AuditStatus,
    SeverityLevel,
)
from penshot.engine.community.retrieval.ingestion_policy import (
    REASON_BELOW_THRESHOLD,
    decide_ingestion,
)
from penshot.engine.community.retrieval.memory.memory_models import (
    MemoryLevel,
)
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import debug, error, info, warning
from penshot.providers.model_adapter import (
    collect_plan_scene_violations,
)
from penshot.utils.log_utils import print_log_exception


class WorkflowAuditNodesMixin:
    """质量审查节点及审计修复簿记方法，由 WorkflowNodes 组合复用。"""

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
                "violations": [v.model_dump() for v in result.violations],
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
                    residual_issues = self._refresh_stage_issues(state, repaired_nodes)
                    # 自反思修复：将残留问题放入模型上下文，让模型逐条核查修正
                    reflection_actions = self._self_reflect_repair(
                        state, result, residual_issues
                    )
                    if reflection_actions:
                        residual_issues = self._refresh_stage_issues(
                            state, repaired_nodes
                        )
                    # 自动修复与自反思后仍被检出的问题说明当前策略无法消除，
                    # 登记为人工项后审计可放行，避免耗尽审计循环
                    self._record_residual_issues_as_manual(state, residual_issues)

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
    ) -> dict[PipelineNode, list[Any]]:
        """修复后对已重算产物重新检测问题并覆盖阶段问题记忆

        审计合并的是 ``issues_<stage>`` 记忆快照；若不重算，已修复的问题会
        在下一轮继续被消费，导致修复空转与审计循环超限。

        Returns:
            各阶段修复后仍残留的问题列表，供登记人工处理项。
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
        residual: dict[PipelineNode, list[Any]] = {}
        for node in nodes:
            detector = detectors.get(node)
            if detector is None:
                continue
            stage_key, detect = detector
            try:
                issues = detect() or []
                self.workflow_memory.store_stage_issues(stage_key, issues)
                debug(f"修复后重算阶段问题: {stage_key}, 剩余{len(issues)}个")
                if issues:
                    residual[node] = list(issues)
            except Exception as e:
                warning(f"修复后重算阶段问题失败: {stage_key}, {e}")
        return residual

    def _self_reflect_repair(
        self,
        state: WorkflowState,
        report: Any,
        residual_by_node: dict[PipelineNode, list[Any]],
    ) -> int:
        """把残留问题放回模型上下文进行自反思修复。

        当前支持两类可安全回写的结构化修复：
        - ``appearance_anchor_polluted``：让模型重新提取角色外观锚点；
        - ``fragment_no_elements`` / ``fragment_element_mismatch``：让模型
          为片段关联已存在的剧本元素。
        """
        llm = getattr(self, "llm", None)
        auditor = getattr(self, "quality_auditor", None)
        auditor_config = getattr(auditor, "config", None)
        if not llm or not getattr(auditor_config, "enable_llm", False):
            return 0

        supported_codes = {
            "appearance_anchor_polluted",
            "fragment_no_elements",
            "fragment_element_mismatch",
        }

        def _code_of(item: Any) -> str:
            if isinstance(item, dict):
                return str(item.get("issue_code") or "")
            return str(getattr(item, "issue_code", "") or "")

        def _issue_to_dict(item: Any) -> dict[str, Any]:
            if isinstance(item, dict):
                return {
                    key: item.get(key)
                    for key in (
                        "issue_code",
                        "issue_desc",
                        "description",
                        "suggestion",
                        "fragment_id",
                        "asset_id",
                        "issue_value",
                        "severity",
                    )
                    if item.get(key) is not None
                }
            severity = getattr(item, "severity", None)
            return {
                key: value
                for key, value in {
                    "issue_code": getattr(item, "issue_code", None),
                    "issue_desc": getattr(item, "issue_desc", None)
                    or getattr(item, "description", None),
                    "suggestion": getattr(item, "suggestion", None),
                    "fragment_id": getattr(item, "fragment_id", None),
                    "asset_id": getattr(item, "asset_id", None),
                    "issue_value": getattr(item, "issue_value", None),
                    "severity": getattr(severity, "value", severity)
                    if severity is not None
                    else None,
                }.items()
                if value is not None
            }

        issues: list[Any] = []
        seen_signatures: set[str] = set()

        def _add_issue(item: Any) -> None:
            if _code_of(item) not in supported_codes:
                return
            signature = json.dumps(
                _issue_to_dict(item), ensure_ascii=False, default=str
            )
            if signature in seen_signatures:
                return
            seen_signatures.add(signature)
            issues.append(item)

        for violation in getattr(report, "violations", []) or []:
            _add_issue(violation)
        for stage_issues in residual_by_node.values():
            for issue in stage_issues or []:
                _add_issue(issue)
        if not issues:
            return 0

        contract = state.domain.contract
        parsed_script = state.domain.parsed_script
        fragment_sequence = state.domain.fragment_sequence

        characters_data: list[dict[str, Any]] = []
        if contract is not None:
            for name, character in (getattr(contract, "characters", {}) or {}).items():
                characters_data.append(
                    {
                        "name": name,
                        "description": getattr(character, "description", ""),
                        "key_traits": list(getattr(character, "key_traits", []) or []),
                        "appearance_anchors": dict(
                            getattr(character, "appearance_anchors", {}) or {}
                        ),
                    }
                )

        elements_data: list[dict[str, Any]] = []
        if parsed_script is not None:
            for scene in parsed_script.scenes:
                for element in scene.elements:
                    elem_type = getattr(element, "type", "")
                    elements_data.append(
                        {
                            "id": element.id,
                            "scene_id": scene.id,
                            "type": getattr(elem_type, "value", elem_type),
                            "character": getattr(element, "character", None),
                            "content": getattr(element, "content", ""),
                            "description": getattr(element, "description", ""),
                        }
                    )

        shots_by_id = {
            shot.id: shot
            for shot in (
                getattr(state.domain.shot_sequence, "shots", None) or []
                if state.domain.shot_sequence is not None
                else []
            )
        }
        fragments_data: list[dict[str, Any]] = []
        if fragment_sequence is not None:
            for fragment in fragment_sequence.fragments:
                shot = shots_by_id.get(getattr(fragment, "shot_id", None))
                fragments_data.append(
                    {
                        "id": fragment.id,
                        "shot_id": getattr(fragment, "shot_id", None),
                        "scene_id": getattr(shot, "scene_id", None),
                        "description": getattr(fragment, "description", ""),
                        "element_ids": list(getattr(fragment, "element_ids", []) or []),
                    }
                )

        payload = {
            "issues": [_issue_to_dict(item) for item in issues],
            "characters": characters_data,
            "fragments": fragments_data,
            "available_elements": elements_data,
        }
        system_prompt = (
            "你是 PenShot 的质量审查自反思修复助手。"
            "请逐条检查 issues 中的每个问题，结合 characters/fragments/available_elements "
            "给出修正，只输出严格 JSON，不要输出解释性文本。"
        )
        user_prompt = (
            "以下问题在自动修复后仍未消除，请将问题放入上下文逐条核查并修正：\n"
            f"{json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
            "只输出如下 JSON 结构（没有需要修正的字段就返回空对象）：\n"
            "{\n"
            '  "character_anchors": {"角色名": {"锚点字段": "修正后的完整锚点"}},\n'
            '  "fragment_element_ids": {"frag_001": ["elem_001"]},\n'
            '  "explanation": "简要说明修正理由"\n'
            "}\n"
            "约束：锚点必须语义单一、无情绪/动作/表演词、不能以半截词结尾；"
            "fragment_element_ids 只能引用 available_elements 中存在的元素 id。"
        )

        try:
            from penshot.agents.common.tools.json_parser_tool import (
                parse_json_response,
            )
            from penshot.providers.client_factory import llm_chat_complete

            response = llm_chat_complete(
                llm,
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            patch = parse_json_response(response)
        except Exception as exc:
            warning(f"自反思修复调用失败，保留现有修复结果: {exc}")
            return 0
        if not isinstance(patch, dict):
            warning("自反思修复未返回有效 JSON，保留现有修复结果")
            return 0

        anchor_actions: list[str] = []
        anchors_patch = patch.get("character_anchors")
        if isinstance(anchors_patch, dict) and contract is not None:
            characters = getattr(contract, "characters", {}) or {}
            for char_name, fields in anchors_patch.items():
                character = characters.get(char_name)
                if character is None or not isinstance(fields, dict):
                    continue
                anchors = dict(getattr(character, "appearance_anchors", {}) or {})
                changed = False
                for field_name, value in fields.items():
                    if field_name not in anchors or not isinstance(value, str):
                        continue
                    cleaned = value.strip()
                    if (
                        cleaned
                        and cleaned != str(anchors.get(field_name) or "").strip()
                    ):
                        anchors[field_name] = cleaned
                        changed = True
                        anchor_actions.append(f"{char_name}.{field_name}={cleaned}")
                if changed:
                    character.appearance_anchors = anchors

        fragment_actions: list[str] = []
        fragments_patch = patch.get("fragment_element_ids")
        if isinstance(fragments_patch, dict) and fragment_sequence is not None:
            valid_element_ids = {item["id"] for item in elements_data}
            elements_by_scene: dict[str, set[str]] = {}
            for item in elements_data:
                elements_by_scene.setdefault(str(item["scene_id"]), set()).add(
                    str(item["id"])
                )
            fragments_by_id = {
                fragment.id: fragment for fragment in fragment_sequence.fragments
            }
            for fragment_id, element_ids in fragments_patch.items():
                fragment = fragments_by_id.get(fragment_id)
                if fragment is None or not isinstance(element_ids, list):
                    continue
                valid_ids = [
                    str(element_id)
                    for element_id in element_ids
                    if str(element_id) in valid_element_ids
                ]
                shot = shots_by_id.get(getattr(fragment, "shot_id", None))
                scene_id = getattr(shot, "scene_id", None)
                if scene_id in elements_by_scene:
                    scene_ids = elements_by_scene[scene_id]
                    valid_ids = [eid for eid in valid_ids if eid in scene_ids]
                if valid_ids and valid_ids != list(
                    getattr(fragment, "element_ids", []) or []
                ):
                    fragment.element_ids = valid_ids
                    fragment_actions.append(f"{fragment_id}->{','.join(valid_ids)}")

        def _record_reflection(
            artifact: Any, actions: list[str], stage_label: str
        ) -> None:
            metadata = getattr(artifact, "metadata", None)
            if not actions or not isinstance(metadata, dict):
                return
            metadata.setdefault("repair_history", []).append(
                {
                    "timestamp": time.time(),
                    "source": "self_reflection",
                    "fixed_issues": len(actions),
                    "actions": actions,
                }
            )
            metadata.setdefault("repair_status_history", []).append(
                {
                    "stage": stage_label,
                    "status": REPAIR_STATUS_REPAIRED,
                    "source": "self_reflection",
                }
            )

        _record_reflection(parsed_script, anchor_actions, "self_reflection_anchor")
        _record_reflection(
            fragment_sequence, fragment_actions, "self_reflection_fragment"
        )
        total_actions = len(anchor_actions) + len(fragment_actions)
        if total_actions:
            info(
                f"自反思修复完成: 修正锚点={len(anchor_actions)}, "
                f"修正片段元素={len(fragment_actions)}"
            )
        else:
            warning(
                f"自反思修复未产生可应用修正（待处理问题={len(issues)}），"
                "将保留残留问题"
            )
        return total_actions

    def _record_residual_issues_as_manual(
        self,
        state: WorkflowState,
        residual_by_node: dict[PipelineNode, list[Any]],
    ) -> None:
        """把自动修复后仍残留的阶段问题登记为人工处理项

        残留问题说明现有自动策略无法消除（如剧本场景/动作不足、镜头缺少
        可复用元素）。登记后 ``decide_after_audit`` 可识别人工项并放行，
        不再每轮重复扣分直至审计循环超限。
        """
        artifacts = {
            PipelineNode.PARSE_SCRIPT: state.domain.parsed_script,
            PipelineNode.SEGMENT_SHOT: state.domain.shot_sequence,
            PipelineNode.SPLIT_VIDEO: state.domain.fragment_sequence,
            PipelineNode.CONVERT_PROMPT: state.domain.instructions,
        }
        for node, issues in residual_by_node.items():
            artifact = artifacts.get(node)
            metadata = getattr(artifact, "metadata", None)
            if not isinstance(metadata, dict):
                continue
            existing_raw = list(metadata.get("requires_manual_fix") or [])
            existing_keys = {
                (
                    str(item.get("issue_code") or ""),
                    str(item.get("fragment_id") or ""),
                    str(item.get("reason") or ""),
                )
                for item in existing_raw
                if isinstance(item, dict)
            }
            added = 0
            for issue in issues:
                entry = manual_fix_entry(node.value, issue)
                key = (entry["issue_code"], entry["fragment_id"], entry["reason"])
                if key in existing_keys:
                    continue
                existing_raw.append(entry)
                existing_keys.add(key)
                added += 1
            if added:
                metadata["requires_manual_fix"] = existing_raw
                warning(
                    f"阶段 {node.value} 修复后仍有{added}个问题未消除，"
                    f"已登记为人工处理项"
                )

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
