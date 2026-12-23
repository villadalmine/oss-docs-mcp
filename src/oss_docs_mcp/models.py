"""Source manifest schema (sources/*.yaml) and internal records.

A *source* describes WHERE a project's docs live and HOW they are versioned.
The engine itself is project-agnostic: adding a project = adding a YAML file.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator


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
    root_files: list[str] = Field(default_factory=list, description="Files of the repo root to index too, e.g. [README.md]")

    @property
    def web_url(self) -> str:
        return self.repo.removesuffix(".git").rstrip("/")


class VersionSpec(BaseModel):
    """How to enumerate versions.

    - docusaurus: read versions.json and index versioned_docs/version-<v>/ (one checkout)
    - git_tags:   one sparse checkout per release tag matching tag_pattern
    - git_branches: one sparse checkout per release branch matching branch_pattern
                  (e.g. istio.io `release-1.32`; the version label is the pattern's group 1)
    - version_dirs: versions are sibling directories in one checkout
                  (e.g. Hugo content/docs/<section>/{latest,main,1.6.x})
    - branch:     a single rolling version from git.ref (projects without versioned docs)
    """

    mode: Literal["docusaurus", "git_tags", "git_branches", "version_dirs", "branch"] = "branch"
    keep: int = Field(3, ge=1, description="How many most-recent releases to keep indexed")
    include_current: bool = Field(False, description="Also index the unreleased docs on git.ref")
    current_label: str = "next"
    tag_pattern: str = r"^v?\d+\.\d+\.\d+$"
    branch_pattern: str = Field(r"^release-(\d+\.\d+)$", description="git_branches: release branches; group 1 = version")
    docusaurus_root: str = Field("", description="Repo subdir holding the Docusaurus site (e.g. 'site')")
    # version_dirs mode
    roots: list[str] = Field(default_factory=list, description="Templates with {dir}, e.g. content/docs/kubernetes/{dir}")
    dir_pattern: str = Field(r"^v?\d+\.\d+(\.\d+|\.x)?$", description="Which sibling dirs are releases")
    latest_dir: str | None = Field("latest", description="Dir that holds the latest release, if any")
    current_dir: str | None = Field("main", description="Dir with unreleased docs (used if include_current)")
    exclude_dirs: list[str] = Field(default_factory=list, description="Version dirs to ignore")


class UrlSpec(BaseModel):
    """How a file path maps to the public docs URL (best effort; `source_url` is always exact)."""

    docs_base: str = Field(description="Public URL of the docs root, trailing slash")
    style: Literal["docusaurus", "hugo", "mkdocs", "mintlify", "plain"] = "plain"
    content_root: str | None = Field(
        None, description="Repo-relative dir that maps to docs_base (default: each docs root)")
    current_path: str = Field("next", description="Docusaurus route segment for unreleased docs")
    version_base: str | None = Field(
        None, description="git_tags / git_branches: docs root of the NON-latest releases, with {version} "
                          "(e.g. https://istio.io/v{version}/docs/). Default: docs_base for every version")


class HugoSpec(BaseModel):
    """Hugo single-sourcing: resolve include shortcodes and version/section conditionals."""

    include_shortcodes: list[str] = Field(default_factory=lambda: ["reuse"])
    include_dirs: list[str] = Field(default_factory=list, description="e.g. [assets] (also checked out)")
    conditionals: dict[str, str] = Field(
        default_factory=dict,
        description="shortcode → context key, e.g. {version: version, conditional-text: section}",
    )
    drop_shortcodes: list[str] = Field(
        default_factory=list, description="Paired shortcodes removed WITH their body (e.g. hidden doc-test scripts)")
    code_shortcodes: list[str] = Field(
        default_factory=list, description="Paired shortcodes that hold code instead of ``` fences (Istio: [text])")
    vars_file: str | None = Field(None, description="Repo YAML with site variables (Istio: data/args.yml)")
    variables: dict[str, str] = Field(
        default_factory=dict,
        description="shortcode → template over vars_file keys (plus <key>_dashed), e.g. {istio_version: '{version}'}")


class WebSpec(BaseModel):
    """Non-git sources (H4). Latest only: version = snapshot, refreshed on every sync."""

    base: str = Field(description="Site root, e.g. https://docs.example.io/ (robots.txt, same-host filter)")
    llms_full: str | None = Field(None, description="URL of llms-full.txt (strategy llms_full)")
    llms_txt: str | None = Field(None, description="URL of llms.txt (strategy llms_txt)")
    sitemap: str | None = Field(None, description="Sitemap URL (strategy crawl; default <base>/sitemap.xml)")
    include: list[str] = Field(default_factory=list, description="Keep only URLs with these prefixes")
    exclude: list[str] = Field(default_factory=list, description="Drop URLs with these prefixes")
    max_pages: int = Field(500, ge=1)
    delay: float = Field(0.5, ge=0, description="Seconds between requests (politeness)")


class SourceSpec(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str
    description: str = ""
    homepage: str = ""
    license: str = "unknown"
    categories: list[str] = Field(default_factory=list)
    strategy: Literal["git", "llms_full", "llms_txt", "crawl"] = "git"
    git: GitSpec | None = None
    web: WebSpec | None = None
    versions: VersionSpec = Field(default_factory=VersionSpec)
    url: UrlSpec | None = None
    hugo: HugoSpec | None = None

    @model_validator(mode="after")
    def _check_strategy(self) -> "SourceSpec":
        if self.strategy == "git":
            if not (self.git and self.url):
                raise ValueError("strategy git needs `git` and `url` blocks")
        else:
            if not self.web:
                raise ValueError(f"strategy {self.strategy} needs a `web` block")
            need = {"llms_full": self.web.llms_full, "llms_txt": self.web.llms_txt}.get(self.strategy, "ok")
            if not need:
                raise ValueError(f"strategy {self.strategy} needs web.{self.strategy}")
        return self

    @property
    def origin(self) -> str:
        return self.git.web_url if self.git else self.web.base  # type: ignore[union-attr]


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
    contexts: dict[str, dict[str, str]] = field(default_factory=dict)  # root → {version, section, dir}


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
    norm_hash: str = ""  # hash with version strings masked (diffs ignore pure version bumps)
    key: str = ""  # version-independent identity ("<root index>:<path in root>") for diffs
