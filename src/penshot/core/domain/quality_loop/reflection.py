"""有限反思规划器：按根因生成定向动作，不负责直接改写产物。"""

from collections import defaultdict

from penshot.core.domain.quality_loop.models import (
    ReflectionPlan,
    ReflectionRound,
    RepairAction,
    ReviewSeverity,
    SemanticFinding,
)

DEFAULT_HINTS = {
    "SCRIPT_EVENT_NOT_COVERED": "仅补齐缺失事件对应的镜头；不得新增原剧本没有的情节。",
    "SCRIPT_DIALOGUE_NOT_COVERED": "恢复缺失对白及其来源 ID；保留原文、说话人与发声属性。",
    "UNKNOWN_SOURCE_ELEMENT_REFERENCE": "核对并替换失效来源引用，不得猜测来源 ID。",
    "SOURCE_EVENT_ORDER_INVERSION": "核验是否为有意闪回/交叉剪辑；无叙事依据时恢复顺序。",
    "UNSUPPORTED_PLOT_ADDITION": "删除没有原文证据的新增情节或明确标注为可选创作提案。",
    "DIALOGUE_MEANING_DRIFT": "按原文恢复对白语义，不得只追求提示词流畅而改写台词。",
}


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
        if round_index >= max_rounds or code in attempted or code not in DEFAULT_HINTS:
            unresolved.append(code)
            continue
        for finding in group:
            dedupe_key = (
                code,
                tuple(sorted(finding.source_refs)),
                tuple(sorted(finding.output_refs)),
            )
            if dedupe_key in seen_targets:
                continue
            seen_targets.add(dedupe_key)
            refs = sorted({ref for ref in finding.output_refs + finding.source_refs})
            actions.append(
                RepairAction(
                    action_id=f"repair:{round_index}:{code}:{len(actions) + 1}",
                    issue_code=code,
                    target_refs=refs,
                    instruction=finding.repair_hint or DEFAULT_HINTS[code],
                    expected_invariants=[
                        "保留所有未涉及来源元素",
                        "不引入无来源剧情",
                        "修复后重新执行完整审查",
                    ],
                )
            )
    # 明确依赖：先移除无依据剧情，再处理可能受其影响的连续性；先恢复对白语义，再处理提示词对齐。
    dependency_codes = {
        "CONTINUITY_CONFLICT": ["UNSUPPORTED_PLOT_ADDITION"],
        "PROMPT_ALIGNMENT_DRIFT": ["DIALOGUE_MEANING_DRIFT"],
    }
    action_by_code: dict[str, list[RepairAction]] = defaultdict(list)
    for action in actions:
        action_by_code[action.issue_code].append(action)
    for action in actions:
        action.depends_on = [
            dependency.action_id
            for code in dependency_codes.get(action.issue_code, [])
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
