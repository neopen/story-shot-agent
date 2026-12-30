"""REST 路由聚合入口：挂载按职责拆分的业务子路由到 /api/v1。"""

from fastapi import APIRouter

from penshot.adapters.rest.approval_routes import router as approval_router
from penshot.adapters.rest.batch_routes import router as batch_router
from penshot.adapters.rest.dependencies import DEFAULT_ERROR_RESPONSES
from penshot.adapters.rest.script_routes import router as script_router
from penshot.adapters.rest.storyboard_routes import router as storyboard_router
from penshot.adapters.rest.system_routes import router as system_router
from penshot.adapters.rest.task_routes import router as task_router

router = APIRouter(
    prefix="/api/v1",
    tags=["Penshot"],
    responses=DEFAULT_ERROR_RESPONSES,
)

router.include_router(storyboard_router)
router.include_router(script_router)
router.include_router(batch_router)
router.include_router(task_router)
router.include_router(approval_router)
router.include_router(system_router)
