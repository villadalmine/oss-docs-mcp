"""Offline tests: parsing, chunking, URL mapping, store/search, shipped manifests. No network."""

from pathlib import Path

import pytest

from oss_docs_mcp import markdown, urls
from oss_docs_mcp.models import DocSet
from oss_docs_mcp.pipeline import parse_page
from oss_docs_mcp.sources import load_sources
from oss_docs_mcp.store import Store
from oss_docs_mcp import render

MDX = """---
title: Autoscaling with KEDA
description: Scale InferenceService replicas with KEDA.
---
import Tabs from '@theme/Tabs';
import TabItem from '@theme/TabItem';

# Autoscaling with KEDA

KEDA extends the HPA. <!-- hidden -->{/* mdx comment */}

:::tip[Before you start]
Install KEDA first; see `<keep-this-inline>` literally.
:::

## Install

<Tabs>
<TabItem value="helm" label="Helm">

```yaml
# <Tabs> inside code must survive
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
```

</TabItem>
</Tabs>

## Verify \\_scaledobject\\_

Run `kubectl get scaledobjects` and check READY is True for each component listed.
"""


def test_clean_keeps_code_and_strips_mdx():
    meta, body = markdown.split_frontmatter(MDX)
    assert meta["title"] == "Autoscaling with KEDA"
    out = markdown.clean(body)
    assert "import Tabs" not in out and "hidden" not in out and "mdx comment" not in out
    assert "# <Tabs> inside code must survive" in out  # fence untouched
    assert "`<keep-this-inline>`" in out  # inline code untouched
    assert "**Helm**" in out and "</TabItem>" not in out
    assert "> **Tip" in out and ":::" not in out


def test_chunk_headings_anchor_and_unescape():
    _, body = markdown.split_frontmatter(MDX)
    chunks = markdown.chunk(markdown.clean(body), "Autoscaling with KEDA", small=0)
    heads = [c.heading for c in chunks]
    assert "Autoscaling with KEDA › Install" in heads
    verify = next(c for c in chunks if c.heading.endswith("_scaledobject_"))
    assert verify.anchor == "verify-scaledobject"


def test_tiny_sections_are_merged():
    body = "\n\n".join(f"## m{i}\n\nshort body text number {i} for a getter" for i in range(30))
    chunks = markdown.chunk(body, "API")
    assert len(chunks) < 6
    assert all(c.heading.startswith("API") for c in chunks)


def test_code_fence_never_split():
    code = "```yaml\n" + "\n".join(f"key{i}: value" for i in range(400)) + "\n```"
    chunks = markdown.chunk(f"## Big\n\nintro\n\n{code}\n\nafter text " * 1, "T", max_chars=500)
    fenced = [c for c in chunks if "```yaml" in c.content]
    assert len(fenced) == 1 and fenced[0].content.count("```") == 2


@pytest.mark.parametrize(
    ("rel", "style", "meta", "expected"),
    [
        ("concepts/01-intro.md", "docusaurus", {}, "concepts/intro"),
        ("install/index.md", "docusaurus", {}, "install"),
        ("serving/serving.md", "docusaurus", {}, "serving"),
        ("a/b.mdx", "docusaurus", {"slug": "/custom"}, "custom"),
        ("a/b.mdx", "docusaurus", {"id": "bee"}, "a/bee"),
        ("Components/Trainer/_index.md", "hugo", {}, "components/trainer"),
        ("contribution guidelines/_index.md", "hugo", {}, "contribution-guidelines"),
        ("getting-started/install.md", "mkdocs", {}, "getting-started/install"),
    ],
)
def test_routes(rel, style, meta, expected):
    assert urls.route(rel, style, meta) == expected


def test_shipped_sources_validate():
    specs = load_sources()
    assert {"kserve", "llm-d"} <= specs.keys()


def _docset(tmp: Path, version: str, latest: bool) -> DocSet:
    root = tmp / version / "docs"
    root.mkdir(parents=True)
    (root / "keda.mdx").write_text(MDX)
    return DocSet("demo", version, "release", latest, tmp / version, ["docs"], version, "a" * 40,
                  "2026-01-01T00:00:00Z", f"https://demo.dev/docs/{'' if latest else version + '/'}")


def test_store_roundtrip_and_version_filter(tmp_path):
    spec = load_sources()["kserve"].model_copy(update={"id": "demo"})
    st = Store(tmp_path / "t.db")
    st.upsert_project(spec)
    for v, latest in (("1.1", True), ("1.0", False)):
        ds = _docset(tmp_path, v, latest)
        page = parse_page(ds, spec, "docs", "keda.mdx", ds.checkout / "docs" / "keda.mdx")
        assert page.url == f"https://demo.dev/docs/{'' if latest else '1.0/'}keda"
        assert page.source_url.endswith(f"/blob/{'a' * 40}/docs/keda.mdx")
        st.replace_version(ds, [page], f"h{v}")
    st.rebuild_fts()

    assert {h.version for h in st.search("kubectl scaledobjects")} == {"1.1"}  # default = latest
    assert {h.version for h in st.search("kubectl scaledobjects", project="demo", version="v1.0")} == {"1.0"}
    hit = st.search("scaledobjects", project="demo")[0]
    out = render.chunks(st, [hit.chunk_id], 2000)
    assert "source: https://github.com/kserve/website/blob/" in out and "version=1.1" in out
    # small models guess versions / ids: fall back to latest with a note instead of an empty answer
    guessed = render.search(st, "scaledobjects", "demo", "0.20", 3)
    assert "version '0.20' is not indexed" in guessed and "demo@1.1" in guessed and "hits" in guessed
    assert "Unknown project 'nope'" in render.search(st, "x", "nope", None, 3)
    assert "[brackets]" in render.chunks(st, [999999], 500)
    assert st.prune_versions("demo", {"1.1"}) == ["1.0"]
    assert render.versions(st, "demo").count("release") == 1


# ---------------------------------------------------------------- H3: Hugo single-sourcing
from oss_docs_mcp import hugo  # noqa: E402
from oss_docs_mcp.models import HugoSpec  # noqa: E402

HUGO = HugoSpec(include_dirs=["assets"], conditionals={"version": "version", "conditional-text": "section"})


def test_hugo_reuse_and_conditionals(tmp_path):
    (tmp_path / "assets/p").mkdir(parents=True)
    (tmp_path / "assets/p/page.md").write_text(
        "Intro.\n{{< version exclude-if=\"1.5.x,1.6.x\" >}}New in 1.7{{< /version >}}\n"
        "{{< conditional-text include-if=\"kubernetes\" >}}K8s only "
        "{{< version include-if=\"1.6.x\" >}}(1.6 note){{< /version >}}{{< /conditional-text >}}\n"
        "{{< reuse \"p/snippet.md\" >}}"
    )
    (tmp_path / "assets/p/snippet.md").write_text("---\ntitle: x\n---\nShared snippet.")
    body = '{{< reuse "p/page.md" >}}'
    k17 = hugo.resolve(body, tmp_path, HUGO, {"version": "1.7.x", "section": "kubernetes"})
    assert "New in 1.7" in k17 and "K8s only" in k17 and "1.6 note" not in k17 and "Shared snippet." in k17
    s16 = hugo.resolve(body, tmp_path, HUGO, {"version": "1.6.x", "section": "standalone"})
    assert "New in 1.7" not in s16 and "K8s only" not in s16 and "title: x" not in s16
    k16 = hugo.resolve(body, tmp_path, HUGO, {"version": "1.6.x", "section": "kubernetes"})
    assert "(1.6 note)" in k16


def test_yaml_comment_is_not_a_heading_and_entities_decoded():
    chunks = markdown.chunk(markdown.clean("## Real\n\n# yaml-language-server: $schema=https&#58;//x/y\n" + "body " * 20), "T")
    assert [c.heading for c in chunks] == ["T › Real"]
    assert "https://x/y" in chunks[0].content


def test_mintlify_components():
    out = markdown.clean('<Note>Careful</Note>\n<Tabs><Tab title="Docker">run it</Tab></Tabs>')
    assert "> **Note:** Careful" in out and "**Docker**" in out and "<Tab" not in out


# ---------------------------------------------------------------- H3: probe helpers (offline)
from oss_docs_mcp import probe as probe_mod  # noqa: E402


@pytest.mark.parametrize(("full", "expected"), [
    ("kserve/website", "kserve"), ("llm-d/llm-d.github.io", "llm-d"), ("sgl-project/sglang", "sglang"),
    ("theagentrouter/agent-router", "agent-router"), ("kubeflow/website", "kubeflow"),
])
def test_guess_id(full, expected):
    assert probe_mod._guess_id(full) == expected


def test_docs_base():
    assert probe_mod._docs_base("https://kserve.github.io/website/docs/intro") == "https://kserve.github.io/website/docs/"
    assert probe_mod._docs_base("https://llm-d.ai/") == "https://llm-d.ai/docs/"


# ---------------------------------------------------------------- H4: web strategies (offline)
from oss_docs_mcp.fetchers.web import split_llms_full  # noqa: E402
from oss_docs_mcp.pipeline import _AGENT_PREAMBLE  # noqa: E402
from oss_docs_mcp.models import SourceSpec  # noqa: E402

LLMS_FULL = """# Project

> intro

---

# Home

Source: https://x.dev/docs/

Welcome.

```md
# Not a page
Source: https://x.dev/fake
```

---

# Install
Source: https://x.dev/docs/install

Run it.
"""


def test_split_llms_full():
    docs = split_llms_full(LLMS_FULL, "https://x.dev/llms-full.txt")
    assert [d.url for d in docs] == ["https://x.dev/docs/", "https://x.dev/docs/install"]
    assert "# Not a page" in docs[0].markdown and "Source:" not in docs[1].markdown
    assert not docs[0].markdown.rstrip().endswith("---")


def test_agent_preamble_stripped():
    md = "> ## Documentation Index\n> Fetch the complete documentation index at: https://x/llms.txt\n> Use it.\n\n# Quickstart\n"
    assert _AGENT_PREAMBLE.sub("", md, count=1).startswith("# Quickstart")


def test_strategy_validation():
    with pytest.raises(ValueError):
        SourceSpec.model_validate({"id": "a", "name": "a", "strategy": "llms_txt", "web": {"base": "https://a/"}})
    with pytest.raises(ValueError):
        SourceSpec.model_validate({"id": "a", "name": "a", "strategy": "git"})
    ok = SourceSpec.model_validate({"id": "a", "name": "a", "strategy": "crawl", "web": {"base": "https://a/"}})
    assert ok.origin == "https://a/"


def test_permalink_anchors_removed():
    out = markdown.clean("### User Personas[ ](https://www.kubeflow.org/docs/x/#user-personas)\n\ntext [¶](#a) [real](https://r)")
    assert out.startswith("### User Personas\n") and "[real](https://r)" in out and "¶" not in out


def test_example_manifests_validate():
    from oss_docs_mcp.config import REPO_ROOT

    specs = load_sources(REPO_ROOT / "docs" / "examples")
    assert {s.strategy for s in specs.values()} == {"llms_full", "llms_txt", "crawl"}


# ---------------------------------------------------------------- H5: whats_new diff
from oss_docs_mcp.models import Chunk, Page  # noqa: E402


def _page(key, title, body):
    p = Page(path=key, url=f"https://d/{key}", source_url="s", title=title, description="",
             content_hash=str(hash(body)), norm_hash=str(hash(re.sub(r"\d+\.\d+\.\d+", "V", body))), key=key)
    p.chunks = [Chunk(0, title, "", body)]
    return p


import re  # noqa: E402


def test_diff_added_removed_moved_changed_bumped(tmp_path):
    st = Store(tmp_path / "d.db")
    spec = load_sources()["kserve"].model_copy(update={"id": "demo"})
    st.upsert_project(spec)
    old = [_page("a", "Same", "x"), _page("b", "Edited", "v1"), _page("c", "Bump", "chart 1.0.0"),
           _page("old/m", "Moved", "m"), _page("gone", "Gone", "g")]
    new = [_page("a", "Same", "x"), _page("b", "Edited", "v2"), _page("c", "Bump", "chart 1.1.0"),
           _page("new/m", "Moved", "m"), _page("fresh", "Fresh", "f")]
    for v, pages, latest in (("1.0", old, False), ("1.1", new, True)):
        ds = DocSet("demo", v, "release", latest, tmp_path, ["docs"], v, "a" * 40, "2026-01-01", "https://d/")
        st.replace_version(ds, pages, v)
    d = st.diff("demo", "1.0", "1.1")
    assert [r["title"] for r in d["added"]] == ["Fresh"] and [r["title"] for r in d["removed"]] == ["Gone"]
    assert [m[1]["title"] for m in d["moved"]] == ["Moved"]
    assert [r["title"] for r in d["changed"]] == ["Edited"]
    assert [r["title"] for r in d["version_bump_only"]] == ["Bump"]
    assert "1.0 → 1.1" in render.whats_new(st, "demo", None, None)


# ---------------------------------------------------------------- H5: pull (mocked GitHub)
import gzip  # noqa: E402

import httpx  # noqa: E402

from oss_docs_mcp.release import pull_index  # noqa: E402


def test_pull_index_installs_verified_db(tmp_path):
    src = Store(tmp_path / "src.db")
    spec = load_sources()["kserve"].model_copy(update={"id": "demo"})
    src.upsert_project(spec)
    ds = DocSet("demo", "1.0", "release", True, tmp_path, ["docs"], "1.0", "a" * 40, "2026-01-01", "https://d/")
    src.replace_version(ds, [_page("a", "A", "hello world")], "h")
    blob = gzip.compress((tmp_path / "src.db").read_bytes())

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/releases"):
            return httpx.Response(200, json=[
                {"tag_name": "v0.1.0", "assets": []},
                {"tag_name": "index-20261111", "assets": [
                    {"name": "oss_docs.db.gz", "browser_download_url": "https://dl/oss_docs.db.gz"}]},
            ])
        return httpx.Response(200, content=blob)

    dest = tmp_path / "out" / "oss_docs.db"
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert pull_index(c, "o/r", dest) == "index-20261111"
    assert Store(dest).stats()["chunks"] == 1


def test_hugo_drop_shortcodes(tmp_path):
    spec = HugoSpec(include_shortcodes=[], drop_shortcodes=["doc-test"])
    out = hugo.resolve('Keep.\n{{< doc-test paths="x" >}}\n# hidden comment\nrun.sh\n{{< /doc-test >}}\nAfter.', tmp_path, spec, {})
    assert "hidden" not in out and "Keep." in out and "After." in out


def test_hugo_code_shortcodes_bare_includes_and_variables(tmp_path):
    """Istio style: {{< text >}} code blocks, {{< boilerplate name >}} includes, data/args.yml variables."""
    (tmp_path / "bp").mkdir()
    (tmp_path / "bp/crds.md").write_text("---\n---\nInstall {{< gw_version >}} first.")
    spec = HugoSpec(include_shortcodes=["boilerplate"], include_dirs=["bp"], code_shortcodes=["text"],
                    variables={"full": "{full_version}", "rev": "{full_version_dashed}", "gw_version": "{gw}"})
    ctx = hugo.site_vars(tmp_path, lambda _d, _p: 'full_version: "1.32.0"\ngw: v1.6.1\npreliminary: false\n', "data/args.yml")
    assert ctx["full_version_dashed"] == "1-32-0" and "preliminary" not in ctx
    body = ("{{< boilerplate crds >}}\n<!-- {{< text bash >}} -->\n1. Step\n\n"
            "    {{< text syntax=bash snip_id=none >}}\n    $ kubectl apply -f @samples/curl/curl.yaml@ # <name>\n"
            "    $ istioctl tag set default --revision {{< rev >}}\n    {{< /text >}}\n\n"
            "{{< text yaml >}}\ntag: {{< full >}}\n{{< /text >}}\n")
    out = markdown.clean(hugo.resolve(body, tmp_path, spec, ctx))
    assert "Install v1.6.1 first." in out and "{{" not in out and "<!--" not in out
    assert "    ```bash\n    $ kubectl apply -f samples/curl/curl.yaml # <name>\n" in out  # fence keeps <name>
    assert "--revision 1-32-0\n    ```" in out and "```yaml\ntag: 1.32.0\n```" in out


def test_git_branches_label_and_versioned_url():
    from oss_docs_mcp.pipeline import _branch_label

    assert _branch_label("release-1.32", r"^release-(\d+\.\d+)$") == "1.32"
    assert _branch_label("stable", r"^stable$") == "stable"
    spec = load_sources()["istio"]
    assert spec.versions.mode == "git_branches"
    assert spec.url.version_base.format(version="1.31") == "https://istio.io/v1.31/docs/"


def test_git_forces_http11(monkeypatch):
    """Blobless sparse fetches of big repos fail on GitHub over HTTP/2 (HTTP 400); every git call uses HTTP/1.1."""
    import subprocess

    from oss_docs_mcp.fetchers import git as gitmod

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "abc\n", "")

    monkeypatch.setattr(gitmod.subprocess, "run", fake_run)
    assert gitmod._git("rev-parse", "HEAD") == "abc"
    assert seen["cmd"][:3] == ["git", "-c", "http.version=HTTP/1.1"]
