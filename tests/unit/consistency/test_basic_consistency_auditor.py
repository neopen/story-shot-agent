from penshot.core.domain.consistency import BasicConsistencyAuditor
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence


def _script():
    return ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_1",
                location="室内",
                elements=[
                    BaseElement(
                        id="e_action",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="林远举起怀表。",
                        character="林远",
                        prop_object="怀表",
                    ),
                ],
            )
        ]
    )


def test_flags_explicit_action_owner_mismatch_and_missing_prop():
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_1",
                scene_id="scene_1",
                description="女人站在门边。",
                main_character="苏婉",
                element_ids=["e_action"],
            )
        ]
    )
    findings = BasicConsistencyAuditor().audit(_script(), shots)
    codes = {finding.code for finding in findings}
    assert "CHARACTER_ACTION_OWNER_MISMATCH" in codes
    assert "SCRIPT_PROP_NOT_VISIBLE_IN_LINKED_SHOT" in codes
    assert all(f.severity.value == "warning" for f in findings)


def test_accepts_matching_actor_and_explicit_prop():
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_1",
                scene_id="scene_1",
                description="林远举起怀表，凝视表盘。",
                main_character="林远",
                element_ids=["e_action"],
            )
        ]
    )
    assert BasicConsistencyAuditor().audit(_script(), shots) == []


def test_ignores_dialogue_speaker_vs_visual_subject():
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_1",
                location="室内",
                elements=[
                    BaseElement(
                        id="e_dialogue",
                        type=ElementType.DIALOGUE,
                        sequence=1,
                        content="快走！",
                        character="林远",
                    ),
                ],
            )
        ]
    )
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_1",
                scene_id="scene_1",
                description="苏婉惊恐回头，画外传来林远的声音。",
                main_character="苏婉",
                element_ids=["e_dialogue"],
            )
        ]
    )
    assert BasicConsistencyAuditor().audit(script, shots) == []
