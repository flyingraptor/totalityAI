"""Semantic search and structured retrieval over ChromaDB."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from totality.config import DEFAULT_SEARCH_LIMIT, get_memory_root
from totality.ingestion.indexer import _get_collection


@dataclass
class SearchResult:
    chunk_id:  str
    item_id:   str
    domain:    str
    title:     str
    text:      str
    file_path: str
    score:     float
    metadata:  dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id":  self.chunk_id,
            "item_id":   self.item_id,
            "domain":    self.domain,
            "title":     self.title,
            "score":     round(self.score, 4),
            "excerpt":   self.text[:500],
            "file_path": self.file_path,
        }


def _results_to_search(raw: dict) -> list[SearchResult]:
    results: list[SearchResult] = []
    ids        = raw.get("ids",       [[]])[0]
    docs       = raw.get("documents", [[]])[0]
    metas      = raw.get("metadatas", [[]])[0]
    distances  = raw.get("distances", [[]])[0]

    for cid, doc, meta, dist in zip(ids, docs, metas, distances):
        score = max(0.0, 1.0 - dist)  # cosine distance → similarity
        results.append(SearchResult(
            chunk_id  = cid,
            item_id   = meta.get("item_id", ""),
            domain    = meta.get("domain", ""),
            title     = meta.get("title", ""),
            text      = doc,
            file_path = meta.get("file_path", ""),
            score     = score,
            metadata  = meta,
        ))
    return results


# ---------------------------------------------------------------------------
# Core search functions
# ---------------------------------------------------------------------------

def search_memory(
    query: str,
    n_results: int = DEFAULT_SEARCH_LIMIT,
    domain: Optional[str] = None,
) -> list[SearchResult]:
    """Semantic similarity search across all (or one) domain."""
    col = _get_collection()
    kwargs: dict[str, Any] = {
        "query_texts": [query],
        "n_results":   min(n_results, max(col.count() or 0, 1)),
    }
    count = col.count() or 0
    if count == 0:
        return []   # nothing indexed yet — skip the query entirely
    if domain:
        kwargs["where"] = {"domain": {"$eq": domain}}
    raw = col.query(**kwargs)
    return _results_to_search(raw)


def get_by_domain(domain: str, limit: int = 200) -> list[SearchResult]:
    """Return all chunks for a given domain."""
    col = _get_collection()
    raw = col.get(
        where={"domain": {"$eq": domain}},
        limit=limit,
        include=["documents", "metadatas"],
    )
    results: list[SearchResult] = []
    for cid, doc, meta in zip(raw["ids"], raw["documents"], raw["metadatas"]):
        results.append(SearchResult(
            chunk_id  = cid,
            item_id   = meta.get("item_id", ""),
            domain    = meta.get("domain", ""),
            title     = meta.get("title", ""),
            text      = doc,
            file_path = meta.get("file_path", ""),
            score     = 1.0,
            metadata  = meta,
        ))
    return results


def get_by_id(item_id: str) -> list[SearchResult]:
    """Return all chunks for a specific item ID."""
    col = _get_collection()
    raw = col.get(
        where={"item_id": {"$eq": item_id}},
        include=["documents", "metadatas"],
    )
    results: list[SearchResult] = []
    for cid, doc, meta in zip(raw["ids"], raw["documents"], raw["metadatas"]):
        results.append(SearchResult(
            chunk_id  = cid,
            item_id   = meta.get("item_id", ""),
            domain    = meta.get("domain", ""),
            title     = meta.get("title", ""),
            text      = doc,
            file_path = meta.get("file_path", ""),
            score     = 1.0,
            metadata  = meta,
        ))
    return results


def read_file_content(file_path: str) -> str:
    """Return full markdown content of a memory file."""
    p = Path(file_path)
    if p.exists():
        return p.read_text()
    # Try relative to memory root
    p2 = get_memory_root() / file_path
    if p2.exists():
        return p2.read_text()
    return f"[File not found: {file_path}]"
