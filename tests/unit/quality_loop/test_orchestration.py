from types import SimpleNamespace

from penshot.core.domain.quality_loop.models import (
    ReviewDimension,
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.orchestration import (
    HumanReviewRecord,
    RepairBudget,
    build_non_conflicting_batches,
    compare_findings,
    group_findings_by_root_cause,
    prioritize_findings,
    run_repair_loop,
)
from penshot.core.domain.quality_loop.repair_executors import (
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
)


def finding(
    code="SCRIPT_EVENT_NOT_COVERED",
    *,
    severity=ReviewSeverity.BLOCKING,
    source="event-1",
    output="shot-1",
    dimension=ReviewDimension.FIDELITY,
):
    return SemanticFinding(
        code=code,
        dimension=dimension,
        severity=severity,
        message=code,
        source_refs=[source] if source else [],
        output_refs=[output] if output else [],
        confidence=0.95,
    )


class State:
    def __init__(self):
        self.domain = SimpleNamespace(shot_sequence=[])


def test_prioritize_blocking_fidelity_before_warning_continuity():
    warning = finding(
        "CONTINUITY_CONFLICT",
        severity=ReviewSeverity.WARNING,
        dimension=ReviewDimension.CONTINUITY,
    )
    blocking = finding()
    assert prioritize_findings([warning, blocking])[0] == blocking
    assert "source_coverage" in group_findings_by_root_cause([blocking])


def test_compare_findings_detects_resolved_and_introduced():
    before = [finding()]
    after = [finding("DIALOGUE_MEANING_DRIFT", source="d1", output="s2")]
    diff = compare_findings(before, after)
    assert diff["resolved_issue_codes"] == ["SCRIPT_EVENT_NOT_COVERED"]
    assert diff["introduced_issue_codes"] == ["DIALOGUE_MEANING_DRIFT"]
    assert not diff["improved"]


def test_conflicting_targets_are_separated_into_batches():
    actions = [
        {"action_id": "a", "target_refs": ["shot-1"]},
        {"action_id": "b", "target_refs": ["shot-1", "source-2"]},
        {"action_id": "c", "target_refs": ["shot-3"]},
    ]
    batches = build_non_conflicting_batches(actions)
    assert [[a["action_id"] for a in batch] for batch in batches] == [["a", "c"], ["b"]]


def test_repair_loop_executes_then_reaudits_and_passes():
    state = State()
    registry = RepairExecutorRegistry()

    def repair(context):
        context.state.domain.shot_sequence.append("event-1")
        return RepairExecutionResult(
            action_id=context.action.action_id,
            issue_code=context.action.issue_code,
            executor="test",
            status=RepairStatus.REPAIRED,
            message="restored",
            modified_refs=["event-1"],
        )

    registry.register("SCRIPT_EVENT_NOT_COVERED", repair)
    initial = finding(output=None)

    def audit(current):
        return [] if "event-1" in current.domain.shot_sequence else [initial]

    report = run_repair_loop(state, [initial], registry, audit)
    assert report.status == "passed"
    assert report.actions_executed == 1
    assert report.resolved_issue_codes == ["SCRIPT_EVENT_NOT_COVERED"]
    assert state.domain.shot_sequence == ["event-1"]


def test_repair_loop_stops_on_no_progress_and_requires_human():
    state = State()
    registry = RepairExecutorRegistry()
    initial = finding(output=None)
    report = run_repair_loop(state, [initial], registry, lambda _: [initial])
    assert report.status == "human_review_required"
    assert report.stop_reason == "no_measurable_improvement"
    assert report.requires_human_review


def test_repair_loop_stops_on_new_blocking_issue():
    state = State()
    registry = RepairExecutorRegistry()

    def repair(context):
        context.state.domain.shot_sequence.append("event-1")
        return RepairExecutionResult(
            action_id=context.action.action_id,
            issue_code=context.action.issue_code,
            executor="test",
            status=RepairStatus.REPAIRED,
            message="changed",
            modified_refs=["event-1"],
        )

    registry.register("SCRIPT_EVENT_NOT_COVERED", repair)
    initial = finding(output=None)
    introduced = finding("DIALOGUE_MEANING_DRIFT", source="d1", output="shot-2")
    report = run_repair_loop(state, [initial], registry, lambda _: [introduced])
    assert report.status == "human_review_required"
    assert report.stop_reason == "repair_introduced_new_blocking_findings"
    assert report.introduced_issue_codes == ["DIALOGUE_MEANING_DRIFT"]


def test_human_review_is_single_use_and_never_skips_reaudit():
    record = HumanReviewRecord(review_id="review-1")
    record.resolve(reviewer="reviewer", decision="approve", approved_action_ids=["a1"])
    assert record.status == "resolved"
    assert record.requires_reaudit is True
    try:
        record.resolve(reviewer="reviewer", decision="approve")
    except ValueError:
        pass
    else:
        raise AssertionError("resolved review must not be reusable")


def test_budget_validation():
    try:
        RepairBudget(max_rounds=0)
    except ValueError:
        pass
    else:
        raise AssertionError("zero rounds must be rejected")


def test_reflection_planner_reserves_terminal_index_for_budget_stop():
    from penshot.core.domain.quality_loop.reflection import plan_reflection

    allowed = plan_reflection([finding()], max_rounds=3, round_index=2)
    exhausted = plan_reflection([finding()], max_rounds=3, round_index=3)
    assert len(allowed.rounds[0].actions) == 1
    assert exhausted.requires_human_review


def test_persisted_history_consumes_round_budget_but_clean_review_passes():
    state = State()
    registry = RepairExecutorRegistry()
    old_history = [
        {"round_index": 1, "finding_fingerprint": "old"},
        {"round_index": 2, "finding_fingerprint": "old2"},
        {"round_index": 3, "finding_fingerprint": "old3"},
    ]
    report = run_repair_loop(state, [], registry, lambda _: [], history=old_history)
    assert report.status == "passed"


def test_human_review_partial_approval_tracks_action_ids():
    record = HumanReviewRecord(review_id="review-2")
    record.resolve(
        reviewer="editor",
        decision="partial",
        approved_action_ids=["a"],
        rejected_action_ids=["b"],
        comment="只批准安全动作",
    )
    assert record.approved_action_ids == ["a"]
    assert record.rejected_action_ids == ["b"]


def test_dependency_actions_are_scheduled_in_later_batch():
    actions = [
        {"action_id": "remove", "target_refs": ["shot-1"], "depends_on": []},
        {
            "action_id": "continuity",
            "target_refs": ["shot-2"],
            "depends_on": ["remove"],
        },
        {"action_id": "independent", "target_refs": ["shot-3"], "depends_on": []},
    ]
    batches = build_non_conflicting_batches(actions)
    assert {a["action_id"] for a in batches[0]} == {"remove", "independent"}
    assert [a["action_id"] for a in batches[1]] == ["continuity"]


def test_dependency_cycle_is_rejected():
    actions = [
        {"action_id": "a", "target_refs": [], "depends_on": ["b"]},
        {"action_id": "b", "target_refs": [], "depends_on": ["a"]},
    ]
    try:
        build_non_conflicting_batches(actions)
    except ValueError as exc:
        assert "循环" in str(exc)
    else:
        raise AssertionError("dependency cycle must be rejected")


def test_multi_reviewer_consensus_requires_multiple_blocking_votes():
    from penshot.core.domain.quality_loop.models import SemanticReviewResult
    from penshot.core.domain.quality_loop.semantic_review import merge_semantic_reviews

    blocking = finding()
    warning = finding(severity=ReviewSeverity.WARNING)
    merged_one = merge_semantic_reviews(
        [
            SemanticReviewResult(provider="reviewer-a", findings=[blocking]),
        ]
    )
    assert merged_one.findings[0].severity == ReviewSeverity.WARNING
    merged_two = merge_semantic_reviews(
        [
            SemanticReviewResult(provider="reviewer-a", findings=[blocking]),
            SemanticReviewResult(provider="reviewer-b", findings=[blocking]),
        ]
    )
    assert merged_two.findings[0].severity == ReviewSeverity.BLOCKING
    merged_disagree = merge_semantic_reviews(
        [
            SemanticReviewResult(provider="reviewer-a", findings=[blocking]),
            SemanticReviewResult(provider="reviewer-b", findings=[warning]),
        ]
    )
    assert merged_disagree.findings[0].severity == ReviewSeverity.WARNING
