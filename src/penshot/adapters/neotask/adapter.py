"""NeoTask 任务执行适配层。

任务状态、队列、存储、批次与恢复统一由 NeoTask 管理；PenShot 只负责
业务工作流的创建、执行与进度阶段映射。
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Callable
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
from neotask import TaskPriority as NeoTaskPriority
from neotask import TaskStatus as NeoTaskStatus
from neotask import TimeoutError as NeoTaskTimeoutError
from neotask.core.signal import TaskSuspended

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.tasks import (
    ProcessingStatus,
    TaskPriority,
    TaskResponse,
    TaskStatus,
)
from penshot.engine.ports.human import HumanApprovalRequired
from penshot.engine.ports.task import WorkflowFactoryPort
from penshot.harness.security.ssrf import validate_callback_url
from penshot.logger import debug, error, info
from penshot.utils.hash_utils import text_to_id
from penshot.utils.log_utils import print_log_exception
from penshot.utils.obj_utils import dict_to_obj, obj_to_dict


def _coerce_processing_time_ms(value: Any) -> int | None:
    """把 NeoTask 的浮点耗时（契约类型为 number）统一为整数毫秒。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def map_task_status(status: Any) -> TaskStatus:
    """直接读取 NeoTask 原生状态值，不做二次映射。"""
    try:
        return TaskStatus(getattr(status, "value", status))
    except ValueError:
        return TaskStatus.UNKNOWN


def map_task_priority(priority: TaskPriority) -> NeoTaskPriority:
    """优先级枚举值与 NeoTask 原生值一致，直接转换。"""
    return NeoTaskPriority(priority.value)


def map_native_progress(progress: float | None) -> float:
    """将 NeoTask 的 0..1 进度映射为对外 0..100。"""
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
    """直接使用 NeoTask 管理任务，并执行 PenShot 业务工作流。"""

    def __init__(
        self,
        workflow_factory: WorkflowFactoryPort,
        max_concurrent: int = 10,
        queue_size: int = 1000,
        task_ttl_seconds: int = 86400,
        storage_type: str = "sqlite",
        sqlite_path: str = "/data/neotask.db",
        redis_url: str | None = None,
    ) -> None:
        self._workflow_factory = workflow_factory
        self.max_concurrent = max_concurrent
        self._queue_max_size = queue_size
        self._task_ttl_seconds = task_ttl_seconds
        self._progress_lock = RLock()
        self._progress_queues: dict[
            str, tuple[asyncio.Queue, asyncio.AbstractEventLoop]
        ] = {}
        self._pending_progress: dict[str, tuple[float, str]] = {}
        self._callbacks: dict[str, Callable[[TaskResponse], Any]] = {}
        self._peak_queue_size = 0
        self._closed = False

        config = TaskPoolConfig(
            storage_type=StorageType.coerce(storage_type),
            sqlite_path=sqlite_path,
            redis_url=redis_url,
            worker_concurrency=max_concurrent,
            queue_max_size=queue_size,
            # 任务级兜底重试：单次规划内部的重试由 PenShot 自行完成，
            # 这里只处理执行器异常与进程级中断后的整任务重跑。
            max_retries=1,
            retry_delay=2.0,
            # 人工审批等待上下文需要写入 checkpoint，供外部查询
            enable_checkpoint=True,
            enable_heartbeat=True,
            # 回收器的默认 task_timeout=300s 会误伤长工作流，社区版保持关闭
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
        info(f"NeoTask 任务服务已启动，最大并发: {max_concurrent}")

    # ==================== 提交 ====================

    def submit(
        self,
        script: str,
        script_id: str | None = None,
        style: Any = None,
        config: Any = None,
        asset_manifest: dict[str, Any] | None = None,
        callback_url: str | None = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        batch_id: str | None = None,
        batch_index: int | None = None,
        callback: Callable[[TaskResponse], Any] | None = None,
    ) -> tuple[str, str]:
        """创建并提交任务，立即返回 (script_id, task_id)。"""
        if self._closed:
            raise RuntimeError("任务服务正在关闭")
        if not isinstance(script, str) or not script.strip():
            raise ValueError("script must be a non-empty string")

        script_code = text_to_id(script, 3)
        script_id = script_id or f"SN{script_code}"
        task_id = (
            "TSK"
            + script_code[:6]
            + datetime.now().strftime("%y%m%d%H%M")
            + str(random.randint(1000, 9999))
        )
        if callback_url:
            # 回调地址在进入 NeoTask 前统一做 SSRF 校验
            validate_callback_url(callback_url)
        task_config = config or ShotConfig()
        if style is not None:
            task_config.default_style = getattr(style, "value", style)

        data = {
            "task_id": task_id,
            "script_id": script_id,
            "script": script,
            "config": obj_to_dict(task_config),
            "asset_manifest": asset_manifest,
            "callback_url": callback_url,
            "batch_id": batch_id,
            "batch_index": batch_index,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if callback is not None:
            self._callbacks[task_id] = callback
        try:
            self.pool.submit(
                data,
                task_id=task_id,
                priority=map_task_priority(priority),
                ttl=self._task_ttl_seconds,
                group=batch_id,
            )
        except Exception:
            self._callbacks.pop(task_id, None)
            raise

        self._peak_queue_size = max(
            self._peak_queue_size, self.get_queue_status()["queue_length"]
        )
        debug(f"任务已提交: {task_id}")
        return script_id, task_id

    async def submit_task(
        self,
        script: str,
        script_id: str | None = None,
        **kwargs: Any,
    ) -> tuple[str, str]:
        """异步兼容入口。"""
        return await asyncio.to_thread(self.submit, script, script_id, **kwargs)

    # ==================== 执行 ====================

    async def _execute(self, data: dict[str, Any]) -> dict[str, Any]:
        """执行 PenShot 工作流并把业务阶段映射为 NeoTask 进度。"""
        task_id = data["task_id"]
        script = data.get("script", "")
        config_data = data.get("config")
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
            await report_progress(0, PlanStage.PARSING_START.code)
            # 工作流构建包含 LangGraph/Agent/Checkpointer 初始化，属于同步重活；
            # 放到线程执行，避免阻塞 NeoTask 事件循环导致看门狗无法续锁。
            script_id: Any = data.get("script_id")
            workflow = await asyncio.to_thread(
                self._workflow_factory,
                script_id,
                task_id,
                config,
            )
            result = await workflow.run_process(
                script,
                config,
                asset_manifest=data.get("asset_manifest"),
            )
            # 对外结果默认精简 FilmPlan 的阶段全量转储，避免响应与落库体积过大
            from penshot.engine.community.workflow.workflow_film_plan import (
                slim_result_data,
            )

            result = slim_result_data(result)
            await progress_queue.join()
            await report_progress(1.0, PlanStage.COMPLETE.code)
            response = self._build_response(task_id, data, result)
            await self._notify(task_id, response)
            if not response.success:
                report_failure("workflow_failed", response.error or "")
            return response.to_dict()
        except asyncio.CancelledError:
            await self._notify(
                task_id,
                TaskResponse(
                    task_id=task_id,
                    success=False,
                    status=TaskStatus.CANCELLED,
                    error="任务被取消",
                ),
            )
            raise
        except HumanApprovalRequired as exc:
            # 工作流需要人工审批：把任务置为 WAITING 并释放 worker 槽位，
            # 外部 signal 到达后由 NeoTask 重新入队并重放执行。
            info(f"任务等待人工审批: {task_id}, signal={exc.signal}")
            raise TaskSuspended(exc.signal) from None
        except Exception as exc:
            error(f"任务处理失败: {task_id}, 错误: {exc}")
            print_log_exception()
            report_failure("workflow_failed", str(exc))
            await self._notify(
                task_id,
                TaskResponse(
                    task_id=task_id,
                    success=False,
                    status=TaskStatus.FAILED,
                    error=str(exc),
                ),
            )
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
        """把同步节点进度顺序写入 NeoTask。"""
        while True:
            progress, stage = await queue.get()
            try:
                await report_progress(max(0.0, min(1.0, progress / 100)), stage)
            except Exception as exc:
                debug(f"NeoTask 进度上报失败: {exc}")
            finally:
                queue.task_done()

    async def _notify(self, task_id: str, response: TaskResponse) -> None:
        """触发业务回调，失败不影响任务终态。"""
        callback = self._callbacks.pop(task_id, None)
        if callback is None:
            return
        try:
            result = callback(response)
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:
            error(f"任务回调执行失败: {task_id}, 错误: {exc}")
            print_log_exception()

    def _build_response(
        self, task_id: str, data: dict[str, Any], result: dict[str, Any]
    ) -> TaskResponse:
        """把工作流结果转换为对外任务响应。"""
        created_at = _parse_datetime(data.get("created_at"))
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

    # ==================== 进度（供工作流节点调用） ====================

    def update_progress(
        self,
        task_id: str,
        stage: Any,
        progress: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> bool:
        """接收工作流阶段进度，映射为 NeoTask 进度。"""
        stage_code = getattr(stage, "code", None) or str(stage)
        value = 0.0 if progress is None else max(0.0, min(100.0, progress))
        self._publish(task_id, value, stage_code)
        return True

    def complete_stage(
        self, task_id: str, stage: Any, result: dict[str, Any] | None = None
    ) -> bool:
        """标记阶段完成；阶段历史由 NeoTask 进度消息承载。"""
        stage_code = getattr(stage, "code", None) or str(stage)
        self._publish(task_id, 100.0, stage_code)
        return True

    def update_task_status(self, task_id: str, status: Any) -> bool:
        """状态由 NeoTask 维护，此方法仅保持工作流调用兼容。"""
        return True

    def _publish(self, task_id: str, progress: float, stage: str) -> None:
        """把同步进度放入队列，不阻塞工作线程。"""
        value = (progress, stage)
        with self._progress_lock:
            registered = self._progress_queues.get(task_id)
            if registered is None:
                self._pending_progress[task_id] = value
                return
            queue, loop = registered
        loop.call_soon_threadsafe(queue.put_nowait, value)

    # ==================== 查询 ====================

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """读取 NeoTask 原生任务并补充业务字段。"""
        native = self.pool.get_task(task_id)
        return self._merge_native(native) if native else None

    def _merge_native(self, native: dict[str, Any]) -> dict[str, Any]:
        """把原生任务与业务载荷合并为统一视图。"""
        data = native.get("data") or {}
        if isinstance(data, str) and data:
            try:
                data = json.loads(data)
            except ValueError:
                data = {}
        if not isinstance(data, dict):
            data = {}
        native_status = native.get("status")
        status = map_task_status(native_status)
        result = native.get("result")
        if isinstance(result, str) and result:
            try:
                result = json.loads(result)
            except ValueError:
                pass
        completed_at = native.get("completed_at")
        return {
            **data,
            "task_id": native.get("task_id"),
            "status": status.value,
            "native_status": getattr(native_status, "value", native_status),
            "progress": map_native_progress(native.get("progress")),
            "current_stage": native.get("progress_message") or None,
            "stage": native.get("progress_message") or None,
            "priority": native.get("priority"),
            "priority_name": (
                TaskPriority(
                    NeoTaskPriority.from_value(
                        native.get("priority", TaskPriority.NORMAL.value)
                    ).value
                ).name
            ),
            "created_at": native.get("created_at"),
            "updated_at": (
                completed_at or native.get("started_at") or native.get("created_at")
            ),
            "completed_at": completed_at,
            "result": result,
            "error": native.get("error")
            or (native.get("failure_reason") if status == TaskStatus.FAILED else None),
            "duration_ms": native.get("duration_ms"),
        }

    def task_exists(self, task_id: str) -> bool:
        """判断任务是否已经存在。"""
        return self.pool.task_exists(task_id)

    def get_status(self, task_id: str) -> ProcessingStatus | None:
        """获取任务状态。"""
        task = self.get_task(task_id)
        if not task:
            return None
        stage_code = task.get("current_stage")
        stage = PlanStage.from_code(stage_code) if stage_code else None
        try:
            status = TaskStatus(task["status"])
        except ValueError:
            status = TaskStatus.UNKNOWN
        return ProcessingStatus(
            task_id=task_id,
            status=status,
            stage=stage_code,
            stage_name=stage.name if stage else None,
            progress=task.get("progress", 0),
            created_at=_parse_datetime(task.get("created_at"))
            or datetime.now(timezone.utc),
            updated_at=_parse_datetime(task.get("updated_at"))
            or datetime.now(timezone.utc),
            error_message=task.get("error"),
            current_stage=stage_code,
        )

    def get_result(self, task_id: str) -> TaskResponse | None:
        """获取任务结果。"""
        native = self.pool.get_result(task_id)
        if not native:
            native = self.pool.get_task(task_id)
        if not native:
            return None
        return self._response_from_native(native)

    @staticmethod
    def _failure_detail(native: dict[str, Any]) -> str | None:
        """从 NeoTask failure_reason 中提取业务错误详情。"""
        reason = native.get("failure_reason") or ""
        if not isinstance(reason, str):
            return None
        if ": " in reason:
            detail = reason.split(": ", 1)[1]
            return detail or None
        return reason if reason and reason != "workflow_failed" else None

    def _response_from_native(self, native: dict[str, Any]) -> TaskResponse:
        """从原生任务构建对外响应。"""
        task = self._merge_native(native)
        try:
            status = TaskStatus(task["status"])
        except ValueError:
            status = TaskStatus.UNKNOWN
        result = task.get("result")
        detail = self._failure_detail(native)
        if isinstance(result, dict) and "success" in result:
            error = detail or result.get("error") or task.get("error")
            if isinstance(error, str) and error.startswith("workflow_failed: "):
                error = error[len("workflow_failed: ") :]
            return TaskResponse(
                task_id=task["task_id"],
                success=bool(result.get("success")),
                status=status,
                data=result.get("data"),
                error=error,
                processing_time_ms=_coerce_processing_time_ms(task.get("duration_ms")),
                created_at=_parse_datetime(task.get("created_at")),
                completed_at=_parse_datetime(task.get("completed_at")),
            )
        native_error = task.get("error")
        if isinstance(native_error, str) and native_error.startswith(
            "workflow_failed: "
        ):
            native_error = native_error[len("workflow_failed: ") :]
        return TaskResponse(
            task_id=task["task_id"],
            success=status == TaskStatus.SUCCESS,
            status=status,
            data=result if isinstance(result, dict) else None,
            error=detail or native_error,
            processing_time_ms=_coerce_processing_time_ms(task.get("duration_ms")),
            created_at=_parse_datetime(task.get("created_at")),
            completed_at=_parse_datetime(task.get("completed_at")),
        )

    def list_tasks(self) -> list[str]:
        """读取全部任务 ID。"""
        task_ids: list[str] = []
        offset = 0
        while True:
            batch = self.pool.list_tasks(limit=100, offset=offset)
            task_ids.extend(task["task_id"] for task in batch)
            if len(batch) < 100:
                return task_ids
            offset += len(batch)

    def list_task_details(
        self, limit: int | None = None, offset: int = 0
    ) -> list[dict[str, Any]]:
        """分页读取任务详情。"""
        tasks: list[dict[str, Any]] = []
        while limit is None or len(tasks) < limit:
            page_size = 100 if limit is None else min(100, limit - len(tasks))
            batch = self.pool.list_tasks(limit=page_size, offset=offset)
            tasks.extend(self._merge_native(item) for item in batch)
            if len(batch) < page_size:
                break
            offset += len(batch)
        return tasks

    def get_tasks_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        """按批次 ID 过滤任务，并按 batch_index 保持提交顺序。"""
        tasks = [
            task
            for task in self.list_task_details()
            if task.get("batch_id") == batch_id
        ]
        return sorted(tasks, key=lambda task: task.get("batch_index") or 0)

    def get_pending_tasks(self, max_age_hours: int = 2) -> list[dict[str, Any]]:
        """返回年龄范围内的 PENDING 任务。"""
        cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
        tasks: list[dict[str, Any]] = []
        offset = 0
        while True:
            batch = self.pool.list_tasks(
                status=NeoTaskStatus.PENDING, limit=100, offset=offset
            )
            for task in batch:
                created_at = _parse_datetime(task.get("created_at"))
                if created_at is not None and created_at.timestamp() >= cutoff:
                    tasks.append(self._merge_native(task))
            if len(batch) < 100:
                break
            offset += len(batch)
        return tasks

    def wait_for_result(self, task_id: str, timeout: float = 300) -> TaskResponse:
        """同步等待任务终态。"""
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
            native = self.pool.get_task(task_id)
            status = (
                map_task_status(native.get("status")) if native else TaskStatus.FAILED
            )
            return TaskResponse(task_id, False, status, error=str(exc))
        native = self.pool.get_result(task_id) or self.pool.get_task(task_id)
        if not native:
            return TaskResponse(
                task_id,
                False,
                TaskStatus.NOT_FOUND,
                error=f"任务不存在: {task_id}",
            )
        return self._response_from_native(native)

    async def wait_for_result_async(
        self,
        task_id: str,
        timeout: float = 300,
        poll_interval: float = 0.5,
    ) -> TaskResponse:
        """异步等待任务终态。"""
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
            if native is None:
                native = await self.pool.get_task_async(task_id)
            if native is None:
                return TaskResponse(task_id, False, TaskStatus.FAILED, error=str(exc))
            response = self._response_from_native(native)
            response.success = False
            if not response.error:
                response.error = str(exc)
            return response
        native = await self.pool.get_result_async(task_id)
        if native is None:
            native = await self.pool.get_task_async(task_id)
        if native is None:
            return TaskResponse(
                task_id,
                False,
                TaskStatus.NOT_FOUND,
                error=f"任务不存在: {task_id}",
            )
        return self._response_from_native(native)

    # ==================== 控制 ====================

    def cancel_task(self, task_id: str) -> bool:
        """取消排队或执行中的任务。"""
        return self.pool.cancel(task_id)

    def signal_task(self, task_id: str, payload: dict[str, Any] | None = None) -> bool:
        """向等待人工审批的任务发送恢复信号。

        Args:
            task_id: 任务 ID
            payload: 审批结果，至少包含 ``decision``

        Returns:
            信号是否被接受（任务不在 waiting 状态或已结束时返回 False）
        """
        return self.pool.signal(task_id, payload or {})

    def get_pending_approval(self, task_id: str) -> dict[str, Any] | None:
        """读取等待人工审批的上下文。

        Returns:
            ``{"signal": ..., "context": {...}}``；任务不在等待审批时返回 None
        """
        native = self.pool.get_task(task_id)
        if (
            not native
            or map_task_status(native.get("status")) is not TaskStatus.WAITING
        ):
            return None
        checkpoint = self.pool.load_checkpoint(task_id)
        if not isinstance(checkpoint, dict):
            return None
        if checkpoint.get("type") != "human_approval":
            return None
        return {
            "signal": checkpoint.get("signal"),
            "context": checkpoint.get("context") or {},
        }

    def delete_task(self, task_id: str, cleanup_workflow: bool = True) -> bool:
        """删除任务。"""
        if not self.pool.task_exists(task_id):
            return False
        self.pool.delete(task_id)
        return True

    def recover_pending_tasks(self, max_age_hours: int = 2) -> list[str]:
        """重新入队年龄范围内的 PENDING 任务。"""
        recovered = [
            task["task_id"]
            for task in self.get_pending_tasks(max_age_hours)
            if self.pool.retry(task["task_id"])
        ]
        if recovered:
            info(f"NeoTask 已恢复 {len(recovered)} 个待执行任务")
        return recovered

    def recover_task(self, task_id: str) -> bool:
        """重新入队单个 PENDING 任务。"""
        pending_ids = {
            task["task_id"] for task in self.get_pending_tasks(max_age_hours=2)
        }
        return task_id in pending_ids and self.pool.retry(task_id)

    def get_queue_status(self) -> dict[str, Any]:
        """返回队列状态。"""
        stats = self.pool.get_stats()
        self._peak_queue_size = max(self._peak_queue_size, stats["queue_size"])
        return {
            "queue_length": stats["queue_size"],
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
        """返回任务统计。"""
        native = self.pool.get_stats()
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
        """关闭 NeoTask。"""
        self._closed = True
        await asyncio.to_thread(
            self.pool.shutdown, graceful=wait_for_completion, timeout=timeout
        )
        self._progress_queues.clear()
        self._pending_progress.clear()
        self._callbacks.clear()
        info("NeoTask 任务服务已关闭")


__all__ = [
    "NeoTaskAdapter",
    "map_native_progress",
    "map_task_priority",
    "map_task_status",
]
