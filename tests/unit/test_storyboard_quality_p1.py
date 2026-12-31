"""真实分镜复测暴露的 P1 质量问题回归测试。"""

from __future__ import annotations

import itertools
from types import SimpleNamespace

from penshot.agents.quality_validator.llm_quality_auditor import LLMQualityAuditor
from penshot.agents.quality_validator.rule_quality_auditor import RuleQualityAuditor
from penshot.agents.shot_planner.agent import ShotSegmenterAgent
from penshot.agents.shot_planner.llm_shot_segmenter import LLMShotSegmenter
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.dialogue_cues import (
    extract_spoken_prompt_quotes,
    strip_spoken_dialogue_from_prompt,
)
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType


def _auditor() -> LLMQualityAuditor:
    return LLMQualityAuditor(None, ShotConfig(enable_llm=False))


def test_llm_evidence_accepts_formatting_and_ellipsis_differences():
    auditor = _auditor()
    prompt = (
        "Wearing Dark Coat，男子站在窗边，手里拿着旧信封，神情紧张，"
        "背景是夜色中的城市灯光，镜头缓慢推进。"
    )
    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "issues": [
                {
                    "code": "CHARACTER_CLOTHING_INCONSISTENT",
                    "severity": "WARNING",
                    "message": "服装与角色锚点不一致",
                    "target_refs": ["frag_001"],
                    "evidence": {
                        "target_excerpt": (
                            "wearing dark coat 男子站在窗边……手里拿着旧信封"
                        ),
                    },
                    "expected": "统一深色大衣描述",
                },
                {
                    "code": "PROMPT_TRUNCATED",
                    "severity": "WARNING",
                    "message": "提示词疑似截断",
                    "target_refs": ["frag_001"],
                    "evidence": {"target_excerpt": "夜色中的城市灯光 镜头缓慢推进"},
                    "expected": "补全提示词结尾",
                },
            ],
        },
        [{"id": "frag_001", "duration": 5.0, "prompt": prompt}],
    )

    assert [issue["code"] for issue in normalized["issues"]] == [
        "CHARACTER_CLOTHING_INCONSISTENT",
        "PROMPT_TRUNCATED",
    ]
    assert normalized["normalization"]["dropped"] == []


def test_llm_evidence_still_drops_fabricated_excerpts():
    auditor = _auditor()
    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "issues": [
                {
                    "code": "CHARACTER_CLOTHING_INCONSISTENT",
                    "severity": "WARNING",
                    "message": "证据编造",
                    "target_refs": ["frag_001"],
                    "evidence": {"target_excerpt": "完全不存在的一段描述"},
                    "expected": "统一服装",
                }
            ],
        },
        [{"id": "frag_001", "duration": 5.0, "prompt": "男子站在窗边"}],
    )

    assert normalized["issues"] == []
    assert normalized["normalization"]["dropped"] == [
        {
            "index": 1,
            "code": "CHARACTER_CLOTHING_INCONSISTENT",
            "reason": "evidence_not_verbatim",
        }
    ]


def test_llm_audit_verifies_evidence_against_full_prompt_beyond_preview():
    auditor = _auditor()
    tail = "结尾处突然插入一句不属于源剧本的动作描述。"
    prompt = "场景描绘。" * 120 + tail
    instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_001", prompt=prompt, duration=5.0)]
    )
    captured: dict[str, str] = {}

    def _fake_call(system_prompt, user_prompt, **kwargs):
        captured["user_prompt"] = user_prompt
        return {
            "status": "NEEDS_REVIEW",
            "quality_score": 75,
            "issues": [
                {
                    "code": "PROMPT_SOURCE_ACTION_LOST",
                    "severity": "WARNING",
                    "message": "结尾动作无源依据",
                    "target_refs": ["frag_001"],
                    "evidence": {"target_excerpt": tail},
                    "expected": "仅保留源剧本动作",
                }
            ],
        }

    auditor._call_llm_parse_with_retry = _fake_call
    result = auditor._call_llm_audit(
        instructions,
        {"finding_audit_context": {"elements": {}, "scenes": []}},
    )

    assert "frag_001" in captured["user_prompt"]
    assert [issue["code"] for issue in result["issues"]] == [
        "PROMPT_SOURCE_ACTION_LOST"
    ]
    assert result["normalization"]["dropped"] == []


def test_validate_llm_result_keeps_clothing_and_truncation_findings():
    auditor = _auditor()
    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="character 角色 person 人 standing by window",
                duration=5.0,
            )
        ]
    )
    result = auditor._validate_llm_result(
        {
            "issues": [
                {
                    "code": "CHARACTER_CLOTHING_INCONSISTENT",
                    "message": "服装冲突",
                    "target_refs": ["frag_001"],
                },
                {
                    "code": "PROMPT_TRUNCATED",
                    "message": "提示词截断",
                    "target_refs": ["frag_001"],
                },
                {
                    "code": "PROMPT_TRUNCATED",
                    "message": "目标已失效",
                    "target_refs": ["frag_999"],
                },
            ]
        },
        instructions,
    )

    assert [issue["code"] for issue in result["issues"]] == [
        "CHARACTER_CLOTHING_INCONSISTENT",
        "PROMPT_TRUNCATED",
    ]
    assert result["false_positives_filtered"] == 0


def test_short_explicit_dialogue_is_extracted_and_audited():
    assert extract_spoken_prompt_quotes("中景镜头：李明点头，说：「好。」") == ["好。"]
    assert extract_spoken_prompt_quotes("墙上写着「好。」") == []

    instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_008",
                prompt="medium shot, Li Ming nodding, saying 「好。」",
                duration=2.5,
            )
        ]
    )
    report = RuleQualityAuditor(ShotConfig()).audit(instructions)
    stray = [
        violation
        for violation in report.violations
        if violation.issue_code == "AUDIO_DIALOGUE_STRAY"
    ]

    assert [violation.fragment_id for violation in stray] == ["frag_008"]
    assert stray[0].issue_value["unexpected_quotes"] == ["好。"]


def test_single_quote_inner_monologue_is_extracted_and_stripped():
    text = (
        "中景镜头：李明站在教室窗前，"
        "内心独白：'他觉得高中三年自己像个透明人，没留下什么痕迹。'，"
        "窗外夕阳斜照"
    )

    quotes = extract_spoken_prompt_quotes(text)

    assert quotes == ["他觉得高中三年自己像个透明人，没留下什么痕迹。"]
    cleaned = strip_spoken_dialogue_from_prompt(text, quotes)
    assert "内心独白" not in cleaned
    assert "透明人" not in cleaned
    assert "李明站在教室窗前" in cleaned
    assert "窗外夕阳斜照" in cleaned
    assert "，，" not in cleaned


def _shot(shot_id: str, shot_type: ShotType) -> ShotInfo:
    return ShotInfo(
        id=shot_id,
        scene_id="scene_001",
        description="走廊对话",
        duration=3.0,
        shot_type=shot_type,
    )


def _repetitive_issue(shot_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        issue_type="continuity",
        issue_code="SHOT_REPETITIVE",
        issue_desc="相邻镜头类型重复",
        fragment_id=shot_id,
        issue_value={},
    )


def test_repair_shots_breaks_adjacent_duplicate_types():
    shot_sequence = ShotSequence(
        shots=[
            _shot("shot_001", ShotType.MEDIUM_SHOT),
            _shot("shot_002", ShotType.MEDIUM_SHOT),
            _shot("shot_003", ShotType.MEDIUM_SHOT),
            _shot("shot_004", ShotType.CLOSE_UP),
            _shot("shot_005", ShotType.CLOSE_UP),
        ]
    )
    segmenter = ShotSegmenterAgent(
        llm=None, config=ShotConfig(enable_llm=False, enable_enhance=False)
    )

    repaired = segmenter.repair_shots(
        shot_sequence,
        [
            _repetitive_issue("shot_001"),
            _repetitive_issue("shot_002"),
            _repetitive_issue("shot_004"),
        ],
        SimpleNamespace(characters=[]),
    )

    types = [shot.shot_type for shot in repaired.shots]
    assert all(left != right for left, right in itertools.pairwise(types))
    actions = repaired.metadata["repair_history"][-1]["actions"]
    assert any("调整重复镜头: shot_001" in action for action in actions)
    assert any("调整重复镜头: shot_004" in action for action in actions)


def test_llm_shot_segmenter_fix_repetitive_shots_avoids_new_collisions():
    sequence = ShotSequence(
        shots=[
            _shot("shot_001", ShotType.WIDE_SHOT),
            _shot("shot_002", ShotType.WIDE_SHOT),
            _shot("shot_003", ShotType.CLOSE_UP),
            _shot("shot_004", ShotType.CLOSE_UP),
        ]
    )
    segmenter = LLMShotSegmenter(
        None, ShotConfig(enable_llm=False, enable_enhance=False)
    )

    fixed = segmenter._fix_repetitive_shots(sequence)

    types = [shot.shot_type for shot in fixed.shots]
    assert all(left != right for left, right in itertools.pairwise(types))


def test_repair_shots_keeps_insert_closeup_semantic_and_syncs_description():
    shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="全景镜头：傍晚走廊与记忆墙",
                start_time=0.0,
                duration=3.0,
                shot_type=ShotType.WIDE_SHOT,
            ),
            ShotInfo(
                id="shot_002",
                scene_id="scene_001",
                description="特写镜头：黄色便利贴字迹工整",
                start_time=3.0,
                duration=2.5,
                shot_type=ShotType.CLOSE_UP,
            ),
            ShotInfo(
                id="shot_003",
                scene_id="scene_001",
                description="特写镜头：旁边夸张回复",
                start_time=5.5,
                duration=2.5,
                shot_type=ShotType.CLOSE_UP,
            ),
        ]
    )
    segmenter = ShotSegmenterAgent(
        llm=None, config=ShotConfig(enable_llm=False, enable_enhance=False)
    )

    repaired = segmenter.repair_shots(
        shot_sequence,
        [_repetitive_issue("shot_002")],
        SimpleNamespace(
            characters=[
                SimpleNamespace(name="李明"),
                SimpleNamespace(name="张晨"),
            ]
        ),
    )

    types = [shot.shot_type for shot in repaired.shots]
    assert all(left != right for left, right in itertools.pairwise(types))
    assert repaired.shots[1].shot_type == ShotType.EXTREME_CLOSE_UP
    assert repaired.shots[1].description.startswith("极特写镜头：")
    assert ShotType.TWO_SHOT not in types


def test_llm_drops_prompt_no_lighting_when_prompt_already_has_lighting():
    auditor = _auditor()
    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "issues": [
                {
                    "code": "PROMPT_NO_LIGHTING",
                    "severity": "WARNING",
                    "message": "走廊场景缺少光照描述",
                    "target_refs": ["frag_006"],
                    "source_refs": ["elem_006"],
                    "evidence": {
                        "target_excerpt": "golden hour warm sunlight, memory wall",
                    },
                    "expected": "补充暖色夕阳光照",
                }
            ],
        },
        [
            {
                "id": "frag_006",
                "duration": 3.0,
                "prompt": (
                    "[Style: youth, low-key lighting] medium shot, "
                    "golden hour warm sunlight, memory wall, 35mm lens"
                ),
            }
        ],
        source_context={"elements": {"elem_006": {"content": "走廊记忆墙"}}},
    )

    assert normalized["issues"] == []
    assert normalized["normalization"]["dropped"] == [
        {
            "index": 1,
            "code": "PROMPT_NO_LIGHTING",
            "reason": "lighting_present",
        }
    ]


def test_llm_keeps_prompt_no_lighting_when_body_has_no_lighting_cue():
    auditor = _auditor()
    normalized = auditor._normalize_llm_result(
        {
            "status": "NEEDS_REVIEW",
            "issues": [
                {
                    "code": "PROMPT_NO_LIGHTING",
                    "severity": "WARNING",
                    "message": "走廊场景缺少光照描述",
                    "target_refs": ["frag_006"],
                    "source_refs": ["elem_006"],
                    "evidence": {
                        "target_excerpt": "medium shot, corridor memory wall",
                    },
                    "expected": "补充暖色夕阳光照",
                }
            ],
        },
        [
            {
                "id": "frag_006",
                "duration": 3.0,
                "prompt": (
                    "[Style: youth, low-key lighting] medium shot, "
                    "corridor memory wall, 35mm lens, static camera"
                ),
            }
        ],
        source_context={"elements": {"elem_006": {"content": "走廊记忆墙"}}},
    )

    assert [issue["code"] for issue in normalized["issues"]] == ["PROMPT_NO_LIGHTING"]
    assert normalized["normalization"]["dropped"] == []
