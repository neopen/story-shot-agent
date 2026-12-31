"""NeoTask 任务层适配测试。"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from threading import Event
from types import SimpleNamespace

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
from penshot.adapters.neotask.human import (
    ConsoleApprovalBridge,
    NeoTaskHumanDecisionPort,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.tasks import TaskPriority, TaskQueryStatus, TaskStatus
from penshot.core.validation import validate_contract
from penshot.providers.llm_budget import LLMBudgetExceeded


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
            PlanStage.SEGMENTING,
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


class _ApprovalWorkflow:
    """通过 NeoTask 信号端口等待人工审批的工作流。"""

    def __init__(self, task_id, timeout=5, signal_func=None, status_func=None):
        self.task_id = task_id
        self.timeout = timeout
        self.signal_func = signal_func
        self.status_func = status_func

    async def run_process(self, script, config, asset_manifest=None):
        port = NeoTaskHumanDecisionPort(
            timeout=self.timeout,
            signal_func=self.signal_func,
            status_func=self.status_func,
        )
        payload = await asyncio.to_thread(
            port.request_decision,
            {"task_id": self.task_id, "script": script},
        )
        return {"success": True, "data": {"decision": payload.get("decision")}}


@pytest.fixture
async def factory():
    """创建使用可控工作流的内存任务工厂。"""
    behaviors = {}

    def behavior(script):
        return behaviors.get(script, {})

    instance = TaskFactory(max_concurrent=1, queue_size=10, storage_type="memory")

    def workflow_factory(script_id, task_id, config):
        return _Workflow(instance.processor, task_id, behavior)

    instance.processor._workflow_factory = workflow_factory
    yield instance, behaviors
    await instance.shutdown(wait_for_completion=False, timeout=2)


def test_native_mappings():
    """状态、优先级和进度保持明确的双向兼容语义。"""
    assert map_task_status(NeoTaskStatus.PENDING) is TaskStatus.PENDING
    assert map_task_status(NeoTaskStatus.SCHEDULED) is TaskStatus.SCHEDULED
    assert map_task_status(NeoTaskStatus.RUNNING) is TaskStatus.RUNNING
    assert map_task_status(NeoTaskStatus.WAITING) is TaskStatus.WAITING
    assert map_task_status(NeoTaskStatus.SUCCESS) is TaskStatus.SUCCEEDED
    assert map_task_status(NeoTaskStatus.FAILED) is TaskStatus.FAILED
    assert map_task_status(NeoTaskStatus.CANCELLED) is TaskStatus.CANCELLED
    assert map_task_status("paused") is TaskStatus.PAUSED
    assert map_task_status("unexpected") is TaskQueryStatus.UNKNOWN
    assert map_task_priority(TaskPriority.LOW) is NeoTaskPriority.LOW
    assert map_task_priority(TaskPriority.NORMAL) is NeoTaskPriority.NORMAL
    assert map_task_priority(TaskPriority.HIGH) is NeoTaskPriority.HIGH
    assert map_task_priority(TaskPriority.CRITICAL) is NeoTaskPriority.CRITICAL
    assert map_task_priority(0) is NeoTaskPriority.CRITICAL
    assert map_task_priority(24) is NeoTaskPriority.CRITICAL
    assert map_task_priority(25) is NeoTaskPriority.HIGH
    assert map_task_priority("HIGH") is NeoTaskPriority.HIGH
    assert map_task_priority(74) is NeoTaskPriority.NORMAL
    assert map_task_priority(75) is NeoTaskPriority.LOW
    assert map_task_priority(100) is NeoTaskPriority.LOW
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
    assert status.status is TaskStatus.RUNNING
    assert status.current_stage == PlanStage.SEGMENTING.code
    assert instance.get_task(task_id)["native_status"] == "running"
    finish.set()

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True
    assert result.status is TaskStatus.SUCCEEDED
    assert result.data == {"script": "success"}
    assert await asyncio.to_thread(callback_event.wait, 2)
    assert len(callbacks) == 1
    sync_result = await asyncio.to_thread(instance.wait_for_result, task_id, 5)
    assert sync_result.success
    assert instance.get_status(task_id).progress == 100
    assert instance.processor.pool.get_task(task_id)["priority"] == 2


async def test_submit_uses_helpenx_contract_adapter_metadata(factory):
    """嵌入式提交由 NeoTask 适配层合成平台元数据并暴露规范 Task State。"""
    instance, _ = factory
    _, task_id = instance.submit("metadata", batch_id="batch-meta", batch_index=3)

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True

    state = instance.processor.get_task_state(task_id)
    assert state is not None
    assert state["task_id"] == task_id
    assert state["contract_version"] == "0.4.0"
    assert state["task_origin"] == "EMBEDDED"
    assert state["task_status"] == "SUCCEEDED"
    assert state["priority"] == 50
    assert state["execution_id"] == f"execution-{task_id}"
    assert state["node_id"] == "penshot-embedded"
    assert validate_contract(state, "task/task-state.schema.json") == []

    contract = instance.processor.get_contract_task(task_id)
    assert contract is not None
    assert contract["workflow_id"] == "embedded.workflow"
    assert contract["workflow_run_id"] == f"embedded.run-{task_id}"
    assert contract["node_id"] == "penshot-embedded"
    assert contract["dispatch_id"]
    assert contract["idempotency_key"] == f"embedded-{task_id}"
    assert contract["task_input"]["script"] == "metadata"
    assert contract["timeout_ms"] == instance.processor._task_ttl_seconds * 1000
    assert validate_contract(contract, "task/task.schema.json") == []

    projection = instance.get_task(task_id)
    assert projection["batch_id"] == "batch-meta"
    assert projection["batch_index"] == 3
    assert projection["task_type"] == "storyboard.generation"


class _FakeContractAdapter:
    """记录嵌入式提交参数，并模拟不支持预算透传的旧 NeoTask。"""

    def __init__(self, reject_budget: bool = False) -> None:
        self.reject_budget = reject_budget
        self.calls: list[dict] = []

    def submit_embedded(self, task_type, task_input, **kwargs):
        if self.reject_budget and ("max_tokens" in kwargs or "max_cost" in kwargs):
            raise TypeError(
                "submit_embedded() got an unexpected keyword argument 'max_tokens'"
            )
        self.calls.append(
            {"task_type": task_type, "task_input": task_input, "kwargs": kwargs}
        )
        return "TSK-FAKE"


def _make_submit_adapter(contract_adapter):
    adapter = object.__new__(NeoTaskAdapter)
    adapter._closed = False
    adapter._callbacks = {}
    adapter._task_ttl_seconds = 60
    adapter._contract_adapter = contract_adapter
    adapter._peak_queue_size = 0
    adapter.get_queue_status = lambda: {"queue_length": 0}
    return adapter


def test_submit_forwards_task_budget_to_contract_adapter():
    """任务配置中的 token/成本上限透传给 NeoTask 任务池。"""
    contract = _FakeContractAdapter()
    adapter = _make_submit_adapter(contract)

    adapter.submit(
        "budget test",
        config=ShotConfig(llm_task_max_tokens=1234, llm_task_max_cost=0.5),
    )

    assert len(contract.calls) == 1
    kwargs = contract.calls[0]["kwargs"]
    assert kwargs["max_tokens"] == 1234
    assert kwargs["max_cost"] == 0.5


def test_submit_falls_back_when_contract_adapter_rejects_budget():
    """旧版 NeoTask 不支持预算透传时降级为本地预算护栏。"""
    contract = _FakeContractAdapter(reject_budget=True)
    adapter = _make_submit_adapter(contract)

    adapter.submit(
        "budget fallback",
        config=ShotConfig(llm_task_max_tokens=1234, llm_task_max_cost=0.5),
    )

    assert len(contract.calls) == 1
    kwargs = contract.calls[0]["kwargs"]
    assert "max_tokens" not in kwargs
    assert "max_cost" not in kwargs


async def test_budget_exhaustion_marks_failed_without_retry(factory):
    """预算耗尽按业务失败定稿，不触发 NeoTask 整任务重试。"""
    instance, behaviors = factory
    behaviors["budget"] = {"error": LLMBudgetExceeded("token budget exhausted")}
    _, task_id = instance.submit("budget")

    result = await instance.wait_for_result_async(task_id, timeout=5)

    assert result.status is TaskStatus.FAILED
    assert "budget_exceeded" in (result.error or "")
    assert result.error_info is not None
    assert result.error_info["classification"]["retryable"] is False
    native = instance.processor.pool.get_task(task_id)
    assert native["retry_count"] == 0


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
    assert result.error_info is not None
    assert result.error_info["error_code"] == "BUSINESS_FAILURE"
    assert result.error_info["error_category"] == "PERMANENT"
    assert validate_contract(result.error_info, "error/error.schema.json") == []
    assert result.execution_result is not None
    assert result.execution_result["result_status"] == "FAILED"
    assert (
        validate_contract(
            result.execution_result, "execution/execution-result.schema.json"
        )
        == []
    )
    assert await asyncio.to_thread(callback_event.wait, 2)
    assert len(callbacks) == 1
    assert callbacks[0].error == "quality gate failed"
    native = instance.processor.pool.get_task(task_id)
    assert native["status"] == "failed"
    assert str(native["failure_reason"]).startswith("workflow_failed")


async def test_success_result_includes_contract_outputs(factory):
    """成功结果附带契约 Agent Result 与 Execution Result。"""
    instance, behaviors = factory
    film_plan = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "contracts"
            / "film-plan.json"
        ).read_text(encoding="utf-8")
    )
    behaviors["plan"] = {"result": {"success": True, "data": {"film_plan": film_plan}}}
    _, task_id = instance.submit("plan")

    result = await instance.wait_for_result_async(task_id, timeout=5)

    assert result.success is True
    assert result.agent_result is not None
    assert result.agent_result["agent"]["agent_id"] == "penshot"
    assert result.agent_result["result_type"] == "storyboard.generation"
    assert result.agent_result["result_data"]["schema"] == film_plan["schema"]
    assert (
        validate_contract(result.agent_result, "agent/agent-result.schema.json") == []
    )
    assert result.execution_result is not None
    assert result.execution_result["result_status"] == "SUCCEEDED"
    assert (
        result.execution_result["result_data"]["film_plan"]["schema"]
        == film_plan["schema"]
    )
    assert (
        validate_contract(
            result.execution_result, "execution/execution-result.schema.json"
        )
        == []
    )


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
    assert timeout.status is TaskQueryStatus.TIMEOUT
    missing = await instance.wait_for_result_async("TSK-MISSING", timeout=0.1)
    assert missing.status is TaskQueryStatus.NOT_FOUND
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

    assert instance.processor.recover_task(first_id) is True
    assert await asyncio.to_thread(entered.wait, 2)
    assert instance.recover_pending_tasks() == 1

    first = await instance.wait_for_result_async(first_id, timeout=5)
    second = await instance.wait_for_result_async(second_id, timeout=5)
    assert first.success is True
    assert second.success is True


async def test_sqlite_restart_restores_projection_and_input(tmp_path, monkeypatch):
    """SQLite 重启后恢复原生任务、阶段投影和资产输入。"""
    monkeypatch.setattr(
        "penshot.adapters.neotask.adapter.validate_callback_url",
        lambda value: value,
    )
    database = str(tmp_path / "neotask.db")
    first = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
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
    second.processor._workflow_factory = lambda script_id, task_id, config: _Workflow(
        second.processor,
        task_id,
        lambda script: behaviors.get(script, {}),
    )
    execute_ready.set()
    try:
        assert second.recover_pending_tasks() == 1
        assert await asyncio.to_thread(entered.wait, 5)
        native = second.processor.pool.get_task(task_id)
        native_data = json.loads(native["data"])
        assert native_data["script_id"] == "script-001"
        assert native_data["asset_manifest"] == manifest
        assert native_data["__helpenx__"]["task_origin"] == "EMBEDDED"
        assert native["metadata"]["callback_url"] == callback_url

        projection = second.get_task(task_id)
        assert projection["script"] == "persisted"
        assert projection["script_id"] == "script-001"
        assert projection["asset_manifest"] == manifest
        assert projection["callback_url"] == callback_url
        assert projection["task_origin"] == "EMBEDDED"
        assert "__helpenx__" not in projection
        assert projection["current_stage"] == PlanStage.PARSING_START.code

        release.set()
        result = await second.wait_for_result_async(task_id, timeout=5)
        assert result.success is True
        assert result.data == {"script": "persisted"}
        status = second.get_status(task_id)
        assert status.current_stage == PlanStage.COMPLETE.code
        assert status.progress == 100
    finally:
        release.set()
        await second.shutdown(wait_for_completion=False, timeout=2)


async def test_callback_validation_failure_does_not_create_task(factory, monkeypatch):
    """回调校验失败时不创建任务。"""
    instance, _ = factory

    def reject_callback(value):
        raise ValueError("invalid callback")

    monkeypatch.setattr(
        "penshot.adapters.neotask.adapter.validate_callback_url",
        reject_callback,
    )
    with pytest.raises(ValueError, match="invalid callback"):
        instance.submit("orphan", callback_url="https://example.com/callback")

    assert instance.processor.list_tasks() == []


async def test_submit_failure_clears_callback_cache(factory, monkeypatch):
    """原生提交失败时清理回调缓存。"""
    instance, _ = factory

    def fail(*args, **kwargs):
        raise RuntimeError("enqueue failed")

    monkeypatch.setattr(instance.processor.pool, "submit", fail)

    with pytest.raises(RuntimeError, match="enqueue failed"):
        instance.submit("orphan", callback=lambda result: None)

    assert instance.processor._callbacks == {}
    assert instance.processor.list_tasks() == []


async def test_batch_metadata_survives_restart(tmp_path, monkeypatch):
    """批次成员与顺序保存在原生输入中，重启后不依赖进程内映射。"""
    database = str(tmp_path / "neotask.db")
    first = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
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
        # 批次走 NeoTask 原生 batch_id / metadata，不再通过 group 或 task_input 传递
        assert native["batch_id"] == batch.batch_id
        assert native["task_group"] == ""
        assert native["metadata"]["batch_index"] == 0
        assert "batch_id" not in native_data
        assert "batch_index" not in native_data
        meta = native_data["__helpenx__"]
        assert meta["task_origin"] == "EMBEDDED"
        assert meta["task_type"] == "storyboard.generation"
    finally:
        await first.shutdown(wait_for_completion=False, timeout=2)

    second = TaskFactory(
        max_concurrent=1,
        queue_size=4,
        storage_type="sqlite",
        sqlite_path=database,
    )
    try:
        tasks = second.get_tasks_by_batch(batch.batch_id)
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

    page = instance.list_task_details(limit=2, offset=1)

    assert len(page) == 2
    assert len({task["task_id"] for task in page}) == 2
    assert {task["task_id"] for task in page} <= set(task_ids)
    assert all(task["status"] == TaskStatus.PENDING.value for task in page)
    assert len(instance.list_task_details()) == 3


async def test_dynamic_concurrency_is_not_faked(factory):
    """同值幂等，异值明确拒绝动态调整。"""
    instance, _ = factory
    instance.set_max_concurrent(1)
    with pytest.raises(NotImplementedError):
        instance.set_max_concurrent(2)


def test_response_from_native_rounds_fractional_duration():
    """NeoTask 的 duration_ms 是浮点数，对外响应统一取整为整数毫秒"""
    adapter = object.__new__(NeoTaskAdapter)

    response = adapter._response_from_native(
        {
            "task_id": "TSK1",
            "status": NeoTaskStatus.SUCCESS,
            "result": json.dumps({"success": True, "data": {"script": "x"}}),
            "duration_ms": 355658.39,
            "created_at": "2026-12-06T21:10:36+00:00",
            "completed_at": "2026-12-06T21:16:32+00:00",
        }
    )

    assert response.processing_time_ms == 355658
    assert isinstance(response.processing_time_ms, int)


def _wait_status(instance, task_id, expected, timeout=5):
    """轮询等待任务进入指定状态。"""
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        status = instance.get_status(task_id)
        if status is not None and status.status is expected:
            return status
        time.sleep(0.02)
    return instance.get_status(task_id)


async def test_human_approval_pauses_and_resumes(factory):
    """工作流请求审批时任务进入 WAITING，signal 后重放并完成。"""
    instance, _ = factory
    instance.processor._workflow_factory = lambda script_id, task_id, config: (
        _ApprovalWorkflow(task_id)
    )

    _, task_id = instance.submit("approval")
    status = await asyncio.to_thread(
        _wait_status, instance, task_id, TaskStatus.WAITING
    )
    assert status.status is TaskStatus.WAITING

    approval = instance.get_pending_approval(task_id)
    assert approval is not None
    assert approval["signal"] == "human_approval"
    assert approval["context"]["task_id"] == task_id
    interaction = approval["interaction"]
    assert interaction["interaction_id"] == f"hi-{task_id}"
    assert interaction["interaction_type"] == "APPROVAL"
    assert interaction["interaction_status"] == "PENDING"

    assert instance.processor.signal_task(task_id, {"decision": "APPROVE"}) is True

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True
    assert result.data == {"decision": "APPROVE"}
    assert instance.get_pending_approval(task_id) is None

    # 已结束任务不能再被唤醒
    assert instance.processor.signal_task(task_id, {"decision": "ABORT"}) is False


async def test_recover_waiting_approval_resumes_and_waits_again(factory):
    """启动恢复探测让待审批任务重放并从检查点重新进入等待，不被当作审批决策"""
    instance, _ = factory
    instance.processor._workflow_factory = lambda script_id, task_id, config: (
        _ApprovalWorkflow(task_id)
    )

    _, task_id = instance.submit("approval-recover")
    status = await asyncio.to_thread(
        _wait_status, instance, task_id, TaskStatus.WAITING
    )
    assert status.status is TaskStatus.WAITING
    assert [task["task_id"] for task in instance.get_waiting_approval_tasks()] == [
        task_id
    ]

    assert instance.recover_waiting_approval_tasks() == 1

    deadline = time.time() + 5
    waiting_again = False
    while time.time() < deadline:
        native = instance.processor.pool.get_task(task_id)
        data = json.loads(native.get("data") or "{}")
        signal = data.get("__signal__") or {}
        if (
            instance.get_status(task_id).status is TaskStatus.WAITING
            and signal.get("sequence") == 2
        ):
            waiting_again = True
            break
        await asyncio.sleep(0.02)
    assert waiting_again is True
    approval = instance.get_pending_approval(task_id)
    assert approval is not None
    assert approval["interaction"]["interaction_status"] == "PENDING"

    assert instance.signal(task_id, {"decision": "APPROVE"}) is True
    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True
    assert result.data == {"decision": "APPROVE"}


async def test_startup_with_recovery_restores_waiting_approval(monkeypatch):
    """应用启动钩子应同时恢复待执行与待审批任务"""
    from penshot.adapters.neotask import init as neotask_init

    class _FakeFactory:
        def __init__(self):
            self.calls: list[str] = []

        def get_pending_tasks(self, max_age_hours=2):
            return []

        def recover_pending_tasks(self, max_age_hours=2):
            self.calls.append("pending")
            return 0

        def get_waiting_approval_tasks(self, max_age_hours=2):
            return [
                {
                    "task_id": "TSK1",
                    "status": "waiting",
                    "stage": "HUMAN_INTERVENTION",
                }
            ]

        def recover_waiting_approval_tasks(self, max_age_hours=2):
            self.calls.append("waiting")
            return 1

        def get_queue_status(self):
            return {"queue_length": 0, "active_tasks": 0}

    fake = _FakeFactory()
    monkeypatch.setattr(neotask_init, "task_factory", None)
    await neotask_init.startup_with_recovery(fake)

    assert fake.calls == ["waiting"]


async def test_human_approval_waiting_timeout_auto_continues(factory):
    """等待人工审批超时后，任务自动按 CONTINUE 继续而不是永久等待或失败。"""
    instance, _ = factory
    instance.processor._workflow_factory = lambda script_id, task_id, config: (
        _ApprovalWorkflow(
            task_id,
            timeout=0.05,
            signal_func=instance.processor.signal_task,
            status_func=instance.processor.get_status,
        )
    )

    _, task_id = instance.submit("approval-timeout")
    status = await asyncio.to_thread(
        _wait_status, instance, task_id, TaskStatus.WAITING
    )
    assert status.status is TaskStatus.WAITING

    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True
    assert result.data == {"decision": "CONTINUE"}
    assert instance.get_pending_approval(task_id) is None
    assert instance.processor.signal_task(task_id, {"decision": "APPROVE"}) is False


async def test_human_approval_signal_rejected_outside_waiting(factory):
    """未进入等待状态的任务拒绝审批信号。"""
    instance, behaviors = factory
    behaviors["plain"] = {"result": {"success": True, "data": {"script": "plain"}}}
    _, task_id = instance.submit("plain")

    assert instance.processor.signal_task(task_id, {"decision": "APPROVE"}) is False
    assert instance.get_pending_approval(task_id) is None
    result = await instance.wait_for_result_async(task_id, timeout=5)
    assert result.success is True


async def test_pool_config_enables_task_level_resilience(factory):
    """任务级重试、检查点与心跳按社区版约定启用。"""
    instance, _ = factory
    config = instance.processor.pool._config
    assert config.max_retries == 1
    assert config.enable_checkpoint is True
    assert config.enable_heartbeat is True
    assert config.enable_reclaimer is False


def test_console_approval_bridge_parses_options():
    """控制台审批输入按编号或决策名归一"""
    bridge = ConsoleApprovalBridge(lambda task_id, payload: True)

    assert bridge._parse_input("2\n") == ("APPROVE", "2")
    assert bridge._parse_input("abort \n") == ("ABORT", "abort")
    assert bridge._parse_input("\n") == ("CONTINUE", "")
    assert bridge._parse_input("乱输入\n") == ("CONTINUE", "乱输入")


def test_console_approval_bridge_signals_waiting_task(monkeypatch):
    """暂停后控制台输入的决策必须真正发回任务，任务才能被唤醒"""
    sent: list[tuple[str, dict]] = []
    rejected_once = {"remaining": 1}

    def fake_signal(task_id, payload):
        # 模拟任务尚未进入 waiting：第一次拒绝，之后接受
        if rejected_once["remaining"]:
            rejected_once["remaining"] -= 1
            return False
        sent.append((task_id, payload))
        return True

    monkeypatch.setattr(
        "penshot.adapters.neotask.human.read_console_line", lambda: "2\n"
    )
    bridge = ConsoleApprovalBridge(fake_signal)
    bridge.register("TSK1", {"task_id": "TSK1", "stage": "HUMAN_INTERVENTION"})

    deadline = time.time() + 5
    while time.time() < deadline and not sent:
        time.sleep(0.05)
    bridge.stop()

    assert len(sent) == 1
    task_id, payload = sent[0]
    assert task_id == "TSK1"
    assert payload["decision"] == "APPROVE"
    assert payload["raw_input"] == "2"
    assert payload["source"] == "console"
    submission = payload["human_interaction_submission"]
    assert submission["interaction_id"] == "hi-TSK1"
    assert submission["submission_type"] == "APPROVAL"


def test_console_approval_bridge_waits_for_task_to_enter_waiting(monkeypatch):
    """register 早于任务进入 waiting，RUNNING 状态不得导致跳过审批提示"""
    sent: list[tuple[str, dict]] = []
    status_calls = {"count": 0}

    def fake_status(task_id):
        status_calls["count"] += 1
        if status_calls["count"] < 3:
            return SimpleNamespace(status=SimpleNamespace(value="RUNNING"))
        return SimpleNamespace(status=SimpleNamespace(value="WAITING"))

    def fake_signal(task_id, payload):
        sent.append((task_id, payload))
        return True

    monkeypatch.setattr(
        "penshot.adapters.neotask.human.read_console_line", lambda: "2\n"
    )
    bridge = ConsoleApprovalBridge(
        fake_signal, status_func=fake_status, wait_timeout=1.0
    )
    bridge.register("TSK_RACE", {"task_id": "TSK_RACE", "stage": "HUMAN_INTERVENTION"})

    deadline = time.time() + 3
    while time.time() < deadline and not sent:
        time.sleep(0.05)
    bridge.stop()

    assert len(sent) == 1
    assert sent[0][0] == "TSK_RACE"
    assert sent[0][1]["decision"] == "APPROVE"


def test_console_approval_bridge_skips_terminal_task(monkeypatch):
    """任务已超时/结束时不再展示过期审批提示，也不读取控制台输入"""
    read_calls = {"count": 0}

    def fake_read():
        read_calls["count"] += 1
        return "2\n"

    monkeypatch.setattr("penshot.adapters.neotask.human.read_console_line", fake_read)
    bridge = ConsoleApprovalBridge(
        lambda *_: True,
        status_func=lambda task_id: SimpleNamespace(
            status=SimpleNamespace(value="FAILED")
        ),
        wait_timeout=0.2,
    )
    bridge.register("TSK_DONE", {"task_id": "TSK_DONE"})
    time.sleep(0.4)
    bridge.stop()

    assert read_calls["count"] == 0
