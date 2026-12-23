"""Fetch a pre-built index published by .github/workflows/sync-index.yml (`oss-docs pull`)."""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import sqlite3
from pathlib import Path

import httpx

DEFAULT_REPO = os.environ.get("OSS_DOCS_RELEASE_REPO", "villadalmine/oss-docs-mcp")
ASSET = "oss_docs.db.gz"


def find_release(client: httpx.Client, repo: str, tag: str | None = None) -> dict:
    r = client.get(f"https://api.github.com/repos/{repo}/releases", params={"per_page": 30})
    r.raise_for_status()
    for rel in r.json():
        if (tag and rel["tag_name"] == tag) or (not tag and rel["tag_name"].startswith("index-")):
            if any(a["name"] == ASSET for a in rel.get("assets", [])):
                return rel
    raise LookupError(f"no release with {ASSET} in {repo}" + (f" (tag {tag})" if tag else ""))


def pull_index(client: httpx.Client, repo: str, dest: Path, tag: str | None = None) -> str:
    """Download + verify + atomically install the index. Returns the release tag."""
    rel = find_release(client, repo, tag)
    asset = next(a for a in rel["assets"] if a["name"] == ASSET)
    dest.parent.mkdir(parents=True, exist_ok=True)
    gz, tmp = dest.with_suffix(".db.gz.part"), dest.with_suffix(".db.part")
    with client.stream("GET", asset["browser_download_url"], follow_redirects=True) as r:
        r.raise_for_status()
        sha = hashlib.sha256()
        with gz.open("wb") as fh:
            for chunk in r.iter_bytes():
                fh.write(chunk)
                sha.update(chunk)
    if (want := asset.get("digest")) and want != f"sha256:{sha.hexdigest()}":
        gz.unlink()
        raise RuntimeError(f"checksum mismatch: GitHub says {want}, got sha256:{sha.hexdigest()}")
    with gzip.open(gz, "rb") as src, tmp.open("wb") as dst:
        shutil.copyfileobj(src, dst)
    gz.unlink()
    con = sqlite3.connect(tmp)
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        n = con.execute("SELECT count(*) FROM chunks").fetchone()[0]
    finally:
        con.close()
    if not ok or n == 0:
        tmp.unlink()
        raise RuntimeError("downloaded index failed integrity check")
    if dest.exists():
        shutil.copy2(dest, dest.with_suffix(".db.bak"))
    tmp.replace(dest)
    return rel["tag_name"]
