"""真实分镜复测暴露的提示词审计与规则修复回归测试。"""

from __future__ import annotations

from types import SimpleNamespace

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.llm_quality_auditor import LLMQualityAuditor
from penshot.agents.quality_validator.rule_quality_auditor import RuleQualityAuditor
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.camera_builder import (
    check_motion_consistency,
    strip_conflicting_static_phrases,
)
from penshot.core.domain.dialogue_cues import (
    extract_spoken_prompt_quotes,
    strip_spoken_dialogue_from_prompt,
)
from penshot.core.domain.prompt_converter_models import (
    AIAudioDialogueCue,
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
    CameraControl,
    CameraMotion,
)
from penshot.core.domain.prompt_length import (
    count_prompt_units,
    shorten_prompt_to_limit,
)
from penshot.core.domain.prompt_sanitize import strip_character_id_tokens
from penshot.core.domain.quality_enums import IssueType, RuleType, SeverityLevel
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
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
)
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    evaluate_reaudit,
    plan_repair_round,
)
from penshot.core.domain.quality_models import BasicViolation
from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.engine.community.workflow.workflow_rule_repairers import (
    DialogueRateRepairExecutor,
    build_workflow_repair_registry,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.community.workflow.workflow_structured_repair import (
    collect_audit_findings,
)
from penshot.providers.model_adapter.quality_gate import (
    apply_silhouette_constraints_to_prompt,
    find_silhouette_detail_matches,
)


def test_llm_audit_prompt_contains_full_fragment_prompt():
    auditor = LLMQualityAuditor(None, ShotConfig(enable_llm=False))
    tail = "结尾完整保留的对白动作描述。"
    prompt = "中景镜头：" + "细节描述，" * 120 + tail
    assert len(prompt) > 400
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=5.0)]
    )
    captured: dict[str, str] = {}

    def _fake_call(system_prompt, user_prompt, **kwargs):
        captured["user_prompt"] = user_prompt
        return {"status": "PASSED", "issues": [], "quality_score": 95}

    auditor._call_llm_parse_with_retry = _fake_call
    auditor._call_llm_audit(
        instructions,
        {"finding_audit_context": {"elements": {}, "scenes": []}},
    )

    assert prompt in captured["user_prompt"]
    assert tail in captured["user_prompt"]


def test_llm_audit_prompt_contains_audio_prompt():
    auditor = LLMQualityAuditor(None, ShotConfig(enable_llm=False))
    audio_prompt = "quiet corridor ambience with soft footsteps and paper rustling"
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="中景镜头：走廊，35mm lens",
                duration=5.0,
                audio=AIAudioPrompt(audio_id="audio_001", prompt=audio_prompt),
            )
        ]
    )
    captured: dict[str, str] = {}

    def _fake_call(system_prompt, user_prompt, **kwargs):
        captured["user_prompt"] = user_prompt
        return {"status": "PASSED", "issues": [], "quality_score": 95}

    auditor._call_llm_parse_with_retry = _fake_call
    auditor._call_llm_audit(
        instructions,
        {"finding_audit_context": {"elements": {}, "scenes": []}},
    )

    assert audio_prompt in captured["user_prompt"]
    assert "音频提示" in captured["user_prompt"]


def test_english_written_reply_note_is_not_treated_as_spoken_dialogue():
    prompt = (
        "medium shot, Li Ming before memory wall, yellow sticky note with neat "
        "handwriting reading 「明天记得带物理作业。——给张晨」, beside it a bold "
        "playful reply note saying 「救我一命！请你喝奶茶！」, surrounded by "
        "colorful classmates' comments"
    )

    assert extract_spoken_prompt_quotes(prompt) == []
    assert strip_spoken_dialogue_from_prompt(prompt) == prompt

    report = RuleQualityAuditor(ShotConfig()).audit(
        AIVideoInstructions(
            fragments=[
                AIVideoPrompt(fragment_id="frag_006", prompt=prompt, duration=4.25)
            ]
        )
    )
    assert not [
        violation
        for violation in report.violations
        if violation.issue_code == "AUDIO_DIALOGUE_STRAY"
    ]


def test_overlong_prompt_repair_shortens_safely_without_ellipsis():
    prompt = (
        "[Style: youth, soft pastel] medium shot, warm sunset glow, "
        + "soft cinematic lighting, " * 60
        + "\n\n中景镜头："
        + "，".join(["李明站在记忆墙前"] * 30)
        + " [Character consistency: 李明, gender: 男]"
    )
    assert count_prompt_units(prompt) > 220

    shortened = shorten_prompt_to_limit(prompt, 220)

    assert count_prompt_units(shortened) <= 220
    assert not shortened.endswith(("...", "…"))
    assert shortened.endswith("[Character consistency: 李明, gender: 男]")

    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_006", prompt=prompt, duration=4.25)]
    )
    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_006",
                shot_id="shot_006",
                scene_id="scene_001",
                duration=4.25,
                description="李明站在记忆墙前",
            )
        ]
    )
    violation = BasicViolation.create_violation(
        rule_type=RuleType.PROMPT_TOO_LONG,
        severity=SeverityLevel.WARNING,
        fragment_id="frag_006",
        source_node=PipelineNode.CONVERT_PROMPT,
        issue_value=count_prompt_units(prompt),
        standard_value=200,
        suggestion="缩短提示词",
    )
    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions, [violation], sequence
    )

    repaired_prompt = repaired.fragments[0].prompt
    assert count_prompt_units(repaired_prompt) <= 220
    assert not repaired_prompt.endswith(("...", "…"))
    assert "[Character consistency: 李明, gender: 男]" in repaired_prompt


def test_prompt_truncated_rule_fallback_does_not_slice_prompt():
    prompt = "中景镜头：" + "完整画面描述，" * 80
    assert len(prompt) > 300
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=3.0)]
    )
    state = SimpleNamespace(
        domain=SimpleNamespace(instructions=instructions),
        input=SimpleNamespace(user_config=ShotConfig(enable_llm=False)),
    )
    finding = SemanticFinding(
        code="PROMPT_TRUNCATED",
        message="提示词疑似截断",
        target_refs=["frag_001"],
        severity=ReviewSeverity.WARNING,
    )
    action = RepairAction(
        action_id="rule:truncated",
        issue_code="PROMPT_TRUNCATED",
        target_refs=["frag_001"],
        instruction="检查截断",
    )

    result = build_default_domain_repair_registry().execute(
        RepairContext(action, finding, state, 1)
    )

    assert result.status == RepairStatus.NO_CHANGE
    assert instructions.fragments[0].prompt == prompt


def test_repair_registry_scopes_generated_split_child_refs():
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(fragment_id="frag_001", prompt="原始提示词", duration=3.0)
        ]
    )

    class SplitAgent:
        name = "split_agent"

        def __init__(self, modified_refs: list[str]) -> None:
            self.modified_refs = modified_refs

        def __call__(self, context: RepairContext):
            context.state.domain.instructions.fragments[0].prompt = "拆分后提示词"
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.REPAIRED,
                modified_refs=self.modified_refs,
                message="",
            )

    action = RepairAction(
        action_id="rule:split",
        issue_code="AUDIO_DIALOGUE_RATE_EXCEEDED",
        target_refs=["frag_001"],
        instruction="拆分片段",
    )
    finding = SemanticFinding(
        code="AUDIO_DIALOGUE_RATE_EXCEEDED",
        message="语速超限",
        target_refs=["frag_001"],
        severity=ReviewSeverity.WARNING,
    )

    allowed_registry = RepairExecutorRegistry()
    allowed_registry.register(
        "AUDIO_DIALOGUE_RATE_EXCEEDED", SplitAgent(["frag_001", "frag_001_2"])
    )
    state = SimpleNamespace(domain=SimpleNamespace(instructions=instructions))
    allowed = allowed_registry.execute(RepairContext(action, finding, state, 1))

    assert allowed.status == RepairStatus.REPAIRED
    assert set(allowed.modified_refs) == {"frag_001", "frag_001_2"}

    rejected_registry = RepairExecutorRegistry()
    rejected_registry.register(
        "AUDIO_DIALOGUE_RATE_EXCEEDED", SplitAgent(["frag_001", "frag_999"])
    )
    rejected_state = SimpleNamespace(
        domain=SimpleNamespace(
            instructions=AIVideoInstructions(
                fragments=[
                    AIVideoPrompt(
                        fragment_id="frag_001", prompt="原始提示词", duration=3.0
                    )
                ]
            )
        )
    )
    rejected = rejected_registry.execute(
        RepairContext(action, finding, rejected_state, 1)
    )

    assert rejected.status == RepairStatus.REJECTED
    assert rejected_state.domain.instructions.fragments[0].prompt == "原始提示词"


def test_dialogue_rate_split_is_accepted_and_cleans_continuation_prompt():
    text = (
        "明天最后一场班级球赛，缺个记分员，你字最好，来不来？就像高二你教我物理那样。"
    )
    cue = AIAudioDialogueCue(speaker_id="张晨", text=text)
    state = WorkflowState.from_raw_script("测试剧本", script_id="s", task_id="t")
    state.input.user_config = ShotConfig(enable_llm=False)
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_010",
                scene_id="scene_001",
                description="张晨邀请李明",
                start_time=0.0,
                duration=5.0,
                shot_type=ShotType.CLOSE_UP,
            )
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_010",
                shot_id="shot_010",
                scene_id="scene_001",
                start_time=0.0,
                duration=5.0,
                description="张晨满头大汗跑来",
            )
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_010",
                prompt=f"特写镜头：张晨满头大汗，说出台词：「{text}」，暖金色逆光",
                duration=5.0,
                audio=AIAudioPrompt(
                    audio_id="audio_010",
                    prompt=f"张晨说：「{text}」",
                    dialogue_cues=[cue],
                ),
            )
        ]
    )
    action = RepairAction(
        action_id="rule:rate",
        issue_code="AUDIO_DIALOGUE_RATE_EXCEEDED",
        target_refs=["frag_010"],
        instruction="拆分片段承载对白",
    )
    finding = SemanticFinding(
        code="AUDIO_DIALOGUE_RATE_EXCEEDED",
        message="语速超限",
        target_refs=["frag_010"],
        severity=ReviewSeverity.WARNING,
    )
    registry = RepairExecutorRegistry()
    registry.register("AUDIO_DIALOGUE_RATE_EXCEEDED", DialogueRateRepairExecutor())

    result = registry.execute(RepairContext(action, finding, state, 1))

    assert result.status == RepairStatus.REPAIRED
    prompts = state.domain.instructions.fragments
    assert [item.fragment_id for item in prompts] == ["frag_010", "frag_010_2"]
    assert "明天最后一场" not in prompts[1].prompt
    assert prompts[1].prompt.endswith("暖金色逆光")


def test_silhouette_repair_strips_run_e_outfit_expression_and_gaze():
    prompt = AIVideoPrompt(
        fragment_id="frag_005",
        prompt=(
            "over-the-shoulder shot from behind Li Ming, Chinese female teacher "
            "in soft beige blouse standing in dim empty classroom, gentle warm "
            "expression, speaking softly, soft gaze fixed on Li Ming, "
            "silhouette / back view, face obscured, clothing details kept non-specific"
        ),
        duration=3.0,
    )
    assert find_silhouette_detail_matches(prompt.prompt)
    assert apply_silhouette_constraints_to_prompt(prompt) is True
    for forbidden in (
        "soft beige blouse",
        "gentle warm expression",
        "soft gaze fixed on Li Ming",
    ):
        assert forbidden not in prompt.prompt
    assert find_silhouette_detail_matches(prompt.prompt) == []
    assert apply_silhouette_constraints_to_prompt(prompt) is False


def test_workflow_registry_skips_convert_prompt_codes_without_rule_strategy():
    registry = build_workflow_repair_registry(SimpleNamespace())

    assert registry.has_executor("STYLE_INCONSISTENT")
    assert registry.has_executor("PROMPT_SILHOUETTE_CONFLICT")
    assert registry.has_executor("AUDIO_DIALOGUE_RATE_EXCEEDED")
    assert not registry.has_executor("AUDIO_BGM_MISSING")
    assert not registry.has_executor("AUDIO_SFX_MISSING")


def test_character_id_token_is_stripped_and_repaired():
    prompt = (
        "close-up shot, Li Ming smiling, 35mm lens, static camera, "
        "character_id lin_xiaoyu, seed 42719\n\n"
        "特写镜头：李明微笑，35mm镜头，固定机位，角色ID lin_xiaoyu，种子42719 "
        "[Character consistency: 李明, gender: 男]"
    )
    cleaned, removed = strip_character_id_tokens(prompt)
    assert len(removed) == 2
    assert "character_id" not in cleaned
    assert "角色ID" not in cleaned
    assert "lin_xiaoyu" not in cleaned
    assert "seed 42719" in cleaned
    assert "种子42719" in cleaned
    assert cleaned.endswith("[Character consistency: 李明, gender: 男]")

    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_011", prompt=prompt, duration=2.5)]
    )
    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_011",
                shot_id="shot_011",
                scene_id="scene_002",
                duration=2.5,
                description="李明微笑点头",
            )
        ]
    )
    violation = BasicViolation.create(
        "APPEARANCE_ANCHOR_POLLUTED",
        IssueType.CHARACTER,
        "角色ID与角色名不匹配",
        severity="warning",
        fragment_id="frag_011",
        source_node=PipelineNode.CONVERT_PROMPT,
    )
    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions, [violation], sequence
    )
    assert "lin_xiaoyu" not in repaired.fragments[0].prompt
    assert repaired.metadata["repair_status"] == "repaired"


def test_planner_baseline_keeps_unselected_blocking_out_of_introduced_outside():
    silhouette = SemanticFinding(
        code="PROMPT_SILHOUETTE_CONFLICT",
        severity=ReviewSeverity.BLOCKING,
        message="剪影提示词残留服装细节",
        target_refs=["frag_005"],
    )
    shot = SemanticFinding(
        code="SHOT_REPETITIVE",
        severity=ReviewSeverity.WARNING,
        message="镜头类型重复连续",
        target_refs=["shot_010"],
    )
    state = RepairState()
    registry = RepairExecutorRegistry()
    registry.register("SHOT_REPETITIVE", lambda context: None)
    plan = plan_repair_round(
        [silhouette, shot],
        state,
        expected_revision=12,
        llm_enabled=False,
        stage_targets={
            "segment_shot": ["shot_010"],
            "convert_prompt": ["frag_005"],
        },
        registry=registry,
        include_rule=True,
        now=100.0,
    )
    assert plan.round is not None
    assert plan.round["stage"] == "segment_shot"
    assert {item["fingerprint"] for item in plan.round["baseline_findings"]} == {
        silhouette.fingerprint,
        shot.fingerprint,
    }

    verdict = evaluate_reaudit(plan.round, [silhouette])
    assert silhouette.fingerprint in verdict["persistent"]
    assert verdict["introduced_outside"] == []
    assert verdict["action"] == "continue"


def test_rule_repair_refreshes_stale_stage_issues_memory():
    from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes

    state = WorkflowState.from_raw_script("测试剧本", script_id="s", task_id="t")
    state.domain.shot_sequence = ShotSequence(
        shots=[ShotInfo(id="shot_010", scene_id="scene_001", description="镜头")]
    )
    state.domain.stage_issues["segment_shot"] = [
        {"issue_code": "SHOT_REPETITIVE", "fragment_id": "shot_010"}
    ]
    stored: dict[str, list] = {}
    nodes = object.__new__(WorkflowNodes)
    nodes.shot_segmenter = SimpleNamespace(detect_issues=lambda sequence, script: [])
    nodes.workflow_memory = SimpleNamespace(
        store_stage_issues=lambda stage, issues: stored.__setitem__(stage, issues)
    )

    nodes._refresh_stage_issues(state, "segment_shot")

    assert stored["segment_shot"] == []
    assert state.domain.stage_issues["segment_shot"] == []


def test_planner_baseline_warning_is_residual_not_persistent():
    warning = SemanticFinding(
        code="SHOT_REPETITIVE",
        severity=ReviewSeverity.WARNING,
        message="镜头类型重复连续",
        target_refs=["shot_010"],
    )
    target = SemanticFinding(
        code="PROMPT_TOO_SHORT",
        severity=ReviewSeverity.WARNING,
        message="提示词过短",
        target_refs=["frag_001"],
    )
    pending = {
        "targets": [
            {
                "fingerprint": target.fingerprint,
                "severity": "warning",
                "target_refs": ["frag_001"],
            }
        ],
        "baseline_findings": [
            {
                "fingerprint": warning.fingerprint,
                "code": warning.code,
                "severity": "warning",
                "target_refs": ["shot_010"],
            },
            {
                "fingerprint": target.fingerprint,
                "code": target.code,
                "severity": "warning",
                "target_refs": ["frag_001"],
            },
        ],
        "authorized_refs": ["frag_001"],
        "rebuild_from": None,
        "rebuild_scope": [],
    }

    verdict = evaluate_reaudit(pending, [warning])

    assert verdict["persistent"] == []
    assert verdict["residual_warnings"] == [warning.fingerprint]
    assert verdict["action"] == "continue"
    assert verdict["reason"] == "residual_warning"


def test_rule_repair_persists_updated_prompt_and_splitter_results():
    """对白语速拆分改写片段后，阶段结果文件必须与最终产物同步。"""
    from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes

    text = (
        "明天最后一场班级球赛，缺个记分员，你字最好，来不来？就像高二你教我物理那样。"
    )
    state = WorkflowState.from_raw_script("测试剧本", script_id="s", task_id="t")
    state.input.user_config = ShotConfig(enable_llm=False)
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_010",
                scene_id="scene_001",
                description="张晨邀请李明",
                start_time=0.0,
                duration=5.0,
            )
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_010",
                shot_id="shot_010",
                scene_id="scene_001",
                start_time=0.0,
                duration=5.0,
                description="张晨满头大汗跑来",
            )
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_010",
                prompt=f"特写镜头：张晨说：「{text}」，暖金色逆光",
                duration=5.0,
                audio=AIAudioPrompt(
                    audio_id="audio_010",
                    prompt=f"张晨说：「{text}」",
                    dialogue_cues=[AIAudioDialogueCue(speaker_id="张晨", text=text)],
                ),
            )
        ]
    )
    finding = SemanticFinding(
        code="AUDIO_DIALOGUE_RATE_EXCEEDED",
        message="语速超限",
        target_refs=["frag_010"],
        severity=ReviewSeverity.WARNING,
        finding_id="finding:rate",
    )
    pending = {
        "round_id": "round:1",
        "round_index": 1,
        "stage": "convert_prompt",
        "status": "planned",
        "actions": [
            {
                "action_id": "repair:1",
                "issue_code": "AUDIO_DIALOGUE_RATE_EXCEEDED",
                "executor_kind": "rule",
                "target_refs": ["frag_010"],
                "instruction": "拆分片段承载对白",
                "finding_id": "finding:rate",
                "fingerprint": finding.fingerprint,
                "finding": finding.model_dump(mode="json"),
            }
        ],
        "targets": [
            {
                "fingerprint": finding.fingerprint,
                "code": finding.code,
                "target_refs": ["frag_010"],
            }
        ],
    }
    registry = RepairExecutorRegistry()
    registry.register("AUDIO_DIALOGUE_RATE_EXCEEDED", DialogueRateRepairExecutor())
    saved: dict[str, object] = {}
    nodes = object.__new__(WorkflowNodes)
    nodes.storage = SimpleNamespace(
        save_obj_result=lambda *args: saved.__setitem__(args[3], args[2])
    )
    nodes.repair_executor_registry = registry

    nodes._execute_rule_round(
        state,
        state.domain.repair_state,
        pending,
        state.domain.current_revision(),
    )

    assert pending["status"] == "applied", pending.get("failure_reason")
    assert len(state.domain.instructions.fragments) == 2
    prompt_result = saved["prompt_converter_result.json"]
    splitter_result = saved["video_splitter_result.json"]
    assert len(prompt_result.fragments) == 2
    assert len(splitter_result.fragments) == 2
    assert prompt_result.project_info["total_fragments"] == 2
    assert prompt_result.project_info["source_fragments"] == ["frag_010", "frag_010_2"]
    assert prompt_result.metadata["total_prompts"] == 2
    assert splitter_result.stats["fragment_count"] == 2


def test_prompt_contradictory_lighting_repair_prefers_source_and_keeps_layout():
    prompt = (
        "[Style: youth, natural lighting] medium shot, warm afternoon sunlight, "
        "teacher walking into empty classroom, Fujifilm ETERNA grading, "
        "natural overcast light, 35mm lens, static camera\n\n"
        "中景镜头：语文老师缓步走入空教室。富士ETERNA色调，阴天漫射光，"
        "35mm镜头，固定机位"
    )
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_002", prompt=prompt, duration=2.5)]
    )
    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_002",
                shot_id="shot_002",
                scene_id="scene_001",
                duration=2.5,
                description="语文老师缓步走入空教室",
            )
        ]
    )
    violation = BasicViolation.create(
        "PROMPT_CONTRADICTORY",
        IssueType.PROMPT,
        "frag_002 同时包含互斥光照",
        issue_value={"source_excerpt": "下午放学后的空教室，光线偏暗"},
        severity="warning",
        fragment_id="frag_002",
        source_node=PipelineNode.CONVERT_PROMPT,
    )

    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions, [violation], sequence
    )

    updated = repaired.fragments[0].prompt
    assert "warm afternoon sunlight" not in updated
    assert "natural overcast light" in updated
    assert "阴天漫射光" in updated
    assert "\n\n" in updated
    assert repaired.metadata["repair_status"] == "repaired"


def test_motion_mismatch_repair_removes_static_phrase_for_dolly():
    prompt = (
        "[Style: youth] close-up shot, slow push-in, sticky note, 35mm lens, "
        "static camera with subtle drift\n\n"
        "特写镜头：镜头微移，便利贴，35mm镜头，静态镜头带轻微漂移"
    )
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_006",
                prompt=prompt,
                duration=4.25,
                camera=CameraControl(
                    shot_type="close_up",
                    source_shot_type="close_up",
                    motion=CameraMotion.DOLLY,
                ),
            )
        ]
    )
    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_006",
                shot_id="shot_006",
                scene_id="scene_002",
                duration=4.25,
                description="特写镜头：镜头微移，便利贴",
            )
        ]
    )
    violation = BasicViolation.create(
        "CAMERA_MOTION_PROMPT_MISMATCH",
        IssueType.STYLE,
        "frag_006 中 static camera 与 subtle drift 并存",
        severity="warning",
        fragment_id="frag_006",
        source_node=PipelineNode.CONVERT_PROMPT,
    )

    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions, [violation], sequence
    )

    updated = repaired.fragments[0].prompt
    assert "static camera" not in updated
    assert "静态镜头" not in updated
    assert "slow push-in" in updated
    assert "镜头微移" in updated
    assert "\n\n" in updated
    assert repaired.metadata["repair_status"] == "repaired"


def test_motion_consistency_warns_when_static_and_motion_coexist():
    result = check_motion_consistency(
        "close-up shot, slow push-in, 35mm lens, static camera with subtle drift",
        CameraMotion.DOLLY,
    )

    assert result is not None
    level, message = result
    assert level == "warning"
    assert "static camera" in message
    assert "push-in" in message


def test_strip_conflicting_static_phrases_preserves_bilingual_break():
    cleaned, hits = strip_conflicting_static_phrases(
        "close-up, slow push-in, 35mm lens, static camera with subtle drift\n\n"
        "特写镜头：镜头微移，35mm镜头，静态镜头带轻微漂移",
        CameraMotion.DOLLY,
    )

    assert "static camera" not in cleaned
    assert "静态镜头" not in cleaned
    assert "slow push-in" in cleaned
    assert "\n\n" in cleaned
    assert set(hits) == {"static camera", "静态镜头"}


def test_dialogue_strip_preserves_bilingual_paragraph_break():
    prompt = (
        "close-up shot, teacher whispering 「去走廊看看吧。」, 35mm lens\n\n"
        "特写镜头：老师俯身，轻声说道：「去走廊看看吧。」，眼神鼓励，35mm镜头"
    )

    cleaned = strip_spoken_dialogue_from_prompt(prompt)

    assert "去走廊看看吧" not in cleaned
    assert "\n\n" in cleaned
    assert "眼神鼓励" in cleaned


def test_collect_audit_findings_skips_untargeted_global_warning_but_keeps_blocking():
    warning = BasicViolation.create(
        "CHARACTER_DESC_MISSING",
        IssueType.CHARACTER,
        "角色描述缺失",
        severity="warning",
        suggestion="为角色'语文老师'添加外貌、性格等描述信息",
        source_node=PipelineNode.PARSE_SCRIPT,
    )
    blocking = BasicViolation.create(
        "DIALOGUE_MISSING",
        IssueType.DIALOGUE,
        "对白缺失",
        severity="critical",
        source_node=PipelineNode.PARSE_SCRIPT,
    )
    result = SimpleNamespace(metadata={}, violations=[warning, blocking])

    findings = collect_audit_findings(result)

    assert [finding.code for finding in findings] == ["DIALOGUE_MISSING"]


def test_rule_auditor_detects_mutually_exclusive_lighting_in_prompt_body():
    prompt = (
        "[Style: youth, low-key lighting] wide shot, golden hour backlight, "
        "Li Ming stepping out of classroom, silhouette outlined by warm sunset glow, "
        "natural overcast light, 35mm lens, slow push-in camera movement\n\n"
        "全景镜头：傍晚走廊，夕阳透过窗户洒入，光线温暖柔和；"
        "李明走出教室，身影被金色余晖勾勒，阴天漫射光，35mm镜头，缓慢推近运镜"
    )
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_004", prompt=prompt, duration=3.0)]
    )

    report = RuleQualityAuditor(ShotConfig()).audit(instructions)

    conflicts = [
        violation
        for violation in report.violations
        if violation.issue_code == "PROMPT_CONTRADICTORY"
    ]
    assert [violation.fragment_id for violation in conflicts] == ["frag_004"]
    assert "natural overcast light" in conflicts[0].issue_value["phrases"]
    assert "阴天漫射光" in conflicts[0].issue_value["phrases"]


def test_rule_auditor_allows_explicitly_mixed_lighting_in_prompt_body():
    prompt = (
        "close-up shot, golden hour backlight, natural overcast mixed with golden hour, "
        "memory wall, 35mm lens, static camera\n\n"
        "特写镜头：自然漫射光混合金色逆光，记忆墙，35mm镜头，固定机位"
    )
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_009", prompt=prompt, duration=3.0)]
    )

    report = RuleQualityAuditor(ShotConfig()).audit(instructions)

    assert [
        violation
        for violation in report.violations
        if violation.issue_code == "PROMPT_CONTRADICTORY"
    ] == []


def test_rule_contradiction_repair_keeps_sunset_family_for_corridor():
    prompt = (
        "[Style: youth, low-key lighting] wide shot, golden hour backlight, "
        "Li Ming stepping out of classroom, silhouette outlined by warm sunset glow, "
        "natural overcast light, 35mm lens, slow push-in camera movement\n\n"
        "全景镜头：傍晚走廊，夕阳透过窗户洒入，光线温暖柔和；"
        "李明走出教室，身影被金色余晖勾勒，阴天漫射光，35mm镜头，缓慢推近运镜"
    )
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_004", prompt=prompt, duration=3.0)]
    )
    violation = BasicViolation.create(
        "PROMPT_CONTRADICTORY",
        IssueType.PROMPT,
        "frag_004 同时包含互斥光照",
        issue_value={"source_excerpt": "傍晚走廊，夕阳透过窗户洒入，光线温暖柔和"},
        severity="warning",
        fragment_id="frag_004",
        source_node=PipelineNode.CONVERT_PROMPT,
    )

    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions,
        [violation],
        FragmentSequence(fragments=[]),
    )

    updated = repaired.fragments[0].prompt
    assert "natural overcast light" not in updated
    assert "阴天漫射光" not in updated
    assert "golden hour backlight" in updated
    assert "金色余晖" in updated
    assert "勾勒，35mm镜头" in updated
    assert "，，" not in updated
    assert "\n\n" in updated
    assert repaired.metadata["repair_status"] == "repaired"


def test_style_lighting_conflict_repair_keeps_sunny_source_lighting():
    prompt = (
        "[Style: youth, natural lighting] medium shot, warm afternoon sunlight "
        "streaming through classroom windows, teacher entering, Fujifilm ETERNA "
        "grading, natural overcast light, 35mm lens, static camera\n\n"
        "中景镜头：语文老师缓步走入，午后暖阳透过窗户洒入，富士ETERNA色调，"
        "阴天漫射光，35mm镜头，固定机位"
    )
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_002", prompt=prompt, duration=2.5)]
    )
    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_002",
                shot_id="shot_002",
                scene_id="scene_001",
                duration=2.5,
                description="语文老师缓步走入空教室",
            )
        ]
    )
    violation = BasicViolation.create(
        "STYLE_LIGHTING_CONFLICT",
        IssueType.STYLE,
        "frag_002 同时包含互斥光照",
        issue_value={"source_excerpt": "教室 下午 晴天"},
        severity="warning",
        fragment_id="frag_002",
        source_node=PipelineNode.CONVERT_PROMPT,
    )

    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions, [violation], sequence
    )

    updated = repaired.fragments[0].prompt
    assert "natural overcast light" not in updated
    assert "阴天漫射光" not in updated
    assert "warm afternoon sunlight" in updated
    assert "午后暖阳" in updated
    assert "\n\n" in updated
    assert repaired.metadata["repair_status"] == "repaired"


def test_silhouette_repair_strips_chinese_face_and_clothing_phrases():
    prompt = AIVideoPrompt(
        fragment_id="frag_009",
        prompt=(
            "extreme close-up, Chen teacher's gentle face, warm sunset glow on her cheek, "
            "lips moving as she speaks softly, silhouette / back view, face obscured\n\n"
            "极特写镜头：陈老师面容温和，夕阳暖光映在侧脸，暖色夕阳洒在衣襟上，"
            "温和说话，嘴唇轻动，剪影/背影，面部与服装细节不展开"
        ),
        duration=3.0,
    )

    assert find_silhouette_detail_matches(prompt.prompt)
    assert apply_silhouette_constraints_to_prompt(prompt) is True

    for forbidden in (
        "gentle face",
        "on her cheek",
        "lips moving",
        "面容温和",
        "映在侧脸",
        "洒在衣襟上",
        "嘴唇轻动",
    ):
        assert forbidden not in prompt.prompt
    assert "Chen teacher's," not in prompt.prompt
    assert find_silhouette_detail_matches(prompt.prompt) == []


def test_shot_type_mismatch_skips_non_canonical_expected_type():
    prompt = (
        "medium shot, Zhang Chen pointing at the sticky note, 35mm lens, static camera"
    )
    fragment = AIVideoPrompt(
        fragment_id="frag_024",
        prompt=prompt,
        duration=2.5,
        camera=CameraControl(
            shot_type="action", source_shot_type="action", shot_type_raw="action"
        ),
    )
    report = RuleQualityAuditor(ShotConfig()).audit(
        AIVideoInstructions(fragments=[fragment])
    )

    assert [
        violation
        for violation in report.violations
        if violation.issue_code == "SHOT_TYPE_PROMPT_MISMATCH"
    ] == []


def test_collect_audit_findings_skips_info_advisory():
    from penshot.core.domain.quality_models import BasicViolation

    info_violation = BasicViolation.create(
        "AUDIO_BGM_MISSING",
        IssueType.AUDIO,
        "缺少背景音乐描述",
        severity="info",
        fragment_id="frag_001",
        source_node=PipelineNode.CONVERT_PROMPT,
    )
    warning_violation = BasicViolation.create(
        "PROMPT_TOO_LONG",
        IssueType.PROMPT,
        "提示词过长",
        severity="warning",
        fragment_id="frag_002",
        source_node=PipelineNode.CONVERT_PROMPT,
    )
    result = SimpleNamespace(
        metadata={}, violations=[info_violation, warning_violation]
    )

    from penshot.engine.community.workflow.workflow_structured_repair import (
        collect_audit_findings,
    )

    assert [finding.code for finding in collect_audit_findings(result)] == [
        "PROMPT_TOO_LONG"
    ]


def test_partition_repairable_findings_skips_llm_non_lighting_contradiction():
    from penshot.engine.community.workflow.workflow_structured_repair import (
        _partition_repairable_findings,
    )

    state = WorkflowState.from_raw_script("测试剧本", script_id="s", task_id="t")
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_008",
                prompt="medium shot, teacher walking, golden hour backlight, 35mm lens",
                duration=3.0,
            )
        ]
    )
    llm_contradiction = SemanticFinding(
        code="PROMPT_CONTRADICTORY",
        severity=ReviewSeverity.WARNING,
        message="中文残句语义矛盾",
        target_refs=["frag_008"],
        source="llm_audit",
    )
    llm_silhouette = SemanticFinding(
        code="PROMPT_SILHOUETTE_CONFLICT",
        severity=ReviewSeverity.WARNING,
        message="剪影仍描述嘴唇",
        target_refs=["frag_008"],
        source="llm_audit",
    )
    state.domain.instructions.fragments[0].prompt += "，嘴唇轻动"

    repairable, skipped = _partition_repairable_findings(
        state, [llm_contradiction, llm_silhouette]
    )

    assert [finding.code for finding in skipped] == ["PROMPT_CONTRADICTORY"]
    assert [finding.code for finding in repairable] == ["PROMPT_SILHOUETTE_CONFLICT"]
