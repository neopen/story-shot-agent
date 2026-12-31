"""任务门面委托测试。"""

from __future__ import annotations

from typing import Any

from penshot.adapters.neotask.factory import TaskFactory
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.tasks import TaskQueryStatus, TaskResponse


class _FakeProcessor:
    """记录门面调用的任务处理器。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._counter = 0

    def submit(self, **kwargs: Any) -> tuple[str, str]:
        self.calls.append(("submit", kwargs))
        self._counter += 1
        return kwargs.get("script_id") or f"SN{self._counter}", f"TSK{self._counter}"

    def get_status(self, task_id: str) -> Any:
        self.calls.append(("get_status", {"task_id": task_id}))
        return {"task_id": task_id}

    def get_result(self, task_id: str) -> Any:
        self.calls.append(("get_result", {"task_id": task_id}))
        return {"task_id": task_id}

    def get_tasks_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        self.calls.append(("get_tasks_by_batch", {"batch_id": batch_id}))
        return [{"task_id": "TSK-1"}, {"task_id": "TSK-2"}]

    async def shutdown(self, wait_for_completion: bool = True, timeout: float = 30):
        self.calls.append(
            (
                "shutdown",
                {
                    "wait_for_completion": wait_for_completion,
                    "timeout": timeout,
                },
            )
        )


def _factory(processor: _FakeProcessor) -> TaskFactory:
    """绕过 TaskPool 启动，只构造门面所需字段。"""
    factory = object.__new__(TaskFactory)
    factory.default_config = ShotConfig()
    factory.default_language = None
    factory.plugin_registry = None
    factory.processor = processor
    return factory


def test_submit_forwards_business_payload() -> None:
    """提交参数应完整转发给任务处理器。"""
    processor = _FakeProcessor()
    factory = _factory(processor)
    manifest = {"bindings": [{"asset_id": "char_001"}]}

    script_id, task_id = factory.submit(
        "剧本",
        script_id="SN-FIXED",
        config=ShotConfig(),
        asset_manifest=manifest,
        callback_url="https://example.com/callback",
        batch_id="BCH-1",
        batch_index=2,
    )

    assert script_id == "SN-FIXED"
    assert task_id == "TSK1"
    _, kwargs = processor.calls[0]
    assert kwargs["script"] == "剧本"
    assert kwargs["script_id"] == "SN-FIXED"
    assert kwargs["asset_manifest"] is manifest
    assert kwargs["callback_url"] == "https://example.com/callback"
    assert kwargs["batch_id"] == "BCH-1"
    assert kwargs["batch_index"] == 2


def test_submit_uses_default_config() -> None:
    """未显式传入配置时使用门面默认配置。"""
    processor = _FakeProcessor()
    factory = _factory(processor)

    factory.submit("剧本")

    _, kwargs = processor.calls[0]
    assert kwargs["config"] is factory.default_config


def test_create_workflow_prefers_plugin_factory() -> None:
    """插件 workflow_factory 端口优先于社区默认工作流。"""
    processor = _FakeProcessor()
    factory = _factory(processor)
    factory._workflow_factory = lambda script_id, task_id, config: (
        "workflow",
        script_id,
        task_id,
    )

    assert factory._create_workflow("S1", "T1", ShotConfig()) == (
        "workflow",
        "S1",
        "T1",
    )


def test_batch_submit_preserves_order_and_batch_id() -> None:
    """批量提交保持输入顺序与客户端批次 ID。"""
    processor = _FakeProcessor()
    factory = _factory(processor)

    batch = factory.batch_submit(["one", "two"], batch_id="client-batch")

    assert batch.batch_id == "client-batch"
    assert batch.task_ids == ["TSK1", "TSK2"]
    assert batch.total_tasks == 2
    assert [call[1]["batch_index"] for call in processor.calls] == [0, 1]
    assert all(call[1]["batch_id"] == "client-batch" for call in processor.calls)


def test_batch_queries_delegate_to_processor() -> None:
    """批次查询先取成员，再逐个读取状态与结果。"""
    processor = _FakeProcessor()
    factory = _factory(processor)

    statuses = factory.batch_get_status("BCH-1")
    results = factory.batch_get_results("BCH-1")

    assert [item["task_id"] for item in statuses] == ["TSK-1", "TSK-2"]
    assert [item["task_id"] for item in results] == ["TSK-1", "TSK-2"]


async def test_shutdown_delegates_to_processor() -> None:
    """门面关闭只关闭底层任务处理器。"""
    processor = _FakeProcessor()
    factory = _factory(processor)

    await factory.shutdown(wait_for_completion=False, timeout=2)

    assert processor.calls[-1][0] == "shutdown"
    assert processor.calls[-1][1]["wait_for_completion"] is False


def test_task_response_defaults_to_unknown_status() -> None:
    """响应模型保持显式状态，不静默推断成功。"""
    response = TaskResponse(
        task_id="TSK-1",
        success=False,
        status=TaskQueryStatus.UNKNOWN,
    )

    assert response.to_dict()["status"] == "unknown"
    assert response.success is False
