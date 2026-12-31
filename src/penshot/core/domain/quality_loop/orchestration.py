"""Finding 排序、冲突批次与修复前后差异比较（纯领域工具）。"""

from __future__ import annotations

from typing import Any

from .finding_codes import derive_fingerprint, get_finding_spec
from .models import ReviewSeverity, SemanticFinding


def group_findings_by_root_cause(
    findings: list[SemanticFinding],
) -> dict[str, list[SemanticFinding]]:
    grouped: dict[str, list[SemanticFinding]] = {}
    for finding in prioritize_findings(findings):
        spec = get_finding_spec(finding.code)
        root = spec.root_cause if spec is not None else "unclassified"
        grouped.setdefault(root, []).append(finding)
    return grouped


def _priority(finding: SemanticFinding) -> tuple[int, int, float, str]:
    severity = {
        ReviewSeverity.BLOCKING: 0,
        ReviewSeverity.WARNING: 1,
        ReviewSeverity.INFO: 2,
    }[finding.severity]
    dimension_order = {
        "fidelity": 0,
        "completeness": 1,
        "continuity": 2,
        "prompt_alignment": 3,
        "visualizability": 4,
        "production_readiness": 5,
    }
    return (
        severity,
        dimension_order.get(finding.dimension.value, 9),
        -finding.confidence,
        finding.code,
    )


def prioritize_findings(findings: list[SemanticFinding]) -> list[SemanticFinding]:
    """先处理阻断级忠实度/完整性，再处理连续性等问题，结果稳定可复现。"""
    return sorted(findings, key=_priority)


def order_actions_by_dependencies(
    actions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """稳定拓扑排序；依赖缺失或存在循环时拒绝自动执行。"""
    by_id = {str(action.get("action_id")): action for action in actions}
    indegree = {action_id: 0 for action_id in by_id}
    children: dict[str, list[str]] = {action_id: [] for action_id in by_id}
    for action_id, action in by_id.items():
        for dependency in action.get("depends_on") or []:
            if dependency not in by_id:
                raise ValueError(f"修复动作依赖不存在：{dependency}")
            indegree[action_id] += 1
            children[dependency].append(action_id)
    ready = sorted(action_id for action_id, degree in indegree.items() if degree == 0)
    ordered = []
    while ready:
        action_id = ready.pop(0)
        ordered.append(by_id[action_id])
        for child in sorted(children[action_id]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    if len(ordered) != len(actions):
        raise ValueError("修复动作依赖存在循环，禁止自动执行")
    return ordered


def build_non_conflicting_batches(
    actions: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """同一输出目标的动作不得并行；依赖动作必须进入后续批次。"""
    ordered = order_actions_by_dependencies(actions)
    batches: list[list[dict[str, Any]]] = []
    occupied: list[set[str]] = []
    batch_by_id: dict[str, int] = {}
    for action in ordered:
        action_id = str(action.get("action_id"))
        refs = set(action.get("target_refs") or [])
        dependencies = action.get("depends_on") or []
        min_batch = max((batch_by_id[d] + 1 for d in dependencies), default=0)
        placed = False
        for index in range(min_batch, len(batches)):
            if not refs.intersection(occupied[index]):
                batches[index].append(action)
                occupied[index].update(refs)
                batch_by_id[action_id] = index
                placed = True
                break
        if not placed:
            batches.append([action])
            occupied.append(set(refs))
            batch_by_id[action_id] = len(batches) - 1
    return batches


def compare_findings(
    before: list[SemanticFinding], after: list[SemanticFinding]
) -> dict[str, Any]:
    """按 Finding 指纹比较修复前后审查结果，识别解决、残留和新引入问题。"""

    def key(f: SemanticFinding) -> str:
        return f.fingerprint or derive_fingerprint(f.code, f.target_refs)

    old = {key(f): f for f in before if f.severity == ReviewSeverity.BLOCKING}
    new = {key(f): f for f in after if f.severity == ReviewSeverity.BLOCKING}
    resolved = [old[k] for k in old.keys() - new.keys()]
    persistent = [new[k] for k in old.keys() & new.keys()]
    introduced = [new[k] for k in new.keys() - old.keys()]
    return {
        "resolved_issue_codes": sorted({f.code for f in resolved}),
        "persistent_issue_codes": sorted({f.code for f in persistent}),
        "introduced_issue_codes": sorted({f.code for f in introduced}),
        "resolved_count": len(resolved),
        "persistent_count": len(persistent),
        "introduced_count": len(introduced),
        "improved": bool(resolved) and not introduced,
        "clean": not new,
    }


__all__ = [
    "build_non_conflicting_batches",
    "compare_findings",
    "group_findings_by_root_cause",
    "order_actions_by_dependencies",
    "prioritize_findings",
]
