"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: character_sheet_generator.py
@Description: 角色三视图资产提示词生成（正/侧/背）
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/05
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from penshot.core.constants.appearance import (
    COLOR_KEYWORDS,
    GARMENT_NOUNS,
    GENERIC_OUTFIT_KEYWORDS,
    MATERIAL_KEYWORDS,
)
from penshot.core.constants.character import VOICE_ONLY_CHARACTER_KEYWORDS
from penshot.core.domain.appearance_anchors import (
    APPEARANCE_FIELDS,
    contains_keyword,
    extract_appearance_anchors,
    extract_temporary_wear,
    is_carried_item_clause,
    is_temporary_wear_clause,
    truncate_at_clause_boundary,
)
from penshot.core.domain.character_names import is_non_entity_character
from penshot.core.domain.consistency_contract import (
    GlobalConsistencyContract,
)
from penshot.logger import debug
from penshot.providers.assets.asset_models import (
    AssetConsistency,
    AssetPlanDocument,
    AssetSpec,
    AssetStatus,
    AssetType,
    AssetUsage,
)

# 角色三视图统一视角：正/侧/背
CHARACTER_SHEET_VIEWS: list[str] = ["front", "side", "back"]

# 三视图只做身份参考：中性棚拍光与中性背景，禁止拼接剧情氛围打光（FR-053）
CHARACTER_SHEET_BASE_PARTS: Sequence[str] = (
    "front view, side view and back view",
    "full body",
    "neutral grey background",
    "soft even studio lighting",
    "consistent facial identity and outfit",
)

CHARACTER_SHEET_TAIL = "highly detailed character design"

CHARACTER_SHEET_MAX_PROMPT_LENGTH = 400

CHARACTER_NEGATIVE_PROMPT = (
    "multiple characters, duplicate faces, extra limbs, deformed hands, "
    "inconsistent outfit, different identity, text, watermark, low quality"
)

# 服装歧义标记：A 或 B / 可能 A（0.4.5 服装完整性）
_ALTERNATIVE_SPLIT_RE = re.compile(r"(?:或者|或是|或|\beither\b|\bor\b)", re.IGNORECASE)
_UNCERTAINTY_RE = re.compile(
    r"(?:可能(?:是)?|也许(?:是)?|待定|之类(?:的)?|\bmaybe\b|\bpossibly\b|"
    r"\bperhaps\b|\bunclear\b)",
    re.IGNORECASE,
)
_CLAUSE_TOKEN_RE = re.compile(r"([，,；;。])")


def _choose_alternative(segments: Sequence[str], style: str) -> tuple[str, str]:
    """按 style > 服装名词唯一命中 > 阅读顺序选择备选"""
    style_text = str(style or "").strip().lower()
    if style_text:
        style_hits = [
            segment
            for segment in segments
            if style_text in segment.lower() or segment.lower() in style_text
        ]
        if len(style_hits) == 1:
            return style_hits[0], "style_match"

    garment_hits = [
        segment for segment in segments if contains_keyword(segment, GARMENT_NOUNS)
    ]
    if len(garment_hits) == 1:
        return garment_hits[0], "garment_match"
    return segments[0], "first_alternative"


def _has_garment(text: str) -> bool:
    """服装文本是否包含明确服装名词"""
    return contains_keyword(str(text or ""), GARMENT_NOUNS)


def _missing_outfit_fields(text: str) -> list[str]:
    """服装描述缺失的要素（类型 / 颜色 / 材质），按固定顺序返回

    0.4.5 把“信息不足”纳入人工复核：只有服装名词但没有颜色或材质时，
    三视图会退化成“高中校服”这类无法约束外观的短标签。
    """
    value = str(text or "")
    if _is_wardrobe_prop_text(value):
        # 临时披盖物/携带物不是服装，按“未提供服装信息”处理
        value = ""
    missing: list[str] = []
    if not contains_keyword(value, GARMENT_NOUNS):
        missing.append("类型")
    if not contains_keyword(value, COLOR_KEYWORDS):
        missing.append("颜色")
    if not contains_keyword(value, MATERIAL_KEYWORDS):
        missing.append("材质")
    return missing


def _missing_reason(fields: Sequence[str]) -> str:
    """把缺失要素拼成可读原因；三种全缺时用顿号分隔"""
    if fields == ["类型"]:
        return "缺少明确服装类型"
    if len(fields) == 1:
        return f"服装描述缺少{fields[0]}"
    if len(fields) == 2:
        return f"服装描述缺少{fields[0]}和{fields[1]}"
    return f"服装描述缺少{'、'.join(fields[:-1])}和{fields[-1]}"


def _has_outfit_content(text: str) -> bool:
    """文本是否确实在描述人物穿着（具体款式或泛化衣物词）

    只有材质/颜色的碎片（如“羊毛”）不算服装描述，不能用来回填。
    """
    value = str(text or "")
    return contains_keyword(value, GARMENT_NOUNS) or contains_keyword(
        value, GENERIC_OUTFIT_KEYWORDS
    )


def _is_wardrobe_prop_text(text: str) -> bool:
    """文本是否只是临时披盖物或携带物（不是人物服装）"""
    value = str(text or "").strip()
    if not value:
        return False
    return is_temporary_wear_clause(value) or is_carried_item_clause(value)


def _character_text(character: Any) -> str:
    """汇总角色可用于判定的文本（描述、定位与关键特征）"""
    parts = [
        str(getattr(character, "description", "") or ""),
        str(getattr(character, "role", "") or ""),
        *[str(item) for item in (getattr(character, "key_traits", None) or [])],
    ]
    return " ".join(part for part in parts if part.strip())


def is_voice_only_character(character: Any) -> bool:
    """判断是否为纯声音角色（只闻其声、未出镜）

    纯声音角色只需要对白与音色信息，不生成三视图等视觉资产；否则会产出
    没有画面依据的“男性声音角色”参考图，并为其制造无意义的资产引用。
    """
    return contains_keyword(_character_text(character), VOICE_ONLY_CHARACTER_KEYWORDS)


# 从片段提示词截取服装短语时，去掉后续动作/状态子句（避免把“额头有汗”拼进服装）
_TRAILING_ACTION_RE = re.compile(
    r"\s+(?:with|holding|smiling|looking|turning|standing|sitting|running|"
    r"walking|grabbing|waving|leaning|reaching|glancing|wearing)\b.*$",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]+")
_PERSON_OUTFIT_PREFIX_RE = re.compile(
    r"^(?:[A-Z][A-Za-z'’-]*(?:\s+[A-Z][A-Za-z'’-]*){0,2}\s+)?"
    r"(?:wearing|dressed\s+in|clad\s+in|in|穿着|身穿|身着|着)\s*",
    re.IGNORECASE,
)

# 片段提示词的角色服装标注：同一片段可能同时描述多个角色，正文服装子句
# 无法区分归属，标注是唯一可信的角色级来源
_CHARACTER_CLOTHING_RE = re.compile(
    r"\[\s*character\s+consistency\s*:\s*([^,\]]+?)\s*,\s*clothing\s*:\s*([^\]]+?)\s*\]",
    re.IGNORECASE,
)


def _strip_person_prefix(clause: str, character_name: str = "") -> str:
    """去掉“张晨穿着 / Zhang Chen wearing”等主语前缀，只保留服装短语"""
    text = str(clause or "").strip()
    name = str(character_name or "").strip()
    if name and text.startswith(name):
        text = text[len(name) :].lstrip(" ，,的着")
    return _PERSON_OUTFIT_PREFIX_RE.sub("", text).strip()


def extract_character_clothing_annotations(text: str) -> dict[str, list[str]]:
    """提取片段提示词中所有角色的服装标注（角色名 -> 服装短语列表）"""
    result: dict[str, list[str]] = {}
    for match in _CHARACTER_CLOTHING_RE.finditer(str(text or "")):
        name = match.group(1).strip()
        phrase = match.group(2).strip(" ，,；;。")
        if not name or not phrase:
            continue
        bucket = result.setdefault(name, [])
        if phrase not in bucket:
            bucket.append(phrase)
    return result


def _annotation_outfit_phrases(text: str, character_name: str) -> list[str]:
    """提取片段提示词中属于该角色的服装标注"""
    name = str(character_name or "").strip()
    if not name:
        return []
    return extract_character_clothing_annotations(text).get(name, [])


def _outfit_clauses(text: str, character_name: str = "") -> list[tuple[str, str]]:
    """从片段文本提取服装子句，返回 (子句, 服装短语) 列表

    片段带角色服装标注时只采信标注：正文可能同时出现其他角色的着装，
    按“缺失字段最少 + 短语最长”挑选会把别人的制服写进本角色资产。
    """
    annotated = _annotation_outfit_phrases(text, character_name)
    if annotated:
        return [(phrase, phrase) for phrase in annotated]

    results: list[tuple[str, str]] = []
    for raw in _CLAUSE_SPLIT_RE.split(str(text or "")):
        clause = _strip_person_prefix(raw, character_name)
        if not clause or not _has_garment(clause):
            continue
        phrase = _TRAILING_ACTION_RE.sub("", clause).strip(" ，,；;。")
        if phrase and _has_garment(phrase):
            results.append((raw.strip(), phrase))
    return results


def _outfit_from_prompt(image_prompt: str) -> str:
    """兼容 0.4.4 产物：metadata 未记录 outfit_text 时从三视图提示词反查服装段"""
    for clause in str(image_prompt or "").split(", "):
        if _has_garment(clause):
            return clause.strip()
    return ""


# 剧本材质回填的来源字段：写入 outfit_backfill_source 便于追溯
SCRIPT_MATERIAL_SOURCE = "global_metadata.character_outfits.material"
SCRIPT_OUTFIT_SOURCE = "global_metadata.character_outfits.description"

# 解析阶段对“无信息”的显式结论，不能当作服装文本回填
_UNKNOWN_OUTFIT_VALUES = {"", "未知", "不详", "无", "none", "unknown", "n/a"}

# attention_reason 中属于“缺失项/回填说明”的片段，重算时需要丢弃
_REASON_MISSING_TOKENS = ("缺少", "仍缺", "均未提供", "已从")

_UNRESOLVED_SOURCE_NOTE = "剧本与片段均未提供"


def _normalize_outfit_value(value: Any) -> str:
    """取结构化服装字段文本；“未知/不详”等占位结论返回空串"""
    text = str(value or "").strip()
    return "" if text.lower() in _UNKNOWN_OUTFIT_VALUES else text


def _merge_outfit_texts(current: str, extra: str) -> str:
    """按子句合并服装文本并去重，避免重复拼入同一段描述"""
    parts: list[str] = []
    for text in (current, extra):
        for clause in _CLAUSE_SPLIT_RE.split(str(text or "")):
            clause = clause.strip(" ，,；;。")
            if not clause:
                continue
            if any(clause == existing or clause in existing for existing in parts):
                continue
            containing = [existing for existing in parts if existing in clause]
            if containing and not any(
                len(_missing_outfit_fields(clause))
                < len(_missing_outfit_fields(existing))
                for existing in containing
            ):
                continue
            parts.append(clause)
    return "，".join(parts)


def _script_outfit_candidate(current: str, outfit: Any) -> tuple[str, str] | None:
    """用剧本结构化服装补全缺失要素（优先于片段提示词）

    ``global_metadata.character_outfits`` 是解析阶段的确定性结论，颜色、款式、
    材质与描述共同构成完整着装；补全时合并所有可用字段，避免命中材质分支后
    提前返回而丢失颜色/款式。材质为“未知”时其余字段仍是可信来源。
    """
    if not outfit:
        return None
    current_missing = len(_missing_outfit_fields(current))

    if isinstance(outfit, str):
        material, description = _normalize_outfit_value(outfit), ""
        color = style = ""
    else:
        material = _normalize_outfit_value(
            outfit.get("material") if isinstance(outfit, Mapping) else None
        )
        description = _normalize_outfit_value(
            outfit.get("description") if isinstance(outfit, Mapping) else None
        )
        color = _normalize_outfit_value(
            outfit.get("color") if isinstance(outfit, Mapping) else None
        )
        style = _normalize_outfit_value(
            outfit.get("style") if isinstance(outfit, Mapping) else None
        )

    material_part = (
        material if material and contains_keyword(material, MATERIAL_KEYWORDS) else ""
    )
    structured_parts = [
        part for part in (color, style, material_part, description) if part
    ]

    def improves(candidate: str) -> bool:
        """补全后必须比原描述更完整，且确实包含穿着内容"""
        if not _has_outfit_content(candidate):
            return False
        return len(_missing_outfit_fields(candidate)) < current_missing

    if material_part:
        merged = _merge_outfit_texts(current, material_part)
        if improves(merged):
            # 仅材质字段可用时保留材质来源；存在其他结构化字段时整组合并
            if not structured_parts or structured_parts == [material_part]:
                return merged, SCRIPT_MATERIAL_SOURCE

    if structured_parts:
        merged = _merge_outfit_texts(current, "，".join(structured_parts))
        if improves(merged):
            return merged, SCRIPT_OUTFIT_SOURCE
    return None


def _missing_reason_parts(reason: str) -> list[str]:
    """拆分 attention_reason，丢弃缺失项与回填说明，只保留其他复核原因"""
    parts = [part.strip() for part in str(reason or "").split("；")]
    return [
        part
        for part in parts
        if part and not any(token in part for token in _REASON_MISSING_TOKENS)
    ]


def _apply_outfit_metadata(spec: AssetSpec, phrase: str) -> None:
    """按回填结果重算缺失字段与人工复核标记（FR-094/FR-095）

    已解决的缺失项移除；全部解决且无其他复核原因时清除标记；仍有缺失时
    保留标记并写明“剧本与片段均未提供”的结论。
    """
    value = str(phrase or "").strip()
    if not value and spec.metadata.get("outfit_missing_fields"):
        # 外部产物已显式声明缺失项但没有 outfit_text：不得因“缺少文本”而清除
        # 既有人工复核约束，避免降级指令被静默吞掉。
        return
    remaining = _missing_outfit_fields(value) if value else []
    if value:
        spec.metadata.pop("outfit_status", None)
    else:
        # 没有可确认的人物固有服装：记录状态但不产生缺失告警
        spec.metadata["outfit_status"] = "unspecified"
    if remaining:
        spec.metadata["outfit_missing_fields"] = remaining
    else:
        spec.metadata.pop("outfit_missing_fields", None)

    kept = _missing_reason_parts(str(spec.metadata.get("attention_reason") or ""))
    if remaining:
        kept.append(_missing_reason(remaining))
        kept.append(_UNRESOLVED_SOURCE_NOTE)
    if value and kept:
        spec.metadata["requires_special_attention"] = True
        spec.metadata["attention_reason"] = "；".join(kept)
    else:
        spec.metadata.pop("requires_special_attention", None)
        spec.metadata.pop("attention_reason", None)


def _best_outfit_candidate(
    current: str, character_name: str, texts: Sequence[tuple[str, str]]
) -> tuple[str, str] | None:
    """在片段提示词中挑选信息量最大的服装短语

    只在比当前描述更完整时返回，避免用同等信息量的片段文本覆盖原始锚点。
    """
    current_missing = len(_missing_outfit_fields(current))
    if current_missing == 0:
        return None

    best: tuple[str, str] | None = None
    best_key: tuple[int, int] | None = None
    for fragment_id, text in texts:
        for _, phrase in _outfit_clauses(text, character_name):
            missing = len(_missing_outfit_fields(phrase))
            if missing >= current_missing:
                continue
            key = (-missing, len(phrase))
            if best_key is None or key > best_key:
                best_key = key
                best = (fragment_id, phrase)
    return best


def _resolve_clothing_ambiguity(
    clothing: str, style: str = ""
) -> tuple[str, str, list[str], bool]:
    """消解服装描述中的“A 或 B / 可能 A”，返回最终文本与消解依据

    歧义来自剧本解析结果时无法凭空判定，按确定性顺序选择并交给 metadata
    标记人工复核；不修改结构化服装的来源字段本身。
    """
    text = str(clothing or "").strip()
    if not text:
        return "", "none", [], False

    resolution = "none"
    alternatives: list[str] = []
    uncertain = False
    parts: list[str] = []

    for token in _CLAUSE_TOKEN_RE.split(text):
        if not token:
            continue
        if _CLAUSE_TOKEN_RE.fullmatch(token):
            parts.append(token)
            continue

        clause = _UNCERTAINTY_RE.sub("", token).strip()
        if clause != token.strip():
            uncertain = True

        segments = [
            segment.strip(" ，,；;。")
            for segment in _ALTERNATIVE_SPLIT_RE.split(clause)
        ]
        segments = [segment for segment in segments if segment]
        if len(segments) >= 2:
            chosen, label = _choose_alternative(segments, style)
            alternatives.extend(segments)
            if resolution in ("none", "uncertainty_stripped"):
                resolution = label
            parts.append(chosen)
            continue
        parts.append(clause)

    resolved = re.sub(r"[，,；;]\s*(?=[，,；;。]|$)", "", "".join(parts)).strip(
        " ，,；;。"
    )
    if not alternatives and uncertain and resolution == "none":
        resolution = "uncertainty_stripped"
    return resolved, resolution, alternatives, uncertain


def _appearance_metadata(
    clothing: str, resolution: str, alternatives: Sequence[str], uncertain: bool
) -> dict[str, Any]:
    """生成服装完整性的审阅标记"""
    metadata: dict[str, Any] = {}
    if alternatives or uncertain:
        metadata["outfit_resolution"] = resolution
    if alternatives:
        metadata["outfit_alternatives"] = list(dict.fromkeys(alternatives))

    missing = _missing_outfit_fields(clothing)
    # 剧本没有描述人物固有服装时不做“缺失要素”判定：此时的空白不是信息残缺，
    # 而是临时披盖物（毛毯等）被正确排除后的结果，不应降级为剪影/背影。
    if clothing and missing:
        metadata["outfit_missing_fields"] = missing
    if clothing:
        metadata["outfit_text"] = clothing
    else:
        metadata["outfit_status"] = "unspecified"

    reasons: list[str] = []
    if alternatives:
        reasons.append("服装描述存在多个备选")
    if uncertain:
        reasons.append("服装描述含不确定词")
    if clothing and missing:
        reasons.append(_missing_reason(missing))
    if reasons:
        metadata["requires_special_attention"] = True
        metadata["attention_reason"] = "；".join(reasons)
    return metadata


def _joined_length(parts: Sequence[str]) -> int:
    """计算以 ", " 拼接后的长度"""
    return len(", ".join(parts))


def _outfit_record(parsed_script: Any, character_name: str) -> dict[str, str]:
    """提取某个角色的结构化服装记录（供契约缺失时兜底）"""
    metadata = getattr(parsed_script, "global_metadata", None)
    for outfit in getattr(metadata, "character_outfits", None) or []:
        if getattr(outfit, "character", "") != character_name:
            continue
        return {
            field_name: value
            for field_name in ("description", "color", "style", "material")
            if (value := str(getattr(outfit, field_name, "") or "").strip())
        }
    return {}


def _appearance_anchors(parsed_script: Any, contract: Any, name: str) -> dict[str, Any]:
    """读取角色外观锚点；契约为空时用同一规则从解析结果兜底"""
    anchors: dict[str, Any] = {}
    char_contract = (
        getattr(contract, "characters", {}).get(name) if contract is not None else None
    )
    if char_contract is not None:
        anchors = getattr(char_contract, "appearance_anchors", {}) or {}

    if not any(
        str(anchors.get(field_name) or "").strip() for field_name in APPEARANCE_FIELDS
    ):
        description = ""
        for char in getattr(parsed_script, "characters", None) or []:
            if getattr(char, "name", "") == name:
                description = str(getattr(char, "description", None) or "")
                break
        anchors = extract_appearance_anchors(
            description, _outfit_record(parsed_script, name)
        )
    return dict(anchors)


def _appearance_values(anchors: dict[str, Any]) -> list[str]:
    """按白名单固定顺序输出外观值"""
    return [
        value
        for field_name in APPEARANCE_FIELDS
        if (value := str(anchors.get(field_name) or "").strip())
    ]


def _dedupe_values(values: Sequence[str]) -> list[str]:
    """按出现顺序去重，包含关系视为同一段描述（避免服装被重复拼接）"""
    result: list[str] = []
    for value in values:
        folded = value.strip()
        if not folded:
            continue
        if any(folded in existing or existing in folded for existing in result):
            continue
        result.append(folded)
    return result


def _compose_prompt(name: str, appearance_values: Sequence[str]) -> str:
    """按固定顺序拼装提示词；超限时只在子句/字段边界裁剪，不切半截词"""
    parts: list[str] = [
        f"character reference sheet of {name}",
        *CHARACTER_SHEET_BASE_PARTS,
    ]

    for value in appearance_values:
        if (
            _joined_length(parts + [value, CHARACTER_SHEET_TAIL])
            <= CHARACTER_SHEET_MAX_PROMPT_LENGTH
        ):
            parts.append(value)
            continue

        room = (
            CHARACTER_SHEET_MAX_PROMPT_LENGTH
            - _joined_length(parts)
            - len(", ")
            - len(", ")
            - len(CHARACTER_SHEET_TAIL)
        )
        truncated = truncate_at_clause_boundary(value, room) if room > 0 else ""
        if (
            truncated
            and len(truncated) < len(value)
            and _joined_length(parts + [truncated, CHARACTER_SHEET_TAIL])
            <= CHARACTER_SHEET_MAX_PROMPT_LENGTH
        ):
            parts.append(truncated)
        break

    if (
        _joined_length(parts + [CHARACTER_SHEET_TAIL])
        <= CHARACTER_SHEET_MAX_PROMPT_LENGTH
    ):
        parts.append(CHARACTER_SHEET_TAIL)
    return ", ".join(parts)


def build_character_sheet_specs(
    parsed_script: Any, contract: GlobalConsistencyContract
) -> list[AssetSpec]:
    """为契约中的每个角色构建三视图资产规格

    纯声音角色（电话/画外音、未出镜）不生成视觉资产，只保留对白与音色信息；
    临时披盖物（毛毯等）只写入 ``metadata.temporary_wear`` 供追溯，不进入服装锚点。
    """
    if contract is None:
        return []

    characters = list(getattr(parsed_script, "characters", None) or [])
    names: list[str] = []
    for char in characters:
        name = getattr(char, "name", "")
        if name and name not in names:
            names.append(name)
    # 契约里可能有解析结果未列出的角色（来自场景元素）
    for name in getattr(contract, "characters", {}):
        if name not in names:
            names.append(name)

    voice_only = {
        str(getattr(char, "name", "") or ""): is_voice_only_character(char)
        for char in characters
        if getattr(char, "name", None)
    }

    specs: list[AssetSpec] = []
    for index, name in enumerate(names, start=1):
        if voice_only.get(name):
            debug(f"纯声音角色不生成三视图资产: {name}")
            continue
        if is_non_entity_character(name):
            # 「沙发上的人影」这类非实体描述没有可固定的外观
            debug(f"非实体角色不生成三视图资产: {name}")
            continue
        anchors = _appearance_anchors(parsed_script, contract, name)
        outfit = _outfit_record(parsed_script, name)
        clothing = str(anchors.get("clothing") or "").strip()
        resolved, resolution, alternatives, uncertain = _resolve_clothing_ambiguity(
            clothing, outfit.get("style", "")
        )
        if resolved:
            anchors["clothing"] = resolved
        appearance = _dedupe_values(_appearance_values(anchors))
        metadata: dict[str, Any] = {"role": "identity_anchor"}
        metadata.update(
            _appearance_metadata(
                resolved or clothing, resolution, alternatives, uncertain
            )
        )
        temporary_wear = extract_temporary_wear(str(outfit.get("description") or ""))
        if temporary_wear:
            metadata["temporary_wear"] = temporary_wear
        specs.append(
            AssetSpec(
                asset_id=f"char_{index:03d}",
                asset_type=AssetType.CHARACTER_SHEET,
                owner_name=name,
                image_prompt=_compose_prompt(name, appearance),
                negative_prompt=CHARACTER_NEGATIVE_PROMPT,
                views=list(CHARACTER_SHEET_VIEWS),
                usage=AssetUsage(characters=[name]),
                consistency=AssetConsistency(
                    identity_lock=True,
                    preferred_view=CHARACTER_SHEET_VIEWS[0],
                ),
                metadata=metadata,
            )
        )
    return specs


def backfill_character_outfits(
    plan: Any,
    texts_by_character: Mapping[str, Sequence[tuple[str, str]]],
    script_outfits: Mapping[str, Any] | None = None,
    asset_revisions: Mapping[str, int] | None = None,
) -> list[str]:
    """回填角色服装缺失要素：剧本结构化服装优先，其次片段提示词（0.4.5 T-016/T-017）

    ASSETS 节点早于提示词生成，此时只能依据剧本锚点标记“信息不足”；路由阶段
    按“剧本 ``character_outfits`` > 该角色片段提示词”的顺序补全三视图。
    剧本来源先尝试 ``material``，再尝试 ``description``；片段来源只采信该角色的
    ``[Character consistency: 角色, clothing: …]`` 标注。
    回填后重算缺失字段：全部解决时清除 ``outfit_missing_fields`` 与
    ``requires_special_attention``；仍缺失时保留标记并写明“剧本与片段均未提供”。

    已生成、已有 ``asset_ref``、被人工编辑或清单 ``revision > 0`` 的资产不回填，
    避免覆盖下游产物（FR-096）。

    Args:
        plan: 资产计划文档（``AssetPlanDocument`` 或字典），原地修改
        texts_by_character: 角色名 -> [(片段ID, 片段文本)]，片段文本含描述与提示词
        script_outfits: 角色名 -> 剧本结构化服装（材质字符串或
            ``{description, material}`` 记录，来自 ``global_metadata``）
        asset_revisions: asset_id -> 清单修订号；缺省或 0 视为未编辑

    Returns:
        实际回填的 asset_id 列表
    """
    document = (
        plan
        if isinstance(plan, AssetPlanDocument)
        else AssetPlanDocument.model_validate(plan)
    )
    revisions = asset_revisions or {}
    changed: list[str] = []
    for spec in document.assets:
        if spec.asset_type != AssetType.CHARACTER_SHEET:
            continue
        if spec.asset_ref or spec.metadata.get("human_edited"):
            continue
        if spec.status == AssetStatus.GENERATED:
            continue
        if revisions.get(spec.asset_id, 0) > 0:
            continue
        current = str(spec.metadata.get("outfit_text") or "").strip() or (
            _outfit_from_prompt(spec.image_prompt)
        )
        if not _missing_outfit_fields(current):
            # 旧产物可能残留已失效的缺失标记（如材质词表扩展后），按当前文本重算
            if spec.metadata.get("outfit_missing_fields"):
                _apply_outfit_metadata(spec, current)
            continue

        phrase: str | None = None
        source: str | None = None
        script_candidate = _script_outfit_candidate(
            current, (script_outfits or {}).get(spec.owner_name)
        )
        if script_candidate is not None:
            phrase, source = script_candidate
        else:
            candidate = _best_outfit_candidate(
                current, spec.owner_name, texts_by_character.get(spec.owner_name, [])
            )
            if candidate is not None:
                source, phrase = candidate

        if phrase is None or source is None:
            # 无可用来源：只更新结论，写明剧本与片段均未提供
            _apply_outfit_metadata(spec, current)
            continue
        if current:
            if current not in spec.image_prompt:
                # 提示词已截断或服装未拼入时不做替换，避免破坏提示词结构
                continue
            spec.image_prompt = spec.image_prompt.replace(current, phrase, 1)
        elif CHARACTER_SHEET_TAIL in spec.image_prompt:
            # 锚点未产出服装时插在固定结尾之前，保持三视图提示词结构
            spec.image_prompt = spec.image_prompt.replace(
                CHARACTER_SHEET_TAIL, f"{phrase}, {CHARACTER_SHEET_TAIL}", 1
            )
        else:
            spec.image_prompt = f"{spec.image_prompt}, {phrase}"

        spec.metadata["outfit_text"] = phrase
        spec.metadata["outfit_backfill_source"] = source
        _apply_outfit_metadata(spec, phrase)
        changed.append(spec.asset_id)
    return changed
