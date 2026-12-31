"""人工 CONTINUE 无进展计数边界测试。"""

from __future__ import annotations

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


def _state() -> WorkflowState:
    return WorkflowState.from_raw_script(
        "周宁推门进入客厅。", script_id="SN_CONTINUE", task_id="TSK_CONTINUE"
    )


def test_continue_no_progress_counter_survives_continue_decisions():
    """人工连续选择 CONTINUE 且产物无进展时，计数不能被流程重置为空转。"""
    state = _state()
    state.execution.human_intervention_info = {
        "reason": "script_fidelity_repair_loop_manual_review",
        "review_id": "TSK_CONTINUE:script-fidelity:1:0",
        "no_repair_progress": True,
    }
    state.domain.human_review_records.append(
        {"review_id": "TSK_CONTINUE:script-fidelity:1:0", "status": "pending"}
    )
    nodes = object.__new__(WorkflowNodes)
    nodes.human_intervention = HumanIntervention(timeout_seconds=1)

    nodes._apply_human_decision(state, {"decision": "CONTINUE"})
    assert PipelineDecision().decide_after_human(state) == (
        PipelineNode.AUDIT_QUALITY.value
    )
    assert state.domain.repair_state.human_continue_no_progress == 1

    nodes._apply_human_decision(state, {"decision": "CONTINUE"})
    assert PipelineDecision().decide_after_human(state) == PipelineState.NEEDS_HUMAN
    assert state.domain.repair_state.human_continue_no_progress == 2


def test_continue_with_real_progress_resets_no_progress_counter():
    state = _state()
    state.execution.human_intervention_info = {
        "reason": "script_fidelity_reaudit_pending",
        "no_repair_progress": False,
    }
    state.execution.human_feedback = {"decision": "CONTINUE"}
    state.domain.repair_state.human_continue_no_progress = 2

    decision = PipelineDecision().decide_after_human(state)

    assert decision == PipelineNode.AUDIT_QUALITY.value
    assert state.domain.repair_state.human_continue_no_progress == 0
