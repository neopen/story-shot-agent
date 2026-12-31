"""基于剧本事实的保守型领域修复器。

修复原则：只从 ParsedScript 复制可验证内容；不让修复器创作新剧情。
无法从结构化证据安全恢复的语义问题必须转人工审核。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from penshot.core.domain.prompt_length import (
    count_prompt_units,
    shorten_prompt_to_limit,
)
from penshot.core.domain.script_models import (
    CharacterInfo,
    CharacterType,
    ElementType,
    SceneInfo,
)
from penshot.core.domain.shot_models import ShotInfo, ShotSequence, ShotType

from .repair_executors import (
    RepairContext,
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
)


def _source_element(context: RepairContext, element_id: str) -> tuple[Any, Any]:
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
) -> RepairExecutionResult:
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
                shot_type=ShotType.MEDIUM_SHOT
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
        allowed = set(context.action.target_refs) & set(context.finding.target_refs)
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


class SceneRuleRepairExecutor:
    """解析阶段通用规则码执行器：仅做不编造剧情的确定性补齐。"""

    name = "scene_rule_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        domain = getattr(context.state, "domain", None)
        parsed = getattr(domain, "parsed_script", None)
        if domain is None or parsed is None:
            return _base_result(
                context, status=RepairStatus.MANUAL, message="缺少解析剧本。"
            )
        working = parsed.model_copy(deep=True)
        code = context.finding.code
        changed = False
        if code == "SCENE_MISSING" and not working.scenes:
            working.scenes.append(
                SceneInfo(
                    id="scene_001",
                    location="未指定地点",
                    description="默认场景",
                    time_of_day="未知",
                    weather="未知",
                    elements=[],
                )
            )
            changed = True
        if code == "CHARACTER_MISSING":
            known = {character.name for character in working.characters}
            for scene in working.scenes:
                for element in scene.elements:
                    if element.character and element.character not in known:
                        working.characters.append(
                            CharacterInfo(
                                name=element.character,
                                gender="未知",
                                role="配角",
                                type=CharacterType.DEFAULT,
                                description=f"角色: {element.character}",
                                key_traits=[],
                            )
                        )
                        known.add(element.character)
                        changed = True
        if code == "ELEMENT_SEQUENCE_WRONG":
            for scene in working.scenes:
                ordered = sorted(scene.elements, key=lambda item: item.sequence)
                for index, element in enumerate(ordered, start=1):
                    if element.sequence != index:
                        element.sequence = index
                        changed = True
                scene.elements = ordered
        if code in {"ELEMENT_DURATION_TOO_SHORT", "ELEMENT_DURATION_TOO_LONG"}:
            for scene in working.scenes:
                for element in scene.elements:
                    old = element.duration
                    if code.endswith("TOO_SHORT") and element.duration < 1.0:
                        element.duration = 2.0
                    elif code.endswith("TOO_LONG") and element.duration > 10.0:
                        element.duration = 5.0
                    if element.duration != old:
                        changed = True
        if code == "ACTION_DESC_MISSING":
            for scene in working.scenes:
                for element in scene.elements:
                    if (
                        element.type == ElementType.ACTION
                        and not (element.description or "").strip()
                        and element.content
                    ):
                        element.description = element.content[:200]
                        changed = True
        if not changed:
            return _base_result(
                context,
                status=RepairStatus.NO_CHANGE,
                message="没有可安全应用的解析规则修复。",
            )
        domain.parsed_script = working
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message="已执行解析阶段确定性规则修复。",
            modified_refs=list(dict.fromkeys(context.action.target_refs)),
        )


class ShotRuleRepairExecutor:
    """分镜阶段通用规则码执行器。"""

    name = "shot_rule_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        domain = getattr(context.state, "domain", None)
        sequence = getattr(domain, "shot_sequence", None)
        if domain is None or sequence is None:
            return _base_result(
                context, status=RepairStatus.MANUAL, message="缺少当前镜头序列。"
            )
        working = sequence.model_copy(deep=True)
        code = context.finding.code
        changed_ids: list[str] = []
        target_refs = [
            str(ref)
            for ref in [
                *context.action.target_refs,
                *context.finding.target_refs,
            ]
        ]
        target_set = set(target_refs)
        eligible = [
            shot for shot in working.shots if not target_set or shot.id in target_set
        ]
        for shot in eligible:
            if code == "SHOT_DURATION_TOO_LONG" and shot.duration > 5.0:
                shot.duration = 5.0
                changed_ids.append(shot.id)
            elif code == "SHOT_DURATION_TOO_SHORT" and shot.duration < 1.0:
                shot.duration = 1.0
                changed_ids.append(shot.id)
            elif (
                code
                in {
                    "SHOT_DESCRIPTION_MISSING",
                    "SHOT_DESCRIPTION_TOO_SHORT",
                }
                and len((shot.description or "").strip()) < 5
            ):
                shot.description = (shot.description or "").strip() or f"镜头 {shot.id}"
                changed_ids.append(shot.id)
        if (
            code
            in {
                "SHOT_REPETITIVE",
                "SHOT_TYPE_UNIFORM",
                "SHOT_TYPE_INVALID",
            }
            and len(working.shots) > 1
        ):
            pool = [
                ShotType.LONG_SHOT,
                ShotType.MEDIUM_SHOT,
                ShotType.CLOSE_UP,
                ShotType.WIDE_SHOT,
            ]
            index_by_id = {shot.id: i for i, shot in enumerate(working.shots)}
            for shot in eligible:
                index = index_by_id[shot.id]
                neighbor_types = {
                    working.shots[n].shot_type
                    for n in (index - 1, index + 1)
                    if 0 <= n < len(working.shots)
                }
                candidates = [
                    candidate
                    for candidate in pool
                    if candidate != shot.shot_type and candidate not in neighbor_types
                ] or [candidate for candidate in pool if candidate != shot.shot_type]
                if not candidates:
                    continue
                # 以镜头在序列中的位置稳定选择，避免所有镜头被全局轮转
                candidate = candidates[index % len(candidates)]
                if shot.shot_type != candidate:
                    shot.shot_type = candidate
                    changed_ids.append(shot.id)
        if not changed_ids:
            return _base_result(
                context,
                status=RepairStatus.NO_CHANGE,
                message="没有可安全应用的分镜规则修复。",
            )
        if code in {
            "SHOT_DURATION_TOO_LONG",
            "SHOT_DURATION_TOO_SHORT",
        }:
            _reflow_timeline(working)
        _recalculate_stats(working)
        domain.shot_sequence = working
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message="已执行分镜阶段确定性规则修复。",
            modified_refs=list(dict.fromkeys(changed_ids)),
        )


class FragmentRuleRepairExecutor:
    """视频分割阶段通用规则码执行器。"""

    name = "fragment_rule_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        domain = getattr(context.state, "domain", None)
        sequence = getattr(domain, "fragment_sequence", None)
        if domain is None or sequence is None:
            return _base_result(
                context, status=RepairStatus.MANUAL, message="缺少当前片段序列。"
            )
        working = sequence.model_copy(deep=True)
        code = context.finding.code
        changed = False
        elapsed = 0.0
        for fragment in working.fragments:
            old_start, old_duration = fragment.start_time, fragment.duration
            if code in {"FRAGMENT_DURATION_TOO_LONG", "FRAGMENT_DURATION_LIMIT"}:
                fragment.duration = min(fragment.duration, 5.0)
            elif code == "FRAGMENT_DURATION_TOO_SHORT" and fragment.duration < 1.0:
                fragment.duration = 1.0
            if (
                code
                in {
                    "FRAGMENT_TIME_GAP",
                    "FRAGMENT_OVERLAP",
                    "TIME_GAP",
                    "TIME_OVERLAP",
                    "FRAGMENT_CONTINUITY_BROKEN",
                }
                or fragment.duration != old_duration
            ):
                fragment.start_time = round(elapsed, 3)
                elapsed += float(fragment.duration)
            else:
                elapsed = float(fragment.start_time) + float(fragment.duration)
            if fragment.start_time != old_start or fragment.duration != old_duration:
                changed = True
            if code in {"FRAGMENT_NO_CONTINUITY", "FRAGMENT_CONTINUITY_BROKEN"}:
                notes = dict(fragment.continuity_notes or {})
                if not notes.get("main_action"):
                    notes["main_action"] = fragment.description or "连续画面"
                    fragment.continuity_notes = notes
                    changed = True
        if not changed:
            return _base_result(
                context,
                status=RepairStatus.NO_CHANGE,
                message="没有可安全应用的片段规则修复。",
            )
        if hasattr(working, "update_stats"):
            working.update_stats()
        domain.fragment_sequence = working
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message="已执行视频分割阶段确定性规则修复。",
            modified_refs=list(dict.fromkeys(context.action.target_refs)),
        )


class PromptRuleRepairExecutor:
    """提示词阶段通用规则码执行器。"""

    name = "prompt_rule_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        domain = getattr(context.state, "domain", None)
        instructions = getattr(domain, "instructions", None)
        if domain is None or instructions is None:
            return _base_result(
                context, status=RepairStatus.MANUAL, message="缺少当前提示词指令。"
            )
        working = instructions.model_copy(deep=True)
        code = context.finding.code
        changed = False
        default_negative = "blurry, distorted, low quality, cartoonish, bad anatomy"
        target_refs = set(context.action.target_refs)
        user_config = getattr(
            getattr(context.state, "input", None), "user_config", None
        )
        max_length = int(
            getattr(user_config, "prompt_length_max_threshold", 220) or 220
        )
        first_style = next(
            (fragment.style for fragment in working.fragments if fragment.style),
            None,
        )
        for fragment in working.fragments:
            if target_refs and fragment.fragment_id not in target_refs:
                continue
            prompt = fragment.prompt or ""
            if code in {"PROMPT_EMPTY", "PROMPT_MISSING"} and not prompt.strip():
                fragment.prompt = f"电影感画面，{fragment.fragment_id}"
                changed = True
            elif code == "PROMPT_TOO_LONG" and count_prompt_units(prompt) > max_length:
                shortened = shorten_prompt_to_limit(prompt, max_length)
                if shortened != prompt:
                    fragment.prompt = shortened
                    changed = True
            elif code in {
                "PROMPT_TRUNCATED",
                "TEXT_TRUNCATED",
            } and prompt.rstrip().endswith(("...", "…")):
                cleaned = prompt.rstrip().rstrip(".…").rstrip()
                if cleaned != prompt:
                    fragment.prompt = cleaned
                    changed = True
            elif (
                code in {"PROMPT_TOO_SHORT", "PROMPT_INCOMPLETE"}
                and len(prompt.strip()) < 10
            ):
                fragment.prompt = f"{prompt}，电影质感，画面细节清晰".strip("，")
                changed = True
            if code in {"NEGATIVE_PROMPT_MISSING", "NEGATIVE_PROMPT_INSUFFICIENT"}:
                if (
                    not (fragment.negative_prompt or "").strip()
                    or code == "NEGATIVE_PROMPT_INSUFFICIENT"
                ):
                    if fragment.negative_prompt != default_negative:
                        fragment.negative_prompt = default_negative
                        changed = True
            if code in {"STYLE_MISSING", "STYLE_INVALID", "STYLE_INCONSISTENT"}:
                target = first_style or "cinematic"
                if fragment.style != target or not fragment.style:
                    fragment.style = target
                    changed = True
        if not changed:
            return _base_result(
                context,
                status=RepairStatus.NO_CHANGE,
                message="没有可安全应用的提示词规则修复。",
            )
        domain.instructions = working
        return _base_result(
            context,
            status=RepairStatus.REPAIRED,
            message="已执行提示词阶段确定性规则修复。",
            modified_refs=list(dict.fromkeys(context.action.target_refs)),
        )


def build_default_domain_repair_registry() -> RepairExecutorRegistry:
    """创建社区版内置的规则修复器注册表，覆盖所有带阶段的规则码。"""
    from penshot.core.domain.quality_loop.finding_codes import FINDING_CODES

    registry = RepairExecutorRegistry()
    registry.register("SCRIPT_EVENT_NOT_COVERED", MissingEventRepairExecutor())
    registry.register("SCRIPT_DIALOGUE_NOT_COVERED", MissingDialogueRepairExecutor())
    registry.register("UNSUPPORTED_PLOT_ADDITION", UnsupportedPlotRepairExecutor())
    stage_executors: dict[str, Callable[[RepairContext], RepairExecutionResult]] = {
        "parse_script": SceneRuleRepairExecutor(),
        "segment_shot": ShotRuleRepairExecutor(),
        "split_video": FragmentRuleRepairExecutor(),
        "convert_prompt": PromptRuleRepairExecutor(),
    }
    for code, spec in FINDING_CODES.items():
        if spec.repair_kind != "rule":
            continue
        executor = stage_executors.get(spec.stage or "")
        if executor is None or registry.has_executor(code):
            continue
        registry.register(code, executor)
    return registry
