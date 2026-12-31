"""阶段 4 验收：parse_script / segment_shot patch、上游重建与忠实度统一账本。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_loop.finding_normalization import (
    normalize_finding,
    project_finding_to_violation,
)
from penshot.core.domain.quality_loop.repair_script_patch import (
    ParseScriptPatch,
    apply_parse_script_patch,
    parse_script_deterministic_check_results,
)
from penshot.core.domain.quality_loop.repair_script_patch import (
    PatchValidationError as ScriptPatchValidationError,
)
from penshot.core.domain.quality_loop.repair_shot_patch import (
    PatchValidationError as ShotPatchValidationError,
)
from penshot.core.domain.quality_loop.repair_shot_patch import (
    ShotPatch,
    apply_shot_patch,
    shot_deterministic_check_results,
)
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    evaluate_reaudit,
    plan_repair_round,
)
from penshot.core.domain.quality_models import AuditStatus, QualityAuditReport
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence
from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_models import (
    PipelineNode,
)
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState

RAW_SCRIPT = "夜雨敲窗。\n周宁推开门，走进客厅。\n周宁：你还没睡？"
ACTION_TEXT = "周宁推开门，走进客厅。"
DIALOGUE_TEXT = "你还没睡？"


def _parsed_script() -> ParsedScript:
    return ParsedScript(
        metadata={"script_id": "SN_PHASE4"},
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
                        content="推门进入",
                        character="周宁",
                        duration=2.5,
                    ),
                    BaseElement(
                        id="e_dialogue_1",
                        type=ElementType.DIALOGUE,
                        sequence=2,
                        content=DIALOGUE_TEXT,
                        character="周宁",
                        duration=2.0,
                    ),
                ],
            )
        ],
    )


def _shot_sequence() -> ShotSequence:
    return ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="门外走廊空镜",
                start_time=0.0,
                duration=2.5,
                main_character="周宁",
                element_ids=["e_action_1"],
            ),
            ShotInfo(
                id="shot_002",
                scene_id="scene_001",
                description="客厅对话反应",
                start_time=2.5,
                duration=2.0,
                main_character="周宁",
                element_ids=["e_dialogue_1"],
            ),
        ]
    )


def _fragment_sequence() -> FragmentSequence:
    return FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                element_ids=["e_action_1"],
                start_time=0.0,
                duration=2.5,
                description="推门进入",
            ),
            VideoFragment(
                id="frag_002",
                shot_id="shot_002",
                scene_id="scene_001",
                element_ids=["e_dialogue_1"],
                start_time=2.5,
                duration=2.0,
                description="对白",
            ),
        ]
    )


def _instructions() -> AIVideoInstructions:
    return AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="客厅空镜，周宁推门进入",
                duration=2.5,
            ),
            AIVideoPrompt(
                fragment_id="frag_002",
                prompt="客厅中景，周宁说话",
                duration=2.0,
            ),
        ]
    )


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script(
        RAW_SCRIPT, script_id="SN_PHASE4", task_id="TSK_PHASE4"
    )
    state.input.user_config = ShotConfig(enable_llm=True, repair_llm_mode="auto")
    state.domain.parsed_script = _parsed_script()
    state.domain.shot_sequence = _shot_sequence()
    state.domain.fragment_sequence = _fragment_sequence()
    state.domain.instructions = _instructions()
    return state


def _parse_finding(**overrides):
    payload = {
        "finding_id": "llm:parse:1",
        "code": "SCRIPT_ELEMENT_TEXT_DRIFT",
        "severity": "BLOCKING",
        "message": "解析元素文本偏离原文",
        "target_refs": ["e_action_1"],
        "source_refs": ["e_action_1"],
        "evidence": {
            "target_excerpt": "推门进入",
            "source_excerpt": ACTION_TEXT,
        },
        "expected": "恢复原文中的动作描述",
        "source": "llm_audit",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return normalize_finding(payload, source="llm_audit")


def _shot_finding(**overrides):
    payload = {
        "finding_id": "llm:shot:2",
        "code": "SHOT_DESCRIPTION_SOURCE_DRIFT",
        "severity": "BLOCKING",
        "message": "镜头描述偏离源剧本且未引用对白元素",
        "target_refs": ["shot_001"],
        "source_refs": ["e_action_1"],
        "evidence": {
            "target_excerpt": "门外走廊空镜",
            "source_excerpt": ACTION_TEXT,
        },
        "expected": "按源剧本修正镜头描述并补齐元素引用",
        "source": "llm_audit",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return normalize_finding(payload, source="llm_audit")


def _report(findings, *, status=AuditStatus.MINOR_ISSUES, score=85.0):
    return QualityAuditReport(
        status=status,
        score=score,
        violations=[project_finding_to_violation(item) for item in findings],
        metadata={"llm_findings": [item.model_dump(mode="json") for item in findings]},
    )


def _nodes(reports, *, llm):
    queue = list(reports)

    def qa_process(*args, **kwargs):
        if len(queue) > 1:
            return queue.pop(0)
        return queue[0]

    nodes = object.__new__(WorkflowNodes)
    nodes.llm = llm
    nodes._update_task_progress = lambda *args, **kwargs: None
    nodes._complete_stage = lambda *args, **kwargs: None
    nodes.workflow_memory = SimpleNamespace(
        get_memory_list=lambda *args, **kwargs: [],
        get_memory_dict=lambda *args, **kwargs: {},
        store_short_term_memory=lambda *args, **kwargs: None,
        store_short_term_value=lambda *args, **kwargs: None,
        append_memory_value=lambda *args, **kwargs: [],
    )
    nodes.quality_auditor = SimpleNamespace(
        qa_process=qa_process,
        config=ShotConfig(enable_llm=True),
    )
    nodes.knowledge_manager = SimpleNamespace(
        count_active_templates=lambda script_id=None: 0,
        save_successful_prompt=lambda **kwargs: None,
    )
    nodes.storage = SimpleNamespace(save_obj_result=lambda *args, **kwargs: None)
    return nodes


class _FakeLLM:
    def __init__(self, responder):
        self.responder = responder
        self.calls: list[list[dict[str, str]]] = []

    def __call__(self, llm, messages, **kwargs):
        self.calls.append(messages)
        return self.responder(len(self.calls), messages)


def test_shot_patch_is_replace_only_and_preserves_structure():
    sequence = _shot_sequence()
    patch = ShotPatch.model_validate(
        {
            "description": ACTION_TEXT,
            "element_ids": ["e_action_1", "e_dialogue_1"],
        }
    )
    applied = apply_shot_patch(
        sequence,
        "shot_001",
        patch,
        source_element_ids={"e_action_1", "e_dialogue_1"},
    )
    assert applied.modified_refs == ["shot_001"]
    assert applied.sequence.shots[0].description == ACTION_TEXT
    assert applied.sequence.shots[0].element_ids == ["e_action_1", "e_dialogue_1"]
    assert sequence.shots[0].description == "门外走廊空镜"
    assert applied.sequence.stats["shot_count"] == 2
    checks = shot_deterministic_check_results(
        "SHOT_DESCRIPTION_SOURCE_DRIFT",
        sequence=applied.sequence,
        finding=_shot_finding(),
        baseline_sequence=sequence,
        source_element_ids={"e_action_1", "e_dialogue_1"},
    )
    assert all(checks.values())

    with pytest.raises(ShotPatchValidationError):
        apply_shot_patch(
            sequence,
            "shot_001",
            ShotPatch(element_ids=[]),
            source_element_ids={"e_action_1", "e_dialogue_1"},
        )
    with pytest.raises(ShotPatchValidationError):
        apply_shot_patch(
            sequence,
            "shot_001",
            ShotPatch(element_ids=["e_action_1", "missing_elem"]),
            source_element_ids={"e_action_1", "e_dialogue_1"},
        )
    with pytest.raises(ValidationError):
        ShotPatch.model_validate({"description": "x", "duration": 9.0})
    assert (
        apply_shot_patch(
            sequence,
            "shot_001",
            ShotPatch(description="门外走廊空镜"),
        ).modified_refs
        == []
    )


def test_script_patch_requires_verbatim_text_and_preserves_structure():
    script = _parsed_script()
    patch = ParseScriptPatch.model_validate({"content": ACTION_TEXT})
    applied = apply_parse_script_patch(
        script,
        "e_action_1",
        patch,
        raw_script=RAW_SCRIPT,
    )
    assert applied.modified_refs == ["e_action_1"]
    assert applied.parsed_script.scenes[0].elements[0].content == ACTION_TEXT
    assert script.scenes[0].elements[0].content == "推门进入"
    checks = parse_script_deterministic_check_results(
        "SCRIPT_ELEMENT_TEXT_DRIFT",
        parsed_script=applied.parsed_script,
        finding=_parse_finding(),
        baseline_script=script,
        raw_script=RAW_SCRIPT,
    )
    assert all(checks.values())

    with pytest.raises(ScriptPatchValidationError):
        apply_parse_script_patch(
            script,
            "e_action_1",
            ParseScriptPatch.model_validate({"content": "周宁推开门，冲出客厅。"}),
            raw_script=RAW_SCRIPT,
        )
    with pytest.raises(ValidationError):
        ParseScriptPatch.model_validate({"content": ACTION_TEXT, "element_id": "x"})
    with pytest.raises(ScriptPatchValidationError):
        apply_parse_script_patch(
            script,
            "missing_element",
            ParseScriptPatch.model_validate({"content": ACTION_TEXT}),
            raw_script=RAW_SCRIPT,
        )
    alias = ParseScriptPatch.model_validate({"text": ACTION_TEXT})
    assert alias.content == ACTION_TEXT
    multi = ParseScriptPatch.model_validate(
        {
            "elements": [
                {"element_id": "e_action_1", "content": ACTION_TEXT},
                {"element_id": "e_dialogue_1", "text": DIALOGUE_TEXT},
            ]
        }
    )
    assert [item.element_id for item in multi.elements or []] == [
        "e_action_1",
        "e_dialogue_1",
    ]


def test_planner_selects_earliest_stage_for_parse_and_segment():
    repair_state = RepairState()
    plan = plan_repair_round(
        [_shot_finding(), _parse_finding()],
        repair_state,
        expected_revision=3,
        llm_enabled=True,
        stage_targets={
            "parse_script": ["e_action_1", "e_dialogue_1"],
            "segment_shot": ["shot_001", "shot_002"],
        },
        now=100.0,
    )
    assert plan.stage == "parse_script"
    assert plan.round is not None
    assert plan.round["rebuild_from"] == "segment_shot"
    assert plan.round["authorized_refs"] == ["e_action_1"]
    assert plan.round["actions"][0]["executor_ref"] == "llm:parse_script"

    segment_state = RepairState()
    segment_plan = plan_repair_round(
        [_shot_finding()],
        segment_state,
        expected_revision=3,
        llm_enabled=True,
        stage_targets={"segment_shot": ["shot_001", "shot_002"]},
        now=100.0,
    )
    assert segment_plan.stage == "segment_shot"
    assert segment_plan.round is not None
    assert segment_plan.round["rebuild_from"] == "split_video"

    rebuild_state = RepairState()
    rebuild_plan = plan_repair_round(
        [
            normalize_finding(
                {
                    "code": "SCRIPT_SCENE_NOT_COVERED",
                    "severity": "BLOCKING",
                    "message": "场景未覆盖",
                    "source_refs": ["scene_002"],
                    "target_refs": ["scene_002"],
                },
                source="rule",
            )
        ],
        rebuild_state,
        expected_revision=1,
        llm_enabled=False,
        include_rule=True,
        now=100.0,
    )
    assert rebuild_plan.round is not None
    assert rebuild_plan.round["rebuild_from"] == "segment_shot"
    assert rebuild_plan.round["actions"][0]["executor_kind"] == "rebuild"


def test_parse_script_patch_rebuilds_segment_shot_then_reaudits_passed(monkeypatch):
    state = _state()
    finding = _parse_finding()

    def responder(call_index, messages):
        pending = state.domain.repair_state.pending_round
        assert pending is not None
        action = pending["actions"][0]
        return json.dumps(
            {
                "finding_id": action["finding_id"],
                "target_id": action["target_refs"][0],
                "expected_revision": pending["expected_revision"],
                "patch": {"content": ACTION_TEXT},
                "reason": "恢复原文动作描述",
            },
            ensure_ascii=False,
        )

    fake = _FakeLLM(responder)
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes = _nodes(
        [_report([finding]), _report([], status=AuditStatus.PASSED, score=95.0)],
        llm=_FakeLLM(responder),
    )
    decision = PipelineDecision()

    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    assert pending is not None and pending["stage"] == "parse_script"
    assert decision.decide_after_audit(state) == PipelineNode.REPAIR_EXECUTE.value

    nodes.repair_execute_node(state)
    assert state.domain.parsed_script.scenes[0].elements[0].content == ACTION_TEXT
    pending = state.domain.repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "applied"
    assert pending["rebuild_from"] == "segment_shot"
    assert "shot_001" in pending["rebuild_scope"]
    assert state.domain.repair_state.ledger[finding.fingerprint]["executor_ref"] == (
        "llm:parse_script"
    )
    assert decision.decide_after_repair_execute(state) == "segment_shot"
    assert state.domain.repair_state.reaudit_pending is True

    # 模拟下游重建完成后回到审计：同一 Finding 已消失，复审通过。
    state.domain.shot_sequence = _shot_sequence()
    nodes.quality_audit_node(state)
    assert state.domain.repair_state.pending_round is None
    assert (
        state.domain.repair_state.ledger[finding.fingerprint]["outcome"] == "resolved"
    )
    assert state.domain.repair_state.stop_reason == "passed"
    assert state.domain.repair_state.rebuild_pending is False
    assert state.domain.repair_state.reaudit_pending is False


def test_segment_shot_patch_rebuilds_split_video_then_reaudits_passed(monkeypatch):
    state = _state()
    finding = _shot_finding()

    def responder(call_index, messages):
        pending = state.domain.repair_state.pending_round
        assert pending is not None
        action = pending["actions"][0]
        return json.dumps(
            {
                "finding_id": action["finding_id"],
                "target_id": action["target_refs"][0],
                "expected_revision": pending["expected_revision"],
                "patch": {
                    "description": ACTION_TEXT,
                    "element_ids": ["e_action_1", "e_dialogue_1"],
                },
                "reason": "修正镜头描述并补齐关联元素",
            },
            ensure_ascii=False,
        )

    fake = _FakeLLM(responder)
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes = _nodes(
        [_report([finding]), _report([], status=AuditStatus.PASSED, score=95.0)],
        llm=fake,
    )
    decision = PipelineDecision()

    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    assert pending is not None and pending["stage"] == "segment_shot"
    assert decision.decide_after_audit(state) == PipelineNode.REPAIR_EXECUTE.value

    nodes.repair_execute_node(state)
    shot = state.domain.shot_sequence.shots[0]
    assert shot.description == ACTION_TEXT
    assert shot.element_ids == ["e_action_1", "e_dialogue_1"]
    pending = state.domain.repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "applied"
    assert pending["rebuild_from"] == "split_video"
    assert pending["rebuild_scope"] == ["frag_001", "frag_002"]
    assert state.domain.repair_state.ledger[finding.fingerprint]["executor_ref"] == (
        "llm:segment_shot"
    )
    assert decision.decide_after_repair_execute(state) == "split_video"

    nodes.quality_audit_node(state)
    assert state.domain.repair_state.pending_round is None
    assert (
        state.domain.repair_state.ledger[finding.fingerprint]["outcome"] == "resolved"
    )
    assert state.domain.repair_state.stop_reason == "passed"


def test_parse_script_patch_rejects_non_verbatim_llm_output(monkeypatch):
    state = _state()
    finding = _parse_finding()

    def responder(call_index, messages):
        pending = state.domain.repair_state.pending_round
        assert pending is not None
        action = pending["actions"][0]
        return json.dumps(
            {
                "finding_id": action["finding_id"],
                "target_id": action["target_refs"][0],
                "expected_revision": pending["expected_revision"],
                "patch": {"content": "周宁推开门，冲出客厅。"},
                "reason": "改写动作",
            },
            ensure_ascii=False,
        )

    fake = _FakeLLM(responder)
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes = _nodes([_report([finding])], llm=fake)
    nodes.quality_audit_node(state)
    nodes.repair_execute_node(state)
    pending = state.domain.repair_state.pending_round
    assert pending is not None
    assert pending["status"] == "failed"
    assert pending["failure_reason"] == "patch_rejected"
    assert state.domain.parsed_script.scenes[0].elements[0].content == "推门进入"


def test_reaudit_treats_downstream_new_blocking_as_rebuild_side_effect():
    pending = {
        "rebuild_from": "segment_shot",
        "rebuild_scope": ["shot_001"],
        "authorized_refs": ["e_action_1"],
        "targets": [
            {
                "fingerprint": _parse_finding().fingerprint,
                "severity": "blocking",
            }
        ],
    }
    new_finding = _shot_finding(severity="BLOCKING")
    verdict = evaluate_reaudit(pending, [new_finding])
    assert _parse_finding().fingerprint in verdict["resolved"]
    assert new_finding.fingerprint in verdict["introduced_in_rebuilt"]
    assert verdict["action"] == "continue"
    assert verdict["reason"] == "rebuild_side_effect"


def test_fidelity_repair_uses_repair_state_ledger_without_reflection_ledger():
    state = _state()
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="空镜",
                start_time=0.0,
                duration=2.0,
            )
        ]
    )

    nodes = _nodes([_report([], status=AuditStatus.PASSED, score=95.0)], llm=None)
    nodes.quality_audit_node(state)

    repair_state = state.domain.repair_state
    assert "SCRIPT_EVENT_NOT_COVERED" in {
        entry.get("code") for entry in repair_state.ledger.values()
    }
    assert "SCRIPT_DIALOGUE_NOT_COVERED" in {
        entry.get("code") for entry in repair_state.ledger.values()
    }
    assert repair_state.history
    assert repair_state.history[-1]["outcome"] == "passed"
    assert repair_state.rebuild_pending is True
    assert repair_state.rebuild_from == "split_video"
    assert repair_state.reaudit_pending is True
    assert not hasattr(state.domain, "reflection_history")
    assert not hasattr(state.domain, "fidelity_rebuild_pending")
    assert PipelineDecision().decide_after_audit(state) == "split_video"
