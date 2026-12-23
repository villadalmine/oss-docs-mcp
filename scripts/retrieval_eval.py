"""Retrieval evaluation: does the right page show up? Deterministic, no LLM, a few seconds.

    uv run python scripts/retrieval_eval.py             # hit@1 / hit@5, inside the project and across all
    uv run python scripts/retrieval_eval.py --min 0.9   # exit 1 below that hit@5 (inside the project)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from oss_docs_mcp.store import Store

QUESTIONS = Path(__file__).resolve().parents[1] / "eval" / "questions.yaml"


def rank(hits, project: str, expect: list[str]) -> int | None:
    """Position (1-based) of the first hit of `project` whose URL or heading contains an expected fragment."""
    for n, h in enumerate(hits, 1):
        text = f"{h.url} {h.heading}".lower()
        if h.project == project and any(e.lower() in text for e in expect):
            return n
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=float, default=0.0, help="minimum hit@5 inside the project")
    a = ap.parse_args()
    st = Store()
    indexed = {r["id"] for r in st.projects()}
    qs = yaml.safe_load(QUESTIONS.read_text())["questions"]
    use = [q for q in qs if q["project"] in indexed]
    if not use:
        print("nothing indexed: run `oss-docs sync` or `oss-docs pull`")
        return 1
    totals = {"project": [0, 0], "all": [0, 0]}
    for q in use:
        for scope in totals:
            hits = st.search(q["q"], project=q["project"] if scope == "project" else None, limit=5)
            r = rank(hits, q["project"], q["expect"])
            totals[scope][0] += r == 1
            totals[scope][1] += r is not None
            if r is None:
                first = f"{hits[0].project}: {hits[0].heading[:70]}" if hits else "no hits"
                print(f"MISS [{scope}] {q['project']}: {q['q']!r} → first: {first}")
    n = len(use)
    for scope, (one, five) in totals.items():
        print(f"{scope:<8} hit@1 {one}/{n} ({one / n:.0%})  hit@5 {five}/{n} ({five / n:.0%})")
    if skipped := len(qs) - n:
        print(f"skipped {skipped} questions of projects that are not indexed")
    return 0 if totals["project"][1] / n >= a.min else 1


if __name__ == "__main__":
    sys.exit(main())
