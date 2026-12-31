"""REST 任务列表与批量提交回归测试。"""

from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from penshot.adapters.rest import dependencies as rest_deps
from penshot.adapters.rest import routes as rest_api
from penshot.adapters.rest.application import create_app
from penshot.core.domain.tasks import (
    BatchTaskResponse,
    ProcessingStatus,
    TaskStatus,
)


def _client(factory, monkeypatch):
    monkeypatch.setattr(rest_deps, "get_task_factory", lambda: factory)
    app = FastAPI()
    app.include_router(rest_api.router)
    return TestClient(app)


def test_router_prefers_app_state_task_factory() -> None:
    """路由优先使用组合根注入的任务工厂。"""
    factory = SimpleNamespace(
        list_task_details=Mock(return_value=[]),
        get_stats=Mock(return_value={"total_submitted": 0}),
    )
    app = FastAPI()
    app.state.task_factory = factory
    app.include_router(rest_api.router)

    with TestClient(app) as client:
        response = client.get("/api/v1/tasks")

    assert response.status_code == 200
    factory.list_task_details.assert_called_once_with(limit=20, offset=0)


def test_create_app_stores_injected_task_factory() -> None:
    """create_app 接受组合根注入并写入 app.state。"""
    factory = object()
    app = create_app(task_factory=factory)

    assert app.state.task_factory is factory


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
        status=TaskStatus.RUNNING,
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


def test_get_pending_approval_returns_context(monkeypatch):
    """等待审批的任务返回审批上下文。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.WAITING)
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_pending_approval=Mock(
            return_value={
                "signal": "human_approval",
                "context": {"stage": "HUMAN_INTERVENTION"},
            }
        ),
    )

    with _client(factory, monkeypatch) as client:
        response = client.get("/api/v1/task/task-1/approval")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "WAITING"
    assert body["signal"] == "human_approval"
    assert body["context"]["stage"] == "HUMAN_INTERVENTION"


def test_get_pending_approval_requires_waiting_status(monkeypatch):
    """非等待状态不返回审批上下文。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.RUNNING)
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_pending_approval=Mock(return_value=None),
    )

    with _client(factory, monkeypatch) as client:
        response = client.get("/api/v1/task/task-1/approval")

    assert response.status_code == 404


def test_get_pending_approval_returns_expired_interaction(monkeypatch):
    """等待超时后返回 EXPIRED 的规范 HumanInteraction。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.FAILED)
    interaction = {
        "interaction_id": "hi-task-1",
        "interaction_type": "APPROVAL",
        "interaction_status": "EXPIRED",
    }
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_pending_approval=Mock(
            return_value={
                "signal": "human_approval",
                "context": {"stage": "HUMAN_INTERVENTION"},
                "interaction": interaction,
            }
        ),
    )

    with _client(factory, monkeypatch) as client:
        response = client.get("/api/v1/task/task-1/approval")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "FAILED"
    assert body["interaction"]["interaction_status"] == "EXPIRED"


def test_approve_task_signals_waiting_task(monkeypatch):
    """审批请求转换为任务信号，并补全干预标识。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.WAITING)
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_pending_approval=Mock(
            return_value={
                "signal": "human_approval",
                "context": {"intervention_id": "task-1:HUMAN_INTERVENTION"},
            }
        ),
        signal=Mock(return_value=True),
    )

    with _client(factory, monkeypatch) as client:
        response = client.post(
            "/api/v1/task/task-1/approve",
            json={"decision": "APPROVE", "asset_edits": []},
        )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
    factory.signal.assert_called_once()
    signal_task_id, payload = factory.signal.call_args.args
    assert signal_task_id == "task-1"
    assert payload["decision"] == "APPROVE"
    assert payload["asset_edits"] == []
    assert payload["intervention_id"] == "task-1:HUMAN_INTERVENTION"
    submission = payload["human_interaction_submission"]
    assert submission["interaction_id"] == "task-1:HUMAN_INTERVENTION"
    assert submission["submission_type"] == "APPROVAL"
    assert submission["payload"]["decision"] == "APPROVE"


def test_approve_task_accepts_canonical_response(monkeypatch):
    """简化协议字段可直接提交。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.WAITING)
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_pending_approval=Mock(
            return_value={
                "signal": "human_approval",
                "context": {"intervention_id": "task-1:HUMAN_INTERVENTION"},
            }
        ),
        signal=Mock(return_value=True),
    )

    with _client(factory, monkeypatch) as client:
        response = client.post(
            "/api/v1/task/task-1/approve",
            json={
                "intervention_id": "task-1:HUMAN_INTERVENTION",
                "response_type": "RETRY",
                "response_payload": {"raw_input": "retry"},
            },
        )

    assert response.status_code == 200
    payload = factory.signal.call_args.args[1]
    assert payload["response_type"] == "RETRY"
    assert payload["response_payload"] == {"raw_input": "retry"}
    assert "decision" not in payload


def test_approve_task_rejects_stale_intervention(monkeypatch):
    """旧干预的响应不得唤醒新的审批。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.WAITING)
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        get_pending_approval=Mock(
            return_value={
                "signal": "human_approval",
                "context": {"intervention_id": "task-1:HUMAN_INTERVENTION"},
            }
        ),
        signal=Mock(return_value=True),
    )

    with _client(factory, monkeypatch) as client:
        response = client.post(
            "/api/v1/task/task-1/approve",
            json={"intervention_id": "task-1:OLD", "decision": "APPROVE"},
        )

    assert response.status_code == 409
    factory.signal.assert_not_called()


def test_approve_task_rejects_non_waiting_task(monkeypatch):
    """非等待状态拒绝审批提交。"""
    status = ProcessingStatus(task_id="task-1", status=TaskStatus.RUNNING)
    factory = SimpleNamespace(
        get_status=Mock(return_value=status),
        signal=Mock(return_value=True),
    )

    with _client(factory, monkeypatch) as client:
        response = client.post(
            "/api/v1/task/task-1/approve", json={"decision": "APPROVE"}
        )

    assert response.status_code == 400
    factory.signal.assert_not_called()
