"""验证延迟重试与工作流观测接线的最小回归测试。"""

from typing import Any

from penshot.engine.community.workflow.workflow_decision import PipelineDecision
from penshot.engine.community.workflow.workflow_error_handler import (
    ErrorAction,
    NetworkError,
    WorkflowErrorHandler,
)
from penshot.engine.community.workflow.workflow_models import PipelineNode
from penshot.engine.community.workflow.workflow_pipeline import MultiAgentPipeline
from penshot.engine.community.workflow.workflow_state_types import (
    ErrorState,
    ExecutionState,
    InputState,
    WorkflowState,
)


class RecordingLogger:
    """记录调用序列的日志替身，避免测试依赖真实日志文件。"""

    def __init__(self) -> None:
        self.entries: list[tuple[Any, ...]] = []

    def log_node_enter(self, node_name: str, state: Any = None) -> None:
        self.entries.append(("enter", node_name))

    def log_node_exit(
        self,
        node_name: str,
        success: bool = True,
        result: Any = None,
        error: str | None = None,
    ) -> None:
        self.entries.append(("exit", node_name, success))

    def log_performance(
        self, operation: str, duration: float, details: Any = None
    ) -> None:
        self.entries.append(("performance", operation, duration))

    def log_retry(
        self,
        node_name: str,
        retry_count: int,
        max_retries: int,
        reason: str | None = None,
    ) -> None:
        self.entries.append(("retry", node_name, retry_count, max_retries))

    def log_metric(
        self,
        name: str,
        value: float,
        unit: str | None = None,
        labels: Any = None,
    ) -> None:
        self.entries.append(("metric", name, value, labels))


def _state() -> WorkflowState:
    return WorkflowState(input=InputState(raw_script="INT. ROOM - DAY"))


def test_delay_retry_uses_error_source():
    """有来源节点时按阶段重试计数退避，不得访问不存在的 source 字段。"""
    handler = WorkflowErrorHandler(max_retries=3, max_delay=0)
    execution_state = ExecutionState()

    action = handler.handle_error(
        NetworkError("connection reset", source=PipelineNode.CONVERT_PROMPT),
        PipelineNode.CONVERT_PROMPT,
        ErrorState(),
        execution_state,
    )

    assert action is ErrorAction.DELAY_RETRY
    assert execution_state.stage_current_retries[PipelineNode.CONVERT_PROMPT] == 1


def test_delay_retry_without_source_uses_total_retries():
    """无来源节点时回退到全局重试计数，同样不得抛异常。"""
    handler = WorkflowErrorHandler(max_retries=3, max_delay=0)
    execution_state = ExecutionState()
    execution_state.total_retries = 2

    action = handler.handle_error(
        NetworkError("connection reset"),
        None,
        ErrorState(),
        execution_state,
    )

    assert action is ErrorAction.DELAY_RETRY
    assert execution_state.total_retries == 3


def test_decision_logs_stage_retry():
    """阶段重试必须写入结构化重试日志。"""
    logger = RecordingLogger()
    decision = PipelineDecision(workflow_logger=logger)
    state = _state()

    decision._increment_stage_retry(state, PipelineNode.CONVERT_PROMPT)

    assert logger.entries == [("retry", "convert_prompt", 1, 3)]


def test_pipeline_wraps_node_with_lifecycle_and_duration():
    """节点包装应记录进入、退出与耗时，并原样返回状态。"""
    pipeline = object.__new__(MultiAgentPipeline)
    pipeline.workflow_logger = RecordingLogger()

    def node(graph_state: WorkflowState) -> WorkflowState:
        return graph_state

    wrapped = pipeline._wrap_node("parse_script", node)
    state = _state()

    assert wrapped(state) is state

    entries = pipeline.workflow_logger.entries
    assert ("enter", "parse_script") in entries
    assert ("exit", "parse_script", True) in entries
    assert any(
        entry[0] == "performance" and entry[1] == "parse_script" and entry[2] >= 0
        for entry in entries
    )


def test_pipeline_logs_audit_metric():
    """工作流结束时导出审计得分与状态指标。"""
    pipeline = object.__new__(MultiAgentPipeline)
    pipeline.workflow_logger = RecordingLogger()

    pipeline._log_workflow_metrics(
        {"processing_stats": {"audit": {"score": 88.5, "status": "passed"}}}
    )

    assert pipeline.workflow_logger.entries == [
        ("metric", "audit_score", 88.5, {"status": "passed"})
    ]
