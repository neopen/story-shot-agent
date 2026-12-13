"""公共插件 SPI 一致性测试工具的覆盖。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from penshot.plugins import (
    Capability,
    Plugin,
    PluginCapabilityDeclaration,
    PluginCompatibility,
    PluginConformanceError,
    PluginManifest,
    PluginMetadata,
    PortProvider,
    conformance_errors,
    validate_plugin,
)


def _manifest(
    *,
    permissions: tuple[str, ...] = (),
    capabilities: tuple[tuple[str, str], ...] = (("example.echo", "1.0"),),
) -> PluginManifest:
    """创建最小插件清单。"""
    return PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id="example.plugin",
            plugin_version="0.1.0",
            edition="third-party",
            capabilities=[
                PluginCapabilityDeclaration(
                    capability_id=capability_id,
                    version=version,
                )
                for capability_id, version in capabilities
            ],
        ),
        entrypoint="example.plugin:Plugin",
        compatibility=PluginCompatibility(api_version="1.0"),
        permissions=list(permissions),
        configuration={},
    )


class _ExamplePlugin(Plugin):
    """可配置能力与端口的测试插件。"""

    def __init__(
        self,
        manifest: PluginManifest,
        *,
        capabilities: tuple[Capability, ...] | None = None,
        ports: tuple[PortProvider, ...] = (),
    ) -> None:
        self.manifest = manifest
        self._capabilities = (
            capabilities
            if capabilities is not None
            else (Capability("example.echo", "1.0", lambda request, context: "ok"),)
        )
        self._ports = ports

    def capabilities(self) -> tuple[Capability, ...]:
        return self._capabilities

    def ports(self) -> tuple[PortProvider, ...]:
        return self._ports


def test_valid_plugin_passes_conformance() -> None:
    """合法插件与可解析端口应通过一致性检查。"""
    plugin = _ExamplePlugin(
        _manifest(permissions=("storage.read",)),
        ports=(
            PortProvider(
                "cache",
                lambda: "cache",
                permissions=frozenset({"storage.read"}),
            ),
        ),
    )

    assert (
        conformance_errors(
            plugin,
            granted_permissions={"storage.read"},
            resolve_ports=True,
        )
        == ()
    )
    validate_plugin(
        plugin,
        expected_plugin_id="example.plugin",
        granted_permissions={"storage.read"},
        resolve_ports=True,
    )


def test_missing_manifest_is_reported() -> None:
    """缺少清单必须返回明确错误。"""

    class _NoManifest(Plugin):
        manifest: Any = None

    errors = conformance_errors(_NoManifest())

    assert errors == ("插件必须提供 PluginManifest",)


def test_undeclared_capability_is_reported() -> None:
    """运行时能力未在清单声明时必须失败。"""
    plugin = _ExamplePlugin(
        _manifest(capabilities=()),
        capabilities=(Capability("example.echo", "1.0", lambda r, c: "ok"),),
    )

    errors = conformance_errors(plugin)

    assert any("能力未在清单声明" in error for error in errors)


def test_port_permission_requires_declaration_and_grant() -> None:
    """端口权限必须先在清单声明，再获得宿主授权。"""
    undeclared = _ExamplePlugin(
        _manifest(),
        ports=(
            PortProvider(
                "cache",
                lambda: "cache",
                permissions=frozenset({"storage.read"}),
            ),
        ),
    )
    assert any(
        "端口权限未在清单声明" in error for error in conformance_errors(undeclared)
    )

    declared = _ExamplePlugin(
        _manifest(permissions=("storage.read",)),
        ports=(
            PortProvider(
                "cache",
                lambda: "cache",
                permissions=frozenset({"storage.read"}),
            ),
        ),
    )
    errors = conformance_errors(declared, resolve_ports=True)
    assert any("解析失败" in error and "storage.read" in error for error in errors)


def test_minimal_plugin_template_is_conformant() -> None:
    """示例插件模板必须持续通过公共 SPI 一致性检查。"""
    root = Path(__file__).resolve().parents[2]
    path = (
        root
        / "examples"
        / "plugins"
        / "minimal_plugin"
        / "src"
        / "example_plugin"
        / "plugin.py"
    )
    spec = importlib.util.spec_from_file_location("penshot_example_plugin", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    validate_plugin(
        module.ExamplePlugin(),
        expected_plugin_id="example.penshot-plugin",
        granted_permissions={"storage.read", "storage.write"},
        resolve_ports=True,
    )


def test_validate_plugin_raises_conformance_error() -> None:
    """校验失败时抛出统一的 PluginConformanceError。"""
    plugin = _ExamplePlugin(
        _manifest(capabilities=()),
        capabilities=(Capability("example.echo", "1.0", lambda r, c: "ok"),),
    )

    with pytest.raises(PluginConformanceError, match="能力未在清单声明"):
        validate_plugin(plugin)
