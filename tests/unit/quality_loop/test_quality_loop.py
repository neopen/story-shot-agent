from penshot.core.domain.quality_loop.cycle import (
    mark_reflection_execution,
    prepare_reflection_cycle,
)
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
from penshot.core.domain.quality_loop.reflection import plan_reflection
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
        output_refs=["s2"],
    )
    report = build_quality_gate([finding])
    assert report.status == "blocked"
    assert report.blocking_findings[0].code == finding.code


def test_reflection_plan_is_bounded_and_targeted():
    finding = SemanticFinding(
        code="SCRIPT_DIALOGUE_NOT_COVERED",
        severity="blocking",
        message="缺失对白",
        confidence=0.99,
        source_refs=["e2"],
    )
    plan = plan_reflection([finding], max_rounds=2)
    assert plan.status == "repair_planned"
    assert plan.rounds[0].actions[0].target_refs == ["e2"]
    exhausted = plan_reflection([finding], max_rounds=2, round_index=2)
    assert exhausted.requires_human_review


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


def test_reflection_cycle_records_actions_and_requires_receipt():
    finding = SemanticFinding(
        code="SCRIPT_DIALOGUE_NOT_COVERED",
        severity="blocking",
        message="缺失对白",
        confidence=0.99,
        source_refs=["e9"],
        output_refs=["shot-2"],
    )
    plan, ledger = prepare_reflection_cycle([finding], max_rounds=3)
    assert plan.status == "repair_planned"
    assert ledger["execution_status"] == "not_executed"
    marked = mark_reflection_execution(ledger, executed_action_ids=[])
    assert marked["status"] == "human_review_required"
    assert marked["execution_status"] == "not_executed"


def test_reflection_cycle_stops_repeated_identical_findings():
    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        severity="blocking",
        message="缺失事件",
        confidence=0.99,
        source_refs=["e1"],
        output_refs=[],
    )
    _, first = prepare_reflection_cycle([finding], max_rounds=3)
    second_plan, second = prepare_reflection_cycle([finding], [first], max_rounds=3)
    assert second_plan.requires_human_review is True
    assert second_plan.status == "human_review_required"
    assert second["planned_action_ids"] == []


def test_reflection_cycle_marks_partial_execution_as_unresolved():
    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        severity="blocking",
        message="缺失事件",
        confidence=0.99,
        source_refs=["e1"],
    )
    _, ledger = prepare_reflection_cycle([finding], max_rounds=3)
    marked = mark_reflection_execution(ledger, executed_action_ids=[])
    assert marked["status"] == "human_review_required"


def test_repair_executor_registry_executes_only_registered_issue_code():
    from penshot.core.domain.quality_loop.repair_executors import (
        RepairExecutionResult,
        RepairExecutorRegistry,
        RepairStatus,
    )

    registry = RepairExecutorRegistry()
    finding = SemanticFinding(
        code="SCRIPT_DIALOGUE_NOT_COVERED",
        severity="blocking",
        message="对白缺失",
        confidence=0.99,
        source_refs=["dialogue-1"],
    )
    plan = plan_reflection([finding]).model_dump(mode="json")
    from types import SimpleNamespace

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
    from penshot.core.domain.quality_loop.repair_executors import execute_repair_plan

    results = execute_repair_plan(plan, [finding], state, registry, round_index=1)
    assert results[0].status == RepairStatus.REPAIRED
    assert results[0].modified_refs == ["dialogue-1"]
    assert state.domain.shot_sequence == ["dialogue-1"]


def test_repair_executor_rejects_out_of_scope_modified_refs():
    from penshot.core.domain.quality_loop.repair_executors import (
        RepairExecutionResult,
        RepairExecutorRegistry,
        RepairStatus,
        execute_repair_plan,
    )

    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        severity="blocking",
        message="动作缺失",
        confidence=0.99,
        source_refs=["event-1"],
    )
    plan = plan_reflection([finding]).model_dump(mode="json")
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
    from penshot.core.domain.quality_loop.repair_executors import (
        RepairExecutorRegistry,
        RepairStatus,
        execute_repair_plan,
    )

    finding = SemanticFinding(
        code="SCRIPT_EVENT_NOT_COVERED",
        severity="blocking",
        message="动作缺失",
        confidence=0.99,
        source_refs=["event-1"],
    )
    plan = plan_reflection([finding]).model_dump(mode="json")
    results = execute_repair_plan(
        plan, [finding], {}, RepairExecutorRegistry(), round_index=1
    )
    assert results[0].status == RepairStatus.MANUAL
