"""工作流混入类依赖声明与共享辅助能力回归测试。"""

from __future__ import annotations

from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_models import AuditStatus
from penshot.engine.community.workflow.workflow_audit_nodes import (
    WorkflowAuditNodesMixin,
)
from penshot.engine.community.workflow.workflow_base_nodes import (
    WorkflowBaseNodesMixin,
)
from penshot.engine.community.workflow.workflow_continuity_nodes import (
    WorkflowContinuityNodesMixin,
)
from penshot.engine.community.workflow.workflow_runtime_nodes import (
    WorkflowRuntimeNodesMixin,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState


def test_audit_mixin_declares_host_dependencies_and_shared_helpers():
    """审计混入类必须声明宿主注入属性并继承共享进度/兜底报告方法。"""
    for attr in (
        "workflow_memory",
        "quality_auditor",
        "storage",
        "knowledge_manager",
    ):
        assert hasattr(WorkflowAuditNodesMixin, attr)

    for method in (
        "_update_task_progress",
        "_complete_stage",
        "_create_fallback_audit_report",
    ):
        assert callable(getattr(WorkflowAuditNodesMixin, method))


def test_continuity_mixin_declares_host_dependencies_and_shared_helpers():
    """连续性混入类必须声明宿主注入属性并继承共享进度/兜底报告方法。"""
    for attr in (
        "checker",
        "generator",
        "style_guardian",
        "knowledge_manager",
    ):
        assert hasattr(WorkflowContinuityNodesMixin, attr)

    for method in (
        "_update_task_progress",
        "_complete_stage",
        "_create_fallback_audit_report",
    ):
        assert callable(getattr(WorkflowContinuityNodesMixin, method))


def test_shared_base_progress_helpers_tolerate_partial_initialization():
    """未初始化 progress_sink 时共享进度方法应安全降级而非抛错。"""
    nodes = object.__new__(WorkflowBaseNodesMixin)

    nodes._update_task_progress("TSK_1", PlanStage.AUDIT_START, 0)
    nodes._complete_stage("TSK_1", PlanStage.AUDIT_COMPLETE, {"passed": True})
    report = nodes._create_fallback_audit_report(
        WorkflowState.from_raw_script("测试剧本")
    )

    assert report.status == AuditStatus.FAILED
    assert report.stats["error"] == "audit_exception"


def test_workflow_mixin_mro_keeps_shared_helpers_resolvable():
    """运行、审计和连续性混入类组合后共享方法解析无冲突。"""
    for mixin in (
        WorkflowAuditNodesMixin,
        WorkflowContinuityNodesMixin,
        WorkflowRuntimeNodesMixin,
    ):
        assert issubclass(mixin, WorkflowBaseNodesMixin)
        assert callable(mixin._update_task_progress)
        assert callable(mixin._complete_stage)
        assert callable(mixin._create_fallback_audit_report)
