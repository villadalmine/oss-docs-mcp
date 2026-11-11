# Roadmap (milestones)

Goal: one agnostic engine that keeps **up-to-date, version-pinned** docs of the AI-infra / k8s
projects we use, and lets any LLM retrieve them with **as few tokens as possible** instead of
web search. Each milestone ends with something runnable and verified.

## H0 — Foundations ✅
- [x] Repo, `uv` packaging, CLI `oss-docs` + server `oss-docs-mcp`
- [x] Source manifest schema (`sources/*.yaml`, pydantic-validated)
- [x] Strategy decision record: git first, scrape last ([docs/STRATEGIES.md](docs/STRATEGIES.md))

## H1 — Git ingestion with versions ✅
- [x] Shallow/blobless/sparse checkouts (`fetchers/git.py`)
- [x] Version modes: `docusaurus` (versions.json), `git_tags` (semver tags), `branch`
- [x] MDX / Docusaurus / Hugo cleanup that never touches code fences
- [x] Heading-aware chunking, merging of tiny generated-API sections, fence-safe packing
- [x] Path → public URL per framework + exact `source_url` pinned to commit
- [x] SQLite FTS5 store, incremental sync (content hash), pruning of old releases
- [x] Sources: **KServe** (0.19–0.21 + next), **llm-d** (0.9–1.0)
- Verified: 898 pages / 6.1k chunks, 24/24 sampled URLs return 200, no-op resync ≈5 s

## H2 — MCP server, progressive disclosure ✅
- [x] Tools: `list_projects`, `list_versions`, `search_docs`, `read_chunks` (token budget), `get_page_outline`
- [x] Version-aware search (default latest, `0.20` / `v1.0` / `next`), max 2 hits per page
- [x] stdio + streamable-http transports
- [x] `scripts/smoke_mcp.py` (real MCP client), `scripts/token_benchmark.py` (10–30× vs HTML fetch)
- [x] 13 offline tests

## H3 — Discovery: "which tool is best for this site?" ✅
- [x] `oss-docs probe <url|repo> [--write]`: GitHub links on the site + conventional website repos
      of the same org, framework detection (Docusaurus incl. subdir sites, Hugo incl. version
      dirs, MkDocs, Mintlify), release tags, `llms.txt`/`llms-full.txt`, sitemap → ranked
      strategies (with coverage penalty for sub-project docs) + draft manifest.
      Verified: right mode for all 6 projects.
- [x] New modes/options: `version_dirs`, `docusaurus_root`, `url.content_root`, style `mintlify`
- [x] Hugo single-sourcing: `reuse` includes + `version` / `conditional-text` conditionals
- [x] Sources: **SGLang** (tags), **agentgateway** (version dirs + reuse), **Agent Router**
      (Docusaurus in `site/`), **Kubeflow** (branch). 32/32 sampled URLs → 200 (sites 404 properly)
- [x] 22 offline tests
- Moved to H4: `llms_txt` strategy (no current project needs it: all have a git source)
- Known gap: `{{< github url=… >}}` remote includes inside code blocks are left as-is (they show the file URL)

## H4 — Non-git sources (only when there is no source repo) ✅
- [x] `strategy: llms_full`: split llms-full.txt on `# Title` + `Source: <url>` (fence-aware)
- [x] `strategy: llms_txt`: fetch each linked page's `.md` variant (strips Mintlify agent preamble)
- [x] `strategy: crawl`: **crawl4ai** over the sitemap, optional extra (`uv sync --extra crawl`)
- [x] Politeness: robots.txt, per-request delay, identifying User-Agent, include/exclude prefixes
- [x] Same chunk/metadata contract; version = `latest` snapshot (digest as commit, fetch time as date)
- [x] `probe` drafts manifests for these strategies too; examples in `docs/examples/`
- Verified live: Agent Router llms-full (52 pages), SGLang llms.txt (15 pages), Kubeflow crawl
  (crawl4ai 0.9.5 + Chromium headless): searchable, incremental resync = unchanged.
- Lesson: crawl output needs cleanup (permalink `[ ](url)` anchors, "Page | Site" titles) and
  still loses tabs/collapsed code → git stays first choice.

## H5 — Freshness as code
- [ ] GitHub Action: weekly `oss-docs sync`, detect new releases, open a PR when manifests
      need attention (e.g. `keep` window moved)
- [ ] Publish the DB as a release asset (`oss_docs-YYYYMMDD.db`) + `oss-docs pull` to fetch it
- [ ] `whats_new(project, from, to)` tool: pages added/removed/changed between versions
- [ ] Ingest release notes / CHANGELOG per tag

## H6 — Integration
- [ ] rag-tutor gateway: Tri-MCP → Quad-MCP (books + k8s docs + certs + oss docs)
- [ ] study-cybercirujas: map certification topics → project docs (`categories`, tags)
- [ ] Container image + Helm chart; register behind agentgateway in the lab (one MCP route)
- [ ] Optional: fold k8s-docs-mcp in as a source + plugin tools (canonical manifests, API versions)

## H7 — Retrieval quality
- [ ] Eval set (question → expected page/section) per project, recall@5 / MRR in CI
- [ ] Only if the eval shows a gap: hybrid retrieval (embeddings) reusing rag-tutor's reranker
- [ ] Structured extractors: CRD fields / Helm values as first-class lookups
