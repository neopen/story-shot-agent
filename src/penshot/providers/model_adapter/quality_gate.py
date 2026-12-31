"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: quality_gate.py
@Description: Gate 1 结构与逻辑质量检查（P0-4）：发现问题回写 warnings，不再静默全绿
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/13
"""

import re
from collections.abc import Sequence
from typing import Any

from penshot.core.domain.dialogue_cues import (
    validate_dialogue_attribution,
)
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
)
from penshot.core.domain.prop_usage import mentions_prop
from penshot.providers.assets.asset_models import (
    AssetPlanDocument,
    AssetType,
)
from penshot.providers.model_adapter.first_frame_builder import (
    find_motion_clauses,
)
from penshot.providers.model_adapter.image_to_video import (
    contains_readable_text,
    has_critical_text,
)
from penshot.providers.model_adapter.model_models import (
    AdaptedPromptPackage,
    RouteMode,
)

# 景别别名归一：结构化字段可能是 medium/medium_shot 等形式
_SHOT_ALIASES: dict[str, str] = {
    "close": "close_up",
    "closeup": "close_up",
    "close_up": "close_up",
    "extreme_close": "extreme_close_up",
    "extreme_closeup": "extreme_close_up",
    "extreme_close_up": "extreme_close_up",
    "medium": "medium_shot",
    "medium_shot": "medium_shot",
    "medium_close": "medium_close_up",
    "medium_close_up": "medium_close_up",
    "wide": "wide_shot",
    "wide_shot": "wide_shot",
    "long_shot": "long_shot",
    "full_shot": "long_shot",
    "over_shoulder": "over_shoulder",
    "over_the_shoulder": "over_shoulder",
}

_EN_DIALOGUE_RE = re.compile(r"['\"][A-Za-z][^'\"]{8,}['\"]")
_ZH_DIALOGUE_RE = re.compile(r"[“\"][\u4e00-\u9fff][^”\"]{4,}[”\"]")

# 交付时长与镜头计划的容差：1s 或 10% 取大者，避免口径重算的正常差异误报
_DURATION_TOLERANCE_SECONDS = 1.0
_DURATION_TOLERANCE_RATIO = 0.1


def _canonical_shot(value: Any) -> str:
    """景别归一为可比对的标准值"""
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _SHOT_ALIASES.get(normalized, normalized)


def _plan_model(asset_plan: Any) -> AssetPlanDocument | None:
    """把 dict/Pydantic 资产计划统一为模型；无法解析时返回 None"""
    if asset_plan is None:
        return None
    if isinstance(asset_plan, AssetPlanDocument):
        return asset_plan
    try:
        return AssetPlanDocument.model_validate(asset_plan)
    except Exception:
        return None


def _append(package: AdaptedPromptPackage, message: str) -> None:
    """追加告警并去重（Gate 可能被重复调用）"""
    if message and message not in package.warnings:
        package.warnings.append(message)


def _shot_type_warnings(prompt: Any) -> list[str]:
    """景别一致性：结构化景别与来源镜头景别不一致（P1-1 的检测口径）"""
    camera = getattr(prompt, "camera", None)
    shot = _canonical_shot(getattr(camera, "shot_type", ""))
    source = _canonical_shot(getattr(camera, "source_shot_type", ""))
    if shot and source and shot != source:
        return [f"景别不一致：结构化景别={shot}，来源镜头景别={source}"]
    return []


def _duration_warnings(package: AdaptedPromptPackage, prompt: Any) -> list[str]:
    """单片段时长口径：适配后时长被目标模型上限收敛时如实标注"""
    expected = float(getattr(prompt, "duration", 0.0) or 0.0)
    if expected and abs(package.duration - expected) > 0.05:
        return [f"时长被目标模型收敛：{expected:g}s -> {package.duration:g}s"]
    return []


def _first_frame_warnings(package: AdaptedPromptPackage) -> list[str]:
    """首帧静态性：image_prompt 不得混入动作序列（P0-2 验收）"""
    if package.mode != RouteMode.IMAGE_TO_VIDEO or not package.image_prompt:
        return []
    clauses = find_motion_clauses(package.image_prompt)
    if not clauses:
        return []
    return [f"首帧提示词包含动作序列：{'；'.join(clauses[:3])}"]


def _critical_text_warnings(package: AdaptedPromptPackage, prompt: Any) -> list[str]:
    """critical_text 路由证据：首帧必须要求呈现可读文字（P1-4）"""
    if package.mode != RouteMode.IMAGE_TO_VIDEO or not package.image_prompt:
        return []
    if not has_critical_text(getattr(prompt, "prompt", "")):
        return []
    if contains_readable_text(package.image_prompt):
        return []
    return ["critical_text 路由缺少首帧文字证据：image_prompt 未要求呈现可读文字"]


def _audio_language_warnings(prompt: Any) -> list[str]:
    """视频提示词对白语言与台词语言一致性（P1-3 的检测口径）"""
    audio = getattr(prompt, "audio", None)
    language = str(getattr(audio, "dialogue_language", "") or "")
    text = str(getattr(prompt, "prompt", "") or "")
    if language == "zh" and _EN_DIALOGUE_RE.search(text):
        return ["视频提示词含英文对白，与台词语言 zh 不一致"]
    if language == "en" and _ZH_DIALOGUE_RE.search(text):
        return ["视频提示词含中文对白，与台词语言 en 不一致"]
    return []


def _audio_dialogue_warnings(prompt: Any) -> list[str]:
    """对白归属一致性：音频文本的说话人必须与结构化对白一致（P0-2）"""
    audio = getattr(prompt, "audio", None)
    cues = list(getattr(audio, "dialogue_cues", None) or [])
    if not cues:
        return []
    return validate_dialogue_attribution(
        str(getattr(audio, "prompt", "") or ""),
        cues,
        main_character=str(getattr(prompt, "main_character", "") or ""),
        language=str(getattr(audio, "dialogue_language", "") or ""),
    )


def _prop_reference_warnings(
    packages: Sequence[AdaptedPromptPackage],
    plan: AssetPlanDocument | None,
    fragments: Sequence[Any] | None,
    prompts: dict[str, Any],
) -> list[str]:
    """道具引用完整性：使用范围与包内引用必须互为子集（P0-1/P0-4）"""
    if plan is None:
        return []

    props = {
        spec.asset_id: spec for spec in plan.assets if spec.asset_type == AssetType.PROP
    }
    if not props:
        return []

    expected = {asset_id: set(spec.usage.fragments) for asset_id, spec in props.items()}
    global_warnings: list[str] = []

    for package in packages:
        if package.mode != RouteMode.IMAGE_TO_VIDEO:
            continue
        referenced = {
            reference.asset_id
            for reference in package.references
            if reference.role == "prop"
        }
        for asset_id, fragments_in_use in expected.items():
            if package.fragment_id in fragments_in_use and asset_id not in referenced:
                owner = props[asset_id].owner_name
                _append(
                    package,
                    f"缺少道具引用：{asset_id}（{owner}）应在本片段使用范围内",
                )
        for asset_id in referenced - set(expected):
            _append(package, f"道具引用不在使用范围：{asset_id}")

    # 使用范围为空但片段确实提及该道具：P0-1 根因（匹配键失效）的回归守卫
    if fragments:
        texts = []
        for fragment in fragments:
            fragment_id = str(getattr(fragment, "id", "") or "")
            prompt = prompts.get(fragment_id)
            description = str(getattr(fragment, "description", "") or "")
            text = f"{description} {getattr(prompt, 'prompt', '')}".strip()
            texts.append(text)
        for spec in props.values():
            if spec.usage.fragments:
                continue
            if any(mentions_prop(text, spec.owner_name) for text in texts):
                global_warnings.append(
                    f"道具使用范围为空：{spec.asset_id}（{spec.owner_name}）"
                    "在片段文本中被提及但未回填"
                )

    return global_warnings


def _global_warnings(instructions: AIVideoInstructions) -> list[str]:
    """跨片段口径告警：交付偏差、打光证据来源（P1-2/P1-5 的检测口径）

    三个时长字段语义不同（实际交付 / 镜头计划 / 元素推算），不能互相比对；
    只在交付总时长实质性偏离镜头计划时告警。
    """
    warnings: list[str] = []
    metadata = getattr(instructions, "metadata", None) or {}

    report = metadata.get("duration_report") or {}
    delivered = report.get("total_duration")
    planned = report.get("shot_duration")
    if isinstance(delivered, (int, float)) and isinstance(planned, (int, float)):
        tolerance = max(
            _DURATION_TOLERANCE_SECONDS, abs(float(planned)) * _DURATION_TOLERANCE_RATIO
        )
        if abs(float(delivered) - float(planned)) > tolerance:
            warnings.append(
                f"交付时长偏离镜头计划：计划={planned}s，实际={delivered}s，"
                f"偏差={float(delivered) - float(planned):+.1f}s"
            )

    provenance = metadata.get("style_anchor_provenance") or {}
    lighting_source = str(provenance.get("lighting_source") or "")
    if lighting_source and lighting_source != "lighting_keyword":
        keyword = provenance.get("lighting_keyword") or ""
        warnings.append(
            f"打光证据来源={lighting_source}（关键词={keyword}），未命中打光词表"
        )

    return warnings


def apply_quality_gate(
    packages: Sequence[AdaptedPromptPackage],
    instructions: AIVideoInstructions,
    asset_plan: Any = None,
    fragments: Sequence[Any] | None = None,
) -> list[str]:
    """执行 Gate 1 结构/逻辑检查，把发现的问题回写到片段告警

    检查项：首帧静态性、景别一致性、道具引用完整性、单片段时长收敛、
    critical_text 首帧文字证据、视频提示词与台词语言一致性；跨片段检查
    交付时长偏差与打光证据来源。片段级告警写入 ``package.warnings`` 并置位
    ``requires_special_attention``，跨片段告警作为返回值写入 ``RoutePlan``。

    Returns:
        跨片段告警列表（片段级告警已在 ``package`` 原地回写）
    """
    prompts = {fragment.fragment_id: fragment for fragment in instructions.fragments}
    plan = _plan_model(asset_plan)

    for package in packages:
        prompt = prompts.get(package.fragment_id)
        if prompt is None:
            continue
        for message in (
            *_first_frame_warnings(package),
            *_shot_type_warnings(prompt),
            *_duration_warnings(package, prompt),
            *_critical_text_warnings(package, prompt),
            *_audio_language_warnings(prompt),
            *_audio_dialogue_warnings(prompt),
        ):
            _append(package, message)
        prompt.requires_special_attention = bool(package.warnings)

    return [
        *_global_warnings(instructions),
        *_prop_reference_warnings(packages, plan, fragments, prompts),
    ]


# 服装关键字段：缺失时角色外形不可靠，画面必须降级为剪影/背影
_OUTFIT_KEY_FIELDS = ("类型", "颜色", "材质")
SILHOUETTE_CONSTRAINT = "silhouette / back view"
_SILHOUETTE_EN_PROMPT = (
    "silhouette / back view, face obscured, clothing details kept non-specific"
)
_SILHOUETTE_ZH_PROMPT = "剪影/背影，面部与服装细节不展开"
_SILHOUETTE_NEGATIVE = (
    "detailed face, facial features, visible clothing detail, front view"
)

_OUTFIT_DETAIL_EN_RE = re.compile(
    r"(?i)(?:\b(?:in|of)\s+)?\b(?:wearing|dressed\s+in|clad\s+in)\s+[^,.;\n\[\]]*"
)
_OUTFIT_DETAIL_ZH_RE = re.compile(
    r"(?:穿着|身穿|身着|披着|戴着|袖口|衣领|领口|裙摆|裤脚)[^，,。；;\n\[\]]*"
    r"|(?:洒在|落在|映在|照在|披在)?衣襟[^，,。；;\n\[\]]*"
)
_OUTFIT_PHRASE_EN_RE = re.compile(
    r"(?i)\b(?:in\s+)?(?:(?:dark|light|deep|pale|bright|soft|navy|black|white|blue|red|green|"
    r"yellow|grey|gray|brown|pink|purple|orange|beige)\s+)?"
    r"(?:[a-z-]+\s+){0,2}(?:school\s+uniform|uniform|jacket|coat|shirt|blouse|dress|"
    r"hoodie|sweater|suit|trousers|pants|skirt|blazer|t-shirt|vest|raincoat|"
    r"cardigan|shorts|gown|overalls|apron|robe|scarf|jeans|cap|hat)\b"
)
_OUTFIT_PHRASE_ZH_RE = re.compile(
    r"(?:深蓝|浅蓝|蓝色|黑色|白色|红色|灰色|黄色|绿色|棕色|粉色|紫色|橙色|"
    r"青色|深色|浅色)?[\u4e00-\u9fff]{0,4}"
    r"(?:校服|外套|衬衫|连衣裙|卫衣|毛衣|西装|裤子|裙子|短袖|夹克|大衣|制服|运动服)"
)
_FACE_DETAIL_EN_RE = re.compile(
    r"(?i)\b(?:facial\s+features?|detailed\s+face|face\s+clearly\s+visible|"
    r"smiling|smile|cheerful\s+expression|pensive\s+expression|vacant\s+gaze|"
    r"expression\s+(?:showing|of|revealing)\s+[^,.;\n\[\]]*|"
    r"(?:[a-z-]+\s+){0,2}expression\b|"
    r"(?:[a-z-]+\s+){0,2}(?:gaze|eyes?)\s+"
    r"(?:fixed|locked|resting|turned|turning|drifting)\s+"
    r"(?:on|toward|at)\s+[^,.;\n\[\]]*|"
    r"(?:[A-Z][a-z]+\s+)?[A-Z][A-Za-z'’-]*'s\s+gaze\s+locks?\s+on\s+[^,.;\n\[\]]*|"
    r"gaze\s+locks?\s+on\s+[^,.;\n\[\]]*|"
    r"eyes?\s+(?:shifting|full|shining|narrowing|widening)[^,.;\n\[\]]*|"
    r"(?:gentle|bright|soft|warm|vacant|pensive|distant)\s+"
    r"(?:and\s+\w+\s+)?(?:eyes?|gaze)\b|"
    r"looking\s+at\s+(?:the\s+)?camera|"
    r"lips?\s+(?:moving|parted|curving|slightly)[^,.;\n\[\]]*|"
    r"gentle\s+face|"
    r"(?:on|across)\s+her\s+(?:cheek|collar)|"
    r"gazing\s+softly[^,.;\n\[\]]*)\b"
)
_FACE_DETAIL_ZH_RE = re.compile(
    r"(?:清晰的面部|面部细节|正脸|面带微笑|微笑|笑容|看着镜头|"
    r"眼神[^，,。；;\n\[\]]*|目光[^，,。；;\n\[\]]*|神情[^，,。；;\n\[\]]*|"
    r"表情[^，,。；;\n\[\]]*|嘴角[^，,。；;\n\[\]]*|双眼[^，,。；;\n\[\]]*|"
    r"眼睛[^，,。；;\n\[\]]*|凝视[^，,。；;\n\[\]]*|注视[^，,。；;\n\[\]]*|"
    r"面容[^，,。；;\n\[\]]*|映在侧脸|侧脸|"
    r"(?:嘴唇|双唇|唇瓣)[^，,。；;\n\[\]]*)"
)
_APPEARANCE_FIELD_RE = re.compile(r"(?i)\bclothing\s*:\s*[^,)\]]+")


def _strip_silhouette_details(text: str) -> str:
    """剔除服装/面部细节，保留角色、动作与场景信息。"""
    cleaned = _OUTFIT_DETAIL_EN_RE.sub("", text)
    cleaned = _OUTFIT_DETAIL_ZH_RE.sub("", cleaned)
    cleaned = _OUTFIT_PHRASE_EN_RE.sub("", cleaned)
    cleaned = _OUTFIT_PHRASE_ZH_RE.sub("", cleaned)
    cleaned = _FACE_DETAIL_EN_RE.sub("", cleaned)
    cleaned = _FACE_DETAIL_ZH_RE.sub("", cleaned)
    cleaned = _APPEARANCE_FIELD_RE.sub("", cleaned)
    # 修补被剔除的 appearance 字段，避免角色一致性标签吞掉右括号
    cleaned = re.sub(
        r"(?i)(\[\s*character\s+consistency\s*:\s*[^,\]]+?)\s*[,，]\s*\]",
        r"\1]",
        cleaned,
    )
    # 清理服装短语被删除后残留的悬空介词与多余逗号
    cleaned = re.sub(
        r"(?i)\s+\b(?:in|of|with|on|at|for|from)\b\s*(?=[,.;\n，。；]|$)",
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\s+\b(?:in|of|with|on|at)\b\s+"
        r"(?=(?:holding|standing|sitting|walking|running|looking|gazing|smiling|wearing)\b)",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,，。；;])", r"\1", cleaned)
    cleaned = re.sub(r"([,，])\s*(?=[,，。；;])", "", cleaned)
    cleaned = re.sub(r"\[\s*\]", "", cleaned)
    cleaned = re.sub(r"(?i)\b[\w'’-]+(?:\s+[\w'’-]+)?'s\s*(?=[,，.;；]|$)", "", cleaned)
    cleaned = re.sub(
        r"([,，])\s*\[\s*character", r" [Character", cleaned, flags=re.IGNORECASE
    )
    return cleaned.strip(" ,，。；;")


def find_silhouette_detail_matches(text: str) -> list[str]:
    """返回剪影降级提示词中残留的面部/服装细节短语（确定性审计共用）。"""
    matches: list[str] = []
    for pattern in (
        _OUTFIT_DETAIL_EN_RE,
        _OUTFIT_DETAIL_ZH_RE,
        _OUTFIT_PHRASE_EN_RE,
        _OUTFIT_PHRASE_ZH_RE,
        _FACE_DETAIL_EN_RE,
        _FACE_DETAIL_ZH_RE,
        _APPEARANCE_FIELD_RE,
    ):
        for match in pattern.finditer(text or ""):
            value = match.group(0).strip(" ,，。；;")
            if value and value not in matches:
                matches.append(value)
    return matches


def _apply_silhouette_to_prompt(prompt: Any, owner_name: str) -> bool:
    """把降级约束写入最终提示词，移除可能诱导正脸/服装细节的描述。"""
    raw = str(getattr(prompt, "prompt", "") or "")
    if not raw:
        return False
    parts = raw.split("\n\n")
    updated_parts: list[str] = []
    changed = False
    for part in parts:
        cleaned = _strip_silhouette_details(part)
        if re.search(r"[\u4e00-\u9fff]", part):
            if _SILHOUETTE_ZH_PROMPT not in cleaned:
                cleaned = (
                    f"{cleaned}，{_SILHOUETTE_ZH_PROMPT}"
                    if cleaned
                    else _SILHOUETTE_ZH_PROMPT
                )
        elif _SILHOUETTE_EN_PROMPT not in cleaned:
            cleaned = (
                f"{cleaned}, {_SILHOUETTE_EN_PROMPT}"
                if cleaned
                else _SILHOUETTE_EN_PROMPT
            )
        if cleaned != part:
            changed = True
        updated_parts.append(cleaned)
    new_prompt = "\n\n".join(updated_parts)
    if changed or new_prompt != raw:
        prompt.prompt = new_prompt
    negative = str(getattr(prompt, "negative_prompt", "") or "")
    negative_changed = False
    if _SILHOUETTE_NEGATIVE not in negative:
        prompt.negative_prompt = (
            f"{negative}, {_SILHOUETTE_NEGATIVE}" if negative else _SILHOUETTE_NEGATIVE
        )
        negative_changed = True
    if not (changed or new_prompt != raw or negative_changed):
        return False
    prompt.requires_special_attention = True
    return True


def apply_silhouette_constraints_to_prompt(prompt: Any) -> bool:
    """对外暴露的剪影降级应用入口，供修复器确定性收敛使用。"""
    return _apply_silhouette_to_prompt(prompt, "")


def apply_asset_attention_constraints(
    packages: Sequence[AdaptedPromptPackage],
    asset_plan: Any = None,
    instructions: AIVideoInstructions | None = None,
) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    """服装关键字段缺失的角色资产：引用片段必须降级为剪影/背影

    仅处理 ``requires_special_attention=True`` 且 ``outfit_missing_fields``
    命中类型/颜色/材质之一的角色资产。引用该资产的片段追加可执行约束告警，
    并同步清理最终提示词里的正脸/服装细节，确保资产约束与文案一致。

    Returns:
        ``(跨片段告警列表, {fragment_id: 降级资产指令列表})``
    """
    plan = _plan_model(asset_plan)
    if plan is None:
        return [], {}
    prompts = {
        fragment.fragment_id: fragment
        for fragment in (getattr(instructions, "fragments", None) or [])
    }

    degraded: dict[str, list[dict[str, Any]]] = {}
    for asset in plan.assets:
        if asset.asset_type != AssetType.CHARACTER_SHEET:
            continue
        metadata = asset.metadata or {}
        if not metadata.get("requires_special_attention"):
            continue
        missing_fields = [
            str(field)
            for field in metadata.get("outfit_missing_fields") or []
            if str(field) in _OUTFIT_KEY_FIELDS
        ]
        if not missing_fields:
            continue

        entry = {
            "asset_id": asset.asset_id,
            "owner_name": asset.owner_name,
            "missing_fields": missing_fields,
            "constraint": SILHOUETTE_CONSTRAINT,
        }
        for package in packages:
            if not any(
                reference.asset_id == asset.asset_id for reference in package.references
            ):
                continue
            _append(
                package,
                f"资产 {asset.asset_id}（{asset.owner_name}）服装关键字段缺失"
                f"（{'、'.join(missing_fields)}），本片段须降级为剪影/背影"
                f"（{SILHOUETTE_CONSTRAINT}），不得生成正脸与服装细节",
            )
            prompt = prompts.get(package.fragment_id)
            if prompt is not None:
                _apply_silhouette_to_prompt(prompt, asset.owner_name)
            package_prompt = str(getattr(package, "prompt", "") or "")
            if package_prompt and package_prompt != "adapted":
                cleaned = _strip_silhouette_details(package_prompt)
                if SILHOUETTE_CONSTRAINT not in cleaned:
                    cleaned = (
                        f"{cleaned}, {_SILHOUETTE_EN_PROMPT}"
                        if cleaned
                        else _SILHOUETTE_EN_PROMPT
                    )
                package.prompt = cleaned
            degraded.setdefault(package.fragment_id, []).append(entry)

    if not degraded:
        return [], {}

    global_warnings = [
        f"{fragment_id} 引用的 "
        + "、".join(f"{item['owner_name']}（{item['asset_id']}）" for item in items)
        + f" 服装关键字段缺失，已要求降级为剪影/背影（{SILHOUETTE_CONSTRAINT}）"
        for fragment_id, items in degraded.items()
    ]
    return global_warnings, degraded
