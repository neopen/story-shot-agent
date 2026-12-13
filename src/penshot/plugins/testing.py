"""第三方插件 SPI 一致性测试工具。

不依赖 pytest，插件作者可以在自己的测试框架中调用：

- ``validate_plugin(...)``：校验失败时抛出 ``PluginConformanceError``；
- ``conformance_errors(...)``：返回全部错误文本，便于聚合报告。

校验覆盖清单、能力、增强钩子、端口结构，以及完整的
``PluginRegistry`` 注册流程；可选校验端口工厂能否在宿主授权下解析。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from penshot.plugins.api.models import (
    Capability,
    FilmPlanEnhancer,
    Plugin,
    PluginManifest,
    PluginServices,
    PortProvider,
)
from penshot.plugins.registry.registry import PluginRegistry


class PluginConformanceError(AssertionError):
    """插件未通过 SPI 一致性检查。"""


def conformance_errors(
    plugin: Plugin,
    *,
    expected_plugin_id: str | None = None,
    configuration: Mapping[str, Mapping[str, Any]] | None = None,
    granted_permissions: Collection[str] = (),
    services: PluginServices | None = None,
    resolve_ports: bool = False,
) -> tuple[str, ...]:
    """返回插件未通过的一致性检查项；通过时返回空元组。"""
    errors: list[str] = []
    manifest = getattr(plugin, "manifest", None)
    if not isinstance(manifest, PluginManifest):
        return ("插件必须提供 PluginManifest",)
    if expected_plugin_id and manifest.plugin.plugin_id != expected_plugin_id:
        errors.append(
            f"插件标识不匹配: 期望 {expected_plugin_id}，"
            f"实际 {manifest.plugin.plugin_id}"
        )

    _collect_items(plugin, "capabilities", Capability, errors)
    _collect_items(plugin, "enhancers", FilmPlanEnhancer, errors)
    _collect_items(plugin, "ports", PortProvider, errors)

    try:
        registry = PluginRegistry(
            configuration=configuration,
            granted_permissions=granted_permissions,
            services=services,
        ).register(plugin)
    except Exception as exc:
        errors.append(f"注册失败: {exc}")
        return tuple(errors)

    if resolve_ports:
        for port_name in registry.ports:
            try:
                registry.resolve_port(port_name)
            except Exception as exc:
                errors.append(f"端口 {port_name} 解析失败: {exc}")

    return tuple(errors)


def validate_plugin(
    plugin: Plugin,
    *,
    expected_plugin_id: str | None = None,
    configuration: Mapping[str, Mapping[str, Any]] | None = None,
    granted_permissions: Collection[str] = (),
    services: PluginServices | None = None,
    resolve_ports: bool = False,
) -> None:
    """校验插件一致性，失败时抛出 ``PluginConformanceError``。"""
    errors = conformance_errors(
        plugin,
        expected_plugin_id=expected_plugin_id,
        configuration=configuration,
        granted_permissions=granted_permissions,
        services=services,
        resolve_ports=resolve_ports,
    )
    if errors:
        raise PluginConformanceError("; ".join(errors))


def _collect_items(
    plugin: Plugin,
    method_name: str,
    expected_type: type,
    errors: list[str],
) -> tuple[Any, ...]:
    """调用插件声明方法并检查返回类型。"""
    method = getattr(plugin, method_name, None)
    if not callable(method):
        errors.append(f"插件必须提供 {method_name}()")
        return ()
    try:
        items = tuple(method())
    except Exception as exc:
        errors.append(f"{method_name}() 执行失败: {exc}")
        return ()
    for index, item in enumerate(items):
        if not isinstance(item, expected_type):
            errors.append(
                f"{method_name}()[{index}] 必须是 {expected_type.__name__}，"
                f"实际为 {type(item).__name__}"
            )
    return items


__all__ = ["PluginConformanceError", "conformance_errors", "validate_plugin"]
