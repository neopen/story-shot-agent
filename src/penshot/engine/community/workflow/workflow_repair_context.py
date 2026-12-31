"""修复与审查共用的源剧本事实上下文构建。"""

from __future__ import annotations

from typing import Any

from penshot.engine.community.workflow.workflow_state_types import WorkflowState


def build_finding_audit_context(state: WorkflowState) -> dict[str, Any]:
    """组装可引用的事实依据：源剧本元素、片段关联与角色/风格锚点。"""
    parsed_script = state.domain.parsed_script
    contract = state.domain.contract
    fragment_sequence = state.domain.fragment_sequence
    shot_sequence = state.domain.shot_sequence

    elements: dict[str, dict[str, str]] = {}
    scenes: list[str] = []
    scene_summaries: dict[str, dict[str, str]] = {}
    if parsed_script is not None:
        for scene in parsed_script.scenes:
            scenes.append(scene.id)
            scene_summaries[scene.id] = {
                "location": scene.location,
                "time_of_day": scene.time_of_day or "",
                "weather": scene.weather or "",
                "description": scene.description or "",
            }
            for element in scene.elements:
                element_type = getattr(element.type, "value", element.type)
                elements[element.id] = {
                    "type": str(element_type),
                    "character": element.character or "",
                    "content": element.content,
                }

    shot_element_ids: dict[str, list[str]] = {}
    if shot_sequence is not None:
        for shot in getattr(shot_sequence, "shots", None) or []:
            shot_element_ids[shot.id] = list(getattr(shot, "element_ids", []) or [])

    fragments: dict[str, dict[str, list[str]]] = {}
    if fragment_sequence is not None:
        for fragment in fragment_sequence.fragments:
            linked = list(getattr(fragment, "element_ids", []) or [])
            for element_id in shot_element_ids.get(
                getattr(fragment, "shot_id", ""), []
            ):
                if element_id not in linked:
                    linked.append(element_id)
            fragments[fragment.id] = {"element_ids": linked}

    anchors: dict[str, str] = {}
    if contract is not None:
        for name, character in contract.characters.items():
            if character.appearance_anchors:
                anchors[name] = ", ".join(
                    f"{key}={value}"
                    for key, value in character.appearance_anchors.items()
                )
    if not anchors and parsed_script is not None:
        for character in parsed_script.characters:
            description = character.description or "、".join(character.key_traits)
            if description:
                anchors[character.name] = description

    style_constraints: list[str] = []
    if contract is not None and contract.style_anchor:
        style_constraints = [
            f"{key}: {value}"
            for key, value in contract.style_anchor.items()
            if value not in (None, "", [], {})
        ]

    return {
        "elements": elements,
        "scenes": scenes,
        "scene_summaries": scene_summaries,
        "fragments": fragments,
        "character_anchors": anchors,
        "style_constraints": style_constraints,
    }


__all__ = ["build_finding_audit_context"]
