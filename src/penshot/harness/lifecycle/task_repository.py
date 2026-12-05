"""任务记录仓储门面。

仓储只负责把读写委托给 ``TaskStorePort`` 实现，不承载业务状态机，
也不在模块加载期依赖任何外部存储驱动。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from penshot.engine.ports.task import TaskStorePort

from .task_store import InMemoryTaskStore


class TaskRepository:
    """负责任务记录的底层读写，不处理业务状态机。"""

    def __init__(
        self,
        task_ttl_seconds: int = 86400,
        store: TaskStorePort | None = None,
    ):
        self.task_ttl_seconds = task_ttl_seconds
        self._store: TaskStorePort = store or InMemoryTaskStore(
            task_ttl_seconds=task_ttl_seconds
        )
        # 兼容既有读取方：从实际后端暴露连接状态，但不在此处建立连接
        self.use_redis = bool(getattr(self._store, "use_redis", False))
        self.redis_client = getattr(self._store, "redis_client", None)
        self.redis = getattr(self._store, "redis", None)

    @property
    def store(self) -> TaskStorePort:
        """当前装配的存储后端。"""
        return self._store

    def redis_key(self, task_id: str) -> str:
        return self._store.redis_key(task_id)  # type: ignore[attr-defined]

    def redis_tasks_set_key(self) -> str:
        return self._store.redis_tasks_set_key()  # type: ignore[attr-defined]

    def create_task(
        self, task_id: str, record: dict[str, Any], raw_config: Any = None
    ) -> None:
        self._store.create_task(task_id, record, raw_config=raw_config)

    def read_task(self, task_id: str) -> dict[str, Any] | None:
        return self._store.read_task(task_id)

    def write_task(self, task_id: str, record: dict[str, Any]) -> bool:
        return self._store.write_task(task_id, record)

    def update_task(
        self, task_id: str, updater: Callable[[dict[str, Any]], None]
    ) -> bool:
        return self._store.update_task(task_id, updater)

    def delete_task(self, task_id: str) -> bool:
        return self._store.delete_task(task_id)

    def list_task_ids(self) -> list[str]:
        return self._store.list_task_ids()

    def get_raw_config(self, task_id: str) -> Any:
        return self._store.get_raw_config(task_id)

    def import_snapshot(self, snapshot: dict[str, Any]) -> str:
        return self._store.import_snapshot(snapshot)


__all__ = ["TaskRepository"]
