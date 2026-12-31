"""道具结构化解析测试：LLM 输出、规则推断与下游消费。"""

import logging
from types import SimpleNamespace

from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssueType,
)
from penshot.agents.script_parser.agent import build_contract_from_parsed
from penshot.agents.script_parser.base_script_parser import BaseScriptParser
from penshot.agents.script_parser.rule_parser.element_builder import ElementBuilder
from penshot.core.domain.script_models import (
    BaseElement,
    CharacterType,
    ElementType,
    GlobalMetadata,
    ParsedScript,
    PropItem,
    SceneInfo,
)


def _element(content: str, prop_object=None, character="小明", sequence=1):
    return SimpleNamespace(
        id=f"elem_{sequence:03d}",
        type=ElementType.ACTION,
        character=character,
        content=content,
        description="",
        sequence=sequence,
        prop_object=prop_object,
    )


class _ConcreteParser(BaseScriptParser):
    """只用于测试基类元素构建逻辑的最小实现"""

    def parser(
        self,
        script_text,
        script_format=None,
        repair_params=None,
        historical_context=None,
    ):
        return None


def test_llm_element_builder_preserves_prop_object():
    parser = _ConcreteParser()

    element = parser._build_element_data(
        {
            "id": "elem_001",
            "type": "action",
            "content": "他拿起钥匙",
            "prop_object": "钥匙",
        },
        0,
        0,
    )

    assert element.prop_object == "钥匙"


def test_llm_unknown_character_type_falls_back_to_default():
    parser = _ConcreteParser()

    script = parser._build_parsed_script(
        {
            "characters": [
                {
                    "name": "林小雨",
                    "gender": "女",
                    "role": "主角",
                    "type": "alien",
                }
            ]
        }
    )

    assert script.characters[0].type == CharacterType.DEFAULT


def test_llm_student_character_type_is_supported():
    parser = _ConcreteParser()

    script = parser._build_parsed_script(
        {
            "characters": [
                {
                    "name": "林小雨",
                    "gender": "女",
                    "role": "主角",
                    "type": " Student ",
                }
            ]
        }
    )

    assert script.characters[0].type == CharacterType.STUDENT


def test_llm_character_type_normalizes_case_and_whitespace():
    parser = _ConcreteParser()

    script = parser._build_parsed_script(
        {
            "characters": [
                {
                    "name": "林小雨",
                    "gender": "女",
                    "role": "主角",
                    "type": " Adult ",
                }
            ]
        }
    )

    assert script.characters[0].type == CharacterType.ADULT


def test_llm_empty_character_type_defaults_without_error():
    parser = _ConcreteParser()

    script = parser._build_parsed_script(
        {
            "characters": [
                {
                    "name": "林小雨",
                    "gender": "女",
                    "role": "主角",
                    "type": "",
                }
            ]
        }
    )

    assert script.characters[0].type == CharacterType.DEFAULT


def test_bind_prop_objects_backfills_from_key_props():
    element = BaseElement(
        id="elem_001",
        type=ElementType.ACTION,
        sequence=1,
        content="他拿起钥匙",
    )
    scene = SimpleNamespace(elements=[element])
    metadata = GlobalMetadata(key_props=[PropItem(name="钥匙", description="铜钥匙")])

    BaseScriptParser._bind_prop_objects([scene], metadata)

    assert element.prop_object == "钥匙"


def test_rule_element_builder_infers_prop_from_vocabulary():
    builder = object.__new__(ElementBuilder)
    builder._vocabulary = SimpleNamespace(prop_keywords={"keys": ["钥匙", "手机"]})

    assert builder._infer_prop_object("他拿起钥匙") == "钥匙"
    assert builder._infer_prop_object("他看向窗外") is None


def test_checker_uses_grounded_structured_prop():
    """结构化道具在元素原文中出现时，即使没有持握动词也以结构化字段为准"""
    checker = ContinuityGuardianChecker()
    parsed = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                id="scene_001",
                elements=[
                    _element("他手里的照片被雨水打湿", "照片", sequence=1),
                    _element("他攥着钥匙站在门口", "钥匙", sequence=2),
                ],
            )
        ]
    )
    result = ContinuityCheckResult()

    checker.check_prop_continuity({"parsed_script": parsed}, result)

    assert result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value)


def test_checker_ignores_ungrounded_structured_prop():
    """元素原文未提及的结构化道具不可信（可能是他人/容器里的道具），不参与比较"""
    checker = ContinuityGuardianChecker()
    parsed = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                id="scene_001",
                elements=[
                    _element("看向窗外", "照片", sequence=1),
                    _element("沉默", "钥匙", sequence=2),
                ],
            )
        ]
    )
    result = ContinuityCheckResult()

    checker.check_prop_continuity({"parsed_script": parsed}, result)

    assert result.issues_by_type.get(ContinuityIssueType.PROP_CHANGE.value, []) == []


def test_contract_merges_element_level_props():
    parsed = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                id="scene_001",
                location="书房",
                time_of_day="night",
                weather="clear",
                elements=[_element("拿起钥匙", "钥匙", sequence=1)],
            )
        ],
        characters=[],
        global_metadata=SimpleNamespace(
            key_props=[],
            character_outfits=[],
            continuity_notes="",
            audio_atmosphere="neutral",
        ),
    )

    contract = build_contract_from_parsed(parsed, script_id="SN_PROP")

    assert contract.scenes[1].props_in_scene == {"钥匙": "present"}


def test_validate_parsed_result_accepts_per_scene_sequences(caplog):
    """sequence 按场景编号，多场景各自从 1 开始不应告警"""
    caplog.set_level(logging.WARNING, logger="PenShot")
    parser = _ConcreteParser()
    parsed = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_001",
                location="街道",
                elements=[
                    BaseElement(
                        id="elem_001_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="他推门而出",
                    ),
                    BaseElement(
                        id="elem_001_002",
                        type=ElementType.ACTION,
                        sequence=2,
                        content="他快步离开",
                    ),
                ],
            ),
            SceneInfo(
                id="scene_002",
                location="室内",
                elements=[
                    BaseElement(
                        id="elem_002_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="灯亮起",
                    ),
                ],
            ),
        ]
    )

    assert parser.validate_parsed_result(parsed) is True
    assert "元素顺序不连续" not in caplog.text


def test_validate_parsed_result_warns_on_broken_scene_sequence(caplog):
    """场景内 sequence 缺口仍应告警"""
    caplog.set_level(logging.WARNING, logger="PenShot")
    parser = _ConcreteParser()
    parsed = ParsedScript(
        scenes=[
            SceneInfo(
                id="scene_001",
                location="街道",
                elements=[
                    BaseElement(
                        id="elem_001_001",
                        type=ElementType.ACTION,
                        sequence=1,
                        content="他推门而出",
                    ),
                    BaseElement(
                        id="elem_001_003",
                        type=ElementType.ACTION,
                        sequence=3,
                        content="他快步离开",
                    ),
                ],
            )
        ]
    )

    assert parser.validate_parsed_result(parsed) is True
    assert "场景 scene_001 元素顺序不连续" in caplog.text
