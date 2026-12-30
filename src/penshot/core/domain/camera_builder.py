"""结构化相机控制构建（M0.4.3 / 0.4.4 景别一致性 / 0.4.7 景别归一）。

由来源镜头景别与片段描述推导相机参数，供支持运镜的目标模型直出。
景别探测顺序为「来源镜头景别 > 最终提示词文本 > 默认值」：来源景别是镜头
计划的事实源，提示词文本只在其缺失时兜底，避免 LLM 改写把中景升级为特写、
把 POV 主观视角吞成 close_up；文本兜底按短语出现位置取最靠前者，保留
POV、极特写等特殊视角（FR-031）。
别名表覆盖 ``ShotType`` 全部值并按长词优先匹配（FR-030）。

0.4.7：``detect_shot_type_from_text`` 与提示词归一共用同一份别名表，
运镜词（``zoom``/``变焦``/``推拉``）不再被识别为景别（FR-106）；
``normalize_prompt_shot_phrase`` 按 ``SHOT_PHRASE_MAP`` 确定性收敛提示词
开头的景别短语，只改景别措辞、不动构图与运动描述（FR-104/105）。
"""

import logging
import re
from functools import lru_cache
from typing import Any

from penshot.core.domain.prompt_converter_models import (
    CameraControl,
    CameraMotion,
)
from penshot.core.domain.shot_models import ShotType

_logger = logging.getLogger(__name__)


def warning(message: str) -> None:
    """发出告警日志（保留模块级入口，供测试替换）。"""
    _logger.warning(message)


DEFAULT_SHOT_TYPE = ShotType.MEDIUM_SHOT.value

# 规范景别短语（FR-105）：值为 (英文短语, 中文短语)，审计与归一共用同一张表
SHOT_PHRASE_MAP: dict[str, tuple[str, str]] = {
    "close_up": ("close-up shot", "特写镜头"),
    "extreme_close_up": ("extreme close-up shot", "极特写镜头"),
    "medium_shot": ("medium shot", "中景镜头"),
    "wide_shot": ("wide shot", "全景镜头"),
    "long_shot": ("long shot", "远景镜头"),
    "two_shot": ("two-shot", "双人镜头"),
    "over_shoulder": ("over-the-shoulder shot", "过肩镜头"),
    "pov": ("POV shot", "主观镜头"),
}

# ``[Style: ...]`` 前缀由风格链路独立渲染，景别归一不得改动其内容
_STYLE_PREFIX_PATTERN = re.compile(r"^\[Style:[^\]]*\]\s*", re.IGNORECASE)
_CJK_PATTERN = re.compile(r"[\u4e00-\u9fff]")

# 来源景别精确别名：归一化（小写、空格/连字符转下划线）后精确匹配
_EXACT_ALIASES: dict[str, str] = {
    "close_up": ShotType.CLOSE_UP.value,
    "closeup": ShotType.CLOSE_UP.value,
    "close": ShotType.CLOSE_UP.value,
    "near": ShotType.CLOSE_UP.value,
    "特写": ShotType.CLOSE_UP.value,
    "近景": ShotType.CLOSE_UP.value,
    "extreme_close_up": ShotType.EXTREME_CLOSE_UP.value,
    "extremecloseup": ShotType.EXTREME_CLOSE_UP.value,
    "极特写": ShotType.EXTREME_CLOSE_UP.value,
    "大特写": ShotType.EXTREME_CLOSE_UP.value,
    "medium_shot": ShotType.MEDIUM_SHOT.value,
    "medium": ShotType.MEDIUM_SHOT.value,
    "中景": ShotType.MEDIUM_SHOT.value,
    "wide_shot": ShotType.WIDE_SHOT.value,
    "wide": ShotType.WIDE_SHOT.value,
    "广角": ShotType.WIDE_SHOT.value,
    "全景": ShotType.WIDE_SHOT.value,
    "long_shot": ShotType.LONG_SHOT.value,
    "long": ShotType.LONG_SHOT.value,
    "远景": ShotType.LONG_SHOT.value,
    "over_shoulder": ShotType.OVER_SHOULDER.value,
    "过肩": ShotType.OVER_SHOULDER.value,
    "pov": ShotType.POV.value,
    "point_of_view": ShotType.POV.value,
    "主观": ShotType.POV.value,
    "第一人称": ShotType.POV.value,
    "two_shot": ShotType.TWO_SHOT.value,
    "双人": ShotType.TWO_SHOT.value,
    "following_shot": ShotType.FOLLOWING_SHOT.value,
    "follow_shot": ShotType.FOLLOWING_SHOT.value,
    "跟拍": ShotType.FOLLOWING_SHOT.value,
    "panorama": ShotType.PANORAMA.value,
    "摇摄": ShotType.PANORAMA.value,
    "全景移动": ShotType.PANORAMA.value,
    "zoom": ShotType.ZOOM.value,
    "变焦": ShotType.ZOOM.value,
    "推拉": ShotType.ZOOM.value,
    "action": ShotType.ACTION.value,
    "动作镜头": ShotType.ACTION.value,
    "moving": ShotType.MOVING.value,
    "移动镜头": ShotType.MOVING.value,
}

# 文本别名（按长度倒序匹配，保证 "extreme close-up" 不被 "close-up" 截胡）
_TEXT_ALIASES: list[tuple[str, str]] = sorted(
    [
        ("extreme close-up", ShotType.EXTREME_CLOSE_UP.value),
        ("extreme close up", ShotType.EXTREME_CLOSE_UP.value),
        ("extreme_close_up", ShotType.EXTREME_CLOSE_UP.value),
        ("极特写", ShotType.EXTREME_CLOSE_UP.value),
        ("大特写", ShotType.EXTREME_CLOSE_UP.value),
        ("medium close-up", ShotType.CLOSE_UP.value),
        ("medium close up", ShotType.CLOSE_UP.value),
        ("over-the-shoulder", ShotType.OVER_SHOULDER.value),
        ("over the shoulder", ShotType.OVER_SHOULDER.value),
        ("over_shoulder", ShotType.OVER_SHOULDER.value),
        ("过肩", ShotType.OVER_SHOULDER.value),
        ("point-of-view", ShotType.POV.value),
        ("point of view", ShotType.POV.value),
        ("following_shot", ShotType.FOLLOWING_SHOT.value),
        ("following shot", ShotType.FOLLOWING_SHOT.value),
        ("follow shot", ShotType.FOLLOWING_SHOT.value),
        ("跟拍", ShotType.FOLLOWING_SHOT.value),
        ("panoramic shot", ShotType.PANORAMA.value),
        ("medium_shot", ShotType.MEDIUM_SHOT.value),
        ("medium shot", ShotType.MEDIUM_SHOT.value),
        ("中景", ShotType.MEDIUM_SHOT.value),
        ("中近景", ShotType.CLOSE_UP.value),
        ("close-up", ShotType.CLOSE_UP.value),
        ("close up", ShotType.CLOSE_UP.value),
        ("close_up", ShotType.CLOSE_UP.value),
        ("closeup", ShotType.CLOSE_UP.value),
        ("特写", ShotType.CLOSE_UP.value),
        ("近景", ShotType.CLOSE_UP.value),
        ("wide_shot", ShotType.WIDE_SHOT.value),
        ("wide shot", ShotType.WIDE_SHOT.value),
        ("全景", ShotType.WIDE_SHOT.value),
        ("广角", ShotType.WIDE_SHOT.value),
        ("long_shot", ShotType.LONG_SHOT.value),
        ("long shot", ShotType.LONG_SHOT.value),
        ("远景", ShotType.LONG_SHOT.value),
        ("two_shot", ShotType.TWO_SHOT.value),
        ("two shot", ShotType.TWO_SHOT.value),
        ("two-shot", ShotType.TWO_SHOT.value),
        ("双人", ShotType.TWO_SHOT.value),
        ("pov", ShotType.POV.value),
        ("主观", ShotType.POV.value),
        ("第一人称", ShotType.POV.value),
        ("panorama", ShotType.PANORAMA.value),
        ("摇摄", ShotType.PANORAMA.value),
        ("全景移动", ShotType.PANORAMA.value),
        ("action shot", ShotType.ACTION.value),
        ("动作镜头", ShotType.ACTION.value),
        ("moving shot", ShotType.MOVING.value),
        ("移动镜头", ShotType.MOVING.value),
    ],
    key=lambda item: len(item[0]),
    reverse=True,
)

_MOTION_KEYWORDS = {
    # 英文按词边界匹配，动词需显式列出变形（pan/pans/panning）：
    # 泛化后缀会重新把“head tilted”这类人物姿态误判为运镜。
    CameraMotion.PAN: ("pan", "pans", "panning", "摇镜", "横向移动"),
    CameraMotion.TILT: ("tilt", "tilts", "tilting", "俯仰", "上下移动"),
    CameraMotion.DOLLY: (
        "dolly in",
        "dolly out",
        "push in",
        "push-in",
        "pull back",
        "pull-back",
        "tracking shot",
        "tracking",
        "camera follow",
        "camera track",
        "camera push",
        "camera pull",
        "follow shot",
        "dolly",
        "dollies",
        "推镜",
        "拉镜",
        "跟拍",
        "镜头跟随",
    ),
    CameraMotion.ZOOM: ("zoom", "zooms", "zooming", "变焦", "推近", "拉远"),
    # “手持”单独出现多指“手里拿着道具”，仅保留明确的运镜表述
    CameraMotion.HANDHELD: ("handheld", "手持镜头", "手持拍摄", "手持晃动", "晃动"),
    CameraMotion.CRANE: ("crane", "升降", "摇臂"),
    CameraMotion.ORBIT: (
        "orbit",
        "orbits",
        "orbiting",
        "镜头环绕",
        "环绕拍摄",
        "环绕镜头",
        "环绕运镜",
        "绕拍",
    ),
}

_ASCII_LETTER_PATTERN = re.compile(r"[A-Za-z]")

# 人物姿态里的 tilt（“tilts his head”“head tilt”）描述的是角色动作，不是运镜；
# 这类命中不得参与运镜冲突判定。
_POSE_TILT_PATTERN = re.compile(
    r"(?<![A-Za-z])(?:head|chin|shoulders?)\s+(?:tilt|tilts|tilting)(?![A-Za-z])"
    r"|(?<![A-Za-z])(?:tilt|tilts|tilting)\s+"
    r"(?:(?:his|her|their|its|my|your|the|a|an)\s+)?(?:head|chin|shoulders?)"
    r"(?![A-Za-z])",
    re.IGNORECASE,
)


@lru_cache(maxsize=64)
def _motion_keyword_pattern(keyword: str) -> "re.Pattern[str]":
    """运镜关键词匹配模式：英文按单词边界，中文按子串

    提示词是英文长句，短词用子串匹配会误命中无关单词
    （``pan`` 命中 ``apartment``/``pants``/``panic``，``tilt`` 命中 ``head tilted``），
    导致伪运镜冲突告警并污染 camera.motion 与时长估算。
    """
    escaped = re.escape(keyword)
    if _ASCII_LETTER_PATTERN.search(keyword):
        return re.compile(rf"(?<![A-Za-z]){escaped}(?![A-Za-z])", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def _is_pose_tilt_match(lowered: str, match: "re.Match[str]") -> bool:
    """判断 tilt 关键词是否落在人物姿态短语内（非运镜）"""
    return any(
        pose.start() <= match.start() and match.end() <= pose.end()
        for pose in _POSE_TILT_PATTERN.finditer(lowered)
    )


def _match_motion_candidates(lowered: str) -> list[tuple[CameraMotion, str]]:
    """收集文本命中的运镜关键词（英文按词边界，中文按子串）"""
    candidates: list[tuple[CameraMotion, str]] = []
    for motion, keywords in _MOTION_KEYWORDS.items():
        for keyword in keywords:
            for match in _motion_keyword_pattern(keyword).finditer(lowered):
                if motion is CameraMotion.TILT and _is_pose_tilt_match(lowered, match):
                    continue
                candidates.append((motion, keyword))
                break
    return candidates


# 方向语义相容的运动族：推镜/拉镜/变焦同属 dolly 族，互相不告警
_MOTION_FAMILIES: dict[CameraMotion, str] = {
    CameraMotion.PAN: "pan",
    CameraMotion.TILT: "tilt",
    CameraMotion.DOLLY: "dolly",
    CameraMotion.ZOOM: "dolly",
    CameraMotion.HANDHELD: "handheld",
    CameraMotion.CRANE: "crane",
    CameraMotion.ORBIT: "orbit",
}

# 提示词明确写死静态时，camera.motion 不应是任何运动族
_STATIC_PROMPT_MARKERS: tuple[str, ...] = (
    "static camera",
    "fixed camera",
    "locked-off",
    "locked off",
    "固定机位",
    "固定镜头",
    "静止镜头",
    "静态镜头",
    "镜头固定",
)

# 判定 static 但文本含明确运镜动词时的自检词（不含已入表词汇）
_STATIC_CONFLICT_MARKERS: tuple[str, ...] = (
    "camera move",
    "camera follow",
    "camera push",
    "camera pull",
    "camera track",
    "镜头移动",
    "镜头跟随",
    "运镜",
)


def _keyword_specificity(keyword: str) -> tuple[int, int]:
    """关键词具体度：多词短语优先于单词，同词数时取更长者"""
    tokens = [part for part in re.split(r"[\s_-]+", keyword.strip()) if part]
    return len(tokens), len(keyword)


def _is_cjk_text(text: str) -> bool:
    """判断文本是否包含中文（用于区分英文段与中英对照段）"""
    return bool(_CJK_PATTERN.search(text or ""))


def _build_phrase_pattern(
    aliases: list[tuple[str, str]], cjk: bool
) -> "re.Pattern[str]":
    """按长词优先把别名编译为正则，英文短语加 ASCII 词边界"""
    phrases = sorted(
        {alias for alias, _ in aliases if _is_cjk_text(alias) == cjk},
        key=len,
        reverse=True,
    )
    if not phrases:
        return re.compile(r"(?!)")
    alternation = "|".join(re.escape(phrase) for phrase in phrases)
    if cjk:
        return re.compile(alternation, re.IGNORECASE)
    return re.compile(rf"(?<![A-Za-z])(?:{alternation})(?![A-Za-z])", re.IGNORECASE)


# 景别别名 -> 归一化景别值；探测与归一共用
_SHOT_ALIAS_TO_TYPE: dict[str, str] = {
    alias: normalized for alias, normalized in _TEXT_ALIASES
}
_EN_SHOT_PATTERN = _build_phrase_pattern(_TEXT_ALIASES, cjk=False)
_ZH_SHOT_PATTERN = _build_phrase_pattern(_TEXT_ALIASES, cjk=True)


def _shot_text_body(text: str | None) -> tuple[str, int]:
    """去掉 ``[Style: ...]`` 前缀并返回（小写正文, 正文在原文中的偏移）。"""
    raw = str(text or "")
    style_prefix = _STYLE_PREFIX_PATTERN.match(raw)
    offset = style_prefix.end() if style_prefix else 0
    return raw[offset:].lower(), offset


def iter_shot_type_mentions(text: str | None) -> list[dict[str, Any]]:
    """列出文本中出现过的全部景别短语及其归一类型。"""
    lowered, offset = _shot_text_body(text)
    if not lowered:
        return []
    mentions: list[dict[str, Any]] = []
    for pattern in (_EN_SHOT_PATTERN, _ZH_SHOT_PATTERN):
        for match in pattern.finditer(lowered):
            mentions.append(
                {
                    "start": offset + match.start(),
                    "end": offset + match.end(),
                    "alias": match.group(0),
                    "shot_type": _SHOT_ALIAS_TO_TYPE.get(match.group(0).lower(), ""),
                }
            )
    mentions.sort(key=lambda item: (item["start"], -(item["end"] - item["start"])))
    return mentions


def detect_shot_type_from_text(text: str | None) -> str:
    """从最终提示词文本探测景别；无法识别返回空串（FR-031/FR-032）

    按短语出现位置优先：只有开头的景别表述才是构图主体，靠后的
    ``close-up`` 不能截胡开头的 ``POV``/``extreme close-up``；
    同一位置按别名长度取更长者。
    质量审查（FR-061）与景别归一（FR-104）复用同一份别名表与匹配顺序，
    保证审计口径与构建口径一致；运镜词不再参与景别判定（FR-106）。
    """
    mentions = iter_shot_type_mentions(text)
    if not mentions:
        return ""
    return str(mentions[0]["shot_type"] or "")


def _find_shot_match(text: str, start: int = 0) -> tuple[int, int, str, bool] | None:
    """从 start 起查找最早的景别短语，返回 (start, end, matched, is_cjk)。"""
    best: tuple[int, int, str, bool] | None = None
    for pattern, is_cjk in ((_EN_SHOT_PATTERN, False), (_ZH_SHOT_PATTERN, True)):
        match = pattern.search(text, start)
        if match is None:
            continue
        candidate = (match.start(), match.end(), match.group(0), is_cjk)
        if (
            best is None
            or candidate[0] < best[0]
            or (candidate[0] == best[0] and candidate[1] > best[1])
        ):
            best = candidate
    return best


def _consume_shot_suffix(text: str, end: int, existing: str, is_cjk: bool) -> int:
    """吃掉景别别名后的 镜头/shot 后缀，避免替换后残留。"""
    if is_cjk:
        if existing.endswith("镜头"):
            return end
        suffix = re.match(r"镜头", text[end:])
        return end + suffix.end() if suffix else end
    if existing.lower().endswith("shot"):
        return end
    suffix = re.match(r"[\s-]+shot\b", text[end:], re.IGNORECASE)
    return end + suffix.end() if suffix else end


def _normalize_paragraph_shot(
    paragraph: str, shot_type: str, en_phrase: str, zh_phrase: str
) -> tuple[str, str | None]:
    """归一单个段落开头的景别短语（含中英混写时的连续双语景别）。

    只在段落起始的景别短语序列上替换，不触碰正文中间作为构图补充的
    ``then a close-up on hands``；同一段落里紧邻的第二个景别短语（如
    ``中景镜头，close-up shot, ...``）也会被同步归一，避免审计只看首个
    短语而漏掉残留冲突。缺景别短语时在段首插入。

    Returns:
        ``(处理后的段落, 实际应用的短语)``；未改动时短语为 None
    """
    if not paragraph.strip():
        return paragraph, None

    is_cjk_paragraph = _is_cjk_text(paragraph)
    text = paragraph
    search_from = len(text) - len(text.lstrip())
    cluster_start: int | None = None
    cluster_end: int | None = None
    first_is_cjk = False
    mention_count = 0
    all_match_target = True

    for _step in range(8):
        match_info = _find_shot_match(text, search_from)
        if match_info is None:
            break
        start, end, existing, is_cjk = match_info
        if cluster_start is not None:
            between = text[search_from:start]
            if not re.fullmatch(r"[\s，,、;；:：/\-]*", between):
                break
        suffix_end = _consume_shot_suffix(text, end, existing, is_cjk)
        if cluster_start is None:
            cluster_start = start
            first_is_cjk = is_cjk
        cluster_end = suffix_end
        mention_count += 1
        existing_type = _SHOT_ALIAS_TO_TYPE.get(existing.lower(), "")
        if existing_type != shot_type:
            all_match_target = False
        search_from = suffix_end

    if cluster_start is None or cluster_end is None:
        target_phrase = zh_phrase if is_cjk_paragraph else en_phrase
        separator = "，" if is_cjk_paragraph else ", "
        return f"{target_phrase}{separator}{paragraph.lstrip()}", target_phrase
    if mention_count == 1 and all_match_target:
        return paragraph, None
    target_phrase = zh_phrase if first_is_cjk else en_phrase
    updated = text[:cluster_start] + target_phrase + text[cluster_end:]
    if updated == text:
        return paragraph, None
    return updated, target_phrase


def normalize_prompt_shot_phrase(prompt: str, shot_type: str) -> tuple[str, str | None]:
    """把提示词开头的景别短语确定性归一为目标景别（FR-104/FR-105）

    - 跳过 ``[Style: ...]`` 前缀，只改第一个段落的开头景别短语；
    - 存在 ``\\n\\n`` 之后的对照段且含中文时，同步归一其中文景别短语；
    - 英文段只插入/替换英文短语，中文段只用中文短语；
    - 目标景别不在 ``SHOT_PHRASE_MAP`` 或为空时跳过，不改写、不告警（FR-106a）。

    Returns:
        ``(归一后的提示词, 实际应用的短语)``；未改动时短语为 None
    """
    target = SHOT_PHRASE_MAP.get(str(shot_type or "").strip())
    if target is None or not prompt:
        return prompt, None

    en_phrase, zh_phrase = target
    prefix = ""
    body = prompt
    prefix_match = _STYLE_PREFIX_PATTERN.match(body)
    if prefix_match:
        prefix = body[: prefix_match.end()]
        body = body[prefix_match.end() :]

    parts = body.split("\n\n")
    applied: str | None = None

    first, applied_phrase = _normalize_paragraph_shot(
        parts[0], str(shot_type).strip(), en_phrase, zh_phrase
    )
    if applied_phrase is not None:
        parts[0] = first
        applied = applied_phrase

    for index in range(1, len(parts)):
        if not _is_cjk_text(parts[index]):
            continue
        normalized, applied_phrase = _normalize_paragraph_shot(
            parts[index], str(shot_type).strip(), en_phrase, zh_phrase
        )
        if applied_phrase is None:
            continue
        parts[index] = normalized
        if applied is None:
            applied = applied_phrase

    if applied is None:
        return prompt, None
    return prefix + "\n\n".join(parts), applied


def normalize_instructions_shot_phrases(instructions: Any) -> list[dict[str, str]]:
    """对指令集内全部片段执行景别归一，返回实际发生改动的片段清单"""
    changes: list[dict[str, str]] = []
    for prompt in getattr(instructions, "fragments", None) or []:
        camera = getattr(prompt, "camera", None)
        if camera is None:
            continue
        shot_type = str(
            getattr(camera, "source_shot_type", "")
            or getattr(camera, "shot_type", "")
            or ""
        ).strip()
        if not shot_type:
            continue

        updated, applied = normalize_prompt_shot_phrase(prompt.prompt, shot_type)
        if applied is None or updated == prompt.prompt:
            continue

        prompt.prompt = updated
        changes.append(
            {
                "fragment_id": str(getattr(prompt, "fragment_id", "")),
                "shot_type": shot_type,
                "applied_phrase": applied,
            }
        )
    return changes


def _normalize_source(shot_type: str | None) -> str:
    """把来源景别归一化为精确匹配键（小写、空格/连字符转下划线）"""
    raw = str(shot_type or "").strip().lower()
    return raw.replace("-", "_").replace(" ", "_")


def _resolve_source(source: str) -> str:
    """解析来源景别：已知别名归一化，未知值保留原文并告警（FR-032/033）"""
    normalized = _EXACT_ALIASES.get(_normalize_source(source))
    if normalized:
        return normalized

    warning(f"未知景别来源，保留原始值: {source}")
    return source


def _normalize_shot_type(
    shot_type: str | None, description: str
) -> tuple[str, str, str]:
    """按「来源景别 > 提示词文本 > 默认值」归一化景别（FR-031~034）

    来源景别是镜头计划的事实源，优先直接采用，避免 LLM 提示词里的
    景别短语把结构化字段升级/降级；仅当来源缺失时才退回提示词文本探测。
    返回 ``(shot_type, source_shot_type, shot_type_raw)``；
    来源景别为已知扩展值时原样输出，完全未知时保留原始值并告警，
    不静默降级为默认景别。
    """
    source_raw = str(shot_type or "").strip()
    source_normalized = _resolve_source(source_raw) if source_raw else ""

    if source_normalized:
        return source_normalized, source_normalized, source_raw

    detected = detect_shot_type_from_text(description)
    if detected:
        return detected, "", source_raw

    return DEFAULT_SHOT_TYPE, "", source_raw


def _warn_static_motion_mismatch(lowered: str) -> None:
    """static 与文本中的明确运镜表述冲突时告警（不静默丢弃）"""
    hits = [marker for marker in _STATIC_CONFLICT_MARKERS if marker in lowered]
    if hits:
        warning(
            "运镜判定为 static，但文本含明确运动表述: " + ", ".join(sorted(set(hits)))
        )


def _detect_motion(description: str) -> tuple[CameraMotion, float]:
    """从描述推断运镜方式与强度

    同一文本命中多个运动族时，按“多词短语 > 单词、长词 > 短词”取最具体者，
    并仅对跨运动族的冲突词告警；同族（如 pull-back 与 zoom）不构成冲突。
    """
    lowered = (description or "").lower()
    candidates = _match_motion_candidates(lowered)
    if not candidates:
        _warn_static_motion_mismatch(lowered)
        return CameraMotion.STATIC, 0.2

    motion, keyword = candidates[0]
    for candidate_motion, candidate_keyword in candidates[1:]:
        if _keyword_specificity(candidate_keyword) > _keyword_specificity(keyword):
            motion, keyword = candidate_motion, candidate_keyword

    conflicting = sorted(
        {
            item.value
            for item, _ in candidates
            if _MOTION_FAMILIES.get(item) != _MOTION_FAMILIES.get(motion)
        }
    )
    if conflicting:
        warning(
            f"运镜关键词冲突: 按具体短语取 {motion.value}"
            f"（命中 {keyword}），同时出现 {', '.join(conflicting)}"
        )

    intensity = 0.6 if motion == CameraMotion.HANDHELD else 0.4
    return motion, intensity


def detect_motion_from_text(text: str) -> tuple[CameraMotion | None, str]:
    """从文本探测最具体的运镜方式，返回 ``(运镜, 命中关键词)``

    与 ``_detect_motion`` 共用词表与具体度排序，但不再默认 static：
    未命中时返回 ``(None, "")``，便于区分“没写运镜”和“明确写静态”。
    """
    lowered = (text or "").lower()
    candidates = _match_motion_candidates(lowered)
    if not candidates:
        return None, ""
    motion, keyword = candidates[0]
    for candidate_motion, candidate_keyword in candidates[1:]:
        if _keyword_specificity(candidate_keyword) > _keyword_specificity(keyword):
            motion, keyword = candidate_motion, candidate_keyword
    return motion, keyword


def _normalize_motion(motion: Any) -> CameraMotion | None:
    """把 CameraMotion / 字符串归一为枚举；未知值返回 None"""
    if isinstance(motion, CameraMotion):
        return motion
    text = str(motion or "").strip().lower()
    if not text:
        return None
    try:
        return CameraMotion(text)
    except ValueError:
        return None


def check_motion_consistency(text: str, motion: Any) -> tuple[str, str] | None:
    """反向校验 camera.motion 与最终提示词运镜表述（0.4.5 任务 5）

    - 提示词没写运镜、motion=static：一致，不告警；
    - 提示词写死 static/fixed camera，但 motion 是运动族：warning；
    - 提示词命中运镜、motion 是相容族（push-in ≈ dolly ≈ zoom）：不告警；
    - 提示词命中运镜、motion 是不同族：warning；
    - 提示词没写运镜、motion 是运动族：info（仅提示，不记违规）。

    Returns:
        ``(level, message)``，level 为 ``warning`` / ``info``；无需提示返回 None
    """
    declared = _normalize_motion(motion)
    if declared is None:
        return None

    detected, keyword = detect_motion_from_text(text)
    lowered = (text or "").lower()
    static_hits = _static_prompt_hits(text, lowered)
    if detected is None:
        if declared == CameraMotion.STATIC:
            return None
        if static_hits:
            return (
                "warning",
                (
                    f"camera.motion={declared.value} 但提示词明确写为静止镜头"
                    f"（{'/'.join(static_hits)}）"
                ),
            )
        return (
            "info",
            f"camera.motion={declared.value} 但提示词未出现运镜表述",
        )

    if declared == CameraMotion.STATIC:
        return (
            "warning",
            f"camera.motion=static 但提示词含运镜表述「{keyword}」",
        )
    if static_hits:
        return (
            "warning",
            (
                f"提示词同时包含静止镜头表述（{'/'.join(static_hits)}）"
                f"与运镜「{keyword}」（{detected.value}），表述自相矛盾"
            ),
        )
    if _MOTION_FAMILIES.get(declared) == _MOTION_FAMILIES.get(detected):
        return None
    return (
        "warning",
        (
            f"camera.motion={declared.value} 与提示词运镜「{keyword}」"
            f"（{detected.value}）不一致"
        ),
    )


def _static_prompt_hits(text: str, lowered: str | None = None) -> list[str]:
    """收集提示词中的静止镜头标记，区分英文词边界与中文子串。"""
    source = lowered if lowered is not None else (text or "").lower()
    hits: list[str] = []
    for marker in _STATIC_PROMPT_MARKERS:
        if _ASCII_LETTER_PATTERN.search(marker):
            if _motion_keyword_pattern(marker).search(source):
                hits.append(marker)
        elif marker in (text or ""):
            hits.append(marker)
    return hits


def strip_conflicting_static_phrases(text: str, motion: Any) -> tuple[str, list[str]]:
    """运动镜头下移除提示词中的静止镜头表述，消除提示词内部自相矛盾。"""
    declared = _normalize_motion(motion)
    raw = str(text or "")
    if declared is None or declared == CameraMotion.STATIC or not raw:
        return raw, []
    hits = _static_prompt_hits(raw)
    if not hits:
        return raw, []
    updated = raw
    for marker in sorted(hits, key=len, reverse=True):
        if _ASCII_LETTER_PATTERN.search(marker):
            pattern = re.compile(
                rf"(?<![A-Za-z]){re.escape(marker)}(?![A-Za-z])"
                rf"(?:\s+with\s+(?:subtle\s+)?(?:drift|movement|shake|wobble))?",
                re.IGNORECASE,
            )
        else:
            pattern = re.compile(
                rf"{re.escape(marker)}"
                rf"(?:带(?:轻微|细微|缓慢)?(?:漂移|移动|晃动))?"
            )
        updated = pattern.sub("", updated)
    updated = re.sub(r"[ \t]{2,}", " ", updated)
    updated = re.sub(r"[ \t]*,[ \t]*(?=[,，。；;])", "", updated)
    updated = re.sub(r"(,[ \t]*)+", ", ", updated)
    updated = re.sub(r"([，。；;])(?:[ \t]*[,，])+", r"\1", updated)
    updated = re.sub(r"([，,])[ \t]*(?=[，。；;])", "", updated)
    updated = re.sub(r"[,，][ \t]*(?=\n)", "", updated)
    updated = updated.strip(" ,，")
    return updated, hits


def repair_motion_conflict(text: str, motion: Any) -> tuple[CameraMotion, str] | None:
    """运镜冲突的确定性修复：按提示词里的具体短语收敛 camera.motion

    只处理可判定的一侧：提示词明确写了运镜或静止镜头时，结构化运镜跟随该具体
    短语；无法判定时返回 None，交给人工处理。

    Returns:
        ``(修复后的运镜, 修复说明)``；无需或无法修复时返回 None
    """
    declared = _normalize_motion(motion)
    if declared is None:
        return None

    detected, keyword = detect_motion_from_text(text)
    lowered = (text or "").lower()

    if detected is not None:
        if declared != CameraMotion.STATIC and (
            _MOTION_FAMILIES.get(declared) == _MOTION_FAMILIES.get(detected)
        ):
            return None
        return (
            detected,
            f"运镜冲突取具体短语: {declared.value} -> {detected.value}（命中 {keyword}）",
        )

    if declared == CameraMotion.STATIC:
        return None
    static_hits = [marker for marker in _STATIC_PROMPT_MARKERS if marker in lowered]
    if not static_hits:
        return None
    return (
        CameraMotion.STATIC,
        (
            "运镜冲突取具体短语: "
            f"{declared.value} -> static（提示词写为 {'/'.join(static_hits)}）"
        ),
    )


def build_camera_control(
    description: str, shot_type: str | None = None
) -> CameraControl:
    """构建片段的结构化相机控制参数"""
    normalized, source_normalized, source_raw = _normalize_shot_type(
        shot_type, description
    )
    motion, intensity = _detect_motion(description)
    return CameraControl(
        shot_type=normalized,
        source_shot_type=source_normalized,
        shot_type_raw=source_raw,
        motion=motion,
        intensity=intensity,
        rack_focus=normalized == ShotType.CLOSE_UP.value,
        fps=24,
        shutter_angle=180.0,
    )
