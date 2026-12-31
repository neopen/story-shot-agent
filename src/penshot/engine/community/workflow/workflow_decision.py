"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_decision.py
@Description: 决策函数类 - 控制工作流分支逻辑
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/26 16:12
"""

from datetime import datetime
from typing import Any

from langgraph.graph import END

from penshot.agents.quality_validator.continuity.contract_repair import (
    build_contract_repair_params,
    merge_repair_params,
    merge_violations,
    register_script_characters,
)
from penshot.agents.quality_validator.continuity.contract_validator import (
    validate_fragment_sequence,
    validate_shot_sequence,
)
from penshot.core.domain.quality_loop.repair_state import (
    rebuild_budget_exhausted_reason,
)
from penshot.core.domain.quality_models import (
    AuditStatus,
    QualityAuditReport,
    SeverityLevel,
)
from penshot.engine.community.workflow.workflow_logger import (
    WorkflowLogger,
    get_workflow_logger,
)
from penshot.engine.community.workflow.workflow_models import (
    AgentStage,
    PipelineNode,
    PipelineState,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.harness.human.human_decision_converter import HumanDecisionConverter
from penshot.logger import debug, error, info, warning


class PipelineDecision:
    """决策函数类 - 控制工作流分支逻辑

    职责说明：
    1. 每个函数接收 WorkflowState 作为输入
    2. 根据当前状态数据做出决策判断
    3. 返回 PipelineState 枚举值，指示下一步应该做什么
    4. 决策结果将决定工作流的下一个节点

    设计原则：
    - 保持函数纯净，不修改传入的状态对象
    - 明确的错误处理和日志记录
    - 合理的状态转换逻辑
    - 考虑重试机制和人工干预需求
    """

    def __init__(self, workflow_logger: WorkflowLogger | None = None):
        """初始化决策函数"""
        self.converter = HumanDecisionConverter()
        # 未显式传入时使用进程级日志器，保证独立构造也能输出重试指标
        self.workflow_logger = workflow_logger or get_workflow_logger()

    def decide_after_parsing(self, state: WorkflowState) -> PipelineState:
        """

        剧本解析后的决策

        决策逻辑：
        1. 检查解析结果是否存在
        2. 检查解析结果是否有效
        3. 根据重试次数决定：重试次数过多则进入人工干预

        可能的返回状态：
        - SUCCESS: 解析成功，可以继续下一步
        - NEEDS_HUMAN: 解析数据有问题且重试次数超限，需要人工判断
        - RETRY: 解析数据有问题但还有重试机会
        - FAILED: 解析完全失败

        Args:
            state: 包含解析结果的工作流状态

        Returns:
            PipelineState: 决策结果
        """
        # 检查节点循环限制
        loop_decision, loop_reason = self._check_and_increment_node_loop(
            state, PipelineNode.PARSE_SCRIPT
        )
        if loop_decision != PipelineState.SUCCESS:
            state.errors.error_messages.append(
                f"剧本解析节点循环检查失败: {loop_reason}"
            )
            return loop_decision

        parsed_script = state.domain.parsed_script

        # 检查解析结果是否存在
        if not parsed_script:
            error("剧本解析，数据为空")
            # 检查是否还有重试机会
            can_retry, retry_reason = self._can_retry_stage(
                state, PipelineNode.PARSE_SCRIPT
            )
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.PARSE_SCRIPT)
                warning(f"剧本解析数据为空，{retry_reason}，准备重试")
                return PipelineState.NEEDS_RETRY
            else:
                error(f"剧本解析数据为空，且{retry_reason}，需要人工干预")
                return PipelineState.NEEDS_HUMAN

        # 检查解析质量
        if not parsed_script.is_valid:
            error("剧本解析，数据有问题")
            # 检查是否还有重试机会
            can_retry, retry_reason = self._can_retry_stage(
                state, PipelineNode.PARSE_SCRIPT
            )
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.PARSE_SCRIPT)
                warning(f"剧本解析数据无效，{retry_reason}，准备重试")
                return PipelineState.NEEDS_RETRY
            else:
                error(f"剧本解析数据无效，且{retry_reason}，需要人工干预")
                return PipelineState.NEEDS_HUMAN

        # 检查场景数量
        if not parsed_script.scenes or len(parsed_script.scenes) < 1:
            error("剧本解析，没有找到任何场景")
            # 检查是否还有重试机会
            can_retry, retry_reason = self._can_retry_stage(
                state, PipelineNode.PARSE_SCRIPT
            )
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.PARSE_SCRIPT)
                warning(f"剧本解析没有找到场景，{retry_reason}，准备重试")
                return PipelineState.NEEDS_RETRY
            else:
                error(f"剧本解析没有找到场景，且{retry_reason}，需要人工干预")
                return PipelineState.NEEDS_HUMAN

        # 解析成功，重置该阶段的重试计数
        state.execution.stage_current_retries[PipelineNode.PARSE_SCRIPT] = 0

        # 解析成功，可以继续下一步
        return PipelineState.SUCCESS

    def decide_after_assets(self, state: WorkflowState) -> PipelineState:
        """资产锚点生成后的决策（M0.4.2）

        决策逻辑：
        1. 缺少剧本解析结果时判定失败；
        2. 资产生成失败或未启用不阻断主流程（仅保留提示词，由下游首帧指令兜底）；
        3. 其余情况继续进入镜头拆分。

        Returns:
            PipelineState: SUCCESS/VALID 均进入镜头拆分；FAILED 进入错误处理
        """
        stage = PipelineNode.GENERATE_ASSETS
        state.execution.last_node = stage

        if self._structured_rebuild_active(state):
            budget_reason = rebuild_budget_exhausted_reason(state.domain.repair_state)
            if budget_reason:
                return self._block_on_structured_budget(state, budget_reason)
        else:
            loop_decision, loop_reason = self._check_and_increment_node_loop(
                state, stage
            )
            if loop_decision != PipelineState.SUCCESS:
                state.errors.error_messages.append(
                    f"资产锚点生成节点循环检查失败: {loop_reason}"
                )
                return PipelineState.FAILED

        if state.domain.parsed_script is None:
            error("资产锚点生成后，剧本解析结果为空")
            return PipelineState.FAILED

        report = state.domain.asset_report or {}
        if report.get("enabled") and not report.get("generated"):
            # 已启用文生图但全部失败：保留提示词并继续，避免阻断分镜产出
            warning(
                f"资产锚点全部生成失败，继续主流程: "
                f"errors={report.get('errors', [])[:3]}"
            )
            return PipelineState.VALID

        # 成功（含未启用/部分失败）重置该阶段重试计数
        state.execution.stage_current_retries[stage] = 0
        return PipelineState.SUCCESS

    def decide_after_splitting(self, state: WorkflowState) -> PipelineState:
        """镜头拆分后的决策

        决策逻辑：
        1. 检查拆分结果是否存在
        2. 检查是否有过长镜头
        3. 根据重试次数和问题严重性决定

        可能的返回状态：
        - SUCCESS: 拆分成功，可以继续下一步
        - RETRY: 有可重试的问题，重试当前节点
        - NEEDS_REPAIR: 需要修复后重试
        - FAILED: 拆分完全失败

        Args:
            state: 包含镜头序列的工作流状态

        Returns:
            PipelineState: 决策结果
        """
        # 检查节点循环限制：结构化修复驱动的重建只判预算，不消耗图节点循环配额
        if self._structured_rebuild_active(state):
            budget_reason = rebuild_budget_exhausted_reason(state.domain.repair_state)
            if budget_reason:
                return self._block_on_structured_budget(state, budget_reason)
        else:
            loop_decision, loop_reason = self._check_and_increment_node_loop(
                state, PipelineNode.SEGMENT_SHOT
            )
            if loop_decision != PipelineState.SUCCESS:
                state.errors.error_messages.append(
                    f"镜头拆分节点循环检查失败: {loop_reason}"
                )
                # 保留决策层原始语义（NEEDS_HUMAN / FAILED），避免把人工干预改写成错误处理
                return loop_decision

        # 检查阶段重试限制
        can_retry, retry_reason = self._can_retry_stage(
            state, PipelineNode.SEGMENT_SHOT
        )

        shot_sequence = state.domain.shot_sequence

        if not shot_sequence or len(shot_sequence.shots) < 1:
            error("镜头拆分，数据为空")
            return PipelineState.FAILED

        # 检查是否有过短镜头
        short_shots = [
            s
            for s in shot_sequence.shots
            if s.duration < state.config.min_shot_duration
        ]
        if short_shots:
            if can_retry:
                # 增加重试计数
                state = self._increment_stage_retry(state, PipelineNode.SEGMENT_SHOT)
                warning(f"镜头拆分，发现{len(short_shots)}个过短镜头，{retry_reason}")
                return PipelineState.NEEDS_RETRY
            else:
                # 不能重试，需要修复
                warning(f"镜头拆分，发现{len(short_shots)}个过短镜头，但{retry_reason}")
                return PipelineState.NEEDS_REPAIR

        # 检查是否有过长镜头
        long_shots = [
            s
            for s in shot_sequence.shots
            if s.duration > state.config.max_shot_duration
        ]
        if long_shots:
            if can_retry:
                # 增加重试计数
                state = self._increment_stage_retry(state, PipelineNode.SEGMENT_SHOT)
                warning(f"镜头拆分，发现{len(long_shots)}个过长镜头，{retry_reason}")
                return PipelineState.NEEDS_RETRY
            else:
                # 不能重试，需要修复
                warning(f"镜头拆分，发现{len(long_shots)}个过长镜头，但{retry_reason}")
                return PipelineState.NEEDS_REPAIR

        # 契约校验（Validator）：镜头主角色必须属于一致性契约
        contract_issues = validate_shot_sequence(shot_sequence, state.domain.contract)
        if contract_issues:
            # 剧本真实角色直接补登记进契约并复检，避免重跑 LLM 无法消除的空转
            self._register_missing_contract_characters(state, contract_issues)
            contract_issues = validate_shot_sequence(
                shot_sequence, state.domain.contract
            )
        if contract_issues:
            # 契约违规项同时转换为 Repairer 修复参数，供下次切镜消费
            self._attach_contract_repair_params(
                state, contract_issues, PipelineNode.SEGMENT_SHOT, shot_sequence
            )
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.SEGMENT_SHOT)
                return PipelineState.NEEDS_RETRY
            return PipelineState.NEEDS_REPAIR

        # 拆分成功，重置该阶段的重试计数（可选）
        state.execution.stage_current_retries[PipelineNode.SEGMENT_SHOT] = 0

        return PipelineState.SUCCESS

    def decide_after_fragmenting(self, state: WorkflowState) -> PipelineState:
        """AI分段后的决策

        决策逻辑：
        1. 检查分段结果是否存在
        2. 检查时长合规性（不超过5.2秒）
        3. 检查片段质量（不过短）
        4. 根据问题数量和类型决定

        可能的返回状态：
        - SUCCESS: 分段成功，可以继续下一步
        - NEEDS_REPAIR: 需要修复/调整
        - RETRY: 需要重试
        - NEEDS_HUMAN: 需要人工干预
        - FAILED: 分段完全失败

        Args:
            state: 包含片段序列的工作流状态

        Returns:
            PipelineState: 决策结果
        """
        # 检查节点循环限制：结构化修复驱动的重建只判预算，不消耗图节点循环配额
        if self._structured_rebuild_active(state):
            budget_reason = rebuild_budget_exhausted_reason(state.domain.repair_state)
            if budget_reason:
                return self._block_on_structured_budget(state, budget_reason)
        else:
            loop_decision, loop_reason = self._check_and_increment_node_loop(
                state, PipelineNode.SPLIT_VIDEO
            )
            if loop_decision != PipelineState.SUCCESS:
                state.errors.error_messages.append(
                    f"AI分段节点循环检查失败: {loop_reason}"
                )
                return loop_decision

        # 检查阶段重试限制
        can_retry, retry_reason = self._can_retry_stage(state, PipelineNode.SPLIT_VIDEO)

        fragment_sequence = state.domain.fragment_sequence

        # 检查分段结果是否存在
        if not fragment_sequence or len(fragment_sequence.fragments) < 1:
            error("AI分段后，数据为空")
            return PipelineState.FAILED

        # 检查时长合规性：不能超过5.2秒
        invalid_fragments = [
            f
            for f in fragment_sequence.fragments
            if f.duration > state.config.max_fragment_duration + 1
        ]  # 允许一定的时长波动
        if invalid_fragments:
            if len(invalid_fragments) <= 3:
                # 少量问题，检查是否可以重试
                if can_retry:
                    state = self._increment_stage_retry(state, PipelineNode.SPLIT_VIDEO)
                    warning(
                        f"AI分段后，发现{len(invalid_fragments)}个超长片段，{retry_reason}"
                    )
                    return PipelineState.NEEDS_RETRY
                else:
                    warning(
                        f"AI分段后，发现{len(invalid_fragments)}个超长片段，但{retry_reason}"
                    )
                    return PipelineState.NEEDS_REPAIR
            else:
                # 多个问题，严重失败
                error(f"AI分段后，发现{len(invalid_fragments)}个超长片段，不符合要求")
                return PipelineState.FAILED

        # 检查片段质量：不能过短（小于0.5秒）
        short_fragments = [
            f
            for f in fragment_sequence.fragments
            if f.duration < state.config.min_fragment_duration
        ]
        if short_fragments:
            # 有过短片段，需要修复
            warning(
                f"发现{len(short_fragments)}个过短片段（<{state.config.min_fragment_duration}秒）"
            )
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.SPLIT_VIDEO)
                return PipelineState.NEEDS_REPAIR
            return PipelineState.FAILED

        # 契约校验（Validator）：片段需关联有效镜头，且角色属于一致性契约
        contract_issues = validate_fragment_sequence(
            fragment_sequence, state.domain.shot_sequence, state.domain.contract
        )
        if contract_issues:
            # 剧本真实角色直接补登记进契约并复检，避免重跑 LLM 无法消除的空转
            self._register_missing_contract_characters(state, contract_issues)
            contract_issues = validate_fragment_sequence(
                fragment_sequence, state.domain.shot_sequence, state.domain.contract
            )
        if contract_issues:
            # 契约违规项同时转换为 Repairer 修复参数，供下次切片消费
            self._attach_contract_repair_params(
                state,
                contract_issues,
                PipelineNode.SPLIT_VIDEO,
                state.domain.shot_sequence,
            )
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.SPLIT_VIDEO)
                return PipelineState.NEEDS_REPAIR
            return PipelineState.FAILED

        # 如果分割后片段数和镜头数相同，说明没有真正分割
        shot_count = (
            len(state.domain.shot_sequence.shots) if state.domain.shot_sequence else 0
        )
        fragment_count = len(fragment_sequence.fragments)

        if shot_count > 0 and fragment_count == shot_count and shot_count > 1:
            # 没有进行有效分割，但可能不需要重试（如果已经在合理范围内）
            debug(
                f"片段数({fragment_count})等于镜头数({shot_count})，没有进行分割，但允许继续"
            )

        # 成功，重置重试计数
        state.execution.stage_current_retries[PipelineNode.SPLIT_VIDEO] = 0

        # 分段成功，可以继续下一步
        return PipelineState.SUCCESS

    def decide_after_prompts(self, state: WorkflowState) -> PipelineState:
        """Prompt生成后的决策

        决策逻辑：
        1. 检查提示词结果是否存在
        2. 检查提示词是否为空
        3. 检查提示词长度是否合理
        4. 返回相应的决策状态

        可能的返回状态：
        - SUCCESS: 提示词生成成功
        - VALID: 提示词可用，可以继续质量审查
        - NEEDS_REPAIR: 有空或过长的提示词，需要修复
        - RETRY: 需要重试
        - FAILED: 提示词生成完全失败

        Args:
            state: 包含AI指令的工作流状态

        Returns:
            PipelineState: 决策结果
        """
        # 结构化修复驱动的阶段重建：先判定修复预算，且不重复计入图节点循环上限
        if self._structured_rebuild_active(state):
            budget_reason = rebuild_budget_exhausted_reason(state.domain.repair_state)
            if budget_reason:
                return self._block_on_structured_budget(state, budget_reason)
        else:
            # 检查节点循环限制
            loop_decision, loop_reason = self._check_and_increment_node_loop(
                state, PipelineNode.CONVERT_PROMPT
            )
            if loop_decision != PipelineState.SUCCESS:
                state.errors.error_messages.append(
                    f"提示词生成节点循环检查失败: {loop_reason}"
                )
                return loop_decision

        # 检查阶段重试限制
        can_retry, retry_reason = self._can_retry_stage(
            state, PipelineNode.CONVERT_PROMPT
        )

        instructions = state.domain.instructions

        # 检查提示词结果是否存在
        if not instructions or len(instructions.fragments) < 1:
            error("Prompt生成，数据为空")
            return PipelineState.FAILED

        # 检查是否有空提示词
        empty_prompts = [f for f in instructions.fragments if not f.prompt.strip()]
        if empty_prompts:
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.CONVERT_PROMPT)
                warning(f"发现{len(empty_prompts)}个空提示词，{retry_reason}")
                return PipelineState.NEEDS_RETRY
            else:
                warning(f"发现{len(empty_prompts)}个空提示词，但{retry_reason}")
                return PipelineState.NEEDS_REPAIR

        # 检查提示词长度是否过长（超过300字符）
        long_prompts = [
            f
            for f in instructions.fragments
            if len(f.prompt) > state.config.max_prompt_length * 10
        ]  # 允许一定的长度波动
        if long_prompts:
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.CONVERT_PROMPT)
                warning(f"发现{len(long_prompts)}个过长提示词，{retry_reason}")
                return PipelineState.NEEDS_RETRY
            else:
                warning(f"发现{len(long_prompts)}个过长提示词，但{retry_reason}")
                return PipelineState.NEEDS_REPAIR

        # 检查提示词长度是否过短
        short_prompts = [
            f
            for f in instructions.fragments
            if len(f.prompt) < state.config.min_prompt_length
        ]
        if short_prompts:
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.CONVERT_PROMPT)
                warning(f"发现{len(short_prompts)}个过短提示词，{retry_reason}")
                return PipelineState.NEEDS_RETRY
            else:
                warning(f"发现{len(short_prompts)}个过短提示词，但{retry_reason}")
                return PipelineState.NEEDS_REPAIR

        # 成功，重置重试计数
        state.execution.stage_current_retries[PipelineNode.CONVERT_PROMPT] = 0

        # 提示词可用，进入目标模型路由
        return PipelineState.VALID

    def decide_after_routing(self, state: WorkflowState) -> PipelineState:
        """目标模型路由后的决策（M0.4.3）

        路由为确定性步骤：成功则进入循环检查，失败不阻断主流程（仅记录告警）。
        """
        if not self._structured_rebuild_active(state):
            loop_decision, loop_reason = self._check_and_increment_node_loop(
                state, PipelineNode.ROUTE_MODEL
            )
            if loop_decision != PipelineState.SUCCESS:
                state.errors.error_messages.append(
                    f"目标模型路由节点循环检查失败: {loop_reason}"
                )
                return loop_decision

        instructions = state.domain.instructions
        if not instructions or not instructions.fragments:
            error("目标模型路由后提示词为空")
            return PipelineState.FAILED

        if not instructions.route_plan:
            warning("目标模型路由结果为空，跳过路由并继续质量审查")

        return PipelineState.VALID

    @staticmethod
    def _structured_rebuild_active(state: WorkflowState) -> bool:
        repair_state = state.domain.repair_state
        if repair_state.reaudit_pending:
            return True
        pending = repair_state.pending_round
        return bool(
            pending
            and pending.get("status") == "applied"
            and pending.get("rebuild_from")
        )

    def _block_on_structured_budget(
        self, state: WorkflowState, budget_reason: str
    ) -> PipelineState:
        repair_state = state.domain.repair_state
        stop_reason = f"budget_exhausted:{budget_reason}"
        repair_state.stop_reason = stop_reason
        repair_state.phase = "done"
        repair_state.rebuild_pending = False
        repair_state.rebuild_from = None
        repair_state.reaudit_pending = False
        state.execution.needs_human_review = True
        state.execution.human_intervention_info = {
            **(state.execution.human_intervention_info or {}),
            "reason": "llm_repair_manual_required",
            "stop_reason": stop_reason,
            "message": "结构化修复预算耗尽，已停止自动重建并转人工确认。",
        }
        warning(f"结构化修复预算耗尽，停止自动重建: {stop_reason}")
        return PipelineState.NEEDS_HUMAN

    def decide_after_repair_execute(self, state: WorkflowState) -> str:
        """REPAIR_EXECUTE 提交后：需要重建下游则回到最早失效阶段，否则回审计复审。"""
        repair_state = state.domain.repair_state
        pending = repair_state.pending_round
        target: str | None = None
        if (
            pending
            and pending.get("status") == "applied"
            and pending.get("rebuild_from")
        ):
            target = str(pending["rebuild_from"])
        elif repair_state.rebuild_pending and repair_state.rebuild_from:
            target = repair_state.rebuild_from
        if target:
            repair_state.rebuild_pending = False
            info(f"结构化修复结果待重建：路由到 {target} 重建下游后复审")
            return target
        return PipelineNode.AUDIT_QUALITY.value

    def decide_after_audit(self, state: WorkflowState) -> PipelineState | str:
        """质量审查后的决策

        决策逻辑：
        1. 检查审计报告是否存在
        2. 根据审计状态映射到决策状态
        3. 记录审计决策日志

        映射关系：
        - PASSED -> SUCCESS: 审查通过
        - MINOR_ISSUES -> VALID: 有轻微问题，但可以继续
        - MODERATE_ISSUES -> NEEDS_REPAIR: 有中度问题，需要修复
        - MAJOR_ISSUES -> NEEDS_REPAIR: 有主要问题，需要修复
        - CRITICAL_ISSUES -> RETRY: 有严重问题，应该重试
        - NEEDS_HUMAN -> NEEDS_HUMAN: 需要人工干预
        - FAILED -> FAILED: 审查失败

        Args:
            state: 包含审计报告的工作流状态

        Returns:
            PipelineState: 决策结果
        """
        # 审计结果必须按当前报告重新决策；上游修复后旧结论不能短路路由
        report = state.domain.audit_report

        # 结构化修复规划了新轮次时先进入 REPAIR_EXECUTE（不占用审计节点循环配额）
        repair_state = state.domain.repair_state
        pending_repair = repair_state.pending_round
        if pending_repair and pending_repair.get("status") == "planned":
            info(
                "质量审查规划了结构化修复轮次："
                f"round={pending_repair.get('round_id')}, "
                f"actions={len(pending_repair.get('actions') or [])}"
            )
            return PipelineNode.REPAIR_EXECUTE.value

        # 结构化修复待重建时，回到最早失效阶段
        if repair_state.rebuild_pending:
            target = repair_state.rebuild_from or PipelineNode.SPLIT_VIDEO.value
            repair_state.rebuild_pending = False
            repair_state.rebuild_from = None
            info(f"修复结果要求重建：路由到 {target} 重建下游产物后复审")
            return target

        # 剧本忠实度阻断项必须经过显式的人工确认路径，禁止按普通重试放行。
        human_reason = (state.execution.human_intervention_info or {}).get("reason")
        fidelity_needs_human = human_reason in {
            "script_fidelity_blocked",
            "script_fidelity_repair_executed_reaudit_required",
            "script_fidelity_repair_loop_manual_review",
        }
        if fidelity_needs_human or state.execution.needs_human_review:
            if fidelity_needs_human:
                info("剧本忠实度修复需要人工确认，转人工")
            else:
                info("质量审查标记需要人工确认，转人工")
            state.execution.needs_human_review = True
            return PipelineState.NEEDS_HUMAN

        # 本轮只剩“已登记人工项”时说明没有可自动修复的问题；
        # 该判定必须先于循环上限，否则最后一轮会被误判超限而转入人工。
        manual_only = self._audit_issues_all_manualized(report)

        # 已经可以放行的审计结论不应再被循环上限拦截：
        # 通过、轻微可接受或仅剩人工项时，本来就不需要进入下一轮审计。
        terminal_audit_ok = report is not None and (
            report.status
            in (
                AuditStatus.PASSED,
                AuditStatus.MINOR_ISSUES,
                AuditStatus.WARNING,
                AuditStatus.NEEDS_REVIEW,
            )
            or manual_only
            or (report.status == AuditStatus.FAILED and report.score >= 80.0)
        )

        # 检查节点循环限制
        loop_decision, loop_reason = self._check_and_increment_node_loop(
            state, PipelineNode.AUDIT_QUALITY
        )
        if loop_decision != PipelineState.SUCCESS and not terminal_audit_ok:
            state.errors.error_messages.append(
                f"质量审查节点循环检查失败: {loop_reason}"
            )
            return loop_decision

        # 检查阶段重试限制
        can_retry, retry_reason = self._can_retry_stage(
            state, PipelineNode.AUDIT_QUALITY
        )

        # 检查审计报告是否存在
        if not report:
            if can_retry:
                state = self._increment_stage_retry(state, PipelineNode.AUDIT_QUALITY)
                warning(f"审计报告为空，{retry_reason}")
                return PipelineState.NEEDS_RETRY
            else:
                warning(f"审计报告为空，但{retry_reason}")
                return PipelineState.FAILED

        passed_checks = report.stats.get("passed_checks", 0)
        total_checks = report.stats.get("total_checks", 0)
        metadata = getattr(report, "metadata", None)
        already_recorded = isinstance(metadata, dict) and bool(
            metadata.get("domain_audit_recorded")
        )
        if not already_recorded:
            # 记录审计结果到状态（审计历史挂在嵌套的 domain 状态上）
            state.domain.audit_history.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "status": report.status.value,
                    "score": report.score,
                    "passed_checks": passed_checks,
                    "total_checks": total_checks,
                }
            )

            # 保存最后的审计结果
            state.domain.last_audit_result = {
                "status": report.status.value,
                "score": report.score,
                "passed_checks": passed_checks,
                "total_checks": total_checks,
                "stats": getattr(report, "stats", {}),
            }
            if isinstance(metadata, dict):
                metadata["domain_audit_recorded"] = True

        info(
            f"审计报告详细: 状态={report.status.value}, 分数={report.score}%, 通过={passed_checks}/{total_checks}"
        )

        # 已如实标记人工项的中度问题不重复触发修复，避免耗尽审计循环后转人工超时
        if manual_only:
            unrepaired = [
                v for v in report.violations if v.severity == SeverityLevel.MODERATE
            ]
            warning(
                f"发现{len(unrepaired)}个不可自动修复的质量问题，已标记人工项，继续执行"
            )
            return PipelineState.VALID

        # 修复：即使状态是 FAILED，如果分数足够高，也可以继续
        if report.status == AuditStatus.FAILED:
            if report.score >= 80.0:
                info(f"审计状态为 FAILED 但分数 {report.score}% 较高，视为 VALID 继续")
                return PipelineState.VALID
            elif report.score >= 60.0 and can_retry:
                state = self._increment_stage_retry(state, PipelineNode.AUDIT_QUALITY)
                info(f"审计状态为 FAILED，分数 {report.score}% 中等，重试")
                return PipelineState.NEEDS_RETRY
            else:
                if can_retry:
                    state = self._increment_stage_retry(
                        state, PipelineNode.AUDIT_QUALITY
                    )
                    return PipelineState.NEEDS_RETRY
                else:
                    return PipelineState.NEEDS_REPAIR

        elif report.status == AuditStatus.MINOR_ISSUES:
            issue_count = len(report.violations) if hasattr(report, "violations") else 0
            info(f"发现{issue_count}个轻微问题，自动修复后继续")
            return PipelineState.VALID

        elif report.status in [AuditStatus.MODERATE_ISSUES, AuditStatus.MAJOR_ISSUES]:
            # 获取问题摘要
            violations = report.violations
            error_count = sum(
                1
                for v in violations
                if v.severity in [SeverityLevel.ERROR, SeverityLevel.CRITICAL]
            )
            warning_count = sum(
                1 for v in violations if v.severity == SeverityLevel.WARNING
            )

            # 分类问题 - 使用 issue_code 获取问题类型标识
            critical_types = [
                v.issue_code or v.issue_type.value
                for v in violations
                if v.severity in [SeverityLevel.ERROR, SeverityLevel.CRITICAL]
            ]
            critical_summary = ", ".join(critical_types[:3])

            if error_count > 0:
                warning(
                    f"质量审查发现 {error_count} 个错误、{warning_count} 个警告，需要修复。"
                    f"主要问题: {critical_summary}"
                )
            else:
                info(
                    f"质量审查发现 {warning_count} 个警告，可以继续但建议关注。"
                    f"问题类型: {critical_summary}"
                )

        # 审计状态到决策状态的映射
        decision_map = {
            AuditStatus.PASSED: PipelineState.SUCCESS,
            AuditStatus.MINOR_ISSUES: PipelineState.VALID,
            AuditStatus.MODERATE_ISSUES: PipelineState.NEEDS_REPAIR,
            AuditStatus.MAJOR_ISSUES: PipelineState.NEEDS_REPAIR,
            AuditStatus.CRITICAL_ISSUES: PipelineState.NEEDS_RETRY
            if can_retry
            else PipelineState.NEEDS_HUMAN,
            AuditStatus.NEEDS_HUMAN: PipelineState.NEEDS_HUMAN,
            AuditStatus.WARNING: PipelineState.VALID,
            AuditStatus.NEEDS_REVIEW: PipelineState.VALID,
        }

        decision = decision_map.get(
            report.status,
            PipelineState.NEEDS_RETRY if can_retry else PipelineState.NEEDS_HUMAN,
        )

        # 如果决定重试，增加重试计数
        if decision == PipelineState.NEEDS_RETRY:
            state = self._increment_stage_retry(state, PipelineNode.AUDIT_QUALITY)
            info(
                f"质量审查需要重试: 审计状态={report.status.value}, 已重试{state.execution.stage_current_retries.get(PipelineNode.AUDIT_QUALITY, 0)}次"
            )

        # 如果配置了自动模式，将 NEEDS_HUMAN 转为 NEEDS_RETRY
        elif decision == PipelineState.NEEDS_HUMAN:
            auto_mode = getattr(
                state.input.user_config, "human_intervention_mode", "interactive"
            )
            if auto_mode == "auto":
                info("自动模式已启用，将 NEEDS_HUMAN 转换为 NEEDS_RETRY")
                return PipelineState.NEEDS_RETRY

        info(
            f"质量审查决策: 审计状态={report.status.value}, 决策={decision.value}, 分数={report.score}%"
        )

        return decision

    def decide_after_continuity(self, state: WorkflowState) -> PipelineState | str:
        """连续性检查后的决策

        决策逻辑：
        1. 从 DomainState 读取连续性检查结果
        2. 节点已生成修复参数时，按来源阶段动态路由（返回节点名）
        3. 重试耗尽或无法定位修复阶段时，按问题严重性兜底

        可能的返回状态：
        - SUCCESS: 没有连续性问题（同时重置重试计数）
        - VALID: 仅轻微问题，继续执行
        - NEEDS_HUMAN: 修复重试耗尽或存在需人工确认的问题
        - 阶段节点名（如 ``segment_shot``）：回到问题来源阶段修复

        Args:
            state: 包含连续性问题的的工作流状态

        Returns:
            PipelineState 或目标阶段节点名
        """
        # 检查节点循环限制
        loop_decision, loop_reason = self._check_and_increment_node_loop(
            state, PipelineNode.CONTINUITY_CHECK
        )
        if loop_decision != PipelineState.SUCCESS:
            state.errors.error_messages.append(
                f"连续性检查节点循环检查失败: {loop_reason}"
            )
            return loop_decision

        # 连续性问题由 continuity_check_node 写入 DomainState
        issues = list(state.domain.continuity_issues or [])

        # 如果没有问题，成功并重置重试计数
        if not issues:
            state.execution.stage_current_retries[PipelineNode.CONTINUITY_CHECK] = 0
            state.domain.continuity_retry_count = 0
            state.domain.needs_continuity_repair = False
            return PipelineState.SUCCESS

        # 节点已完成修复参数生成并选定修复阶段：按来源阶段动态路由
        if state.domain.needs_continuity_repair:
            target = state.execution.current_node
            if target and target != PipelineNode.CONTINUITY_CHECK:
                info(f"连续性修复路由到阶段 {target.value}，共{len(issues)}个问题")
                return target.value

        # 重试耗尽或未准备修复参数：按严重性与可修复性兜底
        critical_issues, moderate_issues, minor_issues = (
            self._classify_continuity_issues(issues)
        )
        if critical_issues:
            warning(f"存在{len(critical_issues)}个严重问题，需要人工干预")
            return PipelineState.NEEDS_HUMAN

        # 仍有可自动修复的中度/严重问题未被处理（重试耗尽或无法定位阶段）→ 人工
        minor_ids = {id(i) for i in minor_issues}
        repairable_issues = [
            i
            for i in issues
            if getattr(i, "auto_fixable", True) and id(i) not in minor_ids
        ]
        if repairable_issues:
            warning(
                f"连续性修复无法继续（重试 "
                f"{state.domain.continuity_retry_count}/{state.domain.max_continuity_retries}，"
                f"待修复问题{len(repairable_issues)}），需要人工干预"
            )
            return PipelineState.NEEDS_HUMAN

        # 仅剩剧本结构导致的不可自动修复问题，记录后继续
        warning(
            f"发现{len(moderate_issues) + len(minor_issues)}个不可自动修复的连续性问题，继续执行"
        )
        return PipelineState.VALID

    def decide_after_error(self, state: WorkflowState) -> PipelineState:
        """错误处理后的决策

        决策逻辑：
        1. 检查是否超过重试次数
        2. 分析错误类型
        3. 根据错误类型决定下一步
        4. 支持延迟重试机制

        错误类型分类：
        - 网络/超时错误: 可以重试，可能需要延迟
        - 验证/无效错误: 可恢复错误
        - 配置错误: 需要修复
        - 其他错误: 普通失败

        可能的返回状态：
        - NEEDS_HUMAN: 超过重试次数，需要人工干预
        - RETRY: 网络/超时错误，可以重试
        - VALID: 验证错误，可恢复
        - NEEDS_REPAIR: 配置错误，需要修复
        - FAILED: 其他错误，失败
        - ABORT: 需要中止流程

        Args:
            state: 包含错误信息的工作流状态

        Returns:
            PipelineState: 决策结果
        """
        # 中止标志优先级最高：人工已选择中止或恢复策略判定不可恢复时，
        # 不应再被重试/人工干预分支覆盖。
        if state.execution.should_abort or state.execution.recovery_flags.get(
            "should_abort", False
        ):
            info("检测到中止标志，结束流程")
            return PipelineState.ABORT

        # 检查节点循环限制
        loop_decision, loop_reason = self._check_and_increment_node_loop(
            state, PipelineNode.ERROR_HANDLER
        )
        if loop_decision != PipelineState.SUCCESS:
            state.errors.error_messages.append(
                f"错误处理节点循环检查失败: {loop_reason}"
            )
            return loop_decision

        # 检查全局重试限制
        if state.execution.total_retries >= sum(
            state.execution.stage_max_retries.values()
        ):
            warning(f"总重试次数已达上限: {state.execution.total_retries}")
            return PipelineState.NEEDS_HUMAN

        # 检查是否需要人工干预
        if state.execution.needs_human_review:
            # info("错误需要人工干预")
            return PipelineState.NEEDS_HUMAN

        # ========== 增强的延迟检查逻辑 ==========
        # 1. 检查延迟标志（从recovery_flags获取）
        if state.execution.recovery_flags.get("need_delay", False):
            delay_seconds = state.execution.recovery_flags.get("delay_seconds", 5)
            max_delay = state.execution.recovery_flags.get("max_delay", 60)
            delay_count = state.execution.recovery_flags.get("delay_count", 0)
            total_delay = state.execution.recovery_flags.get("total_delay", 0)

            # 检查是否超过最大延迟时间
            if total_delay + delay_seconds > max_delay:
                warning(
                    f"延迟总时间将超过限制: {total_delay + delay_seconds}/{max_delay}秒"
                )
                return PipelineState.NEEDS_HUMAN

            # 更新延迟计数
            state.execution.recovery_flags["delay_count"] = delay_count + 1
            state.execution.recovery_flags["total_delay"] = total_delay + delay_seconds

            # 检查延迟次数限制
            max_delay_count = state.execution.recovery_flags.get("max_delay_count", 3)
            if delay_count + 1 >= max_delay_count:
                warning(f"延迟次数已达上限: {delay_count + 1}/{max_delay_count}")
                return PipelineState.NEEDS_HUMAN

            # 动态调整延迟时间（指数退避）
            if delay_count > 0:
                delay_seconds = min(delay_seconds * 2, max_delay - total_delay)
                state.execution.recovery_flags["delay_seconds"] = delay_seconds

            info(
                f"错误处理建议延迟 {delay_seconds} 秒后重试 (第{delay_count + 1}次延迟)"
            )

            # 使用同步延迟替代异步延迟，避免事件循环问题
            import time

            info(f"执行延迟 {delay_seconds} 秒...")
            time.sleep(delay_seconds)

            return PipelineState.NEEDS_RETRY

        # 2. 检查错误类型相关的延迟需求
        error_messages = state.errors.error_messages
        if error_messages:
            last_error = error_messages[-1] if error_messages else ""
            error_lower = last_error.lower()

            # 根据错误类型判断是否需要延迟
            delay_needed = False
            delay_seconds = 0

            # 网络相关错误
            if any(
                keyword in error_lower
                for keyword in [
                    "timeout",
                    "connection",
                    "network",
                    "socket",
                    "http",
                    "request failed",
                ]
            ):
                delay_needed = True
                delay_seconds = 3
                info(f"检测到网络/超时错误，需要延迟 {delay_seconds} 秒后重试")

            # API限流错误
            elif any(
                keyword in error_lower
                for keyword in ["rate limit", "too many requests", "429", "quota"]
            ):
                delay_needed = True
                delay_seconds = 10
                info(f"检测到API限流错误，需要延迟 {delay_seconds} 秒后重试")

            # 资源繁忙错误
            elif any(
                keyword in error_lower
                for keyword in ["busy", "resource", "locked", "conflict"]
            ):
                delay_needed = True
                delay_seconds = 2
                info(f"检测到资源繁忙错误，需要延迟 {delay_seconds} 秒后重试")

            # 服务不可用错误
            elif any(
                keyword in error_lower
                for keyword in ["unavailable", "service", "503", "502", "500"]
            ):
                delay_needed = True
                delay_seconds = 5
                info(f"检测到服务不可用错误，需要延迟 {delay_seconds} 秒后重试")

            if delay_needed:
                state.execution.recovery_flags["need_delay"] = True
                state.execution.recovery_flags["delay_seconds"] = delay_seconds
                state.execution.recovery_flags["delay_reason"] = (
                    f"错误类型: {last_error[:100]}"
                )

                # 使用同步延迟
                import time

                info(f"执行延迟 {delay_seconds} 秒...")
                time.sleep(delay_seconds)

                return PipelineState.NEEDS_RETRY

        # 检查修复标志
        if state.execution.recovery_flags.get("need_repair", False):
            repair_type = state.execution.recovery_flags.get("repair_type", "general")

            if repair_type in ["validation", "data"]:
                # 验证或数据错误，可能需要重新解析或调整
                info(f"需要修复验证/数据问题: {repair_type}")
                return PipelineState.NEEDS_REPAIR
            elif repair_type == "configuration":
                # 配置错误，可能需要调整后重试
                info("需要修复配置问题")
                return PipelineState.NEEDS_RETRY
            else:
                # 一般修复
                info(f"需要一般修复: {repair_type}")
                return PipelineState.VALID

        # 硬限制：总重试次数过多时转人工
        if state.execution.total_retries >= 10:
            warning(f"总重试次数过多: {state.execution.total_retries}")
            return PipelineState.NEEDS_HUMAN

        # 默认：可恢复则重试，被标记为不可恢复则转人工
        if not state.execution.recovery_flags.get("can_recover", True):
            warning("错误被标记为不可恢复，转人工处理")
            return PipelineState.NEEDS_HUMAN

        info("错误可恢复，重新开始流程")
        return PipelineState.NEEDS_RETRY

    def decide_next_after_error(self, graph_state: WorkflowState) -> str:
        """错误处理后决定下一个节点"""
        # 1. 先调用决策函数获取错误处理决策
        decision_state = self.decide_after_error(graph_state)  # 返回 PipelineState 枚举

        # 2. 根据决策决定下一个节点
        if decision_state == PipelineState.VALID:
            # 可恢复错误，根据错误来源决定重试节点
            retry_node = self._get_retry_node_based_on_error_source(
                graph_state, PipelineState.VALID
            )
            # 增加重试计数
            self._increment_stage_retry(graph_state, retry_node)
            return retry_node.value  # ← 已经转换为字符串

        elif decision_state == PipelineState.NEEDS_RETRY:
            # 需要重试，根据错误来源决定重试节点
            retry_node = self._get_retry_node_based_on_error_source(
                graph_state, PipelineState.NEEDS_RETRY
            )
            # 增加重试计数
            self._increment_stage_retry(graph_state, retry_node)
            return retry_node.value  # ← 已经转换为字符串

        elif decision_state == PipelineState.NEEDS_REPAIR:
            # 需要修复，通常回到提示词生成
            return PipelineNode.CONVERT_PROMPT.value  # ← 已经转换为字符串

        elif decision_state == PipelineState.NEEDS_HUMAN:
            auto_mode = getattr(
                graph_state.input.user_config, "human_intervention_mode", "interactive"
            )
            if auto_mode == "auto":
                info("自动模式已启用，将 NEEDS_HUMAN 转换为 NEEDS_RETRY")
                return PipelineState.NEEDS_RETRY

            # 需要人工干预
            return PipelineNode.HUMAN_INTERVENTION.value  # ← 已经转换为字符串

        elif decision_state == PipelineState.ABORT:
            # 中止流程
            return END  # ← 直接返回 END

        elif decision_state == PipelineState.FAILED:
            # 错误处理节点已超限或错误不可恢复，终止流程。
            # 不能回退到剧本解析，否则会无限重复解析。
            error("错误处理已超限且无法恢复，终止流程")
            return END

        else:
            # 默认情况，重新开始
            warning(f"未知错误决策: {decision_state}，默认回到剧本解析")
            retry_node = PipelineNode.PARSE_SCRIPT
            # 增加重试计数
            self._increment_stage_retry(graph_state, retry_node)
            return retry_node.value  # ← 已经转换为字符串

    def decide_after_human(self, state: WorkflowState) -> PipelineState:
        """人工干预后的决策

        流程：
        1. 从状态中提取人工输入
        2. 调用转换器进行转换
        3. 根据决策类型返回合适的 PipelineState

        注意：不同决策应该路由到不同的节点，而不是统一到 GENERATE_OUTPUT
        """
        # 从状态中获取人工输入
        human_feedback = state.execution.human_feedback or {}
        raw_input = human_feedback.get("decision", "CONTINUE")
        is_timeout = human_feedback.get("timeout", False)

        # 创建转换上下文
        context = {
            "task_id": state.input.task_id,
            "current_stage": str(state.execution.current_stage),
            "is_timeout": is_timeout,
            "retry_count": state.execution.total_retries,
            "has_errors": len(state.errors.error_messages) > 0
            if state.errors.error_messages
            else False,
        }

        info(f"开始决策处理，原始输入: {raw_input}")

        # 步骤1：标准化输入
        normalized_input = self.converter.normalize_input(raw_input)

        # 步骤2：转换为决策状态
        decision_state = self.converter.convert_to_decision_state(
            normalized_input, context
        )

        # 步骤3：验证决策合理性
        is_valid = self.converter.validate_decision(decision_state, context)

        if not is_valid:
            warning(f"决策验证失败: {decision_state.value}，使用默认继续")
            decision_state = PipelineState.SUCCESS

        # 获取决策描述
        description = self.converter.get_decision_description(decision_state)

        info(
            f"决策完成: {raw_input} -> {normalized_input} -> {decision_state.value} ({description})"
        )

        # 中止是终态决策，必须优先于循环限制。
        # 否则第一次人工干预就会因循环计数被判超限并转成 FAILED，
        # 错误处理器又会再次转回人工干预，形成死循环。
        if decision_state == PipelineState.ABORT:
            state.execution.should_abort = True
            state.execution.recovery_flags["should_abort"] = True
            info("人工决策中止流程，跳过节点循环检查")
            return PipelineState.ABORT

        # 资产编辑属于一次性修正动作，编辑记录已写入 execution.asset_prompt_edits，
        # 直接回到资产生成节点重建计划，不占用人工节点循环次数。
        if decision_state == PipelineState.NEEDS_ASSET_EDIT:
            info("人工编辑资产提示词，返回资产生成节点重建计划")
            return PipelineState.NEEDS_ASSET_EDIT

        # 剧本忠实度修复闭环的人工批准只能恢复到修复/审查路径，不能直接生成输出。
        human_info = state.execution.human_intervention_info or {}
        human_reason = human_info.get("reason")
        human_decision = (state.execution.human_feedback or {}).get("decision")
        no_progress_continue = human_decision == "CONTINUE" and bool(
            human_info.get("no_repair_progress")
        )
        fidelity_resume = human_reason in {
            "script_fidelity_repair_loop_manual_review",
            "script_fidelity_reaudit_pending",
        } and decision_state in (
            PipelineState.SUCCESS,
            PipelineState.VALID,
            PipelineState.NEEDS_RETRY,
            PipelineState.NEEDS_REPAIR,
        )
        fidelity_stagnant = (
            human_reason
            in {
                "script_fidelity_repair_loop_manual_review",
                "script_fidelity_reaudit_pending",
            }
            and no_progress_continue
            and state.domain.repair_state.human_continue_no_progress >= 2
        )
        if fidelity_stagnant:
            warning("忠实度修复连续多轮无进展且人工持续选择 CONTINUE，拒绝继续空转")
            state.execution.needs_human_review = True
            state.execution.human_intervention_info = {
                **(state.execution.human_intervention_info or {}),
                "reason": "script_fidelity_repair_loop_manual_review",
                "message": "连续多轮选择 CONTINUE 但产物无变化，已禁止继续空转；请选择 REPAIR、RETRY、ABORT 或编辑产物。",
            }
            return PipelineState.NEEDS_HUMAN

        if fidelity_resume:
            state.execution.human_intervention_info["approved_for_reaudit"] = True
            state.execution.human_intervention_info["reason"] = (
                "script_fidelity_reaudit_pending"
            )
            # 人工批准开启新的有界修复周期；历史账本保留在 RepairState 中。
            repair_state = state.domain.repair_state
            repair_state.phase = "idle"
            repair_state.pending_round = None
            repair_state.stop_reason = None
            repair_state.rebuild_pending = False
            repair_state.rebuild_from = None
            repair_state.reaudit_pending = True
            repair_state.baseline_snapshot = None
            if not no_progress_continue:
                repair_state.human_continue_no_progress = 0
            info(
                "剧本忠实度人工确认完成，返回质量审查重新执行修复/复审，禁止直接输出。"
            )

        # 人工决策是显式的外部恢复指令：必须先清除历史循环计数与超限标记，
        # 否则人工选择继续/重试后仍会被持久化的 node_loop_exceeded 判为 FAILED，
        # 再次回到人工节点，形成无法恢复的死循环。
        self._reset_loop_guards_for_human_recovery(state)

        # 仅对继续/重试/修复等决策计入人工节点循环
        loop_decision, loop_reason = self._check_and_increment_node_loop(
            state, PipelineNode.HUMAN_INTERVENTION
        )
        if loop_decision != PipelineState.SUCCESS:
            state.errors.error_messages.append(
                f"人工干预节点循环检查失败: {loop_reason}"
            )
            return loop_decision

        if fidelity_resume:
            return PipelineNode.AUDIT_QUALITY.value

        # 质量审查未通过转人工后，人工选择 CONTINUE/APPROVE 也应补跑连续性检查，
        # 避免直接生成输出却留下 not_checked 的连续性报告。
        if (
            decision_state in (PipelineState.SUCCESS, PipelineState.VALID)
            and state.domain.audit_report is not None
            and not state.domain.continuity_rounds
            and not state.domain.continuity_passed
        ):
            info("人工确认继续后补跑连续性检查")
            return PipelineNode.CONTINUITY_CHECK.value

        # 注意：返回的 PipelineState 会被 workflow 的路由映射使用
        # 路由映射在 workflow_pipeline.py 的 HUMAN_INTERVENTION 条件边中定义
        return decision_state

    def decide_after_loop_check(self, graph_state: WorkflowState) -> Any:
        """循环检查后的决策

        决策逻辑：
        1. 检查全局循环是否超限
        2. 节点循环上限由各阶段决策函数统一维护
        3. 根据当前阶段决定下一个节点（返回节点枚举）

        Args:
            graph_state: 工作流状态

        Returns:
            str: 返回节点名称（PipelineNode）或状态（PipelineState）
        """
        # 1. 检查全局循环是否超限
        if (
            graph_state.execution.global_current_loops
            >= graph_state.execution.global_max_loops
        ):
            graph_state.execution.global_loop_exceeded = True
            error(
                f"全局循环超限: {graph_state.execution.global_current_loops}/{graph_state.execution.global_max_loops}"
            )
            return PipelineState.FAILED  # 返回FAILED状态

        # 2. 节点循环上限已由各阶段决策函数统一判定，这里不再重复检查

        # 3. 发出循环警告（如果需要）
        if (
            graph_state.execution.global_current_loops
            >= graph_state.execution.global_max_loops * 0.8
            and not graph_state.execution.loop_warning_issued
        ):
            graph_state.execution.loop_warning_issued = True
            warning(
                f"循环警告: 已使用 {graph_state.execution.global_current_loops}/{graph_state.execution.global_max_loops} 次循环"
            )

        # 4. 根据当前阶段决定下一个节点
        if graph_state.execution.current_stage == AgentStage.SEGMENTER:
            # 更新阶段为SPLITTER
            graph_state.execution.current_stage = AgentStage.SPLITTER
            return PipelineNode.SPLIT_VIDEO
        elif graph_state.execution.current_stage == AgentStage.SPLITTER:
            # 更新阶段为CONVERTER
            graph_state.execution.current_stage = AgentStage.CONVERTER
            return PipelineNode.CONVERT_PROMPT
        elif graph_state.execution.current_stage == AgentStage.CONVERTER:
            # 更新阶段为AUDITOR
            graph_state.execution.current_stage = AgentStage.AUDITOR
            return PipelineNode.AUDIT_QUALITY
        else:
            warning(f"未知阶段: {graph_state.execution.current_stage}")
            return PipelineState.NEEDS_HUMAN

    # ===================================== 私有辅助方法 =====================================
    def _get_retry_node_based_on_error_source(
        self, graph_state: WorkflowState, decision_type: PipelineState
    ) -> PipelineNode:
        """根据错误来源获取重试节点"""
        last_node = graph_state.execution.last_node

        info(
            f"错误处理重试决策: type={decision_type.value}, last_node={last_node.value if last_node else None}"
        )

        # 映射表：错误来源 -> 重试节点
        retry_mapping = {
            PipelineNode.PARSE_SCRIPT: PipelineNode.PARSE_SCRIPT,
            PipelineNode.SEGMENT_SHOT: PipelineNode.SEGMENT_SHOT,
            PipelineNode.SPLIT_VIDEO: PipelineNode.SPLIT_VIDEO,
            PipelineNode.CONVERT_PROMPT: PipelineNode.CONVERT_PROMPT,
            PipelineNode.AUDIT_QUALITY: PipelineNode.CONVERT_PROMPT,  # 审计失败要重新生成提示词
            PipelineNode.CONTINUITY_CHECK: PipelineNode.CONVERT_PROMPT,  # 连续性失败也要重新生成提示词
            PipelineNode.LOOP_CHECK: PipelineNode.PARSE_SCRIPT,  # 循环检查失败重新开始
        }

        if last_node and last_node in retry_mapping:
            return retry_mapping[last_node]
        else:
            # 默认回到剧本解析重新开始
            warning(f"未知错误来源 {last_node}，回到剧本解析重新开始")
            return PipelineNode.PARSE_SCRIPT

    def _can_retry_stage(
        self, state: WorkflowState, stage_node: PipelineNode
    ) -> tuple[bool, str]:
        """检查指定阶段是否可以重试

        Args:
            state: 工作流状态
            stage_node: 阶段

        Returns:
            Tuple[bool, str]: (是否可以重试, 原因说明)
        """
        # 获取该阶段的最大重试次数
        max_retries = state.execution.stage_max_retries.get(stage_node, 2)  # 默认2次

        # 获取当前重试次数
        current_retries = state.execution.stage_current_retries.get(stage_node, 0)

        if current_retries >= max_retries:
            return (
                False,
                f"阶段 '{stage_node}' 重试次数已达上限 ({current_retries}/{max_retries})",
            )

        # 检查循环限制
        if state.execution.global_loop_exceeded:
            return False, "工作流循环次数已超限"

        # 可以重试
        return True, f"阶段 '{stage_node}' 可重试 ({current_retries}/{max_retries})"

    def _increment_stage_retry(
        self, state: WorkflowState, stage_node: PipelineNode
    ) -> WorkflowState:
        """增加指定阶段的重试计数"""
        # 更新阶段重试计数
        current = state.execution.stage_current_retries.get(stage_node, 0)
        state.execution.stage_current_retries[stage_node] = current + 1

        # 更新全局重试统计
        state.execution.total_retries += 1

        max_retries = state.execution.stage_max_retries.get(stage_node, 2)
        self.workflow_logger.log_retry(
            stage_node.value,
            current + 1,
            max_retries,
            reason="阶段重试",
        )

        return state

    def _register_missing_contract_characters(
        self, state: WorkflowState, violations: list[dict[str, Any]]
    ) -> None:
        """把违规项中的契约外角色与剧本角色表比对，剧本真实角色直接补登记进契约

        分镜 LLM 忠实保留的剧本角色（如悬念角色）不属于分镜错误，重跑生成无法消除，
        只会空转消耗调用；契约角色集以剧本角色表为准，补登记后校验即可确定性收敛。
        剧本角色表中不存在的名字属于生成幻觉，留给修复器按建议清除。

        Args:
            state: 工作流状态
            violations: Validator 产出的违规项字典列表
        """
        registered = register_script_characters(
            state.domain.contract, state.domain.parsed_script, violations
        )
        for name in registered:
            info(f"契约补登记剧本角色「{name}」，unknown_character 违规确定性收敛")

    def _attach_contract_repair_params(
        self,
        state: WorkflowState,
        violations: list[dict[str, Any]],
        stage: PipelineNode,
        shot_sequence: Any = None,
    ) -> None:
        """记录契约违规项并生成契约驱动的修复参数

        Validator 在切镜/切片阶段发现的违规项会同时写入审计列表
        与目标阶段的修复参数，让下次执行（Repairer）按契约锚点修正。

        Args:
            state: 工作流状态
            violations: Validator 产出的违规项字典列表
            stage: 目标修复阶段
            shot_sequence: 镜头序列（用于向孤立片段建议有效镜头）
        """
        if not violations:
            return

        state.domain.contract_violations = merge_violations(
            state.domain.contract_violations, violations
        )
        for issue in violations:
            warning(issue.get("message", ""))

        params = build_contract_repair_params(
            violations,
            stage,
            state.domain.contract,
            shot_sequence,
            state.domain.parsed_script,
        )
        if params is None:
            return

        state.domain.repair_params[stage] = merge_repair_params(
            state.domain.repair_params.get(stage), params
        )
        info(f"阶段 {stage.value} 收到契约驱动修复参数，问题类型: {params.issue_types}")

    def _check_node_loop_limit(
        self, state: WorkflowState, stage_node: PipelineNode
    ) -> tuple[bool, str]:
        """检查指定节点的循环限制

        Args:
            state: 工作流状态
            stage_node: 节点

        Returns:
            Tuple[bool, str]: (是否超限, 原因说明)
        """
        # 检查节点循环限制
        if state.execution.node_loop_exceeded.get(stage_node, False):
            max_loops = state.execution.node_max_loops.get(stage_node, 3)
            current_loops = state.execution.node_current_loops.get(stage_node, 0)
            return (
                True,
                f"节点 '{stage_node}' 循环次数超限 ({current_loops}/{max_loops})",
            )

        # 检查全局循环限制
        if state.execution.global_loop_exceeded:
            return (
                True,
                f"全局循环次数超限 ({state.execution.global_current_loops}/{state.execution.global_max_loops})",
            )

        return False, "循环检查通过"

    def _reset_loop_guards_for_human_recovery(self, state: WorkflowState) -> None:
        """人工介入恢复时重置节点与全局循环守卫

        节点循环计数与超限标记会随检查点持久化；人工明确选择继续、重试、
        修复或升级处理后，旧的超限结论不再适用，应重新给予一轮执行预算。
        """
        execution = state.execution
        execution.node_current_loops.clear()
        execution.node_loop_exceeded.clear()
        execution.global_current_loops = 0
        execution.global_loop_exceeded = False
        execution.loop_warning_issued = False
        info("人工已介入，已重置节点循环计数与超限标记")

    def _check_and_increment_node_loop(
        self, state: WorkflowState, stage_node: PipelineNode
    ) -> tuple[PipelineState, str]:
        """检查并处理节点循环（修正版）

        Args:
            state: 工作流状态
            stage_node: 节点

        Returns:
            Tuple[PipelineState, str]: (决策状态, 原因说明)
        """
        # 1. 更新节点循环计数
        current_loops = state.execution.node_current_loops.get(stage_node, 0)
        state.execution.node_current_loops[stage_node] = current_loops + 1

        # 2. 更新全局循环计数（计数挂在嵌套的 execution 状态上，根状态无该属性）
        state.execution.global_current_loops += 1

        # 3. 检查节点循环是否超限
        max_loops = state.execution.node_max_loops.get(stage_node, 3)
        if current_loops + 1 >= max_loops:
            state.execution.node_loop_exceeded[stage_node] = True

            # 根据不同节点类型决定处理方式
            if stage_node in [PipelineNode.SEGMENT_SHOT, PipelineNode.SPLIT_VIDEO]:
                warning(
                    f"节点 {stage_node.value} 循环超限: {current_loops + 1}/{max_loops}"
                )
                return PipelineState.NEEDS_HUMAN, f"节点 {stage_node.value} 循环超限"
            else:
                warning(
                    f"节点 {stage_node.value} 循环超限: {current_loops + 1}/{max_loops}"
                )
                return PipelineState.FAILED, f"节点 {stage_node.value} 循环超限"

        # 4. 检查全局循环是否超限（同上，直接读取嵌套状态字段）
        if state.execution.global_current_loops >= state.execution.global_max_loops:
            state.execution.global_loop_exceeded = True
            return (
                PipelineState.FAILED,
                f"全局循环超限: {state.execution.global_current_loops}/{state.execution.global_max_loops}",
            )

        return (
            PipelineState.SUCCESS,
            f"节点 {stage_node.value} 循环正常 ({current_loops + 1}/{max_loops})",
        )

    def _audit_issues_all_manualized(self, report: QualityAuditReport | None) -> bool:
        """判断本轮审计是否只剩已登记的人工项

        修复器无法自动处理的问题会写入 ``metadata.requires_manual_fix``。
        当所有待处理的中度问题都已在其中如实登记时，本轮不存在可自动修复
        的问题，应直接放行，而不是继续消耗审计循环次数。

        Args:
            report: 当前审计报告，可能为空

        Returns:
            bool: 全部待处理中度问题均已登记人工项时为 True
        """
        if report is None or report.status != AuditStatus.MODERATE_ISSUES:
            return False
        metadata = getattr(report, "metadata", {}) or {}
        manual_codes = {
            str(item.get("issue_code") or "")
            for item in (metadata.get("requires_manual_fix") or [])
            if isinstance(item, dict)
        }
        unresolved = [
            v for v in report.violations if v.severity == SeverityLevel.MODERATE
        ]
        return bool(unresolved) and all(
            (v.issue_code or "") in manual_codes for v in unresolved
        )

    def _classify_continuity_issues(self, issues):
        """分类连续性问题的严重程度"""
        critical = []
        moderate = []
        minor = []

        for issue in issues:
            if hasattr(issue, "severity"):
                severity = issue.severity
                if hasattr(severity, "value"):
                    severity = severity.value
            else:
                severity = issue.get("severity", "moderate")

            if severity in ("critical", "CRITICAL"):
                critical.append(issue)
            elif severity in ("moderate", "MODERATE"):
                moderate.append(issue)
            else:
                minor.append(issue)

        return critical, moderate, minor
