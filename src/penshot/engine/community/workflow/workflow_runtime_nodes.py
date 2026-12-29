"""错误处理、人工介入、循环检查与输出组装节点，由 WorkflowNodes 组合复用。"""

import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_models import (
    AuditStatus,
    QualityAuditReport,
)
from penshot.core.domain.tasks import TaskStatus
from penshot.core.validation import require_valid_film_plan
from penshot.engine.community.retrieval.ingestion_policy import (
    REASON_BELOW_THRESHOLD,
)
from penshot.engine.community.workflow.human_decision_intervention import (
    HumanIntervention,
)
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode
from penshot.engine.community.workflow.workflow_plugin_host import apply_after_workflow
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.ports.human import HumanDecisionPort, normalize_human_response
from penshot.harness.human.human_decision_converter import HumanDecisionConverter
from penshot.logger import debug, error, info, warning
from penshot.plugins import PluginError
from penshot.utils.log_utils import print_log_exception


class WorkflowRuntimeNodesMixin:
    """错误处理、人工介入、循环检查与输出组装节点，由 WorkflowNodes 组合复用。"""

    # 依赖由 WorkflowNodes.__init__ 注入；提供默认值以支持测试/恢复的部分初始化场景
    _memory: Any = None
    progress_sink: Any = None
    plugin_registry: Any = None
    workflow_logger: Any = None
    script_parser: Any = None
    shot_segmenter: Any = None
    video_splitter: Any = None
    prompt_converter: Any = None
    human_decision_port: HumanDecisionPort | None = None
    human_intervention: HumanIntervention | None = None
    output_writer: Any = None

    if TYPE_CHECKING:

        def _collect_manual_fix_items(
            self, state: WorkflowState
        ) -> list[dict[str, Any]]: ...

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
            blocked_reasons = {
                str(item.get("fragment_id")): str(item.get("reason") or "")
                for item in warnings
                if item.get("type") == "blocked_fragment" and item.get("fragment_id")
            }
            instructions_obj = getattr(domain, "instructions", None)
            route_plan = (
                getattr(instructions_obj, "route_plan", None)
                if instructions_obj is not None
                else None
            )
            if not isinstance(route_plan, dict):
                route_plan = {}
            decision_by_id = {
                str(item.get("fragment_id")): item
                for item in (route_plan.get("decisions") or [])
                if isinstance(item, dict) and item.get("fragment_id")
            }
            package_by_id = {
                str(item.get("fragment_id")): item
                for item in (route_plan.get("adapted_packages") or [])
                if isinstance(item, dict) and item.get("fragment_id")
            }
            route_blocked = {
                str(ref) for ref in (route_plan.get("blocked_fragments") or []) if ref
            }
            blocked_set = set(blocked_fragments) | route_blocked
            # 统一按片段声明可执行状态：阻断 / 必需资产待生成 / 可执行
            pending_assets_fragments: list[str] = []
            fragment_statuses: dict[str, dict[str, str]] = {}
            executable_fragments: list[str] = []
            ordered_fragment_ids = list(
                dict.fromkeys(
                    [
                        *[
                            fragment.fragment_id
                            for fragment in domain.film_plan.fragments
                        ],
                        *decision_by_id.keys(),
                        *package_by_id.keys(),
                        *sorted(blocked_set),
                    ]
                )
            )
            for fragment_id in ordered_fragment_ids:
                decision = decision_by_id.get(fragment_id) or {}
                package = package_by_id.get(fragment_id) or {}
                status = str(decision.get("status") or package.get("status") or "ready")
                pending_assets = [
                    str(asset_id)
                    for asset_id in (
                        decision.get("assets_pending")
                        or package.get("assets_pending")
                        or []
                    )
                    if asset_id
                ]
                execution_ready = decision.get(
                    "execution_ready", package.get("execution_ready", True)
                )
                if fragment_id in blocked_set or status in {
                    "needs_manual_fix",
                    "blocked",
                }:
                    blocked_set.add(fragment_id)
                    fragment_statuses[fragment_id] = {
                        "status": "blocked",
                        "reason": blocked_reasons.get(
                            fragment_id, "片段被阻断，不进入下游渲染队列"
                        ),
                    }
                elif (
                    status == "pending_assets"
                    or pending_assets
                    or execution_ready is False
                ):
                    pending_assets_fragments.append(fragment_id)
                    reason = (
                        f"必需资产待生成: {', '.join(pending_assets)}"
                        if pending_assets
                        else "片段未满足执行就绪条件"
                    )
                    fragment_statuses[fragment_id] = {
                        "status": "pending_assets",
                        "reason": reason,
                    }
                else:
                    executable_fragments.append(fragment_id)
                    fragment_statuses[fragment_id] = {
                        "status": "ready",
                        "reason": "",
                    }
            blocked_fragments = sorted(blocked_set)
            pending_assets_fragments = sorted(set(pending_assets_fragments))
            is_fully_executable = not blocked_fragments and not pending_assets_fragments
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
                        "is_fully_executable": is_fully_executable,
                        "executable_fragments": executable_fragments,
                        "blocked_fragments": blocked_fragments,
                        "pending_assets_fragments": pending_assets_fragments,
                        "fragment_statuses": fragment_statuses,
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
            if self._memory is not None:
                self._memory.clear_script(state.input.script_id)

            # 清理所有智能体状态
            for agent in (
                self.script_parser,
                self.shot_segmenter,
                self.video_splitter,
                self.prompt_converter,
            ):
                if agent is not None:
                    agent.clear_all_state()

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

        # 人工选择 ESCALATE 后条件边会回到本节点再次请求决策；
        # 此时 needs_human_review 已被本节点清空，不能退化成默认 CONTINUE。
        previous_decision = str(
            (state.execution.human_feedback or {}).get("decision") or ""
        ).upper()
        needs_decision = (
            state.execution.needs_human_review or previous_decision == "ESCALATE"
        )

        if needs_decision:
            if state.execution.needs_human_review:
                info(f"进入人工干预节点，任务ID: {state.input.task_id}")
            else:
                warning("人工选择升级处理，重新等待人工决策")
            workflow_logger = getattr(self, "workflow_logger", None)
            if workflow_logger is not None:
                workflow_logger.log_human_intervention(
                    PipelineNode.HUMAN_INTERVENTION.value,
                    reason="workflow_requires_human_decision",
                )

            # 检查是否设置了自动继续标志（用于自动化测试）
            user_config = getattr(state.input, "user_config", None)
            auto_continue = getattr(
                state.config, "auto_continue_on_human_intervention", None
            )
            if auto_continue is None:
                auto_continue = getattr(
                    user_config, "auto_continue_on_human_intervention", False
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
                # 同步社区路径：使用控制台交互；等待超时后默认继续
                try:
                    timeout_seconds = self._human_intervention_timeout(state)
                    intervention = self._get_human_intervention(timeout_seconds)
                    state = intervention(state, timeout_seconds=timeout_seconds)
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

    def _human_intervention_timeout(self, state: WorkflowState) -> float:
        """读取人工审批等待超时配置；非法值回退到默认 180 秒。"""
        user_config = getattr(state.input, "user_config", None)
        timeout = getattr(user_config, "human_intervention_timeout", None)
        if timeout is None:
            timeout = getattr(state.config, "human_intervention_timeout", None)
        try:
            value = float(timeout) if timeout is not None else 0.0
        except (TypeError, ValueError):
            value = 0.0
        return value if value > 0 else 180.0

    def _get_human_intervention(self, timeout_seconds: float) -> HumanIntervention:
        """获取人工干预节点实例；缺少注入时按当前超时懒创建。"""
        intervention = self.human_intervention
        if intervention is None:
            intervention = HumanIntervention(timeout_seconds=timeout_seconds)
            self.human_intervention = intervention
        return intervention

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
            "quality_review": {
                "review_id": (state.execution.human_intervention_info or {}).get(
                    "review_id"
                ),
                "reason": (state.execution.human_intervention_info or {}).get("reason"),
                "reflection_loop": (state.execution.human_intervention_info or {}).get(
                    "reflection_loop"
                ),
                "requires_reaudit": True,
            }
            if (state.execution.human_intervention_info or {}).get("review_id")
            else None,
        }

    def _apply_human_decision(
        self, state: WorkflowState, payload: Any
    ) -> WorkflowState:
        """把外部审批结果标准化后写入工作流状态。"""
        if not isinstance(payload, dict):
            payload = {"decision": payload}
        payload = normalize_human_response(payload)

        converter = getattr(self.human_intervention, "converter", None)
        if converter is None:
            converter = HumanDecisionConverter()
        decision = converter.normalize_input(payload.get("decision", "CONTINUE"))
        asset_edits = payload.get("asset_edits") or []
        if not isinstance(asset_edits, list):
            warning("人工审批返回的 asset_edits 不是列表，已忽略")
            asset_edits = []
        edits = [edit for edit in asset_edits if isinstance(edit, dict)]
        if decision == "EDIT_ASSET" and not edits:
            warning("人工选择编辑资产但未提供有效编辑，回退为继续流程")
            decision = "CONTINUE"

        feedback = {
            "decision": decision,
            "timeout": bool(payload.get("timeout", False)),
            "auto_decision": bool(payload.get("auto_decision", False)),
            "timestamp": time.time(),
            "raw_input": payload.get("raw_input") or decision,
            "asset_edits": edits,
            "intervention_id": payload.get("intervention_id"),
            "response_type": payload.get("response_type") or decision,
        }
        if payload.get("reason"):
            feedback["reason"] = payload["reason"]
        state.execution.human_feedback = feedback
        if edits:
            state.execution.asset_prompt_edits.extend(edits)

        # 将人工响应写回对应质量审核记录。批准/继续只解除等待，不代表质量通过。
        review_id = (state.execution.human_intervention_info or {}).get("review_id")
        human_info = state.execution.human_intervention_info or {}
        repair_state = state.domain.repair_state
        stagnant_continue = (
            decision == "CONTINUE"
            and bool(human_info.get("no_repair_progress"))
            and human_info.get("reason")
            in {
                "script_fidelity_repair_loop_manual_review",
                "script_fidelity_reaudit_pending",
            }
        )
        if human_info.get("reason") in {
            "script_fidelity_repair_loop_manual_review",
            "script_fidelity_reaudit_pending",
        }:
            if stagnant_continue:
                repair_state.human_continue_no_progress += 1
            elif decision in {"REPAIR", "RETRY", "ABORT", "EDIT_ASSET"}:
                repair_state.human_continue_no_progress = 0
        if review_id:
            for record in reversed(state.domain.human_review_records):
                if (
                    record.get("review_id") == review_id
                    and record.get("status") == "pending"
                ):
                    record.update(
                        {
                            "status": "resolved",
                            "decision": decision,
                            "reviewer": payload.get("reviewer")
                            or payload.get("reviewer_id"),
                            "comment": payload.get("comment") or payload.get("reason"),
                            "approved_action_ids": list(
                                payload.get("approved_action_ids") or []
                            ),
                            "rejected_action_ids": list(
                                payload.get("rejected_action_ids") or []
                            ),
                            "resolved_at": time.time(),
                            "requires_reaudit": True,
                        }
                    )
                    if decision in {"CONTINUE", "APPROVE", "RETRY", "REPAIR"}:
                        # 人工批准开启新的有界修复周期，并标记需要重新审计。
                        repair_state.phase = "idle"
                        repair_state.pending_round = None
                        repair_state.stop_reason = None
                        repair_state.rebuild_pending = False
                        repair_state.rebuild_from = None
                        repair_state.reaudit_pending = True
                        repair_state.baseline_snapshot = None
                        if not stagnant_continue:
                            repair_state.human_continue_no_progress = 0
                        state.execution.human_intervention_info["reason"] = (
                            "script_fidelity_reaudit_pending"
                        )
                    break
        return state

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
            for decision in route_plan.get("decisions") or []:
                if not isinstance(decision, dict):
                    continue
                fragment_id = decision.get("fragment_id")
                pending_assets = decision.get("assets_pending") or []
                if fragment_id and (
                    decision.get("status") == "pending_assets" or pending_assets
                ):
                    warnings.append(
                        {
                            "type": "pending_assets",
                            "stage": "route_model",
                            "fragment_id": str(fragment_id),
                            "reason": (
                                "必需资产待生成: "
                                + ", ".join(str(item) for item in pending_assets)
                                if pending_assets
                                else "必需资产尚未就绪"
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
