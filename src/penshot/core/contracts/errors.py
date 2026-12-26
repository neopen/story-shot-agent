"""共享契约统一错误映射。

把 REST/MCP/任务执行中的异常与状态映射为 ``error.schema.json``
规范错误对象；调用方既可使用可读的 ``message``，也可读取稳定
的 ``error_code`` 与 ``error_category``。
"""

from __future__ import annotations

from typing import Any

from penshot.core.contracts.penshot import build_error

_HTTP_STATUS_ERROR: dict[int, tuple[str, str, str, bool]] = {
    400: ("HTTP_BAD_REQUEST", "VALIDATION", "ERROR", False),
    401: ("HTTP_UNAUTHORIZED", "AUTHENTICATION", "ERROR", False),
    403: ("HTTP_FORBIDDEN", "AUTHORIZATION", "ERROR", False),
    404: ("RESOURCE_NOT_FOUND", "RESOURCE", "ERROR", False),
    408: ("REQUEST_TIMEOUT", "TIMEOUT", "ERROR", True),
    409: ("HTTP_CONFLICT", "TRANSIENT", "WARNING", True),
    422: ("HTTP_UNPROCESSABLE_ENTITY", "VALIDATION", "ERROR", False),
    429: ("HTTP_RATE_LIMITED", "TRANSIENT", "WARNING", True),
    500: ("INTERNAL_ERROR", "INTERNAL", "ERROR", False),
    503: ("SERVICE_UNAVAILABLE", "TRANSIENT", "ERROR", True),
    504: ("GATEWAY_TIMEOUT", "TIMEOUT", "ERROR", True),
}


def build_contract_error(
    error_code: str,
    error_category: str,
    message: str,
    *,
    severity: str = "ERROR",
    retryable: bool = False,
    retry_after_ms: int | None = None,
    task_id: str | None = None,
    operation: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构建并校验共享契约错误对象。"""
    context: dict[str, Any] = {"component": "PenShot", "agent_id": "penshot"}
    if task_id:
        context["task_id"] = task_id
    if operation:
        context["operation"] = operation
    return build_error(
        error_code=error_code,
        error_category=error_category,
        message=message or "Unknown error",
        severity=severity,
        retryable=retryable,
        retry_after_ms=retry_after_ms,
        context=context,
        details=details,
    )


def error_from_http_status(
    status_code: int,
    message: str,
    *,
    task_id: str | None = None,
    operation: str | None = None,
    error_code: str | None = None,
) -> dict[str, Any]:
    """把 HTTP 状态码映射为规范错误对象。"""
    code, category, severity, retryable = _HTTP_STATUS_ERROR.get(
        status_code,
        (
            "INTERNAL_ERROR" if status_code >= 500 else "HTTP_BAD_REQUEST",
            "INTERNAL" if status_code >= 500 else "VALIDATION",
            "ERROR",
            False,
        ),
    )
    return build_contract_error(
        error_code or code,
        category,
        str(message),
        severity=severity,
        retryable=retryable,
        task_id=task_id,
        operation=operation,
        details={"http_status": status_code},
    )


def error_from_exception(
    exc: BaseException,
    *,
    task_id: str | None = None,
    operation: str | None = None,
) -> dict[str, Any]:
    """把运行时异常映射为规范错误对象。"""
    message = str(exc) or exc.__class__.__name__
    if isinstance(exc, ValueError):
        return build_contract_error(
            "VALIDATION_ERROR",
            "VALIDATION",
            message,
            task_id=task_id,
            operation=operation,
        )
    if isinstance(exc, TimeoutError):
        return build_contract_error(
            "OPERATION_TIMEOUT",
            "TIMEOUT",
            message,
            retryable=True,
            task_id=task_id,
            operation=operation,
        )
    if isinstance(exc, PermissionError):
        return build_contract_error(
            "PERMISSION_DENIED",
            "AUTHORIZATION",
            message,
            task_id=task_id,
            operation=operation,
        )
    if isinstance(exc, FileNotFoundError):
        return build_contract_error(
            "RESOURCE_NOT_FOUND",
            "RESOURCE",
            message,
            task_id=task_id,
            operation=operation,
        )
    return build_contract_error(
        "INTERNAL_ERROR",
        "INTERNAL",
        message,
        task_id=task_id,
        operation=operation,
    )


def error_from_task_message(
    message: str,
    *,
    task_id: str | None = None,
) -> dict[str, Any]:
    """把工作流失败信息映射为规范错误对象。"""
    text = message or "工作流执行失败"
    lowered = text.lower()
    if "超时" in text or "timeout" in lowered:
        return build_contract_error(
            "WORKFLOW_TIMEOUT",
            "TIMEOUT",
            text,
            retryable=True,
            task_id=task_id,
            operation="plan",
        )
    if "取消" in text or "cancel" in lowered:
        return build_contract_error(
            "TASK_CANCELLED",
            "CANCELLATION",
            text,
            task_id=task_id,
            operation="plan",
        )
    if "能力" in text or "capability" in lowered:
        return build_contract_error(
            "CAPABILITY_UNAVAILABLE",
            "CAPABILITY",
            text,
            task_id=task_id,
            operation="plan",
        )
    if "校验" in text or "validation" in lowered or "非法" in text:
        return build_contract_error(
            "VALIDATION_ERROR",
            "VALIDATION",
            text,
            task_id=task_id,
            operation="plan",
        )
    return build_contract_error(
        "WORKFLOW_FAILED",
        "INTERNAL",
        text,
        task_id=task_id,
        operation="plan",
    )


__all__ = [
    "build_contract_error",
    "error_from_exception",
    "error_from_http_status",
    "error_from_task_message",
]
