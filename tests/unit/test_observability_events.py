"""工作流可观测性事件覆盖测试。"""

from __future__ import annotations

from typing import Any

from penshot.engine.community.workflow.workflow_logger import WorkflowLogger
from penshot.engine.community.workflow.workflow_models import PipelineState
from penshot.engine.community.workflow.workflow_pipeline import MultiAgentPipeline


class _RecordingExporter:
    """记录导出事件的可观测性实现。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event: Any) -> None:
        self.events.append(dict(event))


def _logger(exporter: _RecordingExporter) -> WorkflowLogger:
    logger = WorkflowLogger("T1", "S1")
    logger.set_exporter(exporter)
    return logger


def test_structured_events_cover_workflow_lifecycle() -> None:
    """工作流生命周期、重试、决策与指标都进入同一导出通道。"""
    exporter = _RecordingExporter()
    logger = _logger(exporter)

    logger.log_workflow_start()
    logger.log_node_enter("parse_script")
    logger.log_node_exit("parse_script")
    logger.log_retry("parse_script", 1, 3)
    logger.log_decision("parse_script", "success")
    logger.log_human_intervention("human_intervention")
    logger.log_metric("audit_score", 88.5, unit="score", labels={"status": "passed"})
    logger.log_workflow_end(True, 1.2)

    assert [event["event"] for event in exporter.events] == [
        "workflow_start",
        "node_enter",
        "node_exit",
        "retry",
        "decision",
        "human_intervention",
        "metric",
        "workflow_end",
    ]
    assert exporter.events[0]["task_id"] == "T1"
    assert exporter.events[0]["script_id"] == "S1"
    assert exporter.events[1]["node"] == "parse_script"

    metric = exporter.events[6]
    assert (metric["name"], metric["value"], metric["unit"]) == (
        "audit_score",
        88.5,
        "score",
    )
    assert metric["labels"] == {"status": "passed"}


def test_decision_wrapper_exports_decision_result() -> None:
    """条件边决策结果会被统一记录。"""
    exporter = _RecordingExporter()
    pipeline = object.__new__(MultiAgentPipeline)
    pipeline.workflow_logger = _logger(exporter)

    wrapped = pipeline._wrap_decision(
        "audit_quality", lambda state: PipelineState.SUCCESS
    )

    assert wrapped(object()) is PipelineState.SUCCESS
    event = exporter.events[-1]
    assert event["event"] == "decision"
    assert event["node"] == "audit_quality"
    assert event["decision"] == "success"


def test_exporter_failure_does_not_break_logging() -> None:
    """导出器异常不得冒泡到工作流。"""

    class _BrokenExporter:
        def emit(self, event: Any) -> None:
            raise RuntimeError("export failed")

    logger = WorkflowLogger("T1", "S1")
    logger.set_exporter(_BrokenExporter())

    logger.log_node_enter("parse_script")
    logger.log_error("parse_script", "boom")
