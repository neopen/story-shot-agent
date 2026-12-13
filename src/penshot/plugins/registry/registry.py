"""插件注册、能力调用与受控 FilmPlan 增强。"""

from __future__ import annotations

import copy
import inspect
import platform
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import entry_points
from types import MappingProxyType, TracebackType
from typing import Any, get_args

from jsonschema import ValidationError
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from penshot.core.contracts import FilmPlan, require_valid_film_plan
from penshot.core.contracts.shared.registry import validator_for
from penshot.engine.ports.capabilities import (
    COMMUNITY_CAPABILITIES,
    CapabilityRequirement,
    CapabilityResolution,
    CapabilitySpec,
)
from penshot.engine.ports.capabilities import (
    negotiate_capabilities as negotiate_requirements,
)
from penshot.engine.ports.registry import (
    PORT_SPECS,
    SPI_VERSION,
    SpiDeprecation,
    coerce_port_name,
    deprecation_warning,
    find_deprecation,
    is_known_port,
    is_spi_compatible,
)
from penshot.logger import warning
from penshot.plugins.api.models import (
    PLUGIN_API_VERSION,
    PLUGIN_NAMESPACE,
    Capability,
    CapabilityNotFoundError,
    CapabilityRequest,
    FilmPlanEnhancer,
    FilmPlanPhase,
    Plugin,
    PluginCapabilityDeclaration,
    PluginCompatibilityError,
    PluginConfigurationError,
    PluginContext,
    PluginLifecycleError,
    PluginManifest,
    PluginPermission,
    PluginPermissionError,
    PluginServices,
    PortProvider,
)

_VALID_PERMISSIONS = frozenset(get_args(PluginPermission))
# 进程内已告警的弃用项，避免每次解析端口都重复刷屏
_WARNED_DEPRECATIONS: set[tuple[str, str]] = set()


def _warn_deprecation(item: SpiDeprecation) -> None:
    """同一弃用项在一个进程内只告警一次。"""
    key = (item.kind, item.name)
    if key in _WARNED_DEPRECATIONS:
        return
    _WARNED_DEPRECATIONS.add(key)
    warning(deprecation_warning(item))


def _host_penshot_version() -> str:
    """读取运行时报告的 PenShot 版本，供插件发行版兼容校验。"""
    # 延迟导入，确保测试可以替换 penshot.version.__version__
    from penshot.version import __version__

    return __version__


def _require_version_specifier(
    plugin_id: str, subject: str, spec: str, current: str
) -> None:
    """按 PEP 440 范围校验插件声明的宿主版本兼容性。"""
    try:
        specifier = SpecifierSet(spec)
    except InvalidSpecifier as exc:
        raise PluginCompatibilityError(
            f"插件 {plugin_id} 的 {subject} 兼容声明无效: {spec}"
        ) from exc
    if not specifier.contains(current, prereleases=True):
        raise PluginCompatibilityError(
            f"插件 {plugin_id} 需要 {subject} {spec}，当前为 {current}"
        )


def _validate_compatibility(manifest: PluginManifest) -> None:
    """校验插件声明的 SPI、宿主发行版与 Python 版本范围。"""
    compatibility = manifest.compatibility
    if compatibility is None:
        return
    plugin_id = manifest.plugin.plugin_id
    if compatibility.api_version and not is_spi_compatible(
        compatibility.api_version, SPI_VERSION
    ):
        raise PluginCompatibilityError(
            f"插件 {plugin_id} 需要 SPI "
            f"{compatibility.api_version}，当前为 {SPI_VERSION}"
        )
    if compatibility.penshot_version:
        host_version = _host_penshot_version()
        if host_version.endswith("+source"):
            # 源码树直接导入时没有发行元数据，仅保留 SPI 版本校验
            warning(f"跳过插件 {plugin_id} 的 penshot_version 校验：宿主为源码树运行")
        else:
            _require_version_specifier(
                plugin_id, "penshot", compatibility.penshot_version, host_version
            )
    if compatibility.python_version:
        _require_version_specifier(
            plugin_id,
            "Python",
            compatibility.python_version,
            platform.python_version(),
        )


@dataclass(frozen=True)
class PluginRegistrationFailure:
    """批量注册时被故障隔离的单个插件。"""

    plugin_id: str | None
    error: BaseException


@dataclass(frozen=True)
class _Registration:
    """一个已激活插件的运行时索引。"""

    plugin: Plugin
    capabilities: Mapping[str, Capability]
    enhancers: tuple[FilmPlanEnhancer, ...]
    ports: Mapping[str, PortProvider]


class PluginRegistry:
    """显式注册插件并执行最小权限检查。"""

    def __init__(
        self,
        plugins: Sequence[Plugin] = (),
        *,
        configuration: Mapping[str, Mapping[str, Any]] | None = None,
        granted_permissions: Collection[str] = (),
        services: PluginServices | None = None,
    ) -> None:
        unknown = set(granted_permissions) - _VALID_PERMISSIONS
        if unknown:
            raise PluginConfigurationError(
                f"未知宿主权限: {', '.join(sorted(unknown))}"
            )
        self._configuration = copy.deepcopy(dict(configuration or {}))
        self._granted_permissions = frozenset(granted_permissions)
        # 运行时服务由宿主拥有，注册表只转发，不做深拷贝
        self._services = services or PluginServices()
        self._registrations: dict[str, _Registration] = {}
        self._capabilities: dict[str, tuple[str, Capability]] = {}
        self._ports: dict[str, tuple[str, PortProvider]] = {}
        for plugin in plugins:
            self.register(plugin)

    def register(self, plugin: Plugin) -> PluginRegistry:
        """验证并激活一个插件，失败时不保留部分注册状态。"""
        self._validate_plugin_shape(plugin)
        manifest = plugin.manifest
        try:
            validator_for("plugin/plugin-manifest.schema.json").validate(
                manifest.model_dump(mode="json", by_alias=True, exclude_none=True)
            )
        except ValidationError as exc:
            location = "/".join(map(str, exc.absolute_path)) or "manifest"
            raise PluginConfigurationError(
                f"插件清单无效 {location}: {exc.message}"
            ) from exc
        _validate_compatibility(manifest)
        plugin_id = manifest.plugin.plugin_id
        if plugin_id in self._registrations:
            raise PluginConfigurationError(f"插件重复注册: {plugin_id}")
        if not self._enabled(plugin_id):
            return self
        self._configure(plugin, manifest, plugin_id)
        self._configure_services(plugin)

        declared = self._declared_capabilities(manifest, plugin_id)
        capabilities = self._runtime_capabilities(plugin, manifest, declared)
        enhancers = self._runtime_enhancers(plugin, manifest)
        ports = self._runtime_ports(plugin, manifest)
        for capability_id in capabilities:
            existing_capability = self._capabilities.get(capability_id)
            if existing_capability is not None:
                raise PluginConfigurationError(
                    f"能力 {capability_id} 已由 {existing_capability[0]} 提供"
                )
        for port_name in ports:
            existing_port = self._ports.get(port_name)
            if existing_port is not None:
                raise PluginConfigurationError(
                    f"端口 {port_name} 已由 {existing_port[0]} 提供"
                )

        self._warn_deprecations(capabilities, ports)
        registration = _Registration(plugin, capabilities, enhancers, ports)
        self._registrations[plugin_id] = registration
        self._capabilities.update(
            (capability_id, (plugin_id, capability))
            for capability_id, capability in capabilities.items()
        )
        self._ports.update(
            (port_name, (plugin_id, provider)) for port_name, provider in ports.items()
        )
        try:
            self._call_lifecycle(plugin, "startup")
        except Exception as exc:
            self._rollback_registration(plugin_id, capabilities, ports)
            warning(f"插件 {plugin_id} 启动失败，已回滚: {exc}")
            raise PluginLifecycleError(f"插件 {plugin_id} 启动失败: {exc}") from exc
        return self

    def register_all(
        self,
        plugins: Iterable[Plugin],
        *,
        continue_on_error: bool = True,
    ) -> tuple[PluginRegistrationFailure, ...]:
        """批量注册插件，默认隔离单个插件的失败。"""
        failures: list[PluginRegistrationFailure] = []
        for plugin in plugins:
            manifest = getattr(plugin, "manifest", None)
            plugin_id = getattr(getattr(manifest, "plugin", None), "plugin_id", None)
            try:
                self.register(plugin)
            except Exception as exc:
                if not continue_on_error:
                    raise
                failures.append(PluginRegistrationFailure(plugin_id, exc))
                warning(f"跳过无法注册的插件 {plugin_id or '<unknown>'}: {exc}")
        return tuple(failures)

    def unregister(self, plugin_id: str) -> bool:
        """注销插件，释放其能力、端口与生命周期资源。"""
        registration = self._registrations.pop(plugin_id, None)
        if registration is None:
            return False
        self._remove_registration_entries(registration)
        try:
            self._call_lifecycle(registration.plugin, "shutdown")
        except Exception as exc:
            # 关闭失败不得破坏注册表一致性
            warning(f"插件 {plugin_id} 关闭失败: {exc}")
        return True

    def close(self) -> None:
        """按注册逆序关闭全部插件。"""
        for plugin_id in reversed(tuple(self._registrations)):
            self.unregister(plugin_id)

    def __enter__(self) -> PluginRegistry:  # noqa: PYI034 - Python 3.10 无 typing.Self
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _rollback_registration(
        self,
        plugin_id: str,
        capabilities: Mapping[str, Capability],
        ports: Mapping[str, PortProvider],
    ) -> None:
        """启动失败时回滚已写入的注册状态。"""
        self._registrations.pop(plugin_id, None)
        for capability_id in capabilities:
            self._capabilities.pop(capability_id, None)
        for port_name in ports:
            self._ports.pop(port_name, None)

    def _remove_registration_entries(self, registration: _Registration) -> None:
        """移除插件贡献的能力与端口索引。"""
        for capability_id in registration.capabilities:
            self._capabilities.pop(capability_id, None)
        for port_name in registration.ports:
            self._ports.pop(port_name, None)

    @staticmethod
    def _call_lifecycle(plugin: Plugin, name: str) -> None:
        """调用可选生命周期钩子。"""
        hook = getattr(plugin, name, None)
        if callable(hook):
            hook()

    async def invoke(
        self,
        capability_id: str,
        payload: Mapping[str, Any] | None = None,
        *,
        capability_version: str | None = None,
        task_id: str | None = None,
        script_id: str | None = None,
    ) -> Any:
        """调用能力并保留同步或异步插件实现。"""
        provider = self._capabilities.get(capability_id)
        if provider is None:
            raise CapabilityNotFoundError(f"能力不存在: {capability_id}")
        plugin_id, capability = provider
        if (
            capability_version is not None
            and capability.capability_version != capability_version
        ):
            raise CapabilityNotFoundError(
                f"能力版本不存在: {capability_id}@{capability_version}"
            )
        context = self._context(
            plugin_id,
            capability.permissions,
            task_id=task_id,
            script_id=script_id,
        )
        request = CapabilityRequest(
            capability_id=capability_id,
            capability_version=capability.capability_version,
            payload=MappingProxyType(copy.deepcopy(dict(payload or {}))),
            task_id=task_id,
            script_id=script_id,
        )
        result = capability.handler(request, context)
        return await result if inspect.isawaitable(result) else result

    async def enhance_film_plan(
        self,
        plan: FilmPlan,
        phase: FilmPlanPhase,
        *,
        task_id: str | None = None,
        script_id: str | None = None,
    ) -> FilmPlan:
        """在深拷贝候选计划上执行增强，并由宿主统一校验和修订。"""
        if phase not in ("before", "after"):
            raise PluginConfigurationError("增强阶段必须是 before 或 after")
        hooks = [
            (plugin_id, enhancer)
            for plugin_id, registration in self._registrations.items()
            for enhancer in registration.enhancers
            if enhancer.phase == phase
        ]
        if not hooks:
            return plan

        original_revision = plan.revision
        original_data = plan.model_dump(mode="json", by_alias=True)
        current = plan
        applied: list[dict[str, str]] = []
        for plugin_id, enhancer in hooks:
            context = self._context(
                plugin_id,
                enhancer.permissions,
                task_id=task_id,
                script_id=script_id,
                phase=phase,
            )
            candidate = enhancer.handler(current.model_copy(deep=True), context)
            candidate = await candidate if inspect.isawaitable(candidate) else candidate
            if candidate is None:
                continue
            current = self._validate_candidate(
                candidate, current, original_revision, plugin_id
            )
            applied.append(
                {
                    "plugin_id": plugin_id,
                    "plugin_version": self._registrations[
                        plugin_id
                    ].plugin.manifest.plugin.plugin_version,
                    "phase": phase,
                }
            )

        if not applied:
            return plan
        data = current.model_dump(mode="json", by_alias=True)
        if data == original_data:
            return plan
        data["revision"] = original_revision + 1
        namespace = data.setdefault("extensions", {}).setdefault(PLUGIN_NAMESPACE, {})
        history = list(namespace.get("applied") or [])
        namespace["api_version"] = PLUGIN_API_VERSION
        namespace["applied"] = history + applied
        enhanced = FilmPlan.model_validate(data)
        require_valid_film_plan(enhanced)
        return enhanced

    @property
    def capabilities(self) -> tuple[str, ...]:
        """已激活插件提供的全部能力 ID。"""
        return tuple(self._capabilities)

    @property
    def ports(self) -> tuple[str, ...]:
        """已激活插件提供的全部端口名。"""
        return tuple(self._ports)

    def capability_provider(self, capability_id: str) -> tuple[str, str] | None:
        """返回能力的 ``(plugin_id, version)``；未注册时返回 None。"""
        entry = self._capabilities.get(capability_id)
        if entry is None:
            return None
        plugin_id, capability = entry
        return plugin_id, capability.capability_version

    def negotiate_capabilities(
        self,
        required: Iterable[CapabilityRequirement | str],
        community: Iterable[CapabilitySpec] = COMMUNITY_CAPABILITIES,
    ) -> tuple[CapabilityResolution, ...]:
        """按“插件优先、社区兜底”协商必需能力。"""
        return negotiate_requirements(required, self, community)

    def resolve_port(self, port_name: str) -> Any | None:
        """按名字查找端口提供者并实例化。找不到返回 None。"""
        try:
            normalized = coerce_port_name(port_name).value
        except ValueError:
            # 未登记端口名视同未提供，避免调用方依赖非冻结扩展点
            return None
        deprecation = find_deprecation("port", normalized)
        if deprecation is not None:
            _warn_deprecation(deprecation)
        entry = self._ports.get(normalized)
        if entry is None:
            return None
        _plugin_id, provider = entry
        missing = set(provider.permissions) - self._granted_permissions
        if missing:
            raise PluginPermissionError(
                f"端口 {normalized} 缺少宿主授权: {', '.join(sorted(missing))}"
            )
        return provider.factory()

    @staticmethod
    def _warn_deprecations(
        capabilities: Collection[str], ports: Collection[str]
    ) -> None:
        """注册时对已弃用的能力与端口发出统一告警。"""
        for capability_id in capabilities:
            deprecation = find_deprecation("capability", capability_id)
            if deprecation is not None:
                _warn_deprecation(deprecation)
        for port_name in ports:
            deprecation = find_deprecation("port", port_name)
            if deprecation is not None:
                _warn_deprecation(deprecation)

    def has_enhancers(self, phase: FilmPlanPhase) -> bool:
        """判断指定阶段是否存在已激活增强钩子。"""
        return any(
            enhancer.phase == phase
            for registration in self._registrations.values()
            for enhancer in registration.enhancers
        )

    @staticmethod
    def _validate_plugin_shape(plugin: Plugin) -> None:
        if not isinstance(getattr(plugin, "manifest", None), PluginManifest):
            raise PluginConfigurationError("插件必须提供 PluginManifest")
        if not callable(getattr(plugin, "capabilities", None)):
            raise PluginConfigurationError("插件必须提供 capabilities()")
        if not callable(getattr(plugin, "enhancers", None)):
            raise PluginConfigurationError("插件必须提供 enhancers()")

    def _enabled(self, plugin_id: str) -> bool:
        config = self._configuration.get(plugin_id) or {}
        return bool(config.get("enabled", True))

    def _configure(
        self, plugin: Plugin, manifest: PluginManifest, plugin_id: str
    ) -> None:
        """在收集能力与端口前注入合并后的宿主配置。"""
        configure = getattr(plugin, "configure", None)
        if not callable(configure):
            return
        configure(MappingProxyType(self._merged_configuration(manifest, plugin_id)))

    def _configure_services(self, plugin: Plugin) -> None:
        """把宿主运行时服务转发给插件，先于能力与端口构造。"""
        hook = getattr(plugin, "configure_services", None)
        if callable(hook):
            hook(self._services)

    def _merged_configuration(
        self, manifest: PluginManifest, plugin_id: str
    ) -> dict[str, Any]:
        """合并清单默认配置与宿主配置，宿主配置优先。"""
        defaults = copy.deepcopy(dict(manifest.configuration))
        overrides = copy.deepcopy(dict(self._configuration.get(plugin_id, {})))
        return {**defaults, **overrides}

    def _context(
        self,
        plugin_id: str,
        required: Collection[str],
        *,
        task_id: str | None,
        script_id: str | None,
        phase: FilmPlanPhase | None = None,
    ) -> PluginContext:
        missing = set(required) - self._granted_permissions
        if missing:
            raise PluginPermissionError(
                f"插件 {plugin_id} 缺少权限: {', '.join(sorted(missing))}"
            )
        registration = self._registrations[plugin_id]
        config = self._merged_configuration(registration.plugin.manifest, plugin_id)
        return PluginContext(
            plugin_id=plugin_id,
            config=MappingProxyType(config),
            permissions=frozenset(required),
            task_id=task_id,
            script_id=script_id,
            phase=phase,
        )

    @staticmethod
    def _declared_capabilities(
        manifest: PluginManifest, plugin_id: str
    ) -> dict[str, PluginCapabilityDeclaration]:
        declared: dict[str, PluginCapabilityDeclaration] = {}
        for item in manifest.plugin.capabilities:
            if item.capability_id in declared:
                raise PluginConfigurationError(
                    f"插件 {plugin_id} 重复声明能力 {item.capability_id}"
                )
            if item.plugin_id is not None and item.plugin_id != plugin_id:
                raise PluginConfigurationError(
                    f"能力 {item.capability_id} 的 plugin_id 与清单不一致"
                )
            declared[item.capability_id] = item
        return declared

    @staticmethod
    def _runtime_capabilities(
        plugin: Plugin,
        manifest: PluginManifest,
        declared: Mapping[str, PluginCapabilityDeclaration],
    ) -> dict[str, Capability]:
        capabilities: dict[str, Capability] = {}
        declared_permissions = set(manifest.permissions)
        for capability in plugin.capabilities():
            if not isinstance(capability, Capability):
                raise PluginConfigurationError("capabilities() 必须返回 Capability")
            if not callable(capability.handler):
                raise PluginConfigurationError("能力 handler 必须可调用")
            if (
                not isinstance(capability.capability_version, str)
                or not 1 <= len(capability.capability_version) <= 64
            ):
                raise PluginConfigurationError("能力版本长度必须为 1–64")
            declaration = declared.get(capability.capability_id)
            if declaration is None:
                raise PluginConfigurationError(
                    f"能力未在清单声明: {capability.capability_id}"
                )
            if (
                declaration.version is not None
                and declaration.version != capability.capability_version
            ):
                raise PluginConfigurationError(
                    f"能力版本与清单不一致: {capability.capability_id}"
                )
            if capability.capability_id in capabilities:
                raise PluginConfigurationError(
                    f"插件重复提供能力: {capability.capability_id}"
                )
            undeclared = set(capability.permissions) - declared_permissions
            if undeclared:
                raise PluginConfigurationError(
                    f"能力权限未在清单声明: {', '.join(sorted(undeclared))}"
                )
            capabilities[capability.capability_id] = capability
        return capabilities

    @staticmethod
    def _runtime_enhancers(
        plugin: Plugin, manifest: PluginManifest
    ) -> tuple[FilmPlanEnhancer, ...]:
        enhancers = tuple(plugin.enhancers())
        declared_permissions = set(manifest.permissions)
        for enhancer in enhancers:
            if not isinstance(enhancer, FilmPlanEnhancer):
                raise PluginConfigurationError("enhancers() 必须返回 FilmPlanEnhancer")
            if enhancer.phase not in ("before", "after"):
                raise PluginConfigurationError("增强阶段必须是 before 或 after")
            if not callable(enhancer.handler):
                raise PluginConfigurationError("增强 handler 必须可调用")
            undeclared = set(enhancer.permissions) - declared_permissions
            if undeclared:
                raise PluginConfigurationError(
                    f"增强权限未在清单声明: {', '.join(sorted(undeclared))}"
                )
        return enhancers

    @staticmethod
    def _runtime_ports(
        plugin: Plugin, manifest: PluginManifest
    ) -> dict[str, PortProvider]:
        """收集插件提供的端口，默认不强制实现。"""
        ports: dict[str, PortProvider] = {}
        raw = getattr(plugin, "ports", None)
        if not callable(raw):
            return ports
        items = tuple(raw())
        for item in items:
            if not isinstance(item, PortProvider):
                raise PluginConfigurationError("ports() 必须返回 PortProvider")
            if not isinstance(item.port_name, str) or not item.port_name:
                raise PluginConfigurationError(
                    "PortProvider.port_name 必须为非空字符串"
                )
            if not is_known_port(item.port_name):
                raise PluginConfigurationError(
                    f"未知端口: {item.port_name}；只允许使用冻结端口清单"
                )
            spec = PORT_SPECS[coerce_port_name(item.port_name)]
            if not is_spi_compatible(item.version, spec.version):
                raise PluginCompatibilityError(
                    f"端口 {item.port_name} 版本 {item.version} "
                    f"与宿主 {spec.version} 不兼容"
                )
            if not callable(item.factory):
                raise PluginConfigurationError("PortProvider.factory 必须可调用")
            unknown = set(item.permissions) - _VALID_PERMISSIONS
            if unknown:
                raise PluginConfigurationError(
                    f"端口 {item.port_name} 使用未知权限: {', '.join(sorted(unknown))}"
                )
            undeclared = set(item.permissions) - set(manifest.permissions)
            if undeclared:
                raise PluginConfigurationError(
                    f"端口权限未在清单声明: {', '.join(sorted(undeclared))}"
                )
            if item.port_name in ports:
                raise PluginConfigurationError(f"插件重复提供端口: {item.port_name}")
            ports[item.port_name] = item
        return ports

    @staticmethod
    def _validate_candidate(
        candidate: FilmPlan,
        current: FilmPlan,
        expected_revision: int,
        plugin_id: str,
    ) -> FilmPlan:
        if not isinstance(candidate, FilmPlan):
            raise PluginConfigurationError("增强钩子必须返回 FilmPlan 或 None")
        if candidate.plan_id != current.plan_id:
            raise PluginConfigurationError("插件不得修改 plan_id")
        if candidate.script.script_id != current.script.script_id:
            raise PluginConfigurationError("插件不得修改 script.script_id")
        if candidate.revision != expected_revision:
            raise PluginConfigurationError("插件不得直接修改 FilmPlan revision")
        if candidate.extensions.get(PLUGIN_NAMESPACE) != current.extensions.get(
            PLUGIN_NAMESPACE
        ):
            raise PluginConfigurationError("插件不得修改宿主插件审计命名空间")
        try:
            require_valid_film_plan(candidate)
        except ValueError as exc:
            raise PluginConfigurationError(
                f"插件 {plugin_id} 返回无效 FilmPlan: {exc}"
            ) from exc
        return candidate


def discover_plugins(group: str = "penshot.plugins") -> list[Plugin]:
    """发现 Entry Point 指向的插件，不自动注册或授权。

    单个插件加载或校验失败时只记录告警并跳过，避免第三方故障阻断宿主启动。
    """
    discovered: list[Plugin] = []
    for entry_point in entry_points(group=group):
        try:
            loaded = entry_point.load()
            plugin = (
                loaded()
                if inspect.isclass(loaded) or not hasattr(loaded, "manifest")
                else loaded
            )
            PluginRegistry._validate_plugin_shape(plugin)
        except Exception as exc:
            warning(f"跳过无法加载的插件 {entry_point.name}: {exc}")
            continue
        discovered.append(plugin)
    return discovered
