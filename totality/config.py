"""Central configuration for Totality AI.

Memory path resolution order:
  1. TOTALITY_MEMORY_PATH env var  (explicit override — highest priority)
  2. Active workspace in ~/.totality/registry.json
  3. ./totality_memory  (default fallback)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def get_memory_root() -> Path:
    # 1. Explicit env var
    env = os.environ.get("TOTALITY_MEMORY_PATH")
    if env:
        return Path(env).expanduser().resolve()

    # 2. Active workspace from global registry
    try:
        from totality.workspace import get_active_workspace_path
        active = get_active_workspace_path()
        if active:
            return active
    except Exception:
        pass  # registry unavailable — fall through to default

    # 3. Default: ./totality_memory
    return Path.cwd() / "totality_memory"


def memory_path(*parts: str) -> Path:
    return get_memory_root().joinpath(*parts)


DOMAINS = [
    "decisions",
    "risks",
    "requirements",
    "ideas",
    "questions",
    "meetings",
    "people",
    "delivery",
    "work",
    "sessions",
    "summaries",
]

INDEX_DIR_NAME   = "index"
SCRIPTS_DIR_NAME = "scripts"

# ---------------------------------------------------------------------------
# ChromaDB
# ---------------------------------------------------------------------------

COLLECTION_NAME       = "totality_memory"
EMBEDDING_MODEL       = "all-MiniLM-L6-v2"
DEFAULT_SEARCH_LIMIT  = 8

# ---------------------------------------------------------------------------
# ID counters (simple file-based)
# ---------------------------------------------------------------------------

DOMAIN_PREFIXES: dict[str, str] = {
    "decisions":    "DEC",
    "risks":        "RISK",
    "requirements": "REQ",
    "ideas":        "IDEA",
    "questions":    "QST",
    "meetings":     "MTG",
    "people":       "PER",
    "delivery":     "DEL",
    "work":         "WORK",
    "sessions":     "SES",
    "summaries":    "SUM",
    "notes":        "NOTE",
}
