"""异步任务路径的能力协商测试。"""

from __future__ import annotations

from typing import Any

import pytest

from penshot.adapters.neotask.factory import TaskFactory
from penshot.config.shot_config import ShotConfig
from penshot.core.domain.shot_language import ShotLanguage
from penshot.engine.ports.capabilities import (
    CapabilityNegotiationError,
    CapabilityRequirement,
)
from penshot.plugins import (
    Capability,
    Plugin,
    PluginCapabilityDeclaration,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
)
from penshot.utils.obj_utils import dict_to_obj, obj_to_dict


class _FakeProcessor:
    """只记录提交参数的任务处理器。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def submit(self, **kwargs: Any) -> tuple[str, str]:
        self.calls.append(kwargs)
        return "SN1", "TSK1"


def _factory(registry: PluginRegistry | None = None) -> TaskFactory:
    """绕过任务池启动，只装配提交所需字段。"""
    factory = object.__new__(TaskFactory)
    factory.default_config = ShotConfig(enable_llm=False)
    factory.default_language = ShotLanguage.ZH
    factory.plugin_registry = registry
    factory.processor = _FakeProcessor()
    factory._workflow_factory = None
    factory._human_decision = None
    return factory


class _CapabilityPlugin(Plugin):
    """提供单项能力的测试插件。"""

    def __init__(self, capability_id: str, version: str) -> None:
        self.manifest = PluginManifest(
            manifest_version="1.0",
            plugin=PluginMetadata(
                plugin_id="pro.task",
                plugin_version="1.0.0",
                edition="professional",
                capabilities=[
                    PluginCapabilityDeclaration(
                        capability_id=capability_id,
                        version=version,
                    )
                ],
            ),
            entrypoint="pro.task:Plugin",
        )
        self._capability = Capability(
            capability_id, version, lambda request, context: None
        )

    def capabilities(self) -> tuple[Capability, ...]:
        return (self._capability,)


def test_submit_persists_community_requirement() -> None:
    """提交时把能力要求写入任务配置副本，不污染默认配置。"""
    factory = _factory()

    factory.submit("剧本", required_capabilities=["script.parse.basic"])

    submitted = factory.processor.calls[0]["config"]
    assert submitted.required_capabilities == ["script.parse.basic"]
    assert submitted is not factory.default_config
    assert factory.default_config.required_capabilities == []


def test_submit_persists_versioned_requirement() -> None:
    """带版本的要求以 id@version 形式持久化。"""
    factory = _factory()

    factory.submit(
        "剧本",
        required_capabilities=[CapabilityRequirement("script.parse.basic", "1.0")],
    )

    assert factory.processor.calls[0]["config"].required_capabilities == [
        "script.parse.basic@1.0"
    ]


def test_submit_rejects_missing_capability_before_queue() -> None:
    """缺失能力必须在进入任务队列前失败。"""
    factory = _factory()

    with pytest.raises(CapabilityNegotiationError):
        factory.submit("剧本", required_capabilities=["missing.capability"])

    assert factory.processor.calls == []


def test_submit_validates_requirements_from_config() -> None:
    """直接通过配置声明的要求同样在提交时校验。"""
    factory = _factory()
    config = ShotConfig(enable_llm=False, required_capabilities=["missing.capability"])

    with pytest.raises(CapabilityNegotiationError):
        factory.submit("剧本", config=config)

    assert factory.processor.calls == []


def test_submit_accepts_plugin_capability() -> None:
    """异步任务可以使用插件注册的能力。"""
    registry = PluginRegistry().register(
        _CapabilityPlugin("prompt.optimize.basic", "2.0")
    )
    factory = _factory(registry)

    factory.submit("剧本", required_capabilities=["prompt.optimize.basic@2.0"])

    assert factory.processor.calls[0]["config"].required_capabilities == [
        "prompt.optimize.basic@2.0"
    ]


def test_create_workflow_revalidates_on_recovery() -> None:
    """恢复重建工作流时重新协商，避免能力缺失后静默执行。"""
    factory = _factory()
    config = ShotConfig(enable_llm=False, required_capabilities=["missing.capability"])

    with pytest.raises(CapabilityNegotiationError):
        factory._create_workflow("S1", "T1", config)


def test_task_config_round_trip_preserves_requirements() -> None:
    """任务配置序列化与恢复后仍保留能力要求。"""
    config = ShotConfig(
        enable_llm=False,
        required_capabilities=["script.parse.basic@1.0"],
    )

    restored = dict_to_obj(obj_to_dict(config), ShotConfig)

    assert restored.required_capabilities == ["script.parse.basic@1.0"]
