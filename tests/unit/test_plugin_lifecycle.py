"""插件生命周期与故障隔离测试。"""

from __future__ import annotations

import pytest

from penshot.plugins import (
    Capability,
    CapabilityNotFoundError,
    Plugin,
    PluginCapabilityDeclaration,
    PluginCompatibility,
    PluginLifecycleError,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PortProvider,
)


def _manifest(plugin_id: str, capability_id: str = "example.echo") -> PluginManifest:
    """创建最小清单。"""
    return PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id=plugin_id,
            plugin_version="0.1.0",
            edition="third-party",
            capabilities=[
                PluginCapabilityDeclaration(
                    capability_id=capability_id,
                    version="1.0",
                )
            ],
        ),
        entrypoint=f"{plugin_id}:Plugin",
        compatibility=PluginCompatibility(api_version="1.0"),
        permissions=[],
        configuration={},
    )


class _LifecyclePlugin(Plugin):
    """记录生命周期事件并可注入故障。"""

    def __init__(
        self,
        plugin_id: str,
        *,
        events: list[str] | None = None,
        fail_startup: bool = False,
        fail_shutdown: bool = False,
        port_name: str | None = None,
        capability_id: str = "example.echo",
    ) -> None:
        self.manifest = _manifest(plugin_id, capability_id)
        self.events = events if events is not None else []
        self._plugin_id = plugin_id
        self._fail_startup = fail_startup
        self._fail_shutdown = fail_shutdown
        self._port_name = port_name
        self._capability_id = capability_id

    def startup(self) -> None:
        self.events.append(f"{self._plugin_id}:startup")
        if self._fail_startup:
            raise RuntimeError("startup boom")

    def shutdown(self) -> None:
        self.events.append(f"{self._plugin_id}:shutdown")
        if self._fail_shutdown:
            raise RuntimeError("shutdown boom")

    def capabilities(self) -> tuple[Capability, ...]:
        return (
            Capability(
                self._capability_id,
                "1.0",
                lambda request, context: request.payload.get("message", "ok"),
            ),
        )

    def ports(self) -> tuple[PortProvider, ...]:
        if self._port_name is None:
            return ()
        return (PortProvider(self._port_name, lambda: "port-instance"),)


def test_startup_runs_after_registration() -> None:
    """插件激活成功后调用 startup，并保持能力可用。"""
    plugin = _LifecyclePlugin("lifecycle.plugin")
    registry = PluginRegistry().register(plugin)

    assert plugin.events == ["lifecycle.plugin:startup"]
    assert registry.capabilities == ("example.echo",)


async def test_startup_failure_rolls_back_registration() -> None:
    """startup 失败必须回滚能力与端口。"""
    plugin = _LifecyclePlugin(
        "lifecycle.broken",
        fail_startup=True,
        port_name="cache",
    )
    registry = PluginRegistry()

    with pytest.raises(PluginLifecycleError, match="启动失败"):
        registry.register(plugin)

    assert registry.capabilities == ()
    assert registry.ports == ()
    assert registry.resolve_port("cache") is None
    with pytest.raises(CapabilityNotFoundError):
        await registry.invoke("example.echo")


def test_register_all_isolates_failures() -> None:
    """批量注册时单个插件失败不得影响其他插件。"""
    broken = _LifecyclePlugin("lifecycle.broken", fail_startup=True)
    healthy = _LifecyclePlugin("lifecycle.healthy")
    registry = PluginRegistry()

    failures = registry.register_all([broken, healthy])

    assert len(failures) == 1
    assert failures[0].plugin_id == "lifecycle.broken"
    assert isinstance(failures[0].error, PluginLifecycleError)
    assert registry.capabilities == ("example.echo",)


def test_register_all_can_fail_fast() -> None:
    """continue_on_error=False 时保留严格失败语义。"""
    broken = _LifecyclePlugin("lifecycle.broken", fail_startup=True)
    registry = PluginRegistry()

    with pytest.raises(PluginLifecycleError):
        registry.register_all([broken], continue_on_error=False)


def test_unregister_removes_entries_and_calls_shutdown() -> None:
    """注销插件必须移除索引并调用 shutdown。"""
    plugin = _LifecyclePlugin("lifecycle.plugin", port_name="cache")
    registry = PluginRegistry().register(plugin)

    assert registry.unregister("lifecycle.plugin") is True

    assert plugin.events == [
        "lifecycle.plugin:startup",
        "lifecycle.plugin:shutdown",
    ]
    assert registry.capabilities == ()
    assert registry.ports == ()
    assert registry.unregister("lifecycle.plugin") is False


def test_shutdown_failure_keeps_registry_consistent() -> None:
    """shutdown 失败只告警，不得留下残余注册。"""
    plugin = _LifecyclePlugin("lifecycle.plugin", fail_shutdown=True)
    registry = PluginRegistry().register(plugin)

    assert registry.unregister("lifecycle.plugin") is True
    assert registry.capabilities == ()


def test_close_shuts_down_in_reverse_registration_order() -> None:
    """close 按注册逆序关闭全部插件。"""
    events: list[str] = []
    first = _LifecyclePlugin("first.plugin", events=events)
    second = _LifecyclePlugin(
        "second.plugin",
        events=events,
        capability_id="example.echo.second",
    )
    registry = PluginRegistry()

    with registry:
        registry.register(first)
        events.append("registered-second")
        registry.register(second)

    assert events == [
        "first.plugin:startup",
        "registered-second",
        "second.plugin:startup",
        "second.plugin:shutdown",
        "first.plugin:shutdown",
    ]
