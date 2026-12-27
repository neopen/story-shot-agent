"""质量审查节点及审计修复簿记方法，由 WorkflowNodes 组合复用。"""

import hashlib
import json
import time
from collections import Counter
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
from penshot.core.domain.consistency import BasicConsistencyAuditor
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_enums import IssueType
from penshot.core.domain.quality_loop.domain_repairers import (
    build_default_domain_repair_registry,
)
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
from penshot.engine.community.workflow.workflow_models import AgentStage, PipelineNode
from penshot.engine.community.workflow.workflow_repair_context import (
    build_finding_audit_context as _build_finding_audit_context,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.community.workflow.workflow_structured_repair import (
    apply_fidelity_repair_cycle,
    apply_structured_repair_cycle,
    filter_semantic_repair_params,
    llm_repair_enabled,
    sync_repair_expected_revision,
)
from penshot.logger import debug, error, info, warning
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
            # 忠实度修复/结构化修复轮次后必须重新审计，不能被 10 秒回放保护跳过。
            pending_round = state.domain.repair_state.pending_round
            structured_reaudit = bool(
                (
                    pending_round
                    and pending_round.get("status") in {"applied", "failed", "rejected"}
                )
                or state.domain.repair_state.reaudit_pending
            )
            pending_reaudit = (
                state.domain.fidelity_rebuild_pending
                or state.domain.fidelity_reaudit_pending
                or structured_reaudit
            )

            if time_diff < 10 and not has_new_repair and not pending_reaudit:
                info(
                    f"质量审查在 {time_diff:.1f} 秒内重复调用，"
                    f"使用上次结果 (修复参数: {has_new_repair})"
                )
                return state
            elif time_diff < 10:
                # 产物已变化（新修复参数、忠实度或结构化修复轮次），必须重新审计
                info(
                    "质量审查重新执行 "
                    f"(修复参数: {list((state.domain.repair_params or {}).keys())}, "
                    f"忠实度待复审: {pending_reaudit})"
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
            reaudit_was_pending = state.domain.fidelity_reaudit_pending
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
                        registry = build_default_domain_repair_registry()

                    state.domain.reflection_history = []
                    state.domain.reflection_plan = None
                    repair_state = state.domain.repair_state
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
                        state.domain.fidelity_rebuild_pending = True
                        state.domain.fidelity_rebuild_from = rebuild_from
                        state.domain.fidelity_reaudit_pending = True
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
                            state.domain.fidelity_rebuild_pending = True
                            state.domain.fidelity_rebuild_from = (
                                PipelineNode.SPLIT_VIDEO.value
                            )
                            state.domain.fidelity_reaudit_pending = True
                            repair_state.rebuild_pending = True
                            repair_state.rebuild_from = PipelineNode.SPLIT_VIDEO.value
                            repair_state.reaudit_pending = True
                            repair_state.phase = "rebuilding"
                            state.domain.fidelity_stagnant_rounds = 0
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
                            state.domain.fidelity_rebuild_pending = False
                            state.domain.fidelity_reaudit_pending = False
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
                    state.domain.fidelity_reaudit_pending = False
                    if state.domain.repair_state.pending_round is None:
                        state.domain.repair_state.rebuild_pending = False
                        state.domain.repair_state.rebuild_from = None
                        state.domain.repair_state.reaudit_pending = False
                        if state.domain.repair_state.phase == "rebuilding":
                            state.domain.repair_state.phase = "done"
                            state.domain.repair_state.stop_reason = "passed"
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
                if state.domain.fidelity_reaudit_pending:
                    # 缺少解析剧本时无法完成忠实度复审；清理挂起标记并交由后续状态决定路由。
                    state.domain.fidelity_reaudit_pending = False
                    if state.domain.repair_state.pending_round is None:
                        state.domain.repair_state.rebuild_pending = False
                        state.domain.repair_state.rebuild_from = None
                        state.domain.repair_state.reaudit_pending = False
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

            # 更新执行标志：semantic 码交给结构化修复自环，legacy 分支只处理其余码
            result.repair_params = filter_semantic_repair_params(result.repair_params)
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
                "script_fidelity_report": state.domain.script_fidelity_report,
                "reflection_plan": state.domain.reflection_plan,
                "reflection_round": state.domain.reflection_round,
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

            _sync_audit_stats(result)
            info(
                f"审计结果汇总: 状态={result.status.value}, 分数={result.score}%, 问题统计={result.stats}"
            )

            # 入库判定与错误登记延后到阶段修复与复审之后执行，
            # 避免用修复前的产物结论入库或登记错误。

            # 调用各阶段修复器
            repair_issue_count = 0
            repair_actions_total = 0
            repaired_nodes: list[PipelineNode] = []
            # 修复前快照：动作数、状态序列与产物签名都只统计本轮新增/变化
            history_before = self._repair_history_sizes(state)
            status_history_before = self._repair_status_history_sizes(state)
            products_before = self._product_signature(state)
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

            # 阶段修复改变了上游产物时，必须基于新产物重跑忠实度与主质量审查，
            # 否则报告与入库判定会停留在修复前的陈旧结论。
            changed_products = self._detect_product_changes(products_before, state)
            if changed_products:
                info(f"阶段修复已改变产物: {changed_products}，重跑忠实度与主质量审查")
                result = self._reaudit_after_product_change(
                    state,
                    result,
                    all_stage_issues,
                    historical_context,
                    changed_products,
                )
                result.repair_params = filter_semantic_repair_params(
                    result.repair_params
                )
                state.domain.repair_params = result.repair_params

            # 阶段修复与复审完成后，若忠实度已通过则清零停滞计数。
            if state.domain.fidelity_reaudit_pending is False and (
                state.domain.script_fidelity_report or {}
            ).get("status") in {"passed", "review_required"}:
                state.domain.fidelity_stagnant_rounds = 0

            # 结构化修复（阶段 2）：复审裁决 / 规划下一轮 / 预算与人工升级
            apply_structured_repair_cycle(
                state,
                result,
                llm_enabled=llm_repair_enabled(state, getattr(self, "llm", None)),
            )

            # 修复与复审完成后再判定入库并登记错误，确保基于最终产物与最终结论
            self._record_ingestion_and_errors(state, result)
            # 主质量修复无进展收敛守门：同样的问题反复修不好时停止自动空转
            self._check_quality_repair_convergence(state, result, changed_products)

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
    def _product_signature(state: WorkflowState) -> dict[str, tuple[Any, ...]]:
        """生成可比较的产物签名，用于判断阶段修复是否真的改变了上游产物。

        只比较内容特征，不比较对象身份：状态赋值会重建嵌套模型，
        用 id() 会产生“未改动也被判定为变化”的假阳性。
        """
        domain = state.domain
        parsed = domain.parsed_script
        shots = domain.shot_sequence
        fragments = domain.fragment_sequence
        instructions = domain.instructions
        instruction_fragments = getattr(instructions, "fragments", None) or []
        return {
            "parsed_script": (
                len(parsed.scenes) if parsed else 0,
                tuple(scene.id for scene in parsed.scenes) if parsed else (),
                sum(len(scene.elements) for scene in parsed.scenes) if parsed else 0,
                tuple(
                    (
                        element.id,
                        element.content or "",
                        element.description or "",
                    )
                    for scene in parsed.scenes
                    for element in scene.elements
                )
                if parsed
                else (),
            ),
            "shot_sequence": (
                len(shots.shots) if shots else 0,
                tuple(
                    (
                        shot.id,
                        shot.scene_id,
                        shot.description or "",
                        tuple(shot.element_ids or ()),
                    )
                    for shot in (shots.shots if shots else [])
                ),
            ),
            "fragment_sequence": (
                len(fragments.fragments) if fragments else 0,
                tuple(
                    str(getattr(fragment, "fragment_id", ""))
                    for fragment in (fragments.fragments if fragments else [])
                ),
            ),
            "instructions": (
                len(instruction_fragments),
                tuple(
                    (
                        str(getattr(fragment, "fragment_id", "")),
                        len(getattr(fragment, "prompt", "") or ""),
                    )
                    for fragment in instruction_fragments
                ),
            ),
        }

    def _detect_product_changes(
        self, before: dict[str, tuple[Any, ...]], state: WorkflowState
    ) -> list[str]:
        """对比修复前后的产物签名，返回发生变化的上游产物名。"""
        after = self._product_signature(state)
        return [
            name for name, signature in after.items() if before.get(name) != signature
        ]

    def _reaudit_after_product_change(
        self,
        state: WorkflowState,
        previous_result: Any,
        all_stage_issues: dict[PipelineNode, list[Any]],
        historical_context: dict[str, Any],
        changed_products: list[str],
    ) -> Any:
        """阶段修复改变产物后，基于新产物重跑忠实度与主质量审查。

        先重算契约违规与忠实度报告，再重跑主质量审查，最后按最早失效阶段
        标记重建起点（解析→分镜→分割→提示词），由决策节点路由回去。
        """
        contract_violations = merge_violations(
            None,
            validate_shot_sequence(state.domain.shot_sequence, state.domain.contract)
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
            ),
        )
        state.domain.contract_violations = contract_violations

        fidelity_report = None
        findings: list[SemanticFinding] = []
        consistency_findings: list[SemanticFinding] = []
        if state.domain.shot_sequence is not None:
            fidelity_report = ScriptFidelityAuditor().audit(
                build_script_intent(
                    state.domain.parsed_script,
                    script_id=state.input.script_id,
                    raw_script=state.input.raw_script,
                ),
                state.domain.shot_sequence,
            )
            state.domain.script_fidelity_report = fidelity_report.model_dump(
                mode="json"
            )
            findings = _fidelity_report_findings(fidelity_report)
            try:
                consistency_findings = BasicConsistencyAuditor().audit(
                    state.domain.parsed_script, state.domain.shot_sequence
                )
                findings.extend(consistency_findings)
            except Exception as consistency_error:
                warning(f"角色/道具一致性复审失败：{consistency_error}")
        else:
            # 还没有镜头序列时忠实度没有比较对象，交由分镜阶段修复而非门禁阻断。
            state.domain.script_fidelity_report = {
                "status": "not_applicable",
                "reason": "shot_sequence_missing",
            }
        gate_report = build_quality_gate(findings)
        if fidelity_report is not None:
            state.domain.audit_warnings = [
                item.message
                for item in fidelity_report.issues
                if item.severity.value != "blocking"
            ] + [item.message for item in consistency_findings]
            state.domain.audit_failures = [
                item.message
                for item in fidelity_report.issues
                if item.severity.value == "blocking"
            ]

        historical_context["finding_audit_context"] = _build_finding_audit_context(
            state
        )
        result = self.quality_auditor.qa_process(
            state.domain.instructions,
            all_stage_issues,
            historical_context,
            contract=state.domain.contract,
            contract_violations=contract_violations,
        )
        # 保留修复环节账本，避免复审报告丢失修复结论
        for key in (
            "repair_status",
            "repair_issue_count",
            "repair_action_count",
            "requires_manual_fix",
            "stage_repair_statuses",
        ):
            if key in previous_result.metadata:
                result.metadata.setdefault(key, previous_result.metadata[key])
        result.metadata["post_repair_reaudit"] = {
            "changed_products": list(changed_products),
            "fidelity_status": gate_report.status,
            "fidelity_score": gate_report.score,
        }
        result.metadata["fidelity_gate"] = gate_report.model_dump(mode="json")
        result.metadata["script_fidelity"] = (
            fidelity_report.model_dump(mode="json")
            if fidelity_report is not None
            else state.domain.script_fidelity_report
        )
        result.metadata["basic_consistency_audit"] = _consistency_metadata(
            consistency_findings
        )
        result.post_repair_score = previous_result.post_repair_score
        result.detection_score = previous_result.detection_score

        if fidelity_report is not None and gate_report.status == "blocked":
            result.status = AuditStatus.CRITICAL_ISSUES
            result.conclusion = (
                "阶段修复后忠实度复审仍未通过：需要人工处理或修复上游解析。"
            )
            existing_codes = {violation.issue_code for violation in result.violations}
            result.violations.extend(
                violation
                for violation in _fidelity_blocking_violations(fidelity_report)
                if violation.issue_code not in existing_codes
            )
            result.score = min(float(result.score), float(gate_report.score))
            result.detection_score = min(
                float(result.detection_score), float(result.score)
            )
        elif (
            gate_report.status == "review_required"
            and result.status == AuditStatus.PASSED
        ):
            result.status = AuditStatus.MINOR_ISSUES

        rebuild_from: str | None = None
        if "parsed_script" in changed_products:
            rebuild_from = PipelineNode.SEGMENT_SHOT.value
        elif "shot_sequence" in changed_products:
            rebuild_from = PipelineNode.SPLIT_VIDEO.value
        elif "fragment_sequence" in changed_products:
            rebuild_from = PipelineNode.CONVERT_PROMPT.value
        if rebuild_from:
            state.domain.fidelity_rebuild_pending = True
            state.domain.fidelity_rebuild_from = rebuild_from
            state.domain.fidelity_reaudit_pending = True
            state.domain.repair_state.rebuild_pending = True
            state.domain.repair_state.rebuild_from = rebuild_from
            state.domain.repair_state.reaudit_pending = True
            result.metadata["fidelity_rebuild_from"] = rebuild_from
            result.conclusion = (
                f"上游产物已变化，需从 {rebuild_from} 重建下游片段与提示词后复审。"
            )
            if result.status not in (AuditStatus.CRITICAL_ISSUES, AuditStatus.FAILED):
                result.status = AuditStatus.NEEDS_REVIEW
            # 重建路径优先于人工升级，避免把可自动推进的重建误判为人工阻塞
            state.execution.needs_human_review = False
            human_info = state.execution.human_intervention_info or {}
            if human_info.get("reason") in {
                "script_fidelity_repair_loop_manual_review",
                "script_fidelity_reaudit_pending",
            }:
                state.execution.human_intervention_info = {}
        _sync_audit_stats(result)
        return result

    @staticmethod
    def _quality_violation_fingerprint(result: Any) -> str | None:
        """为主质量高优违规生成稳定指纹，用于判断修复是否真正取得进展。"""
        unresolved: list[tuple[str, str, str, str]] = []
        for violation in getattr(result, "violations", None) or []:
            severity = getattr(violation, "severity", None)
            severity_value = str(getattr(severity, "value", severity or "")).lower()
            if severity_value not in {"critical", "error", "major"}:
                continue
            unresolved.append(
                (
                    severity_value,
                    str(getattr(violation, "issue_code", "") or ""),
                    str(getattr(violation, "fragment_id", "") or ""),
                    str(
                        getattr(violation, "issue_desc", "")
                        or getattr(violation, "description", "")
                        or ""
                    )[:80],
                )
            )
        if not unresolved:
            return None
        payload = json.dumps(sorted(unresolved), ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _check_quality_repair_convergence(
        self, state: WorkflowState, result: Any, changed_products: list[str]
    ) -> None:
        """主质量修复收敛守门：同一批未解决问题反复出现时停止自动循环。

        历史上修复参数为空、修复动作无效时仍会返回 NEEDS_REPAIR，流程会
        反复重跑提示词转换和 LLM 审查；这里用违规指纹检测“零进展”，
        命中后立即转人工，避免无意义的重复调用与分数抖动。
        """
        if (
            state.domain.fidelity_rebuild_pending
            or state.domain.fidelity_reaudit_pending
        ):
            return
        repair_state = state.domain.repair_state
        if (
            repair_state.pending_round is not None
            or repair_state.rebuild_pending
            or repair_state.reaudit_pending
            or repair_state.stop_reason
        ):
            return
        if result.status in {AuditStatus.PASSED, AuditStatus.MINOR_ISSUES}:
            state.domain.quality_repair_fingerprint = None
            state.domain.quality_repair_stagnant_rounds = 0
            return
        if result.status not in {
            AuditStatus.MAJOR_ISSUES,
            AuditStatus.CRITICAL_ISSUES,
            AuditStatus.FAILED,
        }:
            return

        fingerprint = self._quality_violation_fingerprint(result)
        if fingerprint is None:
            state.domain.quality_repair_fingerprint = None
            state.domain.quality_repair_stagnant_rounds = 0
            return
        if fingerprint != state.domain.quality_repair_fingerprint:
            state.domain.quality_repair_fingerprint = fingerprint
            state.domain.quality_repair_stagnant_rounds = 0
            return

        state.domain.quality_repair_stagnant_rounds += 1
        entries = [
            {
                "severity": str(
                    getattr(
                        getattr(violation, "severity", None),
                        "value",
                        getattr(violation, "severity", ""),
                    )
                ),
                "issue_code": str(getattr(violation, "issue_code", "") or ""),
                "fragment_id": str(getattr(violation, "fragment_id", "") or ""),
                "description": str(
                    getattr(violation, "issue_desc", "")
                    or getattr(violation, "description", "")
                    or ""
                )[:120],
            }
            for violation in (getattr(result, "violations", None) or [])
            if str(
                getattr(
                    getattr(violation, "severity", None),
                    "value",
                    getattr(violation, "severity", ""),
                )
            ).lower()
            in {"critical", "error", "major"}
        ]
        result.metadata["repair_stagnated"] = True
        result.metadata["repair_stagnated_findings"] = entries
        result.metadata["products_changed_after_repair"] = list(changed_products)
        state.execution.needs_human_review = True
        state.execution.human_intervention_info = {
            **(state.execution.human_intervention_info or {}),
            "reason": "quality_repair_stagnated",
            "message": (
                "自动修复后相同问题仍反复出现，已停止自动重试；"
                "请人工检查问题清单后选择继续、修复或中止。"
            ),
            "stagnant_findings": entries,
        }
        warning(
            f"质量修复收敛失败：相同问题已连续"
            f"{state.domain.quality_repair_stagnant_rounds + 1}轮未消除，转人工"
        )

    def _record_ingestion_and_errors(self, state: WorkflowState, result: Any) -> None:
        """在最终产物与复审结论确定后执行入库判定并登记错误来源。"""
        _sync_audit_stats(result)
        # 入库策略与 WorkflowMemory 共用；按整批审计结果判定一次（FR-045）
        # 忠实度修复等待重建/复审期间不得提前把旧提示词入库。
        pending_repair = state.domain.repair_state.pending_round
        if (
            state.domain.instructions
            and not state.domain.fidelity_rebuild_pending
            and not state.domain.fidelity_reaudit_pending
            and not state.domain.repair_state.rebuild_pending
            and not state.domain.repair_state.reaudit_pending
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
        artifacts = {
            PipelineNode.PARSE_SCRIPT: getattr(state.domain, "parsed_script", None),
            PipelineNode.SEGMENT_SHOT: getattr(state.domain, "shot_sequence", None),
            PipelineNode.SPLIT_VIDEO: getattr(state.domain, "fragment_sequence", None),
            PipelineNode.CONVERT_PROMPT: getattr(state.domain, "instructions", None),
        }
        for node in nodes:
            detector = detectors.get(node)
            if detector is None:
                continue
            stage_key, detect = detector
            try:
                issues = detect() or []
                self.workflow_memory.store_stage_issues(stage_key, issues)
                # 本轮重新检测后，旧的人工项若已消除必须清除，避免跨轮累积。
                metadata = getattr(artifacts.get(node), "metadata", None)
                if isinstance(metadata, dict):
                    metadata.pop("requires_manual_fix", None)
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
            "APPEARANCE_ANCHOR_POLLUTED",
            "FRAGMENT_NO_ELEMENTS",
            "FRAGMENT_ELEMENT_MISMATCH",
        }

        def _code_of(item: Any) -> str:
            if isinstance(item, dict):
                return str(item.get("issue_code") or "").strip().upper()
            return str(getattr(item, "issue_code", "") or "").strip().upper()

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
            fresh_items: list[dict[str, Any]] = []
            seen_keys: set[tuple[str, str, str]] = set()
            for issue in issues:
                entry = manual_fix_entry(node.value, issue)
                key = (entry["issue_code"], entry["fragment_id"], entry["reason"])
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                fresh_items.append(entry)
            if fresh_items:
                # 用本轮残留问题替换旧人工项，避免已消除问题跨轮累积。
                metadata["requires_manual_fix"] = fresh_items[:20]
                warning(
                    f"阶段 {node.value} 修复后仍有{len(fresh_items)}个问题未消除，"
                    f"已登记为人工处理项"
                )
            else:
                metadata.pop("requires_manual_fix", None)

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
