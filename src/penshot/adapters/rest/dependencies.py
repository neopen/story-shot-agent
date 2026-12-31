"""REST 路由共享依赖与子路由工厂。"""

from typing import Any

from fastapi import APIRouter, Request

from penshot.adapters.neotask.init import get_task_factory
from penshot.adapters.rest.schemas import ErrorResponse

DEFAULT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
}


def create_router() -> APIRouter:
    """创建带统一错误响应声明的业务子路由（标签与前缀由聚合路由统一注入）。"""
    return APIRouter(responses=DEFAULT_ERROR_RESPONSES)


def resolve_task_factory(request: Request) -> Any:
    """从应用组合根解析任务工厂。

    ``create_app(task_factory=...)`` 注入的实例存放在 ``app.state``；
    未注入时回退进程级默认工厂，保持模块级启动入口的兼容行为。
    """
    factory = getattr(request.app.state, "task_factory", None)
    if factory is not None:
        return factory
    return get_task_factory()
