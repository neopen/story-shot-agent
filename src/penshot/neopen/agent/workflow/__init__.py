"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: __init__.py.py
@Description: Workflow package exports
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/9 20:53
"""

from .workflow_models import AgentStage, PipelineNode, PipelineState

__all__ = [
    # Models
    "AgentStage",
    "PipelineNode",
    "PipelineState",
    # State types
    "WorkflowState",
    "InputState",
    "DomainState",
    "ExecutionState",
    "ErrorState",
    "ConfigState",
    "OutputState",
    # Error handling
    "WorkflowErrorHandler",
    "ErrorHandlerMiddleware",
    "WorkflowError",
    "NetworkError",
    "ValidationError",
    "ConfigError",
    "BusinessError",
    "ErrorType",
    "ErrorSeverity",
    "ErrorAction",
    # Runtime classes
    "WorkflowNodes",
    "PipelineDecision",
    "WorkflowOrchestrator",
    "MultiAgentPipeline",
]

# 惰性导出：避免导入工作流子模块时反向触发包初始化，形成循环导入。
_LAZY_EXPORTS = {
    "WorkflowState": ".workflow_state_types",
    "InputState": ".workflow_state_types",
    "DomainState": ".workflow_state_types",
    "ExecutionState": ".workflow_state_types",
    "ErrorState": ".workflow_state_types",
    "ConfigState": ".workflow_state_types",
    "OutputState": ".workflow_state_types",
    "WorkflowNodes": ".workflow_nodes",
    "PipelineDecision": ".workflow_decision",
    "WorkflowOrchestrator": ".workflow_orchestrator",
    "MultiAgentPipeline": ".workflow_pipeline",
    "WorkflowErrorHandler": ".workflow_error_handler",
    "ErrorHandlerMiddleware": ".workflow_error_handler",
    "WorkflowError": ".workflow_error_handler",
    "NetworkError": ".workflow_error_handler",
    "ValidationError": ".workflow_error_handler",
    "ConfigError": ".workflow_error_handler",
    "BusinessError": ".workflow_error_handler",
    "ErrorType": ".workflow_error_handler",
    "ErrorSeverity": ".workflow_error_handler",
    "ErrorAction": ".workflow_error_handler",
}


def __getattr__(name: str):
    """按需加载工作流运行时类型，保持公共导入路径不变。"""
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from importlib import import_module

    value = getattr(import_module(module_name, __name__), name)
    globals()[name] = value
    return value
