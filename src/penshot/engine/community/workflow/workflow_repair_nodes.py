"""REPAIR_EXECUTE 节点：受约束 LLM patch 的事务执行与账本记录。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from penshot.agents.common.tools.json_parser_tool import parse_json_response
from penshot.core.domain.prompt_converter_models import AIVideoPrompt
from penshot.core.domain.quality_loop.models import SemanticFinding
from penshot.core.domain.quality_loop.repair_executors import (
    RepairExecutorRegistry,
    RepairStatus,
    execute_repair_plan,
)
from penshot.core.domain.quality_loop.repair_patch import (
    ConvertPromptPatchResponse,
    PatchValidationError,
    apply_convert_prompt_patch,
    deterministic_check_results,
    patch_summary,
)
from penshot.core.domain.quality_loop.repair_script_patch import (
    ParseScriptPatchResponse,
    apply_parse_script_patch,
    parse_script_deterministic_check_results,
    parse_script_patch_summary,
)
from penshot.core.domain.quality_loop.repair_script_patch import (
    PatchValidationError as ScriptPatchValidationError,
)
from penshot.core.domain.quality_loop.repair_shot_patch import (
    PatchValidationError as ShotPatchValidationError,
)
from penshot.core.domain.quality_loop.repair_shot_patch import (
    ShotPatchResponse,
    apply_shot_patch,
    shot_deterministic_check_results,
    shot_patch_summary,
)
from penshot.core.domain.quality_loop.repair_split_patch import (
    PatchValidationError as SplitPatchValidationError,
)
from penshot.core.domain.quality_loop.repair_split_patch import (
    SplitVideoPatchResponse,
    apply_split_video_patch,
    split_deterministic_check_results,
    split_patch_summary,
)
from penshot.core.domain.quality_loop.repair_state import (
    budget_exhausted_reason,
    record_tokens,
    repair_elapsed_seconds,
)
from penshot.engine.community.workflow.workflow_models import PipelineNode
from penshot.engine.community.workflow.workflow_repair_context import (
    build_finding_audit_context,
)
from penshot.engine.community.workflow.workflow_rule_repairers import (
    build_workflow_repair_registry,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import info, warning

REPAIR_PROMPT_VERSION = "convert_prompt_patch_v1"
SPLIT_REPAIR_PROMPT_VERSION = "split_video_patch_v1"
SHOT_REPAIR_PROMPT_VERSION = "segment_shot_patch_v1"
SCRIPT_REPAIR_PROMPT_VERSION = "parse_script_patch_v1"

_STAGE_RESULT_ARTIFACTS = {
    "parse_script": ("parsed_script", "script_parser_result.json"),
    "segment_shot": ("shot_sequence", "shot_segmenter_result.json"),
    "split_video": ("fragment_sequence", "video_splitter_result.json"),
    "convert_prompt": ("instructions", "prompt_converter_result.json"),
}

_SYSTEM_PROMPT = (
    "你是 PenShot 的提示词修复执行器。你只能输出严格的 JSON 对象，不要输出解释文本或 Markdown 代码块。\n"
    "JSON 字段必须包含：finding_id、target_id、expected_revision、patch、reason。\n"
    "patch 只允许以下字段：prompt、negative_prompt、dialogue_cues（或 audio.dialogue_cues）。\n"
    "禁止修改 fragment_id、duration、model、seed、style、main_character、camera "
    "以及任何白名单之外的字段。\n"
    "patch 语义：缺省字段表示不修改，出现字段表示整值替换；不允许新增或删除片段对象。\n"
    "finding_id、target_id、expected_revision 必须与输入上下文完全一致。\n"
    "修复必须满足与该码绑定的确定性检查，必要时保留源剧本元素中的原文关键短语。"
)

_SPLIT_SYSTEM_PROMPT = (
    "你是 PenShot 的视频片段边界修复执行器。你只能输出严格的 JSON 对象，"
    "不要输出解释文本或 Markdown 代码块。\n"
    "JSON 字段必须包含：finding_id、target_id、expected_revision、patch、reason。\n"
    "patch 只允许以下字段：duration、adjacent（相邻片段列表，元素只允许 "
    "fragment_id、duration、start_time）。\n"
    "禁止修改片段 id、shot_id、scene_id、element_ids、片段顺序以及对白归属；"
    "禁止新增或删除片段对象，禁止修改非相邻片段。\n"
    "修改目标片段时长时必须同步调整相邻片段边界，保证整条时间线连续无空隙、"
    "无重叠，且所有片段时长在允许范围内。\n"
    "finding_id、target_id、expected_revision 必须与输入上下文完全一致。"
)

_SHOT_SYSTEM_PROMPT = (
    "你是 PenShot 的分镜镜头修复执行器。你只能输出严格的 JSON 对象，"
    "不要输出解释文本或 Markdown 代码块。\n"
    "JSON 字段必须包含：finding_id、target_id、expected_revision、patch、reason。\n"
    "patch 只允许以下字段：description、element_ids（完整列表，只能追加源元素 ID）。\n"
    "禁止修改镜头 id、scene_id、duration、shot_type、start_time、is_transition；"
    "禁止新增或删除镜头对象，禁止移除原有 element_ids。\n"
    "新增的 element_ids 必须来自输入上下文中的源元素集合。\n"
    "finding_id、target_id、expected_revision 必须与输入上下文完全一致。"
)

_SCRIPT_SYSTEM_PROMPT = (
    "你是 PenShot 的剧本解析文本修复执行器。你只能输出严格的 JSON 对象，"
    "不要输出解释文本或 Markdown 代码块。\n"
    "JSON 字段必须包含：finding_id、target_id、expected_revision、patch、reason。\n"
    "patch 只允许以下字段：content、description 或 elements 列表"
    "（elements 元素只允许 element_id、content、description）。\n"
    "新文本必须是原始剧本中的逐字可查片段，不得改写、编造或补写剧情；"
    "禁止修改元素 ID、类型、顺序、说话人、场景结构与角色设定；"
    "禁止新增或删除元素对象。\n"
    "finding_id、target_id、expected_revision 必须与输入上下文完全一致。"
)


def _estimate_tokens(*texts: str) -> int:
    total_chars = sum(len(text or "") for text in texts)
    return max(1, total_chars // 4)


def _patch_digest(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode(
        "utf-8"
    )
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class WorkflowRepairNodesMixin:
    """工作流结构化修复执行节点。"""

    def _refresh_stage_issues(self, state: WorkflowState, stage: str) -> None:
        """修复直接改写阶段产物后重算该阶段问题，避免复审读取过期问题记忆。"""
        domain = getattr(state, "domain", None)
        if domain is None:
            return
        issues: list[Any] | None = None
        try:
            if stage == "parse_script":
                agent = getattr(self, "script_parser", None)
                script = getattr(domain, "parsed_script", None)
                if agent is not None and script is not None:
                    issues = list(
                        agent.detect_issues(
                            script,
                            getattr(getattr(state, "input", None), "raw_script", ""),
                        )
                    )
            elif stage == "segment_shot":
                agent = getattr(self, "shot_segmenter", None)
                sequence = getattr(domain, "shot_sequence", None)
                if agent is not None and sequence is not None:
                    issues = list(
                        agent.detect_issues(
                            sequence, getattr(domain, "parsed_script", None)
                        )
                    )
            elif stage == "split_video":
                agent = getattr(self, "video_splitter", None)
                sequence = getattr(domain, "fragment_sequence", None)
                if agent is not None and sequence is not None:
                    issues = list(
                        agent.detect_issues(
                            sequence, getattr(domain, "shot_sequence", None)
                        )
                    )
            elif stage == "convert_prompt":
                agent = getattr(self, "prompt_converter", None)
                instructions = getattr(domain, "instructions", None)
                if agent is not None and instructions is not None:
                    issues = list(
                        agent.detect_issues(
                            instructions, getattr(domain, "fragment_sequence", None)
                        )
                    )
        except Exception as exc:
            warning(f"刷新 {stage} 阶段问题记忆失败：{exc}")
            return
        if issues is None:
            return
        memory = getattr(self, "workflow_memory", None)
        store = getattr(memory, "store_stage_issues", None)
        if callable(store):
            store(stage, issues)
        stage_issues = getattr(domain, "stage_issues", None)
        if isinstance(stage_issues, dict):
            stage_issues[stage] = list(issues)

    def _persist_stage_result(self, state: WorkflowState, stage: str) -> None:
        """修复改写阶段产物后同步落盘，避免阶段结果文件与最终输出不一致。"""
        artifact = _STAGE_RESULT_ARTIFACTS.get(stage)
        storage = getattr(self, "storage", None)
        domain = getattr(state, "domain", None)
        if artifact is None or storage is None or domain is None:
            return
        product_name, filename = artifact
        product = getattr(domain, product_name, None)
        if product is None:
            return
        try:
            storage.save_obj_result(
                state.input.script_id,
                state.input.task_id,
                product,
                filename,
            )
        except Exception as exc:
            warning(f"修复后保存 {stage} 阶段结果失败：{exc}")

    def repair_execute_node(self, state: WorkflowState) -> WorkflowState:
        repair_state = state.domain.repair_state
        pending = repair_state.pending_round
        state.execution.current_node = PipelineNode.REPAIR_EXECUTE
        if not pending or pending.get("status") != "planned":
            # 检查点恢复后已提交/已失败轮次直接跳过，保证幂等。
            return state

        budget_reason = budget_exhausted_reason(repair_state)
        if budget_reason:
            self._fail_pending_round(
                repair_state, pending, f"budget_exhausted:{budget_reason}"
            )
            return state

        expected_revision = int(pending.get("expected_revision", -1))
        current_revision = state.domain.current_revision()
        if expected_revision != current_revision:
            self._fail_pending_round(
                repair_state,
                pending,
                "stale_revision",
                detail=(
                    f"expected_revision={expected_revision}, "
                    f"current_revision={current_revision}"
                ),
            )
            return state

        actions = list(pending.get("actions") or [])
        if actions and all(
            str(action.get("executor_kind") or "") == "rebuild" for action in actions
        ):
            first_action = actions[0]
            target_stage = str(
                first_action.get("target_stage")
                or str(first_action.get("executor_ref") or "").removeprefix("rebuild:")
            )
            action_results = []
            for action in actions:
                action_results.append(
                    {
                        "action_id": action.get("action_id"),
                        "issue_code": action.get("issue_code"),
                        "executor_kind": "rebuild",
                        "executor_ref": f"rebuild:{target_stage}",
                        "target_id": (action.get("target_refs") or [""])[0],
                        "finding_id": action.get("finding_id"),
                        "fingerprint": action.get("fingerprint"),
                        "changed_fields": [],
                        "reason": "码表 rebuild 动作：不生成 patch，直接回到目标阶段重建。",
                    }
                )
                repair_state.budget.used_actions += 1
            for target in pending.get("targets") or []:
                fingerprint = str(target.get("fingerprint") or "")
                if not fingerprint:
                    continue
                previous = dict(repair_state.ledger.get(fingerprint) or {})
                repair_state.ledger[fingerprint] = {
                    "code": target.get("code"),
                    "target_refs": list(target.get("target_refs") or []),
                    "attempt": int(previous.get("attempt", 0)) + 1,
                    "executor_kind": "rebuild",
                    "executor_ref": f"rebuild:{target_stage}",
                    "outcome": "applied",
                    "failure_reason": None,
                    "round_index": pending.get("round_index"),
                }
            pending["status"] = "applied"
            pending["applied_actions"] = action_results
            pending["deterministic_checks"] = {}
            pending["applied_revision"] = state.domain.current_revision()
            pending["rebuild_from"] = target_stage
            pending["rebuild_scope"] = []
            repair_state.rebuild_pending = True
            repair_state.rebuild_from = target_stage
            repair_state.reaudit_pending = True
            repair_state.phase = "rebuilding"
            info(
                f"结构化 rebuild 轮次已提交: round={pending.get('round_id')}, "
                f"rebuild_from={target_stage}"
            )
            return state

        actions = list(pending.get("actions") or [])
        executor_kinds = {
            str(action.get("executor_kind") or "llm") for action in actions
        }
        if actions and executor_kinds == {"rule"}:
            return self._execute_rule_round(
                state, repair_state, pending, expected_revision
            )
        if any(kind not in {"llm", "rule", "rebuild"} for kind in executor_kinds):
            self._fail_pending_round(
                repair_state,
                pending,
                "unsupported_executor_kind:"
                + ",".join(sorted(executor_kinds - {"llm", "rule", "rebuild"})),
            )
            return state

        stage = str(pending.get("stage") or "convert_prompt")
        if stage == "split_video":
            return self._execute_split_video_round(
                state, repair_state, pending, expected_revision
            )
        if stage == "segment_shot":
            return self._execute_segment_shot_round(
                state, repair_state, pending, expected_revision
            )
        if stage == "parse_script":
            return self._execute_parse_script_round(
                state, repair_state, pending, expected_revision
            )
        if stage != "convert_prompt":
            self._fail_pending_round(
                repair_state, pending, f"unsupported_stage:{stage}"
            )
            return state

        instructions = state.domain.instructions
        if instructions is None or not instructions.fragments:
            self._fail_pending_round(repair_state, pending, "instructions_missing")
            return state

        context = build_finding_audit_context(state)
        targets_by_fp = {
            str(target.get("fingerprint")): target
            for target in (pending.get("targets") or [])
            if target.get("fingerprint")
        }
        working_instructions = instructions.model_copy(deep=True)
        original_fragments = {
            fragment.fragment_id: fragment.model_copy(deep=True)
            for fragment in instructions.fragments
        }
        deterministic_checks: dict[str, dict[str, Any]] = {}
        action_results: list[dict[str, Any]] = []
        total_tokens = 0

        for action in pending.get("actions") or []:
            action_budget = budget_exhausted_reason(repair_state)
            if action_budget:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    f"budget_exhausted:{action_budget}",
                )
                return state
            fingerprint = str(action.get("fingerprint") or "")
            target_refs = list(action.get("target_refs") or [])
            if not target_refs:
                self._fail_pending_round(repair_state, pending, "missing_target_refs")
                return state
            target_id = str(target_refs[0])
            target_info = targets_by_fp.get(fingerprint) or {}
            finding_payload = action.get("finding") or target_info
            try:
                finding = SemanticFinding.model_validate(finding_payload)
            except Exception as exc:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "invalid_finding",
                    detail=str(exc),
                )
                return state
            finding_id = str(action.get("finding_id") or finding.finding_id)
            target_fragment = next(
                (
                    fragment
                    for fragment in working_instructions.fragments
                    if fragment.fragment_id == target_id
                ),
                None,
            )
            if target_fragment is None:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "target_not_found",
                    detail=target_id,
                )
                return state
            baseline_fragment = original_fragments.get(target_id)

            response, error_reason, token_cost = self._request_patch_response(
                action=action,
                finding=finding,
                finding_id=finding_id,
                target_fragment=target_fragment,
                context=context,
                recent_failures=self._recent_failures(repair_state, fingerprint),
                expected_revision=expected_revision,
            )
            total_tokens += token_cost
            record_tokens(repair_state, token_cost, estimated=True)
            if response is None:
                self._fail_pending_round(
                    repair_state, pending, error_reason or "llm_patch_failed"
                )
                return state

            if response.finding_id != finding_id:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "finding_mismatch",
                    detail=(f"expected={finding_id}, actual={response.finding_id}"),
                )
                return state
            if response.expected_revision != expected_revision:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "stale_revision",
                    detail=(
                        f"expected={expected_revision}, "
                        f"response={response.expected_revision}"
                    ),
                )
                return state
            if response.target_id != target_id:
                reason = (
                    "out_of_bounds"
                    if any(
                        fragment.fragment_id == response.target_id
                        for fragment in working_instructions.fragments
                    )
                    else "target_not_found"
                )
                self._fail_pending_round(
                    repair_state,
                    pending,
                    reason,
                    detail=(f"expected={target_id}, actual={response.target_id}"),
                )
                return state

            try:
                applied = apply_convert_prompt_patch(
                    working_instructions, target_id, response.patch
                )
            except PatchValidationError as exc:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "patch_rejected",
                    detail=str(exc),
                )
                return state

            if not applied.modified_refs:
                self._fail_pending_round(repair_state, pending, "no_change")
                return state
            if not set(applied.modified_refs).issubset(set(target_refs)):
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "out_of_bounds",
                    detail=str(applied.modified_refs),
                )
                return state

            working_instructions = applied.instructions
            updated_fragment = next(
                fragment
                for fragment in working_instructions.fragments
                if fragment.fragment_id == target_id
            )
            checks = deterministic_check_results(
                finding.code,
                fragment=updated_fragment,
                finding=finding,
                baseline_fragment=baseline_fragment,
                source_elements=context.get("elements") or {},
            )
            failed_checks = [name for name, passed in checks.items() if not passed]
            existing = deterministic_checks.get(fingerprint)
            if existing is None:
                deterministic_checks[fingerprint] = {
                    "passed": not failed_checks,
                    "checks": checks,
                    "failed": failed_checks,
                }
            else:
                merged_checks = {**existing["checks"], **checks}
                merged_failed = sorted(
                    {name for name, passed in merged_checks.items() if not passed}
                )
                deterministic_checks[fingerprint] = {
                    "passed": not merged_failed,
                    "checks": merged_checks,
                    "failed": merged_failed,
                }

            digest = _patch_digest(response.patch.model_dump(mode="json"))
            action_results.append(
                {
                    "action_id": action.get("action_id"),
                    "issue_code": action.get("issue_code"),
                    "executor_kind": action.get("executor_kind"),
                    "executor_ref": action.get("executor_ref"),
                    "target_id": target_id,
                    "finding_id": finding_id,
                    "fingerprint": fingerprint,
                    "changed_fields": list(applied.changed_fields),
                    "patch_digest": digest,
                    "patch_summary": patch_summary(response.patch),
                    "reason": response.reason,
                }
            )
            repair_state.budget.used_actions += 1

        state.domain.instructions = working_instructions
        self._refresh_stage_issues(state, "convert_prompt")
        self._persist_stage_result(state, "convert_prompt")
        new_revision = state.domain.current_revision()
        for target in pending.get("targets") or []:
            fingerprint = str(target.get("fingerprint") or "")
            if not fingerprint:
                continue
            previous = dict(repair_state.ledger.get(fingerprint) or {})
            attempt = int(previous.get("attempt", 0)) + 1
            fp_actions = [
                item
                for item in action_results
                if item.get("fingerprint") == fingerprint
            ]
            digest = _patch_digest([item.get("patch_digest") for item in fp_actions])
            summary = (
                fp_actions[0]["patch_summary"]
                if len(fp_actions) == 1
                else {"patches": [item["patch_summary"] for item in fp_actions]}
            )
            repair_state.ledger[fingerprint] = {
                "code": target.get("code"),
                "target_refs": list(target.get("target_refs") or []),
                "attempt": attempt,
                "executor_kind": "llm",
                "executor_ref": "llm:convert_prompt",
                "patch_digest": digest,
                "patch_summary": summary,
                "outcome": "applied",
                "failure_reason": None,
                "round_index": pending.get("round_index"),
                "deterministic_checks": deterministic_checks.get(fingerprint),
                "model": self._repair_model_name(state),
                "prompt_version": REPAIR_PROMPT_VERSION,
                "tokens_estimated": True,
            }

        pending["status"] = "applied"
        pending["applied_actions"] = action_results
        pending["deterministic_checks"] = deterministic_checks
        pending["applied_revision"] = new_revision
        pending["rebuild_from"] = None
        pending["llm"] = {
            "model": self._repair_model_name(state),
            "prompt_version": REPAIR_PROMPT_VERSION,
            "tokens": total_tokens,
            "estimated": True,
            "elapsed_seconds": repair_elapsed_seconds(repair_state),
        }
        repair_state.rebuild_pending = False
        repair_state.rebuild_from = None
        repair_state.reaudit_pending = False
        repair_state.phase = "applied"
        info(
            f"结构化修复已提交: round={pending.get('round_id')}, "
            f"actions={len(action_results)}, revision={new_revision}"
        )
        return state

    @staticmethod
    def _downstream_rebuild_scope(
        state: WorkflowState,
        rebuild_from: str,
        modified_refs: list[str] | None = None,
    ) -> list[str]:
        shots = (
            list(state.domain.shot_sequence.shots)
            if state.domain.shot_sequence is not None
            else []
        )
        fragments = (
            list(state.domain.fragment_sequence.fragments)
            if state.domain.fragment_sequence is not None
            else []
        )
        instructions = (
            list(state.domain.instructions.fragments)
            if state.domain.instructions is not None
            else []
        )
        shot_ids = {shot.id for shot in shots}
        fragment_ids = {fragment.id for fragment in fragments}
        instruction_ids = {fragment.fragment_id for fragment in instructions}
        refs = {str(ref) for ref in (modified_refs or []) if ref}

        affected_shot_ids = {ref for ref in refs if ref in shot_ids}
        affected_fragment_ids = {ref for ref in refs if ref in fragment_ids}
        affected_instruction_ids = {ref for ref in refs if ref in instruction_ids}
        if affected_shot_ids:
            mapped = {
                fragment.id
                for fragment in fragments
                if fragment.shot_id in affected_shot_ids
            }
            affected_fragment_ids |= mapped
            affected_instruction_ids |= mapped
        if affected_fragment_ids:
            mapped_instructions = {
                fragment.fragment_id
                for fragment in instructions
                if fragment.fragment_id in affected_fragment_ids
            }
            affected_instruction_ids |= mapped_instructions

        if rebuild_from == "segment_shot":
            if affected_shot_ids or affected_fragment_ids or affected_instruction_ids:
                return sorted(
                    affected_shot_ids | affected_fragment_ids | affected_instruction_ids
                )
            if refs:
                # 引用类型不在镜头/片段/提示词集合内时无法安全做局部重建，回退全量
                pass
            return sorted(shot_ids | fragment_ids | instruction_ids)
        if affected_fragment_ids or affected_instruction_ids:
            return sorted(affected_fragment_ids | affected_instruction_ids)
        if refs:
            # 只有 shot 级引用时按镜头映射到片段范围
            if affected_shot_ids:
                mapped = {
                    fragment.id
                    for fragment in fragments
                    if fragment.shot_id in affected_shot_ids
                }
                mapped_instr = {
                    fragment.fragment_id
                    for fragment in instructions
                    if fragment.fragment_id in mapped
                }
                if mapped or mapped_instr:
                    return sorted(mapped | mapped_instr)
        return sorted(fragment_ids | instruction_ids)

    def _execute_rule_round(
        self,
        state: WorkflowState,
        repair_state: Any,
        pending: dict[str, Any],
        expected_revision: int,
    ) -> WorkflowState:
        del expected_revision
        actions = list(pending.get("actions") or [])
        registry = getattr(self, "repair_executor_registry", None)
        if not isinstance(registry, RepairExecutorRegistry):
            registry = build_workflow_repair_registry(self)
        findings: list[SemanticFinding] = []
        for action in actions:
            payload = action.get("finding")
            if not payload:
                self._fail_pending_round(repair_state, pending, "invalid_finding")
                return state
            try:
                findings.append(SemanticFinding.model_validate(payload))
            except Exception as exc:
                self._fail_pending_round(
                    repair_state, pending, "invalid_finding", detail=str(exc)
                )
                return state
        before_snapshot = state.domain.snapshot_film_plan()
        before_fragments = (
            [
                item.model_dump(mode="json")
                for item in state.domain.fragment_sequence.fragments
            ]
            if state.domain.fragment_sequence is not None
            else None
        )
        results = execute_repair_plan(
            {"rounds": [{"actions": actions}]},
            findings,
            state,
            registry,
            round_index=int(pending.get("round_index", 0) or 0),
        )
        repair_state.budget.used_actions += len(actions)
        statuses = [result.status.value for result in results]
        if not results or any(
            result.status != RepairStatus.REPAIRED for result in results
        ):
            if before_snapshot:
                state.domain.restore_film_plan_snapshot(before_snapshot)
            self._fail_pending_round(
                repair_state,
                pending,
                "rule_repair_failed",
                detail=",".join(statuses) or "no_result",
            )
            return state

        results_by_action = {item.action_id: item for item in results}
        action_results: list[dict[str, Any]] = []
        for action in actions:
            executed = results_by_action.get(str(action.get("action_id")))
            if executed is None:
                continue
            action_results.append(
                {
                    "action_id": action.get("action_id"),
                    "issue_code": action.get("issue_code"),
                    "executor_kind": "rule",
                    "executor_ref": action.get("executor_ref")
                    or action.get("issue_code"),
                    "target_id": (action.get("target_refs") or [""])[0],
                    "finding_id": action.get("finding_id"),
                    "fingerprint": action.get("fingerprint"),
                    "status": executed.status.value,
                    "modified_refs": list(executed.modified_refs),
                    "reason": executed.message,
                    "evidence": dict(executed.evidence or {}),
                }
            )
        for target in pending.get("targets") or []:
            fingerprint = str(target.get("fingerprint") or "")
            if not fingerprint:
                continue
            previous = dict(repair_state.ledger.get(fingerprint) or {})
            fp_actions = [
                item
                for item in action_results
                if item.get("fingerprint") == fingerprint
            ]
            first = fp_actions[0] if fp_actions else {}
            repair_state.ledger[fingerprint] = {
                "code": target.get("code"),
                "target_refs": list(target.get("target_refs") or []),
                "attempt": int(previous.get("attempt", 0)) + 1,
                "executor_kind": "rule",
                "executor_ref": first.get("executor_ref") or target.get("code"),
                "patch_summary": {
                    "execution_statuses": [item.get("status") for item in fp_actions]
                },
                "outcome": "applied",
                "failure_reason": None,
                "round_index": pending.get("round_index"),
            }

        stage = str(pending.get("stage") or "")
        self._refresh_stage_issues(state, stage)
        self._persist_stage_result(state, stage)
        if stage == "convert_prompt" and state.domain.fragment_sequence is not None:
            after_fragments = [
                item.model_dump(mode="json")
                for item in state.domain.fragment_sequence.fragments
            ]
            if before_fragments != after_fragments:
                self._persist_stage_result(state, "split_video")
        rebuild_from = pending.get("rebuild_from")
        if not rebuild_from and stage in {
            "parse_script",
            "segment_shot",
            "split_video",
        }:
            rebuild_from = {
                "parse_script": "segment_shot",
                "segment_shot": "split_video",
                "split_video": "convert_prompt",
            }.get(stage)
        pending["status"] = "applied"
        pending["applied_actions"] = action_results
        pending["deterministic_checks"] = {}
        pending["applied_revision"] = state.domain.current_revision()
        pending["rebuild_from"] = rebuild_from
        pending["rebuild_scope"] = (
            self._downstream_rebuild_scope(
                state,
                str(rebuild_from),
                [
                    str(ref)
                    for item in action_results
                    for ref in (item.get("modified_refs") or [])
                ],
            )
            if rebuild_from
            else []
        )
        if rebuild_from:
            repair_state.rebuild_pending = True
            repair_state.rebuild_from = str(rebuild_from)
            repair_state.reaudit_pending = True
            repair_state.phase = "rebuilding"
        else:
            repair_state.rebuild_pending = False
            repair_state.rebuild_from = None
            repair_state.reaudit_pending = False
            repair_state.phase = "applied"
        info(
            f"结构化规则修复已提交: round={pending.get('round_id')}, "
            f"actions={len(action_results)}, stage={stage}, "
            f"rebuild_from={rebuild_from}"
        )
        return state

    def _execute_split_video_round(
        self,
        state: WorkflowState,
        repair_state: Any,
        pending: dict[str, Any],
        expected_revision: int,
    ) -> WorkflowState:
        fragment_sequence = state.domain.fragment_sequence
        if fragment_sequence is None or not fragment_sequence.fragments:
            self._fail_pending_round(repair_state, pending, "fragment_sequence_missing")
            return state

        context = build_finding_audit_context(state)
        targets_by_fp = {
            str(target.get("fingerprint")): target
            for target in (pending.get("targets") or [])
            if target.get("fingerprint")
        }
        baseline_sequence = fragment_sequence
        working_sequence = fragment_sequence.model_copy(deep=True)
        authorized_refs = set(pending.get("authorized_refs") or [])
        deterministic_checks: dict[str, dict[str, Any]] = {}
        action_results: list[dict[str, Any]] = []
        total_tokens = 0

        for action in pending.get("actions") or []:
            action_budget = budget_exhausted_reason(repair_state)
            if action_budget:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    f"budget_exhausted:{action_budget}",
                )
                return state
            fingerprint = str(action.get("fingerprint") or "")
            target_refs = list(action.get("target_refs") or [])
            if not target_refs:
                self._fail_pending_round(repair_state, pending, "missing_target_refs")
                return state
            target_id = str(target_refs[0])
            target_info = targets_by_fp.get(fingerprint) or {}
            finding_payload = action.get("finding") or target_info
            try:
                finding = SemanticFinding.model_validate(finding_payload)
            except Exception as exc:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "invalid_finding",
                    detail=str(exc),
                )
                return state
            finding_id = str(action.get("finding_id") or finding.finding_id)
            target_index = next(
                (
                    index
                    for index, fragment in enumerate(working_sequence.fragments)
                    if fragment.id == target_id
                ),
                None,
            )
            if target_index is None:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "target_not_found",
                    detail=target_id,
                )
                return state

            response, error_reason, token_cost = self._request_split_patch_response(
                action=action,
                finding=finding,
                finding_id=finding_id,
                target_id=target_id,
                target_index=target_index,
                sequence=working_sequence,
                context=context,
                recent_failures=self._recent_failures(repair_state, fingerprint),
                expected_revision=expected_revision,
            )
            total_tokens += token_cost
            record_tokens(repair_state, token_cost, estimated=True)
            if response is None:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    error_reason or "llm_patch_failed",
                    detail=error_reason,
                )
                return state
            if response.finding_id != finding_id:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "finding_mismatch",
                    detail=(f"expected={finding_id}, actual={response.finding_id}"),
                )
                return state
            if response.expected_revision != expected_revision:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "stale_revision",
                    detail=(
                        f"expected={expected_revision}, "
                        f"response={response.expected_revision}"
                    ),
                )
                return state
            if response.target_id != target_id:
                reason = (
                    "out_of_bounds"
                    if any(
                        fragment.id == response.target_id
                        for fragment in working_sequence.fragments
                    )
                    else "target_not_found"
                )
                self._fail_pending_round(
                    repair_state,
                    pending,
                    reason,
                    detail=(f"expected={target_id}, actual={response.target_id}"),
                )
                return state

            try:
                applied = apply_split_video_patch(
                    working_sequence, target_id, response.patch
                )
            except SplitPatchValidationError as exc:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "patch_rejected",
                    detail=str(exc),
                )
                return state
            if not applied.modified_refs:
                self._fail_pending_round(repair_state, pending, "no_change")
                return state
            allowed = authorized_refs or set(target_refs)
            if not set(applied.modified_refs).issubset(allowed):
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "out_of_bounds",
                    detail=str(applied.modified_refs),
                )
                return state

            working_sequence = applied.sequence
            checks = split_deterministic_check_results(
                finding.code,
                sequence=working_sequence,
                finding=finding,
                baseline_sequence=baseline_sequence,
            )
            failed_checks = [name for name, passed in checks.items() if not passed]
            existing = deterministic_checks.get(fingerprint)
            if existing is None:
                deterministic_checks[fingerprint] = {
                    "passed": not failed_checks,
                    "checks": checks,
                    "failed": failed_checks,
                }
            else:
                merged_checks = {**existing["checks"], **checks}
                merged_failed = sorted(
                    {name for name, passed in merged_checks.items() if not passed}
                )
                deterministic_checks[fingerprint] = {
                    "passed": not merged_failed,
                    "checks": merged_checks,
                    "failed": merged_failed,
                }

            digest = _patch_digest(response.patch.model_dump(mode="json"))
            action_results.append(
                {
                    "action_id": action.get("action_id"),
                    "issue_code": action.get("issue_code"),
                    "executor_kind": action.get("executor_kind"),
                    "executor_ref": action.get("executor_ref"),
                    "target_id": target_id,
                    "finding_id": finding_id,
                    "fingerprint": fingerprint,
                    "changed_fields": list(applied.changed_fields),
                    "modified_refs": list(applied.modified_refs),
                    "patch_digest": digest,
                    "patch_summary": split_patch_summary(response.patch),
                    "reason": response.reason,
                }
            )
            repair_state.budget.used_actions += 1

        state.domain.fragment_sequence = working_sequence
        self._refresh_stage_issues(state, "split_video")
        self._persist_stage_result(state, "split_video")
        new_revision = state.domain.current_revision()
        for target in pending.get("targets") or []:
            fingerprint = str(target.get("fingerprint") or "")
            if not fingerprint:
                continue
            previous = dict(repair_state.ledger.get(fingerprint) or {})
            attempt = int(previous.get("attempt", 0)) + 1
            fp_actions = [
                item
                for item in action_results
                if item.get("fingerprint") == fingerprint
            ]
            digest = _patch_digest([item.get("patch_digest") for item in fp_actions])
            summary = (
                fp_actions[0]["patch_summary"]
                if len(fp_actions) == 1
                else {"patches": [item["patch_summary"] for item in fp_actions]}
            )
            repair_state.ledger[fingerprint] = {
                "code": target.get("code"),
                "target_refs": list(target.get("target_refs") or []),
                "attempt": attempt,
                "executor_kind": "llm",
                "executor_ref": "llm:split_video",
                "patch_digest": digest,
                "patch_summary": summary,
                "outcome": "applied",
                "failure_reason": None,
                "round_index": pending.get("round_index"),
                "deterministic_checks": deterministic_checks.get(fingerprint),
                "model": self._repair_model_name(state),
                "prompt_version": SPLIT_REPAIR_PROMPT_VERSION,
                "tokens_estimated": True,
            }

        rebuild_from = "convert_prompt"
        instruction_ids = (
            {fragment.fragment_id for fragment in state.domain.instructions.fragments}
            if state.domain.instructions is not None
            else set()
        )
        rebuild_scope = sorted(
            {fragment.id for fragment in working_sequence.fragments} | instruction_ids
        )
        pending["status"] = "applied"
        pending["applied_actions"] = action_results
        pending["deterministic_checks"] = deterministic_checks
        pending["applied_revision"] = new_revision
        pending["rebuild_from"] = rebuild_from
        pending["rebuild_scope"] = rebuild_scope
        pending["llm"] = {
            "model": self._repair_model_name(state),
            "prompt_version": SPLIT_REPAIR_PROMPT_VERSION,
            "tokens": total_tokens,
            "estimated": True,
            "elapsed_seconds": repair_elapsed_seconds(repair_state),
        }
        repair_state.rebuild_pending = True
        repair_state.rebuild_from = rebuild_from
        repair_state.reaudit_pending = True
        repair_state.phase = "rebuilding"
        info(
            f"结构化 split_video 修复已提交: round={pending.get('round_id')}, "
            f"actions={len(action_results)}, revision={new_revision}, "
            f"rebuild_from={rebuild_from}"
        )
        return state

    @staticmethod
    def _merge_fingerprint_checks(
        deterministic_checks: dict[str, dict[str, Any]],
        fingerprint: str,
        checks: dict[str, bool],
    ) -> None:
        failed_checks = [name for name, passed in checks.items() if not passed]
        existing = deterministic_checks.get(fingerprint)
        if existing is None:
            deterministic_checks[fingerprint] = {
                "passed": not failed_checks,
                "checks": checks,
                "failed": failed_checks,
            }
            return
        merged_checks = {**existing["checks"], **checks}
        merged_failed = sorted(
            {name for name, passed in merged_checks.items() if not passed}
        )
        deterministic_checks[fingerprint] = {
            "passed": not merged_failed,
            "checks": merged_checks,
            "failed": merged_failed,
        }

    def _execute_segment_shot_round(
        self,
        state: WorkflowState,
        repair_state: Any,
        pending: dict[str, Any],
        expected_revision: int,
    ) -> WorkflowState:
        shot_sequence = state.domain.shot_sequence
        if shot_sequence is None or not shot_sequence.shots:
            self._fail_pending_round(repair_state, pending, "shot_sequence_missing")
            return state
        context = build_finding_audit_context(state)
        source_element_ids = set((context.get("elements") or {}).keys())
        targets_by_fp = {
            str(target.get("fingerprint")): target
            for target in (pending.get("targets") or [])
            if target.get("fingerprint")
        }
        baseline_sequence = shot_sequence
        working_sequence = shot_sequence.model_copy(deep=True)
        authorized_refs = set(pending.get("authorized_refs") or [])
        deterministic_checks: dict[str, dict[str, Any]] = {}
        action_results: list[dict[str, Any]] = []
        total_tokens = 0

        for action in pending.get("actions") or []:
            action_budget = budget_exhausted_reason(repair_state)
            if action_budget:
                self._fail_pending_round(
                    repair_state, pending, f"budget_exhausted:{action_budget}"
                )
                return state
            fingerprint = str(action.get("fingerprint") or "")
            target_refs = list(action.get("target_refs") or [])
            if not target_refs:
                self._fail_pending_round(repair_state, pending, "missing_target_refs")
                return state
            target_id = str(target_refs[0])
            target_info = targets_by_fp.get(fingerprint) or {}
            finding_payload = action.get("finding") or target_info
            try:
                finding = SemanticFinding.model_validate(finding_payload)
            except Exception as exc:
                self._fail_pending_round(
                    repair_state, pending, "invalid_finding", detail=str(exc)
                )
                return state
            finding_id = str(action.get("finding_id") or finding.finding_id)
            target_shot = next(
                (shot for shot in working_sequence.shots if shot.id == target_id), None
            )
            if target_shot is None:
                self._fail_pending_round(
                    repair_state, pending, "target_not_found", detail=target_id
                )
                return state
            response, error_reason, token_cost = self._request_shot_patch_response(
                action=action,
                finding=finding,
                finding_id=finding_id,
                target_id=target_id,
                target_shot=target_shot,
                context=context,
                recent_failures=self._recent_failures(repair_state, fingerprint),
                expected_revision=expected_revision,
            )
            total_tokens += token_cost
            record_tokens(repair_state, token_cost, estimated=True)
            if response is None:
                self._fail_pending_round(
                    repair_state, pending, error_reason or "llm_patch_failed"
                )
                return state
            if response.finding_id != finding_id:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "finding_mismatch",
                    detail=f"expected={finding_id}, actual={response.finding_id}",
                )
                return state
            if response.expected_revision != expected_revision:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "stale_revision",
                    detail=(
                        f"expected={expected_revision}, "
                        f"response={response.expected_revision}"
                    ),
                )
                return state
            if response.target_id != target_id:
                reason = (
                    "out_of_bounds"
                    if any(
                        shot.id == response.target_id for shot in working_sequence.shots
                    )
                    else "target_not_found"
                )
                self._fail_pending_round(
                    repair_state,
                    pending,
                    reason,
                    detail=f"expected={target_id}, actual={response.target_id}",
                )
                return state
            try:
                applied = apply_shot_patch(
                    working_sequence,
                    target_id,
                    response.patch,
                    source_element_ids=source_element_ids,
                )
            except ShotPatchValidationError as exc:
                self._fail_pending_round(
                    repair_state, pending, "patch_rejected", detail=str(exc)
                )
                return state
            if not applied.modified_refs:
                self._fail_pending_round(repair_state, pending, "no_change")
                return state
            allowed = authorized_refs or set(target_refs)
            if not set(applied.modified_refs).issubset(allowed):
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "out_of_bounds",
                    detail=str(applied.modified_refs),
                )
                return state
            working_sequence = applied.sequence
            checks = shot_deterministic_check_results(
                finding.code,
                sequence=working_sequence,
                finding=finding,
                baseline_sequence=baseline_sequence,
                source_element_ids=source_element_ids,
            )
            self._merge_fingerprint_checks(deterministic_checks, fingerprint, checks)
            digest = _patch_digest(response.patch.model_dump(mode="json"))
            action_results.append(
                {
                    "action_id": action.get("action_id"),
                    "issue_code": action.get("issue_code"),
                    "executor_kind": action.get("executor_kind"),
                    "executor_ref": action.get("executor_ref"),
                    "target_id": target_id,
                    "finding_id": finding_id,
                    "fingerprint": fingerprint,
                    "changed_fields": list(applied.changed_fields),
                    "modified_refs": list(applied.modified_refs),
                    "patch_digest": digest,
                    "patch_summary": shot_patch_summary(response.patch),
                    "reason": response.reason,
                }
            )
            repair_state.budget.used_actions += 1

        state.domain.shot_sequence = working_sequence
        self._refresh_stage_issues(state, "segment_shot")
        self._persist_stage_result(state, "segment_shot")
        new_revision = state.domain.current_revision()
        for target in pending.get("targets") or []:
            fingerprint = str(target.get("fingerprint") or "")
            if not fingerprint:
                continue
            previous = dict(repair_state.ledger.get(fingerprint) or {})
            fp_actions = [
                item
                for item in action_results
                if item.get("fingerprint") == fingerprint
            ]
            repair_state.ledger[fingerprint] = {
                "code": target.get("code"),
                "target_refs": list(target.get("target_refs") or []),
                "attempt": int(previous.get("attempt", 0)) + 1,
                "executor_kind": "llm",
                "executor_ref": "llm:segment_shot",
                "patch_digest": _patch_digest(
                    [item.get("patch_digest") for item in fp_actions]
                ),
                "patch_summary": (
                    fp_actions[0]["patch_summary"]
                    if len(fp_actions) == 1
                    else {"patches": [item["patch_summary"] for item in fp_actions]}
                ),
                "outcome": "applied",
                "failure_reason": None,
                "round_index": pending.get("round_index"),
                "deterministic_checks": deterministic_checks.get(fingerprint),
                "model": self._repair_model_name(state),
                "prompt_version": SHOT_REPAIR_PROMPT_VERSION,
                "tokens_estimated": True,
            }

        rebuild_from = "split_video"
        fragment_ids = (
            {fragment.id for fragment in state.domain.fragment_sequence.fragments}
            if state.domain.fragment_sequence is not None
            else set()
        )
        instruction_ids = (
            {fragment.fragment_id for fragment in state.domain.instructions.fragments}
            if state.domain.instructions is not None
            else set()
        )
        rebuild_scope = sorted(fragment_ids | instruction_ids)
        pending["status"] = "applied"
        pending["applied_actions"] = action_results
        pending["deterministic_checks"] = deterministic_checks
        pending["applied_revision"] = new_revision
        pending["rebuild_from"] = rebuild_from
        pending["rebuild_scope"] = rebuild_scope
        pending["llm"] = {
            "model": self._repair_model_name(state),
            "prompt_version": SHOT_REPAIR_PROMPT_VERSION,
            "tokens": total_tokens,
            "estimated": True,
            "elapsed_seconds": repair_elapsed_seconds(repair_state),
        }
        repair_state.rebuild_pending = True
        repair_state.rebuild_from = rebuild_from
        repair_state.reaudit_pending = True
        repair_state.phase = "rebuilding"
        info(
            f"结构化 segment_shot 修复已提交: round={pending.get('round_id')}, "
            f"actions={len(action_results)}, revision={new_revision}, "
            f"rebuild_from={rebuild_from}"
        )
        return state

    def _execute_parse_script_round(
        self,
        state: WorkflowState,
        repair_state: Any,
        pending: dict[str, Any],
        expected_revision: int,
    ) -> WorkflowState:
        parsed_script = state.domain.parsed_script
        if parsed_script is None or not parsed_script.scenes:
            self._fail_pending_round(repair_state, pending, "parsed_script_missing")
            return state
        raw_script = state.input.raw_script or ""
        targets_by_fp = {
            str(target.get("fingerprint")): target
            for target in (pending.get("targets") or [])
            if target.get("fingerprint")
        }
        baseline_script = parsed_script
        working_script = parsed_script.model_copy(deep=True)
        authorized_refs = set(pending.get("authorized_refs") or [])
        deterministic_checks: dict[str, dict[str, Any]] = {}
        action_results: list[dict[str, Any]] = []
        total_tokens = 0

        for action in pending.get("actions") or []:
            action_budget = budget_exhausted_reason(repair_state)
            if action_budget:
                self._fail_pending_round(
                    repair_state, pending, f"budget_exhausted:{action_budget}"
                )
                return state
            fingerprint = str(action.get("fingerprint") or "")
            target_refs = list(action.get("target_refs") or [])
            if not target_refs:
                self._fail_pending_round(repair_state, pending, "missing_target_refs")
                return state
            target_id = str(target_refs[0])
            target_info = targets_by_fp.get(fingerprint) or {}
            finding_payload = action.get("finding") or target_info
            try:
                finding = SemanticFinding.model_validate(finding_payload)
            except Exception as exc:
                self._fail_pending_round(
                    repair_state, pending, "invalid_finding", detail=str(exc)
                )
                return state
            finding_id = str(action.get("finding_id") or finding.finding_id)
            target_element = next(
                (
                    (scene, element)
                    for scene in working_script.scenes
                    for element in scene.elements
                    if element.id == target_id
                ),
                None,
            )
            if target_element is None:
                self._fail_pending_round(
                    repair_state, pending, "target_not_found", detail=target_id
                )
                return state
            target_scene, element = target_element
            response, error_reason, token_cost = (
                self._request_parse_script_patch_response(
                    action=action,
                    finding=finding,
                    finding_id=finding_id,
                    target_id=target_id,
                    target_scene_id=target_scene.id,
                    target_element=element,
                    raw_script=raw_script,
                    recent_failures=self._recent_failures(repair_state, fingerprint),
                    expected_revision=expected_revision,
                )
            )
            total_tokens += token_cost
            record_tokens(repair_state, token_cost, estimated=True)
            if response is None:
                self._fail_pending_round(
                    repair_state, pending, error_reason or "llm_patch_failed"
                )
                return state
            if response.finding_id != finding_id:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "finding_mismatch",
                    detail=f"expected={finding_id}, actual={response.finding_id}",
                )
                return state
            if response.expected_revision != expected_revision:
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "stale_revision",
                    detail=(
                        f"expected={expected_revision}, "
                        f"response={response.expected_revision}"
                    ),
                )
                return state
            if response.target_id != target_id:
                reason = (
                    "out_of_bounds"
                    if any(
                        resp_element.id == response.target_id
                        for scene in working_script.scenes
                        for resp_element in scene.elements
                    )
                    else "target_not_found"
                )
                self._fail_pending_round(
                    repair_state,
                    pending,
                    reason,
                    detail=f"expected={target_id}, actual={response.target_id}",
                )
                return state
            try:
                applied = apply_parse_script_patch(
                    working_script,
                    target_id,
                    response.patch,
                    raw_script=raw_script,
                )
            except ScriptPatchValidationError as exc:
                self._fail_pending_round(
                    repair_state, pending, "patch_rejected", detail=str(exc)
                )
                return state
            if not applied.modified_refs:
                self._fail_pending_round(repair_state, pending, "no_change")
                return state
            allowed = authorized_refs or set(target_refs)
            if not set(applied.modified_refs).issubset(allowed):
                self._fail_pending_round(
                    repair_state,
                    pending,
                    "out_of_bounds",
                    detail=str(applied.modified_refs),
                )
                return state
            working_script = applied.parsed_script
            checks = parse_script_deterministic_check_results(
                finding.code,
                parsed_script=working_script,
                finding=finding,
                baseline_script=baseline_script,
                raw_script=raw_script,
            )
            self._merge_fingerprint_checks(deterministic_checks, fingerprint, checks)
            digest = _patch_digest(response.patch.model_dump(mode="json"))
            action_results.append(
                {
                    "action_id": action.get("action_id"),
                    "issue_code": action.get("issue_code"),
                    "executor_kind": action.get("executor_kind"),
                    "executor_ref": action.get("executor_ref"),
                    "target_id": target_id,
                    "finding_id": finding_id,
                    "fingerprint": fingerprint,
                    "changed_fields": list(applied.changed_fields),
                    "modified_refs": list(applied.modified_refs),
                    "patch_digest": digest,
                    "patch_summary": parse_script_patch_summary(response.patch),
                    "reason": response.reason,
                }
            )
            repair_state.budget.used_actions += 1

        state.domain.parsed_script = working_script
        self._refresh_stage_issues(state, "parse_script")
        self._persist_stage_result(state, "parse_script")
        new_revision = state.domain.current_revision()
        for target in pending.get("targets") or []:
            fingerprint = str(target.get("fingerprint") or "")
            if not fingerprint:
                continue
            previous = dict(repair_state.ledger.get(fingerprint) or {})
            fp_actions = [
                item
                for item in action_results
                if item.get("fingerprint") == fingerprint
            ]
            repair_state.ledger[fingerprint] = {
                "code": target.get("code"),
                "target_refs": list(target.get("target_refs") or []),
                "attempt": int(previous.get("attempt", 0)) + 1,
                "executor_kind": "llm",
                "executor_ref": "llm:parse_script",
                "patch_digest": _patch_digest(
                    [item.get("patch_digest") for item in fp_actions]
                ),
                "patch_summary": (
                    fp_actions[0]["patch_summary"]
                    if len(fp_actions) == 1
                    else {"patches": [item["patch_summary"] for item in fp_actions]}
                ),
                "outcome": "applied",
                "failure_reason": None,
                "round_index": pending.get("round_index"),
                "deterministic_checks": deterministic_checks.get(fingerprint),
                "model": self._repair_model_name(state),
                "prompt_version": SCRIPT_REPAIR_PROMPT_VERSION,
                "tokens_estimated": True,
            }

        rebuild_from = "segment_shot"
        shot_ids = (
            {shot.id for shot in state.domain.shot_sequence.shots}
            if state.domain.shot_sequence is not None
            else set()
        )
        fragment_ids = (
            {fragment.id for fragment in state.domain.fragment_sequence.fragments}
            if state.domain.fragment_sequence is not None
            else set()
        )
        instruction_ids = (
            {fragment.fragment_id for fragment in state.domain.instructions.fragments}
            if state.domain.instructions is not None
            else set()
        )
        rebuild_scope = sorted(shot_ids | fragment_ids | instruction_ids)
        pending["status"] = "applied"
        pending["applied_actions"] = action_results
        pending["deterministic_checks"] = deterministic_checks
        pending["applied_revision"] = new_revision
        pending["rebuild_from"] = rebuild_from
        pending["rebuild_scope"] = rebuild_scope
        pending["llm"] = {
            "model": self._repair_model_name(state),
            "prompt_version": SCRIPT_REPAIR_PROMPT_VERSION,
            "tokens": total_tokens,
            "estimated": True,
            "elapsed_seconds": repair_elapsed_seconds(repair_state),
        }
        repair_state.rebuild_pending = True
        repair_state.rebuild_from = rebuild_from
        repair_state.reaudit_pending = True
        repair_state.phase = "rebuilding"
        info(
            f"结构化 parse_script 修复已提交: round={pending.get('round_id')}, "
            f"actions={len(action_results)}, revision={new_revision}, "
            f"rebuild_from={rebuild_from}"
        )
        return state

    def _request_shot_patch_response(
        self,
        *,
        action: dict[str, Any],
        finding: SemanticFinding,
        finding_id: str,
        target_id: str,
        target_shot: Any,
        context: dict[str, Any],
        recent_failures: list[dict[str, Any]],
        expected_revision: int,
    ) -> tuple[ShotPatchResponse | None, str | None, int]:
        del action
        llm_client = getattr(self, "llm", None)
        if llm_client is None:
            return None, "llm_unavailable", 0
        elements = context.get("elements") or {}
        relevant_refs = list(target_shot.element_ids or []) + list(finding.source_refs)
        relevant_elements = {}
        for ref in relevant_refs:
            if ref in elements and ref not in relevant_elements:
                relevant_elements[ref] = elements[ref]
        payload = {
            "finding_id": finding_id,
            "target_id": target_id,
            "expected_revision": expected_revision,
            "finding": {
                "code": finding.code,
                "severity": finding.severity.value,
                "message": finding.message,
                "target_refs": list(finding.target_refs),
                "source_refs": list(finding.source_refs),
                "evidence": dict(finding.evidence),
                "expected": finding.expected,
            },
            "target": {
                "shot_id": target_shot.id,
                "scene_id": target_shot.scene_id,
                "description": target_shot.description,
                "element_ids": list(target_shot.element_ids or []),
                "duration": target_shot.duration,
                "shot_type": str(
                    getattr(target_shot.shot_type, "value", target_shot.shot_type)
                ),
                "main_character": target_shot.main_character,
            },
            "source_context": {
                "elements": relevant_elements,
                "all_source_element_ids": sorted(elements.keys())[:200],
                "scene_summaries": context.get("scene_summaries") or {},
                "character_anchors": context.get("character_anchors") or {},
            },
            "allowed_patch_fields": ["description", "element_ids"],
            "recent_failures": recent_failures,
            "prompt_version": SHOT_REPAIR_PROMPT_VERSION,
        }
        constraints = (
            "\n输出必须严格符合以下结构（所有字段均为实际值）：\n"
            f'- finding_id = "{finding_id}"\n'
            f'- target_id = "{target_id}"\n'
            f"- expected_revision = {expected_revision}\n"
            "- patch 至少包含 description 或 element_ids 中的一项；\n"
            "- element_ids 出现时必须给出完整列表，只能追加源元素 ID，不能移除原有 ID；\n"
            "- 只返回 JSON 对象，不要添加解释或 Markdown 代码块。"
        )
        base_user_prompt = (
            "请根据以下结构化 Finding 与镜头上下文生成受约束 patch：\n"
            + json.dumps(payload, ensure_ascii=False, default=str)
            + constraints
        )
        messages = [
            {"role": "system", "content": _SHOT_SYSTEM_PROMPT},
            {"role": "user", "content": base_user_prompt},
        ]
        estimated_total = _estimate_tokens(_SHOT_SYSTEM_PROMPT, base_user_prompt)
        return self._call_stage_patch_model(
            llm_client=llm_client,
            messages=messages,
            response_model=ShotPatchResponse,
            estimated_total=estimated_total,
        )

    def _request_parse_script_patch_response(
        self,
        *,
        action: dict[str, Any],
        finding: SemanticFinding,
        finding_id: str,
        target_id: str,
        target_scene_id: str,
        target_element: Any,
        raw_script: str,
        recent_failures: list[dict[str, Any]],
        expected_revision: int,
    ) -> tuple[ParseScriptPatchResponse | None, str | None, int]:
        del action
        llm_client = getattr(self, "llm", None)
        if llm_client is None:
            return None, "llm_unavailable", 0
        element_type = getattr(target_element.type, "value", target_element.type)
        payload = {
            "finding_id": finding_id,
            "target_id": target_id,
            "expected_revision": expected_revision,
            "finding": {
                "code": finding.code,
                "severity": finding.severity.value,
                "message": finding.message,
                "target_refs": list(finding.target_refs),
                "source_refs": list(finding.source_refs),
                "evidence": dict(finding.evidence),
                "expected": finding.expected,
            },
            "target": {
                "element_id": target_element.id,
                "scene_id": target_scene_id,
                "type": str(element_type),
                "character": target_element.character,
                "sequence": target_element.sequence,
                "content": target_element.content,
                "description": target_element.description,
            },
            "raw_script": raw_script[:12000],
            "allowed_patch_fields": ["content", "description"],
            "recent_failures": recent_failures,
            "prompt_version": SCRIPT_REPAIR_PROMPT_VERSION,
        }
        constraints = (
            "\n输出必须严格符合以下结构（所有字段均为实际值）：\n"
            f'- finding_id = "{finding_id}"\n'
            f'- target_id = "{target_id}"\n'
            f"- expected_revision = {expected_revision}\n"
            "- patch 至少包含 content 或 description 中的一项；\n"
            "- 新文本必须是 raw_script 中的逐字连续片段（只忽略空白差异）；\n"
            "- 只返回 JSON 对象，不要添加解释或 Markdown 代码块。"
        )
        base_user_prompt = (
            "请根据以下结构化 Finding 与解析上下文生成受约束 patch：\n"
            + json.dumps(payload, ensure_ascii=False, default=str)
            + constraints
        )
        messages = [
            {"role": "system", "content": _SCRIPT_SYSTEM_PROMPT},
            {"role": "user", "content": base_user_prompt},
        ]
        estimated_total = _estimate_tokens(_SCRIPT_SYSTEM_PROMPT, base_user_prompt)
        return self._call_stage_patch_model(
            llm_client=llm_client,
            messages=messages,
            response_model=ParseScriptPatchResponse,
            estimated_total=estimated_total,
        )

    @staticmethod
    def _call_stage_patch_model(
        *,
        llm_client: Any,
        messages: list[dict[str, str]],
        response_model: Any,
        estimated_total: int,
    ) -> tuple[Any | None, str | None, int]:
        last_error = "llm_patch_parse_failed"
        for attempt in range(2):
            try:
                from penshot.providers.client_factory import llm_chat_complete

                raw = llm_chat_complete(llm_client, messages, agent_name="repair")
            except Exception as exc:
                last_error = f"llm_call_failed:{type(exc).__name__}"
                if attempt == 0:
                    continue
                return None, last_error, estimated_total
            estimated_total += _estimate_tokens(str(raw))
            try:
                parsed = parse_json_response(raw) if isinstance(raw, str) else raw
                response = response_model.model_validate(parsed)
            except Exception as exc:
                last_error = "llm_patch_parse_failed"
                if attempt == 0:
                    messages = [
                        *messages,
                        {"role": "assistant", "content": str(raw)[:2000]},
                        {
                            "role": "user",
                            "content": (
                                "上一次输出未通过严格 JSON/schema 校验："
                                f"{type(exc).__name__}: {exc}。"
                                "请只返回符合规定字段的 JSON 对象。"
                            ),
                        },
                    ]
                    continue
                return None, last_error, estimated_total
            return response, None, estimated_total
        return None, last_error, estimated_total

    def _request_split_patch_response(
        self,
        *,
        action: dict[str, Any],
        finding: SemanticFinding,
        finding_id: str,
        target_id: str,
        target_index: int,
        sequence: Any,
        context: dict[str, Any],
        recent_failures: list[dict[str, Any]],
        expected_revision: int,
    ) -> tuple[SplitVideoPatchResponse | None, str | None, int]:
        llm_client = getattr(self, "llm", None)
        if llm_client is None:
            return None, "llm_unavailable", 0
        fragment = sequence.fragments[target_index]
        neighbors = []
        for index in (target_index - 1, target_index + 1):
            if 0 <= index < len(sequence.fragments):
                neighbor = sequence.fragments[index]
                neighbors.append(
                    {
                        "fragment_id": neighbor.id,
                        "start_time": neighbor.start_time,
                        "duration": neighbor.duration,
                        "shot_id": neighbor.shot_id,
                    }
                )
        elements = context.get("elements") or {}
        relevant_elements = {
            ref: elements[ref] for ref in finding.source_refs if ref in elements
        }
        linked_refs = list(fragment.element_ids or [])
        relevant_elements.update(
            {
                ref: elements[ref]
                for ref in linked_refs
                if ref in elements and ref not in relevant_elements
            }
        )
        payload = {
            "finding_id": finding_id,
            "target_id": target_id,
            "expected_revision": expected_revision,
            "finding": {
                "code": finding.code,
                "severity": finding.severity.value,
                "message": finding.message,
                "target_refs": list(finding.target_refs),
                "source_refs": list(finding.source_refs),
                "evidence": dict(finding.evidence),
                "expected": finding.expected,
            },
            "target": {
                "fragment_id": fragment.id,
                "start_time": fragment.start_time,
                "duration": fragment.duration,
                "shot_id": fragment.shot_id,
                "scene_id": fragment.scene_id,
                "element_ids": list(fragment.element_ids or []),
                "description": fragment.description,
                "neighbors": neighbors,
                "fragment_count": len(sequence.fragments),
            },
            "source_context": {
                "elements": relevant_elements,
                "scene_summaries": context.get("scene_summaries") or {},
                "character_anchors": context.get("character_anchors") or {},
                "style_constraints": context.get("style_constraints") or [],
            },
            "allowed_patch_fields": [
                "duration",
                "adjacent[].fragment_id/duration/start_time",
            ],
            "recent_failures": recent_failures,
            "prompt_version": SPLIT_REPAIR_PROMPT_VERSION,
        }
        constraints = (
            "\n输出必须严格符合以下结构（所有字段均为实际值）：\n"
            f'- finding_id = "{finding_id}"\n'
            f'- target_id = "{target_id}"\n'
            f"- expected_revision = {expected_revision}\n"
            "- patch 至少包含 duration 或 adjacent 中的一项；\n"
            "- adjacent 只能引用 neighbors 中给出的相邻片段；\n"
            "- 必须保持时间线连续：所有片段 start_time + duration 与下一片段 "
            "start_time 对齐，片段时长在允许范围内；\n"
            "- 只返回 JSON 对象，不要添加解释或 Markdown 代码块。"
        )
        base_user_prompt = (
            "请根据以下结构化 Finding 与片段边界上下文生成受约束 patch：\n"
            + json.dumps(payload, ensure_ascii=False, default=str)
            + constraints
        )
        messages = [
            {"role": "system", "content": _SPLIT_SYSTEM_PROMPT},
            {"role": "user", "content": base_user_prompt},
        ]
        estimated_total = _estimate_tokens(_SPLIT_SYSTEM_PROMPT, base_user_prompt)
        last_error = "llm_patch_parse_failed"
        for attempt in range(2):
            try:
                from penshot.providers.client_factory import llm_chat_complete

                raw = llm_chat_complete(llm_client, messages, agent_name="repair")
            except Exception as exc:
                last_error = f"llm_call_failed:{type(exc).__name__}"
                if attempt == 0:
                    continue
                return None, last_error, estimated_total
            estimated_total += _estimate_tokens(str(raw))
            try:
                parsed = parse_json_response(raw) if isinstance(raw, str) else raw
                response = SplitVideoPatchResponse.model_validate(parsed)
            except Exception as exc:
                last_error = "llm_patch_parse_failed"
                if attempt == 0:
                    messages = [
                        *messages,
                        {"role": "assistant", "content": str(raw)[:2000]},
                        {
                            "role": "user",
                            "content": (
                                "上一次输出未通过严格 JSON/schema 校验："
                                f"{type(exc).__name__}: {exc}。"
                                "请只返回符合规定字段的 JSON 对象。"
                            ),
                        },
                    ]
                    continue
                return None, last_error, estimated_total
            return response, None, estimated_total
        return None, last_error, estimated_total

    @staticmethod
    def _fail_pending_round(
        repair_state: Any,
        pending: dict[str, Any],
        reason: str,
        *,
        detail: str | None = None,
    ) -> None:
        pending["status"] = "failed"
        pending["failure_reason"] = reason
        pending["failure_detail"] = detail
        repair_state.stop_reason = reason
        repair_state.phase = "done"

    def _repair_model_name(self, state: WorkflowState) -> str:
        config = None
        auditor = getattr(self, "quality_auditor", None)
        config = getattr(auditor, "config", None) or state.input.user_config
        llm_config = getattr(config, "llm", None)
        model_name = getattr(llm_config, "model_name", None)
        if model_name:
            return str(model_name)
        llm_client = getattr(self, "llm", None)
        model_attr = getattr(llm_client, "model_name", None)
        return str(model_attr) if model_attr else "unknown"

    @staticmethod
    def _recent_failures(repair_state: Any, fingerprint: str) -> list[dict[str, Any]]:
        failures: list[dict[str, Any]] = []
        ledger_entry = repair_state.ledger.get(fingerprint) or {}
        if ledger_entry.get("failure_reason") or ledger_entry.get("outcome") in {
            "persistent",
            "failed",
            "rolled_back",
        }:
            failures.append(
                {
                    "code": ledger_entry.get("code"),
                    "patch_summary": ledger_entry.get("patch_summary"),
                    "failure_reason": ledger_entry.get("failure_reason"),
                    "outcome": ledger_entry.get("outcome"),
                }
            )
        for entry in reversed(repair_state.history[-10:]):
            reasons = entry.get("failure_reasons") or {}
            if fingerprint in reasons or fingerprint in (entry.get("persistent") or []):
                failures.append(
                    {
                        "round_index": entry.get("round_index"),
                        "outcome": entry.get("outcome"),
                        "failure_reason": reasons.get(fingerprint)
                        or entry.get("reason"),
                    }
                )
        return failures[:2]

    def _request_patch_response(
        self,
        *,
        action: dict[str, Any],
        finding: SemanticFinding,
        finding_id: str,
        target_fragment: AIVideoPrompt,
        context: dict[str, Any],
        recent_failures: list[dict[str, Any]],
        expected_revision: int,
    ) -> tuple[ConvertPromptPatchResponse | None, str | None, int]:
        llm_client = getattr(self, "llm", None)
        if llm_client is None:
            return None, "llm_unavailable", 0
        target_id = target_fragment.fragment_id
        source_refs = list(finding.source_refs)
        elements = context.get("elements") or {}
        relevant_elements = {
            ref: elements[ref] for ref in source_refs if ref in elements
        }
        linked_refs = ((context.get("fragments") or {}).get(target_id) or {}).get(
            "element_ids"
        ) or []
        relevant_elements.update(
            {
                ref: elements[ref]
                for ref in linked_refs
                if ref in elements and ref not in relevant_elements
            }
        )
        scene_summaries = {
            scene_id: info_data
            for scene_id, info_data in (context.get("scene_summaries") or {}).items()
            if any(ref in info_data.get("description", "") for ref in relevant_elements)
        }
        audio = target_fragment.audio
        payload = {
            "finding_id": finding_id,
            "target_id": target_id,
            "expected_revision": expected_revision,
            "finding": {
                "code": finding.code,
                "severity": finding.severity.value,
                "message": finding.message,
                "target_refs": list(finding.target_refs),
                "source_refs": source_refs,
                "evidence": dict(finding.evidence),
                "expected": finding.expected,
            },
            "target": {
                "fragment_id": target_id,
                "duration": target_fragment.duration,
                "prompt": target_fragment.prompt,
                "negative_prompt": target_fragment.negative_prompt,
                "style": target_fragment.style,
                "main_character": target_fragment.main_character,
                "dialogue_cues": [
                    cue.model_dump(mode="json")
                    for cue in (audio.dialogue_cues if audio else [])
                ],
            },
            "source_context": {
                "elements": relevant_elements,
                "scene_summaries": scene_summaries,
                "character_anchors": context.get("character_anchors") or {},
                "style_constraints": context.get("style_constraints") or [],
            },
            "allowed_patch_fields": [
                "prompt",
                "negative_prompt",
                "dialogue_cues[].speaker_id/text/delivery",
                "audio.dialogue_cues[].speaker_id/text/delivery",
            ],
            "recent_failures": recent_failures,
            "prompt_version": REPAIR_PROMPT_VERSION,
        }
        constraints = (
            "\n输出必须严格符合以下结构（所有字段均为实际值）：\n"
            f'- finding_id = "{finding_id}"\n'
            f'- target_id = "{target_id}"\n'
            f"- expected_revision = {expected_revision}\n"
            "- patch 至少包含 prompt / negative_prompt / dialogue_cues 中的一项；\n"
            "- 如果需要补回源剧本具体动作或视觉细节，请直接写入源元素的原文关键短语，"
            "以通过确定性检查；\n"
            "- 只返回 JSON 对象，不要添加解释或 Markdown 代码块。"
        )
        base_user_prompt = (
            "请根据以下结构化 Finding 与目标片段上下文生成受约束 patch：\n"
            + json.dumps(payload, ensure_ascii=False, default=str)
            + constraints
        )
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": base_user_prompt},
        ]
        estimated_total = _estimate_tokens(_SYSTEM_PROMPT, base_user_prompt)
        last_error = "llm_patch_parse_failed"
        for attempt in range(2):
            try:
                from penshot.providers.client_factory import llm_chat_complete

                raw = llm_chat_complete(llm_client, messages, agent_name="repair")
            except Exception as exc:
                last_error = f"llm_call_failed:{type(exc).__name__}"
                if attempt == 0:
                    continue
                return None, last_error, estimated_total
            estimated_total += _estimate_tokens(str(raw))
            try:
                parsed = parse_json_response(raw) if isinstance(raw, str) else raw
                response = ConvertPromptPatchResponse.model_validate(parsed)
            except Exception as exc:
                last_error = "llm_patch_parse_failed"
                if attempt == 0:
                    messages = [
                        *messages,
                        {"role": "assistant", "content": str(raw)[:2000]},
                        {
                            "role": "user",
                            "content": (
                                "上一次输出未通过严格 JSON/schema 校验："
                                f"{type(exc).__name__}: {exc}。"
                                "请只返回符合规定字段的 JSON 对象。"
                            ),
                        },
                    ]
                    continue
                return None, last_error, estimated_total
            return response, None, estimated_total
        return None, last_error, estimated_total


__all__ = ["REPAIR_PROMPT_VERSION", "WorkflowRepairNodesMixin"]
