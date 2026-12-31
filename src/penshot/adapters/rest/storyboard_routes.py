"""分镜生成路由：异步提交与同步直出。"""

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, HTTPException, status

from penshot.adapters.rest.dependencies import (
    create_router,
    resolve_task_factory,
)
from penshot.adapters.rest.schemas import (
    ProcessRequest,
    ProcessResult,
    SyncProcessRequest,
)
from penshot.core.domain.tasks import TaskStatus
from penshot.harness.context.shot_context import script_id_ctx
from penshot.logger import error, info, log_with_context
from penshot.utils.log_utils import print_log_exception

router = create_router()


@router.post("/storyboard", response_model=ProcessResult)
def generate_storyboard(
    request: ProcessRequest, factory: Any = Depends(resolve_task_factory)
) -> ProcessResult:
    """
    分镜生成接口（异步）

    提交剧本进行分镜生成，立即返回任务ID

    - **script**: 剧本文本内容
    - **task_id**: 可选，自定义任务ID
    - **language**: 输出语言 (zh/en)
    - **config**: 可选配置参数
    - **callback_url**: 回调URL（可选）
    """
    try:
        log_with_context(
            "INFO",
            "接收到分镜生成请求",
            {
                "script_id": request.script_id,
                "script_length": len(request.script),
                "language": request.language,
            },
        )

        # 设置上下文
        if request.script_id:
            script_id_ctx.set(request.script_id)

        # 语言随任务配置传给工作流，不再改写进程级语言状态

        # 提交任务到工厂
        script_id, task_id = factory.submit(
            script=request.script,
            script_id=request.script_id,
            style=request.style,
            config=request.config,
            language=request.language,
            callback_url=request.callback_url,
            asset_manifest=request.asset_manifest,
        )

        info(f"任务创建成功: {task_id}")

        return ProcessResult(
            success=True,
            task_id=task_id,
            script_id=script_id,
            status=TaskStatus.PENDING,
            message="任务已提交，请使用任务ID查询状态",
            created_at=datetime.now(timezone.utc),
        )

    except ValueError as e:
        print_log_exception()
        error(f"参数错误: {e!s}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        print_log_exception()
        error(f"分镜生成失败: {e!s}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="内部服务器错误",
        )


@router.post("/storyboard/sync", response_model=ProcessResult)
async def generate_storyboard_sync(request: SyncProcessRequest):
    """
    同步分镜生成接口

    等待任务完成后返回结果
    """
    try:
        log_with_context(
            "INFO", "接收到同步分镜生成请求", {"script_length": len(request.script)}
        )

        # 社区版同步入口：原生流水线，不依赖任务队列
        from penshot.engine.community.response import plan_to_breakdown

        outcome = await asyncio.to_thread(
            plan_to_breakdown,
            request.script,
            language=request.language.value,
            asset_manifest=request.asset_manifest,
            script_id=request.script_id,
        )

        now = datetime.now(timezone.utc)
        return ProcessResult(
            task_id=outcome.task_id,
            script_id=outcome.script_id,
            success=True,
            status=TaskStatus.SUCCEEDED,
            data=outcome.data,
            processing_time_ms=outcome.processing_time_ms,
            created_at=now,
            completed_at=now,
        )

    except HTTPException:
        raise
    except Exception as e:
        print_log_exception()
        error(f"同步分镜生成失败: {e!s}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="内部服务器错误",
        )
