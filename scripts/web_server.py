"""
totality-web — Start the Totality AI web UI.

Usage:
    totality-web                     # listen on http://localhost:7842
    totality-web --port 8080
    totality-web --host 0.0.0.0      # expose to network
    totality-web --reload            # dev mode with hot-reload
    totality-web --path /path/to/memory
"""

from __future__ import annotations

import os
import sys

import click


@click.command()
@click.option("--host",   default="127.0.0.1", show_default=True, help="Bind host")
@click.option("--port",   default=7842,         show_default=True, type=int, help="Port number")
@click.option("--reload", is_flag=True,          help="Enable hot-reload (development)")
@click.option("--path",   default=None,          help="Override memory root path")
@click.option("--open",   "open_browser", is_flag=True, default=True, help="Open browser automatically")
def main(host, port, reload, path, open_browser):
    """Start the Totality AI web interface."""
    if path:
        os.environ["TOTALITY_MEMORY_PATH"] = path

    try:
        import uvicorn
    except ImportError:
        click.echo("ERROR: uvicorn not installed. Run: pip install uvicorn[standard]", err=True)
        sys.exit(1)

    url = f"http://{host if host != '0.0.0.0' else 'localhost'}:{port}"

    click.echo(f"\n  \033[1;36mTotality AI\033[0m  –  web interface")
    click.echo(f"  URL:    \033[4;34m{url}\033[0m")
    if path:
        click.echo(f"  Memory: {path}")
    click.echo(f"\n  Press Ctrl+C to stop.\n")

    if open_browser and not reload:
        import threading, webbrowser, time
        def _open():
            time.sleep(1.2)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run(
        "totality.web.app:app",
        host   = host,
        port   = port,
        reload = reload,
        log_level = "warning",
    )


if __name__ == "__main__":
    main()
