from penshot.core.domain.quality_loop.evaluation import (
    EvaluationCase,
    EvaluationObservation,
    summarize_evaluation,
)
from penshot.core.domain.quality_loop.gate import build_quality_gate
from penshot.core.domain.quality_loop.models import (
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.repair_executors import (
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
    execute_repair_plan,
)
from penshot.core.domain.quality_loop.repair_state import (
    RepairState,
    plan_repair_round,
)
from penshot.core.domain.quality_loop.semantic_review import normalize_semantic_result


def test_semantic_review_downgrades_low_confidence_blocker():
    result = normalize_semantic_result(
        {
            "findings": [
                {
                    "code": "UNSUPPORTED_PLOT_ADDITION",
                    "severity": "blocking",
                    "message": "疑似新增情节",
                    "confidence": 0.6,
                }
            ]
        }
    )
    assert result.findings[0].severity == ReviewSeverity.WARNING


def test_quality_gate_blocks_on_high_confidence_issue():
    finding = SemanticFinding(
        code="UNSUPPORTED_PLOT_ADDITION",
        severity="blocking",
        message="新增情节",
        confidence=0.98,
        source_refs=["e1"],
        target_refs=["s2"],
    )
    report = build_quality_gate([finding])
    assert report.status == "blocked"
    assert report.blocking_findings[0].code == finding.code


def test_repair_planner_is_bounded_and_targeted():
    finding = SemanticFinding(
        code="PROMPT_SOURCE_ACTION_LOST",
        severity="blocking",
        message="缺失动作",
        confidence=0.99,
        source_refs=["e2"],
        target_refs=["frag_001"],
        expected="补回动作",
        source="llm_audit",
    )
    state = RepairState()
    plan = plan_repair_round(
        [finding],
        state,
        expected_revision=1,
        llm_enabled=True,
        stage_targets={"convert_prompt": ["frag_001"]},
        budget_limits={"max_rounds": 1, "max_actions": 1},
    )
    assert plan.round is not None
    assert plan.round["actions"][0]["target_refs"] == ["frag_001"]
    exhausted = plan_repair_round(
        [finding],
        state,
        expected_revision=1,
        llm_enabled=True,
        stage_targets={"convert_prompt": ["frag_001"]},
        budget_limits={"max_rounds": 1},
    )
    assert exhausted.reason is not None
    assert exhausted.manual_findings


def test_evaluation_summary_reports_coverage_and_invention():
    cases = [
        EvaluationCase(case_id="c1", script="...", expected_source_refs=["e1", "e2"])
    ]
    observations = [
        EvaluationObservation(
            case_id="c1",
            covered_source_refs=["e1"],
            invented_plot_facts=["新增人物"],
            blocking_issues=1,
            review_score=65,
        )
    ]
    report = summarize_evaluation(cases, observations)
    assert report.source_coverage == 0.5
    assert report.blocking_case_rate == 1
    assert report.failed_case_ids == ["c1"]


def test_repair_planner_stops_when_attempt_limit_reached():
    finding = SemanticFinding(
        code="PROMPT_SOURCE_ACTION_LOST",
        severity="blocking",
        message="缺失动作",
        source_refs=["e1"],
        target_refs=["frag_001"],
        expected="补回动作",
        source="llm_audit",
    )
    state = RepairState()
    state.phase = "reauditing"
    state.ledger[finding.fingerprint] = {"attempt": 2}
    plan = plan_repair_round(
        [finding],
        state,
        expected_revision=1,
        llm_enabled=True,
        stage_targets={"convert_prompt": ["frag_001"]},
        budget_limits={"max_attempts_per_finding": 2},
    )
    assert plan.round is None
    assert plan.reason == "max_attempts_per_finding"


def test_repair_planner_routes_registered_rule_code_to_registry():
    from penshot.core.domain.quality_loop.domain_repairers import (
        build_default_domain_repair_registry,
    )

    registry = build_default_domain_repair_registry()
    finding = SemanticFinding(
        code="PROMPT_EMPTY",
        severity="blocking",
        message="提示词为空",
        target_refs=["frag_001"],
        expected="补齐提示词",
    )
    state = RepairState()
    plan = plan_repair_round(
        [finding],
        state,
        expected_revision=1,
        llm_enabled=False,
        stage_targets={"convert_prompt": ["frag_001"]},
        registry=registry,
        include_rule=True,
    )
    assert plan.round is not None
    action = plan.round["actions"][0]
    assert action["executor_kind"] == "rule"
    assert action["executor_ref"] == "PROMPT_EMPTY"


def test_repair_executor_registry_executes_only_registered_issue_code():
    from types import SimpleNamespace

    registry = RepairExecutorRegistry()
    finding = SemanticFinding(
        code="SCRIPT_DIALOGUE_NOT_COVERED",
        severity="blocking",
        message="对白缺失",
        confidence=0.99,
        source_refs=["dialogue-1"],
    )
    plan = {
        "rounds": [
            {
                "actions": [
                    {
                        "action_id": "a1",
                        "issue_code": finding.code,
                        "target_refs": ["dialogue-1"],
                        "instruction": "补齐对白",
                    }
                ]
            }
        ]
    }

    class State:
        def __init__(self):
            self.domain = SimpleNamespace(shot_sequence=[])

    state = State()

    def repair(ctx):
        ctx.state.domain.shot_sequence.append("dialogue-1")
        return RepairExecutionResult(
            action_id=ctx.action.action_id,
            issue_code=ctx.action.issue_code,
            executor="test",
            status=RepairStatus.REPAIRED,
            message="已补齐对白",
            modified_refs=["dialogue-1"],
        )

    registry.register("SCRIPT_DIALOGUE_NOT_COVERED", repair, name="dialogue-repair")
    results = execute_repair_plan(plan, [finding], state, registry, round_index=1)
    assert results[0].status == RepairStatus.REPAIRED
    assert results[0].modified_refs == ["dialogue-1"]
    assert state.domain.shot_sequence == ["dialogue-1"]


def test_repair_executor_rejects_out_of_scope_modified_refs():
    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        severity="blocking",
        message="动作缺失",
        confidence=0.99,
        source_refs=["event-1"],
    )
    plan = {
        "rounds": [
            {
                "actions": [
                    {
                        "action_id": "a1",
                        "issue_code": finding.code,
                        "target_refs": ["event-1"],
                        "instruction": "补齐动作",
                    }
                ]
            }
        ]
    }
    registry = RepairExecutorRegistry()

    def bad_executor(ctx):
        return RepairExecutionResult(
            action_id=ctx.action.action_id,
            issue_code=ctx.action.issue_code,
            executor="bad",
            status=RepairStatus.REPAIRED,
            message="尝试越权",
            modified_refs=["unrelated-shot"],
        )

    registry.register(finding.code, bad_executor)
    results = execute_repair_plan(plan, [finding], {}, registry, round_index=1)
    assert results[0].status == RepairStatus.REJECTED


def test_repair_executor_missing_handler_requires_manual_review():
    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        severity="blocking",
        message="动作缺失",
        confidence=0.99,
        source_refs=["event-1"],
    )
    plan = {
        "rounds": [
            {
                "actions": [
                    {
                        "action_id": "a1",
                        "issue_code": finding.code,
                        "target_refs": ["event-1"],
                        "instruction": "补齐动作",
                    }
                ]
            }
        ]
    }
    results = execute_repair_plan(
        plan, [finding], {}, RepairExecutorRegistry(), round_index=1
    )
    assert results[0].status == RepairStatus.MANUAL
