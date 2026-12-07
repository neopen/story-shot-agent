"""请求级上下文变量；本模块不得依赖 Web 框架。"""

import contextvars

# 定义 request 级别的上下文变量，默认值为 None
script_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "script_id", default=None
)
user_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "user_id", default=None
)
session_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "user_id", default=None
)
