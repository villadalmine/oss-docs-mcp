"""Source manifest schema (sources/*.yaml) and internal records.

A *source* describes WHERE a project's docs live and HOW they are versioned.
The engine itself is project-agnostic: adding a project = adding a YAML file.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class GitSpec(BaseModel):
    """Docs-as-code in a git repository (preferred strategy)."""

    repo: str = Field(description="Clone URL, e.g. https://github.com/kserve/website")
    ref: str = Field("main", description="Branch used for docusaurus/branch modes and the 'current' version")
    docs_dirs: list[str] = Field(
        default_factory=lambda: ["docs"],
        description="Repo-relative dirs holding the docs (branch / git_tags modes).",
    )
    extensions: list[str] = Field(default_factory=lambda: [".md", ".mdx"])
    exclude: list[str] = Field(default_factory=list, description="Globs relative to a docs dir to skip")

    @property
    def web_url(self) -> str:
        return self.repo.removesuffix(".git").rstrip("/")


class VersionSpec(BaseModel):
    """How to enumerate versions.

    - docusaurus: read versions.json and index versioned_docs/version-<v>/ (one checkout)
    - git_tags:   one sparse checkout per release tag matching tag_pattern
    - branch:     a single rolling version from git.ref (projects without versioned docs)
    """

    mode: Literal["docusaurus", "git_tags", "branch"] = "branch"
    keep: int = Field(3, ge=1, description="How many most-recent releases to keep indexed")
    include_current: bool = Field(False, description="Also index the unreleased docs on git.ref")
    current_label: str = "next"
    tag_pattern: str = r"^v?\d+\.\d+\.\d+$"


class UrlSpec(BaseModel):
    """How a file path maps to the public docs URL (best effort; `source_url` is always exact)."""

    docs_base: str = Field(description="Public URL of the docs root, trailing slash")
    style: Literal["docusaurus", "hugo", "mkdocs", "plain"] = "plain"
    current_path: str = Field("next", description="Docusaurus route segment for unreleased docs")


class SourceSpec(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str
    description: str = ""
    homepage: str = ""
    license: str = "unknown"
    categories: list[str] = Field(default_factory=list)
    strategy: Literal["git"] = "git"
    git: GitSpec
    versions: VersionSpec = Field(default_factory=VersionSpec)
    url: UrlSpec


@dataclass
class DocSet:
    """One version of one project, materialised on disk."""

    project: str
    version: str
    kind: Literal["release", "current"]
    is_latest: bool
    checkout: Path
    roots: list[str]  # repo-relative dirs inside `checkout`
    ref: str
    commit_sha: str
    commit_date: str
    url_prefix: str


@dataclass
class Chunk:
    ord: int
    heading: str  # "Title › Section › Subsection"
    anchor: str
    content: str

    @property
    def tokens(self) -> int:
        return max(1, len(self.content) // 4)


@dataclass
class Page:
    path: str  # repo-relative
    url: str
    source_url: str
    title: str
    description: str
    content_hash: str
    chunks: list[Chunk] = field(default_factory=list)
