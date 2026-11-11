"""Token cost of answering with oss-docs-mcp vs fetching the doc page (what web search/fetch does).

    uv run python scripts/token_benchmark.py
Tokens ≈ chars/4. 'web' = raw HTML of the live page; 'page md' = the full cleaned page.
"""

import re

import httpx

from oss_docs_mcp import render
from oss_docs_mcp.store import Store

QUERIES = [
    ("kserve", "LLMInferenceService scheduler prefix cache routing"),
    ("kserve", "autoscaling KEDA ScaledObject"),
    ("llm-d", "prefill decode disaggregation EPP"),
    ("llm-d", "precise prefix cache aware routing kv events"),
]


def tok(s: str) -> int:
    return len(s) // 4


st = Store()
print(f"{'query':<52} {'search':>7} {'+read2':>7} {'page md':>8} {'web html':>9} {'saving':>7}")
for project, q in QUERIES:
    s = render.search(st, q, project, None, 5)
    ids = [int(i) for i in re.findall(r"^\[(\d+)\]", s, re.M)][:2]
    r = render.chunks(st, ids, 3000)
    mcp_cost = tok(s) + tok(r)
    top = st.chunks_by_id(ids[:1])[0]
    page_md = sum(c["tokens"] for c in st.outline(top["page_id"]))
    html = httpx.get(top["url"], follow_redirects=True, timeout=30).text
    print(f"{q[:50]:<52} {tok(s):>7} {mcp_cost:>7} {page_md:>8} {tok(html):>9} {tok(html) / mcp_cost:>6.1f}x")
