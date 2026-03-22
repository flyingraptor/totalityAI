"""
Timeline — persistent event log + temporal intelligence for Totality AI.

Every time a memory file is created or updated, an event is appended here.
This module also generates the Session Primer: a temporal context document
injected at the start of every LLM conversation so the AI always has time in mind.

Concepts:
  - TimelineEvent  : a single mutation (created / updated / processed)
  - Timeline       : the ordered, persistent log of all events
  - RecencyBand    : TODAY / THIS_WEEK / THIS_MONTH / OLDER / STALE
  - SessionPrimer  : human-readable + machine-parseable context snapshot
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Any, Optional

from totality.config import get_memory_root, DOMAINS

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TIMELINE_FILE    = "index/.timeline.json"
MAX_EVENTS       = 2000          # hard cap; prune oldest beyond this
STALE_DAYS       = 21            # domain with no activity for N days is flagged
PRIMER_RECENCY   = 14            # primer shows changes within N days
DECISION_AGE_WARN = 10           # proposed decisions older than N days get a nudge


# ---------------------------------------------------------------------------
# Recency bands
# ---------------------------------------------------------------------------

class RecencyBand:
    TODAY      = "today"
    THIS_WEEK  = "this_week"
    THIS_MONTH = "this_month"
    OLDER      = "older"
    STALE      = "stale"


def recency_band(ts: datetime, now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    delta = now - ts
    if delta.days == 0:
        return RecencyBand.TODAY
    if delta.days <= 7:
        return RecencyBand.THIS_WEEK
    if delta.days <= 30:
        return RecencyBand.THIS_MONTH
    if delta.days <= STALE_DAYS * 2:
        return RecencyBand.OLDER
    return RecencyBand.STALE


def age_label(ts: datetime, now: Optional[datetime] = None) -> str:
    """Human-readable age: 'today', '2 days ago', '3 weeks ago'."""
    now = now or datetime.now()
    delta = now - ts
    d = delta.days
    if d == 0:
        h = delta.seconds // 3600
        if h == 0:
            m = delta.seconds // 60
            return f"{m}m ago" if m > 0 else "just now"
        return f"{h}h ago"
    if d == 1:
        return "yesterday"
    if d < 7:
        return f"{d} days ago"
    if d < 14:
        return "last week"
    if d < 30:
        return f"{d // 7} weeks ago"
    if d < 60:
        return "last month"
    return f"{d // 30} months ago"


# ---------------------------------------------------------------------------
# TimelineEvent
# ---------------------------------------------------------------------------

@dataclass
class TimelineEvent:
    timestamp:  str          # ISO 8601
    event_type: str          # created | updated | processed | ingested | deleted
    domain:     str
    item_id:    str
    title:      str
    file_path:  str          = ""
    actor:      str          = "system"   # system | llm | human
    summary:    str          = ""         # optional short description of what changed

    @property
    def dt(self) -> datetime:
        return datetime.fromisoformat(self.timestamp)

    @property
    def date_str(self) -> str:
        return self.dt.strftime("%Y-%m-%d")

    @property
    def band(self) -> str:
        return recency_band(self.dt)

    @property
    def age(self) -> str:
        return age_label(self.dt)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["band"] = self.band
        d["age"]  = self.age
        return d

    def one_line(self) -> str:
        icon = {
            "created":   "✦",
            "updated":   "↻",
            "processed": "⚙",
            "ingested":  "◈",
            "deleted":   "✗",
        }.get(self.event_type, "·")
        return f"{icon} [{self.date_str}] {self.domain.upper()}/{self.item_id} — {self.title}  ({self.age})"


# ---------------------------------------------------------------------------
# Timeline persistence
# ---------------------------------------------------------------------------

class Timeline:
    """Append-only event log stored in totality_memory/index/.timeline.json."""

    def __init__(self) -> None:
        self._path  = get_memory_root() / TIMELINE_FILE
        self._events: list[TimelineEvent] = []
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if self._path.exists():
            raw = json.loads(self._path.read_text())
            self._events = [TimelineEvent(**e) for e in raw.get("events", [])]
        self._loaded = True

    def _save(self) -> None:
        data = {"events": [asdict(e) for e in self._events[-MAX_EVENTS:]]}
        self._path.write_text(json.dumps(data, indent=2))

    def record(
        self,
        event_type: str,
        domain:     str,
        item_id:    str,
        title:      str,
        file_path:  str = "",
        actor:      str = "system",
        summary:    str = "",
    ) -> TimelineEvent:
        self._load()
        event = TimelineEvent(
            timestamp  = datetime.now().isoformat(timespec="seconds"),
            event_type = event_type,
            domain     = domain,
            item_id    = item_id,
            title      = title,
            file_path  = file_path,
            actor      = actor,
            summary    = summary,
        )
        self._events.append(event)
        self._save()
        return event

    def all_events(self) -> list[TimelineEvent]:
        self._load()
        return list(reversed(self._events))   # newest first

    def since(self, days: int) -> list[TimelineEvent]:
        cutoff = datetime.now() - timedelta(days=days)
        return [e for e in self.all_events() if e.dt >= cutoff]

    def by_domain(self, domain: str, days: int = 30) -> list[TimelineEvent]:
        return [e for e in self.since(days) if e.domain == domain]

    def last_activity(self) -> dict[str, Optional[TimelineEvent]]:
        """For each domain, return the most recent event."""
        result: dict[str, Optional[TimelineEvent]] = {d: None for d in DOMAINS}
        for e in self.all_events():
            if e.domain in result and result[e.domain] is None:
                result[e.domain] = e
        return result


# ---------------------------------------------------------------------------
# Staleness analysis
# ---------------------------------------------------------------------------

@dataclass
class StalenessAlert:
    domain:       str
    last_touched: Optional[str]   # ISO date or None
    days_silent:  int
    message:      str

    def to_dict(self) -> dict:
        return asdict(self)


def detect_staleness(timeline: Timeline) -> list[StalenessAlert]:
    alerts: list[StalenessAlert] = []
    last = timeline.last_activity()
    now  = datetime.now()

    for domain, event in last.items():
        if event is None:
            folder = get_memory_root() / domain
            if folder.exists() and any(folder.glob("*.md")):
                alerts.append(StalenessAlert(
                    domain       = domain,
                    last_touched = None,
                    days_silent  = 9999,
                    message      = f"'{domain}' has files but has never been indexed",
                ))
        else:
            days = (now - event.dt).days
            if days >= STALE_DAYS:
                alerts.append(StalenessAlert(
                    domain       = domain,
                    last_touched = event.date_str,
                    days_silent  = days,
                    message      = f"'{domain}' last updated {days} days ago — may need attention",
                ))
    return alerts


# ---------------------------------------------------------------------------
# Proposed decision aging
# ---------------------------------------------------------------------------

def aging_decisions(timeline: Timeline) -> list[dict[str, Any]]:
    """Decisions still proposed/open for longer than DECISION_AGE_WARN days."""
    import frontmatter
    root    = get_memory_root() / "decisions"
    results = []
    now     = datetime.now()

    if not root.exists():
        return results

    for path in root.glob("*.md"):
        if path.name.startswith("_"):
            continue
        try:
            post   = frontmatter.load(str(path))
            meta   = dict(post.metadata)
            status = str(meta.get("status", "")).lower()
            if status not in ("proposed",):
                continue
            date_raw = meta.get("date", "")
            if not date_raw:
                continue
            item_date = datetime.fromisoformat(str(date_raw))
            age_days  = (now - item_date).days
            if age_days >= DECISION_AGE_WARN:
                results.append({
                    "id":       meta.get("id", path.stem),
                    "title":    meta.get("title", path.stem),
                    "status":   status,
                    "age_days": age_days,
                    "age":      age_label(item_date),
                    "file_path": str(path),
                })
        except Exception:
            continue

    return sorted(results, key=lambda x: x["age_days"], reverse=True)


# ---------------------------------------------------------------------------
# Open items snapshot
# ---------------------------------------------------------------------------

def _scan_open_items(domain: str, open_statuses: set[str], limit: int = 5) -> list[dict]:
    import frontmatter
    folder  = get_memory_root() / domain
    results = []
    if not folder.exists():
        return results

    for path in sorted(folder.glob("*.md")):
        if path.name.startswith("_"):
            continue
        try:
            post   = frontmatter.load(str(path))
            meta   = dict(post.metadata)
            status = str(meta.get("status", "")).lower()
            if open_statuses and status not in open_statuses:
                continue
            results.append({
                "id":     meta.get("id", path.stem),
                "title":  meta.get("title", path.stem),
                "status": status,
                "tags":   meta.get("tags", []),
            })
            if len(results) >= limit:
                break
        except Exception:
            continue
    return results


# ---------------------------------------------------------------------------
# Session Primer
# ---------------------------------------------------------------------------

def generate_session_primer(days: int = PRIMER_RECENCY) -> str:
    """
    Generate the Session Primer — the temporal context block injected at LLM session start.

    This document gives the AI a human-like sense of time:
      - what changed recently
      - what is currently active
      - what risks are open
      - what decisions are still evolving
      - what has gone stale
    """
    timeline = Timeline()
    now      = datetime.now()
    now_str  = now.strftime("%Y-%m-%d %H:%M")

    # ── Recent activity ───────────────────────────────────────────────────
    recent = timeline.since(days)
    today_events     = [e for e in recent if e.band == RecencyBand.TODAY]
    week_events      = [e for e in recent if e.band == RecencyBand.THIS_WEEK]
    older_events     = [e for e in recent if e.band == RecencyBand.THIS_MONTH]

    # ── Staleness ─────────────────────────────────────────────────────────
    stale_alerts = detect_staleness(timeline)
    aging_decs   = aging_decisions(timeline)

    # ── Open items ────────────────────────────────────────────────────────
    open_risks     = _scan_open_items("risks",     {"open"},             limit=5)
    open_questions = _scan_open_items("questions", {"open"},             limit=5)
    open_blockers  = _scan_open_items("work",      {"blocked"},          limit=5)
    active_work    = _scan_open_items("work",      {"in_progress", "ready"}, limit=5)

    # ── Sprint state ──────────────────────────────────────────────────────
    sprint_summary = _sprint_summary()

    # ── Build primer ──────────────────────────────────────────────────────
    lines: list[str] = []

    lines += [
        f"# Totality AI — Session Context",
        f"_Generated: {now_str}_",
        f"_Temporal window: last {days} days_",
        "",
    ]

    # Sprint
    lines += ["## Current Sprint", ""]
    lines.append(sprint_summary)
    lines.append("")

    # Recent changes
    lines += ["## Recent Activity", ""]
    if not recent:
        lines.append("_No recorded activity in the last {days} days._")
    else:
        if today_events:
            lines.append(f"**Today ({now.strftime('%Y-%m-%d')}):**")
            for e in today_events[:8]:
                lines.append(f"  {e.one_line()}")
            lines.append("")
        if week_events:
            lines.append("**This week:**")
            for e in week_events[:10]:
                lines.append(f"  {e.one_line()}")
            lines.append("")
        if older_events:
            lines.append(f"**Earlier (last {days} days):**")
            for e in older_events[:8]:
                lines.append(f"  {e.one_line()}")
            lines.append("")

    # Active work
    if active_work:
        lines += ["## Active Work Items", ""]
        for w in active_work:
            lines.append(f"- [{w['status'].upper()}] {w['id']}: {w['title']}")
        lines.append("")

    # Blockers
    if open_blockers:
        lines += ["## ⛔ Blockers", ""]
        for b in open_blockers:
            lines.append(f"- {b['id']}: {b['title']}")
        lines.append("")

    # Open risks
    if open_risks:
        lines += ["## Open Risks", ""]
        for r in open_risks:
            lines.append(f"- {r['id']}: {r['title']}")
        lines.append("")

    # Open questions
    if open_questions:
        lines += ["## Open Questions", ""]
        for q in open_questions:
            lines.append(f"- {q['id']}: {q['title']}")
        lines.append("")

    # Aging decisions
    if aging_decs:
        lines += [f"## ⏳ Decisions Awaiting Resolution", ""]
        for d in aging_decs[:5]:
            lines.append(f"- {d['id']} ({d['age']}): \"{d['title']}\" — still PROPOSED")
        lines.append("")

    # Staleness alerts
    if stale_alerts:
        lines += ["## ⚠ Stale Areas", ""]
        for a in stale_alerts:
            lines.append(f"- {a.message}")
        lines.append("")

    # Git commit history
    try:
        from totality.intelligence.git_tracker import get_log, is_repo
        root = get_memory_root()
        if is_repo(root):
            git_entries = get_log(root, n=8)
            if git_entries:
                lines += ["## Recent Git History", ""]
                for entry in git_entries:
                    lines.append(f"- `{entry.short}` {entry.date[:10]}  {entry.message.splitlines()[0][:80]}")
                lines.append("")
    except Exception:
        pass

    # Temporal summary for LLM guidance
    lines += [
        "---",
        "## Temporal Context for This Session",
        "",
        "_Use this context to:_",
        "_- Prioritise recent items over older ones when answering questions_",
        "_- Flag when a decision or risk was made/raised long ago and may need revisiting_",
        "_- Surface blockers and open questions proactively_",
        "_- Understand what has changed since any previous session_",
        "",
    ]

    return "\n".join(lines)


def _sprint_summary() -> str:
    import frontmatter
    path = get_memory_root() / "delivery" / "current_sprint.md"
    if not path.exists():
        return "_No sprint file found. Run `totality-setup`._"
    try:
        post = frontmatter.load(str(path))
        meta = dict(post.metadata)
        sprint = meta.get("sprint", "Unknown sprint")
        goal   = meta.get("goal", "No goal set")
        status = meta.get("status", "unknown")
        end    = meta.get("end_date", "")
        days_left = ""
        if end:
            try:
                end_dt    = datetime.fromisoformat(str(end))
                remaining = (end_dt - datetime.now()).days
                days_left = f" | **{max(0, remaining)} days remaining**"
            except Exception:
                pass
        return f"**{sprint}** | Status: {status}{days_left}\nGoal: _{goal}_"
    except Exception as e:
        return f"_Error reading sprint: {e}_"


# ---------------------------------------------------------------------------
# Public convenience functions
# ---------------------------------------------------------------------------

_timeline: Optional[Timeline] = None


def get_timeline() -> Timeline:
    global _timeline
    if _timeline is None:
        _timeline = Timeline()
    return _timeline


def record_event(
    event_type: str,
    domain:     str,
    item_id:    str,
    title:      str,
    file_path:  str = "",
    actor:      str = "system",
    summary:    str = "",
) -> TimelineEvent:
    return get_timeline().record(
        event_type = event_type,
        domain     = domain,
        item_id    = item_id,
        title      = title,
        file_path  = file_path,
        actor      = actor,
        summary    = summary,
    )
