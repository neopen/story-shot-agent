"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: hf_runtime.py
@Description: HuggingFace 运行时环境配置：镜像端点、Token 与离线开关
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from penshot.logger import info, warning

if TYPE_CHECKING:
    from penshot.config.config_models import AppConfig

# 上一次已生效的 (镜像端点, 是否配置 Token)，用于避免重复写环境变量与重复日志
_applied: tuple[str | None, bool] | None = None


def configure_hf_runtime(app_config: AppConfig | None = None) -> bool:
    """把 HuggingFace 相关配置写入进程环境变量，返回本次是否发生写入。

    HuggingFace 生态通过进程级环境变量读取端点、Token 与离线开关，因此这一步
    必须由真正使用 HuggingFace 的调用方在使用前显式触发，而不是在配置模块
    导入期写入 ``os.environ``：导入期副作用会让不使用 HuggingFace 的进程
    （REST、MCP、纯规则流水线）也被改写环境。

    未显式传入配置时读取当前运行时配置；同一份配置只生效一次。
    """
    if app_config is None:
        # 延迟导入，避免 config 与 providers 之间形成导入环
        from penshot.config.config import get_settings

        app_config = get_settings().app

    signature = (app_config.hf_endpoint, bool(app_config.hf_token))
    global _applied
    if _applied == signature:
        return False

    if app_config.hf_endpoint:
        os.environ["HF_ENDPOINT"] = app_config.hf_endpoint
        info(f"已设置 HuggingFace 镜像端点: {app_config.hf_endpoint}")

    if app_config.hf_token:
        os.environ["HF_TOKEN"] = app_config.hf_token
        info("已设置 HuggingFace API Token")
    else:
        # 没有 Token 时进入离线模式，避免无意义的重试与下载告警
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
        warning("未设置 HF_TOKEN，已启用离线模式，将跳过模型下载")

    _applied = signature
    return True
