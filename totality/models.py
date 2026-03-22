"""Pydantic models for all Totality AI memory domains."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class DecisionStatus(str, Enum):
    PROPOSED   = "proposed"
    ACCEPTED   = "accepted"
    SUPERSEDED = "superseded"
    REJECTED   = "rejected"

class ConfidenceLevel(str, Enum):
    HIGH   = "high"
    MEDIUM = "medium"
    LOW    = "low"

class RiskStatus(str, Enum):
    OPEN      = "open"
    MITIGATED = "mitigated"
    ACCEPTED  = "accepted"
    CLOSED    = "closed"

class ImpactLevel(str, Enum):
    CRITICAL = "critical"
    HIGH     = "high"
    MEDIUM   = "medium"
    LOW      = "low"

class ProbabilityLevel(str, Enum):
    HIGH   = "high"
    MEDIUM = "medium"
    LOW    = "low"

class RequirementPriority(str, Enum):
    MUST   = "must"
    SHOULD = "should"
    COULD  = "could"
    WONT   = "wont"

class WorkItemType(str, Enum):
    EPIC    = "epic"
    STORY   = "story"
    TASK    = "task"
    BUG     = "bug"
    SPIKE   = "spike"

class WorkItemStatus(str, Enum):
    BACKLOG     = "backlog"
    READY       = "ready"
    IN_PROGRESS = "in_progress"
    BLOCKED     = "blocked"
    DONE        = "done"
    CANCELLED   = "cancelled"


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------

class Decision(BaseModel):
    id:                  str
    title:               str
    date:                str
    status:              DecisionStatus   = DecisionStatus.PROPOSED
    confidence:          ConfidenceLevel  = ConfidenceLevel.MEDIUM
    tags:                list[str]        = Field(default_factory=list)
    related_decisions:   list[str]        = Field(default_factory=list)
    related_risks:       list[str]        = Field(default_factory=list)
    context:             str              = ""
    options:             str              = ""
    decision:            str              = ""
    reasoning:           str              = ""
    consequences:        str              = ""
    evolution:           str              = ""
    domain:              str              = "decisions"


class Risk(BaseModel):
    id:                  str
    title:               str
    date:                str
    status:              RiskStatus       = RiskStatus.OPEN
    impact:              ImpactLevel      = ImpactLevel.MEDIUM
    probability:         ProbabilityLevel = ProbabilityLevel.MEDIUM
    tags:                list[str]        = Field(default_factory=list)
    related_decisions:   list[str]        = Field(default_factory=list)
    description:         str              = ""
    impact_analysis:     str              = ""
    mitigation:          str              = ""
    owner:               str              = ""
    domain:              str              = "risks"


class Requirement(BaseModel):
    id:                  str
    title:               str
    date:                str
    priority:            RequirementPriority = RequirementPriority.SHOULD
    status:              str              = "draft"
    tags:                list[str]        = Field(default_factory=list)
    dependencies:        list[str]        = Field(default_factory=list)
    raw:                 str              = ""
    refined:             str              = ""
    acceptance_criteria: str              = ""
    domain:              str              = "requirements"


class WorkItem(BaseModel):
    id:                  str
    title:               str
    date:                str
    type:                WorkItemType     = WorkItemType.TASK
    status:              WorkItemStatus   = WorkItemStatus.BACKLOG
    priority:            str              = "medium"
    tags:                list[str]        = Field(default_factory=list)
    assignee:            str              = ""
    sprint:              str              = ""
    story_points:        Optional[int]    = None
    dependencies:        list[str]        = Field(default_factory=list)
    blockers:            list[str]        = Field(default_factory=list)
    description:         str              = ""
    acceptance_criteria: str              = ""
    domain:              str              = "work"


class Person(BaseModel):
    id:                  str
    name:                str
    date:                str
    role:                str              = ""
    team:                str              = ""
    tags:                list[str]        = Field(default_factory=list)
    goals:               str              = ""
    constraints:         str              = ""
    communication_style: str              = ""
    signals:             str              = ""
    domain:              str              = "people"


class Meeting(BaseModel):
    id:                  str
    title:               str
    date:                str
    attendees:           list[str]        = Field(default_factory=list)
    tags:                list[str]        = Field(default_factory=list)
    summary:             str              = ""
    decisions:           str              = ""
    risks:               str              = ""
    action_items:        str              = ""
    open_questions:      str              = ""
    stakeholder_signals: str              = ""
    raw_transcript:      str              = ""
    domain:              str              = "meetings"


class DeliveryState(BaseModel):
    sprint:              str              = ""
    goal:                str              = ""
    start_date:          str              = ""
    end_date:            str              = ""
    velocity:            Optional[int]    = None
    capacity:            Optional[int]    = None
    risks:               str              = ""
    blockers:            str              = ""
    readiness:           str              = ""
    next_actions:        str              = ""
    domain:              str              = "delivery"


# ---------------------------------------------------------------------------
# Generic chunk (what gets stored in ChromaDB)
# ---------------------------------------------------------------------------

class MemoryChunk(BaseModel):
    chunk_id:   str
    item_id:    str
    domain:     str
    title:      str
    text:       str
    metadata:   dict[str, Any] = Field(default_factory=dict)
    file_path:  str            = ""
