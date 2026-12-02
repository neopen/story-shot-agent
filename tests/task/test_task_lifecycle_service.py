"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: test_task_lifecycle_service.py
@Description: 任务生命周期服务单元测试
@Author: neopen
@GitHub: https://github.com/neopen/story-shot-agent
@Time: 2026/4/29
"""

import pytest

from penshot.harness.lifecycle.task_lifecycle_service import TaskLifecycleService
from penshot.harness.lifecycle.task_models import TaskStage, TaskStatus
from penshot.harness.lifecycle.task_repository import TaskRepository
from penshot.harness.lifecycle.workflow_registry import WorkflowRegistry


class TestTaskLifecycleService:
    """任务生命周期服务测试"""

    @pytest.fixture
    def repository(self):
        return TaskRepository(task_ttl_seconds=3600)

    @pytest.fixture
    def workflow_registry(self):
        return WorkflowRegistry(max_cache_size=10)

    @pytest.fixture
    def lifecycle_service(self, repository, workflow_registry):
        before = set(repository.list_task_ids())
        service = TaskLifecycleService(repository, workflow_registry)
        yield service
        # 清理本用例新建的任务，避免污染共享 Redis（历史遗留数据不影响断言）
        try:
            for task_id in set(repository.list_task_ids()) - before:
                service.delete_task(task_id)
        except Exception:
            pass

    def test_create_task(self, lifecycle_service):
        """测试创建任务"""
        script = "测试剧本内容"
        script_id, task_id = lifecycle_service.create_task(script)

        assert script_id is not None
        assert task_id is not None
        assert task_id.startswith("TSK")

        task = lifecycle_service.get_task(task_id)
        assert task is not None
        assert task["task_id"] == task_id
        assert task["script"] == script
        assert task["status"] == TaskStatus.PENDING

    def test_create_task_with_asset_manifest(self, lifecycle_service):
        """创建任务时应持久化下游回填的资产清单"""
        manifest = {
            "schema_version": "0.4.3",
            "task_id": "t1",
            "bindings": [{"asset_id": "char_001", "asset_ref": "/cdn/char_001.png"}],
            "asset_id_map": {"char_001": "ds_char_001"},
        }
        script_id, task_id = lifecycle_service.create_task(
            "测试剧本", asset_manifest=manifest
        )

        task = lifecycle_service.get_task(task_id)
        assert task is not None
        assert task["asset_manifest"] == manifest

    def test_update_progress(self, lifecycle_service):
        """测试更新任务进度"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        result = lifecycle_service.update_progress(
            task_id, TaskStage.PARSING_SCRIPT, progress=50.0
        )

        assert result is True

        task = lifecycle_service.get_task(task_id)
        assert task["status"] == TaskStatus.PROCESSING
        assert (
            task["progress"] == 15.0
        )  # PARSE_SCRIPT weight is 10, 50% progress gives 15

    def test_complete_stage(self, lifecycle_service):
        """测试完成阶段"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        lifecycle_service.update_progress(task_id, TaskStage.PARSING_SCRIPT, 100.0)
        result = lifecycle_service.complete_stage(task_id, TaskStage.PARSING_SCRIPT)

        assert result is True

        task = lifecycle_service.get_task(task_id)
        assert task["progress_details"]["parsing_script"]["status"] == "completed"

    def test_complete_task_success(self, lifecycle_service):
        """测试成功完成任务"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        lifecycle_service.complete_task(
            task_id, {"success": True, "data": {"fragments": []}}
        )

        task = lifecycle_service.get_task(task_id)
        assert task["status"] == TaskStatus.SUCCESS
        assert task["result"]["success"] is True

    def test_complete_task_failure(self, lifecycle_service):
        """测试任务失败"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        lifecycle_service.complete_task(
            task_id, {"success": False, "error": "测试错误"}
        )

        task = lifecycle_service.get_task(task_id)
        assert task["status"] == TaskStatus.FAILED
        assert task["error"] == "测试错误"

    def test_fail_task(self, lifecycle_service):
        """测试标记任务失败"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        lifecycle_service.fail_task(task_id, "手动失败")

        task = lifecycle_service.get_task(task_id)
        assert task["status"] == TaskStatus.FAILED
        assert task["error"] == "手动失败"

    def test_restore_task_projection(self, lifecycle_service):
        """从 NeoTask 持久化输入恢复业务投影，且不重复创建。"""
        data = {
            "task_id": "TSK-restored",
            "script_id": "script-001",
            "script": "恢复测试剧本",
            "config": {"default_style": "anime"},
            "asset_manifest": {"asset_id_map": {"char_001": "cdn-001"}},
            "callback_url": "http://127.0.0.1:9/callback",
        }

        assert (
            lifecycle_service.restore_task_projection(
                data["task_id"], data, "2026-01-01T00:00:00+00:00"
            )
            is True
        )
        assert lifecycle_service.restore_task_projection(data["task_id"], data) is False

        task = lifecycle_service.get_task(data["task_id"])
        assert task["script_id"] == "script-001"
        assert task["script"] == data["script"]
        assert task["asset_manifest"] == data["asset_manifest"]
        assert task["callback_url"] == data["callback_url"]
        assert task["status"] == TaskStatus.PENDING
        assert task["stage"] == TaskStage.INIT.code

    def test_get_metrics(self, lifecycle_service):
        """测试获取指标"""
        lifecycle_service.create_task("剧本1")
        script_id2, task_id2 = lifecycle_service.create_task("剧本2")
        lifecycle_service.complete_task(task_id2, {"success": True, "data": {}})

        metrics = lifecycle_service.get_metrics()

        assert metrics["created"] >= 2
        assert metrics["completed"] >= 1

    def test_set_callback(self, lifecycle_service):
        """测试设置回调"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        result = lifecycle_service.set_callback(task_id, "https://example.com/callback")

        assert result is True

        task = lifecycle_service.get_task(task_id)
        assert task["callback_url"] == "https://example.com/callback"

    def test_delete_task(self, lifecycle_service):
        """测试删除任务"""
        script_id, task_id = lifecycle_service.create_task("测试剧本")

        result = lifecycle_service.delete_task(task_id)

        assert result is True

        task = lifecycle_service.get_task(task_id)
        assert task is None


class TestTaskLifecycleServiceIntegration:
    """任务生命周期服务集成测试"""

    @pytest.fixture
    def lifecycle_service(self):
        repository = TaskRepository(task_ttl_seconds=3600)
        workflow_registry = WorkflowRegistry(max_cache_size=10)
        before = set(repository.list_task_ids())
        service = TaskLifecycleService(repository, workflow_registry)
        yield service
        # 清理本用例新建的任务，避免污染共享 Redis
        try:
            for task_id in set(repository.list_task_ids()) - before:
                service.delete_task(task_id)
        except Exception:
            pass

    def test_full_lifecycle(self, lifecycle_service):
        """测试完整任务生命周期"""
        # 1. 创建任务
        script_id, task_id = lifecycle_service.create_task("完整生命周期测试剧本")
        assert task_id is not None

        # 2. 更新进度 - 完成所有主要阶段
        lifecycle_service.update_progress(task_id, TaskStage.PARSING_SCRIPT, 100.0)
        lifecycle_service.complete_stage(task_id, TaskStage.PARSING_COMPLETE)

        lifecycle_service.update_progress(task_id, TaskStage.SEGMENTING, 100.0)
        lifecycle_service.complete_stage(task_id, TaskStage.SEGMENT_COMPLETE)

        lifecycle_service.update_progress(task_id, TaskStage.SPLITTING, 100.0)
        lifecycle_service.complete_stage(task_id, TaskStage.SPLIT_COMPLETE)

        # 3. 完成任务
        lifecycle_service.complete_task(
            task_id, {"success": True, "data": {"fragments": []}}
        )

        # 4. 验证结果
        task = lifecycle_service.get_task(task_id)
        assert task["status"] == TaskStatus.SUCCESS
        assert task["progress"] >= 50.0  # 至少完成到 SPLIT_COMPLETE 阶段

    def test_restored_projection_can_resume_lifecycle(self, lifecycle_service):
        """恢复投影后继续推进业务阶段，不模拟 NeoTask 重新入队。"""
        data = {
            "task_id": "TSK-resume-projection",
            "script_id": "script-resume",
            "script": "恢复测试剧本",
            "config": {},
        }
        assert lifecycle_service.restore_task_projection(data["task_id"], data)

        assert lifecycle_service.update_progress(
            data["task_id"], TaskStage.PARSING_SCRIPT, 50.0
        )
        assert lifecycle_service.complete_stage(
            data["task_id"], TaskStage.PARSING_SCRIPT
        )

        task = lifecycle_service.get_task(data["task_id"])
        assert task["status"] == TaskStatus.PROCESSING
        assert task["progress_details"]["parsing_script"]["status"] == "completed"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
