"""Minimal-bandwidth git access: shallow, blobless, sparse checkouts."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


# GitHub answers the big blob-fetch POST of a blobless sparse checkout (kubeflow, llm-d,
# sglang, vllm) with HTTP 400 over HTTP/2 ("RPC failed"); over HTTP/1.1 it works.
GIT_CONFIG = ("-c", "http.version=HTTP/1.1")


def _git(*args: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(
        ["git", *GIT_CONFIG, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def checkout(repo: str, ref: str, dest: Path) -> str:
    """Clone (or update) `repo` at `ref` (branch or tag) into `dest` with only root files.

    Returns the commit SHA. Call `set_sparse` afterwards to materialise dirs.
    """
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--quiet", "--depth=1", "--filter=blob:none", "--sparse", "--branch", ref, repo, str(dest))
    else:
        _git("fetch", "--quiet", "--depth=1", "origin", ref, cwd=dest)
        _git("checkout", "--quiet", "--force", "FETCH_HEAD", cwd=dest)
    return head(dest)


def set_sparse(dest: Path, paths: list[str]) -> None:
    _git("sparse-checkout", "set", *paths, cwd=dest)


def head(dest: Path) -> str:
    return _git("rev-parse", "HEAD", cwd=dest)


def commit_date(dest: Path) -> str:
    return _git("log", "-1", "--format=%cI", cwd=dest)


def version_key(tag: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", tag))


def release_tags(repo: str, pattern: str) -> list[str]:
    """Release tags matching `pattern`, newest first."""
    out = _git("ls-remote", "--tags", "--refs", repo)
    rx = re.compile(pattern)
    tags = [line.split("refs/tags/", 1)[1] for line in out.splitlines() if "refs/tags/" in line]
    return sorted((t for t in tags if rx.search(t)), key=version_key, reverse=True)


def release_branches(repo: str, pattern: str) -> list[str]:
    """Release branches matching `pattern` (e.g. release-1.32), newest first."""
    out = _git("ls-remote", "--heads", repo)
    rx = re.compile(pattern)
    heads = [line.split("refs/heads/", 1)[1] for line in out.splitlines() if "refs/heads/" in line]
    return sorted((h for h in heads if rx.search(h)), key=version_key, reverse=True)


def ls_dirs(dest: Path, path: str) -> list[str]:
    """Sub-directory names of `path` at HEAD (works on sparse/blobless clones: trees are local)."""
    out = _git("ls-tree", "-d", "--name-only", f"HEAD:{path.strip('/')}", cwd=dest)
    return [line for line in out.splitlines() if line]


def show(dest: Path, path: str) -> str | None:
    """Content of a file at HEAD without checking it out (None if absent)."""
    try:
        return _git("show", f"HEAD:{path}", cwd=dest)
    except GitError:
        return None
