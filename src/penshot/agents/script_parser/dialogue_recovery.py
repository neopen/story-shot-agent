"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: dialogue_recovery.py
@Description: 从动作/场景元素中确定性恢复被模型误归类为动作的口头对白
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/12/30
"""

import re
from collections.abc import Callable

from penshot.core.domain.dialogue_cues import find_spoken_quotes
from penshot.core.domain.script_models import BaseElement, ElementType, ParsedScript


def _normalize_dialogue_text(text: str) -> str:
    return "".join(ch.lower() for ch in str(text or "") if ch.isalnum())


def _clean_narrative(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = re.sub(r"([，,；;、])\s*([，,；;、])+", r"\1", cleaned)
    cleaned = re.sub(r"[：:]\s*$", "", cleaned)
    return cleaned.strip(" \t，,、；;：:")


def _character_names(parsed_script: ParsedScript) -> list[str]:
    names = {
        str(character.name or "").strip()
        for character in parsed_script.characters or []
        if str(character.name or "").strip()
    }
    return sorted(names, key=len, reverse=True)


def _resolve_speaker(
    content: str,
    quote_start: int,
    fallback: str | None,
    names: list[str],
) -> str | None:
    prefix = content[:quote_start]
    best_name = ""
    best_position = -1
    for name in names:
        position = prefix.rfind(name)
        if position > best_position:
            best_name, best_position = name, position
    if best_name:
        return best_name
    fallback_name = str(fallback or "").strip()
    return fallback_name or None


def _element_id_factory(parsed_script: ParsedScript) -> Callable[[], str]:
    used_ids = {
        str(element.id) for scene in parsed_script.scenes for element in scene.elements
    }
    max_number = max(
        (
            int(match.group(1))
            for element_id in used_ids
            if (match := re.fullmatch(r"elem_(\d+)", element_id))
        ),
        default=0,
    )
    next_number = max(max_number, len(used_ids)) + 1

    def _new_id() -> str:
        nonlocal next_number
        while True:
            candidate = f"elem_{next_number:03d}"
            next_number += 1
            if candidate not in used_ids:
                used_ids.add(candidate)
                return candidate

    return _new_id


def _split_element(
    element: BaseElement,
    *,
    names: list[str],
    existing_dialogue_texts: set[str],
    new_id: Callable[[], str],
) -> tuple[list[BaseElement], list[tuple[str, str, str | None]]]:
    content = str(element.content or "")
    spans = find_spoken_quotes(content, min_chars=1)
    if not spans:
        return [element], []

    pieces: list[tuple[str, str, str | None]] = []
    cursor = 0
    recovered_dialogues: list[tuple[str, str, str | None]] = []
    for start, end, quote in spans:
        narrative = _clean_narrative(content[cursor:start])
        if narrative:
            pieces.append(("narrative", narrative, None))
        normalized = _normalize_dialogue_text(quote)
        if normalized not in existing_dialogue_texts:
            speaker = _resolve_speaker(content, start, element.character, names)
            pieces.append(("dialogue", quote, speaker))
            recovered_dialogues.append(("dialogue", quote, speaker))
        cursor = end
    tail = _clean_narrative(content[cursor:])
    if tail:
        pieces.append(("narrative", tail, None))

    if not recovered_dialogues:
        return [element], []

    built: list[BaseElement] = []
    for index, (kind, value, speaker) in enumerate(pieces):
        if index == 0:
            item = element.model_copy(deep=True)
            if kind == "dialogue":
                item.type = ElementType.DIALOGUE
                item.content = value
                item.character = speaker
                item.description = None
                item.prop_object = None
            else:
                item.content = value
        elif kind == "dialogue":
            item = BaseElement(
                id=new_id(),
                type=ElementType.DIALOGUE,
                sequence=element.sequence + index,
                duration=max(1.0, min(float(element.duration or 3.0), 3.0)),
                confidence=min(0.95, max(0.75, float(element.confidence or 0.8))),
                content=value,
                character=speaker,
                description=None,
                audio_context=None,
            )
        else:
            item = element.model_copy(deep=True)
            item.id = new_id()
            item.content = value
            item.description = None
        built.append(item)
    return built, recovered_dialogues


def restore_spoken_dialogues(parsed_script: ParsedScript) -> int:
    """把动作/场景元素中误写的口头对白拆成 DIALOGUE 元素，返回恢复条数。"""
    names = _character_names(parsed_script)
    new_id = _element_id_factory(parsed_script)
    recovered_count = 0
    for scene in parsed_script.scenes:
        existing_dialogue_texts = {
            _normalize_dialogue_text(element.content)
            for element in scene.elements
            if element.type == ElementType.DIALOGUE and element.content
        }
        rebuilt: list[BaseElement | None] = []
        changed = False
        for element in scene.elements:
            if (
                element.type not in (ElementType.ACTION, ElementType.SCENE)
                or not (element.content or "").strip()
            ):
                rebuilt.append(element)
                continue
            pieces, recovered = _split_element(
                element,
                names=names,
                existing_dialogue_texts=existing_dialogue_texts,
                new_id=new_id,
            )
            if recovered:
                changed = True
                recovered_count += len(recovered)
                rebuilt.extend(pieces)
            else:
                rebuilt.append(element)
        if changed:
            scene.elements = [item for item in rebuilt if item is not None]
            for index, element in enumerate(scene.elements, start=1):
                element.sequence = index
    return recovered_count
