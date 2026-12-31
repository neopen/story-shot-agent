"""分镜质量修复回归测试：预算、截断重试、对白/剪影/就绪审计与修复幂等。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from penshot.agents.base.base_llm_agent import BaseLLMAgent, LLMTruncationError
from penshot.agents.base.base_models import AgentMode
from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.agent import QualityAuditorAgent
from penshot.agents.quality_validator.rule_quality_auditor import RuleQualityAuditor
from penshot.agents.script_parser.agent import ScriptParserAgent
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.dialogue_cues import (
    dialogue_rate_issues,
    enforce_audio_dialogue_consistency,
)
from penshot.core.domain.prompt_converter_models import (
    AIAudioDialogueCue,
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
    CameraControl,
)
from penshot.core.domain.quality_loop.domain_repairers import (
    build_default_domain_repair_registry,
)
from penshot.core.domain.quality_loop.models import (
    RepairAction,
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.repair_executors import (
    RepairContext,
    RepairStatus,
)
from penshot.core.domain.quality_models import (
    AuditStatus,
    BasicViolation,
    IssueType,
    QualityAuditReport,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_output import WorkflowOutputWriter
from penshot.engine.community.workflow.workflow_repair_nodes import (
    WorkflowRepairNodesMixin,
)
from penshot.engine.community.workflow.workflow_rule_repairers import (
    StageRuleRepairExecutor,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.providers.assets.asset_models import (
    AssetPlanDocument,
    AssetSpec,
    AssetType,
)
from penshot.providers.client_factory import (
    llm_chat_complete_with_metadata,
    set_llm_cache,
)
from penshot.providers.llm_budget import (
    LLMBudgetExceeded,
    get_llm_budget_summary,
    use_llm_budget,
)
from penshot.providers.model_adapter.model_models import (
    AdaptedPromptPackage,
    PromptReference,
)
from penshot.providers.model_adapter.quality_gate import (
    apply_asset_attention_constraints,
)


class _UsageLLM:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def invoke(self, messages, **kwargs):
        self.calls.append(dict(kwargs))
        return SimpleNamespace(
            content="ok",
            response_metadata={"finish_reason": "stop"},
            usage_metadata={"input_tokens": 3, "output_tokens": 2},
        )


class _Cache:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], object] = {}

    def get(self, key: str, *, namespace: str = "default"):
        return self.data.get((namespace, key))

    def set(self, key, value, *, namespace="default", ttl_seconds=None, metadata=None):
        self.data[(namespace, key)] = value

    def clear(self, *, namespace: str = "default"):
        self.data = {
            key: value for key, value in self.data.items() if key[0] != namespace
        }


def test_llm_budget_caps_request_and_blocks_after_exhaustion():
    llm = _UsageLLM()
    with use_llm_budget(8) as budget:
        content, metadata = llm_chat_complete_with_metadata(
            llm,
            [{"role": "user", "content": "hello"}],
            agent_name="script_parser",
            max_tokens=6,
        )
        assert content == "ok"
        assert metadata["tokens_in"] == 3
        assert metadata["tokens_out"] == 2
        assert llm.calls[0]["max_tokens"] == 6

        llm_chat_complete_with_metadata(
            llm,
            [{"role": "user", "content": "second"}],
            agent_name="script_parser",
            max_tokens=6,
        )
        # 剩余 3 token，调用前自动收敛上限
        assert llm.calls[1]["max_tokens"] == 3
        summary = get_llm_budget_summary()
        assert summary["tokens_used"] == 10
        assert summary["api_calls"] == 2
        assert summary["per_agent"]["script_parser"]["tokens_out"] == 4
        assert budget.tokens_used == 10

        with pytest.raises(LLMBudgetExceeded):
            llm_chat_complete_with_metadata(
                llm,
                [{"role": "user", "content": "third"}],
                agent_name="script_parser",
                max_tokens=6,
            )
    assert len(llm.calls) == 2


def test_llm_cache_hit_is_counted_without_extra_api_call():
    cache = _Cache()
    llm = _UsageLLM()
    messages = [{"role": "user", "content": "same"}]
    set_llm_cache(cache)
    try:
        with use_llm_budget(100):
            _, first = llm_chat_complete_with_metadata(
                llm, messages, agent_name="shot_planner"
            )
            _, second = llm_chat_complete_with_metadata(
                llm, messages, agent_name="shot_planner"
            )
            assert first.get("cache_hit") is not True
            assert second["cache_hit"] is True
            summary = get_llm_budget_summary()
            assert summary["api_calls"] == 1
            assert summary["cache_hits"] == 1
            assert summary["tokens_used"] == 5
    finally:
        set_llm_cache(None)


class _ProbeAgent(BaseLLMAgent):
    AGENT_NAME = "probe"
    MIN_AGENT_MAX_TOKENS = 1024

    def _build_history_hint(self, historical_context):
        return ""

    def process(self, *args, **kwargs):
        return None


def test_truncated_response_retries_with_higher_budget_and_compact_prompt(monkeypatch):
    calls: list[dict] = []
    responses = iter(
        [
            ("", {"finish_reason": "length"}),
            ('{"ok": true}', {"finish_reason": "stop"}),
        ]
    )

    def fake_complete(llm, messages, **kwargs):
        calls.append(
            {
                "max_tokens": kwargs.get("max_tokens"),
                "user": messages[-1]["content"],
            }
        )
        return next(responses)

    monkeypatch.setattr(
        "penshot.providers.client_factory.llm_chat_complete_with_metadata",
        fake_complete,
    )
    agent = _ProbeAgent(None, ShotConfig())

    result = agent._call_llm_parse_with_retry("system", "users", max_retries=2)

    assert result == {"ok": True}
    assert [item["max_tokens"] for item in calls] == [4096, 8192]
    assert "输出过长被截断" in calls[1]["user"]
    assert agent.get_llm_usage_summary()["calls"] == 2


def test_script_parser_fallback_metadata_exposes_truncation():
    agent = ScriptParserAgent(None, ShotConfig(enable_llm=True))
    llm_parser = agent.script_parser[AgentMode.LLM]

    def fail(*args, **kwargs):
        raise LLMTruncationError("finish_reason=length")

    llm_parser.parser = fail

    parsed = agent.parser_process("周宁推开门，走进客厅。\n周宁：你还没睡？")

    assert parsed.scenes
    assert parsed.metadata["llm_parse_failed"] is True
    assert parsed.metadata["fallback_parser"] == "RuleScriptParser"
    assert parsed.metadata["fallback_reason"] == "llm_output_truncated"
    assert parsed.metadata["truncated"] is True
    assert any(
        "LLM 剧本解析失败" in warning for warning in parsed.metadata["parse_warnings"]
    )


def test_script_parser_propagates_budget_exceeded_without_rule_fallback():
    agent = ScriptParserAgent(None, ShotConfig(enable_llm=True))
    llm_parser = agent.script_parser[AgentMode.LLM]

    def fail(*args, **kwargs):
        raise LLMBudgetExceeded("budget exhausted")

    llm_parser.parser = fail

    with pytest.raises(LLMBudgetExceeded):
        agent.parser_process("周宁推开门，走进客厅。")


def _audio(prompt: str, cues: list[AIAudioDialogueCue] | None = None) -> AIAudioPrompt:
    return AIAudioPrompt(
        audio_id="audio_001",
        prompt=prompt,
        dialogue_cues=list(cues or []),
    )


def test_enforce_audio_dialogue_consistency_strips_stray_and_injects_cues():
    cue = AIAudioDialogueCue(speaker_id="陈默", text="你还好吗？")
    audio = _audio("雨声渐起，林然说：「好的」\n\n雨声渐起", [cue])

    result = enforce_audio_dialogue_consistency(audio, [cue], "zh")

    assert "好的" not in result.prompt
    assert "你还好吗？" in result.prompt
    assert "陈默" in result.prompt

    silent = enforce_audio_dialogue_consistency(
        _audio("环境底噪，画外音说：「好」"), [], "zh"
    )
    assert "好" not in silent.prompt
    assert silent.prompt


def test_enforce_audio_dialogue_consistency_cleans_single_newline_bilingual():
    cue = AIAudioDialogueCue(
        speaker_id="语文老师", text="痕迹不一定非得写在纸上，去走廊看看吧。"
    )
    audio = _audio(
        "near-silent classroom ambience with faint breathing\n"
        "温和女声缓慢说话，带有安抚意味：，空教室中几乎无声，仅有极轻微呼吸声；"
        "语文老师说：「痕迹不一定非得写在纸上，去走廊看看吧。」",
        [cue],
    )

    result = enforce_audio_dialogue_consistency(audio, [cue], "zh")

    assert result.prompt == (
        "near-silent classroom ambience with faint breathing\n\n"
        "空教室中几乎无声，仅有极轻微呼吸声；"
        "语文老师说：「痕迹不一定非得写在纸上，去走廊看看吧。」"
    )
    assert "：，" not in result.prompt
    assert result.prompt.count("语文老师说") == 1


def test_enforce_audio_dialogue_consistency_dedupes_repeated_voice_lines():
    cue = AIAudioDialogueCue(
        speaker_id="张晨", text="明天最后一场班级球赛，缺个记分员，你字最好，"
    )
    line = (
        "年轻男声，语调上扬，充满期待，台词："
        "背景伴有急促脚步声与篮球滚动声，室内混响适中"
    )
    audio = _audio(f"{line}\n{line}", [cue])

    result = enforce_audio_dialogue_consistency(audio, [cue], "zh")

    assert result.prompt == (
        "年轻男声，语调上扬，充满期待，"
        "背景伴有急促脚步声与篮球滚动声，室内混响适中；"
        "张晨说：「明天最后一场班级球赛，缺个记分员，你字最好，」"
    )


def test_dialogue_rate_budget_detects_overloaded_fragment():
    long_cue = [AIAudioDialogueCue(speaker_id="林然", text="你" * 30)]
    assert dialogue_rate_issues(long_cue, 2.0)
    short_cue = [AIAudioDialogueCue(speaker_id="林然", text="你还好吗？")]
    assert dialogue_rate_issues(short_cue, 3.0) == []


def test_audit_detects_conflicts_and_route_inconsistencies():
    fragments = [
        AIVideoPrompt(
            fragment_id="frag_shot",
            prompt="中景镜头，close-up shot, 林然站在门口",
            duration=3.0,
            camera=CameraControl(shot_type="close_up"),
        ),
        AIVideoPrompt(
            fragment_id="frag_audio",
            prompt="林然站在门口",
            duration=3.0,
            audio=_audio(
                "林然说：「旧台词」",
                [AIAudioDialogueCue(speaker_id="陈默", text="完整的新台词。")],
            ),
        ),
        AIVideoPrompt(
            fragment_id="frag_rate",
            prompt="林然站在门口",
            duration=2.0,
            audio=_audio(
                "林然说：「" + "我" * 30 + "」",
                [AIAudioDialogueCue(speaker_id="林然", text="我" * 30)],
            ),
        ),
        AIVideoPrompt(
            fragment_id="frag_sil",
            prompt="林然穿着蓝色校服，面带微笑站在门口",
            duration=3.0,
        ),
        AIVideoPrompt(
            fragment_id="frag_scene",
            prompt="走廊画面",
            duration=3.0,
        ),
        AIVideoPrompt(
            fragment_id="frag_pending",
            prompt="场景待生成",
            duration=3.0,
        ),
    ]
    route_plan = {
        "decisions": [
            {
                "fragment_id": "frag_sil",
                "status": "ready",
                "execution_ready": True,
                "degraded_assets": [{"asset_id": "char_002", "owner_name": "林然"}],
            },
            {
                "fragment_id": "frag_scene",
                "status": "ready",
                "execution_ready": True,
                "references": [
                    {"asset_id": "scene_afternoon", "role": "first_frame"},
                    {"asset_id": "scene_evening", "role": "first_frame"},
                ],
            },
            {
                "fragment_id": "frag_pending",
                "status": "pending_assets",
                "execution_ready": True,
                "assets_pending": ["scene_001"],
            },
        ],
        "blocked_fragments": [],
    }
    asset_plan = {
        "assets": [
            {
                "asset_id": "scene_afternoon",
                "asset_type": "scene",
                "owner_name": "走廊",
                "metadata": {"location": "走廊", "time_of_day": "下午"},
                "usage": {"fragments": ["frag_scene"]},
            },
            {
                "asset_id": "scene_evening",
                "asset_type": "scene",
                "owner_name": "走廊",
                "metadata": {"location": "走廊", "time_of_day": "傍晚"},
                "usage": {"fragments": ["frag_scene"]},
            },
        ]
    }
    report = RuleQualityAuditor(ShotConfig()).audit(
        AIVideoInstructions(
            fragments=fragments, route_plan=route_plan, asset_plan=asset_plan
        )
    )
    codes = {violation.issue_code for violation in report.violations}
    assert {
        "PROMPT_SHOT_PHRASE_CONFLICT",
        "AUDIO_DIALOGUE_STRAY",
        "AUDIO_DIALOGUE_CUE_MISMATCH",
        "AUDIO_DIALOGUE_RATE_EXCEEDED",
        "PROMPT_SILHOUETTE_CONFLICT",
        "PROMPT_SCENE_ASSET_MISMATCH",
        "PROMPT_EXECUTION_READINESS_MISMATCH",
    } <= codes


def test_silhouette_constraint_strips_details_from_final_prompt():
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_005",
                prompt="林然穿着蓝色校服，面带微笑站在门口",
                duration=3.0,
            )
        ]
    )
    plan = AssetPlanDocument(
        assets=[
            AssetSpec(
                asset_id="char_002",
                asset_type=AssetType.CHARACTER_SHEET,
                owner_name="沙发人影",
                image_prompt="character sheet",
                metadata={
                    "requires_special_attention": True,
                    "outfit_missing_fields": ["颜色"],
                },
            )
        ]
    ).to_dict()
    package = AdaptedPromptPackage(
        fragment_id="frag_005",
        target_model="runway_gen4",
        prompt="adapted",
        duration=3.0,
        references=[PromptReference(asset_id="char_002", role="identity_reference")],
    )

    _, degraded = apply_asset_attention_constraints(
        [package], plan, instructions=instructions
    )

    prompt = instructions.fragments[0]
    assert degraded["frag_005"][0]["asset_id"] == "char_002"
    assert "校服" not in prompt.prompt
    assert "微笑" not in prompt.prompt
    assert "剪影" in prompt.prompt
    assert "detailed face" in (prompt.negative_prompt or "")


def test_prompt_repair_cleans_dialogue_and_silhouette_conflicts():
    fragment = AIVideoPrompt(
        fragment_id="frag_001",
        prompt="林然穿着蓝色校服，面带微笑",
        duration=3.0,
        audio=_audio(
            "林然说：「旧台词」",
            [AIAudioDialogueCue(speaker_id="陈默", text="新台词。")],
        ),
    )
    instructions = AIVideoInstructions(fragments=[fragment])
    agent = PromptConverterAgent(None, ShotConfig(enable_llm=False))
    violations = [
        BasicViolation(
            issue_type=IssueType.AUDIO,
            issue_code="AUDIO_DIALOGUE_STRAY",
            issue_desc="stray",
            fragment_id="frag_001",
        ),
        BasicViolation(
            issue_type=IssueType.PROMPT,
            issue_code="PROMPT_SILHOUETTE_CONFLICT",
            issue_desc="silhouette",
            fragment_id="frag_001",
        ),
    ]
    # repair_result 依赖片段序列；无关联片段时保留原顺序
    from penshot.agents.storyboard_generator.video_splitter_models import (
        FragmentSequence,
        VideoFragment,
    )

    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                duration=3.0,
                description="林然站在门口",
            )
        ]
    )

    repaired = agent.repair_prompts(instructions, violations, sequence)

    audio_prompt = repaired.fragments[0].audio.prompt
    assert "旧台词" not in audio_prompt
    assert "新台词" in audio_prompt
    assert "微笑" not in repaired.fragments[0].prompt
    assert "剪影/背影" in repaired.fragments[0].prompt


def test_shot_rule_repair_only_touches_targeted_shot():
    shots = [
        ShotInfo(
            id=f"shot_00{index}",
            scene_id="scene_001",
            description="镜头",
            start_time=float(index - 1),
            duration=1.0,
            shot_type=ShotType.CLOSE_UP,
        )
        for index in (1, 2, 3)
    ]
    state = SimpleNamespace(
        domain=SimpleNamespace(shot_sequence=ShotSequence(shots=shots))
    )
    finding = SemanticFinding(
        code="SHOT_TYPE_UNIFORM",
        message="uniform",
        target_refs=["shot_002"],
        severity=ReviewSeverity.WARNING,
    )
    action = RepairAction(
        action_id="rule:shot",
        issue_code="SHOT_TYPE_UNIFORM",
        target_refs=["shot_002"],
        instruction="repair",
    )
    result = build_default_domain_repair_registry().execute(
        RepairContext(action, finding, state, 1)
    )

    assert result.status == RepairStatus.REPAIRED
    assert result.modified_refs == ["shot_002"]
    updated = state.domain.shot_sequence.shots
    assert updated[0].shot_type == ShotType.CLOSE_UP
    assert updated[1].shot_type != ShotType.CLOSE_UP
    assert updated[2].shot_type == ShotType.CLOSE_UP


def test_stage_executor_no_action_does_not_fall_back():
    class NoActionAgent:
        def repair_result(self, instructions, issues, fragments):
            instructions.metadata["repair_status_history"] = [
                {"stage": "分镜", "status": "no_action_taken"}
            ]
            return instructions

    sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="镜头",
                start_time=0.0,
                duration=1.0,
            )
        ]
    )
    instructions = AIVideoInstructions(fragments=[])
    state = SimpleNamespace(
        domain=SimpleNamespace(
            shot_sequence=sequence,
            fragment_sequence=SimpleNamespace(fragments=[]),
            instructions=instructions,
        )
    )
    fallback_called = []

    def fallback(context):
        fallback_called.append(True)
        return SimpleNamespace(status=RepairStatus.REPAIRED, modified_refs=["shot_001"])

    executor = StageRuleRepairExecutor(
        SimpleNamespace(shot_segmenter=NoActionAgent()),
        "segment_shot",
        fallback=fallback,
    )
    control = RepairContext(
        RepairAction(
            action_id="rule:noop",
            issue_code="SHOT_TYPE_UNIFORM",
            target_refs=["shot_001"],
            instruction="repair",
        ),
        SemanticFinding(
            code="SHOT_TYPE_UNIFORM",
            message="uniform",
            target_refs=["shot_001"],
            severity=ReviewSeverity.WARNING,
        ),
        state,
        1,
    )

    result = executor(control)

    assert result.status == RepairStatus.NO_CHANGE
    assert fallback_called == []


def test_downstream_rebuild_scope_is_filtered_by_modified_shot():
    state = WorkflowState.from_raw_script("剧本", script_id="s", task_id="t")
    from penshot.agents.storyboard_generator.video_splitter_models import (
        FragmentSequence,
        VideoFragment,
    )
    from penshot.core.domain.prompt_converter_models import (
        AIVideoInstructions,
        AIVideoPrompt,
    )
    from penshot.core.domain.shot_models import ShotSequence

    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="一",
                start_time=0.0,
                duration=1.0,
            ),
            ShotInfo(
                id="shot_002",
                scene_id="scene_001",
                description="二",
                start_time=1.0,
                duration=1.0,
            ),
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                start_time=0.0,
                duration=1.0,
            ),
            VideoFragment(
                id="frag_002",
                shot_id="shot_002",
                scene_id="scene_001",
                start_time=1.0,
                duration=1.0,
            ),
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id="frag_001", prompt="一", duration=1.0),
            AIVideoPrompt(fragment_id="frag_002", prompt="二", duration=1.0),
        ]
    )

    scope = WorkflowRepairNodesMixin._downstream_rebuild_scope(
        state, "segment_shot", ["shot_002"]
    )

    assert scope == ["frag_002", "shot_002"]


def test_quality_repair_summary_derived_from_repair_state_ledger():
    state = WorkflowState.from_raw_script("剧本", script_id="s", task_id="t")
    repair_state = state.domain.repair_state
    repair_state.ledger["fp"] = {
        "code": "PROMPT_EMPTY",
        "attempt": 1,
        "outcome": "applied",
    }
    repair_state.budget.used_actions = 1
    repair_state.stop_reason = "passed"

    summary = WorkflowOutputWriter._build_quality_repair_summary(state)

    assert summary is not None
    assert summary["issue_count"] == 1
    assert summary["action_count"] == 1
    assert summary["status"] == "repaired"
    assert summary["stage_statuses"] == ["applied"]


def _output_nodes():
    nodes = object.__new__(WorkflowNodes)
    nodes._update_task_progress = lambda *args, **kwargs: None
    nodes._complete_stage = lambda *args, **kwargs: None
    nodes.output_writer = SimpleNamespace(save_all_reports=lambda state: None)
    nodes._memory = SimpleNamespace(clear_script=lambda *args, **kwargs: None)
    for agent in (
        "script_parser",
        "shot_segmenter",
        "video_splitter",
        "prompt_converter",
    ):
        setattr(nodes, agent, SimpleNamespace(clear_all_state=lambda: None))
    return nodes


def test_execution_readiness_treats_pending_assets_as_not_fully_executable():
    state = WorkflowState.from_raw_script("剧本", script_id="s", task_id="t")
    state.domain.instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt="镜头", duration=2.0)],
        route_plan={
            "decisions": [
                {
                    "fragment_id": "frag_001",
                    "status": "pending_assets",
                    "execution_ready": False,
                    "assets_pending": ["scene_001"],
                }
            ],
            "blocked_fragments": [],
        },
    )
    state.domain.film_plan.prompts.clear()

    _output_nodes().generate_output_node(state)

    output = state.output.final_output
    readiness = output["metadata"]["execution_readiness"]
    assert readiness["is_fully_executable"] is False
    assert readiness["pending_assets_fragments"] == ["frag_001"]
    assert readiness["fragment_statuses"]["frag_001"]["status"] == "pending_assets"
    assert any(item.get("type") == "pending_assets" for item in output["warnings"])


def test_llm_dropped_finding_surfaces_diagnostics():
    report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES,
        score=85.0,
        metadata={
            "finding_normalization": {
                "dropped": [
                    {
                        "index": 1,
                        "code": "PROMPT_VISUAL_DETAIL_LOST",
                        "reason": "evidence_not_verbatim",
                    }
                ],
                "unclassified": 0,
            }
        },
    )
    rule_report = QualityAuditReport(status=AuditStatus.PASSED, score=100.0)
    agent = QualityAuditorAgent(llm=None, config=ShotConfig(enable_llm=False))
    agent.rule_auditor = SimpleNamespace(audit=lambda *args, **kwargs: rule_report)
    agent.llm_auditor = SimpleNamespace(audit=lambda *args, **kwargs: report)
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt="镜头", duration=2.0)]
    )

    result = agent.qa_process(instructions)

    diagnostics = result.metadata["llm_audit_diagnostics"]
    assert diagnostics["dropped_count"] == 1
    assert diagnostics["dropped"][0]["reason"] == "evidence_not_verbatim"
