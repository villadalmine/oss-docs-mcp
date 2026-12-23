"""sync = resolve versions → sparse checkout → parse → (re)index only what changed."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from oss_docs_mcp import config, hugo, markdown, urls
from oss_docs_mcp.fetchers import git, web
from oss_docs_mcp.models import DocSet, Page, SourceSpec
from oss_docs_mcp.store import Store


@dataclass
class VersionReport:
    version: str
    status: str  # indexed | unchanged | error
    pages: int = 0
    chunks: int = 0
    detail: str = ""


@dataclass
class SyncReport:
    project: str
    versions: list[VersionReport] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    changed: bool = False


# ------------------------------------------------------------------ versions
def resolve_docsets(spec: SourceSpec, cache: Path) -> list[DocSet]:
    g, v, u = spec.git, spec.versions, spec.url
    base = cache / spec.id
    sets: list[DocSet] = []

    if v.mode == "docusaurus":
        dest = base / "_repo"
        sha = git.checkout(g.repo, g.ref, dest)
        site = v.docusaurus_root.strip("/")
        sub = f"{site}/" if site else ""
        raw = git.show(dest, f"{sub}versions.json")  # read without materialising the site
        releases = json.loads(raw)[: v.keep] if raw else []
        paths = [f"{sub}versioned_docs/version-{r}" for r in releases] + ([f"{sub}docs"] if v.include_current else [])
        git.set_sparse(dest, paths)
        date = git.commit_date(dest)
        prefix = u.docs_base.rstrip("/") + "/"
        for i, r in enumerate(releases):
            sets.append(DocSet(spec.id, r, "release", i == 0, dest, [f"{sub}versioned_docs/version-{r}"],
                               g.ref, sha, date, prefix if i == 0 else f"{prefix}{r}/"))
        if v.include_current:
            sets.append(DocSet(spec.id, v.current_label, "current", not releases, dest, [f"{sub}docs"],
                               g.ref, sha, date, f"{prefix}{u.current_path}/"))
        return sets

    if v.mode == "version_dirs":
        if not v.roots:
            raise ValueError("version_dirs mode needs versions.roots (templates with {dir})")
        dest = base / "_repo"
        sha = git.checkout(g.repo, g.ref, dest)
        date = git.commit_date(dest)
        parent = v.roots[0].split("{dir}")[0].rstrip("/")
        found = set(git.ls_dirs(dest, parent)) - set(v.exclude_dirs)
        rx = re.compile(v.dir_pattern)
        numbered = sorted((d for d in found if rx.search(d)), key=git.version_key, reverse=True)
        chosen: list[tuple[str, str, bool]] = []  # (dir, kind, is_latest)
        if v.latest_dir and v.latest_dir in found:
            chosen.append((v.latest_dir, "release", True))
        chosen += [(d, "release", not chosen and i == 0) for i, d in enumerate(numbered)]
        chosen = chosen[: v.keep]
        if v.include_current and v.current_dir and v.current_dir in found:
            chosen.append((v.current_dir, "current", False))
        extra = spec.hugo.include_dirs if spec.hugo else []
        git.set_sparse(dest, [r.format(dir=d) for d, _, _ in chosen for r in v.roots] + extra)
        site_map = hugo.site_versions(dest, git.show)
        for d, kind, latest in chosen:
            roots = [r.format(dir=d) for r in v.roots]
            vname = site_map.get(d) or _version_from_index(dest, roots[0]) or d
            label = v.current_label if kind == "current" else vname
            ctx = {r: {"version": vname, "dir": d, "section": Path(r).parent.name} for r in roots}
            sets.append(DocSet(spec.id, label, kind, latest, dest, roots, g.ref, sha, date, u.docs_base, ctx))
        return sets

    if v.mode in ("git_tags", "git_branches"):
        branches = v.mode == "git_branches"
        tags = (git.release_branches(g.repo, v.branch_pattern) if branches
                else git.release_tags(g.repo, v.tag_pattern))[: v.keep]
        for i, tag in enumerate(tags):
            dest = base / tag
            sha = git.checkout(g.repo, tag, dest)
            git.set_sparse(dest, g.docs_dirs + _extra(spec))
            label = _branch_label(tag, v.branch_pattern) if branches else tag
            prefix = u.version_base.format(version=label) if i and u.version_base else u.docs_base
            sets.append(DocSet(spec.id, label, "release", i == 0, dest, g.docs_dirs, tag, sha,
                               git.commit_date(dest), prefix, _var_contexts(spec, dest, g.docs_dirs, label)))
        if v.include_current or not tags:
            dest = base / "_current"
            sha = git.checkout(g.repo, g.ref, dest)
            git.set_sparse(dest, g.docs_dirs + _extra(spec))
            sets.append(DocSet(spec.id, v.current_label if tags else g.ref, "current", not tags, dest,
                               g.docs_dirs, g.ref, sha, git.commit_date(dest), u.docs_base))
        return sets

    # branch: single rolling version
    dest = base / "_branch"
    sha = git.checkout(g.repo, g.ref, dest)
    git.set_sparse(dest, g.docs_dirs + _extra(spec))
    return [DocSet(spec.id, g.ref, "current", True, dest, g.docs_dirs, g.ref, sha, git.commit_date(dest), u.docs_base)]


def _extra(spec: SourceSpec) -> list[str]:
    return list(spec.hugo.include_dirs) if spec.hugo else []


def _branch_label(branch: str, pattern: str) -> str:
    """release-1.32 → 1.32 (group 1 of the pattern, else the branch name)."""
    m = re.search(pattern, branch)
    return m.group(1) if m and m.groups() else branch


def _var_contexts(spec: SourceSpec, dest: Path, roots: list[str], version: str) -> dict[str, dict[str, str]]:
    if not (spec.hugo and spec.hugo.vars_file):
        return {}
    ctx = {"version": version, "dir": version, "section": "", **hugo.site_vars(dest, git.show, spec.hugo.vars_file)}
    return {r: ctx for r in roots}


def _version_from_index(dest: Path, root: str) -> str | None:
    """'Version 1.7.x' / 'Agentgateway v2.2.x' in <root>/_index.md title → '1.7.x'."""
    for name in ("_index.md", "index.md"):
        raw = git.show(dest, f"{root}/{name}")
        if raw:
            meta, _ = markdown.split_frontmatter(raw)
            m = re.search(r"\d+\.\d+(?:\.\d+|\.x)?", str(meta.get("title", "")))
            return m.group(0) if m else None
    return None


# ------------------------------------------------------------------- parsing
def iter_files(ds: DocSet, spec: SourceSpec):
    """(root, path relative to it, file). Root "" = a file of the repo root (git.root_files)."""
    for name in spec.git.root_files:  # root files are always present in a cone-mode sparse checkout
        if (f := ds.checkout / name).is_file():
            yield "", name, f
    exts = tuple(spec.git.extensions)
    for root in ds.roots:
        rdir = ds.checkout / root
        if not rdir.is_dir():
            continue
        for f in sorted(rdir.rglob("*")):
            if not f.is_file() or not f.name.endswith(exts):
                continue
            rel = f.relative_to(rdir).as_posix()
            if any(fnmatch.fnmatch(rel, pat) for pat in spec.git.exclude):
                continue
            yield root, rel, f


def parse_page(ds: DocSet, spec: SourceSpec, root: str, rel: str, f: Path) -> Page | None:
    raw = f.read_text(encoding="utf-8", errors="replace")
    meta, body = markdown.split_frontmatter(raw)
    if meta.get("draft") is True or meta.get("unlisted") is True:
        return None
    if spec.hugo:
        ctx = ds.contexts.get(root) or {"version": ds.version, "dir": ds.version, "section": ""}
        body = hugo.resolve(body, ds.checkout, spec.hugo, ctx)
    repo_path = f"{root}/{rel}" if root else rel
    url_rel = rel
    if spec.url.content_root:  # route relative to a fixed site dir (version/section are part of the URL)
        croot = spec.url.content_root.strip("/") + "/"
        url_rel = repo_path[len(croot):] if repo_path.startswith(croot) else rel
    url = urls.join(ds.url_prefix, urls.route(url_rel, spec.url.style, meta), spec.url.style)
    if not root:  # lives in the repo, not in the docs site
        url = f"{spec.git.web_url}/blob/{ds.ref}/{rel}"
    fallback = Path(rel).stem.replace("-", " ").replace("_", " ").title()
    page = build_page(meta, body, repo_path, url, f"{spec.git.web_url}/blob/{ds.commit_sha}/{repo_path}", fallback)
    if page:
        page.key = f"{ds.roots.index(root)}:{rel}" if root else f"root:{rel}"
    return page


# v1.6.0, 0.21, 1.7.x, v0.0.0-latest-dev, /latest/, /main/ … → "V"
_VERSIONISH = re.compile(r"\bv?\d+\.\d+(?:\.\d+|\.x)?(?:-[\w.]+)?\b|(?<=/)(?:latest|main|next|dev)(?=/)")


def build_page(meta: dict, body: str, path: str, url: str, source_url: str, fallback_title: str) -> Page | None:
    body = markdown.clean(body)
    title = str(meta.get("title") or meta.get("sidebar_label") or markdown.first_h1(body) or fallback_title)
    page = Page(
        path=path,
        url=url,
        source_url=source_url,
        title=title,
        description=str(meta.get("description") or meta.get("summary") or "")[:500],
        content_hash=hashlib.sha256(body.encode()).hexdigest()[:16],
        norm_hash=hashlib.sha256(_VERSIONISH.sub("V", body).encode()).hexdigest()[:16],
    )
    page.chunks = markdown.chunk(body, title)
    return page if page.chunks else None


# Mintlify & co. prepend "> ## Documentation Index / Fetch … llms.txt" to every .md page
_AGENT_PREAMBLE = re.compile(r"\A(?:>.*\n)*?>.*llms\.txt.*\n(?:>.*\n)*\s*")


def web_docset(spec: SourceSpec, log=print) -> tuple[DocSet, list[Page]]:
    """Non-git source → a single 'latest' snapshot docset."""
    docs = web.fetch(spec.strategy, spec.web, log)
    pages, seen = [], set()
    for d in docs:
        meta, body = markdown.split_frontmatter(d.markdown)
        body = _AGENT_PREAMBLE.sub("", body.lstrip(), count=1)
        path = urlparse(d.url).path.strip("/") or "index"
        if path in seen:
            continue
        seen.add(path)
        title = re.split(r"\s+[|–—]\s+", d.title)[0].strip() or d.title  # "Overview | Kubeflow" → "Overview"
        if p := build_page(meta or {"title": title}, body, path, d.url, d.url, title):
            pages.append(p)
    digest = hashlib.sha256("".join(p.content_hash for p in pages).encode()).hexdigest()
    now = datetime.now(UTC).replace(microsecond=0).isoformat()
    ds = DocSet(spec.id, "latest", "current", True, Path("."), [], spec.strategy, digest[:40], now, spec.web.base)
    return ds, pages


# ---------------------------------------------------------------------- sync
def sync_source(spec: SourceSpec, store: Store, force: bool = False, rebuild: bool = True) -> SyncReport:
    """Index one project. Pass rebuild=False when syncing many and call store.rebuild_fts() once."""
    report = SyncReport(spec.id)
    store.upsert_project(spec)
    prefetched: dict[str, list[Page]] = {}
    if spec.strategy == "git":
        docsets = resolve_docsets(spec, config.cache_dir())
    else:
        ds, pages = web_docset(spec)
        docsets, prefetched[ds.version] = [ds], pages
    changed = False
    for ds in docsets:
        try:
            pages = prefetched.get(ds.version) if ds.version in prefetched else \
                [p for root, rel, f in iter_files(ds, spec) if (p := parse_page(ds, spec, root, rel, f))]
            vhash = hashlib.sha256("".join(f"{p.path}:{p.content_hash}" for p in pages).encode()).hexdigest()[:16]
            if not force and store.version_hash(spec.id, ds.version) == vhash:
                store.touch_version(ds)
                report.versions.append(VersionReport(ds.version, "unchanged", len(pages)))
                continue
            n_pages, n_chunks = store.replace_version(ds, pages, vhash)
            changed = True
            report.versions.append(VersionReport(ds.version, "indexed", n_pages, n_chunks))
        except Exception as e:  # keep other versions going
            report.versions.append(VersionReport(ds.version, "error", detail=str(e)))
    report.pruned = store.prune_versions(spec.id, {d.version for d in docsets})
    report.changed = changed or bool(report.pruned)
    if rebuild and report.changed:
        store.rebuild_fts()
    return report
