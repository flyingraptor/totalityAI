"""Parse markdown files with YAML frontmatter into structured MemoryChunks."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Iterator

import frontmatter

from totality.config import DOMAIN_PREFIXES, get_memory_root
from totality.models import MemoryChunk

# ---------------------------------------------------------------------------
# Chunking helpers
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(r"^#{1,3}\s+(.+)$", re.MULTILINE)


def _chunk_by_headings(text: str, max_chars: int = 1200) -> list[str]:
    """Split markdown body on H1/H2/H3 headings, respecting max_chars."""
    parts: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in text.splitlines(keepends=True):
        is_heading = bool(_HEADING_RE.match(line.rstrip()))
        if is_heading and current and current_len > 100:
            parts.append("".join(current).strip())
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line)
        if current_len >= max_chars:
            parts.append("".join(current).strip())
            current = []
            current_len = 0

    if current:
        leftover = "".join(current).strip()
        if leftover:
            parts.append(leftover)

    return [p for p in parts if p]


def _make_chunk_id(item_id: str, index: int) -> str:
    return f"{item_id}::chunk::{index}"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_file(file_path: Path) -> list[MemoryChunk]:
    """Parse a single markdown file into one or more MemoryChunks."""
    try:
        post = frontmatter.load(str(file_path))
    except Exception:
        return []

    meta: dict = dict(post.metadata)
    body: str  = post.content.strip()

    # Determine domain from directory name
    domain = file_path.parent.name

    item_id = str(meta.get("id", file_path.stem))
    title   = str(meta.get("title", file_path.stem))

    # Build a rich header summary for the first chunk
    header_lines = [f"# {title}", f"Domain: {domain}", f"ID: {item_id}"]
    for key in ("status", "impact", "priority", "confidence", "date"):
        if key in meta:
            header_lines.append(f"{key.capitalize()}: {meta[key]}")
    for key in ("tags",):
        if meta.get(key):
            header_lines.append(f"Tags: {', '.join(meta[key])}")
    header = "\n".join(header_lines)

    full_text = f"{header}\n\n{body}" if body else header
    raw_chunks = _chunk_by_headings(full_text) or [full_text]

    chunks: list[MemoryChunk] = []
    for idx, chunk_text in enumerate(raw_chunks):
        chunks.append(
            MemoryChunk(
                chunk_id  = _make_chunk_id(item_id, idx),
                item_id   = item_id,
                domain    = domain,
                title     = title,
                text      = chunk_text,
                file_path = str(file_path),
                metadata  = {
                    "domain":    domain,
                    "item_id":   item_id,
                    "title":     title,
                    "file_path": str(file_path),
                    "status":    str(meta.get("status", "")),
                    "tags":      ", ".join(meta.get("tags", [])),
                    "date":      str(meta.get("date", "")),
                    "chunk_idx": idx,
                },
            )
        )
    return chunks


def scan_domain(domain: str) -> Iterator[Path]:
    """Yield all non-template .md files in a domain folder."""
    folder = get_memory_root() / domain
    if not folder.exists():
        return
    for path in sorted(folder.glob("*.md")):
        if not path.name.startswith("_"):
            yield path


def scan_all_domains() -> Iterator[tuple[str, Path]]:
    """Yield (domain, path) for every memory file across all domains."""
    root = get_memory_root()
    if not root.exists():
        return
    for domain_dir in sorted(root.iterdir()):
        if not domain_dir.is_dir():
            continue
        if domain_dir.name in ("index",):
            continue
        for path in sorted(domain_dir.glob("*.md")):
            if not path.name.startswith("_"):
                yield domain_dir.name, path
