"""PenShot 对共享契约的运行时装配与校验入口。

本模块只负责把 PenShot 业务数据装配为共享契约对象，并复用
``penshot.core.validation`` 的 Schema 校验；不实现 NeoTask 线协议映射。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any


def validate_contract(payload: Any, schema: str) -> list[str]:
    """延迟导入通用校验入口，避免 contracts 与 validation 包循环导入。"""
    from penshot.core.validation import validate_contract as _validate_contract

    return _validate_contract(payload, schema)


def require_valid_contract(payload: Any, schema: str) -> None:
    """延迟导入强制校验入口，校验失败抛出 ContractValidationError。"""
    from penshot.core.validation import require_valid_contract as _require

    _require(payload, schema)


PENSHOT_AGENT_ID = "penshot"
PENSHOT_AGENT_VERSION = "1.0.0"
PENSHOT_PROVIDER = "HelpenX"

AGENT_DEFINITION_SCHEMA = "agent/agent-definition.schema.json"
CAPABILITY_ADVERTISEMENT_SCHEMA = "capability/capability-advertisement.schema.json"
PENSHOT_TASK_INPUT_SCHEMA = "agent/penshot/penshot-task-input.schema.json"
PENSHOT_TASK_OUTPUT_SCHEMA = "agent/penshot/penshot-task-output.schema.json"
AGENT_RESULT_SCHEMA = "agent/agent-result.schema.json"
EXECUTION_RESULT_SCHEMA = "execution/execution-result.schema.json"
HUMAN_INTERACTION_SCHEMA = "human/human-interaction.schema.json"
HUMAN_INTERACTION_SUBMISSION_SCHEMA = "human/human-interaction-submission.schema.json"
ERROR_SCHEMA = "error/error.schema.json"

PENSHOT_TASK_INPUT_CONTRACT_ID = (
    "https://contracts.helpenx.com/schemas/agent/penshot/penshot-task-input.schema.json"
)
PENSHOT_TASK_OUTPUT_CONTRACT_ID = (
    "https://contracts.helpenx.com/schemas/agent/penshot/"
    "penshot-task-output.schema.json"
)

# 平台调度可见的业务能力：采用 <业务资源域>.<能力动作> 两段式。
PENSHOT_TASK_TYPES: tuple[str, ...] = (
    "script.analysis",
    "storyboard.generation",
    "video.prompt",
)

COMMUNITY_BUSINESS_CAPABILITIES: tuple[dict[str, str], ...] = (
    {
        "capability_type": "script.analysis",
        "capability_version": "1.0.0",
        "display_name": "Script Analysis",
    },
    {
        "capability_type": "storyboard.generation",
        "capability_version": "1.0.0",
        "display_name": "Storyboard Generation",
    },
    {
        "capability_type": "video.prompt",
        "capability_version": "1.0.0",
        "display_name": "Video Prompt",
    },
)

PROFESSIONAL_BUSINESS_CAPABILITIES: tuple[dict[str, str], ...] = (
    *COMMUNITY_BUSINESS_CAPABILITIES,
    {
        "capability_type": "script.character_consistency",
        "capability_version": "1.0.0",
        "display_name": "Character Consistency",
    },
    {
        "capability_type": "script.advanced_analysis",
        "capability_version": "1.0.0",
        "display_name": "Advanced Analysis",
    },
)


def _utc_now() -> datetime:
    """返回 UTC 当前时间。"""
    return datetime.now(timezone.utc)


def _iso(value: datetime | str | None) -> str | None:
    """把时间统一为共享契约要求的 UTC ISO 字符串。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _enum_value(value: Any) -> Any:
    """取出枚举值；非枚举保持原样。"""
    return getattr(value, "value", value)


def _as_dict(value: Any, field_name: str) -> dict[str, Any]:
    """把配置对象统一为普通字典。"""
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "model_dump"):
        dumped: dict[str, Any] = value.model_dump(mode="python", exclude_none=True)
        return dumped
    raise TypeError(f"{field_name} 必须是映射或 Pydantic 模型")


def business_capabilities(edition: str = "community") -> list[dict[str, str]]:
    """返回指定版本对外宣告的业务能力定义（副本）。"""
    catalog = (
        PROFESSIONAL_BUSINESS_CAPABILITIES
        if edition == "professional"
        else COMMUNITY_BUSINESS_CAPABILITIES
    )
    return [dict(item) for item in catalog]


def build_agent_definition(
    *,
    edition: str = "community",
    agent_version: str = PENSHOT_AGENT_VERSION,
    display_name: str | None = None,
    description: str | None = None,
    supported_task_types: Iterable[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验 PenShot Agent Definition。"""
    if edition not in {"community", "professional"}:
        raise ValueError(f"不支持的 edition: {edition}")
    default_name = (
        "PenShot Community" if edition == "community" else "PenShot Professional"
    )
    definition: dict[str, Any] = {
        "agent_id": PENSHOT_AGENT_ID,
        "agent_version": agent_version,
        "edition": edition,
        "display_name": display_name or default_name,
        "description": description or "将剧本转换为结构化分镜和视频生成提示词。",
        "agent_type": "CREATIVE",
        "supported_task_types": list(supported_task_types or PENSHOT_TASK_TYPES),
        "input_contract_id": PENSHOT_TASK_INPUT_CONTRACT_ID,
        "output_contract_id": PENSHOT_TASK_OUTPUT_CONTRACT_ID,
        "supports_streaming": False,
        "provider": PENSHOT_PROVIDER,
        "metadata": dict(
            metadata or {"domain": "script_to_video", "language": "multilingual"}
        ),
    }
    require_valid_contract(definition, AGENT_DEFINITION_SCHEMA)
    return definition


def build_capability_advertisement(
    *,
    edition: str = "community",
    agent_version: str = PENSHOT_AGENT_VERSION,
    worker_id: str | None = None,
    worker_instance_id: str | None = None,
    advertisement_id: str | None = None,
    advertisement_version: int = 1,
    capabilities: Iterable[Mapping[str, Any]] | None = None,
    reported_at: datetime | str | None = None,
    expires_at: datetime | str | None = None,
    replay_safety: str | None = None,
) -> dict[str, Any]:
    """构建并校验 PenShot 能力声明。"""
    if edition not in {"community", "professional"}:
        raise ValueError(f"不支持的 edition: {edition}")
    reported = reported_at or _utc_now()
    expires: datetime | str
    if expires_at is None:
        base_time = (
            datetime.fromisoformat(reported.replace("Z", "+00:00"))
            if isinstance(reported, str)
            else reported
        )
        if base_time.tzinfo is None:
            base_time = base_time.replace(tzinfo=timezone.utc)
        expires = base_time + timedelta(minutes=5)
    else:
        expires = expires_at
    advertisement: dict[str, Any] = {
        "advertisement_id": advertisement_id or f"advertisement-penshot-{edition}-001",
        "worker_id": worker_id or f"worker-penshot-{edition}-001",
        "worker_instance_id": worker_instance_id
        or f"worker-instance-penshot-{edition}-001",
        "agent_id": PENSHOT_AGENT_ID,
        "agent_version": agent_version,
        "edition": edition,
        "advertisement_version": advertisement_version,
        "capabilities": [
            dict(item)
            for item in (
                capabilities
                if capabilities is not None
                else business_capabilities(edition)
            )
        ],
        "reported_at": _iso(reported),
        "expires_at": _iso(expires),
    }
    if replay_safety is not None:
        advertisement["replay_safety"] = replay_safety
    require_valid_contract(advertisement, CAPABILITY_ADVERTISEMENT_SCHEMA)
    return advertisement


def build_penshot_task_input(
    *,
    script: str,
    script_id: str | None = None,
    language: Any | None = None,
    style: Any | None = None,
    config: Any | None = None,
    asset_manifest: Mapping[str, Any] | None = None,
    scene_range: Mapping[str, Any] | None = None,
    continuity_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验 PenShot 任务输入领域载荷。"""
    payload: dict[str, Any] = {"script": script}
    if script_id is not None:
        payload["script_id"] = script_id
    if language is not None:
        payload["language"] = _enum_value(language)
    if style is not None:
        payload["style"] = _enum_value(style)
    config_dict = _as_dict(config, "config")
    # 契约对象中不出现 null；省略值为 None 的配置项，保持与默认值语义一致。
    config_dict = {
        key: value for key, value in config_dict.items() if value is not None
    }
    if config_dict:
        payload["config"] = config_dict
    if asset_manifest is not None:
        payload["asset_manifest"] = dict(asset_manifest)
    if scene_range is not None:
        payload["scene_range"] = dict(scene_range)
    if continuity_context is not None:
        payload["continuity_context"] = dict(continuity_context)
    require_valid_contract(payload, PENSHOT_TASK_INPUT_SCHEMA)
    return payload


def validate_penshot_task_input(payload: Any) -> list[str]:
    """校验 PenShot 任务输入领域载荷。"""
    return validate_contract(payload, PENSHOT_TASK_INPUT_SCHEMA)


def require_valid_penshot_task_input(payload: Any) -> None:
    """要求 PenShot 任务输入通过契约校验。"""
    require_valid_contract(payload, PENSHOT_TASK_INPUT_SCHEMA)


def validate_penshot_task_output(payload: Any) -> list[str]:
    """校验 PenShot 任务输出（FilmPlan 结构）。"""
    return validate_contract(payload, PENSHOT_TASK_OUTPUT_SCHEMA)


def require_valid_penshot_task_output(payload: Any) -> None:
    """要求 PenShot 任务输出通过契约校验。"""
    require_valid_contract(payload, PENSHOT_TASK_OUTPUT_SCHEMA)


def build_agent_result(
    *,
    result_type: str,
    result_data: Mapping[str, Any],
    agent_version: str = PENSHOT_AGENT_VERSION,
    edition: str = "community",
    display_name: str | None = None,
    artifacts: Iterable[Mapping[str, Any]] | None = None,
    produced_at: datetime | str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验 PenShot Agent Result。"""
    if edition not in {"community", "professional"}:
        raise ValueError(f"不支持的 edition: {edition}")
    default_name = (
        "PenShot Community" if edition == "community" else "PenShot Professional"
    )
    result: dict[str, Any] = {
        "agent": {
            "agent_id": PENSHOT_AGENT_ID,
            "agent_version": agent_version,
            "edition": edition,
            "display_name": display_name or default_name,
        },
        "result_type": result_type,
        "result_data": dict(result_data),
        "produced_at": _iso(produced_at or _utc_now()),
    }
    if artifacts is not None:
        result["artifacts"] = [dict(item) for item in artifacts]
    if metadata is not None:
        result["metadata"] = dict(metadata)
    require_valid_contract(result, AGENT_RESULT_SCHEMA)
    return result


def build_execution_result(
    *,
    execution_id: str,
    task_id: str,
    result_status: str,
    result_data: Mapping[str, Any] | None = None,
    error: Mapping[str, Any] | None = None,
    artifacts: Iterable[Mapping[str, Any]] | None = None,
    sandbox_attestation: Mapping[str, Any] | None = None,
    started_at: datetime | str | None = None,
    finished_at: datetime | str | None = None,
    reported_at: datetime | str | None = None,
) -> dict[str, Any]:
    """构建并校验 PenShot Execution Result。"""
    result: dict[str, Any] = {
        "execution_id": execution_id,
        "task_id": task_id,
        "result_status": result_status,
        "reported_at": _iso(reported_at or _utc_now()),
    }
    if result_data is not None:
        result["result_data"] = dict(result_data)
    if error is not None:
        result["error"] = dict(error)
    if artifacts is not None:
        result["artifacts"] = [dict(item) for item in artifacts]
    if sandbox_attestation is not None:
        result["sandbox_attestation"] = dict(sandbox_attestation)
    if started_at is not None:
        result["started_at"] = _iso(started_at)
    if finished_at is not None:
        result["finished_at"] = _iso(finished_at)
    require_valid_contract(result, EXECUTION_RESULT_SCHEMA)
    return result


def build_error(
    *,
    error_code: str,
    error_category: str,
    message: str,
    severity: str = "ERROR",
    retryable: bool = False,
    retry_after_ms: int | None = None,
    occurred_at: datetime | str | None = None,
    context: Mapping[str, Any] | None = None,
    details: Mapping[str, Any] | None = None,
    cause: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验 HelpenX 统一错误对象。"""
    classification: dict[str, Any] = {
        "error_category": error_category,
        "severity": severity,
        "retryable": retryable,
    }
    if retry_after_ms is not None:
        classification["retry_after_ms"] = retry_after_ms
    error: dict[str, Any] = {
        "error_code": error_code,
        "error_category": error_category,
        "message": message,
        "occurred_at": _iso(occurred_at or _utc_now()),
        "classification": classification,
    }
    if context is not None:
        error["context"] = dict(context)
    if details is not None:
        error["details"] = dict(details)
    if cause is not None:
        error["cause"] = dict(cause)
    require_valid_contract(error, ERROR_SCHEMA)
    return error


def build_penshot_execution_bundle(
    film_plan: Mapping[str, Any],
    *,
    task_id: str,
    started_at: datetime | str | None = None,
    finished_at: datetime | str | None = None,
    edition: str = "community",
    agent_version: str = PENSHOT_AGENT_VERSION,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """组装并校验 PenShot 成功任务输出的 Agent Result 与 Execution Result。"""
    produced_at = _iso(finished_at or _utc_now())
    agent_result = build_agent_result(
        result_type="storyboard.generation",
        result_data=dict(film_plan),
        agent_version=agent_version,
        edition=edition,
        produced_at=produced_at,
    )
    execution_id = f"execution_{task_id}"
    execution_result = build_execution_result(
        execution_id=execution_id,
        task_id=task_id,
        result_status="SUCCEEDED",
        result_data={"film_plan": dict(film_plan)},
        started_at=started_at,
        finished_at=finished_at,
        reported_at=produced_at,
    )
    return agent_result, execution_result


def build_human_interaction(
    *,
    interaction_id: str,
    execution_id: str,
    assignment_id: str,
    prompt: str,
    interaction_type: str = "APPROVAL",
    interaction_status: str = "PENDING",
    checkpoint_id: str | None = None,
    requested_at: datetime | str | None = None,
    deadline_at: datetime | str | None = None,
    requested_by: Mapping[str, Any] | None = None,
    trace_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验人工介入请求。"""
    interaction: dict[str, Any] = {
        "interaction_id": interaction_id,
        "execution_id": execution_id,
        "assignment_id": assignment_id,
        "interaction_type": interaction_type,
        "prompt": prompt,
        "interaction_status": interaction_status,
        "requested_at": _iso(requested_at or _utc_now()),
        "requested_by": dict(
            requested_by or {"actor_id": PENSHOT_AGENT_ID, "actor_type": "AGENT"}
        ),
    }
    if checkpoint_id is not None:
        interaction["checkpoint_id"] = checkpoint_id
    if deadline_at is not None:
        interaction["deadline_at"] = _iso(deadline_at)
    if trace_context is not None:
        interaction["trace_context"] = dict(trace_context)
    require_valid_contract(interaction, HUMAN_INTERACTION_SCHEMA)
    return interaction


def build_human_interaction_submission(
    *,
    interaction_id: str,
    submission_id: str,
    payload: Mapping[str, Any],
    submission_type: str = "APPROVAL",
    submitted_by: Mapping[str, Any] | None = None,
    submitted_at: datetime | str | None = None,
    trace_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验人工介入提交。"""
    submission: dict[str, Any] = {
        "interaction_id": interaction_id,
        "submission_id": submission_id,
        "submitted_by": dict(
            submitted_by or {"actor_id": "user", "actor_type": "USER"}
        ),
        "submission_type": submission_type,
        "payload": dict(payload),
        "submitted_at": _iso(submitted_at or _utc_now()),
    }
    if trace_context is not None:
        submission["trace_context"] = dict(trace_context)
    require_valid_contract(submission, HUMAN_INTERACTION_SUBMISSION_SCHEMA)
    return submission


__all__ = [
    "AGENT_DEFINITION_SCHEMA",
    "AGENT_RESULT_SCHEMA",
    "CAPABILITY_ADVERTISEMENT_SCHEMA",
    "COMMUNITY_BUSINESS_CAPABILITIES",
    "ERROR_SCHEMA",
    "EXECUTION_RESULT_SCHEMA",
    "HUMAN_INTERACTION_SCHEMA",
    "HUMAN_INTERACTION_SUBMISSION_SCHEMA",
    "PENSHOT_AGENT_ID",
    "PENSHOT_AGENT_VERSION",
    "PENSHOT_PROVIDER",
    "PENSHOT_TASK_INPUT_CONTRACT_ID",
    "PENSHOT_TASK_INPUT_SCHEMA",
    "PENSHOT_TASK_OUTPUT_CONTRACT_ID",
    "PENSHOT_TASK_OUTPUT_SCHEMA",
    "PENSHOT_TASK_TYPES",
    "PROFESSIONAL_BUSINESS_CAPABILITIES",
    "build_agent_definition",
    "build_agent_result",
    "build_capability_advertisement",
    "build_error",
    "build_execution_result",
    "build_human_interaction",
    "build_human_interaction_submission",
    "build_penshot_execution_bundle",
    "build_penshot_task_input",
    "business_capabilities",
    "require_valid_penshot_task_input",
    "require_valid_penshot_task_output",
    "validate_penshot_task_input",
    "validate_penshot_task_output",
]
