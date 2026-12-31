"""连续性误报回归：来自 logs/penshot_2026-12-15.log 的真实剧本。

1. 动作断裂：走 -> 看 -> 走 属于正常叙事，观察类动作与任何动作相容；
2. 道具变化：隔着其他出场节拍的持有道具更换（餐盒 -> 手机）不是断裂；
3. 配色漂移：蓝/blue 同族、颜色罗列（多色列举）不构成漂移。
"""

from types import SimpleNamespace

from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssueType,
)
from penshot.core.domain.script_models import ElementType


def _shot(shot_id: str, description: str, character: str = "陈默"):
    return SimpleNamespace(
        id=shot_id, description=description, main_character=character
    )


def _action_issues(descriptions: list[str]):
    checker = ContinuityGuardianChecker()
    shots = SimpleNamespace(
        shots=[
            _shot(f"shot_{index:03d}", text)
            for index, text in enumerate(descriptions, start=1)
        ]
    )
    result = ContinuityCheckResult()
    checker.check_action_continuity({"shot_sequence": shots}, result)
    return result.issues_by_type.get(ContinuityIssueType.ACTION_BREAK.value) or []


def test_walk_look_walk_is_not_action_break():
    """走 -> 看 -> 走 是正常动作推进，不是断裂"""
    issues = _action_issues(
        [
            "陈默提着餐盒走上六楼，脚步在楼道里回响",
            "陈默停在门前，抬头看向门缝里漏出的光",
            "陈默继续往前走，绕到沙发正面",
        ]
    )

    assert issues == []


def test_action_change_without_gaze_is_still_reported():
    """不含观察类动作的真实动作切换仍需上报"""
    issues = _action_issues(["陈默走上六楼", "陈默在台阶上坐下"])

    assert issues


def _prop_element(elem_id, content, prop, sequence, character="陈默"):
    return SimpleNamespace(
        id=elem_id,
        type=ElementType.ACTION,
        character=character,
        content=content,
        prop_object=prop,
        sequence=sequence,
    )


def test_prop_change_across_intervening_beats_is_not_reported():
    """提着餐盒 -> 查看门口 -> 掏出手机：中间有出场节拍，不算持有道具变化"""
    parsed = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                id="scene_001",
                elements=[
                    _prop_element(
                        "elem_001", "外卖员陈默提着一份餐盒爬上六楼", "餐盒", 1
                    ),
                    _prop_element(
                        "elem_002", "他停在604门前，门缝里透出一线昏黄的光", None, 2
                    ),
                    _prop_element("elem_003", "他按下门铃，又敲了三下门", None, 3),
                    _prop_element(
                        "elem_004",
                        "只见那人手里还攥着一个已经停止录制的手机",
                        "手机",
                        4,
                    ),
                ],
            )
        ]
    )
    result = ContinuityCheckResult()

    ContinuityGuardianChecker().check_prop_continuity({"parsed_script": parsed}, result)

    assert not result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value)


def _color_issues(prompts: list[str]):
    checker = ContinuityGuardianChecker()
    result = ContinuityCheckResult()
    for index, prompt in enumerate(prompts):
        checker._check_character_appearance_continuity(
            "陈默", prompt, index, f"frag_{index:03d}", result
        )
    return result.issues_by_type.get(ContinuityIssueType.COLOR_INCONSISTENT.value) or []


def test_bilingual_same_color_is_not_drift():
    """blue 与 蓝 属于同一颜色族，不是配色漂移"""
    issues = _color_issues(
        [
            "medium shot, wearing a blue raincoat",
            "medium shot, wearing a 蓝色 raincoat",
        ]
    )

    assert issues == []


def test_broad_color_list_is_not_drift():
    """片段把多种颜色罗列出来时不代表确定的服装配色，不做漂移判定"""
    issues = _color_issues(
        [
            "medium shot, wearing a blue raincoat",
            (
                "medium shot, wearing a black raincoat, cyan gray green yellow, "
                "深色 灰 绿 青 黄 黑"
            ),
        ]
    )

    assert issues == []


def test_specific_color_change_still_reported():
    """具体颜色确实改变时仍需上报"""
    issues = _color_issues(
        [
            "medium shot, wearing a blue raincoat",
            "medium shot, wearing a white raincoat",
        ]
    )

    assert issues


def test_corridor_word_does_not_trigger_walk_action_break():
    """“走廊/跑道”等复合词中的动作字不应被识别成行走/奔跑动作。"""
    issues = _action_issues(
        [
            "张晨抱着篮球跑来，两人并肩站在走廊前",
            "张晨笑容灿烂，夕阳透过走廊窗户洒在两人身上",
        ]
    )

    assert issues == []
