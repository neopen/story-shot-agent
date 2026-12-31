"""从现有 ParsedScript 构建 ScriptIntent，不改变解析器输出契约。"""

import re

from penshot.core.domain.dialogue_cues import find_spoken_quotes
from penshot.core.domain.script_intent.models import (
    ScriptConstraint,
    ScriptConstraintType,
    ScriptDialogue,
    ScriptEvent,
    ScriptIntent,
)
from penshot.core.domain.script_models import ElementType, ParsedScript

# 场景标记：兼容常见中英文剧本标题写法，只用于估算原文规模，不参与结构化解析。
_SCENE_MARKER_PATTERN = re.compile(
    r"^\s*(?:#+\s*|第[一二三四五六七八九十百零〇\d]+[场幕集]|场景\s*\d+|内景|外景|INT\.|EXT\.)",
    re.IGNORECASE,
)
# 对白行：形如“角色：台词”，左侧说话人通常很短，避免把“时间：夜晚”这类说明计入。
_DIALOGUE_LINE_PATTERN = re.compile(r"^\s*[^\s：:]{1,12}\s*[：:]")


def _raw_script_stats(raw_script: str | None) -> tuple[int, int, int]:
    """统计原文规模基线：非空白字数、场景标记数、对白行数。"""
    if not raw_script:
        return 0, 0, 0
    char_count = len(re.sub(r"\s", "", raw_script))
    lines = [line for line in raw_script.splitlines() if line.strip()]
    scene_markers = sum(1 for line in lines if _SCENE_MARKER_PATTERN.match(line))
    dialogue_lines = 0
    for line in lines:
        if _SCENE_MARKER_PATTERN.match(line):
            continue
        spoken_quotes = find_spoken_quotes(line)
        has_written_quote = not spoken_quotes and any(
            mark in line for mark in ("“", "”", "「", "」", "『", "』", '"')
        )
        if spoken_quotes or (
            not has_written_quote and _DIALOGUE_LINE_PATTERN.match(line)
        ):
            dialogue_lines += 1
    return char_count, scene_markers, dialogue_lines


def build_script_intent(
    parsed_script: ParsedScript,
    script_id: str | None = None,
    raw_script: str | None = None,
) -> ScriptIntent:
    metadata = parsed_script.metadata or {}
    resolved_script_id = script_id or str(
        metadata.get("script_id") or metadata.get("id") or "script"
    )
    events: list[ScriptEvent] = []
    dialogues: list[ScriptDialogue] = []
    source_ids: list[str] = []
    constraints: list[ScriptConstraint] = []

    for scene in parsed_script.scenes:
        for element in sorted(scene.elements, key=lambda item: item.sequence):
            source_ids.append(element.id)
            if element.type == ElementType.DIALOGUE:
                dialogues.append(
                    ScriptDialogue(
                        dialogue_id=f"dialogue:{element.id}",
                        source_element_id=element.id,
                        scene_id=scene.id,
                        sequence=element.sequence,
                        speaker=element.character,
                        text=element.content,
                        target_character=element.target_character,
                    )
                )
            elif element.type in (ElementType.ACTION, ElementType.SCENE):
                events.append(
                    ScriptEvent(
                        event_id=f"event:{element.id}",
                        source_element_id=element.id,
                        scene_id=scene.id,
                        sequence=element.sequence,
                        event_type=element.type.value,
                        content=element.content,
                        character=element.character,
                        target_character=element.target_character,
                        confidence=element.confidence,
                    )
                )
            constraints.append(
                ScriptConstraint(
                    constraint_id=f"preserve:{element.id}",
                    constraint_type=ScriptConstraintType.MUST_PRESERVE,
                    subject_ref=element.id,
                    description=f"保留原剧本元素：{element.content}",
                )
            )

    raw_char_count, raw_scene_markers, raw_dialogue_lines = _raw_script_stats(
        raw_script
    )
    parsed_char_count = sum(
        len(element.content or "")
        for scene in parsed_script.scenes
        for element in scene.elements
    )

    return ScriptIntent(
        script_id=resolved_script_id,
        title=parsed_script.title,
        events=events,
        dialogues=dialogues,
        constraints=constraints,
        scene_order=[scene.id for scene in parsed_script.scenes],
        character_names=[character.name for character in parsed_script.characters],
        source_element_ids=source_ids,
        raw_script_char_count=raw_char_count,
        raw_script_scene_marker_count=raw_scene_markers,
        raw_script_dialogue_line_count=raw_dialogue_lines,
        parsed_char_count=parsed_char_count,
    )
