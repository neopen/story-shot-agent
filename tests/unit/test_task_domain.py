"""任务领域模型测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from penshot.core.domain.tasks import (
    BatchTaskResponse,
    ProcessingStatus,
    TaskPriority,
    TaskResponse,
    TaskStatus,
)


def test_task_status_completed_semantics() -> None:
    """只有终态被视为完成。"""
    assert TaskStatus.SUCCESS.is_completed()
    assert TaskStatus.FAILED.is_completed()
    assert TaskStatus.CANCELLED.is_completed()
    assert not TaskStatus.PENDING.is_completed()
    assert not TaskStatus.PROCESSING.is_completed()
    assert not TaskStatus.TIMEOUT.is_completed()


def test_task_priority_values_are_stable() -> None:
    """优先级值保持 1..4，供 NeoTask 映射使用。"""
    assert TaskPriority.LOW.value == 1
    assert TaskPriority.NORMAL.value == 2
    assert TaskPriority.HIGH.value == 3
    assert TaskPriority.CRITICAL.value == 4


def test_task_response_serialization() -> None:
    """任务响应按字符串状态序列化。"""
    response = TaskResponse(
        task_id="TSK-1",
        success=True,
        status=TaskStatus.SUCCESS,
        data={"film_plan": {"schema": "penshot.film_plan"}},
    )

    payload = response.to_dict()

    assert payload["task_id"] == "TSK-1"
    assert payload["status"] == "success"
    assert payload["data"]["film_plan"]["schema"] == "penshot.film_plan"


def test_batch_task_response_serialization() -> None:
    """批量响应保留任务顺序。"""
    batch = BatchTaskResponse(
        batch_id="BCH-1",
        total_tasks=2,
        task_ids=["TSK-1", "TSK-2"],
        status=TaskStatus.PENDING,
    )

    payload = batch.to_dict()

    assert payload["batch_id"] == "BCH-1"
    assert payload["task_ids"] == ["TSK-1", "TSK-2"]
    assert payload["status"] == "pending"


def test_processing_status_progress_bounds() -> None:
    """进度必须在 0..100 之间。"""
    assert ProcessingStatus(task_id="T1", status=TaskStatus.PENDING).progress is None
    assert (
        ProcessingStatus(
            task_id="T1", status=TaskStatus.PROCESSING, progress=100
        ).progress
        == 100
    )

    with pytest.raises(ValidationError):
        ProcessingStatus(task_id="T1", status=TaskStatus.PROCESSING, progress=101)
