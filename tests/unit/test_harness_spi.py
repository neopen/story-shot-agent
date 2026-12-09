"""Harness 公共扩展点测试。"""

from __future__ import annotations

from typing import Any

from penshot.config.shot_config import ShotConfig
from penshot.engine.community.workflow.workflow_checkpointer import (
    CommunityCheckpointStore,
)
from penshot.engine.community.workflow.workflow_pipeline import MultiAgentPipeline
from penshot.engine.ports.harness import (
    CheckpointPort,
    CheckpointStorePort,
    NoOpObservabilityExporter,
    ObservabilityExporterPort,
)
from penshot.plugins import (
    Plugin,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PortProvider,
)


class _RecordingLogger:
    """只记录调用、不落盘的日志替身。"""

    def log_node_enter(self, node_name: str) -> None:
        pass

    def log_node_exit(
        self, node_name: str, success: bool = True, error: str | None = None
    ) -> None:
        pass

    def log_performance(self, node_name: str, duration: float) -> None:
        pass


class _RecordingExporter:
    """记录导出事件的可观测性实现。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event: Any) -> None:
        self.events.append(dict(event))


class _FakeCheckpoint:
    """满足 CheckpointPort 的最小检查点。"""

    def get_saver(self) -> Any:
        return None

    def get_config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": "thread"}}

    def cleanup_old_checkpoints(self, keep_count: int = 10) -> None:
        return None


class _FakeCheckpointStore:
    """记录创建与释放的检查点存储。"""

    def __init__(self) -> None:
        self.created: list[tuple[str, str]] = []
        self.released: list[tuple[str, str]] = []

    def create(self, script_id: str, task_id: str, config: Any) -> _FakeCheckpoint:
        self.created.append((script_id, task_id))
        return _FakeCheckpoint()

    def release(self, script_id: str, task_id: str) -> None:
        self.released.append((script_id, task_id))


class _HarnessPlugin(Plugin):
    """提供 Harness 端口的测试插件。"""

    def __init__(self, ports: tuple[PortProvider, ...]) -> None:
        self.manifest = PluginManifest(
            manifest_version="1.0",
            plugin=PluginMetadata(
                plugin_id="harness.test",
                plugin_version="1.0.0",
                edition="professional",
                capabilities=[],
            ),
            entrypoint="harness.test:Plugin",
        )
        self._ports = ports

    def ports(self) -> tuple[PortProvider, ...]:
        return self._ports


def _pipeline(registry: PluginRegistry | None = None) -> MultiAgentPipeline:
    """绕过完整工作流构造，只装配端口解析所需字段。"""
    pipeline = object.__new__(MultiAgentPipeline)
    pipeline.script_id = "S1"
    pipeline.task_id = "T1"
    pipeline.plugin_registry = registry
    return pipeline


def test_default_harness_ports() -> None:
    """未配置插件时使用社区默认检查点存储与空导出器。"""
    pipeline = _pipeline()

    store = pipeline._resolve_checkpoint_store(None)
    exporter = pipeline._resolve_observability_exporter(None)

    assert isinstance(store, CommunityCheckpointStore)
    assert isinstance(store, CheckpointStorePort)
    assert isinstance(exporter, NoOpObservabilityExporter)
    assert isinstance(exporter, ObservabilityExporterPort)


def test_explicit_harness_ports_win() -> None:
    """显式传入的 Harness 端口优先于插件与默认实现。"""
    pipeline = _pipeline()
    store = _FakeCheckpointStore()
    exporter = _RecordingExporter()

    assert pipeline._resolve_checkpoint_store(store) is store
    assert pipeline._resolve_observability_exporter(exporter) is exporter


def test_plugin_harness_ports_are_resolved() -> None:
    """插件注册的 Harness 端口可被工作流解析。"""
    store = _FakeCheckpointStore()
    exporter = _RecordingExporter()
    registry = PluginRegistry().register(
        _HarnessPlugin(
            (
                PortProvider("checkpoint_store", lambda: store),
                PortProvider("observability_exporter", lambda: exporter),
            )
        )
    )
    pipeline = _pipeline(registry)

    assert pipeline._resolve_checkpoint_store(None) is store
    assert pipeline._resolve_observability_exporter(None) is exporter


def test_node_events_are_exported() -> None:
    """节点进入/退出事件携带任务上下文与耗时。"""
    exporter = _RecordingExporter()
    pipeline = _pipeline()
    pipeline._observability_exporter = exporter
    pipeline.workflow_logger = _RecordingLogger()
    wrapped = pipeline._wrap_node("parse_script", lambda state: state)
    state = object()

    assert wrapped(state) is state
    assert [event["event"] for event in exporter.events] == [
        "node_enter",
        "node_exit",
    ]
    assert exporter.events[0]["node"] == "parse_script"
    assert exporter.events[0]["task_id"] == "T1"
    assert exporter.events[1]["success"] is True
    assert exporter.events[1]["duration_ms"] >= 0


def test_exporter_failure_does_not_break_planning() -> None:
    """导出器异常必须被吞掉，不能影响工作流。"""

    class _BrokenExporter:
        def emit(self, event: Any) -> None:
            raise RuntimeError("export failed")

    pipeline = _pipeline()
    pipeline._observability_exporter = _BrokenExporter()

    pipeline._emit_observability({"event": "metric"})


def test_community_store_delegates_to_checkpoint_factory(monkeypatch) -> None:
    """社区默认存储只做委托，不复制检查点实现。"""
    created: list[tuple[str, str]] = []
    released: list[tuple[str, str]] = []

    monkeypatch.setattr(
        "penshot.engine.community.workflow.workflow_checkpointer.create_checkpointer",
        lambda script_id, task_id, config: (
            created.append((script_id, task_id)) or _FakeCheckpoint()
        ),
    )
    monkeypatch.setattr(
        "penshot.engine.community.workflow.workflow_checkpointer.release_checkpointer",
        lambda script_id, task_id: released.append((script_id, task_id)),
    )

    store = CommunityCheckpointStore()
    checkpoint = store.create("S1", "T1", ShotConfig(enable_llm=False))
    store.release("S1", "T1")

    assert isinstance(checkpoint, CheckpointPort)
    assert created == [("S1", "T1")]
    assert released == [("S1", "T1")]
