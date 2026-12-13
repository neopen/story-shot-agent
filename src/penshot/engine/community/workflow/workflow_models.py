"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: workflow_models.py
@Description: 工作流词表转发模块（向后兼容）
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
@Time: 2026/1/27 19:12

节点、决策状态与阶段枚举已下沉到 ``core.domain.workflow_vocabulary``，
本模块仅做 re-export，保持编排层与既有测试的导入路径不变。
"""

from penshot.core.domain.workflow_vocabulary import (
    AgentStage,
    PipelineNode,
    PipelineState,
)

__all__ = ["AgentStage", "PipelineNode", "PipelineState"]
