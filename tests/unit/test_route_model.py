"""模型路由与结构化相机控制（M0.4.3）单元测试。

覆盖：路由特征抽取、YAML 规则优先级、兜底与时长能力兜底、结构化相机
透传与降级，以及 ROUTE_MODEL 节点的路由计划重建。
"""

import pytest

import penshot
from penshot.agents.prompt_generator.camera_builder import build_camera_control
from penshot.agents.prompt_generator.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
    CameraMotion,
)
from penshot.agents.quality_validator.continuity.consistency_contract import (
    AssetContract,
    GlobalConsistencyContract,
    SceneContract,
)
from penshot.agents.shot_planner.shot_segmenter_models import (
    ShotInfo,
    ShotSequence,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.config import get_settings
from penshot.core.constants.schema import PENSHOT_SCHEMA_VERSION
from penshot.core.contracts import FilmPlan
from penshot.engine.community.workflow.workflow_models import PipelineNode
from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.providers.assets.asset_models import (
    AssetPlanDocument,
    AssetSpec,
    AssetStatus,
    AssetType,
)
from penshot.providers.model_adapter import (
    adapt_instructions,
    get_adapter,
    get_capability,
)
from penshot.providers.model_adapter.model_models import (
    AestheticBias,
    ConsistencyNeed,
    MotionComplexity,
    RouteMode,
)
from penshot.providers.model_adapter.model_router import build_route_plan
from penshot.providers.model_adapter.route_features import extract_route_features


def _prompt(
    prompt_text: str,
    duration: float = 5.0,
    style: str | None = None,
    main_character: str | None = None,
) -> AIVideoPrompt:
    """构造片段提示词样本"""
    return AIVideoPrompt(
        fragment_id="frag_001",
        prompt=prompt_text,
        negative_prompt="blurry, distorted",
        duration=duration,
        model="runway_gen4",
        style=style,
        main_character=main_character,
    )


def _instructions(*prompts: AIVideoPrompt) -> AIVideoInstructions:
    """构造指令集样本"""
    return AIVideoInstructions(fragments=list(prompts))


class _FakeStorage:
    """记录落盘调用结果的存储桩"""

    def __init__(self) -> None:
        self.saved = []

    def save_obj_result(self, script_id, task_id, obj, filename):
        """记录保存结果"""
        self.saved.append((filename, obj))


# ---------------------------------------------------------------------------
# 结构化相机控制
# ---------------------------------------------------------------------------
def test_camera_builder_uses_shot_type_and_motion():
    camera = build_camera_control("close-up on her face", "close_up")
    assert camera.shot_type == "close_up"
    assert camera.rack_focus is True

    camera = build_camera_control("镜头横向移动跟随人物", None)
    assert camera.motion == CameraMotion.PAN
    assert camera.intensity > 0


def test_camera_builder_records_source_shot_type_for_traceability():
    """FR-034：camera 保留来源景别的归一化值与原始值"""
    camera = build_camera_control("slow pan across the room", "过肩")

    assert camera.shot_type == "over_shoulder"
    assert camera.source_shot_type == "over_shoulder"
    assert camera.shot_type_raw == "过肩"


def test_adapter_passes_structured_camera_when_supported():
    prompt = _prompt("close-up of a woman, rainy street")
    prompt.camera = build_camera_control("close-up", "close_up")

    package = get_adapter("kling_3").adapt(prompt)
    assert package.camera_control is not None
    assert package.camera_control.shot_type == "close_up"
    assert package.camera is None


def test_adapter_degrades_camera_to_text_when_unsupported():
    prompt = _prompt("close-up of a woman, slow pan, rainy street")
    prompt.camera = build_camera_control("slow pan", "close_up")

    package = get_adapter("sora_2").adapt(prompt)
    assert package.camera_control is None
    assert package.camera is not None
    assert "close_up" in package.camera


# ---------------------------------------------------------------------------
# 路由特征抽取
# ---------------------------------------------------------------------------
def test_extract_route_features_is_deterministic():
    prompt = _prompt(
        "A poster with subtitle text, a warrior runs and jumps", style="anime"
    )
    features = extract_route_features(prompt)

    assert features.has_critical_text is True
    assert features.motion_complexity == MotionComplexity.HIGH
    assert features.style_bias == AestheticBias.ANIME
    assert features.character_consistency_need == ConsistencyNeed.LOW


def test_extract_route_features_marks_character_consistency():
    features = extract_route_features(
        _prompt("a woman walks home", main_character="小雨")
    )
    assert features.character_consistency_need == ConsistencyNeed.MEDIUM


# ---------------------------------------------------------------------------
# 规则匹配与兜底
# ---------------------------------------------------------------------------
def test_routing_config_is_loaded_and_models_registered():
    routing = get_settings().routing

    assert routing.enabled is True
    assert len(routing.rules) >= 5
    assert all(get_capability(rule.model) is not None for rule in routing.rules)


def test_critical_text_rule_has_highest_priority():
    instructions = _instructions(
        _prompt("woman holding a poster with readable text, slow pan")
    )
    packages = adapt_instructions(instructions, "runway_gen4")

    plan = build_route_plan(packages, instructions)

    assert plan.decisions[0].target_model == "kling_3"
    assert plan.decisions[0].reason == "critical_text"
    assert plan.decisions[0].mode == RouteMode.IMAGE_TO_VIDEO
    # 适配包按最终目标模型重建，避免提示词与模型不一致
    assert packages[0].target_model == "kling_3"


def test_environmental_sign_and_screen_do_not_route_critical_text():
    """楼道空镜、门缝透光、人影背影不含文字渲染需求，不得路由 critical_text"""
    for text in (
        "only green emergency exit sign glowing with cold eerie light",
        "Chen Mo wearing blue and yellow delivery uniform with polyester texture",
        "single light source from old TV screen flickering blue static snow",
    ):
        instructions = _instructions(_prompt(text))
        packages = adapt_instructions(instructions, "runway_gen4")

        plan = build_route_plan(packages, instructions)

        assert plan.decisions[0].reason != "critical_text"


def test_routing_disabled_keeps_source_model(monkeypatch):
    monkeypatch.setattr(get_settings().routing, "enabled", False)
    instructions = _instructions(_prompt("woman holding a sign, slow pan"))
    packages = adapt_instructions(instructions, "runway_gen4")

    plan = build_route_plan(packages, instructions)

    assert plan.decisions[0].target_model == "runway_gen4"
    assert plan.decisions[0].reason == "fallback_current_model"


def test_duration_exceeding_capability_falls_back():
    # cinematic 长镜头命中 runway_gen4（上限 10s），20s 片段应兜底到可覆盖时长的模型
    instructions = _instructions(
        _prompt("wide cinematic landscape", duration=20.0, style="cinematic")
    )
    packages = adapt_instructions(instructions, "runway_gen4")

    plan = build_route_plan(packages, instructions)

    assert plan.decisions[0].target_model == "sora_2"
    assert "duration_fallback" in plan.decisions[0].reason
    assert packages[0].duration == 20.0
    assert packages[0].target_model == "sora_2"


# ---------------------------------------------------------------------------
# ROUTE_MODEL 节点
# ---------------------------------------------------------------------------
def test_route_model_node_rebuilds_route_plan():
    nodes = object.__new__(WorkflowNodes)
    nodes.storage = _FakeStorage()

    state = WorkflowState.from_raw_script(
        "测试剧本", task_id="task_001", script_id="script_001"
    )
    instructions = _instructions(
        _prompt("woman holding a poster with readable text, slow pan")
    )
    instructions.route_plan = {"stale": True}
    state.domain.instructions = instructions

    nodes.route_model_node(state)

    plan = state.domain.instructions.route_plan
    assert plan is not None
    assert plan["decisions"][0]["target_model"] == "kling_3"
    assert "stale" not in plan
    assert state.execution.current_node == PipelineNode.ROUTE_MODEL
    assert nodes.storage.saved[0][0] == "prompt_converter_result.json"


def test_route_model_node_keeps_plan_scene_over_prompt_location():
    """计划场景与提示词地点冲突时，路由节点保留计划场景锚定（T-101）"""
    nodes = object.__new__(WorkflowNodes)
    nodes.storage = _FakeStorage()

    state = WorkflowState.from_raw_script(
        "测试剧本", task_id="task_003", script_id="script_003"
    )
    state.domain.contract = _scene_route_contract()
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            _prompt(
                "medium shot, a woman in a high school classroom",
                main_character="张晨",
            )
        ]
    )
    state.domain.shot_sequence = ShotSequence(
        shots=[ShotInfo(id="shot_001", scene_id="scene_002", description="楼道空镜")]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[VideoFragment(id="frag_001", shot_id="shot_001", duration=3.0)]
    )

    nodes.route_model_node(state)

    plan = state.domain.instructions.route_plan
    decision = plan["decisions"][0]
    assert decision["status"] == "ready"
    # 计划场景 scene_002 已有资产，提示词里的教室描述不得改写场景权威
    assert decision["warnings"] == []
    first_frame = next(
        ref for ref in decision["references"] if ref["role"] == "first_frame"
    )
    assert first_frame["asset_id"] == "scene_002"
    assert plan["blocked_fragments"] == []


def test_route_model_node_marks_pending_assets_when_required_not_ready():
    """计划内必需资产未就绪时必须标记 pending_assets，不能沿用 ready。"""
    nodes = object.__new__(WorkflowNodes)
    nodes.storage = _FakeStorage()

    state = WorkflowState.from_raw_script(
        "测试剧本", task_id="task_005", script_id="script_005"
    )
    state.domain.contract = _scene_route_contract()
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            _prompt(
                "medium shot, a woman in a high school classroom",
                main_character="张晨",
            )
        ]
    )
    state.domain.shot_sequence = ShotSequence(
        shots=[ShotInfo(id="shot_001", scene_id="scene_002", description="楼道空镜")]
    )
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[VideoFragment(id="frag_001", shot_id="shot_001", duration=3.0)]
    )
    state.domain.asset_plan = AssetPlanDocument(
        assets=[
            AssetSpec(
                asset_id="scene_002",
                asset_type=AssetType.SCENE,
                owner_name="楼道",
                image_prompt="a quiet hallway at night",
                status=AssetStatus.PENDING,
            )
        ]
    ).to_dict()

    nodes.route_model_node(state)

    decision = state.domain.instructions.route_plan["decisions"][0]
    assert decision["status"] == "pending_assets"
    assert any("required_assets_pending" in warning for warning in decision["warnings"])
    # P1-3：提示词已就绪、素材待生成、是否可执行三态分离
    assert decision["prompt_ready"] is True
    assert decision["assets_pending"] == ["scene_002"]
    assert decision["execution_ready"] is False
    assert "frag_001" not in state.domain.instructions.route_plan["blocked_fragments"]
    package = state.domain.instructions.route_plan["adapted_packages"][0]
    assert package["prompt_ready"] is True
    assert package["assets_pending"] == ["scene_002"]
    assert package["execution_ready"] is False


def _scene_route_contract() -> GlobalConsistencyContract:
    """教室 + 走廊两个场景资产，用于验证路由节点的场景锚定回写"""
    contract = GlobalConsistencyContract(script_id="s1", task_id="t1")
    contract.register_character("张晨", 1)
    contract.register_scene(
        SceneContract(
            scene_num=1,
            location="教室",
            time_of_day="afternoon",
            characters_in_scene=["张晨"],
        )
    )
    contract.register_scene(
        SceneContract(
            scene_num=2,
            location="走廊",
            time_of_day="dusk",
            characters_in_scene=["张晨"],
        )
    )
    for asset_id, owner_name in (("scene_001", "教室"), ("scene_002", "走廊")):
        contract.register_asset(
            AssetContract(
                asset_id=asset_id,
                asset_type="scene",
                owner_name=owner_name,
                asset_ref=f"/tmp/assets/{asset_id}.png",
                image_prompt=f"establishing shot of {owner_name}",
                status="generated",
            )
        )
    return contract


def test_route_plan_keeps_blocked_package_status():
    """路由重建不得把已阻断的包重置为 ready，否则告警与状态自相矛盾"""
    instructions = _instructions(_prompt("woman holding a poster with readable text"))
    packages = adapt_instructions(instructions, "runway_gen4")
    packages[0].status = "needs_manual_fix"

    plan = build_route_plan(packages, instructions)

    assert plan.decisions[0].status == "needs_manual_fix"
    assert packages[0].status == "needs_manual_fix"


def test_route_model_node_writes_silhouette_constraint():
    """服装关键字段缺失的角色资产：路由计划给出降级为剪影/背影的明确指令（P0-6）"""
    nodes = object.__new__(WorkflowNodes)
    nodes.storage = _FakeStorage()

    state = WorkflowState.from_raw_script(
        "测试剧本", task_id="task_004", script_id="script_004"
    )
    contract = GlobalConsistencyContract(script_id="s1", task_id="t1")
    contract.register_character("沙发人影", 1, "黑色连帽外套")
    contract.register_asset(
        AssetContract(
            asset_id="char_002",
            asset_type="character_sheet",
            owner_name="沙发人影",
            asset_ref="",
            image_prompt="a looming human silhouette in an armchair",
            status="pending",
        )
    )
    state.domain.contract = contract
    state.domain.instructions = _instructions(
        _prompt(
            "a dark human silhouette sinks into the sofa", main_character="沙发人影"
        )
    )
    state.domain.asset_plan = AssetPlanDocument(
        assets=[
            AssetSpec(
                asset_id="char_002",
                asset_type=AssetType.CHARACTER_SHEET,
                owner_name="沙发人影",
                image_prompt="a looming human silhouette in an armchair",
                status=AssetStatus.PENDING,
                metadata={
                    "requires_special_attention": True,
                    "outfit_missing_fields": ["类型", "颜色", "材质"],
                    "attention_reason": "剧本与片段均未提供",
                },
            )
        ]
    ).to_dict()

    nodes.route_model_node(state)

    plan = state.domain.instructions.route_plan
    assert plan is not None
    decision = plan["decisions"][0]
    assert decision["degraded_assets"][0]["asset_id"] == "char_002"
    assert decision["degraded_assets"][0]["constraint"] == "silhouette / back view"
    assert any("剪影/背影" in warning for warning in decision["warnings"])
    assert any("剪影/背影" in warning for warning in plan["warnings"])


def test_route_model_node_does_not_block_on_failure():
    nodes = object.__new__(WorkflowNodes)
    nodes.storage = _FakeStorage()

    state = WorkflowState.from_raw_script(
        "测试剧本", task_id="task_002", script_id="script_002"
    )

    nodes.route_model_node(state)

    assert state.domain.instructions is None
    assert state.execution.current_node == PipelineNode.ROUTE_MODEL


def test_schema_version_is_a_fixed_contract_version():
    """领域产物 schema 版本必须是固定契约版本，不随发行版号漂移"""
    assert PENSHOT_SCHEMA_VERSION == "1.0"
    # 发行版号只用于包元数据；rc/final 升级不得改变产物字段
    assert PENSHOT_SCHEMA_VERSION != penshot.__version__


def test_schema_version_matches_shared_contract_major():
    """产物契约版本与共享契约 schema_version 的主版本必须一致"""
    shared_major = FilmPlan.model_fields["schema_version"].annotation.__args__[0]
    assert shared_major.split(".")[0] == PENSHOT_SCHEMA_VERSION.split(".")[0]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
