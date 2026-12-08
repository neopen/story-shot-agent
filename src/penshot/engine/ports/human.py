"""人工决策端口。

工作流在需要人工审批时通过 ``HumanDecisionPort`` 获取决策：

- 同步社区路径（``penshot.plan()`` / ``--sync``）使用控制台适配器；
- NeoTask 异步路径使用信号适配器，把任务转为 ``waiting`` 并释放 worker 槽位。

端口实现无法当场给出决策时，必须抛出 ``HumanApprovalRequired``，由执行框架
保存等待状态并暂停本次执行；恢复后同一节点会重新执行并直接拿到审批结果。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class HumanApprovalRequired(Exception):
    """工作流需要人工审批，当前执行需要暂停并等待恢复信号。

    该异常只用于工作流内部的暂停语义，不应被当作业务失败处理。
    """

    def __init__(self, signal: str = "human_approval") -> None:
        super().__init__(f"human approval required: {signal}")
        self.signal = signal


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
