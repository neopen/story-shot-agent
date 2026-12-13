"""Deterministic local lexical retrieval for Community."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

_WORD_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Tokenize English words and CJK unigrams/bigrams."""
    normalized = str(text or "").lower()
    words = _WORD_RE.findall(normalized)
    cjk_tokens = [
        token
        for segment in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", normalized)
        for token in (
            list(segment)
            + [segment[index : index + 2] for index in range(len(segment) - 1)]
        )
    ]
    return words + cjk_tokens


def lexical_score(
    query: str, text: str, metadata: Mapping[str, Any] | None = None
) -> float:
    """Return a stable [0, 1] lexical relevance score."""
    query_text = str(query or "").strip().lower()
    document = str(text or "").strip().lower()
    if not query_text or not document:
        return 0.0

    query_tokens = set(tokenize(query_text))
    document_tokens = set(tokenize(document))
    coverage = len(query_tokens & document_tokens) / max(len(query_tokens), 1)
    union = query_tokens | document_tokens
    overlap = len(query_tokens & document_tokens) / max(len(union), 1)
    phrase = float(query_text in document)
    metadata_text = " ".join(
        str(value) for value in (metadata or {}).values() if value is not None
    ).lower()
    metadata_hit = float(bool(query_text) and query_text in metadata_text)
    score = 0.65 * coverage + 0.25 * overlap + 0.08 * phrase + 0.02 * metadata_hit
    return round(max(0.0, min(1.0, score)), 6)


def rank_documents(
    query: str,
    documents: Iterable[Mapping[str, Any]],
    text_key: str = "text",
    top_k: int = 5,
    threshold: float = 0.0,
) -> list[dict[str, Any]]:
    """Rank plain-dict documents by score with deterministic tie breaking."""
    ranked = [
        {
            **document,
            "score": lexical_score(
                query, document.get(text_key, ""), document.get("metadata")
            ),
        }
        for document in documents
    ]
    ranked.sort(
        key=lambda item: (
            -item["score"],
            str(item.get("metadata", {}).get("timestamp", "")),
            str(item.get("id", item.get("doc_id", ""))),
        ),
        reverse=False,
    )
    return [item for item in ranked if item["score"] >= threshold][:top_k]
