"""
totality-ingest — Index memory files into the vector database.

Performs incremental ingestion: only re-indexes changed files.
Use --force to re-index everything.

Usage:
    python scripts/ingest.py
    python scripts/ingest.py --force
    python scripts/ingest.py --domain decisions
    totality-ingest
"""

from __future__ import annotations

import sys
import time

import click
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich.table import Table

console = Console()


@click.command()
@click.option("--force",  is_flag=True, help="Re-index all files even if unchanged")
@click.option("--domain", default=None, help="Ingest only a specific domain")
@click.option("--path",   default=None, help="Override memory root path")
@click.option("--stats",  is_flag=True, help="Print collection stats after ingestion")
def main(force: bool, domain: str | None, path: str | None, stats: bool) -> None:
    """Index Totality AI memory files into ChromaDB."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.config import get_memory_root
    root = get_memory_root()
    console.print(f"\n[bold cyan]Totality AI — Ingestion[/bold cyan]")
    console.print(f"Memory root: [green]{root}[/green]")

    if not root.exists():
        console.print("[red]Memory root not found. Run totality-setup first.[/red]")
        sys.exit(1)

    start = time.time()

    if domain:
        from totality.ingestion.parser import scan_domain
        from totality.ingestion.indexer import ingest_file
        total_chunks = 0
        total_files  = 0
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as prog:
            task = prog.add_task(f"Ingesting {domain}…", total=None)
            for file_path in scan_domain(domain):
                n = ingest_file(file_path, force=force)
                total_chunks += n
                total_files  += 1
                prog.update(task, description=f"Ingesting {domain} — {file_path.name}")
        console.print(f"  [green]✓[/green] {total_files} files → {total_chunks} chunks")
    else:
        from totality.ingestion.indexer import ingest_all
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), console=console) as prog:
            task = prog.add_task("Scanning and indexing…", total=None)
            summary = ingest_all(force=force)

        table = Table(title="Ingestion Summary")
        table.add_column("Domain",  style="cyan")
        table.add_column("Chunks",  justify="right", style="green")
        for dom, count in sorted(summary.items()):
            if count > 0:
                table.add_row(dom, str(count))
        total = sum(summary.values())
        table.add_row("[bold]TOTAL[/bold]", f"[bold]{total}[/bold]")
        console.print(table)

    elapsed = time.time() - start
    console.print(f"\n[bold green]Done[/bold green] in {elapsed:.1f}s")

    if stats:
        from totality.ingestion.indexer import collection_stats
        s = collection_stats()
        console.print(f"\n[bold]Collection stats:[/bold] {s}")


if __name__ == "__main__":
    main()
