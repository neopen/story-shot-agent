"""冻结端口清单与解析优先级测试。"""

from __future__ import annotations

import pytest

from penshot.engine.ports import (
    KNOWN_PORT_NAMES,
    PORT_SPECS,
    PortName,
    coerce_port_name,
    is_known_port,
    resolve_port,
)
from penshot.engine.ports.stage import StageFactoryPort


def test_frozen_port_names_cover_specs() -> None:
    """端口清单与规格表必须一一对应。"""
    assert KNOWN_PORT_NAMES == {name.value for name in PortName}
    assert set(PORT_SPECS) == set(PortName)
    assert PORT_SPECS[PortName.STAGE_FACTORY].protocol is StageFactoryPort
    assert PORT_SPECS[PortName.PLANNING_ENGINE].consumer == "sdk.facade.plan"
    assert (
        PORT_SPECS[PortName.CHECKPOINT_STORE].consumer
        == "engine.community.workflow.MultiAgentPipeline"
    )
    assert (
        PORT_SPECS[PortName.OBSERVABILITY_EXPORTER].consumer
        == "engine.community.workflow.MultiAgentPipeline"
    )
    assert is_known_port("checkpoint_store") is True
    assert is_known_port("observability_exporter") is True
    assert is_known_port("story_memory") is False


def test_no_unregistered_ports_are_exposed() -> None:
    """没有插件消费者的端口不得登记，避免虚假扩展点。"""
    for name in ("llm", "execution", "film_plan_repository", "embedding", "story_memory"):
        assert is_known_port(name) is False


def test_unknown_port_name_is_rejected() -> None:
    """未登记端口名必须拒绝，已登记名称保持枚举身份。"""
    with pytest.raises(ValueError, match="未知端口"):
        coerce_port_name("llm")
    assert coerce_port_name(PortName.CACHE) is PortName.CACHE


class _Resolver:
    """记录调用顺序的最小端口解析器。"""

    def __init__(self, provided: dict[str, object] | None = None) -> None:
        self.provided = provided or {}
        self.requested: list[str] = []

    def resolve_port(self, port_name: str) -> object | None:
        self.requested.append(port_name)
        return self.provided.get(port_name)


def test_resolve_priority_explicit_over_plugin_over_default() -> None:
    """装配优先级固定为显式 > 插件 > 默认。"""
    explicit = object()
    provided = object()
    fallback = object()
    resolver = _Resolver({"cache": provided})

    assert (
        resolve_port(explicit, PortName.CACHE, resolver, lambda: fallback) is explicit
    )
    assert resolve_port(None, PortName.CACHE, resolver, lambda: fallback) is provided
    assert resolve_port(None, PortName.MEMORY, resolver, lambda: fallback) is fallback
    assert resolve_port(None, PortName.MEMORY, None, None) is None
    assert resolver.requested == ["cache", "memory"]
