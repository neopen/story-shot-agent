"""PenShot 公共插件 SPI 的数据契约。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field

from penshot.core.contracts import FilmPlan
from penshot.engine.ports.registry import SPI_VERSION

PLUGIN_API_VERSION = "1.0"
PLUGIN_NAMESPACE = "penshot.plugins"

PluginPermission: TypeAlias = Literal[
    "model.invoke",
    "tool.execute",
    "filesystem.read",
    "filesystem.write",
    "network.connect",
    "storage.read",
    "storage.write",
    "memory.read",
    "memory.write",
    "event.subscribe",
    "workflow.extend",
    "secret.read",
]
FilmPlanPhase: TypeAlias = Literal["before", "after"]


class PluginManifestModel(BaseModel):
    """与共享插件 Schema 对齐的严格模型基类。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class PluginCapabilityDeclaration(PluginManifestModel):
    """插件清单中的能力声明。"""

    capability_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)+$")
    plugin_id: str | None = Field(default=None, max_length=128)
    version: str | None = Field(default=None, max_length=64)


class PluginMetadata(PluginManifestModel):
    """插件身份、版本与能力声明。"""

    plugin_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,127}$")
    plugin_version: str = Field(
        pattern=r"^[0-9]+\.[0-9]+\.[0-9]+([-+][0-9A-Za-z.-]+)?$"
    )
    edition: Literal["community", "professional", "third-party"]
    name: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=2048)
    capabilities: list[PluginCapabilityDeclaration]


class PluginCompatibility(PluginManifestModel):
    """插件 API 与宿主版本兼容声明。"""

    api_version: str | None = Field(default=None, max_length=32)
    penshot_version: str | None = Field(default=None, max_length=64)
    python_version: str | None = Field(default=None, max_length=64)


class PluginManifest(PluginManifestModel):
    """插件分发物清单。"""

    manifest_version: str = Field(min_length=1, max_length=16)
    plugin: PluginMetadata
    entrypoint: str = Field(min_length=1, max_length=256)
    compatibility: PluginCompatibility | None = None
    permissions: list[PluginPermission] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    configuration: dict[str, Any] = Field(default_factory=dict)
    license: str | None = Field(default=None, max_length=128)


@dataclass(frozen=True)
class CapabilityRequest:
    """一次能力调用请求。"""

    capability_id: str
    capability_version: str
    payload: Mapping[str, Any]
    task_id: str | None = None
    script_id: str | None = None


@dataclass(frozen=True)
class PluginContext:
    """插件调用上下文，不包含工作流、任务管理器或检查点器。"""

    plugin_id: str
    config: Mapping[str, Any]
    permissions: frozenset[str]
    task_id: str | None = None
    script_id: str | None = None
    phase: FilmPlanPhase | None = None


CapabilityHandler: TypeAlias = Callable[
    [CapabilityRequest, PluginContext],
    Any | Awaitable[Any],
]
FilmPlanEnhancerHandler: TypeAlias = Callable[
    [FilmPlan, PluginContext],
    FilmPlan | None | Awaitable[FilmPlan | None],
]


@dataclass(frozen=True)
class PluginServices:
    """宿主向插件注入的运行时服务，不进入清单或序列化配置。

    社区只约定通用服务字段；插件私有服务通过 ``extras`` 传递，
    避免公共 SPI 绑定具体专业版概念。服务实例由宿主显式提供，
    注册表不会深拷贝。
    """

    llm: Any | None = None
    knowledge: Any | None = None
    memory: Any | None = None
    model_adapter: Any | None = None
    extras: Mapping[str, Any] = field(default_factory=dict)

    def get(self, name: str, default: Any = None) -> Any:
        """读取插件自定义服务。"""
        return self.extras.get(name, default)


@dataclass(frozen=True)
class Capability:
    """可注册的稳定能力提供者。"""

    capability_id: str
    capability_version: str
    handler: CapabilityHandler
    permissions: frozenset[str] = frozenset()
    display_name: str | None = None
    description: str | None = None
    category: str | None = None
    attributes: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class FilmPlanEnhancer:
    """受控的 FilmPlan 前后增强钩子。"""

    phase: FilmPlanPhase
    handler: FilmPlanEnhancerHandler
    permissions: frozenset[str] = frozenset({"workflow.extend"})


PluginName: TypeAlias = Literal["knowledge"]


class PortProvider:
    """一个端口提供者记录。

    Plugin 可选地通过 ``ports()`` 返回 ``PortProvider`` 元组，
    每个 ``PortProvider`` 声明端口名、实现版本、所需宿主权限和工厂函数。
    注册期校验版本与权限声明，装配期校验宿主授权后调用工厂。
    """

    __slots__ = ("factory", "permissions", "port_name", "version")

    def __init__(
        self,
        port_name: str,
        factory: Callable[[], Any],
        version: str = SPI_VERSION,
        permissions: Collection[str] = (),
    ) -> None:
        self.port_name = port_name
        self.factory = factory
        self.version = version
        self.permissions = frozenset(permissions)


class Plugin:
    """插件作者可继承的公共基类。"""

    manifest: PluginManifest

    def configure(self, config: Mapping[str, Any]) -> None:
        """在注册期接收合并后的宿主配置。

        注册表会在调用 ``capabilities()``、``enhancers()`` 与 ``ports()``
        之前，先合并清单默认配置和宿主配置并调用本方法。默认实现忽略配置；
        需要按宿主配置决定端口实现的插件可覆盖此方法。
        """
        del config

    def configure_services(self, services: PluginServices) -> None:
        """在注册期接收宿主运行时服务。

        注册表在 ``configure()`` 之后、``capabilities()``/``ports()`` 之前
        调用本方法。服务实例不进入清单配置，也不会被深拷贝；默认实现忽略。
        插件应按“显式构造参数 > 宿主服务”的优先级合并。
        """
        del services

    def startup(self) -> None:
        """插件激活成功后调用，用于建立连接或加载资源。"""

    def shutdown(self) -> None:
        """插件注销或注册表关闭时调用，用于释放资源。"""

    def capabilities(self) -> tuple[Capability, ...]:
        """返回插件提供的能力。"""
        return ()

    def enhancers(self) -> tuple[FilmPlanEnhancer, ...]:
        """返回受控 FilmPlan 增强钩子。"""
        return ()

    def ports(self) -> tuple[PortProvider, ...]:
        """返回宿主可注入的端口实现，默认不提供任何端口。"""
        return ()


class PluginError(RuntimeError):
    """插件 SPI 的基础异常。"""


class PluginConfigurationError(PluginError):
    """插件清单、能力声明或配置无效。"""


class PluginCompatibilityError(PluginConfigurationError):
    """插件 API 版本与宿主不兼容。"""


class PluginLifecycleError(PluginError):
    """插件启动或生命周期切换失败。"""


class PluginPermissionError(PluginError):
    """插件调用所需权限未获宿主授权。"""


class CapabilityNotFoundError(PluginError):
    """请求的能力没有可用提供者。"""
