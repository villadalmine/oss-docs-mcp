"""Compact, citation-first text renderings shared by the MCP server and the CLI.

Design rule: never return more text than the model asked for. Search returns
pointers + snippets; full text only through read_chunks with a token budget.
"""

from __future__ import annotations

import json

from oss_docs_mcp.store import Store


class NotFound(LookupError):
    """The caller asked for something that is not indexed; the message says how to recover."""


def projects(store: Store) -> str:
    rows = store.projects()
    if not rows:
        raise NotFound("No projects indexed yet. Run `oss-docs pull` or `oss-docs sync`.")
    lines = ["id | name | latest | indexed versions | categories | ~tokens"]
    for r in rows:
        cats = ",".join(json.loads(r["categories"] or "[]"))
        lines.append(f"{r['id']} | {r['name']} | {r['latest'] or '-'} | {r['all_versions'] or '-'} | {cats} | {r['tokens'] or 0}")
    return "\n".join(lines)


def versions(store: Store, project: str) -> str:
    rows = store.versions(project)
    if not rows:
        raise NotFound(f"Unknown or unsynced project '{project}'. Call list_projects().")
    lines = [f"{project}: version | kind | latest | commit | commit date | pages | chunks | synced"]
    for r in rows:
        lines.append(
            f"{r['version']} | {r['kind']} | {'yes' if r['is_latest'] else ''} | {r['commit_sha'][:10]} | "
            f"{r['commit_date'][:10]} | {r['pages']} | {r['chunks']} | {r['synced_at'][:10]}"
        )
    return "\n".join(lines)


def search(store: Store, query: str, project: str | None, version: str | None, limit: int) -> str:
    note = ""
    if project:
        rows = store.versions(project)
        if not rows:
            known = ", ".join(r["id"] for r in store.projects())
            raise NotFound(f"Unknown project '{project}'. Indexed project ids: {known}.")
        if version and not store.resolve_version(project, version):
            # small models often guess a version: fall back to latest instead of returning nothing
            note = (f"(version '{version}' is not indexed for {project}; searched the latest instead. "
                    f"Indexed: {', '.join(r['version'] for r in rows)})\n")
            version = None
    hits = store.search(query, project=project, version=version, limit=limit)
    scope = f"{project}@{store.resolve_version(project, version)}" if project else "all projects (latest)"
    if not hits:
        return f"{note}No results for '{query}' in {scope}. Try fewer/other keywords or list_projects()."
    out = [f"{note}{len(hits)} hits for '{query}' in {scope}:"]
    for h in hits:
        out.append(f"[{h.chunk_id}] {h.project}@{h.version} · {h.heading} (~{h.tokens} tok)\n  {h.url}\n  {h.snippet}")
    out.append("→ read_chunks([ids]) for full text; get_page_outline for the page structure.")
    return "\n".join(out)


def chunks(store: Store, ids: list[int], max_tokens: int) -> str:
    rows = store.chunks_by_id(ids)
    if not rows:
        raise NotFound("No chunks with those ids (ids change when a project is re-indexed). "
                       "Use the ids shown in [brackets] by search_docs (call it first).")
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
    if missing := [i for i in ids if i not in {r["id"] for r in rows}]:
        out.append(f"(not found: {missing}; search again to get current ids)")
    if skipped:
        out.append(f"(budget {max_tokens} tok reached; not returned: {skipped})")
    return "\n\n".join(out)


def outline(store: Store, project: str, page: str, version: str | None) -> str:
    ver = store.resolve_version(project, version)
    if not ver:
        raise NotFound(f"Unknown project/version '{project}@{version}'. Call list_versions(project).")
    row = store.find_page(project, ver, page)
    if not row:
        raise NotFound(f"No page matching '{page}' in {project}@{ver}. Find it with search_docs.")
    total = 0
    lines = [f"{row['title']} — {project}@{ver}", f"url: {row['url']}", f"source: {row['source_url']}"]
    for c in store.outline(row["id"]):
        total += c["tokens"]
        lines.append(f"[{c['id']}] {c['heading']} (~{c['tokens']} tok)")
    lines.append(f"total ~{total} tok")
    return "\n".join(lines)


def whats_new(store: Store, project: str, old: str | None, new: str | None, limit: int = 15) -> str:
    rows = store.versions(project)
    if not rows:
        raise NotFound(f"Unknown or unsynced project '{project}'. Call list_projects().")
    releases = [r["version"] for r in rows if r["kind"] == "release"]
    new_v = store.resolve_version(project, new)
    if old:
        old_v = store.resolve_version(project, old)
    else:  # default: previous release before `new`
        older = releases[releases.index(new_v) + 1:] if new_v in releases else releases[1:]
        old_v = older[0] if older else None
    if not old_v or not new_v or old_v == new_v:
        raise NotFound(f"Need two different indexed versions of {project}; have: {', '.join(r['version'] for r in rows)}")
    d = store.diff(project, old_v, new_v)
    out = [f"{project}: {old_v} → {new_v} · +{len(d['added'])} added, -{len(d['removed'])} removed, "
           f">{len(d['moved'])} moved, ~{len(d['changed'])} changed, "
           f"{len(d['version_bump_only'])} only version strings, {len(d['unchanged'])} unchanged pages"]
    for kind, sign in (("added", "+"), ("removed", "-"), ("moved", ">"), ("changed", "~")):
        items = d[kind]
        for r in items[:limit]:
            if kind == "moved":
                out.append(f"> {r[1]['title']} — {r[0]['url']} → {r[1]['url']}")
            else:
                out.append(f"{sign} {r['title']} — {r['url']}")
        if len(items) > limit:
            out.append(f"  … {len(items) - limit} more {kind}")
    out.append("→ search_docs(query, project, version=...) to read specifics.")
    return "\n".join(out)
