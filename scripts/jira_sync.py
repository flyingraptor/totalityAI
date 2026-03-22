"""
totality-jira — Automatic Jira integration.

Commands:
    totality-jira configure          # set up Jira credentials (interactive)
    totality-jira setup              # set JQL / project key for this workspace
    totality-jira sync               # incremental sync (only changes since last run)
    totality-jira sync --full        # full sync (ignore last-sync timestamp)
    totality-jira sync --jql "..."   # custom JQL override
    totality-jira watch              # continuous sync in background
    totality-jira status             # show config and last-sync info
    totality-jira test               # verify connection and list accessible projects
    totality-jira fetch KEY-123      # fetch a single issue by key
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskID
from rich.table import Table
from rich import box

console = Console()


@click.group()
def main() -> None:
    """Totality AI — Jira integration."""
    pass


# ---------------------------------------------------------------------------
# configure
# ---------------------------------------------------------------------------

@main.command("configure")
@click.option("--url",        "-u", default=None, help="Jira base URL (e.g. https://company.atlassian.net)")
@click.option("--email",      "-e", default=None, help="Your Jira email (cloud) or username (server)")
@click.option("--token",      "-t", default=None, help="API token (cloud) or PAT (server)")
@click.option("--auth-type",        default=None, type=click.Choice(["api_token", "pat", "basic"]))
@click.option("--no-verify",  is_flag=True,        help="Disable SSL verification")
def cmd_configure(url, email, token, auth_type, no_verify) -> None:
    """Configure Jira credentials (stored in ~/.totality/jira_config.json)."""
    from totality.integrations.jira_client import load_global_config, save_global_config

    cfg = load_global_config()

    console.print("\n[bold cyan]Jira Configuration[/bold cyan]")
    console.print("[dim]Credentials are stored in ~/.totality/jira_config.json[/dim]\n")

    cfg.base_url  = url   or click.prompt("Jira URL", default=cfg.base_url or "https://yourcompany.atlassian.net")
    cfg.auth_type = auth_type or click.prompt("Auth type", default=cfg.auth_type or "api_token",
                                               type=click.Choice(["api_token", "pat", "basic"]))
    if cfg.auth_type in ("api_token", "basic"):
        cfg.email = email or click.prompt("Email / Username", default=cfg.email or "")
    cfg.api_token = token or click.prompt("API token / PAT", default="", hide_input=True) or cfg.api_token
    if no_verify:
        cfg.verify_ssl = False

    save_global_config(cfg)
    console.print("\n[green]✦ Credentials saved.[/green]")
    console.print("[dim]Run [bold]totality-jira test[/bold] to verify the connection.[/dim]\n")


# ---------------------------------------------------------------------------
# setup (workspace-level)
# ---------------------------------------------------------------------------

@main.command("setup")
@click.option("--project",  "-p", default=None, help="Jira project key (e.g. MYPROJ)")
@click.option("--jql",      "-j", default=None, help="Custom JQL (overrides project key)")
@click.option("--interval", "-i", default=None, type=int, help="Sync interval in minutes")
@click.option("--sp-field",       default=None, help="Custom field name for story points")
@click.option("--ac-field",       default=None, help="Custom field name for acceptance criteria")
@click.option("--path",           default=None, help="Override memory root path")
def cmd_setup(project, jql, interval, sp_field, ac_field, path) -> None:
    """Configure Jira settings for the current workspace."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.config import get_memory_root
    from totality.integrations.jira_client import load_workspace_config, save_workspace_config

    root   = get_memory_root()
    ws_cfg = load_workspace_config(root)

    if not any([project, jql, interval, sp_field, ac_field]):
        # Interactive mode
        console.print("\n[bold cyan]Jira Workspace Setup[/bold cyan]")
        ws_cfg.project_key = click.prompt("Project key", default=ws_cfg.project_key or "")
        ws_cfg.jql         = click.prompt("Custom JQL (blank = use project key)", default=ws_cfg.jql or "", show_default=False)
        ws_cfg.sync_interval_minutes = click.prompt("Sync interval (minutes)", default=ws_cfg.sync_interval_minutes or 30, type=int)
    else:
        if project:  ws_cfg.project_key           = project
        if jql:      ws_cfg.jql                   = jql
        if interval: ws_cfg.sync_interval_minutes = interval
        if sp_field: ws_cfg.story_points_field    = sp_field
        if ac_field: ws_cfg.acceptance_criteria_field = ac_field

    save_workspace_config(root, ws_cfg)
    console.print(f"\n[green]✦ Workspace Jira config saved.[/green]")
    console.print(f"  Project:  {ws_cfg.project_key or '(custom JQL)'}")
    console.print(f"  JQL:      {ws_cfg.effective_jql()}")
    console.print(f"  Interval: {ws_cfg.sync_interval_minutes} min\n")


# ---------------------------------------------------------------------------
# test
# ---------------------------------------------------------------------------

@main.command("test")
@click.option("--path", default=None)
def cmd_test(path) -> None:
    """Verify Jira connection and list accessible projects."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.integrations.jira_client import load_global_config, JiraClient

    cfg = load_global_config()
    if not cfg.is_configured():
        console.print("[red]Jira not configured. Run: totality-jira configure[/red]")
        sys.exit(1)

    console.print(f"\n[bold]Testing connection to:[/bold] {cfg.base_url}")
    try:
        with JiraClient(cfg) as client:
            projects = client.list_projects()
        table = Table(title="Accessible Projects", box=box.SIMPLE)
        table.add_column("Key",  style="cyan")
        table.add_column("Name")
        for p in projects[:20]:
            table.add_row(p.get("key", ""), p.get("name", ""))
        console.print(table)
        console.print(f"\n[green]✦ Connection OK — {len(projects)} project(s) accessible.[/green]\n")
    except Exception as exc:
        console.print(f"\n[red]Connection failed: {exc}[/red]\n")
        sys.exit(1)


# ---------------------------------------------------------------------------
# sync
# ---------------------------------------------------------------------------

@main.command("sync")
@click.option("--full",     is_flag=True,  help="Full sync (ignore last-sync timestamp)")
@click.option("--jql",      default=None,  help="Custom JQL override")
@click.option("--dry-run",  is_flag=True,  help="Show what would be created/updated")
@click.option("--path",     default=None,  help="Override memory root path")
def cmd_sync(full, jql, dry_run, path) -> None:
    """Sync Jira issues into Totality AI memory."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.integrations.jira_client import load_global_config, load_workspace_config
    from totality.integrations.jira_sync import sync
    from totality.config import get_memory_root

    cfg = load_global_config()
    if not cfg.is_configured():
        console.print("[red]Jira not configured. Run: totality-jira configure[/red]")
        sys.exit(1)

    root   = get_memory_root()
    ws_cfg = load_workspace_config(root)

    mode_label = "FULL" if full else ("INCREMENTAL" if ws_cfg.last_sync else "INITIAL")
    console.print(f"\n[bold cyan]Jira Sync — {mode_label}[/bold cyan]")
    console.print(f"Workspace: [green]{root}[/green]")
    if dry_run:
        console.print("[yellow bold]DRY RUN — no files will be created[/yellow bold]")

    effective_jql = jql or (ws_cfg.effective_jql() if full else ws_cfg.incremental_jql())
    console.print(f"JQL: [dim]{effective_jql}[/dim]\n")

    created_count = 0
    updated_count = 0

    def on_progress(key: str, action: str, total: int) -> None:
        nonlocal created_count, updated_count
        if action == "created": created_count += 1
        elif action == "updated": updated_count += 1
        color = {"created": "green", "updated": "yellow", "unchanged": "dim"}.get(action, "white")
        console.print(f"  [{color}]{action:10}[/{color}] {key}")

    with console.status("[bold]Fetching from Jira...[/bold]"):
        result = sync(
            jql         = effective_jql,
            full        = full,
            dry_run     = dry_run,
            on_progress = on_progress,
        )

    _print_sync_result(result, dry_run)


def _print_sync_result(result, dry_run: bool) -> None:
    from totality.integrations.jira_sync import SyncResult

    status_color = "green" if not result.errors else "yellow"

    lines = [
        f"Fetched:   {result.total_fetched} issue(s)",
        f"Created:   [green]{len(result.created)}[/green]",
        f"Updated:   [yellow]{len(result.updated)}[/yellow]",
        f"Unchanged: [dim]{result.unchanged}[/dim]",
        f"Duration:  {result.duration_s:.1f}s",
    ]
    if result.commit_hash and result.commit_hash != "nothing to commit":
        lines.append(f"Commit:    [cyan]{result.commit_hash}[/cyan]")
    if result.errors:
        lines.append("")
        lines.append("[red]Errors:[/red]")
        for e in result.errors:
            lines.append(f"  [red]✗[/red] {e}")

    console.print(Panel("\n".join(lines), title=f"[{status_color}]Sync Complete[/{status_color}]", expand=False))


# ---------------------------------------------------------------------------
# watch
# ---------------------------------------------------------------------------

@main.command("watch")
@click.option("--interval", "-i", default=0, type=int, help="Sync interval in minutes (0 = use workspace config)")
@click.option("--path",     default=None,               help="Override memory root path")
def cmd_watch(interval, path) -> None:
    """Continuously sync Jira in the background. Press Ctrl+C to stop."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.integrations.jira_client import load_global_config, load_workspace_config
    from totality.integrations.jira_sync import sync
    from totality.config import get_memory_root

    cfg = load_global_config()
    if not cfg.is_configured():
        console.print("[red]Jira not configured. Run: totality-jira configure[/red]")
        sys.exit(1)

    root   = get_memory_root()
    ws_cfg = load_workspace_config(root)
    mins   = interval or ws_cfg.sync_interval_minutes or 15

    console.print(f"\n[bold cyan]Jira Watch Mode[/bold cyan]")
    console.print(f"Syncing every [green]{mins}[/green] minute(s). Press [bold]Ctrl+C[/bold] to stop.\n")

    run = 0
    try:
        while True:
            run += 1
            ts = time.strftime("%H:%M:%S")
            console.print(f"[dim][{ts}] Run #{run}...[/dim]")
            result = sync()
            if result.created or result.updated:
                _print_sync_result(result, dry_run=False)
            else:
                console.print(f"[dim]  No changes. Next sync in {mins}m.[/dim]")
            time.sleep(mins * 60)
    except KeyboardInterrupt:
        console.print("\n[yellow]Watch stopped.[/yellow]")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

@main.command("status")
@click.option("--path", default=None)
def cmd_status(path) -> None:
    """Show Jira integration status for the current workspace."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.integrations.jira_client import load_global_config, load_workspace_config
    from totality.config import get_memory_root

    global_cfg = load_global_config()
    root       = get_memory_root()
    ws_cfg     = load_workspace_config(root)

    # Global config status
    cred_status = "[green]configured[/green]" if global_cfg.is_configured() else "[red]not configured[/red]"
    console.print(Panel(
        f"URL:       {global_cfg.base_url or '[dim]—[/dim]'}\n"
        f"Auth type: {global_cfg.auth_type}\n"
        f"Email:     {global_cfg.email or '[dim]—[/dim]'}\n"
        f"Status:    {cred_status}",
        title="Global Jira Config (~/.totality/jira_config.json)",
        expand=False,
    ))

    # Workspace config status
    last = ws_cfg.last_sync or "never"
    n_keys = len(ws_cfg.synced_keys)
    console.print(Panel(
        f"Project:   {ws_cfg.project_key or '[dim]—[/dim]'}\n"
        f"JQL:       {ws_cfg.effective_jql()[:80]}\n"
        f"Interval:  {ws_cfg.sync_interval_minutes} min\n"
        f"Last sync: {last}\n"
        f"Keys tracked: {n_keys}",
        title=f"Workspace Config ({root})",
        expand=False,
    ))


# ---------------------------------------------------------------------------
# fetch (single issue)
# ---------------------------------------------------------------------------

@main.command("fetch")
@click.argument("issue_key")
@click.option("--dry-run", is_flag=True)
@click.option("--path",    default=None)
def cmd_fetch(issue_key, dry_run, path) -> None:
    """Fetch and sync a single Jira issue by key (e.g. PROJ-123)."""
    import os
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    from totality.integrations.jira_sync import sync

    console.print(f"\n[bold cyan]Fetching[/bold cyan] {issue_key}...")
    result = sync(jql=f"issue = {issue_key}", dry_run=dry_run)
    _print_sync_result(result, dry_run)


if __name__ == "__main__":
    main()
