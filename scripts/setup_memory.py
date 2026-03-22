"""
totality-setup — Initialise the totality_memory directory structure.

Creates all domain folders and installs starter templates.
Safe to re-run: existing files are never overwritten.

Usage:
    python scripts/setup_memory.py
    # or after pip install -e .
    totality-setup
"""

from __future__ import annotations

import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

console = Console()

# ---------------------------------------------------------------------------
# Template content
# ---------------------------------------------------------------------------

TEMPLATES: dict[str, str] = {

"decisions/_template.md": """\
---
id: DEC-000
title: "Decision Title"
date: YYYY-MM-DD
status: proposed        # proposed | accepted | superseded | rejected
confidence: medium      # high | medium | low
tags: []
related_decisions: []
related_risks: []
---

## Context

What situation or problem prompted this decision?

## Options Considered

### Option 1: …
Pros: …
Cons: …

### Option 2: …
Pros: …
Cons: …

## Decision

What was decided?

## Reasoning

Why was this option chosen over the alternatives?

## Consequences

**Positive:** …
**Negative / Trade-offs:** …

## Evolution

| Date | Change | Reason |
|------|--------|--------|
| YYYY-MM-DD | Initial decision recorded | — |
""",

"risks/_template.md": """\
---
id: RISK-000
title: "Risk Title"
date: YYYY-MM-DD
status: open            # open | mitigated | accepted | closed
impact: medium          # critical | high | medium | low
probability: medium     # high | medium | low
tags: []
related_decisions: []
---

## Description

Clear description of the risk and what could go wrong.

## Impact Analysis

If this risk materialises, what is the effect on delivery, quality, or the team?

## Mitigation Strategy

What actions reduce the probability or impact of this risk?

## Owner

Who is responsible for monitoring and mitigating this risk?

## Status Updates

| Date | Status | Notes |
|------|--------|-------|
| YYYY-MM-DD | open | Risk recorded |
""",

"requirements/_template.md": """\
---
id: REQ-000
title: "Requirement Title"
date: YYYY-MM-DD
priority: should        # must | should | could | wont
status: draft           # draft | refined | approved | deprecated
tags: []
dependencies: []
---

## Raw Requirement

As captured from stakeholder / discovery.

## Refined Requirement

Structured, unambiguous version.

## Acceptance Criteria

- [ ] Criterion 1
- [ ] Criterion 2

## Notes

Additional context, constraints, or open questions.
""",

"ideas/_template.md": """\
---
id: IDEA-000
title: "Idea Title"
date: YYYY-MM-DD
status: captured        # captured | exploring | accepted | rejected
tags: []
---

## Summary

Brief description of the idea.

## Potential Value

Why might this be worth pursuing?

## Open Questions

- ?
""",

"questions/_template.md": """\
---
id: QST-000
title: "Question Title"
date: YYYY-MM-DD
status: open            # open | answered | deferred
raised_by: ""
tags: []
---

## Question

Write the open question here.

## Context

Why does this question matter? What depends on the answer?

## Answer

_To be filled when resolved._

## Resolution Date

""",

"meetings/_template.md": """\
---
id: MTG-000
title: "Meeting Title"
date: YYYY-MM-DD
attendees: []
tags: []
status: processed
---

## Summary

One-paragraph summary of what was discussed and decided.

## Decisions

- **Decision 1:** …

## Risks Raised

- **Risk 1:** …

## Action Items

- [ ] Owner: action by date

## Open Questions

- ?

## Stakeholder Signals

- Person X expressed concern about …

## Raw Transcript

```
Paste or link transcript here.
```
""",

"people/_template.md": """\
---
id: PER-000
name: "Full Name"
date: YYYY-MM-DD
role: ""
team: ""
tags: []
---

## Goals

What does this person / stakeholder want to achieve?

## Constraints

Budget, time, political, or technical constraints they operate under.

## Communication Style

How do they prefer to receive information? What motivates them?

## Signals

Key signals observed across meetings and interactions:

| Date | Signal | Source |
|------|--------|--------|
| YYYY-MM-DD | … | MTG-000 |
""",

"delivery/current_sprint.md": """\
---
sprint: "Sprint N — YYYY-MM-DD to YYYY-MM-DD"
goal: "Sprint goal statement"
start_date: YYYY-MM-DD
end_date: YYYY-MM-DD
velocity: null
capacity: null
status: active          # planning | active | review | closed
---

## Sprint Goal

Clear one-sentence goal.

## Team Capacity

| Person | Capacity (pts) | Allocated (pts) |
|--------|---------------|-----------------|
| Name   | 8             | 8               |

## Risks

- Risk 1 (RISK-000)

## Blockers

- [ ] Blocker description — Owner

## Readiness

**Ready to ship:** Yes / No / Partial

## Next Actions

1. Action 1
2. Action 2
""",

"delivery/_template.md": """\
---
id: DEL-000
title: "Delivery Item"
date: YYYY-MM-DD
status: planning
tags: []
---

## Overview

## Milestones

| Milestone | Target Date | Status |
|-----------|-------------|--------|
| M1        | YYYY-MM-DD  | planned|

## Dependencies

## Risks

## Notes
""",

"work/_template.md": """\
---
id: WORK-000
title: "Work Item Title"
date: YYYY-MM-DD
type: task              # epic | story | task | bug | spike
status: backlog         # backlog | ready | in_progress | blocked | done | cancelled
priority: medium        # high | medium | low
assignee: ""
sprint: ""
story_points: null
tags: []
blockers: []
dependencies: []
---

## Description

What needs to be done and why?

## Acceptance Criteria

- [ ] Criterion 1
- [ ] Criterion 2

## Notes

Implementation notes, context, links.
""",

"sessions/_template.md": """\
---
id: SES-000
title: "Session — YYYY-MM-DD"
date: YYYY-MM-DD
tags: []
---

## What I Did

## Decisions Made

## Questions Raised

## Next Session

""",

"summaries/_template.md": """\
---
id: SUM-000
title: "Summary Title"
date: YYYY-MM-DD
period: "week | sprint | milestone"
tags: []
---

## Key Progress

## Key Decisions

## Open Risks

## Upcoming Focus

""",
}


# ---------------------------------------------------------------------------
# Domains
# ---------------------------------------------------------------------------

ALL_DOMAINS = [
    "decisions", "risks", "requirements", "ideas", "questions",
    "meetings", "people", "delivery", "work", "sessions", "summaries",
]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@click.command()
@click.option("--path", default=None, help="Override memory root path")
@click.option("--force", is_flag=True, help="Overwrite existing templates")
def main(path: str | None, force: bool) -> None:
    """Initialise the Totality AI memory directory structure."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.config import get_memory_root
    root = get_memory_root()

    console.print(f"\n[bold cyan]Totality AI — Memory Setup[/bold cyan]")
    console.print(f"Memory root: [green]{root}[/green]\n")

    # Create domain folders
    for domain in ALL_DOMAINS:
        folder = root / domain
        folder.mkdir(parents=True, exist_ok=True)

    # Create index folder
    (root / "index").mkdir(parents=True, exist_ok=True)

    # Write templates
    table = Table(title="Templates")
    table.add_column("File",   style="cyan")
    table.add_column("Status", style="green")

    for rel_path, content in TEMPLATES.items():
        target = root / rel_path
        if target.exists() and not force:
            table.add_row(rel_path, "skipped (exists)")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            table.add_row(rel_path, "created" if not (target.exists() and force) else "overwritten")

    console.print(table)

    # Initialise git repo in memory root
    console.print("\n[bold]Initialising git repository...[/bold]")
    try:
        from totality.intelligence.git_tracker import ensure_repo
        created = ensure_repo(root)
        if created:
            console.print(f"  [green]✦[/green] Git repo initialised at {root}")
        else:
            console.print(f"  [dim]Git repo already exists at {root}[/dim]")
    except Exception as e:
        console.print(f"  [yellow]Git init skipped: {e}[/yellow]")

    console.print("\n[bold green]Setup complete.[/bold green]")
    console.print("Next steps:")
    console.print("  1. Drop documents into [cyan]inbox/[/cyan] and run [yellow]totality-intake[/yellow].")
    console.print("  2. Run [yellow]totality-ingest[/yellow] to index all files.")
    console.print("  3. Register the MCP server in Cursor (see README.md).\n")


if __name__ == "__main__":
    main()
