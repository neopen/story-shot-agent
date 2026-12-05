"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: neotask_adapter.py
@Description: NeoTask 任务队列与 PenShot 生命周期投影适配层
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from concurrent.futures import Future
from datetime import datetime, timezone
from threading import RLock
from typing import Any

from neotask import (
    StorageType,
    TaskNotFoundError,
    TaskPool,
    TaskPoolConfig,
    report_failure,
    report_progress,
)
from neotask import (
    TaskPriority as NeoTaskPriority,
)
from neotask import (
    TaskStatus as NeoTaskStatus,
)
from neotask import (
    TimeoutError as NeoTaskTimeoutError,
)

from penshot.config.shot_config import ShotConfig
from penshot.harness.lifecycle.task_models import (
    TaskPriority,
    TaskResponse,
    TaskStage,
    TaskStatus,
)
from penshot.logger import debug, error, info, warning
from penshot.utils.log_utils import print_log_exception
from penshot.utils.obj_utils import dict_to_obj, obj_to_dict

_STATUS_MAP = {
    NeoTaskStatus.PENDING: TaskStatus.PENDING,
    NeoTaskStatus.SCHEDULED: TaskStatus.PENDING,
    NeoTaskStatus.RUNNING: TaskStatus.PROCESSING,
    NeoTaskStatus.WAITING: TaskStatus.PROCESSING,
    NeoTaskStatus.SUCCESS: TaskStatus.SUCCESS,
    NeoTaskStatus.FAILED: TaskStatus.FAILED,
    NeoTaskStatus.CANCELLED: TaskStatus.CANCELLED,
}
_PRIORITY_MAP = {
    TaskPriority.LOW: NeoTaskPriority.LOW,
    TaskPriority.NORMAL: NeoTaskPriority.NORMAL,
    TaskPriority.HIGH: NeoTaskPriority.HIGH,
    TaskPriority.CRITICAL: NeoTaskPriority.CRITICAL,
}
_REVERSE_PRIORITY_MAP = {value: key for key, value in _PRIORITY_MAP.items()}


def map_task_status(status: Any) -> TaskStatus:
    """将 NeoTask 原生状态映射为 PenShot 兼容状态。"""
    try:
        native = NeoTaskStatus(status)
    except ValueError:
        return TaskStatus.UNKNOWN
    return _STATUS_MAP[native]


def map_task_priority(priority: TaskPriority) -> NeoTaskPriority:
    """将 PenShot 的 1..4 优先级映射为 NeoTask 的 0..3。"""
    return _PRIORITY_MAP[priority]


def map_native_progress(progress: float | None) -> float:
    """将 NeoTask 的 0..1 进度映射为旧接口的 0..100。"""
    return round(max(0.0, min(1.0, progress or 0.0)) * 100, 3)


def _parse_datetime(value: Any) -> datetime | None:
    """解析任务时间字段。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


class NeoTaskAdapter:
    """用 NeoTask 管理队列和执行，保留 PenShot 阶段与回调投影。"""

    def __init__(
        self,
        task_manager: Any,
        max_concurrent: int = 10,
        queue_size: int = 1000,
        task_ttl_seconds: int = 86400,
        storage_type: str = "memory",
        sqlite_path: str = "data/neotask.db",
    ) -> None:
        self.task_manager = task_manager
        self.lifecycle_service = task_manager.lifecycle_service
        self.max_concurrent = max_concurrent
        self._queue_max_size = queue_size
        self._task_ttl_seconds = task_ttl_seconds
        self._progress_lock = RLock()
        self._progress_queues: dict[
            str, tuple[asyncio.Queue, asyncio.AbstractEventLoop]
        ] = {}
        self._pending_progress: dict[str, tuple[float, str]] = {}
        self._watchers: set[Future[Any]] = set()
        self._peak_queue_size = 0
        self._closed = False

        config = TaskPoolConfig(
            storage_type=StorageType.coerce(storage_type),
            sqlite_path=sqlite_path,
            worker_concurrency=max_concurrent,
            queue_max_size=queue_size,
            max_retries=0,
            enable_checkpoint=False,
            enable_heartbeat=False,
            enable_reclaimer=False,
            running_persist_delay=0,
            progress_flush_interval=0,
            progress_flush_batch_interval=0,
        )
        self.pool = TaskPool(executor=self._execute, config=config)
        self.pool.start()
        self._loop = self.pool._loop
        if self._loop is None:
            raise RuntimeError("NeoTask 事件循环未启动")
        task_manager.set_adapter(self)
        info(f"NeoTask 适配层已启动，最大并发: {max_concurrent}")

    def submit(
        self,
        task_id: str,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback: Callable | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        """提交已创建的任务，并注册原生终态等待者。"""
        if self._closed:
            raise RuntimeError("任务工厂正在关闭")
        projection = self.lifecycle_service.get_task(task_id)
        native = self.pool.get_task(task_id)
        if projection is None and native is None:
            warning(f"任务不存在，无法提交: {task_id}")
            return False
        if native is not None:
            warning(f"NeoTask 任务已存在，跳过重复提交: {task_id}")
            return False

        source = projection or {}
        data = {
            **(metadata or {}),
            "task_id": task_id,
            "script_id": source.get("script_id"),
            "script": source.get("script", ""),
            "config": obj_to_dict(source.get("config") or {}),
            "asset_manifest": source.get("asset_manifest"),
            "callback_url": source.get("callback_url"),
            "created_at": source.get("created_at"),
        }
        try:
            self.pool.submit(
                data,
                task_id=task_id,
                priority=map_task_priority(priority),
                ttl=self._task_ttl_seconds,
            )
        except Exception as exc:
            self.lifecycle_service.fail_task(task_id, str(exc))
            raise

        self._peak_queue_size = max(
            self._peak_queue_size, self.get_queue_status()["queue_length"]
        )
        if callback is None:
            return True
        try:
            watcher = asyncio.run_coroutine_threadsafe(
                self._wait_and_notify(task_id, callback), self._loop
            )
        except Exception as exc:
            error(f"注册 NeoTask 终态回调失败: {task_id}, error={exc}")
            return True
        with self._progress_lock:
            self._watchers.add(watcher)
        watcher.add_done_callback(self._watcher_done)
        return True

    async def submit_task(
        self,
        task_id: str,
        priority: TaskPriority = TaskPriority.NORMAL,
        callback: Callable | None = None,
        metadata: dict | None = None,
    ) -> bool:
        """兼容旧处理器异步提交接口。"""
        return await asyncio.to_thread(
            self.submit, task_id, priority, callback, metadata
        )

    def _watcher_done(self, watcher: Future[Any]) -> None:
        """清理终态等待者并暴露未被捕获的 watcher 异常。"""
        with self._progress_lock:
            self._watchers.discard(watcher)
        if watcher.cancelled():
            return
        exc = watcher.exception()
        if exc is not None:
            error(f"NeoTask 终态等待者异常: {exc}")

    async def _wait_and_notify(self, task_id: str, callback: Callable) -> None:
        """轮询原生终态后触发 PenShot 回调。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._task_ttl_seconds
        terminal_statuses = {"success", "failed", "cancelled"}
        while True:
            native = await self.pool.get_result_async(task_id)
            if native is not None and native.get("status") in terminal_statuses:
                break
            if loop.time() >= deadline:
                warning(f"任务终态回调等待超时: {task_id}")
                return
            await asyncio.sleep(0.1)

        response = self._response_from_native(task_id, native)
        try:
            result = callback(task_id, response)
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:
            error(f"任务回调执行失败: {task_id}, 错误: {exc}")
            print_log_exception()

    async def _execute(self, data: dict[str, Any]) -> dict[str, Any]:
        """执行 PenShot 工作流并桥接同步阶段进度。"""
        task_id = data["task_id"]
        if self.lifecycle_service.get_task(task_id) is None:
            self.lifecycle_service.restore_task_projection(
                task_id, data, data.get("created_at")
            )
        projection = self.lifecycle_service.get_task(task_id) or {}
        script = projection.get("script", data.get("script", ""))
        config_data = projection.get("config", data.get("config"))
        config = dict_to_obj(config_data, ShotConfig) if config_data else ShotConfig()
        progress_queue: asyncio.Queue = asyncio.Queue()
        progress_loop = asyncio.get_running_loop()
        with self._progress_lock:
            self._progress_queues[task_id] = (progress_queue, progress_loop)
            pending = self._pending_progress.pop(task_id, None)
        if pending is not None:
            progress_queue.put_nowait(pending)
        consumer = asyncio.create_task(self._consume_progress(progress_queue))

        try:
            self.lifecycle_service.update_progress(task_id, TaskStage.INIT, 0)
            await report_progress(0, TaskStage.INIT.code)
            workflow = self.task_manager.get_workflow(
                self.task_manager,
                projection.get("script_id", data.get("script_id")),
                task_id,
                config,
            )
            self.lifecycle_service.update_progress(task_id, TaskStage.PROCESSING, 10)
            await report_progress(0.1, TaskStage.PROCESSING.code)
            self.lifecycle_service.update_progress(task_id, TaskStage.PARSING_START, 0)
            result = await workflow.run_process(
                script,
                config,
                asset_manifest=projection.get(
                    "asset_manifest", data.get("asset_manifest")
                ),
            )
            # 对外结果默认精简 FilmPlan 的阶段全量转储，避免响应与落库体积过大
            from penshot.engine.community.workflow.workflow_film_plan import (
                slim_result_data,
            )

            result = slim_result_data(result)
            await progress_queue.join()
            self.lifecycle_service.update_progress(task_id, TaskStage.COMPLETE, 100)
            response = self._build_response(task_id, result)
            self.lifecycle_service.complete_task(task_id, result)
            if not response.success:
                report_failure("workflow_failed", response.error or "任务执行失败")
            return response.to_dict()
        except asyncio.CancelledError:
            self.lifecycle_service.cancel_task(task_id, "任务被取消")
            raise
        except Exception as exc:
            error(f"任务处理失败: {task_id}, 错误: {exc}")
            print_log_exception()
            self.lifecycle_service.update_progress(
                task_id,
                TaskStage.ERROR_HANDLING,
                0,
                {"error": str(exc)},
            )
            self.lifecycle_service.fail_task(task_id, str(exc))
            raise
        finally:
            consumer.cancel()
            try:
                await consumer
            except asyncio.CancelledError:
                pass
            with self._progress_lock:
                self._progress_queues.pop(task_id, None)
                self._pending_progress.pop(task_id, None)

    async def _consume_progress(self, queue: asyncio.Queue) -> None:
        """将同步节点进度顺序写入 NeoTask。"""
        while True:
            progress, stage = await queue.get()
            try:
                await report_progress(progress / 100, stage)
            except Exception as exc:
                debug(f"NeoTask 进度上报失败: {exc}")
            finally:
                queue.task_done()

    def publish_progress(self, task_id: str, progress: float, stage: str) -> None:
        """接收同步节点进度，不阻塞工作线程。"""
        value = (max(0.0, min(100.0, progress)), stage)
        with self._progress_lock:
            registered = self._progress_queues.get(task_id)
            if registered is None:
                self._pending_progress[task_id] = value
                return
            queue, loop = registered
        loop.call_soon_threadsafe(queue.put_nowait, value)

    def _build_response(self, task_id: str, result: dict[str, Any]) -> TaskResponse:
        """将工作流结果转换为兼容响应。"""
        projection = self.lifecycle_service.get_task(task_id) or {}
        created_at = _parse_datetime(projection.get("created_at"))
        completed_at = datetime.now(timezone.utc)
        processing_time = None
        if created_at is not None:
            processing_time = int((completed_at - created_at).total_seconds() * 1000)
        success = bool(result.get("success", False))
        return TaskResponse(
            task_id=task_id,
            success=success,
            status=TaskStatus.SUCCESS if success else TaskStatus.FAILED,
            data=result.get("data"),
            error=result.get("error"),
            processing_time_ms=processing_time,
            created_at=created_at,
            completed_at=completed_at,
        )

    def _merge_native(
        self, task_id: str, native: dict[str, Any]
    ) -> dict[str, Any] | None:
        """叠加原生任务与阶段投影，不访问事件循环。"""
        projection = self.lifecycle_service.get_task(task_id) or {}
        task = {**projection, **native}
        native_data = native.get("data")
        if isinstance(native_data, str) and native_data:
            try:
                native_data = json.loads(native_data)
            except ValueError:
                native_data = None
        if isinstance(native_data, dict):
            for key in ("batch_id", "batch_index"):
                if key in native_data:
                    task[key] = native_data[key]
        native_status = map_task_status(native.get("status"))
        task["status"] = native_status.value
        task["native_status"] = native.get("status")
        task["progress"] = map_native_progress(native.get("progress"))
        task["priority_name"] = _REVERSE_PRIORITY_MAP.get(
            NeoTaskPriority.from_value(native.get("priority", 2)),
            TaskPriority.NORMAL,
        ).name
        native_result = native.get("result")
        if isinstance(native_result, str) and native_result:
            try:
                native_result = json.loads(native_result)
            except ValueError:
                pass
        if native_result:
            task["native_result"] = native_result
            task["result"] = native_result
        task["error"] = (
            projection.get("error")
            if native.get("failure_reason") == "workflow_failed"
            and projection.get("error")
            else native.get("error") or projection.get("error")
        )
        task["completed_at"] = native.get("completed_at") or projection.get(
            "completed_at"
        )
        task["updated_at"] = (
            task["completed_at"]
            or native.get("started_at")
            or native.get("created_at")
            or projection.get("updated_at")
        )
        return task

    def _response_from_native(
        self, task_id: str, native: dict[str, Any] | None
    ) -> TaskResponse:
        """从原生终态与阶段投影构建响应。"""
        task = self._merge_native(task_id, native) if native else None
        if task is None:
            return TaskResponse(
                task_id=task_id,
                success=False,
                status=TaskStatus.NOT_FOUND,
                error=f"任务不存在: {task_id}",
            )
        status = TaskStatus(task["status"])
        result = task.get("result") or {}
        data = result.get("data") if isinstance(result, dict) else None
        return TaskResponse(
            task_id=task_id,
            success=status == TaskStatus.SUCCESS,
            status=status,
            data=data,
            error=task.get("error"),
            processing_time_ms=native.get("duration_ms"),
            created_at=_parse_datetime(task.get("created_at")),
            completed_at=_parse_datetime(task.get("completed_at")),
        )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """读取 NeoTask 原生任务并叠加 PenShot 阶段投影。"""
        native = self.pool.get_task(task_id)
        return self._merge_native(task_id, native) if native else None

    def task_exists(self, task_id: str) -> bool:
        """判断原生任务是否已经存在。"""
        return self.pool.task_exists(task_id)

    def list_task_details(
        self, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        """分页读取原生任务并叠加 PenShot 阶段投影。"""
        tasks = []
        while limit is None or len(tasks) < limit:
            page_size = 100 if limit is None else min(100, limit - len(tasks))
            batch = self.pool.list_tasks(limit=page_size, offset=offset)
            tasks.extend(
                merged
                for item in batch
                if (merged := self._merge_native(item["task_id"], item)) is not None
            )
            if len(batch) < page_size:
                break
            offset += len(batch)
        return tasks

    def get_result(self, task_id: str) -> TaskResponse | None:
        """读取兼容任务响应。"""
        native = self.pool.get_result(task_id)
        return self._response_from_native(task_id, native)

    def list_tasks(self) -> list[str]:
        """分页读取全部原生任务 ID。"""
        task_ids: list[str] = []
        offset = 0
        while True:
            batch = self.pool.list_tasks(limit=100, offset=offset)
            task_ids.extend(task["task_id"] for task in batch)
            if len(batch) < 100:
                return task_ids
            offset += len(batch)

    def cancel_task(self, task_id: str) -> bool:
        """取消排队或执行中的原生任务。"""
        cancelled = self.pool.cancel(task_id)
        if cancelled:
            self.lifecycle_service.cancel_task(task_id, "任务被取消")
        return cancelled

    def delete_task(self, task_id: str, cleanup_workflow: bool = True) -> bool:
        """删除原生任务与阶段投影。"""
        if not self.pool.task_exists(task_id):
            return False
        self.pool.delete(task_id)
        return self.lifecycle_service.delete_task(task_id, cleanup_workflow)

    def wait_for_result(self, task_id: str, timeout: float = 300) -> TaskResponse:
        """同步等待并翻译原生异常。"""
        try:
            self.pool.wait_for_result(task_id, timeout)
        except TaskNotFoundError:
            return TaskResponse(
                task_id,
                False,
                TaskStatus.NOT_FOUND,
                error=f"任务不存在: {task_id}",
            )
        except NeoTaskTimeoutError:
            return TaskResponse(
                task_id,
                False,
                TaskStatus.TIMEOUT,
                error=f"等待超时 ({timeout}秒)",
            )
        except Exception as exc:
            task = self.get_task(task_id)
            status = TaskStatus(task["status"]) if task else TaskStatus.FAILED
            return TaskResponse(
                task_id,
                False,
                status,
                error=str(exc),
            )
        return self._response_from_native(task_id, self.pool.get_result(task_id))

    async def wait_for_result_async(
        self,
        task_id: str,
        timeout: float = 300,
        poll_interval: float = 0.5,
    ) -> TaskResponse:
        """异步等待并翻译原生异常。"""
        try:
            await self.pool.wait_for_result_async(task_id, timeout)
        except TaskNotFoundError:
            return TaskResponse(
                task_id,
                False,
                TaskStatus.NOT_FOUND,
                error=f"任务不存在: {task_id}",
            )
        except NeoTaskTimeoutError:
            return TaskResponse(
                task_id,
                False,
                TaskStatus.TIMEOUT,
                error=f"等待超时 ({timeout}秒)",
            )
        except Exception as exc:
            native = await self.pool.get_result_async(task_id)
            response = self._response_from_native(task_id, native)
            response.success = False
            if not response.error:
                response.error = str(exc)
            return response
        native = await self.pool.get_result_async(task_id)
        return self._response_from_native(task_id, native)

    def get_pending_tasks(self, max_age_hours: int = 2) -> list[dict[str, Any]]:
        """仅返回年龄范围内的原生 PENDING 任务。"""
        cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
        tasks = []
        offset = 0
        while True:
            batch = self.pool.list_tasks(
                status=NeoTaskStatus.PENDING, limit=100, offset=offset
            )
            for task in batch:
                created_at = _parse_datetime(task.get("created_at"))
                if created_at is not None and created_at.timestamp() >= cutoff:
                    tasks.append(self.get_task(task["task_id"]))
            if len(batch) < 100:
                break
            offset += len(batch)
        return [task for task in tasks if task is not None]

    def recover_task(self, task_id: str) -> bool:
        """仅重新入队年龄范围内的原生 PENDING 任务。"""
        pending_ids = {
            task["task_id"] for task in self.get_pending_tasks(max_age_hours=2)
        }
        return task_id in pending_ids and self.pool.retry(task_id)

    def recover_pending_tasks(self, max_age_hours: int = 2) -> list[str]:
        """仅重新入队原生 PENDING 任务，不重置运行或终态。"""
        recovered = [
            task["task_id"]
            for task in self.get_pending_tasks(max_age_hours)
            if self.pool.retry(task["task_id"])
        ]
        if recovered:
            info(f"NeoTask 已恢复 {len(recovered)} 个待执行任务")
        return recovered

    def get_queue_status(self) -> dict[str, Any]:
        """返回兼容队列状态。"""
        stats = self.pool.get_stats()
        self._peak_queue_size = max(self._peak_queue_size, stats["queue_size"])
        return {
            "queue_length": stats["queue_size"],
            # 排队等待数直接取调度队列长度：NeoTask 的 lifecycle pending
            # 在暂停/调度切换窗口内可能短暂为 0，与真实队列长度不一致。
            "queue_waiting": stats["queue_size"],
            "active_tasks": stats["running"],
            "max_concurrent": self.max_concurrent,
            "queue_max_size": self._queue_max_size,
            "queue_usage_percent": (
                stats["queue_size"] / self._queue_max_size * 100
                if self._queue_max_size > 0
                else 0
            ),
        }

    def get_stats(self) -> dict[str, Any]:
        """暴露 NeoTask 原生统计并保留旧汇总字段。"""
        native = self.pool.get_stats()
        # lifecycle 聚合在暂停/调度窗口内可能滞后；metrics 计数器才是
        # 提交量、完成量等累计值的权威来源，缺失时回退到原生聚合字段。
        metrics = native.get("metrics") or {}
        return {
            "total_submitted": metrics.get("total_submitted", native["total"]),
            "total_completed": metrics.get(
                "total_completed", native["completed_count"]
            ),
            "total_failed": metrics.get("total_failed", native["failed_count"]),
            "total_cancelled": metrics.get("total_cancelled", native["cancelled"]),
            "peak_queue_size": self._peak_queue_size,
            "avg_wait_time_ms": 0.0,
            "queue_status": self.get_queue_status(),
            "active_tasks_detail": {},
            "native": native,
        }

    def set_max_concurrent(self, max_concurrent: int) -> None:
        """NeoTask 不支持运行中动态调整并发。"""
        if max_concurrent == self.max_concurrent:
            return
        raise NotImplementedError("NeoTask 不支持动态调整 worker_concurrency")

    async def shutdown(
        self, wait_for_completion: bool = True, timeout: float = 30
    ) -> None:
        """排空终态回调后关闭 NeoTask。"""
        self._closed = True
        await asyncio.to_thread(
            self.pool.shutdown, graceful=wait_for_completion, timeout=timeout
        )
        if self._watchers:
            await asyncio.wait(tuple(self._watchers), timeout=timeout)
        self._progress_queues.clear()
        self._pending_progress.clear()
        info("NeoTask 适配层已关闭")
