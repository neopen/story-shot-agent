"""SDK 公共类型。"""

from dataclasses import dataclass
from typing import Any, Dict, Optional

from penshot.harness.lifecycle.task_models import TaskStatus


@dataclass
class PenshotResult:
    """Penshot 执行结果。"""

    task_id: str
    success: bool
    status: TaskStatus
    data: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    processing_time_ms: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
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
