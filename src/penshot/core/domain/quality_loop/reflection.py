"""有限反思规划器：按码表生成定向动作，不负责直接改写产物。"""

from collections import defaultdict

from penshot.core.domain.quality_loop.finding_codes import get_finding_spec
from penshot.core.domain.quality_loop.models import (
    ReflectionPlan,
    ReflectionRound,
    RepairAction,
    ReviewSeverity,
    SemanticFinding,
)


def plan_reflection(
    findings: list[SemanticFinding],
    *,
    max_rounds: int = 3,
    round_index: int = 1,
    previously_attempted: set[str] | None = None,
) -> ReflectionPlan:
    if max_rounds < 1:
        raise ValueError("max_rounds 必须至少为 1")
    attempted = previously_attempted or set()
    blocking = [f for f in findings if f.severity == ReviewSeverity.BLOCKING]
    grouped: dict[str, list[SemanticFinding]] = defaultdict(list)
    for finding in blocking:
        grouped[finding.code].append(finding)
    actions: list[RepairAction] = []
    unresolved: list[str] = []
    seen_targets: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
    for code, group in grouped.items():
        spec = get_finding_spec(code)
        if (
            round_index >= max_rounds
            or code in attempted
            or spec is None
            or spec.repair_kind not in {"rule", "semantic"}
        ):
            unresolved.append(code)
            continue
        for finding in group:
            dedupe_key = (
                code,
                tuple(sorted(finding.source_refs)),
                tuple(sorted(finding.target_refs)),
            )
            if dedupe_key in seen_targets:
                continue
            seen_targets.add(dedupe_key)
            refs = sorted({ref for ref in finding.target_refs + finding.source_refs})
            actions.append(
                RepairAction(
                    action_id=f"repair:{round_index}:{code}:{len(actions) + 1}",
                    issue_code=code,
                    target_refs=refs,
                    instruction=finding.expected or spec.description,
                    expected_invariants=[
                        "保留所有未涉及来源元素",
                        "不引入无来源剧情",
                        "修复后重新执行完整审查",
                    ],
                )
            )
    action_by_code: dict[str, list[RepairAction]] = defaultdict(list)
    for action in actions:
        action_by_code[action.issue_code].append(action)
    for action in actions:
        spec = get_finding_spec(action.issue_code)
        dependency_codes = spec.depends_on_codes if spec is not None else ()
        action.depends_on = [
            dependency.action_id
            for code in dependency_codes
            for dependency in action_by_code.get(code, [])
        ]
    status = (
        "repair_planned"
        if actions
        else ("human_review_required" if unresolved else "no_action")
    )
    return ReflectionPlan(
        status=status,
        max_rounds=max_rounds,
        rounds=[
            ReflectionRound(
                round_index=round_index,
                detected_issue_codes=list(grouped),
                actions=actions,
                unresolved_issue_codes=unresolved,
                status=status,
            )
        ],
        unresolved_issue_codes=unresolved,
        requires_human_review=bool(unresolved),
    )
