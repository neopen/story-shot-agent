"""Local JSON template storage and deterministic lexical recall."""

import hashlib
import json
import os
import shutil
from datetime import datetime
from typing import Any

from penshot.engine.community.retrieval.ingestion_policy import AUDIT_STATUS_UNKNOWN
from penshot.engine.community.retrieval.recall_status import (
    RecallFacts,
    derive_status,
    summarize_scores,
)
from penshot.core.constants.recall import (
    MAX_METADATA_LENGTH,
    PROMPT_TEMPLATE_METADATA_TYPE,
)
from penshot.core.constants.schema import CONTRACT_SCHEMA_VERSION
from penshot.engine.community.retrieval.lexical import rank_documents
from penshot.engine.community.retrieval.memory.memory_manager import MemoryManager
from penshot.engine.community.retrieval.memory.memory_models import MemoryLevel
from penshot.engine.community.retrieval.metadata_policy import (
    PROMPT_TEMPLATE_METADATA_POLICY,
    MetadataPolicy,
)
from penshot.engine.community.retrieval.script_knowledge import ScriptKnowledgeBase
from penshot.logger import debug, warning


def is_legacy_template(entry: dict[str, Any]) -> bool:
    """Accept both historical legacy marker locations."""
    metadata = entry.get("metadata") or {}
    return (
        entry.get("legacy") is True
        or metadata.get("legacy") is True
        or metadata.get("schema_version") == "legacy"
    )


class PromptTemplateManager:
    """Persist templates per script and recall them without embeddings."""

    def __init__(
        self,
        embedding_model: Any = None,
        script_id: str = "",
        storage_dir: str = "data/knowledge",
        memory_manager: MemoryManager | None = None,
        chunk_size: int = 1024,
        chunk_overlap: int = 20,
        min_similarity_score: float = 0.5,
        top_k: int = 3,
        max_cache_size: int = 200,
        max_metadata_length: int = MAX_METADATA_LENGTH,
        metadata_policy: MetadataPolicy | None = None,
    ):
        self.embedding_model = None
        self.memory_manager = memory_manager
        self.base_storage_dir = storage_dir
        self.min_similarity_score = min_similarity_score
        self.top_k = top_k
        self.max_cache_size = max_cache_size
        self.max_metadata_length = max_metadata_length
        self.metadata_policy = metadata_policy or PROMPT_TEMPLATE_METADATA_POLICY
        self._current_script_id = script_id
        self._caches: dict[str, list[dict[str, Any]]] = {}
        self._cache_loaded: set[str] = set()
        self._indices: dict[str, list[dict[str, Any]] | None] = {}
        self._index_states: dict[str, dict[str, Any]] = {}
        self._index_rebuilt: set[str] = set()
        self._global_sources: dict[str, dict[str, Any]] = {}
        self._global_scanned: set[str] = set()
        self._processing_stack: set[str] = set()
        self.script_kb = ScriptKnowledgeBase(
            script_id, os.path.join(storage_dir, "script_kb")
        )
        debug(f"本地模板库初始化完成: {storage_dir}")

    def set_current_script(self, script_id: str) -> None:
        if script_id:
            self._current_script_id = script_id
            self._load_cache_for_script(script_id)

    def _get_script_storage_dir(self, script_id: str) -> str:
        return os.path.join(self.base_storage_dir, "prompt_templates", script_id)

    def _get_cache_path(self, script_id: str) -> str:
        return os.path.join(
            self._get_script_storage_dir(script_id), "templates_cache.json"
        )

    def _index_state(self, script_id: str) -> dict[str, Any]:
        return self._index_states.setdefault(
            script_id,
            {
                "has_index": False,
                "index_load_failed": False,
                "index_docs": 0,
                "storage_dir": self._get_script_storage_dir(script_id),
            },
        )

    @staticmethod
    def _read_cache_file(path: str) -> list[dict[str, Any]]:
        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return (
                [item for item in data if isinstance(item, dict)]
                if isinstance(data, list)
                else []
            )
        except (OSError, ValueError) as exc:
            warning(f"读取本地模板缓存失败: {path}, {exc}")
            return []

    def _load_cache_for_script(self, script_id: str) -> None:
        if script_id in self._cache_loaded:
            return
        state = self._index_state(script_id)
        state.update(has_index=False, index_load_failed=False, index_docs=0)
        self._indices[script_id] = None
        path = self._get_cache_path(script_id)
        if not os.path.exists(path):
            self._caches[script_id] = []
        else:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if not isinstance(data, list):
                    raise TypeError("模板缓存必须是数组")
                self._caches[script_id] = [
                    item for item in data if isinstance(item, dict)
                ]
            except (OSError, TypeError, ValueError) as exc:
                warning(f"加载本地模板缓存失败: {path}, {exc}")
                self._caches[script_id] = []
                state["index_load_failed"] = True
        self._cache_loaded.add(script_id)

    def _save_cache_for_script(self, script_id: str) -> None:
        entries = self._caches.get(script_id)
        if entries is None:
            return
        if len(entries) > self.max_cache_size:
            del entries[: -self.max_cache_size]
        os.makedirs(self._get_script_storage_dir(script_id), exist_ok=True)
        with open(self._get_cache_path(script_id), "w", encoding="utf-8") as handle:
            json.dump(entries, handle, ensure_ascii=False, indent=2)

    @staticmethod
    def _count_index_docs(index: list[dict[str, Any]] | None) -> int:
        return len(index or [])

    @staticmethod
    def _active_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            entry
            for entry in entries
            if not is_legacy_template(entry) and entry.get("prompt")
        ]

    def _rebuild_index_for_script(self, script_id: str, persist: bool = True) -> bool:
        active = self._active_entries(self._caches.get(script_id, []))
        self._indices[script_id] = active or None
        self._index_state(script_id).update(
            has_index=bool(active), index_docs=len(active)
        )
        if persist and active:
            self._save_cache_for_script(script_id)
        return bool(active)

    def _ensure_index_ready(self, script_id: str) -> bool:
        self._load_cache_for_script(script_id)
        active = self._active_entries(self._caches.get(script_id, []))
        current = self._indices.get(script_id)
        if current is not None and len(current) == len(active):
            return True
        if not active:
            return False
        if script_id not in self._index_rebuilt:
            reason = "index_missing" if current is None else "cache_index_mismatch"
            before = self._count_index_docs(current)
            rebuilt = self._rebuild_index_for_script(script_id)
            self._index_rebuilt.add(script_id)
            self._index_state(script_id)["last_repair"] = {
                "reason": reason,
                "before": {"index_docs": before},
                "after": {"index_docs": len(active)},
                "rebuilt": rebuilt,
            }
        return self._indices.get(script_id) is not None

    def rebuild_index_from_entries(
        self, script_id: str, entries: list[dict[str, Any]], persist: bool = True
    ) -> int:
        self._caches[script_id] = self._active_entries(entries)
        self._cache_loaded.add(script_id)
        if not self._rebuild_index_for_script(script_id, persist):
            raise RuntimeError(f"无活跃模板可重建索引: {script_id}")
        return len(self._indices[script_id] or [])

    def import_templates_from_global(
        self,
        script_id: str | None = None,
        limit_per_script: int = 50,
        persist: bool = True,
    ) -> int:
        target = script_id or self._current_script_id
        if not target:
            return 0
        self._load_cache_for_script(target)
        target_entries = self._caches.setdefault(target, [])
        hashes = {entry.get("hash") for entry in target_entries if entry.get("hash")}
        imported = 0
        root = os.path.join(self.base_storage_dir, "prompt_templates")
        names = sorted(os.listdir(root)) if os.path.isdir(root) else []
        for source_id in names:
            if source_id == target:
                continue
            entries = self._read_cache_file(
                os.path.join(root, source_id, "templates_cache.json")
            )
            for entry in self._active_entries(entries):
                if imported >= limit_per_script:
                    break
                prompt = entry["prompt"]
                template_hash = entry.get("hash") or self._generate_template_hash(
                    prompt
                )
                if template_hash in hashes:
                    continue
                metadata = self._truncate_metadata(
                    self.metadata_policy.sanitize(entry.get("metadata") or {})
                )
                metadata.setdefault("schema_version", CONTRACT_SCHEMA_VERSION)
                metadata.setdefault("audit_status", AUDIT_STATUS_UNKNOWN)
                metadata["imported_from"] = source_id
                target_entries.append(
                    {
                        "prompt": prompt,
                        "hash": template_hash,
                        "metadata": metadata,
                        "added_at": datetime.now().isoformat(),
                    }
                )
                hashes.add(template_hash)
                imported += 1
        if imported:
            if persist:
                self._save_cache_for_script(target)
            self._rebuild_index_for_script(target, persist=False)
        return imported

    def _truncate_metadata(self, metadata: dict[str, Any]) -> dict[str, Any]:
        truncated = {}
        for key, value in metadata.items():
            if isinstance(value, str) and len(value) > self.max_metadata_length:
                truncated[key] = value[: self.max_metadata_length - 3] + "..."
            elif isinstance(value, dict):
                truncated[key] = self._truncate_metadata(value)
            else:
                truncated[key] = value
        return truncated

    @staticmethod
    def _generate_template_hash(prompt_text: str) -> str:
        normalized = " ".join(prompt_text.strip().split())
        return hashlib.md5(normalized.encode("utf-8")).hexdigest()[:16]

    def add_script(self, script_text: str, script_id: str) -> None:
        self.script_kb.add_script_text(script_text, script_id)

    def add_parsed_script(
        self, parsed_script: Any, script_id: str | None = None
    ) -> dict[str, Any]:
        return self.script_kb.add_parsed_script(parsed_script, script_id)

    def is_script_kb_available(self) -> bool:
        return self.script_kb.get_statistics()["script_count"] > 0

    def search_similar_scene(
        self, query_text: str, script_id: str, top_k: int = 3
    ) -> list[dict]:
        return self.script_kb.query(query_text, script_id, similarity_top_k=top_k)[
            "results"
        ]

    def add_template(
        self,
        prompt_text: str,
        metadata: dict[str, Any],
        script_id: str,
        save_to_memory: bool = True,
    ) -> bool:
        target = script_id or self._current_script_id
        if not target or not prompt_text:
            return False
        stack_key = f"{target}:{self._generate_template_hash(prompt_text)}"
        if stack_key in self._processing_stack:
            return False
        self._processing_stack.add(stack_key)
        try:
            self._load_cache_for_script(target)
            entries = self._caches.setdefault(target, [])
            template_hash = self._generate_template_hash(prompt_text)
            if any(entry.get("hash") == template_hash for entry in entries):
                return False
            prompt_text = (
                prompt_text[:1997] + "..." if len(prompt_text) > 2000 else prompt_text
            )
            clean_metadata = self._truncate_metadata(
                self.metadata_policy.sanitize(metadata)
            )
            clean_metadata.setdefault("schema_version", CONTRACT_SCHEMA_VERSION)
            clean_metadata.setdefault("audit_status", AUDIT_STATUS_UNKNOWN)
            entries.append(
                {
                    "prompt": prompt_text,
                    "hash": template_hash,
                    "metadata": clean_metadata,
                    "added_at": datetime.now().isoformat(),
                }
            )
            self._save_cache_for_script(target)
            self._indices[target] = self._active_entries(entries)
            self._index_state(target).update(
                has_index=True,
                index_docs=len(self._indices[target]),
                index_load_failed=False,
            )
            if save_to_memory:
                self._save_to_memory(prompt_text, clean_metadata)
            return True
        except OSError as exc:
            warning(f"保存本地模板失败: {exc}")
            return False
        finally:
            self._processing_stack.discard(stack_key)

    def _save_to_memory(self, prompt_text: str, metadata: dict[str, Any]) -> None:
        if not self.memory_manager:
            return
        existing = self.memory_manager.get(
            "successful_prompt_patterns", level=MemoryLevel.LONG_TERM, default=[]
        )
        if not isinstance(existing, list):
            existing = []
        template_hash = self._generate_template_hash(prompt_text)
        if any(
            isinstance(item, dict) and item.get("hash") == template_hash
            for item in existing
        ):
            return
        existing.append(
            {
                "hash": template_hash,
                "prompt": prompt_text,
                "metadata": metadata,
                "timestamp": datetime.now().isoformat(),
            }
        )
        self.memory_manager.add(
            "successful_prompt_patterns",
            existing[-200:],
            level=MemoryLevel.LONG_TERM,
            metadata={"_serialized": True},
        )

    @staticmethod
    def _read_global_cache(script_dir: str) -> tuple[int, int, set[str]]:
        entries = PromptTemplateManager._read_cache_file(
            os.path.join(script_dir, "templates_cache.json")
        )
        legacy = [entry for entry in entries if is_legacy_template(entry)]
        hashes = {str(entry["hash"]) for entry in legacy if entry.get("hash")}
        return len(entries), len(legacy), hashes

    def _scan_global_sources(self, exclude_script_id: str) -> dict[str, dict[str, Any]]:
        if exclude_script_id not in self._global_scanned:
            root = os.path.join(self.base_storage_dir, "prompt_templates")
            names = sorted(os.listdir(root)) if os.path.isdir(root) else []
            for name in names:
                script_dir = os.path.join(root, name)
                if name == exclude_script_id or not os.path.isdir(script_dir):
                    continue
                total, legacy, hashes = self._read_global_cache(script_dir)
                self._global_sources[name] = {
                    "dir": script_dir,
                    "template_count": total,
                    "legacy_templates": legacy,
                    "active_template_count": total - legacy,
                    "legacy_hashes": hashes,
                }
            self._global_scanned.add(exclude_script_id)
        return {
            sid: source
            for sid, source in self._global_sources.items()
            if sid != exclude_script_id
        }

    def count_active_templates(self, script_id: str | None = None) -> int:
        target = script_id or self._current_script_id
        if not target:
            return 0
        if target in self._cache_loaded:
            return len(self._active_entries(self._caches.get(target, [])))
        total, legacy, _ = self._read_global_cache(self._get_script_storage_dir(target))
        return total - legacy

    def get_recall_diagnostics(
        self, script_id: str | None = None, include_global: bool = True
    ) -> dict[str, Any]:
        target = script_id or self._current_script_id or ""
        if target and target not in self._cache_loaded:
            self._load_cache_for_script(target)
        cache = self._caches.get(target, [])
        active = len(self._active_entries(cache))
        legacy = sum(1 for entry in cache if is_legacy_template(entry))
        sources = self._scan_global_sources(target) if include_global and target else {}
        return {
            "template_count": len(cache),
            "active_template_count": active,
            "index_docs": active,
            "legacy_templates": legacy
            + sum(source["legacy_templates"] for source in sources.values()),
            "global_template_count": sum(
                source["active_template_count"] for source in sources.values()
            ),
            "global_scripts": {
                script: source["dir"] for script, source in sources.items()
            },
            "has_index": active > 0,
            "storage_dir": self._get_script_storage_dir(target) if target else "",
        }

    def _result_from_entry(
        self, entry: dict[str, Any], script_id: str, score: float, scope: str
    ) -> dict[str, Any]:
        prompt = entry["prompt"]
        template_hash = entry.get("hash") or self._generate_template_hash(prompt)
        metadata = {
            **self.metadata_policy.sanitize(entry.get("metadata") or {}),
            "type": PROMPT_TEMPLATE_METADATA_TYPE,
            "hash": template_hash,
            "script_id": script_id,
            "timestamp": entry.get("added_at", ""),
        }
        return {
            "prompt": prompt,
            "score": score,
            "metadata": metadata,
            "node_id": f"{script_id}:{template_hash}",
            "script_id": script_id,
            "source_scope": scope,
            "source_script_id": script_id,
        }

    def _retrieve_local(
        self,
        query_text: str,
        entries: list[dict[str, Any]],
        script_id: str,
        scope: str,
        top_k: int,
        threshold: float,
    ) -> tuple[list[dict[str, Any]], list[float]]:
        active = self._active_entries(entries)
        documents = [
            {
                "id": str(index),
                "text": entry["prompt"],
                "metadata": entry.get("metadata") or {},
            }
            for index, entry in enumerate(active)
        ]
        ranked = rank_documents(query_text, documents, top_k=top_k, threshold=0.0)
        results = [
            self._result_from_entry(
                active[int(item["id"])], script_id, item["score"], scope
            )
            for item in ranked
            if item["score"] >= threshold
        ]
        return results, [item["score"] for item in ranked]

    def search_similar_detailed(
        self,
        query_text: str,
        script_id: str | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        include_global: bool = True,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        target = script_id or self._current_script_id or ""
        effective_top_k = top_k or self.top_k
        threshold = self.min_similarity_score if min_score is None else float(min_score)
        results: list[dict[str, Any]] = []
        scores: list[float] = []
        attempted = 0
        errors: list[str] = []
        if not target:
            errors.append("未指定剧本ID且未设置当前剧本，无法检索")
        else:
            self._load_cache_for_script(target)
            active = self._active_entries(self._caches.get(target, []))
            if active and self._ensure_index_ready(target):
                attempted += 1
                local, local_scores = self._retrieve_local(
                    query_text,
                    self._caches[target],
                    target,
                    "script",
                    effective_top_k,
                    threshold,
                )
                results.extend(local)
                scores.extend(local_scores)
            if include_global and len(results) < effective_top_k:
                candidates = []
                global_scores = []
                for source_id, source in self._scan_global_sources(target).items():
                    if source["active_template_count"] <= 0:
                        continue
                    attempted += 1
                    entries = self._read_cache_file(
                        os.path.join(source["dir"], "templates_cache.json")
                    )
                    found, found_scores = self._retrieve_local(
                        query_text,
                        entries,
                        source_id,
                        "global",
                        effective_top_k - len(results),
                        threshold,
                    )
                    candidates.extend(found)
                    global_scores.extend(found_scores)
                candidates.sort(key=lambda item: item["score"], reverse=True)
                results.extend(candidates[: effective_top_k - len(results)])
                scores.extend(global_scores)
        kb = self.get_recall_diagnostics(target, include_global=include_global)
        state = self._index_state(target) if target else {}
        local_hits = sum(item["source_scope"] == "script" for item in results)
        global_hits = len(results) - local_hits
        retrieval_error = "; ".join(errors)
        facts = RecallFacts(
            template_count=kb["template_count"],
            active_template_count=kb["active_template_count"],
            legacy_templates=kb["legacy_templates"],
            has_index=kb["has_index"],
            index_docs=kb["index_docs"],
            index_load_failed=bool(state.get("index_load_failed")),
            cache_index_mismatch=False,
            embeddings_available=True,
            retrieval_error=retrieval_error if not results else "",
            global_scripts=kb["global_scripts"],
        )
        status = derive_status(facts, scores, local_hits, global_hits, include_global)
        summary = summarize_scores(scores, effective_top_k)
        diagnostics = {
            "script_id": target,
            "status": status,
            "attempted": attempted,
            "retrieved": summary["count"],
            "hits": len(results),
            "local_hits": local_hits,
            "global_hits": global_hits,
            "min_score": summary["min_score"],
            "max_score": summary["max_score"],
            "top_k": effective_top_k,
            "threshold": threshold,
            "include_global": include_global,
            "error": retrieval_error,
            "kb": kb,
            "last_repair": state.get("last_repair"),
        }
        debug(
            f"本地模板检索: 状态={status}, 命中={len(results)}, 最高分={summary['max_score']}"
        )
        return results, diagnostics

    def search_similar(
        self,
        query_text: str,
        script_id: str | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
        include_global: bool = True,
    ) -> list[dict[str, Any]]:
        return self.search_similar_detailed(
            query_text, script_id, top_k, min_score, include_global
        )[0]

    def get_best_match(
        self,
        query_text: str,
        script_id: str | None = None,
        min_score: float | None = None,
    ) -> dict[str, Any] | None:
        results = self.search_similar(
            query_text, script_id, top_k=1, min_score=min_score
        )
        return results[0] if results else None

    def enhance_prompt(
        self,
        original_prompt: str,
        script_id: str | None = None,
        enhancement_mode: str = "append",
    ) -> str:
        if enhancement_mode == "none":
            return original_prompt
        match = self.get_best_match(original_prompt, script_id)
        if not match:
            return original_prompt
        if enhancement_mode == "append":
            return f"{original_prompt}\n\n参考优秀模板:\n{match['prompt']}"
        return f"{match['prompt']}\n\n根据当前片段调整:\n{original_prompt}"

    def save_successful_prompt(
        self,
        fragment_id: str,
        prompt_text: str,
        quality_score: float,
        script_id: str,
        additional_metadata: dict | None = None,
        source: str = "",
        audit_status: str = AUDIT_STATUS_UNKNOWN,
    ) -> bool:
        metadata = {"fragment_id": fragment_id, "quality_score": quality_score}
        metadata.update(additional_metadata or {})
        metadata.update(source=source, audit_status=audit_status)
        return self.add_template(prompt_text, metadata, script_id)

    def get_statistics(self, script_id: str | None = None) -> dict[str, Any]:
        if script_id:
            self._load_cache_for_script(script_id)
            entries = self._caches.get(script_id, [])
            return {
                "script_id": script_id,
                "template_count": len(entries),
                "has_index": bool(self._active_entries(entries)),
                "storage_dir": self._get_script_storage_dir(script_id),
                "min_similarity_score": self.min_similarity_score,
                "top_k": self.top_k,
                "max_cache_size": self.max_cache_size,
            }
        return {
            "total_scripts": len(self._caches),
            "template_count": sum(len(cache) for cache in self._caches.values()),
            "scripts": {
                sid: {
                    "template_count": len(cache),
                    "has_index": bool(self._active_entries(cache)),
                }
                for sid, cache in self._caches.items()
            },
            "current_script": self._current_script_id,
            "global_settings": {
                "min_similarity_score": self.min_similarity_score,
                "top_k": self.top_k,
                "max_cache_size": self.max_cache_size,
                "max_metadata_length": self.max_metadata_length,
            },
        }

    def is_available(self, script_id: str | None = None) -> bool:
        return self.count_active_templates(script_id) > 0

    def clear_for_script(self, script_id: str) -> bool:
        shutil.rmtree(self._get_script_storage_dir(script_id), ignore_errors=True)
        self._caches[script_id] = []
        self._cache_loaded.add(script_id)
        self._indices[script_id] = None
        self._index_state(script_id).update(has_index=False, index_docs=0)
        return True

    def clear_all(self) -> bool:
        shutil.rmtree(
            os.path.join(self.base_storage_dir, "prompt_templates"), ignore_errors=True
        )
        self._caches.clear()
        self._cache_loaded.clear()
        self._indices.clear()
        self._index_states.clear()
        self._global_sources.clear()
        self._global_scanned.clear()
        self._current_script_id = ""
        return True
