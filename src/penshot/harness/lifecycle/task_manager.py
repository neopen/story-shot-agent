"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: task_manager.py
@Description: TaskManager - 任务管理协调层，对外统一入口
    协调 TaskLifecycleService、TaskRepository 和 WorkflowRegistry
    保持向后兼容性
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/4/29
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from penshot.harness.lifecycle.task_models import TaskStage, TaskStatus
from penshot.logger import debug, info, warning

from .task_lifecycle_service import TaskLifecycleService
from .task_repository import TaskRepository
from .task_store import InMemoryTaskStore
from .workflow_registry import WorkflowRegistry

if TYPE_CHECKING:
    from penshot.agents.base.base_models import VideoStyle
    from penshot.config.shot_config import ShotConfig
    from penshot.engine.ports.task import TaskStorePort, WorkflowFactoryPort
    from penshot.plugins import PluginRegistry


class TaskManager:
    """任务管理协调层；原生任务操作必须由 TaskFactory 装配适配器。"""

    def __init__(
        self,
        max_cache_size: int = 64,
        task_ttl_seconds: int = 86400,
        plugin_registry: PluginRegistry | None = None,
        store: TaskStorePort | None = None,
        workflow_factory: WorkflowFactoryPort | None = None,
        default_config_factory: Any | None = None,
    ):
        """
        Args:
            max_cache_size: 工作流缓存最大数量
            task_ttl_seconds: 任务数据过期时间（秒），默认24小时
            store: 任务记录存储后端，默认进程内内存
            workflow_factory: 工作流工厂，由装配层注入具体实现
            default_config_factory: 默认运行配置工厂
        """
        self.repository = TaskRepository(
            task_ttl_seconds=task_ttl_seconds,
            store=store or InMemoryTaskStore(task_ttl_seconds=task_ttl_seconds),
        )
        self.workflow_registry = WorkflowRegistry(max_cache_size=max_cache_size)
        self.plugin_registry = plugin_registry
        self.lifecycle_service = TaskLifecycleService(
            repository=self.repository,
            workflow_registry=self.workflow_registry,
            task_ttl_seconds=task_ttl_seconds,
            plugin_registry=plugin_registry,
            workflow_factory=workflow_factory,
            default_config_factory=default_config_factory,
        )

        self.use_redis = self.repository.use_redis
        self.redis = self.repository.redis
        self.max_cache_size = max_cache_size
        self.task_ttl_seconds = task_ttl_seconds
        self._adapter = None

    def _require_adapter(self):
        if self._adapter is None:
            raise RuntimeError("TaskManager 原生任务操作必须由 TaskFactory 初始化")
        return self._adapter

    def set_adapter(self, adapter: Any) -> None:
        """由外部任务适配层注册自身，避免适配层直接写入私有属性。"""
        self._adapter = adapter

    # ==================== 任务创建 ====================
    def create_task(
        self,
        script: str,
        script_id: str | None = None,
        style: VideoStyle | None = None,
        config: ShotConfig | None = None,
        asset_manifest: dict[str, Any] | None = None,
    ) -> (str, str):
        """
        创建任务

        Args:
            script: 剧本内容
            script_id: 剧本ID（可选）
            style: 视频风格（可选）
            config: 配置（可选）
            asset_manifest: 下游回填的资产清单（可选）

        Returns:
            (script_id, task_id)
        """
        return self.lifecycle_service.create_task(
            script, script_id, style, config, asset_manifest
        )

    # ==================== 任务读取 ====================
    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """获取任务信息"""
        return self._require_adapter().get_task(task_id)

    # ==================== 任务进度更新 ====================
    def update_progress(
        self,
        task_id: str,
        stage: Any,
        progress: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> bool:
        """接收工作流节点进度并同步到原生任务。"""
        task_stage = TaskStage.from_code(stage) if isinstance(stage, str) else stage
        if task_stage is None:
            warning(f"未知阶段: {stage}")
            return False
        updated = self.lifecycle_service.update_progress(
            task_id, task_stage, progress, details
        )
        if updated and self._adapter is not None:
            task = self.lifecycle_service.get_task(task_id) or {}
            self._adapter.publish_progress(
                task_id, task.get("progress", 0), task_stage.code
            )
        return updated

    def update_task_progress(
        self, task_id: str, stage: str, progress: float | None = None
    ):
        """更新任务进度（兼容旧接口）"""
        return self.update_progress(task_id, stage, progress)

    def update_task_progress_detail(
        self,
        task_id: str,
        stage: TaskStage,
        progress: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> bool:
        """更新任务详细进度"""
        return self.update_progress(task_id, stage, progress, details)

    # ==================== 阶段完成 ====================
    def complete_stage(
        self, task_id: str, stage: Any, result: dict[str, Any] | None = None
    ) -> bool:
        """完成一个阶段"""
        updated = self.lifecycle_service.complete_stage(task_id, stage, result)
        if updated and self._adapter is not None:
            task = self.lifecycle_service.get_task(task_id) or {}
            self._adapter.publish_progress(task_id, task.get("progress", 0), stage.code)
        return updated

    # ==================== 任务完成 ====================
    def complete_task(self, task_id: str, result: dict[str, Any]):
        """完成任务"""
        self.lifecycle_service.complete_task(task_id, result)

    # ==================== 任务失败 ====================
    def fail_task(self, task_id: str, error_message: str):
        """标记任务失败"""
        self.lifecycle_service.fail_task(task_id, error_message)

    # ==================== 任务列表 ====================
    def list_tasks(self) -> list[str]:
        """获取所有任务ID"""
        return self._require_adapter().list_tasks()

    def list_task_details(
        self, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        """分页读取原生任务与 PenShot 阶段投影。"""
        return self._require_adapter().list_task_details(limit, offset)

    # ==================== 任务删除 ====================
    def delete_task(self, task_id: str, cleanup_workflow: bool = True) -> bool:
        """删除任务"""
        return self._require_adapter().delete_task(task_id, cleanup_workflow)

    # ==================== 任务结果更新 ====================
    def update_task_result(self, task_id: str, partial_result: dict[str, Any]) -> bool:
        """更新任务部分结果"""
        return self.lifecycle_service.update_task_result(task_id, partial_result)

    # ==================== 工作流管理 ====================
    def get_workflow(
        self, task_manager, script_id: str, task_id: str, config: Any | None = None
    ) -> Any:
        """获取或创建工作流"""
        return self.lifecycle_service.get_workflow(script_id, task_id, config)

    def clear_workflow_cache(self):
        """清理工作流缓存（同时释放各工作流持有的检查点连接）"""
        cache_size = self.workflow_registry.clear(close_workflows=True)
        info(f"清理工作流缓存，共清理 {cache_size} 项")

    def get_cached_workflow_keys(self) -> list[str]:
        """获取缓存的工作流键"""
        return self.workflow_registry.keys()

    # ==================== 指标获取 ====================
    def get_metrics(self) -> dict[str, int]:
        """获取任务统计指标"""
        return self.lifecycle_service.get_metrics()

    # ==================== 任务恢复 ====================
    def get_pending_tasks(self, max_age_hours: int = 2) -> list[dict[str, Any]]:
        """获取所有未完成的任务"""
        return self._require_adapter().get_pending_tasks(max_age_hours)

    def get_pending_tasks_with_filter(
        self, max_age_hours: int = 2, status_filter: list[TaskStatus] | None = None
    ) -> list[dict[str, Any]]:
        """获取符合条件的未完成任务"""
        pending = self.get_pending_tasks(max_age_hours)
        if status_filter is None:
            return pending

        status_values = [s.value for s in status_filter]
        return [task for task in pending if task.get("status") in status_values]

    def recover_task(self, task_id: str) -> bool:
        """恢复单个原生 PENDING 任务。"""
        return self._require_adapter().recover_task(task_id)

    def recover_all_pending_tasks(self, max_age_hours: int = 2) -> list[str]:
        """恢复所有原生 PENDING 任务。"""
        return self._require_adapter().recover_pending_tasks(max_age_hours)

    # ==================== 状态更新 ====================
    def update_task_status(self, task_id: str, status: TaskStatus) -> bool:
        """更新任务状态"""
        return self.lifecycle_service.update_task_status(task_id, status)

    # ==================== 回调管理 ====================
    def set_task_callback(self, task_id: str, callback_url: str) -> bool:
        """设置任务回调URL"""
        return self.lifecycle_service.set_callback(task_id, callback_url)

    # ==================== 快照管理 ====================
    def export_task_snapshot(self, task_id: str) -> dict[str, Any] | None:
        """导出任务快照"""
        return self.lifecycle_service.export_task_snapshot(task_id)

    def import_task_snapshot(self, snapshot: dict[str, Any]) -> str:
        """导入任务快照"""
        return self.lifecycle_service.import_task_snapshot(snapshot)

    # ==================== 服务关闭 ====================
    def shutdown(self, close_pipelines: bool = True):
        """关闭服务"""
        self.lifecycle_service.shutdown(close_pipelines)

    # ==================== 缓存配置 ====================
    def set_max_cache_size(self, size: int):
        """设置最大缓存大小"""
        self.max_cache_size = size
        self.workflow_registry.set_max_cache_size(size)

    # ==================== 批次操作 ====================
    def update_task_batch(self, task_id: str, batch_id: str) -> bool:
        """更新任务的批次ID"""

        def updater(rec: dict[str, Any]) -> None:
            rec["batch_id"] = batch_id
            rec["updated_at"] = (
                __import__("datetime")
                .datetime.now(__import__("datetime").timezone.utc)
                .isoformat()
            )

        updated = self.repository.update_task(task_id, updater)
        if not updated:
            warning(f"更新批次ID时未找到任务: {task_id}")
        return updated

    def get_tasks_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        """根据批次ID获取所有任务"""
        tasks = [
            task
            for task in self._require_adapter().list_task_details()
            if task.get("batch_id") == batch_id
        ]
        tasks.sort(key=lambda task: task.get("batch_index", 0))
        debug(f"获取到 {len(tasks)} 个批次任务: batch_id={batch_id}")
        return tasks
