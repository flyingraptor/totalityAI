"""Detect potential contradictions between new content and existing decisions/risks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from totality.retrieval.search import SearchResult, search_memory

# Similarity threshold above which two items are considered potentially conflicting
CONFLICT_THRESHOLD = 0.82


@dataclass
class ConflictReport:
    new_title:       str
    new_domain:      str
    conflicting_id:  str
    conflicting_title: str
    conflicting_domain: str
    similarity:      float
    excerpt:         str

    def to_dict(self) -> dict:
        return {
            "new_title":           self.new_title,
            "new_domain":          self.new_domain,
            "conflicting_id":      self.conflicting_id,
            "conflicting_title":   self.conflicting_title,
            "conflicting_domain":  self.conflicting_domain,
            "similarity":          round(self.similarity, 4),
            "excerpt":             self.excerpt[:400],
        }

    def __str__(self) -> str:
        return (
            f"⚠  Potential conflict with {self.conflicting_domain.upper()}/"
            f"{self.conflicting_id} — '{self.conflicting_title}' "
            f"(similarity={self.similarity:.2f})\n"
            f"   Excerpt: {self.excerpt[:200]}"
        )


def check_contradictions(
    title: str,
    content: str,
    domains: Optional[list[str]] = None,
    top_k: int = 5,
) -> list[ConflictReport]:
    """Search for existing entries that contradict or conflict with new content."""
    query = f"{title}\n{content}"
    domains = domains or ["decisions", "risks", "requirements"]

    reports: list[ConflictReport] = []
    seen_ids: set[str] = set()

    for domain in domains:
        results = search_memory(query, n_results=top_k, domain=domain)
        for r in results:
            if r.score >= CONFLICT_THRESHOLD and r.item_id not in seen_ids:
                seen_ids.add(r.item_id)
                reports.append(
                    ConflictReport(
                        new_title          = title,
                        new_domain         = domain,
                        conflicting_id     = r.item_id,
                        conflicting_title  = r.title,
                        conflicting_domain = r.domain,
                        similarity         = r.score,
                        excerpt            = r.text,
                    )
                )

    reports.sort(key=lambda x: x.similarity, reverse=True)
    return reports


def format_conflict_summary(reports: list[ConflictReport]) -> str:
    if not reports:
        return "No contradictions detected."
    lines = [f"Found {len(reports)} potential conflict(s):"]
    for r in reports:
        lines.append(str(r))
    return "\n".join(lines)
