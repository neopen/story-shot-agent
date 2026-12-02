"""SDK 公共类型。"""

from dataclasses import dataclass
from typing import Any

from penshot.harness.lifecycle.task_models import TaskStatus


@dataclass
class PenshotResult:
    """Penshot 执行结果。"""

    task_id: str
    success: bool
    status: TaskStatus
    data: dict[str, Any] | None = None
    error: str | None = None
    processing_time_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return {
            "task_id": self.task_id,
            "success": self.success,
            "status": self.status,
            "data": self.data,
            "error": self.error,
            "processing_time_ms": self.processing_time_ms,
        }


__all__ = ["PenshotResult"]
