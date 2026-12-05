"""任务记录存储实现。

默认实现为进程内内存存储，不依赖 Redis 等可选基础设施。
Redis 等外部存储通过 :class:`penshot.engine.ports.task.TaskStorePort`
由装配层注入。
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from threading import RLock
from typing import Any


class InMemoryTaskStore:
    """线程安全的内存任务存储。"""

    use_redis = False
    redis = None
    redis_client = None

    def __init__(self, task_ttl_seconds: int = 86400):
        self.task_ttl_seconds = task_ttl_seconds
        self._lock = RLock()
        self._local_tasks: dict[str, dict[str, Any]] = {}
        self._local_raw_configs: dict[str, Any] = {}
        # 每个任务一把更新锁，保证“读-改-写”在进程内串行，避免并发进度更新互相覆盖
        self._update_locks: dict[str, RLock] = {}

    def redis_key(self, task_id: str) -> str:
        """保持与 Redis 后端一致的键格式，便于运维排查。"""
        return f"penshot:tasks:data:{task_id}"

    def redis_tasks_set_key(self) -> str:
        """保持与 Redis 后端一致的任务集合键。"""
        return "penshot:tasks:ids"

    def create_task(
        self, task_id: str, record: dict[str, Any], raw_config: Any = None
    ) -> None:
        with self._lock:
            self._local_raw_configs[task_id] = raw_config
            if task_id in self._local_tasks:
                raise ValueError(f"task_id already exists: {task_id}")
            self._local_tasks[task_id] = record

    def read_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._local_tasks.get(task_id)
            return copy.deepcopy(record) if record is not None else None

    def write_task(self, task_id: str, record: dict[str, Any]) -> bool:
        with self._lock:
            if task_id not in self._local_tasks:
                return False
            self._local_tasks[task_id] = record
            return True

    def _get_update_lock(self, task_id: str) -> RLock:
        """获取指定任务的更新锁（不存在时创建）。"""
        with self._lock:
            lock = self._update_locks.get(task_id)
            if lock is None:
                lock = RLock()
                self._update_locks[task_id] = lock
            return lock

    def update_task(
        self, task_id: str, updater: Callable[[dict[str, Any]], None]
    ) -> bool:
        # 读-改-写整体加锁，避免并发进度更新互相覆盖
        with self._get_update_lock(task_id):
            record = self.read_task(task_id)
            if not record:
                return False
            updater(record)
            return self.write_task(task_id, record)

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            if task_id not in self._local_tasks:
                return False
            self._local_tasks.pop(task_id, None)
            self._local_raw_configs.pop(task_id, None)
            self._update_locks.pop(task_id, None)
            return True

    def list_task_ids(self) -> list[str]:
        with self._lock:
            return list(self._local_tasks.keys())

    def get_raw_config(self, task_id: str) -> Any:
        with self._lock:
            return self._local_raw_configs.get(task_id)

    def import_snapshot(self, snapshot: dict[str, Any]) -> str:
        task_id = snapshot.get("task_id")
        if not task_id:
            raise ValueError("snapshot must contain task_id")
        self.create_task(task_id, snapshot, raw_config=None)
        return task_id


__all__ = ["InMemoryTaskStore"]
