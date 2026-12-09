"""SPI 版本兼容与弃用策略测试。"""

from __future__ import annotations

import pytest

import penshot.engine.ports.registry as ports_registry_module
import penshot.plugins.registry.registry as plugin_registry_module
from penshot.engine.ports.registry import (
    PORT_SPECS,
    SPI_DEPRECATIONS,
    SPI_VERSION,
    SpiDeprecation,
    deprecation_warning,
    find_deprecation,
    is_spi_compatible,
)
from penshot.plugins import (
    PLUGIN_API_VERSION,
    Plugin,
    PluginCompatibility,
    PluginCompatibilityError,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PortProvider,
)


def _manifest(api_version: str) -> PluginManifest:
    """创建声明 SPI 版本的插件清单。"""
    return PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id="version.test",
            plugin_version="1.0.0",
            edition="professional",
            capabilities=[],
        ),
        entrypoint="version.test:Plugin",
        compatibility=PluginCompatibility(api_version=api_version),
    )


class _VersionPlugin(Plugin):
    """仅用于版本校验的测试插件。"""

    def __init__(self, api_version: str, ports: tuple[PortProvider, ...] = ()) -> None:
        self.manifest = _manifest(api_version)
        self._ports = ports

    def ports(self) -> tuple[PortProvider, ...]:
        return self._ports


def test_plugin_api_version_matches_spi_version() -> None:
    """插件清单版本与端口 SPI 版本必须保持单一事实来源。"""
    assert PLUGIN_API_VERSION == SPI_VERSION


def test_every_port_spec_declares_current_spi_version() -> None:
    """所有冻结端口都声明当前 SPI 版本。"""
    assert {spec.version for spec in PORT_SPECS.values()} == {SPI_VERSION}
    assert SPI_DEPRECATIONS == ()


@pytest.mark.parametrize(
    ("declared", "current", "expected"),
    [
        (None, "1.0", True),
        ("", "1.0", True),
        ("1.0", "1.0", True),
        ("1.1", "1.2", True),
        ("1.2", "1.0", False),
        ("2.0", "1.0", False),
        ("one", "1.0", False),
    ],
)
def test_is_spi_compatible(declared: str | None, current: str, expected: bool) -> None:
    """主版本必须一致，插件次版本不得高于宿主。"""
    assert is_spi_compatible(declared, current) is expected


def test_registry_accepts_older_minor_on_newer_host(monkeypatch) -> None:
    """宿主升级次版本后，旧插件仍可继续注册。"""
    monkeypatch.setattr(plugin_registry_module, "SPI_VERSION", "1.2")

    PluginRegistry().register(_VersionPlugin("1.1"))


def test_registry_rejects_next_major() -> None:
    """跨主版本必须拒绝。"""
    with pytest.raises(PluginCompatibilityError, match="2.0"):
        PluginRegistry().register(_VersionPlugin("2.0"))


def test_registry_rejects_malformed_spi_version() -> None:
    """无法解析的版本不得静默接受。"""
    with pytest.raises(PluginCompatibilityError):
        PluginRegistry().register(_VersionPlugin("one"))


def test_deprecation_lookup_and_message(monkeypatch) -> None:
    """弃用记录可按类型与名称查询，并生成统一说明。"""
    item = SpiDeprecation(
        kind="port",
        name="cache",
        deprecated_since="1.0",
        removal_version="2.0",
        replacement="cache_v2",
        message="请迁移到新缓存端口",
    )
    monkeypatch.setattr(ports_registry_module, "SPI_DEPRECATIONS", (item,))

    assert find_deprecation("port", "cache") is item
    assert find_deprecation("capability", "cache") is None

    text = deprecation_warning(item)
    assert "cache" in text
    assert "2.0" in text
    assert "cache_v2" in text
    assert "请迁移" in text


def test_registry_warns_on_deprecated_port(monkeypatch) -> None:
    """注册与解析已弃用端口时都必须发出告警。"""
    item = SpiDeprecation(
        kind="port",
        name="cache",
        deprecated_since="1.0",
        removal_version="2.0",
        replacement="cache_v2",
    )
    monkeypatch.setattr(ports_registry_module, "SPI_DEPRECATIONS", (item,))
    monkeypatch.setattr(plugin_registry_module, "_WARNED_DEPRECATIONS", set())
    messages: list[str] = []
    monkeypatch.setattr(plugin_registry_module, "warning", messages.append)

    registry = PluginRegistry().register(
        _VersionPlugin("1.0", ports=(PortProvider("cache", lambda: object()),))
    )
    registry.resolve_port("cache")
    registry.resolve_port("cache")

    assert len(messages) == 1
    assert "cache" in messages[0]
