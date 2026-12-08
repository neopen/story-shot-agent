"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_orchestrator.py
@Description: 工作流编排器 - 负责流程结构定义和节点调度
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/4/29
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langgraph.graph import END, StateGraph

from penshot.engine.community.workflow.workflow_film_plan import SPLITTER_NAMESPACE
from penshot.engine.community.workflow.workflow_models import (
    PipelineNode,
    PipelineState,
)
from penshot.engine.community.workflow.workflow_output_fixer import (
    _film_plan_data,
    _get_canonical_film_plan,
    fix_canonical_fragment_stats,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import debug, error, info, warning
from penshot.utils.obj_utils import to_dict


class WorkflowOrchestrator:
    """工作流编排器 - 负责流程结构定义和节点调度"""

    def __init__(self):
        """初始化工作流编排器"""
        self.graph: StateGraph | None = None
        # 编译缓存
        self._compiled_graph: Any | None = None
        self.nodes: dict[str, Callable] = {}
        self.edges: list[tuple] = []
        self.conditional_edges: list[tuple] = []
        self.decision_mapping: dict[PipelineState, str] = {}

    def set_decision_mapping(self, mapping: dict[PipelineState, str]) -> None:
        """
        设置决策状态到节点的映射

        Args:
            mapping: 决策状态到节点名称的映射
        """
        self.decision_mapping = mapping

    def add_node(self, name: str, node: Callable) -> None:
        """
        添加节点

        Args:
            name: 节点名称
            node: 节点执行函数
        """
        self.nodes[name] = node
        debug(f"注册节点: {name}")

    def add_edge(self, source: str, target: str) -> None:
        """
        添加边（无条件跳转）

        Args:
            source: 源节点名称
            target: 目标节点名称
        """
        self.edges.append((source, target))
        debug(f"添加边: {source} -> {target}")

    def add_conditional_edge(
        self, source: str, condition: Callable, mapping: dict[Any, str]
    ) -> None:
        """
        添加条件边

        Args:
            source: 源节点名称
            condition: 条件判断函数
            mapping: 条件结果到目标节点的映射
        """
        self.conditional_edges.append((source, condition, mapping))
        debug(f"添加条件边: {source} -> [条件判断] -> {list(mapping.values())}")

    def build(self, state_schema: type = WorkflowState) -> None:
        """
        构建工作流图

        Args:
            state_schema: 状态类型定义
        """
        self.graph = StateGraph(state_schema)

        # 添加所有节点
        for name, node_func in self.nodes.items():
            self.graph.add_node(name, node_func)

        # 添加无条件边
        for source, target in self.edges:
            self.graph.add_edge(source, target)

        # 添加条件边
        for source, condition, mapping in self.conditional_edges:
            self.graph.add_conditional_edges(source, condition, mapping)

        # 设置入口点：默认使用 PARSE_SCRIPT 作为起始节点
        if PipelineNode.PARSE_SCRIPT.value in self.nodes:
            self.graph.set_entry_point(PipelineNode.PARSE_SCRIPT.value)
            debug(f"设置入口点: {PipelineNode.PARSE_SCRIPT.value}")
        elif self.nodes:
            # 如果没有 PARSE_SCRIPT 节点，使用第一个添加的节点作为入口点
            first_node = next(iter(self.nodes.keys()))
            self.graph.set_entry_point(first_node)
            debug(f"设置入口点: {first_node} (默认第一个节点)")
        else:
            warning("没有找到任何节点，无法设置入口点")

        self._compiled_graph = self.graph.compile()
        info(
            f"工作流图构建完成，节点数: {len(self.nodes)}，边数: {len(self.edges) + len(self.conditional_edges)}"
        )

    def run(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """
        同步运行工作流

        Args:
            input_data: 输入数据

        Returns:
            输出结果
        """
        if self._compiled_graph is None:
            raise RuntimeError("工作流图尚未构建，请先调用 build() 方法")

        try:
            result = self._compiled_graph.invoke(input_data)
            # 提取统计信息（仅字典结果支持原地修复）
            if isinstance(result, dict):
                self._extract_and_fix_stats(result)

            status = (
                result.get("status", "unknown")
                if isinstance(result, dict)
                else getattr(result, "status", "unknown")
            )
            info(f"工作流执行完成，状态: {status}")
            return result
        except Exception as e:
            error(f"工作流执行失败: {e}")
            raise

    def _extract_and_fix_stats(self, state: dict[str, Any]):
        """提取并修复统计信息（从嵌套的 domain 子状态读取，兼容旧的扁平结构）"""
        try:
            state_dict = to_dict(state)
            domain_source = state_dict.get("domain")
            domain = to_dict(domain_source)
            film_plan = _get_canonical_film_plan(state_dict)
            if film_plan is not None:
                fixed_plan = fix_canonical_fragment_stats(film_plan)
                if isinstance(domain_source, dict) and "film_plan" in domain_source:
                    domain_source["film_plan"] = fixed_plan
                elif hasattr(domain_source, "film_plan"):
                    domain_source.film_plan = fixed_plan
                elif "film_plan" in state_dict:
                    state_dict["film_plan"] = fixed_plan

                # 同步已存在的兼容输出，不向规范 domain 注入旧 DTO 字段
                output_source = state_dict.get("output")
                output = to_dict(output_source)
                final_output = output.get("final_output")
                if isinstance(final_output, dict):
                    if "film_plan" in final_output:
                        final_output["film_plan"] = fixed_plan
                    fragment_sequence = final_output.get("fragment_sequence")
                    plan_data = _film_plan_data(fixed_plan) or {}
                    splitter = (plan_data.get("extensions") or {}).get(
                        SPLITTER_NAMESPACE
                    ) or {}
                    corrected_stats = {
                        key: splitter["stats"][key]
                        for key in ("fragments_split", "split_ratio")
                        if key in (splitter.get("stats") or {})
                    }
                    if isinstance(fragment_sequence, dict):
                        fragment_sequence.setdefault("stats", {}).update(
                            corrected_stats
                        )
                    elif hasattr(fragment_sequence, "stats"):
                        fragment_sequence.stats.update(corrected_stats)
                if hasattr(output_source, "final_output"):
                    output_source.final_output = final_output
                return

            fragment_sequence = domain.get("fragment_sequence") or state_dict.get(
                "fragment_sequence"
            )

            if fragment_sequence and isinstance(fragment_sequence, dict):
                shot_count = fragment_sequence.get("source_info", {}).get(
                    "shot_count", 0
                )
                fragments = fragment_sequence.get("fragments", [])
                stats = fragment_sequence.get("stats", {})

                # 计算实际分割数（兼容字典与对象两种片段形态）
                split_shots = set()
                for f in fragments:
                    metadata = (
                        f.get("metadata")
                        if isinstance(f, dict)
                        else getattr(f, "metadata", None)
                    )
                    if isinstance(metadata, dict) and metadata.get("is_split", False):
                        original_shot = metadata.get("original_shot")
                        if original_shot:
                            split_shots.add(original_shot)

                actual_split = len(split_shots)

                # 修复错误的统计
                if actual_split > 0 and stats.get("fragments_split", 0) != actual_split:
                    stats["fragments_split"] = actual_split
                    stats["split_ratio"] = (
                        round(actual_split / shot_count, 2) if shot_count > 0 else 0
                    )
                    fragment_sequence["stats"] = stats
                    debug(
                        f"修复统计: fragments_split={actual_split}, split_ratio={stats['split_ratio']}"
                    )

        except Exception as e:
            debug(f"提取统计信息时出错: {e}")

    async def arun(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """
        异步运行工作流

        Args:
            input_data: 输入数据

        Returns:
            输出结果
        """
        if self._compiled_graph is None:
            raise RuntimeError("工作流图尚未构建，请先调用 build() 方法")

        try:
            result = await self._compiled_graph.ainvoke(input_data)
            if isinstance(result, dict):
                self._extract_and_fix_stats(result)

            status = (
                result.get("status", "unknown")
                if isinstance(result, dict)
                else getattr(result, "status", "unknown")
            )
            info(f"异步工作流执行完成，状态: {status}")
            return result
        except Exception as e:
            error(f"异步工作流执行失败: {e}")
            raise

    def get_node(self, name: str) -> Callable | None:
        """
        获取节点函数

        Args:
            name: 节点名称

        Returns:
            节点函数，如果不存在返回 None
        """
        return self.nodes.get(name)

    def has_node(self, name: str) -> bool:
        """
        检查节点是否存在

        Args:
            name: 节点名称

        Returns:
            是否存在
        """
        return name in self.nodes

    def remove_node(self, name: str) -> bool:
        """
        移除节点

        Args:
            name: 节点名称

        Returns:
            是否移除成功
        """
        if name in self.nodes:
            del self.nodes[name]
            # 移除相关的边
            self.edges = [(s, t) for s, t in self.edges if s != name and t != name]
            self.conditional_edges = [
                (s, c, m) for s, c, m in self.conditional_edges if s != name
            ]
            info(f"移除节点: {name}")
            return True
        return False

    def clear(self) -> None:
        """清空所有节点和边"""
        self.nodes.clear()
        self.edges.clear()
        self.conditional_edges.clear()
        self.graph = None
        info("工作流编排器已清空")

    def get_graph_info(self) -> dict[str, Any]:
        """
        获取工作流图信息

        Returns:
            图信息字典
        """
        return {
            "nodes": list(self.nodes.keys()),
            "edges": self.edges,
            "conditional_edges_count": len(self.conditional_edges),
            "is_built": self.graph is not None,
        }

    @staticmethod
    def create_default_decision_mapping() -> dict[PipelineState, str]:
        """
        创建默认的决策状态到节点的映射

        Returns:
            映射字典
        """
        return {
            PipelineState.SUCCESS: PipelineNode.SEGMENT_SHOT.value,
            PipelineState.VALID: PipelineNode.SEGMENT_SHOT.value,
            PipelineState.NEEDS_RETRY: PipelineNode.PARSE_SCRIPT.value,
            PipelineState.NEEDS_REPAIR: PipelineNode.CONVERT_PROMPT.value,
            PipelineState.NEEDS_HUMAN: PipelineNode.HUMAN_INTERVENTION.value,
            PipelineState.FAILED: END,
            PipelineState.ABORT: END,
        }

    def validate(self) -> bool:
        """
        验证工作流图的完整性

        Returns:
            是否有效
        """
        if not self.nodes:
            warning("工作流图验证失败: 没有注册任何节点")
            return False

        # 检查是否有起始节点
        if PipelineNode.PARSE_SCRIPT.value not in self.nodes:
            warning(f"工作流图验证失败: 缺少起始节点 {PipelineNode.PARSE_SCRIPT.value}")
            return False

        # 检查是否有结束节点（通过 END 标记）
        has_end = False
        for source, target in self.edges:
            if target == END:
                has_end = True
                break
        for source, _, mapping in self.conditional_edges:
            if END in mapping.values():
                has_end = True
                break

        if not has_end:
            warning("工作流图验证失败: 没有指向 END 的边")
            return False

        debug("工作流图验证通过")
        return True
