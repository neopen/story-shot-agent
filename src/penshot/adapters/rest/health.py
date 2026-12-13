"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: index_api.py
@Description: FastAPI应用，提供索引接口
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2025/10/22 23:40
"""

from fastapi import APIRouter

from penshot.core.domain.media import VideoStyle
from penshot.version import __version__

router = APIRouter(tags=["Penshot"])


@router.get("/")
def read_root():
    """
    根路径，提供API信息
    """
    return {
        "message": "剧本分镜智能体服务",
        "version": __version__,
        "docs": "/docs",
        "redoc": "/redoc",
    }


@router.get("/health")
def health_check():
    """
    健康检查接口
    """
    return {"status": "healthy"}


@router.get("/config/styles")
def get_supported_styles():
    """
    获取支持的视频风格列表
    """
    return {
        "supported_styles": [style.value for style in VideoStyle],
        "default_style": "realistic",
    }
