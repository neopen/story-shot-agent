from penshot.core.domain.script_intent import ScriptFidelityAuditor, build_script_intent
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence


def test_missing_scene_is_blocking():
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_a",
                location="室内",
                elements=[
                    BaseElement(
                        id="e1", type=ElementType.ACTION, sequence=1, content="开门。"
                    )
                ],
            )
        ]
    )
    report = ScriptFidelityAuditor().audit(
        build_script_intent(script), ShotSequence(shots=[])
    )
    assert any(issue.code == "SCRIPT_SCENE_NOT_COVERED" for issue in report.issues)


def test_duplicate_shot_ids_are_blocking():
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_a",
                location="室内",
                elements=[
                    BaseElement(
                        id="e1", type=ElementType.ACTION, sequence=1, content="开门。"
                    )
                ],
            )
        ]
    )
    shot = ShotInfo(id="s1", scene_id="scene_a", description="开门", element_ids=["e1"])
    report = ScriptFidelityAuditor().audit(
        build_script_intent(script), ShotSequence(shots=[shot, shot])
    )
    assert any(issue.code == "DUPLICATE_SHOT_ID" for issue in report.issues)


def test_untraceable_shot_is_reported_as_warning():
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_a",
                location="室内",
                elements=[
                    BaseElement(
                        id="e1", type=ElementType.ACTION, sequence=1, content="开门。"
                    )
                ],
            )
        ]
    )
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="s1", scene_id="scene_a", description="开门", element_ids=["e1"]
            ),
            ShotInfo(
                id="s2",
                scene_id="scene_a",
                description="无来源氛围镜头",
                element_ids=[],
            ),
        ]
    )
    report = ScriptFidelityAuditor().audit(build_script_intent(script), shots)
    issue = next(
        item for item in report.issues if item.code == "SHOT_WITHOUT_SOURCE_TRACE"
    )
    assert issue.severity.value == "warning"
    assert issue.output_refs == ["s2"]


def _degraded_script() -> tuple[ParsedScript, str]:
    """构造“只解析出一条对白”的降级结果，并给出信息量明显更大的原文。"""
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_001",
                location="客厅",
                elements=[
                    BaseElement(
                        id="e1",
                        type=ElementType.DIALOGUE,
                        sequence=1,
                        content="你还没睡？",
                    )
                ],
            )
        ]
    )
    raw_script = (
        "第一场 客厅 夜\n"
        "周宁推开门，走进客厅，看见桌上的信。\n"
        "周宁：你还没睡？\n"
        "林然：我等你很久了。\n" + "灯光昏暗，窗外下着雨。" * 6
    )
    return script, raw_script


def test_parse_coverage_loss_is_blocking_and_caps_score():
    """解析降级吞掉原文时必须阻断，且分数不能被算成接近满分。"""
    script, raw_script = _degraded_script()
    intent = build_script_intent(script, raw_script=raw_script)
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="s1",
                scene_id="scene_001",
                description="空镜。",
                element_ids=["e1"],
            )
        ]
    )

    report = ScriptFidelityAuditor().audit(intent, shots)

    assert report.status == "blocked"
    assert report.content_coverage < 0.5
    issue = next(
        item for item in report.issues if item.code == "SCRIPT_PARSE_COVERAGE_LOW"
    )
    assert issue.severity.value == "blocking"
    assert report.score <= 55.0


def test_missing_scene_does_not_keep_full_score():
    """存在阻断问题时报告分数必须封顶，避免出现“已阻断但 100 分”。"""
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_a",
                location="室内",
                elements=[
                    BaseElement(
                        id="e1", type=ElementType.ACTION, sequence=1, content="开门。"
                    )
                ],
            ),
            SceneInfo(
                id="scene_b",
                location="室外",
                elements=[
                    BaseElement(
                        id="e2", type=ElementType.ACTION, sequence=1, content="关窗。"
                    )
                ],
            ),
        ]
    )
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="s1", scene_id="scene_a", description="开门", element_ids=["e1"]
            )
        ]
    )

    report = ScriptFidelityAuditor().audit(build_script_intent(script), shots)

    assert report.status == "blocked"
    assert report.scene_coverage == 0.5
    assert report.score <= 55.0


def test_inline_spoken_quotes_count_as_raw_dialogue_but_written_notes_do_not():
    raw_script = (
        "下午放学，李明坐在教室里。\n"
        "语文老师走进来，温和地说了句：“去走廊看看吧。”\n"
        "他看到的便利贴上写着：“明天记得带物理作业。”\n"
        "李明点头：“好。”\n"
    )
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_001",
                location="教室",
                elements=[
                    BaseElement(
                        id="e1",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="李明坐在教室里，语文老师走进来，李明点头。",
                    )
                ],
            )
        ]
    )
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="s1",
                scene_id="scene_001",
                description="李明坐在教室里。",
                element_ids=["e1"],
            )
        ]
    )

    intent = build_script_intent(script, raw_script=raw_script)
    report = ScriptFidelityAuditor().audit(intent, shots)

    assert intent.raw_script_dialogue_line_count == 2
    dialogue_loss = next(
        issue for issue in report.issues if issue.code == "SCRIPT_DIALOGUE_LOSS"
    )
    assert dialogue_loss.severity.value == "blocking"
