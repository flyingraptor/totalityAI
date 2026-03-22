"""ChromaDB indexer — stores and manages MemoryChunks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

import chromadb
from chromadb.utils import embedding_functions

from totality.config import (
    COLLECTION_NAME,
    EMBEDDING_MODEL,
    get_memory_root,
)
from totality.models import MemoryChunk

# ---------------------------------------------------------------------------
# State file — tracks file hashes for incremental ingestion
# ---------------------------------------------------------------------------

def _state_path() -> Path:
    return get_memory_root() / "index" / ".ingest_state.json"


def _load_state() -> dict[str, str]:
    p = _state_path()
    if p.exists():
        return json.loads(p.read_text())
    return {}


def _save_state(state: dict[str, str]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2))


def _file_hash(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# ChromaDB client
# ---------------------------------------------------------------------------

_client: Optional[chromadb.ClientAPI]    = None
_collection: Optional[chromadb.Collection] = None


def _get_collection() -> chromadb.Collection:
    global _client, _collection
    if _collection is not None:
        return _collection

    index_path = get_memory_root() / "index" / "chroma"
    index_path.mkdir(parents=True, exist_ok=True)

    _client = chromadb.PersistentClient(path=str(index_path))

    ef = embedding_functions.SentenceTransformerEmbeddingFunction(
        model_name=EMBEDDING_MODEL
    )
    _collection = _client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=ef,
        metadata={"hnsw:space": "cosine"},
    )
    return _collection


def reset_collection() -> None:
    """Drop and recreate the collection (full re-index)."""
    global _collection
    col = _get_collection()
    col.delete(where={"domain": {"$ne": "__never__"}})
    _collection = None
    _save_state({})


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def upsert_chunks(chunks: list[MemoryChunk]) -> None:
    if not chunks:
        return
    col = _get_collection()
    col.upsert(
        ids        = [c.chunk_id for c in chunks],
        documents  = [c.text    for c in chunks],
        metadatas  = [c.metadata for c in chunks],
    )


def delete_by_item_id(item_id: str) -> None:
    col = _get_collection()
    try:
        col.delete(where={"item_id": {"$eq": item_id}})
    except Exception:
        pass


def ingest_file(path: Path, force: bool = False) -> int:
    """Ingest a single file; returns number of chunks indexed."""
    from totality.ingestion.parser import parse_file

    state  = _load_state()
    fhash  = _file_hash(path)
    is_new = str(path) not in state

    if not force and state.get(str(path)) == fhash:
        return 0  # unchanged

    chunks = parse_file(path)
    if not chunks:
        return 0

    # Remove stale chunks for this item before upserting
    delete_by_item_id(chunks[0].item_id)
    upsert_chunks(chunks)

    state[str(path)] = fhash
    _save_state(state)

    # Record timeline event
    try:
        from totality.intelligence.timeline import record_event
        record_event(
            event_type = "created" if is_new else "updated",
            domain     = chunks[0].domain,
            item_id    = chunks[0].item_id,
            title      = chunks[0].title,
            file_path  = str(path),
        )
    except Exception:
        pass  # timeline failure must never break ingestion

    return len(chunks)


def ingest_all(force: bool = False) -> dict[str, int]:
    """Ingest all domain files; returns {domain: chunks_added}."""
    from totality.ingestion.parser import scan_all_domains

    summary: dict[str, int] = {}
    for domain, path in scan_all_domains():
        n = ingest_file(path, force=force)
        summary[domain] = summary.get(domain, 0) + n
    return summary


def collection_stats() -> dict[str, int]:
    col = _get_collection()
    total = col.count()
    # Per-domain counts via metadata filter
    from totality.config import DOMAINS
    stats = {"total": total}
    for d in DOMAINS:
        try:
            res = col.get(where={"domain": {"$eq": d}}, limit=1000)
            stats[d] = len(res["ids"])
        except Exception:
            stats[d] = 0
    return stats
