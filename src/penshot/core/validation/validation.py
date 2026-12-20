"""FilmPlan 与 Fragment 的结构和生产语义校验。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, cast

from penshot.core.contracts.shared.registry import (
    CHARACTER_SCHEMA,
    FILM_PLAN_SCHEMA,
    FRAGMENT_SCHEMA,
    PROMPT_SCHEMA,
    SCENE_SCHEMA,
    SCRIPT_SCHEMA,
    SHOT_SCHEMA,
    STORYBOARD_SCHEMA,
    validator_for,
)
from penshot.core.domain.pro_context import validate_pro_extension


class ContractValidationError(ValueError):
    """共享契约校验失败。"""

    def __init__(self, errors: list[str]) -> None:
        """保存全部错误并生成可诊断信息。"""
        self.errors = tuple(errors)
        super().__init__("；".join(errors))


def _as_mapping(value: Any) -> Mapping[str, Any]:
    """把 Pydantic 模型或字典统一为映射。"""
    if isinstance(value, Mapping):
        return value
    return cast(
        Mapping[str, Any],
        value.model_dump(mode="json", by_alias=True, exclude_unset=True),
    )


def _mapped_schema_errors(
    instance: Mapping[str, Any],
    schema_path: str,
) -> list[str]:
    """对已映射的字典执行 JSON Schema 校验并格式化为稳定错误列表。"""
    errors = validator_for(schema_path).iter_errors(instance)
    return sorted(
        f"{'/'.join(map(str, error.absolute_path))}: {error.message}"
        for error in errors
    )


def _schema_errors(
    value: Any,
    schema_path: str,
) -> list[str]:
    """执行 JSON Schema 校验并格式化为稳定错误列表。"""
    return _mapped_schema_errors(_as_mapping(value), schema_path)


def validate_contract(value: Any, schema_path: str) -> list[str]:
    """按共享契约 Schema 校验任意契约对象的结构。"""
    return _schema_errors(value, schema_path)


def require_valid_contract(value: Any, schema_path: str) -> None:
    """要求任意契约对象通过指定 Schema 的结构校验。"""
    errors = validate_contract(value, schema_path)
    if errors:
        raise ContractValidationError(errors)


def validate_script(script: Any) -> list[str]:
    """校验剧本结构。"""
    return _schema_errors(script, SCRIPT_SCHEMA)


def validate_storyboard(storyboard: Any) -> list[str]:
    """校验分镜板结构。"""
    return _schema_errors(storyboard, STORYBOARD_SCHEMA)


def validate_character(character: Any) -> list[str]:
    """校验角色结构。"""
    return _schema_errors(character, CHARACTER_SCHEMA)


def validate_scene(scene: Any) -> list[str]:
    """校验场景结构。"""
    return _schema_errors(scene, SCENE_SCHEMA)


def validate_shot(shot: Any) -> list[str]:
    """校验镜头结构。"""
    return _schema_errors(shot, SHOT_SCHEMA)


def validate_prompt(prompt: Any) -> list[str]:
    """校验提示词结构。"""
    return _schema_errors(prompt, PROMPT_SCHEMA)


def validate_fragment(fragment: Any) -> list[str]:
    """校验片段结构及源镜头切分边界。"""
    value = _as_mapping(fragment)
    errors = _mapped_schema_errors(value, FRAGMENT_SCHEMA)
    if errors:
        return errors
    if value["segment_index"] > value["total_segments"]:
        return ["segment_index: 必须小于等于 total_segments"]
    return []


def validate_film_plan(plan: Any) -> list[str]:
    """校验影片计划结构、聚合引用、时间轴语义与 Pro 扩展字段。"""
    value = _as_mapping(plan)
    errors = _mapped_schema_errors(value, FILM_PLAN_SCHEMA)
    if errors:
        return errors
    errors = _production_semantics(value)
    if errors:
        return errors
    extensions = value.get("extensions")
    return validate_pro_extension(
        extensions if isinstance(extensions, Mapping) else None
    )


def require_valid_film_plan(plan: Any) -> None:
    """要求影片计划通过全部共享契约检查。"""
    errors = validate_film_plan(plan)
    if errors:
        raise ContractValidationError(errors)


def _unique_ids(
    items: list[dict[str, Any]],
    key: str,
    path: str,
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    """索引实体并报告重复稳定标识。"""
    indexed: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(items):
        identifier = item[key]
        if identifier in indexed:
            errors.append(f"{path}/{index}/{key}: 重复标识 {identifier}")
        indexed[identifier] = item
    return indexed


def _production_semantics(plan: Mapping[str, Any]) -> list[str]:
    """校验共享契约要求的跨实体引用和时间连续性。"""
    errors: list[str] = []
    script_id = plan["script"]["script_id"]
    characters = _unique_ids(plan["characters"], "character_id", "characters", errors)
    scenes = _unique_ids(plan["scenes"], "scene_id", "scenes", errors)
    shots = _unique_ids(plan["shots"], "shot_id", "shots", errors)
    fragments = _unique_ids(plan["fragments"], "fragment_id", "fragments", errors)
    assets = _unique_ids(plan["assets"], "resource_id", "assets", errors)
    prompts = {prompt["prompt_id"]: prompt for prompt in plan["prompts"]}
    storyboard = plan["storyboard"]

    if storyboard["script_id"] != script_id:
        errors.append("storyboard/script_id: 必须与 script.script_id 一致")
    for path in ("characters", "scenes"):
        errors.extend(
            f"{path}/{index}/script_id: 必须与 script.script_id 一致"
            for index, item in enumerate(plan[path])
            if item["script_id"] != script_id
        )

    for index, shot in enumerate(plan["shots"]):
        if shot["storyboard_id"] != storyboard["storyboard_id"]:
            errors.append(f"shots/{index}/storyboard_id: 必须与分镜板一致")
        if shot["scene_id"] not in scenes:
            errors.append(f"shots/{index}/scene_id: 场景引用不存在")
        if shot["sequence_id"] not in storyboard["sequence_ids"]:
            errors.append(f"shots/{index}/sequence_id: 未在分镜板序列中登记")
        errors.extend(
            f"shots/{index}/character_ids: 角色引用不存在 {character_id}"
            for character_id in shot.get("character_ids", [])
            if character_id not in characters
        )
        errors.extend(
            f"shots/{index}/prompt_ids: 提示词引用不存在 {prompt_id}"
            for prompt_id in shot.get("prompt_ids", [])
            if prompt_id not in prompts
        )

    origin = datetime.fromisoformat(plan["timeline_origin"].replace("Z", "+00:00"))
    fragments_by_shot: dict[str, list[dict[str, Any]]] = {}
    for index, fragment in enumerate(plan["fragments"]):
        source = shots.get(fragment["source_shot_id"])
        if source is None:
            errors.append(f"fragments/{index}/source_shot_id: 源镜头引用不存在")
        elif source["scene_id"] != fragment["scene_id"]:
            errors.append(f"fragments/{index}/scene_id: 必须与源镜头场景一致")
        character_id = fragment["main_character"]
        if character_id is not None and character_id not in characters:
            errors.append(f"fragments/{index}/main_character: 角色引用不存在")
        expected = origin + timedelta(seconds=fragment["start_seconds"])
        actual = datetime.fromisoformat(fragment["start_time"].replace("Z", "+00:00"))
        if actual != expected:
            errors.append(f"fragments/{index}/start_time: 必须等于时间轴原点加偏移")
        fragments_by_shot.setdefault(fragment["source_shot_id"], []).append(fragment)

    for source_id, group in fragments_by_shot.items():
        if source_id not in shots:
            continue
        ordered = sorted(group, key=lambda item: item["segment_index"])
        indexes = [item["segment_index"] for item in ordered]
        if indexes != list(range(1, len(ordered) + 1)):
            errors.append(
                f"fragments/source_shot_id={source_id}: 片段序号必须从 1 连续递增"
            )
        if any(item["total_segments"] != len(ordered) for item in ordered):
            errors.append(
                f"fragments/source_shot_id={source_id}: "
                "total_segments 必须等于实际片段数"
            )

    cursor = 0.0
    for fragment in sorted(plan["fragments"], key=lambda item: item["start_seconds"]):
        if not math.isclose(fragment["start_seconds"], cursor, abs_tol=1e-9):
            errors.append(
                f"fragments/{fragment['fragment_id']}/start_seconds: "
                "片段必须按 FilmPlan 时间轴连续排列"
            )
        cursor += fragment["duration_seconds"]

    errors.extend(
        f"prompts/{index}/target_id: 视频提示词目标片段不存在"
        for index, prompt in enumerate(plan["prompts"])
        if prompt["target_type"] == "video" and prompt["target_id"] not in fragments
    )
    errors.extend(
        f"style_profile/reference_asset_ids: 资源引用不存在 {asset_id}"
        for asset_id in plan["style_profile"]["reference_asset_ids"]
        if asset_id not in assets
    )
    errors.extend(
        f"story_analysis/character_arcs: 角色引用不存在 {arc['character_id']}"
        for arc in plan["story_analysis"]["character_arcs"]
        if arc["character_id"] not in characters
    )
    if plan["quality_report"]["script_id"] != script_id:
        errors.append("quality_report/script_id: 必须与 script.script_id 一致")
    return errors
