"""能力声明与协商测试。"""

from __future__ import annotations

import pytest

import penshot
from penshot.engine.community.engine import CommunityEngine
from penshot.engine.community.runtime import CommunityRuntime
from penshot.engine.ports.capabilities import (
    COMMUNITY_CAPABILITY_IDS,
    CapabilityNegotiationError,
    CapabilityRequirement,
    negotiate_capabilities,
)
from penshot.plugins import (
    Capability,
    Plugin,
    PluginCapabilityDeclaration,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
)


def _manifest(plugin_id: str, capability_id: str, version: str) -> PluginManifest:
    """创建声明单项能力的插件清单。"""
    return PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id=plugin_id,
            plugin_version="1.0.0",
            edition="professional",
            capabilities=[
                PluginCapabilityDeclaration(
                    capability_id=capability_id,
                    version=version,
                )
            ],
        ),
        entrypoint=f"{plugin_id}:Plugin",
    )


class _CapabilityPlugin(Plugin):
    """提供单项能力的测试插件。"""

    def __init__(self, plugin_id: str, capability_id: str, version: str) -> None:
        self.manifest = _manifest(plugin_id, capability_id, version)
        self._capability = Capability(
            capability_id, version, lambda request, context: None
        )

    def capabilities(self) -> tuple[Capability, ...]:
        return (self._capability,)


def test_community_capability_matrix_is_declared() -> None:
    """社区能力以带版本与 Stage 的规格声明，而非散落字符串。"""
    specs = CommunityEngine.capabilities()
    ids = tuple(spec.capability_id for spec in specs)

    assert COMMUNITY_CAPABILITY_IDS == set(ids)
    assert CommunityEngine.default_capabilities() == ids
    assert {"quality.audit.basic", "continuity.check.basic"} <= set(ids)
    assert all(spec.version == "1.0" for spec in specs)


def test_negotiation_uses_community_defaults() -> None:
    """未显式指定版本时，基础能力由社区实现满足。"""
    resolution = negotiate_capabilities(
        [
            "script.parse.basic",
            CapabilityRequirement("prompt.optimize.basic", "1.0"),
        ]
    )

    assert [
        (item.capability_id, item.source, item.provider) for item in resolution
    ] == [
        ("script.parse.basic", "community", "community"),
        ("prompt.optimize.basic", "community", "community"),
    ]


def test_plugin_capability_wins_over_community() -> None:
    """插件增强能力优先；版本不匹配时回退社区基础实现。"""
    registry = PluginRegistry().register(
        _CapabilityPlugin("pro.prompt", "prompt.optimize.basic", "2.0")
    )

    plugin = negotiate_capabilities(["prompt.optimize.basic"], registry)
    exact = negotiate_capabilities(
        [CapabilityRequirement("prompt.optimize.basic", "2.0")], registry
    )
    fallback = negotiate_capabilities(
        [CapabilityRequirement("prompt.optimize.basic", "1.0")], registry
    )

    assert (plugin[0].source, plugin[0].provider) == ("plugin", "pro.prompt")
    assert (exact[0].source, exact[0].version) == ("plugin", "2.0")
    assert (fallback[0].source, fallback[0].version) == ("community", "1.0")


def test_unknown_capability_is_rejected() -> None:
    """社区与插件都没有的能力必须显式失败。"""
    with pytest.raises(CapabilityNegotiationError) as exc:
        negotiate_capabilities(["missing.capability"])

    assert exc.value.missing == ("missing.capability",)


def test_version_mismatch_is_rejected() -> None:
    """显式版本无法满足时不得静默降级。"""
    with pytest.raises(CapabilityNegotiationError, match="版本不匹配"):
        negotiate_capabilities([CapabilityRequirement("script.parse.basic", "9.9")])


def test_registry_negotiation_delegates_to_shared_contract() -> None:
    """插件注册表提供同一套协商入口。"""
    registry = PluginRegistry().register(
        _CapabilityPlugin("pro.script", "script.enhance", "1.5")
    )

    resolution = registry.negotiate_capabilities(["script.enhance"])

    assert (resolution[0].source, resolution[0].provider) == (
        "plugin",
        "pro.script",
    )


def test_runtime_negotiates_at_startup() -> None:
    """运行时启动时完成协商，缺失能力立即失败。"""
    runtime = CommunityRuntime(required_capabilities=["script.parse.basic"])
    assert runtime.capability_resolution[0].provider == "community"

    with pytest.raises(CapabilityNegotiationError):
        CommunityRuntime(required_capabilities=["missing.capability"])


def test_public_plan_rejects_missing_capability_before_planning() -> None:
    """公开入口在规划前完成能力校验。"""
    with pytest.raises(CapabilityNegotiationError):
        penshot.plan("剧本内容", required_capabilities=["missing.capability"])
