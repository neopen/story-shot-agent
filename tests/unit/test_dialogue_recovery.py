from penshot.agents.script_parser.agent import ScriptParserAgent
from penshot.agents.script_parser.dialogue_recovery import restore_spoken_dialogues
from penshot.agents.script_parser.llm_script_parser import LLMScriptParser
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.quality_enums import RuleType
from penshot.core.domain.quality_models import BasicViolation
from penshot.core.domain.script_models import (
    BaseElement,
    CharacterInfo,
    ElementType,
    ParsedScript,
    SceneInfo,
    ScriptType,
)


def _script_with_embedded_dialogue() -> ParsedScript:
    return ParsedScript(
        title="记忆墙上的痕迹",
        characters=[
            CharacterInfo(name="李明", gender="男", role="主角"),
            CharacterInfo(name="语文老师", gender="女", role="配角"),
            CharacterInfo(name="张晨", gender="男", role="配角"),
        ],
        scenes=[
            SceneInfo(
                id="scene_001",
                location="教室",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content=(
                            "语文老师走进来，看穿了他的心思，温和地说了句："
                            "“痕迹不一定非得写在纸上，去走廊看看吧。”"
                        ),
                        character="语文老师",
                    ),
                    BaseElement(
                        id="elem_002",
                        type=ElementType.SCENE,
                        sequence=2,
                        content=(
                            "他忽然看到一张便利贴，字迹工整：“明天记得带物理作业。——给张晨”"
                        ),
                    ),
                    BaseElement(
                        id="elem_003",
                        type=ElementType.ACTION,
                        sequence=3,
                        content="张晨抱着篮球跑来，一把搂住他肩膀：“明天最后一场球赛，来不来？”",
                        character="张晨",
                    ),
                    BaseElement(
                        id="elem_004",
                        type=ElementType.ACTION,
                        sequence=4,
                        content="李明终于也笑了，用力点了点头：“好。”",
                        character="李明",
                    ),
                ],
            )
        ],
    )


def test_restore_spoken_dialogues_splits_actions_and_keeps_written_notes():
    script = _script_with_embedded_dialogue()

    recovered = restore_spoken_dialogues(script)

    assert recovered == 3
    elements = script.scenes[0].elements
    dialogues = [
        element for element in elements if element.type == ElementType.DIALOGUE
    ]
    assert [(element.character, element.content) for element in dialogues] == [
        ("语文老师", "痕迹不一定非得写在纸上，去走廊看看吧。"),
        ("张晨", "明天最后一场球赛，来不来？"),
        ("李明", "好。"),
    ]
    written_note = next(element for element in elements if element.id == "elem_002")
    assert written_note.type == ElementType.SCENE
    assert "明天记得带物理作业。——给张晨" in written_note.content
    teacher_action = next(element for element in elements if element.id == "elem_001")
    assert teacher_action.type == ElementType.ACTION
    assert "去走廊看看吧" not in teacher_action.content
    assert [element.sequence for element in elements] == list(
        range(1, len(elements) + 1)
    )
    assert len({element.id for element in elements}) == len(elements)
    assert all(element.id.startswith("elem_") for element in elements)
    assert restore_spoken_dialogues(script) == 0


def test_llm_parser_recovers_dialogue_without_extra_reflection_call():
    parser = LLMScriptParser(None, ShotConfig())
    calls: list[str] = []
    payload = {
        "title": "记忆墙上的痕迹",
        "characters": [
            {"name": "李明", "gender": "男", "role": "主角"},
            {"name": "语文老师", "gender": "女", "role": "配角"},
        ],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室",
                "description": "语文老师走进教室。",
                "elements": [
                    {
                        "id": "elem_001",
                        "type": "action",
                        "sequence": 1,
                        "duration": 3.0,
                        "character": "语文老师",
                        "content": (
                            "语文老师走进来，温和地说了句："
                            "“痕迹不一定非得写在纸上，去走廊看看吧。”"
                        ),
                    },
                    {
                        "id": "elem_002",
                        "type": "scene",
                        "sequence": 2,
                        "duration": 3.0,
                        "content": "他看到的便利贴上写着：“明天记得带物理作业。”",
                    },
                ],
            }
        ],
    }

    def fake_call(system_prompt, user_prompt, max_retries=2):
        calls.append(user_prompt)
        return payload

    parser._call_llm_parse_with_retry = fake_call
    script = parser.parser(
        "语文老师走进来，温和地说了句：“痕迹不一定非得写在纸上，去走廊看看吧。”",
        ScriptType.NATURAL_LANGUAGE,
        None,
        None,
    )

    assert len(calls) == 1
    elements = script.scenes[0].elements
    dialogues = [
        element for element in elements if element.type == ElementType.DIALOGUE
    ]
    assert len(dialogues) == 1
    assert dialogues[0].character == "语文老师"
    assert dialogues[0].content == "痕迹不一定非得写在纸上，去走廊看看吧。"
    assert script.stats["dialogue_count"] == 1
    note = next(element for element in elements if element.id == "elem_002")
    assert "明天记得带物理作业" in note.content


def test_collect_structure_issues_flags_missing_spoken_dialogue():
    script = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_001",
                location="教室",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="李明坐在教室里。",
                    )
                ],
            )
        ]
    )

    issues = LLMScriptParser._collect_structure_issues(
        script, "李明坐在教室里。\n语文老师走进来，温和地说：“去走廊看看吧。”"
    )

    assert any("口头对白" in issue and "dialogue" in issue for issue in issues)


def test_detect_parse_issues_anchors_dialogue_missing_to_first_element():
    agent = ScriptParserAgent(llm=None, config=ShotConfig(enable_llm=False))
    script = ParsedScript(
        characters=[CharacterInfo(name="语文老师", gender="女", role="配角")],
        scenes=[
            SceneInfo(
                id="scene_001",
                location="教室",
                elements=[
                    BaseElement(
                        id="elem_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        character="语文老师",
                        content="语文老师走进来，温和地说：“去走廊看看吧。”",
                    )
                ],
            )
        ],
    )

    issues = agent.detect_parse_issues(
        script, "语文老师走进来，温和地说：“去走廊看看吧。”"
    )

    missing = next(issue for issue in issues if issue.issue_code == "DIALOGUE_MISSING")
    assert missing.fragment_id == "elem_001"


def test_script_parser_repair_restores_dialogue_for_missing_issue():
    agent = ScriptParserAgent(llm=None, config=ShotConfig(enable_llm=False))
    script = _script_with_embedded_dialogue()
    issue = BasicViolation.create_violation(
        RuleType.DIALOGUE_MISSING,
        severity="major",
    )

    repaired = agent.repair_script(script, [issue], "original")

    assert repaired.stats["dialogue_count"] == 3
    assert any(
        "恢复对白" in action
        for action in repaired.metadata["repair_history"][-1]["actions"]
    )
