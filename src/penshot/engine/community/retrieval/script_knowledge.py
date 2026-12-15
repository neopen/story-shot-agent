"""JSON-backed local script knowledge for short-drama continuity checks."""

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from penshot.agents.script_parser.rule_parser import RuleParserEngine
from penshot.config.config import get_settings
from penshot.engine.community.retrieval.lexical import rank_documents
from penshot.logger import debug, info, warning


class LocalRetriever:
    """Small retrieve-compatible adapter over persisted local documents."""

    def __init__(
        self,
        script_id: str,
        storage_dir: Path,
        top_k: int = 5,
        threshold: float = 0.0,
    ):
        self.script_id = script_id
        self.storage_dir = storage_dir
        self.top_k = top_k
        self.threshold = threshold

    def retrieve(self, query: str) -> list[SimpleNamespace]:
        documents = _read_json(self._document_path(self.script_id), [])
        return [
            SimpleNamespace(
                score=item["score"],
                node=SimpleNamespace(
                    text=item["text"],
                    metadata=item.get("metadata", {}),
                    node_id=item["id"],
                ),
            )
            for item in rank_documents(
                query, documents, top_k=self.top_k, threshold=self.threshold
            )
        ]

    def _document_path(self, script_id: str) -> Path:
        digest = hashlib.sha256(script_id.encode("utf-8")).hexdigest()[:24]
        return self.storage_dir / digest / "documents.json"


class ScriptKnowledgeBase:
    """Store parsed scripts as JSON and retrieve scenes with lexical ranking."""

    def __init__(self, script_id: str, storage_dir: str | None = None):
        self.storage_dir = (
            Path(storage_dir)
            if storage_dir
            else Path(
                get_settings().get_data_paths().get("data_knowledge", "data/knowledge")
            )
            / "script_kb"
        )
        self._current_script_id = script_id
        self.parsed_results: dict[str, dict[str, Any]] = {}
        self.document_cache: dict[str, list[dict[str, Any]]] = {}
        self._parser = RuleParserEngine()
        self._load_all_scripts()
        debug(f"本地剧本知识库初始化完成: {self.storage_dir}")

    def _script_dir(self, script_id: str) -> Path:
        digest = hashlib.sha256(script_id.encode("utf-8")).hexdigest()[:24]
        return self.storage_dir / digest

    def _load_all_scripts(self) -> None:
        if not self.storage_dir.is_dir():
            return
        for script_dir in self.storage_dir.iterdir():
            if not script_dir.is_dir():
                continue
            parsed = _read_json(script_dir / "script.json", {})
            script_id = parsed.get("script_id")
            if script_id:
                self.parsed_results[script_id] = parsed
                self.document_cache[script_id] = _read_json(
                    script_dir / "documents.json", []
                )

    @staticmethod
    def _documents(parsed_script: Any, script_id: str) -> list[dict[str, Any]]:
        documents = []
        for scene in parsed_script.scenes:
            lines = [f"场景 ID: {scene.id}", f"地点: {scene.location}"]
            if scene.time_of_day:
                lines.append(f"时间: {scene.time_of_day}")
            if scene.description:
                lines.append(f"描述: {scene.description}")
            for element in scene.elements:
                prefix = f"{element.character}: " if element.character else ""
                lines.append(prefix + element.content)
            documents.append(
                {
                    "id": f"{script_id}:{scene.id}",
                    "text": "\n".join(lines),
                    "metadata": {
                        "type": "scene",
                        "script_id": script_id,
                        "scene_id": scene.id,
                        "location": scene.location,
                        "time_of_day": scene.time_of_day,
                        "element_count": len(scene.elements),
                    },
                }
            )
        for character in parsed_script.characters:
            lines = [
                f"角色名称: {character.name}",
                f"性别: {character.gender}",
                f"类型: {character.role}",
            ]
            if character.description:
                lines.append(f"描述: {character.description}")
            if character.key_traits:
                lines.append(f"关键特征: {', '.join(character.key_traits)}")
            documents.append(
                {
                    "id": f"{script_id}:{character.name}",
                    "text": "\n".join(lines),
                    "metadata": {
                        "type": "character",
                        "script_id": script_id,
                        "character_name": character.name,
                    },
                }
            )
        return documents

    def _persist_script(self, parsed_script: Any, script_id: str) -> dict[str, Any]:
        script_dir = self._script_dir(script_id)
        script_dir.mkdir(parents=True, exist_ok=True)
        parsed = parsed_script.model_dump()
        parsed["script_id"] = script_id
        documents = self._documents(parsed_script, script_id)
        _write_json(script_dir / "script.json", parsed)
        _write_json(script_dir / "documents.json", documents)
        self.parsed_results[script_id] = parsed
        self.document_cache[script_id] = documents
        self._current_script_id = script_id
        return {
            "status": "success",
            "script_id": script_id,
            "scene_count": len(parsed_script.scenes),
            "character_count": len(parsed_script.characters),
            "document_count": len(documents),
        }

    def add_parsed_script(
        self, parsed_script: Any, script_id: str | None = None
    ) -> dict[str, Any]:
        script_id = script_id or f"script_{datetime.now():%Y%m%d_%H%M%S}"
        result = self._persist_script(parsed_script, script_id)
        info(f"已保存本地剧本: {script_id}, 文档数={result['document_count']}")
        return result

    def add_script_text(
        self, script_text: str, script_id: str | None = None
    ) -> dict[str, Any]:
        return self.add_parsed_script(self._parser.parse(script_text), script_id)

    def add_script_file(
        self, file_path: str, script_id: str | None = None
    ) -> dict[str, Any]:
        with open(file_path, "r", encoding="utf-8") as handle:
            result = self.add_script_text(handle.read(), script_id)
        result["file_path"] = file_path
        return result

    def remove_script(self, script_id: str) -> bool:
        script_dir = self._script_dir(script_id)
        shutil.rmtree(script_dir, ignore_errors=True)
        self.parsed_results.pop(script_id, None)
        self.document_cache.pop(script_id, None)
        if self._current_script_id == script_id:
            self._current_script_id = None
        return True

    def query(
        self,
        query_text: str,
        script_id: str | None = None,
        search_type: str | None = None,
        similarity_top_k: int | None = None,
        use_rerank: bool = False,
        rerank_model: str | None = None,
    ) -> dict[str, Any]:
        target_id = script_id or self._current_script_id
        if not target_id or target_id not in self.parsed_results:
            return {"query": query_text, "results": [], "total_results": 0}
        ranked = rank_documents(
            query_text,
            self.document_cache.get(target_id, []),
            top_k=similarity_top_k or 5,
        )
        return {
            "query": query_text,
            "results": [
                {**item, "doc_id": item["id"], "rank": index + 1}
                for index, item in enumerate(ranked)
            ],
            "total_results": len(ranked),
            "script_id": target_id,
            "similarity_top_k": similarity_top_k or 5,
        }

    def query_scene(
        self, scene_id: str, script_id: str | None = None
    ) -> dict[str, Any] | None:
        parsed = self.parsed_results.get(script_id or self._current_script_id, {})
        return next(
            (
                scene
                for scene in parsed.get("scenes", [])
                if scene.get("id") == scene_id or str(scene.get("number")) == scene_id
            ),
            None,
        )

    def query_character(
        self, character_name: str, script_id: str | None = None
    ) -> dict[str, Any] | None:
        parsed = self.parsed_results.get(script_id or self._current_script_id, {})
        return next(
            (
                character
                for character in parsed.get("characters", [])
                if character.get("name") == character_name
            ),
            None,
        )

    def query_structured(
        self, query_type: str, query_value: str, script_id: str | None = None
    ) -> dict[str, Any] | None:
        if query_type == "scene":
            return self.query_scene(query_value, script_id)
        if query_type == "character":
            return self.query_character(query_value, script_id)
        return None

    def get_statistics(self, script_id: str | None = None) -> dict[str, Any]:
        if script_id:
            parsed = self.parsed_results.get(script_id, {})
            return {
                "script_id": script_id,
                "scene_count": len(parsed.get("scenes", [])),
                "character_count": len(parsed.get("characters", [])),
                "document_count": len(self.document_cache.get(script_id, [])),
                "has_index": script_id in self.parsed_results,
                "storage_dir": str(self._script_dir(script_id)),
            }
        return {
            "script_count": len(self.parsed_results),
            "scene_count": sum(
                len(item.get("scenes", [])) for item in self.parsed_results.values()
            ),
            "character_count": sum(
                len(item.get("characters", [])) for item in self.parsed_results.values()
            ),
            "document_count": sum(len(items) for items in self.document_cache.values()),
            "scripts": list(self.parsed_results),
            "current_script": self._current_script_id,
            "storage_dir": str(self.storage_dir),
        }

    def set_current_script(self, script_id: str) -> None:
        self._current_script_id = script_id

    def get_current_script(self) -> str | None:
        return self._current_script_id

    def create_retriever(
        self,
        script_id: str | None = None,
        search_type: str | None = None,
        similarity_top_k: int | None = None,
        use_rerank: bool = False,
    ) -> LocalRetriever | None:
        target_id = script_id or self._current_script_id
        if not target_id or target_id not in self.parsed_results:
            return None
        retriever = LocalRetriever(target_id, self.storage_dir, similarity_top_k or 5)
        return retriever

    create_retriever_for_script = create_retriever

    def get_retriever(self, script_id: str) -> LocalRetriever | None:
        return self.create_retriever(script_id)

    def get_current_retriever(self) -> LocalRetriever | None:
        return self.create_retriever()

    def clear_script(self, script_id: str) -> None:
        self.remove_script(script_id)

    def clear(self) -> None:
        for script_id in list(self.parsed_results):
            self.remove_script(script_id)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        warning(f"读取本地剧本数据失败: {path}, {exc}")
        return default


def _write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
