"""Non-git strategies (H4): llms-full.txt, llms.txt, crawl (crawl4ai, optional extra).

All return `WebDoc`s (url, title, markdown) that go through the same cleaning/chunking
as git pages. Politeness: robots.txt is honoured, requests are spaced by `delay`, and a
custom User-Agent identifies the bot.
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

from oss_docs_mcp.models import WebSpec

UA = "oss-docs-mcp/0.1 (+https://github.com/villadalmine/oss-docs-mcp)"
_FENCE = re.compile(r"^\s*(```|~~~)")
_SOURCE = re.compile(r"^(?:Source|URL):\s*(\S+)\s*$")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


@dataclass
class WebDoc:
    url: str
    title: str
    markdown: str


class _Polite:
    def __init__(self, spec: WebSpec):
        self.spec = spec
        self.client = httpx.Client(headers={"User-Agent": UA}, follow_redirects=True, timeout=30)
        self.robots = urllib.robotparser.RobotFileParser()
        try:
            r = self.client.get(urljoin(spec.base, "/robots.txt"))
            self.robots.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            self.robots.parse([])
        self._last = 0.0

    def allowed(self, url: str) -> bool:
        if not self.robots.can_fetch(UA, url):
            return False
        if self.spec.include and not any(url.startswith(p) for p in self.spec.include):
            return False
        return not any(url.startswith(p) for p in self.spec.exclude)

    def get(self, url: str) -> httpx.Response | None:
        wait = self.spec.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        try:
            return self.client.get(url)
        except httpx.HTTPError:
            return None


# ------------------------------------------------------------------ llms-full.txt
def split_llms_full(text: str, fallback_url: str) -> list[WebDoc]:
    """Split a llms-full.txt into pages on '# Title' followed by a 'Source:'/'URL:' line."""
    lines = text.split("\n")
    starts: list[tuple[int, str, str]] = []  # (line index, title, url)
    in_fence = False
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence or not line.startswith("# "):
            continue
        for j in range(i + 1, min(i + 4, len(lines))):
            m = _SOURCE.match(lines[j].strip())
            if m:
                starts.append((i, line[2:].strip(), m.group(1)))
                break
    if not starts:
        return [WebDoc(fallback_url, "llms-full", text)]
    docs = []
    for k, (i, title, url) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        body = "\n".join(l for l in lines[i:end] if not _SOURCE.match(l.strip()))
        body = re.sub(r"\n---\s*$", "", body.rstrip())
        docs.append(WebDoc(url, title, body))
    return docs


def fetch_llms_full(spec: WebSpec) -> list[WebDoc]:
    pol = _Polite(spec)
    r = pol.get(spec.llms_full)
    if r is None or r.status_code != 200:
        raise RuntimeError(f"llms-full.txt not reachable: {spec.llms_full}")
    docs = split_llms_full(r.text, spec.llms_full)
    return [d for d in docs if pol.allowed(d.url)][: spec.max_pages]


# ------------------------------------------------------------------- llms.txt
def fetch_llms_txt(spec: WebSpec, log=print) -> list[WebDoc]:
    pol = _Polite(spec)
    r = pol.get(spec.llms_txt)
    if r is None or r.status_code != 200:
        raise RuntimeError(f"llms.txt not reachable: {spec.llms_txt}")
    links, seen = [], set()
    for title, url in _LINK.findall(r.text):
        if url not in seen and urlparse(url).netloc == urlparse(spec.base).netloc and pol.allowed(url):
            seen.add(url)
            links.append((title, url))
    docs, skipped = [], 0
    for title, url in links[: spec.max_pages]:
        md = _get_markdown(pol, url)
        if md is None:
            skipped += 1
            continue
        public = re.sub(r"\.md$", "", url)
        docs.append(WebDoc(public, title, md))
    if skipped:
        log(f"  llms.txt: {skipped} links had no markdown variant (use strategy: crawl for those)")
    return docs


def _get_markdown(pol: _Polite, url: str) -> str | None:
    for cand in ([url] if url.endswith(".md") else [url + ".md", url.rstrip("/") + "/index.md"]):
        r = pol.get(cand)
        if r is not None and r.status_code == 200:
            ctype = r.headers.get("content-type", "")
            if "markdown" in ctype or ("text/plain" in ctype and not r.text.lstrip().startswith("<")):
                return r.text
    return None


# ---------------------------------------------------------------------- crawl
def sitemap_urls(pol: _Polite, url: str, depth: int = 0) -> list[str]:
    r = pol.get(url)
    if r is None or r.status_code != 200 or depth > 2:
        return []
    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
    if "<sitemapindex" in r.text[:2000]:
        return [u for sm in locs for u in sitemap_urls(pol, sm, depth + 1)]
    return locs


def fetch_crawl(spec: WebSpec, log=print) -> list[WebDoc]:
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
    except ImportError as e:  # optional extra
        raise RuntimeError("strategy 'crawl' needs the optional extra: uv sync --extra crawl "
                           "&& uv run crawl4ai-setup") from e
    pol = _Polite(spec)
    urls = [u for u in sitemap_urls(pol, spec.sitemap or urljoin(spec.base, "/sitemap.xml")) if pol.allowed(u)]
    urls = list(dict.fromkeys(urls))[: spec.max_pages]
    log(f"  crawl: {len(urls)} URLs from sitemap (max_pages={spec.max_pages})")

    async def run() -> list[WebDoc]:
        cfg = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, mean_delay=spec.delay, check_robots_txt=True,
                               excluded_tags=["nav", "footer", "header", "aside"], user_agent=UA)
        out = []
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
            results = await crawler.arun_many(urls, config=cfg)
            for res in results:
                if not res.success:
                    continue
                md = res.markdown
                md = getattr(md, "fit_markdown", None) or getattr(md, "raw_markdown", None) or str(md or "")
                title = (res.metadata or {}).get("title") or res.url
                if md.strip():
                    out.append(WebDoc(res.url, str(title), md))
        return out

    return asyncio.run(run())


def fetch(spec_strategy: str, spec: WebSpec, log=print) -> list[WebDoc]:
    if spec_strategy == "llms_full":
        return fetch_llms_full(spec)
    if spec_strategy == "llms_txt":
        return fetch_llms_txt(spec, log)
    if spec_strategy == "crawl":
        return fetch_crawl(spec, log)
    raise ValueError(spec_strategy)
