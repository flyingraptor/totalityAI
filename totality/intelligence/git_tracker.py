"""
Git integration for Totality AI memory.

The totality_memory/ folder is its own git repository — independent of whatever
git repo the project lives in. This gives us:

  - Full audit trail of every memory file created or updated
  - Exact diffs when a document is re-submitted to the inbox
  - Ability to ask "how did DEC-001 evolve?" and get the real answer
  - Diff-aware intake: re-submitted documents only generate signals from
    the *changed* sections, preventing duplicate memory items
  - Git commit messages become rich session primer entries

Public API:
  ensure_repo(root)            → initialise git repo if not already one
  repo_status(root)            → {new, modified, deleted, untracked} file lists
  get_inbox_diff(root, path)   → diff text for a re-submitted inbox file
  stage_and_commit(root, msg)  → git add -A && git commit
  get_log(root, path, n)       → structured commit log
  get_item_history(root, item_id) → full evolution of a memory item
  get_diff_since(root, since)  → what changed in memory since a date/commit
  extract_added_lines(diff)    → pull '+' lines from a unified diff
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, date
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Low-level git runner
# ---------------------------------------------------------------------------

class GitError(RuntimeError):
    pass


def _git(root: Path, *args: str, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(root)] + list(args)
    return subprocess.run(
        cmd,
        capture_output=capture,
        text=True,
        check=check,
    )


def _git_out(root: Path, *args: str) -> str:
    """Run git and return stdout, empty string on error."""
    try:
        result = _git(root, *args, check=False)
        return result.stdout.strip()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Repository initialisation
# ---------------------------------------------------------------------------

MEMORY_GITIGNORE = """\
# Totality AI — memory repo .gitignore
# Vector DB data (large; regenerate with: totality-ingest --force)
index/chroma/
index/.ingest_state.json
index/.jira_workspace.json

# Processed inbox archives (already archived to inbox/processed/)
inbox/processed/
"""


def is_repo(root: Path) -> bool:
    result = _git(root, "rev-parse", "--is-inside-work-tree", check=False)
    return result.returncode == 0 and result.stdout.strip() == "true"


def ensure_repo(root: Path) -> bool:
    """
    Ensure totality_memory/ is a git repository.
    Creates .gitignore, makes initial commit if needed.
    Returns True if a new repo was created, False if it already existed.
    """
    root.mkdir(parents=True, exist_ok=True)

    if is_repo(root):
        return False

    # Init
    _git(root, "init", "-b", "main", check=False)

    # Configure a local identity so commits don't fail on bare systems
    _git(root, "config", "user.email", "totality-ai@local", check=False)
    _git(root, "config", "user.name",  "Totality AI",        check=False)

    # Write .gitignore
    gi = root / ".gitignore"
    if not gi.exists():
        gi.write_text(MEMORY_GITIGNORE)

    # Initial commit (if there are any files)
    _git(root, "add", "-A", check=False)
    result = _git(root, "status", "--porcelain", check=False)
    if result.stdout.strip():
        _git(root, "commit", "-m", "chore: initialise Totality AI memory repo", check=False)

    return True


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

@dataclass
class RepoStatus:
    new:       list[str] = field(default_factory=list)
    modified:  list[str] = field(default_factory=list)
    deleted:   list[str] = field(default_factory=list)
    untracked: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.new or self.modified or self.deleted or self.untracked)

    def to_dict(self) -> dict:
        return {
            "new":       self.new,
            "modified":  self.modified,
            "deleted":   self.deleted,
            "untracked": self.untracked,
            "total_changes": len(self.new) + len(self.modified) + len(self.deleted),
        }


def repo_status(root: Path) -> RepoStatus:
    """Return categorised list of changed/untracked files."""
    if not is_repo(root):
        return RepoStatus()

    out    = _git_out(root, "status", "--porcelain")
    status = RepoStatus()

    for line in out.splitlines():
        if len(line) < 4:
            continue
        code = line[:2]
        path = line[3:].strip().strip('"')
        if code.strip() in ("A", "??"):
            status.untracked.append(path)
        elif "M" in code:
            status.modified.append(path)
        elif "D" in code:
            status.deleted.append(path)
        elif code.strip() == "R":
            status.modified.append(path)  # rename treated as modify

    return status


# ---------------------------------------------------------------------------
# Diffing
# ---------------------------------------------------------------------------

def get_inbox_diff(root: Path, inbox_path: Path) -> Optional[str]:
    """
    Return the unified diff for an inbox file vs its last committed version.
    Returns None if the file is new (no previous version in git).
    """
    if not is_repo(root):
        return None

    rel = inbox_path.relative_to(root) if inbox_path.is_absolute() else inbox_path

    # Check if the file is tracked
    tracked = _git_out(root, "ls-files", str(rel))
    if not tracked:
        return None  # new file, no diff available

    diff = _git_out(root, "diff", "HEAD", "--", str(rel))
    return diff if diff else None


def extract_added_lines(diff_text: str, include_context: bool = True) -> str:
    """
    Extract added (+) and optionally context lines from a unified diff.
    Returns plain text — the new/changed content to process.
    """
    if not diff_text:
        return ""

    lines: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith("+++") or line.startswith("---") or line.startswith("@@"):
            continue
        if line.startswith("+"):
            lines.append(line[1:])          # strip leading '+'
        elif include_context and line.startswith(" "):
            lines.append(line[1:])          # context line
        # '-' lines (removed) are intentionally skipped

    return "\n".join(lines)


def get_diff_since(root: Path, since: str) -> str:
    """
    Return the unified diff of all memory changes since a date or commit ref.
    `since` can be: "2026-03-15", "HEAD~5", "abc1234", "1 week ago"
    """
    if not is_repo(root):
        return "No git repository found."

    # Resolve date strings to git log format
    if re.match(r"\d{4}-\d{2}-\d{2}", since):
        ref = _git_out(root, "log", f"--before={since}", "--format=%H", "-1")
        if not ref:
            return f"No commits found before {since}."
        since_ref = ref
    else:
        since_ref = since

    return _git_out(root, "diff", since_ref, "HEAD", "--stat") + "\n\n" + \
           _git_out(root, "diff", since_ref, "HEAD")


# ---------------------------------------------------------------------------
# Committing
# ---------------------------------------------------------------------------

def stage_and_commit(root: Path, message: str, paths: Optional[list[Path]] = None) -> Optional[str]:
    """
    Stage files and commit. Returns the short commit hash, or None if nothing to commit.
    """
    if not is_repo(root):
        ensure_repo(root)

    if paths:
        for p in paths:
            _git(root, "add", str(p), check=False)
    else:
        _git(root, "add", "-A", check=False)

    status = _git_out(root, "status", "--porcelain")
    if not status:
        return None  # nothing to commit

    _git(root, "commit", "-m", message, check=False)
    return _git_out(root, "rev-parse", "--short", "HEAD")


def commit_intake_result(
    root:          Path,
    source_files:  list[str],
    created_files: list[str],
    doc_type:      str,
) -> Optional[str]:
    """Commit an intake run with a descriptive message."""
    sources = ", ".join(Path(f).name for f in source_files[:3])
    if len(source_files) > 3:
        sources += f" +{len(source_files)-3} more"
    msg = (
        f"intake({doc_type}): {len(created_files)} item(s) from {sources}\n\n"
        + "\n".join(f"  + {f}" for f in created_files[:20])
    )
    return stage_and_commit(root, msg)


# ---------------------------------------------------------------------------
# Log & history
# ---------------------------------------------------------------------------

@dataclass
class CommitEntry:
    hash:    str
    short:   str
    date:    str
    author:  str
    message: str
    files_changed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "hash":          self.hash,
            "short":         self.short,
            "date":          self.date,
            "author":        self.author,
            "message":       self.message,
            "files_changed": self.files_changed,
        }

    def one_line(self) -> str:
        return f"[{self.short}] {self.date}  {self.message.splitlines()[0][:80]}"


def get_log(
    root:     Path,
    path:     Optional[Path] = None,
    n:        int = 20,
    since:    Optional[str] = None,
) -> list[CommitEntry]:
    """Return structured git log entries."""
    if not is_repo(root):
        return []

    args = ["log", f"-{n}", "--format=%H|%h|%ai|%an|%s"]
    if since:
        args.append(f"--after={since}")
    if path:
        rel = path.relative_to(root) if path.is_absolute() else path
        args += ["--", str(rel)]

    out = _git_out(root, *args)
    if not out:
        return []

    entries: list[CommitEntry] = []
    for line in out.splitlines():
        parts = line.split("|", 4)
        if len(parts) < 5:
            continue
        h, short, dt, author, msg = parts
        # Get files changed in this commit
        files_out = _git_out(root, "diff-tree", "--no-commit-id", "-r", "--name-only", h)
        entries.append(CommitEntry(
            hash    = h,
            short   = short,
            date    = dt[:19],
            author  = author,
            message = msg,
            files_changed = files_out.splitlines(),
        ))
    return entries


def get_item_history(root: Path, item_id: str) -> list[dict]:
    """
    Return the full git history for a specific memory item (by ID).
    Shows every version the file has been through, with diffs.
    """
    if not is_repo(root):
        return []

    # Find the file by scanning for item_id in tracked files
    all_files = _git_out(root, "ls-files").splitlines()
    matching  = [f for f in all_files if item_id.lower() in f.lower()]

    if not matching:
        return [{"error": f"No tracked file found for item ID: {item_id}"}]

    history: list[dict] = []
    for file_path in matching:
        log_out = _git_out(root, "log", "--follow", "--format=%H|%h|%ai|%s", "--", file_path)
        for line in log_out.splitlines():
            parts = line.split("|", 3)
            if len(parts) < 4:
                continue
            h, short, dt, msg = parts

            # Get the diff for this commit
            diff = _git_out(root, "show", "--stat", h, "--", file_path)

            history.append({
                "commit":    short,
                "date":      dt[:19],
                "message":   msg,
                "file":      file_path,
                "diff_stat": diff,
            })

    return history


# ---------------------------------------------------------------------------
# Inbox-specific: detect re-submitted files
# ---------------------------------------------------------------------------

def find_previous_inbox_version(root: Path, filename: str) -> Optional[str]:
    """
    Check if a filename was previously committed in the inbox (before being archived).
    Returns the blob content of the last known version, or None.
    """
    if not is_repo(root):
        return None

    # Check git log for any prior appearance of this filename in inbox/
    log_out = _git_out(root, "log", "--format=%H", "--all", "--", f"inbox/{filename}")
    if not log_out:
        return None

    last_commit = log_out.splitlines()[0]
    content = _git_out(root, "show", f"{last_commit}:inbox/{filename}")
    return content if content else None


def diff_inbox_content(old_content: str, new_content: str) -> str:
    """
    Compute a unified diff between old and new content in memory
    (without needing a file on disk).
    """
    import difflib
    old_lines = old_content.splitlines(keepends=True)
    new_lines = new_content.splitlines(keepends=True)
    diff = list(difflib.unified_diff(
        old_lines, new_lines,
        fromfile="previous_version",
        tofile="new_version",
        lineterm="",
    ))
    return "\n".join(diff)
