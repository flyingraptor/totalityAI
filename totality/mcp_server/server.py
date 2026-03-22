"""
Totality AI — MCP Server

Exposes the full SAIDLC memory as tools for LLMs (Claude, GPT-4, etc.)
Run with:  python -m totality.mcp_server.server
Register in Cursor MCP settings as a stdio server.
"""

from __future__ import annotations

import asyncio
import json
import traceback
from datetime import date
from pathlib import Path
from typing import Any, Optional

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from totality.config import DOMAIN_PREFIXES, get_memory_root

app = Server("totality-ai")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ok(data: Any) -> list[types.TextContent]:
    text = json.dumps(data, indent=2, default=str) if not isinstance(data, str) else data
    return [types.TextContent(type="text", text=text)]


def _err(msg: str) -> list[types.TextContent]:
    return [types.TextContent(type="text", text=f"ERROR: {msg}")]


def _next_id(domain: str) -> str:
    """Generate next sequential ID for a domain using a simple counter file."""
    prefix   = DOMAIN_PREFIXES.get(domain, domain.upper()[:4])
    root     = get_memory_root()
    counter  = root / "index" / ".counters.json"
    counter.parent.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {}
    if counter.exists():
        counts = json.loads(counter.read_text())

    n = counts.get(domain, 0) + 1
    counts[domain] = n
    counter.write_text(json.dumps(counts, indent=2))
    return f"{prefix}-{n:03d}"


def _write_markdown(domain: str, item_id: str, content: str) -> Path:
    folder = get_memory_root() / domain
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{item_id}.md"
    path.write_text(content)
    return path


def _auto_ingest(path: Path, actor: str = "llm") -> None:
    """Index a file into ChromaDB, record a timeline event, and git-commit the change."""
    try:
        from totality.ingestion.indexer import ingest_file
        ingest_file(path, force=True)
    except Exception:
        pass  # ingestion failure should not break write tools

    # Auto-commit every LLM write to git so all memory changes are tracked
    try:
        from totality.config import get_memory_root
        from totality.intelligence.git_tracker import ensure_repo, stage_and_commit
        root = get_memory_root()
        ensure_repo(root)
        domain = path.parent.name
        fname  = path.name
        msg    = f"memory({domain}): {fname} saved by {actor}"
        stage_and_commit(root, msg)
    except Exception:
        pass  # git failure should never break write tools


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: list[types.Tool] = [

    # ── Retrieval ────────────────────────────────────────────────────────────
    types.Tool(
        name        = "search_memory",
        description = (
            "Semantic search across all Totality AI memory. "
            "Returns the most relevant decisions, risks, requirements, work items, "
            "meetings, and more. Use this for any question about the project."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "query":     {"type": "string",  "description": "Natural language search query"},
                "n_results": {"type": "integer", "description": "Max results to return (default 8)"},
                "domain":    {
                    "type": "string",
                    "description": "Restrict to one domain: decisions | risks | requirements | "
                                   "ideas | questions | meetings | people | delivery | work | "
                                   "sessions | summaries",
                },
            },
            "required": ["query"],
        },
    ),

    types.Tool(
        name        = "get_by_type",
        description = "List all items of a specific type / domain.",
        inputSchema = {
            "type": "object",
            "properties": {
                "domain": {
                    "type":        "string",
                    "description": "Domain name: decisions | risks | requirements | work | "
                                   "meetings | people | delivery | ideas | questions",
                },
                "limit": {"type": "integer", "description": "Max items to return (default 50)"},
            },
            "required": ["domain"],
        },
    ),

    types.Tool(
        name        = "get_by_id",
        description = "Retrieve the full content of a specific memory item by its ID (e.g. DEC-001).",
        inputSchema = {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Item ID such as DEC-001 or RISK-003"},
            },
            "required": ["id"],
        },
    ),

    # ── Write ────────────────────────────────────────────────────────────────
    types.Tool(
        name        = "add_decision",
        description = (
            "Record an architectural or product decision. "
            "Automatically checks for contradictions with existing decisions."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "title":     {"type": "string", "description": "Short decision title"},
                "context":   {"type": "string", "description": "What problem / situation prompted this?"},
                "options":   {"type": "string", "description": "Options that were considered"},
                "decision":  {"type": "string", "description": "What was decided"},
                "reasoning": {"type": "string", "description": "Why this option was chosen"},
                "consequences": {"type": "string", "description": "Positive and negative consequences"},
                "status":    {
                    "type": "string",
                    "description": "proposed | accepted | superseded | rejected",
                },
                "confidence": {
                    "type": "string",
                    "description": "high | medium | low",
                },
                "tags": {
                    "type": "array", "items": {"type": "string"},
                    "description": "Relevant tags",
                },
                "related_decisions": {
                    "type": "array", "items": {"type": "string"},
                    "description": "IDs of related decisions",
                },
            },
            "required": ["title", "context", "decision", "reasoning"],
        },
    ),

    types.Tool(
        name        = "add_risk",
        description = "Record a project risk with impact, probability, and mitigation strategy.",
        inputSchema = {
            "type": "object",
            "properties": {
                "title":       {"type": "string"},
                "description": {"type": "string"},
                "impact":      {"type": "string", "description": "critical | high | medium | low"},
                "probability": {"type": "string", "description": "high | medium | low"},
                "mitigation":  {"type": "string"},
                "owner":       {"type": "string"},
                "tags":        {"type": "array", "items": {"type": "string"}},
            },
            "required": ["title", "description", "impact", "probability"],
        },
    ),

    types.Tool(
        name        = "add_work_item",
        description = "Add a user story, task, bug, or spike to the work backlog.",
        inputSchema = {
            "type": "object",
            "properties": {
                "title":       {"type": "string"},
                "type":        {"type": "string", "description": "epic | story | task | bug | spike"},
                "description": {"type": "string"},
                "priority":    {"type": "string", "description": "high | medium | low"},
                "status":      {"type": "string", "description": "backlog | ready | in_progress | blocked | done"},
                "assignee":    {"type": "string"},
                "sprint":      {"type": "string"},
                "story_points": {"type": "integer"},
                "tags":        {"type": "array", "items": {"type": "string"}},
                "blockers":    {"type": "array", "items": {"type": "string"}},
                "acceptance_criteria": {"type": "string"},
            },
            "required": ["title", "type", "description"],
        },
    ),

    types.Tool(
        name        = "add_note",
        description = (
            "Quickly capture a note, idea, question, or requirement. "
            "Use domain to route to the correct memory folder."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "domain":  {
                    "type":        "string",
                    "description": "ideas | questions | requirements | sessions | summaries | notes",
                },
                "title":   {"type": "string"},
                "content": {"type": "string"},
                "tags":    {"type": "array", "items": {"type": "string"}},
            },
            "required": ["domain", "title", "content"],
        },
    ),

    # ── Delivery Intelligence ─────────────────────────────────────────────
    types.Tool(
        name        = "get_current_state",
        description = "Return the current sprint state: goal, dates, velocity, blockers, readiness.",
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    types.Tool(
        name        = "list_blockers",
        description = "List all open blockers across work items.",
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    types.Tool(
        name        = "assess_delivery_readiness",
        description = (
            "Assess whether a feature or epic is ready to deliver. "
            "Analyses related decisions, open risks, blockers, and incomplete work. "
            "Returns a readiness score (0–100%) and RED/AMBER/GREEN verdict."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "feature": {"type": "string", "description": "Feature or epic name / description"},
            },
            "required": ["feature"],
        },
    ),

    # ── People Context ───────────────────────────────────────────────────
    types.Tool(
        name        = "get_people",
        description = "Return all people/stakeholders tracked in memory with their roles and goals.",
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    types.Tool(
        name        = "get_stakeholder_signals",
        description = (
            "Extract stakeholder signals from meeting notes — concerns, preferences, "
            "approvals, blockers expressed by specific people."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "person": {"type": "string", "description": "Optional: filter by person name"},
            },
            "required": [],
        },
    ),

    # ── Intelligence ─────────────────────────────────────────────────────
    types.Tool(
        name        = "detect_contradictions",
        description = (
            "Check whether a proposed decision or statement contradicts existing memory. "
            "Returns a list of potentially conflicting items with similarity scores."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "title":   {"type": "string"},
                "content": {"type": "string"},
                "domains": {
                    "type":  "array",
                    "items": {"type": "string"},
                    "description": "Domains to check (default: decisions, risks, requirements)",
                },
            },
            "required": ["title", "content"],
        },
    ),

    types.Tool(
        name        = "process_meeting",
        description = (
            "Extract structured knowledge from a raw meeting transcript. "
            "Returns decisions, risks, action items, questions, and stakeholder signals. "
            "Saves the processed meeting to memory."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "transcript": {"type": "string", "description": "Full meeting transcript text"},
                "title":      {"type": "string", "description": "Meeting title"},
                "date":       {"type": "string", "description": "Meeting date (YYYY-MM-DD)"},
            },
            "required": ["transcript"],
        },
    ),

    types.Tool(
        name        = "get_memory_stats",
        description = "Return item counts per domain and index health summary.",
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    # ── Jira integration ──────────────────────────────────────────────────
    types.Tool(
        name        = "sync_jira",
        description = (
            "Fetch issues from Jira and automatically create/update work items in memory. "
            "Uses the workspace JQL configuration. Runs incremental sync by default "
            "(only issues changed since last sync). Commits changes to git automatically. "
            "Returns a summary of what was created and updated."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "jql":     {"type": "string",  "description": "Custom JQL to override workspace default"},
                "full":    {"type": "boolean", "description": "Full sync — ignore last-sync timestamp"},
                "dry_run": {"type": "boolean", "description": "Preview without writing files"},
            },
            "required": [],
        },
    ),

    types.Tool(
        name        = "fetch_jira_issue",
        description = "Fetch a single Jira issue by key and store it in memory immediately.",
        inputSchema = {
            "type": "object",
            "properties": {
                "issue_key": {"type": "string", "description": "Jira issue key, e.g. PROJ-123"},
                "dry_run":   {"type": "boolean"},
            },
            "required": ["issue_key"],
        },
    ),

    types.Tool(
        name        = "jira_status",
        description = "Return Jira integration status: configuration, last sync time, number of tracked issues.",
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    # ── Git / History ─────────────────────────────────────────────────────
    types.Tool(
        name        = "get_memory_git_log",
        description = (
            "Return the git commit history of the memory repository. "
            "Every intake run, every manual edit, and every decision update is committed. "
            "Optionally filter to a specific domain folder or file."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "n":      {"type": "integer", "description": "Number of commits to return (default 20)"},
                "domain": {"type": "string",  "description": "Restrict to a domain folder (e.g. 'decisions')"},
                "since":  {"type": "string",  "description": "Only show commits after this date (YYYY-MM-DD)"},
            },
            "required": [],
        },
    ),

    types.Tool(
        name        = "get_item_history",
        description = (
            "Return the full evolution of a specific memory item — "
            "every version it has been through, with commit messages and diff stats. "
            "Use to answer 'how did DEC-001 change over time?'"
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "Item ID such as DEC-001, RISK-003"},
            },
            "required": ["item_id"],
        },
    ),

    types.Tool(
        name        = "get_diff_since",
        description = (
            "Show what changed in the memory since a specific date or git ref. "
            "Returns a diff stat and full diff. Use to answer 'what changed this week?'"
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "since": {
                    "type":        "string",
                    "description": "Date (YYYY-MM-DD), git ref (HEAD~5, abc1234), or relative ('1 week ago')",
                },
            },
            "required": ["since"],
        },
    ),

    # ── Workspace management ─────────────────────────────────────────────
    types.Tool(
        name        = "list_workspaces",
        description = (
            "List all registered Totality AI workspaces (projects). "
            "Shows name, memory path, description, and which one is currently active."
        ),
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    types.Tool(
        name        = "switch_workspace",
        description = (
            "Switch the active workspace to a different project. "
            "All subsequent memory operations will target the new project. "
            "Use list_workspaces first to see available project names."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Workspace name to switch to"},
            },
            "required": ["name"],
        },
    ),

    types.Tool(
        name        = "get_current_workspace",
        description = "Return the currently active workspace name and memory path.",
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    # ── Inbox / Intake ───────────────────────────────────────────────────
    types.Tool(
        name        = "process_inbox",
        description = (
            "Process all documents dropped in totality_memory/inbox/. "
            "Each file is automatically classified (LLM conversation, meeting transcript, "
            "Jira export, requirements doc, ADR, personal notes) and its knowledge is "
            "extracted into the right memory domains (decisions, risks, work, requirements, "
            "ideas, questions). Returns a report of what was created."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "dry_run": {
                    "type":        "boolean",
                    "description": "If true, show what would be extracted without creating files",
                },
            },
            "required": [],
        },
    ),

    types.Tool(
        name        = "process_document",
        description = (
            "Extract structured knowledge from any document provided as text. "
            "Automatically detects document type (LLM conversation, meeting transcript, "
            "Jira issue list, requirements, ADR, personal notes) and creates the appropriate "
            "memory entries. Returns a full extraction report."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "content": {
                    "type":        "string",
                    "description": "Full document content — paste the raw text here",
                },
                "filename": {
                    "type":        "string",
                    "description": "Optional filename hint for better type detection",
                },
                "doc_type": {
                    "type":        "string",
                    "description": "Force a document type: llm_conversation | meeting_transcript | jira_export | requirements | architecture_adr | personal_notes | generic",
                },
                "dry_run": {
                    "type":        "boolean",
                    "description": "If true, show what would be extracted without creating files",
                },
            },
            "required": ["content"],
        },
    ),

    types.Tool(
        name        = "inspect_inbox",
        description = (
            "List all files currently sitting in the inbox, with detected document type "
            "and a preview. Use this to see what's waiting to be processed."
        ),
        inputSchema = {"type": "object", "properties": {}, "required": []},
    ),

    # ── Temporal Intelligence ─────────────────────────────────────────────
    types.Tool(
        name        = "get_session_primer",
        description = (
            "CALL THIS FIRST at the start of every session. "
            "Returns the full temporal context for the project: recent changes, "
            "current sprint state, open risks, blockers, aging decisions, and stale areas. "
            "This gives you a human-like sense of time — what changed, what is urgent, "
            "what may have been forgotten."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "days": {
                    "type":        "integer",
                    "description": "How many days back to include in the context (default 14)",
                },
            },
            "required": [],
        },
    ),

    types.Tool(
        name        = "get_timeline",
        description = (
            "Return a chronological log of all memory changes: "
            "files created, updated, meetings processed, decisions recorded. "
            "Useful for understanding the project's evolution over time."
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "days":   {"type": "integer", "description": "Look back N days (default 30)"},
                "domain": {"type": "string",  "description": "Filter to one domain"},
            },
            "required": [],
        },
    ),

    types.Tool(
        name        = "get_recent_changes",
        description = (
            "Return items that were created or updated recently, "
            "ordered newest-first. Use to answer 'what changed since last time?'"
        ),
        inputSchema = {
            "type": "object",
            "properties": {
                "days":   {"type": "integer", "description": "Recency window in days (default 7)"},
                "domain": {"type": "string",  "description": "Restrict to one domain"},
            },
            "required": [],
        },
    ),
]


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------

@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return TOOLS


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    try:
        return await _dispatch(name, arguments)
    except Exception as exc:
        tb = traceback.format_exc()
        return _err(f"{exc}\n\n{tb}")


async def _dispatch(name: str, args: dict) -> list[types.TextContent]:

    # ── search_memory ──────────────────────────────────────────────────────
    if name == "search_memory":
        from totality.retrieval.search import search_memory
        results = search_memory(
            query     = args["query"],
            n_results = args.get("n_results", 8),
            domain    = args.get("domain"),
        )
        return _ok([r.to_dict() for r in results])

    # ── get_by_type ────────────────────────────────────────────────────────
    if name == "get_by_type":
        from totality.retrieval.search import get_by_domain
        results = get_by_domain(args["domain"], limit=args.get("limit", 50))
        # De-duplicate by item_id, keep first chunk
        seen: set[str] = set()
        unique = []
        for r in results:
            if r.item_id not in seen:
                seen.add(r.item_id)
                unique.append(r.to_dict())
        return _ok(unique)

    # ── get_by_id ──────────────────────────────────────────────────────────
    if name == "get_by_id":
        from totality.retrieval.search import get_by_id, read_file_content
        chunks = get_by_id(args["id"])
        if not chunks:
            return _err(f"No item found with ID: {args['id']}")
        file_path = chunks[0].file_path
        content   = read_file_content(file_path) if file_path else "\n\n".join(c.text for c in chunks)
        return _ok({"id": args["id"], "file_path": file_path, "content": content})

    # ── add_decision ───────────────────────────────────────────────────────
    if name == "add_decision":
        item_id    = _next_id("decisions")
        today      = str(date.today())
        tags_raw   = args.get("tags", [])
        tags_str   = json.dumps(tags_raw)
        rel_dec    = json.dumps(args.get("related_decisions", []))

        md = f"""---
id: {item_id}
title: "{args['title']}"
date: {today}
status: {args.get('status', 'proposed')}
confidence: {args.get('confidence', 'medium')}
tags: {tags_str}
related_decisions: {rel_dec}
related_risks: []
---

## Context

{args.get('context', '')}

## Options Considered

{args.get('options', '_Not specified._')}

## Decision

{args['decision']}

## Reasoning

{args['reasoning']}

## Consequences

{args.get('consequences', '_To be determined._')}

## Evolution

| Date | Change | Reason |
|------|--------|--------|
| {today} | Initial decision recorded | — |
"""
        path = _write_markdown("decisions", item_id, md)
        _auto_ingest(path)

        # Check for contradictions
        from totality.intelligence.contradiction import check_contradictions, format_conflict_summary
        conflicts = check_contradictions(
            title   = args["title"],
            content = f"{args.get('context','')} {args['decision']} {args['reasoning']}",
        )
        result: dict[str, Any] = {
            "id":        item_id,
            "file_path": str(path),
            "status":    "created",
        }
        if conflicts:
            result["contradiction_warning"] = format_conflict_summary(conflicts)
            result["conflicts"] = [c.to_dict() for c in conflicts]
        return _ok(result)

    # ── add_risk ───────────────────────────────────────────────────────────
    if name == "add_risk":
        item_id  = _next_id("risks")
        today    = str(date.today())
        tags_str = json.dumps(args.get("tags", []))

        md = f"""---
id: {item_id}
title: "{args['title']}"
date: {today}
status: open
impact: {args.get('impact', 'medium')}
probability: {args.get('probability', 'medium')}
tags: {tags_str}
related_decisions: []
---

## Description

{args['description']}

## Impact Analysis

{args.get('impact_analysis', '_To be assessed._')}

## Mitigation Strategy

{args.get('mitigation', '_To be defined._')}

## Owner

{args.get('owner', '_Unassigned_')}

## Status Updates

| Date | Status | Notes |
|------|--------|-------|
| {today} | open | Risk recorded |
"""
        path = _write_markdown("risks", item_id, md)
        _auto_ingest(path)
        return _ok({"id": item_id, "file_path": str(path), "status": "created"})

    # ── add_work_item ──────────────────────────────────────────────────────
    if name == "add_work_item":
        item_id  = _next_id("work")
        today    = str(date.today())
        tags_str = json.dumps(args.get("tags", []))
        blockers = json.dumps(args.get("blockers", []))
        sp       = args.get("story_points", "")
        sp_str   = str(sp) if sp else "null"

        md = f"""---
id: {item_id}
title: "{args['title']}"
date: {today}
type: {args.get('type', 'task')}
status: {args.get('status', 'backlog')}
priority: {args.get('priority', 'medium')}
assignee: "{args.get('assignee', '')}"
sprint: "{args.get('sprint', '')}"
story_points: {sp_str}
tags: {tags_str}
blockers: {blockers}
dependencies: []
---

## Description

{args.get('description', '')}

## Acceptance Criteria

{args.get('acceptance_criteria', '_To be defined._')}

## Notes

_Add implementation notes here._
"""
        path = _write_markdown("work", item_id, md)
        _auto_ingest(path)
        return _ok({"id": item_id, "file_path": str(path), "status": "created"})

    # ── add_note ───────────────────────────────────────────────────────────
    if name == "add_note":
        domain   = args.get("domain", "ideas")
        item_id  = _next_id(domain)
        today    = str(date.today())
        tags_str = json.dumps(args.get("tags", []))

        md = f"""---
id: {item_id}
title: "{args.get('title', 'Untitled Note')}"
date: {today}
domain: {domain}
tags: {tags_str}
---

{args.get('content', '')}
"""
        path = _write_markdown(domain, item_id, md)
        _auto_ingest(path)
        return _ok({"id": item_id, "file_path": str(path), "status": "created"})

    # ── get_current_state ─────────────────────────────────────────────────
    if name == "get_current_state":
        from totality.intelligence.delivery import get_current_sprint_state
        return _ok(get_current_sprint_state())

    # ── list_blockers ──────────────────────────────────────────────────────
    if name == "list_blockers":
        from totality.intelligence.delivery import list_all_blockers
        return _ok(list_all_blockers())

    # ── assess_delivery_readiness ─────────────────────────────────────────
    if name == "assess_delivery_readiness":
        from totality.intelligence.delivery import assess_delivery_readiness
        report = assess_delivery_readiness(args["feature"])
        return _ok(report.to_dict())

    # ── get_people ─────────────────────────────────────────────────────────
    if name == "get_people":
        from totality.retrieval.search import get_by_domain
        people = get_by_domain("people", limit=100)
        seen: set[str] = set()
        unique = []
        for p in people:
            if p.item_id not in seen:
                seen.add(p.item_id)
                unique.append(p.to_dict())
        return _ok(unique)

    # ── get_stakeholder_signals ───────────────────────────────────────────
    if name == "get_stakeholder_signals":
        from totality.retrieval.search import search_memory
        person = args.get("person", "")
        query  = f"stakeholder signals concerns preferences {person}".strip()
        results = search_memory(query, n_results=12, domain="meetings")
        if person:
            results = [r for r in results if person.lower() in r.text.lower()]
        return _ok([r.to_dict() for r in results])

    # ── detect_contradictions ─────────────────────────────────────────────
    if name == "detect_contradictions":
        from totality.intelligence.contradiction import check_contradictions
        conflicts = check_contradictions(
            title   = args["title"],
            content = args["content"],
            domains = args.get("domains"),
        )
        return _ok({
            "contradiction_count": len(conflicts),
            "conflicts": [c.to_dict() for c in conflicts],
        })

    # ── process_meeting ───────────────────────────────────────────────────
    if name == "process_meeting":
        from totality.intelligence.meeting import extract_from_transcript, save_meeting_extract
        transcript = args["transcript"]
        title      = args.get("title", "Meeting")
        mtg_date   = args.get("date", str(date.today()))
        item_id    = _next_id("meetings")

        extract  = extract_from_transcript(transcript, title=title, meeting_date=mtg_date)
        out_path = save_meeting_extract(extract, item_id, transcript)
        _auto_ingest(out_path)

        return _ok({
            "id":          item_id,
            "file_path":   str(out_path),
            "attendees":   extract.attendees,
            "decisions":   [{"text": s.text, "speaker": s.speaker} for s in extract.decisions],
            "risks":       [{"text": s.text, "speaker": s.speaker} for s in extract.risks],
            "action_items":[{"text": s.text, "speaker": s.speaker} for s in extract.action_items],
            "open_questions":[{"text": s.text} for s in extract.open_questions],
            "stakeholder_signals":[{"text": s.text, "speaker": s.speaker} for s in extract.stakeholder_signals],
        })

    # ── get_memory_stats ──────────────────────────────────────────────────
    if name == "get_memory_stats":
        from totality.ingestion.indexer import collection_stats
        return _ok(collection_stats())

    # ── sync_jira ─────────────────────────────────────────────────────────
    if name == "sync_jira":
        from totality.integrations.jira_sync import sync
        result = sync(
            jql     = args.get("jql"),
            full    = args.get("full", False),
            dry_run = args.get("dry_run", False),
        )
        return _ok(result.to_dict())

    # ── fetch_jira_issue ──────────────────────────────────────────────────
    if name == "fetch_jira_issue":
        from totality.integrations.jira_sync import sync
        key     = args["issue_key"]
        result  = sync(jql=f"issue = {key}", dry_run=args.get("dry_run", False))
        return _ok(result.to_dict())

    # ── jira_status ───────────────────────────────────────────────────────
    if name == "jira_status":
        from totality.integrations.jira_client import (
            load_global_config, load_workspace_config
        )
        from totality.config import get_memory_root
        g = load_global_config()
        w = load_workspace_config(get_memory_root())
        return _ok({
            "configured":     g.is_configured(),
            "base_url":       g.base_url,
            "auth_type":      g.auth_type,
            "project_key":    w.project_key,
            "jql":            w.effective_jql(),
            "last_sync":      w.last_sync or "never",
            "tracked_issues": len(w.synced_keys),
            "sync_interval":  f"{w.sync_interval_minutes} minutes",
        })

    # ── get_memory_git_log ────────────────────────────────────────────────
    if name == "get_memory_git_log":
        from totality.intelligence.git_tracker import get_log, is_repo
        from totality.config import get_memory_root
        root   = get_memory_root()
        n      = args.get("n", 20)
        domain = args.get("domain")
        since  = args.get("since")
        path_filter = (root / domain) if domain else None

        if not is_repo(root):
            return _ok({"message": "Memory repo has no git history yet. Run totality-setup or totality-intake first."})

        entries = get_log(root, path=path_filter, n=n, since=since)
        return _ok({
            "commit_count": len(entries),
            "log": [e.to_dict() for e in entries],
        })

    # ── get_item_history ──────────────────────────────────────────────────
    if name == "get_item_history":
        from totality.intelligence.git_tracker import get_item_history
        from totality.config import get_memory_root
        return _ok(get_item_history(get_memory_root(), args["item_id"]))

    # ── get_diff_since ────────────────────────────────────────────────────
    if name == "get_diff_since":
        from totality.intelligence.git_tracker import get_diff_since, is_repo
        from totality.config import get_memory_root
        root = get_memory_root()
        if not is_repo(root):
            return _ok({"message": "No git history. Run totality-setup first."})
        return _ok(get_diff_since(root, args["since"]))

    # ── list_workspaces ───────────────────────────────────────────────────
    if name == "list_workspaces":
        from totality.workspace import Registry
        reg = Registry.load()
        return _ok({
            "active":     reg.active,
            "workspaces": reg.list_all(),
        })

    # ── switch_workspace ──────────────────────────────────────────────────
    if name == "switch_workspace":
        from totality.workspace import Registry
        from totality.ingestion.indexer import _collection  # reset cached collection
        import totality.ingestion.indexer as idx_mod
        reg = Registry.load()
        try:
            entry = reg.switch(args["name"])
            # Invalidate the ChromaDB collection cache so the next
            # operation re-opens the correct project's index.
            idx_mod._collection = None
            idx_mod._client     = None
            return _ok({
                "switched_to": entry.name,
                "memory_path": entry.memory_path,
                "exists":      entry.exists,
            })
        except KeyError as e:
            return _err(str(e))

    # ── get_current_workspace ─────────────────────────────────────────────
    if name == "get_current_workspace":
        import os
        from totality.workspace import Registry
        from totality.config import get_memory_root
        env = os.environ.get("TOTALITY_MEMORY_PATH")
        if env:
            return _ok({
                "source":      "TOTALITY_MEMORY_PATH env var",
                "memory_path": env,
                "active_name": None,
            })
        reg    = Registry.load()
        active = reg.get_active()
        return _ok({
            "source":      "registry" if active else "default",
            "active_name": reg.active,
            "memory_path": str(get_memory_root()),
            "description": active.description if active else "",
            "exists":      active.exists if active else True,
        })

    # ── process_inbox ─────────────────────────────────────────────────────
    if name == "process_inbox":
        from totality.intelligence.intake import process_inbox
        reports  = process_inbox(dry_run=args.get("dry_run", False))
        if not reports:
            return _ok({"message": "Inbox is empty. Drop files into totality_memory/inbox/ to process them."})
        return _ok({
            "files_processed": len(reports),
            "total_created":   sum(len(r.files_created) for r in reports),
            "reports":         [r.to_dict() for r in reports],
        })

    # ── process_document ──────────────────────────────────────────────────
    if name == "process_document":
        from totality.intelligence.intake import process_content, DocType, detect_doc_type
        content  = args["content"]
        filename = args.get("filename", "document.txt")
        dry_run  = args.get("dry_run", False)
        raw_type = args.get("doc_type")

        doc_type = DocType(raw_type) if raw_type else None
        detected = doc_type or detect_doc_type(content, filename)

        report = process_content(content, filename=filename, doc_type=detected, dry_run=dry_run)
        return _ok({
            "detected_type": detected.value,
            **report.to_dict(),
        })

    # ── inspect_inbox ─────────────────────────────────────────────────────
    if name == "inspect_inbox":
        from totality.config import get_memory_root
        from totality.intelligence.intake import detect_doc_type
        inbox = get_memory_root() / "inbox"
        SKIP  = {"README.md", ".gitkeep"}
        EXTS  = {".md", ".txt", ".csv", ".json", ".text"}
        items = []
        if inbox.exists():
            for f in sorted(inbox.iterdir()):
                if f.is_file() and f.name not in SKIP and f.suffix.lower() in EXTS:
                    try:
                        content  = f.read_text(errors="replace")
                        detected = detect_doc_type(content, f.name)
                        preview  = content[:300].replace("\n", " ")
                        items.append({
                            "filename":      f.name,
                            "size_bytes":    f.stat().st_size,
                            "detected_type": detected.value,
                            "preview":       preview,
                        })
                    except Exception as exc:
                        items.append({"filename": f.name, "error": str(exc)})
        return _ok({
            "inbox_count": len(items),
            "files":       items,
        })

    # ── get_session_primer ────────────────────────────────────────────────
    if name == "get_session_primer":
        from totality.intelligence.timeline import generate_session_primer
        days   = args.get("days", 14)
        primer = generate_session_primer(days=days)
        return _ok(primer)

    # ── get_timeline ──────────────────────────────────────────────────────
    if name == "get_timeline":
        from totality.intelligence.timeline import get_timeline
        tl     = get_timeline()
        days   = args.get("days", 30)
        domain = args.get("domain")
        events = tl.by_domain(domain, days) if domain else tl.since(days)
        return _ok({
            "days":        days,
            "domain":      domain or "all",
            "event_count": len(events),
            "events":      [e.to_dict() for e in events],
        })

    # ── get_recent_changes ────────────────────────────────────────────────
    if name == "get_recent_changes":
        from totality.intelligence.timeline import get_timeline, recency_band, RecencyBand
        tl     = get_timeline()
        days   = args.get("days", 7)
        domain = args.get("domain")
        events = tl.by_domain(domain, days) if domain else tl.since(days)

        # Group by recency band
        grouped: dict[str, list[dict]] = {
            RecencyBand.TODAY:      [],
            RecencyBand.THIS_WEEK:  [],
            RecencyBand.THIS_MONTH: [],
            RecencyBand.OLDER:      [],
        }
        for e in events:
            band = e.band
            if band in grouped:
                grouped[band].append(e.to_dict())

        return _ok({
            "days":    days,
            "domain":  domain or "all",
            "total":   len(events),
            "grouped": grouped,
        })

    return _err(f"Unknown tool: {name}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await app.run(
            read_stream,
            write_stream,
            app.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(main())
