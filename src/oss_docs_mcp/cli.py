"""`oss-docs` CLI: manage sources, sync, and query the index without an LLM."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from oss_docs_mcp import render
from oss_docs_mcp.pipeline import sync_source
from oss_docs_mcp.sources import load_sources
from oss_docs_mcp.store import Store

app = typer.Typer(add_completion=False, no_args_is_help=True, help=__doc__)
con = Console()


@app.command()
def sources() -> None:
    """List source manifests (sources/*.yaml)."""
    t = Table("id", "name", "mode", "keep", "repo", "categories")
    for s in load_sources().values():
        t.add_row(s.id, s.name, s.versions.mode, str(s.versions.keep), s.git.web_url, ",".join(s.categories))
    con.print(t)


@app.command()
def sync(
    ids: list[str] = typer.Argument(None, help="Project ids (default: all)"),
    force: bool = typer.Option(False, help="Reindex even if content is unchanged"),
) -> None:
    """Fetch docs (sparse git) and (re)index changed versions."""
    specs = load_sources()
    unknown = set(ids or []) - specs.keys()
    if unknown:
        raise typer.BadParameter(f"unknown source(s): {', '.join(sorted(unknown))}")
    st, changed, failed = Store(), False, False
    for sid in ids or list(specs):
        con.print(f"[cyan]→ {sid}[/cyan]")
        try:
            rep = sync_source(specs[sid], st, force=force, rebuild=False)
        except Exception as e:
            failed = True
            con.print(f"  [red]error:[/red] {e}")
            continue
        changed |= rep.changed
        for v in rep.versions:
            color = {"indexed": "green", "unchanged": "dim", "error": "red"}[v.status]
            con.print(f"  [{color}]{v.version:<12} {v.status:<9}[/{color}] pages={v.pages} chunks={v.chunks} {v.detail}")
            failed |= v.status == "error"
        if rep.pruned:
            con.print(f"  pruned: {', '.join(rep.pruned)}")
    if changed:
        st.rebuild_fts()
    con.print(st.stats())
    raise typer.Exit(1 if failed else 0)


@app.command()
def search(query: str, project: str = typer.Option(None, "-p"), version: str = typer.Option(None, "-v"),
           limit: int = typer.Option(5, "-n")) -> None:
    """Search like the MCP tool does (prints exactly what the LLM would get)."""
    print(render.search(Store(), query, project, version, limit))


@app.command()
def read(ids: list[int], max_tokens: int = typer.Option(3000, "-t")) -> None:
    """Print full chunks by id."""
    print(render.chunks(Store(), ids, max_tokens))


@app.command()
def outline(project: str, page: str, version: str = typer.Option(None, "-v")) -> None:
    """Show a page's section outline."""
    print(render.outline(Store(), project, page, version))


@app.command()
def projects() -> None:
    """List indexed projects."""
    print(render.projects(Store()))


@app.command()
def versions(project: str) -> None:
    """List indexed versions of a project."""
    print(render.versions(Store(), project))


@app.command()
def stats() -> None:
    con.print(Store().stats())


if __name__ == "__main__":
    app()
