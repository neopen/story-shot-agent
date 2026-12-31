"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: lighting_conflicts.py
@Description: 视频提示词互斥光照检测（供规则审计与确定性修复共用）
@Author: neopen
@Time: 2026/12/31
"""

import re

LIGHTING_CONFLICT_FAMILIES: dict[str, tuple[str, ...]] = {
    "sun": (
        "warm afternoon sunlight",
        "warm golden hour sunlight",
        "golden hour backlight",
        "golden hour sunlight",
        "golden hour light",
        "golden hour",
        "warm sunset glow",
        "sunset glow",
        "warm sunset",
        "warm sunlight",
        "direct sunlight",
        "afternoon sunlight",
        "sunset",
        "sunlight",
        "金色逆光",
        "暖金色逆光",
        "温暖金色夕阳光线",
        "暖金色夕阳光线",
        "金色夕阳光线",
        "夕阳光线",
        "夕阳斜照",
        "夕阳",
        "金色余晖",
        "暖阳",
        "午后阳光",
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
        "夕照",
        "落日",
        "金色余晖",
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

_MIXED_LIGHTING_RE = re.compile(
    r"(?i)(?:\bmixed\s+(?:with|light)\b|\bmix\s+of\b|\bcombined\s+with\b|"
    r"混合|交融|交织|兼有)"
)


def lighting_phrase_present(text: str, phrase: str) -> bool:
    """按英文词边界/中文子串判断提示词中是否出现指定光照短语。"""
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


def lighting_matches(text: str, family: str) -> list[str]:
    """返回提示词命中的指定光照族短语，长短语优先。"""
    phrases = LIGHTING_CONFLICT_FAMILIES.get(family, ())
    return [
        phrase
        for phrase in sorted(phrases, key=len, reverse=True)
        if lighting_phrase_present(text, phrase)
    ]


def is_explicitly_mixed_lighting(text: str) -> bool:
    """提示词是否明确声明混合光（如 natural overcast mixed with golden hour）。"""
    return bool(_MIXED_LIGHTING_RE.search(str(text or "")))


def detect_lighting_conflict(text: str) -> dict[str, list[str]]:
    """检测同一提示词中并存的互斥光照族；显式混合光不视为冲突。"""
    raw = str(text or "")
    if not raw or is_explicitly_mixed_lighting(raw):
        return {}
    matches = {
        family: lighting_matches(raw, family) for family in LIGHTING_CONFLICT_FAMILIES
    }
    present = {family: hits for family, hits in matches.items() if hits}
    return present if len(present) >= 2 else {}


def resolve_kept_lighting_family(
    matches: dict[str, list[str]], source_excerpt: str = ""
) -> str:
    """按命中短语数量与源场景线索选择保留的光照族。"""
    scores = {family: len(hits) for family, hits in matches.items()}
    for family in matches:
        if any(
            lighting_phrase_present(source_excerpt, hint)
            for hint in _LIGHTING_SOURCE_HINTS.get(family, ())
        ):
            scores[family] += 10
    return max(matches, key=lambda family: (scores[family], len(matches[family])))
