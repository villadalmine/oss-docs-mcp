"""Compact, citation-first text renderings shared by the MCP server and the CLI.

Design rule: never return more text than the model asked for. Search returns
pointers + snippets; full text only through read_chunks with a token budget.
"""

from __future__ import annotations

import json

from oss_docs_mcp.store import Store


def projects(store: Store) -> str:
    rows = store.projects()
    if not rows:
        return "No projects indexed yet. Run `oss-docs sync`."
    lines = ["id | name | latest | indexed versions | categories | ~tokens"]
    for r in rows:
        cats = ",".join(json.loads(r["categories"] or "[]"))
        lines.append(f"{r['id']} | {r['name']} | {r['latest'] or '-'} | {r['all_versions'] or '-'} | {cats} | {r['tokens'] or 0}")
    return "\n".join(lines)


def versions(store: Store, project: str) -> str:
    rows = store.versions(project)
    if not rows:
        return f"Unknown or unsynced project '{project}'. Call list_projects()."
    lines = [f"{project}: version | kind | latest | commit | commit date | pages | chunks | synced"]
    for r in rows:
        lines.append(
            f"{r['version']} | {r['kind']} | {'yes' if r['is_latest'] else ''} | {r['commit_sha'][:10]} | "
            f"{r['commit_date'][:10]} | {r['pages']} | {r['chunks']} | {r['synced_at'][:10]}"
        )
    return "\n".join(lines)


def search(store: Store, query: str, project: str | None, version: str | None, limit: int) -> str:
    hits = store.search(query, project=project, version=version, limit=limit)
    scope = f"{project}@{store.resolve_version(project, version)}" if project else "all projects (latest)"
    if not hits:
        return f"No results for '{query}' in {scope}. Try fewer/other keywords or list_projects()."
    out = [f"{len(hits)} hits for '{query}' in {scope}:"]
    for h in hits:
        out.append(f"[{h.chunk_id}] {h.project}@{h.version} · {h.heading} (~{h.tokens} tok)\n  {h.url}\n  {h.snippet}")
    out.append("→ read_chunks([ids]) for full text; get_page_outline for the page structure.")
    return "\n".join(out)


def chunks(store: Store, ids: list[int], max_tokens: int) -> str:
    rows = store.chunks_by_id(ids)
    if not rows:
        return "No chunks with those ids."
    out, used, skipped = [], 0, []
    for r in rows:
        if out and used + r["tokens"] > max_tokens:
            skipped.append(r["id"])
            continue
        used += r["tokens"]
        url = r["url"] + (f"#{r['anchor']}" if r["anchor"] else "")
        out.append(
            f"<doc id={r['id']} project={r['project']} version={r['version']} commit={r['commit_sha'][:10]}>\n"
            f"# {r['heading']}\nurl: {url}\nsource: {r['source_url']}\n\n{r['content']}\n</doc>"
        )
    if skipped:
        out.append(f"(budget {max_tokens} tok reached; not returned: {skipped})")
    return "\n\n".join(out)


def outline(store: Store, project: str, page: str, version: str | None) -> str:
    ver = store.resolve_version(project, version)
    if not ver:
        return f"Unknown project/version '{project}@{version}'."
    row = store.find_page(project, ver, page)
    if not row:
        return f"No page matching '{page}' in {project}@{ver}."
    total = 0
    lines = [f"{row['title']} — {project}@{ver}", f"url: {row['url']}", f"source: {row['source_url']}"]
    for c in store.outline(row["id"]):
        total += c["tokens"]
        lines.append(f"[{c['id']}] {c['heading']} (~{c['tokens']} tok)")
    lines.append(f"total ~{total} tok")
    return "\n".join(lines)
