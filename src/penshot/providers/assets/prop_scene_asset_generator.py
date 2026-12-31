"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: prop_scene_asset_generator.py
@Description: 关键道具与场景锚点静帧提示词生成
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/05
"""

import re
from collections.abc import Sequence
from typing import Any

from penshot.core.domain.appearance_anchors import (
    truncate_at_clause_boundary,
)
from penshot.core.domain.consistency_contract import (
    GlobalConsistencyContract,
)
from penshot.core.domain.style_anchors import (
    GENRE_DIMENSIONS,
    build_style_text,
)
from penshot.providers.assets.asset_models import (
    AssetSpec,
    AssetType,
    AssetUsage,
)

PROP_NEGATIVE_PROMPT = "duplicate object, distorted shape, text, watermark, low quality"
SCENE_NEGATIVE_PROMPT = "people, characters, text, watermark, low quality, distorted"

PROP_MAX_PROMPT_LENGTH = 320
SCENE_MAX_PROMPT_LENGTH = 400

# 穿戴状态子句：道具静帧只描述物件本身，不能把“裹在林然身上”这类
# 人物穿戴状态写进道具提示词（穿戴属于角色/场景表现，不属于道具）。
_WEARING_STATE_RE = re.compile(
    r"(?:裹|穿|戴|披|挂|系|搭|套)(?:在|于|着)[^，,。；;]{0,12}"
    r"(?:身上|肩上|肩头|手臂|手腕|颈间|脖子上|头上|手里|手中|怀里)"
    r"|\b(?:worn|wrapped|draped|held|carried)\s+(?:by|around|over|on)\b[^,;]*",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _strip_wearing_state(text: str) -> str:
    """剔除道具描述中的穿戴状态子句，保留道具本体描述"""
    value = str(text or "").strip()
    if not value:
        return ""
    separator = "，" if _CJK_RE.search(value) else ", "
    clauses = [
        clause.strip() for clause in re.split(r"[，,；;。]", value) if clause.strip()
    ]
    kept = [clause for clause in clauses if not _WEARING_STATE_RE.search(clause)]
    return separator.join(kept) if kept else value


def _joined_length(parts: Sequence[str]) -> int:
    """计算以 ", " 拼接后的长度"""
    return len(", ".join(parts))


def _style_parts(contract: Any) -> list[str]:
    """资产风格取六维渲染结果，剔除裸题材标签（FR-054、AC-053）

    道具/场景提示词不得把 ``romance`` 这类题材键直接当画面风格；其余
    维度（打光/色板/氛围/构图/调色）与片段风格同源。
    """
    if contract is None:
        return []
    anchor = getattr(contract, "style_anchor", None) or {}
    raw_genre = str(anchor.get("genre") or "").strip().lower()
    parts: list[str] = []
    for part in build_style_text(anchor).split(","):
        value = part.strip()
        if not value:
            continue
        if value.lower() in GENRE_DIMENSIONS or value.lower() == raw_genre:
            continue
        parts.append(value)
    return parts


def _dedupe_values(values: Sequence[str]) -> list[str]:
    """按出现顺序去重，包含关系视为同一段描述（FR-052）"""
    result: list[str] = []
    for value in values:
        folded = str(value or "").strip()
        if not folded:
            continue
        lowered = folded.lower()
        if any(
            lowered in existing.lower() or existing.lower() in lowered
            for existing in result
        ):
            continue
        result.append(folded)
    return result


def _compose_prompt(
    head: str,
    values: Sequence[str],
    tail: Sequence[str],
    style: Sequence[str],
    max_length: int,
) -> str:
    """按序拼装；超限时在子句边界裁剪，不切半截词（FR-052/FR-055）"""
    parts: list[str] = [head]
    for value in _dedupe_values(values):
        if _joined_length(parts + [value, *tail]) <= max_length:
            parts.append(value)
            continue
        room = (
            max_length
            - _joined_length(parts)
            - len(", ")
            - _joined_length(tail)
            - len(", ")
        )
        truncated = truncate_at_clause_boundary(value, room) if room > 0 else ""
        if (
            truncated
            and len(truncated) < len(value)
            and _joined_length(parts + [truncated, *tail]) <= max_length
        ):
            parts.append(truncated)
        break

    parts = _dedupe_values(parts + list(tail))
    for part in _dedupe_values(style):
        if any(
            part.lower() in existing.lower() or existing.lower() in part.lower()
            for existing in parts
        ):
            continue
        if _joined_length(parts + [part]) <= max_length:
            parts.append(part)
    return ", ".join(parts)


def build_prop_specs(
    parsed_script: Any, contract: GlobalConsistencyContract
) -> list[AssetSpec]:
    """为全局关键道具构建静帧资产规格"""
    metadata = getattr(parsed_script, "global_metadata", None)
    props = getattr(metadata, "key_props", None) or []
    style = _style_parts(contract)

    specs: list[AssetSpec] = []
    for index, prop in enumerate(props, start=1):
        name = str(getattr(prop, "name", "") or "").strip()
        if not name:
            continue
        description = _strip_wearing_state(
            str(getattr(prop, "description", "") or "").strip()
        )
        color = str(getattr(prop, "color", "") or "").strip()
        # 颜色已写在描述里时不再重复拼接（FR-052）
        values = [description]
        if color and color.lower() not in description.lower():
            values.append(f"color: {color}")
        specs.append(
            AssetSpec(
                asset_id=f"prop_{index:03d}",
                asset_type=AssetType.PROP,
                owner_name=name,
                image_prompt=_compose_prompt(
                    f"product still of {name}",
                    values,
                    ["isolated on a neutral background, sharp focus, high detail"],
                    style,
                    PROP_MAX_PROMPT_LENGTH,
                ),
                negative_prompt=PROP_NEGATIVE_PROMPT,
                usage=AssetUsage(),
                metadata={"importance": getattr(prop, "importance", "high")},
            )
        )
    return specs


def _scene_group_key(location: str, time_of_day: Any) -> tuple[str, str]:
    """场景资产分组键：同地点不同时段（下午/傍晚）必须拆成不同锚点。"""
    time_value = str(time_of_day or "").strip().lower()
    return location, time_value


def build_scene_specs(
    parsed_script: Any, contract: GlobalConsistencyContract
) -> list[AssetSpec]:
    """为每个唯一 (地点, 时段) 构建场景锚点静帧规格"""
    locations: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    for scene in getattr(parsed_script, "scenes", None) or []:
        location = str(getattr(scene, "location", "") or "").strip()
        if not location:
            continue
        time_of_day = str(getattr(scene, "time_of_day", "") or "").strip()
        key = _scene_group_key(location, time_of_day)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        locations.append(
            {
                "location": location,
                "time_of_day": time_of_day,
                "weather": getattr(scene, "weather", None),
                "description": getattr(scene, "description", None),
            }
        )

    # 场景由契约补充（解析结果缺失时仍能产出锚点）
    if not locations and contract is not None:
        for scene_contract in getattr(contract, "scenes", {}).values():
            location = str(getattr(scene_contract, "location", "") or "").strip()
            if not location:
                continue
            time_of_day = str(getattr(scene_contract, "time_of_day", "") or "").strip()
            key = _scene_group_key(location, time_of_day)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            locations.append(
                {
                    "location": location,
                    "time_of_day": time_of_day,
                    "weather": getattr(scene_contract, "weather", None),
                    "description": None,
                }
            )

    visual_cues_map: dict[str, list[str]] = {}
    metadata = getattr(parsed_script, "global_metadata", None)
    for location_item in getattr(metadata, "key_locations", None) or []:
        name = str(getattr(location_item, "name", "") or "").strip()
        if name:
            visual_cues_map[name] = [
                str(cue).strip()
                for cue in (getattr(location_item, "visual_cues", None) or [])
                if str(cue).strip()
            ]

    style = _style_parts(contract)
    specs: list[AssetSpec] = []
    for index, item in enumerate(locations, start=1):
        values: list[str] = []
        if item.get("time_of_day"):
            values.append(f"{item['time_of_day']} lighting")
        if item.get("weather"):
            values.append(str(item["weather"]))
        if item.get("description"):
            values.append(str(item["description"]))
        values.extend(visual_cues_map.get(item["location"]) or [])
        specs.append(
            AssetSpec(
                asset_id=f"scene_{index:03d}",
                asset_type=AssetType.SCENE,
                owner_name=item["location"],
                image_prompt=_compose_prompt(
                    f"establishing shot still of {item['location']}",
                    values,
                    ["cinematic composition, no people, high detail"],
                    style,
                    SCENE_MAX_PROMPT_LENGTH,
                ),
                negative_prompt=SCENE_NEGATIVE_PROMPT,
                usage=AssetUsage(scenes=[item["location"]]),
                metadata={
                    "role": "environment_anchor",
                    "location": item["location"],
                    "time_of_day": item.get("time_of_day") or "",
                },
            )
        )
    return specs
