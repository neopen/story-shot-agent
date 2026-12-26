"""
自检自反思修复回归测试。

覆盖：
- 剧本解析结构异常时，把问题反馈到下一轮模型上下文并重新生成；
- 审计残留问题通过模型自反思修复角色锚点与片段元素关联；
- 非法的元素 id 不会写入片段。
"""

import json
from types import SimpleNamespace

from penshot.agents.script_parser.llm_script_parser import LLMScriptParser
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.quality_models import QualityRepairParams, SeverityLevel
from penshot.core.domain.script_models import ScriptType
from penshot.engine.community.workflow.workflow_audit_nodes import (
    WorkflowAuditNodesMixin,
)
from penshot.engine.community.workflow.workflow_models import PipelineNode


def test_llm_script_parser_self_reflects_structure_issues():
    """首次解析把元素当场景时，应带着问题上下文让模型重新修正"""
    parser = LLMScriptParser(None, ShotConfig())
    calls: list[str] = []

    malformed = {
        "title": "测试剧本",
        "characters": [
            {
                "name": "李明",
                "gender": "男",
                "role": "主角",
                "type": "student",
                "description": "高中生",
            }
        ],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室",
                "description": "李明坐在教室里。",
                "elements": [
                    {
                        "id": "elem_001",
                        "type": "action",
                        "sequence": 1,
                        "duration": 3.0,
                        "content": "李明坐在座位上。",
                    }
                ],
            },
            {
                "id": "elem_002",
                "location": "none",
                "description": "李明抬头看向门口。",
                "elements": [],
            },
        ],
    }
    corrected = {
        "title": "测试剧本",
        "characters": malformed["characters"],
        "scenes": [
            malformed["scenes"][0],
            {
                "id": "scene_002",
                "location": "教室门口",
                "description": "李明抬头看向门口。",
                "elements": [
                    {
                        "id": "elem_002",
                        "type": "action",
                        "sequence": 2,
                        "duration": 3.0,
                        "content": "李明抬头看向门口。",
                    }
                ],
            },
        ],
        "global_metadata": {
            "key_locations": [
                {
                    "name": "教室",
                    "description": "下午的教室",
                    "visual_cues": "蓝色遮阳伞半撑着",
                }
            ]
        },
    }
    responses = iter([malformed, corrected])

    def fake_call(system_prompt, user_prompt, max_retries=2):
        calls.append(user_prompt)
        return next(responses)

    parser._call_llm_parse_with_retry = fake_call

    script = parser.parser(
        "李明坐在教室里，抬头看向门口。",
        ScriptType.NATURAL_LANGUAGE,
        None,
        None,
    )

    assert len(calls) == 2
    assert "自检反思" in calls[1]
    assert "elem_002" in calls[1]
    assert [scene.id for scene in script.scenes] == ["scene_001", "scene_002"]
    assert all(scene.elements for scene in script.scenes)
    assert script.global_metadata.key_locations[0].visual_cues == ["蓝色遮阳伞半撑着"]


def test_llm_script_parser_self_reflects_unknown_character_reference():
    """元素引用未登记角色时，应通过自反思让模型补充角色表"""
    parser = LLMScriptParser(None, ShotConfig())
    calls: list[str] = []
    missing_character = {
        "title": "测试剧本",
        "characters": [{"name": "李明", "gender": "男", "role": "主角"}],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室门口",
                "description": "语文老师站在门口。",
                "elements": [
                    {
                        "id": "elem_001",
                        "type": "dialogue",
                        "sequence": 1,
                        "duration": 2.0,
                        "content": "去走廊看看吧。",
                        "character": "语文老师",
                    }
                ],
            }
        ],
    }
    corrected = {
        "title": "测试剧本",
        "characters": [
            {"name": "李明", "gender": "男", "role": "主角"},
            {"name": "语文老师", "gender": "女", "role": "配角"},
        ],
        "scenes": missing_character["scenes"],
    }
    responses = iter([missing_character, corrected])

    def fake_call(system_prompt, user_prompt, max_retries=2):
        calls.append(user_prompt)
        return next(responses)

    parser._call_llm_parse_with_retry = fake_call

    script = parser.parser(
        "语文老师站在门口：去走廊看看吧。",
        ScriptType.NATURAL_LANGUAGE,
        None,
        None,
    )

    assert len(calls) == 2
    assert "未登记角色" in calls[1]
    assert "语文老师" in calls[1]
    assert [character.name for character in script.characters] == [
        "李明",
        "语文老师",
    ]


def test_llm_script_parser_self_reflection_retries_after_validation_error():
    """自反思输出字段类型错误时，应把校验错误带回上下文继续下一轮修正"""
    parser = LLMScriptParser(None, ShotConfig())
    calls: list[str] = []
    malformed = {
        "title": "测试剧本",
        "characters": [{"name": "李明", "gender": "男", "role": "主角"}],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室",
                "description": "教室",
                "elements": [],
            }
        ],
    }
    invalid_duration = {
        "title": "测试剧本",
        "characters": [{"name": "李明", "gender": "男", "role": "主角"}],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室",
                "description": "教室",
                "elements": [
                    {
                        "id": "elem_001",
                        "type": "action",
                        "sequence": 1,
                        "duration": "不是数字",
                        "content": "李明坐在座位上",
                    }
                ],
            }
        ],
    }
    corrected = {
        "title": "测试剧本",
        "characters": [{"name": "李明", "gender": "男", "role": "主角"}],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室",
                "description": "教室",
                "elements": [
                    {
                        "id": "elem_001",
                        "type": "action",
                        "sequence": 1,
                        "duration": 3.0,
                        "content": "李明坐在座位上",
                    }
                ],
            }
        ],
    }
    responses = iter([malformed, invalid_duration, corrected])

    def fake_call(system_prompt, user_prompt, max_retries=2):
        calls.append(user_prompt)
        return next(responses)

    parser._call_llm_parse_with_retry = fake_call

    script = parser.parser("李明坐在教室里。", ScriptType.NATURAL_LANGUAGE, None, None)

    assert len(calls) == 3
    assert "上一轮修正输出无法通过校验" in calls[2]
    assert script.scenes[0].elements[0].duration == 3.0


def test_llm_script_parser_normalizes_global_element_sequence(caplog):
    """模型输出全局元素序号时，应按场景归一化为 1..N 且不产生顺序告警"""
    import logging

    parser = LLMScriptParser(None, ShotConfig())
    response = {
        "title": "测试剧本",
        "characters": [{"name": "李明", "gender": "男", "role": "主角"}],
        "scenes": [
            {
                "id": "scene_001",
                "location": "教室",
                "description": "教室",
                "elements": [
                    {
                        "id": "elem_001",
                        "type": "action",
                        "sequence": 1,
                        "duration": 2.0,
                        "content": "李明坐下",
                        "character": "李明",
                    }
                ],
            },
            {
                "id": "scene_002",
                "location": "门口",
                "description": "门口",
                "elements": [
                    {
                        "id": "elem_002",
                        "type": "action",
                        "sequence": 2,
                        "duration": 2.0,
                        "content": "李明抬头",
                        "character": "李明",
                    }
                ],
            },
            {
                "id": "scene_003",
                "location": "走廊",
                "description": "走廊",
                "elements": [
                    {
                        "id": "elem_003",
                        "type": "action",
                        "sequence": 3,
                        "duration": 2.0,
                        "content": "李明起身",
                        "character": "李明",
                    }
                ],
            },
        ],
    }
    parser._call_llm_parse_with_retry = lambda *args, **kwargs: response
    caplog.set_level(logging.WARNING, logger="PenShot")

    script = parser.parser(
        "李明在教室里坐下，走到门口，又走到走廊。",
        ScriptType.NATURAL_LANGUAGE,
        None,
        None,
    )

    assert [
        [element.sequence for element in scene.elements] for scene in script.scenes
    ] == [[1], [1], [1]]
    assert "元素顺序不连续" not in caplog.text


def test_repair_params_format_issue_details_for_prompt_context():
    """修复参数应把具体问题条目压缩进模型上下文"""
    issue = SimpleNamespace(
        issue_code="fragment_no_elements",
        issue_desc="片段未关联剧本元素",
        fragment_id="frag_006",
        suggestion="为片段关联对应的剧本元素",
    )
    params = QualityRepairParams(
        fix_needed=True,
        issue_count=1,
        issue_types=["fragment"],
        issue_codes=["fragment_no_elements"],
        issues=[issue],
    )

    details = params.format_issue_details()

    assert len(details) == 1
    assert "fragment_no_elements" in details[0]
    assert "frag_006" in details[0]
    assert "为片段关联对应的剧本元素" in details[0]


def _state_for_reflection():
    character = SimpleNamespace(
        description="语文老师，温和亲切",
        key_traits=["温和"],
        appearance_anchors={"face": "面容温和"},
    )
    contract = SimpleNamespace(characters={"语文老师": character})
    element = SimpleNamespace(
        id="elem_001",
        type=SimpleNamespace(value="action"),
        character="李明",
        content="李明坐在座位上",
        description="低头看书",
    )
    scene = SimpleNamespace(id="scene_001", elements=[element])
    parsed_script = SimpleNamespace(
        scenes=[scene],
        metadata={"repair_history": [], "repair_status_history": []},
    )
    shot = SimpleNamespace(id="shot_001", scene_id="scene_001")
    shot_sequence = SimpleNamespace(shots=[shot])
    fragment = SimpleNamespace(
        id="frag_001",
        shot_id="shot_001",
        description="李明坐在座位上",
        element_ids=[],
        metadata={"repair_history": [], "repair_status_history": []},
    )
    fragment_sequence = SimpleNamespace(
        fragments=[fragment],
        metadata={"repair_history": [], "repair_status_history": []},
    )
    return SimpleNamespace(
        domain=SimpleNamespace(
            contract=contract,
            parsed_script=parsed_script,
            shot_sequence=shot_sequence,
            fragment_sequence=fragment_sequence,
        )
    )


def test_self_reflect_repair_updates_anchors_and_fragment_elements(monkeypatch):
    """模型返回自反思修正后，应回写契约锚点与片段元素并记录修复动作"""
    nodes = object.__new__(type("_Nodes", (WorkflowAuditNodesMixin,), {}))
    nodes.llm = object()
    nodes.quality_auditor = SimpleNamespace(config=SimpleNamespace(enable_llm=True))
    state = _state_for_reflection()
    report = SimpleNamespace(
        violations=[
            SimpleNamespace(
                issue_code="appearance_anchor_polluted",
                issue_desc="外观锚点字段污染",
                suggestion="重新提取",
                fragment_id=None,
                asset_id="char_001",
                issue_value={
                    "character": "语文老师",
                    "field": "face",
                    "value": "面容温和，的",
                },
                severity=SeverityLevel.MAJOR,
            )
        ]
    )
    residual = {
        PipelineNode.SPLIT_VIDEO: [
            SimpleNamespace(
                issue_code="fragment_no_elements",
                issue_desc="片段未关联剧本元素",
                suggestion="为片段关联对应的剧本元素",
                fragment_id="frag_001",
            )
        ]
    }
    captured: list[list[dict[str, str]]] = []

    def fake_chat(llm, messages, **kwargs):
        captured.append(messages)
        return json.dumps(
            {
                "character_anchors": {"语文老师": {"face": "面容清秀"}},
                "fragment_element_ids": {"frag_001": ["elem_001", "elem_999"]},
                "explanation": "修正锚点并关联场景元素",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fake_chat)

    actions = nodes._self_reflect_repair(state, report, residual)

    assert actions == 2
    assert captured and "fragment_no_elements" in captured[0][1]["content"]
    assert (
        state.domain.contract.characters["语文老师"].appearance_anchors["face"]
        == "面容清秀"
    )
    assert state.domain.fragment_sequence.fragments[0].element_ids == ["elem_001"]
    assert (
        state.domain.parsed_script.metadata["repair_history"][-1]["source"]
        == "self_reflection"
    )
    assert (
        state.domain.fragment_sequence.metadata["repair_history"][-1]["fixed_issues"]
        == 1
    )


def test_insert_transition_shots_inherit_element_ids():
    """过渡镜头应继承相邻镜头的元素关联，避免下游片段缺元素"""
    from penshot.agents.shot_planner.transition_shots import insert_transition_shots
    from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType

    shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="教室内",
                duration=3.0,
                shot_type=ShotType.WIDE_SHOT,
                element_ids=["elem_001"],
            ),
            ShotInfo(
                id="shot_002",
                scene_id="scene_002",
                description="教室门口",
                duration=3.0,
                shot_type=ShotType.WIDE_SHOT,
                element_ids=["elem_002"],
            ),
        ]
    )

    repaired = insert_transition_shots(shot_sequence)

    transition = next(shot for shot in repaired.shots if shot.is_transition)
    assert transition.element_ids == ["elem_002"]


def test_self_reflect_repair_skipped_when_llm_disabled(monkeypatch):
    """未启用 LLM 时不得发起自反思请求"""
    nodes = object.__new__(type("_Nodes", (WorkflowAuditNodesMixin,), {}))
    nodes.llm = object()
    nodes.quality_auditor = SimpleNamespace(config=SimpleNamespace(enable_llm=False))
    state = _state_for_reflection()
    report = SimpleNamespace(
        violations=[SimpleNamespace(issue_code="appearance_anchor_polluted")]
    )

    def fail_chat(*args, **kwargs):
        raise AssertionError("LLM 未启用时不应调用模型")

    monkeypatch.setattr("penshot.providers.client_factory.llm_chat_complete", fail_chat)

    assert nodes._self_reflect_repair(state, report, {}) == 0
