"""基于剧本事实的保守型领域修复器。

修复原则：只从 ParsedScript 复制可验证内容；不让修复器创作新剧情。
无法从结构化证据安全恢复的语义问题必须转人工审核。
"""

from __future__ import annotations

import re
from typing import Any

from penshot.core.domain.script_models import ElementType
from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType

from .repair_executors import (
    RepairContext,
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
)


def _source_element(context: RepairContext, element_id: str):
    parsed = getattr(getattr(context.state, "domain", None), "parsed_script", None)
    if parsed is None:
        return None, None
    for scene in parsed.scenes:
        for element in scene.elements:
            if element.id == element_id:
                return scene, element
    return None, None


def _current_sequence(context: RepairContext) -> ShotSequence | None:
    return getattr(getattr(context.state, "domain", None), "shot_sequence", None)


def _unique_shot_id(sequence: ShotSequence, element_id: str) -> str:
    base = "repair_" + re.sub(r"[^A-Za-z0-9_-]", "_", element_id)
    existing = {shot.id for shot in sequence.shots}
    candidate, index = base, 2
    while candidate in existing:
        candidate = f"{base}_{index}"
        index += 1
    return candidate


def _source_order_map(context: RepairContext) -> dict[str, tuple[int, int]]:
    """构建来源元素在剧本中的稳定顺序键。"""
    parsed = getattr(getattr(context.state, "domain", None), "parsed_script", None)
    if parsed is None:
        return {}
    order: dict[str, tuple[int, int]] = {}
    for scene_index, scene in enumerate(parsed.scenes):
        for element_index, element in enumerate(scene.elements):
            order[element.id] = (scene_index, element_index)
    return order


def _insert_shot_in_source_order(
    sequence: ShotSequence, shot: ShotInfo, source_order: dict[str, tuple[int, int]]
) -> None:
    """按来源元素顺序插入镜头，无法定位来源时退回尾部追加。"""
    keys = [
        source_order[element_id]
        for element_id in shot.element_ids
        if element_id in source_order
    ]
    if not keys:
        sequence.shots.append(shot)
        return
    target_key = min(keys)
    insert_at = len(sequence.shots)
    for index, existing in enumerate(sequence.shots):
        existing_keys = [
            source_order[element_id]
            for element_id in existing.element_ids
            if element_id in source_order
        ]
        if not existing_keys:
            continue
        if min(existing_keys) > target_key:
            insert_at = index
            break
        insert_at = index + 1
    sequence.shots.insert(insert_at, shot)


def _reflow_timeline(sequence: ShotSequence) -> None:
    """按镜头顺序重算连续时间线，避免新增镜头出现时间倒序或重叠。"""
    elapsed = 0.0
    for shot in sequence.shots:
        shot.start_time = round(elapsed, 3)
        elapsed += float(shot.duration)


def _recalculate_stats(sequence: ShotSequence) -> None:
    durations = [float(shot.duration) for shot in sequence.shots]
    sequence.stats = {
        **(sequence.stats or {}),
        "shot_count": len(sequence.shots),
        "total_duration": round(sum(durations), 3),
        "avg_shot_duration": round(sum(durations) / len(durations), 3)
        if durations
        else 0.0,
        "close_up_count": sum(
            shot.shot_type == ShotType.CLOSE_UP for shot in sequence.shots
        ),
        "wide_shot_count": sum(
            shot.shot_type in (ShotType.WIDE_SHOT, ShotType.LONG_SHOT)
            for shot in sequence.shots
        ),
    }


def _commit_sequence(context: RepairContext, sequence: ShotSequence) -> None:
    # 通过 DomainState 的 FilmPlan 适配器写回，不直接修改聚合根内部结构。
    context.state.domain.shot_sequence = sequence


def _base_result(
    context: RepairContext,
    *,
    status: RepairStatus,
    message: str,
    modified_refs: list[str] | None = None,
    evidence: dict[str, Any] | None = None,
):
    return RepairExecutionResult(
        action_id=context.action.action_id,
        issue_code=context.action.issue_code,
        executor="domain",
        status=status,
        message=message,
        target_refs=list(context.action.target_refs),
        modified_refs=modified_refs or [],
        evidence=evidence or {},
    )


class MissingEventRepairExecutor:
    name = "missing_event_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        sequence = _current_sequence(context)
        if sequence is None:
            return _base_result(
                context,
                status=RepairStatus.MANUAL,
                message="缺少当前镜头序列，无法安全补齐事件。",
            )
        source_ids = list(context.finding.source_refs)
        if not source_ids:
            source_ids = [
                ref
                for ref in context.action.target_refs
                if _source_element(context, ref)[1] is not None
            ]
        candidates = []
        for element_id in source_ids:
            scene, element = _source_element(context, element_id)
            if element is not None and element.type in (
                ElementType.ACTION,
                ElementType.SCENE,
            ):
                candidates.append((scene, element))
        if not candidates:
            return _base_result(
                context,
                status=RepairStatus.MANUAL,
                message="找不到可追溯的原剧本动作/场景元素，转人工审核。",
            )
        working = sequence.model_copy(deep=True)
        source_order = _source_order_map(context)
        added: list[str] = []
        for scene, element in candidates:
            if any(element.id in shot.element_ids for shot in working.shots):
                continue
            if not element.content.strip():
                continue
            # 内容逐字取自原剧本；不补写动作、因果或人物意图。
            shot = ShotInfo(
                id=_unique_shot_id(working, element.id),
                scene_id=scene.id,
                description=element.content,
                start_time=0.0,
                duration=max(0.5, float(element.duration)),
                shot_type=ShotType.ACTION
                if element.type == ElementType.ACTION
                else ShotType.WIDE_SHOT,
                main_character=element.character,
                element_ids=[element.id],
                confidence=min(float(element.confidence), 0.75),
            )
            _insert_shot_in_source_order(working, shot, source_order)
            added.append(element.id)
        if not added:
            return _base_result(
                context,
                status=RepairStatus.NO_CHANGE,
                message="目标事件已被覆盖或缺少可用原文内容。",
            )
        _reflow_timeline(working)
        _recalculate_stats(working)
        _commit_sequence(context, working)
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message=f"根据原剧本补充 {len(added)} 个事件镜头；未生成额外剧情。",
            modified_refs=added,
            evidence={
                "added_source_element_ids": added,
                "content_source": "ParsedScript",
            },
        )


class MissingDialogueRepairExecutor:
    name = "missing_dialogue_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        sequence = _current_sequence(context)
        if sequence is None:
            return _base_result(
                context,
                status=RepairStatus.MANUAL,
                message="缺少当前镜头序列，无法安全恢复对白。",
            )
        source_ids = list(context.finding.source_refs)
        if not source_ids:
            source_ids = [
                ref
                for ref in context.action.target_refs
                if _source_element(context, ref)[1] is not None
            ]
        candidates = []
        for element_id in source_ids:
            scene, element = _source_element(context, element_id)
            if element is not None and element.type == ElementType.DIALOGUE:
                candidates.append((scene, element))
        if not candidates:
            return _base_result(
                context,
                status=RepairStatus.MANUAL,
                message="找不到原剧本对白及说话人来源，转人工审核。",
            )
        working = sequence.model_copy(deep=True)
        source_order = _source_order_map(context)
        modified: list[str] = []
        for scene, element in candidates:
            existing = next(
                (shot for shot in working.shots if element.id in shot.element_ids), None
            )
            if existing:
                continue
            # 对白独立成镜并按来源顺序插入，避免改写已有画面主体镜头或造成时间线倒序。
            dialogue_shot = ShotInfo(
                id=_unique_shot_id(working, element.id),
                scene_id=scene.id,
                description=f"对白（{element.character or '说话人未标注'}）：{element.content}",
                start_time=0.0,
                duration=max(0.5, float(element.duration)),
                shot_type=ShotType.MEDIUM_SHOT,
                main_character=None,
                element_ids=[element.id],
                confidence=min(float(element.confidence), 0.7),
            )
            _insert_shot_in_source_order(working, dialogue_shot, source_order)
            modified.append(element.id)
        if not modified:
            return _base_result(
                context,
                status=RepairStatus.NO_CHANGE,
                message="目标对白已被覆盖，无需重复写入。",
            )
        _reflow_timeline(working)
        _recalculate_stats(working)
        _commit_sequence(context, working)
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message=f"恢复 {len(modified)} 条原文对白及其来源引用；未改写台词。",
            modified_refs=modified,
            evidence={
                "restored_dialogue_ids": modified,
                "dialogue_text_source": "ParsedScript",
            },
        )


class UnsupportedPlotRepairExecutor:
    name = "unsupported_plot_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        sequence = _current_sequence(context)
        if sequence is None:
            return _base_result(
                context,
                status=RepairStatus.MANUAL,
                message="缺少当前镜头序列，无法执行安全删除。",
            )
        evidence = context.finding.evidence or {}
        # 语义模型只指出“疑似新增剧情”不足以授权删除整镜头。
        # 只有审查器提供精确的可删除镜头 ID 和明确标志时才执行。
        removable = evidence.get("removable_shot_ids") or []
        if evidence.get("safe_to_remove") is not True or not removable:
            return _base_result(
                context,
                status=RepairStatus.MANUAL,
                message="缺少精确的安全删除证据；为避免误删合理的视觉转译，转人工审核。",
                evidence={
                    "required_evidence": ["safe_to_remove=true", "removable_shot_ids"]
                },
            )
        allowed = set(context.action.target_refs) & set(context.finding.output_refs)
        targets = set(removable)
        if not targets or not targets.issubset(allowed):
            return _base_result(
                context,
                status=RepairStatus.REJECTED,
                message="待删除镜头不在本次授权目标范围内，拒绝执行。",
            )
        working = sequence.model_copy(deep=True)
        before_ids = {shot.id for shot in working.shots}
        working.shots = [shot for shot in working.shots if shot.id not in targets]
        removed = sorted(before_ids - {shot.id for shot in working.shots})
        if not removed:
            return _base_result(
                context, status=RepairStatus.NO_CHANGE, message="指定镜头已不存在。"
            )
        _reflow_timeline(working)
        _recalculate_stats(working)
        _commit_sequence(context, working)
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message=f"按明确审查证据删除 {len(removed)} 个无依据镜头。",
            modified_refs=removed,
            evidence={
                "removed_shot_ids": removed,
                "authorization": "explicit_semantic_evidence",
            },
        )


def build_default_domain_repair_registry() -> RepairExecutorRegistry:
    """创建社区版内置的、保守执行的领域修复器注册表。"""
    registry = RepairExecutorRegistry()
    registry.register("SCRIPT_EVENT_NOT_COVERED", MissingEventRepairExecutor())
    registry.register("SCRIPT_DIALOGUE_NOT_COVERED", MissingDialogueRepairExecutor())
    registry.register("UNSUPPORTED_PLOT_ADDITION", UnsupportedPlotRepairExecutor())
    return registry
