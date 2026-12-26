"""系统信息路由：健康检查、默认配置与支持语言。"""

from typing import Any

from fastapi import Depends

from penshot.adapters.rest.dependencies import (
    create_router,
    resolve_task_factory,
)
from penshot.adapters.rest.schemas import PublicConfigResponse
from penshot.config.shot_config import ShotConfig

router = create_router()


@router.get("/config", response_model=PublicConfigResponse)
def get_default_config() -> PublicConfigResponse:
    """获取默认配置（脱敏后公开配置）"""
    return PublicConfigResponse.from_shot_config(ShotConfig())


@router.get("/languages")
def get_supported_languages():
    """获取支持的语言列表"""
    return {
        "languages": [
            {"code": "zh", "name": "中文"},
            {"code": "en", "name": "English"},
        ],
        "default": "zh",
    }


@router.get("/health")
def health_check(factory: Any = Depends(resolve_task_factory)):
    """健康检查"""
    stats = factory.get_stats()
    queue_status = factory.get_queue_status()

    return {
        "status": "healthy",
        "service": "penshot",
        # 社区版不提供本地沙箱执行层；缺少共享契约声明即表示不支持
        "capabilities": {"sandbox_execution": False},
        "stats": stats,
        "queue": queue_status,
    }
