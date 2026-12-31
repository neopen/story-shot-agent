"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: task_init.py
@Description: 任务初始化
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/3/24 21:48
"""

from penshot.adapters.neotask.factory import (
    DEFAULT_TASK_TTL_SECONDS,
    TaskFactory,
    create_task_factory,
)
from penshot.logger import info

# TaskFactory 负责装配 NeoTask 适配器与 PenShot 业务投影
task_factory: TaskFactory | None = None


def init_task_factory(
    max_concurrent: int = 10,
    queue_size: int = 1000,
    *,
    factory: TaskFactory | None = None,
) -> TaskFactory:
    """初始化任务工厂（在应用启动时调用）。

    ``factory`` 用于组合根注入自定义任务运行时；未提供时创建默认实例。
    """
    global task_factory
    task_factory = factory or create_task_factory(
        max_concurrent=max_concurrent,
        queue_size=queue_size,
        task_ttl_seconds=DEFAULT_TASK_TTL_SECONDS,
    )
    return task_factory


def get_task_factory() -> TaskFactory:
    """获取任务工厂实例"""
    if task_factory is None:
        init_task_factory()
    assert task_factory is not None
    return task_factory


# ============================================================================
# 应用启动/关闭钩子
# ============================================================================


async def startup_with_recovery(factory: TaskFactory | None = None) -> None:
    """带任务恢复的启动流程。

    ``factory`` 为组合根注入的自定义任务工厂；未提供时初始化默认实例。
    """
    # 1. 初始化任务工厂（显式注入优先）
    if factory is not None:
        init_task_factory(factory=factory)
    else:
        init_task_factory(max_concurrent=10, queue_size=1000)
    factory = get_task_factory()

    # 2. 获取未完成的任务
    pending_tasks = factory.get_pending_tasks()

    if pending_tasks:
        info(f"发现 {len(pending_tasks)} 个未完成的任务")

        # 3. 显示任务信息
        for task in pending_tasks:
            info(
                f"  任务: {task.get('task_id')}, 状态: {task.get('status')}, 阶段: {task.get('stage')}"
            )

        # 4. 恢复任务
        factory.recover_pending_tasks(max_age_hours=2)

    # 5. 恢复等待人工审批的任务：重新执行到审批节点并重新注册提示
    waiting_approvals = factory.get_waiting_approval_tasks()
    if waiting_approvals:
        info(f"发现 {len(waiting_approvals)} 个等待人工审批的任务")
        for task in waiting_approvals:
            info(
                f"  任务: {task.get('task_id')}, 状态: {task.get('status')}, "
                f"阶段: {task.get('stage')}"
            )
        factory.recover_waiting_approval_tasks(max_age_hours=2)

    info("服务启动完成，队列状态:")
    info(f"  队列长度: {factory.get_queue_status()['queue_length']}")
    info(f"  活跃任务: {factory.get_queue_status()['active_tasks']}")


async def shutdown_event() -> None:
    """应用关闭时执行"""
    factory = get_task_factory()
    await factory.shutdown(wait_for_completion=True, timeout=30)
    info("REST API 服务器已关闭")
