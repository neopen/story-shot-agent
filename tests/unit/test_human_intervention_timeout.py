"""人工审批节点属性回归测试。"""

from __future__ import annotations

from penshot.engine.community.workflow.workflow_nodes import WorkflowNodes
from penshot.engine.community.workflow.workflow_runtime_nodes import (
    WorkflowRuntimeNodesMixin,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState


def _state() -> WorkflowState:
    return WorkflowState.from_raw_script(
        "周宁推门进入客厅。", script_id="SN_HUMAN_TIMEOUT", task_id="TSK_HUMAN_TIMEOUT"
    )


def test_runtime_mixin_declares_required_dependencies():
    """运行时节点混入类必须显式声明依赖属性，支持部分初始化场景。"""
    for attr in (
        "human_intervention",
        "human_decision_port",
        "script_parser",
        "shot_segmenter",
        "video_splitter",
        "prompt_converter",
        "_memory",
        "progress_sink",
        "output_writer",
        "workflow_logger",
        "plugin_registry",
    ):
        assert hasattr(WorkflowRuntimeNodesMixin, attr)


def test_port_decision_without_human_instance():
    """没有初始化人工节点实例时，审批结果仍可写入工作流状态。"""
    state = _state()
    nodes = object.__new__(WorkflowNodes)

    result = nodes._apply_human_decision(state, {"decision": "APPROVE"})

    assert result.execution.human_feedback["decision"] == "APPROVE"
