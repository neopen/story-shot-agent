"""公共插件 SPI 的注册、权限与 FilmPlan 增强测试。"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest

from penshot.core.contracts import FilmPlan
from penshot.plugins import (
    PLUGIN_API_VERSION,
    PLUGIN_NAMESPACE,
    Capability,
    CapabilityNotFoundError,
    FilmPlanEnhancer,
    Plugin,
    PluginCapabilityDeclaration,
    PluginCompatibility,
    PluginCompatibilityError,
    PluginConfigurationError,
    PluginContext,
    PluginManifest,
    PluginMetadata,
    PluginPermissionError,
    PluginRegistry,
    PluginServices,
    PortProvider,
    discover_plugins,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def plan() -> FilmPlan:
    """读取共享契约官方示例作为有效计划基线。"""
    example = ROOT / "tests" / "fixtures" / "contracts"
    data = json.loads((example / "film-plan.json").read_text(encoding="utf-8"))
    return FilmPlan.model_validate(data)


def _manifest(
    plugin_id: str = "example.plugin",
    capabilities: tuple[tuple[str, str | None], ...] = (),
    permissions: tuple[str, ...] = (),
    *,
    api_version: str | None = "1.0",
    penshot_version: str | None = None,
    python_version: str | None = None,
    configuration: dict[str, Any] | None = None,
) -> PluginManifest:
    """创建符合公共清单结构的最小插件清单。"""
    return PluginManifest(
        manifest_version="1.0",
        plugin=PluginMetadata(
            plugin_id=plugin_id,
            plugin_version="1.2.3",
            edition="professional",
            capabilities=[
                PluginCapabilityDeclaration(
                    capability_id=capability_id,
                    version=version,
                )
                for capability_id, version in capabilities
            ],
        ),
        entrypoint="example.plugin:Plugin",
        compatibility=PluginCompatibility(
            api_version=api_version,
            penshot_version=penshot_version,
            python_version=python_version,
        ),
        permissions=list(permissions),
        configuration=configuration or {},
    )


class _Plugin(Plugin):
    """测试用插件实现。"""

    def __init__(
        self,
        manifest: PluginManifest,
        capabilities: tuple[Capability, ...] = (),
        enhancers: tuple[FilmPlanEnhancer, ...] = (),
    ) -> None:
        self.manifest = manifest
        self._capabilities = capabilities
        self._enhancers = enhancers

    def capabilities(self) -> tuple[Capability, ...]:
        """返回测试能力。"""
        return self._capabilities

    def enhancers(self) -> tuple[FilmPlanEnhancer, ...]:
        """返回测试增强钩子。"""
        return self._enhancers


def test_public_plugin_package_does_not_import_internal_modules() -> None:
    """公共插件包只允许依赖 core.contracts 与 engine.ports，不得拉入社区内部实现。"""
    package = ROOT / "src" / "penshot" / "plugins"
    internal_prefixes = (
        "penshot.agents",
        "penshot.harness",
        "penshot.providers",
        "penshot.adapters",
        "penshot.app",
        "penshot.neopen",
    )
    for path in package.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                assert not any(
                    name == prefix or name.startswith(f"{prefix}.")
                    for prefix in internal_prefixes
                ), f"{path} imports {name}"
                # engine 只允许依赖稳定的端口包，禁止拉入社区实现层
                assert not (
                    name == "penshot.engine"
                    or (
                        name.startswith("penshot.engine.")
                        and name != "penshot.engine.ports"
                        and not name.startswith("penshot.engine.ports.")
                    )
                ), f"{path} imports {name}"
                # 公共 SPI 只允许依赖 core.contracts，禁止依赖 core 的其他实现
                assert not (
                    name == "penshot.core"
                    or (
                        name.startswith("penshot.core.")
                        and not name.startswith("penshot.core.contracts")
                    )
                ), f"{path} imports {name}"


def test_manifest_allows_omitted_optional_fields() -> None:
    """Schema 可选字段省略后不得被序列化成非法 null。"""
    manifest = _manifest()
    manifest.plugin.name = None
    manifest.plugin.description = None
    manifest.compatibility = None

    registry = PluginRegistry()
    registry.register(_Plugin(manifest))

    assert PLUGIN_API_VERSION == "1.0"


def test_manifest_schema_rejects_duplicate_permissions() -> None:
    """清单权限必须唯一，重复声明应转换为公共配置错误。"""
    plugin = _Plugin(_manifest(permissions=("storage.read", "storage.read")))

    with pytest.raises(PluginConfigurationError, match="清单无效"):
        PluginRegistry().register(plugin)


def test_registry_rejects_incompatible_plugin_api() -> None:
    """插件 API 版本与宿主不兼容时不得激活。"""
    plugin = _Plugin(_manifest(api_version="2.0"))

    with pytest.raises(PluginCompatibilityError, match="2.0"):
        PluginRegistry().register(plugin)


def test_registry_rejects_incompatible_penshot_version(monkeypatch) -> None:
    """插件声明的宿主发行版范围不匹配时不得激活。"""
    monkeypatch.setattr("penshot.version.__version__", "0.4.9")
    plugin = _Plugin(_manifest(penshot_version=">=1.0.0,<2.0.0"))

    with pytest.raises(PluginCompatibilityError, match="penshot"):
        PluginRegistry().register(plugin)


def test_registry_rejects_incompatible_python_version() -> None:
    """插件声明的 Python 版本范围不匹配时不得激活。"""
    plugin = _Plugin(_manifest(python_version="<3.0"))

    with pytest.raises(PluginCompatibilityError, match="Python"):
        PluginRegistry().register(plugin)


def test_registry_accepts_compatible_host_versions(monkeypatch) -> None:
    """匹配的宿主发行版与 Python 范围允许激活。"""
    monkeypatch.setattr("penshot.version.__version__", "0.4.9")
    plugin = _Plugin(
        _manifest(
            penshot_version=">=0.4.9,<2.0.0",
            python_version=">=3.8",
        )
    )

    assert PluginRegistry().register(plugin) is not None


def test_registry_skips_penshot_version_in_source_tree(monkeypatch) -> None:
    """源码树没有发行元数据时跳过 penshot_version 校验。"""
    monkeypatch.setattr("penshot.version.__version__", "0.0.0+source")
    plugin = _Plugin(_manifest(penshot_version=">=99.0"))

    assert PluginRegistry().register(plugin) is not None


def test_registry_rejects_invalid_version_declaration() -> None:
    """无法解析的版本范围视为清单错误。"""
    plugin = _Plugin(_manifest(penshot_version="not a specifier"))

    with pytest.raises(PluginCompatibilityError, match="兼容声明无效"):
        PluginRegistry().register(plugin)


def test_registry_rejects_port_permission_not_in_manifest() -> None:
    """端口所需权限必须先在清单中声明。"""

    class _PortPlugin(_Plugin):
        def ports(self) -> tuple[PortProvider, ...]:
            return (
                PortProvider(
                    "cache",
                    lambda: object(),
                    permissions=frozenset({"network.connect"}),
                ),
            )

    with pytest.raises(PluginConfigurationError, match="端口权限未在清单声明"):
        PluginRegistry().register(_PortPlugin(_manifest()))


def test_port_resolution_requires_host_grant() -> None:
    """端口解析前必须校验宿主授权。"""

    class _PortPlugin(_Plugin):
        def ports(self) -> tuple[PortProvider, ...]:
            return (
                PortProvider(
                    "cache",
                    lambda: "cache-instance",
                    permissions=frozenset({"storage.read"}),
                ),
            )

    denied = PluginRegistry().register(
        _PortPlugin(_manifest(permissions=("storage.read",)))
    )

    with pytest.raises(PluginPermissionError, match="storage.read"):
        denied.resolve_port("cache")

    allowed = PluginRegistry(granted_permissions={"storage.read"}).register(
        _PortPlugin(_manifest(permissions=("storage.read",)))
    )

    assert allowed.resolve_port("cache") == "cache-instance"


def test_registry_configures_plugin_before_ports() -> None:
    """宿主配置必须在 ports() 前合并注入，清单默认值可被覆盖。"""

    class _ConfiguredPlugin(_Plugin):
        def __init__(self, manifest: PluginManifest) -> None:
            super().__init__(manifest)
            self.received: dict[str, Any] | None = None
            self.ports_called = False

        def configure(self, config) -> None:
            self.received = dict(config)

        def ports(self) -> tuple[PortProvider, ...]:
            self.ports_called = True
            assert self.received is not None
            value = self.received["value"]
            return (PortProvider("cache", lambda: value),)

    plugin = _ConfiguredPlugin(
        _manifest(configuration={"value": "default", "keep": "default"})
    )
    registry = PluginRegistry(
        configuration={"example.plugin": {"value": "host"}}
    ).register(plugin)

    assert plugin.ports_called is True
    assert plugin.received == {"value": "host", "keep": "default"}
    assert registry.resolve_port("cache") == "host"


def test_registry_injects_services_before_ports() -> None:
    """宿主服务必须在 ports() 前注入，并保持实例身份不变。"""
    received: dict[str, Any] = {}

    class _ServicePlugin(_Plugin):
        def configure_services(self, services: PluginServices) -> None:
            received["llm"] = services.llm
            received["planner"] = services.get("window_planner")

        def ports(self) -> tuple[PortProvider, ...]:
            assert isinstance(received["llm"], object)
            return (PortProvider("cache", lambda: received["llm"]),)

    llm = object()
    planner = object()
    registry = PluginRegistry(
        services=PluginServices(
            llm=llm,
            extras={"window_planner": planner},
        )
    ).register(_ServicePlugin(_manifest()))

    assert received == {"llm": llm, "planner": planner}
    assert registry.resolve_port("cache") is llm


def test_disabled_plugin_is_not_configured() -> None:
    """停用插件不得触发配置注入或端口构造。"""

    class _ConfiguredPlugin(_Plugin):
        def configure(self, config) -> None:
            raise AssertionError("停用插件不应被配置")

        def ports(self) -> tuple[PortProvider, ...]:
            raise AssertionError("停用插件不应提供端口")

    registry = PluginRegistry(
        configuration={"example.plugin": {"enabled": False}}
    ).register(_ConfiguredPlugin(_manifest()))

    assert registry.ports == ()


async def test_disabled_plugin_is_not_registered() -> None:
    """宿主可通过配置停用插件而不激活其能力。"""
    capability = Capability("example.echo", "1.0", lambda request, context: request)
    plugin = _Plugin(
        _manifest(capabilities=(("example.echo", "1.0"),)),
        capabilities=(capability,),
    )
    registry = PluginRegistry(
        configuration={"example.plugin": {"enabled": False}}
    ).register(plugin)

    with pytest.raises(CapabilityNotFoundError):
        await registry.invoke("example.echo")


async def test_sync_and_async_capabilities_preserve_request_context() -> None:
    """同步和异步能力均应收到稳定版本与调用上下文。"""
    calls: list[tuple[str, str | None, str | None]] = []

    def sync_handler(request, context):
        calls.append((request.capability_id, request.task_id, context.script_id))
        return "sync"

    async def async_handler(request, context):
        calls.append((request.capability_id, request.task_id, context.script_id))
        return "async"

    registry = PluginRegistry()
    registry.register(
        _Plugin(
            _manifest(
                "sync.plugin",
                capabilities=(("example.sync", "1.0"),),
            ),
            capabilities=(Capability("example.sync", "1.0", sync_handler),),
        )
    ).register(
        _Plugin(
            _manifest(
                "async.plugin",
                capabilities=(("example.async", "1.0"),),
            ),
            capabilities=(Capability("example.async", "1.0", async_handler),),
        )
    )

    assert (
        await registry.invoke("example.sync", task_id="task_1", script_id="script_1")
        == "sync"
    )
    assert (
        await registry.invoke("example.async", task_id="task_2", script_id="script_2")
        == "async"
    )
    assert calls == [
        ("example.sync", "task_1", "script_1"),
        ("example.async", "task_2", "script_2"),
    ]


async def test_capability_version_must_match() -> None:
    """显式版本请求只能命中同一能力版本。"""
    capability = Capability("example.echo", "1.0", lambda request, context: "ok")
    registry = PluginRegistry().register(
        _Plugin(
            _manifest(capabilities=(("example.echo", "1.0"),)),
            capabilities=(capability,),
        )
    )

    with pytest.raises(CapabilityNotFoundError, match="example.echo@2.0"):
        await registry.invoke("example.echo", capability_version="2.0")


async def test_payload_and_configuration_are_isolated_per_call() -> None:
    """插件修改入参不得污染宿主配置或后续调用。"""
    host_payload = {"nested": {"value": "original"}}
    host_configuration = {"example.plugin": {"nested": {"value": "original"}}}

    def handler(request, context):
        request.payload["nested"]["value"] = "plugin"
        context.config["nested"]["value"] = "plugin"
        return request.payload["nested"]["value"]

    capability = Capability("example.mutate", "1.0", handler)
    registry = PluginRegistry(configuration=host_configuration).register(
        _Plugin(
            _manifest(
                capabilities=(("example.mutate", "1.0"),),
                configuration={"nested": {"value": "default"}},
            ),
            capabilities=(capability,),
        )
    )

    assert await registry.invoke("example.mutate", host_payload) == "plugin"
    assert await registry.invoke("example.mutate", host_payload) == "plugin"
    assert host_payload == {"nested": {"value": "original"}}
    assert host_configuration == {"example.plugin": {"nested": {"value": "original"}}}


async def test_permission_denial_and_minimal_context() -> None:
    """未授权调用必须失败，已授权上下文只暴露本次所需权限。"""
    seen: list[frozenset[str]] = []

    def handler(request, context: PluginContext):
        seen.append(context.permissions)
        return "ok"

    capability = Capability(
        "example.read",
        "1.0",
        handler,
        permissions=frozenset({"storage.read"}),
    )
    plugin = _Plugin(
        _manifest(
            capabilities=(("example.read", "1.0"),),
            permissions=("storage.read", "secret.read"),
        ),
        capabilities=(capability,),
    )

    denied_registry = PluginRegistry().register(plugin)
    with pytest.raises(PluginPermissionError, match="storage.read"):
        await denied_registry.invoke("example.read")

    registry = PluginRegistry(
        granted_permissions={"storage.read", "secret.read"}
    ).register(plugin)
    assert await registry.invoke("example.read") == "ok"
    assert seen == [frozenset({"storage.read"})]


async def test_duplicate_capability_registration_is_atomic() -> None:
    """重复能力拒绝后不得覆盖首个提供者或留下部分注册状态。"""
    first = Capability("example.echo", "1.0", lambda request, context: "first")
    second = Capability("example.echo", "1.0", lambda request, context: "second")
    third = Capability("example.third", "1.0", lambda request, context: "third")
    registry = PluginRegistry().register(
        _Plugin(
            _manifest("first.plugin", capabilities=(("example.echo", "1.0"),)),
            capabilities=(first,),
        )
    )

    with pytest.raises(PluginConfigurationError, match="已由 first.plugin"):
        registry.register(
            _Plugin(
                _manifest("second.plugin", capabilities=(("example.echo", "1.0"),)),
                capabilities=(second,),
            )
        )
    registry.register(
        _Plugin(
            _manifest("third.plugin", capabilities=(("example.third", "1.0"),)),
            capabilities=(third,),
        )
    )

    assert await registry.invoke("example.echo") == "first"
    assert await registry.invoke("example.third") == "third"


def test_duplicate_plugin_registration_is_rejected() -> None:
    """同一插件标识只能激活一次。"""
    plugin = _Plugin(_manifest())
    registry = PluginRegistry().register(plugin)

    with pytest.raises(PluginConfigurationError, match="重复注册"):
        registry.register(plugin)


def test_runtime_capability_must_be_declared_with_matching_version() -> None:
    """运行时能力必须与清单声明及版本一致。"""
    capability = Capability("example.echo", "1.0", lambda request, context: "ok")
    plugin = _Plugin(
        _manifest(capabilities=(("example.echo", "2.0"),)),
        capabilities=(capability,),
    )

    with pytest.raises(PluginConfigurationError, match="版本与清单不一致"):
        PluginRegistry().register(plugin)


def test_runtime_permission_must_be_declared() -> None:
    """运行时能力不得使用清单未声明的权限。"""
    capability = Capability(
        "example.read",
        "1.0",
        lambda request, context: "ok",
        permissions=frozenset({"storage.read"}),
    )
    plugin = _Plugin(
        _manifest(capabilities=(("example.read", "1.0"),)),
        capabilities=(capability,),
    )

    with pytest.raises(PluginConfigurationError, match="权限未在清单声明"):
        PluginRegistry().register(plugin)


async def test_enhancer_uses_deep_copy_and_host_managed_revision(plan: FilmPlan):
    """增强钩子不得原地修改输入，修订和审计由宿主统一写入。"""
    original_title = plan.script.title

    def enhance(candidate, context):
        assert context.phase == "after"
        candidate.script.title = "专业版增强"
        return candidate

    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("after", enhance),),
    )
    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(plugin)

    enhanced = await registry.enhance_film_plan(plan, "after")

    assert plan.script.title == original_title
    assert enhanced.script.title == "专业版增强"
    assert enhanced.revision == plan.revision + 1
    assert enhanced.extensions[PLUGIN_NAMESPACE] == {
        "api_version": PLUGIN_API_VERSION,
        "applied": [
            {
                "plugin_id": "example.plugin",
                "plugin_version": "1.2.3",
                "phase": "after",
            }
        ],
    }


async def test_multiple_enhancers_share_one_revision_in_registration_order(
    plan: FilmPlan,
):
    """多个钩子按注册顺序执行，但一次增强只递增一个修订。"""
    observed: list[str] = []

    def first(candidate, context):
        candidate.script.title = "first"
        return candidate

    def second(candidate, context):
        observed.append(candidate.script.title)
        candidate.story_analysis.logline = "second"
        return candidate

    registry = PluginRegistry(granted_permissions={"workflow.extend"})
    registry.register(
        _Plugin(
            _manifest("first.plugin", permissions=("workflow.extend",)),
            enhancers=(FilmPlanEnhancer("before", first),),
        )
    ).register(
        _Plugin(
            _manifest("second.plugin", permissions=("workflow.extend",)),
            enhancers=(FilmPlanEnhancer("before", second),),
        )
    )

    enhanced = await registry.enhance_film_plan(plan, "before")

    assert observed == ["first"]
    assert enhanced.revision == plan.revision + 1
    assert [
        item["plugin_id"] for item in enhanced.extensions[PLUGIN_NAMESPACE]["applied"]
    ] == ["first.plugin", "second.plugin"]


async def test_unchanged_enhancer_does_not_bump_revision(plan: FilmPlan):
    """钩子返回等价计划时不得产生空修订。"""
    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("after", lambda candidate, context: candidate),),
    )
    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(plugin)

    enhanced = await registry.enhance_film_plan(plan, "after")

    assert enhanced is plan
    assert PLUGIN_NAMESPACE not in enhanced.extensions


@pytest.mark.parametrize("field", ["plan_id", "script_id", "revision"])
async def test_enhancer_cannot_change_protected_identity(plan: FilmPlan, field: str):
    """插件不得修改计划身份或直接操纵修订。"""
    if field == "plan_id":
        candidate = plan.model_copy(update={"plan_id": "other_plan"})
    elif field == "script_id":
        data = plan.model_dump(mode="python", by_alias=True)
        data["script"]["script_id"] = "other_script"
        candidate = FilmPlan.model_validate(data)
    else:
        candidate = plan.model_copy(update={"revision": plan.revision + 1})

    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("after", lambda current, context: candidate),),
    )
    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(plugin)

    with pytest.raises(PluginConfigurationError):
        await registry.enhance_film_plan(plan, "after")


async def test_enhancer_candidate_must_pass_full_contract(plan: FilmPlan):
    """结构上可建模但生产语义无效的计划必须被拒绝。"""

    def enhance(candidate, context):
        candidate.shots[0].scene_id = "missing_scene"
        return candidate

    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("after", enhance),),
    )
    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(plugin)

    with pytest.raises(PluginConfigurationError, match="无效 FilmPlan"):
        await registry.enhance_film_plan(plan, "after")


async def test_enhancer_cannot_tamper_with_host_audit(plan: FilmPlan):
    """插件审计命名空间由宿主独占。"""

    def enhance(candidate, context):
        candidate.extensions[PLUGIN_NAMESPACE] = {"applied": []}
        return candidate

    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("after", enhance),),
    )
    registry = PluginRegistry(granted_permissions={"workflow.extend"}).register(plugin)

    with pytest.raises(PluginConfigurationError, match="审计命名空间"):
        await registry.enhance_film_plan(plan, "after")


async def test_enhancer_requires_host_permission(plan: FilmPlan):
    """增强钩子未获授权时必须在执行前失败。"""
    called = False

    def enhance(candidate, context):
        nonlocal called
        called = True
        return candidate

    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("before", enhance),),
    )
    registry = PluginRegistry().register(plugin)

    with pytest.raises(PluginPermissionError, match="workflow.extend"):
        await registry.enhance_film_plan(plan, "before")
    assert called is False


def test_enhancer_phase_filtering(plan: FilmPlan):
    """阶段查询只反映已激活且匹配的增强钩子。"""
    plugin = _Plugin(
        _manifest(permissions=("workflow.extend",)),
        enhancers=(FilmPlanEnhancer("before", lambda candidate, context: None),),
    )
    registry = PluginRegistry().register(plugin)

    assert registry.has_enhancers("before") is True
    assert registry.has_enhancers("after") is False


def test_entry_point_discovery_does_not_register_or_authorize(monkeypatch):
    """Entry Point 仅发现插件实例，不执行注册或授权。"""

    class EntryPoint:
        name = "example"
        value = "example.plugin:Plugin"

        def load(self):
            return _Plugin(_manifest())

    groups: list[str] = []
    monkeypatch.setattr(
        "penshot.plugins.registry.registry.entry_points",
        lambda group: groups.append(group) or [EntryPoint()],
    )

    discovered = discover_plugins()

    assert groups == ["penshot.plugins"]
    assert len(discovered) == 1
    assert isinstance(discovered[0], _Plugin)


def test_broken_entry_point_is_skipped(monkeypatch):
    """单个插件加载失败只跳过自身，不影响其他插件发现。"""

    class BrokenEntryPoint:
        name = "broken"
        value = "broken.plugin:Plugin"

        def load(self):
            raise ImportError("broken plugin")

    class GoodEntryPoint:
        name = "example"
        value = "example.plugin:Plugin"

        def load(self):
            return _Plugin(_manifest())

    monkeypatch.setattr(
        "penshot.plugins.registry.registry.entry_points",
        lambda group: [BrokenEntryPoint(), GoodEntryPoint()],
    )

    discovered = discover_plugins()

    assert [plugin.manifest.plugin.plugin_id for plugin in discovered] == [
        "example.plugin"
    ]
