"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

提示词风格确定性修复（0.4.7 T-115）。

风格不一致由连续性检查或 LLM 审查检出，但收敛不应依赖再次调用 LLM：
- 以多数片段的 ``prompt.style`` 为目标风格（生成期由契约风格锚点渲染）；
- 把 ``[Style: ...]`` 前缀统一为目标风格并补齐缺失片段；
- 移除与目标风格冲突的已知风格维度短语。
无任何风格来源时返回未收敛问题，由修复结论直接转人工，不做无效重试。
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
)
from penshot.core.domain.quality_models import IssueType
from penshot.core.domain.style_anchors import (
    DEFAULT_STYLE_DIMENSIONS,
    GENRE_DIMENSIONS,
)

_STYLE_PREFIX_RE = re.compile(r"\[Style:[^\]]*\]", re.IGNORECASE)
_LENS_EN_RE = re.compile(
    r"(?i)\b(?:anamorphic|wide[- ]angle|telephoto|\d{2,3}\s*mm)\s+lens\b"
)
_LENS_ZH_RE = re.compile(
    r"(?:\d{2,3}\s*mm\s*镜头|变形宽银幕镜头|宽银幕变形镜头|广角镜头|长焦镜头)"
)

# 需要确定性风格修复的问题码；续写前缀兼容 ``continuity_style_inconsistent``
_STYLE_ISSUE_CODES = (
    "STYLE_INCONSISTENT",
    "STYLE_MISSING",
    "STYLE_INVALID",
    "STYLE_SUDDEN_CHANGE",
    "LIGHTING_CHANGE",
    "COLOR_INCONSISTENT",
)

_LIGHTING_CONFLICT_CODES = frozenset(
    {"STYLE_LIGHTING_CONFLICT", "PROMPT_CONTRADICTORY"}
)


def _known_style_phrases() -> list[str]:
    """全部已知风格维度短语，长词优先以避免部分覆盖

    只保留多词短语：单字 mood 值（dark/tense 等）与叙事形容词无法区分，
    直接删除会破坏画面内容，因此交给人工判断。
    """
    phrases = set(DEFAULT_STYLE_DIMENSIONS.values())
    for dimensions in GENRE_DIMENSIONS.values():
        phrases.update(value for value in dimensions.values() if value)
    return sorted(
        (phrase for phrase in phrases if " " in phrase), key=len, reverse=True
    )


_KNOWN_STYLE_PHRASES = _known_style_phrases()


@dataclass
class StyleRepairResult:
    """确定性风格修复结果"""

    target_style: str = ""
    actions: list[str] = field(default_factory=list)
    resolved: list[Any] = field(default_factory=list)
    unresolved: list[Any] = field(default_factory=list)


def is_style_issue(issue: Any) -> bool:
    """判断问题是否属于风格类，需要走确定性风格修复"""
    code = str(getattr(issue, "issue_code", "") or "").strip().upper()
    if code in _LIGHTING_CONFLICT_CODES:
        return False
    if getattr(issue, "issue_type", None) == IssueType.STYLE:
        return True
    return any(code == suffix or code.endswith(suffix) for suffix in _STYLE_ISSUE_CODES)


def resolve_target_style(instructions: AIVideoInstructions) -> str:
    """取多数片段的既有风格作为统一目标；无风格来源时返回空串"""
    counts: dict[str, int] = {}
    for prompt in instructions.fragments:
        style = str(getattr(prompt, "style", "") or "").strip()
        if style:
            counts[style] = counts.get(style, 0) + 1
    if not counts:
        return ""
    # 计数相同时保留首次出现的风格，保证结果稳定可复现
    return max(counts, key=lambda style: counts[style])


def _remove_phrase(text: str, phrase: str) -> str:
    """移除提示词中的风格短语并清理残留分隔符"""
    pattern = re.compile(
        rf"(?<![A-Za-z]){re.escape(phrase)}(?![A-Za-z])", re.IGNORECASE
    )
    updated = pattern.sub("", text)
    if updated == text:
        return text
    updated = re.sub(r"[ \t]{2,}", " ", updated)
    updated = re.sub(r"[ \t]*,[ \t]*", ", ", updated)
    updated = re.sub(r"(,[ \t]*)+", ", ", updated)
    return updated.strip(" ,")


def _lens_key(text: str) -> str:
    normalized = re.sub(r"\s+", "", (text or "").lower())
    mm = re.search(r"(\d{2,3})mm", normalized)
    if mm:
        return f"num:{mm.group(1)}"
    if (
        "变形宽银幕" in normalized
        or "宽银幕变形" in normalized
        or "anamorphic" in normalized
    ):
        return "anamorphic"
    if "广角" in normalized or "wide-angle" in normalized or "wideangle" in normalized:
        return "wide"
    if "长焦" in normalized or "telephoto" in normalized:
        return "tele"
    return ""


def _lens_display(key: str) -> tuple[str, str]:
    if key.startswith("num:"):
        focal = key.split(":", 1)[1]
        return f"{focal}mm lens", f"{focal}mm镜头"
    if key == "anamorphic":
        return "anamorphic lens", "变形宽银幕镜头"
    if key == "wide":
        return "wide-angle lens", "广角镜头"
    if key == "tele":
        return "telephoto lens", "长焦镜头"
    return "", ""


def _dominant_lens_style(
    instructions: AIVideoInstructions,
) -> tuple[str, str, str] | None:
    """取多数片段使用的镜头语言，返回 (规范键, 英文目标, 中文目标)。"""
    counts: dict[str, int] = {}
    order: list[str] = []
    for prompt in instructions.fragments:
        text = prompt.prompt or ""
        for pattern in (_LENS_EN_RE, _LENS_ZH_RE):
            for match in pattern.finditer(text):
                key = _lens_key(match.group(0))
                if not key:
                    continue
                if key not in counts:
                    order.append(key)
                    counts[key] = 0
                counts[key] += 1
    if not counts:
        return None
    target_key = order[0]
    for key in order[1:]:
        if counts[key] > counts[target_key]:
            target_key = key
    target_en, target_zh = _lens_display(target_key)
    if not target_en:
        return None
    return target_key, target_en, target_zh


def _replace_lens_phrase(
    text: str, pattern: re.Pattern[str], target_key: str, target: str
) -> tuple[str, list[str]]:
    replaced: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        if _lens_key(match.group(0)) == target_key:
            return match.group(0)
        replaced.append(f"{match.group(0)} -> {target}")
        return target

    return pattern.sub(_replace, text), replaced


def _repair_prompt_text(
    text: str,
    target_style: str,
    target_lens: tuple[str, str, str] | None = None,
) -> tuple[str, list[str], list[str]]:
    """把风格前缀统一为目标风格，移除冲突短语并统一镜头语言。"""
    stripped = _STYLE_PREFIX_RE.sub("", text or "").strip()
    stripped = re.sub(r"[ \t]{2,}", " ", stripped)

    removed: list[str] = []
    for phrase in _KNOWN_STYLE_PHRASES:
        if phrase.lower() in target_style.lower():
            continue
        updated = _remove_phrase(stripped, phrase)
        if updated != stripped:
            stripped = updated
            removed.append(phrase)

    lens_replaced: list[str] = []
    if target_lens is not None:
        target_key, target_en, target_zh = target_lens
        for pattern, target in ((_LENS_EN_RE, target_en), (_LENS_ZH_RE, target_zh)):
            if not target:
                continue
            stripped, replaced = _replace_lens_phrase(
                stripped, pattern, target_key, target
            )
            lens_replaced.extend(replaced)

    prefix = f"[Style: {target_style}]"
    combined = f"{prefix} {stripped}".strip() if stripped else prefix
    return combined, removed, lens_replaced


def normalize_instruction_lens(instructions: AIVideoInstructions) -> list[str]:
    """以多数片段镜头语言为准统一全片英文/中文镜头短语，返回动作描述。"""
    target_lens = _dominant_lens_style(instructions)
    if target_lens is None:
        return []
    target_key, target_en, target_zh = target_lens
    actions: list[str] = []
    for prompt in instructions.fragments:
        text = prompt.prompt or ""
        updated = text
        for pattern, target in ((_LENS_EN_RE, target_en), (_LENS_ZH_RE, target_zh)):
            updated, replaced = _replace_lens_phrase(
                updated, pattern, target_key, target
            )
            if replaced:
                actions.append(
                    f"统一镜头语言: {prompt.fragment_id} {', '.join(replaced)}"
                )
        if updated != text:
            prompt.prompt = updated
    return actions


def repair_prompt_styles(
    instructions: AIVideoInstructions,
    issues: Sequence[Any] | None = None,
) -> StyleRepairResult:
    """对提示词执行确定性风格收敛

    Args:
        instructions: 提示词指令集（原地修改）
        issues: 触发本次修复的问题列表；为 None 时按全局风格收敛全部片段

    Returns:
        修复动作、已收敛问题与未收敛问题。目标风格缺失时全部问题保持未收敛，
        由调用方按人工处理记录，不做无效重试。
    """
    result = StyleRepairResult()
    style_issues = (
        [issue for issue in issues if is_style_issue(issue)]
        if issues is not None
        else []
    )
    if issues is not None and not style_issues:
        return result

    target_style = resolve_target_style(instructions)
    result.target_style = target_style
    if not target_style:
        result.unresolved = list(style_issues)
        return result
    target_lens = _dominant_lens_style(instructions)

    available_ids = {prompt.fragment_id for prompt in instructions.fragments}
    flagged_ids = {
        str(getattr(issue, "fragment_id", "") or "")
        for issue in style_issues
        if getattr(issue, "fragment_id", None)
    }
    result.unresolved = [
        issue
        for issue in style_issues
        if getattr(issue, "fragment_id", None)
        and str(issue.fragment_id) not in available_ids
    ]
    unresolved_ids = {id(issue) for issue in result.unresolved}
    result.resolved = [
        issue for issue in style_issues if id(issue) not in unresolved_ids
    ]

    for prompt in instructions.fragments:
        if flagged_ids and prompt.fragment_id not in flagged_ids:
            continue
        old_style = str(getattr(prompt, "style", "") or "")
        text, removed, lens_replaced = _repair_prompt_text(
            prompt.prompt or "", target_style, target_lens
        )
        changed = text != (prompt.prompt or "") or old_style != target_style
        prompt.prompt = text
        prompt.style = target_style
        if not changed:
            continue
        detail = f"统一风格: {prompt.fragment_id} -> {target_style}"
        if removed:
            detail = f"{detail}（移除冲突短语: {', '.join(removed)}）"
        if lens_replaced:
            detail = f"{detail}（统一镜头语言: {', '.join(lens_replaced)}）"
        result.actions.append(detail)

    return result


_LIGHTING_CONFLICT_FAMILIES: dict[str, tuple[str, ...]] = {
    "sun": (
        "warm afternoon sunlight",
        "warm golden hour sunlight",
        "golden hour sunlight",
        "warm sunlight",
        "direct sunlight",
        "afternoon sunlight",
        "sunlight",
        "暖金色夕阳光线",
        "午后阳光",
        "暖阳",
        "阳光直射",
    ),
    "overcast": (
        "natural overcast lighting",
        "natural overcast light",
        "natural overcast",
        "overcast lighting",
        "overcast light",
        "soft overcast light",
        "diffused light",
        "diffuse light",
        "阴天漫射光",
        "阴天自然光",
        "阴天光线",
        "漫射光",
        "漫反射光",
        "阴天",
    ),
}

_LIGHTING_SOURCE_HINTS: dict[str, tuple[str, ...]] = {
    "sun": (
        "阳光",
        "晴朗",
        "晴天",
        "夕阳",
        "落日",
        "sunny",
        "sunlight",
        "golden hour",
        "sunset",
    ),
    "overcast": (
        "光线偏暗",
        "偏暗",
        "昏暗",
        "阴天",
        "阴云",
        "overcast",
        "cloudy",
        "dim light",
        "dim afternoon light",
        "diffuse light",
    ),
}


def _lighting_phrase_present(text: str, phrase: str) -> bool:
    if not text or not phrase:
        return False
    if re.search(r"[A-Za-z]", phrase):
        return bool(
            re.search(
                rf"(?<![A-Za-z]){re.escape(phrase)}(?![A-Za-z])",
                text,
                re.IGNORECASE,
            )
        )
    return phrase in text


def _lighting_matches(text: str, family: str) -> list[str]:
    phrases = _LIGHTING_CONFLICT_FAMILIES.get(family, ())
    return [
        phrase
        for phrase in sorted(phrases, key=len, reverse=True)
        if _lighting_phrase_present(text, phrase)
    ]


def repair_prompt_contradiction(
    text: str, source_excerpt: str = ""
) -> tuple[str, list[str], str] | None:
    """确定性消解互斥光照描述，返回 (新文本, 移除短语, 保留光照族)。"""
    raw = str(text or "")
    if not raw:
        return None
    matches = {
        family: _lighting_matches(raw, family) for family in _LIGHTING_CONFLICT_FAMILIES
    }
    present = [family for family, hits in matches.items() if hits]
    if len(present) < 2:
        return None
    scores = {family: len(matches[family]) for family in present}
    for family in present:
        if any(
            _lighting_phrase_present(source_excerpt, hint)
            for hint in _LIGHTING_SOURCE_HINTS.get(family, ())
        ):
            scores[family] += 10
    kept = max(present, key=lambda family: (scores[family], len(matches[family])))
    removed: list[str] = []
    updated = raw
    for family in present:
        if family == kept:
            continue
        for phrase in matches[family]:
            before = updated
            updated = _remove_phrase(updated, phrase)
            if updated != before:
                removed.append(phrase)
    if not removed or updated == raw:
        return None
    if _lighting_matches(updated, kept) == []:
        return None
    if any(_lighting_matches(updated, family) for family in present if family != kept):
        return None
    return updated, removed, kept


def repair_style_from_codes(
    instructions: AIVideoInstructions, issue_codes: Iterable[str]
) -> StyleRepairResult:
    """按修复参数中的风格问题码触发全局风格收敛（供生成路径复用）"""
    codes = [str(code).strip().upper() for code in issue_codes or ()]
    if not any(
        code == suffix or code.endswith(suffix)
        for code in codes
        for suffix in _STYLE_ISSUE_CODES
    ):
        return StyleRepairResult()
    return repair_prompt_styles(instructions)
