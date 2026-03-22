"""
FastAPI application for Totality AI web UI.

Routes:
  GET  /                        → serve SPA
  GET  /api/overview            → dashboard stats + recent events
  GET  /api/domain/{name}       → list all items in a memory domain
  GET  /api/item/{id}           → single item detail (raw file)
  GET  /api/search              → semantic search
  POST /api/inbox/upload        → upload file(s) to inbox
  POST /api/inbox/process       → trigger processing of all inbox files
  GET  /api/inbox/list          → list pending inbox files
  GET  /api/timeline            → activity timeline
  GET  /api/session-primer      → full session primer text
  POST /api/chat                → Claude chat (SSE streaming)
  GET  /api/git/log             → git history
  GET  /api/jira/status         → jira integration status
  POST /api/jira/sync           → trigger jira sync
  GET  /api/config              → current active workspace path
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import traceback
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import FastAPI, HTTPException, Query, UploadFile, File, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from totality.config import get_memory_root, DOMAINS

app = FastAPI(title="Totality AI", version="0.1.0", docs_url="/api/docs")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).parent / "static"


# ---------------------------------------------------------------------------
# Static SPA
# ---------------------------------------------------------------------------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


# ---------------------------------------------------------------------------
# Helper: run blocking totality calls in thread pool
# ---------------------------------------------------------------------------

async def _run(fn, *args, **kwargs):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, lambda: fn(*args, **kwargs))


def _err(msg: str, code: int = 500) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


# ---------------------------------------------------------------------------
# /api/config
# ---------------------------------------------------------------------------

@app.get("/api/config")
async def api_config():
    root = get_memory_root()
    from totality.integrations.jira_client import load_workspace_config
    ws_cfg = load_workspace_config(root)
    return {
        "memory_root": str(root),
        "jira_project": ws_cfg.project_key,
        "jira_last_sync": ws_cfg.last_sync or "never",
    }


# ---------------------------------------------------------------------------
# /api/overview — dashboard data
# ---------------------------------------------------------------------------

@app.get("/api/overview")
async def api_overview():
    root = get_memory_root()

    # Count files per domain
    domain_counts: dict[str, int] = {}
    for domain in DOMAINS:
        d = root / domain
        if d.exists():
            domain_counts[domain] = len([
                f for f in d.glob("*.md")
                if not f.name.startswith("_")
            ])
        else:
            domain_counts[domain] = 0

    # Recent timeline events
    recent_events: list[dict] = []
    try:
        from totality.intelligence.timeline import Timeline
        tl = Timeline()
        events = tl.since(days=7)
        recent_events = [
            {
                "ts":     e.timestamp,
                "type":   e.event_type,
                "domain": e.domain,
                "title":  e.title,
                "actor":  e.actor,
            }
            for e in events[-30:][::-1]
        ]
    except Exception:
        pass

    # Staleness
    stale_domains: list[str] = []
    aging_count = 0
    try:
        from totality.intelligence.timeline import detect_staleness, aging_decisions, Timeline
        tl2 = Timeline()
        stale_domains = [a.domain for a in detect_staleness(tl2)]
        aging_count   = len(aging_decisions(tl2))
    except Exception:
        pass

    # Current sprint from delivery
    sprint_info: dict = {}
    try:
        from totality.intelligence.delivery import get_current_sprint_state
        sprint_info = get_current_sprint_state() or {}
    except Exception:
        pass

    # Jira last sync
    jira_last_sync = "not configured"
    try:
        from totality.integrations.jira_client import load_workspace_config
        ws_cfg = load_workspace_config(root)
        jira_last_sync = ws_cfg.last_sync or "never"
    except Exception:
        pass

    return {
        "domain_counts":  domain_counts,
        "recent_events":  recent_events,
        "stale_domains":  stale_domains,
        "aging_count":    aging_count,
        "sprint":         sprint_info,
        "jira_last_sync": jira_last_sync,
        "memory_root":    str(root),
    }


# ---------------------------------------------------------------------------
# /api/domain/{name}
# ---------------------------------------------------------------------------

@app.get("/api/domain/{name}")
async def api_domain(name: str):
    root = get_memory_root()
    domain_dir = root / name
    if not domain_dir.exists():
        raise HTTPException(404, f"Domain '{name}' not found")

    items = []
    for path in sorted(domain_dir.glob("*.md")):
        if path.name.startswith("_"):
            continue
        try:
            import frontmatter
            post = frontmatter.load(str(path))
            meta = dict(post.metadata)
            meta["_file"]    = path.name
            meta["_domain"]  = name
            meta["_content_preview"] = post.content[:300].strip()
            items.append(meta)
        except Exception:
            items.append({"_file": path.name, "_domain": name, "title": path.stem})

    return {"domain": name, "items": items}


# ---------------------------------------------------------------------------
# /api/item/{id}
# ---------------------------------------------------------------------------

@app.get("/api/item/{item_id:path}")
async def api_item(item_id: str):
    root  = get_memory_root()
    # Search all domains
    for domain in DOMAINS:
        d = root / domain
        for path in d.glob("*.md"):
            if path.stem == item_id or path.name == item_id:
                try:
                    import frontmatter
                    post = frontmatter.load(str(path))
                    return {
                        "id":       item_id,
                        "domain":   domain,
                        "metadata": dict(post.metadata),
                        "content":  post.content,
                        "raw":      path.read_text(),
                    }
                except Exception as exc:
                    return {"id": item_id, "raw": path.read_text(), "error": str(exc)}

    raise HTTPException(404, f"Item '{item_id}' not found")


# ---------------------------------------------------------------------------
# /api/search
# ---------------------------------------------------------------------------

@app.get("/api/search")
async def api_search(
    q:      str           = Query(..., min_length=1),
    domain: Optional[str] = Query(None),
    limit:  int           = Query(10, ge=1, le=50),
):
    from totality.retrieval.search import search_memory
    results = await _run(search_memory, q, limit, domain)
    return {"query": q, "results": results}


# ---------------------------------------------------------------------------
# /api/inbox/*
# ---------------------------------------------------------------------------

@app.get("/api/inbox/list")
async def api_inbox_list():
    root    = get_memory_root()
    inbox   = root / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    files   = []
    for p in inbox.iterdir():
        if p.is_file() and not p.name.startswith(".") and p.name != "README.md":
            files.append({
                "name":     p.name,
                "size":     p.stat().st_size,
                "modified": p.stat().st_mtime,
            })
    return {"files": sorted(files, key=lambda x: -x["modified"])}


@app.post("/api/inbox/upload")
async def api_inbox_upload(files: list[UploadFile] = File(...)):
    root  = get_memory_root()
    inbox = root / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    saved = []
    for f in files:
        dest = inbox / f.filename
        content = await f.read()
        dest.write_bytes(content)
        saved.append({"name": f.filename, "size": len(content)})
    return {"saved": saved}


@app.post("/api/inbox/process")
async def api_inbox_process(background_tasks: BackgroundTasks):
    """Start processing all inbox files in the background."""
    def _process():
        from totality.intelligence.intake import process_inbox
        process_inbox(get_memory_root())

    background_tasks.add_task(_process)
    return {"status": "processing started"}


@app.post("/api/inbox/process-file")
async def api_inbox_process_file(body: dict):
    """Process a single named inbox file synchronously."""
    name = body.get("filename")
    if not name:
        raise HTTPException(400, "filename required")
    root = get_memory_root()
    path = root / "inbox" / name
    if not path.exists():
        raise HTTPException(404, f"{name} not found in inbox")
    try:
        from totality.intelligence.intake import process_inbox_file
        report = await _run(process_inbox_file, path)
        return {"status": "done", "report": report}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# /api/timeline
# ---------------------------------------------------------------------------

@app.get("/api/timeline")
async def api_timeline(days: int = Query(14), domain: Optional[str] = Query(None)):
    root = get_memory_root()
    try:
        from totality.intelligence.timeline import Timeline
        tl = Timeline()
        events = tl.since(days=int(days))
        if domain:
            events = [e for e in events if e.domain == domain]
        return {
            "events": [
                {"ts": e.timestamp, "type": e.event_type, "domain": e.domain,
                 "title": e.title, "actor": e.actor}
                for e in reversed(events)
            ]
        }
    except Exception as exc:
        return {"events": [], "error": str(exc)}


@app.get("/api/session-primer")
async def api_session_primer():
    root = get_memory_root()
    try:
        from totality.intelligence.timeline import generate_session_primer
        primer = await _run(generate_session_primer, root)
        return {"primer": primer}
    except Exception as exc:
        return {"primer": "", "error": str(exc)}


# ---------------------------------------------------------------------------
# /api/git/log
# ---------------------------------------------------------------------------

@app.get("/api/git/log")
async def api_git_log(limit: int = Query(20)):
    root = get_memory_root()
    try:
        from totality.intelligence.git_tracker import get_log
        entries = get_log(root, max_entries=limit)
        return {"entries": [e.to_dict() for e in entries]}
    except Exception as exc:
        return {"entries": [], "error": str(exc)}


# ---------------------------------------------------------------------------
# /api/jira/*
# ---------------------------------------------------------------------------

@app.get("/api/jira/status")
async def api_jira_status():
    try:
        from totality.integrations.jira_client import (
            load_global_config, load_workspace_config
        )
        g = load_global_config()
        w = load_workspace_config(get_memory_root())
        return {
            "configured":     g.is_configured(),
            "base_url":       g.base_url,
            "project_key":    w.project_key,
            "jql":            w.effective_jql(),
            "last_sync":      w.last_sync or "never",
            "tracked_issues": len(w.synced_keys),
        }
    except Exception as exc:
        return {"configured": False, "error": str(exc)}


@app.post("/api/jira/sync")
async def api_jira_sync(body: dict = {}):
    full    = body.get("full", False)
    jql     = body.get("jql")
    try:
        from totality.integrations.jira_sync import sync
        result = await _run(sync, jql, full)
        return result.to_dict()
    except Exception as exc:
        return {"error": str(exc)}


# ---------------------------------------------------------------------------
# /api/chat — streaming Claude conversation
# ---------------------------------------------------------------------------

class ChatMessage(BaseModel):
    role:    str
    content: str


class ChatRequest(BaseModel):
    messages:    list[ChatMessage]
    model:       str = "claude-sonnet-4-5"
    with_memory: bool = True


@app.post("/api/chat")
async def api_chat(req: ChatRequest):
    """
    Stream a Claude response. Sends SSE events:
      data: {"type": "text",  "text": "..."}
      data: {"type": "done"}
      data: {"type": "error", "message": "..."}
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        async def _no_key():
            yield f'data: {json.dumps({"type":"error","message":"ANTHROPIC_API_KEY not set. Add it to your environment or .env file."})}\n\n'
        return StreamingResponse(_no_key(), media_type="text/event-stream")

    # Build system prompt from session primer
    system = "You are Totality AI, an expert development lifecycle assistant. You have full access to this project's memory — decisions, risks, requirements, work items, meetings, and more."
    if req.with_memory:
        try:
            from totality.intelligence.timeline import generate_session_primer
            primer = generate_session_primer(get_memory_root())
            if primer:
                system = f"{system}\n\n---\n\n## Current Project State\n\n{primer}"
        except Exception:
            pass

    messages = [{"role": m.role, "content": m.content} for m in req.messages]

    async def _stream() -> AsyncIterator[str]:
        try:
            import anthropic as ant
            client = ant.Anthropic(api_key=api_key)

            # Build tools for memory search
            tools = [
                {
                    "name": "search_memory",
                    "description": "Search project memory semantically. Use this to find relevant decisions, risks, work items, requirements, etc.",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "query":  {"type": "string"},
                            "domain": {"type": "string", "description": "Optional: filter to a specific domain"},
                            "limit":  {"type": "integer", "default": 5},
                        },
                        "required": ["query"],
                    },
                },
            ]

            # We need to handle tool calls within the stream
            current_messages = list(messages)

            while True:
                with client.messages.stream(
                    model       = req.model,
                    max_tokens  = 4096,
                    system      = system,
                    messages    = current_messages,
                    tools       = tools,
                ) as stream:
                    tool_calls: list[dict] = []
                    full_text = ""

                    for event in stream:
                        etype = type(event).__name__

                        if etype == "RawContentBlockDeltaEvent":
                            delta = event.delta
                            dtype = type(delta).__name__
                            if dtype == "TextDelta":
                                full_text += delta.text
                                yield f'data: {json.dumps({"type": "text", "text": delta.text})}\n\n'
                            elif dtype == "InputJsonDelta":
                                # Accumulate tool input
                                if tool_calls:
                                    tool_calls[-1]["input_json"] = \
                                        tool_calls[-1].get("input_json", "") + delta.partial_json

                        elif etype == "RawContentBlockStartEvent":
                            block = event.content_block
                            btype = type(block).__name__
                            if btype == "ToolUseBlock":
                                tool_calls.append({
                                    "id":         block.id,
                                    "name":       block.name,
                                    "input_json": "",
                                })

                    stop_reason = stream.get_final_message().stop_reason

                # Handle tool calls
                if stop_reason == "tool_use" and tool_calls:
                    tool_results = []
                    for tc in tool_calls:
                        try:
                            inp = json.loads(tc["input_json"] or "{}")
                        except Exception:
                            inp = {}

                        yield f'data: {json.dumps({"type": "tool_call", "name": tc["name"], "input": inp})}\n\n'

                        try:
                            if tc["name"] == "search_memory":
                                from totality.retrieval.search import search_memory
                                results = search_memory(
                                    inp.get("query", ""),
                                    inp.get("domain"),
                                    inp.get("limit", 5),
                                )
                                tool_output = json.dumps(results, indent=2)
                            else:
                                tool_output = "Unknown tool"
                        except Exception as exc:
                            tool_output = f"Error: {exc}"

                        tool_results.append({
                            "type":       "tool_result",
                            "tool_use_id": tc["id"],
                            "content":    tool_output,
                        })

                    # Append assistant turn and tool results, continue conversation
                    current_messages.append({"role": "assistant", "content": full_text or [
                        {"type": "tool_use", "id": tc["id"], "name": tc["name"],
                         "input": json.loads(tc.get("input_json", "{}") or "{}")}
                        for tc in tool_calls
                    ]})
                    current_messages.append({"role": "user", "content": tool_results})
                else:
                    break  # end_turn or max_tokens

            yield f'data: {json.dumps({"type": "done"})}\n\n'

        except Exception as exc:
            yield f'data: {json.dumps({"type": "error", "message": str(exc)})}\n\n'

    return StreamingResponse(_stream(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no"})
