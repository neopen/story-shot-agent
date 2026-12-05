"""REST 任务列表与批量提交回归测试。"""

from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from penshot.adapters.rest import routes as rest_api
from penshot.core.domain.tasks import (
    BatchTaskResponse,
    ProcessingStatus,
    TaskStatus,
)


def _client(factory, monkeypatch):
    monkeypatch.setattr(rest_api, "get_task_factory", lambda: factory)
    app = FastAPI()
    app.include_router(rest_api.router)
    return TestClient(app)


def test_list_tasks_returns_native_page_and_total(monkeypatch):
    tasks = [{"task_id": "task-2", "status": "processing", "progress": 50}]
    factory = SimpleNamespace(
        list_task_details=Mock(return_value=tasks),
        get_stats=Mock(return_value={"total_submitted": 3}),
    )

    with _client(factory, monkeypatch) as client:
        response = client.get("/api/v1/tasks", params={"limit": 1, "offset": 1})

    assert response.status_code == 200
    assert response.json() == {
        "tasks": tasks,
        "total": 3,
        "page": 2,
        "page_size": 1,
    }
    factory.list_task_details.assert_called_once_with(limit=1, offset=1)


def test_list_tasks_rejects_invalid_pagination(monkeypatch):
    factory = SimpleNamespace(
        list_task_details=Mock(),
        get_stats=Mock(),
    )

    with _client(factory, monkeypatch) as client:
        assert client.get("/api/v1/tasks", params={"limit": 0}).status_code == 422
        assert client.get("/api/v1/tasks", params={"limit": 101}).status_code == 422
        assert client.get("/api/v1/tasks", params={"offset": -1}).status_code == 422

    factory.list_task_details.assert_not_called()
    factory.get_stats.assert_not_called()


def test_task_status_without_stage_history(monkeypatch):
    """NeoTask 只提供当前阶段时，状态接口仍返回阶段名称。"""
    status = ProcessingStatus(
        task_id="task-1",
        status=TaskStatus.PROCESSING,
        stage="segmenting",
        current_stage="segmenting",
        progress=50,
    )
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_task=Mock(return_value={"current_stage": "segmenting"}),
    )

    with _client(factory, monkeypatch) as client:
        response = client.get("/api/v1/status/task-1")

    assert response.status_code == 200
    body = response.json()
    assert body["current_stage"] == "segmenting"
    assert body["stage_name"] == "拆分镜头中"
    assert body["stages_progress"] is None


def test_batch_submit_preserves_client_batch_id(monkeypatch):
    factory = SimpleNamespace(
        batch_submit=Mock(
            return_value=BatchTaskResponse(
                batch_id="client-batch",
                total_tasks=2,
                task_ids=["task-1", "task-2"],
                status=TaskStatus.PENDING,
            )
        )
    )

    with _client(factory, monkeypatch) as client:
        response = client.post(
            "/api/v1/storyboard/batch",
            json={"scripts": ["one", "two"], "batch_id": "client-batch"},
        )

    assert response.status_code == 200
    assert response.json()["batch_id"] == "client-batch"
    assert [task["task_id"] for task in response.json()["results"]] == [
        "task-1",
        "task-2",
    ]
    factory.batch_submit.assert_called_once_with(
        scripts=["one", "two"],
        config={},
        language="zh",
        asset_manifests=None,
        batch_id="client-batch",
    )
