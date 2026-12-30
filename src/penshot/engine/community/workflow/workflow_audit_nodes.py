"""质量审查节点及审计修复簿记方法，由 WorkflowNodes 组合复用。"""

import time
from collections import Counter
from datetime import datetime
from typing import Any

from penshot.agents.quality_validator.continuity.contract_repair import (
    merge_violations,
)
from penshot.agents.quality_validator.continuity.contract_validator import (
    validate_fragment_sequence,
    validate_shot_sequence,
)
from penshot.core.domain.consistency import BasicConsistencyAuditor
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_enums import IssueType
from penshot.core.domain.quality_loop.finding_codes import resolve_route
from penshot.core.domain.quality_loop.finding_normalization import normalize_finding
from penshot.core.domain.quality_loop.gate import build_quality_gate
from penshot.core.domain.quality_loop.models import SemanticFinding
from penshot.core.domain.quality_loop.repair_executors import RepairExecutorRegistry
from penshot.core.domain.quality_loop.repair_state import repair_state_summary
from penshot.core.domain.quality_models import (
    AuditStatus,
    BasicViolation,
    SeverityLevel,
)
from penshot.core.domain.script_intent import ScriptFidelityAuditor, build_script_intent
from penshot.engine.community.retrieval.ingestion_policy import (
    REASON_BELOW_THRESHOLD,
    decide_ingestion,
)
from penshot.engine.community.retrieval.memory.memory_models import (
    MemoryLevel,
)
from penshot.engine.community.workflow.workflow_base_nodes import (
    WorkflowBaseNodesMixin,
)
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode
from penshot.engine.community.workflow.workflow_repair_context import (
    build_finding_audit_context as _build_finding_audit_context,
)
from penshot.engine.community.workflow.workflow_rule_repairers import (
    build_workflow_repair_registry,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.community.workflow.workflow_structured_repair import (
    apply_fidelity_repair_cycle,
    apply_structured_repair_cycle,
    llm_repair_enabled,
    populate_quality_repair_metadata,
    sync_repair_expected_revision,
)
from penshot.logger import debug, error, info, warning
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.providers.model_adapter import (
    collect_plan_scene_violations,
)
from penshot.utils.log_utils import print_log_exception


def _fidelity_issue_to_finding(issue: Any, *, finding_id: str = "") -> SemanticFinding:
    """把忠实度问题归一化为统一 Finding，供门禁与反思闭环复用。"""
    # 忠实度问题常以源元素定位（缺失事件/对白/场景尚无输出对象），
    # 无 output_refs 时回退到 source_refs，保证指纹可按来源元素区分。
    target_refs = list(issue.output_refs) or list(issue.source_refs)
    return normalize_finding(
        {
            "code": issue.code,
            "severity": issue.severity.value,
            "message": issue.message,
            "source_refs": list(issue.source_refs),
            "target_refs": target_refs,
            "evidence": dict(issue.evidence),
            "expected": issue.repair_hint or "",
            "confidence": 1.0 if issue.severity.value == "blocking" else 0.75,
        },
        finding_id=finding_id,
        source="rule",
    )


def _fidelity_report_findings(report: Any) -> list[SemanticFinding]:
    """将忠实度报告中的问题批量转换为语义 finding。"""
    return [
        _fidelity_issue_to_finding(issue, finding_id=f"fidelity:{index}")
        for index, issue in enumerate(report.issues, start=1)
    ]


def _fidelity_blocking_violations(report: Any) -> list[BasicViolation]:
    """把阻断级忠实度问题映射为主质量报告可消费的违规项。"""
    violations: list[BasicViolation] = []
    for issue in report.issues:
        if issue.severity.value != "blocking":
            continue
        if "DIALOGUE" in issue.code:
            issue_type = IssueType.DIALOGUE
        elif "SCENE" in issue.code:
            issue_type = IssueType.SCENE
        else:
            issue_type = IssueType.COMPLETENESS
        violations.append(
            BasicViolation(
                issue_type=issue_type,
                issue_code=issue.code,
                issue_desc=issue.message,
                description=issue.message,
                severity=SeverityLevel.CRITICAL,
                suggestion=issue.repair_hint,
                source_node=PipelineNode.AUDIT_QUALITY,
            )
        )
    return violations


def _sync_audit_stats(report: Any) -> None:
    """按当前 violations 同步审计统计，保证 status/stats/violations 口径一致。"""
    stats = dict(report.stats or {})
    counts = Counter(
        getattr(violation.severity, "value", str(violation.severity))
        for violation in report.violations
    )
    for severity in (
        "critical",
        "error",
        "major",
        "moderate",
        "warning",
        "info",
    ):
        stats[severity] = counts.get(severity, 0)
    stats["total_violations"] = len(report.violations)
    report.stats = stats


def _consistency_metadata(findings: list[SemanticFinding]) -> dict[str, Any]:
    """生成基础一致性审计元数据。"""
    return {
        "status": "completed",
        "finding_count": len(findings),
        "findings": [item.model_dump(mode="json") for item in findings],
        "limitations": [
            "仅检查明确关联的原剧本元素，不从镜头自由文本推断角色或道具状态。",
            "角色主体差异与道具未呈现均为复核提示，不直接判定剧情错误。",
        ],
    }


class WorkflowAuditNodesMixin(WorkflowBaseNodesMixin):
    """质量审查节点及审计修复簿记方法，由 WorkflowNodes 组合复用。"""

    # 依赖由 WorkflowNodes.__init__ 注入；提供默认值以支持测试/恢复的部分初始化场景
    workflow_memory: Any = None
    quality_auditor: Any = None
    storage: Any = None
    knowledge_manager: Any = None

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

            # 忠实度/结构化修复轮次后必须重新审计，不能被 10 秒回放保护跳过。
            pending_round = state.domain.repair_state.pending_round
            pending_reaudit = bool(
                (
                    pending_round
                    and pending_round.get("status") in {"applied", "failed", "rejected"}
                )
                or state.domain.repair_state.reaudit_pending
            )

            if time_diff < 10 and not pending_reaudit:
                info(f"质量审查在 {time_diff:.1f} 秒内重复调用，使用上次结果")
                return state
            elif time_diff < 10:
                info(f"质量审查重新执行 (修复待复审: {pending_reaudit})")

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
            "finding_audit_context": _build_finding_audit_context(state),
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

            # 执行独立的剧本忠实度基础审计：先核对源剧本元素与镜头引用，
            # 再执行原有质量审计。该报告不替代 LLM 语义评审，也不修改 FilmPlan。
            fidelity_report = None
            fidelity_findings: list[SemanticFinding] = []
            gate_report = None
            repair_state = state.domain.repair_state
            reaudit_was_pending = repair_state.reaudit_pending
            parsed_script = state.domain.parsed_script
            if parsed_script is not None and state.domain.shot_sequence is not None:
                state.domain.audit_warnings = []
                state.domain.audit_failures = []
                try:
                    script_intent = build_script_intent(
                        parsed_script,
                        script_id=state.input.script_id,
                        raw_script=state.input.raw_script,
                    )
                    has_raw_script = bool((state.input.raw_script or "").strip())
                    if not (
                        script_intent.events
                        or script_intent.dialogues
                        or script_intent.scene_order
                        or script_intent.source_element_ids
                        or has_raw_script
                    ):
                        # 解析与原文都没有可验证内容时不纳入忠实度门禁，避免空对象阻塞主流程。
                        state.domain.script_fidelity_report = {
                            "status": "not_applicable",
                            "reason": "parsed_script has no verifiable source elements",
                        }
                        info("剧本忠实度审计跳过：解析剧本没有可验证的来源元素")
                    else:
                        fidelity_report = ScriptFidelityAuditor().audit(
                            script_intent,
                            state.domain.shot_sequence,
                        )
                        state.domain.script_fidelity_report = (
                            fidelity_report.model_dump(mode="json")
                        )
                        state.domain.audit_warnings = [
                            item.message
                            for item in fidelity_report.issues
                            if item.severity.value != "blocking"
                        ]
                        state.domain.audit_failures = [
                            item.message
                            for item in fidelity_report.issues
                            if item.severity.value == "blocking"
                        ]
                        info(
                            "剧本忠实度审计完成："
                            f"status={fidelity_report.status}, score={fidelity_report.score}, "
                            f"issues={len(fidelity_report.issues)}"
                        )
                except Exception as fidelity_error:
                    # 辅助审计失败不能静默伪装成通过；保留诊断信息并继续原质量审计。
                    state.domain.script_fidelity_report = {
                        "status": "error",
                        "error": str(fidelity_error),
                    }
                    state.domain.audit_warnings.append(
                        f"剧本忠实度审计执行失败：{fidelity_error}"
                    )
                    warning(f"剧本忠实度审计执行失败：{fidelity_error}")

            # 执行质量审查
            result = self.quality_auditor.qa_process(
                state.domain.instructions,
                all_stage_issues,
                historical_context,
                contract=state.domain.contract,
                contract_violations=contract_violations,
            )
            diagnostics = (result.metadata or {}).get("llm_audit_diagnostics") or {}
            for item in diagnostics.get("dropped") or []:
                if not isinstance(item, dict):
                    continue
                state.domain.audit_warnings.append(
                    f"LLM 审查 Finding 被丢弃：code={item.get('code')}, "
                    f"reason={item.get('reason')}"
                )

            # 将确定性剧本忠实度结果并入统一门禁，避免“忠实度报告 blocked，
            # 但主质量报告仍显示 passed”的双重结论。语义审查器可由上层插件注入。
            if fidelity_report is not None:
                fidelity_findings = _fidelity_report_findings(fidelity_report)
                # 单任务角色/道具审计只消费解析器明确给出的结构化事实。
                # 它们属于 warning 级提示，不自动改写镜头，避免误伤合理的反应镜头/画外道具。
                consistency_findings: list[SemanticFinding] = []
                try:
                    consistency_findings = BasicConsistencyAuditor().audit(
                        parsed_script, state.domain.shot_sequence
                    )
                    fidelity_findings.extend(consistency_findings)
                    state.domain.audit_warnings.extend(
                        item.message for item in consistency_findings
                    )
                except Exception as consistency_error:
                    warning(f"角色/道具一致性审计执行失败：{consistency_error}")
                    result.metadata["basic_consistency_audit"] = {
                        "status": "error",
                        "error": str(consistency_error),
                    }
                else:
                    result.metadata["basic_consistency_audit"] = _consistency_metadata(
                        consistency_findings
                    )
                gate_report = build_quality_gate(fidelity_findings)
                result.metadata["fidelity_gate"] = gate_report.model_dump(mode="json")
                result.metadata["script_fidelity"] = fidelity_report.model_dump(
                    mode="json"
                )
                if gate_report.status == "blocked":
                    result.status = AuditStatus.CRITICAL_ISSUES
                    result.conclusion = (
                        "剧本忠实度门禁未通过：启动有界修复、复审与人工升级流程。"
                    )

                    registry = getattr(self, "repair_executor_registry", None)
                    if not isinstance(registry, RepairExecutorRegistry):
                        registry = build_workflow_repair_registry(self)

                    rebuild_from = next(
                        (
                            route.rebuild_from
                            for finding in gate_report.blocking_findings
                            for route in [
                                resolve_route(
                                    finding, registry=registry, llm_enabled=False
                                )
                            ]
                            if route.executor_kind == "rebuild" and route.rebuild_from
                        ),
                        None,
                    )
                    if rebuild_from:
                        # 码表 rebuild 动作：不生成 patch，直接回到目标阶段重建后复审。
                        if repair_state.pending_round is None:
                            repair_state.history.append(
                                {
                                    "round_index": repair_state.round_index,
                                    "outcome": "rebuild_requested",
                                    "reason": "rebuild_required",
                                    "stage": rebuild_from,
                                    "timestamp": time.time(),
                                }
                            )
                            repair_state.history = repair_state.history[-50:]
                        repair_state.rebuild_pending = True
                        repair_state.rebuild_from = rebuild_from
                        repair_state.reaudit_pending = True
                        state.execution.needs_human_review = False
                        state.execution.human_intervention_info = {}
                        result.metadata["fidelity_rebuild_from"] = rebuild_from
                        result.status = AuditStatus.NEEDS_REVIEW
                        result.conclusion = f"忠实度门禁触发重建：返回 {rebuild_from} 重新生成下游产物后复审。"
                        result.repair_params = {}
                        info(
                            f"忠实度门禁触发 rebuild 动作，路由到 {rebuild_from} 重建。"
                        )
                    else:
                        # 忠实度确定性修复同步执行，但账本统一写入 RepairState。
                        repair_outcome = apply_fidelity_repair_cycle(
                            state,
                            result,
                            fidelity_findings,
                            registry,
                            audit_fn=lambda current_state: _fidelity_report_findings(
                                ScriptFidelityAuditor().audit(
                                    build_script_intent(
                                        current_state.domain.parsed_script,
                                        script_id=state.input.script_id,
                                        raw_script=current_state.input.raw_script,
                                    ),
                                    current_state.domain.shot_sequence,
                                )
                            ),
                        )
                        result.metadata["repair_state"] = repair_state_summary(
                            repair_state
                        )
                        if repair_outcome["status"] == "passed":
                            # 修复只改镜头；必须回到 SPLIT_VIDEO 重建片段/提示词后再复审。
                            fidelity_report = ScriptFidelityAuditor().audit(
                                build_script_intent(
                                    state.domain.parsed_script,
                                    script_id=state.input.script_id,
                                    raw_script=state.input.raw_script,
                                ),
                                state.domain.shot_sequence,
                            )
                            state.domain.script_fidelity_report = (
                                fidelity_report.model_dump(mode="json")
                            )
                            fidelity_findings = _fidelity_report_findings(
                                fidelity_report
                            )
                            consistency_findings = []
                            try:
                                consistency_findings = BasicConsistencyAuditor().audit(
                                    state.domain.parsed_script,
                                    state.domain.shot_sequence,
                                )
                                result.metadata["basic_consistency_audit"] = (
                                    _consistency_metadata(consistency_findings)
                                )
                            except Exception as consistency_error:
                                warning(f"角色/道具一致性复审失败：{consistency_error}")
                                result.metadata["basic_consistency_audit"] = {
                                    "status": "error",
                                    "error": str(consistency_error),
                                }
                            gate_report = build_quality_gate(
                                [*fidelity_findings, *consistency_findings]
                            )
                            state.domain.audit_warnings = [
                                item.message
                                for item in fidelity_report.issues
                                if item.severity.value != "blocking"
                            ] + [item.message for item in consistency_findings]
                            state.domain.audit_failures = []
                            repair_state.rebuild_pending = True
                            repair_state.rebuild_from = PipelineNode.SPLIT_VIDEO.value
                            repair_state.reaudit_pending = True
                            repair_state.phase = "rebuilding"
                            state.execution.needs_human_review = False
                            state.execution.human_intervention_info = {}
                            result.metadata["fidelity_gate"] = gate_report.model_dump(
                                mode="json"
                            )
                            result.metadata["script_fidelity"] = (
                                fidelity_report.model_dump(mode="json")
                            )
                            # 复用当前报告结构但明确标记待重建复审；主质量审查在重建后重新执行。
                            result.status = AuditStatus.NEEDS_REVIEW
                            result.conclusion = (
                                "剧本忠实度修复已应用，等待片段与提示词重建后复审。"
                            )
                            result.repair_params = {}
                            info(
                                "剧本忠实度修复已应用到镜头序列，准备重建片段与提示词。"
                            )
                        else:
                            result.status = AuditStatus.CRITICAL_ISSUES
                            result.conclusion = (
                                "自动修复未能安全收敛，已停止循环并要求人工审核："
                                + str(repair_outcome.get("stop_reason"))
                            )
                            blocking_violations = _fidelity_blocking_violations(
                                fidelity_report
                            )
                            existing_codes = {
                                violation.issue_code for violation in result.violations
                            }
                            result.violations.extend(
                                violation
                                for violation in blocking_violations
                                if violation.issue_code not in existing_codes
                            )
                            state.domain.audit_failures = [
                                violation.issue_desc or ""
                                for violation in blocking_violations
                            ]
                            result.score = min(
                                float(result.score), float(gate_report.score)
                            )
                            result.detection_score = min(
                                float(result.detection_score), float(result.score)
                            )
                            round_index = repair_outcome.get("round_index") or (
                                repair_state.round_index
                            )
                            review_id = (
                                f"{state.input.task_id}:script-fidelity:"
                                f"{len(state.domain.human_review_records) + 1}:"
                                f"{round_index}"
                            )
                            pending_review = {
                                "review_id": review_id,
                                "status": "pending",
                                "task_id": state.input.task_id,
                                "reason": repair_outcome.get("stop_reason"),
                                "unresolved_issue_codes": list(
                                    repair_outcome.get("unresolved_issue_codes") or []
                                ),
                                "action_ids": [
                                    item.get("action_id")
                                    for item in repair_outcome.get("execution_results")
                                    or []
                                ],
                                "created_at": datetime.now().isoformat(),
                                "requires_reaudit": True,
                            }
                            state.domain.human_review_records.append(pending_review)
                            repair_state.rebuild_pending = False
                            repair_state.rebuild_from = None
                            repair_state.reaudit_pending = False
                            state.execution.needs_human_review = True
                            state.execution.human_intervention_info = {
                                **(state.execution.human_intervention_info or {}),
                                "reason": "script_fidelity_repair_loop_manual_review",
                                "review_id": review_id,
                                "repair_state": repair_state_summary(repair_state),
                                "no_repair_progress": (
                                    repair_outcome.get("actions_executed", 0) == 0
                                ),
                                "message": "自动修复达到停止条件或仍有阻断问题；需要人工审批，审批后必须重新审查。",
                            }
                            state.errors.error_source = PipelineNode.AUDIT_QUALITY
                            state.errors.error_messages.extend(
                                f"[SCRIPT_FIDELITY] {finding.message}"
                                for finding in gate_report.blocking_findings
                            )
                elif (
                    gate_report.status == "review_required"
                    and result.status == AuditStatus.PASSED
                ):
                    result.status = AuditStatus.MINOR_ISSUES
                    result.conclusion = (
                        "质量审查通过基础规则，但剧本忠实度存在待复核提示。"
                    )

                # 复审通过后清理挂起标记与人工恢复上下文，避免残留 reason 再次拦截决策。
                # 注意：本节点刚标记的 rebuild/reaudit 挂起不能被自己清理。
                if reaudit_was_pending and gate_report.status != "blocked":
                    if repair_state.pending_round is None:
                        repair_state.rebuild_pending = False
                        repair_state.rebuild_from = None
                        repair_state.reaudit_pending = False
                        if repair_state.phase == "rebuilding":
                            repair_state.phase = "done"
                            repair_state.stop_reason = "passed"
                    human_info = state.execution.human_intervention_info or {}
                    if human_info.get("reason") in {
                        "script_fidelity_reaudit_pending",
                        "script_fidelity_repair_loop_manual_review",
                    } or human_info.get("approved_for_reaudit"):
                        state.execution.human_intervention_info = {}
                    state.execution.needs_human_review = False
                    info("剧本忠实度复审通过，已清除挂起标记。")
            else:
                if parsed_script is not None and state.domain.shot_sequence is None:
                    # 还没有镜头序列时忠实度没有比较对象，交由分镜阶段修复而非门禁阻断。
                    state.domain.script_fidelity_report = {
                        "status": "not_applicable",
                        "reason": "shot_sequence_missing",
                    }
                if state.domain.script_fidelity_report is not None:
                    result.metadata["script_fidelity"] = (
                        state.domain.script_fidelity_report
                    )
                if repair_state.reaudit_pending:
                    # 缺少解析剧本时无法完成忠实度复审；清理挂起标记并交由后续状态决定路由。
                    if repair_state.pending_round is None:
                        repair_state.rebuild_pending = False
                        repair_state.rebuild_from = None
                        repair_state.reaudit_pending = False
                    state.execution.human_intervention_info = {}
                    state.execution.needs_human_review = False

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

            state.domain.audit_executed = True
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
                "script_fidelity_report": state.domain.script_fidelity_report,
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
                "repair_requested": bool(repair_state.pending_round),
            }
            self.workflow_memory.append_memory_value(
                "audit_results_history",
                audit_history_entry,
                MemoryLevel.MEDIUM_TERM,
                limit=50,
            )
            passed_checks = int(result.stats.get("passed_checks", 0) or 0)
            total_checks = int(result.stats.get("total_checks", 0) or 0)
            state.domain.audit_history.append(
                {
                    "timestamp": audit_timestamp,
                    "status": result.status.value,
                    "score": result.score,
                    "passed_checks": passed_checks,
                    "total_checks": total_checks,
                }
            )
            state.domain.last_audit_result = {
                "status": result.status.value,
                "score": result.score,
                "passed_checks": passed_checks,
                "total_checks": total_checks,
                "stats": getattr(result, "stats", {}),
            }
            if isinstance(result.metadata, dict):
                result.metadata["domain_audit_recorded"] = True
            if result.score >= 80:
                self.workflow_memory.append_memory_value(
                    "successful_audit_patterns",
                    audit_history_entry,
                    MemoryLevel.LONG_TERM,
                    limit=30,
                )

            _sync_audit_stats(result)
            info(
                f"审计结果汇总: 状态={result.status.value}, 分数={result.score}%, 问题统计={result.stats}"
            )

            # 入库判定与错误登记延后到阶段修复与复审之后执行，
            # 避免用修复前的产物结论入库或登记错误。

            # 统一结构化修复：规则码走 registry 执行器，语义码走受约束 patch 自环。
            apply_structured_repair_cycle(
                state,
                result,
                llm_enabled=llm_repair_enabled(state, getattr(self, "llm", None)),
                registry=(
                    getattr(self, "repair_executor_registry", None)
                    if isinstance(
                        getattr(self, "repair_executor_registry", None),
                        RepairExecutorRegistry,
                    )
                    else build_workflow_repair_registry(self)
                ),
            )
            populate_quality_repair_metadata(result, state.domain.repair_state)

            # 修复与复审完成后再判定入库并登记错误，确保基于最终产物与最终结论
            self._record_ingestion_and_errors(state, result)

            # 保存审查结果
            self.storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                result,
                "quality_auditor_result.json",
            )

            detailed_analysis = getattr(result, "detailed_analysis", None)
            if detailed_analysis is not None:
                self.storage.save_obj_result(
                    state.input.script_id,
                    state.input.task_id,
                    detailed_analysis,
                    "quality_auditor_detailed_analysis.json",
                )

            state.domain.audit_report = result
            # 审计报告写入会 bump revision；同步 pending 的 expected_revision 与基线快照
            sync_repair_expected_revision(state)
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

        except LLMBudgetExceeded:
            raise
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

    def _record_ingestion_and_errors(self, state: WorkflowState, result: Any) -> None:
        """在最终产物与复审结论确定后执行入库判定并登记错误来源。"""
        _sync_audit_stats(result)
        # 入库策略与 WorkflowMemory 共用；按整批审计结果判定一次（FR-045）
        # 忠实度修复等待重建/复审期间不得提前把旧提示词入库。
        repair_state = state.domain.repair_state
        pending_repair = repair_state.pending_round
        if (
            state.domain.instructions
            and not repair_state.rebuild_pending
            and not repair_state.reaudit_pending
            and not (pending_repair and pending_repair.get("status") == "planned")
            and result.status != AuditStatus.NEEDS_REVIEW
        ):
            fidelity_gate_dict = result.metadata.get("fidelity_gate") or {}
            gate_blocked = fidelity_gate_dict.get("status") == "blocked"
            decision = decide_ingestion(
                audit_status=result.status.value,
                quality_score=result.score,
                active_template_count=self.knowledge_manager.count_active_templates(
                    state.input.script_id
                ),
                severities=[v.severity for v in result.violations],
                gate_blocked=gate_blocked,
            )
            # P0-3：保持既有 quality_gate 契约（status=入库原因），
            # 新门禁报告放入子字段，避免覆盖旧下游读取语义。
            quality_gate_payload: dict[str, Any] = {
                "status": decision.reason,
                "score": result.score,
                "blocking": bool(
                    gate_blocked
                    or result.status
                    in (AuditStatus.CRITICAL_ISSUES, AuditStatus.FAILED)
                ),
                "ingestion_allowed": decision.allowed,
                "audit_status": decision.audit_status,
            }
            if fidelity_gate_dict:
                quality_gate_payload["fidelity_gate"] = fidelity_gate_dict
            if state.domain.script_fidelity_report is not None:
                quality_gate_payload["script_fidelity"] = (
                    state.domain.script_fidelity_report
                )
            result.metadata["quality_gate"] = quality_gate_payload
            if decision.allowed and not state.execution.needs_human_review:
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

        if result.status in [AuditStatus.FAILED, AuditStatus.CRITICAL_ISSUES]:
            state.errors.error_source = PipelineNode.AUDIT_QUALITY
            critical_issues = [
                v
                for v in result.violations
                if v.severity in [SeverityLevel.CRITICAL, SeverityLevel.ERROR]
            ]
            if critical_issues:
                state.errors.error = f"质量审查发现严重问题: {len(critical_issues)}个"
                state.errors.error_messages.extend(
                    [
                        "["
                        + getattr(v.severity, "value", str(v.severity))
                        + "] "
                        + (v.description or v.issue_desc or "未提供问题描述")
                        for v in critical_issues[:3]
                    ]
                )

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

    def _collect_manual_fix_items(self, state: WorkflowState) -> list[dict[str, Any]]:
        """汇总各产物中不可自动修复、需人工处理的问题项"""
        items: list[dict[str, Any]] = []
        for metadata in self._artifact_metadata(state).values():
            for item in metadata.get("requires_manual_fix") or []:
                if item not in items:
                    items.append(item)
        return items
