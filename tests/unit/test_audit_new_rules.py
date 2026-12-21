"""G 质量门禁四条新规则测试（0.4.4 T-601/T-602，FR-060..FR-064 / AC-060）。

覆盖外观锚点污染、景别与提示词不一致、互斥打光并存、资产使用范围缺失
四条规则各自的命中与定位字段（``fragment_id`` / ``asset_id``），并验证
干净输入不会新增误报。FR-063 的夹具按 M3 已回填的 ``asset_plan`` /
``route_plan`` 产物形状构造，不重复实现 usage 回填。
"""

from penshot.agents.quality_validator.rule_quality_auditor import (
    RuleQualityAuditor,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.consistency_contract import (
    AssetContract,
    CharacterContract,
    GlobalConsistencyContract,
)
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
    CameraControl,
    CameraMotion,
)
from penshot.core.domain.quality_models import SeverityLevel

NEW_RULE_CODES = {
    "appearance_anchor_polluted",
    "shot_type_prompt_mismatch",
    "style_lighting_conflict",
    "asset_usage_missing",
}

CLOSE_UP_PROMPT = (
    "close-up of a young man in a yellow raincoat standing by the cafe window at dusk"
)


def _auditor() -> RuleQualityAuditor:
    return RuleQualityAuditor(ShotConfig())


def _new_rule_violations(report):
    return [v for v in report.violations if v.issue_code in NEW_RULE_CODES]


def _character_sheet(asset_id: str = "char_001", owner: str = "林然") -> AssetContract:
    return AssetContract(
        asset_id=asset_id,
        asset_type="character_sheet",
        owner_name=owner,
        image_prompt="character reference sheet",
    )


def _contract(anchors=None) -> GlobalConsistencyContract:
    contract = GlobalConsistencyContract(script_id="s1", task_id="t1")
    character = CharacterContract(name="林然")
    character.appearance_anchors = (
        anchors
        if anchors is not None
        else {
            "age": "25岁",
            "gender": "男",
            "hair": "黑色短发",
            "clothing": "黄色连帽雨衣",
        }
    )
    contract.characters["林然"] = character
    contract.register_asset(_character_sheet())
    return contract


def _fragment(fragment_id: str = "frag_001", **overrides) -> AIVideoPrompt:
    payload = {
        "fragment_id": fragment_id,
        "prompt": CLOSE_UP_PROMPT,
        "duration": 3.0,
        "style": "cinematic, soft warm lighting, film grain",
        "camera": CameraControl(shot_type="close_up"),
    }
    payload.update(overrides)
    return AIVideoPrompt(**payload)


def _instructions(**overrides) -> AIVideoInstructions:
    payload = {"fragments": [_fragment()]}
    payload.update(overrides)
    return AIVideoInstructions(**payload)


def _route_plan(referenced_assets, fragment_id: str = "frag_001"):
    """构造 M3 形状的路由计划片段包（references 由模型适配产出）"""
    return {
        "source_model": "runway_gen2",
        "decisions": [],
        "adapted_packages": [
            {
                "fragment_id": fragment_id,
                "target_model": "kling",
                "mode": "image_to_video",
                "references": [
                    {
                        "asset_id": asset_id,
                        "role": "identity",
                        "view": "front",
                        "as_first_frame": False,
                        "required": True,
                    }
                    for asset_id in referenced_assets
                ],
            }
        ],
    }


def _asset_plan(usage_by_asset):
    """构造 M3 回填后的资产计划（usage.fragments 已由 backfill_usage 写入）"""
    return {
        "schema_version": "0.4.3",
        "task_id": "t1",
        "script_id": "s1",
        "assets": [
            {
                "asset_id": asset_id,
                "asset_type": "character_sheet",
                "owner_name": "林然",
                "image_prompt": "character reference sheet",
                "usage": {
                    "characters": ["林然"],
                    "scenes": [],
                    "fragments": list(fragments),
                },
            }
            for asset_id, fragments in usage_by_asset.items()
        ],
    }


def test_appearance_anchor_pollution_detected_with_asset_locator():
    """FR-060/FR-064：情绪表演词、半截词、语义域混入均命中并带 asset_id"""
    contract = _contract(
        anchors={
            "clothing": "焦急地握紧雨衣",
            "hair": "黑色短发，米色风衣",
            "accessories": "银色耳环和",
        }
    )

    report = _auditor().audit(_instructions(), contract=contract)
    violations = [
        v
        for v in _new_rule_violations(report)
        if v.issue_code == "appearance_anchor_polluted"
    ]

    assert len(violations) == 3
    assert {v.issue_value["field"] for v in violations} == {
        "clothing",
        "hair",
        "accessories",
    }
    for violation in violations:
        assert violation.severity == SeverityLevel.MAJOR
        assert violation.asset_id == "char_001"
        assert violation.issue_value["character"] == "林然"


def test_appearance_anchor_complete_word_not_flagged_as_dangling():
    """以“和/与/及”等字符结尾的完整词语（如“面容温和”）不得误报半截词"""
    contract = _contract(
        anchors={
            "age": "25岁",
            "gender": "男",
            "hair": "黑色短发",
            "clothing": "黄色连帽雨衣",
            "face": "面容温和",
        }
    )

    report = _auditor().audit(_instructions(), contract=contract)
    violations = [
        v
        for v in _new_rule_violations(report)
        if v.issue_code == "appearance_anchor_polluted"
    ]

    assert violations == []


def test_shot_type_prompt_mismatch_detected_with_fragment_id():
    """FR-061/FR-064：提示词景别与镜头计划不同时命中并带 fragment_id

    结构化景别以来源镜头计划为准，提示词措辞漂移按 WARNING 记录，不触发修复。
    """
    fragment = _fragment(
        prompt="wide shot of the city street at dusk while rain falls softly",
        camera=CameraControl(shot_type="close_up", source_shot_type="close_up"),
    )

    report = _auditor().audit(_instructions(fragments=[fragment]))
    violations = [
        v
        for v in _new_rule_violations(report)
        if v.issue_code == "shot_type_prompt_mismatch"
    ]

    assert len(violations) == 1
    violation = violations[0]
    assert violation.severity == SeverityLevel.WARNING
    assert violation.fragment_id == "frag_001"
    assert violation.issue_value == {
        "camera_shot_type": "close_up",
        "prompt_shot_type": "wide_shot",
    }


def test_style_lighting_conflict_detected_once_per_style():
    """FR-062/FR-064：同一风格前缀互斥打光并存只报一次，带首个片段定位"""
    style = "cinematic, soft warm lighting, low-key shadows"
    fragments = [
        _fragment(fragment_id="frag_001", style=style),
        _fragment(fragment_id="frag_002", style=style),
    ]

    report = _auditor().audit(_instructions(fragments=fragments))
    violations = [
        v
        for v in _new_rule_violations(report)
        if v.issue_code == "style_lighting_conflict"
    ]

    assert len(violations) == 1
    violation = violations[0]
    assert violation.severity == SeverityLevel.WARNING
    assert violation.fragment_id == "frag_001"
    assert set(violation.issue_value["markers"]) == {"soft warm", "low-key"}


def test_asset_usage_missing_detected_with_fragment_and_asset_id():
    """FR-063/FR-064：路由引用资产在 usage.fragments 缺失时命中并双定位"""
    instructions = _instructions(
        route_plan=_route_plan(["char_001", "scene_001"]),
        asset_plan=_asset_plan({"char_001": ["frag_001"], "scene_001": []}),
    )

    report = _auditor().audit(instructions)
    violations = [
        v for v in _new_rule_violations(report) if v.issue_code == "asset_usage_missing"
    ]

    assert len(violations) == 1
    violation = violations[0]
    assert violation.severity == SeverityLevel.MAJOR
    assert violation.fragment_id == "frag_001"
    assert violation.asset_id == "scene_001"
    assert violation.issue_value["reason"] == "片段未出现在 usage.fragments 中"


def test_registered_routed_models_not_flagged_unsupported():
    """路由选中的已注册模型（kling_3/runway_gen4）不得被判为不支持"""
    fragments = [
        _fragment(fragment_id="frag_001", model="kling_3"),
        _fragment(fragment_id="frag_002", model="runway_gen4"),
    ]

    report = _auditor().audit(_instructions(fragments=fragments))

    assert [v for v in report.violations if v.issue_code == "model_unsupported"] == []


def test_unknown_model_flagged_with_registered_model_suggestion():
    """真正未注册且无别名的模型仍要告警，建议列表来自能力注册表"""
    fragment = _fragment(model="totally_unknown_model")

    report = _auditor().audit(_instructions(fragments=[fragment]))
    violations = [v for v in report.violations if v.issue_code == "model_unsupported"]

    assert len(violations) == 1
    assert "kling_3" in violations[0].suggestion
    assert "runway_gen4" in violations[0].suggestion
    assert "runway_gen2, sora, pika" not in violations[0].suggestion


def test_clean_inputs_produce_no_new_rule_violations():
    """干净契约/指令不得产生四条新规则的误报"""
    instructions = _instructions(
        route_plan=_route_plan(["char_001"]),
        asset_plan=_asset_plan({"char_001": ["frag_001"]}),
    )

    report = _auditor().audit(instructions, contract=_contract())

    assert _new_rule_violations(report) == []


def _motion_violations(report):
    return [
        v for v in report.violations if v.issue_code == "camera_motion_prompt_mismatch"
    ]


def test_camera_motion_mismatch_detected_with_fragment_id():
    """0.4.5 任务 5：提示词推镜、camera.motion=static 时按 WARNING 定位到片段"""
    fragment = _fragment(
        prompt="wide shot, slow push-in towards the memory wall",
        camera=CameraControl(shot_type="wide_shot", motion=CameraMotion.STATIC),
    )

    report = _auditor().audit(_instructions(fragments=[fragment]))

    violations = _motion_violations(report)
    assert len(violations) == 1
    assert violations[0].severity == SeverityLevel.WARNING
    assert violations[0].fragment_id == "frag_001"


def test_camera_motion_dolly_family_produces_no_warning():
    """推镜与 dolly 语义相容（frag_015 场景），不告警"""
    fragment = _fragment(
        prompt="wide shot, slow push-in towards the memory wall",
        camera=CameraControl(shot_type="wide_shot", motion=CameraMotion.DOLLY),
    )

    report = _auditor().audit(_instructions(fragments=[fragment]))

    assert _motion_violations(report) == []


def test_camera_motion_static_without_motion_produces_no_warning():
    """frag_010：提示词没有运镜动词、motion=static 不误报"""
    fragment = _fragment(
        prompt="close-up of Li Ming's face, 35mm lens, static camera",
        camera=CameraControl(shot_type="close_up", motion=CameraMotion.STATIC),
    )

    report = _auditor().audit(_instructions(fragments=[fragment]))

    assert _motion_violations(report) == []


def test_camera_motion_contradicts_static_prompt():
    """frag_006：提示词明确写 static camera、motion=handheld 时告警"""
    fragment = _fragment(
        prompt="wide shot, Li Ming standing still, 35mm lens, static camera",
        camera=CameraControl(shot_type="wide_shot", motion=CameraMotion.HANDHELD),
    )

    report = _auditor().audit(_instructions(fragments=[fragment]))

    assert len(_motion_violations(report)) == 1
