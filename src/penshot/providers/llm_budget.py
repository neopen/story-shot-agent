"""LLM token 预算与用量登记。

同时对接 NeoTask 的 ``report_cost`` / ``remaining_budget``：任务在 NeoTask
Worker 内执行时用量会实时汇总到任务成本；不在 Worker 上下文时自动退化
为纯本地统计。预算采用严格上限，超限后在下一次 LLM 调用前抛错，避免
继续消耗 token。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


class LLMBudgetExceeded(RuntimeError):
    """任务级 LLM token 预算已耗尽。"""

    def __init__(
        self,
        message: str,
        *,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = "LLM_BUDGET_EXCEEDED"
        self.snapshot = dict(snapshot or {})


@dataclass
class TaskLLMBudget:
    """单任务 LLM 用量累加器。"""

    max_tokens: int | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    api_calls: int = 0
    cache_hits: int = 0
    estimated_cost: float = 0.0
    currency: str = ""
    per_agent: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def tokens_used(self) -> int:
        return self.tokens_in + self.tokens_out

    def remaining_tokens(self) -> int | None:
        if self.max_tokens is None:
            return None
        return max(0, self.max_tokens - self.tokens_used)


_TASK_BUDGET: ContextVar[TaskLLMBudget | None] = ContextVar(
    "penshot_llm_task_budget", default=None
)


@contextmanager
def use_llm_budget(max_tokens: int | None = None) -> Iterator[TaskLLMBudget]:
    """为当前执行上下文绑定任务级 LLM token 预算。"""
    normalized = (
        int(max_tokens) if isinstance(max_tokens, int) and max_tokens > 0 else None
    )
    budget = TaskLLMBudget(max_tokens=normalized)
    token = _TASK_BUDGET.set(budget)
    try:
        yield budget
    finally:
        _TASK_BUDGET.reset(token)


def get_llm_budget() -> TaskLLMBudget | None:
    """返回当前任务预算账本。"""
    return _TASK_BUDGET.get()


def _neotask_remaining_budget() -> dict[str, Any] | None:
    try:
        from neotask import remaining_budget
    except Exception:
        return None
    try:
        snapshot = remaining_budget()
    except Exception:
        return None
    return dict(snapshot) if isinstance(snapshot, dict) else None


def _neotask_report_cost(
    *,
    tokens_in: int,
    tokens_out: int,
    api_calls: int,
    estimated_cost: float = 0.0,
    currency: str = "",
) -> bool:
    try:
        from neotask import report_cost
    except Exception:
        return False
    try:
        return bool(
            report_cost(
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                api_calls=api_calls,
                estimated_cost=estimated_cost if estimated_cost else None,
                currency=currency or None,
            )
        )
    except Exception:
        return False


def remaining_llm_tokens() -> int | None:
    """返回本地账本与 NeoTask 剩余 token 的较小值；均无限制时返回 None。"""
    budget = _TASK_BUDGET.get()
    local_remaining = budget.remaining_tokens() if budget is not None else None
    snapshot = _neotask_remaining_budget()
    remote_remaining = None
    if snapshot is not None and snapshot.get("remaining_tokens") is not None:
        try:
            remote_remaining = max(0, int(snapshot["remaining_tokens"]))
        except (TypeError, ValueError):
            remote_remaining = None
    if local_remaining is None:
        return remote_remaining
    if remote_remaining is None:
        return local_remaining
    return min(local_remaining, remote_remaining)


def ensure_llm_budget_available(
    agent: str,
    requested_max_tokens: int | None = None,
) -> int | None:
    """在调用 LLM 前校验预算，并把输出上限收敛到剩余 token。"""
    budget = _TASK_BUDGET.get()
    snapshot = _neotask_remaining_budget()
    exceeded_detail: dict[str, Any] = {}
    if budget is not None and budget.max_tokens is not None:
        if budget.tokens_used >= budget.max_tokens:
            exceeded_detail["local"] = {
                "max_tokens": budget.max_tokens,
                "tokens_used": budget.tokens_used,
            }
    if snapshot is not None:
        remaining = snapshot.get("remaining_tokens")
        if (
            snapshot.get("exceeded")
            or snapshot.get("cost_exceeded")
            or snapshot.get("tokens_exceeded")
            or (isinstance(remaining, int) and remaining <= 0)
        ):
            exceeded_detail["neotask"] = snapshot
    if exceeded_detail:
        detail = "; ".join(f"{key}={value}" for key, value in exceeded_detail.items())
        raise LLMBudgetExceeded(
            f"LLM token 预算已耗尽（agent={agent or 'unknown'}，{detail}）",
            snapshot=snapshot,
        )

    limit = remaining_llm_tokens()
    if limit is None:
        return requested_max_tokens
    if requested_max_tokens is None:
        return None if limit <= 0 else limit
    if limit <= 0:
        raise LLMBudgetExceeded(
            f"LLM token 预算已耗尽（agent={agent or 'unknown'}）",
            snapshot=snapshot,
        )
    return min(int(requested_max_tokens), limit)


def record_llm_usage(
    agent: str,
    *,
    tokens_in: int = 0,
    tokens_out: int = 0,
    api_calls: int = 0,
    estimated_cost: float = 0.0,
    currency: str = "",
    cache_hit: bool = False,
) -> None:
    """登记一次 LLM 调用的 token 用量，并同步给 NeoTask。"""
    safe_in = max(0, int(tokens_in or 0))
    safe_out = max(0, int(tokens_out or 0))
    safe_calls = max(0, int(api_calls or 0))
    budget = _TASK_BUDGET.get()
    if budget is not None:
        budget.tokens_in += safe_in
        budget.tokens_out += safe_out
        budget.api_calls += safe_calls
        budget.cache_hits += 1 if cache_hit else 0
        budget.estimated_cost += float(estimated_cost or 0.0)
        if currency:
            if not budget.currency:
                budget.currency = currency
            elif budget.currency != currency:
                budget.currency = "MIXED"
        key = agent or "unknown"
        entry = budget.per_agent.setdefault(
            key,
            {
                "tokens_in": 0,
                "tokens_out": 0,
                "api_calls": 0,
                "cache_hits": 0,
            },
        )
        entry["tokens_in"] += safe_in
        entry["tokens_out"] += safe_out
        entry["api_calls"] += safe_calls
        entry["cache_hits"] += 1 if cache_hit else 0

    if safe_in or safe_out or (safe_calls and not cache_hit):
        _neotask_report_cost(
            tokens_in=safe_in,
            tokens_out=safe_out,
            api_calls=0 if cache_hit else safe_calls,
            estimated_cost=estimated_cost,
            currency=currency,
        )


def get_llm_budget_summary() -> dict[str, Any]:
    """返回当前上下文预算与用量快照，用于元数据与审计输出。"""
    budget = _TASK_BUDGET.get()
    summary: dict[str, Any] = {
        "max_tokens": budget.max_tokens if budget is not None else None,
        "tokens_in": budget.tokens_in if budget is not None else 0,
        "tokens_out": budget.tokens_out if budget is not None else 0,
        "tokens_used": budget.tokens_used if budget is not None else 0,
        "api_calls": budget.api_calls if budget is not None else 0,
        "cache_hits": budget.cache_hits if budget is not None else 0,
        "per_agent": dict(budget.per_agent) if budget is not None else {},
    }
    snapshot = _neotask_remaining_budget()
    if snapshot is not None:
        summary["neotask"] = snapshot
    return summary


__all__ = [
    "LLMBudgetExceeded",
    "TaskLLMBudget",
    "ensure_llm_budget_available",
    "get_llm_budget",
    "get_llm_budget_summary",
    "record_llm_usage",
    "remaining_llm_tokens",
    "use_llm_budget",
]
