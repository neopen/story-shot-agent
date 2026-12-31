"""能力声明与协商。

Community 以 ``CapabilitySpec`` 声明基础能力，插件通过清单声明增强能力。
协商优先级固定为：插件提供 > 社区基础实现；显式版本要求按精确版本匹配。

命名空间约定（见共享契约 ``capability-registry-spec.md``）：

- 平台调度可见的业务能力使用 ``<业务资源域>.<能力动作>``（如 ``script.analysis``）；
- 社区内部阶段能力使用内部分类域（``analyzer`` / ``converter`` / ``prompt`` /
  ``evaluator`` 等），不直接对外宣告或参与平台调度。

业务能力目录定义在 ``penshot.core.contracts.penshot``，避免与共享契约漂移。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from penshot.core.contracts.penshot import (
    COMMUNITY_BUSINESS_CAPABILITIES,
    PROFESSIONAL_BUSINESS_CAPABILITIES,
)
from penshot.engine.ports.stage import StageName


@dataclass(frozen=True)
class CapabilitySpec:
    """社区基础能力的稳定声明。"""

    capability_id: str
    version: str
    description: str
    stage: StageName | None = None


# 内部分类域的阶段能力，仅用于社区工作流与插件协商。
COMMUNITY_CAPABILITIES: tuple[CapabilitySpec, ...] = (
    CapabilitySpec(
        "analyzer.script", "1.0.0", "剧本解析基础能力", StageName.SCRIPT_PARSER
    ),
    CapabilitySpec(
        "analyzer.shot", "1.0.0", "分镜规划基础能力", StageName.SHOT_SEGMENTER
    ),
    CapabilitySpec(
        "converter.fragment",
        "1.0.0",
        "视频片段分割基础能力",
        StageName.VIDEO_SPLITTER,
    ),
    CapabilitySpec(
        "prompt.generate",
        "1.0.0",
        "提示词转换基础能力",
        StageName.PROMPT_CONVERTER,
    ),
    CapabilitySpec(
        "evaluator.quality", "1.0.0", "规则质量审查基础能力", StageName.QUALITY_AUDITOR
    ),
    CapabilitySpec(
        "evaluator.continuity",
        "1.0.0",
        "连续性与一致性检查基础能力",
        StageName.CONTINUITY_CHECKER,
    ),
)

COMMUNITY_CAPABILITY_IDS: frozenset[str] = frozenset(
    spec.capability_id for spec in COMMUNITY_CAPABILITIES
)


def _business_capability_specs(
    catalog: Iterable[dict[str, str]],
) -> tuple[CapabilitySpec, ...]:
    """把共享契约业务能力目录转换为能力声明对象。"""
    return tuple(
        CapabilitySpec(
            capability_id=item["capability_type"],
            version=item["capability_version"],
            description=item.get("display_name", item["capability_type"]),
        )
        for item in catalog
    )


# 对外宣告与平台调度使用的业务能力（无内部阶段绑定）。
COMMUNITY_BUSINESS_CAPABILITY_SPECS: tuple[CapabilitySpec, ...] = (
    _business_capability_specs(COMMUNITY_BUSINESS_CAPABILITIES)
)
PROFESSIONAL_BUSINESS_CAPABILITY_SPECS: tuple[CapabilitySpec, ...] = (
    _business_capability_specs(PROFESSIONAL_BUSINESS_CAPABILITIES)
)


@dataclass(frozen=True)
class CapabilityRequirement:
    """调用方要求的一项能力；``version`` 为空表示任意版本。"""

    capability_id: str
    version: str | None = None

    def label(self) -> str:
        """返回用于错误信息的可读标签。"""
        return (
            self.capability_id
            if self.version is None
            else f"{self.capability_id}@{self.version}"
        )


CapabilitySource = Literal["community", "plugin"]


@dataclass(frozen=True)
class CapabilityResolution:
    """一次协商结果。"""

    capability_id: str
    version: str
    source: CapabilitySource
    provider: str


class CapabilityNegotiationError(ValueError):
    """必需能力缺失或版本不匹配。"""

    def __init__(
        self,
        missing: Iterable[str] = (),
        incompatible: Iterable[str] = (),
    ) -> None:
        self.missing = tuple(missing)
        self.incompatible = tuple(incompatible)
        parts: list[str] = []
        if self.missing:
            parts.append("缺少能力: " + ", ".join(self.missing))
        if self.incompatible:
            parts.append("能力版本不匹配: " + ", ".join(self.incompatible))
        super().__init__("；".join(parts) or "能力协商失败")


@runtime_checkable
class CapabilityResolver(Protocol):
    """插件能力查询协议，由 ``PluginRegistry`` 实现。"""

    def capability_provider(self, capability_id: str) -> tuple[str, str] | None:
        """返回 ``(plugin_id, version)``；未提供时返回 None。"""
        ...


def coerce_requirement(item: CapabilityRequirement | str) -> CapabilityRequirement:
    """把字符串能力 ID 规范化为要求对象。"""
    return (
        item if isinstance(item, CapabilityRequirement) else CapabilityRequirement(item)
    )


def normalize_requirement_label(item: CapabilityRequirement | str) -> str:
    """把要求规范化为可持久化标签：``id`` 或 ``id@version``。"""
    if isinstance(item, CapabilityRequirement):
        return item.label()
    return item.strip()


def requirement_labels(
    required: Iterable[CapabilityRequirement | str],
) -> tuple[str, ...]:
    """批量规范化能力要求标签，供任务配置持久化。"""
    return tuple(normalize_requirement_label(item) for item in required)


def parse_requirement_label(label: str) -> CapabilityRequirement:
    """解析 ``id`` 或 ``id@version`` 标签。"""
    text = label.strip()
    if not text:
        raise ValueError("能力要求不能为空")
    if "@" in text:
        capability_id, version = text.rsplit("@", 1)
        if not capability_id or not version:
            raise ValueError(f"非法能力要求: {label}")
        return CapabilityRequirement(capability_id, version)
    return CapabilityRequirement(text)


def parse_requirements(labels: Iterable[str]) -> tuple[CapabilityRequirement, ...]:
    """批量解析持久化的能力要求标签。"""
    return tuple(parse_requirement_label(label) for label in labels)


def negotiate_capabilities(
    required: Iterable[CapabilityRequirement | str],
    resolver: CapabilityResolver | None = None,
    community: Iterable[CapabilitySpec] = COMMUNITY_CAPABILITIES,
) -> tuple[CapabilityResolution, ...]:
    """按“插件 > 社区基础实现”协商必需能力。

    Raises:
        CapabilityNegotiationError: 存在缺失能力或指定版本无法满足。
    """
    community_map = {spec.capability_id: spec for spec in community}
    resolutions: list[CapabilityResolution] = []
    missing: list[str] = []
    incompatible: list[str] = []
    seen: set[str] = set()

    for raw in required:
        requirement = coerce_requirement(raw)
        if requirement.capability_id in seen:
            continue
        seen.add(requirement.capability_id)

        plugin = (
            resolver.capability_provider(requirement.capability_id)
            if resolver is not None
            else None
        )
        if plugin is not None:
            plugin_id, plugin_version = plugin
            if requirement.version is None or requirement.version == plugin_version:
                resolutions.append(
                    CapabilityResolution(
                        requirement.capability_id,
                        plugin_version,
                        "plugin",
                        plugin_id,
                    )
                )
                continue

        spec = community_map.get(requirement.capability_id)
        if spec is None:
            if plugin is None:
                missing.append(requirement.label())
            else:
                incompatible.append(f"{requirement.label()} (插件可用: {plugin[1]})")
            continue
        if requirement.version is not None and requirement.version != spec.version:
            incompatible.append(f"{requirement.label()} (社区可用: {spec.version})")
            continue

        resolutions.append(
            CapabilityResolution(
                requirement.capability_id,
                spec.version,
                "community",
                "community",
            )
        )

    if missing or incompatible:
        raise CapabilityNegotiationError(missing, incompatible)
    return tuple(resolutions)


__all__ = [
    "COMMUNITY_BUSINESS_CAPABILITY_SPECS",
    "COMMUNITY_CAPABILITIES",
    "COMMUNITY_CAPABILITY_IDS",
    "PROFESSIONAL_BUSINESS_CAPABILITY_SPECS",
    "CapabilityNegotiationError",
    "CapabilityRequirement",
    "CapabilityResolution",
    "CapabilityResolver",
    "CapabilitySource",
    "CapabilitySpec",
    "coerce_requirement",
    "negotiate_capabilities",
    "normalize_requirement_label",
    "parse_requirement_label",
    "parse_requirements",
    "requirement_labels",
]
