"""`oss-docs` CLI: manage sources, sync, and query the index without an LLM."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from oss_docs_mcp import render
from oss_docs_mcp.pipeline import sync_source
from oss_docs_mcp.sources import load_sources
from oss_docs_mcp.store import Store, staged

app = typer.Typer(add_completion=False, no_args_is_help=True, help=__doc__)
con = Console()


def _print(fn, *args) -> None:
    """Print what the LLM would get; "not indexed" is an error exit, not an answer."""
    try:
        print(fn(Store(), *args))
    except render.NotFound as e:
        con.print(str(e), style="yellow", markup=False)
        raise typer.Exit(1) from e


@app.command()
def sources() -> None:
    """List source manifests (sources/*.yaml)."""
    t = Table("id", "name", "strategy", "mode", "keep", "origin", "categories")
    for s in load_sources().values():
        git_ = s.strategy == "git"
        t.add_row(s.id, s.name, s.strategy, s.versions.mode if git_ else "snapshot",
                  str(s.versions.keep) if git_ else "1", s.origin, ",".join(s.categories))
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
    changed = failed = False
    with staged() as st:  # readers keep the previous index until everything is ready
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
    _print(render.search, query, project, version, limit)


@app.command()
def read(ids: list[int], max_tokens: int = typer.Option(3000, "-t")) -> None:
    """Print full chunks by id."""
    _print(render.chunks, ids, max_tokens)


@app.command()
def outline(project: str, page: str, version: str = typer.Option(None, "-v")) -> None:
    """Show a page's section outline."""
    _print(render.outline, project, page, version)


@app.command("whats-new")
def whats_new(project: str, old: str = typer.Option(None, "--from"), new: str = typer.Option(None, "--to"),
              limit: int = typer.Option(15, "-n")) -> None:
    """Pages added/removed/changed between two versions (default: previous → latest release)."""
    _print(render.whats_new, project, old, new, limit)


@app.command()
def projects() -> None:
    """List indexed projects."""
    _print(render.projects)


@app.command()
def versions(project: str) -> None:
    """List indexed versions of a project."""
    _print(render.versions, project)


@app.command()
def probe(
    target: str = typer.Argument(..., help="Docs URL (https://docs.x.io) or GitHub repo URL"),
    write: bool = typer.Option(False, help="Save the best draft as sources/<id>.yaml (never overwrites)"),
) -> None:
    """Find the best way to ingest a docs site and draft its source manifest."""
    from oss_docs_mcp import config
    from oss_docs_mcp.probe import probe as run_probe, render_yaml

    rep = run_probe(target)
    con.print(f"[bold]target[/bold] {rep.target}")
    if rep.site:
        con.print(f"site: llms-full.txt={'yes' if rep.llms_full else 'no'} llms.txt={'yes' if rep.llms_txt else 'no'} "
                  f"sitemap={'yes' if rep.sitemap else 'no'}")
    con.print("candidate repos: " + (", ".join(f"{r} (w={w})" for r, w in rep.repos) or "none found"))
    for repo, notes in rep.findings.items():
        for n in notes:
            con.print(f"  [dim]{repo}[/dim] {n}")
    t = Table("score", "strategy", "why")
    for s in rep.strategies:
        t.add_row(str(s.score), s.name, s.reason)
    con.print(t)
    best = next((s for s in rep.strategies if s.spec), None)
    if not best:
        con.print("[yellow]Nothing usable found (no repo, no llms.txt, no site).[/yellow]")
        return
    text = f"# drafted by `oss-docs probe {target}` — review docs_base, categories and keep\n" + render_yaml(best.spec)
    con.print(f"\n[bold]draft (best: {best.name})[/bold]")
    print(text)
    if write:
        path = config.sources_dir() / f"{best.spec['id']}.yaml"
        if path.exists():
            con.print(f"[yellow]{path} exists, not overwritten[/yellow]")
        else:
            path.write_text(text)
            con.print(f"[green]wrote {path}[/green] → review it, then `oss-docs sync {best.spec['id']}`")


@app.command()
def pull(repo: str = typer.Option(None, help="owner/repo publishing index-* releases"),
         tag: str = typer.Option(None, help="specific release tag (default: newest index-*)")) -> None:
    """Download the pre-built index from GitHub Releases instead of syncing locally."""
    import httpx

    from oss_docs_mcp import config
    from oss_docs_mcp.release import DEFAULT_REPO, pull_index

    with httpx.Client(headers={"User-Agent": "oss-docs-mcp"}, timeout=120) as c:
        got = pull_index(c, repo or DEFAULT_REPO, config.db_path(), tag)
    con.print(f"[green]installed {got}[/green] → {config.db_path()}")
    con.print(Store().stats())


@app.command()
def stats() -> None:
    con.print(Store().stats())


if __name__ == "__main__":
    app()
