"""兼容转发：FastAPI 应用实现已迁移至 adapters.rest.application。"""

from penshot.adapters.rest.application import (
    app,
    app_startup,
    create_app,
    lifespan,
)

__all__ = ["app", "app_startup", "create_app", "lifespan"]
