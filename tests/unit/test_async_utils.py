"""同步/异步桥接工具测试。"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar

from penshot.utils.async_utils import run_coroutine_sync


def test_run_coroutine_sync_propagates_context_inside_running_loop() -> None:
    """已有事件循环时切线程执行，仍须继承当前 ContextVar 值。"""
    marker: ContextVar[str] = ContextVar("marker", default="missing")

    async def read_marker() -> str:
        return marker.get()

    async def inside_loop() -> str:
        marker.set("zh")
        return run_coroutine_sync(read_marker())

    assert asyncio.run(inside_loop()) == "zh"


def test_run_coroutine_sync_runs_without_running_loop() -> None:
    """没有事件循环时直接在当前线程执行协程。"""

    async def value() -> int:
        return 42

    assert run_coroutine_sync(value()) == 42
