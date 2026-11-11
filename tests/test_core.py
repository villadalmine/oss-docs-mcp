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
    assert st.prune_versions("demo", {"1.1"}) == ["1.0"]
    assert render.versions(st, "demo").count("release") == 1
