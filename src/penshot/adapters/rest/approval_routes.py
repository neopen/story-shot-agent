"""人工审批路由：读取审批上下文与提交审批结果。"""

from typing import Any

from fastapi import Depends, HTTPException, status

from penshot.adapters.neotask.human import attach_approval_submission
from penshot.adapters.rest.dependencies import (
    create_router,
    resolve_task_factory,
)
from penshot.adapters.rest.schemas import (
    ApprovalRequest,
    ApprovalStatusResponse,
    ApprovalSubmitResponse,
)
from penshot.core.domain.tasks import TaskStatus

router = create_router()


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
