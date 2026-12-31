"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_output_fixer.py
@Description: 修复workflow最终输出中的片段序列问题
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/2/9
"""

import asyncio
import copy
import time
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from penshot.agents.storyboard_generator.video_splitter_models import FragmentSequence
from penshot.core.contracts import FilmPlan
from penshot.engine.community.workflow.workflow_film_plan import (
    PARSER_NAMESPACE,
    PROMPT_NAMESPACE,
    QUALITY_NAMESPACE,
    SEGMENTER_NAMESPACE,
    SPLITTER_NAMESPACE,
    fragment_sequence_from_film_plan,
    instructions_from_film_plan,
    parsed_script_from_film_plan,
    quality_report_from_film_plan,
    shot_sequence_from_film_plan,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.engine.ports.human import HumanApprovalRequired
from penshot.logger import debug, error, info, warning
from penshot.providers.llm_budget import LLMBudgetExceeded
from penshot.utils.log_utils import print_log_exception
from penshot.utils.obj_utils import convert_data_dict_safe, to_dict

_PLAN_VIEW_READERS = {
    "parsed_script": parsed_script_from_film_plan,
    "shot_sequence": shot_sequence_from_film_plan,
    "fragment_sequence": fragment_sequence_from_film_plan,
    "instructions": instructions_from_film_plan,
    "audit_report": quality_report_from_film_plan,
}


def is_workflow_completed(output_state: Any, execution: Any) -> bool:
    """判断工作流是否真正完成

    必须未中止、未失败，且已到达输出/结束状态。领域数据中残留片段或指令
    不代表流程成功结束（例如错误处理超限后直接 END）。
    """
    output = output_state or {}
    control = execution or {}
    if control.get("should_abort") or (control.get("recovery_flags") or {}).get(
        "should_abort", False
    ):
        return False
    if str(output.get("workflow_status") or "").lower() == "failed":
        return False
    current_stage = control.get("current_stage")
    current_node = control.get("current_node")
    stage_value = getattr(current_stage, "value", current_stage)
    node_value = getattr(current_node, "value", current_node)
    if node_value == "generate_output" or stage_value in (
        "END",
        "end",
        "completed",
    ):
        return True
    final_output = output.get("final_output")
    return (
        isinstance(final_output, dict)
        and bool(final_output)
        and "error" not in final_output
    )


def _film_plan_data(value: Any) -> dict[str, Any] | None:
    """读取 FilmPlan 标准字段，不要求旧统计场景提供完整契约。"""
    if isinstance(value, FilmPlan):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, Mapping):
        return dict(value)
    data = to_dict(value)
    return data or None


def _get_canonical_film_plan(state_dict: dict[str, Any]) -> Any:
    """优先读取嵌套 domain 中的规范聚合根，并兼容旧的扁平状态。"""
    domain = to_dict(state_dict.get("domain"))
    return domain.get("film_plan") or state_dict.get("film_plan")


def _get_canonical_view(state_dict: dict[str, Any], name: str) -> Any:
    """仅对完整 FilmPlan 使用现有适配器，避免用不完整字典伪造状态。"""
    value = _get_canonical_film_plan(state_dict)
    if value is None:
        return None
    try:
        plan = value if isinstance(value, FilmPlan) else FilmPlan.model_validate(value)
        return _PLAN_VIEW_READERS[name](plan)
    except (ValidationError, KeyError, TypeError, ValueError) as e:
        debug(f"读取 FilmPlan.{name} 兼容视图失败: {e}")
        return None


def _get_domain_value(state_dict: dict[str, Any], key: str) -> Any:
    """领域字段优先从 FilmPlan 还原，缺失时回退旧 checkpoint 字段。"""
    canonical = _get_canonical_view(state_dict, key)
    if canonical is not None:
        return canonical
    domain = to_dict(state_dict.get("domain"))
    value = domain.get(key)
    return state_dict.get(key) if value is None else value


def _canonical_split_stats(value: Any) -> dict[str, Any] | None:
    """从标准 Fragment 与 splitter 元数据计算镜头切分数，不改写聚合根。"""
    data = _film_plan_data(value)
    if data is None:
        return None
    fragments = data.get("fragments")
    if not isinstance(fragments, list):
        return None
    extensions = data.get("extensions") or {}
    splitter = extensions.get(SPLITTER_NAMESPACE) or {}
    details = splitter.get("fragment_details") or {}
    source_info = splitter.get("source_info") or {}

    split_shots = set()
    for fragment in fragments:
        if not isinstance(fragment, Mapping):
            continue
        fragment_id = fragment.get("fragment_id")
        metadata = (details.get(fragment_id) or {}).get("metadata") or {}
        source_shot_id = (
            fragment.get("source_shot_id")
            or fragment.get("shot_id")
            or metadata.get("original_shot")
        )
        if (
            fragment.get("total_segments", 1) > 1 or metadata.get("is_split")
        ) and source_shot_id:
            split_shots.add(source_shot_id)

    shot_count = source_info.get("shot_count") or len(data.get("shots") or [])
    actual_split = len(split_shots)
    return {
        "fragments_split": actual_split,
        "split_ratio": round(actual_split / shot_count, 2) if shot_count else 0,
    }


def fix_canonical_fragment_stats(value: Any) -> Any:
    """返回仅修正 splitter.stats 的 FilmPlan 副本，保持标准实体形态。"""
    if isinstance(value, FilmPlan):
        data = value.model_dump(mode="json", by_alias=True)
    elif isinstance(value, Mapping):
        data = copy.deepcopy(dict(value))
    else:
        return value

    split_stats = _canonical_split_stats(data)
    if split_stats is None:
        return value
    extensions = data.get("extensions") or {}
    splitter = extensions.get(SPLITTER_NAMESPACE) or {}
    stats = splitter.get("stats") or {}
    stats.update(split_stats)
    splitter["stats"] = stats
    extensions[SPLITTER_NAMESPACE] = splitter
    data["extensions"] = extensions
    if isinstance(value, FilmPlan):
        return FilmPlan.model_validate(data)
    return data


class WorkflowOutputFixer:
    """修复workflow输出中的片段序列问题"""

    def __init__(self, is_debug: bool = False):
        self.fix_history = []
        # 为True时，返回各个阶段完整的数据处理结果
        self.is_debug = is_debug

    async def enhanced_workflow_invoke(
        self,
        workflow,
        initial_state: WorkflowState,
        config: dict[str, Any] | None = None,
        resume: bool = False,
    ) -> dict[str, Any]:
        """
        增强的workflow调用，确保返回正确的分割片段

        Args:
            workflow: LangGraph workflow对象
            initial_state: 初始工作流状态
            config: 运行配置；未传入时按 script_id/task_id 生成稳定 thread_id
            resume: 为 True 时以 None 为输入，从最近检查点续跑

        Returns:
            修复后的最终结果
        """
        debug("开始增强的workflow调用（修复片段序列）")

        try:
            # 1. 执行原始 workflow
            task_id = initial_state.input.task_id
            debug(f"执行原始workflow，任务ID: {task_id}")

            if config is None:
                script_id = getattr(initial_state.input, "script_id", None)
                config = {"configurable": {"thread_id": f"{script_id}_{task_id}"}}

            # 同步 SqliteSaver 不支持 ainvoke，放到线程池执行，避免阻塞事件循环
            invoke_input = None if resume else initial_state
            final_state = await asyncio.to_thread(workflow.invoke, invoke_input, config)

            # 2. 分析并修复输出
            debug("分析workflow输出，寻找正确的片段序列...")
            fixed_output = self._analyze_and_fix_output(final_state, initial_state)

            # 3. 记录修复历史
            self._record_fix_history(initial_state.input.task_id, fixed_output)

            info(f"workflow输出修复完成，任务ID: {initial_state.input.task_id}")
            return fixed_output

        except HumanApprovalRequired:
            # 人工审批暂停属于控制流，不能被折算成失败结果
            raise
        except LLMBudgetExceeded:
            # 预算耗尽需要由任务层按 BUDGET_EXCEEDED 终结，不折算为普通失败
            raise
        except Exception as e:
            error(f"增强workflow调用失败: {e!s}")
            print_log_exception()

            # 返回错误结果
            return {
                "success": False,
                "error": str(e),
                "data": None,
                "task_id": getattr(initial_state, "task_id", "unknown"),
                "workflow_status": "exception",
            }

    def parse_result_to_dict(self, result: dict[str, Any]) -> dict[str, Any] | None:
        """尝试将数据转换为字典"""
        try:
            data = result.get("data", {})
            if data:
                result["data"] = convert_data_dict_safe(data)

        except Exception as e:
            error(f"转换数据为字典时出错: {e!s}")

        return result

    def _analyze_and_fix_output(
        self, final_state: Any, initial_state: WorkflowState
    ) -> dict[str, Any]:
        """
        分析并修复workflow输出

        关键逻辑：
        1. 查找正确的fragment_sequence（来自fragment_for_ai_node）
        2. 替换最终输出中的错误片段数据
        3. 保持其他数据完整性
        """
        try:
            # 转换为字典以便处理
            if isinstance(final_state, dict):
                state_dict = final_state
            elif hasattr(final_state, "model_dump"):
                state_dict = final_state.model_dump()
            elif hasattr(final_state, "dict"):
                state_dict = final_state.dict()
            elif hasattr(final_state, "__dict__"):
                state_dict = final_state.__dict__
            else:
                error(f"无法识别的final_state类型: {type(final_state)}")
                return self._build_fallback_result(initial_state)

            debug(f"分析状态字典，键: {list(state_dict.keys())}")

            # 查找正确的fragment_sequence
            correct_fragment_sequence = self._find_correct_fragment_sequence(state_dict)

            if not correct_fragment_sequence:
                warning("未找到正确的fragment_sequence，尝试深度搜索...")
                correct_fragment_sequence = self._deep_search_fragment_sequence(
                    state_dict
                )

            if correct_fragment_sequence:
                debug(
                    f"找到正确的片段序列: {len(correct_fragment_sequence.fragments)}个片段"
                )

                # 修复最终输出
                fixed_result = self._fix_final_result(
                    state_dict, correct_fragment_sequence, initial_state
                )
                return fixed_result
            else:
                warning("未找到任何正确的片段序列，使用原始输出")
                return self._convert_state_to_result(state_dict, initial_state)

        except Exception as e:
            error(f"分析修复输出时出错: {e!s}")
            return self._build_fallback_result(initial_state)

    def _find_correct_fragment_sequence(
        self, state_dict: dict[str, Any]
    ) -> FragmentSequence | None:
        """
        查找正确的fragment_sequence

        关键：查找来自fragment_for_ai_node的片段数据
        """
        try:
            # 规范状态只持久化 FilmPlan，优先通过现有适配器还原切片视图
            canonical = _get_canonical_view(state_dict, "fragment_sequence")
            if canonical is not None:
                debug(
                    f"从 FilmPlan 找到有效片段序列，片段数: {len(canonical.fragments)}"
                )
                return canonical

            # 尝试从多个可能的键中查找
            search_keys = [
                # 直接键名
                "fragment_sequence",
                "video_splitter_output",
                "splitter_output",
                "fragments_output",
                # 节点输出键名（可能带前缀）
                "fragment_for_ai_node_output",
                "fragment_for_ai_result",
                "split_video_result",
                # 中间状态键名
                "current_fragments",
                "generated_fragments",
                "ai_fragments",
            ]

            for key in search_keys:
                if key in state_dict:
                    candidate = state_dict[key]
                    debug(f"检查键 '{key}': {type(candidate)}")

                    if self._is_valid_fragment_sequence(candidate):
                        fragment_sequence = self._convert_to_fragment_sequence(
                            candidate
                        )
                        if fragment_sequence:
                            debug(f"从键 '{key}' 找到有效的片段序列")
                            return fragment_sequence

            # 检查新状态结构中的domain子状态（处理对象或字典）
            if "domain" in state_dict:
                domain = to_dict(state_dict["domain"])
                debug(f"domain内容键: {list(domain.keys())}")

                # 特别检查fragment_sequence字段
                if "fragment_sequence" in domain:
                    candidate = domain["fragment_sequence"]
                    debug(f"找到domain.fragment_sequence，类型: {type(candidate)}")

                    if candidate is not None:
                        # 检查是否是FragmentSequence对象
                        if isinstance(candidate, FragmentSequence):
                            debug(
                                f"domain.fragment_sequence是FragmentSequence对象，片段数: {len(candidate.fragments)}"
                            )
                            return candidate
                        # 检查是否是字典
                        elif isinstance(candidate, dict):
                            debug(
                                f"domain.fragment_sequence是字典，键: {list(candidate.keys())}"
                            )
                            if "fragments" in candidate:
                                fragments = candidate["fragments"]
                                debug(
                                    f"fragments列表长度: {len(fragments) if isinstance(fragments, list) else '不是列表'}"
                                )
                                if self._is_valid_fragment_sequence(candidate):
                                    fragment_sequence = (
                                        self._convert_to_fragment_sequence(candidate)
                                    )
                                    if fragment_sequence:
                                        return fragment_sequence

                # 继续检查其他键
                for key in search_keys:
                    if key in domain and key != "fragment_sequence":
                        candidate = domain[key]
                        debug(f"检查domain.{key}: {type(candidate)}")
                        if self._is_valid_fragment_sequence(candidate):
                            fragment_sequence = self._convert_to_fragment_sequence(
                                candidate
                            )
                            if fragment_sequence:
                                debug(f"从domain.{key}找到有效的片段序列")
                                return fragment_sequence

            # 检查workflow状态中的其他数据
            if "intermediate_results" in state_dict:
                intermediate = state_dict["intermediate_results"]
                if isinstance(intermediate, dict):
                    for key, value in intermediate.items():
                        if "fragment" in key.lower() or "split" in key.lower():
                            if self._is_valid_fragment_sequence(value):
                                fragment_sequence = self._convert_to_fragment_sequence(
                                    value
                                )
                                if fragment_sequence:
                                    info(f"从intermediate_results的'{key}'找到片段序列")
                                    return fragment_sequence

            return None

        except Exception as e:
            error(f"查找片段序列时出错: {e!s}")
            return None

    def _deep_search_fragment_sequence(
        self, state_dict: dict[str, Any]
    ) -> FragmentSequence | None:
        """深度搜索片段序列数据"""
        try:
            visited = set()

            def deep_search(obj, path=""):
                obj_id = id(obj)
                if obj_id in visited:
                    return None
                visited.add(obj_id)

                if isinstance(obj, dict):
                    # 检查当前字典
                    for key, value in obj.items():
                        if "fragment" in key.lower() or "split" in key.lower():
                            if self._is_valid_fragment_sequence(value):
                                fragment_sequence = self._convert_to_fragment_sequence(
                                    value
                                )
                                if fragment_sequence:
                                    debug(f"深度搜索在路径 '{path}.{key}' 找到片段序列")
                                    return fragment_sequence

                    # 递归搜索子字典
                    for key, value in obj.items():
                        result = deep_search(value, f"{path}.{key}")
                        if result:
                            return result

                elif isinstance(obj, list):
                    # 搜索列表中的字典
                    for i, item in enumerate(obj):
                        result = deep_search(item, f"{path}[{i}]")
                        if result:
                            return result

                return None

            return deep_search(state_dict)

        except Exception as e:
            error(f"深度搜索时出错: {e!s}")
            return None

    def _is_valid_fragment_sequence(self, candidate: Any) -> bool:
        """检查是否是有效的FragmentSequence"""
        try:
            # 如果是FragmentSequence对象
            if isinstance(candidate, FragmentSequence):
                return True

            # 如果是字典格式
            if isinstance(candidate, dict):
                # 检查是否有fragments字段
                if "fragments" in candidate:
                    fragments = candidate["fragments"]
                    if isinstance(fragments, list) and len(fragments) > 0:
                        # 检查片段结构（放宽验证）
                        first_fragment = fragments[0]
                        if isinstance(first_fragment, dict):
                            # 检查必要字段
                            required_fields = ["id", "shot_id", "duration"]
                            return all(
                                field in first_fragment for field in required_fields
                            )

            return False

        except Exception as e:
            debug(f"检查有效性时出错: {e!s}")
            return False

    def _convert_to_fragment_sequence(self, candidate: Any) -> FragmentSequence | None:
        """转换为FragmentSequence对象"""
        try:
            if isinstance(candidate, FragmentSequence):
                return candidate

            if isinstance(candidate, dict):
                # 从字典创建FragmentSequence
                fragments = candidate.get("fragments", [])
                metadata = candidate.get("metadata", {})
                source_info = candidate.get("source_info", {})
                stats = candidate.get("stats", {})

                # 确保metadata中有正确的信息
                if "total_fragments" not in metadata:
                    metadata["total_fragments"] = len(fragments)
                if "generated_at" not in metadata:
                    metadata["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                if "cutter_type" not in metadata:
                    metadata["cutter_type"] = "LLMVideoSplitter_Fixed"

                return FragmentSequence(
                    fragments=fragments,
                    metadata=metadata,
                    source_info=source_info,
                    stats=stats,
                )

            return None

        except Exception as e:
            error(f"转换FragmentSequence时出错: {e!s}")
            return None

    def _fix_final_result(
        self,
        state_dict: dict[str, Any],
        correct_fragment_sequence: FragmentSequence,
        initial_state: WorkflowState,
    ) -> dict[str, Any]:
        """修复最终结果"""
        try:
            # 状态为嵌套结构（input/domain/execution/errors/output），统一取子状态
            state_dict = to_dict(state_dict)
            output_state = to_dict(state_dict.get("output"))
            execution = to_dict(state_dict.get("execution"))
            errors = to_dict(state_dict.get("errors"))

            # 流程未真正完成（中止、失败或未到达输出节点）时不能因为领域里
            # 残留片段与指令就宣称成功，必须如实返回失败结果。
            if not is_workflow_completed(output_state, execution):
                error_messages = list(errors.get("error_messages") or [])
                current_node = execution.get("current_node")
                node_value = getattr(current_node, "value", current_node)
                reason = (
                    error_messages[-1]
                    if error_messages
                    else f"工作流未正常完成（当前节点: {node_value or 'unknown'}）"
                )
                warning(f"工作流未正常完成，不标记成功: {reason}")
                return {
                    "success": False,
                    "error": reason,
                    "data": None,
                    "errors": error_messages,
                    "processing_stats": self._build_processing_stats(state_dict, None),
                    "task_id": initial_state.input.task_id,
                    "workflow_status": "failed",
                    "workflow_started_at": execution.get("workflow_start_time"),
                }

            # 保留最终输出中的兼容字段，避免重建 envelope 时丢失下游数据
            inner_data = dict(output_state.get("final_output") or {})

            # FilmPlan 是规范领域数据，修复兼容 DTO 时不得将其替换或丢弃
            film_plan = _get_canonical_film_plan(state_dict)
            if film_plan is not None:
                inner_data["film_plan"] = film_plan

            # instructions 及各阶段数据始终保留：
            # 修复器不能因为 is_debug=False 就丢失最终输出的核心业务数据
            instructions = _get_domain_value(state_dict, "instructions")
            if instructions is not None:
                inner_data["instructions"] = instructions

            # 1. 添加修复后的fragment_sequence
            inner_data["fragment_sequence"] = self._prepare_fragment_sequence_data(
                correct_fragment_sequence
            )

            # 2. 添加其他必要的数据
            self._add_other_data(state_dict, inner_data, correct_fragment_sequence)

            # 3. 添加处理统计（详细统计仅调试模式输出）
            if self.is_debug:
                inner_data["processing_stats"] = self._build_processing_stats(
                    state_dict, correct_fragment_sequence
                )

            # 4. 只有拿到非空 instructions 才认为修复成功，避免返回空 data 却宣称成功
            final_instructions = inner_data.get("instructions")
            if isinstance(final_instructions, dict):
                instruction_fragments = final_instructions.get("fragments")
            else:
                instruction_fragments = getattr(final_instructions, "fragments", None)
            success = isinstance(instruction_fragments, list) and bool(
                instruction_fragments
            )

            # 5. 构建结果
            result = {
                "success": success,
                "data": inner_data,
                "errors": errors.get("error_messages", []),
                "task_id": initial_state.input.task_id,
                "workflow_status": "completed" if success else "failed",
                "workflow_started_at": execution.get("workflow_start_time"),
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "processing_time_ms": int(time.time() * 1000),  # 简化处理
            }

            debug(f"修复完成，最终数据结构: {list(inner_data.keys())}")

            return result

        except Exception as e:
            error(f"修复最终结果时出错: {e!s}")
            return self._build_fallback_result(initial_state)

    def _prepare_fragment_sequence_data(
        self, fragment_sequence: FragmentSequence
    ) -> dict[str, Any]:
        """准备片段序列数据"""
        try:
            # 转换为字典
            if hasattr(fragment_sequence, "dict"):
                fs_dict = fragment_sequence.model_dump()
            elif hasattr(fragment_sequence, "__dict__"):
                fs_dict = fragment_sequence.__dict__
            else:
                fs_dict = fragment_sequence.to_dict()

            # 确保metadata中有修复标记
            metadata = fs_dict.get("metadata", {})
            metadata["fixed_by_output_fixer"] = True
            metadata["fix_timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
            metadata["fix_version"] = "1.0"
            fs_dict["metadata"] = metadata

            # 验证片段数量
            fragments = fs_dict.get("fragments", [])
            if "stats" not in fs_dict:
                fs_dict["stats"] = {}

            fs_dict["stats"]["fragment_count"] = len(fragments)
            fs_dict["stats"]["total_duration"] = sum(
                f.get("duration", 0) for f in fragments
            )

            if len(fragments) > 0:
                fs_dict["stats"]["avg_duration"] = fs_dict["stats"][
                    "total_duration"
                ] / len(fragments)
            else:
                fs_dict["stats"]["avg_duration"] = 0

            return fs_dict

        except Exception as e:
            error(f"准备片段序列数据时出错: {e!s}")
            return {}

    def _add_other_data(
        self,
        state_dict: dict[str, Any],
        inner_data: dict[str, Any],
        fragment_sequence: FragmentSequence,
    ):
        """添加其他数据（优先从 domain 子状态读取，兼容旧的扁平结构）"""
        try:
            state_dict = to_dict(state_dict)
            domain = to_dict(state_dict.get("domain"))

            def _pick(key: str):
                """取字段：新状态结构在 domain 下，旧结构在顶层"""
                value = domain.get(key)
                return state_dict.get(key) if value is None else value

            # 添加shot_sequence（优先从 FilmPlan 还原）
            shot_sequence = _get_domain_value(state_dict, "shot_sequence")
            if shot_sequence is not None:
                inner_data["shot_sequence"] = shot_sequence

            # 添加script_analysis
            parsed_script = _get_domain_value(state_dict, "parsed_script")
            if parsed_script is not None:
                inner_data["script_analysis"] = parsed_script

            # 添加audit_report（如果存在）
            audit_report = _get_domain_value(state_dict, "audit_report")
            if audit_report is not None:
                inner_data["audit_report"] = audit_report

            # 添加continuity_issues（如果存在）
            continuity_issues = _pick("continuity_issues")
            if continuity_issues is not None:
                inner_data["continuity_issues"] = continuity_issues

            # 添加一致性契约（一等公民，供下游消费）
            contract = _pick("contract")
            if contract is not None:
                inner_data["consistency_contract"] = (
                    contract.to_dict() if hasattr(contract, "to_dict") else contract
                )

        except Exception as e:
            error(f"添加其他数据时出错: {e!s}")

    def _build_processing_stats(
        self, state_dict: dict[str, Any], fragment_sequence: Any | None = None
    ) -> dict[str, Any]:
        """构建处理统计（从 domain/execution/errors 子状态读取）"""
        try:
            state_dict = to_dict(state_dict)
            domain = to_dict(state_dict.get("domain"))
            execution = to_dict(state_dict.get("execution"))
            errors = to_dict(state_dict.get("errors"))

            completed_stages = self._get_completed_stages(state_dict)
            current_node = execution.get("current_node")
            current_stage = execution.get("current_stage")

            stats = {
                "completed_stages": completed_stages,
                "stage_count": len(completed_stages),
                "has_final_output": True,
                "current_node": getattr(current_node, "value", current_node)
                or "generate_output",
                "current_stage": getattr(current_stage, "value", current_stage)
                or "completed",
                "global_loops": execution.get("global_current_loops", 0),
                "global_max_loops": execution.get("global_max_loops", 0),
                "error_count": len(errors.get("error_messages") or []),
            }

            # 添加审计信息：规范质量报告优先，旧审计 DTO 作为回退
            plan_data = _film_plan_data(_get_canonical_film_plan(state_dict))
            quality_report = (plan_data or {}).get("quality_report") or {}
            quality_details = (plan_data or {}).get("extensions", {}).get(
                QUALITY_NAMESPACE
            ) or {}
            quality_stats = quality_details.get("stats") or {}
            audit_report = domain.get("audit_report")
            if audit_report is None:
                audit_report = state_dict.get("audit_report")
            has_canonical_audit = bool(
                quality_details
                or quality_report.get("findings")
                or domain.get("audit_executed")
            )
            if has_canonical_audit:
                audit_status = quality_details.get("status") or quality_report.get(
                    "verdict", "passed"
                )
                stats["audit"] = {
                    "score": quality_report.get("overall_score", 100),
                    "status": getattr(audit_status, "value", audit_status),
                    "passed_checks": quality_stats.get("passed_checks", 0),
                    "total_checks": quality_stats.get("total_checks", 0),
                }
            elif isinstance(audit_report, dict):
                stats["audit"] = {
                    "score": audit_report.get("score", 100),
                    "status": audit_report.get("status", "passed"),
                    "passed_checks": audit_report.get("passed_checks", 0),
                    "total_checks": audit_report.get("total_checks", 0),
                }

            # 规范片段统计直接读取标准字段与 splitter 元数据，不转换聚合根
            if plan_data is not None and isinstance(plan_data.get("fragments"), list):
                fragments = plan_data["fragments"]
                splitter = (plan_data.get("extensions") or {}).get(
                    SPLITTER_NAMESPACE
                ) or {}
                avg_duration = (splitter.get("stats") or {}).get("avg_duration", 0)
            else:
                fs = to_dict(fragment_sequence) if fragment_sequence is not None else {}
                fragments = fs.get("fragments") or []
                avg_duration = (fs.get("stats") or {}).get("avg_duration", 0)
            stats["fragment_stats"] = {
                "total_fragments": len(fragments),
                "avg_duration": avg_duration,
                "fixed_by_output_fixer": True,
            }

            return stats

        except Exception as e:
            error(f"构建处理统计时出错: {e!s}")
            return {}

    def _get_completed_stages(self, state_dict: dict[str, Any]) -> list[str]:
        """获取完成的阶段（从新状态结构的 domain 子状态读取）"""
        stages = []

        # 兼容字典/对象输入，统一取 domain 子状态
        state_dict = to_dict(state_dict)
        domain = to_dict(state_dict.get("domain"))
        plan_data = _film_plan_data(_get_canonical_film_plan(state_dict))

        if plan_data is not None:
            extensions = plan_data.get("extensions") or {}
            if extensions.get(PARSER_NAMESPACE) or plan_data.get("scenes"):
                stages.append("PARSER")
            if extensions.get(SEGMENTER_NAMESPACE) or plan_data.get("shots"):
                stages.append("SEGMENTER")
            if extensions.get(SPLITTER_NAMESPACE) or plan_data.get("fragments"):
                stages.append("SPLITTER")
            if extensions.get(PROMPT_NAMESPACE) or plan_data.get("prompts"):
                stages.append("CONVERTER")
            if extensions.get(QUALITY_NAMESPACE):
                stages.append("AUDITOR")
            continuity = plan_data.get("continuity") or {}
            if continuity.get("issues") or domain.get("continuity_passed"):
                stages.append("CONTINUITY")
        else:
            if domain.get("parsed_script"):
                stages.append("PARSER")
            if domain.get("shot_sequence"):
                stages.append("SEGMENTER")
            if domain.get("fragment_sequence"):
                stages.append("SPLITTER")
            if domain.get("instructions"):
                stages.append("CONVERTER")
            if domain.get("audit_report"):
                stages.append("AUDITOR")
            if domain.get("continuity_issues") is not None:
                stages.append("CONTINUITY")

        return stages

    def _convert_state_to_result(
        self, state_dict: dict[str, Any], initial_state: WorkflowState
    ) -> dict[str, Any]:
        """将状态字典转换为结果格式"""
        try:
            success = False

            # 从新状态结构中提取信息（处理嵌套对象）
            output = to_dict(state_dict.get("output"))
            execution = to_dict(state_dict.get("execution"))
            errors = to_dict(state_dict.get("errors"))
            input_data = to_dict(state_dict.get("input"))

            # 提取最终输出，并确保规范聚合根与指令不会在兼容回退中丢失
            workflow_completed = is_workflow_completed(output, execution)
            data = output.get("final_output")
            film_plan = _get_canonical_film_plan(state_dict)
            instructions = _get_domain_value(state_dict, "instructions")
            if isinstance(data, dict):
                data = dict(data)
                if film_plan is not None:
                    data["film_plan"] = film_plan
                if instructions is not None:
                    data["instructions"] = instructions
            if not workflow_completed:
                data = None

            if data is not None and workflow_completed:
                success = True
            elif workflow_completed:
                # 检查是否到达结束状态
                current_stage = execution.get("current_stage")
                current_node = execution.get("current_node")

                # 兼容枚举/字符串：AgentStage.END 的值为 "completed"
                stage_value = getattr(current_stage, "value", current_stage)
                node_value = getattr(current_node, "value", current_node)

                if (
                    stage_value in ("END", "end", "completed")
                    or node_value == "generate_output"
                ):
                    success = True
                    data = {
                        "task_id": input_data.get(
                            "task_id", initial_state.input.task_id
                        ),
                        "instructions": instructions,
                        "fragment_sequence": _get_domain_value(
                            state_dict, "fragment_sequence"
                        ),
                        "audit_report": _get_domain_value(state_dict, "audit_report"),
                        "status": "completed",
                    }
                    if film_plan is not None:
                        data["film_plan"] = film_plan

            # 构建结果：processing_stats 统一为 dict 结构（与 _build_processing_stats 一致）
            fragment_sequence = None
            if isinstance(data, dict):
                fragment_sequence = data.get("fragment_sequence")
            if fragment_sequence is None:
                fragment_sequence = _get_domain_value(state_dict, "fragment_sequence")

            result = {
                "success": success,
                "data": data,
                "errors": errors.get("error_messages", []),
                "processing_stats": self._build_processing_stats(
                    state_dict, fragment_sequence
                ),
                "task_id": initial_state.input.task_id,
                "workflow_status": "completed" if success else "failed",
                "workflow_started_at": execution.get("workflow_start_time"),
            }

            return result

        except Exception as e:
            error(f"转换状态到结果时出错: {e!s}")
            return self._build_fallback_result(initial_state)

    def _build_fallback_result(self, initial_state: WorkflowState) -> dict[str, Any]:
        """构建回退结果"""
        input_state = getattr(initial_state, "input", None)
        return {
            "success": False,
            "error": "无法修复workflow输出",
            "data": None,
            "task_id": getattr(input_state, "task_id", "unknown"),
            "workflow_status": "failed",
        }

    def _record_fix_history(self, task_id: str, result: dict[str, Any]):
        """记录修复历史"""
        fix_record = {
            "task_id": task_id,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "success": result.get("success", False),
            "fragment_count": 0,
        }

        # 统计片段数量
        try:
            data = result.get("data", {}).get("data", {})
            fragment_sequence = data.get("fragment_sequence", {})
            fragments = fragment_sequence.get("fragments", [])
            fix_record["fragment_count"] = len(fragments)
        except Exception:
            pass

        self.fix_history.append(fix_record)

        # 保持历史记录长度
        if len(self.fix_history) > 100:
            self.fix_history = self.fix_history[-100:]
