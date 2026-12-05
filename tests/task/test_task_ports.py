"""任务端口、存储与阶段下沉的单元测试。"""

from __future__ import annotations

from typing import Any

import pytest

from penshot.core.domain.plan_stages import PlanStage
from penshot.harness.lifecycle.task_lifecycle_service import TaskLifecycleService
from penshot.harness.lifecycle.task_manager import TaskManager
from penshot.harness.lifecycle.task_models import TaskStage
from penshot.harness.lifecycle.task_repository import TaskRepository
from penshot.harness.lifecycle.task_store import InMemoryTaskStore
from penshot.harness.lifecycle.workflow_registry import WorkflowRegistry


def test_in_memory_store_roundtrip() -> None:
    """内存存储应支持创建、读改写、快照与删除。"""
    store = InMemoryTaskStore()
    store.create_task("TSK-1", {"task_id": "TSK-1", "progress": 0})

    assert store.update_task("TSK-1", lambda record: record.update(progress=50))
    assert store.read_task("TSK-1")["progress"] == 50
    assert store.list_task_ids() == ["TSK-1"]

    restored = store.import_snapshot({"task_id": "TSK-2", "progress": 0})
    assert restored == "TSK-2"
    assert store.delete_task("TSK-2") is True


def test_task_repository_delegates_to_injected_store() -> None:
    """仓储只做门面，读写应落到注入的存储后端。"""
    store = InMemoryTaskStore()
    repository = TaskRepository(store=store)
    repository.create_task("TSK-1", {"task_id": "TSK-1"})

    assert repository.read_task("TSK-1") == {"task_id": "TSK-1"}
    assert repository.use_redis is False
    assert repository.redis is None


def test_business_stage_is_authoritative_in_domain() -> None:
    """业务阶段由领域层定义，TaskStage 仅保留兼容访问。"""
    assert TaskStage.PARSING_SCRIPT is PlanStage.PARSING_SCRIPT
    assert TaskStage.from_code("parsing_script") is PlanStage.PARSING_SCRIPT
    assert TaskStage.INIT.code == "init"
    assert PlanStage.SEGMENTING.weight == 25


def test_lifecycle_requires_workflow_factory() -> None:
    """未装配工作流工厂时不得在 Harness 内构造具体实现。"""
    service = TaskLifecycleService(TaskRepository(), WorkflowRegistry())

    with pytest.raises(RuntimeError, match="workflow_factory"):
        service.get_workflow("SN-1", "TSK-1", {})


def test_lifecycle_uses_injected_workflow_factory() -> None:
    """装配层注入的工厂负责创建工作流。"""
    sentinel = object()
    captured: dict[str, Any] = {}

    def factory(script_id: str, task_id: str, config: Any):
        captured.update(script_id=script_id, task_id=task_id, config=config)
        return sentinel

    service = TaskLifecycleService(
        TaskRepository(), WorkflowRegistry(), workflow_factory=factory
    )

    assert service.get_workflow("SN-1", "TSK-1", {"k": 1}) is sentinel
    assert captured == {"script_id": "SN-1", "task_id": "TSK-1", "config": {"k": 1}}


def test_task_manager_accepts_injected_store() -> None:
    """任务管理器应把注入的存储与默认配置工厂传给生命周期服务。"""
    store = InMemoryTaskStore()
    manager = TaskManager(store=store, default_config_factory=lambda: {"style": "x"})

    _, task_id = manager.create_task("测试剧本")
    task = manager.lifecycle_service.get_task(task_id)

    assert task["config"] == {"style": "x"}
    assert task_id in store.list_task_ids()
