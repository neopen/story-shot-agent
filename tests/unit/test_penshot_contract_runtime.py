"""PenShot 运行时共享契约装配与校验测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from penshot.core.contracts import (
    ContractValidationError,
    build_agent_definition,
    build_agent_result,
    build_capability_advertisement,
    build_error,
    build_execution_result,
    build_human_interaction,
    build_human_interaction_submission,
    build_penshot_task_input,
    business_capabilities,
    require_valid_penshot_task_output,
    validate_penshot_task_input,
    validate_penshot_task_output,
)
from penshot.core.contracts.errors import (
    error_from_exception,
    error_from_http_status,
    error_from_task_message,
)
from penshot.core.contracts.penshot import PENSHOT_TASK_INPUT_SCHEMA

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "contracts"


def _film_plan() -> dict:
    """读取 0.4.0 官方 FilmPlan 示例夹具。"""
    return json.loads((FIXTURE_DIR / "film-plan.json").read_text(encoding="utf-8"))


def test_runtime_exposes_agent_definition_and_capability_advertisement() -> None:
    """CommunityRuntime 暴露经契约校验的身份与能力声明。"""
    from penshot.engine.community.runtime import CommunityRuntime

    runtime = CommunityRuntime()
    definition = runtime.agent_definition()
    advertisement = runtime.capability_advertisement()

    assert definition["agent_id"] == "penshot"
    assert advertisement["agent_id"] == "penshot"
    assert all(
        item["capability_type"]
        in {"script.analysis", "storyboard.generation", "video.prompt"}
        for item in advertisement["capabilities"]
    )


def test_agent_definition_declares_business_contracts() -> None:
    """Agent Definition 指向 PenShot 输入输出契约并声明业务任务类型。"""
    definition = build_agent_definition()

    assert definition["agent_id"] == "penshot"
    assert definition["edition"] == "community"
    assert definition["supported_task_types"] == [
        "script.analysis",
        "storyboard.generation",
        "video.prompt",
    ]
    assert definition["input_contract_id"].endswith("penshot-task-input.schema.json")
    assert definition["output_contract_id"].endswith("penshot-task-output.schema.json")


def test_capability_advertisement_contains_only_business_capabilities() -> None:
    """对外能力声明只使用业务资源域命名，不混入内部阶段能力。"""
    advertisement = build_capability_advertisement()

    assert advertisement["agent_id"] == "penshot"
    assert [item["capability_type"] for item in advertisement["capabilities"]] == [
        "script.analysis",
        "storyboard.generation",
        "video.prompt",
    ]
    assert all(
        item["capability_version"] == "1.0.0" for item in advertisement["capabilities"]
    )
    assert {
        item["capability_type"] for item in business_capabilities("professional")
    } >= {
        "script.character_consistency",
        "script.advanced_analysis",
    }


def test_penshot_task_input_accepts_valid_payload() -> None:
    """任务输入领域载荷可携带配置、资产清单与窗口信息。"""
    payload = build_penshot_task_input(
        script="第一场 夜晚 街道",
        script_id="script-001",
        language="zh",
        style="realistic",
        config={"max_fragment_duration": 5, "workflow_timeout": 120},
        asset_manifest={"asset-001": {"resource_id": "resource-001"}},
        scene_range={"start_index": 0, "end_index": 10, "id_prefix": "w1_"},
    )

    assert payload["script"] == "第一场 夜晚 街道"
    assert payload["config"]["max_fragment_duration"] == 5
    assert validate_penshot_task_input(payload) == []


def test_penshot_task_input_rejects_empty_script() -> None:
    """任务输入必须包含非空剧本原文。"""
    with pytest.raises(ContractValidationError):
        build_penshot_task_input(script="")


def test_penshot_task_input_schema_allows_config_extensions() -> None:
    """config 允许扩展字段，但已知字段仍受约束。"""
    payload = build_penshot_task_input(
        script="剧本",
        config={"custom_flag": True, "max_fragment_duration": 5},
    )

    assert payload["config"]["custom_flag"] is True
    errors = validate_penshot_task_input(
        {"script": "剧本", "config": {"max_fragment_duration": 6}}
    )
    assert errors


def test_penshot_task_output_is_film_plan() -> None:
    """PenShot 输出契约直接约束 FilmPlan。"""
    plan = _film_plan()

    assert validate_penshot_task_output(plan) == []
    require_valid_penshot_task_output(plan)

    broken = {"schema": "helpenx.film_plan", "schema_version": "1.0"}
    assert validate_penshot_task_output(broken)


def test_agent_result_uses_direct_film_plan_payload() -> None:
    """Agent Result.result_data 直接承载 FilmPlan，不包裹并行聚合。"""
    plan = _film_plan()
    result = build_agent_result(
        result_type="video.prompt",
        result_data=plan,
        metadata={"contract": PENSHOT_TASK_INPUT_SCHEMA},
    )

    assert result["agent"]["agent_id"] == "penshot"
    assert result["result_data"]["schema"] == "penshot.film_plan"


def test_execution_result_requires_data_or_error_by_status() -> None:
    """Execution Result 成功需 result_data，失败需 error。"""
    succeeded = build_execution_result(
        execution_id="execution-001",
        task_id="task-001",
        result_status="SUCCEEDED",
        result_data={"film_plan": _film_plan()},
    )
    assert succeeded["result_status"] == "SUCCEEDED"

    with pytest.raises(ContractValidationError):
        build_execution_result(
            execution_id="execution-001",
            task_id="task-001",
            result_status="SUCCEEDED",
        )

    failed = build_execution_result(
        execution_id="execution-001",
        task_id="task-001",
        result_status="FAILED",
        error={
            "error_code": "WORKFLOW_FAILED",
            "error_message": "规划失败",
            "retryable": True,
        },
    )
    assert failed["result_status"] == "FAILED"


def test_error_builder_produces_valid_unified_error() -> None:
    """统一错误包含分类与严重级别，可供 NeoTask 上报。"""
    error = build_error(
        error_code="INVALID_INPUT",
        error_category="VALIDATION",
        message="任务输入不满足 PenShot 输入契约。",
        retryable=False,
        context={"component": "NeoTask", "operation": "validate_task"},
        details={"field": "task_input.script"},
    )

    assert error["classification"]["severity"] == "ERROR"
    assert error["classification"]["retryable"] is False


def test_error_helpers_map_to_canonical_error_objects() -> None:
    """HTTP 状态、异常与任务失败信息均映射到规范错误对象。"""
    not_found = error_from_http_status(404, "任务不存在")
    assert not_found["error_code"] == "RESOURCE_NOT_FOUND"
    assert not_found["error_category"] == "RESOURCE"
    assert not_found["classification"]["retryable"] is False

    timeout = error_from_exception(TimeoutError("wait timed out"), task_id="task-1")
    assert timeout["error_category"] == "TIMEOUT"
    assert timeout["classification"]["retryable"] is True
    assert timeout["context"]["task_id"] == "task-1"

    validation = error_from_task_message("输入校验失败", task_id="task-1")
    assert validation["error_category"] == "VALIDATION"
    workflow = error_from_task_message("质量门禁失败", task_id="task-1")
    assert workflow["error_code"] == "WORKFLOW_FAILED"


def test_human_interaction_and_submission_are_valid() -> None:
    """人工介入请求与提交符合共享契约结构。"""
    interaction = build_human_interaction(
        interaction_id="hi-001",
        execution_id="execution-001",
        assignment_id="assignment-001",
        prompt="请确认分镜风格是否符合要求。",
    )
    assert interaction["interaction_type"] == "APPROVAL"
    assert interaction["requested_by"]["actor_type"] == "AGENT"

    submission = build_human_interaction_submission(
        interaction_id="hi-001",
        submission_id="submission-001",
        payload={"approved": True, "comment": "符合要求"},
    )
    assert submission["submission_type"] == "APPROVAL"
    assert submission["submitted_by"]["actor_type"] == "USER"
