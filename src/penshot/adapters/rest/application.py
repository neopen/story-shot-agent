"""REST 应用装配：中间件、异常处理、生命周期与路由注册。"""

import os
import time
import traceback
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from penshot import __version__
from penshot.adapters.neotask import TaskFactory, startup_with_recovery
from penshot.adapters.rest.dev_proxy import router as proxy_router
from penshot.adapters.rest.health import router as index_router
from penshot.adapters.rest.routes import router as rest_router
from penshot.config.config import get_settings
from penshot.core.contracts.errors import error_from_http_status
from penshot.harness.context.shot_context import script_id_ctx, user_id_ctx
from penshot.logger import error
from penshot.utils.path_utils import PathResolver


class RequestContextMiddleware(BaseHTTPMiddleware):
    """为每个 HTTP 请求注入脚本与用户上下文变量。"""

    async def dispatch(self, request: Request, call_next):
        script_id = str(uuid.uuid4())
        user_id = request.headers.get("X-User-ID", "anonymous")

        script_token = script_id_ctx.set(script_id)
        user_token = user_id_ctx.set(user_id)

        try:
            return await call_next(request)
        finally:
            script_id_ctx.reset(script_token)
            user_id_ctx.reset(user_token)


async def app_startup():
    """应用启动时创建本地数据目录。"""
    data_paths = get_settings().get_data_paths()
    output_dir = os.path.join(
        PathResolver.get_project_root(), data_paths["data_output"]
    )
    os.makedirs(output_dir, exist_ok=True)
    memory_dir = os.path.join(
        PathResolver.get_project_root(), data_paths["data_memory"]
    )
    os.makedirs(memory_dir, exist_ok=True)
    knowledge_dir = os.path.join(
        PathResolver.get_project_root(), data_paths["data_knowledge"]
    )
    os.makedirs(knowledge_dir, exist_ok=True)
    template_dir = os.path.join(
        PathResolver.get_project_root(), data_paths["data_model"]
    )
    os.makedirs(template_dir, exist_ok=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await app_startup()
    await startup_with_recovery(app.state.task_factory)
    try:
        yield
    finally:
        # 关闭任务工厂，并兜底释放所有检查点 SQLite 连接
        from penshot.adapters.neotask import shutdown_event
        from penshot.engine.community.workflow.workflow_checkpointer import (
            close_all_checkpointers,
        )

        await shutdown_event()
        close_all_checkpointers()


def create_app(task_factory: TaskFactory | None = None) -> FastAPI:
    """创建并配置 PenShot REST 应用。

    ``task_factory`` 允许组合根注入自定义任务运行时；路由通过
    ``app.state.task_factory`` 解析，未注入时回退进程级默认工厂。
    """
    application = FastAPI(
        title="剧本分镜智能体服务",
        description="一个能够将剧本智能拆分为短视频脚本单元的API服务",
        version=__version__,
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    application.state.task_factory = task_factory

    # CORS 来源统一从 Settings（PENSHOT_API__CORS_ORIGINS）读取；
    # APP_CORS 仅作为显式覆盖。通配来源不携带凭证，避免任意站点读取用户会话。
    cors_env = os.environ.get("APP_CORS", "").strip()
    if cors_env:
        cors_origins = (
            ["http://localhost:8000", "*"] if cors_env == "1" else cors_env.split(";")
        )
    else:
        cors_origins = list(get_settings().api.cors_origins)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials="*" not in cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(RequestContextMiddleware)

    @application.middleware("http")
    async def add_cache_control_header(request, call_next):
        start_time = time.time()
        response = await call_next(request)
        process_time = time.time() - start_time
        response.headers["X-Process-Time"] = str(process_time)
        response.headers["Cache-Control"] = "max-age=0"
        return response

    @application.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        """全局 HTTP 异常处理器，输出共享契约规范错误对象。"""
        error(f"[ERROR] HTTPException: {exc.status_code} - {exc.detail}")
        if exc.status_code >= 500:
            # 5xx 响应不向客户端泄漏内部异常文本，详细原因已写入服务端日志
            message = "内部服务器错误"
        elif isinstance(exc.detail, str):
            message = exc.detail
        else:
            message = str(exc.detail or "Request failed")
        error_object = error_from_http_status(
            exc.status_code,
            message,
            operation=f"{request.method} {request.url.path}",
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": error_object,
                "status_code": exc.status_code,
                "path": request.url.path,
            },
        )

    @application.exception_handler(Exception)
    async def general_exception_handler(request: Request, exc: Exception):
        """全局未处理异常处理器，输出共享契约规范错误对象。"""
        error(f"[ERROR] Unhandled exception: {exc!s}")
        traceback.print_exc()
        error_object = error_from_http_status(
            500, "内部服务器错误", operation=f"{request.method} {request.url.path}"
        )
        return JSONResponse(
            status_code=500,
            content={
                "error": error_object,
                "status_code": 500,
                "path": request.url.path,
            },
        )

    application.include_router(proxy_router)
    application.include_router(rest_router)
    application.include_router(index_router)
    return application


app = create_app()
