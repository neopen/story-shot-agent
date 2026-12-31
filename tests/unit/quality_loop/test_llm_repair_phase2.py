"""阶段 2 验收：结构化修复状态机、REPAIR_EXECUTE 与 LLM patch 闭环。"""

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
    AIAudioDialogueCue,
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_loop.finding_normalization import (
    normalize_finding,
    project_finding_to_violation,
)
from penshot.core.domain.quality_loop.repair_patch import (
    ConvertPromptPatch,
    ConvertPromptPatchResponse,
    PatchValidationError,
    apply_convert_prompt_patch,
    deterministic_check_results,
)
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    evaluate_reaudit,
    plan_repair_round,
)
from penshot.core.domain.quality_models import (
    AuditStatus,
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
from penshot.engine.community.workflow.workflow_models import (
    PipelineNode,
    PipelineState,
)
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState

SOURCE_TEXT = "周宁把信封塞进大衣内袋，站在窗边等待。"
INITIAL_PROMPT = "男子站在窗边，气氛紧张"
GOOD_PROMPT = "中景，周宁站在窗边，把信封塞进大衣内袋，雨夜冷光"
_DEFAULT_LLM = object()


def _finding(**overrides):
    payload = {
        "finding_id": "llm:1",
        "code": "PROMPT_SOURCE_ACTION_LOST",
        "severity": "WARNING",
        "message": "提示词未体现源剧本中的具体动作",
        "target_refs": ["frag_001"],
        "source_refs": ["elem_001"],
        "evidence": {
            "target_excerpt": "男子站在窗边",
            "source_excerpt": "把信封塞进大衣内袋",
        },
        "expected": "写出把信封塞进大衣内袋的动作",
        "source": "llm_audit",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return normalize_finding(payload, source="llm_audit")


def _parsed_script() -> ParsedScript:
    return ParsedScript(
        metadata={"script_id": "SN_REPAIR"},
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
                    )
                ],
            )
        ],
    )


def _instructions(*, extra_fragment: bool = False) -> AIVideoInstructions:
    fragments = [
        AIVideoPrompt(
            fragment_id="frag_001",
            prompt=INITIAL_PROMPT,
            duration=3.0,
            negative_prompt="blurry, low quality",
        )
    ]
    if extra_fragment:
        fragments.append(
            AIVideoPrompt(
                fragment_id="frag_002",
                prompt="another fragment",
                duration=2.0,
            )
        )
    return AIVideoInstructions(fragments=fragments)


def _state(*, extra_fragment: bool = False, user_config=None) -> WorkflowState:
    state = WorkflowState.from_raw_script(
        SOURCE_TEXT, script_id="SN_REPAIR", task_id="TSK_REPAIR"
    )
    state.input.user_config = user_config or ShotConfig(
        enable_llm=True, repair_llm_mode="auto"
    )
    state.domain.parsed_script = _parsed_script()
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description=SOURCE_TEXT,
                element_ids=["elem_001"],
                start_time=0.0,
                duration=3.0,
            )
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                description=SOURCE_TEXT,
                element_ids=["elem_001"],
                start_time=0.0,
                duration=3.0,
            )
        ]
    )
    state.domain.instructions = _instructions(extra_fragment=extra_fragment)
    return state


def _report(findings, *, status=AuditStatus.MINOR_ISSUES, score=85.0):
    violations = [project_finding_to_violation(item) for item in findings]
    return QualityAuditReport(
        status=status,
        score=score,
        violations=violations,
        metadata={"llm_findings": [item.model_dump(mode="json") for item in findings]},
    )


def _nodes(reports, *, llm=_DEFAULT_LLM, config=None):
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
        config=config or ShotConfig(enable_llm=True),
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


def _patch_response(
    pending: dict, *, finding_id=None, target_id=None, prompt=GOOD_PROMPT, **patch
):
    return json.dumps(
        {
            "finding_id": finding_id
            if finding_id is not None
            else pending["actions"][0]["finding_id"],
            "target_id": target_id
            if target_id is not None
            else pending["actions"][0]["target_refs"][0],
            "expected_revision": pending["expected_revision"],
            "patch": {"prompt": prompt, **patch},
            "reason": "补齐源动作锚点",
        },
        ensure_ascii=False,
    )


def test_repair_state_budget_and_reaudit_classification():
    state = RepairState()
    plan = plan_repair_round(
        [_finding()],
        state,
        expected_revision=3,
        llm_enabled=True,
        valid_targets={"frag_001"},
        baseline_snapshot={"revision": 3},
        now=100.0,
        budget_limits={"max_rounds": 3},
    )
    assert plan.round is not None
    assert state.phase == "planned"
    assert state.round_index == 1
    assert state.budget.used_rounds == 1
    pending = plan.round
    assert pending["expected_revision"] == 3
    assert pending["actions"][0]["executor_kind"] == "llm"
    assert pending["actions"][0]["executor_ref"] == "llm:convert_prompt"

    same = normalize_finding(_finding(message="复审改写措辞"))
    verdict_persistent = evaluate_reaudit(
        pending, [same], deterministic_checks={"x": {"passed": True}}
    )
    assert verdict_persistent["action"] == "continue"
    assert verdict_persistent["persistent"] == [same.fingerprint]

    verdict_passed = evaluate_reaudit(
        pending, [], deterministic_checks={"x": {"passed": True}}
    )
    assert verdict_passed["action"] == "passed"
    assert verdict_passed["resolved"] == [same.fingerprint]

    det_fail = {
        same.fingerprint: {
            "passed": False,
            "failed": ["source_action_anchor_present"],
        }
    }
    verdict_det = evaluate_reaudit(pending, [], deterministic_checks=det_fail)
    assert verdict_det["action"] == "continue"
    assert verdict_det["persistent"] == [same.fingerprint]
    assert (
        "deterministic_check_failed" in verdict_det["failure_reasons"][same.fingerprint]
    )

    introduced_blocking = normalize_finding(
        {
            "code": "PROMPT_EMPTY",
            "severity": "BLOCKING",
            "message": "新阻断问题",
            "target_refs": ["frag_001"],
        }
    )
    verdict_target = evaluate_reaudit(pending, [introduced_blocking])
    assert verdict_target["action"] == "rollback"
    assert verdict_target["introduced_in_target"] == [introduced_blocking.fingerprint]

    outside_blocking = normalize_finding(
        {
            "code": "PROMPT_EMPTY",
            "severity": "BLOCKING",
            "message": "越界新问题",
            "target_refs": ["frag_999"],
        }
    )
    verdict_outside = evaluate_reaudit(pending, [outside_blocking])
    assert verdict_outside["action"] == "rollback"
    assert verdict_outside["introduced_outside"] == [outside_blocking.fingerprint]

    escalated = normalize_finding(_finding(severity="BLOCKING", message="严重度升高"))
    verdict_escalated = evaluate_reaudit(pending, [escalated])
    assert verdict_escalated["action"] == "rollback"
    assert verdict_escalated["severity_escalations"][0]["fingerprint"] == (
        escalated.fingerprint
    )


def test_convert_prompt_patch_whitelist_and_dialogue_speakers():
    instructions = _instructions()
    with pytest.raises(ValidationError):
        ConvertPromptPatch.model_validate({"duration": 9})

    applied = apply_convert_prompt_patch(
        instructions,
        "frag_001",
        ConvertPromptPatch(prompt="新的提示词"),
    )
    assert applied.modified_refs == ["frag_001"]
    assert instructions.fragments[0].prompt == INITIAL_PROMPT
    assert applied.instructions.fragments[0].prompt == "新的提示词"

    audio = AIAudioPrompt(
        audio_id="audio_001",
        prompt="对白",
        dialogue_cues=[
            AIAudioDialogueCue(speaker_id="周宁", text="你还没睡？"),
            AIAudioDialogueCue(speaker_id="林然", text="嗯。"),
        ],
    )
    instructions.fragments[0].audio = audio
    with pytest.raises(PatchValidationError):
        apply_convert_prompt_patch(
            instructions,
            "frag_001",
            ConvertPromptPatch(
                dialogue_cues=[
                    {"speaker_id": "周宁", "text": "改后的台词"},
                    {"speaker_id": "陌生人", "text": "新增说话人"},
                ]
            ),
        )
    applied_cues = apply_convert_prompt_patch(
        instructions,
        "frag_001",
        ConvertPromptPatch(
            dialogue_cues=[
                {"speaker_id": "周宁", "text": "改后的台词", "delivery": "压低"},
                {"speaker_id": "林然", "text": "嗯。"},
            ]
        ),
    )
    assert applied_cues.modified_refs == ["frag_001"]
    assert applied_cues.instructions.fragments[0].audio.dialogue_cues[0].text == (
        "改后的台词"
    )

    response = json.dumps(
        {
            "finding_id": "f1",
            "target_id": "frag_001",
            "expected_revision": 2,
            "patch": {"prompt": "ok"},
        }
    )
    parsed = ConvertPromptPatchResponse.model_validate(json.loads(response))
    assert parsed.target_id == "frag_001"


def test_success_path_plans_executes_and_passes_reaudit(monkeypatch):
    state = _state()
    finding = _finding()
    first_report = _report([finding])
    second_report = _report([], status=AuditStatus.PASSED, score=96.0)
    nodes = _nodes([first_report, second_report])

    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    assert pending is not None and pending["status"] == "planned"
    assert state.domain.repair_state.phase == "planned"
    assert pending["expected_revision"] == state.domain.current_revision()
    assert state.domain.repair_state.baseline_snapshot is not None
    assert PipelineDecision().decide_after_audit(state) == (
        PipelineNode.REPAIR_EXECUTE.value
    )

    fake = _FakeLLM(lambda n, messages: _patch_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)

    nodes.repair_execute_node(state)
    assert state.domain.instructions.fragments[0].prompt == GOOD_PROMPT
    pending = state.domain.repair_state.pending_round
    assert pending["status"] == "applied"
    assert state.domain.repair_state.phase == "applied"
    assert len(fake.calls) == 1
    entry = state.domain.repair_state.ledger[finding.fingerprint]
    assert entry["attempt"] == 1
    assert entry["outcome"] == "applied"
    assert entry["patch_digest"].startswith("sha256:")
    assert pending["deterministic_checks"][finding.fingerprint]["passed"] is True

    patched_revision = state.domain.current_revision()
    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "passed"
    assert repair_state.ledger[finding.fingerprint]["outcome"] == "resolved"
    assert state.execution.needs_human_review is False
    assert state.domain.current_revision() > patched_revision
    assert len(fake.calls) == 1
    assert PipelineDecision().decide_after_audit(state) in {
        PipelineState.SUCCESS,
        PipelineState.VALID,
    }


def test_residual_persists_then_escalates_after_attempt_limit(monkeypatch):
    state = _state()
    finding = _finding()
    report_with_finding = _report([finding])
    nodes = _nodes([report_with_finding])

    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    assert pending is not None and pending["round_index"] == 1

    prompts = iter([GOOD_PROMPT, "中景，周宁站在窗边等待，把信封塞进大衣内袋。"])
    fake = _FakeLLM(
        lambda n, messages: _patch_response(
            state.domain.repair_state.pending_round,
            prompt=next(prompts),
        )
    )
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)

    nodes.repair_execute_node(state)
    # 复审仍报告同一指纹（改写措辞不改变指纹）→ persistent 且预算/尝试次数允许下一轮
    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    assert repair_state.ledger[finding.fingerprint]["outcome"] == "persistent"
    pending = repair_state.pending_round
    assert pending is not None and pending["status"] == "planned"
    assert pending["round_index"] == 2

    nodes.repair_execute_node(state)
    nodes.quality_audit_node(state)
    assert repair_state.ledger[finding.fingerprint]["attempt"] == 2
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "max_attempts_per_finding"
    assert state.execution.needs_human_review is True
    assert (
        state.execution.human_intervention_info["attempted_patches"][0]["attempt"] == 2
    )
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def test_rollback_restores_baseline_on_introduced_blocking(monkeypatch):
    state = _state()
    finding = _finding()
    reports = [_report([finding]), _report([finding], status=AuditStatus.PASSED)]
    # 复审出现新的阻断项（落在本轮目标范围内）→ 回滚
    introduced = normalize_finding(
        {
            "code": "PROMPT_EMPTY",
            "severity": "BLOCKING",
            "message": "修复后引入空提示词",
            "target_refs": ["frag_001"],
        }
    )
    reports[1] = _report([introduced], status=AuditStatus.MAJOR_ISSUES, score=40.0)
    nodes = _nodes(reports)

    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    fake = _FakeLLM(lambda n, messages: _patch_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(state)
    patched_revision = state.domain.current_revision()
    assert state.domain.instructions.fragments[0].prompt == GOOD_PROMPT

    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    assert state.domain.instructions.fragments[0].prompt == INITIAL_PROMPT
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "introduced_in_target"
    assert repair_state.ledger[finding.fingerprint]["outcome"] == "rolled_back"
    assert state.domain.current_revision() > patched_revision
    assert state.execution.needs_human_review is True
    assert state.execution.human_intervention_info["reason"] == "llm_repair_rolled_back"
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def test_out_of_bounds_target_rejected_without_commit(monkeypatch):
    state = _state(extra_fragment=True)
    finding = _finding()
    nodes = _nodes([_report([finding]), _report([finding])])
    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    before_prompt = state.domain.instructions.fragments[0].prompt

    fake = _FakeLLM(lambda n, messages: _patch_response(pending, target_id="frag_002"))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(state)

    pending = state.domain.repair_state.pending_round
    assert pending["status"] == "failed"
    assert pending["failure_reason"] == "out_of_bounds"
    assert state.domain.instructions.fragments[0].prompt == before_prompt

    nodes.quality_audit_node(state)
    repair_state = state.domain.repair_state
    assert repair_state.pending_round is None
    assert repair_state.stop_reason == "out_of_bounds"
    assert repair_state.ledger[finding.fingerprint]["outcome"] == "failed"
    assert state.execution.needs_human_review is True
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def test_stale_revision_rejected_before_llm_call(monkeypatch):
    state = _state()
    finding = _finding()
    nodes = _nodes([_report([finding]), _report([finding])])
    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    before_prompt = state.domain.instructions.fragments[0].prompt

    # 审计后产物被外部改动，revision 失配 → 陈旧轮次必须拒绝
    modified = state.domain.instructions.model_copy(deep=True)
    modified.fragments[0].prompt = "外部修改后的提示词"
    state.domain.instructions = modified

    fake = _FakeLLM(lambda n, messages: _patch_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(state)

    assert len(fake.calls) == 0
    pending = state.domain.repair_state.pending_round
    assert pending["status"] == "failed"
    assert pending["failure_reason"] == "stale_revision"
    assert state.domain.instructions.fragments[0].prompt == "外部修改后的提示词"
    nodes.quality_audit_node(state)
    assert state.domain.repair_state.stop_reason == "stale_revision"
    assert state.execution.needs_human_review is True
    assert state.domain.instructions.fragments[0].prompt != before_prompt


def test_over_budget_stops_before_llm_call(monkeypatch):
    state = _state(
        user_config=ShotConfig(
            enable_llm=True,
            repair_llm_mode="auto",
            repair_max_rounds=0,
            repair_max_actions=0,
            repair_max_tokens=0,
        )
    )
    finding = _finding()
    nodes = _nodes([_report([finding])])
    fake = _FakeLLM(lambda n, messages: _patch_response({}))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)

    nodes.quality_audit_node(state)

    assert len(fake.calls) == 0
    repair_state = state.domain.repair_state
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason.startswith("budget_exhausted:")
    assert state.execution.needs_human_review is True
    assert state.execution.human_intervention_info["stop_reason"] == (
        repair_state.stop_reason
    )
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def test_execute_budget_exhausted_before_patch(monkeypatch):
    state = _state()
    finding = _finding()
    nodes = _nodes([_report([finding]), _report([finding])])
    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    state.domain.repair_state.budget.used_tokens = (
        state.domain.repair_state.budget.max_tokens
    )
    fake = _FakeLLM(lambda n, messages: _patch_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)

    nodes.repair_execute_node(state)
    assert len(fake.calls) == 0
    pending = state.domain.repair_state.pending_round
    assert pending["status"] == "failed"
    assert pending["failure_reason"].startswith("budget_exhausted:")
    nodes.quality_audit_node(state)
    assert state.domain.repair_state.stop_reason.startswith("budget_exhausted:")
    assert state.execution.needs_human_review is True


def test_no_llm_configured_does_not_plan_and_goes_manual(monkeypatch):
    state = _state()
    finding = _finding()
    nodes = _nodes([_report([finding])], llm=None)
    fake = _FakeLLM(lambda n, messages: pytest.fail("不应调用 LLM"))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)

    nodes.quality_audit_node(state)

    repair_state = state.domain.repair_state
    assert repair_state.pending_round is None
    assert repair_state.phase == "done"
    assert repair_state.stop_reason == "llm_repair_disabled"
    assert state.execution.needs_human_review is True
    assert state.execution.human_intervention_info["reason"] == (
        "llm_repair_manual_required"
    )
    assert state.execution.human_intervention_info["suggested_actions"]
    assert PipelineDecision().decide_after_audit(state) == PipelineState.NEEDS_HUMAN


def test_off_mode_disables_llm_repair_even_with_client():
    state = _state(user_config=ShotConfig(enable_llm=True, repair_llm_mode="off"))
    nodes = _nodes([_report([_finding()])], llm=object())
    nodes.quality_audit_node(state)
    assert state.domain.repair_state.pending_round is None
    assert state.domain.repair_state.stop_reason == "llm_repair_disabled"
    assert state.execution.needs_human_review is True


def test_checkpoint_resume_execute_is_idempotent_and_then_passes(monkeypatch):
    state = _state()
    finding = _finding()
    nodes = _nodes(
        [_report([finding]), _report([], status=AuditStatus.PASSED, score=97.0)]
    )
    nodes.quality_audit_node(state)
    pending = state.domain.repair_state.pending_round
    fake = _FakeLLM(lambda n, messages: _patch_response(pending))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(state)
    assert len(fake.calls) == 1
    patched_prompt = state.domain.instructions.fragments[0].prompt
    patched_revision = state.domain.current_revision()

    dumped = state.model_dump(mode="json", exclude_unset=False)
    reloaded = WorkflowState.model_validate(dumped)
    restored_revision = reloaded.domain.current_revision()
    assert restored_revision == patched_revision
    nodes.quality_auditor.qa_process = lambda *args, **kwargs: _report(
        [], status=AuditStatus.PASSED, score=97.0
    )

    # 检查点恢复后重复执行已提交轮次：不得重复调用 LLM 或再次改动产物
    nodes.repair_execute_node(reloaded)
    assert len(fake.calls) == 1
    assert reloaded.domain.instructions.fragments[0].prompt == patched_prompt
    assert reloaded.domain.current_revision() == restored_revision
    assert reloaded.domain.repair_state.pending_round["status"] == "applied"

    nodes.quality_audit_node(reloaded)
    assert reloaded.domain.repair_state.pending_round is None
    assert reloaded.domain.repair_state.stop_reason == "passed"
    assert reloaded.domain.repair_state.ledger[finding.fingerprint]["outcome"] == (
        "resolved"
    )


def test_checkpoint_resume_with_planned_round_executes_once(monkeypatch):
    state = _state()
    finding = _finding()
    nodes = _nodes([_report([finding])])
    nodes.quality_audit_node(state)
    planned = state.domain.repair_state.pending_round
    assert planned is not None and planned["status"] == "planned"

    dumped = state.model_dump(mode="json", exclude_unset=False)
    reloaded = WorkflowState.model_validate(dumped)
    restored = reloaded.domain.repair_state.pending_round
    assert restored is not None and restored["status"] == "planned"
    assert restored["expected_revision"] == reloaded.domain.current_revision()

    fake = _FakeLLM(lambda n, messages: _patch_response(restored))
    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake)
    nodes.repair_execute_node(reloaded)
    assert len(fake.calls) == 1
    assert reloaded.domain.instructions.fragments[0].prompt == GOOD_PROMPT
    assert reloaded.domain.repair_state.pending_round["status"] == "applied"

    # 已提交后再次进入节点不得重复应用或重复消耗 LLM
    nodes.repair_execute_node(reloaded)
    assert len(fake.calls) == 1
    assert reloaded.domain.instructions.fragments[0].prompt == GOOD_PROMPT


def test_deterministic_checks_cover_semantic_codes():
    fragment = AIVideoPrompt(fragment_id="frag_001", prompt=GOOD_PROMPT, duration=3.0)
    finding = _finding()
    checks = deterministic_check_results(
        finding.code,
        fragment=fragment,
        finding=finding,
        source_elements={"elem_001": {"type": "action", "content": SOURCE_TEXT}},
    )
    assert checks == {"source_action_anchor_present": True}

    audio = AIAudioPrompt(
        audio_id="audio_001",
        prompt="对白",
        dialogue_cues=[AIAudioDialogueCue(speaker_id="周宁", text="你还没睡？")],
    )
    baseline = AIVideoPrompt(
        fragment_id="frag_001", prompt="旧", duration=3.0, audio=audio
    )
    changed_audio = AIAudioPrompt(
        audio_id="audio_001",
        prompt="对白",
        dialogue_cues=[AIAudioDialogueCue(speaker_id="林然", text="你还没睡？")],
    )
    changed = AIVideoPrompt(
        fragment_id="frag_001", prompt="旧", duration=3.0, audio=changed_audio
    )
    dialogue_finding = normalize_finding(
        {"code": "PROMPT_DIALOGUE_CUE_MISMATCH", "message": "对白说话人不一致"}
    )
    results = deterministic_check_results(
        dialogue_finding.code,
        fragment=changed,
        finding=dialogue_finding,
        baseline_fragment=baseline,
    )
    assert results == {"dialogue_speaker_set_preserved": False}
