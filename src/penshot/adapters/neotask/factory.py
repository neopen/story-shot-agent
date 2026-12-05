"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: task_factory.py
@Description: 任务工厂 - 封装任务提交和执行
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/3/24 11:56
"""

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from penshot.adapters.neotask.adapter import NeoTaskAdapter
from penshot.agents.base.base_models import VideoStyle
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.shot_language import ShotLanguage
from penshot.harness.lifecycle.task_manager import TaskManager
from penshot.harness.lifecycle.task_models import (
    BatchTaskResponse,
    ProcessingStatus,
    TaskPriority,
    TaskResponse,
    TaskStage,
    TaskStatus,
)
from penshot.logger import debug, error, info
from penshot.plugins import PluginRegistry
from penshot.utils.log_utils import print_log_exception

# 任务记录默认 TTL：30 天。各入口（SDK/REST）统一引用该常量，避免多处硬编码漂移
DEFAULT_TASK_TTL_SECONDS = 30 * 86400


class TaskFactory:
    """任务工厂 - 封装任务提交和执行"""

    def __init__(
        self,
        task_manager: TaskManager | None = None,
        max_concurrent: int = 10,
        queue_size: int = 1000,
        default_config: ShotConfig | None = None,
        default_language: ShotLanguage = ShotLanguage.ZH,
        max_cache_size: int = 64,
        task_ttl_seconds: int = 86400,
        storage_type: str = "memory",
        sqlite_path: str = "data/neotask.db",
        plugin_registry: PluginRegistry | None = None,
    ):
        store = self._build_store(storage_type, task_ttl_seconds)
        self.task_manager = task_manager or TaskManager(
            max_cache_size=max_cache_size,
            task_ttl_seconds=task_ttl_seconds,
            plugin_registry=plugin_registry,
            store=store,
            workflow_factory=self._create_workflow,
            default_config_factory=ShotConfig,
        )
        self.plugin_registry = plugin_registry or getattr(
            self.task_manager, "plugin_registry", None
        )
        self.processor = NeoTaskAdapter(
            task_manager=self.task_manager,
            max_concurrent=max_concurrent,
            queue_size=queue_size,
            task_ttl_seconds=task_ttl_seconds,
            storage_type=storage_type,
            sqlite_path=sqlite_path,
        )
        self.default_config = default_config or ShotConfig()
        self.default_language = default_language

        self._callbacks: dict[str, Callable] = {}
        self._batch_tasks: dict[str, list[str]] = {}

        info(f"任务工厂初始化完成，最大并发: {max_concurrent}")

    @staticmethod
    def _build_store(storage_type: str, task_ttl_seconds: int):
        """按存储类型装配任务仓储后端，Redis 不可用时回退内存。"""
        if storage_type != "redis":
            return None
        try:
            from penshot.providers.cache.redis_task_store import RedisTaskStore

            return RedisTaskStore(task_ttl_seconds=task_ttl_seconds)
        except Exception as exc:
            error(f"Redis 任务存储不可用，回退内存存储: {exc}")
            return None

    def _create_workflow(self, script_id: str, task_id: str, config: Any):
        """按任务创建工作流；具体实现延迟导入，避免核心路径依赖可选框架。"""
        from penshot.engine.community.workflow.workflow_pipeline import (
            MultiAgentPipeline,
        )

        return MultiAgentPipeline(
            script_id,
            task_id,
            config,
            self.task_manager.lifecycle_service,
            plugin_registry=self.plugin_registry,
        )

    # ==================== 核心提交方法 ====================

    def submit(
        self,
        script: str,
        script_id: str | None = None,
        style: VideoStyle | None = None,
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback: Callable | None = None,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
        batch_id: str | None = None,
        batch_index: int | None = None,
    ) -> tuple[str, str]:
        """提交任务（异步，立即返回task_id）

        Args:
            asset_manifest: 下游回填的资产清单（asset_id -> asset_ref），可选
        """
        config = config or self.default_config

        script_id, task_id = self.task_manager.create_task(
            script_id=script_id,
            script=script,
            style=style,
            config=config,
            asset_manifest=asset_manifest,
        )

        debug(f"[TaskFactory] 任务已创建: {task_id}")

        metadata = {}
        if batch_id is not None:
            metadata["batch_id"] = batch_id
            self.task_manager.update_task_batch(task_id, batch_id)
        if batch_index is not None:
            metadata["batch_index"] = batch_index

        try:
            if callback_url:
                self.task_manager.set_task_callback(task_id, callback_url)

            if callback:
                self._callbacks[task_id] = callback

                def on_task_complete(task_id: str, result: TaskResponse):
                    debug(f"[TaskFactory] 任务完成回调: {task_id}")
                    callback = self._callbacks.pop(task_id, None)
                    if callback is None:
                        return
                    try:
                        callback(result)
                    except Exception as e:
                        error(f"回调执行失败: {task_id}, 错误: {e}")
                        print_log_exception()
            else:
                on_task_complete = None

            if not self.processor.submit(
                task_id,
                priority,
                on_task_complete,
                metadata=metadata,
            ):
                raise RuntimeError(f"任务提交失败: {task_id}")
        except Exception:
            self._callbacks.pop(task_id, None)
            if not self.processor.task_exists(task_id):
                self.task_manager.lifecycle_service.delete_task(task_id)
            raise

        info(f"任务已提交: {task_id}, 优先级: {priority.name}")
        return script_id, task_id

    def submit_and_wait(
        self,
        script: str,
        script_id: str | None = None,
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 300,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
    ) -> TaskResponse:
        """提交任务并等待完成（同步）"""
        _, task_id = self.submit(
            script=script,
            script_id=script_id,
            config=config,
            language=language,
            priority=priority,
            callback_url=callback_url,
            asset_manifest=asset_manifest,
        )
        return self.wait_for_result(task_id, timeout)

    async def submit_and_wait_async(
        self,
        script: str,
        script_id: str | None = None,
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 300,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
    ) -> TaskResponse:
        """
        提交任务并等待完成（异步）

        Args:
            script: 剧本文本
            script_id: 剧本ID（可选）
            config: 配置
            language: 语言
            priority: 优先级
            timeout: 超时时间
            callback_url: 回调URL
            asset_manifest: 下游回填的资产清单（可选）

        Returns:
            TaskResponse: 任务结果
        """
        # 提交任务
        _, task_id = self.submit(
            script=script,
            script_id=script_id,
            config=config,
            language=language,
            priority=priority,
            callback_url=callback_url,
            asset_manifest=asset_manifest,
        )

        # 异步等待结果
        return await self.wait_for_result_async(task_id, timeout)

    # ==================== 结果获取方法 ====================

    def get_status(self, task_id: str) -> ProcessingStatus | None:
        """获取任务状态"""
        task = self.task_manager.get_task(task_id)
        if not task:
            return None

        created_at = task.get("created_at")
        updated_at = task.get("updated_at")

        if isinstance(created_at, str):
            try:
                created_at = datetime.fromisoformat(created_at)
            except Exception:
                created_at = None

        if isinstance(updated_at, str):
            try:
                updated_at = datetime.fromisoformat(updated_at)
            except Exception:
                updated_at = None

        # 获取状态
        status = task.get("status", TaskStatus.PENDING)
        if isinstance(status, str):
            try:
                status = TaskStatus(status)
            except ValueError:
                status = TaskStatus.UNKNOWN

        # 获取当前阶段
        current_stage = task.get("current_stage")
        progress = task.get("progress", 0)

        # 获取阶段进度详情
        progress_details = task.get("progress_details", {})
        stages_progress = {}
        for stage_code, detail in progress_details.items():
            stage = TaskStage.from_code(stage_code)
            if stage:
                stages_progress[stage.name] = detail
            else:
                stages_progress[stage_code] = detail

        return ProcessingStatus(
            task_id=task_id,
            status=status,
            stage=current_stage or task.get("stage"),
            stage_name=TaskStage.from_code(current_stage).name
            if current_stage
            else None,
            progress=progress,
            created_at=created_at,
            updated_at=updated_at,
            error_message=task.get("error"),
            current_stage=current_stage,
            stages_progress=stages_progress,
        )

    def get_result(self, task_id: str) -> TaskResponse | None:
        """获取任务结果"""
        task = self.task_manager.get_task(task_id)
        if not task:
            return None

        status = task.get("status")
        is_success = status == TaskStatus.SUCCESS

        created_at = task.get("created_at")
        completed_at = task.get("completed_at")

        if isinstance(created_at, str):
            try:
                created_at = datetime.fromisoformat(created_at)
            except Exception:
                created_at = None

        if isinstance(completed_at, str):
            try:
                completed_at = datetime.fromisoformat(completed_at)
            except Exception:
                completed_at = None

        processing_time = None
        if completed_at and created_at:
            try:
                processing_time = int(
                    (completed_at - created_at).total_seconds() * 1000
                )
            except Exception:
                pass

        data = None
        if task.get("result") and isinstance(task["result"], dict):
            data = task["result"].get("data")

        return TaskResponse(
            task_id=task_id,
            success=is_success,
            status=status,
            data=data,
            error=task.get("error"),
            processing_time_ms=processing_time,
            created_at=created_at,
            completed_at=completed_at,
        )

    def wait_for_result(self, task_id: str, timeout: float = 300) -> TaskResponse:
        """同步等待 NeoTask 原生终态。"""
        return self.processor.wait_for_result(task_id, timeout)

    async def wait_for_result_async(
        self, task_id: str, timeout: float = 300, poll_interval: float = 0.5
    ) -> TaskResponse:
        """异步等待 NeoTask 原生终态。"""
        return await self.processor.wait_for_result_async(task_id, timeout)

    # ==================== 批量处理方法 ====================

    def batch(
        self,
        scripts: list[str],
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 600,
        callback_url: str | None = None,
        asset_manifests: list[dict[str, Any] | None] | None = None,
    ) -> list[TaskResponse]:
        """批量处理（同步，等待全部完成）

        Args:
            asset_manifests: 与 scripts 按下标对应的资产回填清单，可选
        """
        task_ids = []
        for index, script in enumerate(scripts):
            _, task_id = self.submit(
                script=script,
                config=config,
                language=language,
                priority=priority,
                callback_url=callback_url,
                asset_manifest=self._manifest_at(asset_manifests, index),
            )
            task_ids.append(task_id)

        results = []
        for task_id in task_ids:
            result = self.wait_for_result(task_id, timeout)
            results.append(result)

        return results

    async def batch_async(
        self,
        scripts: list[str],
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 600,
        callback_url: str | None = None,
        max_concurrent: int = 5,
        asset_manifests: list[dict[str, Any] | None] | None = None,
    ) -> list[TaskResponse]:
        """批量处理（异步，支持并发控制）

        Args:
            asset_manifests: 与 scripts 按下标对应的资产回填清单，可选
        """
        semaphore = asyncio.Semaphore(max_concurrent)

        async def process_one(
            script: str, manifest: dict[str, Any] | None
        ) -> TaskResponse:
            async with semaphore:
                return await self.submit_and_wait_async(
                    script=script,
                    config=config,
                    language=language,
                    priority=priority,
                    timeout=timeout,
                    callback_url=callback_url,
                    asset_manifest=manifest,
                )

        tasks = [
            process_one(script, self._manifest_at(asset_manifests, index))
            for index, script in enumerate(scripts)
        ]
        return await asyncio.gather(*tasks)

    def batch_submit(
        self,
        scripts: list[str],
        config: ShotConfig | None = None,
        language: ShotLanguage = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback_url: str | None = None,
        asset_manifests: list[dict[str, Any] | None] | None = None,
        batch_id: str | None = None,
    ) -> BatchTaskResponse:
        """
        批量提交（不等待完成）

        Args:
            asset_manifests: 与 scripts 按下标对应的资产回填清单，可选
            batch_id: 客户端批次ID，缺省时自动生成
        """
        batch_id = batch_id or self._generate_batch_id()
        task_ids = []

        for index, script in enumerate(scripts):
            _, task_id = self.submit(
                script=script,
                config=config,
                language=language,
                priority=priority,
                callback_url=callback_url,
                asset_manifest=self._manifest_at(asset_manifests, index),
                batch_id=batch_id,
                batch_index=index,
            )
            task_ids.append(task_id)

        # 保存批次映射
        self._batch_tasks[batch_id] = task_ids

        return BatchTaskResponse(
            batch_id=batch_id,
            total_tasks=len(task_ids),
            task_ids=task_ids,
            status=TaskStatus.PENDING,
        )

    @staticmethod
    def _manifest_at(
        asset_manifests: list[dict[str, Any] | None] | None, index: int
    ) -> dict[str, Any] | None:
        """按脚本下标取回填清单；缺省或越界返回 None"""
        if not asset_manifests or index >= len(asset_manifests):
            return None
        return asset_manifests[index]

    def batch_get_status(self, batch_id: str) -> list[ProcessingStatus]:
        """
        获取批量任务状态

        Args:
            batch_id: 批量任务ID

        Returns:
            List[ProcessingStatus]: 批次中所有任务的状态列表
        """
        task_ids = self._get_task_ids_by_batch(batch_id)
        return [
            status
            for task_id in task_ids
            if (status := self.get_status(task_id)) is not None
        ]

    def batch_get_results(self, batch_id: str) -> list[TaskResponse]:
        """
        获取批量任务结果

        Args:
            batch_id: 批量任务ID

        Returns:
            List[TaskResponse]: 批次中所有任务的结果列表
        """
        task_ids = self._get_task_ids_by_batch(batch_id)
        return [
            result
            for task_id in task_ids
            if (result := self.get_result(task_id)) is not None
        ]

    def _get_task_ids_by_batch(self, batch_id: str) -> list[str]:
        """优先读取进程内缓存，缺失时从原生批次元数据恢复。"""
        cached = self._batch_tasks.get(batch_id)
        if cached is not None:
            return cached
        task_ids = [
            task["task_id"] for task in self.task_manager.get_tasks_by_batch(batch_id)
        ]
        if task_ids:
            self._batch_tasks[batch_id] = task_ids
        return task_ids

    # ==================== 任务管理方法 ====================

    def cancel(self, task_id: str) -> bool:
        """取消任务"""
        cancelled = self.processor.cancel_task(task_id)
        return cancelled

    def get_queue_status(self) -> dict[str, Any]:
        """获取队列状态"""
        return self.processor.get_queue_status()

    def get_stats(self) -> dict[str, Any]:
        """获取统计信息"""
        return self.processor.get_stats()

    def set_max_concurrent(self, max_concurrent: int):
        """设置最大并发数"""
        self.processor.set_max_concurrent(max_concurrent)
        info(f"最大并发数已调整为: {max_concurrent}")

    async def shutdown(self, wait_for_completion: bool = True, timeout: float = 30):
        """关闭工厂"""
        info("正在关闭任务工厂...")
        await self.processor.shutdown(wait_for_completion, timeout)
        self.task_manager.shutdown()
        self._callbacks.clear()
        self._batch_tasks.clear()
        info("任务工厂已关闭")

    #     ============================ 恢复任务 ================================
    def recover_pending_tasks(self, max_age_hours: int = 2) -> int:
        """恢复年龄范围内的原生 PENDING 任务。"""
        recovered_ids = self.processor.recover_pending_tasks(max_age_hours)
        info(f"已恢复 {len(recovered_ids)} 个任务（{max_age_hours}小时内）")
        return len(recovered_ids)

    def get_pending_tasks(self, max_age_hours: int = 2) -> list[dict[str, Any]]:
        """
        获取所有未完成的任务（只返回两小时内的任务）

        Args:
            max_age_hours: 最大任务年龄（小时）

        Returns:
            List[Dict]: 未完成的任务列表
        """
        return self.task_manager.get_pending_tasks(max_age_hours=max_age_hours)

    def _generate_batch_id(self) -> str:
        """生成批次ID"""
        import random

        return (
            "BCH"
            + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            + str(random.randint(1000, 9999))
        )


def create_task_factory(
    max_concurrent: int = 10,
    queue_size: int = 1000,
    default_config: ShotConfig | None = None,
    default_language: ShotLanguage = ShotLanguage.ZH,
    task_ttl_seconds: int = DEFAULT_TASK_TTL_SECONDS,
    storage_type: str = "memory",
    sqlite_path: str = "data/neotask.db",
    plugin_registry: PluginRegistry | None = None,
) -> TaskFactory:
    """创建任务工厂实例"""
    return TaskFactory(
        max_concurrent=max_concurrent,
        queue_size=queue_size,
        default_config=default_config,
        default_language=default_language,
        task_ttl_seconds=task_ttl_seconds,
        storage_type=storage_type,
        sqlite_path=sqlite_path,
        plugin_registry=plugin_registry,
    )
