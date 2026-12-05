"""社区短期工作记忆与 WorkflowMemory 读写链路测试。"""

from types import SimpleNamespace

from penshot.engine.community.retrieval.memory.base_memory_layer import BaseMemoryLayer
from penshot.engine.community.retrieval.memory.memory_manager import MemoryManager
from penshot.engine.community.retrieval.memory.memory_models import (
    MemoryConfig,
    MemoryLevel,
)
from penshot.engine.community.workflow.workflow_memory import WorkflowMemory


def _manager(script_id: str = "SN_MEM") -> MemoryManager:
    return MemoryManager(script_id, config=MemoryConfig())


def test_short_term_is_base_layer():
    manager = _manager()
    script = manager.get_script("SN_MEM")
    assert isinstance(script.short_term, BaseMemoryLayer)
    # 中期/长期能力已迁 Pro，社区不再持有对应层
    assert script.medium_term is None
    assert script.long_term is None

    script.short_term.set_value("contract_key", "value")
    script.short_term.clear()
    assert not script.short_term.has_value("contract_key")


def test_all_levels_share_working_context():
    manager = _manager()
    manager.add("alpha", {"value": 1}, MemoryLevel.SHORT_TERM)
    manager.add("beta", {"value": 2}, MemoryLevel.MEDIUM_TERM)
    manager.add("gamma", {"value": 3}, MemoryLevel.LONG_TERM)

    # 所有级别都落在同一份单次请求工作上下文
    for level in MemoryLevel:
        assert manager.get("alpha", level) == {"value": 1}
        assert manager.get("gamma", level) == {"value": 3}
    assert manager.get("missing", MemoryLevel.SHORT_TERM, default=None) is None
    assert manager.exists("beta", MemoryLevel.LONG_TERM)
    assert manager.count("gamma", MemoryLevel.SHORT_TERM) == 1
    assert manager.get_list("gamma", MemoryLevel.LONG_TERM) == [{"value": 3}]


def test_stats_expose_disabled_layers():
    manager = _manager()
    manager.add("k", [1, 2], MemoryLevel.SHORT_TERM)

    stats = manager.get_stats("SN_MEM")
    assert stats["short_term"]["type"] == "short_term"
    assert stats["short_term"]["key_value_count"] == 1
    assert stats["medium_term"] == {"enabled": False}
    assert stats["long_term"] == {"enabled": False}


def test_search_uses_short_term_kv():
    manager = _manager()
    manager.add("character_linxia", {"name": "林夏", "outfit": "白衬衫"})

    results = manager.search("林夏", k=3)
    assert results
    assert "character_linxia" in results[0]["content"]


def test_workflow_memory_writes_keys_read_by_nodes():
    manager = _manager()
    workflow_memory = WorkflowMemory("SN_MEM", manager, knowledge_manager=None)
    result = SimpleNamespace(stats={"completeness_score": 0.9, "total_elements": 5})
    issue = SimpleNamespace(
        model_dump=lambda: {"type": "missing_scene", "description": "缺少场景"}
    )

    workflow_memory.after_stage_completion(
        stage="parse_script",
        result=result,
        metadata={"issues": [issue], "issue_count": 1},
    )

    assert workflow_memory.get_memory_list(
        "issues_parse_script", MemoryLevel.SHORT_TERM
    ) == [{"type": "missing_scene", "description": "缺少场景"}]
    common = workflow_memory.get_memory_list(
        "common_parse_script_patterns", MemoryLevel.LONG_TERM
    )
    assert common and common[0]["issue_type"] == "missing_scene"

    restored = workflow_memory.restore_context_for_stage("parse_script")
    assert restored["recent_issues"]
    assert restored["has_memory"]


def test_audit_keys_are_readable():
    manager = _manager()
    workflow_memory = WorkflowMemory("SN_MEM", manager, knowledge_manager=None)
    workflow_memory.store_short_term_value("latest_audit_result", {"score": 90})
    workflow_memory.append_memory_value(
        "audit_results_history",
        {"score": 90, "status": "passed"},
        MemoryLevel.MEDIUM_TERM,
    )

    assert workflow_memory.get_memory_dict(
        "latest_audit_result", MemoryLevel.SHORT_TERM
    ) == {"score": 90}
    assert workflow_memory.get_memory_list(
        "audit_results_history", MemoryLevel.MEDIUM_TERM
    ) == [{"score": 90, "status": "passed"}]
