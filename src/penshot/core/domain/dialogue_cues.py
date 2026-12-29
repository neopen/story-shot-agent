"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: dialogue_cues.py
@Description: 片段对白结构化：按剧本对白元素生成 speaker_id / text / delivery
@Author: neopen
@Time: 2026/12/14
"""

import logging
import re
from collections.abc import Iterator
from typing import Any, Literal, cast

from penshot.core.domain.prompt_converter_models import (
    AIAudioDialogueCue,
    AIAudioPrompt,
    AudioVoiceType,
)
from penshot.core.domain.script_models import ElementType

logger = logging.getLogger(__name__)

# 无法识别说话人时的占位 ID；下游不得把它当成真实角色
UNKNOWN_SPEAKER = "unknown"

# 音频提示词通常为中英双语（\n\n 分隔）：说话人校验只看剧本语言所在段，
# 避免另一语言段的译名/罗马音造成误判。
_LANGUAGE_SEGMENT_SPLIT_RE = re.compile(r"\n{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_QUOTE_RE = re.compile(r"[「『“\"]([^」』”\"]{1,200})[」』”\"]")
_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]")


def fragment_element_ids(fragment: Any) -> list[str]:
    """汇总片段关联的剧本元素ID（模型字段 + metadata 继承）

    ``original_element_ids`` 来自分镜拆分前的镜头，用于保留被拆分片段的
    原始对白；去重后保持首次出现顺序。
    """
    ids: list[str] = list(getattr(fragment, "element_ids", None) or [])
    metadata = getattr(fragment, "metadata", None)
    if isinstance(metadata, dict):
        ids.extend(metadata.get("element_ids") or [])
        ids.extend(metadata.get("original_element_ids") or [])
    return list(dict.fromkeys(str(item) for item in ids if str(item).strip()))


_fragment_element_ids = fragment_element_ids


def _iter_elements(parsed_script: Any) -> Iterator[Any]:
    """按场景顺序遍历剧本元素"""
    for scene in getattr(parsed_script, "scenes", None) or []:
        yield from getattr(scene, "elements", None) or []


def _is_dialogue_element(element: Any) -> bool:
    """判断元素是否为对白（兼容 str 与 ElementType 枚举）"""
    element_type = getattr(element, "type", "")
    raw = getattr(element_type, "value", element_type)
    return str(raw).strip().lower() == ElementType.DIALOGUE.value


def _delivery_hint(element: Any) -> str | None:
    """从元素音频上下文提取表演/音色提示"""
    audio_context = getattr(element, "audio_context", None)
    description = str(getattr(audio_context, "description", "") or "").strip()
    return description or None


def build_dialogue_cues(
    parsed_script: Any, fragment: Any, language: str | None = None
) -> list[AIAudioDialogueCue]:
    """把片段关联的对白元素转换为结构化对白

    一个片段可能包含多个说话人（如电话两端），必须逐句保留 speaker_id，
    不能用单个 ``voice_character`` 表达。

    Args:
        parsed_script: 剧本解析结果；为空时返回空列表
        fragment: 片段对象，读取 ``element_ids`` 与 metadata 中的元素ID
        language: 台词语言（zh/en）；缺省时不写入

    Returns:
        按剧本顺序排列的对白列表；无对白元素时为空
    """
    if parsed_script is None or fragment is None:
        return []
    element_ids = set(_fragment_element_ids(fragment))
    if not element_ids:
        return []

    cue_language = cast(
        'Literal["zh", "en"] | None',
        language if language in ("zh", "en") else None,
    )
    cues: list[AIAudioDialogueCue] = []
    for element in _iter_elements(parsed_script):
        element_id = str(getattr(element, "id", "") or "")
        if element_id not in element_ids:
            continue
        if not _is_dialogue_element(element):
            continue
        text = str(getattr(element, "content", "") or "").strip()
        if not text:
            continue
        speaker = str(getattr(element, "character", "") or "").strip()
        if not speaker:
            logger.debug(f"对白元素 {element_id} 缺少说话人，标记为 {UNKNOWN_SPEAKER}")
        cues.append(
            AIAudioDialogueCue(
                speaker_id=speaker or UNKNOWN_SPEAKER,
                text=text,
                delivery=_delivery_hint(element),
                language=cue_language,
            )
        )
    return cues


def apply_dialogue_cues(
    audio: AIAudioPrompt, cues: list[AIAudioDialogueCue]
) -> AIAudioPrompt:
    """把结构化对白写入音频提示词并修正单说话人字段

    - 单说话人：``voice_character`` 对齐该说话人，音色描述优先采用其表演提示；
    - 多说话人：清空 ``voice_character`` / ``voice_description``，避免一个音色
      承担多个角色，具体信息交由 ``dialogue_cues`` 表达。
    """
    if not cues:
        return audio

    result = audio.model_copy(deep=True)
    result.dialogue_cues = cues
    speakers = list(
        dict.fromkeys(
            cue.speaker_id
            for cue in cues
            if cue.speaker_id and cue.speaker_id != UNKNOWN_SPEAKER
        )
    )
    if len(speakers) == 1:
        result.voice_character = speakers[0]
        delivery = next((cue.delivery for cue in cues if cue.delivery), None)
        if delivery:
            result.voice_description = delivery
        result.voice_type = AudioVoiceType.CHARACTER_DIALOGUE
    elif len(speakers) > 1:
        logger.debug(f"片段包含多个说话人，voice_character 置空: {speakers}")
        result.voice_character = None
        result.voice_description = None
        result.voice_type = AudioVoiceType.CHARACTER_DIALOGUE
    return result


def _cjk_ratio(text: str) -> float:
    """中日韩字符占“文字字符”的比例，用于区分双语段落"""
    cjk = len(_CJK_RE.findall(text or ""))
    latin = len(_LATIN_RE.findall(text or ""))
    total = cjk + latin
    return cjk / total if total else 0.0


def _language_segment(text: str, language: str) -> str:
    """取音频提示词中剧本语言对应的段落

    提示词通常是“英文描述 + \\n\\n + 原文描述”。两段都可能出现中文台词引号，
    因此按中日韩字符占比选择：中文剧本取占比最高的段落，英文剧本取最低的。
    """
    segments = [
        seg for seg in _LANGUAGE_SEGMENT_SPLIT_RE.split(text or "") if seg.strip()
    ]
    if len(segments) <= 1:
        return text or ""
    if language == "en":
        return min(segments, key=_cjk_ratio)
    return max(segments, key=_cjk_ratio)


def _speaker_before(text: str, position: int, names: list[str]) -> str:
    """定位引号前最后一个角色名（同一子句内）

    只在当前子句内回溯：跨子句回溯会把上一句的主语误当成本句说话人。
    """
    head = text[:position]
    clauses = _CLAUSE_SPLIT_RE.split(head)
    clause = next((item for item in reversed(clauses) if item.strip()), "")
    best_name = ""
    best_position = -1
    for name in names:
        index = clause.rfind(name)
        if index > best_position:
            best_name, best_position = name, index
    return best_name


def validate_dialogue_attribution(
    text: str,
    cues: list[AIAudioDialogueCue],
    main_character: str = "",
    language: str = "zh",
) -> list[str]:
    """校验音频提示词中的对白归属是否与结构化对白一致

    LLM 可能在音频描述里把同一句台词写给错误角色（frag_003：结构化对白是
    陈默说「是我。」，文本却写“林然回应「是我。」”）。``dialogue_cues`` 是
    剧本元素的确定性结论，因此以它为准检查：

    - 引号对白数量不得多于结构化对白条数；
    - 引号前出现的角色名必须是该条对白的说话人。

    Args:
        text: 音频提示词正文
        cues: 结构化对白（来自剧本元素）
        main_character: 片段主角色，补充可识别的角色名
        language: 剧本语言（zh/en），用于选择校验段落

    Returns:
        不一致告警列表；空列表表示校验通过
    """
    if not text or not cues:
        return []

    cue_speakers = list(
        dict.fromkeys(
            cue.speaker_id
            for cue in cues
            if cue.speaker_id and cue.speaker_id != UNKNOWN_SPEAKER
        )
    )
    if not cue_speakers:
        return []

    segment = _language_segment(text, language)
    quotes = list(_QUOTE_RE.finditer(segment))
    if not quotes:
        return []

    warnings: list[str] = []
    if len(quotes) > len(cues):
        warnings.append(
            f"音频提示词包含{len(quotes)}段对白，结构化对白仅{len(cues)}条，"
            "说话人与台词请以 dialogue_cues 为准"
        )

    names = list(
        dict.fromkeys([*cue_speakers, *([main_character] if main_character else [])])
    )
    expected = set(cue_speakers)
    for match in quotes:
        speaker = _speaker_before(segment, match.start(), names)
        if not speaker or speaker in expected:
            continue
        line = match.group(1).strip()
        warnings.append(
            f"音频提示词把对白「{line}」归给{speaker}，"
            f"结构化对白说话人为{'、'.join(cue_speakers)}"
        )
    return list(dict.fromkeys(warnings))


# 中文/英文合理语速上限：中文约 4 字/秒，英文约 2.8 词/秒
MAX_CJK_CHARS_PER_SECOND = 4.0
MAX_LATIN_WORDS_PER_SECOND = 2.8

_SPEECH_CLAUSE_EN_RE = re.compile(
    r"(?i)[^,.;\n]*\b(?:speaking|saying|says|said|whispering|shouting|"
    r"replying|responds|replies|voice)\b[^,.;\n]*"
    r"['\"「『“][^'\"」』”]*['\"」』”][^,.;\n]*"
)
_SPEECH_CLAUSE_ZH_RE = re.compile(
    r"[^，,。；;\n]*(?:说道|说|问道|问|喊道|喊|低语|回应|回答|声道)"
    r"[^，,。；;\n]*[「『“\"][^」』”\"]*[」』”\"][^，,。；;\n]*"
)
_ANY_QUOTE_RE = re.compile(r"[「『“\"']([^」』”\"']{1,300})[」』”\"']")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+")


def estimate_dialogue_duration(cues: list[AIAudioDialogueCue]) -> float:
    """按语速上限估算台词所需最短时长（秒）。"""
    required = 0.0
    for cue in cues or []:
        text = str(cue.text or "")
        cjk_chars = len(_CJK_CHAR_RE.findall(text))
        latin_words = len(_LATIN_WORD_RE.findall(text))
        required += max(
            cjk_chars / MAX_CJK_CHARS_PER_SECOND,
            latin_words / MAX_LATIN_WORDS_PER_SECOND,
        )
    return round(required, 2)


def dialogue_rate_issues(cues: list[AIAudioDialogueCue], duration: float) -> list[str]:
    """检测台词语速是否超出片段时长可承载范围。"""
    if not cues or not duration or duration <= 0:
        return []
    required = estimate_dialogue_duration(cues)
    if required <= float(duration) + 0.25:
        return []
    total_chars = sum(
        len(_CJK_CHAR_RE.findall(str(cue.text or "")))
        + len(_LATIN_WORD_RE.findall(str(cue.text or "")))
        for cue in cues
    )
    rate = total_chars / float(duration)
    message = (
        f"片段时长 {duration:g}s 不足以承载对白（预计至少 {required:g}s，"
        f"当前约 {rate:.1f} 字/词每秒），请拆分片段或精简台词"
    )
    return [message]


def _strip_all_dialogue(text: str) -> str:
    """移除音频提示词中的所有对白引号与说话前缀，仅保留环境/音效描述。"""
    cleaned = _SPEECH_CLAUSE_EN_RE.sub("", text or "")
    cleaned = _SPEECH_CLAUSE_ZH_RE.sub("", cleaned)
    cleaned = _ANY_QUOTE_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,，;；.。])", r"\1", cleaned)
    cleaned = re.sub(r"(?:[,，;；]\s*){2,}", lambda m: m.group(0)[0], cleaned)
    cleaned = re.sub(r"(?m)^[\s,，;；:：]+", "", cleaned)
    cleaned = re.sub(r"[\s,，;；:：]+$", "", cleaned)
    return "\n\n".join(
        part.strip(" ,，;；:：") for part in cleaned.split("\n\n") if part.strip()
    )


def _format_cue_line(cue: AIAudioDialogueCue, language: str) -> str:
    speaker = cue.speaker_id if cue.speaker_id != UNKNOWN_SPEAKER else ""
    if language == "en":
        speaker = speaker or "voice"
        return f'{speaker} says: "{cue.text}"'
    speaker = speaker or "画外音"
    return f"{speaker}说：「{cue.text}」"


def enforce_audio_dialogue_consistency(
    audio: AIAudioPrompt,
    cues: list[AIAudioDialogueCue],
    language: str = "zh",
) -> AIAudioPrompt:
    """让音频提示词只包含本片段的结构化台词，剥离跨片段/截断台词。"""
    result = audio.model_copy(deep=True)
    cleaned = _strip_all_dialogue(result.prompt)
    segments = [part for part in cleaned.split("\n\n") if part.strip()]
    if not segments:
        segments = [""]
    if cues:
        target_idx = 0
        if len(segments) > 1:
            target_idx = (
                min(range(len(segments)), key=lambda i: _cjk_ratio(segments[i]))
                if language == "en"
                else max(range(len(segments)), key=lambda i: _cjk_ratio(segments[i]))
            )
        cue_lines = [_format_cue_line(cue, language) for cue in cues]
        separator = "; " if language == "en" else "；"
        existing = segments[target_idx].strip()
        segments[target_idx] = (
            f"{existing}{separator}{separator.join(cue_lines)}"
            if existing
            else separator.join(cue_lines)
        )
        result.prompt = "\n\n".join(segment for segment in segments if segment.strip())
    else:
        result.prompt = "\n\n".join(segment for segment in segments if segment.strip())
        if not result.prompt:
            result.prompt = (
                "ambient room tone, no spoken dialogue"
                if language == "en"
                else "环境底噪，无对白"
            )
    return result
