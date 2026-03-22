"""
totality-query — Semantic search CLI for the Totality memory.

Usage:
    python scripts/query.py "what authentication approach did we decide on?"
    python scripts/query.py "open risks" --domain risks --n 5
    python scripts/query.py --id DEC-001
    python scripts/query.py --primer              # print session primer
    python scripts/query.py --timeline --days 7   # print recent activity
    totality-query "sprint blockers"
"""

from __future__ import annotations

import sys

import click
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

console = Console()


@click.command()
@click.argument("query", required=False)
@click.option("--domain",   "-d", default=None,  help="Restrict to domain")
@click.option("--n",        "-n", default=8,     help="Number of results")
@click.option("--id",             default=None,  help="Fetch item by ID")
@click.option("--full",     is_flag=True,         help="Print full file content")
@click.option("--primer",   is_flag=True,         help="Print the Session Primer (temporal context)")
@click.option("--timeline", is_flag=True,         help="Print recent activity timeline")
@click.option("--days",     default=14,           help="Days back for --primer / --timeline")
@click.option("--path",           default=None,  help="Override memory root path")
def main(
    query: str | None,
    domain: str | None,
    n: int,
    id: str | None,
    full: bool,
    primer: bool,
    timeline: bool,
    days: int,
    path: str | None,
) -> None:
    """Search Totality AI memory."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    if primer:
        _print_primer(days)
        return

    if timeline:
        _print_timeline(days, domain)
        return

    if id:
        _fetch_by_id(id, full)
        return

    if not query:
        console.print("[yellow]Provide a search query, --id <ID>, --primer, or --timeline[/yellow]")
        sys.exit(1)

    _search(query, domain, n, full)


def _fetch_by_id(item_id: str, full: bool) -> None:
    from totality.retrieval.search import get_by_id, read_file_content
    chunks = get_by_id(item_id)
    if not chunks:
        console.print(f"[red]No item found: {item_id}[/red]")
        return
    if full:
        content = read_file_content(chunks[0].file_path)
        console.print(Panel(content, title=f"[cyan]{item_id}[/cyan]", expand=False))
    else:
        for c in chunks:
            console.print(Panel(c.text[:600], title=f"[cyan]{item_id}[/cyan] — chunk {c.chunk_id}", expand=False))


def _search(query: str, domain: str | None, n: int, full: bool) -> None:
    from totality.retrieval.search import search_memory, read_file_content

    console.print(f"\n[bold cyan]Query:[/bold cyan] {query}")
    if domain:
        console.print(f"[dim]Domain filter: {domain}[/dim]")
    console.print()

    results = search_memory(query, n_results=n, domain=domain)
    if not results:
        console.print("[yellow]No results found.[/yellow]")
        return

    for i, r in enumerate(results, 1):
        score_color = "green" if r.score > 0.75 else "yellow" if r.score > 0.50 else "red"
        header = (
            f"[{score_color}]{r.score:.2f}[/{score_color}]  "
            f"[bold]{r.domain.upper()}[/bold] / [cyan]{r.item_id}[/cyan]  "
            f"{r.title}"
        )
        if full:
            body = read_file_content(r.file_path)
        else:
            body = r.text[:500] + ("…" if len(r.text) > 500 else "")

        console.print(Panel(body, title=header, expand=False))

    console.print(f"\n[dim]{len(results)} result(s) returned.[/dim]\n")


def _print_primer(days: int) -> None:
    from totality.intelligence.timeline import generate_session_primer
    primer = generate_session_primer(days=days)
    console.print(Markdown(primer))


def _print_timeline(days: int, domain: str | None) -> None:
    from totality.intelligence.timeline import get_timeline
    tl     = get_timeline()
    events = tl.by_domain(domain, days) if domain else tl.since(days)
    if not events:
        console.print(f"[yellow]No events in the last {days} days.[/yellow]")
        return

    console.print(f"\n[bold cyan]Timeline — last {days} days[/bold cyan]"
                  + (f" [{domain}]" if domain else "") + "\n")
    last_date = ""
    for e in events:
        if e.date_str != last_date:
            console.print(f"[bold]{e.date_str}[/bold]")
            last_date = e.date_str
        icon_color = {
            "created":   "green",
            "updated":   "yellow",
            "processed": "cyan",
            "ingested":  "blue",
            "deleted":   "red",
        }.get(e.event_type, "white")
        console.print(
            f"  [{icon_color}]{e.event_type:10}[/{icon_color}] "
            f"[bold]{e.domain:12}[/bold] {e.item_id:12} {e.title}"
        )
    console.print(f"\n[dim]{len(events)} events.[/dim]\n")


if __name__ == "__main__":
    main()
