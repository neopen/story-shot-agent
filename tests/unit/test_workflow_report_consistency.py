"""工作流输出报告一致性测试。

验证质量修复汇总、异步快照与 repair_history 的消费一致性。
"""

import json
import threading
from pathlib import Path

from penshot.agents.prompt_generator.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.agents.quality_validator.quality_auditor_models import (
    AuditStatus,
    QualityAuditReport,
)
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.engine.community.workflow.workflow_output import WorkflowOutputWriter
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.core.services.tools.result_storage_tool import ResultStorage


def _state() -> WorkflowState:
    state = WorkflowState.from_raw_script("测试剧本")
    state.domain.fragment_sequence = FragmentSequence(
        fragments=[
            VideoFragment(
                id="frag_001",
                shot_id="shot_001",
                scene_id="scene_001",
                duration=3.0,
                description="测试片段",
            )
        ]
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[
            AIVideoPrompt(
                fragment_id="frag_001",
                prompt="原始提示词",
                duration=3.0,
            )
        ]
    )
    return state


class _Memory:
    def get(self, key, level=None, default=None):
        return default

    def get_stats(self, script_id=None):
        return {"short_term": {}, "medium_term": {}, "long_term": {}}


class _BlockingStorage:
    def __init__(self, storage: ResultStorage):
        self.storage = storage
        self.started = threading.Event()
        self.release = threading.Event()

    def get_result_path(self, *args):
        return self.storage.get_result_path(*args)

    def save_json_result(self, script_id, task_id, data, filename):
        if filename == "execution_summary.json":
            self.started.set()
            if not self.release.wait(timeout=5):
                raise TimeoutError("report snapshot test was not released")
        return self.storage.save_json_result(script_id, task_id, data, filename)


def _audit_report() -> QualityAuditReport:
    report = QualityAuditReport(
        status=AuditStatus.MINOR_ISSUES,
        score=90.0,
        metadata={
            "repair_issue_count": 2,
            "repair_action_count": 2,
            "repair_status": "repaired",
            "stage_repair_statuses": ["repaired", "repaired"],
        },
    )
    report.detection_score = 90.0
    report.post_repair_score = 100.0
    return report


def test_quality_repair_summary_from_canonical_audit_report():
    """FilmPlan 审计扩展中的修复统计可转换为修复历史条目。"""
    state = _state()
    state.domain.audit_report = _audit_report()

    summary = WorkflowOutputWriter._build_quality_repair_summary(state)

    assert summary == {
        "issue_count": 2,
        "action_count": 2,
        "status": "repaired",
        "stage_statuses": ["repaired", "repaired"],
        "detection_score": 90.0,
        "post_repair_score": 100.0,
    }


def test_quality_repair_summary_absent_without_repair():
    """没有修复动作时不输出质量修复条目。"""
    state = _state()
    state.domain.audit_report = QualityAuditReport(
        score=100.0,
        metadata={},
    )

    assert WorkflowOutputWriter._build_quality_repair_summary(state) is None


def test_reports_use_snapshot_before_live_state_mutation(tmp_path: Path):
    """后台任务开始前修改原状态不得改写执行与质量报告。"""
    state = _state()
    state.domain.audit_report = _audit_report()
    storage = _BlockingStorage(ResultStorage(str(tmp_path)))
    writer = WorkflowOutputWriter(storage, _Memory())
    future = None
    try:
        future = writer.save_all_reports(state)
        assert future is not None
        assert storage.started.wait(timeout=5)

        state.domain.instructions.fragments[0].prompt = "后续修改"
        state.domain.fragment_sequence.fragments[0].duration = 8.0
        state.domain.audit_report.score = 20.0
        storage.release.set()
        future.result(timeout=30)

        execution_path = storage.get_result_path(
            state.input.script_id,
            state.input.task_id,
            "execution_summary.json",
        )
        quality_path = storage.get_result_path(
            state.input.script_id,
            state.input.task_id,
            "quality_report.json",
        )
        execution = json.loads(Path(execution_path).read_text(encoding="utf-8"))
        quality = json.loads(Path(quality_path).read_text(encoding="utf-8"))

        assert execution["statistics"]["total_fragments"] == 1
        assert execution["statistics"]["total_duration"] == 3.0
        assert execution["audit_summary"]["score"] == 90.0
        assert quality["final_score"] == 90.0
        assert quality["post_repair_score"] == 100.0
        assert quality["repair_issue_count"] == 2
    finally:
        storage.release.set()
        if future is not None:
            future.result(timeout=30)
        writer.shutdown()
