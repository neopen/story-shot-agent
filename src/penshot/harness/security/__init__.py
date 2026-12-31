"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: __init__.py
@Description: 统一安全工具包 - 汇总 SSRF/回调防护与请求配置脱敏。
环境变量引用解析已下沉至 ``penshot.core.security.env_refs``，供配置层与各适配器共用。
``request_config`` 依赖配置模型，故通过 PEP 562 惰性导出，避免 config 与 security 循环导入。
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/11/17
"""

from typing import Any

from penshot.harness.security.ssrf import (
    PinnedCallbackTarget,
    SsrfGuard,
    SsrfPolicy,
    assert_public_ip,
    post_json_pinned,
    resolve_and_pin_callback_target,
    validate_callback_url,
)

__all__ = [
    # ssrf
    "PinnedCallbackTarget",
    "SsrfGuard",
    "SsrfPolicy",
    "assert_public_ip",
    "post_json_pinned",
    "resolve_and_pin_callback_target",
    # request_config（惰性导出）
    "sanitize_batch_config",
    "sanitize_shot_config",
    "validate_callback_url",
]

_REQUEST_CONFIG_EXPORTS = frozenset({"sanitize_batch_config", "sanitize_shot_config"})


def __getattr__(name: str) -> Any:
    if name in _REQUEST_CONFIG_EXPORTS:
        from penshot.harness.security import request_config

        return getattr(request_config, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
