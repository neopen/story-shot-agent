"""用规则场景边界补齐 LLM 解析结果的行号与标题标记。

LLM 只返回结构化场景，不提供原文位置。这里按显式场景标题做对齐：
标题数与场景数一致时一一对应；多出一个场景时把标题前的内容作为开场场景。
无法可靠对齐时保持原样，由窗口规划按"缺少标题"拒绝。
"""

from __future__ import annotations

from .rule_parser.rule_parser_engine import RuleParserEngine
from .script_parser_models import ParsedScript


def fill_scene_metadata(parsed: ParsedScript, script_text: object) -> ParsedScript:
    """回填场景的 line_start / line_end / has_heading。"""
    if not isinstance(script_text, str) or not parsed.scenes:
        return parsed
    if all(scene.line_start is not None for scene in parsed.scenes):
        return parsed

    spans = RuleParserEngine().scene_spans(script_text)
    headings = [span for span in spans if span[2]]
    if not headings:
        return parsed

    if len(parsed.scenes) == len(headings):
        aligned = headings
    elif (
        len(parsed.scenes) == len(headings) + 1
        and headings[0][0] > 0
    ):
        aligned = [(0, headings[0][0], False), *headings]
    else:
        return parsed

    scenes = [
        scene.model_copy(
            update={
                "line_start": start,
                "line_end": end,
                "has_heading": heading,
            }
        )
        for scene, (start, end, heading) in zip(parsed.scenes, aligned)
    ]
    return parsed.model_copy(update={"scenes": scenes})
