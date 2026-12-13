"""任务执行端口协议。

任务状态、队列、存储与恢复由外部任务运行时统一管理；PenShot 只定义
业务工作流工厂与公开 SDK 所需的任务运行时契约。NeoTask 是默认实现，
但不是公共 SDK 的编译期依赖。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from penshot.core.domain.tasks import ProcessingStatus, TaskPriority, TaskResponse

# 任务记录默认 TTL：30 天。SDK 与 NeoTask 适配器统一引用，避免多处漂移
DEFAULT_TASK_TTL_SECONDS = 30 * 86400


@runtime_checkable
class WorkflowFactoryPort(Protocol):
    """按任务创建可执行工作流的工厂端口。"""

    def __call__(self, script_id: str, task_id: str, config: Any | None = None) -> Any:
        """创建并返回工作流实例。"""


@runtime_checkable
class TaskRuntimePort(Protocol):
    """公开 SDK 依赖的任务运行时契约。

    实现方负责排队、并发、取消、状态、等待与关闭；PenShot 只负责
    业务参数装配和结果映射。NeoTask 适配器是社区默认实现，其他运行时
    可通过 ``PenshotFunction(task_runtime=...)`` 注入。
    """

    def submit(
        self,
        script: str,
        script_id: str | None = None,
        style: Any = None,
        config: Any = None,
        language: Any = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback: Callable[[TaskResponse], Any] | None = None,
        callback_url: str | None = None,
        asset_manifest: dict[str, Any] | None = None,
        batch_id: str | None = None,
        batch_index: int | None = None,
    ) -> tuple[str, str]:
        """提交任务并立即返回 ``(script_id, task_id)``。"""
        ...

    def get_status(self, task_id: str) -> ProcessingStatus | None:
        """读取任务状态；任务不存在时返回 None。"""
        ...

    def get_result(self, task_id: str) -> TaskResponse | None:
        """读取任务结果；任务未完成或不存在时返回 None。"""
        ...

    def wait_for_result(self, task_id: str, timeout: float = 300) -> TaskResponse:
        """同步等待任务终态。"""
        ...

    async def wait_for_result_async(
        self, task_id: str, timeout: float = 300, poll_interval: float = 0.5
    ) -> TaskResponse:
        """异步等待任务终态。"""
        ...

    def cancel(self, task_id: str) -> bool:
        """取消任务；任务不存在或不可取消时返回 False。"""
        ...

    def batch(
        self,
        scripts: list[str],
        config: Any = None,
        language: Any = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 600,
        callback_url: str | None = None,
        asset_manifests: list[dict[str, Any] | None] | None = None,
    ) -> list[TaskResponse]:
        """批量提交并同步等待全部完成。"""
        ...

    async def batch_async(
        self,
        scripts: list[str],
        config: Any = None,
        language: Any = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        timeout: float = 600,
        callback_url: str | None = None,
        max_concurrent: int = 5,
        asset_manifests: list[dict[str, Any] | None] | None = None,
    ) -> list[TaskResponse]:
        """批量提交并异步等待全部完成。"""
        ...

    def get_queue_status(self) -> dict[str, Any]:
        """读取队列状态。"""
        ...

    def get_stats(self) -> dict[str, Any]:
        """读取运行时统计信息。"""
        ...

    def set_max_concurrent(self, max_concurrent: int) -> None:
        """动态调整最大并发数。"""
        ...

    async def shutdown(
        self, wait_for_completion: bool = True, timeout: float = 30
    ) -> None:
        """关闭任务运行时。"""
        ...


__all__ = [
    "DEFAULT_TASK_TTL_SECONDS",
    "TaskRuntimePort",
    "WorkflowFactoryPort",
]
