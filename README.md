# Totality AI — SAIDLC Platform

> **State-Aware Intelligent Development Lifecycle**
>
> Nothing important is lost. Decisions remain traceable. Risks are continuously visible.
> Delivery state is always known. Context is always accessible.

---

## What Is This?

Totality AI is a **persistent reasoning platform** for software development.  
It captures and maintains the total state of your project — decisions, risks,
requirements, work, people, meetings — and makes it accessible to LLMs via an
MCP server so they can reason with complete context across every session.

Unlike a note system or a simple RAG tool, Totality AI is:

- A **Software Development Lifecycle platform** — covering planning through delivery
- A **persistent memory layer** — state survives across sessions, tools, and team members
- An **LLM execution layer** — Claude/GPT-4 in Cursor can read and write your memory

---

## Architecture

```
totality_memory/           ← Markdown files (source of truth)
  decisions/               ← Architectural and product decisions
  risks/                   ← Project risks with mitigations
  requirements/            ← Raw and refined requirements
  ideas/                   ← Captured ideas awaiting evaluation
  questions/               ← Open questions
  meetings/                ← Processed meeting transcripts
  people/                  ← Stakeholders and team members
  delivery/                ← Sprint state and delivery milestones
  work/                    ← User stories, tasks, bugs
  sessions/                ← Session logs
  summaries/               ← Period summaries
  index/                   ← ChromaDB vector index (auto-managed)

totality/                  ← Python package
  config.py                ← Paths and settings
  models.py                ← Pydantic domain models
  ingestion/               ← Markdown parser + ChromaDB indexer
  retrieval/               ← Semantic search
  intelligence/            ← Contradiction detection, meeting AI, delivery assessment
  mcp_server/              ← MCP server (tool interface for LLMs)

scripts/                   ← CLI tools
  setup_memory.py          ← Initialise directory structure
  ingest.py                ← Index files into vector DB
  query.py                 ← CLI semantic search
  process_meeting.py       ← Extract knowledge from transcripts
```

---

## Quick Start

### 1. Install

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
```

> **Python 3.11+ required.**  
> First run downloads the `all-MiniLM-L6-v2` embedding model (~80 MB, cached after first use). No API key needed.

### 2. Initialise Memory

```bash
python scripts/setup_memory.py
# or
totality-setup
```

This creates all domain folders and installs starter templates under `./totality_memory/`.

To use a different location:

```bash
TOTALITY_MEMORY_PATH=/path/to/my_project/memory totality-setup
```

### 3. Add Your First Items

Copy a template and fill it in:

```bash
cp totality_memory/decisions/_template.md totality_memory/decisions/DEC-001.md
# edit DEC-001.md …
```

### 4. Index into Vector DB

```bash
python scripts/ingest.py
# or
totality-ingest
```

Ingestion is incremental — only changed files are re-indexed.

```bash
totality-ingest --force        # re-index everything
totality-ingest --domain risks # index one domain
totality-ingest --stats        # show collection stats after
```

### 5. Search

```bash
python scripts/query.py "what database did we choose?"
totality-query "open risks" --domain risks
totality-query --id DEC-001 --full
```

### 6. Drop Documents in the Inbox

Drop **any document** into `totality_memory/inbox/` and the system will automatically:
1. Detect what kind of document it is
2. Extract every decision, risk, requirement, work item, question, and idea
3. Create properly structured files in the right memory domains
4. Auto-index everything into the vector DB
5. Archive the source file to `inbox/processed/`

```bash
# Copy any document into the inbox
cp my_meeting_notes.txt totality_memory/inbox/
cp claude_conversation.md totality_memory/inbox/
cp jira_sprint_export.csv totality_memory/inbox/

# Process everything
totality-intake

# Preview without creating files
totality-intake --dry-run

# Process a single file (no need to copy first)
totality-intake --file /path/to/my_doc.md

# Pipe stdin directly
echo "We decided to use Redis for caching" | totality-intake --stdin
```

**Git-powered inbox** — the `totality_memory/` folder is its own git repo.
Every intake run creates a commit. Re-submitted documents are diff-processed
(only new/changed sections are extracted, preventing duplicate memory items).
The full git history is queryable via `get_memory_git_log` and `get_item_history`.

**Supported document types:**

| Type | Auto-detected from |
|------|--------------------|
| LLM conversation | `Human:` / `Assistant:` / `Claude:` turn patterns |
| Meeting transcript | Speaker patterns, "Attendees:", "Action items:" |
| Jira export | Issue keys (PROJ-123), "Story Points:", CSV format |
| Requirements doc | "shall / must / should", "As a user I want to..." |
| Architecture ADR | ADR heading structure (Context / Decision / Consequences) |
| Personal notes | First-person language, freeform thinking |

### 7. View Temporal Context (Session Primer)

```bash
# Print the full session primer — paste into Claude at session start
totality-query --primer

# View timeline of recent changes
totality-timeline
totality-timeline --days 7 --domain decisions
totality-timeline --stale      # show areas with no recent activity
totality-timeline --aging      # show decisions still "proposed" for too long
```

### 6. Process a Meeting

```bash
python scripts/process_meeting.py my_meeting.txt --title "Sprint Planning" --date 2026-03-22
# or pipe stdin
cat transcript.txt | python scripts/process_meeting.py - --title "Architecture Review"4
```

Extracted decisions, risks, action items, questions, and stakeholder signals are saved to
`totality_memory/meetings/` and auto-indexed.

---

## Register the MCP Server in Cursor

Add the following to your Cursor MCP configuration
(`.cursor/mcp.json` or Cursor → Settings → MCP Servers):

```json
{
  "mcpServers": {
    "totality-ai": {
      "command": "/absolute/path/to/your/project/.venv/bin/python",
      "args": ["-m", "totality.mcp_server.server"],
      "cwd": "/absolute/path/to/your/project",
      "env": {
        "TOTALITY_MEMORY_PATH": "/absolute/path/to/your/project/totality_memory"
      }
    }
  }
}
```

Replace `/absolute/path/to/your/project` with your actual project path.
For this repo: `/home/flyingalien/Repositories/totalityAI`

After registering, restart Cursor. The LLM will now have access to all Totality tools.

---

## MCP Tools Reference

### Retrieval

| Tool | Description |
|------|-------------|
| `search_memory(query, n_results?, domain?)` | Semantic search across all memory |
| `get_by_type(domain, limit?)` | List all items in a domain |
| `get_by_id(id)` | Fetch full content of item by ID |

### Write

| Tool | Description |
|------|-------------|
| `add_decision(title, context, decision, reasoning, ...)` | Record a decision (auto-checks contradictions) |
| `add_risk(title, description, impact, probability, ...)` | Record a risk |
| `add_work_item(title, type, description, ...)` | Add a user story, task, or bug |
| `add_note(domain, title, content, ...)` | Capture a quick note, idea, or question |

### Delivery Intelligence

| Tool | Description |
|------|-------------|
| `get_current_state()` | Current sprint: goal, dates, velocity, blockers |
| `list_blockers()` | All open blockers across work items |
| `assess_delivery_readiness(feature)` | RED/AMBER/GREEN verdict with score and evidence |

### People Context

| Tool | Description |
|------|-------------|
| `get_people()` | All people/stakeholders in memory |
| `get_stakeholder_signals(person?)` | Signals extracted from meeting notes |

### Inbox / Intake

| Tool | Description |
|------|-------------|
| `inspect_inbox()` | List files in the inbox with detected type and preview |
| `process_inbox(dry_run?)` | Process all inbox files — auto-classify and extract into memory |
| `process_document(content, filename?, doc_type?, dry_run?)` | Extract knowledge from any text pasted directly |

### Git / History

| Tool | Description |
|------|-------------|
| `get_memory_git_log(n?, domain?, since?)` | Git commit log of all memory changes |
| `get_item_history(item_id)` | Full evolution of a specific item (DEC-001, RISK-002…) |
| `get_diff_since(since)` | What changed in memory since a date, commit, or "1 week ago" |

### Intelligence

| Tool | Description |
|------|-------------|
| `detect_contradictions(title, content, domains?)` | Conflict check against existing memory |
| `process_meeting(transcript, title?, date?)` | Extract and store knowledge from a transcript |
| `get_memory_stats()` | Item counts per domain |

### Temporal Intelligence

| Tool | Description |
|------|-------------|
| `get_session_primer(days?)` | **Call first in every session.** Returns the full temporal context: what changed, current sprint, open risks, blockers, aging decisions, stale areas |
| `get_timeline(days?, domain?)` | Chronological event log — every create/update/process action |
| `get_recent_changes(days?, domain?)` | Items changed recently, grouped by recency band (today / this week / this month) |

---

## Memory Domain Reference

### `decisions/` — Architectural and Product Decisions

Fields: `id`, `title`, `date`, `status`, `confidence`, `tags`, `related_decisions`, `related_risks`

Statuses: `proposed → accepted → superseded | rejected`

### `risks/` — Project Risks

Fields: `id`, `title`, `date`, `status`, `impact`, `probability`, `tags`

Statuses: `open → mitigated | accepted | closed`

### `requirements/` — Requirements

Fields: `id`, `title`, `date`, `priority` (must/should/could/wont), `status`

### `work/` — Work Items

Fields: `id`, `title`, `date`, `type` (epic/story/task/bug/spike),
`status` (backlog/ready/in_progress/blocked/done), `priority`, `assignee`, `sprint`, `story_points`

### `meetings/` — Meeting Notes

Auto-populated by `process_meeting`. Contains decisions, risks, action items, open questions,
and stakeholder signals extracted from transcripts.

### `delivery/current_sprint.md` — Live Sprint State

The single source of truth for current sprint: goal, dates, velocity, capacity, blockers, readiness.

---

## SAIDLC Flow

```
Discovery ──────→ requirements/        Capture raw and refined requirements
Planning  ──────→ work/               Break down into epics, stories, tasks
Design    ──────→ decisions/          Record architecture and product decisions
Build     ──────→ work/ + sessions/   Track progress, log sessions
Risks     ──────→ risks/              Continuously log and mitigate risks
Meetings  ──────→ meetings/           Process every transcript into memory
Delivery  ──────→ delivery/           Sprint state, blockers, readiness
Feedback  ──────→ summaries/ + ideas/ Capture retrospective insights
```

---

## Multi-Project Workspaces

The workspace registry lives at `~/.totality/registry.json` — **global**, outside any project.
Each project has a name and a memory path that can be anywhere on your filesystem.

```bash
# Register a project (memory can be anywhere)
totality-workspace add my-api     /data/projects/my-api/totality_memory
totality-workspace add client-x   /home/user/client-x/memory  --description "Client X"
totality-workspace add side-proj  .                             # uses ./totality_memory

# Register AND initialise in one step
totality-workspace init my-new-project /data/projects/my-new-project

# List all projects
totality-workspace list

# Switch active project
totality-workspace switch client-x

# Show which project is active
totality-workspace current

# Print the active memory path (useful in scripts)
export TOTALITY_MEMORY_PATH=$(totality-workspace path)
```

After switching, **all commands automatically use the new project** — `totality-intake`,
`totality-query`, `totality-timeline`, and all MCP tools.

**Priority order:**
1. `TOTALITY_MEMORY_PATH` env var (explicit override)
2. Active workspace in `~/.totality/registry.json`
3. `./totality_memory` (default fallback)

### Via MCP (ask Claude to switch mid-conversation)

| Tool | Description |
|------|-------------|
| `list_workspaces()` | Show all registered projects |
| `switch_workspace(name)` | Switch to a different project |
| `get_current_workspace()` | Show which project is active |

---

## Jira Integration

Totality AI can connect to your Jira instance (Cloud or Server/Data Center), automatically
fetch issues, convert them to structured memory files, and commit everything to git.

### Setup

```bash
# 1. Set Jira credentials (stored in ~/.totality/jira_config.json)
totality-jira configure

# 2. Configure the workspace project / JQL
totality-jira setup --project MYPROJ --interval 30

# 3. Verify the connection
totality-jira test
```

### Syncing

```bash
# Incremental sync (only issues changed since last sync)
totality-jira sync

# Full sync (re-fetch everything)
totality-jira sync --full

# Custom JQL override
totality-jira sync --jql "project = MYPROJ AND sprint in openSprints()"

# Fetch a single issue immediately
totality-jira fetch MYPROJ-123

# Watch mode: sync every N minutes in the background
totality-jira watch --interval 15

# Show current sync status
totality-jira status
```

### What gets created

Each Jira issue becomes a **work item** (`totality_memory/work/PROJ-123.md`) with:

- Full description converted from Atlassian Document Format (ADF) to Markdown
- Acceptance criteria extracted from the description or a custom field
- Status, priority, story points, sprint, assignee, epic link
- A direct `jira_url` link back to the issue
- The issue is **automatically ingested** into the vector index
- A **git commit** is created: `jira-sync: N new, N updated`

### MCP tools for Jira

| Tool | Description |
|------|-------------|
| `sync_jira` | Sync all issues matching the workspace JQL |
| `fetch_jira_issue` | Fetch a single issue by key (e.g. `PROJ-123`) |
| `jira_status` | Show configuration and last-sync info |

Claude can call `sync_jira` directly in a conversation to pull the latest sprint state.

### Supported Jira fields

| Field | Notes |
|-------|-------|
| Summary | → `title` |
| Description | ADF → Markdown |
| Issue type | story / task / bug / epic / spike |
| Status | Normalised to backlog / ready / in\_progress / done / blocked |
| Priority | high / medium / low |
| Assignee, Reporter | |
| Story points | `story_points`, `customfield_10016`, or configured custom field |
| Sprint | Extracted from sprint custom fields |
| Epic link | |
| Labels, Components | Stored as `tags` |
| Acceptance criteria | From a configured custom field or extracted from description |

### Jira Cloud vs Server

| Feature | Cloud | Server / Data Center |
|---------|-------|----------------------|
| Auth | Email + API token | PAT or Basic |
| Description format | ADF (auto-converted) | Plain text / wiki markup |
| Story points field | `customfield_10016` | Configure with `--sp-field` |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `TOTALITY_MEMORY_PATH` | `./totality_memory` | Override the memory root path |

Jira credentials are stored separately in `~/.totality/jira_config.json` (not in memory, not committed).

---

## `.gitignore` Recommendations

```gitignore
totality_memory/index/chroma/    # Vector DB data (large, rebuild with ingest)
totality_memory/index/.ingest_state.json
totality_memory/index/.counters.json
__pycache__/
*.pyc
.venv/
```

The markdown files in `totality_memory/` **should** be committed — they are the source of truth.

---

## Design Principles

- **Local-first** — no cloud services, no API keys for core functionality
- **File-based** — every item is a human-readable markdown file
- **LLM-native** — designed to be the memory of an AI assistant
- **Portable** — the entire memory travels with your project directory
- **Extensible** — add new domains by creating a folder and a template
