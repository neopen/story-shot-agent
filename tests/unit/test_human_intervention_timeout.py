"""人工审批节点属性与超时默认继续回归测试。"""

from __future__ import annotations

import threading

from penshot.config.shot_config import ShotConfig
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


def test_console_approval_timeout_defaults_to_continue(monkeypatch):
    """控制台审批等待超时后应返回 CONTINUE，并带上 timeout/auto_decision 标记。"""
    release = threading.Event()

    def blocking_read() -> str:
        release.wait(5)
        return "6\n"

    monkeypatch.setattr(
        "penshot.engine.community.workflow.human_decision_intervention.read_console_line",
        blocking_read,
    )
    state = _state()
    state.execution.needs_human_review = True
    state.input.user_config = ShotConfig(human_intervention_timeout=0.05)
    nodes = object.__new__(WorkflowNodes)

    try:
        result = nodes.human_intervention_node(state)
    finally:
        release.set()

    feedback = result.execution.human_feedback
    assert feedback["decision"] == "CONTINUE"
    assert feedback["timeout"] is True
    assert feedback["auto_decision"] is True
    assert result.execution.needs_human_review is False


def test_port_timeout_payload_keeps_timeout_flags_without_human_instance():
    """端口超时返回的 CONTINUE 载荷应保留超时标记，且不依赖已初始化的人工节点实例。"""
    state = _state()
    state.execution.needs_human_review = True
    nodes = object.__new__(WorkflowNodes)

    result = nodes._apply_human_decision(
        state,
        {
            "decision": "CONTINUE",
            "timeout": True,
            "auto_decision": True,
            "reason": "human_intervention_timeout",
            "raw_input": "AUTO_CONTINUE",
        },
    )

    feedback = result.execution.human_feedback
    assert feedback["decision"] == "CONTINUE"
    assert feedback["timeout"] is True
    assert feedback["auto_decision"] is True
    assert feedback["reason"] == "human_intervention_timeout"
