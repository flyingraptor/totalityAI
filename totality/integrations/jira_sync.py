"""
Jira sync engine.

Fetches issues from Jira, transforms them into memory files, ingests into
ChromaDB, and commits to git. Supports full sync and incremental sync
(only changed since last run).

Main entry points:
  sync(memory_root, jql?, full?)  → SyncResult
  watch(memory_root, interval)    → runs sync in a loop (blocking)
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from totality.config import get_memory_root
from totality.integrations.jira_client import (
    JiraClient, JiraConfig, JiraWorkspaceConfig,
    IssueDoc, issue_to_doc,
    load_global_config, load_workspace_config, save_workspace_config,
)


# ---------------------------------------------------------------------------
# Sync result
# ---------------------------------------------------------------------------

@dataclass
class SyncResult:
    total_fetched:  int            = 0
    created:        list[str]      = field(default_factory=list)
    updated:        list[str]      = field(default_factory=list)
    unchanged:      int            = 0
    errors:         list[str]      = field(default_factory=list)
    commit_hash:    Optional[str]  = None
    duration_s:     float          = 0.0

    def summary(self) -> str:
        parts = [
            f"Fetched {self.total_fetched} issue(s)",
            f"{len(self.created)} created",
            f"{len(self.updated)} updated",
            f"{self.unchanged} unchanged",
        ]
        if self.errors:
            parts.append(f"{len(self.errors)} error(s)")
        if self.commit_hash:
            parts.append(f"commit {self.commit_hash}")
        return " | ".join(parts)

    def to_dict(self) -> dict:
        return {
            "total_fetched": self.total_fetched,
            "created":       self.created,
            "updated":       self.updated,
            "unchanged":     self.unchanged,
            "errors":        self.errors,
            "commit_hash":   self.commit_hash,
            "duration_s":    round(self.duration_s, 2),
            "summary":       self.summary(),
        }


# ---------------------------------------------------------------------------
# Memory file rendering
# ---------------------------------------------------------------------------

def _issue_to_markdown(doc: IssueDoc) -> str:
    tags = [doc.key]
    if doc.labels:
        tags.extend(doc.labels)
    if doc.components:
        tags.extend(doc.components)
    tags_str = json.dumps(tags)

    sp_str  = str(doc.story_points) if doc.story_points is not None else "null"
    blockers = json.dumps([])
    deps     = json.dumps([doc.epic_link] if doc.epic_link else [])

    body = f"""---
id: {doc.key}
title: "{doc.summary.replace('"', "'")}"
date: {doc.updated or doc.created}
type: {doc.issue_type}
status: {doc.status}
priority: {doc.priority}
assignee: "{doc.assignee}"
sprint: "{doc.sprint}"
story_points: {sp_str}
tags: {tags_str}
blockers: {blockers}
dependencies: {deps}
jira_url: "{doc.url}"
jira_updated: "{doc.updated}"
---

## Description

{doc.description_md or '_No description provided._'}

## Acceptance Criteria

{doc.acceptance_criteria or '_To be defined._'}

## Jira Details

| Field | Value |
|-------|-------|
| Key | [{doc.key}]({doc.url}) |
| Type | {doc.issue_type} |
| Status | {doc.status} |
| Priority | {doc.priority} |
| Assignee | {doc.assignee or '—'} |
| Reporter | {doc.reporter or '—'} |
| Sprint | {doc.sprint or '—'} |
| Epic | {doc.epic_link or '—'} |
| Created | {doc.created} |
| Last updated | {doc.updated} |
"""
    return body


# ---------------------------------------------------------------------------
# Deduplication: find existing file by Jira key
# ---------------------------------------------------------------------------

_KEY_IN_TAGS_RE = re.compile(r'"(' + r'[A-Z]{2,10}-\d{1,5}' + r')"')
_ID_FIELD_RE    = re.compile(r'^id:\s*(\S+)', re.M)


def find_existing_file(memory_root: Path, jira_key: str) -> Optional[Path]:
    """
    Scan work/ for a file whose YAML frontmatter has the Jira key in tags or as the id.
    Returns the Path if found, None otherwise.
    """
    work_dir = memory_root / "work"
    if not work_dir.exists():
        return None
    for path in work_dir.glob("*.md"):
        if path.name.startswith("_"):
            continue
        try:
            content = path.read_text()
            # Quick string search before frontmatter parse
            if jira_key in content:
                return path
        except OSError:
            pass
    return None


def get_file_jira_updated(path: Path) -> str:
    """Extract the jira_updated field from a file's frontmatter."""
    try:
        content = path.read_text()
        m = re.search(r'^jira_updated:\s*"?([^"\n]+)"?', content, re.M)
        return m.group(1).strip() if m else ""
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Core sync
# ---------------------------------------------------------------------------

def sync(
    jql:         Optional[str] = None,
    full:        bool          = False,
    memory_root: Optional[Path] = None,
    dry_run:     bool          = False,
    on_progress: Optional[callable] = None,  # callback(key, action, total)
) -> SyncResult:
    """
    Fetch Jira issues and write them into memory.

    - Incremental by default: only fetch issues updated since last sync.
    - full=True: ignore last_sync, fetch everything matching the JQL.
    - Deduplicates by Jira key: updates existing files, creates new ones.
    - Commits all changes to git after processing.
    """
    t0          = time.time()
    root        = memory_root or get_memory_root()
    result      = SyncResult()
    global_cfg  = load_global_config()
    ws_cfg      = load_workspace_config(root)
    changed_paths: list[Path] = []

    if not global_cfg.is_configured():
        result.errors.append(
            "Jira not configured. Run: totality-jira configure"
        )
        return result

    # Determine JQL
    effective_jql = jql or (ws_cfg.effective_jql() if full else ws_cfg.incremental_jql())

    try:
        with JiraClient(global_cfg) as client:
            # Fetch issues
            issues = client.search_all(effective_jql, batch_size=50)
            result.total_fetched = len(issues)

            for i, raw_issue in enumerate(issues):
                key = raw_issue.get("key", "?")
                try:
                    doc = issue_to_doc(raw_issue, client, ws_cfg)
                except Exception as exc:
                    result.errors.append(f"{key}: transform error — {exc}")
                    continue

                md = _issue_to_markdown(doc)

                # Find or create file
                existing = find_existing_file(root, key)

                if existing:
                    # Check if Jira updated date has changed
                    stored_updated = get_file_jira_updated(existing)
                    if not full and stored_updated == doc.updated:
                        result.unchanged += 1
                        if on_progress:
                            on_progress(key, "unchanged", len(issues))
                        continue
                    if not dry_run:
                        existing.write_text(md)
                    result.updated.append(f"{key}: {doc.summary[:60]}")
                    changed_paths.append(existing)
                else:
                    target = root / "work" / f"{key}.md"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not dry_run:
                        target.write_text(md)
                    result.created.append(f"{key}: {doc.summary[:60]}")
                    changed_paths.append(target)

                if on_progress:
                    on_progress(key, "updated" if existing else "created", len(issues))

        # Ingest all changed files into ChromaDB
        if not dry_run and changed_paths:
            from totality.ingestion.indexer import ingest_file
            for p in changed_paths:
                try:
                    ingest_file(p, force=True)
                except Exception as exc:
                    result.errors.append(f"ingest {p.name}: {exc}")

        # Git commit
        if not dry_run and changed_paths:
            from totality.intelligence.git_tracker import ensure_repo, stage_and_commit
            ensure_repo(root)
            n_new = len(result.created)
            n_upd = len(result.updated)
            msg   = (
                f"jira-sync: {n_new} new, {n_upd} updated\n\n"
                + "\n".join(f"  + {x}" for x in result.created[:15])
                + ("\n" if result.created else "")
                + "\n".join(f"  ~ {x}" for x in result.updated[:15])
            )
            result.commit_hash = stage_and_commit(root, msg) or "nothing to commit"

        # Update last_sync timestamp
        if not dry_run and not result.errors:
            ws_cfg.last_sync = datetime.now().isoformat(timespec="seconds")
            ws_cfg.synced_keys = list(set(
                ws_cfg.synced_keys + [x.split(":")[0] for x in result.created + result.updated]
            ))
            save_workspace_config(root, ws_cfg)

        # Record in timeline
        if not dry_run and (result.created or result.updated):
            try:
                from totality.intelligence.timeline import record_event
                record_event(
                    event_type = "ingested",
                    domain     = "work",
                    item_id    = "jira-sync",
                    title      = f"Jira sync: {result.summary()}",
                    actor      = "system",
                )
            except Exception:
                pass

    except httpx.HTTPStatusError as exc:
        result.errors.append(f"HTTP {exc.response.status_code}: {exc.response.text[:300]}")
    except httpx.ConnectError:
        result.errors.append("Cannot connect to Jira. Check your base_url and network.")
    except Exception as exc:
        result.errors.append(f"Unexpected error: {exc}")

    result.duration_s = time.time() - t0
    return result


# ---------------------------------------------------------------------------
# Watch mode
# ---------------------------------------------------------------------------

def watch(
    interval_minutes: int           = 0,   # 0 = use workspace config
    memory_root:      Optional[Path] = None,
    on_sync:          Optional[callable] = None,  # callback(SyncResult)
    stop_event:       Optional[object] = None,    # threading.Event
) -> None:
    """
    Run sync in a loop. Blocks until KeyboardInterrupt or stop_event is set.
    """
    root   = memory_root or get_memory_root()
    ws_cfg = load_workspace_config(root)
    mins   = interval_minutes or ws_cfg.sync_interval_minutes or 15

    import threading
    _stop = stop_event or threading.Event()

    while not _stop.is_set():
        result = sync(memory_root=root)
        if on_sync:
            on_sync(result)
        _stop.wait(timeout=mins * 60)
