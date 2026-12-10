"""1.0 公共 API 冻结面测试。"""

from __future__ import annotations

import inspect

import penshot
import penshot.plugins
import penshot.sdk

TOP_LEVEL_EXPORTS = {
    "HttpServer",
    "PenshotFunction",
    "PenshotMCPServer",
    "ShotConfig",
    "ShotLanguage",
    "__version__",
    "plan",
}

SDK_EXPORTS = {
    "PenshotFunction",
    "PenshotResult",
    "create_penshot_agent",
    "plan",
}

PLUGIN_EXPORTS = {
    "PLUGIN_API_VERSION",
    "Capability",
    "CapabilityRequest",
    "FilmPlanEnhancer",
    "Plugin",
    "PluginCompatibility",
    "PluginContext",
    "PluginManifest",
    "PluginRegistry",
    "PluginServices",
    "PortProvider",
    "conformance_errors",
    "discover_plugins",
    "validate_plugin",
}

PLAN_PARAMETERS = {
    "script",
    "policy",
    "metadata",
    "engine",
    "executor",
    "plugin_registry",
    "scene_range",
    "continuity_context",
    "asset_manifest",
    "required_capabilities",
    "pipeline",
}


def test_top_level_public_exports_remain_available() -> None:
    """1.0 顶层导出只能追加，不能静默移除。"""
    assert TOP_LEVEL_EXPORTS <= set(penshot.__all__)
    for name in TOP_LEVEL_EXPORTS:
        assert getattr(penshot, name) is not None


def test_sdk_public_exports_remain_available() -> None:
    """SDK 导出面必须保持稳定。"""
    assert SDK_EXPORTS <= set(penshot.sdk.__all__)
    for name in SDK_EXPORTS:
        assert getattr(penshot.sdk, name) is not None


def test_plugin_public_exports_remain_available() -> None:
    """插件 SPI 导出面必须保持稳定。"""
    assert PLUGIN_EXPORTS <= set(penshot.plugins.__all__)
    for name in PLUGIN_EXPORTS:
        assert getattr(penshot.plugins, name) is not None


def test_plan_signature_remains_compatible() -> None:
    """``penshot.plan()`` 的关键参数不得在 1.x 中移除或改名。"""
    parameters = inspect.signature(penshot.plan).parameters
    assert PLAN_PARAMETERS <= set(parameters)
