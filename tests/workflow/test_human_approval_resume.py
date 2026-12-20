"""真实 LangGraph 检查点下的人工审批暂停/恢复测试。

验证工作流节点抛出 ``HumanApprovalRequired`` 后，检查点停留在人工节点；
恢复执行时前序节点不会重复运行，人工节点能拿到恢复后的审批结果。
"""

from typing import Any, TypedDict

import pytest
from langgraph.graph import END, StateGraph

from penshot.config.shot_config import ShotConfig
from penshot.engine.community.workflow.workflow_checkpointer import WorkflowCheckpointer
from penshot.engine.ports.human import HumanApprovalRequired


class _GraphState(TypedDict):
    before_calls: int
    decision: str


class _SignalPort:
    """模拟 NeoTask：首次请求暂停，恢复重放时返回审批决策。"""

    def __init__(self) -> None:
        self.calls = 0

    def request_decision(self, context: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        if self.calls == 1:
            raise HumanApprovalRequired("human_approval")
        return {
            "intervention_id": context["intervention_id"],
            "decision": "APPROVE",
        }


def _build_graph(saver: Any, port: _SignalPort):
    """构建与真实工作流相同结构的最小 LangGraph 图。"""

    def before(state: _GraphState) -> dict[str, int]:
        return {"before_calls": state["before_calls"] + 1}

    def human(state: _GraphState) -> dict[str, str]:
        decision = port.request_decision(
            {"intervention_id": "task_resume:HUMAN_INTERVENTION"}
        )
        return {"decision": decision["decision"]}

    builder = StateGraph(_GraphState)
    builder.add_node("before", before)
    builder.add_node("human", human)
    builder.set_entry_point("before")
    builder.add_edge("before", "human")
    builder.add_edge("human", END)
    return builder.compile(checkpointer=saver)


class _RecoveryProbePort:
    """模拟重启恢复探测：前两次进入人工节点均暂停，第三次给出审批结果。"""

    def __init__(self) -> None:
        self.calls = 0

    def request_decision(self, context: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        if self.calls <= 2:
            raise HumanApprovalRequired("human_approval")
        return {
            "intervention_id": context["intervention_id"],
            "decision": "APPROVE",
        }


def test_langgraph_resumes_from_checkpoint_after_recovery_probe_pause():
    """恢复探测触发重放后再次暂停，检查点仍停在人工节点且前序节点不重复执行。"""
    checkpointer = WorkflowCheckpointer(
        "script_probe", "task_probe", ShotConfig(checkpoint_mode="memory")
    )
    port = _RecoveryProbePort()
    graph = _build_graph(checkpointer.get_saver(), port)
    config = checkpointer.get_config()

    try:
        with pytest.raises(HumanApprovalRequired):
            graph.invoke({"before_calls": 0, "decision": ""}, config=config)
        assert graph.get_state(config).next == ("human",)

        # 重启恢复探测信号触发从检查点重放，再次进入人工节点并暂停
        with pytest.raises(HumanApprovalRequired):
            graph.invoke(None, config=config)
        assert graph.get_state(config).next == ("human",)

        final = graph.invoke(None, config=config)

        assert final["before_calls"] == 1
        assert final["decision"] == "APPROVE"
        assert port.calls == 3
    finally:
        checkpointer.close()


def test_langgraph_resumes_from_checkpoint_after_approval_pause():
    """暂停后检查点停在人工节点，恢复时前序节点不重复执行。"""
    checkpointer = WorkflowCheckpointer(
        "script_resume", "task_resume", ShotConfig(checkpoint_mode="memory")
    )
    port = _SignalPort()
    graph = _build_graph(checkpointer.get_saver(), port)
    config = checkpointer.get_config()

    try:
        with pytest.raises(HumanApprovalRequired):
            graph.invoke({"before_calls": 0, "decision": ""}, config=config)

        snapshot = graph.get_state(config)
        assert snapshot.next == ("human",)

        final = graph.invoke(None, config=config)

        assert final["before_calls"] == 1
        assert final["decision"] == "APPROVE"
        assert port.calls == 2
    finally:
        checkpointer.close()
