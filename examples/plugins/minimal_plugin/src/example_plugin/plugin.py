"""最小 PenShot 插件模板。

演示公共 SPI 的完整接入方式：

- 清单声明能力、权限与兼容范围；
- ``configure`` 接收宿主配置，``configure_services`` 接收运行时服务；
- ``capabilities()`` 提供能力；
- ``ports()`` 注册需要宿主授权的 cache 端口。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from penshot.engine.ports import InMemoryCache
from penshot.plugins import (
    PLUGIN_API_VERSION,
    Capability,
    CapabilityRequest,
    Plugin,
    PluginCapabilityDeclaration,
    PluginCompatibility,
    PluginContext,
    PluginManifest,
    PluginMetadata,
    PluginServices,
    PortProvider,
)

PLUGIN_ID = "example.penshot-plugin"
CAPABILITY_VERSION = "1.0"


class ExamplePlugin(Plugin):
    """示例插件：一个能力 + 一个受权限约束的端口。"""

    manifest = PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id=PLUGIN_ID,
            plugin_version="0.1.0",
            edition="third-party",
            name="PenShot Example Plugin",
            description="最小插件模板",
            capabilities=[
                PluginCapabilityDeclaration(
                    capability_id="example.echo",
                    version=CAPABILITY_VERSION,
                )
            ],
        ),
        entrypoint="example_plugin.plugin:ExamplePlugin",
        compatibility=PluginCompatibility(
            api_version=PLUGIN_API_VERSION,
            penshot_version=">=0.4.9,<2.0.0",
            python_version=">=3.10",
        ),
        permissions=["storage.read", "storage.write"],
        configuration={"greeting": "hello"},
    )

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        # 显式构造配置优先于宿主配置
        self._config = dict(config or {})
        self._services = PluginServices()

    def configure(self, config: Mapping[str, Any]) -> None:
        """合并清单默认配置与宿主配置。"""
        merged = dict(config)
        merged.update(self._config)
        self._config = merged

    def configure_services(self, services: PluginServices) -> None:
        """接收宿主运行时服务（LLM、知识/记忆实例等）。"""
        self._services = services

    def capabilities(self) -> tuple[Capability, ...]:
        return (
            Capability(
                "example.echo",
                CAPABILITY_VERSION,
                self._echo,
                display_name="回显示例",
                category="example",
            ),
        )

    def ports(self) -> tuple[PortProvider, ...]:
        """注册需要 storage 权限的 cache 端口。"""
        return (
            PortProvider(
                "cache",
                lambda: InMemoryCache(default_ttl=60),
                permissions=frozenset({"storage.read", "storage.write"}),
            ),
        )

    def _echo(
        self, request: CapabilityRequest, context: PluginContext
    ) -> dict[str, Any]:
        """返回请求载荷与当前配置状态。"""
        return {
            "payload": dict(request.payload),
            "greeting": self._config.get("greeting"),
            "has_llm": self._services.llm is not None,
        }
