# Acquisition strategies (ADR-001)

**Decision:** get docs from the project's own source (git) whenever it exists; fall back to
`llms.txt`, then to a polite crawler. Never use anti-bot / stealth tooling.

## Why git first

| | git (docs-as-code) | llms.txt / llms-full.txt | crawl (HTML → md) |
|---|---|---|---|
| Versions | tags, `versions.json`, `versioned_docs/` | usually latest only | latest only (date = version) |
| Fidelity | original markdown, code fences intact | good | lossy (nav, tabs, collapsed code) |
| Metadata | frontmatter, path, commit SHA, date | titles + descriptions | `<title>`, URL |
| Change detection | commit / content hash | file hash | ETag / page hash |
| Cost & load on the site | one sparse clone | one request | many requests |
| Legal / etiquette | license in repo | intended for LLMs | robots.txt, ToS |

## Ranking used by `oss-docs probe`

1. **git + versioned framework** (Docusaurus `versions.json`, tags in the docs repo)
2. **git + rolling branch** (Hugo / MkDocs sites without versions)
3. **llms-full.txt** (whole docs as one markdown file) → chunk as usual
4. **llms.txt** (index of `.md` links) → fetch each
5. **crawl4ai** over the sitemap (respect robots.txt)

A git candidate covering < 40% of the docs of the best candidate loses 25 points (it is
usually a sub-project's `docs/` folder, e.g. `kubeflow/spark-operator` vs `kubeflow/website`).

`probe` picks the right mode for all six projects below (2026-11-11). Lesson from building it:
the repo linked from the site's homepage is often the *code* repo (llm-d, agentgateway), not
the *docs* repo, so it also checks `<org>/website`, `<org>/<org>.github.io`, `<org>/docs`, ….

## Projects of interest (checked 2026-11-11)

| Project | Source | Framework | Versions | Mode |
|---|---|---|---|---|
| KServe | `kserve/website` | Docusaurus | versions.json (0.16–0.21) | `docusaurus` ✅ |
| llm-d | `llm-d/llm-d.github.io` | Docusaurus | versions.json (0.7–1.0) | `docusaurus` ✅ |
| SGLang | `sgl-project/sglang` `docs/` | Mintlify (+ llms.txt) | tags v0.5.x | `git_tags` ✅ |
| agentgateway | `agentgateway/website` | Hugo single-source (`reuse` + conditionals) | dirs `latest`(1.7.x), `1.6.x`, `main` | `version_dirs` + `hugo:` ✅ |
| Agent Router (ex Envoy AI Gateway) | `theagentrouter/agent-router` `site/` | Docusaurus in subdir (+ llms.txt) | `site/versions.json` (0.1–1.2) | `docusaurus` + `docusaurus_root` ✅ |
| Kubeflow | `kubeflow/website` (CC-BY-4.0) | Hugo | none (branch `master`) | `branch` ✅ |

## Evaluation of the "10 scraping repos" list

| Repo | What it is | Verdict here |
|---|---|---|
| unclecode/crawl4ai (Apache-2.0) | Async crawler → LLM-ready markdown, local | **Used** as `strategy: crawl` (optional extra, verified 0.9.5) |
| microsoft/markitdown (MIT) | Files (PDF/DOCX/PPTX/HTML/EPUB) → markdown | **Useful for rag-tutor** ingestion, not for docs sites |
| firecrawl/firecrawl (AGPL-3.0) | Scraping SaaS / heavy self-host | No: AGPL, Redis+workers, duplicates crawl4ai |
| browser-use/browser-use (MIT) | LLM drives a browser | No: non-deterministic, spends tokens; for interactive tasks |
| apify/crawlee, scrapy/scrapy | Crawling frameworks | No: overkill for a handful of doc sites |
| D4Vinci/Scrapling | Stealth, adaptive scraping | No: anti-bot evasion is not needed nor wanted |
| alirezamika/autoscraper | Learns selectors from examples | No: tiny, not doc-oriented |
| lwthiker/curl-impersonate | TLS fingerprint impersonation | No: evasion; unmaintained since 2024 |
| Genymobile/scrcpy | **Android screen mirroring** | Not a scraper at all |
