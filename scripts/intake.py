"""
totality-intake — Process documents dropped in the inbox.

Usage:
    totality-intake                          # process everything in inbox/
    totality-intake --dry-run                # preview without creating files
    totality-intake --file path/to/doc.md    # process one file
    totality-intake --type meeting           # force document type
    totality-intake --stdin                  # read from stdin
    echo "We decided to use Redis" | totality-intake --stdin
"""

from __future__ import annotations

import sys
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box

console = Console()

DOC_TYPE_CHOICES = [
    "auto", "llm_conversation", "meeting_transcript", "jira_export",
    "requirements", "architecture_adr", "personal_notes", "generic",
]


@click.command()
@click.option("--file",     "-f", default=None,    help="Process a single file (path or - for stdin)")
@click.option("--stdin",    is_flag=True,           help="Read document from stdin")
@click.option("--dry-run",  is_flag=True,           help="Show what would be extracted without creating files")
@click.option("--type",     "-t", default="auto",  type=click.Choice(DOC_TYPE_CHOICES), help="Force document type")
@click.option("--title",          default=None,    help="Document title / filename hint for stdin input")
@click.option("--path",           default=None,    help="Override memory root path")
@click.option("--verbose", "-v",  is_flag=True,    help="Show skipped signals too")
def main(
    file:    str | None,
    stdin:   bool,
    dry_run: bool,
    type:    str,
    title:   str | None,
    path:    str | None,
    verbose: bool,
) -> None:
    """Process inbox documents into structured Totality AI memory."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.intelligence.intake import (
        process_inbox,
        process_inbox_file,
        process_content,
        DocType,
        detect_doc_type,
    )

    doc_type = None if type == "auto" else DocType(type)

    if dry_run:
        console.print("[yellow bold]DRY RUN — no files will be created[/yellow bold]\n")

    # ── stdin ──────────────────────────────────────────────────────────────
    if stdin or file == "-":
        content  = sys.stdin.read()
        filename = title or "stdin_document.txt"
        detected = doc_type or detect_doc_type(content, filename)
        console.print(f"\n[bold cyan]Processing stdin[/bold cyan] — detected: [green]{detected.value}[/green]\n")
        from totality.intelligence.intake import process_content
        report = process_content(content, filename=filename, doc_type=detected, dry_run=dry_run)
        _print_report(report, verbose)
        return

    # ── single file ────────────────────────────────────────────────────────
    if file:
        p = Path(file)
        if not p.exists():
            console.print(f"[red]File not found: {file}[/red]")
            sys.exit(1)

        # Copy into inbox so the git-aware processor can track it properly
        from totality.config import get_memory_root
        inbox = get_memory_root() / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        inbox_copy = inbox / p.name

        if not dry_run and p.resolve() != inbox_copy.resolve():
            import shutil as _shutil
            _shutil.copy2(str(p), str(inbox_copy))
            target = inbox_copy
        else:
            target = p

        content  = target.read_text(errors="replace")
        detected = doc_type or detect_doc_type(content, target.name)
        mode_tag = "[update — diff-aware]" if getattr(target, "_is_update", False) else ""
        console.print(f"\n[bold cyan]Processing:[/bold cyan] {target.name} → [green]{detected.value}[/green] {mode_tag}\n")

        from totality.intelligence.intake import process_inbox_file
        report = process_inbox_file(target, dry_run=dry_run) if not dry_run else \
                 process_content(content, filename=target.name, doc_type=detected, dry_run=True)

        _print_report(report, verbose)
        return

    # ── inbox ──────────────────────────────────────────────────────────────
    from totality.config import get_memory_root
    inbox = get_memory_root() / "inbox"
    files = [
        f for f in sorted(inbox.iterdir())
        if f.is_file()
        and f.name not in ("README.md", ".gitkeep")
        and f.suffix.lower() in (".md", ".txt", ".csv", ".json", ".text")
    ]

    if not files:
        console.print("[yellow]Inbox is empty. Drop files into totality_memory/inbox/ to process them.[/yellow]")
        return

    console.print(f"\n[bold cyan]Totality AI — Inbox Processing[/bold cyan]")
    console.print(f"Found [green]{len(files)}[/green] file(s) to process.\n")

    all_reports = []
    for f in files:
        content  = f.read_text(errors="replace")
        detected = doc_type or detect_doc_type(content, f.name)
        console.print(f"[bold]{f.name}[/bold] → [green]{detected.value}[/green]")

        from totality.intelligence.intake import process_inbox_file
        report = process_inbox_file(f, dry_run=dry_run)
        all_reports.append(report)
        _print_report(report, verbose, compact=True)

    _print_summary(all_reports)


# ---------------------------------------------------------------------------
# Rich formatting helpers
# ---------------------------------------------------------------------------

def _print_report(report, verbose: bool, compact: bool = False) -> None:
    from totality.intelligence.intake import IntakeReport

    title_line = (
        f"[bold]{report.doc_type}[/bold]  "
        f"— {report.signals_found} signal(s)  "
        f"→  {len(report.files_created)} created"
    )

    body_lines: list[str] = []

    if report.files_created:
        body_lines.append("[green]Created:[/green]")
        for f in report.files_created:
            body_lines.append(f"  [green]✦[/green] {f}")

    if report.errors:
        body_lines.append("[red]Errors:[/red]")
        for e in report.errors:
            body_lines.append(f"  [red]✗[/red] {e}")

    if verbose and report.skipped:
        body_lines.append("[dim]Skipped (low confidence / no writer):[/dim]")
        for s in report.skipped[:10]:
            body_lines.append(f"  [dim]·[/dim] {s}")

    if report.archived_to:
        body_lines.append(f"\n[dim]Archived → {report.archived_to}[/dim]")

    body = "\n".join(body_lines) if body_lines else report.summary
    console.print(Panel(body, title=title_line, expand=False))


def _print_summary(reports: list) -> None:
    total_files   = sum(len(r.files_created) for r in reports)
    total_signals = sum(r.signals_found for r in reports)
    total_errors  = sum(len(r.errors) for r in reports)

    table = Table(title="Intake Summary", box=box.SIMPLE)
    table.add_column("Source",   style="cyan")
    table.add_column("Type",     style="green")
    table.add_column("Signals",  justify="right")
    table.add_column("Created",  justify="right", style="green")
    table.add_column("Errors",   justify="right", style="red")

    for r in reports:
        table.add_row(
            Path(r.source_path).name,
            r.doc_type,
            str(r.signals_found),
            str(len(r.files_created)),
            str(len(r.errors)) if r.errors else "—",
        )

    table.add_row(
        "[bold]TOTAL[/bold]", "",
        f"[bold]{total_signals}[/bold]",
        f"[bold]{total_files}[/bold]",
        f"[bold]{total_errors}[/bold]" if total_errors else "[bold]—[/bold]",
    )

    console.print(table)
    console.print(
        f"\n[bold green]Done.[/bold green] "
        f"{len(reports)} file(s) processed, "
        f"{total_files} memory item(s) created.\n"
    )


if __name__ == "__main__":
    main()
