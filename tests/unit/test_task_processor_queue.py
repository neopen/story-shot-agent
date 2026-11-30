"""任务处理器兼容导出与 NeoTask 队列行为测试。"""

from __future__ import annotations

import asyncio

import pytest
from neotask import QueueFullError

from penshot.neopen.task.neotask_adapter import NeoTaskAdapter
from penshot.neopen.task.task_factory import TaskFactory
from penshot.neopen.task.task_processor import AsyncTaskProcessor


class _Workflow:
    """暂停执行的工作流桩。"""

    async def run_process(self, script, config, asset_manifest=None):
        await asyncio.Event().wait()
        return {"success": False, "error": "unexpected completion"}


def test_legacy_processor_name_uses_neotask():
    """旧处理器名称不再指向另一套队列实现。"""
    assert AsyncTaskProcessor is NeoTaskAdapter


async def test_native_queue_capacity_rejects_overflow():
    """队列容量由 NeoTask 执行，超额任务保留为原生失败记录。"""
    factory = TaskFactory(max_concurrent=1, queue_size=2)
    repository = factory.task_manager.lifecycle_service.repository
    repository.use_redis = False
    repository.redis = None
    factory.task_manager.lifecycle_service.pipeline_factory = lambda task_id, config: (
        _Workflow()
    )
    factory.processor.pool.pause()
    task_ids = []
    try:
        for script in ("one", "two"):
            _, task_id = factory.submit(script)
            task_ids.append(task_id)

        with pytest.raises(QueueFullError):
            factory.submit("overflow")

        status = factory.get_queue_status()
        assert status["queue_length"] == 2
        assert status["queue_waiting"] == 2
        assert factory.get_stats()["total_submitted"] == 3
        assert factory.get_stats()["peak_queue_size"] == 2
        assert factory.get_stats()["native"]["failed_count"] == 1
        assert all(factory.cancel(task_id) for task_id in task_ids)
    finally:
        await factory.shutdown(wait_for_completion=False, timeout=2)
