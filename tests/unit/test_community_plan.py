"""社区版 penshot.plan() 的端到端契约测试。"""

from __future__ import annotations

import json
from pathlib import Path

import penshot
from penshot.core.contracts import FilmPlan
from penshot.engine.community.pipeline import apply_continuity_result
from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityCheckResult,
    ContinuityIssue,
    ContinuityIssueType,
    ContinuitySeverity,
)
from penshot.plugins import (
    FilmPlanEnhancer,
    Plugin,
    PluginCompatibility,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PortProvider,
)

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = "早晨，一个女孩在咖啡馆读书，阳光透过窗户。她抬头看向窗外，轻轻合上书。"


class _EnhancerPlugin(Plugin):
    """测试用增强插件。"""

    def __init__(
        self,
        manifest: PluginManifest,
        enhancers: tuple[FilmPlanEnhancer, ...],
    ) -> None:
        self.manifest = manifest
        self._enhancers = enhancers

    def capabilities(self):
        return ()

    def enhancers(self) -> tuple[FilmPlanEnhancer, ...]:
        return self._enhancers


def test_plan_runs_rule_pipeline_without_llm():
    plan = penshot.plan(SCRIPT)

    assert plan.script.content == SCRIPT
    assert plan.shots
    assert plan.fragments
    assert plan.prompts


def test_plan_honours_policy_and_metadata():
    plan = penshot.plan(
        SCRIPT,
        policy={"max_fragment_duration": 4.0},
        metadata={"script_id": "demo_script"},
    )

    assert plan.script.script_id == "demo_script"
    assert all(fragment.duration_seconds <= 4.0 for fragment in plan.fragments)


def test_plan_applies_registered_plugin_enhancer():
    def enhance(candidate, context):
        assert context.phase == "after"
        candidate.script.title = "插件增强"
        return candidate

    plugin = _EnhancerPlugin(
        PluginManifest(
            manifest_version="1.0",
            plugin=PluginMetadata(
                plugin_id="community.test",
                plugin_version="1.0.0",
                edition="professional",
                capabilities=[],
            ),
            entrypoint="community.test:Plugin",
            compatibility=PluginCompatibility(api_version="1.0"),
            permissions=["workflow.extend"],
        ),
        enhancers=(FilmPlanEnhancer("after", enhance),),
    )
    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(plugin)

    plan = penshot.plan(SCRIPT, plugin_registry=registry)

    assert plan.script.title == "插件增强"


def test_planning_engine_port_is_used_unless_engine_is_explicit():
    """插件 planning_engine 端口优先于默认运行时，显式 engine 最高。"""
    calls: list[str] = []

    class _Engine:
        def plan(self, request):
            calls.append(request.script)
            data = json.loads(
                (
                    ROOT / "tests" / "fixtures" / "contracts" / "film-plan.json"
                ).read_text(encoding="utf-8")
            )
            return FilmPlan.model_validate(data)

    class _EnginePlugin(Plugin):
        def __init__(self) -> None:
            self.manifest = PluginManifest(
                manifest_version="1.0",
                plugin=PluginMetadata(
                    plugin_id="engine.port.test",
                    plugin_version="1.0.0",
                    edition="professional",
                    capabilities=[],
                ),
                entrypoint="engine.port.test:Plugin",
                compatibility=PluginCompatibility(api_version="1.0"),
            )

        def ports(self) -> tuple[PortProvider, ...]:
            return (PortProvider("planning_engine", _Engine),)

    registry = PluginRegistry().register(_EnginePlugin())

    penshot.plan(SCRIPT, plugin_registry=registry)
    assert calls == [SCRIPT]

    penshot.plan(SCRIPT, engine=_Engine(), plugin_registry=registry)
    assert calls == [SCRIPT, SCRIPT]


def test_continuity_result_is_written_into_film_plan():
    plan = penshot.plan(SCRIPT)
    scene_id = plan.scenes[0].scene_id
    shot_id = plan.shots[0].shot_id
    result = ContinuityCheckResult(
        passed=False,
        total_issues=1,
        issues=[
            ContinuityIssue(
                id="continuity_1",
                type=ContinuityIssueType.CHARACTER_MISSING,
                severity=ContinuitySeverity.MAJOR,
                description="角色在后续片段中缺失",
                scene_id=scene_id,
                shot_id=shot_id,
            )
        ],
        major_count=1,
    )

    updated = apply_continuity_result(plan, result)

    assert updated.continuity.score == 75.0
    assert updated.continuity.issues[0].code == "CHARACTER_MISSING"
    assert updated.continuity.issues[0].severity == "ERROR"
    assert [item.root for item in updated.continuity.issues[0].scene_ids] == [scene_id]
    assert [item.root for item in updated.continuity.issues[0].shot_ids] == [shot_id]


def test_continuity_states_persist_appearance_anchors():
    """角色/场景外观锚点应按镜头持久化，供下一片段提示词直接引用。"""
    from types import SimpleNamespace

    from penshot.engine.community.pipeline import _build_continuity_states

    plan = SimpleNamespace(
        characters=[SimpleNamespace(character_id="林然", name="林然", description="")],
        scenes=[
            SimpleNamespace(
                scene_id="scene_001", time_of_day="深夜", atmosphere="low_key"
            )
        ],
        shots=[
            SimpleNamespace(
                shot_id="shot_001", scene_id="scene_001", character_ids=["林然"]
            )
        ],
    )
    contract = SimpleNamespace(
        characters={
            "林然": SimpleNamespace(
                appearance_anchors={
                    "hairstyle": "long black hair",
                    "clothing": "gray-brown worn wool blanket",
                    "props": "old phone",
                }
            )
        }
    )

    character_states, scene_states = _build_continuity_states(plan, contract)

    assert character_states == [
        {
            "character_id": "林然",
            "shot_id": "shot_001",
            "appearance": (
                "hairstyle: long black hair; "
                "clothing: gray-brown worn wool blanket; "
                "props: old phone"
            ),
            "prop_ids": [],
        }
    ]
    assert scene_states == [
        {
            "scene_id": "scene_001",
            "shot_id": "shot_001",
            "time_of_day": "深夜",
            "lighting": "low_key",
            "prop_ids": [],
        }
    ]


def test_continuity_states_persist_and_remain_contract_valid():
    """持久化后的 continuity 仍必须通过 film-plan 契约校验。"""
    from penshot.core.contracts.shared.registry import (
        FILM_PLAN_SCHEMA,
        validator_for,
    )
    from penshot.utils.obj_utils import obj_to_dict

    plan = penshot.plan(SCRIPT)
    shot_id = plan.shots[0].shot_id
    scene_id = plan.scenes[0].scene_id
    result = ContinuityCheckResult(
        passed=True, total_issues=0, issues=[], major_count=0
    )

    updated = apply_continuity_result(
        plan,
        result,
        character_states=[
            {
                "character_id": "女孩",
                "shot_id": shot_id,
                "appearance": "clothing: white dress",
                "prop_ids": [],
            }
        ],
        scene_states=[
            {
                "scene_id": scene_id,
                "shot_id": shot_id,
                "time_of_day": "早晨",
                "lighting": "soft",
                "prop_ids": [],
            }
        ],
    )

    assert updated.continuity.character_states[0].appearance == "clothing: white dress"
    assert updated.continuity.scene_states[0].time_of_day == "早晨"

    errors = list(validator_for(FILM_PLAN_SCHEMA).iter_errors(obj_to_dict(updated)))
    assert errors == [], "\n".join(
        f"{list(error.path)}: {error.message}" for error in errors
    )
