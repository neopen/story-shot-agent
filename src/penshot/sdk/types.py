"""SDK 公共类型。"""

from dataclasses import dataclass
from typing import Any

from penshot.core.domain.tasks import TaskQueryStatus, TaskStatus


@dataclass
class PenshotResult:
    """Penshot 执行结果。"""

    task_id: str
    success: bool
    status: TaskStatus | TaskQueryStatus
    data: dict[str, Any] | None = None
    error: str | None = None
    error_info: dict[str, Any] | None = None
    agent_result: dict[str, Any] | None = None
    execution_result: dict[str, Any] | None = None
    processing_time_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return {
            "task_id": self.task_id,
            "success": self.success,
            "status": getattr(self.status, "value", self.status),
            "data": self.data,
            "error": self.error,
            "error_info": self.error_info,
            "agent_result": self.agent_result,
            "execution_result": self.execution_result,
            "processing_time_ms": self.processing_time_ms,
        }


__all__ = ["PenshotResult"]
