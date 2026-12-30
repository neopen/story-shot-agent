"""提示词长度统计与安全缩短规则。"""

from __future__ import annotations

import re

_PROMPT_UNIT_RE = re.compile(r"\b[a-zA-Z]+(?:[-'][a-zA-Z]+)*\b|[\u4e00-\u9fff]")
_PROMPT_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，,。；;！？!?\n])")
_PROMPT_ANCHOR_SUFFIX_RE = re.compile(r"(\s*(?:\[[^\[\]]+\]\s*)+)$")


def count_prompt_units(text: str) -> int:
    """统计提示词长度：英文按单词、中文按字，不计数字与标点。"""
    return len(_PROMPT_UNIT_RE.findall(str(text or "")))


def shorten_prompt_to_limit(text: str, max_length: int) -> str:
    """在计数上限内安全缩短提示词：优先整句裁剪，不追加省略号，保留末尾方括号锚点。"""
    raw = str(text or "")
    if max_length <= 0 or count_prompt_units(raw) <= max_length:
        return raw
    stripped = raw.rstrip()
    anchor_match = _PROMPT_ANCHOR_SUFFIX_RE.search(stripped)
    anchor = anchor_match.group(1) if anchor_match else ""
    body = (
        stripped[: anchor_match.start()].rstrip()
        if anchor_match is not None
        else stripped
    )
    clauses = [part for part in _PROMPT_CLAUSE_SPLIT_RE.split(body) if part]
    while len(clauses) > 1:
        candidate_body = "".join(clauses).rstrip().rstrip("，,。；;、：:")
        candidate = f"{candidate_body}{anchor}" if anchor else candidate_body
        if count_prompt_units(candidate) <= max_length:
            return candidate.strip()
        clauses.pop()
    body = "".join(clauses).rstrip().rstrip("，,。；;、：:")
    result = f"{body}{anchor}" if anchor else body
    while count_prompt_units(result) > max_length and body:
        body = body.rstrip()
        if re.search(r"[A-Za-z0-9]+$", body):
            body = re.sub(r"[A-Za-z0-9]+$", "", body).rstrip()
        else:
            body = body[:-1].rstrip()
        body = body.rstrip("，,。；;、：:")
        result = f"{body}{anchor}" if anchor else body
    return result.strip()
