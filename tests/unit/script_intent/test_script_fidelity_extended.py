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
