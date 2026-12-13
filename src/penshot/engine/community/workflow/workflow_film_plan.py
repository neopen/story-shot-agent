"""FilmPlan 聚合与 Agent 内部 DTO 之间的边界转换。"""

from __future__ import annotations

import copy
import os
import re
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar, cast

from pydantic import BaseModel

from penshot.agents.base.character_names import (
    normalize_character_name,
    split_character_names,
)
from penshot.agents.prompt_generator.prompt_converter_models import (
    AIAudioPrompt,
    AIVideoInstructions,
    AIVideoPrompt,
    CameraControl,
)
from penshot.agents.quality_validator.quality_auditor_enum import AuditStatus
from penshot.agents.quality_validator.quality_auditor_models import (
    QualityAuditReport,
)
from penshot.agents.script_parser.script_parser_models import ParsedScript
from penshot.agents.shot_planner.shot_segmenter_models import (
    ShotSequence,
    ShotType,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
)
from penshot.core.contracts import FilmPlan
from penshot.core.contracts.shared.generated import Track

PARSER_NAMESPACE = "penshot.parser"
SEGMENTER_NAMESPACE = "penshot.segmenter"
SPLITTER_NAMESPACE = "penshot.splitter"
PROMPT_NAMESPACE = "penshot.prompt_converter"
QUALITY_NAMESPACE = "penshot.quality_auditor"
WORKFLOW_NAMESPACE = "penshot.workflow"

# 对外输出默认剔除的各阶段全量转储；内部仍完整保留，仅在调试开关下恢复
_HEAVY_STAGE_NAMESPACES = frozenset(
    {
        PARSER_NAMESPACE,
        SEGMENTER_NAMESPACE,
        SPLITTER_NAMESPACE,
        PROMPT_NAMESPACE,
        QUALITY_NAMESPACE,
    }
)


def _include_stage_dumps() -> bool:
    """读取调试开关，默认不在对外输出中保留各阶段全量转储。"""
    flag = os.getenv("PENSHOT_INCLUDE_STAGE_DUMPS", "")
    return flag.strip().lower() in {"1", "true", "yes", "on"}


def slim_film_plan_payload(
    value: Any, *, include_stage_dumps: bool | None = None
) -> dict[str, Any] | None:
    """把 FilmPlan（模型或字典）转为对外 JSON，并按配置剔除阶段全量转储。

    契约要求 ``extensions`` 存在，但不要求携带各 Agent 的完整中间产物；
    这里只保留轻量元数据（窗口、连续性、工作流等），避免响应体膨胀。
    """
    if value is None:
        return None
    if isinstance(value, FilmPlan):
        data: dict[str, Any] = value.model_dump(mode="json", by_alias=True)
    elif isinstance(value, Mapping):
        data = dict(value)
    else:
        return None

    keep = (
        _include_stage_dumps() if include_stage_dumps is None else include_stage_dumps
    )
    if keep:
        return data

    extensions = data.get("extensions")
    if isinstance(extensions, Mapping):
        data = dict(data)
        data["extensions"] = {
            key: item
            for key, item in extensions.items()
            if key not in _HEAVY_STAGE_NAMESPACES
        }
    return data


def slim_result_data(result: Any, *, include_stage_dumps: bool | None = None) -> Any:
    """精简任务结果中的 film_plan，其余字段保持不变。"""
    if not isinstance(result, dict):
        return result
    data = result.get("data")
    if not isinstance(data, dict) or "film_plan" not in data:
        return result
    slimmed = slim_film_plan_payload(
        data.get("film_plan"), include_stage_dumps=include_stage_dumps
    )
    if slimmed is None:
        return result
    return {**result, "data": {**data, "film_plan": slimmed}}


_SHOT_TYPE_MAP = {
    "close_up": "close_up",
    "extreme_close_up": "extreme_close_up",
    "wide_shot": "wide",
    "long_shot": "full",
    "medium_shot": "medium",
    "over_shoulder": "medium",
    "pov": "medium",
    "two_shot": "full",
    "following_shot": "medium",
    "panorama": "wide",
    "zoom": "medium",
    "action": "medium",
    "moving": "medium",
}
_SHOT_TYPE_REVERSE = {
    "extreme_wide": ShotType.WIDE_SHOT,
    "wide": ShotType.WIDE_SHOT,
    "full": ShotType.LONG_SHOT,
    "medium": ShotType.MEDIUM_SHOT,
    "medium_close_up": ShotType.MEDIUM_SHOT,
    "close_up": ShotType.CLOSE_UP,
    "extreme_close_up": ShotType.EXTREME_CLOSE_UP,
}


def _to_data(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python")
    if isinstance(value, Mapping):
        return {key: _to_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_to_data(item) for item in value)
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return {
            key: _to_data(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return copy.deepcopy(value)


def _without_default_nulls(
    model_type: type[BaseModel], value: Mapping[str, Any]
) -> dict[str, Any]:
    """省略旧 DTO 中默认 None 但类型声明不允许 null 的字段。"""
    fields = model_type.model_fields
    return {
        key: item
        for key, item in value.items()
        if not (
            item is None
            and key in fields
            and not (field := fields[key]).is_required()
            and (field.default is None or field.default_factory is not None)
        )
    }


_ModelT = TypeVar("_ModelT", bound=BaseModel)


def _model(model_type: type[_ModelT], value: Any) -> _ModelT:
    if isinstance(value, model_type):
        return value
    return model_type.model_validate(
        _without_default_nulls(model_type, _to_data(value))
    )


def _parsed_script_data(value: Any) -> Any:
    """补齐旧调用方在解析边界提供的部分角色字段。"""
    if isinstance(value, ParsedScript):
        return value
    data = _to_data(value)
    if not isinstance(data, Mapping):
        return data
    normalized = dict(data)
    characters = []
    for character in normalized.get("characters") or []:
        if isinstance(character, Mapping):
            details = dict(character)
            details["gender"] = details.get("gender") or "unknown"
            details["role"] = details.get("role") or "unknown"
            characters.append(details)
        else:
            characters.append(character)
    normalized["characters"] = characters
    return normalized


def _shot_sequence_data(value: Any) -> Any:
    """补齐旧调用方在分镜边界省略的镜头描述。"""
    if isinstance(value, ShotSequence):
        return value
    data = _to_data(value)
    if not isinstance(data, Mapping):
        return data
    normalized = dict(data)
    shots = []
    for shot in normalized.get("shots") or []:
        if isinstance(shot, Mapping):
            details = dict(shot)
            details["description"] = details.get("description") or ""
            shots.append(details)
        else:
            shots.append(shot)
    normalized["shots"] = shots
    return normalized


def _plan_data(plan: FilmPlan) -> dict[str, Any]:
    return plan.model_dump(mode="json", by_alias=True, exclude_unset=True)


def _namespace(data: dict[str, Any], name: str) -> dict[str, Any]:
    extensions = data.setdefault("extensions", {})
    return cast(dict[str, Any], extensions.setdefault(name, {}))


def _metadata_namespace(value: dict[str, Any], name: str) -> dict[str, Any]:
    metadata = value.setdefault("metadata", {}) or {}
    return cast(dict[str, Any], metadata.setdefault(name, {}))


def _bump(data: dict[str, Any]) -> None:
    data["revision"] = int(data.get("revision", 1)) + 1


def _identifier(value: Any, fallback: str) -> str:
    text = str(getattr(value, "value", value) or fallback).strip()
    return text[:256] or fallback


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def _normalize_shot_type(value: Any) -> str:
    raw = _enum_value(value)
    return _SHOT_TYPE_MAP.get(raw, raw if raw in _SHOT_TYPE_REVERSE else "medium")


def _legacy_shot_type(value: Any, raw: Any = None) -> ShotType:
    if raw:
        try:
            return ShotType(_enum_value(raw))
        except ValueError:
            pass
    return _SHOT_TYPE_REVERSE.get(_enum_value(value), ShotType.MEDIUM_SHOT)


def _parse_datetime(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            parsed = fallback
    else:
        parsed = fallback
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def create_film_plan(
    script_id: str,
    raw_script: str,
    task_id: str | None = None,
) -> FilmPlan:
    """创建可通过共享契约校验的初始 FilmPlan。"""
    now = datetime.now(timezone.utc)
    language = "zh" if re.search(r"[\u4e00-\u9fff]", raw_script) else "en"
    script_format = "markdown" if raw_script.lstrip().startswith("#") else "plain_text"
    return FilmPlan.model_validate(
        {
            "schema": "penshot.film_plan",
            "schema_version": "1.0",
            "plan_id": f"plan_{script_id}",
            "revision": 1,
            "timeline_origin": now.isoformat(),
            "project_id": None,
            "status": "DRAFT",
            "script": {
                "script_id": script_id,
                "title": "未命名剧本",
                "content": raw_script,
                "format": script_format,
                "language": language,
                "metadata": {},
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            },
            "storyboard": {
                "storyboard_id": f"storyboard_{script_id}",
                "script_id": script_id,
                "sequence_ids": ["sequence_001"],
                "total_duration_seconds": 0.0,
                "metadata": {},
            },
            "characters": [],
            "scenes": [],
            "shots": [],
            "fragments": [],
            "prompts": [],
            "assets": [],
            "style_profile": {
                "style_id": "style_default",
                "name": "默认电影风格",
                "description": "保持角色、场景与视觉风格一致。",
                "reference_asset_ids": [],
            },
            "story_analysis": {
                "logline": raw_script[:2048] or "等待剧本解析。",
                "genres": [],
                "themes": [],
                "character_arcs": [],
                "narrative_beats": [],
            },
            "audio_plan": {"total_duration_seconds": 0.0, "tracks": []},
            "model_route_plan": {"routes": []},
            "continuity": {
                "score": 100.0,
                "character_states": [],
                "scene_states": [],
                "issues": [],
            },
            "quality_report": {
                "report_id": f"quality_{script_id}",
                "script_id": script_id,
                "generated_at": now.isoformat(),
                "overall_score": 100.0,
                "verdict": "PASS",
                "dimensions": {},
                "findings": [],
            },
            "provenance": {
                "source_kind": "SCRIPT",
                "producer": "penshot-community",
                "generated_at": now.isoformat(),
                "source_script_ids": [script_id],
                "input_artifact_ids": [],
                "tool_versions": {"penshot": "0.4.9"},
            },
            "extensions": {
                WORKFLOW_NAMESPACE: {
                    "task_id": task_id,
                    "domain_schema": "film-plan-v1",
                }
            },
        }
    )


def rebind_film_plan(
    plan: FilmPlan,
    script_id: str,
    raw_script: str,
    task_id: str | None = None,
) -> FilmPlan:
    """把工作流输入身份同步到聚合根。"""
    data = _plan_data(plan)
    old_script_id = data["script"]["script_id"]
    workflow = _namespace(data, WORKFLOW_NAMESPACE)
    changed = (
        old_script_id != script_id
        or data["script"]["content"] != raw_script
        or workflow.get("task_id") != task_id
    )
    data["script"]["script_id"] = script_id
    data["script"]["content"] = raw_script
    data["storyboard"]["script_id"] = script_id
    for character in data["characters"]:
        character["script_id"] = script_id
    for scene in data["scenes"]:
        scene["script_id"] = script_id
    data["quality_report"]["script_id"] = script_id
    data["provenance"]["source_script_ids"] = [script_id]
    workflow["task_id"] = task_id
    if changed:
        data["script"]["updated_at"] = datetime.now(timezone.utc).isoformat()
        _bump(data)
    return FilmPlan.model_validate(data)


def _known_character_names(data: dict[str, Any]) -> list[str]:
    return [character["name"] for character in data.get("characters", [])]


def _character_ids(value: Any, known_names: list[str]) -> list[str]:
    if not value:
        return []
    raw = str(value)
    if raw in known_names:
        return [raw]
    parts = [part.strip() for part in re.split(r"[,，、/]+", raw) if part.strip()]
    matches = [part for part in parts if part in known_names]
    return list(dict.fromkeys(matches))


def _resolve_character_id(value: Any, known_names: list[str]) -> str | None:
    """把角色描述对齐到已登记的角色 ID。

    契约要求 ``Fragment.main_character`` 是单个角色 ID 或 ``null``；分镜和切片
    Agent 可能写入复合值（``"李明, 张晨"``）、占位词（``"无"``）或幻觉角色。
    这里按角色粒度拆分后取首个已登记的名字，无法可靠对齐时返回 ``None``，
    避免把非法引用写入 FilmPlan。
    """
    known = {normalize_character_name(name): name for name in known_names}
    whole = normalize_character_name(value)
    if whole and whole in known:
        return known[whole]
    for name in split_character_names(value):
        if name in known:
            return known[name]
    return None


def upsert_parsed_script(plan: FilmPlan, value: Any) -> FilmPlan:
    """用解析结果更新脚本、角色与场景标准实体。"""
    parsed = _model(ParsedScript, _parsed_script_data(value))
    data = _plan_data(plan)
    parser = _namespace(data, PARSER_NAMESPACE)
    parser.update(
        {
            "metadata": _to_data(parsed.metadata),
            "title": parsed.title,
            "global_metadata": _to_data(parsed.global_metadata),
            "stats": _to_data(parsed.stats),
            "character_details": {
                character.name: _to_data(character) for character in parsed.characters
            },
            "scene_elements": {
                scene.id: [_to_data(element) for element in scene.elements]
                for scene in parsed.scenes
            },
        }
    )
    script_metadata = _metadata_namespace(data["script"], PARSER_NAMESPACE)
    script_metadata.update({"title": parsed.title, "stats": _to_data(parsed.stats)})
    data["script"]["title"] = parsed.title or data["script"]["title"]
    target_duration = parsed.stats.get("target_duration")
    if isinstance(target_duration, (int, float)):
        data["script"]["target_duration_seconds"] = float(target_duration)

    characters = [
        {
            "character_id": character.name,
            "script_id": data["script"]["script_id"],
            "name": character.name,
            "aliases": None,
            "description": character.description,
            "appearance": None,
            "personality": None,
            "relationship_ids": None,
            "metadata": {PARSER_NAMESPACE: _to_data(character)},
        }
        for character in parsed.characters
    ]
    known_names = [character["name"] for character in characters]
    scenes = []
    for scene in parsed.scenes:
        element_characters = [
            name
            for element in scene.elements
            for name in (element.character, element.target_character)
            if name
        ]
        scenes.append(
            {
                "scene_id": scene.id,
                "script_id": data["script"]["script_id"],
                "name": scene.location or scene.id,
                "description": scene.description,
                "location": scene.location,
                "time_of_day": scene.time_of_day,
                "atmosphere": scene.audio_context.atmosphere,
                "character_ids": _character_ids(element_characters, known_names),
                "prop_ids": None,
                "metadata": {
                    PARSER_NAMESPACE: {
                        "weather": scene.weather,
                        "audio_context": _to_data(scene.audio_context),
                        "elements": [_to_data(element) for element in scene.elements],
                    }
                },
            }
        )
    data["characters"] = characters
    data["scenes"] = scenes
    _bump(data)
    return FilmPlan.model_validate(data)


def parsed_script_from_film_plan(plan: FilmPlan) -> ParsedScript | None:
    """从 FilmPlan 还原解析 Agent 所需的视图。"""
    data = _plan_data(plan)
    parser = data["extensions"].get(PARSER_NAMESPACE)
    if not parser:
        return None
    characters = []
    for character in data["characters"]:
        details = (character.get("metadata") or {}).get(PARSER_NAMESPACE)
        characters.append(
            details
            or {
                "name": character["name"],
                "gender": "unknown",
                "role": "unknown",
                "description": character.get("description"),
                "key_traits": [],
            }
        )
    scenes = []
    for scene in data["scenes"]:
        details = (scene.get("metadata") or {}).get(PARSER_NAMESPACE) or {}
        scenes.append(
            {
                "id": scene["scene_id"],
                "location": scene.get("location") or scene["name"],
                "description": scene.get("description"),
                "time_of_day": scene.get("time_of_day"),
                "weather": details.get("weather"),
                "audio_context": details.get("audio_context")
                or {
                    "scene_type": "outdoor",
                    "atmosphere": scene.get("atmosphere") or "neutral",
                },
                "elements": details.get("elements")
                or parser.get("scene_elements", {}).get(scene["scene_id"], []),
            }
        )
    return ParsedScript.model_validate(
        {
            "metadata": parser.get("metadata", {}),
            "title": parser.get("title") or data["script"].get("title"),
            "characters": characters,
            "scenes": scenes,
            "global_metadata": parser.get("global_metadata", {}),
            "stats": parser.get("stats", {}),
        }
    )


def upsert_shot_sequence(plan: FilmPlan, value: Any) -> FilmPlan:
    """用分镜结果更新镜头与分镜板标准实体。"""
    sequence = _model(ShotSequence, _shot_sequence_data(value))
    data = _plan_data(plan)
    segmenter = _namespace(data, SEGMENTER_NAMESPACE)
    segmenter.update(
        {
            "metadata": _to_data(sequence.metadata),
            "script_reference": _to_data(sequence.script_reference),
            "stats": _to_data(sequence.stats),
        }
    )
    data["storyboard"]["metadata"] = {SEGMENTER_NAMESPACE: _to_data(sequence.metadata)}
    total_duration = sum(shot.duration for shot in sequence.shots)
    data["storyboard"]["total_duration_seconds"] = total_duration
    known_names = _known_character_names(data)
    shots = []
    for index, shot in enumerate(sequence.shots, start=1):
        raw_type = _enum_value(shot.shot_type)
        movement = {
            "following_shot": "tracking",
            "panorama": "pan",
            "zoom": "zoom",
            "moving": "handheld",
        }.get(raw_type)
        angle = {
            "over_shoulder": "over_shoulder",
            "pov": "pov",
        }.get(raw_type)
        shots.append(
            {
                "shot_id": shot.id,
                "storyboard_id": data["storyboard"]["storyboard_id"],
                "sequence_id": "sequence_001",
                "scene_id": shot.scene_id,
                "shot_number": index,
                "duration_seconds": shot.duration,
                "shot_type": _normalize_shot_type(shot.shot_type),
                "camera": (
                    {"angle": angle, "movement": movement}
                    if angle or movement
                    else None
                ),
                "action": {
                    "subject": shot.main_character,
                    "action_description": shot.description,
                    "emotion": shot.emotion,
                    "timing": None,
                },
                "visual_description": {
                    "composition": shot.description,
                },
                "character_ids": _character_ids(shot.main_character, known_names),
                "prop_ids": None,
                "prompt_ids": [],
                "metadata": {
                    SEGMENTER_NAMESPACE: {
                        "start_time": shot.start_time,
                        "emotion": shot.emotion,
                        "description": shot.description,
                        "main_character": shot.main_character,
                        "element_ids": list(shot.element_ids),
                        "confidence": shot.confidence,
                        "is_transition": shot.is_transition,
                        "shot_type_raw": raw_type,
                    }
                },
            }
        )
    data["shots"] = shots
    _bump(data)
    return FilmPlan.model_validate(data)


def shot_sequence_from_film_plan(plan: FilmPlan) -> ShotSequence | None:
    """从 FilmPlan 还原分镜 Agent 所需的视图。"""
    data = _plan_data(plan)
    segmenter = data["extensions"].get(SEGMENTER_NAMESPACE)
    if not segmenter:
        return None
    shots = []
    for shot in data["shots"]:
        details = (shot.get("metadata") or {}).get(SEGMENTER_NAMESPACE) or {}
        shots.append(
            {
                "id": shot["shot_id"],
                "scene_id": shot["scene_id"],
                "emotion": details.get("emotion")
                or (shot.get("action") or {}).get("emotion")
                or "neutral",
                "description": details.get("description")
                or (shot.get("action") or {}).get("action_description")
                or "",
                "start_time": details.get("start_time", 0.0),
                "duration": shot["duration_seconds"],
                "shot_type": _legacy_shot_type(
                    shot["shot_type"], details.get("shot_type_raw")
                ).value,
                "main_character": details.get("main_character")
                or (shot.get("action") or {}).get("subject"),
                "element_ids": details.get("element_ids", []),
                "confidence": details.get("confidence", 0.8),
                "is_transition": details.get("is_transition", False),
            }
        )
    return ShotSequence.model_validate(
        {
            "metadata": segmenter.get("metadata", {}),
            "script_reference": segmenter.get("script_reference", {}),
            "shots": shots,
            "stats": segmenter.get("stats", {}),
        }
    )


def upsert_fragment_sequence(plan: FilmPlan, value: Any) -> FilmPlan:
    """用切片结果更新 Fragment 标准实体。"""
    sequence = _model(FragmentSequence, value)
    data = _plan_data(plan)
    splitter = _namespace(data, SPLITTER_NAMESPACE)
    splitter.update(
        {
            "metadata": _to_data(sequence.metadata),
            "source_info": _to_data(sequence.source_info),
            "stats": _to_data(sequence.stats),
            "fragment_details": {},
        }
    )
    shots = {shot["shot_id"]: shot for shot in data["shots"]}
    known_names = _known_character_names(data)
    groups = Counter(fragment.shot_id for fragment in sequence.fragments)
    segment_counts: Counter[str] = Counter()
    origin = datetime.fromisoformat(data["timeline_origin"].replace("Z", "+00:00"))
    fragments = []
    details_by_id = splitter["fragment_details"]
    for fragment in sequence.fragments:
        source = shots.get(fragment.shot_id, {})
        segment_counts[fragment.shot_id] += 1
        notes = _to_data(fragment.continuity_notes or {})
        raw_main_character = notes.get("main_character") or (
            ((source.get("metadata") or {}).get(SEGMENTER_NAMESPACE) or {}).get(
                "main_character"
            )
        )
        main_character = _resolve_character_id(raw_main_character, known_names)
        raw_type = _enum_value(fragment.shot_type or source.get("shot_type"))
        start_seconds = float(fragment.start_time)
        metadata = _to_data(fragment.metadata or {})
        segment_index = int(
            metadata.get("segment_index") or segment_counts[fragment.shot_id]
        )
        total_segments = int(metadata.get("total_segments") or groups[fragment.shot_id])
        fragments.append(
            {
                "schema": "penshot.fragment",
                "schema_version": "1.0",
                "fragment_id": fragment.id,
                "shot_id": fragment.shot_id,
                "scene_id": fragment.scene_id or source.get("scene_id") or "scene_001",
                "start_time": (origin + timedelta(seconds=start_seconds)).isoformat(),
                "start_seconds": start_seconds,
                "duration_seconds": fragment.duration,
                "description": fragment.description or "视频片段",
                "shot_type": _normalize_shot_type(raw_type),
                "main_character": main_character,
                "source_shot_id": fragment.shot_id,
                "segment_index": segment_index,
                "total_segments": total_segments,
                "provenance": {
                    "producer": "penshot-video-splitter",
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "source_shot_revision": int(data["revision"]),
                },
            }
        )
        details_by_id[fragment.id] = {
            "element_ids": list(fragment.element_ids),
            "continuity_notes": notes,
            "requires_special_attention": fragment.requires_special_attention,
            "metadata": metadata,
            "shot_type_raw": raw_type,
        }
    data["fragments"] = fragments
    _bump(data)
    return FilmPlan.model_validate(data)


def fragment_sequence_from_film_plan(plan: FilmPlan) -> FragmentSequence | None:
    """从 FilmPlan 还原切片 Agent 所需的视图。"""
    data = _plan_data(plan)
    splitter = data["extensions"].get(SPLITTER_NAMESPACE)
    if not splitter:
        return None
    details_by_id = splitter.get("fragment_details", {})
    fragments = [
        {
            "id": fragment["fragment_id"],
            "shot_id": fragment["shot_id"],
            "scene_id": fragment["scene_id"],
            "element_ids": details_by_id.get(fragment["fragment_id"], {}).get(
                "element_ids", []
            ),
            "start_time": fragment["start_seconds"],
            "duration": fragment["duration_seconds"],
            "description": fragment["description"],
            "shot_type": _legacy_shot_type(
                fragment["shot_type"],
                details_by_id.get(fragment["fragment_id"], {}).get("shot_type_raw"),
            ).value,
            "continuity_notes": details_by_id.get(fragment["fragment_id"], {}).get(
                "continuity_notes", {}
            ),
            "requires_special_attention": details_by_id.get(
                fragment["fragment_id"], {}
            ).get("requires_special_attention", False),
            "metadata": details_by_id.get(fragment["fragment_id"], {}).get(
                "metadata", {}
            ),
        }
        for fragment in data["fragments"]
    ]
    return FragmentSequence.model_validate(
        {
            "metadata": splitter.get("metadata", {}),
            "source_info": splitter.get("source_info", {}),
            "fragments": fragments,
            "stats": splitter.get("stats", {}),
        }
    )


def _prompt_parameters(prompt: AIVideoPrompt) -> dict[str, Any]:
    return {
        "duration": prompt.duration,
        "seed": prompt.seed,
        "model": prompt.model,
        "style": prompt.style,
        "main_character": prompt.main_character,
        "requires_special_attention": prompt.requires_special_attention,
        "audio": _to_data(prompt.audio),
        "camera": _to_data(prompt.camera),
    }


def _audio_track(
    prompt: AIVideoPrompt,
    fragment_by_id: Mapping[str, dict[str, Any]],
) -> Track | None:
    if prompt.audio is None:
        return None
    fragment = fragment_by_id.get(prompt.fragment_id, {})
    track_type = "DIALOGUE" if prompt.audio.is_speech_model() else "AMBIENCE"
    return Track.model_validate(
        {
            "track_id": f"audio_{prompt.fragment_id}",
            "track_type": track_type,
            "start_seconds": fragment.get("start_seconds", 0.0),
            "duration_seconds": max(
                prompt.audio.duration_seconds,
                float(fragment.get("duration_seconds", 0.0)),
            ),
            "description": prompt.audio.prompt,
            "asset_id": None,
        }
    )


def _route_data(instructions: AIVideoInstructions) -> list[dict[str, Any]]:
    route_plan = instructions.route_plan or {}
    decisions = route_plan.get("decisions") or []
    if decisions:
        return [
            {
                "target_type": "FRAGMENT",
                "target_id": decision.get("fragment_id"),
                "provider": decision.get("provider") or "penshot",
                "model": decision.get("target_model") or "runway_gen2",
                "parameters": _to_data(decision),
            }
            for decision in decisions
            if decision.get("fragment_id")
        ]
    return [
        {
            "target_type": "FRAGMENT",
            "target_id": prompt.fragment_id,
            "provider": str(prompt.model).split("_", 1)[0] or "penshot",
            "model": prompt.model,
            "parameters": _prompt_parameters(prompt),
        }
        for prompt in instructions.fragments
    ]


def upsert_instructions(plan: FilmPlan, value: Any) -> FilmPlan:
    """用提示词指令更新 Prompt、音频与路由标准实体。"""
    instructions = _model(AIVideoInstructions, value)
    data = _plan_data(plan)
    converter = _namespace(data, PROMPT_NAMESPACE)
    converter.update(
        {
            "schema_version": instructions.schema_version,
            "metadata": _to_data(instructions.metadata),
            "project_info": _to_data(instructions.project_info),
            "global_settings": _to_data(instructions.global_settings),
            "execution_suggestions": list(instructions.execution_suggestions),
            "route_plan": _to_data(instructions.route_plan),
            "asset_plan": _to_data(instructions.asset_plan),
            "asset_manifest": _to_data(instructions.asset_manifest),
        }
    )
    fragment_by_id = {
        fragment["fragment_id"]: fragment for fragment in data["fragments"]
    }
    prompts = [
        {
            "prompt_id": f"prompt_{prompt.fragment_id}",
            "target_type": "video",
            "target_id": prompt.fragment_id,
            "content": prompt.prompt,
            "prompt_type": "video",
            "language": (prompt.audio.dialogue_language if prompt.audio else None),
            "negative_prompt": prompt.negative_prompt,
            "parameters": _prompt_parameters(prompt),
            "metadata": {PROMPT_NAMESPACE: {"fragment_id": prompt.fragment_id}},
        }
        for prompt in instructions.fragments
    ]
    data["prompts"] = prompts
    prompt_ids_by_target = {
        prompt["target_id"]: prompt["prompt_id"] for prompt in prompts
    }
    for shot in data["shots"]:
        shot["prompt_ids"] = [
            prompt_ids_by_target[fragment["fragment_id"]]
            for fragment in data["fragments"]
            if fragment["shot_id"] == shot["shot_id"]
            and fragment["fragment_id"] in prompt_ids_by_target
        ]
    tracks = [
        track
        for prompt in instructions.fragments
        if (track := _audio_track(prompt, fragment_by_id)) is not None
    ]
    data["audio_plan"] = {
        "total_duration_seconds": max(
            (track.start_seconds + track.duration_seconds for track in tracks),
            default=0.0,
        ),
        "tracks": [_to_data(track) for track in tracks],
    }
    data["model_route_plan"] = {"routes": _route_data(instructions)}
    _bump(data)
    return FilmPlan.model_validate(data)


def instructions_from_film_plan(plan: FilmPlan) -> AIVideoInstructions | None:
    """从 FilmPlan 还原提示词 Agent 所需的视图。"""
    data = _plan_data(plan)
    converter = data["extensions"].get(PROMPT_NAMESPACE)
    if not converter:
        return None
    fragments = []
    for prompt in data["prompts"]:
        if prompt["target_type"] != "video":
            continue
        parameters = prompt.get("parameters") or {}
        audio = parameters.get("audio")
        camera = parameters.get("camera")
        fragments.append(
            {
                "fragment_id": prompt["target_id"],
                "prompt": prompt["content"],
                "negative_prompt": prompt.get("negative_prompt")
                or "blurry, distorted, low quality, cartoonish, bad anatomy",
                "main_character": parameters.get("main_character"),
                "duration": parameters.get("duration", 0.5),
                "seed": parameters.get("seed"),
                "model": parameters.get("model", "runway_gen2"),
                "style": parameters.get("style"),
                "requires_special_attention": parameters.get(
                    "requires_special_attention", False
                ),
                "audio": AIAudioPrompt.model_validate(audio) if audio else None,
                "camera": CameraControl.model_validate(camera) if camera else None,
            }
        )
    return AIVideoInstructions.model_validate(
        {
            "schema_version": converter.get("schema_version", "1.0"),
            "metadata": converter.get("metadata", {}),
            "project_info": converter.get("project_info", {}),
            "fragments": fragments,
            "global_settings": converter.get("global_settings", {}),
            "execution_suggestions": converter.get("execution_suggestions", []),
            "route_plan": converter.get("route_plan"),
            "asset_plan": converter.get("asset_plan"),
            "asset_manifest": converter.get("asset_manifest"),
        }
    )


def _finding_code(value: Any) -> str:
    code = re.sub(r"[^A-Za-z0-9_]+", "_", str(value or "OTHER")).upper()
    code = re.sub(r"_+", "_", code).strip("_") or "OTHER"
    if code[0].isdigit():
        code = f"ISSUE_{code}"
    return code[:64]


def _finding_severity(value: Any) -> str:
    severity = _enum_value(value).lower()
    if severity in {"critical", "major", "error"}:
        return "ERROR"
    if severity == "info":
        return "INFO"
    return "WARNING"


def _quality_verdict(status: Any) -> str:
    value = _enum_value(status).lower()
    if value in {"passed", "minor_issues"}:
        return "PASS" if value == "passed" else "WARN"
    if value in {"failed", "critical_issues"}:
        return "FAIL"
    return "WARN"


def upsert_quality_report(plan: FilmPlan, value: Any) -> FilmPlan:
    """用审计结果更新 QualityReport 标准实体。"""
    report = _model(QualityAuditReport, value)
    data = _plan_data(plan)
    quality = _namespace(data, QUALITY_NAMESPACE)
    quality.update(_to_data(report))
    generated_at = _parse_datetime(
        report.metadata.get("audited_at"), datetime.now(timezone.utc)
    )
    findings = [
        {
            "code": _finding_code(violation.issue_code or violation.issue_type),
            "severity": _finding_severity(violation.severity),
            "message": violation.description
            or violation.issue_desc
            or violation.issue_code
            or "质量问题",
        }
        for violation in report.violations
    ]
    data["quality_report"] = {
        "report_id": f"quality_{data['script']['script_id']}",
        "script_id": data["script"]["script_id"],
        "generated_at": generated_at.isoformat(),
        "overall_score": report.score,
        "verdict": _quality_verdict(report.status),
        "dimensions": {},
        "findings": findings,
    }
    if report.status in {AuditStatus.FAILED, AuditStatus.CRITICAL_ISSUES}:
        data["status"] = "NEEDS_MANUAL"
    elif report.status in {AuditStatus.PASSED, AuditStatus.MINOR_ISSUES}:
        data["status"] = "READY"
    _bump(data)
    return FilmPlan.model_validate(data)


def quality_report_from_film_plan(plan: FilmPlan) -> QualityAuditReport | None:
    """从 FilmPlan 还原审计 Agent 所需的视图。"""
    data = _plan_data(plan)
    quality = data["extensions"].get(QUALITY_NAMESPACE)
    if not quality:
        return None
    payload = copy.deepcopy(quality)
    payload["score"] = data["quality_report"]["overall_score"]
    return _model(QualityAuditReport, payload)


def film_plan_from_legacy_domain(
    domain: Mapping[str, Any],
    script_id: str,
    raw_script: str,
    task_id: str | None = None,
) -> FilmPlan:
    """把旧 checkpoint 的领域字段迁移为 FilmPlan。"""
    plan = create_film_plan(script_id, raw_script, task_id)
    updates = (
        ("parsed_script", upsert_parsed_script),
        ("shot_sequence", upsert_shot_sequence),
        ("fragment_sequence", upsert_fragment_sequence),
        ("instructions", upsert_instructions),
        ("audit_report", upsert_quality_report),
    )
    for field, update in updates:
        value = domain.get(field)
        if value is not None:
            plan = update(plan, value)
    return rebind_film_plan(plan, script_id, raw_script, task_id)


def snapshot_agent_view(value: Any) -> Any:
    """创建 Agent 视图快照，用于检测直接修改。"""
    return _to_data(value)
