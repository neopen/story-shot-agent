"""Redis 任务记录存储（可选后端）。

仅在显式装配时导入 ``redis`` 驱动；连接失败由装配层回退到
``InMemoryTaskStore``，不阻塞 PenShot 核心路径。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from threading import RLock
from typing import Any

from penshot.logger import debug, error, warning
from penshot.utils.obj_utils import obj_to_dict


class RedisTaskStore:
    """基于 Redis 的任务记录存储。"""

    use_redis = True

    def __init__(self, task_ttl_seconds: int = 86400):
        # redis 属于可选依赖，延迟到实际装配 Redis 后端时导入
        from penshot.utils.redis_utils import RedisClient

        self.task_ttl_seconds = task_ttl_seconds
        self._lock = RLock()
        # 原始配置只保存在本进程内存中（不参与 Redis 序列化），
        # 供工作流缓存复用/清理使用。
        self._local_raw_configs: dict[str, Any] = {}
        self._update_locks: dict[str, RLock] = {}
        self.redis_client = RedisClient()
        self.redis = self.redis_client.get_client()

    def redis_key(self, task_id: str) -> str:
        return f"penshot:tasks:data:{task_id}"

    def redis_tasks_set_key(self) -> str:
        return "penshot:tasks:ids"

    def create_task(
        self, task_id: str, record: dict[str, Any], raw_config: Any = None
    ) -> None:
        with self._lock:
            self._local_raw_configs[task_id] = raw_config

        key = self.redis_key(task_id)
        payload = json.dumps(obj_to_dict(record), ensure_ascii=False)
        if self.task_ttl_seconds < 1:
            self.redis.set(key, payload)
            self.redis.sadd(self.redis_tasks_set_key(), task_id)
        else:
            # 使用 set(key, payload, ex=ttl) 代替已弃用的 setex
            self.redis.set(key, payload, ex=self.task_ttl_seconds)
            self.redis.sadd(self.redis_tasks_set_key(), task_id)
            self.redis.expire(self.redis_tasks_set_key(), self.task_ttl_seconds * 2)

    def read_task(self, task_id: str) -> dict[str, Any] | None:
        raw = self.redis.get(self.redis_key(task_id))
        if not raw:
            debug(f"Redis 中未找到任务: {task_id}")
            return None
        try:
            return json.loads(raw)
        except Exception as exc:
            warning(f"Redis 数据反序列化失败: task_id={task_id}, error={exc}")
            return None

    def write_task(self, task_id: str, record: dict[str, Any]) -> bool:
        try:
            key = self.redis_key(task_id)
            payload = json.dumps(obj_to_dict(record), ensure_ascii=False)
            if self.task_ttl_seconds < 1:
                self.redis.set(key, payload)
            else:
                self.redis.set(key, payload, ex=self.task_ttl_seconds)
            return True
        except Exception as exc:
            error(f"写入 Redis 任务失败: task_id={task_id}, error={exc}")
            return False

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
        try:
            self.redis.delete(self.redis_key(task_id))
            self.redis.srem(self.redis_tasks_set_key(), task_id)
        except Exception as exc:
            error(f"从 Redis 删除任务失败: task_id={task_id}, error={exc}")
            return False
        with self._lock:
            self._local_raw_configs.pop(task_id, None)
            self._update_locks.pop(task_id, None)
        return True

    def list_task_ids(self) -> list[str]:
        try:
            return list(self.redis.smembers(self.redis_tasks_set_key()))
        except Exception as exc:
            error(f"从 Redis 获取任务列表失败: {exc}")
            return []

    def get_raw_config(self, task_id: str) -> Any:
        with self._lock:
            return self._local_raw_configs.get(task_id)

    def import_snapshot(self, snapshot: dict[str, Any]) -> str:
        task_id = snapshot.get("task_id")
        if not task_id:
            raise ValueError("snapshot must contain task_id")
        self.create_task(task_id, snapshot, raw_config=None)
        return task_id


__all__ = ["RedisTaskStore"]
