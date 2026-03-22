"""
Jira REST API client.

Supports:
  - Jira Cloud  (https://your-domain.atlassian.net)  — API token auth
  - Jira Server / Data Center                         — Personal Access Token

Config is loaded from ~/.totality/jira_config.json
Workspace-level overrides in totality_memory/index/.jira_workspace.json
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional
from datetime import datetime

import httpx

from totality.workspace import REGISTRY_DIR

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

GLOBAL_CONFIG_FILE = REGISTRY_DIR / "jira_config.json"


@dataclass
class JiraConfig:
    base_url:   str         = ""          # https://company.atlassian.net
    auth_type:  str         = "api_token" # api_token | pat | basic
    email:      str         = ""          # for api_token auth
    api_token:  str         = ""          # API token or PAT
    password:   str         = ""          # for basic auth (server)
    username:   str         = ""          # for basic auth (server)
    verify_ssl: bool        = True

    def is_configured(self) -> bool:
        return bool(self.base_url) and bool(self.api_token or self.password)

    def auth(self) -> tuple[str, str]:
        if self.auth_type in ("api_token",):
            return (self.email, self.api_token)
        return (self.username or self.email, self.api_token or self.password)

    def to_dict(self) -> dict:
        d = asdict(self)
        # Never serialise secrets to dict (only to the config file directly)
        d["api_token"] = "***" if self.api_token else ""
        d["password"]  = "***" if self.password  else ""
        return d


@dataclass
class JiraWorkspaceConfig:
    """Per-workspace Jira settings, stored inside the memory folder."""
    project_key:             str       = ""
    jql:                     str       = ""    # custom JQL override
    story_points_field:      str       = "story_points"
    acceptance_criteria_field: str     = ""    # custom field name if used
    sync_interval_minutes:   int       = 30
    last_sync:               str       = ""    # ISO datetime of last successful sync
    synced_keys:             list[str] = field(default_factory=list)  # all Jira keys ever synced

    def effective_jql(self) -> str:
        if self.jql:
            return self.jql
        if self.project_key:
            return f"project = {self.project_key} ORDER BY updated DESC"
        return "ORDER BY updated DESC"

    def incremental_jql(self) -> str:
        base = self.effective_jql()
        if self.last_sync:
            ts = self.last_sync[:16].replace("T", " ")  # YYYY-MM-DD HH:MM
            clause = f'updated >= "{ts}"'
            if "WHERE" in base.upper() or " AND " in base.upper():
                return f"{base} AND {clause}"
            jql_lower = base.lower()
            if "order by" in jql_lower:
                pos = jql_lower.index("order by")
                return f"{base[:pos].strip()} AND {clause} {base[pos:]}"
            return f"{base} AND {clause}"
        return base


def load_global_config() -> JiraConfig:
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    if not GLOBAL_CONFIG_FILE.exists():
        return JiraConfig()
    raw = json.loads(GLOBAL_CONFIG_FILE.read_text())
    return JiraConfig(**{k: v for k, v in raw.items() if k in JiraConfig.__dataclass_fields__})


def save_global_config(cfg: JiraConfig) -> None:
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    GLOBAL_CONFIG_FILE.write_text(json.dumps(asdict(cfg), indent=2))


def load_workspace_config(memory_root: Path) -> JiraWorkspaceConfig:
    path = memory_root / "index" / ".jira_workspace.json"
    if not path.exists():
        return JiraWorkspaceConfig()
    raw = json.loads(path.read_text())
    return JiraWorkspaceConfig(**{k: v for k, v in raw.items() if k in JiraWorkspaceConfig.__dataclass_fields__})


def save_workspace_config(memory_root: Path, cfg: JiraWorkspaceConfig) -> None:
    path = memory_root / "index" / ".jira_workspace.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2))


# ---------------------------------------------------------------------------
# ADF (Atlassian Document Format) → Markdown converter
# ---------------------------------------------------------------------------

def _adf_node_to_md(node: Any, depth: int = 0) -> str:
    if not isinstance(node, dict):
        return str(node) if node else ""

    ntype   = node.get("type", "")
    content = node.get("content", [])
    text    = node.get("text", "")
    attrs   = node.get("attrs", {})
    marks   = node.get("marks", [])

    # ── Leaf: text ──────────────────────────────────────────────────────
    if ntype == "text":
        result = text
        for mark in marks:
            mt = mark.get("type", "")
            if mt == "strong":         result = f"**{result}**"
            elif mt == "em":           result = f"_{result}_"
            elif mt == "code":         result = f"`{result}`"
            elif mt == "strike":       result = f"~~{result}~~"
            elif mt == "underline":    pass  # no MD equivalent
            elif mt == "link":
                href = mark.get("attrs", {}).get("href", "")
                result = f"[{result}]({href})"
        return result

    # ── Inline ──────────────────────────────────────────────────────────
    if ntype == "hardBreak":   return "\n"
    if ntype == "mention":     return f"@{attrs.get('text', attrs.get('id',''))}"
    if ntype == "emoji":       return attrs.get("text", attrs.get("shortName", ""))
    if ntype == "inlineCard":  return attrs.get("url", "")

    # ── Block: join children ─────────────────────────────────────────────
    children = "".join(_adf_node_to_md(c, depth) for c in content)

    if ntype == "doc":          return children
    if ntype == "paragraph":    return children.strip() + "\n\n"
    if ntype == "blockquote":   return "\n".join(f"> {l}" for l in children.splitlines()) + "\n\n"
    if ntype == "rule":         return "---\n\n"

    if ntype == "heading":
        lvl = attrs.get("level", 1)
        return f"{'#' * lvl} {children.strip()}\n\n"

    if ntype == "codeBlock":
        lang = attrs.get("language", "")
        return f"```{lang}\n{children.strip()}\n```\n\n"

    if ntype in ("bulletList", "orderedList"):
        lines = []
        for i, item in enumerate(content, 1):
            item_text = "".join(_adf_node_to_md(c, depth + 1) for c in item.get("content", []))
            item_text = item_text.strip()
            prefix = f"{i}." if ntype == "orderedList" else "-"
            indent = "  " * depth
            lines.append(f"{indent}{prefix} {item_text}")
        return "\n".join(lines) + "\n\n"

    if ntype == "listItem":
        return children

    if ntype == "table":
        rows = content
        if not rows:
            return ""
        md_rows = []
        for ri, row in enumerate(rows):
            cells = []
            for cell in row.get("content", []):
                cell_text = "".join(_adf_node_to_md(c, 0) for c in cell.get("content", []))
                cells.append(cell_text.strip().replace("\n", " "))
            md_rows.append("| " + " | ".join(cells) + " |")
            if ri == 0:
                md_rows.append("| " + " | ".join(["---"] * len(cells)) + " |")
        return "\n".join(md_rows) + "\n\n"

    if ntype in ("tableRow", "tableCell", "tableHeader"):
        return children

    if ntype == "expand":
        title = attrs.get("title", "Details")
        return f"**{title}**\n{children}"

    # Fallback
    return children


def adf_to_markdown(adf: Any) -> str:
    """Convert Atlassian Document Format JSON to Markdown."""
    if not adf:
        return ""
    if isinstance(adf, str):
        # Plain text or wiki markup (Jira Server)
        return adf
    return _adf_node_to_md(adf).strip()


# ---------------------------------------------------------------------------
# REST API client
# ---------------------------------------------------------------------------

class JiraClient:
    """
    Thin Jira REST API client.
    All requests go through _get() / _post() with automatic auth and error handling.
    """

    API_V3  = "/rest/api/3"
    AGILE   = "/rest/agile/1.0"

    def __init__(self, cfg: JiraConfig) -> None:
        self.cfg     = cfg
        self.base    = cfg.base_url.rstrip("/")
        self._client = httpx.Client(
            auth    = cfg.auth(),
            timeout = 30,
            verify  = cfg.verify_ssl,
            headers = {
                "Accept":       "application/json",
                "Content-Type": "application/json",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "JiraClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    # ── Core HTTP ──────────────────────────────────────────────────────────

    def _get(self, path: str, params: Optional[dict] = None) -> Any:
        url = self.base + path
        resp = self._client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()

    # ── Project / board discovery ──────────────────────────────────────────

    def list_projects(self) -> list[dict]:
        data = self._get(f"{self.API_V3}/project/search", {"maxResults": 100})
        return data.get("values", data) if isinstance(data, dict) else data

    def get_project(self, key: str) -> dict:
        return self._get(f"{self.API_V3}/project/{key}")

    def list_boards(self, project_key: str) -> list[dict]:
        data = self._get(f"{self.AGILE}/board", {"projectKeyOrId": project_key, "maxResults": 50})
        return data.get("values", [])

    def get_active_sprint(self, board_id: int) -> Optional[dict]:
        data = self._get(f"{self.AGILE}/board/{board_id}/sprint", {"state": "active"})
        values = data.get("values", [])
        return values[0] if values else None

    # ── Issue search & fetch ───────────────────────────────────────────────

    def search(
        self,
        jql:         str,
        max_results: int  = 100,
        start_at:    int  = 0,
        fields:      Optional[list[str]] = None,
    ) -> dict:
        params: dict[str, Any] = {
            "jql":        jql,
            "maxResults": max_results,
            "startAt":    start_at,
            "fields":     fields or [
                "summary", "description", "issuetype", "status", "priority",
                "assignee", "reporter", "labels", "components",
                "story_points", "customfield_10016", "customfield_10028",
                "customfield_10014",  # epic link
                "customfield_10020",  # sprint
                "parent", "subtasks", "comment", "created", "updated",
                "fixVersions", "duedate", "timeestimate",
            ],
        }
        return self._get(f"{self.API_V3}/search", params)

    def search_all(self, jql: str, batch_size: int = 100) -> list[dict]:
        """Fetch all matching issues, handling pagination."""
        issues: list[dict] = []
        start  = 0
        while True:
            data  = self.search(jql, max_results=batch_size, start_at=start)
            batch = data.get("issues", [])
            issues.extend(batch)
            total = data.get("total", 0)
            start += len(batch)
            if start >= total or not batch:
                break
        return issues

    def get_issue(self, key: str) -> dict:
        return self._get(f"{self.API_V3}/issue/{key}")

    # ── Field helpers ──────────────────────────────────────────────────────

    def get_story_points(self, fields: dict, custom_field: str = "story_points") -> Optional[int]:
        """Try multiple common field names for story points."""
        for fname in (custom_field, "story_points", "customfield_10016", "customfield_10028"):
            val = fields.get(fname)
            if val is not None:
                try:
                    return int(float(val))
                except (TypeError, ValueError):
                    pass
        return None

    def get_sprint_name(self, fields: dict) -> str:
        """Extract sprint name from sprint custom fields."""
        for fname in ("customfield_10020", "sprint", "customfield_10016"):
            val = fields.get(fname)
            if val is None:
                continue
            if isinstance(val, list) and val:
                item = val[-1]  # most recent sprint
                if isinstance(item, dict):
                    return item.get("name", "")
                if isinstance(item, str):
                    # Parse "com.atlassian.greenhopper.service.sprint.Sprint@xxx[name=Sprint 5,...]"
                    m = re.search(r"name=([^,\]]+)", item)
                    return m.group(1) if m else item
            if isinstance(val, dict):
                return val.get("name", "")
        return ""

    def get_epic_link(self, fields: dict) -> str:
        for fname in ("customfield_10014", "customfield_10008", "epic"):
            val = fields.get(fname)
            if val:
                if isinstance(val, dict):
                    return val.get("key", val.get("name", ""))
                return str(val)
        parent = fields.get("parent", {})
        if parent:
            ptype = parent.get("fields", {}).get("issuetype", {}).get("name", "").lower()
            if ptype == "epic":
                return parent.get("key", "")
        return ""


# ---------------------------------------------------------------------------
# Issue → IssueDoc transformation
# ---------------------------------------------------------------------------

@dataclass
class IssueDoc:
    """Normalised Jira issue ready to be written as a memory file."""
    key:                 str
    summary:             str
    issue_type:          str
    status:              str
    priority:            str
    assignee:            str
    reporter:            str
    sprint:              str
    story_points:        Optional[int]
    epic_link:           str
    labels:              list[str]
    components:          list[str]
    description_md:      str
    acceptance_criteria: str
    created:             str
    updated:             str
    url:                 str
    raw_fields:          dict = field(default_factory=dict)


_ISSUE_TYPE_NORM = {
    "story": "story", "user story": "story",
    "task": "task", "sub-task": "task", "subtask": "task",
    "bug": "bug", "defect": "bug", "error": "bug",
    "epic": "epic",
    "spike": "spike", "research": "spike", "technical task": "spike",
    "improvement": "story",
}

_STATUS_NORM = {
    "to do": "backlog", "open": "backlog", "new": "backlog", "created": "backlog",
    "in progress": "in_progress", "in development": "in_progress",
    "in review": "in_progress", "code review": "in_progress",
    "testing": "in_progress", "in testing": "in_progress",
    "done": "done", "closed": "done", "resolved": "done", "released": "done",
    "blocked": "blocked", "impediment": "blocked",
    "ready": "ready", "ready for dev": "ready", "selected for development": "ready",
    "cancelled": "cancelled", "rejected": "cancelled",
}

_PRIORITY_NORM = {
    "highest": "high", "critical": "high", "blocker": "high",
    "high": "high", "major": "high",
    "medium": "medium", "normal": "medium", "moderate": "medium",
    "low": "low", "minor": "low", "lowest": "low", "trivial": "low",
}


def issue_to_doc(issue: dict, client: JiraClient, ws_cfg: JiraWorkspaceConfig) -> IssueDoc:
    fields  = issue.get("fields", {})
    key     = issue.get("key", "")
    base    = client.base

    itype_raw = fields.get("issuetype", {}).get("name", "Task")
    status_raw = fields.get("status", {}).get("name", "To Do")
    prio_raw   = (fields.get("priority") or {}).get("name", "Medium")
    assignee   = (fields.get("assignee") or {}).get("displayName", "")
    reporter   = (fields.get("reporter") or {}).get("displayName", "")
    labels     = fields.get("labels", [])
    components = [c["name"] for c in fields.get("components", [])]

    # Description: ADF (cloud) or plain (server)
    desc_raw = fields.get("description") or ""
    desc_md  = adf_to_markdown(desc_raw) if desc_raw else ""

    # Acceptance criteria (look for a common custom field or in description)
    ac = ""
    ac_field = ws_cfg.acceptance_criteria_field
    if ac_field:
        ac = adf_to_markdown(fields.get(ac_field, "")) or ""
    if not ac:
        # Try to find "Acceptance Criteria" heading in description
        m = re.search(r"#{0,3}\s*Acceptance Criteria\s*\n([\s\S]*?)(?=\n#+|\Z)", desc_md, re.I)
        if m:
            ac = m.group(1).strip()

    return IssueDoc(
        key                 = key,
        summary             = fields.get("summary", ""),
        issue_type          = _ISSUE_TYPE_NORM.get(itype_raw.lower(), "task"),
        status              = _STATUS_NORM.get(status_raw.lower(), "backlog"),
        priority            = _PRIORITY_NORM.get(prio_raw.lower(), "medium"),
        assignee            = assignee,
        reporter            = reporter,
        sprint              = client.get_sprint_name(fields),
        story_points        = client.get_story_points(fields, ws_cfg.story_points_field),
        epic_link           = client.get_epic_link(fields),
        labels              = labels,
        components          = components,
        description_md      = desc_md,
        acceptance_criteria = ac,
        created             = (fields.get("created") or "")[:10],
        updated             = (fields.get("updated") or "")[:10],
        url                 = f"{base}/browse/{key}",
        raw_fields          = fields,
    )
