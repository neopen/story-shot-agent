"""
Copyright 2025 neopen (余一叶知秋尽)
SPDX-License-Identifier: Apache-2.0
Licensed under the Apache License, Version 2.0.
See the LICENSE and NOTICE files for details.

@FileName: test_p2_regressions.py
@Description: P2 优化项回归测试（统计修复、处理统计结构、并发任务更新）
@Author: neopen
"""

from types import SimpleNamespace

import pytest

from penshot.agents.storyboard_generator.agent import VideoSplitterAgent
from penshot.agents.storyboard_generator.video_splitter_models import (
    FragmentSequence,
    VideoFragment,
)
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.core.domain.quality_models import (
    QualityAuditReport,
)
from penshot.core.domain.script_models import (
    ParsedScript,
    SceneInfo,
)
from penshot.core.domain.shot_models import (
    ShotInfo,
    ShotSequence,
    ShotType,
)
from penshot.engine.community.workflow.workflow_models import AgentStage
from penshot.engine.community.workflow.workflow_orchestrator import WorkflowOrchestrator
from penshot.engine.community.workflow.workflow_output_fixer import WorkflowOutputFixer
from penshot.engine.community.workflow.workflow_pipeline import (
    MultiAgentPipeline,
    resolve_workflow_timeout,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState


def _canonical_state_dict():
    """构造只序列化 FilmPlan 的完整规范状态。"""
    state = WorkflowState.from_raw_script("雨夜", script_id="s1", task_id="t1")
    state.domain.parsed_script = ParsedScript(
        title="雨夜", scenes=[SceneInfo(id="scene_001", location="咖啡店")]
    )
    state.domain.shot_sequence = ShotSequence(
        shots=[
            ShotInfo(
                id=f"shot_{index}",
                scene_id="scene_001",
                description="雨夜镜头",
                duration=3.0,
                shot_type=ShotType.WIDE_SHOT,
            )
            for index in (1, 2)
        ]
    )
    fragments = [
        VideoFragment(
            id=f"frag_{index}",
            shot_id="shot_1" if index < 3 else "shot_2",
            scene_id="scene_001",
            duration=2.0,
            metadata={
                "is_split": index < 3,
                "original_shot": "shot_1" if index < 3 else "shot_2",
            },
        )
        for index in (1, 2, 3)
    ]
    state.domain.fragment_sequence = FragmentSequence(
        fragments=fragments,
        source_info={"shot_count": 2},
        stats={"fragments_split": 9, "split_ratio": 1.0, "avg_duration": 2.0},
    )
    state.domain.instructions = AIVideoInstructions(
        fragments=[AIVideoPrompt(fragment_id="frag_1", prompt="雨夜", duration=2.0)]
    )
    state.domain.audit_report = QualityAuditReport(score=95.0)
    state.domain.continuity_passed = True
    state.execution.current_stage = AgentStage.END
    return state.model_dump(mode="json", exclude_unset=False)


def test_pipeline_fixes_split_stats_from_dict_fragments():
    """字典形态的片段也应能正确统计被分割的镜头数"""
    data = {
        "fragment_sequence": {
            "fragments": [
                {"metadata": {"is_split": True, "original_shot": 1}},
                {"metadata": {"is_split": False, "original_shot": 2}},
                {"metadata": {"is_split": True, "original_shot": 1}},
            ],
            "source_info": {"shot_count": 4},
            "stats": {"fragments_split": 4},
        }
    }

    result = MultiAgentPipeline._validate_and_fix_fragment_stats(object(), data)
    stats = result["fragment_sequence"]["stats"]

    assert stats["fragments_split"] == 1
    assert stats["split_ratio"] == 0.25


def test_pipeline_keeps_stats_when_no_split_metadata():
    """片段没有 is_split 标记时不应把已有统计清零"""
    data = {
        "fragment_sequence": {
            "fragments": [{"metadata": {}}],
            "source_info": {"shot_count": 3},
            "stats": {"fragments_split": 2},
        }
    }

    result = MultiAgentPipeline._validate_and_fix_fragment_stats(object(), data)

    assert result["fragment_sequence"]["stats"]["fragments_split"] == 2


def test_fixer_processing_stats_is_dict_with_fragment_stats():
    """输出修复器的处理统计应为 dict，并兼容字典形态的片段数据"""
    fixer = WorkflowOutputFixer(is_debug=True)

    stats = fixer._build_processing_stats(
        {
            "domain": {"fragment_sequence": {"fragments": [1, 2]}},
            "execution": {"current_node": "generate_output", "global_current_loops": 2},
            "errors": {"error_messages": ["e1"]},
        },
        {"fragments": [1, 2], "stats": {"avg_duration": 3.5}},
    )

    assert isinstance(stats, dict)
    assert isinstance(stats["completed_stages"], list)
    assert stats["fragment_stats"]["total_fragments"] == 2
    assert stats["fragment_stats"]["avg_duration"] == 3.5
    assert stats["global_loops"] == 2
    assert stats["error_count"] == 1


def test_orchestrator_reads_nested_domain_state():
    """编排器统计修复应兼容嵌套 domain 子状态"""
    orchestrator = WorkflowOrchestrator()
    state = {
        "domain": {
            "fragment_sequence": {
                "fragments": [{"metadata": {"is_split": True, "original_shot": 1}}],
                "source_info": {"shot_count": 2},
                "stats": {"fragments_split": 9},
            }
        }
    }

    orchestrator._extract_and_fix_stats(state)

    stats = state["domain"]["fragment_sequence"]["stats"]
    assert stats["fragments_split"] == 1
    assert stats["split_ratio"] == 0.5


def test_fixer_reads_canonical_film_plan_stats_and_preserves_plan():
    """规范片段统计与输出修复应直接读取 FilmPlan，且不丢失聚合根和指令。"""
    fixer = WorkflowOutputFixer(is_debug=True)
    state_dict = _canonical_state_dict()
    plan = state_dict["domain"]["film_plan"]

    stats = fixer._build_processing_stats(state_dict)
    result = fixer._analyze_and_fix_output(
        state_dict, SimpleNamespace(input=SimpleNamespace(task_id="t1"))
    )

    assert stats["fragment_stats"]["total_fragments"] == 3
    assert stats["fragment_stats"]["avg_duration"] == 2.0
    assert stats["completed_stages"] == [
        "PARSER",
        "SEGMENTER",
        "SPLITTER",
        "CONVERTER",
        "AUDITOR",
        "CONTINUITY",
    ]
    assert result["success"] is True
    assert result["data"]["film_plan"] == plan
    assert result["data"]["instructions"] is not None
    assert result["data"]["fragment_sequence"]["stats"]["fragment_count"] == 3
    assert state_dict["domain"]["film_plan"] == plan


def test_narrow_canonical_stats_accept_partial_plan_fields():
    """统计与阶段提取可直接读取标准字段，不强制补造完整 WorkflowState。"""
    fixer = WorkflowOutputFixer(is_debug=True)
    pipeline = object.__new__(MultiAgentPipeline)
    state = {
        "domain": {
            "film_plan": {
                "shots": [{"shot_id": "shot_1"}],
                "fragments": [
                    {"fragment_id": "frag_1", "duration_seconds": 1.5},
                    {"fragment_id": "frag_2", "duration_seconds": 1.5},
                ],
                "prompts": [{"prompt_id": "prompt_1"}],
                "extensions": {"penshot.splitter": {"stats": {"avg_duration": 1.5}}},
            },
            "continuity_passed": True,
        }
    }

    stats = fixer._build_processing_stats(state)
    stages = pipeline._get_completed_stages(state)["completed_stages"]

    assert stats["fragment_stats"]["total_fragments"] == 2
    assert stats["fragment_stats"]["avg_duration"] == 1.5
    assert stages == ["SEGMENTER", "SPLITTER", "CONVERTER", "CONTINUITY"]


def test_pipeline_reads_canonical_completed_stages_and_raw_fallback():
    """管线阶段统计与原始状态回退应从规范聚合根提取数据。"""
    state_dict = _canonical_state_dict()
    pipeline = object.__new__(MultiAgentPipeline)

    stats = pipeline._get_completed_stages(state_dict)
    result = pipeline._convert_raw_state_to_result(
        state_dict, SimpleNamespace(input=SimpleNamespace(task_id="t1"))
    )

    assert stats["completed_stages"] == [
        "PARSER",
        "SEGMENTER",
        "SPLITTER",
        "CONVERTER",
        "AUDITOR",
        "CONTINUITY",
    ]
    assert result["success"] is True
    assert result["data"]["film_plan"] == state_dict["domain"]["film_plan"]
    assert result["data"]["instructions"] is not None
    assert len(result["data"]["fragment_sequence"].fragments) == 3

    repaired = pipeline._validate_and_fix_fragment_stats(result["data"])
    assert (
        repaired["film_plan"]["extensions"]["penshot.splitter"]["stats"][
            "fragments_split"
        ]
        == 1
    )
    assert repaired["fragment_sequence"].stats["fragments_split"] == 1


def test_pipeline_fixes_canonical_split_stats_without_legacy_domain_fields():
    """规范切分统计应更新 splitter 元数据，而不是把 FilmPlan 转成旧 DTO。"""
    pipeline = object.__new__(MultiAgentPipeline)
    data = {"film_plan": _canonical_state_dict()["domain"]["film_plan"]}

    result = pipeline._validate_and_fix_fragment_stats(data)
    splitter = result["film_plan"]["extensions"]["penshot.splitter"]

    assert splitter["stats"]["fragments_split"] == 1
    assert splitter["stats"]["split_ratio"] == 0.5
    assert len(result["film_plan"]["fragments"]) == 3
    assert "fragment_sequence" not in result


def test_orchestrator_fixes_canonical_splitter_stats():
    """编排器应修正规范 splitter 统计且不向 domain 写入旧片段字段。"""
    orchestrator = WorkflowOrchestrator()
    state = {"domain": {"film_plan": _canonical_state_dict()["domain"]["film_plan"]}}

    orchestrator._extract_and_fix_stats(state)

    splitter = state["domain"]["film_plan"]["extensions"]["penshot.splitter"]
    assert splitter["stats"]["fragments_split"] == 1
    assert splitter["stats"]["split_ratio"] == 0.5
    assert "fragment_sequence" not in state["domain"]


@pytest.mark.parametrize(
    "final_output",
    [
        pytest.param({}, id="missing"),
        pytest.param({"instructions": None}, id="none"),
        pytest.param({"instructions": AIVideoInstructions()}, id="empty"),
    ],
)
def test_fixer_requires_usable_instructions_for_success(final_output):
    """缺失、空值和空指令集都不能被判定为工作流完成。"""
    fixer = WorkflowOutputFixer(is_debug=True)
    state = {"output": {"final_output": final_output}}

    result = fixer._fix_final_result(
        state,
        FragmentSequence(),
        SimpleNamespace(input=SimpleNamespace(task_id="t1")),
    )

    assert result["success"] is False
    assert result["workflow_status"] == "failed"


def test_fixer_reports_failure_when_workflow_terminated_without_final_output():
    """错误处理超限终止时不能因残留片段/指令而返回成功，也不应丢失开始时间"""
    fixer = WorkflowOutputFixer(is_debug=True)
    state = _canonical_state_dict()
    state["output"] = {"final_output": None, "workflow_status": "running"}
    state["execution"]["current_stage"] = AgentStage.ERROR_HANDLER.value
    state["execution"]["current_node"] = "error_handler"
    state["execution"]["workflow_start_time"] = 123.0
    state["errors"] = {
        "error_messages": ["错误处理节点循环检查失败: 节点 error_handler 循环超限"],
        "error_handling_history": [],
    }

    result = fixer._analyze_and_fix_output(
        state, SimpleNamespace(input=SimpleNamespace(task_id="t1"))
    )

    assert result["success"] is False
    assert result["data"] is None
    assert result["workflow_status"] == "failed"
    assert "循环超限" in result["error"]
    assert result["workflow_started_at"] == 123.0


def test_fixer_rejects_aborted_workflow_even_with_final_output():
    """人工中止流程即使已有历史输出也不得标记成功"""
    fixer = WorkflowOutputFixer(is_debug=True)
    state = _canonical_state_dict()
    state["output"] = {
        "final_output": {"status": "completed"},
        "workflow_status": "completed",
    }
    state["execution"]["should_abort"] = True

    result = fixer._analyze_and_fix_output(
        state, SimpleNamespace(input=SimpleNamespace(task_id="t1"))
    )

    assert result["success"] is False
    assert result["data"] is None
    assert result["workflow_status"] == "failed"


def test_fixer_result_carries_workflow_started_at():
    """修复成功结果应透传开始时间，供 workflow_end 计算真实耗时"""
    fixer = WorkflowOutputFixer(is_debug=True)
    state = _canonical_state_dict()
    state["execution"]["workflow_start_time"] = 1700000000.0

    result = fixer._analyze_and_fix_output(
        state, SimpleNamespace(input=SimpleNamespace(task_id="t1"))
    )

    assert result["success"] is True
    assert result["workflow_started_at"] == 1700000000.0


def test_default_film_plan_quality_report_is_not_an_audit():
    """FilmPlan 初始质量报告不代表审计节点已经执行。"""
    fixer = WorkflowOutputFixer(is_debug=True)
    pipeline = object.__new__(MultiAgentPipeline)
    state = WorkflowState.from_raw_script(
        "雨夜", script_id="s1", task_id="t1"
    ).model_dump(mode="json", exclude_unset=False)

    assert "audit" not in fixer._build_processing_stats(state)
    assert "audit" not in pipeline._get_completed_stages(state)
    assert "AUDITOR" not in pipeline._get_completed_stages(state)["completed_stages"]

    state["domain"]["audit_executed"] = True
    assert fixer._build_processing_stats(state)["audit"]["score"] == 100.0
    assert pipeline._get_completed_stages(state)["audit"]["status"] == "PASS"


def test_canonical_audit_stats_preserve_nested_counts_and_status():
    """规范审计统计应保留旧接口的检查计数与细分状态。"""
    fixer = WorkflowOutputFixer(is_debug=True)
    pipeline = object.__new__(MultiAgentPipeline)
    state = _canonical_state_dict()
    quality = state["domain"]["film_plan"]["extensions"]["penshot.quality_auditor"]
    quality["status"] = "minor_issues"
    quality["stats"] = {"passed_checks": 7, "total_checks": 9}

    fixer_audit = fixer._build_processing_stats(state)["audit"]
    pipeline_audit = pipeline._get_completed_stages(state)["audit"]

    assert fixer_audit == {
        "score": 95.0,
        "status": "minor_issues",
        "passed_checks": 7,
        "total_checks": 9,
    }
    assert pipeline_audit == fixer_audit


def test_pipeline_keeps_legacy_audit_result_fallback():
    """默认规范质量报告不应抢占旧检查点的最后审计结果。"""
    pipeline = object.__new__(MultiAgentPipeline)
    state = WorkflowState.from_raw_script(
        "雨夜", script_id="s1", task_id="t1"
    ).model_dump(mode="json", exclude_unset=False)
    state["domain"]["last_audit_result"] = {
        "score": 88.0,
        "status": "moderate_issues",
        "passed_checks": 5,
        "total_checks": 6,
    }

    assert pipeline._get_completed_stages(state)["audit"] == {
        "score": 88.0,
        "status": "moderate_issues",
        "passed_checks": 5,
        "total_checks": 6,
    }


def test_workflow_timeout_uses_user_config_when_input_unset():
    """状态模型的默认值不得覆盖用户配置的工作流超时"""
    state = WorkflowState.from_raw_script("雨夜", script_id="s1", task_id="t1")
    state.input.user_config = ShotConfig(workflow_timeout=1234)

    assert state.input.timeout is None
    assert resolve_workflow_timeout(state) == 1234


def test_workflow_timeout_explicit_input_wins():
    """调用方显式设置的输入级超时优先于用户配置"""
    state = WorkflowState.from_raw_script("雨夜", script_id="s1", task_id="t1")
    state.input.user_config = ShotConfig(workflow_timeout=1234)
    state.input.timeout = 300

    assert resolve_workflow_timeout(state) == 300


def test_video_splitter_rejects_empty_fragment_sequence(monkeypatch):
    """空片段序列应按失败返回 None，而不是在统计平均时长时除零。"""
    from penshot.agents.storyboard_generator import agent as splitter_agent

    messages: list[str] = []
    monkeypatch.setattr(
        splitter_agent,
        "error",
        lambda message, *args, **kwargs: messages.append(str(message)),
    )

    agent = VideoSplitterAgent(llm=None, config=ShotConfig(enable_llm=False))
    agent.splitter = SimpleNamespace(cut=lambda *args, **kwargs: FragmentSequence())

    result = agent.video_process(ShotSequence(), ParsedScript())

    assert result is None
    assert any("片段序列为空" in message for message in messages)
    assert not any("division by zero" in message for message in messages)
