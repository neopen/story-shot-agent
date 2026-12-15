"""日志可修复问题回归：耗时失真、摘要 JSON 截断、修复建议重复。"""

import json
import logging
from types import SimpleNamespace

from penshot.agents.quality_validator.continuity.continuity_guardian_models import (
    ContinuityIssue,
    ContinuityIssueType,
    ContinuitySeverity,
)
from penshot.agents.quality_validator.continuity.continuity_repair_generator import (
    ContinuityRepairGenerator,
)
from penshot.core.domain.workflow_vocabulary import PipelineNode
from penshot.engine.community.workflow.workflow_memory import WorkflowMemory
from penshot.engine.community.workflow.workflow_pipeline import MultiAgentPipeline


# ===================== workflow_end 耗时 =====================


def test_started_at_prefers_checkpoint_start_time():
    """恢复执行时以检查点里的原始开始时间计算耗时"""
    result = {"workflow_started_at": 1000.0}

    assert MultiAgentPipeline._resolve_started_at(result, 1600.0) == 1000.0


def test_started_at_falls_back_when_missing_or_invalid():
    """缺少或非法开始时间时退回本次执行开始时间"""
    assert MultiAgentPipeline._resolve_started_at({}, 1600.0) == 1600.0
    assert (
        MultiAgentPipeline._resolve_started_at({"workflow_started_at": 2000.0}, 1600.0)
        == 1600.0
    )
    assert (
        MultiAgentPipeline._resolve_started_at({"workflow_started_at": "oops"}, 1600.0)
        == 1600.0
    )


# ===================== 阶段记忆摘要 =====================


class _StubMemory:
    """最小记忆管理器：只实现工作流记忆用到的方法"""

    def __init__(self) -> None:
        self.store: dict[str, object] = {}

    def add(self, input_text=None, output_text=None, level=None, metadata=None):
        self.store[str(input_text)] = output_text

    def get(self, key, level=None, default=None):
        return self.store.get(key, default)


def test_stage_memory_summary_log_is_valid_json(caplog):
    """统计摘要日志必须是完整、可解析的 JSON（不能按字符截断）"""
    caplog.set_level(logging.INFO)
    memory = WorkflowMemory("SN_LOG", _StubMemory(), None)
    result = SimpleNamespace(stats={"shot_count": 10, "total_duration": 27.5})

    memory.after_stage_completion("segment_shot", result)

    messages = [
        record.getMessage()
        for record in caplog.records
        if "统计摘要" in record.getMessage()
    ]
    assert messages
    payload = messages[-1].split("统计摘要: ", 1)[1]
    stats = json.loads(payload)
    assert stats["stage"] == "segment_shot"
    assert stats["shot_count"] == 10


# ===================== 修复建议去重 =====================


def _character_missing(issue_id: str) -> ContinuityIssue:
    return ContinuityIssue(
        id=issue_id,
        type=ContinuityIssueType.CHARACTER_MISSING,
        description="角色'沙发上的人影'在场景scene_001中有对话但无对应镜头",
        severity=ContinuitySeverity.MAJOR,
        scene_id="scene_001",
        suggestion="为角色'沙发上的人影'添加镜头",
        source_stage=PipelineNode.SEGMENT_SHOT,
    )


def test_duplicate_suggestions_are_deduped():
    """同一问题被两条检查同时报出时，修复建议只保留一份"""
    params = ContinuityRepairGenerator().generate_repair_params(
        [_character_missing("issue_001"), _character_missing("issue_002")],
        PipelineNode.SEGMENT_SHOT,
    )

    assert len(params.suggestions["global"]) == 1
