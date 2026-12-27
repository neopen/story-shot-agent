"""中文提示词规则修复与真实审计的集成测试。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.agent import QualityAuditorAgent
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence
from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.utils.str_count_utils import count_prompt_length


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script(
        "周宁推开门，走进客厅。\n周宁：你还没睡？",
        script_id="SN_PROMPT_INTEGRATION",
        task_id="TSK_PROMPT_INTEGRATION",
    )
    state.input.user_config = ShotConfig(enable_llm=False)
    state.domain.parsed_script = ParsedScript(
        metadata={"script_id": "SN_PROMPT_INTEGRATION"},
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


def _nodes() -> WorkflowNodes:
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
    nodes.quality_auditor = QualityAuditorAgent(None, ShotConfig(enable_llm=False))
    nodes.knowledge_manager = SimpleNamespace(
        count_active_templates=lambda script_id=None: 0,
        save_successful_prompt=lambda **kwargs: None,
    )
    nodes.storage = SimpleNamespace(save_obj_result=lambda *args, **kwargs: None)
    nodes.prompt_converter = PromptConverterAgent(None, ShotConfig(enable_llm=False))
    return nodes


def test_real_audit_rule_repair_and_reaudit_passes_end_to_end():
    state = _state()
    nodes = _nodes()

    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    pending = repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "planned"
    assert [
        (action["issue_code"], action["executor_kind"]) for action in pending["actions"]
    ] == [("PROMPT_TOO_SHORT", "rule")]
    assert PipelineDecision().decide_after_audit(state) == "repair_execute"

    nodes.repair_execute_node(state)
    assert count_prompt_length(state.domain.instructions.fragments[0].prompt) >= 10
    assert pending["status"] == "applied"
    ledger_entry = next(
        entry
        for entry in repair_state.ledger.values()
        if entry.get("code") == "PROMPT_TOO_SHORT"
    )
    assert ledger_entry["outcome"] == "applied"
    assert ledger_entry["executor_kind"] == "rule"
    assert PipelineDecision().decide_after_repair_execute(state) == "audit_quality"

    nodes.quality_audit_node(state)
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "passed"
    assert state.execution.needs_human_review is False
    assert not any(
        violation.issue_code == "PROMPT_TOO_SHORT"
        for violation in state.domain.audit_report.violations
    )
    resolved = next(
        entry
        for entry in repair_state.ledger.values()
        if entry.get("code") == "PROMPT_TOO_SHORT"
    )
    assert resolved["outcome"] == "resolved"
