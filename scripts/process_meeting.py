"""
totality-meeting — Process a meeting transcript into structured memory.

Usage:
    python scripts/process_meeting.py transcript.txt --title "Sprint Planning" --date 2026-03-22
    echo "We decided to use PostgreSQL" | python scripts/process_meeting.py -
    totality-meeting transcript.txt
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()


@click.command()
@click.argument("source", default="-")
@click.option("--title",  "-t", default=None, help="Meeting title")
@click.option("--date",   "-d", default=None, help="Meeting date YYYY-MM-DD (default: today)")
@click.option("--path",         default=None, help="Override memory root path")
@click.option("--dry-run", is_flag=True,      help="Extract but do not save")
@click.option("--ingest",  is_flag=True, default=True, help="Auto-ingest after saving")
def main(
    source: str,
    title: str | None,
    date: str | None,
    path: str | None,
    dry_run: bool,
    ingest: bool,
) -> None:
    """Process a meeting transcript and store structured knowledge."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    # Read transcript
    if source == "-":
        transcript = sys.stdin.read()
    else:
        p = Path(source)
        if not p.exists():
            console.print(f"[red]File not found: {source}[/red]")
            sys.exit(1)
        transcript = p.read_text()

    if not transcript.strip():
        console.print("[red]Empty transcript.[/red]")
        sys.exit(1)

    title      = title or "Meeting"
    date_str   = date or str(__import__("datetime").date.today())

    console.print(f"\n[bold cyan]Processing meeting:[/bold cyan] {title} ({date_str})\n")

    from totality.intelligence.meeting import extract_from_transcript
    extract = extract_from_transcript(transcript, title=title, meeting_date=date_str)

    # Display results
    _print_section("Attendees",           ", ".join(extract.attendees) or "None detected")
    _print_signals("Decisions",           extract.decisions)
    _print_signals("Risks Raised",        extract.risks)
    _print_signals("Action Items",        extract.action_items)
    _print_signals("Open Questions",      extract.open_questions)
    _print_signals("Stakeholder Signals", extract.stakeholder_signals)

    if dry_run:
        console.print("\n[yellow]Dry run — nothing saved.[/yellow]")
        return

    from totality.mcp_server.server import _next_id
    from totality.intelligence.meeting import save_meeting_extract
    item_id  = _next_id("meetings")
    out_path = save_meeting_extract(extract, item_id, transcript)
    console.print(f"\n[green]Saved:[/green] {out_path}")

    if ingest:
        from totality.ingestion.indexer import ingest_file
        n = ingest_file(out_path, force=True)
        console.print(f"[green]Indexed:[/green] {n} chunks")

    console.print(f"\n[bold]Meeting ID:[/bold] {item_id}\n")


def _print_section(title: str, content: str) -> None:
    console.print(Panel(content, title=f"[bold]{title}[/bold]", expand=False))


def _print_signals(title: str, signals: list) -> None:
    if not signals:
        console.print(Panel("[dim]None detected.[/dim]", title=f"[bold]{title}[/bold]", expand=False))
        return
    lines = []
    for s in signals:
        prefix = f"[cyan]{s.speaker}:[/cyan] " if s.speaker else ""
        lines.append(f"• {prefix}{s.text}")
    console.print(Panel("\n".join(lines), title=f"[bold]{title}[/bold]", expand=False))


if __name__ == "__main__":
    main()
