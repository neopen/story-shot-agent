"""MemoryPort 装配与同步流水线连续性锚点存取测试。"""

from __future__ import annotations

from typing import Any

from penshot.config.shot_config import ShotConfig
from penshot.core.domain.planning import SceneRange
from penshot.engine.community.engine import CommunityEngine
from penshot.engine.community.pipeline import NativeCommunityPipeline
from penshot.engine.community.runtime import CommunityRuntime
from penshot.engine.ports.memory import NoOpMemory

SCRIPT = """INT. 咖啡馆 - 日
林夏坐在窗边读书，阳光落在书页上。
林夏：这本书真有意思。

EXT. 街道 - 日
林夏走出咖啡馆，风把书页吹得翻动。
林夏：风太大了。

EXT. 公园 - 黄昏
一个老人坐在长椅上喂鸽子。
老人：今天的鸽子真多。
"""


class FakeMemory:
    """记录写入、支持预置读取的 MemoryPort 替身。"""

    is_noop = False

    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self.values: dict[str, Any] = dict(initial or {})
        self.added: list[str] = []
        self.script_id: str | None = None

    def set_script(self, script_id: str) -> None:
        self.script_id = script_id

    def add(
        self,
        input_text: str,
        output_text: Any,
        level: str = "short_term",
        metadata: dict[str, Any] | None = None,
        script_id: str | None = None,
    ) -> None:
        self.values[input_text] = output_text
        self.added.append(input_text)

    def get(
        self,
        key: str,
        level: str = "short_term",
        default: Any = None,
        script_id: str | None = None,
    ) -> Any:
        return self.values.get(key, default)

    def get_list(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> list[Any]:
        value = self.values.get(key)
        return value if isinstance(value, list) else []

    def exists(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> bool:
        return key in self.values

    def count(
        self, key: str, level: str = "short_term", script_id: str | None = None
    ) -> int:
        return len(self.get_list(key, level, script_id))

    def search(
        self,
        query: str,
        k: int = 3,
        level: str = "long_term",
        script_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return []

    def get_stats(self, script_id: str | None = None) -> dict[str, Any]:
        return {}

    def clear_script(self, script_id: str | None = None) -> None:
        self.values.clear()


def _pipeline(memory_port: Any) -> NativeCommunityPipeline:
    """构造不依赖 LLM 的流水线实例，便于验证记忆端口行为。"""
    return NativeCommunityPipeline(
        "SN_PORT",
        engine=CommunityEngine(config=ShotConfig(enable_llm=False)),
        memory_port=memory_port,
    )


def test_noop_memory_is_default():
    pipeline = _pipeline(None)
    assert isinstance(pipeline.memory, NoOpMemory)
    assert pipeline.memory.is_noop is True
    assert pipeline._recall_continuity_context(None) is None
    assert CommunityRuntime().memory.is_noop is True


def test_explicit_memory_port_wins():
    fake = FakeMemory()
    runtime = CommunityRuntime(memory_port=fake)
    assert runtime.memory is fake


def test_explicit_context_takes_precedence():
    fake = FakeMemory(initial={"continuity:context": {"total_scenes": 1}})
    pipeline = _pipeline(fake)

    explicit = {"total_scenes": 9}
    assert pipeline._recall_continuity_context(explicit) == explicit
    assert pipeline._recall_continuity_context(None) == {"total_scenes": 1}


def test_window_plan_stores_continuity_anchors():
    fake = FakeMemory()
    runtime = CommunityRuntime(memory_port=fake)

    runtime.plan(
        SCRIPT,
        scene_range=SceneRange(start_index=1, end_index=2, id_prefix="w1_"),
    )

    assert "continuity:context" in fake.added
    assert "continuity:characters" in fake.added
    assert "continuity:scenes" in fake.added
    # 只写工作流内部记忆，不修改返回的 FilmPlan 契约
    assert "continuity:context" in fake.values


def test_noop_does_not_write_memory():
    fake = NoOpMemory()
    pipeline = _pipeline(fake)
    pipeline._store_continuity_memory(
        {"total_scenes": 3},
        [{"character_id": "char_001"}],
        [{"scene_id": "scene_001"}],
    )
    assert fake.get("continuity:context", default=None) is None
