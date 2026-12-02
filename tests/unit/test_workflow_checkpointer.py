"""检查点管理器行为测试：稳定 thread_id、同步关闭、清理与释放。"""

import inspect
import os
import time
from pathlib import Path

import pytest
from langgraph.graph import END, START, StateGraph

from penshot.agents.prompt_generator.prompt_converter_models import (
    AIVideoInstructions,
    AIVideoPrompt,
)
from penshot.engine.community.workflow.workflow_checkpointer import (
    CheckpointerFactory,
    CheckpointMode,
    WorkflowCheckpointer,
    create_checkpointer,
)
from penshot.engine.community.workflow.workflow_state_types import WorkflowState
from penshot.config.shot_config import ShotConfig
from penshot.harness.lifecycle.task_lifecycle_service import TaskLifecycleService
from penshot.harness.lifecycle.task_repository import TaskRepository
from penshot.harness.lifecycle.workflow_registry import WorkflowRegistry


def _config(tmp_path: Path, mode: str = "sqlite") -> ShotConfig:
    return ShotConfig(checkpoint_mode=mode, checkpoint_dir=str(tmp_path))


def _make(tmp_path: Path, task_id: str, mode: str = "sqlite") -> WorkflowCheckpointer:
    return WorkflowCheckpointer("SN_TEST", task_id, _config(tmp_path, mode))


def test_thread_id_is_stable(tmp_path):
    cp = _make(tmp_path, "TSK1")
    try:
        assert cp.get_config()["configurable"]["thread_id"] == "SN_TEST_TSK1"
        assert cp.get_thread_id() == "SN_TEST_TSK1"
    finally:
        cp.close()


def test_close_is_synchronous_and_releases_connection(tmp_path):
    assert not inspect.iscoroutinefunction(WorkflowCheckpointer.close)

    cp = _make(tmp_path, "TSK2")
    cp.get_saver()
    assert cp._conn is not None

    cp.close()
    assert cp._conn is None
    assert cp._saver is None


def test_invalid_mode_falls_back_without_error(tmp_path):
    cp = _make(tmp_path, "TSK3", mode="postgres")
    try:
        assert cp.mode in (CheckpointMode.MEMORY, CheckpointMode.SQLITE)
    finally:
        cp.close()


def test_cleanup_keeps_active_db_and_removes_wal_sidecars(tmp_path):
    cp = _make(tmp_path, "TSK_KEEP")
    try:
        current = Path(cp.db_path)
        current.write_bytes(b"current")

        old = current.parent / "task_OLD.db"
        old.write_bytes(b"old")
        for suffix in ("-wal", "-shm"):
            Path(str(old) + suffix).write_bytes(b"x")

        past = time.time() - 3600
        os.utime(old, (past, past))
        for suffix in ("-wal", "-shm"):
            os.utime(str(old) + suffix, (past, past))

        cp.cleanup_old_checkpoints(keep_count=1)

        assert current.exists()
        assert not old.exists()
        assert not Path(str(old) + "-wal").exists()
        assert not Path(str(old) + "-shm").exists()
    finally:
        cp.close()


def test_workflow_key_isolated_by_task_id():
    service = TaskLifecycleService(
        TaskRepository(task_ttl_seconds=60), WorkflowRegistry()
    )
    config = ShotConfig()

    key_a = service._workflow_key(config, task_id="TSK_A")
    key_b = service._workflow_key(config, task_id="TSK_B")

    assert key_a != key_b
    assert key_a == service._workflow_key(ShotConfig(), task_id="TSK_A")


def _mutate_prompt(state: WorkflowState) -> WorkflowState:
    state.domain.instructions.fragments[0].prompt = "检查点中的提示词"
    return state


def _graph(saver):
    builder = StateGraph(WorkflowState)
    builder.add_node("mutate", _mutate_prompt)
    builder.add_edge(START, "mutate")
    builder.add_edge("mutate", END)
    return builder.compile(checkpointer=saver)


@pytest.mark.parametrize(
    "mode",
    [CheckpointMode.MEMORY, CheckpointMode.SQLITE],
)
def test_real_saver_roundtrips_canonical_state(tmp_path: Path, mode):
    """真实 LangGraph saver 恢复缓存视图修改与对应 FilmPrompt。"""
    cp = _make(tmp_path, f"TSK_{mode.value}", mode.value)
    try:
        state = WorkflowState.from_raw_script(
            "测试剧本", script_id="SN_TEST", task_id="TSK_CANONICAL"
        )
        state.domain.instructions = AIVideoInstructions(
            fragments=[
                AIVideoPrompt(
                    fragment_id="frag_001",
                    prompt="原始提示词",
                    duration=3.0,
                )
            ]
        )
        graph = _graph(cp.get_saver())
        graph.invoke(state, config=cp.get_config())
        checkpoint = graph.get_state(cp.get_config()).values

        if mode == CheckpointMode.SQLITE:
            cp.close()
            cp = _make(tmp_path, f"TSK_{mode.value}", mode.value)
            graph = _graph(cp.get_saver())
            checkpoint = graph.get_state(cp.get_config()).values

        restored = WorkflowState.model_validate(checkpoint)

        assert restored.domain.instructions.fragments[0].prompt == "检查点中的提示词"
        assert restored.domain.film_plan.prompts[0].content == "检查点中的提示词"
        assert restored.domain.film_plan.schema_ == "penshot.film_plan"
    finally:
        cp.close()


def test_factory_release_closes_connection(tmp_path):
    cp = create_checkpointer("SN_TEST", "TSK_REL", _config(tmp_path))
    try:
        assert (
            CheckpointerFactory.get_or_create("SN_TEST", "TSK_REL", _config(tmp_path))
            is cp
        )
        cp.get_saver()
        assert cp._conn is not None

        CheckpointerFactory.release("SN_TEST", "TSK_REL")

        assert cp._conn is None
    finally:
        CheckpointerFactory.release("SN_TEST", "TSK_REL")
