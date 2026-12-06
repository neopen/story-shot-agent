"""M2 窗口规划验证：从零规划、跨窗口编号、跨块连续性。"""

from __future__ import annotations

import pytest

import penshot
from penshot.core.domain.planning import SceneRange
from penshot.engine.community import CommunityPlanningError

SCRIPT = """INT. 咖啡馆 - 日
林夏坐在窗边读书，阳光落在书页上。
林夏：这本书真有意思。

EXT. 街道 - 日
林夏走出咖啡馆，风把书页吹得翻动。
林夏：风太大了。

EXT. 公园 - 黄昏
一个老人坐在长椅上喂鸽子。
老人：今天的鸽子真多。

EXT. 街道 - 夜
林夏抱着书快步走过路灯。
林夏：得快点回家。

INT. 家 - 夜
林夏把书放在桌上，关掉台灯。
林夏：终于到家了。
"""


def _long_absence_script(scene_count: int = 12) -> str:
    """林夏在第 1 场和第 12 场出现，中间缺席 10 个场景。"""
    lines = []
    for index in range(1, scene_count + 1):
        lines.append(f"INT. 地点{index} - 日")
        speaker = "林夏" if index in (1, scene_count) else "路人"
        lines.append(f"{speaker}：这是第{index}场。")
        lines.append("")
    return "\n".join(lines)


def test_window_plan_from_scratch():
    plan = penshot.plan(
        SCRIPT,
        scene_range=SceneRange(start_index=1, end_index=3, id_prefix="w1_"),
    )

    assert [scene.scene_id for scene in plan.scenes] == ["scene_002", "scene_003"]
    assert plan.shots
    assert all(shot.shot_id.startswith("w1_shot_") for shot in plan.shots)
    assert all(
        fragment.fragment_id.startswith("w1_frag_") for fragment in plan.fragments
    )
    fragment_ids = {fragment.fragment_id for fragment in plan.fragments}
    assert all(prompt.target_id in fragment_ids for prompt in plan.prompts)

    window = plan.extensions["penshot.window"]
    assert window["start_index"] == 1
    assert window["end_index"] == 3
    assert window["scene_ids"] == ["scene_002", "scene_003"]
    assert window["content_scope"] == "window"
    assert "scene_001" not in plan.script.content
    assert "scene_004" not in plan.script.content
    assert "街道" in plan.script.content
    assert "公园" in plan.script.content


def test_window_ids_collide_without_prefix():
    left = penshot.plan(SCRIPT, scene_range=SceneRange(0, 2))
    right = penshot.plan(SCRIPT, scene_range=SceneRange(2, 5))

    assert {shot.shot_id for shot in left.shots} & {
        shot.shot_id for shot in right.shots
    }
    assert {fragment.fragment_id for fragment in left.fragments} & {
        fragment.fragment_id for fragment in right.fragments
    }


def test_window_ids_are_unique_with_prefix():
    left = penshot.plan(SCRIPT, scene_range=SceneRange(0, 2, id_prefix="a_"))
    right = penshot.plan(SCRIPT, scene_range=SceneRange(2, 5, id_prefix="b_"))

    assert not (
        {shot.shot_id for shot in left.shots} & {shot.shot_id for shot in right.shots}
    )
    assert not (
        {fragment.fragment_id for fragment in left.fragments}
        & {fragment.fragment_id for fragment in right.fragments}
    )


def test_cross_window_long_absence_is_detected_with_context():
    script = _long_absence_script()
    full = penshot.plan(script, pipeline="native")
    first = penshot.plan(
        script,
        scene_range=SceneRange(0, 3, id_prefix="ca_"),
        pipeline="native",
    )
    context = first.extensions["penshot.continuity"]
    second = penshot.plan(
        script,
        scene_range=SceneRange(3, 9, id_prefix="cb_"),
        continuity_context=context,
        pipeline="native",
    )
    context = second.extensions["penshot.continuity"]
    third = penshot.plan(
        script,
        scene_range=SceneRange(9, 12, id_prefix="cc_"),
        continuity_context=context,
        pipeline="native",
    )

    assert "CHARACTER_DISAPPEAR" in {issue.code for issue in full.continuity.issues}
    assert "CHARACTER_DISAPPEAR" not in {
        issue.code for issue in first.continuity.issues
    }
    assert "CHARACTER_DISAPPEAR" not in {
        issue.code for issue in second.continuity.issues
    }
    third_issues = [
        issue
        for issue in third.continuity.issues
        if issue.code == "CHARACTER_DISAPPEAR"
    ]
    assert third_issues and "林夏" in third_issues[0].message
    assert third.extensions["penshot.continuity"]["characters"]["林夏"][
        "appearance_scenes"
    ] == [1, 12]


def test_window_requires_explicit_scene_headings():
    script = "第一段内容。\n\n第二段内容。\n\n第三段内容。"

    with pytest.raises(CommunityPlanningError):
        penshot.plan(script, scene_range=SceneRange(0, 1))


def test_scene_range_rejects_invalid_bounds():
    with pytest.raises(ValueError):
        SceneRange(start_index=2, end_index=2)
    with pytest.raises(ValueError):
        SceneRange(start_index=-1)
    with pytest.raises(ValueError):
        SceneRange(id_prefix="a b")
