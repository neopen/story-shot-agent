"""任务管理路由：状态/结果查询、取消、列表、队列与恢复。"""

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, HTTPException, Query, status

from penshot.adapters.rest.dependencies import (
    create_router,
    resolve_task_factory,
)
from penshot.adapters.rest.schemas import (
    CancelTaskResponse,
    ProcessResult,
    TaskListResponse,
)
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.tasks import ProcessingStatus, TaskStatus

router = create_router()


@router.get("/status/{task_id}", response_model=ProcessingStatus)
def get_task_status(task_id: str, factory: Any = Depends(resolve_task_factory)):
    """
    获取任务状态（增强版）

    - **task_id**: 任务ID
    """
    task_status = factory.get_status(task_id)

    if not task_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"任务不存在: {task_id}"
        )

    # 获取详细进度信息
    task = factory.get_task(task_id)
    if task:
        # 添加当前阶段
        current_stage_code = task.get("current_stage")
        if current_stage_code:
            task_status.current_stage = current_stage_code

            # 获取阶段中文名称
            stage = PlanStage.from_code(current_stage_code)
            if stage:
                task_status.stage_name = stage.name

        # 添加阶段进度详情
        progress_details = task.get("progress_details")
        if progress_details:
            # 转换阶段代码为中文名称
            formatted_details = {}
            for stage_code, detail in progress_details.items():
                stage = PlanStage.from_code(stage_code)
                if stage:
                    formatted_details[stage.name] = {
                        "code": stage_code,
                        "progress": detail.get("progress", 0),
                        "status": detail.get("status", "pending"),
                        "started_at": detail.get("started_at"),
                        "completed_at": detail.get("completed_at"),
                        "details": detail.get("details"),
                    }
                else:
                    formatted_details[stage_code] = detail
            task_status.stages_progress = formatted_details

    return task_status


@router.get("/result/{task_id}", response_model=ProcessResult)
def get_task_result(task_id: str, factory: Any = Depends(resolve_task_factory)):
    """
    获取任务结果

    - **task_id**: 任务ID
    """
    result = factory.get_result(task_id)

    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"任务不存在: {task_id}"
        )

    # 任务处理中
    message = result.error if not result.success else None
    if result.status in [
        TaskStatus.PENDING,
        TaskStatus.SCHEDULED,
        TaskStatus.RUNNING,
        TaskStatus.WAITING,
    ]:
        # raise HTTPException(
        #     status_code=status.HTTP_202_ACCEPTED,
        #     detail=f"任务仍在处理中，当前状态: {result.status}"
        # )
        message = f"任务仍在处理中，当前状态: {result.status}"

    return ProcessResult(
        task_id=result.task_id,
        script_id="",
        success=result.success,
        status=result.status,
        data=result.data,
        message=message,
        error_info=result.error_info,
        agent_result=result.agent_result,
        execution_result=result.execution_result,
        processing_time_ms=result.processing_time_ms,
        created_at=result.created_at,
        completed_at=result.completed_at,
    )


@router.delete("/task/{task_id}", response_model=CancelTaskResponse)
def cancel_task(task_id: str, factory: Any = Depends(resolve_task_factory)):
    """
    取消任务

    - **task_id**: 任务ID
    """
    # 先检查任务是否存在
    task_status = factory.get_status(task_id)
    if not task_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"任务不存在: {task_id}"
        )

    if task_status.status.is_completed():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"任务已结束，无法取消: {task_status.status}",
        )

    # 取消任务
    success = factory.cancel(task_id)

    return CancelTaskResponse(
        task_id=task_id,
        status=TaskStatus.CANCELLED if success else TaskStatus.FAILED,
        message="任务已取消" if success else "取消失败，无法取消",
        cancelled_at=datetime.now(timezone.utc),
    )


@router.get("/tasks", response_model=TaskListResponse)
def list_tasks(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    factory: Any = Depends(resolve_task_factory),
):
    """
    列出任务列表

    - **limit**: 返回数量限制（1-100）
    - **offset**: 分页偏移量
    """
    tasks = factory.list_task_details(limit=limit, offset=offset)
    stats = factory.get_stats()

    return TaskListResponse(
        tasks=tasks,
        total=stats.get("total_submitted", 0),
        page=offset // limit + 1,
        page_size=limit,
    )


@router.get("/queue/status")
def get_queue_status(factory: Any = Depends(resolve_task_factory)):
    """
    获取队列状态

    返回当前任务队列的详细信息
    """
    return factory.get_queue_status()


@router.get("/stats")
def get_stats(factory: Any = Depends(resolve_task_factory)):
    """
    获取处理器统计信息

    返回任务处理的统计信息
    """
    return factory.get_stats()


@router.get("/pending-tasks")
def get_pending_tasks(
    max_age_hours: int = 2,
    include_older: bool = False,
    factory: Any = Depends(resolve_task_factory),
):
    """
    获取所有未完成的任务

    - **max_age_hours**: 最大任务年龄（小时），默认2小时
    - **include_older**: 是否包含超过时间范围的任务，默认False
    """
    if include_older:
        # 获取所有未完成任务（不限时间）
        all_pending = factory.get_pending_tasks(max_age_hours=999)
    else:
        # 只获取指定时间内的任务
        all_pending = factory.get_pending_tasks(max_age_hours=max_age_hours)

    # 分类统计
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max_age_hours)

    within_range = []
    out_of_range = []

    for task in all_pending:
        created_at = task.get("created_at")
        if created_at:
            try:
                if isinstance(created_at, str):
                    created_at_dt = datetime.fromisoformat(created_at)
                else:
                    created_at_dt = created_at

                if created_at_dt >= cutoff:
                    within_range.append(task)
                else:
                    out_of_range.append(task)
            except Exception:
                within_range.append(task)  # 解析失败默认在范围内
        else:
            within_range.append(task)

    return {
        "total_pending": len(all_pending),
        "within_range": {
            "count": len(within_range),
            "max_age_hours": max_age_hours,
            "cutoff_time": cutoff.isoformat(),
            "tasks": [
                {
                    "task_id": t.get("task_id"),
                    "status": t.get("status"),
                    "stage": t.get("stage"),
                    "progress": t.get("progress"),
                    "created_at": t.get("created_at"),
                }
                for t in within_range[:50]  # 限制返回数量
            ],
        },
        "out_of_range": {
            "count": len(out_of_range),
            "tasks": [
                {
                    "task_id": t.get("task_id"),
                    "status": t.get("status"),
                    "created_at": t.get("created_at"),
                }
                for t in out_of_range[:10]
            ]
            if include_older
            else None,
        },
    }


@router.post("/recover-tasks")
async def recover_tasks(
    max_age_hours: int = 2, factory: Any = Depends(resolve_task_factory)
):
    """
    手动触发任务恢复

    - **max_age_hours**: 恢复多少小时内的任务，默认2小时
    """
    recovered_count = factory.recover_pending_tasks(max_age_hours=max_age_hours)

    return {
        "recovered_count": recovered_count,
        "max_age_hours": max_age_hours,
        "message": f"已恢复 {recovered_count} 个任务（{max_age_hours}小时内）",
    }
