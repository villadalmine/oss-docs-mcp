"""Path → public URL mapping per docs framework (best effort).

`source_url` (GitHub blob pinned to the commit) is always exact; `url` is what a
human would click on the live site.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

_NUM_PREFIX = re.compile(r"^\d+[-_]")
_INDEX_NAMES = {"index", "_index", "readme"}


def route(rel_path: str, style: str, meta: dict) -> str:
    """Route (no leading slash) of a doc file relative to its docs root."""
    p = PurePosixPath(rel_path)
    parts = list(p.parent.parts)
    stem = p.stem

    if style == "docusaurus":
        parts = [_NUM_PREFIX.sub("", s) for s in parts]
        stem = _NUM_PREFIX.sub("", stem)
        slug = meta.get("slug")
        if isinstance(slug, str) and slug:
            if slug.startswith("/"):
                return slug.strip("/")
            return "/".join([*parts, slug.strip("/")])
        if isinstance(meta.get("id"), str):
            stem = meta["id"]
        if stem.lower() in _INDEX_NAMES or (parts and stem == parts[-1]):
            return "/".join(parts)
        return "/".join([*parts, stem])

    if style == "hugo":
        if isinstance(meta.get("url"), str):
            return meta["url"].strip("/")
        if isinstance(meta.get("slug"), str):
            stem = meta["slug"]
        segs = parts if stem.lower() in _INDEX_NAMES else [*parts, stem]
        return "/".join(s.lower().replace(" ", "-") for s in segs)  # Hugo urlize: spaces → hyphens

    if style in ("mkdocs", "mintlify"):
        segs = parts if stem.lower() in _INDEX_NAMES else [*parts, stem]
        return "/".join(segs)

    return rel_path  # plain: keep the file name (e.g. GitHub-rendered docs)


def join(prefix: str, rte: str, style: str) -> str:
    if not rte:
        return prefix
    url = prefix.rstrip("/") + "/" + rte
    return url + "/" if style in ("hugo", "mkdocs") else url
