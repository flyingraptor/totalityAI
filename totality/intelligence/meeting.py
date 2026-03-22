"""Extract structured knowledge from meeting transcripts.

Uses pattern matching + keyword heuristics. Works offline with no LLM required.
Designed to be wrapped by an LLM tool for richer extraction when available.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

from totality.config import get_memory_root

# ---------------------------------------------------------------------------
# Signal patterns
# ---------------------------------------------------------------------------

_DECISION_PATTERNS = [
    re.compile(r"(?:we\s+)?decided?\s+(?:to\s+)?(.+)", re.I),
    re.compile(r"decision\s*[:–]\s*(.+)",              re.I),
    re.compile(r"agreed?\s+(?:to\s+|that\s+)(.+)",    re.I),
    re.compile(r"going\s+(?:with|ahead\s+with)\s+(.+)", re.I),
    re.compile(r"we\s+will\s+(?:use|adopt|implement)\s+(.+)", re.I),
    re.compile(r"final\s+(?:answer|choice|decision)\s*[:–]\s*(.+)", re.I),
]

_RISK_PATTERNS = [
    re.compile(r"risk\s*[:–]\s*(.+)",               re.I),
    re.compile(r"concern\s*[:–]\s*(.+)",             re.I),
    re.compile(r"worried?\s+(?:about\s+)?(.+)",      re.I),
    re.compile(r"might\s+(?:fail|break|not\s+work|cause|block)\s+(.+)", re.I),
    re.compile(r"(?:potential|possible)\s+(?:issue|problem|risk)\s*[:–]?\s*(.+)", re.I),
]

_ACTION_PATTERNS = [
    re.compile(r"action\s+item\s*[:–]\s*(.+)",           re.I),
    re.compile(r"todo\s*[:–]\s*(.+)",                    re.I),
    re.compile(r"(\w+(?:\s+\w+)?)\s+will\s+(.+?)(?:\s+by\s+.+)?$", re.I),
    re.compile(r"(\w+)\s+(?:is|are)\s+responsible\s+for\s+(.+)", re.I),
    re.compile(r"follow[\s-]?up\s*[:–]\s*(.+)",          re.I),
]

_QUESTION_PATTERNS = [
    re.compile(r"open\s+question\s*[:–]\s*(.+)",          re.I),
    re.compile(r"(?:still\s+)?unclear\s*[:–]?\s*(.+)",   re.I),
    re.compile(r"need\s+to\s+(?:find\s+out|clarify|determine|decide)\s+(.+)", re.I),
    re.compile(r"tbd\s*[:–]?\s*(.+)",                    re.I),
    re.compile(r"(?:who|what|when|where|how|why)\s+.+\?", re.I),
]

_STAKEHOLDER_SIGNAL_PATTERNS = [
    re.compile(r"(\w+(?:\s+\w+)?)\s+(?:is\s+)?(?:concerned|worried|happy|frustrated|excited|reluctant)\s+(?:about\s+)?(.+)", re.I),
    re.compile(r"(\w+(?:\s+\w+)?)\s+(?:wants?|needs?|requires?)\s+(.+)",   re.I),
    re.compile(r"(\w+(?:\s+\w+)?)\s+(?:prefers?|likes?|dislikes?)\s+(.+)", re.I),
    re.compile(r"(\w+(?:\s+\w+)?)\s+(?:approved?|rejected?|pushed\s+back)\s+(.+)", re.I),
]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ExtractedSignal:
    signal_type: str   # decision | risk | action | question | stakeholder
    text:        str
    speaker:     str   = ""
    raw_line:    str   = ""


@dataclass
class MeetingExtract:
    title:               str
    date:                str
    attendees:           list[str]           = field(default_factory=list)
    decisions:           list[ExtractedSignal] = field(default_factory=list)
    risks:               list[ExtractedSignal] = field(default_factory=list)
    action_items:        list[ExtractedSignal] = field(default_factory=list)
    open_questions:      list[ExtractedSignal] = field(default_factory=list)
    stakeholder_signals: list[ExtractedSignal] = field(default_factory=list)
    summary:             str                  = ""


# ---------------------------------------------------------------------------
# Speaker detection
# ---------------------------------------------------------------------------

_SPEAKER_RE = re.compile(r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s*[:>]\s*(.*)", re.M)


def _extract_speaker(line: str) -> tuple[str, str]:
    """Return (speaker, text) or ('', line)."""
    m = _SPEAKER_RE.match(line.strip())
    if m:
        return m.group(1), m.group(2)
    return "", line


def _detect_attendees(transcript: str) -> list[str]:
    speakers: set[str] = set()
    for line in transcript.splitlines():
        speaker, _ = _extract_speaker(line)
        if speaker and len(speaker) < 40:
            speakers.add(speaker)

    # Also look for "Attendees:" header
    att_match = re.search(r"attendees?\s*[:–]\s*(.+)", transcript, re.I)
    if att_match:
        raw = att_match.group(1)
        for name in re.split(r"[,;]", raw):
            name = name.strip()
            if name:
                speakers.add(name)

    return sorted(speakers)


# ---------------------------------------------------------------------------
# Core extraction
# ---------------------------------------------------------------------------

def _match_any(patterns: list[re.Pattern], text: str) -> Optional[str]:
    for pat in patterns:
        m = pat.search(text)
        if m:
            # Return last non-empty group or full match
            groups = [g for g in m.groups() if g]
            return groups[-1].strip() if groups else m.group(0).strip()
    return None


def extract_from_transcript(
    transcript: str,
    title: str = "Meeting",
    meeting_date: Optional[str] = None,
) -> MeetingExtract:
    """Parse a plain-text transcript and return structured signals."""

    meeting_date = meeting_date or str(date.today())
    attendees    = _detect_attendees(transcript)

    extract = MeetingExtract(
        title     = title,
        date      = meeting_date,
        attendees = attendees,
    )

    for raw_line in transcript.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        speaker, text = _extract_speaker(line)

        if hit := _match_any(_DECISION_PATTERNS, text):
            extract.decisions.append(ExtractedSignal("decision", hit, speaker, raw_line))

        if hit := _match_any(_RISK_PATTERNS, text):
            extract.risks.append(ExtractedSignal("risk", hit, speaker, raw_line))

        if hit := _match_any(_ACTION_PATTERNS, text):
            extract.action_items.append(ExtractedSignal("action", hit, speaker, raw_line))

        if hit := _match_any(_QUESTION_PATTERNS, text):
            extract.open_questions.append(ExtractedSignal("question", hit, speaker, raw_line))

        if hit := _match_any(_STAKEHOLDER_SIGNAL_PATTERNS, text):
            extract.stakeholder_signals.append(ExtractedSignal("stakeholder", hit, speaker, raw_line))

    return extract


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------

def render_meeting_markdown(extract: MeetingExtract, item_id: str) -> str:
    def _bullets(signals: list[ExtractedSignal]) -> str:
        if not signals:
            return "_None detected._"
        lines = []
        for s in signals:
            prefix = f"**{s.speaker}:** " if s.speaker else ""
            lines.append(f"- {prefix}{s.text}")
        return "\n".join(lines)

    attendees_str = ", ".join(extract.attendees) if extract.attendees else "TBD"

    return f"""---
id: {item_id}
title: "{extract.title}"
date: {extract.date}
attendees: [{attendees_str}]
tags: []
status: processed
---

## Summary

{extract.summary or "_Auto-extracted from transcript. Add summary here._"}

## Decisions

{_bullets(extract.decisions)}

## Risks Raised

{_bullets(extract.risks)}

## Action Items

{_bullets(extract.action_items)}

## Open Questions

{_bullets(extract.open_questions)}

## Stakeholder Signals

{_bullets(extract.stakeholder_signals)}

## Raw Transcript

```
{"{transcript_placeholder}"}
```
"""


# ---------------------------------------------------------------------------
# File writer
# ---------------------------------------------------------------------------

def save_meeting_extract(
    extract: MeetingExtract,
    item_id: str,
    transcript: str = "",
) -> Path:
    """Write the processed meeting to totality_memory/meetings/."""
    meetings_dir = get_memory_root() / "meetings"
    meetings_dir.mkdir(parents=True, exist_ok=True)

    md = render_meeting_markdown(extract, item_id)
    md = md.replace("{transcript_placeholder}", transcript)

    out_path = meetings_dir / f"{item_id}.md"
    out_path.write_text(md)
    return out_path
