"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: __init__.py.py
@Description:
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/3/6 22:34
"""

"""
Package exports for penshot.neopen.task
Expose API-friendly models and core classes for easier imports.
"""
from .task_lifecycle_service import TaskLifecycleService
from .task_manager import TaskManager
from .task_models import (
    APIResponse,
    BatchTaskResponse,
    CallbackPayload,
    ProcessingStatus,
    TaskResponse,
    TaskStatus,
)
from .task_processor import AsyncTaskProcessor
from .task_repository import TaskRepository
from .workflow_registry import WorkflowRegistry

__all__ = [
    # models
    "ProcessingStatus",
    "TaskResponse",
    "BatchTaskResponse",
    "CallbackPayload",
    "APIResponse",
    "TaskStatus",
    # runtime classes
    "TaskManager",
    "TaskLifecycleService",
    "TaskRepository",
    "AsyncTaskProcessor",
    "WorkflowRegistry",
]
