"""任务执行端口协议。

任务状态、队列、存储与恢复由 NeoTask 统一管理；PenShot 只定义
创建业务工作流的工厂协议，供执行适配器注入。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class WorkflowFactoryPort(Protocol):
    """按任务创建可执行工作流的工厂端口。"""

    def __call__(self, script_id: str, task_id: str, config: Any | None = None) -> Any:
        """创建并返回工作流实例。"""


__all__ = ["WorkflowFactoryPort"]
