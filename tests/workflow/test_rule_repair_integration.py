"""规则修复与真实阶段 Agent/质量审计的集成测试。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.shot_planner.agent import ShotSegmenterAgent
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_enums import IssueType
from penshot.core.domain.quality_loop.models import (
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.repair_state import plan_repair_round
from penshot.core.domain.quality_models import (
    AuditStatus,
    BasicViolation,
    QualityAuditReport,
)
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence
from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_models import PipelineNode
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_rule_repairers import (
    build_workflow_repair_registry,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState

RAW_SCRIPT = "周宁推开门，走进客厅。\n周宁：你还没睡？"


def _parsed() -> ParsedScript:
    return ParsedScript(
        metadata={"script_id": "SN_INTEGRATION"},
        title="夜归",
        scenes=[
            SceneInfo(
                id="scene_001",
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


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script(
        RAW_SCRIPT, script_id="SN_INTEGRATION", task_id="TSK_INTEGRATION"
    )
    state.input.user_config = ShotConfig(enable_llm=False)
    state.domain.parsed_script = _parsed()
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="周宁推门走进客厅",
                start_time=0.0,
                duration=2.5,
                main_character="周宁",
                element_ids=["e_action_1"],
            ),
            ShotInfo(
                id="shot_002",
                scene_id="scene_001",
                description="周宁询问",
                start_time=2.5,
                duration=2.0,
                main_character="周宁",
                element_ids=["e_dialogue_1"],
            ),
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                element_ids=["e_action_1"],
                start_time=0.0,
                duration=2.5,
                description="周宁推门进入客厅，光线柔和",
            ),
            VideoFragment(
                id="frag_002",
                shot_id="shot_002",
                scene_id="scene_001",
                element_ids=["e_dialogue_1"],
                start_time=2.5,
                duration=2.0,
                description="客厅中周宁轻声询问",
            ),
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id="frag_001", prompt="短", duration=2.5),
            AIVideoPrompt(
                fragment_id="frag_002",
                prompt="客厅中景，周宁轻声询问，柔和自然光",
                duration=2.0,
            ),
        ]
    )
    return state


def _nodes(auditor, prompt_converter=None, **extra):
    nodes = object.__new__(WorkflowNodes)
    nodes.llm = None
    nodes._update_task_progress = lambda *args, **kwargs: None
    nodes._complete_stage = lambda *args, **kwargs: None
    nodes.workflow_memory = SimpleNamespace(
        get_memory_list=lambda *args, **kwargs: [],
        get_memory_dict=lambda *args, **kwargs: {},
        store_short_term_memory=lambda *args, **kwargs: None,
        store_short_term_value=lambda *args, **kwargs: None,
        append_memory_value=lambda *args, **kwargs: [],
    )
    nodes.quality_auditor = auditor
    nodes.knowledge_manager = SimpleNamespace(
        count_active_templates=lambda script_id=None: 0,
        save_successful_prompt=lambda **kwargs: None,
    )
    nodes.storage = SimpleNamespace(save_obj_result=lambda *args, **kwargs: None)
    if prompt_converter is not None:
        nodes.prompt_converter = prompt_converter
    for name, value in extra.items():
        setattr(nodes, name, value)
    return nodes


def _report(violations: list[BasicViolation]) -> QualityAuditReport:
    report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES,
        score=70.0,
        violations=violations,
    )
    report.detection_score = 70.0
    report.post_repair_score = 70.0
    return report


def test_rule_round_rolls_back_when_any_action_fails_then_goes_manual():
    state = _state()
    report = _report(
        [
            BasicViolation.create(
                "PROMPT_TOO_SHORT",
                IssueType.PROMPT,
                "提示词过短",
                severity="warning",
                fragment_id="frag_001",
                source_node=PipelineNode.CONVERT_PROMPT,
            ),
            BasicViolation.create(
                "PROMPT_LOW_QUALITY",
                IssueType.PROMPT,
                "提示词质量低",
                severity="warning",
                fragment_id="frag_002",
                source_node=PipelineNode.CONVERT_PROMPT,
            ),
        ]
    )

    def qa_process(*args, **kwargs):
        return report

    nodes = _nodes(
        SimpleNamespace(qa_process=qa_process, config=ShotConfig(enable_llm=False)),
        prompt_converter=PromptConverterAgent(None, ShotConfig(enable_llm=False)),
    )

    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    pending = repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "planned"
    assert len(pending["actions"]) == 2
    baseline_revision = state.domain.current_revision()
    assert state.domain.instructions.fragments[0].prompt == "短"

    nodes.repair_execute_node(state)
    assert pending["status"] == "failed"
    assert pending["failure_reason"] == "rule_repair_failed"
    assert state.domain.instructions.fragments[0].prompt == "短"
    assert state.domain.current_revision() > baseline_revision
    assert repair_state.budget.used_actions == 2

    nodes.quality_audit_node(state)
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "rule_repair_failed"
    assert state.execution.needs_human_review is True
    assert repair_state.ledger
    assert all(entry["outcome"] == "failed" for entry in repair_state.ledger.values())


def test_segment_shot_rule_repair_routes_to_split_video_rebuild():
    state = WorkflowState.from_raw_script(
        RAW_SCRIPT, script_id="SN_REBUILD", task_id="TSK_REBUILD"
    )
    state.input.user_config = ShotConfig(enable_llm=False)
    state.domain.parsed_script = _parsed()
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="周宁推门走进客厅",
                start_time=0.0,
                duration=9.0,
                main_character="周宁",
                element_ids=["e_action_1"],
            )
        ]
    )
    nodes = _nodes(
        None,
        shot_segmenter=ShotSegmenterAgent(None, ShotConfig(enable_llm=False)),
    )
    registry = build_workflow_repair_registry(nodes)
    finding = SemanticFinding(
        code="SHOT_DURATION_TOO_LONG",
        message="shot too long",
        target_refs=["shot_001"],
        severity=ReviewSeverity.WARNING,
    )
    plan = plan_repair_round(
        [finding],
        state.domain.repair_state,
        expected_revision=state.domain.current_revision(),
        llm_enabled=False,
        stage_targets={"segment_shot": ["shot_001"]},
        registry=registry,
        include_rule=True,
    )
    assert plan.round is not None
    assert plan.round["actions"][0]["executor_kind"] == "rule"

    nodes.repair_execute_node(state)

    assert state.domain.shot_sequence.shots[0].duration <= 5.0
    pending = state.domain.repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "applied"
    assert pending["rebuild_from"] == "split_video"
    assert state.domain.repair_state.rebuild_from == "split_video"
    assert state.domain.repair_state.reaudit_pending is True
    assert state.domain.repair_state.phase == "rebuilding"
    assert PipelineDecision().decide_after_repair_execute(state) == "split_video"
