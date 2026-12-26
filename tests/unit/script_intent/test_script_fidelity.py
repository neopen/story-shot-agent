from penshot.core.domain.script_intent import ScriptFidelityAuditor, build_script_intent
from penshot.core.domain.script_models import (
    BaseElement,
    ElementType,
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence


def _script():
    return ParsedScript(
        metadata={"script_id": "demo"},
        title="深夜来电",
        scenes=[
            SceneInfo(
                id="scene_001",
                location="公寓客厅",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="林然拿起手机。",
                        character="林然",
                    ),
                    BaseElement(
                        id="elem_002",
                        type=ElementType.DIALOGUE,
                        sequence=2,
                        content="是我。",
                        character="林然",
                    ),
                    BaseElement(
                        id="elem_003",
                        type=ElementType.ACTION,
                        sequence=3,
                        content="林然放下手机。",
                        character="林然",
                    ),
                ],
            )
        ],
    )


def test_builder_preserves_source_ids_and_dialogue_speaker():
    intent = build_script_intent(_script())
    assert intent.script_id == "demo"
    assert intent.source_element_ids == ["elem_001", "elem_002", "elem_003"]
    assert intent.dialogues[0].speaker == "林然"
    assert intent.dialogues[0].text == "是我。"


def test_auditor_reports_missing_dialogue_as_blocking():
    intent = build_script_intent(_script())
    sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="林然拿起手机。",
                element_ids=["elem_001"],
                main_character="林然",
            )
        ]
    )
    report = ScriptFidelityAuditor().audit(intent, sequence)
    assert report.status == "blocked"
    assert report.dialogue_coverage == 0
    assert {issue.code for issue in report.issues} >= {
        "SCRIPT_DIALOGUE_NOT_COVERED",
        "SCRIPT_EVENT_NOT_COVERED",
    }


def test_auditor_warns_when_dialogue_speaker_and_visual_lead_differ():
    intent = build_script_intent(_script())
    sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="陈默接听电话，林然画外音。",
                element_ids=["elem_001", "elem_002", "elem_003"],
                main_character="陈默",
            )
        ]
    )
    report = ScriptFidelityAuditor().audit(intent, sequence)
    assert report.status == "review_required"
    assert any(
        issue.code == "DIALOGUE_SPEAKER_REVIEW_REQUIRED" for issue in report.issues
    )
    assert report.blocking_count == 0


def test_auditor_reports_unknown_source_reference():
    intent = build_script_intent(_script())
    sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="镜头。",
                element_ids=["elem_001", "old_elem_999"],
            )
        ]
    )
    report = ScriptFidelityAuditor().audit(intent, sequence)
    assert any(
        issue.code == "UNKNOWN_SOURCE_ELEMENT_REFERENCE" for issue in report.issues
    )
