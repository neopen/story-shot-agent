"""同步与异步边界桥接工具。"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any, TypeVar, cast

T = TypeVar("T")


def run_coroutine_sync(coroutine: Coroutine[Any, Any, T]) -> T:
    """在同步入口执行协程；当前线程已有事件循环时切换到独立线程。

    切换线程时显式复制当前上下文，否则语言等 ContextVar 在子线程中不可见，
    会让插件增强等回调读取到错误的请求级上下文。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    context = copy_context()
    with ThreadPoolExecutor(max_workers=1) as pool:
        return cast(T, pool.submit(context.run, asyncio.run, coroutine).result())
