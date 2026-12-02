"""LLM 解析结果的场景元数据补齐测试。"""

from __future__ import annotations

from penshot.engine.community.pipeline import NativeCommunityPipeline
from penshot.core.domain.planning import SceneRange
from penshot.neopen.agent.script_parser.scene_metadata import fill_scene_metadata
from penshot.neopen.agent.script_parser.script_parser_models import (
    ParsedScript,
    SceneInfo,
)

SCRIPT = """INT. 咖啡馆 - 日
林夏坐着读书。

EXT. 街道 - 日
林夏走出咖啡馆。
"""

PREAMBLE_SCRIPT = """# 测试剧本

INT. 咖啡馆 - 日
林夏坐着读书。

EXT. 街道 - 日
林夏走出咖啡馆。
"""


def _scene(scene_id: str) -> SceneInfo:
    return SceneInfo(id=scene_id, location="某地", elements=[])


def _text(script: str, scene: SceneInfo) -> str:
    lines = script.splitlines()
    return "\n".join(lines[scene.line_start : scene.line_end])


def test_fill_scene_metadata_aligns_headings():
    parsed = ParsedScript(scenes=[_scene("scene_001"), _scene("scene_002")])

    filled = fill_scene_metadata(parsed, SCRIPT)

    first, second = filled.scenes
    assert first.has_heading and second.has_heading
    assert first.line_start == 0
    assert second.line_start == 3
    assert "咖啡馆" in _text(SCRIPT, first)
    assert "街道" not in _text(SCRIPT, first)
    assert "街道" in _text(SCRIPT, second)


def test_fill_scene_metadata_treats_preamble_as_opening_scene():
    parsed = ParsedScript(
        scenes=[_scene("scene_001"), _scene("scene_002"), _scene("scene_003")]
    )

    filled = fill_scene_metadata(parsed, PREAMBLE_SCRIPT)

    first, second, third = filled.scenes
    assert not first.has_heading
    assert first.line_start == 0
    assert "测试剧本" in _text(PREAMBLE_SCRIPT, first)
    assert second.has_heading and third.has_heading
    assert second.line_start == 2


def test_fill_scene_metadata_skips_unreliable_alignment():
    parsed = ParsedScript(scenes=[_scene("scene_001")])

    filled = fill_scene_metadata(parsed, SCRIPT)

    assert filled.scenes[0].line_start is None
    assert filled.scenes[0].has_heading is False


def test_fill_scene_metadata_skips_scripts_without_headings():
    script = "第一段。\n\n第二段。"
    parsed = ParsedScript(scenes=[_scene("scene_001")])

    filled = fill_scene_metadata(parsed, script)

    assert filled.scenes[0].line_start is None


def test_filled_llm_scenes_can_build_a_window():
    parsed = ParsedScript(scenes=[_scene("scene_001"), _scene("scene_002")])
    filled = fill_scene_metadata(parsed, SCRIPT)

    window_parsed, window, window_text = NativeCommunityPipeline._select_window(
        filled, SCRIPT, SceneRange(start_index=1, end_index=2)
    )

    assert [scene.id for scene in window_parsed.scenes] == ["scene_002"]
    assert window["content_scope"] == "window"
    assert "街道" in window_text
    assert "林夏坐着读书" not in window_text


def test_fill_scene_metadata_keeps_existing_metadata():
    parsed = ParsedScript(scenes=[_scene("scene_001")])
    parsed.scenes[0].line_start = 1
    parsed.scenes[0].line_end = 2
    parsed.scenes[0].has_heading = True

    filled = fill_scene_metadata(parsed, SCRIPT)

    assert filled.scenes[0].line_start == 1
    assert filled.scenes[0].line_end == 2
