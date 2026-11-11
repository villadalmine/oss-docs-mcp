"""End-to-end smoke test: spawn the MCP server over stdio and call every tool.

    uv run python scripts/smoke_mcp.py
"""

import asyncio
import re
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def text(res) -> str:
    return "\n".join(c.text for c in res.content if getattr(c, "type", "") == "text")


async def main() -> int:
    params = StdioServerParameters(command="uv", args=["run", "oss-docs-mcp"])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = sorted(t.name for t in (await s.list_tools()).tools)
        print("tools:", tools)
        print(text(await s.call_tool("list_projects", {})), "\n")
        hits = text(await s.call_tool("search_docs", {"query": "LLMInferenceService scheduler", "project": "kserve", "limit": 3}))
        print(hits, "\n")
        ids = [int(i) for i in re.findall(r"^\[(\d+)\]", hits, re.M)][:2]
        body = text(await s.call_tool("read_chunks", {"ids": ids, "max_tokens": 800}))
        print(body[:600], "…\n")
        print(text(await s.call_tool("get_page_outline", {"project": "llm-d", "page": "pd-disaggregation"}))[:500], "\n")
        print(text(await s.call_tool("list_versions", {"project": "llm-d"})))
        ok = len(tools) == 6 and ids and "<doc id=" in body
    print("\nSMOKE", "OK" if ok else "FAILED")
    return 0 if ok else 1


sys.exit(asyncio.run(main()))
