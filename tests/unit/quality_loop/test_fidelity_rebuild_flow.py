"""剧本忠实度修复闭环与 SPLIT_VIDEO 重建路由的集成回归测试。"""

from types import SimpleNamespace

from penshot.agents.storyboard_generator.video_splitter_models import FragmentSequence
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_loop.repair_executors import RepairExecutorRegistry
from penshot.core.domain.quality_models import AuditStatus, QualityAuditReport
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence
from penshot.engine.community.retrieval.ingestion_policy import (
    REASON_QUALITY_GATE_BLOCKED,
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


def _parsed_script() -> ParsedScript:
    return ParsedScript(
        metadata={"script_id": "SN_FIDELITY"},
        title="夜归",
        scenes=[
            SceneInfo(
                id="scene_1",
                location="客厅",
                elements=[
                    BaseElement(
                        id="e_action_1",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="周宁推开门，走进客厅。",
                        character="周宁",
                        duration=2.5,
                    ),
                    BaseElement(
                        id="e_dialogue_1",
                        type=ElementType.DIALOGUE,
                        sequence=2,
                        content="你还没睡？",
                        character="周宁",
                        duration=2.0,
                    ),
                ],
            )
        ],
    )


def _instructions() -> AIVideoInstructions:
    return AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="客厅空镜",
                duration=3.0,
            )
        ]
    )


def _report() -> QualityAuditReport:
    report = QualityAuditReport(status=AuditStatus.PASSED, score=95.0, violations=[])
    report.detection_score = 95.0
    report.post_repair_score = 95.0
    return report


def _nodes(report: QualityAuditReport, *, registry=None):
    nodes = object.__new__(WorkflowNodes)
    nodes._update_task_progress = lambda *args, **kwargs: None
    nodes._complete_stage = lambda *args, **kwargs: None
    nodes.workflow_memory = SimpleNamespace(
        get_memory_list=lambda *args, **kwargs: [],
        store_short_term_memory=lambda *args, **kwargs: None,
        store_short_term_value=lambda *args, **kwargs: None,
        append_memory_value=lambda *args, **kwargs: [],
    )
    nodes.quality_auditor = SimpleNamespace(qa_process=lambda *args, **kwargs: report)
    nodes.knowledge_manager = SimpleNamespace(
        count_active_templates=lambda script_id=None: 1,
        save_successful_prompt=lambda **kwargs: None,
    )
    nodes.storage = SimpleNamespace(save_obj_result=lambda *args, **kwargs: None)
    if registry is not None:
        nodes.repair_executor_registry = registry
    return nodes


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script("周宁推开门，走进客厅。\n周宁：你还没睡？")
    state.input.script_id = "SN_FIDELITY"
    state.input.task_id = "TSK_FIDELITY"
    state.domain.parsed_script = _parsed_script()
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_1",
                scene_id="scene_1",
                description="门外走廊空镜。",
                start_time=0.0,
                duration=2.0,
            )
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(fragments=[])
    state.domain.instructions = _instructions()
    return state


def test_audit_repairs_missing_events_then_routes_to_split_video():
    """忠实度修复后不得直接通过，必须标记重建并路由到 SPLIT_VIDEO。"""
    state = _state()
    report = _report()
    nodes = _nodes(report)
    saved: list[dict] = []
    nodes.knowledge_manager.save_successful_prompt = lambda **kwargs: saved.append(
        kwargs
    )

    nodes.quality_audit_node(state)

    # 两个缺失问题（事件 + 对白）在同一修复周期内都被补齐，且按来源顺序与时间线落位。
    shots = state.domain.shot_sequence.shots
    assert [shot.element_ids for shot in shots] == [
        [],
        ["e_action_1"],
        ["e_dialogue_1"],
    ]
    assert [shot.start_time for shot in shots] == [0.0, 2.0, 4.5]
    assert state.domain.fidelity_rebuild_pending is True
    assert state.domain.fidelity_reaudit_pending is True
    assert report.status == AuditStatus.NEEDS_REVIEW
    assert saved == []

    decision = PipelineDecision().decide_after_audit(state)
    assert decision == PipelineNode.SPLIT_VIDEO.value
    assert state.domain.fidelity_rebuild_pending is False


def test_audit_blocked_without_executor_blocks_ingestion_and_keeps_contract():
    """无可用修复器时阻断必须落违规项、保留旧 quality_gate 契约并禁止入库。"""
    state = _state()
    report = _report()
    nodes = _nodes(report, registry=RepairExecutorRegistry())
    saved: list[dict] = []
    nodes.knowledge_manager.save_successful_prompt = lambda **kwargs: saved.append(
        kwargs
    )

    nodes.quality_audit_node(state)

    assert report.status == AuditStatus.CRITICAL_ISSUES
    assert any(
        violation.issue_code == "SCRIPT_EVENT_NOT_COVERED"
        for violation in report.violations
    )
    gate = report.metadata["quality_gate"]
    assert gate["status"] == REASON_QUALITY_GATE_BLOCKED
    assert gate["blocking"] is True
    assert gate["ingestion_allowed"] is False
    assert gate["fidelity_gate"]["status"] == "blocked"
    assert saved == []
    assert state.execution.needs_human_review is True
    assert state.domain.human_review_records[-1]["status"] == "pending"
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def test_human_approval_resets_cycle_and_routes_to_audit():
    """人工批准忠实度审核后重置修复周期并回到审计，而不是直接输出。"""
    state = _state()
    state.execution.human_intervention_info = {
        "reason": "script_fidelity_repair_loop_manual_review",
        "review_id": "TSK_FIDELITY:script-fidelity:1:0",
    }
    state.domain.human_review_records.append(
        {"review_id": "TSK_FIDELITY:script-fidelity:1:0", "status": "pending"}
    )
    state.domain.reflection_history = [{"round_index": 1, "finding_fingerprint": "old"}]

    nodes = object.__new__(WorkflowNodes)
    nodes.human_intervention = HumanIntervention(timeout_seconds=1)
    nodes._apply_human_decision(state, {"decision": "APPROVE"})
    state.execution.human_feedback = {"decision": "APPROVE"}

    decision = PipelineDecision().decide_after_human(state)

    assert decision == PipelineNode.AUDIT_QUALITY.value
    assert state.domain.fidelity_reaudit_pending is True
    assert state.domain.reflection_history == []
    assert state.domain.reflection_plan is None
    assert state.execution.human_intervention_info["reason"] == (
        "script_fidelity_reaudit_pending"
    )
    assert state.domain.human_review_records[-1]["status"] == "resolved"
