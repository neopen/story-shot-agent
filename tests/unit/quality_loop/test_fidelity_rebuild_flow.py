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
    assert report.stats["total_violations"] >= len(report.violations)
    assert report.stats["critical"] >= 1
    assert all("None" not in message for message in state.errors.error_messages)
    assert state.execution.needs_human_review is True
    assert state.domain.human_review_records[-1]["status"] == "pending"
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def _parsed_script_with_extra_scene() -> ParsedScript:
    """模拟解析修复后补齐的新场景，原镜头序列尚未覆盖它。"""
    script = _parsed_script()
    script.scenes.append(
        SceneInfo(
            id="scene_2",
            location="玄关",
            elements=[
                BaseElement(
                    id="e_action_2",
                    type=ElementType.ACTION,
                    sequence=1,
                    content="门被轻轻带上。",
                    duration=2.0,
                )
            ],
        )
    )
    return script


def test_post_repair_reaudit_uses_new_products_and_routes_to_segment_shot():
    """解析修复改变产物后必须重跑审查，并从 SEGMENT_SHOT 重建下游。"""
    state = _state()
    audits: list[ParsedScript] = []

    def qa_process(*args, **kwargs):
        audits.append(state.domain.parsed_script)
        return _report()

    nodes = _nodes(_report())
    nodes.quality_auditor = SimpleNamespace(qa_process=qa_process)
    previous = _report()
    previous.metadata["repair_status"] = "repaired"

    state.domain.parsed_script = _parsed_script_with_extra_scene()

    result = nodes._reaudit_after_product_change(
        state, previous, {}, {}, ["parsed_script"]
    )

    # 复审必须基于修复后的解析产物
    assert audits and audits[0].scenes[-1].id == "scene_2"
    assert result.metadata["repair_status"] == "repaired"
    assert result.metadata["post_repair_reaudit"]["changed_products"] == [
        "parsed_script"
    ]
    assert state.domain.script_fidelity_report is not None
    assert state.domain.fidelity_rebuild_pending is True
    assert state.domain.fidelity_rebuild_from == PipelineNode.SEGMENT_SHOT.value
    assert state.domain.fidelity_reaudit_pending is True
    assert state.execution.needs_human_review is False

    decision = PipelineDecision().decide_after_audit(state)
    assert decision == PipelineNode.SEGMENT_SHOT.value
    assert state.domain.fidelity_rebuild_pending is False
    assert state.domain.fidelity_rebuild_from is None


def test_detect_product_changes_tracks_upstream_replacement():
    """产物签名必须能识别解析与镜头被替换。"""
    state = _state()
    nodes = _nodes(_report())
    before = nodes._product_signature(state)

    state.domain.parsed_script = _parsed_script_with_extra_scene()
    changed = nodes._detect_product_changes(before, state)
    assert changed == ["parsed_script"]

    before = nodes._product_signature(state)
    state.domain.shot_sequence.shots.append(
        ShotInfo(id="shot_2", scene_id="scene_2", description="门合上。", duration=1.0)
    )
    assert nodes._detect_product_changes(before, state) == ["shot_sequence"]


def test_missing_scene_routes_back_to_segment_shot_instead_of_human():
    """场景未被镜头覆盖时回 SEGMENT_SHOT 重新分镜，而不是直接转人工。"""
    state = _state()
    state.domain.parsed_script = _parsed_script_with_extra_scene()
    report = _report()
    nodes = _nodes(report)

    nodes.quality_audit_node(state)

    assert state.domain.script_fidelity_report["status"] == "blocked"
    assert report.status == AuditStatus.NEEDS_REVIEW
    assert state.domain.fidelity_rebuild_pending is True
    assert state.domain.fidelity_rebuild_from == PipelineNode.SEGMENT_SHOT.value
    assert state.execution.needs_human_review is False
    assert PipelineDecision().decide_after_audit(state) == (
        PipelineNode.SEGMENT_SHOT.value
    )


def test_repeated_no_progress_continue_is_blocked():
    """连续无修复进展时人工 CONTINUE 不得继续空转。"""
    state = _state()
    state.execution.human_intervention_info = {
        "reason": "script_fidelity_repair_loop_manual_review",
        "no_repair_progress": True,
    }
    state.execution.human_feedback = {"decision": "CONTINUE"}
    state.domain.fidelity_stagnant_rounds = 2

    decision = PipelineDecision().decide_after_human(state)

    assert decision == PipelineState.NEEDS_HUMAN
    assert state.execution.needs_human_review is True
    assert "禁止继续空转" in state.execution.human_intervention_info["message"]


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
