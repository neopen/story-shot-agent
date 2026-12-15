"""
@FileName: test_shot_segmenter_element_ids.py
@Description: 校验 LLM 分镜输出的 element_ids 与剧本解析的全局元素ID对齐
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/10
"""

import json
from typing import List

import pytest

from penshot.agents.base.base_models import ElementType
from penshot.agents.script_parser.script_parser_models import (
    BaseElement,
    GlobalMetadata,
    SceneInfo,
)
from penshot.agents.shot_planner.llm_shot_segmenter import LLMShotSegmenter
from penshot.config.shot_config import ShotConfig


def _element(element_id: str, sequence: int, content: str) -> BaseElement:
    return BaseElement(
        id=element_id,
        type=ElementType.ACTION,
        sequence=sequence,
        content=content,
        duration=3.0,
    )


@pytest.fixture
def scene_002() -> SceneInfo:
    """第二场景元素ID从 elem_005 起（与真实样本 SN4445005582174366474090 一致）"""
    return SceneInfo(
        id="scene_002",
        location="走廊",
        description="贴满记忆的走廊",
        elements=[
            _element("elem_005", 5, "记忆墙上的便利贴"),
            _element("elem_006", 6, "李明想起往事"),
            _element("elem_007", 7, "张晨抱着篮球走来"),
        ],
    )


@pytest.fixture
def segmenter() -> LLMShotSegmenter:
    return LLMShotSegmenter(llm_client=None, config=ShotConfig())


def _shots_json(shots: List[dict]) -> str:
    return json.dumps(shots, ensure_ascii=False)


def test_scene_restarted_ids_are_remapped(segmenter, scene_002):
    """LLM 按场景从 elem_001 重新编号时，按场景序号映射回全局ID"""
    payload = _shots_json(
        [
            {
                "description": "记忆墙特写",
                "duration": 3.0,
                "shot_type": "close_up",
                "element_ids": ["elem_001"],
            },
            {
                "description": "两个动作合成一镜",
                "duration": 4.0,
                "shot_type": "medium_shot",
                "element_ids": ["elem_002", "elem_003"],
            },
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 4)

    assert [shot.element_ids for shot in shots] == [
        ["elem_005"],
        ["elem_006", "elem_007"],
    ]


def test_local_numbering_that_collides_with_global_ids(segmenter):
    """场景内重编号恰好与全局ID重名时，仍按整批镜头判定为场景内编号"""
    scene = SceneInfo(
        id="scene_002",
        location="走廊",
        elements=[_element(f"elem_{i:03d}", i, f"元素{i}") for i in range(5, 12)],
    )
    payload = _shots_json(
        [
            {"description": "一", "duration": 2.0, "element_ids": ["elem_001"]},
            {"description": "二", "duration": 2.0, "element_ids": ["elem_002"]},
            {"description": "三", "duration": 2.0, "element_ids": ["elem_003"]},
            {"description": "四", "duration": 2.0, "element_ids": ["elem_004"]},
            {
                "description": "五、六",
                "duration": 3.0,
                "element_ids": ["elem_005", "elem_006"],
            },
            {"description": "七", "duration": 2.0, "element_ids": ["elem_007"]},
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene, 0.0, 4)

    assert [shot.element_ids for shot in shots] == [
        ["elem_005"],
        ["elem_006"],
        ["elem_007"],
        ["elem_008"],
        ["elem_009", "elem_010"],
        ["elem_011"],
    ]


def test_valid_global_ids_are_kept(segmenter, scene_002):
    """LLM 直接给出真实全局ID时不做任何改写"""
    payload = _shots_json(
        [
            {
                "description": "张晨走来",
                "duration": 3.0,
                "shot_type": "medium_shot",
                "element_ids": ["elem_007", "elem_005"],
            }
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 0)

    assert shots[0].element_ids == ["elem_007", "elem_005"]


def test_duplicate_and_unknown_ids_are_cleaned(segmenter, scene_002):
    """重复ID去重，无法识别的ID丢弃"""
    payload = _shots_json(
        [
            {
                "description": "混合ID",
                "duration": 3.0,
                "shot_type": "medium_shot",
                "element_ids": ["elem_005", "elem_005", "elem_999", "not_an_id"],
            }
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 0)

    assert shots[0].element_ids == ["elem_005"]


def test_missing_element_ids_defaults_to_empty(segmenter, scene_002):
    """缺失或类型非法时返回空列表，不抛异常"""
    payload = _shots_json([{"description": "无ID", "duration": 2.0}])

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 0)

    assert shots[0].element_ids == []


@pytest.mark.parametrize(
    "placeholder",
    ["无", " none ", "N/A", "无角色", "The Scene", "no one", None],
)
def test_placeholder_main_character_normalized_to_none(
    segmenter, scene_002, placeholder
):
    """frag_013 缺陷回归：“无/none”等占位符不得作为角色名向下游传播（中英剧本同规则）"""
    payload = _shots_json(
        [
            {
                "description": "走廊空镜",
                "duration": 3.0,
                "shot_type": "wide_shot",
                "main_character": placeholder,
                "element_ids": ["elem_005"],
            }
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 0)

    assert shots[0].main_character is None


def test_real_main_character_is_kept(segmenter, scene_002):
    """真实角色名原样保留"""
    payload = _shots_json(
        [
            {
                "description": "张晨走来",
                "duration": 3.0,
                "shot_type": "medium_shot",
                "main_character": "张晨",
                "element_ids": ["elem_007"],
            }
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 0)

    assert shots[0].main_character == "张晨"


def test_ten_point_scale_confidence_is_normalized(segmenter, scene_002):
    """LLM 按 10 分制返回置信度时归一化到 0.0-1.0，不得丢弃整批镜头

    penshot_2026-12-15 日志回归：中文提示词示例给出 confidence: 8.8，模型照抄后
    触发 ShotInfo 的 le=1.0 校验失败，已解析的镜头被整体丢弃。
    """
    payload = _shots_json(
        [
            {
                "description": "一",
                "duration": 2.0,
                "confidence": 8.8,
                "element_ids": ["elem_005"],
            },
            {
                "description": "二",
                "duration": 2.0,
                "confidence": 9,
                "element_ids": ["elem_006"],
            },
            {
                "description": "三",
                "duration": 2.0,
                "confidence": 0.7,
                "element_ids": ["elem_007"],
            },
        ]
    )

    shots = segmenter._parse_ai_response(payload, scene_002, 0.0, 0)

    assert [shot.confidence for shot in shots] == pytest.approx([0.88, 0.9, 0.7])


def test_scene_prompt_carries_real_element_ids(monkeypatch, segmenter, scene_002):
    """场景提示词必须携带真实元素ID，供LLM原样引用"""
    captured = {}

    def _fake_call(system_prompt: str, user_prompt: str, max_retries: int = 2) -> str:
        captured["user_prompt"] = user_prompt
        return _shots_json(
            [
                {
                    "description": "记忆墙特写",
                    "duration": 3.0,
                    "shot_type": "close_up",
                    "element_ids": ["elem_005"],
                }
            ]
        )

    monkeypatch.setattr(segmenter, "_call_llm_chat_with_retry", _fake_call)
    monkeypatch.setattr(segmenter, "_format_global_metadata", lambda *a, **k: "")

    shots = segmenter._split_scene_with_llm(scene_002, 0.0, 0, GlobalMetadata())

    prompt = captured["user_prompt"]
    assert "[elem_005]" in prompt
    assert "[elem_006]" in prompt
    assert "[elem_007]" in prompt
    assert shots[0].element_ids == ["elem_005"]
