"""非实体角色（人影/画外音/人群等）过滤测试。

这类描述会被解析器当成台词说话人，但没有实体外观：既不能安排镜头，
也不应生成人物三视图，否则会触发无法修复的「角色缺失」并导致整轮重跑。
"""

from types import SimpleNamespace

from penshot.agents.quality_validator.continuity.continuity_guardian_checker import (
    ContinuityGuardianChecker,
)
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssueType,
)
from penshot.agents.shot_planner.agent import ShotSegmenterAgent
from penshot.agents.shot_planner.shot_segmenter_models import ShotInfo, ShotSequence
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.character_names import is_non_entity_character
from penshot.core.domain.script_models import ElementType


def test_entity_character_is_kept():
    """真实姓名不受影响"""
    assert not is_non_entity_character("林然")
    assert not is_non_entity_character("陈默")
    assert not is_non_entity_character("")


def test_non_entity_descriptions_are_detected():
    """人影/声音/人群类描述判为非实体角色"""
    assert is_non_entity_character("沙发上的人影")
    assert is_non_entity_character("画外音")
    assert is_non_entity_character("人群")
    assert is_non_entity_character("电话里的声音")


def test_pseudo_character_not_required_in_shots():
    """伪角色有台词但无镜头时不应判为「角色未在镜头中出现」"""
    dialogue = SimpleNamespace(
        id="elem_001", character="沙发上的人影", type=ElementType.DIALOGUE
    )
    action = SimpleNamespace(id="elem_002", character="林然", type=ElementType.ACTION)
    script = SimpleNamespace(
        scenes=[SimpleNamespace(id="scene_001", elements=[dialogue, action])],
        characters=[
            SimpleNamespace(name="林然"),
            SimpleNamespace(name="沙发上的人影"),
        ],
    )
    shots = ShotSequence(
        shots=[
            ShotInfo(
                id="shot_001",
                scene_id="scene_001",
                description="林然低头看手机",
                duration=3.0,
                main_character="林然",
                element_ids=["elem_002"],
            )
        ]
    )
    segmenter = ShotSegmenterAgent(
        llm=None, config=ShotConfig(enable_llm=False, enable_enhance=False)
    )

    issues = segmenter.detect_shot_issues(shots, script)

    assert not [
        issue for issue in issues if issue.issue_code == "character_not_in_shots"
    ]


def test_pseudo_character_does_not_trigger_continuity_missing():
    """伪角色不应触发连续性「角色缺失」并导致分镜重跑"""
    element = SimpleNamespace(
        id="elem_001", character="沙发上的人影", type=ElementType.DIALOGUE
    )
    context = {
        "parsed_script": SimpleNamespace(
            characters=[SimpleNamespace(name="林然")],
            scenes=[SimpleNamespace(id="scene_001", elements=[element])],
        ),
        "shot_sequence": SimpleNamespace(
            shots=[SimpleNamespace(id="shot_001", main_character="林然")]
        ),
    }
    result = ContinuityCheckResult()

    ContinuityGuardianChecker().check_character_continuity(context, result)

    assert not result.issues_by_type.get(ContinuityIssueType.CHARACTER_MISSING.value)
