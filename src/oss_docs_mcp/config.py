"""Filesystem locations. Everything is overridable by env vars so the same code runs
from a dev clone, a container, or `uvx`."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def home() -> Path:
    """Data dir: SQLite index + git checkouts cache."""
    return Path(os.environ.get("OSS_DOCS_HOME", REPO_ROOT / "data"))


def sources_dir() -> Path:
    """Directory with one `<id>.yaml` source manifest per project."""
    return Path(os.environ.get("OSS_DOCS_SOURCES", REPO_ROOT / "sources"))


def db_path() -> Path:
    return Path(os.environ.get("OSS_DOCS_DB", home() / "oss_docs.db"))


def cache_dir() -> Path:
    return home() / "cache"
