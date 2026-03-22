"""
totality-workspace — Manage multiple project workspaces.

Registry: ~/.totality/registry.json  (global, outside any project)

Commands:
    totality-workspace list                          # show all registered projects
    totality-workspace add my-project /path/memory  # register a project
    totality-workspace add my-project .              # register ./totality_memory
    totality-workspace init my-project /path         # register + run setup
    totality-workspace switch my-project             # set active project
    totality-workspace current                       # show active project
    totality-workspace remove my-project             # unregister (no data deleted)
    totality-workspace rename old-name new-name      # rename a workspace
    totality-workspace path                          # print the active memory path (for scripts)
    totality-workspace link                          # stamp .cursor/mcp.json into current directory
    totality-workspace link /path/to/other-repo      # link another repo to the active workspace
    totality-workspace link /path/to/repo -w name    # link to a specific workspace by name
"""

from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box

console = Console()


@click.group()
def main() -> None:
    """Manage Totality AI workspaces (multi-project registry)."""
    pass


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------

@main.command("list")
def cmd_list() -> None:
    """Show all registered workspaces."""
    from totality.workspace import Registry
    reg = Registry.load()

    if not reg.projects:
        console.print(
            "[yellow]No workspaces registered.[/yellow]\n"
            "Add one with: [bold]totality-workspace add <name> <memory-path>[/bold]"
        )
        return

    table = Table(title="Totality AI Workspaces", box=box.SIMPLE_HEAVY)
    table.add_column("",       width=2)
    table.add_column("Name",   style="cyan", no_wrap=True)
    table.add_column("Memory path")
    table.add_column("Description", style="dim")
    table.add_column("Created",  style="dim", no_wrap=True)
    table.add_column("Status",   no_wrap=True)

    for entry in reg.list_all():
        active_marker = "[green]▶[/green]" if entry["active"] else " "
        name_style    = "[bold green]" + entry["name"] + "[/bold green]" if entry["active"] else entry["name"]
        status        = "[green]exists[/green]" if entry["exists"] else "[red]missing[/red]"
        table.add_row(
            active_marker,
            name_style,
            entry["memory_path"],
            entry["description"] or "—",
            entry["created"],
            status,
        )

    console.print(table)
    if reg.active:
        console.print(f"\n[dim]Active: [green]{reg.active}[/green][/dim]")


# ---------------------------------------------------------------------------
# add
# ---------------------------------------------------------------------------

@main.command("add")
@click.argument("name")
@click.argument("memory_path", default=".")
@click.option("--description", "-d", default="", help="Short description")
@click.option("--activate",    is_flag=True,      help="Also switch to this workspace")
def cmd_add(name: str, memory_path: str, description: str, activate: bool) -> None:
    """Register a project workspace.

    MEMORY_PATH can be:
      - An absolute path to a totality_memory folder
      - '.'  to use ./totality_memory (current directory)
      - A relative path (resolved from cwd)

    Examples:
      totality-workspace add my-project /home/user/projects/my-project/totality_memory
      totality-workspace add my-project .
      totality-workspace add client-x /data/client-x/memory --activate
    """
    from totality.workspace import Registry

    # Resolve "." to ./totality_memory
    resolved = Path(memory_path).expanduser()
    if not resolved.is_absolute():
        resolved = Path.cwd() / resolved
    if resolved.name != "totality_memory" and not resolved.exists():
        candidate = resolved / "totality_memory"
        if candidate.exists() or str(memory_path) == ".":
            resolved = candidate

    reg   = Registry.load()
    entry = reg.add(name=name, memory_path=str(resolved), description=description, set_active=activate)

    console.print(
        f"\n[green]✦[/green] Registered [bold cyan]{name}[/bold cyan]\n"
        f"   Path: {entry.memory_path}\n"
        f"   Exists: {'[green]yes[/green]' if entry.exists else '[yellow]no — run totality-workspace init to create it[/yellow]'}"
    )
    if activate or reg.active == name:
        console.print(f"   [green]Now active.[/green]")

    if not entry.exists:
        console.print(
            f"\n[dim]Tip: run [bold]totality-workspace init {name} {memory_path}[/bold] "
            f"to create and set up the memory folder.[/dim]"
        )


# ---------------------------------------------------------------------------
# init (add + setup)
# ---------------------------------------------------------------------------

@main.command("init")
@click.argument("name")
@click.argument("memory_path", default=".")
@click.option("--description", "-d", default="", help="Short description")
def cmd_init(name: str, memory_path: str, description: str) -> None:
    """Register AND initialise a new workspace (add + totality-setup).

    Creates the memory folder structure and templates, then switches to it.
    """
    import os
    from totality.workspace import Registry

    resolved = Path(memory_path).expanduser()
    if not resolved.is_absolute():
        resolved = Path.cwd() / resolved
    if resolved.name != "totality_memory":
        resolved = resolved / "totality_memory"

    reg   = Registry.load()
    entry = reg.add(name=name, memory_path=str(resolved), description=description, set_active=True)

    console.print(f"\n[bold cyan]Initialising workspace:[/bold cyan] {name}")
    console.print(f"Memory path: {entry.memory_path}\n")

    # Run setup with the correct path
    os.environ["TOTALITY_MEMORY_PATH"] = entry.memory_path
    from scripts.setup_memory import main as setup_main
    from click.testing import CliRunner
    runner = CliRunner()
    result = runner.invoke(setup_main, ["--path", entry.memory_path])
    if result.output:
        console.print(result.output)

    console.print(f"\n[green]✦ Workspace '{name}' is ready and active.[/green]")
    console.print(f"[dim]Drop documents in {entry.memory_path}/inbox/ and run totality-intake[/dim]")


# ---------------------------------------------------------------------------
# switch
# ---------------------------------------------------------------------------

@main.command("switch")
@click.argument("name")
def cmd_switch(name: str) -> None:
    """Switch the active workspace."""
    from totality.workspace import Registry
    reg = Registry.load()
    try:
        entry = reg.switch(name)
        console.print(
            f"\n[green]▶[/green] Switched to [bold cyan]{name}[/bold cyan]\n"
            f"   {entry.memory_path}\n"
        )
        if not entry.exists:
            console.print(f"[yellow]Warning: memory path does not exist yet.[/yellow]")
    except KeyError as e:
        console.print(f"[red]{e}[/red]")
        _print_available(reg)


# ---------------------------------------------------------------------------
# current
# ---------------------------------------------------------------------------

@main.command("current")
def cmd_current() -> None:
    """Show the currently active workspace."""
    from totality.workspace import Registry
    from totality.config import get_memory_root
    import os

    reg    = Registry.load()
    active = reg.get_active()
    env    = os.environ.get("TOTALITY_MEMORY_PATH")

    if env:
        console.print(
            Panel(
                f"[yellow]TOTALITY_MEMORY_PATH env override active:[/yellow]\n{env}",
                title="Active Workspace",
                expand=False,
            )
        )
        return

    if active:
        console.print(
            Panel(
                f"[bold cyan]{active.name}[/bold cyan]\n"
                f"Path:  {active.memory_path}\n"
                f"Desc:  {active.description or '—'}\n"
                f"Exists: {'[green]yes[/green]' if active.exists else '[red]no[/red]'}",
                title="Active Workspace",
                expand=False,
            )
        )
    else:
        console.print(
            Panel(
                f"[dim]No active workspace in registry.[/dim]\n"
                f"Using default: [cyan]{get_memory_root()}[/cyan]",
                title="Active Workspace",
                expand=False,
            )
        )


# ---------------------------------------------------------------------------
# remove
# ---------------------------------------------------------------------------

@main.command("remove")
@click.argument("name")
@click.option("--yes", is_flag=True, help="Skip confirmation")
def cmd_remove(name: str, yes: bool) -> None:
    """Unregister a workspace (memory files are NOT deleted)."""
    from totality.workspace import Registry
    reg = Registry.load()

    if name not in reg.projects:
        console.print(f"[red]Workspace '{name}' not found.[/red]")
        _print_available(reg)
        return

    entry = reg.projects[name]
    if not yes:
        console.print(f"Remove [bold]{name}[/bold] → {entry.memory_path}?")
        console.print("[dim](Files will NOT be deleted)[/dim]")
        if not click.confirm("Continue?"):
            return

    reg.remove(name)
    console.print(f"[green]Removed '{name}' from registry.[/green]")
    if reg.active:
        console.print(f"[dim]Active workspace is now: {reg.active}[/dim]")


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------

@main.command("rename")
@click.argument("old_name")
@click.argument("new_name")
def cmd_rename(old_name: str, new_name: str) -> None:
    """Rename a workspace entry."""
    from totality.workspace import Registry
    reg = Registry.load()
    try:
        entry = reg.rename(old_name, new_name)
        console.print(f"[green]Renamed '{old_name}' → '{new_name}'[/green]")
    except (KeyError, ValueError) as e:
        console.print(f"[red]{e}[/red]")


# ---------------------------------------------------------------------------
# link — stamp .cursor/mcp.json into any repo pointing at a workspace
# ---------------------------------------------------------------------------

MCP_TEMPLATE = """\
{{
  "mcpServers": {{
    "totality-ai": {{
      "command": "{python}",
      "args": ["-m", "totality.mcp_server.server"],
      "cwd": "{server_cwd}",
      "env": {{
        "TOTALITY_MEMORY_PATH": "{memory_path}"
      }}
    }}
  }}
}}
"""


@main.command("link")
@click.argument("repo_path", default=".")
@click.option("--workspace", "-w", default=None, help="Workspace name (default: active)")
@click.option("--force",     is_flag=True,         help="Overwrite existing .cursor/mcp.json")
def cmd_link(repo_path: str, workspace: str | None, force: bool) -> None:
    """Write .cursor/mcp.json into a repo directory, pointing at a workspace.

    Run this in every repository that belongs to the same project so they
    all share the same memory — regardless of which repo you have open in Cursor.

    Examples:
      totality-workspace link                              # link current directory to active workspace
      totality-workspace link /path/to/other-repo         # link another repo
      totality-workspace link /path/to/repo -w my-project # use a specific workspace
    """
    import sys
    from totality.workspace import Registry

    reg = Registry.load()

    # Resolve workspace
    if workspace:
        entry = reg.get(workspace)
        if not entry:
            console.print(f"[red]Workspace '{workspace}' not found.[/red]")
            _print_available(reg)
            return
    else:
        entry = reg.get_active()
        if not entry:
            console.print("[red]No active workspace. Pass --workspace or run totality-workspace switch.[/red]")
            return

    # Resolve repo path
    target = Path(repo_path).expanduser().resolve()
    if not target.exists():
        console.print(f"[red]Directory not found: {target}[/red]")
        return
    if not target.is_dir():
        console.print(f"[red]{target} is not a directory.[/red]")
        return

    cursor_dir = target / ".cursor"
    mcp_file   = cursor_dir / "mcp.json"

    if mcp_file.exists() and not force:
        console.print(f"[yellow].cursor/mcp.json already exists in {target}[/yellow]")
        console.print("[dim]Use --force to overwrite.[/dim]")
        # Show what's there now
        try:
            import json
            existing = json.loads(mcp_file.read_text())
            existing_path = (existing.get("mcpServers", {})
                             .get("totality-ai", {}).get("env", {})
                             .get("TOTALITY_MEMORY_PATH", "?"))
            console.print(f"[dim]Currently pointing to: {existing_path}[/dim]")
        except Exception:
            pass
        return

    cursor_dir.mkdir(exist_ok=True)

    python_path = sys.executable
    server_cwd  = str(Path(__file__).parent.parent.resolve())

    content = MCP_TEMPLATE.format(
        python      = python_path,
        server_cwd  = server_cwd,
        memory_path = entry.memory_path,
    )
    mcp_file.write_text(content)

    console.print(
        f"\n[green]✦ Linked[/green] [bold]{target.name}[/bold] → workspace [bold cyan]{entry.name}[/bold cyan]\n"
        f"   Memory:  {entry.memory_path}\n"
        f"   Config:  {mcp_file}\n"
    )
    console.print("[dim]Restart Cursor in this repo to pick up the new MCP config.[/dim]")


# ---------------------------------------------------------------------------
# path (machine-readable output for shell scripts)
# ---------------------------------------------------------------------------

@main.command("path")
@click.argument("name", required=False)
def cmd_path(name: str | None) -> None:
    """Print the memory path of a workspace (default: active).

    Useful in shell scripts:
      export TOTALITY_MEMORY_PATH=$(totality-workspace path my-project)
    """
    from totality.workspace import Registry
    reg = Registry.load()

    if name:
        entry = reg.get(name)
        if not entry:
            raise SystemExit(f"Workspace '{name}' not found.")
        print(entry.memory_path)
    else:
        from totality.config import get_memory_root
        print(get_memory_root())


# ---------------------------------------------------------------------------
# helper
# ---------------------------------------------------------------------------

def _print_available(reg) -> None:
    names = list(reg.projects.keys())
    if names:
        console.print(f"[dim]Available: {', '.join(names)}[/dim]")
    else:
        console.print("[dim]No workspaces registered.[/dim]")


if __name__ == "__main__":
    main()
