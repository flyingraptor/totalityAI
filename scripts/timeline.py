"""
totality-timeline — Print and manage the temporal activity log.

Usage:
    python scripts/timeline.py                  # last 30 days
    python scripts/timeline.py --days 7         # last week
    python scripts/timeline.py --domain risks   # one domain
    python scripts/timeline.py --stale          # flag stale areas
    python scripts/timeline.py --aging          # show aging decisions
    totality-timeline
"""

from __future__ import annotations

import click
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

console = Console()


@click.command()
@click.option("--days",   "-d", default=30,   help="Look-back window in days")
@click.option("--domain",       default=None, help="Filter to one domain")
@click.option("--stale",  is_flag=True,        help="Show stale domain alerts")
@click.option("--aging",  is_flag=True,        help="Show decisions awaiting resolution")
@click.option("--primer", is_flag=True,        help="Print the full session primer")
@click.option("--path",         default=None, help="Override memory root path")
def main(
    days:   int,
    domain: str | None,
    stale:  bool,
    aging:  bool,
    primer: bool,
    path:   str | None,
) -> None:
    """Display the Totality AI temporal activity log."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.intelligence.timeline import (
        get_timeline,
        detect_staleness,
        aging_decisions,
        generate_session_primer,
    )

    tl = get_timeline()

    if primer:
        console.print(Markdown(generate_session_primer(days=days)))
        return

    if stale:
        alerts = detect_staleness(tl)
        if not alerts:
            console.print("[green]No stale areas detected.[/green]")
        else:
            table = Table(title="Stale Domain Alerts")
            table.add_column("Domain",       style="cyan")
            table.add_column("Last touched", style="yellow")
            table.add_column("Days silent",  justify="right", style="red")
            table.add_column("Message")
            for a in alerts:
                table.add_row(
                    a.domain,
                    a.last_touched or "never",
                    str(a.days_silent) if a.days_silent < 9999 else "∞",
                    a.message,
                )
            console.print(table)
        return

    if aging:
        decs = aging_decisions(tl)
        if not decs:
            console.print("[green]No aging decisions.[/green]")
        else:
            table = Table(title=f"Decisions Awaiting Resolution (>{aging_decisions.__module__})")
            table.add_column("ID",       style="cyan")
            table.add_column("Title")
            table.add_column("Status",   style="yellow")
            table.add_column("Age",      style="red")
            for d in decs:
                table.add_row(d["id"], d["title"], d["status"], d["age"])
            console.print(table)
        return

    # Default: show timeline
    events = tl.by_domain(domain, days) if domain else tl.since(days)
    if not events:
        console.print(f"[yellow]No recorded events in the last {days} days.[/yellow]")
        return

    console.print(f"\n[bold cyan]Totality Timeline — last {days} days"
                  + (f" [{domain}]" if domain else "") + "[/bold cyan]\n")

    last_date = ""
    for e in events:
        if e.date_str != last_date:
            console.print(f"\n[bold white]{e.date_str}[/bold white]")
            last_date = e.date_str
        icon, color = {
            "created":   ("✦", "green"),
            "updated":   ("↻", "yellow"),
            "processed": ("⚙", "cyan"),
            "ingested":  ("◈", "blue"),
            "deleted":   ("✗", "red"),
        }.get(e.event_type, ("·", "white"))
        console.print(
            f"  [{color}]{icon} {e.event_type:10}[/{color}]  "
            f"[bold]{e.domain:14}[/bold] [cyan]{e.item_id:12}[/cyan]  "
            f"{e.title}  [dim]({e.age})[/dim]"
        )

    console.print(f"\n[dim]{len(events)} event(s) total.[/dim]\n")


if __name__ == "__main__":
    main()
