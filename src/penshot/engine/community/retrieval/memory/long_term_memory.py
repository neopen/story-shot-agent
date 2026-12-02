"""JSON-backed long-term memory with local lexical retrieval."""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from penshot.engine.community.retrieval.lexical import lexical_score
from penshot.engine.community.retrieval.memory.base_memory_layer import BaseMemoryLayer
from penshot.engine.community.retrieval.memory.memory_models import MemoryConfig
from penshot.logger import debug, warning


class LongTermMemory(BaseMemoryLayer):
    """Persist key values and bounded text records without a vector store."""

    backend_type = "long_term"

    def __init__(self, config: MemoryConfig, script_id: str):
        super().__init__(config, script_id)
        self.store_path = (
            f"{config.term_persist_path}/{script_id}"
            if config.term_persist_path
            else ""
        )
        self._kv_path: Path | None = None
        self._documents_path: Path | None = None
        self._documents: list[dict[str, Any]] = []
        if config.term_persist_path:
            directory = Path(config.term_persist_path) / script_id
            directory.mkdir(parents=True, exist_ok=True)
            self._kv_path = directory / "long_term_kv.json"
            self._documents_path = directory / "long_term_documents.json"
            self._key_values = self._load_json_dict(self._kv_path)
            self._documents = self._load_documents()
        self.vectorstore = None
        self.retriever = None
        debug(f"初始化本地长期记忆: script={script_id}")

    def _load_documents(self) -> list[dict[str, Any]]:
        if not self._documents_path or not self._documents_path.exists():
            return []
        try:
            with self._documents_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, list) else []
        except (OSError, ValueError) as exc:
            warning(f"加载长期记忆记录失败: {exc}")
            return []

    def _persist(self) -> None:
        self._save_json_dict(self._kv_path, self._key_values)
        self._save_documents()

    def _save_documents(self) -> None:
        if self._documents_path:
            self._documents_path.parent.mkdir(parents=True, exist_ok=True)
            with self._documents_path.open("w", encoding="utf-8") as handle:
                json.dump(self._documents, handle, ensure_ascii=False, indent=2)

    def _delete_kv_file(self) -> None:
        self._delete_file(self._kv_path)
        self._delete_file(self._documents_path)

    def is_ready(self) -> bool:
        return True

    def add(self, text: str, metadata: dict | None = None) -> None:
        enhanced = text
        if metadata:
            tags = metadata.get("tags")
            if isinstance(tags, list):
                enhanced += f"\n标签: {', '.join(str(tag) for tag in tags)}"
            if metadata.get("category"):
                enhanced += f"\n类别: {metadata['category']}"
        digest = hashlib.sha256(
            f"{text}:{datetime.now().isoformat()}".encode()
        ).hexdigest()[:16]
        self._documents.append(
            {
                "id": digest,
                "content": enhanced,
                "metadata": {
                    "script_id": self.script_id,
                    "timestamp": datetime.now().isoformat(),
                    **(metadata or {}),
                },
            }
        )
        self.prune_old()
        self._save_documents()

    def prune_old(self, max_documents: int | None = None) -> int:
        limit = (
            max_documents
            if max_documents is not None
            else self.config.long_term_max_documents
        )
        if limit <= 0 or len(self._documents) <= limit:
            return 0
        removed = len(self._documents) - limit
        self._documents.sort(
            key=lambda item: item.get("metadata", {}).get("timestamp", "")
        )
        self._documents = self._documents[removed:]
        self._save_documents()
        return removed

    def search(
        self, query: str, k: int | None = None, filter_dict: dict | None = None
    ) -> list[dict]:
        candidates = [
            item
            for item in self._documents
            if all(
                item.get("metadata", {}).get(key) == value
                for key, value in (filter_dict or {}).items()
            )
        ]
        scored = [
            {
                "content": item["content"],
                "score": lexical_score(query, item["content"], item.get("metadata")),
                "metadata": item.get("metadata", {}),
            }
            for item in candidates
        ]
        scored.sort(key=lambda item: item["score"], reverse=True)
        return [
            item
            for item in scored[: k if k is not None else self.config.long_term_k]
            if item["score"] >= self.config.long_term_score_threshold
        ]

    def get_by_id(self, memory_id: str) -> dict | None:
        return next((item for item in self._documents if item["id"] == memory_id), None)

    def delete_by_filter(self, filter_dict: dict) -> int:
        retained = [
            item
            for item in self._documents
            if not all(
                item.get("metadata", {}).get(key) == value
                for key, value in filter_dict.items()
            )
        ]
        removed = len(self._documents) - len(retained)
        self._documents = retained
        self._save_documents()
        return removed

    def _clear_backend(self) -> None:
        self._documents = []
        self._save_documents()

    def _extra_stats(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "document_count": len(self._documents),
            "k": self.config.long_term_k,
            "store_path": self.store_path,
        }
