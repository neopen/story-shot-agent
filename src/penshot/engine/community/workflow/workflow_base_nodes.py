"""跨工作流混入类共享的进度回报、任务状态与兜底审计报告能力。"""

from typing import Any

from penshot.core.domain.plan_stages import PlanStage
from penshot.core.domain.quality_models import (
    AuditStatus,
    QualityAuditReport,
)
from penshot.core.domain.tasks import TaskStatus
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.logger import warning
from penshot.utils.log_utils import print_log_exception


class WorkflowBaseNodesMixin:
    """为各职责混入类提供统一的宿主依赖声明与共享辅助方法。"""

    # 依赖由 WorkflowNodes.__init__ 注入；提供默认值以支持测试/恢复的部分初始化场景
    progress_sink: Any = None

    def _create_fallback_audit_report(self, state: WorkflowState) -> QualityAuditReport:
        """
        创建回退报告（当审查异常时）

        Args:
            state: 工作流状态

        Returns:
            质量审查报告
        """
        return QualityAuditReport(
            project_info={
                "title": getattr(state.domain.instructions, "project_info", {}).get(
                    "title", "未知项目"
                ),
                "fragment_count": len(state.domain.instructions.fragments)
                if state.domain.instructions
                else 0,
                "total_duration": getattr(
                    state.domain.instructions, "project_info", {}
                ).get("total_duration", 0.0),
            },
            status=AuditStatus.FAILED,
            checks=[],
            violations=[],
            stats={"error": "audit_exception", "message": state.errors.error},
            score=0.0,
        )

    def _update_task_status(self, task_id: str, status: TaskStatus) -> None:
        """
        更新任务状态

        Args:
            task_id: 任务ID
            status: 任务状态
        """
        try:
            if self.progress_sink:
                self.progress_sink.update_task_status(task_id, status)
        except Exception as e:
            warning(f"更新任务状态失败: {e}")

    def _update_task_progress(
        self,
        task_id: str,
        stage: PlanStage,
        progress: float | None = None,
        details: dict | None = None,
    ) -> None:
        """
        更新任务进度

        Args:
            task_id: 任务ID
            stage: 任务阶段
            progress: 进度百分比
            details: 详细信息
        """
        try:
            if self.progress_sink:
                self.progress_sink.update_progress(task_id, stage, progress, details)
        except Exception as e:
            warning(f"更新任务进度失败: {e}")
            print_log_exception()

    def _complete_stage(
        self, task_id: str, stage: PlanStage, result: dict | None = None
    ) -> None:
        """
        完成阶段

        Args:
            task_id: 任务ID
            stage: 任务阶段
            result: 阶段结果
        """
        try:
            if self.progress_sink:
                self.progress_sink.complete_stage(task_id, stage, result)
        except Exception as e:
            warning(f"完成阶段失败: {e}")
            print_log_exception()
