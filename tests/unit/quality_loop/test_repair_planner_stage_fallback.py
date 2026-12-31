from penshot.core.domain.quality_loop.models import ReviewSeverity, SemanticFinding
from penshot.core.domain.quality_loop.repair_executors import RepairExecutorRegistry
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    evaluate_reaudit,
    plan_repair_round,
)


def _registry(*codes: str) -> RepairExecutorRegistry:
    registry = RepairExecutorRegistry()
    for code in codes:
        registry.register(code, lambda context: None)
    return registry


def _dialogue_missing() -> SemanticFinding:
    return SemanticFinding(
        code="DIALOGUE_MISSING",
        severity=ReviewSeverity.BLOCKING,
        message="对话缺失",
    )


def test_unactionable_rule_finding_does_not_block_later_stage():
    state = RepairState()
    finding = SemanticFinding(
        code="SHOT_REPETITIVE",
        severity=ReviewSeverity.WARNING,
        message="镜头类型重复连续",
        target_refs=["shot_004"],
    )

    plan = plan_repair_round(
        [_dialogue_missing(), finding],
        state,
        expected_revision=1,
        llm_enabled=True,
        stage_targets={
            "parse_script": ["elem_001"],
            "segment_shot": ["shot_004", "shot_005"],
        },
        registry=_registry("DIALOGUE_MISSING", "SHOT_REPETITIVE"),
        include_rule=True,
        now=100.0,
    )

    assert plan.round is not None
    assert plan.stage == "segment_shot"
    assert plan.round["stage"] == "segment_shot"
    assert plan.round["actions"][0]["issue_code"] == "SHOT_REPETITIVE"
    assert plan.round["actions"][0]["target_refs"] == ["shot_004"]
    assert [item.code for item in plan.manual_findings] == ["DIALOGUE_MISSING"]
    assert plan.reason == "missing_target_refs"
    assert state.phase == "planned"

    manual = plan.manual_findings[0]
    verdict = evaluate_reaudit(plan.round, [manual])
    assert verdict["action"] == "continue"
    assert manual.fingerprint in verdict["persistent"]
    assert verdict["introduced_in_rebuilt"] == []
    assert verdict["introduced_outside"] == []


def test_planner_falls_back_to_semantic_group_in_same_stage():
    state = RepairState()
    semantic = SemanticFinding(
        code="SCRIPT_ELEMENT_TEXT_DRIFT",
        severity=ReviewSeverity.BLOCKING,
        message="元素文本漂移",
        source="llm_audit",
        source_refs=["elem_001"],
        target_refs=["elem_001"],
    )

    plan = plan_repair_round(
        [_dialogue_missing(), semantic],
        state,
        expected_revision=1,
        llm_enabled=True,
        stage_targets={"parse_script": ["elem_001"]},
        registry=_registry("DIALOGUE_MISSING"),
        include_rule=True,
        now=100.0,
    )

    assert plan.round is not None
    assert plan.stage == "parse_script"
    action = plan.round["actions"][0]
    assert action["issue_code"] == "SCRIPT_ELEMENT_TEXT_DRIFT"
    assert action["executor_kind"] == "llm"
    assert action["target_refs"] == ["elem_001"]
    assert [item.code for item in plan.manual_findings] == ["DIALOGUE_MISSING"]
    assert plan.reason == "missing_target_refs"


def test_planner_returns_manual_when_all_findings_unactionable():
    state = RepairState()

    plan = plan_repair_round(
        [_dialogue_missing()],
        state,
        expected_revision=1,
        llm_enabled=True,
        stage_targets={"parse_script": ["elem_001"]},
        registry=_registry("DIALOGUE_MISSING"),
        include_rule=True,
        now=100.0,
    )

    assert plan.round is None
    assert plan.stage == "parse_script"
    assert plan.reason == "missing_target_refs"
    assert [item.code for item in plan.manual_findings] == ["DIALOGUE_MISSING"]
    assert state.phase == "idle"
