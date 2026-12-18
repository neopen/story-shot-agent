"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: rest_server.py
@Description: REST API 服务器 - 供非Python智能体通过HTTP调用
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/3/23 18:54
"""

import asyncio
import functools
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator

from penshot.adapters.neotask.human import attach_approval_submission
from penshot.adapters.neotask.init import get_task_factory
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.media import VideoStyle
from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.shot_language import ShotLanguage
from penshot.core.domain.tasks import (
    ProcessingStatus,
    TaskQueryStatus,
    TaskResponse,
    TaskStatus,
)
from penshot.harness.context.shot_context import script_id_ctx
from penshot.harness.security.request_config import (
    sanitize_batch_config as sanitize_request_batch_config,
)
from penshot.harness.security.request_config import (
    sanitize_shot_config as sanitize_request_shot_config,
)
from penshot.harness.security.ssrf import validate_callback_url
from penshot.logger import error, info, log_with_context
from penshot.utils.log_utils import print_log_exception

# ============================================================================
# 扩展的请求/响应模型
# ============================================================================


class TaskListResponse(BaseModel):
    """任务列表响应"""

    tasks: list[dict[str, Any]]
    total: int
    page: int
    page_size: int


class CancelTaskResponse(BaseModel):
    """取消任务响应"""

    task_id: str
    status: str
    message: str
    cancelled_at: datetime


class ApprovalRequest(BaseModel):
    """人工审批请求。

    既支持社区版简化协议（intervention_id/response_type/response_payload），
    也兼容历史字段（decision/asset_edits/raw_input）。
    """

    intervention_id: str | None = Field(
        default=None, description="人工干预标识，用于阻止旧响应覆盖新干预"
    )
    comment: str | None = Field(default=None, description="人工审批意见（可选）")
    response_type: str | None = Field(
        default=None, description="简化协议响应类型，等价于 decision"
    )
    response_payload: dict[str, Any] | None = Field(
        default=None, description="简化协议响应载荷"
    )
    decision: str | None = Field(
        default=None,
        description="审批决策：CONTINUE/APPROVE/RETRY/REPAIR/ESCALATE/ABORT/EDIT_ASSET",
    )
    asset_edits: list[dict[str, Any]] = Field(
        default_factory=list, description="资产提示词编辑记录"
    )
    raw_input: str | None = Field(default=None, description="原始输入，仅用于审计")


class ApprovalStatusResponse(BaseModel):
    """人工审批上下文响应"""

    task_id: str
    status: str
    signal: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    interaction: dict[str, Any] | None = Field(
        default=None, description="共享契约 HumanInteraction 对象"
    )


class ApprovalSubmitResponse(BaseModel):
    """人工审批提交响应"""

    task_id: str
    accepted: bool
    message: str


class SyncProcessRequest(BaseModel):
    """同步处理请求"""

    script: str
    script_id: str | None = None
    language: ShotLanguage = ShotLanguage.ZH
    config: ShotConfig | None = None
    timeout: float = 300
    asset_manifest: dict[str, Any] | None = Field(
        default=None, description="下游回填的资产清单（asset_id -> asset_ref），可选"
    )

    @field_validator("config", mode="after")
    @classmethod
    def sanitize_config(cls, v: ShotConfig | None) -> ShotConfig | None:
        return sanitize_request_shot_config(v)


class ProcessRequest(BaseModel):
    """处理请求数据模型（用于 API 输入）

    Notes:
    - `config` 使用通用字典以保证可序列化并与内部 dataclass 互操作。
    - `script_id` 使用生成器作为默认值。
    """

    script: str = Field(..., min_length=1, description="原始剧本文本")
    style: VideoStyle = Field(
        default=VideoStyle.REALISTIC, min_length=1, description="视频风格"
    )
    config: ShotConfig | None = Field(
        default_factory=ShotConfig, description="处理配置（序列化形式）"
    )
    callback_url: str | None = Field(
        default=None, description="回调URL，处理完成后通知（可选）"
    )
    script_id: str | None = Field(
        default=None,
        description="剧本ID：如果是属于同一个剧本的不同请求，可以使用相同的ID，否则就是不同（可选）",
    )
    language: ShotLanguage | None = Field(
        default=ShotLanguage.ZH, description='剧本语言，例如 "zh" 或 "en"'
    )
    asset_manifest: dict[str, Any] | None = Field(
        default=None, description="下游回填的资产清单（asset_id -> asset_ref），可选"
    )

    @field_validator("language")
    def validate_language(cls, v):
        if v not in {ShotLanguage.ZH, ShotLanguage.EN}:
            raise ValueError("language must be one of: 'zh', 'en'")
        return v

    @field_validator("callback_url")
    @classmethod
    def validate_callback(cls, v: str | None) -> str | None:
        if v is not None:
            return validate_callback_url(v)
        return v

    @field_validator("config", mode="after")
    @classmethod
    def sanitize_config(cls, v: ShotConfig | None) -> ShotConfig | None:
        return sanitize_request_shot_config(v)


class ProcessResult(BaseModel):
    """处理结果响应模型（用于回调和最终响应）"""

    task_id: str
    script_id: str | None = None
    status: TaskStatus = Field(
        ..., description="任务状态（共享契约 TaskState 规范词表）"
    )
    success: bool = False
    data: dict[str, Any] | None = None
    message: str | None = None
    error_info: dict[str, Any] | None = Field(
        default=None, description="共享契约错误对象（失败时）"
    )
    agent_result: dict[str, Any] | None = Field(
        default=None, description="共享契约 Agent Result（成功时）"
    )
    execution_result: dict[str, Any] | None = Field(
        default=None, description="共享契约 Execution Result"
    )
    processing_time_ms: int | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None


class ErrorClassificationResponse(BaseModel):
    """共享契约错误分类。"""

    error_category: str
    severity: str
    retryable: bool
    retry_after_ms: int | None = None


class ErrorModelResponse(BaseModel):
    """共享契约错误对象。"""

    error_code: str
    error_category: str
    message: str
    occurred_at: str
    classification: ErrorClassificationResponse
    context: dict[str, Any] | None = None
    details: dict[str, Any] | None = None
    cause: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    """REST 统一错误响应。"""

    error: ErrorModelResponse
    status_code: int
    path: str | None = None


class BatchProcessResult(BaseModel):
    """批量处理结果模型（API 输出）"""

    batch_id: str
    total_tasks: int
    success_tasks: int
    failed_tasks: int
    pending_tasks: int
    processing_tasks: int
    results: list[ProcessingStatus] = Field(
        default_factory=list,
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BatchProcessRequest(BaseModel):
    """批量处理请求模型（API 输入）"""

    scripts: list[str] = Field(..., description="剧本列表")
    config: dict[str, Any] | None = Field(default_factory=dict)
    batch_id: str | None = None
    language: ShotLanguage = Field(
        default=ShotLanguage.ZH, description='剧本语言，例如 "zh" 或 "en"'
    )
    asset_manifests: list[dict[str, Any] | None] | None = Field(
        default=None,
        description="与 scripts 按下标对应的资产回填清单，可选（允许某条为 null）",
    )

    @field_validator("config", mode="after")
    @classmethod
    def sanitize_batch_config(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return sanitize_request_batch_config(v)

    @field_validator("asset_manifests")
    def validate_asset_manifests(cls, v, info):
        """确保回填清单与剧本数量一一对应"""
        scripts = info.data.get("scripts")
        if v is not None and scripts is not None and len(v) != len(scripts):
            raise ValueError("asset_manifests 长度必须与 scripts 一致")
        return v

    @field_validator("language")
    def validate_language(cls, v):
        if v not in {ShotLanguage.ZH, ShotLanguage.EN}:
            raise ValueError("language must be one of: 'zh', 'en'")
        return v

    @field_validator("scripts")
    def validate_scripts_length(cls, v):
        if not v or len(v) < 1:
            raise ValueError("scripts must contain at least 1 item")
        if len(v) > 50:
            raise ValueError("scripts contains too many items (max 50)")
        return v


# ============================================================================
# 初始化组件
# ============================================================================

router = APIRouter(
    prefix="/api/v1",
    tags=["Penshot"],
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)


def resolve_task_factory(request: Request) -> Any:
    """从应用组合根解析任务工厂。

    ``create_app(task_factory=...)`` 注入的实例存放在 ``app.state``；
    未注入时回退进程级默认工厂，保持模块级启动入口的兼容行为。
    """
    factory = getattr(request.app.state, "task_factory", None)
    if factory is not None:
        return factory
    return get_task_factory()


# ============================================================================
# 分镜生成接口
# ============================================================================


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
            detail=f"内部服务器错误: {e!s}",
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
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)
        )


# ============================================================================
# 批量处理接口
# ============================================================================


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
            detail=f"批量处理创建失败: {e!s}",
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
            detail=f"同步批量处理失败: {e!s}",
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


# ============================================================================
# 任务管理接口
# ============================================================================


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


@router.get("/task/{task_id}/approval", response_model=ApprovalStatusResponse)
def get_task_approval(task_id: str, factory: Any = Depends(resolve_task_factory)):
    """读取任务当前的人工审批上下文。"""
    task_status = factory.get_status(task_id)
    if not task_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"任务不存在: {task_id}"
        )
    approval = factory.get_pending_approval(task_id)
    interaction = approval.get("interaction") if isinstance(approval, dict) else None
    expired = (
        isinstance(interaction, dict)
        and interaction.get("interaction_status") == "EXPIRED"
    )
    if not approval or (task_status.status is not TaskStatus.WAITING and not expired):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"任务当前不在等待人工审批: {task_id}",
        )
    return ApprovalStatusResponse(
        task_id=task_id,
        status=task_status.status.value,
        signal=approval.get("signal"),
        context=approval.get("context") or {},
        interaction=interaction if isinstance(interaction, dict) else None,
    )


@router.post("/task/{task_id}/approve", response_model=ApprovalSubmitResponse)
def approve_task(
    task_id: str,
    request: ApprovalRequest,
    factory: Any = Depends(resolve_task_factory),
):
    """提交人工审批结果并唤醒等待中的任务。"""
    task_status = factory.get_status(task_id)
    if not task_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"任务不存在: {task_id}"
        )
    if task_status.status is not TaskStatus.WAITING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"任务不在等待人工审批: {task_status.status.value}",
        )
    approval = factory.get_pending_approval(task_id)
    if not approval:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="无法读取审批上下文，任务可能已被唤醒",
        )
    expected_intervention = (approval.get("context") or {}).get("intervention_id")
    if (
        request.intervention_id
        and expected_intervention
        and request.intervention_id != expected_intervention
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="审批响应与当前人工干预不匹配",
        )
    payload = request.model_dump(exclude_none=True)
    if not payload.get("decision") and not payload.get("response_type"):
        # 兼容历史客户端：未提供任何决策字段时默认批准
        payload["decision"] = "APPROVE"
    if expected_intervention:
        payload.setdefault("intervention_id", expected_intervention)
    attach_approval_submission(
        payload,
        task_id=task_id,
        interaction=(
            approval.get("interaction")
            if isinstance(approval.get("interaction"), dict)
            else None
        ),
        context=approval.get("context") or {},
    )
    accepted = factory.signal(task_id, payload)
    if not accepted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="审批信号提交失败，任务可能已被唤醒或取消",
        )
    return ApprovalSubmitResponse(
        task_id=task_id,
        accepted=True,
        message="审批已提交，任务将重新调度",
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


# ============================================================================
# 配置接口
# ============================================================================


class PublicConfigResponse(BaseModel):
    """对外公开的脱敏默认配置响应（排除本地路径、数据库连接串与内部客户端密钥对象）"""

    enable_llm: bool = True
    max_total_loops: int = 20
    loop_warning_issued: bool = False
    global_loop_exceeded: bool = False
    use_local_rules: bool = False
    max_shot_duration: float = 60.0
    min_shot_duration: float = 1.0
    default_shot_duration: float = 3.0
    llm_confidence: float = 0.6
    always_enhance: bool = True
    enable_enhance: bool = True
    duration_split_threshold: float = 5.5
    max_fragment_duration: float = 5.0
    min_fragment_duration: float = 1.0
    split_strategy: str = "simple"
    ai_splitter_enabled: bool = True
    video_model: str = ""
    audio_model: str = ""
    default_negative_prompt: str = ""
    default_style: str = ""
    video_seed: int | None = None
    max_prompt_length: int = 200
    min_prompt_length: int = 20
    prompt_length_max_threshold: int = 220
    prompt_length_min_threshold: int = 10
    auto_continue_on_human_intervention: bool = False
    human_intervention_mode: str = "interactive"
    human_intervention_timeout: int = 300
    workflow_timeout: int = 1800
    checkpoint_mode: str = "auto"
    max_checkpoints_per_script: int = 10
    enable_llm_cache: bool = False
    cache_ttl_seconds: int = 300
    cache_mode: str = "strict"
    cache_only_for: list[str] | None = None

    @classmethod
    def from_shot_config(cls, cfg: ShotConfig) -> "PublicConfigResponse":
        data = {
            name: getattr(cfg, name) for name in cls.model_fields if hasattr(cfg, name)
        }
        return cls(**data)


@router.get("/config", response_model=PublicConfigResponse)
def get_default_config() -> PublicConfigResponse:
    """获取默认配置（脱敏后公开配置）"""
    return PublicConfigResponse.from_shot_config(ShotConfig())


@router.get("/languages")
def get_supported_languages():
    """获取支持的语言列表"""
    return {
        "languages": [
            {"code": "zh", "name": "中文"},
            {"code": "en", "name": "English"},
        ],
        "default": "zh",
    }


# ============================================================================
# 健康检查接口
# ============================================================================


@router.get("/health")
def health_check(factory: Any = Depends(resolve_task_factory)):
    """健康检查"""
    stats = factory.get_stats()
    queue_status = factory.get_queue_status()

    return {
        "status": "healthy",
        "service": "penshot",
        # 社区版不提供本地沙箱执行层；缺少共享契约声明即表示不支持
        "capabilities": {"sandbox_execution": False},
        "stats": stats,
        "queue": queue_status,
    }
