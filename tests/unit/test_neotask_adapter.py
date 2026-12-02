"""NeoTask 任务层适配测试。"""

from __future__ import annotations

import asyncio
import json
from threading import Event
from unittest.mock import AsyncMock

import pytest
from neotask import TaskPriority as NeoTaskPriority
from neotask import TaskStatus as NeoTaskStatus

from penshot.adapters.neotask.adapter import (
    NeoTaskAdapter,
    map_native_progress,
    map_task_priority,
    map_task_status,
)
from penshot.adapters.neotask.factory import TaskFactory
from penshot.harness.lifecycle.task_models import TaskPriority, TaskStage, TaskStatus


class _Workflow:
    """替代真实 LangGraph 管线的可控执行体。"""

    def __init__(self, manager, task_id, behavior):
        self.manager = manager
        self.task_id = task_id
        self.behavior = behavior

    async def run_process(self, script, config, asset_manifest=None):
        behavior = self.behavior(script)
        entered = behavior.get("entered")
        if entered is not None:
            entered.set()
        release = behavior.get("release")
        if release is not None:
            while not release.is_set():
                await asyncio.sleep(0.01)
        await asyncio.to_thread(
            self.manager.update_progress,
            self.task_id,
            TaskStage.SEGMENTING,
            50,
        )
        progressed = behavior.get("progressed")
        if progressed is not None:
            progressed.set()
        finish = behavior.get("finish")
        if finish is not None:
            while not finish.is_set():
                await asyncio.sleep(0.01)
        if "error" in behavior:
            raise behavior["error"]
        return behavior.get("result", {"success": True, "data": {"script": script}})


def _use_local_projection(instance):
    """隔离测试投影，避免开发机 Redis 掩盖重启恢复缺口。"""
    repository = instance.task_manager.lifecycle_service.repository
    repository.use_redis = False
    repository.redis = None


@pytest.fixture
async def factory():
    """创建使用可控工作流的内存任务工厂。"""
    behaviors = {}

    def behavior(script):
        return behaviors.get(script, {})

    instance = TaskFactory(max_concurrent=1, queue_size=10)
    _use_local_projection(instance)

    def pipeline_factory(task_id, config):
        return _Workflow(instance.task_manager, task_id, behavior)

    instance.task_manager.lifecycle_service.pipeline_factory = pipeline_factory
    yield instance, behaviors
    await instance.shutdown(wait_for_completion=False, timeout=2)


def test_native_mappings():
    """状态、优先级和进度保持明确的双向兼容语义。"""
    assert map_task_status(NeoTaskStatus.PENDING) is TaskStatus.PENDING
    assert map_task_status(NeoTaskStatus.SCHEDULED) is TaskStatus.PENDING
    assert map_task_status(NeoTaskStatus.RUNNING) is TaskStatus.PROCESSING
    assert map_task_status(NeoTaskStatus.WAITING) is TaskStatus.PROCESSING
    assert map_task_status(NeoTaskStatus.SUCCESS) is TaskStatus.SUCCESS
    assert map_task_status(NeoTaskStatus.FAILED) is TaskStatus.FAILED
    assert map_task_status(NeoTaskStatus.CANCELLED) is TaskStatus.CANCELLED
    assert map_task_priority(TaskPriority.LOW) is NeoTaskPriority.LOW
    assert map_task_priority(TaskPriority.NORMAL) is NeoTaskPriority.NORMAL
    assert map_task_priority(TaskPriority.HIGH) is NeoTaskPriority.HIGH
    assert map_task_priority(TaskPriority.CRITICAL) is NeoTaskPriority.CRITICAL
    assert map_native_progress(0.375) == 37.5
    assert map_native_progress(2) == 100
    assert map_native_progress(-1) == 0


async def test_success_wait_callback_and_native_progress(factory):
    """成功任务保留 ID、数据、阶段投影并只回调一次。"""
    instance, behaviors = factory
    entered = Event()
    release = Event()
    progressed = Event()
    finish = Event()
    behaviors["success"] = {
        "entered": entered,
        "release": release,
        "progressed": progressed,
        "finish": finish,
    }
    callback_event = Event()
    callbacks = []

    def callback(result):
        callbacks.append(result)
        callback_event.set()

    _, task_id = instance.submit("success", callback=callback)
    assert await asyncio.to_thread(entered.wait, 2)
    release.set()
    assert await asyncio.to_thread(progressed.wait, 2)
    status = instance.get_status(task_id)
    assert status.status is TaskStatus.PROCESSING
    assert status.current_stage == TaskStage.SEGMENTING.code
    assert instance.task_manager.get_task(task_id)["native_status"] == "running"
    finish.set()

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True
    assert result.status is TaskStatus.SUCCESS
    assert result.data == {"script": "success"}
    assert await asyncio.to_thread(callback_event.wait, 2)
    assert len(callbacks) == 1
    sync_result = await asyncio.to_thread(instance.wait_for_result, task_id, 5)
    assert sync_result.success
    assert instance.get_status(task_id).progress == 100
    assert instance.processor.pool.get_task(task_id)["priority"] == 2


async def test_business_failure_uses_native_failed_state(factory):
    """工作流失败信封转为 NeoTask 原生 FAILED，并保留旧错误文本。"""
    instance, behaviors = factory
    behaviors["failed"] = {"result": {"success": False, "error": "quality gate failed"}}
    callback_event = Event()
    callbacks = []

    def callback(result):
        callbacks.append(result)
        callback_event.set()

    _, task_id = instance.submit("failed", callback=callback)

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is False
    assert result.status is TaskStatus.FAILED
    assert result.error == "quality gate failed"
    assert await asyncio.to_thread(callback_event.wait, 2)
    assert len(callbacks) == 1
    assert callbacks[0].error == "quality gate failed"
    native = instance.processor.pool.get_task(task_id)
    assert native["status"] == "failed"
    assert native["failure_reason"] == "workflow_failed"


async def test_executor_exception_uses_native_failed_state(factory):
    """执行异常保留错误并进入原生终态。"""
    instance, behaviors = factory
    behaviors["error"] = {"error": RuntimeError("executor exploded")}
    _, task_id = instance.submit("error")

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.status is TaskStatus.FAILED
    assert "executor exploded" in result.error
    assert instance.processor.pool.get_status(task_id) == "failed"


async def test_wait_timeout_and_missing_task(factory):
    """等待超时和不存在返回旧响应而不是抛异常。"""
    instance, behaviors = factory
    release = Event()
    behaviors["slow"] = {"release": release}
    _, task_id = instance.submit("slow")

    timeout = await instance.wait_for_result_async(task_id, timeout=0.05)
    assert timeout.status is TaskStatus.TIMEOUT
    missing = await instance.wait_for_result_async("TSK-MISSING", timeout=0.1)
    assert missing.status is TaskStatus.NOT_FOUND
    release.set()
    assert (await instance.wait_for_result_async(task_id, timeout=5)).success


async def test_cancel_running_and_queued_tasks(factory):
    """运行中和排队任务都使用原生取消语义。"""
    instance, behaviors = factory
    entered = Event()
    release = Event()
    behaviors["blocked"] = {"entered": entered, "release": release}
    _, running_id = instance.submit("blocked")
    assert await asyncio.to_thread(entered.wait, 2)
    _, queued_id = instance.submit("queued")

    assert instance.cancel(queued_id)
    assert instance.cancel(running_id)
    queued = await instance.wait_for_result_async(queued_id, timeout=2)
    running = await instance.wait_for_result_async(running_id, timeout=2)
    assert queued.status is TaskStatus.CANCELLED
    assert running.status is TaskStatus.CANCELLED
    assert instance.processor.pool.get_status(running_id) == "cancelled"


async def test_batch_order_and_stats(factory):
    """批量提交保持输入顺序，统计暴露原生字段。"""
    instance, _ = factory
    batch = instance.batch_submit(["one", "two", "three"])
    results = [
        await instance.wait_for_result_async(task_id, timeout=5)
        for task_id in batch.task_ids
    ]
    assert [result.data["script"] for result in results] == [
        "one",
        "two",
        "three",
    ]
    assert len(instance.batch_get_status(batch.batch_id)) == 3
    stats = instance.get_stats()
    assert stats["total_submitted"] == 3
    assert stats["total_completed"] == 3
    assert stats["native"]["total"] == 3


async def test_recover_only_native_pending_tasks(factory):
    """恢复不重置运行或终态任务。"""
    instance, behaviors = factory
    _, done_id = instance.submit("done")
    await instance.wait_for_result_async(done_id, timeout=5)
    entered = Event()
    release = Event()
    behaviors["blocked"] = {"entered": entered, "release": release}
    _, running_id = instance.submit("blocked")
    assert await asyncio.to_thread(entered.wait, 2)

    assert instance.recover_pending_tasks() == 0
    assert instance.processor.pool.get_status(running_id) == "running"
    assert instance.processor.pool.get_status(done_id) == "success"
    release.set()


async def test_recover_single_and_all_native_pending_tasks(factory, monkeypatch):
    """单任务与批量恢复都只重新入队原生 PENDING 任务。"""
    instance, behaviors = factory
    entered = Event()
    behaviors["first-pending"] = {"entered": entered}
    monkeypatch.setattr(
        instance.processor.pool,
        "submit",
        instance.processor.pool.create_pending_task,
    )
    _, first_id = instance.submit("first-pending")
    _, second_id = instance.submit("second-pending")

    assert instance.task_manager.recover_task(first_id) is True
    assert await asyncio.to_thread(entered.wait, 2)
    assert instance.recover_pending_tasks() == 1

    first = await instance.wait_for_result_async(first_id, timeout=5)
    second = await instance.wait_for_result_async(second_id, timeout=5)
    assert first.success is True
    assert second.success is True


async def test_sqlite_restart_restores_projection_and_input(tmp_path, monkeypatch):
    """SQLite 重启后恢复原生任务、阶段投影和资产输入。"""
    monkeypatch.setattr(
        "penshot.harness.lifecycle.task_lifecycle_service.validate_callback_url",
        lambda value: value,
    )
    database = str(tmp_path / "neotask.db")
    first = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
    _use_local_projection(first)
    monkeypatch.setattr(
        first.processor.pool,
        "submit",
        first.processor.pool.create_pending_task,
    )
    manifest = {"bindings": [{"asset_id": "char_001"}]}
    callback_url = "http://127.0.0.1:9/callback"
    try:
        _, task_id = first.submit(
            "persisted",
            script_id="script-001",
            asset_manifest=manifest,
            callback_url=callback_url,
        )
    finally:
        await first.shutdown(wait_for_completion=False, timeout=2)

    entered = Event()
    release = Event()
    behaviors = {
        "persisted": {
            "entered": entered,
            "release": release,
            "result": {"success": True, "data": {"script": "persisted"}},
        }
    }
    execute_ready = Event()
    original_execute = NeoTaskAdapter._execute

    async def gated_execute(adapter, data):
        while not execute_ready.is_set():
            await asyncio.sleep(0.01)
        return await original_execute(adapter, data)

    monkeypatch.setattr(NeoTaskAdapter, "_execute", gated_execute)
    second = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
    _use_local_projection(second)
    callback_sender = AsyncMock()
    second.task_manager.lifecycle_service._trigger_callback_async = callback_sender
    second.task_manager.lifecycle_service.pipeline_factory = lambda task_id, config: (
        _Workflow(
            second.task_manager,
            task_id,
            lambda script: behaviors.get(script, {}),
        )
    )
    execute_ready.set()
    try:
        assert second.recover_pending_tasks() == 1
        assert await asyncio.to_thread(entered.wait, 5)
        native = second.processor.pool.get_task(task_id)
        native_data = json.loads(native["data"])
        assert native_data["script_id"] == "script-001"
        assert native_data["asset_manifest"] == manifest
        assert native_data["callback_url"] == callback_url

        projection = second.task_manager.lifecycle_service.get_task(task_id)
        assert projection["script"] == "persisted"
        assert projection["script_id"] == "script-001"
        assert projection["asset_manifest"] == manifest
        assert projection["callback_url"] == callback_url
        assert projection["current_stage"] == TaskStage.PARSING_START.code

        release.set()
        result = await second.wait_for_result_async(task_id, timeout=5)
        assert result.success is True
        assert result.data == {"script": "persisted"}
        status = second.get_status(task_id)
        assert status.current_stage == TaskStage.COMPLETE.code
        assert status.progress == 100
        for _ in range(20):
            if callback_sender.await_count:
                break
            await asyncio.sleep(0.05)
        callback_sender.assert_awaited_once()
    finally:
        release.set()
        await second.shutdown(wait_for_completion=False, timeout=2)


async def test_callback_validation_failure_removes_projection(factory, monkeypatch):
    """回调校验失败时不留孤立业务投影。"""
    instance, _ = factory

    def reject_callback(task_id, callback_url):
        raise ValueError("invalid callback")

    monkeypatch.setattr(
        instance.task_manager,
        "set_task_callback",
        reject_callback,
    )
    with pytest.raises(ValueError, match="invalid callback"):
        instance.submit("orphan", callback_url="https://example.com/callback")

    assert instance.task_manager.repository.list_task_ids() == []


async def test_submit_failure_removes_orphan_projection(factory, monkeypatch):
    """原生提交失败时清理未入队的业务投影和回调缓存。"""
    instance, _ = factory
    monkeypatch.setattr(instance.processor, "submit", lambda *args, **kwargs: False)

    with pytest.raises(RuntimeError, match="任务提交失败"):
        instance.submit("orphan", callback=lambda result: None)

    assert instance.task_manager.repository.list_task_ids() == []
    assert instance._callbacks == {}


async def test_batch_metadata_survives_restart(tmp_path, monkeypatch):
    """批次成员与顺序保存在原生输入中，重启后不依赖进程内映射。"""
    database = str(tmp_path / "neotask.db")
    first = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
    _use_local_projection(first)
    monkeypatch.setattr(
        first.processor.pool,
        "submit",
        first.processor.pool.create_pending_task,
    )
    try:
        batch = first.batch_submit(["one", "two"], batch_id="client-batch")
        assert batch.batch_id == "client-batch"
        native = first.processor.pool.get_task(batch.task_ids[0])
        native_data = json.loads(native["data"])
        assert native_data["batch_id"] == batch.batch_id
        assert native_data["batch_index"] == 0
    finally:
        await first.shutdown(wait_for_completion=False, timeout=2)

    second = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
    _use_local_projection(second)
    try:
        tasks = second.task_manager.get_tasks_by_batch(batch.batch_id)
        assert [task["task_id"] for task in tasks] == batch.task_ids
        assert [task["batch_index"] for task in tasks] == [0, 1]
        assert len(second.batch_get_status(batch.batch_id)) == 2
        assert len(second.batch_get_results(batch.batch_id)) == 2
    finally:
        await second.shutdown(wait_for_completion=False, timeout=2)


async def test_list_task_details_applies_pagination(factory, monkeypatch):
    """任务列表按 limit/offset 读取原生任务并保留阶段投影。"""
    instance, _ = factory
    monkeypatch.setattr(
        instance.processor.pool,
        "submit",
        instance.processor.pool.create_pending_task,
    )
    task_ids = [instance.submit(script)[1] for script in ("one", "two", "three")]

    page = instance.task_manager.list_task_details(limit=2, offset=1)

    assert len(page) == 2
    assert len({task["task_id"] for task in page}) == 2
    assert {task["task_id"] for task in page} <= set(task_ids)
    assert all(task["status"] == TaskStatus.PENDING.value for task in page)
    assert len(instance.task_manager.list_task_details()) == 3


async def test_dynamic_concurrency_is_not_faked(factory):
    """同值幂等，异值明确拒绝动态调整。"""
    instance, _ = factory
    instance.set_max_concurrent(1)
    with pytest.raises(NotImplementedError):
        instance.set_max_concurrent(2)
