"""`oss-docs probe`: decide the best acquisition strategy for a docs site or repo.

Signals, in order of value (see docs/STRATEGIES.md):
  git repo with a versioned framework > git branch > llms-full.txt > llms.txt > crawl.
Uses the GitHub REST API (token from GITHUB_TOKEN / GH_TOKEN / `gh auth token` if available).
"""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
import yaml

UA = {"User-Agent": "oss-docs-mcp-probe/0.1 (+https://github.com/villadalmine/oss-docs-mcp)"}
_GH_LINK = re.compile(r"github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/(edit|blob|tree)/([\w.-]+)/([^\s\"'#?<>)]+))?[\s\"'#?<>)/]")
_SEMVER = re.compile(r"^v?\d+\.\d+\.\d+$")
_VERDIR = re.compile(r"^(latest|main|v?\d+\.\d+(\.\d+|\.x)?)$")
_IGNORE_OWNERS = {"facebook", "withastro", "gohugoio", "mintlify", "squidfunk", "sponsors", "orgs", "features",
                  "topics", "apps", "marketplace", "login", "settings"}
DOC_EXT = (".md", ".mdx")


@dataclass
class Strategy:
    score: int
    name: str
    reason: str
    spec: dict | None = None
    docs: int = 0  # md/mdx files covered


@dataclass
class Report:
    target: str
    site: str | None = None
    llms_txt: int | None = None  # bytes
    llms_full: int | None = None
    sitemap: bool = False
    repos: list[tuple[str, int]] = field(default_factory=list)  # (owner/repo, weight)
    findings: dict[str, list[str]] = field(default_factory=dict)
    strategies: list[Strategy] = field(default_factory=list)


def _gh_token() -> str | None:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


class GitHub:
    def __init__(self, client: httpx.Client):
        self.c = client
        tok = _gh_token()
        self.h = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {tok}"} if tok else {})}

    def get(self, path: str, **params):
        r = self.c.get(f"https://api.github.com/{path}", headers=self.h, params=params)
        return r.json() if r.status_code == 200 else None


def _fetch(c: httpx.Client, url: str) -> httpx.Response | None:
    try:
        return c.get(url, headers=UA, follow_redirects=True, timeout=20)
    except httpx.HTTPError:
        return None


def _site_signals(c: httpx.Client, rep: Report, url: str) -> Counter:
    weights: Counter = Counter()
    parsed = urlparse(url)
    root = f"{parsed.scheme}://{parsed.netloc}/"
    rep.site = url
    bases = {root, url if url.endswith("/") else url + "/"}
    for b in bases:
        for name in ("llms-full.txt", "llms.txt"):
            r = _fetch(c, urljoin(b, name))
            if r is not None and r.status_code == 200 and "text" in r.headers.get("content-type", "text") \
                    and not r.text.lstrip().lower().startswith("<!doctype"):
                setattr(rep, "llms_full" if name == "llms-full.txt" else "llms_txt", len(r.content))
                for m in _GH_LINK.finditer(r.text[:20000] + " "):
                    weights[f"{m[1]}/{m[2]}"] += 2
    r = _fetch(c, urljoin(root, "sitemap.xml"))
    rep.sitemap = bool(r is not None and r.status_code == 200
                       and ("<urlset" in r.text[:2000] or "<sitemapindex" in r.text[:2000]))
    for page in [url] + ([root] if root != url else []):
        r = _fetch(c, page)
        if r is None or r.status_code != 200:
            continue
        for m in _GH_LINK.finditer(r.text + " "):
            owner, repo = m[1], m[2]
            if owner.lower() in _IGNORE_OWNERS:
                continue
            weights[f"{owner}/{repo}"] += 5 if m[3] in ("edit", "blob") else 1
    return weights


def _analyse_repo(gh: GitHub, full: str, rep: Report) -> list[Strategy]:
    info = gh.get(f"repos/{full}")
    if not info:
        return []
    branch = info["default_branch"]
    tree = gh.get(f"repos/{full}/git/trees/{branch}", recursive="1") or {}
    paths = [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob"]
    dirs = {t["path"] for t in tree.get("tree", []) if t.get("type") == "tree"}
    tags = [t["name"] for t in (gh.get(f"repos/{full}/tags", per_page="100") or [])]
    semver = [t for t in tags if _SEMVER.match(t)]
    license_ = (info.get("license") or {}).get("spdx_id") or "unknown"
    notes = rep.findings.setdefault(full, [])
    notes.append(f"branch={branch} license={license_} stars={info.get('stargazers_count')} "
                 f"semver_tags={len(semver)} (newest: {', '.join(semver[:3]) or '-'})")
    if tree.get("truncated"):
        notes.append("tree truncated by GitHub API (very large repo): detection may be partial")
    repo_url = info["html_url"]
    base = {"id": _guess_id(full), "name": _guess_id(full), "description": info.get("description") or "",
            "homepage": info.get("homepage") or rep.site or "", "license": license_, "categories": [],
            "strategy": "git"}
    out: list[Strategy] = []

    def count_docs(prefix: str) -> int:
        p = prefix.rstrip("/") + "/"
        return sum(1 for x in paths if x.startswith(p) and x.endswith(DOC_EXT))

    site = rep.site or info.get("homepage") or ""

    # Docusaurus
    for cfg in [p for p in paths if re.search(r"(^|/)docusaurus\.config\.(js|ts|mjs|cjs)$", p)]:
        root = cfg.rsplit("/", 1)[0] if "/" in cfg else ""
        sub = f"{root}/" if root else ""
        has_versions = f"{sub}versions.json" in paths
        n_cur, n_ver = count_docs(f"{sub}docs"), count_docs(f"{sub}versioned_docs")
        notes.append(f"docusaurus at '{root or '.'}': versions.json={has_versions} docs={n_cur} versioned_docs={n_ver}")
        if n_cur + n_ver == 0:
            continue
        spec = base | {
            "git": {"repo": repo_url, "ref": branch},
            "versions": {"mode": "docusaurus", "keep": 3, "include_current": n_cur > 0,
                         **({"docusaurus_root": root} if root else {})},
            "url": {"docs_base": _docs_base(site), "style": "docusaurus", "current_path": "next"},
        }
        if not has_versions:
            spec["versions"] = {"mode": "branch"}
            spec["git"]["docs_dirs"] = [f"{sub}docs"]
        out.append(Strategy(100 if has_versions else 80, "git:docusaurus" + ("+versions" if has_versions else ""),
                            f"Docusaurus site in repo ({n_cur + n_ver} md/mdx); "
                            + ("versions.json gives release-pinned docs" if has_versions else "unversioned"), spec,
                            n_cur + n_ver))

    # Hugo
    for cfg in [p for p in paths if re.search(r"(^|/)(hugo\.(ya?ml|toml|json)|config\.toml)$", p)]:
        root = cfg.rsplit("/", 1)[0] if "/" in cfg else ""
        sub = f"{root}/" if root else ""
        for docs in (f"{sub}content/en/docs", f"{sub}content/docs", f"{sub}content/en", f"{sub}content"):
            if docs not in dirs:
                continue
            n = count_docs(docs)
            if not n:
                continue
            sections = sorted({x.split("/")[len(docs.split("/"))] for x in dirs
                               if x.startswith(docs + "/") and x.count("/") == docs.count("/") + 2
                               and _VERDIR.match(x.rsplit("/", 1)[1])})
            notes.append(f"hugo at '{root or '.'}': {docs} ({n} md), version-dir sections={sections or '-'}")
            uses_reuse = any("assets/" in p and p.endswith(".md") for p in paths)
            if sections:
                spec = base | {
                    "git": {"repo": repo_url, "ref": branch},
                    "versions": {"mode": "version_dirs", "roots": [f"{docs}/{s}/{{dir}}" for s in sections],
                                 "latest_dir": "latest", "keep": 2, "include_current": True,
                                 "current_dir": "main", "current_label": "main"},
                    "url": {"docs_base": _docs_base(site), "style": "hugo", "content_root": docs},
                }
                if uses_reuse:
                    spec["hugo"] = {"include_shortcodes": ["reuse"], "include_dirs": [f"{sub}assets"],
                                    "conditionals": {"version": "version", "conditional-text": "section"}}
                out.append(Strategy(95, "git:hugo+version_dirs",
                                    f"Hugo with per-version dirs under {docs}/<section>/ (sections: {', '.join(sections)})"
                                    + ("; shared assets/*.md → check for include shortcodes" if uses_reuse else ""), spec, n))
            else:
                spec = base | {
                    "git": {"repo": repo_url, "ref": branch, "docs_dirs": [docs]},
                    "versions": {"mode": "branch"},
                    "url": {"docs_base": _docs_base(site), "style": "hugo"},
                }
                out.append(Strategy(80, "git:hugo", f"Hugo site, {n} md under {docs}; not versioned → branch", spec, n))
            break

    # MkDocs / Mintlify / Sphinx / plain docs dir in a code repo
    for cfg in [p for p in paths if re.search(r"(^|/)mkdocs\.ya?ml$", p)]:
        root = cfg.rsplit("/", 1)[0] if "/" in cfg else ""
        docs = f"{root}/docs" if root else "docs"
        if count_docs(docs):
            out.append(_code_repo_strategy(base, repo_url, branch, [docs], "mkdocs", site, semver, count_docs(docs),
                                           "MkDocs"))
    for cfg in [p for p in paths if re.search(r"(^|/)(docs|mint)\.json$", p)]:
        root = cfg.rsplit("/", 1)[0] if "/" in cfg else ""
        n = count_docs(root) if root else 0
        if n:
            subdirs = sorted({p[len(root) + 1:].split("/")[0] for p in paths
                              if p.startswith(root + "/") and p.endswith(DOC_EXT) and p.count("/") > root.count("/") + 1})
            big = [f"{root}/{d}" for d in subdirs if count_docs(f"{root}/{d}") >= 5] or [root]
            s = _code_repo_strategy(base, repo_url, branch, big, "mintlify", site, semver, n, "Mintlify (docs.json)")
            s.spec["url"]["content_root"] = root
            out.append(s)
    for d in ("docs", "doc", "documentation"):
        if d in dirs and count_docs(d) >= 5 and not any(s.spec and d in str(s.spec.get("git")) for s in out):
            out.append(_code_repo_strategy(base, repo_url, branch, [d], "plain", site, semver, count_docs(d),
                                           "Markdown docs folder"))
    if any(p.endswith("conf.py") and p.startswith("docs") for p in paths):
        notes.append("Sphinx conf.py found: .rst not supported yet (H3 backlog) → consider llms.txt / crawl")
    return out


def _code_repo_strategy(base, repo_url, branch, docs, style, site, semver, n, label) -> Strategy:
    versioned = len(semver) >= 2
    spec = base | {
        "git": {"repo": repo_url, "ref": branch, "docs_dirs": docs},
        "versions": ({"mode": "git_tags", "keep": 2, "include_current": True} if versioned else {"mode": "branch"}),
        "url": {"docs_base": _docs_base(site) if style != "mintlify" else _site_root(site), "style": style},
    }
    return Strategy(90 if versioned else 75, f"git:{style}" + ("+tags" if versioned else ""),
                    f"{label}: {n} md/mdx in {', '.join(docs)}; "
                    + ("release tags → one sparse checkout per tag" if versioned else "no semver tags → branch"), spec, n)


def _guess_id(full: str) -> str:
    owner, repo = full.split("/")
    name = repo.lower()
    for junk in (".github.io", "-website", "-docs", "website", "docs"):
        name = name.replace(junk, "")
    name = name.strip("-.") or owner.lower()
    return re.sub(r"[^a-z0-9-]", "-", name)


def _site_root(site: str) -> str:
    p = urlparse(site)
    return f"{p.scheme}://{p.netloc}/" if p.netloc else ""


def _docs_base(site: str) -> str:
    if not site:
        return "https://CHANGE-ME/docs/"
    p = urlparse(site)
    i = p.path.find("/docs")
    path = p.path[: i + 6] if i >= 0 else (p.path.rstrip("/") + "/docs/")
    return f"{p.scheme}://{p.netloc}{path}"


def probe(target: str) -> Report:
    rep = Report(target)
    with httpx.Client(headers=UA) as c:
        gh = GitHub(c)
        weights: Counter = Counter()
        m = re.match(r"^(?:https?://)?github\.com/([\w.-]+)/([\w.-]+)", target)
        if m:
            weights[f"{m[1]}/{m[2].removesuffix('.git')}"] += 100
        else:
            url = target if target.startswith("http") else f"https://{target}"
            weights = _site_signals(c, rep, url)
        top = weights.most_common(1)
        if top:
            owner, repo = top[0][0].split("/")
            # keep the main project's org only, plus its conventional website repos
            weights = Counter({k: w for k, w in weights.items() if k.split("/")[0].lower() == owner.lower()})
            host = urlparse(rep.site or "").netloc.split(":")[0]
            for cand in (f"{owner}/website", f"{owner}/{owner}.github.io", f"{owner}/{repo}.github.io",
                         f"{owner}/docs", f"{owner}/{repo}-website", f"{owner}/{repo}-docs",
                         *( [f"{owner}/{host}"] if host else [] )):
                if cand not in weights and gh.get(f"repos/{cand}"):
                    weights[cand] = 1
        rep.repos = weights.most_common(5)
        for full, _ in rep.repos:
            rep.strategies += _analyse_repo(gh, full, rep)
    if rep.site:
        host = urlparse(rep.site).netloc
        root = _site_root(rep.site)
        web_id = re.sub(r"[^a-z0-9-]", "-", host.removeprefix("www.").removeprefix("docs.").split(".")[0].lower())
        base = {"id": web_id, "name": web_id, "homepage": root, "license": "unknown", "categories": []}
        include = [_docs_base(rep.site)] if "/docs" in rep.site else []
        if rep.llms_full:
            rep.strategies.append(Strategy(
                60, "llms-full.txt", f"site publishes llms-full.txt ({rep.llms_full // 1024} KiB): latest only, no versions",
                base | {"strategy": "llms_full", "web": {"base": root, "llms_full": urljoin(root, "llms-full.txt"),
                                                         **({"include": include} if include else {})}}))
        if rep.llms_txt:
            rep.strategies.append(Strategy(
                50, "llms.txt", f"site publishes llms.txt ({rep.llms_txt // 1024} KiB index): fetches each page's .md",
                base | {"strategy": "llms_txt", "web": {"base": root, "llms_txt": urljoin(root, "llms.txt"),
                                                        **({"include": include} if include else {})}}))
        rep.strategies.append(Strategy(
            30, "crawl4ai", "fallback: crawl the sitemap" + (" (sitemap.xml found)" if rep.sitemap else " (no sitemap!)")
            + ", robots.txt honoured; lossy HTML→markdown; needs `uv sync --extra crawl`",
            base | {"strategy": "crawl", "web": {"base": root, "max_pages": 300, "delay": 1.0,
                                                 **({"include": include} if include else {})}}))
    # coverage: a git source holding far fewer docs than the best one is probably a sub-project
    best_n = max((st.docs for st in rep.strategies), default=0)
    for st in rep.strategies:
        if st.name.startswith("git:") and best_n and st.docs < 0.4 * best_n:
            st.score -= 25
            st.reason += f" [only {st.docs}/{best_n} docs → likely a sub-project]"
    rep.strategies.sort(key=lambda s: -s.score)
    return rep


def render_yaml(spec: dict) -> str:
    return yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=110)
