"""人工干预决策回归测试。

覆盖人工选择 ABORT 后被循环计数误判为 FAILED、错误处理器超限后
默认回到剧本解析导致无限重启的问题。
"""

import pytest
from langgraph.graph import END

from penshot.core.domain.quality_models import (
    AuditStatus,
    QualityAuditReport,
)
from penshot.engine.community.workflow.human_decision_intervention import (
    HumanIntervention,
)
from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_models import (
    PipelineNode,
    PipelineState,
)
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.ports.human import HumanApprovalRequired


def _state() -> WorkflowState:
    """构造最小工作流状态"""
    return WorkflowState.from_raw_script("测试剧本内容")


class TestHumanInterventionDecision:
    """人工干预后的决策"""

    def test_abort_is_honored_even_if_loop_count_exceeded(self):
        """人工选择 ABORT 时，不应被人工节点循环计数覆盖为 FAILED"""
        decision = PipelineDecision()
        state = _state()
        state.execution.human_feedback = {"decision": "ABORT"}
        state.execution.node_current_loops[PipelineNode.HUMAN_INTERVENTION] = 10

        result = decision.decide_after_human(state)

        assert result == PipelineState.ABORT
        assert state.execution.should_abort is True
        assert state.execution.recovery_flags["should_abort"] is True

    def test_repeated_abort_stays_terminal(self):
        """重复选择 ABORT 时仍应返回中止，而不是再次转人工"""
        decision = PipelineDecision()
        state = _state()
        state.execution.human_feedback = {"decision": "ABORT"}

        first = decision.decide_after_human(state)
        second = decision.decide_after_human(state)

        assert first == PipelineState.ABORT
        assert second == PipelineState.ABORT

    def test_first_continue_is_not_treated_as_loop_exceeded(self):
        """首次选择 CONTINUE 不应因 HUMAN_INTERVENTION 上限被误判超限"""
        decision = PipelineDecision()
        state = _state()
        state.execution.human_feedback = {"decision": "CONTINUE"}

        result = decision.decide_after_human(state)

        assert result == PipelineState.SUCCESS

    def test_continue_recovers_after_loop_exceeded(self):
        """人工恢复决策必须清除历史超限标记，不能再次被判 FAILED"""
        decision = PipelineDecision()
        state = _state()
        state.execution.human_feedback = {"decision": "CONTINUE"}
        state.execution.node_current_loops[PipelineNode.HUMAN_INTERVENTION] = 2
        state.execution.node_loop_exceeded[PipelineNode.HUMAN_INTERVENTION] = True
        state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 3
        state.execution.node_loop_exceeded[PipelineNode.AUDIT_QUALITY] = True

        result = decision.decide_after_human(state)

        assert result == PipelineState.SUCCESS
        assert not state.execution.node_loop_exceeded.get(PipelineNode.AUDIT_QUALITY)
        assert not state.execution.node_loop_exceeded.get(
            PipelineNode.HUMAN_INTERVENTION
        )

    def test_retry_recovers_and_clears_exceeded_flags(self):
        """重新开始决策应重置循环守卫，使流水线重新获得执行预算"""
        decision = PipelineDecision()
        state = _state()
        state.execution.human_feedback = {"decision": "RETRY"}
        state.execution.node_current_loops[PipelineNode.AUDIT_QUALITY] = 3
        state.execution.node_loop_exceeded[PipelineNode.AUDIT_QUALITY] = True

        result = decision.decide_after_human(state)

        assert result == PipelineState.NEEDS_RETRY
        assert state.execution.node_loop_exceeded == {}
        assert (
            state.execution.node_current_loops.get(PipelineNode.AUDIT_QUALITY, 0) == 0
        )

    def test_escalate_keeps_waiting_for_human_decision(self):
        """升级处理不应耗尽人工节点循环，而应继续等待新决策"""
        decision = PipelineDecision()
        state = _state()
        state.execution.human_feedback = {"decision": "ESCALATE"}

        for _ in range(3):
            assert decision.decide_after_human(state) == PipelineState.NEEDS_HUMAN

    def test_continue_after_audit_failure_runs_continuity_check(self):
        """质量审查转人工放行后不得直接输出，应先补跑连续性检查。"""
        decision = PipelineDecision()
        state = _state()
        state.domain.audit_report = QualityAuditReport(
            status=AuditStatus.CRITICAL_ISSUES
        )
        state.execution.human_feedback = {"decision": "CONTINUE"}

        result = decision.decide_after_human(state)

        assert result == PipelineNode.CONTINUITY_CHECK.value

    def test_continue_after_continuity_already_checked_goes_to_output(self):
        """连续性检查已执行过时，人工 CONTINUE 恢复原有输出路径。"""
        decision = PipelineDecision()
        state = _state()
        state.domain.audit_report = QualityAuditReport(
            status=AuditStatus.CRITICAL_ISSUES
        )
        state.domain.continuity_rounds = [{"round_index": 1}]
        state.execution.human_feedback = {"decision": "CONTINUE"}

        result = decision.decide_after_human(state)

        assert result == PipelineState.SUCCESS

    def test_error_handler_exhausted_ends_workflow(self):
        """错误处理器循环超限后应终止流程，不能回到剧本解析"""
        decision = PipelineDecision()
        state = _state()
        state.execution.node_current_loops[PipelineNode.ERROR_HANDLER] = 5
        state.errors.error_messages = ["剧本解析节点循环检查失败"]

        result = decision.decide_next_after_error(state)

        assert result == END

    def test_abort_flag_takes_priority_over_retry_limit(self):
        """已标记中止时，即使总重试耗尽也应返回 ABORT"""
        decision = PipelineDecision()
        state = _state()
        state.execution.total_retries = 100
        state.execution.recovery_flags["should_abort"] = True

        result = decision.decide_after_error(state)

        assert result == PipelineState.ABORT


class _Port:
    """固定返回或抛出的人工决策端口。"""

    def __init__(self, payload=None, exc=None):
        self.payload = payload
        self.exc = exc
        self.context = None

    def request_decision(self, context):
        self.context = context
        if self.exc is not None:
            raise self.exc
        return self.payload


def _nodes(port) -> WorkflowNodes:
    """绕过重型初始化，仅装配人工干预所需字段。"""
    nodes = object.__new__(WorkflowNodes)
    nodes.human_decision_port = port
    nodes.human_intervention = HumanIntervention(timeout_seconds=1)
    return nodes


def test_human_node_propagates_approval_required():
    """端口要求暂停时必须抛出暂停信号，不能被兜底逻辑吞掉。"""
    state = _state()
    state.execution.needs_human_review = True
    port = _Port(exc=HumanApprovalRequired("human_approval"))

    with pytest.raises(HumanApprovalRequired):
        _nodes(port).human_intervention_node(state)

    assert port.context["task_id"] == state.input.task_id
    assert port.context["execution_id"] == state.input.task_id
    assert port.context["step_id"] == "HUMAN_INTERVENTION"
    assert port.context["intervention_id"] == (
        f"{state.input.task_id}:HUMAN_INTERVENTION"
    )
    assert port.context["request_type"] == "APPROVAL"


def test_human_node_applies_canonical_response_payload():
    """简化协议 response_type/response_payload 能直接驱动审批结果。"""
    state = _state()
    state.execution.needs_human_review = True
    edit = {"asset_id": "char_001", "image_prompt": "canonical prompt"}
    port = _Port(
        {
            "intervention_id": f"{state.input.task_id}:HUMAN_INTERVENTION",
            "response_type": "repair",
            "response_payload": {"asset_edits": [edit], "raw_input": "canonical"},
        }
    )

    result = _nodes(port).human_intervention_node(state)

    feedback = result.execution.human_feedback
    assert feedback["decision"] == "REPAIR"
    assert feedback["response_type"] == "repair"
    assert feedback["intervention_id"].endswith(":HUMAN_INTERVENTION")
    assert feedback["raw_input"] == "canonical"
    assert result.execution.asset_prompt_edits == [edit]


def test_human_node_applies_port_decision():
    """恢复后端口返回的审批结果写入工作流状态。"""
    state = _state()
    state.execution.needs_human_review = True
    edit = {"asset_id": "char_001", "image_prompt": "new prompt"}
    port = _Port({"decision": "repair", "asset_edits": [edit]})

    result = _nodes(port).human_intervention_node(state)

    assert result.execution.human_feedback["decision"] == "REPAIR"
    assert result.execution.asset_prompt_edits == [edit]
    assert result.execution.needs_human_review is False


def test_human_node_edit_asset_without_edits_falls_back_to_continue():
    """选择编辑资产但没有有效编辑时回退为继续。"""
    state = _state()
    state.execution.needs_human_review = True
    port = _Port({"decision": "EDIT_ASSET", "asset_edits": []})

    result = _nodes(port).human_intervention_node(state)

    assert result.execution.human_feedback["decision"] == "CONTINUE"


def test_human_node_escalate_requests_decision_again():
    """ESCALATE 回到人工节点时应重新请求决策，而不是默认继续。"""
    state = _state()
    state.execution.needs_human_review = False
    state.execution.human_feedback = {"decision": "ESCALATE"}
    port = _Port({"decision": "CONTINUE"})

    result = _nodes(port).human_intervention_node(state)

    assert port.context is not None
    assert result.execution.human_feedback["decision"] == "CONTINUE"
    assert result.execution.human_feedback["auto_decision"] is False
