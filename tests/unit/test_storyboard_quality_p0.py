"""真实分镜复测暴露的 P0 质量问题回归测试。"""

from __future__ import annotations

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.quality_validator.rule_quality_auditor import RuleQualityAuditor
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.dialogue_cues import (
    estimate_dialogue_duration,
    extract_spoken_prompt_quotes,
)
from penshot.core.domain.prompt_converter_models import (
    AIAudioDialogueCue,
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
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
from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType
from penshot.engine.community.retrieval.memory.memory_manager import MemoryManager
from penshot.engine.community.workflow.workflow_output import WorkflowOutputWriter
from penshot.engine.community.workflow.workflow_rule_repairers import (
    DialogueRateRepairExecutor,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.providers.assets.asset_models import (
    AssetPlanDocument,
    AssetSpec,
    AssetType,
)
from penshot.providers.assets.character_sheet_generator import (
    SCRIPT_OUTFIT_SOURCE,
    backfill_character_outfits,
)
from penshot.providers.model_adapter.quality_gate import (
    apply_silhouette_constraints_to_prompt,
)


def _audio(prompt: str, cues: list[AIAudioDialogueCue]) -> AIAudioPrompt:
    return AIAudioPrompt(
        audio_id="audio_001",
        prompt=prompt,
        dialogue_cues=list(cues),
    )


def test_structured_outfit_backfill_merges_color_material_and_description():
    plan = AssetPlanDocument(
        assets=[
            AssetSpec(
                asset_id="char_001",
                asset_type=AssetType.CHARACTER_SHEET,
                owner_name="李明",
                image_prompt=(
                    "character reference sheet of 李明, front view, full body, "
                    "校服, highly detailed character design"
                ),
                metadata={
                    "outfit_text": "校服",
                    "outfit_missing_fields": ["颜色", "材质"],
                    "requires_special_attention": True,
                    "attention_reason": "服装描述缺少颜色和材质",
                },
            )
        ]
    )

    changed = backfill_character_outfits(
        plan,
        {},
        {
            "李明": {
                "color": "蓝色",
                "style": "校服",
                "description": "穿着校服，手持笔",
                "material": "棉质",
            }
        },
    )

    spec = plan.assets[0]
    assert changed == ["char_001"]
    assert "蓝色" in spec.image_prompt
    assert "棉质" in spec.image_prompt
    assert "手持笔" in spec.image_prompt
    assert spec.metadata["outfit_backfill_source"] == SCRIPT_OUTFIT_SOURCE
    assert "outfit_missing_fields" not in spec.metadata
    assert "requires_special_attention" not in spec.metadata


def test_silhouette_repair_strips_expression_details_and_keeps_tag_brackets():
    prompt = AIVideoPrompt(
        fragment_id="frag_002",
        prompt=(
            "[Style: youth] medium shot, Li Ming sitting alone in, "
            "holding blue pen, vacant gaze, pensive expression "
            "[Character consistency: 李明, clothing: 校服]"
            "\n\n"
            "中景镜头：李明低头凝视同学录，袖口微卷，眼神空洞，"
            "嘴角微扬 [Character consistency: 李明, clothing: 校服]"
        ),
        duration=3.0,
    )

    assert apply_silhouette_constraints_to_prompt(prompt) is True

    cleaned = prompt.prompt
    for forbidden in (
        "校服",
        "clothing:",
        "vacant gaze",
        "pensive expression",
        "袖口微卷",
        "眼神空洞",
        "嘴角微扬",
        "凝视同学录",
        "in,",
    ):
        assert forbidden not in cleaned
    assert cleaned.count("[Character consistency: 李明]") == 2
    assert "剪影/背影" in cleaned
    assert "detailed face" in (prompt.negative_prompt or "")
    assert apply_silhouette_constraints_to_prompt(prompt) is False


def test_silhouette_audit_detects_residual_expression_details():
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_002",
                prompt="Li Ming sitting alone, vacant gaze, 眼神空洞",
                duration=3.0,
            )
        ],
        route_plan={
            "decisions": [
                {
                    "fragment_id": "frag_002",
                    "status": "ready",
                    "execution_ready": True,
                    "degraded_assets": [{"asset_id": "char_001", "owner_name": "李明"}],
                }
            ],
            "blocked_fragments": [],
        },
    )

    report = RuleQualityAuditor(ShotConfig()).audit(instructions)

    silhouette = [
        violation
        for violation in report.violations
        if violation.issue_code == "PROMPT_SILHOUETTE_CONFLICT"
    ]
    assert silhouette
    assert "vacant gaze" in silhouette[0].issue_value["detail_matches"]


def test_spoken_quote_detection_ignores_prop_and_sticky_note_text():
    assert extract_spoken_prompt_quotes(
        "语文老师对李明说：「痕迹不一定非得写在纸上，去走廊看看吧。」"
    ) == ["痕迹不一定非得写在纸上，去走廊看看吧。"]
    assert extract_spoken_prompt_quotes("墙上挂着“记忆墙”") == []
    assert (
        extract_spoken_prompt_quotes(
            "便利贴上字迹工整——「明天记得带物理作业。——给张晨」"
        )
        == []
    )
    assert (
        extract_spoken_prompt_quotes("旁边是张晨夸张回复「救我一命！请你喝奶茶！」")
        == []
    )


def test_prompt_repair_removes_spoken_dialogue_but_keeps_prop_text():
    fragments = [
        AIVideoPrompt(
            fragment_id="frag_004",
            prompt=(
                "中景镜头：语文老师站在教室前方，她语气轻柔地对李明说："
                "「痕迹不一定非得写在纸上，去走廊看看吧。」夕阳余晖斜照"
            ),
            duration=5.0,
            audio=_audio(
                "语文老师说：「痕迹不一定非得写在纸上，去走廊看看吧。」",
                [
                    AIAudioDialogueCue(
                        speaker_id="语文老师",
                        text="痕迹不一定非得写在纸上，去走廊看看吧。",
                    )
                ],
            ),
        ),
        AIVideoPrompt(
            fragment_id="frag_005",
            prompt="中景镜头：李明驻足凝视墙上的“记忆墙”",
            duration=3.0,
            audio=_audio("走廊安静环境音", []),
        ),
    ]
    instructions = AIVideoInstructions(fragments=fragments)
    report = RuleQualityAuditor(ShotConfig()).audit(instructions)
    stray = [
        violation
        for violation in report.violations
        if violation.issue_code == "AUDIO_DIALOGUE_STRAY"
    ]

    assert [violation.fragment_id for violation in stray] == ["frag_004"]

    sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_004",
                shot_id="shot_004",
                duration=5.0,
                description="语文老师说话",
            ),
            VideoFragment(
                id="frag_005",
                shot_id="shot_005",
                duration=3.0,
                description="李明看记忆墙",
            ),
        ]
    )
    repaired = PromptConverterAgent(None, ShotConfig(enable_llm=False)).repair_prompts(
        instructions, stray, sequence
    )

    assert "痕迹不一定非得写在纸上" not in repaired.fragments[0].prompt
    assert "对李明说" not in repaired.fragments[0].prompt
    assert "记忆墙" in repaired.fragments[1].prompt
    assert repaired.metadata["repair_status"] == "repaired"


def test_dialogue_rate_repair_splits_fragment_and_prompt():
    text = (
        "明天最后一场班级球赛，缺个记分员，你字最好，来不来？就像高二你教我物理那样。"
    )
    cue = AIAudioDialogueCue(speaker_id="张晨", text=text)
    state = WorkflowState.from_raw_script("测试剧本", script_id="s", task_id="t")
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_010",
                scene_id="scene_001",
                description="张晨跑来邀请李明",
                start_time=0.0,
                duration=5.0,
                shot_type=ShotType.MEDIUM_SHOT,
            ),
            ShotInfo(
                id="shot_011",
                scene_id="scene_001",
                description="李明回应",
                start_time=5.0,
                duration=3.0,
                shot_type=ShotType.CLOSE_UP,
            ),
        ]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_010",
                shot_id="shot_010",
                scene_id="scene_001",
                duration=5.0,
                description="张晨满头大汗跑来",
            ),
            VideoFragment(
                id="frag_011",
                shot_id="shot_011",
                scene_id="scene_001",
                start_time=5.0,
                duration=3.0,
                description="李明停下脚步",
            ),
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_010",
                prompt="medium shot, Zhang Chen running in corridor",
                duration=5.0,
                audio=_audio(f"张晨说：「{text}」", [cue]),
            ),
            AIVideoPrompt(
                fragment_id="frag_011",
                prompt="close-up shot, Li Ming stopping",
                duration=3.0,
            ),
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

    result = DialogueRateRepairExecutor()(
        RepairContext(action=action, finding=finding, state=state, round_index=1)
    )

    assert result.status == RepairStatus.REPAIRED
    fragments = state.domain.fragment_sequence.fragments
    prompts = state.domain.instructions.fragments
    assert [item.id for item in fragments] == ["frag_010", "frag_010_2", "frag_011"]
    assert [item.fragment_id for item in prompts] == [
        "frag_010",
        "frag_010_2",
        "frag_011",
    ]
    assert fragments[0].start_time == 0.0
    assert fragments[1].start_time == fragments[0].duration
    assert fragments[2].start_time == fragments[0].duration + fragments[1].duration
    split_text = "".join(prompt.audio.dialogue_cues[0].text for prompt in prompts[:2])
    assert split_text == text
    for prompt in prompts[:2]:
        assert prompt.audio is not None
        assert estimate_dialogue_duration(prompt.audio.dialogue_cues) <= (
            prompt.duration + 0.25
        )
        assert prompt.audio.prompt
    assert prompts[0].duration <= 5.0
    assert prompts[1].duration <= 5.0


def test_report_capture_falls_back_to_persisted_domain_after_resume():
    writer = object.__new__(WorkflowOutputWriter)
    writer.memory = MemoryManager(script_id="s")
    state = WorkflowState.from_raw_script("测试剧本", script_id="s", task_id="t")
    state.domain.stage_stats["parse_script"] = {"stage": "parse_script"}
    state.domain.stage_issues["parse_script"] = [{"issue_code": "SCENE_MISSING"}]
    state.domain.audit_history.append({"status": "critical_issues", "score": 20.0})
    state.domain.last_audit_result = {
        "status": "critical_issues",
        "score": 20.0,
        "stats": {"total_checks": 12},
    }

    captured = writer._capture_report_data(state)

    assert captured["stage_stats"]["script_parser"] == {"stage": "parse_script"}
    assert captured["issues"]["script_parser"] == [{"issue_code": "SCENE_MISSING"}]
    assert captured["audit_history"] == [{"status": "critical_issues", "score": 20.0}]
    assert captured["latest_audit"]["score"] == 20.0
