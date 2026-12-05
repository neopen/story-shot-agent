"""任务生命周期端口协议。

Harness 只依赖这些协议完成状态机与运行控制，具体存储与工作流实现由
装配层注入，避免 Harness 反向依赖 ``engine.community``、``agents`` 或
可选基础设施（Redis / NeoTask）。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TaskStorePort(Protocol):
    """任务记录存储端口。"""

    def create_task(
        self, task_id: str, record: dict[str, Any], raw_config: Any = None
    ) -> None:
        """写入新任务记录。"""

    def read_task(self, task_id: str) -> dict[str, Any] | None:
        """读取任务记录。"""

    def write_task(self, task_id: str, record: dict[str, Any]) -> bool:
        """覆盖写入任务记录。"""

    def update_task(
        self, task_id: str, updater: Callable[[dict[str, Any]], None]
    ) -> bool:
        """在存储锁内完成读-改-写。"""

    def delete_task(self, task_id: str) -> bool:
        """删除任务记录。"""

    def list_task_ids(self) -> list[str]:
        """列出全部任务标识。"""

    def get_raw_config(self, task_id: str) -> Any:
        """读取仅进程内保存的原始配置对象。"""

    def import_snapshot(self, snapshot: dict[str, Any]) -> str:
        """从快照导入任务记录并返回任务标识。"""


@runtime_checkable
class WorkflowFactoryPort(Protocol):
    """按任务创建可执行工作流的工厂端口。"""

    def __call__(self, script_id: str, task_id: str, config: Any | None = None) -> Any:
        """创建并返回工作流实例。"""


__all__ = ["TaskStorePort", "WorkflowFactoryPort"]
