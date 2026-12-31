"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_output.py
@Description: 工作流输出封装 - 异步保存各类报告，不阻塞主流程
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/30
"""

import asyncio
import threading
from datetime import datetime
from typing import Any

from penshot.agents.common.tools.result_storage_tool import ResultStorage
from penshot.agents.quality_validator.continuity.continuity_report import (
    build_continuity_report,
    build_repair_history,
)
from penshot.engine.community.retrieval.memory.memory_manager import MemoryManager
from penshot.engine.community.retrieval.memory.memory_models import MemoryLevel
from penshot.engine.community.workflow.workflow_film_plan import QUALITY_NAMESPACE
from penshot.engine.community.workflow.workflow_models import PipelineNode
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import debug, error, info, warning


class WorkflowOutputWriter:
    """
    工作流输出写入器 - 异步保存各类报告，不阻塞主流程

    设计原则：
    1. 所有保存操作异步执行
    2. 不阻塞主工作流
    3. 异常不影响主流程
    """

    def __init__(self, storage: ResultStorage, memory: MemoryManager):
        """
        初始化输出写入器

        Args:
            storage: 结果存储工具
            memory: 记忆管理器
        """
        self.storage = storage
        self.memory = memory
        self._background_loop: asyncio.AbstractEventLoop | None = None
        self._background_thread: threading.Thread | None = None
        self._loop_ready = threading.Event()  # 使用事件通知循环就绪
        self._start_background_loop()

    def _start_background_loop(self):
        """启动后台事件循环"""

        def run_loop():
            # 创建新的事件循环
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._background_loop = loop
            self._loop_ready.set()  # 通知循环已就绪

            try:
                loop.run_forever()
            except Exception as e:
                error(f"后台事件循环异常退出: {e}")
            finally:
                loop.close()
                self._background_loop = None

        # 启动后台线程
        self._background_thread = threading.Thread(target=run_loop, daemon=True)
        self._background_thread.start()

        # 等待循环启动完成（最多等待5秒）
        timeout = 5
        if not self._loop_ready.wait(timeout):
            warning(f"后台事件循环启动超时 ({timeout}秒)，部分异步操作可能失败")

    def _is_loop_running(self) -> bool:
        """检查后台循环是否正在运行"""
        return self._background_loop is not None and self._background_loop.is_running()

    def _run_async(self, coro):
        """在后台事件循环中运行协程"""
        if not self._is_loop_running():
            warning("后台事件循环未运行，降级为同步执行")
            # 降级：同步执行
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                return loop.run_until_complete(coro)
            except Exception as e:
                error(f"同步执行失败: {e}")
                return None

        try:
            return asyncio.run_coroutine_threadsafe(coro, self._background_loop)
        except RuntimeError as e:
            error(f"提交异步任务失败: {e}")
            return None

    def save_all_reports(self, state: WorkflowState):
        """
        保存所有报告（异步）

        连续性/修复报告的数据在调用线程内同步生成快照，避免后续
        清理记忆或重置状态后异步任务读到空数据。

        Args:
            state: 工作流状态

        Returns:
            后台保存任务的 Future（调用方可等待落盘完成）；提交失败时返回 None
        """
        snapshot = state.snapshot()
        continuity_report = None
        repair_history = None
        report_data = self._capture_report_data(snapshot)
        try:
            continuity_report = self._build_continuity_report(snapshot)
        except Exception as e:
            error(f"构建连续性报告快照失败: {e}")
        try:
            repair_history = self._build_repair_history(snapshot)
        except Exception as e:
            error(f"构建修复历史快照失败: {e}")

        return self._run_async(
            self._save_all_reports_async(
                snapshot,
                continuity_report=continuity_report,
                repair_history=repair_history,
                report_data=report_data,
            )
        )

    def _capture_report_data(self, state: WorkflowState) -> dict[str, Any]:
        """在调用线程同步抓取报告所需的记忆数据，避免异步落盘前被 clear 清空。"""
        data: dict[str, Any] = {"stage_stats": {}, "issues": {}}
        domain_stats = getattr(state.domain, "stage_stats", None) or {}
        domain_issues = getattr(state.domain, "stage_issues", None) or {}
        stage_mapping = {
            "script_parser": PipelineNode.PARSE_SCRIPT.value,
            "shot_segmenter": PipelineNode.SEGMENT_SHOT.value,
            "video_splitter": PipelineNode.SPLIT_VIDEO.value,
            "prompt_converter": PipelineNode.CONVERT_PROMPT.value,
        }
        try:
            data["stage_stats"] = {
                name: self.memory.get(
                    f"stats_{stage}",
                    level=MemoryLevel.MEDIUM_TERM,
                )
                or domain_stats.get(stage)
                for name, stage in stage_mapping.items()
            }
        except Exception as e:
            error(f"抓取阶段统计失败: {e}")
            data["stage_stats"] = {
                name: domain_stats.get(stage) for name, stage in stage_mapping.items()
            }
        try:
            data["issues"] = {
                name: self.memory.get(
                    f"issues_{stage}",
                    level=MemoryLevel.SHORT_TERM,
                    default=[],
                )
                or domain_issues.get(stage, [])
                for name, stage in stage_mapping.items()
            }
        except Exception as e:
            error(f"抓取阶段问题失败: {e}")
            data["issues"] = {
                name: domain_issues.get(stage, [])
                for name, stage in stage_mapping.items()
            }
        try:
            audit_history = self.memory.get(
                "audit_results_history", level=MemoryLevel.MEDIUM_TERM, default=[]
            )
            latest_audit = self.memory.get(
                "latest_audit_result", level=MemoryLevel.SHORT_TERM
            )
            data["audit_history"] = list(audit_history or []) or list(
                getattr(state.domain, "audit_history", None) or []
            )
            data["latest_audit"] = latest_audit or getattr(
                state.domain, "last_audit_result", None
            )
        except Exception as e:
            error(f"抓取审查历史失败: {e}")
            data["audit_history"] = list(
                getattr(state.domain, "audit_history", None) or []
            )
            data["latest_audit"] = getattr(state.domain, "last_audit_result", None)
        try:
            data["memory_stats"] = self.memory.get_stats(
                script_id=state.input.script_id
            )
        except Exception as e:
            error(f"抓取记忆统计失败: {e}")
        return data

    async def _save_all_reports_async(
        self,
        state: WorkflowState,
        continuity_report: dict[str, Any] | None = None,
        repair_history: dict[str, Any] | None = None,
        report_data: dict[str, Any] | None = None,
    ):
        """异步保存所有报告"""
        tasks = [
            self._save_execution_summary(state),
            self._save_stage_statistics(state, report_data),
            self._save_issues_report(state, report_data),
            self._save_repair_history(state, repair_history),
            self._save_quality_report(state, report_data),
            self._save_continuity_report(state, continuity_report),
            self._save_memory_report(
                state.input.script_id,
                state.input.task_id,
                report_data.get("memory_stats") if report_data else None,
            ),
        ]

        # 并发执行所有保存任务
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # 检查是否有失败的任务
        failed_count = sum(1 for r in results if isinstance(r, Exception))
        if failed_count > 0:
            warning(f"有 {failed_count}/{len(tasks)} 个报告保存失败")

        debug(
            f"剧本 {state.input.script_id} 的任务 {state.input.task_id} 所有报告已保存"
        )

    async def _save_execution_summary(self, state: WorkflowState):
        """保存执行摘要"""
        try:
            plan = state.domain.film_plan
            quality = plan.quality_report
            quality_details = plan.extensions.get(QUALITY_NAMESPACE) or {}
            audit_status = (
                getattr(
                    quality_details.get("status"),
                    "value",
                    quality_details.get("status"),
                )
                or quality.verdict.lower()
            )
            total_duration = sum(
                fragment.duration_seconds for fragment in plan.fragments
            )

            summary = {
                "task_id": state.input.task_id,
                "script_id": state.input.script_id,
                "status": "completed",
                "created_at": state.output.final_output.get("created_at")
                if state.output.final_output
                else datetime.now().isoformat(),
                "completed_at": state.output.final_output.get("completed_at")
                if state.output.final_output
                else datetime.now().isoformat(),
                "statistics": {
                    "total_fragments": len(plan.fragments),
                    "total_duration": total_duration,
                    "shot_count": len(plan.shots),
                    "scene_count": len(plan.scenes),
                    "character_count": len(plan.characters),
                },
                "audit_summary": {
                    "status": audit_status,
                    "score": quality.overall_score,
                    "violations_count": len(quality.findings),
                },
            }

            await self._save_json_async(
                state.input.script_id,
                state.input.task_id,
                summary,
                "execution_summary.json",
            )
            debug(f"执行摘要已保存: {state.input.script_id} -> {state.input.task_id}")
        except Exception as e:
            error(f"保存执行摘要失败: {e}")

    async def _save_stage_statistics(
        self, state: WorkflowState, report_data: dict[str, Any] | None = None
    ):
        """保存阶段统计"""
        try:
            cached = (report_data or {}).get("stage_stats")
            if isinstance(cached, dict) and cached:
                stage_stats = dict(cached)
            else:
                # 从记忆模块获取各阶段统计（使用 get 方法）
                parse_stats = self.memory.get(
                    f"stats_{PipelineNode.PARSE_SCRIPT.value}",
                    level=MemoryLevel.MEDIUM_TERM,
                )
                segment_stats = self.memory.get(
                    f"stats_{PipelineNode.SEGMENT_SHOT.value}",
                    level=MemoryLevel.MEDIUM_TERM,
                )
                split_stats = self.memory.get(
                    f"stats_{PipelineNode.SPLIT_VIDEO.value}",
                    level=MemoryLevel.MEDIUM_TERM,
                )
                convert_stats = self.memory.get(
                    f"stats_{PipelineNode.CONVERT_PROMPT.value}",
                    level=MemoryLevel.MEDIUM_TERM,
                )

                stage_stats = {
                    "script_parser": parse_stats,
                    "shot_segmenter": segment_stats,
                    "video_splitter": split_stats,
                    "prompt_converter": convert_stats,
                }

            await self._save_json_async(
                state.input.script_id,
                state.input.task_id,
                stage_stats,
                "stage_statistics.json",
            )
            debug(f"阶段统计已保存: {state.input.script_id} -> {state.input.task_id}")
        except Exception as e:
            error(f"保存阶段统计失败: {e}")

    async def _save_issues_report(
        self, state: WorkflowState, report_data: dict[str, Any] | None = None
    ):
        """保存问题追踪报告"""
        try:
            cached = (report_data or {}).get("issues")
            if isinstance(cached, dict) and cached:
                parse_issues = cached.get("script_parser", [])
                segment_issues = cached.get("shot_segmenter", [])
                split_issues = cached.get("video_splitter", [])
                convert_issues = cached.get("prompt_converter", [])
            else:
                # 从记忆模块获取各阶段问题（使用 get 方法，默认返回列表）
                parse_issues = self.memory.get(
                    f"issues_{PipelineNode.PARSE_SCRIPT.value}",
                    level=MemoryLevel.SHORT_TERM,
                    default=[],
                )
                segment_issues = self.memory.get(
                    f"issues_{PipelineNode.SEGMENT_SHOT.value}",
                    level=MemoryLevel.SHORT_TERM,
                    default=[],
                )
                split_issues = self.memory.get(
                    f"issues_{PipelineNode.SPLIT_VIDEO.value}",
                    level=MemoryLevel.SHORT_TERM,
                    default=[],
                )
                convert_issues = self.memory.get(
                    f"issues_{PipelineNode.CONVERT_PROMPT.value}",
                    level=MemoryLevel.SHORT_TERM,
                    default=[],
                )
            continuity_issues = self._collect_continuity_issues(state)

            # 确保所有 issues 都是列表格式
            parse_issues = self._ensure_list(parse_issues)
            segment_issues = self._ensure_list(segment_issues)
            split_issues = self._ensure_list(split_issues)
            convert_issues = self._ensure_list(convert_issues)
            continuity_issues = self._ensure_list(continuity_issues)

            # 按严重程度分组
            def group_by_severity(issues):
                severity_groups = {
                    "critical": 0,
                    "major": 0,
                    "moderate": 0,
                    "warning": 0,
                    "info": 0,
                }
                for issue in issues:
                    if isinstance(issue, dict):
                        severity = issue.get("severity", {})
                        if isinstance(severity, dict):
                            severity = severity.get("value", "unknown")
                        elif not isinstance(severity, str):
                            severity = "unknown"
                    else:
                        severity = getattr(issue, "severity", None)
                        if hasattr(severity, "value"):
                            severity = severity.value
                        elif severity is None:
                            severity = "unknown"

                    if severity and severity in severity_groups:
                        severity_groups[severity] += 1
                return severity_groups

            issues_report = {
                "task_id": state.input.task_id,
                "script_id": state.input.script_id,
                "total_issues": len(parse_issues)
                + len(segment_issues)
                + len(split_issues)
                + len(convert_issues),
                "by_stage": {
                    "script_parser": {
                        "count": len(parse_issues),
                        "by_severity": group_by_severity(parse_issues),
                        "issues": parse_issues,
                    },
                    "shot_segmenter": {
                        "count": len(segment_issues),
                        "by_severity": group_by_severity(segment_issues),
                        "issues": segment_issues,
                    },
                    "video_splitter": {
                        "count": len(split_issues),
                        "by_severity": group_by_severity(split_issues),
                        "issues": split_issues,
                    },
                    "prompt_converter": {
                        "count": len(convert_issues),
                        "by_severity": group_by_severity(convert_issues),
                        "issues": convert_issues,
                    },
                    "continuity": {
                        "count": len(continuity_issues),
                        "by_severity": group_by_severity(continuity_issues),
                        "issues": continuity_issues,
                    },
                },
            }

            await self._save_json_async(
                state.input.script_id,
                state.input.task_id,
                issues_report,
                "issues_report.json",
            )
            debug(f"问题报告已保存: {state.input.script_id} -> {state.input.task_id}")
        except Exception as e:
            error(f"保存问题报告失败: {e}")

    def _build_repair_history(self, state: WorkflowState) -> dict[str, Any]:
        """同步构建修复历史（在清理状态前生成快照）"""
        return build_repair_history(
            task_id=state.input.task_id,
            script_id=state.input.script_id,
            rounds=state.domain.continuity_rounds,
            repair_params=state.domain.repair_params,
            quality_repair=self._build_quality_repair_summary(state),
        )

    @staticmethod
    def _build_quality_repair_summary(
        state: WorkflowState,
    ) -> dict[str, Any] | None:
        """提取质量审查阶段的修复汇总，供 repair_history 统一呈现"""
        report = state.domain.film_plan.extensions.get(QUALITY_NAMESPACE) or {}
        metadata = (report.get("metadata") or {}) if report else {}
        issue_count = int(metadata.get("repair_issue_count") or 0)
        action_count = int(metadata.get("repair_action_count") or 0)
        status = metadata.get("repair_status")
        stage_statuses = list(metadata.get("stage_repair_statuses") or [])

        repair_state = getattr(state.domain, "repair_state", None)
        if repair_state is not None:
            ledger = repair_state.ledger or {}
            history = repair_state.history or []
            if not issue_count:
                issue_count = len(ledger) or len(repair_state.open_findings or [])
            if not action_count:
                attempts = sum(
                    int(entry.get("attempt") or 0)
                    for entry in ledger.values()
                    if isinstance(entry, dict)
                )
                action_count = max(
                    int(getattr(repair_state.budget, "used_actions", 0) or 0),
                    attempts,
                )
            outcomes = [
                str(entry.get("outcome") or "")
                for entry in ledger.values()
                if isinstance(entry, dict)
            ]
            if not stage_statuses:
                stage_statuses = outcomes or [
                    str(item.get("outcome") or "")
                    for item in history
                    if isinstance(item, dict) and item.get("outcome")
                ]
            if not status:
                stop_reason = repair_state.stop_reason
                if stop_reason == "passed":
                    status = "repaired"
                elif stop_reason or any(
                    isinstance(entry, dict) and entry.get("failure_reason")
                    for entry in ledger.values()
                ):
                    status = "manual_required"
                elif outcomes:
                    if all(
                        item in {"resolved", "applied", "repaired"} for item in outcomes
                    ):
                        status = "repaired"
                    else:
                        status = "partial"

        if not report and not (issue_count or action_count or status):
            return None
        if not (issue_count or action_count or status):
            return None
        return {
            "issue_count": issue_count,
            "action_count": action_count,
            "status": status,
            "stage_statuses": stage_statuses,
            "detection_score": report.get("detection_score") if report else None,
            "post_repair_score": report.get("post_repair_score") if report else None,
        }

    async def _save_repair_history(
        self,
        state: WorkflowState,
        repair_history: dict[str, Any] | None = None,
    ):
        """保存修复历史记录"""
        try:
            data = (
                repair_history
                if repair_history is not None
                else self._build_repair_history(state)
            )
            await self._save_json_async(
                state.input.script_id,
                state.input.task_id,
                data,
                "repair_history.json",
            )
            debug(f"修复历史已保存: {state.input.script_id} -> {state.input.task_id}")
        except Exception as e:
            error(f"保存修复历史失败: {e}")

    async def _save_quality_report(
        self, state: WorkflowState, report_data: dict[str, Any] | None = None
    ):
        """保存质量审查报告"""
        try:
            cached = report_data or {}
            audit_history = cached.get("audit_history")
            latest_audit = cached.get("latest_audit")
            if audit_history is None:
                # 从记忆模块获取审查历史（使用 get 方法）
                audit_history = self.memory.get(
                    "audit_results_history", level=MemoryLevel.MEDIUM_TERM, default=[]
                )
            if latest_audit is None:
                latest_audit = self.memory.get(
                    "latest_audit_result", level=MemoryLevel.SHORT_TERM
                )

            # 确保是列表；记忆被清理时回退到 domain 持久化的审查历史
            audit_history = self._ensure_list(audit_history)
            if not audit_history:
                audit_history = list(getattr(state.domain, "audit_history", None) or [])
            if latest_audit is None:
                latest_audit = getattr(state.domain, "last_audit_result", None)

            # 计算质量分数趋势
            quality_trend = []
            for i, audit in enumerate(audit_history[-10:]):
                quality_trend.append(
                    {
                        "index": i,
                        "score": audit.get("score", 0)
                        if isinstance(audit, dict)
                        else 0,
                        "timestamp": audit.get("timestamp")
                        if isinstance(audit, dict)
                        else None,
                    }
                )

            plan = state.domain.film_plan
            quality = plan.quality_report
            quality_details = plan.extensions.get(QUALITY_NAMESPACE) or {}
            audit_metadata = quality_details.get("metadata") or {}
            final_status = (
                getattr(
                    quality_details.get("status"),
                    "value",
                    quality_details.get("status"),
                )
                or quality.verdict.lower()
            )
            repair_summary = self._build_quality_repair_summary(state) or {}
            quality_report = {
                "task_id": state.input.task_id,
                "script_id": state.input.script_id,
                "total_audits": len(audit_history),
                "latest_audit": latest_audit,
                "audit_history": audit_history,
                "quality_score_trend": quality_trend,
                "final_score": quality.overall_score,
                "post_repair_score": quality_details.get("post_repair_score"),
                "repair_status": audit_metadata.get("repair_status")
                or repair_summary.get("status"),
                "repair_issue_count": audit_metadata.get(
                    "repair_issue_count", repair_summary.get("issue_count", 0)
                ),
                "repair_action_count": audit_metadata.get(
                    "repair_action_count", repair_summary.get("action_count", 0)
                ),
                "final_status": final_status,
            }

            await self._save_json_async(
                state.input.script_id,
                state.input.task_id,
                quality_report,
                "quality_report.json",
            )
            debug(f"质量报告已保存: {state.input.script_id} -> {state.input.task_id}")
        except Exception as e:
            error(f"保存质量报告失败: {e}")

    def _build_continuity_report(self, state: WorkflowState) -> dict[str, Any]:
        """同步构建连续性报告（在清理状态前生成快照）"""
        return build_continuity_report(
            task_id=state.input.task_id,
            script_id=state.input.script_id,
            rounds=state.domain.continuity_rounds,
            current_issues=state.domain.continuity_issues,
            repair_params=state.domain.repair_params,
            contract_violations=state.domain.contract_violations,
            continuity_passed=state.domain.continuity_passed,
            retry_count=state.domain.continuity_retry_count,
            max_retries=state.domain.max_continuity_retries,
            needs_continuity_repair=state.domain.needs_continuity_repair,
        )

    async def _save_continuity_report(
        self,
        state: WorkflowState,
        continuity_report: dict[str, Any] | None = None,
    ):
        """保存连续性检查报告"""
        try:
            data = (
                continuity_report
                if continuity_report is not None
                else self._build_continuity_report(state)
            )
            await self._save_json_async(
                state.input.script_id,
                state.input.task_id,
                data,
                "continuity_report.json",
            )
            debug(f"连续性报告已保存: {state.input.script_id} -> {state.input.task_id}")
        except Exception as e:
            error(f"保存连续性报告失败: {e}")

    async def _save_memory_report(
        self,
        script_id: str,
        task_id: str,
        memory_stats: dict[str, Any] | None = None,
    ):
        """保存记忆统计报告"""
        try:
            # 获取记忆统计
            if memory_stats is None:
                memory_stats = self.memory.get_stats(script_id=script_id)

            # 安全获取统计数据
            short_term_stats = (
                memory_stats.get("short_term", {})
                if isinstance(memory_stats, dict)
                else {}
            )
            medium_term_stats = (
                memory_stats.get("medium_term", {})
                if isinstance(memory_stats, dict)
                else {}
            )
            long_term_stats = (
                memory_stats.get("long_term", {})
                if isinstance(memory_stats, dict)
                else {}
            )

            short_term_size = (
                short_term_stats.get(
                    "message_count", short_term_stats.get("current_size", 0)
                )
                if isinstance(short_term_stats, dict)
                else 0
            )
            medium_term_stages = (
                medium_term_stats.get(
                    "stages_count", medium_term_stats.get("stage_count", 0)
                )
                if isinstance(medium_term_stats, dict)
                else 0
            )
            long_term_enabled = (
                long_term_stats.get(
                    "enabled", long_term_stats.get("document_count", 0) > 0
                )
                if isinstance(long_term_stats, dict)
                else False
            )

            memory_report = {
                "task_id": task_id,
                "script_id": script_id,
                "memory_statistics": memory_stats,
                "short_term_size": short_term_size,
                "medium_term_stages": medium_term_stages,
                "long_term_enabled": long_term_enabled,
            }

            # 同步保存，因为这是最后的报告
            self.storage.save_json_result(
                script_id, task_id, memory_report, "memory_report.json"
            )
            debug(f"记忆报告已保存: {script_id} -> {task_id}")
        except Exception as e:
            error(f"保存记忆报告失败: {e}")

    async def _save_json_async(
        self, script_id: str, task_id: str, data: dict, filename: str
    ):
        """异步保存 JSON 文件"""
        try:
            # 使用线程池执行同步保存操作
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None, self.storage.save_json_result, script_id, task_id, data, filename
            )
        except Exception as e:
            error(f"保存 JSON 失败 {filename}: {e}")

    def shutdown(self):
        """关闭后台线程"""
        if self._background_loop and self._background_loop.is_running():
            self._background_loop.call_soon_threadsafe(self._background_loop.stop)

        if self._background_thread and self._background_thread.is_alive():
            self._background_thread.join(timeout=5)

        self._background_loop = None
        self._background_thread = None
        info("WorkflowOutputWriter 已关闭")

    # ============================= 辅助方法 =============================

    def _collect_continuity_issues(self, state: WorkflowState) -> list[Any]:
        """读取最近一轮连续性问题（通过后为空，历史问题保留在连续性报告中）"""
        rounds = state.domain.continuity_rounds or []
        if rounds and isinstance(rounds[-1], dict):
            return list(rounds[-1].get("issues") or [])
        return self._ensure_list(state.domain.continuity_issues)

    def _ensure_list(self, value: Any) -> list:
        """
        确保值为列表格式

        Args:
            value: 任意值

        Returns:
            列表格式的值
        """
        if value is None:
            return []
        if isinstance(value, list):
            return value
        # 如果是其他类型，包装成列表
        return [value]
