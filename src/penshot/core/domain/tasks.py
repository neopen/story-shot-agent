"""任务 API 模型。

PenShot 只保留对外任务语义与响应模型；任务状态、存储、队列、恢复
由 NeoTask 统一管理，模型不再承载状态机或持久化职责。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    """任务状态（共享契约 TaskState 规范词表）。

    对外 REST/MCP 直接使用规范大写状态，不保留小写兼容值。
    """

    PENDING = "PENDING"
    SCHEDULED = "SCHEDULED"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    PAUSED = "PAUSED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    def is_completed(self) -> bool:
        return self in (TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED)


class TaskQueryStatus(str, Enum):
    """API 查询与等待结果语义，不属于 TaskState 任务状态。"""

    NOT_FOUND = "not_found"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class TaskPriority(int, Enum):
    """任务优先级（共享契约 0–100 规范词表，0 最高）。

    命名级别映射为 CRITICAL=10、HIGH=35、NORMAL=50、LOW=85；
    区间到 NeoTask 0–3 的映射由适配层完成。
    """

    CRITICAL = 10
    HIGH = 35
    NORMAL = 50
    LOW = 85


def normalize_task_priority(value: TaskPriority | int | str) -> int:
    """把优先级入口归一为共享契约 0–100 规范值。"""
    if isinstance(value, TaskPriority):
        return int(value.value)
    if isinstance(value, bool):
        raise TypeError("priority must be an integer between 0 and 100")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("priority must be a non-empty value")
        if text.isdigit():
            return normalize_task_priority(int(text))
        name = text.upper()
        if name in TaskPriority.__members__:
            return int(TaskPriority[name].value)
        raise ValueError(f"unknown task priority: {value!r}")
    if isinstance(value, (int, float)):
        number = round(value)
        if 0 <= number <= 100:
            return number
    raise ValueError("priority must be an integer between 0 and 100")


class ProcessingStatus(BaseModel):
    """处理状态响应模型（用于轮询/状态接口）。"""

    task_id: str
    status: TaskStatus | TaskQueryStatus = Field(..., description="任务状态")
    stage: str | None = Field(default=None, description="当前处理阶段代码")
    stage_name: str | None = Field(default=None, description="阶段名称")
    progress: float | None = Field(default=None, ge=0, le=100, description="进度百分比")
    estimated_time_remaining: int | None = Field(
        default=None, description="预估剩余时间（秒）"
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    error_message: str | None = None
    current_stage: str | None = None
    stages_progress: dict[str, Any] | None = Field(
        default=None, description="各阶段进度详情"
    )


class CallbackPayload(BaseModel):
    """回调通知的标准负载。"""

    task_id: str
    status: str
    data: dict[str, Any] | None = None
    error_message: str | None = None
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class APIResponse(BaseModel):
    """统一的 API 响应包装。"""

    success: bool
    code: int = 200
    message: str | None = None
    data: Any | None = None


@dataclass
class TaskResponse:
    """任务响应数据类。"""

    task_id: str
    success: bool
    status: TaskStatus | TaskQueryStatus
    data: dict[str, Any] | None = None
    error: str | None = None
    error_info: dict[str, Any] | None = None
    agent_result: dict[str, Any] | None = None
    execution_result: dict[str, Any] | None = None
    processing_time_ms: int | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "success": self.success,
            "status": self.status.value
            if hasattr(self.status, "value")
            else self.status,
            "data": self.data,
            "error": self.error,
            "error_info": self.error_info,
            "agent_result": self.agent_result,
            "execution_result": self.execution_result,
            "processing_time_ms": self.processing_time_ms,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat()
            if self.completed_at
            else None,
        }


@dataclass
class BatchTaskResponse:
    """批量任务响应数据类。"""

    batch_id: str
    total_tasks: int
    task_ids: list[str]
    status: TaskStatus
    results: list[TaskResponse] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "total_tasks": self.total_tasks,
            "task_ids": self.task_ids,
            "status": self.status.value
            if hasattr(self.status, "value")
            else self.status,
            "results": [r.to_dict() for r in self.results],
            "created_at": self.created_at.isoformat(),
        }


__all__ = [
    "APIResponse",
    "BatchTaskResponse",
    "CallbackPayload",
    "ProcessingStatus",
    "TaskPriority",
    "TaskQueryStatus",
    "TaskResponse",
    "TaskStatus",
    "normalize_task_priority",
]
