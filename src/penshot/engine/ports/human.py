"""人工决策端口。

工作流在需要人工审批时通过 ``HumanDecisionPort`` 获取决策：

- 同步社区路径（``penshot.plan()`` / ``--sync``）使用控制台适配器；
- NeoTask 异步路径使用信号适配器，把任务转为 ``waiting`` 并释放 worker 槽位。

端口实现无法当场给出决策时，必须抛出 ``HumanApprovalRequired``，由执行框架
保存等待状态并暂停本次执行；恢复后同一节点会重新执行并直接拿到审批结果。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


class HumanApprovalRequired(Exception):
    """工作流需要人工审批，当前执行需要暂停并等待恢复信号。

    该异常只用于工作流内部的暂停语义，不应被当作业务失败处理。
    """

    def __init__(self, signal: str = "human_approval") -> None:
        super().__init__(f"human approval required: {signal}")
        self.signal = signal


def normalize_human_response(payload: Mapping[str, Any]) -> dict[str, Any]:
    """把外部人工响应统一为工作流使用的决策视图。

    社区版同时接受两种写法：

    - 简化协议：``response_type`` + ``response_payload``
    - 历史别名：``decision`` + ``asset_edits`` + ``raw_input``

    ``response_type`` 优先于 ``decision``，避免旧客户端默认值覆盖规范字段。
    """
    normalized = dict(payload)
    response_payload = payload.get("response_payload")
    response_payload = response_payload if isinstance(response_payload, Mapping) else {}

    decision = payload.get("response_type") or payload.get("decision") or "CONTINUE"
    asset_edits = payload.get("asset_edits")
    if asset_edits is None:
        asset_edits = response_payload.get("asset_edits") or []
    raw_input = (
        payload.get("raw_input") or response_payload.get("raw_input") or str(decision)
    )

    normalized.update(
        {
            "decision": decision,
            "asset_edits": asset_edits,
            "raw_input": raw_input,
        }
    )
    return normalized


@runtime_checkable
class HumanDecisionPort(Protocol):
    """在人工干预节点内获取人工决策。"""

    def request_decision(self, context: dict[str, Any]) -> dict[str, Any]:
        """请求人工决策。

        Args:
            context: 审批上下文（任务、阶段、错误、审计与资产计划摘要）

        Returns:
            至少包含 ``decision`` 的决策字典；可附带 ``asset_edits`` 等字段

        Raises:
            HumanApprovalRequired: 需要暂停当前执行并等待外部恢复
        """
        ...
