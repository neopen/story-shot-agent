"""工作流层阶段规则码执行器：把规则码路由到既有阶段修复能力。"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable
from typing import Any

from penshot.agents.base.repair_outcome import (
    REPAIR_STATUS_MANUAL,
    REPAIR_STATUS_NO_ACTION,
)
from penshot.agents.storyboard_generator.video_splitter_models import VideoFragment
from penshot.core.domain.dialogue_cues import (
    enforce_audio_dialogue_consistency,
    estimate_dialogue_duration,
    extract_spoken_prompt_quotes,
    strip_spoken_dialogue_from_prompt,
)
from penshot.core.domain.prompt_converter_models import AIAudioDialogueCue
from penshot.core.domain.quality_enums import SeverityLevel
from penshot.core.domain.quality_loop.domain_repairers import (
    build_default_domain_repair_registry,
)
from penshot.core.domain.quality_loop.finding_codes import FINDING_CODES
from penshot.core.domain.quality_loop.finding_normalization import spec_for_code
from penshot.core.domain.quality_loop.models import ReviewSeverity, SemanticFinding
from penshot.core.domain.quality_loop.repair_executors import (
    RepairContext,
    RepairExecutionResult,
    RepairExecutorRegistry,
    RepairStatus,
)
from penshot.core.domain.quality_models import BasicViolation

_DOMAIN_EXECUTOR_CODES = {
    "SCRIPT_EVENT_NOT_COVERED",
    "SCRIPT_DIALOGUE_NOT_COVERED",
    "UNSUPPORTED_PLOT_ADDITION",
}
_STAGE_AGENTS = {
    "parse_script": "script_parser",
    "segment_shot": "shot_segmenter",
    "split_video": "video_splitter",
    "convert_prompt": "prompt_converter",
}
_STAGE_PRODUCTS = {
    "parse_script": "parsed_script",
    "segment_shot": "shot_sequence",
    "split_video": "fragment_sequence",
    "convert_prompt": "instructions",
}


def _violation_for(finding: SemanticFinding) -> BasicViolation:
    severity = {
        ReviewSeverity.BLOCKING: SeverityLevel.CRITICAL,
        ReviewSeverity.WARNING: SeverityLevel.WARNING,
        ReviewSeverity.INFO: SeverityLevel.INFO,
    }[finding.severity]
    target = next(iter(finding.target_refs), None) or next(
        iter(finding.source_refs), None
    )
    spec = spec_for_code(finding.code)
    message = str(finding.message or "").strip()
    # 阶段修复器部分分支通过中文描述词判断过短/过长，码表描述必须一并带入。
    issue_desc = spec.description if not message else f"{spec.description}：{message}"
    return BasicViolation(
        issue_type=spec.report_issue_type,
        issue_code=finding.code,
        issue_desc=issue_desc,
        description=message or spec.description,
        severity=severity,
        fragment_id=target,
        suggestion=finding.expected or None,
        issue_value=dict(finding.evidence or {}) or None,
    )


def _meaningful_payload(product: Any) -> dict[str, Any]:
    """忽略修复簿记 metadata/stats，只比较真实产物字段。"""
    payload = product.model_dump(mode="json")
    for key in ("metadata", "stats"):
        payload.pop(key, None)
    return payload


def _repair_status_history(product: Any) -> list[Any]:
    metadata = getattr(product, "metadata", None)
    if not isinstance(metadata, dict):
        return []
    history = metadata.get("repair_status_history")
    return list(history) if isinstance(history, list) else []


class StageRuleRepairExecutor:
    """调用阶段 Agent 的 repair_result 执行规则码修复。"""

    def __init__(
        self,
        nodes: Any,
        stage: str,
        *,
        fallback: Callable[[RepairContext], RepairExecutionResult] | None = None,
    ) -> None:
        self._nodes = nodes
        self._stage = stage
        self._fallback = fallback
        self.name = f"stage_rule:{stage}"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        domain = getattr(context.state, "domain", None)
        product_name = _STAGE_PRODUCTS[self._stage]
        product = getattr(domain, product_name, None) if domain is not None else None
        if domain is None or product is None:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.MANUAL,
                message=f"缺少 {product_name}，无法执行阶段规则修复。",
                target_refs=list(context.action.target_refs),
            )
        agent = getattr(self._nodes, _STAGE_AGENTS[self._stage], None)
        repair_result = getattr(agent, "repair_result", None)
        if not callable(repair_result):
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.MANUAL,
                message=f"阶段 {self._stage} 缺少可用修复器。",
                target_refs=list(context.action.target_refs),
            )
        violation = _violation_for(context.finding)
        before = _meaningful_payload(product)
        history_before = _repair_status_history(product)
        working_product = product.model_copy(deep=True)
        try:
            if self._stage == "parse_script":
                raw_script = getattr(
                    getattr(context.state, "input", None), "raw_script", ""
                )
                updated = repair_result(working_product, [violation], raw_script)
            elif self._stage == "segment_shot":
                updated = repair_result(
                    working_product, [violation], getattr(domain, "parsed_script", None)
                )
            elif self._stage == "split_video":
                updated = repair_result(
                    working_product, [violation], getattr(domain, "shot_sequence", None)
                )
            else:
                updated = repair_result(
                    working_product,
                    [violation],
                    getattr(domain, "fragment_sequence", None),
                )
        except Exception as exc:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.FAILED,
                message=f"阶段规则修复失败：{type(exc).__name__}: {exc}",
                target_refs=list(context.action.target_refs),
            )
        if updated is None:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复器未返回产物。",
                target_refs=list(context.action.target_refs),
            )
        new_history = _repair_status_history(updated)
        last_status = None
        if len(new_history) > len(history_before) and isinstance(new_history[-1], dict):
            last_status = str(new_history[-1].get("status") or "")
        after = _meaningful_payload(updated)
        # 阶段修复器显式声明的 no_action_taken 是权威结论：不得再落到
        # 通用领域修复器把无效变更包装成 repaired。
        if last_status == REPAIR_STATUS_NO_ACTION:
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复器未执行任何有效修复动作（no_action_taken）。",
                target_refs=list(context.action.target_refs),
            )
        repaired = after != before and last_status != REPAIR_STATUS_MANUAL
        if not repaired:
            if self._fallback is not None:
                fallback_result = self._fallback(context)
                if (
                    isinstance(fallback_result, RepairExecutionResult)
                    and fallback_result.status == RepairStatus.REPAIRED
                ):
                    return fallback_result
            if last_status == REPAIR_STATUS_MANUAL:
                return RepairExecutionResult(
                    action_id=context.action.action_id,
                    issue_code=context.action.issue_code,
                    executor=self.name,
                    status=RepairStatus.MANUAL,
                    message="阶段修复器无自动策略可用，转人工审核。",
                    target_refs=list(context.action.target_refs),
                )
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.NO_CHANGE,
                message="阶段修复未对目标产物产生有效变更。",
                target_refs=list(context.action.target_refs),
            )
        setattr(domain, product_name, updated)
        allowed = set(context.action.target_refs)
        modified = [
            ref
            for ref in dict.fromkeys(
                [*context.finding.target_refs, *context.finding.source_refs]
            )
            if ref in allowed
        ]
        if not modified:
            modified = list(context.action.target_refs)
        return RepairExecutionResult(
            action_id=context.action.action_id,
            issue_code=context.action.issue_code,
            executor=self.name,
            status=RepairStatus.REPAIRED,
            message=f"已通过 {self._stage} 阶段修复器应用规则修复。",
            target_refs=list(context.action.target_refs),
            modified_refs=modified,
            evidence={"stage": self._stage, "product": product_name},
        )


def _dialogue_text_duration(text: str) -> float:
    return estimate_dialogue_duration(
        [AIAudioDialogueCue(speaker_id="speaker", text=text or " ")]
    )


def _split_dialogue_text(text: str, max_duration: float) -> list[str]:
    """按标点边界把台词拆成单段可承载的文本块，超长单句再按字符硬切。"""
    source = str(text or "").strip()
    if not source:
        return []
    segments = [
        part
        for part in re.findall(r"[^，。！？；,.!?;]+[，。！？；,.!?;]*", source)
        if part.strip()
    ] or [source]
    chunks: list[str] = []
    current = ""
    for segment in segments:
        candidate = f"{current}{segment}"
        if current and _dialogue_text_duration(candidate) > max_duration:
            chunks.append(current.strip())
            current = segment
        else:
            current = candidate
        while _dialogue_text_duration(current) > max_duration:
            prefix = ""
            split_at = len(current)
            for index, char in enumerate(current):
                next_prefix = prefix + char
                if _dialogue_text_duration(next_prefix) > max_duration and prefix:
                    split_at = index
                    break
                prefix = next_prefix
            chunks.append(prefix.strip())
            current = current[split_at:]
    if current.strip():
        chunks.append(current.strip())
    return [chunk for chunk in chunks if chunk]


def _chunk_duration(text: str, max_duration: float, min_duration: float) -> float:
    needed = _dialogue_text_duration(text) + 0.25
    duration = math.ceil(needed * 2) / 2
    return float(min(max_duration, max(min_duration, duration)))


class DialogueRateRepairExecutor:
    """语速超限：按对白边界拆分片段，并同步拆分对应提示词与音频对白。"""

    name = "dialogue_rate_repair"

    def __call__(self, context: RepairContext) -> RepairExecutionResult:
        state = getattr(context, "state", None)
        domain = getattr(state, "domain", None)
        fragment_sequence = getattr(domain, "fragment_sequence", None)
        instructions = getattr(domain, "instructions", None)
        if fragment_sequence is None or instructions is None:
            return self._fail(context, "缺少片段序列或提示词指令，无法拆分对白片段。")
        target_ref = next(iter(context.action.target_refs or []), "")
        fragment_index = next(
            (
                index
                for index, item in enumerate(fragment_sequence.fragments)
                if item.id == target_ref
            ),
            None,
        )
        prompt_index = next(
            (
                index
                for index, item in enumerate(instructions.fragments)
                if item.fragment_id == target_ref
            ),
            None,
        )
        if fragment_index is None or prompt_index is None:
            return self._fail(
                context, f"找不到目标片段 {target_ref}，无法拆分语速超限对白。"
            )
        fragment = fragment_sequence.fragments[fragment_index]
        prompt = instructions.fragments[prompt_index]
        audio = getattr(prompt, "audio", None)
        cues = list(getattr(audio, "dialogue_cues", None) or [])
        if not cues:
            return self._fail(
                context, f"片段 {target_ref} 缺少结构化对白，无法确定拆分边界。"
            )

        config = getattr(getattr(state, "input", None), "user_config", None)
        max_duration = float(getattr(config, "max_fragment_duration", 5.0) or 5.0)
        min_duration = float(getattr(config, "min_fragment_duration", 1.0) or 1.0)
        max_cue_duration = max(0.5, max_duration - 0.25)

        split_group: list[list[AIAudioDialogueCue]] = []
        for cue in cues:
            pieces = _split_dialogue_text(cue.text, max_cue_duration)
            if not pieces:
                continue
            for piece in pieces:
                split_group.append(
                    [cue.model_copy(update={"text": piece, "delivery": cue.delivery})]
                )

        # 所有 cue 合并后按片段时长装箱，避免为每个短句制造过多片段
        packed: list[list[AIAudioDialogueCue]] = []
        for group in split_group:
            cue = group[0]
            if packed:
                candidate = [*packed[-1], cue]
                required = estimate_dialogue_duration(candidate)
                if required + 0.25 <= max_duration:
                    packed[-1] = candidate
                    continue
            packed.append([cue])
        if not packed:
            return self._fail(context, f"片段 {target_ref} 台词无法拆分。")

        language = getattr(audio, "dialogue_language", "zh") or "zh"
        if len(packed) == 1:
            required = estimate_dialogue_duration(packed[0])
            new_duration = _chunk_duration(
                "".join(cue.text for cue in packed[0]), max_duration, min_duration
            )
            if new_duration <= fragment.duration and required <= fragment.duration:
                return RepairExecutionResult(
                    action_id=context.action.action_id,
                    issue_code=context.action.issue_code,
                    executor=self.name,
                    status=RepairStatus.NO_CHANGE,
                    message=f"片段 {target_ref} 无需拆分。",
                    target_refs=list(context.action.target_refs),
                )
            working_sequence = fragment_sequence.model_copy(deep=True)
            working_fragment = working_sequence.fragments[fragment_index]
            delta = new_duration - working_fragment.duration
            working_fragment.duration = new_duration
            self._shift_following(working_sequence.fragments, fragment_index, delta)
            working_fragment.metadata["dialogue_rate_extended"] = {
                "from": fragment.duration,
                "to": new_duration,
            }
            working_instructions = instructions.model_copy(deep=True)
            working_prompt = working_instructions.fragments[prompt_index]
            working_prompt.duration = new_duration
            if working_prompt.audio is not None:
                working_prompt.audio = working_prompt.audio.model_copy(
                    update={"duration_seconds": new_duration}
                )
            working_sequence.update_stats()
            self._sync_instruction_stats(working_instructions)
            self._sync_route_plan(
                working_instructions, target_ref, [target_ref], [new_duration]
            )
            domain.fragment_sequence = working_sequence
            domain.instructions = working_instructions
            return RepairExecutionResult(
                action_id=context.action.action_id,
                issue_code=context.action.issue_code,
                executor=self.name,
                status=RepairStatus.REPAIRED,
                message=f"片段 {target_ref} 延长至 {new_duration}s 以承载对白。",
                target_refs=list(context.action.target_refs),
                modified_refs=[target_ref],
                evidence={"extended_to": new_duration},
            )

        working_sequence = fragment_sequence.model_copy(deep=True)
        working_instructions = instructions.model_copy(deep=True)
        original_fragment = working_sequence.fragments[fragment_index]
        original_prompt = working_instructions.fragments[prompt_index]
        existing_ids = {item.id for item in working_sequence.fragments}
        existing_prompt_ids = {
            item.fragment_id for item in working_instructions.fragments
        }
        new_fragment_ids: list[str] = []
        new_fragments: list[VideoFragment] = []
        new_prompts = []
        for part_index, part_cues in enumerate(packed, start=1):
            duration = _chunk_duration(
                "".join(cue.text for cue in part_cues), max_duration, min_duration
            )
            if part_index == 1:
                fragment_id = original_fragment.id
                part_fragment = original_fragment.model_copy(deep=True)
                part_fragment.duration = duration
                part_fragment.start_time = original_fragment.start_time
                part_fragment.metadata = {
                    **dict(original_fragment.metadata or {}),
                    "dialogue_rate_split": {
                        "from": original_fragment.id,
                        "part": part_index,
                        "total_parts": len(packed),
                    },
                }
                new_fragments.append(part_fragment)
            else:
                suffix = 2
                fragment_id = f"{original_fragment.id}_{part_index}"
                while fragment_id in existing_ids or fragment_id in existing_prompt_ids:
                    fragment_id = f"{original_fragment.id}_{part_index}_{suffix}"
                    suffix += 1
                existing_ids.add(fragment_id)
                existing_prompt_ids.add(fragment_id)
                part_fragment = original_fragment.model_copy(deep=True)
                part_fragment.id = fragment_id
                part_fragment.duration = duration
                part_fragment.start_time = 0.0
                part_fragment.description = (
                    f"{original_fragment.description}（对白续段）"
                    if original_fragment.description
                    else original_fragment.description
                )
                part_fragment.metadata = {
                    **dict(original_fragment.metadata or {}),
                    "dialogue_rate_split": {
                        "from": original_fragment.id,
                        "part": part_index,
                        "total_parts": len(packed),
                    },
                    "split_by": "dialogue_rate_repair",
                }
                new_fragments.append(part_fragment)
            new_fragment_ids.append(fragment_id)
            part_prompt = original_prompt.model_copy(deep=True)
            part_prompt.fragment_id = fragment_id
            part_prompt.duration = duration
            if part_index > 1:
                spoken_quotes = extract_spoken_prompt_quotes(
                    part_prompt.prompt or "", cues
                )
                if spoken_quotes:
                    part_prompt.prompt = strip_spoken_dialogue_from_prompt(
                        part_prompt.prompt or "", spoken_quotes, cues
                    )
            if part_prompt.audio is not None:
                part_audio = part_prompt.audio.model_copy(deep=True)
                part_audio.duration_seconds = duration
                part_audio.dialogue_cues = part_cues
                part_prompt.audio = enforce_audio_dialogue_consistency(
                    part_audio, part_cues, language
                )
            new_prompts.append(part_prompt)
        # 第一段占原位置，其余段紧随其后插入，保持时间线与提示词顺序一致
        working_sequence.fragments[fragment_index : fragment_index + 1] = new_fragments
        working_instructions.fragments[prompt_index : prompt_index + 1] = new_prompts
        new_fragments[0].start_time = original_fragment.start_time
        cursor_time = new_fragments[0].start_time
        for part_fragment in new_fragments:
            part_fragment.start_time = round(cursor_time, 2)
            cursor_time += part_fragment.duration
        # 保证后续片段时间线整体平移，不留下重叠或空隙
        following_start = round(cursor_time, 2)
        for next_fragment in working_sequence.fragments[
            fragment_index + len(new_fragments) :
        ]:
            next_fragment.start_time = round(following_start, 2)
            following_start += next_fragment.duration
        working_sequence.update_stats()
        self._sync_instruction_stats(working_instructions)
        self._sync_route_plan(
            working_instructions,
            target_ref,
            new_fragment_ids,
            [item.duration for item in new_fragments],
        )
        working_instructions.metadata["dialogue_rate_repair"] = {
            "from": target_ref,
            "fragments": new_fragment_ids,
        }
        domain.fragment_sequence = working_sequence
        domain.instructions = working_instructions
        return RepairExecutionResult(
            action_id=context.action.action_id,
            issue_code=context.action.issue_code,
            executor=self.name,
            status=RepairStatus.REPAIRED,
            message=(
                f"片段 {target_ref} 按对白边界拆分为 {len(new_fragment_ids)} 段: "
                f"{', '.join(new_fragment_ids)}"
            ),
            target_refs=list(context.action.target_refs),
            modified_refs=new_fragment_ids,
            evidence={
                "split_fragments": new_fragment_ids,
                "durations": [item.duration for item in new_fragments],
                "dialogue_parts": [[cue.text for cue in part] for part in packed],
            },
        )

    def _fail(self, context: RepairContext, message: str) -> RepairExecutionResult:
        return RepairExecutionResult(
            action_id=context.action.action_id,
            issue_code=context.action.issue_code,
            executor=self.name,
            status=RepairStatus.MANUAL,
            message=message,
            target_refs=list(context.action.target_refs),
        )

    @staticmethod
    def _shift_following(
        fragments: list[VideoFragment], index: int, delta: float
    ) -> None:
        if not delta:
            return
        for fragment in fragments[index + 1 :]:
            fragment.start_time = round(fragment.start_time + delta, 2)

    @staticmethod
    def _sync_instruction_stats(instructions: Any) -> None:
        total_duration = round(sum(item.duration for item in instructions.fragments), 2)
        fragment_ids = [item.fragment_id for item in instructions.fragments]
        instructions.project_info["total_fragments"] = len(fragment_ids)
        instructions.project_info["total_duration"] = total_duration
        instructions.project_info["source_fragments"] = fragment_ids
        instructions.metadata["total_prompts"] = len(fragment_ids)
        duration_report = instructions.metadata.get("duration_report")
        if isinstance(duration_report, dict):
            duration_report["total_duration"] = total_duration
            shot_duration = duration_report.get("shot_duration")
            if isinstance(shot_duration, (int, float)):
                duration_report["delivery_deviation"] = round(
                    total_duration - shot_duration, 2
                )
            target_duration = duration_report.get("target_duration")
            if isinstance(target_duration, (int, float)):
                duration_report["duration_delta"] = round(
                    target_duration - total_duration, 2
                )

    @staticmethod
    def _sync_route_plan(
        instructions: Any,
        source_fragment_id: str,
        fragment_ids: list[str],
        durations: list[float],
    ) -> None:
        """同步拆分后的路由决策、适配包与资产使用范围，避免下游看到陈旧计划。"""
        route_plan = getattr(instructions, "route_plan", None)
        if not isinstance(route_plan, dict):
            return
        duration_by_id = dict(zip(fragment_ids, durations, strict=False))
        for key in ("decisions", "adapted_packages"):
            items = route_plan.get(key)
            if not isinstance(items, list):
                continue
            source_index = next(
                (
                    index
                    for index, item in enumerate(items)
                    if isinstance(item, dict)
                    and item.get("fragment_id") == source_fragment_id
                ),
                None,
            )
            if source_index is None:
                continue
            source_item = items[source_index]
            if key == "adapted_packages":
                source_item["duration"] = duration_by_id.get(
                    source_fragment_id, source_item.get("duration", 0)
                )
            clones: list[dict[str, Any]] = []
            for fragment_id in fragment_ids:
                if fragment_id == source_fragment_id:
                    continue
                clone = copy.deepcopy(source_item)
                clone["fragment_id"] = fragment_id
                if key == "adapted_packages":
                    clone["duration"] = duration_by_id.get(
                        fragment_id, clone.get("duration", 0)
                    )
                clones.append(clone)
            items[source_index + 1 : source_index + 1] = clones
        asset_plan = getattr(instructions, "asset_plan", None)
        if isinstance(asset_plan, dict):
            for asset in asset_plan.get("assets") or []:
                if not isinstance(asset, dict):
                    continue
                usage = asset.get("usage")
                if not isinstance(usage, dict):
                    continue
                used = usage.get("fragments")
                if not isinstance(used, list) or source_fragment_id not in used:
                    continue
                insert_at = used.index(source_fragment_id) + 1
                extra = [
                    fragment_id
                    for fragment_id in fragment_ids
                    if fragment_id != source_fragment_id and fragment_id not in used
                ]
                used[insert_at:insert_at] = extra


def build_workflow_repair_registry(nodes: Any) -> RepairExecutorRegistry:
    """构建工作流默认规则修复注册表：保留领域修复器，其余规则码走阶段修复器。"""
    registry = build_default_domain_repair_registry()
    registry.register(
        "AUDIO_DIALOGUE_RATE_EXCEEDED",
        DialogueRateRepairExecutor(),
        replace=True,
    )
    fallback_registry = build_default_domain_repair_registry()
    from penshot.agents.prompt_generator.agent import supports_prompt_rule_repair

    for code, spec in FINDING_CODES.items():
        if (
            spec.repair_kind != "rule"
            or spec.stage not in _STAGE_AGENTS
            or code in _DOMAIN_EXECUTOR_CODES
            or code == "AUDIO_DIALOGUE_RATE_EXCEEDED"
        ):
            continue
        if spec.stage == "convert_prompt" and not supports_prompt_rule_repair(code):
            registry.unregister(code)
            continue
        registry.register(
            code,
            StageRuleRepairExecutor(
                nodes,
                spec.stage or "",
                fallback=fallback_registry.get_executor(code),
            ),
            replace=True,
        )
    return registry


__all__ = ["StageRuleRepairExecutor", "build_workflow_repair_registry"]
