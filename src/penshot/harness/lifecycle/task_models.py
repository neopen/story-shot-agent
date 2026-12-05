"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: task_models.py
@Description: API-friendly request/response models for task processing
@Author: neopen (adapted)
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/03/17
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, EnumMeta
from typing import Any

from pydantic import BaseModel, Field

from penshot.core.domain.plan_stages import PlanStage, StageInfo


class TaskStatus(str, Enum):
    """任务流程状态"""

    PENDING = "pending"
    PROCESSING = "processing"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NOT_FOUND = "not_found"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"

    def is_completed(self) -> bool:
        return self in (TaskStatus.SUCCESS, TaskStatus.FAILED, TaskStatus.CANCELLED)


class _TaskStageMeta(EnumMeta):
    """让 ``TaskStage`` 继续暴露 ``PlanStage`` 成员，兼容既有调用方。"""

    def __getattr__(cls, name: str) -> Any:
        plan_stage = getattr(PlanStage, name, None)
        if isinstance(plan_stage, PlanStage):
            return plan_stage
        raise AttributeError(f"type object {cls.__name__!r} has no attribute {name!r}")


class TaskStage(Enum, metaclass=_TaskStageMeta):
    """任务运行生命周期阶段。

    业务阶段的权威定义在 :class:`penshot.core.domain.plan_stages.PlanStage`；
    为兼容既有调用方，``TaskStage`` 通过元类继续暴露 ``PlanStage`` 的全部
    成员，二者共享同一份阶段元数据。
    """

    # 初始化
    INIT = StageInfo("init", "初始化", 0)
    PROCESSING = StageInfo("processing", "流程中", 0)

    # 输出完成
    COMPLETE = StageInfo("complete", "处理完成", 100)

    # 错误处理
    ERROR_HANDLING = StageInfo("error_handling", "错误处理中", 0)

    # 已取消
    CANCELLED = StageInfo("cancelled", "已取消", 0)

    @property
    def code(self) -> str:
        """获取阶段代码"""
        return self.value.code

    @property
    def name(self) -> str:
        """获取阶段中文名称"""
        return self.value.name

    @property
    def weight(self) -> int:
        """获取阶段权重"""
        return self.value.weight

    @classmethod
    def from_code(cls, code: str) -> TaskStage | PlanStage | None:
        """根据代码解析运行生命周期阶段或业务阶段。"""
        for stage in cls:
            if stage.code == code:
                return stage
        return PlanStage.from_code(code)

    def __str__(self) -> str:
        return self.name


class TaskPriority(int, Enum):
    """任务优先级"""

    LOW = 1
    NORMAL = 2
    HIGH = 3
    CRITICAL = 4


class ProcessingStatus(BaseModel):
    """处理状态响应模型（用于轮询/状态接口）"""

    task_id: str
    status: TaskStatus = Field(..., description="任务状态")
    stage: str | None = Field(default=None, description="当前处理阶段（兼容旧版）")
    stage_name: str | None = Field(default=None, description="阶段名称")
    progress: float | None = Field(default=None, ge=0, le=100, description="进度百分比")
    estimated_time_remaining: int | None = Field(
        default=None, description="预估剩余时间（秒）"
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    error_message: str | None = None

    # 新增详细进度字段
    current_stage: str | None = None
    stages_progress: dict[str, Any] | None = Field(
        default=None, description="各阶段进度详情"
    )


class CallbackPayload(BaseModel):
    """回调通知的标准负载"""

    task_id: str
    status: str
    data: dict[str, Any] | None = None
    error_message: str | None = None
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class APIResponse(BaseModel):
    """统一的 API 响应包装"""

    success: bool
    code: int = 200
    message: str | None = None
    data: Any | None = None


@dataclass
class TaskResponse:
    """任务响应数据类"""

    task_id: str
    success: bool
    status: TaskStatus
    data: dict[str, Any] | None = None
    error: str | None = None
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
            "processing_time_ms": self.processing_time_ms,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat()
            if self.completed_at
            else None,
        }


@dataclass
class BatchTaskResponse:
    """批量任务响应数据类"""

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


# 兼容导出名
__all__ = [
    "APIResponse",
    "BatchTaskResponse",
    "CallbackPayload",
    "ProcessingStatus",
    "TaskResponse",
    "TaskStage",
    "TaskStatus",
]
