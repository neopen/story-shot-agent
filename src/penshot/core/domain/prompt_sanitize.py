"""提示词确定性清洗：移除模型误写入的示例角色参数。"""

from __future__ import annotations

import re

_CHARACTER_ID_TOKEN_RE = re.compile(
    r"(?i)(?:[,，;；]\s*)?"
    r"(?:character_id|character\s+id|角色\s*ID)\s*[:=：]?\s*[A-Za-z][A-Za-z0-9_-]*"
)


def strip_character_id_tokens(text: str) -> tuple[str, list[str]]:
    """移除 prompt 中的 character_id/角色ID 参数，避免示例 ID 污染角色锚点。"""
    source = text or ""
    removed: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        removed.append(match.group(0).strip(" ,，;；"))
        return ""

    updated = _CHARACTER_ID_TOKEN_RE.sub(_replace, source)
    if not removed:
        return source, []
    updated = re.sub(r"[ \t]{2,}", " ", updated)
    updated = re.sub(r"([,，])\s*(?=[,，。；;])", "", updated)
    updated = re.sub(r"\s+([,，。；;])", r"\1", updated)
    return updated.strip(" ,，;；"), removed


__all__ = ["strip_character_id_tokens"]
