"""
Intake processor — automatically extract structured knowledge from any dropped document.

Pipeline:
  1. Detect document type (LLM conversation / meeting / Jira / requirements / ADR / notes)
  2. Extract typed signals per document type
  3. Convert signals → structured memory files (decisions, risks, work items, etc.)
  4. Auto-ingest into ChromaDB
  5. Archive source file to inbox/processed/
  6. Return a processing report

Designed to be called from:
  - scripts/intake.py  (CLI)
  - MCP tools process_inbox / process_document
"""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from totality.config import get_memory_root, DOMAIN_PREFIXES


# ---------------------------------------------------------------------------
# Document type detection
# ---------------------------------------------------------------------------

class DocType(str, Enum):
    LLM_CONVERSATION   = "llm_conversation"
    MEETING_TRANSCRIPT = "meeting_transcript"
    JIRA_EXPORT        = "jira_export"
    REQUIREMENTS       = "requirements"
    ARCHITECTURE_ADR   = "architecture_adr"
    PERSONAL_NOTES     = "personal_notes"
    GENERIC            = "generic"


_LLM_SPEAKER_RE   = re.compile(r"^(\*{0,2})(human|user|you|assistant|claude|chatgpt|gpt-?\d*|copilot)(\*{0,2})\s*:", re.M | re.I)
_MEETING_SPEAK_RE = re.compile(r"^[A-Z][a-zA-Z .'-]{1,30}\s*:", re.M)
_JIRA_KEY_RE      = re.compile(r"\b[A-Z]{2,10}-\d{1,5}\b")
_ADR_HEADING_RE   = re.compile(r"^#{1,3}\s*(context|decision|consequences|options considered|status)\b", re.M | re.I)
_REQ_MODAL_RE     = re.compile(r"\b(shall|must)\s+(be able to|support|provide|allow|ensure|handle|implement)", re.I)
_USER_STORY_RE    = re.compile(r"as a (user|developer|admin|operator|stakeholder|customer|client)", re.I)
_PERSONAL_RE      = re.compile(r"\b(i think|i believe|my idea|today i|thinking about|wondering if|maybe we|we could try)\b", re.I)


def detect_doc_type(content: str, filename: str = "") -> DocType:
    lower = content.lower()
    fname = filename.lower()

    # ── Jira ─────────────────────────────────────────────────────────────
    jira_keys = _JIRA_KEY_RE.findall(content)
    jira_kw   = sum(1 for k in ("story points", "sprint", "issue type", "assignee", "epic link", "acceptance criteria") if k in lower)
    if fname.endswith(".csv") and ("summary" in lower or "issue key" in lower):
        return DocType.JIRA_EXPORT
    if len(jira_keys) >= 2 and jira_kw >= 2:
        return DocType.JIRA_EXPORT

    # ── LLM conversation ──────────────────────────────────────────────────
    llm_hits = len(_LLM_SPEAKER_RE.findall(content))
    if llm_hits >= 2:
        return DocType.LLM_CONVERSATION

    # ── Architecture ADR ─────────────────────────────────────────────────
    adr_score = 0
    if re.search(r"\b(adr|architecture decision record)\b", lower):                              adr_score += 4
    if len(_ADR_HEADING_RE.findall(content)) >= 2:                                                adr_score += 3
    if re.search(r"\b(trade.?off|option \d|alternative approach|pros and cons)\b", lower):       adr_score += 1
    if adr_score >= 3:
        return DocType.ARCHITECTURE_ADR

    # ── Meeting transcript ────────────────────────────────────────────────
    mtg_score = 0
    if re.search(r"attendees?\s*[:：]",            lower): mtg_score += 3
    if re.search(r"action items?\s*[:：]",         lower): mtg_score += 2
    if re.search(r"\b(meeting|standup|sync|retrospective|sprint review|planning)\b", lower): mtg_score += 1
    if len(_MEETING_SPEAK_RE.findall(content)) >= 3:       mtg_score += 2
    if mtg_score >= 3:
        return DocType.MEETING_TRANSCRIPT

    # ── Requirements doc ─────────────────────────────────────────────────
    req_score = 0
    if _REQ_MODAL_RE.search(content):             req_score += 3
    if _USER_STORY_RE.search(content):            req_score += 2
    if re.search(r"\b(acceptance criteria|non-functional|functional requirement)\b", lower): req_score += 2
    if re.search(r"\b(must have|should have|could have|won.?t have|moscow)\b", lower):      req_score += 2
    if req_score >= 3:
        return DocType.REQUIREMENTS

    # ── Personal notes ────────────────────────────────────────────────────
    personal_score = 0
    if _PERSONAL_RE.search(content):             personal_score += 2
    if re.search(r"^#{1,3}\s*(thoughts|notes|ideas|thinking|todo|scratch)\b", content, re.M | re.I): personal_score += 2
    if personal_score >= 2:
        return DocType.PERSONAL_NOTES

    return DocType.GENERIC


# ---------------------------------------------------------------------------
# Extracted signals
# ---------------------------------------------------------------------------

@dataclass
class Signal:
    domain:     str          # decisions / risks / requirements / work / ideas / questions / meetings / people
    title:      str
    fields:     dict[str, Any] = field(default_factory=dict)
    confidence: float          = 0.7
    source_hint: str           = ""   # raw text that produced this signal


@dataclass
class IntakeReport:
    source_path:    str
    doc_type:       str
    signals_found:  int
    files_created:  list[str]           = field(default_factory=list)
    skipped:        list[str]           = field(default_factory=list)
    errors:         list[str]           = field(default_factory=list)
    summary:        str                 = ""
    archived_to:    str                 = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source":        self.source_path,
            "doc_type":      self.doc_type,
            "signals_found": self.signals_found,
            "files_created": self.files_created,
            "skipped":       self.skipped,
            "errors":        self.errors,
            "summary":       self.summary,
            "archived_to":   self.archived_to,
        }


# ---------------------------------------------------------------------------
# Signal extraction per document type
# ---------------------------------------------------------------------------

# ── Shared patterns ───────────────────────────────────────────────────────

_DECISION_PATTERNS = [
    re.compile(r"(?:we\s+)?decided?\s+(?:to\s+)?(?:use\s+|go\s+with\s+|adopt\s+)?(.{10,120})", re.I),
    re.compile(r"decision\s*[:–—]\s*(.{10,120})",       re.I),
    re.compile(r"agreed?\s+(?:to\s+|that\s+)(.{10,120})", re.I),
    re.compile(r"going\s+(?:with|ahead\s+with)\s+(.{10,120})", re.I),
    re.compile(r"(?:final|chosen|selected)\s+(?:approach|option|solution)\s*[:–—]\s*(.{10,120})", re.I),
    re.compile(r"we\s+will\s+(?:use|adopt|implement|build|migrate|switch to)\s+(.{10,120})", re.I),
]

_RISK_PATTERNS = [
    re.compile(r"risk\s*[:–—]\s*(.{10,120})",                                      re.I),
    re.compile(r"concern\s*[:–—]\s*(.{10,120})",                                   re.I),
    re.compile(r"(?:worried?|concerned)\s+(?:about\s+)?(.{10,120})",               re.I),
    re.compile(r"(?:potential|possible)\s+(?:issue|problem|risk|blocker)\s*[:–—]?\s*(.{10,120})", re.I),
    re.compile(r"might\s+(?:fail|break|not work|cause problems|block)\s+(.{10,120})", re.I),
    re.compile(r"(?:this\s+could|there's a risk that)\s+(.{10,120})",              re.I),
]

_QUESTION_PATTERNS = [
    re.compile(r"(?:open\s+)?question\s*[:–—]\s*(.{10,120})",  re.I),
    re.compile(r"(?:still\s+)?unclear\s*[:–—]?\s*(.{10,120})", re.I),
    re.compile(r"need\s+to\s+(?:decide|determine|clarify|figure out|understand)\s+(.{10,120})", re.I),
    re.compile(r"tbd\s*[:–—]?\s*(.{10,120})",                  re.I),
    re.compile(r"how\s+(?:do|should|will|can)\s+we\s+(.{10,120})\?", re.I),
    re.compile(r"what\s+(?:should|is|are|will)\s+.{5,60}\?",   re.I),
]

_IDEA_PATTERNS = [
    re.compile(r"idea\s*[:–—]\s*(.{10,120})",                                  re.I),
    re.compile(r"(?:what\s+if|we\s+could)\s+(.{10,120})",                      re.I),
    re.compile(r"(?:consider|explore|think about|look into)\s+(.{10,120})",    re.I),
    re.compile(r"alternative\s*[:–—]?\s*(.{10,120})",                          re.I),
    re.compile(r"improvement\s*[:–—]\s*(.{10,120})",                           re.I),
]

_ACTION_PATTERNS = [
    re.compile(r"action item\s*[:–—]\s*(.{10,120})",         re.I),
    re.compile(r"todo\s*[:–—]\s*(.{10,120})",                re.I),
    re.compile(r"(\w+(?:\s+\w+)?)\s+will\s+(.{10,100}?)(?:\s+by\s+.{5,30})?$", re.I),
    re.compile(r"follow[\s-]?up\s*[:–—]\s*(.{10,120})",      re.I),
    re.compile(r"- \[ \]\s+(.{10,120})",                     re.I),
]


def _match_first(patterns: list[re.Pattern], text: str) -> Optional[str]:
    for pat in patterns:
        m = pat.search(text)
        if m:
            groups = [g for g in m.groups() if g]
            return groups[-1].strip()[:200] if groups else m.group(0).strip()[:200]
    return None


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" .,;:—–")


def _generic_signals(text: str, confidence_boost: float = 0.0) -> list[Signal]:
    signals: list[Signal] = []
    seen_titles: set[str] = set()

    for line in text.splitlines():
        line = line.strip()
        if len(line) < 15:
            continue

        # Decisions
        if hit := _match_first(_DECISION_PATTERNS, line):
            title = _clean(hit)[:120]
            if title not in seen_titles:
                seen_titles.add(title)
                signals.append(Signal("decisions", title,
                    fields={"context": line, "decision": title, "reasoning": ""},
                    confidence=0.65 + confidence_boost, source_hint=line))

        # Risks
        if hit := _match_first(_RISK_PATTERNS, line):
            title = _clean(hit)[:120]
            if title not in seen_titles:
                seen_titles.add(title)
                signals.append(Signal("risks", title,
                    fields={"description": line, "impact": "medium", "probability": "medium"},
                    confidence=0.65 + confidence_boost, source_hint=line))

        # Questions
        if hit := _match_first(_QUESTION_PATTERNS, line):
            title = _clean(hit)[:120]
            if title not in seen_titles:
                seen_titles.add(title)
                signals.append(Signal("questions", title,
                    fields={"context": line},
                    confidence=0.60 + confidence_boost, source_hint=line))

        # Ideas
        if hit := _match_first(_IDEA_PATTERNS, line):
            title = _clean(hit)[:120]
            if title not in seen_titles:
                seen_titles.add(title)
                signals.append(Signal("ideas", title,
                    fields={"summary": line},
                    confidence=0.55 + confidence_boost, source_hint=line))

        # Actions / work items
        if hit := _match_first(_ACTION_PATTERNS, line):
            title = _clean(hit)[:120]
            if title not in seen_titles:
                seen_titles.add(title)
                signals.append(Signal("work", title,
                    fields={"type": "task", "description": line, "status": "backlog"},
                    confidence=0.60 + confidence_boost, source_hint=line))

    return signals


# ---------------------------------------------------------------------------
# LLM Conversation extractor
# ---------------------------------------------------------------------------

_TURN_RE = re.compile(
    r"^(\*{0,2})(human|user|you|assistant|claude|chatgpt|gpt-?\d*|copilot)(\*{0,2})\s*:\s*",
    re.M | re.I,
)


def _extract_llm_conversation(content: str) -> list[Signal]:
    """Extract signals from a Human/Assistant conversation."""
    # Split into turns
    turns: list[tuple[str, str]] = []   # (role, text)
    parts = _TURN_RE.split(content)

    # parts = [pre, marker*, role, marker*, text, marker*, role, marker*, text, ...]
    # Simpler: just iterate lines and assign current speaker
    current_role = ""
    current_lines: list[str] = []
    for line in content.splitlines():
        m = _TURN_RE.match(line)
        if m:
            if current_lines and current_role:
                turns.append((current_role, "\n".join(current_lines)))
            current_role  = m.group(2).lower()
            current_lines = [line[m.end():]]
        else:
            current_lines.append(line)
    if current_lines and current_role:
        turns.append((current_role, "\n".join(current_lines)))

    # If no turns found, treat as generic
    if not turns:
        return _generic_signals(content, confidence_boost=0.0)

    signals: list[Signal] = []
    for role, text in turns:
        # Higher confidence from human turns (real decisions/requirements)
        boost = 0.10 if role in ("human", "user", "you") else 0.0
        signals.extend(_generic_signals(text, confidence_boost=boost))

    return signals


# ---------------------------------------------------------------------------
# Meeting transcript extractor
# ---------------------------------------------------------------------------

def _extract_meeting(content: str) -> list[Signal]:
    """Delegate to meeting.py, then also run generic extraction."""
    from totality.intelligence.meeting import extract_from_transcript

    extract = extract_from_transcript(content)

    signals: list[Signal] = []
    seen: set[str] = set()

    for s in extract.decisions:
        t = _clean(s.text)[:120]
        if t not in seen:
            seen.add(t)
            signals.append(Signal("decisions", t,
                fields={"context": s.raw_line, "decision": t, "reasoning": ""},
                confidence=0.75, source_hint=s.raw_line))

    for s in extract.risks:
        t = _clean(s.text)[:120]
        if t not in seen:
            seen.add(t)
            signals.append(Signal("risks", t,
                fields={"description": s.raw_line, "impact": "medium", "probability": "medium"},
                confidence=0.72, source_hint=s.raw_line))

    for s in extract.action_items:
        t = _clean(s.text)[:120]
        if t not in seen:
            seen.add(t)
            signals.append(Signal("work", t,
                fields={"type": "task", "description": s.raw_line, "status": "backlog",
                        "assignee": s.speaker},
                confidence=0.70, source_hint=s.raw_line))

    for s in extract.open_questions:
        t = _clean(s.text)[:120]
        if t not in seen:
            seen.add(t)
            signals.append(Signal("questions", t,
                fields={"context": s.raw_line},
                confidence=0.68, source_hint=s.raw_line))

    for s in extract.stakeholder_signals:
        t = _clean(s.text)[:120]
        if t not in seen:
            seen.add(t)
            signals.append(Signal("ideas", f"[Stakeholder signal] {t}",
                fields={"summary": s.raw_line, "tags": ["stakeholder-signal"]},
                confidence=0.60, source_hint=s.raw_line))

    # Also run generic extraction to catch anything the meeting parser missed
    generic = _generic_signals(content)
    for sig in generic:
        if sig.title not in seen:
            seen.add(sig.title)
            signals.append(sig)

    return signals


# ---------------------------------------------------------------------------
# Jira export extractor
# ---------------------------------------------------------------------------

_ISSUE_TYPE_MAP = {
    "story": "story", "user story": "story",
    "task": "task", "sub-task": "task", "subtask": "task",
    "bug": "bug", "defect": "bug",
    "epic": "epic",
    "spike": "spike", "research": "spike",
}

_STATUS_MAP = {
    "to do": "backlog", "open": "backlog", "new": "backlog",
    "in progress": "in_progress", "in development": "in_progress",
    "done": "done", "closed": "done", "resolved": "done",
    "blocked": "blocked",
    "ready": "ready", "ready for dev": "ready",
}

_PRIORITY_MAP = {
    "highest": "high", "high": "high", "critical": "high", "blocker": "high",
    "medium": "medium", "normal": "medium",
    "low": "low", "lowest": "low",
    "minor": "low",
}


def _normalise_issue_type(raw: str) -> str:
    return _ISSUE_TYPE_MAP.get(raw.lower().strip(), "task")


def _normalise_status(raw: str) -> str:
    return _STATUS_MAP.get(raw.lower().strip(), "backlog")


def _normalise_priority(raw: str) -> str:
    return _PRIORITY_MAP.get(raw.lower().strip(), "medium")


def _parse_jira_csv(content: str) -> list[Signal]:
    signals: list[Signal] = []
    try:
        reader = csv.DictReader(io.StringIO(content))
        # Normalise header names (lowercase, strip)
        for row in reader:
            norm = {k.lower().strip(): v.strip() for k, v in row.items() if k}

            summary  = norm.get("summary", norm.get("title", ""))
            issue_key= norm.get("issue key", norm.get("key", norm.get("id", "")))
            itype    = _normalise_issue_type(norm.get("issue type", norm.get("type", "task")))
            status   = _normalise_status(norm.get("status", ""))
            priority = _normalise_priority(norm.get("priority", ""))
            assignee = norm.get("assignee", "")
            sprint   = norm.get("sprint", "")
            desc     = norm.get("description", "")

            try:
                sp = int(float(norm.get("story points", norm.get("story_points", "") or 0)))
            except (ValueError, TypeError):
                sp = None

            if not summary:
                continue

            title = f"[{issue_key}] {summary}" if issue_key else summary
            signals.append(Signal("work", title,
                fields={
                    "type":          itype,
                    "status":        status,
                    "priority":      priority,
                    "assignee":      assignee,
                    "sprint":        sprint,
                    "story_points":  sp,
                    "description":   desc or summary,
                    "tags":          [issue_key] if issue_key else [],
                },
                confidence=0.90, source_hint=f"Jira: {issue_key}"))
    except Exception:
        pass
    return signals


_JIRA_TEXT_BLOCK_RE = re.compile(
    r"(?P<key>[A-Z]{2,10}-\d{1,5})\s*[:\-]?\s*(?P<title>[^\n]{5,150})"
    r"(?P<rest>(?:(?!\b[A-Z]{2,10}-\d{1,5}\b).|\n)*)",
    re.M,
)

_JIRA_FIELD_RE = {
    "type":     re.compile(r"(?:type|issue type)\s*[:：]\s*(\S+.*)", re.I),
    "status":   re.compile(r"status\s*[:：]\s*(\S+.*)",              re.I),
    "priority": re.compile(r"priority\s*[:：]\s*(\S+.*)",            re.I),
    "assignee": re.compile(r"assignee\s*[:：]\s*(\S+.*)",            re.I),
    "sprint":   re.compile(r"sprint\s*[:：]\s*(\S+.*)",              re.I),
    "points":   re.compile(r"story\s*points?\s*[:：]\s*(\d+)",       re.I),
    "desc":     re.compile(r"description\s*[:：]\s*(.*)",            re.I),
}


def _parse_jira_text(content: str) -> list[Signal]:
    signals: list[Signal] = []
    for m in _JIRA_TEXT_BLOCK_RE.finditer(content):
        key   = m.group("key")
        title = _clean(m.group("title"))
        rest  = m.group("rest") or ""

        fields: dict[str, Any] = {"type": "task", "status": "backlog",
                                   "priority": "medium", "description": title,
                                   "tags": [key]}

        for fname, pat in _JIRA_FIELD_RE.items():
            hit = pat.search(rest)
            if hit:
                val = hit.group(1).strip()
                if fname == "type":     fields["type"]         = _normalise_issue_type(val)
                elif fname == "status": fields["status"]       = _normalise_status(val)
                elif fname == "priority": fields["priority"]   = _normalise_priority(val)
                elif fname == "assignee": fields["assignee"]   = val
                elif fname == "sprint":   fields["sprint"]     = val
                elif fname == "points":
                    try: fields["story_points"] = int(val)
                    except ValueError: pass
                elif fname == "desc":   fields["description"]  = val[:500]

        signals.append(Signal("work", f"[{key}] {title}",
            fields=fields, confidence=0.88, source_hint=f"Jira {key}"))
    return signals


def _extract_jira(content: str, filename: str = "") -> list[Signal]:
    if filename.endswith(".csv") or "," in content[:200]:
        csv_signals = _parse_jira_csv(content)
        if csv_signals:
            return csv_signals
    return _parse_jira_text(content)


# ---------------------------------------------------------------------------
# Requirements doc extractor
# ---------------------------------------------------------------------------

_REQ_SHALL_RE   = re.compile(r"(?:the\s+system\s+)?(?:shall|must)\s+((?:be able to\s+)?[a-z].{10,200})", re.I)
_REQ_SHOULD_RE  = re.compile(r"(?:the\s+system\s+)?(?:should|ought to)\s+([a-z].{10,200})", re.I)
_REQ_COULD_RE   = re.compile(r"(?:the\s+system\s+)?(?:could|may)\s+([a-z].{10,200})", re.I)
_REQ_STORY_RE   = re.compile(
    r"as\s+a\s+(.{3,40}),\s+i\s+(?:want|need|can)\s+(?:to\s+)?(.{10,200})"
    r"(?:\s+so\s+(?:that\s+)?(.{10,200}))?",
    re.I,
)

_ACCEPT_CRIT_RE = re.compile(r"acceptance criteria\s*[:：\n]((?:.|\n){10,500}?)(?=\n#{1,3}|\Z)", re.I)


def _extract_requirements(content: str) -> list[Signal]:
    signals: list[Signal] = []
    seen: set[str] = set()

    def _add(title: str, priority: str, raw: str, criteria: str = "") -> None:
        t = _clean(title)[:120]
        if t and t not in seen:
            seen.add(t)
            signals.append(Signal("requirements", t,
                fields={"priority": priority, "raw": raw,
                        "refined": t, "acceptance_criteria": criteria},
                confidence=0.82, source_hint=raw))

    for m in _REQ_SHALL_RE.finditer(content):
        _add(m.group(1), "must", m.group(0))
    for m in _REQ_SHOULD_RE.finditer(content):
        _add(m.group(1), "should", m.group(0))
    for m in _REQ_COULD_RE.finditer(content):
        _add(m.group(1), "could", m.group(0))
    for m in _REQ_STORY_RE.finditer(content):
        role, want, why = m.group(1), m.group(2), m.group(3) or ""
        title = f"As a {role}, I want to {want}"
        _add(title, "should", m.group(0),
             criteria=f"Given the role of {role}, the user can {want}." + (f" So that {why}." if why else ""))

    # Also extract generic signals (questions, risks, decisions)
    signals.extend(_generic_signals(content))
    return signals


# ---------------------------------------------------------------------------
# Architecture ADR extractor
# ---------------------------------------------------------------------------

_ADR_SECTION_RE = re.compile(
    r"^#{1,3}\s*(context|decision|consequences|options considered|status|problem statement|rationale|reasoning)\s*\n"
    r"((?:.|\n)*?)(?=\n#{1,3}\s|\Z)",
    re.M | re.I,
)


def _extract_adr(content: str) -> list[Signal]:
    signals: list[Signal] = []
    sections: dict[str, str] = {}

    for m in _ADR_SECTION_RE.finditer(content):
        key = m.group(1).lower().strip()
        val = m.group(2).strip()
        sections[key] = val

    # Extract title from first heading
    title_m = re.search(r"^#{1,3}\s+(?:ADR[\s\-]*\d*:?\s*)?(.+)", content, re.M)
    title = _clean(title_m.group(1)) if title_m else "Architecture Decision"
    # Remove section headings from title
    for sec in ("context", "decision", "status", "consequences"):
        if title.lower() == sec:
            title = "Architecture Decision"

    context      = sections.get("context", sections.get("problem statement", ""))
    decision     = sections.get("decision", "")
    reasoning    = sections.get("rationale", sections.get("reasoning", ""))
    consequences = sections.get("consequences", "")
    options      = sections.get("options considered", "")
    status_raw   = sections.get("status", "proposed").split()[0].lower()
    status = status_raw if status_raw in ("proposed", "accepted", "superseded", "rejected") else "proposed"

    if decision or context:
        signals.append(Signal("decisions", title,
            fields={
                "context":      context[:800],
                "options":      options[:600],
                "decision":     decision[:600],
                "reasoning":    reasoning[:600],
                "consequences": consequences[:400],
                "status":       status,
                "confidence":   "medium",
            },
            confidence=0.88, source_hint=f"ADR: {title}"))

    # Also capture any risks in consequences
    for line in consequences.splitlines():
        if hit := _match_first(_RISK_PATTERNS, line):
            t = _clean(hit)[:120]
            signals.append(Signal("risks", t,
                fields={"description": line, "impact": "medium", "probability": "medium"},
                confidence=0.65, source_hint=line))

    return signals


# ---------------------------------------------------------------------------
# Personal notes extractor
# ---------------------------------------------------------------------------

def _extract_personal_notes(content: str) -> list[Signal]:
    """Lower threshold extraction — assume the person is thinking through something."""
    signals = _generic_signals(content, confidence_boost=0.05)

    # If nothing was found, capture the whole thing as an idea or session note
    if len(signals) < 2:
        title = content.splitlines()[0].strip().lstrip("#").strip()[:80] or "Personal note"
        signals.insert(0, Signal("ideas", title,
            fields={"summary": content[:800]},
            confidence=0.55, source_hint="(personal note)"))

    return signals


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

def extract_signals(content: str, doc_type: DocType, filename: str = "") -> list[Signal]:
    if doc_type == DocType.LLM_CONVERSATION:
        return _extract_llm_conversation(content)
    if doc_type == DocType.MEETING_TRANSCRIPT:
        return _extract_meeting(content)
    if doc_type == DocType.JIRA_EXPORT:
        return _extract_jira(content, filename)
    if doc_type == DocType.REQUIREMENTS:
        return _extract_requirements(content)
    if doc_type == DocType.ARCHITECTURE_ADR:
        return _extract_adr(content)
    if doc_type == DocType.PERSONAL_NOTES:
        return _extract_personal_notes(content)
    return _generic_signals(content)


# ---------------------------------------------------------------------------
# Memory file writers
# ---------------------------------------------------------------------------

def _next_id(domain: str) -> str:
    root    = get_memory_root()
    counter = root / "index" / ".counters.json"
    counter.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    if counter.exists():
        counts = json.loads(counter.read_text())
    n = counts.get(domain, 0) + 1
    counts[domain] = n
    counter.write_text(json.dumps(counts, indent=2))
    prefix = DOMAIN_PREFIXES.get(domain, domain.upper()[:4])
    return f"{prefix}-{n:03d}"


def _write_decision(item_id: str, sig: Signal) -> Path:
    today = str(date.today())
    f     = sig.fields
    md = f"""---
id: {item_id}
title: "{sig.title}"
date: {today}
status: {f.get('status', 'proposed')}
confidence: {f.get('confidence', 'medium')}
tags: []
related_decisions: []
related_risks: []
---

## Context

{f.get('context', '_Extracted from intake document._')}

## Options Considered

{f.get('options', '_See source document._')}

## Decision

{f.get('decision', sig.title)}

## Reasoning

{f.get('reasoning', '_See source document._')}

## Consequences

{f.get('consequences', '_To be determined._')}
"""
    return _save(item_id, "decisions", md)


def _write_risk(item_id: str, sig: Signal) -> Path:
    today = str(date.today())
    f     = sig.fields
    md = f"""---
id: {item_id}
title: "{sig.title}"
date: {today}
status: open
impact: {f.get('impact', 'medium')}
probability: {f.get('probability', 'medium')}
tags: []
related_decisions: []
---

## Description

{f.get('description', sig.title)}

## Impact Analysis

_To be assessed._

## Mitigation Strategy

_To be defined._

## Owner

_Unassigned_
"""
    return _save(item_id, "risks", md)


def _write_requirement(item_id: str, sig: Signal) -> Path:
    today = str(date.today())
    f     = sig.fields
    md = f"""---
id: {item_id}
title: "{sig.title}"
date: {today}
priority: {f.get('priority', 'should')}
status: draft
tags: []
dependencies: []
---

## Raw Requirement

{f.get('raw', sig.title)}

## Refined Requirement

{f.get('refined', sig.title)}

## Acceptance Criteria

{f.get('acceptance_criteria', '_To be defined._')}
"""
    return _save(item_id, "requirements", md)


def _write_work_item(item_id: str, sig: Signal) -> Path:
    today = str(date.today())
    f     = sig.fields
    tags  = json.dumps(f.get("tags", []))
    sp    = f.get("story_points")
    sp_str = str(sp) if sp is not None else "null"
    md = f"""---
id: {item_id}
title: "{sig.title}"
date: {today}
type: {f.get('type', 'task')}
status: {f.get('status', 'backlog')}
priority: {f.get('priority', 'medium')}
assignee: "{f.get('assignee', '')}"
sprint: "{f.get('sprint', '')}"
story_points: {sp_str}
tags: {tags}
blockers: []
dependencies: []
---

## Description

{f.get('description', sig.title)}

## Acceptance Criteria

_To be defined._
"""
    return _save(item_id, "work", md)


def _write_idea(item_id: str, sig: Signal) -> Path:
    today = str(date.today())
    f     = sig.fields
    tags  = json.dumps(f.get("tags", []))
    md = f"""---
id: {item_id}
title: "{sig.title}"
date: {today}
status: captured
tags: {tags}
---

## Summary

{f.get('summary', sig.title)}

## Potential Value

_To be assessed._
"""
    return _save(item_id, "ideas", md)


def _write_question(item_id: str, sig: Signal) -> Path:
    today = str(date.today())
    md = f"""---
id: {item_id}
title: "{sig.title}"
date: {today}
status: open
raised_by: ""
tags: []
---

## Question

{sig.title}

## Context

{sig.fields.get('context', '_Extracted from intake document._')}

## Answer

_To be filled when resolved._
"""
    return _save(item_id, "questions", md)


_DOMAIN_WRITERS = {
    "decisions":    _write_decision,
    "risks":        _write_risk,
    "requirements": _write_requirement,
    "work":         _write_work_item,
    "ideas":        _write_idea,
    "questions":    _write_question,
}


def _save(item_id: str, domain: str, content: str) -> Path:
    folder = get_memory_root() / domain
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{item_id}.md"
    path.write_text(content)
    return path


def _auto_ingest(path: Path) -> None:
    try:
        from totality.ingestion.indexer import ingest_file
        ingest_file(path, force=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Core processor
# ---------------------------------------------------------------------------

MIN_CONFIDENCE = 0.50


def materialise_signals(
    signals: list[Signal],
    dry_run: bool = False,
    source_label: str = "",
) -> tuple[list[str], list[str], list[str]]:
    """
    Turn signals into memory files.
    Returns (files_created, skipped_titles, errors).
    """
    files_created: list[str] = []
    skipped:       list[str] = []
    errors:        list[str] = []

    for sig in signals:
        if sig.confidence < MIN_CONFIDENCE:
            skipped.append(f"[low confidence {sig.confidence:.2f}] {sig.domain}/{sig.title[:60]}")
            continue

        writer = _DOMAIN_WRITERS.get(sig.domain)
        if not writer:
            skipped.append(f"[no writer for domain '{sig.domain}'] {sig.title[:60]}")
            continue

        if dry_run:
            files_created.append(f"[DRY RUN] would create {sig.domain}/{sig.title[:60]}")
            continue

        try:
            item_id = _next_id(sig.domain)
            path    = writer(item_id, sig)
            _auto_ingest(path)

            from totality.intelligence.timeline import record_event
            record_event("created", sig.domain, item_id, sig.title,
                         file_path=str(path), actor="intake",
                         summary=f"Extracted from {source_label}")

            files_created.append(f"{sig.domain}/{item_id}: {sig.title[:60]}")
        except Exception as exc:
            errors.append(f"{sig.domain}/{sig.title[:60]}: {exc}")

    return files_created, skipped, errors


def process_content(
    content:  str,
    filename: str              = "document",
    doc_type: Optional[DocType] = None,
    dry_run:  bool             = False,
    diff_text: Optional[str]  = None,
) -> IntakeReport:
    """
    Process a document provided as a string.

    If `diff_text` is provided (a unified diff), signals are extracted from the
    changed sections only — preventing re-creation of items already in memory.
    """
    detected = doc_type or detect_doc_type(content, filename)

    if diff_text:
        # Diff-aware: extract from changed lines + their context
        from totality.intelligence.git_tracker import extract_added_lines
        diff_content = extract_added_lines(diff_text, include_context=True)
        signals      = extract_signals(diff_content, detected, filename)
        is_diff_mode = True
    else:
        signals      = extract_signals(content, detected, filename)
        is_diff_mode = False

    files_created, skipped, errors = materialise_signals(
        signals, dry_run=dry_run, source_label=filename
    )

    n_domains = len({s.domain for s in signals})
    mode_note = " [diff-aware: only new/changed sections processed]" if is_diff_mode else ""
    summary   = (
        f"Detected as: {detected.value}.{mode_note} "
        f"Extracted {len(signals)} signal(s) across {n_domains} domain(s). "
        f"Created {len(files_created)} file(s)."
    )

    return IntakeReport(
        source_path   = filename,
        doc_type      = detected.value,
        signals_found = len(signals),
        files_created = files_created,
        skipped       = skipped,
        errors        = errors,
        summary       = summary,
    )


# ---------------------------------------------------------------------------
# Git-aware inbox processor
# ---------------------------------------------------------------------------

INBOX_SKIP = {"README.md", ".gitkeep"}
INBOX_EXTS = {".md", ".txt", ".csv", ".json", ".text"}


def process_inbox_file(path: Path, dry_run: bool = False) -> IntakeReport:
    """
    Process a single inbox file with git-awareness.

    - New file      → stage it first (so git tracks it), then process full content
    - Updated file  → compute diff vs last commit, process ONLY the diff
    - After processing → archive, then commit everything with a summary message
    """
    from totality.intelligence.git_tracker import (
        ensure_repo, is_repo, get_inbox_diff, stage_and_commit,
        find_previous_inbox_version, diff_inbox_content,
    )

    root    = get_memory_root()
    content = path.read_text(errors="replace")

    # Ensure memory repo exists
    if not dry_run:
        ensure_repo(root)

    # Detect if this is a re-submission (a new version of a file we've seen before)
    diff_text:    Optional[str] = None
    is_update:    bool          = False
    prev_content: Optional[str] = None

    if is_repo(root):
        # Check for previously processed version in git history
        prev_content = find_previous_inbox_version(root, path.name)
        if prev_content and prev_content.strip() != content.strip():
            diff_text  = diff_inbox_content(prev_content, content)
            is_update  = True
        elif not prev_content:
            # Brand new file — stage it now so git tracks it before we move it
            if not dry_run:
                stage_and_commit(root, f"inbox: add {path.name}", paths=[path])

    report = process_content(
        content   = content,
        filename  = path.name,
        diff_text = diff_text,
        dry_run   = dry_run,
    )
    report.is_update = is_update  # type: ignore[attr-defined]  # monkey-patch for display

    if not dry_run:
        # Archive source file
        processed_dir = path.parent / "processed"
        processed_dir.mkdir(exist_ok=True)
        ts      = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive = processed_dir / f"{path.stem}_{ts}{path.suffix}.processed"
        shutil.move(str(path), str(archive))
        report.archived_to = str(archive)

        # Write processing report
        archive.with_suffix(".report.json").write_text(json.dumps(report.to_dict(), indent=2))

        # Commit all new/modified memory files
        if report.files_created:
            commit_msg = (
                f"intake({'update' if is_update else 'new'}): "
                f"{path.stem} → {len(report.files_created)} item(s)\n\n"
                + "\n".join(f"  + {f}" for f in report.files_created[:20])
            )
            stage_and_commit(root, commit_msg)

    return report


def process_inbox(dry_run: bool = False) -> list[IntakeReport]:
    """
    Process all unprocessed files in totality_memory/inbox/.

    Uses git to:
    - Detect re-submitted documents (diff-aware extraction)
    - Commit all changes after processing with a batch summary
    """
    from totality.intelligence.git_tracker import ensure_repo, stage_and_commit

    root  = get_memory_root()
    inbox = root / "inbox"

    if not inbox.exists():
        return []

    if not dry_run:
        ensure_repo(root)

    reports:    list[IntakeReport] = []
    all_created: list[str]         = []

    for path in sorted(inbox.iterdir()):
        if not path.is_file():
            continue
        if path.name in INBOX_SKIP:
            continue
        if path.suffix.lower() not in INBOX_EXTS:
            continue

        report = process_inbox_file(path, dry_run=dry_run)
        reports.append(report)
        all_created.extend(report.files_created)

    return reports
