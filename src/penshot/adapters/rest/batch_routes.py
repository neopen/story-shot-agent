"""批量处理路由：批量提交、批量同步与批次状态/结果查询。"""

import asyncio
import functools
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, HTTPException, status

from penshot.adapters.rest.dependencies import (
    create_router,
    resolve_task_factory,
)
from penshot.adapters.rest.schemas import (
    BatchProcessRequest,
    BatchProcessResult,
    ProcessResult,
)
from penshot.core.domain.tasks import (
    ProcessingStatus,
    TaskQueryStatus,
    TaskResponse,
    TaskStatus,
)
from penshot.logger import error, log_with_context
from penshot.utils.log_utils import print_log_exception

router = create_router()


@router.post("/storyboard/batch", response_model=BatchProcessResult)
def batch_process_scripts(
    request: BatchProcessRequest, factory: Any = Depends(resolve_task_factory)
) -> BatchProcessResult:
    """
    批量处理多个剧本（异步）
    """
    try:
        batch_id = request.batch_id or str(uuid.uuid4())

        log_with_context(
            "INFO",
            "接收到批量处理请求",
            {"batch_id": batch_id, "script_count": len(request.scripts)},
        )

        # 限制批量大小
        max_batch_size = 50
        if len(request.scripts) > max_batch_size:
            raise ValueError(f"批量处理最多支持 {max_batch_size} 个剧本")

        # 使用工厂的批量提交方法
        batch_response = factory.batch_submit(
            scripts=request.scripts,
            config=request.config,
            language=request.language,
            asset_manifests=request.asset_manifests,
            batch_id=batch_id,
        )

        # 返回批次状态，包含已创建的任务信息
        return BatchProcessResult(
            batch_id=batch_response.batch_id,
            total_tasks=batch_response.total_tasks,
            success_tasks=0,
            failed_tasks=0,
            processing_tasks=0,
            pending_tasks=batch_response.total_tasks,
            results=[
                ProcessingStatus(
                    task_id=tid,
                    status=TaskStatus.PENDING,
                    stage="submitted",
                    progress=0,
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
                for tid in batch_response.task_ids
            ],
            created_at=batch_response.created_at,
        )

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        print_log_exception()
        error(f"批量处理创建失败: {e!s}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="批量处理创建失败",
        )


@router.post("/storyboard/batch/sync", response_model=list[ProcessResult])
async def batch_process_scripts_sync(
    request: BatchProcessRequest, factory: Any = Depends(resolve_task_factory)
):
    """
    批量处理多个剧本（同步，等待全部完成）
    """
    try:
        log_with_context(
            "INFO", "接收到同步批量处理请求", {"script_count": len(request.scripts)}
        )

        # 限制批量大小（同步模式限制更小）
        max_batch_size = 20
        if len(request.scripts) > max_batch_size:
            raise ValueError(f"同步批量处理最多支持 {max_batch_size} 个剧本")

        # 使用 functools.partial 绑定参数
        func = functools.partial(
            factory.batch,
            scripts=request.scripts,
            config=request.config,
            language=request.language,
            timeout=600,  # 10分钟超时
            asset_manifests=request.asset_manifests,
        )

        # 将同步阻塞操作放到线程池中执行
        results: list[TaskResponse] = await asyncio.to_thread(func)

        # 转换为 ProcessResult 列表
        return [
            ProcessResult(
                task_id=r.task_id,
                script_id="",
                success=r.success,
                status=TaskStatus.SUCCEEDED if r.success else TaskStatus.FAILED,
                data=r.data,
                message=r.error if not r.success else None,
                processing_time_ms=r.processing_time_ms,
                created_at=r.created_at,
                completed_at=r.completed_at,
            )
            for r in results
        ]

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        print_log_exception()
        error(f"同步批量处理失败: {e!s}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="同步批量处理失败",
        )


@router.get("/batch/status/{batch_id}", response_model=BatchProcessResult)
def get_batch_status(batch_id: str, factory: Any = Depends(resolve_task_factory)):
    """
    获取批量任务状态

    - **batch_id**: 批量任务ID
    """
    # 获取批次下所有任务的状态
    batch_statuses = factory.batch_get_status(batch_id)

    if not batch_statuses:
        # 尝试从任务中查找
        tasks = factory.get_tasks_by_batch(batch_id)
        if not tasks:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"批次不存在: {batch_id}"
            )

        # 转换为状态列表
        batch_statuses = []
        for task in tasks:
            batch_statuses.append(
                ProcessingStatus(
                    task_id=task.get("task_id"),
                    status=task.get("status", TaskQueryStatus.UNKNOWN),
                    stage=task.get("stage"),
                    progress=task.get("progress"),
                    created_at=task.get("created_at"),
                    updated_at=task.get("updated_at"),
                    error_message=task.get("error"),
                )
            )

    # 统计状态
    total = len(batch_statuses)
    success = sum(1 for s in batch_statuses if s.status == TaskStatus.SUCCEEDED)
    failed = sum(1 for s in batch_statuses if s.status == TaskStatus.FAILED)
    processing = sum(
        1
        for s in batch_statuses
        if s.status in (TaskStatus.RUNNING, TaskStatus.WAITING)
    )
    pending = sum(1 for s in batch_statuses if s.status == TaskStatus.PENDING)

    return BatchProcessResult(
        batch_id=batch_id,
        total_tasks=total,
        success_tasks=success,
        failed_tasks=failed,
        pending_tasks=pending,
        processing_tasks=processing,
        results=batch_statuses,
        created_at=datetime.now(timezone.utc),
    )


@router.get("/batch/result/{batch_id}")
def get_batch_result(batch_id: str, factory: Any = Depends(resolve_task_factory)):
    """
    获取批量任务结果

    - **batch_id**: 批量任务ID
    """
    results = factory.batch_get_results(batch_id)

    if not results:
        # 尝试从任务中获取
        tasks = factory.get_tasks_by_batch(batch_id)
        if not tasks:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"批次不存在: {batch_id}"
            )

        # 转换为结果列表
        for task in tasks:
            results.append(
                TaskResponse(
                    task_id=task.get("task_id"),
                    success=task.get("status") == TaskStatus.SUCCEEDED,
                    status=task.get("status", TaskQueryStatus.UNKNOWN),
                    data=task.get("result", {}).get("data"),
                    error=task.get("error"),
                    processing_time_ms=None,
                    created_at=task.get("created_at"),
                    completed_at=task.get("completed_at"),
                )
            )

    # 统计信息
    total = len(results)
    completed = sum(1 for r in results if r.success)
    failed = sum(1 for r in results if not r.success and r.status != TaskStatus.PENDING)
    pending = sum(1 for r in results if r.status == TaskStatus.PENDING)

    return {
        "batch_id": batch_id,
        "total_tasks": total,
        "completed_tasks": completed,
        "failed_tasks": failed,
        "pending_tasks": pending,
        "results": [r.to_dict() for r in results],
    }
