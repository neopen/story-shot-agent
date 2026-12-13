"""Harness 公共扩展端口。

Community 提供可运行的默认实现；Pro 可以通过插件端口替换检查点存储与
可观测性导出，不需要修改工作流实现，也不需要 import
``penshot.engine.community.*``。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class CheckpointPort(Protocol):
    """一次工作流运行使用的检查点视图，契约与 LangGraph saver 解耦。"""

    def get_saver(self) -> Any:
        """返回工作流编译器可接受的检查点保存器。"""
        ...

    def get_config(self) -> dict[str, Any]:
        """返回本次运行的稳定线程配置。"""
        ...

    def cleanup_old_checkpoints(self, keep_count: int = 10) -> None:
        """清理超出保留数量的旧检查点。"""
        ...


@runtime_checkable
class CheckpointStorePort(Protocol):
    """检查点存储端口：按任务创建与释放检查点。"""

    def create(self, script_id: str, task_id: str, config: Any) -> CheckpointPort:
        """创建或复用任务检查点。"""
        ...

    def release(self, script_id: str, task_id: str) -> None:
        """释放任务检查点及其底层连接。"""
        ...


@runtime_checkable
class ObservabilityExporterPort(Protocol):
    """可观测性导出端口。

    实现必须快速返回且不得抛出异常阻断规划；事件是扁平字典，至少包含
    ``event``、``task_id`` 与 ``script_id``。
    """

    def emit(self, event: Mapping[str, Any]) -> None:
        """导出一个结构化事件。"""
        ...


class NoOpObservabilityExporter:
    """社区默认导出器：丢弃所有事件。"""

    is_noop = True

    def emit(self, event: Mapping[str, Any]) -> None:
        """忽略事件。"""
        return None


__all__ = [
    "CheckpointPort",
    "CheckpointStorePort",
    "NoOpObservabilityExporter",
    "ObservabilityExporterPort",
]
