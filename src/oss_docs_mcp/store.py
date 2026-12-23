"""SQLite + FTS5 index. One file, no server, no GPU: easy to ship as a release asset."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sqlite3
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

from oss_docs_mcp import config
from oss_docs_mcp.models import DocSet, Page, SourceSpec

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT, description TEXT, homepage TEXT, license TEXT,
    categories TEXT, repo TEXT, spec TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS versions (
    project TEXT, version TEXT, kind TEXT, is_latest INTEGER, ref TEXT,
    commit_sha TEXT, commit_date TEXT, content_hash TEXT, pages INTEGER, chunks INTEGER,
    tokens INTEGER, synced_at TEXT,
    PRIMARY KEY (project, version)
);
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY, project TEXT, version TEXT, path TEXT, url TEXT, source_url TEXT,
    title TEXT, description TEXT, content_hash TEXT, page_key TEXT, norm_hash TEXT,
    UNIQUE (project, version, path)
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, page_id INTEGER, project TEXT, version TEXT, ord INTEGER,
    title TEXT, heading TEXT, anchor TEXT, content TEXT, tokens INTEGER
);
CREATE INDEX IF NOT EXISTS idx_chunks_page ON chunks(page_id, ord);
CREATE INDEX IF NOT EXISTS idx_chunks_pv ON chunks(project, version);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    project UNINDEXED, version UNINDEXED, title, heading, content,
    content='chunks', content_rowid='id', tokenize='porter unicode61'
);
"""

_TOKEN = re.compile(r"[\w][\w.\-/]*", re.UNICODE)


@dataclass
class Hit:
    chunk_id: int
    project: str
    version: str
    title: str
    heading: str
    url: str
    tokens: int
    snippet: str
    score: float


def _neg_version(v: str) -> tuple[int, ...]:
    return tuple(-int(n) for n in re.findall(r"\d+", v))


def now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


@contextmanager
def staged(path: Path | None = None) -> Iterator[Store]:
    """Write to a copy of the index and swap it in at the end, so readers never see a half-synced one.

    Between `replace_version` and `rebuild_fts` the full-text index points at rows that are gone or belong
    to another page. Readers open the file on every query, so the atomic rename is all they need.
    If the block raises, the published index stays as it was. One writer at a time (lock file).
    """
    live = Path(path or config.db_path())
    live.parent.mkdir(parents=True, exist_ok=True)
    tmp = live.with_suffix(".db.next")
    with live.with_suffix(".db.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"another sync is writing {live}") from None
        try:
            tmp.unlink(missing_ok=True)
            if live.exists():
                shutil.copy2(live, tmp)
            yield Store(tmp)
            os.replace(tmp, live)
        finally:
            tmp.unlink(missing_ok=True)


class Store:
    def __init__(self, path: Path | None = None, readonly: bool = False):
        self.path = Path(path or config.db_path())
        self.readonly = readonly
        if readonly:  # servers only read: no schema changes, no write permission needed
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(_SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(pages)")}
            for col in ("page_key", "norm_hash"):  # v1 → v2 (run `oss-docs sync --force` to fill them)
                if col not in cols:
                    c.execute(f"ALTER TABLE pages ADD COLUMN {col} TEXT")
            c.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True) if self.readonly else sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            if not self.readonly:
                c.commit()
        finally:
            c.close()

    # ---------------------------------------------------------------- writes
    def upsert_project(self, spec: SourceSpec) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO projects VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    spec.id, spec.name, spec.description, spec.homepage, spec.license,
                    json.dumps(spec.categories), spec.origin, spec.model_dump_json(), now(),
                ),
            )

    def version_hash(self, project: str, version: str) -> str | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT content_hash FROM versions WHERE project=? AND version=?", (project, version)
            ).fetchone()
        return row["content_hash"] if row else None

    def replace_version(self, ds: DocSet, pages: list[Page], content_hash: str) -> tuple[int, int]:
        with self.conn() as c:
            # ids are never reused: an old id must say "not found", not return another page
            row = c.execute("SELECT max(coalesce((SELECT max(id) FROM chunks), 0),"
                            " coalesce((SELECT CAST(value AS INTEGER) FROM meta WHERE key='last_chunk_id'), 0))").fetchone()
            next_id = row[0] + 1
            self._delete_version(c, ds.project, ds.version)
            n_chunks = tokens = 0
            for p in pages:
                cur = c.execute(
                    "INSERT INTO pages (project, version, path, url, source_url, title, description, content_hash,"
                    " page_key, norm_hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (ds.project, ds.version, p.path, p.url, p.source_url, p.title, p.description, p.content_hash,
                     p.key or p.path, p.norm_hash or p.content_hash),
                )
                c.executemany(
                    "INSERT INTO chunks (id, page_id, project, version, ord, title, heading, anchor, content, tokens)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [
                        (next_id + i, cur.lastrowid, ds.project, ds.version, ch.ord, p.title, ch.heading, ch.anchor, ch.content, ch.tokens)
                        for i, ch in enumerate(p.chunks)
                    ],
                )
                next_id += len(p.chunks)
                n_chunks += len(p.chunks)
                tokens += sum(ch.tokens for ch in p.chunks)
            c.execute("INSERT OR REPLACE INTO meta VALUES ('last_chunk_id', ?)", (str(next_id - 1),))
            c.execute(
                "INSERT OR REPLACE INTO versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ds.project, ds.version, ds.kind, int(ds.is_latest), ds.ref, ds.commit_sha, ds.commit_date,
                    content_hash, len(pages), n_chunks, tokens, now(),
                ),
            )
        return len(pages), n_chunks

    def touch_version(self, ds: DocSet) -> None:
        """Content unchanged: refresh pointers (sha / latest flag) without reindexing."""
        with self.conn() as c:
            c.execute(
                "UPDATE versions SET is_latest=?, ref=?, commit_sha=?, commit_date=?, synced_at=?"
                " WHERE project=? AND version=?",
                (int(ds.is_latest), ds.ref, ds.commit_sha, ds.commit_date, now(), ds.project, ds.version),
            )

    def prune_versions(self, project: str, keep: set[str]) -> list[str]:
        with self.conn() as c:
            have = [r["version"] for r in c.execute("SELECT version FROM versions WHERE project=?", (project,))]
            gone = [v for v in have if v not in keep]
            for v in gone:
                self._delete_version(c, project, v)
        return gone

    def rebuild_fts(self) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
            c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")
        c = sqlite3.connect(self.path, isolation_level=None)
        try:
            c.execute("VACUUM")
        finally:
            c.close()

    @staticmethod
    def _delete_version(c: sqlite3.Connection, project: str, version: str) -> None:
        c.execute("DELETE FROM chunks WHERE project=? AND version=?", (project, version))
        c.execute("DELETE FROM pages WHERE project=? AND version=?", (project, version))
        c.execute("DELETE FROM versions WHERE project=? AND version=?", (project, version))

    # ----------------------------------------------------------------- reads
    def projects(self) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute(
                "SELECT p.*, (SELECT version FROM versions v WHERE v.project=p.id AND v.is_latest=1) AS latest,"
                " (SELECT group_concat(version, ', ') FROM versions v WHERE v.project=p.id) AS all_versions,"
                " (SELECT sum(tokens) FROM versions v WHERE v.project=p.id) AS tokens"
                " FROM projects p ORDER BY p.id"
            ).fetchall()

    def versions(self, project: str) -> list[sqlite3.Row]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM versions WHERE project=?", (project,)).fetchall()
        return sorted(rows, key=lambda r: (-r["is_latest"], r["kind"] != "release", _neg_version(r["version"])))

    def resolve_version(self, project: str, version: str | None) -> str | None:
        """None/'latest' → latest release; exact match; else 'v'-prefix tolerant / prefix match."""
        rows = self.versions(project)
        if not rows:
            return None
        if version in (None, "", "latest"):
            latest = [r["version"] for r in rows if r["is_latest"]]
            return latest[0] if latest else rows[0]["version"]
        names = [r["version"] for r in rows]
        v = version.strip()
        for cand in (v, v.lstrip("v"), f"v{v}"):
            if cand in names:
                return cand
        pref = [n for n in names if n.lstrip("v").startswith(v.lstrip("v"))]
        return pref[0] if pref else None

    def search(self, query: str, project: str | None = None, version: str | None = None,
               limit: int = 5, per_page: int = 2, require_all: bool = False) -> list[Hit]:
        """BM25 search. All terms first, then any term (unless require_all, for precision callers)."""
        terms = [t for t in _TOKEN.findall(query) if len(t) > 1]
        if not terms:
            return []
        quoted = [f'"{t}"' for t in terms]
        if require_all:
            return self._search(" ".join(quoted), project, version, limit, per_page)
        # precision first (all terms), then recall (any term)
        for expr in (" ".join(quoted), " OR ".join(quoted)):
            hits = self._search(expr, project, version, limit, per_page)
            if len(hits) >= min(limit, 3) or expr.count(" OR ") or len(terms) == 1:
                return hits
        return hits

    def _search(self, expr: str, project: str | None, version: str | None, limit: int, per_page: int) -> list[Hit]:
        where, params = ["chunks_fts MATCH ?"], [expr]
        if project:
            where.append("c.project = ?")
            params.append(project)
            resolved = self.resolve_version(project, version)
            if resolved is None:
                return []
            where.append("c.version = ?")
            params.append(resolved)
        else:
            where.append("EXISTS (SELECT 1 FROM versions v WHERE v.project=c.project AND v.version=c.version AND v.is_latest=1)")
        sql = (
            "SELECT c.id, c.project, c.version, c.title, c.heading, c.anchor, c.tokens, c.page_id, p.url,"
            " snippet(chunks_fts, 4, '«', '»', ' … ', 28) AS snip,"
            " bm25(chunks_fts, 0, 0, 6.0, 3.0, 1.0) AS score"
            " FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN pages p ON p.id = c.page_id"
            f" WHERE {' AND '.join(where)} ORDER BY score LIMIT ?"
        )
        params.append(limit * 6)
        with self.conn() as c:
            rows = c.execute(sql, params).fetchall()
        hits, seen = [], {}
        for r in rows:
            seen[r["page_id"]] = seen.get(r["page_id"], 0) + 1
            if seen[r["page_id"]] > per_page:
                continue
            url = r["url"] + (f"#{r['anchor']}" if r["anchor"] else "")
            snip = re.sub(r"\s+", " ", r["snip"]).strip()
            hits.append(Hit(r["id"], r["project"], r["version"], r["title"], r["heading"], url, r["tokens"], snip, r["score"]))
            if len(hits) >= limit:
                break
        return hits

    def chunks_by_id(self, ids: list[int]) -> list[sqlite3.Row]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        with self.conn() as c:
            rows = c.execute(
                "SELECT c.*, p.url, p.source_url, p.path, v.commit_sha FROM chunks c"
                " JOIN pages p ON p.id=c.page_id JOIN versions v ON v.project=c.project AND v.version=c.version"
                f" WHERE c.id IN ({marks})",
                ids,
            ).fetchall()
        order = {i: n for n, i in enumerate(ids)}
        return sorted(rows, key=lambda r: order[r["id"]])

    def find_page(self, project: str, version: str, needle: str) -> sqlite3.Row | None:
        with self.conn() as c:
            for sql in (
                "SELECT * FROM pages WHERE project=? AND version=? AND (path=? OR url=?)",
                "SELECT * FROM pages WHERE project=? AND version=? AND (path LIKE ? OR url LIKE ?) ORDER BY length(path)",
                "SELECT * FROM pages WHERE project=? AND version=? AND (title LIKE ? OR title LIKE ?) ORDER BY length(path)",
            ):
                arg = needle if "LIKE" not in sql else f"%{needle.strip('/')}%"
                row = c.execute(sql, (project, version, arg, arg)).fetchone()
                if row:
                    return row
        return None

    def outline(self, page_id: int) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute(
                "SELECT id, ord, heading, anchor, tokens FROM chunks WHERE page_id=? ORDER BY ord", (page_id,)
            ).fetchall()

    def stats(self) -> dict:
        with self.conn() as c:
            row = c.execute(
                "SELECT (SELECT count(*) FROM projects) projects, (SELECT count(*) FROM versions) versions,"
                " (SELECT count(*) FROM pages) pages, (SELECT count(*) FROM chunks) chunks,"
                " (SELECT coalesce(sum(tokens),0) FROM chunks) tokens"
            ).fetchone()
        return dict(row) | {"db_bytes": self.path.stat().st_size}

    # ------------------------------------------------------------- diffs (H5)
    def diff(self, project: str, old: str, new: str) -> dict[str, list]:
        """Pages added / removed / moved / changed between two versions (matched by page_key, then title)."""
        with self.conn() as c:
            rows = {
                v: {r["page_key"]: r for r in c.execute(
                    "SELECT page_key, title, url, content_hash, norm_hash FROM pages WHERE project=? AND version=?",
                    (project, v))}
                for v in (old, new)
            }
        a, b = rows[old], rows[new]
        added = {k: b[k] for k in b.keys() - a.keys()}
        removed = {k: a[k] for k in a.keys() - b.keys()}
        # moved = same title (unique on both sides) under a different path
        by_title_rm = Counter(r["title"] for r in removed.values())
        by_title_add = Counter(r["title"] for r in added.values())
        moved = []
        for ka, ra in list(added.items()):
            if by_title_add[ra["title"]] != 1 or by_title_rm[ra["title"]] != 1:
                continue
            kr = next(k for k, r in removed.items() if r["title"] == ra["title"])
            moved.append((removed.pop(kr), added.pop(ka)))
        common = a.keys() & b.keys()
        changed = [b[k] for k in common if (a[k]["norm_hash"] or a[k]["content_hash"]) != (b[k]["norm_hash"] or b[k]["content_hash"])]
        bumped = [b[k] for k in common if a[k]["content_hash"] != b[k]["content_hash"] and b[k] not in changed]
        key = lambda r: r["url"]  # noqa: E731
        return {
            "added": sorted(added.values(), key=key),
            "removed": sorted(removed.values(), key=key),
            "moved": sorted(moved, key=lambda p: p[1]["url"]),
            "changed": sorted(changed, key=key),
            "version_bump_only": sorted(bumped, key=key),
            "unchanged": [b[k] for k in common if a[k]["content_hash"] == b[k]["content_hash"]],
        }
