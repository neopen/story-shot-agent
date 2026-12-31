from penshot.core.domain.quality_loop.models import (
    ReviewDimension,
    ReviewSeverity,
    SemanticFinding,
)
from penshot.core.domain.quality_loop.orchestration import (
    build_non_conflicting_batches,
    compare_findings,
    group_findings_by_root_cause,
    prioritize_findings,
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
        target_refs=[output] if output else [],
        confidence=0.95,
    )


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
