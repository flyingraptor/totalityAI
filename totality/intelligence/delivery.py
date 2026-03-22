"""Delivery readiness assessment and sprint state reporting."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import frontmatter

from totality.config import get_memory_root
from totality.retrieval.search import SearchResult, search_memory, get_by_domain


# ---------------------------------------------------------------------------
# Scoring weights
# ---------------------------------------------------------------------------

RISK_WEIGHT: dict[str, float] = {
    "critical": 0.40,
    "high":     0.20,
    "medium":   0.05,
    "low":      0.00,
}

BLOCKER_PENALTY = 0.25   # per open blocker


@dataclass
class DeliverabilityReport:
    feature:            str
    score:              float            # 0.0 → 1.0
    verdict:            str              # RED / AMBER / GREEN
    related_decisions:  list[dict]       = field(default_factory=list)
    open_risks:         list[dict]       = field(default_factory=list)
    blockers:           list[dict]       = field(default_factory=list)
    incomplete_work:    list[dict]       = field(default_factory=list)
    missing_decisions:  list[str]        = field(default_factory=list)
    notes:              list[str]        = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "feature":           self.feature,
            "readiness_score":   round(self.score, 2),
            "verdict":           self.verdict,
            "related_decisions": self.related_decisions,
            "open_risks":        self.open_risks,
            "blockers":          self.blockers,
            "incomplete_work":   self.incomplete_work,
            "notes":             self.notes,
        }

    def summary(self) -> str:
        lines = [
            f"## Delivery Readiness: {self.feature}",
            f"**Score**: {self.score:.0%}  |  **Verdict**: {self.verdict}",
            "",
            f"**Decisions found**: {len(self.related_decisions)}",
            f"**Open risks**: {len(self.open_risks)}",
            f"**Blockers**: {len(self.blockers)}",
            f"**Incomplete work items**: {len(self.incomplete_work)}",
        ]
        if self.notes:
            lines += ["", "**Notes:**"] + [f"- {n}" for n in self.notes]
        return "\n".join(lines)


def _verdict(score: float) -> str:
    if score >= 0.75:
        return "GREEN"
    if score >= 0.45:
        return "AMBER"
    return "RED"


def _open_risks(feature: str, n: int = 10) -> list[SearchResult]:
    results = search_memory(feature, n_results=n, domain="risks")
    return [r for r in results if "open" in r.metadata.get("status", "").lower()]


def _blockers_for_feature(feature: str, n: int = 10) -> list[SearchResult]:
    all_work = search_memory(feature, n_results=n, domain="work")
    return [
        r for r in all_work
        if "blocked" in r.metadata.get("status", "").lower()
        or "blocker" in r.metadata.get("tags", "").lower()
    ]


def _incomplete_work(feature: str, n: int = 15) -> list[SearchResult]:
    all_work = search_memory(feature, n_results=n, domain="work")
    done_statuses = {"done", "cancelled"}
    return [
        r for r in all_work
        if r.metadata.get("status", "").lower() not in done_statuses
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def assess_delivery_readiness(feature: str) -> DeliverabilityReport:
    """Assess delivery readiness for a feature by querying memory domains."""
    decisions  = search_memory(feature, n_results=8, domain="decisions")
    open_risks = _open_risks(feature)
    blockers   = _blockers_for_feature(feature)
    incomplete = _incomplete_work(feature)

    score = 1.0

    # Penalise for open risks weighted by impact
    for r in open_risks:
        impact  = r.metadata.get("tags", "").lower()
        penalty = 0.0
        for level, w in RISK_WEIGHT.items():
            if level in impact or level in r.text.lower():
                penalty = w
                break
        if penalty == 0.0:
            penalty = RISK_WEIGHT["medium"]
        score -= penalty

    # Penalise for each blocker
    score -= len(blockers) * BLOCKER_PENALTY

    # Penalise for incomplete work (small penalty per item)
    score -= len(incomplete) * 0.03

    # Boost slightly if accepted decisions exist
    accepted = [d for d in decisions if "accepted" in d.metadata.get("status", "").lower()]
    score += len(accepted) * 0.02

    score = max(0.0, min(1.0, score))

    notes: list[str] = []
    if not decisions:
        notes.append("No related decisions found — ensure architectural decisions are recorded.")
    if not accepted:
        notes.append("No accepted decisions — some decisions may still be proposed.")

    return DeliverabilityReport(
        feature           = feature,
        score             = score,
        verdict           = _verdict(score),
        related_decisions = [d.to_dict() for d in decisions[:5]],
        open_risks        = [r.to_dict() for r in open_risks[:5]],
        blockers          = [b.to_dict() for b in blockers[:5]],
        incomplete_work   = [w.to_dict() for w in incomplete[:5]],
        notes             = notes,
    )


# ---------------------------------------------------------------------------
# Sprint state
# ---------------------------------------------------------------------------

def get_current_sprint_state() -> dict[str, Any]:
    """Read totality_memory/delivery/current_sprint.md and return parsed state."""
    sprint_file = get_memory_root() / "delivery" / "current_sprint.md"
    if not sprint_file.exists():
        return {"error": "current_sprint.md not found. Run setup or create it manually."}

    try:
        post = frontmatter.load(str(sprint_file))
    except Exception as e:
        return {"error": str(e)}

    meta = dict(post.metadata)
    meta["body"] = post.content.strip()
    return meta


def list_all_blockers() -> list[dict[str, Any]]:
    """Return all work items marked as blocked across the memory."""
    work_items = get_by_domain("work")
    blockers: list[dict[str, Any]] = []
    for item in work_items:
        status = item.metadata.get("status", "").lower()
        tags   = item.metadata.get("tags", "").lower()
        if "blocked" in status or "blocker" in tags:
            blockers.append(item.to_dict())
    return blockers
