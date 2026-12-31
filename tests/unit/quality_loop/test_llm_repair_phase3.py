"""阶段 3 验收：split_video 边界 patch、重建路由、重建噪声分桶与预算计量。"""

from __future__ import annotations

import json
import time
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
from penshot.core.domain.quality_loop.repair_split_patch import (
    PatchValidationError,
    SplitVideoPatch,
    SplitVideoPatchResponse,
    apply_split_video_patch,
    split_deterministic_check_results,
)
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    budget_exhausted_reason,
    evaluate_reaudit,
    plan_repair_round,
    repair_state_summary,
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
    PipelineState,
)
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState

SOURCE_TEXT = "周宁把信封塞进大衣内袋，站在窗边等待。"
_DEFAULT_LLM = object()


def _fragment_sequence() -> FragmentSequence:
    return FragmentSequence(
        metadata={"max_fragment_duration": 5.0},
        source_info={"shot_count": 1, "original_duration": 8.0, "title": "夜归"},
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                element_ids=["elem_001"],
                start_time=0.0,
                duration=5.0,
                description="周宁走到窗边",
            ),
            VideoFragment(
                id="frag_002",
                shot_id="shot_001",
                scene_id="scene_001",
                element_ids=["elem_002"],
                start_time=5.0,
                duration=3.0,
                description="周宁等待",
            ),
        ],
    )


def _instructions() -> AIVideoInstructions:
    return AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="中景，周宁站在窗边，把信封塞进大衣内袋，雨夜冷光与冷色霓虹",
                duration=5.0,
            ),
            AIVideoPrompt(
                fragment_id="frag_002",
                prompt="中景，周宁站在窗边沉默等待，雨夜冷光与远处车流声",
                duration=3.0,
            ),
        ]
    )


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script(
        SOURCE_TEXT, script_id="SN_SPLIT_REPAIR", task_id="TSK_SPLIT_REPAIR"
    )
    state.input.user_config = ShotConfig(enable_llm=True, repair_llm_mode="auto")
    state.domain.parsed_script = ParsedScript(
        metadata={"script_id": "SN_SPLIT_REPAIR"},
        title="夜归",
        scenes=[
            SceneInfo(
                id="scene_001",
                location="客厅",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content=SOURCE_TEXT,
                        character="周宁",
                        duration=3.0,
                    ),
                    BaseElement(
                        id="elem_002",
                        type=ElementType.DIALOGUE,
                        sequence=2,
                        content="你还没睡？",
                        character="周宁",
                        duration=3.0,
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
                description=SOURCE_TEXT,
                element_ids=["elem_001", "elem_002"],
                start_time=0.0,
                duration=8.0,
            )
        ]
    )
    state.domain.fragment_sequence = _fragment_sequence()
    state.domain.instructions = _instructions()
    return state


def _split_finding(**overrides):
    payload = {
        "finding_id": "llm:split:1",
        "code": "FRAGMENT_BOUNDARY_MISALIGNED",
        "severity": "WARNING",
        "message": "片段边界切断动作且相邻时长失衡",
        "target_refs": ["frag_001"],
        "source_refs": ["elem_001"],
        "evidence": {
            "target_excerpt": "周宁走到窗边",
            "source_excerpt": "周宁把信封塞进大衣内袋",
        },
        "expected": "把片段边界调整到动作完成之后，保持时间线连续",
        "source": "llm_audit",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return normalize_finding(payload, source="llm_audit")


def _prompt_finding(**overrides):
    payload = {
        "finding_id": "llm:prompt:2",
        "code": "PROMPT_SOURCE_ACTION_LOST",
        "severity": "BLOCKING",
        "message": "重建后的提示词丢失源动作",
        "target_refs": ["frag_002"],
        "source_refs": ["elem_001"],
        "evidence": {
            "target_excerpt": "沉默等待",
            "source_excerpt": "周宁把信封塞进大衣内袋",
        },
        "expected": "写出把信封塞进大衣内袋的动作",
        "source": "llm_audit",
        "confidence": 0.8,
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


def _nodes(reports, *, llm=_DEFAULT_LLM):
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


def _split_response(pending: dict, *, prompt_patch: dict | None = None):
    patch = prompt_patch or {
        "duration": 3.0,
        "adjacent": [
            {"fragment_id": "frag_002", "start_time": 3.0},
        ],
    }
    return json.dumps(
        {
            "finding_id": pending["actions"][0]["finding_id"],
            "target_id": pending["actions"][0]["target_refs"][0],
            "expected_revision": pending["expected_revision"],
            "patch": patch,
            "reason": "重新对齐片段边界并保持时间线连续",
        },
        ensure_ascii=False,
    )


def _rebuild_prompts(state: WorkflowState) -> None:
    rebuilt = state.domain.instructions.model_copy(deep=True)
    rebuilt.fragments[0].prompt = "重建：周宁把信封塞进大衣内袋后站在窗边"
    rebuilt.fragments[1].prompt = "重建：周宁站在窗边沉默等待雨停"
    state.domain.instructions = rebuilt


def test_split_patch_applies_boundary_and_preserves_invariants():
    sequence = _fragment_sequence()
    patch = SplitVideoPatch.model_validate(
        {
            "duration": 3.0,
            "neighbors": [{"fragment_id": "frag_002", "start_time": 3.0}],
        }
    )
    applied = apply_split_video_patch(sequence, "frag_001", patch)
    assert applied.modified_refs == ["frag_001", "frag_002"]
    assert applied.changed_fields == ["frag_001.duration", "frag_002.start_time"]
    assert sequence.fragments[0].duration == 5.0
    assert applied.sequence.fragments[0].duration == 3.0
    assert applied.sequence.fragments[1].start_time == 3.0
    assert applied.sequence.stats["total_duration"] == 6.0

    finding = _split_finding()
    checks = split_deterministic_check_results(
        finding.code,
        sequence=applied.sequence,
        finding=finding,
        baseline_sequence=sequence,
    )
    assert all(checks.values())

    with pytest.raises(PatchValidationError):
        apply_split_video_patch(
            sequence,
            "frag_001",
            SplitVideoPatch(duration=3.0),
        )
    with pytest.raises(PatchValidationError):
        apply_split_video_patch(
            sequence,
            "frag_001",
            SplitVideoPatch.model_validate(
                {"adjacent": [{"fragment_id": "frag_002", "start_time": 4.0}]}
            ),
        )
    with pytest.raises(ValidationError):
        SplitVideoPatch.model_validate(
            {"adjacent": [{"fragment_id": "frag_002", "element_ids": ["x"]}]}
        )
    with pytest.raises(ValidationError):
        SplitVideoPatch.model_validate({"duration": 3.0, "unknown": 1})

    no_change = apply_split_video_patch(
        sequence, "frag_001", SplitVideoPatch(duration=5.0)
    )
    assert no_change.modified_refs == []
    parsed = SplitVideoPatchResponse.model_validate(
        json.loads(
            json.dumps(
                {
                    "finding_id": "f",
                    "target_id": "frag_001",
                    "expected_revision": 1,
                    "patch": {"duration": 3.0},
                }
            )
        )
    )
    assert parsed.patch.duration == 3.0


def test_planner_selects_earliest_stage_and_builds_split_closure():
    state = RepairState()
    findings = [
        _prompt_finding(),
        _split_finding(),
    ]
    plan = plan_repair_round(
        findings,
        state,
        expected_revision=4,
        llm_enabled=True,
        stage_targets={
            "split_video": ["frag_001", "frag_002"],
            "convert_prompt": ["frag_001", "frag_002"],
        },
        now=100.0,
    )
    assert plan.stage == "split_video"
    assert plan.round is not None
    assert plan.round["stage"] == "split_video"
    assert plan.round["closure_refs"] == ["frag_002"]
    assert plan.round["authorized_refs"] == ["frag_001", "frag_002"]
    assert plan.round["rebuild_from"] == "convert_prompt"

    blocked = plan_repair_round(
        [_split_finding()],
        RepairState(),
        expected_revision=4,
        llm_enabled=False,
        stage_targets={"split_video": ["frag_001", "frag_002"]},
        now=100.0,
    )
    assert blocked.round is None
    assert blocked.reason == "llm_repair_disabled"


def test_split_video_repair_rebuilds_convert_prompt_then_reaudits_passed(
    monkeypatch,
):
    state = _state()
    finding = _split_finding()
    first_report = _report([finding])
    second_report = _report([], status=AuditStatus.PASSED, score=96.0)
    nodes = _nodes([first_report, second_report])

    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    assert pending is not None and pending["stage"] == "split_video"
    assert pending["status"] == "planned"
    assert pending["rebuild_from"] == "convert_prompt"
    assert state.domain.repair_state.rebuild_from is None
    decision = PipelineDecision()
    assert decision.decide_after_audit(state) == PipelineNode.REPAIR_EXECUTE.value

    fake = _FakeLLM(lambda n, messages: _split_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(state)

    repair_state = state.domain.repair_state
    pending = repair_state.pending_round
    assert pending["status"] == "applied"
    assert pending["rebuild_from"] == "convert_prompt"
    assert pending["rebuild_scope"] == ["frag_001", "frag_002"]
    assert repair_state.rebuild_pending is True
    assert repair_state.rebuild_from == "convert_prompt"
    assert repair_state.reaudit_pending is True
    assert repair_state.phase == "rebuilding"
    assert state.domain.fragment_sequence.fragments[0].duration == 3.0
    assert state.domain.fragment_sequence.fragments[1].start_time == 3.0
    entry = repair_state.ledger[finding.fingerprint]
    assert entry["executor_ref"] == "llm:split_video"
    assert entry["outcome"] == "applied"
    assert pending["deterministic_checks"][finding.fingerprint]["passed"] is True
    assert len(fake.calls) == 1

    assert (
        decision.decide_after_repair_execute(state) == PipelineNode.CONVERT_PROMPT.value
    )
    assert repair_state.rebuild_pending is False
    assert repair_state.reaudit_pending is True
    assert not state.execution.node_current_loops.get(PipelineNode.CONVERT_PROMPT)
    assert decision.decide_after_prompts(state) == PipelineState.VALID
    assert decision.decide_after_routing(state) == PipelineState.VALID

    _rebuild_prompts(state)
    nodes.quality_audit_node(state)
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "passed"
    assert repair_state.rebuild_pending is False
    assert repair_state.rebuild_from is None
    assert repair_state.reaudit_pending is False
    assert repair_state.ledger[finding.fingerprint]["outcome"] == "resolved"
    assert state.execution.needs_human_review is False
    assert len(fake.calls) == 1
    reaudit = state.domain.audit_report.metadata["structured_repair_reaudit"]
    assert reaudit["action"] == "passed"
    assert "tokens_used" in reaudit and "elapsed_seconds" in reaudit
    assert decision.decide_after_audit(state) in {
        PipelineState.SUCCESS,
        PipelineState.VALID,
    }


def test_rebuild_noise_goes_to_next_round_without_rollback(monkeypatch):
    state = _state()
    split_finding = _split_finding()
    noise_finding = _prompt_finding()
    reports = [
        _report([split_finding]),
        _report([noise_finding], status=AuditStatus.MAJOR_ISSUES, score=45.0),
    ]
    nodes = _nodes(reports)
    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    fake = _FakeLLM(lambda n, messages: _split_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(state)
    assert (
        PipelineDecision().decide_after_repair_execute(state)
        == PipelineNode.CONVERT_PROMPT.value
    )
    _rebuild_prompts(state)
    patched_duration = state.domain.fragment_sequence.fragments[0].duration

    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    reaudit = state.domain.audit_report.metadata["structured_repair_reaudit"]
    assert reaudit["action"] == "continue"
    assert reaudit["reason"] == "rebuild_side_effect"
    assert reaudit["introduced_in_rebuilt"] == [noise_finding.fingerprint]
    assert reaudit["introduced_in_target"] == []
    assert reaudit["introduced_outside"] == []
    assert repair_state.ledger[split_finding.fingerprint]["outcome"] == "resolved"
    assert state.domain.fragment_sequence.fragments[0].duration == patched_duration
    assert repair_state.pending_round is not None
    assert repair_state.pending_round["stage"] == "convert_prompt"
    assert repair_state.pending_round["round_index"] == 2
    assert repair_state.pending_round["targets"][0]["fingerprint"] == (
        noise_finding.fingerprint
    )
    assert state.execution.needs_human_review is False
    assert (
        PipelineDecision().decide_after_audit(state)
        == PipelineNode.REPAIR_EXECUTE.value
    )


def test_reaudit_buckets_split_target_vs_rebuilt_vs_outside():
    pending = {
        "round_id": "r1",
        "round_index": 1,
        "stage": "split_video",
        "authorized_refs": ["frag_001", "frag_002"],
        "rebuild_from": "convert_prompt",
        "rebuild_scope": ["frag_001", "frag_002"],
        "targets": [
            {
                "fingerprint": _split_finding().fingerprint,
                "code": "FRAGMENT_BOUNDARY_MISALIGNED",
                "severity": "warning",
                "target_refs": ["frag_001"],
            }
        ],
    }
    rebuilt_blocking = _prompt_finding()
    verdict_rebuilt = evaluate_reaudit(pending, [rebuilt_blocking])
    assert verdict_rebuilt["action"] == "continue"
    assert verdict_rebuilt["introduced_in_rebuilt"] == [rebuilt_blocking.fingerprint]

    split_blocking = _split_finding(
        finding_id="llm:split:2",
        severity="BLOCKING",
        target_refs=["frag_002"],
        message="相邻片段边界引入新的断裂",
    )
    verdict_target = evaluate_reaudit(pending, [split_blocking])
    assert verdict_target["action"] == "rollback"
    assert verdict_target["introduced_in_target"] == [split_blocking.fingerprint]

    outside = _prompt_finding(
        finding_id="llm:outside", target_refs=["frag_999"], message="越界"
    )
    verdict_outside = evaluate_reaudit(pending, [outside])
    assert verdict_outside["action"] == "rollback"
    assert verdict_outside["introduced_outside"] == [outside.fingerprint]


def test_checkpoint_resume_does_not_reapply_split_patch(monkeypatch):
    state = _state()
    finding = _split_finding()
    nodes = _nodes([_report([finding])])
    nodes.quality_audit_node(state)
    planned = state.domain.repair_state.pending_round
    assert planned is not None and planned["status"] == "planned"

    dumped = state.model_dump(mode="json", exclude_unset=False)
    reloaded = WorkflowState.model_validate(dumped)
    restored = reloaded.domain.repair_state.pending_round
    assert restored is not None and restored["status"] == "planned"
    assert restored["expected_revision"] == reloaded.domain.current_revision()

    fake = _FakeLLM(lambda n, messages: _split_response(restored))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(reloaded)
    assert len(fake.calls) == 1
    patched_revision = reloaded.domain.current_revision()
    assert reloaded.domain.fragment_sequence.fragments[0].duration == 3.0
    assert reloaded.domain.repair_state.pending_round["status"] == "applied"

    dumped_applied = reloaded.model_dump(mode="json", exclude_unset=False)
    resumed = WorkflowState.model_validate(dumped_applied)
    nodes.repair_execute_node(resumed)
    nodes.repair_execute_node(resumed)
    assert len(fake.calls) == 1
    assert resumed.domain.current_revision() == patched_revision
    assert resumed.domain.fragment_sequence.fragments[0].duration == 3.0
    assert resumed.domain.repair_state.pending_round["status"] == "applied"
    assert (
        PipelineDecision().decide_after_repair_execute(resumed)
        == PipelineNode.CONVERT_PROMPT.value
    )


def test_budget_checked_before_loop_limits_and_persisted_time_tokens():
    state = _state()
    repair_state = state.domain.repair_state
    repair_state.reaudit_pending = True
    repair_state.phase = "rebuilding"
    repair_state.budget.used_tokens = 123
    repair_state.budget.tokens_estimated = True
    repair_state.started_at = time.time() - 5.0
    state.execution.node_current_loops[PipelineNode.CONVERT_PROMPT] = 99
    state.execution.node_loop_exceeded[PipelineNode.CONVERT_PROMPT] = True

    decision = PipelineDecision()
    assert decision.decide_after_prompts(state) == PipelineState.VALID
    assert state.execution.node_current_loops[PipelineNode.CONVERT_PROMPT] == 99

    dumped = state.model_dump(mode="json", exclude_unset=False)
    reloaded = WorkflowState.model_validate(dumped)
    restored_state = reloaded.domain.repair_state
    assert restored_state.budget.used_tokens == 123
    assert restored_state.budget.tokens_estimated is True
    assert restored_state.started_at == pytest.approx(repair_state.started_at)
    summary = repair_state_summary(restored_state)
    assert summary["elapsed_seconds"] > 0
    assert summary["budget"]["used_tokens"] == 123

    restored_state.started_at = time.time() - 1000.0
    assert budget_exhausted_reason(restored_state) == "max_elapsed_seconds"
    assert decision.decide_after_prompts(reloaded) == PipelineState.NEEDS_HUMAN
    assert restored_state.stop_reason == "budget_exhausted:max_elapsed_seconds"
    assert reloaded.execution.needs_human_review is True
    assert (
        reloaded.execution.human_intervention_info["stop_reason"]
        == "budget_exhausted:max_elapsed_seconds"
    )


def test_rebuild_of_applied_round_ignores_consumed_round_and_action_quota():
    """已提交轮次重建复审不被该轮消耗完的轮次/动作配额误判为预算耗尽。"""
    state = _state()
    repair_state = state.domain.repair_state
    repair_state.reaudit_pending = True
    repair_state.phase = "rebuilding"
    repair_state.round_index = repair_state.budget.max_rounds
    repair_state.budget.used_rounds = repair_state.budget.max_rounds
    repair_state.budget.used_actions = repair_state.budget.max_actions

    decision = PipelineDecision()

    assert budget_exhausted_reason(repair_state) == "max_rounds"
    assert decision.decide_after_prompts(state) == PipelineState.VALID
    assert state.execution.needs_human_review is False
    assert repair_state.reaudit_pending is True
