"""景别归一与探测器收紧（0.4.7 T-105，FR-104~FR-106a / AC-080）。

覆盖规范景别短语映射、提示词开头景别归一（含中英对照段与 ``[Style:]``
前缀）、探测与归一共用别名表、运镜词不再判为景别，以及审计在归一后不再
报 ``shot_type_prompt_mismatch``。
"""

from types import SimpleNamespace

from penshot.agents.prompt_generator.agent import PromptConverterAgent
from penshot.agents.prompt_generator.template_prompt_converter import (
    TemplatePromptConverter,
)
from penshot.agents.quality_validator.rule_quality_auditor import (
    RuleQualityAuditor,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.camera_builder import (
    SHOT_PHRASE_MAP,
    build_camera_control,
    detect_shot_type_from_text,
    normalize_instructions_shot_phrases,
    normalize_prompt_shot_phrase,
)
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
    CameraControl,
    CameraMotion,
)
from penshot.core.domain.quality_models import (
    BasicViolation,
    RuleType,
    SeverityLevel,
)
from penshot.core.domain.shot_models import ShotType
from penshot.engine.community.workflow.workflow_models import PipelineNode


def _fragment(prompt: str, **overrides) -> AIVideoPrompt:
    payload = {
        "fragment_id": "frag_001",
        "prompt": prompt,
        "duration": 3.0,
        "camera": CameraControl(shot_type="close_up", source_shot_type="close_up"),
    }
    payload.update(overrides)
    return AIVideoPrompt(**payload)


def _shot_mismatches(report):
    return [v for v in report.violations if v.issue_code == "SHOT_TYPE_PROMPT_MISMATCH"]


def test_phrase_map_covers_eight_shot_types():
    """FR-105：映射表覆盖八种景别，中英短语齐全"""
    assert set(SHOT_PHRASE_MAP) == {
        "close_up",
        "extreme_close_up",
        "medium_shot",
        "wide_shot",
        "long_shot",
        "two_shot",
        "over_shoulder",
        "pov",
    }
    assert SHOT_PHRASE_MAP["close_up"] == ("close-up shot", "特写镜头")
    assert SHOT_PHRASE_MAP["over_shoulder"] == ("over-the-shoulder shot", "过肩镜头")
    assert SHOT_PHRASE_MAP["pov"] == ("POV shot", "主观镜头")
    assert SHOT_PHRASE_MAP["two_shot"] == ("two-shot", "双人镜头")


def test_mismatched_opening_phrase_is_replaced_and_motion_kept():
    """FR-104：只改开头景别短语，构图与运动描述保留"""
    prompt = "wide shot, slow push-in towards the note"

    updated, applied = normalize_prompt_shot_phrase(prompt, "close_up")

    assert updated == "close-up shot, slow push-in towards the note"
    assert applied == "close-up shot"
    assert detect_shot_type_from_text(updated) == "close_up"


def test_missing_phrase_is_inserted_without_changing_shot_size():
    """FR-105：缺开头景别时插入目标短语，不猜成其他景别"""
    updated, applied = normalize_prompt_shot_phrase(
        "A man walks down the corridor", "medium_shot"
    )

    assert updated == "medium shot, A man walks down the corridor"
    assert applied == "medium shot"


def test_consistent_phrase_is_left_untouched():
    """一致时保持原措辞，避免把 POV tracking shot 压平成 POV shot"""
    prompt = "POV tracking shot, low angle, walking forward"

    assert normalize_prompt_shot_phrase(prompt, "pov") == (prompt, None)


def test_legacy_compound_two_shot_phrase_collapses_idempotently():
    """真实复测：双人/中景叠写归一为单一规范短语且不再重复累加"""
    prompt = "双人双人双人中景镜头：李明与张晨并肩站在走廊"

    updated, applied = normalize_prompt_shot_phrase(prompt, "two_shot")

    assert updated == "双人镜头：李明与张晨并肩站在走廊"
    assert applied == "双人镜头"
    assert normalize_prompt_shot_phrase(updated, "two_shot") == (updated, None)


def test_two_shot_phrase_does_not_self_conflict_or_mismatch():
    prompt = (
        "[Style: youth] medium two-shot, Li Ming and Zhang Chen\n\n"
        "双人镜头：李明与张晨并肩站在走廊"
    )
    fragment = _fragment(
        prompt,
        camera=CameraControl(shot_type="two_shot", source_shot_type="two_shot"),
    )

    report = RuleQualityAuditor(ShotConfig()).audit(
        AIVideoInstructions(fragments=[fragment])
    )

    assert [
        violation
        for violation in report.violations
        if violation.issue_code
        in {"PROMPT_SHOT_PHRASE_CONFLICT", "SHOT_TYPE_PROMPT_MISMATCH"}
    ] == []


def test_legacy_two_shot_conflict_is_cleared_by_normalization():
    prompt = (
        "[Style: youth] medium two-shot, Li Ming and Zhang Chen\n\n"
        "双人双人双人中景镜头：李明与张晨并肩站在走廊"
    )
    fragment = _fragment(
        prompt,
        camera=CameraControl(shot_type="two_shot", source_shot_type="two_shot"),
    )
    instructions = AIVideoInstructions(fragments=[fragment])
    before = RuleQualityAuditor(ShotConfig()).audit(instructions)
    assert [
        violation.issue_code
        for violation in before.violations
        if violation.issue_code == "PROMPT_SHOT_PHRASE_CONFLICT"
    ]

    normalize_instructions_shot_phrases(instructions)

    assert "双人镜头：李明与张晨" in fragment.prompt
    assert "双人双人" not in fragment.prompt
    after = RuleQualityAuditor(ShotConfig()).audit(instructions)
    assert [
        violation
        for violation in after.violations
        if violation.issue_code
        in {"PROMPT_SHOT_PHRASE_CONFLICT", "SHOT_TYPE_PROMPT_MISMATCH"}
    ] == []


def test_style_prefix_is_preserved():
    """FR-104：``[Style: ...]`` 前缀内容不参与归一"""
    updated, applied = normalize_prompt_shot_phrase(
        "[Style: cinematic, wide shot framing] wide shot of the empty street",
        "close_up",
    )

    assert updated == (
        "[Style: cinematic, wide shot framing] close-up shot of the empty street"
    )
    assert applied == "close-up shot"


def test_chinese_counterpart_paragraph_is_normalized_in_sync():
    """FR-104：``\\n\\n`` 之后的中文对照段同步归一，英文段不混入中文"""
    prompt = "wide shot of the empty classroom\n\n全景镜头，空荡的教室"

    updated, applied = normalize_prompt_shot_phrase(prompt, "close_up")

    english, chinese = updated.split("\n\n")
    assert english == "close-up shot of the empty classroom"
    assert chinese == "特写镜头，空荡的教室"
    assert applied == "close-up shot"


def test_chinese_only_prompt_uses_chinese_phrase():
    """中文提示词只插入/替换中文短语"""
    updated, applied = normalize_prompt_shot_phrase("李明站在教室门口", "wide_shot")

    assert updated == "全景镜头，李明站在教室门口"
    assert applied == "全景镜头"


def test_unknown_or_empty_shot_type_is_skipped():
    """FR-106a：空值或不在映射表内的景别跳过，不改写、不告警"""
    prompt = "zoom shot on the pocket watch"

    assert normalize_prompt_shot_phrase(prompt, "") == (prompt, None)
    assert normalize_prompt_shot_phrase(prompt, "zoom") == (prompt, None)
    assert normalize_prompt_shot_phrase(prompt, "following_shot") == (prompt, None)


def test_detector_ignores_style_prefix():
    """FR-104/FR-106：``[Style: ...]`` 前缀里的措辞不参与景别探测"""
    prompt = "[Style: cinematic, wide shot framing] close-up of her face"

    assert detect_shot_type_from_text(prompt) == "close_up"


def test_zoom_is_motion_not_shot_type():
    """FR-106：探测不再把运镜词判为景别，运镜仍记入 camera.motion"""
    camera = build_camera_control("zoom shot on the pocket watch", None)

    assert detect_shot_type_from_text("zoom shot on the pocket watch") == ""
    assert detect_shot_type_from_text("缓慢变焦") == ""
    assert detect_shot_type_from_text("镜头推拉") == ""
    assert camera.shot_type == "medium_shot"
    assert camera.motion.value == CameraMotion.ZOOM.value


def test_structured_zoom_source_is_still_normalized():
    """结构化来源值 zoom 仍按精确别名保留，不受文本别名收紧影响"""
    assert build_camera_control("slow pan", "zoom").shot_type == "zoom"


def test_source_shot_type_wins_during_normalization():
    """归一以计划景别为准：camera.shot_type 与来源不一致时采用来源"""
    prompt = _fragment(
        "medium shot, a woman waits",
        camera=CameraControl(shot_type="medium_shot", source_shot_type="close_up"),
    )
    instructions = AIVideoInstructions(fragments=[prompt])

    changes = normalize_instructions_shot_phrases(instructions)

    assert prompt.prompt.startswith("close-up shot")
    assert changes == [
        {
            "fragment_id": "frag_001",
            "shot_type": "close_up",
            "applied_phrase": "close-up shot",
        }
    ]


def test_fragment_without_camera_is_skipped():
    """无 camera 的片段不参与归一"""
    prompt = _fragment("wide shot of the street", camera=None)
    instructions = AIVideoInstructions(fragments=[prompt])

    assert normalize_instructions_shot_phrases(instructions) == []
    assert prompt.prompt == "wide shot of the street"


def test_audit_reports_no_mismatch_after_normalization():
    """FR-106 共用探测器：归一后审计不再报景别不一致"""
    fragment = _fragment("wide shot of the city street at dusk while rain falls")
    instructions = AIVideoInstructions(fragments=[fragment])
    assert (
        len(_shot_mismatches(RuleQualityAuditor(ShotConfig()).audit(instructions))) == 1
    )

    normalize_instructions_shot_phrases(instructions)

    report = RuleQualityAuditor(ShotConfig()).audit(instructions)
    assert _shot_mismatches(report) == []


def test_repair_branch_normalizes_shot_mismatch():
    """AC-082：提示词修复器按 issue_code 确定性改写景别并记录真实动作"""
    agent = PromptConverterAgent(llm=None, config=ShotConfig(enable_llm=False))
    instructions = AIVideoInstructions(
        fragments=[
            _fragment(
                "wide shot of the city street at dusk",
                camera=CameraControl(shot_type="close_up", source_shot_type="close_up"),
            )
        ]
    )
    issue = BasicViolation.create_violation(
        rule_type=RuleType.SHOT_TYPE_PROMPT_MISMATCH,
        severity=SeverityLevel.WARNING,
        fragment_id="frag_001",
        source_node=PipelineNode.CONVERT_PROMPT,
    )

    repaired = agent.repair_prompts(
        instructions,
        [issue],
        FragmentSequence(fragments=[]),
    )

    assert repaired.fragments[0].prompt.startswith("close-up shot")
    assert repaired.metadata["repair_status"] == "repaired"
    actions = repaired.metadata["repair_history"][-1]["actions"]
    assert any("归一景别表述" in action for action in actions)


def test_repair_branch_clears_legacy_two_shot_phrase_conflict():
    agent = PromptConverterAgent(llm=None, config=ShotConfig(enable_llm=False))
    instructions = AIVideoInstructions(
        fragments=[
            _fragment(
                "[Style: youth] medium two-shot, Li Ming and Zhang Chen\n\n"
                "双人双人双人中景镜头：李明与张晨并肩站在走廊",
                camera=CameraControl(shot_type="two_shot", source_shot_type="two_shot"),
            )
        ]
    )
    issue = BasicViolation.create_violation(
        rule_type=RuleType.PROMPT_SHOT_PHRASE_CONFLICT,
        severity=SeverityLevel.WARNING,
        fragment_id="frag_001",
        source_node=PipelineNode.CONVERT_PROMPT,
    )

    repaired = agent.repair_prompts(
        instructions,
        [issue],
        FragmentSequence(fragments=[]),
    )

    assert "双人镜头：李明与张晨" in repaired.fragments[0].prompt
    assert "双人双人" not in repaired.fragments[0].prompt
    assert repaired.metadata["repair_status"] == "repaired"


def test_template_converter_post_process_normalizes_prompt():
    """规则转换器的 post_process 同样执行景别归一"""
    converter = TemplatePromptConverter(ShotConfig())
    fragment = VideoFragment(
        id="frag_001",
        shot_id="shot_001",
        duration=3.0,
        description="slow pan across the empty street",
        shot_type="over_shoulder",
    )

    instructions = converter.convert(
        FragmentSequence(fragments=[fragment]),
        None,
        None,
        None,
    )

    assert instructions.fragments[0].prompt.startswith("over-the-shoulder shot")


def test_shot_type_mapping_agrees_with_canonical_zh_phrases():
    mapping = ShotType.get_type_mapping()

    assert mapping[ShotType.WIDE_SHOT].startswith("全景镜头")
    assert mapping[ShotType.LONG_SHOT].startswith("远景镜头")
    assert SHOT_PHRASE_MAP["wide_shot"][1] in mapping[ShotType.WIDE_SHOT]
    assert SHOT_PHRASE_MAP["long_shot"][1] in mapping[ShotType.LONG_SHOT]


def test_template_converter_uses_fragment_shot_type_and_avoids_none():
    converter = TemplatePromptConverter(ShotConfig(enable_llm=False))
    fragment = VideoFragment(
        id="frag_002",
        shot_id="shot_002",
        duration=2.5,
        description=(
            "过渡镜头：scene_001 到 scene_002 的场景衔接，全景镜头，展现场景全貌"
        ),
        shot_type="wide_shot",
        continuity_notes={"main_character": None, "location": "场景scene_002"},
    )

    prompt = converter.convert_fragment(fragment)

    assert "None" not in prompt.prompt
    assert prompt.prompt.startswith("Wide shot")
    assert detect_shot_type_from_text(prompt.prompt) == "wide_shot"
    assert prompt.camera.shot_type == "wide_shot"


def test_template_converter_builds_audio_and_strips_spoken_dialogue():
    cue_text = "痕迹不一定非得写在纸上，去走廊看看吧。"
    parsed_script = SimpleNamespace(
        title="测试剧本",
        metadata=None,
        characters=[],
        scenes=[
            SimpleNamespace(
                location="教室",
                description="",
                elements=[
                    SimpleNamespace(
                        id="elem_003",
                        type="dialogue",
                        content=cue_text,
                        character="语文老师",
                        description="",
                        audio_context=None,
                    )
                ],
            )
        ],
    )
    fragment = VideoFragment(
        id="frag_004",
        shot_id="shot_003",
        scene_id="scene_001",
        duration=5.0,
        description=f"语文老师: {cue_text}",
        shot_type="close_up",
        element_ids=["elem_003"],
        continuity_notes={
            "main_character": "语文老师",
            "main_action": f"语文老师: {cue_text}",
        },
    )
    converter = TemplatePromptConverter(ShotConfig(enable_llm=False))

    instructions = converter.convert(
        FragmentSequence(fragments=[fragment]),
        parsed_script,
        None,
        None,
    )

    prompt = instructions.fragments[0]
    assert cue_text not in prompt.prompt
    assert "正在说话" in prompt.prompt
    assert prompt.audio is not None
    assert [cue.text for cue in prompt.audio.dialogue_cues] == [cue_text]
    assert cue_text in prompt.audio.prompt
    assert prompt.audio.duration_seconds == 5.0


def test_llm_converter_fragment_fallback_builds_audio_and_strips_dialogue():
    from penshot.agents.prompt_generator.llm_prompt_converter import LLMPromptConverter

    cue_text = "痕迹不一定非得写在纸上，去走廊看看吧。"
    parsed_script = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                elements=[
                    SimpleNamespace(
                        id="elem_003",
                        type="dialogue",
                        content=cue_text,
                        character="语文老师",
                        audio_context=None,
                    )
                ]
            )
        ]
    )
    fragment = VideoFragment(
        id="frag_004",
        shot_id="shot_003",
        duration=5.0,
        description=f"语文老师: {cue_text}",
        shot_type="close_up",
        element_ids=["elem_003"],
        continuity_notes={
            "main_character": "语文老师",
            "main_action": f"语文老师: {cue_text}",
        },
    )
    converter = LLMPromptConverter(None, ShotConfig(enable_llm=False))
    converter.parsed_script = parsed_script
    converter.script_language = "zh"

    prompt = converter._fallback_fragment_prompt(fragment)

    assert cue_text not in prompt.prompt
    assert "正在说话" in prompt.prompt
    assert prompt.audio is not None
    assert [cue.text for cue in prompt.audio.dialogue_cues] == [cue_text]
    assert cue_text in prompt.audio.prompt
