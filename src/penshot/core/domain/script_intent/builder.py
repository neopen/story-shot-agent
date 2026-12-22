"""从现有 ParsedScript 构建 ScriptIntent，不改变解析器输出契约。"""

from penshot.core.domain.script_intent.models import (
    ScriptConstraint,
    ScriptConstraintType,
    ScriptDialogue,
    ScriptEvent,
    ScriptIntent,
)
from penshot.core.domain.script_models import ElementType, ParsedScript


def build_script_intent(
    parsed_script: ParsedScript, script_id: str | None = None
) -> ScriptIntent:
    metadata = parsed_script.metadata or {}
    resolved_script_id = script_id or str(
        metadata.get("script_id") or metadata.get("id") or "script"
    )
    events: list[ScriptEvent] = []
    dialogues: list[ScriptDialogue] = []
    source_ids: list[str] = []
    constraints: list[ScriptConstraint] = []

    for scene_index, scene in enumerate(parsed_script.scenes):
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

    return ScriptIntent(
        script_id=resolved_script_id,
        title=parsed_script.title,
        events=events,
        dialogues=dialogues,
        constraints=constraints,
        scene_order=[scene.id for scene in parsed_script.scenes],
        character_names=[character.name for character in parsed_script.characters],
        source_element_ids=source_ids,
    )
