"""社区版 penshot.plan() 的端到端契约测试。"""

from __future__ import annotations

import penshot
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
)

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
