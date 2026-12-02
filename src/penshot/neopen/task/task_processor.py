"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: task_processor.py
@Description: NeoTask 任务处理器的兼容导出
@Author: neopen
@Github: https://github.com/neopen/story-shot-agent
"""

from penshot.neopen.task.neotask_adapter import NeoTaskAdapter

AsyncTaskProcessor = NeoTaskAdapter

__all__ = ["AsyncTaskProcessor", "NeoTaskAdapter"]
