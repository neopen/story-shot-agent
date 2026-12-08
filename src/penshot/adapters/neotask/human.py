"""NeoTask 人工审批适配器。

用 NeoTask 原生信号机制实现工作流暂停/恢复：

1. 节点首次请求审批时，``wait_for_signal_sync`` 把任务置为 ``waiting`` 并
   释放 worker 槽位，随后抛出 ``TaskSuspended``；
2. 本适配器把 ``TaskSuspended`` 转换为领域内的 ``HumanApprovalRequired``；
3. 外部通过 ``pool.signal(task_id, payload)`` 提交审批结果后，任务重新入队，
   节点重新执行并直接拿到 payload。

等待期间会把审批上下文写入 NeoTask checkpoint，供 REST/控制台查询。
"""

from __future__ import annotations

from typing import Any

from neotask import save_checkpoint_sync, wait_for_signal_sync
from neotask.core.signal import TaskSuspended

from penshot.engine.ports.human import HumanApprovalRequired
from penshot.logger import info

#: 人工审批使用的稳定等待键，外部 signal 不区分具体阶段
APPROVAL_SIGNAL = "human_approval"

#: 审批上下文在 NeoTask checkpoint 中的类型标记
APPROVAL_CHECKPOINT_TYPE = "human_approval"


class NeoTaskHumanDecisionPort:
    """通过 NeoTask 任务信号等待人工审批。"""

    def __init__(self, timeout: float | None = None) -> None:
        self._timeout = timeout

    def request_decision(self, context: dict[str, Any]) -> dict[str, Any]:
        """等待外部审批信号；首次调用会暂停任务。"""
        # 审批上下文写入 checkpoint，便于外部查询“在等什么”
        save_checkpoint_sync(
            {
                "type": APPROVAL_CHECKPOINT_TYPE,
                "signal": APPROVAL_SIGNAL,
                "context": context,
            }
        )
        info(
            "任务等待人工审批: "
            f"task_id={context.get('task_id')}, signal={APPROVAL_SIGNAL}"
        )
        try:
            payload = wait_for_signal_sync(APPROVAL_SIGNAL, self._timeout)
        except TaskSuspended as exc:
            raise HumanApprovalRequired(exc.signal) from None
        if isinstance(payload, dict):
            return payload
        return {"decision": payload if payload else "CONTINUE"}


__all__ = [
    "APPROVAL_CHECKPOINT_TYPE",
    "APPROVAL_SIGNAL",
    "NeoTaskHumanDecisionPort",
]
