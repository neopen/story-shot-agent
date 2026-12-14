"""对白结构化回归测试（P0-2）。

覆盖单镜头多说话人拆分、单说话人 voice_character 对齐，以及无对白片段
不构造对白。
"""

from types import SimpleNamespace

from penshot.agents.prompt_generator.dialogue_cues import (
    UNKNOWN_SPEAKER,
    apply_dialogue_cues,
    build_dialogue_cues,
    validate_dialogue_attribution,
)
from penshot.agents.prompt_generator.prompt_converter_models import (
    AIAudioDialogueCue,
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.providers.model_adapter.model_models import AdaptedPromptPackage
from penshot.providers.model_adapter.quality_gate import apply_quality_gate


def _script(*elements: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        scenes=[
            SimpleNamespace(
                id="scene_001",
                location="城市公寓客厅",
                elements=list(elements),
            )
        ]
    )


def _dialogue(
    element_id: str,
    character: str,
    content: str,
    delivery: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=element_id,
        type="dialogue",
        character=character,
        content=content,
        audio_context=SimpleNamespace(description=delivery) if delivery else None,
    )


def _audio() -> AIAudioPrompt:
    return AIAudioPrompt(
        audio_id="audio_003",
        prompt="雨声与电话人声",
        voice_character="林然",
        voice_description="年轻女性，疲惫沙哑",
    )


def test_single_speaker_overrides_voice_character():
    """单说话人：voice_character 对齐剧本说话人，音色取表演提示"""
    script = _script(
        _dialogue(
            "elem_004", "陈默", "是我。", "电话听筒中传出的沙哑男声，略带电流质感"
        )
    )
    fragment = SimpleNamespace(id="frag_003", element_ids=["elem_004"], metadata={})

    cues = build_dialogue_cues(script, fragment, "zh")
    audio = apply_dialogue_cues(_audio(), cues)

    assert [(cue.speaker_id, cue.text) for cue in cues] == [("陈默", "是我。")]
    assert audio.voice_character == "陈默"
    assert audio.voice_description == "电话听筒中传出的沙哑男声，略带电流质感"
    assert audio.dialogue_cues == cues


def test_multiple_speakers_clear_single_voice_fields():
    """多说话人：单个 voice_character 无法表达，清空并落到 dialogue_cues"""
    script = _script(
        _dialogue("elem_004", "陈默", "是我。", "沙哑男声"),
        _dialogue("elem_006", "林然", "……陈默？你还好吗？", "哽咽的女声"),
    )
    fragment = SimpleNamespace(
        id="frag_003", element_ids=["elem_004", "elem_006"], metadata={}
    )

    cues = build_dialogue_cues(script, fragment, "zh")
    audio = apply_dialogue_cues(_audio(), cues)

    assert [cue.speaker_id for cue in cues] == ["陈默", "林然"]
    assert audio.voice_character is None
    assert audio.voice_description is None
    assert [cue.text for cue in audio.dialogue_cues] == ["是我。", "……陈默？你还好吗？"]


def test_fragment_without_dialogue_keeps_audio_untouched():
    """无对白元素：不构造 dialogue_cues，也不改写原音频字段"""
    script = _script(_dialogue("elem_001", "林然", ""))
    fragment = SimpleNamespace(id="frag_001", element_ids=["elem_001"], metadata={})

    cues = build_dialogue_cues(script, fragment, "zh")
    audio = apply_dialogue_cues(_audio(), cues)

    assert cues == []
    assert audio.dialogue_cues == []
    assert audio.voice_character == "林然"


def test_missing_speaker_is_marked_unknown():
    """对白元素缺少说话人时标记 unknown，不冒充其他角色"""
    script = _script(_dialogue("elem_009", "", "谁在那里？"))
    fragment = SimpleNamespace(id="frag_009", element_ids=["elem_009"], metadata={})

    cues = build_dialogue_cues(script, fragment, "zh")

    assert cues[0].speaker_id == UNKNOWN_SPEAKER
    assert apply_dialogue_cues(_audio(), cues).voice_character == "林然"


def test_validate_detects_wrong_speaker_in_bilingual_prompt():
    """P0-2：音频文本把台词写给非结构化说话人时必须告警（frag_003 回归）"""
    text = (
        "brief silence then a low male voice saying 「是我。」, "
        "followed by Lin Ran responding 「是我。」\n\n"
        "短暂沉默后电话听筒中传来沙哑男声说「是我。」，"
        "随后林然以沙哑沉重的嗓音回应「是我。」"
    )
    cues = [AIAudioDialogueCue(speaker_id="陈默", text="是我。")]

    warnings = validate_dialogue_attribution(
        text, cues, main_character="林然", language="zh"
    )

    assert any("归给林然" in warning for warning in warnings)
    assert any("结构化对白仅1条" in warning for warning in warnings)


def test_validate_passes_when_speaker_matches():
    """对白归属正确时不产生噪声告警"""
    text = "雨声持续\n\n雨声持续，林然哽咽着说「你还好吗？」"

    warnings = validate_dialogue_attribution(
        text,
        [AIAudioDialogueCue(speaker_id="林然", text="你还好吗？")],
        main_character="林然",
        language="zh",
    )

    assert warnings == []


def test_quality_gate_reports_audio_speaker_mismatch():
    """Gate 1 把音频说话人不一致回写到片段告警"""
    audio = AIAudioPrompt(
        audio_id="audio_003",
        prompt=(
            "a low male voice saying 「是我。」\n\n"
            "男声说「是我。」，随后林然回应「是我。」"
        ),
        dialogue_language="zh",
        dialogue_cues=[AIAudioDialogueCue(speaker_id="陈默", text="是我。")],
    )
    prompt = AIVideoPrompt(
        fragment_id="frag_003",
        prompt="close-up of 林然",
        duration=2.5,
        main_character="林然",
        audio=audio,
    )
    instructions = AIVideoInstructions(fragments=[prompt])
    package = AdaptedPromptPackage(
        fragment_id="frag_003",
        target_model="kling_3",
        prompt="adapted",
        duration=2.5,
    )

    apply_quality_gate([package], instructions)

    assert any("结构化对白说话人为陈默" in warning for warning in package.warnings)
    assert prompt.requires_special_attention is True
