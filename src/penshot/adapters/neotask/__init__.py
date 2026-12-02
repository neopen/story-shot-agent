"""NeoTask 外部任务系统适配：队列、Worker、客户端与状态映射。"""

from .adapter import NeoTaskAdapter
from .factory import DEFAULT_TASK_TTL_SECONDS, TaskFactory, create_task_factory
from .init import (
    get_task_factory,
    init_task_factory,
    shutdown_event,
    startup_with_recovery,
)
from .processor import AsyncTaskProcessor

__all__ = [
    "DEFAULT_TASK_TTL_SECONDS",
    "AsyncTaskProcessor",
    "NeoTaskAdapter",
    "TaskFactory",
    "create_task_factory",
    "get_task_factory",
    "init_task_factory",
    "shutdown_event",
    "startup_with_recovery",
]
