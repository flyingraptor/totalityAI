"""
Workspace registry — manage multiple projects, switch on demand.

Registry lives at ~/.totality/registry.json (global, outside any project).
Each project entry maps a short name to a memory path that can be anywhere
on the filesystem.

Resolution order for memory path:
  1. TOTALITY_MEMORY_PATH env var  (explicit override)
  2. Active workspace in ~/.totality/registry.json
  3. ./totality_memory  (default fallback)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict, field
from datetime import date
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Registry location
# ---------------------------------------------------------------------------

REGISTRY_DIR  = Path.home() / ".totality"
REGISTRY_FILE = REGISTRY_DIR / "registry.json"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class WorkspaceEntry:
    name:        str
    memory_path: str
    description: str  = ""
    created:     str  = ""

    @property
    def path(self) -> Path:
        return Path(self.memory_path).expanduser().resolve()

    @property
    def exists(self) -> bool:
        return self.path.exists()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["exists"] = self.exists
        d["active"] = False   # caller sets this
        return d


@dataclass
class Registry:
    active:   Optional[str]                  = None
    projects: dict[str, WorkspaceEntry]      = field(default_factory=dict)

    # ── persistence ───────────────────────────────────────────────────────

    @classmethod
    def load(cls) -> "Registry":
        REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
        if not REGISTRY_FILE.exists():
            return cls()
        raw  = json.loads(REGISTRY_FILE.read_text())
        reg  = cls(active=raw.get("active"))
        for name, data in raw.get("projects", {}).items():
            reg.projects[name] = WorkspaceEntry(**data)
        return reg

    def save(self) -> None:
        REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "active":   self.active,
            "projects": {k: asdict(v) for k, v in self.projects.items()},
        }
        REGISTRY_FILE.write_text(json.dumps(data, indent=2))

    # ── operations ────────────────────────────────────────────────────────

    def add(self, name: str, memory_path: str, description: str = "",
            set_active: bool = False) -> WorkspaceEntry:
        entry = WorkspaceEntry(
            name        = name,
            memory_path = str(Path(memory_path).expanduser().resolve()),
            description = description,
            created     = str(date.today()),
        )
        self.projects[name] = entry
        if set_active or self.active is None:
            self.active = name
        self.save()
        return entry

    def switch(self, name: str) -> WorkspaceEntry:
        if name not in self.projects:
            raise KeyError(f"Workspace '{name}' not found. "
                           f"Available: {', '.join(self.projects) or 'none'}")
        self.active = name
        self.save()
        return self.projects[name]

    def remove(self, name: str) -> None:
        if name not in self.projects:
            raise KeyError(f"Workspace '{name}' not found.")
        del self.projects[name]
        if self.active == name:
            self.active = next(iter(self.projects), None)
        self.save()

    def get_active(self) -> Optional[WorkspaceEntry]:
        if self.active and self.active in self.projects:
            return self.projects[self.active]
        return None

    def get(self, name: str) -> Optional[WorkspaceEntry]:
        return self.projects.get(name)

    def list_all(self) -> list[dict]:
        result = []
        for name, entry in self.projects.items():
            d = entry.to_dict()
            d["active"] = (name == self.active)
            result.append(d)
        return sorted(result, key=lambda x: (not x["active"], x["name"]))

    def rename(self, old_name: str, new_name: str) -> WorkspaceEntry:
        if old_name not in self.projects:
            raise KeyError(f"Workspace '{old_name}' not found.")
        if new_name in self.projects:
            raise ValueError(f"Workspace '{new_name}' already exists.")
        entry = self.projects.pop(old_name)
        entry.name = new_name
        self.projects[new_name] = entry
        if self.active == old_name:
            self.active = new_name
        self.save()
        return entry


# ---------------------------------------------------------------------------
# Public helpers (used by config.py)
# ---------------------------------------------------------------------------

def get_active_workspace_path() -> Optional[Path]:
    """Return the memory_path of the active workspace, or None."""
    reg = Registry.load()
    entry = reg.get_active()
    if entry:
        return entry.path
    return None


def get_active_workspace_name() -> Optional[str]:
    reg = Registry.load()
    return reg.active


def register_current_dir(name: str, description: str = "") -> WorkspaceEntry:
    """Register the current directory's totality_memory as a named workspace."""
    memory_path = Path.cwd() / "totality_memory"
    reg = Registry.load()
    return reg.add(name, str(memory_path), description=description)
