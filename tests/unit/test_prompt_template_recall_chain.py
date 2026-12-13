"""Local template recall, diagnostics and cross-script fallback tests."""

import json
import os
from pathlib import Path

import pytest

from penshot.engine.community.retrieval.prompt_template_manager import (
    PromptTemplateManager,
    is_legacy_template,
)


@pytest.fixture
def manager(tmp_path):
    return PromptTemplateManager(
        script_id="script_a", storage_dir=str(tmp_path), min_similarity_score=0.0
    )


def write_cache(manager, script_id, prompts, legacy_count=0):
    entries = [
        {
            "prompt": prompt,
            "hash": manager._generate_template_hash(prompt),
            "metadata": ({"schema_version": "legacy"} if index < legacy_count else {}),
            "added_at": "2026-11-05T10:00:00",
        }
        for index, prompt in enumerate(prompts)
    ]
    path = manager._get_cache_path(script_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False)
    return entries


def test_local_recall_persists_and_reloads(manager):
    write_cache(manager, "script_a", ["雨夜咖啡店外的长镜头", "白天街道追车"])

    results, diagnostics = manager.search_similar_detailed("雨夜咖啡店")

    assert results[0]["prompt"] == "雨夜咖啡店外的长镜头"
    assert results[0]["source_scope"] == "script"
    assert diagnostics["status"] == "hit"
    assert diagnostics["kb"]["index_docs"] == 2
    assert diagnostics["last_repair"]["reason"] == "index_missing"

    reloaded = PromptTemplateManager(
        script_id="script_a",
        storage_dir=manager.base_storage_dir,
        min_similarity_score=0.0,
    )
    assert reloaded.search_similar("雨夜咖啡店")[0]["prompt"] == results[0]["prompt"]


def test_add_template_deduplicates_and_excludes_legacy(manager):
    assert manager.add_template("雨夜灯塔", {}, "script_a", save_to_memory=False)
    assert not manager.add_template("雨夜灯塔", {}, "script_a", save_to_memory=False)
    write_cache(manager, "script_b", ["旧模板", "雨夜便利店"], legacy_count=1)

    results, diagnostics = manager.search_similar_detailed(
        "雨夜", "script_b", include_global=False
    )

    assert [item["prompt"] for item in results] == ["雨夜便利店"]
    assert diagnostics["kb"]["legacy_templates"] == 1
    assert diagnostics["kb"]["active_template_count"] == 1


def test_first_run_uses_global_cache_without_writeback(manager):
    write_cache(manager, "script_b", ["雨夜咖啡店", "雨夜便利店"])
    path = manager._get_cache_path("script_b")
    before = Path(path).read_bytes()

    results, diagnostics = manager.search_similar_detailed("雨夜", top_k=1)

    assert diagnostics["status"] == "first_run_global_hit"
    assert diagnostics["global_hits"] == 1
    assert results[0]["source_script_id"] == "script_b"
    assert Path(path).read_bytes() == before
    assert not os.path.exists(manager._get_cache_path("script_a"))


def test_include_global_false_does_not_read_other_scripts(manager):
    write_cache(manager, "script_b", ["雨夜咖啡店"])
    results, diagnostics = manager.search_similar_detailed("雨夜", include_global=False)
    assert results == []
    assert diagnostics["status"] == "first_run_no_history"
    assert diagnostics["attempted"] == 0


def test_threshold_and_explicit_zero(manager):
    write_cache(manager, "script_a", ["雨夜咖啡店"])
    strict = PromptTemplateManager(
        script_id="script_a",
        storage_dir=manager.base_storage_dir,
        min_similarity_score=2.0,
    )
    results, diagnostics = strict.search_similar_detailed("雨夜", min_score=0.0)
    assert results
    assert diagnostics["threshold"] == 0.0
    assert strict.search_similar_detailed("雨夜")[1]["status"] == "all_below_threshold"


def test_corrupt_cache_is_reported(manager):
    path = manager._get_cache_path("script_a")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{ broken")
    results, diagnostics = manager.search_similar_detailed("雨夜")
    assert results == []
    assert diagnostics["status"] == "index_load_failed"


def test_read_only_diagnostics_do_not_create_storage(manager):
    diagnostics = manager.get_recall_diagnostics("missing")
    assert diagnostics["template_count"] == 0
    assert diagnostics["has_index"] is False
    assert not os.path.exists(manager._get_script_storage_dir("missing"))


@pytest.mark.parametrize(
    "entry",
    [
        {"legacy": True},
        {"metadata": {"legacy": True}},
        {"metadata": {"schema_version": "legacy"}},
    ],
)
def test_legacy_marker_styles(entry):
    assert is_legacy_template(entry) is True
